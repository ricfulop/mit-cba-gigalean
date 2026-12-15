"""Layer 3: CLM persistent verified-lemma store & upstream retraction cascade bridge."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .common import utcnow_iso


def _shas_match(pinned_sha: str | None, curr_sha: str | None) -> bool:
    """Return True when pinned_sha and curr_sha match (allowing >=7-char prefix match from changes.json)."""
    if not pinned_sha or not curr_sha:
        return False
    p = pinned_sha.strip().lower()
    c = curr_sha.strip().lower()
    if p == c:
        return True
    if min(len(p), len(c)) >= 7 and (p.startswith(c) or c.startswith(p)):
        return True
    return False


class CLMVerifiedStore:
    """Stores Lean-verified RLM syntheses with pinned upstream dependencies and retraction cascades."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS blocks (
                    block_id TEXT PRIMARY KEY,
                    statement TEXT NOT NULL,
                    lean_code TEXT NOT NULL,
                    statement_hash TEXT NOT NULL,
                    verification_tier TEXT NOT NULL DEFAULT 'T0_LEAN4',
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    created_at TEXT NOT NULL,
                    retracted_at TEXT,
                    retraction_reason TEXT
                );
                CREATE TABLE IF NOT EXISTS block_deps (
                    block_id TEXT NOT NULL,
                    dep_repo TEXT NOT NULL,
                    dep_path TEXT NOT NULL,
                    pinned_sha TEXT NOT NULL,
                    is_megatheorem INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (block_id, dep_repo, dep_path)
                );
                CREATE INDEX IF NOT EXISTS idx_deps_repo_path ON block_deps(dep_repo, dep_path);
                CREATE INDEX IF NOT EXISTS idx_blocks_status ON blocks(status);
                """
            )

    def register_block(
        self,
        block_id: str,
        statement: str,
        lean_code: str,
        deps: list[dict[str, Any]],
        *,
        verification_tier: str = "T0_LEAN4",
    ) -> dict[str, Any]:
        """Persist a verified lemma/synthesis block and its exact pinned GigaLean dependencies."""
        stmt_hash = hashlib.sha256(statement.encode("utf-8")).hexdigest()[:16]
        now = utcnow_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO blocks
                (block_id, statement, lean_code, statement_hash, verification_tier, status, created_at, retracted_at, retraction_reason)
                VALUES (?, ?, ?, ?, ?, 'ACTIVE', ?, NULL, NULL)
                """,
                (block_id, statement, lean_code, stmt_hash, verification_tier, now),
            )
            conn.execute("DELETE FROM block_deps WHERE block_id = ?", (block_id,))
            for dep in deps:
                conn.execute(
                    """
                    INSERT INTO block_deps (block_id, dep_repo, dep_path, pinned_sha, is_megatheorem)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        block_id,
                        dep["repo"],
                        dep["path"],
                        dep.get("pinned_sha") or dep.get("head_sha") or "HEAD",
                        1 if dep.get("is_megatheorem") else 0,
                    ),
                )
        return {"block_id": block_id, "statement_hash": stmt_hash, "status": "ACTIVE", "deps": len(deps)}

    def get_block(self, block_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT block_id, statement, lean_code, statement_hash, verification_tier, status, created_at, retracted_at, retraction_reason "
                "FROM blocks WHERE block_id = ?",
                (block_id,),
            ).fetchone()
            if not row:
                return None
            deps = conn.execute(
                "SELECT dep_repo, dep_path, pinned_sha, is_megatheorem FROM block_deps WHERE block_id = ?",
                (block_id,),
            ).fetchall()
        return {
            "block_id": row[0],
            "statement": row[1],
            "lean_code": row[2],
            "statement_hash": row[3],
            "verification_tier": row[4],
            "status": row[5],
            "created_at": row[6],
            "retracted_at": row[7],
            "retraction_reason": row[8],
            "deps": [
                {"repo": d[0], "path": d[1], "pinned_sha": d[2], "is_megatheorem": bool(d[3])}
                for d in deps
            ],
        }

    def get_block_with_receipt(
        self,
        block_id: str,
        *,
        snapshot_id: str | None = None,
        resolve_dep: Any = None,
    ) -> dict[str, Any] | None:
        """Return a read-only block payload with T0 receipt and minimal dependency slice."""
        blk = self.get_block(block_id)
        if not blk:
            return None
        deps = blk.get("deps") or []
        minimal_slice: list[dict[str, Any]] = []
        all_pinned = True
        for dep in deps:
            sha = str(dep.get("pinned_sha") or "")
            pinned_ok = bool(sha and sha != "HEAD" and len(sha) >= 7)
            if not pinned_ok:
                all_pinned = False
            entry: dict[str, Any] = {
                "repo": dep["repo"],
                "path": dep["path"],
                "pinned_sha": sha,
                "is_megatheorem": bool(dep.get("is_megatheorem")),
                "vbm_ref": f"{dep['repo']}:{dep['path']}@{sha}",
                "source_url": f"https://github.com/{dep['repo']}/blob/{sha}/{dep['path']}",
            }
            if callable(resolve_dep):
                extra = resolve_dep(dep["repo"], dep["path"], sha)
                if isinstance(extra, dict):
                    entry.update(extra)
            minimal_slice.append(entry)

        receipt_hash = hashlib.sha256(
            json.dumps(
                {
                    "block_id": blk["block_id"],
                    "statement_hash": blk["statement_hash"],
                    "lean_code_sha256": hashlib.sha256((blk["lean_code"] or "").encode("utf-8")).hexdigest(),
                    "deps": [(d["repo"], d["path"], d["pinned_sha"]) for d in deps],
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()

        return {
            "ok": True,
            **blk,
            "t0_receipt": {
                "block_id": blk["block_id"],
                "receipt_sha256": receipt_hash,
                "statement_hash": blk["statement_hash"],
                "lean_code_sha256": hashlib.sha256((blk["lean_code"] or "").encode("utf-8")).hexdigest(),
                "verification_tier": blk["verification_tier"],
                "status": blk["status"],
                "created_at": blk["created_at"],
                "snapshot_id": snapshot_id,
                "dependency_count": len(deps),
                "all_dependencies_pinned": all_pinned,
            },
            "minimal_dependency_slice": minimal_slice,
        }

    def list_blocks(self, *, status: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT block_id, statement, verification_tier, status, created_at, retraction_reason FROM blocks WHERE status = ? ORDER BY created_at",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT block_id, statement, verification_tier, status, created_at, retraction_reason FROM blocks ORDER BY created_at"
                ).fetchall()
        return [
            {
                "block_id": r[0],
                "statement": r[1],
                "verification_tier": r[2],
                "status": r[3],
                "created_at": r[4],
                "retraction_reason": r[5],
            }
            for r in rows
        ]

    def stats(self) -> dict[str, int]:
        """Return summary counts for active/retracted blocks and pinned dependencies."""
        with self._connect() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0])
            active = int(conn.execute("SELECT COUNT(*) FROM blocks WHERE status = 'ACTIVE'").fetchone()[0])
            retracted = int(conn.execute("SELECT COUNT(*) FROM blocks WHERE status = 'RETRACTED'").fetchone()[0])
            deps = int(conn.execute("SELECT COUNT(*) FROM block_deps").fetchone()[0])
        return {
            "total_blocks": total,
            "active_blocks": active,
            "retracted_blocks": retracted,
            "total_deps": deps,
        }

    def audit_upstream_changes(self, changes: dict[str, Any] | Path | str) -> dict[str, Any]:
        """Find active VBM blocks whose upstream GigaLean dependency SHA changed in `changes.json`."""
        if isinstance(changes, (Path, str)):
            p = Path(changes)
            changes_doc = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        else:
            changes_doc = changes or {}
        changed_repos = {u["repo"]: u for u in changes_doc.get("updated_repos", []) if u.get("repo")}
        if not changed_repos:
            return {"changed_repos": [], "impacted_blocks": []}
        with self._connect() as conn:
            placeholders = ",".join("?" for _ in changed_repos)
            rows = conn.execute(
                f"""
                SELECT DISTINCT b.block_id, d.dep_repo, d.dep_path, d.pinned_sha
                FROM blocks b
                JOIN block_deps d ON b.block_id = d.block_id
                WHERE b.status = 'ACTIVE' AND d.dep_repo IN ({placeholders})
                """,
                list(changed_repos.keys()),
            ).fetchall()
        impacted: list[dict[str, Any]] = []
        for bid, dr, dp, psha in rows:
            entry = changed_repos[dr]
            curr_sha = entry.get("curr_sha")
            # If pinned_sha already matches curr_sha (exact or >=7-char prefix), this block is unaffected.
            if curr_sha is not None and _shas_match(psha, str(curr_sha)):
                continue
            changed_paths = entry.get("changed_paths")
            if changed_paths is not None and dp not in set(changed_paths):
                continue
            impacted.append(
                {
                    "block_id": bid,
                    "dep_repo": dr,
                    "dep_path": dp,
                    "old_pinned_sha": psha,
                    "curr_sha": curr_sha,
                }
            )
        return {"changed_repos": sorted(changed_repos), "impacted_blocks": impacted}

    def retract_from_changes(
        self,
        changes: dict[str, Any] | Path | str,
        *,
        reason: str = "Upstream SHA changed in api/changes.json",
    ) -> dict[str, Any]:
        """Detect impacted blocks from `changes.json` and execute atomic cascade retraction."""
        t0 = time.perf_counter()
        audit = self.audit_upstream_changes(changes)
        t_detect = time.perf_counter()
        impacted_ids = sorted({b["block_id"] for b in audit.get("impacted_blocks", [])})
        seeds = sorted({(b["dep_repo"], b["dep_path"]) for b in audit.get("impacted_blocks", [])})
        ret = self.retract_affected([], reason=reason, seed_block_ids=impacted_ids)
        t_end = time.perf_counter()
        return {
            "audit": audit,
            "seed_targets": [list(s) for s in seeds],
            "retraction": ret,
            "detect_ms": round((t_detect - t0) * 1000.0, 4),
            "retract_ms": round((t_end - t_detect) * 1000.0, 4),
            "total_ms": round((t_end - t0) * 1000.0, 4),
        }

    def retract_affected(
        self,
        seed_targets: list[tuple[str, str]],
        reason: str,
        *,
        seed_block_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Retract blocks matching `seed_targets` or exact `seed_block_ids` and cascade over vbm/clm dependencies."""
        seed_ids = sorted({b for b in (seed_block_ids or []) if b})
        if not seed_targets and not seed_ids:
            return {"retracted_blocks": [], "retracted_count": 0, "cascade_hops": 0, "surviving_poisoned": 0}

        now = utcnow_iso()
        retracted: list[str] = []
        hops = 0

        with self._connect() as conn:
            initial_retracted: list[str] = []
            for start in range(0, len(seed_ids), 500):
                chunk = seed_ids[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT block_id FROM blocks WHERE status = 'ACTIVE' AND block_id IN ({placeholders})",
                    chunk,
                ).fetchall()
                for (bid,) in rows:
                    if bid not in initial_retracted:
                        initial_retracted.append(bid)
            if initial_retracted:
                hops += 1
                for bid in initial_retracted:
                    conn.execute(
                        "UPDATE blocks SET status = 'RETRACTED', retracted_at = ?, retraction_reason = ? WHERE block_id = ?",
                        (now, reason, bid),
                    )
                    retracted.append(bid)

            frontier: list[tuple[str, str]] = list(seed_targets) + [
                (ns, bid) for bid in initial_retracted for ns in ("vbm", "clm")
            ]

            while frontier:
                newly_retracted: list[str] = []
                for dep_repo, dep_path in frontier:
                    rows = conn.execute(
                        """
                        SELECT DISTINCT b.block_id
                        FROM blocks b
                        JOIN block_deps d ON b.block_id = d.block_id
                        WHERE b.status = 'ACTIVE' AND d.dep_repo = ? AND d.dep_path = ?
                        """,
                        (dep_repo, dep_path),
                    ).fetchall()
                    for (bid,) in rows:
                        if bid not in retracted and bid not in newly_retracted:
                            newly_retracted.append(bid)
                if not newly_retracted:
                    break
                hops += 1
                for bid in newly_retracted:
                    conn.execute(
                        "UPDATE blocks SET status = 'RETRACTED', retracted_at = ?, retraction_reason = ? WHERE block_id = ?",
                        (now, reason, bid),
                    )
                    retracted.append(bid)
                frontier = [(ns, bid) for bid in newly_retracted for ns in ("vbm", "clm")]

            # Safety verification: confirm zero ACTIVE blocks still depend on retracted seeds or retracted VBM blocks.
            surviving = 0
            for dep_repo, dep_path in seed_targets + [(ns, b) for b in retracted for ns in ("vbm", "clm")]:
                cnt = conn.execute(
                    """
                    SELECT COUNT(*) FROM blocks b
                    JOIN block_deps d ON b.block_id = d.block_id
                    WHERE b.status = 'ACTIVE' AND d.dep_repo = ? AND d.dep_path = ?
                    """,
                    (dep_repo, dep_path),
                ).fetchone()[0]
                surviving += int(cnt)
            conn.commit()

        return {
            "retracted_blocks": sorted(retracted),
            "retracted_count": len(retracted),
            "cascade_hops": hops,
            "surviving_poisoned": surviving,
        }


# Canonical paper alias (Verified Block Model)
VBMVerifiedStore = CLMVerifiedStore
