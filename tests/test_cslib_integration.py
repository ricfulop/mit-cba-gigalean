"""Tests for CSLib integration across GigaLean retrieval, T3 audit, T0 overlay pools, and portal highlights."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.asgi_app import create_asgi_app
from gigalean.common import repo_slug, write_json
from gigalean.loogle_engine import (
    build_lookup_sidecar,
    extract_lean_declarations,
    is_cslib_core_repo,
    is_foundation_core_repo,
    manifest_requires_cslib,
    parse_optional_bool,
    resolve_prefer_cslib,
    upsert_repo_decls,
)
from gigalean.mcp_server import GigaLeanMCPCore
from gigalean.snapshot import activate_snapshot_symlink
from gigalean.t0_corpus import (
    init_t0_receipts_db,
    list_base_pools,
    make_cslib_pool_key,
    make_pool_key,
    select_unverified_t0_work_queue,
    upsert_base_pool,
    verify_lake_project_t0,
)
from gigalean.t0_pools import (
    cslib_pool_dir_for_key,
    find_ready_cslib_pool_dir,
    find_ready_pool_for_toolchain,
    pool_dir_for_key,
    prune_pools,
    seed_workspace_from_cslib_pool,
    warm_cslib_pool,
)
from gigalean.t3_audit import (
    audit_repo_directory,
    export_t0_work_queue,
    init_t3_audit_db,
    parse_lake_manifest,
    query_repo_t3,
    query_t3_summary,
    upsert_repo_t3_audit,
)
from gigalean.verify_loop import (
    extract_missing_lemma_queries,
    hybrid_search,
    partition_foundation_hits,
    subgoal_retrieve,
)
from test_asgi_app import _call_asgi

MATHLIB_REPO = "leanprover-community/mathlib4"
MATHLIB_SHA = "58f6e1abecd1dd1ec62c854c5c1d0aa266502bcf"
CSLIB_REPO = "leanprover/cslib"
CSLIB_SHA = "96d264a41f1584f752bfc3f1542e13349eed8526"
COMMUNITY_REPO = "example-org/automata-exp"
COMMUNITY_SHA = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def _write(base: Path, rel: str, content: str) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def _seed_cslib_retrieval_workspace(root: Path) -> Path:
    """Seed an offline snapshot containing Mathlib, canonical CSLib, and a community CS repo."""
    write_json(
        root / "api" / "summary.json",
        {
            "checked_at_utc": "2026-12-31T12:00:00Z",
            "lean4_total_files": 300,
            "grand_total_formal_files": 300,
            "total_repositories": 3,
        },
    )
    write_json(
        root / "api" / "taxonomy.json",
        {"domains": [{"slug": "computer-science-verification", "files": 200}]},
    )
    write_json(root / "api" / "changes.json", {"changed_repos": []})
    write_json(
        root / "api" / "repos.json",
        {
            "repositories": [
                {
                    "full_name": MATHLIB_REPO,
                    "head_sha": MATHLIB_SHA,
                    "default_branch": "master",
                    "proof_assistant": "lean4",
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "formal_files": 100,
                    "tier": "core-foundation",
                    "trust_level": "verified_core",
                    "primary_domain": "algebra",
                },
                {
                    "full_name": CSLIB_REPO,
                    "head_sha": CSLIB_SHA,
                    "default_branch": "main",
                    "proof_assistant": "lean4",
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "formal_files": 100,
                    "tier": "core-foundation",
                    "trust_level": "verified_core",
                    "primary_domain": "computer-science-verification",
                },
                {
                    "full_name": COMMUNITY_REPO,
                    "head_sha": COMMUNITY_SHA,
                    "default_branch": "main",
                    "proof_assistant": "lean4",
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "formal_files": 100,
                    "tier": "community-discovered",
                    "trust_level": "community",
                    "primary_domain": "computer-science-verification",
                },
            ]
        },
    )
    write_json(root / "index" / "manifest.json", {"shards": []})

    files_mathlib = {
        "Mathlib/Data/List/Sort.lean": (
            "namespace List\n"
            "theorem bisim_helper (n : Nat) : n = n := rfl\n"
            "end List\n"
        ),
    }
    files_cslib = {
        "Cslib/Foundations/Semantics/LTS/Bisimulation.lean": (
            "namespace Cslib.LTS\n"
            "theorem bisim_refl (s : Nat) : s = s := rfl\n"
            "theorem mtr_trans (a b : Nat) : a + b = b + a := by omega\n"
            "end Cslib.LTS\n"
        ),
    }
    files_comm = {
        "AutomataExp/Bisim.lean": (
            "namespace AutomataExp\n"
            "theorem bisim_refl (s : Int) : s = s := rfl\n"
            "theorem mtr_trans (a b : Nat) : a + b = b + a := by omega\n"
            "end AutomataExp\n"
        ),
    }

    decls_db = root / "data" / "gigalean_decls.db"
    decls_db.parent.mkdir(parents=True, exist_ok=True)
    for repo_name, sha, fdict, dom in (
        (MATHLIB_REPO, MATHLIB_SHA, files_mathlib, "algebra"),
        (CSLIB_REPO, CSLIB_SHA, files_cslib, "computer-science-verification"),
        (COMMUNITY_REPO, COMMUNITY_SHA, files_comm, "computer-science-verification"),
    ):
        rows = []
        for rel_path, src in fdict.items():
            blob = root / ".cache" / "blobs" / repo_slug(repo_name) / sha / rel_path
            blob.parent.mkdir(parents=True, exist_ok=True)
            blob.write_text(src, encoding="utf-8")
            rows.extend(extract_lean_declarations(src, repo=repo_name, rel_path=rel_path, domain=dom))
        upsert_repo_decls(decls_db, repo_name, sha, len(fdict), rows)

    with sqlite3.connect(str(decls_db), isolation_level=None) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode = DELETE;")

    snap_root = root / "data" / "snapshots"
    snap_dir = snap_root / "snap-cslib-v1"
    snap_dir.mkdir(parents=True, exist_ok=True)
    snap_decls = snap_dir / "decls.db"
    snap_lookup = snap_dir / "lookup.db"
    snap_decls.write_bytes(decls_db.read_bytes())
    build_lookup_sidecar(snap_decls, snap_lookup, snapshot_id="snap-cslib-v1")
    write_json(
        snap_dir / "snapshot.json",
        {
            "snapshot_id": "snap-cslib-v1",
            "built_at_utc": "2026-12-31T12:00:00Z",
            "decls_db": str(snap_decls),
            "lookup_db": str(snap_lookup),
        },
    )
    activate_snapshot_symlink(snap_root, snap_dir)
    return decls_db


# ---------------------------------------------------------------------------
# 1. Domain-aware CSLib core boosting & foundation-aware verify_loop
# ---------------------------------------------------------------------------


def test_cslib_helper_resolution_and_manifest_detection(tmp_path: Path) -> None:
    assert is_cslib_core_repo("leanprover/cslib") is True
    assert is_cslib_core_repo("cslib-community/cslib-frontier") is False
    assert is_foundation_core_repo("leanprover/cslib", include_cslib=False) is False
    assert is_foundation_core_repo("leanprover/cslib", include_cslib=True) is True
    assert is_foundation_core_repo("leanprover-community/mathlib4", include_cslib=False) is True

    assert parse_optional_bool(None) is None
    assert parse_optional_bool("auto") is None
    assert parse_optional_bool("true") is True
    assert parse_optional_bool("0") is False

    manifest_doc = {
        "version": "1.1.0",
        "packagesDir": ".lake/packages",
        "packages": [
            {
                "name": "cslib",
                "type": "git",
                "url": "https://github.com/leanprover/cslib",
                "rev": CSLIB_SHA,
            }
        ],
    }
    manifest_file = _write(tmp_path / "proj", "lake-manifest.json", json.dumps(manifest_doc))
    manifest_json = json.dumps(manifest_doc)
    assert manifest_requires_cslib(manifest_doc) is True
    assert manifest_requires_cslib(manifest_json) is True
    # Safe-by-default: filesystem paths are ignored unless allow_filesystem=True
    assert manifest_requires_cslib(manifest_file) is False
    assert manifest_requires_cslib(str(manifest_file)) is False
    assert manifest_requires_cslib(tmp_path / "proj") is False
    assert manifest_requires_cslib(manifest_file, allow_filesystem=True) is True
    assert manifest_requires_cslib(str(manifest_file), allow_filesystem=True) is True
    assert manifest_requires_cslib(tmp_path / "proj", allow_filesystem=True) is True
    # Oversized inline JSON (>256 KiB) is rejected
    oversized = '{"packages":[{"name":"cslib","pad":"' + ("x" * 300_000) + '"}]}'
    assert manifest_requires_cslib(oversized) is False
    assert manifest_requires_cslib({"packages": [{"name": "mathlib", "rev": MATHLIB_SHA}]}) is False

    # Resolution rules
    assert resolve_prefer_cslib(None, domain="computer-science-verification") is True
    assert resolve_prefer_cslib(False, domain="computer-science-verification") is False
    assert resolve_prefer_cslib(None, domain="algebra", lake_manifest=manifest_file) is False
    assert resolve_prefer_cslib(None, domain="algebra", lake_manifest=manifest_file, allow_filesystem=True) is True
    assert resolve_prefer_cslib(None, domain="algebra", lake_manifest=manifest_json) is True
    assert resolve_prefer_cslib(None, failed_code="import Cslib.Foundations.Semantics.LTS.Basic\n") is True
    assert resolve_prefer_cslib(None, domain="algebra") is False


def test_cslib_core_boosting_across_engine_verify_loop_rest_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decls_db = _seed_cslib_retrieval_workspace(tmp_path)
    monkeypatch.setenv("GIGALEAN_DECLS_DB", str(decls_db))
    monkeypatch.setenv("GIGALEAN_VBM_DB", str(tmp_path / "data" / "vbm_store.db"))
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")

    cslib_manifest_json = json.dumps(
        {
            "version": "1.1.0",
            "packages": [
                {"name": "mathlib", "type": "git", "rev": MATHLIB_SHA},
                {"name": "cslib", "type": "git", "url": "https://github.com/leanprover/cslib", "rev": CSLIB_SHA},
            ],
        }
    )
    cslib_manifest = _write(
        tmp_path / "downstream_cslib_proj",
        "lake-manifest.json",
        cslib_manifest_json,
    )

    core = GigaLeanMCPCore(tmp_path)
    env = core.env

    # (a) Non-CS domain without manifest -> CSLib is NOT promoted into directly_callable
    res_plain = hybrid_search(env, '"bisim_refl"', include_upstream=False)
    assert res_plain["prefer_cslib"] is False
    assert res_plain["cslib_core_count"] == 0
    assert all(h["repo"] != CSLIB_REPO for h in res_plain["directly_callable"])
    assert any(h["repo"] == CSLIB_REPO and h["is_cslib_core"] is True and h["is_foundation_core"] is False for h in res_plain["external_reference"])

    # (b) CS domain auto-enables prefer_cslib -> CSLib ranked first & placed in directly_callable
    res_cs = hybrid_search(env, '"bisim_refl"', domain="computer-science-verification", include_upstream=False)
    assert res_cs["prefer_cslib"] is True
    assert res_cs["cslib_core_count"] >= 1
    assert res_cs["foundation_core_count"] >= 1
    assert res_cs["declarations"][0]["repo"] == CSLIB_REPO
    assert any(h["repo"] == CSLIB_REPO and h["is_foundation_core"] is True for h in res_cs["directly_callable"])
    assert any(h["repo"] == COMMUNITY_REPO for h in res_cs["external_reference"])

    # (b2) Canonical deduplication (PR #37) treats leanprover/cslib as core and collapses identical community copies
    res_dedup = env.type_search(
        '"mtr_trans"',
        domain="computer-science-verification",
        include_upstream=False,
        deduplicate=True,
    )
    assert res_dedup["deduplicated"] is True
    assert res_dedup["collapsed_duplicates"] >= 1
    assert res_dedup["hits"][0]["repo"] == CSLIB_REPO
    assert any(alt["repo"] == COMMUNITY_REPO for alt in (res_dedup["hits"][0].get("also_in") or []))

    # (c) Explicit prefer_cslib=False overrides domain auto-boost
    res_override = hybrid_search(
        env,
        '"bisim_refl"',
        domain="computer-science-verification",
        prefer_cslib=False,
        include_upstream=False,
    )
    assert res_override["prefer_cslib"] is False
    assert res_override["cslib_core_count"] == 0

    # (d) inline lake-manifest JSON auto-activates CSLib core boost even without CS domain;
    #     server filesystem paths MUST be ignored (no arbitrary disk probe).
    res_manifest = hybrid_search(env, '"bisim_refl"', lake_manifest=cslib_manifest_json, include_upstream=False)
    assert res_manifest["prefer_cslib"] is True
    assert res_manifest["cslib_core_count"] >= 1
    assert res_manifest["directly_callable"][0]["repo"] == CSLIB_REPO

    res_manifest_path_blocked = hybrid_search(
        env, '"bisim_refl"', lake_manifest=str(cslib_manifest), include_upstream=False
    )
    assert res_manifest_path_blocked["prefer_cslib"] is False
    assert res_manifest_path_blocked["cslib_core_count"] == 0

    # (d2) Filtering explicitly to repo="leanprover/cslib" with prefer_cslib=True keeps CSLib in directly_callable
    res_cslib_repo = hybrid_search(
        env, '"bisim_refl"', repo=CSLIB_REPO, prefer_cslib=True, include_upstream=False
    )
    assert res_cslib_repo["prefer_cslib"] is True
    assert res_cslib_repo["cslib_core_count"] >= 1
    assert any(h["repo"] == CSLIB_REPO for h in res_cslib_repo["directly_callable"])

    # (e) subgoal_retrieve detects Cslib import + extracts qualified Cslib.* identifiers
    qs = extract_missing_lemma_queries(
        failed_code="import Cslib.Foundations.Semantics.LTS.Basic\nexample := Cslib.LTS.bisim_refl",
        diagnostic="unknown identifier 'Cslib.LTS.mtr_trans'",
    )
    assert "Cslib.LTS.mtr_trans" in qs
    assert "Cslib.LTS.bisim_refl" in qs

    sg = subgoal_retrieve(
        env,
        failed_code="import Cslib.Foundations.Semantics.LTS.Basic\nexample := Cslib.LTS.bisim_refl",
        diagnostic="unknown identifier 'Cslib.LTS.bisim_refl'",
        include_upstream=False,
    )
    assert sg["prefer_cslib"] is True
    assert sg["cslib_core_count"] >= 1
    assert any(h["repo"] == CSLIB_REPO for h in sg["directly_callable"])

    # (f) MCP tool calls forward inline lake_manifest JSON and reject server filesystem paths
    mcp_res = core.call_tool(
        "gigalean_hybrid_search",
        {"query": '"bisim_refl"', "lake_manifest": cslib_manifest_json, "include_upstream": False},
    )
    assert mcp_res["prefer_cslib"] is True
    assert mcp_res["cslib_core_count"] >= 1

    mcp_path_blocked = core.call_tool(
        "gigalean_hybrid_search",
        {"query": '"bisim_refl"', "lake_manifest": str(cslib_manifest), "include_upstream": False},
    )
    assert mcp_path_blocked["prefer_cslib"] is False
    assert mcp_path_blocked["cslib_core_count"] == 0

    mcp_ts = core.call_tool(
        "gigalean_type_search",
        {"query": '"bisim_refl"', "prefer_cslib": True, "include_upstream": False},
    )
    assert mcp_ts["prefer_cslib"] is True
    assert mcp_ts["hits"][0]["repo"] == CSLIB_REPO

    # (g) ASGI REST endpoints honor prefer_cslib & inline lake_manifest JSON, and ignore filesystem paths
    app = create_asgi_app(tmp_path)
    st_get, _hdrs, body_get = asyncio.run(
        _call_asgi(
            app,
            "GET",
            "/api/v1/typesearch",
            query=urlencode(
                {
                    "q": '"bisim_refl"',
                    "domain": "computer-science-verification",
                    "include_upstream": "false",
                }
            ),
        )
    )
    assert st_get == 200
    doc_get = json.loads(body_get)
    assert doc_get["prefer_cslib"] is True
    assert doc_get["hits"][0]["repo"] == CSLIB_REPO

    st_hyb, _hdrs2, body_hyb = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/search/hybrid",
            body=json.dumps(
                {
                    "query": '"bisim_refl"',
                    "lake_manifest": cslib_manifest_json,
                    "include_upstream": False,
                }
            ).encode("utf-8"),
        )
    )
    assert st_hyb == 200
    doc_hyb = json.loads(body_hyb)
    assert doc_hyb["prefer_cslib"] is True
    assert doc_hyb["cslib_core_count"] >= 1

    st_hyb_fs, _hdrs3, body_hyb_fs = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/search/hybrid",
            body=json.dumps(
                {
                    "query": '"bisim_refl"',
                    "lake_manifest": str(cslib_manifest),
                    "include_upstream": False,
                }
            ).encode("utf-8"),
        )
    )
    assert st_hyb_fs == 200
    doc_hyb_fs = json.loads(body_hyb_fs)
    assert doc_hyb_fs["prefer_cslib"] is False
    assert doc_hyb_fs["cslib_core_count"] == 0

    st_batch_fs, _hdrs4, body_batch_fs = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/typesearch/batch",
            body=json.dumps(
                {
                    "queries": ['"bisim_refl"'],
                    "lake_manifest": str(cslib_manifest),
                    "include_upstream": False,
                }
            ).encode("utf-8"),
        )
    )
    assert st_batch_fs == 200
    doc_batch_fs = json.loads(body_batch_fs)
    assert doc_batch_fs["prefer_cslib"] is False
    assert doc_batch_fs["foundation_core_count"] == 0

    # (h) Local CLI supports bare `--prefer-cslib` and local filesystem `--lake-manifest`
    import scripts.gigalean as cli_script

    cli_out: list[dict[str, Any]] = []
    monkeypatch.setattr(cli_script, "_emit", lambda doc, _as_json: cli_out.append(doc))
    monkeypatch.setattr(
        sys,
        "argv",
        ["gigalean.py", "--root", str(tmp_path), "typesearch", '"bisim_refl"', "--prefer-cslib", "--no-upstream"],
    )
    cli_script.main()
    assert cli_out[-1]["prefer_cslib"] is True
    assert cli_out[-1]["hits"][0]["repo"] == CSLIB_REPO

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "gigalean.py",
            "--root",
            str(tmp_path),
            "typesearch",
            '"bisim_refl"',
            "--lake-manifest",
            str(cslib_manifest),
            "--no-upstream",
        ],
    )
    cli_script.main()
    assert cli_out[-1]["prefer_cslib"] is True
    assert cli_out[-1]["hits"][0]["repo"] == CSLIB_REPO

    # Partition helper directly
    dc, ext = partition_foundation_hits(
        [{"repo": MATHLIB_REPO}, {"repo": CSLIB_REPO}, {"repo": COMMUNITY_REPO}],
        include_cslib=True,
    )
    assert [h["repo"] for h in dc] == [MATHLIB_REPO, CSLIB_REPO]
    assert [h["repo"] for h in ext] == [COMMUNITY_REPO]


# ---------------------------------------------------------------------------
# 2. T3 audit cslib_rev extraction + Pre-warmed CSLib T0 .olean overlay pools
# ---------------------------------------------------------------------------


def test_t3_audit_extracts_cslib_rev_and_migrates_legacy_db(tmp_path: Path) -> None:
    manifest_text = json.dumps(
        {
            "version": "1.1.0",
            "packagesDir": ".lake/packages",
            "packages": [
                {"name": "mathlib", "type": "git", "url": "https://github.com/leanprover-community/mathlib4", "rev": MATHLIB_SHA},
                {"name": "batteries", "type": "git", "rev": "1111111111111111111111111111111111111111"},
                {"name": "cslib", "type": "git", "url": "https://github.com/leanprover/cslib", "rev": CSLIB_SHA},
            ],
        }
    )
    parsed = parse_lake_manifest(manifest_text)
    assert parsed["mathlib_rev"] == MATHLIB_SHA
    assert parsed["cslib_rev"] == CSLIB_SHA

    # Reject non-hex / git-flag injection revs in parse_lake_manifest
    bad_manifest = json.dumps(
        {
            "version": "1.1.0",
            "packages": [
                {"name": "mathlib", "type": "git", "rev": "--upload-pack=evil"},
                {"name": "cslib", "type": "git", "rev": "../../etc/passwd"},
            ],
        }
    )
    parsed_bad = parse_lake_manifest(bad_manifest)
    assert parsed_bad["mathlib_rev"] is None
    assert parsed_bad["cslib_rev"] is None

    repo_dir = tmp_path / "cs_downstream"
    _write(repo_dir, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _write(repo_dir, "lakefile.toml", 'name = "cs_downstream"\n[[require]]\nname = "cslib"\n[[lean_lib]]\nname = "CsDown"\n')
    _write(repo_dir, "lake-manifest.json", manifest_text)
    _write(repo_dir, "CsDown/Main.lean", "import Cslib.Foundations.Semantics.LTS.Basic\ntheorem ok : 1 = 1 := rfl\n")

    # Build a true pre-migration legacy t3 DB (drop cslib_rev from lake_projects)
    t3_db = tmp_path / "legacy_t3.db"
    init_t3_audit_db(t3_db)
    legacy_dir = tmp_path / "legacy_repo"
    _write(legacy_dir, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _write(legacy_dir, "lakefile.toml", 'name = "legacy"\n[[lean_lib]]\nname = "Legacy"\n')
    _write(legacy_dir, "Legacy/Main.lean", "theorem ok : 1 = 1 := rfl\n")
    upsert_repo_t3_audit(t3_db, audit_repo_directory(legacy_dir, full_name="legacy/repo", head_sha="0" * 40))
    with sqlite3.connect(str(t3_db)) as conn:
        for (idx_name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='lake_projects' AND sql LIKE '%cslib_rev%'"
        ).fetchall():
            conn.execute(f'DROP INDEX IF EXISTS "{idx_name}"')
        conn.execute("ALTER TABLE lake_projects DROP COLUMN cslib_rev")
        cols_before = {str(r[1]) for r in conn.execute("PRAGMA table_info(lake_projects)").fetchall()}
        assert "cslib_rev" not in cols_before

    # Read-only queries succeed cleanly BEFORE migration
    pre_summ = query_t3_summary(t3_db)
    assert pre_summ["top_cslib_pools"] == []
    pre_repo = query_repo_t3(t3_db, "legacy/repo")
    assert pre_repo is not None and pre_repo["projects"][0]["cslib_rev"] is None
    pre_queue = export_t0_work_queue(t3_db)
    assert pre_queue[0]["cslib_rev"] is None

    # Migration adds cslib_rev cleanly via ALTER TABLE
    init_t3_audit_db(t3_db)
    with sqlite3.connect(str(t3_db)) as conn:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(lake_projects)").fetchall()}
        assert "cslib_rev" in cols

    # True pre-migration legacy t0_receipts.db (drop cslib_rev & pool_kind columns)
    legacy_t0_db = tmp_path / "legacy_t0.db"
    init_t0_receipts_db(legacy_t0_db)
    upsert_base_pool(
        legacy_t0_db,
        {
            "pool_key": "tc__mathlib",
            "lean_toolchain": "leanprover/lean4:v4.37.1",
            "mathlib_rev": MATHLIB_SHA,
            "pool_dir": "/tmp/ml",
            "status": "ready",
            "olean_count": 10,
            "size_bytes": 1000,
        },
    )
    with sqlite3.connect(str(legacy_t0_db)) as conn:
        for (idx_name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='t0_base_pools' AND (sql LIKE '%cslib%' OR sql LIKE '%pool_kind%')"
        ).fetchall():
            conn.execute(f'DROP INDEX IF EXISTS "{idx_name}"')
        conn.execute("ALTER TABLE t0_base_pools DROP COLUMN cslib_rev")
        conn.execute("ALTER TABLE t0_base_pools DROP COLUMN pool_kind")
        pcols_before = {str(r[1]) for r in conn.execute("PRAGMA table_info(t0_base_pools)").fetchall()}
        assert "cslib_rev" not in pcols_before and "pool_kind" not in pcols_before
    pre_pools = list_base_pools(legacy_t0_db)
    assert len(pre_pools) == 1
    assert pre_pools[0]["pool_kind"] == "mathlib"
    assert pre_pools[0]["cslib_rev"] is None
    init_t0_receipts_db(legacy_t0_db)
    with sqlite3.connect(str(legacy_t0_db)) as conn:
        pcols = {str(r[1]) for r in conn.execute("PRAGMA table_info(t0_base_pools)").fetchall()}
        assert {"pool_kind", "cslib_rev"}.issubset(pcols)

    rep = audit_repo_directory(repo_dir, full_name="org/cs-downstream", head_sha="b" * 40)
    assert rep["cslib_revs"] == [CSLIB_SHA]
    assert rep["projects"][0]["cslib_rev"] == CSLIB_SHA
    upsert_repo_t3_audit(t3_db, rep)

    summ = query_t3_summary(t3_db)
    assert len(summ["top_cslib_pools"]) == 1
    assert summ["top_cslib_pools"][0]["cslib_rev"] == CSLIB_SHA
    assert summ["top_cslib_pools"][0]["mathlib_rev"] == MATHLIB_SHA

    repo_q = query_repo_t3(t3_db, "org/cs-downstream")
    assert repo_q is not None
    assert repo_q["projects"][0]["cslib_rev"] == CSLIB_SHA

    queue = export_t0_work_queue(t3_db)
    by_repo = {item["repo"]: item for item in queue}
    assert by_repo["org/cs-downstream"]["cslib_rev"] == CSLIB_SHA


def test_cslib_t0_pool_warming_seeding_isolation_pruning_and_queue_boost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gigalean.t0_pools as pools_mod

    pools_dir = tmp_path / "t0-pools"
    t0_db = tmp_path / "t0_receipts.db"
    t3_db = tmp_path / "t3_audit.db"
    tc = "leanprover/lean4:v4.37.1"

    # Mock subprocess.run to simulate git clone, mathlib `lake exe cache get`, and `lake build --offline Cslib`
    calls: list[list[str]] = []

    def _fake_run(cmd: list[str], cwd: str | None = None, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(cmd))
        wd = Path(cwd) if cwd else tmp_path
        if cmd[:2] == ["git", "init"]:
            (wd / ".git").mkdir(parents=True, exist_ok=True)
            _write(wd, ".git/config", "[core]\n\trepositoryformatversion = 0\n")
            _write(wd, ".git/HEAD", "ref: refs/heads/main\n")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:3] == ["git", "checkout", "--quiet"]:
            # Populate cslib or mathlib repo skeleton depending on remote URL
            cfg = (wd / ".git" / "config").read_text(encoding="utf-8") if (wd / ".git" / "config").is_file() else ""
            if "leanprover/cslib" in cfg or ".tmp_cslib_" in wd.name:
                _write(wd, "lean-toolchain", f"{tc}\n")
                _write(wd, "Cslib.lean", "import Cslib.Foundations.Semantics.LTS.Basic\n")
                _write(wd, "Cslib/Foundations/Semantics/LTS/Basic.lean", "structure LTS where\n")
                _write(
                    wd,
                    "lake-manifest.json",
                    json.dumps(
                        {
                            "version": "1.1.0",
                            "packages": [
                                {"name": "mathlib", "type": "git", "rev": MATHLIB_SHA},
                            ],
                        }
                    ),
                )
            else:
                _write(wd, "lean-toolchain", f"{tc}\n")
                _write(wd, "Mathlib.lean", "")
                _write(wd, "lake-manifest.json", json.dumps({"version": "1.1.0", "packages": []}))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:3] == ["git", "remote", "add"]:
            _write(wd, ".git/config", f"[remote \"origin\"]\n\turl = {cmd[3]}\n")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:2] == ["git", "fetch"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:4] == ["lake", "exe", "cache", "get"]:
            _write(wd, ".lake/build/lib/lean/Mathlib.olean", "mathlib-olean-bytes")
            _write(wd, ".lake/packages/batteries/.lake/build/lib/lean/Batteries.olean", "bat-olean")
            return subprocess.CompletedProcess(cmd, 0, "downloaded cache\n", "")
        if cmd[:3] == ["lake", "build", "--offline"] and "Cslib" in cmd:
            # Verify Mathlib base pool was seeded before building Cslib!
            assert (wd / ".lake" / "packages" / "mathlib").exists()
            _write(wd, ".lake/build/lib/lean/Cslib.olean", "cslib-root-olean")
            _write(wd, ".lake/build/lib/lean/Cslib/Foundations/Semantics/LTS/Basic.olean", "cslib-lts-olean")
            return subprocess.CompletedProcess(cmd, 0, "Build completed successfully.\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(pools_mod.subprocess, "run", _fake_run)

    # 1. Warm CSLib overlay pool WITHOUT passing mathlib_rev -> auto-discovers mathlib_rev & warms Mathlib base pool first!
    w1 = warm_cslib_pool(pools_dir, t0_db, lean_toolchain=tc, cslib_rev=CSLIB_SHA)
    assert w1["ok"] is True
    assert w1["cached"] is False
    assert w1["pool_kind"] == "cslib"
    assert w1["mathlib_rev"] == MATHLIB_SHA
    assert w1["cslib_rev"] == CSLIB_SHA
    assert w1["olean_count"] == 2
    assert Path(w1["pool_dir"]).is_dir()

    # Second call is instant cache hit
    calls_before = len(calls)
    w2 = warm_cslib_pool(pools_dir, t0_db, lean_toolchain=tc, cslib_rev=CSLIB_SHA, mathlib_rev=MATHLIB_SHA)
    assert w2["ok"] is True and w2["cached"] is True
    assert len(calls) == calls_before

    # 2. Both pools are registered in t0_base_pools with distinct pool_kind
    all_pools = list_base_pools(t0_db)
    kinds = {p["pool_kind"]: p for p in all_pools}
    assert "mathlib" in kinds and "cslib" in kinds
    assert kinds["cslib"]["cslib_rev"] == CSLIB_SHA
    assert kinds["mathlib"]["cslib_rev"] is None

    # 3. Mathlib-only lookup by toolchain MUST NOT return the CSLib overlay pool
    ml_match = find_ready_pool_for_toolchain(t0_db, pools_dir, lean_toolchain=tc)
    assert ml_match is not None
    assert "__cslib_" not in ml_match[0].name
    assert ml_match[1] == MATHLIB_SHA

    # 4. CSLib lookup finds ready pool with and without mathlib_rev
    found_exact = find_ready_cslib_pool_dir(t0_db, pools_dir, lean_toolchain=tc, cslib_rev=CSLIB_SHA, mathlib_rev=MATHLIB_SHA)
    found_by_crev = find_ready_cslib_pool_dir(t0_db, pools_dir, lean_toolchain=tc, cslib_rev=CSLIB_SHA)
    found_by_tc = find_ready_cslib_pool_dir(t0_db, pools_dir, lean_toolchain=tc)
    assert found_exact == found_by_crev == found_by_tc == Path(w1["pool_dir"])

    # 5. Symlink & hardlink workspace seeding overlay .lake/packages/cslib cleanly
    proj_sym = tmp_path / "proj_sym"
    proj_sym.mkdir()
    st_sym = seed_workspace_from_cslib_pool(Path(w1["pool_dir"]), proj_sym, mode="symlink")
    assert st_sym["symlinked"] >= 1
    assert (proj_sym / ".lake" / "packages" / "cslib" / ".lake" / "build" / "lib" / "lean" / "Cslib.olean").is_file()
    # Writable .git/config shim (not a symlink to read-only pool)
    git_cfg = proj_sym / ".lake" / "packages" / "cslib" / ".git" / "config"
    assert git_cfg.is_file() and not git_cfg.is_symlink()

    proj_hl = tmp_path / "proj_hl"
    proj_hl.mkdir()
    st_hl = seed_workspace_from_cslib_pool(Path(w1["pool_dir"]), proj_hl, mode="hardlink")
    assert st_hl["hardlinked"] + st_hl["copied"] >= 2
    assert (proj_hl / ".lake" / "packages" / "cslib" / ".lake" / "build" / "lib" / "lean" / "Cslib.olean").is_file()

    # 6. Queue boosts warmed CSLib project ahead of cold CSLib project
    init_t3_audit_db(t3_db)
    for name, crev in (("org/warm-cslib-app", CSLIB_SHA), ("org/cold-cslib-app", "2" * 40)):
        rdir = tmp_path / name.replace("/", "_")
        _write(rdir, "lean-toolchain", f"{tc}\n")
        _write(rdir, "lakefile.toml", 'name = "app"\n[[require]]\nname = "cslib"\n[[lean_lib]]\nname = "App"\n')
        _write(
            rdir,
            "lake-manifest.json",
            json.dumps(
                {
                    "version": "1.1.0",
                    "packages": [
                        {"name": "mathlib", "type": "git", "rev": MATHLIB_SHA},
                        {"name": "cslib", "type": "git", "url": "https://github.com/leanprover/cslib", "rev": crev},
                    ],
                }
            ),
        )
        _write(rdir, "App/Main.lean", f"theorem t_{crev[:6]} : 1 = 1 := rfl\n")
        upsert_repo_t3_audit(t3_db, audit_repo_directory(rdir, full_name=name, head_sha="3" * 40))

    q = select_unverified_t0_work_queue(t3_db, t0_db, prefer_warmed_pools=True)
    assert [it["repo"] for it in q] == ["org/warm-cslib-app", "org/cold-cslib-app"]
    assert q[0]["cslib_pool_ready"] is True
    assert q[0]["lane"] == "lane2_cslib"
    assert q[1]["cslib_pool_ready"] is False

    # 7. verify_lake_project_t0 hits the pre-warmed CSLib pool before prefetch_manifest_packages
    import gigalean.t0_corpus as corpus_mod

    warm_repo_dir = tmp_path / "org_warm-cslib-app"
    monkeypatch.setattr(corpus_mod, "discover_installed_toolchains", lambda: [tc])
    monkeypatch.setattr(corpus_mod, "_has_bwrap", lambda: False)
    monkeypatch.setattr(corpus_mod, "find_turbo_lean_binary", lambda: None)

    bwrap_cmds: list[list[str]] = []

    def _fake_bwrap(cmd_args: list[str], *, proj_dir: Path, **_kw: Any) -> subprocess.CompletedProcess[str]:
        bwrap_cmds.append(list(cmd_args))
        # Confirm pre-warmed CSLib .olean was overlaid into .lake/packages/cslib!
        assert (proj_dir / ".lake" / "packages" / "cslib" / ".lake" / "build" / "lib" / "lean" / "Cslib.olean").is_file()
        if cmd_args[:2] == ["lake", "build"]:
            _write(proj_dir, ".lake/build/lib/lean/App/Main.olean", "built-app-olean")
            return subprocess.CompletedProcess(cmd_args, 0, "Build completed.\n", "")
        if cmd_args[:3] == ["lake", "env", "lean"]:
            return subprocess.CompletedProcess(
                cmd_args,
                0,
                "OK|App.Main|decls=1|axioms=propext|unsafe=|imports=Init\n",
                "",
            )
        return subprocess.CompletedProcess(cmd_args, 0, "", "")

    monkeypatch.setattr(corpus_mod, "_run_offline_bwrap_command", _fake_bwrap)
    vres = verify_lake_project_t0(
        warm_repo_dir,
        full_name="org/warm-cslib-app",
        head_sha="3" * 40,
        t0_db_path=t0_db,
        state_dir=tmp_path / "t0_state",
        pools_dir=pools_dir,
    )
    assert vres["ok"] is True
    assert vres["status"] == "t0_verified"
    assert vres["lane"] == "lane2_cslib"
    assert vres["pool_hit"] is True
    assert vres["cslib_pool_hit"] is True
    assert vres["cslib_rev"] == CSLIB_SHA
    assert vres["files_verified"] == 1

    # 8. LRU pruning evicts CSLib overlay pools cleanly under tight budget
    pruned = prune_pools(pools_dir, t0_db, max_bytes=0)
    assert pruned["evicted_count"] == 2
    assert make_cslib_pool_key(tc, MATHLIB_SHA, CSLIB_SHA) in pruned["evicted_pools"]
    assert make_pool_key(tc, MATHLIB_SHA) in pruned["evicted_pools"]


# ---------------------------------------------------------------------------
# 2b. Security, symlink dereference, cascade pruning, and dep detection regressions
# ---------------------------------------------------------------------------


def test_cslib_pool_rev_validation_and_early_failure_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gigalean.t0_pools as pools_mod

    pools_dir = tmp_path / "pools"
    t0_db = tmp_path / "t0_receipts.db"
    tc = "leanprover/lean4:v4.37.1"

    # Reject non-hex / git flag injection / path traversal revs before spawning subprocesses
    for bad_crev in ("--upload-pack=evil", "../../etc/passwd", "not-a-hex-sha", "abc"):
        res = warm_cslib_pool(pools_dir, t0_db, lean_toolchain=tc, cslib_rev=bad_crev)
        assert res["ok"] is False
        assert "invalid cslib_rev" in res["error_summary"].lower()

    res_bad_mrev = warm_cslib_pool(
        pools_dir, t0_db, lean_toolchain=tc, cslib_rev=CSLIB_SHA, mathlib_rev="--exec=pwn"
    )
    assert res_bad_mrev["ok"] is False
    assert "invalid mathlib_rev" in res_bad_mrev["error_summary"].lower()

    # Simulate early git fetch failure -> staging `.tmp_cslib_*` directory MUST be removed & pool_dir == ""
    def _fail_fetch(cmd: list[str], cwd: str | None = None, **_kw: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["git", "fetch"]:
            assert "--" in cmd
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: could not fetch")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(pools_mod.subprocess, "run", _fail_fetch)
    res_fail = warm_cslib_pool(pools_dir, t0_db, lean_toolchain=tc, cslib_rev=CSLIB_SHA)
    assert res_fail["ok"] is False
    assert res_fail["status"] == "failed"
    assert res_fail["pool_dir"] == ""
    leftovers = list(pools_dir.glob(".tmp_cslib_*"))
    assert leftovers == []


def test_cslib_pool_hardlink_dereferences_symlinks_and_prune_preserves_backing_mathlib(
    tmp_path: Path,
) -> None:
    from gigalean.header_snapshots import POOL_SNAPSHOTS_DIRNAME

    pools_dir = tmp_path / "pools"
    t0_db = tmp_path / "t0_receipts.db"
    tc = "leanprover/lean4:v4.37.1"
    mrev_a = "1111111111111111111111111111111111111111"
    mrev_b = "2222222222222222222222222222222222222222"

    # Build Mathlib Pool A (backing CSLib) and Mathlib Pool B (standalone)
    ml_a = pool_dir_for_key(pools_dir, make_pool_key(tc, mrev_a))
    _write(ml_a, ".lake/build/lib/lean/Mathlib.olean", "M" * 400)
    _write(ml_a, f"{POOL_SNAPSHOTS_DIRNAME}/Mathlib.snap", "snap-bytes")
    _write(ml_a, ".git/config", "[core]\n")

    ml_b = pool_dir_for_key(pools_dir, make_pool_key(tc, mrev_b))
    _write(ml_b, ".lake/build/lib/lean/Mathlib.olean", "B" * 400)

    # Build CSLib Pool depending on Mathlib Pool A via symlinked `.lake/packages/mathlib/.lake`
    cs_dir = cslib_pool_dir_for_key(pools_dir, make_cslib_pool_key(tc, mrev_a, CSLIB_SHA))
    _write(cs_dir, ".lake/build/lib/lean/Cslib.olean", "C" * 300)
    _write(cs_dir, ".git/config", "[core]\n")
    (cs_dir / ".lake" / "packages" / "mathlib").mkdir(parents=True, exist_ok=True)
    (cs_dir / ".lake" / "packages" / "mathlib" / ".lake").symlink_to(ml_a / ".lake")
    (cs_dir / ".lake" / "packages" / "mathlib" / POOL_SNAPSHOTS_DIRNAME).symlink_to(
        ml_a / POOL_SNAPSHOTS_DIRNAME
    )

    # 1. Hardlink seeding MUST dereference symlinked subdirs & skip POOL_SNAPSHOTS_DIRNAME + .git
    proj = tmp_path / "hardlink_proj"
    proj.mkdir()
    stats = seed_workspace_from_cslib_pool(cs_dir, proj, mode="hardlink")
    assert stats["hardlinked"] + stats["copied"] >= 2
    cs_olean = proj / ".lake" / "packages" / "cslib" / ".lake" / "build" / "lib" / "lean" / "Cslib.olean"
    assert cs_olean.is_file() and not cs_olean.is_symlink()
    ml_olean = proj / ".lake" / "packages" / "mathlib" / ".lake" / "build" / "lib" / "lean" / "Mathlib.olean"
    assert ml_olean.is_file() and not ml_olean.is_symlink()
    assert not (proj / ".lake" / "packages" / "mathlib" / POOL_SNAPSHOTS_DIRNAME).exists()

    # 2. Register pools with timestamps: Mathlib A is OLDEST, Mathlib B is MIDDLE, CSLib (on A) is NEWEST
    upsert_base_pool(
        t0_db,
        {
            "pool_key": make_pool_key(tc, mrev_a),
            "lean_toolchain": tc,
            "mathlib_rev": mrev_a,
            "pool_dir": str(ml_a),
            "status": "ready",
            "olean_count": 1,
            "size_bytes": 500,
            "warmed_at_utc": "2026-01-01T00:00:00Z",
            "last_used_at_utc": "2026-01-01T00:00:00Z",
            "pool_kind": "mathlib",
        },
    )
    upsert_base_pool(
        t0_db,
        {
            "pool_key": make_pool_key(tc, mrev_b),
            "lean_toolchain": tc,
            "mathlib_rev": mrev_b,
            "pool_dir": str(ml_b),
            "status": "ready",
            "olean_count": 1,
            "size_bytes": 500,
            "warmed_at_utc": "2026-01-02T00:00:00Z",
            "last_used_at_utc": "2026-01-02T00:00:00Z",
            "pool_kind": "mathlib",
        },
    )
    upsert_base_pool(
        t0_db,
        {
            "pool_key": make_cslib_pool_key(tc, mrev_a, CSLIB_SHA),
            "lean_toolchain": tc,
            "mathlib_rev": mrev_a,
            "cslib_rev": CSLIB_SHA,
            "pool_dir": str(cs_dir),
            "status": "ready",
            "olean_count": 1,
            "size_bytes": 300,
            "warmed_at_utc": "2026-01-03T00:00:00Z",
            "last_used_at_utc": "2026-01-03T00:00:00Z",
            "pool_kind": "cslib",
        },
    )

    # Budget=850 bytes (total=1300): MUST evict standalone Mathlib B (500) first and KEEP Mathlib A + CSLib (800)!
    p1 = prune_pools(pools_dir, t0_db, max_bytes=850)
    assert p1["evicted_pools"] == [make_pool_key(tc, mrev_b)]
    assert ml_a.is_dir() and cs_dir.is_dir()
    assert find_ready_cslib_pool_dir(t0_db, pools_dir, lean_toolchain=tc, cslib_rev=CSLIB_SHA) == cs_dir
    # Verify find_ready_cslib_pool_dir bumped last_used_at_utc on BOTH the CSLib pool and its backing Mathlib pool
    by_pk = {p["pool_key"]: p for p in list_base_pools(t0_db)}
    assert by_pk[make_pool_key(tc, mrev_a)]["last_used_at_utc"] > "2026-01-01T00:00:00Z"
    assert by_pk[make_cslib_pool_key(tc, mrev_a, CSLIB_SHA)]["last_used_at_utc"] > "2026-01-03T00:00:00Z"

    # Now add a fresher standalone Mathlib C (350 bytes) so Mathlib A + CSLib are oldest and get evicted together
    mrev_c = "3333333333333333333333333333333333333333"
    ml_c = pool_dir_for_key(pools_dir, make_pool_key(tc, mrev_c))
    _write(ml_c, ".lake/build/lib/lean/Mathlib.olean", "N" * 350)
    upsert_base_pool(
        t0_db,
        {
            "pool_key": make_pool_key(tc, mrev_c),
            "lean_toolchain": tc,
            "mathlib_rev": mrev_c,
            "pool_dir": str(ml_c),
            "status": "ready",
            "olean_count": 1,
            "size_bytes": 350,
            "warmed_at_utc": "2099-01-05T00:00:00Z",
            "last_used_at_utc": "2099-01-05T00:00:00Z",
            "pool_kind": "mathlib",
        },
    )
    # Budget=400 bytes (current=500+300+350=1150): evicting Mathlib A MUST cascade-evict CSLib too (zero dangling symlinks!)
    p2 = prune_pools(pools_dir, t0_db, max_bytes=400)
    assert make_pool_key(tc, mrev_a) in p2["evicted_pools"]
    assert make_cslib_pool_key(tc, mrev_a, CSLIB_SHA) in p2["evicted_pools"]
    assert not cs_dir.exists()
    assert not ml_a.exists()
    assert ml_c.is_dir()
    assert find_ready_cslib_pool_dir(t0_db, pools_dir, lean_toolchain=tc, cslib_rev=CSLIB_SHA) is None


def test_project_uses_cslib_avoids_substring_false_positives(tmp_path: Path) -> None:
    from gigalean.t0_corpus import _project_uses_cslib

    # Unrelated repos whose lakefile contains "tcslib" or "EconCSLib" must NOT be flagged as cslib
    tcs_dir = tmp_path / "tcslib_proj"
    _write(tcs_dir, "lakefile.toml", 'name = "tcslib"\n[[lean_lib]]\nname = "TCSLib"\n')
    assert _project_uses_cslib(tcs_dir, {}, []) is False

    econ_dir = tmp_path / "econ_proj"
    _write(econ_dir, "lakefile.lean", 'package «EconCSLib»\nrequire mathlib from git "https://github.com/leanprover-community/mathlib4"\n')
    assert _project_uses_cslib(econ_dir, {}, []) is False

    # Genuine cslib dependency via lakefile.lean, lakefile.toml, or lake-manifest.json IS detected
    real_lean = tmp_path / "real_lean"
    _write(real_lean, "lakefile.lean", 'require cslib from git "https://github.com/leanprover/cslib" @ "main"\n')
    assert _project_uses_cslib(real_lean, {}, []) is True

    real_toml = tmp_path / "real_toml"
    _write(real_toml, "lakefile.toml", 'name = "demo"\n[[require]]\nname = "cslib"\ngit = "https://github.com/leanprover/cslib"\n')
    assert _project_uses_cslib(real_toml, {}, []) is True

    real_manifest = tmp_path / "real_manifest"
    _write(
        real_manifest,
        "lake-manifest.json",
        json.dumps({"version": "1.1.0", "packages": [{"name": "cslib", "rev": CSLIB_SHA}]}),
    )
    assert _project_uses_cslib(real_manifest, {}, []) is True


# ---------------------------------------------------------------------------
# 3. Canonical leanprover/cslib featured card in gigalean.org portal
# ---------------------------------------------------------------------------


def test_portal_has_canonical_cslib_featured_card() -> None:
    app_js = Path(__file__).resolve().parent.parent / "docs" / "assets" / "app.js"
    text = app_js.read_text(encoding="utf-8")
    assert 'id: "leanprover-cslib"' in text
    assert 'repo: "leanprover/cslib"' in text
    assert "cslib.io" in text
    assert "18,341" not in text
