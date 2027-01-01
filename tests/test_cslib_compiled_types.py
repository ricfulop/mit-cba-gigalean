"""Tests for Area #2: Compiled `.olean` CSLib elaborated-type extraction & retrieval."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

from gigalean.common import repo_slug, write_json
from gigalean.compiled_types import (
    CompiledTypeIndex,
    build_compiled_types_db,
    discover_lake_olean_modules,
    index_cslib_pool_compiled_types,
    index_ready_cslib_pools,
)
from gigalean.loogle_engine import (
    build_lookup_sidecar,
    extract_lean_declarations,
    upsert_repo_decls,
)
from gigalean.mcp_server import GigaLeanMCPCore
from gigalean.snapshot import activate_snapshot_symlink
from gigalean.t0_corpus import upsert_base_pool
from gigalean.t0_pools import warm_cslib_pool
from gigalean.verify_loop import hybrid_search

CSLIB_REPO = "leanprover/cslib"
CSLIB_SHA = "96d264a41f1584f752bfc3f1542e13349eed8526"
MATHLIB_REPO = "leanprover-community/mathlib4"
MATHLIB_SHA = "1111111111111111111111111111111111111111"
COMMUNITY_REPO = "acme-formal/automata-playground"
COMMUNITY_SHA = "2222222222222222222222222222222222222222"


def _touch(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _seed_workspace_with_compiled_cslib(root: Path) -> tuple[Path, Path]:
    """Create a mini GigaLean workspace with snapshot decls.db + compiled_types.db."""
    write_json(
        root / "api" / "repos.json",
        {
            "repositories": [
                {
                    "full_name": MATHLIB_REPO,
                    "head_sha": MATHLIB_SHA,
                    "proof_assistant": "lean4",
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "formal_files": 5000,
                    "tier": "foundation",
                    "trust_level": "verified_core",
                    "primary_domain": "algebra",
                },
                {
                    "full_name": CSLIB_REPO,
                    "head_sha": CSLIB_SHA,
                    "proof_assistant": "lean4",
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "formal_files": 400,
                    "tier": "foundation",
                    "trust_level": "verified_core",
                    "primary_domain": "computer-science-verification",
                },
                {
                    "full_name": COMMUNITY_REPO,
                    "head_sha": COMMUNITY_SHA,
                    "proof_assistant": "lean4",
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "formal_files": 50,
                    "tier": "community-discovered",
                    "trust_level": "community",
                    "primary_domain": "computer-science-verification",
                },
            ]
        },
    )
    write_json(root / "index" / "manifest.json", {"shards": []})

    cslib_src = (
        "namespace Cslib.LTS\n"
        "theorem mtr_refl (s : State) : MTr s [] s := by sorry\n"
        "end Cslib.LTS\n"
    )
    comm_src = (
        "namespace AutomataExp\n"
        "theorem lts_ext_comm (x y : Nat) : x = y := by sorry\n"
        "end AutomataExp\n"
    )
    mathlib_src = (
        "namespace Algebra\n"
        "theorem ring_id (n : Nat) : n = n := rfl\n"
        "end Algebra\n"
    )

    decls_db = root / "data" / "gigalean_decls.db"
    decls_db.parent.mkdir(parents=True, exist_ok=True)
    for repo_name, sha, rel_path, src, dom in (
        (MATHLIB_REPO, MATHLIB_SHA, "Mathlib/Algebra/Group/Basic.lean", mathlib_src, "algebra"),
        (CSLIB_REPO, CSLIB_SHA, "Cslib/Foundations/Semantics/LTS/Basic.lean", cslib_src, "computer-science-verification"),
        (COMMUNITY_REPO, COMMUNITY_SHA, "AutomataExp/LTS.lean", comm_src, "computer-science-verification"),
    ):
        blob = root / ".cache" / "blobs" / repo_slug(repo_name) / sha / rel_path
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_text(src, encoding="utf-8")
        rows = extract_lean_declarations(src, repo=repo_name, rel_path=rel_path, domain=dom)
        upsert_repo_decls(decls_db, repo_name, sha, 1, rows)

    with sqlite3.connect(str(decls_db), isolation_level=None) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode = DELETE;")

    snap_root = root / "data" / "snapshots"
    snap_dir = snap_root / "snap-cslib-compiled-v1"
    snap_dir.mkdir(parents=True, exist_ok=True)
    snap_decls = snap_dir / "decls.db"
    snap_lookup = snap_dir / "lookup.db"
    snap_compiled = snap_dir / "compiled_types.db"
    snap_decls.write_bytes(decls_db.read_bytes())
    build_lookup_sidecar(snap_decls, snap_lookup, snapshot_id="snap-cslib-compiled-v1")

    compiled_records = [
        # Syntactically present in decls.db -> gets enriched with elaborated_type & const_deps
        {
            "repo": CSLIB_REPO,
            "module": "Cslib.Foundations.Semantics.LTS.Basic",
            "path": "Cslib/Foundations/Semantics/LTS/Basic.lean",
            "name": "Cslib.LTS.mtr_refl",
            "kind": "theorem",
            "elaborated_type": "∀ {State Label : Type} (lts : Cslib.LTS State Label) (s : State), lts.MTr s [] s",
            "conclusion": "lts.MTr s [] s",
            "const_deps": ["Cslib.LTS", "Cslib.LTS.MTr", "List.nil"],
            "conclusion_const_deps": ["Cslib.LTS.MTr", "List.nil"],
            "binder_arity": 3,
            "is_prop": True,
            "sorry_free": True,
            "commit_sha": CSLIB_SHA,
            "toolchain": "leanprover/lean4:v4.37.1",
        },
        # Generated structure ext theorem NOT present syntactically in decls.db -> compiled-only hit!
        {
            "repo": CSLIB_REPO,
            "module": "Cslib.Foundations.Semantics.LTS.Basic",
            "path": "Cslib/Foundations/Semantics/LTS/Basic.lean",
            "name": "Cslib.LTS.ext",
            "kind": "theorem",
            "elaborated_type": "∀ {State Label : Type} {x y : Cslib.LTS State Label}, x.Tr = y.Tr → x = y",
            "conclusion": "x = y",
            "const_deps": ["Cslib.LTS", "Cslib.LTS.Tr", "Eq"],
            "conclusion_const_deps": ["Eq"],
            "binder_arity": 5,
            "is_prop": True,
            "sorry_free": True,
            "commit_sha": CSLIB_SHA,
            "toolchain": "leanprover/lean4:v4.37.1",
        },
        # Community CS compiled declaration to verify CSLib ranks ahead when prefer_cslib=True
        {
            "repo": COMMUNITY_REPO,
            "module": "AutomataExp.LTS",
            "path": "AutomataExp/LTS.lean",
            "name": "AutomataExp.LTS.ext",
            "kind": "theorem",
            "elaborated_type": "∀ {State Label : Type} {x y : Cslib.LTS State Label} (h : True), x.Tr = y.Tr → x = y",
            "conclusion": "x = y",
            "const_deps": ["Cslib.LTS", "Cslib.LTS.Tr", "Eq", "True"],
            "conclusion_const_deps": ["Eq"],
            "binder_arity": 6,
            "is_prop": True,
            "sorry_free": True,
            "commit_sha": COMMUNITY_SHA,
            "toolchain": "leanprover/lean4:v4.37.1",
        },
        # Mathlib algebra compiled declaration to verify domain filtering works across non-reviewed repos too
        {
            "repo": MATHLIB_REPO,
            "module": "Mathlib.Algebra.Group.Basic",
            "path": "Mathlib/Algebra/Group/Basic.lean",
            "name": "Algebra.mul_one_elab",
            "kind": "theorem",
            "elaborated_type": "∀ {G : Type} (a : G), a * 1 = a",
            "conclusion": "a * 1 = a",
            "const_deps": ["HMul.hMul", "OfNat.ofNat", "Eq"],
            "conclusion_const_deps": ["HMul.hMul", "OfNat.ofNat", "Eq"],
            "binder_arity": 2,
            "is_prop": True,
            "sorry_free": True,
            "commit_sha": MATHLIB_SHA,
            "toolchain": "leanprover/lean4:v4.37.1",
        },
    ]
    build_compiled_types_db(snap_compiled, compiled_records)

    write_json(
        snap_dir / "snapshot.json",
        {
            "snapshot_id": "snap-cslib-compiled-v1",
            "built_at_utc": "2027-01-01T04:00:00Z",
            "decls_db": str(snap_decls),
            "lookup_db": str(snap_lookup),
            "compiled_types_db": str(snap_compiled),
        },
    )
    activate_snapshot_symlink(snap_root, snap_dir)
    return decls_db, snap_compiled


def test_discover_lake_olean_modules_root_and_package_modes(tmp_path: Path) -> None:
    # 1. Standalone leanprover/cslib pool layout
    standalone = tmp_path / "cslib_pool"
    _touch(standalone / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _touch(standalone / ".lake" / "build" / "lib" / "lean" / "Cslib" / "Foundations" / "Semantics" / "LTS" / "Basic.olean")
    _touch(standalone / ".lake" / "build" / "lib" / "lean" / "Cslib" / "Algorithms" / "Lean" / "TimeM.olean")
    _touch(standalone / ".lake" / "build" / "lib" / "lean" / "OtherMod.olean")
    _touch(standalone / ".lake" / "packages" / "mathlib" / ".lake" / "build" / "lib" / "lean" / "Mathlib.olean")

    sp, mods, tc, _sha = discover_lake_olean_modules(standalone, module_prefix="Cslib")
    assert tc == "leanprover/lean4:v4.37.1"
    assert mods == [
        "Cslib.Algorithms.Lean.TimeM",
        "Cslib.Foundations.Semantics.LTS.Basic",
    ]
    assert (standalone / ".lake" / "build" / "lib" / "lean").resolve() in sp
    assert (standalone / ".lake" / "packages" / "mathlib" / ".lake" / "build" / "lib" / "lean").resolve() in sp

    # 2. Downstream project layout with `.lake/packages/cslib` + lake-manifest.json rev fallback
    downstream = tmp_path / "downstream_proj"
    _touch(downstream / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _touch(
        downstream / "lake-manifest.json",
        json.dumps({"packages": [{"name": "cslib", "rev": CSLIB_SHA}]}),
    )
    _touch(downstream / ".lake" / "build" / "lib" / "lean" / "MyDemo.olean")
    _touch(
        downstream / ".lake" / "packages" / "cslib" / ".lake" / "build" / "lib" / "lean" / "Cslib" / "Init.olean"
    )
    _touch(
        downstream / ".lake" / "packages" / "batteries" / ".lake" / "build" / "lib" / "lean" / "Batteries.olean"
    )

    sp_root, mods_root, _, _ = discover_lake_olean_modules(downstream, module_prefix="Cslib")
    assert mods_root == []
    sp_pkg, mods_pkg, tc_pkg, sha_pkg = discover_lake_olean_modules(
        downstream, package_name="cslib", module_prefix="Cslib"
    )
    assert mods_pkg == ["Cslib.Init"]
    assert tc_pkg == "leanprover/lean4:v4.37.1"
    assert sha_pkg == CSLIB_SHA
    assert (downstream / ".lake" / "packages" / "cslib" / ".lake" / "build" / "lib" / "lean").resolve() in sp_pkg
    assert (downstream / ".lake" / "packages" / "batteries" / ".lake" / "build" / "lib" / "lean").resolve() in sp_pkg


def test_compiled_cslib_search_domain_boosting_and_get_decl_hydration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decls_db, snap_compiled = _seed_workspace_with_compiled_cslib(tmp_path)
    monkeypatch.setenv("GIGALEAN_DECLS_DB", str(decls_db))
    monkeypatch.setenv("GIGALEAN_VBM_DB", str(tmp_path / "data" / "vbm_store.db"))
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")

    # Direct CompiledTypeIndex domain filtering & prefer_cslib ranking
    idx = CompiledTypeIndex(db_path=snap_compiled)
    try:
        cs_hits = idx.search(
            "Cslib.LTS.Tr",
            domain="computer-science-verification",
            prefer_cslib=True,
            repo_meta={
                CSLIB_REPO: {"primary_domain": "computer-science-verification", "trust_level": "verified_core"},
                COMMUNITY_REPO: {"primary_domain": "computer-science-verification", "trust_level": "community"},
                MATHLIB_REPO: {"primary_domain": "algebra", "trust_level": "verified_core"},
            },
            limit=10,
        )
        assert len(cs_hits) == 2
        assert cs_hits[0]["repo"] == CSLIB_REPO
        assert cs_hits[0]["name"] == "Cslib.LTS.ext"
        assert cs_hits[0]["is_cslib_core"] is True
        assert cs_hits[0]["is_foundation_core"] is True
        assert cs_hits[0]["domain"] == "computer-science-verification"
        assert cs_hits[0]["type_match_mode"] == "elaborated_olean"
        assert cs_hits[1]["repo"] == COMMUNITY_REPO
        assert cs_hits[1]["is_cslib_core"] is False

        # Domain filter excludes CS hits when searching algebra, and surfaces Mathlib algebra hits
        alg_lts = idx.search("Cslib.LTS.Tr", domain="algebra", prefer_cslib=True, limit=10)
        assert alg_lts == []
        alg_mul = idx.search("HMul.hMul", domain="algebra", prefer_mathlib=True, limit=10)
        assert len(alg_mul) == 1
        assert alg_mul[0]["repo"] == MATHLIB_REPO
        assert alg_mul[0]["domain"] == "algebra"
    finally:
        idx.close()

    # End-to-end through GigaLeanLoogleEngine + hybrid_search + get_decl
    core = GigaLeanMCPCore(tmp_path)
    env = core.env

    # (a) Compiled-only generated `Cslib.LTS.ext` surfaces under CS domain & lands in directly_callable
    res_cs = hybrid_search(
        env,
        "Cslib.LTS.Tr, |- ?x = ?y",
        domain="computer-science-verification",
        include_upstream=False,
    )
    assert res_cs["prefer_cslib"] is True
    assert res_cs["cslib_core_count"] >= 1
    assert any(
        h["name"] == "Cslib.LTS.ext"
        and h["repo"] == CSLIB_REPO
        and h["type_match_mode"] == "elaborated_olean"
        and h["is_foundation_core"] is True
        for h in res_cs["directly_callable"]
    )
    assert any(h["repo"] == COMMUNITY_REPO for h in res_cs["external_reference"])

    # (b) Explicit prefer_cslib=False keeps compiled CSLib hit out of directly_callable
    res_no_boost = hybrid_search(
        env,
        "Cslib.LTS.Tr, |- ?x = ?y",
        domain="computer-science-verification",
        prefer_cslib=False,
        include_upstream=False,
    )
    assert res_no_boost["prefer_cslib"] is False
    assert all(h["repo"] != CSLIB_REPO for h in res_no_boost["directly_callable"])
    assert any(
        h["name"] == "Cslib.LTS.ext" and h["is_cslib_core"] is True and h["is_foundation_core"] is False
        for h in res_no_boost["external_reference"]
    )

    # (c) Syntactically indexed CSLib lemma gets enriched + get_decl hydrates elaborated_type
    ts_mtr = env.type_search(
        '"mtr_refl"',
        domain="computer-science-verification",
        include_upstream=False,
    )
    assert ts_mtr["compiled_count"] >= 1
    mtr_hit = next(h for h in ts_mtr["hits"] if h["name"] == "Cslib.LTS.mtr_refl")
    assert mtr_hit["type_match_mode"] == "elaborated_olean"
    assert "Cslib.LTS.MTr" in (mtr_hit.get("const_deps") or [])
    assert mtr_hit.get("decl_id")

    decl_doc = env.get_decl(mtr_hit["decl_id"])
    assert decl_doc["elaborated_type"] is not None
    assert "Cslib.LTS" in decl_doc["elaborated_type"]


def test_warm_cslib_pool_wires_header_snapshots_and_compiled_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pools_dir = tmp_path / "pools"
    t0_db = tmp_path / "t0_receipts.db"
    compiled_db = tmp_path / "compiled_types.db"
    captured_mathlib_kwargs: dict[str, Any] = {}
    compiled_calls: list[dict[str, Any]] = []

    def _fake_warm_mathlib_pool(pdir: Path, dbp: Path, **kwargs: Any) -> dict[str, Any]:
        captured_mathlib_kwargs.update(kwargs)
        mdir = pdir / f"mathlib_{str(kwargs.get('mathlib_rev', ''))[:8]}"
        _touch(mdir / ".lake" / "build" / "lib" / "lean" / "Mathlib.olean")
        return {"ok": True, "pool_dir": str(mdir), "status": "ready"}

    def _fake_run(cmd: list[str], **kwargs: Any) -> Any:
        cwd = Path(kwargs.get("cwd") or tmp_path)
        if cmd[:2] == ["git", "checkout"]:
            _touch(cwd / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
        elif cmd[:2] == ["lake", "build"]:
            _touch(cwd / ".lake" / "build" / "lib" / "lean" / "Cslib" / "Init.olean")

        class _P:
            returncode = 0
            stdout = "ok"
            stderr = ""

        return _P()

    def _fake_index_cslib(pool_dir: Path, output_db: Path, **kwargs: Any) -> dict[str, Any]:
        compiled_calls.append({"pool_dir": Path(pool_dir), "output_db": Path(output_db), **kwargs})
        return {"ok": True, "decl_count": 42, "extracted_decls": 42, "output": str(output_db)}

    monkeypatch.setattr("gigalean.t0_pools.warm_mathlib_pool", _fake_warm_mathlib_pool)
    monkeypatch.setattr("gigalean.t0_pools.prefetch_manifest_packages", lambda *a, **kw: {})
    monkeypatch.setattr("gigalean.t0_pools.subprocess.run", _fake_run)
    monkeypatch.setattr("gigalean.compiled_types.index_cslib_pool_compiled_types", _fake_index_cslib)

    # First call: fresh build -> forwards warm_header_snapshots=False and invokes compiled_types extraction
    res1 = warm_cslib_pool(
        pools_dir,
        t0_db,
        lean_toolchain="leanprover/lean4:v4.37.1",
        mathlib_rev=MATHLIB_SHA,
        cslib_rev=CSLIB_SHA,
        warm_header_snapshots=False,
        compiled_types_db=compiled_db,
    )
    assert res1["ok"] is True
    assert captured_mathlib_kwargs.get("warm_header_snapshots") is False
    assert res1["compiled_types"]["ok"] is True
    assert res1["compiled_types"]["decl_count"] == 42
    assert len(compiled_calls) == 1
    assert compiled_calls[0]["commit_sha"] == CSLIB_SHA
    assert compiled_calls[0]["toolchain"] == "leanprover/lean4:v4.37.1"

    # Second call: cached pool -> still triggers compiled_types indexing cleanly
    res2 = warm_cslib_pool(
        pools_dir,
        t0_db,
        lean_toolchain="leanprover/lean4:v4.37.1",
        mathlib_rev=MATHLIB_SHA,
        cslib_rev=CSLIB_SHA,
        compiled_types_db=compiled_db,
    )
    assert res2["ok"] is True
    assert res2["cached"] is True
    assert res2["compiled_types"]["ok"] is True
    assert len(compiled_calls) == 2

    # Non-fatal when compiled extraction raises
    def _boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("lean binary unavailable")

    monkeypatch.setattr("gigalean.compiled_types.index_cslib_pool_compiled_types", _boom)
    res3 = warm_cslib_pool(
        pools_dir,
        t0_db,
        lean_toolchain="leanprover/lean4:v4.37.1",
        mathlib_rev=MATHLIB_SHA,
        cslib_rev=CSLIB_SHA,
        compiled_types_db=compiled_db,
    )
    assert res3["ok"] is True
    assert res3["compiled_types"]["ok"] is False
    assert "lean binary unavailable" in res3["compiled_types"]["error"]


def test_index_ready_cslib_pools_and_cli_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pools_dir = tmp_path / "pools"
    t0_db = tmp_path / "t0_receipts.db"
    out_db = tmp_path / "compiled_types.db"

    pool_registered = pools_dir / "leanprover_lean4_v4_37_1__cslib_96d264a41f15__aaaaaaaa"
    _touch(pool_registered / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _touch(pool_registered / ".lake" / "build" / "lib" / "lean" / "Cslib" / "Init.olean")

    pool_newer = pools_dir / "leanprover_lean4_v4_37_1__cslib_dddddddddddd__eeeeeeee"
    _touch(pool_newer / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _touch(pool_newer / ".lake" / "build" / "lib" / "lean" / "Cslib" / "Init.olean")

    # Failed & warming DB pools with leftover .lake/build MUST NOT be scanned by filesystem fallback
    pool_failed = pools_dir / "leanprover_lean4_v4_37_1__cslib_ffffffffffff__11111111"
    _touch(pool_failed / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _touch(pool_failed / ".lake" / "build" / "lib" / "lean" / "Cslib" / "Init.olean")

    pool_warming = pools_dir / "leanprover_lean4_v4_37_1__cslib_222222222222__33333333"
    _touch(pool_warming / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _touch(pool_warming / ".lake" / "build" / "lib" / "lean" / "Cslib" / "Init.olean")

    pool_fs_only = pools_dir / "leanprover_lean4_v4_37_1__cslib_bbbbbbbbbbbb__cccccccc"
    _touch(pool_fs_only / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _touch(pool_fs_only / ".lake" / "build" / "lib" / "lean" / "Cslib" / "Init.olean")

    upsert_base_pool(
        t0_db,
        {
            "pool_key": pool_registered.name,
            "lean_toolchain": "leanprover/lean4:v4.37.1",
            "mathlib_rev": MATHLIB_SHA,
            "cslib_rev": CSLIB_SHA,
            "pool_dir": str(pool_registered),
            "status": "ready",
            "warmed_at_utc": "2026-01-01T00:00:00Z",
            "last_used_at_utc": "2026-01-01T00:00:00Z",
            "pool_kind": "cslib",
        },
    )
    newer_sha = "dddddddddddddddddddddddddddddddddddddddd"
    upsert_base_pool(
        t0_db,
        {
            "pool_key": pool_newer.name,
            "lean_toolchain": "leanprover/lean4:v4.37.1",
            "mathlib_rev": MATHLIB_SHA,
            "cslib_rev": newer_sha,
            "pool_dir": str(pool_newer),
            "status": "ready",
            "warmed_at_utc": "2026-06-01T00:00:00Z",
            "last_used_at_utc": "2026-06-01T00:00:00Z",
            "pool_kind": "cslib",
        },
    )
    upsert_base_pool(
        t0_db,
        {
            "pool_key": pool_failed.name,
            "lean_toolchain": "leanprover/lean4:v4.37.1",
            "mathlib_rev": MATHLIB_SHA,
            "cslib_rev": "f" * 40,
            "pool_dir": str(pool_failed),
            "status": "failed",
            "pool_kind": "cslib",
        },
    )
    upsert_base_pool(
        t0_db,
        {
            "pool_key": pool_warming.name,
            "lean_toolchain": "leanprover/lean4:v4.37.1",
            "mathlib_rev": MATHLIB_SHA,
            "cslib_rev": "2" * 40,
            "pool_dir": str(pool_warming),
            "status": "warming",
            "pool_kind": "cslib",
        },
    )

    seen_shas: list[str] = []

    def _fake_extract(modules: list[str], **kwargs: Any) -> list[dict[str, Any]]:
        sha = str(kwargs.get("commit_sha") or "")
        seen_shas.append(sha)
        return [
            {
                "repo": kwargs.get("repo") or CSLIB_REPO,
                "module": modules[0],
                "name": f"{modules[0]}.shared_thm",
                "kind": "theorem",
                "elaborated_type": f"∀ (n : Nat), n = n -- {sha or 'fs'}",
                "conclusion": "n = n",
                "const_deps": ["Nat", "Eq"],
                "conclusion_const_deps": ["Eq"],
                "binder_arity": 1,
                "is_prop": True,
                "sorry_free": True,
                "commit_sha": sha,
                "toolchain": kwargs.get("toolchain") or "leanprover/lean4:v4.37.1",
            }
        ]

    monkeypatch.setattr("gigalean.compiled_types.extract_olean_records", _fake_extract)

    summary = index_ready_cslib_pools(t0_db, pools_dir, out_db, append=False)
    assert summary["ok"] is True
    # Only the 2 ready DB pools + 1 unregistered FS pool should be found (failed & warming MUST be skipped!)
    assert summary["pools_found"] == 3
    assert summary["pools_indexed"] == 3
    assert summary["total_extracted_decls"] == 3
    assert ("f" * 40) not in seen_shas
    assert ("2" * 40) not in seen_shas
    assert out_db.is_file()

    # Freshest ready pool (newer_sha) MUST win the upsert over the older ready pool
    with sqlite3.connect(str(out_db)) as conn:
        row = conn.execute(
            "SELECT commit_sha FROM compiled_decls WHERE name = 'Cslib.Init.shared_thm'"
        ).fetchone()
        assert row is not None and row[0] == newer_sha

    # Fault isolation: if one pool raises an exception during extraction, healthy pools still index
    def _flaky_extract(modules: list[str], **kwargs: Any) -> list[dict[str, Any]]:
        if kwargs.get("commit_sha") == CSLIB_SHA:
            raise RuntimeError("corrupt olean header")
        return _fake_extract(modules, **kwargs)

    monkeypatch.setattr("gigalean.compiled_types.extract_olean_records", _flaky_extract)
    flaky_db = tmp_path / "flaky.db"
    summary_flaky = index_ready_cslib_pools(t0_db, pools_dir, flaky_db, append=False)
    assert summary_flaky["ok"] is True
    assert summary_flaky["pools_found"] == 3
    assert summary_flaky["pools_indexed"] == 2
    assert any(not p.get("ok") and "corrupt olean header" in str(p.get("error", "")) for p in summary_flaky["results"])

    monkeypatch.setattr("gigalean.compiled_types.extract_olean_records", _fake_extract)

    # Verify single-pool helper directly too
    single = index_cslib_pool_compiled_types(pool_registered, tmp_path / "single.db", append=False)
    assert single["ok"] is True
    assert single["repo"] == CSLIB_REPO
    assert single["decl_count"] == 1

    # Verify scripts/build_compiled_types_index.py CLI wiring for --cslib-pool and --from-t0-cslib-pools
    import scripts.build_compiled_types_index as cli_mod

    monkeypatch.setattr(
        sys,
        "argv",
        ["build_compiled_types_index.py", "--cslib-pool", str(pool_registered), "--output", str(tmp_path / "cli1.db")],
    )
    assert cli_mod.main() == 0
    assert (tmp_path / "cli1.db").is_file()

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build_compiled_types_index.py",
            "--from-t0-cslib-pools",
            "--t0-db",
            str(t0_db),
            "--pools-dir",
            str(pools_dir),
            "--output",
            str(tmp_path / "cli2.db"),
        ],
    )
    assert cli_mod.main() == 0
    assert (tmp_path / "cli2.db").is_file()


def test_compiled_cslib_not_starved_by_large_mathlib_corpus(tmp_path: Path) -> None:
    """Regression: 300+ short Mathlib decls must NOT starve CSLib/CS hits behind fetch_cap."""
    db_path = tmp_path / "large_compiled.db"
    records: list[dict[str, Any]] = []
    for i in range(300):
        records.append(
            {
                "repo": MATHLIB_REPO,
                "module": "Mathlib.Data.Nat.Basic",
                "path": "Mathlib/Data/Nat/Basic.lean",
                "name": f"Nat.m{i}",
                "kind": "theorem",
                "elaborated_type": "Nat → Nat",
                "conclusion": "Nat",
                "const_deps": ["Nat"],
                "conclusion_const_deps": ["Nat"],
                "binder_arity": 1,
                "is_prop": True,
                "sorry_free": True,
                "commit_sha": MATHLIB_SHA,
                "toolchain": "leanprover/lean4:v4.37.1",
            }
        )
    # Two longer CSLib Nat declarations that would lose on raw LENGTH(elaborated_type)
    records.append(
        {
            "repo": CSLIB_REPO,
            "module": "Cslib.Algorithms.Lean.TimeM",
            "path": "Cslib/Algorithms/Lean/TimeM.lean",
            "name": "Cslib.Algorithms.Lean.TimeM.time_tick_nat",
            "kind": "theorem",
            "elaborated_type": "∀ (n : Nat) (x : Nat) (y : Nat) (z : Nat), n + x + y + z = z + y + x + n",
            "conclusion": "n + x + y + z = z + y + x + n",
            "const_deps": ["Nat", "HAdd.hAdd", "Eq"],
            "conclusion_const_deps": ["Eq"],
            "binder_arity": 4,
            "is_prop": True,
            "sorry_free": True,
            "commit_sha": CSLIB_SHA,
            "toolchain": "leanprover/lean4:v4.37.1",
        }
    )
    records.append(
        {
            "repo": COMMUNITY_REPO,
            "module": "AutomataExp.Time",
            "path": "AutomataExp/Time.lean",
            "name": "AutomataExp.Time.nat_bound",
            "kind": "theorem",
            "elaborated_type": "∀ (a b c d : Nat), a + b + c + d = d + c + b + a",
            "conclusion": "a + b + c + d = d + c + b + a",
            "const_deps": ["Nat", "HAdd.hAdd", "Eq"],
            "conclusion_const_deps": ["Eq"],
            "binder_arity": 4,
            "is_prop": True,
            "sorry_free": True,
            "commit_sha": COMMUNITY_SHA,
            "toolchain": "leanprover/lean4:v4.37.1",
        }
    )
    build_compiled_types_db(db_path, records)

    repo_meta = {
        MATHLIB_REPO: {"primary_domain": "algebra", "trust_level": "verified_core"},
        CSLIB_REPO: {"primary_domain": "computer-science-verification", "trust_level": "verified_core"},
        COMMUNITY_REPO: {"primary_domain": "computer-science-verification", "trust_level": "community"},
    }
    idx = CompiledTypeIndex(db_path=db_path)
    try:
        # 1. Domain-filtered CS search MUST find BOTH CSLib and community CS decls despite 300 shorter Mathlib rows
        cs_dom_hits = idx.search(
            "Nat",
            domain="computer-science-verification",
            prefer_cslib=True,
            repo_meta=repo_meta,
            limit=10,
        )
        assert [h["repo"] for h in cs_dom_hits] == [CSLIB_REPO, COMMUNITY_REPO]

        # 2. Global prefer_cslib=True search (no domain filter) MUST still surface CSLib at the top
        global_cslib_hits = idx.search(
            "Nat",
            prefer_cslib=True,
            repo_meta=repo_meta,
            limit=10,
        )
        assert any(h["repo"] == CSLIB_REPO for h in global_cslib_hits)
        assert global_cslib_hits[0]["repo"] == CSLIB_REPO
    finally:
        idx.close()


def test_compiled_types_concurrent_writes_are_thread_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: concurrent compiled_types.db writes serialize cleanly via lock + mkstemp."""
    import concurrent.futures

    out_db = tmp_path / "concurrent_compiled.db"
    pools: list[tuple[Path, str]] = []
    for i in range(4):
        p = tmp_path / f"pool_{i}"
        _touch(p / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
        _touch(p / ".lake" / "build" / "lib" / "lean" / "Cslib" / f"Mod{i}.olean")
        pools.append((p, f"{i:040x}"))

    def _fake_extract(modules: list[str], **kwargs: Any) -> list[dict[str, Any]]:
        m = modules[0]
        return [
            {
                "repo": CSLIB_REPO,
                "module": m,
                "name": f"{m}.thm",
                "kind": "theorem",
                "elaborated_type": "∀ (n : Nat), n = n",
                "conclusion": "n = n",
                "const_deps": ["Nat", "Eq"],
                "conclusion_const_deps": ["Eq"],
                "binder_arity": 1,
                "is_prop": True,
                "sorry_free": True,
                "commit_sha": kwargs.get("commit_sha") or "",
                "toolchain": "leanprover/lean4:v4.37.1",
            }
        ]

    monkeypatch.setattr("gigalean.compiled_types.extract_olean_records", _fake_extract)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [
            ex.submit(index_cslib_pool_compiled_types, pdir, out_db, commit_sha=sha, append=True)
            for pdir, sha in pools
        ]
        results = [f.result() for f in futs]

    assert all(r["ok"] for r in results)
    with sqlite3.connect(str(out_db)) as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM compiled_decls").fetchall()}
    assert names == {f"Cslib.Mod{i}.thm" for i in range(4)}
