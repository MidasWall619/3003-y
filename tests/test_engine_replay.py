"""End-to-end: plug-in engine (C++) -> MIDI the cart would receive -> S-DSP model -> audio checks."""
import math
import os
import shutil
import subprocess

import numpy as np
import pytest

from smpak.lab import chip, stretch
from smpak.lab.replay import CartReplay, parse_trace
from smpak.pitch import yin
from smpak.session import Session, Slot
from tests.helpers import tone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def sim(tmp_path_factory):
    exe = os.environ.get("SMPAK_SIM")
    if exe and os.path.exists(exe):
        return exe
    cxx = shutil.which("g++") or shutil.which("clang++")
    if not cxx:
        pytest.skip("no C++ compiler to build the engine simulator")
    out = str(tmp_path_factory.mktemp("sim") / "smpak_sim")
    subprocess.run([cxx, "-std=c++17", "-O2", "-o", out, os.path.join(ROOT, "plugin/tools/smpak_sim.cpp")],
                   check=True)
    return out


def run_engine(sim, session: Session, script: str, tmp_path):
    sp, cp = tmp_path / "s.json", tmp_path / "script.txt"
    session.save(sp)
    cp.write_text(script)
    r = subprocess.run([sim, str(sp), str(cp)], capture_output=True, text=True, check=True)
    return parse_trace(r.stdout)


def render(session: Session, trace, seconds):
    ram, dp = chip.ram_from_session(session)
    c = chip.Chip(ram, dp)
    rp = CartReplay(c)
    y = c.render(seconds, rp.events(trace))
    return y.mean(axis=1), c


def cents(a, b):
    return 1200 * math.log2(a / b)


def grain_session(x, rate, grain_ms=60, echo_reserve=4):
    gt = stretch.grain_table(x, rate, grain_ms)
    s = Session(echo_reserve_edl=echo_reserve)
    for i, g in enumerate(gt.grains):
        s.put(Slot.make(i, f"g{i}", g, 0, gt.root, group="grains:test", group_index=i))
    return s, gt


def test_plan_matches_python(sim, tmp_path):
    s, _ = grain_session(tone(220, 0.5, rate=32000), 32000)
    s.put(Slot.make(150, "dup", s.get(3).brr, 0, 60.0))           # deduped like Python does
    s.save(tmp_path / "p.json")
    out = subprocess.run([sim, str(tmp_path / "p.json"), "--plan"], capture_output=True, text=True, check=True).stdout
    addr = {int(l.split()[1]): int(l.split()[2]) for l in out.splitlines() if l.startswith("slot")}
    plan = s.plan()
    assert addr == plan.addresses
    assert f"echo_start {s.echo_start}" in out


def test_freeze_holds_pitch_forever(sim, tmp_path):
    s, gt = grain_session(tone(220, 1.2, rate=44100), 44100)
    trace = run_engine(sim, s, "0 set speed 0\n0 set position 0.4\n0.05 noteon 57 120\n4 end\n", tmp_path)
    y, _ = render(s, trace, 4.0)
    f, conf = yin(y[16000:40000])
    assert conf > 0.9 and abs(cents(f, 220)) < 10
    lv = [np.abs(y[i:i + 4000]).max() for i in range(16000, 120000, 16000)]
    assert min(lv) > 0.2 and max(lv) - min(lv) < 0.03


def test_scan_stretches_time(sim, tmp_path):
    # source: 0.5 s at 220 Hz then 0.5 s at 330 Hz; stretched 8x the switch lands at ~4 s
    sr = 32000
    x = np.concatenate([tone(220, 0.5, rate=sr), tone(330, 0.5, rate=sr)])
    s, gt = grain_session(x, sr, grain_ms=50)
    src_len = len(gt.grains) * gt.grain_seconds
    trace = run_engine(sim, s, "0 set speed 0.125\n0 set position 0\n0.01 noteon 57 120\n7 end\n", tmp_path)
    y, _ = render(s, trace, 7.0)
    t_switch = 0.01 + 0.5 * src_len / 0.125

    def pitch_at(t):
        i = int(t * 32000)
        f, conf = yin(y[i:i + 4096])
        return f
    # same note held, but the material changes from the 220 part to the 330 part (ratio 1.5)
    early, late = pitch_at(t_switch - 1.0), pitch_at(t_switch + 1.0)
    assert abs(cents(late / early, 1.5)) < 25
    # and the change happens near the predicted stretched time
    times = np.arange(t_switch - 0.8, t_switch + 0.8, 0.05)
    ratios = [pitch_at(t) / early for t in times]
    crossing = next(t for t, r in zip(times, ratios) if r > 1.25)
    assert abs(crossing - t_switch) < 0.25


def test_engine_echo_freeze_recirculates(sim, tmp_path):
    s, gt = grain_session(tone(330, 0.6, rate=32000), 32000, echo_reserve=4)
    script = ("0 set echo 1\n0 set delay 4\n0 set wet 0.8\n0 set feedback 0.5\n0 set speed 0\n"
              "0.05 noteon 64 120\n1.0 set freeze 1\n1.0 noteoff 64\n9 end\n")
    trace = run_engine(sim, s, script, tmp_path)
    y, c = render(s, trace, 9.0)
    early = np.abs(y[int(1.6 * 32000):int(2.2 * 32000)]).max()
    late = np.abs(y[int(8.2 * 32000):]).max()
    assert early > 0.05 and late > 0.85 * early, (early, late)


def test_engine_corrode_stays_inside_its_sample(sim, tmp_path):
    sr = 32000
    s = Session(echo_reserve_edl=4)
    other = stretch.grain_table(tone(440, 0.3, rate=sr), sr, 40)
    for i, g in enumerate(other.grains):
        s.put(Slot.make(i, f"o{i}", g, 0, other.root, group="grains:other", group_index=i))
    from smpak import audio
    big = audio.prepare(audio.WavData(sr, tone(110, 1.0, rate=sr)), audio.PrepOptions(root=45, loop_start=0))
    s.put(Slot.make(100, "victim", big.brr, big.loop_block, big.root))
    plan = s.plan()
    ram0, dp = chip.ram_from_session(s)
    script = ("0 set source 1\n0 set echo 1\n0 set delay 2\n0 set wet 0.6\n0 set feedback 0.6\n"
              "0.05 noteon 45 120\n0.3 set corrode 1\n4 end\n")
    trace = run_engine(sim, s, script, tmp_path)
    y, c = render(s, trace, 4.0)
    a, n = plan.addresses[100], len(big.brr)
    changed = [i for i in range(0x10000) if c.ram[i] != ram0[i]]
    inside = [i for i in changed if a <= i < a + n]
    in_echo = [i for i in changed if s.echo_start <= i < 0xFFC0]
    assert inside, "corrode should rewrite the victim sample"
    assert len(inside) + len(in_echo) == len(changed), "echo wrote outside the victim and the echo reserve"
    assert np.isfinite(y).all()
