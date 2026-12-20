#include "PluginProcessor.h"
#include "PluginEditor.h"

using namespace smpak;

// ===================================================================== MidiSender
bool MidiSender::open(const juce::String& identifier) {
    close();
    auto o = juce::MidiOutput::openDevice(identifier);
    if (!o) return false;
    portName = o->getName();
    {
        std::lock_guard<std::mutex> g(outLock);
        out = std::move(o);
    }
    connected = true;
    startThread(juce::Thread::Priority::highest);
    return true;
}

void MidiSender::close() {
    stopThread(500);
    std::lock_guard<std::mutex> g(outLock);
    out.reset();
    connected = false;
    waiting.clear();
}

void MidiSender::run() {
    waiting.reserve(N);
    while (!threadShouldExit()) {
        int s1, n1, s2, n2;
        fifo.prepareToRead(fifo.getNumReady(), s1, n1, s2, n2);
        for (int i = 0; i < n1; i++) waiting.push_back(ring[(size_t) (s1 + i)]);
        for (int i = 0; i < n2; i++) waiting.push_back(ring[(size_t) (s2 + i)]);
        fifo.finishedRead(n1 + n2);
        const double now = juce::Time::getMillisecondCounterHiRes();
        size_t sent = 0;
        {
            std::lock_guard<std::mutex> g(outLock);
            // messages were pushed in time order; send everything that is due
            while (sent < waiting.size() && waiting[sent].t <= now) {
                auto& m = waiting[sent].m;
                if (out) {
                    if (m.size == 3) out->sendMessageNow(juce::MidiMessage((int) m.data[0], (int) m.data[1], (int) m.data[2]));
                    else if (m.size == 2) out->sendMessageNow(juce::MidiMessage((int) m.data[0], (int) m.data[1]));
                }
                sent++;
            }
        }
        if (sent) waiting.erase(waiting.begin(), waiting.begin() + (long) sent);
        wait(1);
    }
}

// ===================================================================== parameters
namespace {
juce::String ms(double v) { return v >= 1e8 ? juce::String("hold") : v >= 1000 ? juce::String(v / 1000.0, 1) + " s" : juce::String((int) v) + " ms"; }
juce::String pct(float v, int) { return juce::String(juce::roundToInt(v * 100)) + "%"; }
juce::String panText(float v, int) {
    int k = juce::roundToInt(v * 100);
    return k == 0 ? juce::String("C") : (k < 0 ? "L" : "R") + juce::String(std::abs(k));
}
}

juce::AudioProcessorValueTreeState::ParameterLayout SmpakEngineProcessor::createLayout() {
    using namespace juce;
    AudioProcessorValueTreeState::ParameterLayout l;
    auto f = [&](const char* id, const char* name, NormalisableRange<float> r, float def, std::function<String(float, int)> txt = nullptr) {
        AudioParameterFloatAttributes a;
        if (txt) a = a.withStringFromValueFunction(txt);
        l.add(std::make_unique<AudioParameterFloat>(ParameterID { id, 1 }, name, r, def, a));
    };
    auto i = [&](const char* id, const char* name, int lo, int hi, int def, std::function<String(int, int)> txt = nullptr) {
        AudioParameterIntAttributes a;
        if (txt) a = a.withStringFromValueFunction(txt);
        l.add(std::make_unique<AudioParameterInt>(ParameterID { id, 1 }, name, lo, hi, def, a));
    };
    auto b = [&](const char* id, const char* name, bool def) { l.add(std::make_unique<AudioParameterBool>(ParameterID { id, 1 }, name, def)); };
    auto c = [&](const char* id, const char* name, StringArray choices, int def) {
        l.add(std::make_unique<AudioParameterChoice>(ParameterID { id, 1 }, name, choices, def));
    };

    b("engine", "Engine voices", true);
    i("channel", "Cart basic channel", 1, 16, 1);
    i("source", "Source", 0, 255, 0);
    c("scan", "Scan mode", { "Forward", "Ping-pong", "Random", "Manual" }, 0);
    f("speed", "Scan speed", NormalisableRange<float>(-4.0f, 4.0f, 0.0f, 0.3f, true), 0.05f, [](float v, int) {
        return std::abs(v) < 1e-4f ? String("freeze") : (v < 0 ? "-" : "") + String(std::abs(v), std::abs(v) < 0.01f ? 4 : 3) + "x";
    });
    f("position", "Position", { 0.0f, 1.0f }, 0.0f, [](float v, int) { return String(int(v * 100)) + "%"; });
    f("spray", "Spray", { 0.0f, 1.0f }, 0.0f, [](float v, int) { return String(int(v * 100)) + "%"; });
    i("voices", "Engine voices used", 1, 4, 2);
    f("volume", "Volume", { 0.0f, 1.0f }, 0.8f, pct);
    f("pan", "Pan", { -1.0f, 1.0f }, 0.0f, panText);
    f("bend", "Bend range", { 0.0f, 24.0f, 1.0f }, 2.0f, [](float v, int) { return String(int(v)) + " st"; });
    i("attack", "Attack", 0, 15, 15, [](int v, int) { return ms(attackMs()[v]); });
    i("decay", "Decay", 0, 7, 7, [](int v, int) { return ms(decayMs()[v]); });
    i("sl", "Sustain level", 0, 7, 7, [](int v, int) { return String(v + 1) + "/8"; });
    i("sr", "Sustain time", 0, 31, 0, [](int v, int) { return ms(sustainMs()[v]); });
    b("echo", "Echo", false);
    i("delay", "Echo delay", 0, 15, 4, [](int v, int) { return String(v * 16) + " ms"; });
    f("feedback", "Echo feedback", { -1.0f, 1.0f }, 0.4f, [](float v, int) { return String(int(v * 100)) + "%"; });
    f("wet", "Echo level", { -1.0f, 1.0f }, 0.5f, [](float v, int) { return String(int(v * 100)) + "%"; });
    StringArray firs;
    for (int k = 0; k < FIR_COUNT; k++) firs.add(firPresetName(k));
    c("fir", "Echo filter", firs, FIR_CLEAN);
    f("tone", "Echo tone", { 0.0f, 1.0f }, 1.0f, pct);
    f("res", "Echo resonance", { 0.0f, 1.0f }, 0.0f, pct);
    b("freeze", "Echo freeze", false);
    f("glitch", "Echo glitch", { 0.0f, 1.0f }, 0.0f, [](float v, int) { return v <= 0 ? String("off") : String(1 + 15 * v, 1) + " /s"; });
    b("corrode", "Corrode", false);
    b("scream", "Allow runaway feedback", false);
    f("rate", "Max writes/s", { 200.0f, 1500.0f, 50.0f }, 1200.0f, [](float v, int) { return juce::String((int) v) + " writes/s"; });
    b("msb", "Voice mask in MSB (NRPN#4)", false);
    b("flg", "Force echo writes (FLG)", false);
    b("hostout", "Also send MIDI to host", false);
    return l;
}

SmpakEngineProcessor::SmpakEngineProcessor()
    : AudioProcessor(BusesProperties().withOutput("Output", juce::AudioChannelSet::stereo(), true)),
      apvts(*this, nullptr, "params", createLayout()) {
    // pick the cart automatically if it's plugged in
    for (auto& p : midiPorts())
        if (p.containsIgnoreCase("midi pak") || p.containsIgnoreCase("supermidipak")) { openPort(p); break; }
}

SmpakEngineProcessor::~SmpakEngineProcessor() {
    // give the reserved voices back to the cart
    engine.shutdown();
    auto out = engine.process(64, sr);
    const double now = juce::Time::getMillisecondCounterHiRes();
    for (auto& m : out) sender.push(now, m);
    juce::Thread::sleep(20);
    sender.close();
}

void SmpakEngineProcessor::prepareToPlay(double sampleRate, int) { sr = sampleRate; }

bool SmpakEngineProcessor::isBusesLayoutSupported(const BusesLayout& layouts) const {
    return layouts.getMainOutputChannelSet() == juce::AudioChannelSet::stereo()
        || layouts.getMainOutputChannelSet() == juce::AudioChannelSet::mono();
}

void SmpakEngineProcessor::syncParams() {
    auto v = [&](const char* id) { return apvts.getRawParameterValue(id)->load(); };
    Params& p = engine.p;
    p.engine = v("engine") > 0.5f;
    p.basicChannel = int(v("channel")) - 1;
    p.source = int(v("source"));
    p.scanMode = int(v("scan"));
    p.speed = v("speed");
    p.position = v("position");
    p.spray = v("spray");
    p.voices = int(v("voices"));
    p.volume = v("volume");
    p.pan = v("pan");
    p.bendRange = v("bend");
    p.attack = int(v("attack"));
    p.decay = int(v("decay"));
    p.sustainLevel = int(v("sl"));
    p.sustainRate = int(v("sr"));
    p.echo = v("echo") > 0.5f;
    p.delay = int(v("delay"));
    p.feedback = v("feedback");
    p.wet = v("wet");
    p.firPreset = int(v("fir"));
    p.tone = v("tone");
    p.resonance = v("res");
    p.freeze = v("freeze") > 0.5f;
    p.glitch = v("glitch");
    p.corrode = v("corrode") > 0.5f;
    p.scream = v("scream") > 0.5f;
    p.writeRate = v("rate");
    p.maskInMsb = v("msb") > 0.5f;
    p.forceEchoWrites = v("flg") > 0.5f;
}

void SmpakEngineProcessor::processBlock(juce::AudioBuffer<float>& buffer, juce::MidiBuffer& midi) {
    juce::ScopedNoDenormals noDenormals;
    buffer.clear();   // the sound comes out of the SNES, not the computer
    const int n = buffer.getNumSamples();
    syncParams();
    {
        const juce::SpinLock::ScopedTryLockType l(sessionLock);
        if (l.isLocked() && pendingSession) {
            engine.setSession(*pendingSession);
            pendingSession.reset();
        }
    }
    for (const auto meta : midi) {
        const auto m = meta.getMessage();
        const int ch = m.getChannel() - 1;
        if (m.isNoteOn()) engine.noteOn(ch, m.getNoteNumber(), m.getVelocity());
        else if (m.isNoteOff()) engine.noteOff(ch, m.getNoteNumber());
        else if (m.isPitchWheel()) engine.pitchBend(ch, m.getPitchWheelValue());
        else if (m.isAllNotesOff() || m.isAllSoundOff()) engine.allNotesOff();
        else if (m.isController()) engine.controller(ch, m.getControllerNumber(), m.getControllerValue());
    }
    midi.clear();

    auto out = engine.process(n, sr);
    const double now = juce::Time::getMillisecondCounterHiRes() + 2.0;
    const bool host = apvts.getRawParameterValue("hostout")->load() > 0.5f;
    for (auto& m : out) {
        sender.push(now + 1000.0 * m.offset / sr, m);
        if (host) {
            if (m.size == 3) midi.addEvent(juce::MidiMessage((int) m.data[0], (int) m.data[1], (int) m.data[2]), (int) m.offset);
            else midi.addEvent(juce::MidiMessage((int) m.data[0], (int) m.data[1]), (int) m.offset);
        }
    }

    // meters for the editor, ~10 times a second
    meterClock += n / sr;
    if (meterClock >= 0.1) {
        meters.writesPerSec = int((engine.writesSent() - lastWrites) / meterClock);
        lastWrites = engine.writesSent();
        meterClock = 0;
    }
    meters.position = (float) engine.currentPosition();
    meters.loopGain = (float) engine.loopGain();
    meters.pending = engine.pending();
    meters.voices = engine.activeVoices();
    meters.delay = engine.effectiveDelay();
    meters.dropped = sender.dropped.load();
    {
        const juce::SpinLock::ScopedTryLockType l(statusLock);
        if (l.isLocked() && status != engine.status) status = engine.status;
    }
}

juce::String SmpakEngineProcessor::engineStatus() const {
    const juce::SpinLock::ScopedLockType l(statusLock);
    return juce::String(status);
}

// ===================================================================== sessions
bool SmpakEngineProcessor::loadSessionText(const juce::String& json, const juce::String& label, juce::String& error) {
    try {
        auto s = std::make_unique<SessionInfo>(SessionInfo::fromJson(json.toStdString()));
        std::vector<std::string> names;
        {   // build the same source list the engine will (groups first, then loose slots)
            Engine tmp;
            tmp.setSession(*s);
            for (auto& src : tmp.sources()) names.push_back(src.label);
        }
        {
            const juce::SpinLock::ScopedLockType l(sessionLock);
            pendingSession = std::move(s);
            sourceList = names;
        }
        sessionJson = json;
        sessionName = label;
        sessionVersion++;
        return true;
    } catch (std::exception& e) {
        error = e.what();
        return false;
    }
}

bool SmpakEngineProcessor::loadSession(const juce::File& f, juce::String& error) {
    if (!f.existsAsFile()) { error = "file not found"; return false; }
    return loadSessionText(f.loadFileAsString(), f.getFileNameWithoutExtension(), error);
}

juce::StringArray SmpakEngineProcessor::sourceNames() const {
    const juce::SpinLock::ScopedLockType l(sessionLock);
    juce::StringArray a;
    for (auto& s : sourceList) a.add(juce::String::fromUTF8(s.c_str()));
    return a;
}

// ===================================================================== MIDI ports
juce::StringArray SmpakEngineProcessor::midiPorts() const {
    juce::StringArray a;
    for (auto& d : juce::MidiOutput::getAvailableDevices()) a.add(d.name);
    return a;
}

bool SmpakEngineProcessor::openPort(const juce::String& name) {
    for (auto& d : juce::MidiOutput::getAvailableDevices())
        if (d.name == name) {
            savedPort = name;
            return sender.open(d.identifier);
        }
    return false;
}

// ===================================================================== state
void SmpakEngineProcessor::getStateInformation(juce::MemoryBlock& destData) {
    auto state = apvts.copyState();
    state.setProperty("port", savedPort, nullptr);
    state.setProperty("session", sessionJson, nullptr);
    state.setProperty("sessionName", sessionName, nullptr);
    if (auto xml = state.createXml()) copyXmlToBinary(*xml, destData);
}

void SmpakEngineProcessor::setStateInformation(const void* data, int sizeInBytes) {
    auto xml = getXmlFromBinary(data, sizeInBytes);
    if (!xml) return;
    auto state = juce::ValueTree::fromXml(*xml);
    if (!state.isValid()) return;
    apvts.replaceState(state);
    juce::String err;
    auto json = state.getProperty("session").toString();
    if (json.isNotEmpty()) loadSessionText(json, state.getProperty("sessionName").toString(), err);
    auto port = state.getProperty("port").toString();
    if (port.isNotEmpty() && port != portName()) openPort(port);
}

juce::AudioProcessorEditor* SmpakEngineProcessor::createEditor() { return new SmpakEngineEditor(*this); }

juce::AudioProcessor* JUCE_CALLTYPE createPluginFilter() { return new SmpakEngineProcessor(); }
