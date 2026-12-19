"""Sample audition through the computer's default audio output."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject

try:
    from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices
except ImportError:          # Qt built without multimedia
    QAudioSink = None


class Player(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.sink = None
        self.buffer = None
        self.last_pcm: np.ndarray | None = None     # what we last tried to play (for tests)
        self.device = None
        if QAudioSink is not None:
            dev = QMediaDevices.defaultAudioOutput()
            if not dev.isNull():
                self.device = dev

    @property
    def available(self) -> bool:
        return self.device is not None

    def play(self, x: np.ndarray, rate: int) -> bool:
        self.stop()
        x = np.clip(np.asarray(x, dtype=np.float64), -1, 1)
        self.last_pcm = x
        if not self.available or not len(x):
            return False
        pref = self.device.preferredFormat()
        out_rate = pref.sampleRate() or 48000
        ch = max(1, pref.channelCount())
        if out_rate != rate:        # linear resample to the device rate
            n = int(len(x) * out_rate / rate)
            x = np.interp(np.arange(n) * rate / out_rate, np.arange(len(x)), x)
        fmt = QAudioFormat()
        fmt.setSampleRate(out_rate)
        fmt.setChannelCount(ch)
        if self.device.isFormatSupported(_with(fmt, QAudioFormat.Int16)):
            fmt.setSampleFormat(QAudioFormat.Int16)
            data = (x * 32767).astype("<i2")
        else:
            fmt.setSampleFormat(QAudioFormat.Float)
            data = x.astype("<f4")
        data = np.repeat(data, ch) if ch > 1 else data
        self.buffer = QBuffer(self)
        self.buffer.setData(QByteArray(data.tobytes()))
        self.buffer.open(QIODevice.ReadOnly)
        self.sink = QAudioSink(self.device, fmt, self)
        self.sink.start(self.buffer)
        return True

    def stop(self):
        if self.sink is not None:
            self.sink.stop()
            self.sink.deleteLater()
            self.sink = None
        if self.buffer is not None:
            self.buffer.close()
            self.buffer = None

    @property
    def playing(self) -> bool:
        return self.sink is not None and self.sink.state() == QAudio.State.ActiveState


def _with(fmt, sample_format):
    f = QAudioFormat(fmt)
    f.setSampleFormat(sample_format)
    return f
