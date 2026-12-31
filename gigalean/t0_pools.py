"""Pre-warmed Mathlib `.olean` base pool manager for Milestone 2 corpus T0 verification.

Because >80% of Mathlib-dependent community repositories cluster onto a small number of
`(lean_toolchain, mathlib_rev)` release tags, pre-warming each popular base pool ONCE via
Mathlib's official Azure CDN cache (`lake exe cache get`) and overlaying `.lake/packages`
+ `.lake/build` via zero-copy NVMe hardlinks amortizes Mathlib startup from ~45 minutes
down to milliseconds per project.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
from typing import Any

from .common import utcnow_iso
from .t0_corpus import (
    _connect_ro,
    _connect_rw,
    init_t0_receipts_db,
    list_base_pools,
    make_pool_key,
    upsert_base_pool,
)
from .t0_verifier import _build_env, find_turbo_lean_binary, normalize_toolchain_id

MATHLIB_GIT_URL = "https://github.com/leanprover-community/mathlib4.git"


def resolve_t0_pools_dir(repo_root: Path | None = None, *, explicit: Path | str | None = None) -> Path:
    """Resolve persistent NVMe directory for pre-warmed Mathlib `.olean` base pools."""
    if explicit:
        return Path(explicit).resolve()
    env_dir = (os.environ.get("GIGALEAN_T0_POOLS_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    nvme = Path("/mnt/gigalean-data")
    if nvme.is_dir():
        return (nvme / "t0-pools").resolve()
    base = Path(repo_root).resolve() if repo_root is not None else Path.cwd().resolve()
    return (base / ".cache" / "t0-pools").resolve()


def pool_dir_for_key(pools_dir: Path, pool_key: str) -> Path:
    """Deterministic filesystem-safe directory path for a `(lean_toolchain, mathlib_rev)` pool."""
    tc, _, rev = pool_key.partition("|")
    tc_slug = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in tc).strip("_")[:48] or "lean"
    rev_slug = (rev[:12] if rev else "nomathlib")
    digest = hashlib.sha256(pool_key.encode("utf-8")).hexdigest()[:10]
    return Path(pools_dir).resolve() / f"{tc_slug}__{rev_slug}__{digest}"


def _measure_dir_oleans(root: Path) -> tuple[int, int]:
    olean_cnt = 0
    total_bytes = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            fp = Path(dirpath) / fn
            try:
                st = fp.lstat()
            except OSError:
                continue
            total_bytes += st.st_size
            if fn.endswith(".olean"):
                olean_cnt += 1
    return olean_cnt, total_bytes


def find_ready_pool_dir(
    t0_db_path: Path,
    pools_dir: Path,
    *,
    lean_toolchain: str,
    mathlib_rev: str | None,
) -> Path | None:
    """Return path to a ready base pool on disk (and bump `last_used_at_utc`) if available."""
    if not mathlib_rev:
        return None
    pk = make_pool_key(lean_toolchain, mathlib_rev)
    t0_db = Path(t0_db_path)
    pool_path: Path | None = None

    if t0_db.is_file():
        try:
            conn = _connect_ro(t0_db)
            try:
                row = conn.execute(
                    "SELECT pool_dir, status FROM t0_base_pools WHERE pool_key = ?",
                    (pk,),
                ).fetchone()
                if row and str(row[1]) == "ready":
                    cand = Path(str(row[0]))
                    if cand.is_dir() and (cand / ".lake").is_dir():
                        pool_path = cand
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    if pool_path is None:
        cand = pool_dir_for_key(pools_dir, pk)
        if cand.is_dir() and (cand / ".lake" / "build").is_dir():
            pool_path = cand

    if pool_path is not None and t0_db.is_file():
        try:
            conn_w = _connect_rw(t0_db)
            try:
                conn_w.execute(
                    "UPDATE t0_base_pools SET last_used_at_utc = ? WHERE pool_key = ?",
                    (utcnow_iso(), pk),
                )
                conn_w.commit()
            finally:
                conn_w.close()
        except sqlite3.Error:
            pass
    return pool_path


def seed_workspace_from_pool(pool_dir: Path, project_dir: Path) -> dict[str, int]:
    """Overlay pre-warmed Mathlib `.lake` artifacts into `project_dir` using zero-copy hardlinks.

    Overlays:
      - `pool_dir/.lake/packages/*` -> `project_dir/.lake/packages/*`
      - `pool_dir/.lake/build/lib/*` -> `project_dir/.lake/packages/mathlib/.lake/build/lib/*`
      - `pool_dir/Mathlib` & `pool_dir/lakefile.*` (metadata only if not present)

    Never overwrites existing project files. Falls back to `shutil.copy2` across filesystems.
    """
    src_pool = Path(pool_dir).resolve()
    dst_proj = Path(project_dir).resolve()
    stats = {"hardlinked": 0, "copied": 0, "skipped": 0}

    def _overlay_tree(src_root: Path, dst_root: Path) -> None:
        if not src_root.is_dir():
            return
        for dirpath, dirnames, filenames in os.walk(src_root):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            rel_dir = Path(dirpath).relative_to(src_root)
            out_dir = dst_root / rel_dir
            out_dir.mkdir(parents=True, exist_ok=True)
            for fn in filenames:
                src_f = Path(dirpath) / fn
                dst_f = out_dir / fn
                if dst_f.exists() or dst_f.is_symlink():
                    stats["skipped"] += 1
                    continue
                if src_f.is_symlink():
                    try:
                        os.symlink(os.readlink(src_f), dst_f)
                        stats["hardlinked"] += 1
                    except OSError:
                        stats["skipped"] += 1
                    continue
                try:
                    os.link(src_f, dst_f)
                    stats["hardlinked"] += 1
                except OSError:
                    try:
                        shutil.copy2(src_f, dst_f)
                        stats["copied"] += 1
                    except OSError:
                        stats["skipped"] += 1

    # 1. Dependency packages (batteries, aesop, Qq, proofwidgets, importGraph, etc.)
    _overlay_tree(src_pool / ".lake" / "packages", dst_proj / ".lake" / "packages")

    # 2. Mathlib itself as a package inside project/.lake/packages/mathlib
    mathlib_dst = dst_proj / ".lake" / "packages" / "mathlib"
    _overlay_tree(src_pool / ".lake" / "build", mathlib_dst / ".lake" / "build")
    _overlay_tree(src_pool / "Mathlib", mathlib_dst / "Mathlib")
    for meta_fn in ("Mathlib.lean", "lakefile.lean", "lakefile.toml", "lake-manifest.json", "lean-toolchain"):
        sf = src_pool / meta_fn
        df = mathlib_dst / meta_fn
        if sf.is_file() and not df.exists():
            df.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(sf, df)
                stats["hardlinked"] += 1
            except OSError:
                shutil.copy2(sf, df)
                stats["copied"] += 1

    return stats


def warm_mathlib_pool(
    pools_dir: Path,
    t0_db_path: Path,
    *,
    lean_toolchain: str,
    mathlib_rev: str,
    timeout_s: float = 900.0,
    run_seed_oleans: bool = False,
) -> dict[str, Any]:
    """Clone Mathlib at pinned `mathlib_rev`, pull prebuilt `.olean` cache, and register pool."""
    t0 = time.perf_counter()
    tc_norm = normalize_toolchain_id(lean_toolchain)
    mrev = mathlib_rev.strip()
    pk = make_pool_key(tc_norm, mrev)
    target_dir = pool_dir_for_key(pools_dir, pk)
    init_t0_receipts_db(t0_db_path)

    existing = find_ready_pool_dir(t0_db_path, pools_dir, lean_toolchain=tc_norm, mathlib_rev=mrev)
    if existing is not None:
        oleans, sz = _measure_dir_oleans(existing)
        return {
            "ok": True,
            "pool_key": pk,
            "lean_toolchain": tc_norm,
            "mathlib_rev": mrev,
            "pool_dir": str(existing),
            "status": "ready",
            "cached": True,
            "olean_count": oleans,
            "size_bytes": sz,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }

    now = utcnow_iso()
    upsert_base_pool(
        t0_db_path,
        {
            "pool_key": pk,
            "lean_toolchain": tc_norm,
            "mathlib_rev": mrev,
            "pool_dir": str(target_dir),
            "status": "warming",
            "warmed_at_utc": now,
            "last_used_at_utc": now,
        },
    )

    env = _build_env()
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)
    target_dir.mkdir(parents=True, exist_ok=True)

    def _fail(msg: str) -> dict[str, Any]:
        upsert_base_pool(
            t0_db_path,
            {
                "pool_key": pk,
                "lean_toolchain": tc_norm,
                "mathlib_rev": mrev,
                "pool_dir": str(target_dir),
                "status": "failed",
                "error_summary": msg[:600],
            },
        )
        return {
            "ok": False,
            "pool_key": pk,
            "lean_toolchain": tc_norm,
            "mathlib_rev": mrev,
            "pool_dir": str(target_dir),
            "status": "failed",
            "error_summary": msg[:600],
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }

    # 1. Shallow clone mathlib4 at exact pinned commit SHA
    git_steps = (
        ["git", "init", "--quiet"],
        ["git", "fetch", "--depth=1", "--no-tags", MATHLIB_GIT_URL, mrev],
        ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
    )
    for cmd in git_steps:
        try:
            res = subprocess.run(cmd, cwd=str(target_dir), env=env, capture_output=True, text=True, timeout=min(300.0, timeout_s))
        except subprocess.TimeoutExpired:
            return _fail(f"git {cmd[1]} timed out while fetching mathlib {mrev[:12]}")
        if res.returncode != 0:
            return _fail(f"git {cmd[1]} failed: {(res.stderr or res.stdout).strip()[-400:]}")

    # 2. Fetch prebuilt .oleans from Mathlib's official Azure CDN cache (avoids 45-min local compile)
    try:
        cache_proc = subprocess.run(
            ["lake", "exe", "cache", "get"],
            cwd=str(target_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return _fail(f"lake exe cache get timed out after {int(timeout_s)}s")
    except FileNotFoundError:
        return _fail("lake binary not found in PATH / ELAN_HOME")

    if cache_proc.returncode != 0:
        return _fail(f"lake exe cache get failed: {(cache_proc.stderr or cache_proc.stdout).strip()[-400:]}")

    # 3. Optionally adopt .oleans into turbo-lean's shared machine CAS
    if run_seed_oleans:
        binary = find_turbo_lean_binary()
        if binary:
            try:
                subprocess.run(
                    [binary, "--no-telemetry", "seed-oleans", "--json", "--project-dir", str(target_dir)],
                    cwd=str(target_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
            except Exception:
                pass

    oleans, sz = _measure_dir_oleans(target_dir)
    if oleans == 0:
        return _fail("lake exe cache get completed but produced 0 .olean artifacts")

    done_at = utcnow_iso()
    upsert_base_pool(
        t0_db_path,
        {
            "pool_key": pk,
            "lean_toolchain": tc_norm,
            "mathlib_rev": mrev,
            "pool_dir": str(target_dir),
            "status": "ready",
            "olean_count": oleans,
            "size_bytes": sz,
            "warmed_at_utc": done_at,
            "last_used_at_utc": done_at,
            "error_summary": "",
        },
    )
    return {
        "ok": True,
        "pool_key": pk,
        "lean_toolchain": tc_norm,
        "mathlib_rev": mrev,
        "pool_dir": str(target_dir),
        "status": "ready",
        "cached": False,
        "olean_count": oleans,
        "size_bytes": sz,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
    }


def prune_pools(pools_dir: Path, t0_db_path: Path, *, max_bytes: int) -> dict[str, Any]:
    """LRU-evict oldest warmed pools when total disk footprint exceeds `max_bytes`."""
    pools = [p for p in list_base_pools(t0_db_path) if p["status"] == "ready"]
    # Sort oldest-used first for eviction
    pools.sort(key=lambda p: (p["last_used_at_utc"], p["pool_key"]))
    total_bytes = sum(int(p["size_bytes"]) for p in pools)
    evicted: list[str] = []
    freed = 0

    conn = _connect_rw(t0_db_path) if Path(t0_db_path).is_file() else None
    try:
        for p in pools:
            if total_bytes <= max_bytes:
                break
            pdir = Path(p["pool_dir"])
            if pdir.is_dir():
                shutil.rmtree(pdir, ignore_errors=True)
            if conn is not None:
                conn.execute("DELETE FROM t0_base_pools WHERE pool_key = ?", (p["pool_key"],))
            evicted.append(p["pool_key"])
            sz = int(p["size_bytes"])
            total_bytes -= sz
            freed += sz
        if conn is not None and evicted:
            conn.commit()
    finally:
        if conn is not None:
            conn.close()

    return {
        "evicted_pools": evicted,
        "evicted_count": len(evicted),
        "freed_bytes": freed,
        "remaining_bytes": max(0, total_bytes),
        "max_bytes": max_bytes,
    }
