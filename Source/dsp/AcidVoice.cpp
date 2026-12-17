#include "AcidVoice.h"
#include <algorithm>

namespace y3003
{
namespace
{
    constexpr float twoPi = 6.28318530717958647692f;

    // Cheap, smooth tanh (Padé, clamped). Accurate to ~2% and monotonic,
    // which is what matters inside the ladder and the input pair.
    inline float ftanh (float x)
    {
        if (x >  3.0f) return  1.0f;
        if (x < -3.0f) return -1.0f;
        const float x2 = x * x;
        return x * (27.0f + x2) / (27.0f + 9.0f * x2);
    }

    inline float hpCoef (float fc, float dt) { return 1.0f / (1.0f + twoPi * fc * dt); }

    // One-pole RC high-pass (models a coupling capacitor into a resistor).
    inline float onePoleHP (float in, float& state, float& prevIn, float a)
    {
        state = a * (state + in - prevIn);
        prevIn = in;
        return state;
    }

    inline float polyBlep (double t, double dtPhase)
    {
        if (t < dtPhase)        { t /= dtPhase;               return (float) (t + t - t * t - 1.0); }
        if (t > 1.0 - dtPhase)  { t = (t - 1.0) / dtPhase;    return (float) (t * t + t + t + 1.0); }
        return 0.0f;
    }

    inline float lerp (float a, float b, float t) { return a + (b - a) * t; }
    inline float expMap (float lo, float hi, float t) { return lo * std::pow (hi / lo, t); }

    // Relative ladder capacitor values, bottom (input) stage first.
    // The bassline ladder's lowest capacitor is roughly half the others;
    // this spreads the poles and gives the slope its in-between 18/24 dB feel.
    constexpr float capRel[4] = { 0.5f, 1.0f, 1.0f, 1.0f };

    // Measured: maps "w" (rad/s) so that the self-oscillation pitch lands on the
    // requested cutoff frequency (mid-band; measured resonance sits ~1.45x above w/2pi).
    constexpr float kFreqCal = 0.69f;
    // Feedback gain at which the (linearised) ladder starts to self-oscillate.
    constexpr float kOscThreshold = 18.0f;
}

void AcidVoice::prepare (double oversampledRate)
{
    fs = oversampledRate;
    dt = (float) (1.0 / fs);
    smoothCoef = 1.0f - std::exp (-dt / 0.004f); // ~4 ms control smoothing
    reset();
}

void AcidVoice::reset()
{
    stackSize = 0;
    gate = curAccent = false;
    meg = megAttack = veg = sweepCap = 0.0f;
    for (auto& s : v) s = 0.0f;
    fbHpState = fbHpPrevIn = midHpState = midHpPrevIn = outHpState = outHpPrevIn = 0.0f;
    sqHpState = sqHpPrevIn = inHpState = inHpPrevIn = 0.0f;
    lastVca = 0.0f;
    phase = subPhase = 0.0;
    sCutoff = params.cutoff; sReso = params.resonance; sEnvMod = params.envMod;
    sAccent = params.accent; sVolume = params.volume; sTune = params.tuneSemis;
}

//==============================================================================
void AcidVoice::noteOn (int note, bool accent)
{
    const bool legato = stackSize > 0;

    // push (remove duplicates first)
    for (int i = 0; i < stackSize; ++i)
        if (stack[(size_t) i] == note) { std::copy (stack.begin() + i + 1, stack.begin() + stackSize, stack.begin() + i); --stackSize; break; }
    if (stackSize < (int) stack.size()) stack[(size_t) stackSize++] = note;

    if (legato && gate)
    {
        // Slide: gate stays high, envelopes are NOT retriggered, pitch glides
        // through the slide RC. Exactly how the hardware ties two steps.
        targetPitch = (float) note;
        curNote = note;
        slideActive = true;
    }
    else
    {
        trigger (note, accent);
    }
}

void AcidVoice::noteOff (int note)
{
    for (int i = 0; i < stackSize; ++i)
        if (stack[(size_t) i] == note) { std::copy (stack.begin() + i + 1, stack.begin() + stackSize, stack.begin() + i); --stackSize; break; }

    if (stackSize > 0)
    {
        // fall back to the still-held note, sliding to it
        const int back = stack[(size_t) stackSize - 1];
        if (back != curNote) { targetPitch = (float) back; curNote = back; slideActive = true; }
    }
    else
    {
        gate = false;
    }
}

void AcidVoice::allNotesOff() { stackSize = 0; gate = false; }

void AcidVoice::trigger (int note, bool accent)
{
    curNote = note;
    targetPitch = (float) note;
    pitchCV = (float) note;     // non-slid steps jump straight to pitch
    slideActive = false;
    gate = true;
    curAccent = accent;

    // MEG re-fires to full each step (it is a discharge-type envelope)
    megAttack = 0.0f;
    meg = 1.0f;

    // VEG attack: stock ~1 ms. Hot-rod soft attack lengthens normal notes only.
    vegAttacking = true;
    vegAttackTime = 0.001f;
    if (params.modsOn && ! accent)
        vegAttackTime = expMap (0.0003f, 0.030f, params.softAttack);
}

//==============================================================================
float AcidVoice::ladderStep (float x, float w, float k)
{
    // Nonlinear diode ladder, current-conservation form:
    //   C1 dv1/dt = I·tanh(u)          − I·tanh(v1−v2)
    //   C2 dv2/dt = I·tanh(v1−v2)      − I·tanh(v2−v3)
    //   C3 dv3/dt = I·tanh(v2−v3)      − I·tanh(v3−v4)
    //   C4 dv4/dt = I·tanh(v3−v4)      − I·tanh(v4)
    // u = input − k·HPF(v4): feedback goes through a coupling cap, which is
    // why resonance thins out at low cutoff settings on the real thing.
    const float fb = onePoleHP (v[3], fbHpState, fbHpPrevIn, hpCoef (params.modsOn && params.bassBoost ? 60.0f : 130.0f, dt));
    const float u = ftanh (x - k * fb);

    auto deriv = [&] (const float* s, float* d)
    {
        const float t12 = ftanh (s[0] - s[1]);
        const float t23 = ftanh (s[1] - s[2]);
        const float t34 = ftanh (s[2] - s[3]);
        const float t4  = ftanh (s[3]);
        d[0] = w / capRel[0] * (u   - t12);
        d[1] = w / capRel[1] * (t12 - t23);
        d[2] = w / capRel[2] * (t23 - t34);
        d[3] = w / capRel[3] * (t34 - t4);
    };

    // RK4, sub-stepped when the cutoff gets close to the stability limit.
    const float h0 = dt;
    const int steps = (w * h0 > 0.35f) ? 2 : 1;
    const float h = h0 / (float) steps;
    for (int n = 0; n < steps; ++n)
    {
        float k1[4], k2[4], k3[4], k4[4], tmp[4];
        deriv (v, k1);
        for (int i = 0; i < 4; ++i) tmp[i] = v[i] + 0.5f * h * k1[i];
        deriv (tmp, k2);
        for (int i = 0; i < 4; ++i) tmp[i] = v[i] + 0.5f * h * k2[i];
        deriv (tmp, k3);
        for (int i = 0; i < 4; ++i) tmp[i] = v[i] + h * k3[i];
        deriv (tmp, k4);
        for (int i = 0; i < 4; ++i) v[i] += h / 6.0f * (k1[i] + 2.0f * k2[i] + 2.0f * k3[i] + k4[i]);
    }
    return v[3];
}

//==============================================================================
float AcidVoice::renderSample()
{
    const auto& p = params;
    const bool mods = p.modsOn;

    // ---- control smoothing --------------------------------------------------
    sCutoff += smoothCoef * (p.cutoff    - sCutoff);
    sReso   += smoothCoef * (p.resonance - sReso);
    sEnvMod += smoothCoef * (p.envMod    - sEnvMod);
    sAccent += smoothCoef * (p.accent    - sAccent);
    sVolume += smoothCoef * (p.volume    - sVolume);
    sTune   += smoothCoef * (p.tuneSemis - sTune);
    sDrive  += smoothCoef * ((mods ? 0.9f * std::pow (p.overdrive / 0.2f, 1.5f) : 0.9f) - sDrive);
    sFM     += smoothCoef * ((mods ? p.filterFM    : 0.0f) - sFM);
    sTrack  += smoothCoef * ((mods ? p.filterTrack : 0.0f) - sTrack);
    sSub    += smoothCoef * ((mods ? p.subLevel    : 0.0f) - sSub);

    // ---- pitch / slide RC ---------------------------------------------------
    if (slideActive)
    {
        const float tau = mods ? lerp (0.060f, 0.360f, p.slideTime) : 0.060f;
        pitchCV += (targetPitch - pitchCV) * (1.0f - std::exp (-dt / (tau * 0.33f)));
    }
    else
        pitchCV = targetPitch;

    const float semis = pitchCV + sTune + bendSemis;
    const double freq = 440.0 * std::pow (2.0, (semis - 69.0) / 12.0);
    const double inc = std::min (freq / fs, 0.45);

    // ---- VCO ----------------------------------------------------------------
    phase += inc;
    if (phase >= 1.0) phase -= 1.0;
    // Exponential converter charges the cap with a constant current: a clean
    // ramp, reset by a fast discharge. Band-limit the reset with polyBLEP.
    float saw = (float) (2.0 * phase - 1.0) - polyBlep (phase, inc);

    float osc;
    if (p.wave == 0)
    {
        osc = saw;
    }
    else
    {
        // Square is not a comparator: the saw drives a single PNP stage into
        // saturation through an RC. Rounded edges, then the output coupling
        // cap gives the tops their characteristic droop.
        const float shaped = ftanh (5.5f * (saw + 0.06f));
        osc = onePoleHP (shaped, sqHpState, sqHpPrevIn, hpCoef (18.0f, dt)) * 0.95f;
    }

    // ---- sub oscillator (mod) ----------------------------------------------
    if (sSub > 0.0005f)
    {
        const double subInc = inc / (p.subOct == 0 ? 2.0 : 4.0);
        subPhase += subInc;
        if (subPhase >= 1.0) subPhase -= 1.0;
        float sq = subPhase < 0.5 ? 1.0f : -1.0f;
        sq += polyBlep (subPhase, subInc);
        double t2 = subPhase + 0.5; if (t2 >= 1.0) t2 -= 1.0;
        sq -= polyBlep (t2, subInc);
        osc += sSub * sq;
    }

    // coupling cap into the filter
    osc = onePoleHP (osc, inHpState, inHpPrevIn, hpCoef (mods && p.bassBoost ? 3.0f : 10.0f, dt));

    // ---- MEG (filter envelope) ---------------------------------------------
    float megDecaySec;
    if (mods)
        megDecaySec = curAccent ? expMap (0.030f, 3.0f, p.accDecay) : expMap (0.030f, 3.0f, p.normDecay);
    else
        megDecaySec = curAccent ? 0.200f : expMap (0.200f, 2.0f, p.decay); // accent forces shortest decay
    megAttack = std::min (1.0f, megAttack + dt / 0.0005f);
    meg *= std::exp (-dt / (megDecaySec / 2.3f)); // "decay" ~= time to fall to 10%
    const float megOut = meg * megAttack;

    // ---- VEG (amp envelope) -------------------------------------------------
    if (gate)
    {
        if (vegAttacking)
        {
            veg += dt / vegAttackTime;
            if (veg >= 1.0f) { veg = 1.0f; vegAttacking = false; }
        }
        else
        {
            float vegTau;
            if (mods)
            {
                // Hot-rod: main DECAY knob moves to the VCA. Top of travel = hold.
                vegTau = p.decay > 0.97f ? 1.0e9f : expMap (0.016f, 4.0f, p.decay / 0.97f) / 2.3f;
            }
            else
                vegTau = 1.3f; // fixed long VCA decay on the stock circuit
            veg *= std::exp (-dt / vegTau);
        }
    }
    else
    {
        vegAttacking = false;
        veg *= std::exp (-dt / 0.0035f); // gate drop: fast release
    }

    // ---- accent + sweep capacitor ------------------------------------------
    const float accentSig = curAccent ? sAccent * megOut : 0.0f;
    {
        const int   mode  = mods ? p.accentSweep : 1;
        const float speed = mods ? (p.sweepSpeed == 0 ? 2.2f : p.sweepSpeed == 2 ? 0.45f : 1.0f) : 1.0f;
        // Resonance pot sits in the charge path: more resonance = slower,
        // smoother, later-peaking "wow".
        const float chargeTau    = (0.004f + 0.055f * sReso) * speed;
        const float dischargeTau = (0.110f + 0.090f * sReso) * speed;
        if (accentSig > sweepCap)
            sweepCap += (accentSig - sweepCap) * (1.0f - std::exp (-dt / chargeTau));
        sweepCap *= std::exp (-dt / dischargeTau);
        (void) mode;
    }
    const int   sweepMode  = mods ? p.accentSweep : 1;
    const float sweepOcts  = sweepMode == 0 ? 0.0f : sweepMode == 1 ? 2.4f : 4.2f;

    // ---- cutoff CV (in octaves) --------------------------------------------
    const bool wide = mods && p.wideRange;
    const float fcBase = wide ? expMap (60.0f, 6000.0f, sCutoff) : expMap (300.0f, 2400.0f, sCutoff);
    // Env-mod pot both lifts the sweep peak and drags the resting cutoff down.
    const float envLow  = (wide ? 1.6f : 1.1f) * sEnvMod;
    const float envHigh = (wide ? 5.0f : 2.7f) * sEnvMod;
    float octs = std::log2 (fcBase) - envLow + (envLow + envHigh) * megOut
               + sweepOcts * sweepCap
               + sTrack * (pitchCV - 48.0f) / 12.0f
               + sFM * 4.0f * lastVca;
    float fc = std::exp2 (octs);
    fc = std::clamp (fc, 15.0f, std::min (22000.0f, (float) fs * 0.2f));
    const float w = twoPi * fc * kFreqCal;

    // ---- resonance ----------------------------------------------------------
    const float kMax = (mods && p.resBoost) ? kOscThreshold * 1.2f : kOscThreshold * 0.93f;
    const float k = kMax * (sReso + (curAccent ? 0.04f * accentSig : 0.0f));

    // ---- filter --------------------------------------------------------------
    const float x = osc * sDrive;
    float y = ladderStep (x, w, k) * 2.2f;

    // buffer coupling cap
    y = onePoleHP (y, midHpState, midHpPrevIn, hpCoef (mods && p.bassBoost ? 4.0f : 28.0f, dt));

    // ---- VCA -----------------------------------------------------------------
    const float vcaGain = veg * (0.62f + 0.85f * accentSig);
    float out = y * vcaGain;
    // OTA-style VCA: gently compresses when driven by an accent
    out = 1.4f * ftanh (out / 1.4f);
    lastVca = out;

    // ---- muffler (post-VCA soft clip) ---------------------------------------
    if (mods && p.muffler > 0)
    {
        const float thr = p.muffler == 1 ? 0.55f : 0.28f;
        out = thr * ftanh (out / thr) * (p.muffler == 1 ? 1.1f : 1.45f);
    }

    // output coupling
    out = onePoleHP (out, outHpState, outHpPrevIn, hpCoef (mods && p.bassBoost ? 3.0f : 22.0f, dt));
    return out * sVolume * sVolume * 2.2f;
}

} // namespace y3003
