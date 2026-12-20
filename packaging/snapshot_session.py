"""Write a small session (a grain group + a couple of slots) for the plug-in screenshots."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np  # noqa: E402

from smpak import audio  # noqa: E402
from smpak.lab import stretch  # noqa: E402
from smpak.session import Session, Slot  # noqa: E402

sr = 32000
t = np.arange(int(1.2 * sr)) / sr
x = np.sin(2 * np.pi * 220 * t) * np.exp(-t) + 0.3 * np.sin(2 * np.pi * 660 * t)
s = Session()
gt = stretch.grain_table(x, sr, 60)
for i, g in enumerate(gt.grains):
    s.put(Slot.make(i, f"pad grain {i}", g, 0, gt.root, group="grains:pad", group_index=i))
p = audio.prepare(audio.WavData(sr, x), audio.PrepOptions(root=57, no_loop=True))
s.put(Slot.make(40, "pad one-shot", p.brr, None, p.root))
s.save(sys.argv[1])
print("session with", len(s.slots), "slots")
