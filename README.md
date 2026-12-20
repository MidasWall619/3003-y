# smpak — Super MIDI Pak sample manager

A desktop replacement for the Super MIDI Pak's browser uploader. It rips samples
out of `.spc` files, turns your own WAVs into SNES BRR samples (trim, loop,
resample, normalize), lays everything out in the cart's 64 KB of audio RAM, and
uploads over plain MIDI SysEx with proper ACK/NAK handling.

## Download the app

Every push builds a **Mac .dmg** (Apple Silicon) and a **Windows installer + portable zip** on GitHub's own
Mac and Windows machines. Each build runs the full test suite and then a self-test of the packaged app
(start up, encode, rip, upload to the virtual cart, verify).

- **Latest builds:** the repo's *Actions* tab → *build apps* → newest run → *Artifacts* (needs a GitHub login).
- **Public release:** *Actions* → *build apps* → *Run workflow* → tick **publish** → creates the `smpak-latest` release.

**First launch on a Mac:** the app is ad-hoc signed, not notarized, so macOS may refuse to open it the first
time. Open **System Settings → Privacy & Security** and click **Open Anyway**. Alternatively, run
`xattr -dr com.apple.quarantine /Applications/smpak.app` once.
**Windows:** SmartScreen may warn about an unknown publisher; click **More info → Run anyway**.

### Building it yourself

```sh
python3 -m pip install ".[gui]" pyinstaller
python3 setup.py build_ext --inplace          # fast C BRR encoder (optional; ~100x faster)
./packaging/build_mac.sh                      # macOS → dist/smpak-<version>-macos-arm64.dmg
pyinstaller packaging/smpak.spec --noconfirm  # Windows/Linux → dist/smpak/
smpak-gui --selftest                          # or the frozen app with --selftest
```

## Install from source (macOS)

```sh
git clone https://github.com/MidasWall619/3003-y smpak && cd smpak
python3 -m pip install ".[gui,quality]"   # numpy, mido, python-rtmidi, PySide6, scipy
smpak-gui                                  # the desktop app
smpak ports                                # or the command line; the cart shows up as a MIDI port over USB
```

## The app

`smpak-gui [session.json]` opens a desktop window. **Drop WAV, SPC or session files anywhere on it.**

- **Slots:** all 256 slots with their General MIDI meaning (slot N = program N+1; slots 128+ = Drum Kit Mode keys). Filter by used slots, programs or drum keys, or search.
- **Waveform:** the sample as the cart stores it, with the loop region shaded. Scroll to zoom; right-drag or Shift+scroll to pan.
- **Sample panel:** rename, set the root pitch or nudge it by ±1/10/100 cents, set a custom volume envelope, audition any note through your speakers, replace with a WAV, move or swap slots, export as WAV.
- **Import WAV:** drag the **S/E** handles to trim and the **L** handles to loop. Pick a quality (32/24/16/12/8 kHz) and see the size and whether it fits as you go; if it doesn't, the dialog says which quality would. Preview the actual BRR-encoded result before adding it.
- **Rip SPC:** a table of every sample in the SPC (length, loop, detected pitch, size, whether it's playing). Tick the ones you want and they go into consecutive *free* slots.
- **Sample RAM bar:** one coloured block per sample. Hover for addresses; click to jump to that slot.
- **Cart:** MIDI port (with a built-in *virtual cart* for testing without hardware), device ID, channel, echo reserve, then Upload with a live progress bar and Cancel. Export .syx is there too.

## Typical session

```sh
smpak new kit.json

# Rip every instrument out of a game's SPC (original BRR, bit-exact, no re-encoding)
smpak spc-info "Some Game - Track.spc"          # list samples, loops, detected pitch
smpak rip "Some Game - Track.spc" -o rips --session kit.json

# ...or only the ones you want, into specific slots (slot N = GM program N+1)
smpak add-spc kit.json "Some Game - Track.spc" --samples 0,3,5-9 --slot 32

# Add your own sample
smpak add kit.json bass.wav --slot 33 --auto-trim -50 --loop-start 1.2s --loop-end 1.45s
smpak add kit.json snare.wav --slot 38 --rate 16000 --fade-out 40   # half rate = half the RAM

smpak show kit.json                 # slots + memory map + free bytes
smpak preview kit.json 33 --note 48 --play
smpak set kit.json 33 --tune -15    # nudge tuning in cents, rename, move, ADSR...
smpak upload kit.json               # auto-detects the cart's MIDI port
```

### Sample prep options (`smpak add`)

| option | what it does |
|---|---|
| `--start/--end` | trim (`1200` samples, `1.2s`, or `40ms`) |
| `--auto-trim -50` | strip leading/trailing audio quieter than −50 dB |
| `--loop-start/--loop-end` | loop points; a WAV's own `smpl` loop is used if present |
| `--loop-fit resample` | *(default)* resamples so the loop is an exact multiple of 16 samples, then corrects the root pitch so it stays in tune |
| `--loop-fit snap` | moves the loop end to a 16-sample boundary instead (may click) |
| `--rate 16000` | store at a lower rate to save RAM; tuning is compensated |
| `--max-bytes 8000` | lower the rate automatically until it fits |
| `--normalize -0.5` / `--gain` / `--fade-in` / `--fade-out` | levels and fades (fades never touch the loop) |
| `--root 57` | MIDI note of the recording. Otherwise the WAV tag or pitch detection is used |
| `--adsr a,d,sl,st` | per-sample volume envelope (0–127 each) |

## Hardware check (run this once with the cart connected)

Toolbar → **Hardware check…** walks through what the cart's docs leave open, one short test at a time, and
asks what you heard: the two-way link, a normal note (falls back to the official memory layout if needed),
engine voice reservation (tries both NRPN#4 byte conventions), grain switching, and echo (tries forcing echo
writes). The answers become a cart profile that smpak applies automatically, plus the exact settings to use
in the plug-in (*Voice mask in MSB*, *Force echo writes*).

## Ripping from ROMs

**Rip SPC / ROM…** (or drop a `.sfc`, `.smc` or zipped ROM on the window) scans the ROM for BRR samples
directly — no SPC dump needed. It finds runs of well-formed BRR blocks across all 9 alignments, works out where
each sample really starts, rejects code, graphics, text and hiss, and guesses loop points (the most seamless
join) and pitch. Tested on game sound RAM (23/25 samples byte-exact) and on synthetic ROMs full of code,
graphics tiles, text and noise (93% of hidden samples found, ~2 false finds per 3 MB). Loop points and pitch
are guesses: audition and tune them. CLI: `smpak rom-info game.sfc`, `smpak rip-rom game.sfc --session s.json`.

## Sound Lab — using the SNES as an instrument, not a sampler

Toolbar → **Sound Lab…** (or *Open in Sound Lab* on any slot). Everything is previewed through a software
model of the S-DSP — voices read BRR from live RAM and the echo writes into the same RAM — so you hear the
hardware tricks before they touch the cart.

**Stretch**
- **Grain scan (live, infinite):** slices a sound into self-looping grains, one slot each (a *group*). On the
  hardware a voice repeats its grain until its sample number moves on — so the plug-in can scan at any speed
  (0.0001× and slower) or **freeze forever**, at any pitch. Pitched sounds get cycle-locked grains, so a
  freeze is a clean held note; noisy material gets equal-power crossfaded grains (no clicks at seams).
- **Texture (offline):** spectral smear by 2× to 10 000× into one seamlessly looping slot.

**Crush**
- **Generations:** copy of a copy — each pass resamples, smears like the SNES interpolator and re-encodes to
  BRR. Adds 1, 2, 4, 8, 16… as a group so a held note can sweep through the decay.
- **Bit crush:** force coarse BRR quantisation, restrict the predictor filters (2/3 = resonant artefacts),
  and optionally let the S-DSP's 15-bit wrap-around glitch through.
- **Alias:** rate crush with no anti-alias filter (foldover grit).
- **Rot:** progressive data decay that keeps the sample playable (range drift, predictor swaps, bit errors).

**Echo** (a live effect — the plug-in plays these on the cart; the Lab previews them)
- **Filter in the loop:** the echo FIR sits inside the feedback path, so *Wear* darkens every repeat,
  *Resonant* rings and can self-oscillate, *Comb* goes metallic.
- **Freeze:** FIR taps summing to 129 with feedback 127 give a loop gain of 0.99994 per pass — the echo
  holds what it caught almost forever, grinding a little more on every pass.
- **Glitch:** jumping the delay length while it runs.
- **Corrode:** the echo buffer is aimed *at the sample itself*, so the echo writes over the sample's data as it
  plays and it mutates into grit. Bounded to that sample (never the directory or other samples). Can burst
  to full-scale noise — keep the volume down.

**Wavetable**
- Serum-style wavetable WAVs (the `clm` tag is read), untagged tables, or a folder of single-cycle WAVs become a
  group of one-cycle looping slots — a 48-frame table fits in ~3.5 KB. In the plug-in, Scan *Manual* + Position
  morphs through it. Every frame starts at the same, quietest phase so the coarse first BRR block costs almost
  nothing (+7–16 dB cleaner).

The same tools are on the command line: `smpak grains`, `smpak stretch`, `smpak crush`, `smpak wavetable`,
`smpak lab-preview`.

## smpak Engine — the plug-in (VST3 / AU / standalone)

Plays the cart live from your DAW: notes, automation and the Sound Lab tricks, in real time.

**Setup in Ableton Live**
1. Install `smpak-Engine-…-mac.pkg` (VST3 + AU + standalone) or the Windows setup, then rescan plug-ins.
2. Upload a session to the cart with smpak as usual.
3. Put **smpak Engine** on a MIDI track. Pick the cart's MIDI port at the top, then **Load session…** and choose
   the *same* `.json` you uploaded (it's saved inside your Live set from then on).
4. Pick a **source** (a grain group, a crush series, or a single slot) and play. The sound comes out of the
   SNES: record it through your audio interface.

**What it does**
- **Engine voices:** reserves 1–4 of the cart's voices (the cart keeps the rest for normal MIDI) and plays
  them directly through the sound chip's registers.
- **Source & time:** *Forward / Ping-pong / Random / Manual* scanning through a grain group. **Speed 0 freezes
  forever**, negative speeds run backwards, and *Manual* turns **Position** into a transwave/wave-scan knob.
  *Spray* jitters the grain choice. Pitch is independent of all of this.
- **Voice:** volume, pan, bend range and the S-DSP's own ADSR (shown in real times).
- **Echo:** delay (kept inside the session's echo reserve), feedback, level, *filter in the loop* (presets, or
  Tone + Resonance), **Freeze** (FIR 127/2 + feedback 127 = 0.99994 per pass), **Glitch** (random delay jumps),
  **Corrode** (the echo buffer aimed inside the sample being played — re-upload in smpak to restore it),
  and *Let it scream* to lift the runaway-feedback limiter. Every knob is automatable.
- A write scheduler keeps everything under the cart's ~1500 register writes/s (merges repeats, sends notes
  first), and MIDI goes to the cart from its own thread at exact timestamps.

**First time on real hardware — please check**
- If engine notes don't sound but normal MIDI does, toggle **Voice mask in MSB** (the docs don't say which
  NRPN#4 byte holds the voice mask).
- Echo assumes the cart has echo writes enabled; if the echo is silent, turn the echo on once from smpak or the
  official app.
- Grain switching happens at each grain's loop point (that's the SNES's own behaviour) — confirm it sounds as
  smooth as in the Sound Lab preview.

The engine core is dependency-free C++ (`plugin/core`), tested with 523 checks and by replaying its MIDI
output through the S-DSP model (`tests/test_engine_replay.py`): frozen grains stay within 10 cents, an 8×
stretch switches material within 0.25 s of the predicted time, and corrode never writes outside its sample.

## How it talks to the cart

Everything follows the published protocol at supermidipak.com/doc:

- **SysEx #15 Write SPC Memory**: 128-byte packets, 7-bit packed, XOR checksum. Each packet waits for the cart's handshake: ACK moves on, NAK resends, WAIT keeps waiting, CANCEL/FAILURE aborts. If the cart never answers (for example, the input port isn't connected), it falls back to the documented open-loop pacing of 100 ms per packet.
- **SysEx #16/#17** root pitch, **#19/#20** volume ADSR, **#21/#22** pitch envelope.
- **DSP register CCs**: after all memory is written, `DIR` is pointed at the new sample directory, so the switch is atomic, and `ESA` is pointed at the echo reserve.
- `--export-syx file.syx` writes the upload as a .syx for any SysEx tool.

### Memory layout

```
$0000-$00FF  cart support code (never written)
$0100-$01FF  SPC700 stack (left alone)
$0200-$05FF  sample directory, 256 entries; empty slots point at a silent loop, not garbage
$0600-...    samples (identical sample data is stored once)
...-$FFBF    echo buffer reserve at the top (default EDL ≤ 4 = 8 KB; `smpak new --echo-reserve N`)
```

## Things to confirm on real hardware

The protocol is documented, but a few firmware behaviours aren't:

1. **DIR switching.** The app sends CC80/88 to set the DSP's `DIR` register. If the cart's firmware forces its own `DIR` afterwards, samples will sound wrong. In that case, upload with `--no-registers` and create the session with `smpak new --dir-page 1` to match the official layout.
2. **Echo.** If you set the echo delay (CC90) on the cart higher than the session's echo reserve, the echo buffer can overwrite samples. Raise `--echo-reserve` if you use long delays.
3. **Saving.** `--save` sends SysEx #9 (Save Settings). Its payload isn't documented, so the app assumes it has none.

## Tests

`python3 -m pytest` runs 89 tests (plus 527 C++ engine checks): protocol encoding, a bit-exact BRR decoder fuzzed against an independent reference, the ripper against synthetic and real SPCs plus random-RAM fuzzing, tuning end to end, and uploads to a simulated cart with injected NAKs, dropped packets, corruption and WAITs, plus headless playtests of the app (import, rip, edit, swap, save/load, upload, cancel, audition pitch).
