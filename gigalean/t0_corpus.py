"""Milestone 2: Content-addressed corpus T0 kernel verification receipts, coverage analytics, and worker engine.

Connects Milestone 1's transitive T3 audit + Merkle dependency cone hashes (`gigalean_t3_audit.db`)
with real `turbo-lean` + `bwrap` kernel verification:

- **Content-addressed receipts (`gigalean_t0_receipts.db`):** Keyed by `cone_sha256` so verifying
  a clean proof cone ONCE certifies every identical copy across all repositories and commits.
- **Fail-closed soundness checks:** Only files explicitly present in an Ed25519-signed
  `turbo-lean ci-verify` receipt (`per_file_interfaces`), with `forbidden_constructs_found == 0`
  and `allowed_axioms <= {propext, Classical.choice, Quot.sound}`, receive `status = "t0_verified"`.
- **Clean sub-DAG verification on partial repos:** Passes `--exclude` for Milestone-1 ineligible
  files (`t0_eligible == False`, including transitively-sorry roots) so `turbo-lean ci-verify`
  certifies the clean sub-DAG of partially-finished repositories in one batched pass.
- **Cross-DB coverage join & T0-aware queue:** Joins `gigalean_t3_audit.db` and
  `gigalean_t0_receipts.db` via read-only SQLite `ATTACH` to compute true verified file/cone
  coverage, deduplication amplification, and prioritized unverified work queues.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from typing import Any, Iterable

from .common import utcnow_iso
from .t0_verifier import (
    _build_env,
    _cache_pubkey,
    _has_bwrap,
    _parse_json,
    _turbo_lean_version,
    discover_installed_toolchains,
    ensure_signing_key,
    find_turbo_lean_binary,
    normalize_toolchain_id,
    resolve_t0_state_dir,
)
from .t3_audit import audit_repo_directory, resolve_t3_db_path

T0_RECEIPTS_SCHEMA_VERSION = 1

STANDARD_LEAN_AXIOMS: frozenset[str] = frozenset({"propext", "Classical.choice", "Quot.sound"})

VALID_T0_STATUSES: frozenset[str] = frozenset(
    {
        "t0_verified",
        "t0_rejected",
        "t0_build_error",
        "t0_timeout",
        "t0_toolchain_missing",
    }
)


def make_pool_key(lean_toolchain: str | None, mathlib_rev: str | None) -> str:
    """Build canonical pool key `<normalized_toolchain>|<mathlib_rev or ''>`."""
    tc = normalize_toolchain_id(lean_toolchain) if (lean_toolchain or "").strip() else ""
    rev = (mathlib_rev or "").strip().lower()
    return f"{tc}|{rev}"


# Only official upstream Lean 4 releases/RCs may be auto-installed on ephemeral Spot workers.
_OFFICIAL_LEAN_TOOLCHAIN_RE = re.compile(r"^leanprover/lean4:v?4\.\d+\.\d+(?:-[A-Za-z0-9.]+)?$")
_TOOLCHAIN_INSTALL_LOCKS_GUARD = threading.Lock()
_TOOLCHAIN_INSTALL_LOCKS: dict[str, threading.Lock] = {}


def is_official_lean_toolchain(toolchain: str | None) -> bool:
    """Return True iff `toolchain` normalizes to an official `leanprover/lean4:v4.x.y[-rcN]` tag."""
    if not (toolchain or "").strip():
        return False
    tc_norm = normalize_toolchain_id(toolchain)
    return bool(_OFFICIAL_LEAN_TOOLCHAIN_RE.match(tc_norm))


def ensure_official_toolchain_installed(
    toolchain: str,
    *,
    timeout_s: float = 300.0,
) -> tuple[bool, str]:
    """Thread-safely install a pinned official Lean 4 release via `elan` if not yet present."""
    tc_norm = normalize_toolchain_id(toolchain)
    if not is_official_lean_toolchain(tc_norm):
        return False, f"refusing to auto-install non-official toolchain '{tc_norm}'"

    if tc_norm in discover_installed_toolchains():
        return True, ""

    with _TOOLCHAIN_INSTALL_LOCKS_GUARD:
        lock = _TOOLCHAIN_INSTALL_LOCKS.setdefault(tc_norm, threading.Lock())

    with lock:
        if tc_norm in discover_installed_toolchains():
            return True, ""
        try:
            proc = subprocess.run(
                ["elan", "toolchain", "install", tc_norm],
                env=_build_env(),
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except FileNotFoundError:
            return False, "elan binary not found on PATH"
        except subprocess.TimeoutExpired:
            return False, f"elan toolchain install {tc_norm} timed out ({int(timeout_s)}s)"
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[-300:]
            return False, f"elan toolchain install {tc_norm} failed: {detail}"
        if tc_norm not in discover_installed_toolchains():
            return False, f"toolchain '{tc_norm}' still absent after elan install"
        return True, ""


def assign_queue_shards(
    items: list[dict[str, Any]],
    shard_count: int,
) -> list[list[dict[str, Any]]]:
    """Partition a ranked work queue into `shard_count` disjoint pool-affine shards.

    Groups projects by `(lean_toolchain, mathlib_rev)` pool key so each Spot worker warms
    only its assigned Mathlib `.olean` base pools (minimizing NVMe & download duplication).
    If a single giant pool exceeds `1.35 * average_shard_weight`, splits that pool across
    the minimum number of shards needed to keep wall-clock completion balanced.
    """
    n = max(1, int(shard_count))
    if n == 1:
        return [list(items)]
    if not items:
        return [[] for _ in range(n)]

    def _item_weight(x: dict[str, Any]) -> int:
        return max(1, int(x.get("unverified_unique_cones") or x.get("unverified_files") or 1))

    # Remember original priority order so each shard preserves priority ordering.
    indexed = list(enumerate(items))
    pools: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for orig_idx, item in indexed:
        pk = str(item.get("pool_key") or make_pool_key(item.get("lean_toolchain"), item.get("mathlib_rev")))
        pools.setdefault(pk, []).append((orig_idx, item))

    total_weight = sum(_item_weight(item) for _, item in indexed)
    target_per_shard = max(1.0, total_weight / float(n))

    pool_entries = [
        (sum(_item_weight(it) for _, it in entries), pk, entries)
        for pk, entries in pools.items()
    ]
    pool_entries.sort(key=lambda t: (-t[0], t[1]))

    shard_buckets: list[list[tuple[int, dict[str, Any]]]] = [[] for _ in range(n)]
    shard_loads: list[int] = [0 for _ in range(n)]

    for pool_weight, _pk, entries in pool_entries:
        if pool_weight > target_per_shard * 1.35 and len(entries) > 1:
            k_split = min(n, max(2, math.ceil(pool_weight / target_per_shard)))
            target_shards = sorted(range(n), key=lambda s: (shard_loads[s], s))[:k_split]
            sorted_entries = sorted(
                entries,
                key=lambda pair: (
                    -_item_weight(pair[1]),
                    str(pair[1].get("repo") or ""),
                    str(pair[1].get("project_root") or ""),
                    pair[0],
                ),
            )
            for orig_idx, item in sorted_entries:
                best_s = min(target_shards, key=lambda s: (shard_loads[s], s))
                shard_buckets[best_s].append((orig_idx, item))
                shard_loads[best_s] += _item_weight(item)
        else:
            best_s = min(range(n), key=lambda s: (shard_loads[s], s))
            shard_buckets[best_s].extend(entries)
            shard_loads[best_s] += pool_weight

    out: list[list[dict[str, Any]]] = []
    for bucket in shard_buckets:
        bucket.sort(key=lambda pair: pair[0])
        out.append([it for _, it in bucket])
    return out


def resolve_t0_receipts_db_path(
    repo_root: Path | None = None,
    *,
    t3_db_path: Path | str | None = None,
    explicit: Path | str | None = None,
) -> Path:
    """Resolve persistent SQLite path for content-addressed corpus T0 receipts."""
    if explicit:
        return Path(explicit).resolve()
    env_p = (os.environ.get("GIGALEAN_T0_RECEIPTS_DB") or "").strip()
    if env_p:
        return Path(env_p).resolve()
    if t3_db_path:
        return (Path(t3_db_path).resolve().parent / "gigalean_t0_receipts.db").resolve()
    t3_env = (os.environ.get("GIGALEAN_T3_DB") or "").strip()
    if t3_env:
        return (Path(t3_env).resolve().parent / "gigalean_t0_receipts.db").resolve()
    decls_env = (os.environ.get("GIGALEAN_DECLS_DB") or "").strip()
    if decls_env:
        return (Path(decls_env).resolve().parent / "gigalean_t0_receipts.db").resolve()
    base = Path(repo_root).resolve() if repo_root is not None else Path.cwd().resolve()
    return (base / ".cache" / "gigalean_t0_receipts.db").resolve()


def _connect_rw(db_path: Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    return conn


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.execute("PRAGMA query_only = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def init_t0_receipts_db(db_path: Path) -> Path:
    """Create/upgrade the Milestone 2 content-addressed T0 receipt SQLite schema."""
    db_path = Path(db_path).resolve()
    conn = _connect_rw(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS t0_cone_receipts (
                cone_sha256 TEXT PRIMARY KEY,
                source_sha256 TEXT NOT NULL,
                lean_toolchain TEXT NOT NULL,
                mathlib_rev TEXT,
                manifest_deps_hash TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                interface_hash TEXT NOT NULL DEFAULT '',
                kernel_engine TEXT NOT NULL DEFAULT 'standard',
                allowed_axioms_json TEXT NOT NULL DEFAULT '[]',
                forbidden_constructs INTEGER NOT NULL DEFAULT 0,
                receipt_blake3 TEXT NOT NULL DEFAULT '',
                ed25519_pubkey TEXT NOT NULL DEFAULT '',
                ed25519_signature TEXT NOT NULL DEFAULT '',
                receipt_verified INTEGER NOT NULL DEFAULT 0,
                receipt_json TEXT NOT NULL DEFAULT '{}',
                turbo_lean_version TEXT NOT NULL DEFAULT '',
                sandbox_backend TEXT NOT NULL DEFAULT '',
                lane TEXT NOT NULL DEFAULT 'lane1_lake',
                source_repo TEXT NOT NULL DEFAULT '',
                source_path TEXT NOT NULL DEFAULT '',
                source_head_sha TEXT NOT NULL DEFAULT '',
                elapsed_ms REAL NOT NULL DEFAULT 0.0,
                error_summary TEXT NOT NULL DEFAULT '',
                verified_at_utc TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS t0_project_runs (
                repo TEXT NOT NULL,
                project_root TEXT NOT NULL,
                head_sha TEXT NOT NULL,
                lean_toolchain TEXT NOT NULL DEFAULT '',
                mathlib_rev TEXT,
                lane TEXT NOT NULL DEFAULT 'lane1_lake',
                status TEXT NOT NULL,
                files_eligible INTEGER NOT NULL DEFAULT 0,
                files_cached_cone INTEGER NOT NULL DEFAULT 0,
                files_verified INTEGER NOT NULL DEFAULT 0,
                files_rejected INTEGER NOT NULL DEFAULT 0,
                files_failed INTEGER NOT NULL DEFAULT 0,
                pool_key TEXT NOT NULL DEFAULT '',
                pool_hit INTEGER NOT NULL DEFAULT 0,
                elapsed_sec REAL NOT NULL DEFAULT 0.0,
                worker_id TEXT NOT NULL DEFAULT '',
                receipt_blake3 TEXT NOT NULL DEFAULT '',
                error_summary TEXT NOT NULL DEFAULT '',
                started_at_utc TEXT NOT NULL,
                finished_at_utc TEXT NOT NULL,
                PRIMARY KEY (repo, project_root, head_sha)
            );

            CREATE TABLE IF NOT EXISTS t0_base_pools (
                pool_key TEXT PRIMARY KEY,
                lean_toolchain TEXT NOT NULL,
                mathlib_rev TEXT,
                pool_dir TEXT NOT NULL,
                status TEXT NOT NULL,
                olean_count INTEGER NOT NULL DEFAULT 0,
                size_bytes INTEGER NOT NULL DEFAULT 0,
                warmed_at_utc TEXT NOT NULL,
                last_used_at_utc TEXT NOT NULL,
                error_summary TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_t0_cone_status_tc
                ON t0_cone_receipts(status, lean_toolchain);
            CREATE INDEX IF NOT EXISTS idx_t0_cone_source
                ON t0_cone_receipts(source_sha256);
            CREATE INDEX IF NOT EXISTS idx_t0_cone_blake3
                ON t0_cone_receipts(receipt_blake3);
            CREATE INDEX IF NOT EXISTS idx_t0_runs_status_time
                ON t0_project_runs(status, finished_at_utc DESC);
            CREATE INDEX IF NOT EXISTS idx_t0_pools_status_tc
                ON t0_base_pools(status, lean_toolchain, mathlib_rev);
            """
        )
        now = utcnow_iso()
        conn.execute(
            "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
            (str(T0_RECEIPTS_SCHEMA_VERSION),),
        )
        conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('created_at_utc', ?)", (now,))
        conn.commit()
    finally:
        conn.close()
    return db_path


def verify_receipt_signature_cli(
    receipt: dict[str, Any],
    *,
    expected_pubkey: str | None = None,
    timeout_s: float = 15.0,
) -> tuple[bool, str]:
    """Verify an Ed25519 receipt offline via `turbo-lean verify-receipt --require-signature`."""
    binary = find_turbo_lean_binary()
    if not binary:
        return False, "turbo-lean binary not installed for offline receipt verification"
    pubkey = (expected_pubkey or str(receipt.get("ed25519_pubkey") or "")).strip()
    if not pubkey:
        return False, "receipt missing ed25519_pubkey"
    with tempfile.TemporaryDirectory(prefix="gigalean_vr_") as td:
        rp = Path(td) / "receipt.json"
        rp.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        cmd = [
            binary,
            "--no-telemetry",
            "verify-receipt",
            "--json",
            "--require-signature",
            "--verify-pubkey",
            pubkey,
            str(rp),
        ]
        try:
            proc = subprocess.run(cmd, env=_build_env(), capture_output=True, text=True, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            return False, "verify-receipt timed out"
        if proc.returncode == 0:
            return True, ""
        detail = (proc.stderr or proc.stdout or "verify-receipt rejected signature").strip()[:400]
        return False, detail


def validate_receipt_soundness(
    receipt: dict[str, Any],
    *,
    allowed_axioms: Iterable[str] | None = None,
    expected_file_rel: str | None = None,
    verify_signature: bool = False,
    trusted_pubkeys: set[str] | None = None,
) -> tuple[bool, list[str]]:
    """Fail-closed validation of a T0 kernel receipt before accepting `status = 't0_verified'`."""
    errors: list[str] = []
    if not isinstance(receipt, dict):
        return False, ["receipt payload must be a JSON object"]

    # 1. Zero forbidden constructs (sorry, unsafe, FFI, native_decide, etc.)
    forb = int(receipt.get("forbidden_constructs_found") or 0)
    if forb != 0:
        errors.append(f"forbidden_constructs_found={forb} (must be 0)")

    # 2. Strict standard axioms only
    ax_list = list(allowed_axioms) if allowed_axioms is not None else list(receipt.get("allowed_axioms") or [])
    if ax_list:
        extra = sorted(set(str(a) for a in ax_list) - STANDARD_LEAN_AXIOMS)
        if extra:
            errors.append(f"non-standard axioms present: {', '.join(extra)}")

    # 3. Cryptographic provenance fields must be populated
    blake3 = str(receipt.get("receipt_blake3") or "").strip()
    pubkey = str(receipt.get("ed25519_pubkey") or "").strip()
    sig = str(receipt.get("ed25519_signature") or "").strip()
    if len(blake3) < 32:
        errors.append("missing or malformed receipt_blake3")
    if len(pubkey) < 32:
        errors.append("missing or malformed ed25519_pubkey")
    if len(sig) < 64:
        errors.append("missing or malformed ed25519_signature")

    if trusted_pubkeys is not None and pubkey not in trusted_pubkeys:
        errors.append(f"ed25519_pubkey {pubkey[:16]}... is not in trusted worker pubkey allowlist")

    # 4. File membership in per_file_interfaces when certifying a specific module file
    pfi = receipt.get("per_file_interfaces")
    if expected_file_rel is not None:
        norm_rel = expected_file_rel.replace("\\", "/").lstrip("./")
        if not isinstance(pfi, dict) or norm_rel not in pfi or not str(pfi.get(norm_rel) or "").strip():
            errors.append(f"file '{norm_rel}' not attested in receipt per_file_interfaces")

    # 5. Optional cryptographic Ed25519 verification via turbo-lean CLI
    if verify_signature and not errors:
        sig_ok, sig_err = verify_receipt_signature_cli(receipt, expected_pubkey=pubkey)
        if not sig_ok:
            errors.append(sig_err)

    return len(errors) == 0, errors


def record_cone_receipts(db_path: Path, records: Iterable[dict[str, Any]], *, allow_downgrade: bool = False) -> dict[str, int]:
    """Atomically upsert content-addressed cone receipts.

    By default (`allow_downgrade=False`), an existing `t0_verified` receipt for an immutable
    `cone_sha256` is never overwritten by a later error/timeout/rejection.
    """
    db_path = init_t0_receipts_db(db_path)
    items = list(records)
    if not items:
        return {"inserted": 0, "updated": 0, "preserved_verified": 0}

    now = utcnow_iso()
    conn = _connect_rw(db_path)
    inserted = 0
    updated = 0
    preserved = 0
    try:
        existing_status: dict[str, str] = {}
        cones = [str(r.get("cone_sha256") or "").strip() for r in items if r.get("cone_sha256")]
        for i in range(0, len(cones), 500):
            chunk = cones[i : i + 500]
            ph = ",".join("?" for _ in chunk)
            for c_hash, st in conn.execute(
                f"SELECT cone_sha256, status FROM t0_cone_receipts WHERE cone_sha256 IN ({ph})",
                chunk,
            ).fetchall():
                existing_status[str(c_hash)] = str(st)

        params: list[tuple[Any, ...]] = []
        for rec in items:
            cone = str(rec.get("cone_sha256") or "").strip()
            if not cone:
                continue
            status = str(rec.get("status") or "t0_build_error")
            if status not in VALID_T0_STATUSES:
                status = "t0_rejected"
            prev_st = existing_status.get(cone)
            if prev_st == "t0_verified" and status != "t0_verified" and not allow_downgrade:
                preserved += 1
                continue
            if prev_st is None:
                inserted += 1
            else:
                updated += 1

            ax = rec.get("allowed_axioms")
            ax_json = json.dumps(list(ax)) if isinstance(ax, (list, tuple, set)) else str(rec.get("allowed_axioms_json") or "[]")
            rcpt_obj = rec.get("receipt")
            rcpt_json = (
                json.dumps(rcpt_obj, separators=(",", ":"), sort_keys=True)
                if isinstance(rcpt_obj, dict)
                else str(rec.get("receipt_json") or "{}")
            )
            params.append(
                (
                    cone,
                    str(rec.get("source_sha256") or ""),
                    str(rec.get("lean_toolchain") or ""),
                    rec.get("mathlib_rev") or None,
                    str(rec.get("manifest_deps_hash") or ""),
                    status,
                    str(rec.get("interface_hash") or ""),
                    str(rec.get("kernel_engine") or "standard"),
                    ax_json,
                    int(rec.get("forbidden_constructs") or 0),
                    str(rec.get("receipt_blake3") or ""),
                    str(rec.get("ed25519_pubkey") or ""),
                    str(rec.get("ed25519_signature") or ""),
                    1 if rec.get("receipt_verified") else 0,
                    rcpt_json,
                    str(rec.get("turbo_lean_version") or ""),
                    str(rec.get("sandbox_backend") or ""),
                    str(rec.get("lane") or "lane1_lake"),
                    str(rec.get("source_repo") or ""),
                    str(rec.get("source_path") or ""),
                    str(rec.get("source_head_sha") or ""),
                    float(rec.get("elapsed_ms") or 0.0),
                    str(rec.get("error_summary") or "")[:800],
                    str(rec.get("verified_at_utc") or now),
                )
            )

        if params:
            conn.executemany(
                """
                INSERT OR REPLACE INTO t0_cone_receipts (
                    cone_sha256, source_sha256, lean_toolchain, mathlib_rev, manifest_deps_hash,
                    status, interface_hash, kernel_engine, allowed_axioms_json, forbidden_constructs,
                    receipt_blake3, ed25519_pubkey, ed25519_signature, receipt_verified, receipt_json,
                    turbo_lean_version, sandbox_backend, lane, source_repo, source_path, source_head_sha,
                    elapsed_ms, error_summary, verified_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                params,
            )
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('updated_at_utc', ?)", (now,))
            conn.commit()
    finally:
        conn.close()
    return {"inserted": inserted, "updated": updated, "preserved_verified": preserved}


def record_project_run(db_path: Path, run: dict[str, Any]) -> None:
    """Persist per-(repo, project_root, head_sha) execution telemetry."""
    db_path = init_t0_receipts_db(db_path)
    now = utcnow_iso()
    conn = _connect_rw(db_path)
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO t0_project_runs (
                repo, project_root, head_sha, lean_toolchain, mathlib_rev, lane, status,
                files_eligible, files_cached_cone, files_verified, files_rejected, files_failed,
                pool_key, pool_hit, elapsed_sec, worker_id, receipt_blake3, error_summary,
                started_at_utc, finished_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(run.get("repo") or ""),
                str(run.get("project_root") or ""),
                str(run.get("head_sha") or ""),
                str(run.get("lean_toolchain") or ""),
                run.get("mathlib_rev") or None,
                str(run.get("lane") or "lane1_lake"),
                str(run.get("status") or "t0_build_error"),
                int(run.get("files_eligible") or 0),
                int(run.get("files_cached_cone") or 0),
                int(run.get("files_verified") or 0),
                int(run.get("files_rejected") or 0),
                int(run.get("files_failed") or 0),
                str(run.get("pool_key") or ""),
                1 if run.get("pool_hit") else 0,
                float(run.get("elapsed_sec") or 0.0),
                str(run.get("worker_id") or ""),
                str(run.get("receipt_blake3") or ""),
                str(run.get("error_summary") or "")[:800],
                str(run.get("started_at_utc") or now),
                str(run.get("finished_at_utc") or now),
            ),
        )
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('updated_at_utc', ?)", (now,))
        conn.commit()
    finally:
        conn.close()


def upsert_base_pool(db_path: Path, pool: dict[str, Any]) -> None:
    """Record or update a pre-warmed (lean_toolchain, mathlib_rev) .olean base pool."""
    db_path = init_t0_receipts_db(db_path)
    now = utcnow_iso()
    tc = str(pool.get("lean_toolchain") or "")
    mrev = pool.get("mathlib_rev") or None
    pkey = str(pool.get("pool_key") or make_pool_key(tc, mrev))
    conn = _connect_rw(db_path)
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO t0_base_pools (
                pool_key, lean_toolchain, mathlib_rev, pool_dir, status,
                olean_count, size_bytes, warmed_at_utc, last_used_at_utc, error_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pkey,
                tc,
                mrev,
                str(pool.get("pool_dir") or ""),
                str(pool.get("status") or "ready"),
                int(pool.get("olean_count") or 0),
                int(pool.get("size_bytes") or 0),
                str(pool.get("warmed_at_utc") or now),
                str(pool.get("last_used_at_utc") or now),
                str(pool.get("error_summary") or "")[:800],
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_verified_cone_hashes(db_path: Path, cone_hashes: Iterable[str]) -> set[str]:
    """Return subset of `cone_hashes` already carrying `status = 't0_verified'`."""
    db_path = Path(db_path)
    uniq = sorted({str(c).strip() for c in cone_hashes if c})
    if not uniq or not db_path.is_file():
        return set()
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error:
        return set()
    found: set[str] = set()
    try:
        for i in range(0, len(uniq), 500):
            chunk = uniq[i : i + 500]
            ph = ",".join("?" for _ in chunk)
            for (c_hash,) in conn.execute(
                f"SELECT cone_sha256 FROM t0_cone_receipts WHERE status = 't0_verified' AND cone_sha256 IN ({ph})",
                chunk,
            ).fetchall():
                found.add(str(c_hash))
    except sqlite3.Error:
        return found
    finally:
        conn.close()
    return found


def query_cone_receipt(db_path: Path, cone_sha256: str) -> dict[str, Any] | None:
    """Look up a single content-addressed T0 receipt by `cone_sha256`."""
    db_path = Path(db_path)
    cone = (cone_sha256 or "").strip().lower()
    if not cone or not db_path.is_file():
        return None
    try:
        conn = _connect_ro(db_path)
    except sqlite3.Error:
        return None
    try:
        r = conn.execute(
            """
            SELECT
                cone_sha256, source_sha256, lean_toolchain, mathlib_rev, manifest_deps_hash,
                status, interface_hash, kernel_engine, allowed_axioms_json, forbidden_constructs,
                receipt_blake3, ed25519_pubkey, ed25519_signature, receipt_verified, receipt_json,
                turbo_lean_version, sandbox_backend, lane, source_repo, source_path, source_head_sha,
                elapsed_ms, error_summary, verified_at_utc
            FROM t0_cone_receipts
            WHERE cone_sha256 = ?
            """,
            (cone,),
        ).fetchone()
        if r is None:
            return None
        return {
            "cone_sha256": str(r[0]),
            "source_sha256": str(r[1]),
            "lean_toolchain": str(r[2]),
            "mathlib_rev": r[3],
            "manifest_deps_hash": str(r[4] or ""),
            "status": str(r[5]),
            "verified": str(r[5]) == "t0_verified",
            "interface_hash": str(r[6] or ""),
            "kernel_engine": str(r[7] or "standard"),
            "allowed_axioms": json.loads(r[8] or "[]"),
            "forbidden_constructs": int(r[9] or 0),
            "receipt_blake3": str(r[10] or ""),
            "ed25519_pubkey": str(r[11] or ""),
            "ed25519_signature": str(r[12] or ""),
            "receipt_verified": bool(r[13]),
            "receipt": json.loads(r[14] or "{}"),
            "turbo_lean_version": str(r[15] or ""),
            "sandbox_backend": str(r[16] or ""),
            "lane": str(r[17] or ""),
            "provenance": {
                "repo": str(r[18] or ""),
                "path": str(r[19] or ""),
                "head_sha": str(r[20] or ""),
            },
            "elapsed_ms": float(r[21] or 0.0),
            "error_summary": str(r[22] or ""),
            "verified_at_utc": str(r[23] or ""),
        }
    finally:
        conn.close()


def query_file_t0(t3_db_path: Path, t0_db_path: Path, repo: str, path: str) -> dict[str, Any] | None:
    """Resolve a file's T3 record together with its content-addressed T0 receipt (if any)."""
    from .t3_audit import query_file_t3

    t3 = query_file_t3(t3_db_path, repo, path)
    if t3 is None:
        return None
    cone_hash = str(t3.get("cone_sha256") or "")
    rcpt = query_cone_receipt(t0_db_path, cone_hash) if cone_hash else None
    inherited = bool(
        rcpt
        and rcpt.get("verified")
        and (
            rcpt["provenance"]["repo"].lower() != repo.lower()
            or rcpt["provenance"]["path"] != t3["path"]
        )
    )
    return {
        "repo": t3["repo"],
        "path": t3["path"],
        "module_name": t3["module_name"],
        "cone_sha256": cone_hash,
        "source_sha256": t3["source_sha256"],
        "t3_status": t3["t3_status"],
        "t0_eligible": t3["t0_eligible"],
        "t0_ineligible_reason": t3["t0_ineligible_reason"],
        "t0_status": rcpt["status"] if rcpt else "unverified",
        "t0_verified": bool(rcpt and rcpt.get("verified")),
        "t0_inherited_via_cone_dedup": inherited,
        "t0_receipt": rcpt,
    }


def list_base_pools(t0_db_path: Path) -> list[dict[str, Any]]:
    """Return all recorded (lean_toolchain, mathlib_rev) .olean base pools."""
    t0_db_path = Path(t0_db_path)
    if not t0_db_path.is_file():
        return []
    try:
        conn = _connect_ro(t0_db_path)
    except sqlite3.Error:
        return []
    try:
        rows = conn.execute(
            """
            SELECT
                pool_key, lean_toolchain, mathlib_rev, pool_dir, status,
                olean_count, size_bytes, warmed_at_utc, last_used_at_utc, error_summary
            FROM t0_base_pools
            ORDER BY CASE status WHEN 'ready' THEN 0 WHEN 'warming' THEN 1 ELSE 2 END,
                     last_used_at_utc DESC
            """
        ).fetchall()
        return [
            {
                "pool_key": str(r[0]),
                "lean_toolchain": str(r[1]),
                "mathlib_rev": r[2],
                "pool_dir": str(r[3]),
                "status": str(r[4]),
                "olean_count": int(r[5] or 0),
                "size_bytes": int(r[6] or 0),
                "warmed_at_utc": str(r[7] or ""),
                "last_used_at_utc": str(r[8] or ""),
                "error_summary": str(r[9] or ""),
            }
            for r in rows
        ]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def query_t0_coverage(
    t3_db_path: Path,
    t0_db_path: Path,
    *,
    top_pools: int = 20,
) -> dict[str, Any]:
    """Compute corpus-wide T0 verification coverage by joining `t3_audit.db` and `t0_receipts.db`."""
    t3_p = Path(t3_db_path)
    t0_p = Path(t0_db_path)
    has_t3 = t3_p.is_file()
    has_t0 = t0_p.is_file()

    if not has_t0 and not has_t3:
        return {
            "available": False,
            "t3_available": False,
            "t0_available": False,
            "schema_version": T0_RECEIPTS_SCHEMA_VERSION,
            "t0_verified_unique_cones": 0,
            "t0_verified_files": 0,
            "t0_eligible_files": 0,
            "total_audited_files": 0,
            "t0_verified_pct_of_eligible": 0.0,
            "t0_verified_pct_of_audited": 0.0,
            "dedup_amplification_ratio": 1.0,
            "receipt_status_counts": {},
            "pools_ready": 0,
            "top_pools_coverage": [],
        }

    # Base T0 receipt counts (works even before T3 DB exists)
    receipt_counts: dict[str, int] = {}
    lane_counts: dict[str, int] = {}
    project_run_counts: dict[str, int] = {}
    pools_ready = 0
    pools_total = 0
    pools_bytes = 0
    t0_updated: str | None = None

    if has_t0:
        conn0 = _connect_ro(t0_p)
        try:
            meta0 = dict(conn0.execute("SELECT key, value FROM meta").fetchall())
            t0_updated = meta0.get("updated_at_utc")
            for st, cnt in conn0.execute(
                "SELECT status, COUNT(*) FROM t0_cone_receipts GROUP BY status"
            ).fetchall():
                receipt_counts[str(st)] = int(cnt or 0)
            for lane, cnt in conn0.execute(
                "SELECT lane, COUNT(*) FROM t0_cone_receipts WHERE status = 't0_verified' GROUP BY lane"
            ).fetchall():
                lane_counts[str(lane)] = int(cnt or 0)
            for st, cnt in conn0.execute(
                "SELECT status, COUNT(*) FROM t0_project_runs GROUP BY status"
            ).fetchall():
                project_run_counts[str(st)] = int(cnt or 0)
            p_row = conn0.execute(
                """
                SELECT
                    COUNT(*),
                    COALESCE(SUM(CASE WHEN status = 'ready' THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(CASE WHEN status = 'ready' THEN size_bytes ELSE 0 END), 0)
                FROM t0_base_pools
                """
            ).fetchone()
            if p_row:
                pools_total, pools_ready, pools_bytes = int(p_row[0] or 0), int(p_row[1] or 0), int(p_row[2] or 0)
        finally:
            conn0.close()

    verified_unique_cones = int(receipt_counts.get("t0_verified", 0))

    total_audited_files = 0
    t0_eligible_files = 0
    unique_eligible_cones = 0
    t0_verified_files = 0
    t0_verified_eligible_files = 0
    t0_verified_eligible_cones = 0
    t0_verified_repos = 0
    top_pools_cov: list[dict[str, Any]] = []

    if has_t3:
        conn = _connect_ro(t3_p)
        try:
            agg_t3 = conn.execute(
                """
                SELECT
                    COALESCE(SUM(total_files), 0),
                    COALESCE(SUM(t0_eligible_files), 0)
                FROM repo_t3_state
                """
            ).fetchone()
            total_audited_files = int(agg_t3[0] or 0)
            t0_eligible_files = int(agg_t3[1] or 0)
            unique_eligible_cones = int(
                conn.execute("SELECT COUNT(DISTINCT cone_sha256) FROM file_t3_audit WHERE t0_eligible = 1").fetchone()[0] or 0
            )

            if has_t0:
                t0_uri = t0_p.resolve().as_uri() + "?mode=ro"
                conn.execute("ATTACH DATABASE ? AS t0db", (t0_uri,))
                try:
                    jrow = conn.execute(
                        """
                        SELECT
                            COUNT(*),
                            COALESCE(SUM(CASE WHEN f.t0_eligible = 1 THEN 1 ELSE 0 END), 0),
                            COUNT(DISTINCT CASE WHEN f.t0_eligible = 1 THEN f.cone_sha256 END),
                            COUNT(DISTINCT f.repo)
                        FROM file_t3_audit f
                        INNER JOIN t0db.t0_cone_receipts r
                            ON r.cone_sha256 = f.cone_sha256
                           AND r.status = 't0_verified'
                        """
                    ).fetchone()
                    t0_verified_files = int(jrow[0] or 0)
                    t0_verified_eligible_files = int(jrow[1] or 0)
                    t0_verified_eligible_cones = int(jrow[2] or 0)
                    t0_verified_repos = int(jrow[3] or 0)

                    # Pool-level coverage + readiness
                    ready_keys = {
                        str(r[0])
                        for r in conn.execute("SELECT pool_key FROM t0db.t0_base_pools WHERE status = 'ready'").fetchall()
                    }
                    pool_rows = conn.execute(
                        """
                        SELECT
                            COALESCE(lp.lean_toolchain, ''),
                            COALESCE(lp.mathlib_rev, ''),
                            COUNT(DISTINCT lp.repo || '::' || lp.project_root),
                            COUNT(*),
                            COALESCE(SUM(CASE WHEN f.t0_eligible = 1 THEN 1 ELSE 0 END), 0),
                            COALESCE(SUM(CASE WHEN r.status = 't0_verified' THEN 1 ELSE 0 END), 0)
                        FROM file_t3_audit f
                        INNER JOIN lake_projects lp
                            ON lp.repo = f.repo AND lp.project_root = f.project_root
                        LEFT JOIN t0db.t0_cone_receipts r
                            ON r.cone_sha256 = f.cone_sha256 AND r.status = 't0_verified'
                        WHERE COALESCE(lp.lean_toolchain, '') != ''
                        GROUP BY COALESCE(lp.lean_toolchain, ''), COALESCE(lp.mathlib_rev, '')
                        ORDER BY SUM(CASE WHEN f.t0_eligible = 1 THEN 1 ELSE 0 END) DESC, COUNT(*) DESC
                        LIMIT ?
                        """,
                        (max(1, min(int(top_pools), 100)),),
                    ).fetchall()
                    for pr in pool_rows:
                        tc = str(pr[0] or "")
                        mrev = pr[1] or None
                        pk = make_pool_key(tc, mrev)
                        elig = int(pr[4] or 0)
                        ver = int(pr[5] or 0)
                        top_pools_cov.append(
                            {
                                "pool_key": pk,
                                "lean_toolchain": tc,
                                "mathlib_rev": mrev,
                                "pool_ready": pk in ready_keys,
                                "projects": int(pr[2] or 0),
                                "lean_files": int(pr[3] or 0),
                                "t0_eligible_files": elig,
                                "t0_verified_files": ver,
                                "t0_verified_pct_of_eligible": round(100.0 * ver / elig, 2) if elig > 0 else 0.0,
                            }
                        )
                finally:
                    conn.execute("DETACH DATABASE t0db")
        finally:
            conn.close()

    pct_eligible = round(100.0 * t0_verified_eligible_files / t0_eligible_files, 2) if t0_eligible_files > 0 else 0.0
    pct_audited = round(100.0 * t0_verified_files / total_audited_files, 2) if total_audited_files > 0 else 0.0
    amplification = (
        round(t0_verified_files / t0_verified_eligible_cones, 2)
        if t0_verified_eligible_cones > 0
        else (1.0 if verified_unique_cones == 0 else round(max(1, t0_verified_files) / verified_unique_cones, 2))
    )

    return {
        "available": has_t0 or has_t3,
        "t3_available": has_t3,
        "t0_available": has_t0,
        "schema_version": T0_RECEIPTS_SCHEMA_VERSION,
        "updated_at_utc": t0_updated,
        "total_audited_files": total_audited_files,
        "t0_eligible_files": t0_eligible_files,
        "unique_eligible_cones": unique_eligible_cones,
        "t0_verified_unique_cones": verified_unique_cones,
        "t0_verified_eligible_cones": t0_verified_eligible_cones,
        "t0_verified_files": t0_verified_files,
        "t0_verified_eligible_files": t0_verified_eligible_files,
        "t0_verified_repos": t0_verified_repos,
        "t0_verified_pct_of_eligible": pct_eligible,
        "t0_verified_pct_of_audited": pct_audited,
        "dedup_amplification_ratio": amplification,
        "receipt_status_counts": receipt_counts,
        "verified_by_lane": lane_counts,
        "project_runs": project_run_counts,
        "pools_total": pools_total,
        "pools_ready": pools_ready,
        "pools_ready_bytes": pools_bytes,
        "top_pools_coverage": top_pools_cov,
    }


def select_unverified_t0_work_queue(
    t3_db_path: Path,
    t0_db_path: Path,
    *,
    limit: int = 200,
    min_unverified_files: int = 1,
    toolchain: str | None = None,
    prefer_warmed_pools: bool = True,
    installed_toolchains_only: bool = False,
    shard_index: int | None = None,
    shard_count: int = 1,
) -> list[dict[str, Any]]:
    """Select Lake projects with remaining unverified `t0_eligible` cones, boosting warmed pools.

    When `shard_count > 1` and `shard_index` is set (`0 <= shard_index < shard_count`),
    partitions the full unverified queue across `shard_count` disjoint pool-affine shards
    via `assign_queue_shards()` before applying `limit`, so parallel Spot VMs never duplicate
    work and each VM warms only its own Mathlib `.olean` pools.
    """
    t3_p = Path(t3_db_path)
    t0_p = Path(t0_db_path)
    if not t3_p.is_file():
        return []

    installed_set = set(discover_installed_toolchains()) if installed_toolchains_only else None
    conn = _connect_ro(t3_p)
    try:
        has_t0 = t0_p.is_file()
        ready_keys: set[str] = set()
        if has_t0:
            conn.execute("ATTACH DATABASE ? AS t0db", (t0_p.resolve().as_uri() + "?mode=ro",))
            try:
                ready_keys = {
                    str(r[0])
                    for r in conn.execute("SELECT pool_key FROM t0db.t0_base_pools WHERE status = 'ready'").fetchall()
                }
            except sqlite3.Error:
                ready_keys = set()

        where = ["lp.lakefile_alert = 0", "COALESCE(lp.lean_toolchain, '') != ''", "f.t0_eligible = 1"]
        params: list[Any] = []
        if toolchain:
            where.append("lp.lean_toolchain = ?")
            params.append(toolchain.strip())

        if has_t0:
            sql = f"""
                SELECT
                    lp.repo,
                    lp.project_root,
                    lp.lakefile_path,
                    lp.lean_toolchain,
                    lp.mathlib_rev,
                    lp.batteries_rev,
                    lp.manifest_deps_hash,
                    lp.head_sha,
                    lp.lean_file_count,
                    lp.t0_eligible_files,
                    COUNT(*) AS unverified_files,
                    COUNT(DISTINCT f.cone_sha256) AS unverified_unique_cones
                FROM file_t3_audit f
                INNER JOIN lake_projects lp
                    ON lp.repo = f.repo AND lp.project_root = f.project_root
                LEFT JOIN t0db.t0_cone_receipts r
                    ON r.cone_sha256 = f.cone_sha256 AND r.status = 't0_verified'
                WHERE {' AND '.join(where)} AND r.cone_sha256 IS NULL
                GROUP BY lp.repo, lp.project_root
                HAVING COUNT(*) >= ?
            """
        else:
            sql = f"""
                SELECT
                    lp.repo,
                    lp.project_root,
                    lp.lakefile_path,
                    lp.lean_toolchain,
                    lp.mathlib_rev,
                    lp.batteries_rev,
                    lp.manifest_deps_hash,
                    lp.head_sha,
                    lp.lean_file_count,
                    lp.t0_eligible_files,
                    COUNT(*) AS unverified_files,
                    COUNT(DISTINCT f.cone_sha256) AS unverified_unique_cones
                FROM file_t3_audit f
                INNER JOIN lake_projects lp
                    ON lp.repo = f.repo AND lp.project_root = f.project_root
                WHERE {' AND '.join(where)}
                GROUP BY lp.repo, lp.project_root
                HAVING COUNT(*) >= ?
            """
        params.append(max(1, int(min_unverified_files)))
        raw_rows = conn.execute(sql, params).fetchall()

        if has_t0:
            conn.execute("DETACH DATABASE t0db")

        # Rank projects:
        #   1. Already-warmed pool (or mathlib-free Lane 0/1) first when prefer_warmed_pools=True
        #   2. Larger shared pool size first (maximizes base-pool amortization)
        #   3. Highest unverified_unique_cones count
        pool_totals: dict[str, int] = {}
        items: list[dict[str, Any]] = []
        for r in raw_rows:
            tc = str(r[3] or "").strip()
            # Skip non-elan local build paths (e.g. `build/release/stage1` in lean4 compiler tests).
            if not tc or tc.startswith((".", "/", "~")) or "\\" in tc or ("/" in tc and ":" not in tc):
                continue
            if installed_set is not None and normalize_toolchain_id(tc) not in installed_set:
                continue
            mrev = r[4] or None
            pk = make_pool_key(tc, mrev)
            is_mathlib_free = mrev is None
            pool_ready = (pk in ready_keys) or is_mathlib_free
            unv_cones = int(r[11] or 0)
            pool_totals[pk] = pool_totals.get(pk, 0) + unv_cones
            items.append(
                {
                    "repo": str(r[0]),
                    "project_root": str(r[1]),
                    "lakefile_path": str(r[2]),
                    "lean_toolchain": tc,
                    "mathlib_rev": mrev,
                    "batteries_rev": r[5] or None,
                    "manifest_deps_hash": str(r[6] or ""),
                    "head_sha": str(r[7] or ""),
                    "lean_file_count": int(r[8] or 0),
                    "t0_eligible_files": int(r[9] or 0),
                    "unverified_files": int(r[10] or 0),
                    "unverified_unique_cones": unv_cones,
                    "pool_key": pk,
                    "pool_ready": pool_ready,
                    "lane": "lane1_lake" if is_mathlib_free else "lane2_mathlib",
                }
            )

        items.sort(
            key=lambda x: (
                0 if (prefer_warmed_pools and x["pool_ready"]) else 1,
                -pool_totals.get(x["pool_key"], 0),
                -x["unverified_unique_cones"],
                -x["unverified_files"],
                x["repo"],
                x["project_root"],
            )
        )
        eff_shards = max(1, int(shard_count))
        if eff_shards > 1 and shard_index is not None:
            idx = int(shard_index)
            if idx < 0 or idx >= eff_shards:
                return []
            items = assign_queue_shards(items, eff_shards)[idx]
        return items[: max(1, min(int(limit), 5000))]
    finally:
        conn.close()


def _project_rel_path(repo_rel_path: str, project_root: str) -> str:
    norm = repo_rel_path.replace("\\", "/").lstrip("./")
    pr = project_root.replace("\\", "/").strip("/")
    if not pr:
        return norm
    prefix = pr + "/"
    return norm[len(prefix) :] if norm.startswith(prefix) else norm


def verify_lake_project_t0(
    repo_dir: Path,
    *,
    full_name: str,
    project_root: str = "",
    head_sha: str | None = None,
    t0_db_path: Path,
    state_dir: Path | None = None,
    pools_dir: Path | None = None,
    audit_report: dict[str, Any] | None = None,
    require_sandbox: bool = False,
    max_memory_mb: int = 4096,
    timeout_s: float = 300.0,
    fetch_mathlib_cache: bool = True,
    auto_install_toolchains: bool = False,
    lean_num_threads: int | None = None,
    worker_id: str | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Run T0 kernel verification on one Lake project inside `repo_dir` and record per-cone receipts.

    Workflow:
      1. Ensure Milestone 1 transitive T3 audit is available for `repo_dir`.
      2. Short-circuit any `t0_eligible` files whose `cone_sha256` is already `t0_verified` in `t0_db_path`.
      3. Enforce lakefile safety (`lakefile_alert == False`) and pinned toolchain presence (fail-closed).
      4. Optionally seed `.lake` from a pre-warmed Mathlib pool (or run `lake exe cache get`).
      5. Execute `turbo-lean ci-verify` excluding Milestone-1 ineligible files so the clean sub-DAG
         is kernel-checked and Ed25519-signed in one batched pass.
      6. Offline-verify receipt signature (`turbo-lean verify-receipt --require-signature`) and
         enforce strict `{propext, Classical.choice, Quot.sound}` + `per_file_interfaces` membership.
      7. Persist per-cone receipts (`t0_cone_receipts`) and run telemetry (`t0_project_runs`).
    """
    t_start = time.perf_counter()
    started_at = utcnow_iso()
    worker_label = worker_id or f"{socket.gethostname()}:{os.getpid()}"
    root_p = Path(repo_dir).resolve()
    pr_norm = project_root.replace("\\", "/").strip("/")
    proj_dir = (root_p / pr_norm).resolve() if pr_norm else root_p

    report = audit_report or audit_repo_directory(root_p, full_name=full_name, head_sha=head_sha)
    eff_sha = str(head_sha or report.get("head_sha") or "")

    proj_meta = next((p for p in report.get("projects", []) if str(p.get("project_root") or "") == pr_norm), None)
    if proj_meta is None:
        return {
            "ok": False,
            "repo": full_name,
            "project_root": pr_norm,
            "head_sha": eff_sha,
            "status": "t0_build_error",
            "error_summary": f"Lake project root '{pr_norm}' not found in {full_name}",
            "files_eligible": 0,
            "files_cached_cone": 0,
            "files_verified": 0,
            "files_rejected": 0,
            "files_failed": 0,
            "elapsed_sec": round(time.perf_counter() - t_start, 3),
        }

    tc_raw = str(proj_meta.get("lean_toolchain") or "")
    tc_norm = normalize_toolchain_id(tc_raw) if tc_raw else ""
    mrev = proj_meta.get("mathlib_rev") or None
    manifest_hash = str(proj_meta.get("manifest_deps_hash") or "")
    pkey = make_pool_key(tc_norm, mrev)
    lane = "lane2_mathlib" if mrev else "lane1_lake"

    proj_files = [f for f in report.get("files", []) if str(f.get("project_root") or "") == pr_norm]
    eligible_files = [f for f in proj_files if f.get("t0_eligible")]
    ineligible_files = [f for f in proj_files if not f.get("t0_eligible")]

    def _finish(
        status: str,
        *,
        cached_cnt: int = 0,
        verified_cnt: int = 0,
        rejected_cnt: int = 0,
        failed_cnt: int = 0,
        pool_hit: bool = False,
        receipt_blake3: str = "",
        error_summary: str = "",
        receipts_written: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        elapsed_sec = round(time.perf_counter() - t_start, 3)
        run_rec = {
            "repo": full_name,
            "project_root": pr_norm,
            "head_sha": eff_sha,
            "lean_toolchain": tc_norm,
            "mathlib_rev": mrev,
            "lane": lane,
            "status": status,
            "files_eligible": len(eligible_files),
            "files_cached_cone": cached_cnt,
            "files_verified": verified_cnt,
            "files_rejected": rejected_cnt,
            "files_failed": failed_cnt,
            "pool_key": pkey,
            "pool_hit": pool_hit,
            "elapsed_sec": elapsed_sec,
            "worker_id": worker_label,
            "receipt_blake3": receipt_blake3,
            "error_summary": error_summary,
            "started_at_utc": started_at,
            "finished_at_utc": utcnow_iso(),
        }
        if persist:
            init_t0_receipts_db(t0_db_path)
            if receipts_written:
                record_cone_receipts(t0_db_path, receipts_written)
            record_project_run(t0_db_path, run_rec)
        return {"ok": status in ("t0_verified", "t0_cached"), **run_rec}

    # Gate 1: Refuse lakefile shell-exec alerts before ever touching Lean/Lake
    if proj_meta.get("lakefile_alert"):
        return _finish("t0_rejected", rejected_cnt=len(eligible_files), error_summary="lakefile_alert blocked T0 execution")

    if not eligible_files:
        return _finish("t0_cached", cached_cnt=0, error_summary="no t0_eligible files in project")

    # Gate 2: Content-addressed cone cache short-circuit!
    already_verified = get_verified_cone_hashes(t0_db_path, (f["cone_sha256"] for f in eligible_files))
    uncached_eligible = [f for f in eligible_files if f["cone_sha256"] not in already_verified]
    cached_cnt = len(eligible_files) - len(uncached_eligible)
    if not uncached_eligible:
        return _finish("t0_cached", cached_cnt=cached_cnt)

    # Gate 3: Binary, sandbox, and pinned toolchain checks (fail-closed)
    binary = find_turbo_lean_binary()
    if not binary:
        return _finish(
            "t0_build_error",
            cached_cnt=cached_cnt,
            failed_cnt=len(uncached_eligible),
            error_summary="turbo-lean binary not installed",
        )
    tl_ver = _turbo_lean_version(binary)
    bwrap_ok = _has_bwrap()
    if require_sandbox and not bwrap_ok:
        return _finish(
            "t0_rejected",
            cached_cnt=cached_cnt,
            rejected_cnt=len(uncached_eligible),
            error_summary="bwrap sandbox required for untrusted corpus T0 verification",
        )
    if not tc_norm:
        return _finish(
            "t0_toolchain_missing",
            cached_cnt=cached_cnt,
            failed_cnt=len(uncached_eligible),
            error_summary="project missing lean-toolchain",
        )
    installed_tcs = discover_installed_toolchains()
    if tc_norm not in installed_tcs:
        if auto_install_toolchains:
            inst_ok, inst_err = ensure_official_toolchain_installed(tc_norm, timeout_s=min(300.0, timeout_s))
            if not inst_ok:
                return _finish(
                    "t0_toolchain_missing",
                    cached_cnt=cached_cnt,
                    failed_cnt=len(uncached_eligible),
                    error_summary=inst_err,
                )
        elif installed_tcs:
            return _finish(
                "t0_toolchain_missing",
                cached_cnt=cached_cnt,
                failed_cnt=len(uncached_eligible),
                error_summary=f"pinned toolchain '{tc_norm}' not installed on worker (installed: {', '.join(installed_tcs[:6])})",
            )

    # Gate 4: Seed pre-warmed Mathlib pool if available (zero-copy hardlink overlay)
    pool_hit = False
    if mrev and pools_dir is not None:
        from .t0_pools import find_ready_pool_dir, seed_workspace_from_pool

        ready_dir = find_ready_pool_dir(t0_db_path, pools_dir, lean_toolchain=tc_norm, mathlib_rev=mrev)
        if ready_dir is not None:
            seed_workspace_from_pool(ready_dir, proj_dir)
            pool_hit = True
        elif fetch_mathlib_cache:
            # Best-effort official Mathlib CDN prebuilt .olean pull before sandboxed ci-verify
            try:
                subprocess.run(
                    ["lake", "exe", "cache", "get"],
                    cwd=str(proj_dir),
                    env=_build_env(),
                    capture_output=True,
                    text=True,
                    timeout=min(180.0, timeout_s),
                )
            except Exception:
                pass

    # Gate 5: Execute turbo-lean ci-verify on the clean sub-DAG with Ed25519 receipt signing
    eff_state_dir = state_dir or resolve_t0_state_dir()
    seed_hex, cached_pub = ensure_signing_key(eff_state_dir)
    mode = "untrusted" if bwrap_ok else "trusted"
    sandbox_backend = "bwrap" if bwrap_ok else "trusted_host"
    extra_env: dict[str, str] = {"TURBO_LEAN_RECEIPT_SIGNING_KEY": seed_hex}
    if lean_num_threads is not None and int(lean_num_threads) > 0:
        nth = str(int(lean_num_threads))
        extra_env["LEAN_NUM_THREADS"] = nth
        extra_env["LAKE_JOBS"] = nth
    ci_env = _build_env(extra_env)

    # Ensure lean-toolchain exists inside nested project dir when inherited from an ancestor directory
    inherited_tc_created = False
    proj_tc_file = proj_dir / "lean-toolchain"
    if not proj_tc_file.is_file():
        proj_tc_file.write_text(f"{tc_norm}\n", encoding="utf-8")
        inherited_tc_created = True

    with tempfile.TemporaryDirectory(prefix="gigalean_t0_rcpt_") as rtd:
        receipt_path = Path(rtd) / "receipt.json"
        cmd = [
            binary,
            "--no-telemetry",
            "ci-verify",
            "--json",
            "--mode",
            mode,
            "--project-dir",
            str(proj_dir),
            "--max-memory-mb",
            str(max_memory_mb),
            "--receipt",
            str(receipt_path),
        ]
        # Exclude Milestone-1 ineligible files so partial repos verify their clean sub-DAG cleanly
        for inf in ineligible_files:
            rel_in_proj = _project_rel_path(inf["path"], pr_norm)
            cmd.extend(["--exclude", rel_in_proj])

        try:
            ci_proc = subprocess.run(
                cmd,
                cwd=str(proj_dir),
                env=ci_env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            now_iso = utcnow_iso()
            timeout_rows = [
                {
                    "cone_sha256": f["cone_sha256"],
                    "source_sha256": f["source_sha256"],
                    "lean_toolchain": tc_norm,
                    "mathlib_rev": mrev,
                    "manifest_deps_hash": manifest_hash,
                    "status": "t0_timeout",
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "lane": lane,
                    "source_repo": full_name,
                    "source_path": f["path"],
                    "source_head_sha": eff_sha,
                    "elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                    "error_summary": f"ci-verify timed out after {int(timeout_s)}s",
                    "verified_at_utc": now_iso,
                }
                for f in uncached_eligible
            ]
            return _finish(
                "t0_timeout",
                cached_cnt=cached_cnt,
                failed_cnt=len(uncached_eligible),
                pool_hit=pool_hit,
                error_summary=f"ci-verify timed out after {int(timeout_s)}s",
                receipts_written=timeout_rows,
            )
        finally:
            if inherited_tc_created and proj_tc_file.is_file():
                try:
                    proj_tc_file.unlink()
                except OSError:
                    pass

        ci_raw = _parse_json(ci_proc.stdout, ci_proc.stderr)
        ci_ok = bool(ci_raw.get("status") == "ci_verified" or ci_raw.get("ok", ci_proc.returncode == 0)) if ci_raw else (ci_proc.returncode == 0)
        elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        now_iso = utcnow_iso()

        if not ci_ok or not receipt_path.is_file():
            err_msg = str(ci_raw.get("error") or ci_proc.stderr.strip() or ci_proc.stdout.strip() or "ci-verify failed")[:600]
            fail_status = "t0_rejected" if ("sorry" in err_msg.lower() or "axiom" in err_msg.lower() or "forbidden" in err_msg.lower()) else "t0_build_error"
            fail_rows = [
                {
                    "cone_sha256": f["cone_sha256"],
                    "source_sha256": f["source_sha256"],
                    "lean_toolchain": tc_norm,
                    "mathlib_rev": mrev,
                    "manifest_deps_hash": manifest_hash,
                    "status": fail_status,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "lane": lane,
                    "source_repo": full_name,
                    "source_path": f["path"],
                    "source_head_sha": eff_sha,
                    "elapsed_ms": elapsed_ms,
                    "error_summary": err_msg,
                    "verified_at_utc": now_iso,
                }
                for f in uncached_eligible
            ]
            return _finish(
                fail_status,
                cached_cnt=cached_cnt,
                rejected_cnt=len(uncached_eligible) if fail_status == "t0_rejected" else 0,
                failed_cnt=len(uncached_eligible) if fail_status != "t0_rejected" else 0,
                pool_hit=pool_hit,
                error_summary=err_msg,
                receipts_written=fail_rows,
            )

        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        pubkey = str(receipt.get("ed25519_pubkey") or cached_pub or "")
        _cache_pubkey(eff_state_dir, pubkey)
        allowed_ax = list(ci_raw.get("allowed_axioms") or ["propext", "Classical.choice", "Quot.sound"])

        # Gate 6: Offline cryptographic signature & soundness verification
        sig_ok, sig_err = verify_receipt_signature_cli(receipt, expected_pubkey=pubkey)
        if not sig_ok:
            return _finish(
                "t0_rejected",
                cached_cnt=cached_cnt,
                rejected_cnt=len(uncached_eligible),
                pool_hit=pool_hit,
                receipt_blake3=str(receipt.get("receipt_blake3") or ""),
                error_summary=f"offline receipt verification failed: {sig_err}",
            )

        pfi = receipt.get("per_file_interfaces") if isinstance(receipt.get("per_file_interfaces"), dict) else {}
        receipts_out: list[dict[str, Any]] = []
        verified_cnt = 0
        rejected_cnt = 0

        for f in uncached_eligible:
            rel_in_proj = _project_rel_path(f["path"], pr_norm)
            valid, val_errs = validate_receipt_soundness(
                receipt,
                allowed_axioms=allowed_ax,
                expected_file_rel=rel_in_proj,
                verify_signature=False,  # already verified above once for the whole project receipt
            )
            if valid:
                verified_cnt += 1
                receipts_out.append(
                    {
                        "cone_sha256": f["cone_sha256"],
                        "source_sha256": f["source_sha256"],
                        "lean_toolchain": str(receipt.get("lean_toolchain") or tc_norm),
                        "mathlib_rev": mrev,
                        "manifest_deps_hash": manifest_hash,
                        "status": "t0_verified",
                        "interface_hash": str(pfi.get(rel_in_proj) or ""),
                        "kernel_engine": str(receipt.get("kernel_engine") or "standard"),
                        "allowed_axioms": sorted(set(str(a) for a in allowed_ax)),
                        "forbidden_constructs": int(receipt.get("forbidden_constructs_found") or 0),
                        "receipt_blake3": str(receipt.get("receipt_blake3") or ""),
                        "ed25519_pubkey": pubkey,
                        "ed25519_signature": str(receipt.get("ed25519_signature") or ""),
                        "receipt_verified": True,
                        "receipt": receipt,
                        "turbo_lean_version": tl_ver,
                        "sandbox_backend": sandbox_backend,
                        "lane": lane,
                        "source_repo": full_name,
                        "source_path": f["path"],
                        "source_head_sha": eff_sha,
                        "elapsed_ms": elapsed_ms,
                        "error_summary": "",
                        "verified_at_utc": now_iso,
                    }
                )
            else:
                rejected_cnt += 1
                receipts_out.append(
                    {
                        "cone_sha256": f["cone_sha256"],
                        "source_sha256": f["source_sha256"],
                        "lean_toolchain": tc_norm,
                        "mathlib_rev": mrev,
                        "manifest_deps_hash": manifest_hash,
                        "status": "t0_rejected",
                        "receipt_blake3": str(receipt.get("receipt_blake3") or ""),
                        "ed25519_pubkey": pubkey,
                        "turbo_lean_version": tl_ver,
                        "sandbox_backend": sandbox_backend,
                        "lane": lane,
                        "source_repo": full_name,
                        "source_path": f["path"],
                        "source_head_sha": eff_sha,
                        "elapsed_ms": elapsed_ms,
                        "error_summary": "; ".join(val_errs)[:600],
                        "verified_at_utc": now_iso,
                    }
                )

        run_status = "t0_verified" if verified_cnt > 0 else "t0_rejected"
        return _finish(
            run_status,
            cached_cnt=cached_cnt,
            verified_cnt=verified_cnt,
            rejected_cnt=rejected_cnt,
            pool_hit=pool_hit,
            receipt_blake3=str(receipt.get("receipt_blake3") or ""),
            receipts_written=receipts_out,
        )
