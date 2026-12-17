// Dev tool: renders an acid demo line through the real processor to WAV,
// and snapshots the editor to PNG.  Usage:
//   Y3003Tool render out.wav [preset]     Y3003Tool snapshot out.png
#include "PluginProcessor.h"
#include "PluginEditor.h"
#include <juce_audio_formats/juce_audio_formats.h>

using namespace juce;

static void set (Y3003Processor& p, const char* id, float v)
{
    auto* prm = p.apvts.getParameter (id);
    prm->setValueNotifyingHost (prm->convertTo0to1 (v));
}

static int render (const File& out, const String& preset)
{
    Y3003Processor p;
    const double sr = 48000.0; const int bs = 256;
    p.setPlayConfigDetails (0, 2, sr, bs);
    if (preset == "fish")
    {
        set (p, "mods", 1); set (p, "overdrive", 0.45f); set (p, "muffler", 1); set (p, "filterfm", 0.35f);
        set (p, "slidetime", 0.4f); set (p, "accdecay", 0.15f); set (p, "normdecay", 0.5f); set (p, "decay", 0.6f);
        set (p, "resboost", 1); set (p, "sublevel", 0.3f); set (p, "reso", 0.82f); set (p, "filtertrack", 0.3f);
    }
    if (preset == "square") set (p, "wave", 1);
    p.prepareToPlay (sr, bs);

    // 16-step pattern at 132 BPM: note, accent, slide-into-next, rest
    struct Step { int note; bool acc, slide, rest; };
    const Step pat[16] = { {36,1,0,0},{36,0,0,0},{48,0,1,0},{46,0,0,0},{36,0,0,1},{39,1,0,0},{36,0,1,0},{43,0,0,0},
                           {36,0,0,0},{48,1,0,0},{36,0,0,1},{41,0,1,0},{44,1,0,0},{36,0,0,0},{51,0,1,0},{48,1,0,0} };
    const double stepSec = 60.0 / 132.0 / 4.0;
    const int bars = 8, steps = 16 * bars;
    const int total = (int) (steps * stepSec * sr) + (int) sr;

    // sweep cutoff + envmod across the render so the whole filter range is heard
    AudioBuffer<float> all (2, total); all.clear();
    std::vector<std::pair<int, MidiMessage>> ev;
    for (int s = 0; s < steps; ++s)
    {
        const auto& st = pat[s % 16];
        if (st.rest) continue;
        const int on = (int) (s * stepSec * sr);
        const int off = (int) ((s + (st.slide ? 1.1 : 0.5)) * stepSec * sr);
        ev.push_back ({ on, MidiMessage::noteOn (1, st.note, (uint8) (st.acc ? 120 : 80)) });
        ev.push_back ({ off, MidiMessage::noteOff (1, st.note) });
    }
    std::stable_sort (ev.begin(), ev.end(), [] (auto& a, auto& b) { return a.first < b.first; });

    size_t e = 0;
    for (int pos = 0; pos < total; pos += bs)
    {
        const int n = jmin (bs, total - pos);
        const float t = (float) pos / (float) total;
        set (p, "cutoff", 0.15f + 0.55f * (0.5f - 0.5f * std::cos (t * 6.2832f * 2.0f)));
        set (p, "envmod", 0.35f + 0.5f * t);
        MidiBuffer mb;
        while (e < ev.size() && ev[e].first < pos + n) { mb.addEvent (ev[e].second, ev[e].first - pos); ++e; }
        AudioBuffer<float> b (2, n);
        p.processBlock (b, mb);
        for (int c = 0; c < 2; ++c) all.copyFrom (c, pos, b, c, 0, n);
    }
    std::printf ("peak %.3f  rms %.3f\n", all.getMagnitude (0, 0, total), all.getRMSLevel (0, 0, total));

    out.deleteFile();
    WavAudioFormat wav;
    std::unique_ptr<AudioFormatWriter> w (wav.createWriterFor (new FileOutputStream (out), sr, 2, 24, {}, 0));
    w->writeFromAudioSampleBuffer (all, 0, total);
    return 0;
}

static int snapshot (const File& out)
{
    Y3003Processor p;
    p.prepareToPlay (48000, 256);
    set (p, "mods", 1); set (p, "muffler", 1); set (p, "bassboost", 1);
    // feed some audio so the scope has a trace
    MidiBuffer mb; mb.addEvent (MidiMessage::noteOn (1, 40, (uint8) 120), 0);
    for (int i = 0; i < 20; ++i) { AudioBuffer<float> b (2, 256); p.processBlock (b, mb); mb.clear(); }

    const auto t0 = Time::getMillisecondCounterHiRes();
    std::unique_ptr<AudioProcessorEditor> ed (p.createEditor());
    std::printf ("editor built in %.0f ms\n", Time::getMillisecondCounterHiRes() - t0);
    auto img = ed->createComponentSnapshot (ed->getLocalBounds(), true, 2.0f);
    out.deleteFile();
    FileOutputStream os (out);
    PNGImageFormat().writeImageToStream (img, os);
    return 0;
}

int main (int argc, char** argv)
{
    ScopedJuceInitialiser_GUI init;
    if (argc < 3) { std::puts ("usage: Y3003Tool render|snapshot <file> [preset]"); return 1; }
    const String mode (argv[1]);
    const File f = File::getCurrentWorkingDirectory().getChildFile (argv[2]);
    if (mode == "render") return render (f, argc > 3 ? String (argv[3]) : String());
    if (mode == "snapshot") return snapshot (f);
    return 1;
}
