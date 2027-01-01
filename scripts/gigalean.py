"""Agent & human CLI for querying, slicing, and fetching from MIT CBA GigaLean."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# ruff: noqa: E402 -- repository root is added for standalone invocation
from gigalean.common import repo_slug
from gigalean.indexer import build_sqlite_fts
from gigalean.leaderboard import GigaLeanLeaderboard
from gigalean.loogle_engine import build_decls_sqlite_fts
from gigalean.rlm_env import GigaLeanRLMEnv


def _emit(data: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, (dict, list)):
                print(f"{k}: {json.dumps(v, ensure_ascii=False)[:180]}")
            else:
                print(f"{k}: {v}")
    elif isinstance(data, list):
        for idx, item in enumerate(data, 1):
            print(f"[{idx}] {json.dumps(item, ensure_ascii=False)}")
    else:
        print(data)


def cmd_fetch(env: GigaLeanRLMEnv, args: argparse.Namespace) -> dict[str, Any]:
    info = env.repo_info(args.repo)
    if not info:
        raise SystemExit(f"Unknown repository in catalog: {args.repo}")
    sha = info.get("head_sha") or info.get("default_branch", "main")
    if args.file_path:
        fetched = env.fetch_file(args.repo, args.file_path)
        return fetched

    dest_dir = Path(args.dest).resolve() / repo_slug(args.repo)
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    if dest_dir.exists():
        subprocess.run(["git", "-C", str(dest_dir), "fetch", "--depth=1", "origin", sha], check=True)
        subprocess.run(["git", "-C", str(dest_dir), "checkout", "--force", sha], check=True)
    else:
        clone_cmd = ["git", "clone", "--filter=blob:none", "--depth=1", f"https://github.com/{args.repo}.git", str(dest_dir)]
        if args.path_prefix:
            clone_cmd.insert(3, "--sparse")
        subprocess.run(clone_cmd, check=True)
        subprocess.run(["git", "-C", str(dest_dir), "checkout", "--force", sha], check=False)
        if args.path_prefix:
            subprocess.run(["git", "-C", str(dest_dir), "sparse-checkout", "set", args.path_prefix], check=True)
    return {"repo": args.repo, "head_sha": sha, "dest": str(dest_dir), "sparse_prefix": args.path_prefix}


def main() -> None:
    parser = argparse.ArgumentParser(description="Query MIT CBA GigaLean Repository.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="GigaLean repo root.")
    parser.add_argument("--mirror-root", type=Path, default=None, help="Optional local mirror directory.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_json(p: argparse.ArgumentParser) -> None:
        p.add_argument("--json", action="store_true", help="Print JSON output.")

    add_json(sub.add_parser("stats", help="Show live headline corpus totals."))
    add_json(sub.add_parser("domains", help="List auto-classified domains and file counts."))

    p_repos = sub.add_parser("repos", help="List linked repositories with pinned SHAs.")
    p_repos.add_argument("--tier", default=None)
    p_repos.add_argument("--domain", default=None)
    p_repos.add_argument("--assistant", default=None)
    p_repos.add_argument("--trust-level", dest="trust_level", default=None, choices=["verified_core", "curated", "community"])
    p_repos.add_argument("--verified-only", dest="verified_only", action="store_true")
    add_json(p_repos)

    p_search = sub.add_parser("search", help="Search all formal files via SQLite FTS5.")
    p_search.add_argument("query")
    p_search.add_argument("--domain", default=None)
    p_search.add_argument("--repo", default=None)
    p_search.add_argument("--assistant", default=None)
    p_search.add_argument("--tier", default=None)
    p_search.add_argument("--trust-level", dest="trust_level", default=None, choices=["verified_core", "curated", "community"])
    p_search.add_argument("--verified-only", dest="verified_only", action="store_true")
    p_search.add_argument("--limit", type=int, default=20)
    add_json(p_search)

    p_papers = sub.add_parser("papers", help="Search distinct formalized papers.")
    p_papers.add_argument("query", nargs="?", default="")
    p_papers.add_argument("--domain", default=None)
    p_papers.add_argument("--limit", type=int, default=20)
    add_json(p_papers)

    p_decls = sub.add_parser("decls", help="Extract declarations (no proof bodies) from a file.")
    p_decls.add_argument("repo")
    p_decls.add_argument("path")
    p_decls.add_argument("--cursor")
    p_decls.add_argument("--max-decls", type=int, default=200)
    add_json(p_decls)

    p_decl = sub.add_parser("decl", help="Read one pinned source header by type search ID.")
    p_decl.add_argument("decl_id")
    add_json(p_decl)

    p_imp = sub.add_parser("imports", help="Inspect Lean imports and resolved target repos.")
    p_imp.add_argument("repo")
    p_imp.add_argument("path")
    add_json(p_imp)

    p_mega = sub.add_parser("megatheorems", help="Inspect @[megatheorem] / axiom declarations in a file.")
    p_mega.add_argument("repo")
    p_mega.add_argument("path")
    add_json(p_mega)

    p_fetch = sub.add_parser("fetch", help="Fetch a pinned file or sparse checkout a repo at pinned SHA.")
    p_fetch.add_argument("repo")
    p_fetch.add_argument("--file", dest="file_path", default=None, help="Fetch a single file path via pinned raw URL.")
    p_fetch.add_argument("--prefix", dest="path_prefix", default=None, help="Sparse checkout directory prefix.")
    p_fetch.add_argument("--dest", default=".cache/checkouts", help="Checkout destination directory.")
    add_json(p_fetch)

    p_ts = sub.add_parser("typesearch", aliases=["loogle"], help="Type Search: type-signature & conclusion search across GigaLean decls + Mathlib4 .olean.")
    p_ts.add_argument("query")
    p_ts.add_argument("--repo", default=None)
    p_ts.add_argument("--domain", default=None)
    p_ts.add_argument("--kind", default=None)
    p_ts.add_argument("--prefer-mathlib", action="store_true", help="Prioritize Mathlib 4 / Lean 4 core declarations.")
    p_ts.add_argument(
        "--prefer-cslib",
        nargs="?",
        const="true",
        choices=["auto", "true", "false"],
        default="auto",
        help="Boost leanprover/cslib into core stack (default: auto for CS/verification domains or cslib lake-manifest; bare --prefer-cslib implies true).",
    )
    p_ts.add_argument("--lake-manifest", type=Path, default=None, help="Optional lake-manifest.json path to auto-detect cslib dependency.")
    p_ts.add_argument("--no-upstream", action="store_true", help="Search only GigaLean's local declaration index (skip external Mathlib4 .olean pass-through).")
    p_ts.add_argument("--limit", type=int, default=20)
    add_json(p_ts)

    p_lb = sub.add_parser("leaderboard", help="Query Missing Lemma / @[megatheorem] Leaderboard targets.")
    p_lb.add_argument("--kind", choices=["megatheorem", "sorry", "axiom"], default=None)
    p_lb.add_argument("--domain", default=None)
    p_lb.add_argument("--repo", default=None)
    p_lb.add_argument("--query", "-q", default=None)
    p_lb.add_argument("--sort", choices=["impact", "fanout", "refs", "shortest"], default="impact")
    p_lb.add_argument("--limit", type=int, default=20)
    p_lb.add_argument("--offset", type=int, default=0)
    add_json(p_lb)

    p_db = sub.add_parser("build-db", help="Force rebuild local SQLite FTS5 cache (files + declarations).")
    add_json(p_db)

    p_rlm = sub.add_parser("rlm-demo", help="Print the RLM REPL system prompt & verify live env.")
    add_json(p_rlm)

    args = parser.parse_args()
    env = GigaLeanRLMEnv(args.root, mirror_root=args.mirror_root)

    if args.cmd == "stats":
        s = env.stats()
        compact = {
            "checked_at_utc": s.get("checked_at_utc"),
            "lean4_total_files": s.get("lean4_total_files"),
            "cross_assistant_total_files": s.get("cross_assistant_total_files"),
            "grand_total_formal_files": s.get("grand_total_formal_files"),
            "total_repositories": s.get("total_repositories"),
            "total_formalized_papers": s.get("total_formalized_papers"),
            "afp_entries": s.get("afp_entries"),
            "mit_cba_lean_files": s.get("mit_cba_lean_files"),
            "megatheorem_decl_files": s.get("megatheorem_decl_files"),
            "megatheorem_corollary_files": s.get("megatheorem_corollary_files"),
            "domain_count": s.get("domain_count"),
            "index_gz_bytes": s.get("index_gz_bytes"),
            "upstream_size_kb_lean4": s.get("upstream_size_kb_lean4"),
        }
        _emit(compact, args.json)
    elif args.cmd == "domains":
        doms = [{"slug": d["slug"], "label": d["label"], "formal_files": d["formal_files"], "repo_count": d["repo_count"]} for d in env.domains()]
        _emit(doms, args.json)
    elif args.cmd == "repos":
        rs = [
            {
                "full_name": r["full_name"],
                "tier": r["tier"],
                "trust_level": r.get("trust_level", "curated"),
                "proof_assistant": r["proof_assistant"],
                "formal_files": r["formal_files"],
                "head_sha": r.get("head_sha"),
                "primary_domain": r.get("primary_domain"),
            }
            for r in env.repos(
                tier=args.tier,
                domain=args.domain,
                assistant=args.assistant,
                trust_level=args.trust_level,
                verified_only=args.verified_only,
            )
        ]
        _emit(rs, args.json)
    elif args.cmd == "search":
        hits = env.search(
            args.query,
            domain=args.domain,
            repo=args.repo,
            assistant=args.assistant,
            tier=args.tier,
            trust_level=args.trust_level,
            verified_only=args.verified_only,
            limit=args.limit,
        )
        _emit(hits, args.json)
    elif args.cmd == "papers":
        rows = env.papers(args.query, domain=args.domain, limit=args.limit)
        _emit(rows, args.json)
    elif args.cmd == "decls":
        _emit(env.read_decls(args.repo, args.path, cursor=args.cursor, max_decls=args.max_decls), args.json)
    elif args.cmd == "decl":
        _emit(env.get_decl(args.decl_id), args.json)
    elif args.cmd == "imports":
        _emit(env.imports(args.repo, args.path), args.json)
    elif args.cmd == "megatheorems":
        _emit(env.megatheorems(args.repo, args.path), args.json)
    elif args.cmd == "fetch":
        _emit(cmd_fetch(env, args), args.json)
    elif args.cmd in ("typesearch", "loogle"):
        from gigalean.loogle_engine import manifest_requires_cslib

        prefer_cslib = None if args.prefer_cslib == "auto" else (args.prefer_cslib == "true")
        if prefer_cslib is None and args.lake_manifest is not None:
            if manifest_requires_cslib(args.lake_manifest, allow_filesystem=True):
                prefer_cslib = True
        res = env.type_search(
            args.query,
            repo=args.repo,
            domain=args.domain,
            kind=args.kind,
            prefer_mathlib=bool(args.prefer_mathlib),
            prefer_cslib=prefer_cslib,
            include_upstream=not args.no_upstream,
            limit=args.limit,
        )
        _emit(res, args.json)
    elif args.cmd == "leaderboard":
        lb = GigaLeanLeaderboard(args.root)
        res = lb.query(
            kind=args.kind,
            domain=args.domain,
            repo=args.repo,
            q=args.query,
            sort=args.sort,
            limit=args.limit,
            offset=args.offset,
        )
        _emit(res, args.json)
    elif args.cmd == "build-db":
        dbp = build_sqlite_fts(args.root, force=True)
        decls_dbp = build_decls_sqlite_fts(args.root, force=True)
        _emit(
            {
                "db_path": str(dbp),
                "size_bytes": dbp.stat().st_size,
                "decls_db_path": str(decls_dbp),
                "decls_size_bytes": decls_dbp.stat().st_size,
            },
            args.json,
        )
    elif args.cmd == "rlm-demo":
        prompt = env.prompt_summary()
        if args.json:
            _emit({"prompt_summary": prompt, "stats": env.stats()}, True)
        else:
            print(prompt)


if __name__ == "__main__":
    main()
