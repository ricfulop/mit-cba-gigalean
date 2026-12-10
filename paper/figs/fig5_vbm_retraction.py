"""VBM retraction scaling (N=100..10,000) and N=10,000 phase breakdown.

Regenerate: python paper/figs/fig5_vbm_retraction.py
"""

import json
import sys
from pathlib import Path

import matplotlib.ticker as mticker
import numpy as np

FIGS_DIR = Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
sys.path.insert(0, str(FIGS_DIR))

from orx_figstyle import MUTED, PALETTE, TEXT, figure_grid, panel_labels, save, use_style


def main() -> None:
    use_style()
    snap_dir = ROOT_DIR / "paper" / "snapshot_20261208"
    vbm = json.loads((snap_dir / "vbm_retraction_results.json").read_text(encoding="utf-8"))
    scales_dict = vbm["scales"]
    scale_ints = [100, 1000, 10000]

    scenarios = [
        ("megatheorem_discharge", "Megatheorem discharge", PALETTE["red"], "D"),
        ("multi_repo_batch_change", "Multi-repo batch", PALETTE["orange"], "s"),
        ("hub_change", "Hub change", PALETTE["blue"], "o"),
        ("leaf_change", "Leaf change", PALETTE["green"], "^"),
        ("same_sha_noop", "Same-SHA no-op", "#6E6E6E", "v"),
    ]

    fig, (ax_a, ax_b) = figure_grid(1, 2, width=TEXT, ratio=0.45)
    panel_labels([ax_a, ax_b])

    # Panel (a): Log-log total invalidation latency vs store size (p50 with min-p95 whiskers)
    x_offsets = [0.91, 0.955, 1.0, 1.045, 1.09]
    for idx, (key, label, col, marker) in enumerate(scenarios):
        xs = np.array([s * x_offsets[idx] for s in scale_ints], dtype=float)
        p50s = np.array([scales_dict[str(s)][key]["total_latency"]["p50_ms"] for s in scale_ints], dtype=float)
        mins = np.array([scales_dict[str(s)][key]["total_latency"]["min_ms"] for s in scale_ints], dtype=float)
        p95s = np.array([scales_dict[str(s)][key]["total_latency"]["p95_ms"] for s in scale_ints], dtype=float)
        yerr = np.vstack([np.maximum(0.0, p50s - mins), np.maximum(0.0, p95s - p50s)])
        ax_a.errorbar(
            xs,
            p50s,
            yerr=yerr,
            color=col,
            marker=marker,
            markersize=4.0,
            linewidth=1.35,
            elinewidth=0.85,
            capsize=2.0,
            label=label,
            zorder=3,
        )

    ax_a.set_xscale("log")
    ax_a.set_yscale("log")
    ax_a.set_xticks(scale_ints, ["100", "1,000", "10,000"])
    ax_a.xaxis.set_minor_formatter(mticker.NullFormatter())
    ax_a.set_ylim(0.22, 520.0)
    ax_a.set_yticks([0.5, 1, 5, 10, 50, 100])
    ax_a.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{v:g}"))
    ax_a.yaxis.set_minor_formatter(mticker.NullFormatter())
    ax_a.set_xlabel("Stored VBM blocks (N, log)")
    ax_a.set_ylabel("Total invalidation latency (ms, log)")
    ax_a.grid(True, which="major")
    ax_a.legend(
        loc="upper left",
        frameon=True,
        framealpha=0.95,
        edgecolor="#CCCCCC",
        fontsize=6.0,
        handlelength=1.6,
    )
    ax_a.text(
        0.03,
        0.04,
        "300 trials: 100% recall, 0% false",
        transform=ax_a.transAxes,
        ha="left",
        va="bottom",
        fontsize=5.5,
        color="#333333",
        bbox={"boxstyle": "round,pad=0.22", "facecolor": "white", "edgecolor": "#DDDDDD", "linewidth": 0.5},
        parse_math=False,
    )

    # Panel (b): N=10,000 median detect vs BFS SQLite retraction stacked bars + retracted counts
    s10k = scales_dict["10000"]
    # Plot bottom-to-top so slowest/largest sits cleanly at the top under legend/header clearance
    rev_scen = list(reversed(scenarios))
    y_pos = np.arange(len(rev_scen))
    detect_vals = [s10k[k]["detect_latency"]["p50_ms"] for k, _, _, _ in rev_scen]
    retract_vals = [s10k[k]["retract_latency"]["p50_ms"] for k, _, _, _ in rev_scen]
    tot_bars = [d + r for d, r in zip(detect_vals, retract_vals)]
    tot_p50s = [s10k[k]["total_latency"]["p50_ms"] for k, _, _, _ in rev_scen]
    ret_counts = [s10k[k]["observed_retracted_count"] for k, _, _, _ in rev_scen]
    labels_b = [lbl for _, lbl, _, _ in rev_scen]

    ax_b.barh(
        y_pos,
        detect_vals,
        height=0.52,
        color=PALETTE["cyan"],
        edgecolor="black",
        linewidth=0.45,
        label="SHA/path check (p50)",
    )
    ax_b.barh(
        y_pos,
        retract_vals,
        left=detect_vals,
        height=0.52,
        color=PALETTE["blue"],
        edgecolor="black",
        linewidth=0.45,
        label="BFS SQLite update (p50)",
    )

    for yi, tb, tp, cnt in zip(y_pos, tot_bars, tot_p50s, ret_counts):
        fmt_ms = f"{tp:.2f}" if tp < 5.0 else f"{tp:.1f}"
        ax_b.text(
            tb + 3.0,
            yi,
            f"{fmt_ms} ms ({cnt:,})",
            va="center",
            ha="left",
            fontsize=5.6,
            color="#222222",
            parse_math=False,
        )

    ax_b.set_yticks(y_pos, labels_b)
    ax_b.set_xlim(0, 178.0)
    ax_b.set_ylim(-0.98, len(rev_scen) - 0.35)
    ax_b.set_xlabel("Latency at N = 10,000 blocks (ms)")
    ax_b.grid(axis="x")
    ax_b.grid(axis="y", visible=False)
    ax_b.tick_params(axis="y", length=0)
    ax_b.legend(
        loc="lower right",
        bbox_to_anchor=(0.99, 0.16),
        frameon=True,
        framealpha=0.95,
        edgecolor="#CCCCCC",
        fontsize=6.0,
    )
    ax_b.text(
        0.98,
        0.04,
        f"Lean 4.36.0 kernel check: 2/2 broken retracted ({vbm['real_lean_kernel_check']['total_ms']:.2f} ms)",
        transform=ax_b.transAxes,
        ha="right",
        va="bottom",
        fontsize=5.4,
        color=PALETTE["green"],
        fontweight="bold",
        parse_math=False,
    )

    save(fig, str(FIGS_DIR / "fig5_vbm_retraction"))


if __name__ == "__main__":
    main()
