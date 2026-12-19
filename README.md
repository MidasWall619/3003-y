# smpak — Super MIDI Pak sample manager

A desktop replacement for the Super MIDI Pak's browser uploader. It rips samples
out of `.spc` files, turns your own WAVs into SNES BRR samples (trim, loop,
resample, normalize), lays everything out in the cart's 64 KB of audio RAM, and
uploads over plain MIDI SysEx with proper ACK/NAK handling.

## Install (macOS)

```sh
cd smpak
python3 -m pip install .          # pulls numpy, mido, python-rtmidi
python3 -m pip install scipy       # optional: better resampling
smpak ports                        # the cart should show up as a MIDI port over USB
```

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

`python3 -m pytest` runs 42 tests: protocol encoding, a bit-exact BRR decoder fuzzed against an independent reference, the ripper against synthetic and real SPCs plus random-RAM fuzzing, tuning end to end, and uploads to a simulated cart with injected NAKs, dropped packets, corruption and WAITs.
