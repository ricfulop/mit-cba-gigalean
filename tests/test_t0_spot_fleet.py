"""Milestone 3 tests: pool-affinity queue sharding, official toolchain allowlist, and GCP Spot fleet orchestrator."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
import sys

from gigalean.asgi_app import create_asgi_app
from gigalean.t0_corpus import (
    assign_queue_shards,
    ensure_official_toolchain_installed,
    init_t0_receipts_db,
    is_official_lean_toolchain,
    select_unverified_t0_work_queue,
)
from gigalean.t3_audit import audit_repo_directory, init_t3_audit_db, upsert_repo_t3_audit
import scripts.gcp_t0_spot_fleet as spot_fleet

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_asgi_get(app, path: str, query: str = "") -> tuple[int, dict]:
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": query.encode("utf-8"),
        "headers": [],
    }
    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, json.loads(body.decode("utf-8"))


def test_assign_queue_shards_pool_affinity_and_mega_pool_splitting() -> None:
    # 4 balanced pools of ~100 cones each -> each pool stays atomic on exactly 1 shard!
    items = []
    for p_idx in range(4):
        pk = f"leanprover/lean4:v4.2{p_idx}.0|rev{p_idx}"
        for r_idx in range(5):
            items.append(
                {
                    "repo": f"org/p{p_idx}_r{r_idx}",
                    "project_root": "",
                    "pool_key": pk,
                    "lean_toolchain": f"leanprover/lean4:v4.2{p_idx}.0",
                    "mathlib_rev": f"rev{p_idx}",
                    "unverified_files": 20,
                    "unverified_unique_cones": 20,
                }
            )

    shards = assign_queue_shards(items, 4)
    assert len(shards) == 4
    # Strictly disjoint and complete partition
    seen = [x["repo"] for sh in shards for x in sh]
    assert len(seen) == len(items)
    assert set(seen) == {x["repo"] for x in items}
    # Pool affinity: each shard owns exactly 1 pool!
    for sh in shards:
        assert len({x["pool_key"] for x in sh}) == 1
        assert len(sh) == 5

    # Now add a mega-pool (10x larger than all others combined) -> must split across shards cleanly!
    mega_items = [
        {
            "repo": f"org/mega_{i}",
            "project_root": "",
            "pool_key": "leanprover/lean4:v4.37.1|megarev",
            "lean_toolchain": "leanprover/lean4:v4.37.1",
            "mathlib_rev": "megarev",
            "unverified_files": 100,
            "unverified_unique_cones": 100,
        }
        for i in range(12)
    ] + [
        {
            "repo": "org/tiny_0",
            "project_root": "",
            "pool_key": "leanprover/lean4:v4.20.0|tinyrev",
            "lean_toolchain": "leanprover/lean4:v4.20.0",
            "mathlib_rev": "tinyrev",
            "unverified_files": 10,
            "unverified_unique_cones": 10,
        }
    ]
    mega_shards = assign_queue_shards(mega_items, 4)
    mega_seen = [x["repo"] for sh in mega_shards for x in sh]
    assert len(mega_seen) == len(mega_items)
    assert set(mega_seen) == {x["repo"] for x in mega_items}
    # Every shard receives roughly 300 cones (none bottlenecked with all 1,200!)
    loads = [sum(x["unverified_unique_cones"] for x in sh) for sh in mega_shards]
    assert max(loads) <= 400
    assert min(loads) >= 200


def test_official_lean_toolchain_allowlist_fail_closed() -> None:
    assert is_official_lean_toolchain("leanprover/lean4:v4.37.1") is True
    assert is_official_lean_toolchain("v4.28.0-rc2") is True
    assert is_official_lean_toolchain("leanprover/lean4:4.24.0") is True
    # Reject arbitrary third-party forks, local paths, nightly tags, or shell metacharacters
    assert is_official_lean_toolchain("eviluser/lean4:v4.37.1") is False
    assert is_official_lean_toolchain("../build/release/stage1") is False
    assert is_official_lean_toolchain("build/release/stage1") is False
    assert is_official_lean_toolchain("leanprover/lean4:nightly-2026-01-01") is False
    assert is_official_lean_toolchain("leanprover/lean4:v4.37.1;rm -rf /") is False

    ok, err = ensure_official_toolchain_installed("eviluser/lean4:v4.37.1")
    assert ok is False
    assert "non-official" in err


def test_select_queue_sharded_and_asgi_shard_params(tmp_path: Path, monkeypatch) -> None:
    t3_db = tmp_path / "gigalean_t3_audit.db"
    t0_db = tmp_path / "gigalean_t0_receipts.db"
    init_t3_audit_db(t3_db)
    init_t0_receipts_db(t0_db)

    for idx in range(6):
        rdir = tmp_path / f"repo_{idx}"
        rdir.mkdir()
        (rdir / "lean-toolchain").write_text(f"leanprover/lean4:v4.2{idx % 3}.0\n", encoding="utf-8")
        (rdir / "lakefile.toml").write_text(f'name = "p{idx}"\n[[lean_lib]]\nname = "P{idx}"\n', encoding="utf-8")
        (rdir / f"P{idx}.lean").write_text(f"theorem thm_{idx} : {idx} = {idx} := rfl\n", encoding="utf-8")
        rep = audit_repo_directory(rdir, full_name=f"org/repo_{idx}", head_sha=f"sha{idx}")
        upsert_repo_t3_audit(t3_db, rep)

    s0 = select_unverified_t0_work_queue(t3_db, t0_db, shard_index=0, shard_count=3)
    s1 = select_unverified_t0_work_queue(t3_db, t0_db, shard_index=1, shard_count=3)
    s2 = select_unverified_t0_work_queue(t3_db, t0_db, shard_index=2, shard_count=3)
    all_repos = [x["repo"] for x in s0 + s1 + s2]
    assert len(all_repos) == 6
    assert len(set(all_repos)) == 6

    # Verify ASGI /api/v1/t0/queue?shard_index=K&shard_count=3 returns exact disjoint slices
    monkeypatch.setenv("GIGALEAN_T3_DB", str(t3_db))
    monkeypatch.setenv("GIGALEAN_T0_RECEIPTS_DB", str(t0_db))
    mock_root = tmp_path / "mock_root"
    (mock_root / "api").mkdir(parents=True)
    (mock_root / "index").mkdir(parents=True)
    (mock_root / "api" / "summary.json").write_text(json.dumps({"lean4_total_files": 6, "repository_count": 6}), encoding="utf-8")
    (mock_root / "api" / "domains.json").write_text(json.dumps({"domains": []}), encoding="utf-8")
    (mock_root / "api" / "repos.json").write_text(json.dumps({"repositories": []}), encoding="utf-8")
    (mock_root / "index" / "manifest.json").write_text(json.dumps({"repositories": [], "domains": {}}), encoding="utf-8")
    (mock_root / "index" / "domains.json").write_text(json.dumps({"domains": []}), encoding="utf-8")
    app = create_asgi_app(mock_root)
    api_repos: list[str] = []
    for k in range(3):
        st, body = _run_asgi_get(app, "/api/v1/t0/queue", f"shard_index={k}&shard_count=3")
        assert st == 200
        assert body["shard_index"] == k
        assert body["shard_count"] == 3
        api_repos.extend(x["repo"] for x in body["queue"])
    assert len(api_repos) == 6
    assert set(api_repos) == set(all_repos)


def test_gcp_spot_fleet_autoscaling_plan_and_dry_run_commands(tmp_path: Path) -> None:
    assert spot_fleet.auto_select_fleet_size(500)["recommended_vms"] == 0
    assert spot_fleet.auto_select_fleet_size(12_000)["recommended_vms"] == 1
    assert 2 <= spot_fleet.auto_select_fleet_size(80_000)["recommended_vms"] <= 4
    assert spot_fleet.auto_select_fleet_size(600_000, max_vms=8)["recommended_vms"] >= 5

    # Build a sample gcloud Spot command and verify every cost/security guard
    cmd = spot_fleet.build_spot_create_command(
        instance_name="gigalean-t0-spot-test-s00",
        project="yoloneer",
        zone="us-east4-a",
        machine_type="c3d-standard-60-lssd",
        network="default",
        startup_script_path=spot_fleet.DEFAULT_STARTUP_SCRIPT,
        fleet_id="test",
        shard_index=0,
        shard_count=6,
        api_url="https://api.gigalean.org",
        secret_name="gigalean-t0-worker-key",
        git_ref="main",
        turbo_lean_gcs="gs://gigalean-artifacts/bin/turbo-lean",
        max_run_hours=14,
    )
    assert "--provisioning-model=SPOT" in cmd
    assert "--instance-termination-action=DELETE" in cmd
    assert "--max-run-duration=14h" in cmd
    assert "--machine-type=c3d-standard-60-lssd" in cmd
    assert "--local-ssd=interface=NVME" not in cmd  # built-in on *-lssd types
    meta_arg = next(a for a in cmd if a.startswith("--metadata="))
    assert "GIGALEAN_SHARD_INDEX=0" in meta_arg
    assert "GIGALEAN_SHARD_COUNT=6" in meta_arg
    assert "GIGALEAN_API_KEY_SECRET=gigalean-t0-worker-key" in meta_arg
    assert "GIGALEAN_AUTO_DELETE=1" in meta_arg

    # Non-lssd machine type (n2d-standard-64) MUST explicitly attach local NVMe SSD
    cmd_n2d = spot_fleet.build_spot_create_command(
        instance_name="gigalean-t0-spot-test-s01",
        project="yoloneer",
        zone="us-east4-b",
        machine_type="n2d-standard-64",
        network="default",
        startup_script_path=spot_fleet.DEFAULT_STARTUP_SCRIPT,
        fleet_id="test",
        shard_index=1,
        shard_count=6,
        api_url="https://api.gigalean.org",
        secret_name="gigalean-t0-worker-key",
        git_ref="main",
        turbo_lean_gcs="gs://gigalean-artifacts/bin/turbo-lean",
    )
    assert cmd_n2d.count("--local-ssd=interface=NVME") == 4

    # CLI smoke test: `launch --dry-run` + `cadence`
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "gcp_t0_spot_fleet.py"),
            "launch",
            "--dry-run",
            "--count",
            "6",
            "--turbo-lean-gcs",
            "gs://gigalean-artifacts/bin/turbo-lean",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["dry_run"] is True
    assert out["vm_count"] == 6
    assert len(out["instances"]) == 6
    # Verify multi-zone spread across us-east4-a, b, c
    assert {i["zone"] for i in out["instances"]} == {"us-east4-a", "us-east4-b", "us-east4-c"}

    proc_cad = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "gcp_t0_spot_fleet.py"), "cadence"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc_cad.returncode == 0
    cad = json.loads(proc_cad.stdout)
    assert cad["measured_corpus_churn"]["repos_pushed_daily"] == 1100


def test_startup_script_preserves_snap_gcloud_path() -> None:
    text = (REPO_ROOT / "deploy" / "gcp-spot" / "worker_startup.sh").read_text(encoding="utf-8")
    assert "/snap/bin" in text


def test_signed_receipt_dedup_and_shared_receipt_asgi_ingest(tmp_path: Path, monkeypatch) -> None:
    import sqlite3
    from gigalean.t0_corpus import query_cone_receipt, record_cone_receipts

    t3_db = tmp_path / "gigalean_t3_audit.db"
    t0_db = tmp_path / "gigalean_t0_receipts.db"
    init_t3_audit_db(t3_db)
    init_t0_receipts_db(t0_db)

    # Large multi-file signed receipt (> 8 KiB) must be stored once in t0_signed_receipts
    big_pfi = {f"Mod{i:04d}.lean": f"{i:064x}" for i in range(200)}
    big_receipt = {
        "receipt_blake3": "b" * 64,
        "ed25519_pubkey": "p" * 64,
        "ed25519_signature": "s" * 128,
        "forbidden_constructs_found": 0,
        "lean_toolchain": "leanprover/lean4:v4.37.1",
        "allowed_axioms": ["propext", "Classical.choice", "Quot.sound"],
        "per_file_interfaces": big_pfi,
    }
    rows = [
        {
            "cone_sha256": f"{i:064x}",
            "source_sha256": f"{i + 1000:064x}",
            "lean_toolchain": "leanprover/lean4:v4.37.1",
            "status": "t0_verified",
            "receipt_blake3": "b" * 64,
            "ed25519_pubkey": "p" * 64,
            "ed25519_signature": "s" * 128,
            "receipt_verified": True,
            "receipt": big_receipt,
        }
        for i in range(10)
    ]
    record_cone_receipts(t0_db, rows)
    con = sqlite3.connect(str(t0_db))
    assert con.execute("SELECT COUNT(*) FROM t0_signed_receipts").fetchone()[0] == 1
    raw_stored = con.execute("SELECT receipt_json FROM t0_cone_receipts WHERE cone_sha256 = ?", (f"{0:064x}",)).fetchone()[0]
    assert "$ref" in raw_stored
    con.close()
    # Transparent dereference returns exact full receipt!
    rec0 = query_cone_receipt(t0_db, f"{0:064x}")
    assert rec0 is not None
    assert rec0["receipt"] == big_receipt

    # Test ASGI POST /api/v1/t0/receipts with shared_receipts + worker key rate-limit tier
    monkeypatch.setenv("GIGALEAN_T3_DB", str(t3_db))
    monkeypatch.setenv("GIGALEAN_T0_RECEIPTS_DB", str(t0_db))
    monkeypatch.setenv("GIGALEAN_T0_WORKER_KEYS", "worker-secret-test-key")
    monkeypatch.setenv("GIGALEAN_T0_VERIFY_SIGNATURES", "0")
    mock_root = tmp_path / "mock_root2"
    (mock_root / "api").mkdir(parents=True)
    (mock_root / "index").mkdir(parents=True)
    (mock_root / "api" / "summary.json").write_text(json.dumps({"lean4_total_files": 10, "repository_count": 1}), encoding="utf-8")
    (mock_root / "api" / "domains.json").write_text(json.dumps({"domains": []}), encoding="utf-8")
    (mock_root / "api" / "repos.json").write_text(json.dumps({"repositories": []}), encoding="utf-8")
    (mock_root / "index" / "manifest.json").write_text(json.dumps({"repositories": [], "domains": {}}), encoding="utf-8")
    (mock_root / "index" / "domains.json").write_text(json.dumps({"domains": []}), encoding="utf-8")
    app = create_asgi_app(mock_root)

    payload_bytes = json.dumps(
        {
            "shared_receipts": {"b" * 64: big_receipt},
            "receipts": [
                {
                    "cone_sha256": f"{i + 50:064x}",
                    "source_sha256": f"{i + 2000:064x}",
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "receipt_blake3": "b" * 64,
                }
                for i in range(5)
            ],
        }
    ).encode("utf-8")

    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": payload_bytes, "more_body": False}

    async def send(msg):
        sent.append(msg)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/t0/receipts",
        "query_string": b"",
        "headers": [
            (b"content-type", b"application/json"),
            (b"x-gigalean-key", b"worker-secret-test-key"),
        ],
    }
    asyncio.run(app(scope, receive, send))
    start_msg = next(m for m in sent if m["type"] == "http.response.start")
    assert start_msg["status"] == 200
    hdrs = {k.lower(): v.decode("ascii") for k, v in start_msg["headers"]}
    assert hdrs.get(b"x-ratelimit-tier") == "api_key"
    body = json.loads(b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body").decode("utf-8"))
    assert body["ok"] is True
    assert body["accepted"] == 5
    assert body["rejected"] == 0
    rec50 = query_cone_receipt(t0_db, f"{50:064x}")
    assert rec50 is not None
    assert rec50["receipt"] == big_receipt

    # Test _push_receipts_remote chunking & shared_receipts deduplication
    import scripts.run_t0_corpus_worker as worker_mod

    captured_payloads: list[dict] = []

    class _FakeResp:
        def __init__(self, n: int) -> None:
            self._n = n

        def read(self) -> bytes:
            return json.dumps({"ok": True, "accepted": self._n, "rejected": 0}).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def _fake_urlopen(req, timeout=60):
        doc = json.loads(req.data.decode("utf-8"))
        captured_payloads.append(doc)
        return _FakeResp(len(doc["receipts"]))

    monkeypatch.setattr(worker_mod.urllib.request, "urlopen", _fake_urlopen)
    push_res = worker_mod._push_receipts_remote(
        "http://10.150.0.2:8421",
        api_key="k",
        receipts=rows,
        chunk_size=4,
    )
    assert push_res == {"ok": True, "accepted": 10, "rejected": 0, "chunks": 3}
    assert len(captured_payloads) == 3
    for p in captured_payloads:
        assert list(p["shared_receipts"].keys()) == ["b" * 64]
        assert all("receipt" not in item for item in p["receipts"])


def test_auto_scale_launch_skips_coverage_endpoint_and_uses_60s_timeout(
    monkeypatch, capsys
) -> None:
    """`launch --auto-scale` must only fetch `/api/v1/t0/queue` (never `/api/v1/t0/coverage`) with >=60s timeout."""
    seen_urls: list[str] = []
    seen_timeouts: list[float] = []

    class _FakeResp:
        def __init__(self, doc: dict) -> None:
            self._raw = json.dumps(doc).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def _fake_urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        seen_urls.append(url)
        seen_timeouts.append(float(timeout or 0.0))
        assert "/api/v1/t0/coverage" not in url, f"launch --auto-scale must not fetch /api/v1/t0/coverage: {url}"
        return _FakeResp(
            {
                "count": 1,
                "queue": [
                    {
                        "repo": "org/a",
                        "project_root": "",
                        "pool_key": "leanprover/lean4:v4.37.1|rev1",
                        "lean_toolchain": "leanprover/lean4:v4.37.1",
                        "mathlib_rev": "rev1",
                        "unverified_files": 5000,
                        "unverified_unique_cones": 5000,
                    }
                ],
            }
        )

    monkeypatch.delenv("GIGALEAN_FLEET_HTTP_TIMEOUT_S", raising=False)
    monkeypatch.setattr(spot_fleet.urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setattr(spot_fleet, "_list_active_spot_vms", lambda *_a, **_kw: ([], None))

    rc = spot_fleet.main(
        [
            "launch",
            "--auto-scale",
            "--dry-run",
            "--max-vms",
            "4",
            "--project",
            "demo-proj",
            "--api-url",
            "https://api.gigalean.org",
            "--turbo-lean-gcs",
            "gs://demo-bucket/bin/turbo-lean",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] is True
    assert out["vm_count"] == 1
    assert len(seen_urls) == 1
    assert "/api/v1/t0/queue?" in seen_urls[0]
    assert seen_timeouts[0] >= 60.0


def test_t0_coverage_ttl_cache_and_invalidation_on_receipt_push(tmp_path: Path, monkeypatch) -> None:
    """`/api/v1/t0/coverage` serves cached responses within TTL and invalidates on `POST /api/v1/t0/receipts`."""
    import gigalean.asgi_app as asgi_mod

    t3_db = tmp_path / "gigalean_t3_audit.db"
    t0_db = tmp_path / "gigalean_t0_receipts.db"
    init_t3_audit_db(t3_db)
    init_t0_receipts_db(t0_db)

    rdir = tmp_path / "repo_cov"
    rdir.mkdir()
    (rdir / "lean-toolchain").write_text("leanprover/lean4:v4.37.1\n", encoding="utf-8")
    (rdir / "lakefile.toml").write_text('name = "cov"\n[[lean_lib]]\nname = "Cov"\n', encoding="utf-8")
    (rdir / "Cov.lean").write_text("theorem cov_ok : 1 = 1 := rfl\n", encoding="utf-8")
    rep = audit_repo_directory(rdir, full_name="demo/cov", head_sha="c" * 40)
    upsert_repo_t3_audit(t3_db, rep)

    monkeypatch.setenv("GIGALEAN_T3_DB", str(t3_db))
    monkeypatch.setenv("GIGALEAN_T0_RECEIPTS_DB", str(t0_db))
    monkeypatch.setenv("GIGALEAN_T0_WORKER_KEYS", "cache-test-key")
    monkeypatch.setenv("GIGALEAN_T0_VERIFY_SIGNATURES", "0")
    monkeypatch.setenv("GIGALEAN_T0_COVERAGE_CACHE_TTL_SEC", "60")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")

    calls = 0
    orig_query = asgi_mod.query_t0_coverage

    def _counting_query(*a, **kw):
        nonlocal calls
        calls += 1
        return orig_query(*a, **kw)

    monkeypatch.setattr(asgi_mod, "query_t0_coverage", _counting_query)
    app = create_asgi_app(REPO_ROOT)

    st1, d1 = _run_asgi_get(app, "/api/v1/t0/coverage")
    st2, d2 = _run_asgi_get(app, "/api/v1/t0/coverage")
    assert st1 == 200 and st2 == 200
    assert d1["t0_verified_files"] == 0
    assert d2["t0_verified_files"] == 0
    assert calls == 1, f"expected 1 query_t0_coverage call across 2 cached GETs, got {calls}"

    # Push a valid verified receipt -> must invalidate TTL cache immediately!
    cone_hash = rep["files"][0]["cone_sha256"]
    src_hash = rep["files"][0]["source_sha256"]
    payload_bytes = json.dumps(
        {
            "receipts": [
                {
                    "cone_sha256": cone_hash,
                    "source_sha256": src_hash,
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "allowed_axioms": ["propext", "Classical.choice", "Quot.sound"],
                    "receipt": {
                        "receipt_blake3": "d" * 64,
                        "ed25519_pubkey": "p" * 64,
                        "ed25519_signature": "s" * 128,
                        "forbidden_constructs_found": 0,
                        "lean_toolchain": "leanprover/lean4:v4.37.1",
                        "allowed_axioms": ["propext", "Classical.choice", "Quot.sound"],
                        "per_file_interfaces": {"Cov.lean": "a" * 64},
                    },
                    "provenance": {"repo": "demo/cov", "path": "Cov.lean", "head_sha": "c" * 40},
                }
            ]
        }
    ).encode("utf-8")

    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": payload_bytes, "more_body": False}

    async def send(msg):
        sent.append(msg)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/t0/receipts",
        "query_string": b"",
        "headers": [
            (b"content-type", b"application/json"),
            (b"x-gigalean-key", b"cache-test-key"),
        ],
    }
    asyncio.run(app(scope, receive, send))
    st_post = next(m["status"] for m in sent if m["type"] == "http.response.start")
    assert st_post == 200
    post_body = json.loads(b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body").decode("utf-8"))
    assert post_body["ok"] is True
    assert post_body["accepted"] == 1
    assert post_body["rejected"] == 0

    st3, d3 = _run_asgi_get(app, "/api/v1/t0/coverage")
    assert st3 == 200
    assert d3["t0_verified_files"] == 1
    assert d3["t0_fully_verified_repos"] == 1
    assert d3["unique_eligible_cones"] == 1
    assert calls == 2


def test_t2d_zero_local_ssd_and_lease_wave_fanout_metadata() -> None:
    # t2d-standard-60 has no local SSD support -> must omit --local-ssd and bump boot disk >= 300GB
    cmd_t2d = spot_fleet.build_spot_create_command(
        instance_name="gigalean-t0-spot-t2d-s00",
        project="yoloneer",
        zone="us-west1-a",
        machine_type="t2d-standard-60",
        network="default",
        startup_script_path=spot_fleet.DEFAULT_STARTUP_SCRIPT,
        fleet_id="t2d",
        shard_index=0,
        shard_count=1,
        api_url="https://api.gigalean.org",
        secret_name="gigalean-t0-worker-key",
        git_ref="main",
        use_claim_leases=True,
        lease_sec=5400,
    )
    assert "--local-ssd=interface=NVME" not in cmd_t2d
    assert "--boot-disk-size=300GB" in cmd_t2d
    meta_t2d = next(a for a in cmd_t2d if a.startswith("--metadata="))
    assert "GIGALEAN_USE_CLAIM_LEASES=1" in meta_t2d
    assert "GIGALEAN_LEASE_SEC=5400" in meta_t2d

    # CLI dry-run for --wave-fanout with --only-repo across 4 VMs
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "gcp_t0_spot_fleet.py"),
            "launch",
            "--dry-run",
            "--count",
            "4",
            "--machine-type",
            "c2-standard-60",
            "--only-repo",
            "AxiomMath/CFSG",
            "--only-project-root",
            ".",
            "--wave-fanout",
            "--turbo-lean-gcs",
            "gs://gigalean-artifacts/bin/turbo-lean",
            "--pool-gcs-uri",
            "gs://yoloneer-gigalean-t0-pools",
            "--project-cache-gcs",
            "gs://yoloneer-gigalean-t0-pools/waves",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert len(out["instances"]) == 4
    for i, inst in enumerate(out["instances"]):
        meta = next(a for a in inst["command"] if a.startswith("--metadata="))
        assert "GIGALEAN_SHARD_INDEX=0" in meta
        assert "GIGALEAN_SHARD_COUNT=1" in meta
        assert f"GIGALEAN_MODULE_SHARD_INDEX={i}" in meta
        assert "GIGALEAN_MODULE_SHARD_COUNT=4" in meta
        assert "GIGALEAN_ONLY_REPO=AxiomMath/CFSG" in meta
        assert "GIGALEAN_ONLY_PROJECT_ROOT=." in meta
        assert "GIGALEAN_PROJECT_CACHE_GCS=gs://yoloneer-gigalean-t0-pools/waves" in meta
        assert "GIGALEAN_USE_CLAIM_LEASES=1" not in meta
        assert inst["command"].count("--local-ssd=interface=NVME") == 8

