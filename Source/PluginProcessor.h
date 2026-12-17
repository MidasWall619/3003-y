#pragma once
#include <juce_audio_processors/juce_audio_processors.h>
#include <juce_dsp/juce_dsp.h>
#include "dsp/AcidVoice.h"

class Y3003Processor : public juce::AudioProcessor
{
public:
    Y3003Processor();
    ~Y3003Processor() override = default;

    void prepareToPlay (double sampleRate, int samplesPerBlock) override;
    void releaseResources() override {}
    bool isBusesLayoutSupported (const BusesLayout& layouts) const override;
    void processBlock (juce::AudioBuffer<float>&, juce::MidiBuffer&) override;
    using AudioProcessor::processBlock;

    juce::AudioProcessorEditor* createEditor() override;
    bool hasEditor() const override { return true; }

    const juce::String getName() const override { return JucePlugin_Name; }
    bool acceptsMidi() const override  { return true; }
    bool producesMidi() const override { return false; }
    bool isMidiEffect() const override { return false; }
    double getTailLengthSeconds() const override { return 0.5; }

    int getNumPrograms() override { return 1; }
    int getCurrentProgram() override { return 0; }
    void setCurrentProgram (int) override {}
    const juce::String getProgramName (int) override { return "Init"; }
    void changeProgramName (int, const juce::String&) override {}

    void getStateInformation (juce::MemoryBlock& destData) override;
    void setStateInformation (const void* data, int sizeInBytes) override;

    static juce::AudioProcessorValueTreeState::ParameterLayout createLayout();
    juce::AudioProcessorValueTreeState apvts;

    // UI telemetry (written on the audio thread, read by the editor)
    std::atomic<bool> ledGate { false }, ledAccent { false }, ledSlide { false };
    static constexpr int scopeSize = 1024;
    std::array<float, scopeSize> scope {};
    std::atomic<int> scopeWrite { 0 };

private:
    void pullParams();
    void handleMidi (const juce::MidiMessage& m);

    y3003::AcidVoice voice;
    std::unique_ptr<juce::dsp::Oversampling<float>> oversampler;
    static constexpr int osFactorLog2 = 2; // 4x
    int scopeDecim = 0;
    int maxBlock = 512;

    struct P { std::atomic<float>* ptr = nullptr; float get() const { return ptr->load(); } };
    P tune, wave, cutoff, reso, envMod, decay, accent, volume,
      modsOn, normDecay, accDecay, softAttack, slideTime, filterFM, filterTrack, overdrive,
      subLevel, subOct, sweepSpeed, accentSweep, muffler, bassBoost, resBoost, wideRange,
      accentVel, bendRange;

    JUCE_DECLARE_NON_COPYABLE_WITH_LEAK_DETECTOR (Y3003Processor)
};
