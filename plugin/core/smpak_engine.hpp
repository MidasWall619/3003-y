// smpak engine core: turns notes + automation into Super MIDI Pak register writes.
//
//  * Engine voices are cart voices reserved from the cart's allocator (NRPN#4) and
//    played directly through DSP registers: SRCN, pitch, volume, ADSR, KOFF/KON.
//  * Grain scan: a voice loops its grain until SRCN changes, so moving SRCN through a
//    group of self-looping grains stretches time by any amount; speed 0 freezes.
//  * Echo macros: FIR designer with loop-gain safety, near-infinite freeze, EDL glitch,
//    and "corrode" (echo buffer aimed inside a sample), sequenced per the cart docs
//    (wait 300 ms after lowering EDL before moving ESA).
//  * Every register write goes through a scheduler that coalesces repeated writes and
//    keeps the total under the cart's ~1500 writes/s.
#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <deque>
#include <functional>
#include <optional>
#include <string>
#include <vector>

#include "smpak_midi.hpp"
#include "smpak_session.hpp"

namespace smpak {

constexpr double kPi = 3.14159265358979323846;

// ------------------------------------------------------------------ scheduler
class Scheduler {
public:
    static constexpr int NREG = int(Reg::COUNT);
    double rate = 1200.0;       // register writes per second (cart manages ~1500)
    double burst = 24.0;

    void reset() {
        for (auto& p : pending_) p.reset();
        for (auto& l : last_) l = -1;
        raw_.clear(); timed_.clear(); tokens_ = burst; seq_ = 0; sent_ = coalesced_ = 0;
    }

    // Coalesced register write: only the newest value per register is kept.
    void write(Reg r, int voice, uint8_t value, int prio = 2, bool force = false) {
        int k = key(r, voice);
        if (pending_[k]) { pending_[k]->value = value; pending_[k]->prio = std::min(pending_[k]->prio, prio); coalesced_++; return; }
        if (!force && last_[k] == value) return;   // already the cart's value
        pending_[k] = Pending{r, voice, value, prio, seq_++};
    }

    // Ordered messages that must go out now and in this order (note-ons, NRPN, CC90...).
    void raw(const MidiMsg& m) { raw_.push_back(m); }
    // A register write inside an ordered sequence: supersedes any pending write to it.
    void rawReg(Reg r, int voice, uint8_t value, int basicChannel) {
        int k = key(r, voice);
        pending_[k].reset();
        last_[k] = value;
        raw_.push_back(regWrite(r, value, basicChannel, voice));
    }
    // Send at an absolute sample time (used for the 300 ms echo sequencing).
    void at(uint64_t when, const MidiMsg& m, int regKey = -1, int value = -1) { timed_.push_back({when, m, regKey, value}); }

    std::vector<MidiMsg> drain(uint64_t now, int numSamples, double sampleRate, int basicChannel) {
        std::vector<MidiMsg> out;
        tokens_ = std::min(burst, tokens_ + rate * numSamples / sampleRate);
        for (auto it = timed_.begin(); it != timed_.end();) {
            if (it->when <= now + uint64_t(numSamples)) {
                raw_.push_back(it->msg);
                if (it->key >= 0) { last_[it->key] = it->value; pending_[it->key].reset(); }
                it = timed_.erase(it);
            } else ++it;
        }
        for (auto& m : raw_) { out.push_back(m); tokens_ -= 1; sent_++; }
        raw_.clear();
        while (tokens_ >= 1) {
            int best = -1;
            for (int k = 0; k < int(pending_.size()); k++) {
                if (!pending_[k]) continue;
                if (best < 0 || pending_[k]->prio < pending_[best]->prio ||
                    (pending_[k]->prio == pending_[best]->prio && pending_[k]->seq < pending_[best]->seq)) best = k;
            }
            if (best < 0) break;
            auto p = *pending_[best];
            pending_[best].reset();
            last_[best] = p.value;
            out.push_back(regWrite(p.reg, p.value, basicChannel, p.voice));
            tokens_ -= 1; sent_++;
        }
        // spread messages through the block so they don't arrive as one burst
        for (size_t i = 0; i < out.size(); i++) out[i].offset = uint32_t(i * size_t(numSamples) / std::max<size_t>(out.size(), 1));
        return out;
    }

    int pending() const { int n = 0; for (auto& p : pending_) n += p ? 1 : 0; return n + int(timed_.size()); }
    uint64_t sent() const { return sent_; }
    uint64_t coalesced() const { return coalesced_; }
    int lastValue(Reg r, int voice = 0) const { return last_[key(r, voice)]; }
    static int key(Reg r, int voice) { return int(r) * 8 + (isVoiceReg(r) ? voice : 0); }

private:
    struct Pending { Reg reg; int voice; uint8_t value; int prio; uint64_t seq; };
    struct Timed { uint64_t when; MidiMsg msg; int key; int value; };
    std::array<std::optional<Pending>, NREG * 8> pending_{};
    std::array<int, NREG * 8> last_ = [] { std::array<int, NREG * 8> a{}; a.fill(-1); return a; }();
    std::vector<MidiMsg> raw_;
    std::vector<Timed> timed_;
    double tokens_ = 24.0;
    uint64_t seq_ = 0, sent_ = 0, coalesced_ = 0;
};

// ------------------------------------------------------------------ echo filter
struct Fir {
    std::array<int, 8> taps{127, 0, 0, 0, 0, 0, 0, 0};

    double gainAt(double f) const {   // |H| at normalised frequency f (cycles/sample), taps/128
        double re = 0, im = 0;
        for (int k = 0; k < 8; k++) { re += taps[k] * std::cos(2 * kPi * f * k); im -= taps[k] * std::sin(2 * kPi * f * k); }
        return std::sqrt(re * re + im * im) / 128.0;
    }
    double peakGain() const {
        double g = 0;
        for (int i = 0; i <= 64; i++) g = std::max(g, gainAt(0.5 * i / 64));
        return g;
    }
    int sum() const { int s = 0; for (int t : taps) s += t; return s; }
};

enum FirPreset { FIR_TONE, FIR_CLEAN, FIR_WEAR, FIR_THIN, FIR_BAND, FIR_COMB, FIR_RESONANT, FIR_COUNT };

inline const char* firPresetName(int p) {
    static const char* n[] = {"Tone + Resonance", "Clean", "Wear (darker each repeat)", "Thin (brighter each repeat)",
                              "Band (radio)", "Comb (metallic)", "Resonant (rings)"};
    return n[std::clamp(p, 0, FIR_COUNT - 1)];
}

// Same tap sets as the Sound Lab (smpak/gui/lab_dialog.py FIR_PRESETS).
inline Fir firPreset(int p) {
    static const int T[FIR_COUNT][8] = {
        {127, 0, 0, 0, 0, 0, 0, 0}, {127, 0, 0, 0, 0, 0, 0, 0}, {48, 40, 24, 12, 4, 0, 0, 0},
        {96, -40, 0, 0, 0, 0, 0, 0}, {0, 40, 0, -40, 64, 0, -40, 40}, {64, 0, 0, 0, 0, 0, 0, 64},
        {72, -96, 112, -96, 72, 0, 0, 0}};
    Fir f;
    for (int k = 0; k < 8; k++) f.taps[k] = T[std::clamp(p, 0, FIR_COUNT - 1)][k];
    return f;
}

// tone 0 = very dark .. 1 = open; resonance 0..1 adds a peak at the cutoff.
inline Fir firDesign(double tone, double resonance) {
    double fc = 0.03 + 0.47 * std::clamp(tone, 0.0, 1.0);       // cycles/sample, up to Nyquist
    double h[8], s = 0;
    for (int k = 0; k < 8; k++) {
        double n = k - 3.5;
        double lp = fc >= 0.499 ? (k == 0 ? 1.0 : 0.0) : 2 * fc * (n == 0 ? 1 : std::sin(2 * kPi * fc * n) / (2 * kPi * fc * n));
        double w = 0.54 - 0.46 * std::cos(2 * kPi * k / 7.0);
        h[k] = fc >= 0.499 ? lp : lp * w;
        s += h[k];
    }
    for (double& x : h) x /= (s == 0 ? 1 : s);                  // unity at DC
    double r = std::clamp(resonance, 0.0, 1.0);
    if (r > 0) {
        double f0 = std::min(fc, 0.45);
        for (int k = 0; k < 8; k++) h[k] += r * 0.6 * std::cos(2 * kPi * f0 * (k - 3.5)) * (0.54 - 0.46 * std::cos(2 * kPi * k / 7.0));
    }
    Fir f;
    for (int k = 0; k < 8; k++) f.taps[k] = std::clamp(int(std::lround(h[k] * 127)), -128, 127);
    return f;
}

// ADSR rate tables (S-DSP), used for parameter display.
inline const double* attackMs() { static const double t[16] = {4100, 2600, 1500, 1000, 640, 380, 260, 160, 96, 64, 40, 24, 16, 10, 6, 0}; return t; }
inline const double* decayMs() { static const double t[8] = {1200, 740, 440, 290, 180, 110, 74, 37}; return t; }
inline const double* sustainMs() {
    static const double t[32] = {1e9, 38000, 28000, 24000, 19000, 14000, 12000, 9400, 7100, 5900, 4700, 3500, 2900, 2400,
                                 1800, 1500, 1200, 880, 740, 590, 440, 370, 290, 220, 180, 150, 110, 92, 74, 55, 37, 18};
    return t;
}

// ------------------------------------------------------------------ engine
struct Params {
    int basicChannel = 0;          // 0-based
    bool engine = true;            // false = pass notes straight to the cart's own voices
    int source = 0;                // index into Engine::sources()
    int manualSlot = 0;            // used when no session is loaded
    double manualRoot = 60;
    int scanMode = 0;              // 0 forward, 1 ping-pong, 2 random, 3 manual (position knob)
    double speed = 0.05;           // x original tempo; 0 = freeze; negative = reverse
    double position = 0.0;         // 0..1
    double spray = 0.0;            // 0..1 random jitter of the grain index
    int voices = 2;                // 1..4 reserved cart voices
    double volume = 0.8, pan = 0.0;
    double bendRange = 2.0;
    int attack = 15, decay = 7, sustainLevel = 7, sustainRate = 0;   // raw S-DSP values
    bool echo = false;
    int delay = 4;                 // EDL 0..15 (clamped to the session's echo reserve)
    double feedback = 0.4;         // -1..1
    double wet = 0.5;              // -1..1
    int firPreset = FIR_CLEAN;
    double tone = 1.0, resonance = 0.0;
    bool freeze = false;           // near-infinite hold
    double glitch = 0.0;           // 0..1 rate of random EDL jumps
    bool corrode = false;
    bool scream = false;           // allow runaway (loop gain >= 1) feedback
    bool maskInMsb = false;        // NRPN#4 byte convention
    bool forceEchoWrites = false;  // write FLG=0 (echo writes on) when echo starts — per the hardware check
    double writeRate = 1200;
};

struct Source {
    std::string label;
    std::vector<int> slotIdx;      // indices into session.slots
};

class Engine {
public:
    Engine() { sched_.reset(); }

    void setSession(const SessionInfo& s) {
        session_ = s;
        sources_.clear();
        for (auto& g : session_.groups) sources_.push_back({"▦ " + g.name + " (" + std::to_string(g.members.size()) + ")", g.members});
        for (int i = 0; i < int(session_.slots.size()); i++)
            if (session_.slots[i].group.empty())
                sources_.push_back({std::to_string(session_.slots[i].slot) + " " + session_.slots[i].name, {i}});
        hasSession_ = true;
        needsInit_ = true;
    }
    void clearSession() { session_ = SessionInfo(); sources_.clear(); hasSession_ = false; needsInit_ = true; }
    const std::vector<Source>& sources() const { return sources_; }
    const SessionInfo& session() const { return session_; }
    bool hasSession() const { return hasSession_; }

    Params p;
    std::string status;

    // ------------------------------------------------------------- MIDI in
    void noteOn(int channel, int note, int vel) {
        if (!p.engine) { pass(MidiMsg::make(uint8_t(0x90 | channel), uint8_t(note), uint8_t(vel))); return; }
        if (vel == 0) { noteOff(channel, note); return; }
        int v = allocate();
        Voice& ev = v_[v];
        ev.active = true; ev.note = note; ev.vel = vel; ev.started = now_; ev.dir = 1;
        ev.pos = std::clamp(p.position, 0.0, 1.0);
        ev.lastIdx = -1;
        ev.grainClock = 0;
        int idx = indexFor(ev);
        ev.lastIdx = idx;
        baseIdx_[v] = std::min(int(ev.pos * sourceCount()), sourceCount() - 1);
        const SlotInfo* s = slotFor(idx);
        int hw = hwVoice(v);
        int bc = p.basicChannel;
        uint8_t srcn = uint8_t(s ? s->slot : p.manualSlot);
        // KOFF must be clear for this voice before KON will take
        koff_ &= uint8_t(~(1 << hw));
        sched_.rawReg(Reg::KOFF, 0, koff_, bc);
        sched_.rawReg(Reg::SRCN, hw, srcn, bc);
        int pitch = pitchFor(note);
        sched_.rawReg(Reg::PL, hw, uint8_t(pitch & 0xFF), bc);
        sched_.rawReg(Reg::PH, hw, uint8_t(pitch >> 8), bc);
        auto [l, r] = volumes(vel);
        sched_.rawReg(Reg::VOLL, hw, uint8_t(l), bc);
        sched_.rawReg(Reg::VOLR, hw, uint8_t(r), bc);
        sched_.rawReg(Reg::ADSR1, hw, uint8_t(0x80 | ((p.decay & 7) << 4) | (p.attack & 15)), bc);
        sched_.rawReg(Reg::ADSR2, hw, uint8_t(((p.sustainLevel & 7) << 5) | (p.sustainRate & 31)), bc);
        sched_.rawReg(Reg::KON, 0, uint8_t(1 << hw), bc);
        noteOns_++;
    }

    void noteOff(int channel, int note) {
        if (!p.engine) { pass(MidiMsg::make(uint8_t(0x80 | channel), uint8_t(note), 0)); return; }
        for (int v = 0; v < 4; v++) {
            if (v_[v].active && v_[v].note == note) {
                v_[v].active = false;
                v_[v].releasedAt = now_;
                koff_ |= uint8_t(1 << hwVoice(v));
                sched_.rawReg(Reg::KOFF, 0, koff_, p.basicChannel);
            }
        }
    }

    void pitchBend(int channel, int value14) {
        bend_ = (value14 - 8192) / 8192.0;
        if (!p.engine) { pass(MidiMsg::make(uint8_t(0xE0 | channel), uint8_t(value14 & 0x7F), uint8_t(value14 >> 7))); return; }
        for (int v = 0; v < 4; v++)
            if (v_[v].active) {
                int pt = pitchFor(v_[v].note);
                sched_.write(Reg::PL, hwVoice(v), uint8_t(pt & 0xFF), 1);
                sched_.write(Reg::PH, hwVoice(v), uint8_t(pt >> 8), 1);
            }
    }

    void controller(int channel, int num, int val) { pass(cc(channel, uint8_t(num), uint8_t(val))); }

    void allNotesOff() {
        for (int v = 0; v < 4; v++) if (v_[v].active) noteOff(p.basicChannel, v_[v].note);
    }

    // Release reserved voices back to the cart (plug-in removed / engine off).
    void shutdown() {
        allNotesOff();
        for (auto& m : reserveVoices(p.basicChannel, 0, p.maskInMsb)) sched_.raw(m);
        reservedMask_ = 0;
        echoInit_ = false;
    }

    // ------------------------------------------------------------- per block
    std::vector<MidiMsg> process(int numSamples, double sampleRate) {
        sr_ = sampleRate;
        sched_.rate = p.writeRate;
        if (needsInit_) { needsInit_ = false; init(); }
        uint8_t want = p.engine ? engineMask() : 0;
        if (want != reservedMask_) {
            for (auto& m : reserveVoices(p.basicChannel, want, p.maskInMsb)) sched_.raw(m);
            // voices dropped from the engine get released
            for (int v = 0; v < 4; v++) if (!(want & (1 << hwVoice(v))) && v_[v].active) noteOff(p.basicChannel, v_[v].note);
            reservedMask_ = want;
        }
        double dt = numSamples / sampleRate;
        if (p.engine) scan(dt);
        updateEcho(dt);
        auto out = sched_.drain(now_, numSamples, sampleRate, p.basicChannel);
        now_ += uint64_t(numSamples);
        return out;
    }

    // info for the UI
    uint64_t writesSent() const { return sched_.sent(); }
    int pending() const { return sched_.pending(); }
    int activeVoices() const { int n = 0; for (auto& v : v_) n += v.active; return n; }
    double currentPosition() const {
        for (auto& v : v_) if (v.active) return v.pos;
        return p.position;
    }
    int effectiveDelay() const { return curEdl_; }
    double loopGain() const { return loopGain_; }
    Scheduler& scheduler() { return sched_; }
    uint8_t reservedMask() const { return reservedMask_; }
    int hwVoice(int v) const { return 7 - v; }     // engine uses the top voices: 7, 6, 5, 4

private:
    struct Voice {
        bool active = false;
        int note = 60, vel = 100;
        uint64_t started = 0, releasedAt = 0;
        double pos = 0;            // 0..1 through the source
        int dir = 1;
        int lastIdx = -1;
        double grainClock = 0;
    };

    SessionInfo session_;
    std::vector<Source> sources_;
    bool hasSession_ = false, needsInit_ = true, echoInit_ = false;
    Scheduler sched_;
    std::array<Voice, 4> v_{};
    uint64_t now_ = 0;
    double sr_ = 48000;
    double bend_ = 0;
    uint8_t koff_ = 0, reservedMask_ = 0;
    uint64_t noteOns_ = 0;
    uint32_t rng_ = 0x12345678;
    // echo state
    int curEdl_ = -1, curEsa_ = -1;
    bool corrodeOn_ = false;
    uint64_t esaHoldUntil_ = 0;    // earliest time ESA may move (300 ms after lowering EDL)
    double glitchClock_ = 0;
    double loopGain_ = 0;

    uint32_t rnd() { rng_ ^= rng_ << 13; rng_ ^= rng_ >> 17; rng_ ^= rng_ << 5; return rng_; }
    double rnd01() { return (rnd() & 0xFFFFFF) / double(0x1000000); }

    void pass(const MidiMsg& m) { sched_.raw(m); }

    uint8_t engineMask() const {
        uint8_t m = 0;
        for (int v = 0; v < std::clamp(p.voices, 1, 4); v++) m |= uint8_t(1 << hwVoice(v));
        return m;
    }

    void init() {
        echoInit_ = false;
        curEdl_ = curEsa_ = -1;
        corrodeOn_ = false;
    }

    int allocate() {
        int n = std::clamp(p.voices, 1, 4);
        for (int v = 0; v < n; v++) if (!v_[v].active && now_ - v_[v].releasedAt > uint64_t(0.010 * sr_)) return v;
        for (int v = 0; v < n; v++) if (!v_[v].active) return v;
        int oldest = 0;                                  // steal the oldest
        for (int v = 1; v < n; v++) if (v_[v].started < v_[oldest].started) oldest = v;
        return oldest;
    }

    const Source* source() const {
        if (sources_.empty()) return nullptr;
        return &sources_[std::clamp(p.source, 0, int(sources_.size()) - 1)];
    }
    int sourceCount() const { auto* s = source(); return s ? int(s->slotIdx.size()) : 1; }
    const SlotInfo* slotFor(int idx) const {
        auto* s = source();
        if (!s) return nullptr;
        return &session_.slots[s->slotIdx[std::clamp(idx, 0, int(s->slotIdx.size()) - 1)]];
    }
    double root() const { auto* s = slotFor(0); return s ? s->root : p.manualRoot; }

    int pitchFor(int note) const {
        double semis = note + bend_ * p.bendRange - root();
        double r = std::pow(2.0, semis / 12.0) * 4096.0;
        return std::clamp(int(std::lround(r)), 1, 0x3FFF);
    }

    std::pair<int, int> volumes(int vel) const {
        double v = std::clamp(p.volume, 0.0, 1.0) * vel / 127.0 * 127.0;
        double pan = std::clamp(p.pan, -1.0, 1.0);
        int l = int(std::lround(v * std::min(1.0, 1.0 - pan)));
        int r = int(std::lround(v * std::min(1.0, 1.0 + pan)));
        return {l & 0xFF, r & 0xFF};
    }

    int jitter(int base, int n) {
        if (p.spray <= 0 || n < 2) return base;
        int span = int(std::lround(p.spray * n * 0.5));
        return std::clamp(base + int(rnd() % uint32_t(2 * span + 1)) - span, 0, n - 1);
    }

    int indexFor(Voice& ev) {
        int n = sourceCount();
        int base = std::min(int(std::clamp(ev.pos, 0.0, 1.0) * n), n - 1);
        return jitter(base, n);
    }

    void scan(double dt) {
        auto* src = source();
        if (!src || src->slotIdx.size() < 2) return;
        const SlotInfo* first = slotFor(0);
        if (!first->looped()) return;          // one-shot series: stage chosen per note-on
        int n = int(src->slotIdx.size());
        double srcLen = n * first->nativeSeconds();   // source time, independent of playback pitch
        for (int v = 0; v < std::clamp(p.voices, 1, 4); v++) {
            Voice& ev = v_[v];
            if (!ev.active) continue;
            switch (p.scanMode) {
            case 0: ev.pos += p.speed * dt / srcLen; ev.pos -= std::floor(ev.pos); break;
            case 1:
                ev.pos += ev.dir * std::abs(p.speed) * dt / srcLen;
                if (ev.pos > 1) { ev.pos = 2 - ev.pos; ev.dir = -1; }
                if (ev.pos < 0) { ev.pos = -ev.pos; ev.dir = 1; }
                break;
            case 2:                            // random: a new grain each grain-length (scaled by speed)
                ev.grainClock += dt * std::max(std::abs(p.speed), 1e-6) * n;
                if (ev.grainClock * srcLen / n >= first->nativeSeconds()) {
                    ev.grainClock = 0;
                    ev.pos = std::clamp(p.position + (rnd01() - 0.5) * std::max(p.spray, 0.05), 0.0, 0.9999);
                }
                break;
            default: ev.pos = std::clamp(p.position, 0.0, 1.0); break;
            }
            // re-roll spray jitter only when the underlying grain changes, not every block
            int base = std::min(int(ev.pos * n), n - 1);
            if (base == baseIdx_[v]) continue;
            baseIdx_[v] = base;
            int idx = jitter(base, n);
            if (idx != ev.lastIdx) {
                ev.lastIdx = idx;
                sched_.write(Reg::SRCN, hwVoice(v), uint8_t(slotFor(idx)->slot), 1);
            }
        }
    }
    std::array<int, 4> baseIdx_{-1, -1, -1, -1};

    // ------------------------------------------------------------- echo
    std::pair<int, int> corrodeTarget() const {   // (ESA page, max EDL) inside the playing sample, or (-1, 0)
        const SlotInfo* s = nullptr;
        for (int v = 0; v < 4 && !s; v++) if (v_[v].active && v_[v].lastIdx >= 0) s = slotFor(v_[v].lastIdx);
        if (!s) s = slotFor(0);
        if (!s) return {-1, 0};
        int page = int((s->addr + 0xFF) >> 8);
        int room = int(s->addr + s->size) - page * 256;
        if (room < 256) return {-1, 0};
        return {page, std::min(15, room / 2048)};
    }

    void updateEcho(double dt) {
        int bc = p.basicChannel;
        int reserve = hasSession_ ? session_.echoReserveEdl : 0;
        if (!p.echo) {
            if (echoInit_) {   // fade out: echo level 0, stop feeding, keep the buffer where it is
                sched_.write(Reg::EVOLL, 0, 0, 2); sched_.write(Reg::EVOLR, 0, 0, 2);
                sched_.write(Reg::EON, 0, 0, 2);
            }
            return;
        }
        if (!hasSession_) { status = "Load the session that's on the cart to use echo safely"; return; }
        int normalEsa = session_.echoStart() >> 8;
        if (p.forceEchoWrites && !flgSent_) { sched_.rawReg(Reg::FLG, 0, 0x00, bc); flgSent_ = true; }
        if (!p.forceEchoWrites) flgSent_ = false;
        if (!echoInit_) {
            echoInit_ = true;
            curEdl_ = -1; curEsa_ = -1; corrodeOn_ = false;
            // park the buffer in the reserved area first, then size it
            setEdl(std::min(std::clamp(p.delay, 0, 15), reserve));
            sched_.rawReg(Reg::ESA, 0, uint8_t(normalEsa), bc);
            curEsa_ = normalEsa;
        }
        // filter + feedback with loop-gain safety
        Fir fir;
        int efb;
        if (p.freeze) {
            fir.taps = {127, 2, 0, 0, 0, 0, 0, 0};     // (129/128) · (127/128) = 0.99994 per pass
            efb = 127;                                  // exactly 127: 126 would decay ~100x faster
        } else {
            fir = p.firPreset == FIR_TONE ? firDesign(p.tone, p.resonance) : firPreset(p.firPreset);
            efb = std::clamp(int(std::lround(std::clamp(p.feedback, -1.0, 1.0) * 127)), -128, 127);
        }
        double peak = fir.peakGain();
        loopGain_ = peak * std::abs(efb) / 128.0;
        if (!p.freeze && !p.scream && loopGain_ > 0.97) {      // keep it from running away
            efb = int(efb * 0.97 / loopGain_);
            loopGain_ = peak * std::abs(efb) / 128.0;
        }
        for (int k = 0; k < 8; k++) sched_.write(Reg(int(Reg::FIR0) + k), 0, uint8_t(fir.taps[k] & 0xFF), 3);
        sched_.write(Reg::EFB, 0, uint8_t(efb & 0xFF), 2);
        int wet = std::clamp(int(std::lround(p.wet * 127)), -128, 127);
        sched_.write(Reg::EVOLL, 0, uint8_t(wet & 0xFF), 2);
        sched_.write(Reg::EVOLR, 0, uint8_t(wet & 0xFF), 2);
        // input: engine voices feed the echo, except in freeze (it recirculates what it holds)
        sched_.write(Reg::EON, 0, p.freeze ? 0 : reservedMask_, 2);

        // delay / glitch / corrode
        int maxEdl = reserve;
        auto [cPage, cMax] = corrodeTarget();
        bool wantCorrode = p.corrode && cPage >= 0;
        if (p.corrode && cPage < 0) status = "Corrode needs a sample of at least 256 bytes";
        if (wantCorrode != corrodeOn_) {
            if (wantCorrode) {
                // shrink first, then move ESA into the sample after the 300 ms rule
                setEdl(std::min({std::clamp(p.delay, 0, 15), cMax, maxEdl}));
                moveEsa(cPage);
            } else {
                moveEsa(normalEsa);   // back to the reserve; restore the delay once ESA has moved
                pendingEdl_ = std::min(std::clamp(p.delay, 0, 15), maxEdl);
                pendingEdlAt_ = std::max(esaHoldUntil_, now_) + uint64_t(0.3 * sr_);
            }
            corrodeOn_ = wantCorrode;
        }
        if (pendingEdl_ >= 0 && now_ >= pendingEdlAt_) { setEdl(pendingEdl_); pendingEdl_ = -1; }
        int edlCap = corrodeOn_ ? std::min(cMax, maxEdl) : maxEdl;
        if (p.glitch > 0) {
            glitchClock_ += dt * (1 + 15 * p.glitch);           // 1..16 jumps per second
            if (glitchClock_ >= 1.0) {
                glitchClock_ = 0;
                // never larger than the cap: with corrode on, the buffer must stay inside the sample
                setEdl(edlCap <= 0 ? 0 : 1 + int(rnd() % uint32_t(edlCap)));
            }
        } else if (pendingEdl_ < 0) {
            setEdl(std::min(std::clamp(p.delay, 0, 15), edlCap));
        }
        if (status.rfind("Corrode", 0) != 0 && status.rfind("Load", 0) != 0) status.clear();
    }

    int pendingEdl_ = -1;
    bool flgSent_ = false;
    uint64_t pendingEdlAt_ = 0;

    void setEdl(int edl) {
        edl = std::clamp(edl, 0, 15);
        if (edl == curEdl_) return;
        if (curEdl_ >= 0 && edl < curEdl_) esaHoldUntil_ = now_ + uint64_t(0.3 * sr_);   // doc: wait 300 ms
        curEdl_ = edl;
        sched_.raw(echoDelay(p.basicChannel, edl));
    }

    void moveEsa(int page) {
        if (page == curEsa_) return;
        uint64_t when = std::max(now_, esaHoldUntil_);
        if (curEdl_ >= 0) when = std::max(when, now_ + uint64_t(0.3 * sr_));
        sched_.at(when, regWrite(Reg::ESA, uint8_t(page), p.basicChannel), Scheduler::key(Reg::ESA, 0), page);
        curEsa_ = page;
    }
};

}  // namespace smpak
