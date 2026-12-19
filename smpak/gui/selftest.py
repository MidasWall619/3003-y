"""`smpak-gui --selftest`: prove a packaged build works end to end, headless.

Builds the main window offscreen, encodes a sample, rips a synthetic SPC,
uploads everything to the virtual cart through the real upload thread and
verifies the cart's memory. Prints SELFTEST OK and returns 0 on success.
"""
from __future__ import annotations

import os
import struct
import sys
import time
import traceback


def _spc_bytes(samples):
    ram = bytearray(0x10000)
    base, addr = 0x3C00, 0x4000
    for i, data in enumerate(samples):
        ram[addr:addr + len(data)] = data
        ram[base + i * 4:base + i * 4 + 4] = struct.pack("<HH", addr, addr)
        addr += len(data)
    hdr = bytearray(0x100)
    hdr[0:33] = b"SNES-SPC700 Sound File Data v0.30"
    hdr[0x21:0x24] = bytes([26, 26, 27])
    dsp = bytearray(0x80)
    dsp[0x5D] = 0x3C
    dsp[0x6C] = 0x20
    return bytes(hdr) + bytes(ram) + bytes(dsp) + bytes(0x80)


def run(strict: bool = False) -> int:
    import importlib
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    # A windowed build (no console) has sys.stdout = None; mirror output to a log file instead.
    logpath = os.environ.get("SMPAK_SELFTEST_LOG")
    sink = open(logpath, "w", encoding="utf-8") if logpath else None
    if sys.stdout is None:
        sys.stdout = sink or open(os.devnull, "w")
        sys.stderr = sys.stdout
        sink = None
    log = []

    def emit(msg):
        print(msg, flush=True)
        if sink:
            sink.write(msg + "\n")
            sink.flush()

    def step(msg):
        log.append(msg)
        emit(f"  ✓ {msg}")

    try:
        import numpy as np
        from PySide6.QtWidgets import QApplication

        from .. import __version__, audio, spc
        from ..session import Slot
        from .main_window import MainWindow
        from .theme import qss
        from .workers import VIRTUAL_PORT

        emit(f"smpak {__version__} selftest ({sys.platform})")
        app = QApplication.instance() or QApplication([])
        app.setStyleSheet(qss())
        step("Qt started")
        try:
            import mido
            importlib.import_module("rtmidi")
            mido.set_backend("mido.backends.rtmidi")
            mido.get_output_names()
            step("MIDI backend (rtmidi) loaded")
        except Exception as e:  # noqa: BLE001
            if strict:
                raise RuntimeError(f"MIDI backend missing: {e}")
            emit(f"  ! MIDI backend unavailable: {e}")
        try:
            importlib.import_module("PySide6.QtMultimedia")
            step("Qt Multimedia loaded")
        except Exception as e:  # noqa: BLE001
            if strict:
                raise RuntimeError(f"Qt Multimedia missing: {e}")

        from .. import brr
        if brr._brrenc is not None:
            step("fast C BRR encoder loaded")
        elif strict:
            raise RuntimeError("C BRR encoder missing from this build")
        importlib.import_module("smpak.lab.chip")   # Sound Lab engine is bundled
        importlib.import_module("smpak.gui.lab_dialog")
        w = MainWindow()
        w.resize(1200, 800)
        w.show()
        app.processEvents()
        step("main window built")

        t = np.arange(32000) / 32000.0
        x = 0.6 * np.sin(2 * np.pi * 220 * t) * np.exp(-t)
        prep = audio.prepare(audio.WavData(32000, x), audio.PrepOptions(loop_start="0.5s", loop_end="0.75s"))
        w.session.put(Slot.make(0, "selftest-tone", prep.brr, prep.loop_block, prep.root))
        step(f"encoded WAV to BRR ({len(prep.brr)} bytes, root {prep.root:.2f})")

        f = spc.load(_spc_bytes([prep.brr]))
        ripped = spc.rip(f)
        assert ripped and ripped[0].brr == prep.brr, "SPC rip mismatch"
        w.session.put(Slot.make(1, "ripped", ripped[0].brr, ripped[0].loop_block, 57.0))
        w.refresh_all()
        step("ripped sample from SPC")

        w.port.setCurrentText(VIRTUAL_PORT)
        w.start_upload()
        end = time.monotonic() + 60
        while w.worker is not None:
            app.processEvents()
            time.sleep(0.005)
            if time.monotonic() > end:
                raise RuntimeError("upload timed out")
        status = w.up_status.text()
        assert "every sample matches" in status, status
        step("uploaded to virtual cart and verified")
        img = w.grab()
        assert img.width() > 0
        step("rendered window")
        w.dirty = False
        w.close()
        emit("SELFTEST OK")
        return 0
    except Exception:  # noqa: BLE001
        emit(traceback.format_exc())
        emit("SELFTEST FAILED after: " + (log[-1] if log else "start"))
        return 1
