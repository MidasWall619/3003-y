"""Find BRR samples inside a SNES ROM (no sample directory needed).

Games store their instruments as raw BRR somewhere in the ROM, to be copied into
the sound RAM. We look for them directly:
  1. vectorised scan of all 9 block alignments for runs of well-formed BRR
     headers that end on an END flag;
  2. trim junk in front (zero padding, stray blocks), prefer starts on filter 0;
  3. judge how audio-like each candidate is (envelope smoothness, no 15-bit
     wrap glitches, not silent/clipped) and rank;
  4. guess the loop point for looped samples and the root pitch.
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass

import numpy as np

from . import brr
from .pitch import detect_root


@dataclass
class RomSample:
    offset: int                  # file offset of the first block
    brr: bytes
    loop_block: int | None       # guessed (the real loop lives in the game's sound driver)
    loop_confidence: float
    root: float | None
    confidence: float            # pitch confidence
    score: float
    peak: int
    suspicious: str | None = None

    # RippedSample-compatible bits, so the SPC browser can show these too
    @property
    def source_index(self) -> int:
        return self.offset

    @property
    def start(self) -> int:
        return self.offset

    @property
    def used_by_voice(self) -> bool:
        return False

    @property
    def num_samples(self) -> int:
        return len(self.brr) // 9 * 16

    @property
    def looped(self) -> bool:
        return self.loop_block is not None

    def pcm(self, loops: int = 0) -> np.ndarray:
        return brr.decode(self.brr, self.loop_block, loops)


def read_rom(path_or_bytes) -> tuple[bytes, str]:
    """ROM bytes (unzipping .zip if needed) and the internal game title if found."""
    if isinstance(path_or_bytes, (bytes, bytearray)):
        data = bytes(path_or_bytes)
    else:
        data = open(path_or_bytes, "rb").read()
        if data[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = [n for n in z.namelist() if n.lower().endswith((".sfc", ".smc", ".fig", ".swc", ".bin"))]
                if not names:
                    raise ValueError("no SNES ROM inside that zip")
                data = z.read(names[0])
    return data, rom_title(data)


def rom_title(data: bytes) -> str:
    """Internal title from the LoROM/HiROM header (skipping a 512-byte copier header)."""
    best = ""
    for base in (0, 0x200):
        for hdr in (0x7FC0, 0xFFC0, 0x40FFC0):
            a = base + hdr
            if a + 0x20 > len(data):
                continue
            name = data[a:a + 21]
            chk, cmp_ = data[a + 0x1E] | data[a + 0x1F] << 8, data[a + 0x1C] | data[a + 0x1D] << 8
            text = name.decode("ascii", "replace").strip()
            printable = sum(32 <= c < 127 for c in name)
            if printable >= 18 and (chk ^ cmp_) == 0xFFFF:
                return text
            if printable >= 20 and not best:
                best = text
    return best


def _candidates(arr: np.ndarray, min_blocks: int):
    """(start_block_offset, end_offset) for runs of valid headers ending on an END flag."""
    out = []
    for r in range(9):
        h = arr[r::9]
        n = len(h) - (1 if (len(arr) - r) % 9 < 9 and len(h) * 9 + r > len(arr) - 8 else 0)
        h = h[:max(n, 0)]
        if len(h) < min_blocks:
            continue
        valid = (h >> 4) <= 12
        end = (h & 1) == 1
        brk = end | ~valid
        # index of the most recent break strictly before i
        idx = np.where(brk, np.arange(len(h)), -1)
        prev = np.maximum.accumulate(np.concatenate([[-1], idx[:-1]]))
        length = np.arange(len(h)) - prev
        hit = np.nonzero(end & valid & (length >= min_blocks))[0]
        for e in hit:
            s = int(prev[e]) + 1
            out.append((r + 9 * s, r + 9 * int(e)))
    return out


def _find_start(arr: np.ndarray, a: int, e: int) -> int:
    p = _find_start_raw(arr, a, e)
    while p < e and not arr[p:p + 9].any():          # never start on silence
        p += 9
    return p


def _find_start_raw(arr: np.ndarray, a: int, e: int) -> int:
    """Where the sample really starts inside a run of valid-looking blocks.

    Real samples sit right after the previous sample's END block or after zero
    padding, so a clean boundary like that is trusted first. Only when the run
    starts in junk (erratic block ranges) do we walk back from the END block
    along a smooth envelope and land on a filter-0 block.
    """
    skipped = False
    while a < e and not arr[a:a + 9].any():          # zero padding
        a += 9
        skipped = True
    hdr = arr[a:e + 9:9]
    r = (hdr >> 4).astype(int)
    head = r[:7]
    smooth_head = len(head) < 2 or int(np.max(np.abs(np.diff(head)))) <= 6
    after_end = a >= 9 and arr[a - 9] & 1 and (arr[a - 9] >> 4) <= 12
    # zero padding a few blocks in: the sample starts after it (junk sat in front)
    zero_blocks = [j for j in range(1, min(16, len(hdr) - 1)) if not arr[a + 9 * j:a + 9 * j + 9].any()]
    if zero_blocks:
        return a + 9 * (zero_blocks[-1] + 1)
    if skipped or (after_end and (hdr[0] >> 2) & 3 == 0 and (smooth_head or len(hdr) <= 32)):
        return a
    nonzero = [bool(arr[a + 9 * j:a + 9 * j + 9].any()) for j in range(len(hdr))]
    k = len(hdr) - 1
    last = r[k]
    while k > 0:                                     # silent blocks inside a sample are fine: step over them
        if nonzero[k - 1]:
            if abs(r[k - 1] - last) > 6:
                break
            last = r[k - 1]
        k -= 1
    while k < len(hdr) - 1 and not nonzero[k]:
        k += 1
    for j in range(k, min(k + 8, len(hdr))):
        if (hdr[j] >> 2) & 3 == 0:
            return a + 9 * j
    return a + 9 * k


def _guess_loop(pcm: np.ndarray, nblocks: int) -> tuple[int | None, float]:
    """Pick the block-aligned loop start that best continues the end of the sample.

    A short linear predictor is fitted to the sample's tail and run past the end;
    the loop start whose first samples match that prediction is the seamless one.
    """
    x = pcm.astype(np.float64)
    order, W = 12, 24
    seg = x[-min(len(x), 640):]
    if len(seg) < order * 3 or nblocks < 1:
        return 0, 0.0
    rows = np.lib.stride_tricks.sliding_window_view(seg, order + 1)
    A, y = rows[:, :order], rows[:, order]
    coef, *_ = np.linalg.lstsq(A, y, rcond=None)
    hist = list(x[-order:])
    pred = []
    for _ in range(W):
        v = float(np.dot(coef, hist[-order:]))
        pred.append(v)
        hist.append(v)
    pred = np.array(pred)
    scale = max(float(np.sqrt(np.mean(seg ** 2))), 1.0)
    errs = []
    for L in range(nblocks):
        q = x[L * 16:L * 16 + W]
        if len(q) < W:
            break
        errs.append(float(np.sqrt(np.mean((q - pred) ** 2))) / scale)
    if not errs:
        return 0, 0.0
    best_err = min(errs)
    # periodic material joins up equally well at every cycle: take the earliest such point (longest loop)
    tol = 0.05 + 0.25 * best_err
    best = next(L for L, e in enumerate(errs) if e <= best_err + tol)
    return best, float(max(0.0, 1.0 - errs[best]))


def _judge(data: bytes, pcm: np.ndarray) -> tuple[float, str | None]:
    n = len(data) // 9
    looped = bool(data[-9] & brr.FLAG_LOOP)
    ranges = np.frombuffer(data, np.uint8)[::9] >> 4
    jitter = float(np.mean(np.abs(np.diff(ranges.astype(int))))) if n > 1 else 0.0
    x = pcm.astype(np.int32)
    peak = int(np.max(np.abs(x))) if len(x) else 0
    if peak < 256:
        return 0.0, "silent"
    # a real 15-bit wrap glitch is one sample flipped to the opposite rail; loud noise
    # (hi-hats) has big jumps too, but rarely that isolated spike shape
    if len(x) >= 3:
        m, l, r = x[1:-1], x[:-2], x[2:]
        wraps = int(np.sum((np.abs(m) > 20000) & (np.abs(l) > 20000) & (np.abs(r) > 20000)
                           & (np.sign(m) != np.sign(l)) & (np.sign(m) != np.sign(r))))
    else:
        wraps = 0
    clipped = float(np.mean(np.abs(x) >= 32000))
    if jitter > 2.5 and not looped:          # looped chip waveforms legitimately jump around
        return 0.0, f"erratic ranges ({jitter:.1f})"
    if wraps > max(2, len(x) // 100):
        return 0.0, "wrap-around glitches"
    if clipped > 0.05:
        return 0.0, "mostly clipped"
    smooth = 1.0 / (1.0 + jitter)
    return n * smooth * (1 - clipped), None


def scan(data: bytes, min_blocks: int = 12, min_loop_blocks: int = 16, max_results: int = 300,
         include_doubtful: bool = False, detect_pitch: bool = True) -> list[RomSample]:
    """min_blocks applies to one-shots, min_loop_blocks to looped samples (random bytes form short
    'valid' runs often; a 16-block run happens by chance only about once per few MB)."""
    arr = np.frombuffer(data, dtype=np.uint8)
    found: list[RomSample] = []
    for a, e in _candidates(arr, min(min_blocks, min_loop_blocks)):
        looped = bool(arr[e] & brr.FLAG_LOOP)
        a = _find_start(arr, a, e)
        n = (e - a) // 9 + 1
        if n < (min_loop_blocks if looped else min_blocks):
            continue
        chunk = bytes(arr[a:e + 9])
        h0 = chunk[0]
        padded = a >= 9 and not arr[a - 9:a].any()
        # cheap header-only checks first
        why = None
        if (h0 >> 2) & 3 and not padded:
            why = "doesn't start on filter 0 like real samples"
        elif h0 >> 4 == 0 and n < 64:
            why = "starts with a near-silent block"
        elif np.median(np.frombuffer(chunk, np.uint8)[::9] >> 4) <= 1:
            why = "near-silent hiss (code or tables, not audio)"
        if why and not include_doubtful:
            continue
        pcm = brr.decode(chunk)
        score, why2 = _judge(chunk, pcm)
        why = why or why2
        if why and not include_doubtful:
            continue
        lb, lconf = _guess_loop(pcm, n) if looped else (None, 0.0)
        root, conf = detect_root(chunk, lb) if (detect_pitch or looped) else (None, 0.0)
        if looped and why is None and n < 32 and conf < 0.6 and lconf < 0.5:
            why = "short loop that's neither pitched nor seamless"    # real chip waveforms are both
            if not include_doubtful:
                continue
        found.append(RomSample(a, chunk, lb, lconf, root, conf, score,
                               int(np.max(np.abs(pcm.astype(np.int32)))), why))
    # overlapping hits from different alignments: keep the best-scoring one
    found.sort(key=lambda s: (s.suspicious is not None, -s.score))
    kept: list[RomSample] = []
    taken: list[tuple[int, int]] = []
    for s in found:
        span = (s.offset, s.offset + len(s.brr))
        if any(span[0] < b and a < span[1] for a, b in taken):
            continue
        kept.append(s)
        taken.append(span)
        if len(kept) >= max_results:
            break
    kept.sort(key=lambda s: s.offset)
    return kept
