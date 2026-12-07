#!/usr/bin/env python3
"""Daily candidate discovery sweep for emerging Lean 4 repositories across Reservoir & GitHub.

Writes untracked candidate discoveries (outside current api/repos.json) to api/candidates.json
for rapid review or automated admission into MIT CBA GigaLean.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.classifier import infer_repo_default_domain
from gigalean.common import read_json, utcnow_iso, write_json
from gigalean.crawler import discover_from_reservoir_index, gh_api_json, resolve_remote_head_sha


def _collect_candidates(
    repo_root: Path,
    *,
    lookback_days: int = 14,
    min_stars_search: int = 5,
    min_stars_reservoir: int = 3,
    max_candidates: int = 100,
    verify_remote: bool = True,
) -> dict[str, Any]:
    existing_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    existing_names = {r["full_name"] for r in existing_doc.get("repositories", [])}
    registry = read_json(repo_root / "config" / "registry.json", {}) or {}
    excl = {"ricfulop/mit-cba-gigalean", "ricfulop/mit-cba-gigalean-corpus", "leanprover-community/leanprover-community.github.io"}
    for rule in registry.get("auto_discover", []):
        excl.update(rule.get("exclude", []))

    seen: dict[str, dict[str, Any]] = {}

    # 1. Broader Reservoir sweep (stars >= min_stars_reservoir)
    try:
        res_cfgs, res_meta = discover_from_reservoir_index(
            {
                "repo": "leanprover/reservoir-index",
                "branch": "master",
                "min_stars": min_stars_reservoir,
                "max_repos": 400,
                "exclude": sorted(excl),
                "tier": "community-discovered",
            }
        )
        for cfg in res_cfgs:
            fn = cfg["full_name"]
            if fn in existing_names or fn in excl or fn in seen:
                continue
            m = res_meta.get(fn, {})
            seen[fn] = {
                "full_name": fn,
                "html_url": m.get("html_url") or f"https://github.com/{fn}",
                "stars": int(m.get("stargazers_count") or 0),
                "default_branch": m.get("default_branch") or "main",
                "pushed_at": m.get("pushed_at"),
                "description": m.get("description") or "",
                "suggested_domain": cfg["default_domain"],
                "discovery_source": "reservoir_index",
            }
    except Exception as exc:
        print(f"[candidates] reservoir warning: {exc}", file=sys.stderr)

    # 2. Recent GitHub Lean 4 search across math, tensors/GPU, circuits/HDL/ZK, and physics/quantum
    since = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    queries = [
        f"language:Lean fork:false archived:false pushed:>={since} stars:>={min_stars_search}",
        f"language:Lean fork:false archived:false pushed:>={since} (tensor OR gpu OR cuda OR mlir OR autograd) stars:>=2",
        f"language:Lean fork:false archived:false pushed:>={since} (circuit OR hardware OR verilog OR rtl OR hdl) stars:>=2",
        f"language:Lean fork:false archived:false pushed:>={since} (zk OR snark OR stark OR r1cs OR zkevm) stars:>=2",
        f"language:Lean fork:false archived:false pushed:>={since} (physics OR quantum OR qubit OR qec OR relativity) stars:>=2",
    ]
    for q in queries:
        try:
            resp = gh_api_json(
                "search/repositories",
                {"q": q, "sort": "stars", "order": "desc", "per_page": "30"},
            )
            for row in resp.get("items", []):
                fn = row.get("full_name", "")
                if not fn or fn in existing_names or fn in excl or fn in seen:
                    continue
                if row.get("fork") or row.get("private") or row.get("archived"):
                    continue
                desc = (row.get("description") or "").strip()
                topics = [str(t) for t in (row.get("topics") or [])]
                seen[fn] = {
                    "full_name": fn,
                    "html_url": row.get("html_url") or f"https://github.com/{fn}",
                    "stars": int(row.get("stargazers_count") or 0),
                    "default_branch": row.get("default_branch") or "main",
                    "pushed_at": row.get("pushed_at"),
                    "description": desc,
                    "suggested_domain": infer_repo_default_domain(fn, desc, topics),
                    "discovery_source": "github_search",
                }
        except Exception as exc:
            print(f"[candidates] search warning for {q!r}: {exc}", file=sys.stderr)

    ordered = sorted(seen.values(), key=lambda c: (-c["stars"], c.get("pushed_at") or "", c["full_name"]))
    if max_candidates > 0:
        ordered = ordered[:max_candidates]

    if verify_remote and ordered:
        verified: list[dict[str, Any]] = []
        for cand in ordered:
            sha = resolve_remote_head_sha(cand["full_name"], cand["default_branch"])
            if sha:
                cand["head_sha"] = sha
                verified.append(cand)
        ordered = verified

    return {
        "checked_at_utc": utcnow_iso(),
        "lookback_days": lookback_days,
        "candidate_count": len(ordered),
        "candidates": ordered,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover newly created or active Lean 4 candidate repos.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--lookback-days", type=int, default=14)
    parser.add_argument("--min-stars-search", type=int, default=5)
    parser.add_argument("--min-stars-reservoir", type=int, default=3)
    parser.add_argument("--max-candidates", type=int, default=100)
    parser.add_argument("--no-verify-remote", action="store_true")
    args = parser.parse_args()

    root = args.root.resolve()
    out_path = args.out or (root / "api" / "candidates.json")
    report = _collect_candidates(
        root,
        lookback_days=args.lookback_days,
        min_stars_search=args.min_stars_search,
        min_stars_reservoir=args.min_stars_reservoir,
        max_candidates=args.max_candidates,
        verify_remote=not args.no_verify_remote,
    )
    write_json(out_path, report)
    print(f"Wrote {report['candidate_count']} candidate repos -> {out_path}")


if __name__ == "__main__":
    main()
