#!/usr/bin/env python3
"""Build GigaLean's syntax-level Lean 4 declaration & type-signature index.

Supports two modes:
  1. Flagship shard mode (default): writes compact `index/decls/*.jsonl.gz` shards + builds `.cache/gigalean_decls.db`.
  2. Full-corpus incremental volume mode (`--all --incremental --db-path ...`):
     streams ALL Lean 4 repositories from `api/repos.json` into a persistent SQLite FTS5 DB
     (e.g. for Fly.io `/data/gigalean_decls.db`), skipping repos whose `head_sha` is already
     indexed in `repo_state`, committing per-repo atomically so runs are 100% resumable, and
     immediately removing each shallow clone after parsing.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
_REPO_ROOT_STR = str(REPO_ROOT)
if _REPO_ROOT_STR in sys.path:
    sys.path.remove(_REPO_ROOT_STR)
sys.path.insert(0, _REPO_ROOT_STR)

from gigalean.common import read_json, utcnow_iso, write_json
from gigalean.loogle_engine import (
    build_decls_sqlite_fts,
    build_lookup_sidecar,
    extract_lean_declarations,
    get_indexed_repo_shas,
    init_incremental_decls_db,
    upsert_repo_decls,
    write_decl_shards,
)
from gigalean.snapshot import activate_snapshot_symlink, compute_snapshot_id

DEFAULT_FLAGSHIP_REPOS: list[str] = [
    "ricfulop/fuzzy-null-cone-gravity",
    "leanprover-community/mathlib4",
    "leanprover-community/batteries",
    "leanprover-community/physlib",
    "ImperialCollegeLondon/FLT",
    "AlexKontorovich/PrimeNumberTheoremAnd",
    "fpvandoorn/carleson",
    "teorth/equational_theories",
    "teorth/pfr",
    "leanprover-community/riemann-hypothesis",
    "google-deepmind/formal-conjectures",
    "TensorLean/TensorLean",
    "lean-dojo/TorchLean",
    "Verilean/sparkle",
    "Verified-zkEVM/clean",
    "Verified-zkEVM/ArkLib",
    "ethereum/EthLib",
    "Verified-zkEVM/VCVio",
    "opencompl/lean-mlir",
    "chainreactors/vulnology",
    "matheconlib/matheconlib",
    "lexifina/lean-us-law",
    "Timeroot/Lean-QuantumInfo",
    "QECLean/QECLean",
    "mit-zardini-lab/leanncd",
    "cedar-policy/cedar-spec",
    "google/anneal",
    "leanprover/con-leche",
    "kim-em/exotic-s4",
    "mo271/FormalBook",
    "YaelDillies/cam-combi",
    "TauCetiProject/TauCetiRoadmap",
]


def _load_domain_map_for_repo(repo_root: Path, repo_meta: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for rel in repo_meta.get("shard_files") or []:
        p = repo_root / rel
        if not p.is_file():
            continue
        try:
            with gzip.open(p, "rt", encoding="utf-8") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    out[row.get("p", "")] = row.get("d", "")
        except Exception:
            continue
    return out


def _clone_repo_lean_files(
    repo_meta: dict[str, Any],
    full_name: str,
    tmpdir: str,
    *,
    max_files: int = 0,
    clone_timeout: int = 420,
) -> tuple[list[Path], str | None]:
    revision = str(repo_meta.get("head_sha") or "HEAD")
    total_files = int(repo_meta.get("total_repo_files") or 0)
    formal_files = int(repo_meta.get("formal_files") or 0)
    upstream_kb = int(repo_meta.get("upstream_size_kb") or 0)
    # Use blobless sparse fetch when non-Lean assets dominate (e.g. 21 GB bpf-benchmark);
    # use direct depth=1 fetch for pure-Lean mega-repos to avoid promisor batch-fetch overhead.
    use_sparse = (upstream_kb >= 2_000_000 and (
        formal_files < 15_000 or repo_meta.get("discovery_source") == "active_lean"
    )) or (
        total_files >= 500 and formal_files > 0 and (formal_files / total_files) < 0.25
    )

    if use_sparse:
        commands: tuple[list[str], ...] = (
            ["git", "init", "--quiet"],
            ["git", "remote", "add", "origin", f"https://github.com/{full_name}.git"],
            ["git", "config", "core.sparseCheckout", "true"],
            ["git", "sparse-checkout", "init", "--no-cone"],
            ["git", "sparse-checkout", "set", "--no-cone", "**/*.lean", "*.lean"],
            ["git", "fetch", "--depth=1", "--no-tags", "--filter=blob:none", "origin", revision],
            ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
        )
    else:
        commands = (
            ["git", "init", "--quiet"],
            ["git", "fetch", "--depth=1", "--no-tags", f"https://github.com/{full_name}.git", revision],
            # A full pack avoids per-blob fetches, but checking out thousands of
            # unrelated JSON/binary assets starves concurrent SQLite reads on /data.
            ["git", "sparse-checkout", "set", "--no-cone", "*.lean"],
            ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
        )
    for cmd in commands:
        try:
            res = subprocess.run(cmd, cwd=tmpdir, capture_output=True, text=True, timeout=clone_timeout)
        except subprocess.TimeoutExpired:
            return [], f"Git {cmd[1]} timed out ({clone_timeout}s)"
        if res.returncode != 0:
            return [], res.stderr.strip()[-400:]

    root_p = Path(tmpdir)
    lean_files = sorted(
        p
        for p in root_p.rglob("*.lean")
        if p.is_file()
        and not p.is_symlink()
        and ".lake" not in p.parts
        and "lake-packages" not in p.parts
        and ".git" not in p.parts
    )
    if max_files > 0:
        lean_files = lean_files[:max_files]
    return lean_files, None


def _iter_repo_decls(
    root_p: Path,
    lean_files: list[Path],
    *,
    full_name: str,
    dom_map: dict[str, str],
    default_dom: str,
):
    for fpath in lean_files:
        rel = fpath.relative_to(root_p).as_posix()
        try:
            src = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        dom = dom_map.get(rel, default_dom)
        yield from extract_lean_declarations(
            src,
            repo=full_name,
            rel_path=rel,
            domain=dom,
        )


def _clone_and_parse_repo(
    repo_root: Path,
    full_name: str,
    repo_meta: dict[str, Any],
    *,
    max_files: int = 0,
    clone_timeout: int = 420,
) -> tuple[list[dict[str, Any]], int, str | None]:
    default_dom = str(repo_meta.get("primary_domain") or repo_meta.get("default_domain") or "formalized-papers-general")
    dom_map = _load_domain_map_for_repo(repo_root, repo_meta)

    with tempfile.TemporaryDirectory(prefix="gigalean_decls_") as tmpdir:
        lean_files, err = _clone_repo_lean_files(
            repo_meta,
            full_name,
            tmpdir,
            max_files=max_files,
            clone_timeout=clone_timeout,
        )
        if err is not None:
            return [], 0, err
        root_p = Path(tmpdir)
        all_decls = list(
            _iter_repo_decls(
                root_p,
                lean_files,
                full_name=full_name,
                dom_map=dom_map,
                default_dom=default_dom,
            )
        )
        return all_decls, len(lean_files), None


def _seed_db_from_existing_shards(repo_root: Path, db_path: Path) -> None:
    """Seed persistent volume DB from already-built `index/decls/*.jsonl.gz` shards if empty."""
    if os.environ.get("GIGALEAN_REQUIRE_DECLS_VOLUME") == "1":
        if not get_indexed_repo_shas(db_path):
            raise RuntimeError("No readable repository state. Refusing to seed the production volume.")
        return
    if db_path.is_file():
        existing = get_indexed_repo_shas(db_path)
        if existing:
            return
    build_decls_sqlite_fts(repo_root, db_path=db_path, force=True)


def _export_manifest_from_db(db_path: Path, duration_sec: float) -> dict[str, Any]:
    with sqlite3.connect(str(db_path)) as conn:
        rows = conn.execute(
            "SELECT repo, decl_count, files_parsed, head_sha FROM repo_state ORDER BY decl_count DESC, repo ASC"
        ).fetchall()
    repos = [
        {"repo": r[0], "decl_count": int(r[1]), "files_parsed": int(r[2]), "head_sha": r[3] or None}
        for r in rows
    ]
    total_decls = sum(r["decl_count"] for r in repos)
    active_repos = sum(1 for r in repos if r["decl_count"] > 0)
    manifest = {
        "checked_at_utc": utcnow_iso(),
        "repo_count": active_repos,
        "decl_count": total_decls,
        "db_bytes": db_path.stat().st_size if db_path.is_file() else 0,
        "duration_sec": round(duration_sec, 2),
        "repositories": repos,
    }
    write_json(db_path.with_suffix(".manifest.json"), manifest)
    return manifest


def order_incremental_targets(
    targets: list[str],
    repo_map: dict[str, dict[str, Any]],
    indexed_shas: dict[str, str],
) -> tuple[list[str], int, int, int]:
    """Filter up-to-date repos and prioritize brand-new unindexed repos before SHA updates."""
    brand_new: list[str] = []
    updated: list[str] = []
    skipped = 0
    for fn in targets:
        curr_sha = str(repo_map.get(fn, {}).get("head_sha") or "")
        if fn in indexed_shas:
            if not curr_sha or indexed_shas[fn] == curr_sha:
                skipped += 1
                continue
            updated.append(fn)
        else:
            brand_new.append(fn)

    brand_new.sort(key=lambda fn: (int(repo_map.get(fn, {}).get("formal_files") or 0), fn))
    updated.sort(key=lambda fn: (int(repo_map.get(fn, {}).get("formal_files") or 0), fn))
    return brand_new + updated, skipped, len(brand_new), len(updated)


def _cleanup_stale_tmp_clones() -> int:
    """Remove stale `gigalean_decls_*` temporary clone directories left by interrupted runs."""
    tmp_root = Path(tempfile.gettempdir())
    removed = 0
    if not tmp_root.is_dir():
        return 0
    for entry in tmp_root.glob("gigalean_decls_*"):
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
    return removed


def _limit_sync_io(db_path: Path, mibps: int, controller: Path = Path("/sys/fs/cgroup/blkio")) -> None:
    """Cap the Fly sync process and its descendants on the declaration volume only."""
    device = db_path.parent.stat().st_dev
    rule = f"{os.major(device)}:{os.minor(device)} {mibps * 1024 * 1024}"
    group = controller / "gigalean-sync"
    group.mkdir(exist_ok=True)
    for direction in ("read", "write"):
        (group / f"blkio.throttle.{direction}_bps_device").write_text(rule)
    (group / "cgroup.procs").write_text(str(os.getpid()))
    print(f"[autosync] Limited volume reads and writes to {mibps} MiB/s each", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build GigaLean Lean 4 declaration & type-signature index.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--repos", nargs="*", default=None, help="Specific owner/repo list.")
    parser.add_argument("--all", dest="all_repos", action="store_true", help="Index ALL Lean 4 repositories in api/repos.json.")
    parser.add_argument("--incremental", action="store_true", help="Stream directly into SQLite DB, skipping repos whose head_sha is already indexed.")
    parser.add_argument("--db-path", type=Path, default=None, help="Target SQLite DB path (default: .cache/gigalean_decls.db).")
    parser.add_argument("--seed-from", type=Path, default=None, help="Optional read-only source DB to copy into staging before incremental writes.")
    parser.add_argument("--staging-swap", action="store_true", help="Publish completed staging DB + B-tree lookup sidecar via atomic snapshots/current symlink swap.")
    parser.add_argument("--snapshots-dir", type=Path, default=None, help="Snapshots root directory for --staging-swap (default: <db_path.parent>/snapshots).")
    parser.add_argument("--max-workers", type=int, default=8)
    parser.add_argument("--max-files-per-repo", type=int, default=0)
    parser.add_argument("--clone-timeout", type=int, default=420)
    parser.add_argument("--clean-tmp", action="store_true", help="Clean stale gigalean_decls_* temp dirs before starting.")
    parser.add_argument("--nice", type=int, default=0, help="Optional POSIX niceness increment for low-priority background runs.")
    args = parser.parse_args()

    if args.nice > 0 and hasattr(os, "nice"):
        try:
            os.nice(args.nice)
        except OSError:
            pass
    if args.nice > 0 and args.db_path:
        mibps = int(os.environ.get("GIGALEAN_AUTO_SYNC_IO_MIBPS", "0"))
        if mibps > 0:
            _limit_sync_io(args.db_path.resolve(), mibps)
    if args.clean_tmp:
        cleaned = _cleanup_stale_tmp_clones()
        if cleaned:
            print(f"[cleanup] Removed {cleaned} stale gigalean_decls_* temp directories.", flush=True)

    repo_root = args.root.resolve()
    repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    repo_map = {r["full_name"]: r for r in repos_doc.get("repositories", [])}

    if args.all_repos:
        targets = [
            r["full_name"]
            for r in repos_doc.get("repositories", [])
            if r.get("proof_assistant") in ("lean4", "multi") and int(r.get("formal_files") or 0) > 0
        ]
        # Process smaller/medium repos first so hundreds of repos get committed rapidly, then mega-repos
        targets.sort(key=lambda fn: (int(repo_map[fn].get("formal_files") or 0), fn))
    else:
        if args.repos:
            unknown = sorted(set(args.repos) - repo_map.keys())
            if unknown:
                parser.error(f"repositories missing from api/repos.json: {', '.join(unknown)}")
        targets = [r for r in dict.fromkeys(args.repos or DEFAULT_FLAGSHIP_REPOS) if r in repo_map]

    t0 = time.monotonic()

    # Safety guard: if targeting an existing populated DB with --repos, always run incrementally
    # so we never accidentally overwrite a multi-million-declaration DB with flagship shards.
    if not args.incremental and not args.all_repos and args.db_path and args.db_path.is_file():
        try:
            with sqlite3.connect(str(args.db_path), timeout=10) as _chk:
                _has_state = _chk.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='repo_state'"
                ).fetchone()
                if _has_state:
                    _existing_cnt = int(_chk.execute("SELECT COUNT(*) FROM repo_state").fetchone()[0] or 0)
                    if _existing_cnt > 0:
                        print(
                            f"[safety] Existing DB {args.db_path} has {_existing_cnt} repos; "
                            "enabling --incremental automatically to preserve existing declarations.",
                            flush=True,
                        )
                        args.incremental = True
        except sqlite3.Error:
            pass

    if args.incremental or args.all_repos:
        db_path = (args.db_path or (repo_root / ".cache" / "gigalean_decls_full.db")).resolve()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        if args.seed_from:
            seed_src = args.seed_from.resolve()
            if seed_src.is_file() and seed_src != db_path:
                # Copy the live read-only DB into staging only if staging does not exist yet
                # and sufficient disk headroom is available.
                if not db_path.is_file():
                    need = seed_src.stat().st_size
                    free = shutil.disk_usage(db_path.parent).free
                    if free < int(need * 1.15):
                        raise RuntimeError(
                            f"Insufficient disk headroom to stage {seed_src} ({need/1e9:.1f} GB needed, {free/1e9:.1f} GB free); "
                            "refusing to write in-place to the live serving DB."
                        )
                    print(f"[staging] Copying read-only baseline {seed_src} -> {db_path} ({need/1e9:.2f} GB)...", flush=True)
                    tmp_copy = db_path.with_suffix(".seed.tmp")
                    shutil.copy2(seed_src, tmp_copy)
                    tmp_copy.replace(db_path)
        _seed_db_from_existing_shards(repo_root, db_path)
        init_incremental_decls_db(db_path)
        indexed_shas = get_indexed_repo_shas(db_path)
        if os.environ.get("GIGALEAN_REQUIRE_DECLS_VOLUME") == "1" and not indexed_shas:
            raise RuntimeError("Cannot establish incremental baseline. Refusing a full production sync.")

        todo, skipped, n_brand_new, n_updated = order_incremental_targets(targets, repo_map, indexed_shas)

        print(
            f"Incremental declaration index ({db_path}): {len(targets)} total Lean 4 repos | "
            f"{skipped} already up-to-date | {len(todo)} to index ({n_brand_new} brand-new, {n_updated} updated)...",
            flush=True,
        )

        db_lock = threading.Lock()
        done_count = 0
        errors = 0

        def _worker(fn: str) -> tuple[str, int, int, float, str | None]:
            wt0 = time.monotonic()
            meta = repo_map[fn]
            default_dom = str(meta.get("primary_domain") or meta.get("default_domain") or "formalized-papers-general")
            dom_map = _load_domain_map_for_repo(repo_root, meta)
            with tempfile.TemporaryDirectory(prefix="gigalean_decls_") as tmpdir:
                lean_files, err = _clone_repo_lean_files(
                    meta,
                    fn,
                    tmpdir,
                    max_files=args.max_files_per_repo,
                    clone_timeout=args.clone_timeout,
                )
                if err is not None:
                    return fn, 0, 0, round(time.monotonic() - wt0, 2), err
                root_p = Path(tmpdir)
                nfiles = len(lean_files)
                if nfiles >= 2500:
                    # Stream mega-repos directly into SQLite in 10k-row chunks (O(1) RAM).
                    with db_lock:
                        n_written = upsert_repo_decls(
                            db_path,
                            fn,
                            meta.get("head_sha"),
                            nfiles,
                            _iter_repo_decls(
                                root_p,
                                lean_files,
                                full_name=fn,
                                dom_map=dom_map,
                                default_dom=default_dom,
                            ),
                        )
                    return fn, n_written, nfiles, round(time.monotonic() - wt0, 2), None
                decls = list(
                    _iter_repo_decls(
                        root_p,
                        lean_files,
                        full_name=fn,
                        dom_map=dom_map,
                        default_dom=default_dom,
                    )
                )
            with db_lock:
                n_written = upsert_repo_decls(db_path, fn, meta.get("head_sha"), nfiles, decls)
            return fn, n_written, nfiles, round(time.monotonic() - wt0, 2), None

        with concurrent.futures.ThreadPoolExecutor(max_workers=args.max_workers) as ex:
            futs = [ex.submit(_worker, fn) for fn in todo]
            for fut in concurrent.futures.as_completed(futs):
                fn, ndecls, nfiles, sec, err = fut.result()
                done_count += 1
                if err:
                    errors += 1
                    print(f"  [{done_count:3d}/{len(todo)}] {fn:44s} -> ERR: {err}", flush=True)
                else:
                    if done_count <= 20 or done_count % 25 == 0 or ndecls >= 5000 or done_count == len(todo):
                        print(
                            f"  [{done_count:3d}/{len(todo)}] {fn:44s} -> {ndecls:7,d} decls ({nfiles:6,d} files, {sec}s)",
                            flush=True,
                        )

        # Checkpoint WAL cleanly to journal_mode=DELETE so immutable=1 readers never see a WAL
        try:
            with sqlite3.connect(str(db_path), timeout=60, isolation_level=None) as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                try:
                    conn.execute("PRAGMA journal_mode=DELETE")
                except sqlite3.OperationalError:
                    pass
        except sqlite3.OperationalError:
            pass

        manifest = _export_manifest_from_db(db_path, time.monotonic() - t0)
        if args.staging_swap and (len(todo) > 0 or not (args.snapshots_dir or (db_path.parent / "snapshots")).joinpath("current").is_dir()):
            snapshots_root = (args.snapshots_dir or (db_path.parent / "snapshots")).resolve()
            repo_commits = {r["repo"]: str(r.get("head_sha") or "") for r in manifest["repositories"] if r.get("head_sha")}
            snap_id = compute_snapshot_id(db_path, None, manifest, repo_commits)
            snap_dir = snapshots_root / snap_id
            snap_dir.mkdir(parents=True, exist_ok=True)
            snap_decls = snap_dir / "decls.db"
            snap_lookup = snap_dir / "lookup.db"
            # Hard-link (O(1), 0 extra disk bytes on same volume) or move staging DB into versioned snapshot dir
            if snap_decls.exists():
                snap_decls.unlink()
            try:
                os.link(str(db_path), str(snap_decls))
            except OSError:
                shutil.copy2(db_path, snap_decls)
            build_lookup_sidecar(snap_decls, snap_lookup, snapshot_id=snap_id)
            write_json(
                snap_dir / "snapshot.json",
                {
                    "snapshot_id": snap_id,
                    "built_at_utc": manifest["checked_at_utc"],
                    "decl_count": manifest["decl_count"],
                    "repo_count": manifest["repo_count"],
                    "decls_db": str(snap_decls),
                    "lookup_db": str(snap_lookup),
                },
            )
            activate_snapshot_symlink(snapshots_root, snap_dir)
            print(f"[staging-swap] Activated atomic read-only snapshot {snap_id} -> {snap_dir}", flush=True)
        print(
            f"=== Full Declaration Index Complete: {manifest['decl_count']:,} decls across "
            f"{manifest['repo_count']} repos ({manifest['db_bytes']/1e9:.2f} GB DB, errors={errors}, {manifest['duration_sec']}s) ===",
            flush=True,
        )
        if errors:
            raise SystemExit(1)
        return

    # Flagship shard mode
    print(f"Indexing Lean 4 declarations across {len(targets)} repositories...", flush=True)
    manifest_path = repo_root / "index" / "decls_manifest.json"
    previous = read_json(manifest_path, {}) or {}
    results_by_repo = {row["repo"]: row for row in previous.get("repositories", [])}
    errors = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.max_workers) as ex:
        futs = {
            ex.submit(
                _clone_and_parse_repo,
                repo_root,
                fn,
                repo_map[fn],
                max_files=args.max_files_per_repo,
                clone_timeout=args.clone_timeout,
            ): fn
            for fn in targets
        }
        for fut in concurrent.futures.as_completed(futs):
            fn = futs[fut]
            decls, nfiles, err = fut.result()
            if err:
                errors += 1
                print(f"  {fn:42s} -> ERR: {err}", flush=True)
                continue
            res = write_decl_shards(repo_root, fn, decls)
            res["files_parsed"] = nfiles
            res["head_sha"] = repo_map[fn].get("head_sha")
            results_by_repo[fn] = res
            print(
                f"  {fn:42s} -> {res['decl_count']:,} decls ({nfiles:,} files, {res['gz_bytes']/1e6:.2f} MB)",
                flush=True,
            )

    results = sorted(results_by_repo.values(), key=lambda r: (-int(r.get("decl_count") or 0), r["repo"]))
    total_decls = sum(int(r.get("decl_count") or 0) for r in results)
    total_gz = sum(int(r.get("gz_bytes") or 0) for r in results)
    manifest = {
        "checked_at_utc": utcnow_iso(),
        "repo_count": sum(1 for r in results if int(r.get("decl_count") or 0) > 0),
        "decl_count": total_decls,
        "total_gz_bytes": total_gz,
        "duration_sec": round(time.monotonic() - t0, 2),
        "repositories": results,
    }
    write_json(manifest_path, manifest)
    db_path = build_decls_sqlite_fts(repo_root, db_path=args.db_path, force=True)
    print(
        f"=== Declaration Index Complete: {total_decls:,} decls across {manifest['repo_count']} repos "
        f"({total_gz/1e6:.2f} MB gz) -> {db_path} ({manifest['duration_sec']}s) ==="
    )

    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
