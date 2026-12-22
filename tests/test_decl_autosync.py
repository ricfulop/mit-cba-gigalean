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


def test_staging_db_isolation_breaks_hardlink_and_publish_moves(tmp_path: Path):
    import os
    import sqlite3
    import time as _time
    from gigalean.loogle_engine import init_incremental_decls_db, upsert_repo_decls
    from gigalean.snapshot import _can_open_immutable, activate_snapshot_symlink
    from scripts.build_decl_index import _ensure_isolated_staging_db, _publish_staging_snapshot
    from scripts.finalize_serving_wal import _detach_aliased_staging

    data_dir = tmp_path / "data"
    snaps = data_dir / "snapshots"
    staging_dir = data_dir / "staging"
    snap1 = snaps / "snap-old-1"
    snap1.mkdir(parents=True)
    staging_dir.mkdir(parents=True)

    # Create a valid SQLite decls DB in snap1 and simulate the legacy hard-link bug.
    snap1_decls = snap1 / "decls.db"
    init_incremental_decls_db(snap1_decls)
    upsert_repo_decls(
        snap1_decls,
        "leanprover/lean4",
        "sha1",
        1,
        [{"n": "Nat.add_comm", "k": "theorem", "t": "a + b = b + a", "c": "a + b = b + a", "p": "Init/Nat.lean", "d": "core", "l": 10, "sf": 1}],
    )
    conn = sqlite3.connect(str(snap1_decls), isolation_level=None)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        conn.execute("PRAGMA journal_mode=DELETE").fetchall()
    finally:
        conn.close()
    activate_snapshot_symlink(snaps, snap1)

    staging_db = staging_dir / "gigalean_decls.staging.db"
    os.link(str(snap1_decls), str(staging_db))
    assert snap1_decls.stat().st_nlink == 2
    assert _can_open_immutable(snap1_decls) is False  # hard-linked inode is NOT safe for immutable=1

    # 1. Boot-time healer detaches the legacy hard-link and removes stale WAL sidecars.
    Path(f"{staging_db}-wal").write_bytes(b"stale-wal")
    _detach_aliased_staging(data_dir / "gigalean_decls.db")
    assert not staging_db.exists()
    assert not Path(f"{staging_db}-wal").exists()
    assert snap1_decls.stat().st_nlink == 1
    assert _can_open_immutable(snap1_decls) is True

    # 2. _ensure_isolated_staging_db also breaks an existing hard-link via copy-on-write.
    os.link(str(snap1_decls), str(staging_db))
    snap_ino = snap1_decls.stat().st_ino
    _ensure_isolated_staging_db(staging_db, seed_from=data_dir / "gigalean_decls.db", snapshots_dir=snaps)
    assert staging_db.is_file()
    assert staging_db.stat().st_ino != snap_ino
    assert staging_db.stat().st_nlink == 1
    assert snap1_decls.stat().st_nlink == 1

    # 3. _publish_staging_snapshot MOVES (never hard-links!) staging_db into snap2/decls.db.
    _time.sleep(0.02)
    manifest = {"checked_at_utc": "2026-12-22T05:00:00Z", "decl_count": 1, "repo_count": 1}
    snap2 = _publish_staging_snapshot(staging_db, snaps, "snap-new-2", manifest)
    assert not staging_db.exists()
    snap2_decls = snap2 / "decls.db"
    assert snap2_decls.is_file()
    assert snap2_decls.stat().st_nlink == 1
    assert _can_open_immutable(snap2_decls) is True
    assert (snaps / "current").resolve() == snap2.resolve()


def test_readonly_sqlite_pool_downgrades_immutable_on_database_error(tmp_path: Path, monkeypatch: Any):
    import sqlite3
    from gigalean import snapshot as snap_mod

    db = tmp_path / "test.db"
    with sqlite3.connect(str(db)) as c:
        c.execute("CREATE TABLE t (x INT)")
        c.execute("INSERT INTO t VALUES (42)")
        c.commit()

    pool = snap_mod.ReadOnlySQLitePool(db, immutable=True, mmap_bytes=0)
    assert pool.immutable is True

    # Simulate SQLITE_CORRUPT during _new_conn under immutable=1 -> automatic ?mode=ro fallback.
    real_open = snap_mod.open_readonly_sqlite
    calls: list[bool | None] = []

    def flaky_open(path, *, immutable=None, **kwargs):
        calls.append(immutable)
        if immutable:
            raise sqlite3.DatabaseError("database disk image is malformed")
        return real_open(path, immutable=immutable, **kwargs)

    monkeypatch.setattr(snap_mod, "open_readonly_sqlite", flaky_open)
    with pool.acquire() as conn:
        assert conn.execute("SELECT x FROM t").fetchone() == (42,)
    assert pool.immutable is False
    assert calls == [True, False]
    pool.close_all()
