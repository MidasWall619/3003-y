"""Root-pitch estimation for samples (YIN), so ripped instruments play in tune."""
from __future__ import annotations

import math

import numpy as np

NATIVE_RATE = 32000


def yin(x: np.ndarray, rate: int = NATIVE_RATE, fmin: float = 30.0, fmax: float = 4000.0,
        threshold: float = 0.15) -> tuple[float | None, float]:
    """Return (frequency_hz or None, confidence 0..1) for a mono signal."""
    x = np.asarray(x, dtype=np.float64)
    x = x - x.mean()
    max_lag = min(int(rate / fmin), len(x) // 2)
    min_lag = max(2, int(rate / fmax))
    if max_lag <= min_lag + 2 or not np.any(x):
        return None, 0.0
    w = len(x) - max_lag
    # difference function via FFT autocorrelation
    n = 1 << int(math.ceil(math.log2(len(x) * 2)))
    # exact windowed cross term: sum_{j<w} x[j] * x[j+tau]
    cross = np.fft.irfft(np.conj(np.fft.rfft(x[:w], n)) * np.fft.rfft(x, n), n)[:max_lag + 1]
    sq = np.concatenate([[0.0], np.cumsum(x * x)])
    e0 = sq[w]
    lags = np.arange(max_lag + 1)
    e_tau = sq[lags + w] - sq[lags]
    d = np.maximum(e0 + e_tau - 2 * cross, 0.0)
    d[0] = 0
    cmnd = np.ones_like(d)
    cs = np.cumsum(d[1:])
    cmnd[1:] = d[1:] * np.arange(1, max_lag + 1) / np.where(cs == 0, 1, cs)
    seg = cmnd[min_lag:max_lag]
    below = np.nonzero(seg < threshold)[0]
    if len(below):
        i = below[0]
        while i + 1 < len(seg) and seg[i + 1] < seg[i]:
            i += 1
    else:
        i = int(np.argmin(seg))
    tau = i + min_lag
    conf = float(max(0.0, 1.0 - cmnd[tau]))
    if 1 <= tau < max_lag:   # parabolic refinement
        a, b, c = cmnd[tau - 1], cmnd[tau], cmnd[tau + 1]
        den = a - 2 * b + c
        tau = tau + 0.5 * (a - c) / den if den else tau
    return rate / tau, conf


def detect_root(brr_data: bytes, loop_block: int | None, min_conf: float = 0.6) -> tuple[float | None, float]:
    """Estimate the sample's pitch at the native 32 kHz rate as a fractional MIDI note."""
    from . import brr
    nblocks = len(brr_data) // 9
    if loop_block is not None:
        loop_len = (nblocks - loop_block) * 16
        reps = max(1, -(-8192 // max(loop_len, 1)))
        pcm = brr.decode(brr_data, loop_block, loops=reps)
        x = pcm[loop_block * 16:]           # sustain portion only
    else:
        pcm = brr.decode(brr_data)
        x = pcm[len(pcm) // 8:]             # skip the attack transient
    x = x[:16384]
    if len(x) < 256:
        return None, 0.0
    f, conf = yin(x)
    if f is None or conf < min_conf:
        return None, conf
    return 12 * math.log2(f / 440.0) + 69, conf
