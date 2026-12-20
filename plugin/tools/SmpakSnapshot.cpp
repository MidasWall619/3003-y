// Renders the smpak Engine editor to PNG files (for CI screenshots).
//   SmpakSnapshot OUT_DIR [SESSION.json]
#include "PluginProcessor.h"
#include "PluginEditor.h"

using namespace juce;

static void setParam(SmpakEngineProcessor& p, const char* id, float plainValue) {
    auto* prm = p.apvts.getParameter(id);
    prm->setValueNotifyingHost(prm->convertTo0to1(plainValue));
}

static void play(SmpakEngineProcessor& p, int blocks, bool noteOn) {
    AudioBuffer<float> buf(2, 512);
    for (int i = 0; i < blocks; i++) {
        MidiBuffer midi;
        if (noteOn && i == 0) midi.addEvent(MidiMessage::noteOn(1, 57, (uint8) 110), 0);
        p.processBlock(buf, midi);
    }
}

static bool shot(SmpakEngineProcessor& p, const File& out, int w, int h) {
    std::unique_ptr<AudioProcessorEditor> ed(p.createEditor());
    ed->setSize(w, h);
    if (auto* e = dynamic_cast<SmpakEngineEditor*>(ed.get())) e->refreshNow();
    auto img = ed->createComponentSnapshot(ed->getLocalBounds(), true, 2.0f);
    out.deleteFile();
    FileOutputStream os(out);
    bool ok = os.openedOk() && PNGImageFormat().writeImageToStream(img, os);
    std::printf("%s %s\n", ok ? "wrote" : "FAILED", out.getFullPathName().toRawUTF8());
    return ok;
}

int main(int argc, char** argv) {
    ScopedJuceInitialiser_GUI init;
    if (argc < 2) { std::puts("usage: SmpakSnapshot OUT_DIR [SESSION.json]"); return 1; }
    File dir(String::fromUTF8(argv[1]));
    dir.createDirectory();
    SmpakEngineProcessor p;
    p.prepareToPlay(48000, 512);
    if (argc > 2) {
        String err;
        if (!p.loadSession(File(String::fromUTF8(argv[2])), err)) { std::printf("session: %s\n", err.toRawUTF8()); return 1; }
    }
    setParam(p, "speed", 0.25f);
    play(p, 40, true);
    bool ok = shot(p, dir.getChildFile("engine-default.png"), 980, 600);
    setParam(p, "echo", 1); setParam(p, "fir", 0); setParam(p, "tone", 0.35f); setParam(p, "res", 0.6f);
    setParam(p, "glitch", 0.3f); setParam(p, "scan", 3); setParam(p, "position", 0.6f); setParam(p, "spray", 0.25f);
    play(p, 40, false);
    ok &= shot(p, dir.getChildFile("engine-echo.png"), 980, 600);
    ok &= shot(p, dir.getChildFile("engine-min-size.png"), 860, 560);
    setParam(p, "freeze", 1); setParam(p, "corrode", 1);
    play(p, 20, false);
    ok &= shot(p, dir.getChildFile("engine-freeze.png"), 1200, 700);
    return ok ? 0 : 1;
}
