// Procedural "aged chrome" rendering: brushed / mirror chrome surfaces in the
// spirit of early-2000s desktop UI (brushed metal, pinstripes, gel buttons),
// then fifty years of neglect: tarnish, heat tint, pitting, rust blooms with
// drip stains, scratches and edge grime. Everything is generated in code from
// a seed, so each control wears differently and nothing ships as a bitmap.

#pragma once
#include <juce_gui_basics/juce_gui_basics.h>

namespace y3003::ui
{

struct Wear
{
    float rust    = 1.0f;  // amount of rust blooms
    float pits    = 1.0f;  // pitting density
    float tarnish = 1.0f;  // brown/blue tarnish film
    float scratch = 1.0f;
    float scale   = 1.0f;  // feature scale (pixels of the target image per unit)
    bool  solid   = false; // fully opaque surface: edges = image border (fast path)
    float edgeReach = 14.0f; // how far edge grime/rust creeps in (feature units)
};

// Blends wear into an image that already holds a chrome surface.
// Only pixels with alpha > 0 are touched (the alpha acts as a mask).
void ageInPlace (juce::Image& img, juce::uint32 seed, Wear w);

// Writes ONLY the wear (rust, pits, tarnish film) into a transparent ARGB image,
// using `mask` for coverage. Used for parts that rotate over static lighting.
juce::Image wearOverlay (const juce::Image& mask, juce::uint32 seed, Wear w);

// Raw chrome surfaces (unaged)
void paintBrushedChrome (juce::Image& img, juce::Rectangle<int> area, juce::uint32 seed, float brightness = 1.0f);
void paintPinstripeChrome (juce::Graphics& g, juce::Rectangle<float> area, float scale);

// Text pressed into the metal
void drawEngraved (juce::Graphics& g, const juce::String& text, juce::Rectangle<float> area,
                   const juce::Font& font, juce::Justification just, float depth = 1.0f);

juce::Font panelFont (float height, bool bold = true);

// Knob: static lighting image + rotating overlay (pointer, knurl, rust)
struct KnobImages { juce::Image lighting, rotor; };
KnobImages makeKnob (int pixelSize, juce::uint32 seed, bool large);

// Aqua-style gel capsule in chrome. lit = backlit "on" state.
juce::Image makeGel (int w, int h, juce::uint32 seed, bool lit, bool pressed);

// Glass jewel LED in a chrome bezel, drawn live.
void drawJewel (juce::Graphics& g, juce::Rectangle<float> r, juce::Colour lamp, bool on);

} // namespace y3003::ui
