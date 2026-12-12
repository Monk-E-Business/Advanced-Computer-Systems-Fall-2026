"""processed/*.csv -> figures/*.png

usage: python scripts/plot.py results/<tag>
"""
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

KiB, MiB = 1024, 1024 ** 2
C4K, C2M = "#c0504d", "#2e75b6"          # 4 KiB pages red, 2 MiB pages blue
PLACE = ["same_cpu", "smt", "same_l3", "other_l3"]
PLACE_LABEL = {"solo": "solo", "same_cpu": "same logical CPU", "smt": "SMT sibling", "same_l3": "same L3 (CCX)",
               "other_l3": "other L3 (CCX)", "none": "none"}
plt.rcParams.update({"figure.dpi": 130, "font.size": 9, "axes.grid": True, "grid.alpha": 0.3,
                     "axes.spines.top": False, "axes.spines.right": False})


def size_ticks(ax, lo, hi):
    ticks = [2 ** k for k in range(int(np.log2(lo)), int(np.log2(hi)) + 1, 2)]
    ax.set_xscale("log", base=2)
    ax.set_xticks(ticks)
    ax.set_xticklabels([f"{t // MiB}M" if t >= MiB else f"{t // KiB}K" for t in ticks], rotation=0)
    ax.set_xlim(lo / 1.2, hi * 1.2)


def vline(ax, x, text, color="0.4"):
    ax.axvline(x, color=color, ls=":", lw=1)
    ax.text(x, 0.98, " " + text, transform=ax.get_xaxis_transform(), rotation=90, va="top", ha="right",
            fontsize=7, color=color)


def save(fig, out, name):
    fig.tight_layout()
    fig.savefig(out / name)
    plt.close(fig)
    print("wrote", name)


def main():
    res = Path(sys.argv[1])
    proc, out = res / "processed", res / "figures"
    out.mkdir(exist_ok=True)
    meta = json.loads((res / "run_meta.json").read_text(encoding="utf-8"))
    P = meta["placements"]

    # ---- fig1: ping-pong matrix + by relation
    if (proc / "pingpong_matrix.csv").exists():
        m = pd.read_csv(proc / "pingpong_matrix.csv").values
        s = pd.read_csv(proc / "pingpong_summary.csv")
        fig, (a, b) = plt.subplots(1, 2, figsize=(10, 4.2), gridspec_kw={"width_ratios": [1.3, 1]})
        im = a.imshow(m, cmap="viridis_r")
        n = m.shape[0]
        if n <= 16:
            for i in range(n):
                for j in range(n):
                    if not np.isnan(m[i, j]):
                        a.text(j, i, f"{m[i, j]:.0f}", ha="center", va="center", fontsize=6,
                               color="w" if m[i, j] > np.nanmedian(m) else "k")
        a.set_xticks(range(n)); a.set_yticks(range(n)); a.grid(False)
        a.set_xlabel("logical CPU"); a.set_ylabel("logical CPU")
        a.set_title("One-way cache-line transfer latency (ns)")
        fig.colorbar(im, ax=a, shrink=0.8)
        b.bar([PLACE_LABEL[r] for r in s.relation], s["median ns"], color="#5b9bd5")
        b.errorbar(range(len(s)), s["median ns"], yerr=[s["median ns"] - s["min ns"], s["max ns"] - s["median ns"]],
                   fmt="none", ecolor="k", capsize=3)
        for i, (v, top) in enumerate(zip(s["median ns"], s["max ns"])):
            b.text(i, top * 1.02, f"{v:.0f} ns", ha="center", va="bottom", fontsize=8)
        b.set_ylim(0, s["max ns"].max() * 1.15)
        b.set_ylabel("ns (median over CPU pairs; bars = min–max)")
        b.set_title("By placement")
        save(fig, out, "fig1_core_to_core_latency.png")

    # ---- fig2: noisy neighbour
    if (proc / "neighbor.csv").exists():
        nb = pd.read_csv(proc / "neighbor.csv")
        victims = [v for v in ("alu", "chase") if v in set(nb.victim)]
        fig, axs = plt.subplots(1, len(victims), figsize=(5 * len(victims), 3.6), squeeze=False)
        for ax, v in zip(axs[0], victims):
            d = nb[(nb.victim == v) & (nb.hog != "none")]
            places = [p for p in PLACE if p in set(d["where"])]
            x = np.arange(len(places))
            for k, (hog, col) in enumerate((("spin", "#ed7d31"), ("stream", "#7030a0"))):
                vals = [d[(d["where"] == p) & (d.hog == hog)]["slowdown"].mean() for p in places]
                bars = ax.bar(x + (k - 0.5) * 0.38, vals, 0.38, label=f"neighbour: {hog}", color=col)
                for bb, val in zip(bars, vals):
                    ax.text(bb.get_x() + bb.get_width() / 2, val, f"{val:.2f}", ha="center", va="bottom", fontsize=7)
            ax.axhline(1, color="k", lw=0.8)
            ax.set_xticks(x); ax.set_xticklabels([PLACE_LABEL[p] for p in places])
            ax.set_ylabel("victim slowdown (×)")
            ax.set_title({"alu": "Victim: integer-throughput loop", "chase": "Victim: pointer chase, 4 MiB"}[v])
            ax.legend(fontsize=7)
        fig.suptitle(f"Noisy neighbour: where it is pinned relative to the victim (CPU {P['victim']})", fontsize=10)
        save(fig, out, "fig2_noisy_neighbour.png")

    # ---- fig3: pinned vs unpinned timelines
    if (proc / "sched_timeline.csv").exists():
        tl = pd.read_csv(proc / "sched_timeline.csv")
        sd = pd.read_csv(proc / "sched.csv").set_index("cond")
        conds = [c for c in ("pinned_idle", "unpinned_idle", "pinned_busy", "unpinned_busy") if c in set(tl.cond)]
        fig, axs = plt.subplots(len(conds), 1, figsize=(9, 1.6 * len(conds)), sharex=True, sharey=True)
        ymax = tl.rate.max() * 1.1
        for ax, c in zip(np.atleast_1d(axs), conds):
            d = tl[tl.cond == c]
            ax.plot(d.t, d.rate, lw=0.8, color="#2e75b6")
            ax.fill_between(d.t, 0, d.rate, alpha=0.15, color="#2e75b6")
            r = sd.loc[c]
            ax.set_title(f"{c.replace('_', ', ')}: throughput {r.rel_throughput:.2f}× of pinned-idle · "
                         f"{int(r.migrations)} migrations · {int(r.cpus_used)} CPU(s) used", fontsize=8, loc="left")
            ax.set_ylim(0, ymax)
            ax.set_ylabel("Mhops/s", fontsize=7)
        np.atleast_1d(axs)[-1].set_xlabel("time (s); each point is one ~10 ms measurement window")
        save(fig, out, "fig3_pinned_vs_unpinned.png")

    # ---- fig4/5: chase sweeps
    for exp, fname, title, lines in (
            ("chase_line", "fig4_chase_line.png", "Random pointer chase over every cache line",
             [(64 * 4 * KiB, "L1 DTLB reach, 4 KiB (64 entries)"), (2048 * 4 * KiB, "L2 DTLB reach, 4 KiB (2048 entries)")]),
            ("chase_page", "fig5_chase_page_tlb_reach.png", "One line per 4 KiB page: TLB reach in isolation",
             [(64 * 4 * KiB, "L1 DTLB reach, 4 KiB"), (2048 * 4 * KiB, "L2 DTLB reach, 4 KiB"),
              (64 * 2 * MiB, "L1 DTLB reach, 2 MiB")])):
        if not (proc / f"{exp}.csv").exists():
            continue
        t = pd.read_csv(proc / f"{exp}.csv")
        w = pd.read_csv(proc / f"{exp}_wide.csv")
        fig, (a, b) = plt.subplots(2, 1, figsize=(8, 5.6), sharex=True, gridspec_kw={"height_ratios": [2.2, 1]})
        for pages, col, lab in (("4k", C4K, "4 KiB pages"), ("2m", C2M, "2 MiB pages")):
            d = t[t.pages == pages].sort_values("ws")
            a.plot(d.ws, d.med, "o-", ms=3, color=col, label=lab)
            a.fill_between(d.ws, d.lo, d.hi, color=col, alpha=0.2)
        a.set_yscale("log")
        a.set_ylabel("ns per access (log)")
        a.set_title(title)
        a.legend()
        if "speedup_2m" in w:
            b.plot(w.ws, w.speedup_2m, "o-", ms=3, color="k")
            b.axhline(1, color="0.5", lw=0.8)
            b.set_ylabel("4 KiB time / 2 MiB time")
        for ax in (a, b):
            for x, lab in lines:
                vline(ax, x, lab if ax is a else "")
        size_ticks(b, t.ws.min(), t.ws.max())
        b.set_xlabel("buffer size (address span covered)" if exp == "chase_page" else "working set")
        save(fig, out, fname)

    # ---- fig6: stream + allocation
    if (proc / "stream.csv").exists() and (proc / "alloc.csv").exists():
        st = pd.read_csv(proc / "stream.csv")
        al = pd.read_csv(proc / "alloc.csv").set_index("pages")
        fig, (a, b) = plt.subplots(1, 2, figsize=(9, 3.4))
        sizes = sorted(set(st.ws))
        x = np.arange(len(sizes))
        for k, (pages, col) in enumerate((("4k", C4K), ("2m", C2M))):
            d = st[st.pages == pages].set_index("ws").reindex(sizes)
            a.bar(x + (k - 0.5) * 0.38, d.med, 0.38, color=col, label=f"{pages.upper().replace('K', ' KiB').replace('M', ' MiB')} pages",
                  yerr=[d.med - d.lo, d.hi - d.med], capsize=2)
        a.set_xticks(x); a.set_xticklabels([f"{s // MiB} MiB" for s in sizes])
        a.set_ylabel("GB/s"); a.set_title("Sequential read bandwidth"); a.legend(fontsize=7)
        names = [p for p in ("4k", "2m") if p in al.index]
        bars = b.bar([{"4k": "4 KiB pages", "2m": "2 MiB pages"}[p] for p in names], [al.loc[p, "ready_ms"] for p in names],
                     color=[C4K if p == "4k" else C2M for p in names])
        for bb, p in zip(bars, names):
            b.text(bb.get_x() + bb.get_width() / 2, bb.get_height(), f"{al.loc[p, 'ready_ms']:.0f} ms\n"
                   f"{int(al.loc[p, 'faults']):,} faults", ha="center", va="bottom", fontsize=8)
        b.set_ylabel("allocate + first touch (ms)")
        b.set_title(f"Allocate and touch {int(al['ws'].iloc[0]) // MiB} MiB")
        b.set_ylim(0, max(al.ready_ms) * 1.35)
        save(fig, out, "fig6_stream_and_allocation.png")

    # ---- fig7: interaction
    if (proc / "pair.csv").exists():
        pr = pd.read_csv(proc / "pair.csv")
        sizes = sorted(set(pr.ws))
        fig, axs = plt.subplots(2, len(sizes), figsize=(4 * len(sizes), 6), squeeze=False,
                                gridspec_kw={"height_ratios": [1.6, 1]})
        wide = pd.read_csv(proc / "pair_wide.csv")
        for j, ws in enumerate(sizes):
            a, b = axs[0][j], axs[1][j]
            d = pr[pr.ws == ws]
            places = [p for p in ("solo", "smt", "same_l3", "other_l3") if p in set(d["where"])]
            x = np.arange(len(places))
            for k, (pages, col) in enumerate((("4k", C4K), ("2m", C2M))):
                dd = d[d.pages == pages].set_index("where").reindex(places)
                a.bar(x + (k - 0.5) * 0.38, dd.med, 0.38, color=col, yerr=[dd.med - dd.lo, dd.hi - dd.med], capsize=2,
                      label="4 KiB pages" if pages == "4k" else "2 MiB pages")
            a.set_xticks(x); a.set_xticklabels([PLACE_LABEL[p] for p in places], fontsize=7)
            a.set_title(f"{ws // MiB} MiB per thread"); a.set_ylabel("ns per access (mean of threads)")
            if j == 0:
                a.legend(fontsize=7)
            w = wide[wide.ws == ws].set_index("where").reindex(places)
            if "speedup_2m" in w:
                bars = b.bar(x, w.speedup_2m, color="0.35")
                for bb, v in zip(bars, w.speedup_2m):
                    b.text(bb.get_x() + bb.get_width() / 2, v, f"{v:.2f}×", ha="center", va="bottom", fontsize=8)
                b.axhline(1, color="k", lw=0.8)
                b.set_ylim(min(0.9, w.speedup_2m.min() - 0.05), w.speedup_2m.max() * 1.15)
            b.set_xticks(x); b.set_xticklabels([PLACE_LABEL[p] for p in places], fontsize=7)
            b.set_ylabel("huge-page speedup")
        fig.suptitle("Interaction: placement changes how much huge pages help", fontsize=10)
        save(fig, out, "fig7_interaction_placement_x_pages.png")

    # ---- fig8: pitfall
    if (proc / "pitfall.csv").exists():
        pf = pd.read_csv(proc / "pitfall.csv")
        sizes = sorted(set(pf.ws))
        fig, ax = plt.subplots(figsize=(7.5, 3.6))
        x = np.arange(len(sizes))
        k = 0
        for mode, lab in (("gather", "independent loads (flawed)"), ("line", "dependent chase (corrected)")):
            for pages, col in (("4k", C4K), ("2m", C2M)):
                d = pf[(pf["mode"] == mode) & (pf.pages == pages)].set_index("ws").reindex(sizes)
                bars = ax.bar(x + (k - 1.5) * 0.2, d.med, 0.2, color=col, alpha=0.45 if mode == "gather" else 1,
                              hatch="//" if mode == "gather" else None, edgecolor="k", lw=0.4,
                              label=f"{lab}, {'4 KiB' if pages == '4k' else '2 MiB'}")
                for bb, v in zip(bars, d.med):
                    ax.text(bb.get_x() + bb.get_width() / 2, v, f"{v:.0f}", ha="center", va="bottom", fontsize=6)
                k += 1
        ax.set_yscale("log")
        ax.set_xticks(x); ax.set_xticklabels([f"{s // MiB} MiB" for s in sizes])
        ax.set_ylabel("ns per access (log)")
        ax.set_title("Flawed vs corrected random-access benchmark")
        lo, hi = ax.get_ylim()
        ax.set_ylim(lo, hi * 12)
        ax.legend(fontsize=7, ncol=2, loc="upper left")
        save(fig, out, "fig8_pitfall_independent_vs_dependent.png")


if __name__ == "__main__":
    main()
