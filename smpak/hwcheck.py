"""Guided hardware check: settles what the cart's docs leave open, by ear.

Each step sends a short test to the cart and asks one multiple-choice question.
Answers decide the next step (or a retry with the other variant) and fill in a
profile of settings for smpak and the smpak Engine plug-in.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field

import numpy as np

from . import audio, brr, sysex, upload
from .lab import stretch
from .session import Session, Slot
from .transport import Transport

BEEP, T1, T2, T3, BLIP = 0, 1, 2, 3, 4          # test kit slots
ENGINE_VOICE = 7


def test_kit() -> Session:
    """A tiny session: a beep, three distinct single-cycle timbres (a group) and a blip."""
    s = Session(echo_reserve_edl=4)
    sr = 32000
    t = np.arange(sr) / sr
    beep = audio.prepare(audio.WavData(sr, 0.5 * np.sin(2 * np.pi * 440 * t) + 0.2 * np.sin(2 * np.pi * 880 * t)),
                         audio.PrepOptions(root=69, loop_start="0.25s", loop_end="0.75s"))
    s.put(Slot.make(BEEP, "check beep", beep.brr, beep.loop_block, beep.root))
    n = 128                                       # one cycle = 250 Hz at the native rate
    ph = np.arange(n) / n
    waves = [np.sin(2 * np.pi * ph), np.sign(np.sin(2 * np.pi * ph)) * 0.8, 2 * ph - 1]
    root = 12 * math.log2((32000 / n) / 440) + 69
    for i, w in enumerate(waves):
        data, _ = brr.encode(np.tile(w * 0.7, 2), loop_start=0)
        s.put(Slot.make(T1 + i, f"check timbre {i + 1}", data, 0, root, group="grains:check", group_index=i))
    tb = np.arange(int(0.08 * sr)) / sr
    blip = audio.prepare(audio.WavData(sr, np.sin(2 * np.pi * 1200 * tb) * np.exp(-tb * 40)),
                         audio.PrepOptions(root=None, no_loop=True))
    s.put(Slot.make(BLIP, "check blip", blip.brr, None, blip.root))
    _ = stretch   # (kept for future grain tests)
    return s


@dataclass
class Step:
    key: str
    title: str
    text: str
    choices: list[str]
    automatic: bool = False      # no question: the result comes from the cart's replies


@dataclass
class Profile:
    two_way: bool | None = None
    dir_mode: str | None = None          # "cc" (smpak moves DIR) or "page1" (official layout, no DIR CC)
    mask_in_msb: bool | None = None
    reservation_works: bool | None = None
    grain_switch: str | None = None      # "clean", "clicks", "none"
    echo: str | None = None              # "ok", "needs_flg", "none"
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        lines = []
        if self.two_way is not None:
            lines.append("✓ Two-way link: uploads wait for the cart's replies" if self.two_way
                         else "• One-way link: uploads use the slower timed mode")
        if self.dir_mode == "cc":
            lines.append("✓ Sample directory: smpak's layout works (keep “Point DSP at new directory” on)")
        elif self.dir_mode == "page1":
            lines.append("• Sample directory: the cart keeps its own — smpak now uploads in the official layout")
        if self.mask_in_msb is not None:
            lines.append(f"✓ Plug-in: set “Voice mask in MSB” {'ON' if self.mask_in_msb else 'OFF'}")
        elif self.reservation_works is False:
            lines.append("• Plug-in: the cart can steal engine voices — use 1 engine voice and avoid big chords")
        if self.grain_switch:
            lines.append({"clean": "✓ Grain switching is clean — scanning and freeze will sound smooth",
                          "clicks": "• Grain switching clicks — prefer longer grains and crossfaded material",
                          "none": "• Grain switching didn't work — tell Claude, the engine needs a different method"}[
                self.grain_switch])
        if self.echo:
            lines.append({"ok": "✓ Echo works from the plug-in",
                          "needs_flg": "• Echo needed “Force echo writes” — it's now on in the profile",
                          "none": "• Echo stayed silent — check the cart's echo settings in the official app"}[self.echo])
        return "\n".join(lines + self.notes)

    def to_json(self) -> str:
        return json.dumps(self.__dict__, indent=1)

    @classmethod
    def from_json(cls, text: str) -> "Profile":
        d = json.loads(text)
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class HardwareCheck:
    STEPS = {
        "link": Step("link", "Connection", "Sending a tiny test packet and waiting for the cart to answer.", [], True),
        "upload": Step("upload", "Test kit", "Uploading a small test kit (a beep, three timbres, a blip).", [], True),
        "note": Step("note", "A normal note",
                     "Listen: the cart should play a 1-second beep (A4) on channel {ch}.",
                     ["I heard the beep", "Silence"]),
        "engine": Step("engine", "Engine voice",
                       "Listen: a steady tone plays for 3 seconds. Halfway through, the cart plays an 8-note chord "
                       "on its own voices. The steady tone should NOT cut out.",
                       ["Steady the whole time", "It cut out during the chord", "I heard no steady tone"]),
        "grains": Step("grains", "Grain switching",
                       "Listen: one held note switches timbre 6 times (smooth → buzzy → bright → …).",
                       ["Changed cleanly", "Changed, but with clicks", "It didn't change"]),
        "echo": Step("echo", "Echo",
                     "Listen: a short blip followed by repeating, fading echoes.",
                     ["I heard echoes", "Just the blip, no echoes", "Nothing at all"]),
    }

    def __init__(self, transport: Transport, device: int = 0, channel: int = 0, pace: float = 1.0):
        self.t, self.dev, self.ch = transport, device, channel
        self.pace = pace                # tests set this to 0 to skip waiting
        self.kit = test_kit()
        self.profile = Profile()
        self.current = "link"
        self.attempt = 0
        self.log: list[str] = []

    # ---------------------------------------------------------------- helpers
    def _send(self, msg: bytes):
        self.t.send(bytes(msg))

    def _wait(self, s: float):
        if self.pace:
            time.sleep(s * self.pace)

    def _reg(self, name: str, value: int, voice: int = 0):
        self._send(sysex.dsp_register_cc(name, value & 0xFF, self.ch, voice))

    def _reserve(self, mask: int, msb: bool):
        v14 = (mask << 6) if msb else mask
        for num, val in ((99, 0), (98, 4), (6, (v14 >> 7) & 0x7F), (38, v14 & 0x7F)):
            self._send(bytes([0xB0 | self.ch, num, val]))

    def _engine_note(self, slot: int, note: float, root: float, vol: int = 90):
        v = ENGINE_VOICE
        pitch = max(1, min(0x3FFF, int(round(2 ** ((note - root) / 12) * 0x1000))))
        self._reg("KOFF", 0)
        self._reg("SRCN", slot, v)
        self._reg("PL", pitch & 0xFF, v)
        self._reg("PH", pitch >> 8, v)
        self._reg("VOLL", vol, v)
        self._reg("VOLR", vol, v)
        self._reg("ADSR1", 0x8F, v)
        self._reg("ADSR2", 0xE0, v)
        self._reg("KON", 1 << v)

    def _engine_off(self):
        self._reg("KOFF", 1 << ENGINE_VOICE)

    def step(self) -> Step:
        s = self.STEPS[self.current]
        return Step(s.key, s.title, s.text.format(ch=self.ch + 1), s.choices, s.automatic)

    # ---------------------------------------------------------------- running a step
    def run(self) -> str | None:
        """Play the current step's test. Automatic steps return their result text."""
        k = self.current
        if k == "link":
            addr = self.kit.echo_start          # inside the echo reserve: harmless to overwrite
            self.t.drain()
            self._send(sysex.write_spc_memory(self.dev, addr, bytes(4), 0))
            end = time.monotonic() + 1.0
            got = False
            while time.monotonic() < end:
                m = self.t.receive(0.05)
                hs = sysex.parse_handshake(m) if m else None
                if hs and hs.code == sysex.ACK:
                    got = True
                    break
            self.profile.two_way = got
            return "The cart answered — two-way link OK." if got else \
                "No reply from the cart (one-way link). That's OK: uploads will use the timed mode."
        if k == "upload":
            regs = self.profile.dir_mode != "page1"
            if not regs:
                self.kit.dir_page = 1
            st = upload.upload(self.kit, self.t, device=self.dev, basic_channel=self.ch,
                               open_loop=not self.profile.two_way, set_registers=regs,
                               pace=0.1 if self.pace else 0.0, timeout=0.5 if self.pace else 0.05)
            return f"Uploaded {st.bytes:,} bytes ({st.mode})."
        if k == "note":
            self._send(bytes([0xC0 | self.ch, BEEP]))              # program 1 = slot 0
            self._send(bytes([0x90 | self.ch, 69, 110]))
            self._wait(1.0)
            self._send(bytes([0x80 | self.ch, 69, 0]))
        elif k == "engine":
            msb = self.attempt == 1
            self._reserve(1 << ENGINE_VOICE, msb)
            self._wait(0.05)
            self._engine_note(T1, 69, self.kit.get(T1).root)
            self._wait(1.2)
            self._send(bytes([0xC0 | self.ch, BEEP]))
            chord = [57, 60, 64, 67, 72, 76, 79, 84]
            for n in chord:
                self._send(bytes([0x90 | self.ch, n, 80]))
            self._wait(0.8)
            for n in chord:
                self._send(bytes([0x80 | self.ch, n, 0]))
            self._wait(1.0)
            self._engine_off()
        elif k == "grains":
            self._reserve(1 << ENGINE_VOICE, bool(self.profile.mask_in_msb))
            self._engine_note(T1, 57, self.kit.get(T1).root)
            for slot in (T2, T3, T1, T2, T3, T1):
                self._wait(0.5)
                self._reg("SRCN", slot, ENGINE_VOICE)
            self._wait(0.5)
            self._engine_off()
        elif k == "echo":
            if self.attempt == 1:
                self._reg("FLG", 0x00)                             # enable echo writes
            es = self.kit.echo_start >> 8
            self._send(bytes([0xB0 | self.ch, 90, 4 << 3]))         # EDL 4 = 64 ms
            self._wait(0.35)                                        # doc: wait before moving ESA
            self._reg("ESA", es)
            for k2, v in enumerate([127, 0, 0, 0, 0, 0, 0, 0]):
                self._reg(f"FIR{k2}", v)
            self._reg("EFB", 0x50)
            self._reg("EVOLL", 0x50)
            self._reg("EVOLR", 0x50)
            self._reg("EON", 1 << ENGINE_VOICE)
            self._engine_note(BLIP, 69, self.kit.get(BLIP).root, vol=110)
            self._wait(1.5)
            self._engine_off()
            self._reg("EON", 0)
        return None

    # ---------------------------------------------------------------- answers
    def answer(self, choice: int | None = None) -> str | None:
        """Record the answer; move to the next step (returns its key) or None when finished."""
        k, p = self.current, self.profile
        self.log.append(f"{k}#{self.attempt}: {choice}")
        nxt, retry = None, False
        if k == "link":
            nxt = "upload"
        elif k == "upload":
            nxt = "note"
        elif k == "note":
            if choice == 0:
                p.dir_mode = p.dir_mode or "cc"
                nxt = "engine"
            elif p.dir_mode != "page1":
                p.dir_mode = "page1"            # try the official layout, without moving DIR
                nxt = "upload"
            else:
                p.dir_mode = None
                p.notes.append("• Normal notes stayed silent in both layouts: check the cart's MIDI channel "
                               "(omni is on by default) and the audio connection, then run the check again.")
                nxt = None
        elif k == "engine":
            if choice == 0:
                p.mask_in_msb, p.reservation_works = self.attempt == 1, True
                nxt = "grains"
            elif choice == 1 and self.attempt == 0:
                retry = True                    # try the other NRPN byte convention
            elif choice == 1:
                p.reservation_works = False
                nxt = "grains"
            else:
                p.notes.append("• Engine voices made no sound: tell Claude — register-driven notes need another look.")
                nxt = "echo"
        elif k == "grains":
            p.grain_switch = ["clean", "clicks", "none"][choice or 0]
            nxt = "echo"
        elif k == "echo":
            if choice == 0:
                p.echo = "needs_flg" if self.attempt == 1 else "ok"
                nxt = None
            elif self.attempt == 0:
                retry = True
            else:
                p.echo = "none"
                nxt = None
        if retry:
            self.attempt += 1
            return self.current
        self.attempt = 0
        if nxt is None:
            self.finish()
            self.current = "done"
            return None
        self.current = nxt
        return nxt

    def finish(self):
        """Give everything back to the cart."""
        try:
            self._engine_off()
            self._reg("EON", 0)
            self._reg("EVOLL", 0)
            self._reg("EVOLR", 0)
            self._reserve(0, bool(self.profile.mask_in_msb))
        except Exception:  # noqa: BLE001 — best effort on a flaky port
            pass
