"""Wavetables → transwave groups.

A wavetable (Serum-style WAV of N single-cycle frames, or a folder of single-cycle
WAVs) becomes N looping one-cycle BRR samples in consecutive slots. The plug-in's
Position knob (scan mode Manual) then morphs through them while a note is held.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass

import numpy as np

from .. import audio, brr

NATIVE = 32000


@dataclass
class Wavetable:
    frames: list[bytes]          # BRR, each one cycle that loops on itself
    cycle: int                   # samples per cycle (multiple of 16)
    root: float                  # MIDI note heard at native pitch (32000 / cycle Hz)
    source_frames: int
    notes: list[str]

    @property
    def size(self) -> int:
        return sum(len(f) for f in self.frames)

    @property
    def highest_note(self) -> float:
        """The S-DSP pitch register tops out just under 4x the native rate."""
        return self.root + 12 * math.log2(0x3FFF / 0x1000)


def detect_frame_size(n: int, tagged: int | None) -> int:
    if tagged:
        return tagged
    for size in (2048, 1024, 512, 256):
        if n % size == 0 and n // size >= 2:
            return size
    return n            # a single cycle


def split_frames(x: np.ndarray, frame_size: int) -> np.ndarray:
    n = len(x) // frame_size
    if n < 1:
        raise ValueError("audio is shorter than one frame")
    return np.asarray(x[:n * frame_size], dtype=np.float64).reshape(n, frame_size)


def load_frames(path: str, frame_size: int | None = None) -> tuple[np.ndarray, list[str]]:
    """Frames from a wavetable WAV, or from a folder of single-cycle WAVs (sorted by name)."""
    notes = []
    if os.path.isdir(path):
        files = sorted(f for f in os.listdir(path) if f.lower().endswith((".wav", ".wave")))
        if not files:
            raise ValueError("no WAV files in that folder")
        cycles = [audio.read_wav(os.path.join(path, f)).samples for f in files]
        size = max(len(c) for c in cycles)
        frames = np.stack([resample_cycle(c, size) for c in cycles])
        notes.append(f"{len(files)} single-cycle files")
        return frames, notes
    w = audio.read_wav(path)
    size = detect_frame_size(len(w.samples), frame_size or w.frame_size)
    if w.frame_size and not frame_size:
        notes.append(f"wavetable tag: {w.frame_size}-sample frames")
    return split_frames(w.samples, size), notes


def resample_cycle(cycle: np.ndarray, n: int) -> np.ndarray:
    """Periodic (FFT) resampling: the result still loops perfectly, band-limited to n/2 harmonics."""
    c = np.asarray(cycle, dtype=np.float64)
    spec = np.fft.rfft(c)
    out = np.zeros(n // 2 + 1, dtype=complex)
    k = min(len(spec), len(out))
    out[:k] = spec[:k]
    if n % 2 == 0 and k == len(out):
        out[-1] = out[-1].real          # Nyquist bin must be real
    return np.fft.irfft(out, n) * (n / len(c))


def pick_frames(frames: np.ndarray, count: int, interpolate: bool = True) -> np.ndarray:
    """Reduce (or expand) to `count` frames evenly across the table, crossfading between neighbours."""
    n = len(frames)
    if count >= n and not interpolate:
        return frames
    pos = np.linspace(0, n - 1, count)
    lo = np.floor(pos).astype(int)
    hi = np.minimum(lo + 1, n - 1)
    t = (pos - lo)[:, None]
    if not interpolate:
        return frames[np.round(pos).astype(int)]
    return frames[lo] * (1 - t) + frames[hi] * t


def build(frames: np.ndarray, count: int = 32, cycle: int = 128, interpolate: bool = True,
          max_bytes: int | None = None) -> Wavetable:
    notes = []
    if cycle % 16 or cycle < 16:
        raise ValueError("cycle length must be a multiple of 16")
    count = max(1, min(count, 200))
    per = cycle // 16 * 9
    if max_bytes and count * per > max_bytes:
        count = max(1, max_bytes // per)
        notes.append(f"memory budget: {count} frames")
    sel = pick_frames(frames, count, interpolate)
    sel = np.stack([resample_cycle(f, cycle) for f in sel])
    sel = sel - sel.mean(axis=1, keepdims=True)                      # no DC: avoids thumps when morphing
    peak = np.max(np.abs(sel)) or 1.0
    sel = sel / peak * 0.9                                           # one gain for all: keeps the table's dynamics
    # Every loop's first block must use BRR filter 0 (so grain switches are click-free), which is
    # the coarsest mode. Start every cycle at the same phase where that block is quietest in all
    # frames: same phase keeps the frames aligned, quiet makes the coarse block's error tiny (+7-16 dB).
    blk = np.lib.stride_tricks.sliding_window_view(np.concatenate([sel, sel[:, :15]], axis=1), 16, axis=1)
    worst = np.abs(blk).max(axis=2).max(axis=0)[:cycle]
    rot = int(np.argmin(worst))
    sel = np.roll(sel, -rot, axis=1)
    out = []
    for f in sel:
        data, _ = brr.encode(f, loop_start=0)
        out.append(data)
    root = 12 * math.log2((NATIVE / cycle) / 440) + 69
    notes.append(f"{count} frames × {cycle} samples ({NATIVE / cycle:.0f} Hz at native pitch)")
    return Wavetable(out, cycle, root, len(frames), notes)
