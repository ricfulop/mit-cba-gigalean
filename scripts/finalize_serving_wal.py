#!/usr/bin/env python3
"""Boot-time helper: finalize serving WAL and ensure core inline-attribute decls are present.

Runs BEFORE uvicorn starts (0 live readers, 0 writers when GIGALEAN_AUTO_SYNC_DECLS=0):
1. Finalizes any leftover `-wal` on `GIGALEAN_DECLS_DB` to `journal_mode=DELETE` so
   all serving workers open `decls.db` in lock-free `file:...?mode=ro&immutable=1` mode.
2. One-shot idempotent backfill: if `/data/snapshots/current/lookup.db` exists and
   `leanprover/lean4` is missing `List.map_append` (previously skipped by inline `@[simp, grind =]`),
   backfills only the missing `leanprover/lean4` declarations at its exact pinned `repo_state.head_sha`
   into `decls.db` + `lookup.db` (~15-20s once, <5ms no-op on every subsequent boot).
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _finalize_wal(db: Path) -> None:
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


def _backfill_lean4_inline_attr_decls(decls_db: Path) -> None:
    """One-shot boot-time backfill for missing inline-@[...] declarations in leanprover/lean4."""
    snap_current = decls_db.parent / "snapshots" / "current"
    if not snap_current.is_dir():
        return
    snap_dir = snap_current.resolve()
    lookup_db = snap_dir / "lookup.db"
    snap_decls = snap_dir / "decls.db"
    if not lookup_db.is_file() or not snap_decls.is_file():
        return

    # Fast <5ms check: does leanprover/lean4 already have List.map_append?
    with sqlite3.connect(f"{lookup_db.as_uri()}?mode=ro&immutable=1", uri=True) as ro:
        row = ro.execute("SELECT repo_id FROM decls_repos WHERE repo = 'leanprover/lean4'").fetchone()
        if not row:
            return
        l4_rid = int(row[0])
        has_map_append = ro.execute(
            "SELECT 1 FROM decls_index WHERE repo_id = ? AND qualified_name = 'List.map_append' LIMIT 1",
            (l4_rid,),
        ).fetchone()
        if has_map_append:
            return
        rs_row = ro.execute("SELECT head_sha, decl_count FROM repo_state WHERE repo = 'leanprover/lean4'").fetchone()
        if not rs_row or not rs_row[0]:
            return
        l4_sha = str(rs_row[0])

    t0 = time.monotonic()
    print(f"[boot] Backfilling missing inline-@[...] declarations for leanprover/lean4@{l4_sha[:10]}...", flush=True)
    from gigalean.common import read_json, write_json
    from gigalean.loogle_engine import _short_name, extract_lean_declarations, extract_op_tokens
    from gigalean.snapshot import extract_conclusion_head

    with tempfile.TemporaryDirectory(prefix="gigalean_l4_backfill_") as tmpdir:
        cmds = (
            ["git", "init", "--quiet"],
            ["git", "fetch", "--depth=1", "--no-tags", "https://github.com/leanprover/lean4.git", l4_sha],
            ["git", "sparse-checkout", "set", "--no-cone", "src/*.lean", "src/**/*.lean"],
            ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
        )
        for cmd in cmds:
            res = subprocess.run(cmd, cwd=tmpdir, capture_output=True, text=True, timeout=180)
            if res.returncode != 0:
                print(f"[boot] Warning: git fetch for lean4 backfill failed: {res.stderr.strip()[-200:]}", flush=True)
                return

        root_p = Path(tmpdir)
        parsed_decls: list[dict] = []
        for fpath in sorted(root_p.rglob("*.lean")):
            if not fpath.is_file() or fpath.is_symlink() or ".git" in fpath.parts:
                continue
            rel = fpath.relative_to(root_p).as_posix()
            try:
                src = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            parsed_decls.extend(
                extract_lean_declarations(
                    src,
                    repo="leanprover/lean4",
                    rel_path=rel,
                    domain="tactics-meta-infrastructure",
                )
            )

    # Identify existing (path, line, name) keys in leanprover/lean4 via lookup.db + decls_fts_content
    existing_keys: set[tuple[str, int, str]] = set()
    with sqlite3.connect(f"{lookup_db.as_uri()}?mode=ro", uri=True) as lro:
        l4_rowids = [
            int(r[0]) for r in lro.execute("SELECT decl_rowid FROM decls_index WHERE repo_id = ?", (l4_rid,)).fetchall()
        ]
    with sqlite3.connect(f"{snap_decls.as_uri()}?mode=ro", uri=True) as dro:
        for off in range(0, len(l4_rowids), 900):
            ch = l4_rowids[off : off + 900]
            ph = ",".join("?" for _ in ch)
            for p_val, l_val, n_val in dro.execute(
                f"SELECT c7, c9, c0 FROM decls_fts_content WHERE id IN ({ph})", ch
            ):
                existing_keys.add((str(p_val or ""), int(l_val or 0), str(n_val or "")))

    missing = [
        d for d in parsed_decls if (str(d.get("p") or ""), int(d.get("l") or 1), str(d.get("n") or "")) not in existing_keys
    ]
    if not missing:
        return

    with sqlite3.connect(str(snap_decls), timeout=120) as dconn:
        dconn.execute("PRAGMA synchronous = NORMAL;")
        next_rowid = int(dconn.execute("SELECT COALESCE(MAX(rowid), 0) FROM decls_fts").fetchone()[0] or 0)
        fts_rows = []
        idx_rows = []
        for rec in missing:
            next_rowid += 1
            qname = str(rec.get("n") or "")
            kind = str(rec.get("k") or "theorem")
            t_sig = str(rec.get("t") or "")[:360]
            concl = str(rec.get("c") or "")[:240]
            path = str(rec.get("p") or "")
            lnum = int(rec.get("l") or 1)
            attrs_list = list(rec.get("a") or [])
            is_priv = 1 if (rec.get("priv") or "private" in attrs_list) else 0
            fts_rows.append(
                (
                    next_rowid,
                    qname,
                    kind,
                    t_sig,
                    concl,
                    extract_op_tokens(t_sig),
                    str(rec.get("doc") or "")[:120],
                    "leanprover/lean4",
                    path,
                    str(rec.get("d") or "tactics-meta-infrastructure"),
                    lnum,
                    int(rec.get("sf", 1)),
                    " ".join(attrs_list),
                )
            )
            idx_rows.append(
                (
                    next_rowid,
                    l4_rid,
                    qname,
                    _short_name(qname),
                    kind,
                    is_priv,
                    extract_conclusion_head(concl),
                )
            )
        dconn.executemany(
            "INSERT INTO decls_fts (rowid, name, kind, type_sig, conclusion, op_tokens, doc, repo, path, domain, line, sorry_free, attrs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            fts_rows,
        )
        dconn.execute(
            "UPDATE repo_state SET decl_count = decl_count + ? WHERE repo = 'leanprover/lean4'",
            (len(fts_rows),),
        )
        tot = int(dconn.execute("SELECT COALESCE(SUM(decl_count), 0) FROM repo_state WHERE decl_count > 0").fetchone()[0] or 0)
        dconn.execute("INSERT OR REPLACE INTO meta VALUES ('decl_count', ?)", (str(tot),))
        dconn.commit()
    with sqlite3.connect(str(snap_decls), isolation_level=None) as fin:
        fin.execute("PRAGMA journal_mode = DELETE;")

    with sqlite3.connect(str(lookup_db), timeout=120) as lconn:
        lconn.execute("PRAGMA synchronous = NORMAL;")
        lconn.executemany("INSERT INTO decls_index VALUES (?, ?, ?, ?, ?, ?, ?)", idx_rows)
        lconn.execute(
            "UPDATE repo_state SET decl_count = decl_count + ? WHERE repo = 'leanprover/lean4'",
            (len(idx_rows),),
        )
        lconn.execute("INSERT OR REPLACE INTO meta VALUES ('decl_count', ?)", (str(tot),))
        lconn.execute("INSERT OR REPLACE INTO meta VALUES ('lookup_rows', ?)", (str(tot),))
        lconn.commit()
    with sqlite3.connect(str(lookup_db), isolation_level=None) as fin:
        fin.execute("PRAGMA journal_mode = DELETE;")

    # Update snapshot.json and clear any pre-backfill cached shards
    mpath = snap_dir / "snapshot.json"
    if mpath.is_file():
        meta = read_json(mpath, {}) or {}
        meta["decl_count"] = tot
        write_json(mpath, meta)
    shards_dir = Path(os.environ.get("GIGALEAN_SHARDS_DIR", str(decls_db.parent / "shards")))
    if shards_dir.is_dir():
        shutil.rmtree(shards_dir, ignore_errors=True)
    print(
        f"[boot] Backfilled {len(idx_rows):,} missing leanprover/lean4 inline-@[...] declarations "
        f"(total={tot:,}) in {time.monotonic() - t0:.1f}s",
        flush=True,
    )


def _detach_aliased_staging(decls_db: Path) -> None:
    """Boot-time O(1) healing: if a legacy hard-linked staging DB aliases the live snapshot, unlink staging.

    Drops the live snapshot back to `st_nlink == 1` before uvicorn starts so `immutable=1`
    readers can never observe concurrent WAL writes from `auto_sync`.
    """
    staging_db = decls_db.parent / "staging" / f"{decls_db.stem}.staging.db"
    if not staging_db.is_file():
        return
    try:
        st = staging_db.stat()
    except OSError:
        return
    snap_decls = decls_db.parent / "snapshots" / "current" / "decls.db"
    same_inode = False
    if snap_decls.is_file():
        try:
            sst = snap_decls.stat()
            same_inode = (st.st_dev, st.st_ino) == (sst.st_dev, sst.st_ino)
        except OSError:
            pass
    if st.st_nlink > 1 or same_inode:
        print(
            f"[boot] Detaching hard-linked staging DB {staging_db} (st_nlink={st.st_nlink}) "
            "so live immutable snapshot is strictly isolated...",
            flush=True,
        )
        for p in (staging_db, Path(f"{staging_db}-wal"), Path(f"{staging_db}-shm"), Path(f"{staging_db}-journal")):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass


def main() -> None:
    raw_path = os.environ.get("GIGALEAN_DECLS_DB", "").strip()
    if not raw_path:
        return
    db = Path(raw_path)
    # Always heal legacy hard-linked staging DBs before uvicorn starts, even when auto-sync is enabled.
    _detach_aliased_staging(db)
    if os.environ.get("GIGALEAN_AUTO_SYNC_DECLS", "0").strip().lower() in ("1", "true", "yes", "on"):
        return
    _finalize_wal(db)
    try:
        _backfill_lean4_inline_attr_decls(db)
    except Exception as exc:
        print(f"[boot] Warning: lean4 inline-attr backfill skipped ({exc}); continuing startup.", flush=True)


if __name__ == "__main__":
    main()
