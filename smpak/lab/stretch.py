"""Extreme time-stretching for the SNES.

Two engines:
  * grain tables — a sound sliced into self-looping grains, one directory slot
    each. On the cart a voice repeats the current grain until its SRCN moves on,
    so scanning slowly stretches and stopping freezes forever (pitch is separate).
  * paulstretch — offline spectral smear by any factor into a seamless loop.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .. import audio, brr
from ..pitch import yin

NATIVE = 32000


@dataclass
class GrainTable:
    grains: list[bytes]          # BRR, each loops from block 0 (whole grain)
    grain_seconds: float         # duration of one grain at the root pitch
    root: float                  # MIDI note heard when played at native pitch
    stored_rate: float
    source_seconds: float
    notes: list[str]

    @property
    def size(self) -> int:
        return sum(len(g) for g in self.grains)


def _loopable(seg: np.ndarray, lead: np.ndarray, fade: int) -> np.ndarray:
    """Make `seg` loop seamlessly: its tail fades into the audio that precedes its start."""
    out = seg.copy()
    fade = min(fade, len(seg) // 2, len(lead))
    if fade > 1:
        t = np.linspace(0, 1, fade, endpoint=False)
        fin, fout = np.sin(t * np.pi / 2), np.cos(t * np.pi / 2)   # equal-power
        out[-fade:] = seg[-fade:] * fout + lead[-fade:] * fin
    return out


def grain_table(x: np.ndarray, rate: int, grain_ms: float = 60.0, pitched: bool | None = None,
                crossfade: float = 0.3, target_rate: int = NATIVE, max_grains: int = 128,
                max_bytes: int | None = None, root: float | None = None) -> GrainTable:
    """Slice x into self-looping BRR grains for hardware scanning/freezing."""
    notes = []
    x = np.asarray(x, dtype=np.float64)
    peak = np.max(np.abs(x)) or 1.0
    x = x / peak * 0.94
    src_seconds = len(x) / rate
    # pitch: pitch-synchronous grains make freezes sound like a clean held note
    f0, conf = yin(x[len(x) // 8:len(x) // 8 + 16384], rate)
    if pitched is None:
        pitched = f0 is not None and conf > 0.8
    if root is None:
        root = 12 * math.log2(f0 / 440) + 69 if (f0 and conf > 0.6) else 60.0
    out_rate = float(min(target_rate, NATIVE))
    G = max(16, int(round(grain_ms / 1000 * out_rate / 16)) * 16)
    ratio = out_rate / rate
    if pitched and f0:
        period = out_rate / f0
        k = max(1, round(G / period))
        # resample so k periods are exactly G samples: every grain loops on a cycle boundary
        ratio *= G / (k * period)
        out_rate = rate * ratio
        notes.append(f"pitch-synchronous: {k} cycles of {f0:.1f} Hz per grain")
    y = audio.resample(x, ratio)
    n = len(y) // G
    if n < 1:
        raise ValueError("sound is shorter than one grain")
    hop = 1
    if n > max_grains:
        hop = math.ceil(n / max_grains)
        notes.append(f"long sound: using every {hop}th grain ({n} → {n // hop})")
    if max_bytes:
        per = brr.brr_size(G)
        fit = max(1, max_bytes // per)
        if n // hop > fit:
            hop = math.ceil(n / fit)
            notes.append(f"memory budget: every {hop}th grain")
    fade = int(G * crossfade)
    grains = []
    for i in range(0, n, hop):
        s = i * G
        seg = y[s:s + G]
        lead = y[max(0, s - fade):s]
        if len(lead) < fade:
            lead = np.concatenate([np.zeros(fade - len(lead)), lead])
        g = _loopable(seg, lead, fade if not pitched else min(fade, G // 4))
        data, _ = brr.encode(np.clip(g, -1, 1), loop_start=0)
        grains.append(data)
    root_native = root + 12 * math.log2(NATIVE / out_rate)
    return GrainTable(grains, G / out_rate, root_native, out_rate, src_seconds, notes)


def scan_positions(n_grains: int, grain_seconds: float, speed: float, seconds: float,
                   start: float = 0.0, loop: bool = True) -> list[tuple[float, int]]:
    """(time, grain index) changes for scanning at `speed` × the original tempo.

    speed 1 = original speed, 0.01 = 100× stretch, 0 = freeze on `start`.
    `start` is a 0..1 position in the table.
    """
    src_len = n_grains * grain_seconds
    events, last = [], None
    t = 0.0
    step = grain_seconds / 4
    while t <= seconds:
        p = start * src_len + speed * t
        p = p % src_len if loop else min(p, src_len - 1e-9)
        g = min(int(p / grain_seconds), n_grains - 1)
        if g != last:
            events.append((t, g))
            last = g
        t += step
    return events


def paulstretch(x: np.ndarray, rate: int, stretch: float, window_s: float = 0.25,
                out_seconds: float | None = None, seed: int = 1) -> np.ndarray:
    """Spectral extreme time-stretch (Paul Nasca's algorithm). Returns float mono at `rate`."""
    rng = np.random.default_rng(seed)
    x = np.asarray(x, dtype=np.float64)
    W = max(256, 1 << int(round(math.log2(window_s * rate))))
    win = (1 - np.linspace(-1, 1, W) ** 2) ** 1.25
    hop_out = W // 2
    hop_in = hop_out / max(stretch, 1e-6)
    total = int(out_seconds * rate) if out_seconds else int(len(x) * stretch)
    x = np.concatenate([np.zeros(W // 2), x, np.zeros(W)])
    out = np.zeros(total + W)
    pos, o = 0.0, 0
    while o < total:
        i = int(pos) % max(1, len(x) - W)
        frame = x[i:i + W] * win
        mag = np.abs(np.fft.rfft(frame))
        ph = rng.uniform(0, 2 * np.pi, len(mag))
        seg = np.fft.irfft(mag * np.exp(1j * ph), W) * win
        out[o:o + W] += seg
        o += hop_out
        pos += hop_in
    out = out[:total]
    pk = np.max(np.abs(out)) or 1.0
    return out / pk * 0.9


def make_seamless(y: np.ndarray, fade_s: float, rate: int) -> np.ndarray:
    """Crossfade the end into the start so the whole thing loops without a seam."""
    f = min(int(fade_s * rate), len(y) // 3)
    if f < 2:
        return y
    body = y[:-f].copy()
    t = np.linspace(0, 1, f, endpoint=False)
    body[:f] = y[:f] * np.sin(t * np.pi / 2) + y[-f:] * np.cos(t * np.pi / 2)
    return body


def texture(x: np.ndarray, rate: int, stretch: float, seconds: float, window_s: float = 0.25,
            target_rate: int = 16000, root: float | None = None) -> audio.PreparedSample:
    """An extreme-stretched, seamlessly looping texture, ready for a slot."""
    if root is None:   # judge pitch on the source; a smeared texture fools detectors
        f0, conf = yin(np.asarray(x)[len(x) // 8:len(x) // 8 + 16384], rate)
        root = 12 * math.log2(f0 / 440) + 69 if (f0 and conf > 0.6) else 60.0
    y = paulstretch(x, rate, stretch, window_s, out_seconds=seconds + 0.5)
    y = make_seamless(y, 0.5, rate)
    wav = audio.WavData(rate, y)
    opt = audio.PrepOptions(loop_start=0, loop_end=len(y), target_rate=target_rate,
                            root=root, normalize_db=-1.0, pad=False)
    return audio.prepare(wav, opt)


def echo_freeze_settings(edl: int = 15) -> dict:
    """Echo registers for a near-infinite hold: loop gain (129/128)·(127/128) = 0.99994 per pass."""
    return {"edl": edl, "efb": 127, "fir": [127, 2, 0, 0, 0, 0, 0, 0]}
