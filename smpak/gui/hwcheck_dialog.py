"""Hardware check dialog: walks through smpak.hwcheck one step at a time."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout, QWidget)

from ..hwcheck import HardwareCheck, Profile
from . import theme
from .workers import VIRTUAL_PORT, JobWorker

ORDER = ["link", "upload", "note", "engine", "grains", "echo"]


class HardwareCheckDialog(QDialog):
    def __init__(self, port: str, device: int, channel: int, parent=None, transport=None, pace: float = 1.0):
        super().__init__(parent)
        self.setWindowTitle("Hardware check")
        self.resize(760, 460)
        self.profile: Profile | None = None
        self.worker = None
        self.transport = transport or self._open(port)
        self.hc = HardwareCheck(self.transport, device, channel, pace=pace)

        lay = QHBoxLayout(self)
        self.steps = QListWidget()
        self.steps.setFixedWidth(190)
        for k in ORDER:
            QListWidgetItem(HardwareCheck.STEPS[k].title, self.steps)
        lay.addWidget(self.steps)
        right = QVBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("title")
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.result = QLabel()
        self.result.setWordWrap(True)
        self.result.setObjectName("dim")
        right.addWidget(self.title)
        right.addWidget(self.text)
        right.addSpacing(8)
        self.b_play = QPushButton("▶  Play the test")
        self.b_play.setObjectName("primary")
        right.addWidget(self.b_play)
        right.addWidget(self.result)
        self.answers = QVBoxLayout()
        right.addLayout(self.answers)
        right.addStretch(1)
        foot = QHBoxLayout()
        tip = QLabel(f"Sending to: {port}")
        tip.setObjectName("dim")
        foot.addWidget(tip, 1)
        self.b_close = QPushButton("Cancel")
        foot.addWidget(self.b_close)
        right.addLayout(foot)
        w = QWidget()
        w.setLayout(right)
        lay.addWidget(w, 1)

        self.b_play.clicked.connect(self.play)
        self.b_close.clicked.connect(self.reject)
        self.show_step()

    @staticmethod
    def _open(port):
        from ..transport import MidoTransport, ThreadedLink, VirtualCart
        if port == VIRTUAL_PORT:
            return ThreadedLink(VirtualCart(), latency=0.001)
        return MidoTransport(port)

    def _clear_answers(self):
        while self.answers.count():
            w = self.answers.takeAt(0).widget()
            if w:
                w.deleteLater()

    def show_step(self):
        self._clear_answers()
        if self.hc.current == "done":
            self.finish()
            return
        st = self.hc.step()
        i = ORDER.index(st.key)
        for j in range(len(ORDER)):
            it = self.steps.item(j)
            it.setForeground(Qt.white if j == i else Qt.gray)
            it.setText(("▸ " if j == i else "   ") + HardwareCheck.STEPS[ORDER[j]].title)
        retry = " (second try, other setting)" if self.hc.attempt else ""
        self.title.setText(f"{i + 1}. {st.title}{retry}")
        self.text.setText(st.text + ("" if st.automatic else "\n\nTurn your speakers to a comfortable level first."))
        self.result.setText("")
        self.b_play.setEnabled(True)
        self.b_play.setText("▶  Run" if st.automatic else "▶  Play the test")

    def play(self):
        if self.worker:
            return
        self.b_play.setEnabled(False)
        self.result.setText("Running…")
        self.worker = JobWorker(self.hc.run, self)
        self.worker.done.connect(self._played)
        self.worker.failed.connect(self._failed)
        self.worker.start()

    def _failed(self, msg):
        self.worker = None
        self.b_play.setEnabled(True)
        self.result.setText(f"<span style='color:{theme.SNES_RED}'>{msg}</span>")

    def _played(self, auto_result):
        self.worker = None
        st = self.hc.step()
        self.b_play.setText("↻  Play again")
        self.b_play.setEnabled(True)
        if st.automatic:
            self.result.setText(auto_result or "")
            b = QPushButton("Continue")
            b.clicked.connect(lambda: self._answer(None))
            self.answers.addWidget(b)
            return
        self.result.setText("What did you hear?")
        self._clear_answers()
        for i, c in enumerate(st.choices):
            b = QPushButton(c)
            b.clicked.connect(lambda _=False, k=i: self._answer(k))
            self.answers.addWidget(b)

    def _answer(self, choice):
        self.hc.answer(choice)
        self.show_step()

    def finish(self):
        self.profile = self.hc.profile
        for j in range(len(ORDER)):
            self.steps.item(j).setText("✓ " + HardwareCheck.STEPS[ORDER[j]].title)
        self.title.setText("Done")
        self.text.setText(self.profile.summary() or "No results.")
        self.result.setText("These settings are saved and used by smpak from now on.")
        self.b_play.hide()
        self.b_close.setText("Close")
        self.b_close.clicked.disconnect()
        self.b_close.clicked.connect(self.accept)

    def done(self, r):
        if self.worker is not None:
            self.worker.wait()
        if self.hc.current != "done":
            self.hc.finish()          # release anything the test left reserved
        if hasattr(self.transport, "flush"):
            self.transport.flush()
        try:
            self.transport.close()
        except Exception:  # noqa: BLE001
            pass
        super().done(r)
