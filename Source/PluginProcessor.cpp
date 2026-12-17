#include "PluginProcessor.h"
#include "PluginEditor.h"

using APVTS = juce::AudioProcessorValueTreeState;

juce::AudioProcessorValueTreeState::ParameterLayout Y3003Processor::createLayout()
{
    using namespace juce;
    std::vector<std::unique_ptr<RangedAudioParameter>> ps;
    auto f = [&] (const char* id, const char* name, float lo, float hi, float def, const char* label = "")
    { ps.push_back (std::make_unique<AudioParameterFloat> (ParameterID { id, 1 }, name, NormalisableRange<float> (lo, hi), def, AudioParameterFloatAttributes().withLabel (label))); };
    auto c = [&] (const char* id, const char* name, StringArray items, int def)
    { ps.push_back (std::make_unique<AudioParameterChoice> (ParameterID { id, 1 }, name, items, def)); };
    auto b = [&] (const char* id, const char* name, bool def)
    { ps.push_back (std::make_unique<AudioParameterBool> (ParameterID { id, 1 }, name, def)); };

    // factory panel
    f ("tune",   "Tune",       -12.0f, 12.0f, 0.0f, "st");
    c ("wave",   "Waveform",   { "Saw", "Square" }, 0);
    f ("cutoff", "Cutoff",       0.0f, 1.0f, 0.35f);
    f ("reso",   "Resonance",    0.0f, 1.0f, 0.70f);
    f ("envmod", "Env Mod",      0.0f, 1.0f, 0.55f);
    f ("decay",  "Decay",        0.0f, 1.0f, 0.35f);
    f ("accent", "Accent",       0.0f, 1.0f, 0.70f);
    f ("volume", "Volume",       0.0f, 1.0f, 0.80f);

    // hot-rod mods
    b ("mods",        "Hot-Rod Mods",   false);
    f ("normdecay",   "Normal Decay",   0.0f, 1.0f, 0.45f);
    f ("accdecay",    "Accent Decay",   0.0f, 1.0f, 0.30f);
    f ("softattack",  "Soft Attack",    0.0f, 1.0f, 0.0f);
    f ("slidetime",   "Slide Time",     0.0f, 1.0f, 0.0f);
    f ("filterfm",    "Filter FM",      0.0f, 1.0f, 0.0f);
    f ("filtertrack", "Filter Track",   0.0f, 1.0f, 0.0f);
    f ("overdrive",   "Overdrive",      0.0f, 1.0f, 0.2f);
    f ("sublevel",    "Sub Osc Level",  0.0f, 1.0f, 0.0f);
    c ("suboct",      "Sub Osc Octave", { "-1 Oct", "-2 Oct" }, 0);
    c ("sweepspeed",  "Sweep Speed",    { "Slow", "Normal", "Fast" }, 1);
    c ("accsweep",    "Accent Sweep",   { "Off", "Stock", "Hot" }, 1);
    c ("muffler",     "Muffler",        { "Off", "Soft", "Hard" }, 0);
    b ("bassboost",   "Bass Boost",     false);
    b ("resboost",    "Res Boost",      false);
    b ("widerange",   "Wide Range",     false);

    // MIDI
    ps.push_back (std::make_unique<AudioParameterInt> (ParameterID { "accentvel", 1 }, "Accent Velocity", 1, 127, 100));
    ps.push_back (std::make_unique<AudioParameterInt> (ParameterID { "bendrange", 1 }, "Bend Range", 0, 12, 2));

    return { ps.begin(), ps.end() };
}

Y3003Processor::Y3003Processor()
    : AudioProcessor (BusesProperties().withOutput ("Output", juce::AudioChannelSet::stereo(), true)),
      apvts (*this, nullptr, "Y3003Y", createLayout())
{
    auto g = [this] (const char* id) { return P { apvts.getRawParameterValue (id) }; };
    tune = g ("tune"); wave = g ("wave"); cutoff = g ("cutoff"); reso = g ("reso"); envMod = g ("envmod");
    decay = g ("decay"); accent = g ("accent"); volume = g ("volume");
    modsOn = g ("mods"); normDecay = g ("normdecay"); accDecay = g ("accdecay"); softAttack = g ("softattack");
    slideTime = g ("slidetime"); filterFM = g ("filterfm"); filterTrack = g ("filtertrack"); overdrive = g ("overdrive");
    subLevel = g ("sublevel"); subOct = g ("suboct"); sweepSpeed = g ("sweepspeed"); accentSweep = g ("accsweep");
    muffler = g ("muffler"); bassBoost = g ("bassboost"); resBoost = g ("resboost"); wideRange = g ("widerange");
    accentVel = g ("accentvel"); bendRange = g ("bendrange");
}

bool Y3003Processor::isBusesLayoutSupported (const BusesLayout& layouts) const
{
    const auto out = layouts.getMainOutputChannelSet();
    return out == juce::AudioChannelSet::mono() || out == juce::AudioChannelSet::stereo();
}

void Y3003Processor::prepareToPlay (double sampleRate, int samplesPerBlock)
{
    oversampler = std::make_unique<juce::dsp::Oversampling<float>> (1, osFactorLog2,
                        juce::dsp::Oversampling<float>::filterHalfBandPolyphaseIIR, true);
    maxBlock = juce::jmax (1, samplesPerBlock);
    oversampler->initProcessing ((size_t) maxBlock);
    setLatencySamples ((int) std::round (oversampler->getLatencyInSamples()));
    voice.prepare (sampleRate * (1 << osFactorLog2));
    pullParams();
    voice.reset();
}

void Y3003Processor::pullParams()
{
    y3003::VoiceParams p;
    p.tuneSemis = tune.get();       p.wave = (int) wave.get();
    p.cutoff = cutoff.get();        p.resonance = reso.get();
    p.envMod = envMod.get();        p.decay = decay.get();
    p.accent = accent.get();        p.volume = volume.get();
    p.modsOn = modsOn.get() > 0.5f;
    p.normDecay = normDecay.get();  p.accDecay = accDecay.get();
    p.softAttack = softAttack.get(); p.slideTime = slideTime.get();
    p.filterFM = filterFM.get();    p.filterTrack = filterTrack.get();
    p.overdrive = overdrive.get();  p.subLevel = subLevel.get();
    p.subOct = (int) subOct.get();  p.sweepSpeed = (int) sweepSpeed.get();
    p.accentSweep = (int) accentSweep.get(); p.muffler = (int) muffler.get();
    p.bassBoost = bassBoost.get() > 0.5f; p.resBoost = resBoost.get() > 0.5f;
    p.wideRange = wideRange.get() > 0.5f;
    voice.setParams (p);
}

void Y3003Processor::handleMidi (const juce::MidiMessage& m)
{
    if (m.isNoteOn())
        voice.noteOn (m.getNoteNumber(), m.getVelocity() >= (juce::uint8) accentVel.get());
    else if (m.isNoteOff())
        voice.noteOff (m.getNoteNumber());
    else if (m.isAllNotesOff() || m.isAllSoundOff())
        voice.allNotesOff();
    else if (m.isPitchWheel())
        voice.setPitchBend ((float) (m.getPitchWheelValue() - 8192) / 8192.0f * bendRange.get());
}

void Y3003Processor::processBlock (juce::AudioBuffer<float>& buffer, juce::MidiBuffer& midi)
{
    juce::ScopedNoDenormals noDenormals;
    const int numSamples = buffer.getNumSamples();
    buffer.clear();
    pullParams();

    juce::dsp::AudioBlock<float> block (buffer);
    const int factor = 1 << osFactorLog2;
    auto midiIt = midi.begin();

    // Render in chunks no larger than what the oversampler was prepared for.
    for (int chunkStart = 0; chunkStart < numSamples; chunkStart += maxBlock)
    {
        const int chunkLen = juce::jmin (maxBlock, numSamples - chunkStart);
        auto mono = block.getSingleChannelBlock (0).getSubBlock ((size_t) chunkStart, (size_t) chunkLen);
        auto osBlock = oversampler->processSamplesUp (mono);
        float* os = osBlock.getChannelPointer (0);

        int pos = 0;
        auto renderTo = [&] (int end)
        {
            for (int i = pos * factor; i < end * factor; ++i)
                os[i] = voice.renderSample();
            pos = end;
        };

        for (; midiIt != midi.end(); ++midiIt)
        {
            const auto meta = *midiIt;
            if (meta.samplePosition >= chunkStart + chunkLen) break;
            renderTo (juce::jlimit (pos, chunkLen, meta.samplePosition - chunkStart));
            handleMidi (meta.getMessage());
        }
        renderTo (chunkLen);
        oversampler->processSamplesDown (mono);
    }

    for (int ch = 1; ch < buffer.getNumChannels(); ++ch)
        buffer.copyFrom (ch, 0, buffer, 0, 0, numSamples);

    // telemetry
    ledGate = voice.gateOn(); ledAccent = voice.accentOn(); ledSlide = voice.sliding();
    const float* d = buffer.getReadPointer (0);
    int w = scopeWrite.load();
    for (int i = 0; i < numSamples; ++i)
        if (++scopeDecim >= 2) { scopeDecim = 0; scope[(size_t) w] = d[i]; w = (w + 1) % scopeSize; }
    scopeWrite = w;
}

void Y3003Processor::getStateInformation (juce::MemoryBlock& destData)
{
    if (auto xml = apvts.copyState().createXml())
        copyXmlToBinary (*xml, destData);
}

void Y3003Processor::setStateInformation (const void* data, int sizeInBytes)
{
    if (auto xml = getXmlFromBinary (data, sizeInBytes))
        if (xml->hasTagName (apvts.state.getType()))
            apvts.replaceState (juce::ValueTree::fromXml (*xml));
}

juce::AudioProcessorEditor* Y3003Processor::createEditor() { return new Y3003Editor (*this); }

juce::AudioProcessor* JUCE_CALLTYPE createPluginFilter() { return new Y3003Processor(); }
