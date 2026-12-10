"""Empirical Lean 4 commit-tree growth (2022-2026) and Q4 2026 phase transition.

Regenerate: python paper/figs/fig_lean4_phase_transition.py
"""

from datetime import date
import json
import sys
from pathlib import Path

import matplotlib.ticker as mticker
import numpy as np

FIGS_DIR = Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
sys.path.insert(0, str(FIGS_DIR))

from orx_figstyle import BASELINE, PALETTE, TEXT, figure_grid, panel_labels, save, si_ticks, use_style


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


def main() -> None:
    use_style()
    snap_path = ROOT_DIR / "paper" / "snapshot_20261208" / "growth_timeline.json"
    gt_path = snap_path if snap_path.is_file() else (ROOT_DIR / "api" / "growth_timeline.json")
    gt = json.loads(gt_path.read_text(encoding="utf-8"))
    pts = _merge_timeline(gt)
    sm = gt["summary_metrics"]

    d0 = date(2022, 1, 1)
    d_split = date(2026, 1, 1)
    d_q4 = date(2026, 9, 1)

    dates = [date.fromisoformat(p["date"]) for p in pts]
    years = np.array([2022.0 + (d - d0).days / 365.25 for d in dates])
    totals = np.array([float(p["total_files"]) for p in pts])
    cores = np.array([float(p["core"]) for p in pts])

    y_split = 2022.0 + (d_split - d0).days / 365.25
    y_q4 = 2022.0 + (d_q4 - d0).days / 365.25
    y_end = float(years[-1])

    # Pre-2026 organic exponential baseline passing through (2022-01-01, 4467) and (2026-01-01, 52577)
    v_2022 = float(totals[0])
    idx_2026 = dates.index(d_split)
    v_2026 = float(totals[idx_2026])
    k_rate = np.log(v_2026 / v_2022) / (y_split - 2022.0)

    t_pre = np.linspace(2022.0, y_split, 80)
    t_post = np.linspace(y_split, y_end, 40)
    b_pre = v_2022 * np.exp(k_rate * (t_pre - 2022.0))
    b_post = v_2022 * np.exp(k_rate * (t_post - 2022.0))

    fig, (ax_a, ax_b) = figure_grid(1, 2, width=TEXT, ratio=0.45)
    panel_labels([ax_a, ax_b])

    # Panel (a): Full 2022-2026 semi-log trajectory vs pre-2026 organic baseline
    ax_a.axvspan(y_q4, y_end, color=PALETTE["orange"], alpha=0.12, linewidth=0, zorder=0)
    ax_a.plot(t_pre, b_pre, color=BASELINE, linewidth=1.2, zorder=2)
    ax_a.plot(t_post, b_post, color=BASELINE, linestyle="--", linewidth=1.2, zorder=2)

    ax_a.plot(years, cores, color="#555555", linewidth=1.3, zorder=3)
    ax_a.plot(years, totals, color=PALETTE["blue"], linewidth=1.8, zorder=4)

    ax_a.plot([y_end], [totals[-1]], "o", color=PALETTE["blue"], markersize=4.4, markeredgecolor="black", markeredgewidth=0.4, zorder=5)
    ax_a.plot([y_end], [cores[-1]], "o", color="#555555", markersize=3.8, markeredgecolor="black", markeredgewidth=0.4, zorder=5)

    cagr_pct = float(sm["cagr_2022_to_2026_jan_pct"])
    q4_dbl = float(sm["q4_2026_doubling_time_days"])
    ax_a.annotate(
        f"{cagr_pct:.1f}% CAGR\n(410d doubling)",
        xy=(2024.3, v_2022 * np.exp(k_rate * (2024.3 - 2022.0))),
        xytext=(2022.25, 2.2e5),
        fontsize=5.4,
        color="#4D4D4D",
        va="bottom",
        ha="left",
        arrowprops={"arrowstyle": "-", "linewidth": 0.5, "color": BASELINE},
        parse_math=False,
    )
    ax_a.annotate(
        f"2.09M ({totals[-1] / b_post[-1]:.1f}x\nvs. baseline)",
        xy=(y_end, totals[-1]),
        xytext=(2025.85, 2.9e6),
        fontsize=5.4,
        fontweight="bold",
        color="#111111",
        va="top",
        ha="right",
        arrowprops={"arrowstyle": "-", "linewidth": 0.5, "color": "black"},
        parse_math=False,
    )
    ax_a.annotate(
        f"Core: {cores[-1]/1000:.0f}k (1.9%)",
        xy=(y_end, cores[-1]),
        xytext=(2026.75, 5.2e3),
        fontsize=5.3,
        color="#444444",
        va="top",
        ha="right",
        arrowprops={"arrowstyle": "-", "linewidth": 0.45, "color": "#555555"},
        parse_math=False,
    )
    ax_a.text(
        2026.45,
        4.6e5,
        f"Sep-Dec:\n{q4_dbl:.1f}d\ndbl.",
        fontsize=5.2,
        color=PALETTE["red"],
        va="center",
        ha="right",
        parse_math=False,
    )

    ax_a.set_yscale("log")
    ax_a.set_xlim(2021.85, 2027.25)
    ax_a.set_ylim(1.8e3, 4.8e6)
    ax_a.set_xticks([2022, 2023, 2024, 2025, 2026])
    ax_a.set_yticks([1e4, 1e5, 1e6])
    ax_a.yaxis.set_major_formatter(mticker.FuncFormatter(_fmt_log_count))
    ax_a.yaxis.set_minor_formatter(mticker.NullFormatter())
    ax_a.set_xlabel("Year")
    ax_a.set_ylabel("Cumulative .lean files (log)")

    # Panel (b): Q4 2026 phase-transition stacked cohort surge (Sep 1 -> Dec 8, 98 days)
    q4_pts = [p for p in pts if p["date"] >= "2026-09-01"]
    days_q4 = np.array([(date.fromisoformat(p["date"]) - d_q4).days for p in q4_pts], dtype=float)
    q4_core = np.array([float(p["core"]) for p in q4_pts])
    q4_comm = np.array([float(p["community"]) for p in q4_pts])
    q4_front = np.array([float(p["frontier"]) for p in q4_pts])
    q4_papers = np.array([float(p["papers"]) for p in q4_pts])
    q4_tot = q4_core + q4_comm + q4_front + q4_papers

    shares = sm["cohort_shares_pct"]
    polys = ax_b.stackplot(
        days_q4,
        q4_core,
        q4_comm,
        q4_front,
        q4_papers,
        labels=[
            f"Core ({shares['core']:.1f}%)",
            f"Community ({shares['community']:.1f}%)",
            f"Frontier & Agents ({shares['frontier']:.1f}%)",
            f"Formal Papers ({shares['papers']:.1f}%)",
        ],
        colors=["#8C8C8C", PALETTE["cyan"], PALETTE["blue"], PALETTE["orange"]],
        alpha=0.90,
        edgecolor="black",
        linewidth=0.35,
    )
    ax_b.plot([days_q4[-1]], [q4_tot[-1]], "o", color="black", markersize=3.5, zorder=5)

    handles, labels = ax_b.get_legend_handles_labels()
    ax_b.legend(
        handles[::-1],
        labels[::-1],
        loc="upper left",
        frameon=True,
        framealpha=0.95,
        edgecolor="black",
        fontsize=5.2,
    )

    ax_b.annotate(
        "",
        xy=(days_q4[-1], q4_tot[-1]),
        xytext=(64, 1.48e6),
        arrowprops={"arrowstyle": "-", "linewidth": 0.5, "color": "black"},
    )
    ax_b.text(
        76,
        1.30e6,
        "2.09M (Dec 8)\n+1.93M in 98d (+19.7k/d)",
        fontsize=5.2,
        color="#222222",
        va="center",
        ha="right",
        parse_math=False,
    )

    ax_b.set_xlim(0.0, float(days_q4[-1]) + 3.0)
    ax_b.set_ylim(0.0, 2.38e6)
    ax_b.set_xticks([0, 30, 61, 91])
    ax_b.set_xticklabels(["Sep 1", "Oct 1", "Nov 1", "Dec 1"])
    si_ticks(ax_b, "y")
    ax_b.set_xlabel("Sep 1 to Dec 8, 2026 (98 days)")
    ax_b.set_ylabel("Cumulative .lean files")

    save(fig, str(FIGS_DIR / "fig_lean4_phase_transition"))


if __name__ == "__main__":
    main()
