#!/usr/bin/env bash
# Build build/bench (Linux) or build/bench.exe (Windows, MSYS2 UCRT64 g++).
set -euo pipefail
cd "$(dirname "$0")/.."
CXX=${CXX:-g++}
mkdir -p build
FLAGS=(-std=c++17 -O2 -g -Wall -Wextra -fno-tree-vectorize -fno-tree-slp-vectorize)
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) OUT=build/bench.exe; LIBS=(-static -lpsapi) ;;
  *) OUT=build/bench; LIBS=(-pthread) ;;
esac
if [ -n "${CROSS_WIN:-}" ]; then OUT=build/bench.exe; LIBS=(-static -lpsapi); fi
"$CXX" "${FLAGS[@]}" src/bench.cpp -o "$OUT" "${LIBS[@]}"
{ echo "CXX=$CXX"; "$CXX" --version | head -1; echo "flags=${FLAGS[*]} ${LIBS[*]}"; } > build/compiler.txt
echo "built $OUT"
