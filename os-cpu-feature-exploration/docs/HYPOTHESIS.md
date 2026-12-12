# Pre-experiment hypotheses

Written and committed **before any measurement** (check with `git log -- docs/HYPOTHESIS.md`). The numbers
are predictions for the target machine, an **AMD Ryzen 5 3600 (Zen 2)**: 6 cores / 12 threads, two CCXs of
3 cores, each CCX with its own 16 MiB L3; 512 KiB L2 and 32 KiB L1d per core; a 64-entry fully associative
L1 DTLB (all page sizes) and a 2048-entry L2 DTLB (4 KiB and 2 MiB entries). Both DTLB levels are
competitively shared by the two SMT threads of a core. On other machines the same reasoning applies with
their own cache and TLB sizes.

Studied mechanisms:

- **A. CPU affinity / thread placement** (scheduling and isolation). Where a thread runs decides which
  hardware it shares with other threads: the whole logical CPU, a physical core (SMT sibling), an L3 (same
  CCX), or only the memory controller (other CCX).
- **B. Huge pages** (memory management) and the TLB behaviour they change: 2 MiB pages instead of 4 KiB.
- **Interaction: placement × page size.** Placement decides how much TLB, L2 and L3 capacity a thread has
  to itself, and so how much huge pages help.

## Mechanism A — CPU affinity and placement

| # | Question | Prediction | Reasoning |
|---|---|---|---|
| A1 | How long does a cache line take to move between two threads, by placement? | One-way latency: SMT siblings lowest (≈5–15 ns), same CCX ≈20–35 ns, other CCX ≈60–100 ns (≥2× same-CCX). The latency matrix shows two diagonal blocks, one per CCX. | Siblings share L1/L2; same-CCX cores exchange lines through their shared L3; cross-CCX transfers go through the Infinity Fabric and I/O die. |
| A2 | How much does a noisy neighbour slow a pinned victim, by where the neighbour is pinned? | Ordering: same logical CPU (≈2×, with windows of zero progress) > SMT sibling > same CCX > other CCX (≤1.1×). An ALU-bound victim suffers most from an ALU-bound sibling (≥1.5×) but not from a neighbour on another core. A victim chasing pointers in a 4 MiB (L3-resident) buffer suffers most from a memory-streaming neighbour in the same CCX (≥1.5×, L3 eviction) and little from one in the other CCX. | Each placement shares a different level of hardware: time slices, core execution resources, the L3, or only DRAM bandwidth. |
| A3 | Does pinning help compared with letting the OS schedule? | Idle machine: pinned and unpinned within ±5% in throughput; unpinned shows some migrations. **Failure case:** a thread pinned to a CPU that another busy thread also uses gets ≈0.5× throughput and long stalls, while an unpinned thread moves away and keeps ≥0.9×. | Pinning removes the scheduler's freedom; it only helps when the chosen CPU stays free. |

Expected failure modes: pinning to a busy CPU (A3); pinning two threads to SMT siblings while other cores
are idle; inside a virtual machine, pinning to a vCPU does not pin to a physical core.

## Mechanism B — huge pages and the TLB

| # | Question | Prediction | Reasoning |
|---|---|---|---|
| B1 | Random pointer chase over all cache lines of a buffer: latency vs working set, 4 KiB vs 2 MiB pages | No difference up to 256 KiB. Up to 8 MiB, 4 KiB pages ≤10% slower. Beyond 8 MiB in the L3 range, 4 KiB pages ≥20% slower. In DRAM, 2 MiB pages 10–30% faster. | 4 KiB pages: L1 DTLB covers 256 KiB, L2 DTLB 8 MiB; beyond that every access needs a page walk. 2 MiB pages: L1 DTLB covers 128 MiB, L2 DTLB 4 GiB. |
| B2 | Chase touching one cache line per 4 KiB page (TLB-only test) | 4 KiB pages: latency steps up after 64 pages (256 KiB of address space) and again after 2048 pages (8 MiB). 2 MiB pages: flat up to 128 MiB of address space. | The data touched stays small and cache-resident, so the steps come from TLB reach alone. |
| B3 | Sequential streaming (negative case) | Bandwidth within ±5% between page sizes. | One TLB miss per 4 KiB is amortized over 64 cache lines and hidden by hardware prefetch. |
| B4 | Cost of allocating and first-touching 1 GiB | 4 KiB pages: ≈262,144 page faults. 2 MiB pages: ≤512 (Linux THP) or ≈0 at touch time (Windows allocates large pages up front). 2 MiB pages ready ≥2× sooner. | One fault per page. |

Expected failure modes: large pages not granted (Windows needs the "Lock pages in memory" privilege;
Linux THP can be disabled or fall back under fragmentation), which silently turns a "huge page" run into a
4 KiB run unless it is checked; no benefit for streaming access or small working sets.

## Interaction — placement × page size

Two threads each chase pointers in their own buffer at the same time, placed solo, on SMT siblings, on two
cores of the same CCX, or on two CCXs.

| # | Working set per thread | Prediction | Reasoning |
|---|---|---|---|
| I1 | 6 MiB | With 4 KiB pages, SMT siblings are clearly slower than the other placements; with 2 MiB pages most of that gap disappears. Huge-page speedup is largest for SMT siblings. | Alone, 6 MiB fits the 8 MiB L2 DTLB reach; two siblings need 12 MiB of reach from one shared L2 DTLB. Both threads' data fit one L3 (12 < 16 MiB). |
| I2 | 12 MiB | Same-CCX and SMT placements overflow the shared L3 (24 > 16 MiB) and become DRAM-bound, so the huge-page speedup there is smaller than for the cross-CCX placement, where each thread keeps its own L3. | Page walks are a large share of an L3 hit but a small share of a DRAM access. |
| I3 | 256 MiB | All placements DRAM-bound; huge-page speedup similar across placements (within ±10%), slightly higher for SMT siblings. | Page-table entries for both threads compete for one L2 when siblings share a core. |

## Benchmark-design pitfall (AI-resilience checkpoint)

A plausible but flawed design measures random access with independent loads from a precomputed random
index array (`sum += a[idx[i]]`). Prediction: it reports a per-access time at least 3× lower than a
dependent pointer chase over the same buffer, and a different huge-page benefit, because the core overlaps
many independent misses and page walks. The corrected design is a dependent pointer chase over a single
random cycle (Sattolo's algorithm). A second check: every "huge page" run must verify that huge pages were
actually granted, and every 4 KiB run that they were not.
