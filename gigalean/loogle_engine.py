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
import shutil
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
from .compiled_types import CompiledTypeIndex
from .decl_identity import DeclKey, module_info
from .dedup import (
    compute_concentration_stats,
    decl_name_sig_fingerprint,
    decl_sig_fingerprint,
    deduplicate_decl_hits,
    normalize_lean_aliases,
)
from .formalization_manifest import PaperLinkResolver
from .lean_source import DECL_START, SCOPE_COMMAND, LeanScopes
from .snapshot import (
    SnapshotHandle,
    SnapshotManager,
    extract_conclusion_head,
    lean_version_matches,
    open_readonly_sqlite,
)


class StaleSnapshotError(LookupError):
    """Raised when a caller requests a snapshot_id or commit_sha that no longer matches active state."""

    def __init__(self, message: str, *, active_snapshot_id: str | None = None, active_commit_sha: str | None = None) -> None:
        super().__init__(message)
        self.active_snapshot_id = active_snapshot_id
        self.active_commit_sha = active_commit_sha


MATHLIB_CORE_REPOS: frozenset[str] = frozenset(
    {
        "leanprover-community/mathlib4",
        "leanprover/lean4",
        "leanprover-community/batteries",
        "leanprover-community/aesop",
        "leanprover-community/qq",
        "leanprover-community/importgraph",
        "leanprover-community/proofwidgets4",
    }
)

CSLIB_CORE_REPOS: frozenset[str] = frozenset({"leanprover/cslib"})

# Canonical domains where CSLib is automatically boosted into the foundation core stack
# unless the caller explicitly passes `prefer_cslib=False`.
CSLIB_BOOST_DOMAINS: frozenset[str] = frozenset({"computer-science-verification"})

_CSLIB_SOURCE_HINT_RE = re.compile(r"(?:\bimport\s+Cslib(?:\.|\b)|\bCslib\.)", re.MULTILINE)


def is_mathlib_core_repo(repo: str | None) -> bool:
    """True when a repo is part of the directly importable Lean 4 / Mathlib 4 core stack."""
    r = (repo or "").strip().lower()
    if not r:
        return False
    return r in MATHLIB_CORE_REPOS or r.endswith("/mathlib4") or r.endswith("/lean4")


def is_cslib_core_repo(repo: str | None) -> bool:
    """True when a repo is canonical upstream CSLib (`leanprover/cslib`)."""
    r = (repo or "").strip().lower()
    return r in CSLIB_CORE_REPOS


def is_foundation_core_repo(repo: str | None, *, include_cslib: bool = False) -> bool:
    """True when a repo belongs to the active directly-importable foundation stack."""
    return is_mathlib_core_repo(repo) or (bool(include_cslib) and is_cslib_core_repo(repo))


def parse_optional_bool(raw: Any) -> bool | None:
    """Parse an optional boolean query/JSON value (`None` or `'auto'` stays `None`)."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if not s or s == "auto":
        return None
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    return None


MAX_INLINE_LAKE_MANIFEST_BYTES = 262_144
MAX_FILE_LAKE_MANIFEST_BYTES = 2 * 1024 * 1024


def manifest_requires_cslib(
    lake_manifest: str | Path | dict[str, Any] | None,
    *,
    allow_filesystem: bool = False,
) -> bool:
    """Return True if a parsed `lake-manifest.json` dict, inline JSON string, or (when opted-in) local file requires `cslib`.

    By default (`allow_filesystem=False`), only inline JSON dicts or JSON strings starting with `{`
    (capped at 256 KiB) are inspected so untrusted network/MCP/REST callers can never probe or read
    arbitrary server filesystem paths. Pass `allow_filesystem=True` only for trusted local CLI paths.
    """
    if lake_manifest is None:
        return False
    doc: Any = None
    if isinstance(lake_manifest, dict):
        doc = lake_manifest
    elif isinstance(lake_manifest, Path):
        if not allow_filesystem:
            return False
        p = lake_manifest
        try:
            if p.is_dir():
                p = p / "lake-manifest.json"
            if not p.is_file():
                return False
            st = p.stat()
            if st.st_size > MAX_FILE_LAKE_MANIFEST_BYTES:
                return False
            with p.open("rb") as fh:
                raw_bytes = fh.read(MAX_FILE_LAKE_MANIFEST_BYTES + 1)
            if len(raw_bytes) > MAX_FILE_LAKE_MANIFEST_BYTES:
                return False
            doc = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except Exception:
            return False
    elif isinstance(lake_manifest, str):
        raw_str = lake_manifest.strip()
        if not raw_str:
            return False
        if raw_str.startswith("{"):
            if len(raw_str.encode("utf-8", errors="replace")) > MAX_INLINE_LAKE_MANIFEST_BYTES:
                return False
            try:
                doc = json.loads(raw_str)
            except Exception:
                return False
        elif allow_filesystem:
            p = Path(raw_str)
            try:
                if p.is_dir():
                    p = p / "lake-manifest.json"
                if not p.is_file():
                    return False
                st = p.stat()
                if st.st_size > MAX_FILE_LAKE_MANIFEST_BYTES:
                    return False
                with p.open("rb") as fh:
                    raw_bytes = fh.read(MAX_FILE_LAKE_MANIFEST_BYTES + 1)
                if len(raw_bytes) > MAX_FILE_LAKE_MANIFEST_BYTES:
                    return False
                doc = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            except Exception:
                return False
        else:
            return False
    else:
        return False
    if not isinstance(doc, dict):
        return False
    raw_pkgs = doc.get("packages")
    if not isinstance(raw_pkgs, list):
        return False
    for item in raw_pkgs:
        if not isinstance(item, dict):
            continue
        pkg = item.get("git") if isinstance(item.get("git"), dict) else (
            item.get("path") if isinstance(item.get("path"), dict) else item
        )
        if not isinstance(pkg, dict):
            continue
        name = str(pkg.get("name") or item.get("name") or "").strip().strip("«»").lower()
        url = str(pkg.get("url") or "").strip().lower().rstrip("/")
        if name == "cslib" or url.endswith("github.com/leanprover/cslib") or url.endswith("github.com/leanprover/cslib.git"):
            return True
    return False


def resolve_prefer_cslib(
    prefer_cslib: bool | None = None,
    *,
    domain: str | None = None,
    lake_manifest: str | Path | dict[str, Any] | None = None,
    allow_filesystem: bool = False,
    failed_code: str = "",
    goal_statement: str = "",
    diagnostic: str = "",
) -> bool:
    """Resolve whether CSLib should be boosted into the foundation core stack.

    - Explicit `True`/`False` in `prefer_cslib` always wins.
    - When `prefer_cslib is None` (auto): activates if `domain` is a CS/verification domain,
      if inline `lake_manifest` (or local file when `allow_filesystem=True`) pins `cslib`,
      or if proof context references `Cslib`.
    """
    if prefer_cslib is not None:
        return bool(prefer_cslib)
    if (domain or "").strip().lower() in CSLIB_BOOST_DOMAINS:
        return True
    if manifest_requires_cslib(lake_manifest, allow_filesystem=allow_filesystem):
        return True
    for blob in (failed_code, goal_statement, diagnostic):
        if blob and _CSLIB_SOURCE_HINT_RE.search(blob):
            return True
    return False


def _short_name(qname: str) -> str:
    return (qname or "").rstrip(".").rsplit(".", 1)[-1]


def _format_source_header(kind: str, name: str, type_sig: str, *, is_private: bool = False) -> str:
    prefix = "private " if is_private else ""
    kw = kind if kind and kind != "declaration" else "theorem"
    sig = (type_sig or "").strip()
    return f"{prefix}{kw} {name} {sig}".strip() if sig else f"{prefix}{kw} {name}".strip()


def _infer_is_private(explicit_flag: int | bool | None, attrs: list[str], path: str, name: str) -> bool:
    if explicit_flag is not None:
        return bool(explicit_flag)
    if any(a == "private" for a in attrs):
        return True
    return False

LOOGLE_UPSTREAM_URL = "https://loogle.lean-lang.org/json"

_ATTR_LINE_RE = re.compile(r"^\s*@\[([^\]]+)\]")
_IDENT_RE = re.compile(r"[^\W\d][\w']*(?:\.[\w']+)*")
_SORRY_TOKEN_RE = re.compile(r"\b(?:sorry|admit|sorryAx)\b")


def strip_lean_comments_and_strings(text: str) -> str:
    """Strip Lean 4 `--` line comments, nested `/- ... -/` block comments, and string literals.

    Preserves newline characters so line numbers remain identical to the original source.
    """
    out: list[str] = []
    n = len(text)
    i = 0
    block_depth = 0
    in_str = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if block_depth > 0:
            if ch == "/" and nxt == "-":
                block_depth += 1
                out.append("  ")
                i += 2
            elif ch == "-" and nxt == "/":
                block_depth -= 1
                out.append("  ")
                i += 2
            elif ch == "\n":
                out.append("\n")
                i += 1
            else:
                out.append(" ")
                i += 1
            continue
        if in_str:
            if ch == "\\" and i + 1 < n:
                out.append(" " if nxt != "\n" else "\n")
                i += 2
            elif ch == '"':
                in_str = False
                out.append(" ")
                i += 1
            elif ch == "\n":
                out.append("\n")
                i += 1
            else:
                out.append(" ")
                i += 1
            continue
        if ch == "-" and nxt == "-":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "-":
            block_depth = 1
            out.append("  ")
            i += 2
            continue
        if ch == '"':
            in_str = True
            out.append(" ")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def scan_lean_sorry(text: str) -> dict[str, Any]:
    """Comment- and string-aware scan for `sorry`, `admit`, and `sorryAx` tokens in Lean 4 code."""
    cleaned = strip_lean_comments_and_strings(text)
    sorry_lines: list[int] = []
    sorry_count = 0
    for idx, line in enumerate(cleaned.splitlines(), 1):
        hits = _SORRY_TOKEN_RE.findall(line)
        if hits:
            sorry_count += len(hits)
            sorry_lines.append(idx)
    return {
        "sorry_free": sorry_count == 0,
        "sorry_count": sorry_count,
        "sorry_lines": sorry_lines,
    }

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
    "Cslib": "leanprover/cslib",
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

        work_line = raw_line
        while True:
            m_attr = _ATTR_LINE_RE.match(work_line)
            if not m_attr:
                break
            pending_attrs.extend(a.strip() for a in m_attr.group(1).split(",") if a.strip())
            work_line = work_line[m_attr.end() :]
        if work_line != raw_line and (not work_line.strip() or work_line.strip().startswith("--")):
            i += 1
            continue

        m_decl = DECL_START.match(work_line)
        if not m_decl:
            pending_doc = ""
            i += 1
            continue

        kind = m_decl.group("kind")
        short_name = m_decl.group("name")
        mods = m_decl.group("mods") or ""
        is_private = bool(re.search(r"\bprivate\b", mods))
        line_no = i + 1
        after_name = work_line[m_decl.end() :]

        # Gather continuation lines until top-level `:=`, `where`, blank line, or next declaration.
        # Track balanced delimiter depth so multi-line binder headers (up to 32 lines) keep their conclusion.
        def _has_top_level_stopper(chunk: str, cur_depth: int) -> tuple[bool, int]:
            d = cur_depth
            in_s = False
            idx_c = 0
            n_c = len(chunk)
            while idx_c < n_c:
                ch_c = chunk[idx_c]
                if ch_c == '"' and (idx_c == 0 or chunk[idx_c - 1] != "\\"):
                    in_s = not in_s
                    idx_c += 1
                    continue
                if in_s:
                    idx_c += 1
                    continue
                if ch_c in "([{⦃":
                    d += 1
                elif ch_c in ")]}⦄" and d > 0:
                    d -= 1
                elif d == 0:
                    if chunk[idx_c : idx_c + 2] == ":=":
                        return True, d
                    if (
                        chunk[idx_c : idx_c + 5] == "where"
                        and (idx_c == 0 or chunk[idx_c - 1].isspace())
                        and (idx_c + 5 == n_c or chunk[idx_c + 5].isspace())
                    ):
                        return True, d
                idx_c += 1
            return False, d

        first_part = after_name.split("--", 1)[0]
        sig_parts = [first_part]
        j = i + 1
        has_stopper, delim_depth = _has_top_level_stopper(first_part, 0)
        max_header_lines = 32
        while j < n_lines and j < i + max_header_lines and not has_stopper:
            nxt = lines[j]
            nxt_s = nxt.strip()
            if not nxt_s or nxt_s.startswith(("--", "/-", "@[")) or DECL_START.match(nxt) or SCOPE_COMMAND.match(nxt):
                break
            code_part = nxt.split("--", 1)[0]
            sig_parts.append(code_part)
            has_stopper, delim_depth = _has_top_level_stopper(code_part, delim_depth)
            if has_stopper:
                break
            j += 1

        # Full-body comment- and string-aware sorry/admit/sorryAx check up to the next top-level
        # declaration or scope boundary (capped at 2000 lines per declaration for safety).
        k_end = i + 1
        max_scan = min(n_lines, i + 2000)
        while k_end < max_scan:
            if DECL_START.match(lines[k_end]) or SCOPE_COMMAND.match(lines[k_end]):
                break
            k_end += 1
        body_cleaned = strip_lean_comments_and_strings("\n".join(lines[i:k_end]))
        sorry_free = not bool(_SORRY_TOKEN_RE.search(body_cleaned))

        type_sig = _strip_leading_binders_and_get_type(" ".join(sig_parts))[:600]
        conclusion = extract_conclusion(type_sig)[:320]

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
        if is_private:
            rec["priv"] = 1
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


def _create_decls_index_schema(conn: sqlite3.Connection, *, with_indexes: bool = True) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS decls_repos (
            repo_id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo TEXT UNIQUE NOT NULL
        );
        CREATE TABLE IF NOT EXISTS decls_index (
            decl_rowid INTEGER PRIMARY KEY,
            repo_id INTEGER NOT NULL,
            qualified_name TEXT NOT NULL COLLATE NOCASE,
            short_name TEXT NOT NULL COLLATE NOCASE,
            kind TEXT NOT NULL,
            is_private INTEGER NOT NULL DEFAULT 0,
            conclusion_head TEXT NOT NULL DEFAULT '',
            sorry_free INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS sorry_files (
            repo TEXT NOT NULL,
            path TEXT NOT NULL,
            sorry_count INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (repo, path)
        );
        CREATE TABLE IF NOT EXISTS repo_sorry_stats (
            repo TEXT PRIMARY KEY,
            total_decls INTEGER NOT NULL DEFAULT 0,
            sorry_decls INTEGER NOT NULL DEFAULT 0,
            sorry_files INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    cols = {c[1] for c in conn.execute("PRAGMA table_info(decls_index)").fetchall()}
    if "sorry_free" not in cols:
        conn.execute("ALTER TABLE decls_index ADD COLUMN sorry_free INTEGER NOT NULL DEFAULT 1")
    if with_indexes:
        _create_decls_indexes(conn)


def _create_decls_indexes(conn: sqlite3.Connection, *, verbose: bool = False) -> None:
    stmts = [
        ("idx_decls_repo_qname", "CREATE INDEX IF NOT EXISTS idx_decls_repo_qname ON decls_index(repo_id, qualified_name)"),
        ("idx_decls_qname", "CREATE INDEX IF NOT EXISTS idx_decls_qname ON decls_index(qualified_name)"),
        ("idx_decls_short_repo", "CREATE INDEX IF NOT EXISTS idx_decls_short_repo ON decls_index(short_name, repo_id)"),
        (
            "idx_decls_concl_repo",
            "CREATE INDEX IF NOT EXISTS idx_decls_concl_repo ON decls_index(conclusion_head, repo_id) WHERE conclusion_head != ''",
        ),
    ]
    for name, sql in stmts:
        t0 = time.monotonic()
        conn.execute(sql)
        if verbose:
            print(f"[lookup] Created {name} in {time.monotonic() - t0:.1f}s", flush=True)


def _get_or_create_repo_id(conn: sqlite3.Connection, repo_name: str, cache: dict[str, int] | None = None) -> int:
    if cache is not None and repo_name in cache:
        return cache[repo_name]
    row = conn.execute("SELECT repo_id FROM decls_repos WHERE repo = ?", (repo_name,)).fetchone()
    if row is not None:
        rid = int(row[0])
    else:
        cur = conn.execute("INSERT INTO decls_repos (repo) VALUES (?)", (repo_name,))
        rid = int(cur.lastrowid)
    if cache is not None:
        cache[repo_name] = rid
    return rid


def _create_decls_schema(
    conn: sqlite3.Connection,
    *,
    with_indexes: bool = True,
    include_inline_index: bool = True,
) -> None:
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
    if include_inline_index:
        _create_decls_index_schema(conn, with_indexes=with_indexes)


def strip_duplicate_inline_index(db_path: Path, *, vacuum: bool = False) -> dict[str, Any]:
    """Drop dead duplicate `decls_index` / `decls_repos` tables & indexes from `decls.db`.

    Live serving reads all B-tree indexes, `sorry_files`, and `repo_sorry_stats` from the
    dedicated immutable `lookup.db` sidecar. Dropping the duplicate tables from `decls.db`
    reclaims ~40-45 GB of pages immediately (into SQLite's freelist for zero-growth reuse,
    or physically back to the OS when `vacuum=True`) with zero query or behavioral change.
    """
    t0 = time.monotonic()
    dropped: list[str] = []
    conn = sqlite3.connect(str(db_path), timeout=120.0, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=120000")
        existing = {
            (str(r[0]), str(r[1]))
            for r in conn.execute("SELECT type, name FROM sqlite_master WHERE type IN ('table', 'index')").fetchall()
        }
        drop_targets = [
            ("index", "idx_decls_repo_qname"),
            ("index", "idx_decls_qname"),
            ("index", "idx_decls_short_repo"),
            ("index", "idx_decls_concl_repo"),
            ("table", "decls_index"),
            ("table", "decls_repos"),
            ("table", "sorry_files"),
            ("table", "repo_sorry_stats"),
        ]
        for typ, name in drop_targets:
            if (typ, name) in existing:
                conn.execute(f"DROP {typ.upper()} IF EXISTS {name}")
                dropped.append(name)
        if vacuum and dropped:
            conn.execute("VACUUM")
        ps = int(conn.execute("PRAGMA page_size").fetchone()[0] or 4096)
        pc = int(conn.execute("PRAGMA page_count").fetchone()[0] or 0)
        fc = int(conn.execute("PRAGMA freelist_count").fetchone()[0] or 0)
    finally:
        conn.close()
    return {
        "dropped_objects": dropped,
        "db_bytes": ps * pc,
        "freelist_bytes": ps * fc,
        "vacuumed": bool(vacuum and dropped),
        "elapsed_sec": round(time.monotonic() - t0, 2),
    }


_DECLS_INDEX_SELECT_SQL = """
            SELECT
                c.id,
                r.repo_id,
                COALESCE(c.c0, ''),
                CASE
                  WHEN instr(COALESCE(c.c0, ''), '.') = 0 THEN COALESCE(c.c0, '')
                  ELSE COALESCE(NULLIF(substr(c.c0, length(rtrim(c.c0, replace(c.c0, '.', ''))) + 1), ''), c.c0)
                END,
                COALESCE(c.c1, 'theorem'),
                {priv_expr},
                CASE
                  WHEN COALESCE(c.c3, '') = '' THEN ''
                  WHEN instr(c.c3, '↔') > 0 THEN 'iff'
                  WHEN instr(c.c3, '=') > 0 AND instr(c.c3, ':=') = 0 THEN
                    CASE
                      WHEN instr(c.c3, '∑') > 0 THEN 'eq:sum'
                      WHEN instr(c.c3, '∏') > 0 THEN 'eq:prod'
                      WHEN instr(c.c3, '∫') > 0 THEN 'eq:int'
                      WHEN instr(c.c3, '+') > 0 THEN 'eq:+'
                      WHEN instr(c.c3, '*') > 0 THEN 'eq:*'
                      WHEN instr(c.c3, '^') > 0 THEN 'eq:^'
                      WHEN instr(c.c3, '/') > 0 THEN 'eq:/'
                      WHEN instr(c.c3, '-') > 0 THEN 'eq:-'
                      ELSE 'eq'
                    END
                  WHEN instr(c.c3, '≠') > 0 THEN 'ne'
                  WHEN instr(c.c3, '≤') > 0 THEN
                    CASE
                      WHEN instr(c.c3, '+') > 0 THEN 'le:+'
                      WHEN instr(c.c3, '*') > 0 THEN 'le:*'
                      WHEN instr(c.c3, '^') > 0 THEN 'le:^'
                      ELSE 'le'
                    END
                  WHEN instr(c.c3, '≥') > 0 THEN 'ge'
                  WHEN instr(c.c3, '<') > 0 THEN 'lt'
                  WHEN instr(c.c3, '>') > 0 THEN 'gt'
                  WHEN instr(c.c3, '∈') > 0 THEN 'mem'
                  WHEN instr(c.c3, '⊆') > 0 THEN 'sub'
                  ELSE substr(c.c3, 1, CASE WHEN instr(c.c3, ' ') > 1 THEN instr(c.c3, ' ') - 1 ELSE 32 END)
                END,
                CAST(COALESCE(c.c10, 1) AS INTEGER)
            FROM src.decls_fts_content c
            CROSS JOIN decls_repos r ON r.repo = c.c6
            {join_src_idx}
            {where_clause}
"""


def _try_incremental_lookup_sidecar(
    src_db: Path,
    dst_db: Path,
    tmp_db: Path,
    prev_lookup_db: Path,
    changed_repos: set[str],
    *,
    snapshot_id: str | None,
    cache_kib: int,
    threads: int,
    progress_cb: Any,
    t0: float,
) -> dict[str, Any] | None:
    """Fast incremental `lookup.db` update (~60s vs ~90m) by cloning `prev_lookup_db` and patching only `changed_repos`.

    Mathematically verified against `src.repo_state` per repo; returns None to trigger a clean
    full rebuild if schema compatibility or row-count invariants do not hold.
    """
    prev_path = Path(prev_lookup_db).resolve()
    if not prev_path.is_file() or not changed_repos:
        return None

    # 1. Verify prev_lookup_db already has the full current schema (including sorry_files & repo_sorry_stats).
    try:
        chk = sqlite3.connect(prev_path.as_uri() + "?mode=ro", uri=True)
        try:
            tables = {r[0] for r in chk.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            required_tables = {"meta", "repo_state", "decls_repos", "decls_index", "sorry_files", "repo_sorry_stats"}
            if not required_tables.issubset(tables):
                return None
            idx_cols = {r[1] for r in chk.execute("PRAGMA table_info(decls_index)").fetchall()}
            if not {"is_private", "sorry_free"}.issubset(idx_cols):
                return None
        finally:
            chk.close()
    except sqlite3.Error:
        return None

    # 2. Copy previous read-only lookup.db into writable tmp_db
    t_copy = time.monotonic()
    shutil.copy2(prev_path, tmp_db)
    try:
        os.chmod(tmp_db, 0o644)
    except OSError:
        pass
    if progress_cb:
        print(
            f"[lookup] Incremental base copy ({tmp_db.stat().st_size/1e9:.2f} GB) in {time.monotonic()-t_copy:.1f}s",
            flush=True,
        )

    src_ro_uri = src_db.as_uri() + ("?mode=ro&immutable=1" if not Path(f"{src_db}-wal").is_file() else "?mode=ro")
    dst = sqlite3.connect(tmp_db.as_uri() + "?mode=rwc", uri=True)
    try:
        dst.execute("PRAGMA journal_mode=OFF")
        dst.execute("PRAGMA synchronous=OFF")
        dst.execute("PRAGMA temp_store=FILE")
        dst.execute(f"PRAGMA cache_size=-{cache_kib}")
        if threads > 0:
            dst.execute(f"PRAGMA threads={threads}")
        dst.execute(f"ATTACH DATABASE '{src_ro_uri}' AS src")

        src_tables = {
            r[0] for r in dst.execute("SELECT name FROM src.sqlite_master WHERE type='table'").fetchall()
        }
        if "repo_state" not in src_tables:
            return None

        src_repo_counts = {
            str(r): int(cnt or 0)
            for r, cnt in dst.execute("SELECT repo, decl_count FROM src.repo_state").fetchall()
        }
        dst_existing_repos = {
            str(r) for (r,) in dst.execute("SELECT repo FROM repo_state").fetchall()
        }
        # Any repo in src.repo_state that wasn't in prev lookup_db must also be treated as changed.
        effective_changed = set(changed_repos) | (set(src_repo_counts.keys()) - dst_existing_repos)
        removed_repos = dst_existing_repos - set(src_repo_counts.keys())
        all_touched = sorted(effective_changed | removed_repos)
        if not all_touched:
            return None

        # Refresh meta, repo_state, and decls_repos
        dst.execute("INSERT OR REPLACE INTO meta SELECT key, value FROM src.meta")
        if snapshot_id:
            dst.execute("INSERT OR REPLACE INTO meta VALUES ('snapshot_id', ?)", (snapshot_id,))
        dst.execute("DELETE FROM repo_state")
        dst.execute(
            "INSERT OR REPLACE INTO repo_state SELECT repo, head_sha, decl_count, files_parsed, updated_at FROM src.repo_state"
        )
        dst.execute("INSERT OR IGNORE INTO decls_repos(repo) SELECT DISTINCT repo FROM src.repo_state WHERE repo != ''")

        # Delete stale rows for touched/removed repos (uses B-tree indexes)
        repo_id_map = {
            str(r): int(rid) for rid, r in dst.execute("SELECT repo_id, repo FROM decls_repos").fetchall()
        }
        touched_rids = [repo_id_map[r] for r in all_touched if r in repo_id_map]
        chunk_sz = 400
        for i in range(0, len(touched_rids), chunk_sz):
            sub = touched_rids[i : i + chunk_sz]
            ph = ",".join("?" for _ in sub)
            dst.execute(f"DELETE FROM decls_index WHERE repo_id IN ({ph})", sub)
        for i in range(0, len(all_touched), chunk_sz):
            sub = all_touched[i : i + chunk_sz]
            ph = ",".join("?" for _ in sub)
            dst.execute(f"DELETE FROM sorry_files WHERE repo IN ({ph})", sub)
            dst.execute(f"DELETE FROM repo_sorry_stats WHERE repo IN ({ph})", sub)

        # Every newly upserted row in src.decls_fts_content for effective_changed has id > max_unchanged_id.
        max_unchanged_id = int(dst.execute("SELECT COALESCE(MAX(decl_rowid), 0) FROM decls_index").fetchone()[0] or 0)

        has_src_idx = "decls_index" in src_tables
        priv_expr = (
            "CASE WHEN COALESCE(di.is_private, 0) = 1 OR instr(' ' || COALESCE(c.c11, '') || ' ', ' private ') > 0 THEN 1 ELSE 0 END"
            if has_src_idx
            else "CASE WHEN instr(' ' || COALESCE(c.c11, '') || ' ', ' private ') > 0 THEN 1 ELSE 0 END"
        )
        join_src_idx = "LEFT JOIN src.decls_index di ON di.decl_rowid = c.id" if has_src_idx else ""

        dst.execute("CREATE TEMP TABLE _inc_changed_repos (repo TEXT PRIMARY KEY)")
        dst.executemany(
            "INSERT OR IGNORE INTO _inc_changed_repos(repo) VALUES (?)",
            [(r,) for r in sorted(effective_changed)],
        )

        t_ins = time.monotonic()
        dst.execute(
            "INSERT INTO decls_index "
            + _DECLS_INDEX_SELECT_SQL.format(
                priv_expr=priv_expr,
                join_src_idx=join_src_idx,
                where_clause="WHERE c.id > ? AND c.c6 IN (SELECT repo FROM _inc_changed_repos)",
            ),
            (max_unchanged_id,),
        )
        dst.execute(
            """
            INSERT OR REPLACE INTO sorry_files (repo, path, sorry_count)
            SELECT c.c6, c.c7, COUNT(*)
            FROM src.decls_fts_content c
            WHERE c.id > ?
              AND c.c6 IN (SELECT repo FROM _inc_changed_repos)
              AND CAST(COALESCE(c.c10, 1) AS INTEGER) = 0
              AND COALESCE(c.c7, '') != ''
            GROUP BY c.c6, c.c7
            """,
            (max_unchanged_id,),
        )
        dst.execute(
            """
            INSERT OR REPLACE INTO repo_sorry_stats (repo, total_decls, sorry_decls, sorry_files)
            SELECT
                r.repo,
                COUNT(*),
                SUM(CASE WHEN di.sorry_free = 0 THEN 1 ELSE 0 END),
                COALESCE((SELECT COUNT(*) FROM sorry_files sf WHERE sf.repo = r.repo), 0)
            FROM decls_index di
            JOIN decls_repos r ON r.repo_id = di.repo_id
            WHERE r.repo IN (SELECT repo FROM _inc_changed_repos)
            GROUP BY r.repo
            """
        )

        # Self-verification: confirm every changed repo matches src.repo_state.decl_count exactly!
        for r in effective_changed:
            expected = src_repo_counts.get(r, 0)
            rid = repo_id_map.get(r)
            actual = (
                int(dst.execute("SELECT COUNT(*) FROM decls_index WHERE repo_id = ?", (rid,)).fetchone()[0] or 0)
                if rid is not None
                else 0
            )
            if actual != expected:
                if progress_cb:
                    print(
                        f"[lookup] Incremental invariant mismatch for {r} (actual={actual} != expected={expected}); "
                        "falling back to full rebuild.",
                        flush=True,
                    )
                return None

        rows_indexed = int(dst.execute("SELECT COUNT(*) FROM decls_index").fetchone()[0] or 0)
        dst.execute("DROP TABLE IF EXISTS _inc_changed_repos")
        dst.execute("INSERT OR REPLACE INTO meta VALUES ('lookup_rows', ?)", (str(rows_indexed),))
        dst.execute("INSERT OR REPLACE INTO meta VALUES ('lookup_built_at_utc', ?)", (utcnow_iso(),))
        dst.commit()
        dst.execute("DETACH DATABASE src")
        dst.execute("PRAGMA optimize")
        dst.commit()
        if progress_cb:
            print(
                f"[lookup] Incremental patch of {len(effective_changed)} repos completed in "
                f"{time.monotonic()-t_ins:.1f}s (total rows={rows_indexed:,})",
                flush=True,
            )
    except sqlite3.Error as exc:
        if progress_cb:
            print(f"[lookup] Incremental update failed ({exc}); falling back to full rebuild.", flush=True)
        return None
    finally:
        dst.close()

    with sqlite3.connect(str(tmp_db), isolation_level=None) as fin:
        fin.execute("PRAGMA journal_mode=DELETE")

    os.replace(tmp_db, dst_db)
    sz = dst_db.stat().st_size
    elapsed = round(time.monotonic() - t0, 2)
    return {
        "lookup_db": str(dst_db),
        "rows_indexed": rows_indexed,
        "size_bytes": sz,
        "lookup_bytes": sz,
        "duration_sec": elapsed,
        "elapsed_sec": elapsed,
        "incremental": True,
        "changed_repos": len(effective_changed),
    }


def build_lookup_sidecar(
    decls_db: Path,
    out_lookup_db: Path,
    *,
    snapshot_id: str | None = None,
    private_overrides: dict[tuple[Any, ...], int] | None = None,
    only_repos: set[str] | None = None,
    prev_lookup_db: Path | None = None,
    changed_repos: set[str] | None = None,
    cache_mib: int | None = None,
    threads: int | None = None,
    progress_cb: Any = None,
) -> dict[str, Any]:
    """Build compact immutable B-tree `lookup.db` using pure-C SQLite `ATTACH + INSERT ... SELECT`.

    When `prev_lookup_db` and `changed_repos` are provided (and schema matches), clones
    `prev_lookup_db` and incrementally patches only the changed repos (~60s instead of ~90m),
    with automatic per-repo row-count verification and fallback to a full rebuild.
    """
    src_db = Path(decls_db).resolve()
    dst_db = Path(out_lookup_db).resolve()
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = dst_db.with_name(f"{dst_db.name}.{os.getpid()}.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    eff_cache_mib = cache_mib
    if eff_cache_mib is None:
        eff_cache_mib = int(os.environ.get("GIGALEAN_BUILD_CACHE_MIB", "512") or "512")
    eff_cache_kib = max(64, min(eff_cache_mib, 16384)) * 1024

    eff_threads = threads
    if eff_threads is None:
        eff_threads = int(os.environ.get("GIGALEAN_BUILD_THREADS", "4") or "4")
    eff_threads = max(0, min(eff_threads, 16))

    t0 = time.monotonic()

    if prev_lookup_db is not None and changed_repos and not only_repos and not private_overrides:
        inc_res = _try_incremental_lookup_sidecar(
            src_db,
            dst_db,
            tmp_db,
            prev_lookup_db,
            set(changed_repos),
            snapshot_id=snapshot_id,
            cache_kib=eff_cache_kib,
            threads=eff_threads,
            progress_cb=progress_cb,
            t0=t0,
        )
        if inc_res is not None:
            return inc_res
        if tmp_db.exists():
            try:
                tmp_db.unlink()
            except OSError:
                pass

    src_ro_uri = src_db.as_uri() + ("?mode=ro&immutable=1" if not Path(f"{src_db}-wal").is_file() else "?mode=ro")
    dst = sqlite3.connect(tmp_db.as_uri() + "?mode=rwc", uri=True)
    rows_indexed = 0
    try:
        dst.execute("PRAGMA page_size=8192")
        dst.execute("PRAGMA journal_mode=OFF")
        dst.execute("PRAGMA synchronous=OFF")
        dst.execute("PRAGMA temp_store=FILE")
        dst.execute(f"PRAGMA cache_size=-{eff_cache_kib}")
        if eff_threads > 0:
            dst.execute(f"PRAGMA threads={eff_threads}")
        dst.executescript(
            """
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE repo_state (
                repo TEXT PRIMARY KEY,
                head_sha TEXT,
                decl_count INTEGER NOT NULL DEFAULT 0,
                files_parsed INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            """
        )
        _create_decls_index_schema(dst, with_indexes=False)
        dst.execute(f"ATTACH DATABASE '{src_ro_uri}' AS src")

        # Copy meta & repo_state directly in C
        dst.execute("INSERT OR REPLACE INTO meta SELECT key, value FROM src.meta")
        if snapshot_id:
            dst.execute("INSERT OR REPLACE INTO meta VALUES ('snapshot_id', ?)", (snapshot_id,))
        src_tables = {
            r[0] for r in dst.execute("SELECT name FROM src.sqlite_master WHERE type='table'").fetchall()
        }
        if "repo_state" in src_tables:
            dst.execute(
                "INSERT OR REPLACE INTO repo_state SELECT repo, head_sha, decl_count, files_parsed, updated_at FROM src.repo_state"
            )
            dst.execute("INSERT OR IGNORE INTO decls_repos(repo) SELECT DISTINCT repo FROM src.repo_state WHERE repo != ''")

        if only_repos:
            dst.executemany("INSERT OR IGNORE INTO decls_repos(repo) VALUES (?)", [(r,) for r in sorted(only_repos)])
            dst.execute("DELETE FROM decls_repos WHERE repo NOT IN (" + ",".join("?" for _ in only_repos) + ")", sorted(only_repos))
        elif "repo_state" not in src_tables:
            dst.execute("INSERT OR IGNORE INTO decls_repos(repo) SELECT DISTINCT c6 FROM src.decls_fts_content WHERE c6 != ''")

        has_src_idx = "decls_index" in src_tables
        priv_expr = (
            "CASE WHEN COALESCE(di.is_private, 0) = 1 OR instr(' ' || COALESCE(c.c11, '') || ' ', ' private ') > 0 THEN 1 ELSE 0 END"
            if has_src_idx
            else "CASE WHEN instr(' ' || COALESCE(c.c11, '') || ' ', ' private ') > 0 THEN 1 ELSE 0 END"
        )
        join_src_idx = "LEFT JOIN src.decls_index di ON di.decl_rowid = c.id" if has_src_idx else ""

        t_ins = time.monotonic()
        dst.execute(
            "INSERT INTO decls_index "
            + _DECLS_INDEX_SELECT_SQL.format(
                priv_expr=priv_expr,
                join_src_idx=join_src_idx,
                where_clause="",
            )
        )
        # Build sorry_files via targeted PK lookups on only sorry_free=0 rows (avoids a 2nd full 170GB scan!)
        dst.execute(
            """
            INSERT OR REPLACE INTO sorry_files (repo, path, sorry_count)
            SELECT c.c6, c.c7, COUNT(*)
            FROM decls_index di
            JOIN src.decls_fts_content c ON c.id = di.decl_rowid
            WHERE di.sorry_free = 0
              AND COALESCE(c.c6, '') != ''
              AND COALESCE(c.c7, '') != ''
            GROUP BY c.c6, c.c7
            """
        )
        # Compute repo_sorry_stats directly from compact decls_index + sorry_files (avoids a 3rd full 170GB scan!)
        dst.execute(
            """
            INSERT OR REPLACE INTO repo_sorry_stats (repo, total_decls, sorry_decls, sorry_files)
            SELECT
                r.repo,
                COUNT(*),
                SUM(CASE WHEN di.sorry_free = 0 THEN 1 ELSE 0 END),
                COALESCE((SELECT COUNT(*) FROM sorry_files sf WHERE sf.repo = r.repo), 0)
            FROM decls_index di
            JOIN decls_repos r ON r.repo_id = di.repo_id
            GROUP BY r.repo
            """
        )
        dst.commit()
        rows_indexed = int(dst.execute("SELECT COUNT(*) FROM decls_index").fetchone()[0] or 0)
        if progress_cb:
            print(
                f"[lookup] Bulk-inserted {rows_indexed:,} rows in {time.monotonic() - t_ins:.1f}s "
                f"({rows_indexed / max(time.monotonic() - t_ins, 0.01):,.0f} rows/sec)",
                flush=True,
            )

        _create_decls_indexes(dst, verbose=bool(progress_cb))

        # Apply exact per-repo private_overrides cleanly via indexed `(repo_id, qualified_name)` lookup
        if private_overrides:
            t_ov = time.monotonic()
            repo_ids = {str(r): int(rid) for rid, r in dst.execute("SELECT repo_id, repo FROM decls_repos").fetchall()}
            by_repo_qname: dict[tuple[int, str], set[tuple[str, int]]] = {}
            for k, val in private_overrides.items():
                if not val or len(k) < 4:
                    continue
                r_s, p_s, lnum, qn = str(k[0]), str(k[1]), int(k[2]), str(k[3])
                rid = repo_ids.get(r_s)
                if rid is not None:
                    by_repo_qname.setdefault((rid, qn), set()).add((p_s, lnum))
            matched_rowids: list[int] = []
            for (rid, qn), loc_set in by_repo_qname.items():
                cand_ids = [
                    int(x[0])
                    for x in dst.execute(
                        "SELECT decl_rowid FROM decls_index WHERE repo_id = ? AND qualified_name = ?",
                        (rid, qn),
                    ).fetchall()
                ]
                if not cand_ids:
                    continue
                ph = ",".join("?" for _ in cand_ids)
                for cid, p_val, l_val in dst.execute(
                    f"SELECT id, c7, c9 FROM src.decls_fts_content WHERE id IN ({ph})",
                    cand_ids,
                ):
                    if (str(p_val or ""), int(l_val or 0)) in loc_set:
                        matched_rowids.append(int(cid))
            if matched_rowids:
                dst.executemany(
                    "UPDATE decls_index SET is_private = 1 WHERE decl_rowid = ?",
                    [(cid,) for cid in matched_rowids],
                )
                dst.commit()
            if progress_cb:
                print(
                    f"[lookup] Applied {len(matched_rowids):,} exact is_private flags in {time.monotonic() - t_ov:.1f}s",
                    flush=True,
                )

        dst.execute("DETACH DATABASE src")
        dst.execute("INSERT OR REPLACE INTO meta VALUES ('lookup_rows', ?)", (str(rows_indexed),))
        dst.execute("INSERT OR REPLACE INTO meta VALUES ('lookup_built_at_utc', ?)", (utcnow_iso(),))
        dst.execute("ANALYZE")
        dst.commit()
    finally:
        dst.close()

    # Ensure DELETE journal mode for strict immutable=1 serving
    with sqlite3.connect(str(tmp_db), isolation_level=None) as fin:
        fin.execute("PRAGMA journal_mode=DELETE")

    os.replace(tmp_db, dst_db)
    sz = dst_db.stat().st_size
    elapsed = round(time.monotonic() - t0, 2)
    return {
        "lookup_db": str(dst_db),
        "rows_indexed": rows_indexed,
        "size_bytes": sz,
        "lookup_bytes": sz,
        "duration_sec": elapsed,
        "elapsed_sec": elapsed,
        "incremental": False,
    }


def init_incremental_decls_db(db_path: Path, *, include_inline_index: bool = True) -> Path:
    """Initialize (or open existing) persistent volume SQLite FTS5 declaration DB."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        _create_decls_schema(conn, include_inline_index=include_inline_index)
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('mode', 'volume')")
        conn.commit()
    finally:
        conn.close()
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
    *,
    skip_inline_index: bool = False,
) -> int:
    """Atomically replace all FTS5 declaration rows for one repo and commit `repo_state` (streaming O(1) RAM)."""
    now = utcnow_iso()
    inserted = 0
    conn = sqlite3.connect(str(db_path), timeout=120.0)
    try:
        conn.execute("PRAGMA synchronous=NORMAL")
        _create_decls_schema(conn, include_inline_index=not skip_inline_index)
        repo_id = _get_or_create_repo_id(conn, repo) if not skip_inline_index else 0
        if conn.execute("SELECT 1 FROM repo_state WHERE repo = ?", (repo,)).fetchone():
            conn.execute(
                "DELETE FROM decls_fts WHERE decls_fts MATCH ? AND repo = ?",
                (_repo_match(repo), repo),
            )
            if not skip_inline_index:
                conn.execute("DELETE FROM decls_index WHERE repo_id = ?", (repo_id,))
                conn.execute("DELETE FROM sorry_files WHERE repo = ?", (repo,))
                conn.execute("DELETE FROM repo_sorry_stats WHERE repo = ?", (repo,))
        next_rowid = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM decls_fts").fetchone()[0] or 0)
        fts_batch: list[tuple[Any, ...]] = []
        idx_batch: list[tuple[Any, ...]] = []
        sorry_by_path: dict[str, int] = {}
        sorry_decls = 0
        for rec in decls:
            next_rowid += 1
            qname = rec.get("n", "")
            kind = rec.get("k", "theorem")
            t_sig = rec.get("t", "")[:360]
            concl = rec.get("c", "")[:240]
            path = rec.get("p", "")
            lnum = int(rec.get("l") or 1)
            sf_val = int(rec.get("sf", 1))
            if not skip_inline_index and sf_val == 0:
                sorry_decls += 1
                if path:
                    sorry_by_path[path] = sorry_by_path.get(path, 0) + 1
            attrs_list = list(rec.get("a") or [])
            is_priv = 1 if (rec.get("priv") or "private" in attrs_list) else 0
            if is_priv and "private" not in attrs_list:
                attrs_list.append("private")
            fts_batch.append(
                (
                    next_rowid,
                    qname,
                    kind,
                    t_sig,
                    concl,
                    extract_op_tokens(t_sig),
                    (rec.get("doc", "") or "")[:120],
                    repo,
                    path,
                    rec.get("d", ""),
                    lnum,
                    sf_val,
                    " ".join(attrs_list),
                )
            )
            if not skip_inline_index:
                idx_batch.append(
                    (
                        next_rowid,
                        repo_id,
                        qname,
                        _short_name(qname),
                        kind,
                        is_priv,
                        extract_conclusion_head(concl),
                        sf_val,
                    )
                )
            if len(fts_batch) >= 10000:
                conn.executemany(
                    "INSERT INTO decls_fts (rowid, name, kind, type_sig, conclusion, op_tokens, doc, repo, path, domain, line, sorry_free, attrs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    fts_batch,
                )
                if not skip_inline_index and idx_batch:
                    conn.executemany(
                        "INSERT INTO decls_index (decl_rowid, repo_id, qualified_name, short_name, kind, is_private, conclusion_head, sorry_free) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        idx_batch,
                    )
                inserted += len(fts_batch)
                fts_batch.clear()
                idx_batch.clear()
        if fts_batch:
            conn.executemany(
                "INSERT INTO decls_fts (rowid, name, kind, type_sig, conclusion, op_tokens, doc, repo, path, domain, line, sorry_free, attrs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                fts_batch,
            )
            if not skip_inline_index and idx_batch:
                conn.executemany(
                    "INSERT INTO decls_index (decl_rowid, repo_id, qualified_name, short_name, kind, is_private, conclusion_head, sorry_free) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    idx_batch,
                )
            inserted += len(fts_batch)
            fts_batch.clear()
            idx_batch.clear()
        if not skip_inline_index:
            if sorry_by_path:
                conn.executemany(
                    "INSERT OR REPLACE INTO sorry_files (repo, path, sorry_count) VALUES (?, ?, ?)",
                    [(repo, p, cnt) for p, cnt in sorry_by_path.items()],
                )
            if inserted > 0:
                conn.execute(
                    "INSERT OR REPLACE INTO repo_sorry_stats (repo, total_decls, sorry_decls, sorry_files) VALUES (?, ?, ?, ?)",
                    (repo, inserted, sorry_decls, len(sorry_by_path)),
                )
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
    finally:
        conn.close()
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
        _create_decls_schema(conn, with_indexes=False)

        decls_dir = repo_root / "index" / "decls"
        fts_batch: list[tuple[Any, ...]] = []
        idx_batch: list[tuple[Any, ...]] = []
        total = 0
        repo_counts: dict[str, int] = {}
        sorry_file_counts: dict[tuple[str, str], int] = {}
        repo_sorry_decls: dict[str, int] = {}
        repo_sorry_paths: dict[str, set[str]] = {}

        if decls_dir.is_dir():
            for shard in sorted(decls_dir.glob("*.jsonl.gz")):
                with gzip.open(shard, "rt", encoding="utf-8") as fh:
                    for line in fh:
                        if not line.strip():
                            continue
                        rec = json.loads(line)
                        total += 1
                        qname = rec.get("n", "")
                        kind = rec.get("k", "theorem")
                        t_sig = rec.get("t", "")[:360]
                        concl = rec.get("c", "")[:240]
                        ops = extract_op_tokens(t_sig)
                        repo_name = rec.get("r", "")
                        path = rec.get("p", "")
                        lnum = int(rec.get("l") or 1)
                        sf_val = int(rec.get("sf", 1))
                        attrs_list = list(rec.get("a") or [])
                        is_priv = 1 if (rec.get("priv") or "private" in attrs_list) else 0
                        if repo_name:
                            repo_counts[repo_name] = repo_counts.get(repo_name, 0) + 1
                            if sf_val == 0:
                                repo_sorry_decls[repo_name] = repo_sorry_decls.get(repo_name, 0) + 1
                                if path:
                                    sorry_file_counts[(repo_name, path)] = sorry_file_counts.get((repo_name, path), 0) + 1
                                    repo_sorry_paths.setdefault(repo_name, set()).add(path)
                        fts_batch.append(
                            (
                                total,
                                qname,
                                kind,
                                t_sig,
                                concl,
                                ops,
                                (rec.get("doc", "") or "")[:120],
                                repo_name,
                                path,
                                rec.get("d", ""),
                                lnum,
                                sf_val,
                                " ".join(attrs_list),
                            )
                        )
                        idx_batch.append(
                            (
                                total,
                                _get_or_create_repo_id(conn, repo_name),
                                qname,
                                _short_name(qname),
                                kind,
                                is_priv,
                                extract_conclusion_head(concl),
                                sf_val,
                            )
                        )
                        if len(fts_batch) >= 5000:
                            conn.executemany(
                                "INSERT INTO decls_fts (rowid, name, kind, type_sig, conclusion, op_tokens, doc, repo, path, domain, line, sorry_free, attrs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                fts_batch,
                            )
                            conn.executemany(
                                "INSERT INTO decls_index (decl_rowid, repo_id, qualified_name, short_name, kind, is_private, conclusion_head, sorry_free) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                idx_batch,
                            )
                            fts_batch.clear()
                            idx_batch.clear()
            if fts_batch:
                conn.executemany(
                    "INSERT INTO decls_fts (rowid, name, kind, type_sig, conclusion, op_tokens, doc, repo, path, domain, line, sorry_free, attrs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    fts_batch,
                )
                conn.executemany(
                    "INSERT INTO decls_index (decl_rowid, repo_id, qualified_name, short_name, kind, is_private, conclusion_head, sorry_free) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    idx_batch,
                )
                fts_batch.clear()
                idx_batch.clear()

        if sorry_file_counts:
            conn.executemany(
                "INSERT OR REPLACE INTO sorry_files (repo, path, sorry_count) VALUES (?, ?, ?)",
                [(r, p, cnt) for (r, p), cnt in sorry_file_counts.items()],
            )
        if repo_counts:
            conn.executemany(
                "INSERT OR REPLACE INTO repo_sorry_stats (repo, total_decls, sorry_decls, sorry_files) VALUES (?, ?, ?, ?)",
                [
                    (r, cnt, repo_sorry_decls.get(r, 0), len(repo_sorry_paths.get(r, ())))
                    for r, cnt in repo_counts.items()
                ],
            )

        _create_decls_indexes(conn)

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


_COARSE_CONCL_HEADS: frozenset[str] = frozenset(
    {
        "eq",
        "eq:+",
        "eq:*",
        "eq:-",
        "eq:/",
        "eq:^",
        "eq:sum",
        "eq:prod",
        "eq:int",
        "ne",
        "le",
        "le:+",
        "le:*",
        "le:^",
        "ge",
        "lt",
        "gt",
        "iff",
        "mem",
        "sub",
    }
)

_FTS_GENERIC_TOKENS: frozenset[str] = frozenset(
    {
        "prop", "type", "sort", "fun", "let", "in", "by", "of", "to", "if", "then", "else",
        "match", "with", "for", "and", "or", "not", "iff", "forall", "exists", "true", "false",
        "nat", "int", "rat", "real", "complex", "bool", "char", "string", "unit", "punit",
        "empty", "pempty", "option", "prod", "sum", "sigma", "psigma", "subtype", "quot",
        "quotient", "set", "fin", "finset", "fintype", "multiset", "list", "array", "vector",
        "matrix", "polynomial", "ring", "field", "group", "monoid", "module", "algebra",
        "linear", "function", "equiv", "hom", "iso", "functor", "category", "measure",
        "filter", "topology", "continuous", "norm", "dist", "abs", "max", "min", "sup", "inf",
        "eq", "le", "lt", "ge", "gt", "ne", "add", "mul", "sub", "div", "pow", "inv", "neg",
        "succ", "pred", "mod", "rem", "zero", "one", "two", "three", "val", "mk", "map", "id",
        "length", "size", "card", "count", "mem", "subset", "union", "inter", "insert", "erase",
        "append", "cons", "nil", "head", "tail", "get", "push", "pop", "fold", "range", "comp",
        "coe", "cast", "simp", "aux", "main", "base", "step", "case", "lemma", "theorem", "def",
        "spec", "sound", "valid", "ok", "good", "bad", "left", "right", "fst", "snd", "inl",
        "inr", "some", "none", "coeff", "compare", "order", "eval", "apply", "check", "state",
        "init", "next", "prev", "start", "end", "first", "last", "index", "data", "info",
        "item", "elem", "node", "edge", "path", "tree", "graph", "input", "output", "target",
        "bounds", "rows", "cols", "test", "proof", "proofs", "verify", "extend", "away",
        "copy", "is", "has", "be", "at", "on", "from", "into", "as", "the", "all", "any",
        "each",
    }
)

_REPO_FTS_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "lean", "lean4", "math", "mathlib", "formal", "formalization", "formalizations",
        "proof", "proofs", "theorem", "theorems", "open", "institute", "research", "group",
        "lab", "labs", "org", "io", "ai", "ml", "project", "projects", "repo", "src", "lib",
        "core", "base", "test", "demo", "example", "examples", "docs", "doc", "paper", "papers",
        "notes", "book", "course", "dev", "main", "of", "in", "on", "for", "and", "to", "by",
        "a", "an", "de", "la", "le", "at", "is", "v1", "v2", "v3", "v4",
        "2022", "2023", "2024", "2025", "2026",
    }
)

_OP_TOKEN_RARITY: dict[str, int] = {
    "opint": 1,
    "opprod": 2,
    "opsum": 3,
    "opdvd": 4,
    "opappend": 5,
    "opinter": 6,
    "opunion": 7,
    "opsub": 8,
    "opmem": 9,
    "opmod": 10,
    "oppow": 11,
    "opdiv": 12,
    "opmul": 13,
    "opadd": 14,
    "opne": 15,
    "opiff": 16,
    "oplt": 17,
    "opgt": 18,
    "opge": 19,
    "ople": 20,
    "opeq": 50,
    "oparrow": 60,
}

_LETTER_ALIAS_GROUPS: dict[str, tuple[str, ...]] = {
    "nat": ("Nat", "ℕ"),
    "ℕ": ("Nat", "ℕ"),
    "int": ("Int", "ℤ"),
    "ℤ": ("Int", "ℤ"),
    "rat": ("Rat", "ℚ"),
    "ℚ": ("Rat", "ℚ"),
    "real": ("Real", "ℝ"),
    "ℝ": ("Real", "ℝ"),
    "complex": ("Complex", "ℂ"),
    "ℂ": ("Complex", "ℂ"),
}


def _rarest_repo_fts_token(repo: str) -> str | None:
    """Pick the single rarest non-stopword FTS5 token from an `owner/repo` string.

    Avoids multi-token FTS5 phrase merges over high-frequency segments like `"the"`, `"math"`,
    or `"lean"` while exact `WHERE repo = ?` enforces strict repository equality.
    """
    raw_parts = [p for p in re.findall(r"[A-Za-z0-9]+", repo) if len(p) >= 3]
    if not raw_parts:
        fallback = [p for p in re.findall(r"[A-Za-z0-9]+", repo) if len(p) >= 2]
        return max(fallback, key=len) if fallback else None
    filtered = [p for p in raw_parts if p.lower() not in _REPO_FTS_STOPWORDS and not (p.isdigit() and len(p) <= 3)]
    cands = filtered or raw_parts

    def _repo_tok_key(tok: str) -> tuple[int, int, int, int]:
        has_alpha = any(c.isalpha() for c in tok)
        has_digit = any(c.isdigit() for c in tok)
        is_alnum_mix = 0 if (has_alpha and has_digit) else 1
        is_allcaps = 0 if (has_alpha and tok.isupper() and len(tok) >= 4) else 1
        is_mixed = 0 if (any(c.isupper() for c in tok[1:]) and any(c.islower() for c in tok)) else 1
        return (is_alnum_mix, is_allcaps, is_mixed, -len(tok))

    return min(cands, key=_repo_tok_key)

_DOT_CALL_RE = re.compile(r"\b[A-Z][A-Za-z0-9_]*\.([a-z_][A-Za-z0-9_']*)\s+((?<![A-Za-z0-9_])_(?![A-Za-z0-9_])|\?[A-Za-z0-9_]+)")
_REV_DOT_RE = re.compile(r"(?<![A-Za-z0-9_])_\.([a-z_][A-Za-z0-9_']*)")


def _pattern_to_regex(pattern: str, *, strict_metavars: bool = False, normalize_aliases: bool = False) -> re.Pattern[str]:
    """Compile a Loogle wildcard pattern (`_`, `?a`, `?x`) into a regex over normalized Lean types.

    When `strict_metavars=True`, repeated metavariables like `?a + ?b = ?b + ?a` require true
    backreference unification (`(?P=mv1)`). When `strict_metavars=False`, falls back to `.+?`
    so slight binder/parenthesis variations still match at lower rank.
    """
    norm = normalize_lean_aliases(pattern) if normalize_aliases else normalize_lean_expr(pattern)
    # Collapse consecutive standalone `_` wildcards (including before `)`) to prevent ReDoS backtracking.
    norm = re.sub(r"(?<![A-Za-z0-9_])_(?![A-Za-z0-9_])(?:\s+(?<![A-Za-z0-9_])_(?![A-Za-z0-9_]))+", "_", norm).strip()
    # Tokenize into metavariables (?ident), wildcards (_), operators/punctuation, identifiers, whitespace
    token_re = re.compile(r"\?[A-Za-z0-9_]+|(?<![A-Za-z0-9_])_(?![A-Za-z0-9_])|[A-Za-z0-9_'.]+|\s+|.")
    parts: list[str] = []
    seen_vars: dict[str, str] = {}
    group_counter = 0

    def _ends_with_wildcard_ignoring_opt_parens(p_list: list[str]) -> bool:
        for tok_p in reversed(p_list):
            if tok_p in (r"\s*", r"\s*\(?\s*", r"\s*\)?\s*"):
                continue
            return tok_p == r".+?"
        return False

    for m in token_re.finditer(norm):
        tok = m.group(0)
        if tok.isspace():
            if not (parts and parts[-1] == r"\s*"):
                parts.append(r"\s*")
        elif tok == "_":
            # Avoid back-to-back `.+?` tokens even across optional `(` / `)` or spaces (prevents exponential ReDoS).
            if _ends_with_wildcard_ignoring_opt_parens(parts):
                continue
            parts.append(r".+?")
        elif tok.startswith("?"):
            if tok in seen_vars:
                parts.append(seen_vars[tok] if strict_metavars else f"(?:{seen_vars[tok]}|.+?)")
            else:
                group_counter += 1
                gname = f"mv{group_counter}"
                seen_vars[tok] = f"(?P={gname})"
                # Exclude leading/trailing spaces inside metavar captures so `(?a + ?b = ?b + ?a)`
                # captures `a` and `b` cleanly without swallowing surrounding spaces.
                parts.append(f"(?P<{gname}>[^\\s,:=()\\[\\]{{}}](?:[^,:=()\\[\\]{{}}]*?[^\\s,:=()\\[\\]{{}}])?)")
        elif tok in ("(", ")"):
            # Parentheses are optional in surface Lean syntax (e.g. `(?a → ?b)` vs `α → β`)
            parts.append(r"\s*" + re.escape(tok) + r"?\s*")
        else:
            parts.append(re.escape(tok))

    regex_str = "".join(parts)
    return re.compile(regex_str, re.IGNORECASE)


def _compile_pattern_spec(pattern: str) -> dict[str, Any]:
    """Compile a Loogle pattern into strict, relaxed, alias-normalized, and dot-notation matchers."""
    has_repeated_mv = False
    mvs = re.findall(r"\?[A-Za-z0-9_]+", pattern)
    if len(mvs) > len(set(mvs)):
        has_repeated_mv = True

    strict_rx = _pattern_to_regex(pattern, strict_metavars=True, normalize_aliases=False)
    relaxed_rx = (
        _pattern_to_regex(pattern, strict_metavars=False, normalize_aliases=False)
        if has_repeated_mv
        else strict_rx
    )
    alias_strict_rx = _pattern_to_regex(pattern, strict_metavars=True, normalize_aliases=True)
    alias_relaxed_rx = (
        _pattern_to_regex(pattern, strict_metavars=False, normalize_aliases=True)
        if has_repeated_mv
        else alias_strict_rx
    )

    dot_strict_rxs: list[re.Pattern[str]] = []
    dot_rxs: list[re.Pattern[str]] = []
    norm = normalize_lean_aliases(pattern)
    if _DOT_CALL_RE.search(norm):
        dot_form = _DOT_CALL_RE.sub(r"\2.\1", norm)
        if dot_form != norm:
            if has_repeated_mv:
                dot_strict_rxs.append(_pattern_to_regex(dot_form, strict_metavars=True, normalize_aliases=True))
            dot_rxs.append(_pattern_to_regex(dot_form, strict_metavars=False, normalize_aliases=True))
    if _REV_DOT_RE.search(norm):
        rev_form = _REV_DOT_RE.sub(r".\1 _", norm)
        if rev_form != norm:
            dot_rxs.append(_pattern_to_regex(rev_form, strict_metavars=False, normalize_aliases=True))

    return {
        "raw": pattern,
        "has_repeated_mv": has_repeated_mv,
        "strict": strict_rx,
        "relaxed": relaxed_rx,
        "alias_strict": alias_strict_rx,
        "alias_relaxed": alias_relaxed_rx,
        "dot_strict_rxs": dot_strict_rxs,
        "dot_rxs": dot_rxs,
    }


def _match_pattern_spec(spec: dict[str, Any] | re.Pattern[str], raw_text: str, alias_text: str) -> float | None:
    """Match a compiled pattern spec against raw and alias-normalized text, returning match quality score."""
    if isinstance(spec, re.Pattern):
        return 3.5 if (raw_text and spec.search(raw_text)) else None
    if not raw_text and not alias_text:
        return None
    if raw_text and spec["strict"].search(raw_text):
        return 5.0 if spec["has_repeated_mv"] else 4.0
    if alias_text and spec["alias_strict"].search(alias_text):
        return 4.5 if spec["has_repeated_mv"] else 3.8
    for drx in spec.get("dot_strict_rxs") or ():
        if (alias_text and drx.search(alias_text)) or (raw_text and drx.search(raw_text)):
            return 4.4
    for drx in spec["dot_rxs"]:
        if (alias_text and drx.search(alias_text)) or (raw_text and drx.search(raw_text)):
            return 2.2 if spec["has_repeated_mv"] else 3.6
    if spec["has_repeated_mv"]:
        if raw_text and spec["relaxed"].search(raw_text):
            return 2.0
        if alias_text and spec["alias_relaxed"].search(alias_text):
            return 1.8
    return None


def _has_token_boundary(needle: str, haystack: str) -> bool:
    """True when `needle` appears in `haystack` bounded by non-alphanumerics (treating `_` and `.` as boundaries)."""
    if not needle or needle not in haystack:
        return False
    return bool(re.search(rf"(?:^|[^a-z0-9]){re.escape(needle)}(?:$|[^a-z0-9])", haystack))


def _match_parsed_query(
    rec: dict[str, Any],
    parsed: dict[str, Any],
    compiled_concl: list[Any],
    compiled_type: list[Any],
) -> float | None:
    """Verify candidate declaration against all Loogle clauses; return match score or None."""
    name = rec["name"]
    name_low = name.lower()
    type_sig = rec["type_sig"]
    type_low = type_sig.lower()
    concl = rec["conclusion"]
    alias_type = normalize_lean_aliases(type_sig) if type_sig else ""
    alias_type_low = alias_type.lower()
    alias_concl = normalize_lean_aliases(concl) if concl else ""
    score = 0.0

    for sub in parsed["name_substrings"]:
        sl = sub.lower()
        if sl not in name_low:
            return None
        score += 4.0 if name_low.endswith("." + sl) or name_low == sl else 2.5

    for const in parsed["constants"]:
        cl = const.lower()
        cl_alias = normalize_lean_aliases(const).lower()
        short = cl.rsplit(".", 1)[-1]
        prefix = cl.rsplit(".", 1)[0] if "." in cl else ""
        if cl == name_low or name_low.endswith("." + cl):
            score += 3.5
        elif _has_token_boundary(cl, name_low) or _has_token_boundary(cl, type_low) or _has_token_boundary(cl_alias, alias_type_low):
            score += 2.6
        elif cl in name_low or cl in type_low or (cl_alias and cl_alias in alias_type_low):
            score += 2.0
        elif prefix and f".{short}" in alias_type_low and (_has_token_boundary(prefix, alias_type_low) or _has_token_boundary(prefix, name_low)):
            # Lean 4 dot-notation equivalence: `List.map` matches `(l : List α) : l.map f`
            score += 2.2
        elif _has_token_boundary(short, alias_type_low) or _has_token_boundary(short, name_low):
            score += 1.6
        elif len(short) >= 4 and (short in type_low or short in name_low):
            # CamelCase fragment fallback (e.g. `StepMat` inside `pivotStepMat`), avoiding 2-char noise
            score += 1.0
        else:
            return None

    for spec in compiled_concl:
        sc = _match_pattern_spec(spec, concl, alias_concl)
        if sc is None:
            return None
        score += sc

    for spec in compiled_type:
        sc = _match_pattern_spec(spec, type_sig, alias_type)
        if sc is None:
            return None
        score += sc * 0.85

    if rec.get("sorry_free", True):
        score += 0.5
    return score


def _fts_quote(tok: str) -> str:
    return '"' + tok.replace('"', '""') + '"'


def _fts_col_term(
    col_prefix: str,
    tok: str,
    *,
    prefix_wild: bool = False,
    expand_aliases: bool = True,
) -> str:
    low = tok.lower()
    if expand_aliases and not prefix_wild and " " not in tok and low in _LETTER_ALIAS_GROUPS:
        alts = _LETTER_ALIAS_GROUPS[low]
        return "(" + " OR ".join(f"{col_prefix}{_fts_quote(a)}" for a in alts) + ")"
    return f"{col_prefix}{_fts_quote(tok)}*" if prefix_wild else f"{col_prefix}{_fts_quote(tok)}"


def _best_non_single_char_runs(parts: list[str], *, max_words: int = 4) -> list[str]:
    """Return the most selective contiguous run of `len >= 2` tokens (avoiding 1-char FTS5 storms)."""
    runs: list[list[str]] = []
    cur: list[str] = []
    for p in parts:
        if len(p) >= 2:
            cur.append(p)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    if not runs:
        return parts[:max_words]
    best = max(
        runs,
        key=lambda r: (
            any(w.lower() not in _FTS_GENERIC_TOKENS for w in r),
            any(any(c.isalpha() for c in w) and any(c.isdigit() for c in w) for w in r),
            max(len(w) for w in r),
            len(r),
        ),
    )
    if len(best) <= max_words:
        return best
    # Center a `max_words` window around the rarest token in the run
    best_idx = min(range(len(best)), key=lambda i: _token_selectivity_key(best[i]))
    start = max(0, min(best_idx - max_words // 2, len(best) - max_words))
    return best[start : start + max_words]


def _fts_phrase_for_substr(sub: str, *, prefix_wild: bool = False) -> str | None:
    parts = re.findall(r"[A-Za-z0-9ℕℤℚℝℂ]+", sub)
    if not parts:
        return None
    chosen = _best_non_single_char_runs(parts, max_words=4)
    phrase = " ".join(chosen)
    if prefix_wild:
        # Never emit a trailing wildcard on a <3 char token (e.g. `"b"*`, `"1"*`, `"re"*`).
        if len(chosen[-1]) < 3:
            return None
        return f"name : {_fts_quote(phrase)}*"
    return f"name : {_fts_quote(phrase)}"


def _is_rare_fts_token(tok: str, *, is_phrase: bool = False) -> bool:
    """True when an FTS5 token or phrase is genuinely selective (not a ubiquitous Lean/Mathlib word)."""
    if is_phrase:
        words = tok.split()
        if not words:
            return False
        if any(any(c.isdigit() for c in w) for w in words) and any(len(w) >= 2 for w in words):
            return True
        if any(w.lower() not in _FTS_GENERIC_TOKENS and len(w) >= 3 for w in words):
            return True
        return len(words) >= 3 and sum(len(w) for w in words) >= 10
    low = tok.lower()
    if low in _FTS_GENERIC_TOKENS:
        return False
    has_alpha = any(c.isalpha() for c in tok)
    has_digit = any(c.isdigit() for c in tok)
    if has_alpha and has_digit and len(tok) >= 3:
        return True
    if tok.isdigit():
        return len(tok) >= 4
    return len(tok) >= 3


def _token_selectivity_key(
    tok: str,
    *,
    is_leaf: bool = False,
    is_phrase: bool = False,
) -> tuple[int, int, int, int, int, int]:
    """Sort tokens from rarest/most selective to most frequent for 247M-row SQLite FTS5.

    Priority order:
      1. Rare (non-generic) tokens ahead of ubiquitous Mathlib/Lean words.
      2. Multi-part snake_case phrases containing digits (e.g. `"act 1975 93"`).
      3. Alphanumeric tokens containing BOTH letters & digits (e.g. `output10618`, `R5WCrossJoin`).
      4. Leaf/rightmost dotted segments ahead of namespace prefixes (`output10618` > `InitECandidate`).
      5. MixedCase domain identifiers (`maskedReadout`, `ReverseBraided`, `bdNorm`) & longer tokens.
    """
    is_generic = 0 if _is_rare_fts_token(tok, is_phrase=is_phrase) else 1
    has_alpha = any(c.isalpha() for c in tok)
    has_digit = any(c.isdigit() for c in tok)
    is_digit_phrase = 0 if (is_phrase and has_digit) else 1
    is_alnum_mix = 0 if ((not is_phrase) and has_alpha and has_digit) else 1
    leaf_rank = 0 if is_leaf else 1
    has_mixed_case = 0 if (any(c.isupper() for c in tok) and any(c.islower() for c in tok)) else 1
    return (is_generic, is_digit_phrase, is_alnum_mix, leaf_rank, has_mixed_case, -len(tok))


def _segment_to_fts_tokens(seg: str, *, is_leaf: bool) -> list[tuple[str, bool, bool]]:
    """Extract `(token_or_phrase, is_leaf, is_phrase)` candidates from one Lean identifier segment.

    Preserves snake_case identifiers (e.g. `act_1975_93`, `events_near_clock`) as clean FTS5
    adjacent phrases with 1-char noise tokens stripped, plus individual rare sub-tokens.
    """
    parts = re.findall(r"[A-Za-z0-9ℕℤℚℝℂ]+", seg)
    if not parts:
        return []
    out: list[tuple[str, bool, bool]] = []
    if len(parts) == 1:
        p = parts[0]
        if len(p) >= 2 or p in _LETTER_ALIAS_GROUPS:
            out.append((p, is_leaf, False))
        return out

    run = _best_non_single_char_runs(parts, max_words=4)
    if len(run) >= 2:
        phrase = " ".join(run)
        if sum(len(w) for w in run) >= 4:
            out.append((phrase, is_leaf, True))
    elif len(run) == 1 and (len(run[0]) >= 3 or (run[0].isdigit() and len(run[0]) >= 4)):
        out.append((run[0], is_leaf, False))

    for p in parts:
        if _is_rare_fts_token(p, is_phrase=False) and (len(p) >= 4 or (any(c.isalpha() for c in p) and any(c.isdigit() for c in p))):
            out.append((p, is_leaf, False))
    return out


def _extract_pattern_tokens_detailed(pat: str) -> tuple[list[tuple[str, str, bool, bool]], list[str]]:
    """Extract `(scope, token_or_phrase, is_leaf, is_phrase)` entries and rarity-sorted op_tokens.

    Handles full multi-dot chains (`A.B.C.output10618`) so only the rightmost leaf is tagged
    `is_leaf=True, scope="concl"` while namespace prefixes are tagged `is_leaf=False, scope="any"`,
    preserving Lean 4 dot-notation matching (`x.method` vs `Namespace.method x`).
    """
    stripped = re.sub(r"\?[A-Za-z0-9_]+", " ", pat)
    scoped: list[tuple[str, str, bool, bool]] = []
    seen: set[tuple[str, str, bool]] = set()

    def _add(scope: str, tok: str, is_leaf: bool, is_phrase: bool) -> None:
        k = (scope, tok.lower(), is_phrase)
        if k not in seen:
            seen.add(k)
            scoped.append((scope, tok, is_leaf, is_phrase))

    dotted_spans: list[tuple[int, int]] = []
    for m in re.finditer(
        r"\b([A-Za-zℕℤℚℝℂ][A-Za-z0-9_ℕℤℚℝℂ]*(?:\.[A-Za-zℕℤℚℝℂ][A-Za-z0-9_ℕℤℚℝℂ]*)+)\b",
        stripped,
    ):
        dotted_spans.append((m.start(), m.end()))
        chain = m.group(1).split(".")
        leaf = chain[-1]
        for tok, il, ip in _segment_to_fts_tokens(leaf, is_leaf=True):
            _add("concl", tok, il, ip)
        for pref in chain[:-1]:
            for tok, il, ip in _segment_to_fts_tokens(pref, is_leaf=False):
                _add("any", tok, il, ip)

    chars = list(stripped)
    for st, en in dotted_spans:
        for idx in range(st, en):
            chars[idx] = " "
    rest = "".join(chars)
    for m in re.findall(r"[A-Za-zℕℤℚℝℂ][A-Za-z0-9_ℕℤℚℝℂ]*|\b[0-9]{4,}\b", rest):
        cleaned = m.strip("_")
        if not cleaned:
            continue
        for tok, il, ip in _segment_to_fts_tokens(cleaned, is_leaf=True):
            _add("concl", tok, il, ip)

    op_toks = sorted(
        dict.fromkeys(extract_op_tokens(pat).split()),
        key=lambda op: _OP_TOKEN_RARITY.get(op, 30),
    )
    return scoped, op_toks


def _extract_pattern_tokens(pat: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Backwards-compatible wrapper returning `(scope, token)` pairs and op_tokens."""
    detailed, op_toks = _extract_pattern_tokens_detailed(pat)
    return [(s, t) for s, t, _, _ in detailed], op_toks


def _query_has_selective_identifiers(parsed: dict[str, Any]) -> bool:
    """True when query has concrete non-generic identifiers that narrow FTS5 far better than coarse B-tree heads."""
    if parsed["name_substrings"] or parsed["constants"]:
        return True
    for pat in parsed["conclusion_patterns"] + parsed["type_patterns"]:
        detailed, _ = _extract_pattern_tokens_detailed(pat)
        for _, tok, _, is_phrase in detailed:
            if _is_rare_fts_token(tok, is_phrase=is_phrase):
                return True
        if len(detailed) >= 2:
            return True
    return False


def _build_fts_narrowing_plan(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """Build ordered SQLite FTS5 narrowing stages tuned for 247M+ declaration scale.

    Core FTS5 performance invariant: intersecting a rare posting list (3-50 rows at high rowid)
    with a dense posting list (`op_tokens : "opeq"`, `kind : "theorem"`, `repo : "the-..."`,
    or `Complex OR ℂ`) forces SQLite FTS5 to linearly scan tens of millions of docids.
    Therefore, whenever >=1 genuinely rare identifier exists:
      - Stage 1 (`single_rare`): queries ONLY the single rarest token/phrase (0-20 ms; if
        exhausted, every matching row in the entire 247M corpus is already retrieved!).
      - Stage 2 (`conjunction`): only runs if Stage 1 hit `cap` (not exhausted) or yielded 0 hits,
        adding at most ONE second selective term (still no `op_tokens : "opeq"` or alias ORs).
      - Stage 3 (`relaxed_rare` / `prefix`): only runs if Stages 1-2 yielded 0 verified hits.
    """
    stages: list[dict[str, Any]] = []
    seen_exprs: set[str] = set()

    def _add_stage(parts: list[str], *, kind: str, has_rare: bool) -> None:
        clean = [p for p in parts if p]
        if not clean:
            return
        expr = " AND ".join(clean[:4])
        if expr not in seen_exprs:
            seen_exprs.add(expr)
            stages.append({"expr": expr, "kind": kind, "has_rare": has_rare})

    # Pure name_substrings query: ALWAYS scope strictly to `name :`, no 1-char tokens, prefix only on 0 hits
    if (
        parsed["name_substrings"]
        and not parsed["constants"]
        and not parsed["conclusion_patterns"]
        and not parsed["type_patterns"]
    ):
        exact_parts = [_fts_phrase_for_substr(s, prefix_wild=False) for s in parsed["name_substrings"]]
        has_rare_name = any(
            _is_rare_fts_token(" ".join(_best_non_single_char_runs(re.findall(r"[A-Za-z0-9ℕℤℚℝℂ]+", s))), is_phrase=("_" in s))
            for s in parsed["name_substrings"]
        )
        _add_stage([p for p in exact_parts if p], kind="exact_name", has_rare=has_rare_name)
        pref_parts = [_fts_phrase_for_substr(s, prefix_wild=True) for s in parsed["name_substrings"]]
        if all(pref_parts):
            _add_stage([p for p in pref_parts if p], kind="prefix", has_rare=has_rare_name)
        return stages

    name_exact: list[str] = []
    name_prefix: list[str] = []
    for sub in parsed["name_substrings"]:
        ep = _fts_phrase_for_substr(sub, prefix_wild=False)
        pp = _fts_phrase_for_substr(sub, prefix_wild=True)
        if ep:
            name_exact.append(ep)
        if pp:
            name_prefix.append(pp)

    # Collect (scope, token, is_leaf, is_phrase, source) across constants + conclusion/type patterns
    ident_entries: list[tuple[str, str, bool, bool, str]] = []
    seen_ident: dict[tuple[str, bool], int] = {}

    def _scope_rank(sc: str) -> int:
        return {"concl": 0, "type": 1, "any": 2}.get(sc, 3)

    def _record_ident(scope: str, tok: str, is_leaf: bool, is_phrase: bool, source: str) -> None:
        key = (tok.lower(), is_phrase)
        if key in seen_ident:
            idx = seen_ident[key]
            old_sc, old_tok, old_leaf, old_ph, old_src = ident_entries[idx]
            # Prefer narrower scope (`concl` > `type` > `any`) and `is_leaf=True`
            if _scope_rank(scope) < _scope_rank(old_sc) or (is_leaf and not old_leaf):
                ident_entries[idx] = (
                    scope if _scope_rank(scope) <= _scope_rank(old_sc) else old_sc,
                    old_tok,
                    is_leaf or old_leaf,
                    old_ph,
                    old_src,
                )
            return
        seen_ident[key] = len(ident_entries)
        ident_entries.append((scope, tok, is_leaf, is_phrase, source))

    for const in parsed["constants"]:
        chain = [c for c in const.split(".") if c]
        if not chain:
            continue
        for idx, seg in enumerate(chain):
            is_leaf = idx == len(chain) - 1
            for tok, il, ip in _segment_to_fts_tokens(seg, is_leaf=is_leaf):
                _record_ident("any", tok, il, ip, "const")

    pat_ops: list[str] = []
    seen_op: set[str] = set()
    for is_type, pat in [(False, p) for p in parsed["conclusion_patterns"]] + [(True, p) for p in parsed["type_patterns"]]:
        detailed, ops = _extract_pattern_tokens_detailed(pat)
        for scope, tok, is_leaf, is_phrase in detailed:
            eff_scope = "type" if is_type else scope
            _record_ident(eff_scope, tok, is_leaf, is_phrase, "pat")
        for op in ops:
            if op not in seen_op:
                seen_op.add(op)
                pat_ops.append(op)
    pat_ops.sort(key=lambda op: _OP_TOKEN_RARITY.get(op, 30))

    ident_entries.sort(key=lambda e: _token_selectivity_key(e[1], is_leaf=e[2], is_phrase=e[3]))
    rare_idents = [e for e in ident_entries if _is_rare_fts_token(e[1], is_phrase=e[3])]
    generic_idents = [e for e in ident_entries if not _is_rare_fts_token(e[1], is_phrase=e[3])]

    def _scope_prefix(scope: str) -> str:
        if scope == "concl":
            return "conclusion : "
        if scope == "type":
            return "{type_sig conclusion} : "
        return "{name type_sig conclusion} : "

    def _distinct_from(e1: tuple[str, str, bool, bool, str], e2: tuple[str, str, bool, bool, str]) -> bool:
        t1, t2 = e1[1].lower(), e2[1].lower()
        return t1 != t2 and (t1 not in t2.split()) and (t2 not in t1.split())

    if rare_idents:
        best = rare_idents[0]
        best_term = _fts_col_term(_scope_prefix(best[0]), best[1], prefix_wild=False, expand_aliases=False)
        # Stage 1: SINGLE RAREST TOKEN ALONE — zero FTS5 posting-list merge overhead!
        _add_stage([best_term], kind="single_rare", has_rare=True)

        # Stage 2: Conjunction with at most ONE second selective term (only if Stage 1 wasn't exhausted!)
        second_term: str | None = None
        second_rare = next((e for e in rare_idents[1:] if _distinct_from(best, e)), None)
        if second_rare is not None:
            second_term = _fts_col_term(_scope_prefix(second_rare[0]), second_rare[1], prefix_wild=False, expand_aliases=False)
        elif name_exact:
            # Prefer a complete non-truncated first segment when a name substring has `_`
            sub_toks = re.findall(r"[A-Za-z0-9ℕℤℚℝℂ]+", parsed["name_substrings"][0])
            if len(sub_toks) >= 2 and len(sub_toks[0]) >= 3:
                second_term = f'name : {_fts_quote(sub_toks[0])}'
            else:
                second_term = name_exact[0]
        elif generic_idents:
            g0 = generic_idents[0]
            second_term = _fts_col_term(_scope_prefix(g0[0]), g0[1], prefix_wild=False, expand_aliases=False)
        elif pat_ops and _OP_TOKEN_RARITY.get(pat_ops[0], 30) <= 15:
            second_term = f'op_tokens : "{pat_ops[0]}"'

        if second_term:
            _add_stage([best_term, second_term], kind="conjunction", has_rare=True)

        # Stage 3 (0-hits fallback only): try widened column scope, alternate rare token, or safe prefix
        if best[0] != "any":
            wide_best = _fts_col_term("{name type_sig conclusion} : ", best[1], prefix_wild=False, expand_aliases=False)
            _add_stage([wide_best], kind="prefix", has_rare=True)
        elif second_rare is not None:
            alt_term = _fts_col_term("{name type_sig conclusion} : ", second_rare[1], prefix_wild=False, expand_aliases=False)
            _add_stage([alt_term], kind="prefix", has_rare=True)
        elif (not best[3]) and len(best[1]) >= 5:
            pref_best = _fts_col_term("{name type_sig conclusion} : ", best[1], prefix_wild=True, expand_aliases=False)
            _add_stage([pref_best], kind="prefix", has_rare=True)
        return stages

    # No rare identifiers (only generic Mathlib/Lean tokens, name substrings, and/or op_tokens)
    s1_parts: list[str] = []
    if name_exact:
        s1_parts.append(name_exact[0])
    expand_gen = (not name_exact) and len(generic_idents) <= 2
    for g in generic_idents[:2]:
        s1_parts.append(_fts_col_term(_scope_prefix(g[0]), g[1], prefix_wild=False, expand_aliases=expand_gen))
    # Only include rarer op_tokens (`opsum`, `opappend`, `oppow`, `opmul`, `opadd`); skip `opeq` if any other token exists!
    if pat_ops:
        if not s1_parts:
            s1_parts.append(f'op_tokens : "{pat_ops[0]}"')
        elif _OP_TOKEN_RARITY.get(pat_ops[0], 30) <= 15:
            s1_parts.append(f'op_tokens : "{pat_ops[0]}"')
    _add_stage(s1_parts, kind="conjunction", has_rare=False)

    # Stage 2 (0-hits fallback only): prefix name_substring or wider column scope on generic ident
    s2_parts: list[str] = []
    if name_prefix:
        s2_parts.append(name_prefix[0])
    if generic_idents:
        g0 = generic_idents[0]
        s2_parts.append(_fts_col_term("{name type_sig conclusion} : ", g0[1], prefix_wild=False, expand_aliases=True))
    elif not s2_parts and pat_ops:
        s2_parts.append(f'op_tokens : "{pat_ops[0]}"')
    _add_stage(s2_parts, kind="prefix", has_rare=False)

    return stages


def _build_fts_narrowing_stages(parsed: dict[str, Any]) -> list[str]:
    """Return ordered FTS5 narrowing expressions from highest selectivity to relaxed fallbacks."""
    return [st["expr"] for st in _build_fts_narrowing_plan(parsed)]


def _build_fts_narrowing_expr(parsed: dict[str, Any]) -> str | None:
    """Return primary FTS5 narrowing expression (Stage 1) for backwards compatibility."""
    stages = _build_fts_narrowing_stages(parsed)
    return stages[0] if stages else None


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
                "source_header": _format_source_header("declaration", str(item.get("name") or ""), type_str),
                "is_private": False,
                "conclusion": extract_conclusion(type_str),
                "doc": item.get("doc") or "",
                "module": mod,
                "repo": repo,
                "path": rel_path,
                "domain": "tactics-meta-infrastructure" if root_pkg in ("Init", "Lean", "Std", "Batteries") else "formalized-papers-general",
                "line": None,
                "head_sha": None,
                "commit_sha": None,
                "lean_toolchain": None,
                "snapshot_id": None,
                "pinned": False,
                "decl_id": None,
                "module_inferred": False,
                "sorry_scan_scope": "unavailable",
                "transitive_status": "unknown",
                "sorry_free": True,
                "attributes": [],
                "url": blob_url,
                "source": "loogle_olean",
                "type_match_mode": "loogle_upstream",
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


def _register_decls_sqlite_fns(conn: sqlite3.Connection) -> None:
    conn.create_function("contextual_domain", 2, contextual_domain, deterministic=True)


def _prefix_upper_bound(prefix: str) -> str:
    """Compute exclusive lexicographical upper bound for COLLATE NOCASE B-tree prefix range scans."""
    low = prefix.lower()
    return low[:-1] + chr(ord(low[-1]) + 1) if low else "\uffff"


class GigaLeanLoogleEngine:
    """Lock-free, B-tree + FTS5 Lean 4 declaration & type-signature search engine."""

    def __init__(
        self,
        repo_root: Path | str,
        *,
        db_path: Path | str | None = None,
        snapshot_manager: SnapshotManager | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self._configured_db_path = resolve_decls_db_path(self.repo_root, db_path)
        self.db_path = self._configured_db_path
        self._repos_by_name: dict[str, dict[str, Any]] | None = None
        self._catalog_version: tuple[int, int] | None = None
        self._catalog_lock = threading.Lock()
        self._row_hints: OrderedDict[DeclKey, int] = OrderedDict()
        self._hint_lock = threading.Lock()
        self._repo_sorry_cache: tuple[str, dict[str, dict[str, Any]]] | None = None
        self._db_ensured_sig: tuple[int, int, int] | None = None
        self._ensure_lock = threading.Lock()
        self.paper_resolver = PaperLinkResolver(self.repo_root)
        self.snapshots = snapshot_manager or SnapshotManager(
            self.repo_root,
            decls_db_path=self.db_path,
            register_decls_fns=_register_decls_sqlite_fns,
        )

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

    def _configured_sig(self) -> tuple[int, int, int] | None:
        try:
            st = self._configured_db_path.stat()
            return (st.st_ino, st.st_size, st.st_mtime_ns)
        except OSError:
            return None

    def ensure_db(self, *, force: bool = False) -> Path:
        cur_sig = self._configured_sig()
        if not force and self._db_ensured_sig is not None and cur_sig == self._db_ensured_sig and self.db_path.is_file():
            return self.db_path
        with self._ensure_lock:
            cur_sig = self._configured_sig()
            if not force and self._db_ensured_sig is not None and cur_sig == self._db_ensured_sig and self.db_path.is_file():
                return self.db_path
            if not force:
                # Blue/green snapshot swaps prune older snapshots/<old>/decls.db paths while
                # snapshots/current points cleanly to the newly activated read-only snapshot.
                active_decls = self.snapshots._resolve_paths()[0]
                if (
                    active_decls is not None
                    and active_decls.is_file()
                    and active_decls != self._configured_db_path
                    and (cur_sig is None or active_decls.parent.parent.name == "snapshots")
                ):
                    self._configured_db_path = active_decls
                    self.db_path = active_decls
                    self._db_ensured_sig = self._configured_sig()
                    self.snapshots._explicit_decls_db = active_decls
                    return active_decls
            resolved = build_decls_sqlite_fts(self.repo_root, self._configured_db_path, force=force)
            self.db_path = resolved
            self._db_ensured_sig = self._configured_sig()
            self.snapshots._explicit_decls_db = resolved
            if force:
                self.snapshots.get_active(force_reload=True)
            return resolved

    def _fetch_content_by_rowids(
        self,
        handle: SnapshotHandle,
        rowids: list[int],
        priv_by_rowid: dict[int, int] | None = None,
    ) -> list[tuple[Any, ...]]:
        """Fetch full declaration columns from `decls_fts_content` by integer PRIMARY KEY in O(k log N)."""
        if not rowids or handle.decls_pool is None:
            return []
        priv_map = priv_by_rowid or {}
        by_id: dict[int, tuple[Any, ...]] = {}
        with handle.decls_pool.acquire() as conn:
            # SQLite variable limit safety: chunk at 900 ids
            for off in range(0, len(rowids), 900):
                chunk = rowids[off : off + 900]
                placeholders = ",".join("?" for _ in chunk)
                sql = (
                    "SELECT c0, c1, c2, c3, c5, c6, c7, c8, c9, c10, c11, id "
                    f"FROM decls_fts_content WHERE id IN ({placeholders})"
                )
                for r in conn.execute(sql, chunk):
                    rid = int(r[11])
                    by_id[rid] = (*r, priv_map.get(rid))
        return [by_id[rid] for rid in rowids if rid in by_id]

    def _materialize_hit(
        self,
        row: tuple[Any, ...],
        handle: SnapshotHandle,
        repo_map: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        # row tuple: (name, kind, type_sig, conclusion, doc, repo, path, domain, line, sorry_free, attrs, rowid[, is_private])
        attrs = [a for a in (row[10] or "").split() if a]
        explicit_priv = row[12] if len(row) > 12 else None
        is_priv = _infer_is_private(explicit_priv, attrs, str(row[6] or ""), str(row[0] or ""))
        repo_name = str(row[5] or "")
        path_str = str(row[6] or "")
        name_str = str(row[0] or "")
        kind_str = str(row[1] or "theorem")
        type_sig = str(row[2] or "")
        line_num = int(row[8]) if row[8] else None
        rmeta = repo_map.get(repo_name, {})
        sha = handle.indexed_commit_sha_for(repo_name)
        toolchain = handle.toolchain_for(repo_name)
        ref = sha or rmeta.get("default_branch") or "main"
        quoted_path = urllib.parse.quote(path_str)
        url = github_blob_url(repo_name, ref, quoted_path)
        rec: dict[str, Any] = {
            "name": name_str,
            "_rowid": int(row[11]),
            "kind": kind_str,
            "type_sig": type_sig,
            "source_header": _format_source_header(kind_str, name_str, type_sig, is_private=is_priv),
            "is_private": is_priv,
            "conclusion": str(row[3] or ""),
            "doc": str(row[4] or ""),
            "repo": repo_name,
            "path": path_str,
            "domain": contextual_domain(repo_name, path_str) or str(row[7] or ""),
            "line": line_num,
            "head_sha": sha,
            "commit_sha": sha,
            "lean_toolchain": toolchain,
            "snapshot_id": handle.snapshot_id,
            "sorry_free": bool(row[9]),
            "attributes": attrs,
            "url": f"{url}#L{line_num}" if line_num else url,
            "source": "gigalean_decls",
        }
        rec.update(module_info(repo_name, path_str))
        return rec

    def lookup_decl(self, key: DeclKey) -> tuple[str, bool, str | None] | None:
        """Return (kind, sorry_free, optional alias_target) from the active immutable snapshot."""
        self.ensure_db()
        with self.snapshots.acquire() as handle:
            active_sha = handle.indexed_commit_sha_for(key.repo)
            if active_sha != key.sha:
                raise StaleSnapshotError(
                    "stale_snapshot",
                    active_snapshot_id=handle.snapshot_id,
                    active_commit_sha=active_sha,
                )
            if handle.decls_pool is None:
                return None

            # Fast path 1: B-tree lookup via `decls_index` (O(log N), 0 FTS scan)
            if handle.has_decls_index and handle.lookup_pool is not None:
                key_rid = handle.repo_id_for(key.repo)
                if key_rid is not None:
                    with handle.lookup_pool.acquire() as lconn:
                        lrows = lconn.execute(
                            "SELECT decl_rowid FROM decls_index WHERE repo_id = ? AND qualified_name = ? LIMIT 64",
                            (key_rid, key.name),
                        ).fetchall()
                    if lrows:
                        cands = [int(x[0]) for x in lrows]
                        ph = ",".join("?" for _ in cands)
                        with handle.decls_pool.acquire() as dconn:
                            crow = dconn.execute(
                                f"SELECT id, c1, c10 FROM decls_fts_content WHERE id IN ({ph}) "
                                "AND c6 = ? AND c7 = ? AND c9 = ? AND c0 = ? LIMIT 1",
                                (*cands, key.repo, key.path, key.line, key.name),
                            ).fetchone()
                        if crow:
                            self._remember_row(key, int(crow[0]))
                            return str(crow[1]), bool(crow[2]), None

            # Fast path 2: remembered rowid hint -> PK lookup
            with self._hint_lock:
                hint = self._row_hints.get(key)
            coords = (key.repo, key.path, key.line, key.name)
            with handle.decls_pool.acquire() as conn:
                if hint is not None:
                    row = conn.execute(
                        "SELECT c1, c10 FROM decls_fts_content WHERE id = ? "
                        "AND c6 = ? AND c7 = ? AND c9 = ? AND c0 = ?",
                        (hint, *coords),
                    ).fetchone()
                    if row:
                        return str(row[0]), bool(row[1]), None
                phrase = key.name.rstrip(".").rsplit(".", 1)[-1].replace('"', '""')
                narrow = f'name : "{phrase}"' if re.search(r"[^\W_]", phrase) else _repo_match(key.repo)
                row = conn.execute(
                    "SELECT kind, sorry_free, rowid FROM decls_fts WHERE decls_fts MATCH ? "
                    "AND repo = ? AND path = ? AND line = ? AND name = ? LIMIT 1",
                    (f"{narrow} AND {_repo_match(key.repo)}", *coords),
                ).fetchone()
                if not row and conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='decl_name_alias'"
                ).fetchone():
                    alias = conn.execute("SELECT name FROM decl_name_alias WHERE old_id=?", (key.encode(),)).fetchone()
                    if alias:
                        row = conn.execute(
                            "SELECT kind, sorry_free, name FROM decls_fts WHERE decls_fts MATCH ? "
                            "AND repo=? AND path=? AND line=? AND name=? LIMIT 1",
                            (f"{narrow} AND {_repo_match(key.repo)}", key.repo, key.path, key.line, alias[0]),
                        ).fetchone()
                        return (str(row[0]), bool(row[1]), str(row[2])) if row else None
                if row:
                    self._remember_row(key, int(row[2]))
                return (str(row[0]), bool(row[1]), None) if row else None

    def lookup_decl_record(self, key: DeclKey) -> dict[str, Any] | None:
        """Fast single-snapshot lookup returning full inline metadata for `get_decl`."""
        self.ensure_db()
        with self.snapshots.acquire() as handle:
            active_sha = handle.indexed_commit_sha_for(key.repo)
            if active_sha != key.sha:
                raise StaleSnapshotError(
                    "stale_snapshot",
                    active_snapshot_id=handle.snapshot_id,
                    active_commit_sha=active_sha,
                )
            if not handle.has_decls_index or handle.lookup_pool is None:
                return None
            key_rid = handle.repo_id_for(key.repo)
            if key_rid is None:
                return None
            with handle.lookup_pool.acquire() as lconn:
                lrows = lconn.execute(
                    "SELECT decl_rowid, is_private FROM decls_index WHERE repo_id = ? AND qualified_name = ? LIMIT 64",
                    (key_rid, key.name),
                ).fetchall()
            if not lrows:
                return None
            rids = [int(x[0]) for x in lrows]
            pmap = {int(x[0]): int(x[1]) for x in lrows}
            fetched = self._fetch_content_by_rowids(handle, rids, pmap)
            matched = next(
                (r for r in fetched if str(r[5]) == key.repo and str(r[6]) == key.path and int(r[8]) == key.line and str(r[0]) == key.name),
                None,
            )
            if matched is None:
                return None
            hit = self._materialize_hit(matched, handle, self.repo_map())
            hit.pop("_rowid", None)
            hit["decl_id"] = key.encode()
            hit["pinned"] = True
            return hit

    def _remember_row(self, key: DeclKey, rowid: int) -> None:
        with self._hint_lock:
            self._row_hints[key] = rowid
            if len(self._row_hints) > 4096:
                self._row_hints.popitem(last=False)

    def sorry_files_for_candidates(self, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], int]:
        """O(k log N) lookup of known sorry-declaration counts for candidate `(repo, path)` file pairs."""
        if not pairs:
            return {}
        unique_pairs = list(dict.fromkeys((str(r), str(p)) for r, p in pairs if r and p))
        if not unique_pairs:
            return {}
        try:
            self.ensure_db()
            with self.snapshots.acquire() as handle:
                if not handle.has_sorry_files or handle.lookup_pool is None:
                    return {}
                out: dict[tuple[str, str], int] = {}
                with handle.lookup_pool.acquire() as lconn:
                    for off in range(0, len(unique_pairs), 400):
                        chunk = unique_pairs[off : off + 400]
                        where = " OR ".join("(repo = ? AND path = ?)" for _ in chunk)
                        params: list[str] = []
                        for r, p in chunk:
                            params.extend((r, p))
                        for r, p, cnt in lconn.execute(
                            f"SELECT repo, path, sorry_count FROM sorry_files WHERE {where}",
                            params,
                        ):
                            out[(str(r), str(p))] = int(cnt or 1)
                return out
        except Exception:
            return {}

    def repo_sorry_stats_map(self) -> dict[str, dict[str, Any]]:
        """Return cached `{repo: {total_decls, sorry_decls, sorry_files, sorry_free_ratio}}` for active snapshot."""
        try:
            self.ensure_db()
            with self.snapshots.acquire() as handle:
                cached = self._repo_sorry_cache
                if cached is not None and cached[0] == handle.snapshot_id:
                    return cached[1]
                if not handle.has_repo_sorry_stats or handle.lookup_pool is None:
                    return {}
                stats: dict[str, dict[str, Any]] = {}
                with handle.lookup_pool.acquire() as lconn:
                    for r_name, tot, s_decls, s_files in lconn.execute(
                        "SELECT repo, total_decls, sorry_decls, sorry_files FROM repo_sorry_stats"
                    ):
                        tot_i = int(tot or 0)
                        sd_i = int(s_decls or 0)
                        sf_i = int(s_files or 0)
                        ratio = round(max(0.0, 1.0 - (sd_i / tot_i)), 4) if tot_i > 0 else 1.0
                        stats[str(r_name)] = {
                            "total_decls": tot_i,
                            "sorry_decls": sd_i,
                            "sorry_files": sf_i,
                            "sorry_free_ratio": ratio,
                        }
                self._repo_sorry_cache = (handle.snapshot_id, stats)
                return stats
        except Exception:
            return {}

    def lookup_compiled_type(
        self,
        name: str,
        *,
        repo: str | None = None,
        module: str | None = None,
    ) -> dict[str, Any] | None:
        """Look up kernel-elaborated type metadata for `name` in the local compiled `.olean` sidecar."""
        try:
            with self.snapshots.acquire() as handle:
                if handle.compiled_types_pool is None:
                    return None
                return CompiledTypeIndex(pool=handle.compiled_types_pool).lookup(
                    name, repo=repo, module=module
                )
        except Exception:
            return None

    def index_stats(self, *, include_repos: bool = False) -> dict[str, Any]:
        self.ensure_db()
        try:
            with self.snapshots.acquire() as handle:
                out: dict[str, Any] = {
                    "decl_count": handle.decl_count,
                    "repo_count": handle.repo_count,
                    "compiled_decl_count": handle.compiled_decl_count,
                    "compiled_repo_count": handle.compiled_repo_count,
                    "compiled_built_at_utc": handle.compiled_built_at_utc,
                    "compiled_repos": list(handle.compiled_repos),
                    "compiled_toolchains": list(handle.compiled_toolchains),
                    "built_at_utc": handle.built_at_utc,
                    "snapshot_id": handle.snapshot_id,
                    "has_btree_index": handle.has_decls_index,
                    "immutable_serving": handle.decls_immutable,
                }
                if include_repos and handle.decls_pool is not None:
                    with handle.decls_pool.acquire() as conn:
                        try:
                            rows = conn.execute(
                                "SELECT repo, decl_count, files_parsed, head_sha FROM repo_state WHERE decl_count > 0 ORDER BY decl_count DESC, repo ASC"
                            ).fetchall()
                            out["repositories"] = [
                                {"repo": r[0], "decl_count": int(r[1]), "files_parsed": int(r[2]), "head_sha": r[3] or None}
                                for r in rows
                            ]
                            out["concentration"] = compute_concentration_stats(
                                {r[0]: int(r[1]) for r in rows}
                            )
                        except sqlite3.OperationalError:
                            out["repositories"] = []
                return out
        except Exception:
            return {"decl_count": 0, "repo_count": 0, "built_at_utc": None, "snapshot_id": None}

    def _t3_t0_paths(self) -> tuple[Path, Path]:
        from .t0_corpus import resolve_t0_receipts_db_path
        from .t3_audit import resolve_t3_db_path

        t3_p = resolve_t3_db_path(self.repo_root)
        t0_p = resolve_t0_receipts_db_path(self.repo_root, t3_db_path=t3_p)
        return t3_p, t0_p

    def search_local_decls(
        self,
        query: str,
        *,
        repo: str | None = None,
        domain: str | None = None,
        kind: str | None = None,
        exclude_private: bool = False,
        prefer_mathlib: bool = False,
        prefer_cslib: bool | None = None,
        lake_manifest: str | Path | dict[str, Any] | None = None,
        sorry_free: bool = False,
        t0_only: bool = False,
        lean_version: str | None = None,
        commit_sha: str | None = None,
        deduplicate: bool = True,
        limit: int = 25,
        timing_out: dict[str, float] | None = None,
        dedup_stats_out: dict[str, int] | None = None,
    ) -> list[dict[str, Any]]:
        """Run Loogle-syntax search using selective B-tree fast paths + multi-stage column-scoped FTS5."""
        self.ensure_db()
        eff_prefer_cslib = resolve_prefer_cslib(
            prefer_cslib, domain=domain, lake_manifest=lake_manifest, goal_statement=query
        )
        active_core_repos: set[str] = set()
        if prefer_mathlib:
            active_core_repos.update(MATHLIB_CORE_REPOS)
        if eff_prefer_cslib:
            active_core_repos.update(CSLIB_CORE_REPOS)
        use_core_priority = bool(active_core_repos)

        def _is_boosted_repo(r_name: str | None) -> bool:
            return (bool(prefer_mathlib) and is_mathlib_core_repo(r_name)) or (
                bool(eff_prefer_cslib) and is_cslib_core_repo(r_name)
            )
        parsed = parse_loogle_query(query)
        compiled_concl = [_compile_pattern_spec(p) for p in parsed["conclusion_patterns"]]
        compiled_type = [_compile_pattern_spec(p) for p in parsed["type_patterns"]]
        fts_plan = _build_fts_narrowing_plan(parsed)
        fts_expr = fts_plan[0]["expr"] if fts_plan else None
        has_selective_idents = _query_has_selective_identifiers(parsed)

        fetch_cap = max(500, min(limit * 25, 1500)) if t0_only else max(300, min(limit * 20, 1200))
        stop_target = min(max(limit * 4, 40), fetch_cap) if t0_only else limit
        names = parsed["constants"] + parsed["name_substrings"]
        pure_name_substr = bool(
            parsed["name_substrings"]
            and not parsed["constants"]
            and not compiled_concl
            and not compiled_type
        )
        qualified = None
        short_exact = None
        if len(names) == 1 and not compiled_concl and not compiled_type:
            if re.fullmatch(r"[\w']+(?:\.[\w']+)+", names[0]):
                qualified = names[0]
            elif re.fullmatch(r"[\w']+", names[0]):
                short_exact = names[0]

        quoted_name = re.fullmatch(r'"([A-Za-z0-9_.\']+)"', query.strip())
        query_timeout = max(0.2, float(os.environ.get("GIGALEAN_SQLITE_QUERY_TIMEOUT_SEC", "3.0") or "3.0"))

        raw_rows: list[tuple[Any, ...]] = []
        seen_row_keys: set[tuple[str, str, str, int]] = set()
        t_db_start = time.monotonic()

        with self.snapshots.acquire() as handle:
            if handle.decls_pool is None:
                if timing_out is not None:
                    timing_out["db_ms"] = 0.0
                return []

            # Fast reject if caller pinned commit_sha / lean_version incompatible with active repo snapshot
            allowed_repos: set[str] | None = None
            if commit_sha:
                csha = commit_sha.strip().lower()
                if repo:
                    actual = (handle.indexed_commit_sha_for(repo) or "").lower()
                    if not actual or not (actual == csha or actual.startswith(csha)):
                        if timing_out is not None:
                            timing_out["db_ms"] = round((time.monotonic() - t_db_start) * 1000.0, 2)
                        return []
                else:
                    allowed_repos = {
                        r for r, s in handle.repo_commits.items() if s and (s.lower() == csha or s.lower().startswith(csha))
                    }
                    if not allowed_repos:
                        if timing_out is not None:
                            timing_out["db_ms"] = round((time.monotonic() - t_db_start) * 1000.0, 2)
                        return []

            if lean_version:
                lv_repos = handle.repos_matching_lean_version(lean_version)
                if repo:
                    if repo not in lv_repos:
                        if timing_out is not None:
                            timing_out["db_ms"] = round((time.monotonic() - t_db_start) * 1000.0, 2)
                        return []
                else:
                    allowed_repos = lv_repos if allowed_repos is None else (allowed_repos & lv_repos)
                    if not allowed_repos:
                        if timing_out is not None:
                            timing_out["db_ms"] = round((time.monotonic() - t_db_start) * 1000.0, 2)
                        return []

            def _add_rows(batch_rows: list[tuple[Any, ...]]) -> None:
                for r in batch_rows:
                    if allowed_repos is not None and r[5] not in allowed_repos:
                        continue
                    if domain and (contextual_domain(r[5], r[6]) or r[7]) != domain:
                        continue
                    rk = (r[5], r[6], r[0], int(r[8] or 1))
                    if rk not in seen_row_keys:
                        seen_row_keys.add(rk)
                        raw_rows.append(r)

            _v_scanned = 0
            _v_matched = 0
            _v_raw_matched = 0
            _v_sigs: set[str] = set()

            def _count_verified_matches(*, stop_at: int | None = None) -> int:
                """Incrementally count rows in `raw_rows` satisfying all filters & Loogle clauses (O(1) amortized).

                When `deduplicate=True`, counts distinct canonical `(short_name, sig)` matches without
                re-scanning already-evaluated rows.
                """
                nonlocal _v_scanned, _v_matched, _v_raw_matched
                if stop_at is not None and _v_matched >= stop_at:
                    return _v_matched
                n_rows = len(raw_rows)
                while _v_scanned < n_rows:
                    r = raw_rows[_v_scanned]
                    _v_scanned += 1
                    if sorry_free and not bool(r[9]):
                        continue
                    if exclude_private:
                        attrs_r = [a for a in (r[10] or "").split() if a]
                        exp_p = r[12] if len(r) > 12 else None
                        if _infer_is_private(exp_p, attrs_r, str(r[6] or ""), str(r[0] or "")):
                            continue
                    tmp_rec = {
                        "name": str(r[0] or ""),
                        "kind": str(r[1] or "theorem"),
                        "type_sig": str(r[2] or ""),
                        "conclusion": str(r[3] or ""),
                        "doc": str(r[4] or ""),
                        "repo": str(r[5] or ""),
                        "path": str(r[6] or ""),
                        "sorry_free": bool(r[9]),
                    }
                    if _match_parsed_query(tmp_rec, parsed, compiled_concl, compiled_type) is None:
                        continue
                    _v_raw_matched += 1
                    if deduplicate:
                        nsh = decl_name_sig_fingerprint(
                            tmp_rec["name"], tmp_rec["kind"], tmp_rec["type_sig"], tmp_rec["conclusion"]
                        )
                        if nsh:
                            if nsh in _v_sigs:
                                continue
                            _v_sigs.add(nsh)
                    _v_matched += 1
                    if stop_at is not None and _v_matched >= stop_at:
                        return _v_matched
                return _v_matched

            btree_satisfied = False
            repo_id_filter: int | None = None
            core_repo_ids: list[int] = []
            index_extra_sql: list[str] = []
            index_extra_params: list[Any] = []
            sf_overfetch = 1

            # --- B-TREE FAST PATHS (0 FTS scan, <5 ms) ---
            if handle.has_decls_index and handle.lookup_pool is not None:
                if repo:
                    repo_id_filter = handle.repo_id_for(repo)
                    if repo_id_filter is None:
                        if timing_out is not None:
                            timing_out["db_ms"] = round((time.monotonic() - t_db_start) * 1000.0, 2)
                        return []
                if use_core_priority and repo_id_filter is None:
                    for core_name in sorted(active_core_repos):
                        cid = handle.repo_id_for(core_name)
                        if cid is not None and cid not in core_repo_ids:
                            core_repo_ids.append(cid)

                if kind:
                    index_extra_sql.append("kind = ?")
                    index_extra_params.append(kind)
                if exclude_private:
                    index_extra_sql.append("is_private = 0")
                if sorry_free and handle.has_sorry_free_col:
                    index_extra_sql.append("sorry_free = 1")
                sf_overfetch = 3 if (sorry_free and not handle.has_sorry_free_col) else 1
                if t0_only:
                    sf_overfetch = max(sf_overfetch, 4)

                def _fetch_from_index(where_sql: str, where_params: list[Any], cap: int) -> int:
                    clauses_i = [where_sql, *index_extra_sql]
                    eff_cap = min(3000, cap * sf_overfetch)
                    sql_i = f"SELECT decl_rowid, is_private FROM decls_index WHERE {' AND '.join(clauses_i)} LIMIT ?"
                    with handle.lookup_pool.acquire() as lconn:
                        hits_i = lconn.execute(sql_i, [*where_params, *index_extra_params, eff_cap]).fetchall()
                    if not hits_i:
                        return 0
                    rids = [int(h[0]) for h in hits_i]
                    pmap = {int(h[0]): int(h[1]) for h in hits_i}
                    _add_rows(self._fetch_content_by_rowids(handle, rids, pmap))
                    return len(hits_i)

                def _fetch_core_first(where_sql: str, where_params: list[Any], cap: int) -> None:
                    if core_repo_ids:
                        ph = ",".join("?" for _ in core_repo_ids)
                        _fetch_from_index(f"repo_id IN ({ph}) AND {where_sql}", [*core_repo_ids, *where_params], cap)

                # Fast Path 1: Qualified dotted name (`"Nat.add_comm"`, `"List.map_append"`, `Nat.add_comm`)
                if qualified:
                    q_cap = max(limit * 8, 220) if deduplicate else max(limit * 6, 150)
                    if repo_id_filter is not None:
                        _fetch_from_index("repo_id = ? AND qualified_name = ?", [repo_id_filter, qualified], max(limit * 4, 100))
                        if _count_verified_matches(stop_at=limit) < limit:
                            _fetch_from_index(
                                "repo_id = ? AND qualified_name >= ? AND qualified_name < ?",
                                [repo_id_filter, qualified, _prefix_upper_bound(qualified)],
                                max(limit * 4, 100),
                            )
                    else:
                        _fetch_core_first("qualified_name = ?", [qualified], max(limit * 4, 80))
                        _fetch_from_index("qualified_name = ?", [qualified], q_cap)
                        if _count_verified_matches(stop_at=limit) < limit:
                            _fetch_core_first(
                                "qualified_name >= ? AND qualified_name < ?",
                                [qualified, _prefix_upper_bound(qualified)],
                                max(limit * 4, 80),
                            )
                            _fetch_from_index(
                                "qualified_name >= ? AND qualified_name < ?",
                                [qualified, _prefix_upper_bound(qualified)],
                                q_cap,
                            )
                    if quoted_name:
                        btree_satisfied = True
                    else:
                        if _count_verified_matches(stop_at=stop_target) >= stop_target:
                            btree_satisfied = True
                        elif not raw_rows:
                            q_short = _short_name(qualified)
                            if q_short and q_short != qualified:
                                if repo_id_filter is not None:
                                    _fetch_from_index("short_name = ? AND repo_id = ?", [q_short, repo_id_filter], max(limit * 6, 150))
                                else:
                                    _fetch_core_first("short_name = ?", [q_short], max(limit * 4, 80))
                                    _fetch_from_index("short_name = ?", [q_short], q_cap)

                # Fast Path 2: Exact short name (`"add_comm"`, `add_comm`)
                elif short_exact:
                    s_cap = max(limit * 10, 250) if deduplicate else max(limit * 8, 250)
                    if repo_id_filter is not None:
                        _fetch_from_index("short_name = ? AND repo_id = ?", [short_exact, repo_id_filter], max(limit * 6, 200))
                        if _count_verified_matches(stop_at=stop_target) < stop_target:
                            _fetch_from_index(
                                "short_name >= ? AND short_name < ? AND repo_id = ?",
                                [short_exact, _prefix_upper_bound(short_exact), repo_id_filter],
                                max(limit * 6, 200),
                            )
                    else:
                        _fetch_core_first("short_name = ?", [short_exact], max(limit * 4, 100))
                        _fetch_from_index("short_name = ?", [short_exact], s_cap)
                        if _count_verified_matches(stop_at=stop_target) < stop_target:
                            _fetch_core_first(
                                "short_name >= ? AND short_name < ?",
                                [short_exact, _prefix_upper_bound(short_exact)],
                                max(limit * 4, 100),
                            )
                            _fetch_from_index(
                                "short_name >= ? AND short_name < ?",
                                [short_exact, _prefix_upper_bound(short_exact)],
                                s_cap,
                            )
                    if _count_verified_matches(stop_at=stop_target) >= stop_target or (quoted_name and repo_id_filter is not None and raw_rows):
                        btree_satisfied = True

                # Fast Path 3: Selective conclusion head ONLY.
                # Avoid scanning coarse heads (`eq`, `eq:+`, `le`, `iff`, ...) across alphabetical
                # `repo_id` when selective identifiers exist: those queries belong on column-scoped FTS5!
                elif compiled_concl:
                    concl_head = extract_conclusion_head(parsed["conclusion_patterns"][0])
                    is_coarse = concl_head in _COARSE_CONCL_HEADS
                    use_concl_btree = bool(concl_head) and (
                        (not is_coarse and not parsed["constants"] and not parsed["name_substrings"])
                        or (not has_selective_idents)
                    )
                    if use_concl_btree:
                        concl_cap = max(350, min(limit * 25, 1200))
                        if repo_id_filter is not None:
                            _fetch_from_index(
                                "conclusion_head = ? AND repo_id = ? AND conclusion_head != ''",
                                [concl_head, repo_id_filter],
                                concl_cap,
                            )
                        else:
                            _fetch_core_first(
                                "conclusion_head = ? AND conclusion_head != ''",
                                [concl_head],
                                max(150, min(limit * 12, 500)),
                            )
                            _fetch_from_index(
                                "conclusion_head = ? AND conclusion_head != ''",
                                [concl_head],
                                concl_cap,
                            )
                        if _count_verified_matches(stop_at=stop_target) >= stop_target:
                            btree_satisfied = True

            # --- MULTI-STAGE COLUMN-SCOPED IMMUTABLE FTS5 (when B-tree didn't satisfy, or core-priority found 0 core rows in lookup.db) ---
            need_core_fts_only = (
                btree_satisfied
                and use_core_priority
                and not repo
                and not any(_is_boosted_repo(str(r[5] or "")) for r in raw_rows)
            )
            if (not btree_satisfied) or need_core_fts_only:
                # SQL WHERE filters ALWAYS enforce exact repo/kind/domain/sorry_free semantics.
                # Inside FTS5 `MATCH`, we NEVER inject `kind : "theorem"` (160M rows) when a narrower
                # expression exists, and for `repo` we run rare-token-first (no `repo :` in MATCH)
                # falling back to a single rarest repo token (`_rarest_repo_fts_token`) to avoid
                # multi-token FTS5 phrase scans over stopwords like `"the"`, `"math"`, or `"lean"`.
                domain_fts_filter: str | None = None
                clauses: list[str] = []
                params: list[str] = []
                if repo:
                    clauses.append("repo = ?")
                    params.append(repo)
                if kind:
                    clauses.append("kind = ?")
                    params.append(kind)
                if domain:
                    domain_fts_filter = _domain_match(domain, repo, narrowed=bool(fts_expr))
                    clauses.append("COALESCE(contextual_domain(repo, path), domain) = ?")
                    params.append(domain)
                if sorry_free:
                    clauses.append("sorry_free = 1")

                repo_fts_single: str | None = None
                if repo:
                    rtok = _rarest_repo_fts_token(repo)
                    repo_fts_single = f"repo : {_fts_quote(rtok)}" if rtok else _repo_match(repo)

                deadline_mono = time.monotonic() + query_timeout
                active_deadline = deadline_mono
                with handle.decls_pool.acquire() as conn:
                    conn.set_progress_handler(lambda: 1 if time.monotonic() > active_deadline else 0, 10000)
                    try:
                        def collect(
                            expr: str | None,
                            cap: int,
                            *,
                            exact_name: str | None = None,
                            include_repo_fts: bool = False,
                            sub_timeout_sec: float | None = None,
                        ) -> tuple[bool, int]:
                            nonlocal active_deadline
                            now_m = time.monotonic()
                            if now_m >= deadline_mono:
                                return False, 0
                            active_deadline = (
                                min(deadline_mono, now_m + sub_timeout_sec)
                                if sub_timeout_sec is not None
                                else deadline_mono
                            )
                            predicates = clauses.copy()
                            args = params.copy()
                            parts: list[str] = []
                            if expr:
                                parts.append(f"({expr})")
                            if include_repo_fts and repo_fts_single:
                                parts.append(repo_fts_single)
                            if not expr and not include_repo_fts and kind:
                                parts.append(f'kind : {_fts_quote(kind)}')
                            if domain_fts_filter and (not expr or not (repo and include_repo_fts)):
                                parts.append(domain_fts_filter)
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
                            batch_out: list[tuple[Any, ...]] = []
                            try:
                                for fetched, r in enumerate(conn.execute(sql, [*args, cap]), 1):
                                    batch_out.append(r)
                                _add_rows(batch_out)
                                return (fetched < cap), fetched
                            except sqlite3.OperationalError:
                                _add_rows(batch_out)
                                return False, fetched
                            finally:
                                active_deadline = deadline_mono

                        if use_core_priority and not repo and time.monotonic() < deadline_mono:
                            core_cap = max(limit * 3, 25)
                            fts_core_repos: list[str] = []
                            if eff_prefer_cslib:
                                fts_core_repos.append("leanprover/cslib")
                            if prefer_mathlib:
                                fts_core_repos.extend(("leanprover-community/mathlib4", "leanprover/lean4"))
                            for core_repo_name in fts_core_repos:
                                if time.monotonic() >= deadline_mono:
                                    break
                                r_match = f'repo : "{core_repo_name}"'
                                if qualified:
                                    collect(f'name : ^"{qualified}" AND {r_match}', min(40, core_cap), exact_name=qualified)
                                elif fts_expr:
                                    collect(f"({fts_expr}) AND {r_match}", min(80, core_cap))
                                if need_core_fts_only and sum(1 for r in raw_rows if _is_boosted_repo(str(r[5] or ""))) >= limit:
                                    break

                        if not need_core_fts_only:
                            if qualified:
                                if not handle.has_decls_index:
                                    collect(
                                        f'name : ^"{qualified}"',
                                        150,
                                        exact_name=qualified,
                                        include_repo_fts=bool(repo),
                                    )
                                if not (repo and _count_verified_matches(stop_at=stop_target) >= stop_target) and time.monotonic() < deadline_mono:
                                    for stage_idx, stage_info in enumerate(fts_plan[:2]):
                                        if time.monotonic() >= deadline_mono:
                                            break
                                        if stage_idx > 0 and _count_verified_matches(stop_at=stop_target) >= stop_target:
                                            break
                                        exhausted, got = collect(
                                            stage_info["expr"],
                                            fetch_cap if stage_idx == 0 else min(fetch_cap, 400),
                                            include_repo_fts=bool(repo and not stage_info["has_rare"]),
                                        )
                                        if repo and exhausted and got == 0 and domain:
                                            break
                            else:
                                btree_had_hits = _count_verified_matches(stop_at=stop_target) > 0
                                for stage_idx, stage_info in enumerate(fts_plan):
                                    if time.monotonic() >= deadline_mono:
                                        break
                                    verified_now = _count_verified_matches(stop_at=stop_target)
                                    if verified_now >= stop_target:
                                        break
                                    s_kind = stage_info["kind"]
                                    s_expr = stage_info["expr"]
                                    s_rare = bool(stage_info["has_rare"])
                                    # Broad prefix / 0-hit fallback stages ONLY run when we have 0 verified matches
                                    if s_kind == "prefix" and verified_now > 0:
                                        break
                                    # If we already have verified hits and spent > 350ms, return promptly
                                    if stage_idx > 0 and verified_now > 0 and (time.monotonic() - t_db_start) > 0.35:
                                        break

                                    stage_cap = fetch_cap if stage_idx == 0 else min(fetch_cap, 500)
                                    if repo and s_rare:
                                        # Phase A: Rare token WITHOUT `repo :` in MATCH (0.7-25ms when token is rare!).
                                        rem = max(0.1, deadline_mono - time.monotonic())
                                        exhausted, _ = collect(
                                            s_expr,
                                            stage_cap,
                                            include_repo_fts=False,
                                            sub_timeout_sec=min(0.55, rem * 0.45),
                                        )
                                        verified_after = _count_verified_matches(stop_at=stop_target)
                                        if verified_after >= stop_target:
                                            break
                                        if exhausted and s_kind == "single_rare" and verified_after > 0:
                                            break
                                        # Phase B: If Phase A didn't exhaust (token was common globally), intersect with
                                        # the single rarest repo token (e.g. `repo : "trureturing"`).
                                        if not exhausted and time.monotonic() < deadline_mono:
                                            exhausted_b, _ = collect(
                                                s_expr,
                                                stage_cap,
                                                include_repo_fts=True,
                                            )
                                            verified_after = _count_verified_matches(stop_at=stop_target)
                                            if verified_after >= stop_target:
                                                break
                                            if exhausted_b and s_kind == "single_rare" and verified_after > 0:
                                                break
                                    else:
                                        # Cap FTS5 latency tightly when B-tree already found verified `name_substring` hits
                                        sub_t = 0.30 if (pure_name_substr and btree_had_hits) else None
                                        exhausted, _ = collect(
                                            s_expr,
                                            stage_cap,
                                            include_repo_fts=bool(repo),
                                            sub_timeout_sec=sub_t,
                                        )
                                        verified_after = _count_verified_matches(stop_at=stop_target)
                                        if verified_after >= stop_target:
                                            break
                                        # If single mandatory rare token exhausted its entire posting list and matched,
                                        # no stricter conjunction can find any additional row in the database!
                                        if exhausted and s_kind == "single_rare" and verified_after > 0:
                                            break

                                # If no FTS stages exist (purely symbolic pattern without op_tokens), scan repo-scoped
                                if not fts_plan and repo and time.monotonic() < deadline_mono:
                                    collect(None, fetch_cap, include_repo_fts=True)
                    finally:
                        conn.set_progress_handler(None, 0)

                # Repo-scoped conclusion B-tree fallback ONLY if FTS5 yielded 0 verified hits AND time budget remains
                if (
                    repo_id_filter is not None
                    and compiled_concl
                    and handle.has_decls_index
                    and handle.lookup_pool is not None
                    and _count_verified_matches(stop_at=1) == 0
                    and time.monotonic() < (t_db_start + query_timeout * 0.75)
                ):
                    concl_head = extract_conclusion_head(parsed["conclusion_patterns"][0])
                    if concl_head:
                        clauses_fb = ["conclusion_head = ? AND repo_id = ? AND conclusion_head != ''", *index_extra_sql]
                        sql_fb = f"SELECT decl_rowid, is_private FROM decls_index WHERE {' AND '.join(clauses_fb)} LIMIT ?"
                        with handle.lookup_pool.acquire() as lconn:
                            hits_fb = lconn.execute(sql_fb, [concl_head, repo_id_filter, *index_extra_params, 350]).fetchall()
                        if hits_fb:
                            rids_fb = [int(h[0]) for h in hits_fb]
                            pmap_fb = {int(h[0]): int(h[1]) for h in hits_fb}
                            _add_rows(self._fetch_content_by_rowids(handle, rids_fb, pmap_fb))

                # Hydrate exact `is_private` flags for FTS-fetched rows if lookup sidecar is available
                if raw_rows and handle.has_decls_index and handle.lookup_pool is not None:
                    missing_priv_ids = [int(r[11]) for r in raw_rows if len(r) <= 12 or r[12] is None]
                    if missing_priv_ids:
                        pmap: dict[int, int] = {}
                        with handle.lookup_pool.acquire() as lconn:
                            for off in range(0, len(missing_priv_ids), 900):
                                ch = missing_priv_ids[off : off + 900]
                                ph = ",".join("?" for _ in ch)
                                for rid, prv in lconn.execute(
                                    f"SELECT decl_rowid, is_private FROM decls_index WHERE decl_rowid IN ({ph})",
                                    ch,
                                ):
                                    pmap[int(rid)] = int(prv)
                        raw_rows = [
                            (*r[:12], pmap.get(int(r[11]), r[12] if len(r) > 12 else None))
                            for r in raw_rows
                        ]

            db_ms = round((time.monotonic() - t_db_start) * 1000.0, 2)
            if timing_out is not None:
                timing_out["db_ms"] = db_ms

            repo_map = self.repo_map()
            scored: list[tuple[float, dict[str, Any]]] = []
            for row in raw_rows:
                rec = self._materialize_hit(row, handle, repo_map)
                if exclude_private and rec["is_private"]:
                    continue
                if sorry_free and rec.get("sorry_free") is False:
                    continue
                sc = _match_parsed_query(rec, parsed, compiled_concl, compiled_type)
                if sc is None:
                    continue
                rec["is_mathlib_core"] = is_mathlib_core_repo(rec.get("repo"))
                rec["type_match_mode"] = "syntactic_header"
                rec["is_cslib_core"] = is_cslib_core_repo(rec.get("repo"))
                rec["is_foundation_core"] = bool(rec["is_mathlib_core"] or (eff_prefer_cslib and rec["is_cslib_core"]))
                scored.append((sc, rec))

            # Batch-enrich candidates with real T3/T0 assurance status, apply soft T0 boost,
            # and enforce strict `t0_only=True` filtering before truncation.
            from .t0_corpus import assurance_rank_boost, enrich_hits_with_assurance

            t3_p, t0_p = self._t3_t0_paths()
            if scored:
                enrich_hits_with_assurance([r for _, r in scored], t3_db_path=t3_p, t0_db_path=t0_p)
                boosted: list[tuple[float, dict[str, Any]]] = []
                for sc, rec in scored:
                    if t0_only and not rec.get("t0_verified"):
                        continue
                    boosted.append((sc + assurance_rank_boost(rec.get("assurance_level")), rec))
                scored = boosted

            def rank(pair: tuple[float, dict[str, Any]]) -> tuple:
                score, hit = pair
                exact_q = bool(qualified and hit["name"] == qualified)
                exact_s = bool(short_exact and (hit["name"] == short_exact or hit["name"].endswith("." + short_exact)))
                challenge = (exact_q or exact_s) and "ComparatorChallenges" in hit["path"].split("/")[:-1]
                # Public declarations rank ahead of private homonyms; when prefer_mathlib / prefer_cslib
                # is active, directly importable foundation lemmas rank ahead of community repos.
                is_boosted = (prefer_mathlib and hit.get("is_mathlib_core", False)) or (
                    eff_prefer_cslib and hit.get("is_cslib_core", False)
                )
                core_first = (not is_boosted) if use_core_priority else False
                return (core_first, not exact_q, not exact_s, hit["is_private"], challenge, -score, len(hit["type_sig"]), hit["name"])

            scored.sort(key=rank)
            eff_limit = max(1, min(limit, 100))
            if deduplicate:
                ranked_recs = [r for _, r in scored]
                deduped_recs, dstats = deduplicate_decl_hits(ranked_recs, repo_meta=repo_map)
                if dedup_stats_out is not None:
                    dedup_stats_out.update(dstats)
                hits = deduped_recs[:eff_limit]
            else:
                if dedup_stats_out is not None:
                    dedup_stats_out.update(
                        {"raw_candidates": len(scored), "unique_declarations": len(scored), "collapsed_duplicates": 0}
                    )
                hits = [r for _, r in scored[:eff_limit]]
            for hit in hits:
                key = DeclKey(hit["repo"], hit["head_sha"] or "", hit["path"], hit["line"] or 0, hit["name"])
                hit["decl_id"] = key.encode() if key.repo in repo_map else None
                rowid = hit.pop("_rowid")
                if hit["decl_id"]:
                    self._remember_row(key, rowid)
                hit["pinned"] = hit["decl_id"] is not None
                hit["sorry_scan_scope"] = "indexed_syntax_window"
                hit.setdefault("transitive_status", "unknown")
                paper_link = self.paper_resolver.resolve(
                    hit["repo"],
                    hit["path"],
                    repo_map.get(hit["repo"]),
                    decl_name=hit["name"],
                )
                if paper_link:
                    hit.update(paper_link)
            return hits

    def search(
        self,
        query: str,
        *,
        repo: str | None = None,
        domain: str | None = None,
        kind: str | None = None,
        include_loogle: bool = True,
        include_compiled: bool = True,
        exclude_private: bool = False,
        prefer_mathlib: bool = False,
        prefer_cslib: bool | None = None,
        lake_manifest: str | Path | dict[str, Any] | None = None,
        sorry_free: bool = False,
        t0_only: bool = False,
        lean_version: str | None = None,
        commit_sha: str | None = None,
        snapshot_id: str | None = None,
        deduplicate: bool = True,
        limit: int = 25,
        timing_out: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        """Hybrid Loogle search combining local declaration index, local compiled `.olean` types, and optional upstream Loogle."""
        q = query.strip()
        eff_prefer_cslib = resolve_prefer_cslib(
            prefer_cslib, domain=domain, lake_manifest=lake_manifest, goal_statement=q
        )
        stats = self.index_stats()
        active_snap = stats.get("snapshot_id")
        if snapshot_id and active_snap and snapshot_id != active_snap:
            raise StaleSnapshotError("stale_snapshot", active_snapshot_id=active_snap)
        timing: dict[str, float] = timing_out if timing_out is not None else {"db_ms": 0.0}
        timing.setdefault("db_ms", 0.0)
        if not q:
            return {
                "query": q,
                "parsed": parse_loogle_query(q),
                "snapshot_id": stats.get("snapshot_id"),
                "prefer_cslib": eff_prefer_cslib,
                "sorry_free": bool(sorry_free),
                "t0_only": bool(t0_only),
                "deduplicated": bool(deduplicate),
                "collapsed_duplicates": 0,
                "count": 0,
                "local_count": 0,
                "compiled_count": 0,
                "loogle_count": 0,
                "loogle_header": None,
                "index_stats": stats,
                "hits": [],
            }

        should_call_loogle = (
            include_loogle
            and not t0_only
            and (not repo or repo in ("leanprover-community/mathlib4", "leanprover-community/batteries", "leanprover/lean4"))
            and not domain
            and not commit_sha
        )

        local_hits: list[dict[str, Any]] = []
        compiled_hits: list[dict[str, Any]] = []
        loogle_resp: dict[str, Any] = {"ok": False, "count": 0, "header": None, "hits": []}
        dedup_stats: dict[str, int] = {}

        def _search_compiled() -> list[dict[str, Any]]:
            if not include_compiled:
                return []
            with self.snapshots.acquire() as handle:
                if handle.compiled_types_pool is None:
                    return []
                return CompiledTypeIndex(pool=handle.compiled_types_pool).search(
                    q,
                    repo=repo,
                    domain=domain,
                    kind=kind,
                    exclude_private=exclude_private,
                    prefer_mathlib=prefer_mathlib,
                    prefer_cslib=eff_prefer_cslib,
                    sorry_free=sorry_free,
                    lean_version=lean_version,
                    commit_sha=commit_sha,
                    deduplicate=deduplicate,
                    limit=limit,
                    repo_meta=self.repo_map(),
                    timing_out=timing,
                )

        if should_call_loogle:
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
                f_local = ex.submit(
                    self.search_local_decls,
                    q,
                    repo=repo,
                    domain=domain,
                    kind=kind,
                    exclude_private=exclude_private,
                    prefer_mathlib=prefer_mathlib,
                    prefer_cslib=eff_prefer_cslib,
                    sorry_free=sorry_free,
                    t0_only=t0_only,
                    lean_version=lean_version,
                    commit_sha=commit_sha,
                    deduplicate=deduplicate,
                    limit=limit,
                    timing_out=timing,
                    dedup_stats_out=dedup_stats,
                )
                f_compiled = ex.submit(_search_compiled)
                f_loogle = ex.submit(query_upstream_loogle, q, limit=limit)
                local_hits = f_local.result()
                compiled_hits = f_compiled.result()
                loogle_resp = f_loogle.result()
        else:
            local_hits = self.search_local_decls(
                q,
                repo=repo,
                domain=domain,
                kind=kind,
                exclude_private=exclude_private,
                prefer_mathlib=prefer_mathlib,
                prefer_cslib=eff_prefer_cslib,
                sorry_free=sorry_free,
                t0_only=t0_only,
                lean_version=lean_version,
                commit_sha=commit_sha,
                deduplicate=deduplicate,
                limit=limit,
                timing_out=timing,
                dedup_stats_out=dedup_stats,
            )
            compiled_hits = _search_compiled()

        # Enrich local pinned syntactic hits when the same (repo, name) also matched in compiled `.olean`
        compiled_by_key: dict[tuple[str, str], dict[str, Any]] = {
            (str(h.get("repo") or "").lower(), str(h.get("name") or "")): h
            for h in compiled_hits
        }
        enriched_local_hits: list[dict[str, Any]] = []
        for h in local_hits:
            ck = (str(h.get("repo") or "").lower(), str(h.get("name") or ""))
            ch = compiled_by_key.get(ck)
            if ch is not None:
                h = dict(h)
                h["elaborated_type"] = ch.get("elaborated_type")
                h["const_deps"] = ch.get("const_deps") or []
                h["type_match_mode"] = "elaborated_olean"
            enriched_local_hits.append(h)
        local_hits = enriched_local_hits

        # Compiled-only hits (found via kernel elaboration / dot-notation / coercions but missed syntactically)
        local_names = {(h["repo"].lower(), h["name"]) for h in local_hits}
        compiled_only_hits = [
            dict(h) for h in compiled_hits if (str(h.get("repo") or "").lower(), str(h.get("name") or "")) not in local_names
        ]
        if compiled_only_hits:
            from .t0_corpus import enrich_hits_with_assurance

            t3_p, t0_p = self._t3_t0_paths()
            enrich_hits_with_assurance(compiled_only_hits, t3_db_path=t3_p, t0_db_path=t0_p)
            if t0_only:
                compiled_only_hits = [h for h in compiled_only_hits if h.get("t0_verified")]
        # Merge compiled-only hits into primary local stream (compiled first for elaborated precision)
        if compiled_only_hits:
            combined_local: list[dict[str, Any]] = []
            ci, li = 0, 0
            while ci < len(compiled_only_hits) or li < len(local_hits):
                if ci < len(compiled_only_hits):
                    combined_local.append(compiled_only_hits[ci])
                    ci += 1
                if li < len(local_hits):
                    combined_local.append(local_hits[li])
                    li += 1
            local_hits = combined_local
            local_names = {(h["repo"].lower(), h["name"]) for h in local_hits}

        merged: list[dict[str, Any]] = []
        seen_keys: set[tuple] = set()
        loogle_hits: list[dict[str, Any]] = []
        for h in loogle_resp.get("hits") or []:
            if kind and h.get("kind") != kind:
                continue
            if sorry_free and h.get("sorry_free") is False:
                continue
            h_copy = dict(h)
            h_copy.setdefault("is_mathlib_core", is_mathlib_core_repo(h_copy.get("repo")))
            h_copy.setdefault("is_cslib_core", is_cslib_core_repo(h_copy.get("repo")))
            h_copy.setdefault(
                "is_foundation_core",
                bool(h_copy.get("is_mathlib_core") or (eff_prefer_cslib and h_copy.get("is_cslib_core"))),
            )
            loogle_hits.append(h_copy)
        if loogle_hits:
            from .t0_corpus import enrich_hits_with_assurance

            t3_p, t0_p = self._t3_t0_paths()
            enrich_hits_with_assurance(loogle_hits, t3_db_path=t3_p, t0_db_path=t0_p)
            if t0_only:
                loogle_hits = [h for h in loogle_hits if h.get("t0_verified")]

        def _append_unique(hit: dict[str, Any]) -> bool:
            k = (hit["repo"].lower(), hit["name"])
            if hit["source"] in ("gigalean_decls", "gigalean_compiled_olean"):
                k += (hit["path"], hit["line"])
            elif k in local_names:
                return False
            if k in seen_keys:
                return False
            seen_keys.add(k)
            merged.append(hit)
            return True

        def _is_boosted_hit(hit: dict[str, Any]) -> bool:
            return (bool(prefer_mathlib) and bool(hit.get("is_mathlib_core"))) or (
                bool(eff_prefer_cslib) and bool(hit.get("is_cslib_core"))
            )

        if prefer_mathlib or eff_prefer_cslib:
            local_core = [h for h in local_hits if _is_boosted_hit(h)]
            local_ext = [h for h in local_hits if not _is_boosted_hit(h)]
            li, ui = 0, 0
            while len(merged) < limit and (li < len(local_core) or ui < len(loogle_hits)):
                for _ in range(2):
                    while li < len(local_core) and len(merged) < limit:
                        ok = _append_unique(local_core[li])
                        li += 1
                        if ok:
                            break
                while ui < len(loogle_hits) and len(merged) < limit:
                    ok = _append_unique(loogle_hits[ui])
                    ui += 1
                    if ok:
                        break
            for h in local_ext:
                if len(merged) >= limit:
                    break
                _append_unique(h)
        else:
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

        final_hits = merged[:limit]
        if final_hits:
            try:
                from .analytics import record_search_hits, resolve_analytics_db_path

                record_search_hits(
                    resolve_analytics_db_path(self.repo_root),
                    [(str(h.get("repo") or ""), str(h.get("path") or "")) for h in final_hits],
                )
            except Exception:
                pass

        return {
            "query": q,
            "parsed": parse_loogle_query(q),
            "snapshot_id": stats.get("snapshot_id"),
            "prefer_cslib": eff_prefer_cslib,
            "sorry_free": bool(sorry_free),
            "t0_only": bool(t0_only),
            "deduplicated": bool(deduplicate),
            "collapsed_duplicates": int(dedup_stats.get("collapsed_duplicates") or 0),
            "count": len(final_hits),
            "local_count": len(local_hits),
            "compiled_count": len(compiled_hits),
            "loogle_count": len(loogle_hits),
            "loogle_total_upstream": int(loogle_resp.get("count") or 0),
            "loogle_header": loogle_resp.get("header"),
            "loogle_ok": bool(loogle_resp.get("ok")),
            "index_stats": stats,
            "hits": final_hits,
        }

    def batch_search(
        self,
        queries: list[str],
        *,
        repo: str | None = None,
        domain: str | None = None,
        kind: str | None = None,
        include_loogle: bool = False,
        include_compiled: bool = True,
        exclude_private: bool = True,
        prefer_mathlib: bool = True,
        prefer_cslib: bool | None = None,
        lake_manifest: str | Path | dict[str, Any] | None = None,
        sorry_free: bool = False,
        t0_only: bool = False,
        lean_version: str | None = None,
        commit_sha: str | None = None,
        snapshot_id: str | None = None,
        deduplicate: bool = True,
        limit_per_query: int = 6,
        merged_limit: int = 12,
        timing_out: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        """Run up to 16 type-search queries in one RPC with deduplicated, foundation-prioritized merging."""
        if not isinstance(queries, list) or not queries:
            raise ValueError("queries must be a non-empty list of query strings")
        if len(queries) > 16:
            raise ValueError("batch size exceeds maximum of 16 queries")

        clean_queries: list[str] = []
        for raw_q in queries:
            q = str(raw_q or "").strip()
            if not q:
                continue
            if len(q) > 300:
                raise ValueError("query exceeds maximum length of 300 characters")
            if q not in clean_queries:
                clean_queries.append(q)
        if not clean_queries:
            raise ValueError("queries must contain at least one non-empty query string")

        self.ensure_db()
        eff_prefer_cslib = resolve_prefer_cslib(
            prefer_cslib, domain=domain, lake_manifest=lake_manifest, goal_statement="\n".join(clean_queries)
        )
        stats = self.index_stats()
        active_snap = stats.get("snapshot_id")
        if snapshot_id and active_snap and snapshot_id != active_snap:
            raise StaleSnapshotError("stale_snapshot", active_snapshot_id=active_snap)

        per_q_limit = max(1, min(int(limit_per_query or 6), 50))
        final_limit = max(1, min(int(merged_limit or 12), 100))
        t0 = time.monotonic()

        def _run_one(q: str) -> dict[str, Any]:
            qt: dict[str, float] = {"db_ms": 0.0}
            res = self.search(
                q,
                repo=repo,
                domain=domain,
                kind=kind,
                include_loogle=include_loogle,
                include_compiled=include_compiled,
                exclude_private=exclude_private,
                prefer_mathlib=prefer_mathlib,
                prefer_cslib=eff_prefer_cslib,
                sorry_free=sorry_free,
                t0_only=t0_only,
                lean_version=lean_version,
                commit_sha=commit_sha,
                deduplicate=deduplicate,
                limit=per_q_limit,
                timing_out=qt,
            )
            return {
                "query": q,
                "count": res["count"],
                "db_ms": round(float(qt.get("db_ms") or 0.0), 2),
                "hits": res["hits"],
            }

        if len(clean_queries) == 1:
            per_results = [_run_one(clean_queries[0])]
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(clean_queries))) as ex:
                per_results = list(ex.map(_run_one, clean_queries))

        seen: set[tuple[str, str, str, int]] = set()
        flat_hits: list[dict[str, Any]] = []
        for entry in per_results:
            for hit in entry["hits"]:
                k = (
                    str(hit.get("repo") or "").lower(),
                    str(hit.get("name") or ""),
                    str(hit.get("path") or ""),
                    int(hit.get("line") or 0),
                )
                if k in seen:
                    continue
                seen.add(k)
                flat_hits.append(hit)

        def _merge_key(item: tuple[int, dict[str, Any]]) -> tuple:
            idx, h = item
            is_boosted = (prefer_mathlib and h.get("is_mathlib_core")) or (
                eff_prefer_cslib and h.get("is_cslib_core")
            )
            core_rank = 0 if is_boosted else 1
            t0_rank = 0 if h.get("t0_verified") else (1 if h.get("assurance_level") == "T3-transitive-clean" else 2)
            sf_rank = 0 if h.get("sorry_free") is True else 1
            pub_rank = 0 if not h.get("is_private") else 1
            return (core_rank, pub_rank, t0_rank, sf_rank, idx)

        ranked = [h for _, h in sorted(enumerate(flat_hits), key=_merge_key)][:final_limit]
        mathlib_count = sum(1 for h in ranked if h.get("is_mathlib_core"))
        cslib_count = sum(1 for h in ranked if h.get("is_cslib_core"))
        foundation_count = sum(
            1 for h in ranked if h.get("is_mathlib_core") or (eff_prefer_cslib and h.get("is_cslib_core"))
        )
        db_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if timing_out is not None:
            timing_out["db_ms"] = db_ms

        return {
            "ok": True,
            "snapshot_id": active_snap,
            "query_count": len(clean_queries),
            "prefer_mathlib": bool(prefer_mathlib),
            "prefer_cslib": eff_prefer_cslib,
            "exclude_private": bool(exclude_private),
            "sorry_free": bool(sorry_free),
            "t0_only": bool(t0_only),
            "count": len(ranked),
            "merged_count": len(ranked),
            "mathlib_core_count": mathlib_count,
            "cslib_core_count": cslib_count,
            "foundation_core_count": foundation_count,
            "external_count": len(ranked) - foundation_count,
            "db_ms": db_ms,
            "merged_hits": ranked,
            "results": per_results,
        }

    def batch_lookup_decls(
        self,
        items: list[dict[str, Any]],
        *,
        snapshot_id: str | None = None,
        exclude_private: bool = False,
    ) -> dict[str, Any]:
        """Resolve up to 256 (repo, qualified_name) pairs in a single B-tree SQL query + single PK fetch."""
        self.ensure_db()
        if not isinstance(items, list):
            raise ValueError("items must be a list")
        if len(items) > 256:
            raise ValueError("batch size exceeds maximum of 256 items")

        t0 = time.monotonic()
        with self.snapshots.acquire() as handle:
            if snapshot_id and snapshot_id != handle.snapshot_id:
                raise StaleSnapshotError("stale_snapshot", active_snapshot_id=handle.snapshot_id)

            normalized: list[tuple[str, str]] = []
            for it in items:
                if not isinstance(it, dict):
                    normalized.append(("", ""))
                    continue
                r = str(it.get("repo") or "").strip()
                qn = str(it.get("qualified_name") or it.get("name") or "").strip()
                normalized.append((r, qn))

            unique_pairs = list(dict.fromkeys((r, qn) for r, qn in normalized if r and qn))
            matches_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = {}

            if unique_pairs and handle.decls_pool is not None:
                repo_map = self.repo_map()
                if handle.has_decls_index and handle.lookup_pool is not None:
                    # Single B-tree query using SQLite row-value IN (VALUES (?, ?), ...) over normalized (repo_id, qualified_name)
                    id_pairs: list[tuple[int, str]] = []
                    for r, qn in unique_pairs:
                        rid = handle.repo_id_for(r)
                        if rid is not None:
                            id_pairs.append((rid, qn))
                    idx_rows: list[tuple[Any, ...]] = []
                    if id_pairs:
                        values_sql = ",".join("(?, ?)" for _ in id_pairs)
                        flat_params: list[Any] = []
                        for rid, qn in id_pairs:
                            flat_params.extend((rid, qn))
                        priv_clause = " AND is_private = 0" if exclude_private else ""
                        sql = (
                            f"SELECT decl_rowid, is_private FROM decls_index "
                            f"WHERE (repo_id, qualified_name) IN (VALUES {values_sql}){priv_clause}"
                        )
                        with handle.lookup_pool.acquire() as lconn:
                            idx_rows = lconn.execute(sql, flat_params).fetchall()
                    rids = [int(x[0]) for x in idx_rows]
                    pmap = {int(x[0]): int(x[1]) for x in idx_rows}
                    fetched = self._fetch_content_by_rowids(handle, rids, pmap)
                    for row in fetched:
                        hit = self._materialize_hit(row, handle, repo_map)
                        if exclude_private and hit["is_private"]:
                            continue
                        key = DeclKey(hit["repo"], hit["head_sha"] or "", hit["path"], hit["line"] or 0, hit["name"])
                        hit["decl_id"] = key.encode() if key.repo in repo_map else None
                        hit["pinned"] = hit["decl_id"] is not None
                        hit.pop("_rowid", None)
                        matches_by_pair.setdefault((hit["repo"], hit["name"]), []).append(hit)
                else:
                    # Graceful fallback when decls_index not yet built
                    for r, qn in unique_pairs:
                        hits = self.search_local_decls(
                            f'"{qn}"', repo=r, exclude_private=exclude_private, limit=5
                        )
                        exact = [h for h in hits if h["name"] == qn]
                        if exact:
                            matches_by_pair[(r, qn)] = exact

            if matches_by_pair:
                from .t0_corpus import enrich_hits_with_assurance

                all_matched_hits = [h for lst in matches_by_pair.values() for h in lst]
                t3_p, t0_p = self._t3_t0_paths()
                enrich_hits_with_assurance(all_matched_hits, t3_db_path=t3_p, t0_db_path=t0_p)

            db_ms = round((time.monotonic() - t0) * 1000.0, 2)
            results: list[dict[str, Any]] = []
            found_count = 0
            for r, qn in normalized:
                cands = matches_by_pair.get((r, qn)) or []
                if cands:
                    # Prefer public declaration first
                    cands_sorted = sorted(cands, key=lambda h: (h.get("is_private", False), h.get("path", ""), h.get("line") or 0))
                    primary = cands_sorted[0]
                    found_count += 1
                    results.append(
                        {
                            "repo": r,
                            "qualified_name": qn,
                            "found": True,
                            "declaration": primary,
                            "matches": cands_sorted,
                        }
                    )
                else:
                    results.append(
                        {
                            "repo": r,
                            "qualified_name": qn,
                            "found": False,
                            "declaration": None,
                            "matches": [],
                        }
                    )

            return {
                "ok": True,
                "snapshot_id": handle.snapshot_id,
                "count": len(results),
                "found": found_count,
                "db_ms": db_ms,
                "results": results,
            }

    def iter_repo_shard_rows(
        self,
        repo: str,
        commit_sha: str,
        *,
        exclude_private: bool = True,
    ) -> tuple[str, str, str | None, Iterable[dict[str, Any]]]:
        """Return (snapshot_id, active_commit_sha, lean_toolchain, iterator_of_declaration_headers) for shard export."""
        self.ensure_db()
        handle = self.snapshots.get_active()
        active_sha = handle.indexed_commit_sha_for(repo) or handle.commit_sha_for(repo)
        if not active_sha:
            raise LookupError("unknown_repo")
        req_sha = commit_sha.strip().lower()
        if not (active_sha.lower() == req_sha or active_sha.lower().startswith(req_sha)):
            raise StaleSnapshotError(
                "stale_snapshot",
                active_snapshot_id=handle.snapshot_id,
                active_commit_sha=active_sha,
            )
        toolchain = handle.toolchain_for(repo)
        snap_id = handle.snapshot_id

        def _gen() -> Iterable[dict[str, Any]]:
            handle.inc_ref()
            try:
                if handle.decls_pool is None:
                    return
                if handle.has_decls_index and handle.lookup_pool is not None:
                    shard_rid = handle.repo_id_for(repo)
                    if shard_rid is None:
                        return
                    priv_sql = " AND is_private = 0" if exclude_private else ""
                    with handle.lookup_pool.acquire() as lconn:
                        cur = lconn.execute(
                            f"SELECT decl_rowid, is_private FROM decls_index WHERE repo_id = ?{priv_sql}",
                            (shard_rid,),
                        )
                        while True:
                            chunk = cur.fetchmany(4000)
                            if not chunk:
                                break
                            rids = [int(x[0]) for x in chunk]
                            pmap = {int(x[0]): int(x[1]) for x in chunk}
                            for row in self._fetch_content_by_rowids(handle, rids, pmap):
                                attrs = [a for a in (row[10] or "").split() if a]
                                is_priv = _infer_is_private(row[12], attrs, str(row[6] or ""), str(row[0] or ""))
                                if exclude_private and is_priv:
                                    continue
                                name_s = str(row[0] or "")
                                kind_s = str(row[1] or "theorem")
                                type_s = str(row[2] or "")
                                path_s = str(row[6] or "")
                                line_n = int(row[8] or 1)
                                minfo = module_info(repo, path_s)
                                yield {
                                    "qualified_name": name_s,
                                    "module": minfo.get("module"),
                                    "path": path_s,
                                    "line": line_n,
                                    "kind": kind_s,
                                    "source_header": _format_source_header(kind_s, name_s, type_s, is_private=is_priv),
                                    "is_private": is_priv,
                                    "sorry_free": bool(row[9]),
                                    "commit_sha": active_sha,
                                    "lean_toolchain": toolchain,
                                    "snapshot_id": snap_id,
                                }
                else:
                    # Fallback when no decls_index exists yet: scan repo via FTS5
                    with handle.decls_pool.acquire() as conn:
                        cur = conn.execute(
                            "SELECT name, kind, type_sig, path, line, sorry_free, attrs "
                            "FROM decls_fts WHERE decls_fts MATCH ? AND repo = ?",
                            (_repo_match(repo), repo),
                        )
                        while True:
                            chunk = cur.fetchmany(4000)
                            if not chunk:
                                break
                            for name_s, kind_s, type_s, path_s, line_n, sf, attrs_s in chunk:
                                attrs = [a for a in (attrs_s or "").split() if a]
                                is_priv = _infer_is_private(None, attrs, str(path_s or ""), str(name_s or ""))
                                if exclude_private and is_priv:
                                    continue
                                minfo = module_info(repo, str(path_s or ""))
                                yield {
                                    "qualified_name": str(name_s or ""),
                                    "module": minfo.get("module"),
                                    "path": str(path_s or ""),
                                    "line": int(line_n or 1),
                                    "kind": str(kind_s or "theorem"),
                                    "source_header": _format_source_header(str(kind_s or "theorem"), str(name_s or ""), str(type_s or ""), is_private=is_priv),
                                    "is_private": is_priv,
                                    "sorry_free": bool(sf),
                                    "commit_sha": active_sha,
                                    "lean_toolchain": toolchain,
                                    "snapshot_id": snap_id,
                                }
            finally:
                handle.dec_ref()

        return snap_id, active_sha, toolchain, _gen()


def rows_found(rows: list[Any]) -> bool:
    return bool(rows)
