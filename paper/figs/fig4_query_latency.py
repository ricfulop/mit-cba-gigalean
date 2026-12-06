"""Real FTS5 query latency & RLM declaration-slice token reduction. Regenerate: python paper/figs/fig4_query_latency.py"""

import json
import sys
from pathlib import Path

import numpy as np

FIGS_DIR = Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
sys.path.insert(0, str(FIGS_DIR))

from orx_figstyle import MUTED, PALETTE, TEXT, figure_grid, panel_labels, save, use_style


def _short_trace_label(trace: dict) -> str:
    stem = Path(trace["path"]).stem
    mapping = {
        "lean4_path2_uv_completion": "CBA: uv_completion",
        "bmn3_su2_su3_theorems": "CBA: bmn3_su2_su3",
        "wave11_pillar4_cosmo_susy_theorems": "CBA: cosmo_susy",
        "Basic": "PaperLib: HomogPolar" if "HomogPolar" in trace["path"] else "PaperLib: AffineMonoid",
        "AdditiveEnergy": "PaperLib: AdditiveEnergy",
    }
    return mapping.get(stem, stem[:20])


def main() -> None:
    use_style()
    bench = json.loads((ROOT_DIR / "paper" / "benchmark_results.json").read_text(encoding="utf-8"))
    queries = bench["query_records"]
    traces = bench["rlm_slice_traces"]

    fig, (ax_a, ax_b) = figure_grid(1, 2, width=TEXT, ratio=0.42)
    panel_labels([ax_a, ax_b])

    # Panel (a): 50 real FTS5 query latencies across all 404,191 indexed files
    groups = [
        ("Global\n(n=20)", [r["latency_ms"] for r in queries if r["kind"] == "global"], PALETTE["blue"]),
        ("Domain-scoped\n(n=15)", [r["latency_ms"] for r in queries if r["kind"] == "domain_scoped"], PALETTE["green"]),
        ("Paper catalog\n(n=15)", [r["latency_ms"] for r in queries if r["kind"] == "paper"], PALETTE["cyan"]),
    ]
    rng = np.random.default_rng(42)
    x_pos = np.arange(len(groups))
    for i, (_lbl, vals, col) in enumerate(groups):
        arr = np.sort(np.array(vals, dtype=float))
        jitter = rng.uniform(-0.14, 0.14, size=len(arr))
        ax_a.scatter(np.full_like(arr, i) + jitter, arr, s=16, color=col, alpha=0.55, edgecolors="none", zorder=2)
        p50 = float(np.median(arr))
        p5, p95 = float(np.percentile(arr, 5)), float(np.percentile(arr, 95))
        ax_a.plot([i - 0.22, i + 0.22], [p50, p50], color="black", linewidth=1.6, zorder=4)
        ax_a.plot([i, i], [p5, p95], color="black", linewidth=0.9, zorder=3)
        ax_a.annotate(
            f"p50={p50:.2f}",
            xy=(i, float(arr.max())),
            xytext=(0, 4),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=5.5,
        )

    ax_a.set_xticks(x_pos, [g[0] for g in groups])
    ax_a.set_ylabel("Query latency (ms)")
    ax_a.set_ylim(0, max(r["latency_ms"] for r in queries) * 1.25)
    ax_a.tick_params(axis="x", length=0)

    # Panel (b): Live RLM declaration-slice character reduction across 6 Lean 4 files
    t_labels = [_short_trace_label(t) for t in traces][::-1]
    raw_k = [t["raw_chars"] / 1000.0 for t in traces][::-1]
    slice_k = [t["slice_chars"] / 1000.0 for t in traces][::-1]
    ratios = [t["compression_ratio"] for t in traces][::-1]
    y_b = np.arange(len(traces))
    h = 0.34

    ax_b.barh(y_b + h / 2, raw_k, height=h, color=MUTED, edgecolor="black", linewidth=0.4, label="Full file")
    ax_b.barh(y_b - h / 2, slice_k, height=h, color=PALETTE["blue"], edgecolor="black", linewidth=0.4, label="RLM decl slice")
    for yi, rk, ratio in zip(y_b, raw_k, ratios):
        ax_b.text(rk + max(raw_k) * 0.02, yi, f"{ratio:.1f}x", va="center", ha="left", fontsize=5.5, color=PALETTE["blue"])

    ax_b.set_yticks(y_b, t_labels)
    ax_b.set_xlim(0, max(raw_k) * 1.28)
    ax_b.set_xlabel("Payload size (k chars)")
    ax_b.grid(axis="x")
    ax_b.grid(axis="y", visible=False)
    ax_b.tick_params(axis="y", length=0)
    ax_b.legend(loc="upper right", frameon=True, framealpha=0.95, edgecolor="black", fontsize=6.5)

    save(fig, str(FIGS_DIR / "fig4_query_latency"))


if __name__ == "__main__":
    main()
