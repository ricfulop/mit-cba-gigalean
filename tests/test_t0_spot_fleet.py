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
    assert "--local-ssd=interface=NVME" in cmd_n2d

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
