"""Economic cost asymmetry (Binder 2026) and Lean 4 ecosystem scale (Dec 2026).

Regenerate: python paper/figs/fig_economics_lean_growth.py
"""

import json
import sys
from pathlib import Path

import matplotlib.ticker as mticker
import numpy as np

FIGS_DIR = Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
sys.path.insert(0, str(FIGS_DIR))

from orx_figstyle import BASELINE, PALETTE, TEXT, figure_grid, panel_labels, save, use_style


def _fmt_usd(val: float, _pos: int) -> str:
    if val >= 1e9:
        return f"${int(round(val / 1e9))}B"
    if val >= 1e6:
        return f"${int(round(val / 1e6))}M"
    if val >= 1e3:
        return f"${int(round(val / 1e3))}k"
    return f"${int(round(val))}"


def _fmt_count(val: float, _pos: int) -> str:
    if val >= 1e6:
        return f"{int(round(val / 1e6))}M"
    if val >= 1e3:
        return f"{int(round(val / 1e3))}k"
    return str(int(round(val)))


def main() -> None:
    use_style()
    summary = json.loads((ROOT_DIR / "api" / "summary.json").read_text(encoding="utf-8"))
    repos_doc = json.loads((ROOT_DIR / "api" / "repos.json").read_text(encoding="utf-8"))
    repos = {r["full_name"]: r for r in repos_doc["repositories"]}

    mathlib_files = int(repos["leanprover-community/mathlib4"]["formal_files"])
    tauceti_files = int(repos["TauCetiProject/TauCeti"]["formal_files"])
    paperlib_files = int(repos["google-deepmind/formal-papers"]["formal_files"])
    lefttosolve_files = int(repos["lefttosolve2/open-math-agents"]["formal_files"])
    openai_math_files = int(repos["openai/math"]["formal_files"])
    axiom_cfsg_files = int(repos["AxiomMath/CFSG"]["formal_files"])
    gigalean_lean4 = int(summary["lean4_total_files"])
    lean4_repos = int(summary["lean4_repositories"])

    fig, (ax_a, ax_b) = figure_grid(1, 2, width=TEXT, ratio=0.45)
    panel_labels([ax_a, ax_b])

    # Panel (a): Economic cost asymmetry (Binder 2026)
    rows_a = [
        ("AI solve (avg)", 110.0, PALETTE["green"], "$110"),
        ("Lean proof (avg)", 940.0, PALETTE["cyan"], "$940"),
        ("Human paper (avg)", 30_000.0, "#8C8C8C", "$30k"),
        ("AI total (excl. outliers)", 300_000.0, PALETTE["blue"], "$300k"),
        ("AI total (incl. outliers)", 7_000_000.0, PALETTE["orange"], "$7.0M"),
        ("Human equiv. (88 prob.)", 3_000_000_000.0, "#6E6E6E", "$1B-$3B"),
    ]
    y_a = np.arange(len(rows_a))
    labels_a = [r[0] for r in rows_a]
    x_min_a = 30.0

    for yi, (_lbl, val, col, tag) in enumerate(rows_a):
        if yi == len(rows_a) - 1:
            ax_a.plot([x_min_a, 1.0e9], [yi, yi], color=col, linewidth=1.4, zorder=2)
            ax_a.plot([1.0e9, 3.0e9], [yi, yi], color=col, linewidth=4.0, solid_capstyle="butt", zorder=3)
            ax_a.plot([1.0e9, 3.0e9], [yi, yi], "o", color=col, markersize=4.0, markeredgecolor="black", markeredgewidth=0.4, zorder=4)
            ax_a.text(
                3.0e9 * 1.9,
                yi,
                tag,
                va="center",
                ha="left",
                fontsize=5.6,
                fontweight="bold",
                color="#222222",
                parse_math=False,
            )
        else:
            ax_a.plot([x_min_a, val], [yi, yi], color=col, linewidth=1.6, zorder=2)
            ax_a.plot([val], [yi], "o", color=col, markersize=4.6, markeredgecolor="black", markeredgewidth=0.4, zorder=3)
            ax_a.text(
                val * 1.9,
                yi,
                tag,
                va="center",
                ha="left",
                fontsize=5.6,
                color="#222222",
                parse_math=False,
            )

    ax_a.axhline(2.5, color=BASELINE, linestyle=":", linewidth=0.8)
    ax_a.text(3.0e11, 2.65, "88 Top-300 total", fontsize=5.2, color="#4D4D4D", va="bottom", ha="right", parse_math=False)
    ax_a.text(3.0e11, 2.35, "Per typical problem", fontsize=5.2, color="#4D4D4D", va="top", ha="right", parse_math=False)

    ax_a.set_xscale("log")
    ax_a.set_xlim(x_min_a, 6.0e11)
    ax_a.set_ylim(-0.6, len(rows_a) - 0.35)
    ax_a.set_yticks(y_a, labels_a)
    ax_a.set_xticks([1e2, 1e4, 1e6, 1e8, 1e10])
    ax_a.xaxis.set_major_formatter(mticker.FuncFormatter(_fmt_usd))
    ax_a.xaxis.set_minor_formatter(mticker.NullFormatter())
    ax_a.set_xlabel("Compute or labor cost (USD, log)")
    ax_a.grid(axis="x")
    ax_a.grid(axis="y", visible=False)
    ax_a.tick_params(axis="y", length=0)

    # Panel (b): Lean 4 corpus & frontier repository scale (Dec 2026)
    rows_b = [
        ("mathlib4", mathlib_files, "#8C8C8C", f"{mathlib_files:,}"),
        ("TauCeti", tauceti_files, PALETTE["blue"], f"{tauceti_files:,}"),
        ("DeepMind PaperLib", paperlib_files, PALETTE["blue"], f"{paperlib_files:,}"),
        ("Left to Solve", lefttosolve_files, PALETTE["cyan"], f"{lefttosolve_files:,}"),
        ("OpenAI Math", openai_math_files, PALETTE["blue"], f"{openai_math_files:,}"),
        ("AxiomMath CFSG", axiom_cfsg_files, PALETTE["blue"], f"{axiom_cfsg_files:,}"),
        ("CBA GigaLean", gigalean_lean4, PALETTE["green"], f"{gigalean_lean4:,}\n({lean4_repos} repos)"),
    ]
    y_b = np.arange(len(rows_b))
    labels_b = [r[0] for r in rows_b]
    x_min_b = 3_000.0

    for yi, (_lbl, val, col, tag) in enumerate(rows_b):
        ax_b.plot([x_min_b, val], [yi, yi], color=col, linewidth=1.6, zorder=2)
        ax_b.plot([val], [yi], "o", color=col, markersize=4.6, markeredgecolor="black", markeredgewidth=0.4, zorder=3)
        weight = "bold" if yi == len(rows_b) - 1 else "normal"
        ax_b.text(
            val * 1.48,
            yi,
            tag,
            va="center",
            ha="left",
            fontsize=5.4,
            fontweight=weight,
            color="#222222",
            parse_math=False,
        )

    ax_b.set_xscale("log")
    ax_b.set_xlim(x_min_b, 8.0e7)
    ax_b.set_ylim(-0.6, len(rows_b) - 0.3)
    ax_b.set_yticks(y_b, labels_b)
    ax_b.set_xticks([1e4, 1e5, 1e6])
    ax_b.xaxis.set_major_formatter(mticker.FuncFormatter(_fmt_count))
    ax_b.xaxis.set_minor_formatter(mticker.NullFormatter())
    ax_b.set_xlabel("Lean 4 modules / proofs (log)")
    ax_b.grid(axis="x")
    ax_b.grid(axis="y", visible=False)
    ax_b.tick_params(axis="y", length=0)

    save(fig, str(FIGS_DIR / "fig_economics_lean_growth"))


if __name__ == "__main__":
    main()
