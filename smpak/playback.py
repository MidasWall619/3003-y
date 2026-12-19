"""Approximate cart playback for auditioning samples on the computer."""
from __future__ import annotations

import numpy as np

from . import brr

NATIVE_RATE = 32000
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_name(n: float | None, cents: bool = True) -> str:
    if n is None:
        return "?"
    r = int(round(n))
    name = f"{NOTE_NAMES[r % 12]}{r // 12 - 1}"
    c = int(round((n - r) * 100))
    return f"{name}{c:+d}c" if cents and c else name


def render(brr_data: bytes, loop_block: int | None, root: float, note: float, seconds: float,
           out_rate: int = NATIVE_RATE) -> np.ndarray:
    """Play `brr_data` at MIDI `note` the way the S-DSP would (14-bit pitch, linear interp).

    Returns float64 mono at `out_rate`, -1..1.
    """
    ratio = 2 ** ((note - root) / 12)
    pitch = min(int(round(ratio * 0x1000)), 0x3FFF)          # hardware pitch register limit
    step = pitch / 0x1000 * NATIVE_RATE / out_rate
    n_out = int(seconds * out_rate)
    loops = 0
    if loop_block is not None:
        nb = len(brr_data) // brr.BLOCK_BYTES
        loop_len = max((nb - loop_block) * 16, 1)
        loops = int(n_out * step / loop_len) + 2
    src = brr.decode(brr_data, loop_block, loops).astype(np.float64)
    if len(src) < 2:
        return np.zeros(0)
    pos = np.arange(n_out) * step
    pos = pos[pos < len(src) - 1]
    i = pos.astype(int)
    fr = pos - i
    return (src[i] * (1 - fr) + src[i + 1] * fr) / 32768.0
