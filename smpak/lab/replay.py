"""Replay MIDI meant for the Super MIDI Pak onto the S-DSP model.

Used to check the plug-in engine end to end: the engine's register-write CCs are
applied to `Chip` exactly as the cart would apply them to the real DSP.
"""
from __future__ import annotations

from ..sysex import DSP_GLOBAL_CC, DSP_VOICE_CC
from .chip import Chip

_VOICE = {cc: (name, i) for name, pair in DSP_VOICE_CC.items() for i, cc in enumerate(pair)}
_GLOBAL = {cc: (name, i) for name, pair in DSP_GLOBAL_CC.items() for i, cc in enumerate(pair)}


def _s8(v: int) -> int:
    return v - 256 if v & 0x80 else v


class CartReplay:
    """Applies (time_s, midi bytes) messages to a Chip. Basic channel is 0-based."""

    def __init__(self, chip: Chip, basic_channel: int = 0, release_s: float = 0.008):
        self.chip = chip
        self.bc = basic_channel
        self.release = 1.0 / release_s
        self.regs = [dict(PL=0, PH=0x10, SRCN=0, VOLL=127, VOLR=127) for _ in range(8)]
        self.eon = 0
        chip.echo_write = True           # the cart runs with echo writes enabled

    def apply(self, msg: bytes):
        st = msg[0] & 0xF0
        ch = msg[0] & 0x0F
        if st != 0xB0 or len(msg) < 3:
            return
        num, val = msg[1], msg[2]
        voice = ch - self.bc
        if num == 90 and ch == self.bc:              # echo delay: EDL = value >> 3
            self.chip.edl = val >> 3
            return
        if num in _VOICE and 0 <= voice < 8:
            name, odd = _VOICE[num]
            self._voice(voice, name, val * 2 + odd)
        elif num in _GLOBAL and ch == self.bc:
            name, odd = _GLOBAL[num]
            self._global(name, val * 2 + odd)

    def _voice(self, v: int, reg: str, value: int):
        r = self.regs[v]
        r[reg] = value
        c = self.chip
        if reg == "SRCN":
            c.set_srcn(v, value)
        elif reg in ("PL", "PH"):
            c.set_pitch(v, (r["PH"] << 8 | r["PL"]) & 0x3FFF)
        elif reg == "VOLL":
            c.v[v].vol_l = value
        elif reg == "VOLR":
            c.v[v].vol_r = value

    def _global(self, reg: str, value: int):
        c = self.chip
        if reg == "KON":
            for v in range(8):
                if value & (1 << v):
                    r = self.regs[v]
                    c.key_on(v, r["SRCN"], (r["PH"] << 8 | r["PL"]) & 0x3FFF, (r["VOLL"], r["VOLR"]),
                             echo=bool(self.eon & (1 << v)), release=self.release)
        elif reg == "KOFF":
            for v in range(8):
                if value & (1 << v) and c.v[v].active and not c.v[v].releasing:
                    c.key_off(v)
        elif reg == "EON":
            self.eon = value
            for v in range(8):
                c.v[v].echo = bool(value & (1 << v))
        elif reg == "EFB":
            c.efb = _s8(value)
        elif reg.startswith("FIR"):
            c.fir[int(reg[3])] = _s8(value)
        elif reg == "EVOLL":
            c.evol = (value, c.evol[1])
        elif reg == "EVOLR":
            c.evol = (c.evol[0], value)
        elif reg == "ESA":
            c.esa = value
        elif reg == "MVOLL":
            c.mvol = (_s8(value), c.mvol[1])
        elif reg == "MVOLR":
            c.mvol = (c.mvol[0], _s8(value))

    def events(self, trace: list[tuple[float, bytes]]):
        """Chip.render events for a whole trace."""
        return [(t, (lambda m: lambda _chip: self.apply(m))(m)) for t, m in trace]


def parse_trace(text: str, sample_rate: float = 48000) -> list[tuple[float, bytes]]:
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        out.append((int(parts[0]) / sample_rate, bytes(int(h, 16) for h in parts[1:])))
    return out
