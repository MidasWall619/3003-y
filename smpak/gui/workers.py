"""Background jobs so the window never freezes (uploads, BRR encoding)."""
from __future__ import annotations

import traceback

from PySide6.QtCore import QThread, Signal

from .. import upload as up
from ..session import Session

VIRTUAL_PORT = "Virtual cart (test, no hardware)"


class UploadWorker(QThread):
    progress = Signal(int, int, int)      # done, total, resends
    finished_ok = Signal(object)          # UploadStats
    failed = Signal(str)

    def __init__(self, session: Session, port: str, device: int = 0, channel: int = 0,
                 open_loop: bool = False, save: bool = False, set_registers: bool = True, parent=None):
        super().__init__(parent)
        self.session, self.port = session, port
        self.kw = dict(device=device, basic_channel=channel, open_loop=open_loop, save=save,
                       set_registers=set_registers)
        self._cancel = False
        self.cart = None       # the VirtualCart, when testing

    def cancel(self):
        self._cancel = True

    def run(self):
        from ..transport import MidoTransport, ThreadedLink, VirtualCart
        t = None
        try:
            if self.port == VIRTUAL_PORT:
                self.cart = VirtualCart(device=self.kw["device"], basic_channel=self.kw["basic_channel"],
                                        nak_rate=0.05, seed=7)
                t = ThreadedLink(self.cart, latency=0.001)
            else:
                t = MidoTransport(self.port)
                if not t.has_input:
                    self.kw["open_loop"] = True
            st = up.upload(self.session, t, progress=lambda d, n, s: self.progress.emit(d, n, s.resends),
                           cancel=lambda: self._cancel, **self.kw)
            if hasattr(t, "flush"):
                t.flush()
            self.finished_ok.emit(st)
        except up.UploadError as e:
            self.failed.emit(str(e))
        except Exception as e:  # noqa: BLE001 — surface anything (port errors etc.) in the UI
            self.failed.emit(f"{e}\n\n{traceback.format_exc(limit=3)}")
        finally:
            if t is not None:
                t.close()


class JobWorker(QThread):
    """Runs fn() off the UI thread; emits its result or the error text."""
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn())
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))
