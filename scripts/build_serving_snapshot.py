#!/usr/bin/env python3
"""Build and atomically activate a lock-free immutable serving snapshot from `gigalean_decls.db`.

Steps performed safely with bounded RAM:
1. Optionally checkpoint any leftover `-wal` cleanly into `decls.db` and switch
   `PRAGMA journal_mode = DELETE` so serving readers open with `immutable=1` (0 locks).
2. Optionally scan specified core repositories (e.g. `leanprover/lean4`) at their
   exact pinned `repo_state.head_sha` to collect exact `is_private` flags for every
   `(repo, path, line, qualified_name)` declaration (e.g. `private theorem List.length_map`
   in `src/Init/Omega/IntList.lean`).
3. Stream `decls_fts_content` in O(1) RAM into a compact immutable B-tree `lookup.db`
   with covering indexes for `(repo, qualified_name)`, `(qualified_name)`,
   `(short_name, repo)`, `(repo, conclusion_head)`, `(conclusion_head, repo)`,
   and `(repo, path, line)`.
4. Verify `PRAGMA quick_check` + `EXPLAIN QUERY PLAN` on the 4 Track B benchmark queries.
5. Atomically activate `<snapshots_dir>/current -> <snapshots_dir>/<snapshot_id>`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.common import utcnow_iso, write_json
from gigalean.loogle_engine import build_lookup_sidecar, extract_lean_declarations
from gigalean.snapshot import activate_snapshot_symlink, compute_snapshot_id, open_readonly_sqlite


def checkpoint_to_immutable_file(decls_db: Path) -> None:
    """Flush and remove `-wal` / `-shm` so `file:...?mode=ro&immutable=1` is safe."""
    wal = Path(f"{decls_db}-wal")
    t0 = time.monotonic()
    with sqlite3.connect(str(decls_db), timeout=120, isolation_level=None) as conn:
        conn.execute("PRAGMA busy_timeout = 120000;")
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        if str(mode).lower() == "wal" or (wal.is_file() and wal.stat().st_size > 0):
            print(f"[snapshot] Checkpointing WAL on {decls_db} (mode={mode})...", flush=True)
            res = conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchone()
            print(f"[snapshot] wal_checkpoint(TRUNCATE) -> {res} ({time.monotonic() - t0:.1f}s)", flush=True)
            new_mode = conn.execute("PRAGMA journal_mode = DELETE;").fetchone()[0]
            print(f"[snapshot] journal_mode -> {new_mode}", flush=True)
        else:
            print(f"[snapshot] {decls_db} already clean (journal_mode={mode})", flush=True)


def collect_private_flags_from_repo(repo: str, commit_sha: str, *, clone_timeout: int = 300) -> dict[tuple[str, str, int, str], int]:
    """Shallow-sparse-fetch a repo at its exact pinned commit_sha to record exact `is_private` flags."""
    out: dict[tuple[str, str, int, str], int] = {}
    with tempfile.TemporaryDirectory(prefix="gigalean_priv_") as tmpdir:
        cmds = (
            ["git", "init", "--quiet"],
            ["git", "fetch", "--depth=1", "--no-tags", f"https://github.com/{repo}.git", commit_sha],
            ["git", "sparse-checkout", "set", "--no-cone", "*.lean"],
            ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
        )
        for cmd in cmds:
            res = subprocess.run(cmd, cwd=tmpdir, capture_output=True, text=True, timeout=clone_timeout)
            if res.returncode != 0:
                print(f"[snapshot] Warning: could not fetch {repo}@{commit_sha[:10]} for private scan: {res.stderr.strip()[-200:]}", flush=True)
                return out
        root_p = Path(tmpdir)
        for fpath in sorted(root_p.rglob("*.lean")):
            if not fpath.is_file() or fpath.is_symlink() or ".git" in fpath.parts:
                continue
            rel = fpath.relative_to(root_p).as_posix()
            try:
                src = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for d in extract_lean_declarations(src, repo=repo, rel_path=rel):
                if d.get("priv"):
                    out[(repo, rel, int(d["l"]), str(d["n"]))] = 1
    print(f"[snapshot] Scanned {repo}@{commit_sha[:10]}: found {len(out):,} private declarations", flush=True)
    return out


def verify_snapshot_plans(lookup_db: Path) -> dict[str, list[str]]:
    """Run EXPLAIN QUERY PLAN on all 4 Track B benchmark SQL patterns."""
    plans: dict[str, list[str]] = {}
    conn = open_readonly_sqlite(lookup_db, immutable=True, mmap_bytes=0, cache_kib=4096)
    try:
        qc = conn.execute("PRAGMA quick_check;").fetchone()[0]
        if qc != "ok":
            raise RuntimeError(f"lookup.db quick_check failed: {qc}")
        l4_row = conn.execute("SELECT repo_id FROM decls_repos WHERE repo = 'leanprover/lean4'").fetchone()
        sample_rid = int(l4_row[0]) if l4_row else 1
        queries = {
            "qualified_nat_add_comm": (
                "SELECT decl_rowid FROM decls_index WHERE qualified_name = ? LIMIT 50",
                ("Nat.add_comm",),
            ),
            "qualified_list_map_append": (
                "SELECT decl_rowid FROM decls_index WHERE qualified_name = ? LIMIT 50",
                ("List.map_append",),
            ),
            "short_add_comm": (
                "SELECT decl_rowid FROM decls_index WHERE short_name = ? LIMIT 50",
                ("add_comm",),
            ),
            "conclusion_eq_plus": (
                "SELECT decl_rowid FROM decls_index WHERE conclusion_head = ? AND conclusion_head != '' LIMIT 50",
                ("eq:+",),
            ),
            "repo_scoped_qualified": (
                "SELECT decl_rowid FROM decls_index WHERE repo_id = ? AND qualified_name = ? LIMIT 50",
                (sample_rid, "List.map_append"),
            ),
        }
        for label, (sql, params) in queries.items():
            rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
            plan_lines = [str(r[3]) for r in rows]
            plans[label] = plan_lines
            if not any("USING" in ln and "INDEX" in ln for ln in plan_lines):
                raise RuntimeError(f"Query {label} did not use a B-tree index: {plan_lines}")
    finally:
        conn.close()
    return plans


def main() -> None:
    parser = argparse.ArgumentParser(description="Build & atomically activate an immutable GigaLean serving snapshot.")
    parser.add_argument("--decls-db", type=Path, required=True, help="Path to source gigalean_decls.db")
    parser.add_argument("--snapshots-dir", type=Path, default=None, help="Snapshots root dir (default: <decls-db.parent>/snapshots)")
    parser.add_argument("--snapshot-id", type=str, default=None, help="Optional explicit snapshot_id")
    parser.add_argument("--checkpoint", action="store_true", help="Checkpoint WAL and switch journal_mode=DELETE before building lookup.db")
    parser.add_argument(
        "--scan-private-repos",
        nargs="*",
        default=[],
        help="Optional repos (e.g. leanprover/lean4) to scan at pinned repo_state SHA for exact is_private flags.",
    )
    parser.add_argument("--keep-old", type=int, default=2, help="Number of historical snapshot dirs to retain")
    args = parser.parse_args()

    decls_db = args.decls_db.resolve()
    if not decls_db.is_file():
        raise SystemExit(f"decls DB not found: {decls_db}")

    if args.checkpoint:
        checkpoint_to_immutable_file(decls_db)

    # Read metadata & repo commits from decls_db
    conn = open_readonly_sqlite(decls_db, mmap_bytes=0, cache_kib=4096)
    try:
        db_meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        repo_commits = {
            str(r): str(s)
            for r, s in conn.execute("SELECT repo, COALESCE(head_sha, '') FROM repo_state").fetchall()
            if s
        }
    finally:
        conn.close()

    private_overrides: dict[tuple[str, str, int, str], int] = {}
    for repo in args.scan_private_repos:
        sha = repo_commits.get(repo)
        if sha:
            private_overrides.update(collect_private_flags_from_repo(repo, sha))
        else:
            print(f"[snapshot] Skipping private scan for {repo}: no pinned head_sha in repo_state", flush=True)

    snapshots_root = (args.snapshots_dir or (decls_db.parent / "snapshots")).resolve()
    snap_id = args.snapshot_id or compute_snapshot_id(decls_db, None, db_meta, repo_commits)
    snap_dir = snapshots_root / snap_id
    snap_dir.mkdir(parents=True, exist_ok=True)

    snap_decls = snap_dir / "decls.db"
    snap_lookup = snap_dir / "lookup.db"
    if snap_decls.exists() or snap_decls.is_symlink():
        snap_decls.unlink()
    # Hard-link on same filesystem (0 extra bytes, survives even if outer path is replaced later!)
    try:
        os.link(str(decls_db), str(snap_decls))
    except OSError:
        os.symlink(str(decls_db), str(snap_decls))

    print(f"[snapshot] Building immutable B-tree sidecar {snap_lookup} (snapshot_id={snap_id})...", flush=True)
    t_build = time.monotonic()

    def _prog(n: int) -> None:
        if n % 5_000_000 == 0:
            print(f"[snapshot]   inserted {n:,} rows ({time.monotonic() - t_build:.1f}s)...", flush=True)

    stats = build_lookup_sidecar(
        snap_decls,
        snap_lookup,
        snapshot_id=snap_id,
        private_overrides=private_overrides or None,
        progress_cb=_prog,
    )
    print(
        f"[snapshot] Built lookup.db: {stats['rows_indexed']:,} rows, "
        f"{stats['lookup_bytes']/1e9:.2f} GB in {stats['elapsed_sec']}s",
        flush=True,
    )

    plans = verify_snapshot_plans(snap_lookup)
    for k, v in plans.items():
        print(f"[snapshot] EQP {k}: {' | '.join(v)}", flush=True)

    write_json(
        snap_dir / "snapshot.json",
        {
            "snapshot_id": snap_id,
            "built_at_utc": db_meta.get("built_at_utc") or utcnow_iso(),
            "decl_count": int(db_meta.get("decl_count") or stats["rows_indexed"]),
            "repo_count": int(db_meta.get("repo_count") or len(repo_commits)),
            "decls_db": str(snap_decls),
            "lookup_db": str(snap_lookup),
            "lookup_bytes": stats["lookup_bytes"],
            "private_scanned_repos": list(args.scan_private_repos),
            "explain_query_plans": plans,
        },
    )

    link_path = activate_snapshot_symlink(snapshots_root, snap_dir)
    print(f"[snapshot] Atomically activated {link_path} -> {snap_dir}", flush=True)

    # Prune old snapshots beyond keep_old
    keep = max(1, int(args.keep_old))
    existing = sorted(
        [p for p in snapshots_root.iterdir() if p.is_dir() and not p.is_symlink() and p.name != snap_id],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in existing[keep:]:
        print(f"[snapshot] Pruning retired snapshot {old.name}", flush=True)
        shutil.rmtree(old, ignore_errors=True)


if __name__ == "__main__":
    main()
