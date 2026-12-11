"""Extended Data Fig. 3: Dual-model Round 2 + Option 1 scoped VBM and Option 2 cumulative VBM.

Regenerate: python3 paper/figs/edfig3_round2_multimodel.py
"""

import json
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import numpy as np


def _fmt1(val: float) -> str:
    return str(Decimal(f"{val:.4f}").quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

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
    snap_dir = ROOT_DIR / "paper" / "snapshot_20261208"
    r2_stats = json.loads((snap_dir / "five_condition_v2_strata_stats.json").read_text(encoding="utf-8"))
    cumul = json.loads((snap_dir / "cumulative_vbm_40_summary.json").read_text(encoding="utf-8"))

    fig, axes = figure_grid(2, 2, width=TEXT, ratio=0.78)
    ax_a, ax_b, ax_c, ax_d = axes.ravel()
    panel_labels([ax_a, ax_b, ax_c, ax_d])

    # ------------------------------------------------------------------
    # Panel (a): Round 2 All-task (n=149) pass rate + Option 1 scoped E
    # ------------------------------------------------------------------
    opus_s1 = r2_stats["sweeps"]["full_v2_opus_s1"]["strata"]["all"]
    opus_s2 = r2_stats["sweeps"]["full_v2_opus_s2"]["strata"]["all"]
    opus_es = r2_stats["option1_e_scoped"]["full_v2_opus_e_scoped"]["strata"]["all"]
    gpt_s1 = r2_stats["sweeps"]["full_v2_gpt62_s1"]["strata"]["all"]
    gpt_es = r2_stats["option1_e_scoped"]["full_v2_gpt62_e_scoped"]["strata"]["all"]

    arm_keys = [
        ("A_model_only", "A"),
        ("B_mathlib_search", "B"),
        ("C_gigalean_flat", "C"),
        ("D_rlm_gigalean", "D"),
        ("E_legacy", "E_leg"),
        ("E_scoped", "E_scp"),
    ]

    vals_opus_s1, vals_opus_s2, vals_gpt = [], [], []
    for k, _ in arm_keys:
        if k == "E_legacy":
            vals_opus_s1.append(opus_s1["E_rlm_gigalean_vbm"]["pass_rate"] * 100.0)
            vals_opus_s2.append(np.nan)  # S2 used scoped E natively
            vals_gpt.append(gpt_s1["E_rlm_gigalean_vbm"]["pass_rate"] * 100.0)
        elif k == "E_scoped":
            vals_opus_s1.append(opus_es["pass_rate"] * 100.0)
            vals_opus_s2.append(opus_s2["E_rlm_gigalean_vbm"]["pass_rate"] * 100.0)
            vals_gpt.append(gpt_es["pass_rate"] * 100.0)
        else:
            vals_opus_s1.append(opus_s1[k]["pass_rate"] * 100.0)
            vals_opus_s2.append(opus_s2[k]["pass_rate"] * 100.0)
            vals_gpt.append(gpt_s1[k]["pass_rate"] * 100.0)

    x = np.arange(len(arm_keys), dtype=float)
    w = 0.25
    ax_a.bar(x - w, vals_opus_s1, w, label="Opus 5.5 S1", color=PALETTE["orange"], edgecolor="black", linewidth=0.4, zorder=3)
    # Plot Opus S2 bars only where defined
    s2_mask = [i for i, v in enumerate(vals_opus_s2) if np.isfinite(v)]
    ax_a.bar(
        x[s2_mask],
        [vals_opus_s2[i] for i in s2_mask],
        w,
        label="Opus 5.5 S2",
        color=family("orange", 2, lightest=0.45)[0],
        edgecolor="black",
        linewidth=0.4,
        zorder=3,
    )
    ax_a.bar(x + w, vals_gpt, w, label="GPT-6.2-Sol S1", color=PALETTE["blue"], edgecolor="black", linewidth=0.4, zorder=3)

    ax_a.set_xticks(x, [lbl for _, lbl in arm_keys])
    ax_a.set_ylabel("All-task pass rate (%, n=149)")
    ax_a.set_ylim(0.0, 95.0)
    ax_a.set_yticks([0, 20, 40, 60, 80])
    ax_a.tick_params(axis="x", length=0, labelsize=5.8)
    ax_a.legend(loc="upper left", ncol=3, fontsize=5.0, frameon=True, framealpha=0.95, edgecolor="#CCCCCC", columnspacing=0.6, handletextpad=0.35, borderpad=0.3)

    # ------------------------------------------------------------------
    # Panel (b): Round 2 All-task API-equivalent USD/solve Pareto
    # ------------------------------------------------------------------
    blues = family("blue", 4, lightest=0.55)
    cond_styles = {
        "A": ("A", MUTED),
        "B": ("B", PALETTE["orange"]),
        "C": ("C", blues[0]),
        "D": ("D", blues[1]),
        "El": ("E_leg", blues[2]),
        "Es": ("E_scp", PALETTE["green"]),
    }

    series = [
        ("GPT-6.2 S1", "s", [
            ("A", gpt_s1["A_model_only"], (5, 2)),
            ("B", gpt_s1["B_mathlib_search"], (5, 0)),
            ("C", gpt_s1["C_gigalean_flat"], (-5, 5)),
            ("D", gpt_s1["D_rlm_gigalean"], (5, 2)),
            ("El", gpt_s1["E_rlm_gigalean_vbm"], (5, 0)),
            ("Es", gpt_es, (5, -5)),
        ]),
        ("Opus S1", "o", [
            ("A", opus_s1["A_model_only"], (-6, 0)),
            ("B", opus_s1["B_mathlib_search"], (-6, -2)),
            ("C", opus_s1["C_gigalean_flat"], (-6, 4)),
            ("D", opus_s1["D_rlm_gigalean"], (-3, -7)),
            ("El", opus_s1["E_rlm_gigalean_vbm"], (5, -4)),
            ("Es", opus_es, (-5, 5)),
        ]),
        ("Opus S2", "^", [
            ("A", opus_s2["A_model_only"], (5, 2)),
            ("B", opus_s2["B_mathlib_search"], (5, -2)),
            ("C", opus_s2["C_gigalean_flat"], (5, 3)),
            ("D", opus_s2["D_rlm_gigalean"], (-4, 5)),
            ("Es", opus_s2["E_rlm_gigalean_vbm"], (5, 4)),
        ]),
    ]

    # Plot empty marker proxies for series shapes in legend
    for s_name, s_marker, pts in series:
        xs_s = [float(st["cost_per_solve_usd"]) for _, st, _ in pts]
        ys_s = [float(st["pass_rate"]) * 100.0 for _, st, _ in pts]
        front = pareto_front(xs_s, ys_s, minimize_x=True, maximize_y=True)
        if len(front) > 1:
            ax_b.plot([xs_s[i] for i in front], [ys_s[i] for i in front], "--", color=BASELINE, linewidth=0.8, zorder=2)
        ax_b.plot([], [], marker=s_marker, markersize=4.5, linestyle="none", color="#333333", label=s_name)
        for tag, st, (dx, dy) in pts:
            xv, yv = float(st["cost_per_solve_usd"]), float(st["pass_rate"]) * 100.0
            col = cond_styles[tag][1]
            ax_b.plot(
                [xv],
                [yv],
                marker=s_marker,
                markersize=4.8,
                color=col,
                markeredgecolor="black",
                markeredgewidth=0.45,
                zorder=4,
            )
            ha = "left" if dx >= 0 else "right"
            va = "bottom" if dy > 0 else ("top" if dy < 0 else "center")
            ax_b.annotate(
                tag,
                xy=(xv, yv),
                xytext=(dx, dy),
                textcoords="offset points",
                ha=ha,
                va=va,
                fontsize=5.0,
                color="#222222",
                parse_math=False,
            )

    ax_b.set_xlim(0.10, 0.77)
    ax_b.set_ylim(43.0, 79.0)
    ax_b.set_xlabel("API-equiv. USD / solve (all attempts, n=149)")
    ax_b.set_ylabel("All-task pass rate (%)")
    ax_b.legend(loc="upper right", fontsize=5.2, frameon=True, framealpha=0.95, edgecolor="#CCCCCC", handletextpad=0.35, borderpad=0.3)

    # ------------------------------------------------------------------
    # Panel (c): Option 2 (80 model-chains) D_cold vs E_vbm pass rates
    # ------------------------------------------------------------------
    p2 = cumul["pooled_2model"]
    d_ov = p2["arms"]["D_cold"]["overall"]
    e_ov = p2["arms"]["E_vbm"]["overall"]
    w_common = p2["wilcoxon_efficiency"]["matched_s1_passed"]

    metrics = [
        ("Uncond.\nS1", d_ov["stage1_pass_rate"] * 100.0, e_ov["stage1_pass_rate"] * 100.0),
        ("Uncond.\nS2", d_ov["stage2_pass_rate"] * 100.0, e_ov["stage2_pass_rate"] * 100.0),
        ("Full\nchain", d_ov["chain_pass_rate"] * 100.0, e_ov["chain_pass_rate"] * 100.0),
        ("Arm\nT|S1", d_ov["stage2_conditional_pass_rate"] * 100.0, e_ov["stage2_conditional_pass_rate"] * 100.0),
        ("Common\nS1 (n=48)", w_common["other_passes"] / w_common["n"] * 100.0, w_common["e_passes"] / w_common["n"] * 100.0),
    ]
    xc = np.arange(len(metrics), dtype=float)
    wc = 0.36
    bd = ax_c.bar(xc - wc / 2.0, [m[1] for m in metrics], wc, label="D_cold", color=PALETTE["red"], edgecolor="black", linewidth=0.4, zorder=3)
    be = ax_c.bar(xc + wc / 2.0, [m[2] for m in metrics], wc, label="E_vbm", color=PALETTE["green"], edgecolor="black", linewidth=0.4, zorder=3)
    for rect in list(bd) + list(be):
        h = rect.get_height()
        ax_c.text(rect.get_x() + rect.get_width() / 2.0, h + 1.5, _fmt1(h), ha="center", va="bottom", fontsize=5.0, color="#222222", parse_math=False)

    ax_c.set_xticks(xc, [m[0] for m in metrics])
    ax_c.set_ylabel("Pooled pass rate (%, n=80 chains)")
    ax_c.set_ylim(0.0, 114.0)
    ax_c.set_yticks([0, 20, 40, 60, 80, 100])
    ax_c.tick_params(axis="x", length=0, labelsize=5.3)
    ax_c.legend(loc="upper left", ncol=2, fontsize=5.2, frameon=True, framealpha=0.95, edgecolor="#CCCCCC", borderpad=0.3)

    # ------------------------------------------------------------------
    # Panel (d): Option 2 common-S1 matched Stage-2 efficiency (% delta E vs D)
    # ------------------------------------------------------------------
    sub_runs = [
        ("Opus 5.5\n(n=23)", cumul["runs"]["cumul_vbm_opus_40"]["wilcoxon_efficiency"]["matched_s1_passed"]),
        ("GPT-6.2-Sol\n(n=25)", cumul["runs"]["cumul_vbm_gpt62_40"]["wilcoxon_efficiency"]["matched_s1_passed"]),
        ("Pooled\n(n=48)", cumul["pooled_2model"]["wilcoxon_efficiency"]["matched_s1_passed"]),
    ]
    xd = np.arange(len(sub_runs), dtype=float)
    wd = 0.25
    cost_deltas = [r[1]["cost_usd"]["pct_delta"] for r in sub_runs]
    tok_deltas = [r[1]["output_tokens"]["pct_delta"] for r in sub_runs]
    wall_deltas = [r[1]["wall_s"]["pct_delta"] for r in sub_runs]

    b1 = ax_d.bar(xd - wd, cost_deltas, wd, label="API USD", color=PALETTE["blue"], edgecolor="black", linewidth=0.4, zorder=3)
    b2 = ax_d.bar(xd, tok_deltas, wd, label="Output tok", color=PALETTE["orange"], edgecolor="black", linewidth=0.4, zorder=3)
    b3 = ax_d.bar(xd + wd, wall_deltas, wd, label="Wall time", color=PALETTE["purple"], edgecolor="black", linewidth=0.4, zorder=3)
    ax_d.axhline(0.0, color="black", linewidth=0.6)
    for rect in list(b1) + list(b2) + list(b3):
        h = rect.get_height()
        ax_d.text(rect.get_x() + rect.get_width() / 2.0, h - 1.5, f"{_fmt1(h)}%", ha="center", va="top", fontsize=5.0, color="#111111", parse_math=False)

    ax_d.text(
        0.96,
        0.04,
        "F_without_H dep.: 45/47 (95.7%) elig.\n(all pooled Wilcoxon p <= 9.0e-5)",
        transform=ax_d.transAxes,
        ha="right",
        va="bottom",
        fontsize=5.0,
        color="#222222",
        bbox={"boxstyle": "round,pad=0.22", "facecolor": "white", "edgecolor": "#CCCCCC", "alpha": 0.94},
        parse_math=False,
    )
    ax_d.set_xticks(xd, [r[0] for r in sub_runs])
    ax_d.set_ylabel("Matched Stage-2 delta, E vs D (%)")
    ax_d.set_ylim(-70.0, 15.0)
    ax_d.set_yticks([-60, -50, -40, -30, -20, -10, 0])
    ax_d.tick_params(axis="x", length=0, labelsize=5.6)
    ax_d.legend(loc="upper center", ncol=3, fontsize=5.0, frameon=True, framealpha=0.95, edgecolor="#CCCCCC", columnspacing=0.6, handletextpad=0.35, borderpad=0.28)

    save(fig, str(FIGS_DIR / "edfig3_round2_multimodel"))


if __name__ == "__main__":
    main()
