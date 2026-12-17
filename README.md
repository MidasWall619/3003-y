# 3003-y — transistor acid voice

A monophonic acid-bass synth plugin (VST3 / AU / Standalone) that models the
classic transistor bassline voice from its circuit blocks, plus the community
hot-rod mods people have been soldering in for decades. It is the synth engine
only: there is no sequencer. You play it from MIDI.

## Playing it

| You do                            | It does                                                   |
|-----------------------------------|-----------------------------------------------------------|
| Note with velocity ≥ **ACC VEL** (100 by default) | Accent: short filter decay, louder VCA, charges the sweep capacitor |
| Overlapping (legato) notes        | Slide: gate stays high, envelopes don't retrigger, pitch glides |
| Release back to a held note       | Slides back to it (last-note priority)                    |
| Pitch bend                        | ± **BEND** semitones (2 by default)                       |

## What's modelled

Everything below runs at 4× oversampling.

* **VCO.** A saw core with a band-limited reset. The square isn't a comparator. It comes from the saw driving a single saturating PNP stage, followed by a coupling cap, which gives the rounded edges and drooping tops.
* **Diode ladder filter.** A nonlinear 4-pole ladder written in current-conservation form (tanh per diode pair, tanh input pair), solved with RK4. The bottom capacitor is half the value of the others, which spreads the poles and gives the in-between 18/24 dB slope. Resonance feedback goes through a coupling high-pass, so resonance thins out at low cutoffs, just like the hardware.
* **Env Mod.** It lifts the sweep peak and also drags the resting cutoff down.
* **MEG (filter envelope).** Re-fires every step. Decay runs from 200 ms to 2 s, and accented notes are forced to the shortest decay.
* **Accent sweep circuit.** The accent signal charges a capacitor through the resonance pot. More resonance means a slower, later, smoother "wow", and fast runs of accents stack up.
* **VEG / VCA.** A long fixed decay, a ~3.5 ms release when the gate drops, accent boost, and gentle OTA-style compression.
* **Slide.** An RC glide on the pitch CV (60 ms stock).
* **Coupling caps.** These sit at the filter input, after the filter, and at the output. That's where the stock thin low end comes from, and why **BASS BOOST** exists.

## Hot-rod mods (press MODS ON)

When mods are off, the plugin behaves like the stock circuit and every mod control is ignored.

| Control | What it does | Lineage |
|---|---|---|
| NORM DECAY / ACC DECAY | Separate filter-envelope decay for normal and accented notes, 30 ms–3 s | Devil Fish |
| DECAY (main knob) | With mods on, moves to the VCA envelope: 16 ms to 4 s, and fully clockwise holds forever | Devil Fish |
| SOFT ATTACK | VCA attack on non-accented notes, 0.3–30 ms | Devil Fish |
| SLIDE TIME | 60–360 ms | Devil Fish |
| FILTER FM | VCA output fed back into the cutoff at audio rate | Devil Fish |
| FILTER TRACK | Keyboard tracking of the cutoff (and of self-oscillation) | Devil Fish |
| OVERDRIVE | Filter input drive. 0.2 is stock level; 0 leaves only self-oscillation | Devil Fish |
| SWEEP SPEED | Accent sweep capacitor slow / normal / fast | Devil Fish |
| ACCENT SWEEP | Off / stock / hot sweep depth | Devil Fish and x0x mods |
| MUFFLER | Post-VCA soft clip: soft / hard | Devil Fish |
| SUB OSC + SUB OCTAVE | Square sub, −1 or −2 octaves, with a level control | Modern clone mod |
| BASS BOOST | Bigger coupling caps (×10) | x0xb0x mod |
| RES BOOST | Resonance range past self-oscillation | x0xb0x mod |
| RANGE WIDE | Extended cutoff and env-mod range | x0xb0x mod |

## Installing

Download the installer from the latest run on the repo's **Actions** tab (under *Artifacts*):

* **Mac:** `3003-y-mac-installer` contains a `.pkg` that installs the VST3, the AU and the standalone app. It's unsigned, so the first time you open it, right-click it and choose **Open**.
* **Windows:** `3003-y-windows-installer` contains a setup `.exe` that installs the VST3 to `Common Files\VST3` and the standalone app. If SmartScreen appears, choose **More info**, then **Run anyway**.

To build the Mac installer yourself, run `./packaging/build_mac_installer.sh` (needs Xcode and CMake).

## Building

You need CMake 3.22+ and a C++17 compiler. JUCE 8.0.4 is fetched automatically,
or you can pass `-DJUCE_DIR=/path/to/JUCE`.

```bash
# macOS (VST3 + AU + Standalone, universal)
cmake -B build -G Xcode -DCMAKE_OSX_ARCHITECTURES="arm64;x86_64"
cmake --build build --config Release
cp -R "build/Y3003y_artefacts/Release/VST3/3003-y.vst3" ~/Library/Audio/Plug-Ins/VST3/
cp -R "build/Y3003y_artefacts/Release/AU/3003-y.component" ~/Library/Audio/Plug-Ins/Components/

# Windows / Linux
cmake -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build --config Release
```

On macOS you can run `killall -9 AudioComponentRegistrar` if Logic doesn't see the AU
straight away. If you push this folder to GitHub, `.github/workflows/build.yml` builds
the macOS and Windows plugins in the cloud and attaches them as downloadable artifacts.

Developer tool (offline demo render + UI screenshot):
`cmake -B build -DY3003_BUILD_TOOLS=ON && cmake --build build --target Y3003Tool`,
then `Y3003Tool render out.wav [fish|square]` or `Y3003Tool snapshot ui.png`.

## The look

Nothing in the UI is a bitmap. The brushed chrome, pinstripes, gel buttons and spun
knobs are generated in code, then aged procedurally: tarnish film, oxide heat-tint,
pitting with pinpoint rust, rust blooms with drip stains, scratches and edge grime.
Every knob and button wears differently, and the rust rotates with the knob. The panel
is baked once and cached in the temp folder, so the first open takes about 1–2 s and
later opens are instant.

## Notes

* The "3003-y" name and the panel layout are original. This is not affiliated with or endorsed by any
  hardware maker, and it uses none of their names, logos or trade dress.
* JUCE is dual-licensed (AGPLv3 / commercial). Personal use is fine. If you distribute
  binaries, either keep this source open under AGPLv3 or get a JUCE licence.
* The circuit values come from published analyses of the voice and from listening, not from
  a SPICE model of a specific unit. The calibration constants are at the top of
  `Source/dsp/AcidVoice.cpp` if you want to tune it against your own hardware.
