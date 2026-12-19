"""MIDI transports: real ports (via mido/python-rtmidi), a .syx exporter, and a
virtual Super MIDI Pak used for testing uploads without hardware."""
from __future__ import annotations

import queue
import random
import threading
import time

from . import sysex


class Transport:
    def send(self, msg: bytes) -> None:
        raise NotImplementedError

    def receive(self, timeout: float) -> bytes | None:
        """Next incoming message (complete SysEx or channel message), or None on timeout."""
        raise NotImplementedError

    def drain(self) -> None:
        while self.receive(0) is not None:
            pass

    def close(self) -> None:
        pass


# ------------------------------------------------------------------ real MIDI

def list_ports() -> tuple[list[str], list[str]]:
    import mido
    return mido.get_input_names(), mido.get_output_names()


def find_port(names: list[str], wanted: str | None) -> str | None:
    if wanted:
        exact = [n for n in names if n == wanted]
        if exact:
            return exact[0]
        partial = [n for n in names if wanted.lower() in n.lower()]
        return partial[0] if partial else None
    for key in ("super midi pak", "midi pak", "smp"):
        hit = [n for n in names if key in n.lower()]
        if hit:
            return hit[0]
    return None


class MidoTransport(Transport):
    def __init__(self, port: str | None = None):
        import mido
        ins, outs = list_ports()
        out_name = find_port(outs, port)
        if out_name is None:
            raise RuntimeError(f"no MIDI output matching {port!r}; available: {outs or 'none'}")
        in_name = find_port(ins, port or out_name)
        self.name = out_name
        self.out = mido.open_output(out_name)
        self.q: queue.Queue[bytes] = queue.Queue()
        self.inp = mido.open_input(in_name, callback=lambda m: self.q.put(bytes(m.bytes()))) if in_name else None

    def send(self, msg: bytes) -> None:
        import mido
        self.out.send(mido.Message.from_bytes(list(msg)))

    def receive(self, timeout: float) -> bytes | None:
        try:
            return self.q.get(timeout=timeout) if timeout > 0 else self.q.get_nowait()
        except queue.Empty:
            return None

    @property
    def has_input(self) -> bool:
        return self.inp is not None

    def close(self) -> None:
        self.out.close()
        if self.inp:
            self.inp.close()


class SyxFileTransport(Transport):
    """Writes every message to a .syx file (for SysEx Librarian, MIDI-OX, etc.)."""
    has_input = False

    def __init__(self, path):
        self.f = open(path, "wb")

    def send(self, msg: bytes) -> None:
        self.f.write(msg)

    def receive(self, timeout: float) -> bytes | None:
        return None

    def close(self) -> None:
        self.f.close()


# ------------------------------------------------------------------ virtual cart

class VirtualCart(Transport):
    """In-process stand-in for the cart, faithful to the documented protocol.

    It validates every message, writes SPC RAM, applies DSP register CCs and
    stores root pitches. Fault injection lets tests exercise the retry logic.
    """
    has_input = True

    def __init__(self, device: int = 0, basic_channel: int = 0, nak_rate: float = 0.0,
                 drop_rate: float = 0.0, wait_rate: float = 0.0, corrupt_rate: float = 0.0,
                 silent: bool = False, seed: int = 1):
        self.device, self.basic_channel = device, basic_channel
        self.ram = bytearray(random.Random(seed).randbytes(0x10000))   # power-on garbage
        self.dsp = bytearray(128)
        self.dsp[0x5D] = 0x01
        self.root_pitch: dict[int, float] = {}
        self.adsr: dict[int, tuple] = {}
        self.pitch_env: dict[int, tuple] = {}
        self.rng = random.Random(seed)
        self.nak_rate, self.drop_rate, self.wait_rate = nak_rate, drop_rate, wait_rate
        self.corrupt_rate, self.silent = corrupt_rate, silent
        self.out: list[bytes] = []
        self.log: list[str] = []
        self.packets_ok = self.packets_bad = 0

    # the host "sends" to the cart
    def send(self, msg: bytes) -> None:
        msg = bytes(msg)
        if self.rng.random() < self.corrupt_rate and len(msg) > 12:
            i = self.rng.randrange(7, len(msg) - 2)          # flip a payload bit in transit
            msg = msg[:i] + bytes([msg[i] ^ 0x01]) + msg[i + 1:]
        if msg[0] == sysex.SYSEX_START:
            self._sysex(msg)
        elif msg[0] & 0xF0 == 0xB0:
            self._cc(msg[0] & 0x0F, msg[1], msg[2])

    def _reply(self, code: int, idx: int) -> None:
        if not self.silent:
            self.out.append(sysex.handshake(self.device, code, idx))

    def _sysex(self, msg: bytes) -> None:
        if tuple(msg[1:4]) != sysex.MANUFACTURER_ID or msg[4] != self.device:
            return  # not for us
        code = msg[6]
        if code == sysex.CODE_WRITE_SPC_MEMORY:
            idx = msg[7] & 0x1F if len(msg) > 7 else 0
            if self.rng.random() < self.drop_rate:
                self.log.append(f"dropped packet {idx}")
                return
            try:
                pkt = sysex.parse_write_spc_memory(msg)
            except sysex.SysExError as e:
                self.packets_bad += 1
                self.log.append(f"NAK packet {idx}: {e}")
                self._reply(sysex.NAK, idx)
                return
            if pkt.addr < sysex.MIN_WRITABLE_ADDR or pkt.addr + len(pkt.data) > 0x10000:
                self._reply(sysex.FAILURE, idx)
                return
            if self.rng.random() < self.nak_rate:
                self._reply(sysex.NAK, idx)
                return
            if self.rng.random() < self.wait_rate:
                self._reply(sysex.WAIT, idx)
            self.ram[pkt.addr:pkt.addr + len(pkt.data)] = pkt.data
            self.packets_ok += 1
            self._reply(sysex.ACK, idx)
        elif code in (sysex.CODE_ROOT_PITCH_LO, sysex.CODE_ROOT_PITCH_HI):
            i, xx, yy, zz = msg[7:11]
            self.root_pitch[i + (128 if code == sysex.CODE_ROOT_PITCH_HI else 0)] = sysex.decode_root_pitch(xx, yy, zz)
        elif code in (sysex.CODE_VOLUME_ADSR_LO, sysex.CODE_VOLUME_ADSR_HI):
            self.adsr[msg[7] + (128 if code == sysex.CODE_VOLUME_ADSR_HI else 0)] = tuple(msg[8:12])
        elif code in (sysex.CODE_PITCH_AD_LO, sysex.CODE_PITCH_AD_HI):
            self.pitch_env[msg[7] + (128 if code == sysex.CODE_PITCH_AD_HI else 0)] = tuple(msg[8:11])

    def _cc(self, ch: int, cc: int, val: int) -> None:
        regs = {"DIR": 0x5D, "ESA": 0x6D, "FLG": 0x6C, "EFB": 0x0D}
        for name, (a, b) in sysex.DSP_GLOBAL_CC.items():
            if cc in (a, b) and name in regs and ch == self.basic_channel:
                self.dsp[regs[name]] = val * 2 + (1 if cc == b else 0)

    def receive(self, timeout: float) -> bytes | None:
        return self.out.pop(0) if self.out else None

    # helpers for tests
    def sample(self, slot: int):
        base = self.dsp[0x5D] << 8
        e = base + slot * 4
        start = self.ram[e] | self.ram[e + 1] << 8
        loop = self.ram[e + 2] | self.ram[e + 3] << 8
        from .brr import scan
        info = scan(bytes(self.ram), start, loop)
        return bytes(self.ram[start:start + info.num_blocks * 9]), info.loop_block


class ThreadedLink(Transport):
    """Wraps a transport with real latency (replies arrive asynchronously)."""
    has_input = True

    def __init__(self, inner: VirtualCart, latency: float = 0.002):
        self.inner, self.latency = inner, latency
        self.q: queue.Queue[bytes] = queue.Queue()
        self.wire: queue.Queue[bytes] = queue.Queue()   # one wire: order is preserved
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            msg = self.wire.get()
            time.sleep(self.latency)
            self.inner.send(msg)
            while self.inner.out:
                self.q.put(self.inner.out.pop(0))
            self.wire.task_done()

    def send(self, msg: bytes) -> None:
        self.wire.put(bytes(msg))

    def flush(self) -> None:
        """Wait until everything sent so far has reached the cart."""
        self.wire.join()

    def receive(self, timeout: float) -> bytes | None:
        try:
            return self.q.get(timeout=timeout) if timeout > 0 else self.q.get_nowait()
        except queue.Empty:
            return None
