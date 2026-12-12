"""Run every experiment as separate bench processes, in independent rounds with shuffled job order.
Each job's JSON result (all samples) is appended to <out>/raw/<experiment>.jsonl together with its round,
the exact command line and, on Linux when available, perf counters for the timed region only.

usage: python scripts/run_experiments.py --out results/<tag> [--quick] [--rounds 3] [--only chase_line,pair]
"""
import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import IS_WINDOWS, bench_path, placements, run_bench, topology, write_text  # noqa: E402

KiB, MiB, GiB = 1024, 1024 ** 2, 1024 ** 3
PERF_EVENTS = "cycles,instructions,dTLB-loads,dTLB-load-misses,page-faults,cpu-migrations,context-switches"


def two_per_octave(lo, hi):
    out, s = [], lo
    while s <= hi:
        out.append(s)
        if s * 3 // 2 <= hi:
            out.append(s * 3 // 2)
        s *= 2
    return sorted(set(x // 4096 * 4096 for x in out))


def build_jobs(topo, quick):
    P = placements(topo)
    v = P["victim"]
    jobs = []

    def add(exp, args, **key):
        jobs.append({"exp": exp, "args": [str(a) for a in args], "key": key})

    # ---- Mechanism A: affinity / placement ----
    n = topo["ncpu"]
    if quick:
        pairs = [(v, P[r]) for r in ("smt", "same_l3", "other_l3") if P[r] is not None]
    else:
        pairs = [(a, b) for a in range(n) for b in range(a + 1, n)]
    it, smp = (20000, 3) if quick else (100000, 5)
    for a, b in pairs:
        add("pingpong", ["pingpong", "--a", a, "--b", b, "--iters", it, "--samples", smp], a=a, b=b)

    dur = 0.4 if quick else 1.0
    targets = {"same_cpu": v, "smt": P["smt"], "same_l3": P["same_l3"], "other_l3": P["other_l3"]}
    for victim in ("alu", "chase"):
        add("neighbor", ["neighbor", "--victim-cpu", v, "--victim", victim, "--hog", "none", "--duration", dur],
            victim=victim, hog="none", where="none")
        for where, cpu in targets.items():
            if cpu is None:
                continue
            for hog in ("spin", "stream"):
                add("neighbor", ["neighbor", "--victim-cpu", v, "--victim", victim, "--hog-cpu", cpu, "--hog", hog,
                                 "--duration", dur], victim=victim, hog=hog, where=where)

    sdur = 1.0 if quick else 3.0
    for cond, vc, hog in (("pinned_idle", v, None), ("unpinned_idle", -1, None),
                          ("pinned_busy", v, v), ("unpinned_busy", -1, v)):
        args = ["neighbor", "--victim-cpu", vc, "--victim", "chase", "--duration", sdur]
        args += ["--hog", "spin", "--hog-cpu", hog] if hog is not None else ["--hog", "none"]
        add("sched", args, cond=cond)

    # ---- Mechanism B: huge pages / TLB ----
    line_sizes = [16 * KiB, 256 * KiB, 4 * MiB, 16 * MiB, 64 * MiB, 256 * MiB] if quick else two_per_octave(16 * KiB, 1 * GiB)
    page_sizes = [64 * KiB, 1 * MiB, 8 * MiB, 16 * MiB, 64 * MiB, 256 * MiB] if quick else two_per_octave(64 * KiB, 1 * GiB)
    smp = 3 if quick else 5
    for pages in ("4k", "2m"):
        for ws in line_sizes:
            add("chase_line", ["chase", "--mode", "line", "--ws", ws, "--pages", pages, "--cpu", v, "--samples", smp,
                               "--min-time", 0.1 if quick else 0.2], ws=ws, pages=pages)
        for ws in page_sizes:
            add("chase_page", ["chase", "--mode", "page", "--ws", ws, "--pages", pages, "--cpu", v, "--samples", smp,
                               "--min-time", 0.1 if quick else 0.2], ws=ws, pages=pages)
        for ws in ([64 * MiB, 256 * MiB] if quick else [64 * MiB, 256 * MiB, 1 * GiB]):
            add("stream", ["stream", "--ws", ws, "--pages", pages, "--cpu", v, "--samples", smp], ws=ws, pages=pages)
        add("alloc", ["alloc", "--ws", 256 * MiB if quick else 1 * GiB, "--pages", pages, "--cpu", v], pages=pages)
        # Pitfall demo: the flawed independent-load design next to the corrected dependent chase.
        for ws in ([256 * MiB] if quick else [16 * MiB, 256 * MiB, 1 * GiB]):
            for mode in ("gather", "line"):
                add("pitfall", ["chase", "--mode", mode, "--ws", ws, "--pages", pages, "--cpu", v, "--samples", smp],
                    ws=ws, pages=pages, mode=mode)

    # ---- Interaction: placement x page size ----
    for ws in ([6 * MiB, 256 * MiB] if quick else [6 * MiB, 12 * MiB, 256 * MiB]):
        for pages in ("4k", "2m"):
            for where in ("solo", "smt", "same_l3", "other_l3"):
                b = -1 if where == "solo" else P[where]
                if b is None:
                    continue
                add("pair", ["pair", "--cpus", f"{v},{b}", "--ws", ws, "--pages", pages, "--samples", 3 if quick else 5,
                             "--min-time", 0.15 if quick else 0.25], ws=ws, pages=pages, where=where)
    return jobs


def perf_usable():
    if IS_WINDOWS or not shutil.which("perf"):
        return False
    p = subprocess.run(["perf", "stat", "-x,", "-e", "cycles", "true"], capture_output=True, text=True)
    cyc = [l for l in p.stderr.splitlines() if ",cycles" in l]
    return p.returncode == 0 and bool(cyc) and cyc[0][:1].isdigit()


def run_with_perf(args, timeout):
    """perf stat counts only between the bench's enable/disable commands on the control FIFO."""
    d = tempfile.mkdtemp(prefix="perfctl")
    ctl, ack, outf = os.path.join(d, "ctl"), os.path.join(d, "ack"), os.path.join(d, "perf.csv")
    os.mkfifo(ctl)
    os.mkfifo(ack)
    env = dict(os.environ, PERF_CTL_FIFO=ctl, PERF_ACK_FIFO=ack)
    cmd = ["perf", "stat", "-x,", "-o", outf, "-D", "-1", "--control", f"fifo:{ctl},{ack}", "-e", PERF_EVENTS,
           "--", bench_path()] + args
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        out, rc = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired:
        out, rc = "timeout", -1
    obj = None
    for line in out.splitlines():
        if line.strip().startswith("{"):
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                pass
    counters = {}
    try:
        for line in open(outf, encoding="utf-8"):
            f = line.strip().split(",")
            if len(f) >= 3 and f[2]:
                try:
                    counters[f[2].split(":")[0]] = float(f[0])
                except ValueError:
                    counters[f[2].split(":")[0]] = None   # <not supported> / <not counted>
    except OSError:
        pass
    shutil.rmtree(d, ignore_errors=True)
    return obj, out, rc, counters


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--rounds", type=int, default=None)
    ap.add_argument("--only", default="", help="comma-separated experiment names")
    ap.add_argument("--allow-no-huge", action="store_true", help="continue even if 2 MiB pages are unavailable")
    ap.add_argument("--no-perf", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    rounds = a.rounds or (1 if a.quick else 3)

    hc, text, _ = run_bench(["hugecheck"])
    if not (hc and hc.get("usable")):
        msg = ("2 MiB pages are NOT available to this process:\n  " + (hc or {}).get("note", text) +
               "\n  " + (hc or {}).get("status", ""))
        if IS_WINDOWS:
            msg += ("\nOn Windows: grant your account 'Lock pages in memory' (secpol.msc -> Local Policies -> "
                    "User Rights Assignment), sign out and back in, then start the MSYS2 UCRT64 shell with "
                    "'Run as administrator'. See docs/WINDOWS.md.")
        if not a.allow_no_huge:
            sys.exit(msg + "\nRe-run with --allow-no-huge to measure anyway (all 2 MiB jobs will be recorded as failed).")
        print("WARNING: " + msg)

    topo = topology()
    P = placements(topo)
    write_text(out / "run_meta.json", json.dumps({"topology": topo, "placements": P, "rounds": rounds,
                                                  "quick": a.quick, "started": time.strftime("%Y-%m-%d %H:%M:%S")},
                                                 indent=1))
    print("placements:", P)
    use_perf = not a.no_perf and perf_usable()
    print("perf counters:", "yes (timed region only)" if use_perf else "no")

    only = set(filter(None, a.only.split(",")))
    clocks = []
    log = open(raw / "commands.log", "a", encoding="utf-8")
    files = {}
    t_start = time.time()
    for r in range(rounds):
        jobs = [j for j in build_jobs(topo, a.quick) if not only or j["exp"] in only]
        random.Random(1000 + r).shuffle(jobs)
        c, _, _ = run_bench(["clock", "--cpu", P["victim"]])
        clocks.append(c and c.get("ghz"))
        for i, job in enumerate(jobs):
            timeout = 900
            perf = {}
            if use_perf and job["exp"] != "pingpong":
                obj, text, rc, perf = run_with_perf(job["args"], timeout)
            else:
                obj, text, rc = run_bench(job["args"], timeout=timeout)
            rec = {"exp": job["exp"], "round": r, **job["key"], "rc": rc}
            if obj:
                rec["result"] = obj
            else:
                rec["error"] = text[-2000:]
            if perf:
                rec["perf"] = perf
            if job["exp"] not in files:
                files[job["exp"]] = open(raw / f"{job['exp']}.jsonl", "a", encoding="utf-8")
            files[job["exp"]].write(json.dumps(rec) + "\n")
            files[job["exp"]].flush()
            log.write(f"round={r} {' '.join([bench_path()] + job['args'])}\n")
            el = time.time() - t_start
            done = r * len(jobs) + i + 1
            total = rounds * len(jobs)
            status = "ok" if obj and obj.get("ok", True) else "FAILED"
            print(f"[{done}/{total}] r{r} {job['exp']:<10} {json.dumps(job['key'])[:70]:<70} {status}  "
                  f"elapsed {el / 60:.1f} min, ~{el / done * (total - done) / 60:.1f} min left", flush=True)
    c, _, _ = run_bench(["clock", "--cpu", P["victim"]])
    clocks.append(c and c.get("ghz"))
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    meta.update({"clock_ghz": clocks, "perf": use_perf, "finished": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "duration_min": round((time.time() - t_start) / 60, 1)})
    write_text(out / "run_meta.json", json.dumps(meta, indent=1))
    if not use_perf:
        write_text(raw / "perf_counters.txt",
                   "perf counters not collected: " + ("Windows (perf is Linux-only); OS statistics (page faults, "
                    "QueryWorkingSetEx large-page flags, processor-number sampling) are recorded instead."
                    if IS_WINDOWS else "perf missing or hardware events not available (e.g. inside a VM).") + "\n")


if __name__ == "__main__":
    main()
