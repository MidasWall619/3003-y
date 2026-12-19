"""Super MIDI Pak SysEx protocol.

Implements the message formats published at https://www.supermidipak.com/doc:

    F0 00 02 3E <device> 00 <code> <payload...> F7

All payload bytes are 7-bit. Binary data is packed with the cart's 7-bit
scheme: each group of up to 7 bytes becomes one header byte (bit k holds the
low bit of byte k) followed by each byte shifted right by one.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

MANUFACTURER_ID = (0x00, 0x02, 0x3E)
SYSEX_START = 0xF0
SYSEX_END = 0xF7

# Message codes
CODE_SINGLE_NOTE_TUNING = 0x02
CODE_HANDSHAKE = 0x03
CODE_SPC_JUMP = 0x06
CODE_SAVE_SETTINGS = 0x09
CODE_LOAD_SAVED_SETTINGS = 0x0A
CODE_SET_BASIC_CHANNEL = 0x0B
CODE_DSP_JAM_MODE = 0x0E
CODE_WRITE_SPC_MEMORY = 0x0F
CODE_ROOT_PITCH_LO = 0x10   # samples 0-127
CODE_ROOT_PITCH_HI = 0x11   # samples 128-255
CODE_LOAD_FACTORY = 0x12
CODE_VOLUME_ADSR_LO = 0x13
CODE_VOLUME_ADSR_HI = 0x14
CODE_PITCH_AD_LO = 0x15
CODE_PITCH_AD_HI = 0x16

# Handshake reply codes
ACK = 0x7F
NAK = 0x7E
CANCEL = 0x7D
WAIT = 0x7C
FAILURE = 0x7B
HANDSHAKE_NAMES = {ACK: "ACK", NAK: "NAK", CANCEL: "CANCEL", WAIT: "WAIT", FAILURE: "FAILURE"}

MAX_PACKET_BYTES = 128      # `ss` is a 7-bit (count - 1)
MIN_WRITABLE_ADDR = 0x0100  # first page of SPC RAM is reserved by the cart
SPC_RAM_SIZE = 0x10000
PACKET_INDEX_MODULO = 32    # packet index occupies the low 5 bits of `ii`


class SysExError(ValueError):
    pass


# ---------------------------------------------------------------- 7-bit codec

def encode7(data: bytes | bytearray | list[int]) -> bytes:
    """Pack 8-bit data into 7-bit-safe bytes (cart's scheme)."""
    out = bytearray()
    data = bytes(data)
    for i in range(0, len(data), 7):
        group = data[i:i + 7]
        header = 0
        for k, b in enumerate(group):
            header |= (b & 1) << k
        out.append(header)
        out.extend(b >> 1 for b in group)
    return bytes(out)


def encoded_length(n: int) -> int:
    """Size of encode7() output for n input bytes == ceil(n * 8 / 7)."""
    return (n * 8 + 6) // 7


def decode7(enc: bytes | bytearray | list[int], n: int | None = None) -> bytes:
    """Inverse of encode7(). If n is given, verifies the decoded length."""
    enc = bytes(enc)
    out = bytearray()
    i = 0
    while i < len(enc):
        header = enc[i]
        chunk = enc[i + 1:i + 8]
        if not chunk:
            raise SysExError("dangling 7-bit header byte")
        for k, d in enumerate(chunk):
            if d & 0x80 or header & 0x80:
                raise SysExError("byte with high bit set inside SysEx payload")
            out.append(((d << 1) | ((header >> k) & 1)) & 0xFF)
        i += 1 + len(chunk)
    if n is not None and len(out) != n:
        raise SysExError(f"decoded {len(out)} bytes, expected {n}")
    return bytes(out)


def checksum(body: bytes | bytearray | list[int]) -> int:
    """XOR of every byte after F0 up to (not including) the checksum."""
    c = 0
    for b in body:
        c ^= b
    return c & 0x7F


# ---------------------------------------------------------------- builders

def _check7(name: str, v: int) -> int:
    if not 0 <= v <= 0x7F:
        raise SysExError(f"{name}={v} is not a 7-bit value")
    return v


def message(device: int, code: int, payload: bytes | list[int] = b"") -> bytes:
    _check7("device", device)
    body = bytes([*MANUFACTURER_ID, device, 0x00, code, *payload])
    for b in body:
        _check7("payload byte", b)
    return bytes([SYSEX_START]) + body + bytes([SYSEX_END])


def write_spc_memory(device: int, addr: int, data: bytes, packet_index: int) -> bytes:
    """SysEx #15 — write up to 128 bytes of SPC RAM at addr."""
    n = len(data)
    if not 1 <= n <= MAX_PACKET_BYTES:
        raise SysExError(f"packet must carry 1..{MAX_PACKET_BYTES} bytes, got {n}")
    if addr < MIN_WRITABLE_ADDR:
        raise SysExError(f"address ${addr:04X} is in the reserved first page")
    if addr + n > SPC_RAM_SIZE:
        raise SysExError(f"write ${addr:04X}+{n} runs past the end of SPC RAM")
    ii = ((addr & 0x3) << 5) | (packet_index % PACKET_INDEX_MODULO)
    ll = (addr >> 2) & 0x7F
    hh = (addr >> 9) & 0x7F
    ss = n - 1
    body = bytes([*MANUFACTURER_ID, device, 0x00, CODE_WRITE_SPC_MEMORY, ii, ll, hh, ss]) + encode7(data)
    return bytes([SYSEX_START]) + body + bytes([checksum(body), SYSEX_END])


@dataclass
class WritePacket:
    device: int
    addr: int
    packet_index: int
    data: bytes


def parse_write_spc_memory(msg: bytes) -> WritePacket:
    """Decode a SysEx #15 message (used by the virtual cart and tests)."""
    msg = bytes(msg)
    if len(msg) < 14 or msg[0] != SYSEX_START or msg[-1] != SYSEX_END:
        raise SysExError("not a complete SysEx message")
    if tuple(msg[1:4]) != MANUFACTURER_ID or msg[5] != 0 or msg[6] != CODE_WRITE_SPC_MEMORY:
        raise SysExError("not a Write SPC Memory message")
    body, cc = msg[1:-2], msg[-2]
    if checksum(body) != cc:
        raise SysExError("checksum mismatch")
    ii, ll, hh, ss = msg[7:11]
    n = ss + 1
    data = decode7(msg[11:-2], n)
    addr = (hh << 9) | (ll << 2) | (ii >> 5)
    return WritePacket(msg[4], addr, ii & 0x1F, data)


def handshake(device: int, code: int, packet_index: int) -> bytes:
    return message(device, CODE_HANDSHAKE, [code, packet_index % PACKET_INDEX_MODULO])


@dataclass
class Handshake:
    device: int
    code: int
    packet_index: int

    @property
    def name(self) -> str:
        return HANDSHAKE_NAMES.get(self.code, f"0x{self.code:02X}")


def parse_handshake(msg: bytes) -> Handshake | None:
    """Return a Handshake if msg is one, else None."""
    msg = bytes(msg)
    if (len(msg) == 10 and msg[0] == SYSEX_START and msg[-1] == SYSEX_END
            and tuple(msg[1:4]) == MANUFACTURER_ID and msg[5] == 0 and msg[6] == CODE_HANDSHAKE):
        return Handshake(msg[4], msg[7], msg[8])
    return None


def semitones_from_hz(f: float) -> float:
    return 12.0 * math.log2(f / 440.0) + 69.0


def root_pitch(device: int, sample_index: int, semitones: float) -> bytes:
    """SysEx #16/#17 — pitch of the sample when played at the native 32 kHz rate.

    `semitones` is a fractional MIDI note number (69.0 == A440).
    """
    if not 0 <= sample_index <= 255:
        raise SysExError("sample index must be 0..255")
    s = min(max(semitones, 0.0), 127.0 + 16383 / 16384)
    xx = int(math.floor(s))
    yy = int(math.floor(s * 2 ** 7)) % 128
    zz = int(math.floor(s * 2 ** 14)) % 128
    code = CODE_ROOT_PITCH_LO if sample_index < 128 else CODE_ROOT_PITCH_HI
    return message(device, code, [sample_index & 0x7F, xx, yy, zz])


def decode_root_pitch(xx: int, yy: int, zz: int) -> float:
    return xx + yy / 128 + zz / 16384  # yy carries bits 7..1 of the fraction, zz 6..0 of the next


def volume_adsr(device: int, sample_index: int, attack: int, decay: int,
                sustain_level: int, sustain_time: int) -> bytes:
    """SysEx #19/#20 — values match CC#81, CC#82, CC#86, CC#85."""
    code = CODE_VOLUME_ADSR_LO if sample_index < 128 else CODE_VOLUME_ADSR_HI
    vals = [_check7(n, v) for n, v in (("attack", attack), ("decay", decay),
                                         ("sustain_level", sustain_level), ("sustain_time", sustain_time))]
    return message(device, code, [sample_index & 0x7F, *vals])


def pitch_ad(device: int, sample_index: int, attack: int, decay: int, amount: int) -> bytes:
    """SysEx #21/#22 — values match the MSBs of NRPN#1, #2, #3."""
    code = CODE_PITCH_AD_LO if sample_index < 128 else CODE_PITCH_AD_HI
    vals = [_check7(n, v) for n, v in (("attack", attack), ("decay", decay), ("amount", amount))]
    return message(device, code, [sample_index & 0x7F, *vals, 0, 0])


def save_settings(device: int) -> bytes:
    """SysEx #9 — persist settings on the cart. (Payload assumed empty.)"""
    return message(device, CODE_SAVE_SETTINGS)


# ---------------------------------------------------------------- DSP via CC

# Each DSP register is reachable through two CCs: the first writes value*2,
# the second value*2+1 (so any 8-bit value can be sent with one 7-bit CC).
DSP_GLOBAL_CC = {
    "MVOLL": (24, 56), "MVOLR": (25, 57), "EVOLL": (26, 58), "EVOLR": (27, 59),
    "KON": (28, 60), "KOFF": (29, 61), "FLG": (30, 62), "PMON": (14, 46),
    "NON": (15, 47), "EON": (31, 63), "DIR": (80, 88), "ESA": (3, 35), "EFB": (9, 41),
    **{f"FIR{i}": (104 + i, 112 + i) for i in range(8)},
}
DSP_VOICE_CC = {
    "VOLL": (16, 48), "VOLR": (17, 49), "PL": (18, 50), "PH": (19, 51),
    "SRCN": (20, 52), "ADSR1": (21, 53), "ADSR2": (22, 54), "GAIN": (23, 55),
}


def dsp_register_cc(register: str, value: int, basic_channel: int = 0, voice: int = 0) -> bytes:
    """Raw 3-byte Control Change that writes `value` (0-255) to a DSP register.

    Global registers go to the basic channel; voice registers to basic channel + voice.
    """
    if not 0 <= value <= 255:
        raise SysExError("DSP register value must be 0..255")
    reg = register.upper()
    if reg in DSP_GLOBAL_CC:
        pair, channel = DSP_GLOBAL_CC[reg], basic_channel
    elif reg in DSP_VOICE_CC:
        if not 0 <= voice <= 7:
            raise SysExError("voice must be 0..7")
        pair, channel = DSP_VOICE_CC[reg], basic_channel + voice
    else:
        raise SysExError(f"unknown DSP register {register}")
    if not 0 <= channel <= 15:
        raise SysExError("MIDI channel out of range")
    cc = pair[value & 1]
    return bytes([0xB0 | channel, cc, value >> 1])
