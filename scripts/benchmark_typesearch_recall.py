#!/usr/bin/env python3
"""Reproducible Type Search Recall@k & Latency Benchmark at 247M+ Scale.

Reproduces the 5 query families from GigaLean's `typesearch_200.json` benchmark:
  1. `name_substring`   : `"<short_name>"`
  2. `constant_concl`   : `<const>, |- <concl_head_pattern>`
  3. `structural_concl` : `|- <wildcarded_conclusion_pattern>`
  4. `multi_clause`     : `<const>, "<name_fragment>", |- <concl_pattern>`
  5. `repo_scoped`      : `|- <wildcarded_conclusion_pattern>` with `repo=<repo>`

Supports:
  - Deterministic stratified sampling (`--seed`, `--per-family`) directly from a
    read-only `decls.db` + `lookup.db` snapshot (0 mutations).
  - Saving & replaying exact query sets (`--save-queries` / `--queries-file`) so
    baseline and upgraded engines can be A/B compared on identical queries.
  - Measuring exact-target recall@k, any-copy / canonical recall@k (including
    `also_in` deduplicated provenance!), non-empty rate, unique-signature density
    in top-k, and full latency percentiles (p50, mean, p95, p99, max).
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import sqlite3
import statistics
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if sys.path[:1] != [str(REPO_ROOT)]:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.dedup import decl_sig_fingerprint  # noqa: E402
from gigalean.loogle_engine import GigaLeanLoogleEngine  # noqa: E402
from gigalean.snapshot import open_readonly_sqlite  # noqa: E402

_IDENT_RE = re.compile(r"\b[A-Z][A-Za-z0-9_']*(?:\.[A-Za-z_][A-Za-z0-9_']*)*\b")
_STOP_CONSTS = frozenset(
    {
        "Prop", "Type", "Sort", "Nat", "Int", "Rat", "Real", "Complex", "Bool",
        "String", "Unit", "True", "False", "Eq", "Ne", "And", "Or", "Not", "Iff",
        "Set", "Fin", "List", "Option", "Prod", "Sum", "Subtype", "Function",
    }
)
_REL_SPLIT_RE = re.compile(r"\s*(=|↔|≤|≥|<|>|≠|∈|⊆)\s*")


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    k = (p / 100.0) * (len(sorted_vals) - 1)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(sorted_vals[int(k)])
    return float(sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f))


def _pick_constant(type_sig: str, conclusion: str) -> str | None:
    text = f"{conclusion} {type_sig}"
    cands = [m.group(0) for m in _IDENT_RE.finditer(text) if m.group(0) not in _STOP_CONSTS and len(m.group(0)) >= 4]
    if not cands:
        return None
    # Prefer qualified or domain-specific constants
    cands.sort(key=lambda c: (0 if "." in c else 1, -len(c), c))
    return cands[0]


def _make_structural_pattern(conclusion: str) -> str | None:
    c = (conclusion or "").strip()
    if not c or len(c) < 6 or len(c) > 160:
        return None
    # Keep structural operators & capitalized constants, wildcard lowercase local variables
    parts = _REL_SPLIT_RE.split(c, maxsplit=1)
    if len(parts) == 3:
        lhs, op, rhs = parts[0].strip(), parts[1], parts[2].strip()
        if not lhs or not rhs:
            return None

        def _wildcard_side(side: str) -> str:
            # Replace standalone lowercase 1-2 char variables with `_`
            out = re.sub(r"(?<![A-Za-z0-9_.'])[a-z][a-z0-9']?(?![A-Za-z0-9_'])", "_", side)
            out = re.sub(r"\s+", " ", out).strip()
            return out

        wl = _wildcard_side(lhs)
        wr = _wildcard_side(rhs)
        pat = f"{wl} {op} {wr}"
        # Ensure pattern retains at least one operator or identifier beyond pure `_ = _`
        if re.fullmatch(r"[\s_()]+(?:=|↔|≤|≥|<|>|≠)[\s_()]+", pat):
            return None
        return pat[:120]
    return None


def sample_benchmark_queries(
    decls_db: Path,
    *,
    per_family: int = 40,
    seed: int = 20261231,
) -> list[dict[str, Any]]:
    """Deterministically sample stratified target declarations across all 5 Loogle query families."""
    rng = random.Random(seed)
    conn = open_readonly_sqlite(decls_db, mmap_bytes=0, cache_kib=16384)
    try:
        max_rowid = int(conn.execute("SELECT MAX(rowid) FROM decls_fts_docsize").fetchone()[0] or 0)
        if max_rowid <= 0:
            max_rowid = int(conn.execute("SELECT MAX(rowid) FROM decls_fts").fetchone()[0] or 0)
        if max_rowid <= 0:
            raise RuntimeError("decls_fts appears empty")

        pool_size = max(per_family * 35, 3000)
        probes = sorted(rng.sample(range(1, max_rowid + 1), min(pool_size, max_rowid)))

        candidates: list[dict[str, Any]] = []
        for off in range(0, len(probes), 400):
            chunk = probes[off : off + 400]
            ph = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT name, kind, type_sig, conclusion, repo, path, line, sorry_free "
                f"FROM decls_fts WHERE rowid IN ({ph})",
                chunk,
            ).fetchall()
            for name, kind, type_sig, conclusion, repo, path, line, sf in rows:
                name_s = str(name or "").strip()
                concl_s = str(conclusion or "").strip()
                ts_s = str(type_sig or "").strip()
                repo_s = str(repo or "").strip()
                path_s = str(path or "").strip()
                if not name_s or not concl_s or not repo_s:
                    continue
                if kind not in ("theorem", "lemma", "def"):
                    continue
                if not bool(sf):
                    continue
                short = name_s.rsplit(".", 1)[-1]
                if len(short) < 5 or short.startswith("_"):
                    continue
                candidates.append(
                    {
                        "name": name_s,
                        "short_name": short,
                        "kind": str(kind),
                        "type_sig": ts_s,
                        "conclusion": concl_s,
                        "repo": repo_s,
                        "path": path_s,
                        "line": int(line or 1),
                        "sig_hash": decl_sig_fingerprint(str(kind), ts_s, concl_s),
                    }
                )
    finally:
        conn.close()

    rng.shuffle(candidates)
    families: dict[str, list[dict[str, Any]]] = {
        "name_substring": [],
        "constant_concl": [],
        "structural_concl": [],
        "multi_clause": [],
        "repo_scoped": [],
    }
    used_targets: set[tuple[str, str, str]] = set()

    for cand in candidates:
        tk = (cand["repo"], cand["path"], cand["name"])
        if tk in used_targets:
            continue
        const = _pick_constant(cand["type_sig"], cand["conclusion"])
        struct_pat = _make_structural_pattern(cand["conclusion"])

        # Round-robin fill least populated eligible family
        eligible: list[tuple[str, str, str | None]] = []
        if len(families["name_substring"]) < per_family and len(cand["short_name"]) >= 6:
            eligible.append(("name_substring", f'"{cand["short_name"]}"', None))
        if len(families["constant_concl"]) < per_family and const and struct_pat:
            # Simpler conclusion operator pattern paired with constant
            op_m = _REL_SPLIT_RE.search(cand["conclusion"])
            c_pat = f"_ {op_m.group(1)} _" if op_m else struct_pat
            eligible.append(("constant_concl", f"{const}, |- {c_pat}", None))
        if len(families["structural_concl"]) < per_family and struct_pat and len(struct_pat) >= 12:
            eligible.append(("structural_concl", f"|- {struct_pat}", None))
        if len(families["multi_clause"]) < per_family and const and struct_pat:
            frag = cand["short_name"].split("_")[0]
            if len(frag) < 4:
                frag = cand["short_name"][:6]
            op_m = _REL_SPLIT_RE.search(cand["conclusion"])
            c_pat = f"_ {op_m.group(1)} _" if op_m else struct_pat
            eligible.append(("multi_clause", f'{const}, "{frag}", |- {c_pat}', None))
        if len(families["repo_scoped"]) < per_family and struct_pat:
            eligible.append(("repo_scoped", f"|- {struct_pat}", cand["repo"]))

        if not eligible:
            continue
        eligible.sort(key=lambda item: len(families[item[0]]))
        fam, q_str, q_repo = eligible[0]
        used_targets.add(tk)
        families[fam].append(
            {
                "family": fam,
                "query": q_str,
                "repo": q_repo,
                "target": {
                    "repo": cand["repo"],
                    "path": cand["path"],
                    "name": cand["name"],
                    "line": cand["line"],
                    "kind": cand["kind"],
                    "sig_hash": cand["sig_hash"],
                },
            }
        )
        if all(len(v) >= per_family for v in families.values()):
            break

    out: list[dict[str, Any]] = []
    for fam in ("name_substring", "constant_concl", "structural_concl", "multi_clause", "repo_scoped"):
        out.extend(families[fam])
    return out


def _hit_matches_target(hit: dict[str, Any], target: dict[str, Any]) -> tuple[bool, bool]:
    """Return `(exact_target_match, any_copy_or_canonical_match)`."""
    t_repo = str(target.get("repo") or "")
    t_path = str(target.get("path") or "")
    t_name = str(target.get("name") or "")
    t_sig = str(target.get("sig_hash") or "")

    h_repo = str(hit.get("repo") or "")
    h_path = str(hit.get("path") or "")
    h_name = str(hit.get("name") or "")
    h_sig = str(hit.get("canonical_sig_hash") or "")

    exact = (h_repo == t_repo and h_path == t_path and h_name == t_name)
    if not exact and h_name == t_name:
        # Check deduplicated `also_in` provenance list so collapsing duplicates never penalizes exact provenance!
        for alt in hit.get("also_in") or []:
            if str(alt.get("repo") or "") == t_repo and str(alt.get("path") or "") == t_path:
                exact = True
                break
    any_copy = exact or (h_name == t_name) or (bool(t_sig) and h_sig == t_sig and h_name.rsplit(".", 1)[-1] == t_name.rsplit(".", 1)[-1])
    return exact, any_copy


def evaluate_queries(
    engine: GigaLeanLoogleEngine,
    queries: list[dict[str, Any]],
    *,
    limit: int = 25,
    deduplicate: bool = True,
    include_compiled: bool = True,
    sorry_free: bool = False,
) -> dict[str, Any]:
    """Run `queries` through `engine.search(...)` (strictly local, `include_loogle=False`) and summarize metrics."""
    per_family_rows: dict[str, list[dict[str, Any]]] = {}
    all_rows: list[dict[str, Any]] = []

    # Warmup snapshot handle before timing
    stats = engine.index_stats()

    for idx, item in enumerate(queries):
        fam = str(item.get("family") or "unknown")
        q = str(item["query"])
        q_repo = item.get("repo")
        target = item["target"]

        t0 = time.perf_counter()
        timing: dict[str, float] = {}
        try:
            # Support both upgraded signature (deduplicate/include_compiled) and legacy baseline signature!
            search_kwargs: dict[str, Any] = {
                "repo": q_repo,
                "include_loogle": False,
                "sorry_free": sorry_free,
                "limit": limit,
                "timing_out": timing,
            }
            import inspect

            sig_params = inspect.signature(engine.search).parameters
            if "deduplicate" in sig_params:
                search_kwargs["deduplicate"] = deduplicate
            if "include_compiled" in sig_params:
                search_kwargs["include_compiled"] = include_compiled
            resp = engine.search(q, **search_kwargs)
            hits = resp.get("hits") or []
            collapsed = int(resp.get("collapsed_duplicates") or 0)
            err = None
        except Exception as exc:
            hits = []
            collapsed = 0
            err = f"{type(exc).__name__}: {exc}"
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        exact_rank: int | None = None
        any_rank: int | None = None
        uniq_sigs: set[str] = set()
        for rank_i, h in enumerate(hits, 1):
            sh = str(h.get("canonical_sig_hash") or decl_sig_fingerprint(
                str(h.get("kind") or "theorem"),
                str(h.get("type_sig") or ""),
                str(h.get("conclusion") or ""),
            ))
            uniq_sigs.add(f"{h.get('name', '').rsplit('.', 1)[-1]}|{sh}")
            ex_m, any_m = _hit_matches_target(h, target)
            if exact_rank is None and ex_m:
                exact_rank = rank_i
            if any_rank is None and any_m:
                any_rank = rank_i

        row = {
            "idx": idx,
            "family": fam,
            "query": q,
            "repo": q_repo,
            "elapsed_ms": round(elapsed_ms, 2),
            "db_ms": round(float(timing.get("db_ms") or elapsed_ms), 2),
            "hit_count": len(hits),
            "unique_sig_count": len(uniq_sigs),
            "collapsed_duplicates": collapsed,
            "exact_hit": exact_rank is not None,
            "exact_rank": exact_rank,
            "any_copy_hit": any_rank is not None,
            "any_copy_rank": any_rank,
            "non_empty": len(hits) > 0,
            "error": err,
        }
        all_rows.append(row)
        per_family_rows.setdefault(fam, []).append(row)

    def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        if n == 0:
            return {"count": 0}
        lats = sorted(r["elapsed_ms"] for r in rows)
        non_empty_rows = [r for r in rows if r["hit_count"] > 0]
        uniq_ratio = (
            sum(r["unique_sig_count"] / r["hit_count"] for r in non_empty_rows) / len(non_empty_rows)
            if non_empty_rows
            else 0.0
        )
        mrr_exact = sum((1.0 / r["exact_rank"]) for r in rows if r["exact_rank"]) / n
        return {
            "count": n,
            "recall_exact": round(sum(1 for r in rows if r["exact_hit"]) / n, 4),
            "recall_any_copy": round(sum(1 for r in rows if r["any_copy_hit"]) / n, 4),
            "mrr_exact": round(mrr_exact, 4),
            "non_empty_rate": round(sum(1 for r in rows if r["non_empty"]) / n, 4),
            "avg_unique_sig_ratio": round(uniq_ratio, 4),
            "total_collapsed_duplicates": sum(r["collapsed_duplicates"] for r in rows),
            "latency_ms": {
                "p50": round(_percentile(lats, 50), 2),
                "mean": round(statistics.mean(lats), 2),
                "p95": round(_percentile(lats, 95), 2),
                "p99": round(_percentile(lats, 99), 2),
                "max": round(max(lats), 2),
            },
        }

    return {
        "snapshot_id": stats.get("snapshot_id"),
        "decl_count": stats.get("decl_count"),
        "repo_count": stats.get("repo_count"),
        "compiled_decl_count": stats.get("compiled_decl_count", 0),
        "limit": limit,
        "deduplicate": deduplicate,
        "include_compiled": include_compiled,
        "sorry_free": sorry_free,
        "overall": _summarize(all_rows),
        "by_family": {fam: _summarize(rows) for fam, rows in per_family_rows.items()},
        "per_query": all_rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark GigaLean Type Search recall@k and latency")
    parser.add_argument("--repo-root", default=str(REPO_ROOT), help="GigaLean repository root (for api/repos.json)")
    parser.add_argument("--decls-db", required=True, help="Path to decls.db (read-only)")
    parser.add_argument("--queries-file", default="", help="Replay saved JSON query list")
    parser.add_argument("--save-queries", default="", help="Save generated JSON query list to path")
    parser.add_argument("--per-family", type=int, default=40, help="Queries per family when generating (default 40 => 200 total)")
    parser.add_argument("--seed", type=int, default=20261231, help="Deterministic RNG seed")
    parser.add_argument("--limit", type=int, default=25, help="Top-k cutoff (default 25)")
    parser.add_argument("--no-deduplicate", action="store_true", help="Disable search-time canonical deduplication")
    parser.add_argument("--no-compiled", action="store_true", help="Disable local compiled .olean index")
    parser.add_argument("--sorry-free", action="store_true", help="Filter to sorry_free=True")
    parser.add_argument("--out", default="", help="Optional path to write full JSON report")
    parser.add_argument("--omit-per-query", action="store_true", help="Omit per_query list from stdout summary")
    args = parser.parse_args(argv)

    decls_db = Path(args.decls_db).resolve()
    if args.queries_file:
        queries = json.loads(Path(args.queries_file).read_text(encoding="utf-8"))
        if isinstance(queries, dict) and "queries" in queries:
            queries = queries["queries"]
    else:
        queries = sample_benchmark_queries(decls_db, per_family=args.per_family, seed=args.seed)
        if args.save_queries:
            Path(args.save_queries).write_text(json.dumps(queries, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    engine = GigaLeanLoogleEngine(Path(args.repo_root).resolve(), db_path=decls_db)
    try:
        report = evaluate_queries(
            engine,
            queries,
            limit=args.limit,
            deduplicate=not args.no_deduplicate,
            include_compiled=not args.no_compiled,
            sorry_free=args.sorry_free,
        )
    finally:
        engine.snapshots.close()

    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    display = dict(report)
    if args.omit_per_query:
        display.pop("per_query", None)
    print(json.dumps(display, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
