"""smpak desktop app (Qt)."""


def main(argv=None):
    import sys

    from PySide6.QtWidgets import QApplication

    from .main_window import MainWindow
    from .theme import qss

    argv = sys.argv if argv is None else argv
    app = QApplication(argv)
    app.setApplicationName("smpak")
    app.setStyle("Fusion")
    app.setStyleSheet(qss())
    w = MainWindow(argv[1] if len(argv) > 1 else None)
    w.show()
    return app.exec()
