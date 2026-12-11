#!/usr/bin/env python3
"""Generate Main Fig. 1: Global expansion of distributed formal knowledge (2022-2026).

Panels:
  (a) Semi-log trajectory across all 1,480 Dec 11 Lean 4 repositories vs. pre-2026 baseline and Core share.
  (b) Stacked late-2026 cohort surge (Sep 1 to Dec 11, 2026).
  (c) Formalized research papers by original source publication year (2004-2026).
  (d) Formal source files across eight applied and cross-disciplinary domains beyond pure mathematics.

Usage:
    python3 paper/figs/fig_nmi_main1_ecosystem.py
"""

from __future__ import annotations

import collections
from datetime import date
import gzip
import json
import math
import pathlib
import re
import subprocess
import sys

import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np

FIGS_DIR = pathlib.Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
SNAP11 = ROOT_DIR / "paper" / "snapshot_20261211"

sys.path.insert(0, str(FIGS_DIR))
from orx_figstyle import BASELINE, PALETTE, WIDE, _audit, save, si_ticks, use_style  # noqa: E402


def _fmt_log_count(val: float, _pos: int) -> str:
    if val >= 1e6:
        v = val / 1e6
        return f"{int(round(v))}M" if abs(v - round(v)) < 1e-6 else f"{v:.1f}M"
    if val >= 1e3:
        v = val / 1e3
        return f"{int(round(v))}k" if abs(v - round(v)) < 1e-6 else f"{v:.1f}k"
    return str(int(round(val)))


def _merge_timeline(gt: dict) -> list[dict]:
    by_date: dict[str, dict] = {}
    for row in gt["series"]:
        by_date[row["date"]] = row
    for row in gt["milestones"]:
        by_date[row["date"]] = row
    return [by_date[d] for d in sorted(by_date)]


def _load_annual_papers() -> tuple[np.ndarray, np.ndarray]:
    p = ROOT_DIR / "index" / "papers.jsonl.gz"
    by_y: collections.Counter[int] = collections.Counter()
    with gzip.open(p, "rt", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            m = re.search(r"formal-papers-(\d{4})$", r.get("repo", ""))
            if m:
                y = int(m.group(1))
                if 2004 <= y <= 2026:
                    by_y[y] += 1
    years = np.arange(2004, 2027)
    counts = np.array([by_y[int(y)] for y in years], dtype=float)
    return years, counts


def main() -> None:
    use_style()
    gt = json.loads((SNAP11 / "growth_timeline.json").read_text(encoding="utf-8"))
    tax = json.loads((SNAP11 / "taxonomy.json").read_text(encoding="utf-8"))
    pts = _merge_timeline(gt)
    sm = gt["summary_metrics"]

    d0 = date(2022, 1, 1)
    d_split = date(2026, 1, 1)
    d_sep = date(2026, 9, 1)
    d_end = date.fromisoformat(pts[-1]["date"])

    dates = [date.fromisoformat(p["date"]) for p in pts]
    years = np.array([2022.0 + (d - d0).days / 365.25 for d in dates])
    totals = np.array([float(p["total_files"]) for p in pts])
    cores = np.array([float(p["core"]) for p in pts])
    frontiers = np.array([float(p["frontier"]) for p in pts])
    non_agents = totals - frontiers

    y_split = 2022.0 + (d_split - d0).days / 365.25
    y_sep = 2022.0 + (d_sep - d0).days / 365.25
    y_end = float(years[-1])

    v_2022 = float(totals[0])
    idx_2026 = dates.index(d_split)
    v_2026 = float(totals[idx_2026])
    k_rate = np.log(v_2026 / v_2022) / (y_split - 2022.0)
    pre_dbl_days = 1461.0 / math.log2(v_2026 / v_2022)

    t_pre = np.linspace(2022.0, y_split, 80)
    t_post = np.linspace(y_split, y_end, 40)
    b_pre = v_2022 * np.exp(k_rate * (t_pre - 2022.0))
    b_post = v_2022 * np.exp(k_rate * (t_post - 2022.0))

    fig, axes = plt.subplots(2, 2, figsize=(WIDE, 4.95), constrained_layout=True)
    ax_a, ax_b, ax_c, ax_d = axes.ravel()

    # ------------------------------------------------------------------
    # (a) Semi-log trajectory across all 1,480 Lean 4 repositories
    # ------------------------------------------------------------------
    ax_a.axvspan(y_sep, y_end, color=PALETTE["orange"], alpha=0.13, linewidth=0, zorder=0)
    ax_a.plot(t_pre, b_pre, color=BASELINE, linewidth=1.2, zorder=2)
    ax_a.plot(t_post, b_post, color=BASELINE, linestyle="--", linewidth=1.2, zorder=2)
    ax_a.plot(years, cores, color="#555555", linewidth=1.35, zorder=3)
    ax_a.plot(years, non_agents, color=PALETTE["green"], linestyle="--", linewidth=1.45, zorder=3.5)
    ax_a.plot(years, totals, color=PALETTE["blue"], linewidth=1.9, zorder=4)
    ax_a.plot([y_end], [totals[-1]], "o", color=PALETTE["blue"], markersize=4.4,
              markeredgecolor="black", markeredgewidth=0.4, zorder=5)
    ax_a.plot([y_end], [non_agents[-1]], "o", color=PALETTE["green"], markersize=3.8,
              markeredgecolor="black", markeredgewidth=0.4, zorder=5)
    ax_a.plot([y_end], [cores[-1]], "o", color="#555555", markersize=3.8,
              markeredgecolor="black", markeredgewidth=0.4, zorder=5)

    cagr_pct = float(sm["cagr_2022_to_2026_jan_pct"])
    q4_dbl = float(sm["q4_2026_doubling_time_days"])
    core_pct = 100.0 * cores[-1] / totals[-1]
    ratio_vs_base = totals[-1] / b_post[-1]
    idx_sep = dates.index(d_sep)
    na_ratio_101 = non_agents[-1] / non_agents[idx_sep]
    na_dbl = 101.0 * math.log(2.0) / math.log(na_ratio_101)

    ax_a.annotate(
        f"2022-2025 trend:\n{cagr_pct:.1f}% CAGR ({pre_dbl_days:.0f}d dbl.)",
        xy=(2024.0, v_2022 * np.exp(k_rate * (2024.0 - 2022.0))),
        xytext=(2022.12, 3.8e5),
        fontsize=5.5, color="#444444", va="bottom", ha="left",
        arrowprops={"arrowstyle": "-", "linewidth": 0.5, "color": BASELINE},
        parse_math=False,
    )
    ax_a.annotate(
        f"All 1,480 repos: {totals[-1]/1e6:.2f}M\n({ratio_vs_base:.1f}x above trend; {q4_dbl:.1f}d dbl.)",
        xy=(y_end, totals[-1]),
        xytext=(2025.85, 4.9e6),
        fontsize=5.5, fontweight="bold", color="#111111", va="top", ha="right",
        arrowprops={"arrowstyle": "-", "linewidth": 0.5, "color": "black"},
        parse_math=False,
    )
    ax_a.annotate(
        f"Excl. agents: {non_agents[-1]/1e6:.2f}M\n({na_ratio_101:.1f}x in 101d; {na_dbl:.1f}d dbl.)",
        xy=(y_end, non_agents[-1]),
        xytext=(2025.95, 1.05e6),
        fontsize=5.3, fontweight="bold", color=PALETTE["green"], va="top", ha="right",
        arrowprops={"arrowstyle": "-", "linewidth": 0.45, "color": PALETTE["green"]},
        parse_math=False,
    )
    ax_a.annotate(
        f"Core: {cores[-1]/1000:.1f}k ({core_pct:.1f}%)",
        xy=(y_end, cores[-1]),
        xytext=(2026.70, 5.2e3),
        fontsize=5.5, color="#444444", va="top", ha="right",
        arrowprops={"arrowstyle": "-", "linewidth": 0.45, "color": "#555555"},
        parse_math=False,
    )
    ax_a.set_yscale("log")
    ax_a.set_xlim(2021.85, 2027.25)
    ax_a.set_ylim(1.8e3, 7.5e6)
    ax_a.set_xticks([2022, 2023, 2024, 2025, 2026])
    ax_a.set_yticks([1e4, 1e5, 1e6])
    ax_a.yaxis.set_major_formatter(mticker.FuncFormatter(_fmt_log_count))
    ax_a.yaxis.set_minor_formatter(mticker.NullFormatter())
    ax_a.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_a.spines["top"].set_visible(False)
    ax_a.spines["right"].set_visible(False)
    ax_a.set_xlabel("Year", fontsize=7.0)
    ax_a.set_ylabel("Cumulative .lean files (log)", fontsize=7.2)
    ax_a.set_title(f"(a) Tracked Lean 4 corpus ({gt['total_lean4_repos']:,} repos, 2022-2026)",
                   loc="left", fontsize=7.4, fontweight="bold", pad=4)

    # ------------------------------------------------------------------
    # (b) Stacked late-2026 cohort surge (Sep 1 to Dec 11, 2026)
    # ------------------------------------------------------------------
    q4_pts = [p for p in pts if p["date"] >= "2026-09-01"]
    days_q4 = np.array([(date.fromisoformat(p["date"]) - d_sep).days for p in q4_pts], dtype=float)
    q4_core = np.array([float(p["core"]) for p in q4_pts])
    q4_comm = np.array([float(p["community"]) for p in q4_pts])
    q4_front = np.array([float(p["frontier"]) for p in q4_pts])
    q4_papers = np.array([float(p["papers"]) for p in q4_pts])
    q4_tot = q4_core + q4_comm + q4_front + q4_papers
    shares = sm["cohort_shares_pct"]
    added_sep = float(sm["added_since_2026_09_01"])
    days_sep = int(sm["days_since_2026_09_01"])

    ax_b.stackplot(
        days_q4, q4_core, q4_comm, q4_front, q4_papers,
        labels=[
            f"Core ({shares['core']:.1f}%)",
            f"Community ({shares['community']:.1f}%)",
            f"Frontier & Agents ({shares['frontier']:.1f}%)",
            f"Formal Papers ({shares['papers']:.1f}%)",
        ],
        colors=["#8C8C8C", PALETTE["cyan"], PALETTE["blue"], PALETTE["orange"]],
        alpha=0.90, edgecolor="black", linewidth=0.35,
    )
    ax_b.plot([days_q4[-1]], [q4_tot[-1]], "o", color="black", markersize=3.6, zorder=5)
    handles, labels = ax_b.get_legend_handles_labels()
    ax_b.legend(handles[::-1], labels[::-1], loc="upper left", frameon=True,
                framealpha=0.94, edgecolor="#CCCCCC", fontsize=5.5)
    ax_b.annotate(
        f"{q4_tot[-1]/1e6:.2f}M (Dec 11)\n+{added_sep/1e6:.2f}M in {days_sep}d (+{added_sep/days_sep/1e3:.1f}k/d)",
        xy=(days_q4[-1], q4_tot[-1]),
        xytext=(72, 2.02e6),
        fontsize=5.5, fontweight="bold", color="#111111", va="center", ha="right",
        arrowprops={"arrowstyle": "-", "linewidth": 0.5, "color": "black"},
        parse_math=False,
    )
    ax_b.set_xlim(0.0, float(days_q4[-1]) + 3.0)
    ax_b.set_ylim(0.0, q4_tot[-1] * 1.15)
    ax_b.set_xticks([0, 30, 61, 91])
    ax_b.set_xticklabels(["Sep 1", "Oct 1", "Nov 1", "Dec 1"], fontsize=6.6)
    si_ticks(ax_b, "y")
    ax_b.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_b.spines["top"].set_visible(False)
    ax_b.spines["right"].set_visible(False)
    ax_b.set_xlabel(f"Sep 1 to Dec 11, 2026 ({days_sep} days)", fontsize=7.0)
    ax_b.set_ylabel("Cumulative .lean files", fontsize=7.2)
    ax_b.set_title("(b) Late-2026 cohort surge (98.6% non-core)", loc="left", fontsize=7.4, fontweight="bold", pad=4)

    # ------------------------------------------------------------------
    # (c) Formalized research papers by original publication year
    # ------------------------------------------------------------------
    pyears, pcounts = _load_annual_papers()
    ax_c.bar(pyears, pcounts, width=0.76, color=PALETTE["blue"], edgecolor="black", linewidth=0.35, zorder=3)
    ax_c.set_ylim(0, max(pcounts) * 1.18)
    ax_c.set_xticks([2005, 2010, 2015, 2020, 2026])
    si_ticks(ax_c, "y")
    ax_c.annotate(
        f"{int(pcounts[-1]):,}",
        xy=(pyears[-1], pcounts[-1]),
        xytext=(0, 3), textcoords="offset points",
        ha="center", va="bottom", fontsize=5.9, fontweight="bold", color=PALETTE["blue"],
    )
    ax_c.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_c.spines["top"].set_visible(False)
    ax_c.spines["right"].set_visible(False)
    ax_c.set_xlabel("Original source publication year", fontsize=7.0)
    ax_c.set_ylabel("Indexed papers", fontsize=7.2)
    ax_c.set_title("(c) Formalized papers by source publication year", loc="left", fontsize=7.4, fontweight="bold", pad=4)

    # ------------------------------------------------------------------
    # (d) Applied and cross-disciplinary domains beyond pure math
    # ------------------------------------------------------------------
    applied_specs = [
        ("computer-science-verification", "CS & Verification"),
        ("law-policy-compliance", "Law & Policy"),
        ("tensors-ml-gpu", "Tensors, ML & GPU"),
        ("theoretical-physics-quantum-gravity", "Theoretical Physics"),
        ("optimization-numerical", "Optimization & Num."),
        ("hardware-circuits-zk", "Hardware, HDL & ZK"),
        ("information-game-theory", "Info & Game Theory"),
        ("quantum-computation-info", "Quantum Info & QEC"),
    ]
    by_slug = {d["slug"]: d for d in tax["domains"]}
    d_labels = [lbl for _, lbl in applied_specs][::-1]
    d_vals = [by_slug[s]["formal_files"] for s, _ in applied_specs][::-1]
    d_repos = [by_slug[s]["repo_count"] for s, _ in applied_specs][::-1]
    y_d = np.arange(len(d_labels))
    bars = ax_d.barh(y_d, d_vals, height=0.66, color=PALETTE["green"], edgecolor="black", linewidth=0.35, zorder=3)
    for bar, val, nrep in zip(bars, d_vals, d_repos):
        txt = f"{val/1000:.1f}k ({nrep} repos)"
        ax_d.text(val + max(d_vals) * 0.02, bar.get_y() + bar.get_height() / 2, txt,
                  va="center", ha="left", fontsize=5.3, color="#222222")
    ax_d.set_yticks(y_d)
    ax_d.set_yticklabels(d_labels, fontsize=6.3)
    ax_d.set_xlim(0, max(d_vals) * 1.44)
    si_ticks(ax_d, "x")
    ax_d.grid(axis="x", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_d.spines["top"].set_visible(False)
    ax_d.spines["right"].set_visible(False)
    ax_d.tick_params(axis="y", length=0)
    ax_d.set_xlabel("Indexed formal source files", fontsize=7.0)
    tot_app = sum(d_vals)
    ax_d.set_title(f"(d) Applied & cross-disciplinary domains ({tot_app/1000:.0f}k files)",
                   loc="left", fontsize=7.4, fontweight="bold", pad=4)

    stem = FIGS_DIR / "fig_nmi_main1_ecosystem"
    save(fig, str(stem), formats=("pdf", "svg"), close=False)
    problems = _audit(fig)
    plt.close(fig)
    if problems:
        raise RuntimeError(f"Figure audit failed for {stem.name}: {problems}")

    # Guardrail check
    forbidden = [
        "fuzzy-null-cone", "MIT CBA Original", "graviton", "bmn3_su2",
        "cosmo_susy", "uv_completion", r"\bclm\b", "clm_bridge", "forgejo",
    ]
    txt = subprocess.check_output(["pdftotext", str(stem) + ".pdf", "-"], text=True)
    for pat in forbidden:
        assert not re.search(pat, txt, re.I), f"Guardrail hit in {stem}: {pat}"
    print(f"OK figure: {stem.name} (audit + guardrail clean)")


if __name__ == "__main__":
    main()
