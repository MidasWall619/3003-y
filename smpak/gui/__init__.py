"""smpak desktop app (Qt)."""
from __future__ import annotations

import os
import sys

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if "--selftest" in argv:
        from .selftest import run
        return run(strict="--strict" in argv)

    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from .main_window import MainWindow
    from .theme import qss

    class App(QApplication):
        """Receives macOS 'open this file' events (Finder double-click, drag onto Dock icon)."""

        def __init__(self, args):
            super().__init__(args)
            self.window = None
            self.pending: list[str] = []

        def event(self, e):
            if e.type() == QEvent.FileOpen:
                path = e.file()
                if self.window is not None:
                    self.window.open_any(path)
                else:
                    self.pending.append(path)
                return True
            return super().event(e)

    app = App(argv)
    app.setApplicationName("smpak")
    app.setApplicationDisplayName("smpak")
    app.setStyle("Fusion")
    app.setStyleSheet(qss())
    app.setWindowIcon(QIcon(os.path.join(ASSETS, "smpak.png")))
    files = [a for a in argv[1:] if not a.startswith("-")]
    sessions = [f for f in files if f.lower().endswith(".json")]
    w = MainWindow(sessions[0] if sessions else None)
    app.window = w
    w.show()
    for f in [f for f in files if f not in sessions[:1]] + app.pending:
        w.open_any(f)
    return app.exec()
