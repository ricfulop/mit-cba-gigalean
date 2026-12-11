"""Extended Data Fig. 4: Per-model Depth-4 hop curves and downstream efficiency across 3 frontier labs.

Regenerate: python3 paper/figs/edfig4_deep4_per_model.py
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
    PALETTE,
    TEXT,
    figure_grid,
    panel_labels,
    save,
    use_style,
)


def main() -> None:
    use_style()
    snap_dir = ROOT_DIR / "paper" / "snapshot_20261208"
    deep4 = json.loads((snap_dir / "deep_chains_20_summary.json").read_text(encoding="utf-8"))

    fig, axes = figure_grid(2, 3, width=TEXT, ratio=0.72)
    top_axes = axes[0]
    bot_axes = axes[1]
    panel_labels(axes.ravel())

    models = [
        ("deep4_neon", "Gemini 4 Neon", "39/39 rechk", 1.04),
        ("deep4_gpt62", "GPT-6.2-Sol", "37/37 rechk", 0.32),
        ("deep4_opus", "Claude Opus 5.5", "39/40 rechk", 1.04),
    ]

    arm_styles = [
        ("C_cold", "C_cold", BASELINE, "--", "s", 1.3),
        ("D_cold", "D_cold", PALETTE["red"], ":", "D", 1.3),
        ("E_vbm", "E_vbm", PALETTE["green"], "-", "o", 1.7),
    ]

    xs_hops = np.array([1.0, 2.0, 3.0, 4.0])
    x_chain = 5.25

    for col_idx, (mkey, mlabel, dep_str, cost_ymax) in enumerate(models):
        ax_top = top_axes[col_idx]
        ax_bot = bot_axes[col_idx]
        mruns = deep4["runs"][mkey]["arms"]

        # Share top y-limits manually so clean single ylabel works cleanly without matplotlib shared-warning quirk
        for arm_key, alabel, col, ls, marker, lw in arm_styles:
            ov = mruns[arm_key]["overall"]
            hop_vals = [ov["by_hop"][f"hop_{h}"]["pass_rate"] * 100.0 for h in range(1, 5)]
            chain_val = ov["overall"]["full_chain_pass_rate"] * 100.0
            ax_top.plot(
                xs_hops,
                hop_vals,
                linestyle=ls,
                color=col,
                linewidth=lw,
                marker=marker,
                markersize=4.0,
                markeredgecolor="black",
                markeredgewidth=0.4,
                label=alabel if col_idx == 0 else None,
                zorder=4 if arm_key == "E_vbm" else 3,
            )
            ax_top.plot(
                [x_chain],
                [chain_val],
                linestyle="none",
                color=col,
                marker=marker,
                markersize=4.4,
                markeredgecolor="black",
                markeredgewidth=0.4,
                zorder=4 if arm_key == "E_vbm" else 3,
            )

        ax_top.axvline(4.62, color="#B0B0B0", linestyle="--", linewidth=0.7, zorder=2)
        ax_top.text(
            0.96,
            0.95,
            mlabel,
            transform=ax_top.transAxes,
            ha="right",
            va="top",
            fontsize=6.2,
            fontweight="bold",
            color="#111111",
            bbox={"boxstyle": "round,pad=0.2", "facecolor": "white", "edgecolor": "#DDDDDD", "alpha": 0.92},
        )
        ax_top.set_xticks([1.0, 2.0, 3.0, 4.0, x_chain], ["H1", "H2", "H3", "H4", "4-hop"])
        ax_top.set_xlim(0.6, 5.8)
        ax_top.set_ylim(15.0, 102.0)
        ax_top.set_yticks([20, 40, 60, 80, 100])
        ax_top.tick_params(axis="x", length=0, labelsize=5.5)
        ax_top.set_ylabel("Pass rate (%, n=20/hop)" if col_idx == 0 else "Pass rate (%)")
        if col_idx == 0:
            ax_top.legend(
                loc="lower left",
                fontsize=5.1,
                frameon=True,
                framealpha=0.95,
                edgecolor="#CCCCCC",
                borderpad=0.28,
                handletextpad=0.4,
            )

        # Bottom row: Downstream H2-H4 USD/solve + median wall seconds
        xb = np.arange(3, dtype=float)
        arm_order = [("C_cold", BASELINE), ("D_cold", PALETTE["red"]), ("E_vbm", PALETTE["green"])]
        costs = [mruns[ak]["overall"]["downstream_hops_2_4"]["cost_per_solve_usd"] for ak, _ in arm_order]
        walls = [mruns[ak]["overall"]["downstream_hops_2_4"]["median_wall_s"] for ak, _ in arm_order]
        cols = [c for _, c in arm_order]

        bars = ax_bot.bar(xb, costs, width=0.58, color=cols, edgecolor="black", linewidth=0.45, zorder=3)
        for rect, cv, wv in zip(bars, costs, walls):
            ax_bot.text(
                rect.get_x() + rect.get_width() / 2.0,
                cv + cost_ymax * 0.025,
                f"${cv:.2f}\n({wv:.0f}s)",
                ha="center",
                va="bottom",
                fontsize=5.0,
                color="#111111",
                parse_math=False,
            )

        ax_bot.text(
            0.96,
            0.95,
            f"F_without_prior:\n{dep_str}",
            transform=ax_bot.transAxes,
            ha="right",
            va="top",
            fontsize=5.0,
            color="#222222",
            bbox={"boxstyle": "round,pad=0.18", "facecolor": "white", "edgecolor": "#DDDDDD", "alpha": 0.92},
            parse_math=False,
        )
        ax_bot.set_xticks(xb, ["C_cold", "D_cold", "E_vbm"])
        ax_bot.set_ylim(0.0, cost_ymax)
        ax_bot.set_ylabel("H2\u20134 USD / solve")
        ax_bot.tick_params(axis="x", length=0, labelsize=5.8)

    save(fig, str(FIGS_DIR / "edfig4_deep4_per_model"))


if __name__ == "__main__":
    main()
