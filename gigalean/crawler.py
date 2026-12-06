"""Incremental untruncated crawler using GitHub discovery + blobless partial git clones."""

from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
from pathlib import Path

from .common import raw_github_url, read_json, utcnow_iso
from .indexer import read_shard_paths, write_catalog_and_apis, write_repo_shards

_CACHED_TOKEN: str | None = None


def _github_token() -> str | None:
    global _CACHED_TOKEN
    if _CACHED_TOKEN is not None:
        return _CACHED_TOKEN or None
    for env_key in ("GITHUB_TOKEN", "GH_TOKEN"):
        val = os.environ.get(env_key, "").strip()
        if val:
            _CACHED_TOKEN = val
            return _CACHED_TOKEN
    if shutil.which("gh"):
        try:
            tok = subprocess.check_output(["gh", "auth", "token"], text=True, timeout=10).strip()
            if tok:
                _CACHED_TOKEN = tok
                return _CACHED_TOKEN
        except Exception:
            pass
    _CACHED_TOKEN = ""
    return None


def gh_api_json(endpoint: str, query_params: dict[str, str] | None = None, retries: int = 3) -> Any:
    """Perform authenticated GitHub REST API GET request with gentle retry handling."""
    url_path = endpoint.lstrip("/")
    if query_params:
        sep = "&" if "?" in url_path else "?"
        url_path = f"{url_path}{sep}{urllib.parse.urlencode(query_params)}"
    url = f"https://api.github.com/{url_path}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "mit-cba-gigalean-sync",
    }
    tok = _github_token()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"

    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (403, 429, 500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(1.5 * (2**attempt))
                continue
            raise
        except Exception as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(1.0 * (2**attempt))
                continue
            raise
    raise RuntimeError(f"GitHub API request failed for {url_path}: {last_err}")


def fetch_raw_text(full_name: str, head_sha: str, rel_path: str) -> str | None:
    """Fetch a single small metadata text file (e.g. lean-toolchain) via raw.githubusercontent.com."""
    url = raw_github_url(full_name, head_sha, rel_path)
    req = urllib.request.Request(url, headers={"User-Agent": "mit-cba-gigalean-sync"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.read().decode("utf-8", errors="replace").strip()
    except Exception:
        return None


def resolve_remote_head_sha(full_name: str, default_branch: str) -> str | None:
    """Resolve branch tip SHA via git ls-remote (0 GitHub REST API calls)."""
    res = subprocess.run(
        ["git", "ls-remote", f"https://github.com/{full_name}.git", f"refs/heads/{default_branch}"],
        capture_output=True,
        text=True,
        timeout=45,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return None
    return res.stdout.strip().split()[0]


def discover_repos(
    registry: dict[str, Any],
    only: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Expand curated list + auto-discovery rules and return metadata map keyed by full_name."""
    targets: dict[str, dict[str, Any]] = {}
    for entry in registry.get("curated_repos", []):
        targets[entry["full_name"]] = dict(entry)

    gh_meta_cache: dict[str, dict[str, Any]] = {}

    for rule in registry.get("auto_discover", []):
        rtype = rule.get("type")
        if rtype == "org_prefix":
            org = rule["org"]
            prefix = rule["prefix"]
            page = 1
            while True:
                rows = gh_api_json(
                    f"orgs/{org}/repos",
                    {"per_page": "100", "sort": "pushed", "direction": "desc", "page": str(page)},
                )
                if not rows:
                    break
                for row in rows:
                    fn = row.get("full_name", "")
                    gh_meta_cache[fn] = row
                    name = row.get("name", "")
                    if name.startswith(prefix) and fn not in targets:
                        targets[fn] = {
                            "full_name": fn,
                            "tier": rule["tier"],
                            "proof_assistant": rule["proof_assistant"],
                            "default_domain": rule["default_domain"],
                            "paper_style": rule.get("paper_style"),
                            "notes": rule.get("notes", ""),
                            "auto_discovered": True,
                        }
                if len(rows) < 100:
                    break
                page += 1
        elif rtype == "user_keyword":
            user = rule["user"]
            kws = [k.lower() for k in rule.get("keywords", [])]
            excl = set(rule.get("exclude", []))
            page = 1
            while True:
                rows = gh_api_json(
                    f"users/{user}/repos",
                    {"per_page": "100", "sort": "pushed", "direction": "desc", "page": str(page)},
                )
                if not rows:
                    break
                for row in rows:
                    fn = row.get("full_name", "")
                    gh_meta_cache[fn] = row
                    if fn in excl or fn in targets or row.get("fork") or row.get("private"):
                        continue
                    hay = f"{row.get('name', '')} {row.get('description') or ''}".lower()
                    if any(k in hay for k in kws):
                        targets[fn] = {
                            "full_name": fn,
                            "tier": rule["tier"],
                            "proof_assistant": rule["proof_assistant"],
                            "default_domain": rule["default_domain"],
                            "notes": rule.get("notes", ""),
                            "auto_discovered": True,
                        }
                if len(rows) < 100:
                    break
                page += 1

    ordered_cfgs = list(targets.values())
    if only:
        ordered_cfgs = [c for c in ordered_cfgs if c["full_name"] in only]

    # Fetch missing GitHub metadata concurrently for curated repos outside bulk org listings.
    missing = [c["full_name"] for c in ordered_cfgs if c["full_name"] not in gh_meta_cache]
    if missing:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(gh_api_json, f"repos/{fn}"): fn for fn in missing}
            for fut in concurrent.futures.as_completed(futs):
                fn = futs[fut]
                try:
                    gh_meta_cache[fn] = fut.result()
                except Exception:
                    pass

    return ordered_cfgs, gh_meta_cache


def fetch_megatheorem_stats(prev_summary: dict[str, Any] | None = None) -> dict[str, int]:
    """Query GitHub Code Search for PaperLib @[megatheorem] counts with graceful fallback."""
    prev_decl = int((prev_summary or {}).get("megatheorem_decl_files", 0))
    prev_cor = int((prev_summary or {}).get("megatheorem_corollary_files", 0))
    try:
        decl = gh_api_json("search/code", {"q": 'repo:google-deepmind/formal-papers path:PaperLib "megatheorem "', "per_page": "1"})
        cor = gh_api_json("search/code", {"q": "repo:google-deepmind/formal-papers path:PaperLib megatheorem_corollary", "per_page": "1"})
        return {
            "megatheorem_decl_files": int(decl.get("total_count", prev_decl)),
            "megatheorem_corollary_files": int(cor.get("total_count", prev_cor)),
        }
    except Exception:
        return {
            "megatheorem_decl_files": prev_decl,
            "megatheorem_corollary_files": prev_cor,
        }


def _scan_and_shard_one(
    repo_root: Path,
    repo_cfg: dict[str, Any],
    gh_meta: dict[str, Any] | None,
    exts: tuple[str, ...],
    prev_repo: dict[str, Any] | None,
    force: bool,
    reclassify: bool,
) -> tuple[dict[str, Any], str]:
    """Scan one repository (cache-hit, reclassify, or blobless clone) and write its shard."""
    full_name = repo_cfg["full_name"]
    default_branch = (gh_meta or {}).get("default_branch") or (prev_repo or {}).get("default_branch") or "main"
    upstream_size_kb = int((gh_meta or {}).get("size", (prev_repo or {}).get("upstream_size_kb", 0)))
    stars = int((gh_meta or {}).get("stargazers_count", (prev_repo or {}).get("stars", 0)))
    open_issues = int((gh_meta or {}).get("open_issues_count", (prev_repo or {}).get("open_issues", 0)))
    pushed_at = (gh_meta or {}).get("pushed_at") or (prev_repo or {}).get("pushed_at")
    license_id = ((gh_meta or {}).get("license") or {}).get("spdx_id") or (prev_repo or {}).get("license") or "Unknown"
    description = ((gh_meta or {}).get("description") or (prev_repo or {}).get("description") or "").strip()
    html_url = (gh_meta or {}).get("html_url") or f"https://github.com/{full_name}"

    try:
        head_sha = resolve_remote_head_sha(full_name, default_branch)
        if not head_sha:
            raise RuntimeError(f"git ls-remote failed for {full_name} ({default_branch})")

        prev_shards = (prev_repo or {}).get("shard_files", [])
        shards_exist = bool(prev_shards) and all((repo_root / s).exists() for s in prev_shards)

        # Case 1: Clean SHA cache hit -> zero cloning, zero shard rewrite!
        if prev_repo and prev_repo.get("head_sha") == head_sha and shards_exist and not force and not reclassify:
            rec = dict(prev_repo)
            rec.update(
                {
                    "stars": stars,
                    "open_issues": open_issues,
                    "pushed_at": pushed_at,
                    "upstream_size_kb": upstream_size_kb,
                    "license": license_id,
                    "description": description or rec.get("description", ""),
                    "sync_status": "cached_sha_hit",
                    "truncated": False,
                }
            )
            return rec, "cached_sha_hit"

        # Case 2: SHA unchanged, reclassify existing paths from shards without re-cloning.
        if prev_repo and prev_repo.get("head_sha") == head_sha and shards_exist and reclassify and not force:
            formal_paths = read_shard_paths(repo_root, prev_shards)
            total_repo_files = int(prev_repo.get("total_repo_files", len(formal_paths)))
            lean_toolchain = prev_repo.get("lean_toolchain")
            status = "reclassified"
        else:
            # Case 3: Blobless partial clone -> 100% untruncated tree listing without downloading file contents.
            with tempfile.TemporaryDirectory(prefix="gigalean_") as tmpdir:
                clone_cmd = [
                    "git", "clone",
                    "--filter=blob:none",
                    "--no-checkout",
                    "--depth=1",
                    "--single-branch",
                    "--branch", default_branch,
                    f"https://github.com/{full_name}.git",
                    tmpdir,
                ]
                res = subprocess.run(clone_cmd, capture_output=True, text=True, timeout=240)
                if res.returncode != 0:
                    raise RuntimeError(f"blobless clone failed: {res.stderr.strip()[:160]}")
                ls = subprocess.run(
                    ["git", "-C", tmpdir, "ls-tree", "-r", "--name-only", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
                if ls.returncode != 0:
                    raise RuntimeError(f"git ls-tree failed: {ls.stderr.strip()[:160]}")
                all_paths = ls.stdout.splitlines()

            total_repo_files = len(all_paths)
            formal_paths = [p for p in all_paths if p.endswith(exts)]
            lean_toolchain = None
            if "lean-toolchain" in all_paths:
                lean_toolchain = fetch_raw_text(full_name, head_sha, "lean-toolchain")
            status = "cloned_fresh"

        shard_info = write_repo_shards(repo_root, repo_cfg, formal_paths)
        primary_domain = (
            max(shard_info["domain_counts"].items(), key=lambda kv: (kv[1], kv[0]))[0]
            if shard_info["domain_counts"]
            else repo_cfg["default_domain"]
        )
        rec = {
            "full_name": full_name,
            "html_url": html_url,
            "tier": repo_cfg["tier"],
            "proof_assistant": repo_cfg["proof_assistant"],
            "default_domain": repo_cfg["default_domain"],
            "primary_domain": primary_domain,
            "paper_style": repo_cfg.get("paper_style"),
            "notes": repo_cfg.get("notes", ""),
            "auto_discovered": bool(repo_cfg.get("auto_discovered", False)),
            "default_branch": default_branch,
            "head_sha": head_sha,
            "pushed_at": pushed_at,
            "stars": stars,
            "open_issues": open_issues,
            "license": license_id,
            "description": description,
            "lean_toolchain": lean_toolchain,
            "upstream_size_kb": upstream_size_kb,
            "total_repo_files": total_repo_files,
            "truncated": False,
            "sync_status": status,
            **shard_info,
        }
        return rec, status

    except Exception as exc:
        if prev_repo:
            rec = dict(prev_repo)
            rec["sync_status"] = f"cached_on_error: {str(exc)[:100]}"
            return rec, "cached_on_error"
        return {
            "full_name": full_name,
            "html_url": html_url,
            "tier": repo_cfg["tier"],
            "proof_assistant": repo_cfg["proof_assistant"],
            "default_domain": repo_cfg["default_domain"],
            "primary_domain": repo_cfg["default_domain"],
            "notes": repo_cfg.get("notes", ""),
            "default_branch": default_branch,
            "head_sha": None,
            "pushed_at": pushed_at,
            "stars": stars,
            "open_issues": open_issues,
            "license": license_id,
            "description": description,
            "lean_toolchain": None,
            "upstream_size_kb": upstream_size_kb,
            "total_repo_files": 0,
            "formal_files": 0,
            "shard_files": [],
            "index_gz_bytes": 0,
            "domain_counts": {},
            "method_counts": {},
            "top_subareas": [],
            "paper_count": 0,
            "sample_paths_by_domain": {},
            "truncated": False,
            "sync_status": f"error: {str(exc)[:120]}",
        }, "error"


def sync_all(
    repo_root: Path,
    *,
    force: bool = False,
    reclassify: bool = False,
    max_workers: int = 8,
    only: set[str] | None = None,
    skip_megatheorems: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Run full discovery, incremental blobless scan, API aggregation, and return outputs."""
    t0 = time.monotonic()
    registry = read_json(repo_root / "config" / "registry.json")
    prev_summary = read_json(repo_root / "api" / "summary.json")
    prev_repos_doc = read_json(repo_root / "api" / "repos.json") or {}
    prev_repo_map = {r["full_name"]: r for r in prev_repos_doc.get("repositories", [])}

    repo_cfgs, gh_meta_cache = discover_repos(registry, only=only)
    # Preserve untouched repos if running with --only.
    preserved_repos = [
        r for fn, r in prev_repo_map.items() if only and fn not in only
    ]

    ext_map = {k: tuple(v) for k, v in registry["extensions_by_assistant"].items()}
    scanned_records: list[dict[str, Any]] = []
    status_counts: dict[str, int] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = [
            ex.submit(
                _scan_and_shard_one,
                repo_root,
                cfg,
                gh_meta_cache.get(cfg["full_name"]),
                ext_map[cfg["proof_assistant"]],
                prev_repo_map.get(cfg["full_name"]),
                force,
                reclassify,
            )
            for cfg in repo_cfgs
        ]
        for fut in concurrent.futures.as_completed(futs):
            rec, st = fut.result()
            scanned_records.append(rec)
            status_counts[st] = status_counts.get(st, 0) + 1

    all_records = scanned_records + preserved_repos
    tier_order = {t["slug"]: idx for idx, t in enumerate(registry["tiers"])}
    all_records.sort(key=lambda r: (tier_order.get(r["tier"], 99), -r["formal_files"], r["full_name"]))

    if skip_megatheorems:
        mega_stats = {
            "megatheorem_decl_files": int((prev_summary or {}).get("megatheorem_decl_files", 0)),
            "megatheorem_corollary_files": int((prev_summary or {}).get("megatheorem_corollary_files", 0)),
        }
    else:
        mega_stats = fetch_megatheorem_stats(prev_summary=prev_summary)

    checked_at = utcnow_iso()
    elapsed_sec = round(time.monotonic() - t0, 2)
    crawl_stats = {
        "duration_sec": elapsed_sec,
        "status_counts": dict(sorted(status_counts.items())),
        "max_workers": max_workers,
    }
    return write_catalog_and_apis(repo_root, registry, all_records, checked_at, crawl_stats, mega_stats)
