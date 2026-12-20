"""smpak — command-line sample manager and uploader for the Super MIDI Pak."""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np

from . import __version__, audio, brr, playback, spc, sysex
from .session import Session, SessionError, Slot

def note_name(n: float | None) -> str:
    return f"{playback.note_name(n) if n is not None else '?':>7s}"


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


def cmd_rom_info(a):
    from . import romrip
    data, title = romrip.read_rom(a.rom)
    found = romrip.scan(data, include_doubtful=a.all)
    print(f"{title or os.path.basename(a.rom)}  ({len(data) / 1048576:.1f} MB)")
    print(f"{len(found)} samples found ({sum(len(s.brr) for s in found):,} bytes of BRR); loops/pitch are guesses")
    print("  offset    bytes  len(ms)  loop       root      conf")
    for s in found:
        loop = f"blk {s.loop_block}?" if s.looped else "one-shot"
        print(f"  ${s.offset:06X} {len(s.brr):6d} {s.num_samples / 32:8.1f}  {loop:9s}  {note_name(s.root):9s} {s.confidence:4.2f}"
              + (f"   ? {s.suspicious}" if s.suspicious else ""))


def cmd_rip_rom(a):
    from . import romrip
    data, title = romrip.read_rom(a.rom)
    found = romrip.scan(data, include_doubtful=a.all)
    os.makedirs(a.out, exist_ok=True)
    base = os.path.splitext(os.path.basename(a.rom))[0]
    for s in found:
        audio.write_wav(os.path.join(a.out, f"{base}_{s.offset:06X}.wav"), s.pcm(loops=3 if s.looped else 0))
    print(f"wrote {len(found)} WAV previews to {a.out}/")
    if a.session:
        sess = _load_session(a.session, create=True)
        nxt = a.slot
        for s in found:
            slot = nxt if nxt is not None else sess.free_slot()
            sess.put(Slot.make(slot, f"{base}@{s.offset:06X}", s.brr, s.loop_block, s.root if s.root else 60.0,
                               source=f"rom:{base}:{s.offset:06X}"))
            if nxt is not None:
                nxt += 1
        sess.save(a.session)
        print(f"added {len(found)} samples to {a.session}")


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
    return playback.render(slot.brr, slot.loop_block, slot.root, note, seconds)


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


# ------------------------------------------------------------------ sound lab

def _add_series(sess: Session, items, group: str | None, source: str) -> list[int]:
    first = sess.free_run(len(items))
    for i, (name, data, lb, root) in enumerate(items):
        sess.put(Slot.make(first + i, name, data, lb, root, source=source, group=group,
                           group_index=i if group else None))
    sess.plan()
    return list(range(first, first + len(items)))


def cmd_grains(a):
    from .lab import stretch
    sess = _load_session(a.session)
    w = audio.read_wav(a.wav)
    name = a.name or os.path.splitext(os.path.basename(a.wav))[0]
    pitched = True if a.pitched else False if a.unpitched else None
    gt = stretch.grain_table(w.samples, w.rate, a.grain_ms, pitched, target_rate=a.rate,
                             max_grains=a.max_grains, max_bytes=sess.capacity() - sess.used_bytes(),
                             root=a.root if a.root is not None else w.root_note)
    slots = _add_series(sess, [(f"{name} grain {i}", g, 0, gt.root) for i, g in enumerate(gt.grains)],
                        f"grains:{name}", f"lab:{name}")
    sess.save(a.session)
    for n in gt.notes:
        print(f"  {n}")
    print(f"{len(slots)} grains × {gt.grain_seconds * 1000:.0f} ms in slots {slots[0]}–{slots[-1]} "
          f"({gt.size:,} bytes), group grains:{name}")


def cmd_stretch(a):
    from .lab import stretch
    sess = _load_session(a.session)
    w = audio.read_wav(a.wav)
    name = a.name or os.path.splitext(os.path.basename(a.wav))[0]
    p = stretch.texture(w.samples, w.rate, a.factor, a.seconds, a.window, a.rate,
                        root=a.root if a.root is not None else w.root_note)
    slots = _add_series(sess, [(f"{name} x{a.factor:g}", p.brr, p.loop_block, p.root)], None, f"lab:{name}")
    sess.save(a.session)
    print(f"slot {slots[0]}: {a.factor:g}x stretched loop, {len(p.brr):,} bytes")


def cmd_crush(a):
    from .lab import crush
    sess = _load_session(a.session)
    w = audio.read_wav(a.wav)
    name = a.name or os.path.splitext(os.path.basename(a.wav))[0]
    free = sess.capacity() - sess.used_bytes()
    root = a.root if a.root is not None else w.root_note

    def prep(x, rate, budget, **kw):
        return audio.prepare(audio.WavData(rate, x), audio.PrepOptions(root=root, no_loop=True,
                                                                         max_bytes=budget, **kw))
    if a.mode == "generations":
        keep = sorted({1, *[k for k in (2, 4, 8, 16, 32, 64) if k <= a.passes], a.passes})
        gens = crush.generations(w.samples, w.rate, a.passes, a.rate_loss, min_range=a.coarse,
                                 overflow=a.overflow, keep=keep)
        items = []
        for g, y in gens.items():
            p = prep(y, w.rate, free // len(gens), normalize_db=None)
            items.append((f"{name} gen {g}", p.brr, None, p.root))
        group = f"gens:{name}"
    elif a.mode == "bits":
        p = prep(w.samples, w.rate, free)
        data, _ = crush.bitcrush(brr.decode(p.brr) / 32768.0, a.coarse, tuple(a.filters), a.overflow)
        items, group = [(f"{name} crushed", data, None, p.root)], None
    elif a.mode == "alias":
        p = prep(crush.alias(w.samples, w.rate, a.alias_rate), a.alias_rate, free,
                 target_rate=min(a.alias_rate, 32000))
        items, group = [(f"{name} alias", p.brr, None, p.root)], None
    else:
        p = prep(w.samples, w.rate, free // a.passes)
        items = [(f"{name} rot {i + 1}", d, None, p.root)
                 for i, d in enumerate(crush.rot_series(p.brr, a.passes, a.rot))]
        group = f"rot:{name}"
    slots = _add_series(sess, items, group, f"lab:{name}")
    sess.save(a.session)
    print(f"{len(slots)} slot(s) {slots[0]}–{slots[-1]}" + (f", group {group}" if group else ""))


def cmd_wavetable(a):
    from .lab import wavetable
    sess = _load_session(a.session)
    frames, notes = wavetable.load_frames(a.path, a.frame_size)
    wt = wavetable.build(frames, a.frames, a.cycle, not a.no_interp, max_bytes=sess.capacity() - sess.used_bytes())
    name = a.name or os.path.splitext(os.path.basename(a.path.rstrip("/\\")))[0]
    slots = _add_series(sess, [(f"{name} wt {i}", d, 0, wt.root) for i, d in enumerate(wt.frames)],
                        f"wt:{name}", f"wavetable:{name}")
    sess.save(a.session)
    for n in notes + wt.notes:
        print(f"  {n}")
    print(f"{len(slots)} frames in slots {slots[0]}–{slots[-1]} ({wt.size:,} bytes), group wt:{name}; "
          f"plays up to {playback.note_name(wt.highest_note, False)}")


def cmd_lab_preview(a):
    """Render a slot or a group through the S-DSP model (scan/freeze/echo) to a WAV."""
    from .lab import chip, stretch
    sess = _load_session(a.session)
    groups = sess.groups()
    if a.group:
        if a.group not in groups:
            raise SystemExit(f"no group {a.group!r}; groups: {', '.join(groups) or 'none'}")
        members = groups[a.group]
    else:
        s = sess.get(a.slot)
        if not s:
            raise SystemExit(f"slot {a.slot} is empty")
        members = [s]
    ram, dp = chip.ram_from_session(sess)
    c = chip.Chip(ram, dp)
    root = members[0].root
    pitch = int(round(min(2 ** ((a.note - root) / 12), 3.99) * 0x1000))
    c.key_on(0, members[0].slot, pitch, echo=a.echo is not None)
    events = []
    if len(members) > 1:
        gsec = len(members[0].brr) / 9 * 16 / 32000
        for t, g in stretch.scan_positions(len(members), gsec, a.speed, a.seconds, a.position)[1:]:
            events.append((t, (lambda k: lambda ch: ch.set_srcn(0, k))(members[g].slot)))
    if a.echo:
        fz = stretch.echo_freeze_settings(a.echo)
        c.echo_write, c.edl, c._edl_l, c.evol = True, a.echo, a.echo, (90, 90)
        c.esa = c._esa_l = sess.echo_start >> 8
        c.efb, c.fir = (fz["efb"], fz["fir"]) if a.freeze else (a.feedback, [127, 0, 0, 0, 0, 0, 0, 0])
        if a.freeze:
            events.append((1.0, lambda ch: setattr(ch.v[0], "echo", False)))
    y = c.render(a.seconds, events).mean(axis=1)
    audio.write_wav(a.out, y)
    print(f"wrote {a.out}")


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

    s = sub.add_parser("rom-info", help="scan a SNES ROM (.sfc/.smc/.zip) for samples")
    s.add_argument("rom")
    s.add_argument("--all", action="store_true", help="also list doubtful finds")
    s.set_defaults(fn=cmd_rom_info)

    s = sub.add_parser("rip-rom", help="extract samples found in a SNES ROM to WAVs (and optionally a session)")
    s.add_argument("rom")
    s.add_argument("-o", "--out", default="ripped")
    s.add_argument("--session")
    s.add_argument("--slot", type=int)
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_rip_rom)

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

    s = sub.add_parser("grains", help="Sound Lab: slice a WAV into self-looping grains (infinite stretch)")
    s.add_argument("session")
    s.add_argument("wav")
    s.add_argument("--name")
    s.add_argument("--grain-ms", type=float, default=60)
    s.add_argument("--rate", type=int, default=32000)
    s.add_argument("--max-grains", type=int, default=96)
    s.add_argument("--pitched", action="store_true")
    s.add_argument("--unpitched", action="store_true")
    s.add_argument("--root", type=float)
    s.set_defaults(fn=cmd_grains)

    s = sub.add_parser("stretch", help="Sound Lab: extreme spectral stretch into a looping texture")
    s.add_argument("session")
    s.add_argument("wav")
    s.add_argument("--name")
    s.add_argument("--factor", type=float, default=50)
    s.add_argument("--seconds", type=float, default=3)
    s.add_argument("--window", type=float, default=0.25)
    s.add_argument("--rate", type=int, default=16000)
    s.add_argument("--root", type=float)
    s.set_defaults(fn=cmd_stretch)

    s = sub.add_parser("crush", help="Sound Lab: generations, forced BRR modes, alias, rot")
    s.add_argument("session")
    s.add_argument("wav")
    s.add_argument("--mode", choices=["generations", "bits", "alias", "rot"], default="generations")
    s.add_argument("--name")
    s.add_argument("--passes", type=int, default=16, help="generations / rot steps")
    s.add_argument("--rate-loss", type=float, default=0.96)
    s.add_argument("--coarse", type=int, default=0, help="minimum BRR range 0-12 (bit crush)")
    s.add_argument("--filters", type=int, nargs="+", default=[0, 1, 2, 3])
    s.add_argument("--overflow", action="store_true", help="keep 15-bit wrap glitches")
    s.add_argument("--alias-rate", type=int, default=6000)
    s.add_argument("--rot", type=float, default=0.08)
    s.add_argument("--root", type=float)
    s.set_defaults(fn=cmd_crush)

    s = sub.add_parser("wavetable", help="Sound Lab: wavetable WAV or folder of single cycles -> morphing group")
    s.add_argument("session")
    s.add_argument("path")
    s.add_argument("--name")
    s.add_argument("--frames", type=int, default=32, help="frames to keep on the cart")
    s.add_argument("--cycle", type=int, default=128, choices=[64, 128, 256], help="samples per cycle")
    s.add_argument("--frame-size", type=int, help="frame size in the file (default: tag, else 2048)")
    s.add_argument("--no-interp", action="store_true", help="pick frames instead of crossfading")
    s.set_defaults(fn=cmd_wavetable)

    s = sub.add_parser("lab-preview", help="render a slot or group through the S-DSP model to WAV")
    s.add_argument("session")
    s.add_argument("--slot", type=int, default=0)
    s.add_argument("--group")
    s.add_argument("--note", type=float, default=60)
    s.add_argument("--seconds", type=float, default=8)
    s.add_argument("--speed", type=float, default=0.05, help="group scan speed (0 = freeze)")
    s.add_argument("--position", type=float, default=0.0)
    s.add_argument("--echo", type=int, help="echo delay EDL 1-15")
    s.add_argument("--feedback", type=int, default=80)
    s.add_argument("--freeze", action="store_true", help="near-infinite echo hold")
    s.add_argument("-o", "--out", default="lab.wav")
    s.set_defaults(fn=cmd_lab_preview)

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
