"""Researcher profiles, proof-to-researcher attribution, connected services, OAuth, and follow graph.

Provides AlphaXiv-style `@handle` researcher profiles for MIT CBA GigaLean:
- Persistent SQLite WAL storage (`/data/gigalean_profiles.db` on Fly.io or `.cache/gigalean_profiles.db`)
- Auto-seeding from `api/profiles.json` + `api/repos.json` + `index/papers.jsonl.gz`
- Service connectors that automatically build & enrich profiles:
  * GitHub (public API + optional GitHub OAuth) -> avatar, bio, affiliation, X, website, auto-matched Lean 4 repos
  * ORCID (public API + optional ORCID OAuth) -> verified name, bio, affiliation, works
  * OpenAlex (open scholarly API) -> institution, h-index, citations, arXiv works auto-matched to formalized papers
  * alphaXiv (`https://www.alphaxiv.org/@handle`) -> OG bio/name import + profile cross-link
  * Google Scholar, X, LinkedIn, Personal/Lab Website -> verified/linked badges
- Multi-role proof attribution (`repo_owner`, `git_author`, `lean_header_author`, `paper_author`, `formalizer`, `submitter`)
- Social follow graph + personalized "Following" proof feed
"""

from __future__ import annotations

import gzip
import hashlib
import html as html_lib
import json
import os
import re
import secrets
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

from .common import read_json, utcnow_iso
from .email_sender import EmailDeliveryError, is_email_delivery_configured, send_backup_verification_email

_HANDLE_CLEAN_RE = re.compile(r"[^a-z0-9._-]+")
_HANDLE_VALID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,48}$")
_ORCID_RE = re.compile(r"\b(\d{4}-\d{4}-\d{4}-\d{3}[\dX])\b", re.I)
_ARXIV_ID_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf)/|arxiv[:\s]*)(\d{4}\.\d{4,5})", re.I)
_OPENALEX_ID_RE = re.compile(r"\b(A\d{5,})\b")
_SCHOLAR_ID_RE = re.compile(r"[?&]user=([A-Za-z0-9_-]+)")
_ALPHAXIV_HANDLE_RE = re.compile(r"alphaxiv\.org/@?([A-Za-z0-9._-]+)", re.I)
_GITHUB_LOGIN_RE = re.compile(r"(?:github\.com/)?@?([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/?$", re.I)

VALID_ROLES = frozenset(
    {"repo_owner", "git_author", "lean_header_author", "paper_author", "formalizer", "submitter"}
)
VALID_PROVIDERS = frozenset(
    {"github", "orcid", "openalex", "semanticscholar", "scholar", "alphaxiv", "x", "linkedin", "website"}
)
_S2_ID_RE = re.compile(r"(?:semanticscholar\.org/author/[^/]+/)?(\d{5,15})", re.I)
_EPRINT_ARXIV_RE = re.compile(r"\b(\d{4}\.\d{4,5})(?:v\d+)?\b")
_LEGACY_SESSIONS = frozenset({"web", "github", "orcid"})
_OWNER_SESSIONS = frozenset({"claim", "login_key", "recovered"})
_BACKUP_EMAIL_LIMIT = 5
_OAUTH_REDIRECTS = frozenset({"https://gigalean.org", "https://www.gigalean.org"})

GIGALEAN_PAPER = {
    "paper_id": "mit-cba:gigalean",
    "title": "GigaLean: Toward a Global Library of Formal Knowledge",
    "url": "https://gigalean.org/paper/gigalean_paper.pdf",
    "authors": "Ric Fulop and Neil Gershenfeld",
}


def curated_paper_metadata(paper_id: str) -> dict[str, str]:
    return GIGALEAN_PAPER if paper_id == GIGALEAN_PAPER["paper_id"] else {}


class ProfileAuthError(Exception):
    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


def _backup_address(value: Any) -> str:
    """Accept a single mailbox, preserving the local part for delivery."""
    address = value.strip(" ") if isinstance(value, str) else ""
    local, _, domain = address.partition("@")
    labels = domain.split(".")
    if (
        len(address) > 254 or not address.isascii() or not 1 <= len(local) <= 64
        or not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+", local)
        or local.startswith(".") or local.endswith(".") or ".." in local
        or len(labels) < 2 or labels[-1].isdigit()
        or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in labels)
    ):
        raise ProfileAuthError("Enter a valid email address.", 400)
    return f"{local}@{domain.lower()}"


def normalize_handle(raw: str) -> str:
    """Normalize a display name or handle into a URL-safe lowercase `@handle` slug."""
    s = str(raw or "").strip().lstrip("@").lower()
    s = re.sub(r"\s+", "-", s)
    s = _HANDLE_CLEAN_RE.sub("-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-._")
    if len(s) < 2:
        return ""
    return s[:48]


def _default_db_path(repo_root: Path) -> Path:
    env_p = os.environ.get("GIGALEAN_PROFILES_DB", "").strip()
    if env_p:
        return Path(env_p).resolve()
    data_dir = Path("/data")
    if data_dir.is_dir() and os.access(data_dir, os.W_OK):
        return data_dir / "gigalean_profiles.db"
    return (repo_root / ".cache" / "gigalean_profiles.db").resolve()


def _http_get_json(url: str, *, headers: dict[str, str] | None = None, timeout: float = 8.0) -> dict[str, Any] | None:
    hdrs = {"User-Agent": "GigaLean-Profiles/1.0 (+https://gigalean.org)", "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def _http_get_text(url: str, *, headers: dict[str, str] | None = None, timeout: float = 8.0, max_bytes: int = 128_000) -> str:
    hdrs = {"User-Agent": "Mozilla/5.0 (compatible; GigaLean/1.0; +https://gigalean.org)"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(max_bytes).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _http_post_form_json(
    url: str,
    form: dict[str, str],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> dict[str, Any] | None:
    data = urllib.parse.urlencode(form).encode("utf-8")
    hdrs = {
        "User-Agent": "GigaLean-Profiles/1.0 (+https://gigalean.org)",
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _parse_github_login(raw: str) -> str:
    val = str(raw or "").strip().rstrip("/")
    if not val:
        return ""
    m = _GITHUB_LOGIN_RE.search(val)
    return m.group(1) if m else ""


def _parse_orcid(raw: str) -> str:
    m = _ORCID_RE.search(str(raw or "").strip())
    return m.group(1).upper() if m else ""


def _parse_alphaxiv(raw: str) -> str:
    val = str(raw or "").strip().rstrip("/")
    if not val:
        return ""
    m = _ALPHAXIV_HANDLE_RE.search(val)
    if m:
        return normalize_handle(m.group(1))
    return normalize_handle(val)


def _parse_scholar_id(raw: str) -> tuple[str, str]:
    val = str(raw or "").strip()
    if not val:
        return "", ""
    m = _SCHOLAR_ID_RE.search(val)
    if m:
        uid = m.group(1)
        return uid, f"https://scholar.google.com/citations?user={uid}"
    if re.fullmatch(r"[A-Za-z0-9_-]{8,24}", val):
        return val, f"https://scholar.google.com/citations?user={val}"
    if val.startswith(("http://", "https://")):
        return val, val
    return "", ""


def _parse_openalex_id(raw: str) -> str:
    m = _OPENALEX_ID_RE.search(str(raw or "").strip())
    return m.group(1) if m else ""


def _normalize_url(raw: str, prefix: str = "https://") -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    if val.startswith(("http://", "https://")):
        return val
    return f"{prefix}{val.lstrip('/')}"


def _fetch_github_profile(login: str) -> dict[str, Any] | None:
    if not login:
        return None
    headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return _http_get_json(f"https://api.github.com/users/{urllib.parse.quote(login)}", headers=headers)


def _fetch_orcid_profile(orcid: str) -> dict[str, Any] | None:
    if not orcid:
        return None
    data = _http_get_json(
        f"https://pub.orcid.org/v3.0/{urllib.parse.quote(orcid)}",
        headers={"Accept": "application/json"},
    )
    if not data:
        return None
    person = data.get("person") or {}
    name_obj = person.get("name") or {}
    given = (name_obj.get("given-names") or {}).get("value") or ""
    family = (name_obj.get("family-name") or {}).get("value") or ""
    credit = (name_obj.get("credit-name") or {}).get("value") or ""
    display_name = (credit or f"{given} {family}").strip()
    bio = (person.get("biography") or {}).get("content") or ""

    affiliation = ""
    employments = ((data.get("activities-summary") or {}).get("employments") or {}).get("affiliation-group") or []
    for grp in employments:
        summaries = grp.get("summaries") or []
        for s in summaries:
            emp = s.get("employment-summary") or {}
            org_name = (emp.get("organization") or {}).get("name") or ""
            role_title = emp.get("role-title") or ""
            if org_name:
                affiliation = f"{role_title}, {org_name}".strip(", ") if role_title else org_name
                break
        if affiliation:
            break

    urls = []
    for row in (person.get("researcher-urls") or {}).get("researcher-url") or []:
        u = (row.get("url") or {}).get("value") or ""
        if u:
            urls.append({"name": row.get("url-name") or "", "url": u})

    return {
        "orcid": orcid,
        "display_name": display_name,
        "bio": bio,
        "affiliation": affiliation,
        "urls": urls,
    }


def _fetch_openalex_author(*, orcid: str = "", openalex_id: str = "", name: str = "") -> dict[str, Any] | None:
    url = ""
    if openalex_id:
        url = f"https://api.openalex.org/authors/{urllib.parse.quote(openalex_id)}?mailto=gigalean@cba.mit.edu"
    elif orcid:
        url = f"https://api.openalex.org/authors/https://orcid.org/{urllib.parse.quote(orcid)}?mailto=gigalean@cba.mit.edu"
    elif name and len(name.strip()) >= 4:
        q = urllib.parse.urlencode({"search": name.strip(), "per-page": "1", "mailto": "gigalean@cba.mit.edu"})
        resp = _http_get_json(f"https://api.openalex.org/authors?{q}")
        results = (resp or {}).get("results") or []
        if not results:
            return None
        author = results[0]
        return _summarize_openalex_author(author)
    if not url:
        return None
    author = _http_get_json(url)
    if not author or not author.get("id"):
        return None
    return _summarize_openalex_author(author)


def _summarize_openalex_author(author: dict[str, Any]) -> dict[str, Any]:
    oa_id = _parse_openalex_id(author.get("id") or "")
    insts = author.get("affiliations") or author.get("last_known_institutions") or []
    affiliation = ""
    if insts:
        first = insts[0]
        inst_obj = first.get("institution") if isinstance(first, dict) and "institution" in first else first
        if isinstance(inst_obj, dict):
            affiliation = str(inst_obj.get("display_name") or "")
    stats = author.get("summary_stats") or {}
    orcid_raw = str(author.get("orcid") or "")
    return {
        "openalex_id": oa_id,
        "openalex_url": f"https://openalex.org/{oa_id}" if oa_id else "",
        "display_name": str(author.get("display_name") or ""),
        "orcid": _parse_orcid(orcid_raw),
        "affiliation": affiliation,
        "works_count": int(author.get("works_count") or 0),
        "cited_by_count": int(author.get("cited_by_count") or 0),
        "h_index": int(stats.get("h_index") or 0),
    }


def _fetch_openalex_arxiv_ids(openalex_id: str, limit: int = 100) -> list[str]:
    """Fetch arXiv IDs authored by an OpenAlex author (for cross-matching GigaLean formalized papers)."""
    if not openalex_id:
        return []
    q = urllib.parse.urlencode(
        {
            "filter": f"author.id:{openalex_id}",
            "per-page": str(min(200, max(1, limit))),
            "select": "id,doi,ids,primary_location,locations",
            "mailto": "gigalean@cba.mit.edu",
        }
    )
    resp = _http_get_json(f"https://api.openalex.org/works?{q}", timeout=10.0)
    if not resp:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for work in resp.get("results") or []:
        blob_parts = [str(work.get("doi") or "")]
        ids_obj = work.get("ids") or {}
        blob_parts.extend(str(v) for v in ids_obj.values() if v)
        for loc in work.get("locations") or []:
            if isinstance(loc, dict):
                blob_parts.append(str(loc.get("landing_page_url") or ""))
                blob_parts.append(str(loc.get("pdf_url") or ""))
        for m in _ARXIV_ID_RE.finditer(" ".join(blob_parts)):
            aid = f"arXiv:{m.group(1)}"
            if aid not in seen:
                seen.add(aid)
                found.append(aid)
    return found


def _fetch_alphaxiv_og(handle: str) -> dict[str, str]:
    """Fetch public OpenGraph metadata from https://www.alphaxiv.org/@<handle>."""
    if not handle:
        return {}
    raw = _http_get_text(f"https://www.alphaxiv.org/@{urllib.parse.quote(handle)}", timeout=7.0)
    if not raw:
        return {}
    out: dict[str, str] = {}
    m_title = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', raw, re.I)
    if m_title:
        title = html_lib.unescape(m_title.group(1)).strip()
        title = re.sub(r"\s+on\s+alphaXiv\s*$", "", title, flags=re.I)
        if title and title.lower() != "alphaxiv":
            out["display_name"] = title
    m_desc = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', raw, re.I)
    if m_desc:
        desc = html_lib.unescape(m_desc.group(1)).strip()
        if desc and "interactive, discussion-oriented" not in desc.lower():
            out["bio"] = desc[:600]
    return out


def _parse_s2_author_id(raw: str) -> str:
    m = _S2_ID_RE.search(str(raw or "").strip())
    return m.group(1) if m else ""


def _parse_scholar_response(author_id: str, data: dict[str, Any], source: str) -> dict[str, Any] | None:
    """Normalize Google Scholar author JSON from either SearchAPI.io or SerpAPI."""
    if not data or not isinstance(data.get("author"), dict):
        return None
    author = data["author"]
    cited_table = (data.get("cited_by") or {}).get("table")
    cited_by_count = 0
    h_index = 0
    i10_index = 0

    def _to_int(v: Any) -> int:
        try:
            return int(str(v or "0").replace(",", "").strip())
        except Exception:
            return 0

    # Format A: SearchAPI.io -> {"headers": [...], "rows": [["Citations", "3341", ...], ["h-index", "31", ...], ...]}
    if isinstance(cited_table, dict) and isinstance(cited_table.get("rows"), list):
        for row in cited_table["rows"]:
            if not isinstance(row, list) or len(row) < 2:
                continue
            label = str(row[0] or "").strip().lower()
            val = _to_int(row[1])
            if "citation" in label:
                cited_by_count = val
            elif "h-index" in label or "h_index" in label:
                h_index = val
            elif "i10" in label:
                i10_index = val
    # Format B: SerpAPI -> [{"citations": {"all": ...}}, {"h_index": {"all": ...}}, {"i10_index": {"all": ...}}]
    elif isinstance(cited_table, list):
        for row in cited_table:
            if not isinstance(row, dict):
                continue
            if "citations" in row and isinstance(row["citations"], dict):
                cited_by_count = _to_int(row["citations"].get("all"))
            elif "h_index" in row and isinstance(row["h_index"], dict):
                h_index = _to_int(row["h_index"].get("all"))
            elif "i10_index" in row and isinstance(row["i10_index"], dict):
                i10_index = _to_int(row["i10_index"].get("all"))

    interests = [
        str(x.get("title") or "").strip()
        for x in (author.get("interests") or [])
        if isinstance(x, dict) and x.get("title")
    ][:12]

    pubs: list[dict[str, Any]] = []
    arxiv_ids: list[str] = []
    seen_ax: set[str] = set()
    for art in (data.get("articles") or [])[:100]:
        if not isinstance(art, dict):
            continue
        title = str(art.get("title") or "").strip()
        pub_str = str(art.get("publication") or "").strip()
        authors_str = str(art.get("authors") or "").strip()
        link = str(art.get("link") or "").strip()
        year = str(art.get("year") or "").strip()
        cb = art.get("cited_by")
        cites = _to_int(cb.get("total") if isinstance(cb, dict) and "total" in cb else (cb.get("value") if isinstance(cb, dict) else 0))
        aid = ""
        m_ax = _ARXIV_ID_RE.search(f"{pub_str} {link} {title}")
        if m_ax:
            aid = f"arXiv:{m_ax.group(1)}"
            if aid not in seen_ax:
                seen_ax.add(aid)
                arxiv_ids.append(aid)
        if title:
            pubs.append(
                {
                    "title": title,
                    "authors": authors_str,
                    "year": year,
                    "venue": pub_str,
                    "cited_by": cites,
                    "arxiv_id": aid,
                    "url": link,
                }
            )

    co_authors = [
        {
            "name": str(ca.get("name") or "").strip(),
            "affiliation": str(ca.get("affiliations") or "").strip(),
            "scholar_id": str(ca.get("author_id") or "").strip(),
        }
        for ca in (data.get("co_authors") or [])[:15]
        if isinstance(ca, dict) and ca.get("name")
    ]
    return {
        "source": source,
        "scholar_id": author_id,
        "display_name": str(author.get("name") or "").strip(),
        "affiliation": str(author.get("affiliations") or "").strip(),
        "avatar_url": str(author.get("thumbnail") or "").strip(),
        "website": str(author.get("website") or "").strip(),
        "interests": interests,
        "cited_by_count": cited_by_count,
        "h_index": h_index,
        "i10_index": i10_index,
        "works_count": len(pubs),
        "publications": pubs,
        "arxiv_ids": arxiv_ids,
        "co_authors": co_authors,
    }


def _fetch_serpapi_scholar_author(author_id: str) -> dict[str, Any] | None:
    """Fetch a Google Scholar author profile via SearchAPI.io or SerpAPI."""
    if not author_id:
        return None
    searchapi_key = os.environ.get("SEARCHAPI_API_KEY", "").strip()
    serpapi_key = os.environ.get("SERPAPI_API_KEY", "").strip()
    if not searchapi_key and not serpapi_key:
        return None

    attempts: list[tuple[str, str, str]] = []
    if searchapi_key:
        attempts.append(("searchapi", "https://www.searchapi.io/api/v1/search", searchapi_key))
    if serpapi_key:
        is_hex64 = len(serpapi_key) == 64 and all(c in "0123456789abcdefABCDEF" for c in serpapi_key)
        if is_hex64:
            attempts.append(("serpapi", "https://serpapi.com/search.json", serpapi_key))
            attempts.append(("searchapi", "https://www.searchapi.io/api/v1/search", serpapi_key))
        else:
            attempts.append(("searchapi", "https://www.searchapi.io/api/v1/search", serpapi_key))
            attempts.append(("serpapi", "https://serpapi.com/search.json", serpapi_key))

    for source, base_url, key in attempts:
        qs = urllib.parse.urlencode(
            {
                "engine": "google_scholar_author",
                "author_id": author_id,
                "hl": "en",
                "num": "100",
                "api_key": key,
            }
        )
        data = _http_get_json(f"{base_url}?{qs}", timeout=14.0)
        parsed = _parse_scholar_response(author_id, data or {}, source)
        if parsed:
            return parsed
    return None


def _fetch_semantic_scholar_author(
    *,
    author_id: str = "",
    name: str = "",
    affiliation: str = "",
) -> dict[str, Any] | None:
    """Query the free Semantic Scholar Graph API for author metrics & arXiv publication IDs."""
    headers: dict[str, str] = {"Accept": "application/json"}
    s2_key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "").strip()
    if s2_key:
        headers["x-api-key"] = s2_key

    fields = "authorId,name,affiliations,homepage,paperCount,citationCount,hIndex,url,papers.title,papers.year,papers.venue,papers.externalIds"
    author: dict[str, Any] | None = None

    if author_id:
        qs = urllib.parse.urlencode({"fields": fields})
        author = _http_get_json(
            f"https://api.semanticscholar.org/graph/v1/author/{urllib.parse.quote(author_id)}?{qs}",
            headers=headers,
            timeout=9.0,
        )
    elif name and len(name.strip()) >= 4:
        qs = urllib.parse.urlencode({"query": name.strip(), "fields": fields, "limit": "5"})
        resp = _http_get_json(
            f"https://api.semanticscholar.org/graph/v1/author/search?{qs}",
            headers=headers,
            timeout=9.0,
        )
        cands = (resp or {}).get("data") or []
        if cands:
            aff_low = affiliation.strip().lower()
            if aff_low:
                aff_tokens = [t for t in re.split(r"[^a-z0-9]+", aff_low) if len(t) >= 3]
                best = None
                best_score = -1
                for c in cands:
                    c_aff = " ".join(str(x) for x in (c.get("affiliations") or [])).lower()
                    overlap = sum(1 for t in aff_tokens if t in c_aff)
                    score = overlap * 1000 + int(c.get("hIndex") or 0) * 10 + int(c.get("paperCount") or 0)
                    if score > best_score:
                        best_score = score
                        best = c
                author = best
            else:
                author = max(cands, key=lambda c: (int(c.get("hIndex") or 0), int(c.get("citationCount") or 0)))

    if not author or not author.get("authorId"):
        return None

    aid_str = str(author["authorId"])
    affs = author.get("affiliations") or []
    arxiv_ids: list[str] = []
    seen_ax: set[str] = set()
    pubs: list[dict[str, Any]] = []
    for p in (author.get("papers") or [])[:100]:
        if not isinstance(p, dict):
            continue
        ext = p.get("externalIds") or {}
        ax_raw = str(ext.get("ArXiv") or "").strip()
        ax_id = ""
        if ax_raw:
            m = _EPRINT_ARXIV_RE.search(ax_raw)
            if m:
                ax_id = f"arXiv:{m.group(1)}"
                if ax_id not in seen_ax:
                    seen_ax.add(ax_id)
                    arxiv_ids.append(ax_id)
        title = str(p.get("title") or "").strip()
        if title:
            pubs.append(
                {
                    "title": title,
                    "year": str(p.get("year") or ""),
                    "venue": str(p.get("venue") or ""),
                    "arxiv_id": ax_id,
                }
            )
    return {
        "author_id": aid_str,
        "url": str(author.get("url") or f"https://www.semanticscholar.org/author/{aid_str}"),
        "display_name": str(author.get("name") or "").strip(),
        "affiliation": str(affs[0]).strip() if affs else "",
        "homepage": str(author.get("homepage") or "").strip(),
        "works_count": int(author.get("paperCount") or 0),
        "cited_by_count": int(author.get("citationCount") or 0),
        "h_index": int(author.get("hIndex") or 0),
        "arxiv_ids": arxiv_ids,
        "publications": pubs[:80],
    }


def _clean_bibtex_value(raw: str) -> str:
    s = str(raw or "").strip()
    while len(s) >= 2 and ((s[0] == "{" and s[-1] == "}") or (s[0] == '"' and s[-1] == '"')):
        s = s[1:-1].strip()
    s = re.sub(r"[{}]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def parse_bibtex_entries(bibtex_text: str) -> list[dict[str, Any]]:
    """Parse Google Scholar / standard BibTeX entries into structured publication dicts with arXiv IDs."""
    text = str(bibtex_text or "").strip()
    if not text:
        return []
    entries: list[dict[str, Any]] = []
    i = 0
    n = len(text)
    while i < n:
        at = text.find("@", i)
        if at < 0:
            break
        m_head = re.match(r"@([A-Za-z]+)\s*([{(])", text[at:])
        if not m_head:
            i = at + 1
            continue
        entry_type = m_head.group(1).lower()
        open_ch = m_head.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        pos = at + m_head.end()
        depth = 1
        start_body = pos
        while pos < n and depth > 0:
            ch = text[pos]
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
            pos += 1
        body = text[start_body : pos - 1].strip()
        i = pos
        if entry_type in ("comment", "preamble", "string") or not body:
            continue

        comma_idx = body.find(",")
        if comma_idx < 0:
            continue
        cite_key = body[:comma_idx].strip()
        fields_str = body[comma_idx + 1 :]

        # Parse key = {value} | "value" | bareword pairs respecting nested braces
        fields: dict[str, str] = {}
        fp = 0
        fn = len(fields_str)
        while fp < fn:
            while fp < fn and fields_str[fp] in " \t\r\n,":
                fp += 1
            if fp >= fn:
                break
            eq = fields_str.find("=", fp)
            if eq < 0:
                break
            key = fields_str[fp:eq].strip().lower()
            vp = eq + 1
            while vp < fn and fields_str[vp] in " \t\r\n":
                vp += 1
            if vp >= fn:
                break
            if fields_str[vp] == "{":
                bdepth = 1
                vstart = vp + 1
                vp += 1
                while vp < fn and bdepth > 0:
                    if fields_str[vp] == "{":
                        bdepth += 1
                    elif fields_str[vp] == "}":
                        bdepth -= 1
                    vp += 1
                val = fields_str[vstart : vp - 1]
            elif fields_str[vp] == '"':
                vstart = vp + 1
                vp += 1
                while vp < fn:
                    if fields_str[vp] == '"' and fields_str[vp - 1] != "\\":
                        break
                    vp += 1
                val = fields_str[vstart:vp]
                vp += 1
            else:
                vstart = vp
                while vp < fn and fields_str[vp] not in ",\r\n}":
                    vp += 1
                val = fields_str[vstart:vp]
            if key:
                fields[key] = _clean_bibtex_value(val)
            fp = vp

        title = fields.get("title", "")
        if not title:
            continue
        venue = fields.get("journal") or fields.get("booktitle") or fields.get("publisher") or ""
        year = fields.get("year", "")
        authors = fields.get("author", "")
        doi = fields.get("doi", "")
        url = fields.get("url", "")
        eprint = fields.get("eprint", "")
        archive_prefix = fields.get("archiveprefix", "").lower()

        arxiv_id = ""
        if eprint and (archive_prefix == "arxiv" or _EPRINT_ARXIV_RE.fullmatch(eprint.strip())):
            m_ep = _EPRINT_ARXIV_RE.search(eprint)
            if m_ep:
                arxiv_id = f"arXiv:{m_ep.group(1)}"
        if not arxiv_id:
            blob = f"{venue} {doi} {url} {fields.get('note', '')} {eprint}"
            m_ax = _ARXIV_ID_RE.search(blob)
            if m_ax:
                arxiv_id = f"arXiv:{m_ax.group(1)}"

        entries.append(
            {
                "cite_key": cite_key,
                "entry_type": entry_type,
                "title": title,
                "authors": authors,
                "year": year,
                "venue": venue,
                "doi": doi,
                "url": url,
                "arxiv_id": arxiv_id,
            }
        )
    return entries


class GigaLeanProfileStore:
    """SQLite-backed researcher profile, proof attribution, connected-service, and follow store."""

    def __init__(self, repo_root: Path | str, db_path: Path | str | None = None) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.db_path = Path(db_path).resolve() if db_path else _default_db_path(self.repo_root)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._repo_cache: dict[str, dict[str, Any]] | None = None
        self._paper_by_id: dict[str, list[dict[str, Any]]] | None = None
        self._init_schema()
        self._schedule_seed()

    def _schedule_seed(self) -> None:
        """Seed synchronously only when DB is empty; otherwise refresh snapshot in background so ASGI boot stays <1s."""
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT COUNT(*) AS n FROM profiles").fetchone()
                existing_count = int(row["n"]) if row else 0
        except Exception:
            existing_count = 0
        if existing_count == 0:
            self.ensure_seeded()
            return
        t = threading.Thread(target=self._safe_background_seed, name="gigalean-profile-seed", daemon=True)
        t.start()

    def _safe_background_seed(self) -> None:
        try:
            self.ensure_seeded()
        except Exception:
            pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS profiles (
                    handle TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL DEFAULT '',
                    bio TEXT NOT NULL DEFAULT '',
                    affiliation TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT '',
                    avatar_url TEXT NOT NULL DEFAULT '',
                    website_url TEXT NOT NULL DEFAULT '',
                    entity_type TEXT NOT NULL DEFAULT 'researcher',
                    claimed INTEGER NOT NULL DEFAULT 0,
                    verified_level TEXT NOT NULL DEFAULT 'unclaimed',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS connected_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_handle TEXT NOT NULL REFERENCES profiles(handle) ON DELETE CASCADE,
                    provider TEXT NOT NULL,
                    external_id TEXT NOT NULL DEFAULT '',
                    external_handle TEXT NOT NULL DEFAULT '',
                    external_url TEXT NOT NULL DEFAULT '',
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    verified INTEGER NOT NULL DEFAULT 0,
                    synced_at TEXT NOT NULL,
                    UNIQUE(profile_handle, provider)
                );
                CREATE INDEX IF NOT EXISTS idx_conn_provider_ext
                    ON connected_accounts(provider, external_handle);
                CREATE TABLE IF NOT EXISTS proof_attributions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_handle TEXT NOT NULL REFERENCES profiles(handle) ON DELETE CASCADE,
                    role TEXT NOT NULL DEFAULT 'repo_owner',
                    repo TEXT NOT NULL DEFAULT '',
                    path TEXT NOT NULL DEFAULT '',
                    paper_id TEXT NOT NULL DEFAULT '',
                    file_count INTEGER NOT NULL DEFAULT 0,
                    decl_count INTEGER NOT NULL DEFAULT 0,
                    verified INTEGER NOT NULL DEFAULT 0,
                    evidence TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    UNIQUE(profile_handle, role, repo, path, paper_id)
                );
                CREATE INDEX IF NOT EXISTS idx_attr_profile ON proof_attributions(profile_handle);
                CREATE INDEX IF NOT EXISTS idx_attr_repo ON proof_attributions(repo);
                CREATE INDEX IF NOT EXISTS idx_attr_paper ON proof_attributions(paper_id);
                CREATE TABLE IF NOT EXISTS follows (
                    follower_handle TEXT NOT NULL REFERENCES profiles(handle) ON DELETE CASCADE,
                    following_handle TEXT NOT NULL REFERENCES profiles(handle) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (follower_handle, following_handle)
                );
                CREATE INDEX IF NOT EXISTS idx_follows_following ON follows(following_handle);
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    profile_handle TEXT NOT NULL REFERENCES profiles(handle) ON DELETE CASCADE,
                    provider TEXT NOT NULL DEFAULT 'local',
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS login_keys (
                    profile_handle TEXT PRIMARY KEY REFERENCES profiles(handle) ON DELETE CASCADE,
                    key_hash TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_login_keys_hash ON login_keys(key_hash);
                CREATE TABLE IF NOT EXISTS backup_emails (
                    id TEXT PRIMARY KEY,
                    profile_handle TEXT NOT NULL REFERENCES profiles(handle) ON DELETE CASCADE,
                    email TEXT NOT NULL COLLATE NOCASE,
                    code_hash TEXT,
                    expires_at TEXT,
                    verified_at TEXT,
                    last_sent_at TEXT,
                    UNIQUE(profile_handle, email)
                );
                CREATE TABLE IF NOT EXISTS oauth_states (
                    state TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    claim_handle TEXT NOT NULL DEFAULT '',
                    redirect_url TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS seed_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scholar_cache (
                    scholar_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    fetched_at_ts REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS api_quota_usage (
                    quota_key TEXT NOT NULL,
                    day_utc TEXT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (quota_key, day_utc)
                );
                """
            )
            backup_cols = {row[1] for row in conn.execute("PRAGMA table_info(backup_emails)").fetchall()}
            if "last_sent_at" not in backup_cols:
                conn.execute("ALTER TABLE backup_emails ADD COLUMN last_sent_at TEXT")

    def _fetch_scholar_with_guard(
        self,
        conn: sqlite3.Connection,
        scholar_id: str,
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Fetch Google Scholar via paid SearchAPI/SerpAPI with 72h SQLite cache & daily global cap."""
        sid = str(scholar_id or "").strip()
        if not sid:
            return None, {"cached": False, "quota_capped": False}
        cache_hours = max(0.0, float(os.environ.get("GIGALEAN_SCHOLAR_CACHE_HOURS", "72") or "72"))
        daily_cap = max(0, int(os.environ.get("GIGALEAN_SCHOLAR_DAILY_CAP", "100") or "100"))
        now_ts = datetime.now(timezone.utc).timestamp()

        if cache_hours > 0:
            row = conn.execute(
                "SELECT payload_json, fetched_at_ts FROM scholar_cache WHERE scholar_id = ?",
                (sid,),
            ).fetchone()
            if row and (now_ts - float(row[1] or 0.0)) < cache_hours * 3600.0:
                try:
                    cached_obj = json.loads(row[0])
                    if isinstance(cached_obj, dict):
                        return cached_obj, {"cached": True, "quota_capped": False}
                except Exception:
                    pass

        # If no paid key is configured, skip quota accounting cleanly
        if not (os.environ.get("SEARCHAPI_API_KEY", "").strip() or os.environ.get("SERPAPI_API_KEY", "").strip()):
            return None, {"cached": False, "quota_capped": False}

        day_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if daily_cap > 0:
            qrow = conn.execute(
                "SELECT count FROM api_quota_usage WHERE quota_key = 'scholar_paid' AND day_utc = ?",
                (day_utc,),
            ).fetchone()
            used = int(qrow[0]) if qrow else 0
            if used >= daily_cap:
                return None, {"cached": False, "quota_capped": True, "daily_cap": daily_cap}

            conn.execute(
                """
                INSERT INTO api_quota_usage (quota_key, day_utc, count) VALUES ('scholar_paid', ?, 1)
                ON CONFLICT(quota_key, day_utc) DO UPDATE SET count = count + 1
                """,
                (day_utc,),
            )

        gs = _fetch_serpapi_scholar_author(sid)
        if gs:
            conn.execute(
                """
                INSERT INTO scholar_cache (scholar_id, payload_json, fetched_at_ts)
                VALUES (?, ?, ?)
                ON CONFLICT(scholar_id) DO UPDATE SET
                  payload_json = excluded.payload_json,
                  fetched_at_ts = excluded.fetched_at_ts
                """,
                (sid, json.dumps(gs), now_ts),
            )
        return gs, {"cached": False, "quota_capped": False}

    def _repo_map(self) -> dict[str, dict[str, Any]]:
        if self._repo_cache is None:
            doc = read_json(self.repo_root / "api" / "repos.json", {}) or {}
            self._repo_cache = {r["full_name"]: r for r in doc.get("repositories", [])}
        return self._repo_cache

    def _papers_by_id(self) -> dict[str, list[dict[str, Any]]]:
        if self._paper_by_id is None:
            out: dict[str, list[dict[str, Any]]] = {}
            p = self.repo_root / "index" / "papers.jsonl.gz"
            if p.is_file():
                try:
                    with gzip.open(p, "rt", encoding="utf-8") as fh:
                        for line in fh:
                            if not line.strip():
                                continue
                            row = json.loads(line)
                            pid = str(row.get("paper_id") or "")
                            if pid:
                                out.setdefault(pid, []).append(row)
                except Exception:
                    pass
            self._paper_by_id = out
        return self._paper_by_id

    def ensure_seeded(self) -> None:
        """Seed or incrementally sync database from `api/profiles.json` (and `api/repos.json` owners).

        Re-runs idempotent `import_snapshot` whenever `api/profiles.json` updates so newly indexed
        researchers, labs, and proof attributions appear automatically without overwriting claimed profiles.
        """
        seed_doc = read_json(self.repo_root / "api" / "profiles.json", {}) or {}
        seeded_profiles = seed_doc.get("profiles") or []
        sig = (
            f"{seed_doc.get('generated_at_utc', '')}:"
            f"{seed_doc.get('profile_count', len(seeded_profiles))}:"
            f"{seed_doc.get('attribution_count', 0)}"
        )

        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM profiles").fetchone()
            existing_count = int(row["n"]) if row else 0
            meta_row = conn.execute(
                "SELECT value FROM seed_meta WHERE key = 'profiles_snapshot_sig'"
            ).fetchone()
            stored_sig = str(meta_row["value"]) if meta_row else ""

        if seeded_profiles:
            if existing_count == 0 or stored_sig != sig:
                lock_path = self.db_path.with_suffix(".seed.lock")
                with lock_path.open("a+", encoding="utf-8") as lock_fh:
                    if fcntl is not None:
                        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
                    try:
                        with self._connect() as conn:
                            recheck = conn.execute(
                                "SELECT value FROM seed_meta WHERE key = 'profiles_snapshot_sig'"
                            ).fetchone()
                            if recheck and str(recheck["value"]) == sig:
                                return
                        self.import_snapshot(seeded_profiles)
                        with self._connect() as conn:
                            conn.execute(
                                "INSERT INTO seed_meta (key, value) VALUES ('profiles_snapshot_sig', ?) "
                                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                                (sig,),
                            )
                    finally:
                        if fcntl is not None:
                            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            return

        if existing_count > 0:
            return

        # Fallback: seed directly from api/repos.json owners if api/profiles.json doesn't exist yet
        now = utcnow_iso()
        repos = list(self._repo_map().values())
        by_owner: dict[str, list[dict[str, Any]]] = {}
        for r in repos:
            if int(r.get("formal_files") or 0) <= 0:
                continue
            owner = str(r["full_name"]).split("/")[0]
            by_owner.setdefault(owner, []).append(r)

        with self._connect() as conn:
            for owner, rlist in by_owner.items():
                handle = normalize_handle(owner)
                if not handle:
                    continue
                conn.execute(
                    """
                    INSERT OR IGNORE INTO profiles
                      (handle, display_name, avatar_url, entity_type, claimed, verified_level, created_at, updated_at)
                    VALUES (?, ?, ?, 'researcher', 0, 'unclaimed', ?, ?)
                    """,
                    (handle, owner, f"https://github.com/{owner}.png?size=160", now, now),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO connected_accounts
                      (profile_handle, provider, external_id, external_handle, external_url, verified, synced_at)
                    VALUES (?, 'github', ?, ?, ?, 0, ?)
                    """,
                    (handle, owner, owner, f"https://github.com/{owner}", now),
                )
                for r in rlist:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO proof_attributions
                          (profile_handle, role, repo, path, paper_id, file_count, decl_count, verified, evidence, updated_at)
                        VALUES (?, 'repo_owner', ?, '', '', ?, 0, 1, 'GitHub repository owner', ?)
                        """,
                        (handle, r["full_name"], int(r.get("formal_files") or 0), now),
                    )

    def import_snapshot(self, profiles_list: list[dict[str, Any]]) -> int:
        """Upsert pre-built researcher profiles from a snapshot list without overwriting user-claimed data."""
        now = utcnow_iso()
        count = 0
        with self._connect() as conn:
            for item in profiles_list:
                handle = normalize_handle(item.get("handle") or "")
                if not handle:
                    continue
                existing = conn.execute("SELECT claimed FROM profiles WHERE handle = ?", (handle,)).fetchone()
                is_claimed_existing = bool(existing and int(existing["claimed"]) == 1)
                if is_claimed_existing:
                    # Preserve user-edited bio/name/affiliation on claimed profiles; still merge new attributions
                    pass
                else:
                    conn.execute(
                        """
                        INSERT INTO profiles
                          (handle, display_name, bio, affiliation, location, avatar_url, website_url,
                           entity_type, claimed, verified_level, metrics_json, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(handle) DO UPDATE SET
                          display_name = CASE WHEN excluded.display_name != '' THEN excluded.display_name ELSE profiles.display_name END,
                          bio = CASE WHEN excluded.bio != '' THEN excluded.bio ELSE profiles.bio END,
                          affiliation = CASE WHEN excluded.affiliation != '' THEN excluded.affiliation ELSE profiles.affiliation END,
                          location = CASE WHEN excluded.location != '' THEN excluded.location ELSE profiles.location END,
                          avatar_url = CASE WHEN excluded.avatar_url != '' THEN excluded.avatar_url ELSE profiles.avatar_url END,
                          website_url = CASE WHEN excluded.website_url != '' THEN excluded.website_url ELSE profiles.website_url END,
                          entity_type = excluded.entity_type,
                          metrics_json = CASE WHEN excluded.metrics_json != '{}' THEN excluded.metrics_json ELSE profiles.metrics_json END,
                          updated_at = excluded.updated_at
                        """,
                        (
                            handle,
                            str(item.get("display_name") or handle),
                            str(item.get("bio") or ""),
                            str(item.get("affiliation") or ""),
                            str(item.get("location") or ""),
                            str(item.get("avatar_url") or ""),
                            str(item.get("website_url") or ""),
                            str(item.get("entity_type") or "researcher"),
                            int(bool(item.get("claimed", False))),
                            str(item.get("verified_level") or "unclaimed"),
                            json.dumps(item.get("metrics") or {}),
                            now,
                            now,
                        ),
                    )
                for acc in item.get("connected_accounts") or []:
                    prov = str(acc.get("provider") or "").lower()
                    if prov not in VALID_PROVIDERS:
                        continue
                    if is_claimed_existing:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO connected_accounts
                              (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                handle,
                                prov,
                                str(acc.get("external_id") or ""),
                                str(acc.get("external_handle") or ""),
                                str(acc.get("external_url") or ""),
                                json.dumps(acc.get("meta") or {}),
                                int(bool(acc.get("verified", False))),
                                now,
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO connected_accounts
                              (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(profile_handle, provider) DO UPDATE SET
                              external_id = CASE WHEN excluded.external_id != '' THEN excluded.external_id ELSE connected_accounts.external_id END,
                              external_handle = CASE WHEN excluded.external_handle != '' THEN excluded.external_handle ELSE connected_accounts.external_handle END,
                              external_url = CASE WHEN excluded.external_url != '' THEN excluded.external_url ELSE connected_accounts.external_url END,
                              verified = MAX(connected_accounts.verified, excluded.verified),
                              synced_at = excluded.synced_at
                            """,
                            (
                                handle,
                                prov,
                                str(acc.get("external_id") or ""),
                                str(acc.get("external_handle") or ""),
                                str(acc.get("external_url") or ""),
                                json.dumps(acc.get("meta") or {}),
                                int(bool(acc.get("verified", False))),
                                now,
                            ),
                        )
                for attr in item.get("attributions") or []:
                    role = str(attr.get("role") or "repo_owner")
                    if (
                        handle == "neil-gershenfeld" and role == "paper_author"
                        and attr.get("paper_id") == GIGALEAN_PAPER["paper_id"]
                        and not attr.get("repo") and not attr.get("path")
                    ):
                        conn.execute(
                            """
                            DELETE FROM proof_attributions
                            WHERE profile_handle = ? AND role = 'paper_author' AND path = ''
                              AND repo = 'ricfulop/fuzzy-null-cone-gravity' AND paper_id = 'mit-cba:fuzzy-gravity'
                              AND evidence = 'MIT CBA co-author' AND verified = 1
                            """,
                            (handle,),
                        )
                    if role not in VALID_ROLES:
                        role = "contributor" if role == "contributor" else "formalizer"
                        if role not in VALID_ROLES:
                            role = "formalizer"
                    conn.execute(
                        """
                        INSERT INTO proof_attributions
                          (profile_handle, role, repo, path, paper_id, file_count, decl_count, verified, evidence, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(profile_handle, role, repo, path, paper_id) DO UPDATE SET
                          file_count = MAX(proof_attributions.file_count, excluded.file_count),
                          decl_count = MAX(proof_attributions.decl_count, excluded.decl_count),
                          verified = MAX(proof_attributions.verified, excluded.verified),
                          evidence = CASE WHEN excluded.evidence != '' THEN excluded.evidence ELSE proof_attributions.evidence END,
                          updated_at = excluded.updated_at
                        """,
                        (
                            handle,
                            role,
                            str(attr.get("repo") or ""),
                            str(attr.get("path") or ""),
                            str(attr.get("paper_id") or ""),
                            int(attr.get("file_count") or 0),
                            int(attr.get("decl_count") or 0),
                            int(bool(attr.get("verified", False))),
                            str(attr.get("evidence") or ""),
                            now,
                        ),
                    )
                count += 1
        return count

    def _hydrate_profile_row(self, conn: sqlite3.Connection, row: sqlite3.Row, *, include_details: bool = False) -> dict[str, Any]:
        handle = row["handle"]
        accounts = [
            {
                "provider": r["provider"],
                "external_id": r["external_id"],
                "external_handle": r["external_handle"],
                "external_url": r["external_url"],
                "verified": bool(r["verified"]),
                "synced_at": r["synced_at"],
            }
            for r in conn.execute(
                "SELECT provider, external_id, external_handle, external_url, verified, synced_at "
                "FROM connected_accounts WHERE profile_handle = ? ORDER BY provider ASC",
                (handle,),
            ).fetchall()
        ]
        attrs = conn.execute(
            "SELECT role, repo, path, paper_id, file_count, decl_count, verified, evidence, updated_at "
            "FROM proof_attributions WHERE profile_handle = ? ORDER BY file_count DESC, decl_count DESC, repo ASC",
            (handle,),
        ).fetchall()

        repo_map = self._repo_map()
        repo_entries: dict[str, dict[str, Any]] = {}
        paper_entries: dict[str, dict[str, Any]] = {}
        roles_seen: set[str] = set()
        total_files = 0
        total_decls = 0

        for a in attrs:
            role = a["role"]
            roles_seen.add(role)
            rname = a["repo"]
            pid = a["paper_id"]
            fc = int(a["file_count"] or 0)
            dc = int(a["decl_count"] or 0)
            rmeta = repo_map.get(rname) if rname else None
            if rmeta and fc == 0:
                fc = int(rmeta.get("formal_files") or 0)
            if rname:
                if rname not in repo_entries:
                    repo_entries[rname] = {
                        "repo": rname,
                        "roles": [role],
                        "file_count": fc,
                        "decl_count": dc,
                        "verified": bool(a["verified"]),
                        "evidence": a["evidence"],
                        "primary_domain": (rmeta or {}).get("primary_domain") or "",
                        "tier": (rmeta or {}).get("tier") or "",
                        "stars": int((rmeta or {}).get("stars") or 0),
                        "pushed_at": (rmeta or {}).get("pushed_at") or "",
                        "html_url": (rmeta or {}).get("html_url") or f"https://github.com/{rname}",
                        "head_sha": (rmeta or {}).get("head_sha") or "",
                    }
                    total_files += fc
                    total_decls += dc
                else:
                    if role not in repo_entries[rname]["roles"]:
                        repo_entries[rname]["roles"].append(role)
                    repo_entries[rname]["verified"] = repo_entries[rname]["verified"] or bool(a["verified"])
            if pid:
                if pid not in paper_entries:
                    paper_entries[pid] = {
                        "paper_id": pid,
                        "repo": rname,
                        "roles": [role],
                        "file_count": fc,
                        "verified": bool(a["verified"]),
                        "evidence": a["evidence"],
                        "url": f"https://arxiv.org/abs/{pid.split(':', 1)[1]}" if pid.startswith("arXiv:") else ((rmeta or {}).get("html_url") or ""),
                        **curated_paper_metadata(pid),
                    }
                elif role not in paper_entries[pid]["roles"]:
                    paper_entries[pid]["roles"].append(role)

        followers_count = int(
            conn.execute("SELECT COUNT(*) FROM follows WHERE following_handle = ?", (handle,)).fetchone()[0]
        )
        following_count = int(
            conn.execute("SELECT COUNT(*) FROM follows WHERE follower_handle = ?", (handle,)).fetchone()[0]
        )

        try:
            metrics = json.loads(row["metrics_json"] or "{}")
        except Exception:
            metrics = {}

        out: dict[str, Any] = {
            "handle": handle,
            "profile_url": f"https://gigalean.org/@{handle}",
            "display_name": row["display_name"] or handle,
            "bio": row["bio"] or "",
            "affiliation": row["affiliation"] or "",
            "location": row["location"] or "",
            "avatar_url": row["avatar_url"] or "",
            "website_url": row["website_url"] or "",
            "entity_type": row["entity_type"] or "researcher",
            "claimed": bool(row["claimed"]),
            "verified_level": row["verified_level"] or "unclaimed",
            "metrics": metrics,
            "roles": sorted(roles_seen),
            "stats": {
                "formal_files": total_files,
                "decl_count": total_decls,
                "repo_count": len(repo_entries),
                "paper_count": len(paper_entries),
                "followers_count": followers_count,
                "following_count": following_count,
            },
            "connected_accounts": accounts,
            "top_repos": sorted(repo_entries.values(), key=lambda x: (-x["file_count"], x["repo"]))[: (50 if include_details else 5)],
            "updated_at": row["updated_at"],
        }

        if include_details:
            out["repositories"] = sorted(repo_entries.values(), key=lambda x: (-x["file_count"], x["repo"]))
            out["papers"] = sorted(paper_entries.values(), key=lambda x: (-x["file_count"], x["paper_id"]))
            out["attributions"] = [
                {
                    "role": a["role"],
                    "repo": a["repo"],
                    "path": a["path"],
                    "paper_id": a["paper_id"],
                    **curated_paper_metadata(a["paper_id"]),
                    "file_count": int(a["file_count"] or 0),
                    "decl_count": int(a["decl_count"] or 0),
                    "verified": bool(a["verified"]),
                    "evidence": a["evidence"],
                }
                for a in attrs
            ]
            followers = [
                {
                    "handle": r["handle"],
                    "display_name": r["display_name"] or r["handle"],
                    "affiliation": r["affiliation"] or "",
                    "avatar_url": r["avatar_url"] or "",
                }
                for r in conn.execute(
                    """
                    SELECT p.handle, p.display_name, p.affiliation, p.avatar_url
                    FROM follows f JOIN profiles p ON p.handle = f.follower_handle
                    WHERE f.following_handle = ?
                    ORDER BY f.created_at DESC LIMIT 100
                    """,
                    (handle,),
                ).fetchall()
            ]
            following = [
                {
                    "handle": r["handle"],
                    "display_name": r["display_name"] or r["handle"],
                    "affiliation": r["affiliation"] or "",
                    "avatar_url": r["avatar_url"] or "",
                }
                for r in conn.execute(
                    """
                    SELECT p.handle, p.display_name, p.affiliation, p.avatar_url
                    FROM follows f JOIN profiles p ON p.handle = f.following_handle
                    WHERE f.follower_handle = ?
                    ORDER BY f.created_at DESC LIMIT 100
                    """,
                    (handle,),
                ).fetchall()
            ]
            out["followers"] = followers
            out["following"] = following

        return out

    def get_profile(self, handle: str, *, viewer_handle: str | None = None) -> dict[str, Any] | None:
        norm = normalize_handle(handle)
        if not norm:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM profiles WHERE handle = ?", (norm,)).fetchone()
            if not row:
                # Also try lookup by connected external handle (e.g. github login or alphaxiv handle)
                acc = conn.execute(
                    "SELECT profile_handle FROM connected_accounts WHERE LOWER(external_handle) = ? LIMIT 1",
                    (norm,),
                ).fetchone()
                if acc:
                    row = conn.execute("SELECT * FROM profiles WHERE handle = ?", (acc["profile_handle"],)).fetchone()
            if not row:
                return None
            prof = self._hydrate_profile_row(conn, row, include_details=True)
            if viewer_handle:
                vh = normalize_handle(viewer_handle)
                if vh:
                    f = conn.execute(
                        "SELECT 1 FROM follows WHERE follower_handle = ? AND following_handle = ?",
                        (vh, prof["handle"]),
                    ).fetchone()
                    prof["viewer_is_following"] = bool(f)
            return prof

    def list_profiles(
        self,
        *,
        q: str = "",
        entity_type: str | None = None,
        claimed_only: bool = False,
        sort: str = "files",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        ql = str(q or "").strip().lower()
        limit = max(1, min(200, int(limit)))
        offset = max(0, int(offset))

        with self._connect() as conn:
            sql = """
                SELECT
                    p.*,
                    COALESCE((SELECT SUM(sub.fc) FROM (SELECT MAX(file_count) AS fc FROM proof_attributions WHERE profile_handle = p.handle AND repo != '' GROUP BY repo) sub), 0) AS total_files,
                    COALESCE((SELECT SUM(sub.dc) FROM (SELECT MAX(decl_count) AS dc FROM proof_attributions WHERE profile_handle = p.handle AND repo != '' GROUP BY repo) sub), 0) AS total_decls,
                    (SELECT COUNT(DISTINCT repo) FROM proof_attributions WHERE profile_handle = p.handle AND repo != '') AS total_repos,
                    (SELECT COUNT(DISTINCT paper_id) FROM proof_attributions WHERE profile_handle = p.handle AND paper_id != '') AS total_papers,
                    (SELECT COUNT(*) FROM follows WHERE following_handle = p.handle) AS total_followers
                FROM profiles p
                WHERE 1=1
            """
            params: list[Any] = []
            if entity_type and entity_type in ("researcher", "lab", "org"):
                sql += " AND p.entity_type = ?"
                params.append(entity_type)
            if claimed_only:
                sql += " AND p.claimed = 1"
            if ql:
                like = f"%{ql}%"
                sql += """
                    AND (
                        LOWER(p.handle) LIKE ?
                        OR LOWER(p.display_name) LIKE ?
                        OR LOWER(p.affiliation) LIKE ?
                        OR LOWER(p.bio) LIKE ?
                        OR EXISTS (
                            SELECT 1 FROM proof_attributions a
                            WHERE a.profile_handle = p.handle
                              AND (LOWER(a.repo) LIKE ? OR LOWER(a.paper_id) LIKE ?)
                        )
                        OR EXISTS (
                            SELECT 1 FROM connected_accounts c
                            WHERE c.profile_handle = p.handle
                              AND (LOWER(c.external_handle) LIKE ? OR LOWER(c.external_id) LIKE ?)
                        )
                    )
                """
                params.extend([like] * 8)

            total_row = conn.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()
            total = int(total_row[0]) if total_row else 0

            order_clause = {
                "repos": "total_repos DESC, total_files DESC, p.handle ASC",
                "decls": "total_decls DESC, total_files DESC, p.handle ASC",
                "followers": "total_followers DESC, p.claimed DESC, total_files DESC, p.handle ASC",
                "papers": "total_papers DESC, total_files DESC, p.handle ASC",
                "recent": "p.updated_at DESC, total_files DESC",
            }.get(sort, "total_files DESC, total_repos DESC, p.handle ASC")

            rows = conn.execute(f"{sql} ORDER BY {order_clause} LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()
            items = [self._hydrate_profile_row(conn, r, include_details=False) for r in rows]

            stats_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_profiles,
                    SUM(CASE WHEN claimed = 1 THEN 1 ELSE 0 END) AS claimed_profiles,
                    (SELECT COUNT(*) FROM proof_attributions) AS total_attributions,
                    (SELECT COUNT(*) FROM follows) AS total_follows
                FROM profiles
                """
            ).fetchone()

        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "sort": sort,
            "summary": {
                "total_profiles": int(stats_row["total_profiles"] or 0),
                "claimed_profiles": int(stats_row["claimed_profiles"] or 0),
                "total_attributions": int(stats_row["total_attributions"] or 0),
                "total_follows": int(stats_row["total_follows"] or 0),
            },
            "profiles": items,
        }

    def create_or_claim_profile(
        self,
        payload: dict[str, Any],
        *,
        session_token: str = "",
        verified_provider: str | None = None,
        auto_enrich: bool = True,
    ) -> tuple[bool, list[str], dict[str, Any] | None]:
        """Create or claim a researcher profile and auto-build it from connected external services."""
        raw_handle = (
            payload.get("handle")
            or _parse_alphaxiv(payload.get("alphaxiv") or "")
            or _parse_github_login(payload.get("github") or "")
            or payload.get("display_name")
            or ""
        )
        handle = normalize_handle(raw_handle)
        if not handle or not _HANDLE_VALID_RE.match(handle):
            return False, ["Provide a valid profile handle (2–48 lowercase letters, digits, hyphens, dots, or underscores)."], None

        now = utcnow_iso()
        display_name = str(payload.get("display_name") or "").strip()[:120]
        bio = str(payload.get("bio") or "").strip()[:800]
        affiliation = str(payload.get("affiliation") or "").strip()[:180]
        location = str(payload.get("location") or "").strip()[:120]
        avatar_url = str(payload.get("avatar_url") or "").strip()[:400]
        website_url = _normalize_url(payload.get("website") or payload.get("website_url") or "")[:400]
        entity_type = str(payload.get("entity_type") or "researcher").strip().lower()
        if entity_type not in ("researcher", "lab", "org"):
            entity_type = "researcher"

        verified_level = "claimed"
        if verified_provider == "github":
            verified_level = "github_verified"
        elif verified_provider == "orcid":
            verified_level = "orcid_verified"

        with self._connect() as conn:
            # Only the transaction that wins the first claim may issue a session.
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT * FROM profiles WHERE handle = ?", (handle,)).fetchone()
            first_claim = not existing or not existing["claimed"]
            if not first_claim:
                self._require_owner(conn, session_token, handle)
            if existing:
                new_vl = existing["verified_level"]
                if verified_level in ("github_verified", "orcid_verified") or new_vl == "unclaimed":
                    new_vl = verified_level
                conn.execute(
                    """
                    UPDATE profiles SET
                        display_name = CASE WHEN ? != '' THEN ? ELSE display_name END,
                        bio = CASE WHEN ? != '' THEN ? ELSE bio END,
                        affiliation = CASE WHEN ? != '' THEN ? ELSE affiliation END,
                        location = CASE WHEN ? != '' THEN ? ELSE location END,
                        avatar_url = CASE WHEN ? != '' THEN ? ELSE avatar_url END,
                        website_url = CASE WHEN ? != '' THEN ? ELSE website_url END,
                        entity_type = ?,
                        claimed = 1,
                        verified_level = ?,
                        updated_at = ?
                    WHERE handle = ?
                    """,
                    (
                        display_name, display_name,
                        bio, bio,
                        affiliation, affiliation,
                        location, location,
                        avatar_url, avatar_url,
                        website_url, website_url,
                        entity_type,
                        new_vl,
                        now,
                        handle,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO profiles
                      (handle, display_name, bio, affiliation, location, avatar_url, website_url,
                       entity_type, claimed, verified_level, metrics_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, '{}', ?, ?)
                    """,
                    (
                        handle,
                        display_name or handle,
                        bio,
                        affiliation,
                        location,
                        avatar_url,
                        website_url,
                        entity_type,
                        verified_level,
                        now,
                        now,
                    ),
                )

            if first_claim:
                session_token = self._new_session(conn, handle, "claim")

        # Connect & auto-enrich any provided external services
        service_inputs: dict[str, str] = {}
        for key in ("github", "orcid", "openalex", "semanticscholar", "scholar", "alphaxiv", "x", "linkedin", "website"):
            val = str(payload.get(key) or "").strip()
            if val:
                service_inputs[key] = val
        services_obj = payload.get("services")
        if isinstance(services_obj, dict):
            for k, v in services_obj.items():
                if k in VALID_PROVIDERS and str(v or "").strip():
                    service_inputs[k] = str(v).strip()

        # Return the first session before any external lookup. Once the claim
        # commits, a timeout here would leave the owner without credentials.
        bibtex_raw = str(payload.get("bibtex") or "").strip()
        if first_claim and auto_enrich and not verified_provider and (service_inputs or bibtex_raw):
            return True, [], {
                "profile": self.get_profile(handle),
                "session_token": session_token,
                "enrichment": [],
                "enrichment_pending": True,
            }

        enrichment_log: list[dict[str, Any]] = []
        if service_inputs:
            enrichment_log = self.connect_services(
                handle,
                service_inputs,
                session_token=session_token,
                verified_provider=verified_provider,
                auto_enrich=auto_enrich,
            )

        if bibtex_raw:
            bib_ok, _, bib_res = self.import_bibtex(handle, bibtex_raw, session_token=session_token)
            if bib_ok and bib_res:
                enrichment_log.append(
                    {
                        "provider": "scholar_bibtex",
                        "imported_entries": bib_res["imported_count"],
                        "matched_formalized_papers": bib_res["matched_formalized_count"],
                    }
                )

        prof = self.get_profile(handle)
        result = {"profile": prof, "enrichment": enrichment_log}
        if first_claim:
            result["session_token"] = session_token
        return True, [], result

    def connect_services(
        self,
        handle: str,
        services: dict[str, str],
        *,
        session_token: str,
        verified_provider: str | None = None,
        auto_enrich: bool = True,
    ) -> list[dict[str, Any]]:
        """Attach external services to a profile and auto-populate metadata + proof attributions."""
        norm = normalize_handle(handle)
        if not norm:
            return []
        now = utcnow_iso()
        log: list[dict[str, Any]] = []

        # Track fields discovered from connected services (fill only if blank or upgraded)
        discovered_name = ""
        discovered_bio = ""
        discovered_aff = ""
        discovered_loc = ""
        discovered_avatar = ""
        discovered_website = ""
        discovered_metrics: dict[str, Any] = {}
        matched_repos: list[tuple[str, str, int, int, str]] = []
        matched_papers: list[tuple[str, str, str, int, int, str]] = []

        with self._connect() as conn:
            self._require_owner(conn, session_token, norm)
            prof_row = conn.execute("SELECT * FROM profiles WHERE handle = ?", (norm,)).fetchone()
            if not prof_row:
                return []

            # 1. GitHub connector
            if services.get("github"):
                gh_login = _parse_github_login(services["github"])
                if gh_login:
                    gh_url = f"https://github.com/{gh_login}"
                    gh_verified = 1 if verified_provider == "github" else 0
                    gh_meta: dict[str, Any] = {}
                    if auto_enrich:
                        gh_data = _fetch_github_profile(gh_login)
                        if gh_data and gh_data.get("login"):
                            gh_login = str(gh_data["login"])
                            gh_url = str(gh_data.get("html_url") or gh_url)
                            discovered_name = discovered_name or str(gh_data.get("name") or "")
                            discovered_bio = discovered_bio or str(gh_data.get("bio") or "")
                            discovered_aff = discovered_aff or str(gh_data.get("company") or "").lstrip("@")
                            discovered_loc = discovered_loc or str(gh_data.get("location") or "")
                            discovered_avatar = discovered_avatar or str(gh_data.get("avatar_url") or "")
                            if gh_data.get("blog"):
                                discovered_website = discovered_website or _normalize_url(str(gh_data["blog"]))
                            if gh_data.get("twitter_username") and not services.get("x"):
                                services = {**services, "x": str(gh_data["twitter_username"])}
                            gh_meta = {
                                "public_repos": gh_data.get("public_repos", 0),
                                "followers": gh_data.get("followers", 0),
                                "type": gh_data.get("type", "User"),
                            }
                    if not discovered_avatar:
                        discovered_avatar = f"https://github.com/{gh_login}.png?size=160"

                    conn.execute(
                        """
                        INSERT INTO connected_accounts
                          (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                        VALUES (?, 'github', ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(profile_handle, provider) DO UPDATE SET
                          external_id=excluded.external_id, external_handle=excluded.external_handle,
                          external_url=excluded.external_url, meta_json=excluded.meta_json,
                        verified=CASE WHEN connected_accounts.external_id = excluded.external_id
                            THEN MAX(connected_accounts.verified, excluded.verified) ELSE excluded.verified END,
                        synced_at=excluded.synced_at
                        """,
                        (norm, gh_login.lower(), gh_login, gh_url, json.dumps(gh_meta), gh_verified, now),
                    )
                    # Auto-match GigaLean repos owned by this GitHub login
                    gh_low = gh_login.lower()
                    repo_matches = 0
                    for rname, rmeta in self._repo_map().items():
                        owner = rname.split("/")[0].lower()
                        if owner == gh_low and int(rmeta.get("formal_files") or 0) > 0:
                            matched_repos.append(
                                (rname, "repo_owner", int(rmeta.get("formal_files") or 0), gh_verified, f"GitHub owner @{gh_login}")
                            )
                            repo_matches += 1
                    log.append({"provider": "github", "handle": gh_login, "matched_repos": repo_matches, "enriched": bool(gh_meta)})

            # 2. ORCID connector
            orcid_val = _parse_orcid(services.get("orcid") or "")
            if orcid_val:
                orcid_url = f"https://orcid.org/{orcid_val}"
                orcid_verified = 1 if verified_provider == "orcid" else 0
                orcid_meta: dict[str, Any] = {}
                if auto_enrich:
                    od = _fetch_orcid_profile(orcid_val)
                    if od:
                        discovered_name = discovered_name or od.get("display_name", "")
                        discovered_bio = discovered_bio or od.get("bio", "")
                        discovered_aff = discovered_aff or od.get("affiliation", "")
                        orcid_meta = {"urls": od.get("urls", [])[:5]}
                conn.execute(
                    """
                    INSERT INTO connected_accounts
                      (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                    VALUES (?, 'orcid', ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(profile_handle, provider) DO UPDATE SET
                      external_id=excluded.external_id, external_handle=excluded.external_handle,
                      external_url=excluded.external_url, meta_json=excluded.meta_json,
                      verified=CASE WHEN connected_accounts.external_id = excluded.external_id
                          THEN MAX(connected_accounts.verified, excluded.verified) ELSE excluded.verified END,
                      synced_at=excluded.synced_at
                    """,
                    (norm, orcid_val, orcid_val, orcid_url, json.dumps(orcid_meta), orcid_verified, now),
                )
                log.append({"provider": "orcid", "orcid": orcid_val, "enriched": bool(orcid_meta)})

            # 3. alphaXiv connector
            if services.get("alphaxiv"):
                ax_handle = _parse_alphaxiv(services["alphaxiv"])
                if ax_handle:
                    ax_url = f"https://www.alphaxiv.org/@{ax_handle}"
                    ax_meta: dict[str, Any] = {}
                    if auto_enrich:
                        og = _fetch_alphaxiv_og(ax_handle)
                        if og:
                            discovered_name = discovered_name or og.get("display_name", "")
                            discovered_bio = discovered_bio or og.get("bio", "")
                            ax_meta = og
                    conn.execute(
                        """
                        INSERT INTO connected_accounts
                          (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                        VALUES (?, 'alphaxiv', ?, ?, ?, ?, 0, ?)
                        ON CONFLICT(profile_handle, provider) DO UPDATE SET
                          external_id=excluded.external_id, external_handle=excluded.external_handle,
                          external_url=excluded.external_url, meta_json=excluded.meta_json, synced_at=excluded.synced_at
                        """,
                        (norm, ax_handle, f"@{ax_handle}", ax_url, json.dumps(ax_meta), now),
                    )
                    log.append({"provider": "alphaxiv", "handle": f"@{ax_handle}", "enriched": bool(ax_meta)})

            # 4. Google Scholar connector (exact pull via SearchAPI/SerpAPI with 72h cache + daily global budget)
            if services.get("scholar"):
                sid, surl = _parse_scholar_id(services["scholar"])
                if surl:
                    scholar_meta: dict[str, Any] = {}
                    scholar_matched_p = 0
                    scholar_guard_flags: dict[str, Any] = {}
                    if auto_enrich and sid:
                        gs, scholar_guard_flags = self._fetch_scholar_with_guard(conn, sid)
                        if gs:
                            discovered_name = discovered_name or gs.get("display_name", "")
                            discovered_aff = discovered_aff or gs.get("affiliation", "")
                            discovered_avatar = discovered_avatar or gs.get("avatar_url", "")
                            if gs.get("website"):
                                discovered_website = discovered_website or _normalize_url(gs["website"])
                            discovered_metrics.update(
                                {
                                    "scholar_id": sid,
                                    "h_index": max(int(discovered_metrics.get("h_index") or 0), gs["h_index"]),
                                    "i10_index": gs["i10_index"],
                                    "cited_by_count": max(int(discovered_metrics.get("cited_by_count") or 0), gs["cited_by_count"]),
                                    "works_count": max(int(discovered_metrics.get("works_count") or 0), gs["works_count"]),
                                }
                            )
                            if gs.get("interests"):
                                discovered_metrics["interests"] = gs["interests"]
                            if gs.get("publications"):
                                discovered_metrics["imported_publications"] = gs["publications"][:80]
                            if gs.get("co_authors"):
                                discovered_metrics["co_authors"] = gs["co_authors"]
                            scholar_meta = {
                                "h_index": gs["h_index"],
                                "i10_index": gs["i10_index"],
                                "cited_by_count": gs["cited_by_count"],
                                "interests": gs["interests"],
                                "source": "serpapi",
                            }
                            papers_idx = self._papers_by_id()
                            for aid in gs.get("arxiv_ids") or []:
                                for pentry in papers_idx.get(aid, []):
                                    matched_papers.append(
                                        (
                                            aid,
                                            str(pentry.get("repo") or ""),
                                            "paper_author",
                                            int(pentry.get("file_count") or 0),
                                            1,
                                            f"Google Scholar ({sid}) ↔ {aid}",
                                        )
                                    )
                                    scholar_matched_p += 1
                    conn.execute(
                        """
                        INSERT INTO connected_accounts
                          (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                        VALUES (?, 'scholar', ?, ?, ?, ?, 0, ?)
                        ON CONFLICT(profile_handle, provider) DO UPDATE SET
                          external_id=excluded.external_id, external_handle=excluded.external_handle,
                          external_url=excluded.external_url, meta_json=excluded.meta_json, synced_at=excluded.synced_at
                        """,
                        (norm, sid, sid, surl, json.dumps(scholar_meta), now),
                    )
                    log.append(
                        {
                            "provider": "scholar",
                            "url": surl,
                            "serpapi_enriched": bool(scholar_meta),
                            "matched_formalized_papers": scholar_matched_p,
                        }
                    )

            # 5. OpenAlex connector (direct ID, via ORCID, or via display name when scholarly service linked)
            oa_id_in = _parse_openalex_id(services.get("openalex") or "")
            should_query_oa = auto_enrich and bool(
                oa_id_in or orcid_val or services.get("scholar") or services.get("alphaxiv") or services.get("semanticscholar")
            )
            if should_query_oa:
                lookup_name = discovered_name or prof_row["display_name"] or ""
                oa = _fetch_openalex_author(
                    orcid=orcid_val,
                    openalex_id=oa_id_in,
                    name="" if (orcid_val or oa_id_in) else lookup_name,
                )
                if oa and oa.get("openalex_id"):
                    discovered_name = discovered_name or oa.get("display_name", "")
                    discovered_aff = discovered_aff or oa.get("affiliation", "")
                    discovered_metrics.update(
                        {
                            "openalex_id": oa["openalex_id"],
                            "h_index": max(int(discovered_metrics.get("h_index") or 0), oa["h_index"]),
                            "works_count": max(int(discovered_metrics.get("works_count") or 0), oa["works_count"]),
                            "cited_by_count": max(int(discovered_metrics.get("cited_by_count") or 0), oa["cited_by_count"]),
                        }
                    )
                    conn.execute(
                        """
                        INSERT INTO connected_accounts
                          (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                        VALUES (?, 'openalex', ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(profile_handle, provider) DO UPDATE SET
                          external_id=excluded.external_id, external_handle=excluded.external_handle,
                          external_url=excluded.external_url, meta_json=excluded.meta_json,
                          verified=MAX(connected_accounts.verified, excluded.verified), synced_at=excluded.synced_at
                        """,
                        (
                            norm,
                            oa["openalex_id"],
                            oa["openalex_id"],
                            oa["openalex_url"],
                            json.dumps(discovered_metrics),
                            1 if orcid_val else 0,
                            now,
                        ),
                    )
                    # Auto-match arXiv works against GigaLean's formalized papers index!
                    arxiv_ids = _fetch_openalex_arxiv_ids(oa["openalex_id"], limit=100)
                    papers_idx = self._papers_by_id()
                    matched_p = 0
                    for aid in arxiv_ids:
                        for pentry in papers_idx.get(aid, []):
                            matched_papers.append(
                                (
                                    aid,
                                    str(pentry.get("repo") or ""),
                                    "paper_author",
                                    int(pentry.get("file_count") or 0),
                                    1 if orcid_val else 0,
                                    f"OpenAlex {oa['openalex_id']} ↔ {aid}",
                                )
                            )
                            matched_p += 1
                    log.append(
                        {
                            "provider": "openalex",
                            "openalex_id": oa["openalex_id"],
                            "h_index": oa["h_index"],
                            "matched_formalized_papers": matched_p,
                        }
                    )

            # 5b. Semantic Scholar connector (free open scholarly API; pulls h-index, citations & arXiv IDs)
            s2_id_in = _parse_s2_author_id(services.get("semanticscholar") or "")
            should_query_s2 = auto_enrich and bool(
                s2_id_in or services.get("scholar") or services.get("orcid") or services.get("alphaxiv")
            )
            if should_query_s2:
                lookup_name = discovered_name or prof_row["display_name"] or ""
                lookup_aff = discovered_aff or prof_row["affiliation"] or ""
                s2 = _fetch_semantic_scholar_author(
                    author_id=s2_id_in,
                    name="" if s2_id_in else lookup_name,
                    affiliation=lookup_aff,
                )
                if s2 and s2.get("author_id"):
                    discovered_name = discovered_name or s2.get("display_name", "")
                    discovered_aff = discovered_aff or s2.get("affiliation", "")
                    if s2.get("homepage"):
                        discovered_website = discovered_website or _normalize_url(s2["homepage"])
                    discovered_metrics.update(
                        {
                            "semantic_scholar_id": s2["author_id"],
                            "h_index": max(int(discovered_metrics.get("h_index") or 0), s2["h_index"]),
                            "works_count": max(int(discovered_metrics.get("works_count") or 0), s2["works_count"]),
                            "cited_by_count": max(int(discovered_metrics.get("cited_by_count") or 0), s2["cited_by_count"]),
                        }
                    )
                    if s2.get("publications") and not discovered_metrics.get("imported_publications"):
                        discovered_metrics["imported_publications"] = s2["publications"][:80]
                    conn.execute(
                        """
                        INSERT INTO connected_accounts
                          (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                        VALUES (?, 'semanticscholar', ?, ?, ?, ?, 0, ?)
                        ON CONFLICT(profile_handle, provider) DO UPDATE SET
                          external_id=excluded.external_id, external_handle=excluded.external_handle,
                          external_url=excluded.external_url, meta_json=excluded.meta_json, synced_at=excluded.synced_at
                        """,
                        (
                            norm,
                            s2["author_id"],
                            s2["author_id"],
                            s2["url"],
                            json.dumps({"h_index": s2["h_index"], "cited_by_count": s2["cited_by_count"]}),
                            now,
                        ),
                    )
                    papers_idx = self._papers_by_id()
                    s2_matched_p = 0
                    for aid in s2.get("arxiv_ids") or []:
                        for pentry in papers_idx.get(aid, []):
                            matched_papers.append(
                                (
                                    aid,
                                    str(pentry.get("repo") or ""),
                                    "paper_author",
                                    int(pentry.get("file_count") or 0),
                                    0,
                                    f"Semantic Scholar ({s2['author_id']}) ↔ {aid}",
                                )
                            )
                            s2_matched_p += 1
                    log.append(
                        {
                            "provider": "semanticscholar",
                            "author_id": s2["author_id"],
                            "h_index": s2["h_index"],
                            "matched_formalized_papers": s2_matched_p,
                        }
                    )

            # 6. X, LinkedIn, Website badges
            if services.get("x"):
                xh = str(services["x"]).strip().rstrip("/")
                xh = re.sub(r"^https?://(?:www\.)?(?:x|twitter)\.com/", "", xh, flags=re.I).lstrip("@")
                if xh:
                    conn.execute(
                        """
                        INSERT INTO connected_accounts
                          (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                        VALUES (?, 'x', ?, ?, ?, '{}', 0, ?)
                        ON CONFLICT(profile_handle, provider) DO UPDATE SET
                          external_id=excluded.external_id, external_handle=excluded.external_handle,
                          external_url=excluded.external_url, synced_at=excluded.synced_at
                        """,
                        (norm, xh.lower(), f"@{xh}", f"https://x.com/{xh}", now),
                    )
                    log.append({"provider": "x", "handle": f"@{xh}"})

            if services.get("linkedin"):
                li = _normalize_url(services["linkedin"])
                li_slug = li.rstrip("/").split("/")[-1]
                conn.execute(
                    """
                    INSERT INTO connected_accounts
                      (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                    VALUES (?, 'linkedin', ?, ?, ?, '{}', 0, ?)
                    ON CONFLICT(profile_handle, provider) DO UPDATE SET
                      external_id=excluded.external_id, external_handle=excluded.external_handle,
                      external_url=excluded.external_url, synced_at=excluded.synced_at
                    """,
                    (norm, li_slug, li_slug, li, now),
                )
                log.append({"provider": "linkedin", "url": li})

            if services.get("website") or discovered_website:
                wurl = _normalize_url(services.get("website") or discovered_website)
                if wurl:
                    conn.execute(
                        """
                        INSERT INTO connected_accounts
                          (profile_handle, provider, external_id, external_handle, external_url, meta_json, verified, synced_at)
                        VALUES (?, 'website', ?, ?, ?, '{}', 0, ?)
                        ON CONFLICT(profile_handle, provider) DO UPDATE SET
                          external_id=excluded.external_id, external_handle=excluded.external_handle,
                          external_url=excluded.external_url, synced_at=excluded.synced_at
                        """,
                        (norm, wurl, urllib.parse.urlparse(wurl).netloc or wurl, wurl, now),
                    )

            # Apply discovered metadata to any blank fields on profile
            try:
                cur_metrics = json.loads(prof_row["metrics_json"] or "{}")
            except Exception:
                cur_metrics = {}
            cur_metrics.update(discovered_metrics)

            conn.execute(
                """
                UPDATE profiles SET
                    display_name = CASE WHEN (display_name = '' OR display_name = handle) AND ? != '' THEN ? ELSE display_name END,
                    bio = CASE WHEN bio = '' AND ? != '' THEN ? ELSE bio END,
                    affiliation = CASE WHEN affiliation = '' AND ? != '' THEN ? ELSE affiliation END,
                    location = CASE WHEN location = '' AND ? != '' THEN ? ELSE location END,
                    avatar_url = CASE WHEN avatar_url = '' AND ? != '' THEN ? ELSE avatar_url END,
                    website_url = CASE WHEN website_url = '' AND ? != '' THEN ? ELSE website_url END,
                    metrics_json = ?,
                    updated_at = ?
                WHERE handle = ?
                """,
                (
                    discovered_name, discovered_name,
                    discovered_bio, discovered_bio,
                    discovered_aff, discovered_aff,
                    discovered_loc, discovered_loc,
                    discovered_avatar, discovered_avatar,
                    discovered_website, discovered_website,
                    json.dumps(cur_metrics),
                    now,
                    norm,
                ),
            )

            # Insert auto-matched proof attributions
            for rname, role, fc, ver, ev in matched_repos:
                conn.execute(
                    """
                    INSERT INTO proof_attributions
                      (profile_handle, role, repo, path, paper_id, file_count, decl_count, verified, evidence, updated_at)
                    VALUES (?, ?, ?, '', '', ?, 0, ?, ?, ?)
                    ON CONFLICT(profile_handle, role, repo, path, paper_id) DO UPDATE SET
                      file_count=MAX(proof_attributions.file_count, excluded.file_count),
                      verified=MAX(proof_attributions.verified, excluded.verified),
                      updated_at=excluded.updated_at
                    """,
                    (norm, role, rname, fc, ver, ev, now),
                )
            for pid, rname, role, fc, ver, ev in matched_papers:
                conn.execute(
                    """
                    INSERT INTO proof_attributions
                      (profile_handle, role, repo, path, paper_id, file_count, decl_count, verified, evidence, updated_at)
                    VALUES (?, ?, ?, '', ?, ?, 0, ?, ?, ?)
                    ON CONFLICT(profile_handle, role, repo, path, paper_id) DO UPDATE SET
                      file_count=MAX(proof_attributions.file_count, excluded.file_count),
                      verified=MAX(proof_attributions.verified, excluded.verified),
                      updated_at=excluded.updated_at
                    """,
                    (norm, role, rname, pid, fc, ver, ev, now),
                )
            # The session may have been revoked during a remote lookup before the first write.
            self._require_owner(conn, session_token, norm)

        return log

    def claim_proof_attribution(
        self,
        handle: str,
        *,
        session_token: str,
        repo: str = "",
        paper_id: str = "",
        path: str = "",
        role: str = "formalizer",
        evidence: str = "",
    ) -> tuple[bool, str, dict[str, Any] | None]:
        norm = normalize_handle(handle)
        if not norm:
            return False, "Invalid profile handle", None
        role = role if role in VALID_ROLES else "formalizer"
        repo = str(repo or "").strip()
        paper_id = str(paper_id or "").strip()
        path = str(path or "").strip()
        if not repo and not paper_id:
            return False, "Provide at least a 'repo' (owner/name) or 'paper_id' (e.g. arXiv:2611.41809).", None

        rmeta = self._repo_map().get(repo) if repo else None
        fc = int((rmeta or {}).get("formal_files") or 0)
        if paper_id and not repo:
            entries = self._papers_by_id().get(paper_id) or []
            if entries:
                repo = str(entries[0].get("repo") or "")
                fc = int(entries[0].get("file_count") or 0)

        now = utcnow_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_owner(conn, session_token, norm)
            row = conn.execute("SELECT handle FROM profiles WHERE handle = ?", (norm,)).fetchone()
            if not row:
                return False, f"Profile @{norm} not found", None
            # Check if connected GitHub matches repo owner for automatic verification
            verified = 0
            if repo:
                owner = repo.split("/")[0].lower()
                gh = conn.execute(
                    "SELECT verified FROM connected_accounts WHERE profile_handle = ? AND provider = 'github' AND LOWER(external_handle) = ?",
                    (norm, owner),
                ).fetchone()
                if gh and gh["verified"]:
                    verified = 1
            conn.execute(
                """
                INSERT INTO proof_attributions
                  (profile_handle, role, repo, path, paper_id, file_count, decl_count, verified, evidence, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                ON CONFLICT(profile_handle, role, repo, path, paper_id) DO UPDATE SET
                  file_count=MAX(proof_attributions.file_count, excluded.file_count),
                  verified=MAX(proof_attributions.verified, excluded.verified),
                  evidence=CASE WHEN excluded.evidence != '' THEN excluded.evidence ELSE proof_attributions.evidence END,
                  updated_at=excluded.updated_at
                """,
                (norm, role, repo, path, paper_id, fc, verified, evidence or "Researcher-claimed attribution", now),
            )
        return True, "", self.get_profile(norm)

    def follow(self, follower_handle: str, target_handle: str) -> tuple[bool, str, dict[str, Any]]:
        return self._set_follow(follower_handle, target_handle, True)

    def unfollow(self, follower_handle: str, target_handle: str) -> tuple[bool, str, dict[str, Any]]:
        return self._set_follow(follower_handle, target_handle, False)

    def set_session_follow(self, token: str, target_handle: str, following: bool) -> tuple[bool, str, dict[str, Any]]:
        return self._set_follow("", target_handle, following, session_token=token)

    def _set_follow(
        self, follower_handle: str, target_handle: str, following: bool, *, session_token: str | None = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        th = normalize_handle(target_handle)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            fh = self._require_owner(conn, session_token) if session_token is not None else normalize_handle(follower_handle)
            if not fh or not th:
                return False, "Both follower and target handles are required.", {}
            if fh == th:
                return False, "A profile cannot follow itself.", {}
            if following:
                for h in (fh, th):
                    if not conn.execute("SELECT 1 FROM profiles WHERE handle = ?", (h,)).fetchone():
                        return False, f"Profile @{h} not found.", {}
                conn.execute(
                    "INSERT OR IGNORE INTO follows (follower_handle, following_handle, created_at) VALUES (?, ?, ?)",
                    (fh, th, utcnow_iso()),
                )
            else:
                conn.execute("DELETE FROM follows WHERE follower_handle = ? AND following_handle = ?", (fh, th))
            followers_count = conn.execute("SELECT COUNT(*) FROM follows WHERE following_handle = ?", (th,)).fetchone()[0]
            following_count = conn.execute("SELECT COUNT(*) FROM follows WHERE follower_handle = ?", (fh,)).fetchone()[0]
        return True, "", {
            "following": following,
            "follower": fh,
            "target": th,
            "target_followers_count": followers_count,
            "follower_following_count": following_count,
        }

    def following_feed(self, follower_handle: str, *, limit: int = 40) -> dict[str, Any]:
        """Return recent attributed Lean 4 repos and papers from followed researchers."""
        fh = normalize_handle(follower_handle)
        if not fh:
            return {"follower": "", "following_count": 0, "items": []}
        limit = max(1, min(100, int(limit)))
        repo_map = self._repo_map()
        with self._connect() as conn:
            followed = [
                r["following_handle"]
                for r in conn.execute(
                    "SELECT following_handle FROM follows WHERE follower_handle = ? ORDER BY created_at DESC",
                    (fh,),
                ).fetchall()
            ]
            if not followed:
                return {"follower": fh, "following_count": 0, "items": []}

            placeholders = ",".join("?" for _ in followed)
            rows = conn.execute(
                f"""
                SELECT a.profile_handle, p.display_name, p.avatar_url, p.affiliation,
                       a.role, a.repo, a.path, a.paper_id, a.file_count, a.decl_count, a.verified, a.evidence
                FROM proof_attributions a
                JOIN profiles p ON p.handle = a.profile_handle
                WHERE a.profile_handle IN ({placeholders})
                """,
                followed,
            ).fetchall()

        # Group by (repo, paper_id) so co-authors appear cleanly on one card
        grouped: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            key = (r["repo"], r["paper_id"])
            rmeta = repo_map.get(r["repo"]) if r["repo"] else None
            pushed_at = (rmeta or {}).get("pushed_at") or ""
            fc = int(r["file_count"] or (rmeta or {}).get("formal_files") or 0)
            researcher = {
                "handle": r["profile_handle"],
                "display_name": r["display_name"] or r["profile_handle"],
                "avatar_url": r["avatar_url"] or "",
                "affiliation": r["affiliation"] or "",
                "role": r["role"],
                "verified": bool(r["verified"]),
            }
            if key not in grouped:
                paper = curated_paper_metadata(r["paper_id"])
                grouped[key] = {
                    "repo": r["repo"],
                    "paper_id": r["paper_id"],
                    **paper,
                    "path": r["path"],
                    "file_count": fc,
                    "decl_count": int(r["decl_count"] or 0),
                    "primary_domain": (rmeta or {}).get("primary_domain") or "",
                    "tier": (rmeta or {}).get("tier") or "",
                    "description": (rmeta or {}).get("description") or (rmeta or {}).get("notes") or "",
                    "pushed_at": pushed_at,
                    "html_url": (rmeta or {}).get("html_url") or (f"https://github.com/{r['repo']}" if r["repo"] else paper.get("url", "")),
                    "head_sha": (rmeta or {}).get("head_sha") or "",
                    "researchers": [researcher],
                }
            else:
                if not any(x["handle"] == researcher["handle"] for x in grouped[key]["researchers"]):
                    grouped[key]["researchers"].append(researcher)

        items = sorted(
            grouped.values(),
            key=lambda x: (x["pushed_at"] or "", x["file_count"]),
            reverse=True,
        )[:limit]
        return {"follower": fh, "following_count": len(followed), "items": items}

    def get_attributions(self, *, repo: str = "", paper_id: str = "") -> list[dict[str, Any]]:
        """Look up attributed researchers for a given repo and/or paper_id."""
        with self._connect() as conn:
            clauses: list[str] = []
            params: list[Any] = []
            if repo:
                clauses.append("a.repo = ?")
                params.append(repo)
            if paper_id:
                clauses.append("a.paper_id = ?")
                params.append(paper_id)
            if not clauses:
                return []
            rows = conn.execute(
                f"""
                SELECT p.handle, p.display_name, p.avatar_url, p.affiliation, p.claimed, p.verified_level,
                       a.role, a.verified, a.evidence
                FROM proof_attributions a
                JOIN profiles p ON p.handle = a.profile_handle
                WHERE {' OR '.join(clauses)}
                ORDER BY a.verified DESC, p.claimed DESC, p.handle ASC
                """,
                params,
            ).fetchall()
        dedup: dict[str, dict[str, Any]] = {}
        for r in rows:
            h = r["handle"]
            if h not in dedup:
                dedup[h] = {
                    "handle": h,
                    "display_name": r["display_name"] or h,
                    "avatar_url": r["avatar_url"] or "",
                    "affiliation": r["affiliation"] or "",
                    "claimed": bool(r["claimed"]),
                    "verified_level": r["verified_level"],
                    "roles": [r["role"]],
                    "verified": bool(r["verified"]),
                    "evidence": r["evidence"],
                }
            elif r["role"] not in dedup[h]["roles"]:
                dedup[h]["roles"].append(r["role"])
        return list(dedup.values())

    def get_repo_researcher_index(self) -> dict[str, list[dict[str, Any]]]:
        """Compact repo -> researchers map for fast UI badge rendering across 500+ repos."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT a.repo, p.handle, p.display_name, p.avatar_url, a.role, a.verified
                FROM proof_attributions a
                JOIN profiles p ON p.handle = a.profile_handle
                WHERE a.repo != ''
                ORDER BY a.verified DESC, p.claimed DESC, p.handle ASC
                """
            ).fetchall()
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            lst = out.setdefault(r["repo"], [])
            if any(x["handle"] == r["handle"] for x in lst):
                continue
            if len(lst) >= 5:
                continue
            lst.append(
                {
                    "handle": r["handle"],
                    "display_name": r["display_name"] or r["handle"],
                    "avatar_url": r["avatar_url"] or "",
                    "role": r["role"],
                    "verified": bool(r["verified"]),
                }
            )
        return out

    def import_bibtex(self, handle: str, bibtex_text: str, *, session_token: str) -> tuple[bool, str, dict[str, Any]]:
        """Import publications from a Google Scholar / BibTeX export and cross-match against formalized papers."""
        norm = normalize_handle(handle)
        if not norm:
            return False, "Invalid profile handle.", {}
        entries = parse_bibtex_entries(bibtex_text)
        if not entries:
            return False, "No valid BibTeX entries found. Export BibTeX from Google Scholar (Select All → Export → BibTeX) and paste or upload the .bib file.", {}

        now = utcnow_iso()
        papers_idx = self._papers_by_id()
        matched_formalized: list[dict[str, Any]] = []
        stored_pubs: list[dict[str, Any]] = []

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_owner(conn, session_token, norm)
            row = conn.execute("SELECT metrics_json FROM profiles WHERE handle = ?", (norm,)).fetchone()
            if not row:
                return False, f"Profile @{norm} not found.", {}

            for e in entries[:150]:
                aid = e.get("arxiv_id") or ""
                formalized_repo = ""
                if aid and aid in papers_idx:
                    for pentry in papers_idx[aid]:
                        rname = str(pentry.get("repo") or "")
                        fc = int(pentry.get("file_count") or 0)
                        if not formalized_repo:
                            formalized_repo = rname
                        conn.execute(
                            """
                            INSERT INTO proof_attributions
                              (profile_handle, role, repo, path, paper_id, file_count, decl_count, verified, evidence, updated_at)
                            VALUES (?, 'paper_author', ?, '', ?, ?, 0, 0, ?, ?)
                            ON CONFLICT(profile_handle, role, repo, path, paper_id) DO UPDATE SET
                              file_count=MAX(proof_attributions.file_count, excluded.file_count),
                              updated_at=excluded.updated_at
                            """,
                            (norm, rname, aid, fc, f"Google Scholar BibTeX import ({aid})", now),
                        )
                        matched_formalized.append({"paper_id": aid, "repo": rname, "file_count": fc, "title": e["title"]})
                stored_pubs.append(
                    {
                        "title": e["title"],
                        "year": e["year"],
                        "venue": e["venue"],
                        "authors": e["authors"],
                        "arxiv_id": aid,
                        "doi": e["doi"],
                        "url": e["url"] or (f"https://arxiv.org/abs/{aid.split(':', 1)[1]}" if aid.startswith("arXiv:") else ""),
                        "formalized_repo": formalized_repo,
                    }
                )

            try:
                cur_metrics = json.loads(row["metrics_json"] or "{}")
            except Exception:
                cur_metrics = {}
            existing_pubs = cur_metrics.get("imported_publications") or []
            seen_titles = {str(p.get("title") or "").strip().lower() for p in existing_pubs if isinstance(p, dict)}
            merged_pubs = list(existing_pubs)
            for sp in stored_pubs:
                tl = sp["title"].strip().lower()
                if tl and tl not in seen_titles:
                    merged_pubs.append(sp)
                    seen_titles.add(tl)
            merged_pubs.sort(key=lambda x: (bool(x.get("formalized_repo")), str(x.get("year") or "")), reverse=True)
            cur_metrics["imported_publications"] = merged_pubs[:120]
            cur_metrics["works_count"] = max(int(cur_metrics.get("works_count") or 0), len(merged_pubs))

            conn.execute(
                "UPDATE profiles SET metrics_json = ?, updated_at = ? WHERE handle = ?",
                (json.dumps(cur_metrics), now, norm),
            )

        prof = self.get_profile(norm)
        return True, "", {
            "imported_count": len(entries),
            "stored_publications_count": len(merged_pubs),
            "matched_formalized_count": len(matched_formalized),
            "matched_formalized": matched_formalized,
            "profile": prof,
        }

    # --- OAuth 2.0 (GitHub & ORCID) + Session Management ---

    def oauth_providers_status(self) -> dict[str, Any]:
        return {
            "login_key": {"enabled": True, "start_url": "/api/v1/auth/login"},
            "github": {"enabled": False, "start_url": "/api/v1/auth/github"},
            "orcid": {"enabled": False, "start_url": "/api/v1/auth/orcid"},
            "scholar_serpapi": {
                "enabled": bool(os.environ.get("SEARCHAPI_API_KEY") or os.environ.get("SERPAPI_API_KEY")),
            },
            "semanticscholar": {
                "enabled": True,
            },
            "openalex": {
                "enabled": True,
            },
        }

    @staticmethod
    def _new_session(conn: sqlite3.Connection, handle: str, provider: str) -> str:
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires = now + timedelta(days=30)
        conn.execute(
            "INSERT INTO sessions (token_hash, profile_handle, provider, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
            (_hash_token(token), handle, provider, now.strftime("%Y-%m-%dT%H:%M:%SZ"), expires.strftime("%Y-%m-%dT%H:%M:%SZ")),
        )
        return token

    @staticmethod
    def _session(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT profile_handle, provider, token_hash FROM sessions "
            "JOIN profiles ON handle = profile_handle "
            "WHERE token_hash = ? AND expires_at > ? AND claimed = 1",
            (_hash_token(token), utcnow_iso()),
        ).fetchone()

    def _require_owner(self, conn: sqlite3.Connection, token: str, handle: str | None = None) -> str:
        row = self._session(conn, token)
        if not row:
            raise ProfileAuthError("Sign in to manage this profile.")
        if row["provider"] not in _OWNER_SESSIONS:
            raise ProfileAuthError("This older profile needs manual owner verification.", 403)
        if handle is not None and row["profile_handle"] != handle:
            raise ProfileAuthError("This session belongs to a different profile.", 403)
        return row["profile_handle"]

    @staticmethod
    def _legacy_reference(handle: str, token_hash: str) -> str:
        data = f"gigalean:legacy-session:v1:{handle}:{token_hash}"
        return hashlib.sha256(data.encode("utf-8")).hexdigest()[:24]

    def session_status(self, token: str) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute("BEGIN")
            row = self._session(conn, token)
            if not row:
                return {"authenticated": False}
            handle = row["profile_handle"]
            # Old claim sessions could be issued to anyone who knew a profile handle.
            if row["provider"] in _LEGACY_SESSIONS:
                return {
                    "authenticated": False, "can_create_login_key": False, "has_login_key": False,
                    "recovery_required": True, "recovery_handle": handle,
                    "recovery_reference": self._legacy_reference(handle, row["token_hash"]),
                }
            if row["provider"] not in _OWNER_SESSIONS:
                return {"authenticated": False}
            has_key = conn.execute("SELECT 1 FROM login_keys WHERE profile_handle = ?", (handle,)).fetchone()
            profile_row = conn.execute("SELECT * FROM profiles WHERE handle = ?", (handle,)).fetchone()
            profile = self._hydrate_profile_row(conn, profile_row, include_details=True)
        profile["session_provider"] = row["provider"]
        return {
            "authenticated": True,
            "profile": profile,
            "has_login_key": bool(has_key),
            "can_create_login_key": True,
        }

    def approve_legacy_session(self, handle: str, reference: str) -> None:
        """Local operator only. Verify ownership independently before approving the owner's browser."""
        if not re.fullmatch(r"[0-9a-f]{24}", reference):
            raise ValueError("Expected an exact recovery reference.")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT provider, token_hash FROM sessions JOIN profiles ON handle = profile_handle "
                "WHERE handle = ? AND claimed = 1 AND expires_at > ? "
                "AND NOT EXISTS (SELECT 1 FROM login_keys WHERE profile_handle = ?)",
                (handle, utcnow_iso(), handle),
            ).fetchall()
            if not rows or any(row["provider"] not in _LEGACY_SESSIONS for row in rows):
                raise ValueError("No eligible legacy session.")
            matches = [
                row["token_hash"] for row in rows
                if secrets.compare_digest(self._legacy_reference(handle, row["token_hash"]), reference)
            ]
            if len(matches) != 1:
                raise ValueError("Recovery reference did not identify one live legacy session.")
            conn.execute("UPDATE sessions SET provider = 'recovered' WHERE token_hash = ?", (matches[0],))
            conn.execute("DELETE FROM sessions WHERE profile_handle = ? AND token_hash != ?", (handle, matches[0]))

    def logout(self, token: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))

    @staticmethod
    def _backup_email_list(conn: sqlite3.Connection, handle: str) -> dict[str, Any]:
        # Never hydrate public profiles, directory search or exports with this information.
        rows = conn.execute(
            "SELECT id, email, verified_at FROM backup_emails WHERE profile_handle = ? ORDER BY rowid",
            (handle,),
        )
        return {
            "emails": [{"id": r["id"], "email": r["email"], "verified": bool(r["verified_at"])} for r in rows],
            "limit": _BACKUP_EMAIL_LIMIT,
            "email_delivery_enabled": is_email_delivery_configured(),
        }

    def list_backup_emails(self, token: str) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute("BEGIN")
            return self._backup_email_list(conn, self._require_owner(conn, token))

    def _deliver_backup_code(self, email_id: str, handle: str, to_email: str, code: str) -> tuple[bool, str | None]:
        """Deliver a freshly issued verification code; clears cooldown if delivery fails."""
        try:
            send_backup_verification_email(to_email, handle=handle, code=code, email_id=email_id)
            return True, None
        except EmailDeliveryError as exc:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("UPDATE backup_emails SET last_sent_at = NULL WHERE id = ?", (email_id,))
            return False, str(exc)

    def add_backup_email(self, token: str, address: str) -> dict[str, Any]:
        email_id = secrets.token_hex(12)
        send_payload: tuple[str, str, str, str] | None = None
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            handle = self._require_owner(conn, token)
            email = _backup_address(address)
            count, = conn.execute("SELECT count(*) FROM backup_emails WHERE profile_handle = ?", (handle,)).fetchone()
            if count >= _BACKUP_EMAIL_LIMIT:
                raise ProfileAuthError("Remove a backup email before adding another.", 409)
            code_hash: str | None = None
            expires_iso: str | None = None
            last_sent_iso: str | None = None
            if is_email_delivery_configured():
                code = secrets.token_urlsafe(18)
                now_dt = datetime.now(timezone.utc)
                code_hash = _hash_token(code)
                expires_iso = (now_dt + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
                last_sent_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
                send_payload = (email_id, handle, email, code)
            added = conn.execute(
                "INSERT INTO backup_emails(id, profile_handle, email, code_hash, expires_at, last_sent_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(profile_handle, email) DO NOTHING",
                (email_id, handle, email, code_hash, expires_iso, last_sent_iso),
            )
            if not added.rowcount:
                raise ProfileAuthError("This email is already on your profile.", 409)
            result = self._backup_email_list(conn, handle)
        if send_payload is not None:
            sent, err = self._deliver_backup_code(*send_payload)
            result["code_sent"] = sent
            if sent:
                result["sent_to"] = send_payload[2]
            elif err:
                result["delivery_error"] = err
        return result

    def send_backup_email_code(self, token: str, email_id: str, *, cooldown_sec: int = 60) -> dict[str, Any]:
        """Issue and email a fresh 24-hour verification code for a pending backup email."""
        if not is_email_delivery_configured():
            raise ProfileAuthError("Automated email delivery is not configured on this server.", 503)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            handle = self._require_owner(conn, token)
            row = self._backup_email(conn, handle, email_id)
            if row["verified_at"]:
                raise ProfileAuthError("This backup email is already verified.", 409)
            now_dt = datetime.now(timezone.utc)
            last_sent_raw = row["last_sent_at"] if "last_sent_at" in row.keys() else None
            if last_sent_raw and cooldown_sec > 0:
                try:
                    prev_dt = datetime.strptime(str(last_sent_raw), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    wait_left = int(cooldown_sec - (now_dt - prev_dt).total_seconds())
                    if wait_left > 0:
                        raise ProfileAuthError(
                            f"A verification code was just sent. Please wait {wait_left}s before requesting another.",
                            429,
                        )
                except ValueError:
                    pass
            code = secrets.token_urlsafe(18)
            expires_iso = (now_dt + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
            now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute(
                "UPDATE backup_emails SET code_hash = ?, expires_at = ?, last_sent_at = ? WHERE id = ?",
                (_hash_token(code), expires_iso, now_iso, email_id),
            )
            to_email = str(row["email"])
            result = self._backup_email_list(conn, handle)
        sent, err = self._deliver_backup_code(email_id, handle, to_email, code)
        if not sent:
            raise ProfileAuthError(err or "Could not deliver verification email. Please try again.", 502)
        result["code_sent"] = True
        result["sent_to"] = to_email
        return result

    @staticmethod
    def _backup_email(conn: sqlite3.Connection, handle: str, email_id: str) -> sqlite3.Row:
        if not isinstance(email_id, str) or not re.fullmatch(r"[0-9a-f]{24}", email_id):
            raise ProfileAuthError("Invalid backup email reference.", 400)
        row = conn.execute(
            "SELECT * FROM backup_emails WHERE profile_handle = ? AND id = ?", (handle, email_id),
        ).fetchone()
        if not row:
            raise ProfileAuthError("Backup email not found.", 404)
        return row

    def remove_backup_email(self, token: str, email_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            handle = self._require_owner(conn, token)
            self._backup_email(conn, handle, email_id)
            conn.execute("DELETE FROM backup_emails WHERE profile_handle = ? AND id = ?", (handle, email_id))
            return self._backup_email_list(conn, handle)

    def issue_backup_email_code(self, handle: str, email_id: str) -> tuple[str, str]:
        """Operator only. Deliver the code exclusively to the saved destination returned here."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT email FROM backup_emails WHERE id = ? AND profile_handle = ? AND verified_at IS NULL",
                (email_id, handle),
            ).fetchone()
            if not row:
                raise ValueError("No pending backup email with that handle and reference.")
            code = secrets.token_urlsafe(18)
            expires = datetime.now(timezone.utc) + timedelta(hours=24)
            conn.execute(
                "UPDATE backup_emails SET code_hash = ?, expires_at = ? WHERE id = ?",
                (_hash_token(code), expires.strftime("%Y-%m-%dT%H:%M:%SZ"), email_id),
            )
            return row["email"], code

    def verify_backup_email(self, token: str, email_id: str, code: str) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            handle = self._require_owner(conn, token)
            row = self._backup_email(conn, handle, email_id)
            now = utcnow_iso()
            if (
                not row["code_hash"] or not row["expires_at"] or row["expires_at"] <= now
                or not isinstance(code, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{24}", code)
                or not secrets.compare_digest(row["code_hash"], _hash_token(code))
            ):
                raise ProfileAuthError("This code is invalid or expired. Check the latest code or request a new one.", 400)
            conn.execute(
                "UPDATE backup_emails SET verified_at = ?, code_hash = NULL, expires_at = NULL WHERE id = ?",
                (now, email_id),
            )
            return self._backup_email_list(conn, handle)

    def verified_backup_emails(self, handle: str) -> list[str]:
        """Operator-only contact options for independent ownership checks. Never a login credential."""
        with self._connect() as conn:
            return [row["email"] for row in conn.execute(
                "SELECT email FROM backup_emails WHERE profile_handle = ? AND verified_at IS NOT NULL ORDER BY rowid",
                (handle,),
            )]

    @staticmethod
    def _replace_login_key(conn: sqlite3.Connection, handle: str, keep_token: str = "") -> str:
        key = "glk_" + secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO login_keys(profile_handle, key_hash) VALUES (?, ?) "
            "ON CONFLICT(profile_handle) DO UPDATE SET key_hash = excluded.key_hash",
            (handle, _hash_token(key)),
        )
        conn.execute(
            "DELETE FROM sessions WHERE profile_handle = ? AND token_hash != ?",
            (handle, _hash_token(keep_token)),
        )
        return key

    def rotate_login_key(self, token: str) -> dict[str, str]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            handle = self._require_owner(conn, token)
            return {"handle": handle, "login_key": self._replace_login_key(conn, handle, token)}

    def provision_login_key(self, handle: str) -> str:
        """Local operator recovery only. Verify ownership independently before using this method."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM profiles WHERE handle = ? AND claimed = 1", (handle,)).fetchone():
                raise ValueError("Expected an exact, claimed profile handle.")
            return self._replace_login_key(conn, handle)

    def login(self, handle: str, key: str) -> dict[str, Any]:
        handle = normalize_handle(handle)
        with self._connect() as conn:
            # A key rotation must not interleave credential verification and session issuance.
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT key_hash FROM login_keys WHERE profile_handle = ?", (handle,)).fetchone()
            if not row or not secrets.compare_digest(row["key_hash"], _hash_token(key)):
                raise ProfileAuthError("Invalid handle or sign-in key.")
            token = self._new_session(conn, handle, "login_key")
        return {"profile": self.get_profile(handle), "session_token": token}

    def authenticate_credential(self, credential: str | None) -> str | None:
        """Return the claimed profile handle for an active owner session token or `glk_` login key."""
        token = (credential or "").strip()
        if not token:
            return None
        with self._connect() as conn:
            row = self._session(conn, token)
            if row and row["provider"] in _OWNER_SESSIONS:
                return str(row["profile_handle"])
            if token.startswith("glk_"):
                key_hash = _hash_token(token)
                key_row = conn.execute(
                    "SELECT lk.profile_handle, lk.key_hash "
                    "FROM login_keys lk "
                    "JOIN profiles p ON p.handle = lk.profile_handle "
                    "WHERE lk.key_hash = ? AND p.claimed = 1",
                    (key_hash,),
                ).fetchone()
                if key_row and secrets.compare_digest(key_row["key_hash"], key_hash):
                    return str(key_row["profile_handle"])
        return None

    def build_oauth_authorize_url(
        self,
        provider: str,
        *,
        claim_handle: str = "",
        redirect_url: str = "https://gigalean.org",
    ) -> tuple[bool, str]:
        if redirect_url not in _OAUTH_REDIRECTS:
            return False, "Invalid OAuth redirect origin."
        api_origin = os.environ.get("GIGALEAN_PUBLIC_API_URL", "https://api.gigalean.org").rstrip("/")
        state = secrets.token_urlsafe(24)
        now = utcnow_iso()

        if provider == "github":
            cid = os.environ.get("GITHUB_OAUTH_CLIENT_ID", "").strip()
            csec = os.environ.get("GITHUB_OAUTH_CLIENT_SECRET", "").strip()
            if not cid or not csec:
                return False, "GitHub OAuth is not configured on this API instance (set GITHUB_OAUTH_CLIENT_ID and GITHUB_OAUTH_CLIENT_SECRET)."
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO oauth_states (state, provider, claim_handle, redirect_url, created_at) VALUES (?, 'github', ?, ?, ?)",
                    (state, normalize_handle(claim_handle), redirect_url, now),
                )
            qs = urllib.parse.urlencode(
                {
                    "client_id": cid,
                    "redirect_uri": f"{api_origin}/api/v1/auth/github/callback",
                    "scope": "read:user user:email",
                    "state": state,
                }
            )
            return True, f"https://github.com/login/oauth/authorize?{qs}"

        if provider == "orcid":
            cid = os.environ.get("ORCID_OAUTH_CLIENT_ID", "").strip()
            csec = os.environ.get("ORCID_OAUTH_CLIENT_SECRET", "").strip()
            if not cid or not csec:
                return False, "ORCID OAuth is not configured on this API instance (set ORCID_OAUTH_CLIENT_ID and ORCID_OAUTH_CLIENT_SECRET)."
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO oauth_states (state, provider, claim_handle, redirect_url, created_at) VALUES (?, 'orcid', ?, ?, ?)",
                    (state, normalize_handle(claim_handle), redirect_url, now),
                )
            qs = urllib.parse.urlencode(
                {
                    "client_id": cid,
                    "response_type": "code",
                    "scope": "/authenticate",
                    "redirect_uri": f"{api_origin}/api/v1/auth/orcid/callback",
                    "state": state,
                }
            )
            return True, f"https://orcid.org/oauth/authorize?{qs}"

        return False, f"Unsupported OAuth provider: {provider}"

    def complete_oauth_callback(self, provider: str, code: str, state: str) -> tuple[bool, str, dict[str, Any]]:
        if not code or not state:
            return False, "Missing OAuth code or state.", {}
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            st = conn.execute(
                "SELECT provider, claim_handle, redirect_url FROM oauth_states WHERE state = ? AND provider = ? "
                "AND created_at > strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-10 minutes')",
                (state, provider),
            ).fetchone()
            if not st:
                return False, "Invalid or expired OAuth state.", {}
            conn.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
            claim_handle = st["claim_handle"] or ""
            redirect_url = st["redirect_url"] or "https://gigalean.org"
            if redirect_url not in _OAUTH_REDIRECTS:
                return False, "Invalid OAuth redirect origin.", {}

        api_origin = os.environ.get("GIGALEAN_PUBLIC_API_URL", "https://api.gigalean.org").rstrip("/")

        if provider == "github":
            tok_resp = _http_post_form_json(
                "https://github.com/login/oauth/access_token",
                {
                    "client_id": os.environ.get("GITHUB_OAUTH_CLIENT_ID", ""),
                    "client_secret": os.environ.get("GITHUB_OAUTH_CLIENT_SECRET", ""),
                    "code": code,
                    "redirect_uri": f"{api_origin}/api/v1/auth/github/callback",
                },
            )
            access_token = (tok_resp or {}).get("access_token")
            if not access_token:
                return False, "GitHub OAuth token exchange failed.", {}
            user = _http_get_json(
                "https://api.github.com/user",
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/vnd.github+json"},
            )
            if not user or not user.get("login"):
                return False, "Could not fetch GitHub user profile.", {}
            login = str(user["login"])
            target_handle = claim_handle or normalize_handle(login)
            ok, errs, res = self.create_or_claim_profile(
                {
                    "handle": target_handle,
                    "display_name": user.get("name") or login,
                    "bio": user.get("bio") or "",
                    "affiliation": str(user.get("company") or "").lstrip("@"),
                    "location": user.get("location") or "",
                    "avatar_url": user.get("avatar_url") or "",
                    "website": user.get("blog") or "",
                    "github": login,
                    "x": user.get("twitter_username") or "",
                },
                verified_provider="github",
                auto_enrich=True,
            )
            if not ok or not res:
                return False, "; ".join(errs), {}
            return True, "", {"handle": target_handle, "token": res["session_token"], "redirect_url": redirect_url}

        if provider == "orcid":
            tok_resp = _http_post_form_json(
                "https://orcid.org/oauth/token",
                {
                    "client_id": os.environ.get("ORCID_OAUTH_CLIENT_ID", ""),
                    "client_secret": os.environ.get("ORCID_OAUTH_CLIENT_SECRET", ""),
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": f"{api_origin}/api/v1/auth/orcid/callback",
                },
            )
            orcid_id = _parse_orcid((tok_resp or {}).get("orcid") or "")
            if not orcid_id:
                return False, "ORCID OAuth token exchange failed.", {}
            name = str((tok_resp or {}).get("name") or "")
            target_handle = claim_handle or normalize_handle(name) or normalize_handle(f"orcid-{orcid_id}")
            ok, errs, res = self.create_or_claim_profile(
                {
                    "handle": target_handle,
                    "display_name": name or target_handle,
                    "orcid": orcid_id,
                },
                verified_provider="orcid",
                auto_enrich=True,
            )
            if not ok or not res:
                return False, "; ".join(errs), {}
            return True, "", {"handle": target_handle, "token": res["session_token"], "redirect_url": redirect_url}

        return False, f"Unsupported provider: {provider}", {}
