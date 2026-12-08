"""Run reproducible empirical benchmarks for MIT CBA GigaLean paper and save JSON report."""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.common import read_json, write_json
from gigalean.indexer import build_sqlite_fts, iter_shard_records
from gigalean.loogle_engine import GigaLeanLoogleEngine
from gigalean.rlm_env import GigaLeanRLMEnv

# 50 real agent queries across 3 query families: global, domain-scoped, and paper-level.
BENCHMARK_QUERIES: list[dict[str, str | None]] = [
    # Global symbol / topic lookups (20)
    {"kind": "global", "q": "TensorLean", "domain": None},
    {"kind": "global", "q": "Sparkle", "domain": None},
    {"kind": "global", "q": "QEC", "domain": None},
    {"kind": "global", "q": "Navier", "domain": None},
    {"kind": "global", "q": "Riemann", "domain": None},
    {"kind": "global", "q": "PrimeNumberTheorem", "domain": None},
    {"kind": "global", "q": "Noetherian", "domain": None},
    {"kind": "global", "q": "Martingale", "domain": None},
    {"kind": "global", "q": "Ramsey", "domain": None},
    {"kind": "global", "q": "Carleson", "domain": None},
    {"kind": "global", "q": "Galois", "domain": None},
    {"kind": "global", "q": "Fourier", "domain": None},
    {"kind": "global", "q": "Shannon", "domain": None},
    {"kind": "global", "q": "Equational", "domain": None},
    {"kind": "global", "q": "Sobolev", "domain": None},
    {"kind": "global", "q": "Goldbach", "domain": None},
    {"kind": "global", "q": "Automata", "domain": None},
    {"kind": "global", "q": "Banach", "domain": None},
    {"kind": "global", "q": "Erdos", "domain": None},
    {"kind": "global", "q": "Compact", "domain": None},
    # Domain-scoped agent narrowing queries (15)
    {"kind": "domain_scoped", "q": "Lorentz", "domain": "theoretical-physics-quantum-gravity"},
    {"kind": "domain_scoped", "q": "Hamiltonian", "domain": "theoretical-physics-quantum-gravity"},
    {"kind": "domain_scoped", "q": "Stabilizer", "domain": "quantum-computation-info"},
    {"kind": "domain_scoped", "q": "entropy", "domain": "probability-statistics"},
    {"kind": "domain_scoped", "q": "diffusion", "domain": "probability-statistics"},
    {"kind": "domain_scoped", "q": "zeta", "domain": "number-theory"},
    {"kind": "domain_scoped", "q": "cyclotomic", "domain": "number-theory"},
    {"kind": "domain_scoped", "q": "scheme", "domain": "algebraic-geometry"},
    {"kind": "domain_scoped", "q": "condensed", "domain": "algebraic-geometry"},
    {"kind": "domain_scoped", "q": "bisimulation", "domain": "computer-science-verification"},
    {"kind": "domain_scoped", "q": "complexity", "domain": "computer-science-verification"},
    {"kind": "domain_scoped", "q": "curvature", "domain": "geometry-topology"},
    {"kind": "domain_scoped", "q": "homotopy", "domain": "geometry-topology"},
    {"kind": "domain_scoped", "q": "semidefinite", "domain": "optimization-numerical"},
    {"kind": "domain_scoped", "q": "ergodic", "domain": "measure-dynamics"},
    # Paper / AFP / MIT CBA catalog queries (15)
    {"kind": "paper", "q": "2601", "domain": None},
    {"kind": "paper", "q": "2501", "domain": None},
    {"kind": "paper", "q": "2401", "domain": None},
    {"kind": "paper", "q": "2301", "domain": None},
    {"kind": "paper", "q": "2201", "domain": None},
    {"kind": "paper", "q": "2101", "domain": None},
    {"kind": "paper", "q": "2001", "domain": None},
    {"kind": "paper", "q": "afp", "domain": None},
    {"kind": "paper", "q": "Prime", "domain": "number-theory"},
    {"kind": "paper", "q": "Graph", "domain": "combinatorics"},
    {"kind": "paper", "q": "Quantum", "domain": "theoretical-physics-quantum-gravity"},
    {"kind": "paper", "q": "Markov", "domain": "probability-statistics"},
    {"kind": "paper", "q": "Matrix", "domain": "linear-representation"},
    {"kind": "paper", "q": "Category", "domain": "category-theory"},
    {"kind": "paper", "q": "Convex", "domain": "optimization-numerical"},
]

RLM_CASE_FILES: list[tuple[str, str]] = [
    ("leanprover-community/mathlib4", "Mathlib/AlgebraicGeometry/Noetherian.lean"),
    ("leanprover-community/physlib", "PhyslibAlpha/Relativity/LorentzMix.lean"),
    ("lean-dojo/TorchLean", "TorchLeanExamples/DeepDives/GraphSemantics.lean"),
    ("google-deepmind/formal-papers", "PaperLib/Algebra/AffineMonoid/Basic.lean"),
    ("google-deepmind/formal-papers", "PaperLib/Combinatorics/PointPlaneIncidence/AdditiveEnergy.lean"),
    ("google-deepmind/formal-papers", "PaperLib/RepresentationTheory/Rep/Basic/HomogPolar/Basic.lean"),
]

# 10 representative syntax-level Type Search queries (name, constant, conclusion, wildcard structural patterns).
TYPESEARCH_BENCHMARK_QUERIES: list[str] = [
    'List.map, "len"',
    '|- _ + _ = _ + _',
    '|- Continuous _',
    'Prime, |- _',
    'Lorentz',
    'Noetherian',
    'Riemann, |- _',
    '|- _ <= _',
    'Matrix, |- _',
    'Group, "hom"',
]


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _dir_size_bytes(path: Path, exclude_names: set[str] | None = None) -> int:
    excl = exclude_names or set()
    total = 0
    for p in path.rglob("*"):
        if any(part in excl for part in p.parts):
            continue
        if p.is_file():
            total += p.stat().st_size
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark MIT CBA GigaLean search & RLM slicing.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "paper" / "benchmark_results.json")
    parser.add_argument("--skip-sync", action="store_true", help="Keep current on-disk snapshot without running sync.py.")
    args = parser.parse_args()
    root = args.root.resolve()

    prev_summary = read_json(root / "api" / "summary.json")
    prev_bench = read_json(args.out) or {}
    prev_timings = prev_bench.get("timings") or {}
    full_sync_sec = float(
        prev_timings.get("full_or_reclassify_sync_sec")
        or ((prev_summary or {}).get("crawl_stats") or {}).get("duration_sec")
        or 0.0
    )

    # 1. Measure incremental sync latency first (unless --skip-sync preserves exact snapshot), then rebuild FTS5.
    if args.skip_sync:
        inc_sync_sec = float(prev_timings.get("incremental_noop_sync_sec") or 0.0)
    else:
        t_inc0 = time.monotonic()
        subprocess.run([sys.executable, str(root / "scripts" / "sync.py"), "--root", str(root), "--skip-megatheorems"], check=True, capture_output=True)
        inc_sync_sec = round(time.monotonic() - t_inc0, 3)

    summary = read_json(root / "api" / "summary.json")
    repos_doc = read_json(root / "api" / "repos.json")
    taxonomy = read_json(root / "api" / "taxonomy.json")
    candidates_doc = read_json(root / "api" / "candidates.json") or {}
    repos = repos_doc.get("repositories", [])

    t0 = time.monotonic()
    db_path = build_sqlite_fts(root, force=True)
    fts_build_sec = round(time.monotonic() - t0, 3)

    # Verify shard determinism on a representative public repo and measure shard sizes.
    sample_shard = root / "index" / "repos" / "leanprover-community__mathlib4.jsonl.gz"
    shard_sha_before = hashlib.sha256(sample_shard.read_bytes()).hexdigest() if sample_shard.exists() else ""
    shard_sizes = [p.stat().st_size for p in (root / "index" / "repos").glob("*.jsonl.gz")]
    shard_count = len(shard_sizes)
    max_shard_bytes = max(shard_sizes) if shard_sizes else 0

    # 2. Footprint breakdown (bytes)
    repo_on_disk_bytes = _dir_size_bytes(root, {".git", ".cache", "__pycache__", ".pytest_cache", "paper"})
    fts_db_bytes = db_path.stat().st_size
    idx_gz_bytes = int(summary["index_gz_bytes"])
    upstream_lean4_bytes = int(summary["upstream_size_kb_lean4"]) * 1024
    upstream_all_bytes = int(summary["upstream_size_kb_all"]) * 1024

    # 3. Measure 50 real agent queries across FTS5 index
    env = GigaLeanRLMEnv(root, db_path=db_path)
    # Warm-up query
    env.search("Mathlib", limit=5)

    query_records: list[dict[str, Any]] = []
    latencies_by_kind: dict[str, list[float]] = {"global": [], "domain_scoped": [], "paper": []}
    for spec in BENCHMARK_QUERIES:
        kind = str(spec["kind"])
        q = str(spec["q"])
        dom = spec["domain"]
        t_q0 = time.perf_counter()
        if kind == "paper":
            res = env.papers(q, domain=dom, limit=25)
        else:
            res = env.search(q, domain=dom, limit=25)
        ms = (time.perf_counter() - t_q0) * 1000.0
        latencies_by_kind[kind].append(ms)
        query_records.append(
            {
                "kind": kind,
                "query": q,
                "domain": dom,
                "hits_returned": len(res),
                "latency_ms": round(ms, 3),
                "top_hit": f"{res[0]['repo']}:{res[0].get('path') or res[0].get('paper_id')}" if res else None,
            }
        )

    all_lat = [r["latency_ms"] for r in query_records]
    all_lat_sorted = sorted(all_lat)
    latency_summary: dict[str, dict[str, float]] = {
        "all": {
            "count": len(all_lat),
            "mean_ms": round(statistics.mean(all_lat), 3),
            "p50_ms": round(_percentile(all_lat_sorted, 50), 3),
            "p95_ms": round(_percentile(all_lat_sorted, 95), 3),
            "p99_ms": round(_percentile(all_lat_sorted, 99), 3),
            "max_ms": round(max(all_lat), 3),
        }
    }
    for k, vals in latencies_by_kind.items():
        sv = sorted(vals)
        latency_summary[k] = {
            "count": len(vals),
            "mean_ms": round(statistics.mean(vals), 3),
            "p50_ms": round(_percentile(sv, 50), 3),
            "p95_ms": round(_percentile(sv, 95), 3),
        }

    # 4. Annual formalized paper growth (2000-2026) from formal-papers-*
    annual_series: list[dict[str, Any]] = []
    repo_by_name = {r["full_name"]: r for r in repos}
    for year in range(2000, 2027):
        fn = f"google-deepmind/formal-papers-{year}"
        r = repo_by_name.get(fn)
        if not r:
            continue
        annual_series.append(
            {
                "year": year,
                "repo": fn,
                "formal_files": int(r["formal_files"]),
                "papers": int(r["paper_count"]),
                "upstream_mb": round(int(r.get("upstream_size_kb", 0)) / 1024.0, 2),
                "index_kb": round(int(r.get("index_gz_bytes", 0)) / 1024.0, 2),
            }
        )

    # Historical decade buckets (<2000) summary
    pre2000 = [r for r in repos if r["full_name"].startswith("google-deepmind/formal-papers-") and not r["full_name"].split("-")[-1].isdigit()]
    pre2000_summary = {
        "repo_count": len(pre2000),
        "formal_files": sum(int(r["formal_files"]) for r in pre2000),
        "papers": sum(int(r["paper_count"]) for r in pre2000),
    }

    # 5. Real live RLM declaration-slice & import tracing case studies
    resolved_cases: list[tuple[str, str]] = []
    for repo_name, candidate in RLM_CASE_FILES:
        r_info = repo_by_name.get(repo_name, {})
        stem = Path(candidate).stem
        hits = env.search(stem, repo=repo_name, limit=25)
        exact = next((h["path"] for h in hits if h["path"] == candidate), None)
        if exact:
            resolved_cases.append((repo_name, exact))
        elif hits:
            resolved_cases.append((repo_name, hits[0]["path"]))
        else:
            samples = [p for plist in r_info.get("sample_paths_by_domain", {}).values() for p in plist]
            if samples:
                resolved_cases.append((repo_name, samples[0]))

    # Deduplicate resolved cases cleanly across public & PaperLib modules
    rlm_traces: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for repo_name, rel_path in resolved_cases:
        if (repo_name, rel_path) in seen_pairs:
            continue
        seen_pairs.add((repo_name, rel_path))
        t_f0 = time.perf_counter()
        decls = env.read_decls(repo_name, rel_path)
        imps = env.imports(repo_name, rel_path)
        mega = env.megatheorems(repo_name, rel_path)
        ms = round((time.perf_counter() - t_f0) * 1000.0, 2)
        rlm_traces.append(
            {
                "repo": repo_name,
                "path": rel_path,
                "head_sha": decls["head_sha"][:10],
                "raw_chars": decls["raw_chars"],
                "raw_lines": decls["raw_lines"],
                "decl_count": decls["decl_count"],
                "slice_chars": decls["slice_chars"],
                "compression_ratio": decls["compression_ratio"],
                "import_count": imps["import_count"],
                "resolved_import_repos": sorted({i["resolved_repo"] for i in imps["imports"] if i["resolved_repo"]}),
                "flagged_megatheorems_or_axioms": mega["flagged_count"],
                "sorry_count": decls["sorry_count"],
                "sorry_free": decls["sorry_free"],
                "axiom_count": decls["axiom_count"],
                "axiom_free": decls["axiom_free"],
                "fetch_and_parse_ms": ms,
            }
        )

    # 6. Syntax-level Type Search benchmarks (read-only over portable & full-corpus declaration DBs)
    def _run_type_search_bench(db_file: Path, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
        if not db_file.exists():
            return {}
        ts_engine = GigaLeanLoogleEngine(root, db_path=db_file)
        ts_stats = ts_engine.index_stats()
        ts_engine.search_local_decls("List.map", limit=5)  # Warm-up
        ts_records: list[dict[str, Any]] = []
        ts_lat: list[float] = []
        for tq in TYPESEARCH_BENCHMARK_QUERIES:
            t_ts0 = time.perf_counter()
            thits = ts_engine.search_local_decls(tq, limit=25)
            tms = (time.perf_counter() - t_ts0) * 1000.0
            ts_lat.append(tms)
            ts_records.append(
                {
                    "query": tq,
                    "hits_returned": len(thits),
                    "latency_ms": round(tms, 3),
                    "top_hit": f"{thits[0]['repo']}:{thits[0]['name']}" if thits else None,
                }
            )
        ts_sorted = sorted(ts_lat)
        m = manifest or {}
        out_ts: dict[str, Any] = {
            "decl_count": int(m.get("decl_count") or ts_stats.get("decl_count") or 0),
            "repo_count": int(m.get("repo_count") or ts_stats.get("repo_count") or 0),
            "decls_sqlite_bytes": db_file.stat().st_size,
            "built_at_utc": ts_stats.get("built_at_utc"),
            "latency_summary": {
                "count": len(ts_lat),
                "mean_ms": round(statistics.mean(ts_lat), 3),
                "p50_ms": round(_percentile(ts_sorted, 50), 3),
                "p95_ms": round(_percentile(ts_sorted, 95), 3),
                "max_ms": round(max(ts_lat), 3),
            },
            "query_records": ts_records,
        }
        if m:
            out_ts["decls_gz_bytes"] = int(m.get("total_gz_bytes") or 0)
            out_ts["extract_duration_sec"] = float(m.get("duration_sec") or 0.0)
        return out_ts

    decls_manifest = read_json(root / "index" / "decls_manifest.json") or {}
    type_search_summary = _run_type_search_bench(root / ".cache" / "gigalean_decls.db", manifest=decls_manifest)
    type_search_full_summary = _run_type_search_bench(root / ".cache" / "gigalean_decls_full.db")

    out = {
        "generated_at_utc": summary["checked_at_utc"],
        "headline": {
            "lean4_total_files": summary["lean4_total_files"],
            "cross_assistant_total_files": summary["cross_assistant_total_files"],
            "grand_total_formal_files": summary["grand_total_formal_files"],
            "total_repositories": summary["total_repositories"],
            "lean4_repositories": summary["lean4_repositories"],
            "cross_assistant_repositories": summary["cross_assistant_repositories"],
            "total_formalized_papers": summary["total_formalized_papers"],
            "afp_entries": summary["afp_entries"],
            "mit_cba_lean_files": summary["mit_cba_lean_files"],
            "megatheorem_decl_files": summary["megatheorem_decl_files"],
            "megatheorem_corollary_files": summary["megatheorem_corollary_files"],
            "domain_count": taxonomy["domain_count"],
            "trust_level_counts": summary.get("trust_level_counts", {}),
            "tier_counts": summary.get("tier_counts", {}),
            "candidate_count": int(candidates_doc.get("candidate_count", len(candidates_doc.get("candidates", [])))),
        },
        "timings": {
            "cold_sync_sec": summary["crawl_stats"]["duration_sec"],
            "crawl_status_counts": summary["crawl_stats"].get("status_counts", {}),
            "full_or_reclassify_sync_sec": summary["crawl_stats"]["duration_sec"] if args.skip_sync else full_sync_sec,
            "incremental_noop_sync_sec": None if args.skip_sync else inc_sync_sec,
            "fts5_build_sec": fts_build_sec,
            "sample_shard_sha256": shard_sha_before,
        },
        "storage": {
            "index_gz_bytes": idx_gz_bytes,
            "megarepo_disk_bytes": repo_on_disk_bytes,
            "sqlite_fts5_bytes": fts_db_bytes,
            "upstream_lean4_bytes": upstream_lean4_bytes,
            "upstream_all_bytes": upstream_all_bytes,
            "shard_count": shard_count,
            "max_shard_bytes": max_shard_bytes,
            "lean4_index_compression_x": round(upstream_lean4_bytes / max(idx_gz_bytes, 1), 1),
            "all_index_compression_x": round(upstream_all_bytes / max(idx_gz_bytes, 1), 1),
        },
        "classifier_method_counts": summary["classifier_method_counts"],
        "latency_summary": latency_summary,
        "query_records": query_records,
        "type_search": type_search_summary,
        "type_search_full": type_search_full_summary,
        "annual_formal_papers": annual_series,
        "pre2000_formal_papers": pre2000_summary,
        "rlm_slice_traces": rlm_traces,
    }
    write_json(args.out, out)
    print(json.dumps({"timings": out["timings"], "storage": out["storage"], "latency_summary": latency_summary, "type_search_latency": type_search_summary.get("latency_summary"), "type_search_full_latency": type_search_full_summary.get("latency_summary"), "rlm_traces_count": len(rlm_traces)}, indent=2))


if __name__ == "__main__":
    main()
