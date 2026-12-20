"""Synthetic ROM-like data (code, tiles, text, padding, noise) with known BRR samples hidden inside."""
import numpy as np
from smpak import audio
def make_rom(seed=0, size=4 << 20):
    rng = np.random.default_rng(seed)
    parts, truth, pos = [], [], 0
    def add(b):
        nonlocal pos
        parts.append(b); pos += len(b)
    sr = 32000
    while pos < size - 200_000:
        k = rng.choice(["code", "tiles", "text", "zeros", "random", "sample", "sample"])
        if k == "code":      # 65816-ish: opcodes with small operands, many repeats
            ops = rng.choice([0xA9,0x8D,0xAD,0x20,0x60,0x4C,0xE8,0xC8,0xD0,0xF0,0x85,0xA5,0x18,0x69,0x22,0x6B], 6000)
            b = np.stack([ops, rng.integers(0,256,6000), rng.integers(0,0x30,6000)],1).ravel().astype(np.uint8)
            add(b.tobytes())
        elif k == "tiles":   # 2bpp/4bpp graphics: structured planes
            base = rng.integers(0,256,(1500,8)).astype(np.uint8)
            add(np.concatenate([base, base ^ rng.integers(0,2,(1500,8)).astype(np.uint8)*0xFF],1).ravel().tobytes())
        elif k == "text":
            add(bytes(rng.choice(list(b"ETAOIN SHRDLU etaoin shrdlu.,!\n"), 8000)))
        elif k == "zeros":
            add(bytes(int(rng.integers(256, 8000))))
        elif k == "random":
            add(rng.integers(0,256,int(rng.integers(1000,20000)),dtype=np.uint8).tobytes())
        else:
            dur = rng.uniform(0.08, 0.8); t = np.arange(int(dur*sr))/sr
            f = rng.uniform(80, 1200)
            if rng.random() < 0.3:
                x = rng.uniform(-0.8,0.8,len(t)) * np.exp(-t*rng.uniform(3,20)); looped=False      # drum/noise
            else:
                x = (np.sin(2*np.pi*f*t)+0.4*np.sin(4*np.pi*f*t)) * 0.6 * np.exp(-t*rng.uniform(0,4)); looped = rng.random()<0.5
            p = audio.prepare(audio.WavData(sr, x), audio.PrepOptions(root=60, loop_start=(len(x)//2) if looped else None,
                               loop_end=len(x) if looped else None, no_loop=not looped, normalize_db=-1))
            truth.append((pos, p.brr, p.loop_block)); add(p.brr)
    rom = b"".join(parts)
    return rom[:size], [t for t in truth if t[0] + len(t[1]) <= size]
