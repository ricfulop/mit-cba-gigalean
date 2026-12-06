"""Annual formalized paper surge (2004-2026). Regenerate: python paper/figs/fig3_papers_timeline.py"""

import json
import sys
from pathlib import Path

import numpy as np

FIGS_DIR = Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
sys.path.insert(0, str(FIGS_DIR))

from orx_figstyle import MUTED, PALETTE, TEXT, figure_grid, panel_labels, save, si_ticks, use_style


def main() -> None:
    use_style()
    bench = json.loads((ROOT_DIR / "paper" / "benchmark_results.json").read_text(encoding="utf-8"))
    series = [row for row in bench["annual_formal_papers"] if row["year"] >= 2004]
    years = np.array([r["year"] for r in series])
    papers = np.array([r["papers"] for r in series])
    files = np.array([r["formal_files"] for r in series])

    fig, (ax_a, ax_b) = figure_grid(1, 2, width=TEXT, ratio=0.38)
    panel_labels([ax_a, ax_b])

    bar_colors = [PALETTE["blue"] if y >= 2021 else MUTED for y in years]

    # Panel (a): Distinct formalized papers per year
    ax_a.bar(years, papers, width=0.76, color=bar_colors, edgecolor="black", linewidth=0.35)
    ax_a.set_ylim(0, max(papers) * 1.16)
    ax_a.set_ylabel("Formalized papers")
    ax_a.set_xlabel("Source publication year")
    ax_a.set_xticks([2005, 2010, 2015, 2020, 2026])
    si_ticks(ax_a, "y")
    ax_a.annotate(
        f"{papers[-1]:,}",
        xy=(years[-1], papers[-1]),
        xytext=(0, 3),
        textcoords="offset points",
        ha="center",
        va="bottom",
        fontsize=6,
        color=PALETTE["blue"],
        fontweight="bold",
    )
    y21_idx = int(np.where(years == 2021)[0][0])
    ax_a.annotate(
        f"2021:\n{papers[y21_idx]:,}",
        xy=(2021, papers[y21_idx]),
        xytext=(-14, 10),
        textcoords="offset points",
        ha="center",
        va="bottom",
        fontsize=5.5,
        arrowprops={"arrowstyle": "-", "linewidth": 0.5, "color": "black"},
    )

    # Panel (b): Total .lean modules per year
    ax_b.bar(years, files, width=0.76, color=bar_colors, edgecolor="black", linewidth=0.35)
    ax_b.set_ylim(0, max(files) * 1.16)
    ax_b.set_ylabel("Indexed .lean modules")
    ax_b.set_xlabel("Source publication year")
    ax_b.set_xticks([2005, 2010, 2015, 2020, 2026])
    si_ticks(ax_b, "y")
    ax_b.annotate(
        f"{files[-1]/1000:.1f}k",
        xy=(years[-1], files[-1]),
        xytext=(0, 3),
        textcoords="offset points",
        ha="center",
        va="bottom",
        fontsize=6,
        color=PALETTE["blue"],
        fontweight="bold",
    )

    save(fig, str(FIGS_DIR / "fig3_papers_timeline"))


if __name__ == "__main__":
    main()
