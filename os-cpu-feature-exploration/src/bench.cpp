// bench: microbenchmarks for CPU placement (affinity, SMT, CCX/L3) and page size (4 KiB vs 2 MiB).
// One binary, several subcommands; each prints one JSON object per measurement on stdout.
//
//   bench topo                                  logical CPU -> physical core, L3 group
//   bench clock      --cpu C                    core clock from a chain of dependent adds
//   bench pingpong   --a A --b B                one-way cache-line transfer latency between two CPUs
//   bench chase      --ws BYTES --pages 4k|2m --mode line|page|gather --cpu C
//   bench stream     --ws BYTES --pages 4k|2m --cpu C
//   bench alloc      --ws BYTES --pages 4k|2m --cpu C
//   bench pair       --cpus A,B --ws BYTES --pages 4k|2m     (B = -1: solo)
//   bench neighbor   --victim-cpu V|-1 --victim chase|alu --hog-cpu H|-1 --hog spin|stream
//   bench hugecheck                             can this process get 2 MiB pages?
//   bench selftest                              correctness checks (exit code 1 on failure)
#include "platform.hpp"
#include <atomic>
#include <cinttypes>
#include <cmath>
#include <set>
#include <sstream>
#include <thread>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

using namespace plat;

// ---------------------------------------------------------------- small utilities
struct Args {
    std::map<std::string, std::string> m;
    Args(int argc, char** argv, int from) {
        for (int i = from; i < argc; i++) {
            std::string k = argv[i];
            if (k.rfind("--", 0) == 0) {
                std::string v = (i + 1 < argc && std::string(argv[i + 1]).rfind("--", 0) != 0) ? argv[++i] : "1";
                m[k.substr(2)] = v;
            }
        }
    }
    std::string s(const std::string& k, const std::string& d) const { auto it = m.find(k); return it == m.end() ? d : it->second; }
    double d(const std::string& k, double def) const { auto it = m.find(k); return it == m.end() ? def : atof(it->second.c_str()); }
    long long i(const std::string& k, long long def) const { auto it = m.find(k); return it == m.end() ? def : parse_size(it->second); }
    static long long parse_size(const std::string& v) {   // accepts 4096, 64K, 8M, 1G
        char* e; double x = strtod(v.c_str(), &e);
        switch (*e) { case 'k': case 'K': x *= 1024; break; case 'm': case 'M': x *= 1024 * 1024; break;
                      case 'g': case 'G': x *= 1024.0 * 1024 * 1024; break; default: break; }
        return (long long)x;
    }
};

struct Json {   // minimal JSON object writer
    std::ostringstream o; bool first = true;
    Json() { o << "{"; }
    Json& key(const std::string& k) { o << (first ? "" : ",") << "\"" << k << "\":"; first = false; return *this; }
    Json& kv(const std::string& k, const std::string& v) {
        key(k); o << "\"";
        for (char c : v) { if (c == '"' || c == '\\') o << '\\'; o << (c == '\n' ? ' ' : c); }
        o << "\""; return *this;
    }
    Json& kv(const std::string& k, const char* v) { return kv(k, std::string(v)); }
    Json& kv(const std::string& k, double v) { key(k); if (std::isfinite(v)) o << v; else o << "null"; return *this; }
    Json& kv(const std::string& k, long long v) { key(k); o << v; return *this; }
    Json& kv(const std::string& k, int v) { return kv(k, (long long)v); }
    Json& kv(const std::string& k, uint64_t v) { return kv(k, (long long)v); }
    Json& kv(const std::string& k, bool v) { key(k); o << (v ? "true" : "false"); return *this; }
    template <class T> Json& arr(const std::string& k, const std::vector<T>& v) {
        key(k); o << "[";
        for (size_t j = 0; j < v.size(); j++) o << (j ? "," : "") << v[j];
        o << "]"; return *this;
    }
    std::string str() { return o.str() + "}"; }
    void print() { std::string s = str(); printf("%s\n", s.c_str()); fflush(stdout); }
};

struct Rng {   // xorshift64*
    uint64_t s;
    explicit Rng(uint64_t seed) : s(seed * 0x9E3779B97F4A7C15ULL + 1) {}
    uint64_t next() { s ^= s >> 12; s ^= s << 25; s ^= s >> 27; return s * 0x2545F4914F6CDD1DULL; }
    uint64_t below(uint64_t n) { return next() % n; }
};

static Pages parse_pages(const std::string& s) { return s == "2m" || s == "huge" ? Pages::Huge : Pages::Small; }
static const char* pages_name(Pages p) { return p == Pages::Huge ? "2m" : "4k"; }

static double median(std::vector<double> v) {
    if (v.empty()) return NAN;
    std::sort(v.begin(), v.end());
    size_t n = v.size();
    return n % 2 ? v[n / 2] : 0.5 * (v[n / 2 - 1] + v[n / 2]);
}

struct SpinBarrier {   // reusable barrier for a fixed number of threads (C++17, no std::barrier)
    std::atomic<int> count{0}, gen{0}; int n;
    explicit SpinBarrier(int n_) : n(n_) {}
    void wait() {
        int g = gen.load();
        if (count.fetch_add(1) + 1 == n) { count = 0; gen.fetch_add(1); }
        else while (gen.load() == g) std::this_thread::yield();
    }
};

static void touch_all(const Buffer& b) { memset(b.p, 0, b.bytes); }

// ---------------------------------------------------------------- core clock
#define REP10(x) x x x x x x x x x x
#define REP100(x) REP10(REP10(x))
static double measure_ghz(int samples = 5) {
    std::vector<double> g;
    for (int s = 0; s < samples; s++) {
        uint64_t x = 0, one = 1;
        const long N = 400000;   // 4e7 dependent adds, about 10 ms at 4 GHz
        double t0 = now_s();
        for (long i = 0; i < N; i++) { asm volatile(REP100("add %1, %0\n\t") : "+r"(x) : "r"(one)); }
        double t = now_s() - t0;
        g.push_back(N * 100.0 / t / 1e9);
    }
    return median(g);
}

// ---------------------------------------------------------------- pointer-chase chain
// Sattolo's algorithm: a uniformly random permutation that is a single cycle, so a walk visits every
// node before returning to the start and the hardware prefetcher cannot predict the next address.
static std::vector<uint32_t> sattolo(size_t n, uint64_t seed) {
    std::vector<uint32_t> a(n);
    for (size_t i = 0; i < n; i++) a[i] = (uint32_t)i;
    Rng r(seed);
    for (size_t i = n - 1; i > 0; i--) std::swap(a[i], a[r.below(i)]);
    return a;
}

struct Chain { char* start = nullptr; size_t nodes = 0; };

// line mode: one node per 64-byte line of the first `ws` bytes.
// page mode: one node per 4 KiB page, at a random line inside the page. A fixed offset would map every node to
// the same few cache sets and add conflict misses that have nothing to do with the TLB.
static Chain build_chain(char* base, size_t ws, bool page_mode, uint64_t seed) {
    Chain c;
    size_t stride = page_mode ? 4096 : 64;
    c.nodes = ws / stride;
    if (c.nodes < 2) c.nodes = 2;
    std::vector<uint32_t> perm = sattolo(c.nodes, seed);
    std::vector<uint16_t> off(c.nodes, 0);
    if (page_mode) { Rng r(seed ^ 0xABCDEF); for (auto& o : off) o = (uint16_t)(r.below(64) * 64); }
    auto addr = [&](size_t i) { return base + i * stride + off[i]; };
    for (size_t i = 0; i < c.nodes; i++) *(char**)addr(i) = addr(perm[i]);
    c.start = addr(0);
    return c;
}

static inline char* chase(char* p, uint64_t hops) {
    for (uint64_t i = 0; i < hops; i += 8) {
        p = *(char**)p; p = *(char**)p; p = *(char**)p; p = *(char**)p;
        p = *(char**)p; p = *(char**)p; p = *(char**)p; p = *(char**)p;
    }
    return p;
}
static volatile uintptr_t g_sink;

// Walk exactly `nodes` hops: the chain is correct iff we are back at the start then and not before.
static bool verify_cycle(const Chain& c) {
    char* p = c.start;
    for (size_t i = 1; i < c.nodes; i++) { p = *(char**)p; if (p == c.start) return false; }
    return *(char**)p == c.start;
}

static uint64_t hops_for(char*& p, double min_time) {
    uint64_t h = 1 << 14;
    for (;;) {
        double t0 = now_s(); p = chase(p, h); double t = now_s() - t0;
        if (t > 0.02 || h > (1ull << 34)) return std::max<uint64_t>(8, uint64_t(h * min_time / t) / 8 * 8);
        h *= 4;
    }
}

// ---------------------------------------------------------------- workloads used as victims and hogs
// Eight independent integer chains: throughput-bound on the core's ALUs (sensitive to an SMT sibling).
// The empty asm keeps the compiler from vectorizing or folding the chains.
static uint64_t alu_work(uint64_t iters, uint64_t seed) {
    uint64_t a = seed, b = seed + 1, c = seed + 2, d = seed + 3, e = seed + 4, f = seed + 5, g = seed + 6, h = seed + 7;
    for (uint64_t i = 0; i < iters; i++) {
        a = (a ^ (a >> 7)) + i; b = (b ^ (b >> 5)) + i; c = (c ^ (c >> 3)) + i; d = (d ^ (d >> 9)) + i;
        e = (e ^ (e >> 6)) + i; f = (f ^ (f >> 4)) + i; g = (g ^ (g >> 8)) + i; h = (h ^ (h >> 2)) + i;
        asm volatile("" : "+r"(a), "+r"(b), "+r"(c), "+r"(d), "+r"(e), "+r"(f), "+r"(g), "+r"(h));
    }
    return a ^ b ^ c ^ d ^ e ^ f ^ g ^ h;
}

static void stream_rmw(uint64_t* x, size_t n) {   // read-modify-write sweep: evicts caches, uses DRAM bandwidth
    for (size_t i = 0; i < n; i += 8) {
        x[i] += 1; x[i + 1] += 1; x[i + 2] += 1; x[i + 3] += 1; x[i + 4] += 1; x[i + 5] += 1; x[i + 6] += 1; x[i + 7] += 1;
    }
}

struct Hog {
    std::atomic<bool> stop{false}, ready{false};
    std::atomic<bool> pinned_ok{true};
    std::thread th;
    void start(int cpu, const std::string& kind, size_t ws) {
        th = std::thread([this, cpu, kind, ws] {
            if (cpu >= 0 && !pin_current_thread(cpu)) pinned_ok = false;
            if (kind == "stream") {
                Buffer b = alloc_buffer(ws, Pages::Small); touch_all(b);
                uint64_t* x = (uint64_t*)b.p; size_t n = b.bytes / 8, chunk = 1 << 16;
                ready = true;
                size_t pos = 0;
                while (!stop.load(std::memory_order_relaxed)) { stream_rmw(x + pos, chunk); pos = (pos + chunk) % n; }
                free_buffer(b);
            } else {
                ready = true;
                uint64_t s = 1;
                while (!stop.load(std::memory_order_relaxed)) s = alu_work(1 << 14, s);
                g_sink = s;
            }
        });
        while (!ready) std::this_thread::yield();
        double t0 = now_s(); while (now_s() - t0 < 0.05) {}   // let it reach steady state
    }
    void finish() { if (th.joinable()) { stop = true; th.join(); } }
};

// ---------------------------------------------------------------- subcommands
static int cmd_topo(const Args&) {
    auto t = topology();
    Json j; j.kv("exp", "topo").kv("ncpu", (int)t.size());
    std::vector<int> core, l3;
    for (auto& c : t) { core.push_back(c.core); l3.push_back(c.l3); }
    j.arr("core", core).arr("l3", l3).kv("timer", timer_desc()).kv("huge_status", huge_page_status());
    j.print();
    return 0;
}

static int cmd_clock(const Args& a) {
    int cpu = (int)a.i("cpu", -1);
    bool ok = cpu < 0 || pin_current_thread(cpu);
    Json j; j.kv("exp", "clock").kv("cpu", cpu).kv("pinned", ok).kv("ghz", measure_ghz((int)a.i("samples", 7)));
    j.print();
    return 0;
}

static int cmd_pingpong(const Args& a) {
    int ca = (int)a.i("a", 0), cb = (int)a.i("b", 1);
    long iters = (long)a.i("iters", 100000);
    int samples = (int)a.i("samples", 5);
    struct alignas(64) Line { std::atomic<uint64_t> v{0}; char pad[56]; };
    static Line line;
    line.v = 0;
    const uint64_t total = uint64_t(iters) * (samples + 1);   // +1 warm-up block
    std::atomic<bool> b_ok{true};
    std::thread tb([&] {
        if (!pin_current_thread(cb)) b_ok = false;
        for (uint64_t k = 0; k < total; k++) {
            while (line.v.load(std::memory_order_acquire) != 2 * k + 1) {}
            line.v.store(2 * k + 2, std::memory_order_release);
        }
    });
    bool a_ok = pin_current_thread(ca);
    std::vector<double> ns;
    uint64_t k = 0;
    for (int s = 0; s <= samples; s++) {
        double t0 = now_s();
        for (long i = 0; i < iters; i++, k++) {
            while (line.v.load(std::memory_order_acquire) != 2 * k) {}
            line.v.store(2 * k + 1, std::memory_order_release);
        }
        while (line.v.load(std::memory_order_acquire) != 2 * k) {}
        double t = now_s() - t0;
        if (s > 0) ns.push_back(t / (2.0 * iters) * 1e9);   // round trip = 2 one-way transfers
    }
    tb.join();
    bool counter_ok = line.v.load() == 2 * total;
    Json j; j.kv("exp", "pingpong").kv("a", ca).kv("b", cb).kv("pinned", a_ok && b_ok.load())
        .kv("counter_ok", counter_ok).arr("ns", ns);
    j.print();
    return counter_ok ? 0 : 1;
}

static int cmd_chase(const Args& a) {
    size_t ws = (size_t)a.i("ws", 64 * MiB);
    Pages pk = parse_pages(a.s("pages", "4k"));
    std::string mode = a.s("mode", "line");
    int cpu = (int)a.i("cpu", -1), samples = (int)a.i("samples", 5);
    double min_time = a.d("min-time", 0.2);
    uint64_t seed = (uint64_t)a.i("seed", 42);
    bool pinned = cpu < 0 || pin_current_thread(cpu);
    PerfCtl perf;

    Json j; j.kv("exp", "chase").kv("mode", mode).kv("ws", (long long)ws).kv("pages", pages_name(pk)).kv("cpu", cpu);
    double t0 = now_s();
    Buffer b = alloc_buffer(ws, pk);
    double t_alloc = now_s() - t0;
    if (!b.ok) { j.kv("ok", false).kv("note", b.note); j.print(); return 2; }
    uint64_t f0 = page_faults(); t0 = now_s();
    touch_all(b);
    double t_touch = now_s() - t0; uint64_t faults = page_faults() - f0;
    double hf = huge_fraction(b);
    std::vector<double> ns;
    uint64_t timed_hops = 0;
    int verified = -1;   // -1 = not checked (too large), 0 = fail, 1 = pass
    if (mode == "gather") {
        // The flawed design kept for the AI-resilience checkpoint: independent loads from a random index array.
        size_t nodes = ws / 64, K = 1 << 20;
        std::vector<uint32_t> idx(K);
        Rng r(seed);
        for (auto& x : idx) x = (uint32_t)r.below(nodes);
        uint64_t sum = 0;
        auto pass = [&] { for (size_t k = 0; k < K; k++) sum += *(volatile uint64_t*)(b.p + size_t(idx[k]) * 64); };
        pass();
        double tc = now_s(); pass(); double per = (now_s() - tc) / K;
        int reps = std::max(1, int(min_time / std::max(per * K, 1e-9)));
        perf.enable();
        for (int s = 0; s < samples; s++) {
            double ts = now_s();
            for (int rep = 0; rep < reps; rep++) pass();
            ns.push_back((now_s() - ts) / (double(reps) * K) * 1e9);
            timed_hops += uint64_t(reps) * K;
        }
        perf.disable();
        g_sink = sum;
    } else {
        Chain c = build_chain(b.p, ws, mode == "page", seed);
        if (c.nodes <= (4u << 20)) verified = verify_cycle(c) ? 1 : 0;
        char* p = c.start;
        p = chase(p, std::min<uint64_t>(c.nodes, 4u << 20) / 8 * 8 + 8);   // warm caches and TLBs
        uint64_t h = hops_for(p, min_time);
        perf.enable();
        for (int s = 0; s < samples; s++) {
            double ts = now_s(); p = chase(p, h); ns.push_back((now_s() - ts) / double(h) * 1e9);
            timed_hops += h;
        }
        perf.disable();
        g_sink = (uintptr_t)p;
        j.kv("nodes", (long long)c.nodes);
    }
    j.kv("ok", true).kv("huge_frac", hf).kv("alloc_s", t_alloc).kv("touch_s", t_touch).kv("faults", faults)
        .kv("verified", verified).kv("pinned", pinned).kv("cpu_end", current_cpu()).kv("hops", timed_hops)
        .kv("note", b.note).arr("ns", ns);
    free_buffer(b);
    j.print();
    return verified == 0 ? 1 : 0;
}

static int cmd_stream(const Args& a) {
    size_t ws = (size_t)a.i("ws", 256 * MiB);
    Pages pk = parse_pages(a.s("pages", "4k"));
    int cpu = (int)a.i("cpu", -1), samples = (int)a.i("samples", 5);
    bool pinned = cpu < 0 || pin_current_thread(cpu);
    PerfCtl perf;
    Json j; j.kv("exp", "stream").kv("ws", (long long)ws).kv("pages", pages_name(pk)).kv("cpu", cpu);
    Buffer b = alloc_buffer(ws, pk);
    if (!b.ok) { j.kv("ok", false).kv("note", b.note); j.print(); return 2; }
    uint64_t* x = (uint64_t*)b.p; size_t n = ws / 8;
    for (size_t i = 0; i < n; i++) x[i] = i;
    double hf = huge_fraction(b);
    uint64_t expect = uint64_t(n) * uint64_t(n - 1) / 2;   // sum of 0..n-1 (mod 2^64)
    bool sum_ok = true;
    auto sweep = [&] {
        uint64_t s0 = 0, s1 = 0, s2 = 0, s3 = 0;
        for (size_t i = 0; i < n; i += 4) { s0 += x[i]; s1 += x[i + 1]; s2 += x[i + 2]; s3 += x[i + 3]; }
        return s0 + s1 + s2 + s3;
    };
    sum_ok = sweep() == expect;
    std::vector<double> gbs;
    perf.enable();
    for (int s = 0; s < samples; s++) {
        double t0 = now_s(); uint64_t r = sweep(); double t = now_s() - t0;
        if (r != expect) sum_ok = false;
        gbs.push_back(double(n) * 8 / t / 1e9);
    }
    perf.disable();
    j.kv("ok", true).kv("huge_frac", hf).kv("sum_ok", sum_ok).kv("pinned", pinned).kv("note", b.note).arr("gbs", gbs);
    free_buffer(b);
    j.print();
    return sum_ok ? 0 : 1;
}

static int cmd_alloc(const Args& a) {
    size_t ws = (size_t)a.i("ws", 1 * GiB);
    Pages pk = parse_pages(a.s("pages", "4k"));
    int cpu = (int)a.i("cpu", -1);
    bool pinned = cpu < 0 || pin_current_thread(cpu);
    Json j; j.kv("exp", "alloc").kv("ws", (long long)ws).kv("pages", pages_name(pk)).kv("cpu", cpu);
    uint64_t f0 = page_faults();
    double t0 = now_s();
    Buffer b = alloc_buffer(ws, pk);
    double t_alloc = now_s() - t0;
    if (!b.ok) { j.kv("ok", false).kv("note", b.note); j.print(); return 2; }
    uint64_t f1 = page_faults();
    t0 = now_s();
    for (size_t off = 0; off < b.bytes; off += 4096) b.p[off] = 1;   // one write per 4 KiB: fault cost only
    double t_touch = now_s() - t0;
    uint64_t f2 = page_faults();
    double hf = huge_fraction(b);
    t0 = now_s(); free_buffer(b); double t_free = now_s() - t0;
    j.kv("ok", true).kv("alloc_s", t_alloc).kv("touch_s", t_touch).kv("free_s", t_free)
        .kv("faults_alloc", f1 - f0).kv("faults_touch", f2 - f1).kv("huge_frac", hf).kv("pinned", pinned);
    j.print();
    return 0;
}

static int cmd_pair(const Args& a) {
    std::string cs = a.s("cpus", "0,1");
    int ca = atoi(cs.c_str()), cb = atoi(cs.substr(cs.find(',') + 1).c_str());
    size_t ws = (size_t)a.i("ws", 64 * MiB);
    Pages pk = parse_pages(a.s("pages", "4k"));
    int samples = (int)a.i("samples", 5);
    double min_time = a.d("min-time", 0.25);
    int nt = cb >= 0 ? 2 : 1;
    PerfCtl perf;
    SpinBarrier bar(nt);
    std::atomic<int> done{0};
    struct Res { std::vector<double> ns; double hf = -1; bool ok = false, pinned = false; int cpu_end = -1; int verified = -1; uint64_t hops = 0; std::string note; };
    std::vector<Res> res(nt);
    auto worker = [&](int t, int cpu) {
        Res& r = res[t];
        r.pinned = pin_current_thread(cpu);
        Buffer b = alloc_buffer(ws, pk);   // allocated and touched by the thread that uses it
        r.ok = b.ok; r.note = b.note;
        Chain c; char* p = nullptr;
        if (b.ok) {
            touch_all(b); r.hf = huge_fraction(b);
            c = build_chain(b.p, ws, false, 1234 + t);
            if (c.nodes <= (4u << 20)) r.verified = verify_cycle(c) ? 1 : 0;
            p = chase(c.start, std::min<uint64_t>(c.nodes, 4u << 20) / 8 * 8 + 8);
        }
        bar.wait();
        if (t == 0) perf.enable();   // count only the measured, concurrent part
        for (int s = 0; s < samples; s++) {
            bar.wait();
            if (t == 0) done = 0;
            bar.wait();
            if (b.ok) {
                uint64_t hops = 0; double t0 = now_s(), el = 0;
                while (el < min_time) { p = chase(p, 1 << 14); hops += 1 << 14; el = now_s() - t0; }
                r.ns.push_back(el / double(hops) * 1e9);
                r.hops += hops;
                done.fetch_add(1);
                while (done.load() < nt) p = chase(p, 1 << 12);   // keep interfering until the other thread is done
            } else {
                done.fetch_add(1);
            }
        }
        bar.wait();
        if (t == 0) perf.disable();
        r.cpu_end = current_cpu();
        g_sink = (uintptr_t)p;
        bar.wait();
        free_buffer(b);
    };
    std::thread other;
    if (nt == 2) other = std::thread(worker, 1, cb);
    worker(0, ca);
    if (other.joinable()) other.join();
    Json j; j.kv("exp", "pair").kv("ws", (long long)ws).kv("pages", pages_name(pk)).kv("cpu_a", ca).kv("cpu_b", cb)
        .kv("ok", res[0].ok && (nt == 1 || res[1].ok)).kv("note", res[0].note)
        .kv("huge_frac_a", res[0].hf).kv("huge_frac_b", nt == 2 ? res[1].hf : -1.0)
        .kv("pinned", res[0].pinned && (nt == 1 || res[1].pinned))
        .kv("cpu_end_a", res[0].cpu_end).kv("cpu_end_b", nt == 2 ? res[1].cpu_end : -1)
        .kv("verified", std::min(res[0].verified, nt == 2 ? res[1].verified : 1))
        .kv("hops", res[0].hops + (nt == 2 ? res[1].hops : 0))
        .arr("ns_a", res[0].ns).arr("ns_b", nt == 2 ? res[1].ns : std::vector<double>{});
    j.print();
    return 0;
}

static int cmd_neighbor(const Args& a) {
    int vcpu = (int)a.i("victim-cpu", 1), hcpu = (int)a.i("hog-cpu", -1);
    std::string victim = a.s("victim", "chase"), hog_kind = a.s("hog", "none");
    double duration = a.d("duration", 1.0), window = a.d("window", 0.01);
    size_t ws = (size_t)a.i("ws", 4 * MiB), hog_ws = (size_t)a.i("hog-ws", 64 * MiB);
    bool pinned = vcpu < 0 ? unpin_current_thread() : pin_current_thread(vcpu);
    PerfCtl perf;
    Buffer b; Chain c; char* p = nullptr;
    if (victim == "chase") {
        b = alloc_buffer(ws, Pages::Small); touch_all(b);
        c = build_chain(b.p, ws, false, 7);
        p = chase(c.start, c.nodes / 8 * 8 * 2);
    }
    Hog hog;
    if (hog_kind != "none") hog.start(hcpu, hog_kind, hog_ws);
    std::vector<double> rate;   // millions of operations per second, per window
    std::vector<int> cpus;
    std::vector<double> tend;   // end time of each window, seconds from start
    int64_t cs0 = thread_ctx_switches();
    uint64_t s = 3;
    perf.enable();
    double start = now_s();
    while (now_s() - start < duration) {
        double w0 = now_s(), el = 0; uint64_t ops = 0;
        while (el < window) {
            if (victim == "chase") { p = chase(p, 1024); ops += 1024; }
            else { s = alu_work(2048, s); ops += 2048; }
            el = now_s() - w0;
        }
        rate.push_back(ops / el / 1e6);
        cpus.push_back(current_cpu());
        tend.push_back(now_s() - start);
    }
    perf.disable();
    int64_t cs1 = thread_ctx_switches();
    hog.finish();
    g_sink = (uintptr_t)p ^ s;
    int migrations = 0;
    for (size_t k = 1; k < cpus.size(); k++) migrations += cpus[k] != cpus[k - 1];
    Json j; j.kv("exp", "neighbor").kv("victim", victim).kv("victim_cpu", vcpu).kv("hog", hog_kind).kv("hog_cpu", hcpu)
        .kv("pinned", pinned).kv("hog_pinned", hog.pinned_ok.load()).kv("window_s", window).kv("migrations", migrations)
        .kv("ctx_switches", cs0 >= 0 ? (long long)(cs1 - cs0) : -1LL).arr("rate", rate).arr("cpus", cpus).arr("t", tend);
    if (b.ok) free_buffer(b);
    j.print();
    return 0;
}

static int cmd_hugecheck(const Args& a) {
    size_t ws = (size_t)a.i("ws", 64 * MiB);
    Json j; j.kv("exp", "hugecheck").kv("status", huge_page_status());
    Buffer b = alloc_buffer(ws, Pages::Huge);
    j.kv("alloc_ok", b.ok).kv("note", b.note);
    double hf = -1;
    bool alloc_ok = b.ok;
    if (b.ok) { touch_all(b); hf = huge_fraction(b); free_buffer(b); }
    j.kv("huge_frac", hf).kv("usable", alloc_ok && hf > 0.9);
    j.print();
    return hf > 0.9 ? 0 : 3;
}

// ---------------------------------------------------------------- self-test
static int g_fail = 0, g_pass = 0;
static void check(bool ok, const std::string& name, const std::string& detail = "") {
    printf("%s %s%s%s\n", ok ? "PASS" : "FAIL", name.c_str(), detail.empty() ? "" : "  ", detail.c_str());
    (ok ? g_pass : g_fail)++;
}

static int cmd_selftest(const Args&) {
    // 1. Sattolo produces one cycle through all n elements.
    for (size_t n : {2u, 3u, 7u, 64u, 1000u, 65537u, 1u << 20}) {
        auto pm = sattolo(n, n * 31 + 7);
        std::vector<char> seen(n, 0); size_t x = 0, steps = 0;
        do { seen[x]++; x = pm[x]; steps++; } while (x != 0 && steps <= n);
        bool all = std::all_of(seen.begin(), seen.end(), [](char c) { return c == 1; });
        check(steps == n && all, "sattolo single cycle n=" + std::to_string(n));
    }
    // 2. Chains in line and page mode visit every node once, page-mode nodes sit in distinct pages.
    for (Pages pk : {Pages::Small, Pages::Huge}) {
        Buffer b = alloc_buffer(8 * MiB, pk);
        if (!b.ok) { check(pk == Pages::Huge, std::string("alloc ") + pages_name(pk), b.note + " (huge pages skipped)"); continue; }
        touch_all(b);
        for (bool page : {false, true}) {
            Chain c = build_chain(b.p, 8 * MiB, page, 99);
            bool cyc = verify_cycle(c);
            bool distinct = true;
            if (page) {
                std::vector<char> seen(c.nodes, 0); char* p = c.start;
                for (size_t i = 0; i < c.nodes; i++) {
                    size_t pg = size_t(p - b.p) / 4096;
                    if (pg >= c.nodes || seen[pg]++) distinct = false;
                    p = *(char**)p;
                }
            }
            check(cyc && distinct, std::string("chain ") + (page ? "page" : "line") + " mode " + pages_name(pk),
                  "nodes=" + std::to_string(c.nodes));
        }
        free_buffer(b);
    }
    // 3. Huge-page verification is truthful: 4 KiB buffers report 0, granted 2 MiB buffers report ~1.
    {
        Buffer s = alloc_buffer(16 * MiB, Pages::Small); touch_all(s);
        double fs = huge_fraction(s); free_buffer(s);
        check(fs == 0.0, "4 KiB buffer has no huge pages", "huge_frac=" + std::to_string(fs));
        Buffer h = alloc_buffer(16 * MiB, Pages::Huge);
        if (h.ok) {
            touch_all(h); double fh = huge_fraction(h); free_buffer(h);
            check(fh > 0.9, "2 MiB buffer is backed by huge pages", "huge_frac=" + std::to_string(fh));
        } else {
            printf("WARN huge pages unavailable: %s\n", h.note.c_str());
        }
    }
    // 4. Stream checksum.
    {
        size_t n = 1 << 20; std::vector<uint64_t> x(n);
        for (size_t i = 0; i < n; i++) x[i] = i;
        uint64_t s = 0; for (auto v : x) s += v;
        check(s == uint64_t(n) * (n - 1) / 2, "stream checksum");
    }
    // 5. Affinity: a pinned thread always reports the CPU it was pinned to.
    auto topo = topology();
    for (auto& c : topo) {
        bool ok = pin_current_thread(c.cpu);
        int bad = 0;
        for (int k = 0; k < 200; k++) { alu_work(2000, k); if (current_cpu() != c.cpu) bad++; }
        check(ok && bad == 0, "pin to CPU " + std::to_string(c.cpu), "mismatched samples=" + std::to_string(bad));
    }
    unpin_current_thread();
    // 6. Topology: at most 2 logical CPUs per core; every core lies in exactly one L3 group.
    {
        std::map<int, int> per_core; std::map<int, std::set<int>> core_l3;
        for (auto& c : topo) { per_core[c.core]++; core_l3[c.core].insert(c.l3); }
        bool ok = true;
        for (auto& kv : per_core) ok &= kv.second <= 2;
        for (auto& kv : core_l3) ok &= kv.second.size() == 1;
        check(ok, "topology consistent", std::to_string(topo.size()) + " CPUs, " + std::to_string(per_core.size()) + " cores");
    }
    // 7. Ping-pong between two CPUs: no lost updates, plausible latency.
    if (topo.size() >= 2) {
        struct alignas(64) L { std::atomic<uint64_t> v{0}; } l;
        const uint64_t N = 20000;
        std::thread t([&] { pin_current_thread(1); for (uint64_t k = 0; k < N; k++) { while (l.v.load() != 2 * k + 1) {} l.v.store(2 * k + 2); } });
        pin_current_thread(0);
        double t0 = now_s();
        for (uint64_t k = 0; k < N; k++) { while (l.v.load() != 2 * k) {} l.v.store(2 * k + 1); }
        t.join();
        double ns = (now_s() - t0) / (2.0 * N) * 1e9;
        check(l.v.load() == 2 * N && ns > 1 && ns < 100000, "ping-pong counter", "one-way " + std::to_string(ns) + " ns");
        unpin_current_thread();
    }
    // 8. Timer is monotonic.
    {
        double prev = now_s(); bool mono = true;
        for (int k = 0; k < 100000; k++) { double t = now_s(); if (t < prev) mono = false; prev = t; }
        check(mono, "timer monotonic", timer_desc());
    }
    printf("{\"exp\":\"selftest\",\"pass\":%d,\"fail\":%d}\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}

int main(int argc, char** argv) {
    if (argc < 2) { fprintf(stderr, "usage: bench <topo|clock|pingpong|chase|stream|alloc|pair|neighbor|hugecheck|selftest> [--opts]\n"); return 2; }
#ifdef _WIN32
    _setmode(_fileno(stdout), _O_BINARY);   // LF line endings
#endif
    std::string c = argv[1];
    Args a(argc, argv, 2);
    if (a.s("priority", "high") == "high") set_high_priority();
    if (c == "topo") return cmd_topo(a);
    if (c == "clock") return cmd_clock(a);
    if (c == "pingpong") return cmd_pingpong(a);
    if (c == "chase") return cmd_chase(a);
    if (c == "stream") return cmd_stream(a);
    if (c == "alloc") return cmd_alloc(a);
    if (c == "pair") return cmd_pair(a);
    if (c == "neighbor") return cmd_neighbor(a);
    if (c == "hugecheck") return cmd_hugecheck(a);
    if (c == "selftest") return cmd_selftest(a);
    fprintf(stderr, "unknown command %s\n", c.c_str());
    return 2;
}
