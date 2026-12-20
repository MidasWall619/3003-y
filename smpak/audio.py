"""WAV I/O and the sample-preparation pipeline (trim, loop fitting, resample, BRR)."""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np

from . import brr
from .pitch import yin

NATIVE_RATE = 32000


class AudioError(ValueError):
    pass


# ------------------------------------------------------------------ WAV I/O

@dataclass
class WavData:
    rate: int
    samples: np.ndarray                 # float64 mono, -1..1
    loop: tuple[int, int] | None = None  # from a 'smpl' chunk: (start, end_exclusive)
    root_note: float | None = None       # from a 'smpl' chunk
    frame_size: int | None = None        # wavetable frame size from a Serum-style 'clm ' chunk


def read_wav(path) -> WavData:
    raw = open(path, "rb").read()
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise AudioError("not a RIFF/WAVE file")
    pos, fmt, data, smpl, clm = 12, None, None, None, None
    while pos + 8 <= len(raw):
        cid, size = raw[pos:pos + 4], struct.unpack_from("<I", raw, pos + 4)[0]
        body = raw[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            fmt = body
        elif cid == b"data":
            data = body
        elif cid == b"smpl":
            smpl = body
        elif cid == b"clm ":
            clm = body
        pos += 8 + size + (size & 1)
    if fmt is None or data is None:
        raise AudioError("WAV is missing its fmt or data chunk")
    tag, ch, rate = struct.unpack_from("<HHI", fmt, 0)
    bits = struct.unpack_from("<H", fmt, 14)[0]
    if tag == 0xFFFE and len(fmt) >= 26:          # WAVE_FORMAT_EXTENSIBLE
        tag = struct.unpack_from("<H", fmt, 24)[0]
    width = bits // 8
    frames = len(data) // (width * ch)
    data = data[:frames * width * ch]
    if tag == 1:
        if bits == 8:
            x = (np.frombuffer(data, np.uint8).astype(np.float64) - 128) / 128
        elif bits == 16:
            x = np.frombuffer(data, "<i2") / 32768.0
        elif bits == 24:
            b = np.frombuffer(data, np.uint8).reshape(-1, 3).astype(np.int32)
            v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
            x = np.where(v & 0x800000, v - 0x1000000, v) / 8388608.0
        elif bits == 32:
            x = np.frombuffer(data, "<i4") / 2147483648.0
        else:
            raise AudioError(f"unsupported PCM bit depth {bits}")
    elif tag == 3:
        x = np.frombuffer(data, "<f4" if bits == 32 else "<f8").astype(np.float64)
    else:
        raise AudioError(f"unsupported WAV encoding (format tag {tag})")
    x = x.reshape(-1, ch).mean(axis=1) if ch > 1 else x.astype(np.float64)
    loop = root = None
    if smpl is not None and len(smpl) >= 36:
        unity, fraction = struct.unpack_from("<II", smpl, 12)
        nloops = struct.unpack_from("<I", smpl, 28)[0]
        root = unity + fraction / 2 ** 32
        if nloops and len(smpl) >= 36 + 24:
            ls, le = struct.unpack_from("<II", smpl, 36 + 8)
            if le > ls:
                loop = (ls, min(le + 1, len(x)))   # smpl end is inclusive
    frame_size = None
    if clm is not None:                      # Serum writes e.g. "<!>2048 ..." into a 'clm ' chunk
        import re
        m = re.search(rb"<!>(\d+)", clm)
        if m and 16 <= int(m.group(1)) <= 1 << 16:
            frame_size = int(m.group(1))
    return WavData(rate, x, loop, root, frame_size)


def write_wav(path, pcm: np.ndarray, rate: int = NATIVE_RATE) -> None:
    pcm = np.asarray(pcm)
    if pcm.dtype.kind == "f":
        pcm = np.clip(np.round(pcm * 32767), -32768, 32767)
    pcm = pcm.astype("<i2").tobytes()
    hdr = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    hdr += b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    hdr += b"data" + struct.pack("<I", len(pcm))
    with open(path, "wb") as f:
        f.write(hdr + pcm)


# ------------------------------------------------------------------ DSP helpers

def resample(x: np.ndarray, ratio: float) -> np.ndarray:
    """Band-limited resample by ratio (out_rate / in_rate)."""
    if abs(ratio - 1.0) < 1e-9:
        return x.copy()
    try:
        from scipy.signal import resample_poly
        fr = Fraction(ratio).limit_denominator(4096)
        if abs(fr.numerator / fr.denominator - ratio) < 1e-7:
            return resample_poly(x, fr.numerator, fr.denominator)
    except ImportError:
        pass
    # Windowed-sinc fallback for arbitrary ratios.
    n_out = int(round(len(x) * ratio))
    t = np.arange(n_out) / ratio
    cutoff = min(1.0, ratio)
    half = 16
    out = np.zeros(n_out)
    base = np.floor(t).astype(int)
    for k in range(-half + 1, half + 1):
        idx = base + k
        valid = (idx >= 0) & (idx < len(x))
        d = t - idx
        w = cutoff * np.sinc(cutoff * d) * (0.5 + 0.5 * np.cos(np.pi * d / half))
        out += np.where(valid, x[np.clip(idx, 0, len(x) - 1)] * w, 0.0)
    return out


def _parse_time(v, rate: int) -> int:
    """Accept sample counts ('1200'), seconds ('1.25s') or milliseconds ('40ms')."""
    if isinstance(v, (int, np.integer)):
        return int(v)
    s = str(v).strip().lower()
    if s.endswith("ms"):
        return int(round(float(s[:-2]) * rate / 1000))
    if s.endswith("s"):
        return int(round(float(s[:-1]) * rate))
    return int(float(s))


# ------------------------------------------------------------------ pipeline

@dataclass
class PrepOptions:
    trim_start: str | int | None = None
    trim_end: str | int | None = None
    auto_trim_db: float | None = None          # strip leading/trailing silence below this level
    loop_start: str | int | None = None        # in source time; None = use WAV smpl loop if present
    loop_end: str | int | None = None
    no_loop: bool = False
    loop_fit: str = "resample"                 # 'resample' (exact, pitch-compensated) or 'snap'
    target_rate: int = NATIVE_RATE             # store at a lower rate to save ARAM
    max_bytes: int | None = None               # lower the rate automatically to fit this budget
    gain_db: float = 0.0
    normalize_db: float | None = -0.5
    fade_in_ms: float = 0.0
    fade_out_ms: float = 0.0
    root: float | None = None                  # MIDI note of the source recording; None = detect
    pad: bool = True                           # zero block in front (cart encodes block 0 lossily)


@dataclass
class PreparedSample:
    brr: bytes
    loop_block: int | None
    root: float                 # pitch at native 32 kHz playback (fractional MIDI note)
    root_detected: bool
    stored_rate: float
    notes: list[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        return len(self.brr)


def prepare(wav: WavData, opt: PrepOptions) -> PreparedSample:
    notes: list[str] = []
    x, rate = wav.samples.astype(np.float64), wav.rate
    if not len(x):
        raise AudioError("WAV has no audio")

    # --- loop points in source coordinates (before trimming)
    loop = None
    if not opt.no_loop:
        if opt.loop_start is not None:
            ls = _parse_time(opt.loop_start, rate)
            le = _parse_time(opt.loop_end, rate) if opt.loop_end is not None else len(x)
            loop = (ls, le)
        elif wav.loop:
            loop = wav.loop
            notes.append(f"using loop from WAV smpl chunk ({loop[0]}..{loop[1]})")

    # --- trim
    a = _parse_time(opt.trim_start, rate) if opt.trim_start is not None else 0
    b = _parse_time(opt.trim_end, rate) if opt.trim_end is not None else len(x)
    if opt.auto_trim_db is not None:
        thr = 10 ** (opt.auto_trim_db / 20) * max(np.max(np.abs(x)), 1e-12)
        loud = np.nonzero(np.abs(x) > thr)[0]
        if len(loud):
            a, b = max(a, int(loud[0])), min(b, int(loud[-1]) + 1)
    if loop:
        b = loop[1]          # anything after the loop end is never heard
        a = min(a, loop[0])
    a, b = max(0, a), min(len(x), b)
    if b - a < 16:
        raise AudioError("sample is empty after trimming")
    x = x[a:b]
    if loop:
        loop = (loop[0] - a, loop[1] - a)
        if not 0 <= loop[0] < loop[1] <= len(x):
            raise AudioError("loop points fall outside the trimmed sample")

    # --- level
    x = x * 10 ** (opt.gain_db / 20)
    if opt.normalize_db is not None and np.max(np.abs(x)) > 0:
        x = x * (10 ** (opt.normalize_db / 20) / np.max(np.abs(x)))
    if np.max(np.abs(x)) > 1.0:
        notes.append("clipped: peak above 0 dBFS after gain")
        x = np.clip(x, -1, 1)

    # --- fades (never across the loop region, which would make the loop pulse)
    fi = int(opt.fade_in_ms * rate / 1000)
    if fi:
        fi = min(fi, len(x), loop[0] if loop else len(x))
        x[:fi] *= np.linspace(0, 1, fi, endpoint=False)
    fo = int(opt.fade_out_ms * rate / 1000)
    if fo and not loop:
        fo = min(fo, len(x))
        x[-fo:] *= np.linspace(1, 0, fo)

    # --- pitch reference at source rate
    root_detected = False
    src_root = opt.root if opt.root is not None else wav.root_note
    # Many tools write a 'smpl' chunk with unity note 60 whether or not it's true.
    suspect_default = opt.root is None and wav.root_note == 60.0
    if src_root is None or suspect_default:
        seg = x[loop[0]:loop[1]] if loop else x[len(x) // 8:]
        if loop and len(seg) < 4096:
            seg = np.tile(seg, -(-4096 // len(seg)))
        f, conf = yin(seg[:16384], rate)
        if f is not None and conf >= 0.6:
            detected = 12 * math.log2(f / 440) + 69
            if suspect_default and abs(detected - 60) < 0.5:
                pass                                   # the tag was right after all
            else:
                if suspect_default:
                    notes.append("WAV tag says C4 (a common default); using the detected pitch instead")
                src_root, root_detected = detected, True
                notes.append(f"detected pitch {f:.1f} Hz (confidence {conf:.2f})")
        elif src_root is None:
            src_root = 60.0
            notes.append("no clear pitch found; root set to C4 (60) — tune by ear")

    # --- choose the storage rate
    out_rate = float(min(opt.target_rate, NATIVE_RATE))
    if opt.max_bytes:
        est = brr.brr_size(int(len(x) * out_rate / rate) + 48)
        if est > opt.max_bytes:
            out_rate = out_rate * opt.max_bytes / est * 0.98
            notes.append(f"rate lowered to {out_rate:.0f} Hz to fit {opt.max_bytes} bytes")
    ratio = out_rate / rate

    # --- loop fitting: loop length must be a whole number of 16-sample blocks
    if loop:
        loop_len_out = (loop[1] - loop[0]) * ratio
        blocks = max(1, int(round(loop_len_out / 16)))
        if opt.loop_fit == "resample":
            ratio = ratio * (blocks * 16) / loop_len_out
            out_rate = rate * ratio
        y = resample(x, ratio)
        ls = int(round(loop[0] * ratio))
        if opt.loop_fit == "snap":
            notes.append("loop end snapped to a 16-sample boundary (may click)")
        y = y[:ls + blocks * 16]
        if len(y) < ls + blocks * 16:       # resampler rounding
            y = np.concatenate([y, y[ls:ls + (ls + blocks * 16 - len(y))]])
        # Front padding so the loop start lands exactly on a block boundary.
        pre = (-ls) % 16 + (16 if opt.pad else 0)
        y = np.concatenate([np.zeros(pre), y])
        loop_start = ls + pre
    else:
        y = resample(x, ratio)
        pre = 16 if opt.pad else 0
        post = (-(len(y) + pre)) % 16 + (32 if opt.pad else 0)  # cart ignores the last 28 samples
        y = np.concatenate([np.zeros(pre), y, np.zeros(post)])
        loop_start = None

    data, loop_block = brr.encode(np.clip(y, -1, 1), loop_start)
    # Playing back at 32 kHz a sample stored at out_rate shifts it up by log2(32000/out_rate) octaves.
    root = src_root + 12 * math.log2(NATIVE_RATE / out_rate)
    if out_rate < NATIVE_RATE - 0.5:
        notes.append(f"stored at {out_rate:.0f} Hz")
    return PreparedSample(data, loop_block, root, root_detected, out_rate, notes)
