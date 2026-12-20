// smpak engine core: read a smpak session (.json) and lay it out in ARAM exactly
// like smpak/session.py's Session.plan(), so the plug-in knows every sample's
// address (needed to aim the echo buffer safely) and which slots form groups.
#pragma once
#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstring>
#include <cstdint>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace smpak {

// ------------------------------------------------------------------ minimal JSON
struct Json {
    enum Type { Null, Bool, Num, Str, Arr, Obj } type = Null;
    bool b = false;
    double n = 0;
    std::string s;
    std::vector<Json> a;
    std::vector<std::pair<std::string, Json>> o;

    const Json* get(const std::string& k) const {
        for (auto& kv : o) if (kv.first == k) return &kv.second;
        return nullptr;
    }
    double num(const std::string& k, double def) const {
        auto* v = get(k); return v && v->type == Num ? v->n : def;
    }
    bool isNull(const std::string& k) const { auto* v = get(k); return !v || v->type == Null; }
    std::string str(const std::string& k, const std::string& def = "") const {
        auto* v = get(k); return v && v->type == Str ? v->s : def;
    }
};

class JsonParser {
public:
    explicit JsonParser(const std::string& t) : t_(t) {}
    Json parse() { Json v = value(); ws(); if (i_ != t_.size()) fail("trailing data"); return v; }

private:
    const std::string& t_;
    size_t i_ = 0;
    [[noreturn]] void fail(const char* m) { throw std::runtime_error(std::string("session JSON: ") + m); }
    void ws() { while (i_ < t_.size() && (t_[i_] == ' ' || t_[i_] == '\n' || t_[i_] == '\r' || t_[i_] == '\t')) i_++; }
    bool lit(const char* w) {
        size_t n = std::char_traits<char>::length(w);
        if (t_.compare(i_, n, w) == 0) { i_ += n; return true; }
        return false;
    }
    Json value() {
        ws();
        if (i_ >= t_.size()) fail("unexpected end");
        Json v;
        char c = t_[i_];
        if (c == '{') {
            v.type = Json::Obj; i_++; ws();
            if (t_[i_] == '}') { i_++; return v; }
            for (;;) {
                ws(); Json k = value(); if (k.type != Json::Str) fail("object key");
                ws(); if (t_[i_++] != ':') fail("expected :");
                v.o.emplace_back(k.s, value()); ws();
                if (t_[i_] == ',') { i_++; continue; }
                if (t_[i_] == '}') { i_++; return v; }
                fail("expected , or }");
            }
        }
        if (c == '[') {
            v.type = Json::Arr; i_++; ws();
            if (t_[i_] == ']') { i_++; return v; }
            for (;;) {
                v.a.push_back(value()); ws();
                if (t_[i_] == ',') { i_++; continue; }
                if (t_[i_] == ']') { i_++; return v; }
                fail("expected , or ]");
            }
        }
        if (c == '"') {
            v.type = Json::Str; i_++;
            while (i_ < t_.size() && t_[i_] != '"') {
                char ch = t_[i_++];
                if (ch == '\\') {
                    char e = t_[i_++];
                    switch (e) {
                    case 'n': v.s += '\n'; break; case 't': v.s += '\t'; break;
                    case 'r': v.s += '\r'; break; case 'b': v.s += '\b'; break; case 'f': v.s += '\f'; break;
                    case 'u': {
                        unsigned cp = std::stoul(t_.substr(i_, 4), nullptr, 16); i_ += 4;
                        if (cp < 0x80) v.s += char(cp);
                        else if (cp < 0x800) { v.s += char(0xC0 | (cp >> 6)); v.s += char(0x80 | (cp & 63)); }
                        else { v.s += char(0xE0 | (cp >> 12)); v.s += char(0x80 | ((cp >> 6) & 63)); v.s += char(0x80 | (cp & 63)); }
                        break;
                    }
                    default: v.s += e;
                    }
                } else v.s += ch;
            }
            if (i_ >= t_.size()) fail("unterminated string");
            i_++;
            return v;
        }
        if (lit("true")) { v.type = Json::Bool; v.b = true; return v; }
        if (lit("false")) { v.type = Json::Bool; return v; }
        if (lit("null")) return v;
        size_t start = i_;
        while (i_ < t_.size() && (isdigit((unsigned char)t_[i_]) || strchr("+-.eE", t_[i_]))) i_++;
        if (start == i_) fail("unexpected character");
        v.type = Json::Num; v.n = std::stod(t_.substr(start, i_ - start));
        return v;
    }
};

inline std::vector<uint8_t> base64Decode(const std::string& in) {
    static int T[256];
    static bool init = false;
    if (!init) {
        for (int& x : T) x = -1;
        const char* a = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        for (int i = 0; i < 64; i++) T[(unsigned char)a[i]] = i;
        init = true;
    }
    std::vector<uint8_t> out;
    uint32_t val = 0;
    int bits = -8;
    for (unsigned char c : in) {
        if (T[c] < 0) continue;
        val = ((val << 6) | uint32_t(T[c])) & 0xFFFFFFu; bits += 6;
        if (bits >= 0) { out.push_back(uint8_t((val >> bits) & 0xFF)); bits -= 8; }
    }
    return out;
}

// ------------------------------------------------------------------ session
struct SlotInfo {
    int slot = 0;
    std::string name;
    double root = 60.0;
    int size = 0;                 // BRR bytes
    int loopBlock = -1;
    std::string group;
    int groupIndex = 0;
    uint32_t addr = 0;            // filled by plan()
    std::vector<uint8_t> brr;
    bool looped() const { return loopBlock >= 0; }
    double nativeSeconds() const { return size / 9 * 16 / 32000.0; }
};

struct Group {
    std::string name;
    std::vector<int> members;     // indices into SessionInfo::slots, in group order
};

struct SessionInfo {
    static constexpr int DIR_BYTES = 1024;
    static constexpr int TOP_GUARD = 0xFFC0;
    int dirPage = 2;
    int echoReserveEdl = 4;
    std::vector<SlotInfo> slots;  // sorted by slot number
    std::vector<Group> groups;
    uint32_t silentAddr = 0, end = 0;

    int echoBytes() const { return std::max(echoReserveEdl * 0x800, 0x100); }
    int echoStart() const { return (TOP_GUARD - echoBytes()) & 0xFF00; }
    int dirAddr() const { return dirPage << 8; }

    const SlotInfo* bySlot(int s) const {
        for (auto& x : slots) if (x.slot == s) return &x;
        return nullptr;
    }

    // Same algorithm as Session.plan(): directory, silent block, samples in slot order, dedupe identical data.
    void plan() {
        silentAddr = uint32_t(dirAddr() + DIR_BYTES);
        uint32_t a = silentAddr + 9;
        std::map<std::vector<uint8_t>, uint32_t> seen;
        for (auto& s : slots) {
            auto it = seen.find(s.brr);
            if (it != seen.end()) { s.addr = it->second; continue; }
            s.addr = a; seen[s.brr] = a; a += uint32_t(s.brr.size());
        }
        end = a;
    }

    static SessionInfo fromJson(const std::string& text) {
        Json j = JsonParser(text).parse();
        SessionInfo si;
        si.dirPage = int(j.num("dir_page", 2));
        si.echoReserveEdl = int(j.num("echo_reserve_edl", 4));
        if (auto* arr = j.get("slots"); arr && arr->type == Json::Arr) {
            for (auto& s : arr->a) {
                SlotInfo x;
                x.slot = int(s.num("slot", 0));
                x.name = s.str("name");
                x.root = s.num("root", 60);
                x.brr = base64Decode(s.str("brr_b64"));
                x.size = int(x.brr.size());
                x.loopBlock = s.isNull("loop_block") ? -1 : int(s.num("loop_block", -1));
                x.group = s.str("group");
                x.groupIndex = s.isNull("group_index") ? 0 : int(s.num("group_index", 0));
                si.slots.push_back(std::move(x));
            }
        }
        std::sort(si.slots.begin(), si.slots.end(), [](auto& a, auto& b) { return a.slot < b.slot; });
        std::map<std::string, std::vector<int>> g;
        for (int i = 0; i < int(si.slots.size()); i++)
            if (!si.slots[i].group.empty()) g[si.slots[i].group].push_back(i);
        for (auto& [name, idx] : g) {
            std::sort(idx.begin(), idx.end(), [&](int a, int b) {
                auto& A = si.slots[a]; auto& B = si.slots[b];
                return A.groupIndex != B.groupIndex ? A.groupIndex < B.groupIndex : A.slot < B.slot;
            });
            si.groups.push_back({name, idx});
        }
        si.plan();
        return si;
    }
};

}  // namespace smpak
