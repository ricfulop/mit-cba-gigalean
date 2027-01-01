"""Unit tests for PR #52: streaming incremental chunk verification, Wave 2 min_project_files, and manifest-less GCS pool restore."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import threading
from typing import Any

import pytest

from gigalean.t0_corpus import (
    init_t0_receipts_db,
    query_cone_receipt,
    select_unverified_t0_work_queue,
    verify_lake_project_t0,
)
from gigalean.t0_pools import find_or_restore_gcs_pool_for_toolchain
from gigalean.t3_audit import init_t3_audit_db, upsert_repo_t3_audit
import scripts.gcp_t0_spot_fleet as fleet


def _make_mock_project(tmp_path: Path, mod_names: list[str], imports_map: dict[str, list[str]] | None = None) -> tuple[Path, dict[str, Any]]:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "lean-toolchain").write_text("leanprover/lean4:v4.36.0\n", encoding="utf-8")
    (repo_dir / "lakefile.toml").write_text('name = "Demo"\n[[lean_lib]]\nname = "Demo"\n', encoding="utf-8")
    files = []
    for i, mn in enumerate(mod_names):
        rel = mn.replace(".", "/") + ".lean"
        fpath = repo_dir / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(f"theorem t{i} : True := trivial\n", encoding="utf-8")
        files.append(
            {
                "path": rel,
                "project_root": "",
                "module_name": mn,
                "t0_eligible": True,
                "cone_sha256": f"cone_{i:04d}_{mn.lower().replace('.', '_')}",
                "source_sha256": f"src_{i:04d}_{mn.lower().replace('.', '_')}",
                "cone_depth": i,
                "imports": list((imports_map or {}).get(mn, [])),
            }
        )
    report = {
        "head_sha": "deadbeef1234",
        "projects": [
            {
                "project_root": "",
                "lakefile_path": "lakefile.toml",
                "lean_toolchain": "leanprover/lean4:v4.36.0",
                "mathlib_rev": None,
                "manifest_deps_hash": "abc",
                "lakefile_alert": False,
                "lib_roots": ["Demo"],
            }
        ],
        "files": files,
    }
    return repo_dir, report


def test_streaming_chunk_receipts_and_stop_event(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mods = ["Demo.A", "Demo.B", "Demo.C", "Demo.D", "Demo.E"]
    repo_dir, report = _make_mock_project(
        tmp_path,
        mods,
        imports_map={"Demo.B": ["Demo.A"], "Demo.C": ["Demo.B"], "Demo.D": ["Demo.C"], "Demo.E": ["Demo.D"]},
    )
    t0_db = tmp_path / "t0.db"
    state_dir = tmp_path / "state"
    init_t0_receipts_db(t0_db)

    monkeypatch.setattr("gigalean.t0_corpus.discover_installed_toolchains", lambda: ["leanprover/lean4:v4.36.0"])
    monkeypatch.setattr("gigalean.t0_corpus.find_turbo_lean_binary", lambda: None)
    monkeypatch.setattr("gigalean.t0_corpus._has_bwrap", lambda: False)
    monkeypatch.setattr("gigalean.t0_corpus.verify_receipt_signature_cli", lambda rcpt, expected_pubkey=None: (True, ""))

    stop_ev = threading.Event()
    streamed_batches: list[list[str]] = []

    def _on_chunk(rows: list[dict[str, Any]]) -> None:
        streamed_batches.append([str(r["cone_sha256"]) for r in rows])

    build_calls = 0

    def _fake_bwrap(cmd: list[str], *, proj_dir: Path, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonlocal build_calls
        if cmd[:2] == ["lake", "build"]:
            build_calls += 1
            for arg in cmd[2:]:
                if arg.startswith("-"):
                    continue
                ol = proj_dir / ".lake" / "build" / "lib" / "lean" / (arg.replace(".", "/") + ".olean")
                ol.parent.mkdir(parents=True, exist_ok=True)
                ol.write_bytes(f"olean:{arg}".encode("utf-8"))
            # Simulate Spot preemption SIGTERM arriving right after chunk 2 (Demo.C + Demo.D) finishes building,
            # before chunk 3 (Demo.E) begins; async streaming flush must still persist chunk 2 cleanly.
            if build_calls >= 2:
                stop_ev.set()
            return subprocess.CompletedProcess(cmd, 0, stdout="built", stderr="")
        if cmd[:3] == ["lake", "env", "lean"]:
            lines = []
            for mod in cmd[5:]:
                imps = {
                    "Demo.A": "",
                    "Demo.B": "Demo.A",
                    "Demo.C": "Demo.B",
                    "Demo.D": "Demo.C",
                    "Demo.E": "Demo.D",
                }.get(mod, "")
                lines.append(f"OK|{mod}|decls=1|axioms=propext,Quot.sound|unsafe=|imports={imps}")
            return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(lines) + "\n", stderr="")
        raise AssertionError(f"unexpected cmd: {cmd}")

    monkeypatch.setattr("gigalean.t0_corpus._run_offline_bwrap_command", _fake_bwrap)

    res = verify_lake_project_t0(
        repo_dir,
        full_name="org/giant-demo",
        t0_db_path=t0_db,
        state_dir=state_dir,
        audit_report=report,
        require_sandbox=False,
        build_chunk_size=2,
        on_chunk_receipts=_on_chunk,
        stop_event=stop_ev,
    )

    assert res["status"] == "t0_verified"
    # Stopped cleanly after chunk 2 (Demo.A, Demo.B) + (Demo.C, Demo.D); Demo.E never built due to stop_event
    assert len(streamed_batches) == 2
    assert res["files_verified"] == 4
    assert sorted(c for b in streamed_batches for c in b) == [
        "cone_0000_demo_a",
        "cone_0001_demo_b",
        "cone_0002_demo_c",
        "cone_0003_demo_d",
    ]
    # All 4 streamed cones were persisted in SQLite immediately
    for ch in ("cone_0000_demo_a", "cone_0001_demo_b", "cone_0002_demo_c", "cone_0003_demo_d"):
        rec = query_cone_receipt(t0_db, ch)
        assert rec is not None and rec["verified"] is True
    assert query_cone_receipt(t0_db, "cone_0004_demo_e") is None


def test_streaming_rejects_local_import_of_rejected_prev_chunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mods = ["Demo.Bad", "Demo.Good", "Demo.UsesBad"]
    repo_dir, report = _make_mock_project(
        tmp_path,
        mods,
        imports_map={"Demo.UsesBad": ["Demo.Bad"]},
    )
    t0_db = tmp_path / "t0.db"
    state_dir = tmp_path / "state"
    init_t0_receipts_db(t0_db)

    monkeypatch.setattr("gigalean.t0_corpus.discover_installed_toolchains", lambda: ["leanprover/lean4:v4.36.0"])
    monkeypatch.setattr("gigalean.t0_corpus.find_turbo_lean_binary", lambda: None)
    monkeypatch.setattr("gigalean.t0_corpus._has_bwrap", lambda: False)
    monkeypatch.setattr("gigalean.t0_corpus.verify_receipt_signature_cli", lambda rcpt, expected_pubkey=None: (True, ""))

    streamed: list[str] = []

    def _fake_bwrap(cmd: list[str], *, proj_dir: Path, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["lake", "build"]:
            for arg in cmd[2:]:
                if arg.startswith("-"):
                    continue
                ol = proj_dir / ".lake" / "build" / "lib" / "lean" / (arg.replace(".", "/") + ".olean")
                ol.parent.mkdir(parents=True, exist_ok=True)
                ol.write_bytes(b"olean")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["lake", "env", "lean"]:
            lines = []
            for mod in cmd[5:]:
                if mod == "Demo.Bad":
                    lines.append("OK|Demo.Bad|decls=1|axioms=sorryAx|unsafe=|imports=")
                elif mod == "Demo.UsesBad":
                    lines.append("OK|Demo.UsesBad|decls=1|axioms=propext|unsafe=|imports=Demo.Bad")
                else:
                    lines.append(f"OK|{mod}|decls=1|axioms=propext|unsafe=|imports=")
            return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(lines) + "\n", stderr="")
        raise AssertionError(cmd)

    monkeypatch.setattr("gigalean.t0_corpus._run_offline_bwrap_command", _fake_bwrap)

    res = verify_lake_project_t0(
        repo_dir,
        full_name="org/bad-import-demo",
        t0_db_path=t0_db,
        state_dir=state_dir,
        audit_report=report,
        require_sandbox=False,
        build_chunk_size=2,
        on_chunk_receipts=lambda rows: streamed.extend(str(r["cone_sha256"]) for r in rows),
    )

    assert res["status"] == "t0_verified"
    assert res["files_verified"] == 1
    assert res["files_rejected"] == 2
    assert streamed == ["cone_0001_demo_good"]


def test_select_queue_min_and_max_project_files(tmp_path: Path) -> None:
    t3_db = tmp_path / "t3.db"
    t0_db = tmp_path / "t0.db"
    init_t3_audit_db(t3_db)
    init_t0_receipts_db(t0_db)

    conn = sqlite3.connect(str(t3_db))
    try:
        for repo, cnt in (("org/small", 50), ("org/med", 1500), ("org/giant", 25000)):
            conn.execute(
                """
                INSERT INTO lake_projects (
                    repo, project_root, lakefile_path, lakefile_kind, lean_toolchain, mathlib_rev,
                    batteries_rev, manifest_deps_hash, head_sha, lean_file_count,
                    t0_eligible_files, lakefile_alert
                ) VALUES (?, '', 'lakefile.toml', 'toml', 'leanprover/lean4:v4.36.0', NULL, NULL, 'h', 'sha1', ?, ?, 0)
                """,
                (repo, cnt, cnt),
            )
        conn.commit()
    finally:
        conn.close()

    wave1 = select_unverified_t0_work_queue(t3_db, t0_db, max_project_files=2000)
    assert {x["repo"] for x in wave1} == {"org/small", "org/med"}

    wave2 = select_unverified_t0_work_queue(t3_db, t0_db, min_project_files=2001)
    assert [x["repo"] for x in wave2] == ["org/giant"]

    mid = select_unverified_t0_work_queue(t3_db, t0_db, min_project_files=100, max_project_files=2000)
    assert [x["repo"] for x in mid] == ["org/med"]


def test_find_or_restore_gcs_pool_for_toolchain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t0_db = tmp_path / "t0.db"
    pools_dir = tmp_path / "pools"
    init_t0_receipts_db(t0_db)

    restored_dir = pools_dir / "leanprover_lean4_v4.24.0__f897ebcf72cd__afd48209e4"

    monkeypatch.setattr("gigalean.t0_pools._find_gcs_cli", lambda env: ("gcloud", "/usr/bin/gcloud"))
    monkeypatch.setattr(
        "gigalean.t0_pools._list_gcs_pool_meta_uris",
        lambda base_uri, **kw: [
            f"{base_uri}/v1/linux-x86_64/leanprover_lean4_v4.24.0__f897ebcf72cd__afd48209e4.meta.json"
        ],
    )
    monkeypatch.setattr(
        "gigalean.t0_pools.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps({"mathlib_rev": "f897ebcf72cd1111222233334444555566667777"}),
            stderr="",
        ),
    )

    warm_calls: list[tuple[str, str]] = []

    def _fake_warm(pdir: Path, db: Path, *, lean_toolchain: str, mathlib_rev: str, **kw: Any) -> dict[str, Any]:
        warm_calls.append((lean_toolchain, mathlib_rev))
        (restored_dir / ".lake" / "build").mkdir(parents=True, exist_ok=True)
        return {"ok": True, "pool_dir": str(restored_dir)}

    monkeypatch.setattr("gigalean.t0_pools.warm_mathlib_pool", _fake_warm)

    hit = find_or_restore_gcs_pool_for_toolchain(
        t0_db,
        pools_dir,
        lean_toolchain="leanprover/lean4:v4.24.0",
        gcs_cache_uri="gs://yoloneer-gigalean-t0-pools",
    )
    assert hit is not None
    assert hit[0] == restored_dir
    assert hit[1] == "f897ebcf72cd1111222233334444555566667777"
    assert warm_calls == [("leanprover/lean4:v4.24.0", "f897ebcf72cd1111222233334444555566667777")]


def test_build_spot_create_command_wave2_metadata(tmp_path: Path) -> None:
    startup = tmp_path / "startup.sh"
    startup.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    cmd = fleet.build_spot_create_command(
        instance_name="gigalean-t0-spot-bf9-s00",
        project="yoloneer",
        zone="us-west1-b",
        machine_type="n2-standard-64",
        network="default",
        startup_script_path=startup,
        fleet_id="bf9",
        shard_index=0,
        shard_count=4,
        api_url="https://api.gigalean.org",
        secret_name="gigalean-t0-worker-key",
        git_ref="main",
        min_project_files=2001,
        timeout_s=28800,
        build_chunk_size=256,
        concurrency=1,
    )
    meta_arg = next(a for a in cmd if a.startswith("--metadata="))
    assert "GIGALEAN_MIN_PROJECT_FILES=2001" in meta_arg
    assert "GIGALEAN_TIMEOUT_S=28800" in meta_arg
    assert "GIGALEAN_BUILD_CHUNK_SIZE=256" in meta_arg
    assert "GIGALEAN_CONCURRENCY=1" in meta_arg
    assert cmd.count("--local-ssd=interface=NVME") == 8


def test_symlink_pkg_with_writable_lake_subdir(tmp_path: Path) -> None:
    from gigalean.t0_pools import _symlink_pkg_with_writable_lake

    src = tmp_path / "pkg_cache_oai"
    (src / ".git").mkdir(parents=True)
    (src / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (src / "lean" / "OAI").mkdir(parents=True)
    (src / "lean" / "OAI" / "Main.lean").write_text("theorem x : True := trivial\n", encoding="utf-8")
    (src / "lean" / ".lake").mkdir(parents=True)
    (src / "README.md").write_text("hi\n", encoding="utf-8")

    dst = tmp_path / "proj_pkg_oai"
    _symlink_pkg_with_writable_lake(src, dst, sub_dir="lean")

    assert (dst / ".lake").is_dir() and not (dst / ".lake").is_symlink()
    assert (dst / "lean").is_dir() and not (dst / "lean").is_symlink()
    assert (dst / "lean" / ".lake").is_dir() and not (dst / "lean" / ".lake").is_symlink()
    assert (dst / "lean" / "OAI").is_symlink()
    assert (dst / "README.md").is_symlink()
