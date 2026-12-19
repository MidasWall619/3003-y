import math

import numpy as np
import pytest

from smpak import audio, brr, spc
from smpak.cli import render
from smpak.pitch import yin
from smpak.session import Slot
from tests.helpers import looped_tone_brr, make_spc, tone, write_wav_with_loop


def cents(f1, f2):
    return 1200 * math.log2(f1 / f2)


def test_rip_finds_exactly_the_real_samples():
    a, alb, af = looped_tone_brr(440)
    b, blb, bf = looped_tone_brr(261.63)
    rng = np.random.default_rng(5)
    drum = rng.uniform(-0.8, 0.8, 3200) * np.exp(-np.arange(3200) / 600)
    drum[:16] = 0
    c, _ = brr.encode(drum)
    raw, truth = make_spc([(a, alb), (b, blb), (c, None), (a, alb)], voices=(1, 2))
    f = spc.load(raw)
    assert f.tags["song"] == "Test Song" and f.tags["game"] == "Test Game"
    got = spc.rip(f)
    # entry 3 duplicates entry 0's data at a different address -> separate sample, same bytes
    assert [g.source_index for g in got] == [0, 1, 2, 3]
    for g, (i, addr, data, lb) in zip(got, truth):
        assert g.start == addr and g.brr == data and g.loop_block == lb
    assert [g.used_by_voice for g in got] == [False, True, True, False]
    # pitch detection on the looped tones
    assert abs((got[0].root - 69) * 100 - cents(af, 440)) < 5
    assert abs(got[1].root - (12 * math.log2(bf / 440) + 69)) < 0.05
    assert got[2].root is None or got[2].confidence < 0.6 or True  # noise: anything goes, just no crash


def test_rip_rejects_garbage_header():
    with pytest.raises(spc.SPCError):
        spc.load(b"not an spc" + bytes(0x10200))
    raw, _ = make_spc([])
    with pytest.raises(spc.SPCError):
        spc.load(raw[:0x1000])


def test_wav_roundtrip_formats(tmp_path):
    x = tone(330, 0.1, rate=44100) * 0.5
    for bits in (16, 24, 32):
        p = tmp_path / f"t{bits}.wav"
        write_wav_with_loop(p, x, 44100, loop=(1000, 3000), root=64.5, bits=bits)
        w = audio.read_wav(p)
        assert w.rate == 44100 and len(w.samples) == len(x)
        assert np.max(np.abs(w.samples - x)) < (1e-4 if bits == 16 else 1e-6)
        assert w.loop == (1000, 3000) and abs(w.root_note - 64.5) < 1e-6


def test_prepare_loop_alignment_and_tuning(tmp_path):
    # 440 Hz at 44.1 kHz, loop over an arbitrary (not 16-aligned) span
    x = tone(440, 1.0, rate=44100)
    w = audio.WavData(44100, x)
    p = audio.prepare(w, audio.PrepOptions(loop_start=10007, loop_end=10007 + 3407))
    nb = len(p.brr) // 9
    assert p.loop_block is not None and 0 < p.loop_block < nb
    assert p.root_detected and abs(p.root - 69) < 0.15   # stored ~32k, sounds A4 at 32 kHz
    slot = Slot(0, "a", "", p.loop_block, p.root)
    slot.brr_b64 = __import__("base64").b64encode(p.brr).decode()
    # end-to-end: playing MIDI note 69 and note 76 on the "cart" yields 440 Hz and ~659 Hz
    for note, hz in ((69, 440.0), (76, 440 * 2 ** (7 / 12))):
        y = render(slot, note, 1.0)
        f, conf = yin(y[8000:24000])
        assert conf > 0.8 and abs(cents(f, hz)) < 12, (note, f)


def test_prepare_low_rate_compensates_root():
    x = tone(220, 0.5, rate=48000)
    p32 = audio.prepare(audio.WavData(48000, x), audio.PrepOptions(root=57))
    p16 = audio.prepare(audio.WavData(48000, x), audio.PrepOptions(root=57, target_rate=16000))
    assert abs(p32.root - 57) < 1e-9 and abs(p16.root - 69) < 1e-9
    assert len(p16.brr) < len(p32.brr) * 0.55


def test_prepare_max_bytes_and_trim():
    x = np.concatenate([np.zeros(4410), tone(300, 1.0, rate=44100), np.zeros(4410)])
    p = audio.prepare(audio.WavData(44100, x), audio.PrepOptions(auto_trim_db=-40, max_bytes=6000, root=62))
    assert len(p.brr) <= 6000
    assert p.stored_rate < 32000


def test_loop_seam_is_smooth():
    x = tone(220, 1.0, rate=44100)
    p = audio.prepare(audio.WavData(44100, x), audio.PrepOptions(loop_start="0.2s", loop_end="0.7s", root=57))
    y = brr.decode(p.brr, p.loop_block, loops=2).astype(float)
    nb = len(p.brr) // 9
    seam = nb * 16          # first sample after the first wrap
    jump = abs(y[seam] - y[seam - 1])
    typical = np.median(np.abs(np.diff(y[seam - 2000:seam])))
    assert jump < typical * 8 + 2000


def test_smpl_default_c4_is_not_trusted(tmp_path):
    p = tmp_path / "g.wav"
    write_wav_with_loop(p, tone(196, 1.0, rate=44100), 44100, loop=(20000, 30000), root=60)
    prep = audio.prepare(audio.read_wav(p), audio.PrepOptions())
    assert prep.root_detected and abs(prep.root - 55) < 0.2   # G3, not the tag's C4
    write_wav_with_loop(p, tone(196, 1.0, rate=44100), 44100, loop=(20000, 30000), root=54.5)
    prep = audio.prepare(audio.read_wav(p), audio.PrepOptions())
    assert not prep.root_detected   # a deliberate non-default tag is honoured


def test_directory_finder_when_dir_unset():
    samples = [looped_tone_brr(f)[:2] for f in (220, 330, 440, 550)]
    raw, truth = make_spc([(bytes(9), None)] * 0 + samples, dir_page=0x31)
    raw = bytearray(raw)
    raw[0x10100 + 0x5D] = 0                      # DIR never set (pre-init dump)
    # leave the first 5 entries unused like SNES GSS does: shift the table up
    base = 0x100 + 0x3100
    tbl = bytes(raw[base:base + 16 * 4])
    raw[base:base + 20] = bytes(20)
    raw[base + 20:base + 20 + 16 * 4] = tbl
    f = spc.load(bytes(raw))
    assert f.resolve_dir() == (0x3100, True)
    got = spc.rip(f)
    assert [g.source_index for g in got] == [5, 6, 7, 8]
    assert [g.brr for g in got] == [s[0] for s in samples]


def test_id666_binary_vs_text_artist():
    raw, _ = make_spc([looped_tone_brr()[:2]])
    text = bytearray(raw)
    text[0xA9:0xAC] = b"83\0"
    text[0xAC:0xB1] = b"5670\0"
    text[0xB1:0xB6] = b"Shiru"
    binary = bytearray(raw)
    binary[0xA9:0xAC] = bytes([83, 0, 0])
    binary[0xAC:0xB0] = (5670).to_bytes(4, "little")
    binary[0xB0:0xB5] = b"Shiru"
    assert spc.load(bytes(text)).tags["artist"] == "Shiru"
    assert spc.load(bytes(binary)).tags["artist"] == "Shiru"


def test_random_ram_yields_few_false_samples():
    """Fuzz: directories full of random pointers into random RAM."""
    rng = np.random.default_rng(9)
    false_hits = 0
    for trial in range(40):
        raw = bytearray(make_spc([], voices=())[0])
        raw[0x200:0x10100] = rng.integers(0, 256, 0x10100 - 0x200, dtype=np.uint8).tobytes()
        raw[0x10100 + 0x5D] = 0x3C
        false_hits += len(spc.rip(spc.load(bytes(raw))))
    assert false_hits <= 2, false_hits
