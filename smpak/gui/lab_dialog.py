"""Sound Lab: extreme stretch, crush and echo experiments, previewed through the chip model."""
from __future__ import annotations

import os

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QPushButton, QRadioButton, QSlider, QSpinBox,
                               QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from .. import audio, brr, playback
from ..lab import chip, crush, stretch, wavetable
from ..session import Session, SessionError, Slot
from . import theme
from .widgets import WaveformView
from .workers import JobWorker

FIR_PRESETS = {
    "Clean": [127, 0, 0, 0, 0, 0, 0, 0],
    "Wear (darker each repeat)": [48, 40, 24, 12, 4, 0, 0, 0],
    "Thin (brighter each repeat)": [96, -40, 0, 0, 0, 0, 0, 0],
    "Band (radio)": [0, 40, 0, -40, 64, 0, -40, 40],
    "Comb (metallic)": [64, 0, 0, 0, 0, 0, 0, 64],
    "Resonant (rings, can scream)": [72, -96, 112, -96, 72, 0, 0, 0],
    "Freeze (near-infinite hold)": stretch.echo_freeze_settings()["fir"],
}


def _slider(lo, hi, val):
    s = QSlider(Qt.Horizontal)
    s.setRange(lo, hi)
    s.setValue(val)
    return s


class SoundLabDialog(QDialog):
    def __init__(self, session: Session, player, parent=None, source_slot: int | None = None):
        super().__init__(parent)
        self.session, self.player = session, player
        self.setWindowTitle("Sound Lab")
        self.resize(1000, 720)
        self.src: np.ndarray | None = None
        self.src_rate = 32000
        self.src_name = ""
        self.src_root: float | None = None
        self.src_frame: int | None = None        # wavetable frame size tag of the loaded WAV
        self.cycle_frames = None                 # frames from a folder of single cycles
        self.result = None           # (list[Slot] factory, preview audio)
        self.result_slots: list[Slot] = []
        self.worker = None

        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        t = QLabel("Sound Lab")
        t.setObjectName("title")
        head.addWidget(t)
        head.addStretch(1)
        head.addWidget(QLabel("Source:"))
        self.src_combo = QComboBox()
        self.src_combo.setMinimumWidth(260)
        self.src_combo.addItem("— choose —", None)
        for s in session.slots:
            self.src_combo.addItem(f"slot {s.slot}: {s.name}", s.slot)
        b_wav = QPushButton("Load WAV…")
        head.addWidget(self.src_combo)
        head.addWidget(b_wav)
        lay.addLayout(head)
        self.src_wave = WaveformView()
        self.src_wave.setMinimumHeight(110)
        self.src_wave.setMaximumHeight(130)
        lay.addWidget(self.src_wave)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._stretch_tab(), "Stretch")
        self.tabs.addTab(self._crush_tab(), "Crush")
        self.tabs.addTab(self._echo_tab(), "Echo")
        self.tabs.addTab(self._wavetable_tab(), "Wavetable")
        lay.addWidget(self.tabs, 1)

        self.out_wave = WaveformView()
        self.out_wave.setMinimumHeight(110)
        self.out_wave.setMaximumHeight(130)
        self.out_wave.clear("Render to hear it through the SNES chip model")
        lay.addWidget(self.out_wave)

        foot = QHBoxLayout()
        foot.addWidget(QLabel("Play at"))
        self.note = QSpinBox()
        self.note.setRange(0, 127)
        self.note.setValue(60)
        self.note_lbl = QLabel("C4")
        foot.addWidget(self.note)
        foot.addWidget(self.note_lbl)
        foot.addWidget(QLabel("for"))
        self.secs = QDoubleSpinBox()
        self.secs.setRange(1, 60)
        self.secs.setValue(8)
        self.secs.setSuffix(" s")
        foot.addWidget(self.secs)
        self.b_render = QPushButton("▶  Render && play")
        self.b_stop = QPushButton("■")
        foot.addWidget(self.b_render)
        foot.addWidget(self.b_stop)
        self.info = QLabel()
        self.info.setWordWrap(True)
        foot.addWidget(self.info, 1)
        self.b_add = QPushButton("Add to session")
        self.b_add.setObjectName("primary")
        self.b_add.setEnabled(False)
        b_close = QPushButton("Close")
        foot.addWidget(b_close)
        foot.addWidget(self.b_add)
        lay.addLayout(foot)

        self.src_combo.currentIndexChanged.connect(self._pick_slot)
        b_wav.clicked.connect(self._load_wav)
        self.note.valueChanged.connect(lambda v: self.note_lbl.setText(playback.note_name(v)))
        self.b_render.clicked.connect(self.render)
        self.b_stop.clicked.connect(self.player.stop)
        self.b_add.clicked.connect(self._add)
        b_close.clicked.connect(self.reject)
        self.tabs.currentChanged.connect(lambda *_: self._invalidate())
        if source_slot is not None:
            i = self.src_combo.findData(source_slot)
            if i >= 0:
                self.src_combo.setCurrentIndex(i)

    # ------------------------------------------------------------- tabs
    def _stretch_tab(self):
        w = QWidget()
        lay = QHBoxLayout(w)
        left = QVBoxLayout()
        self.st_grain = QRadioButton("Grain scan — live on the cart, infinite (freeze = speed 0)")
        self.st_tex = QRadioButton("Texture — offline spectral stretch into a seamless loop")
        self.st_grain.setChecked(True)
        g = QButtonGroup(w)
        g.addButton(self.st_grain)
        g.addButton(self.st_tex)
        left.addWidget(self.st_grain)
        left.addWidget(self.st_tex)
        self.st_stack = QStackedWidget()
        # grain page
        gp = QWidget()
        gf = QFormLayout(gp)
        self.g_ms = QSpinBox()
        self.g_ms.setRange(10, 400)
        self.g_ms.setValue(60)
        self.g_ms.setSuffix(" ms")
        gf.addRow("Grain size", self.g_ms)
        self.g_pitch = QComboBox()
        self.g_pitch.addItems(["Auto", "Pitched (cycle-locked grains)", "Unpitched (crossfaded grains)"])
        gf.addRow("Material", self.g_pitch)
        self.g_rate = QComboBox()
        for r in (32000, 24000, 16000, 12000, 8000):
            self.g_rate.addItem(f"{r // 1000} kHz", r)
        gf.addRow("Quality", self.g_rate)
        self.g_max = QSpinBox()
        self.g_max.setRange(4, 200)
        self.g_max.setValue(96)
        gf.addRow("Max grains (slots)", self.g_max)
        self.g_speed = QDoubleSpinBox()
        self.g_speed.setRange(0, 4)
        self.g_speed.setDecimals(4)
        self.g_speed.setValue(0.05)
        self.g_speed_lbl = QLabel()
        sp = QHBoxLayout()
        sp.addWidget(self.g_speed)
        sp.addWidget(self.g_speed_lbl, 1)
        gf.addRow("Preview speed", sp)
        self.g_pos = _slider(0, 1000, 0)
        gf.addRow("Start position", self.g_pos)
        self.st_stack.addWidget(gp)
        # texture page
        tp = QWidget()
        tf = QFormLayout(tp)
        self.t_factor = QDoubleSpinBox()
        self.t_factor.setRange(2, 10000)
        self.t_factor.setValue(50)
        self.t_factor.setSuffix(" ×")
        tf.addRow("Stretch", self.t_factor)
        self.t_len = QDoubleSpinBox()
        self.t_len.setRange(0.5, 12)
        self.t_len.setValue(3)
        self.t_len.setSuffix(" s loop")
        tf.addRow("Length", self.t_len)
        self.t_win = QDoubleSpinBox()
        self.t_win.setRange(0.02, 2)
        self.t_win.setValue(0.25)
        self.t_win.setSuffix(" s")
        tf.addRow("Smear window", self.t_win)
        self.t_rate = QComboBox()
        for r in (16000, 12000, 8000, 24000, 32000):
            self.t_rate.addItem(f"{r // 1000} kHz", r)
        tf.addRow("Quality", self.t_rate)
        self.st_stack.addWidget(tp)
        left.addWidget(self.st_stack)
        left.addStretch(1)
        lay.addLayout(left, 1)
        tip = QLabel("Grain scan slices the sound into self-looping grains, one slot each. On the cart a voice "
                     "repeats a grain until it is told to move on, so the plug-in can stretch it any amount "
                     "or freeze it forever, at any pitch.\n\nTexture smears the sound by up to 10 000× into a "
                     "single looping slot — deep ambient beds from anything.")
        tip.setObjectName("dim")
        tip.setWordWrap(True)
        lay.addWidget(tip, 1)
        self.st_grain.toggled.connect(lambda on: self.st_stack.setCurrentIndex(0 if on else 1))
        for x in (self.st_grain, self.g_ms, self.g_pitch, self.g_rate, self.g_max, self.t_factor, self.t_len,
                  self.t_win, self.t_rate):
            sig = getattr(x, "valueChanged", None) or getattr(x, "currentIndexChanged", None) or x.toggled
            sig.connect(lambda *_: self._invalidate())
        self.g_speed.valueChanged.connect(self._speed_label)
        self._speed_label()
        return w

    def _speed_label(self):
        v = self.g_speed.value()
        self.g_speed_lbl.setText("freeze" if v == 0 else f"{1 / v:,.0f}× slower" if v < 1 else f"{v:g}× faster")

    def _crush_tab(self):
        w = QWidget()
        f = QFormLayout(w)
        self.c_mode = QComboBox()
        self.c_mode.addItems(["Generations — copy of a copy", "Bit crush — forced BRR modes",
                              "Alias — rate crush with no filter", "Rot — progressive data decay"])
        f.addRow("Mode", self.c_mode)
        self.c_pass = QSpinBox()
        self.c_pass.setRange(1, 64)
        self.c_pass.setValue(16)
        f.addRow("Passes / steps", self.c_pass)
        self.c_loss = QDoubleSpinBox()
        self.c_loss.setRange(0.5, 1.0)
        self.c_loss.setSingleStep(0.01)
        self.c_loss.setValue(0.96)
        f.addRow("Rate kept per pass", self.c_loss)
        self.c_range = QSpinBox()
        self.c_range.setRange(0, 12)
        self.c_range.setValue(0)
        f.addRow("Coarseness (min BRR range)", self.c_range)
        fl = QHBoxLayout()
        self.c_filt = [QCheckBox(str(i)) for i in range(4)]
        for c in self.c_filt:
            c.setChecked(True)
            fl.addWidget(c)
        fl.addStretch(1)
        f.addRow("Allowed predictors", fl)
        self.c_ovf = QCheckBox("Let the 15-bit wrap-around glitch through")
        f.addRow("", self.c_ovf)
        self.c_alias = QSpinBox()
        self.c_alias.setRange(500, 32000)
        self.c_alias.setValue(6000)
        self.c_alias.setSuffix(" Hz")
        f.addRow("Alias rate", self.c_alias)
        self.c_rot = QDoubleSpinBox()
        self.c_rot.setRange(0.01, 1)
        self.c_rot.setValue(0.08)
        f.addRow("Rot per step", self.c_rot)
        note = QLabel("Generations and Rot add a whole series of slots (one per stage) as a group, so the "
                      "plug-in can sweep through the decay while a note is held.")
        note.setObjectName("dim")
        note.setWordWrap(True)
        f.addRow(note)
        for x in (self.c_mode, self.c_pass, self.c_loss, self.c_range, self.c_alias, self.c_rot, self.c_ovf,
                  *self.c_filt):
            sig = getattr(x, "valueChanged", None) or getattr(x, "currentIndexChanged", None) or x.toggled
            sig.connect(lambda *_: self._invalidate())
        return w

    def _echo_tab(self):
        w = QWidget()
        f = QFormLayout(w)
        self.e_edl = QSpinBox()
        self.e_edl.setRange(1, 15)
        self.e_edl.setValue(6)
        self.e_edl_lbl = QLabel()
        row = QHBoxLayout()
        row.addWidget(self.e_edl)
        row.addWidget(self.e_edl_lbl, 1)
        f.addRow("Delay", row)
        self.e_fb = QSpinBox()
        self.e_fb.setRange(-128, 127)
        self.e_fb.setValue(90)
        f.addRow("Feedback", self.e_fb)
        self.e_fir = QComboBox()
        self.e_fir.addItems(list(FIR_PRESETS))
        f.addRow("Filter in the loop", self.e_fir)
        self.e_wet = QSpinBox()
        self.e_wet.setRange(-128, 127)
        self.e_wet.setValue(80)
        f.addRow("Echo level", self.e_wet)
        self.e_freeze = QCheckBox("Freeze: stop feeding new sound in after the first second")
        f.addRow("", self.e_freeze)
        self.e_glitch = QCheckBox("Glitch: jump the delay length around while it plays")
        f.addRow("", self.e_glitch)
        self.e_corrode = QCheckBox("Corrode: point the echo buffer at the sample itself (destructive)")
        f.addRow("", self.e_corrode)
        warn = QLabel(f"<span style='color:{theme.SNES_YELLOW}'>Corrode rewrites the sample's data as it plays "
                      "and can burst to full-scale noise. Preview at low volume.</span>")
        warn.setWordWrap(True)
        f.addRow(warn)
        self.e_edl.valueChanged.connect(lambda v: self.e_edl_lbl.setText(f"{v * 16} ms · {v * 2} KB of RAM"))
        self.e_edl_lbl.setText(f"{self.e_edl.value() * 16} ms · {self.e_edl.value() * 2} KB of RAM")
        self.e_fir.currentTextChanged.connect(self._fir_changed)
        return w

    def _wavetable_tab(self):
        w = QWidget()
        lay = QHBoxLayout(w)
        f = QFormLayout()
        self.w_frame = QComboBox()
        for label, v in (("Auto (tag, else 2048)", 0), ("2048", 2048), ("1024", 1024), ("512", 512), ("256", 256),
                         ("Whole sound = one cycle", -1)):
            self.w_frame.addItem(label, v)
        f.addRow("Frame size in the file", self.w_frame)
        self.w_count = QSpinBox()
        self.w_count.setRange(2, 128)
        self.w_count.setValue(32)
        f.addRow("Frames on the cart", self.w_count)
        self.w_cycle = QComboBox()
        for c in (128, 256, 64):
            self.w_cycle.addItem(f"{c} samples ({32000 // c} Hz native, up to "
                                 f"{playback.note_name(12 * __import__('math').log2(32000 / c / 440) + 69 + 24, False)})", c)
        f.addRow("Cycle length", self.w_cycle)
        self.w_interp = QCheckBox("Crossfade between source frames")
        self.w_interp.setChecked(True)
        f.addRow("", self.w_interp)
        b_dir = QPushButton("Load a folder of single-cycle WAVs…")
        b_dir.clicked.connect(self._load_cycles)
        f.addRow("", b_dir)
        lay.addLayout(f, 1)
        tip = QLabel("Turns a wavetable (Serum-style WAV, or a folder of single cycles) into looping one-cycle "
                     "slots. In the plug-in, set Scan to Manual and the Position knob morphs through the table "
                     "while a note is held. The preview sweeps the whole table once.")
        tip.setObjectName("dim")
        tip.setWordWrap(True)
        lay.addWidget(tip, 1)
        for x in (self.w_frame, self.w_count, self.w_cycle, self.w_interp):
            sig = getattr(x, "valueChanged", None) or getattr(x, "currentIndexChanged", None) or x.toggled
            sig.connect(lambda *_: self._invalidate())
        return w

    def _load_cycles(self):
        from PySide6.QtWidgets import QFileDialog as FD
        d = FD.getExistingDirectory(self, "Folder of single-cycle WAVs")
        if not d:
            return
        try:
            frames, _ = wavetable.load_frames(d)
        except ValueError as e:
            self.info.setText(str(e))
            return
        self.cycle_frames = frames
        name = os.path.basename(d.rstrip("/\\"))
        self._set_source(frames.reshape(-1), 44100, name, None)
        self.src_combo.blockSignals(True)
        self.src_combo.addItem(f"Cycles: {name}", None)
        self.src_combo.setCurrentIndex(self.src_combo.count() - 1)
        self.src_combo.blockSignals(False)
        self.tabs.setCurrentIndex(3)

    def _fir_changed(self, name):
        if name.startswith("Freeze"):
            self.e_fb.setValue(127)
            self.e_freeze.setChecked(True)

    # ------------------------------------------------------------- source
    def _pick_slot(self):
        sl = self.src_combo.currentData()
        if sl is None:
            return
        self.src_frame, self.cycle_frames = None, None
        s = self.session.get(sl)
        loops = 2 if s.loop_block is not None else 0
        self._set_source(brr.decode(s.brr, s.loop_block, loops) / 32768.0, 32000, s.name, s.root)

    def _load_wav(self):
        path, _ = QFileDialog.getOpenFileName(self, "Source WAV", "", "WAV (*.wav *.wave)")
        if path:
            self.load_wav(path)

    def load_wav(self, path):
        w = audio.read_wav(path)
        self.src_frame, self.cycle_frames = w.frame_size, None
        name = os.path.splitext(os.path.basename(path))[0]
        self.src_combo.blockSignals(True)
        self.src_combo.addItem(f"WAV: {name}", None)
        self.src_combo.setCurrentIndex(self.src_combo.count() - 1)
        self.src_combo.blockSignals(False)
        self._set_source(w.samples, w.rate, name, w.root_note)

    def _set_source(self, x, rate, name, root):
        self.src, self.src_rate, self.src_name, self.src_root = np.asarray(x, float), rate, name, root
        self.src_wave.set_audio(self.src, rate)
        if root is not None:
            self.note.setValue(int(round(min(max(root, 0), 127))))
        self._invalidate()

    def _free(self) -> int:
        return max(self.session.capacity() - self.session.used_bytes(), 0)

    def _invalidate(self):
        self.result = None
        self.b_add.setEnabled(False)

    # ------------------------------------------------------------- render
    def job(self):
        """Build the slots + a preview render (runs on a worker thread)."""
        x, rate, name = self.src, self.src_rate, self.src_name
        tab = self.tabs.currentIndex()
        note, secs = self.note.value(), self.secs.value()
        free = self.session.capacity() - self.session.used_bytes()
        slots: list[tuple[str, bytes, int | None, float]] = []     # (name, brr, loop_block, root)
        group = None
        scan = None
        if tab == 0 and self.st_grain.isChecked():
            pitched = {0: None, 1: True, 2: False}[self.g_pitch.currentIndex()]
            gt = stretch.grain_table(x, rate, self.g_ms.value(), pitched, target_rate=self.g_rate.currentData(),
                                     max_grains=self.g_max.value(), max_bytes=free, root=self.src_root)
            slots = [(f"{name} grain {i}", g, 0, gt.root) for i, g in enumerate(gt.grains)]
            group = f"grains:{name}"
            scan = stretch.scan_positions(len(gt.grains), gt.grain_seconds, self.g_speed.value(), secs,
                                          self.g_pos.value() / 1000)
            notes = gt.notes + [f"{len(gt.grains)} grains × {gt.grain_seconds * 1000:.0f} ms"]
        elif tab == 0:
            p = stretch.texture(x, rate, self.t_factor.value(), self.t_len.value(), self.t_win.value(),
                                self.t_rate.currentData(), root=self.src_root)
            slots = [(f"{name} ×{self.t_factor.value():g}", p.brr, p.loop_block, p.root)]
            notes = p.notes
        elif tab == 1:
            slots, group, notes = self._crush_job(x, rate, name)
        elif tab == 3:
            if self.cycle_frames is not None:
                frames = self.cycle_frames
            else:
                fs = self.w_frame.currentData()
                size = len(x) if fs == -1 else wavetable.detect_frame_size(len(x), fs or self.src_frame)
                frames = wavetable.split_frames(x, size)
            wt = wavetable.build(frames, self.w_count.value(), self.w_cycle.currentData(),
                                 self.w_interp.isChecked(), max_bytes=free)
            slots = [(f"{name} wt {i}", d, 0, wt.root) for i, d in enumerate(wt.frames)]
            group = f"wt:{name}"
            gsec = wt.cycle / 32000
            n = len(wt.frames)
            scan = stretch.scan_positions(n, gsec, n * gsec / secs, secs, 0.0, loop=False)
            notes = wt.notes + [f"from {wt.source_frames} source frames"]
        else:
            room = Session(echo_reserve_edl=self.e_edl.value()).capacity()
            p = audio.prepare(audio.WavData(rate, x), audio.PrepOptions(root=self.src_root, no_loop=True,
                                                                          normalize_db=-1, max_bytes=room))
            slots = [(name, p.brr, p.loop_block, p.root)]
            notes = ["echo is a live effect — the plug-in will play these settings on the cart"]
        return slots, group, scan, notes, note, secs, tab

    def _crush_job(self, x, rate, name):
        mode = self.c_mode.currentIndex()
        root = self.src_root
        filters = tuple(i for i, c in enumerate(self.c_filt) if c.isChecked()) or (0,)
        if mode == 0:
            n = self.c_pass.value()
            keep = sorted({1, *[k for k in (2, 4, 8, 16, 32, 64) if k <= n], n})
            gens = crush.generations(x, rate, n, self.c_loss.value(), min_range=self.c_range.value(),
                                     overflow=self.c_ovf.isChecked(), keep=keep)
            budget = self._free() // len(gens)        # the whole series has to fit
            out = []
            for g, y in gens.items():
                p = audio.prepare(audio.WavData(rate, y), audio.PrepOptions(root=root, no_loop=True,
                                                                              normalize_db=None, max_bytes=budget))
                out.append((f"{name} gen {g}", p.brr, p.loop_block, p.root))
            return out, f"gens:{name}", [f"{len(out)} generations: {', '.join(map(str, gens))}"] + p.notes[-1:]
        if mode == 1:
            p = audio.prepare(audio.WavData(rate, x), audio.PrepOptions(root=root, no_loop=True,
                                                                          max_bytes=self._free()))
            pcm = brr.decode(p.brr) / 32768.0
            data, _ = crush.bitcrush(pcm, self.c_range.value(), filters, self.c_ovf.isChecked())
            return [(f"{name} crushed", data, None, p.root)], None, ["re-encoded with forced BRR modes"]
        if mode == 2:
            y = crush.alias(x, rate, self.c_alias.value())
            target = self.c_alias.value()
            p = audio.prepare(audio.WavData(target, y), audio.PrepOptions(
                root=root, no_loop=True, target_rate=min(target, 32000), max_bytes=self._free()))
            return [(f"{name} alias {target}", p.brr, None, p.root)], None, p.notes
        steps = self.c_pass.value()
        p = audio.prepare(audio.WavData(rate, x), audio.PrepOptions(root=root, no_loop=True,
                                                                      max_bytes=self._free() // steps))
        series = crush.rot_series(p.brr, steps, self.c_rot.value())
        out = [(f"{name} rot {i + 1}", d, None, p.root) for i, d in enumerate(series)]
        return out, f"rot:{name}", [f"{len(out)} rot stages"] + p.notes[-1:]

    def preview(self, slots, group, scan, note, secs, tab):
        """Render through the chip model: scan grains / step through a series / echo tricks."""
        tmp = Session(echo_reserve_edl=self.e_edl.value() if tab == 2 else 0)
        base = 1
        for i, (n, d, lb, r) in enumerate(slots):
            tmp.put(Slot.make(base + i, n, d, lb, r))
        ram, dp = chip.ram_from_session(tmp)
        c = chip.Chip(ram, dp)
        root = slots[0][3]
        pitch = int(round(min(2 ** ((note - root) / 12), 3.99) * 0x1000))
        events = []
        if scan is not None:
            c.key_on(0, base + scan[0][1], pitch)
            events = [(t, (lambda g: lambda ch: ch.set_srcn(0, base + g))(g)) for t, g in scan[1:]]
        elif len(slots) > 1:          # a series: re-trigger each stage in turn
            per = secs / len(slots)
            for i in range(len(slots)):
                events.append((i * per, (lambda k: lambda ch: ch.key_on(0, base + k, pitch))(i)))
        else:
            c.key_on(0, base, pitch)
        if tab == 2:
            plan = tmp.plan()
            c.echo_write, c.mvol = True, (110, 110)
            c.edl = c._edl_l = self.e_edl.value()
            c.efb = self.e_fb.value()
            c.fir = list(FIR_PRESETS[self.e_fir.currentText()])
            c.evol = (self.e_wet.value() & 0xFF, self.e_wet.value() & 0xFF)
            c.esa = c._esa_l = tmp.echo_start >> 8
            c.v[0].echo = True
            if self.e_corrode.isChecked():
                a = plan.addresses[base]
                first_page = (a + 0xFF) >> 8          # first whole page inside the sample
                room = a + len(slots[0][1]) - (first_page << 8)
                c.esa = c._esa_l = first_page
                # the echo buffer must stay inside the sample: never the directory or other data
                c.edl = c._edl_l = max(0, min(self.e_edl.value(), room // 2048))
            if self.e_freeze.isChecked():
                events.append((1.0, lambda ch: (setattr(ch.v[0], "echo", False), ch.key_off(0))))
            if self.e_glitch.isChecked():
                rng = np.random.default_rng(5)
                for k in range(int(secs * 6)):
                    events.append((0.3 + k / 6, (lambda e: lambda ch: setattr(ch, "edl", e))(int(rng.integers(1, 16)))))
        y = c.render(secs, events)
        return y.mean(axis=1)

    def render(self):
        if self.src is None:
            self.info.setText("Choose a source first.")
            return
        if self.worker is not None:
            return
        self.b_render.setEnabled(False)
        self.info.setText("Rendering through the chip model…")

        def run():
            slots, group, scan, notes, note, secs, tab = self.job()
            y = self.preview(slots, group, scan, note, secs, tab)
            return slots, group, notes, y

        self.worker = JobWorker(run, self)
        self.worker.done.connect(self._rendered)
        self.worker.failed.connect(self._failed)
        self.worker.start()

    def _failed(self, msg):
        self.worker = None
        self.b_render.setEnabled(True)
        if "don't fit" in msg:
            msg = "Not enough sample RAM for this — use fewer grains/stages, a lower quality, or a shorter source."
        self.info.setText(f"<span style='color:{theme.SNES_RED}'>{msg}</span>")

    def _rendered(self, res):
        self.worker = None
        self.b_render.setEnabled(True)
        slots, group, notes, y = res
        self.result = (slots, group)
        self.out_wave.set_audio(y, 32000)
        size = sum(len(d) for _, d, _, _ in slots)
        free = self._free()
        ok = size <= free and len(slots) <= 256 - len(self.session.slots) and self.tabs.currentIndex() != 2
        col = theme.TEXT_DIM if self.tabs.currentIndex() == 2 else theme.SNES_GREEN if ok else theme.SNES_RED
        self.info.setText(f"<span style='color:{col}'>{len(slots)} slot{'s' * (len(slots) != 1)} · "
                          f"{size:,} of {free:,} bytes free</span> · " + " · ".join(notes))
        self.b_add.setEnabled(ok)
        peak = float(np.max(np.abs(y))) if len(y) else 0
        self.player.play(y * (0.5 if peak > 0.98 else 1.0), playback.NATIVE_RATE)   # tame corrode bursts

    def _add(self):
        if not self.result:
            return
        slots, group = self.result
        try:
            first = self.session.free_run(len(slots))
        except SessionError as e:
            self.info.setText(str(e))
            return
        self.result_slots = [
            Slot.make(first + i, n, d, lb, r, source=f"lab:{self.src_name}", group=group,
                      group_index=i if group else None)
            for i, (n, d, lb, r) in enumerate(slots)]
        self.accept()

    def done(self, r):
        if self.worker is not None:
            self.worker.wait()
        self.player.stop()
        super().done(r)
