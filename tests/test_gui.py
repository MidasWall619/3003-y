"""Headless playtests for the desktop app (skipped when PySide6 isn't installed)."""
import math
import os
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

from smpak import audio  # noqa: E402
from smpak.gui.dialogs import ImportWavDialog, SpcBrowserDialog  # noqa: E402
from smpak.gui.main_window import MainWindow  # noqa: E402
from smpak.gui.workers import VIRTUAL_PORT  # noqa: E402
from smpak.pitch import yin  # noqa: E402
from smpak.session import Session, Slot  # noqa: E402
from tests.helpers import looped_tone_brr, make_spc  # noqa: E402


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    yield a


def wait_until(app, cond, timeout=30.0):
    end = time.monotonic() + timeout
    while not cond():
        app.processEvents()
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.005)


@pytest.fixture
def no_prompts(monkeypatch):
    """Answer every question 'Yes'/'Discard' and swallow info boxes."""
    shown = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: (shown.append(a[2]), QMessageBox.Yes)[1])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    return shown


def bass_wav(path, freq=110.0):
    sr = 44100
    t = np.arange(int(1.6 * sr)) / sr
    note = (np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(4 * np.pi * freq * t)) * np.exp(-t * 1.2) * 0.6
    audio.write_wav(path, np.concatenate([np.zeros(int(0.3 * sr)), note, np.zeros(int(0.2 * sr))]), sr)
    return str(path)


def session_with(n):
    s = Session()
    for i in range(n):
        data, lb, _ = looped_tone_brr(220 * (i + 1))
        s.put(Slot.make(i, f"tone{i}", data, lb, 57.0 + 12 * i))
    return s


def test_import_dialog_trim_loop_encode(app, tmp_path):
    s = Session()
    d = ImportWavDialog(s, bass_wav(tmp_path / "bass.wav"), 33, _NullPlayer())
    d._auto_trim()
    assert abs(d.wave.markers["start"] - int(0.3 * 44100)) < 50
    d.loop_box.setChecked(True)
    assert "end" not in d.wave.markers and "loop_start" in d.wave.markers
    d.f_ls.setValue(1.0)            # typing in the field moves the marker
    assert d.wave.markers["loop_start"] == 44100
    d.rate.setCurrentIndex(2)       # 16 kHz
    d._encode(preview=False)
    wait_until(app, lambda: d.result_slot is not None)
    sl = d.result_slot
    assert sl.slot == 33 and sl.loop_block is not None
    assert abs(sl.root - (45 + 12)) < 0.3   # A2 recorded, stored at half rate -> plays an octave up at native
    # preview renders the encoded sample at its own pitch
    d2 = ImportWavDialog(s, str(tmp_path / "bass.wav"), 34, p := _NullPlayer())
    d2._encode(preview=True)
    wait_until(app, lambda: p.last is not None)
    f, conf = yin(p.last[8000:24000])
    assert abs(1200 * math.log2(f / 110.0)) < 15


def test_import_dialog_suggests_quality_that_fits(app, tmp_path):
    s = Session(echo_reserve_edl=15)
    s.put(Slot.make(0, "filler", bytes(9) * 3400, None, 60))   # leaves ~2.7 KB
    d = ImportWavDialog(s, bass_wav(tmp_path / "b.wav"), 1, _NullPlayer())
    d.f_start.setValue(0.3)
    d.f_end.setValue(0.5)
    assert not d.b_ok.isEnabled() and "It fits at" in d.info.text()
    d.rate.setCurrentIndex(d.rate.count() - 1)       # 8 kHz
    assert d.b_ok.isEnabled()


def test_spc_dialog_skips_occupied_slots(app, tmp_path):
    samples = [looped_tone_brr(f)[:2] for f in (220, 330, 440)]
    raw, _ = make_spc(samples)
    p = tmp_path / "g.spc"
    p.write_bytes(raw)
    s = Session()
    s.put(Slot.make(11, "existing", samples[0][0], samples[0][1], 60))
    d = SpcBrowserDialog(s, str(p), 10, _NullPlayer())
    assert d.table.rowCount() == 3
    d.table.item(1, 0).setCheckState(QtWidgets.QApplication.instance() and __import__("PySide6.QtCore").QtCore.Qt.Unchecked)
    asg = d.assignments()
    assert [a for a, _ in asg] == [10, 12]          # 11 is taken, so it's skipped
    d._accept()
    assert [x.slot for x in d.result_slots] == [10, 12]
    assert d.result_slots[1].brr == samples[2][0]


def test_main_window_editing_and_files(app, tmp_path, no_prompts, monkeypatch):
    path = tmp_path / "s.json"
    session_with(3).save(path)
    w = MainWindow(str(path))
    assert w.slots.count() == 3 and not w.dirty
    w.goto_slot(1)
    assert w.current_slot() == 1 and w.inspector.isEnabled()
    w.f_root.setValue(70.5)
    w.nudge(+50)                                     # +50 cents -> root 70.0
    assert abs(w.session.get(1).root - 70.0) < 1e-6 and w.dirty
    w.f_adsr_on.setChecked(True)
    w.f_adsr[0].setValue(42)
    assert w.session.get(1).adsr[0] == 42
    w.f_name.setText("lead")
    w._apply_name()
    monkeypatch.setattr(QInputDialog, "getInt", lambda *a, **k: (2, True))
    w.move_current()                                 # swap slot 1 <-> 2
    assert w.session.get(2).name == "lead" and w.session.get(1).name == "tone2"
    assert w.current_slot() == 2
    assert w.save()
    again = Session.load(path)
    assert again.get(2).name == "lead" and again.get(2).adsr[0] == 42
    w.remove_current()
    assert w.session.get(2) is None and w.slots.count() == 2
    w.echo.setValue(8)
    assert w.session.echo_reserve_edl == 8
    w.dirty = False
    w.close()


def test_upload_to_virtual_cart_from_gui(app, no_prompts):
    w = MainWindow()
    w.session = session_with(4)
    w.refresh_all()
    w.port.setCurrentText(VIRTUAL_PORT)
    w.start_upload()
    assert not w.b_upload.isEnabled() and not w.progress.isHidden()
    wait_until(app, lambda: w.worker is None)
    assert "every sample matches" in w.up_status.text(), w.up_status.text()
    assert w.b_upload.isEnabled() and w.progress.isHidden()
    w.dirty = False
    w.close()


def test_upload_cancel(app, no_prompts):
    w = MainWindow()
    w.session = session_with(4)
    w.refresh_all()
    w.port.setCurrentText(VIRTUAL_PORT)
    w.start_upload()
    w.worker.cancel()
    wait_until(app, lambda: w.worker is None)
    assert any("cancelled" in str(m) for m in no_prompts)
    w.dirty = False
    w.close()


def test_audition_pitch_and_dispatch(app, tmp_path, no_prompts):
    path = tmp_path / "s.json"
    session_with(2).save(path)
    w = MainWindow()
    w.open_any(str(path))                    # .json via drag & drop path
    assert w.path == str(path)
    w.goto_slot(0)                           # tone0: 220 Hz looped tone, root 57 (A3)
    w.f_note.setValue(69)                    # play A4
    w.player = p = _NullPlayer()
    w.play_current()
    f, conf = yin(p.last[4000:20000])
    true_f = 220 * 2 ** ((69 - 57) / 12)     # the loop's actual tuning is close to 220
    assert abs(1200 * math.log2(f / true_f)) < 40
    w.open_any(str(tmp_path / "notes.txt"))
    assert any("can't open" in str(m) for m in no_prompts)
    w.dirty = False
    w.close()


def test_empty_window_renders(app):
    w = MainWindow()
    w.resize(1200, 800)
    w.show()
    app.processEvents()
    img = w.grab()
    assert img.width() > 0 and w.title.text() == "No samples yet"
    w.close()


class _NullPlayer:
    """Captures what would be played."""
    available = False

    def __init__(self):
        self.last = None

    def play(self, x, rate):
        self.last = np.asarray(x)
        return False

    def stop(self):
        pass


def test_sound_lab_every_mode(app, tmp_path):
    from smpak.gui.lab_dialog import SoundLabDialog
    s = Session()
    d = SoundLabDialog(s, p := _NullPlayer())
    d.load_wav(bass_wav(tmp_path / "b.wav"))
    d.secs.setValue(3)

    def run(setup):
        setup()
        d.render()
        wait_until(app, lambda: d.worker is None, 120)
        assert p.last is not None and np.isfinite(p.last).all()
        return d.b_add.isEnabled()

    assert run(lambda: (d.tabs.setCurrentIndex(0), d.st_grain.setChecked(True), d.g_speed.setValue(0.0)))
    slots, group = d.result
    assert len(slots) > 4 and group.startswith("grains:")
    # frozen preview holds steady
    lv = [np.abs(p.last[i:i + 3000]).max() for i in range(16000, 90000, 15000)]
    assert max(lv) - min(lv) < 0.05
    assert run(lambda: (d.st_tex.setChecked(True), d.t_factor.setValue(100)))
    for mode in range(4):
        assert run(lambda m=mode: (d.tabs.setCurrentIndex(1), d.c_mode.setCurrentIndex(m), d.c_pass.setValue(6)))
    for corrode in (False, True):
        assert not run(lambda c=corrode: (d.tabs.setCurrentIndex(2), d.e_corrode.setChecked(c)))  # live effect
    # grains go into the session as one group of consecutive slots
    run(lambda: (d.tabs.setCurrentIndex(0), d.st_grain.setChecked(True)))
    d._add()
    sl = d.result_slots
    assert [x.slot for x in sl] == list(range(sl[0].slot, sl[0].slot + len(sl)))
    assert {x.group for x in sl} == {sl[0].group} and [x.group_index for x in sl] == list(range(len(sl)))
    for x in sl:
        s.put(x)
    s.plan()       # fits


def test_hardware_check_dialog_end_to_end(app, no_prompts):
    from smpak.gui.hwcheck_dialog import HardwareCheckDialog
    from smpak.transport import VirtualCart
    cart = VirtualCart()
    d = HardwareCheckDialog(VIRTUAL_PORT, 0, 0, transport=cart, pace=0)
    clicks = 0
    while d.hc.current != "done":
        d.play()
        wait_until(app, lambda: d.worker is None)
        buttons = [d.answers.itemAt(i).widget() for i in range(d.answers.count())]
        buttons[0].click()          # "Continue" / the first (happy) answer
        clicks += 1
    assert clicks == 6 and d.profile.dir_mode == "cc" and d.profile.echo == "ok"
    assert "Done" in d.title.text() and "Voice mask in MSB” OFF" in d.text.text()
    d.accept()


def test_sound_lab_wavetable_tab(app, tmp_path):
    from smpak.gui.lab_dialog import SoundLabDialog
    from tests.test_wavetable import morph_table, write_serum
    p = tmp_path / "wt.wav"
    write_serum(p, morph_table(16, 2048) * 0.8, 2048)
    s = Session()
    d = SoundLabDialog(s, _NullPlayer())
    d.load_wav(str(p))
    d.tabs.setCurrentIndex(3)
    d.w_count.setValue(24)
    d.secs.setValue(2)
    d.render()
    wait_until(app, lambda: d.worker is None, 60)
    assert d.b_add.isEnabled() and "24 frames" in d.info.text() and "16 source frames" in d.info.text()
    d._add()
    assert len(d.result_slots) == 24 and d.result_slots[0].group == "wt:wt"


def test_rom_browser_dialog(app, tmp_path):
    from tests.romgen import make_rom
    rom, truth = make_rom(3, size=1 << 20)
    p = tmp_path / "game.sfc"
    p.write_bytes(rom)
    s = Session()
    d = SpcBrowserDialog(s, str(p), 0, _NullPlayer())
    assert d.is_rom and d.table.rowCount() >= len(truth) * 0.7
    assert d.table.item(0, 1).text().startswith("$")            # offsets shown for ROM finds
    d.preview()
    d._check_all(False)
    for r in range(3):
        d.table.item(r, 0).setCheckState(__import__("PySide6.QtCore").QtCore.Qt.Checked)
    d._accept()
    assert len(d.result_slots) == 3 and d.result_slots[0].name.startswith("game@")
