# Results summary — fixed

CPU: **AMD Ryzen 5 3600 6-Core Processor** · 12 logical CPUs, 6 cores, 2 L3 group(s), SMT on  
OS: Microsoft Windows 11 Pro 26200 · virtualization-based security: running · hypervisor: True  
Huge pages: SeLockMemoryPrivilege enabled; GetLargePageMinimum=2097152  
Clock (dependent-add chain, victim CPU): 3.96, 4.03, 4.02, 4.04 GHz · frequency policy: Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)  
Placements: victim CPU 2, SMT sibling 3, same-L3 core 4, other-L3 core 6 · rounds: 3 · perf counters: no

## Validity checks

| check | result | pass |
|---|---|---|
| jobs completed | 768/768 | True |
| 2 MiB runs backed by huge pages (huge_frac ≥ 0.9) | 279/279 (min 1.000) | True |
| 4 KiB runs have no huge pages (huge_frac = 0) | 279/279 | True |
| pointer chains verified as one full cycle | 432 pass, 0 fail, 48 too large to walk | True |
| affinity calls succeeded | 768/768 | True |
| pinned threads ended on their CPU | 372/372 | True |
| ping-pong: no lost updates | 198/198 | True |
| stream checksums | 18/18 | True |

## A1. Core-to-core latency (one-way cache-line transfer)

| relation | median ns | min ns | max ns | pairs |
|---|---|---|---|---|
| smt | 23.5 | 22.9 | 28.7 | 6 |
| same_l3 | 37.2 | 34.8 | 43.7 | 24 |
| other_l3 | 93.0 | 91.1 | 96.2 | 36 |

## A2. Noisy neighbour: victim slowdown by where the neighbour is pinned (×, >1 = slower)

Victim pinned to CPU 2. `alu` = integer-throughput loop; `chase` = pointer chase in a 4 MiB buffer. Neighbour `spin` = integer loop; `stream` = read-modify-write sweep over 64 MiB.

| victim | hog | same_cpu | smt | same_l3 | other_l3 |
|---|---|---|---|---|---|
| alu | spin | 1.94 | 1.88 | 0.98 | 0.98 |
| alu | stream | 1.95 | 1.16 | 0.99 | 0.99 |
| chase | spin | 2.10 | 1.00 | 1.00 | 1.00 |
| chase | stream | 2.52 | 11.83 | 13.23 | 1.04 |

## A3. Pinned vs unpinned (victim: 4 MiB pointer chase; busy = spinning thread pinned to the victim's CPU)

| cond | rel_throughput | p1 window (Mops/s) | migrations | cpus_used | l3_groups_used | ctx_switches |
|---|---|---|---|---|---|---|
| pinned_idle | 1.00 | 91.27 | 0.00 | 1.00 | 1.00 | -1.00 |
| unpinned_idle | 0.97 | 80.46 | 7.00 | 6.00 | 2.00 | -1.00 |
| pinned_busy | 0.47 | 24.67 | 0.00 | 1.00 | 1.00 | -1.00 |
| unpinned_busy | 1.00 | 82.38 | 1.00 | 2.00 | 1.00 | -1.00 |

## B1. Pointer chase over every cache line: ns per access

| ws | 2m | 4k | speedup_2m |
|---|---|---|---|
| 64 KiB | 2.43 | 2.44 | 1.00 |
| 256 KiB | 3.01 | 2.98 | 0.99 |
| 1 MiB | 7.88 | 8.15 | 1.03 |
| 4 MiB | 9.17 | 10.52 | 1.15 |
| 8 MiB | 9.66 | 11.48 | 1.19 |
| 16 MiB | 57.04 | 59.35 | 1.04 |
| 64 MiB | 84.45 | 95.24 | 1.13 |
| 256 MiB | 89.63 | 107.16 | 1.20 |
| 1 GiB | 91.30 | 114.22 | 1.25 |

## B2. Pointer chase, one line per 4 KiB page (TLB reach): ns per access

| ws | 2m | 4k | speedup_2m |
|---|---|---|---|
| 64 KiB | 0.99 | 0.99 | 1.00 |
| 256 KiB | 0.99 | 0.99 | 1.00 |
| 1 MiB | 1.12 | 1.62 | 1.44 |
| 4 MiB | 2.98 | 4.41 | 1.48 |
| 8 MiB | 3.05 | 4.65 | 1.52 |
| 16 MiB | 3.41 | 5.46 | 1.60 |
| 64 MiB | 9.57 | 19.83 | 2.07 |
| 256 MiB | 12.05 | 46.59 | 3.87 |
| 1 GiB | 91.94 | 115.37 | 1.25 |

## B3. Sequential read bandwidth (GB/s) — negative case

| ws | 2m | 4k | ratio_2m_over_4k |
|---|---|---|---|
| 64 MiB | 16.82 | 15.55 | 1.08 |
| 256 MiB | 16.88 | 17.66 | 0.96 |
| 1 GiB | 17.95 | 17.42 | 1.03 |

## B4. Allocate + first-touch cost

| pages | alloc_ms | touch_ms | ready_ms | faults | huge_frac | ws |
|---|---|---|---|---|---|---|
| 2m | 0.90 | 2.30 | 3.20 | 141.00 | 1.00 | 1 GiB |
| 4k | 0.01 | 79.45 | 79.45 | 262659.00 | 0.00 | 1 GiB |

## Interaction: placement × page size (two threads chasing their own buffers; mean ns per access)

| ws | where | 2m | 4k | speedup_2m |
|---|---|---|---|---|
| 6 MiB | solo | 9.35 | 11.35 | 1.21 |
| 6 MiB | smt | 10.70 | 12.56 | 1.17 |
| 6 MiB | same_l3 | 11.37 | 13.42 | 1.18 |
| 6 MiB | other_l3 | 9.52 | 11.07 | 1.16 |
| 12 MiB | solo | 16.34 | 21.30 | 1.30 |
| 12 MiB | smt | 70.79 | 73.92 | 1.04 |
| 12 MiB | same_l3 | 70.64 | 73.63 | 1.04 |
| 12 MiB | other_l3 | 12.94 | 19.90 | 1.54 |
| 256 MiB | solo | 89.59 | 107.55 | 1.20 |
| 256 MiB | smt | 93.16 | 111.68 | 1.20 |
| 256 MiB | same_l3 | 93.15 | 110.64 | 1.19 |
| 256 MiB | other_l3 | 90.98 | 108.59 | 1.19 |

## AI-resilience checkpoint: flawed vs corrected random-access design (ns per access)

| ws | mode | 2m | 4k | speedup_2m |
|---|---|---|---|---|
| 16 MiB | independent loads (flawed) | 3.71 | 4.05 | 1.09 |
| 16 MiB | dependent chase (corrected) | 58.23 | 59.07 | 1.01 |
| 256 MiB | independent loads (flawed) | 6.24 | 8.28 | 1.33 |
| 256 MiB | dependent chase (corrected) | 91.11 | 106.80 | 1.17 |
| 1 GiB | independent loads (flawed) | 6.24 | 10.19 | 1.63 |
| 1 GiB | dependent chase (corrected) | 91.35 | 113.56 | 1.24 |

