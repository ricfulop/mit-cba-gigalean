"""Five-condition Lean 4.36.0 proving evaluation across strata and cost-accuracy Pareto frontier.

Regenerate: python paper/figs/fig6_five_condition_eval.py
"""

import json
import sys
from pathlib import Path

import numpy as np

FIGS_DIR = Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
sys.path.insert(0, str(FIGS_DIR))

from orx_figstyle import (  # noqa: E402
    BASELINE,
    MUTED,
    PALETTE,
    TEXT,
    family,
    figure_grid,
    panel_labels,
    pareto_front,
    save,
    use_style,
)


def main() -> None:
    use_style()
    snap_path = ROOT_DIR / "paper" / "snapshot_20261208" / "five_condition_strata_stats.json"
    data = json.loads(snap_path.read_text(encoding="utf-8"))
    strata = data["strata"]

    blues = family("blue", 3, lightest=0.52)
    methods = [
        ("A_model_only", "A: Model only", MUTED, "o"),
        ("B_mathlib_search", "B: Mathlib search", PALETTE["orange"], "s"),
        ("C_gigalean_flat", "C: GigaLean flat", blues[0], "^"),
        ("D_rlm_gigalean", "D: RLM + GigaLean", blues[1], "D"),
        ("E_rlm_gigalean_vbm", "E: RLM + GigaLean + VBM", blues[2], "*"),
    ]

    groups = [
        ("non_mathlib", f"Non-Mathlib\n(n={strata['non_mathlib']['A_model_only']['n']})"),
        (
            "non_mathlib_chain_ge2",
            f"NM chain ≥ 2\n(n={strata['non_mathlib_chain_ge2']['A_model_only']['n']})",
        ),
        ("mathlib", f"Mathlib core\n(n={strata['mathlib']['A_model_only']['n']})"),
        ("all", f"All tasks\n(n={strata['all']['A_model_only']['n']})"),
    ]

    fig, (ax_a, ax_b) = figure_grid(
        1,
        2,
        width=TEXT,
        ratio=0.47,
        gridspec_kw={"width_ratios": [1.32, 1.0]},
    )
    panel_labels([ax_a, ax_b])

    # Panel (a): Kernel-verified pass rate (%) across strata
    x = np.arange(len(groups), dtype=float)
    width = 0.80 / len(methods)
    for i, (key, label, col, _marker) in enumerate(methods):
        offset = (i - (len(methods) - 1) / 2.0) * width
        vals = [strata[g][key]["pass_rate"] * 100.0 for g, _ in groups]
        bars = ax_a.bar(
            x + offset,
            vals,
            width,
            label=label,
            color=col,
            edgecolor="black",
            linewidth=0.4,
            zorder=3,
        )
        for rect, val in zip(bars, vals):
            h = rect.get_height()
            ax_a.text(
                rect.get_x() + rect.get_width() / 2.0,
                h + 1.5,
                f"{val:.1f}",
                ha="center",
                va="bottom",
                fontsize=5.0,
                rotation=90,
                color="#222222",
                parse_math=False,
            )

    ax_a.set_xticks(x, [lbl for _, lbl in groups])
    ax_a.set_ylabel("Kernel-verified pass rate (%)")
    ax_a.set_ylim(0.0, 126.0)
    ax_a.set_yticks([0, 20, 40, 60, 80, 100])
    ax_a.tick_params(axis="x", length=0, labelsize=6.0)
    ax_a.legend(
        loc="upper left",
        ncol=2,
        frameon=True,
        framealpha=0.96,
        edgecolor="#CCCCCC",
        fontsize=5.0,
        columnspacing=0.7,
        handletextpad=0.4,
        borderpad=0.35,
    )

    # Panel (b): Non-Mathlib (n=89) pass rate vs API-equivalent cost per solved proof
    nm = strata["non_mathlib"]
    xs = [float(nm[k]["cost_per_solve_usd"]) for k, _, _, _ in methods]
    ys = [float(nm[k]["pass_rate"]) * 100.0 for k, _, _, _ in methods]
    lo_errs = [max(0.0, (nm[k]["pass_rate"] - nm[k]["pass_ci95"][0]) * 100.0) for k, _, _, _ in methods]
    hi_errs = [max(0.0, (nm[k]["pass_ci95"][1] - nm[k]["pass_rate"]) * 100.0) for k, _, _, _ in methods]

    front = pareto_front(xs, ys, minimize_x=True, maximize_y=True)
    if len(front) > 1:
        ax_b.plot([xs[i] for i in front], [ys[i] for i in front], "--", color=BASELINE, linewidth=0.9, zorder=2)

    label_offsets = {
        "E_rlm_gigalean_vbm": (-14, 4, "left", "bottom"),
        "C_gigalean_flat": (7, 6, "left", "bottom"),
        "D_rlm_gigalean": (7, 0, "left", "center"),
        "A_model_only": (-7, 0, "right", "center"),
        "B_mathlib_search": (7, -4, "left", "top"),
    }

    for idx, (key, _label, col, marker) in enumerate(methods):
        st = nm[key]
        xv, yv = xs[idx], ys[idx]
        ax_b.errorbar(
            [xv],
            [yv],
            yerr=[[lo_errs[idx]], [hi_errs[idx]]],
            fmt="none",
            ecolor=col,
            elinewidth=1.0,
            capsize=2.5,
            zorder=2,
        )
        msize = 7.2 if marker == "*" else 5.2
        ax_b.plot(
            [xv],
            [yv],
            marker=marker,
            markersize=msize,
            color=col,
            markeredgecolor="black",
            markeredgewidth=0.5,
            zorder=4,
        )
        out_k = st["output_tokens_per_solve"] / 1000.0
        short_tag = key.split("_", 1)[0]
        dx, dy, ha, va = label_offsets[key]
        suffix = " [Pareto]" if idx in set(front.tolist()) and len(front) == 1 else ""
        anchor_y = yv + hi_errs[idx] if key == "E_rlm_gigalean_vbm" else yv
        ax_b.annotate(
            f"{short_tag}: {yv:.1f}%, ${xv:.2f}{suffix}\n({out_k:.1f}k out tok)",
            xy=(xv, anchor_y),
            xytext=(dx, dy),
            textcoords="offset points",
            ha=ha,
            va=va,
            fontsize=5.2,
            color="#222222",
            bbox={"boxstyle": "round,pad=0.15", "facecolor": "white", "edgecolor": "none", "alpha": 0.85},
            zorder=5,
            parse_math=False,
        )

    ax_b.set_xlim(0.30, 0.62)
    ax_b.set_ylim(24.0, 90.0)
    ax_b.set_xticks([0.35, 0.40, 0.45, 0.50, 0.55, 0.60])
    ax_b.set_yticks([30, 40, 50, 60, 70, 80])
    ax_b.set_xlabel("API-equiv. cost / non-Mathlib solve (USD)")
    ax_b.set_ylabel("Non-Mathlib pass rate (%, 95% CI)")
    ax_b.grid(True)

    save(fig, str(FIGS_DIR / "fig6_five_condition_eval"))


if __name__ == "__main__":
    main()
