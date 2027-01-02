"""End-to-end tests for the Elaborated-Type Index pipeline & declarations_served telemetry."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

import pytest

from gigalean.analytics import (
    count_served_declarations_from_hits,
    flush_declaration_serves,
    query_analytics_summary,
    query_declarations_served_stats,
    record_declarations_served,
)
from gigalean.asgi_app import create_asgi_app
from gigalean.common import repo_slug, write_json
from gigalean.compiled_types import (
    build_compiled_types_db,
    discover_sysroot_olean_modules,
    index_gcs_t0_pools,
    index_lake_pool_compiled_types,
    index_lean_core_compiled_types,
    index_ready_t0_pools,
    upsert_compiled_records_atomic,
)
from gigalean.loogle_engine import (
    GigaLeanLoogleEngine,
    build_lookup_sidecar,
    extract_lean_declarations,
    upsert_repo_decls,
)
from gigalean.snapshot import activate_snapshot_symlink
from gigalean.t0_corpus import upsert_base_pool

REPO_ROOT = Path(__file__).resolve().parent.parent
MATHLIB_REPO = "leanprover-community/mathlib4"
MATHLIB_SHA = "1111111111111111111111111111111111111111"
CSLIB_REPO = "leanprover/cslib"
CSLIB_SHA = "96d264a41f1584f752bfc3f1542e13349eed8526"


def _touch(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


async def _call_asgi(
    asgi_app: Any,
    method: str,
    path: str,
    *,
    query: str = "",
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    sent: list[dict[str, Any]] = []
    delivered = False

    async def receive() -> dict[str, Any]:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "query_string": query.encode("utf-8"),
        "headers": [(b"content-type", b"application/json")],
    }
    await asgi_app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in start["headers"]}
    payload = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return int(start["status"]), headers, payload


def _seed_mini_workspace(root: Path, *, put_compiled_at_data_root: bool = True) -> dict[str, Path]:
    """Create an isolated mini GigaLean workspace with snapshot decls + compiled_types.db."""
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
            ]
        },
    )
    write_json(root / "api" / "summary.json", {"lean4_total_files": 5400, "total_repositories": 2})
    write_json(root / "api" / "domains.json", {"domains": [{"slug": "algebra", "files": 5000}]})
    write_json(root / "index" / "manifest.json", {"shards": []})

    mathlib_src = (
        "namespace Algebra\n"
        "theorem ring_add_comm (a b : Nat) : a + b = b + a := Nat.add_comm a b\n"
        "theorem ring_mul_id (a : Nat) : a * 1 = a := Nat.mul_one a\n"
        "end Algebra\n"
    )
    cslib_src = (
        "namespace Cslib.LTS\n"
        "theorem mtr_refl (s : Nat) : s = s := rfl\n"
        "end Cslib.LTS\n"
    )

    decls_db = root / "data" / "gigalean_decls.db"
    decls_db.parent.mkdir(parents=True, exist_ok=True)
    for rname, sha, rel, src, dom in (
        (MATHLIB_REPO, MATHLIB_SHA, "Mathlib/Algebra/Basic.lean", mathlib_src, "algebra"),
        (CSLIB_REPO, CSLIB_SHA, "Cslib/LTS/Basic.lean", cslib_src, "computer-science-verification"),
    ):
        blob = root / ".cache" / "blobs" / repo_slug(rname) / sha / rel
        _touch(blob, src)
        rows = extract_lean_declarations(src, repo=rname, rel_path=rel, domain=dom)
        upsert_repo_decls(decls_db, rname, sha, 1, rows)

    with sqlite3.connect(str(decls_db), isolation_level=None) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode = DELETE;")

    snap_root = root / "data" / "snapshots"
    snap_dir = snap_root / "snap-elab-v1"
    snap_dir.mkdir(parents=True, exist_ok=True)
    snap_decls = snap_dir / "decls.db"
    snap_lookup = snap_dir / "lookup.db"
    snap_decls.write_bytes(decls_db.read_bytes())
    build_lookup_sidecar(snap_decls, snap_lookup, snapshot_id="snap-elab-v1")
    activate_snapshot_symlink(snap_root, snap_dir)

    compiled_db = (root / "data" / "compiled_types.db") if put_compiled_at_data_root else (snap_dir / "compiled_types.db")
    build_compiled_types_db(
        compiled_db,
        [
            {
                "repo": MATHLIB_REPO,
                "module": "Mathlib.Algebra.Basic",
                "path": "Mathlib/Algebra/Basic.lean",
                "name": "Algebra.ring_add_comm",
                "kind": "theorem",
                "elaborated_type": "∀ (a b : Nat), Eq (HAdd.hAdd a b) (HAdd.hAdd b a)",
                "conclusion": "Eq (HAdd.hAdd a b) (HAdd.hAdd b a)",
                "const_deps": ["Nat", "Eq", "HAdd.hAdd"],
                "conclusion_const_deps": ["Eq", "HAdd.hAdd"],
                "binder_arity": 2,
                "is_prop": True,
                "sorry_free": True,
                "commit_sha": MATHLIB_SHA,
                "toolchain": "leanprover/lean4:v4.37.1",
            },
            {
                "repo": CSLIB_REPO,
                "module": "Cslib.LTS.Basic",
                "path": "Cslib/LTS/Basic.lean",
                "name": "Cslib.LTS.ext_generated",
                "kind": "theorem",
                "elaborated_type": "∀ (x y : Nat), x = y → y = x",
                "conclusion": "y = x",
                "const_deps": ["Nat", "Eq"],
                "conclusion_const_deps": ["Eq"],
                "binder_arity": 2,
                "is_prop": True,
                "sorry_free": True,
                "commit_sha": CSLIB_SHA,
                "toolchain": "leanprover/lean4:v4.37.1",
            },
        ],
    )
    return {
        "data_dir": root / "data",
        "snap_dir": snap_dir,
        "snap_decls": snap_decls,
        "compiled_db": compiled_db,
        "analytics_db": root / "data" / "analytics.db",
    }


def test_snapshot_auto_discovers_data_root_compiled_types_and_atomic_swap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _seed_mini_workspace(tmp_path, put_compiled_at_data_root=True)
    monkeypatch.delenv("GIGALEAN_COMPILED_TYPES_DB", raising=False)
    monkeypatch.setenv("GIGALEAN_DECLS_DB", str(paths["data_dir"] / "snapshots" / "current" / "decls.db"))
    monkeypatch.setenv("GIGALEAN_SNAPSHOT_POLL_SEC", "0")

    engine = GigaLeanLoogleEngine(tmp_path)
    try:
        st = engine.index_stats()
        assert st["compiled_decl_count"] == 2
        assert st["compiled_repo_count"] == 2
        assert st["compiled_built_at_utc"]
        assert set(st["compiled_repos"]) == {MATHLIB_REPO, CSLIB_REPO}
        assert "leanprover/lean4:v4.37.1" in st["compiled_toolchains"]

        # Atomically upsert a new Lean core elaborated declaration while engine is live
        upsert_compiled_records_atomic(
            paths["compiled_db"],
            [
                {
                    "repo": "leanprover/lean4",
                    "module": "Init.Data.Nat.Basic",
                    "path": "Init/Data/Nat/Basic.lean",
                    "name": "Nat.zero_add",
                    "kind": "theorem",
                    "elaborated_type": "∀ (n : Nat), 0 + n = n",
                    "conclusion": "0 + n = n",
                    "const_deps": ["Nat", "Eq", "HAdd.hAdd"],
                    "conclusion_const_deps": ["Eq"],
                    "binder_arity": 1,
                    "is_prop": True,
                    "sorry_free": True,
                    "toolchain": "leanprover/lean4:v4.37.1",
                }
            ],
        )

        # Next stats/lookup should hot-reload seamlessly with zero SQLITE_CORRUPT
        st2 = engine.index_stats()
        assert st2["compiled_decl_count"] == 3
        assert st2["compiled_repo_count"] == 3
        assert "leanprover/lean4" in st2["compiled_repos"]
        found = engine.lookup_compiled_type("Nat.zero_add", repo="leanprover/lean4")
        assert found is not None
        assert "0 + n = n" in found["elaborated_type"]
    finally:
        engine.snapshots.close()


def test_compiled_types_lean_core_and_lake_pool_multi_package_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Fake Lean sysroot with Init / Std / Lean .oleans
    sysroot = tmp_path / "sysroot"
    _touch(sysroot / "lib" / "lean" / "Init" / "Data" / "Nat" / "Basic.olean", "x")
    _touch(sysroot / "lib" / "lean" / "Std" / "Data" / "HashMap.olean", "x")
    _touch(sysroot / "lib" / "lean" / "Lean" / "Expr.olean", "x")
    _touch(sysroot / "lib" / "lean" / "Lake" / "Build.olean", "x")  # excluded by default prefixes

    sp, mods = discover_sysroot_olean_modules(sysroot)
    assert sp == [sysroot / "lib" / "lean"]
    assert mods == ["Init.Data.Nat.Basic", "Lean.Expr", "Std.Data.HashMap"]

    def _fake_extract(
        modules: list[str],
        *,
        repo: str = "",
        commit_sha: str = "",
        toolchain: str = "",
        **_kwargs: Any,
    ) -> list[dict[str, Any]]:
        return [
            {
                "repo": repo,
                "module": m,
                "path": m.replace(".", "/") + ".lean",
                "name": f"{m}.sample_thm",
                "kind": "theorem",
                "elaborated_type": "∀ (n : Nat), n = n",
                "conclusion": "n = n",
                "const_deps": ["Nat", "Eq"],
                "conclusion_const_deps": ["Eq"],
                "binder_arity": 1,
                "is_prop": True,
                "sorry_free": True,
                "commit_sha": commit_sha,
                "toolchain": toolchain,
            }
            for m in modules
        ]

    monkeypatch.setattr("gigalean.compiled_types.extract_olean_records", _fake_extract)

    out_db = tmp_path / "compiled_types.db"
    res_core = index_lean_core_compiled_types(
        out_db,
        toolchain="leanprover/lean4:v4.37.1",
        sysroot=sysroot,
        lean_bin=tmp_path / "fake-lean",
        workers=2,
        batch_size=1,
    )
    assert res_core["ok"] is True
    assert res_core["extracted_decls"] == 3
    assert res_core["decl_count"] == 3

    # 2. Fake Mathlib pool containing Mathlib + Batteries + CSLib .oleans
    pool_dir = tmp_path / "mathlib_pool"
    _touch(pool_dir / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    write_json(
        pool_dir / "lake-manifest.json",
        {
            "packages": [
                {"name": "mathlib", "rev": MATHLIB_SHA},
                {"name": "batteries", "rev": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
                {"name": "cslib", "rev": CSLIB_SHA},
            ]
        },
    )
    _touch(pool_dir / ".lake" / "build" / "lib" / "lean" / "Mathlib" / "Algebra" / "Ring.olean", "x")
    _touch(
        pool_dir / ".lake" / "packages" / "batteries" / ".lake" / "build" / "lib" / "lean" / "Batteries" / "Data" / "RBMap.olean",
        "x",
    )
    _touch(
        pool_dir / ".lake" / "packages" / "cslib" / ".lake" / "build" / "lib" / "lean" / "Cslib" / "LTS.olean",
        "x",
    )

    res_pool = index_lake_pool_compiled_types(
        pool_dir,
        out_db,
        packages=("mathlib", "batteries", "cslib"),
        append=True,
        atomic=True,
        workers=2,
        lean_bin=tmp_path / "fake-lean",
        sysroot=sysroot,
    )
    assert res_pool["ok"] is True
    assert res_pool["extracted_decls"] == 3
    assert res_pool["decl_count"] == 6  # 3 core + 3 pool packages
    pkg_repos = {p["repo"] for p in res_pool["packages"]}
    assert pkg_repos == {
        "leanprover-community/mathlib4",
        "leanprover-community/batteries",
        "leanprover/cslib",
    }


def test_index_ready_t0_pools_and_gcs_pools_prefers_installed_toolchain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sysroot = tmp_path / "sysroot"
    _touch(sysroot / "lib" / "lean" / "Init" / "Core.olean", "x")

    def _fake_extract(
        modules: list[str],
        *,
        repo: str = "",
        commit_sha: str = "",
        toolchain: str = "",
        **_kwargs: Any,
    ) -> list[dict[str, Any]]:
        return [
            {
                "repo": repo,
                "module": m,
                "path": m.replace(".", "/") + ".lean",
                "name": f"{m}.thm",
                "kind": "theorem",
                "elaborated_type": "True",
                "conclusion": "True",
                "const_deps": ["True"],
                "conclusion_const_deps": ["True"],
                "binder_arity": 0,
                "is_prop": True,
                "sorry_free": True,
                "commit_sha": commit_sha,
                "toolchain": toolchain,
            }
            for m in modules
        ]

    monkeypatch.setattr("gigalean.compiled_types.extract_olean_records", _fake_extract)

    # Local ready T0 pools test
    t0_db = tmp_path / "t0_receipts.db"
    pools_dir = tmp_path / "t0-pools"
    m_pool = pools_dir / "mathlib-v4.37.1"
    _touch(m_pool / "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _touch(m_pool / ".lake" / "build" / "lib" / "lean" / "Mathlib" / "Init.olean", "x")
    upsert_base_pool(
        t0_db,
        {
            "pool_key": "leanprover/lean4:v4.37.1::mathlib",
            "lean_toolchain": "leanprover/lean4:v4.37.1",
            "mathlib_rev": MATHLIB_SHA,
            "pool_dir": str(m_pool),
            "status": "ready",
        },
    )

    out_local = tmp_path / "compiled_local.db"
    res_local = index_ready_t0_pools(
        t0_db,
        pools_dir,
        out_local,
        include_core=True,
        include_mathlib=True,
        include_cslib=False,
        lean_bin=tmp_path / "fake-lean",
        sysroot=sysroot,
    )
    assert res_local["ok"] is True
    assert res_local["total_extracted_decls"] == 2  # Init.Core + Mathlib.Init
    assert res_local["results"][-1]["decl_count"] == 2

    # GCS pre-warmed pools test: verify preference for locally installed toolchain + scratch cleanup
    monkeypatch.setattr(
        "gigalean.compiled_types.list_installed_lean_toolchains",
        lambda: [("leanprover/lean4:v4.36.0", tmp_path / "fake-lean", sysroot)],
    )
    monkeypatch.setattr(
        "gigalean.t0_pools._list_gcs_pool_meta_uris",
        lambda _gcs, **_kw: [
            "gs://bucket/v1/linux-x86_64/leanprover_lean4_v4.38.0__mathlib_9999.meta.json",
            "gs://bucket/v1/linux-x86_64/leanprover_lean4_v4.36.0__mathlib_1111.meta.json",
            "gs://bucket/v1/linux-x86_64/leanprover_lean4_v4.36.0__cslib_96d2.meta.json",
        ],
    )
    monkeypatch.setattr("gigalean.t0_pools._find_gcs_cli", lambda _env: ("gcloud", "/usr/bin/gcloud"))

    meta_map = {
        "gs://bucket/v1/linux-x86_64/leanprover_lean4_v4.38.0__mathlib_9999.meta.json": {
            "pool_dir_name": "leanprover_lean4_v4.38.0__mathlib_9999",
            "lean_toolchain": "leanprover/lean4:v4.38.0",
            "mathlib_rev": "9999",
            "olean_count": 7000,
        },
        "gs://bucket/v1/linux-x86_64/leanprover_lean4_v4.36.0__mathlib_1111.meta.json": {
            "pool_dir_name": "leanprover_lean4_v4.36.0__mathlib_1111",
            "lean_toolchain": "leanprover/lean4:v4.36.0",
            "mathlib_rev": MATHLIB_SHA,
            "olean_count": 5600,
        },
        "gs://bucket/v1/linux-x86_64/leanprover_lean4_v4.36.0__cslib_96d2.meta.json": {
            "pool_dir_name": "leanprover_lean4_v4.36.0__cslib_96d2",
            "lean_toolchain": "leanprover/lean4:v4.36.0",
            "cslib_rev": CSLIB_SHA,
            "olean_count": 300,
        },
    }

    class _FakeProc:
        def __init__(self, stdout: str) -> None:
            self.returncode = 0
            self.stdout = stdout
            self.stderr = ""

    monkeypatch.setattr(
        "gigalean.compiled_types.subprocess.run",
        lambda cmd, **_kw: _FakeProc(json.dumps(meta_map[cmd[-1]])),
    )

    restored_names: list[str] = []

    def _fake_restore(target_dir: Path, **_kwargs: Any) -> dict[str, Any]:
        restored_names.append(target_dir.name)
        _touch(target_dir / "lean-toolchain", "leanprover/lean4:v4.36.0\n")
        if "cslib" in target_dir.name:
            _touch(target_dir / ".lake" / "build" / "lib" / "lean" / "Cslib" / "Core.olean", "x")
        else:
            _touch(target_dir / ".lake" / "build" / "lib" / "lean" / "Mathlib" / "Group.olean", "x")
        return {"hit": True, "pool_dir": str(target_dir)}

    monkeypatch.setattr("gigalean.t0_pools.restore_mathlib_pool_from_gcs", _fake_restore)

    work_dir = tmp_path / "gcs_work"
    out_gcs = tmp_path / "compiled_gcs.db"
    res_gcs = index_gcs_t0_pools(
        "gs://bucket",
        out_gcs,
        platform_tag="linux-x86_64",
        work_dir=work_dir,
        max_mathlib_pools=1,
        max_cslib_pools=1,
        lean_bin=tmp_path / "fake-lean",
        sysroot=sysroot,
    )
    assert res_gcs["ok"] is True
    # Preferred the locally installed v4.36.0 Mathlib pool over uninstalled v4.38.0!
    assert restored_names == [
        "leanprover_lean4_v4.36.0__mathlib_1111",
        "leanprover_lean4_v4.36.0__cslib_96d2",
    ]
    assert res_gcs["total_extracted_decls"] == 3  # Init.Core + Mathlib.Group + Cslib.Core
    assert res_gcs["results"][-1]["decl_count"] == 3
    # Restored scratch pool dirs were cleaned up after extraction
    assert not list(work_dir.iterdir())


def test_declarations_served_buffering_rolling_24h_and_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "analytics.db"
    # Keep buffer unflushed initially (long interval, high thresholds)
    monkeypatch.setenv("GIGALEAN_DECL_SERVE_FLUSH_SEC", "600")
    monkeypatch.setenv("GIGALEAN_DECL_SERVE_FLUSH_OPS", "1000")
    monkeypatch.setenv("GIGALEAN_DECL_SERVE_FLUSH_DECLS", "10000")

    hits = [
        {"source": "gigalean_decls", "name": "A"},
        {"source": "gigalean_decls", "name": "B", "elaborated_type": "Nat -> Nat"},
        {"source": "gigalean_compiled_olean", "name": "C"},
        {"source": "loogle_olean", "name": "D"},
    ]
    tot, loc_n, elab_n, up_n = count_served_declarations_from_hits(hits)
    assert (tot, loc_n, elab_n, up_n) == (4, 1, 2, 1)

    now = datetime.now(timezone.utc)
    old_40h = now - timedelta(hours=40)

    # Record an older serve (40h ago) and a recent serve (now) without flushing yet
    record_declarations_served(
        db,
        endpoint="typesearch",
        channel="rest",
        declarations_served=10,
        local_decls=6,
        elaborated_decls=3,
        upstream_decls=1,
        timestamp_utc=old_40h,
    )
    record_declarations_served(
        db,
        endpoint="hybrid_search",
        channel="mcp",
        declarations_served=4,
        local_decls=1,
        elaborated_decls=2,
        upstream_decls=1,
        timestamp_utc=now,
    )

    # Live visibility BEFORE disk flush (analytics.db does not even exist yet!)
    assert not db.is_file()
    live = query_declarations_served_stats(db)
    assert live["declarations_served"] == 14
    assert live["declarations_served_24h"] == 4
    assert live["declarations_served_7d"] == 14
    assert live["local_declarations_served"] == 7
    assert live["elaborated_declarations_served"] == 5
    assert live["upstream_declarations_served"] == 2
    assert live["decl_serves_by_channel"] == {"rest": 10, "mcp": 4}

    pre_summary = query_analytics_summary(db, days=7)
    assert pre_summary["totals"]["declarations_served"] == 14
    assert pre_summary["totals"]["declarations_served_24h"] == 4
    assert pre_summary["totals"]["elaborated_declarations_served"] == 5

    # Flush to disk and verify zero double-counting and exact persistence
    flushed = flush_declaration_serves(db)
    assert flushed == 14
    assert db.is_file()

    persisted = query_declarations_served_stats(db)
    assert persisted["declarations_served"] == 14
    assert persisted["declarations_served_24h"] == 4
    assert persisted["decl_serve_requests"] == 2
    assert persisted["decl_serve_requests_24h"] == 1
    assert persisted["decl_serves_by_channel"] == {"rest": 10, "mcp": 4}

    summary = query_analytics_summary(db, days=7)
    assert summary["totals"]["declarations_served"] == 14
    assert summary["totals"]["declarations_served_all_time"] == 14
    assert summary["totals"]["declarations_served_24h"] == 4
    assert summary["declarations_by_channel"] == {"rest": 10, "mcp": 4}
    assert len(summary["declarations_by_endpoint"]) == 2


def test_asgi_and_mcp_declarations_served_end_to_end_no_double_counting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _seed_mini_workspace(tmp_path, put_compiled_at_data_root=True)
    monkeypatch.delenv("GIGALEAN_COMPILED_TYPES_DB", raising=False)
    monkeypatch.setenv("GIGALEAN_DECLS_DB", str(paths["data_dir"] / "snapshots" / "current" / "decls.db"))
    monkeypatch.setenv("GIGALEAN_ANALYTICS_DB", str(paths["analytics_db"]))
    monkeypatch.setenv("GIGALEAN_DECL_SERVE_FLUSH_SEC", "0")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")

    app = create_asgi_app(tmp_path)

    # 1. REST GET /api/v1/typesearch (ring_add_comm -> enriched with elaborated_type!)
    st, _, body = asyncio.run(
        _call_asgi(app, "GET", "/api/v1/typesearch", query='q="ring_add_comm"&include_upstream=false')
    )
    assert st == 200
    ts_res = json.loads(body)
    assert len(ts_res["hits"]) == 1
    decl_id = ts_res["hits"][0]["decl_id"]
    assert decl_id

    # 2. HEAD /api/v1/typesearch must NOT increment declarations_served
    st_h, _, _ = asyncio.run(
        _call_asgi(app, "HEAD", "/api/v1/typesearch", query='q="ring_add_comm"&include_upstream=false')
    )
    assert st_h == 200

    # 3. REST POST /api/v1/typesearch/batch (hits both ring_add_comm and Cslib.LTS.ext_generated)
    st_b, _, body_b = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/typesearch/batch",
            body=json.dumps({"queries": ['"ring_add_comm"', '"ext_generated"'], "include_upstream": False}).encode(),
        )
    )
    assert st_b == 200
    batch_hits = len(json.loads(body_b)["merged_hits"])
    assert batch_hits >= 2

    # 4. REST GET /api/v1/decl (1 elaborated declaration)
    st_d, _, body_d = asyncio.run(_call_asgi(app, "GET", "/api/v1/decl", query=f"decl_id={decl_id}"))
    assert st_d == 200
    assert json.loads(body_d)["elaborated_type"]

    # 5. REST GET /api/v1/decls TWICE (2nd call hits RAM LRU cache -> BOTH calls count once each, ZERO mcp count!)
    q_decls = f"repo={MATHLIB_REPO}&path=Mathlib/Algebra/Basic.lean"
    st_r1, _, body_r1 = asyncio.run(_call_asgi(app, "GET", "/api/v1/decls", query=q_decls))
    st_r2, _, body_r2 = asyncio.run(_call_asgi(app, "GET", "/api/v1/decls", query=q_decls))
    assert st_r1 == 200 and st_r2 == 200
    decls_in_file = len(json.loads(body_r1)["declarations"])
    assert decls_in_file == 2
    assert len(json.loads(body_r2)["declarations"]) == 2

    # 6. REST POST /api/v1/decls/batch (1 found, 1 missing -> counts 1)
    st_db, _, body_db = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/decls/batch",
            body=json.dumps(
                {
                    "items": [
                        {"repo": MATHLIB_REPO, "qualified_name": "Algebra.ring_mul_id"},
                        {"repo": MATHLIB_REPO, "qualified_name": "Algebra.does_not_exist"},
                    ]
                }
            ).encode(),
        )
    )
    assert st_db == 200
    assert json.loads(body_db)["found"] == 1

    # 7. REST GET /api/v1/search/hybrid
    st_hy, _, body_hy = asyncio.run(
        _call_asgi(app, "GET", "/api/v1/search/hybrid", query='q="ring_mul_id"&include_upstream=false')
    )
    assert st_hy == 200
    hy_decls = len(json.loads(body_hy)["declarations"])
    assert hy_decls >= 1

    expected_rest = 1 + batch_hits + 1 + (2 * decls_in_file) + 1 + hy_decls

    # 8. MCP POST /mcp/v1 tools/call -> gigalean_type_search + gigalean_get_decl + gigalean_read_decls
    mcp_ts = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "gigalean_type_search",
                "arguments": {"query": '"ext_generated"', "include_upstream": False},
            },
        }
    ).encode()
    st_m1, _, body_m1 = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=mcp_ts))
    assert st_m1 == 200
    mcp_ts_hits = len(json.loads(body_m1)["result"]["structuredContent"]["hits"])
    assert mcp_ts_hits == 1

    mcp_gd = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "gigalean_get_decl", "arguments": {"decl_id": decl_id}},
        }
    ).encode()
    st_m2, _, _ = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=mcp_gd))
    assert st_m2 == 200

    mcp_rd = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "gigalean_read_decls",
                "arguments": {"repo": MATHLIB_REPO, "path": "Mathlib/Algebra/Basic.lean"},
            },
        }
    ).encode()
    st_m3, _, _ = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=mcp_rd))
    assert st_m3 == 200

    expected_mcp = mcp_ts_hits + 1 + decls_in_file
    expected_total = expected_rest + expected_mcp

    # Verify /api/v1/typesearch/stats exposes BOTH Elaborated-type index & declarations_served accurately
    st_stats, _, body_stats = asyncio.run(_call_asgi(app, "GET", "/api/v1/typesearch/stats"))
    assert st_stats == 200
    stats_doc = json.loads(body_stats)
    assert stats_doc["compiled_decl_count"] == 2
    assert stats_doc["compiled_repo_count"] == 2
    assert stats_doc["compiled_built_at_utc"]
    assert set(stats_doc["compiled_repos"]) == {MATHLIB_REPO, CSLIB_REPO}
    assert stats_doc["declarations_served"] == expected_total
    assert stats_doc["declarations_served_24h"] == expected_total
    assert stats_doc["decl_serves_by_channel"]["rest"] == expected_rest
    assert stats_doc["decl_serves_by_channel"]["mcp"] == expected_mcp
    assert stats_doc["elaborated_declarations_served"] >= 5  # typesearch + batch + 2x get_decl + mcp ext_generated

    # Verify /api/v1/analytics/summary agrees 100%
    st_an, _, body_an = asyncio.run(_call_asgi(app, "GET", "/api/v1/analytics/summary", query="days=7"))
    assert st_an == 200
    an_doc = json.loads(body_an)
    assert an_doc["totals"]["declarations_served"] == expected_total
    assert an_doc["totals"]["declarations_served_all_time"] == expected_total
    assert an_doc["totals"]["declarations_served_24h"] == expected_total
    assert an_doc["declarations_by_channel"] == {"rest": expected_rest, "mcp": expected_mcp}
    assert any(ep["endpoint"] == "read_decls" and ep["channel"] == "rest" and ep["requests"] == 2 for ep in an_doc["declarations_by_endpoint"])
    assert any(ep["endpoint"] == "read_decls" and ep["channel"] == "mcp" and ep["requests"] == 1 for ep in an_doc["declarations_by_endpoint"])


def test_frontend_dom_ids_and_styles_wired() -> None:
    html = (REPO_ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    js = (REPO_ROOT / "docs" / "assets" / "app.js").read_text(encoding="utf-8")
    css = (REPO_ROOT / "docs" / "assets" / "styles.css").read_text(encoding="utf-8")

    expected_ids = [
        "stats-kpi-compiled-decls",
        "stats-kpi-decls-served",
        "elab-serve-panel",
        "elab-serve-subtitle",
        "elab-serve-json-link",
        "elab-kpi-decls",
        "elab-kpi-repos",
        "elab-kpi-served-total",
        "elab-kpi-served-24h",
        "elab-kpi-served-elab",
        "elab-kpi-serve-reqs",
        "elab-repos-bars",
        "elab-serve-endpoint-bars",
        "typesearch-live-strip",
        "ts-stat-decls",
        "ts-stat-compiled",
        "ts-stat-served",
        "ts-stat-served-24h",
    ]
    for dom_id in expected_ids:
        assert f'id="{dom_id}"' in html, f"Missing id={dom_id} in docs/index.html"
        if dom_id not in {"elab-serve-panel", "typesearch-live-strip"}:
            assert f'"{dom_id}"' in js, f"Missing reference to {dom_id} in docs/assets/app.js"

    assert ".ts-live-strip" in css
    assert "renderElaboratedAndServePanel" in js
