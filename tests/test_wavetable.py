import math
import struct

import numpy as np

from smpak import audio, brr
from smpak.lab import chip, wavetable
from smpak.pitch import yin
from smpak.session import Session, Slot


def morph_table(frames=16, size=2048):
    ph = np.arange(size) / size
    out = []
    for i in range(frames):
        t = i / (frames - 1)
        saw = sum(np.sin(2 * np.pi * k * ph) / k for k in range(1, 24))
        out.append((1 - t) * np.sin(2 * np.pi * ph) + t * saw * 0.6)
    return np.concatenate(out)


def write_serum(path, x, frame):
    audio.write_wav(path, x, 44100)
    raw = open(path, "rb").read()
    body = f"<!>{frame} 10000000 wavetable (www.xferrecords.com)".encode()
    chunk = b"clm " + struct.pack("<I", len(body)) + body + (b"\0" if len(body) & 1 else b"")
    raw = raw[:4] + struct.pack("<I", len(raw) - 8 + len(chunk)) + raw[8:12] + chunk + raw[12:]
    open(path, "wb").write(raw)


def brightness(cycle):
    sp = np.abs(np.fft.rfft(cycle))
    return float((sp * np.arange(len(sp))).sum() / max(sp.sum(), 1e-9))


def test_serum_tag_and_frames(tmp_path):
    p = tmp_path / "wt.wav"
    write_serum(p, morph_table(16, 2048) * 0.8, 2048)
    assert audio.read_wav(p).frame_size == 2048
    frames, notes = wavetable.load_frames(str(p))
    assert frames.shape == (16, 2048) and "wavetable tag" in notes[0]


def test_untagged_and_folder(tmp_path):
    p = tmp_path / "plain.wav"
    audio.write_wav(p, morph_table(8, 1024) * 0.5, 44100)
    assert wavetable.load_frames(str(p))[0].shape == (4, 2048)            # untagged: Serum's 2048 by default
    assert wavetable.load_frames(str(p), frame_size=1024)[0].shape == (8, 1024)
    d = tmp_path / "cycles"
    d.mkdir()
    for i, n in enumerate((600, 300, 1200)):                     # different lengths get unified
        audio.write_wav(d / f"{i}.wav", np.sin(2 * np.pi * (i + 1) * np.arange(n) / n) * 0.5, 44100)
    fr, notes = wavetable.load_frames(str(d))
    assert fr.shape == (3, 1200)


def test_build_morphs_and_loops_in_tune():
    frames = wavetable.split_frames(morph_table(16, 2048), 2048)
    wt = wavetable.build(frames, count=24, cycle=128)
    assert len(wt.frames) == 24 and all(len(f) == 128 // 16 * 9 for f in wt.frames)
    assert abs(wt.root - (12 * math.log2(250 / 440) + 69)) < 1e-9
    b = [brightness(brr.decode(f).astype(float)) for f in wt.frames]
    assert b[-1] > 2 * b[0] and np.corrcoef(np.arange(len(b)), b)[0, 1] > 0.9   # brighter across the table
    first = brr.decode(wt.frames[0]).astype(float)
    sp = np.abs(np.fft.rfft(first)) ** 2
    assert sp[1] / sp.sum() > 0.995                               # the sine frame stays a clean sine
    # each frame loops seamlessly at exactly 250 Hz on the chip; a morph sweep keeps the pitch
    s = Session()
    for i, f in enumerate(wt.frames):
        s.put(Slot.make(i, f"wt{i}", f, 0, wt.root, group="wt:x", group_index=i))
    ram, dp = chip.ram_from_session(s)
    c = chip.Chip(ram, dp)
    c.key_on(0, 0, 0x1000)
    ev = [(k * 0.05, (lambda g: lambda ch: ch.set_srcn(0, g))(k)) for k in range(24)]
    y = c.render(1.5, ev)[:, 0]
    for a in (2000, 16000, 40000):
        f, conf = yin(y[a:a + 4096])
        assert conf > 0.9 and abs(1200 * math.log2(f / 250)) < 5
    d = np.abs(np.diff(y))
    assert d.max() < 4 * np.percentile(d, 99.5)                  # no clicks when frames switch
    assert wt.highest_note > wt.root + 23.9


def test_memory_budget_and_interpolation():
    frames = wavetable.split_frames(morph_table(4, 512), 512)
    wt = wavetable.build(frames, count=64, cycle=256, max_bytes=50 * 144)
    assert len(wt.frames) == 50 and "memory budget" in wt.notes[0]
    mid = wavetable.pick_frames(frames, 7)[1]                     # between frame 0 and 1
    assert np.allclose(mid, frames[0] * 0.5 + frames[1] * 0.5)
