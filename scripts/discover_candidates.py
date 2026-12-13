#!/usr/bin/env python3
"""Daily candidate discovery sweep for emerging Lean 4 repositories across Reservoir, GitHub & Lean Zulip.

Writes untracked candidate discoveries (outside current api/repos.json and curated registry) to
api/candidates.json for rapid review or automated admission into MIT CBA GigaLean.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.classifier import infer_repo_default_domain
from gigalean.common import read_json, utcnow_iso, write_json
from gigalean.crawler import discover_from_reservoir_index, gh_api_json, resolve_remote_head_sha

ZULIP_BASE_URL = "https://leanprover.zulipchat.com"
DEFAULT_ZULIP_CHANNELS: tuple[str, ...] = (
    "Project announcements",
    "AI authored projects",
    "Formal conjectures",
    "Physlib",
    "CSLib",
    "Machine Learning for Theorem Proving",
    "maths",
)
_GH_REPO_URL_RE = re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
_GH_SKIP_OWNERS = {
    "sponsors",
    "features",
    "topics",
    "orgs",
    "marketplace",
    "settings",
    "login",
    "search",
    "explore",
    "trending",
    "notifications",
    "issues",
    "pulls",
    "user-attachments",
}
_GH_SKIP_REPOS = {"issues", "pull", "pulls", "actions", "releases", "wiki", "discussions"}


def _fetch_zulip_channel_messages(
    channel: str,
    *,
    num_before: int = 200,
    timeout: int = 20,
    base_url: str = ZULIP_BASE_URL,
) -> list[dict[str, Any]]:
    """Fetch recent messages from a Lean Zulip web-public channel via the public spectator API."""
    narrow = [
        {"operator": "channels", "operand": "web-public"},
        {"operator": "channel", "operand": channel},
    ]
    query = urllib.parse.urlencode(
        {
            "anchor": "newest",
            "num_before": str(num_before),
            "num_after": "0",
            "narrow": json.dumps(narrow),
            "apply_markdown": "false",
        }
    )
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/json/messages?{query}",
        headers={"User-Agent": "MIT-CBA-GigaLean-Discovery/1.0 (+https://gigalean.org)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return list(payload.get("messages") or [])


def _extract_zulip_github_mentions(
    messages: list[dict[str, Any]],
    *,
    cutoff_ts: int = 0,
    skip_lower: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Extract unique GitHub owner/repo candidates mentioned in Zulip messages."""
    skip = skip_lower or set()
    counts: Counter[str] = Counter()
    meta: dict[str, dict[str, Any]] = {}

    for msg in sorted(messages, key=lambda m: int(m.get("timestamp") or 0), reverse=True):
        ts = int(msg.get("timestamp") or 0)
        if cutoff_ts and ts and ts < cutoff_ts:
            continue
        content = str(msg.get("content") or "")
        channel = str(msg.get("display_recipient") or "")
        topic = str(msg.get("subject") or "")
        seen_in_msg: set[str] = set()
        for owner, repo in _GH_REPO_URL_RE.findall(content):
            repo_clean = repo.rstrip(".,;:!?)\"'`]>")
            if repo_clean.endswith(".git"):
                repo_clean = repo_clean[:-4]
            if (
                owner.lower() in _GH_SKIP_OWNERS
                or len(repo_clean) < 2
                or repo_clean.lower() in _GH_SKIP_REPOS
            ):
                continue
            full = f"{owner}/{repo_clean}"
            key = full.lower()
            if key in skip or key in seen_in_msg:
                continue
            seen_in_msg.add(key)
            counts[key] += 1
            if key not in meta:
                meta[key] = {
                    "full_name": full,
                    "zulip_channel": channel,
                    "zulip_topic": topic,
                    "zulip_last_seen_ts": ts,
                }

    ranked: list[dict[str, Any]] = []
    for key, cnt in counts.most_common():
        entry = dict(meta[key])
        entry["zulip_mentions"] = cnt
        ranked.append(entry)
    return ranked


def _is_lean_repo_metadata(row: dict[str, Any]) -> bool:
    """Return True if GitHub repository metadata indicates a Lean or hybrid-Lean formalization repository."""
    lang = str(row.get("language") or "").strip().lower()
    if lang == "lean":
        return True
    topics = {str(t).strip().lower() for t in (row.get("topics") or [])}
    if topics & {"lean", "lean4", "lean-4", "mathlib", "mathlib4"}:
        return True
    desc = str(row.get("description") or "").lower()
    name = str(row.get("name") or "").lower()
    hay = f"{name} {desc}"
    if any(k in hay for k in ("lean 4", "lean4", "mathlib", "formally verified", "formal verification")):
        return True
    return False


def discover_from_zulip_channels(
    *,
    channels: tuple[str, ...] = DEFAULT_ZULIP_CHANNELS,
    lookback_days: int = 30,
    messages_per_channel: int = 200,
    max_verify: int = 40,
    skip_lower: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Discover new Lean 4 repositories announced on Lean Zulip web-public channels."""
    skip = set(skip_lower or ())
    cutoff_ts = (
        int((datetime.now(timezone.utc) - timedelta(days=lookback_days)).timestamp())
        if lookback_days > 0
        else 0
    )
    all_messages: list[dict[str, Any]] = []
    for ch in channels:
        try:
            all_messages.extend(_fetch_zulip_channel_messages(ch, num_before=messages_per_channel))
        except Exception as exc:
            print(f"[candidates] zulip warning for #{ch}: {exc}", file=sys.stderr)

    mentions = _extract_zulip_github_mentions(all_messages, cutoff_ts=cutoff_ts, skip_lower=skip)
    discovered: list[dict[str, Any]] = []
    verified_lower: set[str] = set(skip)

    for item in mentions[:max_verify]:
        fn_raw = item["full_name"]
        try:
            row = gh_api_json(f"repos/{fn_raw}")
        except Exception:
            continue
        if not isinstance(row, dict) or not row.get("full_name"):
            continue
        if row.get("fork") or row.get("private") or row.get("archived"):
            continue
        if not _is_lean_repo_metadata(row):
            continue
        fn = str(row["full_name"])
        key = fn.lower()
        if key in verified_lower:
            continue
        verified_lower.add(key)
        desc = (row.get("description") or "").strip()
        topics = [str(t) for t in (row.get("topics") or [])]
        discovered.append(
            {
                "full_name": fn,
                "html_url": row.get("html_url") or f"https://github.com/{fn}",
                "stars": int(row.get("stargazers_count") or 0),
                "default_branch": row.get("default_branch") or "main",
                "pushed_at": row.get("pushed_at"),
                "description": desc,
                "suggested_domain": infer_repo_default_domain(fn, desc, topics),
                "discovery_source": "lean_zulip",
                "zulip_channel": item["zulip_channel"],
                "zulip_topic": item["zulip_topic"],
                "zulip_mentions": item["zulip_mentions"],
            }
        )
    return discovered


def _collect_candidates(
    repo_root: Path,
    *,
    lookback_days: int = 14,
    min_stars_search: int = 5,
    min_stars_reservoir: int = 3,
    max_candidates: int = 100,
    verify_remote: bool = True,
    include_zulip: bool = True,
    zulip_lookback_days: int | None = None,
) -> dict[str, Any]:
    existing_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    existing_lower = {str(r["full_name"]).lower() for r in existing_doc.get("repositories", []) if r.get("full_name")}
    registry = read_json(repo_root / "config" / "registry.json", {}) or {}
    for r in registry.get("curated_repos", []):
        if r.get("full_name"):
            existing_lower.add(str(r["full_name"]).lower())
    excl = {
        "ricfulop/mit-cba-gigalean",
        "ricfulop/mit-cba-gigalean-corpus",
        "leanprover-community/leanprover-community.github.io",
    }
    for rule in registry.get("auto_discover", []):
        excl.update(rule.get("exclude", []))
    excl_lower = {x.lower() for x in excl}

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
            key = fn.lower()
            if key in existing_lower or key in excl_lower or key in seen:
                continue
            m = res_meta.get(fn, {})
            seen[key] = {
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
                key = fn.lower()
                if not fn or key in existing_lower or key in excl_lower or key in seen:
                    continue
                if row.get("fork") or row.get("private") or row.get("archived"):
                    continue
                desc = (row.get("description") or "").strip()
                topics = [str(t) for t in (row.get("topics") or [])]
                seen[key] = {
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

    # 3. Lean Zulip web-public channels (#Project announcements, #AI authored projects, etc.)
    if include_zulip:
        z_days = zulip_lookback_days if zulip_lookback_days is not None else max(lookback_days, 30)
        try:
            zulip_cands = discover_from_zulip_channels(
                lookback_days=z_days,
                skip_lower=existing_lower | excl_lower | set(seen.keys()),
            )
            for cand in zulip_cands:
                key = cand["full_name"].lower()
                if key not in seen and key not in existing_lower and key not in excl_lower:
                    seen[key] = cand
        except Exception as exc:
            print(f"[candidates] zulip sweep warning: {exc}", file=sys.stderr)

    screen = read_json(repo_root / "api" / "discovery_screen.json", {}) or {}
    pins = {r["full_name"].lower(): r.get("head_sha") for r in existing_doc.get("repositories", [])}
    copies = {}
    for item in screen.get("repositories", []):
        fn = item["full_name"]
        key = fn.lower()
        if key in existing_lower or key in excl_lower:
            continue
        if item["status"] in {"duplicate", "review_overlap"}:
            reference = item.get("duplicate_of") or item.get("overlaps") or ""
            if not item.get("reference_sha") or pins.get(reference.lower()) != item["reference_sha"]:
                continue
        if item["status"] == "duplicate":
            copies[key] = item["head_sha"]
        elif item["status"] in {"queued", "review_overlap"}:
            candidate = seen.setdefault(key, {
                "full_name": fn,
                "html_url": f"https://github.com/{fn}",
                "default_branch": item["default_branch"],
                "stars": item["stars"],
                "pushed_at": item.get("pushed_at"),
                "description": "",
                "suggested_domain": infer_repo_default_domain(fn, ""),
                "discovery_source": "active_lean",
            })
            candidate["content_screen"] = item

    def _sort_key(c: dict[str, Any]) -> tuple[int, int, str, str]:
        return (-c["stars"], -(c.get("zulip_mentions") or 0), c.get("pushed_at") or "", c["full_name"])

    if max_candidates > 0:
        # Reserve up to 25 slots for fresh Lean Zulip announcements so low-star new repos aren't crowded out
        zulip_slots = min(25, max_candidates // 4) if include_zulip else 0
        zulip_items = sorted(
            [c for c in seen.values() if c.get("discovery_source") == "lean_zulip"],
            key=lambda c: (-(c.get("zulip_mentions") or 0), -c["stars"], c["full_name"]),
        )[:zulip_slots]
        picked_keys = {c["full_name"].lower() for c in zulip_items}
        screened = sorted(
            [c for k, c in seen.items() if k not in picked_keys and c.get("content_screen")],
            key=lambda c: (-c["content_screen"]["source_files"], c["full_name"]),
        )[:min(15, max_candidates - len(zulip_items))]
        picked_keys.update(c["full_name"].lower() for c in screened)
        rest_items = sorted(
            [c for c in seen.values() if c["full_name"].lower() not in picked_keys],
            key=_sort_key,
        )[: max(0, max_candidates - len(picked_keys))]
        ordered = sorted(zulip_items + screened + rest_items, key=_sort_key)
    else:
        ordered = sorted(seen.values(), key=_sort_key)

    if verify_remote and ordered:
        verified: list[dict[str, Any]] = []
        for cand in ordered:
            sha = resolve_remote_head_sha(cand["full_name"], cand["default_branch"])
            if sha:
                if copies.get(cand["full_name"].lower()) == sha:
                    continue
                cand["head_sha"] = sha
                if "content_screen" in cand and sha != cand["content_screen"]["head_sha"]:
                    cand.pop("content_screen")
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
    parser.add_argument("--no-zulip", action="store_true", help="Disable Lean Zulip web-public channel sweep.")
    parser.add_argument("--zulip-lookback-days", type=int, default=None)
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
        include_zulip=not args.no_zulip,
        zulip_lookback_days=args.zulip_lookback_days,
    )
    write_json(out_path, report)
    print(f"Wrote {report['candidate_count']} candidate repos -> {out_path}")


if __name__ == "__main__":
    main()
