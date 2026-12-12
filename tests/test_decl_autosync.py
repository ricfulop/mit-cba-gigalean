"""Tests for incremental declaration ordering and DeclAutoSyncManager single-leader behavior."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from gigalean.asgi_app import DeclAutoSyncManager
from scripts.build_decl_index import order_incremental_targets


def test_order_incremental_targets_prioritizes_brand_new_before_updated():
    repo_map = {
        "org/new-big": {"formal_files": 500, "head_sha": "aaa"},
        "org/new-small": {"formal_files": 10, "head_sha": "bbb"},
        "org/upd-small": {"formal_files": 5, "head_sha": "newsha1"},
        "org/upd-big": {"formal_files": 1000, "head_sha": "newsha2"},
        "org/clean": {"formal_files": 20, "head_sha": "same"},
    }
    indexed_shas = {
        "org/upd-small": "oldsha1",
        "org/upd-big": "oldsha2",
        "org/clean": "same",
    }
    targets = list(repo_map.keys())
    todo, skipped, n_new, n_upd = order_incremental_targets(targets, repo_map, indexed_shas)
    assert skipped == 1
    assert n_new == 2
    assert n_upd == 2
    # Brand-new repos come first (smallest -> largest), then SHA-updated repos (smallest -> largest)
    assert todo == ["org/new-small", "org/new-big", "org/upd-small", "org/upd-big"]


def test_decl_autosync_manager_single_leader_and_clean_stop(tmp_path: Path, monkeypatch: Any):
    # Create a tiny dummy build_decl_index.py script that sleeps briefly and logs
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir(parents=True)
    (scripts_dir / "build_decl_index.py").write_text(
        "import sys, time\nprint('dummy sync started', flush=True)\ntime.sleep(0.3)\nprint('dummy sync done', flush=True)\n",
        encoding="utf-8",
    )
    db_path = tmp_path / "data" / "gigalean_decls.db"

    # Disabled by default
    monkeypatch.delenv("GIGALEAN_AUTO_SYNC_DECLS", raising=False)
    mgr_off = DeclAutoSyncManager(tmp_path, db_path)
    assert mgr_off.enabled is False
    assert mgr_off.start() is False

    # Enabled: only one of two concurrent managers acquires the flock leader lock
    monkeypatch.setenv("GIGALEAN_AUTO_SYNC_DECLS", "1")
    monkeypatch.setenv("GIGALEAN_AUTO_SYNC_STARTUP_DELAY_SEC", "0")
    monkeypatch.setenv("GIGALEAN_AUTO_SYNC_WORKERS", "2")
    mgr1 = DeclAutoSyncManager(tmp_path, db_path)
    mgr2 = DeclAutoSyncManager(tmp_path, db_path)
    try:
        assert mgr1.start() is True
        assert mgr2.start() is False  # second uvicorn worker yields to leader

        # Wait briefly for dummy script to complete
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            st = mgr2.status()
            if st.get("finished_at_utc"):
                break
            time.sleep(0.05)

        st = mgr2.status()
        assert st["enabled"] is True
        assert st["running"] is False
        assert st["exit_code"] == 0
        assert any("dummy sync done" in ln for ln in st["log_tail"])
    finally:
        mgr1.stop()
        mgr2.stop()


def test_sync_io_group_targets_only_child_and_data_device(tmp_path):
    import os
    from scripts.build_decl_index import _limit_sync_io

    db = tmp_path / "decls.db"
    _limit_sync_io(db, 20, controller=tmp_path)
    group = tmp_path / "gigalean-sync"
    device = tmp_path.stat().st_dev
    for direction in ("read", "write"):
        assert (group / f"blkio.throttle.{direction}_bps_device").read_text() == (
            f"{os.major(device)}:{os.minor(device)} 20971520"
        )
    assert (group / "cgroup.procs").read_text() == str(os.getpid())
