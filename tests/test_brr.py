import numpy as np
import pytest

from smpak import brr
from tests.helpers import tone


def snr(ref, out):
    ref = ref.astype(float)
    e = out.astype(float) - ref
    return 10 * np.log10(np.sum(ref ** 2) / max(np.sum(e ** 2), 1e-9))


def test_decoder_known_values():
    # filter 0, range 12, nibbles 7 and -8
    blk = bytes([0xC0, 0x78] + [0] * 7)
    out, _, _ = brr.decode_block(blk, 0, 0)
    assert out[0] == 28672 and out[1] == -32768
    # invalid ranges 13-15 decode negative nibbles to -2048 (stored doubled) and others to 0
    out, _, _ = brr.decode_block(bytes([0xD0, 0x87] + [0] * 7), 0, 0)
    assert out[0] == -4096 and out[1] == 0


def test_decoder_wraps_like_hardware():
    # filter 1 prediction drives s past 16383 -> the doubled result wraps negative
    out, _, _ = brr.decode_block(bytes([0xC4, 0x77] + [0x77] * 7), 0, 0)
    assert min(out) < 0 < out[0]


@pytest.mark.parametrize("kind", ["tone", "noise", "square"])
def test_encode_quality(kind):
    rng = np.random.default_rng(0)
    if kind == "tone":
        x = tone(523.25, 0.2)
    elif kind == "noise":
        x = rng.uniform(-0.6, 0.6, 6400)
    else:
        x = np.sign(np.sin(2 * np.pi * 200 * np.arange(6400) / 32000)) * 0.999
    x = x[: len(x) // 16 * 16]
    ref = np.round(x * 32767).astype(np.int16)
    data, _ = brr.encode(x)
    out = brr.decode(data)
    assert len(out) == len(ref)
    assert snr(ref, out) > {"tone": 40, "noise": 18, "square": 20}[kind]
    # never trips the 15-bit wrap: no sign flips against a large reference
    assert not np.any((np.abs(ref) > 8000) & (np.sign(out) != np.sign(ref)))


def test_flags_and_loop_stability():
    x = tone(440, 0.1)[:1600]
    data, lb = brr.encode(x, loop_start=320)
    assert lb == 20
    headers = data[::9]
    assert all(h & 1 == 0 for h in headers[:-1])
    assert headers[-1] & 3 == 3
    assert (headers[0] >> 2) & 3 == 0 and (headers[lb] >> 2) & 3 == 0
    # Each pass through the loop decodes identically (filter-0 loop block).
    y = brr.decode(data, lb, loops=3)
    L = len(x) - 320
    for k in range(1, 4):
        assert np.array_equal(y[320:320 + L], y[320 + k * L:320 + (k + 1) * L])


def test_scan():
    data, lb = brr.encode(tone(440, 0.05)[:800], loop_start=160)
    ram = bytes(0x1000) + data
    info = brr.scan(ram, 0x1000, 0x1000 + lb * 9)
    assert info.num_blocks == len(data) // 9 and info.loop_block == lb
    with pytest.raises(brr.BRRError):
        brr.scan(ram, 0x1000, 0x1000 + 5)   # misaligned loop


def test_bad_lengths():
    with pytest.raises(brr.BRRError):
        brr.encode(np.zeros(15))
    with pytest.raises(brr.BRRError):
        brr.encode(np.zeros(32), loop_start=8)


def _ref_decode(data):
    """Independent reference: BRRtools' 15-bit-domain formulation, transcribed."""
    p1 = p2 = 0
    out = []
    for b in range(0, len(data), 9):
        hdr = data[b]
        filt, shift = (hdr >> 2) & 3, hdr >> 4
        for i in range(16):
            byte = data[b + 1 + i // 2]
            nyb = byte >> 4 if i % 2 == 0 else byte & 15
            if nyb >= 8:
                nyb -= 16
            if filt == 0:
                pred = 0
            elif filt == 1:
                pred = p1 + ((-p1) >> 4)
            elif filt == 2:
                pred = (p1 << 1) + ((-(p1 + (p1 << 1))) >> 5) - p2 + (p2 >> 4)
            else:
                pred = (p1 << 1) + ((-(p1 + (p1 << 2) + (p1 << 3))) >> 6) - p2 + ((p2 + (p2 << 1)) >> 4)
            delta = (nyb << shift) >> 1 if shift <= 12 else (0 if nyb >= 0 else -2048)
            a = max(-0x8000, min(0x7FFF, pred + delta))
            if a > 0x3FFF:
                a -= 0x8000
            elif a < -0x4000:
                a += 0x8000
            p2, p1 = p1, a
            out.append(2 * a)
    return out


def test_decoder_matches_independent_reference_fuzz():
    import random
    rnd = random.Random(42)
    for _ in range(400):
        nblocks = rnd.randint(1, 12)
        data = bytearray(rnd.randbytes(nblocks * 9))
        for k in range(nblocks):   # bias toward big ranges / resonant filters to hit wrap cases
            if rnd.random() < 0.5:
                data[k * 9] = (rnd.randint(9, 15) << 4) | (rnd.randint(2, 3) << 2) | (data[k * 9] & 3)
        assert list(brr.decode(bytes(data))) == _ref_decode(bytes(data))


@pytest.mark.skipif(brr._brrenc is None, reason="C encoder not built")
@pytest.mark.parametrize("seed", range(6))
def test_c_encoder_is_bit_exact_with_python(seed):
    rng = np.random.default_rng(seed)
    kinds = [dict(), dict(filters=(2, 3), min_range=6), dict(allow_overflow=True),
             dict(filters=(1,), max_range=4, first_block_filter0=False), dict(min_range=10, allow_overflow=True),
             dict(filters=(3,), min_range=3)]
    for kw in kinds:
        x = rng.uniform(-1, 1, 160 * 16) * rng.uniform(0.1, 1.2)
        x[: 320] = np.sin(np.arange(320) * 0.3)          # some smooth material too
        ls = 16 * int(rng.integers(0, 100)) if seed % 2 else None
        try:
            brr._force_python = True
            a = brr.encode(np.clip(x, -1, 1), loop_start=ls, **kw)
        finally:
            brr._force_python = False
        b = brr.encode(np.clip(x, -1, 1), loop_start=ls, **kw)
        assert a == b, kw
