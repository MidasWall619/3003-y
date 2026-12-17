// 3003-y — circuit-informed monophonic acid bass voice.
//
// Signal path (mirrors the classic transistor bassline voice):
//
//   VCO core (saw) ──┬─────────────── SAW ─┐
//                    └─ PNP waveshaper ─ SQR ┴─► coupling HPF ─► [+ sub osc]
//        ─► input pair (tanh) ─► 4-pole diode ladder (unequal caps) ─► buffer
//        ─► coupling HPF ─► VCA (VEG × accent) ─► [muffler] ─► output HPF ─► out
//
//   MEG (filter env)  ─► env-mod pot (raises peak AND lowers floor)
//   Accent            ─► MEG forced short, VCA boost, accent sweep capacitor
//   Resonance pot     ─► ladder feedback (through a coupling HPF) AND the
//                        sweep capacitor's charge path (the famous "wow")
//
// All audio-rate processing runs at the oversampled rate set in prepare().

#pragma once
#include <cmath>
#include <cstdint>
#include <array>

namespace y3003
{

struct VoiceParams
{
    // ---- factory panel ----
    float tuneSemis   = 0.0f;   // -12 .. +12
    int   wave        = 0;      // 0 saw, 1 square
    float cutoff      = 0.4f;   // 0..1
    float resonance   = 0.6f;   // 0..1
    float envMod      = 0.5f;   // 0..1
    float decay       = 0.4f;   // 0..1
    float accent      = 0.6f;   // 0..1
    float volume      = 0.8f;   // 0..1

    // ---- hot-rod mods (only active when modsOn) ----
    bool  modsOn      = false;
    float normDecay   = 0.4f;   // MEG decay for normal notes   0..1
    float accDecay    = 0.2f;   // MEG decay for accented notes 0..1
    float softAttack  = 0.0f;   // VEG attack on normal notes   0..1
    float slideTime   = 0.0f;   // 0..1 -> 60..360 ms
    float filterFM    = 0.0f;   // VCA output -> cutoff         0..1
    float filterTrack = 0.0f;   // keyboard tracking            0..1
    float overdrive   = 0.2f;   // filter input drive           0..1 (0.2 = stock level)
    float subLevel    = 0.0f;   // sub oscillator level          0..1
    int   subOct      = 0;      // 0 = -1 oct, 1 = -2 oct
    int   sweepSpeed  = 1;      // 0 slow, 1 normal, 2 fast
    int   accentSweep = 1;      // 0 off, 1 stock, 2 hot
    int   muffler     = 0;      // 0 off, 1 soft, 2 hard
    bool  bassBoost   = false;  // bigger coupling caps
    bool  resBoost    = false;  // lets the ladder self-oscillate
    bool  wideRange   = false;  // extended cutoff + env-mod range
};

class AcidVoice
{
public:
    void prepare (double oversampledRate);
    void reset();
    void setParams (const VoiceParams& p) { params = p; }

    // MIDI-style control. Accent comes from velocity, slide from legato overlap.
    void noteOn  (int note, bool accent);
    void noteOff (int note);
    void allNotesOff();
    void setPitchBend (float semis) { bendSemis = semis; }

    float renderSample();

    // Lights for the UI
    bool gateOn()   const { return gate; }
    bool accentOn() const { return gate && curAccent; }
    bool sliding()  const { return slideActive && std::abs (pitchCV - targetPitch) > 0.05f; }

private:
    void trigger (int note, bool accent);
    float ladderStep (float x, float w, float k);

    VoiceParams params;
    double fs = 176400.0;
    float dt = 1.0f / 176400.0f;

    // note stack (last-note priority, legato = slide)
    std::array<int, 16> stack {};
    int stackSize = 0;

    // pitch / slide
    float pitchCV = 48.0f, targetPitch = 48.0f;
    bool  slideActive = false;
    float bendSemis = 0.0f;
    int   curNote = 48;

    // VCO
    double phase = 0.0, subPhase = 0.0;
    float sqHpState = 0.0f, sqHpPrevIn = 0.0f;
    float inHpState = 0.0f, inHpPrevIn = 0.0f;

    // envelopes
    bool  gate = false, curAccent = false;
    float meg = 0.0f;            // filter envelope
    float megAttack = 0.0f;      // tiny attack ramp to avoid clicks
    float veg = 0.0f;            // VCA envelope
    bool  vegAttacking = false;
    float vegAttackTime = 0.001f;
    float sweepCap = 0.0f;       // accent sweep capacitor voltage

    // diode ladder state
    float v[4] { 0, 0, 0, 0 };
    float fbHpState = 0.0f, fbHpPrevIn = 0.0f;

    // post-filter
    float midHpState = 0.0f, midHpPrevIn = 0.0f;
    float outHpState = 0.0f, outHpPrevIn = 0.0f;
    float lastVca = 0.0f;

    // smoothed controls
    float sCutoff = 0.4f, sReso = 0.6f, sEnvMod = 0.5f, sAccent = 0.6f, sVolume = 0.8f;
    float sDrive = 0.9f, sFM = 0.0f, sTrack = 0.0f, sSub = 0.0f, sTune = 0.0f;
    float smoothCoef = 0.001f;
};

} // namespace y3003
