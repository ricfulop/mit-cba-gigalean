"""Regression tests ensuring persistent volume decls DB is never overwritten on lock/error."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest import mock

from gigalean.loogle_engine import build_decls_sqlite_fts


def test_volume_decls_db_never_overwritten_on_sqlite_lock(tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    (repo_root / "index" / "decls").mkdir(parents=True)
    vol_db = tmp_path / "data" / "gigalean_decls.db"
    vol_db.parent.mkdir(parents=True)

    # Create a real volume-mode DB
    with sqlite3.connect(str(vol_db)) as conn:
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO meta VALUES ('mode', 'volume')")
        conn.execute("INSERT INTO meta VALUES ('decl_count', '83113406')")
        conn.commit()
    orig_bytes = vol_db.read_bytes()

    # Simulate a transient SQLite `database is locked` OperationalError during WAL checkpoint
    real_connect = sqlite3.connect

    def _flaky_connect(dsn, *args, **kwargs):
        if "mode=ro" in str(dsn):
            raise sqlite3.OperationalError("database is locked")
        return real_connect(dsn, *args, **kwargs)

    with mock.patch("gigalean.loogle_engine.sqlite3.connect", side_effect=_flaky_connect):
        returned = build_decls_sqlite_fts(repo_root, vol_db, force=False)

    assert returned == vol_db.resolve()
    assert vol_db.read_bytes() == orig_bytes
