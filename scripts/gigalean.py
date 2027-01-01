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
    p_search.add_argument("--exclude-flagged", dest="exclude_flagged", action="store_true")
    p_search.add_argument("--sorry-free", action="store_true", help="Exclude modules containing sorry/admit/sorryAx (default ON).")
    p_search.add_argument("--include-sorry", action="store_true", help="Include incomplete proofs containing sorry/admit/sorryAx.")
    p_search.add_argument("--t0-only", action="store_true", help="Return only T0 kernel-verified modules.")
    p_search.add_argument("--lean-version", default=None)
    p_search.add_argument("--commit-sha", default=None)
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
    p_ts.add_argument("--exclude-private", action="store_true")
    p_ts.add_argument("--sorry-free", action="store_true", help="Exclude sorry declarations (default ON).")
    p_ts.add_argument("--include-sorry", action="store_true", help="Include sorry declarations.")
    p_ts.add_argument("--t0-only", action="store_true", help="Return only T0 kernel-verified declarations.")
    p_ts.add_argument("--lean-version", default=None)
    p_ts.add_argument("--commit-sha", default=None)
    p_ts.add_argument("--no-compiled", action="store_true", help="Disable compiled .olean elaborated-type index.")
    p_ts.add_argument("--no-deduplicate", action="store_true", help="Disable canonical cross-repo deduplication.")
    p_ts.add_argument("--no-upstream", action="store_true", help="Search only GigaLean's local declaration index (skip external Mathlib4 .olean pass-through).")
    p_ts.add_argument("--limit", type=int, default=20)
    add_json(p_ts)

    p_tsb = sub.add_parser("typesearch-batch", help="Batch up to 16 type-search queries locally.")
    p_tsb.add_argument("queries", nargs="+")
    p_tsb.add_argument("--repo", default=None)
    p_tsb.add_argument("--domain", default=None)
    p_tsb.add_argument("--kind", default=None)
    p_tsb.add_argument("--prefer-cslib", nargs="?", const="true", choices=["auto", "true", "false"], default="auto")
    p_tsb.add_argument("--lake-manifest", type=Path, default=None)
    p_tsb.add_argument("--include-private", action="store_true")
    p_tsb.add_argument("--no-prefer-mathlib", action="store_true")
    p_tsb.add_argument("--include-sorry", action="store_true")
    p_tsb.add_argument("--t0-only", action="store_true")
    p_tsb.add_argument("--no-compiled", action="store_true")
    p_tsb.add_argument("--no-deduplicate", action="store_true")
    p_tsb.add_argument("--include-upstream", action="store_true")
    p_tsb.add_argument("--lean-version", default=None)
    p_tsb.add_argument("--limit-per-query", type=int, default=6)
    p_tsb.add_argument("--merged-limit", type=int, default=12)
    add_json(p_tsb)

    p_hyb = sub.add_parser("hybrid", help="Chat 1.2 Stage 1 hybrid retrieval across declarations, modules, and papers.")
    p_hyb.add_argument("query")
    p_hyb.add_argument("--domain", default=None)
    p_hyb.add_argument("--repo", default=None)
    p_hyb.add_argument("--verified-only", action="store_true")
    p_hyb.add_argument("--include-private", action="store_true")
    p_hyb.add_argument("--no-prefer-mathlib", action="store_true")
    p_hyb.add_argument("--prefer-cslib", nargs="?", const="true", choices=["auto", "true", "false"], default="auto")
    p_hyb.add_argument("--lake-manifest", type=Path, default=None)
    p_hyb.add_argument("--include-sorry", action="store_true")
    p_hyb.add_argument("--t0-only", action="store_true")
    p_hyb.add_argument("--no-compiled", action="store_true")
    p_hyb.add_argument("--no-deduplicate", action="store_true")
    p_hyb.add_argument("--lean-version", default=None)
    p_hyb.add_argument("--limit", type=int, default=12)
    p_hyb.add_argument("--paper-limit", type=int, default=6)
    add_json(p_hyb)

    p_subg = sub.add_parser("subgoal-retrieve", help="v10 P1 mid-proof retrieval from failed proof + Lean diagnostics.")
    p_subg.add_argument("--goal", default="")
    p_subg.add_argument("--diagnostic", default="")
    p_subg.add_argument("--failed-code", default="")
    p_subg.add_argument("--file", type=Path, default=None)
    p_subg.add_argument("--query", dest="queries", action="append", default=[])
    p_subg.add_argument("--max-queries", type=int, default=4)
    p_subg.add_argument("--repo", default=None)
    p_subg.add_argument("--domain", default=None)
    p_subg.add_argument("--prefer-cslib", nargs="?", const="true", choices=["auto", "true", "false"], default="auto")
    p_subg.add_argument("--lake-manifest", type=Path, default=None)
    p_subg.add_argument("--no-prefer-mathlib", action="store_true")
    p_subg.add_argument("--allow-sorry", action="store_true")
    p_subg.add_argument("--t0-only", action="store_true")
    p_subg.add_argument("--no-compiled", action="store_true")
    p_subg.add_argument("--no-deduplicate", action="store_true")
    p_subg.add_argument("--lean-version", default=None)
    p_subg.add_argument("--merged-limit", type=int, default=8)
    add_json(p_subg)

    p_trans = sub.add_parser("translate", help="Deterministic zero-LLM Lean 4 -> English reader (EST/STE).")
    p_trans.add_argument("source", nargs="?", default=None)
    p_trans.add_argument("--file", type=Path, default=None)
    p_trans.add_argument("--repo", default=None)
    p_trans.add_argument("--path", default=None)
    p_trans.add_argument("--register", choices=["est", "ste"], default="est")
    p_trans.add_argument("--include-spec-audit", action="store_true")
    p_trans.add_argument("--informal", default=None)
    add_json(p_trans)

    p_sa = sub.add_parser("spec-audit", help="Statement-specification alignment audit on Lean 4 source.")
    p_sa.add_argument("source", nargs="?", default=None)
    p_sa.add_argument("--file", type=Path, default=None)
    p_sa.add_argument("--informal", default=None)
    p_sa.add_argument("--register", choices=["est", "ste"], default="est")
    p_sa.add_argument("--mode", choices=["declaration", "proposition"], default="declaration")
    p_sa.add_argument("--run-turbo-lean", action="store_true")
    p_sa.add_argument("--run-falsify", action="store_true")
    add_json(p_sa)

    p_al = sub.add_parser("audit-lean", help="Static sorry/axiom/@[megatheorem] audit on a local Lean file or snippet.")
    p_al.add_argument("source", nargs="?", default=None)
    p_al.add_argument("--file", type=Path, default=None)
    add_json(p_al)

    p_t0c = sub.add_parser("t0-coverage", help="Local corpus T0 kernel verification coverage.")
    p_t0c.add_argument("--top-pools", type=int, default=20)
    add_json(p_t0c)

    p_t0r = sub.add_parser("t0-receipt", help="Fetch local T0 receipt by --cone or --repo + --path.")
    p_t0r.add_argument("--cone", default=None)
    p_t0r.add_argument("--repo", default=None)
    p_t0r.add_argument("--path", default=None)
    add_json(p_t0r)

    p_t3 = sub.add_parser("t3", help="Local Transitive-T3 static audit queries (summary, repo, file).")
    p_t3_sub = p_t3.add_subparsers(dest="t3_cmd", required=True)
    p_t3_sum = p_t3_sub.add_parser("summary")
    p_t3_sum.add_argument("--top-pools", type=int, default=20)
    add_json(p_t3_sum)
    p_t3_repo = p_t3_sub.add_parser("repo")
    p_t3_repo.add_argument("repo")
    p_t3_repo.add_argument("--include-files", action="store_true")
    p_t3_repo.add_argument("--t3-status", default=None)
    p_t3_repo.add_argument("--limit", type=int, default=100)
    add_json(p_t3_repo)
    p_t3_file = p_t3_sub.add_parser("file")
    p_t3_file.add_argument("repo")
    p_t3_file.add_argument("path")
    add_json(p_t3_file)

    p_vbm = sub.add_parser("vbm", help="Local Layer-3 VBMVerifiedStore commands (list, get, audit, audit-toolchain, export).")
    p_vbm.add_argument("--db", type=Path, default=None, help="Path to VBM SQLite store (default: .cache/clm_store.json).")
    p_vbm_sub = p_vbm.add_subparsers(dest="vbm_cmd", required=True)
    p_vbm_list = p_vbm_sub.add_parser("list")
    p_vbm_list.add_argument("-q", "--query", default=None)
    p_vbm_list.add_argument("--domain", default=None)
    p_vbm_list.add_argument("--status", choices=["ACTIVE", "RETRACTED"], default=None)
    p_vbm_list.add_argument("--lean-toolchain", default=None)
    p_vbm_list.add_argument("--structural-query", default=None)
    p_vbm_list.add_argument("--limit", type=int, default=50)
    p_vbm_list.add_argument("--offset", type=int, default=0)
    add_json(p_vbm_list)
    p_vbm_get = p_vbm_sub.add_parser("get")
    p_vbm_get.add_argument("block_id")
    add_json(p_vbm_get)
    add_json(p_vbm_sub.add_parser("audit"))
    p_vbm_tc = p_vbm_sub.add_parser("audit-toolchain")
    p_vbm_tc.add_argument("--target-toolchain", default="leanprover/lean4:v4.37.1")
    p_vbm_tc.add_argument("--retract", action="store_true")
    add_json(p_vbm_tc)
    p_vbm_exp = p_vbm_sub.add_parser("export")
    p_vbm_exp.add_argument("--block-ids", default=None)
    p_vbm_exp.add_argument("--include-retracted", action="store_true")
    p_vbm_exp.add_argument("--target-toolchain", default=None)
    add_json(p_vbm_exp)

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
            exclude_flagged=args.exclude_flagged,
            sorry_free=not args.include_sorry,
            t0_only=args.t0_only,
            lean_version=args.lean_version,
            commit_sha=args.commit_sha,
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
            exclude_private=bool(args.exclude_private),
            prefer_mathlib=bool(args.prefer_mathlib),
            prefer_cslib=prefer_cslib,
            sorry_free=not args.include_sorry,
            t0_only=bool(args.t0_only),
            lean_version=args.lean_version,
            commit_sha=args.commit_sha,
            include_compiled=not args.no_compiled,
            deduplicate=not args.no_deduplicate,
            include_upstream=not args.no_upstream,
            limit=args.limit,
        )
        _emit(res, args.json)
    elif args.cmd == "typesearch-batch":
        from gigalean.loogle_engine import manifest_requires_cslib

        prefer_cslib = None if args.prefer_cslib == "auto" else (args.prefer_cslib == "true")
        if prefer_cslib is None and args.lake_manifest is not None:
            if manifest_requires_cslib(args.lake_manifest, allow_filesystem=True):
                prefer_cslib = True
        res = env.type_search_batch(
            args.queries[:16],
            repo=args.repo,
            domain=args.domain,
            kind=args.kind,
            exclude_private=not args.include_private,
            prefer_mathlib=(not args.no_prefer_mathlib) and (not args.repo),
            prefer_cslib=prefer_cslib,
            sorry_free=not args.include_sorry,
            t0_only=bool(args.t0_only),
            lean_version=args.lean_version,
            include_compiled=not args.no_compiled,
            deduplicate=not args.no_deduplicate,
            include_upstream=bool(args.include_upstream),
            limit_per_query=args.limit_per_query,
            merged_limit=args.merged_limit,
        )
        _emit(res, args.json)
    elif args.cmd == "hybrid":
        from gigalean.loogle_engine import manifest_requires_cslib

        prefer_cslib = None if args.prefer_cslib == "auto" else (args.prefer_cslib == "true")
        if prefer_cslib is None and args.lake_manifest is not None:
            if manifest_requires_cslib(args.lake_manifest, allow_filesystem=True):
                prefer_cslib = True
        res = env.hybrid_search(
            args.query,
            domain=args.domain,
            repo=args.repo,
            verified_only=bool(args.verified_only),
            prefer_mathlib=(not args.no_prefer_mathlib) and (not args.repo),
            prefer_cslib=prefer_cslib,
            exclude_private=not args.include_private,
            sorry_free=not args.include_sorry,
            t0_only=bool(args.t0_only),
            lean_version=args.lean_version,
            include_compiled=not args.no_compiled,
            deduplicate=not args.no_deduplicate,
            limit=args.limit,
            paper_limit=args.paper_limit,
        )
        _emit(res, args.json)
    elif args.cmd == "subgoal-retrieve":
        from gigalean.loogle_engine import manifest_requires_cslib

        prefer_cslib = None if args.prefer_cslib == "auto" else (args.prefer_cslib == "true")
        if prefer_cslib is None and args.lake_manifest is not None:
            if manifest_requires_cslib(args.lake_manifest, allow_filesystem=True):
                prefer_cslib = True
        failed_code = args.failed_code or (args.file.read_text(encoding="utf-8") if args.file else "")
        res = env.subgoal_retrieve(
            goal_statement=args.goal,
            diagnostic=args.diagnostic,
            failed_code=failed_code,
            queries=args.queries or None,
            max_queries=args.max_queries,
            repo=args.repo,
            domain=args.domain,
            prefer_mathlib=(not args.no_prefer_mathlib) and (not args.repo),
            prefer_cslib=prefer_cslib,
            sorry_free=not args.allow_sorry,
            t0_only=bool(args.t0_only),
            lean_version=args.lean_version,
            include_compiled=not args.no_compiled,
            deduplicate=not args.no_deduplicate,
            merged_limit=args.merged_limit,
        )
        _emit(res, args.json)
    elif args.cmd == "translate":
        from gigalean.lean_to_english import translate_declarations, translate_lean
        from gigalean.spec_alignment import audit_statement_alignment

        if args.repo and args.path:
            sliced = env.read_decls(args.repo, args.path)
            res = translate_declarations(list(sliced.get("declarations") or []), register=args.register)
        else:
            src = args.file.read_text(encoding="utf-8") if args.file else (args.source or "")
            if not src.strip():
                raise SystemExit("Provide Lean 4 source, --file, or --repo + --path.")
            res = translate_lean(src, register=args.register)
            if args.include_spec_audit:
                res["spec_audit"] = audit_statement_alignment(
                    src, informal_statement=args.informal, register=args.register, run_turbo_lean=False
                )
        _emit(res, args.json)
    elif args.cmd == "spec-audit":
        from gigalean.spec_alignment import audit_statement_alignment

        src = args.file.read_text(encoding="utf-8") if args.file else (args.source or "")
        if not src.strip():
            raise SystemExit("Provide Lean 4 source or --file.")
        _emit(
            audit_statement_alignment(
                src,
                informal_statement=args.informal,
                register=args.register,
                mode=args.mode,
                run_turbo_lean=bool(args.run_turbo_lean),
                run_falsify=bool(args.run_falsify),
            ),
            args.json,
        )
    elif args.cmd == "audit-lean":
        from gigalean.submissions import audit_lean_code

        src = args.file.read_text(encoding="utf-8") if args.file else (args.source or "")
        _emit({"ok": True, "audit": audit_lean_code(src)}, args.json)
    elif args.cmd == "t0-coverage":
        from gigalean.analytics import resolve_analytics_db_path
        from gigalean.t0_corpus import query_t0_coverage, resolve_t0_receipts_db_path
        from gigalean.t3_audit import resolve_t3_db_path

        t3_p = resolve_t3_db_path(args.root)
        t0_p = resolve_t0_receipts_db_path(args.root, t3_db_path=t3_p)
        _emit(query_t0_coverage(t3_p, t0_p, analytics_db_path=resolve_analytics_db_path(args.root), top_pools=args.top_pools), args.json)
    elif args.cmd == "t0-receipt":
        from gigalean.t0_corpus import query_cone_receipt, query_file_t0, resolve_t0_receipts_db_path
        from gigalean.t3_audit import resolve_t3_db_path

        t3_p = resolve_t3_db_path(args.root)
        t0_p = resolve_t0_receipts_db_path(args.root, t3_db_path=t3_p)
        if args.cone:
            _emit(query_cone_receipt(t0_p, args.cone) or {"ok": False, "error": "not_found"}, args.json)
        elif args.repo and args.path:
            _emit(query_file_t0(t3_p, t0_p, args.repo, args.path) or {"ok": False, "error": "not_found"}, args.json)
        else:
            raise SystemExit("Provide --cone <sha256> or both --repo and --path.")
    elif args.cmd == "t3":
        from gigalean.t3_audit import query_file_t3, query_repo_t3, query_t3_summary, resolve_t3_db_path

        t3_p = resolve_t3_db_path(args.root)
        if args.t3_cmd == "summary":
            _emit(query_t3_summary(t3_p, top_pools=args.top_pools), args.json)
        elif args.t3_cmd == "repo":
            _emit(query_repo_t3(t3_p, args.repo, include_files=args.include_files, t3_status=args.t3_status, limit=args.limit) or {"ok": False, "error": "not_found"}, args.json)
        elif args.t3_cmd == "file":
            _emit(query_file_t3(t3_p, args.repo, args.path) or {"ok": False, "error": "not_found"}, args.json)
    elif args.cmd == "vbm":
        from gigalean.vbm_bridge import VBMVerifiedStore

        store = VBMVerifiedStore(args.db or (args.root / ".cache" / "clm_store.json"))
        if args.vbm_cmd == "list":
            _emit(
                store.search_blocks(
                    query=args.query,
                    domain=args.domain,
                    status=args.status,
                    lean_toolchain=args.lean_toolchain,
                    structural_query=args.structural_query,
                    limit=args.limit,
                    offset=args.offset,
                ),
                args.json,
            )
        elif args.vbm_cmd == "get":
            _emit(store.get_block_with_receipt(args.block_id) or {"ok": False, "error": "not_found"}, args.json)
        elif args.vbm_cmd == "audit":
            _emit({"affected": store.audit_upstream_changes(args.root / "api" / "changes.json"), "stats": store.stats()}, args.json)
        elif args.vbm_cmd == "audit-toolchain":
            if args.retract:
                _emit(store.retract_on_toolchain_change(args.target_toolchain), args.json)
            else:
                _emit({"audit": store.audit_toolchain_drift(args.target_toolchain), "stats": store.stats()}, args.json)
        elif args.vbm_cmd == "export":
            ids = [x.strip() for x in (args.block_ids or "").split(",") if x.strip()] or None
            _emit(store.export_local_bundle(block_ids=ids, include_retracted=args.include_retracted, target_toolchain=args.target_toolchain), args.json)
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
