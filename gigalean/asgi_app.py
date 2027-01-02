"""High-performance production ASGI server for MIT CBA GigaLean (https://api.gigalean.org).

Designed for multi-worker Uvicorn (uvloop + httptools) on Fly.io behind Cloudflare CDN:
- Per-worker persistent read-only SQLite FTS5 connection with 256 MiB mmap_size + 64 MiB page cache
- In-memory LRU caches for SHA-pinned declaration slicing, imports, and megatheorem audits
- Cloudflare-friendly Cache-Control + CORS headers
- Full Streamable HTTP MCP 2025-11-25 (/mcp/v1), REST (/api/v1/*), HEAD /health, and proof submissions
"""

from __future__ import annotations

import asyncio
import base64
import fcntl
import gzip
import hashlib
import json
import mimetypes
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, unquote

from .common import github_blob_url, raw_github_url, read_json, repo_slug, utcnow_iso, write_json
from .decl_identity import is_commit, read_error
from .lean_to_english import translate_declarations, translate_lean
from .loogle_engine import StaleSnapshotError, parse_optional_bool
from .mcp_server import (
    GigaLeanMCPCore,
    MCP_PROTOCOL_VERSION,
    MCP_TOOLS,
    READ_ROUTES,
    SERVER_INFO,
    read_request,
    write_auth_enforced,
)
from .profiles import ProfileAuthError
from .snapshot import lean_version_matches
from .submissions import (
    audit_lean_code,
    get_submission,
    get_submission_receipt,
    list_submissions,
    render_formalization_yaml,
    save_submission,
)
from .analytics import (
    count_served_declarations_from_hits,
    flush_declaration_serves,
    query_analytics_summary,
    query_declarations_served_stats,
    record_declarations_served,
    record_search_hits,
    record_site_event,
    resolve_analytics_db_path,
)
from .clm_bridge import DEFAULT_LEAN_TOOLCHAIN
from .spec_alignment import audit_statement_alignment
from .t0_corpus import (
    assurance_rank_boost,
    claim_t0_projects,
    enrich_hits_with_assurance,
    get_verified_cone_hashes,
    list_base_pools,
    query_cone_receipt,
    query_file_t0,
    query_t0_coverage,
    record_cone_receipts,
    record_project_runs_batch,
    release_t0_project_leases,
    renew_t0_project_leases,
    resolve_t0_receipts_db_path,
    select_unverified_t0_work_queue,
    validate_receipt_soundness,
)
from .t0_replay import (
    forward_replay_over_unix_socket,
    replay_olean_bundle_t0,
    verify_github_oidc_jwt,
    writeback_t0_receipt_for_vbm,
)
from .t0_verifier import find_turbo_lean_binary, read_verifier_status, resolve_t0_state_dir
from .t3_audit import (
    export_t0_work_queue,
    query_file_t3,
    query_repo_t3,
    query_t3_summary,
    resolve_t3_db_path,
)

REPO_ROOT = Path(os.environ.get("GIGALEAN_ROOT", Path(__file__).resolve().parent.parent)).resolve()
MIRROR_ROOT = os.environ.get("GIGALEAN_MIRROR_ROOT") or None
MAX_POST_BYTES = int(os.environ.get("GIGALEAN_MAX_POST_BYTES", str(512 * 1024)))
T0_MAX_POST_BYTES = int(os.environ.get("GIGALEAN_T0_MAX_POST_BYTES", str(8 * 1024 * 1024)))
T0_REPLAY_MAX_POST_BYTES = int(os.environ.get("GIGALEAN_T0_REPLAY_MAX_POST_BYTES", str(96 * 1024 * 1024)))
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

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._clock = time.monotonic if clock is None else clock
        self.enabled = os.environ.get("GIGALEAN_RATE_LIMIT_ENABLED", "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )
        self.api_keys = {
            k.strip()
            for k in (
                os.environ.get("GIGALEAN_API_KEYS", "")
                + ","
                + os.environ.get("GIGALEAN_T0_WORKER_KEYS", "")
            ).split(",")
            if k.strip()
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
            "replay": (
                max(1.0, float(os.environ.get("GIGALEAN_RATE_LIMIT_REPLAY_RPM", "30") or "30")),
                max(1.0, float(os.environ.get("GIGALEAN_RATE_LIMIT_REPLAY_BURST", "10") or "10")),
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
        if method == "POST" and norm in {"/api/v1/vbm/register", "/api/v1/vbm/blocks"}:
            return "vbm"
        if method == "POST" and norm == "/api/v1/t0/replay":
            return "replay"
        if method == "POST" and norm in {
            "/mcp",
            "/mcp/v1",
            "/api/v1/audit-lean",
            "/api/v1/spec-audit",
            "/api/v1/translate",
            "/api/v1/decls/batch",
            "/api/v1/typesearch",
            "/api/v1/loogle",
            "/api/v1/typesearch/batch",
            "/api/v1/loogle/batch",
            "/api/v1/search/hybrid",
            "/api/v1/subgoal-retrieve",
            "/api/v1/analytics/event",
        }:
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
        now = self._clock()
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
        # Anchor state/staging/snapshots at the data volume root (never nested inside snapshots/snap-xxx/).
        base_dir = self.decls_db_path.parent
        if base_dir.parent.name == "snapshots":
            base_dir = base_dir.parent.parent
        self.state_dir = base_dir
        self.staging_dir = self.state_dir / "staging"
        self.staging_db_path = self.staging_dir / "gigalean_decls.staging.db"
        self.snapshots_dir = self.state_dir / "snapshots"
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
        # NEVER write in-place to the live serving SQLite file.
        # Stage all incremental index writes into a separate DB and swap atomically via snapshots/current.
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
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
            str(self.staging_db_path),
            "--seed-from",
            str(self.decls_db_path),
            "--staging-swap",
            "--snapshots-dir",
            str(self.snapshots_dir),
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
                        "db_path": str(self.staging_db_path),
                        "live_db_path": str(self.decls_db_path),
                        "mode": "staging_swap",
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
                    "db_path": str(self.staging_db_path),
                    "live_db_path": str(self.decls_db_path),
                    "mode": "staging_swap",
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
            "mode": "staging_swap",
            "staging_db_path": str(self.staging_db_path),
            "workers": int(doc.get("workers") or self.workers),
            "started_at_utc": doc.get("started_at_utc"),
            "finished_at_utc": doc.get("finished_at_utc"),
            "exit_code": doc.get("exit_code"),
            "log_tail": tail,
        }


class ProductionGigaLeanRuntime:
    """Lock-free immutable SQLite reader + cached declaration/shard/metadata dispatcher for ASGI workers."""

    def __init__(self, repo_root: Path = REPO_ROOT, mirror_root: str | None = MIRROR_ROOT) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.core = GigaLeanMCPCore(self.repo_root, mirror_root=mirror_root)
        self.db_path = self.core.env._ensure_db()
        self._decl_cache = _LRUCache(DECL_CACHE_MAX)
        self._shard_locks_guard = threading.Lock()
        self._shard_locks: dict[str, threading.Lock] = {}
        shards_env = os.environ.get("GIGALEAN_SHARDS_DIR", "").strip()
        self.shards_dir = (
            Path(shards_env).resolve()
            if shards_env
            else (self.core.loogle.db_path.parent / "shards").resolve()
        )

        # Pre-load hot read-only JSON snapshots in RAM (keyed by snapshot_id for /api/v1/stats)
        self._summary_cache: tuple[str, bytes] | None = None
        self._domains_bytes = self._encode_json({"domains": self.core.env.domains()})
        self._trending_cache: tuple[float, float, dict[str, Any], frozenset[str]] | None = None
        self._ts_stats_cache: dict[bool, tuple[float, dict[str, Any]]] = {}
        self._t0_coverage_cache: dict[tuple[str, str, str, int], tuple[float, dict[str, Any]]] = {}
        self._t0_coverage_stale: set[tuple[str, str, str, int]] = set()
        self._t0_coverage_refreshing: set[tuple[str, str, str, int]] = set()
        self._t0_coverage_lock = threading.Lock()
        self._t0_queue_cache: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] = {}
        self._t0_queue_stale: set[tuple[Any, ...]] = set()
        self._t0_queue_refreshing: set[tuple[Any, ...]] = set()
        self._t0_queue_lock = threading.Lock()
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

    def snapshot_id(self) -> str:
        return self.core.env.snapshot_id()

    def summary_bytes(self) -> bytes:
        snap_id = self.snapshot_id()
        cached = self._summary_cache
        if cached is not None and cached[0] == snap_id:
            return cached[1]
        data = self._encode_json(self.core.env.stats())
        self._summary_cache = (snap_id, data)
        return data

    def warmup_pools(self) -> None:
        """Warm immutable read-only SQLite pools on worker startup."""
        with self.core.env.snapshots.acquire() as handle:
            if handle.files_pool is not None:
                with handle.files_pool.acquire() as conn:
                    conn.execute("SELECT 1").fetchone()
            if handle.lookup_pool is not None:
                with handle.lookup_pool.acquire() as conn:
                    conn.execute("SELECT 1").fetchone()
            elif handle.decls_pool is not None:
                with handle.decls_pool.acquire() as conn:
                    conn.execute("SELECT 1").fetchone()

    def close(self) -> None:
        self.core.env.snapshots.close()

    def _get_shard_lock(self, key: str) -> threading.Lock:
        with self._shard_locks_guard:
            lk = self._shard_locks.get(key)
            if lk is None:
                lk = threading.Lock()
                self._shard_locks[key] = lk
            return lk

    def get_or_build_repo_shard(
        self,
        repo: str,
        commit_sha: str,
        *,
        exclude_private: bool = True,
        timing_out: dict[str, float] | None = None,
    ) -> tuple[Path, str, str, str]:
        """Return (shard_gz_path, sha256_hex, active_commit_sha, snapshot_id), caching atomically on disk."""
        t0 = time.monotonic()
        snap_id, active_sha, _tc, row_iter = self.core.loogle.iter_repo_shard_rows(
            repo, commit_sha, exclude_private=exclude_private
        )
        suffix = "pub" if exclude_private else "all"
        slug = repo_slug(repo)
        shard_dir = self.shards_dir / snap_id
        gz_path = shard_dir / f"{slug}-{active_sha}-{suffix}.jsonl.gz"
        sha_path = shard_dir / f"{slug}-{active_sha}-{suffix}.sha256"

        if gz_path.is_file() and sha_path.is_file():
            digest = sha_path.read_text(encoding="utf-8").strip()
            if len(digest) == 64:
                if timing_out is not None:
                    timing_out["db_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
                return gz_path, digest, active_sha, snap_id

        lk = self._get_shard_lock(str(gz_path))
        with lk:
            if gz_path.is_file() and sha_path.is_file():
                digest = sha_path.read_text(encoding="utf-8").strip()
                if len(digest) == 64:
                    if timing_out is not None:
                        timing_out["db_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
                    return gz_path, digest, active_sha, snap_id

            shard_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=str(shard_dir), prefix=f".{slug}.", suffix=".jsonl.gz.tmp")
            os.close(fd)
            tmp_path = Path(tmp_name)
            hasher = hashlib.sha256()
            try:
                # Stream JSONL directly through gzip + sha256 writer in O(1) RAM
                class _HashingSink:
                    def __init__(self, raw_fh: Any) -> None:
                        self._fh = raw_fh

                    def write(self, data: bytes) -> int:
                        hasher.update(data)
                        return self._fh.write(data)

                    def flush(self) -> None:
                        self._fh.flush()

                with tmp_path.open("wb") as raw_fh:
                    sink = _HashingSink(raw_fh)
                    with gzip.GzipFile(filename="", mode="wb", fileobj=sink, compresslevel=5, mtime=0) as gz_fh:
                        for rec in row_iter:
                            line = (json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
                            gz_fh.write(line)
                digest = hasher.hexdigest()
                tmp_path.replace(gz_path)
                sha_tmp = shard_dir / f".{slug}.{os.getpid()}.sha256.tmp"
                sha_tmp.write_text(digest + "\n", encoding="utf-8")
                sha_tmp.replace(sha_path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
            if timing_out is not None:
                timing_out["db_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
            return gz_path, digest, active_sha, snap_id

    def get_trending(
        self,
        *,
        category: str | None = None,
        domain: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        tpath = self.repo_root / "api" / "trending.json"
        rpath = self.repo_root / "config" / "registry.json"
        mtime = tpath.stat().st_mtime if tpath.is_file() else -1.0
        rmtime = rpath.stat().st_mtime if rpath.is_file() else -1.0
        if (
            self._trending_cache is None
            or self._trending_cache[0] != mtime
            or self._trending_cache[1] != rmtime
        ):
            doc = read_json(tpath, {}) if tpath.is_file() else {}
            if not isinstance(doc, dict):
                doc = {}
            reg = read_json(rpath, {}) if rpath.is_file() else {}
            raw_excl = reg.get("trending_exclude") if isinstance(reg, dict) else None
            excluded = frozenset(
                str(item).strip().lower()
                for item in (raw_excl if isinstance(raw_excl, list) else [])
                if str(item).strip()
            )
            self._trending_cache = (mtime, rmtime, doc, excluded)
        doc = self._trending_cache[2]
        excluded = self._trending_cache[3]
        lim = max(1, min(int(limit or 25), 100))
        dom_filter = (domain or "").strip().lower()

        def _filter(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            out = items
            if excluded:
                out = [x for x in out if str(x.get("repo") or "").strip().lower() not in excluded]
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

    def typesearch_stats_cached(self, *, include_repos: bool = False) -> dict[str, Any]:
        """Cache `/api/v1/typesearch/stats` index metadata in RAM for 30s while keeping telemetry live."""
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
        try:
            serve_stats = query_declarations_served_stats(resolve_analytics_db_path(self.repo_root))
            out.update(serve_stats)
        except Exception:
            out.setdefault("declarations_served", 0)
            out.setdefault("declarations_served_24h", 0)
            out.setdefault("declarations_served_7d", 0)
            out.setdefault("declarations_served_30d", 0)
            out.setdefault("local_declarations_served", 0)
            out.setdefault("elaborated_declarations_served", 0)
            out.setdefault("upstream_declarations_served", 0)
            out.setdefault("decl_serve_requests", 0)
            out.setdefault("decl_serve_requests_24h", 0)
            out.setdefault("decl_serves_by_channel", {"rest": 0, "mcp": 0})
            out.setdefault("decl_serves_by_endpoint", [])
        return out

    def record_rest_decl_serve(
        self,
        endpoint: str,
        *,
        hits: list[Any] | None = None,
        declarations_served: int | None = None,
        local_decls: int | None = None,
        elaborated_decls: int = 0,
        upstream_decls: int = 0,
    ) -> None:
        """Best-effort, zero-latency recording of declarations served on REST routes."""
        try:
            if hits is not None:
                total, loc_n, elab_n, up_n = count_served_declarations_from_hits(hits)
            else:
                total = max(0, int(declarations_served or 0))
                elab_n = max(0, int(elaborated_decls or 0))
                up_n = max(0, int(upstream_decls or 0))
                loc_n = max(0, int(local_decls)) if local_decls is not None else max(0, total - elab_n - up_n)
            if total <= 0:
                return
            record_declarations_served(
                resolve_analytics_db_path(self.repo_root),
                endpoint=endpoint,
                channel="rest",
                declarations_served=total,
                local_decls=loc_n,
                elaborated_decls=elab_n,
                upstream_decls=up_n,
            )
        except Exception:
            pass

    def _t0_coverage_swr_sec(self) -> float:
        try:
            return max(0.0, float(os.environ.get("GIGALEAN_T0_COVERAGE_SWR_SEC", "0")))
        except ValueError:
            return 0.0

    def _t0_queue_swr_sec(self) -> float:
        raw = os.environ.get("GIGALEAN_T0_QUEUE_SWR_SEC")
        if raw is None or raw.strip() == "":
            return self._t0_coverage_swr_sec()
        try:
            return max(0.0, float(raw))
        except ValueError:
            return self._t0_coverage_swr_sec()

    def invalidate_t0_coverage_cache(self) -> None:
        """Clear or mark stale cached `/api/v1/t0/coverage` and `/api/v1/t0/queue` snapshots after new T0 writes."""
        cov_swr = self._t0_coverage_swr_sec()
        stale = getattr(self, "_t0_coverage_stale", None)
        if stale is None:
            stale = set()
            self._t0_coverage_stale = stale
        with self._t0_coverage_lock:
            if cov_swr > 0.0:
                stale.update(self._t0_coverage_cache.keys())
            else:
                self._t0_coverage_cache.clear()
                stale.clear()

        q_swr = self._t0_queue_swr_sec()
        q_stale = getattr(self, "_t0_queue_stale", None)
        if q_stale is None:
            q_stale = set()
            self._t0_queue_stale = q_stale
        with self._t0_queue_lock:
            if q_swr > 0.0:
                q_stale.update(self._t0_queue_cache.keys())
            else:
                self._t0_queue_cache.clear()
                q_stale.clear()

    def t0_queue_cached(
        self,
        *,
        limit: int = 200,
        min_unverified_files: int = 1,
        toolchain: str | None = None,
        prefer_warmed_pools: bool = True,
        shard_index: int | None = None,
        shard_count: int = 1,
        priority_lane: int | None = None,
        max_priority_lane: int | None = None,
        min_project_files: int | None = None,
        max_project_files: int | None = None,
        skip_failed_same_sha: bool = True,
    ) -> list[dict[str, Any]]:
        """Cache `/api/v1/t0/queue` in RAM (default 30s TTL) with single-flight locking and optional SWR."""
        try:
            ttl = max(0.0, float(os.environ.get("GIGALEAN_T0_QUEUE_CACHE_TTL_SEC", "30")))
        except ValueError:
            ttl = 30.0
        swr = self._t0_queue_swr_sec()
        max_stale = max(ttl * 5.0, 300.0)
        t3_p = resolve_t3_db_path(self.repo_root)
        t0_p = resolve_t0_receipts_db_path(self.repo_root, t3_db_path=t3_p)
        analytics_p = resolve_analytics_db_path(self.repo_root)
        repos_json_p = self.repo_root / "api" / "repos.json"
        key = (
            str(t3_p),
            str(t0_p),
            str(analytics_p),
            str(repos_json_p),
            int(limit),
            int(min_unverified_files),
            toolchain or "",
            bool(prefer_warmed_pools),
            shard_index,
            int(shard_count),
            priority_lane,
            max_priority_lane,
            min_project_files,
            max_project_files,
            bool(skip_failed_same_sha),
        )

        q_stale = getattr(self, "_t0_queue_stale", None)
        if q_stale is None:
            q_stale = set()
            self._t0_queue_stale = q_stale
        q_refreshing = getattr(self, "_t0_queue_refreshing", None)
        if q_refreshing is None:
            q_refreshing = set()
            self._t0_queue_refreshing = q_refreshing

        def _store_locked(fresh_val: list[dict[str, Any]]) -> None:
            if len(self._t0_queue_cache) >= 256 and key not in self._t0_queue_cache:
                oldest_k = min(self._t0_queue_cache.items(), key=lambda kv: kv[1][0])[0]
                self._t0_queue_cache.pop(oldest_k, None)
                q_stale.discard(oldest_k)
            self._t0_queue_cache[key] = (time.monotonic(), fresh_val)
            q_stale.discard(key)

        def _spawn_bg_refresh() -> None:
            def _worker() -> None:
                try:
                    fresh = select_unverified_t0_work_queue(
                        t3_p,
                        t0_p,
                        limit=limit,
                        min_unverified_files=min_unverified_files,
                        toolchain=toolchain,
                        prefer_warmed_pools=prefer_warmed_pools,
                        shard_index=shard_index,
                        shard_count=shard_count,
                        analytics_db_path=analytics_p,
                        repos_json_path=repos_json_p,
                        priority_lane=priority_lane,
                        max_priority_lane=max_priority_lane,
                        min_project_files=min_project_files,
                        max_project_files=max_project_files,
                        skip_failed_same_sha=skip_failed_same_sha,
                    )
                    with self._t0_queue_lock:
                        _store_locked(fresh)
                except Exception:
                    pass
                finally:
                    with self._t0_queue_lock:
                        q_refreshing.discard(key)

            t = threading.Thread(target=_worker, daemon=True, name="t0-queue-swr")
            t.start()

        now = time.monotonic()
        if ttl > 0.0:
            with self._t0_queue_lock:
                cached = self._t0_queue_cache.get(key)
                if cached is not None:
                    age = now - cached[0]
                    is_stale = key in q_stale
                    if age < ttl and not is_stale:
                        return list(cached[1])
                    if swr > 0.0 and age < max_stale:
                        if age >= swr and key not in q_refreshing:
                            q_refreshing.add(key)
                            _spawn_bg_refresh()
                        return list(cached[1])

        with self._t0_queue_lock:
            now = time.monotonic()
            if ttl > 0.0:
                cached = self._t0_queue_cache.get(key)
                if cached is not None:
                    age = now - cached[0]
                    is_stale = key in q_stale
                    if age < ttl and not is_stale:
                        return list(cached[1])
                    if swr > 0.0 and age < max_stale:
                        if age >= swr and key not in q_refreshing:
                            q_refreshing.add(key)
                            _spawn_bg_refresh()
                        return list(cached[1])
            fresh = select_unverified_t0_work_queue(
                t3_p,
                t0_p,
                limit=limit,
                min_unverified_files=min_unverified_files,
                toolchain=toolchain,
                prefer_warmed_pools=prefer_warmed_pools,
                shard_index=shard_index,
                shard_count=shard_count,
                analytics_db_path=analytics_p,
                repos_json_path=repos_json_p,
                priority_lane=priority_lane,
                max_priority_lane=max_priority_lane,
                min_project_files=min_project_files,
                max_project_files=max_project_files,
                skip_failed_same_sha=skip_failed_same_sha,
            )
            if ttl > 0.0:
                _store_locked(fresh)
            return list(fresh)

    def t0_coverage_cached(self, *, top_pools: int = 20) -> dict[str, Any]:
        """Cache `/api/v1/t0/coverage` in RAM (default 60s TTL) with optional stale-while-revalidate."""
        try:
            ttl = max(0.0, float(os.environ.get("GIGALEAN_T0_COVERAGE_CACHE_TTL_SEC", "60")))
        except ValueError:
            ttl = 60.0
        swr = self._t0_coverage_swr_sec()
        max_stale = max(ttl * 5.0, 300.0)
        t3_p = resolve_t3_db_path(self.repo_root)
        t0_p = resolve_t0_receipts_db_path(self.repo_root, t3_db_path=t3_p)
        analytics_p = resolve_analytics_db_path(self.repo_root)
        key = (str(t3_p), str(t0_p), str(analytics_p), int(top_pools))

        stale = getattr(self, "_t0_coverage_stale", None)
        if stale is None:
            stale = set()
            self._t0_coverage_stale = stale
        refreshing = getattr(self, "_t0_coverage_refreshing", None)
        if refreshing is None:
            refreshing = set()
            self._t0_coverage_refreshing = refreshing

        def _spawn_bg_refresh() -> None:
            def _worker() -> None:
                try:
                    fresh = query_t0_coverage(t3_p, t0_p, analytics_db_path=analytics_p, top_pools=top_pools)
                    with self._t0_coverage_lock:
                        if len(self._t0_coverage_cache) >= 16:
                            self._t0_coverage_cache.clear()
                        self._t0_coverage_cache[key] = (time.monotonic(), fresh)
                        stale.discard(key)
                except Exception:
                    pass
                finally:
                    with self._t0_coverage_lock:
                        refreshing.discard(key)

            t = threading.Thread(target=_worker, daemon=True, name="t0-coverage-swr")
            t.start()

        now = time.monotonic()
        if ttl > 0.0:
            with self._t0_coverage_lock:
                cached = self._t0_coverage_cache.get(key)
                if cached is not None:
                    age = now - cached[0]
                    is_stale = key in stale
                    if age < ttl and not is_stale:
                        return dict(cached[1])
                    if swr > 0.0 and age < max_stale:
                        if age >= swr and key not in refreshing:
                            refreshing.add(key)
                            _spawn_bg_refresh()
                        return dict(cached[1])

        with self._t0_coverage_lock:
            now = time.monotonic()
            if ttl > 0.0:
                cached = self._t0_coverage_cache.get(key)
                if cached is not None:
                    age = now - cached[0]
                    if age < ttl and key not in stale:
                        return dict(cached[1])
                    if swr > 0.0 and age < max_stale:
                        if age >= swr and key not in refreshing:
                            refreshing.add(key)
                            _spawn_bg_refresh()
                        return dict(cached[1])
            fresh = query_t0_coverage(t3_p, t0_p, analytics_db_path=analytics_p, top_pools=top_pools)
            if ttl > 0.0:
                if len(self._t0_coverage_cache) >= 16:
                    self._t0_coverage_cache.clear()
                self._t0_coverage_cache[key] = (time.monotonic(), fresh)
                stale.discard(key)
            return dict(fresh)

    def search_fast(
        self,
        query: str,
        *,
        domain: str | None = None,
        repo: str | None = None,
        assistant: str | None = None,
        tier: str | None = None,
        sorry_free: bool = True,
        t0_only: bool = False,
        lean_version: str | None = None,
        commit_sha: str | None = None,
        limit: int = 25,
        timing_out: dict[str, float] | None = None,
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
        lim = max(1, min(MAX_LIMIT, int(limit)))
        fetch_lim = min(600, lim * 10) if t0_only else (min(500, lim * 6) if (lean_version or commit_sha or sorry_free) else lim)

        timeout_sec = max(0.2, float(os.environ.get("GIGALEAN_SQLITE_QUERY_TIMEOUT_SEC", "3.0") or "3.0"))
        t_db = time.monotonic()
        with self.core.env.snapshots.acquire() as handle:
            if handle.files_pool is None:
                if timing_out is not None:
                    timing_out["db_ms"] = 0.0
                return []
            sf_col = "sorry_free" if handle.files_has_sorry_free else "'1'"
            q_clauses = list(clauses)
            q_params = list(params)
            if sorry_free and handle.files_has_sorry_free:
                q_clauses.append("sorry_free != '0'")
            q_params.append(fetch_lim)
            sql = (
                f"SELECT repo, path, module, ext, domain, subarea, paper_id, tier, assistant, {sf_col}, bm25(files_fts) AS rank "
                f"FROM files_fts WHERE {' AND '.join(q_clauses)} ORDER BY rank LIMIT ?"
            )
            with handle.files_pool.acquire() as conn:
                deadline = time.monotonic() + timeout_sec
                conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
                try:
                    rows = conn.execute(sql, q_params).fetchall()
                except sqlite3.OperationalError:
                    rows = []
                finally:
                    conn.set_progress_handler(None, 0)
            sorry_map = (
                self.core.loogle.sorry_files_for_candidates([(str(r[0]), str(r[1])) for r in rows])
                if rows
                else {}
            )
            if timing_out is not None:
                timing_out["db_ms"] = round((time.monotonic() - t_db) * 1000.0, 2)
            rmap = self.core.env._repo_map()
            csha_filter = (commit_sha or "").strip().lower()
            candidates: list[dict[str, Any]] = []
            for r_name, path, module, ext, dom, sub, pid, t, a, row_sf, rank in rows:
                file_sorry_cnt = int(sorry_map.get((str(r_name), str(path)), 0))
                is_file_sorry_free = (file_sorry_cnt == 0) and (str(row_sf) != "0")
                if sorry_free and not is_file_sorry_free:
                    continue
                rmeta = rmap.get(r_name, {})
                sha = handle.commit_sha_for(r_name) or rmeta.get("default_branch", "main")
                toolchain = handle.toolchain_for(r_name)
                if lean_version and not lean_version_matches(toolchain, lean_version):
                    continue
                if csha_filter and not (sha.lower() == csha_filter or sha.lower().startswith(csha_filter)):
                    continue
                candidates.append(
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
                        "sorry_free": is_file_sorry_free,
                        "sorry_count": file_sorry_cnt,
                        "head_sha": sha,
                        "commit_sha": sha,
                        "lean_toolchain": toolchain,
                        "snapshot_id": handle.snapshot_id,
                        "rank": round(float(rank), 4),
                        "blob_url": github_blob_url(r_name, sha, path),
                        "raw_url": raw_github_url(r_name, sha, path),
                    }
                )
            t3_p = resolve_t3_db_path(self.repo_root)
            t0_p = resolve_t0_receipts_db_path(self.repo_root, t3_db_path=t3_p)
            enrich_hits_with_assurance(candidates, t3_db_path=t3_p, t0_db_path=t0_p)
            if t0_only:
                candidates = [h for h in candidates if h.get("t0_verified")]
            for h in candidates:
                boost = assurance_rank_boost(h.get("assurance_level"))
                if boost:
                    h["rank"] = round(float(h["rank"]) - boost, 4)
            candidates.sort(key=lambda h: float(h.get("rank") or 0.0))
            results = candidates[:lim]
            if results:
                try:
                    record_search_hits(
                        resolve_analytics_db_path(self.repo_root),
                        [(str(h.get("repo") or ""), str(h.get("path") or "")) for h in results],
                    )
                except Exception:
                    pass
            return results

    def papers_fast(
        self,
        query: str = "",
        *,
        domain: str | None = None,
        limit: int = 25,
        timing_out: dict[str, float] | None = None,
    ) -> list[dict[str, Any]]:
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
        t_db = time.monotonic()
        with self.core.env.snapshots.acquire() as handle:
            if handle.files_pool is None:
                if timing_out is not None:
                    timing_out["db_ms"] = 0.0
                return []
            with handle.files_pool.acquire() as conn:
                rows = conn.execute(sql, params).fetchall()
        if timing_out is not None:
            timing_out["db_ms"] = round((time.monotonic() - t_db) * 1000.0, 2)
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

    def read_cached(
        self,
        route: str,
        qs: dict[str, list[str]],
        *,
        timing_out: dict[str, float] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        # Exact reads must revalidate repo_state. Unpinned mirrors may change in place.
        if route == "/api/v1/decl":
            return read_request(self.core, route, qs, timing_out=timing_out)
        repo = qs.get("repo", [""])[0]
        sha = (self.core.env.repo_info(repo) or {}).get("head_sha")
        snap_id = self.snapshot_id()
        if not is_commit(sha):
            return read_request(self.core, route, qs, timing_out=timing_out)
        key = (route, snap_id, repo, sha, *(qs.get(k, [None])[0] for k in ("path", "cursor", "after_id", "max_decls")))
        hit = self._decl_cache.get(key)
        if hit is not None:
            return 200, hit
        status, out = read_request(self.core, route, qs, timing_out=timing_out)
        if status == 200 and out.get("head_sha") == sha:
            self._decl_cache.set(key, out)
        return status, out

    def read_decls_cached(self, repo: str, path: str) -> dict[str, Any]:
        status, out = self.read_cached("/api/v1/decls", {"repo": [repo], "path": [path]})
        if status != 200:
            raise ValueError(out["error"])
        return out


_CORS_HEADERS: list[tuple[bytes, bytes]] = [
    (b"access-control-allow-origin", b"*"),
    (b"access-control-allow-methods", b"GET, HEAD, POST, DELETE, OPTIONS"),
    (b"access-control-allow-headers", b"Content-Type, Authorization, X-GigaLean-Handle, X-GigaLean-Key, Mcp-Session-Id, MCP-Protocol-Version, If-None-Match"),
    (b"access-control-expose-headers", b"X-Snapshot-Id, Server-Timing, X-Content-SHA256, ETag"),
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


class _ClientDisconnectError(Exception):
    """Raised when the ASGI client disconnects while streaming a request body."""


async def _read_body(receive: Callable[[], Awaitable[dict[str, Any]]], max_bytes: int = MAX_POST_BYTES) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        msg = await receive()
        msg_type = msg.get("type")
        if msg_type == "http.disconnect":
            raise _ClientDisconnectError("Client disconnected while reading request body")
        if msg_type != "http.request":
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
        try:
            await dispatch(scope, receive, send)
        except ProfileAuthError as exc:
            await _send_bytes(
                send, exc.status, runtime._encode_json({"ok": False, "error": str(exc)}),
                head_only=scope.get("method") == "HEAD",
            )

    async def dispatch(
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    # Warm immutable read-only SQLite pools on worker boot & optional staging-only decl sync
                    runtime.warmup_pools()
                    runtime.decl_autosync.start()
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    flush_declaration_serves()
                    runtime.decl_autosync.stop()
                    runtime.close()
                    await send({"type": "lifespan.shutdown.complete"})
                    return
            return

        if scope["type"] != "http":
            return

        method: str = scope["method"].upper()
        path: str = scope.get("path", "/")
        qs = parse_qs(scope.get("query_string", b"").decode("utf-8", errors="replace"), keep_blank_values=path in READ_ROUTES)
        head_only = method == "HEAD"
        t_req_start = time.monotonic()
        req_timing: dict[str, float] = {"db_ms": 0.0}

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

        if method == "OPTIONS":
            await _send_bytes(send, 204, b"", b"text/plain", b"public, max-age=86400", head_only=True)
            return

        # Tiered per-IP / API-key rate limiting (exempts /health & /api/v1/health; generous for OpenResearch)
        client_ip = _extract_client_ip(scope, header_val)
        header_api_key = header_val(b"x-gigalean-key")
        req_bearer = bearer_token()
        req_api_key = header_api_key or req_bearer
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
            if message.get("type") == "http.response.start":
                hdrs = list(message.get("headers") or [])
                existing = {k.lower() for k, _ in hdrs}
                if rl_headers:
                    hdrs.extend(rl_headers)
                if b"x-snapshot-id" not in existing:
                    hdrs.append((b"x-snapshot-id", runtime.snapshot_id().encode("ascii", errors="ignore")))
                if b"server-timing" not in existing:
                    total_ms = round((time.monotonic() - t_req_start) * 1000.0, 2)
                    db_ms = round(float(req_timing.get("db_ms", 0.0)), 2)
                    hdrs.append((b"server-timing", f"db;dur={db_ms:.2f}, total;dur={total_ms:.2f}".encode("ascii")))
                message = {**message, "headers": hdrs}
            await orig_send(message)

        send = send_with_rl

        if method == "DELETE":
            norm_path = path.rstrip("/")
            m_unfollow = re.fullmatch(r"/api/v1/profiles/([^/]+)/follow", norm_path)
            if m_unfollow:
                target_h = unquote(m_unfollow.group(1))
                ok, err, res = await asyncio.to_thread(
                    runtime.core.profiles.set_session_follow, bearer_token(), target_h, False
                )
                if not ok:
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": err}))
                    return
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **res}))
                return
            await _send_bytes(send, 404, runtime._encode_json({"error": f"Unknown DELETE route: {path}"}))
            return

        if method == "POST":
            norm_path = path.rstrip("/")
            if norm_path == "/api/v1/t0/replay":
                body_limit = T0_REPLAY_MAX_POST_BYTES
            elif norm_path in {
                "/api/v1/t0/receipts",
                "/api/v1/t0/project-runs",
                "/api/v1/t0/claim",
                "/api/v1/t0/release",
                "/api/v1/t0/cones/verified-check",
                "/api/v1/vbm/register",
                "/api/v1/vbm/blocks",
            }:
                body_limit = T0_MAX_POST_BYTES
            else:
                body_limit = MAX_POST_BYTES
            try:
                raw_body = await _read_body(receive, max_bytes=body_limit)
                payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except _ClientDisconnectError:
                return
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
                    responses = []
                    for item in payload:
                        item_timing: dict[str, float] = {"db_ms": 0.0}
                        response = await asyncio.to_thread(
                            runtime.core.handle_jsonrpc,
                            item,
                            api_key=header_api_key,
                            auth_token=req_bearer,
                            timing_out=item_timing,
                        )
                        req_timing["db_ms"] = round(req_timing["db_ms"] + item_timing["db_ms"], 2)
                        if response is not None:
                            responses.append(response)
                    await _send_bytes(send, 200, runtime._encode_json(responses))
                    return
                resp = await asyncio.to_thread(
                    runtime.core.handle_jsonrpc,
                    payload,
                    api_key=header_api_key,
                    auth_token=req_bearer,
                    timing_out=req_timing,
                )
                if resp is None:
                    await _send_bytes(send, 202, b"", b"application/json", b"no-store", head_only=True)
                    return
                await _send_bytes(send, 200, runtime._encode_json(resp))
                return

            if norm_path in {"/api/v1/typesearch", "/api/v1/loogle"}:
                if not isinstance(payload, dict):
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "Expected JSON object with 'query' (or 'q')."}),
                    )
                    return
                ts_q = str(payload.get("query") or payload.get("q") or "").strip()
                if not ts_q:
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "Missing required field 'query' (or 'q')."}),
                    )
                    return
                if len(ts_q) > MAX_QUERY_CHARS:
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": f"Query too long (max {MAX_QUERY_CHARS} chars)."}),
                    )
                    return
                inc_ts = payload.get("include_upstream")
                if inc_ts is None:
                    inc_ts = payload.get("include_loogle", True)
                try:
                    res = await asyncio.to_thread(
                        runtime.core.env.type_search,
                        ts_q,
                        repo=payload.get("repo"),
                        domain=payload.get("domain"),
                        kind=payload.get("kind"),
                        exclude_private=bool(payload.get("exclude_private", False)),
                        prefer_mathlib=bool(payload.get("prefer_mathlib", False)),
                        prefer_cslib=parse_optional_bool(payload.get("prefer_cslib")),
                        lake_manifest=payload.get("lake_manifest"),
                        sorry_free=bool(payload.get("sorry_free", True)),
                        t0_only=bool(payload.get("t0_only", False)),
                        lean_version=payload.get("lean_version"),
                        commit_sha=payload.get("commit_sha"),
                        snapshot_id=payload.get("snapshot_id"),
                        include_upstream=bool(inc_ts),
                        include_compiled=bool(payload.get("include_compiled", True)),
                        deduplicate=bool(payload.get("deduplicate", True)),
                        limit=_clamp_int(str(payload.get("limit") or 25), 25, 1, MAX_LIMIT),
                        timing_out=req_timing,
                    )
                except StaleSnapshotError as exc:
                    await _send_bytes(
                        send,
                        409,
                        runtime._encode_json(
                            {
                                **read_error("stale_snapshot"),
                                "active_snapshot_id": exc.active_snapshot_id,
                            }
                        ),
                    )
                    return
                except ValueError as exc:
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": str(exc)}))
                    return
                req_timing["db_ms"] = float(res.get("db_ms") or 0.0)
                runtime.record_rest_decl_serve("typesearch", hits=res.get("hits"))
                await _send_bytes(send, 200, runtime._encode_json(res), cache_control=b"no-store")
                return

            if norm_path in {"/api/v1/typesearch/batch", "/api/v1/loogle/batch"}:
                if not isinstance(payload, dict) or not isinstance(payload.get("queries"), list):
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "Expected JSON object with 'queries' array (1..16)."}),
                    )
                    return
                queries = payload.get("queries") or []
                if not queries or len(queries) > 16:
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "Expected between 1 and 16 queries."}),
                    )
                    return
                inc_b = payload.get("include_upstream")
                if inc_b is None:
                    inc_b = payload.get("include_loogle", False)
                try:
                    res = await asyncio.to_thread(
                        runtime.core.env.type_search_batch,
                        queries,
                        repo=payload.get("repo"),
                        domain=payload.get("domain"),
                        kind=payload.get("kind"),
                        exclude_private=bool(payload.get("exclude_private", True)),
                        prefer_mathlib=bool(payload.get("prefer_mathlib", True)),
                        prefer_cslib=parse_optional_bool(payload.get("prefer_cslib")),
                        lake_manifest=payload.get("lake_manifest"),
                        sorry_free=bool(payload.get("sorry_free", True)),
                        t0_only=bool(payload.get("t0_only", False)),
                        lean_version=payload.get("lean_version"),
                        commit_sha=payload.get("commit_sha"),
                        snapshot_id=payload.get("snapshot_id"),
                        include_upstream=bool(inc_b),
                        include_compiled=bool(payload.get("include_compiled", True)),
                        deduplicate=bool(payload.get("deduplicate", True)),
                        limit_per_query=_clamp_int(str(payload.get("limit_per_query") or 6), 6, 1, 50),
                        merged_limit=_clamp_int(str(payload.get("merged_limit") or 12), 12, 1, MAX_LIMIT),
                        timing_out=req_timing,
                    )
                except StaleSnapshotError as exc:
                    await _send_bytes(
                        send,
                        409,
                        runtime._encode_json(
                            {
                                **read_error("stale_snapshot"),
                                "active_snapshot_id": exc.active_snapshot_id,
                            }
                        ),
                    )
                    return
                except ValueError as exc:
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": str(exc)}))
                    return
                req_timing["db_ms"] = float(res.get("db_ms") or 0.0)
                runtime.record_rest_decl_serve("typesearch_batch", hits=res.get("merged_hits"))
                await _send_bytes(send, 200, runtime._encode_json(res), cache_control=b"no-store")
                return

            if norm_path == "/api/v1/search/hybrid":
                if not isinstance(payload, dict) or not str(payload.get("query") or payload.get("q") or "").strip():
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "Expected JSON object with non-empty 'query'."}),
                    )
                    return
                hq = str(payload.get("query") or payload.get("q") or "")
                if len(hq) > MAX_QUERY_CHARS:
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": f"Query too long (max {MAX_QUERY_CHARS} chars)."}),
                    )
                    return
                try:
                    res = await asyncio.to_thread(
                        runtime.core.env.hybrid_search,
                        hq,
                        domain=payload.get("domain"),
                        repo=payload.get("repo"),
                        verified_only=bool(payload.get("verified_only", False)),
                        prefer_mathlib=bool(payload.get("prefer_mathlib", True)),
                        prefer_cslib=parse_optional_bool(payload.get("prefer_cslib")),
                        lake_manifest=payload.get("lake_manifest"),
                        exclude_private=bool(payload.get("exclude_private", True)),
                        sorry_free=bool(payload.get("sorry_free", True)),
                        t0_only=bool(payload.get("t0_only", False)),
                        lean_version=payload.get("lean_version"),
                        commit_sha=payload.get("commit_sha"),
                        snapshot_id=payload.get("snapshot_id"),
                        include_upstream=bool(payload.get("include_upstream", False)),
                        include_compiled=bool(payload.get("include_compiled", True)),
                        deduplicate=bool(payload.get("deduplicate", True)),
                        limit=_clamp_int(str(payload.get("limit") or 12), 12, 1, MAX_LIMIT),
                        paper_limit=_clamp_int(str(payload.get("paper_limit") or 6), 6, 1, 50),
                        timing_out=req_timing,
                    )
                except StaleSnapshotError as exc:
                    await _send_bytes(
                        send,
                        409,
                        runtime._encode_json({**read_error("stale_snapshot"), "active_snapshot_id": exc.active_snapshot_id}),
                    )
                    return
                except ValueError as exc:
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": str(exc)}))
                    return
                req_timing["db_ms"] = float(res.get("db_ms") or 0.0)
                runtime.record_rest_decl_serve("hybrid_search", hits=res.get("declarations"))
                await _send_bytes(send, 200, runtime._encode_json(res), cache_control=b"no-store")
                return

            if norm_path == "/api/v1/subgoal-retrieve":
                if not isinstance(payload, dict):
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "Expected JSON object."}),
                    )
                    return
                raw_qs = payload.get("queries")
                if raw_qs is not None and (not isinstance(raw_qs, list) or len(raw_qs) > 16):
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "'queries' must be an array of at most 16 strings."}),
                    )
                    return
                try:
                    res = await asyncio.to_thread(
                        runtime.core.env.subgoal_retrieve,
                        goal_statement=str(payload.get("goal_statement") or ""),
                        diagnostic=str(payload.get("diagnostic") or ""),
                        failed_code=str(payload.get("failed_code") or ""),
                        queries=raw_qs,
                        max_queries=_clamp_int(str(payload.get("max_queries") or 4), 4, 1, 16),
                        repo=payload.get("repo"),
                        domain=payload.get("domain"),
                        kind=payload.get("kind"),
                        prefer_mathlib=bool(payload.get("prefer_mathlib", True)),
                        prefer_cslib=parse_optional_bool(payload.get("prefer_cslib")),
                        lake_manifest=payload.get("lake_manifest"),
                        exclude_private=bool(payload.get("exclude_private", True)),
                        sorry_free=bool(payload.get("sorry_free", True)),
                        t0_only=bool(payload.get("t0_only", False)),
                        lean_version=payload.get("lean_version"),
                        commit_sha=payload.get("commit_sha"),
                        snapshot_id=payload.get("snapshot_id"),
                        include_upstream=bool(payload.get("include_upstream", False)),
                        include_compiled=bool(payload.get("include_compiled", True)),
                        deduplicate=bool(payload.get("deduplicate", True)),
                        limit_per_query=_clamp_int(str(payload.get("limit_per_query") or 4), 4, 1, 50),
                        merged_limit=_clamp_int(str(payload.get("merged_limit") or 8), 8, 1, MAX_LIMIT),
                        timing_out=req_timing,
                    )
                except StaleSnapshotError as exc:
                    await _send_bytes(
                        send,
                        409,
                        runtime._encode_json({**read_error("stale_snapshot"), "active_snapshot_id": exc.active_snapshot_id}),
                    )
                    return
                except ValueError as exc:
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": str(exc)}))
                    return
                req_timing["db_ms"] = float(res.get("db_ms") or 0.0)
                runtime.record_rest_decl_serve("subgoal_retrieve", hits=res.get("merged_hits"))
                await _send_bytes(send, 200, runtime._encode_json(res), cache_control=b"no-store")
                return

            if norm_path == "/api/v1/decls/batch":
                if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "Expected JSON object with 'items' array (max 256)."}),
                    )
                    return
                items = payload.get("items") or []
                if len(items) > 256:
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": f"Batch size {len(items)} exceeds maximum of 256 items."}),
                    )
                    return
                try:
                    res = await asyncio.to_thread(
                        runtime.core.loogle.batch_lookup_decls,
                        items,
                        snapshot_id=payload.get("snapshot_id"),
                        exclude_private=bool(payload.get("exclude_private", False)),
                    )
                except StaleSnapshotError as exc:
                    await _send_bytes(
                        send,
                        409,
                        runtime._encode_json(
                            {
                                **read_error("stale_snapshot"),
                                "active_snapshot_id": exc.active_snapshot_id,
                            }
                        ),
                    )
                    return
                except ValueError as exc:
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": str(exc)}))
                    return
                req_timing["db_ms"] = float(res.get("db_ms") or 0.0)
                found_decls = [
                    r.get("declaration")
                    for r in (res.get("results") or [])
                    if isinstance(r, dict) and r.get("found") and isinstance(r.get("declaration"), dict)
                ]
                if found_decls:
                    runtime.record_rest_decl_serve("decls_batch", hits=found_decls)
                elif int(res.get("found") or 0) > 0:
                    runtime.record_rest_decl_serve("decls_batch", declarations_served=int(res.get("found") or 0))
                await _send_bytes(send, 200, runtime._encode_json(res), cache_control=b"no-store")
                return

            if norm_path == "/api/v1/t0/receipts":
                worker_keys = {
                    k.strip()
                    for k in (
                        os.environ.get("GIGALEAN_T0_WORKER_KEYS", "")
                        + ","
                        + os.environ.get("GIGALEAN_API_KEYS", "")
                    ).split(",")
                    if k.strip()
                }
                presented_key = (header_api_key or req_bearer).strip()
                if not worker_keys or not presented_key or presented_key not in worker_keys:
                    await _send_bytes(
                        send,
                        401,
                        runtime._encode_json(
                            {
                                "ok": False,
                                "error": "Unauthorized: valid worker X-GigaLean-Key or Bearer token required for T0 receipt submission.",
                            }
                        ),
                    )
                    return
                if not isinstance(payload, dict) or not isinstance(payload.get("receipts"), list):
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "Expected JSON object with 'receipts' list."}),
                    )
                    return
                raw_items = payload.get("receipts") or []
                shared_receipts = payload.get("shared_receipts") if isinstance(payload.get("shared_receipts"), dict) else {}
                if len(raw_items) > 2000:
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": f"Batch size {len(raw_items)} exceeds maximum of 2000 receipts."}),
                    )
                    return
                trusted_pubs_raw = os.environ.get("GIGALEAN_T0_TRUSTED_PUBKEYS", "").strip()
                trusted_pubs = {p.strip() for p in trusted_pubs_raw.split(",") if p.strip()} if trusted_pubs_raw else None
                verify_sig_mode = (os.environ.get("GIGALEAN_T0_VERIFY_SIGNATURES", "auto") or "auto").strip().lower()
                if verify_sig_mode in {"0", "false", "no", "off"}:
                    do_verify_sig = False
                elif verify_sig_mode in {"1", "true", "yes", "on"}:
                    do_verify_sig = True
                else:
                    do_verify_sig = bool(find_turbo_lean_binary())

                def _ingest_batch() -> dict[str, Any]:
                    accepted_rows: list[dict[str, Any]] = []
                    rejected_details: list[dict[str, Any]] = []
                    verified_sig_cache: dict[str, tuple[bool, list[str]]] = {}
                    for idx, item in enumerate(raw_items):
                        if not isinstance(item, dict):
                            rejected_details.append({"index": idx, "errors": ["receipt entry must be an object"]})
                            continue
                        cone = str(item.get("cone_sha256") or "").strip().lower()
                        if len(cone) < 32:
                            rejected_details.append({"index": idx, "cone_sha256": cone, "errors": ["missing or invalid cone_sha256"]})
                            continue
                        rcpt = item.get("receipt") if isinstance(item.get("receipt"), dict) else None
                        if not rcpt:
                            ref_b3 = str(item.get("receipt_blake3") or "").strip()
                            cand = shared_receipts.get(ref_b3) if ref_b3 else None
                            rcpt = cand if isinstance(cand, dict) else {}
                        ax_list = item.get("allowed_axioms")
                        is_pure_py_sig = isinstance(rcpt, dict) and str(rcpt.get("signature_alg") or "") == "gigalean-ed25519-v1"
                        item_verify_sig = do_verify_sig or (verify_sig_mode == "auto" and is_pure_py_sig)
                        sig_verified_cached = False
                        rcpt_cache_key = ""
                        if item_verify_sig and isinstance(rcpt, dict) and rcpt:
                            rcpt_cache_key = hashlib.sha256(
                                json.dumps(rcpt, separators=(",", ":"), sort_keys=True).encode("utf-8")
                            ).hexdigest()
                            cached = verified_sig_cache.get(rcpt_cache_key)
                            if cached is not None:
                                c_ok, c_errs = cached
                                if not c_ok:
                                    rejected_details.append({"index": idx, "cone_sha256": cone, "errors": list(c_errs)})
                                    continue
                                sig_verified_cached = True
                        ok_sound, errs = validate_receipt_soundness(
                            rcpt,
                            allowed_axioms=ax_list if isinstance(ax_list, list) else None,
                            verify_signature=(item_verify_sig and not sig_verified_cached),
                            trusted_pubkeys=trusted_pubs,
                        )
                        if item_verify_sig and rcpt_cache_key and not sig_verified_cached:
                            verified_sig_cache[rcpt_cache_key] = (ok_sound, list(errs))
                        if not ok_sound:
                            rejected_details.append({"index": idx, "cone_sha256": cone, "errors": errs})
                            continue
                        prov = item.get("provenance") if isinstance(item.get("provenance"), dict) else {}
                        accepted_rows.append(
                            {
                                "cone_sha256": cone,
                                "source_sha256": str(item.get("source_sha256") or ""),
                                "lean_toolchain": str(item.get("lean_toolchain") or rcpt.get("lean_toolchain") or ""),
                                "mathlib_rev": item.get("mathlib_rev") or None,
                                "manifest_deps_hash": str(item.get("manifest_deps_hash") or ""),
                                "status": "t0_verified",
                                "interface_hash": str(item.get("interface_hash") or rcpt.get("interface_hash") or ""),
                                "kernel_engine": str(item.get("kernel_engine") or rcpt.get("kernel_engine") or "standard"),
                                "allowed_axioms": ax_list if isinstance(ax_list, list) else ["propext", "Classical.choice", "Quot.sound"],
                                "forbidden_constructs": 0,
                                "receipt_blake3": str(rcpt.get("receipt_blake3") or item.get("receipt_blake3") or ""),
                                "ed25519_pubkey": str(rcpt.get("ed25519_pubkey") or item.get("ed25519_pubkey") or ""),
                                "ed25519_signature": str(rcpt.get("ed25519_signature") or item.get("ed25519_signature") or ""),
                                "receipt_verified": bool(item_verify_sig or item.get("receipt_verified")),
                                "receipt": rcpt,
                                "turbo_lean_version": str(item.get("turbo_lean_version") or ""),
                                "sandbox_backend": str(item.get("sandbox_backend") or "remote_worker"),
                                "lane": str(item.get("lane") or "federated_worker"),
                                "source_repo": str(prov.get("repo") or item.get("source_repo") or ""),
                                "source_path": str(prov.get("path") or item.get("source_path") or ""),
                                "source_head_sha": str(prov.get("head_sha") or item.get("source_head_sha") or ""),
                                "elapsed_ms": float(item.get("elapsed_ms") or 0.0),
                            }
                        )
                    t3_p = resolve_t3_db_path(runtime.repo_root)
                    t0_p = resolve_t0_receipts_db_path(runtime.repo_root, t3_db_path=t3_p)
                    db_stats = record_cone_receipts(t0_p, accepted_rows) if accepted_rows else {"inserted": 0, "updated": 0, "preserved_verified": 0}
                    if accepted_rows:
                        renew_t0_project_leases(t0_p, (r.get("source_repo") or "" for r in accepted_rows), lease_sec=3600)
                    return {
                        "ok": True,
                        "accepted": len(accepted_rows),
                        "rejected": len(rejected_details),
                        "signature_verified": do_verify_sig,
                        **db_stats,
                        "rejected_details": rejected_details[:20],
                    }

                ingest_res = await asyncio.to_thread(_ingest_batch)
                if int(ingest_res.get("inserted") or 0) > 0 or int(ingest_res.get("updated") or 0) > 0:
                    runtime.invalidate_t0_coverage_cache()
                await _send_bytes(send, 200, runtime._encode_json(ingest_res), cache_control=b"no-store")
                return

            if norm_path == "/api/v1/t0/project-runs":
                worker_keys = {
                    k.strip()
                    for k in (
                        os.environ.get("GIGALEAN_T0_WORKER_KEYS", "")
                        + ","
                        + os.environ.get("GIGALEAN_API_KEYS", "")
                    ).split(",")
                    if k.strip()
                }
                presented_key = (header_api_key or req_bearer).strip()
                if not worker_keys or not presented_key or presented_key not in worker_keys:
                    await _send_bytes(
                        send,
                        401,
                        runtime._encode_json(
                            {
                                "ok": False,
                                "error": "Unauthorized: valid worker X-GigaLean-Key or Bearer token required for T0 project-run submission.",
                            }
                        ),
                    )
                    return
                if not isinstance(payload, dict) or not isinstance(payload.get("runs"), list):
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "Expected JSON object with 'runs' list."}),
                    )
                    return
                raw_runs = payload.get("runs") or []
                if len(raw_runs) > 500:
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": f"Batch size {len(raw_runs)} exceeds maximum of 500 project runs."}),
                    )
                    return

                def _record_runs() -> dict[str, Any]:
                    t3_p = resolve_t3_db_path(runtime.repo_root)
                    t0_p = resolve_t0_receipts_db_path(runtime.repo_root, t3_db_path=t3_p)
                    res_runs = record_project_runs_batch(t0_p, raw_runs)
                    release_t0_project_leases(
                        t0_p,
                        [
                            (str(r.get("repo") or ""), str(r.get("project_root") or ""))
                            for r in raw_runs
                            if isinstance(r, dict) and r.get("repo")
                        ],
                    )
                    return res_runs

                run_stats = await asyncio.to_thread(_record_runs)
                if int(run_stats.get("accepted") or 0) > 0:
                    runtime.invalidate_t0_coverage_cache()
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **run_stats}), cache_control=b"no-store")
                return

            if norm_path == "/api/v1/t0/claim":
                worker_keys = {
                    k.strip()
                    for k in (
                        os.environ.get("GIGALEAN_T0_WORKER_KEYS", "")
                        + ","
                        + os.environ.get("GIGALEAN_API_KEYS", "")
                    ).split(",")
                    if k.strip()
                }
                presented_key = (header_api_key or req_bearer).strip()
                if not worker_keys or not presented_key or presented_key not in worker_keys:
                    await _send_bytes(
                        send,
                        401,
                        runtime._encode_json({"ok": False, "error": "Unauthorized: valid worker API key required for T0 claim."}),
                    )
                    return
                if not isinstance(payload, dict):
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": "Expected JSON object."}))
                    return
                w_id = str(payload.get("worker_id") or "").strip() or "worker"
                limit_c = _clamp_int(payload.get("limit"), 20, 1, 250)
                lease_s = _clamp_int(payload.get("lease_sec"), 3600, 120, 28800)
                tc_c = (str(payload.get("toolchain") or "")).strip() or None
                pref_warm_c = bool(payload.get("prefer_warmed_pools", True))
                sh_cnt_c = _clamp_int(payload.get("shard_count"), 1, 1, 128)
                raw_sh_idx = payload.get("shard_index")
                sh_idx_c = _clamp_int(raw_sh_idx, 0, 0, max(0, sh_cnt_c - 1)) if raw_sh_idx is not None and str(raw_sh_idx).strip() != "" else None
                raw_pl_c = payload.get("priority_lane")
                pl_c = _clamp_int(raw_pl_c, 0, 0, 3) if raw_pl_c is not None and str(raw_pl_c).strip() != "" else None
                raw_mpl_c = payload.get("max_priority_lane")
                mpl_c = _clamp_int(raw_mpl_c, 2, 0, 3) if raw_mpl_c is not None and str(raw_mpl_c).strip() != "" else None
                raw_minf_c = payload.get("min_project_files")
                minf_c = _clamp_int(raw_minf_c, 1, 1, 1000000) if raw_minf_c is not None and str(raw_minf_c).strip() != "" else None
                raw_maxf_c = payload.get("max_project_files")
                maxf_c = _clamp_int(raw_maxf_c, 2000, 1, 1000000) if raw_maxf_c is not None and str(raw_maxf_c).strip() != "" else None
                only_repo_c = (str(payload.get("repo") or "")).strip() or None
                only_pr_c = payload.get("project_root")
                only_pr_norm = (
                    ("" if str(only_pr_c).strip() == "." else str(only_pr_c).strip("/"))
                    if only_pr_c is not None
                    else None
                )
                skip_failed_c = not bool(payload.get("include_failed", False))
                include_streaming_c = bool(payload.get("include_active_streaming", False))

                def _do_claim() -> list[dict[str, Any]]:
                    t3_p = resolve_t3_db_path(runtime.repo_root)
                    t0_p = resolve_t0_receipts_db_path(runtime.repo_root, t3_db_path=t3_p)
                    cand_limit = 5000 if (only_repo_c or limit_c >= 50) else max(1000, limit_c * 25)
                    cands = runtime.t0_queue_cached(
                        limit=min(5000, cand_limit),
                        min_unverified_files=1,
                        toolchain=tc_c,
                        prefer_warmed_pools=pref_warm_c,
                        shard_index=sh_idx_c,
                        shard_count=sh_cnt_c,
                        priority_lane=pl_c,
                        max_priority_lane=mpl_c,
                        min_project_files=minf_c,
                        max_project_files=maxf_c,
                        skip_failed_same_sha=skip_failed_c,
                    )
                    if only_repo_c:
                        matched = [
                            it
                            for it in cands
                            if str(it.get("repo") or "").lower() == only_repo_c.lower()
                            and (only_pr_norm is None or str(it.get("project_root") or "").strip("/") == only_pr_norm)
                        ]
                        if not matched and len(cands) >= 5000:
                            matched = select_unverified_t0_work_queue(
                                t3_p,
                                t0_p,
                                analytics_db_path=resolve_analytics_db_path(runtime.repo_root),
                                limit=max(limit_c, 5000),
                                min_unverified_files=1,
                                toolchain=tc_c,
                                prefer_warmed_pools=pref_warm_c,
                                shard_index=sh_idx_c,
                                shard_count=sh_cnt_c,
                                priority_lane=pl_c,
                                max_priority_lane=mpl_c,
                                min_project_files=minf_c,
                                max_project_files=maxf_c,
                                only_repo=only_repo_c,
                                only_project_root=only_pr_norm,
                                skip_failed_same_sha=skip_failed_c,
                            )
                        cands = matched
                        if include_streaming_c:
                            return cands[:limit_c]
                    return claim_t0_projects(
                        t0_p,
                        cands,
                        worker_id=w_id,
                        limit=limit_c,
                        lease_sec=lease_s,
                        include_active_streaming=include_streaming_c,
                    )

                claimed = await asyncio.to_thread(_do_claim)
                await _send_bytes(
                    send,
                    200,
                    runtime._encode_json({"ok": True, "count": len(claimed), "worker_id": w_id, "queue": claimed}),
                    cache_control=b"no-store",
                )
                return

            if norm_path == "/api/v1/t0/release":
                worker_keys = {
                    k.strip()
                    for k in (
                        os.environ.get("GIGALEAN_T0_WORKER_KEYS", "")
                        + ","
                        + os.environ.get("GIGALEAN_API_KEYS", "")
                    ).split(",")
                    if k.strip()
                }
                presented_key = (header_api_key or req_bearer).strip()
                if not worker_keys or not presented_key or presented_key not in worker_keys:
                    await _send_bytes(
                        send,
                        401,
                        runtime._encode_json({"ok": False, "error": "Unauthorized: valid worker API key required for T0 release."}),
                    )
                    return
                if not isinstance(payload, dict) or not isinstance(payload.get("projects"), list):
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": "Expected JSON object with 'projects' list."}))
                    return
                w_id = str(payload.get("worker_id") or "").strip() or None
                pairs = [
                    (str(p.get("repo") or ""), str(p.get("project_root") or ""))
                    for p in (payload.get("projects") or [])
                    if isinstance(p, dict) and p.get("repo")
                ]

                def _do_release() -> int:
                    t3_p = resolve_t3_db_path(runtime.repo_root)
                    t0_p = resolve_t0_receipts_db_path(runtime.repo_root, t3_db_path=t3_p)
                    return release_t0_project_leases(t0_p, pairs, worker_id=w_id)

                rel_cnt = await asyncio.to_thread(_do_release)
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, "released": rel_cnt}), cache_control=b"no-store")
                return

            if norm_path == "/api/v1/t0/cones/verified-check":
                worker_keys = {
                    k.strip()
                    for k in (
                        os.environ.get("GIGALEAN_T0_WORKER_KEYS", "")
                        + ","
                        + os.environ.get("GIGALEAN_API_KEYS", "")
                    ).split(",")
                    if k.strip()
                }
                presented_key = (header_api_key or req_bearer).strip()
                if not worker_keys or not presented_key or presented_key not in worker_keys:
                    await _send_bytes(
                        send,
                        401,
                        runtime._encode_json({"ok": False, "error": "Unauthorized: valid worker API key required."}),
                    )
                    return
                if not isinstance(payload, dict) or not isinstance(payload.get("cone_hashes"), list):
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": "Expected JSON object with 'cone_hashes' list."}),
                    )
                    return
                raw_hashes = payload.get("cone_hashes") or []
                if len(raw_hashes) > 50000:
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": f"Batch size {len(raw_hashes)} exceeds max 50000."}),
                    )
                    return

                def _check_cones() -> list[str]:
                    t3_p = resolve_t3_db_path(runtime.repo_root)
                    t0_p = resolve_t0_receipts_db_path(runtime.repo_root, t3_db_path=t3_p)
                    return sorted(get_verified_cone_hashes(t0_p, (str(h) for h in raw_hashes if h)))

                found_list = await asyncio.to_thread(_check_cones)
                await _send_bytes(
                    send,
                    200,
                    runtime._encode_json({"ok": True, "checked": len(raw_hashes), "verified": found_list}),
                    cache_control=b"no-store",
                )
                return

            if norm_path == "/api/v1/t0/replay":
                if not isinstance(payload, dict):
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": "Expected a JSON object."}))
                    return
                r_repo = str(payload.get("repo") or "").strip()
                r_head_sha = str(payload.get("head_sha") or "").strip()

                worker_keys = {
                    k.strip()
                    for k in (
                        os.environ.get("GIGALEAN_T0_WORKER_KEYS", "")
                        + ","
                        + os.environ.get("GIGALEAN_API_KEYS", "")
                    ).split(",")
                    if k.strip()
                }
                presented_key = (header_api_key or req_bearer).strip()
                worker_authed = bool(worker_keys and presented_key and presented_key in worker_keys)
                oidc_verified_claims: dict[str, Any] | None = None
                oidc_err = ""

                if not worker_authed:
                    res_authed, auth_handle = await asyncio.to_thread(
                        runtime.core.authorize_researcher_write, header_api_key, req_bearer
                    )
                    # Fail-closed whenever worker keys are configured: only an explicit write key,
                    # an authenticated researcher credential, or a cryptographically verified GitHub
                    # Actions OIDC JWT bound to `repo` + `head_sha` may invoke kernel replay.
                    explicit_res_ok = bool(res_authed and (write_auth_enforced() or auth_handle is not None))
                    key_authed = explicit_res_ok if worker_keys else bool(res_authed)

                    if not key_authed:
                        allow_oidc = (os.environ.get("GIGALEAN_T0_REPLAY_ALLOW_OIDC", "1") or "1").strip().lower() in {
                            "1",
                            "true",
                            "yes",
                            "on",
                        }
                        cand_jwt = str(payload.get("oidc_token") or "").strip()
                        if not cand_jwt and req_bearer and req_bearer.count(".") == 2:
                            cand_jwt = req_bearer.strip()
                        if allow_oidc and cand_jwt:
                            ok_oidc, v_claims, oidc_err = await asyncio.to_thread(
                                verify_github_oidc_jwt,
                                cand_jwt,
                                expected_repo=r_repo or None,
                                expected_sha=r_head_sha or None,
                            )
                            if ok_oidc:
                                oidc_verified_claims = v_claims
                                # Enforce per-repository rate limit on keyless OIDC callers
                                o_repo = str(v_claims.get("repository") or r_repo).lower()
                                rl_ok, rl_meta = runtime.rate_limiter.check(
                                    client_ip=f"oidc:{o_repo}",
                                    method="POST",
                                    path="/api/v1/t0/replay",
                                )
                                if not rl_ok:
                                    await _send_bytes(
                                        send,
                                        429,
                                        runtime._encode_json(
                                            {
                                                "ok": False,
                                                "error": f"Rate limit exceeded for OIDC repo '{o_repo}'.",
                                                "retry_after": rl_meta.get("retry_after", 10),
                                            }
                                        ),
                                        cache_control=b"no-store",
                                    )
                                    return
                                key_authed = True

                    if not key_authed:
                        err_msg = (
                            f"Unauthorized: GitHub OIDC verification failed ({oidc_err})."
                            if oidc_err
                            else "Unauthorized: valid X-GigaLean-Key, GigaLean researcher auth, or GitHub Actions OIDC token required for .olean kernel replay."
                        )
                        await _send_bytes(
                            send,
                            401,
                            runtime._encode_json({"ok": False, "error": err_msg}),
                        )
                        return

                b64_bundle = str(payload.get("olean_bundle_b64") or "").strip()
                r_tc = str(payload.get("lean_toolchain") or "").strip()
                if not r_repo and oidc_verified_claims and oidc_verified_claims.get("repository"):
                    r_repo = str(oidc_verified_claims["repository"]).strip()
                if not r_head_sha and oidc_verified_claims and oidc_verified_claims.get("sha"):
                    r_head_sha = str(oidc_verified_claims["sha"]).strip()
                if not b64_bundle or not r_repo or not r_tc:
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json(
                            {"ok": False, "error": "Required fields: repo, lean_toolchain, olean_bundle_b64."}
                        ),
                    )
                    return

                replay_sock = (os.environ.get("GIGALEAN_T0_REPLAY_SOCKET") or "").strip()
                if replay_sock:
                    fwd_payload: dict[str, Any] = {
                        "repo": r_repo,
                        "project_root": str(payload.get("project_root") or ""),
                        "head_sha": r_head_sha,
                        "lean_toolchain": r_tc,
                        "mathlib_rev": payload.get("mathlib_rev") or None,
                        "modules": payload.get("modules") if isinstance(payload.get("modules"), list) else None,
                        "cone_hashes": payload.get("cone_hashes") if isinstance(payload.get("cone_hashes"), dict) else None,
                        "source_files": payload.get("source_files") if isinstance(payload.get("source_files"), dict) else None,
                        "olean_bundle_b64": b64_bundle,
                        "github_oidc": payload.get("github_oidc") if isinstance(payload.get("github_oidc"), dict) else None,
                        "oidc_token": str(payload.get("oidc_token") or "") or None,
                        "oidc_verified_claims": oidc_verified_claims,
                        "persist": bool(payload.get("persist", True)),
                    }
                    http_st, replay_res = await asyncio.to_thread(
                        forward_replay_over_unix_socket, replay_sock, fwd_payload
                    )
                    if replay_res.get("ok"):
                        runtime.invalidate_t0_coverage_cache()
                    await _send_bytes(send, http_st, runtime._encode_json(replay_res), cache_control=b"no-store")
                    return

                try:
                    raw_bundle = base64.b64decode(b64_bundle, validate=True)
                except Exception as exc:
                    await _send_bytes(
                        send,
                        400,
                        runtime._encode_json({"ok": False, "error": f"Invalid base64 olean_bundle_b64: {exc}"}),
                    )
                    return
                req_sandbox_env = (os.environ.get("GIGALEAN_T0_REPLAY_REQUIRE_SANDBOX", "0") or "0").strip().lower()
                req_sandbox = req_sandbox_env in {"1", "true", "yes", "on"}
                auto_inst_tc = (os.environ.get("GIGALEAN_T0_REPLAY_AUTO_INSTALL", "0") or "0").strip().lower() in {
                    "1",
                    "true",
                    "yes",
                    "on",
                }
                pools_env = (os.environ.get("GIGALEAN_T0_POOLS_DIR") or "").strip()
                pools_p = Path(pools_env).resolve() if pools_env else None
                pool_gcs = (os.environ.get("GIGALEAN_T0_POOL_GCS_URI") or "").strip() or None
                t3_p = resolve_t3_db_path(runtime.repo_root)
                t0_p = resolve_t0_receipts_db_path(runtime.repo_root, t3_db_path=t3_p)
                st_dir = resolve_t0_state_dir(runtime.repo_root)
                replay_res = await asyncio.to_thread(
                    replay_olean_bundle_t0,
                    raw_bundle,
                    repo=r_repo,
                    lean_toolchain=r_tc,
                    modules=payload.get("modules") if isinstance(payload.get("modules"), list) else None,
                    project_root=str(payload.get("project_root") or ""),
                    head_sha=r_head_sha,
                    mathlib_rev=payload.get("mathlib_rev") or None,
                    cone_hashes=payload.get("cone_hashes") if isinstance(payload.get("cone_hashes"), dict) else None,
                    source_files=payload.get("source_files") if isinstance(payload.get("source_files"), dict) else None,
                    t0_db_path=t0_p,
                    t3_db_path=t3_p,
                    state_dir=st_dir,
                    pools_dir=pools_p,
                    pool_gcs_uri=pool_gcs,
                    require_sandbox=req_sandbox,
                    auto_install_toolchains=auto_inst_tc,
                    github_oidc=payload.get("github_oidc") if isinstance(payload.get("github_oidc"), dict) else None,
                    oidc_token=str(payload.get("oidc_token") or "") or None,
                    oidc_verified_claims=oidc_verified_claims,
                    persist=bool(payload.get("persist", True)),
                )
                if replay_res.get("ok"):
                    runtime.invalidate_t0_coverage_cache()
                    http_st = 200
                elif replay_res.get("status") in {"t0_toolchain_missing", "t0_timeout", "t0_busy"}:
                    http_st = 503
                else:
                    http_st = 422
                await _send_bytes(send, http_st, runtime._encode_json(replay_res), cache_control=b"no-store")
                return

            if norm_path in {"/api/v1/vbm/blocks", "/api/v1/vbm/register"}:
                auth_ok, _auth_handle = await asyncio.to_thread(
                    runtime.core.authorize_researcher_write, header_api_key, req_bearer
                )
                if not auth_ok:
                    await _send_bytes(
                        send,
                        401,
                        runtime._encode_json(
                            {
                                "ok": False,
                                "error": "Unauthorized: valid X-GigaLean-Key or signed-in GigaLean researcher session required.",
                            }
                        ),
                    )
                    return
                if not isinstance(payload, dict):
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": "Expected a JSON object."}))
                    return
                title = str(payload.get("statement_title") or payload.get("statement") or "").strip()
                lean_stmt = str(payload.get("lean_statement") or payload.get("lean_code") or "").strip()
                deps = payload.get("dependencies") or payload.get("deps") or []
                if not title or not lean_stmt or not isinstance(deps, list):
                    await _send_bytes(
                        send,
                        422,
                        runtime._encode_json({"ok": False, "error": "Required fields: statement_title, lean_statement, dependencies."}),
                    )
                    return
                block_id = str(payload.get("block_id") or f"vbm:{abs(hash((title, lean_stmt))) % 10**10:010d}")
                lean_tc = str(payload.get("lean_toolchain") or DEFAULT_LEAN_TOOLCHAIN)
                lean_commit = str(payload.get("lean_commit") or "")
                spec_audit = audit_statement_alignment(lean_stmt, informal_statement=title, run_turbo_lean=False)
                await asyncio.to_thread(
                    runtime.core.clm.register_block,
                    block_id=block_id,
                    statement=title,
                    lean_code=lean_stmt,
                    deps=deps,
                    verification_tier=str(payload.get("verification_tier") or "t0"),
                    lean_toolchain=lean_tc,
                    lean_commit=lean_commit,
                    domain=str(payload.get("domain") or "").strip(),
                    spec_audit={
                        "alignment_status": spec_audit.get("alignment_status"),
                        "severity_counts": spec_audit.get("severity_counts"),
                        "findings": spec_audit.get("findings"),
                    },
                )
                receipt = await asyncio.to_thread(runtime.core.get_vbm_block, block_id)
                out_body: dict[str, Any] = dict(receipt or {"ok": True, "block_id": block_id})
                # Opt-in fail-closed T0 receipt / .olean replay write-back into corpus `gigalean_t0_receipts.db`
                wb_rcpt = payload.get("t0_receipt") if isinstance(payload.get("t0_receipt"), dict) else None
                wb_olean = str(payload.get("olean_bundle_b64") or "").strip() or None
                if wb_rcpt is not None or wb_olean is not None:
                    trusted_pubs_raw = os.environ.get("GIGALEAN_T0_TRUSTED_PUBKEYS", "").strip()
                    trusted_pubs = {p.strip() for p in trusted_pubs_raw.split(",") if p.strip()} if trusted_pubs_raw else None
                    t3_p = resolve_t3_db_path(runtime.repo_root)
                    t0_p = resolve_t0_receipts_db_path(runtime.repo_root, t3_db_path=t3_p)
                    first_dep = deps[0] if deps and isinstance(deps[0], dict) else {}
                    wb_res = await asyncio.to_thread(
                        writeback_t0_receipt_for_vbm,
                        t0_db_path=t0_p,
                        t3_db_path=t3_p,
                        state_dir=resolve_t0_state_dir(runtime.repo_root),
                        cone_sha256=str(payload.get("cone_sha256") or "") or None,
                        repo=str(payload.get("repo") or first_dep.get("repo") or ""),
                        path=str(payload.get("path") or first_dep.get("path") or ""),
                        head_sha=str(payload.get("head_sha") or lean_commit or first_dep.get("pinned_sha") or ""),
                        lean_toolchain=lean_tc,
                        t0_receipt=wb_rcpt,
                        olean_bundle_b64=wb_olean,
                        modules=payload.get("modules") if isinstance(payload.get("modules"), list) else None,
                        trusted_pubkeys=trusted_pubs,
                        replay_socket=(os.environ.get("GIGALEAN_T0_REPLAY_SOCKET") or "").strip() or None,
                        lane="vbm_writeback",
                    )
                    out_body["t0_writeback"] = wb_res
                    if wb_res.get("ok") and int(wb_res.get("written") or 0) > 0:
                        runtime.invalidate_t0_coverage_cache()
                    if bool(payload.get("require_t0_writeback", False)) and not wb_res.get("ok"):
                        await _send_bytes(send, 422, runtime._encode_json({"ok": False, **out_body}))
                        return
                await _send_bytes(send, 201, runtime._encode_json(out_body))
                return

            if norm_path == "/api/v1/vbm/audit-toolchain":
                if not isinstance(payload, dict):
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": "Expected a JSON object."}))
                    return
                target_tc = str(payload.get("target_toolchain") or DEFAULT_LEAN_TOOLCHAIN)
                do_retract = bool(payload.get("retract", False))
                if do_retract:
                    auth_ok, _auth_handle = await asyncio.to_thread(
                        runtime.core.authorize_researcher_write, header_api_key, req_bearer
                    )
                    if not auth_ok:
                        await _send_bytes(
                            send,
                            401,
                            runtime._encode_json({"ok": False, "error": "Unauthorized: valid X-GigaLean-Key required for retraction."}),
                        )
                        return
                    res = await asyncio.to_thread(runtime.core.clm.retract_on_toolchain_change, target_tc)
                    await _send_bytes(send, 200, runtime._encode_json({**res, "stats": runtime.core.clm.stats()}))
                    return
                audit = await asyncio.to_thread(runtime.core.clm.audit_toolchain_drift, target_tc)
                await _send_bytes(send, 200, runtime._encode_json({"audit": audit, "retraction": None, "stats": runtime.core.clm.stats()}))
                return

            if norm_path == "/api/v1/submissions":
                auth_ok, auth_handle = await asyncio.to_thread(
                    runtime.core.authorize_researcher_write, header_api_key, req_bearer
                )
                if not auth_ok:
                    await _send_bytes(
                        send,
                        401,
                        runtime._encode_json(
                            {
                                "ok": False,
                                "error": "Unauthorized: valid X-GigaLean-Key or signed-in GigaLean researcher session required.",
                            }
                        ),
                    )
                    return
                ok, errors, record = await asyncio.to_thread(
                    save_submission, runtime.repo_root, payload, submitted_by_handle=auth_handle
                )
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

            if norm_path == "/api/v1/spec-audit":
                if not isinstance(payload, dict):
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": "Expected a JSON object."}))
                    return
                src = str(payload.get("source") or payload.get("lean_code") or "").strip()
                if not src:
                    await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": "Provide 'source' (or 'lean_code')."}))
                    return
                res = await asyncio.to_thread(
                    audit_statement_alignment,
                    src,
                    informal_statement=payload.get("informal_statement"),
                    register=str(payload.get("register") or "est"),
                    mode=str(payload.get("mode") or "declaration"),
                    run_turbo_lean=bool(payload.get("run_turbo_lean", False)),
                    run_falsify=bool(payload.get("run_falsify", False)),
                )
                await _send_bytes(send, 200, runtime._encode_json(res))
                return

            if norm_path == "/api/v1/analytics/event":
                ev_payload = payload if isinstance(payload, dict) else {}
                await asyncio.to_thread(
                    record_site_event,
                    resolve_analytics_db_path(runtime.repo_root),
                    event_type=str(ev_payload.get("event") or "pageview"),
                    path=str(ev_payload.get("path") or "/"),
                    referrer=str(ev_payload.get("ref") or header_val(b"referer")),
                    source=str(ev_payload.get("source") or ""),
                    client_ip=client_ip,
                    user_agent=header_val(b"user-agent"),
                    country=header_val(b"cf-ipcountry"),
                )
                await _send_bytes(send, 204, b"", b"text/plain", b"no-store", head_only=True)
                return

            if norm_path == "/api/v1/translate":
                reg = str(payload.get("register") or "est")
                md = str(payload.get("mode") or "declaration")
                src = str(payload.get("source") or "").strip()
                include_audit = bool(payload.get("include_spec_audit", False))
                informal = payload.get("informal_statement")
                if src:
                    res = translate_lean(src, register=reg, mode=md)
                    if include_audit:
                        res["spec_audit"] = audit_statement_alignment(
                            src,
                            informal_statement=str(informal) if informal else None,
                            register=reg,
                            mode=md,
                            run_turbo_lean=False,
                        )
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

            if norm_path.startswith(("/api/v1/auth/", "/api/v1/profiles")) and not isinstance(payload, dict):
                await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": "Expected a JSON object."}))
                return

            if norm_path == "/api/v1/auth/backup-emails":
                result = await asyncio.to_thread(runtime.core.profiles.add_backup_email, bearer_token(), payload.get("email"))
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **result}))
                return

            if norm_path == "/api/v1/auth/backup-emails/send-code":
                result = await asyncio.to_thread(runtime.core.profiles.send_backup_email_code, bearer_token(), payload.get("id"))
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **result}))
                return

            if norm_path == "/api/v1/auth/backup-emails/verify":
                result = await asyncio.to_thread(
                    runtime.core.profiles.verify_backup_email, bearer_token(), payload.get("id"), payload.get("code")
                )
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **result}))
                return

            if norm_path == "/api/v1/auth/backup-emails/remove":
                result = await asyncio.to_thread(runtime.core.profiles.remove_backup_email, bearer_token(), payload.get("id"))
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **result}))
                return

            if norm_path == "/api/v1/auth/key":
                result = await asyncio.to_thread(runtime.core.profiles.rotate_login_key, bearer_token())
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **result}))
                return

            if norm_path == "/api/v1/auth/login":
                handle, key = payload.get("handle"), payload.get("login_key")
                if not isinstance(handle, str) or not isinstance(key, str) or not re.fullmatch(r"glk_[A-Za-z0-9_-]{43}", key):
                    raise ProfileAuthError("Invalid handle or sign-in key.")
                result = await asyncio.to_thread(runtime.core.profiles.login, handle, key)
                await _send_bytes(send, 200, runtime._encode_json({"ok": True, **result}))
                return

            if norm_path == "/api/v1/auth/logout":
                await asyncio.to_thread(runtime.core.profiles.logout, bearer_token())
                await _send_bytes(send, 200, runtime._encode_json({"ok": True}))
                return

            if norm_path == "/api/v1/profiles":
                auto_enrich = bool(payload.get("auto_enrich", True))
                ok, errors, res = await asyncio.to_thread(
                    runtime.core.profiles.create_or_claim_profile,
                    payload,
                    session_token=bearer_token(),
                    auto_enrich=auto_enrich,
                )
                if not ok or not res:
                    await _send_bytes(send, 422, runtime._encode_json({"ok": False, "errors": errors}))
                    return
                await _send_bytes(
                    send,
                    201 if "session_token" in res else 200,
                    runtime._encode_json({"ok": True, **res}),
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
                    session_token=bearer_token(),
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
                ok, err, res = await asyncio.to_thread(
                    runtime.core.profiles.import_bibtex, target_h, bibtex_text, session_token=bearer_token()
                )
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
                    session_token=bearer_token(),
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

            m_follow = re.fullmatch(r"/api/v1/profiles/([^/]+)/(follow|unfollow)", norm_path)
            if m_follow:
                target_h = unquote(m_follow.group(1))
                ok, err, res = await asyncio.to_thread(
                    runtime.core.profiles.set_session_follow, bearer_token(), target_h, m_follow.group(2) == "follow"
                )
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
            t0_stat = await asyncio.to_thread(read_verifier_status, resolve_t0_state_dir(runtime.repo_root))
            body = runtime._encode_json(
                {
                    "status": "ok",
                    "server": SERVER_INFO,
                    "engine": "asgi-uvicorn",
                    "mcp_endpoint": "/mcp/v1",
                    "t0_verifier": {
                        "online": bool(t0_stat.get("online")),
                        "lean_toolchain": t0_stat.get("lean_toolchain"),
                        "bwrap_sandbox": bool(t0_stat.get("bwrap_sandbox")),
                        "turbo_lean_version": t0_stat.get("turbo_lean_version", ""),
                    },
                }
            )
            await _send_bytes(send, 200, body, cache_control=b"no-store", head_only=head_only)
            return

        if path == "/api/v1/verifier/status":
            t0_stat = await asyncio.to_thread(read_verifier_status, resolve_t0_state_dir(runtime.repo_root))
            await _send_bytes(
                send,
                200,
                runtime._encode_json(t0_stat),
                cache_control=b"no-store",
                head_only=head_only,
            )
            return

        if path == "/api/v1/t3/summary":
            top_pools = _clamp_int(q1("top_pools"), 20, 1, 100)
            t3_summary = await asyncio.to_thread(
                query_t3_summary,
                resolve_t3_db_path(runtime.repo_root),
                top_pools=top_pools,
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json(t3_summary),
                cache_control=b"public, max-age=60, s-maxage=120",
                head_only=head_only,
            )
            return

        if path == "/api/v1/t3/repo":
            repo_q = (q1("repo") or "").strip()
            if not repo_q:
                await _send_bytes(
                    send,
                    400,
                    runtime._encode_json({"error": "Missing required query parameter 'repo'"}),
                    head_only=head_only,
                )
                return
            include_files = (q1("include_files", "false") or "false").lower() in ("1", "true", "yes")
            t3_status_f = (q1("t3_status") or "").strip() or None
            t0_elig_raw = (q1("t0_eligible") or "").strip().lower()
            t0_elig_f: bool | None
            if t0_elig_raw in ("1", "true", "yes"):
                t0_elig_f = True
            elif t0_elig_raw in ("0", "false", "no"):
                t0_elig_f = False
            else:
                t0_elig_f = None
            limit_f = _clamp_int(q1("limit"), 100, 1, 500)
            repo_t3 = await asyncio.to_thread(
                query_repo_t3,
                resolve_t3_db_path(runtime.repo_root),
                repo_q,
                include_files=include_files,
                t3_status=t3_status_f,
                t0_eligible=t0_elig_f,
                limit=limit_f,
            )
            if repo_t3 is None:
                await _send_bytes(
                    send,
                    404,
                    runtime._encode_json({"error": f"No transitive T3 audit record for repo: {repo_q}"}),
                    head_only=head_only,
                )
                return
            await _send_bytes(
                send,
                200,
                runtime._encode_json(repo_t3),
                cache_control=b"public, max-age=60, s-maxage=120",
                head_only=head_only,
            )
            return

        if path == "/api/v1/t3/file":
            repo_q = (q1("repo") or "").strip()
            file_q = (q1("path") or "").strip()
            if not repo_q or not file_q:
                await _send_bytes(
                    send,
                    400,
                    runtime._encode_json({"error": "Missing required query parameters 'repo' and 'path'"}),
                    head_only=head_only,
                )
                return
            file_t3 = await asyncio.to_thread(
                query_file_t3,
                resolve_t3_db_path(runtime.repo_root),
                repo_q,
                file_q,
            )
            if file_t3 is None:
                await _send_bytes(
                    send,
                    404,
                    runtime._encode_json({"error": f"No transitive T3 audit record for {repo_q}:{file_q}"}),
                    head_only=head_only,
                )
                return
            await _send_bytes(
                send,
                200,
                runtime._encode_json(file_t3),
                cache_control=b"public, max-age=60, s-maxage=120",
                head_only=head_only,
            )
            return

        if path == "/api/v1/t3/queue":
            limit_q = _clamp_int(q1("limit"), 200, 1, 1000)
            min_elig = _clamp_int(q1("min_eligible_files"), 1, 1, 100000)
            tc_filter = (q1("toolchain") or "").strip() or None
            queue = await asyncio.to_thread(
                export_t0_work_queue,
                resolve_t3_db_path(runtime.repo_root),
                limit=limit_q,
                min_eligible_files=min_elig,
                toolchain=tc_filter,
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"count": len(queue), "queue": queue}),
                cache_control=b"public, max-age=60, s-maxage=120",
                head_only=head_only,
            )
            return

        if path == "/api/v1/t0/coverage":
            top_pools = _clamp_int(q1("top_pools"), 20, 1, 100)
            cov = await asyncio.to_thread(runtime.t0_coverage_cached, top_pools=top_pools)
            await _send_bytes(
                send,
                200,
                runtime._encode_json(cov),
                cache_control=b"public, max-age=30, s-maxage=60",
                head_only=head_only,
            )
            return

        if path == "/api/v1/t0/receipt":
            cone_q = (q1("cone") or q1("cone_sha256") or "").strip()
            repo_q = (q1("repo") or "").strip()
            file_q = (q1("path") or "").strip()
            t3_p = resolve_t3_db_path(runtime.repo_root)
            t0_p = resolve_t0_receipts_db_path(runtime.repo_root, t3_db_path=t3_p)
            if cone_q:
                rec = await asyncio.to_thread(query_cone_receipt, t0_p, cone_q)
                if rec is None:
                    await _send_bytes(
                        send,
                        404,
                        runtime._encode_json({"error": f"No T0 receipt for cone_sha256: {cone_q}"}),
                        head_only=head_only,
                    )
                    return
                await _send_bytes(
                    send,
                    200,
                    runtime._encode_json(rec),
                    cache_control=b"public, max-age=60, s-maxage=120",
                    head_only=head_only,
                )
                return
            if repo_q and file_q:
                f_rec = await asyncio.to_thread(query_file_t0, t3_p, t0_p, repo_q, file_q)
                if f_rec is None:
                    await _send_bytes(
                        send,
                        404,
                        runtime._encode_json({"error": f"No T3/T0 record for {repo_q}:{file_q}"}),
                        head_only=head_only,
                    )
                    return
                await _send_bytes(
                    send,
                    200,
                    runtime._encode_json(f_rec),
                    cache_control=b"public, max-age=60, s-maxage=120",
                    head_only=head_only,
                )
                return
            await _send_bytes(
                send,
                400,
                runtime._encode_json({"error": "Provide either 'cone' (cone_sha256) or both 'repo' and 'path'"}),
                head_only=head_only,
            )
            return

        if path == "/api/v1/t0/pools":
            t3_p = resolve_t3_db_path(runtime.repo_root)
            t0_p = resolve_t0_receipts_db_path(runtime.repo_root, t3_db_path=t3_p)
            pools = await asyncio.to_thread(list_base_pools, t0_p)
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"count": len(pools), "pools": pools}),
                cache_control=b"public, max-age=30, s-maxage=60",
                head_only=head_only,
            )
            return

        if path == "/api/v1/t0/queue":
            limit_q = _clamp_int(q1("limit"), 200, 1, 1000)
            min_unv = _clamp_int(q1("min_unverified_files"), 1, 1, 100000)
            tc_filter = (q1("toolchain") or "").strip() or None
            pref_warm = (q1("prefer_warmed_pools", "true") or "true").lower() not in ("0", "false", "no")
            shard_count_q = _clamp_int(q1("shard_count"), 1, 1, 128)
            raw_shard_idx = q1("shard_index")
            shard_index_q: int | None = None
            if raw_shard_idx is not None and str(raw_shard_idx).strip() != "":
                shard_index_q = _clamp_int(raw_shard_idx, 0, 0, max(0, shard_count_q - 1))
            raw_pl = q1("priority_lane")
            priority_lane_q: int | None = None
            if raw_pl is not None and str(raw_pl).strip() != "":
                priority_lane_q = _clamp_int(raw_pl, 0, 0, 3)
            raw_max_pl = q1("max_priority_lane")
            max_priority_lane_q: int | None = None
            if raw_max_pl is not None and str(raw_max_pl).strip() != "":
                max_priority_lane_q = _clamp_int(raw_max_pl, 2, 0, 3)
            raw_min_files = q1("min_project_files")
            min_project_files_q: int | None = None
            if raw_min_files is not None and str(raw_min_files).strip() != "":
                min_project_files_q = _clamp_int(raw_min_files, 1, 1, 1000000)
            raw_max_files = q1("max_project_files")
            max_project_files_q: int | None = None
            if raw_max_files is not None and str(raw_max_files).strip() != "":
                max_project_files_q = _clamp_int(raw_max_files, 2000, 1, 1000000)
            skip_failed_q = (q1("include_failed", "false") or "false").lower() not in ("1", "true", "yes")
            only_repo_q = (q1("repo") or "").strip() or None
            only_pr_raw = q1("project_root")
            only_pr_q = (
                ("" if only_pr_raw.strip() == "." else only_pr_raw.strip("/"))
                if only_pr_raw is not None
                else None
            )
            eff_q_limit = 5000 if only_repo_q else limit_q
            queue = await asyncio.to_thread(
                runtime.t0_queue_cached,
                limit=eff_q_limit,
                min_unverified_files=min_unv,
                toolchain=tc_filter,
                prefer_warmed_pools=pref_warm,
                shard_index=shard_index_q,
                shard_count=shard_count_q,
                priority_lane=priority_lane_q,
                max_priority_lane=max_priority_lane_q,
                min_project_files=min_project_files_q,
                max_project_files=max_project_files_q,
                skip_failed_same_sha=skip_failed_q,
            )
            if only_repo_q:
                matched_q = [
                    it
                    for it in queue
                    if str(it.get("repo") or "").lower() == only_repo_q.lower()
                    and (only_pr_q is None or str(it.get("project_root") or "").strip("/") == only_pr_q)
                ]
                if not matched_q and len(queue) >= 5000:
                    def _scan_full_queue_for_repo() -> list[dict[str, Any]]:
                        t3_p = resolve_t3_db_path(runtime.repo_root)
                        t0_p = resolve_t0_receipts_db_path(runtime.repo_root, t3_db_path=t3_p)
                        return select_unverified_t0_work_queue(
                            t3_p,
                            t0_p,
                            analytics_db_path=resolve_analytics_db_path(runtime.repo_root),
                            limit=max(limit_q, 5000),
                            min_unverified_files=min_unv,
                            toolchain=tc_filter,
                            prefer_warmed_pools=pref_warm,
                            shard_index=shard_index_q,
                            shard_count=shard_count_q,
                            priority_lane=priority_lane_q,
                            max_priority_lane=max_priority_lane_q,
                            min_project_files=min_project_files_q,
                            max_project_files=max_project_files_q,
                            only_repo=only_repo_q,
                            only_project_root=only_pr_q,
                            skip_failed_same_sha=skip_failed_q,
                        )

                    matched_q = await asyncio.to_thread(_scan_full_queue_for_repo)
                queue = matched_q[:limit_q]
            await _send_bytes(
                send,
                200,
                runtime._encode_json(
                    {
                        "count": len(queue),
                        "shard_index": shard_index_q,
                        "shard_count": shard_count_q,
                        "priority_lane": priority_lane_q,
                        "max_priority_lane": max_priority_lane_q,
                        "min_project_files": min_project_files_q,
                        "max_project_files": max_project_files_q,
                        "queue": queue,
                    }
                ),
                cache_control=b"no-store",
                head_only=head_only,
            )
            return

        if path == "/api/v1/analytics/summary":
            raw_days = (q1("days") or "30").strip().lower()
            days_arg: int | None
            if raw_days == "all":
                days_arg = None
            else:
                days_arg = _clamp_int(raw_days, 30, 1, 3650)
            include_monitors = (q1("include_monitors") or "0").strip().lower() in {"1", "true", "yes"}
            summary = await asyncio.to_thread(
                query_analytics_summary,
                resolve_analytics_db_path(runtime.repo_root),
                days=days_arg,
                include_monitors=include_monitors,
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json(summary),
                cache_control=b"public, max-age=60, s-maxage=60",
                head_only=head_only,
            )
            return

        if path == "/api/v1/stats":
            await _send_bytes(
                send,
                200,
                runtime.summary_bytes(),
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
            msr_raw = q1("max_sorry_ratio")
            try:
                msr = float(msr_raw) if msr_raw not in (None, "") else None
            except ValueError:
                msr = None
            data = runtime.core.env.repos(
                tier=q1("tier"),
                domain=q1("domain"),
                assistant=q1("assistant"),
                trust_level=q1("trust_level"),
                verified_only=(q1("verified_only", "false") or "false").lower() in ("1", "true", "yes"),
                exclude_flagged=(q1("exclude_flagged", "false") or "false").lower() in ("1", "true", "yes"),
                sorry_free=(q1("sorry_free", "false") or "false").lower() in ("1", "true", "yes"),
                t0_only=(q1("t0_only", "false") or "false").lower() in ("1", "true", "yes"),
                max_sorry_ratio=msr,
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"repositories": data}),
                cache_control=b"public, max-age=60, s-maxage=300, stale-while-revalidate=600",
                head_only=head_only,
            )
            return

        if path == "/api/v1/search/hybrid":
            query = q1("q", "") or ""
            if not query.strip():
                await _send_bytes(send, 400, runtime._encode_json({"error": "Missing query parameter 'q'"}), head_only=head_only)
                return
            if len(query) > MAX_QUERY_CHARS:
                await _send_bytes(send, 400, runtime._encode_json({"error": f"Query too long (max {MAX_QUERY_CHARS} chars)"}), head_only=head_only)
                return
            try:
                res = await asyncio.to_thread(
                    runtime.core.env.hybrid_search,
                    query,
                    domain=q1("domain"),
                    repo=q1("repo"),
                    verified_only=(q1("verified_only", "false") or "false").lower() in ("1", "true", "yes"),
                    prefer_mathlib=(q1("prefer_mathlib", "true") or "true").lower() not in ("0", "false", "no"),
                    prefer_cslib=parse_optional_bool(q1("prefer_cslib")),
                    exclude_private=(q1("exclude_private", "true") or "true").lower() not in ("0", "false", "no"),
                    sorry_free=(q1("sorry_free", "true") or "true").lower() not in ("0", "false", "no", "off"),
                    t0_only=(q1("t0_only", "false") or "false").lower() in ("1", "true", "yes"),
                    lean_version=q1("lean_version"),
                    commit_sha=q1("commit_sha"),
                    snapshot_id=q1("snapshot_id"),
                    include_upstream=(q1("include_upstream", "false") or "false").lower() in ("1", "true", "yes"),
                    include_compiled=(q1("include_compiled", "true") or "true").lower() not in ("0", "false", "no", "off"),
                    deduplicate=(q1("deduplicate", "true") or "true").lower() not in ("0", "false", "no", "off"),
                    limit=_clamp_int(q1("limit"), 12, 1, MAX_LIMIT),
                    paper_limit=_clamp_int(q1("paper_limit"), 6, 1, 50),
                    timing_out=req_timing,
                )
            except StaleSnapshotError as exc:
                await _send_bytes(
                    send,
                    409,
                    runtime._encode_json({**read_error("stale_snapshot"), "active_snapshot_id": exc.active_snapshot_id}),
                    head_only=head_only,
                )
                return
            except ValueError as exc:
                await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": str(exc)}), head_only=head_only)
                return
            req_timing["db_ms"] = float(res.get("db_ms") or 0.0)
            if not head_only:
                runtime.record_rest_decl_serve("hybrid_search", hits=res.get("declarations"))
            await _send_bytes(send, 200, runtime._encode_json(res), cache_control=b"no-store", head_only=head_only)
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
            sorry_free = (q1("sorry_free", "true") or "true").lower() not in ("0", "false", "no", "off")
            t0_only = (q1("t0_only", "false") or "false").lower() in ("1", "true", "yes")
            hits = await asyncio.to_thread(
                runtime.search_fast,
                query,
                domain=q1("domain"),
                repo=q1("repo"),
                assistant=q1("assistant"),
                tier=q1("tier"),
                sorry_free=sorry_free,
                t0_only=t0_only,
                lean_version=q1("lean_version"),
                commit_sha=q1("commit_sha"),
                limit=limit,
                timing_out=req_timing,
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json(
                    {
                        "query": query,
                        "snapshot_id": runtime.snapshot_id(),
                        "sorry_free": sorry_free,
                        "t0_only": t0_only,
                        "count": len(hits),
                        "results": hits,
                    }
                ),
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
            hits = await asyncio.to_thread(
                runtime.papers_fast, pq, domain=q1("domain"), limit=limit, timing_out=req_timing
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"count": len(hits), "papers": hits}),
                cache_control=b"public, max-age=30, s-maxage=120, stale-while-revalidate=300",
                head_only=head_only,
            )
            return

        if path in READ_ROUTES:
            status, out = await asyncio.to_thread(runtime.read_cached, path, qs, timing_out=req_timing)
            if status == 200 and not head_only and isinstance(out, dict):
                if path == "/api/v1/decl" and out.get("ok") is True and out.get("name"):
                    if out.get("elaborated_type"):
                        runtime.record_rest_decl_serve(
                            "get_decl", declarations_served=1, local_decls=0, elaborated_decls=1
                        )
                    else:
                        runtime.record_rest_decl_serve(
                            "get_decl", declarations_served=1, local_decls=1, elaborated_decls=0
                        )
                elif path == "/api/v1/decls":
                    decls_list = out.get("declarations")
                    if isinstance(decls_list, list) and decls_list:
                        runtime.record_rest_decl_serve("read_decls", hits=decls_list)
            await _send_bytes(send, status, runtime._encode_json(out), head_only=head_only)
            return

        # Commit-pinned bulk repo shard export:
        #   GET /api/v1/shards/{owner}/{repo}/{commit_sha}.jsonl.gz
        #   GET /api/v1/shards/{owner%2Frepo}/{commit_sha}.jsonl.gz
        m_shard2 = re.fullmatch(r"/api/v1/shards/([^/]+)/([^/]+)/([0-9a-fA-F]{7,40})\.jsonl\.gz", path)
        m_shard1 = None if m_shard2 else re.fullmatch(r"/api/v1/shards/([^/]+)/([0-9a-fA-F]{7,40})\.jsonl\.gz", path)
        if m_shard2 or m_shard1:
            if m_shard2:
                shard_repo = f"{unquote(m_shard2.group(1))}/{unquote(m_shard2.group(2))}"
                shard_sha = m_shard2.group(3)
            else:
                shard_repo = unquote(m_shard1.group(1))  # type: ignore[union-attr]
                shard_sha = m_shard1.group(2)  # type: ignore[union-attr]
            inc_priv = (q1("include_private", "0") or "0").lower() in ("1", "true", "yes")
            try:
                gz_path, digest, active_sha, snap_id = await asyncio.to_thread(
                    runtime.get_or_build_repo_shard,
                    shard_repo,
                    shard_sha,
                    exclude_private=not inc_priv,
                    timing_out=req_timing,
                )
            except StaleSnapshotError as exc:
                await _send_bytes(
                    send,
                    409,
                    runtime._encode_json(
                        {
                            **read_error("stale_snapshot"),
                            "repo": shard_repo,
                            "active_commit_sha": exc.active_commit_sha,
                            "active_snapshot_id": exc.active_snapshot_id,
                        }
                    ),
                    head_only=head_only,
                )
                return
            except LookupError:
                await _send_bytes(
                    send,
                    404,
                    runtime._encode_json({"ok": False, "error": "unknown_repo", "repo": shard_repo}),
                    head_only=head_only,
                )
                return
            etag = f'"{digest}"'
            inm = header_val(b"if-none-match")
            shard_headers = [
                (b"etag", etag.encode("ascii")),
                (b"x-content-sha256", digest.encode("ascii")),
                (b"x-commit-sha", active_sha.encode("ascii")),
                (b"x-snapshot-id", snap_id.encode("ascii")),
            ]
            if inm and (inm == etag or inm == f"W/{etag}" or inm.strip('"') == digest):
                await _send_bytes(
                    send,
                    304,
                    b"",
                    content_type=b"application/gzip",
                    cache_control=b"public, max-age=31536000, immutable",
                    head_only=True,
                    extra_headers=shard_headers,
                )
                return
            file_size = gz_path.stat().st_size
            resp_headers = [
                (b"content-type", b"application/gzip"),
                (b"content-length", str(file_size).encode("ascii")),
                (b"cache-control", b"public, max-age=31536000, immutable"),
                *_CORS_HEADERS,
                *shard_headers,
            ]
            await send({"type": "http.response.start", "status": 200, "headers": resp_headers})
            if head_only:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
                return
            with gz_path.open("rb") as fh:
                while True:
                    chunk = fh.read(262144)
                    if not chunk:
                        break
                    await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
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
            include_compiled = (q1("include_compiled", "true") or "true").lower() not in ("0", "false", "no", "off")
            deduplicate = (q1("deduplicate", "true") or "true").lower() not in ("0", "false", "no", "off")
            exclude_private = (q1("exclude_private", "0") or "0").lower() in ("1", "true", "yes")
            prefer_mathlib = (q1("prefer_mathlib", "0") or "0").lower() in ("1", "true", "yes")
            prefer_cslib = parse_optional_bool(q1("prefer_cslib"))
            sorry_free = (q1("sorry_free", "true") or "true").lower() not in ("0", "false", "no", "off")
            t0_only = (q1("t0_only", "false") or "false").lower() in ("1", "true", "yes")
            try:
                res = await asyncio.to_thread(
                    runtime.core.env.type_search,
                    query,
                    repo=q1("repo"),
                    domain=q1("domain"),
                    kind=q1("kind"),
                    exclude_private=exclude_private,
                    prefer_mathlib=prefer_mathlib,
                    prefer_cslib=prefer_cslib,
                    sorry_free=sorry_free,
                    t0_only=t0_only,
                    lean_version=q1("lean_version"),
                    commit_sha=q1("commit_sha"),
                    snapshot_id=q1("snapshot_id"),
                    include_upstream=include_upstream,
                    include_compiled=include_compiled,
                    deduplicate=deduplicate,
                    limit=limit,
                    timing_out=req_timing,
                )
            except StaleSnapshotError as exc:
                await _send_bytes(
                    send,
                    409,
                    runtime._encode_json(
                        {
                            **read_error("stale_snapshot"),
                            "active_snapshot_id": exc.active_snapshot_id,
                        }
                    ),
                    head_only=head_only,
                )
                return
            except ValueError as exc:
                await _send_bytes(send, 400, runtime._encode_json({"ok": False, "error": str(exc)}), head_only=head_only)
                return
            if not head_only:
                runtime.record_rest_decl_serve("typesearch", hits=res.get("hits"))
            await _send_bytes(
                send,
                200,
                runtime._encode_json(res),
                cache_control=b"no-store",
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

        m_sub_receipt = re.fullmatch(r"/api/v1/submissions/(sub-[0-9a-f]{8,24})/receipt", path.rstrip("/"))
        if m_sub_receipt:
            sub_id = m_sub_receipt.group(1)
            receipt = await asyncio.to_thread(get_submission_receipt, runtime.repo_root, sub_id)
            if not receipt:
                await _send_bytes(
                    send,
                    404,
                    runtime._encode_json({"error": f"No T0 verification receipt found for {sub_id}"}),
                    cache_control=b"no-store",
                    head_only=head_only,
                )
                return
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"submission_id": sub_id, "receipt": receipt}),
                cache_control=b"no-store",
                head_only=head_only,
            )
            return

        m_sub_item = re.fullmatch(r"/api/v1/submissions/(sub-[0-9a-f]{8,24})", path.rstrip("/"))
        if m_sub_item:
            sub_id = m_sub_item.group(1)
            rec = await asyncio.to_thread(get_submission, runtime.repo_root, sub_id)
            if not rec:
                await _send_bytes(
                    send,
                    404,
                    runtime._encode_json({"error": f"Submission {sub_id} not found"}),
                    cache_control=b"no-store",
                    head_only=head_only,
                )
                return
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"submission": rec}),
                cache_control=b"no-store",
                head_only=head_only,
            )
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
            viewer = q1("viewer")
            if not viewer and bearer_token():
                status = await asyncio.to_thread(runtime.core.profiles.session_status, bearer_token())
                viewer = status.get("profile", {}).get("handle")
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

        if path == "/api/v1/auth/backup-emails":
            result = await asyncio.to_thread(runtime.core.profiles.list_backup_emails, bearer_token())
            await _send_bytes(send, 200, runtime._encode_json({"ok": True, **result}), head_only=head_only)
            return

        if path == "/api/v1/auth/me":
            status = await asyncio.to_thread(runtime.core.profiles.session_status, bearer_token())
            await _send_bytes(
                send, 200 if status["authenticated"] else 401, runtime._encode_json(status), head_only=head_only,
            )
            return

        # The portal accepts session credentials only from its own sign-in request.
        # Keep provider routes inactive until they support a browser-bound exchange.
        if re.fullmatch(r"/api/v1/auth/(github|orcid)(/callback)?", path):
            await _send_bytes(
                send, 501, runtime._encode_json({"ok": False, "error": "Use your GigaLean sign-in key."}),
                head_only=head_only,
            )
            return

        if path.rstrip("/") == "/api/v1/vbm/blocks":
            res = await asyncio.to_thread(
                runtime.core.clm.search_blocks,
                query=(q1("q") or q1("query") or "")[:MAX_QUERY_CHARS] or None,
                domain=(q1("domain") or "").strip() or None,
                status=(q1("status") or "").strip() or None,
                lean_toolchain=(q1("lean_toolchain") or "").strip() or None,
                structural_query=(q1("structural_query") or "")[:MAX_QUERY_CHARS] or None,
                limit=_clamp_int(q1("limit"), 50, 1, MAX_LIMIT),
                offset=_clamp_int(q1("offset"), 0, 0, MAX_OFFSET),
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json(res),
                cache_control=b"no-store",
                head_only=head_only,
            )
            return

        m_vbm_blk = re.fullmatch(r"/api/v1/vbm/blocks/([^/]+)", path.rstrip("/"))
        if m_vbm_blk:
            bid = unquote(m_vbm_blk.group(1))
            blk = await asyncio.to_thread(runtime.core.get_vbm_block, bid)
            if blk is None:
                await _send_bytes(
                    send,
                    404,
                    runtime._encode_json({"ok": False, "error": "not_found", "block_id": bid}),
                    cache_control=b"no-store",
                    head_only=head_only,
                )
                return
            await _send_bytes(
                send,
                200,
                runtime._encode_json(blk),
                cache_control=b"public, max-age=30, s-maxage=120",
                head_only=head_only,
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

        if path == "/api/v1/vbm/audit-toolchain":
            target_tc = q1("target_toolchain", DEFAULT_LEAN_TOOLCHAIN) or DEFAULT_LEAN_TOOLCHAIN
            audit = await asyncio.to_thread(runtime.core.clm.audit_toolchain_drift, target_tc)
            await _send_bytes(
                send,
                200,
                runtime._encode_json({"audit": audit, "stats": runtime.core.clm.stats()}),
                cache_control=b"no-store",
                head_only=head_only,
            )
            return

        if path == "/api/v1/vbm/export":
            raw_ids = (q1("block_ids") or "").strip()
            block_ids = [x.strip() for x in raw_ids.split(",") if x.strip()] or None
            include_retracted = (q1("include_retracted") or "").strip().lower() in ("1", "true", "yes")
            target_tc = q1("target_toolchain")
            bundle = await asyncio.to_thread(
                runtime.core.clm.export_local_bundle,
                block_ids=block_ids,
                include_retracted=include_retracted,
                target_toolchain=target_tc,
            )
            await _send_bytes(
                send,
                200,
                runtime._encode_json(bundle),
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
        if target and target.resolve() in {
            Path(str(runtime.core.profiles.db_path) + suffix) for suffix in ("", "-wal", "-shm", "-journal")
        }:
            target = None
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
