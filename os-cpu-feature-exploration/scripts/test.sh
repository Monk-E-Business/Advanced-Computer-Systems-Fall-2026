#!/usr/bin/env bash
# Correctness checks: the self-test (chain construction, huge-page verification, affinity, topology,
# ping-pong counter, timer) plus invariant checks on small real runs. Writes a log; exit 1 on failure.
#   bash scripts/test.sh [log-file]
set -uo pipefail
cd "$(dirname "$0")/.."
LOG=${1:-build/selftest.txt}
mkdir -p "$(dirname "$LOG")"
B=build/bench; [ -x build/bench.exe ] && [ -n "${MSYSTEM:-}${WINDIR:-}" ] && B=build/bench.exe
fail=0
{
  echo "# self-test  ($(date))"
  "$B" selftest || fail=1
  echo
  echo "# invariant checks on short runs"
  PAGES="4k"
  if "$B" hugecheck >/dev/null; then PAGES="4k 2m"; else echo "WARN 2 MiB pages unavailable to this shell: 2 MiB checks skipped (see docs/WINDOWS.md)"; fi
  for pages in $PAGES; do
    for mode in line page; do
      out=$("$B" chase --mode $mode --ws 32M --pages $pages --samples 1 --min-time 0.02)
      echo "$out" | grep -q '"verified":1' && echo "PASS chase $mode $pages: chain is one full cycle" \
        || { echo "FAIL chase $mode $pages: $out"; fail=1; }
    done
    out=$("$B" stream --ws 32M --pages $pages --samples 1)
    echo "$out" | grep -q '"sum_ok":true' && echo "PASS stream $pages checksum" || { echo "FAIL stream $pages: $out"; fail=1; }
  done
  out=$("$B" pair --cpus 1,0 --ws 4M --samples 1 --min-time 0.02)
  echo "$out" | grep -q '"verified":1' && echo "PASS pair: both chains verified" || { echo "FAIL pair: $out"; fail=1; }
  echo "$out" | grep -q '"cpu_end_a":1,"cpu_end_b":0' && echo "PASS pair: threads stayed on their CPUs" || { echo "FAIL pair placement: $out"; fail=1; }
  [ $fail = 0 ] && echo "ALL CHECKS PASSED" || echo "SOME CHECKS FAILED"
} 2>&1 | tee "$LOG"
grep -q "^FAIL" "$LOG" && exit 1 || exit 0
