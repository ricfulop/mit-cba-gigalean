"""Comprehensive tests for GigaLean concentration/deduplication, Type Search recall/matching,
and local compiled `.olean` elaborated-type indexing.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest

from gigalean.asgi_app import create_asgi_app
from gigalean.compiled_types import (
    CompiledTypeIndex,
    build_compiled_types_db,
    extract_olean_records,
    find_lean_binary_and_sysroot,
    upsert_compiled_records,
)
from gigalean.dedup import (
    canonicalize_signature,
    compute_concentration_stats,
    decl_name_sig_fingerprint,
    decl_sig_fingerprint,
    deduplicate_decl_hits,
    normalize_lean_aliases,
)
from gigalean.loogle_engine import (
    GigaLeanLoogleEngine,
    _build_fts_narrowing_plan,
    _build_fts_narrowing_stages,
    _fts_phrase_for_substr,
    _rarest_repo_fts_token,
    build_lookup_sidecar,
    extract_lean_declarations,
    parse_loogle_query,
    upsert_repo_decls,
)
from gigalean.mcp_server import GigaLeanMCPCore
from gigalean.repository_screen import (
    ContentIndex,
    Fingerprint,
    estimate_fingerprint_overlap,
)
from gigalean.rlm_env import GigaLeanRLMEnv


def _write_minimal_repo_fixture(root: Path, repos: list[dict]) -> None:
    (root / "api").mkdir(parents=True, exist_ok=True)
    (root / "index").mkdir(parents=True, exist_ok=True)
    (root / "api" / "repos.json").write_text(json.dumps({"repositories": repos}), encoding="utf-8")
    (root / "api" / "summary.json").write_text(json.dumps({"total_repos": len(repos)}), encoding="utf-8")
    (root / "api" / "taxonomy.json").write_text(json.dumps({"domains": []}), encoding="utf-8")
    (root / "index" / "manifest.json").write_text(json.dumps({"shards": [], "papers": []}), encoding="utf-8")


# ---------------------------------------------------------------------------
# Pillar 1: Concentration telemetry, canonical fingerprinting & FracMinHash
# ---------------------------------------------------------------------------


def test_canonical_signature_aliases_and_alpha_equivalence():
    s1 = "(a b : ℕ) : a + b = b + a"
    s2 = "(m n : Nat) : m + n = n + m"
    assert canonicalize_signature(s1) == canonicalize_signature(s2)
    assert decl_sig_fingerprint("theorem", s1) == decl_sig_fingerprint("theorem", s2)
    # Distinct statements stay distinct
    s3 = "(a b : Nat) : a * b = b * a"
    assert decl_sig_fingerprint("theorem", s1) != decl_sig_fingerprint("theorem", s3)
    # Lean declaration names are case-sensitive (`Family` != `family`)
    assert decl_name_sig_fingerprint("OAI.Family", "theorem", ": True") != decl_name_sig_fingerprint(
        "OAI.family", "theorem", ": True"
    )
    assert "Finset.sum" in normalize_lean_aliases("∑ i ∈ s, f i")
    assert "Real" in normalize_lean_aliases("∀ x : ℝ, 0 ≤ x ^ 2")


def test_concentration_stats_exact_gini_hhi_effective_repos():
    # Perfectly uniform distribution: Gini=0, HHI=1/4=0.25, effective_repo_count=4.0
    uniform = compute_concentration_stats({"a": 100, "b": 100, "c": 100, "d": 100})
    assert uniform["gini"] == pytest.approx(0.0, abs=1e-6)
    assert uniform["hhi"] == pytest.approx(0.25, abs=1e-6)
    assert uniform["effective_repo_count"] == pytest.approx(4.0, abs=1e-2)
    assert uniform["top_k_shares"]["top_1"] == pytest.approx(0.25, abs=1e-6)

    # Extreme skew (1 dominant repo + 9 tiny repos): high Gini, low effective repo count
    skewed = compute_concentration_stats({"giant": 991, **{f"tiny_{i}": 1 for i in range(9)}})
    assert skewed["gini"] > 0.85
    assert skewed["effective_repo_count"] < 1.05
    assert skewed["top_k_shares"]["top_1"] == pytest.approx(0.991, abs=1e-4)


def test_deduplicate_decl_hits_prefers_canonical_core_and_preserves_also_in():
    hits = [
        {
            "repo": "community/mirror-a",
            "path": "Copy/Add.lean",
            "line": 10,
            "name": "Nat.add_comm",
            "kind": "theorem",
            "type_sig": "(a b : ℕ) : a + b = b + a",
            "conclusion": "a + b = b + a",
            "is_private": False,
            "sorry_free": True,
            "is_mathlib_core": False,
        },
        {
            "repo": "leanprover/lean4",
            "path": "src/Init/Data/Nat/Basic.lean",
            "line": 42,
            "name": "Nat.add_comm",
            "kind": "theorem",
            "type_sig": "(m n : Nat) : m + n = n + m",
            "conclusion": "m + n = n + m",
            "is_private": False,
            "sorry_free": True,
            "is_mathlib_core": True,
        },
        {
            "repo": "community/mirror-b",
            "path": "Private/Add.lean",
            "line": 5,
            "name": "Nat.add_comm",
            "kind": "theorem",
            "type_sig": "(x y : Nat) : x + y = y + x",
            "conclusion": "x + y = y + x",
            "is_private": True,
            "sorry_free": True,
            "is_mathlib_core": False,
        },
    ]
    deduped, stats = deduplicate_decl_hits(hits)
    # Public copies collapse to canonical leanprover/lean4; private homonym stays separate
    assert len(deduped) == 2
    assert stats["collapsed_duplicates"] == 1
    assert deduped[0]["repo"] == "leanprover/lean4"
    assert deduped[0]["duplicate_count"] == 2
    assert deduped[0]["also_in"] == [{"repo": "community/mirror-a", "path": "Copy/Add.lean", "line": 10}]
    assert deduped[1]["is_private"] is True


def test_fracminhash_asymmetric_subset_and_aggregator_detection():
    import hashlib

    def _oid(tag: str) -> str:
        return hashlib.sha1(tag.encode("utf-8")).hexdigest()

    sha = "a" * 40
    # 160 distinct blobs in upstream_a, 160 in upstream_b, and 1600 extra in mega/aggregator (1920 total)
    blobs_a = {f"A/File{i}.lean": _oid(f"alpha_{i}") for i in range(160)}
    blobs_b = {f"B/File{i}.lean": _oid(f"beta_{i}") for i in range(160)}
    blobs_agg = {
        **blobs_a,
        **blobs_b,
        **{f"Extra/File{i}.lean": _oid(f"extra_{i}") for i in range(1600)},
    }

    fp_a = Fingerprint.from_tree(sha, blobs_a)
    fp_b = Fingerprint.from_tree(sha, blobs_b)
    fp_agg = Fingerprint.from_tree(sha, blobs_agg)

    assert fp_a.distinct_files == 160
    assert fp_agg.distinct_files == 1920
    assert len(fp_agg.frac_sample) > 0

    ov = estimate_fingerprint_overlap(fp_a, fp_agg)
    assert ov["containment_a_in_b"] >= 0.95
    assert ov["estimated_jaccard"] < 0.20  # Symmetric Jaccard is tiny; FracMinHash catches asymmetric containment!

    idx = ContentIndex()
    idx.add("org/upstream-a", fp_a)
    idx.add("org/upstream-b", fp_b)
    match_agg = idx.match(fp_agg)
    assert match_agg["relation"] == "superset_aggregator"
    assert match_agg["contains_count"] == 2
    assert set(match_agg["contains_repos"]) == {"org/upstream-a", "org/upstream-b"}

    audit = ContentIndex.audit_catalog(
        {"org/upstream-a": fp_a, "org/upstream-b": fp_b, "mega/aggregator": fp_agg}
    )
    assert audit["superset_aggregator_count"] >= 1
    assert any(a["repo"] == "mega/aggregator" and a["contained_repo_count"] >= 2 for a in audit["superset_aggregators"])

    # Backwards compatibility: legacy Fingerprint without `frac_sample` still matches
    legacy = Fingerprint(fp_a.head_sha, fp_a.distinct_files, fp_a.source_files, fp_a.digest, fp_a.sample)
    assert legacy.frac_sample == ()
    ov_legacy = estimate_fingerprint_overlap(legacy, fp_a)
    assert ov_legacy["estimated_jaccard"] == pytest.approx(1.0, abs=1e-6)


# ---------------------------------------------------------------------------
# Pillar 2: Type-Search retrieval bug fixes & upgraded structural matching
# ---------------------------------------------------------------------------


def test_loogle_fixes_coarse_concl_starvation_aliases_dot_notation_and_dedup(tmp_path):
    sha = "a" * 40
    repos = [
        {"full_name": "aaa/noise-filler", "head_sha": sha, "lean_toolchain": "leanprover/lean4:v4.37.1"},
        {"full_name": "leanprover/lean4", "head_sha": sha, "lean_toolchain": "leanprover/lean4:v4.37.1"},
        {"full_name": "zzz/target-repo", "head_sha": sha, "lean_toolchain": "leanprover/lean4:v4.37.1"},
        {"full_name": "zzz/mirror-repo", "head_sha": sha, "lean_toolchain": "leanprover/lean4:v4.37.1"},
    ]
    _write_minimal_repo_fixture(tmp_path, repos)
    db = tmp_path / ".cache" / "gigalean_decls.db"
    db.parent.mkdir(parents=True, exist_ok=True)

    # 1. Flood `aaa/noise-filler` with 150 `eq` theorems so coarse conclusion_head='eq' would starve FTS5 under old bug
    noise_src = "\n".join(
        f"theorem filler_eq_{i} (x : Nat) : x = x := rfl" for i in range(150)
    )
    upsert_repo_decls(db, "aaa/noise-filler", sha, 1, extract_lean_declarations(noise_src, repo="aaa/noise-filler", rel_path="Noise.lean"))

    # 2. Core Lean theorems with dot-notation, Unicode aliases, and repeated metavariables
    core_src = """
theorem Nat.gcd_comm (m n : Nat) : m.gcd n = n.gcd m := by sorry
theorem Nat.add_comm (a b : ℕ) : a + b = b + a := by omega
theorem Nat.add_other (a b c d : ℕ) (h : a + b = c + d) : a + b = c + d := h
theorem List.map_append (f : α → β) (l₁ l₂ : List α) : (l₁ ++ l₂).map f = l₁.map f ++ l₂.map f := by simp
"""
    upsert_repo_decls(db, "leanprover/lean4", sha, 1, extract_lean_declarations(core_src, repo="leanprover/lean4", rel_path="Init/Core.lean"))

    # 3. Target theorem in zzz/target-repo (high repo_id!) with selective constant `RatFunc.X` and multi-line (>12 lines) header
    target_src = """
theorem RatFunc.X_special_eq
    (K : Type*)
    (a1 : K)
    (a2 : K)
    (a3 : K)
    (a4 : K)
    (a5 : K)
    (a6 : K)
    (a7 : K)
    (a8 : K)
    (a9 : K)
    (a10 : K)
    (a11 : K)
    (a12 : K)
    (p : RatFunc K) :
    RatFunc.X * p = p * RatFunc.X := by
  ring
"""
    target_rows = extract_lean_declarations(target_src, repo="zzz/target-repo", rel_path="Algebra/RatFunc.lean")
    assert len(target_rows) == 1
    assert "RatFunc.X * p = p * RatFunc.X" in target_rows[0]["c"]
    upsert_repo_decls(db, "zzz/target-repo", sha, 1, target_rows)

    # 4. Duplicate copy of `Nat.add_comm` in mirror repo
    mirror_src = "theorem Nat.add_comm (x y : Nat) : x + y = y + x := by omega\n"
    upsert_repo_decls(db, "zzz/mirror-repo", sha, 1, extract_lean_declarations(mirror_src, repo="zzz/mirror-repo", rel_path="Mirror.lean"))

    # Build lookup sidecar so Fast Path 3 would previously have triggered!
    build_lookup_sidecar(db, db.parent / "lookup.db")

    eng = GigaLeanLoogleEngine(tmp_path, db_path=db)
    try:
        # Regression: coarse conclusion `|- _ * _ = _ * _` + selective constant `RatFunc.X` MUST find zzz/target-repo!
        r_rf = eng.search("RatFunc.X, |- _ * _ = _ * _", include_loogle=False, limit=10)
        assert any(h["name"] == "RatFunc.X_special_eq" for h in r_rf["hits"])

        # Dot-notation equivalence: `Nat.gcd _ _ = Nat.gcd _ _` matches `m.gcd n = n.gcd m`
        r_gcd = eng.search("|- Nat.gcd _ _ = Nat.gcd _ _", include_loogle=False, limit=10)
        assert any(h["name"] == "Nat.gcd_comm" for h in r_gcd["hits"])

        # Dot-notation constant matching: `List.map` matches `(l₁ ++ l₂).map f`
        r_list = eng.search("List.map, |- _ = _ ++ _", include_loogle=False, limit=10)
        assert any(h["name"] == "List.map_append" for h in r_list["hits"])

        # Unicode/ASCII alias equivalence + strict repeated-metavariable ranking:
        # `Nat, |- ?a + ?b = ?b + ?a` must find `Nat.add_comm` (written with `ℕ`) ranked #1 ahead of `Nat.add_other`!
        r_comm = eng.search("Nat, |- ?a + ?b = ?b + ?a", include_loogle=False, limit=10)
        names_comm = [h["name"] for h in r_comm["hits"]]
        assert names_comm[0] == "Nat.add_comm"

        # Deduplication: `deduplicate=True` collapses mirror copy into canonical `leanprover/lean4` with `also_in`
        r_dedup = eng.search('"add_comm"', include_loogle=False, deduplicate=True, limit=10)
        add_comm_hits = [h for h in r_dedup["hits"] if h["name"] == "Nat.add_comm"]
        assert len(add_comm_hits) == 1
        assert add_comm_hits[0]["repo"] == "leanprover/lean4"
        assert add_comm_hits[0]["duplicate_count"] == 2
        assert r_dedup["collapsed_duplicates"] >= 1

        # `deduplicate=False` returns both copies
        r_raw = eng.search('"add_comm"', include_loogle=False, deduplicate=False, limit=10)
        add_comm_raw = [h for h in r_raw["hits"] if h["name"] == "Nat.add_comm"]
        assert len(add_comm_raw) == 2

        # Concentration telemetry on `index_stats(include_repos=True)`
        st = eng.index_stats(include_repos=True)
        assert "concentration" in st
        assert st["concentration"]["gini"] > 0.5
        assert st["concentration"]["top_repos"][0]["repo"] == "aaa/noise-filler"
    finally:
        eng.snapshots.close()


# ---------------------------------------------------------------------------
# Pillar 3 & 4: Local compiled `.olean` types + Snapshot + get_decl + ASGI + MCP
# ---------------------------------------------------------------------------


def test_compiled_olean_index_engine_get_decl_asgi_and_mcp_integration(tmp_path):
    sha = "b" * 40
    repo = "community/physics-demo"
    rel_path = "Physics/Conserved.lean"
    src = "theorem Physics.energy_gcd (m n : Nat) : m.gcd n = n.gcd m := Nat.gcd_comm m n\n"

    _write_minimal_repo_fixture(
        tmp_path,
        [{"full_name": repo, "head_sha": sha, "lean_toolchain": "leanprover/lean4:v4.37.1"}],
    )
    # Seed cached file blob so `get_decl` works offline
    blob = tmp_path / ".cache" / "blobs" / "community__physics-demo" / sha / rel_path
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_text(src, encoding="utf-8")

    decls_db = tmp_path / ".cache" / "gigalean_decls.db"
    decls_db.parent.mkdir(parents=True, exist_ok=True)
    upsert_repo_decls(decls_db, repo, sha, 1, extract_lean_declarations(src, repo=repo, rel_path=rel_path))
    build_lookup_sidecar(decls_db, decls_db.parent / "lookup.db")

    # Build sibling compiled_types.db alongside decls_db (auto-discovered by SnapshotManager!)
    compiled_db = tmp_path / ".cache" / "compiled_types.db"
    build_compiled_types_db(
        compiled_db,
        [
            {
                "repo": repo,
                "module": "Physics.Conserved",
                "path": rel_path,
                "name": "Physics.energy_gcd",
                "kind": "theorem",
                "elaborated_type": "∀ (m n : Nat), m.gcd n = n.gcd m",
                "conclusion": "m.gcd n = n.gcd m",
                "const_deps": ["Eq", "Nat", "Nat.gcd"],
                "conclusion_const_deps": ["Eq", "Nat", "Nat.gcd"],
                "binder_arity": 2,
                "is_prop": True,
                "is_private": False,
                "sorry_free": True,
                "commit_sha": sha,
                "toolchain": "leanprover/lean4:v4.37.1",
            },
            {
                # A theorem whose surface syntax hid `Finset.sum` behind a custom macro,
                # so ONLY the compiled `.olean` index knows `const_deps = ["Finset.sum", ...]`!
                "repo": repo,
                "module": "Physics.Sums",
                "path": "Physics/Sums.lean",
                "name": "Physics.sum_comm_macro",
                "kind": "theorem",
                "elaborated_type": "∀ (s : Finset Nat) (f : Nat → Nat), Finset.sum s f = Finset.sum s f",
                "conclusion": "Finset.sum s f = Finset.sum s f",
                "const_deps": ["Eq", "Finset", "Finset.sum", "Nat"],
                "conclusion_const_deps": ["Eq", "Finset.sum"],
                "binder_arity": 2,
                "is_prop": True,
                "is_private": False,
                "sorry_free": True,
                "commit_sha": sha,
                "toolchain": "leanprover/lean4:v4.37.1",
            },
            {
                # Hypothesis mentions `+` but conclusion is `n = k`: MUST NOT match `|- ?a + ?b = ?b + ?a`
                "repo": repo,
                "module": "Physics.Cancel",
                "path": "Physics/Cancel.lean",
                "name": "Physics.add_cancel_hyp_only",
                "kind": "theorem",
                "elaborated_type": "∀ (n m k : Nat), n + m = k + m → n = k",
                "conclusion": "n = k",
                "const_deps": ["Eq", "HAdd.hAdd", "Nat"],
                "conclusion_const_deps": ["Eq", "Nat"],
                "binder_arity": 4,
                "is_prop": True,
                "is_private": False,
                "sorry_free": True,
                "commit_sha": sha,
                "toolchain": "leanprover/lean4:v4.37.1",
            },
        ],
    )

    # Incremental upsert check
    up_meta = upsert_compiled_records(
        compiled_db,
        [
            {
                "repo": repo,
                "module": "Physics.Conserved",
                "path": rel_path,
                "name": "Physics.energy_gcd",
                "kind": "theorem",
                "elaborated_type": "∀ (m n : Nat), m.gcd n = n.gcd m",
                "conclusion": "m.gcd n = n.gcd m",
                "const_deps": ["Eq", "Nat", "Nat.gcd"],
                "conclusion_const_deps": ["Eq", "Nat", "Nat.gcd"],
                "sorry_free": True,
                "commit_sha": sha,
                "toolchain": "leanprover/lean4:v4.37.1",
            }
        ],
    )
    assert up_meta["decl_count"] == 3  # idempotent upsert!

    env = GigaLeanRLMEnv(tmp_path)
    try:
        # 1. `index_stats` exposes compiled counts
        st = env.loogle.index_stats()
        assert st["compiled_decl_count"] == 3
        assert st["compiled_repo_count"] == 1

        # 2. Querying `Finset.sum` (absent from syntactic decls_fts!) matches via `elaborated_olean`
        res_sum = env.type_search("Finset.sum, |- _ = _", include_upstream=False)
        assert res_sum["compiled_count"] >= 1
        assert any(
            h["name"] == "Physics.sum_comm_macro" and h["type_match_mode"] == "elaborated_olean"
            for h in res_sum["hits"]
        )

        # 3. `include_compiled=False` skips compiled `.olean` sidecar
        res_no_comp = env.type_search("Finset.sum, |- _ = _", include_upstream=False, include_compiled=False)
        assert res_no_comp["compiled_count"] == 0
        assert res_no_comp["count"] == 0

        # 4. Hypothesis-only `n + m = k + m → n = k` MUST NOT match `|- ?a + ?b = ?b + ?a`
        cidx = CompiledTypeIndex(db_path=compiled_db)
        try:
            bad = cidx.search("|- ?a + ?b = ?b + ?a", limit=10)
            assert all(h["name"] != "Physics.add_cancel_hyp_only" for h in bad)
        finally:
            cidx.close()

        # 5. Pinned hit in `decls_fts` gets enriched with `elaborated_type` AND `get_decl` hydrates it!
        res_gcd = env.type_search("|- Nat.gcd ?a ?b = Nat.gcd ?b ?a", include_upstream=False)
        gcd_hit = next(h for h in res_gcd["hits"] if h["name"] == "Physics.energy_gcd")
        assert gcd_hit["type_match_mode"] == "elaborated_olean"
        assert gcd_hit["elaborated_type"] == "∀ (m n : Nat), m.gcd n = n.gcd m"
        assert gcd_hit["decl_id"] is not None

        decl_doc = env.get_decl(gcd_hit["decl_id"])
        assert decl_doc["ok"] is True
        assert decl_doc["elaborated_type"] == "∀ (m n : Nat), m.gcd n = n.gcd m"
        assert "Nat.gcd" in decl_doc["compiled_const_deps"]
    finally:
        env.snapshots.close()

    # 6. Verify MCP + ASGI parameter parity (`deduplicate` & `include_compiled`)
    core = GigaLeanMCPCore(tmp_path)
    try:
        mcp_res = core.call_tool(
            "gigalean_type_search",
            {"query": "Finset.sum, |- _ = _", "include_upstream": False, "include_compiled": True, "deduplicate": True},
        )
        assert mcp_res["compiled_count"] == 1
        assert mcp_res["deduplicated"] is True
    finally:
        core.env.snapshots.close()

    app = create_asgi_app(tmp_path)

    async def _asgi_get(qs: str) -> tuple[int, dict]:
        sent: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            sent.append(msg)

        await app(
            {"type": "http", "method": "GET", "path": "/api/v1/typesearch", "query_string": qs.encode(), "headers": []},
            receive,
            send,
        )
        status = sent[0]["status"]
        body = b"".join(m.get("body", b"") for m in sent[1:])
        return status, json.loads(body.decode("utf-8"))

    status_on, body_on = asyncio.run(_asgi_get("q=Finset.sum&include_upstream=0&include_compiled=1&deduplicate=1"))
    assert status_on == 200
    assert body_on["compiled_count"] == 1
    assert body_on["deduplicated"] is True

    status_off, body_off = asyncio.run(_asgi_get("q=Finset.sum&include_upstream=0&include_compiled=0&deduplicate=0"))
    assert status_off == 200
    assert body_off["compiled_count"] == 0
    assert body_off["deduplicated"] is False


def test_fts5_v2_247m_selectivity_and_repo_token_planning():
    """Regression suite for 247M-scale SQLite FTS5 query-planning optimizations."""
    # 1. Never include `op_tokens : "opeq"` when a rare identifier exists
    p_rev = _build_fts_narrowing_plan(parse_loogle_query("ReverseBraided, |- _ = _"))
    assert p_rev[0]["kind"] == "single_rare"
    assert '"ReverseBraided"' in p_rev[0]["expr"]
    assert "op_tokens" not in p_rev[0]["expr"]

    # 2. Multi-dot chains prioritize leaf alphanumeric tokens over namespace prefixes
    p_out = _build_fts_narrowing_plan(
        parse_loogle_query("|- InitECandidate.Proofs.DeadStages713.Parallel.output10618 = _")
    )
    assert p_out[0]["kind"] == "single_rare"
    assert p_out[0]["expr"] == 'conclusion : "output10618"'

    # 3. Never expand alias OR (`Complex OR ℂ`) alongside a rare identifier
    p_mr = _build_fts_narrowing_plan(
        parse_loogle_query("Complex, |- maskedReadout coeff A _ = _")
    )
    assert p_mr[0]["kind"] == "single_rare"
    assert p_mr[0]["expr"] == 'conclusion : "maskedReadout"'
    assert "ℂ" not in p_mr[0]["expr"]

    # 4. Snake-case numeric identifiers preserved as exact FTS5 phrases; 1-char tokens stripped
    p_act = _build_fts_narrowing_plan(parse_loogle_query("|- internalFaults act_1975_93 = []"))
    assert p_act[0]["kind"] == "single_rare"
    assert '"act 1975 93"' in p_act[0]["expr"]

    # 5. Truncated multi-clause name substring (`"re_sta"`) never blocks Stage 1 rare constant
    p_gr = _build_fts_narrowing_plan(parse_loogle_query('GaussRat, "re_sta", |- _ = _'))
    assert p_gr[0]["kind"] == "single_rare"
    assert '"GaussRat"' in p_gr[0]["expr"]
    assert "re sta" not in p_gr[0]["expr"]
    assert "op_tokens" not in p_gr[0]["expr"]

    # 6. `name_substring` strips 1-char tokens and refuses <3-char wildcards
    assert _fts_phrase_for_substr("p_sorted_1'", prefix_wild=False) == 'name : "sorted"'
    assert _fts_phrase_for_substr("parameters_b", prefix_wild=False) == 'name : "parameters"'
    assert _fts_phrase_for_substr("a_b", prefix_wild=True) is None
    assert _build_fts_narrowing_stages(parse_loogle_query("Nat, |- ?a + ?b = ?b + ?a"))[0].count("OR") >= 1

    # 7. `_rarest_repo_fts_token` avoids stopword phrase merges (`the`, `lean`, `math`, `proofs`)
    assert _rarest_repo_fts_token("the-omega-institute/trureturing") == "trureturing"
    assert _rarest_repo_fts_token("cw-ggg/Weak-Omega-Y-BTBMS-3211") == "BTBMS"
    assert _rarest_repo_fts_token("MartinMikusat/lean-slovak-law") == "MartinMikusat"


def test_real_lean_olean_extraction_end_to_end(tmp_path):
    """End-to-end extraction & compiled search on a real Lean 4 `.olean` module (when Lean is installed)."""
    lean_bin, sysroot = find_lean_binary_and_sysroot()
    if lean_bin is None:
        pytest.skip("No local Lean 4 toolchain installed")

    records = extract_olean_records(
        ["Init.Data.Nat.Gcd"],
        repo="leanprover/lean4",
        toolchain="leanprover/lean4:local",
        lean_bin=lean_bin,
        sysroot=sysroot,
    )
    assert len(records) >= 15
    assert any(r["name"] == "Nat.gcd_comm" and "Nat.gcd" in r["conclusion_const_deps"] for r in records)

    db_path = tmp_path / "compiled_types.db"
    meta = build_compiled_types_db(db_path, records)
    assert meta["decl_count"] == len(records)

    idx = CompiledTypeIndex(db_path=db_path)
    try:
        hits = idx.search("|- Nat.gcd ?a ?b = Nat.gcd ?b ?a", limit=5)
        assert len(hits) >= 1
        assert hits[0]["name"] == "Nat.gcd_comm"
        assert hits[0]["type_match_mode"] == "elaborated_olean"
        assert hits[0]["sorry_scan_scope"] == "compiled_olean_kernel"
    finally:
        idx.close()


def test_t0_only_and_deduplicate_and_compiled_compose(tmp_path, monkeypatch):
    """Verify T0 assurance (`t0_only=True` / T0 preference), cross-repo dedup, and compiled `.olean` compose cleanly."""
    from gigalean.t0_corpus import init_t0_receipts_db, record_cone_receipts
    from gigalean.t3_audit import audit_repo_directory, init_t3_audit_db, upsert_repo_t3_audit

    # 1. Unit check: deduplicate_decl_hits prefers T0-verified copy over higher-star unverified community duplicate
    hits_in = [
        {
            "repo": "alice/popular-unverified",
            "path": "Lib/Add.lean",
            "line": 10,
            "name": "Add.comm_thm",
            "kind": "theorem",
            "type_sig": "(a b : Nat) : a + b = b + a",
            "conclusion": "a + b = b + a",
            "sorry_free": True,
            "is_private": False,
            "t0_verified": False,
        },
        {
            "repo": "bob/t0-verified",
            "path": "Lib/Add.lean",
            "line": 10,
            "name": "Add.comm_thm",
            "kind": "theorem",
            "type_sig": "(x y : Nat) : x + y = y + x",
            "conclusion": "x + y = y + x",
            "sorry_free": True,
            "is_private": False,
            "t0_verified": True,
            "assurance_level": "T0",
        },
    ]
    rmeta = {
        "alice/popular-unverified": {"trust_level": "community", "stars": 500},
        "bob/t0-verified": {"trust_level": "community", "stars": 10},
    }
    deduped, dstats = deduplicate_decl_hits(hits_in, repo_meta=rmeta)
    assert len(deduped) == 1
    assert dstats["collapsed_duplicates"] == 1
    assert deduped[0]["repo"] == "bob/t0-verified"
    assert deduped[0]["t0_verified"] is True
    assert deduped[0]["duplicate_count"] == 2
    assert deduped[0]["also_in"][0]["repo"] == "alice/popular-unverified"

    # 2. End-to-end LoogleEngine + RLMEnv check with T0 DB + syntactic duplicates + compiled-only hit
    root = tmp_path / "repo"
    sha_a, sha_b, sha_c = "1" * 40, "2" * 40, "3" * 40
    _write_minimal_repo_fixture(
        root,
        [
            {"full_name": "alice/popular-unverified", "head_sha": sha_a, "trust_level": "community", "stars": 500},
            {"full_name": "bob/t0-verified", "head_sha": sha_b, "trust_level": "community", "stars": 10},
            {"full_name": "carol/compiled-unverified", "head_sha": sha_c, "trust_level": "community", "stars": 5},
        ],
    )

    src_a = "namespace Add\ntheorem comm_unique_compose (a b : Nat) : a + b = b + a := Nat.add_comm a b\nend Add\n"
    src_b = "namespace Add\ntheorem comm_unique_compose (x y : Nat) : x + y = y + x := Nat.add_comm x y\nend Add\n"
    blob_b = root / ".cache" / "blobs" / "bob__t0-verified" / sha_b / "Lib" / "Add.lean"
    blob_b.parent.mkdir(parents=True, exist_ok=True)
    blob_b.write_text(src_b, encoding="utf-8")

    # Build T3 audit + T0 receipts DB where ONLY bob/t0-verified/Lib/Add.lean is T0-verified
    t3_db = root / ".cache" / "gigalean_t3_audit.db"
    t0_db = root / ".cache" / "gigalean_t0_receipts.db"
    init_t3_audit_db(t3_db)
    init_t0_receipts_db(t0_db)
    monkeypatch.setenv("GIGALEAN_T3_DB", str(t3_db))
    monkeypatch.setenv("GIGALEAN_T0_RECEIPTS_DB", str(t0_db))

    bob_dir = tmp_path / "bob_src"
    (bob_dir / "Lib").mkdir(parents=True)
    (bob_dir / "Lib" / "Add.lean").write_text(src_b, encoding="utf-8")
    audit_res = audit_repo_directory(bob_dir, full_name="bob/t0-verified", head_sha=sha_b)
    upsert_repo_t3_audit(t3_db, audit_res)
    f0 = audit_res["files"][0]
    record_cone_receipts(
        t0_db,
        [
            {
                "cone_sha256": f0["cone_sha256"],
                "source_sha256": f0["source_sha256"],
                "lean_toolchain": "leanprover/lean4:v4.37.1",
                "status": "t0_verified",
                "kernel_engine": "standard",
                "lane": "lane1_lake",
                "allowed_axioms": ["propext", "Classical.choice", "Quot.sound"],
                "receipt_blake3": "c" * 64,
                "ed25519_pubkey": "a" * 64,
                "ed25519_signature": "b" * 128,
                "receipt_verified": True,
                "receipt": {
                    "schema_version": 2,
                    "mode": "untrusted",
                    "kernel_engine": "standard",
                    "lane": "lane1_lake",
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "interface_hash": "d" * 64,
                    "files_audited": 1,
                    "forbidden_constructs_found": 0,
                    "per_file_interfaces": {"Lib/Add.lean": "e" * 64},
                    "receipt_blake3": "c" * 64,
                    "signature_alg": "ed25519-v1",
                    "ed25519_pubkey": "a" * 64,
                    "ed25519_signature": "b" * 128,
                },
                "source_repo": "bob/t0-verified",
                "source_path": "Lib/Add.lean",
                "source_head_sha": sha_b,
            }
        ],
    )

    decls_db = root / ".cache" / "gigalean_decls.db"
    upsert_repo_decls(decls_db, "alice/popular-unverified", sha_a, 1, extract_lean_declarations(src_a, repo="alice/popular-unverified", rel_path="Lib/Add.lean"))
    upsert_repo_decls(decls_db, "bob/t0-verified", sha_b, 1, extract_lean_declarations(src_b, repo="bob/t0-verified", rel_path="Lib/Add.lean"))
    build_lookup_sidecar(decls_db, root / ".cache" / "lookup.db")

    build_compiled_types_db(
        root / ".cache" / "compiled_types.db",
        [
            {
                "name": "Add.comm_unique_compose",
                "kind": "theorem",
                "module": "Lib.Add",
                "repo": "bob/t0-verified",
                "path": "Lib/Add.lean",
                "commit_sha": sha_b,
                "toolchain": "leanprover/lean4:v4.37.1",
                "elaborated_type": "∀ (x y : Nat), x + y = y + x",
                "conclusion": "x + y = y + x",
                "const_deps": ["Nat", "Eq", "HAdd.hAdd"],
                "conclusion_const_deps": ["Eq", "HAdd.hAdd"],
                "binder_arity": 2,
                "is_prop": True,
                "sorry_free": True,
                "is_private": False,
            },
            {
                "name": "CompiledOnly.comm_unique_compose_extra",
                "kind": "theorem",
                "module": "CompiledOnly.Add",
                "repo": "carol/compiled-unverified",
                "path": "CompiledOnly/Add.lean",
                "commit_sha": sha_c,
                "toolchain": "leanprover/lean4:v4.37.1",
                "elaborated_type": "∀ (a b : Nat), a + b = b + a",
                "conclusion": "a + b = b + a",
                "const_deps": ["Nat", "Eq", "HAdd.hAdd"],
                "conclusion_const_deps": ["Eq", "HAdd.hAdd"],
                "binder_arity": 2,
                "is_prop": True,
                "sorry_free": True,
                "is_private": False,
            },
        ],
    )

    env = GigaLeanRLMEnv(root)
    try:
        # Without t0_only: dedup picks T0-verified bob/t0-verified AND compiled-only carol hit is included
        res_all = env.type_search('"comm_unique_compose", |- ?a + ?b = ?b + ?a', include_upstream=False, include_compiled=True, deduplicate=True, t0_only=False)
        assert res_all["t0_only"] is False
        assert res_all["deduplicated"] is True
        assert res_all["collapsed_duplicates"] == 1
        repos_all = {h["repo"] for h in res_all["hits"]}
        assert "bob/t0-verified" in repos_all
        assert "carol/compiled-unverified" in repos_all

        # With t0_only=True: ONLY bob/t0-verified survives (unverified duplicate AND unverified compiled-only excluded)
        res_t0 = env.type_search('"comm_unique_compose", |- ?a + ?b = ?b + ?a', include_upstream=False, include_compiled=True, deduplicate=True, t0_only=True)
        assert res_t0["t0_only"] is True
        assert res_t0["deduplicated"] is True
        assert len(res_t0["hits"]) == 1
        bob_hit = res_t0["hits"][0]
        assert bob_hit["repo"] == "bob/t0-verified"
        assert bob_hit["t0_verified"] is True
        assert bob_hit["elaborated_type"] == "∀ (x y : Nat), x + y = y + x"
        assert bob_hit["decl_id"] is not None

        # get_decl hydrates BOTH compiled elaborated_type AND T0 assurance!
        decl_doc = env.get_decl(bob_hit["decl_id"])
        assert decl_doc["ok"] is True
        assert decl_doc["t0_verified"] is True
        assert decl_doc["elaborated_type"] == "∀ (x y : Nat), x + y = y + x"
    finally:
        env.snapshots.close()
