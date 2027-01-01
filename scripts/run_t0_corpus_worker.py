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
import json
import os
from pathlib import Path
import signal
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

from gigalean.common import read_json
from gigalean.t0_corpus import (
    ensure_official_toolchain_installed,
    init_t0_receipts_db,
    make_cslib_pool_key,
    make_pool_key,
    query_cone_receipt,
    query_t0_coverage,
    resolve_t0_receipts_db_path,
    select_unverified_t0_work_queue,
    verify_lake_project_t0,
)
from gigalean.t0_pools import (
    find_ready_cslib_pool_dir,
    find_ready_pool_dir,
    prune_pools,
    resolve_t0_pools_dir,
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
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(dest_dir),
                capture_output=True,
                text=True,
                timeout=timeout_s,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            )
        except subprocess.TimeoutExpired:
            return f"git {cmd[1]} timed out ({int(timeout_s)}s)"
        if proc.returncode != 0:
            return (proc.stderr or proc.stdout).strip()[-400:]
    return None


def _fetch_remote_queue(
    api_url: str,
    *,
    limit: int,
    toolchain: str | None = None,
    api_key: str | None = None,
    shard_index: int | None = None,
    shard_count: int = 1,
) -> list[dict[str, Any]]:
    base = api_url.rstrip("/")
    params: dict[str, str] = {"limit": str(limit)}
    if toolchain:
        params["toolchain"] = toolchain
    if shard_count > 1 and shard_index is not None:
        params["shard_index"] = str(int(shard_index))
        params["shard_count"] = str(int(shard_count))
    url = f"{base}/api/v1/t0/queue?{urllib.parse.urlencode(params)}"
    headers = {"User-Agent": "gigalean-t0-corpus-worker/1.0"}
    if api_key:
        headers["X-GigaLean-Key"] = api_key
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        doc = json.loads(resp.read().decode("utf-8"))
    return list(doc.get("queue") or [])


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="GigaLean Milestone 2: Pre-warmed Mathlib pools & batch content-addressed T0 kernel verifier."
    )
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="GigaLean repository root.")
    parser.add_argument("--t3-db", type=Path, default=None, help="Path to gigalean_t3_audit.db.")
    parser.add_argument("--t0-db", type=Path, default=None, help="Path to gigalean_t0_receipts.db.")
    parser.add_argument("--state-dir", type=Path, default=None, help="T0 signing key & verifier state dir.")
    parser.add_argument("--pools-dir", type=Path, default=None, help="Pre-warmed Mathlib .olean pools dir.")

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
    parser.add_argument("--installed-only", action="store_true", help="Only pick projects whose toolchain is installed locally.")
    parser.add_argument("--require-sandbox", action="store_true", help="Fail closed unless bwrap OS sandbox is available.")
    parser.add_argument("--max-memory-mb", type=int, default=4096, help="Memory budget per project build (MiB).")
    parser.add_argument("--timeout-s", type=float, default=300.0, help="Per-project T0 timeout in seconds.")
    parser.add_argument("--no-mathlib-cache", action="store_true", help="Disable `lake exe cache get` fallback on pool miss.")
    parser.add_argument("--no-header-snapshots", action="store_true", help="Disable Lean 4.35+ shared header snapshots during pool warming and Lane 2 builds.")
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
                    )
                    if not wres.get("ok"):
                        failed_pools.add(pk)
                        with print_lock:
                            print(f"[t0-pools] WARN pool warm failed for {pk}: {wres.get('error_summary', '')[:160]}", flush=True)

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

                _maybe_warm_pool(tc, mrev)
                if crev and repo.lower() != "leanprover/cslib":
                    _maybe_warm_cslib_pool(tc, mrev, crev)
                if stop_event.is_set():
                    return {"projects": 0, "verified": 0, "cached": 0, "rejected": 0, "failed": 0, "skipped": 1}

                with tempfile.TemporaryDirectory(prefix="gigalean_t0_proj_") as td:
                    td_p = Path(td)
                    err = _clone_full_project_at_sha(
                        repo,
                        sha,
                        td_p,
                        git_url=git_urls.get(repo),
                        timeout_s=min(300.0, args.timeout_s),
                    )
                    if err is not None:
                        with print_lock:
                            print(f"  [{idx:3d}/{batch_len}] {repo} ({pr or '.'}) -> CLONE ERR: {err[:140]}", flush=True)
                        return {"projects": 1, "verified": 0, "cached": 0, "rejected": 0, "failed": int(item.get("unverified_files") or 0), "skipped": 0}
                    rep = audit_repo_directory(td_p, full_name=repo, head_sha=sha)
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
                        auto_install_toolchains=args.auto_install_toolchains,
                        lean_num_threads=lean_threads,
                        use_header_snapshots=not args.no_header_snapshots,
                    )

                with print_lock:
                    snap_tag = f" snap_hits={res['header_snapshot_hits']}" if res.get("header_snapshot_hits") else ""
                    print(
                        f"  [{idx:3d}/{batch_len}] {repo} ({pr or '.'}) [{res.get('lane', '')}] -> {res['status']} "
                        f"ver={res['files_verified']} cached={res['files_cached_cone']} "
                        f"rej={res['files_rejected']} pool_hit={res['pool_hit']}{snap_tag} ({res['elapsed_sec']}s)",
                        flush=True,
                    )

                if args.api_url and args.api_key and res.get("files_verified", 0) > 0:
                    verified_payloads: list[dict[str, Any]] = []
                    seen_cones: set[str] = set()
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
                    if not args.drain:
                        break
            finally:
                try:
                    signal.signal(signal.SIGTERM, prev_sigterm)
                    signal.signal(signal.SIGINT, prev_sigint)
                except ValueError:
                    pass

            print(
                f"[t0-worker] Done in {round(time.monotonic() - t_all, 1)}s: "
                f"projects={totals['projects']} verified={totals['verified']} "
                f"cached={totals['cached']} rejected={totals['rejected']} failed={totals['failed']}",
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
