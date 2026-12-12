# Methodology

Two mechanisms and one interaction between them:

- **A. CPU affinity / thread placement** (scheduling and isolation)
- **B. Huge pages and the TLB** (memory management)
- **Interaction: placement × page size**

Predictions are in [`HYPOTHESIS.md`](HYPOTHESIS.md), committed before the first measurement.

## 1. Environment control

| Item | How it is controlled or recorded |
|---|---|
| Hardware | `sysinfo.json`: CPU model, logical CPUs, physical cores, SMT, L3 groups (CCXs) from the OS topology API (`GetLogicalProcessorInformationEx` on Windows, `/sys/devices/system/cpu` on Linux) |
| OS, virtualization | OS name and build; on Windows, whether virtualization-based security (VBS) is running, since it puts Windows itself under Hyper-V and makes TLB misses use two-level page walks; on Linux, the hypervisor flag |
| Compiler, flags | `build/compiler.txt`: g++ version, `-std=c++17 -O2 -fno-tree-vectorize -fno-tree-slp-vectorize` (vectorization off so the ALU workload stays scalar and every build has the same code) |
| Frequency | Windows power plan (`powercfg`) or Linux governor, recorded; the core clock is measured before every round and at the end with a chain of dependent adds (1 cycle each) |
| SMT | Recorded; used deliberately as a placement |
| Pinning | Every measuring thread is pinned with `SetThreadAffinityMask` / `pthread_setaffinity_np`, except where being unpinned is the condition under test. Each pinned run checks it ended on its CPU. |
| Priority | Windows: `HIGH_PRIORITY_CLASS`; Linux: default |
| Huge pages | Windows: `VirtualAlloc(MEM_LARGE_PAGES)` with `SeLockMemoryPrivilege`; Linux: transparent huge pages with `madvise(MADV_HUGEPAGE)`. 4 KiB runs on Linux call `madvise(MADV_NOHUGEPAGE)`, so THP set to "always" cannot silently turn them into huge-page runs. **Every run records the fraction of its buffer actually backed by huge pages** (`QueryWorkingSetEx` / `/proc/self/smaps`). |
| Repetitions | 3 independent rounds; within a round every job runs in its own process, in a shuffled order (seeded) |
| Counters | Linux: `perf stat` counting only the timed region, via perf's control FIFO (cycles, instructions, dTLB loads/misses, page faults, migrations, context switches). Windows: perf does not exist; OS statistics instead (page faults, large-page flags, processor-number sampling for migrations). |

**Statistic.** Each job reports several samples. The job value is the median of its samples; the reported
value is the median of the round values, and error bars are the range (min to max) of the round values.

**Placement.** CPUs are picked from the topology, never hard-coded: the *victim* is the first thread of a core
other than core 0 (CPU 0 takes most interrupts); its *SMT sibling* is the other thread of that core; the
*same-L3* partner is a different core sharing its L3; the *other-L3* partner is a core in the other CCX. On
the Ryzen 5 3600 this gives CPU 2 (victim), 3 (SMT sibling), 4 (same CCX) and 6 (other CCX). A relation the
machine does not have is skipped and reported.

## 2. Mechanism A — CPU affinity and placement

| | A1 core-to-core latency | A2 noisy neighbour | A3 pinned vs unpinned |
|---|---|---|---|
| **Question** | How long does one cache line take to move between two threads, by placement? | How much does a busy neighbour slow a pinned thread, by where the neighbour runs? | Does pinning help, and when does it hurt? |
| **Microbenchmark** | Ping-pong on one 64-byte-aligned atomic: thread A waits for an even value and writes odd, B waits for odd and writes even. One-way latency = round-trip time / 2. All CPU pairs. | Victim pinned to the victim CPU runs for 1 s in 10 ms windows. Victims: `alu` (eight independent integer chains, throughput-bound) and `chase` (pointer chase in a 4 MiB buffer, L3-resident). Neighbour pinned to the same logical CPU, the SMT sibling, a same-L3 core or an other-L3 core. Neighbours: `spin` (the integer loop) or `stream` (read-modify-write sweep over 64 MiB). | The 4 MiB chase for 3 s in 10 ms windows: pinned or unpinned, on an idle machine or with a spinning thread pinned to the victim CPU. The processor number is sampled at the end of every window. |
| **Controlled** | Pinning of both threads, iterations, warm-up block | Victim CPU, victim work, neighbour work, duration, page size (4 KiB) | Victim work, neighbour CPU, duration |
| **Metrics** | ns one-way | Victim throughput relative to no neighbour; 5th-percentile window | Throughput relative to pinned-idle; 1st-percentile window; migrations; CPUs and L3 groups used; context switches (Linux) |
| **Expected failure mode** | Spinning without `pause` steals issue slots from an SMT sibling (accepted: it is the classic method) | — | Pinned to a busy CPU: about half the throughput and windows with almost no progress; unpinned escapes. In a VM, pinning to a vCPU does not pin to a physical core. |

## 3. Mechanism B — huge pages and the TLB

| | B1 chase, every line | B2 chase, one line per page | B3 stream | B4 allocation |
|---|---|---|---|---|
| **Question** | How does random-access latency depend on working set and page size? | Where are the TLB reach limits, with cache effects removed? | Does sequential access benefit? | What does first touch cost? |
| **Microbenchmark** | Dependent pointer chase over every 64-byte line of the buffer, in one random cycle (Sattolo). 16 KiB–1 GiB, two points per octave. | One node per 4 KiB page at a random line within the page, random page order. 64 KiB–1 GiB of address space; the data touched is only 64 bytes per page. | Sequential sum with four accumulators over 64 MiB–1 GiB | Allocate 1 GiB and write one byte per 4 KiB |
| **Controlled** | CPU (pinned), chain seed, warm-up of one traversal (≤ 4 M hops), ≥ 0.2 s per sample | Same; random in-page offset avoids cache-set aliasing | CPU, buffer contents | CPU |
| **Metrics** | ns and cycles per access; dTLB misses per access (Linux perf) | Same | GB/s, checksum | ms to allocate + touch, page faults, huge-page fraction |
| **Expected failure mode** | Huge pages not granted (privilege, fragmentation) | Fixed in-page offset would add conflict misses | No benefit (negative case) | Windows: allocation fails without the privilege or with fragmented memory |

## 4. Interaction — placement × page size

Two threads each chase pointers through their own buffer (allocated and first-touched by the thread that uses
it) at the same time. Placements: solo (one thread), SMT siblings, two cores sharing an L3, two cores in
different L3s. Working sets per thread: 6 MiB (fits the L2 DTLB reach alone but not when two siblings share
it; both fit one L3), 12 MiB (one fits an L3, two overflow a shared one), 256 MiB (DRAM). Each thread measures
for at least 0.25 s per sample and keeps running until the other thread has also finished, so the two
measurement windows overlap completely. Metric: mean ns per access of the two threads; the huge-page speedup
(4 KiB time / 2 MiB time) per placement shows the interaction.

## 5. AI-resilience checkpoint — a plausible but flawed design

**Flawed design.** "Measure random access by summing `a[idx[i]]` over a precomputed array of random
indices." It looks reasonable and AI assistants often propose it. It is wrong for latency and TLB work: the
loads are independent, so the out-of-order core keeps many cache misses and page walks in flight at once,
and the index array adds its own sequential stream. It measures memory-level parallelism, not the latency
of one translation-plus-access.

**Correction.** A dependent pointer chase: each load's address comes from the previous load, over a single
random cycle built with Sattolo's algorithm (no shorter cycles; checked by walking the cycle). The `pitfall`
experiment runs both designs on the same buffers so the difference is measured, not argued.

**Second check of the same kind.** A huge-page benchmark that falls back to normal pages when the huge-page
allocation fails, or that does not stop THP from giving the "4 KiB" baseline huge pages, produces a
confident "huge pages don't help" from two identical runs. Here every run records its measured huge-page
fraction, `analyze.py` reports any run that contradicts its label, and the run stops up front if huge pages
are unavailable (unless `--allow-no-huge` is given).

## 6. Correctness and sanity checks

`scripts/test.sh` (log in `results/<tag>/verification/selftest.txt`):

- Sattolo permutations of several sizes form one cycle through every element.
- Chains in line and page mode, with 4 KiB and 2 MiB pages, return to the start after exactly `nodes` hops and not before; page-mode nodes occupy distinct pages.
- Huge-page verification: a touched 4 KiB buffer reports 0, a granted 2 MiB buffer reports ≥ 0.9.
- A thread pinned to each CPU reports that CPU in 200 samples; the topology is consistent (≤ 2 threads per core, each core in one L3).
- Ping-pong loses no updates; the timer is monotonic; stream checksums match the closed form.

During the experiments every result carries its own checks (huge-page fraction, chain verified, pinned, ended
on its CPU, ping-pong counter, stream checksum); `summary.md` starts with a table of all of them.
