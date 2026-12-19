"""Sessions: which sample goes in which of the cart's 256 slots, and how they fit in ARAM."""
from __future__ import annotations

import base64
import json
from dataclasses import asdict, dataclass, field

from . import brr, sysex

ARAM_SIZE = 0x10000
DEFAULT_DIR_PAGE = 0x02     # $0200: keeps clear of page 0 (reserved) and page 1 (SPC700 stack)
DIR_BYTES = 256 * 4
TOP_GUARD = 0xFFC0          # IPL ROM shadow; leave it alone


class SessionError(ValueError):
    pass


@dataclass
class Slot:
    slot: int
    name: str
    brr_b64: str
    loop_block: int | None
    root: float                       # fractional MIDI note at native 32 kHz
    source: str = ""
    adsr: list[int] | None = None     # [attack, decay, sustain_level, sustain_time] (0-127)
    pitch_env: list[int] | None = None  # [attack, decay, amount] (0-127)
    group: str | None = None          # e.g. "grains:pad" — a set the plug-in scans as one instrument
    group_index: int | None = None    # position within the group

    @classmethod
    def make(cls, slot: int, name: str, brr_data: bytes, loop_block: int | None, root: float,
             **kw) -> "Slot":
        return cls(slot, name, base64.b64encode(brr_data).decode(), loop_block, round(root, 4), **kw)

    @property
    def brr(self) -> bytes:
        return base64.b64decode(self.brr_b64)

    @property
    def size(self) -> int:
        return len(self.brr)


@dataclass
class Session:
    slots: list[Slot] = field(default_factory=list)
    dir_page: int = DEFAULT_DIR_PAGE
    echo_reserve_edl: int = 4         # reserve room for echo delay up to EDL*16 ms (EDL*2 KB)
    version: int = 1

    # ---------------------------------------------------------------- slots
    def get(self, slot: int) -> Slot | None:
        return next((s for s in self.slots if s.slot == slot), None)

    def free_slot(self) -> int:
        used = {s.slot for s in self.slots}
        for i in range(256):
            if i not in used:
                return i
        raise SessionError("all 256 slots are in use")

    def put(self, slot: Slot) -> None:
        if not 0 <= slot.slot <= 255:
            raise SessionError("slot must be 0..255")
        if slot.loop_block is not None and not 0 <= slot.loop_block < slot.size // 9:
            raise SessionError("loop block outside the sample")
        self.remove(slot.slot)
        self.slots.append(slot)
        self.slots.sort(key=lambda s: s.slot)

    def groups(self) -> dict[str, list[Slot]]:
        out: dict[str, list[Slot]] = {}
        for s in self.slots:
            if s.group:
                out.setdefault(s.group, []).append(s)
        for g in out.values():
            g.sort(key=lambda s: (s.group_index if s.group_index is not None else 0, s.slot))
        return out

    def free_run(self, count: int, start: int = 0) -> int:
        """First slot of `count` consecutive free slots at or after `start`."""
        used = {s.slot for s in self.slots}
        for a in range(start, 257 - count):
            if all(i not in used for i in range(a, a + count)):
                return a
        raise SessionError(f"no run of {count} free slots")

    def remove(self, slot: int) -> bool:
        before = len(self.slots)
        self.slots = [s for s in self.slots if s.slot != slot]
        return len(self.slots) != before

    # ---------------------------------------------------------------- memory
    def capacity(self) -> int:
        """Bytes available for sample data with the current settings."""
        return self.echo_start - (self.dir_addr + DIR_BYTES + brr.BLOCK_BYTES)

    def used_bytes(self) -> int:
        return sum(len(d) for d in {s.brr for s in self.slots})

    @property
    def dir_addr(self) -> int:
        return self.dir_page << 8

    @property
    def echo_bytes(self) -> int:
        return max(self.echo_reserve_edl * 0x800, 0x100)

    @property
    def echo_start(self) -> int:
        """Echo buffer goes at the top of RAM, page aligned, below the IPL shadow."""
        return (TOP_GUARD - self.echo_bytes) & 0xFF00

    def plan(self) -> "MemoryPlan":
        if self.dir_page < 1:
            raise SessionError("directory can't live in page 0")
        if not 0 <= self.echo_reserve_edl <= 15:
            raise SessionError("echo reserve EDL must be 0..15")
        # Unused directory entries point at a silent looping block so a stray
        # program change plays silence instead of garbage.
        silent_addr = self.dir_addr + DIR_BYTES
        addr = silent_addr + brr.BLOCK_BYTES
        placed = {}
        # Identical BRR data is stored once (common when ripping several SPCs).
        by_data: dict[bytes, int] = {}
        for s in self.slots:
            data = s.brr
            if data in by_data:
                placed[s.slot] = by_data[data]
                continue
            placed[s.slot] = by_data[data] = addr
            addr += len(data)
        limit = self.echo_start
        plan = MemoryPlan(self, silent_addr, placed, addr, limit)
        if addr > limit:
            over = addr - limit
            raise SessionError(f"samples don't fit: {over} bytes over budget "
                               f"(free {limit - silent_addr - 9} bytes with echo reserve EDL={self.echo_reserve_edl}). "
                               f"Lower --rate on some samples, trim them, or reduce the echo reserve.")
        return plan

    # ---------------------------------------------------------------- io
    def to_json(self) -> str:
        return json.dumps({"version": self.version, "dir_page": self.dir_page,
                           "echo_reserve_edl": self.echo_reserve_edl,
                           "slots": [asdict(s) for s in self.slots]}, indent=1)

    @classmethod
    def from_json(cls, text: str) -> "Session":
        d = json.loads(text)
        sess = cls(dir_page=d.get("dir_page", DEFAULT_DIR_PAGE),
                   echo_reserve_edl=d.get("echo_reserve_edl", 4), version=d.get("version", 1))
        for s in d.get("slots", []):
            sess.put(Slot(**s))
        return sess

    def save(self, path) -> None:
        with open(path, "w") as f:
            f.write(self.to_json())

    @classmethod
    def load(cls, path) -> "Session":
        with open(path) as f:
            return cls.from_json(f.read())


@dataclass
class MemoryPlan:
    session: Session
    silent_addr: int
    addresses: dict[int, int]       # slot -> start address
    end: int                         # first byte after the last sample
    limit: int                       # echo buffer start

    @property
    def start(self) -> int:
        return self.session.dir_addr

    def image(self) -> bytes:
        """Bytes to write at self.start .. self.end."""
        ram = bytearray(self.end - self.start)

        def put(addr: int, data: bytes):
            ram[addr - self.start:addr - self.start + len(data)] = data

        for i in range(256):
            put(self.start + i * 4, self._entry(self.silent_addr, self.silent_addr))
        put(self.silent_addr, brr.SILENT_LOOP_BLOCK)
        for s in self.session.slots:
            a = self.addresses[s.slot]
            put(a, s.brr)
            loop = a + (s.loop_block if s.loop_block is not None else 0) * brr.BLOCK_BYTES
            put(self.start + s.slot * 4, self._entry(a, loop))
        return bytes(ram)

    @staticmethod
    def _entry(start: int, loop: int) -> bytes:
        return bytes([start & 0xFF, start >> 8, loop & 0xFF, loop >> 8])

    def report(self) -> str:
        s = self.session
        used = self.end - self.start
        free = self.limit - self.end
        lines = [
            f"  ${0:04X}-${0x00FF:04X}  reserved (cart support code)",
            f"  ${0x0100:04X}-${self.start - 1:04X}  untouched (SPC700 stack)" if self.start > 0x100 else None,
            f"  ${self.start:04X}-${self.start + DIR_BYTES - 1:04X}  sample directory (256 entries)",
            f"  ${self.silent_addr:04X}-${self.silent_addr + 8:04X}  silent fallback sample",
        ]
        for sl in s.slots:
            a = self.addresses[sl.slot]
            shared = " (shared data)" if list(self.addresses.values()).count(a) > 1 else ""
            loop = f"loop@blk{sl.loop_block}" if sl.loop_block is not None else "one-shot"
            lines.append(f"  ${a:04X}-${a + sl.size - 1:04X}  slot {sl.slot:3d}  {sl.name[:28]:28s} "
                         f"{sl.size:6d} B  {loop}{shared}")
        lines += [
            f"  ${self.end:04X}-${self.limit - 1:04X}  free ({free} bytes)",
            f"  ${self.limit:04X}-${TOP_GUARD - 1:04X}  echo buffer reserve (EDL<={s.echo_reserve_edl})",
            f"  ${TOP_GUARD:04X}-$FFFF  untouched (IPL ROM shadow)",
            f"  total upload: {used} bytes in {-(-used // sysex.MAX_PACKET_BYTES)} packets",
        ]
        return "\n".join(l for l in lines if l)
