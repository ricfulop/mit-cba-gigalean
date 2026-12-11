"""High-performance production ASGI server for MIT CBA GigaLean (https://api.gigalean.org).

Designed for multi-worker Uvicorn (uvloop + httptools) on Fly.io behind Cloudflare CDN:
- Per-worker persistent read-only SQLite FTS5 connection with 256 MiB mmap_size + 64 MiB page cache
- In-memory LRU caches for SHA-pinned declaration slicing, imports, and megatheorem audits
- Cloudflare-friendly Cache-Control + CORS headers
- Full Streamable HTTP MCP 2025-11-25 (/mcp/v1), REST (/api/v1/*), HEAD /health, and proof submissions
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import mimetypes
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, quote, unquote

from .common import github_blob_url, raw_github_url, read_json, utcnow_iso, write_json
from .lean_to_english import translate_declarations, translate_lean
from .mcp_server import GigaLeanMCPCore, MCP_PROTOCOL_VERSION, MCP_TOOLS, SERVER_INFO
from .submissions import audit_lean_code, list_submissions, render_formalization_yaml, save_submission

REPO_ROOT = Path(os.environ.get("GIGALEAN_ROOT", Path(__file__).resolve().parent.parent)).resolve()
MIRROR_ROOT = os.environ.get("GIGALEAN_MIRROR_ROOT") or None
MAX_POST_BYTES = int(os.environ.get("GIGALEAN_MAX_POST_BYTES", str(512 * 1024)))
DECL_CACHE_MAX = int(os.environ.get("GIGALEAN_DECL_CACHE_MAX", "2048"))
MAX_QUERY_CHARS = int(os.environ.get("GIGALEAN_MAX_QUERY_CHARS", "300"))
MAX_LIMIT = int(os.environ.get("GIGALEAN_MAX_LIMIT", "100"))
MAX_OFFSET = int(os.environ.get("GIGALEAN_MAX_OFFSET", "2000"))


class TieredRateLimiter:
    """In-memory bounded-LRU token-bucket rate limiter with OpenResearch-friendly defaults.

    Tiers:
    - exempt: /health, /api/v1/health, OPTIONS
    - api_key: callers presenting a valid X-GigaLean-Key (or Bearer key in GIGALEAN_API_KEYS)
               or coming from an IP in GIGALEAN_ALLOWLIST_IPS
    - read: GET APIs, search, typesearch, POST /mcp/v1 (generous: 180 req/min, burst 60)
    - vbm: POST /api/v1/vbm/register (OpenResearch provenance: 60 req/min, burst 20)
    - write: POST/DELETE profile/enrichment/submission endpoints (strict: 12 req/min, burst 6)
    """

    MAX_BUCKETS = 10000

    def __init__(self) -> None:
        self.enabled = os.environ.get("GIGALEAN_RATE_LIMIT_ENABLED", "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )
        self.api_keys = {
            k.strip() for k in os.environ.get("GIGALEAN_API_KEYS", "").split(",") if k.strip()
        }
        self.allowlist_ips = {
            ip.strip() for ip in os.environ.get("GIGALEAN_ALLOWLIST_IPS", "").split(",") if ip.strip()
        }
        self.tiers: dict[str, tuple[float, float]] = {
            "read": (
                max(1.0, float(os.environ.get("GIGALEAN_RATE_LIMIT_READ_RPM", "180") or "180")),
                max(1.0, float(os.environ.get("GIGALEAN_RATE_LIMIT_READ_BURST", "60") or "60")),
            ),
            "vbm": (
                max(1.0, float(os.environ.get("GIGALEAN_RATE_LIMIT_VBM_RPM", "60") or "60")),
                max(1.0, float(os.environ.get("GIGALEAN_RATE_LIMIT_VBM_BURST", "20") or "20")),
            ),
            "write": (
                max(1.0, float(os.environ.get("GIGALEAN_RATE_LIMIT_WRITE_RPM", "12") or "12")),
                max(1.0, float(os.environ.get("GIGALEAN_RATE_LIMIT_WRITE_BURST", "6") or "6")),
            ),
            "api_key": (
                max(10.0, float(os.environ.get("GIGALEAN_RATE_LIMIT_APIKEY_RPM", "1200") or "1200")),
                max(10.0, float(os.environ.get("GIGALEAN_RATE_LIMIT_APIKEY_BURST", "200") or "200")),
            ),
        }
        self._lock = threading.Lock()
        self._buckets: OrderedDict[tuple[str, str], tuple[float, float]] = OrderedDict()

    @staticmethod
    def classify_tier(method: str, path: str) -> str:
        norm = path.rstrip("/") or "/"
        if method == "OPTIONS" or norm in {"/health", "/api/v1/health"}:
            return "exempt"
        if method == "POST" and norm == "/api/v1/vbm/register":
            return "vbm"
        if method == "POST" and norm in {"/mcp", "/mcp/v1", "/api/v1/audit-lean", "/api/v1/translate"}:
            return "read"
        if method in {"POST", "DELETE", "PUT", "PATCH"} and norm.startswith("/api/v1/"):
            return "write"
        if norm.startswith("/api/") or norm in {"/mcp", "/mcp/v1"}:
            return "read"
        return "exempt"

    def check(
        self,
        *,
        client_ip: str,
        method: str,
        path: str,
        api_key: str = "",
        cost: float = 1.0,
    ) -> tuple[bool, dict[str, Any]]:
        tier = self.classify_tier(method, path)
        if not self.enabled or tier == "exempt":
            return True, {"tier": "exempt", "limit": 0, "remaining": 0, "retry_after": 0}

        identity = client_ip or "unknown"
        if api_key and api_key in self.api_keys:
            tier = "api_key"
            identity = f"key:{api_key[:12]}"
        elif client_ip and client_ip in self.allowlist_ips:
            tier = "api_key"
            identity = f"allow:{client_ip}"

        rpm, burst = self.tiers[tier]
        refill_per_sec = rpm / 60.0
        now = time.monotonic()
        bkey = (tier, identity)

        with self._lock:
            prev = self._buckets.get(bkey)
            if prev is None:
                tokens = burst
                last_ts = now
            else:
                tokens, last_ts = prev
                tokens = min(burst, tokens + max(0.0, now - last_ts) * refill_per_sec)
                self._buckets.move_to_end(bkey)

            allowed = tokens >= cost
            if allowed:
                tokens -= cost
                retry_after = 0
            else:
                deficit = max(0.0, cost - tokens)
                retry_after = max(1, int(deficit / max(refill_per_sec, 1e-6)) + 1)

            self._buckets[bkey] = (tokens, now)
            while len(self._buckets) > self.MAX_BUCKETS:
                self._buckets.popitem(last=False)

        return allowed, {
            "tier": tier,
            "limit": int(rpm),
            "remaining": max(0, int(tokens)),
            "retry_after": retry_after,
            "reset_sec": max(1, int((burst - tokens) / max(refill_per_sec, 1e-6))) if tokens < burst else 0,
        }


def _extract_client_ip(scope: dict[str, Any], header_val: Callable[[bytes], str]) -> str:
    cf_ip = header_val(b"cf-connecting-ip")
    if cf_ip:
        return cf_ip
    fly_ip = header_val(b"fly-client-ip")
    if fly_ip:
        return fly_ip
    xff = header_val(b"x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    client = scope.get("client")
    if isinstance(client, (list, tuple)) and client:
        return str(client[0])
    return "unknown"


def _clamp_int(raw: str | None, default: int, lo: int, hi: int) -> int:
    try:
        val = int(raw if raw is not None and str(raw).strip() != "" else default)
    except (TypeError, ValueError):
        val = default
    return max(lo, min(val, hi))

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def _sanitize_fts_query(query: str) -> str:
    tokens = _TOKEN_RE.findall(query)
    if not tokens:
        return '""'
    parts = [f'"{tok}"*' if len(tok) >= 3 else f'"{tok}"' for tok in tokens]
    return " AND ".join(parts)


class _LRUCache:
    def __init__(self, maxsize: int = 2048) -> None:
        self.maxsize = maxsize
        self._data: OrderedDict[Any, Any] = OrderedDict()

    def get(self, key: Any) -> Any | None:
        if key not in self._data:
            return None
        self._data.move_to_end(key)
        return self._data[key]

    def set(self, key: Any, value: Any) -> None:
        self._data[key] = value
        self._data.move_to_end(key)
        if len(self._data) > self.maxsize:
            self._data.popitem(last=False)


class DeclAutoSyncManager:
    """Self-healing background supervisor that keeps `gigalean_decls.db` synced on boot.

    Uses a non-blocking OS `flock` so only one worker launches the indexer even under
    multi-worker `uvicorn` (`WEB_CONCURRENCY > 1`). Prioritizes brand-new unindexed repos
    before SHA-updated repos and runs in a nice(10) child subprocess to avoid Python GIL
    contention with live API/MCP traffic.
    """

    def __init__(self, repo_root: Path, decls_db_path: Path) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.decls_db_path = Path(decls_db_path).resolve()
        self.state_dir = self.decls_db_path.parent
        self.lock_path = self.state_dir / ".decl_autosync.lock"
        self.state_path = self.state_dir / ".decl_autosync_state.json"
        self.log_path = self.state_dir / "decl_autosync.log"
        self.tmp_dir = self.state_dir / "tmp"
        self.enabled = os.environ.get("GIGALEAN_AUTO_SYNC_DECLS", "0").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        self.workers = max(1, min(int(os.environ.get("GIGALEAN_AUTO_SYNC_WORKERS", "2") or "2"), 8))
        self.startup_delay_sec = max(
            0.0, float(os.environ.get("GIGALEAN_AUTO_SYNC_STARTUP_DELAY_SEC", "15") or "15")
        )
        self.clone_timeout = max(
            60, int(os.environ.get("GIGALEAN_AUTO_SYNC_CLONE_TIMEOUT", "900") or "900")
        )
        self._lock_fh: Any = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

    def _write_state(self, payload: dict[str, Any]) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            write_json(self.state_path, payload)
        except Exception:
            pass

    @staticmethod
    def _pid_alive(pid: int | None) -> bool:
        if not pid or pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def start(self) -> bool:
        """Attempt to claim the leader lock and start the background declaration sync thread."""
        if not self.enabled:
            return False
        script_path = self.repo_root / "scripts" / "build_decl_index.py"
        if not script_path.is_file():
            return False
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            self.tmp_dir.mkdir(parents=True, exist_ok=True)
            fh = self.lock_path.open("a+", encoding="utf-8")
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                fh.close()
                return False
            self._lock_fh = fh
        except Exception:
            return False

        self._stop_evt.clear()
        self._thread = threading.Thread(
            target=self._run_supervisor,
            name="gigalean-decl-autosync",
            daemon=True,
        )
        self._thread.start()
        return True

    def _run_supervisor(self) -> None:
        script_path = self.repo_root / "scripts" / "build_decl_index.py"
        if self.startup_delay_sec > 0 and self._stop_evt.wait(self.startup_delay_sec):
            self._release_lock()
            return

        started_at = utcnow_iso()
        cmd = [
            sys.executable,
            "-P",
            "-u",
            str(script_path),
            "--root",
            str(self.repo_root),
            "--all",
            "--incremental",
            "--clean-tmp",
            "--nice",
            "10",
            "--db-path",
            str(self.decls_db_path),
            "--max-workers",
            str(self.workers),
            "--clone-timeout",
            str(self.clone_timeout),
        ]
        env = dict(os.environ)
        env["TMPDIR"] = str(self.tmp_dir)
        env["PYTHONPATH"] = str(self.repo_root)

        exit_code: int | None = None
        try:
            with self.log_path.open("wb") as log_fh:
                self._proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.repo_root),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log_fh,
                    stderr=subprocess.STDOUT,
                )
                self._write_state(
                    {
                        "enabled": True,
                        "running": True,
                        "pid": self._proc.pid,
                        "workers": self.workers,
                        "started_at_utc": started_at,
                        "finished_at_utc": None,
                        "exit_code": None,
                        "db_path": str(self.decls_db_path),
                    }
                )
                exit_code = self._proc.wait()
        except Exception as exc:
            exit_code = -1
            try:
                with self.log_path.open("a", encoding="utf-8") as log_fh:
                    log_fh.write(f"\n[autosync-error] {exc}\n")
            except Exception:
                pass
        finally:
            pid = self._proc.pid if self._proc is not None else None
            self._proc = None
            self._write_state(
                {
                    "enabled": True,
                    "running": False,
                    "pid": pid,
                    "workers": self.workers,
                    "started_at_utc": started_at,
                    "finished_at_utc": utcnow_iso(),
                    "exit_code": exit_code,
                    "db_path": str(self.decls_db_path),
                }
            )
            self._release_lock()

    def _release_lock(self) -> None:
        fh = self._lock_fh
        self._lock_fh = None
        if fh is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                fh.close()
            except Exception:
                pass

    def stop(self) -> None:
        self._stop_evt.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._release_lock()

    def status(self) -> dict[str, Any]:
        doc = read_json(self.state_path, {}) if self.state_path.is_file() else {}
        if not isinstance(doc, dict):
            doc = {}
        pid = doc.get("pid")
        running = bool(doc.get("running")) and self._pid_alive(int(pid) if isinstance(pid, int) else None)
        tail: list[str] = []
        if self.log_path.is_file():
            try:
                with self.log_path.open("rb") as fh:
                    fh.seek(0, os.SEEK_END)
                    size = fh.tell()
                    fh.seek(max(0, size - 4096))
                    lines = fh.read().decode("utf-8", errors="replace").splitlines()
                    tail = [ln.strip() for ln in lines if ln.strip()][-5:]
            except Exception:
                pass
        return {
            "enabled": self.enabled,
            "running": running,
            "pid": pid if running else None,
            "workers": int(doc.get("workers") or self.workers),
            "started_at_utc": doc.get("started_at_utc"),
            "finished_at_utc": doc.get("finished_at_utc"),
            "exit_code": doc.get("exit_code"),
            "log_tail": tail,
        }


class ProductionGigaLeanRuntime:
    """Hot-memory FTS5 reader + cached declaration/metadata dispatcher for ASGI workers."""

    def __init__(self, repo_root: Path = REPO_ROOT, mirror_root: str | None = MIRROR_ROOT) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.core = GigaLeanMCPCore(self.repo_root, mirror_root=mirror_root)
        self.db_path = self.core.env._ensure_db()
        self._ro_conn: sqlite3.Connection | None = None
        self._decl_cache = _LRUCache(DECL_CACHE_MAX)
        self._imp_cache = _LRUCache(DECL_CACHE_MAX)
        self._mega_cache = _LRUCache(DECL_CACHE_MAX)

        # Pre-load hot read-only JSON snapshots in RAM
        self._summary_bytes = self._encode_json(self.core.env.stats())
        self._domains_bytes = self._encode_json({"domains": self.core.env.domains()})
        self._repos_by_name = self.core.env._repo_map()
        self._trending_cache: tuple[float, dict[str, Any]] | None = None
        self._ts_stats_cache: dict[bool, tuple[float, dict[str, Any]]] = {}
        self.rate_limiter = TieredRateLimiter()
        self.decl_autosync = DeclAutoSyncManager(self.repo_root, self.core.loogle.db_path)
        self._mcp_info_bytes = self._encode_json(
            {
                "name": SERVER_INFO["name"],
                "version": SERVER_INFO["version"],
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "transport": "streamable-http",
                "tools": [t["name"] for t in MCP_TOOLS],
                "docs": "https://gigalean.org/#mcp",
            }
        )

    def get_trending(
        self,
        *,
        category: str | None = None,
        domain: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        tpath = self.repo_root / "api" / "trending.json"
        mtime = tpath.stat().st_mtime if tpath.is_file() else -1.0
        if self._trending_cache is None or self._trending_cache[0] != mtime:
            doc = read_json(tpath, {}) if tpath.is_file() else {}
            if not isinstance(doc, dict):
                doc = {}
            self._trending_cache = (mtime, doc)
        doc = self._trending_cache[1]
        lim = max(1, min(int(limit or 25), 100))
        dom_filter = (domain or "").strip().lower()

        def _filter(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            out = items
            if dom_filter:
                out = [x for x in out if str(x.get("domain") or "").lower() == dom_filter]
            return out[:lim]

        overall = _filter(list(doc.get("overall") or []))
        stars = _filter(list(doc.get("stars") or []))
        proofs = _filter(list(doc.get("proofs") or []))
        res: dict[str, Any] = {
            "generated_at_utc": doc.get("generated_at_utc", ""),
            "window_24h_hours": doc.get("window_24h_hours", 0.0),
            "window_long_hours": doc.get("window_long_hours", 0.0),
            "snapshots_analyzed": doc.get("snapshots_analyzed", 0),
            "total_repos_scored": doc.get("total_repos_scored", 0),
            "hn_matches": doc.get("hn_matches", 0),
            "methodology": doc.get("methodology", ""),
            "overall": overall,
            "stars": stars,
            "proofs": proofs,
        }
        if category:
            cat = category.strip().lower()
            if cat in {"overall", "stars", "proofs"}:
                res["category"] = cat
                res["items"] = res[cat]
        return res

    @staticmethod
    def _encode_json(obj: Any) -> bytes:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def _get_ro_conn(self) -> sqlite3.Connection:
        if self._ro_conn is None:
            uri = f"file:{self.db_path}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
            conn.execute("PRAGMA query_only = ON;")
            conn.execute("PRAGMA mmap_size = 268435456;")  # 256 MiB memory-mapped I/O
            conn.execute("PRAGMA cache_size = -65536;")    # 64 MiB page cache per worker
            conn.execute("PRAGMA temp_store = MEMORY;")
            self._ro_conn = conn
        return self._ro_conn

    def typesearch_stats_cached(self, *, include_repos: bool = False) -> dict[str, Any]:
        """Cache `/api/v1/typesearch/stats` in RAM for 30s while keeping `auto_sync` live."""
        ttl = 30.0
        now = time.monotonic()
        cached = self._ts_stats_cache.get(include_repos)
        if cached is not None and (now - cached[0]) < ttl:
            out = dict(cached[1])
        else:
            fresh = self.core.loogle.index_stats(include_repos=include_repos)
            if int(fresh.get("decl_count") or 0) == 0 and cached is not None and int(cached[1].get("decl_count") or 0) > 0:
                out = dict(cached[1])
            else:
                self._ts_stats_cache[include_repos] = (now, fresh)
                out = dict(fresh)
        out["auto_sync"] = self.decl_autosync.status()
        return out

    def search_fast(
        self,
        query: str,
        *,
        domain: str | None = None,
        repo: str | None = None,
        assistant: str | None = None,
        tier: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        fts_expr = _sanitize_fts_query(query)
        clauses = ["files_fts MATCH ?"]
        params: list[Any] = [fts_expr]
        if domain:
            clauses.append("domain = ?")
            params.append(domain)
        if repo:
            clauses.append("repo = ?")
            params.append(repo)
        if assistant:
            clauses.append("assistant = ?")
            params.append(assistant)
        if tier:
            clauses.append("tier = ?")
            params.append(tier)
        params.append(max(1, min(MAX_LIMIT, int(limit))))

        sql = (
            "SELECT repo, path, module, ext, domain, subarea, paper_id, tier, assistant, bm25(files_fts) AS rank "
            f"FROM files_fts WHERE {' AND '.join(clauses)} ORDER BY rank LIMIT ?"
        )
        conn = self._get_ro_conn()
        timeout_sec = max(0.2, float(os.environ.get("GIGALEAN_SQLITE_QUERY_TIMEOUT_SEC", "3.0") or "3.0"))
        deadline = time.monotonic() + timeout_sec
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            rows = []
        finally:
            conn.set_progress_handler(None, 0)
        rmap = self._repos_by_name
        results: list[dict[str, Any]] = []
        for r_name, path, module, ext, dom, sub, pid, t, a, rank in rows:
            rmeta = rmap.get(r_name, {})
            sha = rmeta.get("head_sha") or rmeta.get("default_branch", "main")
            results.append(
                {
                    "repo": r_name,
                    "path": path,
                    "module": module,
                    "ext": ext,
                    "domain": dom,
                    "subarea": sub,
                    "paper_id": pid or None,
                    "tier": t,
                    "assistant": a,
                    "head_sha": sha,
                    "rank": round(float(rank), 4),
                    "blob_url": github_blob_url(r_name, sha, path),
                    "raw_url": raw_github_url(r_name, sha, path),
                }
            )
        return results

    def papers_fast(self, query: str = "", *, domain: str | None = None, limit: int = 25) -> list[dict[str, Any]]:
        conn = self._get_ro_conn()
        clauses: list[str] = []
        params: list[Any] = []
        if query.strip():
            clauses.append("papers_fts MATCH ?")
            params.append(_sanitize_fts_query(query))
        if domain:
            clauses.append("primary_domain = ?")
            params.append(domain)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "ORDER BY bm25(papers_fts)" if query.strip() else "ORDER BY CAST(file_count AS INTEGER) DESC"
        params.append(max(1, min(100, int(limit))))
        sql = (
            "SELECT paper_id, repo, primary_domain, subarea, file_count, url "
            f"FROM papers_fts {where} {order} LIMIT ?"
        )
        rows = conn.execute(sql, params).fetchall()
        return [
            {
                "paper_id": pid,
                "repo": repo,
                "primary_domain": dom,
                "subarea": sub,
                "file_count": int(fc),
                "url": url,
            }
            for pid, repo, dom, sub, fc, url in rows
        ]

    def read_decls_cached(self, repo: str, path: str) -> dict[str, Any]:
        sha = (self._repos_by_name.get(repo) or {}).get("head_sha") or "main"
        key = (repo, path, sha)
        hit = self._decl_cache.get(key)
        if hit is not None:
            return hit
        res = self.core.env.read_decls(repo, path)
        self._decl_cache.set(key, res)
        return res

    def imports_cached(self, repo: str, path: str) -> dict[str, Any]:
        sha = (self._repos_by_name.get(repo) or {}).get("head_sha") or "main"
        key = (repo, path, sha)
        hit = self._imp_cache.get(key)
        if hit is not None:
            return hit
        res = self.core.env.imports(repo, path)
        self._imp_cache.set(key, res)
        return res

    def megatheorems_cached(self, repo: str, path: str) -> dict[str, Any]:
        sha = (self._repos_by_name.get(repo) or {}).get("head_sha") or "main"
        key = (repo, path, sha)
        hit = self._mega_cache.get(key)
        if hit is not None:
            return hit
        res = self.core.env.megatheorems(repo, path)
        self._mega_cache.set(key, res)
        return res


_CORS_HEADERS: list[tuple[bytes, bytes]] = [
    (b"access-control-allow-origin", b"*"),
    (b"access-control-allow-methods", b"GET, HEAD, POST, DELETE, OPTIONS"),
    (b"access-control-allow-headers", b"Content-Type, Authorization, X-GigaLean-Handle, X-GigaLean-Key, Mcp-Session-Id, MCP-Protocol-Version"),
    (b"x-content-type-options", b"nosniff"),
]


async def _send_bytes(
    send: Callable[[dict[str, Any]], Awaitable[None]],
    status: int,
    body: bytes,
    content_type: bytes = b"application/json; charset=utf-8",
    cache_control: bytes = b"no-store",
    head_only: bool = False,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    headers = [
        (b"content-type", content_type),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"cache-control", cache_control),
        *_CORS_HEADERS,
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": b"" if head_only else body, "more_body": False})


async def _read_body(receive: Callable[[], Awaitable[dict[str, Any]]], max_bytes: int = MAX_POST_BYTES) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        msg = await receive()
        if msg["type"] != "http.request":
            continue
        chunk = msg.get("body", b"")
        total += len(chunk)
        if total > max_bytes:
            raise ValueError("Payload too large")
        if chunk:
            chunks.append(chunk)
        if not msg.get("more_body", False):
            break
    return b"".join(chunks)


def create_asgi_app(repo_root: Path | str = REPO_ROOT, mirror_root: str | None = MIRROR_ROOT):
    """Create a production ASGI 3.0 application for GigaLean."""
    runtime = ProductionGigaLeanRuntime(Path(repo_root), mirror_root=mirror_root)

    async def asgi_app(
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    # Warm the read-only FTS5 connection on worker boot & resume incremental decl sync
                    runtime._get_ro_conn()
                    runtime.decl_autosync.start()
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    runtime.decl_autosync.stop()
                    if runtime._ro_conn is not None:
                        runtime._ro_conn.close()
                        runtime._ro_conn = None
                    await send({"type": "lifespan.shutdown.complete"})
                    return
            return

        if scope["type"] != "http":
            return

        method: str = scope["method"].upper()
        path: str = scope.get("path", "/")
        qs = parse_qs(scope.get("query_string", b"").decode("utf-8", errors="replace"))
        head_only = method == "HEAD"

        def q1(key: str, default: str | None = None) -> str | None:
            vals = qs.get(key)
            return vals[0] if vals else default

        def header_val(name_lower: bytes) -> str:
            for hk, hv in scope.get("headers") or ():
                if hk.lower() == name_lower:
                    return hv.decode("utf-8", errors="ignore").strip()
            return ""

        def bearer_token() -> str:
            auth = header_val(b"authorization")
            if auth.lower().startswith("bearer "):
                return auth[7:].strip()
            return ""

        def resolve_actor_handle(payload: dict[str, Any] | None = None) -> str:
            tok = bearer_token()
            if tok:
                sp = runtime.core.profiles.get_session_profile(tok)
                if sp:
                    return str(sp["handle"])
            if payload and payload.get("follower"):
                return str(payload["follower"])
            if q1("follower"):
                return str(q1("follower"))
            hdr_h = header_val(b"x-gigalean-handle")
            if hdr_h:
                return hdr_h
            return ""

        if method == "OPTIONS":
            await _send_bytes(send, 204, b"", b"text/plain", b"public, max-age=86400", head_only=True)
            return

        # Tiered per-IP / API-key rate limiting (exempts /health & /api/v1/health; generous for OpenResearch)
        client_ip = _extract_client_ip(scope, header_val)
        req_api_key = header_val(b"x-gigalean-key") or bearer_token()
        rl_ok, rl_meta = runtime.rate_limiter.check(
            client_ip=client_ip,
            method=method,
            path=path,
            api_key=req_api_key,
        )
        rl_headers: list[tuple[bytes, bytes]] = []
        if rl_meta.get("tier") != "exempt" and rl_meta.get("limit"):
            rl_headers = [
                (b"x-ratelimit-limit", str(rl_meta["limit"]).encode("ascii")),
                (b"x-ratelimit-remaining", str(rl_meta["remaining"]).encode("ascii")),
                (b"x-ratelimit-tier", str(rl_meta["tier"]).encode("ascii")),
            ]
        if not rl_ok:
            retry_after = int(rl_meta.get("retry_after") or 1)
            await _send_bytes(
                send,
                429,
                runtime._encode_json(
                    {
                        "error": "Rate limit exceeded. Slow down or pass an X-GigaLean-Key header; for bulk downloads use https://gigalean.org/api/ and /index/ static CDN shards.",
                        "tier": rl_meta.get("tier"),
                        "retry_after_sec": retry_after,
                    }
                ),
                extra_headers=[*rl_headers, (b"retry-after", str(retry_after).encode("ascii"))],
                head_only=head_only,
            )
            return

        orig_send = send

        async def send_with_rl(message: dict[str, Any]) -> None:
            if rl_headers and message.get("type") == "http.response.start":
                hdrs = list(message.get("headers") or [])
                hdrs.extend(rl_headers)
                message = {**message, "headers": hdrs}
            await orig_send(message)

        send = send_with_rl

        if method == "DELETE":
            norm_path = path.rstrip("/")
            m_unfollow = re.fullmatch(r"/api/v1/profiles/([^/]+)/follow", norm_path)
            if m_unfollow:
                target_h = unquote(m_unfollow.group(1))
                actor = resolve_actor_handle()
                ok, err, res = await asyncio.to_thread(runtime.core.profiles.unfollow, actor, target_h)
                if not ok:
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": err}))
                    return
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **res}))
                return
            await _send_bytes(send, 404, runtime._encode_json({"error": f"Unknown DELETE route: {path}"}))
            return

        if method == "POST":
            norm_path = path.rstrip("/")
            try:
                raw_body = await _read_body(receive)
                payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except ValueError as exc:
                await _send_bytes(send, 413, runtime._encode_json({"error": str(exc)}))
                return
            except Exception as exc:
                await _send_bytes(send, 400, runtime._encode_json({"error": f"Invalid JSON: {exc}"}))
                return

            if norm_path in {"/mcp", "/mcp/v1"}:
                if isinstance(payload, list):
                    max_batch = max(1, int(os.environ.get("GIGALEAN_MCP_MAX_BATCH", "20") or "20"))
                    if len(payload) > max_batch:
                        await _send_bytes(
                            send,
                            400,
                            runtime._encode_json(
                                {
                                    "jsonrpc": "2.0",
                                    "id": None,
                                    "error": {
                                        "code": -32600,
                                        "message": f"Batch size {len(payload)} exceeds maximum allowed ({max_batch}).",
                                    },
                                }
                            ),
                        )
                        return
                    responses = [
                        r
                        for r in (await asyncio.to_thread(runtime.core.handle_jsonrpc, item) for item in payload)
                        if r is not None
                    ]
                    await _send_bytes(send, 200, runtime._encode_json(responses))
                    return
                resp = await asyncio.to_thread(runtime.core.handle_jsonrpc, payload)
                if resp is None:
                    await _send_bytes(send, 202, b"", b"application/json", b"no-store", head_only=True)
                    return
                await _send_bytes(send, 200, runtime._encode_json(resp))
                return

            if norm_path == "/api/v1/submissions":
                ok, errors, record = await asyncio.to_thread(save_submission, runtime.repo_root, payload)
                if not ok:
                    await _send_bytes(send, 422, runtime._encode_json({"ok": False, "errors": errors, "submission": record}))
                    return
                await _send_bytes(
                    send,
                    201,
                    runtime._encode_json(
                        {"ok": True, "submission": record, "formalization_yaml": render_formalization_yaml(record)}
                    ),
                )
                return

            if norm_path == "/api/v1/audit-lean":
                code = str(payload.get("lean_code") or "")
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, "audit": audit_lean_code(code)}))
                return

            if norm_path == "/api/v1/translate":
                reg = str(payload.get("register") or "est")
                md = str(payload.get("mode") or "declaration")
                src = str(payload.get("source") or "").strip()
                if src:
                    res = translate_lean(src, register=reg, mode=md)
                    await _send_bytes(send, 200 if res.get("ok") else 422, runtime._encode_json(res))
                    return
                repo = str(payload.get("repo") or "").strip()
                fpath = str(payload.get("path") or "").strip()
                if repo and fpath:
                    try:
                        sliced = await asyncio.to_thread(runtime.read_decls_cached, repo, fpath)
                        res = translate_declarations(
                            list(sliced.get("declarations") or []),
                            register=reg,
                            declaration_filter=payload.get("declaration"),
                            max_decls=_clamp_int(str(payload.get("max_decls") or 25), 25, 1, 100),
                        )
                        res["repo"] = repo
                        res["path"] = fpath
                        res["head_sha"] = sliced.get("head_sha")
                        res["blob_url"] = sliced.get("blob_url")
                        await _send_bytes(send, 200, runtime._encode_json(res))
                    except Exception as exc:
                        await _send_bytes(send, 502, runtime._encode_json({"ok": False, "error": str(exc)}))
                    return
                await _send_bytes(
                    send,
                    400,
                    runtime._encode_json({"ok": False, "error": "Provide 'source' or both 'repo' and 'path'."}),
                )
                return

            if norm_path == "/api/v1/profiles":
                auto_enrich = bool(payload.get("auto_enrich", True))
                ok, errors, res = await asyncio.to_thread(
                    runtime.core.profiles.create_or_claim_profile,
                    payload,
                    auto_enrich=auto_enrich,
                )
                if not ok or not res:
                    await _send_bytes(send, 422, runtime._encode_json({"ok": False, "errors": errors}))
                    return
                token = await asyncio.to_thread(runtime.core.profiles.create_session, res["profile"]["handle"], "web")
                await _send_bytes(
                    send,
                    201,
                    runtime._encode_json({"ok": True, **res, "session_token": token}),
                )
                return

            m_conn = re.fullmatch(r"/api/v1/profiles/([^/]+)/connect", norm_path)
            if m_conn:
                target_h = unquote(m_conn.group(1))
                services = payload.get("services") if isinstance(payload.get("services"), dict) else {
                    k: str(payload[k]) for k in ("github", "orcid", "openalex", "semanticscholar", "scholar", "alphaxiv", "x", "linkedin", "website") if payload.get(k)
                }
                auto_enrich = bool(payload.get("auto_enrich", True))
                log = await asyncio.to_thread(
                    runtime.core.profiles.connect_services,
                    target_h,
                    services,
                    auto_enrich=auto_enrich,
                )
                prof = await asyncio.to_thread(runtime.core.profiles.get_profile, target_h)
                if not prof:
                    await _send_bytes(send, 404, runtime._encode_json({"ok": False, "error": f"Profile @{target_h} not found"}))
                    return
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, "profile": prof, "enrichment": log}))
                return

            m_bib = re.fullmatch(r"/api/v1/profiles/([^/]+)/import-bibtex", norm_path)
            if m_bib:
                target_h = unquote(m_bib.group(1))
                bibtex_text = str(payload.get("bibtex") or "")
                ok, err, res = await asyncio.to_thread(runtime.core.profiles.import_bibtex, target_h, bibtex_text)
                if not ok:
                    await _send_bytes(send, 422, runtime._encode_json({"ok": False, "error": err}))
                    return
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **res}))
                return

            m_claim = re.fullmatch(r"/api/v1/profiles/([^/]+)/claim-proof", norm_path)
            if m_claim:
                target_h = unquote(m_claim.group(1))
                ok, err, prof = await asyncio.to_thread(
                    runtime.core.profiles.claim_proof_attribution,
                    target_h,
                    repo=str(payload.get("repo") or ""),
                    paper_id=str(payload.get("paper_id") or ""),
                    path=str(payload.get("path") or ""),
                    role=str(payload.get("role") or "formalizer"),
                    evidence=str(payload.get("evidence") or ""),
                )
                if not ok:
                    await _send_bytes(send, 422, runtime._encode_json({"ok": False, "error": err}))
                    return
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, "profile": prof}))
                return

            m_follow = re.fullmatch(r"/api/v1/profiles/([^/]+)/follow", norm_path)
            if m_follow:
                target_h = unquote(m_follow.group(1))
                actor = resolve_actor_handle(payload)
                ok, err, res = await asyncio.to_thread(runtime.core.profiles.follow, actor, target_h)
                if not ok:
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": err}))
                    return
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **res}))
                return

            m_unfollow_post = re.fullmatch(r"/api/v1/profiles/([^/]+)/unfollow", norm_path)
            if m_unfollow_post:
                target_h = unquote(m_unfollow_post.group(1))
                actor = resolve_actor_handle(payload)
                ok, err, res = await asyncio.to_thread(runtime.core.profiles.unfollow, actor, target_h)
                if not ok:
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": err}))
                    return
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **res}))
                return

            await _send_bytes(send, 404, runtime._encode_json({"error": f"Unknown POST route: {path}"}))
            return

        if method not in {"GET", "HEAD"}:
            await _send_bytes(send, 405, runtime._encode_json({"error": f"Method not allowed: {method}"}))
            return

        # GET / HEAD routes
        if path in {"/api/v1/health", "/health"}:
            body = runtime._encode_json(
                {"status": "ok", "server": SERVER_INFO, "engine": "asgi-uvicorn", "mcp_endpoint": "/mcp/v1"}
            )
            await _send_bytes(send, 200, body, cache_control=b"no-store", head_only=head_only)
            return

        if path == "/api/v1/stats":
            await _send_bytes(
                send,
                200,
                runtime._summary_bytes,
                cache_control=b"public, max-age=60, s-maxage=300, stale-while-revalidate=600",
                head_only=head_only,
            )
            return

        if path == "/api/v1/domains":
            await _send_bytes(
                send,
                200,
                runtime._domains_bytes,
                cache_control=b"public, max-age=60, s-maxage=300, stale-while-revalidate=600",
                head_only=head_only,
            )
            return

        if path == "/api/v1/repos":
            data = runtime.core.env.repos(tier=q1("tier"), domain=q1("domain"), assistant=q1("assistant"))
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"repositories": data}),
                cache_control=b"public, max-age=60, s-maxage=300, stale-while-revalidate=600",
                head_only=head_only,
            )
            return

        if path == "/api/v1/search":
            query = q1("q", "") or ""
            if not query.strip():
                await _send_bytes(send, 400, runtime._encode_json({"error": "Missing query parameter 'q'"}), head_only=head_only)
                return
            if len(query) > MAX_QUERY_CHARS:
                await _send_bytes(send, 400, runtime._encode_json({"error": f"Query too long (max {MAX_QUERY_CHARS} chars)"}), head_only=head_only)
                return
            limit = _clamp_int(q1("limit"), 25, 1, MAX_LIMIT)
            hits = await asyncio.to_thread(
                runtime.search_fast,
                query,
                domain=q1("domain"),
                repo=q1("repo"),
                assistant=q1("assistant"),
                tier=q1("tier"),
                limit=limit,
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"query": query, "count": len(hits), "results": hits}),
                cache_control=b"public, max-age=30, s-maxage=120, stale-while-revalidate=300",
                head_only=head_only,
            )
            return

        if path == "/api/v1/papers":
            pq = q1("q", "") or ""
            if len(pq) > MAX_QUERY_CHARS:
                await _send_bytes(send, 400, runtime._encode_json({"error": f"Query too long (max {MAX_QUERY_CHARS} chars)"}), head_only=head_only)
                return
            limit = _clamp_int(q1("limit"), 25, 1, MAX_LIMIT)
            hits = await asyncio.to_thread(runtime.papers_fast, pq, domain=q1("domain"), limit=limit)
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"count": len(hits), "papers": hits}),
                cache_control=b"public, max-age=30, s-maxage=120, stale-while-revalidate=300",
                head_only=head_only,
            )
            return

        if path in {"/api/v1/decls", "/api/v1/imports", "/api/v1/megatheorems"}:
            repo, fpath = q1("repo"), q1("path")
            if not repo or not fpath:
                await _send_bytes(
                    send,
                    400,
                    runtime._encode_json({"error": "Missing required query parameters 'repo' and 'path'"}),
                    head_only=head_only,
                )
                return
            fn = (
                runtime.read_decls_cached
                if path == "/api/v1/decls"
                else runtime.imports_cached
                if path == "/api/v1/imports"
                else runtime.megatheorems_cached
            )
            try:
                out = await asyncio.to_thread(fn, repo, fpath)
                await _send_bytes(
                    send,
                    200,
                    runtime._encode_json(out),
                    cache_control=b"public, max-age=300, s-maxage=3600, stale-while-revalidate=86400",
                    head_only=head_only,
                )
            except Exception as exc:
                await _send_bytes(send, 502, runtime._encode_json({"error": str(exc)}), head_only=head_only)
            return

        if path == "/api/v1/translate":
            reg = q1("register", "est") or "est"
            md = q1("mode", "declaration") or "declaration"
            src = (q1("source") or "").strip()
            if src:
                res = translate_lean(src, register=reg, mode=md)
                await _send_bytes(
                    send,
                    200 if res.get("ok") else 422,
                    runtime._encode_json(res),
                    cache_control=b"public, max-age=60",
                    head_only=head_only,
                )
                return
            repo, fpath = q1("repo"), q1("path")
            if not repo or not fpath:
                await _send_bytes(
                    send,
                    400,
                    runtime._encode_json({"ok": False, "error": "Provide 'source' or both 'repo' and 'path'"}),
                    head_only=head_only,
                )
                return
            try:
                sliced = await asyncio.to_thread(runtime.read_decls_cached, repo, fpath)
                res = translate_declarations(
                    list(sliced.get("declarations") or []),
                    register=reg,
                    declaration_filter=q1("declaration"),
                    max_decls=_clamp_int(q1("max_decls"), 25, 1, 100),
                )
                res["repo"] = repo
                res["path"] = fpath
                res["head_sha"] = sliced.get("head_sha")
                res["blob_url"] = sliced.get("blob_url")
                await _send_bytes(
                    send,
                    200,
                    runtime._encode_json(res),
                    cache_control=b"public, max-age=300, s-maxage=3600",
                    head_only=head_only,
                )
            except Exception as exc:
                await _send_bytes(send, 502, runtime._encode_json({"ok": False, "error": str(exc)}), head_only=head_only)
            return

        if path in {"/api/v1/typesearch", "/api/v1/loogle"}:
            query = q1("q", "") or ""
            if not query.strip():
                await _send_bytes(send, 400, runtime._encode_json({"error": "Missing query parameter 'q'"}), head_only=head_only)
                return
            if len(query) > MAX_QUERY_CHARS:
                await _send_bytes(send, 400, runtime._encode_json({"error": f"Query too long (max {MAX_QUERY_CHARS} chars)"}), head_only=head_only)
                return
            limit = _clamp_int(q1("limit"), 25, 1, MAX_LIMIT)
            inc_raw = (q1("include_upstream") or q1("include_loogle") or "true").lower()
            include_upstream = inc_raw not in ("0", "false", "no")
            res = await asyncio.to_thread(
                runtime.core.loogle.search,
                query,
                repo=q1("repo"),
                domain=q1("domain"),
                kind=q1("kind"),
                include_loogle=include_upstream,
                limit=limit,
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json(res),
                cache_control=b"public, max-age=60, s-maxage=300, stale-while-revalidate=600",
                head_only=head_only,
            )
            return

        if path in {"/api/v1/typesearch/stats", "/api/v1/loogle/stats"}:
            inc_repos = (q1("include_repos", "0") or "0").lower() in ("1", "true", "yes")
            stats = await asyncio.to_thread(runtime.typesearch_stats_cached, include_repos=inc_repos)
            await _send_bytes(
                send,
                200,
                runtime._encode_json(stats),
                cache_control=b"public, max-age=15, s-maxage=30",
                head_only=head_only,
            )
            return

        if path == "/api/v1/leaderboard":
            res = await asyncio.to_thread(
                runtime.core.leaderboard.query,
                kind=q1("kind"),
                domain=q1("domain"),
                repo=q1("repo"),
                q=(q1("q") or "")[:MAX_QUERY_CHARS] or None,
                sort=q1("sort", "impact") or "impact",
                limit=_clamp_int(q1("limit"), 50, 1, MAX_LIMIT),
                offset=_clamp_int(q1("offset"), 0, 0, MAX_OFFSET),
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json(res),
                cache_control=b"public, max-age=60, s-maxage=300, stale-while-revalidate=600",
                head_only=head_only,
            )
            return

        if path == "/api/v1/trending":
            res = runtime.get_trending(
                category=q1("category"),
                domain=q1("domain"),
                limit=int(q1("limit", "25") or "25"),
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json(res),
                cache_control=b"public, max-age=60, s-maxage=300, stale-while-revalidate=600",
                head_only=head_only,
            )
            return

        if path == "/api/v1/submissions":
            subs = await asyncio.to_thread(list_submissions, runtime.repo_root)
            await _send_bytes(send, 200, runtime._encode_json({"submissions": subs}), cache_control=b"no-store", head_only=head_only)
            return

        # Researcher profiles, proof attribution, follow graph, and OAuth routes
        if path == "/api/v1/profiles":
            res = await asyncio.to_thread(
                runtime.core.profiles.list_profiles,
                q=q1("q", "") or "",
                entity_type=q1("entity_type"),
                claimed_only=(q1("claimed", "0") or "0").lower() in ("1", "true", "yes"),
                sort=q1("sort", "files") or "files",
                limit=int(q1("limit", "50") or "50"),
                offset=int(q1("offset", "0") or "0"),
            )
            await _send_bytes(send, 200, runtime._encode_json(res), cache_control=b"no-store", head_only=head_only)
            return

        if path == "/api/v1/profiles/repo-index":
            idx = await asyncio.to_thread(runtime.core.profiles.get_repo_researcher_index)
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"repo_researchers": idx}),
                cache_control=b"public, max-age=30, s-maxage=120",
                head_only=head_only,
            )
            return

        if path == "/api/v1/attributions":
            attrs = await asyncio.to_thread(
                runtime.core.profiles.get_attributions,
                repo=q1("repo", "") or "",
                paper_id=q1("paper_id", "") or "",
            )
            await _send_bytes(send, 200, runtime._encode_json({"researchers": attrs}), cache_control=b"no-store", head_only=head_only)
            return

        m_feed = re.fullmatch(r"/api/v1/profiles/([^/]+)/following-feed", path.rstrip("/"))
        if m_feed:
            fh = unquote(m_feed.group(1))
            feed = await asyncio.to_thread(
                runtime.core.profiles.following_feed,
                fh,
                limit=int(q1("limit", "40") or "40"),
            )
            await _send_bytes(send, 200, runtime._encode_json(feed), cache_control=b"no-store", head_only=head_only)
            return

        m_prof = re.fullmatch(r"/api/v1/profiles/([^/]+)", path.rstrip("/"))
        if m_prof:
            target_h = unquote(m_prof.group(1))
            viewer = q1("viewer") or resolve_actor_handle()
            prof = await asyncio.to_thread(runtime.core.profiles.get_profile, target_h, viewer_handle=viewer or None)
            if not prof:
                await _send_bytes(send, 404, runtime._encode_json({"error": f"Profile @{target_h} not found"}), head_only=head_only)
                return
            await _send_bytes(send, 200, runtime._encode_json({"profile": prof}), cache_control=b"no-store", head_only=head_only)
            return

        if path == "/api/v1/auth/providers":
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"providers": runtime.core.profiles.oauth_providers_status()}),
                cache_control=b"public, max-age=60",
                head_only=head_only,
            )
            return

        if path == "/api/v1/auth/me":
            tok = bearer_token()
            prof = await asyncio.to_thread(runtime.core.profiles.get_session_profile, tok) if tok else None
            if not prof:
                await _send_bytes(send, 401, runtime._encode_json({"authenticated": False}), cache_control=b"no-store", head_only=head_only)
                return
            await _send_bytes(send, 200, runtime._encode_json({"authenticated": True, "profile": prof}), cache_control=b"no-store", head_only=head_only)
            return

        if path in {"/api/v1/auth/github", "/api/v1/auth/orcid"}:
            prov = "github" if path.endswith("/github") else "orcid"
            ok, dest_or_err = await asyncio.to_thread(
                runtime.core.profiles.build_oauth_authorize_url,
                prov,
                claim_handle=q1("claim", "") or "",
                redirect_url=q1("redirect", "https://gigalean.org") or "https://gigalean.org",
            )
            if not ok:
                await _send_bytes(send, 501, runtime._encode_json({"ok": False, "error": dest_or_err}), cache_control=b"no-store", head_only=head_only)
                return
            await _send_bytes(
                send,
                302,
                b"",
                b"text/plain",
                b"no-store",
                head_only=True,
                extra_headers=[(b"location", dest_or_err.encode("ascii"))],
            )
            return

        if path in {"/api/v1/auth/github/callback", "/api/v1/auth/orcid/callback"}:
            prov = "github" if "/github/" in path else "orcid"
            ok, err, res = await asyncio.to_thread(
                runtime.core.profiles.complete_oauth_callback,
                prov,
                q1("code", "") or "",
                q1("state", "") or "",
            )
            if not ok:
                await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": err}), cache_control=b"no-store", head_only=head_only)
                return
            base_redir = str(res.get("redirect_url") or "https://gigalean.org").rstrip("/")
            target_url = f"{base_redir}/@{quote(res['handle'])}#auth_token={quote(res['token'])}&auth_handle={quote(res['handle'])}"
            await _send_bytes(
                send,
                302,
                b"",
                b"text/plain",
                b"no-store",
                head_only=True,
                extra_headers=[(b"location", target_url.encode("ascii"))],
            )
            return

        if path in ("/api/v1/vbm/audit", "/api/v1/clm/audit"):
            changes_path = runtime.repo_root / "api" / "changes.json"
            affected = runtime.core.clm.audit_upstream_changes(changes_path)
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"affected": affected, "stats": runtime.core.clm.stats()}),
                cache_control=b"no-store",
                head_only=head_only,
            )
            return

        if path in {"/mcp", "/mcp/v1"}:
            accept = ""
            for hk, hv in scope.get("headers") or ():
                if hk.lower() == b"accept":
                    accept = hv.decode("latin1", errors="ignore").lower()
                    break
            if "text/event-stream" in accept:
                await _send_bytes(
                    send,
                    405,
                    runtime._encode_json(
                        {"error": "Server-initiated SSE stream on GET /mcp/v1 is not offered; use POST /mcp/v1."}
                    ),
                    cache_control=b"no-store",
                    head_only=head_only,
                    extra_headers=[(b"allow", b"POST, OPTIONS")],
                )
                return
            await _send_bytes(
                send,
                200,
                runtime._mcp_info_bytes,
                cache_control=b"public, max-age=300, s-maxage=600",
                head_only=head_only,
            )
            return

        # Static fallback (docs/ then repo root for api/, index/, paper/, llms.txt, skills/)
        rel = path.lstrip("/") or "index.html"
        if ".." in Path(rel).parts:
            await _send_bytes(send, 403, runtime._encode_json({"error": "Forbidden path"}), head_only=head_only)
            return
        target = next((c for c in (runtime.repo_root / "docs" / rel, runtime.repo_root / rel) if c.is_file()), None)
        if target is None:
            await _send_bytes(send, 404, runtime._encode_json({"error": f"Not found: {path}"}), head_only=head_only)
            return

        data = target.read_bytes()
        ctype, _ = mimetypes.guess_type(str(target))
        if target.name.endswith(".jsonl.gz"):
            ctype = "application/gzip"
            cc = b"public, max-age=300, s-maxage=3600"
        elif target.suffix == ".md" or target.name == "llms.txt":
            ctype = "text/plain; charset=utf-8"
            cc = b"public, max-age=60, s-maxage=300"
        elif target.suffix == ".svg":
            ctype = "image/svg+xml"
            cc = b"public, max-age=3600, s-maxage=86400"
        elif target.suffix == ".json":
            cc = b"public, max-age=60, s-maxage=300"
        else:
            cc = b"public, max-age=300, s-maxage=3600"
        await _send_bytes(send, 200, data, (ctype or "application/octet-stream").encode("ascii"), cc, head_only=head_only)

    return asgi_app


# Default ASGI app exported for: uvicorn gigalean.asgi_app:app --workers 4
app = create_asgi_app()
