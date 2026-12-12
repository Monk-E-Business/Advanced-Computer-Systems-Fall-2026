# Thread Placement × Huge Pages — Report (reference run)

This report interprets the **reference run** in [`results/cloud-vm-xeon-ref/`](results/cloud-vm-xeon-ref/), made
on a 2-vCPU cloud VM (Intel Xeon, KVM, 3.2 GHz measured, Linux 6.18, THP `madvise`, no perf counters). It
proves that the pipeline, the checks and the analysis work end to end, and it already answers the huge-page
questions. It **cannot** answer the SMT and CCX questions: the VM has no SMT siblings and a single L3. Those
parts come from the target machine, a Ryzen 5 3600 (`results/my-pc/`, see [`docs/WINDOWS.md`](docs/WINDOWS.md)).

Predictions: [`docs/HYPOTHESIS.md`](docs/HYPOTHESIS.md). Methods: [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md).
All numbers below are in [`results/cloud-vm-xeon-ref/summary.md`](results/cloud-vm-xeon-ref/summary.md).

## 1. Validity

513 jobs in 3 shuffled rounds, all completed. Every 2 MiB run was backed by huge pages (huge-page fraction
1.000 in 243/243) and every 4 KiB run by none (243/243). 396 pointer chains were walked and verified as one
full cycle (48 were too large to walk; Sattolo's construction guarantees them and smaller ones were checked).
All 513 affinity calls succeeded, and all 372 pinned chase runs ended on their CPU. Ping-pong lost no updates;
all stream checksums matched. The clock was 3.20–3.21 GHz across the four checkpoints.

## 2. Mechanism A — placement (limited on this machine)

**A1, core-to-core latency.** The only pair (CPU 0 ↔ 1) measured 93 ns one way. On a VM the two vCPUs can sit
anywhere on the host, so this number cannot be attributed to a level of the hierarchy. The 12×12 matrix on
the Ryzen is the real test of A1.

**A2, noisy neighbour** (Fig. 2). A neighbour on the **same logical CPU** slowed the integer-loop victim 2.00×
(spin) and 1.92× (stream), and the 4 MiB-chase victim 2.20× and 2.33×: time-slicing costs at least half the
throughput. A neighbour on **the other vCPU** cost ≤ 1.03×. The prediction's top and bottom of the ordering
hold; SMT and the CCX split are untested here. The chase victim losing more than 2× to a time-slicing
neighbour that touches no memory is noted in §6.

**A3, pinned vs unpinned** (Fig. 3). On an idle machine, unpinned ran at 0.99× of pinned with no migrations.
**Failure case confirmed:** pinned to a CPU shared with a spinning thread, the victim got 0.49× throughput, its
worst 1% of 10 ms windows dropped from 14.4 to 3.6 Mhops/s, and it saw 374 context switches in 3 s. Unpinned,
the scheduler moved it to the free vCPU after one migration and it kept 1.03×.

## 3. Mechanism B — huge pages and the TLB

**B1, chase over every line** (Fig. 4). No difference up to 256 KiB. At 1 MiB, 4 KiB pages are 1.34× slower
(6.8 vs 5.1 ns): the data still fits the 2 MiB L2, but the 4 KiB working set has outgrown the L1 DTLB
(64 entries = 256 KiB) and every access pays an L2-TLB lookup. From 4 to 64 MiB the gap is 1.03–1.10×.
In DRAM it widens again: 1.20× at 256 MiB and **1.45× at 1 GiB (227 vs 157 ns)**, where 4 KiB page-table
entries no longer fit in the caches and page walks reach memory.

**B2, one line per page** (Fig. 5). The 4 KiB curve steps up at 256 KiB of address space (1.55 → 3.0 ns, the
L1 DTLB limit) and again between 8 and 16 MiB (8.7 → 15.6 ns), while the 2 MiB curve stays near 5 ns up to
64 MiB: **4 KiB pages are up to 3.3× slower** there. The hypothesis was only partly right about how clean
this test is: the 2 MiB curve also rises (at ~4 MiB and beyond 64 MiB of address space) because one line per
page still adds up — 64 bytes per 4 KiB is 1/64 of the span, which outgrows the 48 KiB L1d at ~3 MiB and the
L2 at ~128 MiB. The 2 MiB curve is therefore the cache-effect control, and the **ratio** is the TLB effect.

**B3, sequential streaming** (Fig. 6, negative case). The hypothesis (±5%) **failed on this VM**: 2 MiB pages
streamed 1.25–1.27× faster at 256 MiB and 1 GiB. The most likely reason is virtualization: under KVM every TLB
miss walks both the guest and the host page tables (a two-level walk of up to 24 memory references), which
makes even one miss per 4 KiB expensive. Without counters this stays a hypothesis; the Windows run with and
without VBS would test it. The 64 MiB point is unusable: within single jobs it varied from 8 to 21 GB/s,
and 64 MiB is not a DRAM-sized buffer on a host with a 260 MiB L3.

**B4, allocation** (Fig. 6). Allocating and touching 1 GiB took 489 ms with 262,146 page faults on 4 KiB
pages, and 265 ms with 514 faults on 2 MiB pages: **1.85× faster, 510× fewer faults** (predicted ≥ 2×).

## 4. Interaction — placement × page size (only solo vs same-L3 here)

| Working set per thread | Huge-page speedup, solo | Huge-page speedup, two threads sharing the L3 |
|---|---|---|
| 6 MiB | 0.95× (noisy: rounds 48–59 ns) | 1.10× |
| 12 MiB | 1.17× | 1.37× |
| 256 MiB | 1.12× | 1.20× |

Sharing the cache hierarchy with a second chasing thread made huge pages **more** valuable at every size, plausibly
because the second thread's data and page-table entries compete for the same cache space. The I2 prediction (shared-L3 overflow
shrinks the benefit) cannot be tested here, because this L3 is 260 MiB. The Ryzen's SMT and cross-CCX
placements are the decisive part of the interaction.

## 5. AI-resilience checkpoint: a plausible but flawed design (Fig. 8)

The flawed design (independent loads from a random index array) reported **4.7 ns per access at 1 GiB with
2 MiB pages, against 160 ns for the dependent chase**: 34× too optimistic, because the core overlaps dozens of
independent misses. Worse, it claimed huge pages give **4.1×** at 1 GiB, while the corrected chase measures
**1.43×**: it overstates the TLB effect almost threefold, because 4 KiB page walks and data misses stop
overlapping well once page-table entries miss the caches. The corrected design (dependent chase over one
Sattolo cycle, verified) is used everywhere else. The run also enforced the second safeguard: no run's
measured huge-page fraction contradicted its label.

## 6. Anomalies

- **Throughput metric corrected.** A first analysis averaged per-window rates with equal weight, which
  under-counts descheduled time; all throughput numbers now use total operations / total time.

- **Chase victim > 2× slower with a time-slicing neighbour** (2.20× vs 2.00× for the integer victim).
  Plausibly the scheduler's share was below 50% for the chase victim, or each switch costs it warm-up time.
  Per-thread scheduling statistics would separate these.
- **2 MiB slower than 4 KiB at 6 MiB solo** (0.95×): the round spread (48–59 ns) is larger than the effect.
- **Stream gains with huge pages** (B3): see above.

## 7. Threats to validity

One VM with 2 vCPUs on a shared host (noisy neighbours outside our control, no frequency control, virtual
topology); no hardware counters; THP rather than hugetlbfs on Linux; 3 rounds. The Ryzen run removes the
virtualization and the topology limits, though Windows with VBS adds its own hypervisor layer.

## 8. Next: the target machine

`bash scripts/run_all.sh --tag my-pc` on the Ryzen 5 3600 adds what this run cannot show: the core-to-core
latency matrix with SMT and two CCXs (A1), SMT- and CCX-level noisy neighbours (A2), and the full
interaction with SMT siblings and cross-CCX placement (I1–I3).
