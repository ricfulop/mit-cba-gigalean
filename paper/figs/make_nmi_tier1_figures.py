#!/usr/bin/env python3
"""Generate NMI Tier 1 publication vector figures (Option B centerpiece + Option A compact).

Usage:
    python3 paper/figs/make_nmi_tier1_figures.py
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys
from typing import Any

import matplotlib.patches as patches
import matplotlib.pyplot as plt
import numpy as np

FIGS_DIR = pathlib.Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
SNAP08 = ROOT_DIR / "paper" / "snapshot_20261208"
SNAP11 = ROOT_DIR / "paper" / "snapshot_20261211"
OPTA_DIR = pathlib.Path(
    "/Users/ricfulop/.gemini/antigravity-cli/brain/ace019cc-4aaf-45a7-ad24-4749b32309dc/scratch/verify_nmi_tier1/optionA"
)
RENDER_DIR = pathlib.Path(
    "/Users/ricfulop/.gemini/antigravity-cli/brain/ace019cc-4aaf-45a7-ad24-4749b32309dc/scratch/verify_nmi_tier1"
)

sys.path.insert(0, str(FIGS_DIR))
from orx_figstyle import BASELINE, MUTED, PALETTE, WIDE, _audit, save, use_style  # noqa: E402

MODELS: tuple[str, ...] = ("opus", "gpt62", "neon")
MODEL_LABELS = {"opus": "Opus 5.5", "gpt62": "GPT-6.2-Sol", "neon": "Gemini 4 Neon"}
MODEL_SHORT = {"opus": "Opus", "gpt62": "Sol", "neon": "Neon"}
MODEL_COLORS = {"opus": PALETTE["blue"], "gpt62": PALETTE["orange"], "neon": PALETTE["green"]}

ROUND2_CONDS = (
    "A_model_only",
    "B_mathlib_search",
    "C_gigalean_flat",
    "D_rlm_gigalean",
    "E_rlm_gigalean_vbm",
)
ROUND2_TICKS = ("A", "B", "C", "D", "E")
HIST_SLICES = (
    ("T0_2024_01_01", "T0\n24-01"),
    ("T1_2026_09_01", "T1\n26-09"),
    ("T2_2026_11_01", "T2\n26-11"),
    ("T3_2026_12_08", "T3\n26-12"),
)


def _save_checked(fig: plt.Figure, stem: pathlib.Path, *, formats: tuple[str, ...] = ("pdf", "svg")) -> None:
    stem.parent.mkdir(parents=True, exist_ok=True)
    save(fig, str(stem), formats=formats, close=False)
    problems = _audit(fig)
    plt.close(fig)
    if problems:
        raise RuntimeError(f"Figure audit failed for {stem.name}: {problems}")
    print(f"OK figure: {stem} (audit clean)")


def _rate_ci(stat: dict[str, Any]) -> tuple[float, float, float, float, float]:
    pct = float(stat["pass_rate"]) * 100.0
    ci = stat.get("pass_ci95") or [stat["pass_rate"], stat["pass_rate"]]
    lo, hi = float(ci[0]) * 100.0, float(ci[1]) * 100.0
    return pct, lo, hi, max(0.0, pct - lo), max(0.0, hi - pct)


# ---------------------------------------------------------------------------
# 1. Extended Data Fig. 5: Discovery (Repository-cohort expansion)
# ---------------------------------------------------------------------------
def build_fig_discovery(summary: dict[str, Any]) -> None:
    use_style()
    per_model = summary["discovery"]["historical_timeslice"]["per_model"]
    fig, axes = plt.subplots(
        1, 3, figsize=(WIDE, 2.35), sharey=True, constrained_layout=True
    )
    xs = np.arange(len(HIST_SLICES), dtype=float)
    xlabels = [lbl for _, lbl in HIST_SLICES]

    for idx, m in enumerate(MODELS):
        ax = axes[idx]
        slices = per_model[m]["slices"]
        a_pct, a_lo, a_hi, _, _ = _rate_ci(slices["A_model_only"])
        ax.axhspan(a_lo, a_hi, color=MUTED, alpha=0.45, zorder=1)
        ax.axhline(
            a_pct, color=BASELINE, linestyle="--", linewidth=1.1,
            label="A (Model only, 95% CI)" if idx == 0 else None, zorder=2,
        )
        ys, elo, ehi = [], [], []
        for sid, _ in HIST_SLICES:
            p, _, _, dl, dh = _rate_ci(slices[sid])
            ys.append(p); elo.append(dl); ehi.append(dh)
        ax.errorbar(
            xs, ys, yerr=[elo, ehi],
            color=PALETTE["blue"], marker="o", markersize=4.2, linewidth=1.5,
            capsize=2.6, elinewidth=0.9,
            label="D (RLM + GigaLean cohort)" if idx == 0 else None, zorder=4,
        )
        # Clean end-point & baseline labels
        ax.text(xs[-1] + 0.12, ys[-1], f"{ys[-1]:.0f}%", fontsize=6.5, fontweight="bold",
                color=PALETTE["blue"], va="center", ha="left")
        ax.text(xs[0] - 0.12, a_pct - 6.0, f"A: {a_pct:.0f}%", fontsize=5.8,
                color="#4A4A4A", va="top", ha="left")
        ax.set_xticks(xs)
        ax.set_xticklabels(xlabels, fontsize=6.5)
        ax.set_xlim(-0.45, len(HIST_SLICES) - 0.30)
        ax.set_ylim(0, 108)
        ax.set_yticks([0, 20, 40, 60, 80, 100])
        ax.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.set_title(f"({chr(97 + idx)}) {MODEL_LABELS[m]}", loc="left", fontsize=7.8, fontweight="bold", pad=5)
        ax.set_xlabel("Repository inception cutoff", fontsize=7.2)
        if idx == 0:
            ax.set_ylabel("Kernel pass rate (%)", fontsize=7.5)

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside lower center", ncol=2, frameon=False, fontsize=7.0)
    _save_checked(fig, FIGS_DIR / "fig_pillar1_discovery")


# ---------------------------------------------------------------------------
# 2. Main Fig. 3 (Option B): Composition (5-condition Round 2 + stratum split)
# ---------------------------------------------------------------------------
def build_fig_composition(summary: dict[str, Any], tier1: dict[str, Any]) -> None:
    use_style()
    r2 = summary["composition"]["round2"]
    per_model = r2["per_model"]
    pooled_strata = r2["pooled"]["strata"]
    fig, (ax_a, ax_b) = plt.subplots(
        1, 2, figsize=(WIDE, 2.75), sharey=True, constrained_layout=True
    )
    x = np.arange(len(ROUND2_CONDS), dtype=float)

    bw = 0.25
    for mi, m in enumerate(MODELS):
        st = per_model[m]["strata"]["all"]
        offs = x + (mi - 1.0) * bw
        vals, elo, ehi = [], [], []
        for c in ROUND2_CONDS:
            pct, _, _, dl, dh = _rate_ci(st[c])
            vals.append(pct); elo.append(dl); ehi.append(dh)
        ax_a.bar(
            offs, vals, width=bw, color=MODEL_COLORS[m], label=MODEL_LABELS[m],
            edgecolor="black", linewidth=0.35,
            yerr=[elo, ehi], capsize=1.8, error_kw={"elinewidth": 0.7, "ecolor": "#333333"}, zorder=3,
        )
    ax_a.set_xticks(x)
    ax_a.set_xticklabels(ROUND2_TICKS, fontsize=7.2)
    ax_a.set_xlabel("Condition (All 149 tasks per model)", fontsize=7.4)
    ax_a.set_ylabel("Kernel pass rate (%)", fontsize=7.5)
    ax_a.set_ylim(0, 118)
    ax_a.set_yticks([0, 20, 40, 60, 80, 100])
    ax_a.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_a.spines["top"].set_visible(False)
    ax_a.spines["right"].set_visible(False)
    ax_a.set_title("(a) Overall by model", loc="left", fontsize=7.8, fontweight="bold", pad=5)
    ax_a.legend(loc="upper left", ncol=3, frameon=False, fontsize=6.2, handlelength=1.0, columnspacing=0.7)

    # Panel (b): Pooled by stratum with crisp direct labels + bracket
    bw2 = 0.35
    strata_specs = (
        ("non_mathlib", "Non-Mathlib (n=267)", PALETTE["blue"]),
        ("mathlib", "Hard Mathlib (n=180)", PALETTE["purple"]),
    )
    nm_top_y = []
    for si, (sk, slabel, scol) in enumerate(strata_specs):
        st_map = pooled_strata[sk]
        offs = x + (si - 0.5) * bw2
        vals, elo, ehi = [], [], []
        for c in ROUND2_CONDS:
            pct, _, _, dl, dh = _rate_ci(st_map[c])
            vals.append(pct); elo.append(dl); ehi.append(dh)
        ax_b.bar(
            offs, vals, width=bw2, color=scol, label=slabel,
            edgecolor="black", linewidth=0.35,
            yerr=[elo, ehi], capsize=2.0, error_kw={"elinewidth": 0.7, "ecolor": "#333333"}, zorder=3,
        )
        if sk == "non_mathlib":
            for xi_b, val, dh in zip(offs, vals, ehi):
                ax_b.text(
                    xi_b, val + dh + 1.8, f"{val:.1f}%",
                    ha="center", va="bottom", fontsize=5.6,
                    fontweight="bold" if xi_b > 3.0 else "normal",
                    color=PALETTE["blue"] if xi_b > 3.0 else "#333333",
                )
                nm_top_y.append(val + dh)

    # Clean bracket comparing A vs E non-Mathlib
    x0 = x[0] - 0.5 * bw2
    x4 = x[4] - 0.5 * bw2
    yb = max(nm_top_y) + 9.0
    ax_b.plot([x0, x0, x4, x4], [yb - 2.2, yb, yb, yb - 2.2], color="#222222", linewidth=0.8, zorder=4)
    st_ea = tier1["primary_contrasts_holm"]["r2_non_mathlib_e_vs_a"]
    ax_b.text(
        (x0 + x4) / 2.0, yb + 1.5,
        f"+{st_ea['diff_pp']:.1f} pp (Holm p = {st_ea['holm_cluster_p']:.3f})",
        ha="center", va="bottom", fontsize=6.0, fontweight="bold", color="#111111",
    )

    ax_b.set_xticks(x)
    ax_b.set_xticklabels(ROUND2_TICKS, fontsize=7.2)
    ax_b.set_xlabel("Condition (3-model pooled)", fontsize=7.4)
    ax_b.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_b.spines["top"].set_visible(False)
    ax_b.spines["right"].set_visible(False)
    ax_b.set_title("(b) Pooled by benchmark stratum", loc="left", fontsize=7.8, fontweight="bold", pad=5)
    ax_b.legend(loc="upper left", ncol=2, frameon=False, fontsize=6.2, handlelength=1.0, columnspacing=0.7)

    _save_checked(fig, FIGS_DIR / "fig_pillar2_composition")


# ---------------------------------------------------------------------------
# 3. Main Fig. 4 (Option B Centerpiece): Asymmetric 2-Row Accumulation Figure
#    Top: Full-width Pooled Curve with paper-clustered 95% CIs
#    Bottom: 3 Individual Model Curves
# ---------------------------------------------------------------------------
def _plot_single_model_scaling(ax: plt.Axes, curves: dict[str, Any], m_key: str, idx: int, *, show_ylabel: bool = False) -> None:
    ks = [0, 2, 4, 6, 8]
    a_stat = next(iter((curves["A_fixed"] or {}).values()))["overall"]
    a_pct, a_lo, a_hi, _, _ = _rate_ci(a_stat)
    ax.axhspan(a_lo, a_hi, color=MUTED, alpha=0.45, zorder=1)
    ax.axhline(a_pct, color=BASELINE, linestyle="--", linewidth=1.0, zorder=2)

    for arm_name, col, ls, mk in (
        ("D_index_accum", PALETTE["orange"], "--", "s"),
        ("E_vbm_accum", PALETTE["blue"], "-", "o"),
    ):
        px, py, plo, phi = [], [], [], []
        for k in ks:
            st = (curves[arm_name].get(f"k_{k}") or {}).get("overall")
            if st and st.get("n"):
                p, lo, hi, _, _ = _rate_ci(st)
                px.append(k); py.append(p); plo.append(lo); phi.append(hi)
        ax.fill_between(px, plo, phi, color=col, alpha=0.14, linewidth=0, zorder=2)
        ax.plot(px, py, color=col, linestyle=ls, marker=mk, markersize=3.4, linewidth=1.35, zorder=4)
        dy = 3.2 if arm_name == "E_vbm_accum" else -5.5
        ax.text(
            px[-1], py[-1] + dy, f"{py[-1]:.0f}%",
            ha="center", va="bottom" if dy > 0 else "top",
            fontsize=6.2, fontweight="bold" if arm_name == "E_vbm_accum" else "normal",
            color=col,
        )

    ax.set_xticks(ks)
    ax.set_xlim(-0.7, 8.8)
    ax.set_ylim(0, 102)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title(f"({chr(98 + idx)}) {MODEL_LABELS[m_key]}", loc="left", fontsize=7.6, fontweight="bold", pad=4)
    ax.set_xlabel("Upstream waves (K)", fontsize=7.0)
    if show_ylabel:
        ax.set_ylabel("Pass rate (%)", fontsize=7.2)


def build_fig_accumulation_optionB(summary: dict[str, Any], tier1: dict[str, Any]) -> None:
    use_style()
    per_model = summary["accumulation"]["scaling_curve"]["per_model"]
    sc_ci = tier1["scaling_pooled_curve_cl_ci"]
    ks = [0, 2, 4, 6, 8]

    fig = plt.figure(figsize=(WIDE, 4.35), constrained_layout=True)
    gs = fig.add_gridspec(2, 3, height_ratios=[1.42, 1.0], hspace=0.18, wspace=0.08)

    # Top: Pooled centerpiece across all 3 columns
    ax_top = fig.add_subplot(gs[0, :])
    a0 = sc_ci["A_fixed"]["k_0"]
    ax_top.axhspan(a0["cl_ci95"][0], a0["cl_ci95"][1], color=MUTED, alpha=0.42, zorder=1)
    ax_top.axhline(
        a0["pct"], color=BASELINE, linestyle="--", linewidth=1.3,
        label="A: Unaided fixed model (paper-clustered 95% CI)", zorder=2,
    )

    for arm_name, lbl, col, ls, mk in (
        ("D_index_accum", "D: Searchable prior proofs (raw text)", PALETTE["orange"], "--", "s"),
        ("E_vbm_accum", "E: Persistent verified proofs (VBM)", PALETTE["blue"], "-", "o"),
    ):
        ys = [sc_ci[arm_name][f"k_{k}"]["pct"] for k in ks]
        lo = [sc_ci[arm_name][f"k_{k}"]["cl_ci95"][0] for k in ks]
        hi = [sc_ci[arm_name][f"k_{k}"]["cl_ci95"][1] for k in ks]
        ax_top.fill_between(ks, lo, hi, color=col, alpha=0.16, linewidth=0, zorder=2)
        ax_top.plot(ks, ys, color=col, linestyle=ls, marker=mk, markersize=4.6, linewidth=2.0, label=lbl, zorder=4)
        for xi, yi in zip(ks, ys):
            off = 4.2 if arm_name == "E_vbm_accum" and xi >= 2 else (-5.2 if arm_name == "D_index_accum" and xi >= 2 else (4.2 if arm_name == "E_vbm_accum" else 0.0))
            if xi == 0 and arm_name == "D_index_accum":
                continue  # Both D and E start at 16.0% at K=0
            txt = f"{yi:.1f}%"
            if xi == 8 and arm_name == "E_vbm_accum":
                ax_top.text(xi + 0.18, yi + 0.6, f"{yi:.1f}%  (+45.3 pp vs. A, p = 0.0029)", fontsize=6.6, fontweight="bold", color=col, va="center", ha="left")
            elif xi == 8 and arm_name == "D_index_accum":
                ax_top.text(xi + 0.18, yi - 0.6, f"{yi:.1f}%  (VBM +13.3 pp vs. D, p = 0.039)", fontsize=6.4, fontweight="bold", color=col, va="center", ha="left")
            else:
                va_mode = "bottom" if off > 0 else "top"
                y_pos = yi + off
                if arm_name == "D_index_accum" and xi == 2:
                    y_pos = yi - 3.6
                    ax_top.text(
                        xi, y_pos, txt, fontsize=5.8, color="#B36B00", ha="center", va="top",
                        bbox={"boxstyle": "round,pad=0.12", "facecolor": "white", "alpha": 0.82, "edgecolor": "none"},
                        zorder=5,
                    )
                else:
                    ax_top.text(xi, y_pos, txt, fontsize=6.0, color=col if arm_name == "E_vbm_accum" else "#B36B00", ha="center", va=va_mode, fontweight="bold" if arm_name == "E_vbm_accum" else "normal", zorder=5)

    ax_top.text(8.18, a0["pct"] - 2.5, f"{a0['pct']:.1f}%  (Unaided fixed baseline)", fontsize=6.2, color="#444444", va="top", ha="left", zorder=5)
    ax_top.set_xticks(ks)
    ax_top.set_xlim(-0.4, 11.4)
    ax_top.set_ylim(0, 92)
    ax_top.set_yticks([0, 20, 40, 60, 80])
    ax_top.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_top.spines["top"].set_visible(False)
    ax_top.spines["right"].set_visible(False)
    ax_top.set_ylabel("Capstone pass rate (%)", fontsize=7.6)
    ax_top.set_xlabel("Autonomous prerequisite proving waves (K)", fontsize=7.4)
    ax_top.set_title("(a) Pooled across 3 frontier models (n = 75 capstones/wave, 15 papers; shaded 95% clustered CIs)", loc="left", fontsize=7.8, fontweight="bold", pad=5)
    ax_top.legend(loc="upper left", frameon=True, framealpha=0.95, edgecolor="#DDDDDD", fontsize=6.5)

    # Bottom row: 3 individual models
    ax_b0 = None
    for idx, m in enumerate(MODELS):
        ax = fig.add_subplot(gs[1, idx], sharey=ax_b0)
        if idx == 0:
            ax_b0 = ax
        else:
            plt.setp(ax.get_yticklabels(), visible=False)
        _plot_single_model_scaling(ax, per_model[m]["curves"], m, idx, show_ylabel=(idx == 0))

    _save_checked(fig, FIGS_DIR / "fig_nmi_accumulation_centerpiece")


# ---------------------------------------------------------------------------
# 4. Option A Compact Accumulation Figure (1x4 single row)
# ---------------------------------------------------------------------------
def build_fig_accumulation_optionA(summary: dict[str, Any], tier1: dict[str, Any]) -> None:
    use_style()
    per_model = summary["accumulation"]["scaling_curve"]["per_model"]
    sc_ci = tier1["scaling_pooled_curve_cl_ci"]
    ks = [0, 2, 4, 6, 8]

    fig, axes = plt.subplots(1, 4, figsize=(WIDE, 2.30), sharey=True, constrained_layout=True)
    # Panel (a): Pooled
    ax0 = axes[0]
    a0 = sc_ci["A_fixed"]["k_0"]
    ax0.axhspan(a0["cl_ci95"][0], a0["cl_ci95"][1], color=MUTED, alpha=0.45, zorder=1)
    ax0.axhline(a0["pct"], color=BASELINE, linestyle="--", linewidth=1.0, label="A (Unaided)", zorder=2)
    for arm_name, lbl, col, ls, mk in (
        ("D_index_accum", "D (Raw text)", PALETTE["orange"], "--", "s"),
        ("E_vbm_accum", "E (Persistent VBM)", PALETTE["blue"], "-", "o"),
    ):
        ys = [sc_ci[arm_name][f"k_{k}"]["pct"] for k in ks]
        lo = [sc_ci[arm_name][f"k_{k}"]["cl_ci95"][0] for k in ks]
        hi = [sc_ci[arm_name][f"k_{k}"]["cl_ci95"][1] for k in ks]
        ax0.fill_between(ks, lo, hi, color=col, alpha=0.16, linewidth=0, zorder=2)
        ax0.plot(ks, ys, color=col, linestyle=ls, marker=mk, markersize=3.5, linewidth=1.6, label=lbl, zorder=4)
        dy = 3.5 if arm_name == "E_vbm_accum" else -6.0
        ax0.text(8, ys[-1] + dy, f"{ys[-1]:.0f}%", fontsize=6.4, fontweight="bold", color=col, ha="center", va="bottom" if dy > 0 else "top")
    ax0.set_xticks(ks)
    ax0.set_xlim(-0.7, 8.8)
    ax0.set_ylim(0, 102)
    ax0.set_yticks([0, 25, 50, 75, 100])
    ax0.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax0.spines["top"].set_visible(False)
    ax0.spines["right"].set_visible(False)
    ax0.set_title("(a) 3-Model Pooled", loc="left", fontsize=7.4, fontweight="bold", pad=4)
    ax0.set_xlabel("Waves (K)", fontsize=7.0)
    ax0.set_ylabel("Pass rate (%)", fontsize=7.2)

    for idx, m in enumerate(MODELS):
        _plot_single_model_scaling(axes[idx + 1], per_model[m]["curves"], m, idx, show_ylabel=False)
        axes[idx + 1].set_title(f"({chr(98 + idx)}) {MODEL_LABELS[m]}", loc="left", fontsize=7.4, fontweight="bold", pad=4)
        axes[idx + 1].set_xlabel("Waves (K)", fontsize=7.0)

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside lower center", ncol=3, frameon=False, fontsize=6.8)
    _save_checked(fig, FIGS_DIR / "fig_optionA_accum_4panel")


# ---------------------------------------------------------------------------
# 5. Helper for enlarged 3x3 cross-model transfer heatmap
# ---------------------------------------------------------------------------
def _draw_heatmap(ax: plt.Axes, matrix: dict[str, Any], *, delta_key: str, pass_key: str, denom: int, ylabel: str) -> Any:
    arr = np.full((3, 3), np.nan)
    cmap = plt.get_cmap("YlGnBu").copy()
    cmap.set_bad(MUTED)
    for ri, donor in enumerate(MODELS):
        for ci, recip in enumerate(MODELS):
            cell = (matrix.get(donor) or {}).get(recip) or {}
            if cell.get("present"):
                arr[ri, ci] = float(cell[pass_key]) * 100.0

    im = ax.imshow(arr, cmap=cmap, vmin=40.0, vmax=90.0, aspect="equal")
    for ri, donor in enumerate(MODELS):
        for ci, recip in enumerate(MODELS):
            cell = (matrix.get(donor) or {}).get(recip) or {}
            val = arr[ri, ci]
            passes = int(round(val / 100.0 * denom))
            txt_col = "white" if val >= 66.0 else "#111111"
            if cell.get("self_transfer"):
                sub = f"{passes}/{denom} (self)"
                rect = patches.Rectangle((ci - 0.48, ri - 0.48), 0.96, 0.96, fill=False, edgecolor="#111111", linewidth=1.7, zorder=5)
                ax.add_patch(rect)
            else:
                delta = float(cell.get(delta_key, 0.0))
                sub = f"{passes}/{denom} ({delta:+.0f}pp)"
            ax.text(ci, ri - 0.11, f"{val:.0f}%", ha="center", va="center", color=txt_col, fontsize=7.5, fontweight="bold")
            ax.text(ci, ri + 0.21, sub, ha="center", va="center", color=txt_col, fontsize=5.3)

    ticks = np.arange(3)
    short = [MODEL_SHORT[m] for m in MODELS]
    ax.set_xticks(ticks); ax.set_xticklabels(short, fontsize=7.0)
    ax.set_yticks(ticks); ax.set_yticklabels(short, fontsize=7.0)
    ax.set_xlabel("Recipient model", fontsize=7.2)
    ax.set_ylabel(ylabel, fontsize=7.2)
    ax.grid(False)
    for sp in ax.spines.values():
        sp.set_visible(True); sp.set_linewidth(0.7)
    return im


# ---------------------------------------------------------------------------
# 6. Main Fig. 5 (Option B Centerpiece): Multi-Hop Persistence & Cross-Model Reuse
# ---------------------------------------------------------------------------
def build_fig_transfer_optionB(summary: dict[str, Any], tier1: dict[str, Any]) -> None:
    use_style()
    accum = summary["accumulation"]
    d4_curve = tier1["depth4_pooled_curve_cl_ci"]
    d4_mat = accum["depth4_transfer_matrix"]
    sc_mat = accum["scaling_transfer_matrix"]

    fig, axes = plt.subplots(
        1, 3, figsize=(WIDE, 2.75), gridspec_kw={"width_ratios": [1.18, 1.0, 1.0]}, constrained_layout=True
    )
    ax_a, ax_b, ax_c = axes

    hops = [1, 2, 3, 4]
    for arm_name, lbl, col, ls, mk in (
        ("C_cold", "C (Flat)", BASELINE, ":", "^"),
        ("D_cold", "D (Cold RLM)", PALETTE["orange"], "--", "s"),
        ("E_vbm", "E (Persistent VBM)", PALETTE["blue"], "-", "o"),
    ):
        ys = [d4_curve[arm_name][f"hop_{h}"]["pct"] for h in hops]
        lo = [d4_curve[arm_name][f"hop_{h}"]["cl_ci95"][0] for h in hops]
        hi = [d4_curve[arm_name][f"hop_{h}"]["cl_ci95"][1] for h in hops]
        ax_a.fill_between(hops, lo, hi, color=col, alpha=0.14, linewidth=0, zorder=2)
        ax_a.plot(hops, ys, color=col, linestyle=ls, marker=mk, markersize=3.8, linewidth=1.6, label=lbl, zorder=4)

    # Endpoint labels at H4
    ax_a.text(4.12, d4_curve["E_vbm"]["hop_4"]["pct"], "66.7%", fontsize=6.4, fontweight="bold", color=PALETTE["blue"], va="center", ha="left")
    ax_a.text(4.12, d4_curve["D_cold"]["hop_4"]["pct"] + 2.5, "50.0%", fontsize=5.8, color=PALETTE["orange"], va="center", ha="left")
    ax_a.text(4.12, d4_curve["C_cold"]["hop_4"]["pct"] - 3.5, "48.3%", fontsize=5.8, color=BASELINE, va="center", ha="left")
    ax_a.text(0.85, 8.0, "4-hop chain:\n60.0% vs. 38.3%\n(Holm p = 0.039)", fontsize=5.8, color="#222222",
              va="bottom", ha="left", bbox={"boxstyle": "round,pad=0.28", "facecolor": "#F7F9FB", "edgecolor": "#CCCCCC", "linewidth": 0.6})

    ax_a.set_xticks(hops)
    ax_a.set_xticklabels([f"H{h}" for h in hops], fontsize=7.0)
    ax_a.set_xlim(0.7, 4.75)
    ax_a.set_ylim(0, 118)
    ax_a.set_yticks([0, 20, 40, 60, 80, 100])
    ax_a.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_a.spines["top"].set_visible(False)
    ax_a.spines["right"].set_visible(False)
    ax_a.set_xlabel("Proof chain hop", fontsize=7.2)
    ax_a.set_ylabel("Kernel pass rate (%)", fontsize=7.5)
    ax_a.set_title("(a) Four-hop chains (n = 60/hop)", loc="left", fontsize=7.6, fontweight="bold", pad=5)
    ax_a.legend(loc="upper right", ncol=1, frameon=True, framealpha=0.92, edgecolor="#DDDDDD", fontsize=5.8, handlelength=1.2)

    _draw_heatmap(ax_b, d4_mat, delta_key="delta_vs_recip_d_cold_pp", pass_key="hop4_pass_rate", denom=20, ylabel="Donor model")
    ax_b.set_title("(b) Depth-4 Hop-4 transfer (n = 20)", loc="left", fontsize=7.6, fontweight="bold", pad=5)

    im = _draw_heatmap(ax_c, sc_mat, delta_key="delta_vs_recip_d_index_k8_pp", pass_key="pass_rate_k8", denom=25, ylabel="Donor (K = 8)")
    ax_c.set_title("(c) Eight-wave transfer (n = 25)", loc="left", fontsize=7.6, fontweight="bold", pad=5)

    cbar = fig.colorbar(im, ax=[ax_b, ax_c], shrink=0.88, pad=0.025)
    cbar.set_label("Transfer pass rate (%)", fontsize=7.0)
    cbar.ax.tick_params(labelsize=6.4)

    _save_checked(fig, FIGS_DIR / "fig_nmi_transfer_centerpiece")


# ---------------------------------------------------------------------------
# 7. Main Fig. 6 (Option B Centerpiece): Knowledge Accumulation Cost & Amortization
# ---------------------------------------------------------------------------
def build_fig_amortization(tier1: dict[str, Any]) -> None:
    use_style()
    am = tier1["amortization"]
    curves = am["curves_n1_to_20"]
    pooled = am["pooled"]
    pm = am["per_model"]

    fig, (ax_a, ax_b) = plt.subplots(
        1, 2, figsize=(WIDE, 2.70), gridspec_kw={"width_ratios": [1.30, 1.0]}, constrained_layout=True
    )

    ns = np.array(curves["n_downstream_tasks"], dtype=float)
    ax_a.axhline(pooled["A_fixed_marginal_per_solve_usd"], color=BASELINE, linestyle="--", linewidth=1.2,
                 label=f"A: Unaided fixed (${pooled['A_fixed_marginal_per_solve_usd']:.2f}/solve)", zorder=2)
    ax_a.plot(ns, curves["D_index_amortized_usd_per_solve"], color=PALETTE["orange"], linestyle="--",
              linewidth=1.5, label="D: Searchable raw text ($1.48 build)", zorder=3)
    ax_a.plot(ns, curves["E_vbm_amortized_usd_per_solve"], color=PALETTE["blue"], linestyle="-",
              linewidth=1.9, label="E: Persistent VBM ($1.48 build)", zorder=4)
    ax_a.plot(ns, curves["Sol_donor_3model_shared_usd_per_solve"], color=PALETTE["green"], linestyle="-",
              linewidth=1.7, label="E: Shared 3-model VBM (Sol build $0.64)", zorder=5)

    # Highlight break-even diamond at n=1
    ax_a.plot([1.0], [curves["E_vbm_amortized_usd_per_solve"][0]], marker="D", markersize=5.2,
              color=PALETTE["blue"], markeredgecolor="black", markeredgewidth=0.5, zorder=6)
    ax_a.annotate(
        f"Break-even: {pooled['breakeven_tasks_vs_A_fixed']:.2f} tasks\n($3.02/solve at n = 1)",
        xy=(1.0, curves["E_vbm_amortized_usd_per_solve"][0]),
        xytext=(3.8, 3.45),
        fontsize=5.9, fontweight="bold", color="#111111",
        arrowprops={"arrowstyle": "->", "linewidth": 0.7, "color": PALETTE["blue"]},
    )
    ax_a.text(20.0, curves["E_vbm_amortized_usd_per_solve"][-1] + 0.14, f"${curves['E_vbm_amortized_usd_per_solve'][-1]:.2f}",
              fontsize=6.0, fontweight="bold", color=PALETTE["blue"], ha="right", va="bottom")
    ax_a.text(20.0, curves["Sol_donor_3model_shared_usd_per_solve"][-1] - 0.12, f"${curves['Sol_donor_3model_shared_usd_per_solve'][-1]:.2f}",
              fontsize=6.0, fontweight="bold", color=PALETTE["green"], ha="right", va="top")

    ax_a.set_xlim(0.6, 20.5)
    ax_a.set_ylim(0.0, 4.35)
    ax_a.set_xticks([1, 5, 10, 15, 20])
    ax_a.set_xlabel("Downstream capstone tasks amortized per DAG (n)", fontsize=7.2)
    ax_a.set_ylabel("All-in cost per solved capstone (USD)", fontsize=7.4)
    ax_a.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_a.spines["top"].set_visible(False)
    ax_a.spines["right"].set_visible(False)
    ax_a.set_title("(a) Amortized cost per solve ($110.78 upstream build)", loc="left", fontsize=7.6, fontweight="bold", pad=5)
    ax_a.legend(loc="upper right", frameon=True, framealpha=0.95, edgecolor="#DDDDDD", fontsize=5.8)

    # Panel (b): Per-model marginal capstone cost & break-even horizon
    groups = [
        ("Opus 5.5", pm["opus"]["A_fixed"]["marginal_cost_per_solve_usd"], pm["opus"]["D_index_accum_k8"]["marginal_cost_per_solve_usd"], pm["opus"]["E_vbm_accum_k8"]["marginal_cost_per_solve_usd"], pm["opus"]["breakeven_tasks_vs_A_fixed"]),
        ("GPT-6.2-Sol", pm["gpt62"]["A_fixed"]["marginal_cost_per_solve_usd"], pm["gpt62"]["D_index_accum_k8"]["marginal_cost_per_solve_usd"], pm["gpt62"]["E_vbm_accum_k8"]["marginal_cost_per_solve_usd"], pm["gpt62"]["breakeven_tasks_vs_A_fixed"]),
        ("Gemini 4 Neon", pm["neon"]["A_fixed"]["marginal_cost_per_solve_usd"], pm["neon"]["D_index_accum_k8"]["marginal_cost_per_solve_usd"], pm["neon"]["E_vbm_accum_k8"]["marginal_cost_per_solve_usd"], pm["neon"]["breakeven_tasks_vs_A_fixed"]),
        ("3-Model Pooled", pooled["A_fixed_marginal_per_solve_usd"], pooled["D_index_k8_marginal_per_solve_usd"], pooled["E_vbm_k8_marginal_per_solve_usd"], pooled["breakeven_tasks_vs_A_fixed"]),
    ]
    y = np.arange(len(groups))[::-1]
    bh = 0.24
    ax_b.barh(y + bh, [g[1] for g in groups], height=bh, color=BASELINE, edgecolor="black", linewidth=0.35, label="A: Unaided", zorder=3)
    ax_b.barh(y, [g[2] for g in groups], height=bh, color=PALETTE["orange"], edgecolor="black", linewidth=0.35, label="D: Raw text", zorder=3)
    ax_b.barh(y - bh, [g[3] for g in groups], height=bh, color=PALETTE["blue"], edgecolor="black", linewidth=0.35, label="E: Persistent VBM", zorder=3)

    for yi, (name, ca, cd, ce, be) in zip(y, groups):
        ax_b.text(ca + 0.10, yi + bh, f"${ca:.2f}", fontsize=5.5, color="#444444", va="center", ha="left")
        ax_b.text(cd + 0.10, yi, f"${cd:.2f}", fontsize=5.5, color="#B36B00", va="center", ha="left")
        unit = "task" if round(be, 1) == 1.0 else "tasks"
        ax_b.text(ce + 0.10, yi - bh, f"${ce:.2f}  (BE: {be:.1f} {unit})", fontsize=5.7, fontweight="bold", color=PALETTE["blue"], va="center", ha="left")

    ax_b.set_yticks(y)
    ax_b.set_yticklabels([g[0] for g in groups], fontsize=6.8)
    ax_b.set_xlim(0, 6.75)
    ax_b.set_xlabel("Marginal cost per solved capstone (USD)", fontsize=7.2)
    ax_b.grid(axis="x", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_b.spines["top"].set_visible(False)
    ax_b.spines["right"].set_visible(False)
    ax_b.set_title("(b) Marginal solve cost & break-even (BE)", loc="left", fontsize=7.6, fontweight="bold", pad=5)
    ax_b.legend(loc="lower right", frameon=True, framealpha=0.95, edgecolor="#DDDDDD", fontsize=5.8)

    _save_checked(fig, FIGS_DIR / "fig_nmi_amortization")


# ---------------------------------------------------------------------------
# 8. Option A Compact Transfer + Amortization 2x2 Grid
# ---------------------------------------------------------------------------
def build_fig_transfer_amort_optionA(summary: dict[str, Any], tier1: dict[str, Any]) -> None:
    use_style()
    accum = summary["accumulation"]
    d4_curve = tier1["depth4_pooled_curve_cl_ci"]
    d4_mat = accum["depth4_transfer_matrix"]
    sc_mat = accum["scaling_transfer_matrix"]
    am = tier1["amortization"]
    curves = am["curves_n1_to_20"]
    pooled = am["pooled"]

    fig, axes = plt.subplots(2, 2, figsize=(WIDE, 4.55), constrained_layout=True)
    ax_a, ax_b, ax_c, ax_d = axes.ravel()

    # (a) Depth-4
    hops = [1, 2, 3, 4]
    for arm_name, lbl, col, ls, mk in (
        ("C_cold", "C (Flat)", BASELINE, ":", "^"),
        ("D_cold", "D (Cold RLM)", PALETTE["orange"], "--", "s"),
        ("E_vbm", "E (VBM)", PALETTE["blue"], "-", "o"),
    ):
        ys = [d4_curve[arm_name][f"hop_{h}"]["pct"] for h in hops]
        lo = [d4_curve[arm_name][f"hop_{h}"]["cl_ci95"][0] for h in hops]
        hi = [d4_curve[arm_name][f"hop_{h}"]["cl_ci95"][1] for h in hops]
        ax_a.fill_between(hops, lo, hi, color=col, alpha=0.14, linewidth=0, zorder=2)
        ax_a.plot(hops, ys, color=col, linestyle=ls, marker=mk, markersize=3.6, linewidth=1.5, label=lbl, zorder=4)
    ax_a.set_xticks(hops); ax_a.set_xticklabels([f"H{h}" for h in hops], fontsize=7.0)
    ax_a.set_xlim(0.7, 4.4); ax_a.set_ylim(0, 114); ax_a.set_yticks([0, 25, 50, 75, 100])
    ax_a.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_a.spines["top"].set_visible(False); ax_a.spines["right"].set_visible(False)
    ax_a.set_xlabel("Chain hop", fontsize=7.2); ax_a.set_ylabel("Kernel pass rate (%)", fontsize=7.4)
    ax_a.set_title("(a) Four-hop proof chains (60.0% vs. 38.3%)", loc="left", fontsize=7.5, fontweight="bold", pad=4)
    ax_a.legend(loc="lower left", frameon=True, framealpha=0.92, edgecolor="#DDDDDD", fontsize=6.0)

    # (b) Amortization
    ns = np.array(curves["n_downstream_tasks"], dtype=float)
    ax_b.axhline(pooled["A_fixed_marginal_per_solve_usd"], color=BASELINE, linestyle="--", linewidth=1.2, label="A: Unaided ($3.04)", zorder=2)
    ax_b.plot(ns, curves["D_index_amortized_usd_per_solve"], color=PALETTE["orange"], linestyle="--", linewidth=1.4, label="D: Search ($1.48 build)", zorder=3)
    ax_b.plot(ns, curves["E_vbm_amortized_usd_per_solve"], color=PALETTE["blue"], linestyle="-", linewidth=1.8, label="E: VBM ($1.48 build)", zorder=4)
    ax_b.plot(ns, curves["Sol_donor_3model_shared_usd_per_solve"], color=PALETTE["green"], linestyle="-", linewidth=1.6, label="E: Shared Sol build", zorder=5)
    ax_b.plot([1.0], [curves["E_vbm_amortized_usd_per_solve"][0]], marker="D", markersize=4.8, color=PALETTE["blue"], markeredgecolor="black", markeredgewidth=0.5, zorder=6)
    ax_b.set_xlim(0.6, 20.5); ax_b.set_ylim(0, 4.35); ax_b.set_xticks([1, 5, 10, 15, 20])
    ax_b.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_b.spines["top"].set_visible(False); ax_b.spines["right"].set_visible(False)
    ax_b.set_xlabel("Downstream tasks per DAG (n)", fontsize=7.2); ax_b.set_ylabel("All-in cost / solve (USD)", fontsize=7.4)
    ax_b.set_title("(b) Accumulation cost amortization", loc="left", fontsize=7.5, fontweight="bold", pad=4)
    ax_b.legend(loc="upper right", frameon=True, framealpha=0.92, edgecolor="#DDDDDD", fontsize=5.8)

    # (c) & (d) Enlarged Heatmaps
    _draw_heatmap(ax_c, d4_mat, delta_key="delta_vs_recip_d_cold_pp", pass_key="hop4_pass_rate", denom=20, ylabel="Donor model")
    ax_c.set_title("(c) Depth-4 Hop-4 transfer (n = 20)", loc="left", fontsize=7.5, fontweight="bold", pad=4)
    im = _draw_heatmap(ax_d, sc_mat, delta_key="delta_vs_recip_d_index_k8_pp", pass_key="pass_rate_k8", denom=25, ylabel="Donor (K = 8)")
    ax_d.set_title("(d) Eight-wave transfer (n = 25)", loc="left", fontsize=7.5, fontweight="bold", pad=4)
    cbar = fig.colorbar(im, ax=[ax_c, ax_d], shrink=0.88, pad=0.025)
    cbar.set_label("Transfer pass rate (%)", fontsize=7.0)
    cbar.ax.tick_params(labelsize=6.4)

    _save_checked(fig, FIGS_DIR / "fig_optionA_transfer_amort_4panel")


def main() -> None:
    summary = json.loads((SNAP08 / "spark_v3_campaign_summary.json").read_text(encoding="utf-8"))
    tier1 = json.loads((SNAP11 / "tier1_stats_and_amortization.json").read_text(encoding="utf-8"))

    build_fig_discovery(summary)
    build_fig_composition(summary, tier1)
    build_fig_accumulation_optionB(summary, tier1)
    build_fig_transfer_optionB(summary, tier1)
    build_fig_amortization(tier1)
    build_fig_accumulation_optionA(summary, tier1)
    build_fig_transfer_amort_optionA(summary, tier1)

    # Render PNGs for visual inspection
    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    targets = [
        (FIGS_DIR / "fig_pillar1_discovery.pdf", RENDER_DIR / "optB_fig_ed5_discovery"),
        (FIGS_DIR / "fig_pillar2_composition.pdf", RENDER_DIR / "optB_fig3_composition"),
        (FIGS_DIR / "fig_nmi_accumulation_centerpiece.pdf", RENDER_DIR / "optB_fig4_accumulation"),
        (FIGS_DIR / "fig_nmi_transfer_centerpiece.pdf", RENDER_DIR / "optB_fig5_transfer"),
        (FIGS_DIR / "fig_nmi_amortization.pdf", RENDER_DIR / "optB_fig6_amortization"),
        (FIGS_DIR / "fig_optionA_accum_4panel.pdf", RENDER_DIR / "optA_fig5_accumulation"),
        (FIGS_DIR / "fig_optionA_transfer_amort_4panel.pdf", RENDER_DIR / "optA_fig6_transfer_amort"),
    ]
    forbidden = [
        "fuzzy-null-cone", "MIT CBA Original", "graviton", "bmn3_su2",
        "cosmo_susy", "uv_completion", r"\bclm\b", "clm_bridge", "forgejo",
    ]
    for pdf_path, png_prefix in targets:
        txt = subprocess.check_output(["pdftotext", str(pdf_path), "-"], text=True)
        for pat in forbidden:
            assert not re.search(pat, txt, re.I), f"Guardrail hit in {pdf_path}: {pat}"
        subprocess.run(["pdftoppm", "-png", "-r", "180", str(pdf_path), str(png_prefix)], check=True)
    print("ALL FIGURES RENDERED AND GUARDRAIL_CLEAN")


if __name__ == "__main__":
    main()
