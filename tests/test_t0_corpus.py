"""Tests for Milestone 2: content-addressed T0 receipts, cross-repo cone coverage,
Mathlib base-pool hardlink seeding & LRU pruning, ASGI T0 routes, and live turbo-lean verification.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.t0_corpus import (
    init_t0_receipts_db,
    list_base_pools,
    make_pool_key,
    query_cone_receipt,
    query_file_t0,
    query_t0_coverage,
    record_cone_receipts,
    select_unverified_t0_work_queue,
    upsert_base_pool,
    validate_receipt_soundness,
    verify_lake_project_t0,
)
from gigalean.t0_pools import find_ready_pool_dir, pool_dir_for_key, prune_pools, seed_workspace_from_pool
from gigalean.t0_verifier import discover_installed_toolchains, find_turbo_lean_binary
from gigalean.t3_audit import audit_repo_directory, init_t3_audit_db, upsert_repo_t3_audit


def _write(base: Path, rel: str, content: str) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def _fake_receipt(
    file_rel: str = "Shared/Top.lean",
    *,
    forbidden: int = 0,
    pubkey: str = "a" * 64,
    sig: str = "b" * 128,
    blake3: str = "c" * 64,
) -> dict[str, Any]:
    return {
        "schema_version": 2,
        "mode": "untrusted",
        "kernel_engine": "standard",
        "lean_toolchain": "leanprover/lean4:v4.37.1",
        "interface_hash": "d" * 64,
        "files_audited": 1,
        "forbidden_constructs_found": forbidden,
        "per_file_interfaces": {file_rel: "e" * 64},
        "receipt_blake3": blake3,
        "signature_alg": "ed25519-v1",
        "ed25519_pubkey": pubkey,
        "ed25519_signature": sig,
    }


def test_receipt_soundness_gate_fail_closed() -> None:
    good = _fake_receipt("Lib/Good.lean")
    ok, errs = validate_receipt_soundness(
        good,
        allowed_axioms=["propext", "Classical.choice", "Quot.sound"],
        expected_file_rel="Lib/Good.lean",
        trusted_pubkeys={"a" * 64},
    )
    assert ok, errs

    # Reject non-standard axiom / sorryAx
    ok_ax, errs_ax = validate_receipt_soundness(good, allowed_axioms=["propext", "sorryAx"])
    assert not ok_ax
    assert any("non-standard axioms" in e for e in errs_ax)

    # Reject forbidden constructs
    ok_fb, errs_fb = validate_receipt_soundness(_fake_receipt("Lib/Good.lean", forbidden=1))
    assert not ok_fb
    assert any("forbidden_constructs_found" in e for e in errs_fb)

    # Reject file absent from per_file_interfaces
    ok_f, errs_f = validate_receipt_soundness(good, expected_file_rel="Lib/Other.lean")
    assert not ok_f
    assert any("per_file_interfaces" in e for e in errs_f)

    # Reject untrusted pubkey
    ok_pk, errs_pk = validate_receipt_soundness(good, trusted_pubkeys={"f" * 64})
    assert not ok_pk
    assert any("trusted worker pubkey" in e for e in errs_pk)

    # Reject missing signature
    ok_sig, _ = validate_receipt_soundness(_fake_receipt("Lib/Good.lean", sig="short"))
    assert not ok_sig


def test_cross_repo_cone_dedup_coverage_and_monotonic_preservation(tmp_path: Path) -> None:
    # Repo A has 2 clean files; Repo B has the exact same 2 files PLUS 1 extra clean file
    dir_a = tmp_path / "repoA"
    _write(dir_a, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _write(dir_a, "lakefile.toml", 'name = "shared"\n[[lean_lib]]\nname = "Shared"\n')
    _write(dir_a, "Shared/Base.lean", "theorem base_id (n : Nat) : n = n := rfl\n")
    _write(dir_a, "Shared/Top.lean", "import Shared.Base\ntheorem top_id (n : Nat) : n = n := base_id n\n")

    dir_b = tmp_path / "repoB"
    _write(dir_b, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _write(dir_b, "lakefile.toml", 'name = "shared"\n[[lean_lib]]\nname = "Shared"\n')
    _write(dir_b, "Shared/Base.lean", "theorem base_id (n : Nat) : n = n := rfl\n")
    _write(dir_b, "Shared/Top.lean", "import Shared.Base\ntheorem top_id (n : Nat) : n = n := base_id n\n")
    _write(dir_b, "Shared/Extra.lean", "import Shared.Top\ntheorem extra_id : 1 + 1 = 2 := rfl\n")

    rep_a = audit_repo_directory(dir_a, full_name="org/repoA", head_sha="1" * 40)
    rep_b = audit_repo_directory(dir_b, full_name="org/repoB", head_sha="2" * 40)

    t3_db = tmp_path / "t3.db"
    t0_db = tmp_path / "t0.db"
    init_t3_audit_db(t3_db)
    upsert_repo_t3_audit(t3_db, rep_a)
    upsert_repo_t3_audit(t3_db, rep_b)
    init_t0_receipts_db(t0_db)

    # Verify ONLY repoA's 2 cones
    rows_a = [
        {
            "cone_sha256": f["cone_sha256"],
            "source_sha256": f["source_sha256"],
            "lean_toolchain": "leanprover/lean4:v4.37.1",
            "status": "t0_verified",
            "allowed_axioms": ["propext", "Classical.choice", "Quot.sound"],
            "receipt_blake3": "c" * 64,
            "ed25519_pubkey": "a" * 64,
            "ed25519_signature": "b" * 128,
            "receipt_verified": True,
            "receipt": _fake_receipt(f["path"]),
            "source_repo": "org/repoA",
            "source_path": f["path"],
            "source_head_sha": "1" * 40,
        }
        for f in rep_a["files"]
    ]
    st_ins = record_cone_receipts(t0_db, rows_a)
    assert st_ins == {"inserted": 2, "updated": 0, "preserved_verified": 0}

    # Coverage join: 2 unique verified cones automatically certify 4 of 5 eligible files (80%, 2.0x dedup!)
    cov = query_t0_coverage(t3_db, t0_db)
    assert cov["t0_verified_unique_cones"] == 2
    assert cov["t0_verified_files"] == 4
    assert cov["t0_eligible_files"] == 5
    assert cov["t0_verified_pct_of_eligible"] == 80.0
    assert cov["dedup_amplification_ratio"] == 2.0
    assert cov["t0_verified_repos"] == 2

    # RepoB's Shared/Top.lean inherits T0 status via cone_sha256 dedup!
    fb = query_file_t0(t3_db, t0_db, "org/repoB", "Shared/Top.lean")
    assert fb is not None
    assert fb["t0_verified"] is True
    assert fb["t0_inherited_via_cone_dedup"] is True
    assert fb["t0_receipt"]["provenance"]["repo"] == "org/repoA"

    # Unverified queue completely skips repoA and only schedules repoB (1 remaining unverified file)
    queue = select_unverified_t0_work_queue(t3_db, t0_db)
    assert len(queue) == 1
    assert queue[0]["repo"] == "org/repoB"
    assert queue[0]["unverified_files"] == 1

    # Monotonic preservation: later timeout MUST NOT overwrite an existing t0_verified cone
    st_downgrade = record_cone_receipts(
        t0_db,
        [
            {
                "cone_sha256": rep_a["files"][0]["cone_sha256"],
                "source_sha256": rep_a["files"][0]["source_sha256"],
                "lean_toolchain": "leanprover/lean4:v4.37.1",
                "status": "t0_timeout",
            }
        ],
    )
    assert st_downgrade["preserved_verified"] == 1
    rcpt_after = query_cone_receipt(t0_db, rep_a["files"][0]["cone_sha256"])
    assert rcpt_after is not None and rcpt_after["status"] == "t0_verified"


def test_pool_hardlink_seeding_and_lru_pruning(tmp_path: Path) -> None:
    pools_dir = tmp_path / "pools"
    t0_db = tmp_path / "t0.db"
    init_t0_receipts_db(t0_db)

    pk_old = make_pool_key("leanprover/lean4:v4.20.0", "1111aaaa2222bbbb")
    pk_new = make_pool_key("leanprover/lean4:v4.37.1", "3333cccc4444dddd")
    pdir_old = pool_dir_for_key(pools_dir, pk_old)
    pdir_new = pool_dir_for_key(pools_dir, pk_new)

    # Populate mock pool artifacts
    _write(pdir_old, ".lake/packages/batteries/Batteries.olean", "x" * 2048)
    _write(pdir_old, ".lake/build/lib/Mathlib.olean", "y" * 4096)
    _write(pdir_old, "Mathlib/Init.lean", "theorem m_init : True := trivial\n")
    _write(pdir_old, "lakefile.lean", "package mathlib\n")

    _write(pdir_new, ".lake/build/lib/Mathlib.olean", "z" * 4096)

    upsert_base_pool(
        t0_db,
        {
            "pool_key": pk_old,
            "lean_toolchain": "leanprover/lean4:v4.20.0",
            "mathlib_rev": "1111aaaa2222bbbb",
            "pool_dir": str(pdir_old),
            "status": "ready",
            "olean_count": 2,
            "size_bytes": 6200,
            "warmed_at_utc": "2026-01-01T00:00:00Z",
            "last_used_at_utc": "2026-01-01T00:00:00Z",
        },
    )
    upsert_base_pool(
        t0_db,
        {
            "pool_key": pk_new,
            "lean_toolchain": "leanprover/lean4:v4.37.1",
            "mathlib_rev": "3333cccc4444dddd",
            "pool_dir": str(pdir_new),
            "status": "ready",
            "olean_count": 1,
            "size_bytes": 4096,
            "warmed_at_utc": "2026-06-01T00:00:00Z",
            "last_used_at_utc": "2026-06-01T00:00:00Z",
        },
    )

    found = find_ready_pool_dir(t0_db, pools_dir, lean_toolchain="leanprover/lean4:v4.20.0", mathlib_rev="1111aaaa2222bbbb")
    assert found == pdir_old

    # Seed into a fresh project checkout (preserving any pre-existing file)
    proj = tmp_path / "downstream_proj"
    existing_f = _write(proj, ".lake/packages/batteries/Batteries.olean", "keep-me")
    stats = seed_workspace_from_pool(pdir_old, proj)
    assert stats["hardlinked"] >= 3
    assert stats["skipped"] >= 1
    assert existing_f.read_text(encoding="utf-8") == "keep-me"
    seeded_olean = proj / ".lake" / "packages" / "mathlib" / ".lake" / "build" / "lib" / "Mathlib.olean"
    assert seeded_olean.is_file()
    assert seeded_olean.stat().st_ino == (pdir_old / ".lake" / "build" / "lib" / "Mathlib.olean").stat().st_ino

    # Reset pk_old last_used to be older than pk_new, then LRU-prune to 5000 bytes
    upsert_base_pool(
        t0_db,
        {
            "pool_key": pk_old,
            "lean_toolchain": "leanprover/lean4:v4.20.0",
            "mathlib_rev": "1111aaaa2222bbbb",
            "pool_dir": str(pdir_old),
            "status": "ready",
            "olean_count": 2,
            "size_bytes": 6200,
            "warmed_at_utc": "2026-01-01T00:00:00Z",
            "last_used_at_utc": "2026-01-01T00:00:00Z",
        },
    )
    pruned = prune_pools(pools_dir, t0_db, max_bytes=5000)
    assert pruned["evicted_pools"] == [pk_old]
    assert not pdir_old.exists()
    assert pdir_new.is_dir()
    remaining = list_base_pools(t0_db)
    assert [p["pool_key"] for p in remaining] == [pk_new]


def test_asgi_t0_coverage_receipt_pools_queue_and_authenticated_push(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gigalean.asgi_app import create_asgi_app

    repo_dir = tmp_path / "mini_lean"
    _write(repo_dir, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _write(repo_dir, "lakefile.toml", 'name = "mini"\n[[lean_lib]]\nname = "Mini"\n')
    _write(repo_dir, "Mini/A.lean", "theorem a : 1 + 1 = 2 := rfl\n")

    t3_db = tmp_path / "gigalean_t3_audit.db"
    t0_db = tmp_path / "gigalean_t0_receipts.db"
    init_t3_audit_db(t3_db)
    rep = audit_repo_directory(repo_dir, full_name="demo/mini", head_sha="a" * 40)
    upsert_repo_t3_audit(t3_db, rep)
    init_t0_receipts_db(t0_db)

    monkeypatch.setenv("GIGALEAN_T3_DB", str(t3_db))
    monkeypatch.setenv("GIGALEAN_T0_RECEIPTS_DB", str(t0_db))
    monkeypatch.setenv("GIGALEAN_T0_WORKER_KEYS", "secret-worker-key")
    monkeypatch.setenv("GIGALEAN_T0_VERIFY_SIGNATURES", "0")

    mock_root = tmp_path / "mock_root"
    _write(mock_root, "api/summary.json", json.dumps({"lean4_total_files": 1, "repository_count": 1}))
    _write(mock_root, "api/domains.json", json.dumps({"domains": []}))
    _write(mock_root, "api/repos.json", json.dumps({"repositories": []}))
    _write(mock_root, "index/manifest.json", json.dumps({"repositories": [], "domains": {}}))
    _write(mock_root, "index/domains.json", json.dumps({"domains": []}))
    app = create_asgi_app(mock_root)

    async def _call(
        method: str,
        path: str,
        query: str = "",
        body: bytes = b"",
        headers: list[tuple[bytes, bytes]] | None = None,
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
            "headers": list(headers or []),
        }
        await app(scope, receive, send)
        start = next(m for m in sent if m["type"] == "http.response.start")
        hdrs = {k.decode("latin1").lower(): v.decode("latin1") for k, v in start["headers"]}
        payload = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return int(start["status"]), hdrs, payload

    # Initial queue has 1 unverified project; coverage is 0%
    st_q, _, body_q = asyncio.run(_call("GET", "/api/v1/t0/queue"))
    assert st_q == 200
    assert json.loads(body_q)["count"] == 1

    st_c0, _, body_c0 = asyncio.run(_call("GET", "/api/v1/t0/coverage"))
    assert st_c0 == 200
    assert json.loads(body_c0)["t0_verified_files"] == 0

    cone_hash = rep["files"][0]["cone_sha256"]
    src_hash = rep["files"][0]["source_sha256"]
    push_body = json.dumps(
        {
            "receipts": [
                {
                    "cone_sha256": cone_hash,
                    "source_sha256": src_hash,
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "allowed_axioms": ["propext", "Classical.choice", "Quot.sound"],
                    "receipt": _fake_receipt("Mini/A.lean"),
                    "provenance": {"repo": "demo/mini", "path": "Mini/A.lean", "head_sha": "a" * 40},
                },
                {
                    "cone_sha256": "9" * 64,
                    "source_sha256": "8" * 64,
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "allowed_axioms": ["propext", "sorryAx"],
                    "receipt": _fake_receipt("Mini/Evil.lean"),
                },
            ]
        }
    ).encode("utf-8")

    # Unauthenticated POST rejected (401)
    st_unauth, _, _ = asyncio.run(_call("POST", "/api/v1/t0/receipts", body=push_body))
    assert st_unauth == 401

    # Authenticated POST accepts clean receipt and rejects sorryAx receipt
    st_ok, _, body_ok = asyncio.run(
        _call(
            "POST",
            "/api/v1/t0/receipts",
            body=push_body,
            headers=[(b"x-gigalean-key", b"secret-worker-key"), (b"content-type", b"application/json")],
        )
    )
    assert st_ok == 200
    p_doc = json.loads(body_ok)
    assert p_doc["accepted"] == 1
    assert p_doc["rejected"] == 1

    # Coverage is now 100%, queue is now empty, and receipt lookup works by cone or repo+path!
    st_c1, _, body_c1 = asyncio.run(_call("GET", "/api/v1/t0/coverage"))
    assert st_c1 == 200
    assert json.loads(body_c1)["t0_verified_pct_of_eligible"] == 100.0

    st_q2, _, body_q2 = asyncio.run(_call("GET", "/api/v1/t0/queue"))
    assert st_q2 == 200
    assert json.loads(body_q2)["count"] == 0

    st_r1, _, body_r1 = asyncio.run(_call("GET", "/api/v1/t0/receipt", f"cone={cone_hash}"))
    assert st_r1 == 200
    assert json.loads(body_r1)["verified"] is True

    st_r2, _, body_r2 = asyncio.run(_call("GET", "/api/v1/t0/receipt", "repo=demo/mini&path=Mini/A.lean"))
    assert st_r2 == 200
    assert json.loads(body_r2)["t0_verified"] is True

    st_p, _, body_p = asyncio.run(_call("GET", "/api/v1/t0/pools"))
    assert st_p == 200
    assert json.loads(body_p)["count"] == 0


@pytest.mark.skipif(not find_turbo_lean_binary(), reason="turbo-lean not installed")
def test_live_turbo_lean_verify_mixed_project_cone_cache_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = discover_installed_toolchains()
    if not installed:
        pytest.skip("No elan Lean 4 toolchains installed locally")
    tc = installed[-1]

    # Mixed project: 2 clean modules + 1 sorry module + 1 transitively-sorry root
    proj_a = tmp_path / "mixed_a"
    _write(proj_a, "lean-toolchain", f"{tc}\n")
    _write(proj_a, "lakefile.toml", 'name = "mixlive"\n[[lean_lib]]\nname = "MixLive"\n')
    _write(proj_a, "MixLive.lean", "import MixLive.Top\nimport MixLive.Bad\n")
    _write(proj_a, "MixLive/Base.lean", "theorem base_add_zero (n : Nat) : n + 0 = n := Nat.add_zero n\n")
    _write(proj_a, "MixLive/Top.lean", "import MixLive.Base\ntheorem top_add_zero (n : Nat) : n + 0 = n := base_add_zero n\n")
    _write(proj_a, "MixLive/Bad.lean", "theorem unfinished : False := by sorry\n")

    t3_db = tmp_path / "live_t3.db"
    t0_db = tmp_path / "live_t0.db"
    state_dir = tmp_path / "state"

    rep_a = audit_repo_directory(proj_a, full_name="live/repoA", head_sha="a" * 40)
    assert rep_a["t0_eligible_files"] == 2
    assert rep_a["transitive_sorry_files"] == 2
    init_t3_audit_db(t3_db)
    upsert_repo_t3_audit(t3_db, rep_a)

    # 1. Real turbo-lean T0 kernel verification of the clean sub-DAG (excluding Bad.lean & MixLive.lean)
    res1 = verify_lake_project_t0(
        proj_a,
        full_name="live/repoA",
        project_root="",
        head_sha="a" * 40,
        t0_db_path=t0_db,
        state_dir=state_dir,
        audit_report=rep_a,
        require_sandbox=False,
        timeout_s=90.0,
    )
    assert res1["ok"] is True, res1
    assert res1["status"] == "t0_verified"
    assert res1["files_verified"] == 2
    assert res1["files_cached_cone"] == 0
    assert res1["receipt_blake3"]

    # 2. Re-running on same project hits the content-addressed cone cache immediately (0 Lean invocations)
    res2 = verify_lake_project_t0(
        proj_a,
        full_name="live/repoA",
        project_root="",
        head_sha="a" * 40,
        t0_db_path=t0_db,
        state_dir=state_dir,
        audit_report=rep_a,
        require_sandbox=False,
    )
    assert res2["status"] == "t0_cached"
    assert res2["files_cached_cone"] == 2
    assert res2["files_verified"] == 0

    # 3. Second repo with identical clean cone gets instant 100% coverage via cone_sha256 dedup!
    proj_b = tmp_path / "mixed_b"
    _write(proj_b, "lean-toolchain", f"{tc}\n")
    _write(proj_b, "lakefile.toml", 'name = "mixlive"\n[[lean_lib]]\nname = "MixLive"\n')
    _write(proj_b, "MixLive/Base.lean", "theorem base_add_zero (n : Nat) : n + 0 = n := Nat.add_zero n\n")
    _write(proj_b, "MixLive/Top.lean", "import MixLive.Base\ntheorem top_add_zero (n : Nat) : n + 0 = n := base_add_zero n\n")
    rep_b = audit_repo_directory(proj_b, full_name="live/repoB", head_sha="b" * 40)
    upsert_repo_t3_audit(t3_db, rep_b)

    cov = query_t0_coverage(t3_db, t0_db)
    assert cov["t0_verified_unique_cones"] == 2
    assert cov["t0_verified_files"] == 4
    assert cov["t0_verified_pct_of_eligible"] == 100.0
    assert cov["dedup_amplification_ratio"] == 2.0

    # 4. Smoke test CLI --local-dir + --coverage
    from scripts.run_t0_corpus_worker import main as worker_main

    rc = worker_main(
        [
            "--local-dir",
            str(proj_b),
            "--repo",
            "live/repoB",
            "--t3-db",
            str(t3_db),
            "--t0-db",
            str(t0_db),
            "--state-dir",
            str(state_dir),
            "--coverage",
        ]
    )
    assert rc == 0
    out_txt = capsys.readouterr().out
    assert '"t0_cached"' in out_txt
    assert '"t0_verified_pct_of_eligible": 100.0' in out_txt


def test_refresh_t3_meta_stats_and_large_corpus_unique_cones_swr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3
    import time
    from gigalean import t0_corpus
    from gigalean.t3_audit import refresh_t3_meta_stats

    t3_db = tmp_path / "t3.db"
    t0_db = tmp_path / "t0.db"
    init_t3_audit_db(t3_db)
    init_t0_receipts_db(t0_db)

    # Two repos with identical files -> 4 eligible files, 2 unique global cones (repo sum = 4).
    for name, sha in (("org/dup1", "1" * 40), ("org/dup2", "2" * 40)):
        rdir = tmp_path / name.replace("/", "_")
        _write(rdir, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
        _write(rdir, "lakefile.toml", 'name = "dup"\n[[lean_lib]]\nname = "Dup"\n')
        _write(rdir, "Dup/A.lean", "theorem a : True := trivial\n")
        _write(rdir, "Dup/B.lean", "import Dup.A\ntheorem b : True := a\n")
        upsert_repo_t3_audit(t3_db, audit_repo_directory(rdir, full_name=name, head_sha=sha))

    # 1. refresh_t3_meta_stats persists exact global unique_eligible_cones into meta.
    stats = refresh_t3_meta_stats(t3_db)
    assert stats == {"t0_eligible_files": 4, "unique_eligible_cones": 2}
    cov_meta = query_t0_coverage(t3_db, t0_db)
    assert cov_meta["t0_eligible_files"] == 4
    assert cov_meta["unique_eligible_cones"] == 2

    # 2. Clear meta rows and exercise the large-corpus stale-while-revalidate path.
    conn = sqlite3.connect(str(t3_db))
    conn.execute("DELETE FROM meta WHERE key LIKE 'unique_eligible_cones%'")
    conn.commit()
    conn.close()

    path_key = str(t3_db.resolve())
    with t0_corpus._UNIQUE_ELIGIBLE_CONES_LOCK:
        t0_corpus._UNIQUE_ELIGIBLE_CONES_TTL_CACHE.pop(path_key, None)
        t0_corpus._UNIQUE_ELIGIBLE_CONES_REFRESHING.discard(path_key)

    monkeypatch.setattr(t0_corpus, "_LARGE_CORPUS_ELIGIBLE_THRESHOLD", 1)
    cov_cold = query_t0_coverage(t3_db, t0_db)
    assert cov_cold["t0_eligible_files"] == 4
    assert cov_cold["unique_eligible_cones"] in (2, 4)

    # Wait briefly for the background refresh thread to populate the exact count.
    deadline = time.monotonic() + 5.0
    exact_seen = False
    while time.monotonic() < deadline:
        with t0_corpus._UNIQUE_ELIGIBLE_CONES_LOCK:
            entry = t0_corpus._UNIQUE_ELIGIBLE_CONES_TTL_CACHE.get(path_key)
        if entry is not None:
            exact_seen = True
            break
        time.sleep(0.02)
    assert exact_seen, "background unique_eligible_cones refresh did not populate TTL cache"

    cov_warm = query_t0_coverage(t3_db, t0_db)
    assert cov_warm["unique_eligible_cones"] == 2


def test_receipt_driven_queue_partial_dedup_and_asgi_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gigalean import asgi_app

    t3_db = tmp_path / "t3.db"
    t0_db = tmp_path / "t0.db"
    init_t3_audit_db(t3_db)
    init_t0_receipts_db(t0_db)

    # Repo 1: 3 eligible files on v4.37.1; Repo 2: 2 eligible files (1 shared with Repo 1) on v4.37.1;
    # Repo 3: 2 eligible files on v4.36.0.
    r1 = tmp_path / "r1"
    _write(r1, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _write(r1, "lakefile.toml", 'name = "r1"\n[[lean_lib]]\nname = "R1"\n')
    _write(r1, "R1/Shared.lean", "theorem shared_t : True := trivial\n")
    _write(r1, "R1/One.lean", "theorem one_t : 1 = 1 := rfl\n")
    _write(r1, "R1/Two.lean", "theorem two_t : 2 = 2 := rfl\n")
    rep1 = audit_repo_directory(r1, full_name="org/r1", head_sha="1" * 40)
    upsert_repo_t3_audit(t3_db, rep1)

    r2 = tmp_path / "r2"
    _write(r2, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _write(r2, "lakefile.toml", 'name = "r2"\n[[lean_lib]]\nname = "R2"\n')
    _write(r2, "R2/Shared.lean", "theorem shared_t : True := trivial\n")
    _write(r2, "R2/Extra.lean", "theorem extra_t : 3 = 3 := rfl\n")
    rep2 = audit_repo_directory(r2, full_name="org/r2", head_sha="2" * 40)
    upsert_repo_t3_audit(t3_db, rep2)

    r3 = tmp_path / "r3"
    _write(r3, "lean-toolchain", "leanprover/lean4:v4.36.0\n")
    _write(r3, "lakefile.toml", 'name = "r3"\n[[lean_lib]]\nname = "R3"\n')
    _write(r3, "R3/A.lean", "theorem r3a : True := trivial\n")
    _write(r3, "R3/B.lean", "theorem r3b : True := trivial\n")
    rep3 = audit_repo_directory(r3, full_name="org/r3", head_sha="3" * 40)
    upsert_repo_t3_audit(t3_db, rep3)

    # Verify Shared.lean and Extra.lean -> org/r2 becomes 100% verified (excluded!), org/r1 drops 3 -> 2!
    r2_files = {f["path"]: f for f in rep2["files"]}
    record_cone_receipts(
        t0_db,
        [
            {
                "cone_sha256": f["cone_sha256"],
                "source_sha256": f["source_sha256"],
                "lean_toolchain": "leanprover/lean4:v4.37.1",
                "status": "t0_verified",
                "lane": "lane1_lake",
                "receipt": _fake_receipt(f["path"]),
                "source_repo": "org/r2",
                "source_path": f["path"],
                "source_head_sha": "2" * 40,
            }
            for f in r2_files.values()
        ],
    )

    q_all = select_unverified_t0_work_queue(t3_db, t0_db)
    by_repo = {item["repo"]: item for item in q_all}
    assert "org/r2" not in by_repo
    assert by_repo["org/r1"]["unverified_files"] == 2
    assert by_repo["org/r3"]["unverified_files"] == 2

    q_min3 = select_unverified_t0_work_queue(t3_db, t0_db, min_unverified_files=3)
    assert q_min3 == []

    q_v436 = select_unverified_t0_work_queue(t3_db, t0_db, toolchain="leanprover/lean4:v4.36.0")
    assert [x["repo"] for x in q_v436] == ["org/r3"]

    # Exercise ProductionGigaLeanRuntime.t0_queue_cached() + invalidation.
    import threading

    rt = object.__new__(asgi_app.ProductionGigaLeanRuntime)
    rt.repo_root = tmp_path
    rt._t0_coverage_cache = {}
    rt._t0_coverage_lock = threading.Lock()
    rt._t0_queue_cache = {}
    rt._t0_queue_lock = threading.Lock()

    monkeypatch.setenv("GIGALEAN_T3_DB", str(t3_db))
    monkeypatch.setenv("GIGALEAN_T0_DB", str(t0_db))
    monkeypatch.setenv("GIGALEAN_T0_QUEUE_CACHE_TTL_SEC", "60")

    calls = {"n": 0}
    real_fn = asgi_app.select_unverified_t0_work_queue

    def _counting_queue(*args, **kwargs):
        calls["n"] += 1
        return real_fn(*args, **kwargs)

    monkeypatch.setattr(asgi_app, "select_unverified_t0_work_queue", _counting_queue)

    first = rt.t0_queue_cached(limit=10)
    second = rt.t0_queue_cached(limit=10)
    assert calls["n"] == 1
    assert [x["repo"] for x in first] == [x["repo"] for x in second]

    rt.invalidate_t0_coverage_cache()
    rt.t0_queue_cached(limit=10)
    assert calls["n"] == 2
