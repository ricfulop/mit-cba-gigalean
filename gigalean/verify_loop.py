"""v10 + Chat 1.2 Verify-Mode retrieval primitives for GigaLean.

Implements the server-side and RLM-side retrieval stages of the v10 + Chat 1.2
Verify-mode proving loop:
  1. Initial hybrid retrieval across declarations, repository modules, and papers
     with Mathlib-first ranking and directly-callable vs external partitioning.
  2. P1 mid-proof subgoal retrieval: extract up to 4 (max 16) targeted missing-lemma
     queries from failed Lean proofs and compiler diagnostics, execute a single-RTT
     batched Mathlib-first type search, and partition hits cleanly.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from .loogle_engine import (
    StaleSnapshotError,
    is_cslib_core_repo,
    is_mathlib_core_repo,
    resolve_prefer_cslib,
)

if TYPE_CHECKING:
    from .rlm_env import GigaLeanRLMEnv

SAFE_SIMP_PLUMBING: frozenset[str] = frozenset(
    {
        "of_eq_true",
        "eq_self",
        "eq_true",
        "congrFun'",
        "congrFun",
        "congrArg",
        "congr",
        "id_eq",
        "imp_self",
        "implies_true",
        "Eq.propIntro",
    }
)

SUBGOAL_OPERATOR_LEMMAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        ".reverse",
        (
            "List.reverse_nil",
            "List.reverse_cons",
            "List.reverse_append",
            "List.reverse_reverse",
        ),
    ),
    (
        "++",
        (
            "List.nil_append",
            "List.append_nil",
            "List.cons_append",
            "List.append_assoc",
        ),
    ),
    (".length", ("List.length_nil", "List.length_cons", "List.length_append")),
    (".map", ("List.map_nil", "List.map_cons", "List.map_append")),
    ("^", ("Nat.pow_zero", "Nat.pow_succ", "Nat.pow_add", "Nat.pow_mul")),
    (
        "*",
        (
            "Nat.mul_zero",
            "Nat.zero_mul",
            "Nat.mul_one",
            "Nat.one_mul",
            "Nat.mul_assoc",
            "Nat.mul_comm",
            "Nat.mul_left_comm",
            "Nat.mul_add",
            "Nat.add_mul",
        ),
    ),
    (
        "+",
        (
            "Nat.add_zero",
            "Nat.zero_add",
            "Nat.add_assoc",
            "Nat.add_comm",
            "Nat.add_left_comm",
            "Nat.succ_add",
            "Nat.add_succ",
        ),
    ),
    (
        "Finset.sum",
        (
            "Finset.sum_add_distrib",
            "Finset.sum_congr",
            "Finset.sum_le_sum",
            "Finset.mul_sum",
        ),
    ),
    (
        "Finset.prod",
        (
            "Finset.prod_mul_distrib",
            "Finset.prod_congr",
            "Finset.prod_pos",
            "Finset.prod_eq_zero_iff",
        ),
    ),
    ("∑", ("Finset.sum_add_distrib", "Finset.sum_congr", "Finset.sum_le_sum")),
    ("∏", ("Finset.prod_mul_distrib", "Finset.prod_congr")),
    ("≤", ("le_trans", "le_antisymm", "Nat.le_of_lt", "add_le_add")),
    ("<", ("lt_of_le_of_lt", "lt_of_lt_of_le", "Nat.lt_succ_self")),
)

_UNKNOWN_IDENT_RE = re.compile(
    r"(?:unknown identifier|unknown constant|unknown declaration|invalid field)\s+[`'\"]([A-Za-z_][A-Za-z0-9_.']*)[`'\"]",
    re.IGNORECASE,
)

_QUALIFIED_PUBLIC_RE = re.compile(
    r"\b(?:List|Nat|Int|Rat|Real|Complex|Array|String|Fin|Finset|Set|Option|Bool|Prod|Sum|Eq|And|Or|"
    r"Matrix|Polynomial|Multiset|Fintype|LinearMap|Submodule|MeasureTheory|Filter|Topology|Order|"
    r"Group|Ring|Field|Algebra|CategoryTheory|Function|Rel|BitVec|ZMod|ENat|ENNReal|NNReal|Cslib)"
    r"\.[A-Za-z_][A-Za-z0-9_.']*\b"
)

_GOAL_TURNSTILE_RE = re.compile(r"(?:⊢|\|-)\s*([^\n]+)")


def _extract_conclusion_query(text: str) -> str | None:
    """Extract a compact `|- <conclusion>` pattern from a stuck Lean goal trace."""
    for match in _GOAL_TURNSTILE_RE.finditer(text or ""):
        concl = " ".join(match.group(1).strip().split())
        if not concl or len(concl) > 140:
            continue
        if any(op in concl for op in ("=", "≤", "<", "≥", ">", "↔", "∈", "⊆", "∣")):
            return f"|- {concl}"
    return None


def extract_missing_lemma_queries(
    *,
    goal_statement: str = "",
    diagnostic: str = "",
    failed_code: str = "",
    max_queries: int = 4,
    explicit_queries: Sequence[str] = (),
) -> list[str]:
    """P1: Derive targeted missing-lemma queries from failed Lean code and compiler diagnostics."""
    cap = max(0, min(16, int(max_queries)))
    if cap == 0:
        return []
    seen: set[str] = set(SAFE_SIMP_PLUMBING)
    queries: list[str] = []

    def _add(raw: str) -> None:
        q = " ".join((raw or "").strip().split())
        if not q or len(q) > 200 or q in seen or len(queries) >= cap:
            return
        seen.add(q)
        queries.append(q)

    for q in explicit_queries:
        if isinstance(q, str):
            _add(q)

    # Source A: Missing/unknown identifiers reported directly in Lean diagnostics.
    for match in _UNKNOWN_IDENT_RE.finditer(diagnostic or ""):
        ident = match.group(1).strip(".")
        if ident:
            _add(ident)

    # Source B: Qualified Lean/Mathlib names attempted in failed proof code or diagnostics.
    for text in (failed_code, diagnostic):
        for nm in _QUALIFIED_PUBLIC_RE.findall(text or ""):
            _add(nm)

    # Source C: Compact conclusion pattern from the stuck goal turnstile `⊢ ...`.
    concl_q = _extract_conclusion_query(diagnostic) or _extract_conclusion_query(goal_statement)
    if concl_q:
        _add(concl_q)

    # Source D: Operator-derived core lemmas matching the stuck subgoal or goal statement.
    inspect_text = f"{diagnostic or ''}\n{goal_statement or ''}"
    for op, lemma_names in SUBGOAL_OPERATOR_LEMMAS:
        if op in inspect_text:
            for nm in lemma_names:
                _add(nm)
                if len(queries) >= cap:
                    break
        if len(queries) >= cap:
            break

    return queries[:cap]


def partition_foundation_hits(
    hits: Sequence[dict[str, Any]],
    *,
    include_cslib: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split declaration hits into directly callable foundation core vs external reference hits.

    Always treats Lean 4 / Mathlib 4 core as directly callable; also includes canonical
    `leanprover/cslib` when `include_cslib=True`.
    """
    directly_callable: list[dict[str, Any]] = []
    external_reference: list[dict[str, Any]] = []
    for hit in hits:
        is_mathlib = hit.get("is_mathlib_core")
        if is_mathlib is None:
            is_mathlib = is_mathlib_core_repo(hit.get("repo"))
        is_cslib = hit.get("is_cslib_core")
        if is_cslib is None:
            is_cslib = is_cslib_core_repo(hit.get("repo"))
        is_foundation = bool(is_mathlib) or (bool(include_cslib) and bool(is_cslib))
        if (
            "is_mathlib_core" in hit
            and "is_cslib_core" in hit
            and hit.get("is_foundation_core") == is_foundation
        ):
            item = hit
        else:
            item = {
                **hit,
                "is_mathlib_core": bool(is_mathlib),
                "is_cslib_core": bool(is_cslib),
                "is_foundation_core": bool(is_foundation),
            }
        if is_foundation:
            directly_callable.append(item)
        else:
            external_reference.append(item)
    return directly_callable, external_reference


def partition_mathlib_hits(
    hits: Sequence[dict[str, Any]],
    *,
    include_cslib: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split declaration hits into directly callable foundation core vs external reference hits."""
    return partition_foundation_hits(hits, include_cslib=include_cslib)


def hybrid_search(
    env: GigaLeanRLMEnv,
    query: str,
    *,
    domain: str | None = None,
    repo: str | None = None,
    verified_only: bool = False,
    prefer_mathlib: bool = True,
    prefer_cslib: bool | None = None,
    lake_manifest: str | Path | dict[str, Any] | None = None,
    exclude_private: bool = True,
    sorry_free: bool = True,
    t0_only: bool = False,
    lean_version: str | None = None,
    commit_sha: str | None = None,
    snapshot_id: str | None = None,
    include_upstream: bool = False,
    include_compiled: bool = True,
    deduplicate: bool = True,
    limit: int = 12,
    paper_limit: int = 6,
    timing_out: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Stage 1 (Chat 1.2): Initial hybrid retrieval across declarations, modules/repos, and papers."""
    q = " ".join((query or "").split())
    if not q:
        raise ValueError("Missing query")
    eff_limit = max(1, min(100, int(limit)))
    eff_paper_limit = max(1, min(50, int(paper_limit)))
    eff_prefer_mathlib = bool(prefer_mathlib) and not bool(repo)
    eff_prefer_cslib = (
        resolve_prefer_cslib(
            prefer_cslib,
            domain=domain,
            lake_manifest=lake_manifest,
            goal_statement=q,
        )
        and (not bool(repo) or is_cslib_core_repo(repo))
    )

    t0 = time.monotonic()
    db_ms = 0.0

    active_snap = env.snapshot_id()
    if snapshot_id and active_snap and snapshot_id != active_snap:
        raise StaleSnapshotError("stale_snapshot", active_snapshot_id=active_snap)

    t_ts: dict[str, float] = {}
    ts_res = env.type_search(
        q,
        repo=repo,
        domain=domain,
        exclude_private=bool(exclude_private),
        prefer_mathlib=eff_prefer_mathlib,
        prefer_cslib=eff_prefer_cslib,
        lake_manifest=lake_manifest,
        sorry_free=bool(sorry_free),
        t0_only=bool(t0_only),
        lean_version=lean_version,
        commit_sha=commit_sha,
        include_upstream=bool(include_upstream),
        include_compiled=bool(include_compiled),
        deduplicate=bool(deduplicate),
        limit=eff_limit,
        timing_out=t_ts,
    )
    db_ms += float(t_ts.get("db_ms") or ts_res.get("db_ms") or 0.0)
    decls = list(ts_res.get("hits") or [])
    if verified_only:
        decls = [
            h
            for h in decls
            if h.get("is_mathlib_core")
            or h.get("is_cslib_core")
            or h.get("trust_level") in ("verified_core", "curated")
            or h.get("sorry_free") is True
        ]
    directly_callable, external_reference = partition_foundation_hits(decls, include_cslib=eff_prefer_cslib)
    mathlib_core_count = sum(1 for h in directly_callable if h.get("is_mathlib_core"))
    cslib_core_count = sum(1 for h in directly_callable if h.get("is_cslib_core"))

    modules: list[dict[str, Any]] = []
    try:
        t_mod: dict[str, float] = {}
        modules = env.search(
            q,
            domain=domain,
            repo=repo,
            verified_only=bool(verified_only),
            sorry_free=bool(sorry_free),
            t0_only=bool(t0_only),
            lean_version=lean_version,
            commit_sha=commit_sha,
            limit=eff_limit,
            timing_out=t_mod,
        )
        db_ms += float(t_mod.get("db_ms") or 0.0)
    except Exception:
        modules = []

    papers: list[dict[str, Any]] = []
    try:
        t_pap: dict[str, float] = {}
        papers = env.papers(q, domain=domain, limit=eff_paper_limit, timing_out=t_pap)
        db_ms += float(t_pap.get("db_ms") or 0.0)
    except Exception:
        papers = []

    db_ms = round(db_ms, 2)
    if timing_out is not None:
        timing_out["db_ms"] = db_ms
    active_snapshot = ts_res.get("snapshot_id") or env.snapshot_id()

    return {
        "ok": True,
        "query": q,
        "snapshot_id": active_snapshot,
        "prefer_mathlib": eff_prefer_mathlib,
        "prefer_cslib": eff_prefer_cslib,
        "exclude_private": bool(exclude_private),
        "sorry_free": bool(sorry_free),
        "t0_only": bool(t0_only),
        "include_compiled": bool(include_compiled),
        "deduplicate": bool(deduplicate),
        "deduplicated": bool(ts_res.get("deduplicated", deduplicate)),
        "collapsed_duplicates": int(ts_res.get("collapsed_duplicates") or 0),
        "compiled_count": int(ts_res.get("compiled_count") or 0),
        "declarations": decls,
        "directly_callable": directly_callable,
        "external_reference": external_reference,
        "modules": modules,
        "papers": papers,
        "mathlib_core_count": mathlib_core_count,
        "cslib_core_count": cslib_core_count,
        "foundation_core_count": len(directly_callable),
        "external_count": len(external_reference),
        "module_count": len(modules),
        "paper_count": len(papers),
        "db_ms": db_ms,
        "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
    }


def subgoal_retrieve(
    env: GigaLeanRLMEnv,
    *,
    goal_statement: str = "",
    diagnostic: str = "",
    failed_code: str = "",
    queries: Sequence[str] | None = None,
    max_queries: int = 4,
    repo: str | None = None,
    domain: str | None = None,
    kind: str | None = None,
    prefer_mathlib: bool = True,
    prefer_cslib: bool | None = None,
    lake_manifest: str | Path | dict[str, Any] | None = None,
    exclude_private: bool = True,
    sorry_free: bool = True,
    t0_only: bool = False,
    lean_version: str | None = None,
    commit_sha: str | None = None,
    snapshot_id: str | None = None,
    include_upstream: bool = False,
    include_compiled: bool = True,
    deduplicate: bool = True,
    limit_per_query: int = 4,
    merged_limit: int = 8,
    timing_out: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Stage 3 (v10 P1): Mid-proof retrieval from failed proof + Lean diagnostics."""
    cap = max(1, min(16, int(max_queries)))
    extracted = extract_missing_lemma_queries(
        goal_statement=goal_statement,
        diagnostic=diagnostic,
        failed_code=failed_code,
        max_queries=cap,
        explicit_queries=queries or (),
    )
    eff_prefer_mathlib = bool(prefer_mathlib) and not bool(repo)
    eff_prefer_cslib = (
        resolve_prefer_cslib(
            prefer_cslib,
            domain=domain,
            lake_manifest=lake_manifest,
            failed_code=failed_code,
            goal_statement=goal_statement,
            diagnostic=diagnostic,
        )
        and (not bool(repo) or is_cslib_core_repo(repo))
    )
    if not extracted:
        active_snapshot = env.snapshot_id()
        if snapshot_id and active_snapshot and snapshot_id != active_snapshot:
            raise StaleSnapshotError("stale_snapshot", active_snapshot_id=active_snapshot)
        if timing_out is not None:
            timing_out["db_ms"] = 0.0
        return {
            "ok": True,
            "snapshot_id": active_snapshot,
            "generated_queries": [],
            "query_count": 0,
            "prefer_mathlib": eff_prefer_mathlib,
            "prefer_cslib": eff_prefer_cslib,
            "exclude_private": bool(exclude_private),
            "sorry_free": bool(sorry_free),
            "t0_only": bool(t0_only),
            "include_compiled": bool(include_compiled),
            "deduplicate": bool(deduplicate),
            "directly_callable": [],
            "external_reference": [],
            "merged_hits": [],
            "merged_count": 0,
            "mathlib_core_count": 0,
            "cslib_core_count": 0,
            "foundation_core_count": 0,
            "external_count": 0,
            "results": [],
            "db_ms": 0.0,
        }

    batch = env.type_search_batch(
        extracted,
        repo=repo,
        domain=domain,
        kind=kind,
        exclude_private=bool(exclude_private),
        prefer_mathlib=eff_prefer_mathlib,
        prefer_cslib=eff_prefer_cslib,
        lake_manifest=lake_manifest,
        sorry_free=bool(sorry_free),
        t0_only=bool(t0_only),
        lean_version=lean_version,
        commit_sha=commit_sha,
        snapshot_id=snapshot_id,
        include_upstream=bool(include_upstream),
        include_compiled=bool(include_compiled),
        deduplicate=bool(deduplicate),
        limit_per_query=max(1, min(50, int(limit_per_query))),
        merged_limit=max(1, min(100, int(merged_limit))),
        timing_out=timing_out,
    )
    merged_hits = list(batch.get("merged_hits") or [])
    directly_callable, external_reference = partition_foundation_hits(merged_hits, include_cslib=eff_prefer_cslib)
    mathlib_core_count = sum(1 for h in directly_callable if h.get("is_mathlib_core"))
    cslib_core_count = sum(1 for h in directly_callable if h.get("is_cslib_core"))
    return {
        **batch,
        "generated_queries": extracted,
        "prefer_cslib": eff_prefer_cslib,
        "include_compiled": bool(include_compiled),
        "deduplicate": bool(deduplicate),
        "directly_callable": directly_callable,
        "external_reference": external_reference,
        "mathlib_core_count": mathlib_core_count,
        "cslib_core_count": cslib_core_count,
        "foundation_core_count": len(directly_callable),
        "external_count": len(external_reference),
    }
