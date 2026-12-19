"""SNES BRR (Bit Rate Reduction) codec.

The decoder is bit-exact with the S-DSP (follows blargg's snes_spc). The
encoder does an exhaustive per-block search over the four filters and the
thirteen valid ranges, simulating the hardware decoder so the history it
predicts from is exactly what the console will have, and it rejects choices
that would hit the S-DSP's 15-bit wrap-around ("BRR overflow click").
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

try:                                   # optional C fast path (bit-exact twin of _encode_python)
    from . import _brrenc
except ImportError:                    # pragma: no cover - depends on the build
    _brrenc = None

BLOCK_SAMPLES = 16
BLOCK_BYTES = 9
FLAG_END = 0x01
FLAG_LOOP = 0x02


class BRRError(ValueError):
    pass


def _clamp16(v: int) -> int:
    return -32768 if v < -32768 else 32767 if v > 32767 else v


def _wrap16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def _filter_term(filt: int, p1: int, p2_raw: int) -> int:
    """Prediction added to the shifted nibble. p1/p2_raw are stored (doubled) samples."""
    p2 = p2_raw >> 1
    if filt == 0:
        return 0
    if filt == 1:
        return (p1 >> 1) + ((-p1) >> 5)
    if filt == 2:
        return p1 - p2 + (p2 >> 4) + ((p1 * -3) >> 6)
    return p1 - p2 + ((p1 * -13) >> 7) + ((p2 * 3) >> 4)


def decode_block(block: bytes, p1: int, p2: int) -> tuple[list[int], int, int]:
    header = block[0]
    shift = header >> 4
    filt = (header >> 2) & 3
    out = []
    for i in range(16):
        byte = block[1 + i // 2]
        nib = (byte >> 4) if i % 2 == 0 else (byte & 0xF)
        s = nib - 16 if nib & 8 else nib
        s = (s << shift) >> 1
        if shift >= 0xD:
            s = -2048 if s < 0 else 0
        s += _filter_term(filt, p1, p2)
        s = _wrap16(_clamp16(s) * 2)
        p2, p1 = p1, s
        out.append(s)
    return out, p1, p2


@dataclass
class BRRInfo:
    num_blocks: int
    loop_block: int | None     # set when the final block has the loop flag


def scan(ram: bytes, start: int, loop_addr: int | None = None, max_blocks: int = 7282) -> BRRInfo:
    """Walk BRR blocks from `start` until the end flag. Raises BRRError if invalid."""
    addr = start
    for n in range(max_blocks):
        if addr + BLOCK_BYTES > len(ram):
            raise BRRError("sample runs off the end of RAM")
        header = ram[addr]
        if header & FLAG_END:
            loop_block = None
            if header & FLAG_LOOP and loop_addr is not None:
                off = loop_addr - start
                if off < 0 or off % BLOCK_BYTES or off // BLOCK_BYTES > n:
                    raise BRRError("loop address is not a block inside the sample")
                loop_block = off // BLOCK_BYTES
            return BRRInfo(n + 1, loop_block)
        addr += BLOCK_BYTES
    raise BRRError("no end flag found")


def decode(brr: bytes, loop_block: int | None = None, loops: int = 0) -> np.ndarray:
    """Decode BRR bytes to int16 PCM, optionally playing the loop `loops` extra times."""
    if len(brr) % BLOCK_BYTES:
        raise BRRError("BRR data length is not a multiple of 9")
    out: list[int] = []
    p1 = p2 = 0
    nblocks = len(brr) // BLOCK_BYTES
    order = list(range(nblocks))
    if loop_block is not None and loops > 0:
        order += list(range(loop_block, nblocks)) * loops
    for b in order:
        samples, p1, p2 = decode_block(brr[b * 9:(b + 1) * 9], p1, p2)
        out.extend(samples)
    return np.asarray(out, dtype=np.int16)


# ------------------------------------------------------------------ encoder

# All (filter, range) candidates. Ranges 13-15 are invalid on hardware.
_CANDS = np.array([(f, r) for f in range(4) for r in range(13)], dtype=np.int64)
_CF, _CR = _CANDS[:, 0], _CANDS[:, 1]


def _filter_term_vec(filt, p1, p2_raw):
    p2 = p2_raw >> 1
    t1 = (p1 >> 1) + ((-p1) >> 5)
    t2 = p1 - p2 + (p2 >> 4) + ((p1 * -3) >> 6)
    t3 = p1 - p2 + ((p1 * -13) >> 7) + ((p2 * 3) >> 4)
    return np.where(filt == 0, 0, np.where(filt == 1, t1, np.where(filt == 2, t2, t3)))


def _nibble_value(n, r):
    return (n << r) >> 1


def _encode_block(x: np.ndarray, p1: int, p2: int, allowed_filters: tuple[int, ...],
                  min_range: int = 0, max_range: int = 12, allow_overflow: bool = False):
    """Pick the best (filter, range, nibbles) for 16 int16 samples given decoder history."""
    mask = np.isin(_CF, allowed_filters) & (_CR >= min_range) & (_CR <= max_range)
    filt, rng = _CF[mask], _CR[mask]
    k = len(filt)
    P1 = np.full(k, p1, dtype=np.int64)
    P2 = np.full(k, p2, dtype=np.int64)
    err = np.zeros(k, dtype=np.int64)
    bad = np.zeros(k, dtype=bool)
    nibs = np.zeros((k, 16), dtype=np.int64)
    for i in range(16):
        target = int(x[i])
        pred = _filter_term_vec(filt, P1, P2)
        # stored sample = 2 * s, so aim s at target / 2
        want = (target >> 1) - pred
        step = np.exp2(rng - 1.0)          # nibble n decodes to ~ n * 2^(r-1)
        n0 = np.clip(np.round(want / step).astype(np.int64), -8, 7)
        best_s = None
        best_e = None
        best_n = None
        for dn in (-1, 0, 1):
            n = np.clip(n0 + dn, -8, 7)
            s = _nibble_value(n, rng) + pred
            s = np.clip(s, -32768, 32767)
            overflow = (s > 16383) | (s < -16384)   # would wrap when doubled
            if allow_overflow:                       # keep the hardware's wrap-around glitch
                out = ((s * 2 + 32768) & 0xFFFF) - 32768
                overflow = np.zeros_like(overflow)
            else:
                out = s * 2
            e = (out - target) ** 2 + np.where(overflow, 1 << 40, 0)
            if best_e is None:
                best_s, best_e, best_n = out, e, n
            else:
                better = e < best_e
                best_s = np.where(better, out, best_s)
                best_e = np.where(better, e, best_e)
                best_n = np.where(better, n, best_n)
        bad |= best_e >= (1 << 40)
        err += best_e
        nibs[:, i] = best_n
        P2, P1 = P1, best_s
    err = np.where(bad, np.iinfo(np.int64).max, err)
    j = int(np.argmin(err))
    return int(filt[j]), int(rng[j]), [int(v) for v in nibs[j]]


def encode(pcm, loop_start: int | None = None, first_block_filter0: bool = True,
           stable_loop: bool = True, filters: tuple[int, ...] = (0, 1, 2, 3), min_range: int = 0,
           max_range: int = 12, allow_overflow: bool = False) -> tuple[bytes, int | None]:
    """Encode int16 PCM (length must be a multiple of 16) to BRR.

    loop_start: sample index of the loop start (multiple of 16) — the loop runs
    to the end of the data. Returns (brr_bytes, loop_block_index).

    Sound-design knobs: `filters` restricts the predictor filters (forcing 2/3 adds
    resonant artefacts), `min_range` forces coarse quantisation (bit-crush), and
    `allow_overflow` lets the S-DSP's 15-bit wrap-around glitches through.
    """
    x = np.asarray(pcm)
    if x.dtype.kind == "f":
        x = np.clip(np.round(x * 32767.0), -32768, 32767)
    x = x.astype(np.int64)
    n = len(x)
    if n == 0 or n % BLOCK_SAMPLES:
        raise BRRError("PCM length must be a non-zero multiple of 16 samples")
    loop_block = None
    if loop_start is not None:
        if loop_start % BLOCK_SAMPLES or not 0 <= loop_start < n:
            raise BRRError("loop start must be a multiple of 16 inside the sample")
        loop_block = loop_start // BLOCK_SAMPLES
    filters = tuple(filters)
    if _brrenc is not None and not _force_python:
        mask = sum(1 << f for f in filters)
        data = _brrenc.encode(np.clip(x, -32768, 32767).astype("<i2").tobytes(),
                              -1 if loop_block is None else loop_block, bool(first_block_filter0),
                              bool(stable_loop), mask, min_range, max_range, bool(allow_overflow))
        return data, loop_block
    nblocks = n // BLOCK_SAMPLES
    out = bytearray()
    p1 = p2 = 0
    for b in range(nblocks):
        allowed = tuple(filters)
        if (b == 0 and first_block_filter0) or (b == loop_block and stable_loop):
            # Filter 0 has no history dependence: identical output whether the
            # block is reached from key-on, from the previous block, or by looping.
            allowed = (0,)
        filt, rng, nibs = _encode_block(x[b * 16:(b + 1) * 16], p1, p2, allowed,
                                        min_range if allowed != (0,) else min(min_range, 12), max_range,
                                        allow_overflow)
        flags = 0
        if b == nblocks - 1:
            flags |= FLAG_END
            if loop_block is not None:
                flags |= FLAG_LOOP
        block = bytearray([(rng << 4) | (filt << 2) | flags])
        for i in range(0, 16, 2):
            block.append(((nibs[i] & 0xF) << 4) | (nibs[i + 1] & 0xF))
        _, p1, p2 = decode_block(bytes(block), p1, p2)
        out += block
    return bytes(out), loop_block


_force_python = False      # tests flip this to compare both encoders


SILENT_LOOP_BLOCK = bytes([FLAG_LOOP | FLAG_END] + [0] * 8)


def brr_size(num_samples: int) -> int:
    return -(-num_samples // BLOCK_SAMPLES) * BLOCK_BYTES
