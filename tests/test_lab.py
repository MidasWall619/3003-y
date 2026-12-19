import math

import numpy as np
import pytest

from smpak import brr
from smpak.lab import chip, crush, stretch
from smpak.pitch import yin
from smpak.session import Session, SessionError, Slot
from tests.helpers import looped_tone_brr, tone


def cents(a, b):
    return 1200 * math.log2(a / b)


def session_of(brrs, first=0, root=69.0, loop=0):
    s = Session()
    for i, d in enumerate(brrs):
        s.put(Slot.make(first + i, f"s{i}", d, loop, root))
    return s


def hf_ratio(x, rate=32000, cutoff=4000):
    sp = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1 / rate)
    return sp[f > cutoff].sum() / max(sp.sum(), 1e-12)


# ------------------------------------------------------------------ chip model

def test_srcn_change_waits_for_loop_point():
    # two looped grains of exactly 64 samples: a constant +level and a constant -level
    up, _ = brr.encode(np.full(64, 0.5), loop_start=0)
    dn, _ = brr.encode(np.full(64, -0.5), loop_start=0)
    s = session_of([up, dn])
    ram, dp = chip.ram_from_session(s)
    c = chip.Chip(ram, dp)
    c.key_on(0, 0, 0x1000)
    switch = 1000 / 32000                      # mid-loop: 1000 = 15*64 + 40
    y = c.render(0.1, [(switch, lambda ch: ch.set_srcn(0, 1))])[:, 0]
    assert np.all(y[1000:1024 - 2] > 0.2)      # still the old grain until the loop wraps at 1024
    assert np.all(y[1030:1100] < -0.2)         # new grain right after the boundary


def test_echo_feedback_decay_and_freeze():
    d, lb, _ = looped_tone_brr(440)
    ram, dp = chip.ram_from_session(session_of([d], loop=lb))
    c = chip.Chip(ram, dp)
    c.echo_write, c.esa, c.edl, c.efb, c.evol, c.mvol = True, 0xE0, 2, 64, (127, 127), (0, 0)
    c._esa_l, c._edl_l = c.esa, c.edl
    c.key_on(0, 0, 0x1000, echo=True)
    y = c.render(0.6, [(0.02, lambda ch: ch.key_off(0))])[:, 0]
    rep = 2 * 512                                 # EDL 2 = 32 ms = 1024 frames
    a1 = np.abs(y[rep + 100:2 * rep]).max()
    a2 = np.abs(y[2 * rep + 100:3 * rep]).max()
    assert abs(a2 / a1 - (64 / 128) * (127 / 128)) < 0.05

    # near-infinite hold: capture, stop feeding the echo, let it recirculate for 10 s
    c = chip.Chip(ram, dp)
    fz = stretch.echo_freeze_settings(edl=4)
    c.echo_write, c.esa, c.evol, c.mvol = True, 0xD0, (127, 127), (0, 0)
    c.edl, c.efb, c.fir = fz["edl"], fz["efb"], fz["fir"]
    c._esa_l, c._edl_l = c.esa, c.edl
    c.key_on(0, 0, 0x1000, echo=True)

    def stop_feed(ch):
        ch.v[0].echo = False
        ch.key_off(0)

    y = c.render(10.0, [(0.5, stop_feed)])[:, 0]
    early = np.abs(y[int(1.0 * 32000):int(1.5 * 32000)]).max()
    late = np.abs(y[int(9.5 * 32000):]).max()
    assert early > 0.1 and late > early * 0.8, (early, late)


def test_echo_corrodes_samples_it_overlaps():
    d, lb, _ = looped_tone_brr(330)
    s = session_of([d], loop=lb)
    plan = s.plan()
    ram, dp = chip.ram_from_session(s)
    start = plan.addresses[0]
    before = bytes(ram[start:start + len(d)])
    dir_before = bytes(ram[dp << 8:(dp << 8) + 1024])
    c = chip.Chip(ram, dp)
    c.echo_write, c.efb, c.evol = True, 100, (60, 60)
    c.esa = c._esa_l = (start + 0xFF) >> 8          # echo buffer lands on the sample's pages
    c.edl = c._edl_l = 0
    c.key_on(0, 0, 0x1000, echo=True)
    y = c.render(1.0)[:, 0]
    after = bytes(c.ram[start:start + len(d)])
    assert after != before                           # the sample itself was rewritten
    assert bytes(c.ram[dp << 8:(dp << 8) + 1024]) == dir_before   # directory untouched
    assert np.isfinite(y).all()


# ------------------------------------------------------------------ stretching

def test_grain_table_freeze_is_steady_and_in_tune():
    sr = 44100
    x = tone(220, 1.2, rate=sr) * np.linspace(1, 0.5, int(1.2 * sr))
    gt = stretch.grain_table(x, sr, grain_ms=60)
    assert gt.notes and "pitch-synchronous" in gt.notes[0]
    s = session_of(gt.grains, first=100, root=gt.root)
    ram, dp = chip.ram_from_session(s)
    c = chip.Chip(ram, dp)
    # play A3 (57): the grains were made from a 220 Hz recording
    c.key_on(0, 103, int(round(2 ** ((57 - gt.root) / 12) * 0x1000)))
    y = c.render(4.0)[:, 0]
    f, conf = yin(y[8000:24000])
    assert conf > 0.9 and abs(cents(f, 220)) < 8
    lv = [np.abs(y[i:i + 4000]).max() for i in range(8000, 120000, 16000)]
    assert max(lv) - min(lv) < 0.02                  # frozen: no decay, no drift


def test_grain_scan_seams_are_smooth():
    sr = 32000
    rng = np.random.default_rng(3)
    # unpitched material: filtered noise with a slow swell
    x = np.convolve(rng.standard_normal(sr * 2), np.ones(8) / 8, "same") * np.hanning(sr * 2)
    gt = stretch.grain_table(x, sr, grain_ms=80, pitched=False)
    s = session_of(gt.grains, first=10, root=gt.root)
    ram, dp = chip.ram_from_session(s)
    c = chip.Chip(ram, dp)
    c.key_on(0, 10, 0x1000)
    ev = stretch.scan_positions(len(gt.grains), gt.grain_seconds, speed=0.1, seconds=6)
    y = c.render(6.0, [(t, (lambda g: lambda ch: ch.set_srcn(0, 10 + g))(g)) for t, g in ev])[:, 0]
    d = np.abs(np.diff(y))
    assert d.max() < 12 * np.percentile(d, 99)        # no clicks at grain/loop seams


def test_scan_positions_speed_and_freeze():
    ev = stretch.scan_positions(100, 0.05, speed=0.1, seconds=10)   # 5 s source at 0.1x
    assert ev[0] == (0.0, 0) and 18 <= ev[-1][1] <= 21             # 1 s of source in 10 s
    assert len(stretch.scan_positions(100, 0.05, speed=0.0, seconds=60, start=0.5)) == 1


def test_paulstretch_texture_loops_seamlessly():
    sr = 32000
    x = tone(330, 1.0, rate=sr)
    y = stretch.paulstretch(x, sr, stretch=40, out_seconds=3)
    assert len(y) == 3 * sr and np.max(np.abs(y)) <= 0.91
    p = stretch.texture(x, sr, stretch=40, seconds=2, target_rate=16000)
    assert p.loop_block == 0
    assert abs(p.root - (12 * math.log2(330 / 440) + 69 + 12)) < 0.3   # 16 kHz storage: +1 octave
    pcm = brr.decode(p.brr, 0, loops=1).astype(float)
    n = len(p.brr) // 9 * 16
    seam = abs(pcm[n] - pcm[n - 1])
    assert seam < 6 * np.percentile(np.abs(np.diff(pcm)), 99)


# ------------------------------------------------------------------ crushing

def test_bitcrush_modes():
    t = np.arange(3200) / 32000
    x = 0.7 * np.sin(2 * np.pi * 300 * t)
    ref = np.round(x * 32767)

    def err(data):
        return np.sqrt(np.mean((brr.decode(data).astype(float) - ref) ** 2))

    clean, _ = crush.bitcrush(x)
    coarse, _ = crush.bitcrush(x, min_range=9)
    coarser, _ = crush.bitcrush(x, min_range=11)
    assert err(clean) < err(coarse) < err(coarser)
    # overflow mode lets the wrap-around glitch through on a full-scale square
    sq = np.sign(np.sin(2 * np.pi * 150 * t))
    safe, _ = crush.bitcrush(sq * 0.999, filters=(3,), min_range=12)
    wild, _ = crush.bitcrush(sq * 0.999, filters=(3,), min_range=12, overflow=True)
    jumps = lambda d: int(np.sum(np.abs(np.diff(brr.decode(d).astype(int))) > 40000))  # noqa: E731
    assert jumps(wild) >= jumps(safe)


def test_alias_folds_energy_down():
    sr = 32000
    t = np.arange(sr) / sr
    x = np.sin(2 * np.pi * 7000 * t)
    y = crush.alias(x, sr, 8000)          # 7 kHz can't exist at 8 kHz: folds to 1 kHz
    held = np.repeat(y, 4)[:sr]
    sp = np.abs(np.fft.rfft(held))
    f = np.fft.rfftfreq(len(held), 1 / sr)
    assert abs(f[np.argmax(sp[f < 3500])] - 1000) < 20


def test_generations_lose_highs_progressively():
    sr = 32000
    rng = np.random.default_rng(1)
    x = rng.uniform(-0.6, 0.6, 3200)
    g = crush.generations(x, sr, passes=8, keep=(1, 4, 8))
    hf = [hf_ratio(g[k]) for k in (1, 4, 8)]
    assert hf[0] > hf[1] > hf[2]


def test_rot_keeps_structure_and_is_repeatable():
    d, lb, _ = looped_tone_brr(440)
    r1 = crush.rot(d, 0.5, seed=7)
    assert r1 != d and r1 == crush.rot(d, 0.5, seed=7)
    assert [b & 3 for b in r1[::9]] == [b & 3 for b in d[::9]]     # END/LOOP flags intact
    assert brr.scan(r1, 0, lb * 9).num_blocks == len(d) // 9       # still a valid, loopable sample
    series = crush.rot_series(d, steps=5, amount=0.1)
    diffs = [sum(a != b for a, b in zip(d, s)) for s in series]
    assert diffs == sorted(diffs) and diffs[-1] > diffs[0]


def test_session_groups_and_free_run():
    s = Session()
    for i in range(3):
        s.put(Slot.make(10 + i, f"g{i}", looped_tone_brr()[0], 0, 69, group="grains:pad", group_index=i))
    s.put(Slot.make(14, "x", looped_tone_brr()[0], 0, 69))
    assert [x.slot for x in s.groups()["grains:pad"]] == [10, 11, 12]
    assert s.free_run(3, start=10) == 15 and s.free_run(2) == 0
    with pytest.raises(SessionError):
        Session(slots=[Slot.make(i, "f", b"\x03" + bytes(8), None, 60) for i in range(256)]).free_run(1)
    assert Session.from_json(s.to_json()).groups()["grains:pad"][2].group_index == 2
