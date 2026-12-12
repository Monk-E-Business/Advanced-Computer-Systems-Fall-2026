# Results summary — cloud-vm-xeon-ref

CPU: **Intel(R) Xeon(R) Processor @ 2.10GHz** · 2 logical CPUs, 2 cores, 1 L3 group(s), SMT off  
OS: Linux-6.18.44-fc-v1607-x86_64-with-glibc2.39  · virtualization-based security: n/a · hypervisor: yes  
Huge pages: THP enabled=always [madvise] never; defrag=always defer defer+madvise [madvise] never  
Clock (dependent-add chain, victim CPU): 3.21, 3.20, 3.21, 3.20 GHz · frequency policy: n/a (no cpufreq: VM or fixed)  
Placements: victim CPU 1, SMT sibling None, same-L3 core 0, other-L3 core None · rounds: 3 · perf counters: no

## Validity checks

| check | result | pass |
|---|---|---|
| jobs completed | 513/513 | True |
| 2 MiB runs backed by huge pages (huge_frac ≥ 0.9) | 243/243 (min 1.000) | True |
| 4 KiB runs have no huge pages (huge_frac = 0) | 243/243 | True |
| pointer chains verified as one full cycle | 396 pass, 0 fail, 48 too large to walk | True |
| affinity calls succeeded | 513/513 | True |
| pinned threads ended on their CPU | 372/372 | True |
| ping-pong: no lost updates | 3/3 | True |
| stream checksums | 18/18 | True |

## A1. Core-to-core latency (one-way cache-line transfer)

| relation | median ns | min ns | max ns | pairs |
|---|---|---|---|---|
| same_l3 | 93.1 | 93.1 | 93.1 | 1 |

## A2. Noisy neighbour: victim slowdown by where the neighbour is pinned (×, >1 = slower)

Victim pinned to CPU 1. `alu` = integer-throughput loop; `chase` = pointer chase in a 4 MiB buffer. Neighbour `spin` = integer loop; `stream` = read-modify-write sweep over 64 MiB.

| victim | hog | same_cpu | same_l3 |
|---|---|---|---|
| alu | spin | 2.00 | 0.99 |
| alu | stream | 1.92 | 0.95 |
| chase | spin | 2.20 | 1.03 |
| chase | stream | 2.33 | 1.02 |

## A3. Pinned vs unpinned (victim: 4 MiB pointer chase; busy = spinning thread pinned to the victim's CPU)

| cond | rel_throughput | p1 window (Mops/s) | migrations | cpus_used | l3_groups_used | ctx_switches |
|---|---|---|---|---|---|---|
| pinned_idle | 1.00 | 14.42 | 0.00 | 1.00 | 1.00 | 11.00 |
| unpinned_idle | 0.99 | 12.22 | 0.00 | 1.00 | 1.00 | 10.00 |
| pinned_busy | 0.49 | 3.57 | 0.00 | 1.00 | 1.00 | 374.00 |
| unpinned_busy | 1.03 | 9.47 | 1.00 | 2.00 | 1.00 | 55.00 |

## B1. Pointer chase over every cache line: ns per access

| ws | 2m | 4k | speedup_2m |
|---|---|---|---|
| 64 KiB | 4.96 | 4.96 | 1.00 |
| 256 KiB | 4.95 | 4.97 | 1.00 |
| 1 MiB | 5.09 | 6.80 | 1.34 |
| 4 MiB | 49.48 | 54.18 | 1.09 |
| 8 MiB | 55.54 | 60.32 | 1.09 |
| 16 MiB | 98.68 | 108.47 | 1.10 |
| 64 MiB | 158.59 | 163.05 | 1.03 |
| 256 MiB | 161.03 | 193.87 | 1.20 |
| 1 GiB | 156.73 | 226.60 | 1.45 |

## B2. Pointer chase, one line per 4 KiB page (TLB reach): ns per access

| ws | 2m | 4k | speedup_2m |
|---|---|---|---|
| 64 KiB | 1.56 | 1.55 | 1.00 |
| 256 KiB | 1.55 | 1.55 | 1.00 |
| 1 MiB | 1.57 | 2.99 | 1.91 |
| 4 MiB | 5.72 | 6.87 | 1.20 |
| 8 MiB | 5.05 | 8.66 | 1.72 |
| 16 MiB | 5.41 | 15.55 | 2.88 |
| 64 MiB | 6.16 | 20.51 | 3.33 |
| 256 MiB | 64.16 | 87.27 | 1.36 |
| 1 GiB | 166.30 | 233.96 | 1.41 |

## B3. Sequential read bandwidth (GB/s) — negative case

| ws | 2m | 4k | ratio_2m_over_4k |
|---|---|---|---|
| 64 MiB | 8.79 | 10.49 | 0.84 |
| 256 MiB | 12.03 | 9.47 | 1.27 |
| 1 GiB | 13.59 | 10.83 | 1.25 |

## B4. Allocate + first-touch cost

| pages | alloc_ms | touch_ms | ready_ms | faults | huge_frac | ws |
|---|---|---|---|---|---|---|
| 2m | 0.01 | 264.66 | 264.67 | 514.00 | 1.00 | 1 GiB |
| 4k | 0.01 | 488.97 | 488.98 | 262146.00 | 0.00 | 1 GiB |

## Interaction: placement × page size (two threads chasing their own buffers; mean ns per access)

| ws | where | 2m | 4k | speedup_2m |
|---|---|---|---|---|
| 6 MiB | solo | 56.05 | 53.12 | 0.95 |
| 6 MiB | same_l3 | 53.35 | 58.63 | 1.10 |
| 12 MiB | solo | 62.75 | 73.64 | 1.17 |
| 12 MiB | same_l3 | 65.15 | 89.42 | 1.37 |
| 256 MiB | solo | 165.78 | 186.35 | 1.12 |
| 256 MiB | same_l3 | 161.67 | 193.26 | 1.20 |

## AI-resilience checkpoint: flawed vs corrected random-access design (ns per access)

| ws | mode | 2m | 4k | speedup_2m |
|---|---|---|---|---|
| 16 MiB | independent loads (flawed) | 2.89 | 3.99 | 1.38 |
| 16 MiB | dependent chase (corrected) | 90.98 | 113.24 | 1.24 |
| 256 MiB | independent loads (flawed) | 6.47 | 12.56 | 1.94 |
| 256 MiB | dependent chase (corrected) | 164.28 | 190.92 | 1.16 |
| 1 GiB | independent loads (flawed) | 4.69 | 19.14 | 4.08 |
| 1 GiB | dependent chase (corrected) | 159.69 | 229.08 | 1.43 |

