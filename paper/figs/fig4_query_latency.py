"""Scaled retrieval latency, Recall@25, and 100-file signature reduction.

Regenerate: python paper/figs/fig4_query_latency.py
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib.ticker as mticker
import numpy as np

FIGS_DIR = Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
sys.path.insert(0, str(FIGS_DIR))

from orx_figstyle import BASELINE, PALETTE, TEXT, figure_grid, panel_labels, save, use_style


def main() -> None:
    use_style()
    snap_dir = ROOT_DIR / "paper" / "snapshot_20261208"
    bench = json.loads((ROOT_DIR / "paper" / "benchmark_results.json").read_text(encoding="utf-8"))
    ts = json.loads((snap_dir / "typesearch_200_results.json").read_text(encoding="utf-8"))
    slicing = json.loads((snap_dir / "decl_slicing_100_results.json").read_text(encoding="utf-8"))

    fig, axes = figure_grid(2, 2, width=TEXT, ratio=0.76)
    ax_a, ax_b, ax_c, ax_d = axes.flat
    panel_labels([ax_a, ax_b, ax_c, ax_d])

    # Panel (a): 50 warm local FTS5 file/paper latencies
    queries = bench["query_records"]
    groups = [
        ("Global\n(n=20)", [r["latency_ms"] for r in queries if r["kind"] == "global"], PALETTE["blue"]),
        ("Domain\n(n=15)", [r["latency_ms"] for r in queries if r["kind"] == "domain_scoped"], PALETTE["green"]),
        ("Catalog\n(n=15)", [r["latency_ms"] for r in queries if r["kind"] == "paper"], PALETTE["cyan"]),
    ]
    rng = np.random.default_rng(42)
    x_pos = np.arange(len(groups))
    for i, (_lbl, vals, col) in enumerate(groups):
        arr = np.sort(np.array(vals, dtype=float))
        jitter = rng.uniform(-0.14, 0.14, size=len(arr))
        ax_a.scatter(np.full_like(arr, i) + jitter, arr, s=14, color=col, alpha=0.55, edgecolors="none", zorder=2)
        p50 = float(np.median(arr))
        p5, p95 = float(np.percentile(arr, 5)), float(np.percentile(arr, 95))
        ax_a.plot([i - 0.22, i + 0.22], [p50, p50], color="black", linewidth=1.6, zorder=4)
        ax_a.plot([i, i], [p5, p95], color="black", linewidth=0.9, zorder=3)
        ax_a.annotate(
            f"p50={p50:.2f}",
            xy=(i, float(arr.max())),
            xytext=(0, 3),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=5.4,
        )

    ax_a.set_xticks(x_pos, [g[0] for g in groups])
    ax_a.set_ylabel("Warm local latency (ms)")
    ax_a.set_ylim(0, max(r["latency_ms"] for r in queries) * 1.24)
    ax_a.tick_params(axis="x", length=0)

    # Panel (b): Scaled Type Search (n=200 per index across 5 families, log scale)
    fams = [
        ("name_substring", "Name substr."),
        ("structural_concl", "Struct. concl."),
        ("multi_clause", "Multi-clause"),
        ("constant_concl", "Const. + concl."),
        ("repo_scoped", "Repo-scoped"),
    ]
    y_f = np.arange(len(fams), dtype=float)
    port_fam = ts["portable_4_37M"]["by_family"]
    full_fam = ts["full_74_45M"]["by_family"]

    for tier_lbl, fdict, dy, col, marker in [
        (f"Portable 4.37M (p50 {ts['portable_4_37M']['latency']['p50_ms']:.1f} ms)", port_fam, +0.15, PALETTE["blue"], "o"),
        (f"Full 74.45M (p50 {ts['full_74_45M']['latency']['p50_ms']:.1f} ms)", full_fam, -0.15, PALETTE["orange"], "s"),
    ]:
        for yi, (fk, _) in enumerate(fams):
            row = fdict[fk]
            ax_b.plot([row["min_ms"], row["p95_ms"]], [yi + dy, yi + dy], color=col, linewidth=1.4, alpha=0.85, zorder=2)
            ax_b.plot(
                [row["p50_ms"]],
                [yi + dy],
                marker=marker,
                color=col,
                markersize=4.3,
                markeredgecolor="black",
                markeredgewidth=0.45,
                label=tier_lbl if yi == 0 else None,
                zorder=4,
            )

    ax_b.set_xscale("log")
    ax_b.set_xlim(1.2, 4200.0)
    ax_b.set_xticks([2, 10, 50, 250, 1500])
    ax_b.xaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{int(v)}"))
    ax_b.xaxis.set_minor_formatter(mticker.NullFormatter())
    ax_b.set_yticks(y_f, [lbl for _, lbl in fams])
    ax_b.set_ylim(-0.6, len(fams) - 0.3)
    ax_b.set_xlabel("Type Search latency (ms, min–p95)")
    ax_b.grid(axis="x")
    ax_b.grid(axis="y", visible=False)
    ax_b.tick_params(axis="y", length=0)
    ax_b.legend(loc="upper right", frameon=True, framealpha=0.96, edgecolor="#CCCCCC", fontsize=5.2)

    # Panel (c): Bounded Type Search quality at n=200 (non-empty hit rate and Recall@25)
    metrics = ["Non-empty hits", "Target Recall@25"]
    vals_port = [ts["portable_4_37M"]["non_empty_rate"] * 100.0, ts["portable_4_37M"]["target_recall_at_25"] * 100.0]
    vals_full = [ts["full_74_45M"]["non_empty_rate"] * 100.0, ts["full_74_45M"]["target_recall_at_25"] * 100.0]
    xc = np.arange(len(metrics))
    w = 0.30
    b1 = ax_c.bar(xc - w / 2, vals_port, width=w, color=PALETTE["blue"], edgecolor="black", linewidth=0.45, label="Portable 4.37M")
    b2 = ax_c.bar(xc + w / 2, vals_full, width=w, color=PALETTE["orange"], edgecolor="black", linewidth=0.45, label="Full 74.45M")
    for bar_group in (b1, b2):
        for rect in bar_group:
            h = rect.get_height()
            ax_c.text(
                rect.get_x() + rect.get_width() / 2,
                h + 2.0,
                f"{h:.1f}%",
                ha="center",
                va="bottom",
                fontsize=5.6,
                color="#222222",
                parse_math=False,
            )
    ax_c.set_xticks(xc, metrics)
    ax_c.set_ylim(0, 114.0)
    ax_c.set_yticks([0, 25, 50, 75, 100])
    ax_c.set_ylabel("Queries (%, n=200)")
    ax_c.tick_params(axis="x", length=0)
    ax_c.legend(loc="lower left", frameon=True, framealpha=0.95, edgecolor="#CCCCCC", fontsize=5.6)

    # Panel (d): 100-file signature slicing lexical-token reduction across 10 repos
    repo_names = {
        "Verilean/sparkle": "Sparkle",
        "lean-dojo/TorchLean": "TorchLean",
        "leanprover-community/physlib": "PhysLib",
        "AlexKontorovich/PrimeNumberTheoremAnd": "PNT+",
        "cslib-community/cslib-frontier": "CSLib-Front.",
        "google-deepmind/formal-papers": "Formal Papers",
        "TauCetiProject/TauCeti": "TauCeti",
        "ImperialCollegeLondon/FLT": "FLT",
        "leanprover-community/mathlib4": "Mathlib4",
        "Verified-zkEVM/ArkLib": "ArkLib",
    }
    by_repo = defaultdict(list)
    for rec in slicing["records"]:
        by_repo[rec["repo"]].append(float(rec["token_compression"]))

    # Sort ascending so highest median is at the top
    repo_rows = sorted(
        [(repo_names.get(r, r), vals, float(np.median(vals))) for r, vals in by_repo.items()],
        key=lambda t: t[2],
    )
    rng_d = np.random.default_rng(7)
    for yi, (short_name, vals, med) in enumerate(repo_rows):
        yj = np.full(len(vals), yi, dtype=float) + rng_d.uniform(-0.16, 0.16, size=len(vals))
        ax_d.scatter(vals, yj, s=11, color=PALETTE["cyan"], alpha=0.60, edgecolors="none", zorder=2)
        ax_d.plot([med], [yi], "D", color=PALETTE["blue"], markersize=4.0, markeredgecolor="black", markeredgewidth=0.45, zorder=4)

    agg_tok = float(slicing["aggregate_token_compression"])
    ax_d.axvline(agg_tok, color=BASELINE, linestyle="--", linewidth=1.0, zorder=3)
    ax_d.text(
        agg_tok * 1.14,
        0.55,
        f"Agg. {agg_tok:.2f}x tokens\n({slicing['aggregate_char_compression']:.2f}x chars)",
        fontsize=5.3,
        color="#222222",
        va="center",
        ha="left",
        bbox={"boxstyle": "round,pad=0.20", "facecolor": "white", "edgecolor": "none", "alpha": 0.88},
        zorder=5,
        parse_math=False,
    )

    ax_d.set_xscale("log")
    ax_d.set_xlim(1.5, 52.0)
    ax_d.set_xticks([2, 4, 8, 16, 32])
    ax_d.xaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{int(v)}x"))
    ax_d.xaxis.set_minor_formatter(mticker.NullFormatter())
    ax_d.set_yticks(np.arange(len(repo_rows)), [r[0] for r in repo_rows])
    ax_d.set_ylim(-0.6, len(repo_rows) - 0.35)
    ax_d.set_xlabel("Lexical-token reduction (log, n=100 files)")
    ax_d.grid(axis="x")
    ax_d.grid(axis="y", visible=False)
    ax_d.tick_params(axis="y", length=0, labelsize=6.2)

    save(fig, str(FIGS_DIR / "fig4_query_latency"))


if __name__ == "__main__":
    main()
