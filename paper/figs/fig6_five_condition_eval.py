"""Updated Fig. 6: Round 2 five-condition proving and 3-model Depth-4 deep chains.

Regenerate: python3 paper/figs/fig6_five_condition_eval.py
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
    r2_stats = json.loads((snap_dir / "five_condition_v2_strata_stats.json").read_text(encoding="utf-8"))
    deep4 = json.loads((snap_dir / "deep_chains_20_summary.json").read_text(encoding="utf-8"))

    fig, (ax_a, ax_b) = figure_grid(
        1,
        2,
        width=TEXT,
        ratio=0.47,
        gridspec_kw={"width_ratios": [1.08, 1.0]},
    )
    panel_labels([ax_a, ax_b])

    # ------------------------------------------------------------------
    # Panel (a): Round 2 non-Mathlib (n=89) pass rate across conditions
    # GPT-6.2-Sol (S1 + scoped E) vs Opus 5.5 (S1-S2 mean + range whiskers)
    # ------------------------------------------------------------------
    opus_s1 = r2_stats["sweeps"]["full_v2_opus_s1"]["strata"]["non_mathlib"]
    opus_s2 = r2_stats["sweeps"]["full_v2_opus_s2"]["strata"]["non_mathlib"]
    opus_es = r2_stats["option1_e_scoped"]["full_v2_opus_e_scoped"]["strata"]["non_mathlib"]
    gpt_s1 = r2_stats["sweeps"]["full_v2_gpt62_s1"]["strata"]["non_mathlib"]
    gpt_es = r2_stats["option1_e_scoped"]["full_v2_gpt62_e_scoped"]["strata"]["non_mathlib"]

    conds = [
        ("A_model_only", "A\nModel"),
        ("B_mathlib_search", "B\nMathlib"),
        ("C_gigalean_flat", "C\nGigaLean"),
        ("D_rlm_gigalean", "D\nRLM+GL"),
        ("E_scoped", "E\n+VBM*"),
    ]

    gpt_vals, opus_means, opus_mins, opus_maxs = [], [], [], []
    for key, _lbl in conds:
        if key == "E_scoped":
            gv = gpt_es["pass_rate"] * 100.0
            os1 = opus_es["pass_rate"] * 100.0
            os2 = opus_s2["E_rlm_gigalean_vbm"]["pass_rate"] * 100.0
        else:
            gv = gpt_s1[key]["pass_rate"] * 100.0
            os1 = opus_s1[key]["pass_rate"] * 100.0
            os2 = opus_s2[key]["pass_rate"] * 100.0
        gpt_vals.append(gv)
        opus_means.append(0.5 * (os1 + os2))
        opus_mins.append(min(os1, os2))
        opus_maxs.append(max(os1, os2))

    x = np.arange(len(conds), dtype=float)
    w = 0.36
    bars_g = ax_a.bar(
        x - w / 2.0,
        gpt_vals,
        w,
        label="GPT-6.2-Sol (S1)",
        color=PALETTE["blue"],
        edgecolor="black",
        linewidth=0.45,
        zorder=3,
    )
    bars_o = ax_a.bar(
        x + w / 2.0,
        opus_means,
        w,
        label="Claude Opus 5.5 (S1\u2013S2)",
        color=PALETTE["orange"],
        edgecolor="black",
        linewidth=0.45,
        zorder=3,
    )

    yerr_lo = [m - lo for m, lo in zip(opus_means, opus_mins)]
    yerr_hi = [hi - m for m, hi in zip(opus_means, opus_maxs)]
    ax_a.errorbar(
        x + w / 2.0,
        opus_means,
        yerr=[yerr_lo, yerr_hi],
        fmt="none",
        ecolor="black",
        elinewidth=0.9,
        capsize=2.0,
        zorder=4,
    )

    for rect, val in zip(bars_g, gpt_vals):
        ax_a.text(
            rect.get_x() + rect.get_width() / 2.0,
            val + 1.4,
            f"{val:.1f}",
            ha="center",
            va="bottom",
            fontsize=5.2,
            color="#111111",
            parse_math=False,
        )
    for rect, mean_v, hi_v in zip(bars_o, opus_means, opus_maxs):
        ax_a.text(
            rect.get_x() + rect.get_width() / 2.0,
            hi_v + 1.4,
            f"{mean_v:.1f}",
            ha="center",
            va="bottom",
            fontsize=5.2,
            color="#111111",
            parse_math=False,
        )

    ax_a.set_xticks(x, [lbl for _, lbl in conds])
    ax_a.set_ylabel("Non-Mathlib pass rate (%, n=89)")
    ax_a.set_ylim(0.0, 102.0)
    ax_a.set_yticks([0, 20, 40, 60, 80, 100])
    ax_a.tick_params(axis="x", length=0, labelsize=6.0)
    ax_a.legend(
        loc="upper left",
        frameon=True,
        framealpha=0.95,
        edgecolor="#CCCCCC",
        fontsize=5.6,
        borderpad=0.35,
        handletextpad=0.45,
    )

    # ------------------------------------------------------------------
    # Panel (b): Depth-4 deep chains pooled across 3 models (n=60/hop)
    # ------------------------------------------------------------------
    pooled_arms = deep4["pooled_3model"]["arms"]
    runs = deep4["runs"]
    model_keys = ["deep4_neon", "deep4_gpt62", "deep4_opus"]

    xs_hops = np.array([1.0, 2.0, 3.0, 4.0])
    x_chain = 5.25

    arm_specs = [
        ("E_vbm", "E: RLM + GL + VBM", PALETTE["green"], "-", "o", 1.8),
        ("C_cold", "C: GigaLean flat (cold)", BASELINE, "--", "s", 1.3),
        ("D_cold", "D: RLM + GL (cold)", PALETTE["red"], ":", "D", 1.3),
    ]

    # Subtle 3-model min-max envelope for E_vbm across hops 1..4
    e_lo, e_hi = [], []
    for h in range(1, 5):
        vals_h = [runs[m]["arms"]["E_vbm"]["overall"]["by_hop"][f"hop_{h}"]["pass_rate"] * 100.0 for m in model_keys]
        e_lo.append(min(vals_h))
        e_hi.append(max(vals_h))
    ax_b.fill_between(xs_hops, e_lo, e_hi, color=PALETTE["green"], alpha=0.14, linewidth=0, zorder=1)

    for arm_key, label, col, ls, marker, lw in arm_specs:
        ov = pooled_arms[arm_key]["overall"]
        hop_vals = [ov["by_hop"][f"hop_{h}"]["pass_rate"] * 100.0 for h in range(1, 5)]
        chain_val = ov["overall"]["full_chain_pass_rate"] * 100.0

        ax_b.plot(
            xs_hops,
            hop_vals,
            linestyle=ls,
            color=col,
            linewidth=lw,
            marker=marker,
            markersize=4.5,
            markeredgecolor="black",
            markeredgewidth=0.45,
            label=label,
            zorder=4 if arm_key == "E_vbm" else 3,
        )
        ax_b.plot(
            [x_chain],
            [chain_val],
            linestyle="none",
            color=col,
            marker=marker,
            markersize=4.9,
            markeredgecolor="black",
            markeredgewidth=0.45,
            zorder=4 if arm_key == "E_vbm" else 3,
        )

    ax_b.axvline(4.62, color="#B0B0B0", linestyle="--", linewidth=0.75, zorder=2)

    # Carefully separated end annotations (Hop 4 and Full 4-hop)
    h4_c = pooled_arms["C_cold"]["overall"]["by_hop"]["hop_4"]["pass_rate"] * 100.0
    h4_d = pooled_arms["D_cold"]["overall"]["by_hop"]["hop_4"]["pass_rate"] * 100.0
    h4_e = pooled_arms["E_vbm"]["overall"]["by_hop"]["hop_4"]["pass_rate"] * 100.0
    ch_c = pooled_arms["C_cold"]["overall"]["overall"]["full_chain_pass_rate"] * 100.0
    ch_d = pooled_arms["D_cold"]["overall"]["overall"]["full_chain_pass_rate"] * 100.0
    ch_e = pooled_arms["E_vbm"]["overall"]["overall"]["full_chain_pass_rate"] * 100.0

    ax_b.annotate(f"{h4_e:.1f}%", xy=(4.0, h4_e), xytext=(0, 6), textcoords="offset points", ha="center", va="bottom", fontsize=5.4, fontweight="bold", color=PALETTE["green"], parse_math=False)
    ax_b.annotate(f"{h4_c:.1f}%", xy=(4.0, h4_c), xytext=(4, 4), textcoords="offset points", ha="left", va="bottom", fontsize=5.2, color="#4D4D4D", parse_math=False)
    ax_b.annotate(f"{h4_d:.1f}%", xy=(4.0, h4_d), xytext=(0, -7), textcoords="offset points", ha="center", va="top", fontsize=5.2, color=PALETTE["red"], parse_math=False)

    ax_b.annotate(f"{ch_e:.1f}%", xy=(x_chain, ch_e), xytext=(0, 6), textcoords="offset points", ha="center", va="bottom", fontsize=5.4, fontweight="bold", color=PALETTE["green"], parse_math=False)
    ax_b.annotate(f"{ch_d:.1f}%", xy=(x_chain, ch_d), xytext=(4, 4), textcoords="offset points", ha="left", va="bottom", fontsize=5.2, color=PALETTE["red"], parse_math=False)
    ax_b.annotate(f"{ch_c:.1f}%", xy=(x_chain, ch_c), xytext=(0, -7), textcoords="offset points", ha="center", va="top", fontsize=5.2, color="#4D4D4D", parse_math=False)

    ax_b.text(
        0.04,
        0.05,
        "Full 4-hop: E vs C/D\np=0.0054 / 0.0078 (cl.)",
        transform=ax_b.transAxes,
        ha="left",
        va="bottom",
        fontsize=5.2,
        color="#222222",
        bbox={"boxstyle": "round,pad=0.22", "facecolor": "white", "edgecolor": "#CCCCCC", "alpha": 0.92},
        parse_math=False,
    )

    ax_b.set_xticks([1.0, 2.0, 3.0, 4.0, x_chain], ["Hop 1\n(cold)", "Hop 2", "Hop 3", "Hop 4", "Full\n4-hop"])
    ax_b.set_xlim(0.65, 5.85)
    ax_b.set_ylim(20.0, 102.0)
    ax_b.set_yticks([20, 40, 60, 80, 100])
    ax_b.set_ylabel("Pooled pass rate (%, n=60/hop)")
    ax_b.tick_params(axis="x", length=0, labelsize=5.8)
    ax_b.legend(
        loc="upper right",
        frameon=True,
        framealpha=0.95,
        edgecolor="#CCCCCC",
        fontsize=5.4,
        borderpad=0.35,
        handletextpad=0.45,
    )

    save(fig, str(FIGS_DIR / "fig6_five_condition_eval"))


if __name__ == "__main__":
    main()
