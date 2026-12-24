#!/usr/bin/env python3
"""Resumable global Lean 4 repository discovery backfill (Track B Phases 1–3).

Sweeps all public Lean 4 ecosystems beyond starred GitHub `language:Lean` repos:
  - Phase 1: Uncapped Reservoir + uncapped Palomar + transitive Lake/gitmodules
  - Phase 2: Adaptive date-sliced GitHub `language:Lean`, polyglot `lean-toolchain` /
    `lakefile.toml` / `lakefile.lean` / `leanblueprint`, and divergent Mathlib/Physlib forks
  - Phase 3: External Git forges (GitLab.com, gitlab.inria.fr, gitlab.ethz.ch, Codeberg)
    and arXiv Lean 4 paper repositories

Merges deduplicated candidates into `api/discovery_queue.json` (which `sync.py`
drains incrementally in bounded batches) and persists sweep progress in
`api/discovery_cursor.json`.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.common import read_json, utcnow_iso, write_json
from gigalean.crawler import discover_from_palomar_registry, discover_from_reservoir_index, gh_api_json
from gigalean.discovery_global import (
    discover_arxiv_lean,
    discover_codeberg_lean,
    discover_divergent_forks,
    discover_github_date_sliced,
    discover_gitlab_lean,
    discover_polyglot_lean,
    discover_transitive_dependencies,
    generate_gharchive_bigquery_sql,
)

_SOURCE_PRIORITY = {
    "palomar_registry": 1,
    "reservoir_index": 2,
    "transitive_lake": 3,
    "arxiv_lean": 4,
    "polyglot_lean": 5,
    "divergent_forks": 6,
    "github_date_sliced": 7,
    "gitlab": 8,
    "codeberg": 9,
}


def _known_exclusions(repo_root: Path) -> set[str]:
    known: set[str] = set()
    repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    for r in repos_doc.get("repositories") or []:
        fn = str(r.get("full_name") or "").strip().lower()
        if fn:
            known.add(fn)
    registry = read_json(repo_root / "config" / "registry.json", {}) or {}
    for r in registry.get("curated_repos") or []:
        fn = str(r.get("full_name") or "").strip().lower()
        if fn:
            known.add(fn)
    for rule in registry.get("auto_discover") or []:
        for ex in rule.get("exclude") or []:
            known.add(str(ex).strip().lower())
    return known


def run_backfill(
    repo_root: Path,
    *,
    phases: set[int],
    max_new: int = 500,
    date_start: str = "2024-01-01",
    date_end: str | None = None,
    step_days: int = 45,
    min_stars: int = 1,
    include_zero_stars: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    known = _known_exclusions(repo_root)
    queue_path = repo_root / "api" / "discovery_queue.json"
    cursor_path = repo_root / "api" / "discovery_cursor.json"

    existing_doc = read_json(queue_path, {}) or {}
    existing_items = existing_doc.get("repositories") or []
    queue_by_key: dict[str, dict[str, Any]] = {}
    for item in existing_items:
        fn = str(item.get("full_name") or "").strip()
        if not fn or fn.lower() in known:
            continue
        queue_by_key[fn.lower()] = item

    skip_lower = set(known) | set(queue_by_key.keys())
    added_by_source: dict[str, int] = {}
    new_items: list[dict[str, Any]] = []

    def _admit(rows: list[dict[str, Any]], default_source: str) -> None:
        for row in rows:
            if max_new > 0 and len(new_items) >= max_new:
                return
            fn = str(row.get("full_name") or "").strip()
            if not fn:
                continue
            key = fn.lower()
            if key in skip_lower:
                continue
            skip_lower.add(key)
            src = str(row.get("discovery_source") or default_source)
            item: dict[str, Any] = {
                "full_name": fn,
                "tier": str(row.get("tier") or "community-discovered"),
                "proof_assistant": str(row.get("proof_assistant") or "lean4"),
                "default_domain": str(row.get("default_domain") or "formalized-papers-general"),
                "notes": str(row.get("notes") or f"Queued via {src}."),
                "discovery_source": src,
                "stars": int(row.get("stars") or 0),
                "queued_at_utc": utcnow_iso(),
            }
            if row.get("git_url"):
                item["git_url"] = row["git_url"]
            if row.get("html_url"):
                item["html_url"] = row["html_url"]
            new_items.append(item)
            queue_by_key[key] = item
            added_by_source[src] = added_by_source.get(src, 0) + 1

    # Phase 1: Uncapped Reservoir + Uncapped Palomar + Transitive Lake/submodules
    if 1 in phases and (max_new <= 0 or len(new_items) < max_new):
        try:
            res_rows = discover_from_reservoir_index(min_stars=0, max_repos=0, exclude=set())
            _admit(
                [
                    {
                        "full_name": r["full_name"],
                        "stars": r.get("stars", 0),
                        "notes": f"Queued via uncapped Lean Reservoir ({r.get('stars', 0)}★).",
                        "discovery_source": "reservoir_index",
                    }
                    for r in res_rows
                ],
                "reservoir_index",
            )
        except Exception as exc:
            print(f"[backfill] reservoir warning: {exc}", file=sys.stderr)

        try:
            pal_rows = discover_from_palomar_registry(max_repos=0, exclude=set(), max_api_pages=0)
            _admit(
                [
                    {
                        "full_name": r["full_name"],
                        "notes": f"Queued via uncapped Palomar registry ({r.get('palomar_package', r['full_name'])}).",
                        "discovery_source": "palomar_registry",
                    }
                    for r in pal_rows
                ],
                "palomar_registry",
            )
        except Exception as exc:
            print(f"[backfill] palomar warning: {exc}", file=sys.stderr)

        try:
            trans_rows = discover_transitive_dependencies(
                repo_root,
                existing_lower=skip_lower,
                exclude_lower=set(),
                max_seed_repos=120,
                max_discover=max(50, max_new - len(new_items)) if max_new > 0 else 500,
            )
            _admit(trans_rows, "transitive_lake")
        except Exception as exc:
            print(f"[backfill] transitive_lake warning: {exc}", file=sys.stderr)

    # Phase 2: Date-sliced GitHub language:Lean + polyglot code search + divergent forks
    if 2 in phases and (max_new <= 0 or len(new_items) < max_new):
        eff_stars = 0 if include_zero_stars else min_stars
        s_date = date.fromisoformat(date_start)
        e_date = date.fromisoformat(date_end) if date_end else date.today()
        try:
            remaining = max(1, max_new - len(new_items)) if max_new > 0 else 2000
            sliced_rows, sliced_meta = discover_github_date_sliced(
                gh_api_json,
                start_date=s_date,
                end_date=e_date,
                step_days=step_days,
                min_stars=eff_stars,
                existing_lower=skip_lower,
                max_repos=min(remaining, 1500),
                allow_archived=True,
            )
            for row in sliced_rows:
                meta = sliced_meta.get(row.get("full_name", "")) or {}
                if "stargazers_count" in meta:
                    row["stars"] = int(meta["stargazers_count"] or 0)
            _admit(sliced_rows, "github_date_sliced")
        except Exception as exc:
            print(f"[backfill] github_date_sliced warning: {exc}", file=sys.stderr)

        if max_new <= 0 or len(new_items) < max_new:
            try:
                remaining = max(1, max_new - len(new_items)) if max_new > 0 else 250
                poly_rows = discover_polyglot_lean(
                    gh_api_json,
                    existing_lower=skip_lower,
                    max_pages_per_query=2,
                    max_repos=min(remaining, 200),
                )
                _admit(poly_rows, "polyglot_lean")
            except Exception as exc:
                print(f"[backfill] polyglot_lean warning: {exc}", file=sys.stderr)

        if max_new <= 0 or len(new_items) < max_new:
            try:
                remaining = max(1, max_new - len(new_items)) if max_new > 0 else 100
                fork_rows, _fork_meta = discover_divergent_forks(
                    gh_api_json,
                    existing_lower=skip_lower,
                    max_repos=min(remaining, 80),
                )
                _admit(fork_rows, "divergent_forks")
            except Exception as exc:
                print(f"[backfill] divergent_forks warning: {exc}", file=sys.stderr)

    # Phase 3: External Git forges (GitLab + Codeberg) + arXiv Lean 4 papers
    if 3 in phases and (max_new <= 0 or len(new_items) < max_new):
        try:
            remaining = max(1, max_new - len(new_items)) if max_new > 0 else 300
            gl_rows, _gl_meta = discover_gitlab_lean(existing_lower=skip_lower, max_repos=min(remaining, 150))
            _admit(gl_rows, "gitlab")
        except Exception as exc:
            print(f"[backfill] gitlab warning: {exc}", file=sys.stderr)

        if max_new <= 0 or len(new_items) < max_new:
            try:
                remaining = max(1, max_new - len(new_items)) if max_new > 0 else 200
                cb_rows, _cb_meta = discover_codeberg_lean(existing_lower=skip_lower, max_repos=min(remaining, 100))
                _admit(cb_rows, "codeberg")
            except Exception as exc:
                print(f"[backfill] codeberg warning: {exc}", file=sys.stderr)

        if max_new <= 0 or len(new_items) < max_new:
            try:
                remaining = max(1, max_new - len(new_items)) if max_new > 0 else 200
                ax_rows = discover_arxiv_lean(existing_lower=skip_lower, max_results=100, max_repos=min(remaining, 100))
                _admit(ax_rows, "arxiv_lean")
            except Exception as exc:
                print(f"[backfill] arxiv_lean warning: {exc}", file=sys.stderr)

    ordered_queue = sorted(
        queue_by_key.values(),
        key=lambda r: (
            _SOURCE_PRIORITY.get(str(r.get("discovery_source") or ""), 50),
            -int(r.get("stars") or 0),
            str(r.get("full_name") or "").lower(),
        ),
    )

    queue_doc = {
        "updated_at_utc": utcnow_iso(),
        "queued_count": len(ordered_queue),
        "added_last_run": len(new_items),
        "added_by_source": dict(sorted(added_by_source.items())),
        "repositories": ordered_queue,
    }
    cursor_doc = {
        "updated_at_utc": utcnow_iso(),
        "phases": sorted(phases),
        "date_start": date_start,
        "date_end": date_end or date.today().isoformat(),
        "step_days": step_days,
        "min_stars": 0 if include_zero_stars else min_stars,
        "queued_count": len(ordered_queue),
        "added_last_run": len(new_items),
        "added_by_source": dict(sorted(added_by_source.items())),
    }

    if not dry_run:
        write_json(queue_path, queue_doc)
        write_json(cursor_path, cursor_doc)
    return queue_doc


def main() -> None:
    parser = argparse.ArgumentParser(description="Run global Lean 4 discovery backfill (Track B Phases 1–3).")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="Repository root directory.")
    parser.add_argument("--phases", type=str, default="1,2,3", help="Comma-separated phases to run (e.g. 1,2,3).")
    parser.add_argument("--max-new", type=int, default=500, help="Maximum new queued repos to add per run (0 = unlimited).")
    parser.add_argument("--date-start", type=str, default="2024-01-01", help="Start date (YYYY-MM-DD) for GitHub date-sliced sweep.")
    parser.add_argument("--date-end", type=str, default=None, help="End date (YYYY-MM-DD) for GitHub date-sliced sweep (default today).")
    parser.add_argument("--step-days", type=int, default=45, help="Initial slice window width in days.")
    parser.add_argument("--min-stars", type=int, default=1, help="Minimum stars for date-sliced GitHub sweep.")
    parser.add_argument("--include-zero-stars", action="store_true", help="Include 0-star repos in date-sliced sweep.")
    parser.add_argument("--dump-gharchive-sql", action="store_true", help="Print BigQuery GH Archive SQL and exit.")
    parser.add_argument("--dry-run", action="store_true", help="Do not write api/discovery_queue.json.")
    args = parser.parse_args()

    if args.dump_gharchive_sql:
        print(generate_gharchive_bigquery_sql())
        return

    phases = {int(p.strip()) for p in args.phases.split(",") if p.strip()}
    doc = run_backfill(
        args.root.resolve(),
        phases=phases,
        max_new=args.max_new,
        date_start=args.date_start,
        date_end=args.date_end,
        step_days=args.step_days,
        min_stars=args.min_stars,
        include_zero_stars=args.include_zero_stars,
        dry_run=args.dry_run,
    )
    print("=== GigaLean Global Discovery Backfill ===")
    print(f"Queued total    : {doc['queued_count']:,}")
    print(f"Added this run  : {doc['added_last_run']:,}")
    print(f"By source       : {doc['added_by_source']}")


if __name__ == "__main__":
    main()
