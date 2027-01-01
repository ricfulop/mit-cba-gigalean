#!/usr/bin/env python3
"""Milestone 2 batch T0 corpus verification worker & Mathlib base-pool manager.

Examples:
  1. Verify a local Lean 4 repo/project immediately into gigalean_t0_receipts.db:
       python3 scripts/run_t0_corpus_worker.py --local-dir /path/to/repo --repo owner/repo

  2. Pre-warm top N (lean_toolchain, mathlib_rev) base pools from gigalean_t3_audit.db:
       python3 scripts/run_t0_corpus_worker.py --warm-pools 10 --pools-dir /mnt/gigalean-data/t0-pools

  3. Run batch T0 verification consuming prioritized unverified projects (local DB or remote API):
       python3 scripts/run_t0_corpus_worker.py --run-queue --max-projects 50 --require-sandbox
       python3 scripts/run_t0_corpus_worker.py --run-queue --api-url https://api.gigalean.org --api-key "$KEY"

  4. Inspect corpus T0 coverage metrics (cross-DB join of T3 + content-addressed T0 receipts):
       python3 scripts/run_t0_corpus_worker.py --coverage
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
_REPO_ROOT_STR = str(REPO_ROOT)
if _REPO_ROOT_STR in sys.path:
    sys.path.remove(_REPO_ROOT_STR)
sys.path.insert(0, _REPO_ROOT_STR)

from gigalean.common import read_json, utcnow_iso
from gigalean.t0_corpus import (
    T0_VERIFIER_STRATEGY_VERSION,
    ensure_official_toolchain_installed,
    init_t0_receipts_db,
    make_cslib_pool_key,
    make_pool_key,
    query_cone_receipt,
    query_t0_coverage,
    record_project_run,
    resolve_t0_receipts_db_path,
    select_unverified_t0_work_queue,
    verify_lake_project_t0,
)
from gigalean.t0_pools import (
    dep_build_cache_enabled,
    find_ready_cslib_pool_dir,
    find_ready_pool_dir,
    prune_pools,
    resolve_t0_dep_build_cache_dir,
    resolve_t0_pool_gcs_uri,
    resolve_t0_pools_dir,
    sync_all_dep_build_caches_with_gcs,
    warm_cslib_pool,
    warm_mathlib_pool,
)
from gigalean.t0_verifier import resolve_t0_state_dir
from gigalean.t3_audit import (
    audit_repo_directory,
    init_t3_audit_db,
    query_t3_summary,
    resolve_t3_db_path,
    upsert_repo_t3_audit,
)


def _detect_git_head(local_dir: Path) -> str | None:
    try:
        res = subprocess.run(
            ["git", "-C", str(local_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return None


_REL_PARENT_DEP_RE = re.compile(r'["\'](\.\./[^"\'\r\n]+)["\']')
_MUTABLE_LAKE_FILES: frozenset[str] = frozenset(
    {"lake-manifest.json", "lean-toolchain", "lakefile.toml", "lakefile.lean"}
)
_MATERIALIZE_SKIP_DIRS: frozenset[str] = frozenset({".git", ".lake", "build", ".gitmodules"})


def _norm_project_root(project_root: str | None) -> str:
    raw = str(project_root or "").replace("\\", "/").strip("/")
    if raw in ("", "."):
        return ""
    return raw


def _detect_relative_parent_deps(repo_dir: Path, project_root: str) -> list[str]:
    """Find safe in-repo sibling directories referenced via `../...` from `project_root`."""
    pr = _norm_project_root(project_root)
    if not pr:
        return []
    root_real = repo_dir.resolve()
    proj_dir = (root_real / pr).resolve()
    if not proj_dir.is_dir():
        return []

    raw_refs: list[str] = []
    manifest_p = proj_dir / "lake-manifest.json"
    if manifest_p.is_file():
        try:
            doc = json.loads(manifest_p.read_text(encoding="utf-8", errors="replace"))
            for pkg in doc.get("packages") or []:
                if isinstance(pkg, dict) and str(pkg.get("type") or "").lower() == "path":
                    dval = str(pkg.get("dir") or "").strip()
                    if dval.startswith(".."):
                        raw_refs.append(dval)
        except Exception:
            pass

    for lf_name in ("lakefile.toml", "lakefile.lean"):
        lf_p = proj_dir / lf_name
        if lf_p.is_file():
            try:
                txt = lf_p.read_text(encoding="utf-8", errors="replace")
                for m in _REL_PARENT_DEP_RE.finditer(txt):
                    raw_refs.append(m.group(1).strip())
            except OSError:
                pass

    resolved: list[str] = []
    seen: set[str] = set()
    for ref in raw_refs:
        cleaned = ref.replace("\\", "/").rstrip("/")
        if not cleaned:
            continue
        try:
            cand = (proj_dir / cleaned).resolve()
            rel = cand.relative_to(root_real).as_posix().strip("/")
        except ValueError:
            # Blocks escapes outside repository root
            continue
        if not rel or rel == ".":
            # Parent `../` dependency resolved to the repository root itself (e.g. `Blueprint/` -> `..`).
            if "." not in seen:
                seen.add(".")
                resolved.append(".")
            continue
        if rel == pr or rel.startswith(pr + "/"):
            continue
        if rel not in seen:
            seen.add(rel)
            resolved.append(rel)
    return resolved


def _copy_or_hardlink_tree(
    src_dir: Path,
    dst_dir: Path,
    *,
    skip_dirs: frozenset[str] = _MATERIALIZE_SKIP_DIRS,
) -> None:
    """Materialize `src_dir` into `dst_dir` skipping `.git`/`.lake`, copying mutable Lake metadata."""
    src_root = src_dir.resolve()
    dst_root = dst_dir
    dst_root.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src_root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        rel = Path(dirpath).relative_to(src_root)
        out_dir = dst_root / rel
        out_dir.mkdir(parents=True, exist_ok=True)
        for fn in filenames:
            sf = Path(dirpath) / fn
            df = out_dir / fn
            if df.exists() or df.is_symlink():
                continue
            if sf.is_symlink():
                try:
                    os.symlink(os.readlink(sf), df)
                except OSError:
                    pass
                continue
            if fn in _MUTABLE_LAKE_FILES:
                shutil.copy2(sf, df)
                continue
            try:
                os.link(sf, df)
            except OSError:
                shutil.copy2(sf, df)


def materialize_project_workdir(
    cache_repo_dir: Path,
    dest_dir: Path,
    project_root: str,
    *,
    extra_rel_dirs: list[str] | None = None,
) -> None:
    """Copy/hardlink only the files required for `project_root` into an isolated temp directory."""
    pr = _norm_project_root(project_root)
    src_root = cache_repo_dir.resolve()
    dst_root = dest_dir.resolve()
    dst_root.mkdir(parents=True, exist_ok=True)

    if not pr or (extra_rel_dirs and "." in extra_rel_dirs):
        _copy_or_hardlink_tree(src_root, dst_root)
        return

    # Copy inherited `lean-toolchain` and `lake-manifest.json` from ancestor directories.
    parts = pr.split("/")
    anc_dirs = [""] + ["/".join(parts[:i]) for i in range(1, len(parts))]
    for anc in anc_dirs:
        s_anc = (src_root / anc) if anc else src_root
        d_anc = (dst_root / anc) if anc else dst_root
        for fn in ("lean-toolchain", "lake-manifest.json"):
            sf = s_anc / fn
            if sf.is_file() and not sf.is_symlink():
                d_anc.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sf, d_anc / fn)

    # Materialize target project subtree itself (skipping `.git` & repo-committed `.lake`).
    src_proj = src_root / pr
    if src_proj.is_dir():
        _copy_or_hardlink_tree(src_proj, dst_root / pr)

    # Materialize any in-repo sibling directories referenced via `../...` path deps.
    for rel_dep in extra_rel_dirs or []:
        dep_norm = _norm_project_root(rel_dep)
        if not dep_norm:
            continue
        s_dep = src_root / dep_norm
        if s_dep.is_dir():
            _copy_or_hardlink_tree(s_dep, dst_root / dep_norm)


def _run_git(cmd: list[str], *, cwd: Path, timeout_s: float) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except subprocess.TimeoutExpired:
        return False, f"git {cmd[1] if len(cmd) > 1 else ''} timed out ({int(timeout_s)}s)"
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout).strip()[-400:]
    return True, ""


def _clone_full_project_at_sha(
    full_name: str,
    head_sha: str,
    dest_dir: Path,
    *,
    git_url: str | None = None,
    timeout_s: float = 300.0,
) -> str | None:
    remote = git_url or f"https://github.com/{full_name}.git"
    rev = head_sha.strip() or "HEAD"
    cmds = (
        ["git", "init", "--quiet"],
        ["git", "fetch", "--depth=1", "--no-tags", remote, rev],
        ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
    )
    for cmd in cmds:
        ok, err = _run_git(cmd, cwd=dest_dir, timeout_s=timeout_s)
        if not ok:
            return err
    return None


def _clone_sparse_project_at_sha(
    full_name: str,
    head_sha: str,
    dest_dir: Path,
    project_root: str,
    *,
    git_url: str | None = None,
    timeout_s: float = 300.0,
) -> tuple[str | None, str]:
    """Shallow partial-clone (`--filter=blob:none` + cone sparse-checkout) for monorepo subprojects.

    Returns `(error_or_None, checkout_mode)` where `checkout_mode` is `"sparse"` or `"full"`.
    Falls back cleanly if the Git server does not support partial clone filters.
    """
    pr = _norm_project_root(project_root)
    if not pr:
        return _clone_full_project_at_sha(full_name, head_sha, dest_dir, git_url=git_url, timeout_s=timeout_s), "full"

    remote = git_url or f"https://github.com/{full_name}.git"
    rev = head_sha.strip() or "HEAD"

    ok, err = _run_git(["git", "init", "--quiet"], cwd=dest_dir, timeout_s=timeout_s)
    if not ok:
        return err, "sparse"
    ok, err = _run_git(["git", "remote", "add", "origin", remote], cwd=dest_dir, timeout_s=timeout_s)
    if not ok:
        return err, "sparse"
    ok, err = _run_git(["git", "sparse-checkout", "init", "--cone"], cwd=dest_dir, timeout_s=timeout_s)
    if not ok:
        # Older git without sparse-checkout cone: fall back to full shallow clone
        shutil.rmtree(dest_dir / ".git", ignore_errors=True)
        return _clone_full_project_at_sha(full_name, head_sha, dest_dir, git_url=git_url, timeout_s=timeout_s), "full"
    ok, err = _run_git(["git", "sparse-checkout", "set", pr], cwd=dest_dir, timeout_s=timeout_s)
    if not ok:
        shutil.rmtree(dest_dir / ".git", ignore_errors=True)
        return _clone_full_project_at_sha(full_name, head_sha, dest_dir, git_url=git_url, timeout_s=timeout_s), "full"

    # Try partial-clone blobless fetch first; transparently retry without `--filter` if unsupported
    ok, err = _run_git(
        ["git", "fetch", "--depth=1", "--no-tags", "--filter=blob:none", "origin", rev],
        cwd=dest_dir,
        timeout_s=timeout_s,
    )
    if not ok:
        ok, err = _run_git(
            ["git", "fetch", "--depth=1", "--no-tags", "origin", rev],
            cwd=dest_dir,
            timeout_s=timeout_s,
        )
        if not ok:
            return err, "sparse"

    ok, err = _run_git(["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"], cwd=dest_dir, timeout_s=timeout_s)
    if not ok:
        return err, "sparse"
    return None, "sparse"


class RepoCheckoutCache:
    """Thread-safe LRU cache of `(repo, head_sha)` checkouts with incremental sparse-checkout.

    Eliminates redundant full clones on multi-subproject monorepos:
      - First subproject in `(repo, head_sha)` initializes a single shallow sparse checkout
        (fetching only blobs under `project_root` plus ancestor metadata).
      - Sibling subprojects reuse the same `.git` object store via `git sparse-checkout add`.
      - Relative `../` local path dependencies declared in `lakefile` / `lake-manifest.json`
        are automatically expanded into the sparse checkout before materializing each thread's
        tiny isolated workdir.
    """

    def __init__(
        self,
        cache_dir: Path,
        *,
        max_repos: int = 16,
        enable_sparse: bool = True,
    ) -> None:
        self.cache_dir = Path(cache_dir).resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_repos = max(1, int(max_repos))
        self.enable_sparse = bool(enable_sparse)
        self._guard = threading.Lock()
        self._entries: dict[tuple[str, str], dict[str, Any]] = {}
        self.stats: dict[str, int] = {"clones": 0, "cache_hits": 0, "sparse_adds": 0}

    def _entry_dir(self, full_name: str, head_sha: str) -> Path:
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", full_name).strip("_")[:60] or "repo"
        digest = hashlib.sha256(f"{full_name}|{head_sha}".encode("utf-8")).hexdigest()[:16]
        return self.cache_dir / f"{slug}__{digest}"

    def _evict_if_needed_locked(self, protect_key: tuple[str, str]) -> None:
        while len(self._entries) > self.max_repos:
            candidates = [
                (meta["last_used"], key)
                for key, meta in self._entries.items()
                if key != protect_key and meta["active_readers"] == 0 and not meta["lock"].locked()
            ]
            if not candidates:
                break
            candidates.sort(key=lambda t: t[0])
            _, victim_key = candidates[0]
            victim = self._entries.pop(victim_key, None)
            if victim is not None:
                shutil.rmtree(victim["dir"], ignore_errors=True)

    def prepare_workdir(
        self,
        full_name: str,
        head_sha: str,
        project_root: str,
        dest_dir: Path,
        *,
        git_url: str | None = None,
        timeout_s: float = 300.0,
    ) -> str | None:
        """Ensure `(full_name, head_sha, project_root)` is cached and materialize into `dest_dir`."""
        pr = _norm_project_root(project_root)
        key = (full_name.strip(), head_sha.strip())

        with self._guard:
            entry = self._entries.get(key)
            if entry is None:
                entry = {
                    "dir": self._entry_dir(key[0], key[1]),
                    "lock": threading.Lock(),
                    "ready": False,
                    "mode": "full",
                    "roots": set(),
                    "active_readers": 0,
                    "last_used": time.monotonic(),
                }
                self._entries[key] = entry
                self._evict_if_needed_locked(key)
            entry["active_readers"] += 1
            entry["last_used"] = time.monotonic()

        try:
            with entry["lock"]:
                repo_dir: Path = entry["dir"]
                if not entry["ready"] or not (repo_dir / ".git").is_dir():
                    shutil.rmtree(repo_dir, ignore_errors=True)
                    repo_dir.mkdir(parents=True, exist_ok=True)
                    if self.enable_sparse and pr:
                        err, mode = _clone_sparse_project_at_sha(
                            full_name,
                            head_sha,
                            repo_dir,
                            pr,
                            git_url=git_url,
                            timeout_s=timeout_s,
                        )
                    else:
                        err = _clone_full_project_at_sha(
                            full_name,
                            head_sha,
                            repo_dir,
                            git_url=git_url,
                            timeout_s=timeout_s,
                        )
                        mode = "full"
                    if err is not None:
                        shutil.rmtree(repo_dir, ignore_errors=True)
                        entry["ready"] = False
                        return err
                    entry["ready"] = True
                    entry["mode"] = mode
                    entry["roots"] = {pr} if (mode == "sparse" and pr) else set()
                    with self._guard:
                        self.stats["clones"] += 1
                else:
                    with self._guard:
                        self.stats["cache_hits"] += 1
                    if entry["mode"] == "sparse":
                        if not pr:
                            ok, err = _run_git(["git", "sparse-checkout", "disable"], cwd=repo_dir, timeout_s=timeout_s)
                            if not ok:
                                return err
                            entry["mode"] = "full"
                        elif pr not in entry["roots"]:
                            ok, err = _run_git(
                                ["git", "sparse-checkout", "add", pr],
                                cwd=repo_dir,
                                timeout_s=timeout_s,
                            )
                            if not ok:
                                return err
                            entry["roots"].add(pr)
                            with self._guard:
                                self.stats["sparse_adds"] += 1

                # Expand sparse checkout for any relative `../` local path dependencies (up to depth 2).
                extra_deps: list[str] = []
                if pr:
                    seen_deps: set[str] = set()
                    frontier = [pr]
                    for _depth in range(2):
                        next_frontier: list[str] = []
                        for cur_dir in frontier:
                            for rel_dep in _detect_relative_parent_deps(repo_dir, cur_dir):
                                if rel_dep in seen_deps:
                                    continue
                                seen_deps.add(rel_dep)
                                extra_deps.append(rel_dep)
                                if rel_dep == ".":
                                    if entry["mode"] == "sparse":
                                        ok, _err = _run_git(
                                            ["git", "sparse-checkout", "disable"],
                                            cwd=repo_dir,
                                            timeout_s=timeout_s,
                                        )
                                        if ok:
                                            entry["mode"] = "full"
                                    continue
                                next_frontier.append(rel_dep)
                                if entry["mode"] == "sparse" and rel_dep not in entry["roots"]:
                                    ok, _err = _run_git(
                                        ["git", "sparse-checkout", "add", rel_dep],
                                        cwd=repo_dir,
                                        timeout_s=timeout_s,
                                    )
                                    if ok:
                                        entry["roots"].add(rel_dep)
                                        with self._guard:
                                            self.stats["sparse_adds"] += 1
                        if not next_frontier:
                            break
                        frontier = next_frontier

                # Materialize into the caller's isolated temp dir while holding the per-repo lock
                # so concurrent `git sparse-checkout add` calls never race with directory traversal.
                materialize_project_workdir(
                    repo_dir,
                    dest_dir,
                    pr,
                    extra_rel_dirs=extra_deps,
                )
                return None
        finally:
            with self._guard:
                entry["active_readers"] = max(0, entry["active_readers"] - 1)
                entry["last_used"] = time.monotonic()

    def close(self) -> None:
        with self._guard:
            entries = list(self._entries.values())
            self._entries.clear()
        for entry in entries:
            shutil.rmtree(entry["dir"], ignore_errors=True)
        shutil.rmtree(self.cache_dir, ignore_errors=True)


def _fetch_remote_queue(
    api_url: str,
    *,
    limit: int,
    toolchain: str | None = None,
    api_key: str | None = None,
    shard_index: int | None = None,
    shard_count: int = 1,
    max_priority_lane: int | None = None,
    min_project_files: int | None = None,
    max_project_files: int | None = None,
    timeout_s: float = 90.0,
    max_retries: int = 6,
) -> list[dict[str, Any]]:
    base = api_url.rstrip("/")
    params: dict[str, str] = {"limit": str(limit)}
    if toolchain:
        params["toolchain"] = toolchain
    if shard_count > 1 and shard_index is not None:
        params["shard_index"] = str(int(shard_index))
        params["shard_count"] = str(int(shard_count))
    if max_priority_lane is not None:
        params["max_priority_lane"] = str(int(max_priority_lane))
    if min_project_files is not None and int(min_project_files) > 0:
        params["min_project_files"] = str(int(min_project_files))
    if max_project_files is not None and int(max_project_files) > 0:
        params["max_project_files"] = str(int(max_project_files))
    url = f"{base}/api/v1/t0/queue?{urllib.parse.urlencode(params)}"
    headers = {"User-Agent": "gigalean-t0-corpus-worker/1.0"}
    if api_key:
        headers["X-GigaLean-Key"] = api_key
    eff_retries = max(1, int(max_retries))
    eff_timeout = max(5.0, float(timeout_s))
    attempt = 0
    while True:
        attempt += 1
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
                doc = json.loads(resp.read().decode("utf-8"))
            return list(doc.get("queue") or [])
        except urllib.error.HTTPError as exc:
            if exc.code in (408, 429, 500, 502, 503, 504) and attempt < eff_retries:
                backoff = min(30.0, 2.0 * (2 ** (attempt - 1))) + random.uniform(0.0, 1.5)
                print(
                    f"[t0-worker] /api/v1/t0/queue HTTP {exc.code} (attempt {attempt}/{eff_retries}); retrying in {backoff:.1f}s...",
                    flush=True,
                )
                time.sleep(backoff)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt < eff_retries:
                backoff = min(30.0, 2.0 * (2 ** (attempt - 1))) + random.uniform(0.0, 1.5)
                print(
                    f"[t0-worker] /api/v1/t0/queue transient error ({exc!r}, attempt {attempt}/{eff_retries}); retrying in {backoff:.1f}s...",
                    flush=True,
                )
                time.sleep(backoff)
                continue
            raise


def _push_receipts_remote(
    api_url: str,
    *,
    api_key: str,
    receipts: list[dict[str, Any]],
    chunk_size: int = 250,
    max_retries: int = 4,
) -> dict[str, Any]:
    """Push verified cone receipts in deduplicated chunks (`shared_receipts`) with retry on transient errors."""
    if not receipts:
        return {"ok": True, "accepted": 0, "rejected": 0, "chunks": 0}
    url = f"{api_url.rstrip('/')}/api/v1/t0/receipts"
    eff_chunk = max(1, min(int(chunk_size), 2000))
    total_accepted = 0
    total_rejected = 0
    chunks_sent = 0
    last_resp: dict[str, Any] = {}

    for start in range(0, len(receipts), eff_chunk):
        batch = receipts[start : start + eff_chunk]
        shared: dict[str, dict[str, Any]] = {}
        slim_items: list[dict[str, Any]] = []
        for rec in batch:
            item = dict(rec)
            rcpt_obj = item.get("receipt")
            rb3 = str(item.get("receipt_blake3") or (rcpt_obj.get("receipt_blake3") if isinstance(rcpt_obj, dict) else "") or "").strip()
            if isinstance(rcpt_obj, dict) and rb3:
                shared.setdefault(rb3, rcpt_obj)
                item["receipt_blake3"] = rb3
                item.pop("receipt", None)
            slim_items.append(item)

        payload_obj: dict[str, Any] = {"receipts": slim_items}
        if shared:
            payload_obj["shared_receipts"] = shared
        body = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8")

        attempt = 0
        while True:
            attempt += 1
            req = urllib.request.Request(
                url,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "X-GigaLean-Key": api_key,
                    "User-Agent": "gigalean-t0-corpus-worker/1.0",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    last_resp = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503, 504) and attempt < max_retries:
                    time.sleep(min(20.0, 1.5 * (2 ** (attempt - 1))))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                if attempt < max_retries:
                    time.sleep(min(20.0, 1.5 * (2 ** (attempt - 1))))
                    continue
                raise

        chunks_sent += 1
        total_accepted += int(last_resp.get("accepted") or 0)
        total_rejected += int(last_resp.get("rejected") or 0)

    return {
        "ok": total_rejected == 0,
        "accepted": total_accepted,
        "rejected": total_rejected,
        "chunks": chunks_sent,
    }


def _push_project_runs_remote(
    api_url: str,
    *,
    api_key: str,
    runs: list[dict[str, Any]],
    chunk_size: int = 100,
    max_retries: int = 3,
) -> dict[str, Any]:
    """Push per-(repo, project_root, head_sha) run outcomes so failed SHAs enter cooldown."""
    if not runs:
        return {"ok": True, "accepted": 0, "rejected": 0, "chunks": 0}
    url = f"{api_url.rstrip('/')}/api/v1/t0/project-runs"
    eff_chunk = max(1, min(int(chunk_size), 500))
    total_accepted = 0
    total_rejected = 0
    chunks_sent = 0

    for start in range(0, len(runs), eff_chunk):
        batch = runs[start : start + eff_chunk]
        body = json.dumps({"runs": batch}, separators=(",", ":")).encode("utf-8")
        attempt = 0
        while True:
            attempt += 1
            req = urllib.request.Request(
                url,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "X-GigaLean-Key": api_key,
                    "User-Agent": "gigalean-t0-corpus-worker/1.0",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    last_resp = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                if exc.code in (404, 405):
                    # Backwards-compatible with older API servers without /api/v1/t0/project-runs
                    return {"ok": False, "unsupported": True, "accepted": total_accepted, "rejected": total_rejected}
                if exc.code in (429, 500, 502, 503, 504) and attempt < max_retries:
                    time.sleep(min(15.0, 1.5 * (2 ** (attempt - 1))))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                if attempt < max_retries:
                    time.sleep(min(15.0, 1.5 * (2 ** (attempt - 1))))
                    continue
                raise
        chunks_sent += 1
        total_accepted += int(last_resp.get("accepted") or 0)
        total_rejected += int(last_resp.get("rejected") or 0)

    return {
        "ok": total_rejected == 0,
        "accepted": total_accepted,
        "rejected": total_rejected,
        "chunks": chunks_sent,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="GigaLean Milestone 2: Pre-warmed Mathlib pools & batch content-addressed T0 kernel verifier."
    )
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="GigaLean repository root.")
    parser.add_argument("--t3-db", type=Path, default=None, help="Path to gigalean_t3_audit.db.")
    parser.add_argument("--t0-db", type=Path, default=None, help="Path to gigalean_t0_receipts.db.")
    parser.add_argument("--state-dir", type=Path, default=None, help="T0 signing key & verifier state dir.")
    parser.add_argument("--pools-dir", type=Path, default=None, help="Pre-warmed Mathlib .olean pools dir.")
    parser.add_argument(
        "--pool-gcs-uri",
        type=str,
        default=os.environ.get("GIGALEAN_T0_POOL_GCS_URI", ""),
        help="Optional GCS bucket/prefix URI (e.g. gs://yoloneer-gigalean-t0-pools) for shared Mathlib base pool caching.",
    )

    # Action modes
    parser.add_argument("--local-dir", type=Path, default=None, help="Audit & T0-verify a local Lean 4 repo checkout.")
    parser.add_argument("--repo", type=str, default=None, help="owner/repo label for --local-dir.")
    parser.add_argument("--project-root", type=str, default=None, help="Optional subproject root within --local-dir.")
    parser.add_argument("--head-sha", type=str, default=None, help="Optional commit SHA for --local-dir.")
    parser.add_argument("--warm-pools", type=int, default=0, help="Pre-warm top N Mathlib pools from t3_audit.db.")
    parser.add_argument("--warm-cslib-pools", type=int, default=0, help="Pre-warm top N CSLib overlay pools atop Mathlib from t3_audit.db.")
    parser.add_argument("--seed-oleans", action="store_true", help="Also seed turbo-lean CAS after warming a pool.")
    parser.add_argument("--prune-pools-gb", type=float, default=0.0, help="LRU-evict pools above this size cap (GiB).")
    parser.add_argument("--run-queue", action="store_true", help="Consume prioritized unverified T0 queue and verify projects.")
    parser.add_argument("--coverage", action="store_true", help="Print cross-DB T0 coverage report JSON.")

    # Queue & execution options
    parser.add_argument("--api-url", type=str, default=None, help="Optional remote GigaLean API URL for queue pull & receipt push.")
    parser.add_argument("--api-key", type=str, default=os.environ.get("GIGALEAN_API_KEY", ""), help="API key for POST /api/v1/t0/receipts.")
    parser.add_argument("--max-projects", type=int, default=20, help="Maximum projects per batch in --run-queue mode.")
    parser.add_argument("--shard-index", type=int, default=None, help="Zero-based pool-affine shard index for distributed Spot workers.")
    parser.add_argument("--shard-count", type=int, default=1, help="Total number of distributed shards (default: 1).")
    parser.add_argument("--concurrency", type=int, default=1, help="Parallel project worker threads inside this VM (e.g. 10 on 60-vCPU Spot).")
    parser.add_argument("--auto-install-toolchains", action="store_true", help="Allow on-demand `elan toolchain install` for official leanprover/lean4 releases.")
    parser.add_argument("--auto-warm-pools", action="store_true", help="Automatically warm a Mathlib .olean base pool before verifying its first project.")
    parser.add_argument("--drain", action="store_true", help="Keep pulling batches for this shard until empty (or --max-runtime-min / SIGTERM).")
    parser.add_argument("--max-runtime-min", type=float, default=0.0, help="Optional soft runtime deadline in minutes for graceful exit.")
    parser.add_argument("--toolchain", type=str, default=None, help="Filter queue to a specific Lean toolchain.")
    parser.add_argument("--max-priority-lane", type=int, default=None, choices=(0, 1, 2, 3), help="Optional upper priority lane bound (e.g. 2 drains Lanes 0-2 first).")
    parser.add_argument("--min-project-files", type=int, default=None, help="Optional lower bound on t0_eligible_files per single Lake project (e.g. 2001 for Wave 2 giant repos).")
    parser.add_argument("--max-project-files", type=int, default=None, help="Optional upper bound on t0_eligible_files per single Lake project (e.g. 2000).")
    parser.add_argument("--build-chunk-size", type=int, default=None, help="Optional max target modules per Lane 2 lake build chunk (default: 128).")
    parser.add_argument("--installed-only", action="store_true", help="Only pick projects whose toolchain is installed locally.")
    parser.add_argument("--require-sandbox", action="store_true", help="Fail closed unless bwrap OS sandbox is available.")
    parser.add_argument("--max-memory-mb", type=int, default=4096, help="Memory budget per project build (MiB).")
    parser.add_argument("--timeout-s", type=float, default=300.0, help="Per-project T0 timeout in seconds.")
    parser.add_argument("--no-mathlib-cache", action="store_true", help="Disable `lake exe cache get` fallback on pool miss.")
    parser.add_argument("--no-header-snapshots", action="store_true", help="Disable Lean 4.35+ shared header snapshots during pool warming and Lane 2 builds.")
    parser.add_argument("--no-sparse-checkout", action="store_true", help="Disable partial-clone sparse checkout in the shared per-VM repo cache.")
    parser.add_argument("--compiled-types-db", type=Path, default=None, help="Optional compiled_types.db path to populate with elaborated CSLib .olean types when warming CSLib pools.")
    parser.add_argument("--dry-run", action="store_true", help="List selected queue / pools without executing Lean.")
    parser.add_argument("--nice", type=int, default=10, help="POSIX niceness for background worker runs.")
    args = parser.parse_args(argv)

    if args.nice > 0 and hasattr(os, "nice"):
        try:
            os.nice(args.nice)
        except OSError:
            pass

    repo_root = args.root.resolve()
    t3_db = resolve_t3_db_path(repo_root, explicit=args.t3_db)
    t0_db = resolve_t0_receipts_db_path(repo_root, t3_db_path=t3_db, explicit=args.t0_db)
    state_dir = (args.state_dir.resolve() if args.state_dir else resolve_t0_state_dir(repo_root))
    pools_dir = resolve_t0_pools_dir(repo_root, explicit=args.pools_dir)
    try:
        pool_gcs_uri = resolve_t0_pool_gcs_uri(args.pool_gcs_uri)
    except ValueError as exc:
        parser.error(str(exc))
    if pool_gcs_uri:
        os.environ["GIGALEAN_T0_POOL_GCS_URI"] = pool_gcs_uri
    compiled_types_db = args.compiled_types_db.resolve() if args.compiled_types_db else None

    ran_any = False

    # Mode 1: Local directory audit + T0 verify
    if args.local_dir is not None:
        ran_any = True
        local_dir = args.local_dir.resolve()
        if not local_dir.is_dir():
            parser.error(f"--local-dir not found: {local_dir}")
        full_name = (args.repo or local_dir.name).strip()
        head_sha = args.head_sha or _detect_git_head(local_dir)
        report = audit_repo_directory(local_dir, full_name=full_name, head_sha=head_sha)
        init_t3_audit_db(t3_db)
        upsert_repo_t3_audit(t3_db, report)
        init_t0_receipts_db(t0_db)

        target_roots = (
            [args.project_root.strip("/")]
            if args.project_root is not None
            else [str(p["project_root"]) for p in report.get("projects", [])]
        )
        runs: list[dict[str, Any]] = []
        for pr in target_roots:
            res = verify_lake_project_t0(
                local_dir,
                full_name=full_name,
                project_root=pr,
                head_sha=head_sha,
                t0_db_path=t0_db,
                state_dir=state_dir,
                pools_dir=pools_dir,
                audit_report=report,
                require_sandbox=args.require_sandbox,
                max_memory_mb=args.max_memory_mb,
                timeout_s=args.timeout_s,
                fetch_mathlib_cache=not args.no_mathlib_cache,
                use_header_snapshots=not args.no_header_snapshots,
            )
            runs.append(res)
        print(
            json.dumps(
                {
                    "repo": full_name,
                    "head_sha": head_sha or "",
                    "t3_db": str(t3_db),
                    "t0_db": str(t0_db),
                    "runs": runs,
                },
                indent=2,
            )
        )

    # Mode 2: Pre-warm top N Mathlib pools
    if args.warm_pools > 0:
        ran_any = True
        summ = query_t3_summary(t3_db, top_pools=max(args.warm_pools * 2, 20))
        candidates = [
            p
            for p in summ.get("top_toolchain_pools", [])
            if p.get("mathlib_rev") and p.get("lean_toolchain")
        ][: args.warm_pools]
        if args.dry_run:
            print(json.dumps({"dry_run": True, "pools_to_warm": candidates}, indent=2))
        else:
            warmed: list[dict[str, Any]] = []
            for p in candidates:
                print(
                    f"[t0-pools] Warming {p['lean_toolchain']} @ mathlib {str(p['mathlib_rev'])[:12]} "
                    f"({p['t0_eligible_files']} eligible files across {p['projects']} projects)...",
                    flush=True,
                )
                wres = warm_mathlib_pool(
                    pools_dir,
                    t0_db,
                    lean_toolchain=str(p["lean_toolchain"]),
                    mathlib_rev=str(p["mathlib_rev"]),
                    timeout_s=max(600.0, args.timeout_s),
                    run_seed_oleans=args.seed_oleans,
                    warm_header_snapshots=not args.no_header_snapshots,
                    gcs_cache_uri=pool_gcs_uri,
                )
                warmed.append(wres)
            print(json.dumps({"warmed": warmed}, indent=2))

    # Mode 2b: Pre-warm top N CSLib overlay pools atop their pinned Mathlib pools
    if args.warm_cslib_pools > 0:
        ran_any = True
        summ = query_t3_summary(t3_db, top_pools=max(args.warm_cslib_pools * 2, 20))
        candidates = [
            p
            for p in summ.get("top_cslib_pools", [])
            if p.get("cslib_rev") and p.get("lean_toolchain")
        ][: args.warm_cslib_pools]
        if args.dry_run:
            print(json.dumps({"dry_run": True, "cslib_pools_to_warm": candidates}, indent=2))
        else:
            warmed_cslib: list[dict[str, Any]] = []
            for p in candidates:
                print(
                    f"[t0-pools] Warming CSLib {p['lean_toolchain']} @ cslib {str(p['cslib_rev'])[:12]} "
                    f"({p['t0_eligible_files']} eligible files across {p['projects']} projects)...",
                    flush=True,
                )
                wres = warm_cslib_pool(
                    pools_dir,
                    t0_db,
                    lean_toolchain=str(p["lean_toolchain"]),
                    cslib_rev=str(p["cslib_rev"]),
                    mathlib_rev=p.get("mathlib_rev"),
                    timeout_s=max(900.0, args.timeout_s),
                    run_seed_oleans=args.seed_oleans,
                    warm_header_snapshots=not args.no_header_snapshots,
                    compiled_types_db=compiled_types_db,
                    gcs_cache_uri=pool_gcs_uri,
                )
                warmed_cslib.append(wres)
            print(json.dumps({"warmed_cslib": warmed_cslib}, indent=2))

    # Mode 3: Prune pools above disk budget
    if args.prune_pools_gb > 0:
        ran_any = True
        pres = prune_pools(pools_dir, t0_db, max_bytes=int(args.prune_pools_gb * (1024**3)))
        print(json.dumps(pres, indent=2))

    # Mode 4: Batch queue worker (supports pool-affine sharding, concurrency, auto-warm, and Spot SIGTERM)
    if args.run_queue:
        ran_any = True
        init_t0_receipts_db(t0_db)
        eff_shard_count = max(1, int(args.shard_count))
        eff_shard_index = args.shard_index
        if eff_shard_count > 1 and eff_shard_index is None:
            parser.error("--shard-index is required when --shard-count > 1")
        if eff_shard_index is not None and (eff_shard_index < 0 or eff_shard_index >= eff_shard_count):
            parser.error(f"--shard-index {eff_shard_index} out of range [0, {eff_shard_count - 1}]")

        def _pull_queue_batch() -> list[dict[str, Any]]:
            if args.api_url:
                return _fetch_remote_queue(
                    args.api_url,
                    limit=args.max_projects,
                    toolchain=args.toolchain,
                    api_key=args.api_key or None,
                    shard_index=eff_shard_index,
                    shard_count=eff_shard_count,
                    max_priority_lane=args.max_priority_lane,
                    min_project_files=args.min_project_files,
                    max_project_files=args.max_project_files,
                )
            return select_unverified_t0_work_queue(
                t3_db,
                t0_db,
                limit=args.max_projects,
                toolchain=args.toolchain,
                prefer_warmed_pools=True,
                installed_toolchains_only=args.installed_only,
                shard_index=eff_shard_index,
                shard_count=eff_shard_count,
                max_priority_lane=args.max_priority_lane,
                min_project_files=args.min_project_files,
                max_project_files=args.max_project_files,
            )

        if args.dry_run:
            queue = _pull_queue_batch()
            print(
                json.dumps(
                    {
                        "dry_run": True,
                        "shard_index": eff_shard_index,
                        "shard_count": eff_shard_count,
                        "count": len(queue),
                        "queue": queue,
                    },
                    indent=2,
                )
            )
        else:
            stop_event = threading.Event()
            prev_sigterm = signal.getsignal(signal.SIGTERM)
            prev_sigint = signal.getsignal(signal.SIGINT)

            def _handle_stop(signum: int, _frame: Any) -> None:
                if not stop_event.is_set():
                    print(
                        f"[t0-worker] Received signal {signum} (preemption/shutdown) — draining in-flight receipts and stopping cleanly...",
                        flush=True,
                    )
                    stop_event.set()

            try:
                signal.signal(signal.SIGTERM, _handle_stop)
                signal.signal(signal.SIGINT, _handle_stop)
            except ValueError:
                pass

            repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
            git_urls = {
                r["full_name"]: r.get("git_url")
                for r in repos_doc.get("repositories", [])
                if isinstance(r, dict) and r.get("full_name")
            }
            concurrency = max(1, int(args.concurrency))
            cpu_cnt = max(1, int(os.cpu_count() or 1))
            lean_threads = max(2, cpu_cnt // concurrency) if concurrency > 1 else None
            deadline_mono = (time.monotonic() + float(args.max_runtime_min) * 60.0) if args.max_runtime_min > 0 else None

            pool_locks_guard = threading.Lock()
            pool_locks: dict[str, threading.Lock] = {}
            failed_pools: set[str] = set()
            print_lock = threading.Lock()
            worker_label = f"{socket.gethostname()}:{os.getpid()}"

            try:
                repo_cache_max = max(1, int(os.environ.get("GIGALEAN_T0_REPO_CACHE_MAX", "16")))
            except ValueError:
                repo_cache_max = 16
            repo_cache = RepoCheckoutCache(
                state_dir / f"repo-cache-{os.getpid()}",
                max_repos=repo_cache_max,
                enable_sparse=not args.no_sparse_checkout,
            )

            try:
                circuit_breaker_limit = max(0, int(os.environ.get("GIGALEAN_T0_MONOREPO_CIRCUIT_BREAKER", "8")))
            except ValueError:
                circuit_breaker_limit = 8
            breaker_lock = threading.Lock()
            repo_streaks: dict[tuple[str, str], dict[str, Any]] = {}

            pending_runs_lock = threading.Lock()
            pending_project_runs: list[dict[str, Any]] = []
            project_runs_endpoint_supported = True

            def _flush_pending_project_runs(*, force: bool = False) -> None:
                nonlocal project_runs_endpoint_supported
                if not (args.api_url and args.api_key and project_runs_endpoint_supported):
                    return
                with pending_runs_lock:
                    if not pending_project_runs or (not force and len(pending_project_runs) < 20):
                        return
                    batch = list(pending_project_runs)
                    pending_project_runs.clear()
                try:
                    res_push = _push_project_runs_remote(
                        args.api_url,
                        api_key=args.api_key,
                        runs=batch,
                    )
                    if res_push.get("unsupported"):
                        project_runs_endpoint_supported = False
                except Exception as pexc:
                    with print_lock:
                        print(f"    -> WARN remote project-runs push failed: {pexc}", flush=True)

            def _enqueue_project_run(run_rec: dict[str, Any]) -> None:
                if not (args.api_url and args.api_key and project_runs_endpoint_supported):
                    return
                is_heavy_run = (
                    args.min_project_files is not None
                    or int(run_rec.get("files_eligible") or 0) >= 1000
                    or float(run_rec.get("elapsed_sec") or 0.0) >= 60.0
                )
                should_flush = False
                with pending_runs_lock:
                    pending_project_runs.append(run_rec)
                    should_flush = is_heavy_run or len(pending_project_runs) >= 20
                if should_flush:
                    _flush_pending_project_runs(force=True)

            def _maybe_warm_pool(tc: str, mrev: str | None) -> None:
                if not args.auto_warm_pools or not mrev or not tc:
                    return
                pk = make_pool_key(tc, mrev)
                if pk in failed_pools:
                    return
                if find_ready_pool_dir(t0_db, pools_dir, lean_toolchain=tc, mathlib_rev=mrev) is not None:
                    return
                with pool_locks_guard:
                    lock = pool_locks.setdefault(pk, threading.Lock())
                with lock:
                    if pk in failed_pools:
                        return
                    if find_ready_pool_dir(t0_db, pools_dir, lean_toolchain=tc, mathlib_rev=mrev) is not None:
                        return
                    if args.auto_install_toolchains:
                        inst_ok, inst_err = ensure_official_toolchain_installed(tc, timeout_s=min(300.0, args.timeout_s))
                        if not inst_ok:
                            failed_pools.add(pk)
                            with print_lock:
                                print(f"[t0-pools] Skip warm {pk}: {inst_err}", flush=True)
                            return
                    with print_lock:
                        print(f"[t0-pools] Auto-warming {tc} @ mathlib {mrev[:12]}...", flush=True)
                    wres = warm_mathlib_pool(
                        pools_dir,
                        t0_db,
                        lean_toolchain=tc,
                        mathlib_rev=mrev,
                        timeout_s=max(600.0, args.timeout_s),
                        run_seed_oleans=args.seed_oleans,
                        warm_header_snapshots=not args.no_header_snapshots,
                        gcs_cache_uri=pool_gcs_uri,
                    )
                    if not wres.get("ok"):
                        failed_pools.add(pk)
                        with print_lock:
                            print(f"[t0-pools] WARN pool warm failed for {pk}: {wres.get('error_summary', '')[:160]}", flush=True)
                    elif wres.get("gcs_hit"):
                        with print_lock:
                            print(
                                f"[t0-pools] Restored {tc} @ mathlib {mrev[:12]} from GCS in "
                                f"{wres.get('gcs_restore_sec', wres.get('elapsed_sec', 0))}s "
                                f"({wres.get('olean_count', 0)} .oleans)",
                                flush=True,
                            )
                    elif wres.get("gcs_upload"):
                        ul = wres["gcs_upload"]
                        ul_state = (
                            "uploaded"
                            if ul.get("uploaded")
                            else ("already_exists" if ul.get("already_exists") else f"err:{str(ul.get('error', ''))[:80]}")
                        )
                        with print_lock:
                            print(
                                f"[t0-pools] Warmed {tc} @ mathlib {mrev[:12]} in {wres.get('elapsed_sec', 0)}s "
                                f"({wres.get('olean_count', 0)} .oleans; gcs={ul_state})",
                                flush=True,
                            )

            def _maybe_warm_cslib_pool(tc: str, mrev: str | None, crev: str | None) -> None:
                if not args.auto_warm_pools or not crev or not tc:
                    return
                cpk = make_cslib_pool_key(tc, mrev, crev)
                if cpk in failed_pools:
                    return
                if (
                    find_ready_cslib_pool_dir(
                        t0_db,
                        pools_dir,
                        lean_toolchain=tc,
                        cslib_rev=crev,
                        mathlib_rev=mrev,
                    )
                    is not None
                ):
                    return
                with pool_locks_guard:
                    lock = pool_locks.setdefault(cpk, threading.Lock())
                with lock:
                    if cpk in failed_pools:
                        return
                    if (
                        find_ready_cslib_pool_dir(
                            t0_db,
                            pools_dir,
                            lean_toolchain=tc,
                            cslib_rev=crev,
                            mathlib_rev=mrev,
                        )
                        is not None
                    ):
                        return
                    if args.auto_install_toolchains:
                        inst_ok, inst_err = ensure_official_toolchain_installed(tc, timeout_s=min(300.0, args.timeout_s))
                        if not inst_ok:
                            failed_pools.add(cpk)
                            with print_lock:
                                print(f"[t0-pools] Skip CSLib warm {cpk}: {inst_err}", flush=True)
                            return
                    with print_lock:
                        print(f"[t0-pools] Auto-warming CSLib overlay {tc} @ cslib {crev[:12]}...", flush=True)
                    wres = warm_cslib_pool(
                        pools_dir,
                        t0_db,
                        lean_toolchain=tc,
                        cslib_rev=crev,
                        mathlib_rev=mrev,
                        timeout_s=max(900.0, args.timeout_s),
                        lean_num_threads=lean_threads,
                        run_seed_oleans=args.seed_oleans,
                        warm_header_snapshots=not args.no_header_snapshots,
                        compiled_types_db=compiled_types_db,
                        gcs_cache_uri=pool_gcs_uri,
                    )
                    if not wres.get("ok"):
                        failed_pools.add(cpk)
                        with print_lock:
                            print(f"[t0-pools] WARN CSLib pool warm failed for {cpk}: {wres.get('error_summary', '')[:160]}", flush=True)

            def _process_one(idx: int, batch_len: int, item: dict[str, Any]) -> dict[str, int]:
                if stop_event.is_set() or (deadline_mono is not None and time.monotonic() >= deadline_mono):
                    return {"projects": 0, "verified": 0, "cached": 0, "rejected": 0, "failed": 0, "skipped": 1}
                repo = str(item["repo"])
                pr = str(item.get("project_root") or "")
                sha = str(item.get("head_sha") or "")
                tc = str(item.get("lean_toolchain") or "")
                mrev = item.get("mathlib_rev") or None
                crev = item.get("cslib_rev") or None
                rkey = (repo, sha)

                # Per-monorepo circuit breaker: if N consecutive subprojects of the same `(repo, sha)`
                # hit systemic build/clone errors with zero verified files, skip remaining siblings in
                # this wave so one broken monorepo never starves healthy repos.
                if pr and circuit_breaker_limit > 0:
                    tripped_now = False
                    skip_broken = False
                    with breaker_lock:
                        st = repo_streaks.get(rkey)
                        if (
                            st is not None
                            and st["verified_projects"] == 0
                            and st["consecutive_sys_fail"] >= circuit_breaker_limit
                        ):
                            skip_broken = True
                            if not st["logged_trip"]:
                                st["logged_trip"] = True
                                tripped_now = True
                    if skip_broken:
                        if tripped_now:
                            with print_lock:
                                print(
                                    f"[t0-worker] Circuit breaker tripped for {repo}@{sha[:8]} "
                                    f"after {circuit_breaker_limit} consecutive build/clone failures; skipping remaining siblings.",
                                    flush=True,
                                )
                        return {"projects": 0, "verified": 0, "cached": 0, "rejected": 0, "failed": 0, "skipped": 1}

                _maybe_warm_pool(tc, mrev)
                if crev and repo.lower() != "leanprover/cslib":
                    _maybe_warm_cslib_pool(tc, mrev, crev)
                if stop_event.is_set():
                    return {"projects": 0, "verified": 0, "cached": 0, "rejected": 0, "failed": 0, "skipped": 1}

                t_proj_start = time.monotonic()
                started_iso = utcnow_iso()
                streamed_cones: set[str] = set()

                def _on_chunk_receipts(chunk_rows: list[dict[str, Any]]) -> None:
                    if not (args.api_url and args.api_key) or not chunk_rows:
                        return
                    new_verified: list[dict[str, Any]] = []
                    for r in chunk_rows:
                        if str(r.get("status") or "") != "t0_verified":
                            continue
                        ch = str(r.get("cone_sha256") or "")
                        if not ch or ch in streamed_cones:
                            continue
                        new_verified.append(r)
                    if not new_verified:
                        return
                    try:
                        push_res = _push_receipts_remote(
                            args.api_url,
                            api_key=args.api_key,
                            receipts=new_verified,
                        )
                        for r in new_verified:
                            streamed_cones.add(str(r["cone_sha256"]))
                        with print_lock:
                            print(
                                f"    -> [stream] {repo} ({pr or '.'}): +{push_res.get('accepted', 0)} verified cones "
                                f"(streamed={len(streamed_cones)}, elapsed={round(time.monotonic() - t_proj_start, 1)}s)",
                                flush=True,
                            )
                    except Exception as pexc:
                        with print_lock:
                            print(f"    -> WARN streaming receipt push failed for {repo} ({pr or '.'}): {pexc}", flush=True)

                with tempfile.TemporaryDirectory(prefix="gigalean_t0_proj_") as td:
                    td_p = Path(td)
                    err = repo_cache.prepare_workdir(
                        repo,
                        sha,
                        pr,
                        td_p,
                        git_url=git_urls.get(repo),
                        timeout_s=max(300.0, min(900.0, float(args.timeout_s))),
                    )
                    if err is not None:
                        with print_lock:
                            print(f"  [{idx:3d}/{batch_len}] {repo} ({pr or '.'}) -> CLONE ERR: {err[:140]}", flush=True)
                        with breaker_lock:
                            st = repo_streaks.setdefault(
                                rkey,
                                {"consecutive_sys_fail": 0, "verified_projects": 0, "logged_trip": False},
                            )
                            st["consecutive_sys_fail"] += 1
                        clone_run = {
                            "repo": repo,
                            "project_root": pr,
                            "head_sha": sha,
                            "lean_toolchain": tc,
                            "mathlib_rev": mrev,
                            "lane": str(item.get("lane") or "lane1_lake"),
                            "status": "t0_clone_error",
                            "files_eligible": int(item.get("unverified_files") or 0),
                            "files_verified": 0,
                            "files_failed": int(item.get("unverified_files") or 0),
                            "pool_key": make_pool_key(tc, mrev),
                            "pool_hit": False,
                            "elapsed_sec": round(time.monotonic() - t_proj_start, 3),
                            "worker_id": worker_label,
                            "error_summary": err[:800],
                            "verifier_version": T0_VERIFIER_STRATEGY_VERSION,
                            "started_at_utc": started_iso,
                            "finished_at_utc": utcnow_iso(),
                        }
                        record_project_run(t0_db, clone_run)
                        _enqueue_project_run(clone_run)
                        return {"projects": 1, "verified": 0, "cached": 0, "rejected": 0, "failed": int(item.get("unverified_files") or 0), "skipped": 0}
                    rep = audit_repo_directory(td_p, full_name=repo, head_sha=sha, project_root=pr)
                    res = verify_lake_project_t0(
                        td_p,
                        full_name=repo,
                        project_root=pr,
                        head_sha=sha,
                        t0_db_path=t0_db,
                        state_dir=state_dir,
                        pools_dir=pools_dir,
                        audit_report=rep,
                        require_sandbox=args.require_sandbox,
                        max_memory_mb=args.max_memory_mb,
                        timeout_s=args.timeout_s,
                        fetch_mathlib_cache=not args.no_mathlib_cache,
                        build_chunk_size=args.build_chunk_size,
                        auto_install_toolchains=args.auto_install_toolchains,
                        lean_num_threads=lean_threads,
                        use_header_snapshots=not args.no_header_snapshots,
                        on_chunk_receipts=_on_chunk_receipts if (args.api_url and args.api_key) else None,
                        stop_event=stop_event,
                    )

                with print_lock:
                    snap_tag = f" snap_hits={res['header_snapshot_hits']}" if res.get("header_snapshot_hits") else ""
                    dep_tag = ""
                    if res.get("dep_cache_hits") or res.get("dep_cache_harvested"):
                        dep_tag = f" dep_cache=+{res.get('dep_cache_harvested', 0)}/hit={res.get('dep_cache_hits', 0)}"
                    print(
                        f"  [{idx:3d}/{batch_len}] {repo} ({pr or '.'}) [{res.get('lane', '')}] -> {res['status']} "
                        f"ver={res['files_verified']} cached={res['files_cached_cone']} "
                        f"rej={res['files_rejected']} pool_hit={res['pool_hit']}{snap_tag}{dep_tag} ({res['elapsed_sec']}s)",
                        flush=True,
                    )

                with breaker_lock:
                    st = repo_streaks.setdefault(
                        rkey,
                        {"consecutive_sys_fail": 0, "verified_projects": 0, "logged_trip": False},
                    )
                    if int(res.get("files_verified") or 0) > 0:
                        st["verified_projects"] += 1
                        st["consecutive_sys_fail"] = 0
                    elif (
                        str(res.get("status") or "") in ("t0_build_error", "t0_toolchain_missing")
                        and int(res.get("files_rejected") or 0) == 0
                    ):
                        st["consecutive_sys_fail"] += 1

                _enqueue_project_run(
                    {
                        "repo": repo,
                        "project_root": pr,
                        "head_sha": sha,
                        "lean_toolchain": tc,
                        "mathlib_rev": mrev,
                        "lane": str(res.get("lane") or item.get("lane") or "lane1_lake"),
                        "status": str(res.get("status") or "t0_build_error"),
                        "files_eligible": int(res.get("files_eligible") or 0),
                        "files_cached_cone": int(res.get("files_cached_cone") or 0),
                        "files_verified": int(res.get("files_verified") or 0),
                        "files_rejected": int(res.get("files_rejected") or 0),
                        "files_failed": int(res.get("files_failed") or 0),
                        "pool_key": str(res.get("pool_key") or make_pool_key(tc, mrev)),
                        "pool_hit": bool(res.get("pool_hit")),
                        "elapsed_sec": float(res.get("elapsed_sec") or 0.0),
                        "worker_id": worker_label,
                        "receipt_blake3": str(res.get("receipt_blake3") or ""),
                        "error_summary": str(res.get("error_summary") or "")[:800],
                        "verifier_version": T0_VERIFIER_STRATEGY_VERSION,
                        "started_at_utc": started_iso,
                        "finished_at_utc": utcnow_iso(),
                    }
                )

                if args.api_url and args.api_key and res.get("files_verified", 0) > 0:
                    verified_payloads: list[dict[str, Any]] = []
                    seen_cones: set[str] = set(streamed_cones)
                    for f in rep.get("files", []):
                        c_hash = str(f.get("cone_sha256") or "")
                        if not c_hash or c_hash in seen_cones:
                            continue
                        if str(f.get("project_root") or "") == pr and f.get("t0_eligible"):
                            rec = query_cone_receipt(t0_db, c_hash)
                            if rec and rec.get("verified"):
                                seen_cones.add(c_hash)
                                verified_payloads.append(rec)
                    if verified_payloads:
                        try:
                            push_res = _push_receipts_remote(
                                args.api_url,
                                api_key=args.api_key,
                                receipts=verified_payloads,
                            )
                            with print_lock:
                                print(
                                    f"    -> pushed {push_res.get('accepted', 0)} verified cone receipts to {args.api_url}",
                                    flush=True,
                                )
                        except Exception as pexc:
                            with print_lock:
                                print(f"    -> WARN remote receipt push failed: {pexc}", flush=True)

                return {
                    "projects": 1,
                    "verified": int(res.get("files_verified") or 0),
                    "cached": int(res.get("files_cached_cone") or 0),
                    "rejected": int(res.get("files_rejected") or 0),
                    "failed": int(res.get("files_failed") or 0),
                    "skipped": 0,
                }

            def _sync_dep_build_caches_gcs() -> None:
                if not (pool_gcs_uri and dep_build_cache_enabled()):
                    return
                try:
                    sync_res = sync_all_dep_build_caches_with_gcs(
                        resolve_t0_dep_build_cache_dir(pools_dir),
                        gcs_cache_uri=pool_gcs_uri,
                    )
                    if sync_res.get("uploaded") or sync_res.get("merged_modules"):
                        with print_lock:
                            print(
                                f"[t0-dep-cache] GCS sync: scanned={sync_res.get('scanned', 0)} "
                                f"uploaded={sync_res.get('uploaded', 0)} "
                                f"merged_mods={sync_res.get('merged_modules', 0)} "
                                f"raced={sync_res.get('raced', 0)}",
                                flush=True,
                            )
                except Exception as dexc:
                    with print_lock:
                        print(f"[t0-dep-cache] WARN GCS sync failed: {dexc}", flush=True)

            t_all = time.monotonic()
            totals = {"verified": 0, "cached": 0, "rejected": 0, "failed": 0, "projects": 0}
            seen_attempts: set[tuple[str, str, str]] = set()
            wave = 0
            try:
                while not stop_event.is_set():
                    if deadline_mono is not None and time.monotonic() >= deadline_mono:
                        print("[t0-worker] Reached --max-runtime-min soft deadline; stopping cleanly.", flush=True)
                        break
                    wave += 1
                    raw_queue = _pull_queue_batch()
                    queue = [
                        it
                        for it in raw_queue
                        if (str(it.get("repo") or ""), str(it.get("project_root") or ""), str(it.get("head_sha") or ""))
                        not in seen_attempts
                    ]
                    if not queue:
                        print(f"[t0-worker] Wave {wave}: shard queue drained (0 remaining eligible projects).", flush=True)
                        break
                    for it in queue:
                        seen_attempts.add(
                            (str(it.get("repo") or ""), str(it.get("project_root") or ""), str(it.get("head_sha") or ""))
                        )
                    print(
                        f"[t0-worker] Wave {wave} | shard={eff_shard_index}/{eff_shard_count} | "
                        f"queue={len(queue)} | concurrency={concurrency} | lean_threads={lean_threads or 'auto'} | "
                        f"auto_install={args.auto_install_toolchains} | sandbox={args.require_sandbox}",
                        flush=True,
                    )
                    if concurrency == 1:
                        for idx, item in enumerate(queue, start=1):
                            if stop_event.is_set():
                                break
                            r = _process_one(idx, len(queue), item)
                            for k in totals:
                                totals[k] += r[k]
                    else:
                        with ThreadPoolExecutor(max_workers=concurrency) as pool:
                            futs = [
                                pool.submit(_process_one, idx, len(queue), item)
                                for idx, item in enumerate(queue, start=1)
                            ]
                            for fut in as_completed(futs):
                                r = fut.result()
                                for k in totals:
                                    totals[k] += r[k]
                    _flush_pending_project_runs(force=True)
                    _sync_dep_build_caches_gcs()
                    if not args.drain:
                        break
            finally:
                _flush_pending_project_runs(force=True)
                _sync_dep_build_caches_gcs()
                repo_cache.close()
                try:
                    signal.signal(signal.SIGTERM, prev_sigterm)
                    signal.signal(signal.SIGINT, prev_sigint)
                except ValueError:
                    pass

            print(
                f"[t0-worker] Done in {round(time.monotonic() - t_all, 1)}s: "
                f"projects={totals['projects']} verified={totals['verified']} "
                f"cached={totals['cached']} rejected={totals['rejected']} failed={totals['failed']} "
                f"repo_cache={repo_cache.stats}",
                flush=True,
            )

    # Mode 5: Coverage report
    if args.coverage:
        ran_any = True
        cov = query_t0_coverage(t3_db, t0_db)
        print(json.dumps(cov, indent=2))

    if not ran_any:
        parser.print_help()
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
