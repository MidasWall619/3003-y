#pragma once
#include <juce_audio_processors/juce_audio_processors.h>
#include <juce_audio_devices/juce_audio_devices.h>
#include <array>
#include <atomic>
#include <mutex>

#include "smpak_engine.hpp"

// Sends MIDI to the cart from its own thread, at exact timestamps, so the audio
// thread never blocks on CoreMIDI/WinMM. Audio thread -> lock-free FIFO -> here.
class MidiSender : private juce::Thread {
public:
    MidiSender() : juce::Thread("smpak MIDI out") {}
    ~MidiSender() override { close(); }

    bool open(const juce::String& identifier);
    void close();
    bool isOpen() const { return connected.load(); }
    juce::String name() const { return portName; }

    // audio thread
    void push(double timeMs, const smpak::MidiMsg& m) {
        if (!connected.load()) return;
        int s1, n1, s2, n2;
        fifo.prepareToWrite(1, s1, n1, s2, n2);
        if (n1 + n2 == 0) { dropped++; return; }
        ring[(size_t) (n1 ? s1 : s2)] = { timeMs, m };
        fifo.finishedWrite(1);
    }
    std::atomic<int> dropped { 0 };

private:
    struct Item { double t; smpak::MidiMsg m; };
    static constexpr int N = 8192;
    juce::AbstractFifo fifo { N };
    std::array<Item, N> ring {};
    std::vector<Item> waiting;
    std::unique_ptr<juce::MidiOutput> out;
    std::mutex outLock;
    std::atomic<bool> connected { false };
    juce::String portName;
    void run() override;
};

class SmpakEngineProcessor : public juce::AudioProcessor {
public:
    SmpakEngineProcessor();
    ~SmpakEngineProcessor() override;

    void prepareToPlay(double sampleRate, int samplesPerBlock) override;
    void releaseResources() override {}
    bool isBusesLayoutSupported(const BusesLayout& layouts) const override;
    void processBlock(juce::AudioBuffer<float>&, juce::MidiBuffer&) override;

    juce::AudioProcessorEditor* createEditor() override;
    bool hasEditor() const override { return true; }
    const juce::String getName() const override { return "smpak Engine"; }
    bool acceptsMidi() const override { return true; }
    bool producesMidi() const override { return true; }
    bool isMidiEffect() const override { return false; }
    double getTailLengthSeconds() const override { return 0.0; }
    int getNumPrograms() override { return 1; }
    int getCurrentProgram() override { return 0; }
    void setCurrentProgram(int) override {}
    const juce::String getProgramName(int) override { return {}; }
    void changeProgramName(int, const juce::String&) override {}
    void getStateInformation(juce::MemoryBlock& destData) override;
    void setStateInformation(const void* data, int sizeInBytes) override;

    // ---- used by the editor (message thread)
    juce::AudioProcessorValueTreeState apvts;
    static juce::AudioProcessorValueTreeState::ParameterLayout createLayout();

    bool loadSession(const juce::File& f, juce::String& error);
    bool loadSessionText(const juce::String& json, const juce::String& label, juce::String& error);
    juce::String sessionLabel() const { return sessionName; }
    juce::StringArray sourceNames() const;
    int sourceVersion() const { return sessionVersion.load(); }

    juce::StringArray midiPorts() const;
    bool openPort(const juce::String& name);
    juce::String portName() const { return sender.isOpen() ? sender.name() : juce::String(); }

    struct Meters {
        std::atomic<float> position { 0 }, loopGain { 0 };
        std::atomic<int> writesPerSec { 0 }, pending { 0 }, voices { 0 }, delay { -1 };
        std::atomic<int> dropped { 0 };
    } meters;
    juce::String engineStatus() const;

private:
    smpak::Engine engine;
    MidiSender sender;
    double sr = 48000;
    juce::String sessionJson, sessionName, savedPort;
    std::atomic<int> sessionVersion { 0 };
    std::vector<std::string> sourceList;            // copy for the UI
    mutable juce::SpinLock sessionLock, statusLock;
    std::unique_ptr<smpak::SessionInfo> pendingSession;
    std::string status;
    uint64_t lastWrites = 0;
    double meterClock = 0;
    void syncParams();

    JUCE_DECLARE_NON_COPYABLE_WITH_LEAK_DETECTOR(SmpakEngineProcessor)
};
