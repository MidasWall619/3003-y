import random

import pytest

from smpak import sysex


def test_7bit_layout_matches_doc():
    # Header bit k holds the low bit of input byte k ("0GFEDCBA").
    assert sysex.encode7([1, 0, 0, 0, 0, 0, 0])[0] == 0b0000001
    assert sysex.encode7([0, 0, 0, 0, 0, 0, 1])[0] == 0b1000000
    assert sysex.encode7([0xFF] * 7) == bytes([0x7F] + [0x7F] * 7)
    # Partial group of n bytes: header holds the n low bits, first byte at bit 0.
    assert sysex.encode7([0, 1]) == bytes([0b10, 0, 0])
    assert sysex.encode7([0x81]) == bytes([1, 0x40])


def test_7bit_roundtrip_and_length():
    rnd = random.Random(0)
    for n in list(range(1, 40)) + [127, 128, 300]:
        data = rnd.randbytes(n)
        enc = sysex.encode7(data)
        assert len(enc) == sysex.encoded_length(n) == -(-n * 8 // 7)
        assert all(b < 0x80 for b in enc)
        assert sysex.decode7(enc, n) == data
    assert sysex.encoded_length(128) == 147


def test_write_packet_fields_roundtrip():
    rnd = random.Random(1)
    for _ in range(500):
        n = rnd.randint(1, 128)
        addr = rnd.randint(0x100, 0x10000 - n)
        idx = rnd.randint(0, 200)
        data = rnd.randbytes(n)
        msg = sysex.write_spc_memory(3, addr, data, idx)
        assert msg[0] == 0xF0 and msg[-1] == 0xF7
        assert all(b < 0x80 for b in msg[1:-1])
        assert msg[1:7] == bytes([0, 2, 0x3E, 3, 0, 0x0F])
        p = sysex.parse_write_spc_memory(msg)
        assert (p.addr, p.data, p.packet_index, p.device) == (addr, data, idx % 32, 3)


def test_write_packet_checksum_detects_corruption():
    msg = bytearray(sysex.write_spc_memory(0, 0x1234, bytes(range(100)), 5))
    msg[20] ^= 1
    with pytest.raises(sysex.SysExError):
        sysex.parse_write_spc_memory(bytes(msg))


def test_write_packet_limits():
    with pytest.raises(sysex.SysExError):
        sysex.write_spc_memory(0, 0x00FF, b"x", 0)        # reserved page
    with pytest.raises(sysex.SysExError):
        sysex.write_spc_memory(0, 0xFFF0, bytes(17), 0)   # past the end
    with pytest.raises(sysex.SysExError):
        sysex.write_spc_memory(0, 0x1000, bytes(129), 0)  # too big
    sysex.write_spc_memory(0, 0xFF80, bytes(128), 0)      # exactly to the end is fine


def test_handshake_roundtrip():
    for code in (sysex.ACK, sysex.NAK, sysex.WAIT):
        hs = sysex.parse_handshake(sysex.handshake(0, code, 33))
        assert hs.code == code and hs.packet_index == 1
    assert sysex.parse_handshake(bytes([0xB0, 1, 2])) is None


def test_root_pitch_encoding():
    m = sysex.root_pitch(0, 5, 69.0)
    assert m[6:11] == bytes([0x10, 5, 69, 0, 0])
    m = sysex.root_pitch(0, 200, 60.5)
    assert m[6] == 0x11 and m[7] == 200 - 128 and m[8:11] == bytes([60, 64, 0])
    for s in (12.3456, 60.0001, 99.99):
        xx, yy, zz = sysex.root_pitch(0, 0, s)[8:11]
        assert abs(sysex.decode_root_pitch(xx, yy, zz) - s) < 1 / 16384 + 1e-12
    assert sysex.semitones_from_hz(440) == 69


def test_dsp_cc_even_odd():
    assert sysex.dsp_register_cc("DIR", 2) == bytes([0xB0, 80, 1])
    assert sysex.dsp_register_cc("DIR", 3) == bytes([0xB0, 88, 1])
    assert sysex.dsp_register_cc("ESA", 0xDF, basic_channel=2) == bytes([0xB2, 35, 0x6F])
    assert sysex.dsp_register_cc("SRCN", 10, basic_channel=1, voice=3) == bytes([0xB4, 20, 5])
    with pytest.raises(sysex.SysExError):
        sysex.dsp_register_cc("NOPE", 1)
