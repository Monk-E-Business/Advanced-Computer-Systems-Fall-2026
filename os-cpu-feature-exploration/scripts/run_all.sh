#!/usr/bin/env bash
# One command, whole pipeline: build -> correctness tests -> system info -> experiments -> analysis -> figures.
#
# Windows: run from an ELEVATED "MSYS2 UCRT64" shell (needed for 2 MiB pages, see docs/WINDOWS.md). Linux: any shell.
#
#   bash scripts/run_all.sh --tag my-pc            # full run (~20-30 min)
#   bash scripts/run_all.sh --quick --tag smoke    # short smoke run (~2-3 min)
#   extra options are passed to run_experiments.py: --rounds N, --only exp1,exp2, --allow-no-huge, --no-perf
set -euo pipefail
cd "$(dirname "$0")/.."
TAG="$(hostname 2>/dev/null || echo run)-$(date +%Y%m%d-%H%M)"; EXTRA=()
while [ $# -gt 0 ]; do
  case "$1" in
    --tag) TAG=$2; shift 2;;
    --quick|--allow-no-huge|--no-perf) EXTRA+=("$1"); shift;;
    --rounds|--only) EXTRA+=("$1" "$2"); shift 2;;
    *) echo "unknown option $1"; exit 2;;
  esac
done
export PYTHONUTF8=1
PY=${PYTHON:-}
if [ -z "$PY" ]; then
  for c in python3 python; do
    if command -v "$c" >/dev/null && "$c" -c "import sys; sys.exit(sys.version_info < (3, 8))" 2>/dev/null; then PY=$c; break; fi
  done
fi
if [ -z "$PY" ] || ! "$PY" -c "import numpy, pandas, matplotlib" 2>/dev/null; then
  echo "Python 3 with numpy, pandas and matplotlib is required (see README.md)."; exit 1
fi
OUT=results/$TAG
mkdir -p "$OUT/verification"
echo "== 1/6 build";        bash scripts/build.sh
echo "== 2/6 correctness";  bash scripts/test.sh "$OUT/verification/selftest.txt"
echo "== 3/6 sysinfo";      "$PY" scripts/sysinfo.py "$OUT"
echo "== 4/6 experiments (keep the machine idle and plugged in)"
"$PY" scripts/run_experiments.py --out "$OUT" "${EXTRA[@]}" 2>&1 | tee "$OUT/run.log"
echo "== 5/6 analyze";      "$PY" scripts/analyze.py "$OUT" > /dev/null
echo "== 6/6 plot";         "$PY" scripts/plot.py "$OUT"
cp build/compiler.txt "$OUT/verification/"
echo
echo "Done. Results: $OUT   (summary: $OUT/summary.md, figures: $OUT/figures/)"
