"""raw/*.jsonl -> processed/*.csv + summary.md

Statistic: each job's samples -> median; across rounds -> median of the round medians, with the range
(min-max) of round medians as the spread.

usage: python scripts/analyze.py results/<tag>
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import relation, write_text  # noqa: E402

MiB = 1024 ** 2


def load(out, exp):
    p = out / "raw" / f"{exp}.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def ok(rec):
    r = rec.get("result")
    return bool(r) and r.get("ok", True)


def agg(df, by, col):
    g = df.groupby(by)[col]
    return pd.DataFrame({"med": g.median(), "lo": g.min(), "hi": g.max(), "n": g.count()}).reset_index()


def fmt_size(b):
    b = int(b)
    if b >= 1024 ** 3:
        return f"{b / 1024 ** 3:g} GiB"
    if b >= MiB:
        return f"{b / MiB:g} MiB"
    return f"{b / 1024:g} KiB"


def time_weighted(res):
    """Throughput over the whole run = total operations / total time.

    Each window reports ops/elapsed for its own duration; a window in which the thread was descheduled lasts
    longer than 10 ms. Averaging (or taking the median of) window rates gives every window equal weight and so
    under-counts exactly the time the thread lost; weighting each window by its duration does not.
    """
    rate = np.asarray(res["rate"], dtype=float)
    t = np.asarray(res.get("t") or np.arange(1, len(rate) + 1) * res["window_s"], dtype=float)
    dt = np.diff(np.concatenate([[0.0], t]))
    return float((rate * dt).sum() / dt.sum())


def md_table(df, floatfmt="{:.2f}"):
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    for _, row in df.iterrows():
        cells = []
        for c in cols:
            v = row[c]
            if isinstance(v, (float, np.floating)):
                cells.append("—" if np.isnan(v) else floatfmt.format(v))
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main():
    out = Path(sys.argv[1])
    proc = out / "processed"
    proc.mkdir(exist_ok=True)
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    topo, P = meta["topology"], meta["placements"]
    clocks = [c for c in meta.get("clock_ghz", []) if c]
    ghz = float(np.median(clocks)) if clocks else float("nan")
    sysinfo = {}
    if (out / "sysinfo.json").exists():
        sysinfo = json.loads((out / "sysinfo.json").read_text(encoding="utf-8"))
    md = [f"# Results summary — {out.name}", ""]
    cpu = sysinfo.get("cpu") or "?"
    md += [f"CPU: **{str(cpu).strip()}** · {sysinfo.get('logical_cpus')} logical CPUs, {sysinfo.get('physical_cores')} cores, "
           f"{sysinfo.get('l3_groups')} L3 group(s), SMT {'on' if sysinfo.get('smt_active') else 'off'}  ",
           f"OS: {sysinfo.get('os') or sysinfo.get('platform')} {sysinfo.get('build') or ''} · virtualization-based security: "
           f"{sysinfo.get('vbs', 'n/a')} · hypervisor: {sysinfo.get('hypervisor', sysinfo.get('hypervisor_present', '?'))}  ",
           f"Huge pages: {sysinfo.get('huge_page_status')}  ",
           f"Clock (dependent-add chain, victim CPU): {', '.join(f'{c:.2f}' for c in clocks)} GHz · frequency policy: "
           f"{sysinfo.get('power_plan') or sysinfo.get('governor')}  ",
           f"Placements: victim CPU {P['victim']}, SMT sibling {P['smt']}, same-L3 core {P['same_l3']}, "
           f"other-L3 core {P['other_l3']} · rounds: {meta['rounds']} · perf counters: {'yes' if meta.get('perf') else 'no'}",
           ""]

    # ------------------------------------------------------------ validity checks
    checks = []
    allrecs = {e: load(out, e) for e in ("pingpong", "neighbor", "sched", "chase_line", "chase_page", "stream",
                                         "alloc", "pair", "pitfall")}
    n_jobs = sum(len(v) for v in allrecs.values())
    failed = [(e, r) for e, v in allrecs.items() for r in v if not ok(r)]
    checks.append(("jobs completed", f"{n_jobs - len(failed)}/{n_jobs}", not failed))
    hf2, hf4 = [], []
    for e in ("chase_line", "chase_page", "stream", "alloc", "pitfall", "pair"):
        for r in allrecs[e]:
            if not ok(r):
                continue
            res = r["result"]
            vals = [res.get("huge_frac")] if e != "pair" else [res.get("huge_frac_a")] + (
                [res.get("huge_frac_b")] if res.get("cpu_b", -1) >= 0 else [])
            (hf2 if res.get("pages") == "2m" else hf4).extend(v for v in vals if v is not None)
    checks.append(("2 MiB runs backed by huge pages (huge_frac ≥ 0.9)",
                   f"{sum(v >= 0.9 for v in hf2)}/{len(hf2)} (min {min(hf2) if hf2 else float('nan'):.3f})",
                   bool(hf2) and all(v >= 0.9 for v in hf2)))
    checks.append(("4 KiB runs have no huge pages (huge_frac = 0)", f"{sum(v == 0 for v in hf4)}/{len(hf4)}",
                   bool(hf4) and all(v == 0 for v in hf4)))
    ver = [r["result"].get("verified") for e in ("chase_line", "chase_page", "pair", "pitfall") for r in allrecs[e] if ok(r)]
    checks.append(("pointer chains verified as one full cycle", f"{sum(v == 1 for v in ver)} pass, "
                   f"{sum(v == 0 for v in ver)} fail, {sum(v == -1 for v in ver)} too large to walk", not any(v == 0 for v in ver)))
    pins = [r["result"].get("pinned") for v in allrecs.values() for r in v if ok(r) and "pinned" in r["result"]]
    checks.append(("affinity calls succeeded", f"{sum(map(bool, pins))}/{len(pins)}", all(pins)))
    stay = [(r["result"]["cpu_end"], r["result"]["cpu"]) for e in ("chase_line", "chase_page") for r in allrecs[e]
            if ok(r) and r["result"].get("cpu", -1) >= 0]
    checks.append(("pinned threads ended on their CPU", f"{sum(a == b for a, b in stay)}/{len(stay)}", all(a == b for a, b in stay)))
    pc = [r["result"].get("counter_ok") for r in allrecs["pingpong"] if ok(r)]
    checks.append(("ping-pong: no lost updates", f"{sum(map(bool, pc))}/{len(pc)}", all(pc)))
    so = [r["result"].get("sum_ok") for r in allrecs["stream"] if ok(r)]
    checks.append(("stream checksums", f"{sum(map(bool, so))}/{len(so)}", all(so)))
    vt = pd.DataFrame(checks, columns=["check", "result", "pass"])
    vt.to_csv(proc / "validity.csv", index=False)
    md += ["## Validity checks", "", md_table(vt), ""]
    if failed:
        notes = sorted({(e, (r.get("result") or {}).get("note") or r.get("error", "")[:160]) for e, r in failed})
        md += ["Failed jobs:", ""] + [f"- `{e}`: {n}" for e, n in notes[:10]] + [""]

    # ------------------------------------------------------------ A1 ping-pong
    rows = [{"a": r["a"], "b": r["b"], "round": r["round"], "ns": float(np.median(r["result"]["ns"]))}
            for r in allrecs["pingpong"] if ok(r)]
    if rows:
        pp = agg(pd.DataFrame(rows), ["a", "b"], "ns")
        pp["relation"] = [relation(topo, a, b) for a, b in zip(pp.a, pp.b)]
        pp.to_csv(proc / "pingpong.csv", index=False)
        n = topo["ncpu"]
        m = np.full((n, n), np.nan)
        for _, r in pp.iterrows():
            m[int(r.a), int(r.b)] = m[int(r.b), int(r.a)] = r.med
        pd.DataFrame(m).to_csv(proc / "pingpong_matrix.csv", index=False)
        s = pp.groupby("relation")["med"].agg(["median", "min", "max", "count"]).reset_index()
        order = {"smt": 0, "same_l3": 1, "other_l3": 2}
        s = s.sort_values("relation", key=lambda c: c.map(order))
        s.columns = ["relation", "median ns", "min ns", "max ns", "pairs"]
        s.to_csv(proc / "pingpong_summary.csv", index=False)
        md += ["## A1. Core-to-core latency (one-way cache-line transfer)", "", md_table(s, "{:.1f}"), ""]

    # ------------------------------------------------------------ A2 noisy neighbour
    rows = []
    for r in allrecs["neighbor"]:
        if ok(r):
            rate = np.array(r["result"]["rate"])
            rows.append({"victim": r["victim"], "hog": r["hog"], "where": r["where"], "round": r["round"],
                         "rate": time_weighted(r["result"]), "p5": float(np.percentile(rate, 5))})
    if rows:
        nb = pd.DataFrame(rows)
        a1 = agg(nb, ["victim", "hog", "where"], "rate")
        a2 = agg(nb, ["victim", "hog", "where"], "p5")[["victim", "hog", "where", "med"]].rename(columns={"med": "p5"})
        nb = a1.merge(a2, on=["victim", "hog", "where"])
        base = nb[nb.hog == "none"].set_index("victim")["med"]
        nb["slowdown"] = [base[v] / m for v, m in zip(nb.victim, nb.med)]
        nb["p5_rel"] = [p / base[v] for v, p in zip(nb.victim, nb.p5)]
        nb.to_csv(proc / "neighbor.csv", index=False)
        piv = nb[nb.hog != "none"].pivot_table(index=["victim", "hog"], columns="where", values="slowdown").reset_index()
        cols = ["victim", "hog"] + [c for c in ("same_cpu", "smt", "same_l3", "other_l3") if c in piv.columns]
        md += ["## A2. Noisy neighbour: victim slowdown by where the neighbour is pinned (×, >1 = slower)", "",
               "Victim pinned to CPU %s. `alu` = integer-throughput loop; `chase` = pointer chase in a 4 MiB buffer. "
               "Neighbour `spin` = integer loop; `stream` = read-modify-write sweep over 64 MiB." % P["victim"], "",
               md_table(piv[cols]), ""]

    # ------------------------------------------------------------ A3 pinned vs unpinned
    rows, tl = [], []
    for r in allrecs["sched"]:
        if ok(r):
            res = r["result"]
            rate = np.array(res["rate"])
            cpus = res["cpus"]
            rows.append({"cond": r["cond"], "round": r["round"], "rate": time_weighted(res),
                         "p1": float(np.percentile(rate, 1)), "migrations": res["migrations"],
                         "cpus_used": len(set(cpus)), "l3_groups_used": len({topo["l3"][c] for c in cpus}),
                         "ctx_switches": res.get("ctx_switches", -1)})
            if r["round"] == 0:
                ts = res.get("t") or [(k + 1) * res["window_s"] for k in range(len(rate))]
                for x, c, t in zip(rate, cpus, ts):
                    tl.append({"cond": r["cond"], "t": t, "rate": x, "cpu": c})
    if rows:
        sd = pd.DataFrame(rows)
        g = sd.groupby("cond").median(numeric_only=True).reset_index().drop(columns="round")
        base = g.set_index("cond")["rate"].get("pinned_idle", np.nan)
        g["rel_throughput"] = g["rate"] / base
        order = {"pinned_idle": 0, "unpinned_idle": 1, "pinned_busy": 2, "unpinned_busy": 3}
        g = g.sort_values("cond", key=lambda c: c.map(order))
        g.to_csv(proc / "sched.csv", index=False)
        pd.DataFrame(tl).to_csv(proc / "sched_timeline.csv", index=False)
        show = g[["cond", "rel_throughput", "p1", "migrations", "cpus_used", "l3_groups_used", "ctx_switches"]].rename(
            columns={"p1": "p1 window (Mops/s)"})
        md += ["## A3. Pinned vs unpinned (victim: 4 MiB pointer chase; busy = spinning thread pinned to the victim's CPU)", "",
               md_table(show), ""]

    # ------------------------------------------------------------ B1/B2 chase sweeps
    def chase_table(exp):
        rows = []
        for r in allrecs[exp]:
            if ok(r):
                res = r["result"]
                d = {"ws": r["ws"], "pages": r["pages"], "round": r["round"], "ns": float(np.median(res["ns"])),
                     "huge_frac": res.get("huge_frac"), "faults": res.get("faults")}
                pf = r.get("perf") or {}
                if pf.get("dTLB-load-misses") is not None and res.get("hops"):
                    d["dtlb_miss_per_access"] = pf["dTLB-load-misses"] / res["hops"]
                rows.append(d)
        if not rows:
            return None
        df = pd.DataFrame(rows)
        t = agg(df, ["ws", "pages"], "ns")
        if "dtlb_miss_per_access" in df:
            t = t.merge(df.groupby(["ws", "pages"])["dtlb_miss_per_access"].median().reset_index(), on=["ws", "pages"], how="left")
        t["cycles"] = t["med"] * ghz
        t.to_csv(proc / f"{exp}.csv", index=False)
        w = t.pivot_table(index="ws", columns="pages", values="med").reset_index()
        if "4k" in w and "2m" in w:
            w["speedup_2m"] = w["4k"] / w["2m"]
        w.to_csv(proc / f"{exp}_wide.csv", index=False)
        return w

    for exp, title in (("chase_line", "B1. Pointer chase over every cache line: ns per access"),
                       ("chase_page", "B2. Pointer chase, one line per 4 KiB page (TLB reach): ns per access")):
        w = chase_table(exp)
        if w is not None:
            pick = [s for s in (64 * 1024, 256 * 1024, 1 * MiB, 4 * MiB, 8 * MiB, 16 * MiB, 64 * MiB, 256 * MiB, 1024 * MiB)
                    if s in set(w.ws)]
            sh = w[w.ws.isin(pick)].copy()
            sh["ws"] = sh.ws.map(fmt_size)
            md += [f"## {title}", "", md_table(sh), ""]

    # ------------------------------------------------------------ B3 stream, B4 alloc
    rows = [{"ws": r["ws"], "pages": r["pages"], "round": r["round"], "gbs": float(np.median(r["result"]["gbs"]))}
            for r in allrecs["stream"] if ok(r)]
    if rows:
        st = agg(pd.DataFrame(rows), ["ws", "pages"], "gbs")
        st.to_csv(proc / "stream.csv", index=False)
        w = st.pivot_table(index="ws", columns="pages", values="med").reset_index()
        if "4k" in w and "2m" in w:
            w["ratio_2m_over_4k"] = w["2m"] / w["4k"]
        w["ws"] = w.ws.map(fmt_size)
        md += ["## B3. Sequential read bandwidth (GB/s) — negative case", "", md_table(w), ""]
    rows = []
    for r in allrecs["alloc"]:
        if ok(r):
            res = r["result"]
            rows.append({"pages": r["pages"], "round": r["round"], "alloc_ms": res["alloc_s"] * 1e3,
                         "touch_ms": res["touch_s"] * 1e3, "ready_ms": (res["alloc_s"] + res["touch_s"]) * 1e3,
                         "faults": res["faults_alloc"] + res["faults_touch"], "huge_frac": res["huge_frac"],
                         "ws": res["ws"]})
    if rows:
        al = pd.DataFrame(rows).groupby("pages").median(numeric_only=True).reset_index().drop(columns="round")
        al.to_csv(proc / "alloc.csv", index=False)
        al["ws"] = al.ws.map(fmt_size)
        md += ["## B4. Allocate + first-touch cost", "", md_table(al), ""]

    # ------------------------------------------------------------ interaction
    rows = []
    for r in allrecs["pair"]:
        if ok(r):
            res = r["result"]
            meds = [float(np.median(res["ns_a"]))] + ([float(np.median(res["ns_b"]))] if res["ns_b"] else [])
            d = {"ws": r["ws"], "pages": r["pages"], "where": r["where"], "round": r["round"], "ns": float(np.mean(meds))}
            pf = r.get("perf") or {}
            if pf.get("dTLB-load-misses") is not None and res.get("hops"):
                d["dtlb_miss_per_access"] = pf["dTLB-load-misses"] / res["hops"]
            rows.append(d)
    if rows:
        df = pd.DataFrame(rows)
        pr = agg(df, ["ws", "pages", "where"], "ns")
        if "dtlb_miss_per_access" in df:
            pr = pr.merge(df.groupby(["ws", "pages", "where"])["dtlb_miss_per_access"].median().reset_index(),
                          on=["ws", "pages", "where"], how="left")
        solo = pr[pr["where"] == "solo"].set_index(["ws", "pages"])["med"]
        pr["slowdown_vs_solo"] = [m / solo.get((w, p), np.nan) for w, p, m in zip(pr.ws, pr.pages, pr.med)]
        pr.to_csv(proc / "pair.csv", index=False)
        w = pr.pivot_table(index=["ws", "where"], columns="pages", values="med").reset_index()
        if "4k" in w and "2m" in w:
            w["speedup_2m"] = w["4k"] / w["2m"]
        order = {"solo": 0, "smt": 1, "same_l3": 2, "other_l3": 3}
        w = w.sort_values(["ws", "where"], key=lambda c: c.map(order) if c.name == "where" else c)
        w.to_csv(proc / "pair_wide.csv", index=False)
        w["ws"] = w.ws.map(fmt_size)
        md += ["## Interaction: placement × page size (two threads chasing their own buffers; mean ns per access)", "",
               md_table(w), ""]

    # ------------------------------------------------------------ pitfall
    rows = [{"ws": r["ws"], "pages": r["pages"], "mode": r["mode"], "round": r["round"],
             "ns": float(np.median(r["result"]["ns"]))} for r in allrecs["pitfall"] if ok(r)]
    if rows:
        pf = agg(pd.DataFrame(rows), ["ws", "pages", "mode"], "ns")
        pf.to_csv(proc / "pitfall.csv", index=False)
        w = pf.pivot_table(index=["ws", "mode"], columns="pages", values="med").reset_index()
        if "4k" in w and "2m" in w:
            w["speedup_2m"] = w["4k"] / w["2m"]
        w["ws"] = w.ws.map(fmt_size)
        w["mode"] = w["mode"].map({"gather": "independent loads (flawed)", "line": "dependent chase (corrected)"})
        md += ["## AI-resilience checkpoint: flawed vs corrected random-access design (ns per access)", "",
               md_table(w), ""]

    write_text(out / "summary.md", "\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
