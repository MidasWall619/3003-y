"""SPC file parsing and sample ripping.

An .spc file is a snapshot of the SNES audio subsystem: 64 KB of ARAM plus
the 128 DSP registers. The DSP's DIR register points at the sample directory
(4 bytes per entry: start address, loop address), so we can recover every
sample in the snapshot exactly as the game stored it — no re-encoding.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import brr
from .pitch import detect_root

SPC_MAGIC = b"SNES-SPC700 Sound File Data"
RAM_OFFSET = 0x100
DSP_OFFSET = 0x10100
MIN_SIZE = 0x10180

DSP_DIR = 0x5D
DSP_ESA = 0x6D
DSP_EDL = 0x7D
DSP_FLG = 0x6C
END_GAP = 8   # this many invalid entries in a row ends the real directory


class SPCError(ValueError):
    pass


def _text(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("latin-1", "replace").strip()


@dataclass
class SPCFile:
    ram: bytes
    dsp: bytes
    tags: dict = field(default_factory=dict)

    @property
    def dir_addr(self) -> int:
        return self.dsp[DSP_DIR] << 8

    def resolve_dir(self) -> tuple[int, bool]:
        """(directory address, guessed?). Falls back to a RAM scan when DIR is unusable."""
        if self.dsp[DSP_DIR] and _directory_run(self.ram, self.dsp[DSP_DIR]) > 0:
            return self.dir_addr, False
        page = find_directory(self.ram)
        return (page << 8, True) if page else (self.dir_addr, False)

    def active_sources(self) -> set[int]:
        """Sample indices of voices that are actually sounding (ENVX > 0)."""
        return {self.dsp[v * 0x10 + 4] for v in range(8) if self.dsp[v * 0x10 + 8]}

    def echo_region(self) -> tuple[int, int] | None:
        """(start, length) of the echo buffer if echo writes are enabled."""
        if self.dsp[DSP_FLG] & 0x20:
            return None
        edl = self.dsp[DSP_EDL] & 0x0F
        return self.dsp[DSP_ESA] << 8, max(edl * 0x800, 4)


def _id666_is_binary(d: bytes) -> bool:
    """ID666 comes in text and binary flavours; they put the artist one byte apart."""
    digits = lambda b: b == 0 or 0x30 <= b <= 0x39   # noqa: E731
    times = d[0xA9:0xB0]                     # song length + fade fields
    if not all(digits(b) for b in times):
        return True
    if any(times):
        return False
    if not all(digits(b) or b == 0x2F for b in d[0x9E:0xA9]):   # date: text uses digits and '/'
        return True
    return 0x41 <= d[0xB0] <= 0x7A            # artist's first letter sitting at the binary offset


def load(path_or_bytes) -> SPCFile:
    data = path_or_bytes if isinstance(path_or_bytes, (bytes, bytearray)) else open(path_or_bytes, "rb").read()
    data = bytes(data)
    if not data.startswith(SPC_MAGIC):
        raise SPCError("not an SPC file (bad header)")
    if len(data) < MIN_SIZE:
        raise SPCError("SPC file is truncated")
    tags = {}
    if data[0x23] == 26:  # ID666 tag present
        tags = {
            "song": _text(data[0x2E:0x4E]),
            "game": _text(data[0x4E:0x6E]),
            "dumper": _text(data[0x6E:0x7E]),
            "comment": _text(data[0x7E:0x9E]),
        }
        artist = _text(data[0xB0:0xD0] if _id666_is_binary(data) else data[0xB1:0xD1])
        if artist:
            tags["artist"] = artist
    return SPCFile(ram=data[RAM_OFFSET:RAM_OFFSET + 0x10000], dsp=data[DSP_OFFSET:DSP_OFFSET + 0x80], tags=tags)


@dataclass
class RippedSample:
    source_index: int          # directory index in the SPC
    start: int
    loop_addr: int
    brr: bytes
    loop_block: int | None
    used_by_voice: bool
    root: float | None         # detected MIDI note at native rate, None if unpitched
    confidence: float
    peak: int
    suspicious: str | None = None   # why this entry may be garbage rather than a real sample

    @property
    def num_samples(self) -> int:
        return len(self.brr) // brr.BLOCK_BYTES * brr.BLOCK_SAMPLES

    @property
    def looped(self) -> bool:
        return self.loop_block is not None

    def pcm(self, loops: int = 0) -> np.ndarray:
        return brr.decode(self.brr, self.loop_block, loops)


def _plausible(ram: bytes, start: int, info: brr.BRRInfo) -> bool:
    for b in range(info.num_blocks):
        header = ram[start + b * 9]
        if header >> 4 > 12:          # invalid range — real encoders never emit these
            return False
        if b < info.num_blocks - 1 and header & brr.FLAG_END:
            return False
    return True


def _suspicion(ram: bytes, start: int, info: brr.BRRInfo) -> str | None:
    """Random bytes parse as 'valid' BRR surprisingly often, so look for tell-tale signs."""
    n = info.num_blocks
    if n < 2:
        return "only one block"
    if info.loop_block is None and n < 8:    # random bytes hit an end flag every ~2 blocks
        return "one-shot shorter than 4 ms"
    ranges = [ram[start + b * 9] >> 4 for b in range(n)]
    if info.loop_block is None and n >= 8:   # short looped waveforms legitimately vary
        jitter = sum(abs(a - b) for a, b in zip(ranges, ranges[1:])) / (n - 1)
        if jitter > 3.0:   # real encoders follow a smooth envelope; noise jumps around
            return f"erratic block ranges ({jitter:.1f})"
    return None


def _entry_valid(ram: bytes, base: int, idx: int) -> bool:
    ent = base + idx * 4
    if ent + 4 > len(ram):
        return False
    start = ram[ent] | ram[ent + 1] << 8
    loop = ram[ent + 2] | ram[ent + 3] << 8
    if start < 0x100 or base <= start < ent + 4:
        return False
    try:
        info = brr.scan(ram, start, loop)
    except brr.BRRError:
        return False
    return _plausible(ram, start, info) and not _suspicion(ram, start, info)


def _longest_run(ram: bytes, page: int, limit: int = 256) -> tuple[int, int]:
    """(length, start index) of the longest run of consecutive valid-looking entries.

    Some drivers leave the first entries unused, so the run may start anywhere.
    """
    base = page << 8
    best = (0, 0)
    run = 0
    for idx in range(limit):
        if _entry_valid(ram, base, idx):
            run += 1
            if run > best[0]:
                best = (run, idx - run + 1)
        else:
            run = 0
    return best


def _directory_run(ram: bytes, page: int) -> int:
    return _longest_run(ram, page)[0]


def find_directory(ram: bytes, min_run: int = 3) -> int | None:
    """Find the sample directory page by its tell-tale run of valid entries.

    A table that starts N pages earlier "contains" the same run at a higher
    index, so ties go to the page where the run starts closest to entry 0.
    """
    best_key, best_page = None, None
    for page in range(1, 0x100):
        n, first = _longest_run(ram, page)
        if n < min_run:
            continue
        key = (n, -first)
        if best_key is None or key > best_key:
            best_key, best_page = key, page
    return best_page


def rip(spc: SPCFile, include_silent: bool = False, include_suspicious: bool = False,
        max_entries: int = 256) -> list[RippedSample]:
    """Extract every valid sample referenced by the SPC's sample directory."""
    ram = spc.ram
    base, guessed = spc.resolve_dir()
    used = spc.active_sources()
    echo = spc.echo_region()
    seen: dict[tuple[int, int], int] = {}
    results: list[RippedSample] = []
    valid = [_entry_valid(ram, base, i) for i in range(max_entries)] + [False]
    gap = 0                   # consecutive invalid entries seen so far
    past_end = base == 0      # no usable directory at all
    for idx in range(max_entries):
        ent = base + idx * 4
        if ent + 4 > len(ram):
            break
        if gap >= END_GAP and results:
            past_end = True
        start = ram[ent] | ram[ent + 1] << 8
        loop = ram[ent + 2] | ram[ent + 3] << 8
        gap += 1              # reset below once the entry proves valid
        if start < 0x0100:   # page 0 is I/O and driver variables, never sample data
            continue
        if echo and echo[0] <= start < echo[0] + echo[1]:
            continue          # inside the echo buffer: live garbage
        try:
            info = brr.scan(ram, start, loop)
        except brr.BRRError:
            continue
        if not _plausible(ram, start, info):
            continue
        # The directory itself is not sample data.
        end = start + info.num_blocks * 9
        if start < base + 4 * (idx + 1) and end > base:
            continue
        shape = _suspicion(ram, start, info)
        if shape is None:
            gap = 0
        key = (start, loop if info.loop_block is not None else -1)
        if key in seen:
            if idx in used:
                results[seen[key]].used_by_voice = True
            continue
        data = ram[start:end]
        pcm = brr.decode(data, info.loop_block, loops=0)
        peak = int(np.max(np.abs(pcm.astype(np.int32)))) if len(pcm) else 0
        if peak == 0 and not include_silent:
            continue
        why = shape
        if why is None and past_end:
            why = "no directory set up (DIR=$0000)" if base == 0 else "after the end of the directory"
        if why is None and idx > 0 and not valid[idx - 1] and not valid[idx + 1]:
            why = "isolated entry (real directories come in runs)"
        if why is None:
            # An entry that starts inside another sample is almost always a stray pointer.
            for r in results:
                if r.suspicious is None and r.start < start < r.start + len(r.brr):
                    why = f"points inside sample {r.source_index}"
                    break
        if why and not include_suspicious and idx not in used:
            continue
        root, conf = detect_root(data, info.loop_block)
        seen[key] = len(results)
        results.append(RippedSample(idx, start, loop, data, info.loop_block, idx in used, root, conf, peak, why))
    return results
