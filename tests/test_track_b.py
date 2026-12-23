"""Comprehensive Track B verification suite:
- Lock-free immutable SQLite pools & 64-worker concurrency with concurrent VBM writes
- B-tree EXPLAIN QUERY PLAN for qualified names, short names, and conclusion patterns
- Inline metadata (source_header, is_private, module, commit_sha, lean_toolchain, snapshot_id)
- exclude_private=true, lean_version, commit_sha filters
- POST /api/v1/decls/batch + MCP gigalean_get_decls_batch
- Atomic blue/green snapshot swap & cross-endpoint commit consistency (zero drift)
- X-Snapshot-Id and Server-Timing HTTP headers on every response
- GET /api/v1/shards/{owner}/{repo}/{commit_sha}.jsonl.gz (ETag, SHA-256, 304)
- Persistent VBM store + X-GigaLean-Key write auth + public GET /api/v1/vbm/blocks/{id} T0 receipt
- Staging-only DeclAutoSyncManager invariant
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import gzip
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from gigalean.asgi_app import DeclAutoSyncManager, create_asgi_app
from gigalean.common import repo_slug, write_json
from gigalean.loogle_engine import build_lookup_sidecar, extract_lean_declarations, upsert_repo_decls
from gigalean.snapshot import activate_snapshot_symlink, open_readonly_sqlite
from test_asgi_app import _call_asgi

LEAN4_REPO = "leanprover/lean4"
LEAN4_SHA = "c605ad3f11112222333344445555666677778888"
OTHER_REPO = "leanprover-community/mathlib4"
OTHER_SHA = "111122223333444455556666777788889999aaaa"


def _seed_track_b_workspace(root: Path, *, lean4_catalog_sha: str | None = None) -> tuple[Path, Path]:
    """Create a realistic offline workspace with leanprover/lean4 + mathlib4, private decls, and immutable snapshot."""
    write_json(
        root / "api" / "summary.json",
        {
            "checked_at_utc": "2026-12-15T12:00:00Z",
            "lean4_total_files": 4200000,
            "grand_total_formal_files": 4890000,
            "total_repositories": 2,
        },
    )
    write_json(root / "api" / "taxonomy.json", {"domains": [{"slug": "tactics-meta-infrastructure", "files": 100}]})
    write_json(root / "api" / "changes.json", {"changed_repos": []})
    write_json(
        root / "api" / "repos.json",
        {
            "repositories": [
                {
                    "full_name": LEAN4_REPO,
                    "head_sha": lean4_catalog_sha or LEAN4_SHA,
                    "default_branch": "master",
                    "proof_assistant": "lean4",
                    "lean_toolchain": "leanprover/lean4:v4.36.0",
                    "formal_files": 500,
                    "tier": "core-foundation",
                    "trust_level": "verified_core",
                },
                {
                    "full_name": OTHER_REPO,
                    "head_sha": OTHER_SHA,
                    "default_branch": "master",
                    "proof_assistant": "lean4",
                    "lean_toolchain": "leanprover/lean4:v4.28.0",
                    "formal_files": 2000,
                    "tier": "core-foundation",
                    "trust_level": "verified_core",
                },
            ]
        },
    )
    write_json(root / "index" / "manifest.json", {"shards": []})

    files_lean4 = {
        "src/Init/Prelude.lean": (
            "namespace Nat\n"
            "theorem add_comm (n m : Nat) : n + m = m + n := by omega\n"
            "theorem lt_of_le_of_lt {a b c : Nat} (h1 : a ≤ b) (h2 : b < c) : a < c := by omega\n"
            "end Nat\n"
        ),
        "src/Init/Data/List/Lemmas.lean": (
            "namespace List\n"
            "@[simp, grind =] theorem map_append (f : α → β) (l₁ l₂ : List α) : (l₁ ++ l₂).map f = l₁.map f ++ l₂.map f := by simp\n"
            "@[simp, grind =] theorem length_map (f : α → β) (l : List α) : (l.map f).length = l.length := by simp\n"
            "end List\n"
        ),
        "src/Init/Omega/IntList.lean": (
            "namespace List\n"
            "private theorem length_map (f : Int → Int) (l : List Int) : (l.map f).length = l.length := by simp\n"
            "end List\n"
        ),
    }
    files_other = {
        "Mathlib/Algebra/Group/Basic.lean": "\n".join(
            [
                "namespace Mathlib.Algebra",
                "theorem add_comm {G : Type} [AddCommMagma G] (a b : G) : a + b = b + a := by exact AddCommMagma.add_comm a b",
                *[f"theorem distractor_{i} (n : Nat) : n + 0 = n := by simp" for i in range(60)],
                "end Mathlib.Algebra",
            ]
        )
    }

    decls_db = root / "data" / "gigalean_decls.db"
    decls_db.parent.mkdir(parents=True, exist_ok=True)

    for repo_name, sha, fdict in ((LEAN4_REPO, LEAN4_SHA, files_lean4), (OTHER_REPO, OTHER_SHA, files_other)):
        rows = []
        for rel_path, src in fdict.items():
            blob = root / ".cache" / "blobs" / repo_slug(repo_name) / sha / rel_path
            blob.parent.mkdir(parents=True, exist_ok=True)
            blob.write_text(src, encoding="utf-8")
            rows.extend(extract_lean_declarations(src, repo=repo_name, rel_path=rel_path))
        upsert_repo_decls(decls_db, repo_name, sha, len(fdict), rows)

    # Checkpoint WAL -> DELETE so immutable=1 is active
    with sqlite3.connect(str(decls_db), isolation_level=None) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode = DELETE;")

    # Build versioned snapshot directory with compact B-tree lookup.db
    snap_root = root / "data" / "snapshots"
    snap_dir = snap_root / "snap-trackb-v1"
    snap_dir.mkdir(parents=True, exist_ok=True)
    snap_decls = snap_dir / "decls.db"
    snap_lookup = snap_dir / "lookup.db"
    snap_decls.write_bytes(decls_db.read_bytes())
    build_lookup_sidecar(snap_decls, snap_lookup, snapshot_id="snap-trackb-v1")
    write_json(
        snap_dir / "snapshot.json",
        {
            "snapshot_id": "snap-trackb-v1",
            "built_at_utc": "2026-12-15T12:00:00Z",
            "decls_db": str(snap_decls),
            "lookup_db": str(snap_lookup),
        },
    )
    activate_snapshot_symlink(snap_root, snap_dir)
    return decls_db, snap_lookup


def test_btree_explain_query_plan_all_four_patterns(tmp_path: Path, monkeypatch: Any) -> None:
    decls_db, lookup_db = _seed_track_b_workspace(tmp_path)
    monkeypatch.setenv("GIGALEAN_DECLS_DB", str(decls_db))

    conn = open_readonly_sqlite(lookup_db, immutable=True, mmap_bytes=0)
    try:
        l4_rid = int(conn.execute("SELECT repo_id FROM decls_repos WHERE repo = ?", (LEAN4_REPO,)).fetchone()[0])
        checks = [
            ("SELECT decl_rowid FROM decls_index WHERE qualified_name = ? LIMIT 50", ("Nat.add_comm",)),
            ("SELECT decl_rowid FROM decls_index WHERE qualified_name = ? LIMIT 50", ("List.map_append",)),
            ("SELECT decl_rowid FROM decls_index WHERE short_name = ? LIMIT 50", ("add_comm",)),
            ("SELECT decl_rowid FROM decls_index WHERE conclusion_head = ? AND conclusion_head != '' LIMIT 50", ("eq:+",)),
            ("SELECT decl_rowid FROM decls_index WHERE repo_id = ? AND qualified_name = ? LIMIT 50", (l4_rid, "List.map_append")),
        ]
        for sql, params in checks:
            plan = " | ".join(str(r[3]) for r in conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall())
            assert "INDEX" in plan, f"Query did not use B-tree index: {sql} -> {plan}"
            assert "SCAN decls_index" not in plan, f"Full table scan detected: {sql} -> {plan}"
    finally:
        conn.close()


def test_inline_metadata_private_filter_filters_and_zero_drift(tmp_path: Path, monkeypatch: Any) -> None:
    # Intentionally put a DIFFERENT commit SHA in api/repos.json to verify zero cross-endpoint commit drift!
    decls_db, _ = _seed_track_b_workspace(tmp_path, lean4_catalog_sha="deadbeef" * 5)
    monkeypatch.setenv("GIGALEAN_DECLS_DB", str(decls_db))
    monkeypatch.setenv("GIGALEAN_VBM_DB", str(tmp_path / "data" / "vbm_store.db"))
    monkeypatch.setenv("GIGALEAN_SHARDS_DIR", str(tmp_path / "data" / "shards"))
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")

    app = create_asgi_app(tmp_path)

    # 1. Qualified lookup `"List.map_append"` returns inline metadata + X-Snapshot-Id + Server-Timing
    st, hdrs, body = asyncio.run(
        _call_asgi(app, "GET", "/api/v1/typesearch", query=urlencode({"q": '"List.map_append"', "include_upstream": "false"}))
    )
    assert st == 200
    assert hdrs["x-snapshot-id"] == "snap-trackb-v1"
    assert "db;dur=" in hdrs["server-timing"] and "total;dur=" in hdrs["server-timing"]
    doc = json.loads(body)
    assert doc["snapshot_id"] == "snap-trackb-v1"
    assert doc["count"] >= 1
    hit = next(h for h in doc["hits"] if h["name"] == "List.map_append")
    assert hit["repo"] == LEAN4_REPO
    assert hit["commit_sha"] == LEAN4_SHA and hit["head_sha"] == LEAN4_SHA
    assert hit["lean_toolchain"] == "leanprover/lean4:v4.36.0"
    assert hit["is_private"] is False
    assert "theorem List.map_append" in hit["source_header"]
    assert hit["module"] == "Init.Data.List.Lemmas"
    assert hit["snapshot_id"] == "snap-trackb-v1"

    # 2. Cross-endpoint consistency: /api/v1/decls and /api/v1/stats report IDENTICAL snapshot_id & commit_sha!
    st_d, hdrs_d, body_d = asyncio.run(
        _call_asgi(app, "GET", "/api/v1/decls", query=urlencode({"repo": LEAN4_REPO, "path": "src/Init/Data/List/Lemmas.lean"}))
    )
    assert st_d == 200
    assert hdrs_d["x-snapshot-id"] == "snap-trackb-v1"
    decls_doc = json.loads(body_d)
    assert decls_doc["head_sha"] == LEAN4_SHA
    assert decls_doc["commit_sha"] == LEAN4_SHA
    assert decls_doc["snapshot_id"] == "snap-trackb-v1"

    st_s, hdrs_s, body_s = asyncio.run(_call_asgi(app, "GET", "/api/v1/stats"))
    assert st_s == 200
    assert hdrs_s["x-snapshot-id"] == "snap-trackb-v1"
    assert json.loads(body_s)["snapshot_id"] == "snap-trackb-v1"

    # 3. Private declaration collision filter on `List.length_map` (`Init.Omega.IntList`)
    st_all, _, body_all = asyncio.run(
        _call_asgi(app, "GET", "/api/v1/typesearch", query=urlencode({"q": '"List.length_map"', "repo": LEAN4_REPO, "include_upstream": "false"}))
    )
    assert st_all == 200
    all_hits = json.loads(body_all)["hits"]
    assert any(h["is_private"] is True and h["module"] == "Init.Omega.IntList" for h in all_hits)
    assert any(h["is_private"] is False and h["module"] == "Init.Data.List.Lemmas" for h in all_hits)

    st_pub, _, body_pub = asyncio.run(
        _call_asgi(
            app,
            "GET",
            "/api/v1/typesearch",
            query=urlencode({"q": '"List.length_map"', "repo": LEAN4_REPO, "exclude_private": "true", "include_upstream": "false"}),
        )
    )
    assert st_pub == 200
    pub_hits = json.loads(body_pub)["hits"]
    assert len(pub_hits) >= 1
    assert all(h["is_private"] is False for h in pub_hits)
    assert not any(h["module"] == "Init.Omega.IntList" for h in pub_hits)

    # 4. Conclusion pattern `|- _ + _ = _ + _` + `lean_version` filter
    st_c, _, body_c = asyncio.run(
        _call_asgi(
            app,
            "GET",
            "/api/v1/typesearch",
            query=urlencode({"q": "|- _ + _ = _ + _", "lean_version": "4.36.0", "include_upstream": "false"}),
        )
    )
    assert st_c == 200
    c_hits = json.loads(body_c)["hits"]
    assert any(h["name"] == "Nat.add_comm" for h in c_hits)
    assert all(h["repo"] == LEAN4_REPO for h in c_hits)


def test_batch_decls_shards_vbm_auth_and_blue_green_swap(tmp_path: Path, monkeypatch: Any) -> None:
    decls_db, _ = _seed_track_b_workspace(tmp_path)
    monkeypatch.setenv("GIGALEAN_DECLS_DB", str(decls_db))
    monkeypatch.setenv("GIGALEAN_VBM_DB", str(tmp_path / "data" / "vbm_store.db"))
    monkeypatch.setenv("GIGALEAN_SHARDS_DIR", str(tmp_path / "data" / "shards"))
    monkeypatch.setenv("GIGALEAN_WRITE_API_KEYS", "glk_test_write_secret")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")

    app = create_asgi_app(tmp_path)

    # 1. Batch endpoint POST /api/v1/decls/batch (single RTT, single B-tree SQL)
    batch_req = {
        "snapshot_id": "snap-trackb-v1",
        "exclude_private": True,
        "items": [
            {"repo": LEAN4_REPO, "qualified_name": "Nat.add_comm"},
            {"repo": LEAN4_REPO, "qualified_name": "List.map_append"},
            {"repo": LEAN4_REPO, "qualified_name": "List.length_map"},
            {"repo": LEAN4_REPO, "qualified_name": "Nonexistent.foo"},
        ],
    }
    st_b, hdrs_b, body_b = asyncio.run(
        _call_asgi(app, "POST", "/api/v1/decls/batch", body=json.dumps(batch_req).encode())
    )
    assert st_b == 200
    assert "db;dur=" in hdrs_b["server-timing"]
    bdoc = json.loads(body_b)
    assert bdoc["ok"] is True
    assert bdoc["snapshot_id"] == "snap-trackb-v1"
    assert bdoc["found"] == 3
    assert bdoc["results"][0]["declaration"]["name"] == "Nat.add_comm"
    assert bdoc["results"][2]["declaration"]["module"] == "Init.Data.List.Lemmas"
    assert bdoc["results"][3]["found"] is False

    # Stale snapshot_id -> 409
    st_stale, _, _ = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/decls/batch",
            body=json.dumps({"snapshot_id": "snap-old", "items": [{"repo": LEAN4_REPO, "qualified_name": "Nat.add_comm"}]}).encode(),
        )
    )
    assert st_stale == 409

    # >256 items -> 400
    st_over, _, _ = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/decls/batch",
            body=json.dumps({"items": [{"repo": LEAN4_REPO, "qualified_name": "Nat.add_comm"}] * 257}).encode(),
        )
    )
    assert st_over == 400

    # 2. Bulk repo shard endpoint GET /api/v1/shards/leanprover/lean4/<commit>.jsonl.gz
    shard_path = f"/api/v1/shards/{LEAN4_REPO}/{LEAN4_SHA}.jsonl.gz"
    st_sh, hdrs_sh, raw_gz = asyncio.run(_call_asgi(app, "GET", shard_path))
    assert st_sh == 200
    assert hdrs_sh["content-type"] == "application/gzip"
    assert "immutable" in hdrs_sh["cache-control"]
    expected_sha = hashlib.sha256(raw_gz).hexdigest()
    assert hdrs_sh["x-content-sha256"] == expected_sha
    assert hdrs_sh["etag"] == f'"{expected_sha}"'

    lines = [json.loads(ln) for ln in gzip.decompress(raw_gz).decode("utf-8").splitlines() if ln.strip()]
    qnames = {r["qualified_name"] for r in lines}
    assert "Nat.lt_of_le_of_lt" in qnames
    assert "List.map_append" in qnames
    assert all(r["is_private"] is False for r in lines)
    assert not any(r["module"] == "Init.Omega.IntList" for r in lines)
    lt_row = next(r for r in lines if r["qualified_name"] == "Nat.lt_of_le_of_lt")
    assert lt_row["path"] == "src/Init/Prelude.lean"
    assert lt_row["lean_toolchain"] == "leanprover/lean4:v4.36.0"

    # Conditional 304 Not Modified
    st_304, _, body_304 = asyncio.run(
        _call_asgi(app, "GET", shard_path, extra_headers=[(b"if-none-match", hdrs_sh["etag"].encode())])
    )
    assert st_304 == 304 and body_304 == b""

    # Stale commit SHA -> 409
    st_sh409, _, _ = asyncio.run(_call_asgi(app, "GET", f"/api/v1/shards/{LEAN4_REPO}/{'a' * 40}.jsonl.gz"))
    assert st_sh409 == 409

    # 3. VBM write auth (X-GigaLean-Key) + public read-only GET /api/v1/vbm/blocks/{block_id} T0 receipt
    vbm_payload = {
        "block_id": "vbm:trackb-001",
        "statement_title": "AddCommCheck",
        "lean_statement": "theorem add_comm_check (n m : Nat) : n + m = m + n := Nat.add_comm n m",
        "dependencies": [{"repo": LEAN4_REPO, "path": "src/Init/Prelude.lean", "pinned_sha": LEAN4_SHA}],
    }
    # Without key -> 401
    st_u, _, _ = asyncio.run(_call_asgi(app, "POST", "/api/v1/vbm/blocks", body=json.dumps(vbm_payload).encode()))
    assert st_u == 401
    # With valid X-GigaLean-Key -> 201
    st_ok, _, body_ok = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/vbm/blocks",
            body=json.dumps(vbm_payload).encode(),
            extra_headers=[(b"x-gigalean-key", b"glk_test_write_secret")],
        )
    )
    assert st_ok == 201
    created = json.loads(body_ok)
    assert created["t0_receipt"]["all_dependencies_pinned"] is True
    assert len(created["t0_receipt"]["receipt_sha256"]) == 64

    # Public read-only GET /api/v1/vbm/blocks/vbm:trackb-001 (no API key needed!)
    st_g, _, body_g = asyncio.run(_call_asgi(app, "GET", "/api/v1/vbm/blocks/vbm:trackb-001"))
    assert st_g == 200
    gdoc = json.loads(body_g)
    assert gdoc["ok"] is True
    assert gdoc["block_id"] == "vbm:trackb-001"
    assert gdoc["t0_receipt"]["receipt_sha256"] == created["t0_receipt"]["receipt_sha256"]
    assert gdoc["minimal_dependency_slice"][0]["pinned_sha"] == LEAN4_SHA

    # 4. Atomic blue/green symlink swap to snap-trackb-v2
    snap_root = tmp_path / "data" / "snapshots"
    snap_v2 = snap_root / "snap-trackb-v2"
    snap_v2.mkdir(parents=True, exist_ok=True)
    decls_v2 = snap_v2 / "decls.db"
    lookup_v2 = snap_v2 / "lookup.db"
    decls_v2.write_bytes(decls_db.read_bytes())
    new_rows = extract_lean_declarations(
        "namespace Nat\ntheorem brand_new_v2 (n : Nat) : n = n := rfl\nend Nat\n",
        repo=LEAN4_REPO,
        rel_path="src/Init/V2.lean",
    )
    upsert_repo_decls(decls_v2, LEAN4_REPO, LEAN4_SHA, 1, new_rows)
    with sqlite3.connect(str(decls_v2), isolation_level=None) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode = DELETE;")
    build_lookup_sidecar(decls_v2, lookup_v2, snapshot_id="snap-trackb-v2")
    write_json(
        snap_v2 / "snapshot.json",
        {"snapshot_id": "snap-trackb-v2", "decls_db": str(decls_v2), "lookup_db": str(lookup_v2)},
    )
    activate_snapshot_symlink(snap_root, snap_v2)

    st_v2, hdrs_v2, body_v2 = asyncio.run(
        _call_asgi(app, "GET", "/api/v1/typesearch", query=urlencode({"q": '"Nat.brand_new_v2"', "include_upstream": "false"}))
    )
    assert st_v2 == 200
    assert hdrs_v2["x-snapshot-id"] == "snap-trackb-v2"
    assert json.loads(body_v2)["count"] == 1


def test_high_concurrency_64_workers_zero_locks_with_vbm_writes(tmp_path: Path, monkeypatch: Any) -> None:
    decls_db, _ = _seed_track_b_workspace(tmp_path)
    monkeypatch.setenv("GIGALEAN_DECLS_DB", str(decls_db))
    monkeypatch.setenv("GIGALEAN_VBM_DB", str(tmp_path / "data" / "vbm_store.db"))
    monkeypatch.setenv("GIGALEAN_SHARDS_DIR", str(tmp_path / "data" / "shards"))
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")
    monkeypatch.delenv("GIGALEAN_WRITE_API_KEYS", raising=False)
    monkeypatch.delenv("GIGALEAN_REQUIRE_WRITE_AUTH", raising=False)

    app = create_asgi_app(tmp_path)

    queries = [
        ("GET", "/api/v1/typesearch", urlencode({"q": '"Nat.add_comm"', "include_upstream": "false"}), b""),
        ("GET", "/api/v1/typesearch", urlencode({"q": '"List.map_append"', "include_upstream": "false"}), b""),
        ("GET", "/api/v1/typesearch", urlencode({"q": '"add_comm"', "include_upstream": "false"}), b""),
        ("GET", "/api/v1/typesearch", urlencode({"q": "|- _ + _ = _ + _", "include_upstream": "false"}), b""),
        (
            "POST",
            "/api/v1/decls/batch",
            "",
            json.dumps({"items": [{"repo": LEAN4_REPO, "qualified_name": "Nat.add_comm"}]}).encode(),
        ),
        ("GET", "/api/v1/decls", urlencode({"repo": LEAN4_REPO, "path": "src/Init/Prelude.lean"}), b""),
    ]

    def _run_one(i: int) -> tuple[int, str]:
        if i % 16 == 0:
            payload = json.dumps(
                {
                    "block_id": f"vbm:conc-{i}",
                    "statement_title": f"Conc{i}",
                    "lean_statement": f"theorem conc_{i} : True := trivial",
                    "dependencies": [{"repo": LEAN4_REPO, "path": "src/Init/Prelude.lean", "pinned_sha": LEAN4_SHA}],
                }
            ).encode()
            st, _, body = asyncio.run(_call_asgi(app, "POST", "/api/v1/vbm/blocks", body=payload))
            return st, body.decode("utf-8", errors="ignore")
        method, path, qs, body = queries[i % len(queries)]
        st, _, resp = asyncio.run(_call_asgi(app, method, path, query=qs, body=body))
        return st, resp.decode("utf-8", errors="ignore")

    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        results = list(ex.map(_run_one, range(256)))

    for st, txt in results:
        assert st in (200, 201), f"Unexpected status {st}: {txt[:200]}"
        assert "database is locked" not in txt.lower()
        assert "stale_snapshot" not in txt.lower()


def test_autosync_manager_never_targets_live_serving_db(tmp_path: Path) -> None:
    live_db = tmp_path / "data" / "gigalean_decls.db"
    mgr = DeclAutoSyncManager(tmp_path, live_db)
    assert mgr.staging_db_path.resolve() != live_db.resolve()
    assert mgr.status()["mode"] == "staging_swap"
    assert mgr.status()["staging_db_path"] == str(mgr.staging_db_path)


def test_prefer_mathlib_sorry_free_and_batch_typesearch(tmp_path: Path, monkeypatch: Any) -> None:
    """Verify prefer_mathlib ranks core repos ahead of community repos, sorry_free filters sorries,
    and POST /api/v1/typesearch/batch + MCP gigalean_type_search_batch return deduplicated results."""
    decls_db, _ = _seed_track_b_workspace(tmp_path)

    # Inject a community repo with matching lemmas AND a sorry lemma into the snapshot
    ext_repo = "community/external-crowd"
    ext_sha = "eeeeeeee11112222333344445555666677778888"
    ext_src = "\n".join(
        [
            "namespace Ext",
            "theorem add_comm (a b : Nat) : a + b = b + a := by sorry",
            "theorem add_comm_clean (a b : Nat) : a + b = b + a := by omega",
            "end Ext",
        ]
    )
    snap_dir = tmp_path / "data" / "snapshots" / "snap-trackb-v1"
    snap_decls = snap_dir / "decls.db"
    snap_lookup = snap_dir / "lookup.db"
    ext_rows = extract_lean_declarations(ext_src, repo=ext_repo, rel_path="Ext/Basic.lean")
    upsert_repo_decls(snap_decls, ext_repo, ext_sha, 1, ext_rows)
    with sqlite3.connect(str(snap_decls), isolation_level=None) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode = DELETE;")
    build_lookup_sidecar(snap_decls, snap_lookup, snapshot_id="snap-trackb-v1")

    monkeypatch.setenv("GIGALEAN_DECLS_DB", str(snap_decls))
    monkeypatch.setenv("GIGALEAN_VBM_DB", str(tmp_path / "data" / "vbm_store.db"))
    monkeypatch.setenv("GIGALEAN_SHARDS_DIR", str(tmp_path / "data" / "shards"))
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")

    app = create_asgi_app(tmp_path)

    # 1. GET /api/v1/typesearch with prefer_mathlib=true ranks core repos first and tags is_mathlib_core
    st, _, body = asyncio.run(
        _call_asgi(
            app,
            "GET",
            "/api/v1/typesearch",
            query=urlencode({"q": '"add_comm"', "prefer_mathlib": "true", "include_upstream": "false"}),
        )
    )
    assert st == 200
    doc = json.loads(body)
    assert doc["count"] >= 2
    assert doc["hits"][0]["is_mathlib_core"] is True
    assert doc["hits"][0]["repo"] in (LEAN4_REPO, OTHER_REPO)

    # 2. sorry_free=true filters out Ext.add_comm (which has sorry) while keeping Ext.add_comm_clean
    st_sf, _, body_sf = asyncio.run(
        _call_asgi(
            app,
            "GET",
            "/api/v1/typesearch",
            query=urlencode({"q": '"add_comm"', "repo": ext_repo, "sorry_free": "true", "include_upstream": "false"}),
        )
    )
    assert st_sf == 200
    sf_hits = json.loads(body_sf)["hits"]
    assert all(h.get("sorry_free") is True for h in sf_hits)
    assert not any(h["name"] == "Ext.add_comm" for h in sf_hits)

    # 3. POST /api/v1/typesearch/batch runs multiple queries in 1 RTT with deduplicated Mathlib-first merged_hits
    batch_payload = {
        "queries": ['"add_comm"', '"List.length_map"', "|- _ + _ = _ + _"],
        "prefer_mathlib": True,
        "exclude_private": True,
        "sorry_free": True,
        "limit_per_query": 5,
        "merged_limit": 10,
    }
    st_b, hdrs_b, body_b = asyncio.run(
        _call_asgi(app, "POST", "/api/v1/typesearch/batch", body=json.dumps(batch_payload).encode())
    )
    assert st_b == 200
    assert hdrs_b["x-snapshot-id"] == "snap-trackb-v1"
    bdoc = json.loads(body_b)
    assert bdoc["ok"] is True
    assert bdoc["query_count"] == 3
    assert bdoc["merged_count"] >= 2
    assert bdoc["mathlib_core_count"] >= 2
    assert bdoc["merged_hits"][0]["is_mathlib_core"] is True
    assert all(not h.get("is_private") for h in bdoc["merged_hits"])
    assert all(h.get("sorry_free") is True for h in bdoc["merged_hits"])

    # 4. Stale snapshot_id on batch -> 409
    st_stale, _, _ = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/typesearch/batch",
            body=json.dumps({"queries": ['"add_comm"'], "snapshot_id": "snap-wrong"}).encode(),
        )
    )
    assert st_stale == 409

    # 5. MCP tool gigalean_type_search_batch works via JSON-RPC
    mcp_req = {
        "jsonrpc": "2.0",
        "id": 42,
        "method": "tools/call",
        "params": {
            "name": "gigalean_type_search_batch",
            "arguments": {"queries": ['"Nat.add_comm"', '"List.map_append"'], "prefer_mathlib": True},
        },
    }
    st_m, _, body_m = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=json.dumps(mcp_req).encode()))
    assert st_m == 200
    mdoc = json.loads(body_m)
    inner = json.loads(mdoc["result"]["content"][0]["text"])
    assert inner["ok"] is True
    assert inner["merged_count"] >= 2
    assert inner["merged_hits"][0]["is_mathlib_core"] is True

    # 6. TieredRateLimiter classifies POST /api/v1/typesearch/batch as read tier (not write tier)
    from gigalean.asgi_app import TieredRateLimiter

    assert TieredRateLimiter.classify_tier("POST", "/api/v1/typesearch/batch") == "read"
    assert TieredRateLimiter.classify_tier("POST", "/api/v1/loogle/batch") == "read"

    # 7. Even when lookup.db lacks core repos (only in decls_fts), prefer_mathlib falls back to single-repo core FTS5
    with sqlite3.connect(str(snap_lookup)) as lconn:
        lconn.execute(
            "DELETE FROM decls_index WHERE repo_id IN (SELECT repo_id FROM decls_repos WHERE repo IN (?, ?))",
            (LEAN4_REPO, OTHER_REPO),
        )
        lconn.commit()
    app_fallback = create_asgi_app(tmp_path)
    st_fb, _, body_fb = asyncio.run(
        _call_asgi(
            app_fallback,
            "GET",
            "/api/v1/typesearch",
            query=urlencode({"q": '"add_comm"', "prefer_mathlib": "true", "include_upstream": "false", "limit": "5"}),
        )
    )
    assert st_fb == 200
    fb_doc = json.loads(body_fb)
    assert fb_doc["count"] >= 2
    assert fb_doc["hits"][0]["is_mathlib_core"] is True
    assert fb_doc["hits"][0]["repo"] in (LEAN4_REPO, OTHER_REPO)


def test_hybrid_search_and_subgoal_retrieve_v10_verify_loop(tmp_path: Path, monkeypatch: Any) -> None:
    """Verify v10 + Chat 1.2 Verify-mode endpoints:
    - POST & GET /api/v1/search/hybrid (declarations + modules + papers + directly_callable/external_reference split)
    - POST /api/v1/subgoal-retrieve (P1 diagnostic/goal extraction + Mathlib-first sorry_free batched lookup)
    - MCP tools gigalean_hybrid_search & gigalean_subgoal_retrieve + initialize instructions
    - TieredRateLimiter classifies both POST endpoints as read tier
    - Stale snapshot_id returns 409
    """
    decls_db, _ = _seed_track_b_workspace(tmp_path)

    ext_repo = "community/external-crowd"
    ext_sha = "eeeeeeee11112222333344445555666677778888"
    ext_src = "\n".join(
        [
            "namespace Ext",
            "theorem add_comm (a b : Nat) : a + b = b + a := by sorry",
            "theorem add_comm_clean (a b : Nat) : a + b = b + a := by omega",
            "end Ext",
        ]
    )
    snap_dir = tmp_path / "data" / "snapshots" / "snap-trackb-v1"
    snap_decls = snap_dir / "decls.db"
    snap_lookup = snap_dir / "lookup.db"
    ext_rows = extract_lean_declarations(ext_src, repo=ext_repo, rel_path="Ext/Basic.lean")
    upsert_repo_decls(snap_decls, ext_repo, ext_sha, 1, ext_rows)
    with sqlite3.connect(str(snap_decls), isolation_level=None) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode = DELETE;")
    build_lookup_sidecar(snap_decls, snap_lookup, snapshot_id="snap-trackb-v1")

    monkeypatch.setenv("GIGALEAN_DECLS_DB", str(snap_decls))
    monkeypatch.setenv("GIGALEAN_VBM_DB", str(tmp_path / "data" / "vbm_store.db"))
    monkeypatch.setenv("GIGALEAN_SHARDS_DIR", str(tmp_path / "data" / "shards"))
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")

    app = create_asgi_app(tmp_path)

    # 1. POST /api/v1/search/hybrid
    hybrid_payload = {
        "query": '"add_comm"',
        "prefer_mathlib": True,
        "exclude_private": True,
        "sorry_free": True,
        "limit": 10,
        "paper_limit": 5,
    }
    st_h, hdrs_h, body_h = asyncio.run(
        _call_asgi(app, "POST", "/api/v1/search/hybrid", body=json.dumps(hybrid_payload).encode())
    )
    assert st_h == 200
    assert hdrs_h["x-snapshot-id"] == "snap-trackb-v1"
    hdoc = json.loads(body_h)
    assert hdoc["ok"] is True
    assert hdoc["snapshot_id"] == "snap-trackb-v1"
    assert len(hdoc["declarations"]) >= 2
    assert hdoc["mathlib_core_count"] >= 2
    assert all(h["is_mathlib_core"] is True for h in hdoc["directly_callable"])
    assert all(h["is_mathlib_core"] is False for h in hdoc["external_reference"])
    assert all(h.get("sorry_free") is True for h in hdoc["declarations"])
    assert isinstance(hdoc["modules"], list)
    assert isinstance(hdoc["papers"], list)

    # 2. GET /api/v1/search/hybrid
    st_hg, _, body_hg = asyncio.run(
        _call_asgi(
            app,
            "GET",
            "/api/v1/search/hybrid",
            query=urlencode({"q": '"List.map_append"', "include_upstream": "false"}),
        )
    )
    assert st_hg == 200
    hgdoc = json.loads(body_hg)
    assert hgdoc["ok"] is True
    assert any(h["name"] == "List.map_append" for h in hgdoc["directly_callable"])

    # Stale snapshot_id on hybrid -> 409
    st_hstale, _, _ = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/search/hybrid",
            body=json.dumps({"query": '"add_comm"', "snapshot_id": "snap-wrong"}).encode(),
        )
    )
    assert st_hstale == 409

    # 3. POST /api/v1/subgoal-retrieve (P1 mid-proof retrieval from Lean diagnostics + stuck goal)
    p1_payload = {
        "goal_statement": "theorem foo (n m : Nat) : n + m = m + n",
        "diagnostic": (
            "error: unknown identifier 'Nat.add_comm'\n"
            "unsolved goals\n"
            "n m : Nat\n"
            "⊢ n + m = m + n\n"
        ),
        "failed_code": "theorem foo (n m : Nat) : n + m = m + n := by exact Nat.add_comm n m",
        "max_queries": 4,
        "prefer_mathlib": True,
        "exclude_private": True,
        "sorry_free": True,
    }
    st_p1, hdrs_p1, body_p1 = asyncio.run(
        _call_asgi(app, "POST", "/api/v1/subgoal-retrieve", body=json.dumps(p1_payload).encode())
    )
    assert st_p1 == 200
    assert hdrs_p1["x-snapshot-id"] == "snap-trackb-v1"
    p1doc = json.loads(body_p1)
    assert p1doc["ok"] is True
    assert p1doc["snapshot_id"] == "snap-trackb-v1"
    assert p1doc["query_count"] >= 1 and p1doc["query_count"] <= 4
    assert any("Nat.add_comm" in q for q in p1doc["generated_queries"])
    assert p1doc["mathlib_core_count"] >= 1
    assert any(h["name"] == "Nat.add_comm" for h in p1doc["directly_callable"])
    assert all(h.get("sorry_free") is True for h in p1doc["merged_hits"])

    # Stale snapshot_id on subgoal-retrieve -> 409
    st_p1stale, _, _ = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/subgoal-retrieve",
            body=json.dumps({"diagnostic": "error: unknown identifier 'Nat.add_comm'", "snapshot_id": "snap-wrong"}).encode(),
        )
    )
    assert st_p1stale == 409

    # 4. MCP tools: tools/list, initialize instructions, gigalean_hybrid_search, gigalean_subgoal_retrieve
    st_init, _, body_init = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/mcp/v1",
            body=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode(),
        )
    )
    assert st_init == 200
    init_doc = json.loads(body_init)["result"]
    assert "gigalean_hybrid_search" in init_doc["instructions"]
    assert "gigalean_subgoal_retrieve" in init_doc["instructions"]

    st_list, _, body_list = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/mcp/v1",
            body=json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).encode(),
        )
    )
    assert st_list == 200
    tool_names = {t["name"] for t in json.loads(body_list)["result"]["tools"]}
    assert "gigalean_hybrid_search" in tool_names
    assert "gigalean_subgoal_retrieve" in tool_names

    mcp_hybrid = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "gigalean_hybrid_search",
            "arguments": {"query": '"Nat.add_comm"', "prefer_mathlib": True, "sorry_free": True},
        },
    }
    st_mh, _, body_mh = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=json.dumps(mcp_hybrid).encode()))
    assert st_mh == 200
    mh_inner = json.loads(json.loads(body_mh)["result"]["content"][0]["text"])
    assert mh_inner["ok"] is True
    assert mh_inner["mathlib_core_count"] >= 1

    mcp_p1 = {
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {
            "name": "gigalean_subgoal_retrieve",
            "arguments": {
                "diagnostic": "error: unknown identifier 'List.map_append'",
                "max_queries": 4,
            },
        },
    }
    st_mp1, _, body_mp1 = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=json.dumps(mcp_p1).encode()))
    assert st_mp1 == 200
    mp1_inner = json.loads(json.loads(body_mp1)["result"]["content"][0]["text"])
    assert mp1_inner["ok"] is True
    assert any(h["name"] == "List.map_append" for h in mp1_inner["directly_callable"])

    # 5. TieredRateLimiter classifies POST /api/v1/search/hybrid & POST /api/v1/subgoal-retrieve as read tier
    from gigalean.asgi_app import TieredRateLimiter

    assert TieredRateLimiter.classify_tier("POST", "/api/v1/search/hybrid") == "read"
    assert TieredRateLimiter.classify_tier("POST", "/api/v1/subgoal-retrieve") == "read"

