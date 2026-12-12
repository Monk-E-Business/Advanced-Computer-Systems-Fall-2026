"""Shared helpers: locate the bench binary, run it, read/write UTF-8 files, CPU placement from topology."""
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IS_WINDOWS = os.name == "nt" or sys.platform.startswith(("win", "msys", "cygwin"))


def bench_path():
    for name in (("bench.exe",) if IS_WINDOWS else ("bench",)):
        p = ROOT / "build" / name
        if p.exists():
            return str(p)
    sys.exit("build/bench not found: run  bash scripts/build.sh  first")


def run_bench(args, timeout=900, env=None):
    """Run bench with a list of string args; return (json_dict_or_None, stdout, returncode)."""
    cmd = [bench_path()] + [str(a) for a in args]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return None, "timeout", -1
    obj = None
    for line in p.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                pass
    return obj, p.stdout + p.stderr, p.returncode


def write_text(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def topology():
    obj, out, rc = run_bench(["topo"])
    if not obj:
        sys.exit("bench topo failed:\n" + out)
    return obj


def placements(topo):
    """Choose the victim CPU and one partner CPU per relation, from the topology.

    victim   : first thread of a core that is not core 0 (CPU 0 takes most interrupts), in the L3 of core 0
    smt      : the victim's SMT sibling
    same_l3  : first thread of another core sharing the victim's L3 (avoiding core 0 when possible)
    other_l3 : first thread of a core in a different L3 (another CCX)
    A relation that the machine does not have maps to None.
    """
    core, l3 = topo["core"], topo["l3"]
    n = len(core)
    first_of_core = {}
    for cpu in range(n):
        first_of_core.setdefault(core[cpu], cpu)
    cores = sorted(first_of_core)
    vcore = cores[1] if len(cores) > 1 else cores[0]
    v = first_of_core[vcore]
    sib = next((c for c in range(n) if core[c] == vcore and c != v), None)
    same = [first_of_core[k] for k in cores if k != vcore and l3[first_of_core[k]] == l3[v]]
    same_pref = [c for c in same if core[c] != core[0]]
    same_l3 = (same_pref or same or [None])[0]
    other = [first_of_core[k] for k in cores if l3[first_of_core[k]] != l3[v]]
    other_l3 = other[0] if other else None
    return {"victim": v, "smt": sib, "same_l3": same_l3, "other_l3": other_l3}


def relation(topo, a, b):
    if a == b:
        return "same_cpu"
    if topo["core"][a] == topo["core"][b]:
        return "smt"
    if topo["l3"][a] == topo["l3"][b]:
        return "same_l3"
    return "other_l3"


def os_name():
    return platform.platform()
