# OS/CPU Feature Exploration: Thread Placement × Huge Pages

Project A1 (Advanced OS and CPU Feature Exploration). Two mechanisms, studied in depth, and one interaction
between them:

- **A. CPU affinity / thread placement** (scheduling and isolation). On a Ryzen 5 3600, where a thread
  runs decides what it shares with others: a whole logical CPU, a physical core (SMT sibling), a 16 MiB L3
  (same CCX), or only the memory controller (other CCX). Experiments: core-to-core latency for every CPU
  pair, a noisy neighbour placed at each level, and pinned vs unpinned scheduling, including the failure
  case of pinning to a busy CPU.
- **B. Huge pages and the TLB** (memory management). 4 KiB vs 2 MiB pages for random pointer chasing (every
  line, and one line per page to isolate TLB reach), sequential streaming (negative case) and
  allocation/page-fault cost.
- **Interaction: placement × page size.** Two threads chasing pointers at once: SMT siblings share one
  TLB, L2 and L3; same-CCX cores share an L3; other-CCX cores share neither. That changes how much huge
  pages help.

It runs **natively on Windows 11 via MSYS2 (UCRT64 g++)**, and on Linux (with `perf` counters when available).

**→ Report: [`REPORT.md`](REPORT.md)** · Windows setup: **[`docs/WINDOWS.md`](docs/WINDOWS.md)** ·
Hypotheses (committed before measuring): [`docs/HYPOTHESIS.md`](docs/HYPOTHESIS.md) · Methods and the
AI-resilience checkpoint: [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md) · AI-use note:
[`docs/AI_USE.md`](docs/AI_USE.md)

## Quick start

**Windows 11** (elevated MSYS2 UCRT64 shell, after granting "Lock pages in memory"; see
[`docs/WINDOWS.md`](docs/WINDOWS.md)):

```bash
pacman -S --needed mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-python-numpy \
  mingw-w64-ucrt-x86_64-python-pandas mingw-w64-ucrt-x86_64-python-matplotlib unzip git
bash scripts/build.sh && ./build/bench.exe hugecheck     # must say "usable":true
bash scripts/run_all.sh --quick --tag smoke              # ~3 min
bash scripts/run_all.sh --tag my-pc                      # ~25-35 min
```

**Linux:**

```bash
sudo apt install -y g++ python3-numpy python3-pandas python3-matplotlib linux-tools-generic   # perf optional
bash scripts/run_all.sh --tag my-machine
```

Everything lands in `results/<tag>/`: `summary.md` (validity checks first, then every key number),
`figures/`, `processed/` (tables), `raw/` (every sample as JSON lines, plus `commands.log`).

## Repository layout

```
src/
  bench.cpp          all microbenchmarks (subcommands: topo, clock, pingpong, chase, stream, alloc, pair,
                     neighbor, hugecheck, selftest); prints one JSON object per measurement
  platform.hpp       Windows/Linux layer: timer, affinity, topology, 4 KiB / 2 MiB allocation,
                     huge-page verification, page-fault and context-switch counts, perf control FIFO
scripts/
  build.sh           g++ build of build/bench(.exe)
  test.sh            correctness and sanity checks
  sysinfo.py         CPU, topology, SMT, OS, VBS, power plan / governor, THP, compiler, timer, perf
  run_experiments.py every experiment: separate processes, 3 rounds, shuffled order, raw JSON lines
  analyze.py         raw -> processed tables + summary.md (with validity checks)
  plot.py            processed -> figures
  common.py          shared helpers (bench lookup, placement selection from topology)
  run_all.sh         all of the above in order
docs/
  HYPOTHESIS.md      predictions, committed before any measurement
  METHODOLOGY.md     per-experiment question/design/controls/metrics/failure mode; AI-resilience checkpoint
  WINDOWS.md         step-by-step for Windows 11 (MSYS2, large-page privilege)
  AI_USE.md          what AI helped with and what was independently tested
results/cloud-vm-xeon-ref/   reference run on a 2-vCPU cloud VM (pipeline check; no SMT, one L3)
REPORT.md            report
```

## How the requirements map to this repository

| Requirement | Where |
|---|---|
| AI-use note | `docs/AI_USE.md` |
| Hypothesis before results | `docs/HYPOTHESIS.md` (its commit predates all code and results: `git log --reverse`) |
| Controlled methodology | `docs/METHODOLOGY.md` §1; `results/<tag>/sysinfo.json`, `run_meta.json` |
| Correctness and sanity checks | `scripts/test.sh`; per-run checks summarized at the top of `summary.md` |
| Reproducible repository | `scripts/run_all.sh`; raw and processed data under `results/` |
| Negative / failure cases | pinned to a busy CPU (A3), streaming with huge pages (B3), huge pages that silently fail |
| Two mechanisms + interaction | A: placement; B: huge pages; interaction: `pair` experiment, Fig. 7 |
| perf counters / OS statistics | Linux: perf for the timed region only; Windows: page faults, `QueryWorkingSetEx`, migrations |
| AI-resilience checkpoint | `docs/METHODOLOGY.md` §5; `pitfall` experiment, Fig. 8 |
