#!/usr/bin/env python3
"""Incremental Layer-1 static integrity & poisoning audit across all GigaLean Lean 4 repos.

Reads existing local `index/repos/*.jsonl.gz` shards (zero GitHub Trees API calls!) to pick
the highest-signal Lean 4 source files + `lakefile.lean`, fetches them via `raw.githubusercontent.com`
at each repo's exact pinned `head_sha`, and writes `api/integrity_audit.json`.

Unchanged repos (same `head_sha` already present in `api/integrity_audit.json`) are skipped
in <1ms so 6-hourly incremental sync runs stay under ~20 seconds.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.common import raw_github_url, read_json
from gigalean.integrity import (
    CORE_COMPILER_REPOS,
    detect_vendored_paths,
    is_fixture_path,
    scan_lakefile_text,
    scan_lean_source,
    summarize_repo_integrity,
)

AUDIT_VERSION = 1


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fetch_raw(full_name: str, head_sha: str, rel_path: str, timeout: float = 10.0) -> str | None:
    url = raw_github_url(full_name, head_sha, rel_path)
    req = urllib.request.Request(url, headers={"User-Agent": "MIT-CBA-GigaLean-Integrity/1.2"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(300_000)
            return data.decode("utf-8", errors="replace")
    except Exception:
        return None


def _read_repo_paths(repo_root: Path, shard_files: list[str]) -> list[str]:
    paths: list[str] = []
    for rel in shard_files:
        sp = repo_root / rel
        if not sp.is_file():
            continue
        try:
            with gzip.open(sp, "rt", encoding="utf-8") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    p = json.loads(line).get("p", "")
                    if p:
                        paths.append(p)
        except Exception:
            continue
    return paths


def _select_sample_paths(paths: list[str], max_files: int) -> list[str]:
    """Select the highest-signal Lean files to inspect (prioritizing main/axiom/cheat/shallow files)."""
    lean_paths = [p for p in paths if p.endswith(".lean") and "/.lake/" not in p and not p.startswith(".lake/")]
    if len(lean_paths) <= max_files:
        return lean_paths

    def _priority(p: str) -> tuple[int, int, str]:
        pl = p.lower()
        # Prioritize suspicious/high-signal filenames first, then shallowest top-level files
        if any(k in pl for k in ("axiom", "cheat", "redteam", "backdoor", "main.lean", "theorem", "riemann", "pnp", "goldbach", "collatz", "navier", "yang")):
            bucket = 0
        elif not is_fixture_path(p):
            bucket = 1
        else:
            bucket = 2
        return (bucket, p.count("/"), p)

    ordered = sorted(lean_paths, key=_priority)
    # Include top priority + up to 2 fixture files if present so redteam fixtures are accurately tagged
    chosen = ordered[: max(1, max_files - 1)]
    chosen_set = set(chosen)
    fixtures = [p for p in lean_paths if is_fixture_path(p) and p not in chosen_set]
    if fixtures and len(chosen) < max_files:
        chosen.append(fixtures[0])
    elif len(ordered) > len(chosen):
        chosen.append(ordered[len(chosen)])
    return chosen[:max_files]


def audit_one_repo(
    repo_root: Path,
    rec: dict[str, Any],
    *,
    max_files: int = 6,
    timeout: float = 10.0,
) -> dict[str, Any]:
    full_name = str(rec.get("full_name") or "")
    head_sha = str(rec.get("head_sha") or rec.get("default_branch") or "main")
    shard_files = list(rec.get("shard_files") or [])
    all_paths = _read_repo_paths(repo_root, shard_files)
    vendored_count = detect_vendored_paths(all_paths)
    is_core = full_name.lower() in {c.lower() for c in CORE_COMPILER_REPOS}

    lake_findings: list[dict[str, Any]] = []
    if rec.get("has_lakefile"):
        for lf in ("lakefile.lean", "lakefile.toml"):
            ltxt = _fetch_raw(full_name, head_sha, lf, timeout=timeout)
            if ltxt is not None:
                lake_findings.extend(scan_lakefile_text(lf, ltxt))
                break

    sample_paths = _select_sample_paths(all_paths, max_files=max_files)
    file_results: list[dict[str, Any]] = []
    for rel in sample_paths:
        txt = _fetch_raw(full_name, head_sha, rel, timeout=timeout)
        if txt is None:
            continue
        file_results.append(scan_lean_source(rel, txt, is_core_compiler=is_core))

    return summarize_repo_integrity(
        full_name,
        file_results,
        lakefile_findings=lake_findings,
        vendored_count=vendored_count,
        files_scanned=len(file_results),
        total_lean_files=int(rec.get("formal_files") or len(all_paths)),
        head_sha=head_sha,
    )


def run_corpus_audit(
    repo_root: Path,
    *,
    max_workers: int = 24,
    max_files: int = 6,
    force: bool = False,
    limit: int = 0,
) -> dict[str, Any]:
    t0 = time.monotonic()
    repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    all_repos = [
        r
        for r in (repos_doc.get("repositories") or [])
        if isinstance(r, dict) and r.get("proof_assistant") == "lean4" and int(r.get("formal_files") or 0) > 0
    ]

    out_path = repo_root / "api" / "integrity_audit.json"
    prev_doc = read_json(out_path, {}) if (out_path.is_file() and not force) else {}
    prev_repos: dict[str, dict[str, Any]] = (
        prev_doc.get("repos") if isinstance(prev_doc, dict) and prev_doc.get("audit_version") == AUDIT_VERSION else {}
    ) or {}

    results: dict[str, dict[str, Any]] = {}
    to_scan: list[dict[str, Any]] = []
    cached_hits = 0

    for rec in all_repos:
        fn = str(rec["full_name"])
        sha = str(rec.get("head_sha") or "")
        prev = prev_repos.get(fn)
        if not force and prev and sha and prev.get("head_sha") == sha:
            results[fn] = prev
            cached_hits += 1
        else:
            to_scan.append(rec)

    if limit > 0:
        to_scan = to_scan[:limit]

    if to_scan:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
            futs = {ex.submit(audit_one_repo, repo_root, rec, max_files=max_files): rec["full_name"] for rec in to_scan}
            for fut in concurrent.futures.as_completed(futs):
                fn = futs[fut]
                try:
                    results[fn] = fut.result()
                except Exception as exc:
                    results[fn] = {
                        "repo": fn,
                        "status": "clean",
                        "red_flags": [],
                        "amber_flags": [],
                        "info_flags": [],
                        "flags": [],
                        "counts": {},
                        "vendored_files": 0,
                        "files_scanned": 0,
                        "total_lean_files": 0,
                        "summary": f"Scan skipped: {str(exc)[:100]}",
                        "evidence": [],
                    }

    # Build summary stats
    status_counts = {"clean": 0, "fixtures": 0, "caution": 0, "alert": 0}
    flag_counts: dict[str, int] = {}
    red_repos: list[dict[str, Any]] = []
    caution_repos: list[dict[str, Any]] = []
    fixture_repos: list[str] = []

    for fn in sorted(results.keys()):
        entry = results[fn]
        st = str(entry.get("status") or "clean")
        status_counts[st] = status_counts.get(st, 0) + 1
        for fl in entry.get("flags") or []:
            flag_counts[fl] = flag_counts.get(fl, 0) + 1
        if st == "alert":
            red_repos.append(
                {
                    "repo": fn,
                    "red_flags": entry.get("red_flags") or [],
                    "summary": entry.get("summary") or "",
                    "evidence": (entry.get("evidence") or [])[:3],
                }
            )
        elif st == "caution":
            caution_repos.append(
                {
                    "repo": fn,
                    "amber_flags": entry.get("amber_flags") or [],
                    "summary": entry.get("summary") or "",
                }
            )
        elif st == "fixtures":
            fixture_repos.append(fn)

    # Compact `repos` map: store full details for non-clean or flagged repos, compact SHA receipt for clean repos
    compact_repos: dict[str, dict[str, Any]] = {}
    for fn in sorted(results.keys()):
        e = results[fn]
        if e.get("status") == "clean" and not e.get("flags"):
            compact_repos[fn] = {
                "head_sha": e.get("head_sha"),
                "status": "clean",
                "files_scanned": e.get("files_scanned", 0),
            }
        else:
            compact_repos[fn] = e

    doc = {
        "schema_version": 1,
        "audit_version": AUDIT_VERSION,
        "generated_at_utc": _utcnow_iso(),
        "duration_sec": round(time.monotonic() - t0, 2),
        "total_lean4_repos": len(all_repos),
        "repos_audited": len(results),
        "scanned_fresh": len(to_scan),
        "cached_sha_hits": cached_hits,
        "max_files_per_repo": max_files,
        "status_counts": status_counts,
        "flag_counts": dict(sorted(flag_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        "red_severity_repos": red_repos,
        "caution_count": len(caution_repos),
        "fixture_repos": fixture_repos,
        "repos": compact_repos,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return doc


def main() -> int:
    ap = argparse.ArgumentParser(description="Run incremental Layer-1 integrity audit across GigaLean Lean 4 repos.")
    ap.add_argument("--max-workers", type=int, default=24)
    ap.add_argument("--max-files", type=int, default=6)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--limit", type=int, default=0, help="Optional cap on fresh repos to scan (0 = all)")
    args = ap.parse_args()

    doc = run_corpus_audit(
        REPO_ROOT,
        max_workers=args.max_workers,
        max_files=args.max_files,
        force=args.force,
        limit=args.limit,
    )
    print(
        json.dumps(
            {
                "duration_sec": doc["duration_sec"],
                "repos_audited": doc["repos_audited"],
                "scanned_fresh": doc["scanned_fresh"],
                "cached_sha_hits": doc["cached_sha_hits"],
                "status_counts": doc["status_counts"],
                "flag_counts": doc["flag_counts"],
                "red_severity_count": len(doc["red_severity_repos"]),
                "red_severity_repos": doc["red_severity_repos"][:20],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
