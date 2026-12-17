#include "PluginEditor.h"

using namespace juce;
using namespace y3003::ui;

namespace
{
    constexpr int W = 1000, H = 640;

    const Rectangle<int> titleBand   { 0, 0, W, 50 };
    const Rectangle<int> voiceGroup  { 18, 62, 964, 238 };
    const Rectangle<int> modGroup    { 18, 314, 964, 248 };
    const Rectangle<int> scopeArea   { 744, 92, 218, 112 };
    const Rectangle<int> waveArea    { 744, 216, 218, 28 };
    const Point<int>     ledGate     { 770, 270 }, ledAccent { 850, 270 }, ledSlide { 930, 270 };
    const Rectangle<int> modsArea    { 40, 360, 134, 34 };
    const Rectangle<int> plateArea   { 790, 578, 180, 44 };

    struct SwitchSpec { const char* id; const char* title; StringArray labels; Rectangle<int> area; bool toggle; };
    std::vector<SwitchSpec> switchSpecs()
    {
        return {
            { "sweepspeed", "SWEEP SPEED",  { "SLOW", "NORM", "FAST" }, { 40, 494, 168, 26 }, false },
            { "accsweep",   "ACCENT SWEEP", { "OFF", "STK", "HOT" },    { 232, 494, 168, 26 }, false },
            { "muffler",    "MUFFLER",      { "OFF", "SOFT", "HARD" },  { 424, 494, 168, 26 }, false },
            { "suboct",     "SUB OCTAVE",   { "-1", "-2" },             { 616, 494, 104, 26 }, false },
            { "bassboost",  "BASS",         { "BOOST" },                { 744, 494, 64, 26 },  true },
            { "resboost",   "RES",          { "BOOST" },                { 826, 494, 64, 26 },  true },
            { "widerange",  "RANGE",        { "WIDE" },                 { 908, 494, 56, 26 },  true },
        };
    }

    Image& panelCache() { static Image img; return img; }
}

//==============================================================================
AgedKnob::AgedKnob (uint32 s, bool lg) : seed (s), large (lg)
{
    setSliderStyle (RotaryVerticalDrag);
    setTextBoxStyle (NoTextBox, false, 0, 0);
    setRotaryParameters (MathConstants<float>::pi * 1.25f, MathConstants<float>::pi * 2.75f, true);
    setMouseDragSensitivity (220);
    setVelocityBasedMode (false);
}

void AgedKnob::resized()
{
    const int px = (int) ((float) jmin (getWidth(), getHeight()) * kRenderScale);
    if (px > 4 && img.lighting.getWidth() != px)
        img = makeKnob (px, seed, large);
}

void AgedKnob::paint (Graphics& g)
{
    const auto b = getLocalBounds().toFloat();
    const float s = jmin (b.getWidth(), b.getHeight());
    const auto r = Rectangle<float> (s, s).withCentre (b.getCentre());

    // contact shadow
    ColourGradient sh (Colours::black.withAlpha (0.55f), r.getCentreX(), r.getCentreY() + s * 0.08f,
                       Colours::transparentBlack, r.getCentreX(), r.getCentreY() + s * 0.62f, true);
    g.setGradientFill (sh);
    g.fillEllipse (r.expanded (s * 0.08f).translated (0, s * 0.06f));

    g.setImageResamplingQuality (Graphics::highResamplingQuality);
    g.setOpacity (1.0f);
    g.drawImage (img.lighting, r);

    const float angle = getRotaryParameters().startAngleRadians
                      + (float) valueToProportionOfLength (getValue())
                        * (getRotaryParameters().endAngleRadians - getRotaryParameters().startAngleRadians);
    const float sc = s / (float) img.rotor.getWidth();
    g.drawImageTransformed (img.rotor,
        AffineTransform::translation (-(float) img.rotor.getWidth() * 0.5f, -(float) img.rotor.getHeight() * 0.5f)
            .rotated (angle).scaled (sc).translated (r.getCentreX(), r.getCentreY()));
}

//==============================================================================
GelButton::GelButton (const String& label, uint32 s) : Button (label), seed (s) {}

void GelButton::resized()
{
    const int w = (int) ((float) getWidth() * kRenderScale), h = (int) ((float) getHeight() * kRenderScale);
    if (w < 4 || h < 4) return;
    normal  = makeGel (w, h, seed, false, false);
    lit     = makeGel (w, h, seed, true,  false);
    pressed = makeGel (w, h, seed, getToggleState(), true);
}

void GelButton::paintButton (Graphics& g, bool, bool down)
{
    const auto b = getLocalBounds().toFloat();
    g.setColour (Colours::black.withAlpha (0.3f));
    g.fillRoundedRectangle (b.translated (0, 1.5f), b.getHeight() * 0.5f);
    g.setOpacity (1.0f); // drawImage uses the current colour's alpha
    g.drawImage (down ? pressed : getToggleState() ? lit : normal, b);
    const float fh = jmin (12.0f, b.getHeight() * 0.48f);
    drawEngraved (g, getButtonText(), b.translated (0, 0.5f), panelFont (fh), Justification::centred, 0.8f);
}

//==============================================================================
GelSelector::GelSelector (RangedAudioParameter& p, StringArray labels, uint32 seed, bool singleToggle)
    : param (p), toggle (singleToggle)
{
    for (int i = 0; i < labels.size(); ++i)
    {
        auto* b = buttons.add (new GelButton (labels[i], seed + (uint32) i * 977u));
        b->onClick = [this, i]
        {
            if (toggle) attach->setValueAsCompleteGesture (param.getValue() > 0.5f ? 0.0f : 1.0f);
            else        attach->setValueAsCompleteGesture ((float) i);
        };
        addAndMakeVisible (b);
    }
    attach = std::make_unique<ParameterAttachment> (p, [this] (float v) { update (v); });
    attach->sendInitialUpdate();
}

void GelSelector::update (float v)
{
    for (int i = 0; i < buttons.size(); ++i)
        buttons[i]->setToggleState (toggle ? v > 0.5f : (int) std::round (v) == i, dontSendNotification);
    repaint();
}

void GelSelector::resized()
{
    const int n = buttons.size(), gap = 4;
    const int w = (getWidth() - gap * (n - 1)) / n;
    for (int i = 0; i < n; ++i)
        buttons[i]->setBounds (i * (w + gap), 0, w, getHeight());
}

//==============================================================================
void Scope::paint (Graphics& g)
{
    auto b = getLocalBounds().toFloat();
    // smoked glass, aged
    g.setColour (Colour (0xff0d0f0c));
    g.fillRoundedRectangle (b, 6.0f);
    ColourGradient phos (Colour (0xff1c2418), b.getCentreX(), b.getCentreY(), Colour (0xff070806), b.getX(), b.getY(), true);
    g.setGradientFill (phos);
    g.fillRoundedRectangle (b.reduced (2), 5.0f);

    g.setColour (Colour (0xffb9a36a).withAlpha (0.10f));
    for (int i = 1; i < 8; ++i) g.drawVerticalLine ((int) (b.getX() + b.getWidth() * (float) i / 8.0f), b.getY() + 4, b.getBottom() - 4);
    for (int i = 1; i < 4; ++i) g.drawHorizontalLine ((int) (b.getY() + b.getHeight() * (float) i / 4.0f), b.getX() + 4, b.getRight() - 4);

    // trigger on a rising zero crossing for a steady picture
    constexpr int N = Y3003Processor::scopeSize;
    std::array<float, N> d;
    const int w = proc.scopeWrite.load();
    for (int i = 0; i < N; ++i) d[(size_t) i] = proc.scope[(size_t) ((w + i) % N)];
    const int span = N / 2;
    int start = 0;
    for (int i = 1; i < N - span; ++i)
        if (d[(size_t) i - 1] < 0.0f && d[(size_t) i] >= 0.0f) { start = i; break; }

    Path p;
    const auto inner = b.reduced (6);
    for (int i = 0; i < span; ++i)
    {
        const float x = inner.getX() + inner.getWidth() * (float) i / (float) (span - 1);
        const float y = inner.getCentreY() - jlimit (-1.0f, 1.0f, d[(size_t) (start + i)] * 1.6f) * inner.getHeight() * 0.48f;
        i == 0 ? p.startNewSubPath (x, y) : p.lineTo (x, y);
    }
    g.setColour (Colour (0xffffc977).withAlpha (0.25f));
    g.strokePath (p, PathStrokeType (4.0f));
    g.setColour (Colour (0xffffe2a8));
    g.strokePath (p, PathStrokeType (1.3f));

    // glare + a crack's worth of grime
    ColourGradient glare (Colours::white.withAlpha (0.13f), b.getX(), b.getY(), Colours::transparentWhite, b.getX(), b.getCentreY(), false);
    g.setGradientFill (glare);
    g.fillRoundedRectangle (b.reduced (3).withHeight (b.getHeight() * 0.45f), 5.0f);
}

//==============================================================================
ChromeLookAndFeel::ChromeLookAndFeel()
{
    setColour (BubbleComponent::backgroundColourId, Colour (0xffdcdcd6));
    setColour (BubbleComponent::outlineColourId, Colour (0xff4a4540));
    setColour (TooltipWindow::textColourId, Colour (0xff1b1712));
}

Font ChromeLookAndFeel::getSliderPopupFont (Slider&) { return panelFont (13.0f); }

void ChromeLookAndFeel::drawBubble (Graphics& g, BubbleComponent&, const Point<float>&, const Rectangle<float>& body)
{
    ColourGradient gr (Colour (0xfff2f2ee), 0, body.getY(), Colour (0xffa8a49c), 0, body.getBottom(), false);
    g.setGradientFill (gr);
    g.fillRoundedRectangle (body, body.getHeight() * 0.5f);
    g.setColour (Colour (0xff3d3833));
    g.drawRoundedRectangle (body, body.getHeight() * 0.5f, 1.0f);
}

//==============================================================================
// The panel is baked once: chrome + insets + hardware, then 50 years of wear,
// then the legends (silk-screen survives better than the plating around it).
// The result is cached in memory and on disk, so only the very first open pays.
Image Y3003Editor::bakePanel (const std::vector<KnobSpec>& specs)
{
    const float S = kRenderScale;
    const auto cacheFile = File::getSpecialLocation (File::tempDirectory).getChildFile ("y3003_panel_v4.png");
    if (cacheFile.existsAsFile())
    {
        auto cached = ImageFileFormat::loadFrom (cacheFile);
        if (cached.getWidth() == (int) (W * S) && cached.getHeight() == (int) (H * S))
            return cached;
    }

    Image img (Image::ARGB, (int) (W * S), (int) (H * S), true);
    paintBrushedChrome (img, img.getBounds(), 0x5eed);
    {
        Image::BitmapData bd (img, Image::BitmapData::readWrite);
        for (int y = 0; y < (int) ((float) titleBand.getBottom() * S); ++y)
            for (int x = 0; x < bd.width; ++x)
                bd.setPixelColour (x, y, bd.getPixelColour (x, y).darker (0.12f));
    }

    {
        Graphics g (img);
        g.addTransform (AffineTransform::scale (S));

        g.setColour (Colours::black.withAlpha (0.45f));
        g.drawHorizontalLine (titleBand.getBottom() - 1, 0, (float) W);
        g.setColour (Colours::white.withAlpha (0.6f));
        g.drawHorizontalLine (titleBand.getBottom(), 0, (float) W);

        // decorative window buttons: three dead chrome gel beads
        const Colour tint[] = { Colour (0xff8a5a4a), Colour (0xff8a7a4a), Colour (0xff5f7a52) };
        for (int i = 0; i < 3; ++i)
        {
            const Rectangle<float> r (16.0f + (float) i * 22.0f, 17.0f, 15.0f, 15.0f);
            ColourGradient bead (tint[i].brighter (0.5f), r.getCentreX(), r.getBottom(), tint[i].darker (0.8f), r.getCentreX(), r.getY(), false);
            g.setGradientFill (bead); g.fillEllipse (r);
            g.setColour (Colours::black.withAlpha (0.55f)); g.drawEllipse (r, 0.8f);
            g.setColour (Colours::white.withAlpha (0.7f)); g.fillEllipse (r.getX() + 3.5f, r.getY() + 1.5f, 8.0f, 4.5f);
        }

        paintPinstripeChrome (g, voiceGroup.toFloat(), 1.0f);
        paintPinstripeChrome (g, modGroup.toFloat(), 1.0f);

        for (auto& k : specs)
        {
            const auto c = k.centre.toFloat();
            const float r = (float) k.size * 0.5f + 5.0f;
            ColourGradient well (Colours::black.withAlpha (0.42f), c.x, c.y - r, Colours::white.withAlpha (0.5f), c.x, c.y + r, false);
            g.setGradientFill (well);
            g.fillEllipse (c.x - r, c.y - r, r * 2, r * 2);
        }

        const auto sr = scopeArea.toFloat().expanded (5);
        ColourGradient bz (Colour (0xff5a5650), sr.getX(), sr.getY(), Colour (0xffe8e6e0), sr.getX(), sr.getBottom(), false);
        g.setGradientFill (bz);
        g.fillRoundedRectangle (sr, 9.0f);

        const auto pr = plateArea.toFloat();
        ColourGradient pg (Colour (0xffcfcbc2), pr.getX(), pr.getY(), Colour (0xff8d877d), pr.getRight(), pr.getBottom(), false);
        g.setGradientFill (pg);
        g.fillRoundedRectangle (pr, 4.0f);
        g.setColour (Colours::black.withAlpha (0.5f));
        g.drawRoundedRectangle (pr, 4.0f, 1.0f);
        for (auto pt : { pr.getTopLeft() + Point<float> (7, 7), pr.getTopRight() + Point<float> (-7, 7),
                         pr.getBottomLeft() + Point<float> (7, -7), pr.getBottomRight() + Point<float> (-7, -7) })
        {
            g.setColour (Colour (0xff4b443b)); g.fillEllipse (pt.x - 3, pt.y - 3, 6, 6);
            g.setColour (Colours::white.withAlpha (0.6f)); g.fillEllipse (pt.x - 2, pt.y - 2.2f, 2.5f, 2.0f);
        }
    }

    ageInPlace (img, 0x0decade5, { 1.0f, 1.0f, 1.0f, 1.0f, S, true });

    // legends
    Graphics g (img);
    g.addTransform (AffineTransform::scale (S));
    drawEngraved (g, "3003-y", Rectangle<float> (0, 4, (float) W, 30), panelFont (27.0f), Justification::centred, 1.2f);
    drawEngraved (g, "TRANSISTOR ACID VOICE", Rectangle<float> (0, 31, (float) W, 14), panelFont (10.5f), Justification::centred, 0.8f);

    for (auto [area, title, sub, subX] : { std::tuple { voiceGroup, "VOICE", "factory circuit", 56.0f },
                                           std::tuple { modGroup, "HOT-ROD", "community circuit mods", 76.0f } })
    {
        const auto t = area.toFloat().reduced (16, 9).withHeight (16);
        drawEngraved (g, title, t, panelFont (13.0f), Justification::centredLeft);
        drawEngraved (g, sub, t.withTrimmedLeft (subX), panelFont (10.0f, false), Justification::centredLeft, 0.7f);
    }

    for (auto& k : specs)
    {
        const auto c = k.centre.toFloat();
        const float r = (float) k.size * 0.5f + 5.0f;
        for (int i = 0; i <= 10; ++i)
        {
            const float a = MathConstants<float>::pi * (1.25f + 1.5f * (float) i / 10.0f) - MathConstants<float>::halfPi;
            const float r0 = r + 3.0f, r1 = r + (i % 5 == 0 ? 9.0f : 6.0f);
            g.setColour (Colour (0xff1e1a15).withAlpha (0.75f));
            g.drawLine (c.x + std::cos (a) * r0, c.y + std::sin (a) * r0, c.x + std::cos (a) * r1, c.y + std::sin (a) * r1, 1.3f);
        }
        const bool footer = k.size < 50;
        const auto lab = footer ? Rectangle<float> (c.x + r + 12.0f, c.y - 8.0f, 120.0f, 16.0f)
                                : Rectangle<float> (c.x - 60.0f, c.y + r + 9.0f, 120.0f, 16.0f);
        drawEngraved (g, k.label, lab, panelFont (k.size > 70 ? 12.0f : 10.5f), footer ? Justification::centredLeft : Justification::centred);
    }

    for (auto& s : switchSpecs())
        drawEngraved (g, s.title, s.area.toFloat().translated (0, -19).withHeight (14).expanded (10, 0), panelFont (10.0f), Justification::centred);
    for (auto [p, t] : { std::pair { ledGate, "GATE" }, std::pair { ledAccent, "ACCENT" }, std::pair { ledSlide, "SLIDE" } })
        drawEngraved (g, t, Rectangle<float> ((float) p.x - 40.0f, (float) p.y + 12.0f, 80.0f, 14.0f), panelFont (10.0f), Justification::centred);
    drawEngraved (g, "OUTPUT", scopeArea.toFloat().translated (0, -21).withHeight (14), panelFont (10.0f), Justification::centredLeft);
    drawEngraved (g, "VELOCITY AT OR ABOVE ACC VEL PLAYS AN ACCENT   /   OVERLAPPING NOTES SLIDE",
                  Rectangle<float> (330, 592, 440, 16), panelFont (9.5f, false), Justification::centredLeft, 0.7f);
    const auto pr = plateArea.toFloat();
    drawEngraved (g, "MODEL 3003-y", pr.withTrimmedTop (6).withHeight (16), panelFont (11.0f), Justification::centred);
    drawEngraved (g, "SER. 04471   MADE 1976", pr.withTrimmedTop (22).withHeight (14), panelFont (9.0f, false), Justification::centred, 0.6f);

    if (auto os = cacheFile.createOutputStream())
    {
        os->setPosition (0); os->truncate();
        PNGImageFormat().writeImageToStream (img, *os);
    }
    return img;
}

//==============================================================================
Y3003Editor::Y3003Editor (Y3003Processor& p)
    : AudioProcessorEditor (p), proc (p), scope (p)
{
    setLookAndFeel (&lnf);

    knobSpecs = {
        { "tune",   "TUNE",      { 72, 172 }, 82 },  { "cutoff", "CUTOFF",   { 172, 172 }, 82 },
        { "reso",   "RESONANCE", { 272, 172 }, 82 }, { "envmod", "ENV MOD",  { 372, 172 }, 82 },
        { "decay",  "DECAY",     { 472, 172 }, 82 }, { "accent", "ACCENT",   { 572, 172 }, 82 },
        { "volume", "VOLUME",    { 672, 172 }, 82 },
        { "normdecay",   "NORM DECAY", { 240, 384 }, 56 }, { "accdecay",  "ACC DECAY",  { 332, 384 }, 56 },
        { "softattack",  "SOFT ATTACK",{ 424, 384 }, 56 }, { "slidetime", "SLIDE TIME", { 516, 384 }, 56 },
        { "filterfm",    "FILTER FM",  { 608, 384 }, 56 }, { "filtertrack","FILTER TRACK",{ 700, 384 }, 56 },
        { "overdrive",   "OVERDRIVE",  { 792, 384 }, 56 }, { "sublevel",  "SUB OSC",    { 884, 384 }, 56 },
        { "accentvel",   "ACC VEL",    { 52, 600 }, 40 },  { "bendrange", "BEND",       { 182, 600 }, 40 },
    };

    if (! panelCache().isValid())
        panelCache() = bakePanel (knobSpecs);
    panel = panelCache();

    uint32 seed = 1000;
    for (auto& k : knobSpecs)
    {
        auto* kn = knobs.add (new AgedKnob (seed += 7919, k.size > 70));
        kn->setPopupDisplayEnabled (true, true, this);
        addAndMakeVisible (kn);
        knobAttach.add (new AudioProcessorValueTreeState::SliderAttachment (proc.apvts, k.id, *kn));
        if (auto* prm = proc.apvts.getParameter (k.id))
            kn->setDoubleClickReturnValue (true, prm->convertFrom0to1 (prm->getDefaultValue()));
    }

    auto addSel = [&] (const char* id, StringArray labels, bool toggle)
    {
        auto* s = selectors.add (new GelSelector (*proc.apvts.getParameter (id), labels, seed += 104729, toggle));
        addAndMakeVisible (s);
    };
    addSel ("wave", { "SAW", "SQUARE" }, false);
    addSel ("mods", { "MODS ON" }, true);
    for (auto& s : switchSpecs()) addSel (s.id, s.labels, s.toggle);

    addAndMakeVisible (scope);
    setSize (W, H);
    startTimerHz (30);
}

Y3003Editor::~Y3003Editor() { setLookAndFeel (nullptr); }

void Y3003Editor::resized()
{
    for (size_t i = 0; i < knobSpecs.size(); ++i)
    {
        const auto& k = knobSpecs[i];
        knobs[(int) i]->setBounds (Rectangle<int> (k.size, k.size).withCentre (k.centre));
    }
    selectors[0]->setBounds (waveArea);
    selectors[1]->setBounds (modsArea);
    const auto specs = switchSpecs();
    for (size_t i = 0; i < specs.size(); ++i)
        selectors[(int) i + 2]->setBounds (specs[i].area);
    scope.setBounds (scopeArea);
}

void Y3003Editor::paint (Graphics& g)
{
    g.setOpacity (1.0f);
    g.drawImage (panel, getLocalBounds().toFloat());
}

void Y3003Editor::paintOverChildren (Graphics& g)
{
    drawJewel (g, Rectangle<float> (18, 18).withCentre (ledGate.toFloat()),   Colour (0xffff3a1e), gate);
    drawJewel (g, Rectangle<float> (18, 18).withCentre (ledAccent.toFloat()), Colour (0xffffa21c), accent);
    drawJewel (g, Rectangle<float> (18, 18).withCentre (ledSlide.toFloat()),  Colour (0xff9bff4a), slide);
    drawJewel (g, Rectangle<float> (16, 16).withCentre (Point<float> ((float) modsArea.getRight() + 18.0f, (float) modsArea.getCentreY())),
               Colour (0xffffa21c), modsLit);
}

void Y3003Editor::timerCallback()
{
    const bool gNow = proc.ledGate.load(), aNow = proc.ledAccent.load(), sNow = proc.ledSlide.load();
    const bool mNow = proc.apvts.getRawParameterValue ("mods")->load() > 0.5f;
    if (gNow != gate || aNow != accent || sNow != slide || mNow != modsLit)
    {
        gate = gNow; accent = aNow; slide = sNow; modsLit = mNow;
        repaint (Rectangle<int> (730, 250, 240, 40));
        repaint (modsArea.withWidth (modsArea.getWidth() + 40));
    }
    scope.repaint();
}
