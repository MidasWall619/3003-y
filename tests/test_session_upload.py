import base64
import os
import subprocess
import sys

import pytest

from smpak import spc, sysex, upload
from smpak.session import Session, SessionError, Slot
from smpak.transport import ThreadedLink, VirtualCart
from tests.helpers import looped_tone_brr, make_spc, tone, write_wav_with_loop

ROOT = os.path.dirname(os.path.dirname(__file__))


def b64(d):
    return base64.b64encode(d).decode()


def build_session(n=5):
    s = Session()
    for i in range(n):
        data, lb, f = looped_tone_brr(220 * (i + 1))
        s.put(Slot(i * 7, f"tone{i}", b64(data), lb, 60.0 + i, adsr=[10, 20, 100, 30] if i == 2 else None))
    return s


def test_plan_layout():
    s = build_session()
    plan = s.plan()
    img = plan.image()
    regions = sorted((a, a + s.get(sl).size) for sl, a in plan.addresses.items())
    assert regions[0][0] >= plan.silent_addr + 9
    for (a1, e1), (a2, _) in zip(regions, regions[1:]):
        assert e1 <= a2
    assert plan.end <= plan.limit <= s.echo_start
    # unused directory entries -> silent loop block
    e = 100 * 4
    assert img[e:e + 4] == bytes([plan.silent_addr & 0xFF, plan.silent_addr >> 8] * 2)
    assert "slot" in plan.report()


def test_plan_dedupes_identical_data():
    s = build_session(1)
    s.put(Slot(50, "copy", s.get(0).brr_b64, s.get(0).loop_block, 72.0))
    plan = s.plan()
    assert plan.addresses[0] == plan.addresses[50]


def test_plan_overflow():
    s = Session(echo_reserve_edl=15)
    big = b64(bytes(9 * 4000))
    s.put(Slot(0, "big", big, None, 60))
    with pytest.raises(SessionError):
        s.plan()


def test_json_roundtrip():
    s = build_session()
    t = Session.from_json(s.to_json())
    assert [x.__dict__ for x in t.slots] == [x.__dict__ for x in s.slots]


def check_cart(cart, s):
    for sl in s.slots:
        data, lb = cart.sample(sl.slot)
        assert data == sl.brr and lb == sl.loop_block
        assert abs(cart.root_pitch[sl.slot] - sl.root) < 1e-4
    assert cart.dsp[0x5D] == s.dir_page and cart.dsp[0x6D] == s.echo_start >> 8
    assert cart.adsr == {14: (10, 20, 100, 30)}


@pytest.mark.parametrize("faults", [{}, {"nak_rate": 0.2}, {"drop_rate": 0.15}, {"corrupt_rate": 0.2},
                                    {"wait_rate": 0.3}])
def test_upload_closed_loop_with_faults(faults):
    s = build_session()
    cart = VirtualCart(seed=11, **faults)
    st = upload.upload(s, cart, timeout=0.01, wait_timeout=0.05, max_retries=20)
    check_cart(cart, s)
    if faults:
        assert st.resends > 0 or st.waits > 0
    assert st.mode == "closed-loop"


def test_upload_threaded_latency():
    s = build_session(2)
    cart = VirtualCart(seed=2, nak_rate=0.1)
    link = ThreadedLink(cart, latency=0.0005)
    st = upload.upload(s, link, timeout=0.2)
    link.flush()
    for sl in s.slots:
        assert cart.sample(sl.slot)[0] == sl.brr
    assert st.packets == -(-(s.plan().end - s.plan().start) // 128)


def test_upload_falls_back_to_open_loop_when_cart_is_silent():
    s = build_session(1)
    cart = VirtualCart(silent=True)
    st = upload.upload(s, cart, timeout=0.005, pace=0.0)
    assert st.mode.startswith("open-loop") and st.warnings
    assert cart.sample(0)[0] == s.get(0).brr


def test_upload_failure_and_cancel():
    s = build_session(1)

    class Failing(VirtualCart):
        def _sysex(self, msg):
            if msg[6] == sysex.CODE_WRITE_SPC_MEMORY:
                self._reply(sysex.FAILURE, msg[7] & 0x1F)

    with pytest.raises(upload.UploadError, match="FAILURE"):
        upload.upload(s, Failing(), timeout=0.01)
    with pytest.raises(upload.UploadError, match="cancelled"):
        upload.upload(s, VirtualCart(), cancel=lambda: True)


def test_rip_upload_rerip_is_lossless():
    """SPC -> session -> lossy MIDI link -> cart RAM -> rip again: identical BRR."""
    samples = [looped_tone_brr(f)[:2] for f in (110, 330, 990)]
    raw, _ = make_spc(samples)
    ripped = spc.rip(spc.load(raw))
    s = Session()
    for i, r in enumerate(ripped):
        s.put(Slot(40 + i, f"r{i}", b64(r.brr), r.loop_block, r.root or 60))
    cart = VirtualCart(nak_rate=0.1, corrupt_rate=0.1, seed=4)
    upload.upload(s, cart, timeout=0.01, max_retries=30)
    # Snapshot the virtual cart as an SPC and rip it again.
    snap = bytearray(raw)
    snap[0x100:0x10100] = cart.ram
    snap[0x10100 + 0x5D] = cart.dsp[0x5D]
    again = {r.source_index: r for r in spc.rip(spc.load(bytes(snap)))}
    assert sorted(again) == [sl.slot for sl in s.slots]
    for sl in s.slots:
        assert again[sl.slot].brr == sl.brr and again[sl.slot].loop_block == sl.loop_block
        assert cart.sample(sl.slot) == (sl.brr, sl.loop_block)


def test_cli_end_to_end(tmp_path):
    def run(*args):
        r = subprocess.run([sys.executable, "-m", "smpak", *args], cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr + r.stdout
        return r.stdout

    sess = str(tmp_path / "s.json")
    wav = str(tmp_path / "pad.wav")
    write_wav_with_loop(wav, tone(196, 1.0, rate=44100), 44100, loop=(20000, 30000), root=55)
    raw, _ = make_spc([looped_tone_brr(f)[:2] for f in (440, 660)])
    spcp = tmp_path / "game.spc"
    spcp.write_bytes(raw)

    run("new", sess)
    out = run("add", sess, wav, "--name", "Pad", "--fade-in", "5", "--slot", "0")
    assert "loop at block" in out and "G3" in out
    out = run("spc-info", str(spcp))
    assert "2 samples" in out
    run("rip", str(spcp), "-o", str(tmp_path / "rip"), "--session", sess)
    assert len(os.listdir(tmp_path / "rip")) == 2
    out = run("show", sess)
    assert "slot   1" in out and "slot   2" in out
    run("set", sess, "2", "--move", "120", "--tune", "+25", "--adsr", "1,2,3,4")
    run("remove", sess, "1")
    run("preview", sess, "0", "--note", "67", "-o", str(tmp_path / "p.wav"))
    out = run("upload", sess, "--virtual")
    assert "all samples match" in out
    syx = tmp_path / "s.syx"
    out = run("upload", sess, "--export-syx", str(syx))
    assert "CC80=1" in out
    blob = syx.read_bytes()
    msgs = [m + b"\xf7" for m in blob.split(b"\xf7") if m]
    assert all(m[0] == 0xF0 for m in msgs)
    pkts = [sysex.parse_write_spc_memory(m) for m in msgs if m[6] == 0x0F]
    assert pkts[0].addr == 0x200
