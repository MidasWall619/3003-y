// smpak_sim: run the plug-in engine offline.
//   smpak_sim SESSION.json SCRIPT.txt [--rate 48000] [--block 512]   -> trace on stdout
//   smpak_sim SESSION.json --plan                                     -> slot addresses
// Script lines (time in seconds):  "<t> noteon <note> <vel>", "<t> noteoff <note>",
//   "<t> bend <0-16383>", "<t> set <param> <value>", "<t> end"
// Trace lines: "<sample> <hex bytes>"
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>

#include "../core/smpak_engine.hpp"

using namespace smpak;

static std::string slurp(const char* path) {
    std::ifstream f(path, std::ios::binary);
    if (!f) throw std::runtime_error(std::string("can't open ") + path);
    std::stringstream ss; ss << f.rdbuf(); return ss.str();
}

static void setParam(Params& p, const std::string& k, double v) {
    std::map<std::string, std::function<void(double)>> m = {
        {"engine", [&](double x) { p.engine = x != 0; }}, {"source", [&](double x) { p.source = int(x); }},
        {"scan", [&](double x) { p.scanMode = int(x); }}, {"speed", [&](double x) { p.speed = x; }},
        {"position", [&](double x) { p.position = x; }}, {"spray", [&](double x) { p.spray = x; }},
        {"voices", [&](double x) { p.voices = int(x); }}, {"volume", [&](double x) { p.volume = x; }},
        {"pan", [&](double x) { p.pan = x; }}, {"bendrange", [&](double x) { p.bendRange = x; }},
        {"attack", [&](double x) { p.attack = int(x); }}, {"decay", [&](double x) { p.decay = int(x); }},
        {"sl", [&](double x) { p.sustainLevel = int(x); }}, {"sr", [&](double x) { p.sustainRate = int(x); }},
        {"echo", [&](double x) { p.echo = x != 0; }}, {"delay", [&](double x) { p.delay = int(x); }},
        {"feedback", [&](double x) { p.feedback = x; }}, {"wet", [&](double x) { p.wet = x; }},
        {"fir", [&](double x) { p.firPreset = int(x); }}, {"tone", [&](double x) { p.tone = x; }},
        {"res", [&](double x) { p.resonance = x; }}, {"freeze", [&](double x) { p.freeze = x != 0; }},
        {"glitch", [&](double x) { p.glitch = x; }}, {"corrode", [&](double x) { p.corrode = x != 0; }},
        {"scream", [&](double x) { p.scream = x != 0; }}, {"channel", [&](double x) { p.basicChannel = int(x); }},
        {"rate", [&](double x) { p.writeRate = x; }}, {"slot", [&](double x) { p.manualSlot = int(x); }},
        {"flg", [&](double x) { p.forceEchoWrites = x != 0; }}, {"msb", [&](double x) { p.maskInMsb = x != 0; }},
    };
    auto it = m.find(k);
    if (it == m.end()) throw std::runtime_error("unknown param " + k);
    it->second(v);
}

int main(int argc, char** argv) {
    try {
        if (argc < 3) { std::cerr << "usage: smpak_sim SESSION.json SCRIPT.txt | --plan\n"; return 2; }
        SessionInfo s = SessionInfo::fromJson(slurp(argv[1]));
        if (std::string(argv[2]) == "--plan") {
            std::cout << "silent " << s.silentAddr << " end " << s.end << " echo_start " << s.echoStart() << "\n";
            for (auto& x : s.slots) std::cout << "slot " << x.slot << " " << x.addr << " " << x.size << "\n";
            for (auto& g : s.groups) {
                std::cout << "group " << g.name;
                for (int i : g.members) std::cout << " " << s.slots[i].slot;
                std::cout << "\n";
            }
            return 0;
        }
        double rate = 48000; int block = 512;
        for (int i = 3; i + 1 < argc; i += 2) {
            if (std::string(argv[i]) == "--rate") rate = atof(argv[i + 1]);
            if (std::string(argv[i]) == "--block") block = atoi(argv[i + 1]);
        }
        struct Ev { double t; std::string cmd; std::vector<std::string> a; };
        std::vector<Ev> evs;
        std::istringstream sc(slurp(argv[2]));
        std::string line;
        while (std::getline(sc, line)) {
            if (line.empty() || line[0] == '#') continue;
            std::istringstream ls(line); Ev e; ls >> e.t >> e.cmd;
            std::string w; while (ls >> w) e.a.push_back(w);
            evs.push_back(e);
        }
        std::stable_sort(evs.begin(), evs.end(), [](auto& a, auto& b) { return a.t < b.t; });
        Engine eng;
        eng.setSession(s);
        double end = evs.empty() ? 1 : evs.back().t;
        size_t ei = 0;
        uint64_t t = 0;
        while (t / rate <= end + 1e-9) {
            while (ei < evs.size() && evs[ei].t * rate < double(t + block)) {
                auto& e = evs[ei++];
                if (e.cmd == "noteon") eng.noteOn(0, stoi(e.a[0]), stoi(e.a[1]));
                else if (e.cmd == "noteoff") eng.noteOff(0, stoi(e.a[0]));
                else if (e.cmd == "bend") eng.pitchBend(0, stoi(e.a[0]));
                else if (e.cmd == "set") setParam(eng.p, e.a[0], stod(e.a[1]));
                else if (e.cmd == "shutdown") eng.shutdown();
            }
            for (auto& m : eng.process(block, rate)) std::cout << (t + m.offset) << " " << hex(m) << "\n";
            t += uint64_t(block);
        }
        std::cerr << "writes " << eng.writesSent() << " pending " << eng.pending() << "\n";
        return 0;
    } catch (std::exception& e) {
        std::cerr << "error: " << e.what() << "\n";
        return 1;
    }
}
