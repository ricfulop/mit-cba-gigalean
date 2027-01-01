"""Tests for chunked Lane 2 verification, giant-project queue tiering, Lane 0-2 filters, and Spot zone fallback."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.analytics import record_search_hits
from gigalean.asgi_app import create_asgi_app
from gigalean.t0_corpus import (
    init_t0_receipts_db,
    query_cone_receipt,
    select_unverified_t0_work_queue,
    verify_lake_project_t0,
)
from gigalean.t3_audit import audit_repo_directory, init_t3_audit_db, upsert_repo_t3_audit
import scripts.gcp_t0_spot_fleet as spot_fleet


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


def _make_repo(base: Path, name: str, file_count: int, *, toolchain: str = "leanprover/lean4:v4.36.0") -> Path:
    rdir = base / name
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "lean-toolchain").write_text(f"{toolchain}\n", encoding="utf-8")
    (rdir / "lakefile.toml").write_text('name = "pkg"\n[[lean_lib]]\nname = "Pkg"\n', encoding="utf-8")
    (rdir / "Pkg").mkdir(exist_ok=True)
    for i in range(file_count):
        (rdir / "Pkg" / f"F{i:03d}.lean").write_text(f"theorem thm_{name}_{i} : {i} = {i} := rfl\n", encoding="utf-8")
    return rdir


def test_queue_giant_project_tiering_and_max_lane_and_max_files_filters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    t3_db = tmp_path / "gigalean_t3_audit.db"
    t0_db = tmp_path / "gigalean_t0_receipts.db"
    analytics_db = tmp_path / "analytics.db"
    init_t3_audit_db(t3_db)
    init_t0_receipts_db(t0_db)

    # Set giant threshold low (5 files) for fast deterministic testing
    monkeypatch.setenv("GIGALEAN_T0_GIANT_PROJECT_THRESHOLD", "5")

    repos_spec = [
        ("org/hot_small", 2, "community", 0),
        ("org/hot_giant", 8, "community", 0),
        ("org/core_small", 3, "verified_core", 1),
        ("org/comm_small", 4, "community", 0),
        ("org/comm_large", 105, "community", 0),
    ]
    repos_json_entries = []
    for full_name, nfiles, trust, papers in repos_spec:
        rdir = _make_repo(tmp_path / "repos", full_name.replace("/", "_"), nfiles)
        rep = audit_repo_directory(rdir, full_name=full_name, head_sha=f"sha_{full_name.split('/')[1]}")
        upsert_repo_t3_audit(t3_db, rep)
        repos_json_entries.append({"full_name": full_name, "trust_level": trust, "paper_count": papers})

    # Make hot_giant have MORE search hits than hot_small — yet hot_small MUST still rank first in Lane 0!
    record_search_hits(analytics_db, [("org/hot_giant", "Pkg/F000.lean")] * 10)
    record_search_hits(analytics_db, [("org/hot_small", "Pkg/F000.lean")] * 2)

    mock_root = tmp_path / "mock_root"
    (mock_root / "api").mkdir(parents=True)
    (mock_root / "index").mkdir(parents=True)
    repos_json = mock_root / "api" / "repos.json"
    repos_json.write_text(json.dumps({"repositories": repos_json_entries}), encoding="utf-8")

    q_all = select_unverified_t0_work_queue(
        t3_db,
        t0_db,
        analytics_db_path=analytics_db,
        repos_json_path=repos_json,
    )
    order = [x["repo"] for x in q_all]
    assert order == [
        "org/hot_small",   # Lane 0, non-giant
        "org/hot_giant",   # Lane 0, giant (>5 files)
        "org/core_small",  # Lane 1
        "org/comm_small",  # Lane 2 (<=100 files)
        "org/comm_large",  # Lane 3 (>100 files)
    ]

    # Filter max_priority_lane=2 excludes Lane 3 cleanly
    q_l02 = select_unverified_t0_work_queue(
        t3_db,
        t0_db,
        analytics_db_path=analytics_db,
        repos_json_path=repos_json,
        max_priority_lane=2,
    )
    assert [x["repo"] for x in q_l02] == ["org/hot_small", "org/hot_giant", "org/core_small", "org/comm_small"]

    # Filter max_project_files=5 excludes both giant projects (hot_giant=8, comm_large=105)
    q_small = select_unverified_t0_work_queue(
        t3_db,
        t0_db,
        analytics_db_path=analytics_db,
        repos_json_path=repos_json,
        max_priority_lane=2,
        max_project_files=5,
    )
    assert [x["repo"] for x in q_small] == ["org/hot_small", "org/core_small", "org/comm_small"]

    # Verify ASGI /api/v1/t0/queue exposes max_priority_lane & max_project_files
    monkeypatch.setenv("GIGALEAN_T3_DB", str(t3_db))
    monkeypatch.setenv("GIGALEAN_T0_RECEIPTS_DB", str(t0_db))
    monkeypatch.setenv("GIGALEAN_ANALYTICS_DB", str(analytics_db))
    (mock_root / "api" / "summary.json").write_text(json.dumps({"lean4_total_files": 122, "repository_count": 5}), encoding="utf-8")
    (mock_root / "api" / "domains.json").write_text(json.dumps({"domains": []}), encoding="utf-8")
    (mock_root / "index" / "manifest.json").write_text(json.dumps({"repositories": [], "domains": {}}), encoding="utf-8")
    (mock_root / "index" / "domains.json").write_text(json.dumps({"domains": []}), encoding="utf-8")
    app = create_asgi_app(mock_root)
    st, body = _run_asgi_get(app, "/api/v1/t0/queue", "max_priority_lane=2&max_project_files=5")
    assert st == 200
    assert body["max_priority_lane"] == 2
    assert body["max_project_files"] == 5
    assert [x["repo"] for x in body["queue"]] == ["org/hot_small", "org/core_small", "org/comm_small"]


def test_lane2_chunked_topological_build_partial_timeout_avoids_unattempted_flood(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Build a synthetic Mathlib-tagged project with 9 modules across 3 topological depths (0, 1, 2)
    rdir = tmp_path / "giant_repo"
    (rdir / "Pkg").mkdir(parents=True)
    (rdir / "lean-toolchain").write_text("leanprover/lean4:v4.36.0\n", encoding="utf-8")
    (rdir / "lakefile.toml").write_text('name = "pkg"\n[[lean_lib]]\nname = "Pkg"\n', encoding="utf-8")
    (rdir / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packages": [
                    {
                        "type": "git",
                        "name": "mathlib",
                        "url": "https://github.com/leanprover-community/mathlib4",
                        "rev": "fc4f59e577fe0000000000000000000000000000",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    # 3 depth-0 leaves, 3 depth-1 mids, 3 depth-2 tops
    for i in range(3):
        (rdir / "Pkg" / f"D0_{i}.lean").write_text(f"theorem d0_{i} : True := trivial\n", encoding="utf-8")
    for i in range(3):
        (rdir / "Pkg" / f"D1_{i}.lean").write_text(
            f"import Pkg.D0_{i}\ntheorem d1_{i} : True := d0_{i}\n", encoding="utf-8"
        )
    for i in range(3):
        (rdir / "Pkg" / f"D2_{i}.lean").write_text(
            f"import Pkg.D1_{i}\ntheorem d2_{i} : True := d1_{i}\n", encoding="utf-8"
        )

    t0_db = tmp_path / "t0.db"
    state_dir = tmp_path / "state"
    init_t0_receipts_db(t0_db)

    build_batches: list[list[str]] = []
    audit_batches: list[list[str]] = []

    def fake_bwrap(cmd, *, proj_dir, **kwargs):
        if cmd[:2] == ["lake", "build"]:
            mods = [a for a in cmd[2:] if not a.startswith("-")]
            build_batches.append(mods)
            # Chunk 1 & 2 succeed (write fake .oleans); chunk 3 times out!
            if len(build_batches) == 3:
                raise subprocess.TimeoutExpired(cmd, 30.0)
            for m in mods:
                rel = Path(*m.split(".")).with_suffix(".olean")
                out_p = Path(proj_dir) / ".lake" / "build" / "lib" / "lean" / rel
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_bytes(f"OLEAN:{m}".encode("utf-8"))
            return subprocess.CompletedProcess(cmd, 0, "built ok", "")
        if cmd[:4] == ["lake", "env", "lean", "--run"]:
            mods = cmd[5:]
            audit_batches.append(mods)
            lines = [f"OK|{m}|decls=1|axioms=propext|unsafe=|imports=" for m in mods]
            return subprocess.CompletedProcess(cmd, 0, "\n".join(lines) + "\n", "")
        raise AssertionError(f"unexpected bwrap cmd: {cmd}")

    monkeypatch.setattr("gigalean.t0_corpus._run_offline_bwrap_command", fake_bwrap)
    monkeypatch.setattr("gigalean.t0_corpus.discover_installed_toolchains", lambda: ["leanprover/lean4:v4.36.0"])
    monkeypatch.setattr("gigalean.t0_corpus.verify_receipt_signature_cli", lambda rcpt, expected_pubkey=None: (True, ""))
    monkeypatch.setattr("gigalean.t0_corpus.DEFAULT_LANE2_AUDIT_CHUNK_SIZE", 2)

    rep = audit_repo_directory(rdir, full_name="org/giant_repo", head_sha="deadbeef")
    res = verify_lake_project_t0(
        rdir,
        full_name="org/giant_repo",
        head_sha="deadbeef",
        t0_db_path=t0_db,
        state_dir=state_dir,
        audit_report=rep,
        timeout_s=120.0,
        fetch_mathlib_cache=False,
        use_header_snapshots=False,
        build_chunk_size=2,  # 9 modules -> 5 chunks of 2 (chunk 3 times out, leaving chunks 4 & 5 unattempted!)
    )

    assert res["status"] == "t0_verified"
    assert res["files_verified"] == 4  # chunks 1 & 2 (2 + 2 = 4 modules)
    # Chunk 1 & 2 must be depth-0 leaves first, followed by depth-1 (topological order!)
    assert build_batches[0] == ["Pkg.D0_0", "Pkg.D0_1"]
    assert build_batches[1] == ["Pkg.D0_2", "Pkg.D1_0"]
    assert build_batches[2] == ["Pkg.D1_1", "Pkg.D1_2"]
    # Chunk 3 (2 modules) timed out, while chunks 4 & 5 (3 modules: D2_0, D2_1, D2_2) were UNATTEMPTED
    # so only the 2 attempted timed-out modules get failure rows (NOT the 3 unattempted modules!)
    assert res["files_failed"] == 2
    assert len(audit_batches) == 2
    assert [len(b) for b in audit_batches] == [2, 2]

    # Verify verified cones persisted in SQLite, while unattempted D2_0 was NOT polluted with t0_timeout
    by_mod = {f["module_name"]: f["cone_sha256"] for f in rep["files"]}
    r_d0 = query_cone_receipt(t0_db, by_mod["Pkg.D0_0"])
    assert r_d0 is not None and r_d0["status"] == "t0_verified"
    r_d2 = query_cone_receipt(t0_db, by_mod["Pkg.D2_0"])
    assert r_d2 is None


def test_spot_fleet_zone_fallback_and_lane_metadata() -> None:
    cmd = spot_fleet.build_spot_create_command(
        instance_name="gigalean-t0-spot-test-s00",
        project="yoloneer",
        zone="us-east4-a",
        machine_type="n2d-standard-64",
        network="default",
        startup_script_path=spot_fleet.DEFAULT_STARTUP_SCRIPT,
        fleet_id="test",
        shard_index=0,
        shard_count=8,
        api_url="https://api.gigalean.org",
        secret_name="gigalean-t0-worker-key",
        git_ref="main",
        turbo_lean_gcs="gs://yoloneer-gigalean-t0/bin/turbo-lean",
        pool_gcs_uri="gs://yoloneer-gigalean-t0-pools",
        max_priority_lane=2,
        max_project_files=2000,
    )
    meta_arg = next(a for a in cmd if a.startswith("--metadata="))
    assert "GIGALEAN_MAX_PRIORITY_LANE=2" in meta_arg
    assert "GIGALEAN_MAX_PROJECT_FILES=2000" in meta_arg

    calls: list[str] = []

    def fake_runner(c, **kwargs):
        z = next(a.split("=", 1)[1] for a in c if a.startswith("--zone="))
        calls.append(z)
        if z == "us-east4-a":
            return subprocess.CompletedProcess(c, 1, "", "ERROR: ZONE_RESOURCE_POOL_EXHAUSTED in us-east4-a")
        return subprocess.CompletedProcess(c, 0, "created", "")

    launched, errors = spot_fleet.launch_spot_commands_with_zone_fallback(
        [{"instance_name": "vm-0", "zone": "us-east4-a", "shard_index": 0, "command": cmd}],
        zones=["us-east4-a", "us-east1-b", "us-central1-a"],
        env={},
        runner=fake_runner,
    )
    assert errors == []
    assert len(launched) == 1
    assert launched[0]["zone"] == "us-east1-b"
    assert launched[0]["fallback_from_zone"] == "us-east4-a"
    assert calls == ["us-east4-a", "us-east1-b"]

    # Non-capacity errors must NOT retry across every zone
    calls.clear()

    def fake_perm_err(c, **kwargs):
        z = next(a.split("=", 1)[1] for a in c if a.startswith("--zone="))
        calls.append(z)
        return subprocess.CompletedProcess(c, 1, "", "ERROR: PERMISSION_DENIED")

    launched2, errors2 = spot_fleet.launch_spot_commands_with_zone_fallback(
        [{"instance_name": "vm-1", "zone": "us-east4-a", "shard_index": 1, "command": cmd}],
        zones=["us-east4-a", "us-east1-b", "us-central1-a"],
        env={},
        runner=fake_perm_err,
    )
    assert launched2 == []
    assert len(errors2) == 1
    assert calls == ["us-east4-a"]

    startup_txt = (REPO_ROOT / "deploy" / "gcp-spot" / "worker_startup.sh").read_text(encoding="utf-8")
    assert "GIGALEAN_MAX_PRIORITY_LANE" in startup_txt
    assert "GIGALEAN_MAX_PROJECT_FILES" in startup_txt
    assert "--max-priority-lane" in startup_txt
    assert "--max-project-files" in startup_txt
