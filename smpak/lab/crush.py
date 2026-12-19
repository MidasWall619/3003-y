"""Degradation tools: xerox-of-a-xerox generations, forced BRR modes, aliasing, rot."""
from __future__ import annotations

import random

import numpy as np

from .. import audio, brr

# The S-DSP's Gaussian interpolator at unity pitch is roughly this 3-tap low-pass
# (taps from the hardware table at phase 0: 372, 1304, 372 out of 2048).
SNES_SMEAR = np.array([372, 1304, 372]) / 2048.0


def _fit16(x):
    n = len(x) // 16 * 16
    return x[:max(n, 16)] if len(x) >= 16 else np.pad(x, (0, 16 - len(x)))


def bitcrush(x: np.ndarray, min_range: int = 0, filters=(0, 1, 2, 3), overflow: bool = False,
             loop_start: int | None = None) -> tuple[bytes, int | None]:
    """Encode with forced coarse quantisation / filters / wrap glitches. x: float -1..1."""
    return brr.encode(np.clip(_fit16(x), -1, 1), loop_start=loop_start, filters=tuple(filters),
                      min_range=min_range, allow_overflow=overflow)


def alias(x: np.ndarray, rate: int, to_rate: float) -> np.ndarray:
    """Sample-and-hold decimation with *no* anti-alias filter (gritty foldover)."""
    step = rate / to_rate
    idx = np.floor(np.arange(0, len(x), step)).astype(int)
    return x[np.clip(idx, 0, len(x) - 1)]


def generations(x: np.ndarray, rate: int, passes: int = 16, rate_loss: float = 0.97,
                smear: bool = True, min_range: int = 0, overflow: bool = False,
                keep=(1, 2, 4, 8, 16)) -> dict[int, np.ndarray]:
    """Copy of a copy: each pass re-samples down/up, smears like the SNES and re-encodes to BRR.

    Returns {generation: float audio at `rate`} for the generations in `keep`.
    """
    y = np.asarray(x, dtype=np.float64)
    out = {}
    r = float(rate)
    for g in range(1, passes + 1):
        r *= rate_loss
        down = audio.resample(y, r / rate)
        y = audio.resample(down, rate / r)[:len(x)]
        if len(y) < len(x):
            y = np.pad(y, (0, len(x) - len(y)))
        if smear:
            y = np.convolve(y, SNES_SMEAR, mode="same")
        data, _ = bitcrush(y, min_range=min_range, overflow=overflow)
        y = brr.decode(data).astype(np.float64)[:len(x)] / 32768.0
        if len(y) < len(x):
            y = np.pad(y, (0, len(x) - len(y)))
        if g in keep:
            out[g] = y.copy()
    return out


def rot(data: bytes, amount: float, seed: int = 0, keep_flags: bool = True) -> bytes:
    """Corrupt BRR in ways the S-DSP still plays: shifted ranges, flipped filters, bit errors.

    amount 0..1 = probability per block. END/LOOP flags are kept so the sample
    still plays and loops — it just decays.
    """
    rnd = random.Random(seed)
    b = bytearray(data)
    for blk in range(0, len(b), 9):
        if rnd.random() >= amount:
            continue
        hdr = b[blk]
        kind = rnd.random()
        if kind < 0.4:                       # range drift (gets louder/quieter, crunchier)
            r = min(12, max(0, (hdr >> 4) + rnd.choice((-2, -1, 1, 2))))
            hdr = (r << 4) | (hdr & 0x0F)
        elif kind < 0.7:                     # predictor swap: resonant smears
            hdr = (hdr & 0xF3) | (rnd.randrange(4) << 2)
        else:                                # bit errors in the sample nibbles
            i = blk + 1 + rnd.randrange(8)
            b[i] ^= 1 << rnd.randrange(8)
        if keep_flags:
            hdr = (hdr & 0xFC) | (b[blk] & 0x03)
        b[blk] = hdr
    return bytes(b)


def rot_series(data: bytes, steps: int = 6, amount: float = 0.08, seed: int = 0) -> list[bytes]:
    """Progressively rotting versions (each builds on the last), for slots or scanning."""
    out, cur = [], data
    for i in range(steps):
        cur = rot(cur, amount, seed + i)
        out.append(cur)
    return out
