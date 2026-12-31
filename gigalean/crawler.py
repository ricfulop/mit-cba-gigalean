"""Incremental untruncated crawler using GitHub discovery + Reservoir + blobless partial clones."""

from __future__ import annotations

import concurrent.futures
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .classifier import REVIEWED_DOMAINS, extract_repo_paper_ids, infer_repo_default_domain
from .common import raw_github_url, read_json, utcnow_iso, write_json
from .decl_identity import is_commit, valid_location
from .formalization_manifest import parse_formalization_yaml
from .discovery_global import (
    discover_arxiv_lean,
    discover_codeberg_lean,
    discover_divergent_forks,
    discover_github_date_sliced,
    discover_gitlab_lean,
    discover_polyglot_lean,
    discover_transitive_dependencies,
)
from .indexer import derive_trust_level, read_shard_paths, write_catalog_and_apis, write_repo_shards
from .integrity import integrity_fields_for_repo
from .repository_screen import ContentIndex, Fingerprint, screen_repositories
from .t3_audit import discover_tree_lake_metadata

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


def _fetch_manifest_papers(
    full_name: str,
    head_sha: str,
    manifest_paths: list[str],
    *,
    max_manifests: int = 64,
) -> dict[str, dict[str, Any]]:
    """Fetch and parse up to ``max_manifests`` formalization.yaml files at ``head_sha``."""
    out: dict[str, dict[str, Any]] = {}
    for mpath in manifest_paths[:max_manifests]:
        raw = fetch_raw_text(full_name, head_sha, mpath)
        if not raw:
            continue
        parsed = parse_formalization_yaml(raw, manifest_path=mpath)
        if parsed:
            out[str(parsed.get("manifest_dir") or "")] = parsed
    return out


def _resolve_head_sha_via_api(full_name: str, default_branch: str) -> str | None:
    """Resolve branch tip SHA via GitHub Git Ref API."""
    try:
        doc = gh_api_json(f"repos/{full_name}/git/ref/heads/{default_branch}")
    except Exception:
        return None
    sha = (doc.get("object") or {}).get("sha") if isinstance(doc, dict) else None
    return str(sha) if sha else None


def resolve_remote_head_sha(
    full_name: str,
    default_branch: str,
    *,
    prefer_api: bool = False,
    git_url: str | None = None,
) -> str | None:
    """Resolve branch tip SHA via git ls-remote (GitHub or external forge) with GitHub REST API fallback."""
    is_external = bool(git_url) or (":" in full_name)
    remote_url = git_url or f"https://github.com/{full_name}.git"
    if prefer_api and not is_external:
        sha = _resolve_head_sha_via_api(full_name, default_branch)
        if sha:
            return sha

    try:
        res = subprocess.run(
            ["git", "ls-remote", remote_url, f"refs/heads/{default_branch}"],
            capture_output=True,
            text=True,
            timeout=25,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except subprocess.TimeoutExpired:
        res = None

    if res is not None and res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip().split()[0]
    if is_external:
        # Fallback to remote HEAD when default branch name differs on GitLab/Codeberg.
        try:
            res_head = subprocess.run(
                ["git", "ls-remote", remote_url, "HEAD"],
                capture_output=True,
                text=True,
                timeout=25,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            )
            if res_head.returncode == 0 and res_head.stdout.strip():
                return res_head.stdout.strip().split()[0]
        except Exception:
            pass
        return None
    return _resolve_head_sha_via_api(full_name, default_branch)


def list_repo_paths_via_github_trees(
    full_name: str,
    head_sha: str,
    max_depth: int = 4,
    *,
    lean_blobs: dict[str, str] | None = None,
) -> tuple[list[str], bool]:
    """List repository blob paths via GitHub Git Trees API, descending subtrees on truncation."""
    def record(entry: dict, prefix: str = "") -> str:
        path = prefix + entry["path"]
        if lean_blobs is not None and path.endswith(".lean") and entry.get("sha"):
            lean_blobs[path] = entry["sha"]
        return path

    def is_file(entry: dict) -> bool:
        return (isinstance(entry, dict) and entry.get("type") == "blob"
                and entry.get("mode") != "120000" and bool(entry.get("path")))

    root_resp = gh_api_json(f"repos/{full_name}/git/trees/{head_sha}", {"recursive": "1"})
    if not isinstance(root_resp, dict):
        raise RuntimeError(f"Unexpected git/trees response for {full_name}")
    if not root_resp.get("truncated"):
        paths = [
            record(e)
            for e in root_resp.get("tree", [])
            if is_file(e)
        ]
        return sorted(set(paths)), False

    collected: list[str] = []
    any_truncated = False

    def _walk(tree_sha: str, prefix: str, depth: int) -> None:
        nonlocal any_truncated
        if depth > 0:
            sub_rec = gh_api_json(f"repos/{full_name}/git/trees/{tree_sha}", {"recursive": "1"})
            sub_entries = sub_rec.get("tree", []) if isinstance(sub_rec, dict) else []
            if not (isinstance(sub_rec, dict) and sub_rec.get("truncated")):
                for entry in sub_entries:
                    if is_file(entry):
                        collected.append(record(entry, prefix))
                return
            if depth >= max_depth:
                any_truncated = True
                for entry in sub_entries:
                    if is_file(entry):
                        collected.append(record(entry, prefix))
                return

        non_rec = gh_api_json(f"repos/{full_name}/git/trees/{tree_sha}")
        entries = non_rec.get("tree", []) if isinstance(non_rec, dict) else []
        if isinstance(non_rec, dict) and non_rec.get("truncated"):
            any_truncated = True
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("path"):
                continue
            etype = entry.get("type")
            epath = str(entry["path"])
            if is_file(entry):
                collected.append(record(entry, prefix))
            elif etype == "tree" and entry.get("sha"):
                _walk(str(entry["sha"]), f"{prefix}{epath}/", depth + 1)

    _walk(head_sha, "", 0)
    return sorted(set(collected)), any_truncated


def parse_reservoir_metadata_dir(
    root_dir: Path,
    rule: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Parse Lean Reservoir index <owner>/<pkg>/metadata.json files into repo configs."""
    min_stars = int(rule.get("min_stars", 15))
    max_repos = int(rule.get("max_repos", 90))
    excl = set(rule.get("exclude", []))
    tier = str(rule.get("tier", "community-discovered"))
    assistant = str(rule.get("proof_assistant", "lean4"))

    candidates: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    seen: set[str] = set()
    for meta_path in root_dir.glob("*/*/metadata.json"):
        try:
            doc = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        sources = doc.get("sources") or []
        git_src = next(
            (s for s in sources if isinstance(s, dict) and s.get("type") == "git" and s.get("host") == "github"),
            None,
        )
        full_name = (git_src or {}).get("fullName") or doc.get("fullName") or ""
        if not full_name or "/" not in full_name or full_name in excl or full_name in seen:
            continue
        seen.add(full_name)
        stars = int(doc.get("stars") or 0)
        if stars < min_stars:
            continue
        desc = (doc.get("description") or "").strip()
        kws = [str(k) for k in (doc.get("keywords") or []) if k]
        default_branch = (git_src or {}).get("defaultBranch") or "main"
        dom = infer_repo_default_domain(full_name, desc, kws)
        cfg = {
            "full_name": full_name,
            "tier": tier,
            "proof_assistant": assistant,
            "default_domain": dom,
            "notes": rule.get("notes", "Auto-discovered Lean 4 library indexed in Lean Reservoir."),
            "auto_discovered": True,
            "discovery_source": "reservoir_index",
        }
        gh_stub = {
            "full_name": full_name,
            "stargazers_count": stars,
            "description": desc,
            "default_branch": default_branch,
            "pushed_at": doc.get("updatedAt"),
            "html_url": (git_src or {}).get("repoUrl") or f"https://github.com/{full_name}",
            "license": {"spdx_id": doc.get("license") or "Unknown"},
        }
        candidates.append((stars, cfg, gh_stub))

    candidates.sort(key=lambda item: (-item[0], item[1]["full_name"]))
    selected = candidates[:max_repos] if max_repos > 0 else candidates
    return [c[1] for c in selected], {c[1]["full_name"]: c[2] for c in selected}


def discover_from_reservoir_index(
    rule: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Sparse-checkout leanprover/reservoir-index metadata.json files with minimal bandwidth."""
    repo_name = str(rule.get("repo", "leanprover/reservoir-index"))
    branch = str(rule.get("branch", "master"))
    with tempfile.TemporaryDirectory(prefix="gigalean_reservoir_") as tmpdir:
        clone_cmd = [
            "git",
            "clone",
            "--depth=1",
            "--single-branch",
            "--filter=blob:none",
            "--sparse",
            "--branch",
            branch,
            f"https://github.com/{repo_name}.git",
            tmpdir,
        ]
        res = subprocess.run(clone_cmd, capture_output=True, text=True, timeout=90)
        if res.returncode != 0:
            raise RuntimeError(f"Reservoir sparse clone failed: {res.stderr.strip()[:160]}")
        sp = subprocess.run(
            ["git", "-C", tmpdir, "sparse-checkout", "set", "--no-cone", "/*/*/metadata.json"],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if sp.returncode != 0:
            raise RuntimeError(f"Reservoir sparse-checkout failed: {sp.stderr.strip()[:160]}")
        return parse_reservoir_metadata_dir(Path(tmpdir), rule)


_GITHUB_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_PALOMAR_META_KEYS = (
    "palomar_verified",
    "palomar_trust",
    "palomar_entries_count",
    "palomar_latest_id",
    "palomar_url",
)
_DIFFO_META_KEYS = (
    "diffo_audited",
    "diffo_status",
    "diffo_report_url",
    "diffo_summary",
    "diffo_audited_at",
    "diffo_discrepancies",
    "diffo_fixed",
)


def _diffo_fields_for_repo(full_name: str, audits_doc: dict[str, Any] | None) -> dict[str, Any]:
    """Return compact Diffo audit metadata fields for a repository if present in api/diffo_audits.json."""
    if not audits_doc or not isinstance(audits_doc.get("audits"), dict):
        return {}
    audits = audits_doc["audits"]
    entry = audits.get(full_name)
    if entry is None:
        lower = full_name.lower()
        for k, v in audits.items():
            if k.lower() == lower:
                entry = v
                break
    if not isinstance(entry, dict):
        return {}
    out: dict[str, Any] = {
        "diffo_audited": True,
        "diffo_status": str(entry.get("status") or "audited"),
    }
    if entry.get("report_url"):
        out["diffo_report_url"] = str(entry["report_url"])
    if entry.get("summary"):
        out["diffo_summary"] = str(entry["summary"])
    if entry.get("audited_at_utc"):
        out["diffo_audited_at"] = str(entry["audited_at_utc"])
    if entry.get("discrepancies_found") is not None:
        out["diffo_discrepancies"] = int(entry["discrepancies_found"])
    if entry.get("issues_fixed") is not None:
        out["diffo_fixed"] = int(entry["issues_fixed"])
    return out


def _fetch_json_url(url: str, *, retries: int = 3, timeout: float = 20.0) -> Any:
    """Fetch public JSON from a non-GitHub endpoint (e.g. Palomar CDN) with retry backoff."""
    last_err: Exception | None = None
    headers = {
        "Accept": "application/json",
        "User-Agent": "MIT-CBA-GigaLean/1.2 (+https://gigalean.org)",
    }
    for attempt in range(retries):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(1.0 * (2**attempt))
                continue
            raise
        except Exception as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(0.8 * (2**attempt))
                continue
            raise
    raise RuntimeError(f"JSON fetch failed for {url}: {last_err}")


def parse_palomar_entries(
    entries: list[dict[str, Any]],
    rule: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Parse Palomar Registry JSON entries into GigaLean repo configs + verification metadata."""
    allowed_trust = {
        str(t).lower()
        for t in (rule.get("trust_levels") or ["high", "qualified"])
        if t
    }
    max_repos = int(rule.get("max_repos", 250))
    excl_lower = {str(x).lower() for x in (rule.get("exclude") or [])}
    tier = str(rule.get("tier", "community-discovered"))
    assistant = str(rule.get("proof_assistant", "lean4"))
    site_url = str(rule.get("site_url", "https://palomar-registry.org")).rstrip("/")

    # Aggregate entries per canonical GitHub owner/repo (case-insensitive).
    by_repo: dict[str, dict[str, Any]] = {}
    seen_entry_ids: set[str] = set()

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("id") or "").strip()
        if eid:
            if eid in seen_entry_ids:
                continue
            seen_entry_ids.add(eid)
        status = str(entry.get("status") or "registered").lower()
        if status and status != "registered":
            continue
        if entry.get("source_omitted"):
            continue
        trust_obj = entry.get("trust")
        trust_level = (
            str(trust_obj.get("level") or "").lower()
            if isinstance(trust_obj, dict)
            else str(trust_obj or "").lower()
        )
        if allowed_trust and trust_level and trust_level not in allowed_trust:
            continue

        src = entry.get("source")
        raw_repo = str((src or {}).get("repository") or "").strip() if isinstance(src, dict) else ""
        if not raw_repo or not _GITHUB_SLUG_RE.fullmatch(raw_repo):
            continue
        key = raw_repo.lower()
        if key.startswith("palomararchive/") or key in excl_lower:
            continue

        published_at = str(entry.get("published_at") or "")
        version = int(entry.get("version") or 1)
        title = str(entry.get("title") or "").strip()
        abstract = str(entry.get("abstract") or "").strip()
        cls_obj = entry.get("classification") if isinstance(entry.get("classification"), dict) else {}
        arxiv_cats = [str(x) for x in (cls_obj.get("arxiv") or []) if x]
        msc_codes = [str(x) for x in (cls_obj.get("msc2020") or []) if x]

        agg = by_repo.get(key)
        if agg is None:
            agg = {
                "full_name": raw_repo,
                "count": 0,
                "best_trust": trust_level or "high",
                "latest_published_at": published_at,
                "latest_id": eid,
                "latest_version": version,
                "titles": [],
                "abstracts": [],
                "keywords": [],
            }
            by_repo[key] = agg

        agg["count"] += 1
        if trust_level == "high":
            agg["best_trust"] = "high"
        if published_at >= agg["latest_published_at"] and eid:
            agg["latest_published_at"] = published_at
            agg["latest_id"] = eid
            agg["latest_version"] = version
        if title and len(agg["titles"]) < 3:
            agg["titles"].append(title)
        if abstract and len(agg["abstracts"]) < 1:
            agg["abstracts"].append(abstract[:400])
        for kw in arxiv_cats + msc_codes:
            if kw not in agg["keywords"] and len(agg["keywords"]) < 12:
                agg["keywords"].append(kw)

    palomar_meta_by_lower: dict[str, dict[str, Any]] = {}
    candidates: list[tuple[int, str, dict[str, Any]]] = []

    for key, agg in by_repo.items():
        fn = agg["full_name"]
        latest_id = agg["latest_id"]
        latest_ver = agg["latest_version"]
        palomar_url = (
            f"{site_url}/entry?id={urllib.parse.quote(latest_id)}&version={latest_ver}"
            if latest_id
            else f"{site_url}/?q={urllib.parse.quote(fn)}"
        )
        pmeta = {
            "palomar_verified": True,
            "palomar_trust": agg["best_trust"],
            "palomar_entries_count": agg["count"],
            "palomar_latest_id": latest_id or None,
            "palomar_url": palomar_url,
        }
        palomar_meta_by_lower[key] = pmeta

        desc_hint = " ".join(agg["titles"] + agg["abstracts"])
        dom = infer_repo_default_domain(fn, desc_hint, agg["keywords"])
        title_snippet = f" — {agg['titles'][0][:120]}" if agg["titles"] else ""
        cfg = {
            "full_name": fn,
            "tier": tier,
            "proof_assistant": assistant,
            "default_domain": dom,
            "notes": f"Palomar Registry verified Lean 4 formalization ({agg['count']} {'entry' if agg['count'] == 1 else 'entries'}){title_snippet}.",
            "auto_discovered": True,
            "discovery_source": "palomar_registry",
            **pmeta,
        }
        candidates.append((agg["count"], agg["latest_published_at"], cfg))

    candidates.sort(key=lambda item: item[2]["full_name"].lower())
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected = candidates[:max_repos] if max_repos > 0 else candidates
    return [c[2] for c in selected], palomar_meta_by_lower


def discover_from_palomar_registry(
    rule: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Fetch public CC0 Palomar Registry JSON feeds (recent.json + /api/v1/results pages)."""
    base_url = str(rule.get("base_url", "https://data.palomar-registry.org")).rstrip("/")
    max_api_pages = int(rule.get("max_api_pages", 12))
    max_repos = int(rule.get("max_repos", 300))

    collected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_repos_lower: set[str] = set()

    def _add_batch(batch: Any) -> None:
        if not isinstance(batch, list):
            return
        for item in batch:
            if not isinstance(item, dict):
                continue
            eid = str(item.get("id") or "").strip()
            if eid and eid in seen_ids:
                continue
            if eid:
                seen_ids.add(eid)
            collected.append(item)
            src = item.get("source")
            if isinstance(src, dict) and src.get("repository"):
                seen_repos_lower.add(str(src["repository"]).strip().lower())

    recent_doc = _fetch_json_url(f"{base_url}/recent.json")
    if isinstance(recent_doc, dict):
        _add_batch(recent_doc.get("entries"))

    # max_api_pages == 0 means unlimited pagination (bounded by 250-page safety valve).
    eff_pages = 250 if max_api_pages <= 0 else max_api_pages
    cursor: str | None = None
    for page_idx in range(eff_pages):
        if max_repos > 0 and len(seen_repos_lower) >= max_repos:
            break
        url = f"{base_url}/api/v1/results"
        if cursor:
            url = f"{url}?{urllib.parse.urlencode({'cursor': cursor})}"
        try:
            if page_idx > 0:
                time.sleep(0.25)
            page_doc = _fetch_json_url(url)
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                # Registry revision changed mid-cursor; stop cleanly with collected entries.
                break
            print(f"[gigalean] palomar API page {page_idx + 1} warning: {exc}", file=sys.stderr)
            break
        except Exception as exc:
            print(f"[gigalean] palomar API page {page_idx + 1} warning: {exc}", file=sys.stderr)
            break
        if not isinstance(page_doc, dict):
            break
        _add_batch(page_doc.get("entries"))
        cursor = page_doc.get("next")
        if not cursor:
            break

    return parse_palomar_entries(collected, rule)


def load_accepted_submissions(repo_root: Path, allowed_tiers: set[str]) -> list[dict[str, Any]]:
    """Load accepted community/agent repository submissions from submissions/accepted/."""
    accepted_dir = repo_root / "submissions" / "accepted"
    if not accepted_dir.exists():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(accepted_dir.glob("*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if str(doc.get("kind") or "").lower() != "repository":
            continue
        full_name = str(doc.get("full_name") or "").strip()
        if not full_name or "/" not in full_name:
            continue
        req_tier = str(doc.get("tier") or "community-discovered").strip()
        tier = req_tier if req_tier in allowed_tiers and req_tier not in ("mit-cba", "core-foundation") else "community-discovered"
        dom = str(doc.get("domain") or "").strip() or infer_repo_default_domain(full_name, str(doc.get("title") or ""))
        out.append(
            {
                "full_name": full_name,
                "tier": tier,
                "proof_assistant": str(doc.get("proof_assistant") or "lean4"),
                "default_domain": dom,
                "notes": str(doc.get("notes") or f"Community-submitted repository ({doc.get('submission_id', path.stem)})."),
                "auto_discovered": True,
                "discovery_source": "submission",
            }
        )
    return out


_SINCE_DAYS_RE = re.compile(r"\{since_days_(\d+)\}")


def expand_search_query(query: str, *, now: datetime | None = None) -> str:
    """Expand rolling date placeholders like {since_days_30} into YYYY-MM-DD."""
    ref = now or datetime.now(timezone.utc)

    def _repl(match: re.Match[str]) -> str:
        days = int(match.group(1))
        return (ref - timedelta(days=days)).strftime("%Y-%m-%d")

    return _SINCE_DAYS_RE.sub(_repl, query)


def load_sticky_discovered_repos(
    repo_root: Path,
    exclude: set[str],
    allowed_tiers: set[str],
) -> list[dict[str, Any]]:
    """Retain previously auto-discovered repos with indexed proofs across rolling windows."""
    repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    exclude_lower = {x.lower() for x in exclude}
    out: list[dict[str, Any]] = []
    for row in repos_doc.get("repositories", []):
        if not isinstance(row, dict) or not row.get("auto_discovered"):
            continue
        fn = str(row.get("full_name") or "").strip()
        if not fn or "/" not in fn or fn.lower() in exclude_lower:
            continue
        if int(row.get("formal_files") or 0) <= 0:
            continue
        tier = str(row.get("tier") or "community-discovered")
        if allowed_tiers and tier not in allowed_tiers:
            tier = "community-discovered"
        sticky_cfg: dict[str, Any] = {
            "full_name": fn,
            "tier": tier,
            "proof_assistant": str(row.get("proof_assistant") or "lean4"),
            "default_domain": str(row.get("default_domain") or row.get("primary_domain") or "formalized-papers-general"),
            "paper_style": row.get("paper_style"),
            "notes": str(row.get("notes") or "Previously auto-discovered Lean 4 repository."),
            "auto_discovered": True,
            "discovery_source": str(row.get("discovery_source") or "retained_discovered"),
        }
        if sticky_cfg["discovery_source"] == "lake_project" and is_commit(row.get("head_sha")):
            sticky_cfg["pinned_sha"] = row["head_sha"]
        if row.get("git_url"):
            sticky_cfg["git_url"] = row["git_url"]
        if row.get("html_url") and ":" in fn:
            sticky_cfg["html_url"] = row["html_url"]
        if row.get("palomar_verified"):
            for k in _PALOMAR_META_KEYS:
                if row.get(k) is not None:
                    sticky_cfg[k] = row[k]
        out.append(sticky_cfg)
    return out


def lake_project_pins(rule: dict) -> dict[str, str]:
    """Follow only direct Git dependencies under the configured GitHub owner."""
    repo = rule["repo"]
    sha = resolve_remote_head_sha(repo, rule.get("branch", "main"))
    if not is_commit(sha):
        raise ValueError(f"Cannot pin {repo}")
    manifest = fetch_raw_text(repo, sha, "lake-manifest.json")
    if not manifest:
        raise ValueError(f"Missing lake-manifest.json for {repo} at {sha}")
    pins = {repo: sha}
    owner = repo.split("/")[0]
    for pkg in json.loads(manifest)["packages"]:
        if pkg.get("inherited") is not False or pkg.get("type") != "git":
            continue
        url = str(pkg.get("url") or "").removesuffix(".git")
        if not url.startswith(f"https://github.com/{owner}/"):
            continue
        name = url.removeprefix("https://github.com/")
        rev = pkg.get("rev")
        if not valid_location(name, "lake-manifest.json") or not is_commit(rev) or name == repo:
            raise ValueError(f"Invalid Lake dependency for {repo}")
        if pins.setdefault(name, rev) != rev or len(pins) > 17:
            raise ValueError(f"Conflicting or excessive Lake dependencies for {repo}")
    return pins


def active_lean_projects(rule: dict, skip: set[str], previous: list[dict]) -> list[dict]:
    """Give large projects a bounded path into sync even when they have zero stars."""
    since = datetime.now(timezone.utc) - timedelta(hours=rule["lookback_hours"])
    query = ("language:Lean is:public fork:false archived:false "
             f"size:>={rule['min_size_kb']} pushed:>={since:%Y-%m-%dT%H:%M:%SZ}")
    history = {r["full_name"].lower(): r for r in previous}
    rows = {}
    for page in range(1, rule["max_pages"] + 1):
        try:
            result = gh_api_json("search/repositories", {
                "q": query, "sort": "updated", "order": "desc", "per_page": "100", "page": str(page),
            })
        except Exception as exc:
            print(f"[gigalean] active Lean page {page} unavailable: {exc}", file=sys.stderr)
            break
        for row in result["items"]:
            rows[row["full_name"].lower()] = row
        if result.get("incomplete_results") or (page == rule["max_pages"] and result.get("total_count", 0) > page * 100):
            print(f"[gigalean] active Lean search has incomplete coverage on page {page}", file=sys.stderr)
        if len(result["items"]) < 100:
            break

    # A repository may leave the rolling search window while waiting for a slot.
    queued = [r for k, r in history.items() if k not in skip and k not in rows and r["status"] == "queued"]
    queued.sort(key=lambda r: (r.get("failed_rechecks", 0), -(r.get("source_files") or 0), r["full_name"]))
    for entry in queued[:rule["max_repos"]]:
        name = entry["full_name"]
        try:
            if valid_location(name, "lean-toolchain"):
                rows[name.lower()] = gh_api_json(f"repos/{name}")
            else:
                entry["status"] = "ineligible"
        except Exception as exc:
            # Carry the retry count into the next report so a failed batch
            # cannot permanently consume the recheck budget.
            entry["failed_rechecks"] = entry.get("failed_rechecks", 0) + 1
            print(f"[gigalean] cannot recheck queued repository {name}: {exc}", file=sys.stderr)

    eligible = []
    for key, row in rows.items():
        name = row.get("full_name", "")
        last = history.get(key, {})
        if (key in skip or key != name.lower() or not valid_location(name, "lean-toolchain")
                or row.get("fork") or row.get("private") or row.get("archived")
                or row.get("language") != "Lean" or row.get("size", 0) < rule["min_size_kb"]):
            if key not in skip and last.get("status") == "queued":
                last["status"] = "ineligible"
            continue
        if (last.get("status") == "below_threshold"
                and last.get("pushed_at") and last["pushed_at"] == row.get("pushed_at")):
            continue
        eligible.append(row)
    def priority(row: dict) -> tuple:
        last = history.get(row["full_name"].lower(), {})
        return (last.get("status") != "queued", -(last.get("source_files") or 0), -row["size"], row["full_name"])

    eligible.sort(key=priority)
    return eligible[:rule["max_inspect"]]


def discover_repos(
    registry: dict[str, Any],
    only: set[str] | None = None,
    *,
    repo_root: Path | None = None,
    skip_discovery: bool = False,
    screen_history: list[dict] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Expand curated list, accepted submissions, sticky discoveries, and auto-discovery rules."""
    targets: dict[str, dict[str, Any]] = {}
    for entry in registry.get("curated_repos", []):
        cfg = dict(entry)
        cfg.setdefault("auto_discovered", False)
        cfg.setdefault("discovery_source", "curated")
        targets[entry["full_name"]] = cfg

    allowed_tiers = {t["slug"] for t in registry.get("tiers", []) if t.get("slug")}
    global_excl: set[str] = set()
    for rule in registry.get("auto_discover", []):
        global_excl.update(rule.get("exclude", []))

    if repo_root is not None:
        for sub_cfg in load_accepted_submissions(repo_root, allowed_tiers):
            if sub_cfg["full_name"] not in targets:
                targets[sub_cfg["full_name"]] = sub_cfg
        if not skip_discovery:
            for prev_cfg in load_sticky_discovered_repos(repo_root, global_excl, allowed_tiers):
                if prev_cfg["full_name"] not in targets:
                    targets[prev_cfg["full_name"]] = prev_cfg

    gh_meta_cache: dict[str, dict[str, Any]] = {}
    palomar_meta_all: dict[str, dict[str, Any]] = {}

    if not skip_discovery:
        for rule in registry.get("auto_discover", []):
            rtype = rule.get("type")
            try:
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
                            if name.startswith(prefix) and fn not in targets and not row.get("archived"):
                                targets[fn] = {
                                    "full_name": fn,
                                    "tier": rule["tier"],
                                    "proof_assistant": rule["proof_assistant"],
                                    "default_domain": rule["default_domain"],
                                    "paper_style": rule.get("paper_style"),
                                    "notes": rule.get("notes", ""),
                                    "auto_discovered": True,
                                    "discovery_source": "org_prefix",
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
                            if fn in excl or fn in targets or row.get("fork") or row.get("private") or row.get("archived"):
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
                                    "discovery_source": "user_keyword",
                                }
                        if len(rows) < 100:
                            break
                        page += 1

                elif rtype == "reservoir_index":
                    res_cfgs, res_meta = discover_from_reservoir_index(rule)
                    for fn, m in res_meta.items():
                        gh_meta_cache.setdefault(fn, m)
                    for cfg in res_cfgs:
                        fn = cfg["full_name"]
                        if fn not in targets:
                            targets[fn] = cfg

                elif rtype == "palomar_registry":
                    pal_cfgs, pal_meta_by_lower = discover_from_palomar_registry(rule)
                    palomar_meta_all.update(pal_meta_by_lower)
                    existing_lower = {k.lower() for k in targets}
                    for cfg in pal_cfgs:
                        fn = cfg["full_name"]
                        if fn.lower() not in existing_lower:
                            targets[fn] = cfg
                            existing_lower.add(fn.lower())

                elif rtype == "org_lean":
                    excl = set(rule.get("exclude", []))
                    tier = str(rule.get("tier", "community-discovered"))
                    assistant = str(rule.get("proof_assistant", "lean4"))
                    for org_spec in rule.get("orgs", []):
                        org_name = str(org_spec["org"])
                        min_stars = int(org_spec.get("min_stars", 10))
                        req_kw = bool(org_spec.get("require_keyword_match", False))
                        page = 1
                        while True:
                            try:
                                rows = gh_api_json(
                                    f"orgs/{org_name}/repos",
                                    {"per_page": "100", "sort": "pushed", "direction": "desc", "page": str(page)},
                                )
                            except urllib.error.HTTPError as exc:
                                if exc.code == 404:
                                    rows = gh_api_json(
                                        f"users/{org_name}/repos",
                                        {"per_page": "100", "sort": "pushed", "direction": "desc", "page": str(page)},
                                    )
                                else:
                                    raise
                            if not rows:
                                break
                            for row in rows:
                                fn = row.get("full_name", "")
                                gh_meta_cache[fn] = row
                                if fn in excl or fn in targets or row.get("fork") or row.get("private") or row.get("archived"):
                                    continue
                                if int(row.get("stargazers_count") or 0) < min_stars:
                                    continue
                                lang = (row.get("language") or "").lower()
                                desc = row.get("description") or ""
                                topics = [str(t) for t in (row.get("topics") or [])]
                                hay = f"{row.get('name', '')} {desc} {' '.join(topics)}".lower()
                                if req_kw:
                                    is_lean = lang == "lean" or any(
                                        k in hay for k in ("lean4", "lean 4", "formal-", "formally verified", "mathlib")
                                    )
                                elif org_spec.get("include_all_non_fork"):
                                    is_lean = True
                                else:
                                    is_lean = lang == "lean" or any(
                                        k in hay for k in ("lean", "formally verified", "mathlib")
                                    )
                                if not is_lean:
                                    continue
                                dom = infer_repo_default_domain(fn, desc, topics)
                                targets[fn] = {
                                    "full_name": fn,
                                    "tier": tier,
                                    "proof_assistant": assistant,
                                    "default_domain": dom,
                                    "notes": rule.get("notes", ""),
                                    "auto_discovered": True,
                                    "discovery_source": "org_lean",
                                }
                            if len(rows) < 100 or page >= 3:
                                break
                            page += 1

                elif rtype == "lake_project":
                    if only and not any(n.startswith(rule["repo"].split("/")[0] + "/") for n in only):
                        continue
                    pins = lake_project_pins(rule)
                    for fn, rev in pins.items():
                        if fn in global_excl or (fn in targets and targets[fn].get("discovery_source") != "lake_project"):
                            continue
                        targets[fn] = {
                            "full_name": fn, "pinned_sha": rev, "default_domain": rule["default_domain"],
                            "tier": "community-discovered", "proof_assistant": "lean4",
                            "notes": rule["notes"], "auto_discovered": True, "discovery_source": "lake_project",
                        }

                elif rtype == "active_lean" and not only and repo_root:
                    if screen_history is None:
                        screen_history = read_json(repo_root / "api" / "discovery_screen.json", {}).get("repositories", [])
                    skip = {name.lower() for name in (*targets, *global_excl)}
                    for row in active_lean_projects(rule, skip, screen_history):
                        fn = row["full_name"]
                        gh_meta_cache[fn] = row
                        targets[fn] = {
                            "full_name": fn, "tier": "community-discovered", "proof_assistant": "lean4",
                            "default_domain": infer_repo_default_domain(fn, row.get("description") or "", row.get("topics") or []),
                            "auto_discovered": True, "discovery_source": "active_lean", "notes": rule["notes"],
                        }

                elif rtype == "github_search":
                    excl = set(rule.get("exclude", []))
                    default_min_stars = int(rule.get("min_stars", 20))
                    max_repos = int(rule.get("max_repos", 50))
                    default_per_page = int(rule.get("per_page", 25))
                    default_max_pages = int(rule.get("max_pages", 1))
                    default_allow_archived = bool(rule.get("allow_archived", False))
                    default_sort = str(rule.get("sort", "stars"))
                    tier = str(rule.get("tier", "community-discovered"))
                    assistant = str(rule.get("proof_assistant", "lean4"))
                    added_here = 0
                    for q_spec in rule.get("queries", []):
                        if max_repos > 0 and added_here >= max_repos:
                            break
                        if isinstance(q_spec, dict):
                            raw_q = str(q_spec.get("q") or "").strip()
                            q_sort = str(q_spec.get("sort") or default_sort)
                            q_min_stars = int(q_spec.get("min_stars", default_min_stars))
                            q_per_page = int(q_spec.get("per_page", default_per_page))
                            q_max_pages = int(q_spec.get("max_pages", default_max_pages))
                            q_allow_archived = bool(q_spec.get("allow_archived", default_allow_archived))
                        else:
                            raw_q = str(q_spec).strip()
                            q_sort = default_sort
                            q_min_stars = default_min_stars
                            q_per_page = default_per_page
                            q_max_pages = default_max_pages
                            q_allow_archived = default_allow_archived
                        if not raw_q:
                            continue
                        q = expand_search_query(raw_q)
                        for page_num in range(1, max(1, min(10, q_max_pages)) + 1):
                            if max_repos > 0 and added_here >= max_repos:
                                break
                            try:
                                res = gh_api_json(
                                    "search/repositories",
                                    {
                                        "q": q,
                                        "sort": q_sort,
                                        "order": "desc",
                                        "per_page": str(q_per_page),
                                        "page": str(page_num),
                                    },
                                )
                            except Exception as q_exc:
                                print(f"[gigalean] github_search query warning ({q!r} p{page_num}): {q_exc}", file=sys.stderr)
                                break
                            items = res.get("items", [])
                            if not items:
                                break
                            for row in items:
                                fn = row.get("full_name", "")
                                gh_meta_cache[fn] = row
                                if fn in excl or fn in targets or row.get("fork") or row.get("private"):
                                    continue
                                if (not q_allow_archived) and row.get("archived"):
                                    continue
                                if int(row.get("stargazers_count") or 0) < q_min_stars:
                                    continue
                                desc = row.get("description") or ""
                                topics = [str(t) for t in (row.get("topics") or [])]
                                dom = infer_repo_default_domain(fn, desc, topics)
                                targets[fn] = {
                                    "full_name": fn,
                                    "tier": tier,
                                    "proof_assistant": assistant,
                                    "default_domain": dom,
                                    "notes": rule.get("notes", ""),
                                    "auto_discovered": True,
                                    "discovery_source": "github_search",
                                }
                                added_here += 1
                                if max_repos > 0 and added_here >= max_repos:
                                    break
                            if len(items) < q_per_page:
                                break

                elif rtype == "transitive_lake" and repo_root is not None:
                    excl_l = {x.lower() for x in (*global_excl, *(rule.get("exclude") or []))}
                    ex_l = {k.lower() for k in targets}
                    for cfg in discover_transitive_dependencies(
                        repo_root,
                        existing_lower=ex_l,
                        exclude_lower=excl_l,
                        max_seed_repos=int(rule.get("max_seed_repos", 120)),
                        max_discover=int(rule.get("max_repos", 120)),
                        tier=str(rule.get("tier", "community-discovered")),
                    ):
                        fn = cfg["full_name"]
                        if fn.lower() not in ex_l:
                            targets[fn] = cfg
                            ex_l.add(fn.lower())

                elif rtype == "polyglot_lean":
                    excl_l = {x.lower() for x in (*global_excl, *(rule.get("exclude") or []))}
                    ex_l = {k.lower() for k in targets}
                    for cfg in discover_polyglot_lean(
                        gh_api_json,
                        queries=list(rule.get("queries") or []) or None,
                        max_pages_per_query=int(rule.get("max_pages_per_query", 2)),
                        max_repos=int(rule.get("max_repos", 100)),
                        existing_lower=ex_l,
                        exclude_lower=excl_l,
                        tier=str(rule.get("tier", "community-discovered")),
                    ):
                        fn = cfg["full_name"]
                        if fn.lower() not in ex_l:
                            targets[fn] = cfg
                            ex_l.add(fn.lower())

                elif rtype == "divergent_forks":
                    excl_l = {x.lower() for x in (*global_excl, *(rule.get("exclude") or []))}
                    ex_l = {k.lower() for k in targets}
                    fk_cfgs, fk_meta = discover_divergent_forks(
                        gh_api_json,
                        base_repos=list(rule.get("base_repos") or []) or None,
                        min_ahead_by=int(rule.get("min_ahead_by", 20)),
                        max_forks_per_base=int(rule.get("max_forks_per_base", 20)),
                        max_repos=int(rule.get("max_repos", 40)),
                        existing_lower=ex_l,
                        exclude_lower=excl_l,
                        tier=str(rule.get("tier", "community-discovered")),
                    )
                    gh_meta_cache.update(fk_meta)
                    for cfg in fk_cfgs:
                        fn = cfg["full_name"]
                        if fn.lower() not in ex_l:
                            targets[fn] = cfg
                            ex_l.add(fn.lower())

                elif rtype == "external_forges":
                    excl_l = {x.lower() for x in (*global_excl, *(rule.get("exclude") or []))}
                    ex_l = {k.lower() for k in targets}
                    tier_ef = str(rule.get("tier", "community-discovered"))
                    if rule.get("enable_gitlab", True):
                        gl_cfgs, gl_meta = discover_gitlab_lean(
                            hosts=list(rule.get("gitlab_hosts") or []) or None,
                            max_repos=int(rule.get("max_gitlab_repos", 60)),
                            existing_lower=ex_l,
                            exclude_lower=excl_l,
                            tier=tier_ef,
                        )
                        gh_meta_cache.update(gl_meta)
                        for cfg in gl_cfgs:
                            fn = cfg["full_name"]
                            if fn.lower() not in ex_l:
                                targets[fn] = cfg
                                ex_l.add(fn.lower())
                    if rule.get("enable_codeberg", True):
                        cb_cfgs, cb_meta = discover_codeberg_lean(
                            max_repos=int(rule.get("max_codeberg_repos", 40)),
                            existing_lower=ex_l,
                            exclude_lower=excl_l,
                            tier=tier_ef,
                        )
                        gh_meta_cache.update(cb_meta)
                        for cfg in cb_cfgs:
                            fn = cfg["full_name"]
                            if fn.lower() not in ex_l:
                                targets[fn] = cfg
                                ex_l.add(fn.lower())

                elif rtype == "arxiv_lean":
                    excl_l = {x.lower() for x in (*global_excl, *(rule.get("exclude") or []))}
                    targets_by_lower = {k.lower(): k for k in targets}
                    ex_l = set(targets_by_lower.keys())
                    arxiv_links: dict[str, list[str]] = {}
                    for cfg in discover_arxiv_lean(
                        max_results=int(rule.get("max_results", 80)),
                        max_repos=int(rule.get("max_repos", 50)),
                        existing_lower=ex_l,
                        exclude_lower=excl_l,
                        tier=str(rule.get("tier", "formalized-papers")),
                        paper_links_out=arxiv_links,
                    ):
                        fn = cfg["full_name"]
                        if fn.lower() not in ex_l:
                            targets[fn] = cfg
                            targets_by_lower[fn.lower()] = fn
                            ex_l.add(fn.lower())
                    # Attach discovered arXiv paper_ids onto existing repos too so standalone repos get linked
                    for repo_l, pids in arxiv_links.items():
                        existing_fn = targets_by_lower.get(repo_l)
                        if not existing_fn:
                            continue
                        tcfg = targets[existing_fn]
                        merged = list(tcfg.get("paper_ids") or [])
                        if tcfg.get("paper_id") and tcfg["paper_id"] not in merged:
                            merged.insert(0, str(tcfg["paper_id"]))
                        for p in pids:
                            if p not in merged:
                                merged.append(p)
                        if merged:
                            targets[existing_fn] = {**tcfg, "paper_ids": merged}

                elif rtype == "discovery_queue" and repo_root is not None:
                    # Ingest bounded batches from api/discovery_queue.json (populated by scripts/backfill_discovery.py)
                    q_path = repo_root / str(rule.get("path") or "api/discovery_queue.json")
                    q_doc = read_json(q_path, {}) or {}
                    q_items = q_doc.get("repositories") if isinstance(q_doc, dict) else []
                    batch_cap = int(rule.get("max_per_sync", 250))
                    excl_l = {x.lower() for x in (*global_excl, *(rule.get("exclude") or []))}
                    ex_l = {k.lower() for k in targets}
                    admitted_q = 0
                    for q_item in q_items or []:
                        if batch_cap > 0 and admitted_q >= batch_cap:
                            break
                        if not isinstance(q_item, dict):
                            continue
                        fn = str(q_item.get("full_name") or "").strip()
                        if not fn or fn.lower() in ex_l or fn.lower() in excl_l:
                            continue
                        cfg_q = {
                            "full_name": fn,
                            "tier": str(q_item.get("tier") or rule.get("tier") or "community-discovered"),
                            "proof_assistant": str(q_item.get("proof_assistant") or "lean4"),
                            "default_domain": str(q_item.get("default_domain") or "formalized-papers-general"),
                            "notes": str(q_item.get("notes") or "Admitted from GigaLean global discovery backfill queue."),
                            "auto_discovered": True,
                            "discovery_source": str(q_item.get("discovery_source") or "discovery_queue"),
                        }
                        if q_item.get("git_url"):
                            cfg_q["git_url"] = q_item["git_url"]
                        if q_item.get("html_url"):
                            cfg_q["html_url"] = q_item["html_url"]
                        targets[fn] = cfg_q
                        ex_l.add(fn.lower())
                        admitted_q += 1

                elif rtype == "community_feeds":
                    # Auto-admit Lean 4 repositories discovered on Lean Zulip channels & Hacker News
                    # (including hybrid C/Rust/Python+Lean repos that GitHub `language:Lean` misses).
                    excl = set(rule.get("exclude", []))
                    tier = str(rule.get("tier", "community-discovered"))
                    assistant = str(rule.get("proof_assistant", "lean4"))
                    max_repos = int(rule.get("max_repos", 60))
                    min_stars_hn = int(rule.get("min_stars_hn", 5))
                    added_here = 0

                    # 1. Lean Zulip web-public channels
                    if rule.get("enable_zulip", True):
                        try:
                            from scripts.discover_candidates import discover_from_zulip_channels

                            z_cands = discover_from_zulip_channels(
                                lookback_days=int(rule.get("zulip_lookback_days", 21)),
                                max_verify=int(rule.get("zulip_max_verify", 50)),
                                skip_lower={x.lower() for x in (set(targets.keys()) | excl)},
                            )
                            for cand in z_cands:
                                fn = cand.get("full_name", "")
                                if not fn or fn in targets or fn in excl:
                                    continue
                                targets[fn] = {
                                    "full_name": fn,
                                    "tier": tier,
                                    "proof_assistant": assistant,
                                    "default_domain": cand.get("suggested_domain") or "formalized-papers-general",
                                    "notes": f"Auto-discovered via Lean Zulip (#{cand.get('zulip_channel', 'announcements')}).",
                                    "auto_discovered": True,
                                    "discovery_source": "lean_zulip",
                                }
                                added_here += 1
                                if added_here >= max_repos:
                                    break
                        except Exception as z_exc:
                            print(f"[gigalean] zulip auto-discovery warning: {z_exc}", file=sys.stderr)

                    # 2. Hacker News stories linking to GitHub repos mentioning Lean / formal verification
                    if rule.get("enable_hn", True) and added_here < max_repos:
                        cutoff_i = int((datetime.now(timezone.utc) - timedelta(days=int(rule.get("hn_lookback_days", 30)))).timestamp())
                        hn_queries = [
                            "lean github.com",
                            "lean4 github.com",
                            "formally verified github.com",
                            "mathlib github.com",
                        ]
                        hn_seen: set[str] = set()
                        for hq in hn_queries:
                            if added_here >= max_repos:
                                break
                            try:
                                qs = urllib.parse.urlencode(
                                    {
                                        "query": hq,
                                        "tags": "story",
                                        "numericFilters": f"created_at_i>{cutoff_i},points>10",
                                        "hitsPerPage": "40",
                                    }
                                )
                                req = urllib.request.Request(
                                    f"https://hn.algolia.com/api/v1/search_by_date?{qs}",
                                    headers={"User-Agent": "MIT-CBA-GigaLean/1.2 (+https://gigalean.org)"},
                                )
                                with urllib.request.urlopen(req, timeout=8.0) as resp:
                                    hdata = json.loads(resp.read().decode("utf-8", errors="replace"))
                            except Exception:
                                continue
                            for hit in hdata.get("hits") or []:
                                if added_here >= max_repos:
                                    break
                                surl = str(hit.get("url") or "")
                                if "github.com/" not in surl.lower():
                                    continue
                                try:
                                    segs = [s for s in urllib.parse.urlparse(surl).path.strip("/").split("/") if s]
                                    if len(segs) < 2:
                                        continue
                                    cand_fn = f"{segs[0]}/{segs[1].removesuffix('.git')}"
                                except Exception:
                                    continue
                                key = cand_fn.lower()
                                if key in hn_seen or any(t.lower() == key for t in targets) or any(e.lower() == key for e in excl):
                                    continue
                                hn_seen.add(key)
                                try:
                                    row = gh_api_json(f"repos/{cand_fn}")
                                except Exception:
                                    continue
                                if not isinstance(row, dict) or not row.get("full_name"):
                                    continue
                                if row.get("fork") or row.get("private") or row.get("archived"):
                                    continue
                                if int(row.get("stargazers_count") or 0) < min_stars_hn:
                                    continue
                                fn = str(row["full_name"])
                                gh_meta_cache[fn] = row
                                desc = (row.get("description") or "").strip()
                                topics = [str(t) for t in (row.get("topics") or [])]
                                hay = f"{fn} {desc} {' '.join(topics)} {hit.get('title') or ''}".lower()
                                lang = (row.get("language") or "").lower()
                                if lang != "lean" and not any(k in hay for k in ("lean", "mathlib", "formally verified")):
                                    continue
                                targets[fn] = {
                                    "full_name": fn,
                                    "tier": tier,
                                    "proof_assistant": assistant,
                                    "default_domain": infer_repo_default_domain(fn, desc, topics),
                                    "notes": f"Auto-discovered via Hacker News ({hit.get('points', 0)} pts).",
                                    "auto_discovered": True,
                                    "discovery_source": "hacker_news",
                                }
                                added_here += 1
            except Exception as exc:
                print(f"[gigalean] discovery rule {rtype!r} warning: {exc}", file=sys.stderr)

    if palomar_meta_all:
        for fn, cfg in targets.items():
            pmeta = palomar_meta_all.get(fn.lower())
            if pmeta:
                cfg.update(pmeta)

    ordered_cfgs = list(targets.values())
    if only:
        ordered_cfgs = [c for c in ordered_cfgs if c["full_name"] in only]

    # Fetch missing full GitHub metadata (e.g. upstream size) concurrently (GitHub slugs only).
    missing = [
        c["full_name"]
        for c in ordered_cfgs
        if ":" not in c["full_name"]
        and not c.get("git_url")
        and (c["full_name"] not in gh_meta_cache or "size" not in gh_meta_cache[c["full_name"]])
    ]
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
    rules = REVIEWED_DOMAINS.get(full_name, {})
    if "" in rules:
        repo_cfg = {**repo_cfg, "default_domain": rules[""]}
    default_branch = (gh_meta or {}).get("default_branch") or (prev_repo or {}).get("default_branch") or "main"
    upstream_size_kb = int((gh_meta or {}).get("size", (prev_repo or {}).get("upstream_size_kb", 0)))
    stars = int((gh_meta or {}).get("stargazers_count", (prev_repo or {}).get("stars", 0)))
    open_issues = int((gh_meta or {}).get("open_issues_count", (prev_repo or {}).get("open_issues", 0)))
    pushed_at = (gh_meta or {}).get("pushed_at") or (prev_repo or {}).get("pushed_at")
    license_id = ((gh_meta or {}).get("license") or {}).get("spdx_id") or (prev_repo or {}).get("license") or "Unknown"
    description = ((gh_meta or {}).get("description") or (prev_repo or {}).get("description") or "").strip()
    homepage = ((gh_meta or {}).get("homepage") or (prev_repo or {}).get("homepage") or "").strip()
    html_url = repo_cfg.get("html_url") or (gh_meta or {}).get("html_url") or f"https://github.com/{full_name}"
    git_url = repo_cfg.get("git_url") or (prev_repo or {}).get("git_url")
    is_external_forge = bool(git_url) or (":" in full_name)
    remote_git_url = git_url or f"https://github.com/{full_name}.git"
    trust_level = derive_trust_level(repo_cfg)
    discovery_source = str(
        repo_cfg.get("discovery_source")
        or ("curated" if not repo_cfg.get("auto_discovered", False) else "auto_discover")
    )
    palomar_fields: dict[str, Any] = {}
    if repo_cfg.get("palomar_verified") or (prev_repo or {}).get("palomar_verified"):
        palomar_fields["palomar_verified"] = True
        for k in _PALOMAR_META_KEYS[1:]:
            val = repo_cfg.get(k)
            if val is None and prev_repo:
                val = prev_repo.get(k)
            if val is not None:
                palomar_fields[k] = val

    scan_strategy = str(repo_cfg.get("scan_strategy") or "git")
    was_truncated = False
    lean_blobs: dict[str, str] = {}

    try:
        head_sha = repo_cfg.get("pinned_sha") or resolve_remote_head_sha(
            full_name,
            default_branch,
            prefer_api=(scan_strategy == "github_trees" and not is_external_forge),
            git_url=remote_git_url if is_external_forge else None,
        )
        if not head_sha:
            raise RuntimeError(f"HEAD SHA resolution failed for {full_name} ({default_branch})")

        prev_shards = (prev_repo or {}).get("shard_files", [])
        shards_exist = bool(prev_shards) and all((repo_root / s).exists() for s in prev_shards)

        classification_changed = bool(
            prev_repo and (
                prev_repo.get("default_domain") != repo_cfg["default_domain"]
                or prev_repo.get("reviewed_domains", {}) != rules
            )
        )

        merged_paper_ids: list[str] = []
        for src_p in (
            *([repo_cfg.get("paper_id")] if repo_cfg.get("paper_id") else []),
            *(repo_cfg.get("paper_ids") or []),
            *((prev_repo or {}).get("paper_ids") or []),
        ):
            sp = str(src_p or "").strip()
            if sp and sp not in merged_paper_ids:
                merged_paper_ids.append(sp)
        for extracted_p in extract_repo_paper_ids(
            {
                **repo_cfg,
                "description": description,
                "homepage": homepage,
                "notes": repo_cfg.get("notes") or (prev_repo or {}).get("notes", ""),
                "paper_ids": merged_paper_ids,
            }
        ):
            if extracted_p not in merged_paper_ids:
                merged_paper_ids.append(extracted_p)

        # Case 1: Clean SHA cache hit when metadata and classification inputs are unchanged.
        if (
            prev_repo
            and prev_repo.get("head_sha") == head_sha
            and prev_repo.get("tier") == repo_cfg["tier"]
            and prev_repo.get("trust_level", trust_level) == trust_level
            and shards_exist
            and not force
            and not reclassify
            and not classification_changed
        ):
            rec = dict(prev_repo)
            rec.update(
                {
                    "stars": stars,
                    "open_issues": open_issues,
                    "pushed_at": pushed_at,
                    "upstream_size_kb": upstream_size_kb,
                    "license": license_id,
                    "description": description or rec.get("description", ""),
                    **({"homepage": homepage} if homepage else {}),
                    **({"paper_ids": merged_paper_ids} if merged_paper_ids else {}),
                    "notes": repo_cfg.get("notes") or rec.get("notes", ""),
                    "trust_level": trust_level,
                    "discovery_source": discovery_source,
                    "has_lean_toolchain": bool(rec.get("has_lean_toolchain", bool(rec.get("lean_toolchain")))),
                    "has_lakefile": bool(rec.get("has_lakefile", False)),
                    "has_lake_manifest": bool(rec.get("has_lake_manifest", False)),
                    "has_formalization_yaml": bool(rec.get("has_formalization_yaml", False)),
                    "has_diffo_config": bool(rec.get("has_diffo_config", False)),
                    "sync_status": "cached_sha_hit",
                    "truncated": bool(prev_repo.get("truncated")),
                    **palomar_fields,
                }
            )
            return rec, "cached_sha_hit"

        # Case 2: SHA unchanged, reclassify existing paths from shards without re-cloning.
        if (
            prev_repo
            and prev_repo.get("head_sha") == head_sha
            and shards_exist
            and (reclassify or classification_changed)
            and not force
        ):
            was_truncated = bool(prev_repo.get("truncated"))
            formal_paths = read_shard_paths(repo_root, prev_shards)
            total_repo_files = int(prev_repo.get("total_repo_files", len(formal_paths)))
            lean_toolchain = prev_repo.get("lean_toolchain")
            lean_toolchains = list(prev_repo.get("lean_toolchains") or [])
            has_lean_toolchain = bool(prev_repo.get("has_lean_toolchain", bool(lean_toolchain)))
            has_lakefile = bool(prev_repo.get("has_lakefile", False))
            has_lake_manifest = bool(prev_repo.get("has_lake_manifest", False))
            lake_project_count = int(prev_repo.get("lake_project_count") or 0)
            lake_project_roots = list(prev_repo.get("lake_project_roots") or [])
            has_formalization_yaml = bool(prev_repo.get("has_formalization_yaml", False))
            has_diffo_config = bool(prev_repo.get("has_diffo_config", False))
            manifest_paper_dirs = list(prev_repo.get("manifest_paper_dirs") or [])
            manifest_papers = dict(prev_repo.get("manifest_papers") or {})
            if has_formalization_yaml and not manifest_papers and not is_external_forge:
                mpaths = [f"{d}/formalization.yaml" for d in manifest_paper_dirs] or ["formalization.yaml"]
                manifest_papers = _fetch_manifest_papers(full_name, head_sha, mpaths)
            status = "reclassified"
        else:
            # Case 3: GitHub Trees API (explicit strategy) or blobless partial clone with Git Trees fallback.
            if scan_strategy == "github_trees" and not is_external_forge:
                all_paths, was_truncated = list_repo_paths_via_github_trees(full_name, head_sha, lean_blobs=lean_blobs)
                status = "api_trees_fresh"
            else:
                try:
                    with tempfile.TemporaryDirectory(prefix="gigalean_") as tmpdir:
                        commands = (
                            ["init", "--bare", "--quiet"],
                            ["fetch", "--quiet", "--no-tags", "--depth=1", "--filter=blob:none",
                             remote_git_url, head_sha],
                            ["ls-tree", "-rz", head_sha],
                        )
                        for command in commands:
                            result = subprocess.run(
                                ["git", "-C", tmpdir, *command], capture_output=True, timeout=240,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"},
                            )
                            if result.returncode:
                                raise RuntimeError(result.stderr.decode(errors="replace")[:160])
                        all_paths, lean_blobs = parse_git_tree(result.stdout)
                    status = "cloned_fresh"
                except (subprocess.TimeoutExpired, RuntimeError):
                    if is_external_forge:
                        raise
                    all_paths, was_truncated = list_repo_paths_via_github_trees(full_name, head_sha, lean_blobs=lean_blobs)
                    status = "api_trees_fallback"

            total_repo_files = len(all_paths)
            formal_paths = [p for p in all_paths if p.endswith(exts)]
            lake_meta = discover_tree_lake_metadata(
                all_paths,
                None if is_external_forge else (lambda p: fetch_raw_text(full_name, head_sha, p)),
            )
            has_lean_toolchain = bool(lake_meta["has_lean_toolchain"])
            has_lakefile = bool(lake_meta["has_lakefile"])
            has_lake_manifest = bool(lake_meta["has_lake_manifest"])
            lean_toolchain = lake_meta["lean_toolchain"]
            lean_toolchains = list(lake_meta["lean_toolchains"])
            lake_project_count = int(lake_meta["lake_project_count"])
            lake_project_roots = list(lake_meta["lake_project_roots"])
            has_formalization_yaml = any(p == "formalization.yaml" or p.endswith("/formalization.yaml") for p in all_paths)
            manifest_paths = sorted(
                p
                for p in all_paths
                if (p == "formalization.yaml" or p.endswith("/formalization.yaml"))
                and not any(seg.startswith(".") for seg in p.split("/"))
            )
            manifest_paper_dirs = sorted(
                {
                    p.rsplit("/formalization.yaml", 1)[0]
                    for p in manifest_paths
                    if p.endswith("/formalization.yaml")
                }
            )
            manifest_papers = (
                _fetch_manifest_papers(full_name, head_sha, manifest_paths)
                if (manifest_paths and not is_external_forge)
                else {}
            )
            has_diffo_config = any(p == "diffo.toml" or p.endswith("/diffo.toml") for p in all_paths)

        classify_cfg = {
            **repo_cfg,
            "description": description,
            "homepage": homepage,
            **({"manifest_paper_dirs": manifest_paper_dirs} if manifest_paper_dirs else {}),
        }
        pending = repo_cfg.get("auto_discovered") and not prev_repo
        if pending:
            shard_info = {"formal_files": len(formal_paths), "domain_counts": {}, "_pending": (classify_cfg, formal_paths)}
        else:
            shard_info = write_repo_shards(repo_root, classify_cfg, formal_paths)
        if not was_truncated and lean_blobs and len(lean_blobs) == len(formal_paths) and repo_cfg["proof_assistant"] == "lean4":
            shard_info["_fingerprint"] = Fingerprint.from_tree(head_sha, lean_blobs)
        primary_domain = (
            max(shard_info["domain_counts"].items(), key=lambda kv: (kv[1], kv[0]))[0]
            if shard_info["domain_counts"]
            else repo_cfg["default_domain"]
        )
        rec = {
            "full_name": full_name,
            "html_url": html_url,
            **({"git_url": git_url} if git_url else {}),
            "tier": repo_cfg["tier"],
            "trust_level": trust_level,
            "discovery_source": discovery_source,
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
            **({"homepage": homepage} if homepage else {}),
            **({"paper_ids": merged_paper_ids} if merged_paper_ids else {}),
            "lean_toolchain": lean_toolchain,
            **({"lean_toolchains": lean_toolchains} if lean_toolchains else {}),
            "has_lean_toolchain": has_lean_toolchain,
            "has_lakefile": has_lakefile,
            **({"has_lake_manifest": True} if has_lake_manifest else {}),
            **({"lake_project_count": lake_project_count} if lake_project_count else {}),
            **({"lake_project_roots": lake_project_roots} if lake_project_roots else {}),
            "has_formalization_yaml": has_formalization_yaml,
            **({"manifest_paper_dirs": manifest_paper_dirs} if manifest_paper_dirs else {}),
            **({"manifest_papers": manifest_papers} if manifest_papers else {}),
            "has_diffo_config": has_diffo_config,
            "upstream_size_kb": upstream_size_kb,
            "total_repo_files": total_repo_files,
            "truncated": was_truncated,
            "sync_status": status,
            **palomar_fields,
            **shard_info,
        }
        return rec, status

    except Exception as exc:
        if prev_repo:
            rec = dict(prev_repo)
            rec.setdefault("trust_level", trust_level)
            rec.setdefault("discovery_source", discovery_source)
            rec.update(palomar_fields)
            rec["sync_status"] = f"cached_on_error: {str(exc)[:100]}"
            return rec, "cached_on_error"
        return {
            "full_name": full_name,
            "html_url": html_url,
            "tier": repo_cfg["tier"],
            "trust_level": trust_level,
            "discovery_source": discovery_source,
            "proof_assistant": repo_cfg["proof_assistant"],
            "default_domain": repo_cfg["default_domain"],
            "primary_domain": repo_cfg["default_domain"],
            "notes": repo_cfg.get("notes", ""),
            "auto_discovered": bool(repo_cfg.get("auto_discovered", False)),
            "default_branch": default_branch,
            "head_sha": None,
            "pushed_at": pushed_at,
            "stars": stars,
            "open_issues": open_issues,
            "license": license_id,
            "description": description,
            "lean_toolchain": None,
            "has_lean_toolchain": False,
            "has_lakefile": False,
            "has_formalization_yaml": False,
            "has_diffo_config": False,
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


def parse_git_tree(raw: bytes) -> tuple[list[str], dict[str, str]]:
    """Read ls-tree -rz. NUL separators preserve Unicode paths and literal whitespace."""
    paths = []
    lean_blobs = {}
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        header, path_bytes = entry.split(b"\t", 1)
        mode, kind, oid = header.split()
        if kind != b"blob" or mode == b"120000":
            continue
        path = path_bytes.decode("utf-8")
        paths.append(path)
        if path.endswith(".lean"):
            lean_blobs[path] = oid.decode("ascii")
    return paths, lean_blobs


def _sample_repo_paths(repo_root: Path, rec: dict[str, Any], limit: int = 8) -> set[str]:
    """Return a small sample of indexed file paths for exact-tree confirmation on head_sha collisions."""
    pending = rec.get("_pending")
    if pending and len(pending) >= 2 and isinstance(pending[1], list):
        out: set[str] = set()
        for item in pending[1][:limit]:
            if isinstance(item, str) and item:
                out.add(item)
            elif isinstance(item, dict):
                p = item.get("p") or item.get("path")
                if p:
                    out.add(str(p))
        if out:
            return out
    for rel in rec.get("shard_files") or []:
        sp = repo_root / rel
        if not sp.is_file():
            continue
        out = set()
        try:
            with gzip.open(sp, "rt", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    obj = json.loads(line)
                    p = obj.get("p") or obj.get("path")
                    if p:
                        out.add(str(p))
                        if len(out) >= limit:
                            break
        except Exception:
            continue
        if out:
            return out
    return set()


def _dedupe_by_head_sha(
    repo_root: Path,
    records: list[dict[str, Any]],
    status_counts: dict[str, int],
) -> list[dict[str, Any]]:
    """Collapse exact head_sha duplicates (e.g. GitHub org transfers/renames), keeping one canonical repo."""
    groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    passthrough: list[dict[str, Any]] = []
    for rec in records:
        sha = str(rec.get("head_sha") or "").strip().lower()
        files = int(rec.get("formal_files", 0))
        if not sha or files <= 0:
            passthrough.append(rec)
            continue
        groups.setdefault((sha, files), []).append(rec)

    has_collisions = any(len(b) > 1 for b in groups.values())
    fingerprints = ContentIndex.load(repo_root) if has_collisions else {}

    kept: list[dict[str, Any]] = list(passthrough)
    for (_sha, _files), bucket in groups.items():
        if len(bucket) == 1:
            kept.append(bucket[0])
            continue
        # Prefer curated over auto-discovered, then higher stars, then stable name.
        bucket.sort(
            key=lambda r: (
                0 if not r.get("auto_discovered") else 1,
                -int(r.get("stars") or 0),
                str(r.get("full_name") or "").lower(),
            )
        )
        accepted: list[tuple[dict[str, Any], set[str], str | None]] = []
        for cand in bucket:
            cand_paths = _sample_repo_paths(repo_root, cand)
            cand_fp = fingerprints.get(cand["full_name"])
            cand_digest = cand_fp.digest if cand_fp and cand_fp.digest else None
            dup_of = None
            for win, win_paths, win_digest in accepted:
                if cand_digest is not None and win_digest is not None:
                    if cand_digest == win_digest:
                        dup_of = win
                        break
                elif (not cand_paths and not win_paths) or (cand_paths and win_paths and cand_paths & win_paths):
                    dup_of = win
                    break
            if dup_of is None:
                accepted.append((cand, cand_paths, cand_digest))
                kept.append(cand)
            else:
                winner_shards = set(dup_of.get("shard_files") or [])
                for rel in cand.get("shard_files") or []:
                    if rel not in winner_shards:
                        sp = repo_root / rel
                        if sp.exists():
                            sp.unlink()
                status_counts["filtered_duplicate_sha"] = status_counts.get("filtered_duplicate_sha", 0) + 1
    return kept


def _screen_incoming(root: Path, registry: dict, records: list[dict], previous: set[str],
                     counts: dict, screen_history: list[dict]) -> list[dict]:
    rule = next((r for r in registry.get("auto_discover", []) if r["type"] == "active_lean"), {})
    fingerprints = ContentIndex.load(root)
    for row in records:
        if fp := row.pop("_fingerprint", None):
            fingerprints[row["full_name"]] = fp
    kept, index, decisions = screen_repositories(
        records, previous, fingerprints,
        min_sources=rule.get("min_sources", 10000), max_new=rule.get("max_repos", 0),
    )
    for decision in decisions:
        if decision["status"] not in ("admitted", "retained"):
            label = "filtered_" + decision["status"]
            counts[label] = counts.get(label, 0) + 1
    report = root / "api" / "discovery_screen.json"
    known = {r["full_name"].lower() for r in records}
    since = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d")
    for row in screen_history:
        if (row["full_name"].lower() not in known and row["status"] not in {"admitted", "retained"}
                and (row["status"] == "queued" or (row.get("pushed_at") or "") >= since)):
            decisions.append(row)
    write_json(report, {"checked_at_utc": utcnow_iso(), "reference_count": len(index.entries),
                        "repositories": sorted(decisions, key=lambda r: r["full_name"])})
    index.save(root)
    return kept


def sync_all(
    repo_root: Path,
    *,
    force: bool = False,
    reclassify: bool = False,
    max_workers: int = 8,
    only: set[str] | None = None,
    skip_megatheorems: bool = False,
    skip_discovery: bool = False,
    max_new_repos: int = 0,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Run full discovery, incremental blobless scan, API aggregation, and return outputs."""
    t0 = time.monotonic()
    registry = read_json(repo_root / "config" / "registry.json")
    prev_summary = read_json(repo_root / "api" / "summary.json")
    prev_repos_doc = read_json(repo_root / "api" / "repos.json") or {}
    prev_repo_map = {r["full_name"]: r for r in prev_repos_doc.get("repositories", [])}

    screen_history = read_json(repo_root / "api" / "discovery_screen.json", {}).get("repositories", [])
    repo_cfgs, gh_meta_cache = discover_repos(
        registry,
        only=only,
        repo_root=repo_root,
        skip_discovery=skip_discovery,
        screen_history=screen_history,
    )
    if max_new_repos > 0 and not only:
        existing_cfgs = [
            c for c in repo_cfgs
            if c["full_name"] in prev_repo_map or not c.get("auto_discovered", False)
        ]
        new_cfgs = [
            c for c in repo_cfgs
            if c["full_name"] not in prev_repo_map and c.get("auto_discovered", False)
        ]
        if len(new_cfgs) > max_new_repos:
            repo_cfgs = existing_cfgs + new_cfgs[:max_new_repos]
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
            # Filter out auto-discovered repos with zero formal files (e.g. docs/empty/tooling-only repos).
            bulk = rec.get("discovery_source") == "active_lean" and rec["full_name"] not in prev_repo_map
            if rec.get("auto_discovered") and not bulk and int(rec.get("formal_files", 0)) == 0:
                for rel in rec.get("shard_files", []):
                    sp = repo_root / rel
                    if sp.exists():
                        sp.unlink()
                status_counts["filtered_empty"] = status_counts.get("filtered_empty", 0) + 1
                continue
            scanned_records.append(rec)
            status_counts[st] = status_counts.get(st, 0) + 1

    all_records = scanned_records + preserved_repos
    diffo_audits_doc = read_json(repo_root / "api" / "diffo_audits.json", {}) or {}
    if isinstance(diffo_audits_doc, dict) and diffo_audits_doc.get("audits"):
        for rec in all_records:
            dfields = _diffo_fields_for_repo(str(rec.get("full_name") or ""), diffo_audits_doc)
            if dfields:
                rec.update(dfields)
    integrity_doc = read_json(repo_root / "api" / "integrity_audit.json", {}) or {}
    if isinstance(integrity_doc, dict) and integrity_doc.get("repos"):
        for rec in all_records:
            ifields = integrity_fields_for_repo(str(rec.get("full_name") or ""), integrity_doc)
            if ifields:
                rec.update(ifields)
    if not only and not skip_discovery:
        all_records = _screen_incoming(repo_root, registry, all_records, set(prev_repo_map),
                                       status_counts, screen_history)
    if not only:
        all_records = _dedupe_by_head_sha(repo_root, all_records, status_counts)
    for rec in all_records:
        rec.pop("_fingerprint", None)
        pending = rec.pop("_pending", None)
        if pending:
            rec.update(write_repo_shards(repo_root, *pending))
            domains = rec["domain_counts"]
            if domains:
                rec["primary_domain"] = max(domains, key=lambda d: (domains[d], d))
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
