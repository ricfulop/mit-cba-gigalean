"""2026 mathematical discovery inflection and verification split (Binder 2026).

Regenerate: python paper/figs/fig0_mathocalypse_surge.py
"""

import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

FIGS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(FIGS_DIR))

from orx_figstyle import BASELINE, PALETTE, TEXT, figure_grid, panel_labels, save, use_style


def main() -> None:
    use_style()
    data = json.loads((FIGS_DIR / "mathocalypse_rankings_2026.json").read_text(encoding="utf-8"))
    probs = data["problems"]
    top = data["top"]
    y0, y1 = data["years"]
    years = np.arange(y0, y1 + 1)

    top100_human = np.zeros_like(years)
    top100_ai = np.zeros_like(years)
    top300_all = np.zeros_like(years)
    levels_2026: Counter[str] = Counter()

    for idx, y in enumerate(years):
        row = top[str(y)]
        for r_idx, (pid, _score) in enumerate(row):
            p = probs[pid]
            ev = p.get("resolved") or p.get("claim")
            if ev != y:
                continue
            if r_idx < 100:
                if p.get("by") == "human":
                    top100_human[idx] += 1
                else:
                    top100_ai[idx] += 1
            if r_idx < 300:
                top300_all[idx] += 1
                if y == 2026:
                    levels_2026[p.get("level", "claim")] += 1

    cum_top300 = np.cumsum(top300_all)

    fig, (ax_a, ax_b) = figure_grid(1, 2, width=TEXT, ratio=0.42)
    panel_labels([ax_a, ax_b])

    # Panel (a): Annual Top-100 resolutions (1975-2026)
    ax_a.bar(
        years,
        top100_human,
        width=0.78,
        color="#A6A6A6",
        edgecolor="black",
        linewidth=0.3,
        label="Human only",
        zorder=2,
    )
    ax_a.bar(
        years,
        top100_ai,
        bottom=top100_human,
        width=0.78,
        color=PALETTE["blue"],
        edgecolor="black",
        linewidth=0.3,
        label="AI / Human+AI",
        zorder=3,
    )
    ax_a.axhline(4, color=BASELINE, linestyle="--", linewidth=0.8, zorder=1)
    ax_a.text(
        1975.5,
        5.1,
        "Prior record: 4/yr (1984, 2008)",
        fontsize=5.5,
        color="#4D4D4D",
        va="bottom",
        ha="left",
        backgroundcolor="white",
        parse_math=False,
    )
    ax_a.annotate(
        "32 reported in 2026\n(12 unverified; >31 in 1992-2025)",
        xy=(2025.5, 32),
        xytext=(2001.5, 29.0),
        fontsize=5.5,
        fontweight="bold",
        color=PALETTE["blue"],
        ha="center",
        va="center",
        backgroundcolor="white",
        parse_math=False,
        arrowprops={"arrowstyle": "->", "linewidth": 0.6, "color": PALETTE["blue"]},
    )
    ax_a.set_xlim(1974, 2027.8)
    ax_a.set_ylim(0, 38)
    ax_a.set_xticks([1975, 1985, 1995, 2005, 2015, 2026])
    ax_a.set_xlabel("Year")
    ax_a.set_ylabel("Reported top-100 / yr")
    ax_a.legend(loc="upper left", fontsize=6.0, frameon=True, framealpha=0.95, edgecolor="none")

    # Panel (b): Cumulative Top-300 resolutions and 2026 verification split
    ax_b.step(
        years[:-1],
        cum_top300[:-1],
        where="post",
        color="#555555",
        linewidth=1.5,
        label="1975-2025 (177)",
        zorder=2,
    )

    base_2025 = int(cum_top300[-2])
    n_settled = int(levels_2026["settled"])
    n_lean = int(levels_2026["lean"])
    n_claim = int(levels_2026["claim"])

    bar_x = 2026.0
    bar_w = 1.9
    ax_b.bar(
        bar_x,
        n_settled,
        bottom=base_2025,
        width=bar_w,
        color=PALETTE["green"],
        edgecolor="black",
        linewidth=0.35,
        label=f"2026 accepted ({n_settled})",
        zorder=3,
    )
    ax_b.bar(
        bar_x,
        n_lean,
        bottom=base_2025 + n_settled,
        width=bar_w,
        color=PALETTE["blue"],
        edgecolor="black",
        linewidth=0.35,
        label=f"2026 Lean-checked ({n_lean})",
        zorder=3,
    )
    ax_b.bar(
        bar_x,
        n_claim,
        bottom=base_2025 + n_settled + n_lean,
        width=bar_w,
        color=PALETTE["orange"],
        edgecolor="black",
        linewidth=0.35,
        label=f"2026 unverified ({n_claim})",
        zorder=3,
    )

    ax_b.annotate(
        "+95 reported (88 AI/centaur)\n42 unverified claims",
        xy=(2024.8, 224),
        xytext=(1998.5, 206),
        fontsize=5.5,
        fontweight="bold",
        color="#222222",
        ha="center",
        va="center",
        backgroundcolor="white",
        parse_math=False,
        arrowprops={"arrowstyle": "->", "linewidth": 0.6, "color": "#444444"},
    )
    ax_b.set_xlim(1974, 2028.2)
    ax_b.set_ylim(0, 315)
    ax_b.set_xticks([1975, 1985, 1995, 2005, 2015, 2026])
    ax_b.set_xlabel("Year")
    ax_b.set_ylabel("Cumulative reported Top-300")
    ax_b.legend(loc="upper left", fontsize=5.8, frameon=True, framealpha=0.95, edgecolor="none")

    save(fig, str(FIGS_DIR / "fig0_mathocalypse_surge"))


if __name__ == "__main__":
    main()
