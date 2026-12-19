"""smpak — command-line sample manager and uploader for the Super MIDI Pak."""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np

from . import __version__, audio, brr, spc, sysex
from .session import Session, SessionError, Slot

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_name(n: float | None) -> str:
    if n is None:
        return "  ?   "
    r = int(round(n))
    cents = int(round((n - r) * 100))
    return f"{NOTE_NAMES[r % 12]}{r // 12 - 1}{cents:+d}c"


def _b64(data: bytes) -> str:
    import base64
    return base64.b64encode(data).decode()


def _load_session(path: str, create: bool = False) -> Session:
    if os.path.exists(path):
        return Session.load(path)
    if create:
        return Session()
    raise SystemExit(f"session file {path} not found (create one with: smpak new {path})")


def _parse_slots(spec: str | None, available: list[int]) -> list[int]:
    if not spec or spec == "all":
        return available
    out = []
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += range(int(a), int(b) + 1)
        else:
            out.append(int(part))
    return out


# ------------------------------------------------------------------ commands

def cmd_ports(a):
    from .transport import list_ports, find_port
    try:
        ins, outs = list_ports()
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"MIDI unavailable: {e}\n(install with: pip install mido python-rtmidi)")
    print("Outputs:", *(f"  {o}" for o in outs) or ["  (none)"], sep="\n")
    print("Inputs:", *(f"  {i}" for i in ins) or ["  (none)"], sep="\n")
    guess = find_port(outs, None)
    print(f"\nAuto-detected cart: {guess}" if guess else "\nNo port looks like the cart; pass --port NAME")


def cmd_spc_info(a):
    f = spc.load(a.spc)
    for k, v in f.tags.items():
        if v:
            print(f"{k:8s}: {v}")
    addr, guessed = f.resolve_dir()
    print(f"DIR     : ${f.dir_addr:04X}" + (f"  (unset; found the sample directory at ${addr:04X} by scanning RAM)"
                                           if guessed else ""))
    echo = f.echo_region()
    print("echo    : " + (f"${echo[0]:04X} ({echo[1]} bytes)" if echo else "writes disabled"))
    if addr == 0:
        print("warning: DIR is $0000 — this SPC was probably dumped before the game's sound "
              "driver started, so its samples are unreliable")
    samples = spc.rip(f, include_suspicious=a.all)
    print(f"\n{len(samples)} samples ({sum(len(s.brr) for s in samples)} bytes of BRR):")
    print("  idx  addr   bytes  len(ms)  loop      root      conf  playing")
    for s in samples:
        loop = f"blk {s.loop_block}" if s.looped else "one-shot"
        print(f"  {s.source_index:3d}  ${s.start:04X} {len(s.brr):6d} {s.num_samples / 32:8.1f}  {loop:9s} "
              f"{note_name(s.root):9s} {s.confidence:4.2f}  {'*' if s.used_by_voice else ' '}"
              + (f"   ? {s.suspicious}" if s.suspicious else ""))
    if not a.all:
        hidden = len(spc.rip(f, include_suspicious=True)) - len(samples)
        if hidden:
            print(f"({hidden} doubtful entries hidden; --all shows them)")


def cmd_rip(a):
    f = spc.load(a.spc)
    samples = spc.rip(f, include_silent=a.include_silent, include_suspicious=a.all)
    os.makedirs(a.out, exist_ok=True)
    base = os.path.splitext(os.path.basename(a.spc))[0]
    for s in samples:
        name = f"{base}_{s.source_index:03d}.wav"
        audio.write_wav(os.path.join(a.out, name), s.pcm(loops=a.loops if s.looped else 0))
    print(f"wrote {len(samples)} WAV previews to {a.out}/")
    if a.session:
        sess = _load_session(a.session, create=True)
        added = _add_ripped(sess, samples, base, a.slot)
        sess.save(a.session)
        print(f"added {added} samples to {a.session} (original BRR, no re-encoding)")


def _add_ripped(sess: Session, samples, base: str, first_slot: int | None, root_override=None) -> int:
    next_slot = first_slot
    for s in samples:
        slot = next_slot if next_slot is not None else sess.free_slot()
        root = root_override if root_override is not None else (s.root if s.root is not None else 60.0)
        sess.put(Slot(slot=slot, name=f"{base}#{s.source_index}", brr_b64=_b64(s.brr),
                      loop_block=s.loop_block, root=round(root, 4), source=f"spc:{base}:{s.source_index}"))
        if next_slot is not None:
            next_slot += 1
            if next_slot > 255:
                break
    return len(samples)


def cmd_add_spc(a):
    sess = _load_session(a.session)
    f = spc.load(a.spc)
    samples = spc.rip(f)
    pick = set(_parse_slots(a.samples, [s.source_index for s in samples]))
    chosen = [s for s in samples if s.source_index in pick]
    missing = pick - {s.source_index for s in samples}
    if missing:
        print(f"warning: no valid sample at SPC index {sorted(missing)}", file=sys.stderr)
    base = os.path.splitext(os.path.basename(a.spc))[0]
    _add_ripped(sess, chosen, base, a.slot, a.root)
    sess.save(a.session)
    print(f"added {len(chosen)} samples")
    _print_plan(sess)


def cmd_new(a):
    if os.path.exists(a.session) and not a.force:
        raise SystemExit(f"{a.session} exists (use --force to overwrite)")
    Session(dir_page=a.dir_page, echo_reserve_edl=a.echo_reserve).save(a.session)
    print(f"created {a.session}")


def cmd_add(a):
    sess = _load_session(a.session)
    wav = audio.read_wav(a.wav)
    opt = audio.PrepOptions(
        trim_start=a.start, trim_end=a.end, auto_trim_db=a.auto_trim,
        loop_start=a.loop_start, loop_end=a.loop_end, no_loop=a.no_loop, loop_fit=a.loop_fit,
        target_rate=a.rate, max_bytes=a.max_bytes, gain_db=a.gain,
        normalize_db=None if a.no_normalize else a.normalize, fade_in_ms=a.fade_in,
        fade_out_ms=a.fade_out, root=a.root)
    p = audio.prepare(wav, opt)
    slot = a.slot if a.slot is not None else sess.free_slot()
    name = a.name or os.path.splitext(os.path.basename(a.wav))[0]
    adsr = [int(v) for v in a.adsr.split(",")] if a.adsr else None
    if adsr and len(adsr) != 4:
        raise SystemExit("--adsr needs 4 values: attack,decay,sustain_level,sustain_time")
    sess.put(Slot(slot=slot, name=name, brr_b64=_b64(p.brr), loop_block=p.loop_block,
                  root=round(p.root, 4), source=f"wav:{os.path.basename(a.wav)}", adsr=adsr))
    try:
        sess.plan()
    except SessionError as e:
        raise SystemExit(f"not added — {e}")
    sess.save(a.session)
    for n in p.notes:
        print(f"  {n}")
    loop = f"loop at block {p.loop_block}" if p.loop_block is not None else "one-shot"
    print(f"slot {slot}: {name} — {p.size} bytes, {loop}, root {note_name(p.root)} at 32 kHz")


def _print_plan(sess: Session):
    try:
        print(sess.plan().report())
    except SessionError as e:
        print(f"  {e}")


def cmd_show(a):
    sess = _load_session(a.session)
    print(f"{a.session}: {len(sess.slots)} samples")
    for s in sess.slots:
        extra = f" adsr={s.adsr}" if s.adsr else ""
        print(f"  slot {s.slot:3d} (GM program {s.slot + 1:3d})  {s.name[:30]:30s} root {note_name(s.root)}{extra}")
    print()
    _print_plan(sess)


def cmd_remove(a):
    sess = _load_session(a.session)
    for sl in _parse_slots(a.slots, [s.slot for s in sess.slots]):
        print(f"slot {sl}: " + ("removed" if sess.remove(sl) else "was empty"))
    sess.save(a.session)


def cmd_set(a):
    sess = _load_session(a.session)
    s = sess.get(a.slot)
    if not s:
        raise SystemExit(f"slot {a.slot} is empty")
    if a.name:
        s.name = a.name
    if a.root is not None:
        s.root = a.root
    if a.tune is not None:
        s.root -= a.tune / 100.0
    if a.adsr:
        s.adsr = [int(v) for v in a.adsr.split(",")]
    if a.move is not None:
        if sess.get(a.move):
            raise SystemExit(f"slot {a.move} is taken")
        sess.remove(s.slot)
        s.slot = a.move
        sess.put(s)
    sess.save(a.session)
    print(f"slot {s.slot}: {s.name}, root {note_name(s.root)}")


def render(slot: Slot, note: float, seconds: float) -> np.ndarray:
    """Approximate playback: pitch-shift via the DSP's 14-bit pitch register (linear interp)."""
    ratio = 2 ** ((note - slot.root) / 12)
    pitch = min(int(round(ratio * 0x1000)), 0x3FFF)
    n_out = int(seconds * 32000)
    loops = 0
    if slot.loop_block is not None:
        nb = slot.size // 9
        loop_len = (nb - slot.loop_block) * 16
        loops = max(1, int(n_out * pitch / 0x1000 / max(loop_len, 1)) + 1)
    src = brr.decode(slot.brr, slot.loop_block, loops).astype(np.float64)
    pos = np.arange(n_out) * (pitch / 0x1000)
    pos = pos[pos < len(src) - 1]
    i = pos.astype(int)
    fr = pos - i
    return (src[i] * (1 - fr) + src[i + 1] * fr) / 32768.0


def cmd_preview(a):
    sess = _load_session(a.session)
    s = sess.get(a.slot)
    if not s:
        raise SystemExit(f"slot {a.slot} is empty")
    out = a.out or f"slot{a.slot:03d}.wav"
    audio.write_wav(out, render(s, a.note, a.seconds))
    print(f"wrote {out}")
    if a.play:
        import subprocess
        player = "afplay" if sys.platform == "darwin" else "aplay"
        subprocess.run([player, out], check=False)


def cmd_upload(a):
    from . import upload as up
    from .transport import MidoTransport, VirtualCart, ThreadedLink
    sess = _load_session(a.session)
    try:
        sess.plan()
    except SessionError as e:
        raise SystemExit(str(e))
    if a.export_syx:
        msgs = up.all_messages(sess, a.device, a.channel, set_registers=False)
        with open(a.export_syx, "wb") as f:
            for m in msgs:
                f.write(m)
        print(f"wrote {len(msgs)} SysEx messages to {a.export_syx}")
        if not a.no_registers:
            print("note: .syx files can't hold Control Changes. After sending it, also send on channel "
                  f"{a.channel + 1}: " + ", ".join(
                      f"CC{m[1]}={m[2]}" for m in (sysex.dsp_register_cc("DIR", sess.dir_page, a.channel),
                                                   sysex.dsp_register_cc("ESA", sess.echo_start >> 8, a.channel))))
        return
    if a.virtual:
        cart = VirtualCart(device=a.device, basic_channel=a.channel, nak_rate=0.05, seed=7)
        t = ThreadedLink(cart, latency=0.001)
        label = "virtual cart (5% NAK injection)"
    else:
        t = MidoTransport(a.port)
        label = t.name
        if not t.has_input:
            print("warning: no matching MIDI input; uploading open-loop", file=sys.stderr)
    print(f"uploading to {label}")

    tty = sys.stdout.isatty()
    last = [-1]

    def progress(done, total, st):
        pct = int(100 * done / total)
        if tty:
            w = 40
            f = int(w * done / total)
            sys.stdout.write(f"\r  [{'#' * f}{'.' * (w - f)}] {pct:3d}%  {done}/{total} bytes  resends {st.resends}")
            sys.stdout.flush()
        elif pct // 25 != last[0]:          # logs/pipes: a line every 25%
            last[0] = pct // 25
            print(f"  {pct}%  ({done}/{total} bytes, {st.resends} resends)")

    try:
        st = up.upload(sess, t, device=a.device, basic_channel=a.channel, open_loop=a.open_loop,
                       set_registers=not a.no_registers, save=a.save, timeout=a.timeout, pace=a.pace,
                       progress=progress)
    except up.UploadError as e:
        print()
        raise SystemExit(f"upload failed: {e}")
    finally:
        print()
        if hasattr(t, "flush"):
            t.flush()
        t.close()
    for w in st.warnings:
        print(f"warning: {w}")
    print(f"done: {st.packets} packets in {st.seconds:.1f}s ({st.mode}); "
          f"{st.naks} NAK, {st.timeouts} timeouts, {st.resends} resends")
    if a.virtual:
        bad = [s.slot for s in sess.slots if cart.sample(s.slot)[0] != s.brr]
        print("virtual cart verify: " + ("all samples match" if not bad else f"MISMATCH in slots {bad}"))


# ------------------------------------------------------------------ parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="smpak", description=__doc__)
    p.add_argument("--version", action="version", version=f"smpak {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("ports", help="list MIDI ports")
    s.set_defaults(fn=cmd_ports)

    s = sub.add_parser("spc-info", help="show tags and samples inside an .spc")
    s.add_argument("spc")
    s.add_argument("--all", action="store_true", help="also list doubtful directory entries")
    s.set_defaults(fn=cmd_spc_info)

    s = sub.add_parser("rip", help="extract all samples from an .spc to WAVs (and optionally a session)")
    s.add_argument("spc")
    s.add_argument("-o", "--out", default="ripped")
    s.add_argument("--session", help="also add the samples (lossless BRR) to this session")
    s.add_argument("--slot", type=int, help="first slot to fill (default: next free)")
    s.add_argument("--loops", type=int, default=3, help="loop repeats in WAV previews")
    s.add_argument("--include-silent", action="store_true")
    s.add_argument("--all", action="store_true", help="also rip doubtful directory entries")
    s.set_defaults(fn=cmd_rip)

    s = sub.add_parser("new", help="create an empty session file")
    s.add_argument("session")
    s.add_argument("--dir-page", type=lambda v: int(v, 0), default=0x02)
    s.add_argument("--echo-reserve", type=int, default=4, help="reserve echo RAM for EDL up to N (0-15)")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_new)

    s = sub.add_parser("add", help="add a WAV to a session (trim, loop, resample, encode)")
    s.add_argument("session")
    s.add_argument("wav")
    s.add_argument("--slot", type=int)
    s.add_argument("--name")
    s.add_argument("--start", help="trim start (samples, 1.2s or 40ms)")
    s.add_argument("--end", help="trim end")
    s.add_argument("--auto-trim", type=float, metavar="DB", help="strip silence below DB (e.g. -50)")
    s.add_argument("--loop-start")
    s.add_argument("--loop-end")
    s.add_argument("--no-loop", action="store_true", help="ignore loop points stored in the WAV")
    s.add_argument("--loop-fit", choices=["resample", "snap"], default="resample")
    s.add_argument("--rate", type=int, default=32000, help="storage rate; lower = smaller (e.g. 16000)")
    s.add_argument("--max-bytes", type=int, help="auto-lower the rate to fit this many bytes")
    s.add_argument("--gain", type=float, default=0.0, help="dB")
    s.add_argument("--normalize", type=float, default=-0.5, help="peak dBFS (default -0.5)")
    s.add_argument("--no-normalize", action="store_true")
    s.add_argument("--fade-in", type=float, default=0.0, help="ms")
    s.add_argument("--fade-out", type=float, default=0.0, help="ms (one-shots only)")
    s.add_argument("--root", type=float, help="MIDI note of the recording (default: WAV tag or detect)")
    s.add_argument("--adsr", help="attack,decay,sustain_level,sustain_time (0-127 each)")
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("add-spc", help="add selected samples from an .spc to a session")
    s.add_argument("session")
    s.add_argument("spc")
    s.add_argument("--samples", help="SPC directory indices, e.g. 0,3,5-9 (default: all)")
    s.add_argument("--slot", type=int, help="first slot to fill (default: next free)")
    s.add_argument("--root", type=float, help="override detected root for all")
    s.set_defaults(fn=cmd_add_spc)

    s = sub.add_parser("show", help="list a session's slots and memory map")
    s.add_argument("session")
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("remove", help="remove slots, e.g. 3 or 3,5,10-12")
    s.add_argument("session")
    s.add_argument("slots")
    s.set_defaults(fn=cmd_remove)

    s = sub.add_parser("set", help="rename, retune, move, or set ADSR on a slot")
    s.add_argument("session")
    s.add_argument("slot", type=int)
    s.add_argument("--name")
    s.add_argument("--root", type=float)
    s.add_argument("--tune", type=float, help="raise pitch by N cents")
    s.add_argument("--adsr")
    s.add_argument("--move", type=int)
    s.set_defaults(fn=cmd_set)

    s = sub.add_parser("preview", help="render a slot to WAV the way the cart would play it")
    s.add_argument("session")
    s.add_argument("slot", type=int)
    s.add_argument("--note", type=float, default=60)
    s.add_argument("--seconds", type=float, default=2.0)
    s.add_argument("-o", "--out")
    s.add_argument("--play", action="store_true")
    s.set_defaults(fn=cmd_preview)

    s = sub.add_parser("upload", help="send a session to the cart")
    s.add_argument("session")
    s.add_argument("--port", help="MIDI port name (substring ok; default: auto-detect)")
    s.add_argument("--device", type=int, default=0, help="cart SysEx device ID (default 0)")
    s.add_argument("--channel", type=int, default=0, help="cart basic channel, 0-based")
    s.add_argument("--open-loop", action="store_true", help="don't wait for handshakes")
    s.add_argument("--pace", type=float, default=0.1, help="open-loop delay between packets (s)")
    s.add_argument("--timeout", type=float, default=0.5, help="handshake timeout (s)")
    s.add_argument("--no-registers", action="store_true", help="don't send the DIR/ESA register CCs")
    s.add_argument("--save", action="store_true", help="ask the cart to save settings afterwards")
    s.add_argument("--export-syx", metavar="FILE", help="write a .syx file instead of sending")
    s.add_argument("--virtual", action="store_true", help="upload to a simulated cart (testing)")
    s.set_defaults(fn=cmd_upload)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except BrokenPipeError:          # e.g. `smpak spc-info x.spc | head`
        sys.stderr.close()
    except (spc.SPCError, audio.AudioError, SessionError, brr.BRRError, sysex.SysExError) as e:
        raise SystemExit(f"error: {e}")


if __name__ == "__main__":
    main()
