#!/usr/bin/env python3
"""Build GigaLean's live Trending Repos & Proofs feed (`api/trending.json`).

Infers trending repositories and active formalization projects from:
1. Git snapshot history of `api/repos.json` (24h & 7d GitHub star velocity / acceleration)
2. Active Lean 4 proof-file growth (`Δformal_files` over 24h & 7d)
3. Sync-observed commit cadence (distinct `head_sha` updates over 72h + push recency)
4. Optional Hacker News Algolia story matches (best-effort, free unauthenticated API)
5. Researcher attribution enrichment from `api/profiles.json`
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.common import read_json, utcnow_iso, write_json

_DOMAIN_LABELS: dict[str, str] = {
    "algebra": "Algebra",
    "algebraic-geometry": "Algebraic Geometry",
    "analysis": "Analysis",
    "category-theory": "Category Theory",
    "combinatorics": "Combinatorics",
    "computer-science-verification": "CS & Verification",
    "formalized-papers-general": "Formal Papers",
    "geometry-topology": "Geometry & Topology",
    "hardware-circuits-zk": "Hardware & ZK",
    "law-policy-compliance": "Law & Policy",
    "logic-foundations": "Logic & Foundations",
    "number-theory": "Number Theory",
    "open-conjectures": "Open Conjectures",
    "probability-statistics": "Probability & Stats",
    "quantum-computing": "Quantum Computing",
    "systems-hardware-physics": "Systems & Physics",
    "tactics-meta-infrastructure": "Lean & Tactics",
    "tensors-ml-gpu": "Tensors & ML",
    "theoretical-physics-quantum-gravity": "Theoretical Physics",
    "ai-provers-benchmarks": "AI Provers",
}


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _domain_label(domain: str) -> str:
    if not domain:
        return "Lean 4"
    return _DOMAIN_LABELS.get(domain, domain.replace("-", " ").title())


def _compact_num(n: int) -> str:
    abs_n = abs(n)
    sign = "-" if n < 0 else ""
    if abs_n >= 1_000_000:
        return f"{sign}{abs_n / 1_000_000:.1f}M"
    if abs_n >= 10_000:
        return f"{sign}{abs_n / 1_000:.1f}k"
    if abs_n >= 1_000:
        return f"{sign}{abs_n:,}"
    return f"{sign}{abs_n}"


def _load_git_snapshots(repo_root: Path, max_commits: int = 60, max_days: float = 8.0) -> list[tuple[datetime, dict[str, dict[str, Any]]]]:
    """Load historical `api/repos.json` snapshots from git log (newest first)."""
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo_root), "log", "--format=%H %cI", "-n", str(max_commits), "--", "api/repos.json"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return []

    if not out:
        return []

    raw_entries: list[tuple[str, datetime]] = []
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        dt = _parse_iso(parts[1])
        if dt is not None:
            raw_entries.append((parts[0], dt))

    if not raw_entries:
        return []

    newest_dt = raw_entries[0][1]
    selected: list[tuple[str, datetime]] = []
    last_kept_dt: datetime | None = None
    for sha, dt in raw_entries:
        age_days = (newest_dt - dt).total_seconds() / 86400.0
        if age_days > max_days and len(selected) >= 2:
            break
        # Keep newest, plus snapshots spaced at least 90 minutes apart (and always keep the oldest in window)
        if last_kept_dt is None or abs((last_kept_dt - dt).total_seconds()) >= 5400:
            selected.append((sha, dt))
            last_kept_dt = dt
    # Ensure the oldest commit within window is also included for accurate 7d baseline
    for sha, dt in reversed(raw_entries):
        age_days = (newest_dt - dt).total_seconds() / 86400.0
        if age_days <= max_days:
            if not selected or selected[-1][0] != sha:
                selected.append((sha, dt))
            break

    snapshots: list[tuple[datetime, dict[str, dict[str, Any]]]] = []
    for sha, dt in selected:
        try:
            blob = subprocess.check_output(
                ["git", "-C", str(repo_root), "show", f"{sha}:api/repos.json"],
                text=True,
                stderr=subprocess.DEVNULL,
            )
            doc = json.loads(blob)
            repos = {
                r["full_name"]: r
                for r in (doc.get("repositories") or [])
                if isinstance(r, dict) and r.get("full_name")
            }
            if repos:
                snapshots.append((dt, repos))
        except Exception:
            continue
    return snapshots


def _fetch_hn_repo_buzz(repo_names_lower: set[str], lookback_days: int = 14) -> dict[str, dict[str, Any]]:
    """Best-effort lookup of recent Hacker News stories mentioning indexed GitHub repos."""
    cutoff = int(datetime.now(timezone.utc).timestamp() - lookback_days * 86400)
    matches: dict[str, dict[str, Any]] = {}
    queries = ["lean github.com", "mathlib", "formal verification lean"]
    for q in queries:
        params = urllib.parse.urlencode(
            {
                "query": q,
                "tags": "story",
                "numericFilters": f"created_at_i>{cutoff},points>15",
                "hitsPerPage": "50",
            }
        )
        url = f"https://hn.algolia.com/api/v1/search_by_date?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": "GigaLean/1.0 (+https://gigalean.org)"})
        try:
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception:
            continue

        for hit in data.get("hits") or []:
            story_url = str(hit.get("url") or "")
            if "github.com/" not in story_url.lower():
                continue
            try:
                parsed = urllib.parse.urlparse(story_url)
                segs = [s for s in parsed.path.strip("/").split("/") if s]
                if len(segs) < 2:
                    continue
                slug = f"{segs[0]}/{segs[1]}".lower().removesuffix(".git")
            except Exception:
                continue
            if slug not in repo_names_lower:
                continue
            pts = int(hit.get("points") or 0)
            comments = int(hit.get("num_comments") or 0)
            oid = str(hit.get("objectID") or "")
            hn_url = f"https://news.ycombinator.com/item?id={oid}" if oid else ""
            prev = matches.get(slug)
            if prev is None or pts > prev["hn_points"]:
                matches[slug] = {
                    "hn_points": pts,
                    "hn_comments": comments,
                    "hn_url": hn_url,
                    "hn_title": str(hit.get("title") or ""),
                }
    return matches


def _build_repo_researcher_map(repo_root: Path) -> dict[str, dict[str, str]]:
    """Map `owner/repo` -> primary researcher/org handle & display name from `api/profiles.json`."""
    doc = read_json(repo_root / "api" / "profiles.json", {}) or {}
    mapping: dict[str, dict[str, str]] = {}
    for prof in doc.get("profiles") or []:
        handle = str(prof.get("handle") or "").strip()
        if not handle:
            continue
        display_name = str(prof.get("display_name") or handle).strip()
        entity_type = str(prof.get("entity_type") or "researcher")
        for attr in prof.get("attributions") or []:
            repo = str(attr.get("repo") or "").strip()
            if not repo:
                continue
            existing = mapping.get(repo)
            # Prefer individual human researcher attribution over generic org attribution
            if existing is None or (existing.get("entity_type") == "org" and entity_type != "org"):
                mapping[repo] = {
                    "handle": handle,
                    "display_name": display_name,
                    "entity_type": entity_type,
                }
    return mapping


def _load_trending_exclude(repo_root: Path) -> set[str]:
    """Load lowercased `owner/repo` slugs excluded from trending via `config/registry.json`."""
    reg = read_json(repo_root / "config" / "registry.json", {}) or {}
    raw = reg.get("trending_exclude") if isinstance(reg, dict) else None
    if not isinstance(raw, list):
        return set()
    return {str(item).strip().lower() for item in raw if str(item).strip()}


def build_trending(
    repo_root: Path,
    *,
    include_hn: bool = True,
    limit: int = 25,
    snapshots_override: list[tuple[datetime, dict[str, dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """Compute trending repos & active proof feeds and return the JSON payload."""
    excluded_repos = _load_trending_exclude(repo_root)
    repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    current_list = [
        r
        for r in (repos_doc.get("repositories") or [])
        if isinstance(r, dict)
        and r.get("full_name")
        and str(r["full_name"]).strip().lower() not in excluded_repos
    ]
    current_repos = {r["full_name"]: r for r in current_list}

    now_dt = _parse_iso(repos_doc.get("generated_at_utc")) or datetime.now(timezone.utc)

    snapshots = snapshots_override if snapshots_override is not None else _load_git_snapshots(repo_root)
    # Prepend live working-tree `api/repos.json` if it is newer/different from the newest git commit
    if current_repos:
        if not snapshots:
            snapshots = [(now_dt, current_repos)]
        else:
            newest_snap_dt, newest_snap_repos = snapshots[0]
            if len(current_repos) != len(newest_snap_repos) or (now_dt - newest_snap_dt).total_seconds() > 60:
                snapshots = [(now_dt, current_repos)] + snapshots

    latest_dt = snapshots[0][0] if snapshots else now_dt

    # Pick ~24h baseline and longest baseline within 7d
    snap_24h: tuple[datetime, dict[str, dict[str, Any]]] | None = None
    snap_long: tuple[datetime, dict[str, dict[str, Any]]] | None = None
    if len(snapshots) >= 2:
        snap_24h = min(
            snapshots[1:],
            key=lambda s: abs(((latest_dt - s[0]).total_seconds() / 3600.0) - 24.0),
        )
        snap_long = snapshots[-1]

    window_24h_hours = round((latest_dt - snap_24h[0]).total_seconds() / 3600.0, 1) if snap_24h else 0.0
    window_long_hours = round((latest_dt - snap_long[0]).total_seconds() / 3600.0, 1) if snap_long else 0.0

    # Track distinct head_shas observed within the last 72h
    sha_sets_72h: dict[str, set[str]] = defaultdict(set)
    for dt, snap_map in snapshots:
        if (latest_dt - dt).total_seconds() <= 75 * 3600:
            for fn, rec in snap_map.items():
                sha = str(rec.get("head_sha") or "").strip()
                if sha:
                    sha_sets_72h[fn].add(sha)

    repo_names_lower = {fn.lower() for fn in current_repos}
    hn_buzz = _fetch_hn_repo_buzz(repo_names_lower) if include_hn else {}
    researcher_map = _build_repo_researcher_map(repo_root)

    scored: list[dict[str, Any]] = []
    for fn, r in current_repos.items():
        stars = int(r.get("stars") or 0)
        files = int(r.get("formal_files") or 0)
        p24 = snap_24h[1].get(fn) if snap_24h else None
        plong = snap_long[1].get(fn) if snap_long else None

        d_stars_24h = (stars - int(p24.get("stars") or 0)) if p24 is not None else None
        d_stars_7d = (stars - int(plong.get("stars") or 0)) if plong is not None else None
        d_files_24h = (files - int(p24.get("formal_files") or 0)) if p24 is not None else None
        d_files_7d = (files - int(plong.get("formal_files") or 0)) if plong is not None else None

        updates_72h = max(0, len(sha_sets_72h.get(fn, set())) - 1)
        pushed_at = str(r.get("pushed_at") or "")
        pushed_dt = _parse_iso(pushed_at)
        hours_since_push = (
            round(max(0.0, (latest_dt - pushed_dt).total_seconds() / 3600.0), 1)
            if pushed_dt is not None
            else 9999.0
        )

        hn = hn_buzz.get(fn.lower()) or {}
        hn_points = int(hn.get("hn_points") or 0)
        hn_comments = int(hn.get("hn_comments") or 0)
        hn_url = str(hn.get("hn_url") or "")

        # Compute normalized composite trending score
        pos_s24 = max(0, d_stars_24h) if d_stars_24h is not None else 0
        pos_s7d = max(0, d_stars_7d) if d_stars_7d is not None else 0
        pos_f24 = max(0, d_files_24h) if d_files_24h is not None else 0
        pos_f7d = max(0, d_files_7d) if d_files_7d is not None else 0

        # Use 24h star gain when present, plus a smaller contribution from 7d momentum
        star_vel = (pos_s24 * 3.0) + (pos_s24 / math.sqrt(stars + 15.0)) * 14.0
        if pos_s7d > pos_s24:
            star_vel += (pos_s7d - pos_s24) * 0.45 + ((pos_s7d - pos_s24) / math.sqrt(stars + 25.0)) * 3.0

        # Active proof-writing velocity (log-scaled so giant generated batches balance with stars)
        file_vel = math.log1p(pos_f24) * 4.5 + math.log1p(pos_f7d) * 1.5

        # Commit / push frequency & recency
        push_vel = updates_72h * 3.5 + (4.0 if hours_since_push <= 24 else (1.5 if hours_since_push <= 72 else 0.0))

        # Hacker News discussion boost
        hn_vel = math.log1p(hn_points) * 5.0 if hn_points > 0 else 0.0

        # Mild newly-indexed boost only for genuinely active/starred newly discovered repos
        new_boost = 0.0
        is_newly_indexed = p24 is None and plong is None
        if is_newly_indexed and (stars >= 25 or files >= 50) and hours_since_push <= 168:
            new_boost = math.log1p(stars) * 2.5 + math.log1p(files) * 1.0

        trending_score = round(star_vel + file_vel + push_vel + hn_vel + new_boost, 2)
        proof_activity_score = round(
            math.log1p(pos_f24) * 9.0
            + math.log1p(pos_f7d) * 3.5
            + updates_72h * 6.0
            + (5.0 if hours_since_push <= 24 else (2.0 if hours_since_push <= 72 else 0.0))
            + math.log1p(pos_s24) * 2.0,
            2,
        )

        # Build crisp human-readable signal badges
        signals: list[str] = []
        if pos_s24 > 0:
            signals.append(f"+{_compact_num(pos_s24)}★ / 24h")
        elif pos_s7d > 0:
            signals.append(f"+{_compact_num(pos_s7d)}★ / 72h")
        if pos_f24 > 0:
            signals.append(f"+{_compact_num(pos_f24)} files")
        elif pos_f7d > 0:
            signals.append(f"+{_compact_num(pos_f7d)} files / 72h")
        if updates_72h >= 2:
            signals.append(f"{updates_72h} pushes")
        if hn_points > 0:
            signals.append(f"HN {hn_points} pts")
        if not signals and is_newly_indexed:
            signals.append("Newly indexed")

        owner, name = fn.split("/", 1) if "/" in fn else (fn, fn)
        rmeta = researcher_map.get(fn)
        researcher_handle = rmeta["handle"] if rmeta else owner.lower()
        researcher_name = rmeta["display_name"] if rmeta else owner
        domain = str(r.get("primary_domain") or r.get("default_domain") or "")

        scored.append(
            {
                "repo": fn,
                "owner": owner,
                "name": name,
                "html_url": str(r.get("html_url") or f"https://github.com/{fn}"),
                "researcher_handle": researcher_handle,
                "researcher_name": researcher_name,
                "description": str(r.get("description") or r.get("notes") or "")[:220],
                "domain": domain,
                "domain_label": _domain_label(domain),
                "tier": str(r.get("tier") or ""),
                "proof_assistant": str(r.get("proof_assistant") or "lean4"),
                "stars": stars,
                "stars_delta_24h": d_stars_24h,
                "stars_delta_7d": d_stars_7d,
                "formal_files": files,
                "files_delta_24h": d_files_24h,
                "files_delta_7d": d_files_7d,
                "updates_72h": updates_72h,
                "pushed_at": pushed_at,
                "hours_since_push": hours_since_push,
                "hn_points": hn_points,
                "hn_comments": hn_comments,
                "hn_url": hn_url,
                "is_newly_indexed": is_newly_indexed,
                "trending_score": trending_score,
                "proof_activity_score": proof_activity_score,
                "signals": signals[:3],
            }
        )

    overall = sorted(
        [x for x in scored if x["trending_score"] > 0],
        key=lambda x: (x["trending_score"], x["stars_delta_24h"] or 0, x["stars"]),
        reverse=True,
    )[:limit]

    surging_stars = sorted(
        [
            x
            for x in scored
            if (x["stars_delta_24h"] or 0) > 0 or (x["stars_delta_7d"] or 0) > 0
        ],
        key=lambda x: (
            x["stars_delta_24h"] if x["stars_delta_24h"] is not None else -1,
            x["stars_delta_7d"] if x["stars_delta_7d"] is not None else -1,
            x["stars"],
        ),
        reverse=True,
    )[:limit]

    active_proofs = sorted(
        [
            x
            for x in scored
            if (x["files_delta_24h"] or 0) > 0
            or (x["files_delta_7d"] or 0) > 0
            or x["updates_72h"] >= 2
        ],
        key=lambda x: (
            x["proof_activity_score"],
            x["files_delta_24h"] or 0,
            x["updates_72h"],
            x["formal_files"],
        ),
        reverse=True,
    )[:limit]

    # Fallback if snapshot history is empty (e.g., fresh clone with single commit)
    if not overall:
        overall = sorted(scored, key=lambda x: (x["hours_since_push"] <= 72, x["stars"], x["formal_files"]), reverse=True)[:limit]
    if not surging_stars:
        surging_stars = sorted(scored, key=lambda x: (x["stars"], x["formal_files"]), reverse=True)[:limit]
    if not active_proofs:
        active_proofs = sorted(scored, key=lambda x: (x["hours_since_push"] <= 72, x["formal_files"]), reverse=True)[:limit]

    return {
        "generated_at_utc": utcnow_iso(),
        "window_24h_hours": window_24h_hours,
        "window_long_hours": window_long_hours,
        "snapshots_analyzed": len(snapshots),
        "total_repos_scored": len(scored),
        "hn_matches": len(hn_buzz),
        "methodology": (
            "Computed automatically on every GigaLean sync from 24h/72h GitHub star velocity, "
            "active Lean 4 proof-file growth, 72h commit cadence, and Hacker News mentions."
        ),
        "overall": overall,
        "stars": surging_stars,
        "proofs": active_proofs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build GigaLean api/trending.json from sync history.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="Repository root directory.")
    parser.add_argument("--limit", type=int, default=25, help="Max items per trending list.")
    parser.add_argument("--no-network", action="store_true", help="Skip Hacker News Algolia lookup.")
    args = parser.parse_args()

    root = args.root.resolve()
    payload = build_trending(root, include_hn=not args.no_network, limit=args.limit)
    out_path = root / "api" / "trending.json"
    write_json(out_path, payload)
    print(
        f"Wrote {out_path} "
        f"(overall={len(payload['overall'])}, stars={len(payload['stars'])}, proofs={len(payload['proofs'])}, "
        f"snapshots={payload['snapshots_analyzed']}, hn_matches={payload['hn_matches']})"
    )


if __name__ == "__main__":
    main()
