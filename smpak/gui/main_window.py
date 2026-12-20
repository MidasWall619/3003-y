"""smpak main window."""
from __future__ import annotations

import os

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction, QColor, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QProgressBar, QPushButton,
                               QSpinBox, QSplitter, QToolBar, QVBoxLayout, QWidget)

from .. import __version__, audio, brr, playback, spc, upload
from ..session import DIR_BYTES, Session, SessionError
from . import gm, theme
from .dialogs import ImportWavDialog, SpcBrowserDialog
from .player import Player
from .widgets import MemoryBar, WaveformView
from .workers import VIRTUAL_PORT, UploadWorker

ADSR_LABELS = ["Attack", "Decay", "Sustain level", "Sustain time"]


class MainWindow(QMainWindow):
    def __init__(self, path: str | None = None):
        super().__init__()
        self.session = Session()
        self.path: str | None = None
        self.dirty = False
        self.player = Player(self)
        self.worker: UploadWorker | None = None
        self.settings = QSettings("smpak", "smpak")
        self.setAcceptDrops(True)
        self.resize(1280, 800)
        self._build()
        self.refresh_ports()
        self.apply_profile()
        if path:
            self.open_session(path)
        self.refresh_all()

    # ================================================================ layout
    def _build(self):
        tb = QToolBar("Main")
        tb.setMovable(False)
        self.addToolBar(tb)

        def act(text, slot, key=None):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if key:
                a.setShortcut(QKeySequence(key))
            tb.addAction(a)
            return a

        act("New", self.new_session, QKeySequence.New)
        act("Open…", lambda: self.open_session(), QKeySequence.Open)
        act("Save", self.save, QKeySequence.Save)
        act("Save As…", self.save_as, QKeySequence.SaveAs)
        tb.addSeparator()
        act("Import WAV…", lambda: self.import_wav())
        act("Rip SPC / ROM…", lambda: self.import_spc())
        tb.addSeparator()
        act("Sound Lab…", lambda: self.open_lab())
        act("Hardware check…", lambda: self.hardware_check())

        split = QSplitter(Qt.Horizontal)
        self.setCentralWidget(split)

        # ---- left: slots
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(8, 8, 4, 8)
        self.filter = QComboBox()
        self.filter.addItems(["Used slots", "All programs (0–127)", "Drum keys (128–255)", "Everything"])
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search slots…")
        self.slots = QListWidget()
        self.slots.setAlternatingRowColors(True)
        self.slots.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.slots.setTextElideMode(Qt.ElideRight)
        ll.addWidget(self.filter)
        ll.addWidget(self.search)
        ll.addWidget(self.slots, 1)
        left.setMinimumWidth(270)
        self.filter.currentIndexChanged.connect(self.refresh_slot_list)
        self.search.textChanged.connect(self.refresh_slot_list)
        self.slots.currentItemChanged.connect(lambda *_: self.select_slot(self.current_slot()))
        self.slots.itemDoubleClicked.connect(lambda *_: self.play_current())
        split.addWidget(left)

        # ---- center: waveform + inspector + memory
        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(4, 8, 4, 8)
        self.title = QLabel()
        self.title.setObjectName("title")
        self.subtitle = QLabel()
        self.subtitle.setObjectName("dim")
        cl.addWidget(self.title)
        cl.addWidget(self.subtitle)
        self.wave = WaveformView()
        cl.addWidget(self.wave, 1)

        insp = QGroupBox("Sample")
        il = QHBoxLayout(insp)
        f1 = QFormLayout()
        self.f_name = QLineEdit()
        f1.addRow("Name", self.f_name)
        prow = QHBoxLayout()
        self.f_root = QDoubleSpinBox()
        self.f_root.setRange(0, 127.99)
        self.f_root.setDecimals(2)
        self.f_root.setSingleStep(0.01)
        self.f_root_lbl = QLabel()
        self.f_root_lbl.setObjectName("dim")
        prow.addWidget(self.f_root)
        prow.addWidget(self.f_root_lbl, 1)
        f1.addRow("Root pitch", prow)
        tune = QHBoxLayout()
        for cents in (-100, -10, -1, 1, 10, 100):
            b = QPushButton(f"{cents:+d}¢")
            b.setToolTip("Nudge tuning (moves the root the other way)")
            b.clicked.connect(lambda _=False, c=cents: self.nudge(c))
            tune.addWidget(b)
        f1.addRow("Tune", tune)
        play = QHBoxLayout()
        self.f_note = QSpinBox()
        self.f_note.setRange(0, 127)
        self.f_note.setValue(60)
        self.f_note_lbl = QLabel("C4")
        self.b_play = QPushButton("▶  Play")
        self.b_stop = QPushButton("■")
        play.addWidget(self.f_note)
        play.addWidget(self.f_note_lbl)
        play.addWidget(self.b_play)
        play.addWidget(self.b_stop)
        play.addStretch(1)
        f1.addRow("Audition", play)
        il.addLayout(f1, 3)

        f2 = QFormLayout()
        self.f_adsr_on = QCheckBox("Custom volume envelope")
        f2.addRow(self.f_adsr_on)
        self.f_adsr = []
        for lab in ADSR_LABELS:
            s = QSpinBox()
            s.setRange(0, 127)
            self.f_adsr.append(s)
            f2.addRow(lab, s)
        il.addLayout(f2, 2)

        f3 = QVBoxLayout()
        self.b_lab = QPushButton("Open in Sound Lab…")
        self.b_replace = QPushButton("Replace with WAV…")
        self.b_move = QPushButton("Move to slot…")
        self.b_export = QPushButton("Export WAV…")
        self.b_remove = QPushButton("Remove")
        self.b_remove.setObjectName("danger")
        for b in (self.b_lab, self.b_replace, self.b_move, self.b_export, self.b_remove):
            f3.addWidget(b)
        f3.addStretch(1)
        il.addLayout(f3, 1)
        cl.addWidget(insp)
        self.inspector = insp

        memrow = QHBoxLayout()
        self.mem_lbl = QLabel()
        memrow.addWidget(QLabel("Sample RAM"))
        memrow.addStretch(1)
        memrow.addWidget(self.mem_lbl)
        cl.addLayout(memrow)
        self.membar = MemoryBar()
        self.membar.slotClicked.connect(self.goto_slot)
        cl.addWidget(self.membar)
        split.addWidget(center)

        # ---- right: cart
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(4, 8, 8, 8)
        right.setMinimumWidth(320)
        cart = QGroupBox("Cart")
        cf = QFormLayout(cart)
        prow = QHBoxLayout()
        self.port = QComboBox()
        self.port.setMinimumContentsLength(12)
        self.port.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        b_ref = QPushButton("↻")
        b_ref.setToolTip("Rescan MIDI ports")
        b_ref.clicked.connect(self.refresh_ports)
        prow.addWidget(self.port, 1)
        prow.addWidget(b_ref)
        cf.addRow("MIDI port", prow)
        self.dev = QSpinBox()
        self.dev.setRange(0, 127)
        cf.addRow("Device ID", self.dev)
        self.chan = QSpinBox()
        self.chan.setRange(1, 16)
        cf.addRow("Basic channel", self.chan)
        self.echo = QSpinBox()
        self.echo.setRange(0, 15)
        self.echo.setToolTip("RAM kept free for the echo buffer (EDL). Each step = 16 ms of delay = 2 KB.")
        cf.addRow("Echo reserve", self.echo)
        self.echo_lbl = QLabel()
        self.echo_lbl.setObjectName("dim")
        cf.addRow(self.echo_lbl)
        self.open_loop = QCheckBox("Don't wait for handshakes")
        cf.addRow(self.open_loop)
        self.save_after = QCheckBox("Save on cart afterwards")
        cf.addRow(self.save_after)
        self.set_regs = QCheckBox("Point DSP at new directory")
        self.set_regs.setChecked(True)
        self.set_regs.setToolTip("Sends DIR/ESA register CCs after the upload. Untick if your firmware manages them.")
        cf.addRow(self.set_regs)
        self.profile_lbl = QLabel()
        self.profile_lbl.setObjectName("dim")
        self.profile_lbl.setWordWrap(True)
        cf.addRow(self.profile_lbl)
        rl.addWidget(cart)

        self.b_upload = QPushButton("Upload to cart")
        self.b_upload.setObjectName("primary")
        self.b_upload.setMinimumHeight(44)
        rl.addWidget(self.b_upload)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        rl.addWidget(self.progress)
        self.b_cancel = QPushButton("Cancel upload")
        self.b_cancel.setVisible(False)
        rl.addWidget(self.b_cancel)
        self.up_status = QLabel()
        self.up_status.setWordWrap(True)
        self.up_status.setObjectName("dim")
        rl.addWidget(self.up_status)
        self.b_syx = QPushButton("Export .syx…")
        rl.addWidget(self.b_syx)
        rl.addStretch(1)
        about = QLabel(f"smpak {__version__}\nDrop WAV, SPC or session files anywhere.")
        about.setObjectName("dim")
        rl.addWidget(about)
        split.addWidget(right)
        split.setSizes([320, 760, 320])
        split.setStretchFactor(1, 1)

        # wiring
        self.f_name.editingFinished.connect(self._apply_name)
        self.f_root.valueChanged.connect(self._apply_root)
        self.f_adsr_on.toggled.connect(self._apply_adsr)
        for s in self.f_adsr:
            s.valueChanged.connect(self._apply_adsr)
        self.f_note.valueChanged.connect(lambda v: self.f_note_lbl.setText(playback.note_name(v)))
        self.b_play.clicked.connect(self.play_current)
        self.b_stop.clicked.connect(self.player.stop)
        self.b_lab.clicked.connect(lambda: self.open_lab(self.current_slot()))
        self.b_replace.clicked.connect(lambda: self.import_wav(replace=True))
        self.b_move.clicked.connect(self.move_current)
        self.b_export.clicked.connect(self.export_current)
        self.b_remove.clicked.connect(self.remove_current)
        self.echo.valueChanged.connect(self._apply_echo)
        self.b_upload.clicked.connect(self.start_upload)
        self.b_cancel.clicked.connect(lambda: self.worker and self.worker.cancel())
        self.b_syx.clicked.connect(self.export_syx)
        self.statusBar()

    # ================================================================ state
    def mark_dirty(self):
        self.dirty = True
        self._title()

    def _title(self):
        name = os.path.basename(self.path) if self.path else "Untitled session"
        self.setWindowTitle(f"{'• ' if self.dirty else ''}{name} — smpak")

    def current_slot(self) -> int | None:
        it = self.slots.currentItem()
        return it.data(Qt.UserRole) if it else None

    def refresh_all(self):
        self.refresh_slot_list()
        self.refresh_memory()
        self.echo.blockSignals(True)
        self.echo.setValue(self.session.echo_reserve_edl)
        self.echo.blockSignals(False)
        self._echo_label()
        self._title()

    def refresh_slot_list(self, keep: int | None = None):
        keep = self.current_slot() if keep is None else keep
        mode = self.filter.currentIndex()
        q = self.search.text().lower().strip()
        used = {s.slot: s for s in self.session.slots}
        if mode == 0 and not used:
            rng = []
        else:
            rng = {0: sorted(used), 1: range(128), 2: range(128, 256), 3: range(256)}[mode]
        self.slots.blockSignals(True)
        self.slots.clear()
        sel = None
        for i in rng:
            s = used.get(i)
            label = f"{i:3d}   {gm.slot_name(i)}"
            text = f"{label}\n        {s.name}" if s else label
            if q and q not in text.lower():
                continue
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, i)
            if s:
                it.setForeground(QColor(theme.TEXT))
            else:
                it.setForeground(QColor(theme.TEXT_DIM))
            self.slots.addItem(it)
            if i == keep:
                sel = it
        self.slots.blockSignals(False)
        if sel is None and self.slots.count():
            sel = self.slots.item(0)
        if sel:
            self.slots.setCurrentItem(sel)
        self.select_slot(self.current_slot())

    def goto_slot(self, slot: int):
        if self.filter.currentIndex() == 1 and slot >= 128 or self.filter.currentIndex() == 2 and slot < 128:
            self.filter.setCurrentIndex(0)
        self.search.clear()
        self.refresh_slot_list(keep=slot)

    def select_slot(self, slot: int | None):
        s = self.session.get(slot) if slot is not None else None
        self.membar.selected = slot if s else None
        self.membar.update()
        if slot is None:
            self.title.setText("No samples yet")
            self.subtitle.setText("Import a WAV or rip an SPC to get started")
            self.wave.clear("Drop a WAV or SPC here, or use Import")
            self.inspector.setEnabled(False)
            return
        self.title.setText(f"Slot {slot}  ·  {gm.slot_name(slot)}")
        self.title.setToolTip(gm.slot_kind(slot))
        if not s:
            self.subtitle.setText(f"{gm.slot_kind(slot)}  ·  empty, plays silence. Drop a WAV here to fill it.")
            self.wave.clear("Empty slot — drop a WAV here")
            self.inspector.setEnabled(False)
            return
        self.inspector.setEnabled(True)
        pcm = brr.decode(s.brr) / 32768.0
        nb = s.size // 9
        markers = {}
        if s.loop_block is not None:
            markers = {"loop_start": s.loop_block * 16, "loop_end": nb * 16}
        self.wave.set_audio(pcm, 32000, markers)
        loop = f"loops from {s.loop_block * 16 / 32:.1f} ms" if s.loop_block is not None else "one-shot"
        self.subtitle.setText(f"{gm.slot_kind(slot)}  ·  {nb * 16 / 32:.0f} ms  ·  {s.size:,} bytes  ·  {loop}"
                              + (f"  ·  group {s.group} #{s.group_index}" if s.group else "")
                              + (f"  ·  from {s.source}" if s.source and not s.group else ""))
        for w in (self.f_name, self.f_root, self.f_adsr_on, *self.f_adsr):
            w.blockSignals(True)
        self.f_name.setText(s.name)
        self.f_root.setValue(s.root)
        self.f_root_lbl.setText(playback.note_name(s.root))
        self.f_adsr_on.setChecked(bool(s.adsr))
        for w, v in zip(self.f_adsr, s.adsr or [0, 0, 127, 0]):
            w.setValue(v)
            w.setEnabled(bool(s.adsr))
        for w in (self.f_name, self.f_root, self.f_adsr_on, *self.f_adsr):
            w.blockSignals(False)
        self.f_note.setValue(int(round(min(max(s.root, 0), 127))))

    def refresh_memory(self):
        s = self.session
        lo, hi = s.dir_addr, 0xFFC0
        reserved = [(lo, lo + DIR_BYTES + 9, "dir"), (s.echo_start, hi, "echo")]
        try:
            plan = s.plan()
            segs, seen = [], set()
            for sl in s.slots:
                a = plan.addresses[sl.slot]
                if a in seen:
                    continue
                seen.add(a)
                segs.append((a, a + sl.size, sl.slot, sl.name))
            over = 0
        except SessionError:
            segs, over = [], s.used_bytes() - s.capacity()
        self.membar.set_plan(segs, lo, hi, reserved, max(over, 0))
        used, cap = s.used_bytes(), s.capacity()
        col = theme.SNES_RED if used > cap else theme.TEXT
        self.mem_lbl.setText(f"<span style='color:{col}'>{used:,} / {cap:,} bytes</span>"
                             f"  ·  {len(s.slots)} samples  ·  {max(cap - used, 0):,} free")
        self.b_upload.setEnabled(bool(s.slots) and used <= cap and self.worker is None)
        self.b_syx.setEnabled(bool(s.slots) and used <= cap)

    def _echo_label(self):
        e = self.session.echo_reserve_edl
        self.echo_lbl.setText(f"up to {e * 16} ms delay · {self.session.echo_bytes:,} bytes")

    # ================================================================ editing
    def _cur(self):
        sl = self.current_slot()
        return self.session.get(sl) if sl is not None else None

    def _apply_name(self):
        s = self._cur()
        if s and self.f_name.text().strip() and self.f_name.text() != s.name:
            s.name = self.f_name.text().strip()
            self.mark_dirty()
            self.refresh_slot_list()

    def _apply_root(self, v):
        s = self._cur()
        if s and abs(s.root - v) > 1e-9:
            s.root = round(v, 4)
            self.f_root_lbl.setText(playback.note_name(v))
            self.mark_dirty()

    def nudge(self, cents):
        self.f_root.setValue(self.f_root.value() - cents / 100)

    def _apply_adsr(self):
        s = self._cur()
        if not s:
            return
        on = self.f_adsr_on.isChecked()
        for w in self.f_adsr:
            w.setEnabled(on)
        new = [w.value() for w in self.f_adsr] if on else None
        if new != s.adsr:
            s.adsr = new
            self.mark_dirty()

    def _apply_echo(self, v):
        self.session.echo_reserve_edl = v
        self._echo_label()
        self.refresh_memory()
        self.mark_dirty()

    def play_current(self):
        s = self._cur()
        if not s:
            return
        secs = 2.0 if s.loop_block is not None else min(s.size / 9 * 16 / 32000 * 2 ** ((s.root - self.f_note.value()) / 12) + 0.05, 8)
        x = playback.render(s.brr, s.loop_block, s.root, self.f_note.value(), secs)
        if not self.player.play(x, playback.NATIVE_RATE):
            self.statusBar().showMessage("No audio output available", 4000)

    def remove_current(self):
        s = self._cur()
        if s and QMessageBox.question(self, "Remove sample", f"Remove “{s.name}” from slot {s.slot}?") == QMessageBox.Yes:
            self.session.remove(s.slot)
            self.mark_dirty()
            self.refresh_slot_list()
            self.refresh_memory()

    def move_current(self):
        s = self._cur()
        if not s:
            return
        to, ok = QInputDialog.getInt(self, "Move sample", f"Move “{s.name}” to slot:", s.slot, 0, 255)
        if not ok or to == s.slot:
            return
        other = self.session.get(to)
        if other and QMessageBox.question(self, "Swap?", f"Slot {to} holds “{other.name}”. Swap them?") != QMessageBox.Yes:
            return
        self.session.remove(s.slot)
        if other:
            self.session.remove(to)
            other.slot = s.slot
            self.session.put(other)
        s.slot = to
        self.session.put(s)
        self.mark_dirty()
        self.goto_slot(to)
        self.refresh_memory()

    def export_current(self):
        s = self._cur()
        if not s:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export WAV", f"{s.name}.wav", "WAV (*.wav)")
        if path:
            audio.write_wav(path, brr.decode(s.brr, s.loop_block, loops=3 if s.loop_block is not None else 0))
            self.statusBar().showMessage(f"Wrote {path}", 4000)

    # ================================================================ import
    def _target_slot(self) -> int:
        cur = self.current_slot()
        if cur is not None and self.session.get(cur) is None:
            return cur
        try:
            return self.session.free_slot()
        except SessionError:
            return 0

    def import_wav(self, path: str | None = None, replace: bool = False):
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Import WAV", self.settings.value("dir", ""), "WAV (*.wav *.wave)")
            if not path:
                return
        self.settings.setValue("dir", os.path.dirname(path))
        cur = self._cur() if replace else None
        slot = cur.slot if cur else self._target_slot()
        try:
            dlg = ImportWavDialog(self.session, path, slot, self.player, self, replacing=cur)
        except audio.AudioError as e:
            QMessageBox.warning(self, "Can't read WAV", str(e))
            return
        if dlg.exec() and dlg.result_slot:
            self.session.put(dlg.result_slot)
            self.mark_dirty()
            self.goto_slot(dlg.result_slot.slot)
            self.refresh_memory()
            self.statusBar().showMessage("  ·  ".join(getattr(dlg, "result_notes", [])) or "Added", 6000)
        return dlg

    def import_spc(self, path: str | None = None):
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Rip samples", self.settings.value("dir", ""),
                                                  "SPC or SNES ROM (*.spc *.sfc *.smc *.fig *.swc *.zip)")
            if not path:
                return
        self.settings.setValue("dir", os.path.dirname(path))
        try:
            dlg = SpcBrowserDialog(self.session, path, self._target_slot(), self.player, self)
        except (spc.SPCError, ValueError, OSError) as e:
            QMessageBox.warning(self, "Can't read that file", str(e))
            return
        if dlg.exec() and dlg.result_slots:
            for s in dlg.result_slots:
                self.session.put(s)
            self.mark_dirty()
            self.filter.setCurrentIndex(0)
            self.goto_slot(dlg.result_slots[0].slot)
            self.refresh_memory()
            self.statusBar().showMessage(f"Added {len(dlg.result_slots)} samples (original BRR)", 6000)
        return dlg

    def open_lab(self, slot: int | None = None, wav: str | None = None):
        from .lab_dialog import SoundLabDialog
        dlg = SoundLabDialog(self.session, self.player, self, source_slot=slot)
        if wav:
            dlg.load_wav(wav)
        if dlg.exec() and dlg.result_slots:
            for s in dlg.result_slots:
                self.session.put(s)
            self.mark_dirty()
            self.filter.setCurrentIndex(0)
            self.goto_slot(dlg.result_slots[0].slot)
            self.refresh_memory()
            g = dlg.result_slots[0].group
            self.statusBar().showMessage(f"Added {len(dlg.result_slots)} slots" + (f" as group “{g}”" if g else ""), 6000)
        return dlg

    # ---- cart profile (from the hardware check)
    def cart_profile(self):
        from ..hwcheck import Profile
        raw = self.settings.value("cart_profile", "")
        try:
            return Profile.from_json(raw) if raw else None
        except (ValueError, TypeError):
            return None

    def apply_profile(self):
        p = self.cart_profile()
        if not p:
            self.profile_lbl.setText("Not checked yet — run Hardware check… once with the cart connected.")
            return
        if p.dir_mode == "page1":
            self.set_regs.setChecked(False)
            if not self.session.slots and self.session.dir_page != 1:
                self.session.dir_page = 1
                self.refresh_memory()
        self.profile_lbl.setText("Checked ✓  " + ("official layout" if p.dir_mode == "page1" else "smpak layout")
                                 + (" · mask MSB" if p.mask_in_msb else "") + (" · force echo" if p.echo == "needs_flg" else ""))
        self.profile_lbl.setToolTip(p.summary())

    def hardware_check(self):
        from .hwcheck_dialog import HardwareCheckDialog
        if self.worker is not None:
            return
        try:
            dlg = HardwareCheckDialog(self.port.currentText(), self.dev.value(), self.chan.value() - 1, self)
        except Exception as e:  # noqa: BLE001 — port problems
            QMessageBox.warning(self, "Can't open the cart's port", str(e))
            return
        if dlg.exec() and dlg.profile:
            self.settings.setValue("cart_profile", dlg.profile.to_json())
            self.apply_profile()
        return dlg

    # drag & drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            self.open_any(url.toLocalFile())

    def open_any(self, path: str):
        ext = os.path.splitext(path)[1].lower()
        if ext in (".wav", ".wave"):
            return self.import_wav(path)
        if ext in (".spc", ".sfc", ".smc", ".fig", ".swc", ".zip"):
            return self.import_spc(path)
        if ext == ".json":
            return self.open_session(path)
        QMessageBox.information(self, "Unsupported file", f"smpak can't open {os.path.basename(path)} yet.")

    # ================================================================ files
    def _confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        r = QMessageBox.question(self, "Unsaved changes", "Save changes to this session first?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def new_session(self):
        if self._confirm_discard():
            self.session, self.path, self.dirty = Session(), None, False
            p = self.cart_profile()
            if p and p.dir_mode == "page1":
                self.session.dir_page = 1
            self.refresh_all()

    def open_session(self, path: str | None = None):
        if not self._confirm_discard():
            return
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Open session", self.settings.value("dir", ""), "Session (*.json)")
            if not path:
                return
        try:
            self.session = Session.load(path)
        except (OSError, ValueError, TypeError, SessionError) as e:
            QMessageBox.warning(self, "Can't open session", str(e))
            return
        self.path, self.dirty = path, False
        self.settings.setValue("dir", os.path.dirname(path))
        self.filter.setCurrentIndex(0)
        self.refresh_all()

    def save(self) -> bool:
        if not self.path:
            return self.save_as()
        self.session.save(self.path)
        self.dirty = False
        self._title()
        self.statusBar().showMessage(f"Saved {self.path}", 3000)
        return True

    def save_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(self, "Save session", self.path or "session.json", "Session (*.json)")
        if not path:
            return False
        self.path = path
        return self.save()

    def closeEvent(self, e):
        if self.worker is not None:
            QMessageBox.information(self, "Upload running", "Wait for the upload to finish or cancel it first.")
            e.ignore()
            return
        if self._confirm_discard():
            self.player.stop()
            e.accept()
        else:
            e.ignore()

    # ================================================================ upload
    def refresh_ports(self):
        from ..transport import find_port, list_ports
        prev = self.port.currentText() or self.settings.value("port", "")
        self.port.clear()
        try:
            _, outs = list_ports()
        except Exception:  # noqa: BLE001 — no MIDI backend installed
            outs = []
            self.port.setToolTip("MIDI unavailable — install python-rtmidi")
        self.port.addItems(outs + [VIRTUAL_PORT])
        guess = prev if prev in outs + [VIRTUAL_PORT] else find_port(outs, None)
        if guess:
            self.port.setCurrentText(guess)

    def start_upload(self):
        if self.worker is not None:
            return
        try:
            self.session.plan()
        except SessionError as e:
            QMessageBox.warning(self, "Doesn't fit", str(e))
            return
        port = self.port.currentText()
        self.settings.setValue("port", port)
        self.worker = UploadWorker(self.session, port, device=self.dev.value(), channel=self.chan.value() - 1,
                                   open_loop=self.open_loop.isChecked(), save=self.save_after.isChecked(),
                                   set_registers=self.set_regs.isChecked(), parent=self)
        self.worker.progress.connect(self._up_progress)
        self.worker.finished_ok.connect(self._up_done)
        self.worker.failed.connect(self._up_failed)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.b_cancel.setVisible(True)
        self.b_upload.setEnabled(False)
        self.up_status.setText(f"Uploading to {port}…")
        self.worker.start()

    def _up_progress(self, done, total, resends):
        self.progress.setMaximum(total)
        self.progress.setValue(done)
        self.progress.setFormat(f"{done * 100 // max(total, 1)}%  ·  {done:,}/{total:,} bytes"
                                + (f"  ·  {resends} resent" if resends else ""))

    def _up_finish(self):
        self.worker.wait()
        self.progress.setVisible(False)
        self.b_cancel.setVisible(False)
        self.worker = None
        self.refresh_memory()

    def _up_done(self, st):
        cart = self.worker.cart
        self._up_finish()
        msg = (f"✓ Uploaded {st.bytes:,} bytes in {st.seconds:.1f} s ({st.mode})"
               + (f"\n{st.naks} NAK · {st.timeouts} timeouts · {st.resends} resent" if st.resends or st.timeouts else ""))
        for w in st.warnings:
            msg += f"\n⚠ {w}"
        if cart is not None:
            bad = [s.slot for s in self.session.slots if cart.sample(s.slot)[0] != s.brr]
            msg += "\nVirtual cart check: " + ("every sample matches" if not bad else f"MISMATCH in slots {bad}")
        self.up_status.setText(msg)
        self.statusBar().showMessage("Upload complete", 5000)

    def _up_failed(self, err):
        self._up_finish()
        self.up_status.setText(f"<span style='color:{theme.SNES_RED}'>Upload failed</span>")
        QMessageBox.warning(self, "Upload failed", err)

    def export_syx(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export SysEx", "session.syx", "SysEx (*.syx)")
        if not path:
            return
        msgs = upload.all_messages(self.session, self.dev.value(), self.chan.value() - 1, set_registers=False)
        with open(path, "wb") as f:
            for m in msgs:
                f.write(m)
        from .. import sysex
        ccs = [sysex.dsp_register_cc("DIR", self.session.dir_page, self.chan.value() - 1),
               sysex.dsp_register_cc("ESA", self.session.echo_start >> 8, self.chan.value() - 1)]
        QMessageBox.information(self, "Exported", f"Wrote {len(msgs)} SysEx messages.\n\n"
                                f"A .syx file can't hold Control Changes — after sending it, also send on channel "
                                f"{self.chan.value()}: " + ", ".join(f"CC{c[1]} = {c[2]}" for c in ccs))
