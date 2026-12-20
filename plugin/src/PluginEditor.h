#pragma once
#include <juce_audio_utils/juce_audio_utils.h>

#include "PluginProcessor.h"

class SmpakLook : public juce::LookAndFeel_V4 {
public:
    SmpakLook();
    void drawRotarySlider(juce::Graphics&, int x, int y, int w, int h, float pos, float start, float end,
                          juce::Slider&) override;
    void drawToggleButton(juce::Graphics&, juce::ToggleButton&, bool highlighted, bool down) override;
};

// A labelled knob bound to a parameter.
struct Knob : juce::Component {
    Knob(juce::AudioProcessorValueTreeState& s, const juce::String& id, const juce::String& label);
    void resized() override;
    juce::Slider slider { juce::Slider::RotaryHorizontalVerticalDrag, juce::Slider::TextBoxBelow };
    juce::Label label;
    std::unique_ptr<juce::AudioProcessorValueTreeState::SliderAttachment> att;
};

struct Toggle : juce::Component {
    Toggle(juce::AudioProcessorValueTreeState& s, const juce::String& id, const juce::String& text);
    void resized() override { button.setBounds(getLocalBounds()); }
    juce::ToggleButton button;
    std::unique_ptr<juce::AudioProcessorValueTreeState::ButtonAttachment> att;
};

struct Choice : juce::Component {
    Choice(juce::AudioProcessorValueTreeState& s, const juce::String& id, const juce::String& text);
    void resized() override;
    juce::ComboBox box;
    juce::Label label;
    std::unique_ptr<juce::AudioProcessorValueTreeState::ComboBoxAttachment> att;
};

class PositionBar : public juce::Component {
public:
    explicit PositionBar(juce::AudioProcessorValueTreeState& s);
    void paint(juce::Graphics&) override;
    void mouseDown(const juce::MouseEvent& e) override { set(e); }
    void mouseDrag(const juce::MouseEvent& e) override { set(e); }
    void mouseUp(const juce::MouseEvent&) override { param->endChangeGesture(); dragging = false; }
    float live = 0;
    int grains = 0;
private:
    juce::RangedAudioParameter* param;
    bool dragging = false;
    void set(const juce::MouseEvent& e);
};

class SmpakEngineEditor : public juce::AudioProcessorEditor, private juce::Timer {
public:
    explicit SmpakEngineEditor(SmpakEngineProcessor&);
    ~SmpakEngineEditor() override;
    void paint(juce::Graphics&) override;
    void resized() override;
    void refreshNow() { timerCallback(); }   // used by the snapshot tool

private:
    SmpakEngineProcessor& proc;
    SmpakLook look;
    juce::AudioProcessorValueTreeState& s;

    juce::Label title, portLabel, sessionLabel, status, meters;
    juce::ComboBox port, source;
    juce::TextButton refresh { "Rescan" }, loadSession { "Load session..." };
    std::unique_ptr<juce::FileChooser> chooser;

    Toggle engineOn, echoOn, freeze, corrode, scream, hostOut, maskMsb, forceFlg;
    Choice scanMode, firPreset;
    Knob speed, spray, voices;
    juce::Slider channel { juce::Slider::IncDecButtons, juce::Slider::TextBoxLeft }, rate { juce::Slider::LinearBar, juce::Slider::TextBoxLeft };
    juce::Label channelLabel, cartLabel;
    std::unique_ptr<juce::AudioProcessorValueTreeState::SliderAttachment> channelAtt, rateAtt;
    PositionBar position;
    Knob volume, pan, bend, attack, decay, sl, sr;
    Knob delay, feedback, wet, tone, res, glitch;

    int seenVersion = -1;
    bool wasConnected = false;
    int connectedWidth() const;
    juce::Rectangle<int> scanArea, voiceArea, echoArea, cartArea;

    void timerCallback() override;
    void refreshPorts();
    void refreshSources();
    void layoutRow(juce::Rectangle<int> r, std::initializer_list<juce::Component*> items);

    JUCE_DECLARE_NON_COPYABLE_WITH_LEAK_DETECTOR(SmpakEngineEditor)
};
