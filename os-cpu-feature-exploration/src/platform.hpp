// Windows / Linux platform layer: timer, affinity, topology, page allocation (4 KiB or 2 MiB),
// huge-page verification and OS statistics. Everything OS-specific lives here.
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <map>
#include <algorithm>

#ifdef _WIN32
  #ifndef NOMINMAX
  #define NOMINMAX
  #endif
  #include <windows.h>
  #include <psapi.h>
#else
  #include <pthread.h>
  #include <sched.h>
  #include <sys/mman.h>
  #include <sys/resource.h>
  #include <time.h>
  #include <unistd.h>
  #include <fstream>
  #include <sstream>
#endif

namespace plat {

constexpr size_t KiB = 1024, MiB = 1024 * KiB, GiB = 1024 * MiB;
constexpr size_t HUGE_SZ = 2 * MiB;

// ---------------------------------------------------------------- timer
#ifdef _WIN32
inline double now_s() {
    static LARGE_INTEGER f = [] { LARGE_INTEGER x; QueryPerformanceFrequency(&x); return x; }();
    LARGE_INTEGER c; QueryPerformanceCounter(&c);
    return double(c.QuadPart) / double(f.QuadPart);
}
inline std::string timer_desc() {
    LARGE_INTEGER f; QueryPerformanceFrequency(&f);
    char b[96]; snprintf(b, sizeof b, "QueryPerformanceCounter, resolution %.1f ns", 1e9 / double(f.QuadPart));
    return b;
}
#else
inline double now_s() { timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
inline std::string timer_desc() {
    timespec r; clock_getres(CLOCK_MONOTONIC, &r);
    char b[96]; snprintf(b, sizeof b, "clock_gettime(CLOCK_MONOTONIC), resolution %ld ns", r.tv_nsec);
    return b;
}
#endif

// ---------------------------------------------------------------- CPUs and affinity
#ifdef _WIN32
inline int num_cpus() { return (int)GetActiveProcessorCount(0); }   // group 0 (<= 64 logical CPUs)
inline int current_cpu() { return (int)GetCurrentProcessorNumber(); }
inline bool pin_current_thread(int cpu) {
    return SetThreadAffinityMask(GetCurrentThread(), DWORD_PTR(1) << cpu) != 0;
}
inline bool unpin_current_thread() {
    DWORD_PTR proc = 0, sys = 0;
    if (!GetProcessAffinityMask(GetCurrentProcess(), &proc, &sys)) return false;
    return SetThreadAffinityMask(GetCurrentThread(), proc) != 0;
}
inline void set_high_priority() { SetPriorityClass(GetCurrentProcess(), HIGH_PRIORITY_CLASS); }
#else
inline cpu_set_t& initial_mask() {
    static cpu_set_t m = [] { cpu_set_t s; CPU_ZERO(&s); sched_getaffinity(0, sizeof s, &s); return s; }();
    return m;
}
inline int num_cpus() { (void)initial_mask(); return (int)sysconf(_SC_NPROCESSORS_ONLN); }
inline int current_cpu() { return sched_getcpu(); }
inline bool pin_current_thread(int cpu) {
    (void)initial_mask();
    cpu_set_t s; CPU_ZERO(&s); CPU_SET(cpu, &s);
    return pthread_setaffinity_np(pthread_self(), sizeof s, &s) == 0;
}
inline bool unpin_current_thread() {
    return pthread_setaffinity_np(pthread_self(), sizeof(cpu_set_t), &initial_mask()) == 0;
}
inline void set_high_priority() {}
#endif

struct CpuInfo { int cpu, core, l3; };   // core and l3 are dense indices (0, 1, 2, ...)

#ifdef _WIN32
inline std::vector<CpuInfo> topology() {
    int n = num_cpus();
    std::vector<CpuInfo> t(n);
    for (int i = 0; i < n; i++) t[i] = {i, i, 0};
    DWORD len = 0;
    GetLogicalProcessorInformationEx(RelationAll, nullptr, &len);
    std::vector<char> buf(len);
    if (!GetLogicalProcessorInformationEx(RelationAll, (PSYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX)buf.data(), &len))
        return t;
    int core = 0, l3 = 0;
    for (DWORD off = 0; off < len;) {
        auto* e = (PSYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX)(buf.data() + off);
        if (e->Relationship == RelationProcessorCore) {
            KAFFINITY m = e->Processor.GroupMask[0].Mask;
            for (int i = 0; i < n && i < 64; i++) if (m >> i & 1) t[i].core = core;
            core++;
        } else if (e->Relationship == RelationCache && e->Cache.Level == 3) {
            KAFFINITY m = e->Cache.GroupMask.Mask;
            for (int i = 0; i < n && i < 64; i++) if (m >> i & 1) t[i].l3 = l3;
            l3++;
        }
        off += e->Size;
    }
    return t;
}
#else
inline std::string read_line(const std::string& path) {
    std::ifstream f(path); std::string s; std::getline(f, s); return s;
}
inline std::vector<CpuInfo> topology() {
    int n = num_cpus();
    std::vector<CpuInfo> t(n);
    std::map<std::string, int> cores, l3s;
    for (int i = 0; i < n; i++) {
        std::string base = "/sys/devices/system/cpu/cpu" + std::to_string(i);
        std::string ck = read_line(base + "/topology/physical_package_id") + ":" + read_line(base + "/topology/core_id");
        std::string lk = read_line(base + "/cache/index3/shared_cpu_list");
        if (lk.empty()) lk = "all";
        if (!cores.count(ck)) { int k = (int)cores.size(); cores[ck] = k; }
        if (!l3s.count(lk)) { int k = (int)l3s.size(); l3s[lk] = k; }
        t[i] = {i, cores[ck], l3s[lk]};
    }
    return t;
}
#endif

// ---------------------------------------------------------------- memory: 4 KiB or 2 MiB pages
enum class Pages { Small, Huge };

struct Buffer {
    char* p = nullptr;      // usable, 2 MiB-aligned start
    size_t bytes = 0;       // usable size (rounded up to 2 MiB)
    void* base = nullptr;   // what to free
    size_t mapped = 0;
    Pages req = Pages::Small;
    bool ok = false;        // allocation succeeded with the requested page kind
    std::string note;       // why it failed, or how it was obtained
};

inline size_t round_up(size_t x, size_t a) { return (x + a - 1) / a * a; }

#ifdef _WIN32
// SeLockMemoryPrivilege must be held by the account (Local Security Policy -> "Lock pages in memory")
// and present in the token (an elevated shell for administrator accounts). Returns a status string.
inline std::string enable_lock_memory_privilege() {
    static std::string status = [] {
        HANDLE tok;
        if (!OpenProcessToken(GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, &tok))
            return std::string("OpenProcessToken failed");
        TOKEN_PRIVILEGES tp{};
        tp.PrivilegeCount = 1;
        tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED;
        if (!LookupPrivilegeValueA(nullptr, "SeLockMemoryPrivilege", &tp.Privileges[0].Luid)) {
            CloseHandle(tok); return std::string("LookupPrivilegeValue failed");
        }
        BOOL r = AdjustTokenPrivileges(tok, FALSE, &tp, 0, nullptr, nullptr);
        DWORD err = GetLastError();
        CloseHandle(tok);
        if (!r) return std::string("AdjustTokenPrivileges failed");
        if (err == ERROR_NOT_ALL_ASSIGNED)
            return std::string("SeLockMemoryPrivilege NOT held (grant 'Lock pages in memory', sign out, use an elevated shell)");
        return std::string("SeLockMemoryPrivilege enabled");
    }();
    return status;
}
inline std::string huge_page_status() {
    char b[64]; snprintf(b, sizeof b, "; GetLargePageMinimum=%zu", (size_t)GetLargePageMinimum());
    return enable_lock_memory_privilege() + b;
}
inline Buffer alloc_buffer(size_t bytes, Pages kind) {
    Buffer b; b.req = kind; b.bytes = round_up(bytes, HUGE_SZ);
    if (kind == Pages::Huge) {
        std::string st = enable_lock_memory_privilege();
        size_t lp = GetLargePageMinimum();
        if (lp == 0) { b.note = "large pages unsupported"; return b; }
        b.bytes = round_up(bytes, lp);
        void* p = VirtualAlloc(nullptr, b.bytes, MEM_RESERVE | MEM_COMMIT | MEM_LARGE_PAGES, PAGE_READWRITE);
        if (!p) {
            DWORD e = GetLastError();
            char m[200]; snprintf(m, sizeof m, "VirtualAlloc(MEM_LARGE_PAGES) failed, error %lu%s (%s)", (unsigned long)e,
                                  e == 1314 ? " = privilege not held" : e == 1450 ? " = insufficient contiguous memory" : "",
                                  st.c_str());
            b.note = m; return b;
        }
        b.base = b.p = (char*)p; b.mapped = b.bytes; b.ok = true; b.note = "VirtualAlloc MEM_LARGE_PAGES";
    } else {
        void* p = VirtualAlloc(nullptr, b.bytes, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
        if (!p) { b.note = "VirtualAlloc failed"; return b; }
        b.base = b.p = (char*)p; b.mapped = b.bytes; b.ok = true; b.note = "VirtualAlloc (4 KiB pages)";
    }
    return b;
}
inline void free_buffer(Buffer& b) { if (b.base) VirtualFree(b.base, 0, MEM_RELEASE); b = Buffer{}; }
// Fraction of 2 MiB regions whose first page the OS reports as a large page (QueryWorkingSetEx).
// Call after the buffer has been touched.
inline double huge_fraction(const Buffer& b) {
    size_t n = b.bytes / HUGE_SZ;
    if (!n) return 0;
    std::vector<PSAPI_WORKING_SET_EX_INFORMATION> v(n);
    for (size_t i = 0; i < n; i++) v[i].VirtualAddress = b.p + i * HUGE_SZ + 4096 * (i % 7);
    if (!QueryWorkingSetEx(GetCurrentProcess(), v.data(), DWORD(n * sizeof v[0]))) return -1;
    size_t large = 0;
    for (auto& e : v) if (e.VirtualAttributes.Valid && e.VirtualAttributes.LargePage) large++;
    return double(large) / double(n);
}
inline uint64_t page_faults() {
    PROCESS_MEMORY_COUNTERS c{}; c.cb = sizeof c;
    GetProcessMemoryInfo(GetCurrentProcess(), &c, sizeof c);
    return c.PageFaultCount;
}
inline int64_t thread_ctx_switches() { return -1; }   // not exposed by a documented Win32 call
#else
inline std::string huge_page_status() {
    return "THP enabled=" + read_line("/sys/kernel/mm/transparent_hugepage/enabled") +
           "; defrag=" + read_line("/sys/kernel/mm/transparent_hugepage/defrag");
}
inline Buffer alloc_buffer(size_t bytes, Pages kind) {
    Buffer b; b.req = kind; b.bytes = round_up(bytes, HUGE_SZ);
    b.mapped = b.bytes + HUGE_SZ;
    void* m = mmap(nullptr, b.mapped, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (m == MAP_FAILED) { b.note = "mmap failed"; return b; }
    b.base = m;
    b.p = (char*)round_up((uintptr_t)m, HUGE_SZ);
    // Ask explicitly for each kind: with THP "always", a plain mmap may silently get huge pages.
    int adv = kind == Pages::Huge ? MADV_HUGEPAGE : MADV_NOHUGEPAGE;
    if (madvise(b.p, b.bytes, adv) != 0) {
        b.note = kind == Pages::Huge ? "madvise(MADV_HUGEPAGE) failed" : "madvise(MADV_NOHUGEPAGE) failed";
        if (kind == Pages::Huge) { munmap(b.base, b.mapped); b = Buffer{}; b.req = kind; b.note = "madvise(MADV_HUGEPAGE) failed"; return b; }
    }
    b.ok = true;
    b.note = kind == Pages::Huge ? "mmap + madvise(MADV_HUGEPAGE) (THP)" : "mmap + madvise(MADV_NOHUGEPAGE)";
    return b;
}
inline void free_buffer(Buffer& b) { if (b.base) munmap(b.base, b.mapped); b = Buffer{}; }
// Fraction of the buffer backed by transparent huge pages, from /proc/self/smaps (AnonHugePages).
inline double huge_fraction(const Buffer& b) {
    std::ifstream f("/proc/self/smaps");
    if (!f) return -1;
    std::string line;
    uintptr_t lo = (uintptr_t)b.p, hi = lo + b.bytes;
    bool in = false; size_t huge_kb = 0;
    while (std::getline(f, line)) {
        if (!line.empty() && isxdigit((unsigned char)line[0]) && line.find('-') != std::string::npos &&
            line.find(':') > line.find(' ')) {
            uintptr_t s = 0, e = 0;
            if (sscanf(line.c_str(), "%lx-%lx", &s, &e) == 2) in = s < hi && e > lo;
            continue;
        }
        if (in && line.rfind("AnonHugePages:", 0) == 0) huge_kb += strtoull(line.c_str() + 14, nullptr, 10);
    }
    return double(huge_kb) * 1024.0 / double(b.bytes);
}
inline uint64_t page_faults() { rusage r; getrusage(RUSAGE_SELF, &r); return r.ru_minflt + r.ru_majflt; }
inline int64_t thread_ctx_switches() { rusage r; getrusage(RUSAGE_THREAD, &r); return r.ru_nvcsw + r.ru_nivcsw; }
#endif

// ---------------------------------------------------------------- perf control (Linux, optional)
// run_experiments.py may run us under `perf stat -D -1 --control fifo:CTL,ACK`. Then counting is enabled
// only around the timed region, so set-up work (allocation, building the chain) is not counted.
struct PerfCtl {
    FILE* ctl = nullptr; FILE* ack = nullptr;
    PerfCtl() {
        const char* c = getenv("PERF_CTL_FIFO"); const char* a = getenv("PERF_ACK_FIFO");
        if (c && a && *c && *a) { ctl = fopen(c, "w"); ack = fopen(a, "r"); }
    }
    void cmd(const char* s) {
        if (!ctl || !ack) return;
        fputs(s, ctl); fputc('\n', ctl); fflush(ctl);
        char buf[16]; if (!fgets(buf, sizeof buf, ack)) { /* perf gone */ }
    }
    void enable() { cmd("enable"); }
    void disable() { cmd("disable"); }
    bool active() const { return ctl && ack; }
};

}  // namespace plat
