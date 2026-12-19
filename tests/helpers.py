import struct

import numpy as np

from smpak import audio, brr


def tone(freq, seconds, rate=32000, amp=0.7, harmonics=(1.0, 0.3, 0.15)):
    t = np.arange(int(seconds * rate)) / rate
    x = sum(a * np.sin(2 * np.pi * freq * (k + 1) * t) for k, a in enumerate(harmonics))
    return amp * x / max(1e-9, np.max(np.abs(x)))


def make_spc(samples, dir_page=0x3C, garbage_entries=True, song="Test Song", game="Test Game",
             voices=(0,)):
    """Build an SPC whose directory holds `samples` [(brr_bytes, loop_block|None)]."""
    ram = bytearray(0x10000)
    rng = np.random.default_rng(3)
    ram[0x0200:0x0A00] = rng.integers(0, 256, 0x800, dtype=np.uint8).tobytes()  # "driver code"
    base = dir_page << 8
    addr = base + 0x400
    truth = []
    for i, (data, lb) in enumerate(samples):
        ram[addr:addr + len(data)] = data
        loop = addr + (lb or 0) * 9
        ram[base + i * 4:base + i * 4 + 4] = struct.pack("<HH", addr, loop)
        truth.append((i, addr, data, lb))
        addr += len(data)
    if garbage_entries:
        n = len(samples)
        # entry pointing into page 0, entry pointing at random driver bytes, entry past RAM
        ram[base + n * 4:base + n * 4 + 12] = struct.pack("<HHHHHH", 0x0010, 0x0010, 0x0300, 0x0300, 0xFFFC, 0xFFFC)
    hdr = bytearray(0x100)
    hdr[0:33] = b"SNES-SPC700 Sound File Data v0.30"
    hdr[0x21:0x24] = bytes([26, 26, 26])
    hdr[0x24] = 30
    hdr[0x2E:0x2E + len(song)] = song.encode()
    hdr[0x4E:0x4E + len(game)] = game.encode()
    dsp = bytearray(0x80)
    dsp[0x5D] = dir_page
    dsp[0x6C] = 0x20         # echo writes disabled
    for v, src in enumerate(voices):  # voices beyond these stay idle (SRCN 0, ENVX 0)
        dsp[v * 0x10 + 4] = src
        dsp[v * 0x10 + 8] = 0x40     # ENVX: voice is sounding
    return bytes(hdr) + bytes(ram) + bytes(dsp) + bytes(0x80), truth


def looped_tone_brr(freq=440.0, seconds=0.25):
    """A looped tone whose loop is an exact whole number of periods and blocks."""
    period = 32000 / freq
    # choose a loop length (multiple of 16) closest to an integer number of periods
    k = max(1, round(1024 / period))
    loop_len = int(round(k * period / 16)) * 16
    f = k * 32000 / loop_len          # actual frequency that loops seamlessly
    head = 16 * 20
    n = head + loop_len
    x = tone(f, n / 32000 + 0.01)[:n]
    x[:16] = 0
    data, lb = brr.encode(x, loop_start=head)
    return data, lb, f


def write_wav_with_loop(path, x, rate, loop=None, root=None, bits=16):
    audio.write_wav(path, x, rate) if bits == 16 else None
    raw = open(path, "rb").read() if bits == 16 else None
    if bits == 24:
        v = np.clip(np.round(x * 8388607), -8388608, 8388607).astype(np.int32)
        b = np.stack([v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF], axis=1).astype(np.uint8).tobytes()
        fmt = struct.pack("<HHIIHH", 1, 1, rate, rate * 3, 3, 24)
        raw = b"RIFF" + struct.pack("<I", 36 + len(b)) + b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + \
              b"data" + struct.pack("<I", len(b)) + b
    if bits == 32:  # float
        b = x.astype("<f4").tobytes()
        fmt = struct.pack("<HHIIHH", 3, 2, rate, rate * 8, 8, 32)
        b = np.repeat(x.astype("<f4"), 2).tobytes()   # stereo, identical channels
        raw = b"RIFF" + struct.pack("<I", 36 + len(b)) + b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + \
              b"data" + struct.pack("<I", len(b)) + b
    if loop or root is not None:
        unity = int(root) if root is not None else 60
        frac = int(round(((root or 60) - unity) * 2 ** 32))
        body = struct.pack("<IIIIIIIII", 0, 0, 0, unity, frac, 0, 0, 1 if loop else 0, 0)
        if loop:
            body += struct.pack("<IIIIII", 0, 0, loop[0], loop[1] - 1, 0, 0)
        chunk = b"smpl" + struct.pack("<I", len(body)) + body
        raw = raw[:4] + struct.pack("<I", len(raw) - 8 + len(chunk)) + raw[8:] + chunk
    with open(path, "wb") as f:
        f.write(raw)
