import time
import zipfile

import numpy as np

from smpak import romrip
from tests.helpers import looped_tone_brr, make_spc
from tests.romgen import make_rom


def test_finds_samples_hidden_in_rom_like_data():
    """Code, graphics tiles, text, padding and noise with ~50 real samples hidden inside."""
    total = found = junk = 0
    for seed in (0, 1):
        rom, truth = make_rom(seed, size=2 << 20)
        t0 = time.time()
        hits = romrip.scan(rom, max_results=100000, detect_pitch=False)
        assert time.time() - t0 < 30
        ends = {h.offset + len(h.brr): h for h in hits}
        found += sum((o + len(b)) in ends and 0 <= ends[o + len(b)].offset - o <= 27 for o, b, _ in truth)
        junk += sum(1 for h in hits if not any(h.offset + len(h.brr) == o + len(b) for o, b, _ in truth))
        total += len(truth)
    assert found / total >= 0.8, (found, total)
    assert junk <= 6, junk


def test_exact_samples_and_loop_guess_in_packed_sound_ram():
    """Samples packed back to back (like a game's sound RAM): exact bytes, seamless loop guesses."""
    samples = [looped_tone_brr(f)[:2] for f in (110, 220, 330, 440, 550)]
    raw, truth = make_spc(samples, garbage_entries=False)
    ram = raw[0x100:0x10100]
    hits = {h.offset: h for h in romrip.scan(ram)}
    for _, addr, data, lb in truth:
        # these samples open with one silent (all-zero) block, which the scanner trims
        skip = 9 if not any(data[:9]) else 0
        h = hits[addr + skip]
        assert h.brr == data[skip:] and h.looped
        # the guessed loop must join up as smoothly as the real one (block numbers may differ)
        assert junction(h.brr, h.loop_block) <= 1.5 * junction(data[skip:], lb - skip // 9) + 0.5
        assert h.root is not None


def junction(data, loop_block):
    """Size of the jump where playback wraps from the end to the loop start, vs typical motion."""
    from smpak import brr
    x = brr.decode(data, loop_block, loops=1).astype(float)
    n = len(data) // 9 * 16
    d2 = np.abs(np.diff(x[n - 8:n + 8], 2)).max()
    return d2 / (np.percentile(np.abs(np.diff(x[:n], 2)), 95) or 1)


def test_zip_and_title(tmp_path):
    rom = bytearray(0x10000)
    rom[0x7FC0:0x7FC0 + 21] = b"SMPAK TEST GAME      "
    chk = 0x1234
    rom[0x7FDC:0x7FE0] = bytes([(chk ^ 0xFFFF) & 0xFF, (chk ^ 0xFFFF) >> 8, chk & 0xFF, chk >> 8])
    data, lb, _ = looped_tone_brr(330)
    rom[0x2000:0x2000 + len(data)] = data
    z = tmp_path / "game.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("game.sfc", bytes(rom))
    got, title = romrip.read_rom(str(z))
    assert got == bytes(rom) and title == "SMPAK TEST GAME"
    assert any(h.offset == 0x2009 and h.brr == data[9:] for h in romrip.scan(got))   # silent first block trimmed


def test_noise_alone_gives_nothing():
    rng = np.random.default_rng(4)
    assert romrip.scan(rng.integers(0, 256, 1 << 20, dtype=np.uint8).tobytes()) == []
