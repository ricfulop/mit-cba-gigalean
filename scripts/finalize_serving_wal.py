#!/usr/bin/env python3
"""Boot-time helper: finalize any leftover `-wal` on the serving decls DB before uvicorn starts.

Runs ONLY when a `-wal` sidecar exists on `GIGALEAN_DECLS_DB` and `GIGALEAN_AUTO_SYNC_DECLS`
is disabled (0), ensuring `uvicorn` workers open `decls.db` in strict lock-free
`file:...?mode=ro&immutable=1` mode with zero WAL/SHM locks.
"""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path


def main() -> None:
    if os.environ.get("GIGALEAN_AUTO_SYNC_DECLS", "0").strip().lower() in ("1", "true", "yes", "on"):
        return
    raw_path = os.environ.get("GIGALEAN_DECLS_DB", "").strip()
    if not raw_path:
        return
    db = Path(raw_path)
    wal = Path(f"{db}-wal")
    shm = Path(f"{db}-shm")
    if not db.is_file() or (not wal.is_file() and not shm.is_file()):
        return
    t0 = time.monotonic()
    wal_mb = wal.stat().st_size / 1e6 if wal.is_file() else 0.0
    print(f"[boot] Finalizing WAL on {db} ({wal_mb:.1f} MB) for lock-free immutable serving...", flush=True)
    try:
        with sqlite3.connect(str(db), timeout=120, isolation_level=None) as conn:
            conn.execute("PRAGMA busy_timeout = 120000;")
            res = conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchone()
            mode = conn.execute("PRAGMA journal_mode = DELETE;").fetchone()[0]
            print(f"[boot] WAL finalized: checkpoint={res}, journal_mode={mode} ({time.monotonic() - t0:.1f}s)", flush=True)
    except sqlite3.Error as exc:
        print(f"[boot] Warning: WAL finalization skipped ({exc}); continuing startup.", flush=True)


if __name__ == "__main__":
    main()
