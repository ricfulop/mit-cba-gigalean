"""Layer 3: CLM persistent verified-lemma store & upstream retraction cascade bridge."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from .common import utcnow_iso

DEFAULT_LEAN_TOOLCHAIN = "leanprover/lean4:v4.37.1"
HOSTED_AUTHORITY_POLICY: dict[str, Any] = {
    "hosted_registry_role": "convenience_cache",
    "authoritative": False,
    "recheck_recommended": True,
    "recommended_workflow": (
        "Treat the hosted GigaLean VBM block registry as a convenience cache: keep authoritative "
        "proof state in a local VBM store or version-controlled repository pinned to your exact "
        "lean-toolchain, and recheck final proofs locally."
    ),
}


def normalize_toolchain(toolchain: str | None) -> str:
    """Normalize Lean toolchain strings like `v4.37.1`, `4.37.1`, or `leanprover/lean4:v4.37.1`."""
    raw = (toolchain or "").strip()
    if not raw:
        return DEFAULT_LEAN_TOOLCHAIN
    if "--" in raw and "---" in raw:
        # Elan directory name format: leanprover--lean4---v4.37.1
        org_repo, tag = raw.split("---", 1)
        return f"{org_repo.replace('--', '/')}:{tag}"
    if "/" not in raw and ":" not in raw:
        tag = raw if raw.startswith("v") else f"v{raw}"
        return f"leanprover/lean4:{tag}"
    return raw


def _toolchains_match(a: str | None, b: str | None) -> bool:
    return normalize_toolchain(a).lower() == normalize_toolchain(b).lower()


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


_LEAN_RESERVED_TOKENS: frozenset[str] = frozenset(
    {
        "Prop",
        "Type",
        "Sort",
        "Nat",
        "Int",
        "Rat",
        "Real",
        "Complex",
        "Bool",
        "String",
        "Char",
        "List",
        "Array",
        "Set",
        "Finset",
        "Multiset",
        "Option",
        "Fin",
        "Eq",
        "And",
        "Or",
        "Not",
        "True",
        "False",
        "Iff",
        "Exists",
        "Prod",
        "Sum",
        "Unit",
        "Empty",
        "Sigma",
        "Subtype",
        "BitVec",
        "ZMod",
        "ENat",
        "ENNReal",
        "NNReal",
        "forall",
        "exists",
        "fun",
        "let",
        "in",
        "if",
        "then",
        "else",
        "match",
        "with",
        "where",
        "by",
        "sorry",
        "admit",
        "have",
        "show",
        "from",
        "do",
        "return",
        "deriving",
        "structure",
        "class",
        "inductive",
        "theorem",
        "lemma",
        "def",
        "abbrev",
        "axiom",
        "opaque",
        "instance",
        "private",
        "protected",
        "noncomputable",
        "partial",
        "unsafe",
        "scoped",
        "local",
        "attribute",
        "open",
        "namespace",
        "section",
        "end",
        "import",
        "variable",
        "universe",
    }
)

_DECL_PREFIX_RE = re.compile(
    r"^(?:@\[[^\]]*\]\s*)*"
    r"(?:(?:private|protected|noncomputable|partial|unsafe|scoped|local)\s+)*"
    r"(?:theorem|lemma|def|abbrev|axiom|opaque|instance)\b"
    r"(?:\s+[A-Za-z_][A-Za-z0-9_.']*)?"
    r"(?:\.\{[^}]*\})?",
    re.DOTALL,
)
_BINDER_GROUP_RE = re.compile(r"[\(\{\[⦃]\s*([A-Za-z_][A-Za-z0-9_'\s]*?)\s*:")
_QUANT_BINDER_RE = re.compile(r"(?:∀|∃|λ|\bforall\b|\bexists\b|\bfun\b)\s*([A-Za-z_][A-Za-z0-9_'\s]*?)(?:\s*:|\s*,|\s*=>)")
_IDENT_RE = re.compile(r"(?<![A-Za-z0-9_.'])([A-Za-z_][A-Za-z0-9_']*)(?![A-Za-z0-9_'])")


def _strip_lean_comments(text: str) -> str:
    # Remove nested /- ... -/ block comments and -- line comments.
    out: list[str] = []
    i = 0
    n = len(text)
    depth = 0
    while i < n:
        if depth == 0 and text[i : i + 2] == "--":
            nl = text.find("\n", i + 2)
            if nl == -1:
                break
            out.append("\n")
            i = nl + 1
            continue
        if text[i : i + 2] == "/-":
            depth += 1
            i += 2
            continue
        if depth > 0 and text[i : i + 2] == "-/":
            depth -= 1
            i += 2
            continue
        if depth == 0:
            out.append(text[i])
        i += 1
    return "".join(out)


def _split_statement_header(lean_code: str) -> str:
    """Strip comments, leading imports/attributes/decl name, and trailing proof body (`:= ...`)."""
    cleaned = _strip_lean_comments(lean_code or "").strip()
    lines = [
        ln
        for ln in cleaned.splitlines()
        if not re.match(r"^\s*(?:import|open|set_option|universe|variable|namespace|section|end)\b", ln)
    ]
    body = "\n".join(lines).strip()
    if not body:
        return ""
    body = _DECL_PREFIX_RE.sub("", body, count=1).strip()

    # Cut at first top-level `:=` outside parens/brackets/braces.
    depth = 0
    cut = len(body)
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch in "([{⦃":
            depth += 1
        elif ch in ")]}⦄":
            depth = max(0, depth - 1)
        elif depth == 0 and body[i : i + 2] == ":=":
            cut = i
            break
        i += 1
    return body[:cut].strip()


def anonymize_lean_statement(lean_code: str) -> str:
    """Return a name-invariant canonical statement form with bound variables alpha-normalized to `_v0, _v1, ...`."""
    header = _split_statement_header(lean_code)
    if not header:
        return ""

    # Collect bound variable names in order of appearance from explicit binders and quantifiers.
    bound_map: dict[str, str] = {}

    def _register_vars(raw_names: str) -> None:
        for tok in raw_names.split():
            if (
                tok
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_']*", tok)
                and tok not in _LEAN_RESERVED_TOKENS
                and not tok[0].isupper()
                and tok not in bound_map
            ):
                bound_map[tok] = f"_v{len(bound_map)}"

    for m in _BINDER_GROUP_RE.finditer(header):
        _register_vars(m.group(1))
    for m in _QUANT_BINDER_RE.finditer(header):
        _register_vars(m.group(1))

    if bound_map:
        header = _IDENT_RE.sub(lambda m: bound_map.get(m.group(1), m.group(1)), header)

    # Normalize Unicode/ASCII synonyms and collapse whitespace for deterministic structural comparison.
    header = header.replace("∀", "forall").replace("∃", "exists").replace("→", "->").replace("↔", "<->")
    header = header.replace("≤", "<=").replace("≥", ">=").replace("≠", "!=").replace("∧", "/\\").replace("∨", "\\/")
    header = " ".join(header.split())
    return header


def extract_structural_signature(lean_code: str) -> str:
    """Extract deterministic name-invariant structural signature for cross-problem VBM block retrieval."""
    return anonymize_lean_statement(lean_code)


def structural_signature_hash(lean_code: str) -> str:
    """Short SHA-256 fingerprint of a statement's structural signature."""
    sig = extract_structural_signature(lean_code)
    return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:16] if sig else ""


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
                    retraction_reason TEXT,
                    lean_toolchain TEXT NOT NULL DEFAULT 'leanprover/lean4:v4.37.1',
                    lean_commit TEXT NOT NULL DEFAULT '',
                    spec_audit_json TEXT,
                    domain TEXT NOT NULL DEFAULT '',
                    structural_signature TEXT NOT NULL DEFAULT ''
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
            # Non-breaking migration for existing production SQLite DBs created before toolchain pinning.
            existing_cols = {
                str(r[1]) for r in conn.execute("PRAGMA table_info(blocks)").fetchall()
            }
            if "lean_toolchain" not in existing_cols:
                conn.execute(
                    f"ALTER TABLE blocks ADD COLUMN lean_toolchain TEXT NOT NULL DEFAULT '{DEFAULT_LEAN_TOOLCHAIN}'"
                )
            if "lean_commit" not in existing_cols:
                conn.execute("ALTER TABLE blocks ADD COLUMN lean_commit TEXT NOT NULL DEFAULT ''")
            if "spec_audit_json" not in existing_cols:
                conn.execute("ALTER TABLE blocks ADD COLUMN spec_audit_json TEXT")
            if "domain" not in existing_cols:
                conn.execute("ALTER TABLE blocks ADD COLUMN domain TEXT NOT NULL DEFAULT ''")
            if "structural_signature" not in existing_cols:
                conn.execute("ALTER TABLE blocks ADD COLUMN structural_signature TEXT NOT NULL DEFAULT ''")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_blocks_toolchain ON blocks(lean_toolchain, status)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_blocks_domain ON blocks(status, domain)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_blocks_struct_sig ON blocks(structural_signature)"
            )

    def register_block(
        self,
        block_id: str,
        statement: str,
        lean_code: str,
        deps: list[dict[str, Any]],
        *,
        verification_tier: str = "T0_LEAN4",
        lean_toolchain: str = DEFAULT_LEAN_TOOLCHAIN,
        lean_commit: str = "",
        spec_audit: dict[str, Any] | None = None,
        domain: str = "",
    ) -> dict[str, Any]:
        """Persist a verified lemma/synthesis block with pinned deps, toolchain, domain, and structural signature."""
        stmt_hash = hashlib.sha256(statement.encode("utf-8")).hexdigest()[:16]
        norm_tc = normalize_toolchain(lean_toolchain)
        spec_json = json.dumps(spec_audit, ensure_ascii=False, sort_keys=True) if isinstance(spec_audit, dict) else None
        norm_domain = str(domain or "").strip()
        struct_sig = extract_structural_signature(lean_code)
        now = utcnow_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO blocks
                (block_id, statement, lean_code, statement_hash, verification_tier, status,
                 created_at, retracted_at, retraction_reason, lean_toolchain, lean_commit,
                 spec_audit_json, domain, structural_signature)
                VALUES (?, ?, ?, ?, ?, 'ACTIVE', ?, NULL, NULL, ?, ?, ?, ?, ?)
                """,
                (
                    block_id,
                    statement,
                    lean_code,
                    stmt_hash,
                    verification_tier,
                    now,
                    norm_tc,
                    str(lean_commit or "").strip(),
                    spec_json,
                    norm_domain,
                    struct_sig,
                ),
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
        return {
            "block_id": block_id,
            "statement_hash": stmt_hash,
            "status": "ACTIVE",
            "deps": len(deps),
            "domain": norm_domain,
            "structural_signature": struct_sig,
            "lean_toolchain": norm_tc,
            "lean_commit": str(lean_commit or "").strip(),
            "authority_policy": HOSTED_AUTHORITY_POLICY,
        }

    def get_block(self, block_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT block_id, statement, lean_code, statement_hash, verification_tier, status, "
                "created_at, retracted_at, retraction_reason, lean_toolchain, lean_commit, spec_audit_json, "
                "domain, structural_signature "
                "FROM blocks WHERE block_id = ?",
                (block_id,),
            ).fetchone()
            if not row:
                return None
            deps = conn.execute(
                "SELECT dep_repo, dep_path, pinned_sha, is_megatheorem FROM block_deps WHERE block_id = ?",
                (block_id,),
            ).fetchall()
        spec_audit = None
        if row[11]:
            try:
                spec_audit = json.loads(row[11])
            except json.JSONDecodeError:
                spec_audit = None
        struct_sig = str(row[13] or "") or extract_structural_signature(str(row[2] or ""))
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
            "lean_toolchain": normalize_toolchain(row[9]),
            "lean_commit": str(row[10] or ""),
            "spec_audit": spec_audit,
            "domain": str(row[12] or ""),
            "structural_signature": struct_sig,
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
        """Return a read-only block payload with T0 receipt, toolchain pin, and local-recheck policy."""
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

        lean_code_sha = hashlib.sha256((blk["lean_code"] or "").encode("utf-8")).hexdigest()
        receipt_hash = hashlib.sha256(
            json.dumps(
                {
                    "block_id": blk["block_id"],
                    "statement_hash": blk["statement_hash"],
                    "lean_code_sha256": lean_code_sha,
                    "lean_toolchain": blk["lean_toolchain"],
                    "lean_commit": blk["lean_commit"],
                    "deps": [(d["repo"], d["path"], d["pinned_sha"]) for d in deps],
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()

        return {
            "ok": True,
            **blk,
            "authority_policy": HOSTED_AUTHORITY_POLICY,
            "t0_receipt": {
                "block_id": blk["block_id"],
                "receipt_sha256": receipt_hash,
                "statement_hash": blk["statement_hash"],
                "lean_code_sha256": lean_code_sha,
                "lean_toolchain": blk["lean_toolchain"],
                "lean_commit": blk["lean_commit"],
                "toolchain_pinned": bool(blk["lean_toolchain"]),
                "verification_tier": blk["verification_tier"],
                "status": blk["status"],
                "created_at": blk["created_at"],
                "snapshot_id": snapshot_id,
                "dependency_count": len(deps),
                "all_dependencies_pinned": all_pinned,
            },
            "minimal_dependency_slice": minimal_slice,
        }

    def list_blocks(
        self,
        *,
        status: str | None = None,
        lean_toolchain: str | None = None,
        domain: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if lean_toolchain:
            clauses.append("lean_toolchain = ?")
            params.append(normalize_toolchain(lean_toolchain))
        if domain:
            clauses.append("domain = ?")
            params.append(str(domain).strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT block_id, statement, lean_code, verification_tier, status, created_at, "
                f"retraction_reason, lean_toolchain, lean_commit, domain, structural_signature "
                f"FROM blocks {where} ORDER BY created_at",
                params,
            ).fetchall()
        return [
            {
                "block_id": r[0],
                "statement": r[1],
                "verification_tier": r[3],
                "status": r[4],
                "created_at": r[5],
                "retraction_reason": r[6],
                "lean_toolchain": normalize_toolchain(r[7]),
                "lean_commit": str(r[8] or ""),
                "domain": str(r[9] or ""),
                "structural_signature": str(r[10] or "") or extract_structural_signature(str(r[2] or "")),
            }
            for r in rows
        ]

    def search_blocks(
        self,
        *,
        query: str | None = None,
        domain: str | None = None,
        status: str | None = None,
        lean_toolchain: str | None = None,
        structural_query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List or search VBM blocks by keyword, domain, status, toolchain, or name-invariant structural signature."""
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(str(status).strip().upper())
        if domain:
            clauses.append("domain = ?")
            params.append(str(domain).strip())
        if lean_toolchain:
            clauses.append("lean_toolchain = ?")
            params.append(normalize_toolchain(lean_toolchain))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT block_id, statement, lean_code, statement_hash, verification_tier, status, "
                f"created_at, retracted_at, retraction_reason, lean_toolchain, lean_commit, domain, structural_signature "
                f"FROM blocks {where} ORDER BY created_at DESC",
                params,
            ).fetchall()
            dep_counts = {
                str(r[0]): int(r[1])
                for r in conn.execute("SELECT block_id, COUNT(*) FROM block_deps GROUP BY block_id").fetchall()
            }

        norm_sq = extract_structural_signature(structural_query) if structural_query and structural_query.strip() else ""
        q_tokens = [tok.lower() for tok in re.findall(r"[A-Za-z0-9_.:/-]+", query or "") if tok]

        matched: list[tuple[int, dict[str, Any]]] = []
        for r in rows:
            bid = str(r[0])
            stmt = str(r[1] or "")
            code = str(r[2] or "")
            dom = str(r[11] or "")
            sig = str(r[12] or "") or extract_structural_signature(code)

            rank = 0
            if norm_sq:
                if sig == norm_sq:
                    rank = 2
                elif norm_sq in sig or sig in norm_sq:
                    rank = 1
                else:
                    continue
            if q_tokens:
                hay = f"{bid}\n{stmt}\n{code}\n{dom}\n{sig}".lower()
                if not all(tok in hay for tok in q_tokens):
                    continue

            matched.append(
                (
                    rank,
                    {
                        "block_id": bid,
                        "statement": stmt,
                        "statement_hash": str(r[3] or ""),
                        "verification_tier": str(r[4] or ""),
                        "status": str(r[5] or ""),
                        "created_at": str(r[6] or ""),
                        "retracted_at": r[7],
                        "retraction_reason": r[8],
                        "lean_toolchain": normalize_toolchain(r[9]),
                        "lean_commit": str(r[10] or ""),
                        "domain": dom,
                        "structural_signature": sig,
                        "structural_match": ("exact" if rank == 2 else "partial") if norm_sq else None,
                        "dep_count": dep_counts.get(bid, 0),
                    },
                )
            )

        if norm_sq:
            matched.sort(key=lambda pair: (-pair[0], pair[1]["created_at"]), reverse=False)
            # Keep exact matches first, then newest first within the same rank.
            matched.sort(key=lambda pair: pair[0], reverse=True)

        eff_limit = max(1, min(100, int(limit)))
        eff_offset = max(0, int(offset))
        total = len(matched)
        page = [item for _, item in matched[eff_offset : eff_offset + eff_limit]]
        return {
            "ok": True,
            "total": total,
            "count": len(page),
            "limit": eff_limit,
            "offset": eff_offset,
            "structural_query_normalized": norm_sq or None,
            "blocks": page,
            "authority_policy": dict(HOSTED_AUTHORITY_POLICY),
        }

    def stats(self) -> dict[str, Any]:
        """Return summary counts for active/retracted blocks, toolchains, and pinned dependencies."""
        with self._connect() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0])
            active = int(conn.execute("SELECT COUNT(*) FROM blocks WHERE status = 'ACTIVE'").fetchone()[0])
            retracted = int(conn.execute("SELECT COUNT(*) FROM blocks WHERE status = 'RETRACTED'").fetchone()[0])
            deps = int(conn.execute("SELECT COUNT(*) FROM block_deps").fetchone()[0])
            tc_rows = conn.execute(
                "SELECT lean_toolchain, COUNT(*) FROM blocks WHERE status = 'ACTIVE' GROUP BY lean_toolchain"
            ).fetchall()
        return {
            "total_blocks": total,
            "active_blocks": active,
            "retracted_blocks": retracted,
            "total_deps": deps,
            "active_by_toolchain": {normalize_toolchain(r[0]): int(r[1]) for r in tc_rows},
            "authority_policy": dict(HOSTED_AUTHORITY_POLICY),
        }

    def audit_toolchain_drift(self, target_toolchain: str = DEFAULT_LEAN_TOOLCHAIN) -> dict[str, Any]:
        """Treat a Lean toolchain move as an upstream change and find all stale ACTIVE blocks."""
        norm_target = normalize_toolchain(target_toolchain)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT block_id, statement, lean_toolchain, lean_commit FROM blocks WHERE status = 'ACTIVE' ORDER BY created_at"
            ).fetchall()
        drifted: list[dict[str, Any]] = []
        matching = 0
        for bid, stmt, tc, commit in rows:
            blk_tc = normalize_toolchain(tc)
            if _toolchains_match(blk_tc, norm_target):
                matching += 1
            else:
                drifted.append(
                    {
                        "block_id": bid,
                        "statement": stmt,
                        "block_toolchain": blk_tc,
                        "block_lean_commit": str(commit or ""),
                        "target_toolchain": norm_target,
                        "reason": f"toolchain_change:{blk_tc}->{norm_target}",
                    }
                )
        return {
            "target_toolchain": norm_target,
            "matching_active_blocks": matching,
            "drifted_count": len(drifted),
            "drifted_blocks": drifted,
        }

    def retract_on_toolchain_change(
        self,
        target_toolchain: str,
        *,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Cascade-retract all ACTIVE blocks pinned to a different Lean toolchain and their dependents."""
        t0 = time.perf_counter()
        audit = self.audit_toolchain_drift(target_toolchain)
        norm_target = audit["target_toolchain"]
        seed_ids = sorted({b["block_id"] for b in audit["drifted_blocks"]})
        ret_reason = reason or f"Upstream Lean toolchain changed to {norm_target}"
        ret = self.retract_affected([], reason=ret_reason, seed_block_ids=seed_ids)
        return {
            "target_toolchain": norm_target,
            "audit": audit,
            "retraction": ret,
            "total_ms": round((time.perf_counter() - t0) * 1000.0, 4),
        }

    def export_local_bundle(
        self,
        *,
        block_ids: list[str] | None = None,
        include_retracted: bool = False,
        target_toolchain: str | None = None,
    ) -> dict[str, Any]:
        """Export a portable, version-controllable local-first Lean 4 bundle for offline recheck."""
        with self._connect() as conn:
            if block_ids:
                placeholders = ",".join("?" for _ in block_ids)
                rows = conn.execute(
                    f"SELECT block_id FROM blocks WHERE block_id IN ({placeholders}) ORDER BY created_at",
                    list(block_ids),
                ).fetchall()
            elif include_retracted:
                rows = conn.execute("SELECT block_id FROM blocks ORDER BY created_at").fetchall()
            else:
                rows = conn.execute(
                    "SELECT block_id FROM blocks WHERE status = 'ACTIVE' ORDER BY created_at"
                ).fetchall()

        exported_blocks: list[dict[str, Any]] = []
        toolchains_seen: list[str] = []
        files: dict[str, str] = {}
        file_sha256s: dict[str, str] = {}

        for idx, (bid,) in enumerate(rows, 1):
            blk = self.get_block_with_receipt(str(bid))
            if not blk:
                continue
            tc = blk["lean_toolchain"]
            if target_toolchain and not _toolchains_match(tc, target_toolchain):
                continue
            if tc not in toolchains_seen:
                toolchains_seen.append(tc)
            safe_mod = re.sub(r"[^A-Za-z0-9_]", "_", str(bid)).strip("_") or f"Block_{idx}"
            if not safe_mod[0].isalpha():
                safe_mod = f"B_{safe_mod}"
            rel_path = f"Blocks/{safe_mod}.lean"
            lean_body = (
                f"-- Exported from GigaLean hosted VBM registry (convenience copy; recheck locally)\n"
                f"-- block_id: {bid}\n"
                f"-- lean_toolchain: {tc}\n"
                f"-- statement_hash: {blk['statement_hash']}\n\n"
                f"{(blk['lean_code'] or '').rstrip()}\n"
            )
            files[rel_path] = lean_body
            file_sha256s[rel_path] = hashlib.sha256(lean_body.encode("utf-8")).hexdigest()
            exported_blocks.append(
                {
                    "block_id": bid,
                    "module_file": rel_path,
                    "file_sha256": file_sha256s[rel_path],
                    "statement": blk["statement"],
                    "statement_hash": blk["statement_hash"],
                    "lean_toolchain": tc,
                    "lean_commit": blk["lean_commit"],
                    "status": blk["status"],
                    "verification_tier": blk["verification_tier"],
                    "t0_receipt": blk["t0_receipt"],
                    "deps": blk["deps"],
                }
            )

        bundle_toolchain = normalize_toolchain(
            target_toolchain or (toolchains_seen[0] if toolchains_seen else DEFAULT_LEAN_TOOLCHAIN)
        )
        files["lean-toolchain"] = f"{bundle_toolchain}\n"
        files["lakefile.toml"] = (
            'name = "vbm_local_authority"\n'
            'defaultTargets = ["Blocks"]\n\n'
            "[[lean_lib]]\n"
            'name = "Blocks"\n'
        )
        files["turbo-lean.toml"] = (
            "[axioms]\n"
            'allow = ["propext", "Classical.choice", "Quot.sound"]\n\n'
            "[unsafe]\n"
            "allow = []\n"
        )
        files["recheck_local.sh"] = (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            "echo \"Rechecking local VBM proof bundle against $(cat lean-toolchain)...\"\n"
            "if command -v turbo-lean >/dev/null 2>&1; then\n"
            "  turbo-lean --no-telemetry ci-verify --mode trusted --project-dir .\n"
            "else\n"
            "  lake build\n"
            "fi\n"
        )
        for k in ("lean-toolchain", "lakefile.toml", "turbo-lean.toml", "recheck_local.sh"):
            file_sha256s[k] = hashlib.sha256(files[k].encode("utf-8")).hexdigest()

        manifest = {
            "format_version": "vbm-local-bundle-v1",
            "exported_at_utc": utcnow_iso(),
            "lean_toolchain": bundle_toolchain,
            "toolchains_present": toolchains_seen,
            "mixed_toolchains": len(toolchains_seen) > 1,
            "block_count": len(exported_blocks),
            "authority_policy": HOSTED_AUTHORITY_POLICY,
            "blocks": exported_blocks,
            "file_sha256s": file_sha256s,
        }
        manifest_text = json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        files["vbm_manifest.json"] = manifest_text
        bundle_sha256 = hashlib.sha256(manifest_text.encode("utf-8")).hexdigest()

        return {
            "ok": True,
            "bundle_sha256": bundle_sha256,
            "manifest": manifest,
            "files": files,
        }

    def audit_upstream_changes(self, changes: dict[str, Any] | Path | str) -> dict[str, Any]:
        """Find active VBM blocks whose upstream GigaLean dependency SHA or Lean toolchain changed."""
        if isinstance(changes, (Path, str)):
            p = Path(changes)
            changes_doc = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        else:
            changes_doc = changes or {}
        changed_repos = {u["repo"]: u for u in changes_doc.get("updated_repos", []) if u.get("repo")}
        impacted: list[dict[str, Any]] = []
        if changed_repos:
            with self._connect() as conn:
                placeholders = ",".join("?" for _ in changed_repos)
                rows = conn.execute(
                    f"""
                    SELECT DISTINCT b.block_id, d.dep_repo, d.dep_path, d.pinned_sha, b.lean_toolchain
                    FROM blocks b
                    JOIN block_deps d ON b.block_id = d.block_id
                    WHERE b.status = 'ACTIVE' AND d.dep_repo IN ({placeholders})
                    """,
                    list(changed_repos.keys()),
                ).fetchall()
            for bid, dr, dp, psha, blk_tc in rows:
                entry = changed_repos[dr]
                curr_sha = entry.get("curr_sha")
                prev_tc = entry.get("prev_toolchain")
                curr_tc = entry.get("curr_toolchain") or entry.get("lean_toolchain")
                tc_changed = bool(
                    (prev_tc and curr_tc and not _toolchains_match(str(prev_tc), str(curr_tc)))
                    or (curr_tc and blk_tc and not _toolchains_match(str(blk_tc), str(curr_tc)))
                )
                # If neither SHA nor toolchain changed, this block is unaffected.
                sha_unchanged = curr_sha is not None and _shas_match(psha, str(curr_sha))
                if sha_unchanged and not tc_changed:
                    continue
                changed_paths = entry.get("changed_paths")
                if not tc_changed and changed_paths is not None and dp not in set(changed_paths):
                    continue
                impacted.append(
                    {
                        "block_id": bid,
                        "dep_repo": dr,
                        "dep_path": dp,
                        "old_pinned_sha": psha,
                        "curr_sha": curr_sha,
                        "toolchain_changed": tc_changed,
                        "block_toolchain": normalize_toolchain(blk_tc),
                        "curr_toolchain": normalize_toolchain(str(curr_tc)) if curr_tc else None,
                    }
                )

        # Also check top-level target_lean_toolchain move (toolchain change = upstream change).
        target_tc = changes_doc.get("target_lean_toolchain") or changes_doc.get("lean_toolchain")
        toolchain_drift: list[dict[str, Any]] = []
        if target_tc:
            drift_res = self.audit_toolchain_drift(str(target_tc))
            toolchain_drift = drift_res["drifted_blocks"]
            seen_ids = {b["block_id"] for b in impacted}
            for db in toolchain_drift:
                if db["block_id"] not in seen_ids:
                    impacted.append(
                        {
                            "block_id": db["block_id"],
                            "dep_repo": "leanprover/lean4",
                            "dep_path": "lean-toolchain",
                            "old_pinned_sha": db["block_toolchain"],
                            "curr_sha": db["target_toolchain"],
                            "toolchain_changed": True,
                            "block_toolchain": db["block_toolchain"],
                            "curr_toolchain": db["target_toolchain"],
                        }
                    )

        return {
            "changed_repos": sorted(changed_repos),
            "impacted_blocks": impacted,
            "toolchain_drift": toolchain_drift,
        }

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
