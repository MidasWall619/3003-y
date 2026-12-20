// Unit tests for the smpak engine core. Build: g++ -std=c++17 core_tests.cpp && ./a.out
#include <cstdio>
#include <set>

#include "../core/smpak_engine.hpp"

using namespace smpak;

static int fails = 0, checks = 0;
#define CHECK(c) do { checks++; if (!(c)) { fails++; std::printf("FAIL %s:%d  %s\n", __FILE__, __LINE__, #c); } } while (0)

static std::string b64(const std::vector<uint8_t>& d) {
    const char* a = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string o; uint32_t val = 0; int bits = -6;
    for (uint8_t c : d) { val = ((val << 8) | c) & 0xFFFFFFu; bits += 8; while (bits >= 0) { o += a[(val >> bits) & 63]; bits -= 6; } }
    if (bits > -6) o += a[((val << 8) >> (bits + 8)) & 63];
    while (o.size() % 4) o += '=';
    return o;
}

// a looped grain of n blocks, plus a one-shot
static std::vector<uint8_t> grain(int blocks, uint8_t fill, bool loop = true) {
    std::vector<uint8_t> d(size_t(blocks) * 9, fill);
    for (int b = 0; b < blocks; b++) d[size_t(b) * 9] = 0xB0;
    d[size_t(blocks - 1) * 9] |= loop ? 3 : 1;
    return d;
}

static std::string sessionJson(int ngrains, int grainBlocks = 8, int echoReserve = 4) {
    std::string s = "{\"version\": 1, \"dir_page\": 2, \"echo_reserve_edl\": " + std::to_string(echoReserve) + ", \"slots\": [";
    for (int i = 0; i < ngrains; i++) {
        s += std::string(i ? "," : "") + "{\"slot\": " + std::to_string(10 + i) + ", \"name\": \"g\\u00e9" +
             std::to_string(i) + "\", \"brr_b64\": \"" + b64(grain(grainBlocks, uint8_t(i + 1))) +
             "\", \"loop_block\": 0, \"root\": 57.0, \"source\": \"\", \"adsr\": null, \"pitch_env\": null,"
             " \"group\": \"grains:pad\", \"group_index\": " + std::to_string(i) + "}";
    }
    s += ",{\"slot\": 200, \"name\": \"big\", \"brr_b64\": \"" + b64(grain(600, 0x55, false)) +
         "\", \"loop_block\": null, \"root\": 60, \"group\": null, \"group_index\": null}";
    return s + "]}";
}

static std::vector<MidiMsg> run(Engine& e, double seconds, int block = 512, double sr = 48000) {
    std::vector<MidiMsg> all;
    for (int i = 0; i < int(seconds * sr / block); i++) for (auto& m : e.process(block, sr)) all.push_back(m);
    return all;
}

static bool isReg(const MidiMsg& m, Reg r, int ch = -1) {
    auto c = regCCs(r);
    return (m.data[0] & 0xF0) == 0xB0 && (m.data[1] == c[0] || m.data[1] == c[1]) && (ch < 0 || (m.data[0] & 15) == ch);
}
static int regValOf(const MidiMsg& m, Reg r) { auto c = regCCs(r); return m.data[2] * 2 + (m.data[1] == c[1] ? 1 : 0); }

void test_encoding() {
    CHECK(regWrite(Reg::DIR, 2, 0) == MidiMsg::make(0xB0, 80, 1));
    CHECK(regWrite(Reg::DIR, 3, 0) == MidiMsg::make(0xB0, 88, 1));
    CHECK(regWrite(Reg::ESA, 0xDF, 2) == MidiMsg::make(0xB2, 35, 0x6F));
    CHECK(regWrite(Reg::SRCN, 10, 1, 3) == MidiMsg::make(0xB4, 20, 5));
    CHECK(echoDelay(0, 15) == MidiMsg::make(0xB0, 90, 120));
    auto n = reserveVoices(0, 0xF0);
    CHECK(n.size() == 4 && n[0].data[1] == 99 && n[1].data[2] == 4 && n[2].data[2] == 1 && n[3].data[2] == 0x70);
    auto nm = reserveVoices(0, 0xF0, true);
    CHECK(((nm[2].data[2] << 7) | nm[3].data[2]) >> 6 == 0xF0);
    for (int r = 0; r < int(Reg::COUNT); r++)
        for (int v = 0; v < 256; v += 17) {
            auto m = regWrite(Reg(r), uint8_t(v), 0);
            CHECK(m.data[1] < 128 && m.data[2] < 128 && regValOf(m, Reg(r)) == v);
        }
}

void test_session() {
    auto s = SessionInfo::fromJson(sessionJson(4));
    CHECK(s.slots.size() == 5 && s.groups.size() == 1 && s.groups[0].members.size() == 4);
    CHECK(s.slots[0].name == "g\xC3\xA9" "0");                 // \u00e9 decoded to UTF-8
    CHECK(s.silentAddr == 0x600 && s.slots[0].addr == 0x609);
    CHECK(s.slots[1].addr == 0x609 + 72);
    CHECK(s.echoStart() == 0xDF00);
    CHECK(s.slots[4].loopBlock == -1 && s.slots[0].loopBlock == 0);
    // identical data is stored once, like the Python planner
    std::string dup = sessionJson(1);
    dup.insert(dup.find("]}"), ",{\"slot\": 99, \"name\": \"copy\", \"brr_b64\": \"" + b64(grain(8, 1)) + "\", \"loop_block\": 0, \"root\": 57}");
    auto d = SessionInfo::fromJson(dup);
    CHECK(d.bySlot(99)->addr == d.bySlot(10)->addr);
    bool threw = false;
    try { SessionInfo::fromJson("{\"slots\": [}"); } catch (std::exception&) { threw = true; }
    CHECK(threw);
}

void test_scheduler() {
    Scheduler s; s.reset(); s.rate = 1000; s.burst = 10;
    for (int i = 0; i < 1000; i++) s.write(Reg::EFB, 0, uint8_t(i & 0x7F));
    auto out = s.drain(0, 480, 48000, 0);
    CHECK(out.size() == 1 && regValOf(out[0], Reg::EFB) == (999 & 0x7F));    // coalesced to the newest
    CHECK(s.drain(480, 480, 48000, 0).empty());                                // nothing new
    s.write(Reg::EFB, 0, uint8_t(999 & 0x7F));
    CHECK(s.drain(960, 480, 48000, 0).empty());                                // already the cart's value
    // budget: 8 voices x 8 regs changing every block for 1 s
    size_t total = 0;
    for (int b = 0; b < 100; b++) {
        for (int v = 0; v < 8; v++) for (int r = 0; r < 8; r++) s.write(Reg(r), v, uint8_t((b + r) & 0xFF));
        total += s.drain(uint64_t(b) * 480, 480, 48000, 0).size();
    }
    CHECK(total <= 1000 + 10 + 2 && total >= 900);
    // priority: prio 0 goes before prio 3 written earlier
    Scheduler q; q.reset(); q.rate = 48000; q.burst = 1;
    q.write(Reg::FIR3, 0, 9, 3); q.write(Reg::SRCN, 5, 4, 0);
    auto o = q.drain(0, 1, 48000, 0);
    CHECK(o.size() == 1 && isReg(o[0], Reg::SRCN, 5));
}

void test_note_on_sequence() {
    Engine e; e.setSession(SessionInfo::fromJson(sessionJson(4)));
    e.p.voices = 2; e.p.scanMode = 0; e.p.speed = 0;
    auto first = run(e, 0.02);
    CHECK(first.size() >= 4 && first[0].data[1] == 99 && first[3].data[2] == 0x40);   // voices 7,6 reserved (0xC0)
    e.noteOn(0, 57, 127);
    auto out = run(e, 0.011);
    std::vector<Reg> order;
    for (auto& m : out) for (Reg r : {Reg::KOFF, Reg::SRCN, Reg::PL, Reg::PH, Reg::VOLL, Reg::VOLR, Reg::ADSR1, Reg::ADSR2, Reg::KON})
        if (isReg(m, r, isVoiceReg(r) ? 7 : 0)) { order.push_back(r); break; }
    std::vector<Reg> want = {Reg::KOFF, Reg::SRCN, Reg::PL, Reg::PH, Reg::VOLL, Reg::VOLR, Reg::ADSR1, Reg::ADSR2, Reg::KON};
    CHECK(order == want);
    for (auto& m : out) {
        if (isReg(m, Reg::SRCN, 7)) CHECK(regValOf(m, Reg::SRCN) == 10);
        if (isReg(m, Reg::PH, 7)) CHECK(regValOf(m, Reg::PH) == 0x10);            // note == root -> 0x1000
        if (isReg(m, Reg::KON, 0)) CHECK(regValOf(m, Reg::KON) == 0x80);
    }
    // two notes use two different hardware voices; a third steals the oldest
    e.noteOn(0, 60, 100);
    auto o2 = run(e, 0.011);
    bool v6 = false; for (auto& m : o2) v6 |= isReg(m, Reg::SRCN, 6);
    CHECK(v6 && e.activeVoices() == 2);
    e.noteOff(0, 57);
    auto o3 = run(e, 0.011);
    bool koff = false; for (auto& m : o3) if (isReg(m, Reg::KOFF, 0)) koff |= (regValOf(m, Reg::KOFF) & 0x80) != 0;
    CHECK(koff);
    // pitch clamps at the S-DSP limit
    e.noteOn(0, 57 + 36, 100);
    int ph = -1; for (auto& m : run(e, 0.011)) if (isReg(m, Reg::PH)) ph = regValOf(m, Reg::PH);
    CHECK(ph == 0x3F);
}

void test_scan_speed_and_freeze() {
    auto s = SessionInfo::fromJson(sessionJson(10, 8));       // 10 grains x 128 samples = 40 ms of source
    Engine e; e.setSession(s);
    e.p.voices = 1; e.p.scanMode = 0; e.p.speed = 0.1;         // 0.1x: whole source takes 0.4 s
    run(e, 0.01);
    e.noteOn(0, 57, 100);
    std::vector<int> srcn;
    for (auto& m : run(e, 0.8)) if (isReg(m, Reg::SRCN, 7)) srcn.push_back(regValOf(m, Reg::SRCN));
    CHECK(srcn.size() >= 18 && srcn.size() <= 22);             // ~2 passes over 10 grains (+ note-on)
    CHECK(srcn[1] == 11 && srcn[9] == 19 && srcn[10] == 10);    // in order, then wraps
    e.p.speed = 0;                                             // freeze
    int n = 0; for (auto& m : run(e, 2.0)) n += isReg(m, Reg::SRCN);
    CHECK(n == 0);
    e.p.scanMode = 3; e.p.position = 0.55;                     // manual: the knob picks the grain
    int last = -1; for (auto& m : run(e, 0.05)) if (isReg(m, Reg::SRCN, 7)) last = regValOf(m, Reg::SRCN);
    CHECK(last == 15);
}

void test_echo_safety() {
    auto s = SessionInfo::fromJson(sessionJson(4, 8, 4));
    Engine e; e.setSession(s);
    e.p.echo = true; e.p.delay = 12;                           // more than the reserve (4)
    std::vector<MidiMsg> out = run(e, 0.1);
    int edl = -1, esa = -1;
    for (auto& m : out) {
        if (m.data[1] == 90) edl = m.data[2] >> 3;
        if (isReg(m, Reg::ESA)) esa = regValOf(m, Reg::ESA);
    }
    CHECK(edl == 4 && esa == (s.echoStart() >> 8));             // clamped to the reserve, parked in it
    // runaway feedback is tamed unless "scream" is on
    e.p.firPreset = FIR_RESONANT; e.p.feedback = 1.0;
    run(e, 0.05);
    CHECK(e.loopGain() <= 0.971);
    e.p.scream = true; run(e, 0.05);
    CHECK(e.loopGain() > 1.0);
    e.p.scream = false;
    // freeze: taps 127,2 and EFB 127, input cut
    e.p.freeze = true;
    std::map<int, int> fir;
    int efb = -1, eon = -1;
    for (auto& m : run(e, 0.1)) {
        for (int k = 0; k < 8; k++) if (isReg(m, Reg(int(Reg::FIR0) + k))) fir[k] = regValOf(m, Reg(int(Reg::FIR0) + k));
        if (isReg(m, Reg::EFB)) efb = regValOf(m, Reg::EFB);
        if (isReg(m, Reg::EON)) eon = regValOf(m, Reg::EON);
    }
    (void)efb;
    auto& sc = e.scheduler();     // what the cart now holds (repeats of the same value aren't resent)
    CHECK(fir[0] == 127 && fir[1] == 2 && eon == 0);
    CHECK(sc.lastValue(Reg::EFB) == 127 && sc.lastValue(Reg::FIR0) == 127 && sc.lastValue(Reg::FIR1) == 2);
    for (int k = 2; k < 8; k++) CHECK(sc.lastValue(Reg(int(Reg::FIR0) + k)) == 0);
    // glitch: random EDL jumps, never above the reserve
    e.p.freeze = false; e.p.glitch = 1.0;
    std::set<int> seen;
    for (auto& m : run(e, 2.0)) if (m.data[1] == 90) seen.insert(m.data[2] >> 3);
    CHECK(seen.size() >= 3 && *seen.rbegin() <= 4 && *seen.begin() >= 1);
}

void test_corrode_sequencing() {
    auto s = SessionInfo::fromJson(sessionJson(2, 8, 6));
    const SlotInfo* big = s.bySlot(200);                       // 600 blocks = 5400 bytes
    Engine e; e.setSession(s);
    e.p.echo = true; e.p.delay = 6;
    e.p.source = 1;                                            // sources: [group, slot 200]
    run(e, 0.2);
    e.noteOn(0, 60, 100);
    run(e, 0.05);
    e.p.corrode = true;
    const double sr = 48000;
    uint64_t t = 0, tEdl = 0, tEsa = 0;
    int edl = -1, esa = -1;
    for (int b = 0; b < 200; b++) {
        for (auto& m : e.process(512, sr)) {
            if (m.data[1] == 90 && edl < 0) { edl = m.data[2] >> 3; tEdl = t + m.offset; }
            if (isReg(m, Reg::ESA) && esa < 0) { esa = regValOf(m, Reg::ESA); tEsa = t + m.offset; }
        }
        t += 512;
    }
    CHECK(edl >= 0 && esa >= 0);
    CHECK(tEsa >= tEdl + uint64_t(0.3 * sr) - 512);             // 300 ms after shrinking EDL
    uint32_t start = uint32_t(esa) << 8, end = start + uint32_t(edl ? edl * 2048 : 4);
    CHECK(start >= big->addr && end <= big->addr + uint32_t(big->size));   // stays inside the sample
    // switching corrode off moves ESA home before restoring the delay
    e.p.corrode = false;
    t = 0; tEdl = tEsa = 0; edl = esa = -1;
    for (int b = 0; b < 200; b++) {
        for (auto& m : e.process(512, sr)) {
            if (m.data[1] == 90 && edl < 0) { edl = m.data[2] >> 3; tEdl = t + m.offset; }
            if (isReg(m, Reg::ESA) && esa < 0) { esa = regValOf(m, Reg::ESA); tEsa = t + m.offset; }
        }
        t += 512;
    }
    CHECK(esa == (s.echoStart() >> 8) && edl == 6 && tEdl > tEsa);
}

void test_passthrough_and_release() {
    Engine e; e.setSession(SessionInfo::fromJson(sessionJson(2)));
    e.p.engine = false;
    run(e, 0.02);
    e.noteOn(3, 64, 90);
    e.controller(3, 1, 100);
    auto out = run(e, 0.011);
    CHECK(out.size() == 2 && out[0] == MidiMsg::make(0x93, 64, 90) && out[1] == MidiMsg::make(0xB3, 1, 100));
    e.p.engine = true; run(e, 0.02);
    CHECK(e.reservedMask() == 0xC0);
    e.shutdown();
    auto o = run(e, 0.011);
    CHECK(!o.empty() && o[0].data[1] == 99 && o[2].data[2] == 0 && o[3].data[2] == 0);
}

void test_corrode_with_glitch_stays_in_small_sample() {
    // grains of 120 blocks = 1080 bytes: corrode can only use EDL 0 (4 bytes) inside them
    auto s = SessionInfo::fromJson(sessionJson(3, 120, 6));
    Engine e; e.setSession(s);
    e.p.echo = true; e.p.delay = 6; e.p.glitch = 1.0; e.p.speed = 0;
    run(e, 0.1);
    e.noteOn(0, 57, 100);
    run(e, 0.05);
    e.p.corrode = true;
    int esa = -1, maxEdlAfterEsa = -1, curEdl = -1;     // the delay in effect, not just the last message
    for (auto& m : run(e, 3.0)) {
        if (m.data[1] == 90) curEdl = m.data[2] >> 3;
        if (isReg(m, Reg::ESA)) esa = regValOf(m, Reg::ESA);
        if (esa >= 0) maxEdlAfterEsa = std::max(maxEdlAfterEsa, curEdl);
    }
    const SlotInfo* g = s.bySlot(10);
    CHECK(esa >= int((g->addr + 255) >> 8) && (uint32_t(esa) << 8) + 4 <= g->addr + uint32_t(g->size));
    CHECK(maxEdlAfterEsa <= 0);          // glitch must not grow the buffer past the sample
}

void test_force_echo_writes() {
    Engine e; e.setSession(SessionInfo::fromJson(sessionJson(2)));
    e.p.echo = true; e.p.forceEchoWrites = true;
    int flg = 0, val = -1;
    for (auto& m : run(e, 1.0)) if (isReg(m, Reg::FLG)) { flg++; val = regValOf(m, Reg::FLG); }
    CHECK(flg == 1 && val == 0);                              // sent once, echo writes enabled
    Engine q; q.setSession(SessionInfo::fromJson(sessionJson(2))); q.p.echo = true;
    int none = 0; for (auto& m : run(q, 0.5)) none += isReg(m, Reg::FLG);
    CHECK(none == 0);                                         // never touched unless asked
}

void test_fir_design() {
    for (double tone : {0.0, 0.3, 0.7, 1.0}) {
        Fir f = firDesign(tone, 0);
        CHECK(std::abs(f.sum() - 127) <= 4);                    // ~unity at DC
        if (tone < 0.5) CHECK(f.gainAt(0.45) < 0.5);            // dark designs cut the top
    }
    Fir r = firDesign(0.4, 1.0);
    CHECK(r.peakGain() > firDesign(0.4, 0).peakGain());          // resonance adds a peak
    Fir fz; fz.taps = {127, 2, 0, 0, 0, 0, 0, 0};
    CHECK(std::abs(fz.peakGain() * 127 / 128 - 0.99994) < 1e-4);
}

int main() {
    test_encoding(); test_session(); test_scheduler(); test_note_on_sequence();
    test_scan_speed_and_freeze(); test_echo_safety(); test_corrode_sequencing();
    test_passthrough_and_release(); test_fir_design(); test_force_echo_writes(); test_corrode_with_glitch_stays_in_small_sample();
    std::printf("%d checks, %d failures\n", checks, fails);
    return fails ? 1 : 0;
}
