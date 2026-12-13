"""Syntax-level Lean 4 declaration & type-signature index + query engine.

Supports all Loogle query syntax across GigaLean's cross-repository declaration shards
(`index/decls/*.jsonl.gz` -> SQLite FTS5 `decls_fts`) AND optional live pass-through to
`https://loogle.lean-lang.org/json` for compiled Mathlib4 `.olean` type unification:

  - `"substr"`                         : case-insensitive substring match on declaration name
  - `Constant.Name`                    : constant/identifier appearing in type signature or name
  - `|- <pattern>` or `⊢ <pattern>`    : match theorem/lemma conclusion (final return type)
  - `(?a -> ?b) -> List ?a -> List ?b` : structural type pattern with `_` and `?x` wildcards
  - Comma-separated filters            : conjunction of all clauses (e.g. `List.map, "len", |- _ = _`)
"""

from __future__ import annotations

import concurrent.futures
import gzip
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .classifier import REVIEWED_DOMAINS, contextual_domain
from .common import github_blob_url, read_json, repo_slug, utcnow_iso
from .decl_identity import DeclKey, module_info
from .lean_source import DECL_START, SCOPE_COMMAND, LeanScopes

LOOGLE_UPSTREAM_URL = "https://loogle.lean-lang.org/json"

_ATTR_LINE_RE = re.compile(r"^\s*@\[([^\]]+)\]")
_IDENT_RE = re.compile(r"[^\W\d][\w']*(?:\.[\w']+)*")

_ASCII_TO_UNICODE_OPS: tuple[tuple[str, str], ...] = (
    ("<->", "↔"),
    ("->", "→"),
    ("<-", "←"),
    ("<=", "≤"),
    (">=", "≥"),
    ("!=", "≠"),
    ("/\\", "∧"),
    ("\\/", "∨"),
)

_OP_TOKEN_MAP: dict[str, str] = {
    "=": "opeq",
    "≠": "opne",
    "≤": "ople",
    "≥": "opge",
    "<": "oplt",
    ">": "opgt",
    "→": "oparrow",
    "↔": "opiff",
    "∧": "opand",
    "∨": "opor",
    "∀": "opforall",
    "∃": "opexists",
    "+": "opadd",
    "-": "opsub",
    "*": "opmul",
    "/": "opdiv",
    "^": "oppow",
    "∈": "opmem",
    "⊆": "opsubset",
    "∪": "opunion",
    "∩": "opinter",
    "∑": "opsum",
    "∏": "opprod",
    "∫": "opint",
}

_MODULE_ROOT_TO_REPO: dict[str, str] = {
    "Mathlib": "leanprover-community/mathlib4",
    "Batteries": "leanprover-community/batteries",
    "Init": "leanprover/lean4",
    "Lean": "leanprover/lean4",
    "Std": "leanprover/lean4",
    "Lake": "leanprover/lean4",
    "Physlib": "leanprover-community/physlib",
    "TauCeti": "TauCetiProject/TauCeti",
    "PaperLib": "google-deepmind/formal-papers",
    "FLT": "ImperialCollegeLondon/FLT",
    "PrimeNumberTheoremAnd": "AlexKontorovich/PrimeNumberTheoremAnd",
    "Carleson": "fpvandoorn/carleson",
}


def normalize_lean_expr(expr: str) -> str:
    """Normalize ASCII/Unicode Lean operators and collapse whitespace."""
    out = expr
    for ascii_op, uni_op in _ASCII_TO_UNICODE_OPS:
        out = out.replace(ascii_op, uni_op)
    out = re.sub(r"\bforall\b", "∀", out)
    out = re.sub(r"\bexists\b", "∃", out)
    out = re.sub(r"\s+", " ", out).strip()
    return out


def extract_op_tokens(expr: str) -> str:
    """Emit FTS-indexable operator tokens (op_eq, op_mul, op_le, ...) for symbolic filtering."""
    norm = normalize_lean_expr(expr)
    found: list[str] = []
    seen: set[str] = set()
    for ch, tok in _OP_TOKEN_MAP.items():
        if ch in norm and tok not in seen:
            seen.add(tok)
            found.append(tok)
    return " ".join(found)


def _strip_leading_binders_and_get_type(header_after_name: str) -> str:
    """Extract the full type signature cleanly from declaration text after the name."""
    s = header_after_name.strip()
    # Cut proof / definition body at top-level `:=` or `where`
    depth = 0
    in_str = False
    cut = len(s)
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == '"' and (i == 0 or s[i - 1] != "\\"):
            in_str = not in_str
            i += 1
            continue
        if in_str:
            i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}" and depth > 0:
            depth -= 1
        elif depth == 0:
            if s[i : i + 2] == ":=":
                cut = i
                break
            if s[i : i + 5] == "where" and (i == 0 or s[i - 1].isspace()) and (i + 5 == len(s) or s[i + 5].isspace()):
                cut = i
                break
        i += 1
    return normalize_lean_expr(s[:cut])


def extract_conclusion(type_sig: str) -> str:
    """Extract the conclusion (final return type after binders and top-level arrows `→`)."""
    s = normalize_lean_expr(type_sig)
    if not s:
        return ""

    # Step 1: find the top-level `:` separating binders from the proposition/return type.
    depth = 0
    colon_idx = -1
    for i, ch in enumerate(s):
        if ch in "([{":
            depth += 1
        elif ch in ")]}" and depth > 0:
            depth -= 1
        elif depth == 0 and ch == ":":
            # Avoid `:=` or `::`
            nxt = s[i + 1 : i + 2]
            prv = s[i - 1 : i]
            if nxt not in ("=", ":") and prv != ":":
                colon_idx = i
                break
    body = s[colon_idx + 1 :].strip() if colon_idx >= 0 else s

    # Step 2: peel leading `∀ ...,` quantifiers at top level.
    while body.startswith("∀"):
        depth = 0
        comma_idx = -1
        for i, ch in enumerate(body):
            if ch in "([{":
                depth += 1
            elif ch in ")]}" and depth > 0:
                depth -= 1
            elif depth == 0 and ch == ",":
                comma_idx = i
                break
        if comma_idx < 0:
            break
        body = body[comma_idx + 1 :].strip()

    # Step 3: take the segment after the final top-level `→` arrow.
    depth = 0
    last_arrow = -1
    for i, ch in enumerate(body):
        if ch in "([{":
            depth += 1
        elif ch in ")]}" and depth > 0:
            depth -= 1
        elif depth == 0 and ch == "→":
            last_arrow = i
    if last_arrow >= 0:
        return body[last_arrow + 1 :].strip()
    return body


def extract_lean_declarations(
    source: str,
    *,
    repo: str,
    rel_path: str,
    domain: str = "formalized-papers-general",
    max_decls: int = 2000,
) -> list[dict[str, Any]]:
    """Parse Lean 4 source into compact Loogle-searchable declaration records."""
    lines = source.splitlines()
    n_lines = len(lines)
    decls: list[dict[str, Any]] = []
    scopes = LeanScopes()
    pending_attrs: list[str] = []
    pending_doc: str = ""
    in_block_comment = False
    in_doc_comment = False
    doc_buf: list[str] = []

    i = 0
    while i < n_lines and len(decls) < max_decls:
        raw_line = lines[i]
        stripped = raw_line.strip()

        # Handle block comments and /-- ... -/ docstrings
        if in_block_comment:
            end_pos = raw_line.find("-/")
            if end_pos >= 0:
                if in_doc_comment:
                    doc_buf.append(raw_line[:end_pos].strip())
                    pending_doc = re.sub(r"\s+", " ", " ".join(doc_buf)).strip()[:220]
                    doc_buf = []
                    in_doc_comment = False
                in_block_comment = False
            elif in_doc_comment:
                doc_buf.append(stripped)
            i += 1
            continue

        if stripped.startswith("/--"):
            rest = stripped[3:]
            end_pos = rest.find("-/")
            if end_pos >= 0:
                pending_doc = re.sub(r"\s+", " ", rest[:end_pos]).strip()[:220]
            else:
                in_block_comment = True
                in_doc_comment = True
                doc_buf = [rest.strip()]
            i += 1
            continue

        if stripped.startswith("/-"):
            if "-/" not in stripped[2:]:
                in_block_comment = True
                in_doc_comment = False
            i += 1
            continue

        if not stripped or stripped.startswith("--"):
            if not stripped:
                pending_attrs = []
            i += 1
            continue

        if scopes.update(raw_line):
            pending_attrs = []
            pending_doc = ""
            i += 1
            continue

        m_attr = _ATTR_LINE_RE.match(raw_line)
        if m_attr:
            pending_attrs.extend(a.strip() for a in m_attr.group(1).split(",") if a.strip())
            i += 1
            continue

        m_decl = DECL_START.match(raw_line)
        if not m_decl:
            pending_doc = ""
            i += 1
            continue

        kind = m_decl.group("kind")
        short_name = m_decl.group("name")
        line_no = i + 1
        after_name = raw_line[m_decl.end() :]

        # Gather continuation lines until `:=`, `where`, blank line, or next declaration (up to 12 lines)
        sig_parts = [after_name.split("--", 1)[0]]
        j = i + 1
        has_stopper = ":=" in sig_parts[0] or bool(re.search(r"\bwhere\b", sig_parts[0]))
        while j < n_lines and j < i + 12 and not has_stopper:
            nxt = lines[j]
            nxt_s = nxt.strip()
            if not nxt_s or nxt_s.startswith(("--", "/-", "@[")) or DECL_START.match(nxt) or SCOPE_COMMAND.match(nxt):
                break
            code_part = nxt.split("--", 1)[0]
            sig_parts.append(code_part)
            if ":=" in code_part or re.search(r"\bwhere\b", code_part):
                has_stopper = True
                break
            j += 1

        # Quick sorry check over the body (next up to 40 lines until next top-level decl)
        sorry_free = True
        k = i
        while k < min(n_lines, i + 40):
            if k > i and DECL_START.match(lines[k]):
                break
            code_only = lines[k].split("--", 1)[0]
            if re.search(r"\bsorry\b", code_only):
                sorry_free = False
                break
            k += 1

        type_sig = _strip_leading_binders_and_get_type(" ".join(sig_parts))[:360]
        conclusion = extract_conclusion(type_sig)[:240]

        rec: dict[str, Any] = {
            "n": scopes.qualify(short_name),
            "k": kind,
            "t": type_sig,
            "c": conclusion,
            "r": repo,
            "p": rel_path,
            "d": domain,
            "l": line_no,
            "sf": 1 if sorry_free else 0,
        }
        if pending_attrs:
            rec["a"] = pending_attrs[:8]
        if pending_doc:
            rec["doc"] = pending_doc

        decls.append(rec)
        pending_attrs = []
        pending_doc = ""
        i = max(i + 1, j)

    return decls


def write_decl_shards(
    repo_root: Path,
    full_name: str,
    decls: list[dict[str, Any]],
    *,
    max_shard_bytes: int = 3_500_000,
) -> dict[str, Any]:
    """Write deterministic mtime=0 gzipped JSONL declaration shards for one repo."""
    out_dir = repo_root / "index" / "decls"
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = repo_slug(full_name)

    # Remove old shards for this repo first
    for old in out_dir.glob(f"{slug}*.jsonl.gz"):
        old.unlink()

    if not decls:
        return {"repo": full_name, "decl_count": 0, "shard_files": [], "gz_bytes": 0}

    # Chunk by uncompressed byte budget (~16 MB raw -> ~2.5 MB gz)
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_bytes = 0
    raw_limit = max_shard_bytes * 5
    for rec in decls:
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n"
        b = len(line.encode("utf-8"))
        if cur and cur_bytes + b > raw_limit:
            chunks.append(cur)
            cur = []
            cur_bytes = 0
        cur.append(line)
        cur_bytes += b
    if cur:
        chunks.append(cur)

    shard_files: list[str] = []
    total_gz = 0
    for idx, lines_chunk in enumerate(chunks, 1):
        fname = f"{slug}.jsonl.gz" if len(chunks) == 1 else f"{slug}__part{idx:02d}.jsonl.gz"
        fpath = out_dir / fname
        payload = "".join(lines_chunk).encode("utf-8")
        with open(fpath, "wb") as raw_fh:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, compresslevel=6, mtime=0) as gz:
                gz.write(payload)
        total_gz += fpath.stat().st_size
        shard_files.append(f"index/decls/{fname}")

    return {
        "repo": full_name,
        "decl_count": len(decls),
        "shard_files": shard_files,
        "gz_bytes": total_gz,
    }


def _decls_fingerprint(repo_root: Path) -> str:
    decls_dir = repo_root / "index" / "decls"
    if not decls_dir.is_dir():
        return "empty"
    h = hashlib.sha256()
    for p in sorted(decls_dir.glob("*.jsonl.gz")):
        st = p.stat()
        h.update(f"{p.name}:{st.st_size}:{int(st.st_mtime)}\n".encode("utf-8"))
    return h.hexdigest()[:16]


def resolve_decls_db_path(repo_root: Path, db_path: Path | str | None = None) -> Path:
    """Resolve the active declaration SQLite DB path (honoring GIGALEAN_DECLS_DB for Fly.io /data volume)."""
    if db_path is not None:
        return Path(db_path).resolve()
    env_path = os.environ.get("GIGALEAN_DECLS_DB", "").strip()
    if env_path:
        return Path(env_path).resolve()
    return (repo_root / ".cache" / "gigalean_decls.db").resolve()


def _create_decls_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS repo_state (
            repo TEXT PRIMARY KEY,
            head_sha TEXT,
            decl_count INTEGER NOT NULL DEFAULT 0,
            files_parsed INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS decls_fts USING fts5(
            name,
            kind,
            type_sig,
            conclusion,
            op_tokens,
            doc,
            repo,
            path,
            domain,
            line UNINDEXED,
            sorry_free UNINDEXED,
            attrs,
            tokenize='unicode61'
        );
        """
    )


def init_incremental_decls_db(db_path: Path) -> Path:
    """Initialize (or open existing) persistent volume SQLite FTS5 declaration DB."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        _create_decls_schema(conn)
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('mode', 'volume')")
        conn.commit()
    return db_path


def get_indexed_repo_shas(db_path: Path) -> dict[str, str]:
    """Return {repo: head_sha} already committed in a persistent declaration DB."""
    if not db_path.is_file():
        return {}
    try:
        with sqlite3.connect(str(db_path)) as conn:
            rows = conn.execute("SELECT repo, COALESCE(head_sha, '') FROM repo_state").fetchall()
        return {str(r[0]): str(r[1]) for r in rows}
    except Exception:
        return {}


def _repo_match(repo: str) -> str:
    phrase = repo.replace('"', '""')
    return f'repo : "{phrase}"'


def _domain_match(domain: str, repo: str | None, *, narrowed: bool) -> str | None:
    """Keep path unions out of term searches. SQL resolves each candidate before LIMIT."""
    phrase = domain.replace('"', '""')
    candidates = [f'domain : "{phrase}"']
    for owner, rules in REVIEWED_DOMAINS.items():
        if repo and owner != repo:
            continue
        prefixes = [p.replace('"', '""') for p, target in rules.items() if target == domain]
        if prefixes and (narrowed or repo):
            # Intersecting a rare name with every reviewed directory can exhaust
            # the entire query deadline on cold volumes before yielding one row.
            return None
        if "" in prefixes:
            candidates.append(_repo_match(owner))
        elif prefixes:
            paths = " OR ".join(f'^"{p}"*' for p in prefixes)
            candidates.append(f'({_repo_match(owner)} AND path : ({paths}))')
    return "(" + " OR ".join(candidates) + ")"


def upsert_repo_decls(
    db_path: Path,
    repo: str,
    head_sha: str | None,
    files_parsed: int,
    decls: Iterable[dict[str, Any]],
) -> int:
    """Atomically replace all FTS5 declaration rows for one repo and commit `repo_state` (streaming O(1) RAM)."""
    now = utcnow_iso()
    inserted = 0
    with sqlite3.connect(str(db_path), timeout=120.0) as conn:
        conn.execute("PRAGMA synchronous=NORMAL")
        _create_decls_schema(conn)
        if conn.execute("SELECT 1 FROM repo_state WHERE repo = ?", (repo,)).fetchone():
            conn.execute(
                "DELETE FROM decls_fts WHERE decls_fts MATCH ? AND repo = ?",
                (_repo_match(repo), repo),
            )
        batch: list[tuple[Any, ...]] = []
        for rec in decls:
            batch.append(
                (
                    rec.get("n", ""),
                    rec.get("k", "theorem"),
                    rec.get("t", "")[:360],
                    rec.get("c", "")[:240],
                    extract_op_tokens(rec.get("t", "")),
                    (rec.get("doc", "") or "")[:120],
                    repo,
                    rec.get("p", ""),
                    rec.get("d", ""),
                    int(rec.get("l") or 1),
                    int(rec.get("sf", 1)),
                    " ".join(rec.get("a") or []),
                )
            )
            if len(batch) >= 10000:
                conn.executemany(
                    "INSERT INTO decls_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    batch,
                )
                inserted += len(batch)
                batch.clear()
        if batch:
            conn.executemany(
                "INSERT INTO decls_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                batch,
            )
            inserted += len(batch)
            batch.clear()
        conn.execute(
            "INSERT OR REPLACE INTO repo_state (repo, head_sha, decl_count, files_parsed, updated_at) VALUES (?, ?, ?, ?, ?)",
            (repo, head_sha or "", inserted, int(files_parsed), now),
        )
        tot_decls, tot_repos = conn.execute(
            "SELECT COALESCE(SUM(decl_count), 0), COUNT(*) FROM repo_state WHERE decl_count > 0"
        ).fetchone()
        conn.executemany(
            "INSERT OR REPLACE INTO meta VALUES (?, ?)",
            [
                ("mode", "volume"),
                ("decl_count", str(int(tot_decls or 0))),
                ("repo_count", str(int(tot_repos or 0))),
                ("built_at_utc", now),
            ],
        )
        conn.commit()
    return inserted


def build_decls_sqlite_fts(
    repo_root: Path,
    db_path: Path | None = None,
    *,
    force: bool = False,
    read_only: bool = False,
) -> Path:
    """Build or refresh FTS5 declaration index; preserves persistent volume DBs (`mode=volume`)."""
    target = resolve_decls_db_path(repo_root, db_path)
    if os.environ.get("GIGALEAN_REQUIRE_DECLS_VOLUME") == "1":
        # Production must never seed, replace or fall back to a shard DB.
        if force or not target.is_file() or not target.stat().st_size:
            raise RuntimeError("Existing declaration volume required. Rebuild refused.")
        return target
    if not read_only:
        target.parent.mkdir(parents=True, exist_ok=True)
    fp = _decls_fingerprint(repo_root)

    baked = (repo_root / ".cache" / "gigalean_decls.db").resolve()
    is_volume_target = (
        target != baked
        or bool(os.environ.get("GIGALEAN_DECLS_DB", "").strip())
        or str(target).startswith("/data/")
    )
    if not force:
        # Guard 1: NEVER rebuild/overwrite an existing persistent volume DB (e.g. 48 GB /data/gigalean_decls.db)
        # even if a transient WAL checkpoint lock occurs during background incremental indexing.
        if target.is_file() and target.stat().st_size > 0:
            try:
                with sqlite3.connect(f"{target.as_uri()}?mode=ro", uri=True, timeout=15.0) as conn:
                    conn.execute("PRAGMA busy_timeout=15000")
                    meta = dict(conn.execute("SELECT key, value FROM meta"))
                target_decls = int(meta.get("decl_count", 0))
                if meta.get("mode") == "volume" and target_decls > 0:
                    return target
                if meta.get("fingerprint") == fp:
                    return target
                # Non-volume external shard DB is stale: reuse a matching fresh baked DB if it has >= decls,
                # otherwise preserve the existing external DB without destructive rebuild.
                if baked != target and baked.is_file():
                    try:
                        with sqlite3.connect(f"{baked.as_uri()}?mode=ro", uri=True, timeout=15.0) as bconn:
                            bmeta = dict(bconn.execute("SELECT key, value FROM meta"))
                        if bmeta.get("fingerprint") == fp and int(bmeta.get("decl_count", 0)) >= target_decls:
                            return baked
                    except (sqlite3.Error, ValueError):
                        pass
                if is_volume_target and target_decls > 0:
                    return target
            except sqlite3.OperationalError:
                # Transient lock (e.g. `database is locked` during WAL checkpoint) on an existing
                # volume or large DB must NEVER trigger a destructive static rebuild.
                if is_volume_target or target.stat().st_size > 50_000_000:
                    return target
            except (sqlite3.Error, ValueError):
                if target.stat().st_size > 500_000_000:
                    return target

        if baked != target and baked.is_file():
            try:
                with sqlite3.connect(f"{baked.as_uri()}?mode=ro", uri=True, timeout=15.0) as conn:
                    meta = dict(conn.execute("SELECT key, value FROM meta"))
                if meta.get("fingerprint") == fp:
                    return baked
            except (sqlite3.Error, ValueError):
                pass

    if read_only:
        # An exact read must never start a build, even with a stale fingerprint.
        return target
    uniq = f"{os.getpid()}.{threading.get_ident()}"
    tmp = target.with_name(f"{target.name}.{uniq}.tmp")
    if tmp.exists():
        tmp.unlink()

    conn = sqlite3.connect(str(tmp))
    try:
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute("PRAGMA temp_store=MEMORY")
        _create_decls_schema(conn)

        decls_dir = repo_root / "index" / "decls"
        batch: list[tuple[Any, ...]] = []
        total = 0
        repo_counts: dict[str, int] = {}

        if decls_dir.is_dir():
            for shard in sorted(decls_dir.glob("*.jsonl.gz")):
                with gzip.open(shard, "rt", encoding="utf-8") as fh:
                    for line in fh:
                        if not line.strip():
                            continue
                        rec = json.loads(line)
                        t_sig = rec.get("t", "")[:360]
                        concl = rec.get("c", "")[:240]
                        ops = extract_op_tokens(t_sig)
                        repo_name = rec.get("r", "")
                        if repo_name:
                            repo_counts[repo_name] = repo_counts.get(repo_name, 0) + 1
                        batch.append(
                            (
                                rec.get("n", ""),
                                rec.get("k", "theorem"),
                                t_sig,
                                concl,
                                ops,
                                (rec.get("doc", "") or "")[:120],
                                repo_name,
                                rec.get("p", ""),
                                rec.get("d", ""),
                                int(rec.get("l") or 1),
                                int(rec.get("sf", 1)),
                                " ".join(rec.get("a") or []),
                            )
                        )
                        if len(batch) >= 5000:
                            conn.executemany(
                                "INSERT INTO decls_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                batch,
                            )
                            total += len(batch)
                            batch.clear()
            if batch:
                conn.executemany(
                    "INSERT INTO decls_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    batch,
                )
                total += len(batch)

        now = utcnow_iso()
        manifest = read_json(repo_root / "index" / "decls_manifest.json", {}) or {}
        sha_map = {r["repo"]: (r.get("head_sha") or "", int(r.get("files_parsed") or 0)) for r in manifest.get("repositories", []) if r.get("repo")}
        conn.executemany(
            "INSERT OR REPLACE INTO repo_state (repo, head_sha, decl_count, files_parsed, updated_at) VALUES (?, ?, ?, ?, ?)",
            [(r, sha_map.get(r, ("", 0))[0], cnt, sha_map.get(r, ("", 0))[1], now) for r, cnt in repo_counts.items()],
        )
        conn.executemany(
            "INSERT OR REPLACE INTO meta VALUES (?, ?)",
            [
                ("fingerprint", fp),
                ("decl_count", str(total)),
                ("repo_count", str(len(repo_counts))),
                ("built_at_utc", now),
            ],
        )
        conn.commit()
    finally:
        conn.close()

    try:
        # Guard 2: Never let a small static-shard rebuild overwrite a much larger existing DB.
        if not force and target.is_file():
            existing_sz = target.stat().st_size
            tmp_sz = tmp.stat().st_size if tmp.exists() else 0
            if existing_sz > max(50_000_000, tmp_sz * 2):
                tmp.unlink(missing_ok=True)
                return target
        tmp.replace(target)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    return target


def _split_loogle_clauses(query: str) -> list[str]:
    """Split a Loogle query by top-level commas, preserving quotes and balanced delimiters."""
    clauses: list[str] = []
    buf: list[str] = []
    depth = 0
    in_quote = False
    for ch in query:
        if ch == '"':
            in_quote = not in_quote
            buf.append(ch)
        elif in_quote:
            buf.append(ch)
        elif ch in "([{":
            depth += 1
            buf.append(ch)
        elif ch in ")]}" and depth > 0:
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            part = "".join(buf).strip()
            if part:
                clauses.append(part)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        clauses.append(tail)
    return clauses


def parse_loogle_query(query: str) -> dict[str, Any]:
    """Parse a Loogle-syntax query into structured filters for GigaLean declaration search."""
    clauses = _split_loogle_clauses(query.strip())
    name_substrings: list[str] = []
    conclusion_patterns: list[str] = []
    type_patterns: list[str] = []
    constants: list[str] = []

    for clause in clauses:
        if len(clause) >= 2 and clause[0] == '"' and clause[-1] == '"':
            sub = clause[1:-1].strip()
            if sub:
                name_substrings.append(sub)
            continue

        if clause.startswith("|-") or clause.startswith("⊢"):
            pat = clause[2:].strip() if clause.startswith("|-") else clause[1:].strip()
            if pat:
                conclusion_patterns.append(normalize_lean_expr(pat))
            continue

        norm = normalize_lean_expr(clause)
        # Pure identifier / qualified constant name (e.g. `List.map`, `ContinuousOn`)
        if _IDENT_RE.fullmatch(norm):
            constants.append(norm)
            continue

        # Otherwise treat as a type-signature pattern (e.g. `(?a -> ?b) -> List ?a -> List ?b`, `_ * _ = _`)
        type_patterns.append(norm)

    return {
        "raw": query,
        "name_substrings": name_substrings,
        "conclusion_patterns": conclusion_patterns,
        "type_patterns": type_patterns,
        "constants": constants,
    }


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a Loogle wildcard pattern (`_`, `?a`, `?x`) into a regex over normalized Lean types.

    Repeated metavariables like `?a + ?b = ?b + ?a` become backreferences when unambiguous.
    """
    norm = normalize_lean_expr(pattern)
    # Collapse consecutive standalone `_` wildcards into one to prevent exponential ReDoS backtracking.
    norm = re.sub(r"(?:(?<![A-Za-z0-9_])_(?![A-Za-z0-9_])(?:\s+|$)){2,}", "_ ", norm).strip()
    # Tokenize into metavariables (?ident), wildcards (_), operators/punctuation, identifiers, whitespace
    token_re = re.compile(r"\?[A-Za-z0-9_]+|(?<![A-Za-z0-9_])_(?![A-Za-z0-9_])|[A-Za-z0-9_'.]+|\s+|.")
    parts: list[str] = []
    seen_vars: dict[str, str] = {}
    group_counter = 0

    for m in token_re.finditer(norm):
        tok = m.group(0)
        if tok.isspace():
            if not (parts and parts[-1] == r"\s*"):
                parts.append(r"\s*")
        elif tok == "_":
            # Avoid back-to-back `.+?` tokens even if punctuation/spaces dropped around wildcards.
            if parts and parts[-1] == r"\s*" and len(parts) >= 2 and parts[-2] == r".+?":
                continue
            if parts and parts[-1] == r".+?":
                continue
            parts.append(r".+?")
        elif tok.startswith("?"):
            if tok in seen_vars:
                parts.append(f"(?:{seen_vars[tok]}|.+?)")
            else:
                group_counter += 1
                gname = f"mv{group_counter}"
                seen_vars[tok] = f"(?P={gname})"
                parts.append(f"(?P<{gname}>[^,:=()\\[\\]{{}}]+?)")
        elif tok in ("(", ")"):
            # Parentheses are optional in surface Lean syntax (e.g. `(?a → ?b)` vs `α → β`)
            parts.append(r"\s*" + re.escape(tok) + r"?\s*")
        else:
            parts.append(re.escape(tok))

    regex_str = "".join(parts)
    return re.compile(regex_str, re.IGNORECASE)


def _match_parsed_query(rec: dict[str, Any], parsed: dict[str, Any], compiled_concl: list[re.Pattern[str]], compiled_type: list[re.Pattern[str]]) -> float | None:
    """Verify candidate declaration against all Loogle clauses; return match score or None."""
    name = rec["name"]
    name_low = name.lower()
    type_sig = rec["type_sig"]
    type_low = type_sig.lower()
    concl = rec["conclusion"]
    score = 0.0

    for sub in parsed["name_substrings"]:
        sl = sub.lower()
        if sl not in name_low:
            return None
        score += 4.0 if name_low.endswith("." + sl) or name_low == sl else 2.5

    for const in parsed["constants"]:
        cl = const.lower()
        short = cl.rsplit(".", 1)[-1]
        if cl in name_low or cl in type_low:
            score += 3.0 if cl == name_low or name_low.endswith("." + cl) else 2.0
        elif short in type_low or short in name_low:
            score += 1.2
        else:
            return None

    for rx in compiled_concl:
        if not concl or not rx.search(concl):
            return None
        score += 3.5

    for rx in compiled_type:
        if not type_sig or not rx.search(type_sig):
            return None
        score += 2.5

    if rec.get("sorry_free", True):
        score += 0.5
    return score


def _build_fts_narrowing_expr(parsed: dict[str, Any]) -> str | None:
    """Extract concrete identifiers and operator tokens from parsed Loogle clauses for sub-10ms FTS5 narrowing."""
    tokens: list[str] = []
    seen: set[str] = set()

    def _add_tok(tok: str) -> None:
        clean = tok.strip(".")
        if len(clean) < 2 or clean.lower() in seen:
            return
        seen.add(clean.lower())
        tokens.append(f'"{clean}"*' if len(clean) >= 3 else f'"{clean}"')

    for sub in parsed["name_substrings"]:
        for m in re.findall(r"[A-Za-z0-9]+", sub):
            _add_tok(m)

    for const in parsed["constants"]:
        # Prefer the short suffix split on underscores so FTS5 unicode61 narrows accurately
        short = const.rsplit(".", 1)[-1]
        for m in re.findall(r"[A-Za-z0-9]+", short):
            _add_tok(m)

    for pat in parsed["conclusion_patterns"] + parsed["type_patterns"]:
        # Remove ?metavars before extracting identifiers
        stripped = re.sub(r"\?[A-Za-z0-9_]+", " ", pat)
        for m in re.findall(r"[A-Za-z][A-Za-z0-9]*", stripped):
            if m.lower() not in {"type", "prop", "sort", "fun", "let"}:
                _add_tok(m)
        for op_tok in extract_op_tokens(pat).split():
            if op_tok not in seen:
                seen.add(op_tok)
                tokens.append(f'"{op_tok}"')

    if not tokens:
        return None
    return " AND ".join(tokens[:10])


# Lightweight in-memory LRU cache for live Loogle pass-through (512 entries, 10-min TTL)
_LOOGLE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_LOOGLE_CACHE_TTL_SEC = 600.0
_LOOGLE_CACHE_MAX = 512


def query_upstream_loogle(query: str, *, limit: int = 20, timeout: float = 5.0) -> dict[str, Any]:
    """Forward a Loogle query to https://loogle.lean-lang.org/json with TTL caching and graceful fallback."""
    key = f"{query.strip()}::{limit}"
    now = time.monotonic()
    cached = _LOOGLE_CACHE.get(key)
    if cached and (now - cached[0]) < _LOOGLE_CACHE_TTL_SEC:
        return cached[1]

    url = f"{LOOGLE_UPSTREAM_URL}?q={urllib.parse.quote(query.strip())}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "MIT-CBA-GigaLean/1.0 (+https://gigalean.org)",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return {"ok": False, "error": str(exc), "count": 0, "header": None, "hits": []}

    if raw.get("error"):
        out = {
            "ok": False,
            "error": str(raw.get("error")),
            "suggestions": raw.get("suggestions") or [],
            "count": 0,
            "header": raw.get("header"),
            "hits": [],
        }
        return out

    hits: list[dict[str, Any]] = []
    for item in (raw.get("hits") or [])[: max(1, min(limit, 100))]:
        mod = str(item.get("module") or "")
        root_pkg = mod.split(".", 1)[0] if mod else ""
        repo = _MODULE_ROOT_TO_REPO.get(root_pkg, "leanprover-community/mathlib4")
        rel_path = (mod.replace(".", "/") + ".lean") if mod else ""
        type_str = normalize_lean_expr(str(item.get("type") or ""))
        blob_url = (
            f"https://github.com/{repo}/blob/master/{rel_path}"
            if repo == "leanprover-community/mathlib4" and rel_path
            else f"https://github.com/{repo}/blob/main/{rel_path}"
            if rel_path
            else f"https://loogle.lean-lang.org/?q={urllib.parse.quote(query.strip())}"
        )
        hits.append(
            {
                "name": str(item.get("name") or ""),
                "kind": "declaration",
                "type_sig": type_str,
                "conclusion": extract_conclusion(type_str),
                "doc": item.get("doc") or "",
                "module": mod,
                "repo": repo,
                "path": rel_path,
                "domain": "tactics-meta-infrastructure" if root_pkg in ("Init", "Lean", "Std", "Batteries") else "formalized-papers-general",
                "line": None,
                "head_sha": None,
                "pinned": False,
                "decl_id": None,
                "module_inferred": False,
                "sorry_scan_scope": "unavailable",
                "transitive_status": "unknown",
                "sorry_free": True,
                "attributes": [],
                "url": blob_url,
                "source": "loogle_olean",
            }
        )

    out = {
        "ok": True,
        "count": int(raw.get("count") or len(hits)),
        "header": raw.get("header"),
        "hits": hits,
    }
    if len(_LOOGLE_CACHE) >= _LOOGLE_CACHE_MAX:
        oldest_key = min(_LOOGLE_CACHE.items(), key=lambda kv: kv[1][0])[0]
        _LOOGLE_CACHE.pop(oldest_key, None)
    _LOOGLE_CACHE[key] = (now, out)
    return out


class GigaLeanLoogleEngine:
    """Unified Lean 4 declaration & type-signature search across GigaLean shards + optional Loogle pass-through."""

    def __init__(self, repo_root: Path | str, *, db_path: Path | str | None = None) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.db_path = resolve_decls_db_path(self.repo_root, db_path)
        self._repos_by_name: dict[str, dict[str, Any]] | None = None
        self._catalog_version: tuple[int, int] | None = None
        self._catalog_lock = threading.Lock()
        self._row_hints: OrderedDict[DeclKey, int] = OrderedDict()
        self._hint_lock = threading.Lock()

    def repo_map(self) -> dict[str, dict[str, Any]]:
        """Share a live catalog snapshot between search, source reads and cache keys."""
        catalog = self.repo_root / "api" / "repos.json"
        with self._catalog_lock:
            try:
                stat = catalog.stat()
                version = (stat.st_ino, stat.st_mtime_ns)
            except FileNotFoundError:
                version = None
            if self._repos_by_name is None or version != self._catalog_version:
                doc = read_json(catalog, {}) or {}
                self._repos_by_name = {r["full_name"]: r for r in doc.get("repositories", [])}
                self._catalog_version = version
            return self._repos_by_name

    def ensure_db(self, *, force: bool = False) -> Path:
        return build_decls_sqlite_fts(self.repo_root, self.db_path, force=force)

    def lookup_decl(self, key: DeclKey) -> tuple[str, bool, str | None] | None:
        """Return the kind, syntax flag and optional canonical alias target from a single snapshot."""
        db = build_decls_sqlite_fts(self.repo_root, self.db_path, read_only=True)
        with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as conn:
            conn.execute("BEGIN")
            state = conn.execute("SELECT head_sha FROM repo_state WHERE repo = ?", (key.repo,)).fetchone()
            if state != (key.sha,):
                raise LookupError("stale_snapshot")
            # A hint only saves the posting-list lookup. Check every coordinate
            # in the same snapshot even if a writer has reused the rowid.
            with self._hint_lock:
                hint = self._row_hints.get(key)
            coords = (key.repo, key.path, key.line, key.name)
            if hint is not None:
                row = conn.execute(
                    "SELECT kind, sorry_free FROM decls_fts WHERE rowid = ? "
                    "AND repo = ? AND path = ? AND line = ? AND name = ?", (hint, *coords)
                ).fetchone()
                if row:
                    return row[0], bool(row[1]), None
            phrase = key.name.rstrip(".").rsplit(".", 1)[-1].replace('"', '""')
            narrow = f'name : "{phrase}"' if re.search(r"[^\W_]", phrase) else _repo_match(key.repo)
            row = conn.execute(
                "SELECT kind, sorry_free, rowid FROM decls_fts WHERE decls_fts MATCH ? "
                "AND repo = ? AND path = ? AND line = ? AND name = ? LIMIT 1",
                (f'{narrow} AND {_repo_match(key.repo)}', *coords),
            ).fetchone()
            if not row and conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='decl_name_alias'"
            ).fetchone():
                alias = conn.execute("SELECT name FROM decl_name_alias WHERE old_id=?", (key.encode(),)).fetchone()
                if alias:
                    row = conn.execute(
                        "SELECT kind, sorry_free, name FROM decls_fts WHERE decls_fts MATCH ? "
                        "AND repo=? AND path=? AND line=? AND name=? LIMIT 1",
                        (f'{narrow} AND {_repo_match(key.repo)}', key.repo, key.path, key.line, alias[0]),
                    ).fetchone()
                    return (row[0], bool(row[1]), row[2]) if row else None
            if row:
                self._remember_row(key, row[2])
            return (row[0], bool(row[1]), None) if row else None

    def _remember_row(self, key: DeclKey, rowid: int) -> None:
        with self._hint_lock:
            self._row_hints[key] = rowid
            if len(self._row_hints) > 4096:
                self._row_hints.popitem(last=False)

    def index_stats(self, *, include_repos: bool = False) -> dict[str, Any]:
        db = self.ensure_db()
        try:
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=15.0) as conn:
                conn.execute("PRAGMA busy_timeout=15000")
                meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
                out: dict[str, Any] = {
                    "decl_count": int(meta.get("decl_count", 0)),
                    "repo_count": int(meta.get("repo_count", 0)),
                    "built_at_utc": meta.get("built_at_utc"),
                }
                if include_repos:
                    try:
                        rows = conn.execute(
                            "SELECT repo, decl_count, files_parsed, head_sha FROM repo_state WHERE decl_count > 0 ORDER BY decl_count DESC, repo ASC"
                        ).fetchall()
                        out["repositories"] = [
                            {"repo": r[0], "decl_count": int(r[1]), "files_parsed": int(r[2]), "head_sha": r[3] or None}
                            for r in rows
                        ]
                    except sqlite3.OperationalError:
                        out["repositories"] = []
                return out
        except Exception:
            return {"decl_count": 0, "repo_count": 0, "built_at_utc": None}

    def search_local_decls(
        self,
        query: str,
        *,
        repo: str | None = None,
        domain: str | None = None,
        kind: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Run Loogle-syntax search against GigaLean's local SQLite FTS5 declaration index."""
        db = self.ensure_db()
        parsed = parse_loogle_query(query)
        compiled_concl = [_pattern_to_regex(p) for p in parsed["conclusion_patterns"]]
        compiled_type = [_pattern_to_regex(p) for p in parsed["type_patterns"]]
        fts_expr = _build_fts_narrowing_expr(parsed)

        filters: list[str] = []
        clauses: list[str] = []
        params: list[str] = []
        for column, value in (("repo", repo), ("kind", kind)):
            if value:
                phrase = value.replace('"', '""')
                filters.append(f'{column} : "{phrase}"')
                clauses.append(f"{column} = ?")
                params.append(value)
        if domain:
            match = _domain_match(domain, repo, narrowed=bool(fts_expr))
            if match:
                filters.append(match)
            # Exact-name lookups skip the FTS filters. Enforce the same reviewed
            # domain before every LIMIT, including case-sensitive path prefixes.
            clauses.append("COALESCE(contextual_domain(repo, path), domain) = ?")
            params.append(domain)

        # Bound each posting list independently, then rank in Python. Sorting in
        # SQLite would require scanning millions of signatures for common names.
        fetch_cap = max(250, min(limit * 15, 1000))
        names = parsed["constants"] + parsed["name_substrings"]
        qualified = None
        if len(names) == 1 and not compiled_concl and not compiled_type:
            if re.fullmatch(r"[\w']+(?:\.[\w']+)+", names[0]):
                qualified = names[0]

        name_tokens: list[str] = []
        for sub in parsed["name_substrings"]:
            for tok in re.findall(r"[A-Za-z0-9_]{3,}", sub):
                name_tokens.append(f'name : "{tok}"')
        for const in parsed["constants"]:
            parts = [p for p in re.findall(r"[A-Za-z0-9_]{3,}", const)]
            if parts:
                name_tokens.append(f'name : "{parts[-1]}"')
        name_expr = " AND ".join(name_tokens[:4])

        rows: list[tuple[Any, ...]] = []
        seen_row_keys: set[tuple[str, str, str, int]] = set()
        query_timeout = max(0.2, float(os.environ.get("GIGALEAN_SQLITE_QUERY_TIMEOUT_SEC", "3.0") or "3.0"))
        quoted_name = re.fullmatch(r'"([A-Za-z0-9_.]+)"', query.strip())
        started = time.monotonic()
        fallback_deadline = started + (max(10, query_timeout) if repo and quoted_name else query_timeout)
        # Cold volume reads can exceed the broad-search budget. Give scoped
        # exact names the same allowance as quoted names, without extending
        # the deadline for the more expensive fallback search.
        deadline_mono = started + max(10, query_timeout) if repo and qualified else fallback_deadline
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=15.0) as conn:
            if domain:
                conn.create_function("contextual_domain", 2, contextual_domain, deterministic=True)
            conn.execute("PRAGMA busy_timeout=15000")
            conn.execute("PRAGMA mmap_size=536870912")
            conn.execute("PRAGMA cache_size=-65536")
            # Keep rows and their repo_state pins together across concurrent incremental updates.
            conn.execute("BEGIN")
            conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline_mono else 0, 10000)

            def collect(expr: str | None, cap: int, *, exact_name: str | None = None) -> bool:
                """Merge one candidate list and report whether it finished below its cap."""
                predicates = clauses.copy()
                args = params.copy()
                # The anchored name is already selective. Intersecting it
                # with millions of repo postings wastes cold reads. The SQL
                # predicates above still enforce every filter before LIMIT.
                parts = [] if exact_name else filters
                if expr:
                    parts = [f"({expr})", *parts]
                if parts:
                    predicates.insert(0, "decls_fts MATCH ?")
                    args.insert(0, " AND ".join(parts))
                if exact_name:
                    predicates.append("name = ?")
                    args.append(exact_name)
                where = f"WHERE {' AND '.join(predicates)}" if predicates else ""
                sql = f"""
                    SELECT name, kind, type_sig, conclusion, doc, repo, path, domain, line, sorry_free, attrs, rowid
                    FROM decls_fts
                    {where}
                    LIMIT ?
                """
                fetched = 0
                try:
                    for fetched, r in enumerate(conn.execute(sql, [*args, cap]), 1):
                        rk = (r[5], r[6], r[0], int(r[8] or 1))
                        if rk not in seen_row_keys:
                            seen_row_keys.add(rk)
                            rows.append(r)
                    return fetched < cap
                except sqlite3.OperationalError:
                    return False

            # A common suffix can fill both ordinary passes before the exact
            # declaration. FTS folds case and punctuation, so also check equality.
            if qualified:
                collect(f'name : ^"{qualified}"', 150, exact_name=qualified)
                deadline_mono = fallback_deadline
                if not (repo and limit == 1 and rows) and time.monotonic() < deadline_mono:
                    # A complete broad pass already contains the suffix matches.
                    # Keep the name pass when capped or skipping scoped quoted signatures.
                    skip_broad = repo and quoted_name and rows
                    if (skip_broad or not collect(fts_expr, fetch_cap)) and name_expr:
                        collect(name_expr, 150)
            else:
                name_complete = bool(name_expr) and collect(name_expr, 150)
                exact = repo and quoted_name and any(
                    r[0] == quoted_name[1] or r[0].endswith("." + quoted_name[1]) for r in rows
                )
                identifier = query.strip()
                if repo and limit == 1 and name_complete and parsed["constants"] == [identifier]:
                    exact = any(r[0] == identifier for r in rows)
                if not exact:
                    collect(fts_expr, fetch_cap)
            conn.set_progress_handler(None, 0)
            has_repo_state = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'repo_state'"
            ).fetchone()
            indexed_shas = {}
            if has_repo_state:
                pins = "SELECT repo, head_sha FROM repo_state"
                if repo:
                    indexed_shas = dict(conn.execute(pins + " WHERE repo = ?", (repo,)))
                else:
                    indexed_shas = dict(conn.execute(pins))

        repo_map = self.repo_map()
        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            rec = {
                "name": row[0],
                "_rowid": row[11],
                "kind": row[1],
                "type_sig": row[2],
                "conclusion": row[3],
                "doc": row[4],
                "repo": row[5],
                "path": row[6],
                "domain": contextual_domain(row[5], row[6]) or row[7],
                "line": int(row[8]) if row[8] else None,
                "sorry_free": bool(row[9]),
                "attributes": [a for a in (row[10] or "").split() if a],
            }
            sc = _match_parsed_query(rec, parsed, compiled_concl, compiled_type)
            if sc is None:
                continue
            rmeta = repo_map.get(rec["repo"], {})
            sha = indexed_shas.get(rec["repo"]) or None
            rec["head_sha"] = sha
            rec.update(module_info(rec["repo"], rec["path"]))
            ref = sha or rmeta.get("default_branch") or "main"
            path = urllib.parse.quote(rec["path"])
            url = github_blob_url(rec["repo"], ref, path)
            rec["url"] = f"{url}#L{rec['line']}" if rec["line"] else url
            rec["source"] = "gigalean_decls"
            scored.append((sc, rec))

        def rank(pair: tuple[float, dict[str, Any]]) -> tuple:
            score, hit = pair
            exact = hit["name"] == qualified
            challenge = exact and "ComparatorChallenges" in hit["path"].split("/")[:-1]
            return (not exact, challenge, -score, len(hit["type_sig"]), hit["name"])

        scored.sort(key=rank)
        hits = [r for _, r in scored[: max(1, min(limit, 100))]]
        for hit in hits:
            key = DeclKey(hit["repo"], hit["head_sha"] or "", hit["path"], hit["line"] or 0, hit["name"])
            hit["decl_id"] = key.encode() if key.repo in repo_map else None
            rowid = hit.pop("_rowid")
            if hit["decl_id"]:
                self._remember_row(key, rowid)
            hit["pinned"] = hit["decl_id"] is not None
            hit["sorry_scan_scope"] = "indexed_syntax_window"
            hit["transitive_status"] = "unknown"
        return hits

    def search(
        self,
        query: str,
        *,
        repo: str | None = None,
        domain: str | None = None,
        kind: str | None = None,
        include_loogle: bool = True,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Hybrid Loogle search combining GigaLean's cross-repo declaration index + live Loogle .olean pass-through."""
        q = query.strip()
        stats = self.index_stats()
        if not q:
            return {
                "query": q,
                "parsed": parse_loogle_query(q),
                "count": 0,
                "local_count": 0,
                "loogle_count": 0,
                "loogle_header": None,
                "index_stats": stats,
                "hits": [],
            }

        should_call_loogle = include_loogle and (
            not repo or repo in ("leanprover-community/mathlib4", "leanprover-community/batteries", "leanprover/lean4")
        ) and not domain

        local_hits: list[dict[str, Any]] = []
        loogle_resp: dict[str, Any] = {"ok": False, "count": 0, "header": None, "hits": []}

        if should_call_loogle:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
                f_local = ex.submit(self.search_local_decls, q, repo=repo, domain=domain, kind=kind, limit=limit)
                f_loogle = ex.submit(query_upstream_loogle, q, limit=limit)
                local_hits = f_local.result()
                loogle_resp = f_loogle.result()
        else:
            local_hits = self.search_local_decls(q, repo=repo, domain=domain, kind=kind, limit=limit)

        # Keep distinct local locations (e.g. private homonyms). Prefer them over
        # unpinned upstream duplicates even if the upstream hit appears first.
        merged: list[dict[str, Any]] = []
        local_names = {(h["repo"].lower(), h["name"]) for h in local_hits}
        seen_keys: set[tuple] = set()
        loogle_hits = [h for h in (loogle_resp.get("hits") or []) if not kind or h.get("kind") == kind]

        def _append_unique(hit: dict[str, Any]) -> bool:
            k = (hit["repo"].lower(), hit["name"])
            if hit["source"] == "gigalean_decls":
                k += (hit["path"], hit["line"])
            elif k in local_names:
                return False
            if k in seen_keys:
                return False
            seen_keys.add(k)
            merged.append(hit)
            return True

        # Interleave 2 GigaLean cross-repo hits : 1 Loogle .olean hit (or lead with Loogle when local is sparse)
        li, ui = 0, 0
        while len(merged) < limit and (li < len(local_hits) or ui < len(loogle_hits)):
            for _ in range(2):
                while li < len(local_hits) and len(merged) < limit:
                    ok = _append_unique(local_hits[li])
                    li += 1
                    if ok:
                        break
            while ui < len(loogle_hits) and len(merged) < limit:
                ok = _append_unique(loogle_hits[ui])
                ui += 1
                if ok:
                    break

        return {
            "query": q,
            "parsed": parse_loogle_query(q),
            "count": len(merged[:limit]),
            "local_count": len(local_hits),
            "loogle_count": len(loogle_hits),
            "loogle_total_upstream": int(loogle_resp.get("count") or 0),
            "loogle_header": loogle_resp.get("header"),
            "loogle_ok": bool(loogle_resp.get("ok")),
            "index_stats": stats,
            "hits": merged[:limit],
        }
