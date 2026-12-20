"""Import dialogs: WAV (trim/loop/quality editor) and SPC (sample browser)."""
from __future__ import annotations

import os

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import audio, brr, playback, romrip, spc
from ..session import Session, Slot
from . import gm, theme
from .widgets import WaveformView
from .workers import JobWorker

RATES = [32000, 24000, 16000, 12000, 8000]


def _note_spin(value: float) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(0, 127.99)
    s.setDecimals(2)
    s.setSingleStep(0.01)
    s.setValue(value)
    return s


class SlotPicker(QWidget):
    """Slot number with its General MIDI meaning next to it."""

    def __init__(self, session: Session, value: int, parent=None):
        super().__init__(parent)
        self.session = session
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.spin = QSpinBox()
        self.spin.setRange(0, 255)
        self.label = QLabel()
        self.label.setObjectName("dim")
        lay.addWidget(self.spin)
        lay.addWidget(self.label, 1)
        self.spin.valueChanged.connect(self._update)
        self.spin.setValue(value)
        self._update()

    def _update(self):
        v = self.spin.value()
        used = self.session.get(v)
        self.label.setText(gm.slot_label(v) + (f"   — replaces “{used.name}”" if used else ""))

    def value(self) -> int:
        return self.spin.value()


# ====================================================================== WAV

class ImportWavDialog(QDialog):
    def __init__(self, session: Session, path: str, slot: int, player, parent=None, replacing: Slot | None = None):
        super().__init__(parent)
        self.session, self.path, self.player = session, path, player
        self.replacing = replacing
        self.result_slot: Slot | None = None
        self.worker = None
        self.wav = audio.read_wav(path)
        n = len(self.wav.samples)
        self.setWindowTitle(f"Import {os.path.basename(path)}")
        self.resize(980, 640)

        root = QVBoxLayout(self)
        head = QLabel(f"{os.path.basename(path)}  ·  {self.wav.rate} Hz  ·  {n / self.wav.rate:.2f} s")
        head.setObjectName("title")
        root.addWidget(head)
        tip = QLabel("Drag S/E to trim, L/L to set the loop. Scroll to zoom, right-drag to pan.")
        tip.setObjectName("dim")
        root.addWidget(tip)

        self.wave = WaveformView(editable=True)
        self.wave.setMinimumHeight(230)
        markers = {"start": 0, "end": n}
        self.wave.set_audio(self.wav.samples, self.wav.rate, markers)
        root.addWidget(self.wave, 1)

        # --- marker fields
        grid = QGridLayout()
        self.f_start, self.f_end = self._time_spin(), self._time_spin()
        self.f_ls, self.f_le = self._time_spin(), self._time_spin()
        self.loop_box = QCheckBox("Loop")
        grid.addWidget(QLabel("Start"), 0, 0)
        grid.addWidget(self.f_start, 0, 1)
        grid.addWidget(QLabel("End"), 0, 2)
        grid.addWidget(self.f_end, 0, 3)
        b_auto = QPushButton("Auto-trim silence")
        grid.addWidget(b_auto, 0, 4)
        b_fit = QPushButton("Zoom: all")
        grid.addWidget(b_fit, 0, 5)
        grid.addWidget(self.loop_box, 1, 0)
        grid.addWidget(self.f_ls, 1, 1)
        grid.addWidget(QLabel("to"), 1, 2)
        grid.addWidget(self.f_le, 1, 3)
        self.b_zl = QPushButton("Zoom: loop")
        grid.addWidget(self.b_zl, 1, 5)
        self.loop_fit = QComboBox()
        self.loop_fit.addItems(["Exact loop (resample, stays in tune)", "Snap loop end to 16 samples"])
        grid.addWidget(self.loop_fit, 1, 4)
        root.addLayout(grid)

        # --- options
        opts = QHBoxLayout()
        form1 = QFormLayout()
        self.rate = QComboBox()
        for r in RATES:
            self.rate.addItem(f"{r // 1000} kHz" + ("  (native)" if r == 32000 else f"  (~{32000 / r:.1f}× smaller)"), r)
        form1.addRow("Quality", self.rate)
        self.norm = QCheckBox("Normalize to −0.5 dB")
        self.norm.setChecked(True)
        form1.addRow("", self.norm)
        fades = QHBoxLayout()
        self.fade_in, self.fade_out = QSpinBox(), QSpinBox()
        for s in (self.fade_in, self.fade_out):
            s.setRange(0, 5000)
            s.setSuffix(" ms")
        fades.addWidget(QLabel("in"))
        fades.addWidget(self.fade_in)
        fades.addWidget(QLabel("out"))
        fades.addWidget(self.fade_out)
        form1.addRow("Fades", fades)
        opts.addLayout(form1, 1)

        form2 = QFormLayout()
        self.name = QLineEdit(replacing.name if replacing else os.path.splitext(os.path.basename(path))[0])
        form2.addRow("Name", self.name)
        self.slot = SlotPicker(session, slot)
        form2.addRow("Slot", self.slot)
        prow = QHBoxLayout()
        self.auto_root = QCheckBox("Detect")
        self.auto_root.setChecked(self.wav.root_note is None or self.wav.root_note == 60.0)
        self.root = _note_spin(self.wav.root_note if self.wav.root_note is not None else 60.0)
        self.root_lbl = QLabel()
        self.root_lbl.setObjectName("dim")
        prow.addWidget(self.auto_root)
        prow.addWidget(self.root)
        prow.addWidget(self.root_lbl, 1)
        form2.addRow("Pitch of recording", prow)
        opts.addLayout(form2, 1)
        root.addLayout(opts)

        # --- footer
        self.info = QLabel()
        root.addWidget(self.info)
        foot = QHBoxLayout()
        self.b_prev = QPushButton("▶  Preview as SNES sample")
        self.b_ok = QPushButton("Add to session")
        self.b_ok.setObjectName("primary")
        b_cancel = QPushButton("Cancel")
        foot.addWidget(self.b_prev)
        foot.addStretch(1)
        foot.addWidget(b_cancel)
        foot.addWidget(self.b_ok)
        root.addLayout(foot)

        # wiring
        self._syncing = False
        self.wave.markersChanged.connect(self._markers_to_fields)
        for f in (self.f_start, self.f_end, self.f_ls, self.f_le):
            f.valueChanged.connect(self._fields_to_markers)
        self.loop_box.toggled.connect(self._toggle_loop)
        for w in (self.rate, self.loop_fit):
            w.currentIndexChanged.connect(self._refresh_info)
        self.root.valueChanged.connect(self._refresh_info)
        self.auto_root.toggled.connect(self._refresh_info)
        self.slot.spin.valueChanged.connect(self._refresh_info)
        b_auto.clicked.connect(self._auto_trim)
        b_fit.clicked.connect(self.wave.zoom_all)
        self.b_zl.clicked.connect(lambda: self.wave.zoom_to(self.wave.markers.get("loop_start", 0),
                                                             self.wave.markers.get("loop_end", n)))
        self.b_prev.clicked.connect(lambda: self._encode(preview=True))
        self.b_ok.clicked.connect(lambda: self._encode(preview=False))
        b_cancel.clicked.connect(self.reject)

        if self.wav.loop:
            self.wave.markers.update(loop_start=self.wav.loop[0], loop_end=self.wav.loop[1])
            self.loop_box.setChecked(True)
        else:
            self._toggle_loop(False)
        self._markers_to_fields(self.wave.markers)

    # ---------------------------------------------------------------- helpers
    def _time_spin(self):
        s = QDoubleSpinBox()
        s.setDecimals(4)
        s.setSuffix(" s")
        s.setRange(0, len(self.wav.samples) / self.wav.rate)
        s.setSingleStep(0.001)
        return s

    def _toggle_loop(self, on: bool):
        m = self.wave.markers
        n = len(self.wav.samples)
        if on:
            end = m.pop("end", n)
            if "loop_start" not in m:
                start = m.get("start", 0)
                m["loop_start"] = start + int((end - start) * 0.75)
                m["loop_end"] = end
        else:
            m.setdefault("end", m.pop("loop_end", n))
            m.pop("loop_start", None)
            m.pop("loop_end", None)
        for w in (self.f_ls, self.f_le, self.b_zl, self.loop_fit):
            w.setEnabled(on)
        self.f_end.setEnabled(not on)
        self.wave.update()
        self._markers_to_fields(m)

    def _markers_to_fields(self, m):
        self._syncing = True
        r = self.wav.rate
        n = len(self.wav.samples)
        self.f_start.setValue(m.get("start", 0) / r)
        self.f_end.setValue(m.get("end", m.get("loop_end", n)) / r)
        if "loop_start" in m:
            self.f_ls.setValue(m["loop_start"] / r)
            self.f_le.setValue(m["loop_end"] / r)
        self._syncing = False
        self._refresh_info()

    def _fields_to_markers(self):
        if self._syncing:
            return
        r = self.wav.rate
        self.wave.set_marker("start", int(round(self.f_start.value() * r)))
        if self.loop_box.isChecked():
            self.wave.set_marker("loop_start", int(round(self.f_ls.value() * r)))
            self.wave.set_marker("loop_end", int(round(self.f_le.value() * r)))
        else:
            self.wave.set_marker("end", int(round(self.f_end.value() * r)))
        self._refresh_info()

    def _auto_trim(self):
        x = np.abs(self.wav.samples)
        thr = 10 ** (-50 / 20) * max(x.max(), 1e-12)
        loud = np.nonzero(x > thr)[0]
        if len(loud):
            self.wave.set_marker("start", int(loud[0]))
            if not self.loop_box.isChecked():
                self.wave.set_marker("end", int(loud[-1]) + 1)
            self._markers_to_fields(self.wave.markers)

    def options(self) -> audio.PrepOptions:
        m = self.wave.markers
        loop = self.loop_box.isChecked()
        return audio.PrepOptions(
            trim_start=m.get("start", 0),
            trim_end=None if loop else m.get("end"),
            loop_start=m["loop_start"] if loop else None,
            loop_end=m["loop_end"] if loop else None,
            no_loop=not loop,
            loop_fit="resample" if self.loop_fit.currentIndex() == 0 else "snap",
            target_rate=self.rate.currentData(),
            normalize_db=-0.5 if self.norm.isChecked() else None,
            fade_in_ms=self.fade_in.value(), fade_out_ms=self.fade_out.value(),
            root=None if self.auto_root.isChecked() else self.root.value(),
        )

    def free_bytes(self) -> int:
        """Room for this sample: capacity minus everything else (excluding what it replaces)."""
        target = self.session.get(self.slot.value())
        others = {s.brr for s in self.session.slots if target is None or s.slot != target.slot}
        return self.session.capacity() - sum(len(d) for d in others)

    def estimate(self, rate: int | None = None) -> int:
        m = self.wave.markers
        end = m.get("loop_end", m.get("end", len(self.wav.samples)))
        n = max(end - m.get("start", 0), 16)
        rate = rate or self.rate.currentData()
        return brr.brr_size(int(n * rate / self.wav.rate) + 64)

    def _refresh_info(self):
        self.root.setEnabled(not self.auto_root.isChecked())
        self.root_lbl.setText("" if self.auto_root.isChecked() else playback.note_name(self.root.value()))
        est, free = self.estimate(), self.free_bytes()
        ok = est <= free
        col = theme.SNES_GREEN if ok else theme.SNES_RED
        hint = ""
        if not ok:
            fits = [r for r in RATES if self.estimate(r) <= free]
            hint = (f" — too big. It fits at {fits[0] // 1000} kHz quality, or shorten it" if fits
                    else " — too big even at the lowest quality: shorten it or free some slots")
        self.info.setText(f"<span style='color:{col}'>≈ {est:,} bytes</span> of {free:,} free{hint}")
        self.b_ok.setEnabled(ok)

    # ---------------------------------------------------------------- encode
    def _encode(self, preview: bool):
        if self.worker is not None:
            return
        opt = self.options()
        wav = self.wav
        self.b_prev.setEnabled(False)
        self.b_ok.setEnabled(False)
        self.info.setText("Encoding to BRR…")
        self.worker = JobWorker(lambda: audio.prepare(wav, opt), self)
        self.worker.done.connect(lambda p: self._encoded(p, preview))
        self.worker.failed.connect(self._failed)
        self.worker.start()

    def _failed(self, msg):
        self.worker = None
        self.b_prev.setEnabled(True)
        self._refresh_info()
        QMessageBox.warning(self, "Can't encode", msg)

    def _encoded(self, p: audio.PreparedSample, preview: bool):
        self.worker = None
        self.b_prev.setEnabled(True)
        self._refresh_info()
        self.prepared = p
        notes = "  ·  ".join(p.notes)
        if preview:
            secs = 2.5 if p.loop_block is not None else len(p.brr) / 9 * 16 / 32000 + 0.1
            # play at the recording's own pitch: exactly what the cart plays for that note
            x = playback.render(p.brr, p.loop_block, p.root, p.root, min(secs, 8.0))
            ok = self.player.play(x, playback.NATIVE_RATE)
            self.info.setText(f"{len(p.brr):,} bytes  ·  {notes}" + ("" if ok else "  ·  (no audio output)"))
            return
        if len(p.brr) > self.free_bytes():
            self.info.setText(f"<span style='color:{theme.SNES_RED}'>Encoded size {len(p.brr):,} bytes "
                              f"doesn't fit ({self.free_bytes():,} free)</span>")
            return
        r = self.replacing
        self.result_slot = Slot.make(self.slot.value(), self.name.text().strip() or "sample", p.brr,
                                     p.loop_block, p.root, source=f"wav:{os.path.basename(self.path)}",
                                     adsr=r.adsr if r else None, pitch_env=r.pitch_env if r else None)
        self.result_notes = p.notes
        self.accept()

    def done(self, r):
        if self.worker is not None:
            self.worker.wait()
        self.player.stop()
        super().done(r)


# ====================================================================== SPC

class SpcBrowserDialog(QDialog):
    COLS = ["", "#", "Length", "Loop", "Pitch", "Size", "Playing", "Note"]

    def __init__(self, session: Session, path: str, first_slot: int, player, parent=None):
        super().__init__(parent)
        self.session, self.path, self.player = session, path, player
        self.result_slots: list[Slot] = []
        self.base = os.path.splitext(os.path.basename(path))[0]
        self.is_rom = not path.lower().endswith(".spc")
        self.setWindowTitle(f"Rip samples — {os.path.basename(path)}")
        self.resize(860, 600)
        lay = QVBoxLayout(self)
        if self.is_rom:
            self.rom, game = romrip.read_rom(path)
            title = QLabel(game or self.base)
            sub = (f"ROM · {len(self.rom) / 1048576:.1f} MB · samples found by scanning the ROM "
                   "(loop points and pitch are guesses — check them by ear)")
        else:
            self.spc = spc.load(path)
            t = self.spc.tags
            title = QLabel(t.get("song") or self.base)
            addr, guessed = self.spc.resolve_dir()
            sub = " · ".join(x for x in (t.get("game"), t.get("artist")) if x)
            sub += ("  ·  " if sub else "") + f"sample directory ${addr:04X}" + (" (found by scanning)" if guessed else "")
        title.setObjectName("title")
        lay.addWidget(title)
        s = QLabel(sub)
        s.setObjectName("dim")
        lay.addWidget(s)

        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        h.setSectionResizeMode(len(self.COLS) - 1, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.show_all = QCheckBox("Show doubtful entries")
        b_all, b_none = QPushButton("Check all"), QPushButton("Check none")
        self.b_play = QPushButton("▶  Preview")
        row.addWidget(self.show_all)
        row.addStretch(1)
        row.addWidget(b_all)
        row.addWidget(b_none)
        row.addWidget(self.b_play)
        lay.addLayout(row)

        foot = QHBoxLayout()
        foot.addWidget(QLabel("Put them in free slots from"))
        self.slot = SlotPicker(session, first_slot)
        foot.addWidget(self.slot, 1)
        self.info = QLabel()
        foot.addWidget(self.info)
        self.b_ok = QPushButton("Add")
        self.b_ok.setObjectName("primary")
        b_cancel = QPushButton("Cancel")
        foot.addWidget(b_cancel)
        foot.addWidget(self.b_ok)
        lay.addLayout(foot)

        self.show_all.toggled.connect(self.reload)
        b_all.clicked.connect(lambda: self._check_all(True))
        b_none.clicked.connect(lambda: self._check_all(False))
        self.b_play.clicked.connect(self.preview)
        self.table.cellDoubleClicked.connect(lambda *_: self.preview())
        self.table.itemChanged.connect(lambda *_: self._refresh_info())
        self.slot.spin.valueChanged.connect(self._refresh_info)
        self.b_ok.clicked.connect(self._accept)
        b_cancel.clicked.connect(self.reject)
        self.reload()

    def reload(self):
        if self.is_rom:
            self.samples = romrip.scan(self.rom, include_doubtful=self.show_all.isChecked())
        else:
            self.samples = spc.rip(self.spc, include_suspicious=self.show_all.isChecked())
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.samples))
        for r, smp in enumerate(self.samples):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            chk.setCheckState(Qt.Unchecked if smp.suspicious else Qt.Checked)
            vals = [f"${smp.offset:06X}" if self.is_rom else str(smp.source_index), f"{smp.num_samples / 32:.0f} ms",
                    (f"blk {smp.loop_block}?" if self.is_rom else f"blk {smp.loop_block}") if smp.looped else "one-shot",
                    playback.note_name(smp.root) if smp.root is not None else "—",
                    f"{len(smp.brr):,}", "●" if smp.used_by_voice else "", smp.suspicious or ""]
            self.table.setItem(r, 0, chk)
            for c, v in enumerate(vals, start=1):
                it = QTableWidgetItem(v)
                if smp.suspicious:
                    it.setForeground(Qt.gray)
                self.table.setItem(r, c, it)
        self.table.blockSignals(False)
        if self.samples:
            self.table.selectRow(0)
        self._refresh_info()

    def _check_all(self, on):
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.table.blockSignals(False)
        self._refresh_info()

    def checked(self):
        return [s for r, s in enumerate(self.samples) if self.table.item(r, 0).checkState() == Qt.Checked]

    def assignments(self) -> list[tuple[int, spc.RippedSample]]:
        """Checked samples mapped onto consecutive *free* slots from the chosen start."""
        used = {s.slot for s in self.session.slots}
        out, slot = [], self.slot.value()
        for smp in self.checked():
            while slot in used and slot <= 255:
                slot += 1
            if slot > 255:
                break
            out.append((slot, smp))
            slot += 1
        return out

    def _refresh_info(self):
        chosen = self.checked()
        asg = self.assignments()
        size = sum(len(s.brr) for s in chosen)
        free = self.session.capacity() - self.session.used_bytes()
        ok = size <= free and len(asg) == len(chosen) and chosen
        col = theme.SNES_GREEN if ok else theme.SNES_RED
        where = f"slots {asg[0][0]}–{asg[-1][0]}" if asg else "—"
        extra = "" if len(asg) == len(chosen) else "  (not enough free slots)"
        self.info.setText(f"<span style='color:{col}'>{len(chosen)} samples · {size:,} of {free:,} bytes free</span>"
                          f" → {where}{extra}")
        self.b_ok.setEnabled(bool(ok))

    def preview(self):
        r = self.table.currentRow()
        if r < 0:
            return
        smp = self.samples[r]
        root = smp.root if smp.root is not None else 60.0
        secs = 2.5 if smp.looped else smp.num_samples / 32000 + 0.05
        self.player.play(playback.render(smp.brr, smp.loop_block, root, root, secs), playback.NATIVE_RATE)

    def _accept(self):
        kind = "rom" if self.is_rom else "spc"
        tag = (lambda smp: f"@{smp.offset:06X}") if self.is_rom else (lambda smp: f"#{smp.source_index}")
        self.result_slots = [
            Slot.make(slot, f"{self.base}{tag(smp)}", smp.brr, smp.loop_block,
                      smp.root if smp.root is not None else 60.0, source=f"{kind}:{self.base}:{tag(smp)[1:]}")
            for slot, smp in self.assignments()]
        self.accept()

    def done(self, r):
        self.player.stop()
        super().done(r)
