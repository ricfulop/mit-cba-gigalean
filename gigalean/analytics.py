"""Permanent multi-year SQLite analytics rollup and cookie-free site beacon for GigaLean.

Design:
- Raw Caddy JSON access logs rotate automatically on disk (e.g. 180 days) so disk usage
  stays bounded, while this SQLite database (default ``/mnt/gigalean-data/analytics.db``
  on host, ``/data/analytics.db`` inside Docker) retains daily aggregated rollups
  **indefinitely** (multi-year retention, ~10-20 MB/year).
- Privacy-preserving: zero raw IP addresses are stored. Daily unique visitor/client
  counts use a daily-salted SHA-256 hash ``sha256(secret || day || ip || ua)[:24]``.
- Ingestion is strictly incremental and rotation-safe: Caddy log files are tracked by
  ``(inode, byte_offset)`` in ``ingest_cursor`` so the periodic rollup timer never
  double-counts or drops requests across log rotations.
- Also receives real-time cookie-free pageview/event beacons from ``gigalean.org``
  via ``POST /api/v1/analytics/event``.
"""

from __future__ import annotations

import argparse
import atexit
from datetime import datetime, timedelta, timezone
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Iterable
from urllib.parse import parse_qs, urlsplit

_MONITOR_UA_TOKENS = (
    "gatus/",
    "uptimerobot",
    "betterstack",
    "pingdom",
    "statuscake",
    "kube-probe",
    "googlehc",
    "healthcheck",
    "prometheus",
    "datadog",
    "newrelicpinger",
    "cloudflare-healthchecks",
)

_ENDPOINT_NORMALIZERS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^/api/v1/submissions/sub-[0-9a-f]+/receipt/?$"), "/api/v1/submissions/:id/receipt"),
    (re.compile(r"^/api/v1/submissions/sub-[0-9a-f]+/?$"), "/api/v1/submissions/:id"),
    (re.compile(r"^/api/v1/profiles/[^/]+/claims/?$"), "/api/v1/profiles/:handle/claims"),
    (re.compile(r"^/api/v1/profiles/[^/]+/badge\.svg/?$"), "/api/v1/profiles/:handle/badge.svg"),
    (re.compile(r"^/api/v1/profiles/[^/]+/?$"), "/api/v1/profiles/:handle"),
    (re.compile(r"^/api/v1/vbm/blocks/[^/]+/?$"), "/api/v1/vbm/blocks/:id"),
    (re.compile(r"^/api/v1/repos/[^/]+/[^/]+/?$"), "/api/v1/repos/:owner/:repo"),
    (re.compile(r"^/api/v1/papers/[^/]+/?$"), "/api/v1/papers/:id"),
)


def resolve_analytics_db_path(repo_root: Path | None = None) -> Path:
    env_path = (os.environ.get("GIGALEAN_ANALYTICS_DB") or "").strip()
    if env_path:
        return Path(env_path).resolve()
    for cand in (Path("/data/analytics.db"), Path("/mnt/gigalean-data/analytics.db")):
        if cand.parent.is_dir():
            return cand
    if repo_root is not None:
        return Path(repo_root).resolve() / "analytics.db"
    return Path("analytics.db").resolve()


def _load_or_create_salt(db_path: Path) -> str:
    salt_path = db_path.parent / ".analytics_salt"
    try:
        if salt_path.is_file():
            val = salt_path.read_text(encoding="utf-8").strip()
            if len(val) >= 32:
                return val
    except OSError:
        pass
    val = secrets.token_hex(32)
    try:
        salt_path.parent.mkdir(parents=True, exist_ok=True)
        salt_path.write_text(val + "\n", encoding="utf-8")
        os.chmod(salt_path, 0o600)
    except OSError:
        pass
    return val


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=10000")
    _init_schema(conn)
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS daily_api (
            day TEXT PRIMARY KEY,
            total_requests INTEGER NOT NULL DEFAULT 0,
            human_requests INTEGER NOT NULL DEFAULT 0,
            monitor_requests INTEGER NOT NULL DEFAULT 0,
            status_2xx INTEGER NOT NULL DEFAULT 0,
            status_3xx INTEGER NOT NULL DEFAULT 0,
            status_4xx INTEGER NOT NULL DEFAULT 0,
            status_5xx INTEGER NOT NULL DEFAULT 0,
            bytes_sent INTEGER NOT NULL DEFAULT 0,
            duration_ms_sum REAL NOT NULL DEFAULT 0.0,
            install_pings INTEGER NOT NULL DEFAULT 0,
            mcp_requests INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS daily_endpoints (
            day TEXT NOT NULL,
            method TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            is_monitor INTEGER NOT NULL DEFAULT 0,
            count INTEGER NOT NULL DEFAULT 0,
            errors INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, method, endpoint, is_monitor)
        );

        CREATE TABLE IF NOT EXISTS daily_clients (
            day TEXT NOT NULL,
            ua_family TEXT NOT NULL,
            country TEXT NOT NULL,
            is_monitor INTEGER NOT NULL DEFAULT 0,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, ua_family, country, is_monitor)
        );

        CREATE TABLE IF NOT EXISTS daily_pageviews (
            day TEXT NOT NULL,
            event_type TEXT NOT NULL,
            path TEXT NOT NULL,
            referrer_host TEXT NOT NULL,
            source TEXT NOT NULL,
            country TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, event_type, path, referrer_host, source, country)
        );

        CREATE TABLE IF NOT EXISTS daily_uniques (
            day TEXT NOT NULL,
            scope TEXT NOT NULL,
            visitor_hash TEXT NOT NULL,
            PRIMARY KEY (day, scope, visitor_hash)
        );

        CREATE TABLE IF NOT EXISTS ingest_cursor (
            inode INTEGER PRIMARY KEY,
            last_path TEXT NOT NULL,
            byte_offset INTEGER NOT NULL DEFAULT 0,
            lines_ingested INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hot_file_hits (
            repo TEXT NOT NULL,
            path TEXT NOT NULL,
            hit_count INTEGER NOT NULL DEFAULT 0,
            last_hit_utc TEXT NOT NULL,
            PRIMARY KEY (repo, path)
        );

        CREATE TABLE IF NOT EXISTS daily_decl_serves (
            day TEXT NOT NULL,
            channel TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            request_count INTEGER NOT NULL DEFAULT 0,
            declarations_served INTEGER NOT NULL DEFAULT 0,
            local_decls INTEGER NOT NULL DEFAULT 0,
            elaborated_decls INTEGER NOT NULL DEFAULT 0,
            upstream_decls INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, channel, endpoint)
        );

        CREATE TABLE IF NOT EXISTS hourly_decl_serves (
            hour_utc TEXT NOT NULL,
            channel TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            request_count INTEGER NOT NULL DEFAULT 0,
            declarations_served INTEGER NOT NULL DEFAULT 0,
            local_decls INTEGER NOT NULL DEFAULT 0,
            elaborated_decls INTEGER NOT NULL DEFAULT 0,
            upstream_decls INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (hour_utc, channel, endpoint)
        );

        CREATE INDEX IF NOT EXISTS idx_daily_endpoints_day ON daily_endpoints(day);
        CREATE INDEX IF NOT EXISTS idx_daily_clients_day ON daily_clients(day);
        CREATE INDEX IF NOT EXISTS idx_daily_pageviews_day ON daily_pageviews(day);
        CREATE INDEX IF NOT EXISTS idx_daily_uniques_day_scope ON daily_uniques(day, scope);
        CREATE INDEX IF NOT EXISTS idx_hot_file_hits_count ON hot_file_hits(hit_count DESC);
        CREATE INDEX IF NOT EXISTS idx_daily_decl_serves_day ON daily_decl_serves(day);
        CREATE INDEX IF NOT EXISTS idx_hourly_decl_serves_hour ON hourly_decl_serves(hour_utc);
        """
    )


def is_monitor_ua(ua: str) -> bool:
    low = (ua or "").lower()
    if not low:
        return False
    return any(tok in low for tok in _MONITOR_UA_TOKENS)


def classify_ua_family(ua: str) -> str:
    raw = (ua or "").strip()
    if not raw:
        return "unknown"
    low = raw.lower()
    if "gatus/" in low:
        return "Gatus (health monitor)"
    if "uptimerobot" in low:
        return "UptimeRobot"
    if "gigalean" in low:
        return "gigalean-cli"
    if "claude" in low or "anthropic" in low:
        return "Claude / Anthropic"
    if "codex" in low or "openai" in low or "chatgpt" in low:
        return "OpenAI / Codex"
    if "cursor" in low:
        return "Cursor"
    if "mcp" in low:
        return "MCP Client"
    if "curl/" in low or low == "curl":
        return "curl"
    if "wget/" in low:
        return "wget"
    if "python-httpx" in low or "httpx" in low:
        return "python-httpx"
    if "python-requests" in low:
        return "python-requests"
    if "python-urllib" in low or "aiohttp" in low:
        return "python-http"
    if "go-http-client" in low:
        return "Go-http-client"
    if "node" in low or "undici" in low:
        return "Node.js"
    if "rust" in low or "reqwest" in low:
        return "Rust/reqwest"
    if "bot" in low or "spider" in low or "crawler" in low or "scrapy" in low:
        return "web-crawler"
    if "edg/" in low:
        return "Edge"
    if "firefox/" in low:
        return "Firefox"
    if "chrome/" in low or "crios/" in low:
        return "Chrome"
    if "safari/" in low:
        return "Safari"
    token = raw.split()[0][:32]
    return token or "other"


def normalize_endpoint(uri: str) -> tuple[str, bool]:
    """Return ``(normalized_path, is_install_ping)`` from a raw request URI."""
    parsed = urlsplit(uri or "/")
    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    qs = parse_qs(parsed.query)
    sources = [s.strip().lower() for s in qs.get("source", [])]
    is_install = (path in {"/api/v1/health", "/health"} and "install" in sources) or path == "/install.sh"
    for pat, repl in _ENDPOINT_NORMALIZERS:
        if pat.match(path):
            return repl, is_install
    if len(path) > 96:
        path = path[:96]
    return path, is_install


def normalize_site_path(raw_path: str) -> str:
    s = (raw_path or "/").strip()
    if not s:
        return "/"
    parsed = urlsplit(s)
    path = parsed.path or "/"
    if not path.startswith("/"):
        path = "/" + path
    if len(path) > 1:
        path = path.rstrip("/")
    return path[:120]


def normalize_referrer_host(ref: str) -> str:
    raw = (ref or "").strip()
    if not raw:
        return "direct"
    try:
        host = (urlsplit(raw).hostname or "").lower().strip(".")
    except Exception:
        host = ""
    if not host or host in {"gigalean.org", "www.gigalean.org"}:
        return "direct"
    return host[:96]


def _visitor_hash(salt: str, day: str, ip: str, ua: str) -> str:
    msg = f"{salt}|{day}|{ip or 'unknown'}|{(ua or '')[:160]}".encode("utf-8", errors="ignore")
    return hashlib.sha256(msg).hexdigest()[:24]


def record_site_event(
    db_path: Path,
    *,
    event_type: str = "pageview",
    path: str = "/",
    referrer: str = "",
    source: str = "",
    client_ip: str = "",
    user_agent: str = "",
    country: str = "",
    timestamp_utc: datetime | None = None,
) -> dict[str, Any]:
    """Record a single cookie-free site event (pageview / install click / search) into SQLite."""
    dt = timestamp_utc or datetime.now(timezone.utc)
    day = dt.strftime("%Y-%m-%d")
    ev = re.sub(r"[^a-z0-9_.-]", "", (event_type or "pageview").lower())[:32] or "pageview"
    norm_path = normalize_site_path(path)
    ref_host = normalize_referrer_host(referrer)
    src = re.sub(r"[^a-zA-Z0-9_.-]", "", (source or "").strip().lower())[:32] or "web"
    cc = re.sub(r"[^A-Z]", "", (country or "").strip().upper())[:4] or "XX"
    salt = _load_or_create_salt(db_path)
    vhash = _visitor_hash(salt, day, client_ip, user_agent)

    conn = _connect(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO daily_pageviews (day, event_type, path, referrer_host, source, country, count)
                VALUES (?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(day, event_type, path, referrer_host, source, country)
                DO UPDATE SET count = count + 1
                """,
                (day, ev, norm_path, ref_host, src, cc),
            )
            if not is_monitor_ua(user_agent):
                conn.execute(
                    "INSERT OR IGNORE INTO daily_uniques (day, scope, visitor_hash) VALUES (?, 'site', ?)",
                    (day, vhash),
                )
    finally:
        conn.close()
    return {"ok": True, "day": day, "event": ev, "path": norm_path}


def _header_first(headers: dict[str, Any], *names: str) -> str:
    if not isinstance(headers, dict):
        return ""
    lower_map = {str(k).lower(): v for k, v in headers.items()}
    for name in names:
        val = lower_map.get(name.lower())
        if isinstance(val, list) and val:
            s = str(val[0]).strip()
            if s:
                return s
        elif isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _real_ip_from_caddy(req: dict[str, Any]) -> str:
    headers = req.get("headers") or {}
    cf_ip = _header_first(headers, "Cf-Connecting-Ip")
    if cf_ip:
        return cf_ip
    xff = _header_first(headers, "X-Forwarded-For")
    if xff:
        return xff.split(",")[0].strip()
    return str(req.get("client_ip") or req.get("remote_ip") or "").strip()


def ingest_caddy_logs(db_path: Path, log_glob: str = "/mnt/gigalean-data/logs/access.log*") -> dict[str, Any]:
    """Incrementally ingest Caddy JSON access logs into permanent SQLite daily rollups.

    Tracks ``(inode, byte_offset)`` per log file so Caddy log rotation is seamless and
    re-running is idempotent.
    """
    files = sorted(
        (Path(p) for p in glob.glob(log_glob) if os.path.isfile(p) and not p.endswith(".gz")),
        key=lambda p: p.stat().st_mtime,
    )
    salt = _load_or_create_salt(db_path)
    conn = _connect(db_path)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    total_lines = 0
    total_files = 0
    parse_errors = 0

    try:
        for fpath in files:
            try:
                st = fpath.stat()
            except OSError:
                continue
            inode = int(st.st_ino)
            size = int(st.st_size)

            row = conn.execute(
                "SELECT byte_offset, lines_ingested FROM ingest_cursor WHERE inode = ?",
                (inode,),
            ).fetchone()
            offset = int(row["byte_offset"]) if row else 0
            prev_lines = int(row["lines_ingested"]) if row else 0
            if offset > size:
                # Truncated in place
                offset = 0
            if offset == size:
                continue

            api_agg: dict[str, list[Any]] = {}
            ep_agg: dict[tuple[str, str, str, int], list[int]] = {}
            cli_agg: dict[tuple[str, str, str, int], int] = {}
            uniques: set[tuple[str, str, str]] = set()
            lines_read = 0

            with fpath.open("rb") as fh:
                fh.seek(offset)
                new_offset = offset
                while True:
                    raw_line = fh.readline()
                    if not raw_line:
                        break
                    if not raw_line.endswith(b"\n"):
                        # Incomplete line still being written by Caddy; stop before it
                        break
                    new_offset = fh.tell()
                    lines_read += 1
                    try:
                        rec = json.loads(raw_line.decode("utf-8", errors="replace"))
                    except json.JSONDecodeError:
                        parse_errors += 1
                        continue
                    if not isinstance(rec, dict):
                        continue
                    req = rec.get("request")
                    if not isinstance(req, dict):
                        continue

                    ts = float(rec.get("ts") or 0.0)
                    if ts <= 0:
                        continue
                    day = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
                    method = str(req.get("method") or "GET").upper()[:12]
                    uri = str(req.get("uri") or "/")
                    endpoint, is_install = normalize_endpoint(uri)
                    # Don't double-count beacon posts as API traffic (they are counted in daily_pageviews)
                    if endpoint == "/api/v1/analytics/event":
                        continue

                    headers = req.get("headers") or {}
                    ua = _header_first(headers, "User-Agent")
                    country = re.sub(r"[^A-Z]", "", _header_first(headers, "Cf-Ipcountry").upper())[:4] or "XX"
                    real_ip = _real_ip_from_caddy(req)
                    monitor = 1 if is_monitor_ua(ua) else 0
                    ua_fam = classify_ua_family(ua)

                    status = int(rec.get("status") or 0)
                    size_bytes = max(0, int(rec.get("size") or 0))
                    dur_ms = max(0.0, float(rec.get("duration") or 0.0) * 1000.0)
                    is_err = 1 if status >= 400 else 0
                    is_mcp = 1 if endpoint.startswith("/mcp") else 0

                    agg = api_agg.get(day)
                    if agg is None:
                        # [total, human, monitor, s2, s3, s4, s5, bytes, dur_ms, installs, mcp]
                        agg = [0, 0, 0, 0, 0, 0, 0, 0, 0.0, 0, 0]
                        api_agg[day] = agg
                    agg[0] += 1
                    if monitor:
                        agg[2] += 1
                    else:
                        agg[1] += 1
                    if 200 <= status < 300:
                        agg[3] += 1
                    elif 300 <= status < 400:
                        agg[4] += 1
                    elif 400 <= status < 500:
                        agg[5] += 1
                    elif status >= 500:
                        agg[6] += 1
                    agg[7] += size_bytes
                    agg[8] += dur_ms
                    if is_install:
                        agg[9] += 1
                    if is_mcp:
                        agg[10] += 1

                    ep_key = (day, method, endpoint, monitor)
                    ep_val = ep_agg.get(ep_key)
                    if ep_val is None:
                        ep_agg[ep_key] = [1, is_err]
                    else:
                        ep_val[0] += 1
                        ep_val[1] += is_err

                    cli_key = (day, ua_fam, country, monitor)
                    cli_agg[cli_key] = cli_agg.get(cli_key, 0) + 1

                    vh = _visitor_hash(salt, day, real_ip, ua)
                    uniques.add((day, "api_all", vh))
                    if not monitor:
                        uniques.add((day, "api_human", vh))
                    if is_install:
                        uniques.add((day, "install", vh))

            if lines_read > 0:
                total_files += 1
                total_lines += lines_read
                with conn:
                    conn.executemany(
                        """
                        INSERT INTO daily_api (
                            day, total_requests, human_requests, monitor_requests,
                            status_2xx, status_3xx, status_4xx, status_5xx,
                            bytes_sent, duration_ms_sum, install_pings, mcp_requests
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(day) DO UPDATE SET
                            total_requests = total_requests + excluded.total_requests,
                            human_requests = human_requests + excluded.human_requests,
                            monitor_requests = monitor_requests + excluded.monitor_requests,
                            status_2xx = status_2xx + excluded.status_2xx,
                            status_3xx = status_3xx + excluded.status_3xx,
                            status_4xx = status_4xx + excluded.status_4xx,
                            status_5xx = status_5xx + excluded.status_5xx,
                            bytes_sent = bytes_sent + excluded.bytes_sent,
                            duration_ms_sum = duration_ms_sum + excluded.duration_ms_sum,
                            install_pings = install_pings + excluded.install_pings,
                            mcp_requests = mcp_requests + excluded.mcp_requests
                        """,
                        [(day, *vals) for day, vals in api_agg.items()],
                    )
                    conn.executemany(
                        """
                        INSERT INTO daily_endpoints (day, method, endpoint, is_monitor, count, errors)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(day, method, endpoint, is_monitor) DO UPDATE SET
                            count = count + excluded.count,
                            errors = errors + excluded.errors
                        """,
                        [(d, m, ep, mon, vals[0], vals[1]) for (d, m, ep, mon), vals in ep_agg.items()],
                    )
                    conn.executemany(
                        """
                        INSERT INTO daily_clients (day, ua_family, country, is_monitor, count)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(day, ua_family, country, is_monitor) DO UPDATE SET
                            count = count + excluded.count
                        """,
                        [(d, ua_f, cc, mon, cnt) for (d, ua_f, cc, mon), cnt in cli_agg.items()],
                    )
                    conn.executemany(
                        "INSERT OR IGNORE INTO daily_uniques (day, scope, visitor_hash) VALUES (?, ?, ?)",
                        list(uniques),
                    )
                    conn.execute(
                        """
                        INSERT INTO ingest_cursor (inode, last_path, byte_offset, lines_ingested, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(inode) DO UPDATE SET
                            last_path = excluded.last_path,
                            byte_offset = excluded.byte_offset,
                            lines_ingested = excluded.lines_ingested,
                            updated_at = excluded.updated_at
                        """,
                        (inode, str(fpath), new_offset, prev_lines + lines_read, now_iso),
                    )
    finally:
        conn.close()

    return {
        "ok": True,
        "db_path": str(db_path),
        "files_updated": total_files,
        "lines_ingested": total_lines,
        "parse_errors": parse_errors,
        "checked_at_utc": now_iso,
    }


def query_analytics_summary(
    db_path: Path,
    *,
    days: int | None = 30,
    include_monitors: bool = False,
) -> dict[str, Any]:
    """Return multi-day or all-time analytics rollup summary (no 30-day cap)."""
    today = datetime.now(timezone.utc).date()
    if days is not None:
        days = max(1, min(int(days), 3650))
        start_day = (today - timedelta(days=days - 1)).isoformat()
    else:
        start_day = "1970-01-01"
    end_day = today.isoformat()

    decl_stats = query_declarations_served_stats(db_path)
    pending_daily, _pending_hourly = _snapshot_pending_decl_serves(db_path)

    if not db_path.is_file() and not pending_daily:
        return {
            "retention": "permanent (SQLite daily rollup; raw Caddy logs 365d)",
            "window": {
                "days": days if days is not None else "all",
                "start_day": start_day if days is not None else None,
                "end_day": end_day,
                "days_with_data": 0,
                "earliest_day": None,
                "latest_day": None,
            },
            "totals": {
                "api_requests": 0,
                "api_human_requests": 0,
                "api_monitor_requests": 0,
                "api_errors": 0,
                "mcp_requests": 0,
                "install_pings": 0,
                "unique_install_days": 0,
                "site_pageviews": 0,
                "api_unique_client_days": 0,
                "site_unique_visitor_days": 0,
                "declarations_served": 0,
                "declarations_served_all_time": 0,
                "declarations_served_24h": 0,
                "local_declarations_served": 0,
                "elaborated_declarations_served": 0,
                "upstream_declarations_served": 0,
                "decl_serve_requests": 0,
            },
            "daily": [],
            "top_endpoints": [],
            "top_clients": [],
            "top_countries": [],
            "top_pages": [],
            "top_referrers": [],
            "declarations_by_channel": {"rest": 0, "mcp": 0},
            "declarations_by_endpoint": [],
        }

    earliest: str | None = None
    latest: str | None = None
    api_rows: dict[str, dict[str, Any]] = {}
    pv_rows: dict[str, int] = {}
    uniq_map: dict[tuple[str, str], int] = {}
    decl_daily_map: dict[str, list[int]] = {}  # day -> [reqs, decls, local, elab, upstream]
    decl_ep_map: dict[tuple[str, str], list[int]] = {}  # (channel, endpoint) -> [reqs, decls, elab]
    decl_chan_map: dict[str, int] = {"rest": 0, "mcp": 0}
    top_endpoints: list[dict[str, Any]] = []
    top_clients: list[dict[str, Any]] = []
    top_countries: list[dict[str, Any]] = []
    top_pages: list[dict[str, Any]] = []
    top_referrers: list[dict[str, Any]] = []
    db_size_bytes = 0

    if db_path.is_file():
        conn = _connect(db_path)
        try:
            bounds = conn.execute(
                """
                SELECT MIN(day) AS earliest, MAX(day) AS latest FROM (
                    SELECT day FROM daily_api
                    UNION ALL
                    SELECT day FROM daily_pageviews
                    UNION ALL
                    SELECT day FROM daily_decl_serves
                )
                """
            ).fetchone()
            earliest = bounds["earliest"] if bounds else None
            latest = bounds["latest"] if bounds else None

            api_rows = {
                r["day"]: dict(r)
                for r in conn.execute(
                    "SELECT * FROM daily_api WHERE day >= ? ORDER BY day ASC",
                    (start_day,),
                ).fetchall()
            }
            pv_rows = {
                r["day"]: int(r["cnt"])
                for r in conn.execute(
                    "SELECT day, SUM(count) AS cnt FROM daily_pageviews WHERE day >= ? AND event_type = 'pageview' GROUP BY day",
                    (start_day,),
                ).fetchall()
            }
            uniq_map = {
                (r["day"], r["scope"]): int(r["cnt"])
                for r in conn.execute(
                    "SELECT day, scope, COUNT(*) AS cnt FROM daily_uniques WHERE day >= ? GROUP BY day, scope",
                    (start_day,),
                ).fetchall()
            }
            for r in conn.execute(
                """
                SELECT day, channel, endpoint,
                       SUM(request_count) AS reqs,
                       SUM(declarations_served) AS decls,
                       SUM(local_decls) AS local_n,
                       SUM(elaborated_decls) AS elab_n,
                       SUM(upstream_decls) AS up_n
                FROM daily_decl_serves
                WHERE day >= ?
                GROUP BY day, channel, endpoint
                """,
                (start_day,),
            ).fetchall():
                d_s = str(r["day"])
                ch_s = str(r["channel"])
                ep_s = str(r["endpoint"])
                vals = [
                    int(r["reqs"] or 0),
                    int(r["decls"] or 0),
                    int(r["local_n"] or 0),
                    int(r["elab_n"] or 0),
                    int(r["up_n"] or 0),
                ]
                cur_d = decl_daily_map.get(d_s)
                if cur_d is None:
                    decl_daily_map[d_s] = list(vals)
                else:
                    for i in range(5):
                        cur_d[i] += vals[i]
                ep_k = (ch_s, ep_s)
                cur_e = decl_ep_map.get(ep_k)
                if cur_e is None:
                    decl_ep_map[ep_k] = [vals[0], vals[1], vals[3]]
                else:
                    cur_e[0] += vals[0]
                    cur_e[1] += vals[1]
                    cur_e[2] += vals[3]
                decl_chan_map[ch_s] = decl_chan_map.get(ch_s, 0) + vals[1]

            mon_filter = "" if include_monitors else "AND is_monitor = 0"
            top_endpoints = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT method, endpoint, SUM(count) AS requests, SUM(errors) AS errors
                    FROM daily_endpoints
                    WHERE day >= ? {mon_filter}
                    GROUP BY method, endpoint
                    ORDER BY requests DESC
                    LIMIT 20
                    """,
                    (start_day,),
                ).fetchall()
            ]
            top_clients = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT ua_family, SUM(count) AS requests
                    FROM daily_clients
                    WHERE day >= ? {mon_filter}
                    GROUP BY ua_family
                    ORDER BY requests DESC
                    LIMIT 20
                    """,
                    (start_day,),
                ).fetchall()
            ]
            top_countries = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT country, SUM(count) AS requests
                    FROM daily_clients
                    WHERE day >= ? {mon_filter}
                    GROUP BY country
                    ORDER BY requests DESC
                    LIMIT 20
                    """,
                    (start_day,),
                ).fetchall()
            ]
            top_pages = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT path, SUM(count) AS pageviews
                    FROM daily_pageviews
                    WHERE day >= ? AND event_type = 'pageview'
                    GROUP BY path
                    ORDER BY pageviews DESC
                    LIMIT 20
                    """,
                    (start_day,),
                ).fetchall()
            ]
            top_referrers = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT referrer_host, SUM(count) AS pageviews
                    FROM daily_pageviews
                    WHERE day >= ? AND event_type = 'pageview'
                    GROUP BY referrer_host
                    ORDER BY pageviews DESC
                    LIMIT 20
                    """,
                    (start_day,),
                ).fetchall()
            ]
            db_size_bytes = db_path.stat().st_size if db_path.is_file() else 0
        finally:
            conn.close()

    # Overlay any unflushed in-memory declaration-serve deltas for live visibility.
    for (d_s, ch_s, ep_s), vals in pending_daily.items():
        if earliest is None or d_s < earliest:
            earliest = d_s
        if latest is None or d_s > latest:
            latest = d_s
        if d_s < start_day:
            continue
        cur_d = decl_daily_map.get(d_s)
        if cur_d is None:
            decl_daily_map[d_s] = list(vals)
        else:
            for i in range(5):
                cur_d[i] += vals[i]
        ep_k = (ch_s, ep_s)
        cur_e = decl_ep_map.get(ep_k)
        if cur_e is None:
            decl_ep_map[ep_k] = [vals[0], vals[1], vals[3]]
        else:
            cur_e[0] += vals[0]
            cur_e[1] += vals[1]
            cur_e[2] += vals[3]
        decl_chan_map[ch_s] = decl_chan_map.get(ch_s, 0) + vals[1]

    all_days = sorted(set(api_rows.keys()) | set(pv_rows.keys()) | set(decl_daily_map.keys()))
    api_scope = "api_all" if include_monitors else "api_human"

    daily: list[dict[str, Any]] = []
    tot_api = tot_human = tot_mon = tot_err = tot_mcp = tot_inst = tot_pv = 0
    tot_api_u = tot_site_u = tot_inst_u = 0
    tot_decls_served = tot_decls_local = tot_decls_elab = tot_decls_up = tot_decl_reqs = 0

    for day in all_days:
        ar = api_rows.get(day) or {}
        t_req = int(ar.get("total_requests") or 0)
        h_req = int(ar.get("human_requests") or 0)
        m_req = int(ar.get("monitor_requests") or 0)
        errs = int(ar.get("status_4xx") or 0) + int(ar.get("status_5xx") or 0)
        mcp = int(ar.get("mcp_requests") or 0)
        inst = int(ar.get("install_pings") or 0)
        dur_sum = float(ar.get("duration_ms_sum") or 0.0)
        avg_ms = round(dur_sum / t_req, 2) if t_req > 0 else 0.0
        pvs = pv_rows.get(day, 0)
        api_u = uniq_map.get((day, api_scope), 0)
        site_u = uniq_map.get((day, "site"), 0)
        inst_u = uniq_map.get((day, "install"), 0)
        dr = decl_daily_map.get(day) or [0, 0, 0, 0, 0]

        tot_api += t_req
        tot_human += h_req
        tot_mon += m_req
        tot_err += errs
        tot_mcp += mcp
        tot_inst += inst
        tot_pv += pvs
        tot_api_u += api_u
        tot_site_u += site_u
        tot_inst_u += inst_u
        tot_decl_reqs += dr[0]
        tot_decls_served += dr[1]
        tot_decls_local += dr[2]
        tot_decls_elab += dr[3]
        tot_decls_up += dr[4]

        daily.append(
            {
                "day": day,
                "api_requests": t_req,
                "api_human_requests": h_req,
                "api_monitor_requests": m_req,
                "api_unique_clients": api_u,
                "mcp_requests": mcp,
                "install_pings": inst,
                "unique_installs": inst_u,
                "site_pageviews": pvs,
                "site_unique_visitors": site_u,
                "errors": errs,
                "avg_latency_ms": avg_ms,
                "declarations_served": dr[1],
                "elaborated_declarations_served": dr[3],
                "decl_serve_requests": dr[0],
            }
        )

    declarations_by_endpoint = [
        {
            "channel": ch_s,
            "endpoint": ep_s,
            "requests": vals[0],
            "declarations_served": vals[1],
            "elaborated_declarations_served": vals[2],
        }
        for (ch_s, ep_s), vals in sorted(
            decl_ep_map.items(),
            key=lambda kv: (-kv[1][1], -kv[1][0], kv[0][0], kv[0][1]),
        )[:20]
    ]

    return {
        "retention": "permanent (SQLite daily rollup; raw Caddy logs 365d)",
        "db_size_bytes": db_size_bytes,
        "window": {
            "days": days if days is not None else "all",
            "start_day": start_day if days is not None else earliest,
            "end_day": end_day,
            "days_with_data": len(all_days),
            "earliest_day": earliest,
            "latest_day": latest,
        },
        "totals": {
            "api_requests": tot_api,
            "api_human_requests": tot_human,
            "api_monitor_requests": tot_mon,
            "api_errors": tot_err,
            "mcp_requests": tot_mcp,
            "install_pings": tot_inst,
            "unique_install_days": tot_inst_u,
            "site_pageviews": tot_pv,
            "api_unique_client_days": tot_api_u,
            "site_unique_visitor_days": tot_site_u,
            "declarations_served": tot_decls_served,
            "declarations_served_all_time": int(decl_stats.get("declarations_served") or 0),
            "declarations_served_24h": int(decl_stats.get("declarations_served_24h") or 0),
            "local_declarations_served": tot_decls_local,
            "elaborated_declarations_served": tot_decls_elab,
            "upstream_declarations_served": tot_decls_up,
            "decl_serve_requests": tot_decl_reqs,
        },
        "daily": daily,
        "top_endpoints": top_endpoints,
        "top_clients": top_clients,
        "top_countries": top_countries,
        "top_pages": top_pages,
        "top_referrers": top_referrers,
        "declarations_by_channel": decl_chan_map,
        "declarations_by_endpoint": declarations_by_endpoint,
    }


_DECL_SERVE_LOCK = threading.Lock()
_DECL_SERVE_BUF: dict[str, dict[str, Any]] = {}
_DECL_SERVE_MAX_KEYS = 8192


def _sanitize_serve_label(raw: str, default: str, max_len: int = 48) -> str:
    cleaned = re.sub(r"[^a-z0-9_.-]", "", (raw or "").strip().lower())[:max_len]
    return cleaned or default


def _ensure_decl_serves_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS daily_decl_serves (
            day TEXT NOT NULL,
            channel TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            request_count INTEGER NOT NULL DEFAULT 0,
            declarations_served INTEGER NOT NULL DEFAULT 0,
            local_decls INTEGER NOT NULL DEFAULT 0,
            elaborated_decls INTEGER NOT NULL DEFAULT 0,
            upstream_decls INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, channel, endpoint)
        );
        CREATE TABLE IF NOT EXISTS hourly_decl_serves (
            hour_utc TEXT NOT NULL,
            channel TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            request_count INTEGER NOT NULL DEFAULT 0,
            declarations_served INTEGER NOT NULL DEFAULT 0,
            local_decls INTEGER NOT NULL DEFAULT 0,
            elaborated_decls INTEGER NOT NULL DEFAULT 0,
            upstream_decls INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (hour_utc, channel, endpoint)
        );
        CREATE INDEX IF NOT EXISTS idx_daily_decl_serves_day ON daily_decl_serves(day);
        CREATE INDEX IF NOT EXISTS idx_hourly_decl_serves_hour ON hourly_decl_serves(hour_utc);
        """
    )


def count_served_declarations_from_hits(hits: Iterable[Any] | None) -> tuple[int, int, int, int]:
    """Return ``(total, local_decls, elaborated_decls, upstream_decls)`` for a list of declaration hits."""
    total = 0
    local_n = 0
    elab_n = 0
    up_n = 0
    if not hits:
        return 0, 0, 0, 0
    for h in hits:
        if not isinstance(h, dict):
            continue
        total += 1
        src = str(h.get("source") or "").strip().lower()
        tmm = str(h.get("type_match_mode") or "").strip().lower()
        if src == "loogle_olean":
            up_n += 1
        elif src == "gigalean_compiled_olean" or tmm == "elaborated_olean" or bool(h.get("elaborated_type")):
            elab_n += 1
        else:
            local_n += 1
    return total, local_n, elab_n, up_n


def _merge_decl_bucket(
    target: dict[tuple[str, str, str], list[int]],
    key: tuple[str, str, str],
    vals: list[int] | tuple[int, int, int, int, int],
) -> None:
    cur = target.get(key)
    if cur is None:
        if len(target) >= _DECL_SERVE_MAX_KEYS:
            return
        target[key] = [int(vals[0]), int(vals[1]), int(vals[2]), int(vals[3]), int(vals[4])]
    else:
        for i in range(5):
            cur[i] += int(vals[i])


def _snapshot_pending_decl_serves(
    db_path: Path | None,
) -> tuple[
    dict[tuple[str, str, str], tuple[int, int, int, int, int]],
    dict[tuple[str, str, str], tuple[int, int, int, int, int]],
]:
    if db_path is None:
        return {}, {}
    db_key = str(Path(db_path).resolve())
    with _DECL_SERVE_LOCK:
        entry = _DECL_SERVE_BUF.get(db_key)
        if not entry:
            return {}, {}
        daily_copy = {k: (v[0], v[1], v[2], v[3], v[4]) for k, v in entry["daily"].items()}
        hourly_copy = {k: (v[0], v[1], v[2], v[3], v[4]) for k, v in entry["hourly"].items()}
        return daily_copy, hourly_copy


def flush_declaration_serves(db_path: Path | None = None) -> int:
    """Flush buffered declaration-serve increments to SQLite in a single WAL batch transaction."""
    target_key = str(Path(db_path).resolve()) if db_path is not None else None
    extracted: list[
        tuple[
            str,
            Path,
            dict[tuple[str, str, str], list[int]],
            dict[tuple[str, str, str], list[int]],
        ]
    ] = []
    now_mono = time.monotonic()

    with _DECL_SERVE_LOCK:
        keys = [target_key] if target_key is not None else list(_DECL_SERVE_BUF.keys())
        for k in keys:
            entry = _DECL_SERVE_BUF.get(k)
            if not entry:
                continue
            d_map = entry["daily"]
            h_map = entry["hourly"]
            if not d_map and not h_map:
                entry["last_flush_mono"] = now_mono
                continue
            extracted.append((k, entry["path"], d_map, h_map))
            entry["daily"] = {}
            entry["hourly"] = {}
            entry["ops"] = 0
            entry["decls"] = 0
            entry["last_flush_mono"] = now_mono

    if not extracted:
        return 0

    cutoff_72h = (datetime.now(timezone.utc) - timedelta(hours=72)).strftime("%Y-%m-%dT%H")
    flushed_decls = 0

    for db_key, path_obj, d_map, h_map in extracted:
        try:
            path_obj.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(path_obj), timeout=3.0)
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute("PRAGMA busy_timeout=2000")
                _ensure_decl_serves_tables(conn)
                with conn:
                    if d_map:
                        conn.executemany(
                            """
                            INSERT INTO daily_decl_serves (
                                day, channel, endpoint,
                                request_count, declarations_served,
                                local_decls, elaborated_decls, upstream_decls
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(day, channel, endpoint) DO UPDATE SET
                                request_count = request_count + excluded.request_count,
                                declarations_served = declarations_served + excluded.declarations_served,
                                local_decls = local_decls + excluded.local_decls,
                                elaborated_decls = elaborated_decls + excluded.elaborated_decls,
                                upstream_decls = upstream_decls + excluded.upstream_decls
                            """,
                            [(d, ch, ep, *vals) for (d, ch, ep), vals in d_map.items()],
                        )
                    if h_map:
                        conn.executemany(
                            """
                            INSERT INTO hourly_decl_serves (
                                hour_utc, channel, endpoint,
                                request_count, declarations_served,
                                local_decls, elaborated_decls, upstream_decls
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(hour_utc, channel, endpoint) DO UPDATE SET
                                request_count = request_count + excluded.request_count,
                                declarations_served = declarations_served + excluded.declarations_served,
                                local_decls = local_decls + excluded.local_decls,
                                elaborated_decls = elaborated_decls + excluded.elaborated_decls,
                                upstream_decls = upstream_decls + excluded.upstream_decls
                            """,
                            [(hr, ch, ep, *vals) for (hr, ch, ep), vals in h_map.items()],
                        )
                        conn.execute(
                            "DELETE FROM hourly_decl_serves WHERE hour_utc < ?",
                            (cutoff_72h,),
                        )
                flushed_decls += sum(v[1] for v in d_map.values())
            finally:
                conn.close()
        except (sqlite3.Error, OSError):
            # Re-merge unsaved counts back into memory so transient lock contention drops zero counts.
            with _DECL_SERVE_LOCK:
                entry = _DECL_SERVE_BUF.setdefault(
                    db_key,
                    {
                        "path": path_obj,
                        "daily": {},
                        "hourly": {},
                        "ops": 0,
                        "decls": 0,
                        "last_flush_mono": time.monotonic(),
                    },
                )
                for dk, dv in d_map.items():
                    _merge_decl_bucket(entry["daily"], dk, dv)
                    entry["decls"] += dv[1]
                    entry["ops"] += 1
                for hk, hv in h_map.items():
                    _merge_decl_bucket(entry["hourly"], hk, hv)

    return flushed_decls


atexit.register(flush_declaration_serves)


def record_declarations_served(
    db_path: Path,
    *,
    endpoint: str,
    declarations_served: int,
    channel: str = "rest",
    request_count: int = 1,
    local_decls: int | None = None,
    elaborated_decls: int = 0,
    upstream_decls: int = 0,
    timestamp_utc: datetime | None = None,
    flush: bool = False,
) -> int:
    """Buffer and periodically flush served-declaration counters into ``analytics.db``.

    Designed for zero hot-path latency on multi-worker ASGI servers: increments accumulate in a
    process-local lock-guarded dict and flush in a single WAL batch transaction every few seconds
    (controlled by ``GIGALEAN_DECL_SERVE_FLUSH_SEC``, default 5s) or on threshold / shutdown.
    """
    flag = (os.environ.get("GIGALEAN_RECORD_DECL_SERVES", "1") or "1").strip().lower()
    if flag in {"0", "false", "no", "off"}:
        return 0

    total = max(0, int(declarations_served or 0))
    reqs = max(0, int(request_count or 0))
    if total <= 0:
        return 0

    elab_n = max(0, int(elaborated_decls or 0))
    up_n = max(0, int(upstream_decls or 0))
    if local_decls is None:
        local_n = max(0, total - elab_n - up_n)
    else:
        local_n = max(0, int(local_decls))

    dt = timestamp_utc or datetime.now(timezone.utc)
    day = dt.strftime("%Y-%m-%d")
    hour_utc = dt.strftime("%Y-%m-%dT%H")
    ch = _sanitize_serve_label(channel, "rest", max_len=24)
    ep = _sanitize_serve_label(endpoint, "unknown", max_len=48)
    delta = (reqs, total, local_n, elab_n, up_n)

    try:
        flush_interval = max(0.0, float(os.environ.get("GIGALEAN_DECL_SERVE_FLUSH_SEC", "5.0") or "5.0"))
    except ValueError:
        flush_interval = 5.0
    try:
        flush_ops = max(1, int(os.environ.get("GIGALEAN_DECL_SERVE_FLUSH_OPS", "50") or "50"))
    except ValueError:
        flush_ops = 50
    try:
        flush_decls = max(1, int(os.environ.get("GIGALEAN_DECL_SERVE_FLUSH_DECLS", "500") or "500"))
    except ValueError:
        flush_decls = 500

    path_obj = Path(db_path).resolve()
    db_key = str(path_obj)
    now_mono = time.monotonic()
    should_flush = bool(flush or flush_interval <= 0.0)

    with _DECL_SERVE_LOCK:
        entry = _DECL_SERVE_BUF.get(db_key)
        if entry is None:
            entry = {
                "path": path_obj,
                "daily": {},
                "hourly": {},
                "ops": 0,
                "decls": 0,
                "last_flush_mono": now_mono,
            }
            _DECL_SERVE_BUF[db_key] = entry
        _merge_decl_bucket(entry["daily"], (day, ch, ep), delta)
        _merge_decl_bucket(entry["hourly"], (hour_utc, ch, ep), delta)
        entry["ops"] += 1
        entry["decls"] += total
        if (
            entry["ops"] >= flush_ops
            or entry["decls"] >= flush_decls
            or (now_mono - float(entry["last_flush_mono"])) >= flush_interval
        ):
            should_flush = True

    if should_flush:
        flush_declaration_serves(path_obj)

    return total


def query_declarations_served_stats(db_path: Path | None) -> dict[str, Any]:
    """Return all-time, 24h, 7d, 30d, channel, and endpoint ``declarations_served`` counters.

    Overlays current-process unflushed deltas onto the read-only SQLite aggregates so callers
    observe freshly served declarations immediately with zero forced write I/O.
    """
    now = datetime.now(timezone.utc)
    today = now.date()
    start_7d = (today - timedelta(days=6)).isoformat()
    start_30d = (today - timedelta(days=29)).isoformat()
    cutoff_24h = (now - timedelta(hours=23)).strftime("%Y-%m-%dT%H")

    total_reqs = 0
    total_decls = 0
    total_local = 0
    total_elab = 0
    total_up = 0
    decls_7d = 0
    decls_30d = 0
    decls_24h = 0
    reqs_24h = 0
    by_channel: dict[str, int] = {"rest": 0, "mcp": 0}
    by_endpoint_map: dict[tuple[str, str], list[int]] = {}  # (channel, endpoint) -> [reqs, decls, elab]

    if db_path is not None:
        db_p = Path(db_path)
        if db_p.is_file():
            conn: sqlite3.Connection | None = None
            try:
                conn = sqlite3.connect(db_p.resolve().as_uri() + "?mode=ro", uri=True, timeout=3.0)
                conn.execute("PRAGMA query_only=ON")
                conn.execute("PRAGMA busy_timeout=3000")
                for row in conn.execute(
                    """
                    SELECT day, channel, endpoint,
                           request_count, declarations_served,
                           local_decls, elaborated_decls, upstream_decls
                    FROM daily_decl_serves
                    """
                ).fetchall():
                    d_s = str(row[0] or "")
                    ch_s = str(row[1] or "rest")
                    ep_s = str(row[2] or "unknown")
                    reqs = int(row[3] or 0)
                    decls = int(row[4] or 0)
                    loc = int(row[5] or 0)
                    elab = int(row[6] or 0)
                    up = int(row[7] or 0)

                    total_reqs += reqs
                    total_decls += decls
                    total_local += loc
                    total_elab += elab
                    total_up += up
                    if d_s >= start_7d:
                        decls_7d += decls
                    if d_s >= start_30d:
                        decls_30d += decls
                    by_channel[ch_s] = by_channel.get(ch_s, 0) + decls
                    ep_k = (ch_s, ep_s)
                    cur_e = by_endpoint_map.get(ep_k)
                    if cur_e is None:
                        by_endpoint_map[ep_k] = [reqs, decls, elab]
                    else:
                        cur_e[0] += reqs
                        cur_e[1] += decls
                        cur_e[2] += elab

                h_row = conn.execute(
                    """
                    SELECT COALESCE(SUM(request_count), 0), COALESCE(SUM(declarations_served), 0)
                    FROM hourly_decl_serves
                    WHERE hour_utc >= ?
                    """,
                    (cutoff_24h,),
                ).fetchone()
                if h_row:
                    reqs_24h += int(h_row[0] or 0)
                    decls_24h += int(h_row[1] or 0)
            except sqlite3.Error:
                pass
            finally:
                if conn is not None:
                    conn.close()

        # Overlay current-process unflushed deltas
        pending_daily, pending_hourly = _snapshot_pending_decl_serves(db_p)
        for (d_s, ch_s, ep_s), (reqs, decls, loc, elab, up) in pending_daily.items():
            total_reqs += reqs
            total_decls += decls
            total_local += loc
            total_elab += elab
            total_up += up
            if d_s >= start_7d:
                decls_7d += decls
            if d_s >= start_30d:
                decls_30d += decls
            by_channel[ch_s] = by_channel.get(ch_s, 0) + decls
            ep_k = (ch_s, ep_s)
            cur_e = by_endpoint_map.get(ep_k)
            if cur_e is None:
                by_endpoint_map[ep_k] = [reqs, decls, elab]
            else:
                cur_e[0] += reqs
                cur_e[1] += decls
                cur_e[2] += elab

        for (hr_s, _ch_s, _ep_s), (reqs, decls, _loc, _elab, _up) in pending_hourly.items():
            if hr_s >= cutoff_24h:
                reqs_24h += reqs
                decls_24h += decls

    by_endpoint = [
        {
            "channel": ch_s,
            "endpoint": ep_s,
            "requests": vals[0],
            "declarations_served": vals[1],
            "elaborated_declarations_served": vals[2],
        }
        for (ch_s, ep_s), vals in sorted(
            by_endpoint_map.items(),
            key=lambda kv: (-kv[1][1], -kv[1][0], kv[0][0], kv[0][1]),
        )[:20]
    ]

    return {
        "declarations_served": total_decls,
        "declarations_served_24h": decls_24h,
        "declarations_served_7d": decls_7d,
        "declarations_served_30d": decls_30d,
        "local_declarations_served": total_local,
        "elaborated_declarations_served": total_elab,
        "upstream_declarations_served": total_up,
        "decl_serve_requests": total_reqs,
        "decl_serve_requests_24h": reqs_24h,
        "decl_serves_by_channel": by_channel,
        "decl_serves_by_endpoint": by_endpoint,
    }


def record_search_hits(
    db_path: Path,
    pairs: list[tuple[str, str]] | tuple[tuple[str, str], ...],
    *,
    max_pairs: int = 25,
) -> int:
    """Best-effort, non-throwing counter of queried `(repo, path)` hits for Lane 0 T0 scheduling & query-weighted T0%."""
    flag = (os.environ.get("GIGALEAN_RECORD_HOT_HITS", "1") or "1").strip().lower()
    if flag in {"0", "false", "no", "off"}:
        return 0
    if not pairs:
        return 0

    counts: dict[tuple[str, str], int] = {}
    for raw_repo, raw_path in pairs:
        repo = str(raw_repo or "").strip()
        rel_path = str(raw_path or "").replace("\\", "/").lstrip("./")
        if not repo or not rel_path or "/" not in repo:
            continue
        key = (repo, rel_path)
        if key not in counts and len(counts) >= max(1, int(max_pairs)):
            continue
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return 0

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        db_p = Path(db_path)
        db_p.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_p), timeout=2.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=1500")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hot_file_hits (
                    repo TEXT NOT NULL,
                    path TEXT NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    last_hit_utc TEXT NOT NULL,
                    PRIMARY KEY (repo, path)
                )
                """
            )
            conn.executemany(
                """
                INSERT INTO hot_file_hits (repo, path, hit_count, last_hit_utc)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(repo, path) DO UPDATE SET
                    hit_count = hit_count + excluded.hit_count,
                    last_hit_utc = excluded.last_hit_utc
                """,
                [(r, p, cnt, now) for (r, p), cnt in counts.items()],
            )
            conn.commit()
            return sum(counts.values())
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return 0


def query_hot_files(db_path: Path | None, *, limit: int = 10000) -> dict[tuple[str, str], int]:
    """Read-only lookup of top queried `(repo, path) -> hit_count` pairs from `analytics.db`."""
    if db_path is None:
        return {}
    db_p = Path(db_path)
    if not db_p.is_file():
        return {}
    try:
        conn = sqlite3.connect(db_p.resolve().as_uri() + "?mode=ro", uri=True, timeout=3.0)
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=3000")
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute(
            """
            SELECT repo, path, hit_count
            FROM hot_file_hits
            WHERE hit_count > 0
            ORDER BY hit_count DESC
            LIMIT ?
            """,
            (max(1, min(int(limit), 100000)),),
        ).fetchall()
        return {(str(r[0]), str(r[1]).replace("\\", "/").lstrip("./")): int(r[2] or 0) for r in rows}
    except sqlite3.Error:
        return {}
    finally:
        conn.close()


def query_hot_repo_hits(db_path: Path | None, *, limit: int = 5000) -> dict[str, int]:
    """Read-only lookup of total queried hit counts aggregated per repository."""
    if db_path is None:
        return {}
    db_p = Path(db_path)
    if not db_p.is_file():
        return {}
    try:
        conn = sqlite3.connect(db_p.resolve().as_uri() + "?mode=ro", uri=True, timeout=3.0)
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=3000")
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute(
            """
            SELECT repo, SUM(hit_count) AS total_hits
            FROM hot_file_hits
            WHERE hit_count > 0
            GROUP BY repo
            ORDER BY total_hits DESC
            LIMIT ?
            """,
            (max(1, min(int(limit), 50000)),),
        ).fetchall()
        return {str(r[0]): int(r[1] or 0) for r in rows}
    except sqlite3.Error:
        return {}
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GigaLean permanent SQLite analytics rollup")
    parser.add_argument("--db", default="", help="Path to analytics.db (defaults to GIGALEAN_ANALYTICS_DB)")
    parser.add_argument("--log-glob", default="/mnt/gigalean-data/logs/access.log*", help="Caddy JSON access log glob")
    parser.add_argument("--ingest", action="store_true", help="Ingest new Caddy log lines into analytics.db")
    parser.add_argument("--summary", action="store_true", help="Print JSON summary")
    parser.add_argument("--days", default="30", help="Summary window in days or 'all'")
    parser.add_argument("--include-monitors", action="store_true", help="Include health monitors in top lists")
    args = parser.parse_args(argv)

    db_path = Path(args.db).resolve() if args.db else resolve_analytics_db_path()

    if args.ingest or not args.summary:
        res = ingest_caddy_logs(db_path, log_glob=args.log_glob)
        print(json.dumps(res, indent=2))
    if args.summary:
        d_arg = None if str(args.days).strip().lower() == "all" else int(args.days)
        summary = query_analytics_summary(db_path, days=d_arg, include_monitors=args.include_monitors)
        print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
