#pragma once
#include "PluginProcessor.h"
#include "ui/AgedChrome.h"

namespace y3003::ui
{
constexpr float kRenderScale = 2.0f; // textures are baked at 2x for Retina

class AgedKnob : public juce::Slider
{
public:
    AgedKnob (juce::uint32 seed, bool large);
    void paint (juce::Graphics&) override;
    void resized() override;
private:
    juce::uint32 seed; bool large; KnobImages img;
};

class GelButton : public juce::Button
{
public:
    GelButton (const juce::String& text, juce::uint32 seed);
    void paintButton (juce::Graphics&, bool highlighted, bool down) override;
    void resized() override;
private:
    juce::uint32 seed;
    juce::Image normal, lit, pressed;
};

// N gel segments bound to a choice (or bool) parameter
class GelSelector : public juce::Component
{
public:
    GelSelector (juce::RangedAudioParameter& p, juce::StringArray labels, juce::uint32 seed, bool singleToggle = false);
    void resized() override;
private:
    void update (float v);
    juce::RangedAudioParameter& param;
    juce::OwnedArray<GelButton> buttons;
    std::unique_ptr<juce::ParameterAttachment> attach;
    bool toggle;
};

class Scope : public juce::Component
{
public:
    explicit Scope (Y3003Processor& p) : proc (p) {}
    void paint (juce::Graphics&) override;
private:
    Y3003Processor& proc;
};

class ChromeLookAndFeel : public juce::LookAndFeel_V4
{
public:
    ChromeLookAndFeel();
    juce::Font getSliderPopupFont (juce::Slider&) override;
    void drawBubble (juce::Graphics&, juce::BubbleComponent&, const juce::Point<float>&, const juce::Rectangle<float>&) override;
};
} // namespace y3003::ui

class Y3003Editor : public juce::AudioProcessorEditor, private juce::Timer
{
public:
    explicit Y3003Editor (Y3003Processor&);
    ~Y3003Editor() override;
    void paint (juce::Graphics&) override;
    void paintOverChildren (juce::Graphics&) override;
    void resized() override;

private:
    void timerCallback() override;

    struct KnobSpec { const char* id; const char* label; juce::Point<int> centre; int size; };
    static juce::Image bakePanel (const std::vector<KnobSpec>& knobs);

    Y3003Processor& proc;
    y3003::ui::ChromeLookAndFeel lnf;
    std::vector<KnobSpec> knobSpecs;
    juce::OwnedArray<y3003::ui::AgedKnob> knobs;
    juce::OwnedArray<juce::AudioProcessorValueTreeState::SliderAttachment> knobAttach;
    juce::OwnedArray<y3003::ui::GelSelector> selectors;
    y3003::ui::Scope scope;
    juce::Image panel;
    bool gate = false, accent = false, slide = false, modsLit = false;

    JUCE_DECLARE_NON_COPYABLE_WITH_LEAK_DETECTOR (Y3003Editor)
};
