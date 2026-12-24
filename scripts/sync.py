"""Synchronize MIT CBA GigaLean Repository index, API endpoints, and auto-classified directory."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.crawler import sync_all
from gigalean.renderer import render_all


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync MIT CBA GigaLean Repository index.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="Repository root directory.")
    parser.add_argument("--force", action="store_true", help="Force fresh blobless clone even on SHA match.")
    parser.add_argument("--reclassify", action="store_true", help="Re-run classifier on existing shards without cloning.")
    parser.add_argument("--max-workers", type=int, default=8, help="Concurrent repo workers.")
    parser.add_argument("--only", action="append", default=None, help="Restrict sync to specific owner/repo.")
    parser.add_argument("--skip-megatheorems", action="store_true", help="Skip GitHub Code Search megatheorem query.")
    parser.add_argument("--skip-discovery", action="store_true", help="Skip auto-discovery rules (curated + accepted submissions only).")
    parser.add_argument("--max-new-repos", type=int, default=0, help="Bound newly auto-discovered repos cloned per run (0 = unlimited).")
    parser.add_argument("--skip-trending", action="store_true", help="Skip regenerating api/trending.json after render.")
    args = parser.parse_args()

    only_set = set(args.only) if args.only else None
    summary, taxonomy, changes = sync_all(
        args.root.resolve(),
        force=args.force,
        reclassify=args.reclassify,
        max_workers=args.max_workers,
        only=only_set,
        skip_megatheorems=args.skip_megatheorems,
        skip_discovery=args.skip_discovery,
        max_new_repos=args.max_new_repos,
    )
    render_all(args.root.resolve())
    if not args.skip_trending:
        try:
            from scripts.build_trending import build_trending
            from gigalean.common import write_json

            t_doc = build_trending(args.root.resolve())
            write_json(args.root.resolve() / "api" / "trending.json", t_doc)
        except Exception as exc:
            print(f"[warn] trending refresh skipped: {exc}", file=sys.stderr)

    print("=== MIT CBA GigaLean Sync Complete ===")
    print(f"Checked UTC      : {summary['checked_at_utc']}")
    print(f"Lean 4 Files     : {summary['lean4_total_files']:,} ({summary['lean4_repositories']} repos)")
    print(f"Grand Total      : {summary['grand_total_formal_files']:,} formal files ({summary['total_repositories']} repos)")
    print(f"Formalized Papers: {summary['total_formalized_papers']:,} (+{summary['afp_entries']:,} AFP entries)")
    print(f"MIT CBA Lean 4   : {summary['mit_cba_lean_files']:,}")
    print(f"Megatheorems     : {summary['megatheorem_decl_files']:,} decl files / {summary['megatheorem_corollary_files']:,} corollary files")
    print(f"Domains Active   : {taxonomy['domain_count']}")
    print(f"Index Size (gz)  : {summary['index_gz_bytes'] / 1e6:.2f} MB")
    print(f"Duration         : {summary['crawl_stats']['duration_sec']}s | statuses={summary['crawl_stats']['status_counts']}")
    print(f"Material Change  : {changes['has_material_change']} (truncated={len(summary['truncated_repositories'])})")


if __name__ == "__main__":
    main()
