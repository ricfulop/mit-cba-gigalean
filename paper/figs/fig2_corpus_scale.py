"""Domain distribution and storage footprint comparison. Regenerate: python paper/figs/fig2_corpus_scale.py"""

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

FIGS_DIR = Path(__file__).resolve().parent
ROOT_DIR = FIGS_DIR.parent.parent
sys.path.insert(0, str(FIGS_DIR))

from orx_figstyle import MUTED, PALETTE, TEXT, figure_grid, panel_labels, save, si_ticks, use_style

SHORT_DOMAIN_LABELS = {
    "formalized-papers-general": "Papers (repo-prior)",
    "tactics-meta-infrastructure": "Tactics & Meta",
    "algebra": "Algebra & Rings",
    "algebraic-geometry": "Algebraic Geometry",
    "number-theory": "Number Theory",
    "open-conjectures": "Open Conjectures",
    "combinatorics": "Combinatorics",
    "analysis": "Analysis & PDEs",
    "law-policy-compliance": "Law & Policy",
    "tensors-ml-gpu": "Tensors, ML & GPU",
    "linear-representation": "Linear & Rep. Theory",
    "geometry-topology": "Geometry & Topology",
    "computer-science-verification": "CS & Verification",
    "probability-statistics": "Probability & Stats",
    "theoretical-physics-quantum-gravity": "Physics & Q. Gravity",
    "optimization-numerical": "Optimization & Num.",
    "category-theory": "Category Theory",
    "measure-dynamics": "Measure & Dynamics",
    "hardware-circuits-zk": "Hardware, HDL & ZK",
    "information-game-theory": "Info & Game Theory",
    "isabelle-afp": "Isabelle AFP",
    "logic-foundations": "Logic & Foundations",
    "quantum-computation-info": "Quantum Info & QEC",
    "ai-provers-benchmarks": "AI Provers & Bench.",
    "rocq-mathcomp": "Rocq MathComp",
    "metamath-foundations": "Metamath",
}


def main() -> None:
    use_style()
    snap_11 = ROOT_DIR / "paper" / "snapshot_20261211"
    snap_08 = ROOT_DIR / "paper" / "snapshot_20261208"
    snap_dir = snap_11 if (snap_11 / "manifest.json").is_file() else snap_08
    tax_path = snap_dir / "taxonomy.json" if (snap_dir / "taxonomy.json").is_file() else (ROOT_DIR / "api" / "taxonomy.json")
    sum_path = snap_dir / "summary.json" if (snap_dir / "summary.json").is_file() else (ROOT_DIR / "api" / "summary.json")
    man_path = snap_dir / "manifest.json"
    tax = json.loads(tax_path.read_text(encoding="utf-8"))
    summary = json.loads(sum_path.read_text(encoding="utf-8"))
    manifest = json.loads(man_path.read_text(encoding="utf-8")) if man_path.is_file() else {}
    bench = json.loads((ROOT_DIR / "paper" / "benchmark_results.json").read_text(encoding="utf-8"))

    domains = tax["domains"]
    top_n = domains[:9]
    other_cnt = sum(d["formal_files"] for d in domains[9:])
    labels_a = [SHORT_DOMAIN_LABELS.get(d["slug"], d["slug"]) for d in top_n] + [f"Other ({len(domains)-9} domains)"]
    counts_a = [d["formal_files"] for d in top_n] + [other_cnt]
    colors_a = [
        MUTED if d["slug"] == "formalized-papers-general" else PALETTE["blue"]
        for d in top_n
    ] + [PALETTE["cyan"]]

    # Reverse for descending top-to-bottom display
    labels_a = labels_a[::-1]
    counts_a = counts_a[::-1]
    colors_a = colors_a[::-1]

    fig, (ax_a, ax_b) = figure_grid(1, 2, width=TEXT, ratio=0.52)
    panel_labels([ax_a, ax_b])

    # Panel (a): Domain counts separating namespace/keyword assignment from repo-prior fallback
    y_a = np.arange(len(labels_a))
    bars = ax_a.barh(
        y_a,
        counts_a,
        height=0.66,
        color=colors_a,
        edgecolor="black",
        linewidth=0.4,
    )
    ax_a.set_yticks(y_a, labels_a)
    ax_a.set_xlim(0, max(counts_a) * 1.26)
    si_ticks(ax_a, "x")
    ax_a.set_xlabel("Indexed formal source files")
    ax_a.grid(axis="x")
    ax_a.grid(axis="y", visible=False)
    ax_a.tick_params(axis="y", length=0)
    for bar, val in zip(bars, counts_a):
        txt = f"{val/1000:.1f}k" if val >= 1000 else str(val)
        ax_a.text(
            val + max(counts_a) * 0.02,
            bar.get_y() + bar.get_height() / 2,
            txt,
            va="center",
            ha="left",
            fontsize=5.4,
        )

    # Panel (b): Storage footprint across 8 distinct artifacts (log scale in MiB)
    st = bench["storage"]
    mib = 1024.0 * 1024.0
    is_dec11 = snap_dir == snap_11
    idx_gz_bytes = manifest.get("index_gz_bytes", st["index_gz_bytes"])
    decl_shards_bytes = manifest.get("portable_decl_shards_bytes", 79813304)
    repo_disk_bytes = manifest.get("megarepo_disk_bytes", st["megarepo_disk_bytes"])
    fts_bytes = manifest.get("sqlite_fts5_bytes") or st["sqlite_fts5_bytes"]
    ts_p_bytes = manifest.get("portable_decl_sqlite_bytes") or bench["type_search"]["decls_sqlite_bytes"]
    ts_f_bytes = manifest.get("dec8_full_decl_sqlite_bytes") or bench["type_search_full"]["decls_sqlite_bytes"]
    up_l4_bytes = manifest.get("upstream_lean4_bytes", st["upstream_lean4_bytes"])
    up_all_bytes = manifest.get("upstream_all_bytes", st["upstream_all_bytes"])
    full_label = "Full decl. DB (Dec 8)" if is_dec11 else "Full decl. DB (454)"
    items_b = [
        ("File metadata index", idx_gz_bytes / mib, PALETTE["blue"]),
        ("Portable decl. shards", decl_shards_bytes / mib, PALETTE["blue"]),
        ("Full repo checkout", repo_disk_bytes / mib, PALETTE["blue"]),
        ("File FTS5 SQLite DB", fts_bytes / mib, PALETTE["cyan"]),
        ("Portable decl. DB (31)", ts_p_bytes / mib, PALETTE["cyan"]),
        (full_label, ts_f_bytes / mib, PALETTE["orange"]),
        (f"Lean 4 Git ({summary['lean4_repositories']:,} repos)", up_l4_bytes / mib, MUTED),
        (f"All upstream Git ({summary['total_repositories']:,})", up_all_bytes / mib, MUTED),
    ]
    labels_b = [it[0] for it in items_b][::-1]
    vals_b = [it[1] for it in items_b][::-1]
    cols_b = [it[2] for it in items_b][::-1]
    y_b = np.arange(len(labels_b))

    for yi, v, col in zip(y_b, vals_b, cols_b):
        ax_b.plot([1.0, v], [yi, yi], color=col if col != MUTED else "#7F7F7F", linewidth=1.6, zorder=2)
        ax_b.plot([v], [yi], "o", color=col if col != MUTED else "#4D4D4D", markersize=4.8, markeredgecolor="black", markeredgewidth=0.4, zorder=3)
        lbl = f"{v/1024:.2f} GiB" if v >= 1024.0 else f"{v:.1f} MiB" if v >= 100.0 else f"{v:.2f} MiB"
        ax_b.annotate(lbl, xy=(v, yi), xytext=(5, 0), textcoords="offset points", va="center", ha="left", fontsize=5.3)

    ax_b.set_xscale("log")
    ax_b.set_xlim(1.0, max(vals_b) * 26.0)
    ax_b.set_yticks(y_b, labels_b)
    ax_b.set_xlabel("Storage footprint (MiB, log scale)")
    ax_b.grid(axis="x")
    ax_b.grid(axis="y", visible=False)
    ax_b.tick_params(axis="y", length=0)

    save(fig, str(FIGS_DIR / "fig2_corpus_scale"))


if __name__ == "__main__":
    main()
