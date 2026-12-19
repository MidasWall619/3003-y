"""Reliable session upload: handshake-driven with retries, or paced open-loop."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from . import sysex
from .session import Session
from .transport import Transport


class UploadError(RuntimeError):
    pass


@dataclass
class UploadStats:
    packets: int = 0
    bytes: int = 0
    resends: int = 0
    naks: int = 0
    timeouts: int = 0
    waits: int = 0
    mode: str = "closed-loop"
    seconds: float = 0.0
    warnings: list[str] = field(default_factory=list)


def _await(transport: Transport, device: int, idx: int, timeout: float, wait_timeout: float,
           stats: UploadStats) -> int | None:
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        msg = transport.receive(left)
        if msg is None:
            continue
        hs = sysex.parse_handshake(msg)
        if hs is None or hs.device != device or hs.packet_index != idx % sysex.PACKET_INDEX_MODULO:
            continue                         # unrelated traffic or a stale reply
        if hs.code == sysex.WAIT:
            stats.waits += 1
            deadline = time.monotonic() + wait_timeout   # cart is busy; a final answer follows
            continue
        return hs.code


def packets_for(session: Session) -> list[tuple[int, bytes]]:
    plan = session.plan()
    image = plan.image()
    n = sysex.MAX_PACKET_BYTES
    return [(plan.start + off, image[off:off + n]) for off in range(0, len(image), n)]


def upload(session: Session, transport: Transport, device: int = 0, basic_channel: int = 0,
           open_loop: bool = False, set_registers: bool = True, save: bool = False,
           timeout: float = 0.5, wait_timeout: float = 5.0, pace: float = 0.1, max_retries: int = 8,
           progress: Callable[[int, int, UploadStats], None] | None = None,
           cancel: Callable[[], bool] | None = None) -> UploadStats:
    stats = UploadStats()
    t0 = time.monotonic()
    pkts = packets_for(session)   # also validates the memory plan
    total = sum(len(d) for _, d in pkts)
    closed = getattr(transport, "has_input", False) and not open_loop
    if not closed:
        stats.mode = "open-loop"
    transport.drain()
    heard = False

    for i, (addr, data) in enumerate(pkts):
        if cancel and cancel():
            raise UploadError("upload cancelled")
        msg = sysex.write_spc_memory(device, addr, data, i)
        if not closed:
            transport.send(msg)
            time.sleep(pace)
        else:
            attempts = 0
            while True:
                transport.send(msg)
                attempts += 1
                code = _await(transport, device, i, timeout, wait_timeout, stats)
                if code == sysex.ACK:
                    heard = True
                    break
                if code == sysex.NAK:
                    heard = True
                    stats.naks += 1
                elif code == sysex.CANCEL:
                    raise UploadError(f"cart cancelled the upload at ${addr:04X}")
                elif code == sysex.FAILURE:
                    raise UploadError(f"cart reported FAILURE writing ${addr:04X}")
                elif code is None:
                    stats.timeouts += 1
                    if not heard and attempts >= 2:
                        # Nothing has ever come back: the input port is probably not
                        # the cart. Fall back to the documented open-loop pacing.
                        stats.warnings.append("no handshake from the cart; continuing open-loop "
                                              f"({int(pace * 1000)} ms between packets)")
                        stats.mode = "open-loop (fallback)"
                        closed = False
                        time.sleep(pace)
                        break
                else:
                    raise UploadError(f"unexpected handshake code 0x{code:02X}")
                if attempts > max_retries:
                    raise UploadError(f"packet at ${addr:04X} failed after {attempts} tries")
                stats.resends += 1
        stats.packets += 1
        stats.bytes += len(data)
        if progress:
            progress(stats.bytes, total, stats)

    # Per-sample parameters.
    for s in session.slots:
        transport.send(sysex.root_pitch(device, s.slot, s.root))
        if s.adsr:
            transport.send(sysex.volume_adsr(device, s.slot, *s.adsr))
        if s.pitch_env:
            transport.send(sysex.pitch_ad(device, s.slot, *s.pitch_env))
        time.sleep(0.002)

    if set_registers:
        # Switch the DSP to the new directory only now that it is fully written,
        # and point the echo buffer at the reserved area above the samples.
        transport.send(sysex.dsp_register_cc("DIR", session.dir_page, basic_channel))
        transport.send(sysex.dsp_register_cc("ESA", session.echo_start >> 8, basic_channel))
    if save:
        transport.send(sysex.save_settings(device))
    stats.seconds = time.monotonic() - t0
    return stats


def all_messages(session: Session, device: int = 0, basic_channel: int = 0,
                 set_registers: bool = True) -> list[bytes]:
    """Every message an upload would send, in order (for .syx export)."""
    msgs = [sysex.write_spc_memory(device, a, d, i) for i, (a, d) in enumerate(packets_for(session))]
    for s in session.slots:
        msgs.append(sysex.root_pitch(device, s.slot, s.root))
        if s.adsr:
            msgs.append(sysex.volume_adsr(device, s.slot, *s.adsr))
        if s.pitch_env:
            msgs.append(sysex.pitch_ad(device, s.slot, *s.pitch_env))
    if set_registers:
        msgs.append(sysex.dsp_register_cc("DIR", session.dir_page, basic_channel))
        msgs.append(sysex.dsp_register_cc("ESA", session.echo_start >> 8, basic_channel))
    return msgs
