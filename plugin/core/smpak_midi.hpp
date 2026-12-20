// smpak engine core: MIDI messages and Super MIDI Pak register addressing.
// Mirrors smpak/sysex.py (dsp_register_cc) so both sides agree byte for byte.
#pragma once
#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace smpak {

struct MidiMsg {
    uint32_t offset = 0;              // sample offset inside the current block
    uint8_t data[3] = {0, 0, 0};
    uint8_t size = 0;

    static MidiMsg make(uint8_t a, uint8_t b, uint8_t c, uint32_t off = 0) {
        MidiMsg m; m.data[0] = a; m.data[1] = b; m.data[2] = c; m.size = 3; m.offset = off; return m;
    }
    static MidiMsg make2(uint8_t a, uint8_t b, uint32_t off = 0) {
        MidiMsg m; m.data[0] = a; m.data[1] = b; m.size = 2; m.offset = off; return m;
    }
    bool operator==(const MidiMsg& o) const {
        return size == o.size && data[0] == o.data[0] && data[1] == o.data[1] && (size < 3 || data[2] == o.data[2]);
    }
};

// DSP registers the cart exposes over CC (pair: first CC = value*2, second = value*2+1).
enum class Reg : uint8_t {
    // per voice
    VOLL, VOLR, PL, PH, SRCN, ADSR1, ADSR2, GAIN,
    // global
    MVOLL, MVOLR, EVOLL, EVOLR, KON, KOFF, FLG, PMON, NON, EON, DIR, ESA, EFB,
    FIR0, FIR1, FIR2, FIR3, FIR4, FIR5, FIR6, FIR7,
    COUNT
};

inline bool isVoiceReg(Reg r) { return r <= Reg::GAIN; }

inline std::array<uint8_t, 2> regCCs(Reg r) {
    switch (r) {
    case Reg::VOLL: return {16, 48};  case Reg::VOLR: return {17, 49};
    case Reg::PL: return {18, 50};    case Reg::PH: return {19, 51};
    case Reg::SRCN: return {20, 52};  case Reg::ADSR1: return {21, 53};
    case Reg::ADSR2: return {22, 54}; case Reg::GAIN: return {23, 55};
    case Reg::MVOLL: return {24, 56}; case Reg::MVOLR: return {25, 57};
    case Reg::EVOLL: return {26, 58}; case Reg::EVOLR: return {27, 59};
    case Reg::KON: return {28, 60};   case Reg::KOFF: return {29, 61};
    case Reg::FLG: return {30, 62};   case Reg::PMON: return {14, 46};
    case Reg::NON: return {15, 47};   case Reg::EON: return {31, 63};
    case Reg::DIR: return {80, 88};   case Reg::ESA: return {3, 35};
    case Reg::EFB: return {9, 41};
    default: {
        int k = int(r) - int(Reg::FIR0);
        return {uint8_t(104 + k), uint8_t(112 + k)};
    }
    }
}

inline const char* regName(Reg r) {
    static const char* names[] = {"VOLL", "VOLR", "PL", "PH", "SRCN", "ADSR1", "ADSR2", "GAIN",
        "MVOLL", "MVOLR", "EVOLL", "EVOLR", "KON", "KOFF", "FLG", "PMON", "NON", "EON", "DIR", "ESA", "EFB",
        "FIR0", "FIR1", "FIR2", "FIR3", "FIR4", "FIR5", "FIR6", "FIR7"};
    return names[int(r)];
}

// Raw Control Change that writes `value` (0-255) to a DSP register.
// basicChannel is 0-based; voice registers go to basicChannel + voice.
inline MidiMsg regWrite(Reg r, uint8_t value, int basicChannel, int voice = 0, uint32_t off = 0) {
    int ch = isVoiceReg(r) ? basicChannel + voice : basicChannel;
    auto cc = regCCs(r);
    return MidiMsg::make(uint8_t(0xB0 | (ch & 15)), cc[value & 1], uint8_t(value >> 1), off);
}

inline MidiMsg cc(int channel, uint8_t num, uint8_t val, uint32_t off = 0) {
    return MidiMsg::make(uint8_t(0xB0 | (channel & 15)), num & 0x7F, val & 0x7F, off);
}

// NRPN with a 14-bit value (CC99/98 select, CC6/38 data).
inline std::vector<MidiMsg> nrpn(int channel, int param, int value14, uint32_t off = 0) {
    return {cc(channel, 99, uint8_t(param >> 7), off), cc(channel, 98, uint8_t(param & 0x7F), off),
            cc(channel, 6, uint8_t((value14 >> 7) & 0x7F), off), cc(channel, 38, uint8_t(value14 & 0x7F), off)};
}

// NRPN#4 voice reservation. The docs don't say which data byte holds the 8 bits,
// so both conventions are offered (the plug-in has a switch for it).
inline std::vector<MidiMsg> reserveVoices(int basicChannel, uint8_t mask, bool maskInMsb = false) {
    int v14 = maskInMsb ? (int(mask) << 6) : int(mask);   // MSB-mode: 8 bits in the top of the 14-bit word
    return nrpn(basicChannel, 4, v14);
}

// Echo delay (EDL 0-15) is a synth CC: EDL = CC90 value >> 3.
inline MidiMsg echoDelay(int basicChannel, int edl, uint32_t off = 0) {
    return cc(basicChannel, 90, uint8_t((edl & 15) << 3), off);
}

inline std::string hex(const MidiMsg& m) {
    static const char* d = "0123456789ABCDEF";
    std::string s;
    for (int i = 0; i < m.size; i++) {
        if (i) s += ' ';
        s += d[m.data[i] >> 4]; s += d[m.data[i] & 15];
    }
    return s;
}

}  // namespace smpak
