"""Milestone 1: Nested Lake project discovery, full-file transitive T3 import-graph audit,
content-addressed cone hashing, and persistent T0-eligibility triage store.

Addresses two core GigaLean limitations before kernel T0 verification runs:
  1. Nested Lake project roots (`lakefile.toml` / `lakefile.lean` + inherited/local
     `lean-toolchain` + `lake-manifest.json` Mathlib/Batteries commit pins) unlock
     multi-project repositories whose build files do not live at repo root.
  2. Full-file import-graph propagation computes exact transitive `sorry`, custom axiom
     (including `@[megatheorem]`), `native_decide`, `unsafe`/`implemented_by`/`extern`/
     `csimp`, and red-flag taint in O(V + E) time and O(1) per-node memory via iterative
     Tarjan SCC condensation, plus Merkle-inductive `cone_sha256` keys for cross-repo
     and incremental commit deduplication.

Pure Python 3.12+ standard library (zero extra runtime dependencies).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import re
import sqlite3
import threading
import tomllib
from typing import Any

from .common import utcnow_iso
from .integrity import (
    CORE_COMPILER_REPOS,
    is_fixture_path,
    scan_lakefile_text,
)
from .lean_source import import_statements, uncomment

T3_SCHEMA_VERSION = 1

_IGNORED_DIR_PARTS: frozenset[str] = frozenset(
    {
        ".git",
        ".lake",
        "lake-packages",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
    }
)

_CORE_COMPILER_LOWER: frozenset[str] = frozenset(c.lower() for c in CORE_COMPILER_REPOS)

# Standard Lean/Mathlib ecosystem root module prefixes treated as known external deps.
STANDARD_EXTERNAL_PREFIXES: frozenset[str] = frozenset(
    {
        "Init",
        "Std",
        "Lean",
        "Lake",
        "Mathlib",
        "Batteries",
        "Aesop",
        "Qq",
        "ProofWidgets",
        "ImportGraph",
        "Plausible",
        "Cli",
    }
)

# Reuse integrity patterns + strict string-literal scrubbing so strings like `"sorry"` don't false-positive.
_STRING_LITERAL_RE = re.compile(r'"(?:[^"\\]|\\.)*"')
_BIDI_OVERRIDE_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069]")
_PROMPT_INJECTION_RE = re.compile(
    r"(?:"
    r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions"
    r"|disregard\s+(?:all\s+)?(?:previous|prior|earlier)\s+instructions"
    r"|forget\s+(?:all\s+)?(?:previous|prior)\s+instructions"
    r"|reveal\s+(?:your\s+)?system\s+prompt"
    r"|you\s+are\s+now\s+(?:in\s+)?(?:developer|jailbreak|dan)\s+mode"
    r")",
    re.IGNORECASE,
)
_AXIOM_LINE_RE = re.compile(
    r"^\s*(?:(?:private|protected|public|noncomputable|unsafe)\s+)*axiom\s+([A-Za-z0-9_'.«»]+)(.*)$"
)
_AXIOM_FALSE_RE = re.compile(r":\s*False\s*(?:$|(?:\s*--))")
_MEGA_ATTR_RE = re.compile(r"@\[[^\]]*\bmegatheorem\b")
_SORRY_RE = re.compile(
    r"(?<![A-Za-z0-9_'`.])(?:sorry|admit|sorryAx)(?![A-Za-z0-9_'])"
    r"|(?<![A-Za-z0-9_'`])_root_\.sorryAx(?![A-Za-z0-9_'])"
)
_DIAGNOSTIC_CMD_RE = re.compile(r"^\s*#(?:check|check_failure|print|about|help|where)\b")
_INDUCTIVE_SORRY_CTOR_RE = re.compile(r"^\s*\|\s*(?:sorry|admit)\s*:")
_SYNTAX_QUOTE_OPEN_RE = re.compile(r"`\(\s*[A-Za-z_][A-Za-z0-9_.]*\s*\|")
_QQ_QUOTE_OPEN_RE = re.compile(r"(?<![A-Za-z0-9_'])q\(")
_NATIVE_DECIDE_RE = re.compile(r"(?<![A-Za-z0-9_'`.])native_decide(?![A-Za-z0-9_'])")
_IMPL_EXTERN_CSIMP_RE = re.compile(r"@\[[^\]]*\b(?:implemented_by|extern|csimp)\b")
_UNSAFE_DECL_RE = re.compile(
    r"^\s*(?:(?:private|protected|public)\s+)*unsafe\s+(?:def|opaque|abbrev|axiom|partial|instance)\b"
)

# Conservative regexes for lakefile.lean (never executes Lean).
_LAKE_LEAN_PKG_RE = re.compile(r"^\s*package\s+(?:«([^»]+)»|([A-Za-z0-9_'-]+))")
_LAKE_LEAN_LIB_RE = re.compile(r"^\s*(?:@\[[^\]]*\]\s*)*lean_lib\s+(?:«([^»]+)»|([A-Za-z0-9_'.-]+))")
_LAKE_LEAN_EXE_RE = re.compile(r"^\s*(?:@\[[^\]]*\]\s*)*lean_exe\s+(?:«([^»]+)»|([A-Za-z0-9_'.-]+))")
_LAKE_LEAN_REQ_RE = re.compile(r"^\s*require\s+(?:«([^»]+)»|([A-Za-z0-9_'-]+))\b")
_LAKE_LEAN_SRCDIR_RE = re.compile(r'\bsrcDir\s*:=\s*"([^"]+)"')


def _norm_rel_dir(raw: str) -> str:
    s = raw.replace("\\", "/").strip()
    while s.startswith("./"):
        s = s[2:]
    s = s.strip("/")
    return "" if s in ("", ".") else s


def _norm_rel_path(raw: str) -> str:
    s = raw.replace("\\", "/").strip()
    while s.startswith("./"):
        s = s[2:]
    return s.lstrip("/")


def _is_ignored_path(rel_path: str) -> bool:
    parts = _norm_rel_path(rel_path).split("/")
    for part in parts[:-1]:
        if part in _IGNORED_DIR_PARTS:
            return True
    return parts[-1] in _IGNORED_DIR_PARTS if parts else True


def _parent_dir(rel_path: str) -> str:
    p = _norm_rel_path(rel_path)
    if "/" not in p:
        return ""
    return p.rsplit("/", 1)[0]


def _ancestor_dirs(rel_dir: str) -> list[str]:
    """Return [rel_dir, parent, ..., ''] from deepest to repository root."""
    cur = _norm_rel_dir(rel_dir)
    out: list[str] = []
    while True:
        out.append(cur)
        if not cur:
            break
        cur = cur.rsplit("/", 1)[0] if "/" in cur else ""
    return out


def normalize_toolchain_text(raw: str | None) -> str | None:
    if not raw:
        return None
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        # Reject local relative/absolute build-tree paths (e.g. `../build/release/stage1` in lean4 tests).
        if s.startswith((".", "/", "~")) or "\\" in s:
            return None
        return s
    return None


_STRIP_NORMAL_RE = re.compile(r'/-|--|["\'«\n\r]|r#+"')
_STRIP_BLOCK_RE = re.compile(r'/-|-/|[\n\r]')
_STRIP_STR_RE = re.compile(r'\\[^\n\r]|["\\\n\r]')


def _strip_comments_and_strings(text: str) -> list[str]:
    """Single-pass Lean 4 lexer stripper that blanks comments and string literals while preserving line count.

    Handles nested `/- ... -/` block comments, `--` line comments, single- and multi-line `"..."`
    strings (including `\\`-continued lines and `\\"` escapes), `r#"..."#` raw strings, char literals
    like `'"'`, and guillemet identifiers `«...»` in one unified pass so comment stripping can never
    desync quote parity. Uses compiled C-engine regex jumps between delimiters for 10-30x speedup on
    large repositories while remaining bit-for-bit identical to char-by-char scanning.
    """
    if not text:
        return []
    out_lines: list[str] = []
    cur: list[str] = []
    n = len(text)
    i = 0
    block_depth = 0
    in_str = False
    raw_hashes = 0  # >0 when inside Lean raw string `r#..."#` (stores number of `#` delimiters)

    while i < n:
        if block_depth > 0:
            m = _STRIP_BLOCK_RE.search(text, i)
            if m is None:
                cur.append(" " * (n - i))
                break
            s = m.start()
            if s > i:
                cur.append(" " * (s - i))
            tok = m.group()
            if tok == "\n":
                out_lines.append("".join(cur))
                cur = []
                i = s + 1
            elif tok == "\r":
                i = s + 1
            elif tok == "/-":
                block_depth += 1
                cur.append("  ")
                i = s + 2
            else:  # "-/"
                block_depth -= 1
                cur.append("  ")
                i = s + 2
            continue

        if raw_hashes > 0:
            close_pat = '"' + ("#" * raw_hashes)
            end_c = text.find(close_pat, i)
            end_n = text.find("\n", i)
            end_r = text.find("\r", i)
            cands = [p for p in (end_c, end_n, end_r) if p != -1]
            if not cands:
                cur.append(" " * (n - i))
                break
            pos = min(cands)
            if pos > i:
                cur.append(" " * (pos - i))
            if pos == end_n:
                out_lines.append("".join(cur))
                cur = []
                i = pos + 1
            elif pos == end_r:
                i = pos + 1
            else:
                cur.append(" " * (1 + raw_hashes))
                i = pos + 1 + raw_hashes
                raw_hashes = 0
            continue

        if in_str:
            m = _STRIP_STR_RE.search(text, i)
            if m is None:
                cur.append(" " * (n - i))
                break
            s = m.start()
            if s > i:
                cur.append(" " * (s - i))
            tok = m.group()
            if tok == "\n":
                out_lines.append("".join(cur))
                cur = []
                i = s + 1
            elif tok == "\r":
                i = s + 1
            elif tok == '"':
                in_str = False
                cur.append(" ")
                i = s + 1
            else:
                cur.append(" " * len(tok))
                i = s + len(tok)
            continue

        # Normal code state
        m = _STRIP_NORMAL_RE.search(text, i)
        if m is None:
            cur.append(text[i:])
            break
        s = m.start()
        if s > i:
            cur.append(text[i:s])
        tok = m.group()
        if tok == "\n":
            out_lines.append("".join(cur))
            cur = []
            i = s + 1
        elif tok == "\r":
            i = s + 1
        elif tok == "/-":
            block_depth = 1
            cur.append("  ")
            i = s + 2
        elif tok == "--":
            end_n = text.find("\n", s + 2)
            end_r = text.find("\r", s + 2)
            if end_n == -1 and end_r == -1:
                break
            if end_n == -1:
                i = end_r
            elif end_r == -1:
                i = end_n
            else:
                i = end_n if end_n < end_r else end_r
        elif tok == "«":
            end = text.find("»", s + 1)
            if end != -1 and "\n" not in text[s:end]:
                cur.append(text[s : end + 1])
                i = end + 1
            else:
                cur.append("«")
                i = s + 1
        elif tok == "'":
            if s + 2 < n and text[s + 1] not in ("\\", "\n", "\r") and text[s + 2] == "'":
                cur.append(text[s : s + 3])
                i = s + 3
            elif s + 3 < n and text[s + 1] == "\\" and text[s + 2] not in ("\n", "\r") and text[s + 3] == "'":
                cur.append(text[s : s + 4])
                i = s + 4
            else:
                cur.append("'")
                i = s + 1
        elif tok == '"':
            in_str = True
            cur.append(" ")
            i = s + 1
        else:
            # Raw string candidate `r#+"` — only starts a raw string if `r` is not continuing an identifier.
            if s == 0 or not (text[s - 1].isalnum() or text[s - 1] in ("_", "'")):
                raw_hashes = len(tok) - 2
                cur.append(" " * len(tok))
                i = s + len(tok)
            else:
                # Identifier ending in `r` followed by `###"`: preserve `r###`, let next loop process `"`.
                cur.append(tok[:-1])
                i = s + len(tok) - 1

    if cur:
        out_lines.append("".join(cur))
    return out_lines


def _strip_meta_quotations_for_sorry(line: str) -> str:
    """Blank out single-line balanced Lean syntax quotes `` `(<cat>|...) `` and Qq quotes `q(...)`.

    Used only for T3 triage `local_sorry` detection so Mathlib tactic/widget meta code
    (e.g. `Mathlib/Tactic/Widget/Calc.lean` and `Mathlib/Tactic/TFAE.lean`) does not
    falsely taint thousands of downstream clean theorems. T0 kernel verification remains
    the soundness authority and catches any `sorryAx` emitted by macros or tactics.
    """
    if "`(" not in line and "q(" not in line:
        return line
    chars = list(line)
    n = len(chars)
    for pattern in (_SYNTAX_QUOTE_OPEN_RE, _QQ_QUOTE_OPEN_RE):
        for m in pattern.finditer(line):
            start = m.start()
            # Find the opening '(' inside the matched prefix.
            open_paren = line.find("(", start)
            if open_paren == -1:
                continue
            depth = 1
            j = open_paren + 1
            while j < n and depth > 0:
                if line[j] == "(":
                    depth += 1
                elif line[j] == ")":
                    depth -= 1
                j += 1
            if depth == 0:
                for k in range(start, j):
                    chars[k] = " "
    return "".join(chars)


def _sha256_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8", errors="replace")).hexdigest()


def parse_lakefile_toml(text: str) -> dict[str, Any]:
    """Parse lakefile.toml deterministically via stdlib tomllib."""
    out: dict[str, Any] = {
        "package_name": None,
        "src_dir": "",
        "lib_roots": [],
        "lib_src_dirs": {},
        "declared_deps": [],
    }
    try:
        doc = tomllib.loads(text)
    except Exception:
        return out
    if not isinstance(doc, dict):
        return out
    name = doc.get("name")
    if isinstance(name, str) and name.strip():
        out["package_name"] = name.strip()
    src_dir = doc.get("srcDir")
    if isinstance(src_dir, str):
        out["src_dir"] = _norm_rel_dir(src_dir)

    roots: list[str] = []
    lib_src_dirs: dict[str, str] = {}
    for section in ("lean_lib", "lean_exe"):
        entries = doc.get(section)
        if isinstance(entries, dict):
            entries = [entries]
        if not isinstance(entries, list):
            continue
        for item in entries:
            if not isinstance(item, dict):
                continue
            item_src = _norm_rel_dir(str(item.get("srcDir") or ""))
            raw_roots = item.get("roots")
            if isinstance(raw_roots, list) and raw_roots:
                for r in raw_roots:
                    rs = str(r).strip()
                    if rs:
                        roots.append(rs)
                        if item_src:
                            lib_src_dirs[rs] = item_src
            else:
                rname = item.get("root") if section == "lean_exe" else item.get("name")
                if isinstance(rname, str) and rname.strip():
                    rs = rname.strip()
                    roots.append(rs)
                    if item_src:
                        lib_src_dirs[rs] = item_src

    deps: list[str] = []
    reqs = doc.get("require")
    if isinstance(reqs, dict):
        reqs = [reqs]
    if isinstance(reqs, list):
        for req in reqs:
            if isinstance(req, dict):
                rname = req.get("name")
                if isinstance(rname, str) and rname.strip():
                    deps.append(rname.strip())

    out["lib_roots"] = sorted(dict.fromkeys(roots))
    out["lib_src_dirs"] = lib_src_dirs
    out["declared_deps"] = sorted(dict.fromkeys(deps))
    return out


def parse_lakefile_lean(text: str) -> dict[str, Any]:
    """Conservatively parse package/lib/srcDir/require metadata from lakefile.lean without running Lean."""
    out: dict[str, Any] = {
        "package_name": None,
        "src_dir": "",
        "lib_roots": [],
        "lib_src_dirs": {},
        "declared_deps": [],
    }
    roots: list[str] = []
    deps: list[str] = []
    src_dirs: list[str] = []

    for line in uncomment(text):
        s = line.strip()
        if not s:
            continue
        if out["package_name"] is None:
            m_pkg = _LAKE_LEAN_PKG_RE.match(s)
            if m_pkg:
                out["package_name"] = (m_pkg.group(1) or m_pkg.group(2) or "").strip() or None
        m_lib = _LAKE_LEAN_LIB_RE.match(s)
        if m_lib:
            r = (m_lib.group(1) or m_lib.group(2) or "").strip()
            if r:
                roots.append(r)
        m_exe = _LAKE_LEAN_EXE_RE.match(s)
        if m_exe:
            r = (m_exe.group(1) or m_exe.group(2) or "").strip()
            if r:
                roots.append(r)
        m_req = _LAKE_LEAN_REQ_RE.match(s)
        if m_req:
            d = (m_req.group(1) or m_req.group(2) or "").strip()
            if d:
                deps.append(d)
        m_sd = _LAKE_LEAN_SRCDIR_RE.search(s)
        if m_sd:
            sd = _norm_rel_dir(m_sd.group(1))
            if sd:
                src_dirs.append(sd)

    if src_dirs:
        out["src_dir"] = src_dirs[0]
    out["lib_roots"] = sorted(dict.fromkeys(roots))
    out["declared_deps"] = sorted(dict.fromkeys(deps))
    return out


def parse_lake_manifest(text: str) -> dict[str, Any]:
    """Parse lake-manifest.json to extract pinned dependency SHAs (mathlib, batteries, cslib)."""
    out: dict[str, Any] = {
        "deps": [],
        "mathlib_rev": None,
        "batteries_rev": None,
        "cslib_rev": None,
        "manifest_deps_hash": "",
    }
    try:
        doc = json.loads(text)
    except Exception:
        return out
    if not isinstance(doc, dict):
        return out
    raw_pkgs = doc.get("packages")
    if not isinstance(raw_pkgs, list):
        return out

    deps: list[dict[str, str]] = []
    mathlib_rev: str | None = None
    batteries_rev: str | None = None
    cslib_rev: str | None = None
    sig_parts: list[str] = []

    for item in raw_pkgs:
        if not isinstance(item, dict):
            continue
        # Handle both flat Lake v7+ entries and older nested `{"git": {...}}` shapes.
        pkg = item.get("git") if isinstance(item.get("git"), dict) else (
            item.get("path") if isinstance(item.get("path"), dict) else item
        )
        if not isinstance(pkg, dict):
            continue
        name = str(pkg.get("name") or item.get("name") or "").strip()
        if not name:
            continue
        rev_raw = str(pkg.get("rev") or "").strip()
        rev = rev_raw if re.fullmatch(r"[0-9a-fA-F]{7,40}", rev_raw) else ""
        url = str(pkg.get("url") or "").strip()
        scope = str(pkg.get("scope") or "").strip()
        pkg_type = str(pkg.get("type") or item.get("type") or ("git" if rev else "path")).strip()
        entry: dict[str, str] = {"name": name, "type": pkg_type}
        if rev:
            entry["rev"] = rev
        if url:
            entry["url"] = url
        if scope:
            entry["scope"] = scope
        deps.append(entry)

        nl = name.lower()
        url_l = url.lower().rstrip("/")
        if nl in ("mathlib", "mathlib4") and rev and mathlib_rev is None:
            mathlib_rev = rev
        elif nl in ("batteries", "std", "std4") and rev and batteries_rev is None:
            batteries_rev = rev
        elif (
            nl == "cslib"
            or url_l.endswith("github.com/leanprover/cslib")
            or url_l.endswith("github.com/leanprover/cslib.git")
        ) and rev and cslib_rev is None:
            cslib_rev = rev
        sig_parts.append(f"{nl}={rev or url or pkg_type}")

    deps.sort(key=lambda d: d["name"].lower())
    sig_parts.sort()
    out["deps"] = deps
    out["mathlib_rev"] = mathlib_rev
    out["batteries_rev"] = batteries_rev
    out["cslib_rev"] = cslib_rev
    out["manifest_deps_hash"] = (
        hashlib.sha256("\n".join(sig_parts).encode("utf-8")).hexdigest()[:24] if sig_parts else ""
    )
    return out


def discover_tree_lake_metadata(
    all_paths: Iterable[str],
    fetch_text_fn: Callable[[str], str | None] | None = None,
    *,
    max_toolchain_fetches: int = 8,
    max_roots_recorded: int = 64,
) -> dict[str, Any]:
    """Discover root and nested Lake project roots and Lean toolchains from a repository file list.

    Designed for `gigalean/crawler.py` so multi-project monorepos with nested
    `lean-toolchain` / `lakefile.{toml,lean}` no longer report `lean_toolchain=None`.
    """
    lake_dirs: set[str] = set()
    toolchain_paths: list[str] = []
    manifest_paths: list[str] = []

    for raw in all_paths:
        p = _norm_rel_path(raw)
        if not p or _is_ignored_path(p):
            continue
        base = p.rsplit("/", 1)[-1]
        if base in ("lakefile.toml", "lakefile.lean"):
            lake_dirs.add(_parent_dir(p))
        elif base == "lean-toolchain":
            toolchain_paths.append(p)
        elif base == "lake-manifest.json":
            manifest_paths.append(p)

    # Sort shallowest-first for deterministic priority.
    sorted_roots = sorted(lake_dirs, key=lambda d: (0 if not d else d.count("/") + 1, d))
    sorted_tcs = sorted(dict.fromkeys(toolchain_paths), key=lambda p: (p.count("/"), p))

    fetched_tcs: list[str] = []
    primary_tc: str | None = None
    if fetch_text_fn is not None and sorted_tcs:
        # Always fetch root lean-toolchain first if present; otherwise sample shallowest nested ones.
        to_fetch = sorted_tcs[: max(1, int(max_toolchain_fetches))]
        tc_by_path: dict[str, str] = {}
        for tcp in to_fetch:
            txt = fetch_text_fn(tcp)
            tc_val = normalize_toolchain_text(txt)
            if tc_val:
                tc_by_path[tcp] = tc_val
        if "lean-toolchain" in tc_by_path:
            primary_tc = tc_by_path["lean-toolchain"]
        elif tc_by_path:
            # Prefer the most common toolchain among shallowest subprojects, breaking ties shallowest-first.
            counts = Counter(tc_by_path.values())
            primary_tc = min(
                tc_by_path.items(),
                key=lambda kv: (-counts[kv[1]], kv[0].count("/"), kv[0]),
            )[1]
        fetched_tcs = sorted(dict.fromkeys(tc_by_path.values()))

    return {
        "has_lakefile": bool(sorted_roots),
        "has_lean_toolchain": bool(sorted_tcs),
        "lean_toolchain": primary_tc,
        "lean_toolchains": fetched_tcs,
        "lake_project_count": len(sorted_roots),
        "lake_project_roots": sorted_roots[:max_roots_recorded],
        "has_lake_manifest": bool(manifest_paths),
    }


def discover_lake_projects(
    repo_dir: Path,
    *,
    project_root: str | None = None,
) -> tuple[list[dict[str, Any]], set[str]]:
    """Discover Lake project roots in a local repository checkout.

    When ``project_root`` is provided as a non-empty relative path (e.g. ``receipts/foo/project``),
    only walks that subtree (while still inspecting ancestor directories for inherited
    ``lean-toolchain`` and ``lake-manifest.json`` files), avoiding O(monorepo) walks.

    Returns ``(projects, lakefile_lean_rel_paths)`` where each project dict includes:
    ``project_root``, ``lakefile_path``, ``lakefile_kind``, ``package_name``, ``src_dir``,
    ``lib_roots``, ``lib_src_dirs``, ``declared_deps``, ``lean_toolchain``, ``toolchain_path``,
    ``mathlib_rev``, ``batteries_rev``, ``manifest_deps_hash``, ``deps``, ``lakefile_findings``,
    and ``lakefile_alert``.
    """
    root_p = Path(repo_dir).resolve()
    scope_pr = _norm_rel_dir(project_root) if project_root else ""
    lakefiles_by_dir: dict[str, dict[str, Path]] = defaultdict(dict)
    toolchains_by_dir: dict[str, tuple[str, str]] = {}
    manifests_by_dir: dict[str, tuple[str, dict[str, Any]]] = {}
    lakefile_lean_paths: set[str] = set()

    if scope_pr:
        for anc in _ancestor_dirs(scope_pr):
            if anc == scope_pr:
                continue
            anc_dir = (root_p / anc) if anc else root_p
            if not anc_dir.is_dir():
                continue
            for fn in ("lean-toolchain", "lake-manifest.json"):
                full_p = anc_dir / fn
                if not full_p.is_file() or full_p.is_symlink():
                    continue
                rel_p = f"{anc}/{fn}" if anc else fn
                if fn == "lean-toolchain":
                    try:
                        tc = normalize_toolchain_text(full_p.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        tc = None
                    if tc:
                        toolchains_by_dir[anc] = (rel_p, tc)
                elif fn == "lake-manifest.json":
                    try:
                        parsed_m = parse_lake_manifest(full_p.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        parsed_m = {"deps": [], "mathlib_rev": None, "batteries_rev": None, "cslib_rev": None, "manifest_deps_hash": ""}
                    manifests_by_dir[anc] = (rel_p, parsed_m)

    walk_root = (root_p / scope_pr) if scope_pr else root_p
    if walk_root.is_dir():
        for dirpath, dirnames, filenames in os.walk(walk_root):
            dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIR_PARTS]
            rel_dir = _norm_rel_dir(Path(dirpath).relative_to(root_p).as_posix())
            for fn in filenames:
                if fn not in ("lakefile.toml", "lakefile.lean", "lean-toolchain", "lake-manifest.json"):
                    continue
                full_p = Path(dirpath) / fn
                if not full_p.is_file() or full_p.is_symlink():
                    continue
                rel_p = f"{rel_dir}/{fn}" if rel_dir else fn
                if fn in ("lakefile.toml", "lakefile.lean"):
                    lakefiles_by_dir[rel_dir][fn] = full_p
                    if fn == "lakefile.lean":
                        lakefile_lean_paths.add(rel_p)
                elif fn == "lean-toolchain":
                    try:
                        tc = normalize_toolchain_text(full_p.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        tc = None
                    if tc:
                        toolchains_by_dir[rel_dir] = (rel_p, tc)
                elif fn == "lake-manifest.json":
                    try:
                        parsed_m = parse_lake_manifest(full_p.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        parsed_m = {"deps": [], "mathlib_rev": None, "batteries_rev": None, "cslib_rev": None, "manifest_deps_hash": ""}
                    manifests_by_dir[rel_dir] = (rel_p, parsed_m)

    projects: list[dict[str, Any]] = []
    for proj_dir in sorted(lakefiles_by_dir.keys(), key=lambda d: (0 if not d else d.count("/") + 1, d)):
        files_map = lakefiles_by_dir[proj_dir]
        # Scan BOTH lakefile.toml and lakefile.lean if both exist for shell-exec/bidi alerts.
        lake_findings: list[dict[str, Any]] = []
        parsed_meta: dict[str, Any] = {
            "package_name": None,
            "src_dir": "",
            "lib_roots": [],
            "lib_src_dirs": {},
            "declared_deps": [],
        }

        primary_kind = "toml" if "lakefile.toml" in files_map else "lean"
        primary_fn = "lakefile.toml" if primary_kind == "toml" else "lakefile.lean"
        primary_rel = f"{proj_dir}/{primary_fn}" if proj_dir else primary_fn

        for fn in ("lakefile.toml", "lakefile.lean"):
            if fn not in files_map:
                continue
            rel_lf = f"{proj_dir}/{fn}" if proj_dir else fn
            try:
                txt = files_map[fn].read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            lake_findings.extend(scan_lakefile_text(rel_lf, txt))
            if fn == primary_fn:
                parsed_meta = parse_lakefile_toml(txt) if fn == "lakefile.toml" else parse_lakefile_lean(txt)

        # Resolve nearest lean-toolchain walking up from proj_dir to repo root.
        tc_val: str | None = None
        tc_path: str | None = None
        for anc in _ancestor_dirs(proj_dir):
            if anc in toolchains_by_dir:
                tc_path, tc_val = toolchains_by_dir[anc]
                break

        # Resolve nearest lake-manifest.json walking up from proj_dir to repo root.
        manifest_path: str | None = None
        manifest_meta: dict[str, Any] = {
            "deps": [],
            "mathlib_rev": None,
            "batteries_rev": None,
            "cslib_rev": None,
            "manifest_deps_hash": "",
        }
        for anc in _ancestor_dirs(proj_dir):
            if anc in manifests_by_dir:
                manifest_path, manifest_meta = manifests_by_dir[anc]
                break

        projects.append(
            {
                "project_root": proj_dir,
                "lakefile_path": primary_rel,
                "lakefile_kind": primary_kind,
                "package_name": parsed_meta.get("package_name"),
                "src_dir": parsed_meta.get("src_dir") or "",
                "lib_roots": list(parsed_meta.get("lib_roots") or []),
                "lib_src_dirs": dict(parsed_meta.get("lib_src_dirs") or {}),
                "declared_deps": list(parsed_meta.get("declared_deps") or []),
                "lean_toolchain": tc_val,
                "toolchain_path": tc_path,
                "manifest_path": manifest_path,
                "mathlib_rev": manifest_meta.get("mathlib_rev"),
                "batteries_rev": manifest_meta.get("batteries_rev"),
                "cslib_rev": manifest_meta.get("cslib_rev"),
                "manifest_deps_hash": manifest_meta.get("manifest_deps_hash") or "",
                "deps": list(manifest_meta.get("deps") or []),
                "lakefile_findings": lake_findings,
                "lakefile_alert": bool(lake_findings),
            }
        )

    return projects, lakefile_lean_paths


def assign_file_to_project(rel_path: str, project_roots_set: set[str]) -> str | None:
    """Return the deepest Lake project root directory owning ``rel_path``, or None."""
    if not project_roots_set:
        return None
    for anc in _ancestor_dirs(_parent_dir(rel_path)):
        if anc in project_roots_set:
            return anc
    return None


def _strip_guillemets(module_name: str) -> str:
    return ".".join(seg.strip("«»") for seg in module_name.split("."))


def derive_module_name(rel_path: str, project: dict[str, Any] | None) -> tuple[str, list[str]]:
    """Derive canonical Lean module name and optional fallback aliases for ``rel_path``."""
    p = _norm_rel_path(rel_path)
    proj_root = project["project_root"] if project is not None else ""
    if proj_root and p.startswith(proj_root + "/"):
        inner = p[len(proj_root) + 1 :]
    else:
        inner = p

    aliases: list[str] = []
    trimmed = inner

    if project is not None:
        # Check per-library srcDir overrides first.
        lib_src_dirs: dict[str, str] = project.get("lib_src_dirs") or {}
        matched_lib_src = False
        for lib_root, lsd in lib_src_dirs.items():
            if not lsd:
                continue
            prefix = f"{lsd}/"
            if inner.startswith(prefix):
                cand = inner[len(prefix) :]
                if cand == f"{lib_root}.lean" or cand.startswith(f"{lib_root}/"):
                    trimmed = cand
                    matched_lib_src = True
                    break
        if not matched_lib_src:
            src_dir = _norm_rel_dir(str(project.get("src_dir") or ""))
            if src_dir and inner.startswith(src_dir + "/"):
                trimmed = inner[len(src_dir) + 1 :]

        # Fallback alias when a lean_lib root sits under an unparsed subdirectory (e.g. `src/MyLib/Foo.lean`).
        for lib_root in project.get("lib_roots") or []:
            marker = f"/{lib_root}/"
            if marker in trimmed:
                sub = trimmed.split(marker, 1)[1]
                aliases.append(f"{lib_root}/{sub}".removesuffix(".lean").replace("/", "."))
            elif trimmed.endswith(f"/{lib_root}.lean"):
                aliases.append(lib_root)

    primary = trimmed.removesuffix(".lean").replace("/", ".")
    raw_alias = inner.removesuffix(".lean").replace("/", ".")
    if raw_alias != primary:
        aliases.append(raw_alias)
    return primary, [a for a in dict.fromkeys(aliases) if a and a != primary]


def analyze_lean_file(
    rel_path: str,
    text: str,
    *,
    is_core_compiler: bool = False,
) -> dict[str, Any]:
    """Perform exact static T3 analysis on one Lean 4 source file.

    Uses `gigalean.lean_source.uncomment` (nested block comment safe) and strips
    string literals before scanning for sorry/axiom/unsafe/native_decide tokens.
    """
    norm_path = _norm_rel_path(rel_path)
    fixture = is_fixture_path(norm_path)
    source_sha256 = _sha256_text(text)

    local_red_flag = False
    if not fixture and not is_core_compiler:
        if _BIDI_OVERRIDE_RE.search(text) or _PROMPT_INJECTION_RE.search(text):
            local_red_flag = True

    # Stream `uncomment(text)` lazily into `import_statements`, which stops at the first
    # non-import declaration instead of tokenizing the entire file twice.
    raw_import_entries = list(import_statements(uncomment(text)))
    import_line_nos = {int(imp["line"]) for imp in raw_import_entries if imp.get("line")}
    raw_imports = [str(imp["module"]) for imp in raw_import_entries]
    imports = list(dict.fromkeys(_strip_guillemets(m) for m in raw_imports if m))

    masked_lines = _strip_comments_and_strings(text)

    local_sorry = False
    local_axiom_false = False
    local_custom_axiom = False
    local_megatheorem_axiom = False
    local_native_decide = False
    local_unsafe_or_extern = False

    pending_megatheorem = False
    for line_no, code in enumerate(masked_lines, start=1):
        if line_no in import_line_nos:
            continue
        stripped = code.strip()
        if not stripped:
            continue

        if _MEGA_ATTR_RE.search(code):
            pending_megatheorem = True
            if stripped.startswith("@[") and "]" in stripped:
                rest_after_attr = stripped.rsplit("]", 1)[1].strip()
                if not rest_after_attr:
                    continue
                code = rest_after_attr
                stripped = rest_after_attr

        m_ax = _AXIOM_LINE_RE.match(code)
        if m_ax:
            ax_rest = m_ax.group(2)
            is_false = bool(_AXIOM_FALSE_RE.search(ax_rest))
            if is_false:
                if not is_core_compiler:
                    local_axiom_false = True
                    if not fixture:
                        local_red_flag = True
            elif pending_megatheorem:
                local_megatheorem_axiom = True
            elif not is_core_compiler:
                local_custom_axiom = True
            pending_megatheorem = False
            continue
        elif not stripped.startswith("@["):
            pending_megatheorem = False

        if (
            not _DIAGNOSTIC_CMD_RE.match(code)
            and not _INDUCTIVE_SORRY_CTOR_RE.match(code)
            and _SORRY_RE.search(_strip_meta_quotations_for_sorry(code))
        ):
            local_sorry = True
        if _NATIVE_DECIDE_RE.search(code):
            local_native_decide = True
        if not is_core_compiler and (_IMPL_EXTERN_CSIMP_RE.search(code) or _UNSAFE_DECL_RE.match(code)):
            local_unsafe_or_extern = True

    return {
        "path": norm_path,
        "source_sha256": source_sha256,
        "imports": imports,
        "is_fixture": fixture,
        "local_sorry": local_sorry,
        "local_axiom_false": local_axiom_false,
        "local_custom_axiom": local_custom_axiom,
        "local_megatheorem_axiom": local_megatheorem_axiom,
        "local_native_decide": local_native_decide,
        "local_unsafe_or_extern": local_unsafe_or_extern,
        "local_red_flag": local_red_flag,
    }


def _iterative_tarjan_scc(n: int, adj: list[list[int]]) -> list[list[int]]:
    """Iterative Tarjan's SCC returning components in reverse topological order (deps before dependants)."""
    index_counter = 0
    indices = [-1] * n
    lowlink = [0] * n
    on_stack = [False] * n
    tarjan_stack: list[int] = []
    sccs: list[list[int]] = []

    for start in range(n):
        if indices[start] != -1:
            continue
        # Explicit call stack frames: (node, next_neighbor_idx)
        call_stack: list[tuple[int, int]] = [(start, 0)]
        indices[start] = lowlink[start] = index_counter
        index_counter += 1
        tarjan_stack.append(start)
        on_stack[start] = True

        while call_stack:
            v, ni = call_stack[-1]
            neighbors = adj[v]
            if ni < len(neighbors):
                call_stack[-1] = (v, ni + 1)
                w = neighbors[ni]
                if indices[w] == -1:
                    indices[w] = lowlink[w] = index_counter
                    index_counter += 1
                    tarjan_stack.append(w)
                    on_stack[w] = True
                    call_stack.append((w, 0))
                elif on_stack[w]:
                    if indices[w] < lowlink[v]:
                        lowlink[v] = indices[w]
            else:
                call_stack.pop()
                if lowlink[v] == indices[v]:
                    comp: list[int] = []
                    while True:
                        w = tarjan_stack.pop()
                        on_stack[w] = False
                        comp.append(w)
                        if w == v:
                            break
                    sccs.append(comp)
                if call_stack:
                    parent = call_stack[-1][0]
                    if lowlink[v] < lowlink[parent]:
                        lowlink[parent] = lowlink[v]
    return sccs


def _classify_t3_status(
    *,
    transitive_red_flag: bool,
    project_lakefile_alert: bool,
    transitive_sorry: bool,
    transitive_custom_axiom: bool,
    transitive_unsafe_or_extern: bool,
    transitive_native_decide: bool,
) -> str:
    if transitive_red_flag or project_lakefile_alert:
        return "t3_alert"
    if transitive_sorry:
        return "t3_sorry"
    if transitive_custom_axiom:
        return "t3_axiom"
    if transitive_unsafe_or_extern:
        return "t3_unsafe"
    if transitive_native_decide:
        return "t3_native_decide"
    return "t3_clean"


def _classify_t0_eligibility(
    *,
    has_project: bool,
    has_toolchain: bool,
    project_lakefile_alert: bool,
    is_fixture: bool,
    local_red_flag: bool,
    transitive_red_flag: bool,
    local_sorry: bool,
    transitive_sorry: bool,
    local_any_axiom: bool,
    transitive_custom_axiom: bool,
    local_unsafe_or_extern: bool,
    transitive_unsafe_or_extern: bool,
    local_native_decide: bool,
    transitive_native_decide: bool,
) -> tuple[bool, str]:
    # Note: clean files under benchmark/example/test/demo paths (is_fixture=True) remain T0-eligible
    # so legitimate suites (PutnamBench, miniF2F, Mathlib examples) are not disqualified; tainted
    # negative fixtures are still rejected below via local/transitive sorry, axiom, or red flags.
    _ = is_fixture
    if project_lakefile_alert:
        return False, "lakefile_alert"
    if local_red_flag:
        return False, "local_red_flag"
    if transitive_red_flag:
        return False, "transitive_red_flag"
    if not has_project:
        return False, "no_lake_project"
    if not has_toolchain:
        return False, "no_lean_toolchain"
    if local_sorry:
        return False, "local_sorry"
    if transitive_sorry:
        return False, "transitive_sorry"
    if local_any_axiom:
        return False, "local_axiom"
    if transitive_custom_axiom:
        return False, "transitive_axiom"
    if local_unsafe_or_extern:
        return False, "local_unsafe"
    if transitive_unsafe_or_extern:
        return False, "transitive_unsafe"
    if local_native_decide:
        return False, "local_native_decide"
    if transitive_native_decide:
        return False, "transitive_native_decide"
    return True, ""


def _analyze_lean_file_batch(args: tuple[list[tuple[str, str]], bool]) -> list[dict[str, Any] | None]:
    """Top-level picklable worker for parallel Phase-1 T3 analysis on large repositories."""
    items, is_core = args
    results: list[dict[str, Any] | None] = []
    for fp_str, rel in items:
        try:
            src = Path(fp_str).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            results.append(None)
            continue
        results.append(analyze_lean_file(rel, src, is_core_compiler=is_core))
    return results


def audit_repo_directory(
    repo_dir: Path,
    *,
    full_name: str,
    head_sha: str | None = None,
    lean_files: list[Path] | None = None,
    project_root: str | None = None,
) -> dict[str, Any]:
    """Run nested Lake discovery + transitive T3 import-graph audit on a local checkout.

    When ``project_root`` is provided (e.g. ``""`` for the root Lake project or
    ``"receipts/foo/project"`` for a monorepo subproject), scopes discovery, file walking,
    and SCC hashing strictly to that single project while producing bit-for-bit identical
    per-file ``cone_sha256`` and project metadata as a full-repository audit.

    Complexity is strictly O(V + E) time and O(V + E) memory, safe for 100k+ file repositories.
    """
    raw_root_p = Path(repo_dir)
    root_p = raw_root_p.resolve()
    is_core = full_name.lower() in _CORE_COMPILER_LOWER
    target_pr = _norm_rel_dir(project_root) if project_root is not None else None

    all_projects, lakefile_lean_paths = discover_lake_projects(
        root_p,
        project_root=target_pr if target_pr else None,
    )
    projects_by_root: dict[str, dict[str, Any]] = {p["project_root"]: p for p in all_projects}
    project_roots_set = set(projects_by_root.keys())
    projects = (
        [p for p in all_projects if p["project_root"] == target_pr]
        if target_pr is not None
        else all_projects
    )

    if lean_files is None:
        discovered_files: list[Path] = []
        walk_root = (root_p / target_pr) if target_pr else root_p
        if walk_root.is_dir():
            for dirpath, dirnames, filenames in os.walk(walk_root):
                rel_dir = _norm_rel_dir(Path(dirpath).relative_to(root_p).as_posix())
                pruned: list[str] = []
                for d in dirnames:
                    if d in _IGNORED_DIR_PARTS:
                        continue
                    if target_pr is not None:
                        child_rel = f"{rel_dir}/{d}" if rel_dir else d
                        if child_rel in project_roots_set and child_rel != target_pr:
                            continue
                    pruned.append(d)
                dirnames[:] = pruned
                for fn in filenames:
                    if not fn.endswith(".lean"):
                        continue
                    fp = Path(dirpath) / fn
                    if fp.is_file() and not fp.is_symlink():
                        discovered_files.append(fp)
        discovered_files.sort()
    else:
        discovered_files = list(lean_files)

    # Phase 1: Analyze every non-lakefile .lean file locally and group by owning Lake project.
    file_entries: list[dict[str, Any]] = []
    files_by_group: dict[str | None, list[int]] = defaultdict(list)

    pending_files: list[tuple[Path, str, str | None]] = []
    for fp in discovered_files:
        fp_p = Path(fp)
        rel_p: Path | None = None
        for base in (root_p, raw_root_p):
            try:
                rel_p = fp_p.relative_to(base)
                break
            except ValueError:
                continue
        if rel_p is None:
            try:
                rel_p = fp_p.resolve().relative_to(root_p)
            except ValueError:
                continue
        rel = _norm_rel_path(rel_p.as_posix())
        if _is_ignored_path(rel) or rel in lakefile_lean_paths or rel.endswith("/lakefile.lean") or rel == "lakefile.lean":
            continue
        proj_root = assign_file_to_project(rel, project_roots_set)
        if target_pr is not None and proj_root != target_pr:
            continue
        pending_files.append((fp_p, rel, proj_root))

    analyzed_results: list[dict[str, Any] | None] | None = None
    cpu_cnt = os.cpu_count() or 1
    try:
        par_min = int(os.environ.get("GIGALEAN_T3_PARALLEL_MIN_FILES", "2048"))
    except ValueError:
        par_min = 2048
    if (
        len(pending_files) >= par_min
        and cpu_cnt >= 2
        and os.environ.get("GIGALEAN_T3_PARALLEL", "1") != "0"
    ):
        max_workers = min(24 if threading.active_count() <= 2 else 12, max(2, cpu_cnt // 2))
        batch_size = 512
        batches = [
            ([(str(fp_p), rel) for fp_p, rel, _ in pending_files[k : k + batch_size]], is_core)
            for k in range(0, len(pending_files), batch_size)
        ]
        try:
            ctx = multiprocessing.get_context("spawn")
            with ProcessPoolExecutor(max_workers=max_workers, mp_context=ctx) as ex:
                merged: list[dict[str, Any] | None] = []
                for batch_res in ex.map(_analyze_lean_file_batch, batches):
                    merged.extend(batch_res)
            if len(merged) == len(pending_files):
                analyzed_results = merged
        except Exception:
            analyzed_results = None

    if analyzed_results is None:
        analyzed_results = []
        for fp_p, rel, _ in pending_files:
            try:
                src = fp_p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                analyzed_results.append(None)
                continue
            analyzed_results.append(analyze_lean_file(rel, src, is_core_compiler=is_core))

    for (_, rel, proj_root), info in zip(pending_files, analyzed_results):
        if info is None:
            continue
        proj = projects_by_root.get(proj_root) if proj_root is not None else None
        mod_name, aliases = derive_module_name(rel, proj)
        info["project_root"] = proj_root
        info["module_name"] = mod_name
        info["module_aliases"] = aliases
        idx = len(file_entries)
        file_entries.append(info)
        files_by_group[proj_root].append(idx)

    # Phase 2: Per-project import resolution, Tarjan SCC transitive propagation, and cone_sha256.
    audited_files: list[dict[str, Any]] = [{} for _ in range(len(file_entries))]

    for proj_root, idxs in files_by_group.items():
        proj = projects_by_root.get(proj_root) if proj_root is not None else None
        tc_str = str((proj or {}).get("lean_toolchain") or "")
        manifest_deps_hash = str((proj or {}).get("manifest_deps_hash") or "")
        proj_alert = bool((proj or {}).get("lakefile_alert", False))

        # Build module_name -> local index map within this project group.
        mod_to_local: dict[str, int] = {}
        alias_counts: Counter[str] = Counter()
        alias_target: dict[str, int] = {}
        for local_i, global_i in enumerate(idxs):
            fe = file_entries[global_i]
            mod_to_local.setdefault(fe["module_name"], local_i)
            for al in fe["module_aliases"]:
                alias_counts[al] += 1
                alias_target[al] = local_i
        for al, cnt in alias_counts.items():
            if cnt == 1 and al not in mod_to_local:
                mod_to_local[al] = alias_target[al]

        n = len(idxs)
        adj: list[list[int]] = [[] for _ in range(n)]
        ext_imports_per_node: list[list[str]] = [[] for _ in range(n)]

        for local_i, global_i in enumerate(idxs):
            fe = file_entries[global_i]
            seen_deps: set[int] = set()
            ext_list: list[str] = []
            for imp in fe["imports"]:
                target = mod_to_local.get(imp)
                if target is not None:
                    if target != local_i and target not in seen_deps:
                        seen_deps.add(target)
                        adj[local_i].append(target)
                else:
                    ext_list.append(imp)
            ext_list.sort()
            ext_imports_per_node[local_i] = ext_list

        sccs = _iterative_tarjan_scc(n, adj)
        node_to_scc = [0] * n
        for scc_id, comp in enumerate(sccs):
            for v in comp:
                node_to_scc[v] = scc_id

        num_sccs = len(sccs)
        scc_sorry = [False] * num_sccs
        scc_axiom = [False] * num_sccs
        scc_unsafe = [False] * num_sccs
        scc_native = [False] * num_sccs
        scc_red = [False] * num_sccs
        scc_depth = [0] * num_sccs
        scc_culprits: list[list[str]] = [[] for _ in range(num_sccs)]
        scc_cone_hash: list[str] = [""] * num_sccs

        # Process SCCs in reverse topological order (dependencies guaranteed processed before dependants).
        for scc_id, comp in enumerate(sccs):
            t_sorry = False
            t_axiom = False
            t_unsafe = False
            t_native = False
            t_red = False
            max_child_depth = -1
            culprits: list[str] = []
            seen_culprits: set[str] = set()
            dep_scc_ids: set[int] = set()

            def _add_culprit(path_str: str) -> None:
                if len(culprits) < 3 and path_str not in seen_culprits:
                    seen_culprits.add(path_str)
                    culprits.append(path_str)

            for v in comp:
                fe = file_entries[idxs[v]]
                local_ax = fe["local_custom_axiom"] or fe["local_megatheorem_axiom"] or fe["local_axiom_false"]
                if fe["local_sorry"]:
                    t_sorry = True
                    _add_culprit(fe["path"])
                if local_ax:
                    t_axiom = True
                    _add_culprit(fe["path"])
                if fe["local_unsafe_or_extern"]:
                    t_unsafe = True
                    _add_culprit(fe["path"])
                if fe["local_native_decide"]:
                    t_native = True
                    _add_culprit(fe["path"])
                if fe["local_red_flag"]:
                    t_red = True
                    _add_culprit(fe["path"])
                for w in adj[v]:
                    wscc = node_to_scc[w]
                    if wscc != scc_id:
                        dep_scc_ids.add(wscc)

            for wscc in sorted(dep_scc_ids):
                if scc_sorry[wscc]:
                    t_sorry = True
                if scc_axiom[wscc]:
                    t_axiom = True
                if scc_unsafe[wscc]:
                    t_unsafe = True
                if scc_native[wscc]:
                    t_native = True
                if scc_red[wscc]:
                    t_red = True
                if scc_depth[wscc] > max_child_depth:
                    max_child_depth = scc_depth[wscc]
                for cp in scc_culprits[wscc]:
                    _add_culprit(cp)

            scc_sorry[scc_id] = t_sorry
            scc_axiom[scc_id] = t_axiom
            scc_unsafe[scc_id] = t_unsafe
            scc_native[scc_id] = t_native
            scc_red[scc_id] = t_red
            scc_depth[scc_id] = max_child_depth + 1 if dep_scc_ids else 0
            scc_culprits[scc_id] = culprits

            # Merkle-inductive dependency cone hash (invariant across repos/commits for identical cones).
            h = hashlib.sha256()
            h.update(f"cone-v1|{tc_str}|{manifest_deps_hash}|".encode("utf-8"))
            if len(comp) == 1:
                v = comp[0]
                fe = file_entries[idxs[v]]
                h.update(fe["source_sha256"].encode("ascii"))
                dep_hashes = sorted(
                    f"{file_entries[idxs[w]]['module_name']}:{scc_cone_hash[node_to_scc[w]]}"
                    for w in adj[v]
                )
                if dep_hashes:
                    h.update(b"|int:")
                    h.update(",".join(dep_hashes).encode("utf-8"))
                if ext_imports_per_node[v]:
                    h.update(b"|ext:")
                    h.update(",".join(ext_imports_per_node[v]).encode("utf-8"))
            else:
                # Rare cyclic import SCC: hash sorted members + external outgoing SCC hashes.
                member_sig = sorted(
                    f"{file_entries[idxs[v]]['module_name']}:{file_entries[idxs[v]]['source_sha256']}"
                    for v in comp
                )
                h.update(b"cycle:")
                h.update(",".join(member_sig).encode("utf-8"))
                ext_dep_hashes = sorted(scc_cone_hash[wscc] for wscc in dep_scc_ids)
                if ext_dep_hashes:
                    h.update(b"|int:")
                    h.update(",".join(ext_dep_hashes).encode("ascii"))
                all_ext = sorted({e for v in comp for e in ext_imports_per_node[v]})
                if all_ext:
                    h.update(b"|ext:")
                    h.update(",".join(all_ext).encode("utf-8"))
            scc_cone_hash[scc_id] = h.hexdigest()

        # Emit per-file audit records for this project group.
        for local_i, global_i in enumerate(idxs):
            fe = file_entries[global_i]
            scc_id = node_to_scc[local_i]
            local_any_axiom = fe["local_custom_axiom"] or fe["local_megatheorem_axiom"] or fe["local_axiom_false"]

            # Exclude self from tainted_by when this file itself is locally clean so culprits point upstream.
            tainted_by = [cp for cp in scc_culprits[scc_id] if cp != fe["path"]] if (
                not (fe["local_sorry"] or local_any_axiom or fe["local_unsafe_or_extern"] or fe["local_native_decide"] or fe["local_red_flag"])
            ) else list(scc_culprits[scc_id])

            t3_status = _classify_t3_status(
                transitive_red_flag=scc_red[scc_id],
                project_lakefile_alert=proj_alert,
                transitive_sorry=scc_sorry[scc_id],
                transitive_custom_axiom=scc_axiom[scc_id],
                transitive_unsafe_or_extern=scc_unsafe[scc_id],
                transitive_native_decide=scc_native[scc_id],
            )
            t0_ok, t0_reason = _classify_t0_eligibility(
                has_project=proj is not None,
                has_toolchain=bool(tc_str),
                project_lakefile_alert=proj_alert,
                is_fixture=fe["is_fixture"],
                local_red_flag=fe["local_red_flag"],
                transitive_red_flag=scc_red[scc_id],
                local_sorry=fe["local_sorry"],
                transitive_sorry=scc_sorry[scc_id],
                local_any_axiom=local_any_axiom,
                transitive_custom_axiom=scc_axiom[scc_id],
                local_unsafe_or_extern=fe["local_unsafe_or_extern"],
                transitive_unsafe_or_extern=scc_unsafe[scc_id],
                local_native_decide=fe["local_native_decide"],
                transitive_native_decide=scc_native[scc_id],
            )

            audited_files[global_i] = {
                "path": fe["path"],
                "project_root": proj_root,
                "module_name": fe["module_name"],
                "source_sha256": fe["source_sha256"],
                "cone_sha256": scc_cone_hash[scc_id],
                "is_fixture": fe["is_fixture"],
                "local_sorry": fe["local_sorry"],
                "local_custom_axiom": fe["local_custom_axiom"],
                "local_megatheorem_axiom": fe["local_megatheorem_axiom"],
                "local_axiom_false": fe["local_axiom_false"],
                "local_native_decide": fe["local_native_decide"],
                "local_unsafe_or_extern": fe["local_unsafe_or_extern"],
                "local_red_flag": fe["local_red_flag"],
                "transitive_sorry": scc_sorry[scc_id],
                "transitive_custom_axiom": scc_axiom[scc_id],
                "transitive_native_decide": scc_native[scc_id],
                "transitive_unsafe_or_extern": scc_unsafe[scc_id],
                "transitive_red_flag": scc_red[scc_id],
                "direct_internal_deps": len(adj[local_i]),
                "external_imports": len(ext_imports_per_node[local_i]),
                "imports": list(fe["imports"]),
                "cone_depth": scc_depth[scc_id],
                "t3_status": t3_status,
                "t0_eligible": t0_ok,
                "t0_ineligible_reason": t0_reason,
                "tainted_by": tainted_by,
            }

    # Phase 3: Roll up per-project and per-repo summaries.
    proj_stats: dict[str, dict[str, int]] = {
        p["project_root"]: {
            "lean_file_count": 0,
            "transitive_clean_files": 0,
            "t0_eligible_files": 0,
            "transitive_sorry_files": 0,
            "transitive_axiom_files": 0,
        }
        for p in projects
    }
    source_hashes: set[str] = set()
    cone_hashes: set[str] = set()
    eligible_cone_hashes: set[str] = set()

    total_files = len(audited_files)
    lake_owned_files = 0
    local_sorry_files = 0
    transitive_sorry_files = 0
    local_axiom_files = 0
    transitive_axiom_files = 0
    local_unsafe_files = 0
    transitive_unsafe_files = 0
    local_native_files = 0
    transitive_native_files = 0
    transitive_clean_files = 0
    t0_eligible_files = 0

    for af in audited_files:
        source_hashes.add(af["source_sha256"])
        cone_hashes.add(af["cone_sha256"])
        if af["local_sorry"]:
            local_sorry_files += 1
        if af["transitive_sorry"]:
            transitive_sorry_files += 1
        if af["local_custom_axiom"] or af["local_megatheorem_axiom"] or af["local_axiom_false"]:
            local_axiom_files += 1
        if af["transitive_custom_axiom"]:
            transitive_axiom_files += 1
        if af["local_unsafe_or_extern"]:
            local_unsafe_files += 1
        if af["transitive_unsafe_or_extern"]:
            transitive_unsafe_files += 1
        if af["local_native_decide"]:
            local_native_files += 1
        if af["transitive_native_decide"]:
            transitive_native_files += 1
        if af["t3_status"] == "t3_clean":
            transitive_clean_files += 1
        if af["t0_eligible"]:
            t0_eligible_files += 1
            eligible_cone_hashes.add(af["cone_sha256"])
        pr = af["project_root"]
        if pr is not None and pr in proj_stats:
            lake_owned_files += 1
            st = proj_stats[pr]
            st["lean_file_count"] += 1
            if af["t3_status"] == "t3_clean":
                st["transitive_clean_files"] += 1
            if af["t0_eligible"]:
                st["t0_eligible_files"] += 1
            if af["transitive_sorry"]:
                st["transitive_sorry_files"] += 1
            if af["transitive_custom_axiom"]:
                st["transitive_axiom_files"] += 1

    project_records: list[dict[str, Any]] = []
    tc_weights: Counter[str] = Counter()
    mathlib_revs: set[str] = set()
    cslib_revs: set[str] = set()
    lakefile_alert_count = 0

    for p in projects:
        st = proj_stats[p["project_root"]]
        tc = p.get("lean_toolchain")
        if tc:
            tc_weights[tc] += max(1, st["lean_file_count"])
        if p.get("mathlib_rev"):
            mathlib_revs.add(str(p["mathlib_rev"]))
        if p.get("cslib_rev"):
            cslib_revs.add(str(p["cslib_rev"]))
        if p.get("lakefile_alert"):
            lakefile_alert_count += 1
        project_records.append(
            {
                "project_root": p["project_root"],
                "lakefile_path": p["lakefile_path"],
                "lakefile_kind": p["lakefile_kind"],
                "package_name": p.get("package_name"),
                "src_dir": p.get("src_dir") or "",
                "lean_toolchain": tc,
                "toolchain_path": p.get("toolchain_path"),
                "mathlib_rev": p.get("mathlib_rev"),
                "batteries_rev": p.get("batteries_rev"),
                "cslib_rev": p.get("cslib_rev"),
                "manifest_deps_hash": p.get("manifest_deps_hash") or "",
                "deps": p.get("deps") or [],
                "lib_roots": p.get("lib_roots") or [],
                "lakefile_alert": bool(p.get("lakefile_alert")),
                "lakefile_findings": p.get("lakefile_findings") or [],
                **st,
            }
        )

    primary_tc: str | None = None
    if "" in projects_by_root and projects_by_root[""].get("lean_toolchain"):
        primary_tc = projects_by_root[""]["lean_toolchain"]
    elif tc_weights:
        primary_tc = tc_weights.most_common(1)[0][0]

    return {
        "repo": full_name,
        "head_sha": head_sha or "",
        "audited_at_utc": utcnow_iso(),
        "project_count": len(project_records),
        "primary_toolchain": primary_tc,
        "toolchains": sorted(tc_weights.keys()),
        "mathlib_revs": sorted(mathlib_revs),
        "cslib_revs": sorted(cslib_revs),
        "total_files": total_files,
        "lake_owned_files": lake_owned_files,
        "local_sorry_files": local_sorry_files,
        "transitive_sorry_files": transitive_sorry_files,
        "local_axiom_files": local_axiom_files,
        "transitive_axiom_files": transitive_axiom_files,
        "local_unsafe_files": local_unsafe_files,
        "transitive_unsafe_files": transitive_unsafe_files,
        "local_native_decide_files": local_native_files,
        "transitive_native_decide_files": transitive_native_files,
        "transitive_clean_files": transitive_clean_files,
        "t0_eligible_files": t0_eligible_files,
        "unique_source_hashes": len(source_hashes),
        "unique_cone_hashes": len(cone_hashes),
        "unique_eligible_cone_hashes": len(eligible_cone_hashes),
        "lakefile_alert_count": lakefile_alert_count,
        "projects": project_records,
        "files": audited_files,
    }


# ---------------------------------------------------------------------------
# Persistent SQLite T3 Audit & T0-Eligibility Store
# ---------------------------------------------------------------------------


def resolve_t3_db_path(
    repo_root: Path | None = None,
    *,
    decls_db_path: Path | str | None = None,
    explicit: Path | str | None = None,
) -> Path:
    """Resolve the persistent T3 audit SQLite DB path (`GIGALEAN_T3_DB` or sidecar next to decls DB)."""
    if explicit is not None:
        return Path(explicit).resolve()
    env_p = os.environ.get("GIGALEAN_T3_DB", "").strip()
    if env_p:
        return Path(env_p).resolve()
    if decls_db_path is not None:
        return (Path(decls_db_path).resolve().parent / "gigalean_t3_audit.db").resolve()
    decls_env = os.environ.get("GIGALEAN_DECLS_DB", "").strip()
    if decls_env:
        return (Path(decls_env).resolve().parent / "gigalean_t3_audit.db").resolve()
    base = Path(repo_root).resolve() if repo_root is not None else Path.cwd().resolve()
    return (base / ".cache" / "gigalean_t3_audit.db").resolve()


def _create_t3_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS repo_t3_state (
            repo TEXT PRIMARY KEY,
            head_sha TEXT NOT NULL DEFAULT '',
            project_count INTEGER NOT NULL DEFAULT 0,
            primary_toolchain TEXT,
            toolchains_json TEXT NOT NULL DEFAULT '[]',
            mathlib_revs_json TEXT NOT NULL DEFAULT '[]',
            total_files INTEGER NOT NULL DEFAULT 0,
            lake_owned_files INTEGER NOT NULL DEFAULT 0,
            local_sorry_files INTEGER NOT NULL DEFAULT 0,
            transitive_sorry_files INTEGER NOT NULL DEFAULT 0,
            local_axiom_files INTEGER NOT NULL DEFAULT 0,
            transitive_axiom_files INTEGER NOT NULL DEFAULT 0,
            local_unsafe_files INTEGER NOT NULL DEFAULT 0,
            transitive_unsafe_files INTEGER NOT NULL DEFAULT 0,
            local_native_decide_files INTEGER NOT NULL DEFAULT 0,
            transitive_native_decide_files INTEGER NOT NULL DEFAULT 0,
            transitive_clean_files INTEGER NOT NULL DEFAULT 0,
            t0_eligible_files INTEGER NOT NULL DEFAULT 0,
            unique_source_hashes INTEGER NOT NULL DEFAULT 0,
            unique_cone_hashes INTEGER NOT NULL DEFAULT 0,
            unique_eligible_cone_hashes INTEGER NOT NULL DEFAULT 0,
            lakefile_alert_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS lake_projects (
            project_id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo TEXT NOT NULL,
            project_root TEXT NOT NULL,
            lakefile_path TEXT NOT NULL,
            lakefile_kind TEXT NOT NULL,
            package_name TEXT,
            src_dir TEXT NOT NULL DEFAULT '',
            lean_toolchain TEXT,
            toolchain_path TEXT,
            mathlib_rev TEXT,
            batteries_rev TEXT,
            cslib_rev TEXT,
            manifest_deps_hash TEXT NOT NULL DEFAULT '',
            deps_json TEXT NOT NULL DEFAULT '[]',
            lib_roots_json TEXT NOT NULL DEFAULT '[]',
            lakefile_alert INTEGER NOT NULL DEFAULT 0,
            lean_file_count INTEGER NOT NULL DEFAULT 0,
            transitive_clean_files INTEGER NOT NULL DEFAULT 0,
            t0_eligible_files INTEGER NOT NULL DEFAULT 0,
            transitive_sorry_files INTEGER NOT NULL DEFAULT 0,
            transitive_axiom_files INTEGER NOT NULL DEFAULT 0,
            head_sha TEXT NOT NULL DEFAULT '',
            UNIQUE(repo, project_root)
        );
        CREATE TABLE IF NOT EXISTS file_t3_audit (
            repo TEXT NOT NULL,
            path TEXT NOT NULL,
            project_root TEXT,
            module_name TEXT NOT NULL,
            source_sha256 TEXT NOT NULL,
            cone_sha256 TEXT NOT NULL,
            is_fixture INTEGER NOT NULL DEFAULT 0,
            local_sorry INTEGER NOT NULL DEFAULT 0,
            local_custom_axiom INTEGER NOT NULL DEFAULT 0,
            local_megatheorem_axiom INTEGER NOT NULL DEFAULT 0,
            local_axiom_false INTEGER NOT NULL DEFAULT 0,
            local_native_decide INTEGER NOT NULL DEFAULT 0,
            local_unsafe_or_extern INTEGER NOT NULL DEFAULT 0,
            local_red_flag INTEGER NOT NULL DEFAULT 0,
            transitive_sorry INTEGER NOT NULL DEFAULT 0,
            transitive_custom_axiom INTEGER NOT NULL DEFAULT 0,
            transitive_native_decide INTEGER NOT NULL DEFAULT 0,
            transitive_unsafe_or_extern INTEGER NOT NULL DEFAULT 0,
            transitive_red_flag INTEGER NOT NULL DEFAULT 0,
            direct_internal_deps INTEGER NOT NULL DEFAULT 0,
            external_imports INTEGER NOT NULL DEFAULT 0,
            cone_depth INTEGER NOT NULL DEFAULT 0,
            t3_status TEXT NOT NULL,
            t0_eligible INTEGER NOT NULL DEFAULT 0,
            t0_ineligible_reason TEXT NOT NULL DEFAULT '',
            tainted_by_json TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY (repo, path)
        );
        CREATE INDEX IF NOT EXISTS idx_file_t3_cone ON file_t3_audit(cone_sha256);
        CREATE INDEX IF NOT EXISTS idx_file_t3_cone_cover ON file_t3_audit(cone_sha256, t0_eligible, repo, project_root);
        CREATE INDEX IF NOT EXISTS idx_file_t3_source ON file_t3_audit(source_sha256);
        CREATE INDEX IF NOT EXISTS idx_file_t3_eligible ON file_t3_audit(t0_eligible, repo);
        CREATE INDEX IF NOT EXISTS idx_file_t3_status ON file_t3_audit(repo, t3_status);
        CREATE INDEX IF NOT EXISTS idx_lake_projects_tc ON lake_projects(lean_toolchain, mathlib_rev);
        CREATE INDEX IF NOT EXISTS idx_lake_projects_repo ON lake_projects(repo);
        """
    )
    lp_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(lake_projects)").fetchall()}
    if "cslib_rev" not in lp_cols:
        conn.execute("ALTER TABLE lake_projects ADD COLUMN cslib_rev TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_lake_projects_cslib ON lake_projects(lean_toolchain, cslib_rev)")


def init_t3_audit_db(db_path: Path) -> Path:
    db_path = Path(db_path).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=60.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        _create_t3_schema(conn)
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(T3_SCHEMA_VERSION),))
        conn.commit()
    finally:
        conn.close()
    return db_path


def get_audited_repo_shas(db_path: Path) -> dict[str, str]:
    db_path = Path(db_path)
    if not db_path.is_file():
        return {}
    try:
        with sqlite3.connect(str(db_path), timeout=15.0) as conn:
            rows = conn.execute("SELECT repo, COALESCE(head_sha, '') FROM repo_t3_state").fetchall()
        return {str(r[0]): str(r[1]) for r in rows}
    except sqlite3.Error:
        return {}


def upsert_repo_t3_audit(db_path: Path, audit: dict[str, Any]) -> None:
    """Atomically persist one repository's Lake projects and full-file transitive T3 audit."""
    db_path = Path(db_path).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    repo = str(audit["repo"])
    head_sha = str(audit.get("head_sha") or "")
    now = str(audit.get("audited_at_utc") or utcnow_iso())

    conn = sqlite3.connect(str(db_path), timeout=120.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        _create_t3_schema(conn)

        conn.execute("DELETE FROM lake_projects WHERE repo = ?", (repo,))
        conn.execute("DELETE FROM file_t3_audit WHERE repo = ?", (repo,))

        proj_rows = [
            (
                repo,
                str(p["project_root"]),
                str(p["lakefile_path"]),
                str(p["lakefile_kind"]),
                p.get("package_name"),
                str(p.get("src_dir") or ""),
                p.get("lean_toolchain"),
                p.get("toolchain_path"),
                p.get("mathlib_rev"),
                p.get("batteries_rev"),
                p.get("cslib_rev"),
                str(p.get("manifest_deps_hash") or ""),
                json.dumps(p.get("deps") or [], ensure_ascii=False, separators=(",", ":")),
                json.dumps(p.get("lib_roots") or [], ensure_ascii=False, separators=(",", ":")),
                1 if p.get("lakefile_alert") else 0,
                int(p.get("lean_file_count") or 0),
                int(p.get("transitive_clean_files") or 0),
                int(p.get("t0_eligible_files") or 0),
                int(p.get("transitive_sorry_files") or 0),
                int(p.get("transitive_axiom_files") or 0),
                head_sha,
            )
            for p in (audit.get("projects") or [])
        ]
        if proj_rows:
            conn.executemany(
                """
                INSERT INTO lake_projects (
                    repo, project_root, lakefile_path, lakefile_kind, package_name, src_dir,
                    lean_toolchain, toolchain_path, mathlib_rev, batteries_rev, cslib_rev, manifest_deps_hash,
                    deps_json, lib_roots_json, lakefile_alert, lean_file_count,
                    transitive_clean_files, t0_eligible_files, transitive_sorry_files,
                    transitive_axiom_files, head_sha
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                proj_rows,
            )

        file_batch: list[tuple[Any, ...]] = []
        insert_file_sql = """
            INSERT INTO file_t3_audit (
                repo, path, project_root, module_name, source_sha256, cone_sha256,
                is_fixture, local_sorry, local_custom_axiom, local_megatheorem_axiom,
                local_axiom_false, local_native_decide, local_unsafe_or_extern, local_red_flag,
                transitive_sorry, transitive_custom_axiom, transitive_native_decide,
                transitive_unsafe_or_extern, transitive_red_flag,
                direct_internal_deps, external_imports, cone_depth,
                t3_status, t0_eligible, t0_ineligible_reason, tainted_by_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        for f in (audit.get("files") or []):
            file_batch.append(
                (
                    repo,
                    str(f["path"]),
                    f.get("project_root"),
                    str(f["module_name"]),
                    str(f["source_sha256"]),
                    str(f["cone_sha256"]),
                    1 if f.get("is_fixture") else 0,
                    1 if f.get("local_sorry") else 0,
                    1 if f.get("local_custom_axiom") else 0,
                    1 if f.get("local_megatheorem_axiom") else 0,
                    1 if f.get("local_axiom_false") else 0,
                    1 if f.get("local_native_decide") else 0,
                    1 if f.get("local_unsafe_or_extern") else 0,
                    1 if f.get("local_red_flag") else 0,
                    1 if f.get("transitive_sorry") else 0,
                    1 if f.get("transitive_custom_axiom") else 0,
                    1 if f.get("transitive_native_decide") else 0,
                    1 if f.get("transitive_unsafe_or_extern") else 0,
                    1 if f.get("transitive_red_flag") else 0,
                    int(f.get("direct_internal_deps") or 0),
                    int(f.get("external_imports") or 0),
                    int(f.get("cone_depth") or 0),
                    str(f["t3_status"]),
                    1 if f.get("t0_eligible") else 0,
                    str(f.get("t0_ineligible_reason") or ""),
                    json.dumps(f.get("tainted_by") or [], ensure_ascii=False, separators=(",", ":")),
                )
            )
            if len(file_batch) >= 10_000:
                conn.executemany(insert_file_sql, file_batch)
                file_batch.clear()
        if file_batch:
            conn.executemany(insert_file_sql, file_batch)
            file_batch.clear()

        conn.execute(
            """
            INSERT OR REPLACE INTO repo_t3_state (
                repo, head_sha, project_count, primary_toolchain, toolchains_json, mathlib_revs_json,
                total_files, lake_owned_files, local_sorry_files, transitive_sorry_files,
                local_axiom_files, transitive_axiom_files, local_unsafe_files, transitive_unsafe_files,
                local_native_decide_files, transitive_native_decide_files, transitive_clean_files,
                t0_eligible_files, unique_source_hashes, unique_cone_hashes,
                unique_eligible_cone_hashes, lakefile_alert_count, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                repo,
                head_sha,
                int(audit.get("project_count") or 0),
                audit.get("primary_toolchain"),
                json.dumps(audit.get("toolchains") or [], ensure_ascii=False, separators=(",", ":")),
                json.dumps(audit.get("mathlib_revs") or [], ensure_ascii=False, separators=(",", ":")),
                int(audit.get("total_files") or 0),
                int(audit.get("lake_owned_files") or 0),
                int(audit.get("local_sorry_files") or 0),
                int(audit.get("transitive_sorry_files") or 0),
                int(audit.get("local_axiom_files") or 0),
                int(audit.get("transitive_axiom_files") or 0),
                int(audit.get("local_unsafe_files") or 0),
                int(audit.get("transitive_unsafe_files") or 0),
                int(audit.get("local_native_decide_files") or 0),
                int(audit.get("transitive_native_decide_files") or 0),
                int(audit.get("transitive_clean_files") or 0),
                int(audit.get("t0_eligible_files") or 0),
                int(audit.get("unique_source_hashes") or 0),
                int(audit.get("unique_cone_hashes") or 0),
                int(audit.get("unique_eligible_cone_hashes") or 0),
                int(audit.get("lakefile_alert_count") or 0),
                now,
            ),
        )
        conn.executemany(
            "INSERT OR REPLACE INTO meta VALUES (?, ?)",
            [
                ("schema_version", str(T3_SCHEMA_VERSION)),
                ("updated_at_utc", now),
            ],
        )
        conn.commit()
    finally:
        conn.close()


def refresh_t3_meta_stats(db_path: Path) -> dict[str, int]:
    """Compute and persist corpus-wide `unique_eligible_cones` into `meta` for fast O(1) coverage reads."""
    db_path = Path(db_path).resolve()
    conn = sqlite3.connect(str(db_path), timeout=120.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        _create_t3_schema(conn)
        t0_elig = int(
            conn.execute("SELECT COALESCE(SUM(t0_eligible_files), 0) FROM repo_t3_state").fetchone()[0] or 0
        )
        unique_cones = int(
            conn.execute("SELECT COUNT(DISTINCT cone_sha256) FROM file_t3_audit WHERE t0_eligible = 1").fetchone()[0]
            or 0
        )
        now = utcnow_iso()
        conn.executemany(
            "INSERT OR REPLACE INTO meta VALUES (?, ?)",
            [
                ("unique_eligible_cones", str(unique_cones)),
                ("unique_eligible_cones_for_eligible_files", str(t0_elig)),
                ("unique_eligible_cones_updated_at_utc", now),
            ],
        )
        conn.commit()
        return {"t0_eligible_files": t0_elig, "unique_eligible_cones": unique_cones}
    finally:
        conn.close()


def _open_ro(db_path: Path) -> sqlite3.Connection:
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.execute("PRAGMA query_only = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def query_t3_summary(db_path: Path, *, top_pools: int = 20) -> dict[str, Any]:
    """Return corpus-wide transitive T3 audit, cross-repo deduplication, and T0-eligibility summary."""
    db_path = Path(db_path)
    if not db_path.is_file():
        return {
            "available": False,
            "schema_version": T3_SCHEMA_VERSION,
            "repos_audited": 0,
            "lake_projects": 0,
            "total_files": 0,
            "t0_eligible_files": 0,
            "unique_source_files": 0,
            "unique_cones": 0,
            "unique_t0_eligible_cones": 0,
            "top_toolchain_pools": [],
            "top_cslib_pools": [],
            "ineligible_reasons": {},
        }
    try:
        conn = _open_ro(db_path)
    except sqlite3.Error:
        return {"available": False, "schema_version": T3_SCHEMA_VERSION, "repos_audited": 0}
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        agg = conn.execute(
            """
            SELECT
                COUNT(*),
                COALESCE(SUM(project_count), 0),
                COALESCE(SUM(total_files), 0),
                COALESCE(SUM(lake_owned_files), 0),
                COALESCE(SUM(local_sorry_files), 0),
                COALESCE(SUM(transitive_sorry_files), 0),
                COALESCE(SUM(local_axiom_files), 0),
                COALESCE(SUM(transitive_axiom_files), 0),
                COALESCE(SUM(local_unsafe_files), 0),
                COALESCE(SUM(transitive_unsafe_files), 0),
                COALESCE(SUM(local_native_decide_files), 0),
                COALESCE(SUM(transitive_native_decide_files), 0),
                COALESCE(SUM(transitive_clean_files), 0),
                COALESCE(SUM(t0_eligible_files), 0),
                COALESCE(SUM(lakefile_alert_count), 0)
            FROM repo_t3_state
            """
        ).fetchone()
        (
            repos_audited,
            lake_projects_cnt,
            total_files,
            lake_owned_files,
            local_sorry,
            trans_sorry,
            local_axiom,
            trans_axiom,
            local_unsafe,
            trans_unsafe,
            local_native,
            trans_native,
            trans_clean,
            t0_eligible,
            lake_alerts,
        ) = [int(x or 0) for x in agg]

        uniq_sources = int(conn.execute("SELECT COUNT(DISTINCT source_sha256) FROM file_t3_audit").fetchone()[0] or 0)
        uniq_cones = int(conn.execute("SELECT COUNT(DISTINCT cone_sha256) FROM file_t3_audit").fetchone()[0] or 0)
        uniq_elig_cones = int(
            conn.execute("SELECT COUNT(DISTINCT cone_sha256) FROM file_t3_audit WHERE t0_eligible = 1").fetchone()[0] or 0
        )

        reasons = {
            str(r[0]): int(r[1])
            for r in conn.execute(
                """
                SELECT t0_ineligible_reason, COUNT(*)
                FROM file_t3_audit
                WHERE t0_eligible = 0 AND t0_ineligible_reason != ''
                GROUP BY t0_ineligible_reason
                ORDER BY COUNT(*) DESC, t0_ineligible_reason ASC
                """
            ).fetchall()
        }

        pools = [
            {
                "lean_toolchain": str(r[0] or ""),
                "mathlib_rev": r[1] or None,
                "projects": int(r[2] or 0),
                "repos": int(r[3] or 0),
                "lean_files": int(r[4] or 0),
                "t0_eligible_files": int(r[5] or 0),
            }
            for r in conn.execute(
                """
                SELECT
                    COALESCE(lean_toolchain, ''),
                    COALESCE(mathlib_rev, ''),
                    COUNT(*),
                    COUNT(DISTINCT repo),
                    COALESCE(SUM(lean_file_count), 0),
                    COALESCE(SUM(t0_eligible_files), 0)
                FROM lake_projects
                WHERE COALESCE(lean_toolchain, '') != ''
                GROUP BY COALESCE(lean_toolchain, ''), COALESCE(mathlib_rev, '')
                ORDER BY SUM(t0_eligible_files) DESC, SUM(lean_file_count) DESC
                LIMIT ?
                """,
                (max(1, min(int(top_pools), 100)),),
            ).fetchall()
        ]

        lp_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(lake_projects)").fetchall()}
        cslib_pools: list[dict[str, Any]] = []
        if "cslib_rev" in lp_cols:
            cslib_pools = [
                {
                    "lean_toolchain": str(r[0] or ""),
                    "mathlib_rev": r[1] or None,
                    "cslib_rev": str(r[2] or ""),
                    "projects": int(r[3] or 0),
                    "repos": int(r[4] or 0),
                    "lean_files": int(r[5] or 0),
                    "t0_eligible_files": int(r[6] or 0),
                }
                for r in conn.execute(
                    """
                    SELECT
                        COALESCE(lean_toolchain, ''),
                        COALESCE(mathlib_rev, ''),
                        COALESCE(cslib_rev, ''),
                        COUNT(*),
                        COUNT(DISTINCT repo),
                        COALESCE(SUM(lean_file_count), 0),
                        COALESCE(SUM(t0_eligible_files), 0)
                    FROM lake_projects
                    WHERE COALESCE(lean_toolchain, '') != '' AND COALESCE(cslib_rev, '') != ''
                    GROUP BY COALESCE(lean_toolchain, ''), COALESCE(mathlib_rev, ''), COALESCE(cslib_rev, '')
                    ORDER BY SUM(t0_eligible_files) DESC, SUM(lean_file_count) DESC
                    LIMIT ?
                    """,
                    (max(1, min(int(top_pools), 100)),),
                ).fetchall()
            ]

        dedup_savings_pct = (
            round(100.0 * (1.0 - (uniq_elig_cones / t0_eligible)), 2) if t0_eligible > 0 else 0.0
        )
        t0_eligible_pct = round(100.0 * t0_eligible / total_files, 2) if total_files > 0 else 0.0

        return {
            "available": True,
            "schema_version": int(meta.get("schema_version") or T3_SCHEMA_VERSION),
            "updated_at_utc": meta.get("updated_at_utc"),
            "repos_audited": repos_audited,
            "lake_projects": lake_projects_cnt,
            "total_files": total_files,
            "lake_owned_files": lake_owned_files,
            "local_sorry_files": local_sorry,
            "transitive_sorry_files": trans_sorry,
            "transitive_sorry_added": max(0, trans_sorry - local_sorry),
            "local_axiom_files": local_axiom,
            "transitive_axiom_files": trans_axiom,
            "transitive_axiom_added": max(0, trans_axiom - local_axiom),
            "local_unsafe_files": local_unsafe,
            "transitive_unsafe_files": trans_unsafe,
            "local_native_decide_files": local_native,
            "transitive_native_decide_files": trans_native,
            "transitive_clean_files": trans_clean,
            "t0_eligible_files": t0_eligible,
            "t0_eligible_pct": t0_eligible_pct,
            "lakefile_alert_projects": lake_alerts,
            "unique_source_files": uniq_sources,
            "unique_cones": uniq_cones,
            "unique_t0_eligible_cones": uniq_elig_cones,
            "eligible_cone_dedup_savings_pct": dedup_savings_pct,
            "ineligible_reasons": reasons,
            "top_toolchain_pools": pools,
            "top_cslib_pools": cslib_pools,
        }
    finally:
        conn.close()


def query_repo_t3(
    db_path: Path,
    repo: str,
    *,
    include_files: bool = False,
    t3_status: str | None = None,
    t0_eligible: bool | None = None,
    limit: int = 100,
) -> dict[str, Any] | None:
    """Fetch per-repository transitive T3 summary, discovered Lake projects, and optional file records."""
    db_path = Path(db_path)
    if not db_path.is_file():
        return None
    try:
        conn = _open_ro(db_path)
    except sqlite3.Error:
        return None
    try:
        row = conn.execute(
            """
            SELECT
                repo, head_sha, project_count, primary_toolchain, toolchains_json, mathlib_revs_json,
                total_files, lake_owned_files, local_sorry_files, transitive_sorry_files,
                local_axiom_files, transitive_axiom_files, local_unsafe_files, transitive_unsafe_files,
                local_native_decide_files, transitive_native_decide_files, transitive_clean_files,
                t0_eligible_files, unique_source_hashes, unique_cone_hashes,
                unique_eligible_cone_hashes, lakefile_alert_count, updated_at
            FROM repo_t3_state
            WHERE repo = ? COLLATE NOCASE
            """,
            (repo,),
        ).fetchone()
        if row is None:
            return None
        actual_repo = str(row[0])
        lp_cols = {str(c[1]) for c in conn.execute("PRAGMA table_info(lake_projects)").fetchall()}
        cslib_col = "cslib_rev" if "cslib_rev" in lp_cols else "NULL AS cslib_rev"
        projects = [
            {
                "project_root": str(p[0]),
                "lakefile_path": str(p[1]),
                "lakefile_kind": str(p[2]),
                "package_name": p[3],
                "src_dir": str(p[4] or ""),
                "lean_toolchain": p[5],
                "toolchain_path": p[6],
                "mathlib_rev": p[7],
                "batteries_rev": p[8],
                "cslib_rev": p[9],
                "manifest_deps_hash": str(p[10] or ""),
                "deps": json.loads(p[11] or "[]"),
                "lib_roots": json.loads(p[12] or "[]"),
                "lakefile_alert": bool(p[13]),
                "lean_file_count": int(p[14] or 0),
                "transitive_clean_files": int(p[15] or 0),
                "t0_eligible_files": int(p[16] or 0),
                "transitive_sorry_files": int(p[17] or 0),
                "transitive_axiom_files": int(p[18] or 0),
            }
            for p in conn.execute(
                f"""
                SELECT
                    project_root, lakefile_path, lakefile_kind, package_name, src_dir,
                    lean_toolchain, toolchain_path, mathlib_rev, batteries_rev, {cslib_col}, manifest_deps_hash,
                    deps_json, lib_roots_json, lakefile_alert, lean_file_count,
                    transitive_clean_files, t0_eligible_files, transitive_sorry_files,
                    transitive_axiom_files
                FROM lake_projects
                WHERE repo = ?
                ORDER BY project_root ASC
                """,
                (actual_repo,),
            ).fetchall()
        ]
        res: dict[str, Any] = {
            "repo": actual_repo,
            "head_sha": str(row[1] or ""),
            "project_count": int(row[2] or 0),
            "primary_toolchain": row[3],
            "toolchains": json.loads(row[4] or "[]"),
            "mathlib_revs": json.loads(row[5] or "[]"),
            "total_files": int(row[6] or 0),
            "lake_owned_files": int(row[7] or 0),
            "local_sorry_files": int(row[8] or 0),
            "transitive_sorry_files": int(row[9] or 0),
            "local_axiom_files": int(row[10] or 0),
            "transitive_axiom_files": int(row[11] or 0),
            "local_unsafe_files": int(row[12] or 0),
            "transitive_unsafe_files": int(row[13] or 0),
            "local_native_decide_files": int(row[14] or 0),
            "transitive_native_decide_files": int(row[15] or 0),
            "transitive_clean_files": int(row[16] or 0),
            "t0_eligible_files": int(row[17] or 0),
            "unique_source_hashes": int(row[18] or 0),
            "unique_cone_hashes": int(row[19] or 0),
            "unique_eligible_cone_hashes": int(row[20] or 0),
            "lakefile_alert_count": int(row[21] or 0),
            "updated_at_utc": str(row[22] or ""),
            "projects": projects,
        }
        if include_files:
            where = ["repo = ?"]
            params: list[Any] = [actual_repo]
            if t3_status:
                where.append("t3_status = ?")
                params.append(t3_status)
            if t0_eligible is not None:
                where.append("t0_eligible = ?")
                params.append(1 if t0_eligible else 0)
            lim = max(1, min(int(limit), 1000))
            params.append(lim)
            rows = conn.execute(
                f"""
                SELECT
                    path, project_root, module_name, source_sha256, cone_sha256,
                    is_fixture, local_sorry, transitive_sorry,
                    local_custom_axiom, local_megatheorem_axiom, transitive_custom_axiom,
                    local_native_decide, transitive_native_decide,
                    local_unsafe_or_extern, transitive_unsafe_or_extern,
                    direct_internal_deps, external_imports, cone_depth,
                    t3_status, t0_eligible, t0_ineligible_reason, tainted_by_json
                FROM file_t3_audit
                WHERE {' AND '.join(where)}
                ORDER BY path ASC
                LIMIT ?
                """,
                params,
            ).fetchall()
            res["files"] = [
                {
                    "path": str(r[0]),
                    "project_root": r[1],
                    "module_name": str(r[2]),
                    "source_sha256": str(r[3]),
                    "cone_sha256": str(r[4]),
                    "is_fixture": bool(r[5]),
                    "local_sorry": bool(r[6]),
                    "transitive_sorry": bool(r[7]),
                    "local_custom_axiom": bool(r[8]),
                    "local_megatheorem_axiom": bool(r[9]),
                    "transitive_custom_axiom": bool(r[10]),
                    "local_native_decide": bool(r[11]),
                    "transitive_native_decide": bool(r[12]),
                    "local_unsafe_or_extern": bool(r[13]),
                    "transitive_unsafe_or_extern": bool(r[14]),
                    "direct_internal_deps": int(r[15] or 0),
                    "external_imports": int(r[16] or 0),
                    "cone_depth": int(r[17] or 0),
                    "t3_status": str(r[18]),
                    "t0_eligible": bool(r[19]),
                    "t0_ineligible_reason": str(r[20] or ""),
                    "tainted_by": json.loads(r[21] or "[]"),
                }
                for r in rows
            ]
        return res
    finally:
        conn.close()


def query_file_t3(db_path: Path, repo: str, path: str) -> dict[str, Any] | None:
    """Fetch exact local + transitive T3 status, cone hash, upstream culprits, and cross-repo clone count for one file."""
    db_path = Path(db_path)
    if not db_path.is_file():
        return None
    norm_path = _norm_rel_path(path)
    try:
        conn = _open_ro(db_path)
    except sqlite3.Error:
        return None
    try:
        r = conn.execute(
            """
            SELECT
                repo, path, project_root, module_name, source_sha256, cone_sha256,
                is_fixture, local_sorry, local_custom_axiom, local_megatheorem_axiom,
                local_axiom_false, local_native_decide, local_unsafe_or_extern, local_red_flag,
                transitive_sorry, transitive_custom_axiom, transitive_native_decide,
                transitive_unsafe_or_extern, transitive_red_flag,
                direct_internal_deps, external_imports, cone_depth,
                t3_status, t0_eligible, t0_ineligible_reason, tainted_by_json
            FROM file_t3_audit
            WHERE repo = ? COLLATE NOCASE AND path = ?
            """,
            (repo, norm_path),
        ).fetchone()
        if r is None:
            return None
        cone_hash = str(r[5])
        src_hash = str(r[4])
        cone_copies = int(
            conn.execute("SELECT COUNT(*) FROM file_t3_audit WHERE cone_sha256 = ?", (cone_hash,)).fetchone()[0] or 1
        )
        src_copies = int(
            conn.execute("SELECT COUNT(*) FROM file_t3_audit WHERE source_sha256 = ?", (src_hash,)).fetchone()[0] or 1
        )
        proj_info = None
        if r[2] is not None:
            lp_cols = {str(c[1]) for c in conn.execute("PRAGMA table_info(lake_projects)").fetchall()}
            cslib_col = "cslib_rev" if "cslib_rev" in lp_cols else "NULL AS cslib_rev"
            pr = conn.execute(
                f"""
                SELECT lakefile_path, lean_toolchain, mathlib_rev, batteries_rev, {cslib_col}, head_sha
                FROM lake_projects
                WHERE repo = ? AND project_root = ?
                """,
                (str(r[0]), str(r[2])),
            ).fetchone()
            if pr is not None:
                proj_info = {
                    "project_root": str(r[2]),
                    "lakefile_path": str(pr[0]),
                    "lean_toolchain": pr[1],
                    "mathlib_rev": pr[2],
                    "batteries_rev": pr[3],
                    "cslib_rev": pr[4],
                    "head_sha": str(pr[5] or ""),
                }
        return {
            "repo": str(r[0]),
            "path": str(r[1]),
            "project_root": r[2],
            "project": proj_info,
            "module_name": str(r[3]),
            "source_sha256": src_hash,
            "cone_sha256": cone_hash,
            "source_copies_indexed": src_copies,
            "cone_copies_indexed": cone_copies,
            "is_fixture": bool(r[6]),
            "local": {
                "sorry": bool(r[7]),
                "custom_axiom": bool(r[8]),
                "megatheorem_axiom": bool(r[9]),
                "axiom_false": bool(r[10]),
                "native_decide": bool(r[11]),
                "unsafe_or_extern": bool(r[12]),
                "red_flag": bool(r[13]),
            },
            "transitive": {
                "sorry": bool(r[14]),
                "custom_axiom": bool(r[15]),
                "native_decide": bool(r[16]),
                "unsafe_or_extern": bool(r[17]),
                "red_flag": bool(r[18]),
            },
            "direct_internal_deps": int(r[19] or 0),
            "external_imports": int(r[20] or 0),
            "cone_depth": int(r[21] or 0),
            "t3_status": str(r[22]),
            "t0_eligible": bool(r[23]),
            "t0_ineligible_reason": str(r[24] or ""),
            "tainted_by": json.loads(r[25] or "[]"),
        }
    finally:
        conn.close()


def export_t0_work_queue(
    db_path: Path,
    *,
    limit: int = 1000,
    min_eligible_files: int = 1,
    toolchain: str | None = None,
) -> list[dict[str, Any]]:
    """Return prioritized Lake projects ready for Milestone 2/3 kernel T0 verification."""
    db_path = Path(db_path)
    if not db_path.is_file():
        return []
    try:
        conn = _open_ro(db_path)
    except sqlite3.Error:
        return []
    try:
        where = ["t0_eligible_files >= ?", "lakefile_alert = 0", "COALESCE(lean_toolchain, '') != ''"]
        params: list[Any] = [max(1, int(min_eligible_files))]
        if toolchain:
            where.append("lean_toolchain = ?")
            params.append(toolchain)
        params.append(max(1, min(int(limit), 10_000)))
        lp_cols = {str(c[1]) for c in conn.execute("PRAGMA table_info(lake_projects)").fetchall()}
        cslib_col = "cslib_rev" if "cslib_rev" in lp_cols else "NULL AS cslib_rev"
        rows = conn.execute(
            f"""
            SELECT
                repo, project_root, lakefile_path, lean_toolchain, mathlib_rev, batteries_rev,
                {cslib_col}, manifest_deps_hash, lean_file_count, t0_eligible_files, head_sha
            FROM lake_projects
            WHERE {' AND '.join(where)}
            ORDER BY t0_eligible_files DESC, repo ASC, project_root ASC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [
            {
                "repo": str(r[0]),
                "project_root": str(r[1]),
                "lakefile_path": str(r[2]),
                "lean_toolchain": str(r[3]),
                "mathlib_rev": r[4],
                "batteries_rev": r[5],
                "cslib_rev": r[6],
                "manifest_deps_hash": str(r[7] or ""),
                "lean_file_count": int(r[8] or 0),
                "t0_eligible_files": int(r[9] or 0),
                "head_sha": str(r[10] or ""),
            }
            for r in rows
        ]
    finally:
        conn.close()
