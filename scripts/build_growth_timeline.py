#!/usr/bin/env python3
"""Build api/growth_timeline.json mapping Lean 4 proof growth over time across GigaLean.

Modes:
  - Default / --incremental: uses existing api/growth_timeline.json (or --from-raw cache)
    and updates the latest snapshot point from api/repos.json in <1s (safe for 6-hourly CI).
  - --refresh: fetches GitHub GraphQL createdAt/pushedAt for all Lean 4 repos and runs
    blobless git ls-tree sampling for the top --top-n repos.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def classify_cohort(full_name: str) -> str:
    if full_name in (
        "leanprover-community/mathlib4",
        "leanprover/lean4",
        "leanprover/cslib",
        "cslib-community/cslib-frontier",
        "leanprover-community/physlib",
        "leanprover-community/batteries",
    ):
        return "core"
    if full_name.startswith("google-deepmind/formal-papers"):
        return "papers"
    if full_name.startswith(
        (
            "AxiomMath/",
            "openai/",
            "anthropics/",
            "facebookresearch/",
            "google-deepmind/",
            "TauCetiProject/",
            "lefttosolve2/",
            "LeanPool/",
            "open-goat/",
            "CocoSgt/",
            "hiloopai/",
            "lexifina/",
            "CBirkbeck/",
            "the-omega-institute/",
        )
    ):
        return "frontier"
    return "community"


def fetch_graphql_meta(repos: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    meta: dict[str, dict[str, Any]] = {}
    batch_size = 70
    for start in range(0, len(repos), batch_size):
        chunk = repos[start : start + batch_size]
        lines = ["query {"]
        for i, r in enumerate(chunk):
            owner, name = r["full_name"].split("/", 1)
            lines.append(
                f'  r{i}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) '
                f'{{ nameWithOwner createdAt pushedAt defaultBranchRef {{ name }} }}'
            )
        lines.append("}")
        query_str = "\n".join(lines)
        proc = subprocess.run(
            ["gh", "api", "graphql", "-f", f"query={query_str}"],
            capture_output=True,
            text=True,
            timeout=45,
        )
        if proc.stdout.strip():
            try:
                data = json.loads(proc.stdout).get("data") or {}
            except json.JSONDecodeError:
                data = {}
            for v in data.values():
                if v and v.get("nameWithOwner"):
                    meta[v["nameWithOwner"].lower()] = {
                        "created_at": v["createdAt"],
                        "pushed_at": v["pushedAt"],
                        "default_branch": (v.get("defaultBranchRef") or {}).get("name") or "main",
                    }
    return meta


def sample_repo_history(repo: dict[str, Any], gh_meta: dict[str, Any]) -> tuple[str, list[list[Any]] | None]:
    fn = repo["full_name"]
    branch = gh_meta.get("default_branch") or repo.get("default_branch") or "main"
    pts: list[list[Any]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="gl_hist_") as td:
            res = subprocess.run(
                [
                    "git",
                    "clone",
                    "--filter=blob:none",
                    "--no-checkout",
                    "--single-branch",
                    "--branch",
                    branch,
                    f"https://github.com/{fn}.git",
                    td,
                ],
                capture_output=True,
                text=True,
                timeout=90,
            )
            if res.returncode != 0:
                return fn, None
            log = subprocess.run(
                ["git", "-C", td, "log", "--first-parent", "--reverse", "--format=%cs %H"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            commits = [line.split(" ", 1) for line in log.stdout.splitlines() if " " in line]
            if not commits:
                return fn, None

            buckets: dict[str, tuple[str, str]] = {}
            for idx, (dt, sha) in enumerate(commits):
                if idx == 0:
                    buckets[f"0_first_{dt}"] = (dt, sha)
                if dt >= "2026-11-15":
                    buckets[f"d_{dt}"] = (dt, sha)
                elif dt >= "2026-01-01":
                    dobj = datetime.strptime(dt, "%Y-%m-%d")
                    iso_y, iso_w, _ = dobj.isocalendar()
                    buckets[f"w_{iso_y}-{iso_w:02d}"] = (dt, sha)
                else:
                    buckets[f"m_{dt[:7]}"] = (dt, sha)
            last_dt, last_sha = commits[-1]
            buckets[f"z_last_{last_dt}"] = (last_dt, last_sha)

            seen_sha: set[str] = set()
            sampled: list[tuple[str, str]] = []
            for dt, sha in sorted(buckets.values(), key=lambda x: x[0]):
                if sha not in seen_sha:
                    seen_sha.add(sha)
                    sampled.append((dt, sha))

            if len(sampled) > 60:
                step = (len(sampled) - 1) / 59.0
                sampled = [sampled[round(i * step)] for i in range(60)]

            for dt, sha in sampled:
                ls = subprocess.run(
                    ["git", "-C", td, "ls-tree", "-r", "--name-only", sha],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if ls.returncode == 0:
                    cnt = sum(1 for line in ls.stdout.splitlines() if line.endswith(".lean"))
                    pts.append([dt, cnt])
            return fn, pts or None
    except Exception:
        return fn, None


def _eval_repo_at(fn: str, m: dict[str, Any], hists: dict[str, list[list[Any]]], dt: str) -> int:
    if fn in hists and hists[fn]:
        pts = hists[fn]
        if dt < pts[0][0]:
            return 0
        val = int(pts[0][1])
        for i in range(1, len(pts)):
            if dt < pts[i][0]:
                t0 = datetime.strptime(pts[i - 1][0], "%Y-%m-%d")
                t1 = datetime.strptime(pts[i][0], "%Y-%m-%d")
                tc = datetime.strptime(dt, "%Y-%m-%d")
                frac = (tc - t0).days / max(1, (t1 - t0).days)
                return int(round(pts[i - 1][1] + frac * (pts[i][1] - pts[i - 1][1])))
            val = int(pts[i][1])
        return val

    c = (m.get("created_at") or "2026-01-01")[:10]
    p = (m.get("pushed_at") or c)[:10]
    if p < c:
        p = c
    if dt < c:
        return 0
    if dt >= p:
        return int(m["formal_files"])
    t0 = datetime.strptime(c, "%Y-%m-%d")
    t1 = datetime.strptime(p, "%Y-%m-%d")
    tc = datetime.strptime(dt, "%Y-%m-%d")
    frac = (tc - t0).days / max(1, (t1 - t0).days)
    return int(round(int(m["formal_files"]) * frac))


def compile_timeline(raw: dict[str, Any], today_str: str) -> dict[str, Any]:
    meta: dict[str, dict[str, Any]] = raw["repo_meta"]
    hists: dict[str, list[list[Any]]] = raw.get("exact_histories") or {}

    dates: list[str] = []
    for y in range(2022, 2026):
        for m in range(1, 13):
            dates.append(f"{y}-{m:02d}-01")
    d = datetime(2026, 1, 1)
    end = datetime.strptime(today_str, "%Y-%m-%d")
    while d <= end:
        dates.append(d.strftime("%Y-%m-%d"))
        if d < datetime(2026, 9, 1):
            d += timedelta(days=14)
        elif d < datetime(2026, 11, 15):
            d += timedelta(days=5)
        else:
            d += timedelta(days=2)
    if dates[-1] != today_str:
        dates.append(today_str)

    def snapshot(dt: str) -> dict[str, Any]:
        cohorts = {"core": 0, "community": 0, "frontier": 0, "papers": 0}
        rc = 0
        for fn, m in meta.items():
            cohorts[classify_cohort(fn)] += _eval_repo_at(fn, m, hists, dt)
            if (m.get("created_at") or "9999")[:10] <= dt:
                rc += 1
        return {"date": dt, "total_files": sum(cohorts.values()), "repo_count": rc, **cohorts}

    series = [snapshot(dt) for dt in dates]

    milestone_dates = [
        "2022-01-01",
        "2023-01-01",
        "2024-01-01",
        "2025-01-01",
        "2026-01-01",
        "2026-06-01",
        "2026-09-01",
        "2026-10-01",
        "2026-11-01",
        "2026-11-15",
        "2026-12-01",
        today_str,
    ]
    milestones = [snapshot(dt) for dt in milestone_dates]
    m_by_date = {m["date"]: m for m in milestones}
    now_pt = m_by_date[today_str]
    now_tot = now_pt["total_files"]
    summary_metrics = _compute_summary_metrics(m_by_date, now_pt, today_str, series=series)

    top_sorted = sorted(meta.items(), key=lambda kv: -(hists[kv[0]][-1][1] if kv[0] in hists else kv[1]["formal_files"]))
    top_surge_repos = []
    for fn, m in top_sorted[:12]:
        launch = hists[fn][0][0] if fn in hists else (m.get("created_at") or "")[:10]
        final_files = int(hists[fn][-1][1]) if fn in hists else int(m["formal_files"])
        top_surge_repos.append(
            {
                "repo": fn,
                "formal_files": final_files,
                "launch_date": launch,
                "cohort": classify_cohort(fn),
                "primary_domain": m.get("primary_domain", ""),
                "stars": int(m.get("stars") or 0),
                "exact_git_history": fn in hists,
            }
        )

    exact_files = sum(int(hists[fn][-1][1]) for fn in hists if fn in meta)

    return {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "snapshot_date": today_str,
        "total_lean4_repos": len(meta),
        "total_lean4_files": now_tot,
        "exact_git_repos_count": len(hists),
        "exact_git_files_covered": exact_files,
        "exact_git_coverage_pct": round(exact_files / max(1, now_tot) * 100, 1),
        "summary_metrics": summary_metrics,
        "milestones": milestones,
        "top_surge_repos": top_surge_repos,
        "series": series,
    }


FIXED_MILESTONE_DATES = {
    "2022-01-01",
    "2023-01-01",
    "2024-01-01",
    "2025-01-01",
    "2026-01-01",
    "2026-06-01",
    "2026-09-01",
    "2026-10-01",
    "2026-11-01",
    "2026-11-15",
    "2026-12-01",
}


def _rolling_doubling_days(
    series: list[dict[str, Any]],
    now_tot: int,
    today_dt: datetime,
    window_days: int,
) -> float | None:
    if not series or now_tot <= 0:
        return None
    target_str = (today_dt - timedelta(days=window_days)).strftime("%Y-%m-%d")
    base_pt = None
    for pt in series:
        dt = str(pt.get("date") or "")
        if dt and dt <= target_str:
            base_pt = pt
    if not base_pt:
        return None
    base_tot = int(base_pt.get("total_files") or 0)
    if base_tot <= 0 or now_tot <= base_tot:
        return None
    actual_days = max(1, (today_dt - datetime.strptime(base_pt["date"], "%Y-%m-%d")).days)
    return round(actual_days / math.log2(now_tot / base_tot), 1)


def _compute_summary_metrics(
    m_by_date: dict[str, dict[str, Any]],
    now_pt: dict[str, Any],
    today_str: str,
    series: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    now_tot = int(now_pt["total_files"])
    today_dt = datetime.strptime(today_str, "%Y-%m-%d")
    base_2022 = max(1, int((m_by_date.get("2022-01-01") or {}).get("total_files") or 1))
    jan_2026_row = m_by_date.get("2026-01-01") or {}
    jan_2026 = max(1, int(jan_2026_row.get("total_files") or 1))
    jan_2026_repos = int(jan_2026_row.get("repo_count") or 0)
    sep_2026 = max(1, int((m_by_date.get("2026-09-01") or {}).get("total_files") or 1))
    oct_2026 = max(1, int((m_by_date.get("2026-10-01") or {}).get("total_files") or sep_2026))
    nov_2026 = max(1, int((m_by_date.get("2026-11-01") or {}).get("total_files") or 1))
    dec_1 = max(1, int((m_by_date.get("2026-12-01") or {}).get("total_files") or 1))

    days_sep_now = max(1, (today_dt - datetime(2026, 9, 1)).days)
    days_oct_now = max(1, (today_dt - datetime(2026, 10, 1)).days)
    doubling_sep_days = round(days_sep_now / math.log2(max(1.01, now_tot / sep_2026)), 1)
    doubling_q4_days = round(days_oct_now / math.log2(max(1.01, now_tot / oct_2026)), 1)
    doubling_30d_days = _rolling_doubling_days(series or [], now_tot, today_dt, 30) or doubling_q4_days
    doubling_14d_days = _rolling_doubling_days(series or [], now_tot, today_dt, 14) or doubling_30d_days
    cagr_2022_2025 = round(((jan_2026 / base_2022) ** (1 / 4) - 1) * 100, 1)

    return {
        "growth_2022_to_now_x": round(now_tot / base_2022, 1),
        "growth_2026_ytd_x": round(now_tot / jan_2026, 1),
        "cagr_2022_to_2026_jan_pct": cagr_2022_2025,
        "added_since_2026_09_01": now_tot - sep_2026,
        "days_since_2026_09_01": days_sep_now,
        "added_since_2026_11_01": now_tot - nov_2026,
        "added_since_2026_12_01": now_tot - dec_1,
        "doubling_time_30d_days": doubling_30d_days,
        "doubling_time_14d_days": doubling_14d_days,
        "q4_2026_doubling_time_days": doubling_q4_days,
        "sep_2026_doubling_time_days": doubling_sep_days,
        "repos_added_in_2026": int(now_pt["repo_count"]) - jan_2026_repos,
        "cohort_shares_pct": {
            "frontier": round(int(now_pt["frontier"]) / max(1, now_tot) * 100, 1),
            "papers": round(int(now_pt["papers"]) / max(1, now_tot) * 100, 1),
            "community": round(int(now_pt["community"]) / max(1, now_tot) * 100, 1),
            "core": round(int(now_pt["core"]) / max(1, now_tot) * 100, 1),
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Build GigaLean Lean 4 growth timeline JSON.")
    ap.add_argument("--root", type=Path, default=REPO_ROOT)
    ap.add_argument("--from-raw", type=Path, default=None, help="Build from an existing raw harvest JSON.")
    ap.add_argument("--refresh", action="store_true", help="Re-harvest GraphQL metadata + blobless git histories.")
    ap.add_argument("--top-n", type=int, default=45, help="Number of largest repos to git-tree sample on --refresh.")
    args = ap.parse_args()

    root = args.root.resolve()
    out_path = root / "api" / "growth_timeline.json"
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    if args.from_raw and args.from_raw.is_file():
        raw = json.loads(args.from_raw.read_text(encoding="utf-8"))
        doc = compile_timeline(raw, today_str)
    elif args.refresh:
        repos = [
            r
            for r in json.loads((root / "api" / "repos.json").read_text(encoding="utf-8"))["repositories"]
            if r["proof_assistant"] == "lean4"
        ]
        repos.sort(key=lambda r: -r["formal_files"])
        gh_meta = fetch_graphql_meta(repos)
        hists: dict[str, list[list[Any]]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(sample_repo_history, r, gh_meta.get(r["full_name"].lower(), {})) for r in repos[: args.top_n]]
            for fut in concurrent.futures.as_completed(futs):
                fn, pts = fut.result()
                if pts:
                    hists[fn] = pts
        raw = {
            "repo_meta": {
                r["full_name"]: {
                    "formal_files": r["formal_files"],
                    "tier": r["tier"],
                    "primary_domain": r["primary_domain"],
                    "stars": r.get("stars", 0),
                    "created_at": (gh_meta.get(r["full_name"].lower()) or {}).get("created_at") or r.get("pushed_at"),
                    "pushed_at": (gh_meta.get(r["full_name"].lower()) or {}).get("pushed_at") or r.get("pushed_at"),
                }
                for r in repos
            },
            "exact_histories": hists,
        }
        doc = compile_timeline(raw, today_str)
    else:
        # Fast incremental update: update latest point in existing api/growth_timeline.json from api/repos.json
        if not out_path.is_file():
            raise SystemExit("api/growth_timeline.json does not exist; pass --refresh or --from-raw first.")
        doc = json.loads(out_path.read_text(encoding="utf-8"))
        repos = [
            r
            for r in json.loads((root / "api" / "repos.json").read_text(encoding="utf-8"))["repositories"]
            if r["proof_assistant"] == "lean4"
        ]
        cohorts = {"core": 0, "community": 0, "frontier": 0, "papers": 0}
        for r in repos:
            cohorts[classify_cohort(r["full_name"])] += int(r["formal_files"])
        tot = sum(cohorts.values())
        pt = {"date": today_str, "total_files": tot, "repo_count": len(repos), **cohorts}
        series = doc.get("series") or []
        if series and series[-1]["date"] == today_str:
            series[-1] = pt
        else:
            series.append(pt)
        doc["series"] = series

        # Keep fixed historical milestones (plus any 1st-of-month boundaries) and replace/append today's snapshot
        prev_milestones = doc.get("milestones") or []
        kept_milestones = [
            m
            for m in prev_milestones
            if m.get("date") in FIXED_MILESTONE_DATES
            or (str(m.get("date") or "").endswith("-01") and m.get("date") != today_str)
        ]
        kept_milestones.append(pt)
        doc["milestones"] = kept_milestones
        m_by_date = {m["date"]: m for m in kept_milestones}

        # Recompute summary metrics so KPI cards, subtitle, doubling time, and cohort shares stay fresh
        doc["summary_metrics"] = _compute_summary_metrics(m_by_date, pt, today_str, series=series)

        # Refresh top 12 largest Lean 4 repos while preserving exact launch dates where known
        prev_top = {t["repo"]: t for t in (doc.get("top_surge_repos") or []) if isinstance(t, dict) and t.get("repo")}
        repos_sorted = sorted(repos, key=lambda r: -int(r["formal_files"]))
        top_surge: list[dict[str, Any]] = []
        for r in repos_sorted[:12]:
            fn = r["full_name"]
            old = prev_top.get(fn) or {}
            launch = old.get("launch_date") or (r.get("created_at") or r.get("pushed_at") or "")[:10]
            top_surge.append(
                {
                    "repo": fn,
                    "formal_files": int(r["formal_files"]),
                    "launch_date": launch,
                    "cohort": classify_cohort(fn),
                    "primary_domain": r.get("primary_domain", ""),
                    "stars": int(r.get("stars") or 0),
                    "exact_git_history": bool(old.get("exact_git_history", False)),
                }
            )
        doc["top_surge_repos"] = top_surge

        doc["generated_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        doc["snapshot_date"] = today_str
        doc["total_lean4_repos"] = len(repos)
        doc["total_lean4_files"] = tot
        exact_files = int(doc.get("exact_git_files_covered") or 0)
        if exact_files:
            doc["exact_git_coverage_pct"] = round(exact_files / max(1, tot) * 100, 1)

    out_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out_path} ({out_path.stat().st_size:,} bytes) | {doc['total_lean4_files']:,} files | {doc['total_lean4_repos']} repos")

    # Opportunistically refresh api/typesearch_stats.json from hosted Fly.io API so README decl counts stay live
    try:
        req = urllib.request.Request(
            "https://api.gigalean.org/api/v1/typesearch/stats",
            headers={"User-Agent": "gigalean-sync/1.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            ts_live = json.loads(resp.read().decode("utf-8"))
        if int(ts_live.get("decl_count") or 0) > 0:
            ts_out = root / "api" / "typesearch_stats.json"
            ts_out.write_text(
                json.dumps(
                    {
                        "decl_count": int(ts_live["decl_count"]),
                        "repo_count": int(ts_live.get("repo_count") or 0),
                        "built_at_utc": ts_live.get("built_at_utc"),
                        "source": "https://api.gigalean.org/api/v1/typesearch/stats",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
    except Exception:
        pass

    # Keep README.md growth stats and SVG chart synchronized with api/growth_timeline.json
    try:
        from gigalean.renderer import render_readme_only

        render_readme_only(root)
    except Exception as exc:
        print(f"[warn] skipped README growth stats refresh: {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
