"""A software model of the SNES S-DSP, for previewing sound-design tricks safely.

Faithful where the tricks depend on it:
  * voices decode BRR *live from RAM*, block by block, as they play;
  * at a block with END+LOOP the voice re-reads the directory entry of its
    *current* SRCN, so changing SRCN mid-note switches grains at the next
    loop point (the transwave / grain-scan trick);
  * the echo unit reads and writes its buffer *in the same RAM*, so pointing
    ESA at sample data corrodes the samples exactly as on hardware;
  * echo FIR sits inside the feedback path; ESA/EDL changes latch at wrap.

Simplified: linear instead of Gaussian interpolation, envelopes are a simple
gain with optional release, no noise generator or pitch modulation (yet).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .. import brr

RATE = 32000


def _s8(v: int) -> int:
    v &= 0xFF
    return v - 256 if v & 0x80 else v


@dataclass
class Voice:
    active: bool = False
    srcn: int = 0
    pitch: int = 0x1000            # 14-bit, 0x1000 = native rate
    vol_l: int = 127
    vol_r: int = 127
    echo: bool = False
    gain: float = 1.0
    release: float = 0.0           # gain drop per second after key-off (0 = cut)
    releasing: bool = False
    addr: int = 0                  # next BRR block to decode
    ended: bool = False            # last block had END without LOOP
    p1: int = 0
    p2: int = 0
    buf: np.ndarray = field(default_factory=lambda: np.zeros(0))
    pos: float = 0.0               # read position into buf, in samples
    blocks_decoded: int = 0


class Chip:
    def __init__(self, ram: bytes | bytearray, dir_page: int):
        self.ram = bytearray(ram)
        if len(self.ram) != 0x10000:
            raise ValueError("RAM image must be 64 KB")
        self.dir_page = dir_page
        self.v = [Voice() for _ in range(8)]
        self.mvol = (127, 127)
        self.evol = (0, 0)
        self.efb = 0
        self.fir = [127, 0, 0, 0, 0, 0, 0, 0]
        self.esa = 0xF0
        self.edl = 1
        self.echo_write = False
        self._esa_l, self._edl_l = self.esa, self.edl   # latched at buffer wrap
        self._eoff = 0
        self._hist = np.zeros((7, 2))                    # FIR history (oldest first)

    # ------------------------------------------------------------- voice control
    def _dir_entry(self, srcn: int) -> tuple[int, int]:
        e = (self.dir_page << 8) + srcn * 4
        r = self.ram
        return r[e] | r[e + 1] << 8, r[e + 2] | r[e + 3] << 8

    def key_on(self, v: int, srcn: int, pitch: int | None = None, vol: tuple[int, int] | None = None,
               echo: bool | None = None, release: float = 0.0):
        vc = self.v[v]
        vc.srcn = srcn
        if pitch is not None:
            vc.pitch = int(np.clip(pitch, 0, 0x3FFF))
        if vol is not None:
            vc.vol_l, vc.vol_r = vol
        if echo is not None:
            vc.echo = echo
        vc.addr = self._dir_entry(srcn)[0]
        vc.active, vc.ended, vc.releasing = True, False, False
        vc.gain, vc.release = 1.0, release
        vc.p1 = vc.p2 = 0
        vc.buf, vc.pos, vc.blocks_decoded = np.zeros(0), 0.0, 0

    def key_off(self, v: int):
        vc = self.v[v]
        if vc.release <= 0:
            vc.active = False
        else:
            vc.releasing = True

    def set_srcn(self, v: int, srcn: int):
        """Change the sample number without re-keying (takes effect at the next loop)."""
        self.v[v].srcn = srcn & 0xFF

    def set_pitch(self, v: int, pitch: int):
        self.v[v].pitch = int(np.clip(pitch, 0, 0x3FFF))

    # ------------------------------------------------------------- rendering
    def _decode_more(self, vc: Voice, need: int):
        """Decode blocks until vc.buf holds `need` samples (or the sample ends)."""
        chunks = [vc.buf]
        have = len(vc.buf)
        while have < need and not vc.ended:
            a = vc.addr
            if a + 9 > 0x10000:
                vc.ended = True
                break
            block = bytes(self.ram[a:a + 9])
            out, vc.p1, vc.p2 = brr.decode_block(block, vc.p1, vc.p2)
            chunks.append(np.asarray(out, dtype=np.float64))
            have += 16
            vc.blocks_decoded += 1
            hdr = block[0]
            if hdr & brr.FLAG_END:
                if hdr & brr.FLAG_LOOP:
                    vc.addr = self._dir_entry(vc.srcn)[1]   # current SRCN, read live
                else:
                    vc.ended = True
            else:
                vc.addr = a + 9
            if vc.blocks_decoded > 1 << 22:     # runaway guard
                vc.ended = True
        vc.buf = np.concatenate(chunks) if len(chunks) > 1 else vc.buf

    def _voice_chunk(self, vc: Voice, n: int) -> np.ndarray:
        step = vc.pitch / 0x1000
        idx = vc.pos + np.arange(n) * step
        need = int(idx[-1]) + 2
        self._decode_more(vc, need)
        buf = vc.buf
        ok = idx < len(buf) - 1
        i = np.minimum(idx.astype(int), max(len(buf) - 2, 0))
        fr = idx - np.floor(idx)
        if len(buf) >= 2:
            y = buf[i] * (1 - fr) + buf[i + 1] * fr
        else:
            y = np.zeros(n)
        y = np.where(ok, y, 0.0)
        if vc.releasing:
            g = vc.gain - np.arange(n) * vc.release / RATE
            y = y * np.clip(g, 0, 1)
            vc.gain = max(0.0, vc.gain - n * vc.release / RATE)
            if vc.gain <= 0:
                vc.active = False
        new_pos = vc.pos + n * step
        if vc.ended and new_pos >= len(buf) - 1:
            vc.active = False
        drop = max(0, int(new_pos) - 2)            # keep a little history for interpolation
        vc.buf = buf[drop:]
        vc.pos = new_pos - drop
        return y

    def _echo_chunk(self, n: int, ein: np.ndarray) -> np.ndarray:
        """Process n frames of echo (n never crosses the buffer end). ein: (n,2) voice echo input."""
        base = self._esa_l << 8
        frames = max(self._edl_l * 512, 1)
        off = self._eoff
        idx = (base + (off + np.arange(n)) * 4) & 0xFFFF
        r = self.ram
        lo = np.array([r[i] | r[(i + 1) & 0xFFFF] << 8 for i in idx], dtype=np.int64)
        hi = np.array([r[(i + 2) & 0xFFFF] | r[(i + 3) & 0xFFFF] << 8 for i in idx], dtype=np.int64)
        rd = np.stack([np.where(lo & 0x8000, lo - 0x10000, lo), np.where(hi & 0x8000, hi - 0x10000, hi)], 1)
        x = np.concatenate([self._hist, rd >> 1])      # FIR input is the sample >> 1
        fir = np.array(self.fir, dtype=np.int64)
        out = np.zeros((n, 2), dtype=np.int64)
        for k in range(8):                              # FIR0 applies to the oldest tap
            out += (x[k:k + n].astype(np.int64) * fir[k]) >> 6
        out = np.clip(out, -32768, 32767)
        self._hist = x[-7:]
        if self.echo_write:
            w = ein.astype(np.int64) + ((out * self.efb) >> 7)
            w = np.clip(w, -32768, 32767) & ~1
            for j, i in enumerate(idx):
                lv, rv = int(w[j, 0]) & 0xFFFF, int(w[j, 1]) & 0xFFFF
                r[i], r[(i + 1) & 0xFFFF] = lv & 0xFF, lv >> 8
                r[(i + 2) & 0xFFFF], r[(i + 3) & 0xFFFF] = rv & 0xFF, rv >> 8
        off += n
        if off >= frames:
            off = 0
            self._esa_l, self._edl_l = self.esa, self.edl
        self._eoff = off
        return out

    def render(self, seconds: float, events=None) -> np.ndarray:
        """Render stereo float audio. events: [(time_s, callable(chip))] applied in order."""
        total = int(seconds * RATE)
        ev = sorted(events or [], key=lambda e: e[0])
        ei = 0
        out = np.zeros((total, 2))
        t = 0
        while t < total:
            while ei < len(ev) and int(ev[ei][0] * RATE) <= t:
                ev[ei][1](self)
                ei += 1
            frames = max(self._edl_l * 512, 1)
            n = min(256, total - t, frames - self._eoff)
            if ei < len(ev):
                n = max(1, min(n, int(ev[ei][0] * RATE) - t))
            mix = np.zeros((n, 2))
            ein = np.zeros((n, 2))
            for vc in self.v:
                if not vc.active:
                    continue
                y = self._voice_chunk(vc, n)
                st = np.stack([y * _s8(vc.vol_l) / 128, y * _s8(vc.vol_r) / 128], 1)
                mix += st
                if vc.echo:
                    ein += st
            main = mix * np.array(self.mvol) / 128
            e = self._echo_chunk(n, np.clip(ein, -32768, 32767))
            main += e * np.array([_s8(self.evol[0]), _s8(self.evol[1])]) / 128
            out[t:t + n] = np.clip(main, -32768, 32767) / 32768.0
            t += n
        return out


def ram_from_session(session) -> tuple[bytearray, int]:
    """64 KB RAM image laid out exactly as an upload would (for previews)."""
    plan = session.plan()
    ram = bytearray(0x10000)
    img = plan.image()
    ram[plan.start:plan.start + len(img)] = img
    return ram, session.dir_page
