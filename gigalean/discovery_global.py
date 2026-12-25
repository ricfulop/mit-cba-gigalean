"""Global Lean 4 repository discovery engines (Track B Phases 1–3).

Expands GigaLean beyond starred GitHub `language:Lean` repos to cover the full
public Lean 4 ecosystem across:
  - Phase 1: Transitive Lake dependencies (`lake-manifest.json`, `lakefile.toml`,
    `lakefile.lean`) & `.gitmodules` across already-indexed repos.
  - Phase 2: Adaptive date-sliced GitHub `language:Lean` sweeps (bypasses GitHub's
    1,000-result search cap), polyglot `lean-toolchain` / `lakefile` / `leanblueprint`
    code-search discovery, and divergent-fork detection (`mathlib4`, `physlib`, etc.).
  - Phase 3: External Git forges (GitLab.com, Codeberg.org, institutional GitLabs),
    arXiv OAI/Atom paper repository extraction, and BigQuery GH Archive SQL export.
"""

from __future__ import annotations

import concurrent.futures
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .classifier import infer_repo_default_domain
from .common import raw_github_url, read_json

_SUPPORTED_GITLAB_HOSTS = (
    "gitlab.com",
    "gitlab.inria.fr",
    "gitlab.ethz.ch",
)

_GIT_URL_RE = re.compile(
    r"(?:https?://|git@)"
    r"(?P<host>github\.com|gitlab\.com|codeberg\.org|gitlab\.inria\.fr|gitlab\.ethz\.ch)"
    r"[:/](?P<path>[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+?)(?:\.git)?(?:[#?\s\"'`,;)\]>]|$)",
    re.IGNORECASE,
)

_ARXIV_REPO_URL_RE = re.compile(
    r"https?://(?P<host>github\.com|gitlab\.com|codeberg\.org|gitlab\.inria\.fr|gitlab\.ethz\.ch)"
    r"/(?P<path>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?)",
    re.IGNORECASE,
)

_GITHUB_RESERVED_OWNERS = frozenset(
    {"topics", "search", "explore", "settings", "orgs", "users", "marketplace", "features", "sponsors", "about"}
)


def parse_git_repo_url(raw_url: str) -> dict[str, str] | None:
    """Normalize a GitHub/GitLab/Codeberg repository URL into canonical GigaLean identifiers.

    GitHub repositories keep standard `owner/repo` full names; non-GitHub forges use
    `host:owner/repo` with explicit `git_url` and `html_url`.
    """
    if not raw_url:
        return None
    m = _GIT_URL_RE.search(raw_url.strip())
    if not m:
        return None
    host = m.group("host").lower()
    path = m.group("path").strip("/").rstrip(".,;:!?)]}").removesuffix(".git")
    parts = [p.rstrip(".,;:!?)]}") for p in path.split("/") if p.rstrip(".,;:!?)]}")]
    if len(parts) < 2:
        return None
    if host == "github.com":
        owner, repo = parts[0], parts[1]
        if owner.lower() in _GITHUB_RESERVED_OWNERS:
            return None
        if repo.lower() in {"issues", "pull", "pulls", "tree", "blob", "releases", "actions", "wiki"}:
            return None
        full_name = f"{owner}/{repo}"
        return {
            "host": host,
            "full_name": full_name,
            "html_url": f"https://github.com/{full_name}",
            "git_url": f"https://github.com/{full_name}.git",
        }
    # GitLab supports nested groups (group/subgroup/repo); Codeberg uses owner/repo.
    clean_path = "/".join(parts[:3] if "gitlab" in host else parts[:2])
    return {
        "host": host,
        "full_name": f"{host}:{clean_path}",
        "html_url": f"https://{host}/{clean_path}",
        "git_url": f"https://{host}/{clean_path}.git",
    }


def extract_git_urls_from_lake_manifest(raw_text: str) -> list[dict[str, str]]:
    """Extract normalized git dependency descriptors from `lake-manifest.json`."""
    try:
        doc = json.loads(raw_text)
    except Exception:
        return []
    pkgs = doc.get("packages") if isinstance(doc, dict) else None
    if not isinstance(pkgs, list):
        return []
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for pkg in pkgs:
        if not isinstance(pkg, dict):
            continue
        url = str(pkg.get("url") or "").strip()
        parsed = parse_git_repo_url(url)
        if not parsed:
            continue
        key = parsed["full_name"].lower()
        if key not in seen:
            seen.add(key)
            found.append(parsed)
    return found


def extract_git_urls_from_text(raw_text: str) -> list[dict[str, str]]:
    """Extract normalized GitHub/GitLab/Codeberg URLs from `lakefile.toml`, `lakefile.lean`, `.gitmodules`, or abstracts."""
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for m in _GIT_URL_RE.finditer(raw_text or ""):
        parsed = parse_git_repo_url(m.group(0))
        if not parsed:
            continue
        key = parsed["full_name"].lower()
        if key not in seen:
            seen.add(key)
            found.append(parsed)
    return found


def _http_get_text(url: str, *, timeout: float = 12.0, headers: dict[str, str] | None = None) -> str | None:
    hdrs = {"User-Agent": "MIT-CBA-GigaLean/1.2 (+https://gigalean.org)"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception:
        return None


def _http_get_json(url: str, *, timeout: float = 15.0, headers: dict[str, str] | None = None) -> Any:
    hdrs = {
        "Accept": "application/json",
        "User-Agent": "MIT-CBA-GigaLean/1.2 (+https://gigalean.org)",
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def discover_transitive_dependencies(
    repo_root: Path,
    *,
    existing_lower: set[str],
    exclude_lower: set[str],
    max_seed_repos: int = 120,
    max_discover: int = 200,
    max_workers: int = 8,
    tier: str = "community-discovered",
) -> list[dict[str, Any]]:
    """Phase 1: Walk `lake-manifest.json`, `lakefile.toml`, `lakefile.lean`, `.gitmodules` on indexed repos."""
    repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    repos = [
        r
        for r in (repos_doc.get("repositories") or [])
        if isinstance(r, dict)
        and r.get("proof_assistant") == "lean4"
        and r.get("full_name")
        and ":" not in str(r.get("full_name"))
        and r.get("head_sha")
    ]
    # Prioritize repos that have lakefiles or high formal file counts.
    repos.sort(
        key=lambda r: (
            0 if r.get("has_lakefile") else 1,
            -int(r.get("formal_files") or 0),
            str(r.get("full_name") or ""),
        )
    )
    seeds = repos[: max(1, int(max_seed_repos))] if max_seed_repos > 0 else repos

    def _inspect_one(r: dict[str, Any]) -> list[tuple[str, dict[str, str]]]:
        fn = str(r["full_name"])
        sha = str(r["head_sha"])
        out: list[tuple[str, dict[str, str]]] = []
        manifest_txt = _http_get_text(raw_github_url(fn, sha, "lake-manifest.json"), timeout=8.0)
        if manifest_txt:
            for item in extract_git_urls_from_lake_manifest(manifest_txt):
                out.append((fn, item))
        for rel in ("lakefile.toml", "lakefile.lean", ".gitmodules"):
            txt = _http_get_text(raw_github_url(fn, sha, rel), timeout=6.0)
            if txt:
                for item in extract_git_urls_from_text(txt):
                    out.append((fn, item))
        return out

    discovered: list[dict[str, Any]] = []
    seen = set(existing_lower) | set(exclude_lower)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(16, max_workers))) as ex:
        for res in ex.map(_inspect_one, seeds):
            for parent_repo, item in res:
                fn = item["full_name"]
                key = fn.lower()
                if key in seen:
                    continue
                seen.add(key)
                cfg: dict[str, Any] = {
                    "full_name": fn,
                    "tier": tier,
                    "proof_assistant": "lean4",
                    "default_domain": infer_repo_default_domain(fn, ""),
                    "notes": f"Transitive Lake/submodule dependency discovered via {parent_repo}.",
                    "auto_discovered": True,
                    "discovery_source": "transitive_lake",
                }
                if item["host"] != "github.com":
                    cfg["git_url"] = item["git_url"]
                    cfg["html_url"] = item["html_url"]
                discovered.append(cfg)
                if max_discover > 0 and len(discovered) >= max_discover:
                    return discovered
    return discovered


def generate_date_slices(
    start_date: date,
    end_date: date,
    *,
    step_days: int = 30,
) -> list[tuple[date, date]]:
    """Generate inclusive `[start, end]` date windows to keep GitHub search < 1,000 results/window."""
    slices: list[tuple[date, date]] = []
    cur = start_date
    step = max(1, int(step_days))
    while cur <= end_date:
        nxt = min(end_date, cur + timedelta(days=step - 1))
        slices.append((cur, nxt))
        cur = nxt + timedelta(days=1)
    return slices


def discover_github_date_sliced(
    gh_api_fn: Callable[[str, dict[str, str] | None], Any],
    *,
    base_query: str = "language:Lean fork:false",
    start_date: date | None = None,
    end_date: date | None = None,
    step_days: int = 60,
    min_stars: int = 0,
    allow_archived: bool = True,
    max_repos: int = 500,
    existing_lower: set[str] | None = None,
    exclude_lower: set[str] | None = None,
    tier: str = "community-discovered",
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Phase 2: Adaptive binary-subdivided date-sliced GitHub search bypassing the 1,000-result cap."""
    s_date = start_date or date(2021, 1, 1)
    e_date = end_date or datetime.now(timezone.utc).date()
    seen = set(existing_lower or set()) | set(exclude_lower or set())
    queue = generate_date_slices(s_date, e_date, step_days=step_days)

    cfgs: list[dict[str, Any]] = []
    meta_cache: dict[str, dict[str, Any]] = {}
    star_clause = f" stars:>={min_stars}" if min_stars > 0 else ""
    arch_clause = "" if allow_archived else " archived:false"

    while queue:
        if max_repos > 0 and len(cfgs) >= max_repos:
            break
        w_start, w_end = queue.pop(0)
        q = f"{base_query}{star_clause}{arch_clause} created:{w_start.isoformat()}..{w_end.isoformat()}"
        try:
            page1 = gh_api_fn(
                "search/repositories",
                {"q": q, "sort": "stars", "order": "desc", "per_page": "100", "page": "1"},
            )
        except Exception as exc:
            print(f"[gigalean] date-sliced search warning ({q}): {exc}", file=sys.stderr)
            continue

        total_count = int(page1.get("total_count") or 0)
        span_days = (w_end - w_start).days
        if total_count > 950 and span_days >= 1:
            mid = w_start + timedelta(days=span_days // 2)
            queue.insert(0, (mid + timedelta(days=1), w_end))
            queue.insert(0, (w_start, mid))
            continue

        pages_needed = min(10, (total_count + 99) // 100) if total_count > 0 else 1
        page_docs = [page1]
        for page_num in range(2, pages_needed + 1):
            if max_repos > 0 and len(cfgs) >= max_repos:
                break
            try:
                time.sleep(0.35)
                page_docs.append(
                    gh_api_fn(
                        "search/repositories",
                        {"q": q, "sort": "stars", "order": "desc", "per_page": "100", "page": str(page_num)},
                    )
                )
            except Exception as exc:
                print(f"[gigalean] date-sliced page {page_num} warning: {exc}", file=sys.stderr)
                break

        for doc in page_docs:
            for row in doc.get("items") or []:
                fn = str(row.get("full_name") or "").strip()
                if not fn or "/" not in fn:
                    continue
                if row.get("fork") or row.get("private") or (not allow_archived and row.get("archived")):
                    continue
                key = fn.lower()
                meta_cache[fn] = row
                if key in seen:
                    continue
                seen.add(key)
                desc = (row.get("description") or "").strip()
                topics = [str(t) for t in (row.get("topics") or [])]
                cfgs.append(
                    {
                        "full_name": fn,
                        "tier": tier,
                        "proof_assistant": "lean4",
                        "default_domain": infer_repo_default_domain(fn, desc, topics),
                        "notes": "Auto-discovered via date-sliced GitHub Lean 4 ecosystem sweep.",
                        "auto_discovered": True,
                        "discovery_source": "github_date_slice",
                    }
                )
                if max_repos > 0 and len(cfgs) >= max_repos:
                    break
    return cfgs, meta_cache


def discover_polyglot_lean(
    gh_api_fn: Callable[[str, dict[str, str] | None], Any],
    *,
    queries: list[str] | None = None,
    max_pages_per_query: int = 2,
    max_repos: int = 120,
    existing_lower: set[str] | None = None,
    exclude_lower: set[str] | None = None,
    tier: str = "community-discovered",
) -> list[dict[str, Any]]:
    """Phase 2: GitHub Code Search for `lean-toolchain` / `lakefile.toml` / `leanblueprint` (catches polyglot repos)."""
    code_queries = queries or [
        "filename:lean-toolchain leanprover/lean4",
        "filename:lakefile.toml mathlib",
        "filename:lakefile.lean mathlib",
        "filename:blueprint.tex leanblueprint",
    ]
    seen = set(existing_lower or set()) | set(exclude_lower or set())
    discovered: list[dict[str, Any]] = []

    for cq in code_queries:
        if max_repos > 0 and len(discovered) >= max_repos:
            break
        for page in range(1, max(1, int(max_pages_per_query)) + 1):
            if max_repos > 0 and len(discovered) >= max_repos:
                break
            try:
                res = gh_api_fn(
                    "search/code",
                    {"q": cq, "per_page": "100", "page": str(page)},
                )
            except Exception as exc:
                print(f"[gigalean] polyglot code search warning ({cq!r} p{page}): {exc}", file=sys.stderr)
                break
            items = res.get("items") or []
            if not items:
                break
            for item in items:
                repo_obj = item.get("repository") or {}
                fn = str(repo_obj.get("full_name") or "").strip()
                if not fn or "/" not in fn or repo_obj.get("fork") or repo_obj.get("private"):
                    continue
                key = fn.lower()
                if key in seen:
                    continue
                seen.add(key)
                desc = (repo_obj.get("description") or "").strip()
                discovered.append(
                    {
                        "full_name": fn,
                        "tier": tier,
                        "proof_assistant": "lean4",
                        "default_domain": infer_repo_default_domain(fn, desc),
                        "notes": f"Auto-discovered polyglot Lean 4 repository ({cq}).",
                        "auto_discovered": True,
                        "discovery_source": "polyglot_lean",
                    }
                )
                if max_repos > 0 and len(discovered) >= max_repos:
                    break
            if len(items) < 100:
                break
            time.sleep(2.0)  # GitHub Code Search secondary rate-limit courtesy
    return discovered


def discover_divergent_forks(
    gh_api_fn: Callable[[str, dict[str, str] | None], Any],
    *,
    base_repos: list[str] | None = None,
    min_ahead_by: int = 20,
    max_forks_per_base: int = 20,
    max_repos: int = 40,
    existing_lower: set[str] | None = None,
    exclude_lower: set[str] | None = None,
    tier: str = "community-discovered",
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Phase 2: Discover forks of core Lean libraries that have diverged with >= `min_ahead_by` commits."""
    bases = base_repos or [
        "leanprover-community/mathlib4",
        "leanprover-community/physlib",
        "leanprover-community/batteries",
        "google-deepmind/formal-conjectures",
    ]
    seen = set(existing_lower or set()) | set(exclude_lower or set())
    cfgs: list[dict[str, Any]] = []
    meta_cache: dict[str, dict[str, Any]] = {}

    for base in bases:
        if max_repos > 0 and len(cfgs) >= max_repos:
            break
        try:
            forks = gh_api_fn(
                f"repos/{base}/forks",
                {"sort": "stargazers", "per_page": str(min(100, max_forks_per_base))},
            )
        except Exception as exc:
            print(f"[gigalean] divergent forks warning ({base}): {exc}", file=sys.stderr)
            continue
        if not isinstance(forks, list):
            continue
        base_branch = "master" if base.endswith("/mathlib4") else "main"
        for fk in forks[:max_forks_per_base]:
            if max_repos > 0 and len(cfgs) >= max_repos:
                break
            fn = str(fk.get("full_name") or "").strip()
            if not fn or "/" not in fn or fk.get("private") or fn.lower() in seen:
                continue
            fk_owner = fn.split("/")[0]
            fk_branch = str(fk.get("default_branch") or "main")
            try:
                cmp_doc = gh_api_fn(f"repos/{base}/compare/{base_branch}...{fk_owner}:{fk_branch}", None)
            except Exception:
                continue
            ahead_by = int((cmp_doc or {}).get("ahead_by") or 0)
            if ahead_by < min_ahead_by:
                continue
            seen.add(fn.lower())
            meta_cache[fn] = fk
            desc = (fk.get("description") or "").strip()
            cfgs.append(
                {
                    "full_name": fn,
                    "tier": tier,
                    "proof_assistant": "lean4",
                    "default_domain": infer_repo_default_domain(fn, desc),
                    "notes": f"Divergent fork of {base} (+{ahead_by} commits ahead).",
                    "auto_discovered": True,
                    "discovery_source": "divergent_fork",
                }
            )
    return cfgs, meta_cache


def discover_gitlab_lean(
    *,
    hosts: list[str] | None = None,
    queries: list[str] | None = None,
    max_repos: int = 80,
    existing_lower: set[str] | None = None,
    exclude_lower: set[str] | None = None,
    tier: str = "community-discovered",
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Phase 3: Discover public Lean 4 repositories on GitLab.com and institutional GitLab instances."""
    target_hosts = hosts or list(_SUPPORTED_GITLAB_HOSTS)
    search_terms = queries or ["lean4", "mathlib4", "lean-toolchain"]
    seen = set(existing_lower or set()) | set(exclude_lower or set())
    cfgs: list[dict[str, Any]] = []
    meta_cache: dict[str, dict[str, Any]] = {}

    for host in target_hosts:
        if max_repos > 0 and len(cfgs) >= max_repos:
            break
        for term in search_terms:
            if max_repos > 0 and len(cfgs) >= max_repos:
                break
            qs = urllib.parse.urlencode(
                {
                    "search": term,
                    "visibility": "public",
                    "order_by": "star_count",
                    "sort": "desc",
                    "per_page": "50",
                }
            )
            url = f"https://{host}/api/v4/projects?{qs}"
            try:
                rows = _http_get_json(url, timeout=12.0)
            except Exception as exc:
                print(f"[gigalean] gitlab ({host}) discovery warning: {exc}", file=sys.stderr)
                continue
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict) or row.get("empty_repo"):
                    continue
                path_ns = str(row.get("path_with_namespace") or "").strip("/")
                if not path_ns or "/" not in path_ns:
                    continue
                fn = f"{host}:{path_ns}"
                key = fn.lower()
                if key in seen:
                    continue
                desc = (row.get("description") or "").strip()
                topics = [str(t) for t in (row.get("topics") or row.get("tag_list") or []) if t]
                hay = f"{path_ns} {desc} {' '.join(topics)}".lower()
                if not any(tok in hay for tok in ("lean4", "lean 4", "mathlib", "lakefile", "lean-toolchain", "lean")):
                    continue
                seen.add(key)
                html_url = str(row.get("web_url") or f"https://{host}/{path_ns}")
                git_url = str(row.get("http_url_to_repo") or f"https://{host}/{path_ns}.git")
                default_branch = str(row.get("default_branch") or "main")
                cfgs.append(
                    {
                        "full_name": fn,
                        "html_url": html_url,
                        "git_url": git_url,
                        "tier": tier,
                        "proof_assistant": "lean4",
                        "default_domain": infer_repo_default_domain(path_ns, desc, topics),
                        "notes": f"Auto-discovered Lean 4 repository on {host}.",
                        "auto_discovered": True,
                        "discovery_source": "gitlab_forge",
                    }
                )
                meta_cache[fn] = {
                    "full_name": fn,
                    "html_url": html_url,
                    "default_branch": default_branch,
                    "stargazers_count": int(row.get("star_count") or 0),
                    "description": desc,
                    "pushed_at": row.get("last_activity_at"),
                    "size": 0,
                }
                if max_repos > 0 and len(cfgs) >= max_repos:
                    break
    return cfgs, meta_cache


def discover_codeberg_lean(
    *,
    queries: list[str] | None = None,
    max_repos: int = 60,
    existing_lower: set[str] | None = None,
    exclude_lower: set[str] | None = None,
    tier: str = "community-discovered",
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Phase 3: Discover public Lean 4 repositories on Codeberg.org (Forgejo/Gitea API)."""
    search_terms = queries or ["lean4", "mathlib", "lean"]
    seen = set(existing_lower or set()) | set(exclude_lower or set())
    cfgs: list[dict[str, Any]] = []
    meta_cache: dict[str, dict[str, Any]] = {}

    for term in search_terms:
        if max_repos > 0 and len(cfgs) >= max_repos:
            break
        qs = urllib.parse.urlencode({"q": term, "limit": "50", "sort": "stars", "order": "desc"})
        url = f"https://codeberg.org/api/v1/repos/search?{qs}"
        try:
            doc = _http_get_json(url, timeout=12.0)
        except Exception as exc:
            print(f"[gigalean] codeberg discovery warning ({term}): {exc}", file=sys.stderr)
            continue
        rows = doc.get("data") if isinstance(doc, dict) else []
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict) or row.get("fork") or row.get("empty") or row.get("private"):
                continue
            raw_fn = str(row.get("full_name") or "").strip("/")
            if not raw_fn or "/" not in raw_fn:
                continue
            lang = str(row.get("language") or "").lower()
            desc = (row.get("description") or "").strip()
            hay = f"{raw_fn} {desc}".lower()
            if lang != "lean" and not any(tok in hay for tok in ("lean4", "lean 4", "mathlib")):
                continue
            fn = f"codeberg.org:{raw_fn}"
            key = fn.lower()
            if key in seen:
                continue
            seen.add(key)
            html_url = str(row.get("html_url") or f"https://codeberg.org/{raw_fn}")
            git_url = str(row.get("clone_url") or f"https://codeberg.org/{raw_fn}.git")
            cfgs.append(
                {
                    "full_name": fn,
                    "html_url": html_url,
                    "git_url": git_url,
                    "tier": tier,
                    "proof_assistant": "lean4",
                    "default_domain": infer_repo_default_domain(raw_fn, desc),
                    "notes": "Auto-discovered Lean 4 repository on Codeberg.",
                    "auto_discovered": True,
                    "discovery_source": "codeberg_forge",
                }
            )
            meta_cache[fn] = {
                "full_name": fn,
                "html_url": html_url,
                "default_branch": str(row.get("default_branch") or "main"),
                "stargazers_count": int(row.get("stars_count") or 0),
                "description": desc,
                "pushed_at": row.get("updated_at"),
                "size": int(row.get("size") or 0),
            }
            if max_repos > 0 and len(cfgs) >= max_repos:
                break
    return cfgs, meta_cache


def parse_arxiv_atom_entries(xml_text: str) -> list[dict[str, Any]]:
    """Parse arXiv Atom feed XML and extract entries containing GitHub/GitLab/Codeberg links."""
    out: list[dict[str, Any]] = []
    if not xml_text:
        return out
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out
    ns = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    for entry in root.findall("a:entry", ns):
        arxiv_url = (entry.findtext("a:id", default="", namespaces=ns) or "").strip()
        m_id = re.search(r"(\d{4}\.\d{4,5})", arxiv_url)
        arxiv_id = f"arXiv:{m_id.group(1)}" if m_id else arxiv_url
        title = " ".join((entry.findtext("a:title", default="", namespaces=ns) or "").split())
        summary = " ".join((entry.findtext("a:summary", default="", namespaces=ns) or "").split())
        comment = " ".join((entry.findtext("arxiv:comment", default="", namespaces=ns) or "").split())
        combined = f"{title}\n{summary}\n{comment}"
        repos: list[dict[str, str]] = []
        seen_r: set[str] = set()
        for m in _ARXIV_REPO_URL_RE.finditer(combined):
            parsed = parse_git_repo_url(m.group(0))
            if parsed and parsed["full_name"].lower() not in seen_r:
                seen_r.add(parsed["full_name"].lower())
                repos.append(parsed)
        if repos:
            out.append(
                {
                    "paper_id": arxiv_id,
                    "title": title,
                    "summary": summary[:400],
                    "repos": repos,
                }
            )
    return out


def discover_arxiv_lean(
    *,
    max_results: int = 100,
    max_repos: int = 60,
    existing_lower: set[str] | None = None,
    exclude_lower: set[str] | None = None,
    tier: str = "formalized-papers",
    paper_links_out: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    """Phase 3: Extract Lean 4 formalization repositories linked directly in arXiv papers.

    When `paper_links_out` is provided, populates `{full_name_lower: [paper_id, ...]}` for
    ALL matched repositories (including already-indexed repos) so `sync.py` can attach newly
    discovered arXiv links to existing catalog entries as well.
    """
    search_query = '(all:"Lean 4" OR all:"Mathlib4" OR all:"mathlib") AND (all:"github.com" OR all:"gitlab.com" OR all:"codeberg.org")'
    qs = urllib.parse.urlencode(
        {
            "search_query": search_query,
            "start": "0",
            "max_results": str(max(10, min(200, int(max_results)))),
            "sortBy": "submittedDate",
            "sortOrder": "descending",
        }
    )
    xml_text = _http_get_text(f"https://export.arxiv.org/api/query?{qs}", timeout=20.0)
    if not xml_text:
        return []
    entries = parse_arxiv_atom_entries(xml_text)
    seen = set(existing_lower or set()) | set(exclude_lower or set())
    excluded = set(exclude_lower or set())
    cfgs: list[dict[str, Any]] = []
    for entry in entries:
        pid = str(entry.get("paper_id") or "").strip()
        for repo_obj in entry["repos"]:
            fn = repo_obj["full_name"]
            key = fn.lower()
            if key in excluded:
                continue
            if paper_links_out is not None and pid:
                lst = paper_links_out.setdefault(key, [])
                if pid not in lst:
                    lst.append(pid)
            if key in seen:
                continue
            if max_repos > 0 and len(cfgs) >= max_repos:
                continue
            seen.add(key)
            cfg: dict[str, Any] = {
                "full_name": fn,
                "tier": tier,
                "proof_assistant": "lean4",
                "default_domain": infer_repo_default_domain(fn, f"{entry['title']} {entry['summary']}"),
                "notes": f"Auto-discovered from {pid} — {entry['title'][:120]}",
                "auto_discovered": True,
                "discovery_source": "arxiv_paper",
            }
            if pid:
                cfg["paper_id"] = pid
                cfg["paper_ids"] = [pid]
            if repo_obj["host"] != "github.com":
                cfg["git_url"] = repo_obj["git_url"]
                cfg["html_url"] = repo_obj["html_url"]
            cfgs.append(cfg)
    return cfgs


def generate_gharchive_bigquery_sql(start_year: int = 2021) -> str:
    """Phase 2: Return ready-to-run BigQuery SQL over `githubarchive.day.*` for zero-rate-limit Lean 4 discovery."""
    return f"""-- GigaLean Phase 2 Bulk Discovery Query (Google BigQuery public dataset: githubarchive)
-- Scans public Push/Create/Public events since {start_year}-01-01 to capture every Lean 4 repository
-- (including 0-star, archived, and polyglot repositories) without GitHub Search API rate limits.
SELECT
  repo.name AS full_name,
  COUNT(*) AS event_count,
  MIN(created_at) AS first_seen,
  MAX(created_at) AS last_seen
FROM `githubarchive.day.20*`
WHERE _TABLE_SUFFIX >= '{str(start_year)[2:]}0101'
  AND type IN ('PushEvent', 'CreateEvent', 'PublicEvent')
  AND (
    REGEXP_CONTAINS(LOWER(repo.name), r'(lean4|mathlib|formal|theorem|proof)')
    OR REGEXP_CONTAINS(payload, r'(lean-toolchain|lakefile\\.toml|lakefile\\.lean|\\.lean")')
  )
GROUP BY full_name
HAVING event_count >= 2
ORDER BY last_seen DESC;
"""
