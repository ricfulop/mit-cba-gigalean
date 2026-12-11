#!/usr/bin/env python3
"""Generate upgraded NMI main figures 3 and 6 from audited campaign JSON artifacts.

Usage:
    python3 paper/figs/make_nmi_advisor_figures.py
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys
from typing import Any

import matplotlib.pyplot as plt
import numpy as np

FIGS_DIR = pathlib.Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
SNAP08 = ROOT_DIR / "paper" / "snapshot_20261208"
SNAP11 = ROOT_DIR / "paper" / "snapshot_20261211"
EVAL_ROOT = pathlib.Path("/Users/ricfulop/.local/share/openresearch/files/scratch-d9c7b0d2/gigalean-paper-eval")

sys.path.insert(0, str(FIGS_DIR))
from orx_figstyle import BASELINE, MUTED, PALETTE, WIDE, _audit, save, use_style  # noqa: E402

MODELS: tuple[str, ...] = ("opus", "gpt62", "neon")
MODEL_LABELS = {"opus": "Opus 5.5", "gpt62": "GPT-6.2-Sol", "neon": "Gemini 4 Neon"}
MODEL_IDS = {"opus": "claude-opus-5-5", "gpt62": "gpt-6.2-sol", "neon": "gemini-4-neon-medium"}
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


def _save_checked(fig: plt.Figure, stem: pathlib.Path) -> None:
    save(fig, str(stem), formats=("pdf", "svg"), close=False)
    problems = _audit(fig)
    plt.close(fig)
    if problems:
        raise RuntimeError(f"Figure audit failed for {stem.name}: {problems}")
    print(f"OK figure: {stem.name} (audit clean)")


def _rate_ci(stat: dict[str, Any]) -> tuple[float, float, float, float, float]:
    pct = float(stat["pass_rate"]) * 100.0
    ci = stat.get("pass_ci95") or [stat["pass_rate"], stat["pass_rate"]]
    lo, hi = float(ci[0]) * 100.0, float(ci[1]) * 100.0
    return pct, lo, hi, max(0.0, pct - lo), max(0.0, hi - pct)


def build_fig3_discovery_proving(summary: dict[str, Any], tier1: dict[str, Any]) -> None:
    """Unified 2-row Fig. 3: (a-c) Repository-cohort discovery + (d-e) Five-condition standalone proving."""
    use_style()
    fig = plt.figure(figsize=(WIDE, 4.95), constrained_layout=True)
    outer = fig.add_gridspec(2, 1, height_ratios=[1.0, 1.18], hspace=0.14)
    gs_top = outer[0].subgridspec(1, 3, wspace=0.10)
    gs_bot = outer[1].subgridspec(1, 2, wspace=0.14)

    # Top row (a-c): Expanding repository-inception cohorts
    per_model_hist = summary["discovery"]["historical_timeslice"]["per_model"]
    xs = np.arange(len(HIST_SLICES), dtype=float)
    xlabels = [lbl for _, lbl in HIST_SLICES]
    top_axes = []
    for idx, m in enumerate(MODELS):
        ax = fig.add_subplot(gs_top[0, idx], sharey=(top_axes[0] if top_axes else None))
        top_axes.append(ax)
        if idx > 0:
            plt.setp(ax.get_yticklabels(), visible=False)
        slices = per_model_hist[m]["slices"]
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
            color=PALETTE["blue"], marker="o", markersize=4.0, linewidth=1.5,
            capsize=2.4, elinewidth=0.85,
            label="D (RLM + GigaLean cohort)" if idx == 0 else None, zorder=4,
        )
        ax.text(xs[-1] + 0.12, ys[-1], f"{ys[-1]:.0f}%", fontsize=6.4, fontweight="bold",
                color=PALETTE["blue"], va="center", ha="left")
        ax.text(xs[-1] + 0.30, a_pct - 3.5, f"A: {a_pct:.0f}%", fontsize=5.8,
                color="#4A4A4A", va="top", ha="right")
        ax.set_xticks(xs)
        ax.set_xticklabels(xlabels, fontsize=6.3)
        ax.set_xlim(-0.45, len(HIST_SLICES) - 0.28)
        ax.set_ylim(0, 108)
        ax.set_yticks([0, 20, 40, 60, 80, 100])
        ax.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.set_title(f"({chr(97 + idx)}) {MODEL_LABELS[m]} cohort discovery", loc="left", fontsize=7.4, fontweight="bold", pad=4)
        ax.set_xlabel("Repository inception cutoff", fontsize=6.9)
        if idx == 0:
            ax.set_ylabel("Kernel pass rate (%)", fontsize=7.4)
            ax.legend(loc="upper left", frameon=True, framealpha=0.92, edgecolor="#DDDDDD", fontsize=5.6)

    # Bottom row (d-e): Five-condition proving across 149 tasks
    r2 = summary["composition"]["round2"]
    per_model = r2["per_model"]
    pooled_strata = r2["pooled"]["strata"]
    ax_d = fig.add_subplot(gs_bot[0, 0])
    ax_e = fig.add_subplot(gs_bot[0, 1], sharey=ax_d)
    plt.setp(ax_e.get_yticklabels(), visible=False)

    x = np.arange(len(ROUND2_CONDS), dtype=float)
    bw = 0.25
    for mi, m in enumerate(MODELS):
        st = per_model[m]["strata"]["all"]
        offs = x + (mi - 1.0) * bw
        vals, elo, ehi = [], [], []
        for c in ROUND2_CONDS:
            pct, _, _, dl, dh = _rate_ci(st[c])
            vals.append(pct); elo.append(dl); ehi.append(dh)
        ax_d.bar(
            offs, vals, width=bw, color=MODEL_COLORS[m], label=MODEL_LABELS[m],
            edgecolor="black", linewidth=0.35,
            yerr=[elo, ehi], capsize=1.7, error_kw={"elinewidth": 0.7, "ecolor": "#333333"}, zorder=3,
        )
    ax_d.set_xticks(x)
    ax_d.set_xticklabels(ROUND2_TICKS, fontsize=7.0)
    ax_d.set_xlabel("Condition (All 149 tasks per model)", fontsize=7.1)
    ax_d.set_ylabel("Kernel pass rate (%)", fontsize=7.4)
    ax_d.set_ylim(0, 118)
    ax_d.set_yticks([0, 20, 40, 60, 80, 100])
    ax_d.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_d.spines["top"].set_visible(False)
    ax_d.spines["right"].set_visible(False)
    ax_d.set_title("(d) Standalone five-condition proving by model", loc="left", fontsize=7.4, fontweight="bold", pad=4)
    ax_d.legend(loc="upper left", ncol=3, frameon=False, fontsize=6.0, handlelength=1.0, columnspacing=0.6)

    bw2 = 0.35
    strata_specs = (
        ("non_mathlib", "Non-Mathlib (n = 267)", PALETTE["blue"]),
        ("mathlib", "Hard Mathlib (n = 180)", PALETTE["purple"]),
    )
    nm_top_y = []
    for si, (sk, slabel, scol) in enumerate(strata_specs):
        st_map = pooled_strata[sk]
        offs = x + (si - 0.5) * bw2
        vals, elo, ehi = [], [], []
        for c in ROUND2_CONDS:
            pct, _, _, dl, dh = _rate_ci(st_map[c])
            vals.append(pct); elo.append(dl); ehi.append(dh)
        ax_e.bar(
            offs, vals, width=bw2, color=scol, label=slabel,
            edgecolor="black", linewidth=0.35,
            yerr=[elo, ehi], capsize=1.9, error_kw={"elinewidth": 0.7, "ecolor": "#333333"}, zorder=3,
        )
        if sk == "non_mathlib":
            for xi_b, val, dh in zip(offs, vals, ehi):
                ax_e.text(
                    xi_b, val + dh + 1.6, f"{val:.1f}%",
                    ha="center", va="bottom", fontsize=5.6,
                    fontweight="bold" if xi_b > 3.0 else "normal",
                    color=PALETTE["blue"] if xi_b > 3.0 else "#333333",
                )
                nm_top_y.append(val + dh)

    x0 = x[0] - 0.5 * bw2
    x4 = x[4] - 0.5 * bw2
    yb = max(nm_top_y) + 8.5
    ax_e.plot([x0, x0, x4, x4], [yb - 2.2, yb, yb, yb - 2.2], color="#222222", linewidth=0.8, zorder=4)
    st_ea = tier1["primary_contrasts_holm"]["r2_non_mathlib_e_vs_a"]
    ax_e.text(
        (x0 + x4) / 2.0, yb + 1.4,
        f"+{st_ea['diff_pp']:.1f} pp (Holm p = {st_ea['holm_cluster_p']:.3f})",
        ha="center", va="bottom", fontsize=6.0, fontweight="bold", color="#111111",
    )
    ax_e.set_xticks(x)
    ax_e.set_xticklabels(ROUND2_TICKS, fontsize=7.0)
    ax_e.set_xlabel("Condition (3-model pooled)", fontsize=7.1)
    ax_e.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_e.spines["top"].set_visible(False)
    ax_e.spines["right"].set_visible(False)
    ax_e.set_title("(e) Pooled standalone pass rate by stratum", loc="left", fontsize=7.4, fontweight="bold", pad=4)
    ax_e.legend(loc="upper left", ncol=2, frameon=False, fontsize=6.0, handlelength=1.0, columnspacing=0.6)

    _save_checked(fig, FIGS_DIR / "fig_nmi_main3_discovery_proving")


def _audit_verification_discipline(summary: dict[str, Any]) -> dict[str, dict[str, int]]:
    runs = summary["integrity_audit"]["runs"]
    stats: dict[str, dict[str, int]] = {
        m: {"rows": 0, "zero_lc": 0, "t1_zero_lc_fail": 0, "proto_err": 0}
        for m in MODELS
    }
    id_to_key = {v: k for k, v in MODEL_IDS.items()}
    for run_name in sorted(runs):
        rdir = EVAL_ROOT / run_name
        for jf in sorted(rdir.glob("*.jsonl")):
            if "gold" in jf.name:
                continue
            for line in jf.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                mk = id_to_key.get(r.get("model", ""))
                if not mk:
                    continue
                stats[mk]["rows"] += 1
                if r.get("lean_checks_used", 0) == 0:
                    stats[mk]["zero_lc"] += 1
                    if r.get("turns_used") == 1 and not r.get("kernel_pass"):
                        stats[mk]["t1_zero_lc_fail"] += 1
                stats[mk]["proto_err"] += int(r.get("protocol_errors", 0) or 0)
    return stats


def build_fig6_economics_discipline(summary: dict[str, Any], tier1: dict[str, Any]) -> None:
    """Three-panel Fig. 6: (a) Amortized cost, (b) Marginal cost & break-even, (c) Verification discipline across 5,580 runs."""
    use_style()
    am = tier1["amortization"]
    curves = am["curves_n1_to_20"]
    pooled = am["pooled"]
    pm = am["per_model"]
    disc = _audit_verification_discipline(summary)

    fig, (ax_a, ax_b, ax_c) = plt.subplots(
        1, 3, figsize=(WIDE, 2.75),
        gridspec_kw={"width_ratios": [1.32, 1.05, 0.95]},
        constrained_layout=True,
    )

    # Panel (a): Amortized cost per solved capstone
    ns = np.array(curves["n_downstream_tasks"], dtype=float)
    ax_a.axhline(pooled["A_fixed_marginal_per_solve_usd"], color=BASELINE, linestyle="--", linewidth=1.15,
                 label=f"A: Unaided (${pooled['A_fixed_marginal_per_solve_usd']:.2f})", zorder=2)
    ax_a.plot(ns, curves["D_index_amortized_usd_per_solve"], color=PALETTE["orange"], linestyle="--",
              linewidth=1.4, label="D: Raw text ($1.48 build)", zorder=3)
    ax_a.plot(ns, curves["E_vbm_amortized_usd_per_solve"], color=PALETTE["blue"], linestyle="-",
              linewidth=1.8, label="E: VBM ($1.48 build)", zorder=4)
    ax_a.plot(ns, curves["Sol_donor_3model_shared_usd_per_solve"], color=PALETTE["green"], linestyle="-",
              linewidth=1.65, label="E: Shared Sol ($0.64 build)", zorder=5)
    ax_a.plot([1.0], [curves["E_vbm_amortized_usd_per_solve"][0]], marker="D", markersize=4.8,
              color=PALETTE["blue"], markeredgecolor="black", markeredgewidth=0.5, zorder=6)
    ax_a.annotate(
        "Break-even:\n0.99 tasks",
        xy=(1.0, curves["E_vbm_amortized_usd_per_solve"][0]),
        xytext=(3.2, 3.35),
        fontsize=5.6, fontweight="bold", color="#111111",
        arrowprops={"arrowstyle": "->", "linewidth": 0.65, "color": PALETTE["blue"]},
    )
    ax_a.text(20.0, curves["E_vbm_amortized_usd_per_solve"][-1] + 0.14,
              f"${curves['E_vbm_amortized_usd_per_solve'][-1]:.2f}",
              fontsize=5.7, fontweight="bold", color=PALETTE["blue"], ha="right", va="bottom")
    ax_a.text(20.0, curves["Sol_donor_3model_shared_usd_per_solve"][-1] - 0.13,
              f"${curves['Sol_donor_3model_shared_usd_per_solve'][-1]:.2f}",
              fontsize=5.7, fontweight="bold", color=PALETTE["green"], ha="right", va="top")
    ax_a.set_xlim(0.5, 20.5)
    ax_a.set_ylim(0.0, 4.35)
    ax_a.set_xticks([1, 5, 10, 15, 20])
    ax_a.set_xlabel("Downstream tasks per DAG (n)", fontsize=6.9)
    ax_a.set_ylabel("All-in cost / solve (USD)", fontsize=7.1)
    ax_a.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_a.spines["top"].set_visible(False)
    ax_a.spines["right"].set_visible(False)
    ax_a.set_title("(a) Amortized cost per solve", loc="left", fontsize=7.3, fontweight="bold", pad=4)
    ax_a.legend(loc="upper right", frameon=True, framealpha=0.94, edgecolor="#DDDDDD", fontsize=5.2)

    # Panel (b): Marginal solve cost & break-even
    groups = [
        ("Opus 5.5", pm["opus"]["A_fixed"]["marginal_cost_per_solve_usd"], pm["opus"]["D_index_accum_k8"]["marginal_cost_per_solve_usd"], pm["opus"]["E_vbm_accum_k8"]["marginal_cost_per_solve_usd"], pm["opus"]["breakeven_tasks_vs_A_fixed"]),
        ("GPT-6.2-Sol", pm["gpt62"]["A_fixed"]["marginal_cost_per_solve_usd"], pm["gpt62"]["D_index_accum_k8"]["marginal_cost_per_solve_usd"], pm["gpt62"]["E_vbm_accum_k8"]["marginal_cost_per_solve_usd"], pm["gpt62"]["breakeven_tasks_vs_A_fixed"]),
        ("Gemini 4 Neon", pm["neon"]["A_fixed"]["marginal_cost_per_solve_usd"], pm["neon"]["D_index_accum_k8"]["marginal_cost_per_solve_usd"], pm["neon"]["E_vbm_accum_k8"]["marginal_cost_per_solve_usd"], pm["neon"]["breakeven_tasks_vs_A_fixed"]),
        ("Pooled", pooled["A_fixed_marginal_per_solve_usd"], pooled["D_index_k8_marginal_per_solve_usd"], pooled["E_vbm_k8_marginal_per_solve_usd"], pooled["breakeven_tasks_vs_A_fixed"]),
    ]
    y = np.arange(len(groups))[::-1]
    bh = 0.25
    ax_b.barh(y + bh, [g[1] for g in groups], height=bh, color=BASELINE, edgecolor="black", linewidth=0.35, label="A: Unaided", zorder=3)
    ax_b.barh(y, [g[2] for g in groups], height=bh, color=PALETTE["orange"], edgecolor="black", linewidth=0.35, label="D: Raw text", zorder=3)
    ax_b.barh(y - bh, [g[3] for g in groups], height=bh, color=PALETTE["blue"], edgecolor="black", linewidth=0.35, label="E: VBM", zorder=3)
    for yi, (_name, ca, cd, ce, be) in zip(y, groups):
        ax_b.text(ca + 0.10, yi + bh, f"${ca:.2f}", fontsize=5.2, color="#444444", va="center", ha="left")
        ax_b.text(cd + 0.10, yi, f"${cd:.2f}", fontsize=5.2, color="#B36B00", va="center", ha="left")
        ax_b.text(ce + 0.10, yi - bh, f"${ce:.2f} (BE {be:.1f})", fontsize=5.3, fontweight="bold", color=PALETTE["blue"], va="center", ha="left")
    ax_b.set_yticks(y)
    ax_b.set_yticklabels([g[0] for g in groups], fontsize=6.3)
    ax_b.set_xlim(0, 7.2)
    ax_b.set_xlabel("Marginal cost / solve (USD)", fontsize=6.9)
    ax_b.grid(axis="x", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_b.spines["top"].set_visible(False)
    ax_b.spines["right"].set_visible(False)
    ax_b.set_title("(b) Marginal cost & break-even", loc="left", fontsize=7.3, fontweight="bold", pad=4)
    ax_b.legend(loc="lower right", frameon=True, framealpha=0.94, edgecolor="#DDDDDD", fontsize=5.2)

    # Panel (c): Verification discipline across all 5,580 runs (1,860 runs/model)
    m_order = ("neon", "opus", "gpt62")
    m_lbls = ("Neon", "Opus", "Sol")
    xc = np.arange(len(m_order), dtype=float)
    w = 0.34
    t1_fails = [disc[m]["t1_zero_lc_fail"] for m in m_order]
    proto_errs = [disc[m]["proto_err"] for m in m_order]
    b1 = ax_c.bar(xc - w / 2, t1_fails, width=w, color=PALETTE["red"], edgecolor="black", linewidth=0.35,
                  label="Turn-1 unverified fails", zorder=3)
    b2 = ax_c.bar(xc + w / 2, proto_errs, width=w, color="#6C7A89", edgecolor="black", linewidth=0.35,
                  label="REPL protocol errors", zorder=3)
    for bar, val in zip(b1, t1_fails):
        ax_c.text(bar.get_x() + bar.get_width() / 2, val + 10, str(val),
                  ha="center", va="bottom", fontsize=5.6, fontweight="bold" if val > 0 else "normal",
                  color=PALETTE["red"] if val > 0 else "#444444")
    for bar, val in zip(b2, proto_errs):
        ax_c.text(bar.get_x() + bar.get_width() / 2, val + 10, str(val),
                  ha="center", va="bottom", fontsize=5.6, fontweight="bold" if val > 100 else "normal",
                  color="#333333")
    ax_c.set_xticks(xc)
    ax_c.set_xticklabels(m_lbls, fontsize=6.6)
    ax_c.set_ylim(0, 635)
    ax_c.set_ylabel("Count across 1,860 runs", fontsize=6.9)
    ax_c.set_xlabel("Model family", fontsize=6.9)
    ax_c.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_c.spines["top"].set_visible(False)
    ax_c.spines["right"].set_visible(False)
    ax_c.set_title("(c) Prover execution friction", loc="left", fontsize=7.3, fontweight="bold", pad=4)
    ax_c.legend(loc="upper right", frameon=True, framealpha=0.94, edgecolor="#DDDDDD", fontsize=5.1)

    _save_checked(fig, FIGS_DIR / "fig_nmi_main6_economics_discipline")


def main() -> None:
    summary = json.loads((SNAP08 / "spark_v3_campaign_summary.json").read_text(encoding="utf-8"))
    tier1 = json.loads((SNAP11 / "tier1_stats_and_amortization.json").read_text(encoding="utf-8"))
    build_fig3_discovery_proving(summary, tier1)
    build_fig6_economics_discipline(summary, tier1)
    # Guardrail check
    forbidden = [
        "fuzzy-null-cone", "MIT CBA Original", "graviton", "bmn3_su2",
        "cosmo_susy", "uv_completion", r"\bclm\b", "clm_bridge", "forgejo",
    ]
    for stem in ("fig_nmi_main3_discovery_proving", "fig_nmi_main6_economics_discipline"):
        pdf_path = FIGS_DIR / f"{stem}.pdf"
        txt = subprocess.check_output(["pdftotext", str(pdf_path), "-"], text=True)
        for pat in forbidden:
            assert not re.search(pat, txt, re.I), f"Guardrail hit in {pdf_path}: {pat}"
    print("ALL FIGS 3 AND 6 GENERATED AND GUARDRAIL CLEAN")


if __name__ == "__main__":
    main()
