#include "PluginEditor.h"

namespace col {
const juce::Colour bg { 0xff16151c }, panel { 0xff1f1d27 }, panel2 { 0xff2a2734 }, border { 0xff3a3647 };
const juce::Colour text { 0xffe9e6f2 }, dim { 0xff9893a8 }, accent { 0xff8b7fd1 };
const juce::Colour red { 0xffe0475b }, yellow { 0xfff2c14e }, blue { 0xff4f8fe8 }, green { 0xff47b881 };
}

// ===================================================================== look
SmpakLook::SmpakLook() {
    setColour(juce::ResizableWindow::backgroundColourId, col::bg);
    setColour(juce::Label::textColourId, col::text);
    setColour(juce::Slider::textBoxTextColourId, col::text);
    setColour(juce::Slider::textBoxOutlineColourId, juce::Colours::transparentBlack);
    setColour(juce::Slider::rotarySliderFillColourId, col::accent);
    setColour(juce::Slider::rotarySliderOutlineColourId, col::panel2);
    setColour(juce::ComboBox::backgroundColourId, col::panel2);
    setColour(juce::ComboBox::outlineColourId, col::border);
    setColour(juce::ComboBox::textColourId, col::text);
    setColour(juce::ComboBox::arrowColourId, col::dim);
    setColour(juce::PopupMenu::backgroundColourId, col::panel2);
    setColour(juce::PopupMenu::highlightedBackgroundColourId, col::accent);
    setColour(juce::TextButton::buttonColourId, col::panel2);
    setColour(juce::TextButton::textColourOffId, col::text);
    setColour(juce::ToggleButton::textColourId, col::text);
}

void SmpakLook::drawRotarySlider(juce::Graphics& g, int x, int y, int w, int h, float pos, float start, float end,
                                 juce::Slider& sl) {
    auto r = juce::Rectangle<float>((float) x, (float) y, (float) w, (float) h).reduced(4);
    float size = juce::jmin(r.getWidth(), r.getHeight());
    auto c = r.withSizeKeepingCentre(size, size);
    float angle = start + pos * (end - start);
    juce::Path track, fill;
    track.addCentredArc(c.getCentreX(), c.getCentreY(), size / 2 - 3, size / 2 - 3, 0, start, end, true);
    g.setColour(col::panel2);
    g.strokePath(track, juce::PathStrokeType(5, juce::PathStrokeType::curved, juce::PathStrokeType::rounded));
    // bipolar parameters fill from the centre
    bool bipolar = sl.getMinimum() < 0 && sl.getMaximum() > 0;
    float from = bipolar ? start + (end - start) * (float) sl.valueToProportionOfLength(0) : start;
    fill.addCentredArc(c.getCentreX(), c.getCentreY(), size / 2 - 3, size / 2 - 3, 0, juce::jmin(from, angle),
                       juce::jmax(from, angle), true);
    g.setColour(sl.isEnabled() ? col::accent : col::dim);
    g.strokePath(fill, juce::PathStrokeType(5, juce::PathStrokeType::curved, juce::PathStrokeType::rounded));
    juce::Point<float> tip(c.getCentreX() + (size / 2 - 10) * std::sin(angle), c.getCentreY() - (size / 2 - 10) * std::cos(angle));
    g.setColour(col::text);
    g.drawLine(c.getCentreX(), c.getCentreY(), tip.x, tip.y, 2.0f);
}

void SmpakLook::drawToggleButton(juce::Graphics& g, juce::ToggleButton& b, bool highlighted, bool) {
    auto r = b.getLocalBounds().toFloat().reduced(1);
    bool on = b.getToggleState();
    g.setColour(on ? col::accent : col::panel2);
    g.fillRoundedRectangle(r, 6);
    g.setColour(highlighted ? col::accent : col::border);
    g.drawRoundedRectangle(r, 6, 1);
    g.setColour(on ? juce::Colours::white : col::text);
    g.setFont(juce::Font(juce::FontOptions(13.0f, on ? juce::Font::bold : juce::Font::plain)));
    g.drawText(b.getButtonText(), r, juce::Justification::centred);
}

// ===================================================================== widgets
Knob::Knob(juce::AudioProcessorValueTreeState& s, const juce::String& id, const juce::String& text) {
    slider.setTextBoxStyle(juce::Slider::TextBoxBelow, false, 80, 16);
    label.setText(text, juce::dontSendNotification);
    label.setJustificationType(juce::Justification::centred);
    label.setColour(juce::Label::textColourId, col::dim);
    label.setFont(juce::Font(juce::FontOptions(12.0f)));
    addAndMakeVisible(slider);
    addAndMakeVisible(label);
    att = std::make_unique<juce::AudioProcessorValueTreeState::SliderAttachment>(s, id, slider);
}

void Knob::resized() {
    auto r = getLocalBounds();
    label.setBounds(r.removeFromTop(16));
    slider.setBounds(r);
}

Toggle::Toggle(juce::AudioProcessorValueTreeState& s, const juce::String& id, const juce::String& text) {
    button.setButtonText(text);
    addAndMakeVisible(button);
    att = std::make_unique<juce::AudioProcessorValueTreeState::ButtonAttachment>(s, id, button);
}

Choice::Choice(juce::AudioProcessorValueTreeState& s, const juce::String& id, const juce::String& text) {
    if (auto* p = dynamic_cast<juce::AudioParameterChoice*>(s.getParameter(id))) box.addItemList(p->choices, 1);
    label.setText(text, juce::dontSendNotification);
    label.setColour(juce::Label::textColourId, col::dim);
    label.setFont(juce::Font(juce::FontOptions(12.0f)));
    addAndMakeVisible(box);
    addAndMakeVisible(label);
    att = std::make_unique<juce::AudioProcessorValueTreeState::ComboBoxAttachment>(s, id, box);
}

void Choice::resized() {
    auto r = getLocalBounds();
    label.setBounds(r.removeFromTop(16));
    box.setBounds(r.removeFromTop(26));
}

PositionBar::PositionBar(juce::AudioProcessorValueTreeState& s) : param(s.getParameter("position")) {}

void PositionBar::set(const juce::MouseEvent& e) {
    if (!dragging) { param->beginChangeGesture(); dragging = true; }
    param->setValueNotifyingHost(juce::jlimit(0.0f, 1.0f, (float) e.x / (float) getWidth()));
}

void PositionBar::paint(juce::Graphics& g) {
    auto r = getLocalBounds().toFloat();
    g.setColour(col::panel2);
    g.fillRoundedRectangle(r, 6);
    if (grains > 1) {   // one tick per grain
        g.setColour(col::border);
        for (int i = 1; i < grains; i++) {
            float x = r.getX() + r.getWidth() * (float) i / (float) grains;
            g.drawVerticalLine((int) x, r.getY() + 4, r.getBottom() - 4);
        }
    }
    float knob = param->getValue();
    g.setColour(col::accent.withAlpha(0.35f));
    g.fillRoundedRectangle(r.withWidth(juce::jmax(6.0f, r.getWidth() * knob)), 6);
    g.setColour(col::yellow);   // where the voice actually is right now
    float lx = r.getX() + r.getWidth() * juce::jlimit(0.0f, 1.0f, live);
    g.fillRect(juce::Rectangle<float>(lx - 1.5f, r.getY(), 3, r.getHeight()));
    g.setColour(col::text);
    g.setFont(juce::Font(juce::FontOptions(12.0f)));
    g.drawText("Position " + juce::String(int(knob * 100)) + "%", r.reduced(8, 0), juce::Justification::centredLeft);
}

// ===================================================================== editor
SmpakEngineEditor::SmpakEngineEditor(SmpakEngineProcessor& p)
    : AudioProcessorEditor(&p), proc(p), s(p.apvts),
      engineOn(s, "engine", "Engine voices"), echoOn(s, "echo", "Echo"), freeze(s, "freeze", "Freeze"),
      corrode(s, "corrode", "Corrode"), scream(s, "scream", "Let it scream"), hostOut(s, "hostout", "MIDI to host"),
      maskMsb(s, "msb", "Voice mask in MSB"), forceFlg(s, "flg", "Force echo writes"),
      scanMode(s, "scan", "Scan"), firPreset(s, "fir", "Filter in the loop"),
      speed(s, "speed", "Speed"), spray(s, "spray", "Spray"), voices(s, "voices", "Voices"),
      position(s),
      volume(s, "volume", "Volume"), pan(s, "pan", "Pan"), bend(s, "bend", "Bend"), attack(s, "attack", "Attack"),
      decay(s, "decay", "Decay"), sl(s, "sl", "Sustain"), sr(s, "sr", "Sus. time"),
      delay(s, "delay", "Delay"), feedback(s, "feedback", "Feedback"), wet(s, "wet", "Level"), tone(s, "tone", "Tone"),
      res(s, "res", "Resonance"), glitch(s, "glitch", "Glitch") {
    setLookAndFeel(&look);
    title.setText("smpak Engine", juce::dontSendNotification);
    title.setFont(juce::Font(juce::FontOptions(20.0f, juce::Font::bold)));
    portLabel.setText("Cart", juce::dontSendNotification);
    portLabel.setColour(juce::Label::textColourId, col::dim);
    sessionLabel.setColour(juce::Label::textColourId, col::dim);
    status.setColour(juce::Label::textColourId, col::yellow);
    meters.setColour(juce::Label::textColourId, col::dim);
    meters.setFont(juce::Font(juce::FontOptions(12.0f)));
    for (juce::Component* c : std::initializer_list<juce::Component*> {
             &title, &portLabel, &port, &refresh, &loadSession, &sessionLabel, &source, &status, &meters,
             &engineOn, &echoOn, &freeze, &corrode, &scream, &hostOut, &maskMsb, &forceFlg, &scanMode, &firPreset,
             &speed, &spray, &voices, &channel, &channelLabel, &cartLabel, &rate, &position, &volume, &pan, &bend, &attack, &decay, &sl, &sr, &delay, &feedback, &wet, &tone,
             &res, &glitch })
        addAndMakeVisible(c);

    channelAtt = std::make_unique<juce::AudioProcessorValueTreeState::SliderAttachment>(s, "channel", channel);
    rateAtt = std::make_unique<juce::AudioProcessorValueTreeState::SliderAttachment>(s, "rate", rate);
    channel.setTextBoxStyle(juce::Slider::TextBoxLeft, false, 40, 24);
    rate.setTextBoxStyle(juce::Slider::TextBoxLeft, false, 0, 0);
    rate.setColour(juce::Slider::trackColourId, col::accent.withAlpha(0.45f));
    rate.setTooltip("Upper limit for register writes per second (the cart manages about 1500)");
    channelLabel.setText("Basic channel", juce::dontSendNotification);
    channelLabel.setColour(juce::Label::textColourId, col::dim);
    channelLabel.setFont(juce::Font(juce::FontOptions(12.0f)));
    cartLabel.setText("CART  (from smpak's Hardware check)", juce::dontSendNotification);
    cartLabel.setColour(juce::Label::textColourId, col::dim);
    cartLabel.setFont(juce::Font(juce::FontOptions(11.0f, juce::Font::bold)));
    maskMsb.button.setTooltip("Which NRPN#4 byte carries the voice mask. The Hardware check in smpak tells you.");
    forceFlg.button.setTooltip("Switch the cart's echo writes on when echo starts (needed if the echo stays silent).");
    port.setTextWhenNothingSelected("choose the cart's MIDI port");
    port.onChange = [this] {
        auto name = port.getText();
        if (name.isEmpty() || name == proc.portName()) return;
        status.setText(proc.openPort(name) ? juce::String() : "Couldn't open " + name, juce::dontSendNotification);
    };
    refresh.onClick = [this] { refreshPorts(); };
    loadSession.onClick = [this] {
        chooser = std::make_unique<juce::FileChooser>("Load the smpak session that is on the cart", juce::File(), "*.json");
        chooser->launchAsync(juce::FileBrowserComponent::openMode | juce::FileBrowserComponent::canSelectFiles,
                             [this](const juce::FileChooser& fc) {
                                 auto f = fc.getResult();
                                 if (f == juce::File()) return;
                                 juce::String err;
                                 status.setText(proc.loadSession(f, err) ? juce::String() : "Session: " + err,
                                                juce::dontSendNotification);
                             });
    };
    source.setTextWhenNothingSelected("load a session to pick a source");
    source.onChange = [this] {
        int i = source.getSelectedItemIndex();
        if (i < 0) return;
        auto* p = s.getParameter("source");
        p->beginChangeGesture();
        p->setValueNotifyingHost(p->convertTo0to1((float) i));
        p->endChangeGesture();
    };
    freeze.button.setColour(juce::ToggleButton::tickColourId, col::blue);
    corrode.button.setTooltip("Aims the echo buffer inside the sample being played: it rewrites itself as it plays. "
                              "Re-upload the session in smpak to restore it.");
    scream.button.setTooltip("Allow feedback loops that grow instead of decaying. Loud.");

    refreshPorts();
    setSize(980, 600);
    setResizable(true, true);
    setResizeLimits(860, 560, 1600, 1000);
    startTimerHz(20);
}

SmpakEngineEditor::~SmpakEngineEditor() { setLookAndFeel(nullptr); }

void SmpakEngineEditor::refreshPorts() {
    port.clear(juce::dontSendNotification);
    auto ports = proc.midiPorts();
    port.addItemList(ports, 1);
    auto cur = proc.portName();
    if (cur.isNotEmpty()) port.setText(cur, juce::dontSendNotification);
}

void SmpakEngineEditor::refreshSources() {
    source.clear(juce::dontSendNotification);
    auto names = proc.sourceNames();
    source.addItemList(names, 1);
    int cur = (int) s.getRawParameterValue("source")->load();
    if (cur < names.size()) source.setSelectedItemIndex(cur, juce::dontSendNotification);
    sessionLabel.setText(proc.sessionLabel().isEmpty() ? juce::String("no session loaded")
                                                       : "session: " + proc.sessionLabel(),
                         juce::dontSendNotification);
}

void SmpakEngineEditor::timerCallback() {
    if (seenVersion != proc.sourceVersion()) { seenVersion = proc.sourceVersion(); refreshSources(); }
    int cur = (int) s.getRawParameterValue("source")->load();
    if (cur != source.getSelectedItemIndex() && cur < source.getNumItems())
        source.setSelectedItemIndex(cur, juce::dontSendNotification);
    auto& m = proc.meters;
    position.live = m.position.load();
    auto label = source.getText();
    int open = label.lastIndexOfChar('('), close = label.lastIndexOfChar(')');
    position.grains = (open >= 0 && close > open) ? label.substring(open + 1, close).getIntValue() : 0;
    position.repaint();
    bool engine = s.getRawParameterValue("engine")->load() > 0.5f;
    for (juce::Component* c : std::initializer_list<juce::Component*> { &speed, &spray, &voices, &scanMode, &position,
                                                                        &volume, &pan, &bend, &attack, &decay, &sl, &sr })
        c->setEnabled(engine);
    bool fz = s.getRawParameterValue("freeze")->load() > 0.5f;
    feedback.setEnabled(!fz);
    firPreset.setEnabled(!fz);
    bool designed = (int) s.getRawParameterValue("fir")->load() == smpak::FIR_TONE;
    tone.setEnabled(designed && !fz);
    res.setEnabled(designed && !fz);
    juce::String meter = juce::String(m.writesPerSec.load()) + " writes/s   queue " + juce::String(m.pending.load()) +
                         "   voices " + juce::String(m.voices.load());
    if (s.getRawParameterValue("echo")->load() > 0.5f)
        meter += "   echo " + juce::String(juce::jmax(0, m.delay.load()) * 16) + " ms, loop gain " +
                 juce::String(m.loopGain.load(), 3);
    if (m.dropped.load() > 0) meter += "   dropped " + juce::String(m.dropped.load());
    meters.setText(meter, juce::dontSendNotification);
    bool connected = proc.portName().isNotEmpty();
    if (connected != wasConnected) { wasConnected = connected; resized(); }
    port.setColour(juce::ComboBox::outlineColourId, connected ? col::green : col::red);
    portLabel.setText(connected ? "Cart" : "Cart (not connected)", juce::dontSendNotification);
    auto st = proc.engineStatus();
    if (st.isEmpty() && !connected) st = "Choose the Super MIDI Pak's MIDI port to play the cart.";
    if (st != status.getText() && !status.getText().startsWith("Couldn't") && !status.getText().startsWith("Session:"))
        status.setText(st, juce::dontSendNotification);
}

void SmpakEngineEditor::paint(juce::Graphics& g) {
    g.fillAll(col::bg);
    auto box = [&](juce::Rectangle<int> r, const juce::String& name, juce::Colour c) {
        g.setColour(col::panel);
        g.fillRoundedRectangle(r.toFloat(), 8);
        g.setColour(col::border);
        g.drawRoundedRectangle(r.toFloat(), 8, 1);
        g.setColour(c);
        g.fillRoundedRectangle(r.removeFromTop(4).reduced(12, 0).toFloat(), 2);
        g.setColour(col::dim);
        g.setFont(juce::Font(juce::FontOptions(12.0f, juce::Font::bold)));
        g.drawText(name.toUpperCase(), r.getX() + 12, r.getY() + 8, 200, 14, juce::Justification::left);
    };
    box(scanArea, "Source & time", col::green);
    box(voiceArea, "Voice", col::blue);
    box(echoArea, "Echo", col::red);
    if (!cartArea.isEmpty()) {
        g.setColour(col::border);
        g.drawHorizontalLine(cartArea.getY() - 6, (float) cartArea.getX(), (float) cartArea.getRight());
    }
    g.setColour(col::dim);
    g.setFont(juce::Font(juce::FontOptions(11.0f)));
    g.drawText("speed 0 = freeze forever  |  negative speed = backwards  |  the sound comes out of the SNES",
               getLocalBounds().removeFromBottom(18).reduced(12, 0), juce::Justification::centredRight);
}

int SmpakEngineEditor::connectedWidth() const { return proc.portName().isEmpty() ? 140 : 40; }

void SmpakEngineEditor::layoutRow(juce::Rectangle<int> r, std::initializer_list<juce::Component*> items) {
    int w = r.getWidth() / (int) items.size();
    for (auto* c : items) c->setBounds(r.removeFromLeft(w).reduced(4, 0));
}

void SmpakEngineEditor::resized() {
    auto r = getLocalBounds().reduced(12);
    auto top = r.removeFromTop(30);
    title.setBounds(top.removeFromLeft(150));
    portLabel.setBounds(top.removeFromLeft(connectedWidth()));
    port.setBounds(top.removeFromLeft(220));
    top.removeFromLeft(6);
    refresh.setBounds(top.removeFromLeft(70));
    top.removeFromLeft(16);
    loadSession.setBounds(top.removeFromLeft(130));
    top.removeFromLeft(8);
    sessionLabel.setBounds(top);
    r.removeFromTop(6);
    auto row2 = r.removeFromTop(28);
    engineOn.setBounds(row2.removeFromLeft(130));
    row2.removeFromLeft(8);
    hostOut.setBounds(row2.removeFromRight(120));
    status.setBounds(row2);
    r.removeFromTop(8);
    meters.setBounds(r.removeFromBottom(36).removeFromTop(18));

    int third = r.getWidth() / 3;
    scanArea = r.removeFromLeft(third).reduced(0, 0).withTrimmedRight(6);
    voiceArea = r.removeFromLeft(third).withTrimmedRight(6).withTrimmedLeft(0);
    echoArea = r;

    auto a = scanArea.reduced(12).withTrimmedTop(18);
    source.setBounds(a.removeFromTop(26));
    a.removeFromTop(8);
    position.setBounds(a.removeFromTop(34));
    a.removeFromTop(8);
    auto rowA = a.removeFromTop(48);
    scanMode.setBounds(rowA.reduced(4, 0));
    a.removeFromTop(8);
    layoutRow(a.removeFromTop(110), { &speed, &spray, &voices });
    // cart settings, pinned to the bottom of the panel
    auto c = a.removeFromBottom(juce::jmin(a.getHeight(), 118));
    cartArea = c;
    cartLabel.setBounds(c.removeFromTop(18));
    auto cr = c.removeFromTop(28);
    channelLabel.setBounds(cr.removeFromLeft(96));
    channel.setBounds(cr.removeFromLeft(120));
    c.removeFromTop(6);
    auto tr = c.removeFromTop(28);
    maskMsb.setBounds(tr.removeFromLeft(tr.getWidth() / 2).reduced(3, 0));
    forceFlg.setBounds(tr.reduced(3, 0));
    c.removeFromTop(6);
    rate.setBounds(c.removeFromTop(24).reduced(3, 0));

    auto v = voiceArea.reduced(12).withTrimmedTop(18);
    int vh = juce::jmin(110, (v.getHeight() - 8) / 3);
    layoutRow(v.removeFromTop(vh), { &volume, &pan, &bend });
    v.removeFromTop(4);
    layoutRow(v.removeFromTop(vh), { &attack, &decay });
    v.removeFromTop(4);
    layoutRow(v.removeFromTop(vh), { &sl, &sr });

    auto e = echoArea.reduced(12).withTrimmedTop(18);
    auto t1 = e.removeFromTop(28);
    echoOn.setBounds(t1.removeFromLeft(t1.getWidth() / 2).reduced(3, 0));
    freeze.setBounds(t1.reduced(3, 0));
    e.removeFromTop(6);
    firPreset.setBounds(e.removeFromTop(44));
    e.removeFromTop(6);
    int eh = juce::jmin(100, (e.getHeight() - 40) / 2);
    layoutRow(e.removeFromTop(eh), { &delay, &feedback, &wet });
    layoutRow(e.removeFromTop(eh), { &tone, &res, &glitch });
    e.removeFromTop(6);
    auto t2 = e.removeFromTop(28);
    corrode.setBounds(t2.removeFromLeft(t2.getWidth() / 2).reduced(3, 0));
    scream.setBounds(t2.reduced(3, 0));
}
