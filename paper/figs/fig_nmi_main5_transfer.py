#!/usr/bin/env python3
"""Generate Main Fig. 5: Multi-hop persistence, prerequisite union coverage, and 3x3 cross-model transfer.

Panels:
  (a) Pooled four-hop proof chain pass rates (C_cold, D_cold, E_VBM; n = 60/hop).
  (b) Prerequisite coverage across 200 stripped prerequisites (All 3 overlap 64.5% vs. Union 94.0%,
      and 18/22 [81.8%] newly solved cross-model capstones receiving a donor-unique prerequisite).
  (c) Depth-4 Hop-4 3x3 cross-model transfer matrix (n = 20/cell).
  (d) Eight-wave (K = 8) 3x3 cross-model transfer matrix (n = 25/cell).
"""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

import matplotlib.patches as patches
import matplotlib.pyplot as plt
import numpy as np

FIGS_DIR = pathlib.Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
SNAP08 = ROOT_DIR / "paper" / "snapshot_20261208"
SNAP11 = ROOT_DIR / "paper" / "snapshot_20261211"

sys.path.insert(0, str(FIGS_DIR))
from orx_figstyle import BASELINE, MUTED, PALETTE, WIDE, _audit, save, use_style  # noqa: E402

MODELS = ("opus", "gpt62", "neon")
MODEL_SHORT = {
    "opus": "Opus",
    "gpt62": "Sol",
    "neon": "Neon",
}


def _draw_heatmap(
    ax: plt.Axes,
    matrix: dict[str, Any],
    *,
    delta_key: str,
    pass_key: str,
    denom: int,
    ylabel: str,
) -> Any:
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
                rect = patches.Rectangle(
                    (ci - 0.48, ri - 0.48), 0.96, 0.96,
                    fill=False, edgecolor="#111111", linewidth=1.7, zorder=5,
                )
                ax.add_patch(rect)
            else:
                delta = float(cell.get(delta_key, 0.0))
                sub = f"{passes}/{denom} ({delta:+.0f}pp)"
            ax.text(ci, ri - 0.12, f"{val:.0f}%", ha="center", va="center",
                    color=txt_col, fontsize=7.6, fontweight="bold")
            ax.text(ci, ri + 0.21, sub, ha="center", va="center",
                    color=txt_col, fontsize=5.5)

    ticks = np.arange(3)
    short = [MODEL_SHORT[m] for m in MODELS]
    ax.set_xticks(ticks)
    ax.set_xticklabels(short, fontsize=7.0)
    ax.set_yticks(ticks)
    ax.set_yticklabels(short, fontsize=7.0)
    ax.set_xlabel("Recipient model", fontsize=7.2)
    ax.set_ylabel(ylabel, fontsize=7.2)
    ax.grid(False)
    for sp in ax.spines.values():
        sp.set_visible(True)
        sp.set_linewidth(0.7)
    return im


def main() -> None:
    use_style()
    summary = json.loads((SNAP08 / "spark_v3_campaign_summary.json").read_text(encoding="utf-8"))
    tier1 = json.loads((SNAP11 / "tier1_stats_and_amortization.json").read_text(encoding="utf-8"))

    accum = summary["accumulation"]
    d4_curve = tier1["depth4_pooled_curve_cl_ci"]
    d4_mat = accum["depth4_transfer_matrix"]
    sc_mat = accum["scaling_transfer_matrix"]

    fig = plt.figure(figsize=(WIDE, 4.95), constrained_layout=True)
    gs = fig.add_gridspec(2, 2, height_ratios=[0.95, 1.05], width_ratios=[1.05, 1.0])
    ax_a = fig.add_subplot(gs[0, 0])
    ax_b = fig.add_subplot(gs[0, 1])
    ax_c = fig.add_subplot(gs[1, 0])
    ax_d = fig.add_subplot(gs[1, 1])

    # ------------------------------------------------------------------
    # (a) Four-hop proof chains (n = 60/hop)
    # ------------------------------------------------------------------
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

    ax_a.text(4.12, d4_curve["E_vbm"]["hop_4"]["pct"], "66.7%", fontsize=6.4, fontweight="bold", color=PALETTE["blue"], va="center", ha="left")
    ax_a.text(4.12, d4_curve["D_cold"]["hop_4"]["pct"] + 2.8, "50.0%", fontsize=5.8, color=PALETTE["orange"], va="center", ha="left")
    ax_a.text(4.12, d4_curve["C_cold"]["hop_4"]["pct"] - 3.6, "48.3%", fontsize=5.8, color=BASELINE, va="center", ha="left")
    ax_a.text(
        0.82, 8.0,
        "Full 4-hop chain:\n60.0% vs. 38.3%\n(Holm p = 0.039)",
        fontsize=5.7, color="#222222", va="bottom", ha="left",
        bbox={"boxstyle": "round,pad=0.28", "facecolor": "#F7F9FB", "edgecolor": "#CCCCCC", "linewidth": 0.6},
    )
    ax_a.set_xticks(hops)
    ax_a.set_xticklabels([f"H{h}" for h in hops], fontsize=7.0)
    ax_a.set_xlim(0.7, 4.75)
    ax_a.set_ylim(0, 118)
    ax_a.set_yticks([0, 20, 40, 60, 80, 100])
    ax_a.grid(axis="y", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_a.spines["top"].set_visible(False)
    ax_a.spines["right"].set_visible(False)
    ax_a.set_xlabel("Proof chain hop", fontsize=7.0)
    ax_a.set_ylabel("Kernel pass rate (%)", fontsize=7.2)
    ax_a.set_title("(a) Four-hop chains (n = 60/hop)", loc="left", fontsize=7.4, fontweight="bold", pad=4)
    ax_a.legend(loc="upper right", ncol=1, frameon=True, framealpha=0.92, edgecolor="#DDDDDD", fontsize=5.6, handlelength=1.2)

    # ------------------------------------------------------------------
    # (b) Prerequisite union coverage across 200 stripped prerequisites
    # Verified directly from spark_v3_scaling_{opus,gpt62,neon}/waves_results.jsonl
    # ------------------------------------------------------------------
    labels_b = ["All 3 overlap", "GPT-6.2-Sol", "Opus 5.5", "Gemini 4 Neon", "3-Model Union"]
    counts_b = [129, 149, 173, 174, 188]
    pcts_b = [100.0 * c / 200.0 for c in counts_b]
    cols_b = ["#8C8C8C", PALETTE["orange"], PALETTE["blue"], "#4FA8D5", PALETTE["green"]]
    yb = np.arange(len(labels_b))

    ax_b.barh(yb, pcts_b, height=0.60, color=cols_b, edgecolor="#222222", linewidth=0.45, zorder=3)
    for y_i, pct, cnt in zip(yb, pcts_b, counts_b):
        fw = "bold" if y_i == 4 else "normal"
        ax_b.text(pct + 1.8, y_i, f"{pct:.1f}% ({cnt})", va="center", ha="left",
                  fontsize=5.8, fontweight=fw, color="#111111")

    ax_b.text(
        3.0, -0.78,
        "18/22 (81.8%) newly solved cross-model capstones\nreceived a donor-unique prerequisite",
        fontsize=5.5, color="#111111", va="top", ha="left",
        bbox={"boxstyle": "round,pad=0.28", "facecolor": "#EEF6F2", "edgecolor": PALETTE["green"], "linewidth": 0.65},
    )
    ax_b.set_yticks(yb)
    ax_b.set_yticklabels(labels_b, fontsize=6.5)
    ax_b.set_xlim(0, 124)
    ax_b.set_ylim(-1.65, 4.65)
    ax_b.set_xticks([0, 25, 50, 75, 100])
    ax_b.grid(axis="x", color="#E6E6E6", linewidth=0.5, zorder=0)
    ax_b.spines["top"].set_visible(False)
    ax_b.spines["right"].set_visible(False)
    ax_b.set_xlabel("Stripped prerequisites solved (%, n = 200)", fontsize=7.0)
    ax_b.set_title("(b) Complementary prerequisite coverage", loc="left", fontsize=7.4, fontweight="bold", pad=4)

    # ------------------------------------------------------------------
    # (c) Depth-4 Hop-4 3x3 transfer & (d) Eight-wave (K = 8) 3x3 transfer
    # ------------------------------------------------------------------
    _draw_heatmap(ax_c, d4_mat, delta_key="delta_vs_recip_d_cold_pp", pass_key="hop4_pass_rate", denom=20, ylabel="Donor model")
    ax_c.set_title("(c) Depth-4 Hop-4 transfer (n = 20)", loc="left", fontsize=7.4, fontweight="bold", pad=4)

    im = _draw_heatmap(ax_d, sc_mat, delta_key="delta_vs_recip_d_index_k8_pp", pass_key="pass_rate_k8", denom=25, ylabel="Donor (K = 8)")
    ax_d.set_title("(d) Eight-wave transfer (n = 25)", loc="left", fontsize=7.4, fontweight="bold", pad=4)

    cbar = fig.colorbar(im, ax=[ax_c, ax_d], shrink=0.90, pad=0.025)
    cbar.set_label("Transfer pass rate (%)", fontsize=7.0)
    cbar.ax.tick_params(labelsize=6.4)

    out_base = FIGS_DIR / "fig_nmi_main5_transfer"
    save(fig, out_base)
    plt.close(fig)
    print(f"Wrote {out_base}.pdf and {out_base}.svg")


if __name__ == "__main__":
    main()
