#!/usr/bin/env python3
"""Backfill and query GigaLean's transitive T3 import-graph & Lake-root triage database.

Modes:
  1. Local checkout audit (no network, immediate JSON output, optional DB write):
       python3 scripts/audit_transitive_t3.py --local-dir /path/to/repo --repo owner/repo [--db-path ...]
  2. Remote backfill for specific repos or the full Lean 4 catalog (resumable by head_sha):
       python3 scripts/audit_transitive_t3.py --repos leanprover-community/batteries ...
       python3 scripts/audit_transitive_t3.py --all --max-workers 8 --db-path /data/gigalean_t3_audit.db
  3. Inspect corpus summary or export prioritized T0 work queue:
       python3 scripts/audit_transitive_t3.py --summary [--db-path ...]
       python3 scripts/audit_transitive_t3.py --export-queue t0_queue.json [--toolchain ...]
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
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

from gigalean.common import read_json, write_json
from gigalean.t3_audit import (
    audit_repo_directory,
    export_t0_work_queue,
    get_audited_repo_shas,
    init_t3_audit_db,
    query_t3_summary,
    refresh_t3_meta_stats,
    resolve_t3_db_path,
    upsert_repo_t3_audit,
)
from scripts.build_decl_index import _clone_repo_lean_files


def _report_summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "project_count": int(report.get("project_count") or 0),
        "primary_toolchain": report.get("primary_toolchain"),
        "toolchains": list(report.get("toolchains") or []),
        "mathlib_revs": list(report.get("mathlib_revs") or []),
        "total_files": int(report.get("total_files") or 0),
        "lake_owned_files": int(report.get("lake_owned_files") or 0),
        "local_sorry_files": int(report.get("local_sorry_files") or 0),
        "transitive_sorry_files": int(report.get("transitive_sorry_files") or 0),
        "local_axiom_files": int(report.get("local_axiom_files") or 0),
        "transitive_axiom_files": int(report.get("transitive_axiom_files") or 0),
        "local_unsafe_files": int(report.get("local_unsafe_files") or 0),
        "transitive_unsafe_files": int(report.get("transitive_unsafe_files") or 0),
        "local_native_decide_files": int(report.get("local_native_decide_files") or 0),
        "transitive_native_decide_files": int(report.get("transitive_native_decide_files") or 0),
        "transitive_clean_files": int(report.get("transitive_clean_files") or 0),
        "t0_eligible_files": int(report.get("t0_eligible_files") or 0),
        "unique_source_hashes": int(report.get("unique_source_hashes") or 0),
        "unique_cone_hashes": int(report.get("unique_cone_hashes") or 0),
        "unique_eligible_cone_hashes": int(report.get("unique_eligible_cone_hashes") or 0),
        "lakefile_alert_count": int(report.get("lakefile_alert_count") or 0),
    }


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="GigaLean Milestone 1: Nested Lake-root discovery, transitive T3 audit, cone dedup, and T0 triage."
    )
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="GigaLean repository root.")
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Target gigalean_t3_audit.db path (default: GIGALEAN_T3_DB or .cache/gigalean_t3_audit.db).",
    )
    parser.add_argument("--local-dir", type=Path, default=None, help="Audit an existing local Lean 4 repository checkout.")
    parser.add_argument("--repo", type=str, default=None, help="Repository full_name (owner/repo) for --local-dir.")
    parser.add_argument("--head-sha", type=str, default=None, help="Optional commit SHA override for --local-dir.")
    parser.add_argument("--no-persist", action="store_true", help="With --local-dir, print report without writing to SQLite.")
    parser.add_argument("--repos", nargs="*", default=None, help="Remote owner/repo names to clone and audit.")
    parser.add_argument("--all", dest="all_repos", action="store_true", help="Backfill ALL Lean 4 repos in api/repos.json.")
    parser.add_argument("--limit", type=int, default=0, help="Optional cap on number of remote repos to audit this run.")
    parser.add_argument("--force", action="store_true", help="Re-audit repos even if their head_sha is already recorded.")
    parser.add_argument("--max-workers", type=int, default=8, help="Parallel clone+audit workers for remote mode.")
    parser.add_argument("--clone-timeout", type=int, default=420, help="Per-git-command timeout in seconds.")
    parser.add_argument("--summary", action="store_true", help="Print JSON summary of the T3 audit DB.")
    parser.add_argument("--top-pools", type=int, default=20, help="Number of top (toolchain, mathlib_rev) pools in --summary.")
    parser.add_argument("--export-queue", type=Path, default=None, help="Export prioritized T0 work queue to a JSON file (or '-' for stdout).")
    parser.add_argument("--queue-limit", type=int, default=1000, help="Max projects in exported T0 work queue.")
    parser.add_argument("--min-eligible-files", type=int, default=1, help="Minimum T0-eligible files per project for queue export.")
    parser.add_argument("--toolchain", type=str, default=None, help="Optional Lean toolchain filter for --export-queue.")
    parser.add_argument("--nice", type=int, default=0, help="Optional POSIX niceness increment for low-priority backfill.")
    args = parser.parse_args(argv)

    if args.nice > 0 and hasattr(os, "nice"):
        try:
            os.nice(args.nice)
        except OSError:
            pass

    repo_root = args.root.resolve()
    db_path = resolve_t3_db_path(repo_root, explicit=args.db_path)

    if args.local_dir is not None:
        local_dir = args.local_dir.resolve()
        if not local_dir.is_dir():
            parser.error(f"--local-dir does not exist or is not a directory: {local_dir}")
        full_name = (args.repo or local_dir.name).strip()
        head_sha = args.head_sha or _detect_git_head(local_dir)
        t0 = time.monotonic()
        report = audit_repo_directory(local_dir, full_name=full_name, head_sha=head_sha)
        elapsed = round(time.monotonic() - t0, 3)
        if not args.no_persist:
            init_t3_audit_db(db_path)
            upsert_repo_t3_audit(db_path, report)
        out_doc = {
            "repo": report["repo"],
            "head_sha": report["head_sha"],
            "elapsed_sec": elapsed,
            "persisted_db": None if args.no_persist else str(db_path),
            "summary": _report_summary(report),
            "projects": report["projects"],
        }
        print(json.dumps(out_doc, indent=2, sort_keys=False))
        return 0

    if args.repos or args.all_repos:
        repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
        repo_map: dict[str, dict[str, Any]] = {
            r["full_name"]: r for r in repos_doc.get("repositories", []) if isinstance(r, dict) and r.get("full_name")
        }
        if args.all_repos:
            targets = [
                r["full_name"]
                for r in repos_doc.get("repositories", [])
                if r.get("proof_assistant") in ("lean4", "multi") and int(r.get("formal_files") or 0) > 0
            ]
            # Prioritize high-signal repos: verified_core & curated first, then largest Lake-equipped community repos.
            def _priority(fn: str) -> tuple[int, int, int, str]:
                rm = repo_map[fn]
                tl = rm.get("trust_level") or "community"
                tl_rank = 0 if tl == "verified_core" else (1 if tl == "curated" else 2)
                has_lake = 0 if rm.get("has_lakefile") else 1
                files = int(rm.get("formal_files") or 0)
                return (tl_rank, has_lake, files, fn)

            targets.sort(key=_priority)
        else:
            unknown = sorted(set(args.repos or []) - repo_map.keys())
            if unknown:
                parser.error(f"repositories missing from api/repos.json: {', '.join(unknown)}")
            targets = list(dict.fromkeys(args.repos or []))

        init_t3_audit_db(db_path)
        existing_shas = {} if args.force else get_audited_repo_shas(db_path)
        todo = [
            fn
            for fn in targets
            if args.force or not existing_shas.get(fn) or existing_shas.get(fn) != str(repo_map[fn].get("head_sha") or "")
        ]
        if args.limit > 0:
            todo = todo[: args.limit]

        print(
            f"[t3-backfill] DB={db_path} | total={len(targets)} | skipped={len(targets) - len(todo)} | todo={len(todo)}",
            flush=True,
        )

        db_lock = threading.Lock()
        done = 0
        errors = 0
        t_start = time.monotonic()

        def _worker(fn: str) -> tuple[str, dict[str, Any] | None, float, str | None]:
            wt0 = time.monotonic()
            meta = repo_map[fn]
            with tempfile.TemporaryDirectory(prefix="gigalean_t3_") as tmpdir:
                lean_files, err = _clone_repo_lean_files(
                    meta,
                    fn,
                    tmpdir,
                    max_files=0,
                    clone_timeout=args.clone_timeout,
                )
                if err is not None:
                    return fn, None, round(time.monotonic() - wt0, 2), err
                report = audit_repo_directory(
                    Path(tmpdir),
                    full_name=fn,
                    head_sha=meta.get("head_sha"),
                    lean_files=lean_files,
                )
            with db_lock:
                upsert_repo_t3_audit(db_path, report)
            return fn, _report_summary(report), round(time.monotonic() - wt0, 2), None

        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.max_workers)) as ex:
            futs = [ex.submit(_worker, fn) for fn in todo]
            for fut in concurrent.futures.as_completed(futs):
                fn, summ, sec, err = fut.result()
                done += 1
                if err or summ is None:
                    errors += 1
                    print(f"  [{done:4d}/{len(todo)}] {fn:44s} -> ERR: {err}", flush=True)
                else:
                    print(
                        f"  [{done:4d}/{len(todo)}] {fn:44s} -> files={summ['total_files']:6,d} "
                        f"proj={summ['project_count']:2d} clean={summ['transitive_clean_files']:6,d} "
                        f"t0_elig={summ['t0_eligible_files']:6,d} t_sorry={summ['transitive_sorry_files']:5,d} "
                        f"({sec}s)",
                        flush=True,
                    )

        elapsed = round(time.monotonic() - t_start, 2)
        print(f"[t3-backfill] Finished {done} repos (errors={errors}) in {elapsed}s", flush=True)
        if done > 0:
            try:
                m_stats = refresh_t3_meta_stats(db_path)
                print(
                    f"[t3-backfill] Persisted meta unique_eligible_cones={m_stats['unique_eligible_cones']:,} "
                    f"(eligible_files={m_stats['t0_eligible_files']:,})",
                    flush=True,
                )
            except Exception as exc:
                print(f"[t3-backfill] Warning: refresh_t3_meta_stats failed: {exc}", flush=True)
        if not args.summary and args.export_queue is None:
            return 1 if errors else 0

    if args.summary:
        summ = query_t3_summary(db_path, top_pools=args.top_pools)
        print(json.dumps(summ, indent=2))

    if args.export_queue is not None:
        queue = export_t0_work_queue(
            db_path,
            limit=args.queue_limit,
            min_eligible_files=args.min_eligible_files,
            toolchain=args.toolchain,
        )
        payload = {"count": len(queue), "queue": queue}
        if str(args.export_queue) == "-":
            print(json.dumps(payload, indent=2))
        else:
            write_json(args.export_queue, payload)
            print(f"[t3-queue] Exported {len(queue)} T0-eligible Lake projects -> {args.export_queue}", flush=True)

    if not any([args.local_dir, args.repos, args.all_repos, args.summary, args.export_queue is not None]):
        parser.print_help()
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
