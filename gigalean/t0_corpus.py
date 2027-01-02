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

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from typing import Any, Callable, Iterable

from .common import utcnow_iso
from .ed25519 import (
    GIGALEAN_SIGNATURE_ALG,
    sign_gigalean_receipt,
    verify_gigalean_receipt_signature,
)
from .header_snapshots import (
    BWRAP_OVERLAY_MOUNT_PATH,
    BWRAP_STATS_MOUNT_DIR,
    build_sysroot_overlay,
    header_snapshots_enabled,
    list_ready_header_snapshots,
    read_snapshot_wrapper_stats,
    resolve_toolchain_dir,
    stdlib_snapshots_dir,
    supports_header_snapshots,
)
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
from .t3_audit import audit_repo_directory, parse_lake_manifest, resolve_t3_db_path

T0_RECEIPTS_SCHEMA_VERSION = 1

# Bump whenever a systemic verifier/pool-seeding fix ships so previously failed
# `(repo, project_root, head_sha)` runs automatically re-enter the queue once.
T0_VERIFIER_STRATEGY_VERSION = "v12-direct-units-dots-batch-rofs-submodules"
DEFAULT_FAILED_RETRY_HOURS = 168.0
DEFAULT_GIANT_PROJECT_FILE_THRESHOLD = 2000
DEFAULT_LANE2_BUILD_CHUNK_SIZE = 128
DEFAULT_LANE2_AUDIT_CHUNK_SIZE = 64

STANDARD_LEAN_AXIOMS: frozenset[str] = frozenset({"propext", "Classical.choice", "Quot.sound"})

VALID_T0_STATUSES: frozenset[str] = frozenset(
    {
        "t0_verified",
        "t0_rejected",
        "t0_build_error",
        "t0_timeout",
        "t0_toolchain_missing",
        "t0_clone_error",
    }
)

TERMINAL_FAILED_T0_STATUSES: frozenset[str] = frozenset(
    {
        "t0_rejected",
        "t0_build_error",
        "t0_timeout",
        "t0_toolchain_missing",
        "t0_clone_error",
    }
)


def make_pool_key(lean_toolchain: str | None, mathlib_rev: str | None) -> str:
    """Build canonical Mathlib pool key `<normalized_toolchain>|<mathlib_rev or ''>`."""
    tc = normalize_toolchain_id(lean_toolchain) if (lean_toolchain or "").strip() else ""
    rev = (mathlib_rev or "").strip().lower()
    return f"{tc}|{rev}"


def make_cslib_pool_key(
    lean_toolchain: str | None,
    mathlib_rev: str | None,
    cslib_rev: str | None,
) -> str:
    """Build canonical CSLib overlay pool key `<normalized_toolchain>|<mathlib_rev>|cslib:<cslib_rev>`."""
    tc = normalize_toolchain_id(lean_toolchain) if (lean_toolchain or "").strip() else ""
    mrev = (mathlib_rev or "").strip().lower()
    crev = (cslib_rev or "").strip().lower()
    return f"{tc}|{mrev}|cslib:{crev}"


# Only official upstream Lean 4 releases/RCs may be auto-installed by default on ephemeral Spot workers.
# Date-pinned Lean FRO nightlies require explicit `allow_nightlies=True` or `GIGALEAN_ALLOW_OFFICIAL_NIGHTLIES=1`.
_OFFICIAL_LEAN_TOOLCHAIN_RE = re.compile(r"^leanprover/lean4:v?4\.\d+\.\d+(?:-[A-Za-z0-9.]+)?$")
_OFFICIAL_LEAN_NIGHTLY_RE = re.compile(r"^leanprover/(?:lean4|lean4-nightly):nightly-\d{4}-\d{2}-\d{2}$")
_LEAN4_MINOR_RE = re.compile(r"^leanprover/lean4:v?4\.(\d+)\.(\d+)")
_UNKNOWN_TARGET_RE = re.compile(r"unknown (?:target|module)\s+[`'\"]?([A-Za-z0-9_.\u0080-\uffff-]+)[`'\"]?", re.IGNORECASE)
_HYGIENE_FAIL_FILE_RE = re.compile(r'\("([^"]+\.lean)",\s*\[')
_TOOLCHAIN_INSTALL_LOCKS_GUARD = threading.Lock()
_TOOLCHAIN_INSTALL_LOCKS: dict[str, threading.Lock] = {}

# Deployed turbo-lean 0.1.0 natively parses .olean formats up through Lean 4.37.x (requires >= 4.31.0).
# Projects on Mathlib, Lean < 4.31, Lean >= 4.38 (.olean v5), or unsupported Lakefile constructs
# automatically verify via Lane 2 (offline bwrap + pinned Lean 4 kernel build + kernel axiom/unsafe audit).
_LANE1_FALLBACK_MARKERS: tuple[str, ...] = (
    "CI static Lake config validation failed",
    "CI static module DAG validation failed",
    "Unresolved non-toolchain import",
    "Untrusted import-digest header parse failed",
    "Unsupported Lean toolchain",
    "unsupported .olean format",
    "precompileModules",
    "Unsupported effective Lean compiler flag",
    "lakefile.lean is not plain",
    "must be relative and free of `..`",
    "custom syntax delimiter token",
    "checking-weakening command",
    "Unsupported Lean syntax in",
    "Unsupported or unsafe Lean option",
    "CI native module build failed",
    "building the proof worker",
    "failed to build proof worker",
    "Nothing to build",
    "no targets specified",
    "No Lean files matched",
)

# Portable Lean 4 kernel axiom + unsafe auditor executed strictly inside offline bwrap.
# Uses an iterative `NameHashSet` worklist with a sound batch-union fast path (if the union of
# transitive axioms across all loaded modules is a subset of `{propext, Classical.choice, Quot.sound}`,
# every module in the batch is mathematically guaranteed clean in one pass; otherwise it binary-splits
# in memory without reloading `.olean`s). Calls `importModules` at most ONCE per OS process so a
# duplicate-declaration or broken-import error emits `SPLIT|<err>` and exits immediately, letting the
# OS reclaim 100% of mmap'd `.olean` pages instead of leaking multi-GiB arenas across retries.
_LEAN4_KERNEL_AUDIT_SCRIPT_TEMPLATE = """import Lean
open Lean

def isCompilerAuxUnsafe (n : Name) : Bool :=
  match n with
  | .str p s =>
    s == "_cstage1" || s == "_cstage2" || s == "_boxed" ||
    (s == "_impl" && match p with | .str _ "ctorIdx" => true | _ => false)
  | _ => false

def isStandardAxiom (n : Name) : Bool :=
  n == `propext || n == `Classical.choice || n == `Quot.sound

def collectUnionAxioms (env : Environment) (roots : Array Name) : NameSet := Id.run do
  let mut visited : NameHashSet := {}
  let mut axioms : NameSet := {}
  let mut stack : Array Name := roots
  while !stack.isEmpty do
    let n := stack[stack.size - 1]!
    stack := stack.pop
    if !visited.contains n then
      visited := visited.insert n
      match env.find? n with
      | none => pure ()
      | some (.axiomInfo _) =>
        axioms := axioms.insert n
      | some cinfo =>
        for u in __CINFO_USED_CONSTS__ do
          if !visited.contains u then
            stack := stack.push u
  return axioms

def emitModuleOk (env : Environment) (modName : Name) (axioms : NameSet) : IO Unit := do
  let some modIdx := env.getModuleIdx? modName | do
    IO.println s!"ERR|{modName}|module_not_found"
    (← IO.getStdout).flush
    return
  let mdata := env.header.moduleData[modIdx.toNat]!
  let mut declCount : Nat := 0
  let mut unsafeDecls : Array Name := #[]
  for n in mdata.constNames do
    if let some cinfo := env.find? n then
      declCount := declCount + 1
      if cinfo.isUnsafe && !isCompilerAuxUnsafe n then
        unsafeDecls := unsafeDecls.push n
  let axStr := ",".intercalate (axioms.toList.map toString)
  let uStr := ",".intercalate (unsafeDecls.toList.map toString)
  let impStr := ",".intercalate (mdata.imports.toList.map fun i => toString i.module)
  IO.println s!"OK|{modName}|decls={declCount}|axioms={axStr}|unsafe={uStr}|imports={impStr}"
  (← IO.getStdout).flush

partial def auditInEnv (env : Environment) (modNames : Array Name) : IO Unit := do
  if modNames.isEmpty then
    return
  let mut roots : Array Name := #[]
  let mut present : Array Name := #[]
  for m in modNames do
    match env.getModuleIdx? m with
    | none =>
      IO.println s!"ERR|{m}|module_not_found"
      (← IO.getStdout).flush
    | some modIdx =>
      present := present.push m
      let mdata := env.header.moduleData[modIdx.toNat]!
      for n in mdata.constNames do
        roots := roots.push n
  if present.isEmpty then
    return
  let axioms := collectUnionAxioms env roots
  let allStd := axioms.toList.all isStandardAxiom
  if allStd || present.size <= 1 then
    for m in present do
      emitModuleOk env m axioms
  else
    let mid := present.size / 2
    auditInEnv env (present.extract 0 mid)
    auditInEnv env (present.extract mid present.size)

def auditBatch (modNames : Array Name) : IO Unit := do
  if modNames.isEmpty then
    return
  let imports := modNames.map fun m => { module := m : Import }
  try
    let env ← importModules imports __IMPORT_OPTS__
    auditInEnv env modNames
  catch e =>
    let msg := (toString e).replace "\\n" " "
    if modNames.size <= 1 then
      for m in modNames do
        IO.println s!"ERR|{m}|{msg}"
        (← IO.getStdout).flush
    else
      IO.println s!"SPLIT|{msg}"
      (← IO.getStdout).flush

def parseModNameArg (a : String) : Name :=
  if a.contains '/' then
    (a.splitOn "/").foldl Name.mkStr Name.anonymous
  else
    (a.splitOn ".").foldl Name.mkStr Name.anonymous

def main (args : List String) : IO UInt32 := do
  initSearchPath (← findSysroot)
  let modNames := (args.map parseModNameArg).toArray
  if modNames.isEmpty then
    return 0
  auditBatch modNames
  return 0
"""


def _lean4_minor_version(toolchain: str | None) -> int | None:
    if not (toolchain or "").strip():
        return None
    tc_norm = normalize_toolchain_id(toolchain)
    m = _LEAN4_MINOR_RE.match(tc_norm)
    if m:
        return int(m.group(1))
    # Nightly toolchains from 2025+ have loadExts; older 2022-2024 nightlies may not.
    nm = re.search(r"nightly-(\d{4})-\d{2}-\d{2}$", tc_norm)
    if nm:
        return 20 if int(nm.group(1)) >= 2025 else 10
    return None


def _render_kernel_audit_script(toolchain: str | None = None) -> str:
    """Render `_gigalean_t0_audit.lean` compatible with the project's pinned Lean 4 version."""
    minor = _lean4_minor_version(toolchain)
    # `Lean.importModules`'s `(loadExts := false)` parameter was added in Lean 4.18.
    import_opts = "{} (trustLevel := 0) (loadExts := false)" if (minor is None or minor >= 18) else "{} (trustLevel := 0)"
    # `ConstantInfo.getUsedConstantsAsSet` was introduced around Lean 4.10-4.14; older toolchains
    # expose `Expr.getUsedConstants` directly on `type`, `value?`, inductives, and recursor rules.
    if minor is None or minor >= 15:
        used_consts_expr = "cinfo.getUsedConstantsAsSet.toList"
    else:
        used_consts_expr = (
            "(cinfo.type.getUsedConstants ++ "
            "(match cinfo.value? with | some v => v.getUsedConstants | none => #[]) ++ "
            "(match cinfo with "
            "| .inductInfo ind => ind.ctors.toArray "
            "| .recInfo r => r.rules.foldl (fun acc rule => acc ++ rule.rhs.getUsedConstants) #[] "
            "| _ => #[])).toList"
        )
    return (
        _LEAN4_KERNEL_AUDIT_SCRIPT_TEMPLATE
        .replace("__IMPORT_OPTS__", import_opts)
        .replace("__CINFO_USED_CONSTS__", used_consts_expr)
    )


_LEAN4_KERNEL_AUDIT_SCRIPT = _render_kernel_audit_script("leanprover/lean4:v4.36.0")


def _extract_lake_build_error(stdout: str, stderr: str, *, max_chars: int = 560) -> str:
    """Extract actionable Lean/Lake error lines without letting local-changes warnings hide stdout errors."""
    combined = ((stdout or "") + "\n" + (stderr or "")).splitlines()
    filtered: list[str] = []
    skip_next_path = False
    for raw_ln in combined:
        ln = raw_ln.strip()
        if not ln:
            continue
        if ln.startswith("warning:") and "has local changes" in ln:
            skip_next_path = True
            continue
        if skip_next_path and ("/.lake/packages/" in ln or ln.startswith(".lake/packages/")):
            skip_next_path = False
            continue
        skip_next_path = False
        filtered.append(ln)

    error_snippets: list[str] = []
    for i, ln in enumerate(filtered):
        low = ln.lower()
        if (
            ln.startswith("error:")
            or ln.startswith("✖")
            or ": error:" in low
            or "error(" in low
            or "fatal:" in low
        ):
            if ln == "error: build failed" and error_snippets:
                continue
            error_snippets.append(ln)
            if i + 1 < len(filtered) and (
                filtered[i + 1].startswith("file:") or filtered[i + 1].startswith("fatal:")
            ):
                error_snippets.append(filtered[i + 1])

    chosen = "\n".join(error_snippets[-8:]) if error_snippets else "\n".join(filtered[-8:])
    if len(chosen) > max_chars:
        chosen = chosen[-max_chars:]
    return chosen.strip()


def _toolchain_nightly_aliases(tc_norm: str) -> list[str]:
    out = [tc_norm]
    if tc_norm.startswith("leanprover/lean4:nightly-"):
        out.append("leanprover/lean4-nightly:" + tc_norm.split(":", 1)[1])
    elif tc_norm.startswith("leanprover/lean4-nightly:nightly-"):
        out.append("leanprover/lean4:" + tc_norm.split(":", 1)[1])
    elif tc_norm.startswith("leanprover/lean4:"):
        tag = tc_norm.split(":", 1)[1]
        if tag and tag[0].isdigit():
            out.append(f"leanprover/lean4:v{tag}")
        elif tag.startswith("v") and len(tag) > 1 and tag[1].isdigit():
            out.append(f"leanprover/lean4:{tag[1:]}")
    return out


def is_turbo_lean_compatible_toolchain(toolchain: str | None) -> bool:
    """Return True if `toolchain` falls within turbo-lean's native .olean version range (default 4.31..4.37)."""
    if not (toolchain or "").strip():
        return False
    tc_norm = normalize_toolchain_id(toolchain)
    m = _LEAN4_MINOR_RE.match(tc_norm)
    if not m:
        return False
    minor = int(m.group(1))
    min_m = int(os.environ.get("GIGALEAN_TURBO_LEAN_MIN_MINOR", "31") or "31")
    max_m = int(os.environ.get("GIGALEAN_TURBO_LEAN_MAX_MINOR", "37") or "37")
    return min_m <= minor <= max_m


def _parse_hygiene_failed_files(error_text: str) -> list[str]:
    """Extract offending project-relative `.lean` paths from `CI Hygiene & Axiom Gate FAILED` output."""
    if "CI Hygiene & Axiom Gate FAILED" not in (error_text or ""):
        return []
    found: list[str] = []
    for m in _HYGIENE_FAIL_FILE_RE.finditer(error_text):
        p = m.group(1).replace("\\", "/").lstrip("./")
        if p and p not in found:
            found.append(p)
    return found


def _should_fallback_to_lane2(error_text: str) -> bool:
    txt = error_text or ""
    if "CI Hygiene & Axiom Gate FAILED" in txt:
        return False
    return any(marker in txt for marker in _LANE1_FALLBACK_MARKERS)


def _extract_project_cslib_rev(proj_dir: Path, proj_meta: dict[str, Any]) -> str | None:
    """Resolve pinned `cslib` commit SHA from project audit metadata or `lake-manifest.json`."""
    direct = str(proj_meta.get("cslib_rev") or "").strip()
    if direct:
        return direct
    for dep in proj_meta.get("deps") or []:
        if not isinstance(dep, dict):
            continue
        nl = str(dep.get("name") or "").strip().lower()
        url_l = str(dep.get("url") or "").strip().lower().rstrip("/")
        rev = str(dep.get("rev") or "").strip()
        if rev and (
            nl == "cslib"
            or url_l.endswith("github.com/leanprover/cslib")
            or url_l.endswith("github.com/leanprover/cslib.git")
        ):
            return rev
    manifest_p = proj_dir / "lake-manifest.json"
    if manifest_p.is_file():
        try:
            parsed = parse_lake_manifest(manifest_p.read_text(encoding="utf-8", errors="replace"))
            crev = str(parsed.get("cslib_rev") or "").strip()
            if crev:
                return crev
        except OSError:
            pass
    return None


_CSLIB_LAKEFILE_DEP_RE = re.compile(
    r"""(?:github\.com/leanprover/cslib(?:\.git)?(?![A-Za-z0-9_.-])|"""
    r"""\bname\s*=\s*["']cslib["']|"""
    r"""\brequire\s+(?:«cslib»|["']cslib["']|cslib(?![A-Za-z0-9_'-])))""",
    re.IGNORECASE,
)


def _project_uses_cslib(proj_dir: Path, proj_meta: dict[str, Any], files: list[dict[str, Any]]) -> bool:
    if _extract_project_cslib_rev(proj_dir, proj_meta):
        return True
    for dep in proj_meta.get("declared_deps") or []:
        if str(dep).strip().lower() == "cslib":
            return True
    manifest_p = proj_dir / "lake-manifest.json"
    if manifest_p.is_file():
        try:
            parsed = parse_lake_manifest(manifest_p.read_text(encoding="utf-8", errors="replace"))
            for d in parsed.get("deps") or []:
                nl = str(d.get("name") or "").strip().lower()
                url_l = str(d.get("url") or "").strip().lower().rstrip("/")
                if (
                    nl == "cslib"
                    or url_l.endswith("github.com/leanprover/cslib")
                    or url_l.endswith("github.com/leanprover/cslib.git")
                ):
                    return True
        except OSError:
            pass
    for lf_name in ("lakefile.toml", "lakefile.lean"):
        lf = proj_dir / lf_name
        if lf.is_file():
            try:
                txt = lf.read_text(encoding="utf-8", errors="replace")
                if _CSLIB_LAKEFILE_DEP_RE.search(txt):
                    return True
            except OSError:
                pass
    pr_norm = str(proj_meta.get("project_root") or "").replace("\\", "/").strip("/")
    for f in files[:25]:
        rel_in_proj = _project_rel_path(str(f.get("path") or ""), pr_norm)
        fp = proj_dir / rel_in_proj
        if not fp.is_file():
            continue
        try:
            head = fp.read_text(encoding="utf-8", errors="replace")[:4096]
            if re.search(r"^\s*(?:public\s+)?import\s+Cslib(?:\.|\s|$)", head, re.MULTILINE):
                return True
        except OSError:
            pass
    return False


def _resolve_in_repo_path_mathlib_rev(proj_dir: Path, repo_root: Path) -> str | None:
    """Resolve 1-hop `mathlib_rev` from an in-repo sibling path dep or shared `packagesDir` owner.

    Handles monorepos (e.g. `anthropics/crypto-notes/notes/000126/lean`) whose `packagesDir` or
    `type == "path"` dependency points to a sibling note (e.g. `../../000017-...`) that pins the
    shared `mathlib_rev` in its `lake-manifest.json`.
    """
    from .t0_pools import resolve_project_packages_dir

    proj_p = Path(proj_dir).resolve()
    repo_p = Path(repo_root).resolve()
    candidate_dirs: list[Path] = []
    seen_dirs: set[Path] = {proj_p}

    def _add_cand(p: Path) -> None:
        try:
            res = p.resolve()
        except OSError:
            return
        if res not in seen_dirs and res.is_dir() and res.is_relative_to(repo_p):
            seen_dirs.add(res)
            candidate_dirs.append(res)

    # 1. Shared parent `packagesDir` owner (e.g. `../../000017-.../.lake/packages` -> `../../000017-...`)
    try:
        pkgs_p = resolve_project_packages_dir(proj_p, repo_root=repo_p)
        if pkgs_p.name == "packages" and pkgs_p.parent.name == ".lake":
            _add_cand(pkgs_p.parent.parent)
    except Exception:
        pass

    # 2. 1-hop `type == "path"` deps in `lake-manifest.json`
    m_path = proj_p / "lake-manifest.json"
    if m_path.is_file():
        try:
            mdoc = json.loads(m_path.read_text(encoding="utf-8"))
        except Exception:
            mdoc = None
        if isinstance(mdoc, dict) and isinstance(mdoc.get("packages"), list):
            for item in mdoc.get("packages") or []:
                if not isinstance(item, dict):
                    continue
                pkg = item.get("path") if isinstance(item.get("path"), dict) else item
                if not isinstance(pkg, dict):
                    continue
                pt = str(pkg.get("type") or item.get("type") or "").strip().lower()
                raw_d = str(pkg.get("dir") or "").strip()
                if pt == "path" and raw_d:
                    _add_cand(proj_p / raw_d)

    # 3. 1-hop `[[require]]` `path = "..."` entries in `lakefile.toml`
    toml_p = proj_p / "lakefile.toml"
    if toml_p.is_file():
        try:
            tdoc = tomllib.loads(toml_p.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            tdoc = None
        if isinstance(tdoc, dict):
            reqs = tdoc.get("require")
            if isinstance(reqs, dict):
                reqs = [reqs]
            if isinstance(reqs, list):
                for req in reqs:
                    if isinstance(req, dict):
                        rp = str(req.get("path") or "").strip()
                        if rp:
                            _add_cand(proj_p / rp)

    for cdir in candidate_dirs:
        cm = cdir / "lake-manifest.json"
        if not cm.is_file():
            continue
        try:
            parsed = parse_lake_manifest(cm.read_text(encoding="utf-8", errors="replace"))
            mrev = str(parsed.get("mathlib_rev") or "").strip()
            if mrev:
                return mrev
        except OSError:
            continue
    return None


def _project_uses_mathlib(proj_dir: Path, proj_meta: dict[str, Any], files: list[dict[str, Any]]) -> bool:
    if proj_meta.get("mathlib_rev"):
        return True
    for dep in proj_meta.get("declared_deps") or []:
        if str(dep).strip().lower() in ("mathlib", "mathlib4"):
            return True
    for lf_name in ("lakefile.toml", "lakefile.lean", "lake-manifest.json"):
        lf = proj_dir / lf_name
        if lf.is_file():
            try:
                txt = lf.read_text(encoding="utf-8", errors="replace").lower()
                if "mathlib" in txt:
                    return True
            except OSError:
                pass
    pr_norm = str(proj_meta.get("project_root") or "").replace("\\", "/").strip("/")
    for f in files[:25]:
        rel_in_proj = _project_rel_path(str(f.get("path") or ""), pr_norm)
        fp = proj_dir / rel_in_proj
        if not fp.is_file():
            continue
        try:
            head = fp.read_text(encoding="utf-8", errors="replace")[:4096]
            if re.search(r"^\s*import\s+Mathlib(?:\.|\s|$)", head, re.MULTILINE):
                return True
        except OSError:
            pass
    return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _strip_lean_guillemets(name: str) -> str:
    """Normalize Lean `Name` printing (e.g. `«2008».Putnam2008A1` -> `2008.Putnam2008A1`)."""
    return (name or "").strip().replace("\u00ab", "").replace("\u00bb", "")


def _parse_kernel_audit_output(stdout: str) -> dict[str, dict[str, Any]]:
    """Parse `OK|<mod>|decls=...|axioms=...|unsafe=...|imports=...` and `ERR|<mod>|...` lines."""
    out: dict[str, dict[str, Any]] = {}
    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("OK|"):
            parts = line.split("|")
            if len(parts) < 5:
                continue
            mod = _strip_lean_guillemets(parts[1])
            kv: dict[str, str] = {}
            for seg in parts[2:]:
                if "=" in seg:
                    k, v = seg.split("=", 1)
                    kv[k.strip()] = v.strip()
            axioms = [a.strip() for a in kv.get("axioms", "").split(",") if a.strip()]
            unsafes = [u.strip() for u in kv.get("unsafe", "").split(",") if u.strip()]
            imports = [
                _strip_lean_guillemets(i)
                for i in kv.get("imports", "").split(",")
                if _strip_lean_guillemets(i)
            ]
            try:
                decls = int(kv.get("decls", "0"))
            except ValueError:
                decls = 0
            out[mod] = {
                "ok": True,
                "decls": decls,
                "axioms": sorted(set(axioms)),
                "unsafe": sorted(set(unsafes)),
                "imports": imports,
                "error": "",
            }
        elif line.startswith("ERR|"):
            parts = line.split("|", 2)
            if len(parts) >= 2:
                mod = _strip_lean_guillemets(parts[1])
                out[mod] = {
                    "ok": False,
                    "decls": 0,
                    "axioms": [],
                    "unsafe": [],
                    "imports": [],
                    "error": parts[2].strip() if len(parts) > 2 else "audit error",
                }
    return out


_IMPORT_FAILED_MOD_RE = re.compile(
    r"import\s+[`'\"]?([A-Za-z0-9_.\u0080-\uffff'«»-]+)[`'\"]?\s+failed",
    re.IGNORECASE,
)
_LEAN_HEADER_IMPORT_RE = re.compile(
    r"^\s*(?:(?:public|private|meta)\s+)*import\s+([A-Za-z0-9_.\u0080-\uffff'«»-]+)"
)


def _parse_kernel_audit_signals(stdout: str) -> tuple[str | None, bool, str]:
    """Parse out-of-process `SPLIT|<err>` or `CONFLICT|<mod>|<err>` signals from `_gigalean_t0_audit.lean`."""
    conflict_mod: str | None = None
    needs_split = False
    err_msg = ""
    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if line.startswith("CONFLICT|"):
            parts = line.split("|", 2)
            if len(parts) >= 2:
                cand = parts[1].strip().replace("\u00ab", "").replace("\u00bb", "")
                conflict_mod = cand or conflict_mod
                needs_split = True
                if len(parts) >= 3 and parts[2].strip():
                    err_msg = parts[2].strip()
        elif line.startswith("SPLIT|"):
            needs_split = True
            msg = line.split("|", 1)[1].strip()
            if msg:
                err_msg = msg
                m = _IMPORT_FAILED_MOD_RE.search(msg)
                if m and not conflict_mod:
                    conflict_mod = m.group(1).strip().replace("\u00ab", "").replace("\u00bb", "")
    return conflict_mod, needs_split, err_msg


def _extract_imports_from_lean_file(path: Path) -> list[str]:
    """Fast header-only fallback parser for top-level Lean `import` statements."""
    imports: list[str] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for idx, raw_ln in enumerate(fh):
                if idx >= 120:
                    break
                ln = raw_ln.strip()
                if not ln or ln.startswith("--"):
                    continue
                if ln.startswith("module") or ln.startswith("prelude"):
                    continue
                m = _LEAN_HEADER_IMPORT_RE.match(raw_ln)
                if m:
                    mod = m.group(1).strip().replace("\u00ab", "").replace("\u00bb", "")
                    if mod:
                        imports.append(mod)
                elif imports:
                    break
    except OSError:
        return []
    return imports


def _locate_built_olean(proj_dir: Path, module_name: str) -> Path | None:
    parts = [p for p in module_name.split(".") if p]
    if not parts:
        return None
    rel = Path(*parts[:-1], f"{parts[-1]}.olean")
    for base in (
        proj_dir / ".lake" / "build" / "lib" / "lean",
        proj_dir / ".lake" / "build" / "lib",
        proj_dir / "build" / "lib",
    ):
        cand = base / rel
        if cand.is_file():
            return cand
    return None


_SAFE_LEAN_OPT_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_SAFE_LEAN_OPT_STR_RE = re.compile(r"^[A-Za-z0-9_./:+-]{1,128}$")
_SAFE_DIRECT_MOD_SEG_RE = re.compile(r"^[^/\\\x00]+$")


def _extract_lakefile_lean_option_args(proj_dir: Path) -> list[str]:
    """Safely extract `-D<key>=<val>` compiler flags from declarative `lakefile.toml` `[leanOptions]`."""
    toml_p = Path(proj_dir) / "lakefile.toml"
    if not toml_p.is_file():
        return []
    try:
        doc = tomllib.loads(toml_p.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []
    raw_opts = doc.get("leanOptions") if isinstance(doc, dict) else None
    if not isinstance(raw_opts, dict):
        return []

    args: list[str] = []

    def _walk(prefix: str, obj: dict[str, Any]) -> None:
        for k, v in obj.items():
            if len(args) >= 64:
                return
            if not isinstance(k, str) or not k:
                continue
            full_k = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict):
                _walk(full_k, v)
                continue
            if not _SAFE_LEAN_OPT_KEY_RE.fullmatch(full_k):
                continue
            if isinstance(v, bool):
                args.append(f"-D{full_k}={'true' if v else 'false'}")
            elif isinstance(v, int):
                args.append(f"-D{full_k}={v}")
            elif isinstance(v, str) and _SAFE_LEAN_OPT_STR_RE.fullmatch(v):
                args.append(f"-D{full_k}={v}")

    _walk("", raw_opts)
    return args


def _detect_direct_lean_parallel_jobs(lean_num_threads: int | None) -> int:
    """Choose RAM-safe parallel `lean` process concurrency for direct `lake env lean` fallback."""
    env_override = (os.environ.get("GIGALEAN_T0_DIRECT_LEAN_JOBS") or "").strip()
    if env_override:
        try:
            return max(1, min(128, int(env_override)))
        except ValueError:
            pass
    base_jobs = int(lean_num_threads) if (lean_num_threads is not None and int(lean_num_threads) > 0) else int(os.cpu_count() or 4)
    base_jobs = max(1, min(64, base_jobs))
    try:
        page_sz = int(os.sysconf("SC_PAGE_SIZE"))
        phys_pages = int(os.sysconf("SC_PHYS_PAGES"))
        total_gib = (page_sz * phys_pages) // (1024**3)
        if total_gib > 0:
            ram_cap = max(1, total_gib // 2)
            base_jobs = min(base_jobs, ram_cap)
    except (AttributeError, OSError, ValueError):
        pass
    return max(1, base_jobs)


_BUILD_PY_SHARED_RE = re.compile(r"(?m)^\s*SHARED\s*=\s*\[([^\]]{1,2000})\]")


def _interleave_by_parent_dir(items: list[Any], parent_key_fn: Callable[[Any], str]) -> list[Any]:
    """Round-robin interleave items across parent directories so sibling solutions with duplicate theorem names land in separate audit batches."""
    if len(items) <= 2:
        return list(items)
    buckets: dict[str, list[Any]] = {}
    for it in items:
        buckets.setdefault(parent_key_fn(it), []).append(it)
    if len(buckets) <= 1:
        return list(items)
    keys = sorted(buckets.keys())
    out: list[Any] = []
    idx = 0
    while True:
        added = False
        for k in keys:
            b = buckets[k]
            if idx < len(b):
                out.append(b[idx])
                added = True
        if not added:
            break
        idx += 1
    return out


def _parse_declarative_builds_txt(
    proj_dir: Path,
    repo_root: Path | None = None,
) -> tuple[dict[str, list[Path]], list[Path]]:
    """Statically parse declarative `builds.txt` (`unit [| base1 base2 ...]`) without executing any repo script.

    Also inspects literal `SHARED = [...]` directory strings in `build.py` ONLY when `builds.txt`
    is present, validating every resolved directory stays strictly inside `repo_root`.
    """
    proj_p = Path(proj_dir).resolve()
    bound_p = Path(repo_root).resolve() if repo_root is not None else proj_p
    builds_p = proj_p / "builds.txt"
    if not builds_p.is_file():
        return {}, []
    try:
        raw_lines = builds_p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}, []

    shared_dirs: list[Path] = []
    seen_shared: set[Path] = set()
    build_py = proj_p / "build.py"
    if build_py.is_file():
        try:
            py_txt = build_py.read_text(encoding="utf-8", errors="replace")[:16384]
            m = _BUILD_PY_SHARED_RE.search(py_txt)
            if m:
                for lit in re.findall(r"""['"]([^'"]+)['"]""", m.group(1)):
                    cand = (proj_p / lit.strip()).resolve()
                    if cand.is_dir() and cand.is_relative_to(bound_p) and cand not in seen_shared:
                        seen_shared.add(cand)
                        shared_dirs.append(cand)
        except OSError:
            pass
    default_shared = (proj_p / "shared" / "standards").resolve()
    if default_shared.is_dir() and default_shared.is_relative_to(proj_p) and default_shared not in seen_shared:
        seen_shared.add(default_shared)
        shared_dirs.append(default_shared)

    units: dict[str, list[Path]] = {}
    for raw_ln in raw_lines:
        ln = raw_ln.split("#", 1)[0].strip()
        if not ln:
            continue
        if "|" in ln:
            lhs, rhs = ln.split("|", 1)
            unit_toks = lhs.split()
            base_toks = rhs.split()
        else:
            unit_toks = ln.split()
            base_toks = []
        if not unit_toks:
            continue
        unit_rel = unit_toks[0].strip().replace("\\", "/").strip("/")
        if not unit_rel or ".." in Path(unit_rel).parts:
            continue
        unit_dir = (proj_p / unit_rel).resolve()
        if not unit_dir.is_dir() or not unit_dir.is_relative_to(proj_p):
            continue
        roots: list[Path] = [unit_dir]
        seen_r: set[Path] = {unit_dir}
        for bt in base_toks:
            b_clean = bt.strip().replace("\\", "/")
            if not b_clean:
                continue
            b_dir = (proj_p / b_clean).resolve()
            if b_dir.is_dir() and b_dir.is_relative_to(bound_p) and b_dir not in seen_r:
                seen_r.add(b_dir)
                roots.append(b_dir)
        for sd in shared_dirs:
            if sd not in seen_r:
                seen_r.add(sd)
                roots.append(sd)
        units[unit_rel] = roots
    return units, shared_dirs


def _infer_direct_lean_compile_plan(
    proj_dir: Path,
    project_root: str,
    *,
    all_eligible_files: list[dict[str, Any]],
    target_files: list[dict[str, Any]],
    proj_meta: dict[str, Any],
    repo_root: Path | None = None,
) -> tuple[list[list[dict[str, Any]]], dict[str, str]]:
    """Infer per-file `(-R src_root, effective_module_name)` and exact topological waves for direct `lean` compilation.

    Handles:
      - Declarative `srcDir` projects without `[[lean_lib]]` (e.g. `Goldbach-H1-Lean`'s `srcDir = "src"`),
      - Declarative multi-unit `builds.txt` suites with per-unit output isolation and shared base roots
        (e.g. `anthropics/crypto-notes/notes/000012-pq-zcash/lean`),
      - Multi-depth (depth 1..3) undeclared source folders inferred directly from actual file `import`
        resolution (e.g. `goldbach-lean`'s `src/`, `QRS`'s `Sources/`, nested sub-unit folders),
      - Stub-`lean_lib` repos where thousands of standalone proofs (including filenames with hyphens
        and literal dots like `groq-gpt-oss.35d1f7f5.lean`) live in undeclared folders
        (e.g. `kumori-ai/sparebrains`'s `verified/`, `targets/`, `checks/`), interleaved round-robin
        across parent directories to avoid duplicate-theorem audit batch collisions.

    Returns `(waves, cone_to_eff_mod)` where `waves` is ordered bottom-up so every local
    dependency's `.olean` is built before any file that imports it, and no two `.lean` files
    ever collide on the same `.olean` output path.
    """
    if not target_files:
        return [], {}

    proj_p = Path(proj_dir).resolve()
    bound_p = Path(repo_root).resolve() if repo_root is not None else proj_p
    out_lib = proj_p / ".lake" / "build" / "lib" / "lean"
    target_cones = {str(f.get("cone_sha256") or "") for f in target_files if f.get("cone_sha256")}
    target_paths = {str(f.get("path") or "") for f in target_files}

    declared_src_dirs: list[str] = []
    raw_sd = str(proj_meta.get("src_dir") or "").replace("\\", "/").strip("/")
    if raw_sd and raw_sd != ".":
        declared_src_dirs.append(raw_sd)
    for lsd in (proj_meta.get("lib_src_dirs") or {}).values():
        s = str(lsd or "").replace("\\", "/").strip("/")
        if s and s != "." and s not in declared_src_dirs:
            declared_src_dirs.append(s)
    declared_src_dirs.sort(key=len, reverse=True)
    declared_src_set = set(declared_src_dirs)

    # Collect relative paths + imports across all eligible project files so local dependency edges
    # and inferred source roots work accurately even on partial/incremental runs.
    raw_entries: list[dict[str, Any]] = []
    rel_set: set[str] = set()
    seen_rels: set[str] = set()
    for f in all_eligible_files:
        rel = _project_rel_path(str(f.get("path") or ""), project_root)
        if not rel or not rel.endswith(".lean") or rel in seen_rels:
            continue
        src_p = proj_p / rel
        if not src_p.is_file():
            continue
        seen_rels.add(rel)
        rel_set.add(rel)
        f_imps = [str(im).strip() for im in (f.get("imports") or []) if str(im).strip()]
        if not f_imps:
            f_imps = _extract_imports_from_lean_file(src_p)
        raw_entries.append(
            {
                "file": f,
                "rel": rel,
                "src_abs": str(src_p),
                "imports": f_imps,
                "is_target": (str(f.get("cone_sha256") or "") in target_cones) or (str(f.get("path") or "") in target_paths),
            }
        )

    if not raw_entries:
        return [], {}

    # Path A: Declarative `builds.txt` multi-unit layout (e.g. `pq-zcash` 9.5K files) with
    # isolated per-unit `.olean` output dirs and ordered cross-unit `LEAN_PATH`.
    builds_units, _builds_shared = _parse_declarative_builds_txt(proj_p, repo_root=bound_p)
    if builds_units:
        root_out_cache: dict[Path, Path] = {}

        def _root_out_dir(r_path: Path) -> Path:
            r_res = r_path.resolve()
            cached = root_out_cache.get(r_res)
            if cached is not None:
                return cached
            try:
                rel_key = os.path.relpath(r_res, bound_p).replace("\\", "/")
            except ValueError:
                rel_key = str(r_res)
            slug = hashlib.sha256(rel_key.encode("utf-8")).hexdigest()[:12]
            out_d = proj_p / ".lake" / "build" / "lib" / "lean_units" / slug
            root_out_cache[r_res] = out_d
            return out_d

        # Register ALL in-project roots referenced by `builds.txt` (units, base dirs, and SHARED
        # dirs) so files inside a base/shared root (e.g. `shared/base`, `shared/standards`) are
        # owned by their canonical root once — never duplicated under both `proj_p` and that root.
        all_roots_referenced: set[Path] = set(_builds_shared)
        for r_list in builds_units.values():
            all_roots_referenced.update(r_list)
        in_proj_root_map: dict[str, list[Path]] = dict(builds_units)
        for r_p in all_roots_referenced:
            r_res = r_p.resolve()
            if r_res != proj_p and r_res.is_relative_to(proj_p):
                rel_r = r_res.relative_to(proj_p).as_posix().strip("/")
                if rel_r and rel_r not in in_proj_root_map:
                    in_proj_root_map[rel_r] = list(dict.fromkeys([r_res, *_builds_shared]))
        unit_keys_sorted = sorted(in_proj_root_map.keys(), key=len, reverse=True)

        # Index every `.lean` module inside each referenced root dir (excluding nested sub-units).
        unit_dir_set = {(proj_p / u).resolve() for u in in_proj_root_map}
        root_mod_files: dict[Path, dict[str, Path]] = {}

        def _scan_root_modules(r_path: Path) -> dict[str, Path]:
            r_res = r_path.resolve()
            if r_res in root_mod_files:
                return root_mod_files[r_res]
            found: dict[str, Path] = {}
            for dirpath, dirnames, filenames in os.walk(r_res):
                dp = Path(dirpath)
                dirnames[:] = sorted(
                    d
                    for d in dirnames
                    if d not in (".git", ".lake", "_build", "build", "target")
                    and (dp / d).resolve() not in unit_dir_set
                )
                for fn in sorted(filenames):
                    if not fn.endswith(".lean"):
                        continue
                    fp = dp / fn
                    rel_r = fp.relative_to(r_res).as_posix()
                    mod_k = rel_r.removesuffix(".lean").replace("/", ".")
                    found[mod_k] = fp
            root_mod_files[r_res] = found
            return found

        for r_p in all_roots_referenced:
            _scan_root_modules(r_p)

        # Map absolute file path -> eligible entry metadata (for targets & cached cones).
        abs_to_entry: dict[Path, dict[str, Any]] = {Path(e["src_abs"]).resolve(): e for e in raw_entries}
        node_map: dict[tuple[str, str], dict[str, Any]] = {}
        cone_to_eff_mod_u: dict[str, str] = {}

        def _ensure_unit_node(r_path: Path, eff_mod: str, src_fp: Path, *, unit_roots: list[Path], is_target: bool, ent_opt: dict[str, Any] | None) -> tuple[str, str] | None:
            r_res = r_path.resolve()
            u_out = _root_out_dir(r_res)
            rel_from_r = src_fp.resolve().relative_to(r_res).as_posix()
            path_segs = [s for s in rel_from_r.removesuffix(".lean").split("/") if s]
            if not path_segs or any(s in (".", "..") or not _SAFE_DIRECT_MOD_SEG_RE.fullmatch(s) for s in path_segs):
                return None
            u_key = str(u_out)
            nkey = (u_key, eff_mod)
            if nkey in node_map:
                if is_target:
                    node_map[nkey]["is_target"] = True
                return nkey
            imps = ent_opt["imports"] if ent_opt is not None else _extract_imports_from_lean_file(src_fp)
            lp_list = [str(_root_out_dir(rp)) for rp in unit_roots]
            if str(u_out) not in lp_list:
                lp_list.insert(0, str(u_out))
            if str(out_lib) not in lp_list:
                lp_list.append(str(out_lib))
            audit_arg = "/".join(path_segs) if any("." in s for s in path_segs) else eff_mod
            rel_in_proj = ent_opt["rel"] if ent_opt is not None else os.path.relpath(src_fp.resolve(), proj_p).replace("\\", "/")
            item = {
                "file": ent_opt["file"] if ent_opt is not None else {"path": rel_in_proj, "cone_sha256": ""},
                "rel_in_proj": rel_in_proj,
                "src_abs": str(src_fp.resolve()),
                "src_root": str(r_res),
                "eff_mod": eff_mod,
                "audit_arg": audit_arg,
                "unit_key": u_key,
                "lean_paths": lp_list,
                "out_olean": str(u_out.joinpath(*path_segs[:-1], f"{path_segs[-1]}.olean")),
                "imports": imps,
                "is_target": bool(is_target),
                "_unit_roots": unit_roots,
            }
            node_map[nkey] = item
            if ent_opt is not None:
                csha = str(ent_opt["file"].get("cone_sha256") or "")
                if csha:
                    cone_to_eff_mod_u[csha] = eff_mod
            return nkey

        # Seed all target entries belonging to a `builds.txt` unit/base/shared dir (plus fallback root for stray files).
        seed_nodes: list[tuple[str, str]] = []
        for ent in raw_entries:
            if not ent["is_target"]:
                continue
            rel = ent["rel"]
            matched_u = next((u for u in unit_keys_sorted if rel.startswith(u + "/")), "")
            if matched_u:
                u_roots = in_proj_root_map[matched_u]
                r_path = u_roots[0]
            else:
                r_path = proj_p
                u_roots = [proj_p, *_builds_shared]
            rel_from_r = Path(ent["src_abs"]).resolve().relative_to(r_path.resolve()).as_posix()
            eff_mod = rel_from_r.removesuffix(".lean").replace("/", ".")
            nk = _ensure_unit_node(r_path, eff_mod, Path(ent["src_abs"]), unit_roots=u_roots, is_target=True, ent_opt=ent)
            if nk is not None:
                seed_nodes.append(nk)

        # Resolve local + cross-unit + shared-base dependency closure via DFS.
        deps_u: dict[tuple[str, str], set[tuple[str, str]]] = {}
        rdeps_u: dict[tuple[str, str], list[tuple[str, str]]] = {}
        stack_u = list(dict.fromkeys(seed_nodes))
        visited_u: set[tuple[str, str]] = set()
        while stack_u:
            cur = stack_u.pop()
            if cur in visited_u:
                continue
            visited_u.add(cur)
            cur_item = node_map[cur]
            u_roots = cur_item["_unit_roots"]
            c_deps: set[tuple[str, str]] = set()
            for im in cur_item["imports"]:
                for rp in u_roots:
                    r_mods = _scan_root_modules(rp)
                    if im in r_mods:
                        dep_fp = r_mods[im].resolve()
                        dep_ent = abs_to_entry.get(dep_fp)
                        # Inherit dependency root's own `builds.txt` search path if it is a declared unit/base/shared dir.
                        dep_rel_proj = ""
                        if dep_fp.is_relative_to(proj_p):
                            dep_rel_proj = dep_fp.relative_to(proj_p).as_posix()
                        dep_u = next((u for u in unit_keys_sorted if dep_rel_proj.startswith(u + "/")), "")
                        dep_roots = in_proj_root_map[dep_u] if dep_u else [rp.resolve(), *_builds_shared]
                        dep_nk = _ensure_unit_node(
                            rp,
                            im,
                            dep_fp,
                            unit_roots=dep_roots,
                            is_target=bool(dep_ent and dep_ent["is_target"]),
                            ent_opt=dep_ent,
                        )
                        if dep_nk is not None and dep_nk != cur:
                            c_deps.add(dep_nk)
                            if dep_nk not in visited_u:
                                stack_u.append(dep_nk)
                        break
            deps_u[cur] = c_deps
            rdeps_u.setdefault(cur, [])
            for d_nk in c_deps:
                rdeps_u.setdefault(d_nk, []).append(cur)

        if visited_u:
            in_deg_u = {nk: len(deps_u.get(nk, set())) for nk in visited_u}
            waves_u: list[list[dict[str, Any]]] = []
            ready_u = sorted(nk for nk, deg in in_deg_u.items() if deg == 0)
            emitted_u: set[tuple[str, str]] = set()
            while ready_u:
                w_items = [node_map[nk] for nk in ready_u]
                for it in w_items:
                    it.pop("_unit_roots", None)
                waves_u.append(w_items)
                emitted_u.update(ready_u)
                nxt_u: list[tuple[str, str]] = []
                for nk in ready_u:
                    for nxt in rdeps_u.get(nk, []):
                        in_deg_u[nxt] -= 1
                        if in_deg_u[nxt] == 0:
                            nxt_u.append(nxt)
                ready_u = sorted(nxt_u)
            rem_u = sorted(visited_u - emitted_u)
            if rem_u:
                rem_items = [node_map[nk] for nk in rem_u]
                for it in rem_items:
                    it.pop("_unit_roots", None)
                waves_u.append(rem_items)
            return waves_u, cone_to_eff_mod_u

    # Path B: Multi-depth directory prefix root scoring (depth 1..3) for non-`builds.txt` projects.
    hits_stripped: dict[str, int] = {}
    hits_full: dict[str, int] = {}
    for ent in raw_entries:
        rel = ent["rel"]
        parts = rel.split("/")
        if len(parts) <= 1:
            continue
        dir_parts = parts[:-1]
        max_d = min(3, len(dir_parts))
        prefixes = ["/".join(dir_parts[:d]) for d in range(1, max_d + 1)]
        for pref in prefixes:
            s_cnt = 0
            f_cnt = 0
            for im in ent["imports"]:
                im_rel = im.replace(".", "/") + ".lean"
                if f"{pref}/{im_rel}" in rel_set:
                    s_cnt += 1
                if im_rel in rel_set:
                    f_cnt += 1
            if s_cnt:
                hits_stripped[pref] = hits_stripped.get(pref, 0) + s_cnt
            if f_cnt:
                hits_full[pref] = hits_full.get(pref, 0) + f_cnt

    stripped_dirs: list[str] = sorted(
        (pref for pref, s_cnt in hits_stripped.items() if s_cnt > 0 and s_cnt > hits_full.get(pref, 0)),
        key=len,
        reverse=True,
    )

    def _root_priority(src_root_rel: str) -> tuple[int, int, int, int]:
        if not src_root_rel:
            return (0, 0, 0, 0)
        return (
            1 if src_root_rel in declared_src_set else 0,
            hits_stripped.get(src_root_rel, 0),
            1 if src_root_rel.lower() in ("src", "sources") else 0,
            len(src_root_rel),
        )

    def _candidate_root_and_mod(rel: str) -> tuple[str, str]:
        for d in declared_src_dirs:
            if rel.startswith(d + "/"):
                inner = rel[len(d) + 1 :]
                return d, inner.removesuffix(".lean").replace("/", ".")
        for d in stripped_dirs:
            if rel.startswith(d + "/"):
                inner = rel[len(d) + 1 :]
                if inner:
                    return d, inner.removesuffix(".lean").replace("/", ".")
        return "", rel.removesuffix(".lean").replace("/", ".")

    # Assign `(src_root_rel, eff_mod)` ordered by root priority so canonical roots (`src/`, `Sources/`)
    # win module-name ownership and any duplicate variant (e.g. `history/`) falls back to full path.
    provisional: list[tuple[tuple[int, int, int, int], str, str, dict[str, Any]]] = []
    for ent in raw_entries:
        sr_rel, emod = _candidate_root_and_mod(ent["rel"])
        provisional.append((_root_priority(sr_rel), sr_rel, emod, ent))
    provisional.sort(key=lambda x: (x[0], x[3]["rel"]), reverse=True)

    used_eff_mods: set[str] = set()
    mod_to_entry: dict[str, dict[str, Any]] = {}
    cone_to_eff_mod: dict[str, str] = {}

    for _prio, sr_rel, emod, ent in provisional:
        eff_sr = sr_rel
        eff_mod = emod
        if eff_mod in used_eff_mods:
            eff_sr = ""
            eff_mod = ent["rel"].removesuffix(".lean").replace("/", ".")
        if eff_mod in used_eff_mods:
            continue
        rel_from_root = ent["rel"][len(eff_sr) + 1 :] if eff_sr and ent["rel"].startswith(eff_sr + "/") else ent["rel"]
        path_segs = [s for s in rel_from_root.removesuffix(".lean").split("/") if s]
        if not path_segs or any(s in (".", "..") or not _SAFE_DIRECT_MOD_SEG_RE.fullmatch(s) for s in path_segs):
            continue
        used_eff_mods.add(eff_mod)
        src_root_path = (proj_p / eff_sr) if eff_sr else proj_p
        out_olean = out_lib.joinpath(*path_segs[:-1], f"{path_segs[-1]}.olean")
        audit_arg = "/".join(path_segs) if any("." in s for s in path_segs) else eff_mod
        item = {
            "file": ent["file"],
            "rel_in_proj": ent["rel"],
            "src_abs": ent["src_abs"],
            "src_root": str(src_root_path),
            "eff_mod": eff_mod,
            "audit_arg": audit_arg,
            "unit_key": "",
            "lean_paths": [str(out_lib)],
            "out_olean": str(out_olean),
            "imports": ent["imports"],
            "is_target": bool(ent["is_target"]),
        }
        mod_to_entry[eff_mod] = item
        csha = str(ent["file"].get("cone_sha256") or "")
        if csha:
            cone_to_eff_mod[csha] = eff_mod

    # Include local eligible ancestor closure of all `is_target` modules so already-cached local
    # dependencies get `.olean`s compiled on disk before their uncached dependents compile.
    needed_mods: set[str] = set()
    stack = [m for m, it in mod_to_entry.items() if it["is_target"]]
    while stack:
        cur = stack.pop()
        if cur in needed_mods:
            continue
        needed_mods.add(cur)
        for im in mod_to_entry[cur]["imports"]:
            if im in mod_to_entry and im not in needed_mods:
                stack.append(im)

    if not needed_mods:
        return [], cone_to_eff_mod

    # Kahn's topological sort into exact bottom-up waves.
    deps: dict[str, set[str]] = {}
    rdeps: dict[str, list[str]] = {m: [] for m in needed_mods}
    in_deg: dict[str, int] = {}
    for m in needed_mods:
        local_deps = {im for im in mod_to_entry[m]["imports"] if im in needed_mods and im != m}
        deps[m] = local_deps
        in_deg[m] = len(local_deps)
        for d in local_deps:
            rdeps[d].append(m)

    waves: list[list[dict[str, Any]]] = []
    ready = sorted(m for m, deg in in_deg.items() if deg == 0)
    emitted: set[str] = set()
    while ready:
        wave_items = _interleave_by_parent_dir(
            [mod_to_entry[m] for m in ready],
            lambda it: str(Path(it["rel_in_proj"]).parent),
        )
        waves.append(wave_items)
        emitted.update(ready)
        next_ready: list[str] = []
        for m in ready:
            for nxt in rdeps[m]:
                in_deg[nxt] -= 1
                if in_deg[nxt] == 0:
                    next_ready.append(nxt)
        ready = sorted(next_ready)

    # Append any cyclic residual modules in a final wave so nothing is silently dropped.
    remaining = sorted(needed_mods - emitted)
    if remaining:
        waves.append(
            _interleave_by_parent_dir(
                [mod_to_entry[m] for m in remaining],
                lambda it: str(Path(it["rel_in_proj"]).parent),
            )
        )

    return waves, cone_to_eff_mod


_DIRECT_LEAN_ENV_RUNNER_SCRIPT = """import json, os, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

def main() -> int:
    manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out_lib = str(manifest["out_lib"])
    lean_opts = [str(x) for x in manifest.get("lean_opts") or []]
    jobs = max(1, int(manifest.get("jobs") or 1))
    per_file_timeout = max(5.0, float(manifest.get("per_file_timeout_s") or 120.0))
    batch_budget = max(10.0, float(manifest.get("batch_budget_s") or 300.0))
    waves = manifest.get("waves") or []

    lean_bin = shutil.which("lean") or "lean"
    base_env = dict(os.environ)
    cur_lp = base_env.get("LEAN_PATH", "")
    base_lp_parts = [p for p in cur_lp.split(os.pathsep) if p]

    deadline = time.monotonic() + batch_budget
    built = 0
    failed = 0
    first_err = ""

    def compile_one(item: dict, threads_per_proc: int) -> tuple[str, bool, str]:
        out_p = Path(item["out_olean"])
        if out_p.is_file():
            return item["eff_mod"], True, ""
        rem = deadline - time.monotonic()
        if rem <= 2.0:
            return item["eff_mod"], False, "batch deadline reached"
        out_p.parent.mkdir(parents=True, exist_ok=True)
        env = dict(base_env)
        item_lps = [str(p) for p in (item.get("lean_paths") or [out_lib]) if p]
        merged_lp = list(dict.fromkeys([*item_lps, *base_lp_parts]))
        env["LEAN_PATH"] = os.pathsep.join(merged_lp)
        env["LEAN_NUM_THREADS"] = str(max(1, threads_per_proc))
        cmd = [lean_bin, "-R", item["src_root"], "-o", str(out_p), *lean_opts, item["src_abs"]]
        try:
            proc = subprocess.run(
                cmd,
                env=env,
                capture_output=True,
                text=True,
                timeout=min(per_file_timeout, rem),
            )
        except subprocess.TimeoutExpired:
            try:
                out_p.unlink(missing_ok=True)
            except OSError:
                pass
            return item["eff_mod"], False, f"timeout compiling {item['eff_mod']}"
        except OSError as exc:
            try:
                out_p.unlink(missing_ok=True)
            except OSError:
                pass
            return item["eff_mod"], False, str(exc)
        if proc.returncode == 0 and out_p.is_file():
            return item["eff_mod"], True, ""
        try:
            out_p.unlink(missing_ok=True)
        except OSError:
            pass
        err_txt = (proc.stderr or proc.stdout or f"lean exited {proc.returncode}").strip()
        return item["eff_mod"], False, err_txt[-400:]

    for wave in waves:
        if time.monotonic() >= deadline - 2.0:
            break
        pending = [it for it in wave if not Path(it["out_olean"]).is_file()]
        if not pending:
            continue
        w_jobs = max(1, min(jobs, len(pending)))
        t_per = 2 if (w_jobs == 1 and jobs >= 2) else 1
        with ThreadPoolExecutor(max_workers=w_jobs) as pool:
            futs = [pool.submit(compile_one, it, t_per) for it in pending]
            for fut in as_completed(futs):
                mod_name, ok, err_txt = fut.result()
                if ok:
                    built += 1
                else:
                    failed += 1
                    if not first_err and err_txt:
                        first_err = err_txt

    print(f"DIRECT_SUMMARY|built={built}|failed={failed}", flush=True)
    if first_err and built == 0:
        print(f"DIRECT_ERR|{first_err.replace(chr(10), ' ')[:400]}", flush=True)
    return 0 if (built > 0 or failed == 0) else 1

if __name__ == "__main__":
    raise SystemExit(main())
"""


def _resolve_toolchain_dir(elan_home: str, toolchain: str) -> Path | None:
    """Resolve the concrete `$ELAN_HOME/toolchains/<dir>` for `toolchain` to bypass `elan` shims inside read-only `bwrap`."""
    return resolve_toolchain_dir(elan_home, toolchain)


def _build_offline_bwrap_argv(
    *,
    bwrap_bin: str,
    proj_dir: Path,
    scrubbed_env: dict[str, str],
    eff_cmd: list[str],
    overlay_host_dir: Path | None = None,
    stats_host_dir: Path | None = None,
    writable_root: Path | None = None,
) -> list[str]:
    """Assemble strict networkless, read-only-host `bwrap` argv (with optional read-only toolchain overlay)."""
    bind_dir = proj_dir
    if writable_root is not None:
        try:
            wr_res = Path(writable_root).resolve()
            if Path(proj_dir).resolve().is_relative_to(wr_res):
                bind_dir = wr_res
        except (OSError, ValueError):
            bind_dir = proj_dir
    cmd = [
        bwrap_bin,
        "--unshare-all",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--bind",
        str(bind_dir),
        str(bind_dir),
    ]
    if overlay_host_dir is not None:
        cmd.extend(["--ro-bind", str(overlay_host_dir), BWRAP_OVERLAY_MOUNT_PATH])
    if stats_host_dir is not None:
        cmd.extend(["--bind", str(stats_host_dir), BWRAP_STATS_MOUNT_DIR])
    cmd.extend(
        [
            "--die-with-parent",
            "--",
            "env",
            "-i",
            *(f"{k}={v}" for k, v in scrubbed_env.items()),
            *eff_cmd,
        ]
    )
    return cmd


def _run_offline_bwrap_command(
    cmd_args: list[str],
    *,
    proj_dir: Path,
    bwrap_ok: bool,
    elan_home: str,
    lean_num_threads: int | None,
    timeout_s: float,
    toolchain: str = "",
    header_snapshots: dict[str, Path] | None = None,
    snapshot_stats_out: dict[str, int] | None = None,
    extra_env: dict[str, str] | None = None,
    writable_root: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a Lean/Lake command inside a strict networkless, read-only-host `bwrap` sandbox."""
    base_env = _build_env()
    path_parts = [p for p in base_env.get("PATH", "/usr/local/bin:/usr/bin:/bin").split(os.pathsep) if p]
    eff_cmd = list(cmd_args)
    tc_dir = _resolve_toolchain_dir(elan_home, toolchain) if toolchain else None
    use_bwrap = bool(bwrap_ok and platform.system() == "Linux")
    scrubbed_env: dict[str, str] = {
        "HOME": "/tmp" if use_bwrap else base_env.get("HOME", "/tmp"),
        "ELAN_HOME": elan_home,
        "LC_ALL": "C.UTF-8",
        # Lake 5.0 (Lean 4.33+) enables local artifact caching under `$ELAN_HOME/toolchains/<tc>/lake`
        # for packages setting `enableArtifactCache = true` (e.g. `cslib-frontier`, `batteries`).
        # Inside read-only `bwrap --ro-bind / /`, writing to the toolchain dir crashes with EROFS (30).
        # Disable Lake's global artifact cache and redirect any fallback cache writes into writable tmpfs.
        "LAKE_ARTIFACT_CACHE": "false",
        "LAKE_NO_CACHE": "1",
        "LAKE_RESTORE_ARTIFACTS": "false",
        "LAKE_CACHE_DIR": "/tmp/lake-cache" if use_bwrap else str(proj_dir / ".lake" / "tmp-lake-cache"),
    }
    use_overlay = bool(
        header_snapshots
        and tc_dir is not None
        and header_snapshots_enabled()
        and supports_header_snapshots(toolchain, elan_home=elan_home)
    )

    overlay_ctx: tempfile.TemporaryDirectory[str] | None = None
    overlay_host_dir: Path | None = None
    stats_host_dir: Path | None = None
    stats_host_file: Path | None = None

    try:
        if use_overlay and tc_dir is not None:
            overlay_ctx = tempfile.TemporaryDirectory(prefix="gigalean_snap_ov_")
            ov_root = Path(overlay_ctx.name).resolve()
            overlay_host_dir = ov_root / "tc"
            stats_host_dir = ov_root / "stats"
            stats_host_dir.mkdir(parents=True, exist_ok=True)
            stats_host_file = stats_host_dir / "stats"
            wrapper_stats_path = (
                f"{BWRAP_STATS_MOUNT_DIR}/stats" if use_bwrap else str(stats_host_file)
            )
            build_sysroot_overlay(
                tc_dir,
                overlay_host_dir,
                header_snapshots=header_snapshots or {},
                stats_path=wrapper_stats_path,
            )
            eff_tc_root = Path(BWRAP_OVERLAY_MOUNT_PATH) if use_bwrap else overlay_host_dir
            eff_tc_bin = eff_tc_root / "bin"
            elan_bin = str((Path(elan_home) / "bin").resolve()) if elan_home else ""
            filtered_path = [
                p for p in path_parts if not elan_bin or str(Path(p).resolve()) != elan_bin
            ]
            scrubbed_env["PATH"] = os.pathsep.join([str(eff_tc_bin), *filtered_path])
            scrubbed_env["LEAN_SYSROOT"] = str(eff_tc_root)
            if eff_cmd and eff_cmd[0] in ("lake", "lean"):
                if (overlay_host_dir / "bin" / eff_cmd[0]).is_file():
                    eff_cmd[0] = str(eff_tc_bin / eff_cmd[0])
        elif tc_dir is not None:
            tc_bin = tc_dir / "bin"
            elan_bin = str((Path(elan_home) / "bin").resolve()) if elan_home else ""
            filtered_path = [
                p for p in path_parts if not elan_bin or str(Path(p).resolve()) != elan_bin
            ]
            scrubbed_env["PATH"] = os.pathsep.join([str(tc_bin), *filtered_path])
            scrubbed_env["LEAN_SYSROOT"] = str(tc_dir)
            if eff_cmd and eff_cmd[0] in ("lake", "lean"):
                direct_bin = tc_bin / eff_cmd[0]
                if direct_bin.is_file() and os.access(direct_bin, os.X_OK):
                    eff_cmd[0] = str(direct_bin)
        else:
            scrubbed_env["PATH"] = os.pathsep.join(path_parts)

        if lean_num_threads is not None and int(lean_num_threads) > 0:
            nth = str(int(lean_num_threads))
            scrubbed_env["LEAN_NUM_THREADS"] = nth
            scrubbed_env["LAKE_JOBS"] = nth

        if extra_env:
            for k, v in extra_env.items():
                if v is not None:
                    scrubbed_env[str(k)] = str(v)

        if use_bwrap:
            bwrap_bin = shutil.which("bwrap") or "/usr/bin/bwrap"
            full_cmd = _build_offline_bwrap_argv(
                bwrap_bin=bwrap_bin,
                proj_dir=proj_dir,
                scrubbed_env=scrubbed_env,
                eff_cmd=eff_cmd,
                overlay_host_dir=overlay_host_dir,
                stats_host_dir=stats_host_dir,
                writable_root=writable_root,
            )
            proc = subprocess.run(
                full_cmd,
                cwd=str(proj_dir),
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        else:
            proc = subprocess.run(
                eff_cmd,
                cwd=str(proj_dir),
                env=scrubbed_env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )

        if snapshot_stats_out is not None and stats_host_file is not None:
            st = read_snapshot_wrapper_stats(stats_host_file)
            snapshot_stats_out["hits"] = int(snapshot_stats_out.get("hits", 0)) + st["hits"]
            snapshot_stats_out["misses"] = int(snapshot_stats_out.get("misses", 0)) + st["misses"]
        return proc
    finally:
        if overlay_ctx is not None:
            overlay_ctx.cleanup()


def is_official_lean_toolchain(toolchain: str | None, *, allow_nightlies: bool | None = None) -> bool:
    """Return True iff `toolchain` normalizes to an official `leanprover/lean4:v4.x.y[-rcN]` tag."""
    if not (toolchain or "").strip():
        return False
    tc_norm = normalize_toolchain_id(toolchain)
    if _OFFICIAL_LEAN_TOOLCHAIN_RE.match(tc_norm):
        return True
    eff_nightlies = (
        bool(allow_nightlies)
        if allow_nightlies is not None
        else (os.environ.get("GIGALEAN_ALLOW_OFFICIAL_NIGHTLIES") or "").strip().lower() in ("1", "true", "yes")
    )
    return bool(eff_nightlies and _OFFICIAL_LEAN_NIGHTLY_RE.match(tc_norm))


def ensure_official_toolchain_installed(
    toolchain: str,
    *,
    timeout_s: float = 300.0,
) -> tuple[bool, str]:
    """Thread-safely install a pinned official Lean 4 release via `elan` if not yet present."""
    tc_norm = normalize_toolchain_id(toolchain)
    if not is_official_lean_toolchain(tc_norm):
        return False, f"refusing to auto-install non-official toolchain '{tc_norm}'"

    aliases = _toolchain_nightly_aliases(tc_norm)
    installed_now = set(discover_installed_toolchains())
    if any(a in installed_now for a in aliases):
        return True, ""

    with _TOOLCHAIN_INSTALL_LOCKS_GUARD:
        lock = _TOOLCHAIN_INSTALL_LOCKS.setdefault(tc_norm, threading.Lock())

    with lock:
        installed_now = set(discover_installed_toolchains())
        if any(a in installed_now for a in aliases):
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
        installed_after = set(discover_installed_toolchains())
        if not any(a in installed_after for a in aliases):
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
            # Keep sibling subprojects of the same `(repo, head_sha)` monorepo together on
            # one shard so each Spot VM clones & audits the monorepo once via its local cache.
            # Only split a single mega-monorepo across shards if it alone exceeds 1.35x target.
            repo_groups: dict[tuple[str, str], list[tuple[int, dict[str, Any]]]] = {}
            for pair in entries:
                rkey = (str(pair[1].get("repo") or ""), str(pair[1].get("head_sha") or ""))
                repo_groups.setdefault(rkey, []).append(pair)
            repo_bundles = [
                (sum(_item_weight(it) for _, it in grp), rkey, grp)
                for rkey, grp in repo_groups.items()
            ]
            repo_bundles.sort(key=lambda t: (-t[0], t[1]))
            for repo_weight, _rkey, grp in repo_bundles:
                if repo_weight > target_per_shard * 1.35 and len(grp) > 1:
                    sorted_grp = sorted(
                        grp,
                        key=lambda pair: (
                            -_item_weight(pair[1]),
                            str(pair[1].get("project_root") or ""),
                            pair[0],
                        ),
                    )
                    for orig_idx, item in sorted_grp:
                        best_s = min(target_shards, key=lambda s: (shard_loads[s], s))
                        shard_buckets[best_s].append((orig_idx, item))
                        shard_loads[best_s] += _item_weight(item)
                else:
                    best_s = min(target_shards, key=lambda s: (shard_loads[s], s))
                    shard_buckets[best_s].extend(grp)
                    shard_loads[best_s] += repo_weight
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
                verifier_version TEXT NOT NULL DEFAULT '',
                started_at_utc TEXT NOT NULL,
                finished_at_utc TEXT NOT NULL,
                PRIMARY KEY (repo, project_root, head_sha)
            );

            CREATE TABLE IF NOT EXISTS t0_base_pools (
                pool_key TEXT PRIMARY KEY,
                lean_toolchain TEXT NOT NULL,
                mathlib_rev TEXT,
                pool_kind TEXT NOT NULL DEFAULT 'mathlib',
                cslib_rev TEXT,
                pool_dir TEXT NOT NULL,
                status TEXT NOT NULL,
                olean_count INTEGER NOT NULL DEFAULT 0,
                size_bytes INTEGER NOT NULL DEFAULT 0,
                warmed_at_utc TEXT NOT NULL,
                last_used_at_utc TEXT NOT NULL,
                error_summary TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS t0_signed_receipts (
                receipt_blake3 TEXT PRIMARY KEY,
                receipt_json TEXT NOT NULL,
                stored_at_utc TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS t0_project_leases (
                repo TEXT NOT NULL,
                project_root TEXT NOT NULL,
                lease_key TEXT NOT NULL DEFAULT '',
                worker_id TEXT NOT NULL,
                claimed_at_utc TEXT NOT NULL,
                expires_at_utc TEXT NOT NULL,
                PRIMARY KEY (repo, project_root, lease_key)
            );

            CREATE INDEX IF NOT EXISTS idx_t0_cone_status_tc
                ON t0_cone_receipts(status, lean_toolchain);
            CREATE INDEX IF NOT EXISTS idx_t0_cone_status_cone
                ON t0_cone_receipts(status, cone_sha256);
            CREATE INDEX IF NOT EXISTS idx_t0_cone_source
                ON t0_cone_receipts(source_sha256);
            CREATE INDEX IF NOT EXISTS idx_t0_cone_blake3
                ON t0_cone_receipts(receipt_blake3);
            CREATE INDEX IF NOT EXISTS idx_t0_runs_status_time
                ON t0_project_runs(status, finished_at_utc DESC);
            CREATE INDEX IF NOT EXISTS idx_t0_pools_status_tc
                ON t0_base_pools(status, lean_toolchain, mathlib_rev);
            CREATE INDEX IF NOT EXISTS idx_t0_leases_expires
                ON t0_project_leases(expires_at_utc);
            """
        )
        pool_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(t0_base_pools)").fetchall()}
        if "pool_kind" not in pool_cols:
            conn.execute("ALTER TABLE t0_base_pools ADD COLUMN pool_kind TEXT NOT NULL DEFAULT 'mathlib'")
        if "cslib_rev" not in pool_cols:
            conn.execute("ALTER TABLE t0_base_pools ADD COLUMN cslib_rev TEXT")
        run_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(t0_project_runs)").fetchall()}
        if "verifier_version" not in run_cols:
            conn.execute("ALTER TABLE t0_project_runs ADD COLUMN verifier_version TEXT NOT NULL DEFAULT ''")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_t0_pools_cslib ON t0_base_pools(status, pool_kind, lean_toolchain, cslib_rev)"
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
    """Verify an Ed25519 receipt offline (supports both `gigalean-ed25519-v1` and `turbo-lean` receipts)."""
    if isinstance(receipt, dict) and str(receipt.get("signature_alg") or "") == GIGALEAN_SIGNATURE_ALG:
        return verify_gigalean_receipt_signature(receipt, expected_pubkey=expected_pubkey)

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
        existing_info: dict[str, tuple[str, int, str, str]] = {}
        cones = [str(r.get("cone_sha256") or "").strip() for r in items if r.get("cone_sha256")]
        for i in range(0, len(cones), 500):
            chunk = cones[i : i + 500]
            ph = ",".join("?" for _ in chunk)
            for c_hash, st, rv, ln, ke in conn.execute(
                f"SELECT cone_sha256, status, receipt_verified, lane, kernel_engine FROM t0_cone_receipts WHERE cone_sha256 IN ({ph})",
                chunk,
            ).fetchall():
                existing_info[str(c_hash)] = (str(st), int(rv or 0), str(ln or ""), str(ke or ""))

        params: list[tuple[Any, ...]] = []
        signed_receipt_rows: dict[str, str] = {}
        for rec in items:
            cone = str(rec.get("cone_sha256") or "").strip()
            if not cone:
                continue
            status = str(rec.get("status") or "t0_build_error")
            if status not in VALID_T0_STATUSES:
                status = "t0_rejected"
            prev = existing_info.get(cone)
            prev_st = prev[0] if prev is not None else None
            new_rv = 1 if rec.get("receipt_verified") else 0
            new_lane = str(rec.get("lane") or "lane1_lake")
            new_ke = str(rec.get("kernel_engine") or "standard")
            if prev is not None and prev_st == "t0_verified" and not allow_downgrade:
                if status != "t0_verified":
                    preserved += 1
                    continue
                prev_mode = _verification_mode_for_receipt(prev[2], prev[3])
                new_mode = _verification_mode_for_receipt(new_lane, new_ke)
                is_upgrade = (new_rv > prev[1]) or (prev_mode == "t0_replayed" and new_mode == "t0_elaborated")
                if not is_upgrade:
                    preserved += 1
                    continue
            if prev_st is None:
                inserted += 1
            else:
                updated += 1
            existing_info[cone] = (status, new_rv, new_lane, new_ke)

            ax = rec.get("allowed_axioms")
            ax_json = json.dumps(list(ax)) if isinstance(ax, (list, tuple, set)) else str(rec.get("allowed_axioms_json") or "[]")
            rcpt_obj = rec.get("receipt")
            rcpt_json = (
                json.dumps(rcpt_obj, separators=(",", ":"), sort_keys=True)
                if isinstance(rcpt_obj, dict)
                else str(rec.get("receipt_json") or "{}")
            )
            r_blake3 = str(rec.get("receipt_blake3") or "").strip()
            if r_blake3 and len(rcpt_json) > 8192:
                signed_receipt_rows.setdefault(r_blake3, rcpt_json)
                rcpt_json = json.dumps(
                    {"$ref": "t0_signed_receipts", "receipt_blake3": r_blake3},
                    separators=(",", ":"),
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
                    r_blake3,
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

        if signed_receipt_rows:
            conn.executemany(
                """
                INSERT OR IGNORE INTO t0_signed_receipts (receipt_blake3, receipt_json, stored_at_utc)
                VALUES (?, ?, ?)
                """,
                [(rb, rj, now) for rb, rj in signed_receipt_rows.items()],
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


def record_project_runs_batch(db_path: Path, runs: Iterable[dict[str, Any]]) -> dict[str, int]:
    """Persist a batch of per-(repo, project_root, head_sha) execution telemetry rows.

    Preserves monotonic verification state: an existing `t0_verified` run for the exact same
    `(repo, project_root, head_sha)` is never downgraded to a failure status.
    """
    items = [r for r in runs if isinstance(r, dict)]
    if not items:
        return {"accepted": 0, "rejected": 0, "preserved_verified": 0}
    db_path = init_t0_receipts_db(db_path)
    now = utcnow_iso()
    accepted = 0
    rejected = 0
    preserved = 0
    conn = _connect_rw(db_path)
    try:
        for run in items:
            repo = str(run.get("repo") or "").strip()
            pr = str(run.get("project_root") or "").strip().replace("\\", "/").strip("/")
            sha = str(run.get("head_sha") or "").strip()
            status = str(run.get("status") or "t0_build_error").strip()
            if not repo or status not in VALID_T0_STATUSES:
                rejected += 1
                continue
            existing = conn.execute(
                "SELECT status, files_verified FROM t0_project_runs WHERE repo = ? AND project_root = ? AND head_sha = ?",
                (repo, pr, sha),
            ).fetchone()
            new_ver = int(run.get("files_verified") or 0)
            if existing is not None and str(existing[0]) == "t0_verified" and status != "t0_verified" and new_ver == 0:
                preserved += 1
                continue
            conn.execute(
                """
                INSERT OR REPLACE INTO t0_project_runs (
                    repo, project_root, head_sha, lean_toolchain, mathlib_rev, lane, status,
                    files_eligible, files_cached_cone, files_verified, files_rejected, files_failed,
                    pool_key, pool_hit, elapsed_sec, worker_id, receipt_blake3, error_summary,
                    verifier_version, started_at_utc, finished_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    repo,
                    pr,
                    sha,
                    str(run.get("lean_toolchain") or ""),
                    run.get("mathlib_rev") or None,
                    str(run.get("lane") or "lane1_lake"),
                    status,
                    int(run.get("files_eligible") or 0),
                    int(run.get("files_cached_cone") or 0),
                    new_ver,
                    int(run.get("files_rejected") or 0),
                    int(run.get("files_failed") or 0),
                    str(run.get("pool_key") or ""),
                    1 if run.get("pool_hit") else 0,
                    float(run.get("elapsed_sec") or 0.0),
                    str(run.get("worker_id") or "")[:120],
                    str(run.get("receipt_blake3") or "")[:128],
                    str(run.get("error_summary") or "")[:800],
                    str(run.get("verifier_version") or T0_VERIFIER_STRATEGY_VERSION)[:64],
                    str(run.get("started_at_utc") or now),
                    str(run.get("finished_at_utc") or now),
                ),
            )
            accepted += 1
        if accepted:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('updated_at_utc', ?)", (now,))
            conn.commit()
    finally:
        conn.close()
    return {"accepted": accepted, "rejected": rejected, "preserved_verified": preserved}


def record_project_run(db_path: Path, run: dict[str, Any]) -> None:
    """Persist per-(repo, project_root, head_sha) execution telemetry."""
    record_project_runs_batch(db_path, [run])


def upsert_base_pool(db_path: Path, pool: dict[str, Any]) -> None:
    """Record or update a pre-warmed Mathlib or CSLib `.olean` base/overlay pool."""
    db_path = init_t0_receipts_db(db_path)
    now = utcnow_iso()
    tc = str(pool.get("lean_toolchain") or "")
    mrev = pool.get("mathlib_rev") or None
    crev = (str(pool.get("cslib_rev") or "").strip() or None)
    pkind = str(pool.get("pool_kind") or ("cslib" if crev else "mathlib")).strip().lower() or "mathlib"
    default_key = make_cslib_pool_key(tc, mrev, crev) if crev else make_pool_key(tc, mrev)
    pkey = str(pool.get("pool_key") or default_key)
    conn = _connect_rw(db_path)
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO t0_base_pools (
                pool_key, lean_toolchain, mathlib_rev, pool_kind, cslib_rev, pool_dir, status,
                olean_count, size_bytes, warmed_at_utc, last_used_at_utc, error_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pkey,
                tc,
                mrev,
                pkind,
                crev,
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


def claim_t0_projects(
    db_path: Path,
    candidates: list[dict[str, Any]],
    *,
    worker_id: str,
    limit: int = 20,
    lease_sec: int = 3600,
    active_stream_protect_files: int = 10000,
    active_stream_window_sec: int = 600,
    include_active_streaming: bool = False,
) -> list[dict[str, Any]]:
    """Atomically claim up to `limit` unleased projects from `candidates` for `worker_id`.

    Uses a single `BEGIN IMMEDIATE` transaction in `t0_project_leases` so hundreds of
    multi-region Spot workers dynamically pull strictly disjoint work without static-shard
    collisions or straggler starvation. For mega-projects (`>= active_stream_protect_files`),
    also skips repos that received streaming receipts within the last `active_stream_window_sec`
    unless `include_active_streaming=True`, protecting pre-existing non-leasing workers.
    """
    db_path = init_t0_receipts_db(db_path)
    w_id = (worker_id or "").strip() or "anonymous-worker"
    max_take = max(1, min(int(limit), 500))
    base_lease_s = max(60, min(int(lease_sec), 28800))
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    stream_cut_iso = (now_dt - timedelta(seconds=max(60, int(active_stream_window_sec)))).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )

    conn = _connect_rw(db_path)
    conn.isolation_level = None
    claimed: list[dict[str, Any]] = []
    try:
        # Read-only streaming-repo tail hint BEFORE acquiring the SQLite write lock so
        # high-throughput receipt ingestion is never blocked during lease claims.
        actively_streaming_repos: set[str] = set()
        if not include_active_streaming and active_stream_protect_files > 0:
            max_rid_row = conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM t0_cone_receipts").fetchone()
            max_rid = int(max_rid_row[0] or 0) if max_rid_row else 0
            if max_rid > 0:
                tail_start = max(0, max_rid - 150000)
                for (s_repo,) in conn.execute(
                    """
                    SELECT DISTINCT source_repo
                    FROM t0_cone_receipts
                    WHERE rowid > ? AND +status = 't0_verified' AND verified_at_utc >= ?
                    """,
                    (tail_start, stream_cut_iso),
                ).fetchall():
                    if s_repo:
                        actively_streaming_repos.add(str(s_repo))

        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM t0_project_leases WHERE expires_at_utc < ?", (now_iso,))
        busy_pairs: set[tuple[str, str]] = {
            (str(r[0]), str(r[1] or ""))
            for r in conn.execute(
                "SELECT repo, project_root FROM t0_project_leases WHERE lease_key = ''"
            ).fetchall()
        }

        for cand in candidates:
            if len(claimed) >= max_take:
                break
            repo = str(cand.get("repo") or "").strip()
            pr = str(cand.get("project_root") or "").strip("/")
            if not repo:
                continue
            pair = (repo, pr)
            if pair in busy_pairs:
                continue
            elig = int(cand.get("t0_eligible_files") or cand.get("unverified_files") or 0)
            if (
                not include_active_streaming
                and elig >= active_stream_protect_files
                and repo in actively_streaming_repos
            ):
                continue
            eff_lease_s = max(base_lease_s, 7200) if elig >= 10000 else base_lease_s
            exp_iso = (now_dt + timedelta(seconds=eff_lease_s)).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute(
                """
                INSERT INTO t0_project_leases (repo, project_root, lease_key, worker_id, claimed_at_utc, expires_at_utc)
                VALUES (?, ?, '', ?, ?, ?)
                ON CONFLICT(repo, project_root, lease_key) DO UPDATE SET
                    worker_id = excluded.worker_id,
                    claimed_at_utc = excluded.claimed_at_utc,
                    expires_at_utc = excluded.expires_at_utc
                """,
                (repo, pr, w_id, now_iso, exp_iso),
            )
            busy_pairs.add(pair)
            out_item = dict(cand)
            out_item["lease_expires_at_utc"] = exp_iso
            claimed.append(out_item)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()
    return claimed


def renew_t0_project_leases(
    db_path: Path,
    repos: Iterable[str],
    *,
    lease_sec: int = 3600,
) -> int:
    """Extend active leases for repositories receiving streaming T0 receipts."""
    db_path = Path(db_path)
    uniq = sorted({str(r).strip() for r in repos if r and str(r).strip()})
    if not uniq or not db_path.is_file():
        return 0
    exp_iso = (datetime.now(timezone.utc) + timedelta(seconds=max(300, min(int(lease_sec), 28800)))).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    conn = _connect_rw(db_path)
    try:
        ph = ",".join("?" for _ in uniq)
        cur = conn.execute(
            f"UPDATE t0_project_leases SET expires_at_utc = ? WHERE repo IN ({ph}) AND expires_at_utc < ?",
            (exp_iso, *uniq, exp_iso),
        )
        conn.commit()
        return int(cur.rowcount or 0)
    except sqlite3.Error:
        return 0
    finally:
        conn.close()


def release_t0_project_leases(
    db_path: Path,
    projects: Iterable[tuple[str, str]],
    *,
    worker_id: str | None = None,
) -> int:
    """Release project lease(s) immediately upon completion or worker preemption."""
    db_path = Path(db_path)
    pairs = [(str(r).strip(), str(p or "").strip("/")) for r, p in projects if r and str(r).strip()]
    if not pairs or not db_path.is_file():
        return 0
    w_id = (worker_id or "").strip()
    conn = _connect_rw(db_path)
    released = 0
    try:
        for repo, pr in pairs:
            if w_id:
                cur = conn.execute(
                    "DELETE FROM t0_project_leases WHERE repo = ? AND project_root = ? AND lease_key = '' AND worker_id = ?",
                    (repo, pr, w_id),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM t0_project_leases WHERE repo = ? AND project_root = ? AND lease_key = ''",
                    (repo, pr),
                )
            released += int(cur.rowcount or 0)
        conn.commit()
        return released
    except sqlite3.Error:
        return released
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
                f"SELECT cone_sha256 FROM t0_cone_receipts WHERE cone_sha256 IN ({ph}) AND +status = 't0_verified'",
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
        parsed_receipt = json.loads(r[14] or "{}")
        if (
            isinstance(parsed_receipt, dict)
            and parsed_receipt.get("$ref") == "t0_signed_receipts"
            and parsed_receipt.get("receipt_blake3")
        ):
            try:
                sr = conn.execute(
                    "SELECT receipt_json FROM t0_signed_receipts WHERE receipt_blake3 = ?",
                    (str(parsed_receipt["receipt_blake3"]),),
                ).fetchone()
                if sr and sr[0]:
                    parsed_receipt = json.loads(sr[0])
            except sqlite3.Error:
                pass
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
            "receipt": parsed_receipt,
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
    """Return all recorded Mathlib and CSLib `.olean` base/overlay pools."""
    t0_db_path = Path(t0_db_path)
    if not t0_db_path.is_file():
        return []
    try:
        conn = _connect_ro(t0_db_path)
    except sqlite3.Error:
        return []
    try:
        cols = {str(c[1]) for c in conn.execute("PRAGMA table_info(t0_base_pools)").fetchall()}
        kind_col = "COALESCE(pool_kind, 'mathlib')" if "pool_kind" in cols else "'mathlib'"
        cslib_col = "cslib_rev" if "cslib_rev" in cols else "NULL"
        rows = conn.execute(
            f"""
            SELECT
                pool_key, lean_toolchain, mathlib_rev, {kind_col}, {cslib_col}, pool_dir, status,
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
                "pool_kind": str(r[3] or "mathlib"),
                "cslib_rev": r[4],
                "pool_dir": str(r[5]),
                "status": str(r[6]),
                "olean_count": int(r[7] or 0),
                "size_bytes": int(r[8] or 0),
                "warmed_at_utc": str(r[9] or ""),
                "last_used_at_utc": str(r[10] or ""),
                "error_summary": str(r[11] or ""),
            }
            for r in rows
        ]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _verification_mode_for_receipt(lane: str, kernel_engine: str) -> str:
    l_low = (lane or "").strip().lower()
    k_low = (kernel_engine or "").strip().lower()
    if l_low == "federated_replay" or "replay" in k_low:
        return "t0_replayed"
    return "t0_elaborated"


def assurance_rank_boost(assurance_level: str | None) -> float:
    """Soft ranking boost for T0-verified and transitively-clean T3 hits."""
    if assurance_level == "T0":
        return 0.25
    if assurance_level == "T3-transitive-clean":
        return 0.08
    return 0.0


def lookup_files_assurance(
    t3_db_path: Path,
    t0_db_path: Path,
    pairs: Iterable[tuple[str, str]],
) -> dict[tuple[str, str], dict[str, Any]]:
    """Sub-millisecond batched lookup of `(repo, path)` assurance levels across T3 and T0 SQLite DBs.

    Returns a mapping `(repo, norm_path) -> assurance_dict` with:
      - `assurance_level`: `"T0"` | `"T3-transitive-clean"` | `"T3-sorry"` | `"T5"`
      - `t0_verified`: bool
      - `t0_receipt_url`: `"/api/v1/t0/receipt?cone=<cone_sha256>"` when T0 else `None`
      - `t0_lane`: verification lane when T0 else `None`
      - `t0_verification_mode`: `"t0_elaborated"` | `"t0_replayed"` when T0 else `None`
      - `cone_sha256`: cone hash when audited in T3 else `None`
      - `transitive_clean`: bool when audited in T3 else `None`
      - `transitive_status`: `"t0_verified"` | `"transitive_clean"` | `"transitive_sorry"` | `"transitive_axiom"` | `"unknown"`
    """
    norm_pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw_r, raw_p in pairs:
        r = str(raw_r or "").strip()
        p = str(raw_p or "").replace("\\", "/").lstrip("./")
        if not r or not p:
            continue
        key = (r, p)
        if key not in seen:
            seen.add(key)
            norm_pairs.append(key)
    if not norm_pairs:
        return {}

    t3_p = Path(t3_db_path)
    t0_p = Path(t0_db_path)
    t3_rows: dict[tuple[str, str], tuple[str, str, int, int, int, int, int, int]] = {}
    cones_needed: set[str] = set()

    if t3_p.is_file():
        try:
            conn3 = _connect_ro(t3_p)
            try:
                for off in range(0, len(norm_pairs), 400):
                    chunk = norm_pairs[off : off + 400]
                    vals = ",".join("(?, ?)" for _ in chunk)
                    flat: list[str] = []
                    for r, p in chunk:
                        flat.extend((r, p))
                    rows = conn3.execute(
                        f"""
                        SELECT
                            repo, path, cone_sha256, t3_status,
                            local_sorry, transitive_sorry,
                            local_custom_axiom, transitive_custom_axiom,
                            local_unsafe_or_extern, transitive_unsafe_or_extern
                        FROM file_t3_audit
                        WHERE (repo, path) IN (VALUES {vals})
                        """,
                        flat,
                    ).fetchall()
                    for row in rows:
                        key = (str(row[0]), str(row[1]).replace("\\", "/").lstrip("./"))
                        cone = str(row[2] or "").strip()
                        t3_rows[key] = (
                            cone,
                            str(row[3] or ""),
                            int(row[4] or 0),
                            int(row[5] or 0),
                            int(row[6] or 0),
                            int(row[7] or 0),
                            int(row[8] or 0),
                            int(row[9] or 0),
                        )
                        if cone:
                            cones_needed.add(cone)
            finally:
                conn3.close()
        except sqlite3.Error:
            pass

    t0_map: dict[str, tuple[str, str]] = {}
    if cones_needed and t0_p.is_file():
        try:
            conn0 = _connect_ro(t0_p)
            try:
                cone_list = sorted(cones_needed)
                for off in range(0, len(cone_list), 500):
                    chunk = cone_list[off : off + 500]
                    ph = ",".join("?" for _ in chunk)
                    for c_hash, lane, k_eng in conn0.execute(
                        f"""
                        SELECT cone_sha256, lane, kernel_engine
                        FROM t0_cone_receipts
                        WHERE cone_sha256 IN ({ph}) AND +status = 't0_verified'
                        """,
                        chunk,
                    ).fetchall():
                        t0_map[str(c_hash)] = (str(lane or "lane1_lake"), str(k_eng or "standard"))
            finally:
                conn0.close()
        except sqlite3.Error:
            pass

    out: dict[tuple[str, str], dict[str, Any]] = {}
    for key in norm_pairs:
        info = t3_rows.get(key)
        if info is None:
            out[key] = {
                "assurance_level": "T5",
                "t0_verified": False,
                "t0_receipt_url": None,
                "t0_lane": None,
                "t0_verification_mode": None,
                "cone_sha256": None,
                "transitive_clean": None,
                "transitive_status": "unknown",
            }
            continue
        cone, t3_st, l_sorry, t_sorry, l_ax, t_ax, l_uns, t_uns = info
        t_clean = t3_st == "t3_clean"
        t0_hit = t0_map.get(cone) if cone else None
        if t0_hit is not None:
            lane, k_eng = t0_hit
            out[key] = {
                "assurance_level": "T0",
                "t0_verified": True,
                "t0_receipt_url": f"/api/v1/t0/receipt?cone={cone}",
                "t0_lane": lane,
                "t0_verification_mode": _verification_mode_for_receipt(lane, k_eng),
                "cone_sha256": cone,
                "transitive_clean": True,
                "transitive_status": "t0_verified",
            }
        elif t_clean:
            out[key] = {
                "assurance_level": "T3-transitive-clean",
                "t0_verified": False,
                "t0_receipt_url": None,
                "t0_lane": None,
                "t0_verification_mode": None,
                "cone_sha256": cone or None,
                "transitive_clean": True,
                "transitive_status": "transitive_clean",
            }
        else:
            if l_sorry or t_sorry:
                t_status = "transitive_sorry"
            elif l_uns or t_uns:
                t_status = "transitive_unsafe"
            elif l_ax or t_ax:
                t_status = "transitive_axiom"
            else:
                t_status = "t3_flagged"
            out[key] = {
                "assurance_level": "T3-sorry",
                "t0_verified": False,
                "t0_receipt_url": None,
                "t0_lane": None,
                "t0_verification_mode": None,
                "cone_sha256": cone or None,
                "transitive_clean": False,
                "transitive_status": t_status,
            }
    return out


def enrich_hits_with_assurance(
    hits: list[dict[str, Any]],
    *,
    t3_db_path: Path,
    t0_db_path: Path,
) -> list[dict[str, Any]]:
    """Attach `assurance_level`, `t0_verified`, `t0_receipt_url`, and `cone_sha256` to a list of hit dicts in-place."""
    if not hits:
        return hits
    pairs = [
        (str(h.get("repo") or ""), str(h.get("path") or ""))
        for h in hits
        if h.get("repo") and h.get("path")
    ]
    amap = lookup_files_assurance(t3_db_path, t0_db_path, pairs)
    for h in hits:
        r = str(h.get("repo") or "").strip()
        p = str(h.get("path") or "").replace("\\", "/").lstrip("./")
        a = amap.get((r, p))
        if a is not None:
            h["assurance_level"] = a["assurance_level"]
            h["t0_verified"] = a["t0_verified"]
            h["t0_receipt_url"] = a["t0_receipt_url"]
            if a["t0_lane"]:
                h["t0_lane"] = a["t0_lane"]
            if a["t0_verification_mode"]:
                h["t0_verification_mode"] = a["t0_verification_mode"]
            if a["cone_sha256"]:
                h["cone_sha256"] = a["cone_sha256"]
            h["transitive_status"] = a["transitive_status"]
        else:
            h.setdefault("assurance_level", "T5")
            h.setdefault("t0_verified", False)
            h.setdefault("t0_receipt_url", None)
    return hits


_REPO_T0_CACHE_LOCK = threading.Lock()
_REPO_T0_CACHE: dict[tuple[str, str], tuple[float, float, float, dict[str, dict[str, Any]]]] = {}

_T3_SNAPSHOT_CACHE_MIN_BYTES = 1_048_576
_T3_SNAPSHOT_CACHE_LOCK = threading.Lock()
_T3_SNAPSHOT_CACHE: dict[str, "_T3CorpusSnapshot"] = {}

_T0_ROLLUP_DISK_MIN_CONES = 5_000
_T0_ROLLUP_STAT_FASTPATH_MIN_CONES = 5_000
_T0_ROLLUP_CACHE_LOCK = threading.Lock()
_T0_ROLLUP_KEY_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_T0_ROLLUP_CACHE: dict[tuple[str, str], "_T0T3VerifiedRollup"] = {}
_T0_ROLLUP_DISK_SAVED: dict[tuple[str, str], tuple[int, float]] = {}

_REPOS_PRIORITY_META_LOCK = threading.Lock()
_REPOS_PRIORITY_META_CACHE: dict[str, tuple[int, int, dict[str, dict[str, Any]]]] = {}


def _stat_ino_mtime_size(path: Path) -> tuple[int, int, int]:
    try:
        st = path.stat()
        return int(st.st_ino), int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        return 0, 0, 0


@dataclass(frozen=True)
class _T3CorpusSnapshot:
    t3_sig: tuple[Any, ...]
    t3_audited_repos: int
    total_audited_files: int
    t3_clean_files: int
    t3_sorry_files: int
    t3_axiom_files: int
    t3_unsafe_files: int
    t0_eligible_files: int
    repo_sum_unique_cones: int
    t3_meta: dict[str, str]
    elig_by_repo: dict[str, int]
    proj_pool_map: dict[tuple[str, str], tuple[str, str]]
    pool_base_agg: list[tuple[str, str, int, int, int]]
    # Pre-filtered alert-free, valid-elan-toolchain Lake projects with t0_eligible_files >= 1:
    # (repo, project_root, lakefile_path, tc, tc_norm, mrev, brev, crev, manifest_hash, head_sha,
    #  lean_file_count, elig_files, pool_key, cslib_pool_key, is_mathlib_free, affinity_key)
    eligible_projects: list[tuple[Any, ...]]


@dataclass(frozen=True)
class _T0T3VerifiedRollup:
    t3_sig: tuple[Any, ...]
    t0_identity: tuple[int, str]
    t0_file_sig: tuple[tuple[int, int, int], tuple[int, int, int]]
    t0_updated_at: str
    max_rowid: int
    verified_cone_count: int
    receipt_counts: dict[str, int]
    lane_counts: dict[str, int]
    mode_counts: dict[str, int]
    t0_verified_files: int
    t0_verified_eligible_files: int
    t0_verified_eligible_cones: int
    verified_by_repo: dict[str, int]
    ver_elig_by_repo: dict[str, int]
    verified_by_project: dict[tuple[str, str], int]
    ver_pool_map: dict[tuple[str, str], int]


def _get_t3_corpus_snapshot(conn: sqlite3.Connection, t3_p: Path) -> _T3CorpusSnapshot:
    """Load and cache immutable per-snapshot `repo_t3_state` + `lake_projects` metadata."""
    resolved = t3_p.resolve()
    t3_fstat = _stat_ino_mtime_size(resolved)
    wal_fstat = _stat_ino_mtime_size(resolved.with_name(f"{resolved.name}-wal"))
    agg_t3 = conn.execute(
        """
        SELECT
            COUNT(*),
            COALESCE(SUM(total_files), 0),
            COALESCE(SUM(transitive_clean_files), 0),
            COALESCE(SUM(transitive_sorry_files), 0),
            COALESCE(SUM(transitive_axiom_files), 0),
            COALESCE(SUM(transitive_unsafe_files), 0),
            COALESCE(SUM(t0_eligible_files), 0),
            COALESCE(SUM(unique_eligible_cone_hashes), 0)
        FROM repo_t3_state
        """
    ).fetchone()
    t3_audited_repos = int(agg_t3[0] or 0)
    total_audited_files = int(agg_t3[1] or 0)
    t3_clean_files = int(agg_t3[2] or 0)
    t3_sorry_files = int(agg_t3[3] or 0)
    t3_axiom_files = int(agg_t3[4] or 0)
    t3_unsafe_files = int(agg_t3[5] or 0)
    t0_eligible_files = int(agg_t3[6] or 0)
    repo_sum_unique_cones = int(agg_t3[7] or 0)

    t3_meta: dict[str, str] = {}
    try:
        t3_meta = {str(k): str(v) for k, v in conn.execute("SELECT key, value FROM meta").fetchall()}
    except sqlite3.Error:
        t3_meta = {}

    t3_sig = (
        t3_fstat,
        wal_fstat,
        t3_meta.get("updated_at_utc", ""),
        t3_audited_repos,
        total_audited_files,
        t0_eligible_files,
    )
    path_key = str(resolved)
    use_cache = t3_fstat[2] >= _T3_SNAPSHOT_CACHE_MIN_BYTES
    if use_cache:
        with _T3_SNAPSHOT_CACHE_LOCK:
            cached = _T3_SNAPSHOT_CACHE.get(path_key)
            if cached is not None and cached.t3_sig == t3_sig:
                return cached

    elig_by_repo = {
        str(r[0]): int(r[1] or 0)
        for r in conn.execute(
            "SELECT repo, t0_eligible_files FROM repo_t3_state WHERE t0_eligible_files > 0"
        ).fetchall()
    }

    lp_cols = {str(c[1]) for c in conn.execute("PRAGMA table_info(lake_projects)").fetchall()}
    cslib_col = "cslib_rev" if "cslib_rev" in lp_cols else "NULL AS cslib_rev"

    proj_pool_map: dict[tuple[str, str], tuple[str, str]] = {}
    pool_agg_tmp: dict[tuple[str, str], list[int]] = {}
    eligible_projects: list[tuple[Any, ...]] = []

    for r in conn.execute(
        f"""
        SELECT
            repo,
            project_root,
            lakefile_path,
            COALESCE(lean_toolchain, ''),
            mathlib_rev,
            batteries_rev,
            {cslib_col},
            manifest_deps_hash,
            head_sha,
            lean_file_count,
            t0_eligible_files,
            lakefile_alert
        FROM lake_projects
        WHERE COALESCE(lean_toolchain, '') != ''
        """
    ):
        repo_s = str(r[0])
        proj_root_s = str(r[1] or "")
        tc_raw = str(r[3] or "")
        mrev_raw = str(r[4] or "")
        proj_pool_map[(repo_s, proj_root_s)] = (tc_raw, mrev_raw)

        lean_fc = int(r[9] or 0)
        elig_fc = int(r[10] or 0)
        if lean_fc > 0:
            acc = pool_agg_tmp.get((tc_raw, mrev_raw))
            if acc is None:
                pool_agg_tmp[(tc_raw, mrev_raw)] = [1, lean_fc, elig_fc]
            else:
                acc[0] += 1
                acc[1] += lean_fc
                acc[2] += elig_fc

        if int(r[11] or 0) == 0 and elig_fc >= 1:
            tc = tc_raw.strip()
            if not tc or tc.startswith((".", "/", "~")) or "\\" in tc or ("/" in tc and ":" not in tc):
                continue
            mrev = r[4] or None
            crev = (str(r[6]).strip() or None) if r[6] else None
            pk = make_pool_key(tc, mrev)
            cslib_pk = make_cslib_pool_key(tc, mrev, crev) if crev else None
            is_mathlib_free = mrev is None and crev is None
            affinity_key = cslib_pk or pk
            eligible_projects.append(
                (
                    repo_s,
                    proj_root_s,
                    str(r[2]),
                    tc,
                    normalize_toolchain_id(tc),
                    mrev,
                    r[5] or None,
                    crev,
                    str(r[7] or ""),
                    str(r[8] or ""),
                    lean_fc,
                    elig_fc,
                    pk,
                    cslib_pk,
                    is_mathlib_free,
                    affinity_key,
                )
            )

    pool_base_agg = [
        (tc_k, mrev_k, vals[0], vals[1], vals[2])
        for (tc_k, mrev_k), vals in sorted(
            pool_agg_tmp.items(),
            key=lambda kv: (-kv[1][2], -kv[1][1], kv[0][0], kv[0][1]),
        )
    ]

    snap = _T3CorpusSnapshot(
        t3_sig=t3_sig,
        t3_audited_repos=t3_audited_repos,
        total_audited_files=total_audited_files,
        t3_clean_files=t3_clean_files,
        t3_sorry_files=t3_sorry_files,
        t3_axiom_files=t3_axiom_files,
        t3_unsafe_files=t3_unsafe_files,
        t0_eligible_files=t0_eligible_files,
        repo_sum_unique_cones=repo_sum_unique_cones,
        t3_meta=t3_meta,
        elig_by_repo=elig_by_repo,
        proj_pool_map=proj_pool_map,
        pool_base_agg=pool_base_agg,
        eligible_projects=eligible_projects,
    )
    if use_cache:
        with _T3_SNAPSHOT_CACHE_LOCK:
            if len(_T3_SNAPSHOT_CACHE) >= 2 and path_key not in _T3_SNAPSHOT_CACHE:
                _T3_SNAPSHOT_CACHE.pop(next(iter(_T3_SNAPSHOT_CACHE)))
            _T3_SNAPSHOT_CACHE[path_key] = snap
    return snap


def _rollup_checkpoint_path(t0_p: Path) -> Path:
    return t0_p.resolve().parent / f".{t0_p.name}.rollup_v1.json"


def _rollup_disk_min_cones() -> int:
    try:
        return max(0, int(os.environ.get("GIGALEAN_T0_ROLLUP_DISK_MIN_CONES", str(_T0_ROLLUP_DISK_MIN_CONES))))
    except ValueError:
        return _T0_ROLLUP_DISK_MIN_CONES


def _t3_sig_to_json(t3_sig: tuple[Any, ...]) -> list[Any]:
    return [list(t3_sig[0]), list(t3_sig[1]), str(t3_sig[2]), int(t3_sig[3]), int(t3_sig[4]), int(t3_sig[5])]


def _try_load_rollup_checkpoint(
    t0_p: Path,
    *,
    expected_t3_sig: tuple[Any, ...],
    expected_t0_identity: tuple[int, str],
    cur_max_rowid: int,
    cur_verified_count: int,
) -> _T0T3VerifiedRollup | None:
    ckpt_p = _rollup_checkpoint_path(t0_p)
    if not ckpt_p.is_file():
        return None
    try:
        raw = json.loads(ckpt_p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("version") != 1:
            return None
        if raw.get("t3_sig") != _t3_sig_to_json(expected_t3_sig):
            return None
        if raw.get("t0_identity") != [int(expected_t0_identity[0]), str(expected_t0_identity[1])]:
            return None
        max_rid = int(raw["max_rowid"])
        ver_cnt = int(raw["verified_cone_count"])
        if max_rid < 0 or max_rid > cur_max_rowid or ver_cnt < 0 or ver_cnt > cur_verified_count:
            return None
        return _T0T3VerifiedRollup(
            t3_sig=expected_t3_sig,
            t0_identity=expected_t0_identity,
            t0_file_sig=((0, 0, 0), (0, 0, 0)),
            t0_updated_at=str(raw.get("t0_updated_at") or ""),
            max_rowid=max_rid,
            verified_cone_count=ver_cnt,
            receipt_counts={str(k): int(v) for k, v in (raw.get("receipt_counts") or {}).items()},
            lane_counts={str(k): int(v) for k, v in (raw.get("lane_counts") or {}).items()},
            mode_counts={str(k): int(v) for k, v in (raw.get("mode_counts") or {}).items()},
            t0_verified_files=int(raw["t0_verified_files"]),
            t0_verified_eligible_files=int(raw["t0_verified_eligible_files"]),
            t0_verified_eligible_cones=int(raw["t0_verified_eligible_cones"]),
            verified_by_repo={str(k): int(v) for k, v in (raw.get("verified_by_repo") or {}).items()},
            ver_elig_by_repo={str(k): int(v) for k, v in (raw.get("ver_elig_by_repo") or {}).items()},
            verified_by_project={
                (str(item[0]), str(item[1])): int(item[2])
                for item in (raw.get("verified_by_project") or [])
                if isinstance(item, list) and len(item) == 3
            },
            ver_pool_map={
                (str(item[0]), str(item[1])): int(item[2])
                for item in (raw.get("ver_pool_map") or [])
                if isinstance(item, list) and len(item) == 3
            },
        )
    except Exception:
        return None


def _try_save_rollup_checkpoint(t0_p: Path, rollup: _T0T3VerifiedRollup, *, force: bool = False) -> None:
    if rollup.verified_cone_count < _rollup_disk_min_cones():
        return
    ckey = (str(t0_p.resolve()), str(rollup.t3_sig[0][0]))
    now_mono = time.monotonic()
    if not force:
        prev_saved = _T0_ROLLUP_DISK_SAVED.get(ckey)
        if prev_saved is not None and (rollup.max_rowid - prev_saved[0]) < 2000 and (now_mono - prev_saved[1]) < 60.0:
            return
    ckpt_p = _rollup_checkpoint_path(t0_p)
    tmp_p = ckpt_p.parent / f".{ckpt_p.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    payload = {
        "version": 1,
        "t3_sig": _t3_sig_to_json(rollup.t3_sig),
        "t0_identity": [int(rollup.t0_identity[0]), str(rollup.t0_identity[1])],
        "t0_updated_at": rollup.t0_updated_at,
        "max_rowid": rollup.max_rowid,
        "verified_cone_count": rollup.verified_cone_count,
        "receipt_counts": rollup.receipt_counts,
        "lane_counts": rollup.lane_counts,
        "mode_counts": rollup.mode_counts,
        "t0_verified_files": rollup.t0_verified_files,
        "t0_verified_eligible_files": rollup.t0_verified_eligible_files,
        "t0_verified_eligible_cones": rollup.t0_verified_eligible_cones,
        "verified_by_repo": rollup.verified_by_repo,
        "ver_elig_by_repo": rollup.ver_elig_by_repo,
        "verified_by_project": [[k[0], k[1], v] for k, v in rollup.verified_by_project.items()],
        "ver_pool_map": [[k[0], k[1], v] for k, v in rollup.ver_pool_map.items()],
    }
    try:
        tmp_p.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp_p, ckpt_p)
        _T0_ROLLUP_DISK_SAVED[ckey] = (rollup.max_rowid, now_mono)
    except OSError:
        try:
            tmp_p.unlink(missing_ok=True)
        except OSError:
            pass


def _get_t0_t3_verified_rollup(
    t3_p: Path,
    t0_p: Path,
    *,
    t3_sig: tuple[Any, ...],
    proj_pool_map: dict[tuple[str, str], tuple[str, str]],
) -> _T0T3VerifiedRollup:
    """Compute or incrementally advance the unified T0 x T3 verified rollup in O(delta).

    Uses an explicit SQLite read transaction across `t3_p` and `ATTACH`ed `t0_p` so `MAX(rowid)`,
    `GROUP BY status`, and `WHERE r.rowid > ? AND +r.status = 't0_verified'` observe one atomic
    WAL snapshot. Mathematical conservation (`len(new_verified) == delta_verified_count`) guarantees
    exactness; any downgrade, deletion, or replacement seamlessly falls back to a full rebuild.
    """
    t3_res = t3_p.resolve()
    t0_res = t0_p.resolve()
    ckey = (str(t3_res), str(t0_res))
    with _T0_ROLLUP_CACHE_LOCK:
        key_lock = _T0_ROLLUP_KEY_LOCKS.get(ckey)
        if key_lock is None:
            key_lock = threading.Lock()
            _T0_ROLLUP_KEY_LOCKS[ckey] = key_lock

    with key_lock:
        t0_fstat = _stat_ino_mtime_size(t0_res)
        t0_wal_fstat = _stat_ino_mtime_size(t0_res.with_name(f"{t0_res.name}-wal"))
        t0_file_sig = (t0_fstat, t0_wal_fstat)

        with _T0_ROLLUP_CACHE_LOCK:
            prev = _T0_ROLLUP_CACHE.get(ckey)

        uri = t3_res.as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
        try:
            conn.execute("PRAGMA query_only = ON;")
            conn.execute("PRAGMA busy_timeout = 5000;")
            conn.execute("ATTACH DATABASE ? AS t0db", (t0_res.as_uri() + "?mode=ro",))
            try:
                conn.execute("BEGIN")
                try:
                    meta0 = {str(k): str(v) for k, v in conn.execute("SELECT key, value FROM t0db.meta").fetchall()}
                    t0_created = meta0.get("created_at_utc", "")
                    t0_updated = meta0.get("updated_at_utc", "")
                    t0_identity = (t0_fstat[0], t0_created)
                    cur_max_rowid = int(
                        conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM t0db.t0_cone_receipts").fetchone()[0] or 0
                    )

                    # Fast Path A (0.4ms): DB files, updated_at, and MAX(rowid) all unchanged on a large corpus.
                    if (
                        prev is not None
                        and prev.t3_sig == t3_sig
                        and prev.t0_identity == t0_identity
                        and prev.max_rowid == cur_max_rowid
                        and prev.t0_file_sig == t0_file_sig
                        and prev.t0_updated_at == t0_updated
                        and prev.verified_cone_count >= _T0_ROLLUP_STAT_FASTPATH_MIN_CONES
                    ):
                        return prev

                    receipt_counts: dict[str, int] = {}
                    for st, cnt in conn.execute(
                        "SELECT status, COUNT(*) FROM t0db.t0_cone_receipts GROUP BY status"
                    ).fetchall():
                        receipt_counts[str(st)] = int(cnt or 0)
                    cur_verified_count = int(receipt_counts.get("t0_verified", 0))

                    # Exact unchanged check (covers small DBs and WAL checkpoint resets with zero logical changes).
                    if (
                        prev is not None
                        and prev.t3_sig == t3_sig
                        and prev.t0_identity == t0_identity
                        and prev.max_rowid == cur_max_rowid
                        and prev.verified_cone_count == cur_verified_count
                        and prev.receipt_counts == receipt_counts
                    ):
                        if prev.t0_file_sig != t0_file_sig or prev.t0_updated_at != t0_updated:
                            refreshed = _T0T3VerifiedRollup(
                                t3_sig=prev.t3_sig,
                                t0_identity=prev.t0_identity,
                                t0_file_sig=t0_file_sig,
                                t0_updated_at=t0_updated,
                                max_rowid=prev.max_rowid,
                                verified_cone_count=prev.verified_cone_count,
                                receipt_counts=prev.receipt_counts,
                                lane_counts=prev.lane_counts,
                                mode_counts=prev.mode_counts,
                                t0_verified_files=prev.t0_verified_files,
                                t0_verified_eligible_files=prev.t0_verified_eligible_files,
                                t0_verified_eligible_cones=prev.t0_verified_eligible_cones,
                                verified_by_repo=prev.verified_by_repo,
                                ver_elig_by_repo=prev.ver_elig_by_repo,
                                verified_by_project=prev.verified_by_project,
                                ver_pool_map=prev.ver_pool_map,
                            )
                            with _T0_ROLLUP_CACHE_LOCK:
                                _T0_ROLLUP_CACHE[ckey] = refreshed
                            return refreshed
                        return prev

                    # Cold-worker checkpoint bootstrap from atomic sidecar JSON (skips full 6–10s scan!).
                    base: _T0T3VerifiedRollup | None = (
                        prev if (prev is not None and prev.t3_sig == t3_sig and prev.t0_identity == t0_identity) else None
                    )
                    if base is None and cur_verified_count >= _rollup_disk_min_cones():
                        base = _try_load_rollup_checkpoint(
                            t0_res,
                            expected_t3_sig=t3_sig,
                            expected_t0_identity=t0_identity,
                            cur_max_rowid=cur_max_rowid,
                            cur_verified_count=cur_verified_count,
                        )

                    # Fast Path B: O(delta) incremental advance via INTEGER PRIMARY KEY seek (`rowid > ?`).
                    if (
                        base is not None
                        and cur_max_rowid >= base.max_rowid
                        and cur_verified_count >= base.verified_cone_count
                    ):
                        expected_delta = cur_verified_count - base.verified_cone_count
                        new_cones = (
                            conn.execute(
                                """
                                SELECT r.rowid, r.cone_sha256, r.lane, r.kernel_engine
                                FROM t0db.t0_cone_receipts r
                                WHERE r.rowid > ?
                                  AND +r.status = 't0_verified'
                                """,
                                (base.max_rowid,),
                            ).fetchall()
                            if cur_max_rowid > base.max_rowid
                            else []
                        )
                        if len(new_cones) == expected_delta:
                            lane_counts = dict(base.lane_counts)
                            mode_counts = dict(base.mode_counts)
                            t0_verified_files = base.t0_verified_files
                            t0_verified_eligible_files = base.t0_verified_eligible_files
                            t0_verified_eligible_cones = base.t0_verified_eligible_cones
                            verified_by_repo = dict(base.verified_by_repo)
                            ver_elig_by_repo = dict(base.ver_elig_by_repo)
                            verified_by_project = dict(base.verified_by_project)
                            ver_pool_map = dict(base.ver_pool_map)

                            if new_cones:
                                for _rid, _csha, lane, k_eng in new_cones:
                                    l_str = str(lane or "lane1_lake")
                                    lane_counts[l_str] = lane_counts.get(l_str, 0) + 1
                                    vm = _verification_mode_for_receipt(l_str, str(k_eng or ""))
                                    mode_counts[vm] = mode_counts.get(vm, 0) + 1

                                last_elig_cone: str | None = None
                                for cone_sha, repo_name, proj_root, is_elig in conn.execute(
                                    """
                                    SELECT r.cone_sha256, f.repo, f.project_root, f.t0_eligible
                                    FROM t0db.t0_cone_receipts r
                                    CROSS JOIN file_t3_audit f
                                        ON f.cone_sha256 = r.cone_sha256
                                    WHERE r.rowid > ?
                                      AND +r.status = 't0_verified'
                                    """,
                                    (base.max_rowid,),
                                ):
                                    t0_verified_files += 1
                                    repo_s = str(repo_name)
                                    verified_by_repo[repo_s] = verified_by_repo.get(repo_s, 0) + 1
                                    if is_elig:
                                        t0_verified_eligible_files += 1
                                        cone_s = str(cone_sha)
                                        if cone_s != last_elig_cone:
                                            t0_verified_eligible_cones += 1
                                            last_elig_cone = cone_s
                                        ver_elig_by_repo[repo_s] = ver_elig_by_repo.get(repo_s, 0) + 1
                                        if proj_root is not None:
                                            pk_pair = (repo_s, str(proj_root or ""))
                                            verified_by_project[pk_pair] = verified_by_project.get(pk_pair, 0) + 1
                                    pool_pair = proj_pool_map.get((repo_s, str(proj_root or "")))
                                    if pool_pair is not None:
                                        ver_pool_map[pool_pair] = ver_pool_map.get(pool_pair, 0) + 1

                            updated_rollup = _T0T3VerifiedRollup(
                                t3_sig=t3_sig,
                                t0_identity=t0_identity,
                                t0_file_sig=t0_file_sig,
                                t0_updated_at=t0_updated,
                                max_rowid=cur_max_rowid,
                                verified_cone_count=cur_verified_count,
                                receipt_counts=receipt_counts,
                                lane_counts=lane_counts,
                                mode_counts=mode_counts,
                                t0_verified_files=t0_verified_files,
                                t0_verified_eligible_files=t0_verified_eligible_files,
                                t0_verified_eligible_cones=t0_verified_eligible_cones,
                                verified_by_repo=verified_by_repo,
                                ver_elig_by_repo=ver_elig_by_repo,
                                verified_by_project=verified_by_project,
                                ver_pool_map=ver_pool_map,
                            )
                            with _T0_ROLLUP_CACHE_LOCK:
                                if len(_T0_ROLLUP_CACHE) >= 4 and ckey not in _T0_ROLLUP_CACHE:
                                    _T0_ROLLUP_CACHE.pop(next(iter(_T0_ROLLUP_CACHE)))
                                _T0_ROLLUP_CACHE[ckey] = updated_rollup
                            _try_save_rollup_checkpoint(t0_res, updated_rollup, force=False)
                            return updated_rollup

                    # Fallback Path C: Full single-pass rebuild (once per T3 generation or on downgrade/replace).
                    lane_counts = {}
                    mode_counts = {"t0_elaborated": 0, "t0_replayed": 0}
                    for lane, k_eng, cnt in conn.execute(
                        "SELECT lane, kernel_engine, COUNT(*) FROM t0db.t0_cone_receipts WHERE status = 't0_verified' GROUP BY lane, kernel_engine"
                    ).fetchall():
                        l_str = str(lane or "lane1_lake")
                        c_int = int(cnt or 0)
                        lane_counts[l_str] = lane_counts.get(l_str, 0) + c_int
                        vm = _verification_mode_for_receipt(l_str, str(k_eng or ""))
                        mode_counts[vm] = mode_counts.get(vm, 0) + c_int

                    t0_verified_files = 0
                    t0_verified_eligible_files = 0
                    t0_verified_eligible_cones = 0
                    verified_by_repo = {}
                    ver_elig_by_repo = {}
                    verified_by_project = {}
                    ver_pool_map = {}
                    last_elig_cone = None
                    for cone_sha, repo_name, proj_root, is_elig in conn.execute(
                        """
                        SELECT r.cone_sha256, f.repo, f.project_root, f.t0_eligible
                        FROM t0db.t0_cone_receipts r
                        CROSS JOIN file_t3_audit f
                            ON f.cone_sha256 = r.cone_sha256
                        WHERE r.status = 't0_verified'
                        """
                    ):
                        t0_verified_files += 1
                        repo_s = str(repo_name)
                        verified_by_repo[repo_s] = verified_by_repo.get(repo_s, 0) + 1
                        if is_elig:
                            t0_verified_eligible_files += 1
                            cone_s = str(cone_sha)
                            if cone_s != last_elig_cone:
                                t0_verified_eligible_cones += 1
                                last_elig_cone = cone_s
                            ver_elig_by_repo[repo_s] = ver_elig_by_repo.get(repo_s, 0) + 1
                            if proj_root is not None:
                                pk_pair = (repo_s, str(proj_root or ""))
                                verified_by_project[pk_pair] = verified_by_project.get(pk_pair, 0) + 1
                        pool_pair = proj_pool_map.get((repo_s, str(proj_root or "")))
                        if pool_pair is not None:
                            ver_pool_map[pool_pair] = ver_pool_map.get(pool_pair, 0) + 1

                    full_rollup = _T0T3VerifiedRollup(
                        t3_sig=t3_sig,
                        t0_identity=t0_identity,
                        t0_file_sig=t0_file_sig,
                        t0_updated_at=t0_updated,
                        max_rowid=cur_max_rowid,
                        verified_cone_count=cur_verified_count,
                        receipt_counts=receipt_counts,
                        lane_counts=lane_counts,
                        mode_counts=mode_counts,
                        t0_verified_files=t0_verified_files,
                        t0_verified_eligible_files=t0_verified_eligible_files,
                        t0_verified_eligible_cones=t0_verified_eligible_cones,
                        verified_by_repo=verified_by_repo,
                        ver_elig_by_repo=ver_elig_by_repo,
                        verified_by_project=verified_by_project,
                        ver_pool_map=ver_pool_map,
                    )
                    with _T0_ROLLUP_CACHE_LOCK:
                        if len(_T0_ROLLUP_CACHE) >= 4 and ckey not in _T0_ROLLUP_CACHE:
                            _T0_ROLLUP_CACHE.pop(next(iter(_T0_ROLLUP_CACHE)))
                        _T0_ROLLUP_CACHE[ckey] = full_rollup
                    _try_save_rollup_checkpoint(t0_res, full_rollup, force=True)
                    return full_rollup
                finally:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
            finally:
                try:
                    conn.execute("DETACH DATABASE t0db")
                except sqlite3.Error:
                    pass
        finally:
            conn.close()


def lookup_repos_t0_summary(t3_db_path: Path, t0_db_path: Path, *, ttl_s: float = 30.0) -> dict[str, dict[str, Any]]:
    """Cached per-repository T3/T0 summary for `/api/v1/repos` enrichment."""
    t3_p = Path(t3_db_path).resolve()
    t0_p = Path(t0_db_path).resolve()
    if not t3_p.is_file():
        return {}
    try:
        t3_mt = t3_p.stat().st_mtime
    except OSError:
        return {}
    t0_mt = t0_p.stat().st_mtime if t0_p.is_file() else -1.0
    now = time.monotonic()
    ckey = (str(t3_p), str(t0_p))
    with _REPO_T0_CACHE_LOCK:
        cached = _REPO_T0_CACHE.get(ckey)
        if cached is not None and (now - cached[0]) < ttl_s and cached[1] == t3_mt and cached[2] == t0_mt:
            return cached[3]

    summary: dict[str, dict[str, Any]] = {}
    try:
        conn = _connect_ro(t3_p)
        try:
            for repo, tot, clean, elig in conn.execute(
                """
                SELECT repo, total_files, transitive_clean_files, t0_eligible_files
                FROM repo_t3_state
                """
            ).fetchall():
                summary[str(repo)] = {
                    "t3_audited_files": int(tot or 0),
                    "t3_transitive_clean_files": int(clean or 0),
                    "t0_eligible_files": int(elig or 0),
                    "t0_verified_files": 0,
                    "t0_verified_pct": 0.0,
                    "assurance_level": "T3-transitive-clean" if int(clean or 0) > 0 else ("T3-sorry" if int(tot or 0) > 0 else "T5"),
                }
            t3_snap = _get_t3_corpus_snapshot(conn, t3_p) if t0_p.is_file() else None
        finally:
            conn.close()
        if t0_p.is_file() and t3_snap is not None:
            rollup = _get_t0_t3_verified_rollup(
                t3_p,
                t0_p,
                t3_sig=t3_snap.t3_sig,
                proj_pool_map=t3_snap.proj_pool_map,
            )
            for r_name, vc in rollup.verified_by_repo.items():
                rec = summary.setdefault(
                    r_name,
                    {
                        "t3_audited_files": vc,
                        "t3_transitive_clean_files": vc,
                        "t0_eligible_files": vc,
                        "t0_verified_files": 0,
                        "t0_verified_pct": 0.0,
                        "assurance_level": "T5",
                    },
                )
                rec["t0_verified_files"] = vc
                denom = max(rec["t0_eligible_files"], vc)
                rec["t0_verified_pct"] = round(100.0 * vc / denom, 2) if denom > 0 else 0.0
                if vc > 0:
                    rec["assurance_level"] = (
                        "T0" if (rec["t0_eligible_files"] > 0 and vc >= rec["t0_eligible_files"]) else "T0-partial"
                    )
    except sqlite3.Error:
        return {}

    with _REPO_T0_CACHE_LOCK:
        _REPO_T0_CACHE[ckey] = (now, t3_mt, t0_mt, summary)
    return summary


_UNIQUE_ELIGIBLE_CONES_LOCK = threading.Lock()
_UNIQUE_ELIGIBLE_CONES_CACHE: dict[tuple[Any, ...], int] = {}
_UNIQUE_ELIGIBLE_CONES_TTL_CACHE: dict[str, tuple[float, int]] = {}
_UNIQUE_ELIGIBLE_CONES_REFRESHING: set[str] = set()
_LARGE_CORPUS_ELIGIBLE_THRESHOLD = 250_000


def _stat_mtime_size(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        return 0, 0


def _schedule_unique_eligible_cones_refresh(t3_p: Path) -> None:
    """Refresh exact global `COUNT(DISTINCT cone_sha256)` asynchronously without blocking HTTP reads."""
    path_key = str(t3_p.resolve())
    with _UNIQUE_ELIGIBLE_CONES_LOCK:
        if path_key in _UNIQUE_ELIGIBLE_CONES_REFRESHING:
            return
        _UNIQUE_ELIGIBLE_CONES_REFRESHING.add(path_key)

    def _worker() -> None:
        conn_bg: sqlite3.Connection | None = None
        try:
            conn_bg = _connect_ro(t3_p)
            cnt = int(
                conn_bg.execute(
                    "SELECT COUNT(DISTINCT cone_sha256) FROM file_t3_audit WHERE t0_eligible = 1"
                ).fetchone()[0]
                or 0
            )
            with _UNIQUE_ELIGIBLE_CONES_LOCK:
                if len(_UNIQUE_ELIGIBLE_CONES_TTL_CACHE) >= 16:
                    _UNIQUE_ELIGIBLE_CONES_TTL_CACHE.clear()
                _UNIQUE_ELIGIBLE_CONES_TTL_CACHE[path_key] = (time.monotonic(), cnt)
        except Exception:
            pass
        finally:
            if conn_bg is not None:
                try:
                    conn_bg.close()
                except Exception:
                    pass
            with _UNIQUE_ELIGIBLE_CONES_LOCK:
                _UNIQUE_ELIGIBLE_CONES_REFRESHING.discard(path_key)

    t = threading.Thread(target=_worker, name="gigalean-unique-cones-refresh", daemon=True)
    t.start()


def query_t0_coverage(
    t3_db_path: Path,
    t0_db_path: Path,
    *,
    analytics_db_path: Path | None = None,
    top_pools: int = 20,
) -> dict[str, Any]:
    """Compute corpus-wide T0 verification coverage by joining `t3_audit.db`, `t0_receipts.db`, and optional `analytics.db`."""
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
            "t3_audited_repos": 0,
            "t3_transitive_clean_files": 0,
            "t3_transitive_sorry_files": 0,
            "t3_transitive_axiom_files": 0,
            "t3_transitive_unsafe_files": 0,
            "t3_clean_pct_of_audited": 0.0,
            "t0_verified_repos": 0,
            "t0_fully_verified_repos": 0,
            "t0_verified_pct_of_eligible": 0.0,
            "t0_verified_pct_of_audited": 0.0,
            "repo_weighted_t0_pct": 0.0,
            "repo_fully_verified_pct": 0.0,
            "hot_files_tracked": 0,
            "hot_file_hits_total": 0,
            "hot_file_hits_t0_verified": 0,
            "hot_file_hits_t3_clean": 0,
            "query_weighted_t0_pct": 0.0,
            "query_weighted_t3_clean_pct": 0.0,
            "dedup_amplification_ratio": 1.0,
            "receipt_status_counts": {},
            "verified_by_lane": {},
            "verified_by_mode": {},
            "pools_ready": 0,
            "top_pools_coverage": [],
        }

    # Base T0 metadata (small tables always read live; full cone receipt scans avoided when T3+T0 rollup runs)
    receipt_counts: dict[str, int] = {}
    lane_counts: dict[str, int] = {}
    mode_counts: dict[str, int] = {"t0_elaborated": 0, "t0_replayed": 0}
    project_run_counts: dict[str, int] = {}
    ready_keys: set[str] = set()
    pools_ready = 0
    pools_total = 0
    pools_bytes = 0
    t0_updated: str | None = None

    if has_t0:
        conn0 = _connect_ro(t0_p)
        try:
            meta0 = dict(conn0.execute("SELECT key, value FROM meta").fetchall())
            t0_updated = meta0.get("updated_at_utc")
            if not has_t3:
                for st, cnt in conn0.execute(
                    "SELECT status, COUNT(*) FROM t0_cone_receipts GROUP BY status"
                ).fetchall():
                    receipt_counts[str(st)] = int(cnt or 0)
                for lane, k_eng, cnt in conn0.execute(
                    "SELECT lane, kernel_engine, COUNT(*) FROM t0_cone_receipts WHERE status = 't0_verified' GROUP BY lane, kernel_engine"
                ).fetchall():
                    l_str = str(lane or "lane1_lake")
                    c_int = int(cnt or 0)
                    lane_counts[l_str] = lane_counts.get(l_str, 0) + c_int
                    vm = _verification_mode_for_receipt(l_str, str(k_eng or ""))
                    mode_counts[vm] = mode_counts.get(vm, 0) + c_int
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
            if pools_ready > 0:
                ready_keys = {
                    str(r[0])
                    for r in conn0.execute("SELECT pool_key FROM t0_base_pools WHERE status = 'ready'").fetchall()
                }
        finally:
            conn0.close()

    total_audited_files = 0
    t3_audited_repos = 0
    t3_clean_files = 0
    t3_sorry_files = 0
    t3_axiom_files = 0
    t3_unsafe_files = 0
    t0_eligible_files = 0
    unique_eligible_cones = 0
    t0_verified_files = 0
    t0_verified_eligible_files = 0
    t0_verified_eligible_cones = 0
    t0_verified_repos = 0
    t0_fully_verified_repos = 0
    top_pools_cov: list[dict[str, Any]] = []

    if has_t3:
        conn = _connect_ro(t3_p)
        try:
            t3_snap = _get_t3_corpus_snapshot(conn, t3_p)
            t3_audited_repos = t3_snap.t3_audited_repos
            total_audited_files = t3_snap.total_audited_files
            t3_clean_files = t3_snap.t3_clean_files
            t3_sorry_files = t3_snap.t3_sorry_files
            t3_axiom_files = t3_snap.t3_axiom_files
            t3_unsafe_files = t3_snap.t3_unsafe_files
            t0_eligible_files = t3_snap.t0_eligible_files
            repo_sum_unique_cones = t3_snap.repo_sum_unique_cones
            t3_meta = t3_snap.t3_meta

            meta_cones = t3_meta.get("unique_eligible_cones")
            meta_cones_for_elig = t3_meta.get("unique_eligible_cones_for_eligible_files")
            meta_cones_valid = False
            if meta_cones is not None and meta_cones.isdigit():
                if meta_cones_for_elig is None or not meta_cones_for_elig.isdigit():
                    meta_cones_valid = True
                else:
                    meta_elig_int = int(meta_cones_for_elig)
                    tol = 0 if t0_eligible_files <= _LARGE_CORPUS_ELIGIBLE_THRESHOLD else max(1000, int(0.02 * t0_eligible_files))
                    meta_cones_valid = abs(meta_elig_int - t0_eligible_files) <= tol

            if meta_cones_valid and meta_cones is not None:
                unique_eligible_cones = int(meta_cones)
            elif t0_eligible_files <= _LARGE_CORPUS_ELIGIBLE_THRESHOLD:
                db_sig = _stat_mtime_size(t3_p)
                wal_sig = _stat_mtime_size(t3_p.with_name(f"{t3_p.name}-wal"))
                cache_key = (
                    str(t3_p.resolve()),
                    t3_audited_repos,
                    total_audited_files,
                    t0_eligible_files,
                    t3_meta.get("updated_at_utc", ""),
                    db_sig,
                    wal_sig,
                )
                with _UNIQUE_ELIGIBLE_CONES_LOCK:
                    cached_cones = _UNIQUE_ELIGIBLE_CONES_CACHE.get(cache_key)
                if cached_cones is not None:
                    unique_eligible_cones = cached_cones
                else:
                    unique_eligible_cones = int(
                        conn.execute(
                            "SELECT COUNT(DISTINCT cone_sha256) FROM file_t3_audit WHERE t0_eligible = 1"
                        ).fetchone()[0]
                        or 0
                    )
                    with _UNIQUE_ELIGIBLE_CONES_LOCK:
                        if len(_UNIQUE_ELIGIBLE_CONES_CACHE) >= 16:
                            _UNIQUE_ELIGIBLE_CONES_CACHE.clear()
                        _UNIQUE_ELIGIBLE_CONES_CACHE[cache_key] = unique_eligible_cones
            else:
                try:
                    cones_ttl = max(30.0, float(os.environ.get("GIGALEAN_T0_UNIQUE_CONES_TTL_SEC", "600")))
                except ValueError:
                    cones_ttl = 600.0
                path_key = str(t3_p.resolve())
                now_mono = time.monotonic()
                with _UNIQUE_ELIGIBLE_CONES_LOCK:
                    ttl_entry = _UNIQUE_ELIGIBLE_CONES_TTL_CACHE.get(path_key)
                if ttl_entry is not None and (now_mono - ttl_entry[0]) < cones_ttl:
                    unique_eligible_cones = ttl_entry[1]
                else:
                    # Stale-while-revalidate: never block HTTP reads on a multi-million-row DISTINCT scan.
                    _schedule_unique_eligible_cones_refresh(t3_p)
                    if ttl_entry is not None:
                        unique_eligible_cones = ttl_entry[1]
                    else:
                        unique_eligible_cones = repo_sum_unique_cones if repo_sum_unique_cones > 0 else t0_eligible_files
        finally:
            conn.close()

        if has_t0:
            rollup = _get_t0_t3_verified_rollup(
                t3_p,
                t0_p,
                t3_sig=t3_snap.t3_sig,
                proj_pool_map=t3_snap.proj_pool_map,
            )
            receipt_counts = dict(rollup.receipt_counts)
            lane_counts = dict(rollup.lane_counts)
            mode_counts = dict(rollup.mode_counts)
            if rollup.t0_updated_at:
                t0_updated = rollup.t0_updated_at
            t0_verified_files = rollup.t0_verified_files
            t0_verified_eligible_files = rollup.t0_verified_eligible_files
            t0_verified_eligible_cones = rollup.t0_verified_eligible_cones
            t0_verified_repos = len(rollup.verified_by_repo)
            elig_by_repo = t3_snap.elig_by_repo
            t0_fully_verified_repos = sum(
                1
                for repo_name, v_cnt in rollup.ver_elig_by_repo.items()
                if elig_by_repo.get(repo_name, 0) > 0 and v_cnt >= elig_by_repo[repo_name]
            )
            ver_pool_map = rollup.ver_pool_map
            for tc, mrev_str, n_proj, n_files, elig in t3_snap.pool_base_agg[: max(1, min(int(top_pools), 100))]:
                mrev = mrev_str or None
                pk = make_pool_key(tc, mrev)
                ver = int(ver_pool_map.get((tc, mrev_str), 0))
                top_pools_cov.append(
                    {
                        "pool_key": pk,
                        "lean_toolchain": tc,
                        "mathlib_rev": mrev,
                        "pool_ready": pk in ready_keys,
                        "projects": n_proj,
                        "lean_files": n_files,
                        "t0_eligible_files": elig,
                        "t0_verified_files": ver,
                        "t0_verified_pct_of_eligible": round(100.0 * ver / elig, 2) if elig > 0 else 0.0,
                    }
                )

    verified_unique_cones = int(receipt_counts.get("t0_verified", 0))

    # Query-weighted T0% from live hot_file_hits in analytics.db
    hot_files_tracked = 0
    hot_hits_total = 0
    hot_hits_t0 = 0
    hot_hits_t3_clean = 0
    if analytics_db_path is not None:
        from .analytics import query_hot_files

        hot_map = query_hot_files(analytics_db_path, limit=10000)
        if hot_map:
            hot_files_tracked = len(hot_map)
            hot_hits_total = sum(hot_map.values())
            amap = lookup_files_assurance(t3_p, t0_p, hot_map.keys())
            for pair, cnt in hot_map.items():
                a = amap.get(pair)
                if not a:
                    continue
                if a["assurance_level"] == "T0":
                    hot_hits_t0 += cnt
                    hot_hits_t3_clean += cnt
                elif a["assurance_level"] == "T3-transitive-clean":
                    hot_hits_t3_clean += cnt

    pct_eligible = round(100.0 * t0_verified_eligible_files / t0_eligible_files, 2) if t0_eligible_files > 0 else 0.0
    pct_audited = round(100.0 * t0_verified_files / total_audited_files, 2) if total_audited_files > 0 else 0.0
    t3_clean_pct = round(100.0 * t3_clean_files / total_audited_files, 2) if total_audited_files > 0 else 0.0
    repo_weighted_pct = round(100.0 * t0_verified_repos / t3_audited_repos, 2) if t3_audited_repos > 0 else 0.0
    repo_full_pct = round(100.0 * t0_fully_verified_repos / t3_audited_repos, 2) if t3_audited_repos > 0 else 0.0
    query_weighted_t0_pct = round(100.0 * hot_hits_t0 / hot_hits_total, 2) if hot_hits_total > 0 else 0.0
    query_weighted_t3_clean_pct = round(100.0 * hot_hits_t3_clean / hot_hits_total, 2) if hot_hits_total > 0 else 0.0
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
        "t3_audited_repos": t3_audited_repos,
        "t3_transitive_clean_files": t3_clean_files,
        "t3_transitive_sorry_files": t3_sorry_files,
        "t3_transitive_axiom_files": t3_axiom_files,
        "t3_transitive_unsafe_files": t3_unsafe_files,
        "t3_clean_pct_of_audited": t3_clean_pct,
        "t0_eligible_files": t0_eligible_files,
        "unique_eligible_cones": unique_eligible_cones,
        "t0_verified_unique_cones": verified_unique_cones,
        "t0_verified_eligible_cones": t0_verified_eligible_cones,
        "t0_verified_files": t0_verified_files,
        "t0_verified_eligible_files": t0_verified_eligible_files,
        "t0_verified_repos": t0_verified_repos,
        "t0_fully_verified_repos": t0_fully_verified_repos,
        "t0_verified_pct_of_eligible": pct_eligible,
        "t0_verified_pct_of_audited": pct_audited,
        "repo_weighted_t0_pct": repo_weighted_pct,
        "repo_fully_verified_pct": repo_full_pct,
        "hot_files_tracked": hot_files_tracked,
        "hot_file_hits_total": hot_hits_total,
        "hot_file_hits_t0_verified": hot_hits_t0,
        "hot_file_hits_t3_clean": hot_hits_t3_clean,
        "query_weighted_t0_pct": query_weighted_t0_pct,
        "query_weighted_t3_clean_pct": query_weighted_t3_clean_pct,
        "dedup_amplification_ratio": amplification,
        "receipt_status_counts": receipt_counts,
        "verified_by_lane": lane_counts,
        "verified_by_mode": mode_counts,
        "project_runs": project_run_counts,
        "pools_total": pools_total,
        "pools_ready": pools_ready,
        "pools_ready_bytes": pools_bytes,
        "top_pools_coverage": top_pools_cov,
    }


PRIORITY_LANE_LABELS: dict[int, str] = {
    0: "lane0_hot_demand",
    1: "lane1_core_curated_papers",
    2: "lane2_small_community",
    3: "lane3_large_community",
}


def _load_repos_priority_metadata(repos_json_path: Path | None) -> dict[str, dict[str, Any]]:
    """Load lightweight `{repo: {trust_level, paper_count}}` from `api/repos.json` (cached by mtime+size)."""
    if repos_json_path is None:
        return {}
    rp = Path(repos_json_path)
    if not rp.is_file():
        return {}
    try:
        resolved = rp.resolve()
        st = resolved.stat()
        mtime_ns = int(st.st_mtime_ns)
        size_b = int(st.st_size)
    except OSError:
        return {}
    path_key = str(resolved)
    with _REPOS_PRIORITY_META_LOCK:
        cached = _REPOS_PRIORITY_META_CACHE.get(path_key)
        if cached is not None and cached[0] == mtime_ns and cached[1] == size_b:
            return cached[2]
    try:
        doc = json.loads(resolved.read_text(encoding="utf-8"))
        entries = doc.get("repositories") if isinstance(doc, dict) else (doc if isinstance(doc, list) else [])
        out: dict[str, dict[str, Any]] = {}
        for item in entries or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("full_name") or item.get("repo") or "").strip()
            if not name:
                continue
            papers = item.get("paper_count")
            if papers is None:
                papers = len(item.get("paper_ids") or []) if isinstance(item.get("paper_ids"), list) else 0
            out[name] = {
                "trust_level": str(item.get("trust_level") or "community"),
                "paper_count": int(papers or 0),
                "tier": str(item.get("tier") or ""),
            }
        with _REPOS_PRIORITY_META_LOCK:
            if len(_REPOS_PRIORITY_META_CACHE) >= 8 and path_key not in _REPOS_PRIORITY_META_CACHE:
                _REPOS_PRIORITY_META_CACHE.pop(next(iter(_REPOS_PRIORITY_META_CACHE)))
            _REPOS_PRIORITY_META_CACHE[path_key] = (mtime_ns, size_b, out)
        return out
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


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
    analytics_db_path: Path | None = None,
    repos_json_path: Path | None = None,
    priority_lane: int | None = None,
    max_priority_lane: int | None = None,
    min_project_files: int | None = None,
    max_project_files: int | None = None,
    skip_failed_same_sha: bool = True,
    failed_retry_hours: float | None = None,
) -> list[dict[str, Any]]:
    """Select Lake projects with remaining unverified `t0_eligible` cones using the 4-lane priority scheduler.

    Priority lanes:
      - Lane 0 (`lane0_hot_demand`): Projects containing files returned in live search/MCP queries.
      - Lane 1 (`lane1_core_curated_papers`): `verified_core`, `curated`, or `paper_count > 0` repositories.
      - Lane 2 (`lane2_small_community`): Small clean community projects (`lean_file_count <= 100`) for rapid repo-weighted coverage.
      - Lane 3 (`lane3_large_community`): Remaining larger community projects.

    Within each lane, prioritizes already-warmed pools (when `prefer_warmed_pools=True`),
    larger shared pools, and highest unverified unique cone counts. When `shard_count > 1`
    and `shard_index` is set, partitions via `assign_queue_shards()` before applying `limit`.
    """
    t3_p = Path(t3_db_path)
    t0_p = Path(t0_db_path)
    if not t3_p.is_file():
        return []

    installed_set = set(discover_installed_toolchains()) if installed_toolchains_only else None
    repos_meta = _load_repos_priority_metadata(repos_json_path)

    # Load live search/MCP hot-file demand for Lane 0 priority
    hot_file_map: dict[tuple[str, str], int] = {}
    hot_repo_totals: dict[str, int] = {}
    if analytics_db_path is not None:
        from .analytics import query_hot_files

        hot_file_map = query_hot_files(analytics_db_path, limit=10000)
        for (h_repo, _h_path), cnt in hot_file_map.items():
            hot_repo_totals[h_repo] = hot_repo_totals.get(h_repo, 0) + cnt

    conn = _connect_ro(t3_p)
    try:
        has_t0 = t0_p.is_file()
        ready_keys: set[str] = set()
        recent_failed_shas: set[tuple[str, str, str]] = set()
        if failed_retry_hours is not None:
            eff_retry_hours = max(0.0, float(failed_retry_hours))
        else:
            try:
                eff_retry_hours = max(
                    0.0,
                    float(os.environ.get("GIGALEAN_T0_FAILED_RETRY_HOURS", str(DEFAULT_FAILED_RETRY_HOURS))),
                )
            except ValueError:
                eff_retry_hours = DEFAULT_FAILED_RETRY_HOURS

        if has_t0:
            conn.execute("ATTACH DATABASE ? AS t0db", (t0_p.resolve().as_uri() + "?mode=ro",))
            try:
                ready_keys = {
                    str(r[0])
                    for r in conn.execute("SELECT pool_key FROM t0db.t0_base_pools WHERE status = 'ready'").fetchall()
                }
            except sqlite3.Error:
                ready_keys = set()
            if skip_failed_same_sha and eff_retry_hours > 0.0:
                try:
                    run_cols = {
                        str(c[1]) for c in conn.execute("PRAGMA t0db.table_info(t0_project_runs)").fetchall()
                    }
                    cutoff_iso = (
                        datetime.now(timezone.utc) - timedelta(hours=eff_retry_hours)
                    ).strftime("%Y-%m-%dT%H:%M:%SZ")
                    fail_statuses = sorted(TERMINAL_FAILED_T0_STATUSES)
                    placeholders = ",".join("?" for _ in fail_statuses)
                    if "verifier_version" in run_cols:
                        f_rows = conn.execute(
                            f"""
                            SELECT repo, project_root, head_sha
                            FROM t0db.t0_project_runs
                            WHERE status IN ({placeholders})
                              AND files_verified = 0
                              AND head_sha != ''
                              AND verifier_version = ?
                              AND finished_at_utc >= ?
                            """,
                            (*fail_statuses, T0_VERIFIER_STRATEGY_VERSION, cutoff_iso),
                        ).fetchall()
                    else:
                        f_rows = []
                    recent_failed_shas = {
                        (str(fr[0]), str(fr[1] or ""), str(fr[2] or "")) for fr in f_rows
                    }
                except sqlite3.Error:
                    recent_failed_shas = set()

        # Map exact hot (repo, path) hits to their exact (repo, project_root) in file_t3_audit
        hot_project_hits: dict[tuple[str, str], int] = {}
        if hot_file_map:
            hot_pairs = list(hot_file_map.keys())
            for off in range(0, len(hot_pairs), 400):
                chunk = hot_pairs[off : off + 400]
                vals = ",".join("(?, ?)" for _ in chunk)
                flat: list[str] = []
                for r, p in chunk:
                    flat.extend((r, p))
                try:
                    for h_repo, h_path, h_proj in conn.execute(
                        f"SELECT repo, path, project_root FROM file_t3_audit WHERE (repo, path) IN (VALUES {vals})",
                        flat,
                    ).fetchall():
                        pk_pair = (str(h_repo), str(h_proj or ""))
                        cnt = hot_file_map.get((str(h_repo), str(h_path).replace("\\", "/").lstrip("./")), 0)
                        if cnt > 0:
                            hot_project_hits[pk_pair] = hot_project_hits.get(pk_pair, 0) + cnt
                except sqlite3.Error:
                    break

        t3_snap = _get_t3_corpus_snapshot(conn, t3_p)
        if has_t0:
            conn.execute("DETACH DATABASE t0db")

        verified_by_project: dict[tuple[str, str], int] = {}
        if has_t0:
            rollup = _get_t0_t3_verified_rollup(
                t3_p,
                t0_p,
                t3_sig=t3_snap.t3_sig,
                proj_pool_map=t3_snap.proj_pool_map,
            )
            verified_by_project = rollup.verified_by_project

        eff_min_unv = max(1, int(min_unverified_files))
        tc_filter = toolchain.strip() if toolchain else None
        min_pf = int(min_project_files) if (min_project_files is not None and int(min_project_files) > 0) else None
        max_pf = int(max_project_files) if (max_project_files is not None and int(max_project_files) > 0) else None

        # Rank projects:
        #   1. 4-lane priority (hot search hits -> verified_core/curated/papers -> small repos -> large)
        #   2. Already-warmed pool (or mathlib/cslib-free Lane 1) first when prefer_warmed_pools=True
        #   3. Larger shared pool size first (maximizes base-pool amortization)
        #   4. Highest unverified_unique_cones count
        pool_totals: dict[str, int] = {}
        items: list[dict[str, Any]] = []
        for (
            repo_name,
            proj_root,
            lakefile_path,
            tc,
            tc_norm,
            mrev,
            brev,
            crev,
            manifest_hash,
            head_sha_val,
            lean_file_count,
            elig_files,
            pk,
            cslib_pk,
            is_mathlib_free,
            affinity_key,
        ) in t3_snap.eligible_projects:
            if elig_files < eff_min_unv:
                continue
            if tc_filter is not None and tc != tc_filter:
                continue
            if min_pf is not None and elig_files < min_pf:
                continue
            if max_pf is not None and elig_files > max_pf:
                continue
            if installed_set is not None and tc_norm not in installed_set:
                continue
            ver_files = verified_by_project.get((repo_name, proj_root), 0)
            unv_files = elig_files - ver_files
            if unv_files < eff_min_unv:
                continue
            if recent_failed_shas and head_sha_val and (repo_name, proj_root, head_sha_val) in recent_failed_shas:
                continue
            unv_cones = unv_files
            pool_totals[affinity_key] = pool_totals.get(affinity_key, 0) + unv_cones

            # Determine 4-lane priority
            hot_hits = int(hot_project_hits.get((repo_name, proj_root), 0))
            if hot_hits == 0 and not proj_root:
                hot_hits = int(hot_repo_totals.get(repo_name, 0))
            rmeta = repos_meta.get(repo_name, {})
            trust_level = str(rmeta.get("trust_level") or "community")
            paper_count = int(rmeta.get("paper_count") or 0)

            if hot_hits > 0:
                p_lane = 0
            elif trust_level in ("verified_core", "curated") or paper_count > 0:
                p_lane = 1
            elif lean_file_count <= 100:
                p_lane = 2
            else:
                p_lane = 3

            if priority_lane is not None and p_lane != int(priority_lane):
                continue
            if max_priority_lane is not None and p_lane > int(max_priority_lane):
                continue
            pool_ready = (pk in ready_keys) or is_mathlib_free
            cslib_pool_ready = (cslib_pk in ready_keys) if cslib_pk else False
            items.append(
                {
                    "repo": repo_name,
                    "project_root": proj_root,
                    "lakefile_path": lakefile_path,
                    "lean_toolchain": tc,
                    "mathlib_rev": mrev,
                    "batteries_rev": brev,
                    "cslib_rev": crev,
                    "manifest_deps_hash": manifest_hash,
                    "head_sha": head_sha_val,
                    "lean_file_count": lean_file_count,
                    "t0_eligible_files": elig_files,
                    "unverified_files": unv_files,
                    "unverified_unique_cones": unv_cones,
                    "pool_key": pk,
                    "pool_ready": pool_ready,
                    "cslib_pool_key": cslib_pk,
                    "cslib_pool_ready": cslib_pool_ready,
                    "lane": "lane2_cslib" if crev else ("lane1_lake" if is_mathlib_free else "lane2_mathlib"),
                    "priority_lane": p_lane,
                    "priority_label": PRIORITY_LANE_LABELS.get(p_lane, f"lane{p_lane}"),
                    "hot_hit_count": hot_hits,
                    "trust_level": trust_level,
                    "paper_count": paper_count,
                }
            )

        def _warm_rank(x: dict[str, Any]) -> int:
            if not prefer_warmed_pools:
                return 0
            if x.get("cslib_rev"):
                if x["cslib_pool_ready"]:
                    return 0
                return 1 if x["pool_ready"] else 2
            return 0 if x["pool_ready"] else 2

        try:
            giant_threshold = max(
                1,
                int(os.environ.get("GIGALEAN_T0_GIANT_PROJECT_THRESHOLD", str(DEFAULT_GIANT_PROJECT_FILE_THRESHOLD))),
            )
        except ValueError:
            giant_threshold = DEFAULT_GIANT_PROJECT_FILE_THRESHOLD

        items.sort(
            key=lambda x: (
                x["priority_lane"],
                1 if int(x["t0_eligible_files"]) > giant_threshold else 0,
                -x["hot_hit_count"] if x["priority_lane"] == 0 else 0,
                _warm_rank(x),
                -pool_totals.get(str(x.get("cslib_pool_key") or x["pool_key"]), 0),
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


def build_project_dag_waves(
    eligible_files: list[dict[str, Any]],
    *,
    uncached_mod_names: set[str] | None = None,
    allowed_target_mods: set[str] | None = None,
    shard_count: int = 1,
    min_shard_wave_mods: int = 256,
    max_narrow_batch: int = 512,
) -> list[dict[str, Any]]:
    """Deterministically partition a project's eligible DAG into GCS-synced waves + parallel leaf wave.

    Properties:
      - Every module in `in_deg == 0` (no local eligible module imports it) goes to the final
        `"leaves"` wave, sharded across `shard_count` VMs with ZERO GCS upload or cross-VM sync.
      - Internal modules (`in_deg > 0`) that are ancestors of any uncached target module are
        grouped by `cone_depth` ascending:
          * Wide depth levels (`>= min_shard_wave_mods`): `"parallel"` wave split deterministically
            across all `shard_count` VMs (`blake2b(mod) % shard_count`).
          * Narrow consecutive depth levels (`< min_shard_wave_mods`): coalesced up to
            `max_narrow_batch` into a `"single"` wave built by `owner = wave_id % shard_count`.
      - All shards compute the bit-for-bit identical wave schedule from the same `audit_repo_directory`
        output with zero central coordinator round-trips.
    """
    k = max(1, int(shard_count))
    mod_depth: dict[str, int] = {}
    mod_imports: dict[str, list[str]] = {}
    all_mods: set[str] = set()
    for f in eligible_files:
        mn = str(f.get("module_name") or "").strip()
        if not mn:
            continue
        if allowed_target_mods is not None and mn not in allowed_target_mods:
            continue
        all_mods.add(mn)
        d = int(f.get("cone_depth") or 0)
        if mn not in mod_depth or d < mod_depth[mn]:
            mod_depth[mn] = d
        imps = [str(im).strip() for im in (f.get("imports") or []) if str(im).strip()]
        if mn not in mod_imports:
            mod_imports[mn] = imps
        else:
            existing = set(mod_imports[mn])
            for im in imps:
                if im not in existing:
                    mod_imports[mn].append(im)
                    existing.add(im)

    if not all_mods:
        return []

    # Determine the exact ancestor closure of uncached target modules so already-verified
    # leaf modules are never built, while already-verified internal ancestors needed by
    # uncached descendants are built once in their depth wave and shared via GCS.
    if uncached_mod_names is not None:
        needed_mods: set[str] = set()
        stack = [m for m in uncached_mod_names if m in all_mods]
        while stack:
            cur = stack.pop()
            if cur in needed_mods:
                continue
            needed_mods.add(cur)
            for im in mod_imports.get(cur, ()):
                if im in all_mods and im not in needed_mods:
                    stack.append(im)
    else:
        needed_mods = set(all_mods)

    if not needed_mods:
        return []

    in_deg: dict[str, int] = {m: 0 for m in needed_mods}
    for m in needed_mods:
        for im in mod_imports.get(m, ()):
            if im in in_deg and im != m:
                in_deg[im] += 1

    internal_by_depth: dict[int, list[str]] = {}
    leaf_mods: list[str] = []
    for m in sorted(needed_mods):
        if in_deg[m] > 0:
            internal_by_depth.setdefault(mod_depth.get(m, 0), []).append(m)
        else:
            if uncached_mod_names is None or m in uncached_mod_names:
                leaf_mods.append(m)

    def _shard_mods(mods: list[str]) -> list[list[str]]:
        buckets: list[list[str]] = [[] for _ in range(k)]
        for m in sorted(mods):
            b = int(hashlib.blake2b(m.encode("utf-8"), digest_size=4).hexdigest(), 16) % k
            buckets[b].append(m)
        return buckets

    waves: list[dict[str, Any]] = []
    narrow_buf: list[str] = []
    narrow_depths: list[int] = []

    def _flush_narrow() -> None:
        if not narrow_buf:
            return
        wid = len(waves)
        waves.append(
            {
                "wave_id": wid,
                "kind": "single",
                "depths": list(narrow_depths),
                "owner": wid % k,
                "mods": list(narrow_buf),
            }
        )
        narrow_buf.clear()
        narrow_depths.clear()

    eff_min_wide = max(k * 4, int(min_shard_wave_mods))
    eff_max_narrow = max(64, int(max_narrow_batch))
    for d in sorted(internal_by_depth.keys()):
        mods_d = sorted(internal_by_depth[d])
        if k > 1 and len(mods_d) >= eff_min_wide:
            _flush_narrow()
            wid = len(waves)
            waves.append(
                {
                    "wave_id": wid,
                    "kind": "parallel",
                    "depths": [d],
                    "shards": _shard_mods(mods_d),
                }
            )
        else:
            if narrow_buf and (len(narrow_buf) + len(mods_d) > eff_max_narrow):
                _flush_narrow()
            narrow_buf.extend(mods_d)
            narrow_depths.append(d)
    _flush_narrow()

    if leaf_mods:
        # Sort leaves by depth ascending within each shard for locality
        leaf_buckets: list[list[str]] = [[] for _ in range(k)]
        for m in sorted(leaf_mods, key=lambda x: (mod_depth.get(x, 0), x)):
            b = int(hashlib.blake2b(m.encode("utf-8"), digest_size=4).hexdigest(), 16) % k
            leaf_buckets[b].append(m)
        waves.append(
            {
                "wave_id": len(waves),
                "kind": "leaves",
                "depths": [],
                "shards": leaf_buckets,
            }
        )
    return waves


def _project_wave_cache_prefix(
    gcs_base_uri: str,
    *,
    full_name: str,
    project_root: str,
    head_sha: str,
    lean_toolchain: str,
    mathlib_rev: str | None,
    wave_tag: str = "",
) -> str:
    base = gcs_base_uri.strip().rstrip("/")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{full_name}__{project_root or 'root'}").strip("_")[:72] or "proj"
    sig = hashlib.sha256(
        f"{full_name}|{project_root}|{head_sha}|{lean_toolchain}|{mathlib_rev or ''}".encode("utf-8")
    ).hexdigest()[:16]
    plat = f"{platform.system().lower()}-{platform.machine().lower()}"
    tag_clean = re.sub(r"[^A-Za-z0-9._-]+", "_", (wave_tag or "").strip()).strip("_")[:32]
    ver_dir = f"v1-{tag_clean}" if tag_clean else "v1"
    return f"{base}/project-waves/{ver_dir}/{plat}/{slug}__{head_sha[:12] or 'head'}__{sig}"


def _find_gcs_storage_cli() -> tuple[str, str] | None:
    env = _build_env()
    for name in ("gcloud", "gsutil"):
        found = shutil.which(name, path=env.get("PATH"))
        if found:
            return name, found
    return None


def _gcs_wave_exists(obj_uri: str, *, timeout_s: float = 15.0) -> bool:
    cli = _find_gcs_storage_cli()
    if cli is None:
        return False
    kind, bin_path = cli
    cmd = (
        [bin_path, "storage", "objects", "describe", obj_uri, "--format=value(size)"]
        if kind == "gcloud"
        else [bin_path, "-q", "stat", obj_uri]
    )
    try:
        proc = subprocess.run(cmd, env=_build_env(), capture_output=True, text=True, timeout=timeout_s)
        return proc.returncode == 0
    except Exception:
        return False


def _collect_wave_artifact_rel_paths(proj_dir: Path, mod_names: list[str]) -> list[str]:
    """Collect relative paths under `.lake/build` for modules that have complete `.olean` + `.trace`."""
    from .t0_pools import _DEP_BUILD_IR_SUFFIXES, _DEP_BUILD_LIB_SUFFIXES

    rel_paths: list[str] = []
    seen: set[str] = set()
    lib_bases = (
        (Path(".lake") / "build" / "lib" / "lean", Path(".lake") / "build" / "ir"),
        (Path(".lake") / "build" / "lib", Path(".lake") / "build" / "ir"),
    )
    for mn in mod_names:
        parts = [p for p in mn.split(".") if p]
        if not parts:
            continue
        mod_rel = Path(*parts)
        for lib_base, ir_base in lib_bases:
            trace_rel = lib_base / mod_rel.with_suffix(".trace")
            olean_rel = lib_base / mod_rel.with_suffix(".olean")
            if (proj_dir / trace_rel).is_file() and (proj_dir / olean_rel).is_file():
                for suf in _DEP_BUILD_LIB_SUFFIXES:
                    cand_rel = lib_base / (str(mod_rel) + suf)
                    cand_abs = proj_dir / cand_rel
                    if cand_abs.is_file() and not cand_abs.is_symlink():
                        s = cand_rel.as_posix()
                        if s not in seen:
                            seen.add(s)
                            rel_paths.append(s)
                for suf in _DEP_BUILD_IR_SUFFIXES:
                    cand_rel = ir_base / (str(mod_rel) + suf)
                    cand_abs = proj_dir / cand_rel
                    if cand_abs.is_file() and not cand_abs.is_symlink():
                        s = cand_rel.as_posix()
                        if s not in seen:
                            seen.add(s)
                            rel_paths.append(s)
                break
    return rel_paths


def _upload_project_wave_tarball(
    proj_dir: Path,
    *,
    mod_names: list[str],
    clean_mods: set[str],
    obj_uri: str,
    timeout_s: float = 180.0,
) -> tuple[bool, int, str]:
    """Pack wave `.lake/build` artifacts + clean-module manifest into a `.tar.zst` and upload to GCS."""
    cli = _find_gcs_storage_cli()
    if cli is None:
        return False, 0, "no gcloud/gsutil binary available"
    kind, bin_path = cli
    rel_paths = _collect_wave_artifact_rel_paths(proj_dir, mod_names)
    zstd_bin = shutil.which("zstd", path=_build_env().get("PATH"))
    manifest_name = ".gigalean_wave_manifest.json"
    manifest_path = proj_dir / manifest_name
    manifest_doc = {
        "schema": "gigalean-wave-v1",
        "module_count": len(mod_names),
        "artifact_files": len(rel_paths),
        "clean_mods": sorted(clean_mods),
        "uploaded_at_utc": utcnow_iso(),
    }
    try:
        manifest_path.write_text(json.dumps(manifest_doc, separators=(",", ":")), encoding="utf-8")
        all_rel = [manifest_name, *rel_paths]
        with tempfile.TemporaryDirectory(prefix="gigalean_wave_up_") as td:
            td_p = Path(td)
            files_list = td_p / "files.txt"
            files_list.write_text("\n".join(all_rel) + "\n", encoding="utf-8")
            archive_path = td_p / ("wave.tar.zst" if zstd_bin else "wave.tar.gz")
            if zstd_bin:
                tar_cmd = [
                    "tar",
                    "-C",
                    str(proj_dir),
                    "-T",
                    str(files_list),
                    "-cf",
                    "-",
                ]
                p_tar = subprocess.Popen(tar_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                p_zst = subprocess.Popen(
                    [zstd_bin, "-T0", "-1", "-q", "-f", "-o", str(archive_path)],
                    stdin=p_tar.stdout,
                    stderr=subprocess.PIPE,
                )
                assert p_tar.stdout is not None
                p_tar.stdout.close()
                _, z_err = p_zst.communicate(timeout=timeout_s)
                _, t_err = p_tar.communicate(timeout=30.0)
                if p_tar.returncode != 0 or p_zst.returncode != 0:
                    return False, len(rel_paths), f"tar/zstd pack failed: {(t_err + z_err).decode('utf-8', errors='replace')[:240]}"
            else:
                proc = subprocess.run(
                    [
                        "tar",
                        "-C",
                        str(proj_dir),
                        "-T",
                        str(files_list),
                        "-czf",
                        str(archive_path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
                if proc.returncode != 0:
                    return False, len(rel_paths), f"tar pack failed: {(proc.stderr or '')[:240]}"
            up_cmd = (
                [bin_path, "storage", "cp", "--quiet", str(archive_path), obj_uri]
                if kind == "gcloud"
                else [bin_path, "-q", "cp", str(archive_path), obj_uri]
            )
            up_proc = subprocess.run(up_cmd, env=_build_env(), capture_output=True, text=True, timeout=timeout_s)
            if up_proc.returncode != 0:
                return False, len(rel_paths), f"gcs upload failed: {(up_proc.stderr or up_proc.stdout)[:240]}"
            return True, len(rel_paths), ""
    except Exception as exc:
        return False, len(rel_paths), str(exc)[:240]
    finally:
        try:
            manifest_path.unlink(missing_ok=True)
        except OSError:
            pass


def _download_and_extract_project_wave_tarball(
    proj_dir: Path,
    *,
    obj_uri: str,
    allowed_clean_mods: set[str],
    timeout_s: float = 180.0,
) -> tuple[bool, int, set[str], str]:
    """Download a peer shard's wave `.tar.zst`, validate zero symlinks/traversal, and merge into `.lake/build`."""
    cli = _find_gcs_storage_cli()
    if cli is None:
        return False, 0, set(), "no gcloud/gsutil binary available"
    kind, bin_path = cli
    zstd_bin = shutil.which("zstd", path=_build_env().get("PATH"))
    with tempfile.TemporaryDirectory(prefix="gigalean_wave_dl_") as td:
        td_p = Path(td)
        archive_path = td_p / "wave.archive"
        stage_dir = td_p / "stage"
        stage_dir.mkdir(parents=True, exist_ok=True)
        dl_cmd = (
            [bin_path, "storage", "cp", "--quiet", obj_uri, str(archive_path)]
            if kind == "gcloud"
            else [bin_path, "-q", "cp", obj_uri, str(archive_path)]
        )
        try:
            dl_proc = subprocess.run(dl_cmd, env=_build_env(), capture_output=True, text=True, timeout=timeout_s)
            if dl_proc.returncode != 0:
                return False, 0, set(), (dl_proc.stderr or dl_proc.stdout or "download failed")[:240]
            # Detect zstd magic (28 b5 2f fd) vs gzip
            magic = archive_path.read_bytes()[:4]
            if magic == b"\x28\xb5\x2f\xfd" and zstd_bin:
                p_zst = subprocess.Popen([zstd_bin, "-dc", str(archive_path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                p_tar = subprocess.Popen(
                    ["tar", "--no-same-owner", "--no-same-permissions", "-C", str(stage_dir), "-xf", "-"],
                    stdin=p_zst.stdout,
                    stderr=subprocess.PIPE,
                )
                assert p_zst.stdout is not None
                p_zst.stdout.close()
                _, t_err = p_tar.communicate(timeout=timeout_s)
                _, z_err = p_zst.communicate(timeout=30.0)
                if p_zst.returncode != 0 or p_tar.returncode != 0:
                    return False, 0, set(), f"extract failed: {(z_err + t_err).decode('utf-8', errors='replace')[:240]}"
            else:
                ex_proc = subprocess.run(
                    ["tar", "--no-same-owner", "--no-same-permissions", "-C", str(stage_dir), "-xzf", str(archive_path)],
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
                if ex_proc.returncode != 0:
                    return False, 0, set(), f"gzip extract failed: {(ex_proc.stderr or '')[:240]}"

            # Fail-closed validation: forbid symlinks and any path outside `.lake/build` or manifest
            stage_res = stage_dir.resolve()
            moved = 0
            peer_clean: set[str] = set()
            manifest_file = stage_res / ".gigalean_wave_manifest.json"
            if manifest_file.is_file() and not manifest_file.is_symlink():
                try:
                    mdoc = json.loads(manifest_file.read_text(encoding="utf-8"))
                    if isinstance(mdoc, dict) and isinstance(mdoc.get("clean_mods"), list):
                        peer_clean = {str(m) for m in mdoc["clean_mods"] if str(m) in allowed_clean_mods}
                except Exception:
                    peer_clean = set()

            stage_build = stage_res / ".lake" / "build"
            if stage_build.is_dir() and not stage_build.is_symlink():
                for dirpath, dirnames, filenames in os.walk(stage_build, followlinks=False):
                    dp = Path(dirpath)
                    for dn in dirnames:
                        if (dp / dn).is_symlink():
                            return False, 0, set(), f"symlink dir rejected in wave archive: {dn}"
                    rel_dir = dp.relative_to(stage_res)
                    dst_dir = proj_dir / rel_dir
                    dst_dir.mkdir(parents=True, exist_ok=True)
                    for fn in filenames:
                        src_f = dp / fn
                        if src_f.is_symlink() or not src_f.is_file():
                            return False, 0, set(), f"symlink/non-file rejected in wave archive: {fn}"
                        dst_f = dst_dir / fn
                        if not dst_f.exists():
                            try:
                                os.replace(src_f, dst_f)
                            except OSError:
                                shutil.copy2(src_f, dst_f)
                            moved += 1
            return True, moved, peer_clean, ""
        except Exception as exc:
            return False, 0, set(), str(exc)[:240]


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
    use_header_snapshots: bool = True,
    extra_header_snapshots: dict[str, Path] | None = None,
    build_chunk_size: int | None = None,
    on_chunk_receipts: Callable[[list[dict[str, Any]]], None] | None = None,
    stop_event: threading.Event | None = None,
    preverified_cone_hashes: set[str] | None = None,
    module_shard_index: int | None = None,
    module_shard_count: int = 1,
    project_cache_gcs_uri: str | None = None,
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

    report = audit_report or audit_repo_directory(
        root_p,
        full_name=full_name,
        head_sha=head_sha,
        project_root=pr_norm,
    )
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

    proj_files = [f for f in report.get("files", []) if str(f.get("project_root") or "") == pr_norm]
    eligible_files = [f for f in proj_files if f.get("t0_eligible")]
    ineligible_files = [f for f in proj_files if not f.get("t0_eligible")]

    uses_mathlib = _project_uses_mathlib(proj_dir, proj_meta, proj_files)
    is_self_mathlib = full_name.strip().lower() == "leanprover-community/mathlib4"
    is_self_cslib = full_name.strip().lower() == "leanprover/cslib"
    effective_crev: str | None = None if is_self_cslib else _extract_project_cslib_rev(proj_dir, proj_meta)
    uses_cslib = (not is_self_cslib) and _project_uses_cslib(proj_dir, proj_meta, proj_files)
    effective_mrev: str | None = mrev
    if not effective_mrev and not is_self_mathlib:
        inherited_mrev = _resolve_in_repo_path_mathlib_rev(proj_dir, root_p)
        if inherited_mrev:
            effective_mrev = inherited_mrev
            uses_mathlib = True
    pkey = make_pool_key(tc_norm, effective_mrev)
    lane = "lane2_cslib" if uses_cslib else ("lane2_mathlib" if uses_mathlib else "lane1_lake")

    def _finish(
        status: str,
        *,
        cached_cnt: int = 0,
        verified_cnt: int = 0,
        rejected_cnt: int = 0,
        failed_cnt: int = 0,
        pool_hit: bool = False,
        cslib_pool_hit: bool = False,
        receipt_blake3: str = "",
        error_summary: str = "",
        receipts_written: list[dict[str, Any]] | None = None,
        lane_override: str | None = None,
        header_snapshot_hits: int = 0,
        header_snapshot_misses: int = 0,
        dep_cache_hits: int = 0,
        dep_cache_harvested: int = 0,
    ) -> dict[str, Any]:
        elapsed_sec = round(time.perf_counter() - t_start, 3)
        eff_lane = lane_override or lane
        eff_pool_key = (
            make_cslib_pool_key(tc_norm, effective_mrev, effective_crev)
            if (cslib_pool_hit and effective_crev)
            else make_pool_key(tc_norm, effective_mrev)
        )
        run_rec = {
            "repo": full_name,
            "project_root": pr_norm,
            "head_sha": eff_sha,
            "lean_toolchain": tc_norm,
            "mathlib_rev": effective_mrev,
            "cslib_rev": effective_crev,
            "lane": eff_lane,
            "status": status,
            "files_eligible": len(eligible_files),
            "files_cached_cone": cached_cnt,
            "files_verified": verified_cnt,
            "files_rejected": rejected_cnt,
            "files_failed": failed_cnt,
            "pool_key": eff_pool_key,
            "pool_hit": pool_hit,
            "cslib_pool_hit": cslib_pool_hit,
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
        return {
            "ok": status in ("t0_verified", "t0_cached"),
            **run_rec,
            "header_snapshot_hits": int(header_snapshot_hits),
            "header_snapshot_misses": int(header_snapshot_misses),
            "dep_cache_hits": int(dep_cache_hits),
            "dep_cache_harvested": int(dep_cache_harvested),
        }

    # Gate 1: Refuse lakefile shell-exec alerts before ever touching Lean/Lake
    if proj_meta.get("lakefile_alert"):
        return _finish("t0_rejected", rejected_cnt=len(eligible_files), error_summary="lakefile_alert blocked T0 execution")

    if not eligible_files:
        return _finish("t0_cached", cached_cnt=0, error_summary="no t0_eligible files in project")

    # Gate 2: Content-addressed cone cache short-circuit (local + optional remote preverified set)!
    already_verified = get_verified_cone_hashes(t0_db_path, (f["cone_sha256"] for f in eligible_files))
    if preverified_cone_hashes:
        already_verified |= {str(h) for h in preverified_cone_hashes if h}
    uncached_eligible = [f for f in eligible_files if f["cone_sha256"] not in already_verified]
    cached_cnt = len(eligible_files) - len(uncached_eligible)
    if not uncached_eligible:
        return _finish("t0_cached", cached_cnt=cached_cnt)

    # Gate 3: Sandbox and pinned toolchain checks (fail-closed)
    binary = find_turbo_lean_binary()
    tl_ver = _turbo_lean_version(binary) if binary else ""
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
    if not any(a in installed_tcs for a in _toolchain_nightly_aliases(tc_norm)):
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

    tl_compat = bool(binary) and is_turbo_lean_compatible_toolchain(tc_norm)
    eff_state_dir = state_dir or resolve_t0_state_dir()
    seed_hex, cached_pub = ensure_signing_key(eff_state_dir)
    mode = "untrusted" if bwrap_ok else "trusted"
    sandbox_backend = "bwrap" if bwrap_ok else "trusted_host"

    # Ensure lean-toolchain exists inside nested project dir when inherited from an ancestor directory
    inherited_tc_created = False
    proj_tc_file = proj_dir / "lean-toolchain"
    if not proj_tc_file.is_file():
        proj_tc_file.write_text(f"{tc_norm}\n", encoding="utf-8")
        inherited_tc_created = True

    pool_hit = False
    cslib_pool_hit = False

    def _run_lane2_kernel_bwrap(
        *,
        lane2_name: str,
        prefetched_already: bool = False,
        fallback_reason: str = "",
    ) -> dict[str, Any]:
        nonlocal pool_hit, cslib_pool_hit, effective_mrev
        from .t0_pools import (
            dep_build_cache_enabled,
            find_or_restore_gcs_pool_for_toolchain,
            find_ready_cslib_pool_dir,
            find_ready_pool_dir,
            find_uncached_dep_imports,
            harvest_dep_build_cache,
            list_pool_header_snapshots,
            materialize_writable_package_builds,
            prefetch_manifest_packages,
            resolve_project_packages_dir,
            resolve_t0_dep_build_cache_dir,
            resolve_t0_pkg_cache_dir,
            seed_dep_build_cache,
            seed_workspace_from_cslib_pool,
            seed_workspace_from_pool,
            synthesize_mathlib_manifest,
        )

        # Fail-closed: delete any repo-committed build artifacts before building so forged
        # .oleans checked into Git can never masquerade as kernel-verified outputs.
        shutil.rmtree(proj_dir / ".lake" / "build", ignore_errors=True)
        shutil.rmtree(proj_dir / "build", ignore_errors=True)
        if not prefetched_already:
            shutil.rmtree(proj_dir / ".lake" / "packages", ignore_errors=True)
            eff_pkgs_dir = resolve_project_packages_dir(proj_dir, repo_root=root_p)
            if eff_pkgs_dir != (proj_dir / ".lake" / "packages").resolve():
                shutil.rmtree(eff_pkgs_dir, ignore_errors=True)

        # Seed Mathlib .olean base pool via ~33ms symlink overlay (proofwidgets cp -al writable)
        ready_dir: Path | None = None
        matched_rev: str | None = effective_mrev
        if (uses_mathlib or uses_cslib or is_self_mathlib) and pools_dir is not None:
            if effective_mrev and not is_self_mathlib:
                ready_dir = find_ready_pool_dir(t0_db_path, pools_dir, lean_toolchain=tc_norm, mathlib_rev=effective_mrev)
            if ready_dir is None and (not effective_mrev or is_self_mathlib) and (uses_mathlib or uses_cslib or is_self_mathlib):
                match = find_or_restore_gcs_pool_for_toolchain(
                    t0_db_path,
                    pools_dir,
                    lean_toolchain=tc_norm,
                    timeout_s=min(240.0, float(timeout_s)),
                )
                if match is not None:
                    ready_dir, matched_rev = match
                    if not is_self_mathlib:
                        effective_mrev = matched_rev
            if ready_dir is not None:
                seed_workspace_from_pool(
                    ready_dir,
                    proj_dir,
                    mode="symlink",
                    skip_mathlib_self=is_self_mathlib,
                    repo_root=root_p,
                )
                pool_hit = True
                if not is_self_mathlib and matched_rev and not (proj_dir / "lake-manifest.json").is_file():
                    synthesize_mathlib_manifest(ready_dir, proj_dir, mathlib_rev=matched_rev, repo_root=root_p)
            elif uses_mathlib and not is_self_mathlib and fetch_mathlib_cache and not require_sandbox:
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

        # Overlay pre-warmed CSLib .olean pool atop Mathlib so downstream cslib repos verify in seconds
        if uses_cslib and pools_dir is not None:
            cslib_dir = find_ready_cslib_pool_dir(
                t0_db_path,
                pools_dir,
                lean_toolchain=tc_norm,
                cslib_rev=effective_crev,
                mathlib_rev=effective_mrev,
            )
            if cslib_dir is not None:
                seed_workspace_from_cslib_pool(cslib_dir, proj_dir, mode="symlink", repo_root=root_p)
                cslib_pool_hit = True
                pool_hit = True

        # Safely pre-fetch any non-Mathlib pinned git deps (zero-copy read-only source symlinks with
        # writable `.git/config` + `.lake` for Lane 2 bwrap). In monorepos where Lane 2 mounts
        # `repo_root` writable, keep sibling `../` path deps in place (cleaning their `.lake/build`
        # fail-closed) so nested relative path deps inside sibling packages remain intact.
        bwrap_writable_root: Path | None = root_p if (root_p != proj_dir and proj_dir.is_relative_to(root_p)) else None
        prefetch_manifest_packages(
            proj_dir,
            root_p,
            pkg_cache_dir=resolve_t0_pkg_cache_dir(pools_dir),
            link_mode="symlink_src" if bwrap_ok else "hardlink",
            timeout_s=max(480.0, float(timeout_s)),
            keep_parent_paths_in_place=(bwrap_writable_root is not None),
        )

        # Overlay self-built local NVMe/GCS `.lake/build` artifacts for pinned non-core git dependencies
        # (e.g. `TauCeti`, `PaperLib`, `cslib-frontier`, `OAI`) keyed by `(toolchain, mathlib_rev, pkg, rev)`.
        dep_descs: list[dict[str, Any]] = []
        dep_seed_stats: dict[str, int] = {"seeded_modules": 0}
        dep_harvested_cnt = 0
        if pools_dir is not None and dep_build_cache_enabled():
            skip_dep_pkgs = {"cslib"} if cslib_pool_hit else set()
            dep_descs, dep_seed_stats = seed_dep_build_cache(
                proj_dir,
                lean_toolchain=tc_norm,
                manifest_deps_hash=manifest_hash,
                dep_cache_dir=resolve_t0_dep_build_cache_dir(pools_dir),
                skip_pkg_names=skip_dep_pkgs,
                link_mode="symlink" if bwrap_ok else "copy",
                mathlib_rev=effective_mrev,
                repo_root=root_p,
            )
        t_build_start = time.perf_counter()

        # Collect target modules for uncached eligible files in bottom-up topological order
        # (`cone_depth` ascending) so leaf modules compile first in parallel and deeper chunks
        # reuse `.olean`s built by earlier chunks (also avoids Linux ARG_MAX / E2BIG on giant repos).
        ordered_uncached = sorted(
            uncached_eligible,
            key=lambda f: (int(f.get("cone_depth") or 0), str(f.get("module_name") or ""), str(f.get("path") or "")),
        )
        all_target_mods: list[str] = []
        seen_mods: set[str] = set()
        for f in ordered_uncached:
            mn = str(f.get("module_name") or "").strip()
            if mn and mn not in seen_mods:
                seen_mods.add(mn)
                all_target_mods.append(mn)

        # Filter out non-library helper scripts (e.g. `scripts.PrintAxioms`, `Check`) when `lakefile`
        # declared explicit `lib_roots` so one undeclared script never aborts the entire `lake build`.
        declared_roots = [
            str(r).strip().strip("«»").strip()
            for r in (proj_meta.get("lib_roots") or [])
            if str(r).strip()
        ]
        if declared_roots and all_target_mods:
            root_filtered = [
                mn
                for mn in all_target_mods
                if any(mn == r or mn.startswith(r + ".") for r in declared_roots)
            ]
            target_mods = root_filtered if root_filtered else all_target_mods
        else:
            target_mods = all_target_mods

        if build_chunk_size is not None:
            eff_chunk_size = max(1, int(build_chunk_size))
        else:
            try:
                eff_chunk_size = max(
                    1,
                    int(os.environ.get("GIGALEAN_T0_BUILD_CHUNK_SIZE", str(DEFAULT_LANE2_BUILD_CHUNK_SIZE))),
                )
            except ValueError:
                eff_chunk_size = DEFAULT_LANE2_BUILD_CHUNK_SIZE

        elan_home = _build_env().get("ELAN_HOME") or str(Path.home() / ".elan")
        remaining_s = max(30.0, float(timeout_s) - (time.perf_counter() - t_build_start))

        # Assemble pre-warmed Lean 4.35+ shared header snapshots (read-only pool + stdlib snapshots)
        active_snapshots: dict[str, Path] = {}
        snap_stats: dict[str, int] = {"hits": 0, "misses": 0}
        if use_header_snapshots and header_snapshots_enabled() and supports_header_snapshots(tc_norm, elan_home=elan_home):
            if ready_dir is not None:
                active_snapshots.update(
                    list_pool_header_snapshots(
                        ready_dir,
                        lean_toolchain=tc_norm,
                        mathlib_rev=matched_rev,
                        elan_home=elan_home,
                    )
                )
            active_snapshots.update(
                list_ready_header_snapshots(
                    stdlib_snapshots_dir(eff_state_dir, tc_norm),
                    lean_toolchain=tc_norm,
                    mathlib_rev=None,
                    elan_home=elan_home,
                )
            )
            if extra_header_snapshots:
                for hdr_k, sp_v in extra_header_snapshots.items():
                    if Path(sp_v).is_file():
                        active_snapshots[hdr_k] = Path(sp_v).resolve()

        def _is_offline_flag_unsupported(out_txt: str) -> bool:
            return (
                "unknown long option '--offline'" in out_txt
                or "unknown option '--offline'" in out_txt
                or "unrecognized option '--offline'" in out_txt
                or "unknown flag '--offline'" in out_txt
                or ("'--offline'" in out_txt and "unknown" in out_txt.lower())
            )

        def _is_unknown_target_err(out_txt: str) -> bool:
            low = out_txt.lower()
            return "unknown target" in low or "unknown module" in low or "unknown package" in low

        def _extract_unknown_targets(out_txt: str) -> set[str]:
            return {m.group(1).strip() for m in _UNKNOWN_TARGET_RE.finditer(out_txt or "") if m.group(1).strip()}

        def _needs_reconfigure_err(out_txt: str) -> bool:
            low = (out_txt or "").lower()
            return "compiled configuration is invalid" in low and "-r" in low

        def _is_rofs_or_pkg_write_error(out_txt: str) -> bool:
            low = (out_txt or "").lower()
            if "read-only file system" in low or "error code: 30" in low or "erofs" in low:
                return True
            if ("permission denied" in low or "operation not permitted" in low) and (
                ".lake/packages/" in low or "/pkg-cache/" in low or "/pools/" in low
            ):
                return True
            return False

        def _recover_rofs_for_retry(out_txt: str, *, retries_used: int, max_retries: int = 5) -> bool:
            """Materialize read-only symlinked pool/pkg-cache packages writable when Lake hits EROFS."""
            if retries_used >= max_retries or not _is_rofs_or_pkg_write_error(out_txt):
                return False
            mat_pkgs = materialize_writable_package_builds(proj_dir, repo_root=root_p, err_text=out_txt)
            if mat_pkgs:
                return True
            if dep_descs and dep_seed_stats.get("seeded_modules", 0) > 0:
                for desc in dep_descs:
                    shutil.rmtree(Path(desc["lake_dir"]) / "build", ignore_errors=True)
                dep_seed_stats["seeded_modules"] = 0
                return True
            return False

        all_proj_mod_names = {str(f.get("module_name") or "").strip() for f in proj_files if f.get("module_name")}
        verified_cached_mods = {
            str(f.get("module_name") or "").strip()
            for f in eligible_files
            if f["cone_sha256"] in already_verified and f.get("module_name")
        }

        # Zero-trust incremental dependency pre-build: when the root project uses a purely
        # declarative `lakefile.toml` (no executable `lakefile.lean`), pre-build any uncached
        # pinned git dependency modules imported by this project BEFORE compiling a single line
        # of untrusted root `.lean` code, and atomically harvest the resulting kernel-compiled
        # `.olean`/`.trace` artifacts into the local NVMe dep build cache.
        is_declarative_toml = (proj_dir / "lakefile.toml").is_file() and not (proj_dir / "lakefile.lean").is_file()
        if dep_descs and is_declarative_toml and not (stop_event is not None and stop_event.is_set()):
            ext_imports_seen: set[str] = set()
            for f in uncached_eligible:
                f_imps = f.get("imports")
                if f_imps:
                    for im in f_imps:
                        im_s = str(im or "").strip()
                        if im_s:
                            ext_imports_seen.add(im_s)
                else:
                    rel_f = _project_rel_path(str(f.get("path") or ""), pr_norm)
                    if rel_f:
                        for im_s in _extract_imports_from_lean_file(proj_dir / rel_f):
                            ext_imports_seen.add(im_s)
            missing_dep_mods = find_uncached_dep_imports(
                dep_descs,
                ext_imports_seen,
                local_modules=all_proj_mod_names,
            )
            if missing_dep_mods:
                pre_timeout = min(max(60.0, float(timeout_s) * 0.72), 600.0)
                pre_targets = missing_dep_mods[:256]
                try:
                    pre_proc = _run_offline_bwrap_command(
                        ["lake", "build", "--offline", *pre_targets],
                        proj_dir=proj_dir,
                        bwrap_ok=bwrap_ok,
                        elan_home=elan_home,
                        lean_num_threads=lean_num_threads,
                        timeout_s=pre_timeout,
                        toolchain=tc_norm,
                        header_snapshots=active_snapshots or None,
                        snapshot_stats_out=snap_stats if active_snapshots else None,
                        writable_root=bwrap_writable_root,
                    )
                    pre_out = (pre_proc.stderr or "") + "\n" + (pre_proc.stdout or "")
                    if pre_proc.returncode != 0 and _is_offline_flag_unsupported(pre_out):
                        rem_pre = max(30.0, pre_timeout - (time.perf_counter() - t_build_start))
                        _run_offline_bwrap_command(
                            ["lake", "build", *pre_targets],
                            proj_dir=proj_dir,
                            bwrap_ok=bwrap_ok,
                            elan_home=elan_home,
                            lean_num_threads=lean_num_threads,
                            timeout_s=rem_pre,
                            toolchain=tc_norm,
                            header_snapshots=active_snapshots or None,
                            snapshot_stats_out=snap_stats if active_snapshots else None,
                            writable_root=bwrap_writable_root,
                        )
                except subprocess.TimeoutExpired:
                    pass
                # Harvest every complete `.olean` + `.trace` compiled during zero-trust pre-build.
                dep_h_stats = harvest_dep_build_cache(dep_descs)
                dep_harvested_cnt += int(dep_h_stats.get("harvested_modules") or 0)
                # Never let shared dep pre-build warming starve the project's own build budget:
                # guarantee at least min(timeout_s, 300s) for verifying the project's own targets.
                remaining_s = max(
                    min(float(timeout_s), 300.0),
                    float(timeout_s) - (time.perf_counter() - t_build_start),
                )

        def _filter_unknown_targets(current_mods: list[str], out_txt: str) -> list[str]:
            bad_targets = _extract_unknown_targets(out_txt)
            if not bad_targets:
                return []
            next_mods = [m for m in current_mods if m not in bad_targets]
            # If an unknown target belongs to an undeclared top-level namespace (e.g. `Tests.A`),
            # prune that entire undeclared prefix in one round when other library modules remain.
            declared_set = set(declared_roots)
            bad_prefixes = {
                b.split(".", 1)[0]
                for b in bad_targets
                if "." in b and b.split(".", 1)[0] not in declared_set
            }
            if bad_prefixes:
                pruned = [
                    m
                    for m in next_mods
                    if not any(m == bp or m.startswith(bp + ".") for bp in bad_prefixes)
                ]
                if pruned and not any(
                    _locate_built_olean(proj_dir, m) is not None
                    for m in next_mods
                    if any(m == bp or m.startswith(bp + ".") for bp in bad_prefixes)
                ):
                    next_mods = pruned
            return next_mods

        def _audit_and_sign_batch(
            batch_files: list[tuple[dict[str, Any], str, Path]],
            *,
            audited_clean_mods: set[str],
            extra_proj_mod_names: set[str] | None = None,
            extra_verified_cached_mods: set[str] | None = None,
            mod_audit_args: dict[str, str] | None = None,
            extra_lean_paths: list[str] | None = None,
        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int, str, str, bool]:
            """Kernel-audit, Ed25519-sign, and validate a batch of newly built `.olean` files.

            Returns `(all_rows, verified_rows, verified_cnt, rejected_cnt, receipt_blake3, err_summary, sig_fatal)`.
            """
            audit_script = proj_dir / f"_gigalean_t0_audit_{os.getpid()}_{threading.get_ident()}.lean"
            mod_parent_dir: dict[str, str] = {}
            for fm, mn, _ in batch_files:
                if mn not in mod_parent_dir:
                    mod_parent_dir[mn] = str(Path(str(fm.get("path") or mn)).parent)
            b_mod_names = _interleave_by_parent_dir(
                list(dict.fromkeys(mn for _, mn, _ in batch_files)),
                lambda mn: mod_parent_dir.get(mn, ""),
            )
            eff_mod_audit_args = mod_audit_args or {}
            b_audit_results: dict[str, dict[str, Any]] = {}
            b_audit_err = ""
            eff_all_proj_mods = all_proj_mod_names | extra_proj_mod_names if extra_proj_mod_names else all_proj_mod_names
            eff_verified_cached = (
                verified_cached_mods | extra_verified_cached_mods
                if extra_verified_cached_mods
                else verified_cached_mods
            )
            default_lp = str(proj_dir / ".lake" / "build" / "lib" / "lean")
            merged_audit_lps = list(dict.fromkeys([*(extra_lean_paths or []), default_lp]))
            audit_lean_path_env = {"LEAN_PATH": os.pathsep.join(merged_audit_lps)}
            try:
                audit_script.write_text(_render_kernel_audit_script(tc_norm), encoding="utf-8")
                audit_batch_sz = max(1, DEFAULT_LANE2_AUDIT_CHUNK_SIZE)
                pending_batches: list[tuple[list[str], int]] = [
                    (b_mod_names[a_off : a_off + audit_batch_sz], 0)
                    for a_off in range(0, len(b_mod_names), audit_batch_sz)
                ]
                audit_budget_s = max(
                    180.0,
                    min(600.0, float(timeout_s) - (time.perf_counter() - t_build_start) + 180.0),
                )
                audit_deadline = time.perf_counter() + audit_budget_s
                max_subprocs = max(32, len(b_mod_names) * 2 + 8)
                subproc_runs = 0

                # Parallelize the initial wave of independent kernel-audit batches across multiple
                # subprocesses so large chunks (1024-4096 modules) audit in seconds instead of stalling
                # a 64-128 vCPU machine on 1 core. Any conflicting batch falls back to serial binary split.
                eff_audit_par = min(
                    32,
                    max(1, (int(lean_num_threads) if lean_num_threads else int(os.cpu_count() or 4)) // 3),
                )
                if len(pending_batches) > 1 and eff_audit_par > 1:
                    init_wave = list(pending_batches)
                    pending_batches.clear()
                    rem_budget_s = max(30.0, audit_deadline - time.perf_counter())
                    init_timeout = max(120.0, min(240.0, rem_budget_s))

                    def _run_one_audit(a_batch: list[str]) -> tuple[list[str], dict[str, dict[str, Any]], str, bool, str, int]:
                        try:
                            cli_args = [eff_mod_audit_args.get(m, m) for m in a_batch]
                            ap = _run_offline_bwrap_command(
                                ["lake", "env", "lean", "--run", audit_script.name, *cli_args],
                                proj_dir=proj_dir,
                                bwrap_ok=bwrap_ok,
                                elan_home=elan_home,
                                lean_num_threads=min(4, int(lean_num_threads)) if lean_num_threads else 4,
                                timeout_s=init_timeout,
                                toolchain=tc_norm,
                                extra_env=audit_lean_path_env,
                                writable_root=bwrap_writable_root,
                            )
                            parsed = _parse_kernel_audit_output(ap.stdout)
                            c_mod, n_split, s_err = _parse_kernel_audit_signals(ap.stdout)
                            if not parsed and not s_err:
                                s_err = (ap.stderr.strip() or ap.stdout.strip() or "kernel audit returned no output")[:500]
                            return a_batch, parsed, c_mod, n_split, s_err, ap.returncode
                        except subprocess.TimeoutExpired as exc:
                            p_out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                            return a_batch, _parse_kernel_audit_output(p_out), "", False, "lane2 kernel axiom audit timed out", -1

                    with ThreadPoolExecutor(max_workers=min(eff_audit_par, len(init_wave))) as a_pool:
                        for a_batch, parsed, c_mod, n_split, s_err, rc in a_pool.map(
                            lambda item: _run_one_audit(item[0]), init_wave
                        ):
                            subproc_runs += 1
                            if parsed:
                                b_audit_results.update(parsed)
                            if n_split and len(a_batch) > 1:
                                rem_mods = [m for m in a_batch if m not in b_audit_results]
                                if len(rem_mods) == 1:
                                    pending_batches.append((rem_mods, 0))
                                elif len(rem_mods) > 1:
                                    if c_mod and c_mod in rem_mods:
                                        pending_batches.append(([c_mod], 1))
                                        pending_batches.append(([m for m in rem_mods if m != c_mod], 1))
                                    else:
                                        mid = len(rem_mods) // 2
                                        pending_batches.append((rem_mods[:mid], 0))
                                        pending_batches.append((rem_mods[mid:], 0))
                                if s_err and not b_audit_err:
                                    b_audit_err = s_err[:500]
                            elif not parsed and rc != 0 and len(a_batch) > 1:
                                mid = len(a_batch) // 2
                                pending_batches.append((a_batch[:mid], 0))
                                pending_batches.append((a_batch[mid:], 0))
                                if s_err and not b_audit_err:
                                    b_audit_err = s_err[:500]
                            elif not parsed and s_err and not b_audit_err:
                                b_audit_err = s_err[:500]

                while pending_batches:
                    if subproc_runs >= max_subprocs:
                        if not b_audit_err:
                            b_audit_err = "lane2 kernel axiom audit exceeded split subprocess budget"
                        break
                    rem_budget_s = audit_deadline - time.perf_counter()
                    if rem_budget_s <= 5.0:
                        if not b_audit_err:
                            b_audit_err = "lane2 kernel axiom audit timed out"
                        break
                    a_batch, evictions = pending_batches.pop(0)
                    a_batch = [m for m in a_batch if m not in b_audit_results]
                    if not a_batch:
                        continue
                    subproc_runs += 1
                    # Never starve the axiom audit after a long build: guarantee at least 120s per batch.
                    audit_timeout = max(120.0, min(240.0, rem_budget_s))
                    try:
                        cli_args = [eff_mod_audit_args.get(m, m) for m in a_batch]
                        audit_proc = _run_offline_bwrap_command(
                            ["lake", "env", "lean", "--run", audit_script.name, *cli_args],
                            proj_dir=proj_dir,
                            bwrap_ok=bwrap_ok,
                            elan_home=elan_home,
                            lean_num_threads=lean_num_threads,
                            timeout_s=audit_timeout,
                            toolchain=tc_norm,
                            extra_env=audit_lean_path_env,
                            writable_root=bwrap_writable_root,
                        )
                        batch_parsed = _parse_kernel_audit_output(audit_proc.stdout)
                        conflict_mod, needs_split, split_err = _parse_kernel_audit_signals(audit_proc.stdout)
                        if batch_parsed:
                            b_audit_results.update(batch_parsed)
                        if needs_split and len(a_batch) > 1:
                            rem_mods = [m for m in a_batch if m not in b_audit_results]
                            if len(rem_mods) == 1:
                                pending_batches.insert(0, (rem_mods, evictions))
                            elif len(rem_mods) > 1:
                                if conflict_mod and conflict_mod in rem_mods and evictions < 4:
                                    rest = [m for m in rem_mods if m != conflict_mod]
                                    pending_batches.insert(0, (rest, evictions + 1))
                                    pending_batches.insert(0, ([conflict_mod], evictions + 1))
                                else:
                                    mid = len(rem_mods) // 2
                                    pending_batches.insert(0, (rem_mods[mid:], evictions))
                                    pending_batches.insert(0, (rem_mods[:mid], evictions))
                            if split_err and not b_audit_err:
                                b_audit_err = split_err[:500]
                        elif not batch_parsed:
                            if audit_proc.returncode != 0 and len(a_batch) > 1:
                                mid = len(a_batch) // 2
                                pending_batches.insert(0, (a_batch[mid:], evictions))
                                pending_batches.insert(0, (a_batch[:mid], evictions))
                            if not b_audit_err:
                                b_audit_err = (
                                    split_err
                                    or audit_proc.stderr.strip()
                                    or audit_proc.stdout.strip()
                                    or "kernel audit returned no output"
                                )[:500]
                    except subprocess.TimeoutExpired as exc:
                        partial_out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                        partial_parsed = _parse_kernel_audit_output(partial_out)
                        if partial_parsed:
                            b_audit_results.update(partial_parsed)
                        if not b_audit_err:
                            b_audit_err = "lane2 kernel axiom audit timed out"
                        break
            finally:
                try:
                    if audit_script.is_file():
                        audit_script.unlink()
                except OSError:
                    pass

            b_mod_clean: dict[str, bool] = {}
            b_mod_reasons: dict[str, str] = {}
            for _, mn, _ in batch_files:
                ares = b_audit_results.get(mn)
                if not ares:
                    b_mod_clean[mn] = False
                    b_mod_reasons[mn] = b_audit_err or f"missing kernel audit entry for {mn}"
                    continue
                if not ares.get("ok"):
                    b_mod_clean[mn] = False
                    b_mod_reasons[mn] = f"kernel audit error: {ares.get('error', 'unknown')}"
                    continue
                unsafes = list(ares.get("unsafe") or [])
                extra_ax = sorted(set(ares.get("axioms") or []) - STANDARD_LEAN_AXIOMS)
                if unsafes:
                    b_mod_clean[mn] = False
                    b_mod_reasons[mn] = f"unsafe declarations detected: {', '.join(unsafes[:8])}"
                elif extra_ax:
                    b_mod_clean[mn] = False
                    b_mod_reasons[mn] = f"non-standard axioms detected: {', '.join(extra_ax[:8])}"
                else:
                    b_mod_clean[mn] = True

            # Defense-in-depth: propagate rejection across local project imports (closes 0-decl aggregator files)
            changed = True
            while changed:
                changed = False
                for _, mn, _ in batch_files:
                    if not b_mod_clean.get(mn):
                        continue
                    imps = (b_audit_results.get(mn) or {}).get("imports") or []
                    for imp in imps:
                        if (
                            imp in eff_all_proj_mods
                            and imp not in eff_verified_cached
                            and imp not in audited_clean_mods
                            and not b_mod_clean.get(imp)
                        ):
                            b_mod_clean[mn] = False
                            b_mod_reasons[mn] = f"imports unverified local module '{imp}'"
                            changed = True
                            break

            for mn, is_ok in b_mod_clean.items():
                if is_ok:
                    audited_clean_mods.add(mn)

            b_now_iso = utcnow_iso()
            b_elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
            pfi: dict[str, str] = {}
            union_axioms: set[str] = set()
            clean_entries: list[tuple[dict[str, Any], str, str, list[str]]] = []
            for f, mn, olean_p in batch_files:
                if b_mod_clean.get(mn):
                    rel_in_proj = _project_rel_path(f["path"], pr_norm)
                    ohash = f"sha256:{_sha256_file(olean_p)}"
                    pfi[rel_in_proj] = ohash
                    f_axioms = list((b_audit_results.get(mn) or {}).get("axioms") or [])
                    union_axioms.update(f_axioms)
                    clean_entries.append((f, rel_in_proj, ohash, sorted(set(f_axioms)) or sorted(STANDARD_LEAN_AXIOMS)))

            b_all_rows: list[dict[str, Any]] = []
            b_verified_rows: list[dict[str, Any]] = []
            b_ver_cnt = 0
            b_rej_cnt = 0
            b_rcpt_b3 = ""
            b_pubkey = cached_pub or ""

            if clean_entries:
                sorted_union_ax = sorted(union_axioms) if union_axioms else sorted(STANDARD_LEAN_AXIOMS)
                raw_receipt = {
                    "schema_version": "gigalean-t0-kernel-v1",
                    "mode": mode,
                    "lane": lane2_name,
                    "kernel_engine": "lean4-kernel-bwrap",
                    "sandbox_backend": sandbox_backend,
                    "lean_toolchain": tc_norm,
                    "mathlib_rev": effective_mrev,
                    "repo": full_name,
                    "project_root": pr_norm,
                    "head_sha": eff_sha,
                    "files_audited": len(clean_entries),
                    "forbidden_constructs_found": 0,
                    "allowed_axioms": sorted_union_ax,
                    "per_file_interfaces": pfi,
                    "verified_at_utc": b_now_iso,
                }
                signed_receipt = sign_gigalean_receipt(raw_receipt, seed_hex)
                b_pubkey = str(signed_receipt.get("ed25519_pubkey") or "")
                b_rcpt_b3 = str(signed_receipt.get("receipt_blake3") or "")
                _cache_pubkey(eff_state_dir, b_pubkey)

                sig_ok, sig_err = verify_receipt_signature_cli(signed_receipt, expected_pubkey=b_pubkey)
                if not sig_ok:
                    return [], [], 0, len(batch_files), b_rcpt_b3, f"offline Ed25519 receipt verification failed: {sig_err}", True

                for f, rel_in_proj, ohash, f_axioms in clean_entries:
                    valid, val_errs = validate_receipt_soundness(
                        signed_receipt,
                        allowed_axioms=f_axioms,
                        expected_file_rel=rel_in_proj,
                        verify_signature=False,
                    )
                    if valid:
                        b_ver_cnt += 1
                        row_v = {
                            "cone_sha256": f["cone_sha256"],
                            "source_sha256": f["source_sha256"],
                            "lean_toolchain": tc_norm,
                            "mathlib_rev": effective_mrev,
                            "manifest_deps_hash": manifest_hash,
                            "status": "t0_verified",
                            "interface_hash": ohash,
                            "kernel_engine": "lean4-kernel-bwrap",
                            "allowed_axioms": f_axioms,
                            "forbidden_constructs": 0,
                            "receipt_blake3": b_rcpt_b3,
                            "ed25519_pubkey": b_pubkey,
                            "ed25519_signature": str(signed_receipt.get("ed25519_signature") or ""),
                            "receipt_verified": True,
                            "receipt": signed_receipt,
                            "turbo_lean_version": tl_ver,
                            "sandbox_backend": sandbox_backend,
                            "lane": lane2_name,
                            "source_repo": full_name,
                            "source_path": f["path"],
                            "source_head_sha": eff_sha,
                            "elapsed_ms": b_elapsed_ms,
                            "error_summary": "",
                            "verified_at_utc": b_now_iso,
                        }
                        b_all_rows.append(row_v)
                        b_verified_rows.append(row_v)
                    else:
                        b_rej_cnt += 1
                        b_all_rows.append(
                            {
                                "cone_sha256": f["cone_sha256"],
                                "source_sha256": f["source_sha256"],
                                "lean_toolchain": tc_norm,
                                "mathlib_rev": effective_mrev,
                                "manifest_deps_hash": manifest_hash,
                                "status": "t0_rejected",
                                "kernel_engine": "lean4-kernel-bwrap",
                                "receipt_blake3": b_rcpt_b3,
                                "ed25519_pubkey": b_pubkey,
                                "turbo_lean_version": tl_ver,
                                "sandbox_backend": sandbox_backend,
                                "lane": lane2_name,
                                "source_repo": full_name,
                                "source_path": f["path"],
                                "source_head_sha": eff_sha,
                                "elapsed_ms": b_elapsed_ms,
                                "error_summary": "; ".join(val_errs)[:600],
                                "verified_at_utc": b_now_iso,
                            }
                        )

            for f, mn, _ in batch_files:
                if not b_mod_clean.get(mn):
                    b_rej_cnt += 1
                    b_all_rows.append(
                        {
                            "cone_sha256": f["cone_sha256"],
                            "source_sha256": f["source_sha256"],
                            "lean_toolchain": tc_norm,
                            "mathlib_rev": effective_mrev,
                            "manifest_deps_hash": manifest_hash,
                            "status": "t0_rejected",
                            "kernel_engine": "lean4-kernel-bwrap",
                            "turbo_lean_version": tl_ver,
                            "sandbox_backend": sandbox_backend,
                            "lane": lane2_name,
                            "source_repo": full_name,
                            "source_path": f["path"],
                            "source_head_sha": eff_sha,
                            "elapsed_ms": b_elapsed_ms,
                            "error_summary": b_mod_reasons.get(mn, "kernel axiom audit rejected")[:600],
                            "verified_at_utc": b_now_iso,
                        }
                    )

            err_out = ""
            if b_ver_cnt == 0:
                err_out = next((r["error_summary"] for r in b_all_rows if r.get("error_summary")), b_audit_err)
            return b_all_rows, b_verified_rows, b_ver_cnt, b_rej_cnt, b_rcpt_b3, err_out, False

        # Execute offline `lake build --offline <mods>` inside strict bwrap --unshare-all.
        # For large/giant projects (> eff_chunk_size targets), run topological bottom-up batches
        # with reserved audit time (and optional streaming per-chunk audit/sign/push so giant
        # multi-hour repos persist verified cones every chunk without losing progress on preemption).
        build_timed_out = False
        build_proc: subprocess.CompletedProcess[str] | None = None
        eff_mod_shards = max(1, int(module_shard_count))
        wave_fanout_active = (
            eff_mod_shards > 1
            and module_shard_index is not None
            and 0 <= int(module_shard_index) < eff_mod_shards
        )
        chunked_mode = wave_fanout_active or (len(target_mods) > eff_chunk_size)
        streaming_enabled = chunked_mode and (on_chunk_receipts is not None)
        chunked_partial = False
        attempted_mods: set[str] = set()
        stream_processed_mods: set[str] = set()
        stream_processed_paths: set[str] = set()
        stream_audited_clean: set[str] = set()
        stream_pending_files: list[tuple[dict[str, Any], str, Path]] = []
        stream_pending_mods: set[str] = set()
        stream_verified_cnt = 0
        stream_rejected_cnt = 0
        stream_last_rcpt = ""
        stream_last_err = ""
        stream_sig_fatal: tuple[str, str] | None = None
        stream_any_built = False

        if not chunked_mode:
            attempted_mods.update(target_mods)
            build_cmd = ["lake", "build", "--offline", *target_mods] if target_mods else ["lake", "build", "--offline"]
            eff_build_cmd = list(build_cmd)
            try:
                build_proc = _run_offline_bwrap_command(
                    eff_build_cmd,
                    proj_dir=proj_dir,
                    bwrap_ok=bwrap_ok,
                    elan_home=elan_home,
                    lean_num_threads=lean_num_threads,
                    timeout_s=remaining_s,
                    toolchain=tc_norm,
                    header_snapshots=active_snapshots or None,
                    snapshot_stats_out=snap_stats if active_snapshots else None,
                    writable_root=bwrap_writable_root,
                )
                combined_out = (build_proc.stderr or "") + "\n" + (build_proc.stdout or "")
                # Older Lean 4.19..4.22 Lake does not support `--offline` ("unknown long option '--offline'");
                # retry without it (still strictly inside networkless `bwrap --unshare-all`!).
                if build_proc.returncode != 0 and _is_offline_flag_unsupported(combined_out):
                    eff_build_cmd = ["lake", "build", *target_mods] if target_mods else ["lake", "build"]
                    remaining_s = max(20.0, float(timeout_s) - (time.perf_counter() - t_build_start))
                    build_proc = _run_offline_bwrap_command(
                        eff_build_cmd,
                        proj_dir=proj_dir,
                        bwrap_ok=bwrap_ok,
                        elan_home=elan_home,
                        lean_num_threads=lean_num_threads,
                        timeout_s=remaining_s,
                        toolchain=tc_norm,
                        header_snapshots=active_snapshots or None,
                        snapshot_stats_out=snap_stats if active_snapshots else None,
                        writable_root=bwrap_writable_root,
                    )
                    combined_out = (build_proc.stderr or "") + "\n" + (build_proc.stdout or "")
                elif build_proc.returncode != 0 and _needs_reconfigure_err(combined_out):
                    eff_build_cmd = ["lake", "build", "-R", *eff_build_cmd[2:]]
                    remaining_s = max(20.0, float(timeout_s) - (time.perf_counter() - t_build_start))
                    build_proc = _run_offline_bwrap_command(
                        eff_build_cmd,
                        proj_dir=proj_dir,
                        bwrap_ok=bwrap_ok,
                        elan_home=elan_home,
                        lean_num_threads=lean_num_threads,
                        timeout_s=remaining_s,
                        toolchain=tc_norm,
                        header_snapshots=active_snapshots or None,
                        snapshot_stats_out=snap_stats if active_snapshots else None,
                        writable_root=bwrap_writable_root,
                    )
                    combined_out = (build_proc.stderr or "") + "\n" + (build_proc.stdout or "")
                elif build_proc.returncode != 0 and target_mods and _is_unknown_target_err(combined_out):
                    # Strip any unknown non-library targets (pruning undeclared top-level prefixes
                    # up to 12 rounds since `lake build` stops at the first unknown target) or fall
                    # back cleanly to default targets.
                    if not any(_locate_built_olean(proj_dir, m) is not None for m in target_mods):
                        kept_mods = list(target_mods)
                        offline_args = ["--offline"] if "--offline" in eff_build_cmd else []
                        for _strip_round in range(12):
                            next_mods = _filter_unknown_targets(kept_mods, combined_out)
                            if not next_mods or len(next_mods) >= len(kept_mods):
                                kept_mods = []
                                break
                            kept_mods = next_mods
                            eff_build_cmd = ["lake", "build", *offline_args, *kept_mods]
                            remaining_s = max(20.0, float(timeout_s) - (time.perf_counter() - t_build_start))
                            build_proc = _run_offline_bwrap_command(
                                eff_build_cmd,
                                proj_dir=proj_dir,
                                bwrap_ok=bwrap_ok,
                                elan_home=elan_home,
                                lean_num_threads=lean_num_threads,
                                timeout_s=remaining_s,
                                toolchain=tc_norm,
                                header_snapshots=active_snapshots or None,
                                snapshot_stats_out=snap_stats if active_snapshots else None,
                                writable_root=bwrap_writable_root,
                            )
                            combined_out = (build_proc.stderr or "") + "\n" + (build_proc.stdout or "")
                            if build_proc.returncode == 0 or not _is_unknown_target_err(combined_out):
                                break
                        if (
                            build_proc.returncode != 0
                            and _is_unknown_target_err(combined_out)
                            and not any(_locate_built_olean(proj_dir, m) is not None for m in target_mods)
                        ):
                            eff_build_cmd = ["lake", "build", *offline_args]
                            remaining_s = max(20.0, float(timeout_s) - (time.perf_counter() - t_build_start))
                            build_proc = _run_offline_bwrap_command(
                                eff_build_cmd,
                                proj_dir=proj_dir,
                                bwrap_ok=bwrap_ok,
                                elan_home=elan_home,
                                lean_num_threads=lean_num_threads,
                                timeout_s=remaining_s,
                                toolchain=tc_norm,
                                header_snapshots=active_snapshots or None,
                                snapshot_stats_out=snap_stats if active_snapshots else None,
                                writable_root=bwrap_writable_root,
                            )
                            combined_out = (build_proc.stderr or "") + "\n" + (build_proc.stdout or "")

                # Fail-safe fallback: if a symlinked pool/pkg-cache package or seeded dep cache
                # hit EROFS (e.g. custom package-wide `leanOptions` forcing Lake to rebuild a stale
                # `.trace`/`.olean` inside `importGraph`/`batteries`, or a deep nested subpackage),
                # materialize the failing package(s) as independent writable copies and retry.
                rofs_retries = 0
                while build_proc.returncode != 0 and _recover_rofs_for_retry(
                    combined_out, retries_used=rofs_retries, max_retries=5
                ):
                    remaining_s = float(timeout_s) - (time.perf_counter() - t_build_start)
                    if remaining_s <= 20.0:
                        break
                    rofs_retries += 1
                    build_proc = _run_offline_bwrap_command(
                        eff_build_cmd,
                        proj_dir=proj_dir,
                        bwrap_ok=bwrap_ok,
                        elan_home=elan_home,
                        lean_num_threads=lean_num_threads,
                        timeout_s=remaining_s,
                        toolchain=tc_norm,
                        header_snapshots=active_snapshots or None,
                        snapshot_stats_out=snap_stats if active_snapshots else None,
                        writable_root=bwrap_writable_root,
                    )
                    combined_out = (build_proc.stderr or "") + "\n" + (build_proc.stdout or "")

                # Fail-safe fallback: if header snapshots were injected and the build failed with
                # zero .olean outputs (or a snapshot/incr-load error), retry once cleanly without snapshots.
                if (
                    active_snapshots
                    and snap_stats.get("hits", 0) > 0
                    and build_proc.returncode != 0
                    and (
                        "incr-load" in combined_out.lower()
                        or "snapshot" in combined_out.lower()
                        or not any(_locate_built_olean(proj_dir, m) is not None for m in target_mods)
                    )
                ):
                    remaining_s = max(20.0, float(timeout_s) - (time.perf_counter() - t_build_start))
                    snap_stats = {"hits": 0, "misses": 0}
                    build_proc = _run_offline_bwrap_command(
                        eff_build_cmd,
                        proj_dir=proj_dir,
                        bwrap_ok=bwrap_ok,
                        elan_home=elan_home,
                        lean_num_threads=lean_num_threads,
                        timeout_s=remaining_s,
                        toolchain=tc_norm,
                        header_snapshots=None,
                        writable_root=bwrap_writable_root,
                    )
            except subprocess.TimeoutExpired:
                build_timed_out = True
                build_proc = None
        else:
            audit_reserve_s = min(90.0, max(25.0, float(timeout_s) * 0.2))
            build_deadline = t_build_start + max(15.0, float(timeout_s) - audit_reserve_s)
            use_offline_flag = True
            use_snaps_chunk = bool(active_snapshots)
            consecutive_zero_progress = 0
            chunk_rofs_retries_total = 0
            max_zero_progress = 8 if len(target_mods) > 1000 else 3

            uncached_by_mod: dict[str, list[dict[str, Any]]] = {}
            local_imports_map: dict[str, list[str]] = {}
            if streaming_enabled:
                for f in uncached_eligible:
                    mn = str(f.get("module_name") or "").strip()
                    if mn:
                        uncached_by_mod.setdefault(mn, []).append(f)
                        local_imports_map[mn] = [
                            str(im).strip()
                            for im in (f.get("imports") or [])
                            if str(im).strip() in all_proj_mod_names
                        ]

            def _harvest_chunk_built(seed_mods: list[str]) -> None:
                nonlocal stream_any_built
                if not streaming_enabled or not seed_mods:
                    return
                # Walk local import closure of `seed_mods` (O(chunk_size) stat calls, never O(300K))
                visited: set[str] = set()
                stack = list(seed_mods)
                ordered_cands: list[str] = []
                while stack:
                    m = stack.pop()
                    if m in visited or m in stream_processed_mods or m in stream_pending_mods:
                        continue
                    visited.add(m)
                    ordered_cands.append(m)
                    for imp in local_imports_map.get(m, ()):
                        if imp not in visited and imp in uncached_by_mod:
                            stack.append(imp)
                for m in ordered_cands:
                    files_m = uncached_by_mod.get(m)
                    if not files_m:
                        continue
                    ol = _locate_built_olean(proj_dir, m)
                    if ol is not None:
                        stream_pending_mods.add(m)
                        stream_any_built = True
                        for fm in files_m:
                            stream_pending_files.append((fm, m, ol))

            flush_pool = ThreadPoolExecutor(max_workers=1) if streaming_enabled else None
            pending_flush_fut: Future[None] | None = None

            def _wait_pending_flush() -> None:
                nonlocal pending_flush_fut
                if pending_flush_fut is not None:
                    fut = pending_flush_fut
                    pending_flush_fut = None
                    fut.result()

            def _flush_stream_pending(*, force: bool = False, wait: bool = False) -> None:
                nonlocal stream_verified_cnt, stream_rejected_cnt, stream_last_rcpt, stream_last_err, stream_sig_fatal
                nonlocal pending_flush_fut
                if not streaming_enabled:
                    return
                if not stream_pending_files:
                    if wait:
                        _wait_pending_flush()
                    return
                if not force and len(stream_pending_files) < eff_chunk_size:
                    if wait:
                        _wait_pending_flush()
                    return
                _wait_pending_flush()
                if stream_sig_fatal is not None:
                    return
                to_flush = list(stream_pending_files)
                stream_pending_files.clear()
                stream_processed_mods.update(stream_pending_mods)
                stream_pending_mods.clear()

                def _do_flush(batch_to_run: list[tuple[dict[str, Any], str, Path]]) -> None:
                    nonlocal stream_verified_cnt, stream_rejected_cnt, stream_last_rcpt, stream_last_err, stream_sig_fatal
                    b_all, b_ver, v_d, r_d, b_rcpt, b_err, sig_fatal = _audit_and_sign_batch(
                        batch_to_run,
                        audited_clean_mods=stream_audited_clean,
                    )
                    if sig_fatal:
                        stream_sig_fatal = (b_rcpt, b_err)
                        return
                    if persist and b_all:
                        init_t0_receipts_db(t0_db_path)
                        record_cone_receipts(t0_db_path, b_all)
                    stream_verified_cnt += v_d
                    stream_rejected_cnt += r_d
                    if b_rcpt:
                        stream_last_rcpt = b_rcpt
                    if b_err and not stream_last_err:
                        stream_last_err = b_err
                    if b_ver and on_chunk_receipts is not None:
                        try:
                            on_chunk_receipts(b_ver)
                        except Exception:
                            pass

                if flush_pool is not None and not wait:
                    pending_flush_fut = flush_pool.submit(_do_flush, to_flush)
                else:
                    _do_flush(to_flush)

            def _run_build_chunks(
                mod_seq: list[str],
                *,
                sync_flush_at_end: bool = False,
            ) -> bool:
                """Build `mod_seq` in `eff_chunk_size` batches with overlapped streaming audit.

                Returns True if completed without fatal stop/timeout, False if interrupted.
                """
                nonlocal build_proc, build_timed_out, chunked_partial, use_offline_flag, use_snaps_chunk
                nonlocal consecutive_zero_progress, chunk_rofs_retries_total, snap_stats
                for chunk_off in range(0, len(mod_seq), eff_chunk_size):
                    if stop_event is not None and stop_event.is_set():
                        chunked_partial = True
                        return False
                    if stream_sig_fatal is not None:
                        return False
                    rem_build = build_deadline - time.perf_counter()
                    if rem_build <= 5.0:
                        build_timed_out = True
                        chunked_partial = True
                        return False
                    raw_chunk = mod_seq[chunk_off : chunk_off + eff_chunk_size]
                    pending_chunk = [m for m in raw_chunk if _locate_built_olean(proj_dir, m) is None]
                    if not pending_chunk:
                        if streaming_enabled:
                            _harvest_chunk_built(raw_chunk)
                            _flush_stream_pending(force=False, wait=False)
                        continue
                    attempted_mods.update(pending_chunk)
                    chunk_cmd = ["lake", "build", *(["--offline"] if use_offline_flag else []), *pending_chunk]
                    try:
                        eff_chunk_cmd = list(chunk_cmd)
                        c_proc = _run_offline_bwrap_command(
                            eff_chunk_cmd,
                            proj_dir=proj_dir,
                            bwrap_ok=bwrap_ok,
                            elan_home=elan_home,
                            lean_num_threads=lean_num_threads,
                            timeout_s=max(10.0, rem_build),
                            toolchain=tc_norm,
                            header_snapshots=(active_snapshots if use_snaps_chunk else None),
                            snapshot_stats_out=(snap_stats if use_snaps_chunk else None),
                            writable_root=bwrap_writable_root,
                        )
                        build_proc = c_proc
                        c_out = (c_proc.stderr or "") + "\n" + (c_proc.stdout or "")
                        if c_proc.returncode != 0 and use_offline_flag and _is_offline_flag_unsupported(c_out):
                            use_offline_flag = False
                            eff_chunk_cmd = ["lake", "build", *pending_chunk]
                            rem_retry = max(10.0, build_deadline - time.perf_counter())
                            c_proc = _run_offline_bwrap_command(
                                eff_chunk_cmd,
                                proj_dir=proj_dir,
                                bwrap_ok=bwrap_ok,
                                elan_home=elan_home,
                                lean_num_threads=lean_num_threads,
                                timeout_s=rem_retry,
                                toolchain=tc_norm,
                                header_snapshots=(active_snapshots if use_snaps_chunk else None),
                                snapshot_stats_out=(snap_stats if use_snaps_chunk else None),
                                writable_root=bwrap_writable_root,
                            )
                            build_proc = c_proc
                            c_out = (c_proc.stderr or "") + "\n" + (c_proc.stdout or "")
                        elif c_proc.returncode != 0 and _needs_reconfigure_err(c_out):
                            eff_chunk_cmd = ["lake", "build", "-R", *(["--offline"] if use_offline_flag else []), *pending_chunk]
                            rem_retry = max(10.0, build_deadline - time.perf_counter())
                            c_proc = _run_offline_bwrap_command(
                                eff_chunk_cmd,
                                proj_dir=proj_dir,
                                bwrap_ok=bwrap_ok,
                                elan_home=elan_home,
                                lean_num_threads=lean_num_threads,
                                timeout_s=rem_retry,
                                toolchain=tc_norm,
                                header_snapshots=(active_snapshots if use_snaps_chunk else None),
                                snapshot_stats_out=(snap_stats if use_snaps_chunk else None),
                                writable_root=bwrap_writable_root,
                            )
                            build_proc = c_proc
                            c_out = (c_proc.stderr or "") + "\n" + (c_proc.stdout or "")
                        elif c_proc.returncode != 0 and _is_unknown_target_err(c_out):
                            if not any(_locate_built_olean(proj_dir, m) is not None for m in pending_chunk):
                                kept_chunk = list(pending_chunk)
                                for _strip_round in range(12):
                                    next_chunk = _filter_unknown_targets(kept_chunk, c_out)
                                    if not next_chunk or len(next_chunk) >= len(kept_chunk):
                                        kept_chunk = []
                                        break
                                    kept_chunk = next_chunk
                                    eff_chunk_cmd = ["lake", "build", *(["--offline"] if use_offline_flag else []), *kept_chunk]
                                    rem_retry = max(10.0, build_deadline - time.perf_counter())
                                    c_proc = _run_offline_bwrap_command(
                                        eff_chunk_cmd,
                                        proj_dir=proj_dir,
                                        bwrap_ok=bwrap_ok,
                                        elan_home=elan_home,
                                        lean_num_threads=lean_num_threads,
                                        timeout_s=rem_retry,
                                        toolchain=tc_norm,
                                        header_snapshots=(active_snapshots if use_snaps_chunk else None),
                                        snapshot_stats_out=(snap_stats if use_snaps_chunk else None),
                                        writable_root=bwrap_writable_root,
                                    )
                                    build_proc = c_proc
                                    c_out = (c_proc.stderr or "") + "\n" + (c_proc.stdout or "")
                                    if c_proc.returncode == 0 or not _is_unknown_target_err(c_out):
                                        break
                                if (
                                    c_proc.returncode != 0
                                    and _is_unknown_target_err(c_out)
                                    and chunk_off == 0
                                    and not wave_fanout_active
                                    and not any(_locate_built_olean(proj_dir, m) is not None for m in pending_chunk)
                                ):
                                    eff_chunk_cmd = ["lake", "build", *(["--offline"] if use_offline_flag else [])]
                                    rem_retry = max(10.0, build_deadline - time.perf_counter())
                                    c_proc = _run_offline_bwrap_command(
                                        eff_chunk_cmd,
                                        proj_dir=proj_dir,
                                        bwrap_ok=bwrap_ok,
                                        elan_home=elan_home,
                                        lean_num_threads=lean_num_threads,
                                        timeout_s=rem_retry,
                                        toolchain=tc_norm,
                                        header_snapshots=(active_snapshots if use_snaps_chunk else None),
                                        snapshot_stats_out=(snap_stats if use_snaps_chunk else None),
                                        writable_root=bwrap_writable_root,
                                    )
                                    build_proc = c_proc
                                    c_out = (c_proc.stderr or "") + "\n" + (c_proc.stdout or "")
                                    if c_proc.returncode == 0:
                                        break

                        while c_proc.returncode != 0 and _recover_rofs_for_retry(
                            c_out, retries_used=chunk_rofs_retries_total, max_retries=5
                        ):
                            rem_retry = build_deadline - time.perf_counter()
                            if rem_retry <= 10.0:
                                break
                            chunk_rofs_retries_total += 1
                            c_proc = _run_offline_bwrap_command(
                                eff_chunk_cmd,
                                proj_dir=proj_dir,
                                bwrap_ok=bwrap_ok,
                                elan_home=elan_home,
                                lean_num_threads=lean_num_threads,
                                timeout_s=rem_retry,
                                toolchain=tc_norm,
                                header_snapshots=(active_snapshots if use_snaps_chunk else None),
                                snapshot_stats_out=(snap_stats if use_snaps_chunk else None),
                                writable_root=bwrap_writable_root,
                            )
                            build_proc = c_proc
                            c_out = (c_proc.stderr or "") + "\n" + (c_proc.stdout or "")

                        if (
                            use_snaps_chunk
                            and snap_stats.get("hits", 0) > 0
                            and c_proc.returncode != 0
                            and (
                                "incr-load" in c_out.lower()
                                or "snapshot" in c_out.lower()
                                or (chunk_off == 0 and not any(_locate_built_olean(proj_dir, m) is not None for m in pending_chunk))
                            )
                        ):
                            use_snaps_chunk = False
                            snap_stats = {"hits": 0, "misses": 0}
                            rem_retry = max(10.0, build_deadline - time.perf_counter())
                            c_proc = _run_offline_bwrap_command(
                                ["lake", "build", *(["--offline"] if use_offline_flag else []), *pending_chunk],
                                proj_dir=proj_dir,
                                bwrap_ok=bwrap_ok,
                                elan_home=elan_home,
                                lean_num_threads=lean_num_threads,
                                timeout_s=rem_retry,
                                toolchain=tc_norm,
                                header_snapshots=None,
                                writable_root=bwrap_writable_root,
                            )
                            build_proc = c_proc

                        newly_built = sum(1 for m in pending_chunk if _locate_built_olean(proj_dir, m) is not None)
                        if streaming_enabled:
                            _harvest_chunk_built(raw_chunk)
                            _flush_stream_pending(force=False, wait=False)
                            if stream_sig_fatal is not None:
                                return False
                        if newly_built > 0 or c_proc.returncode == 0:
                            consecutive_zero_progress = 0
                        else:
                            consecutive_zero_progress += 1
                            if consecutive_zero_progress >= max_zero_progress:
                                chunked_partial = (chunk_off + eff_chunk_size) < len(mod_seq)
                                return False
                    except subprocess.TimeoutExpired:
                        if streaming_enabled:
                            _harvest_chunk_built(raw_chunk)
                        build_timed_out = True
                        chunked_partial = True
                        return False
                if sync_flush_at_end and streaming_enabled:
                    _flush_stream_pending(force=True, wait=True)
                return True

            try:
                if wave_fanout_active:
                    assert module_shard_index is not None
                    sh_idx = int(module_shard_index)
                    gcs_base = (
                        (project_cache_gcs_uri or "").strip()
                        or (os.environ.get("GIGALEAN_T0_PROJECT_CACHE_GCS_URI") or "").strip()
                        or (os.environ.get("GIGALEAN_T0_POOL_GCS_URI") or "").strip()
                    )
                    wave_tag = (os.environ.get("GIGALEAN_T0_WAVE_TAG") or "").strip()
                    wave_prefix = (
                        _project_wave_cache_prefix(
                            gcs_base,
                            full_name=full_name,
                            project_root=pr_norm,
                            head_sha=eff_sha,
                            lean_toolchain=tc_norm,
                            mathlib_rev=effective_mrev,
                            wave_tag=wave_tag,
                        )
                        if gcs_base
                        else ""
                    )
                    try:
                        min_wide_mods = max(
                            eff_mod_shards * 4,
                            int(os.environ.get("GIGALEAN_T0_WAVE_MIN_SHARD_MODS", "256")),
                        )
                    except ValueError:
                        min_wide_mods = 256
                    try:
                        max_narrow_mods = max(
                            64,
                            int(os.environ.get("GIGALEAN_T0_WAVE_MAX_NARROW_BATCH", "512")),
                        )
                    except ValueError:
                        max_narrow_mods = 512
                    try:
                        wave_wait_sec = max(
                            30.0,
                            float(os.environ.get("GIGALEAN_T0_WAVE_WAIT_SEC", "420")),
                        )
                    except ValueError:
                        wave_wait_sec = 420.0

                    all_elig_mod_names = {
                        str(f.get("module_name") or "").strip()
                        for f in eligible_files
                        if str(f.get("module_name") or "").strip()
                    }
                    allowed_tmods = (
                        {
                            mn
                            for mn in all_elig_mod_names
                            if any(mn == r or mn.startswith(r + ".") for r in declared_roots)
                        }
                        if declared_roots
                        else all_elig_mod_names
                    )
                    if not allowed_tmods:
                        allowed_tmods = all_elig_mod_names

                    waves = build_project_dag_waves(
                        eligible_files,
                        uncached_mod_names=set(target_mods),
                        allowed_target_mods=allowed_tmods,
                        shard_count=eff_mod_shards,
                        min_shard_wave_mods=min_wide_mods,
                        max_narrow_batch=max_narrow_mods,
                    )
                    print(
                        f"[t0-wave] {full_name} ({pr_norm or '.'}) shard {sh_idx}/{eff_mod_shards}: "
                        f"{len(waves)} waves (gcs={'on' if wave_prefix else 'off'})",
                        flush=True,
                    )

                    wave_clean_lock = threading.Lock()

                    def _pull_peer_wave(peer_uri: str, label: str) -> None:
                        if not peer_uri:
                            return
                        t_w0 = time.monotonic()
                        while True:
                            if stop_event is not None and stop_event.is_set():
                                return
                            if time.perf_counter() >= build_deadline - 10.0:
                                return
                            if _gcs_wave_exists(peer_uri):
                                ok_dl, n_mv, peer_clean, dl_err = _download_and_extract_project_wave_tarball(
                                    proj_dir,
                                    obj_uri=peer_uri,
                                    allowed_clean_mods=all_elig_mod_names,
                                )
                                if ok_dl:
                                    with wave_clean_lock:
                                        stream_audited_clean.update(peer_clean)
                                    print(
                                        f"[t0-wave] {full_name} s{sh_idx}: pulled {label} "
                                        f"({n_mv} files, {len(peer_clean)} clean mods, {time.monotonic() - t_w0:.1f}s)",
                                        flush=True,
                                    )
                                    return
                                print(f"[t0-wave] WARN {label} download failed: {dl_err}", flush=True)
                                return
                            if time.monotonic() - t_w0 >= wave_wait_sec:
                                print(
                                    f"[t0-wave] WARN timed out after {int(wave_wait_sec)}s waiting for {label}; "
                                    f"continuing (Lake will build any needed deps locally).",
                                    flush=True,
                                )
                                return
                            time.sleep(2.0)

                    for wave in waves:
                        if stop_event is not None and stop_event.is_set():
                            chunked_partial = True
                            break
                        if stream_sig_fatal is not None or time.perf_counter() >= build_deadline - 10.0:
                            break
                        wid = int(wave["wave_id"])
                        wkind = str(wave["kind"])
                        if wkind == "leaves":
                            my_leaves = list(wave["shards"][sh_idx])
                            if my_leaves:
                                print(
                                    f"[t0-wave] {full_name} s{sh_idx}: final parallel leaf wave "
                                    f"({len(my_leaves)} modules, zero GCS sync)",
                                    flush=True,
                                )
                                _run_build_chunks(my_leaves, sync_flush_at_end=True)
                            continue

                        if wkind == "single":
                            owner = int(wave["owner"])
                            w_mods = list(wave["mods"])
                            single_uri = f"{wave_prefix}/w{wid:04d}/single.tar.zst" if wave_prefix else ""
                            if single_uri and _gcs_wave_exists(single_uri):
                                _pull_peer_wave(single_uri, f"w{wid}/single(cached)")
                                continue
                            if owner == sh_idx:
                                ok_w = _run_build_chunks(w_mods, sync_flush_at_end=True)
                                if single_uri and ok_w:
                                    w_clean = {
                                        m
                                        for m in w_mods
                                        if m in stream_audited_clean or m in verified_cached_mods
                                    }
                                    ok_up, n_up, up_err = _upload_project_wave_tarball(
                                        proj_dir,
                                        mod_names=w_mods,
                                        clean_mods=w_clean,
                                        obj_uri=single_uri,
                                    )
                                    if ok_up:
                                        print(
                                            f"[t0-wave] {full_name} s{sh_idx}: uploaded w{wid}/single "
                                            f"({len(w_mods)} mods, {n_up} files)",
                                            flush=True,
                                        )
                                    else:
                                        print(f"[t0-wave] WARN upload w{wid}/single failed: {up_err}", flush=True)
                            else:
                                _pull_peer_wave(single_uri, f"w{wid}/single(s{owner})")
                            continue

                        if wkind == "parallel":
                            my_mods = list(wave["shards"][sh_idx])
                            my_uri = (
                                f"{wave_prefix}/w{wid:04d}/s{sh_idx:02d}_of_{eff_mod_shards:02d}.tar.zst"
                                if wave_prefix
                                else ""
                            )
                            need_uncached = any(m in uncached_by_mod for m in my_mods)
                            if my_uri and not need_uncached and _gcs_wave_exists(my_uri):
                                _pull_peer_wave(my_uri, f"w{wid}/s{sh_idx}(cached)")
                            elif my_mods:
                                ok_w = _run_build_chunks(my_mods, sync_flush_at_end=True)
                                if my_uri and ok_w:
                                    w_clean = {
                                        m
                                        for m in my_mods
                                        if m in stream_audited_clean or m in verified_cached_mods
                                    }
                                    ok_up, n_up, up_err = _upload_project_wave_tarball(
                                        proj_dir,
                                        mod_names=my_mods,
                                        clean_mods=w_clean,
                                        obj_uri=my_uri,
                                    )
                                    if ok_up:
                                        print(
                                            f"[t0-wave] {full_name} s{sh_idx}: uploaded w{wid}/s{sh_idx} "
                                            f"(d={wave['depths']}, {len(my_mods)} mods, {n_up} files)",
                                            flush=True,
                                        )
                                    else:
                                        print(f"[t0-wave] WARN upload w{wid}/s{sh_idx} failed: {up_err}", flush=True)
                            elif my_uri:
                                _upload_project_wave_tarball(
                                    proj_dir,
                                    mod_names=[],
                                    clean_mods=set(),
                                    obj_uri=my_uri,
                                )

                            if wave_prefix:
                                peer_jobs = [
                                    (
                                        f"{wave_prefix}/w{wid:04d}/s{peer_idx:02d}_of_{eff_mod_shards:02d}.tar.zst",
                                        f"w{wid}/s{peer_idx}",
                                    )
                                    for peer_idx in range(eff_mod_shards)
                                    if peer_idx != sh_idx and wave["shards"][peer_idx]
                                ]
                                if len(peer_jobs) == 1:
                                    _pull_peer_wave(peer_jobs[0][0], peer_jobs[0][1])
                                elif len(peer_jobs) > 1:
                                    with ThreadPoolExecutor(max_workers=min(8, len(peer_jobs))) as p_pool:
                                        list(p_pool.map(lambda pj: _pull_peer_wave(pj[0], pj[1]), peer_jobs))
                else:
                    _run_build_chunks(target_mods, sync_flush_at_end=False)

                if streaming_enabled and stream_sig_fatal is None:
                    _wait_pending_flush()
                    if (
                        not wave_fanout_active
                        and (len(uncached_eligible) <= 10000 or not stream_any_built)
                        and not (stop_event is not None and stop_event.is_set())
                    ):
                        for f in uncached_eligible:
                            mn = str(f.get("module_name") or "").strip()
                            if not mn or mn in stream_processed_mods or mn in stream_pending_mods:
                                continue
                            ol = _locate_built_olean(proj_dir, mn)
                            if ol is not None:
                                stream_pending_mods.add(mn)
                                stream_any_built = True
                                for fm in uncached_by_mod.get(mn, [f]):
                                    stream_pending_files.append((fm, mn, ol))
                    _flush_stream_pending(force=True, wait=True)
            finally:
                try:
                    _wait_pending_flush()
                finally:
                    if flush_pool is not None:
                        flush_pool.shutdown(wait=True)

        # Direct `lake env lean -R -o` parallel fallback inside offline bwrap for projects whose
        # `lakefile` omits `[[lean_lib]]` declarations (e.g. custom build.py / replay.py suites) or
        # declares only a tiny stub library while thousands of verified files sit in undeclared dirs.
        direct_extra_proj_mods: set[str] = set()
        direct_extra_cached_mods: set[str] = set()
        direct_built_meta: dict[tuple[str, str], tuple[str, tuple[str, ...], str]] = {}
        direct_unit_clean_mods: dict[str, set[str]] = {}
        direct_unit_all_mods: dict[str, set[str]] = {}
        direct_fallback_err = ""

        def _topo_sort_unit_groups(
            groups: dict[tuple[str, tuple[str, ...]], list[Any]],
        ) -> list[tuple[tuple[str, tuple[str, ...]], list[Any]]]:
            keys = list(groups.keys())
            if len(keys) <= 1:
                return [(k, groups[k]) for k in keys]
            ukey_to_keys: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
            for k in keys:
                ukey_to_keys.setdefault(k[0], []).append(k)
            deps_g: dict[tuple[str, tuple[str, ...]], set[tuple[str, tuple[str, ...]]]] = {k: set() for k in keys}
            rdeps_g: dict[tuple[str, tuple[str, ...]], list[tuple[str, tuple[str, ...]]]] = {k: [] for k in keys}
            for k in keys:
                uk, lps_g = k
                if not uk:
                    continue
                for lp in lps_g:
                    if lp == uk:
                        continue
                    for dk in ukey_to_keys.get(lp, ()):
                        if dk != k and dk not in deps_g[k]:
                            deps_g[k].add(dk)
                            rdeps_g[dk].append(k)
                for dk in ukey_to_keys.get("", ()):
                    if dk != k and dk not in deps_g[k]:
                        deps_g[k].add(dk)
                        rdeps_g[dk].append(k)
            in_deg_g = {k: len(deps_g[k]) for k in keys}
            ready_g = [k for k in keys if in_deg_g[k] == 0]
            ordered_g: list[tuple[str, tuple[str, ...]]] = []
            seen_g: set[tuple[str, tuple[str, ...]]] = set()
            while ready_g:
                cur_g = ready_g.pop(0)
                ordered_g.append(cur_g)
                seen_g.add(cur_g)
                for nxt_g in rdeps_g[cur_g]:
                    in_deg_g[nxt_g] -= 1
                    if in_deg_g[nxt_g] == 0:
                        ready_g.append(nxt_g)
            for k in keys:
                if k not in seen_g:
                    ordered_g.append(k)
            return [(k, groups[k]) for k in ordered_g]

        def _should_run_direct_fallback_on_zero_built() -> bool:
            if build_timed_out or wave_fanout_active:
                return False
            if stop_event is not None and stop_event.is_set():
                return False
            if float(timeout_s) - (time.perf_counter() - t_build_start) <= 25.0:
                return False
            raw_out = (
                ((build_proc.stderr or "") + "\n" + (build_proc.stdout or "")).lower()
                if build_proc is not None
                else ""
            )
            for fatal_marker in (
                "not in manifest",
                "could not resolve host",
                "failed to load lakefile",
                "invalid lakefile",
                "failed to clone",
            ):
                if fatal_marker in raw_out:
                    return False
            return (
                (not declared_roots)
                or ("nothing to build" in raw_out)
                or ("no targets specified" in raw_out)
                or ("build completed successfully" in raw_out)
                or _is_unknown_target_err(raw_out)
            )

        def _run_direct_lean_env_fallback(
            fallback_files: list[dict[str, Any]],
            *,
            stream_results: bool,
        ) -> list[tuple[dict[str, Any], str, Path]]:
            nonlocal build_timed_out, chunked_partial, direct_fallback_err, snap_stats
            nonlocal stream_any_built, stream_verified_cnt, stream_rejected_cnt
            nonlocal stream_last_rcpt, stream_last_err, stream_sig_fatal
            waves, cone_to_eff_mod = _infer_direct_lean_compile_plan(
                proj_dir,
                pr_norm,
                all_eligible_files=eligible_files,
                target_files=fallback_files,
                proj_meta=proj_meta,
                repo_root=root_p,
            )
            if not waves:
                return []

            direct_extra_proj_mods.update(cone_to_eff_mod.values())
            for w in waves:
                for it in w:
                    uk_w = str(it.get("unit_key") or "")
                    if uk_w:
                        direct_unit_all_mods.setdefault(uk_w, set()).add(str(it["eff_mod"]))
            for f_el in eligible_files:
                csha_el = str(f_el.get("cone_sha256") or "")
                if csha_el in already_verified and csha_el in cone_to_eff_mod:
                    direct_extra_cached_mods.add(cone_to_eff_mod[csha_el])

            out_lib = proj_dir / ".lake" / "build" / "lib" / "lean"
            lean_opt_args = _extract_lakefile_lean_option_args(proj_dir)
            direct_jobs = _detect_direct_lean_parallel_jobs(lean_num_threads)
            direct_batch_cap = max(1, min(eff_chunk_size, 256))
            audit_reserve_d = min(90.0, max(25.0, float(timeout_s) * 0.2))
            direct_deadline = t_build_start + max(20.0, float(timeout_s) - audit_reserve_d)

            # Pack wave-ordered batches without ever merging across a wave boundary out of order.
            batches: list[list[list[dict[str, Any]]]] = []
            cur_waves: list[list[dict[str, Any]]] = []
            cur_cnt = 0
            for wave in waves:
                if len(wave) > direct_batch_cap:
                    if cur_waves:
                        batches.append(cur_waves)
                        cur_waves = []
                        cur_cnt = 0
                    for off in range(0, len(wave), direct_batch_cap):
                        batches.append([wave[off : off + direct_batch_cap]])
                    continue
                if cur_cnt + len(wave) > direct_batch_cap and cur_waves:
                    batches.append(cur_waves)
                    cur_waves = []
                    cur_cnt = 0
                cur_waves.append(wave)
                cur_cnt += len(wave)
            if cur_waves:
                batches.append(cur_waves)

            collected_built: list[tuple[dict[str, Any], str, Path]] = []
            use_direct_snaps = bool(active_snapshots)
            rofs_d_retries = 0
            zero_prog_batches = 0
            max_zero_prog = 4 if len(fallback_files) > 500 else 2

            for b_waves in batches:
                if stop_event is not None and stop_event.is_set():
                    chunked_partial = True
                    break
                if stream_sig_fatal is not None:
                    break
                rem_d = direct_deadline - time.perf_counter()
                if rem_d <= 8.0:
                    build_timed_out = True
                    chunked_partial = True
                    break

                b_items = [it for w in b_waves for it in w]
                for it in b_items:
                    orig_mn = str(it["file"].get("module_name") or "").strip()
                    if orig_mn:
                        attempted_mods.add(orig_mn)
                    attempted_mods.add(str(it["eff_mod"]))

                runner_script = proj_dir / f"_gigalean_t0_direct_{os.getpid()}_{threading.get_ident()}.py"
                manifest_file = proj_dir / f"_gigalean_t0_direct_{os.getpid()}_{threading.get_ident()}.json"
                manifest_payload = {
                    "out_lib": str(out_lib),
                    "lean_opts": lean_opt_args,
                    "jobs": direct_jobs,
                    "per_file_timeout_s": min(120.0, max(20.0, rem_d * 0.6)),
                    "batch_budget_s": max(15.0, rem_d - 5.0),
                    "waves": [
                        [
                            {
                                "src_abs": it["src_abs"],
                                "src_root": it["src_root"],
                                "out_olean": it["out_olean"],
                                "eff_mod": it["eff_mod"],
                                "lean_paths": it.get("lean_paths") or [str(out_lib)],
                            }
                            for it in w
                        ]
                        for w in b_waves
                    ],
                }
                d_proc: subprocess.CompletedProcess[str] | None = None
                try:
                    runner_script.write_text(_DIRECT_LEAN_ENV_RUNNER_SCRIPT, encoding="utf-8")
                    manifest_file.write_text(json.dumps(manifest_payload), encoding="utf-8")
                    d_cmd = ["lake", "env", sys.executable, runner_script.name, manifest_file.name]
                    d_proc = _run_offline_bwrap_command(
                        d_cmd,
                        proj_dir=proj_dir,
                        bwrap_ok=bwrap_ok,
                        elan_home=elan_home,
                        lean_num_threads=lean_num_threads,
                        timeout_s=max(15.0, rem_d),
                        toolchain=tc_norm,
                        header_snapshots=(active_snapshots if use_direct_snaps else None),
                        snapshot_stats_out=(snap_stats if use_direct_snaps else None),
                        writable_root=bwrap_writable_root,
                    )
                    d_out = (d_proc.stderr or "") + "\n" + (d_proc.stdout or "")
                    while d_proc.returncode != 0 and _recover_rofs_for_retry(
                        d_out, retries_used=rofs_d_retries, max_retries=3
                    ):
                        rem_retry = direct_deadline - time.perf_counter()
                        if rem_retry <= 10.0:
                            break
                        rofs_d_retries += 1
                        d_proc = _run_offline_bwrap_command(
                            d_cmd,
                            proj_dir=proj_dir,
                            bwrap_ok=bwrap_ok,
                            elan_home=elan_home,
                            lean_num_threads=lean_num_threads,
                            timeout_s=rem_retry,
                            toolchain=tc_norm,
                            header_snapshots=(active_snapshots if use_direct_snaps else None),
                            snapshot_stats_out=(snap_stats if use_direct_snaps else None),
                            writable_root=bwrap_writable_root,
                        )
                        d_out = (d_proc.stderr or "") + "\n" + (d_proc.stdout or "")

                    if (
                        use_direct_snaps
                        and snap_stats.get("hits", 0) > 0
                        and d_proc.returncode != 0
                        and (
                            "incr-load" in d_out.lower()
                            or "snapshot" in d_out.lower()
                            or not any(Path(it["out_olean"]).is_file() for it in b_items)
                        )
                    ):
                        use_direct_snaps = False
                        snap_stats = {"hits": 0, "misses": 0}
                        rem_retry = direct_deadline - time.perf_counter()
                        if rem_retry > 10.0:
                            d_proc = _run_offline_bwrap_command(
                                d_cmd,
                                proj_dir=proj_dir,
                                bwrap_ok=bwrap_ok,
                                elan_home=elan_home,
                                lean_num_threads=lean_num_threads,
                                timeout_s=rem_retry,
                                toolchain=tc_norm,
                                header_snapshots=None,
                                writable_root=bwrap_writable_root,
                            )
                            d_out = (d_proc.stderr or "") + "\n" + (d_proc.stdout or "")
                except subprocess.TimeoutExpired:
                    build_timed_out = True
                    chunked_partial = True
                finally:
                    for tmp_p in (runner_script, manifest_file):
                        try:
                            if tmp_p.is_file():
                                tmp_p.unlink()
                        except OSError:
                            pass

                batch_built_groups: dict[tuple[str, tuple[str, ...]], list[tuple[dict[str, Any], str, Path, str]]] = {}
                for it in b_items:
                    if not it["is_target"]:
                        continue
                    ol_p = Path(it["out_olean"])
                    if ol_p.is_file():
                        ukey = str(it.get("unit_key") or "")
                        lps = tuple(str(p) for p in (it.get("lean_paths") or [str(out_lib)]))
                        a_arg = str(it.get("audit_arg") or it["eff_mod"])
                        fpath_k = str(it["file"].get("path") or "")
                        if fpath_k:
                            direct_built_meta[(fpath_k, str(it["eff_mod"]))] = (ukey, lps, a_arg)
                        batch_built_groups.setdefault((ukey, lps), []).append((it["file"], str(it["eff_mod"]), ol_p, a_arg))

                if batch_built_groups:
                    zero_prog_batches = 0
                    if stream_results:
                        stream_any_built = True
                        for (ukey, lps), grp_items in _topo_sort_unit_groups(batch_built_groups):
                            grp_files = [(fm, emod, ol_p) for fm, emod, ol_p, _ in grp_items]
                            grp_audit_args = {emod: a_arg for _, emod, _, a_arg in grp_items if a_arg != emod}
                            for fm, emod, _ol in grp_files:
                                fpath_k = str(fm.get("path") or "")
                                if fpath_k:
                                    stream_processed_paths.add(fpath_k)
                                orig_mn = str(fm.get("module_name") or "").strip()
                                if orig_mn:
                                    stream_processed_mods.add(orig_mn)
                                if not ukey:
                                    stream_processed_mods.add(emod)
                            grp_own_mods = {emod for _, emod, _ in grp_files}
                            if ukey:
                                unit_clean_set = direct_unit_clean_mods.setdefault(ukey, set())
                                unit_shadow_mods = direct_unit_all_mods.get(ukey, grp_own_mods)
                                # Include clean modules from base unit dirs in `lps` (excluding shadowed local names)
                                # so cross-unit imports propagate cleanly without cross-unit collisions.
                                grp_clean_in = set(stream_audited_clean) | unit_clean_set
                                for base_lp in lps:
                                    if base_lp != ukey:
                                        grp_clean_in |= direct_unit_clean_mods.get(base_lp, set()) - unit_shadow_mods
                            else:
                                grp_clean_in = stream_audited_clean
                            b_all, b_ver, v_d, r_d, b_rcpt, b_err, sig_fatal = _audit_and_sign_batch(
                                grp_files,
                                audited_clean_mods=grp_clean_in,
                                extra_proj_mod_names=direct_extra_proj_mods,
                                extra_verified_cached_mods=direct_extra_cached_mods,
                                mod_audit_args=grp_audit_args or None,
                                extra_lean_paths=list(lps),
                            )
                            if ukey:
                                direct_unit_clean_mods.setdefault(ukey, set()).update(
                                    m for m in grp_own_mods if m in grp_clean_in
                                )
                            if sig_fatal:
                                stream_sig_fatal = (b_rcpt, b_err)
                                break
                            if persist and b_all:
                                init_t0_receipts_db(t0_db_path)
                                record_cone_receipts(t0_db_path, b_all)
                            stream_verified_cnt += v_d
                            stream_rejected_cnt += r_d
                            if b_rcpt:
                                stream_last_rcpt = b_rcpt
                            if b_err and not stream_last_err:
                                stream_last_err = b_err
                            if b_ver and on_chunk_receipts is not None:
                                try:
                                    on_chunk_receipts(b_ver)
                                except Exception:
                                    pass
                        if stream_sig_fatal is not None:
                            break
                    else:
                        for grp_items in batch_built_groups.values():
                            for fm, emod, ol_p, _ in grp_items:
                                collected_built.append((fm, emod, ol_p))
                else:
                    if d_proc is not None and not direct_fallback_err:
                        for ln in ((d_proc.stdout or "") + "\n" + (d_proc.stderr or "")).splitlines():
                            if ln.startswith("DIRECT_ERR|"):
                                direct_fallback_err = ln.split("|", 1)[1].strip()[:400]
                                break
                        if not direct_fallback_err:
                            direct_fallback_err = _extract_lake_build_error(
                                d_proc.stdout, d_proc.stderr, max_chars=360
                            )
                    if not any(Path(it["out_olean"]).is_file() for it in b_items):
                        zero_prog_batches += 1
                        if zero_prog_batches >= max_zero_prog:
                            break
                if build_timed_out:
                    break

            return collected_built

        # When `lake build` ran non-chunked because `declared_roots` had <= eff_chunk_size targets
        # (e.g. `kumori-ai/sparebrains`: 1-file stub `Sparebrains` + 12,328 undeclared files),
        # promote to streaming mode if `on_chunk_receipts` is set and the direct fallback spans
        # > eff_chunk_size files so receipts flush every chunk and survive Spot preemption.
        if (
            not streaming_enabled
            and on_chunk_receipts is not None
            and len(uncached_eligible) > eff_chunk_size
            and not build_timed_out
            and not (stop_event is not None and stop_event.is_set())
        ):
            pre_built: list[tuple[dict[str, Any], str, Path]] = []
            pre_unbuilt: list[dict[str, Any]] = []
            for f in uncached_eligible:
                mn = str(f.get("module_name") or "").strip()
                ol = _locate_built_olean(proj_dir, mn) if mn else None
                if ol is not None:
                    pre_built.append((f, mn, ol))
                else:
                    pre_unbuilt.append(f)
            will_stream_direct = not pre_built and _should_run_direct_fallback_on_zero_built()
            if not will_stream_direct and declared_roots and pre_unbuilt:
                pre_undec = [
                    f
                    for f in pre_unbuilt
                    if (mn := str(f.get("module_name") or "").strip())
                    and not any(mn == r or mn.startswith(r + ".") for r in declared_roots)
                ]
                will_stream_direct = len(pre_undec) > eff_chunk_size and (
                    len(pre_undec) >= 20 or (len(pre_undec) >= 3 and len(pre_undec) * 2 > len(uncached_eligible))
                )
            if will_stream_direct:
                streaming_enabled = True
                if pre_built:
                    stream_any_built = True
                    for fm, mn, _ol in pre_built:
                        stream_processed_mods.add(mn)
                    b_all, b_ver, v_d, r_d, b_rcpt, b_err, sig_fatal = _audit_and_sign_batch(
                        pre_built,
                        audited_clean_mods=stream_audited_clean,
                    )
                    if sig_fatal:
                        stream_sig_fatal = (b_rcpt, b_err)
                    else:
                        if persist and b_all:
                            init_t0_receipts_db(t0_db_path)
                            record_cone_receipts(t0_db_path, b_all)
                        stream_verified_cnt += v_d
                        stream_rejected_cnt += r_d
                        if b_rcpt:
                            stream_last_rcpt = b_rcpt
                        if b_err and not stream_last_err:
                            stream_last_err = b_err
                        if b_ver:
                            try:
                                on_chunk_receipts(b_ver)
                            except Exception:
                                pass

        if streaming_enabled:
            if stream_sig_fatal is None:
                if not stream_any_built and _should_run_direct_fallback_on_zero_built():
                    _run_direct_lean_env_fallback(uncached_eligible, stream_results=True)
                elif (
                    declared_roots
                    and not build_timed_out
                    and not chunked_partial
                    and not wave_fanout_active
                    and not (stop_event is not None and stop_event.is_set())
                    and float(timeout_s) - (time.perf_counter() - t_build_start) > 25.0
                ):
                    undeclared_unbuilt = [
                        f
                        for f in uncached_eligible
                        if (mn := str(f.get("module_name") or "").strip())
                        and mn not in stream_processed_mods
                        and not any(mn == r or mn.startswith(r + ".") for r in declared_roots)
                        and _locate_built_olean(proj_dir, mn) is None
                    ]
                    if len(undeclared_unbuilt) >= 20 or (
                        len(undeclared_unbuilt) >= 3 and len(undeclared_unbuilt) * 2 > len(uncached_eligible)
                    ):
                        _run_direct_lean_env_fallback(undeclared_unbuilt, stream_results=True)

            if stream_sig_fatal is not None:
                f_rcpt, f_err = stream_sig_fatal
                return _finish(
                    "t0_rejected",
                    cached_cnt=cached_cnt,
                    rejected_cnt=len(uncached_eligible),
                    pool_hit=pool_hit,
                    cslib_pool_hit=cslib_pool_hit,
                    receipt_blake3=f_rcpt,
                    error_summary=f_err,
                    lane_override=lane2_name,
                )
            now_iso = utcnow_iso()
            elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
            if not stream_any_built:
                if build_timed_out:
                    err_msg = f"lane2 lake build timed out after {int(timeout_s)}s"
                    fail_st = "t0_timeout"
                else:
                    raw_err = direct_fallback_err or ""
                    if not raw_err and build_proc is not None:
                        raw_err = _extract_lake_build_error(build_proc.stdout, build_proc.stderr, max_chars=520)
                    err_msg = (raw_err or "lane2 lake build produced no .olean outputs")[:600]
                    if fallback_reason and len(err_msg) < 420:
                        err_msg = f"{err_msg} (after lane1 fallback: {fallback_reason[:120]})"
                    fail_st = "t0_build_error"
                fail_rows = [
                    {
                        "cone_sha256": f["cone_sha256"],
                        "source_sha256": f["source_sha256"],
                        "lean_toolchain": tc_norm,
                        "mathlib_rev": effective_mrev,
                        "manifest_deps_hash": manifest_hash,
                        "status": fail_st,
                        "kernel_engine": "lean4-kernel-bwrap",
                        "turbo_lean_version": tl_ver,
                        "sandbox_backend": sandbox_backend,
                        "lane": lane2_name,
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
                    fail_st,
                    cached_cnt=cached_cnt,
                    failed_cnt=len(uncached_eligible),
                    pool_hit=pool_hit,
                    cslib_pool_hit=cslib_pool_hit,
                    error_summary=err_msg,
                    receipts_written=fail_rows,
                    lane_override=lane2_name,
                    dep_cache_hits=dep_seed_stats.get("seeded_modules", 0),
                    dep_cache_harvested=dep_harvested_cnt,
                )

            unbuilt_fail_rows: list[dict[str, Any]] = []
            failed_cnt = 0
            build_err_tail = ""
            if build_timed_out:
                build_err_tail = f"partial timeout after {int(timeout_s)}s"
            elif direct_fallback_err:
                build_err_tail = direct_fallback_err[-300:]
            elif build_proc is not None:
                build_err_tail = (build_proc.stderr.strip() or build_proc.stdout.strip())[-300:]
            skip_unattempted_rows = wave_fanout_active or ((chunked_partial or len(uncached_eligible) > 10000) and stream_verified_cnt > 0)
            for f in uncached_eligible:
                fpath_k = str(f.get("path") or "")
                if fpath_k and fpath_k in stream_processed_paths:
                    continue
                mn = str(f.get("module_name") or "").strip()
                if mn and mn in stream_processed_mods:
                    continue
                if skip_unattempted_rows and mn and mn not in attempted_mods:
                    continue
                failed_cnt += 1
                unbuilt_fail_rows.append(
                    {
                        "cone_sha256": f["cone_sha256"],
                        "source_sha256": f["source_sha256"],
                        "lean_toolchain": tc_norm,
                        "mathlib_rev": effective_mrev,
                        "manifest_deps_hash": manifest_hash,
                        "status": "t0_timeout" if build_timed_out else "t0_build_error",
                        "kernel_engine": "lean4-kernel-bwrap",
                        "turbo_lean_version": tl_ver,
                        "sandbox_backend": sandbox_backend,
                        "lane": lane2_name,
                        "source_repo": full_name,
                        "source_path": f["path"],
                        "source_head_sha": eff_sha,
                        "elapsed_ms": elapsed_ms,
                        "error_summary": (build_err_tail or "module .olean not built")[:600],
                        "verified_at_utc": now_iso,
                    }
                )
            run_status = (
                "t0_verified"
                if stream_verified_cnt > 0
                else ("t0_rejected" if stream_rejected_cnt > 0 else "t0_build_error")
            )
            err_sum = ""
            if stream_verified_cnt == 0:
                err_sum = stream_last_err or (
                    unbuilt_fail_rows[0]["error_summary"]
                    if unbuilt_fail_rows
                    else "lane2 verification produced 0 verified cones"
                )
            return _finish(
                run_status,
                cached_cnt=cached_cnt,
                verified_cnt=stream_verified_cnt,
                rejected_cnt=stream_rejected_cnt,
                failed_cnt=failed_cnt,
                pool_hit=pool_hit,
                cslib_pool_hit=cslib_pool_hit,
                receipt_blake3=stream_last_rcpt,
                error_summary=err_sum,
                receipts_written=unbuilt_fail_rows,
                lane_override=lane2_name,
                header_snapshot_hits=snap_stats.get("hits", 0),
                header_snapshot_misses=snap_stats.get("misses", 0),
                dep_cache_hits=dep_seed_stats.get("seeded_modules", 0),
                dep_cache_harvested=dep_harvested_cnt,
            )

        # Discover every uncached_eligible file whose .olean was freshly produced by the kernel
        built_files: list[tuple[dict[str, Any], str, Path]] = []
        unbuilt_files: list[dict[str, Any]] = []
        for f in uncached_eligible:
            mn = str(f.get("module_name") or "").strip()
            ol = _locate_built_olean(proj_dir, mn) if mn else None
            if ol is not None:
                built_files.append((f, mn, ol))
            else:
                unbuilt_files.append(f)

        if not built_files and _should_run_direct_fallback_on_zero_built():
            direct_built = _run_direct_lean_env_fallback(uncached_eligible, stream_results=False)
            if direct_built:
                built_files = direct_built
                built_paths = {str(fm.get("path") or "") for fm, _, _ in built_files}
                unbuilt_files = [f for f in uncached_eligible if str(f.get("path") or "") not in built_paths]
        elif (
            declared_roots
            and unbuilt_files
            and not build_timed_out
            and not chunked_partial
            and not (stop_event is not None and stop_event.is_set())
            and float(timeout_s) - (time.perf_counter() - t_build_start) > 25.0
        ):
            undeclared_unbuilt = [
                f
                for f in unbuilt_files
                if (mn := str(f.get("module_name") or "").strip())
                and not any(mn == r or mn.startswith(r + ".") for r in declared_roots)
            ]
            if len(undeclared_unbuilt) >= 20 or (
                len(undeclared_unbuilt) >= 3 and len(undeclared_unbuilt) * 2 > len(uncached_eligible)
            ):
                direct_built = _run_direct_lean_env_fallback(undeclared_unbuilt, stream_results=False)
                if direct_built:
                    built_files.extend(direct_built)
                    built_paths = {str(fm.get("path") or "") for fm, _, _ in built_files}
                    unbuilt_files = [f for f in uncached_eligible if str(f.get("path") or "") not in built_paths]

        now_iso = utcnow_iso()
        elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

        if not built_files:
            if build_timed_out:
                err_msg = f"lane2 lake build timed out after {int(timeout_s)}s"
                fail_st = "t0_timeout"
            else:
                raw_err = direct_fallback_err or ""
                if not raw_err and build_proc is not None:
                    raw_err = _extract_lake_build_error(build_proc.stdout, build_proc.stderr, max_chars=520)
                err_msg = (raw_err or "lane2 lake build produced no .olean outputs")[:600]
                if fallback_reason and len(err_msg) < 420:
                    err_msg = f"{err_msg} (after lane1 fallback: {fallback_reason[:120]})"
                fail_st = "t0_build_error"
            fail_rows = [
                {
                    "cone_sha256": f["cone_sha256"],
                    "source_sha256": f["source_sha256"],
                    "lean_toolchain": tc_norm,
                    "mathlib_rev": effective_mrev,
                    "manifest_deps_hash": manifest_hash,
                    "status": fail_st,
                    "kernel_engine": "lean4-kernel-bwrap",
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "lane": lane2_name,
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
                fail_st,
                cached_cnt=cached_cnt,
                failed_cnt=len(uncached_eligible),
                pool_hit=pool_hit,
                cslib_pool_hit=cslib_pool_hit,
                error_summary=err_msg,
                receipts_written=fail_rows,
                lane_override=lane2_name,
                dep_cache_hits=dep_seed_stats.get("seeded_modules", 0),
                dep_cache_harvested=dep_harvested_cnt,
            )

        default_lp_tuple = (str(proj_dir / ".lake" / "build" / "lib" / "lean"),)
        ns_groups: dict[tuple[str, tuple[str, ...]], list[tuple[dict[str, Any], str, Path, str]]] = {}
        for fm, mn, ol_p in built_files:
            fpath_k = str(fm.get("path") or "")
            ukey, lps, a_arg = direct_built_meta.get((fpath_k, mn), ("", default_lp_tuple, mn))
            ns_groups.setdefault((ukey, lps), []).append((fm, mn, ol_p, a_arg))

        receipts_out: list[dict[str, Any]] = []
        verified_cnt = 0
        rejected_cnt = 0
        rcpt_b3 = ""
        batch_err_sum = ""
        sig_fatal = False
        ns_clean_default: set[str] = set()
        ns_unit_clean: dict[str, set[str]] = {}
        for (ukey, lps), grp_items in _topo_sort_unit_groups(ns_groups):
            grp_files = [(fm, mn, ol_p) for fm, mn, ol_p, _ in grp_items]
            grp_audit_args = {mn: a_arg for _, mn, _, a_arg in grp_items if a_arg != mn}
            grp_own_mods = {mn for _, mn, _ in grp_files}
            if ukey:
                unit_shadow_mods = direct_unit_all_mods.get(ukey, grp_own_mods)
                grp_clean_in = set(ns_clean_default) | set(ns_unit_clean.get(ukey, set()))
                for base_lp in lps:
                    if base_lp != ukey:
                        grp_clean_in |= ns_unit_clean.get(base_lp, set()) - unit_shadow_mods
            else:
                grp_clean_in = ns_clean_default
            g_rows, _g_ver, g_vcnt, g_rcnt, g_b3, g_err, g_sig_fatal = _audit_and_sign_batch(
                grp_files,
                audited_clean_mods=grp_clean_in,
                extra_proj_mod_names=direct_extra_proj_mods or None,
                extra_verified_cached_mods=direct_extra_cached_mods or None,
                mod_audit_args=grp_audit_args or None,
                extra_lean_paths=list(lps),
            )
            if ukey:
                ns_unit_clean.setdefault(ukey, set()).update(m for m in grp_own_mods if m in grp_clean_in)
            receipts_out.extend(g_rows)
            verified_cnt += g_vcnt
            rejected_cnt += g_rcnt
            if g_b3:
                rcpt_b3 = g_b3
            if g_err and not batch_err_sum:
                batch_err_sum = g_err
            if g_sig_fatal:
                sig_fatal = True
                break
        if sig_fatal:
            return _finish(
                "t0_rejected",
                cached_cnt=cached_cnt,
                rejected_cnt=len(uncached_eligible),
                pool_hit=pool_hit,
                cslib_pool_hit=cslib_pool_hit,
                receipt_blake3=rcpt_b3,
                error_summary=batch_err_sum,
                lane_override=lane2_name,
            )

        failed_cnt = 0
        # Record unbuilt modules (partial build failure).
        # In chunked mode when we already verified some cones and stopped due to the time budget,
        # avoid flooding `t0_cone_receipts` / HTTP receipt uploads with hundreds of thousands of
        # `t0_timeout` rows for modules in unattempted future chunks.
        if unbuilt_files:
            build_err_tail = ""
            if build_timed_out:
                build_err_tail = f"partial timeout after {int(timeout_s)}s"
            elif build_proc is not None:
                build_err_tail = (build_proc.stderr.strip() or build_proc.stdout.strip())[-300:]
            skip_unattempted_rows = chunked_partial and verified_cnt > 0
            for f in unbuilt_files:
                mn = str(f.get("module_name") or "").strip()
                if skip_unattempted_rows and mn and mn not in attempted_mods:
                    continue
                failed_cnt += 1
                receipts_out.append(
                    {
                        "cone_sha256": f["cone_sha256"],
                        "source_sha256": f["source_sha256"],
                        "lean_toolchain": tc_norm,
                        "mathlib_rev": effective_mrev,
                        "manifest_deps_hash": manifest_hash,
                        "status": "t0_timeout" if build_timed_out else "t0_build_error",
                        "kernel_engine": "lean4-kernel-bwrap",
                        "turbo_lean_version": tl_ver,
                        "sandbox_backend": sandbox_backend,
                        "lane": lane2_name,
                        "source_repo": full_name,
                        "source_path": f["path"],
                        "source_head_sha": eff_sha,
                        "elapsed_ms": elapsed_ms,
                        "error_summary": (build_err_tail or "module .olean not built")[:600],
                        "verified_at_utc": now_iso,
                    }
                )

        run_status = "t0_verified" if verified_cnt > 0 else ("t0_rejected" if rejected_cnt > 0 else "t0_build_error")
        err_sum = ""
        if verified_cnt == 0:
            err_sum = next((r["error_summary"] for r in receipts_out if r.get("error_summary")), batch_err_sum or "lane2 verification produced 0 verified cones")
        return _finish(
            run_status,
            cached_cnt=cached_cnt,
            verified_cnt=verified_cnt,
            rejected_cnt=rejected_cnt,
            failed_cnt=failed_cnt,
            pool_hit=pool_hit,
            cslib_pool_hit=cslib_pool_hit,
            receipt_blake3=rcpt_b3,
            error_summary=err_sum,
            receipts_written=receipts_out,
            lane_override=lane2_name,
            header_snapshot_hits=snap_stats.get("hits", 0),
            header_snapshot_misses=snap_stats.get("misses", 0),
            dep_cache_hits=dep_seed_stats.get("seeded_modules", 0),
            dep_cache_harvested=dep_harvested_cnt,
        )

    try:
        # Route Mathlib / CSLib projects, toolchains outside turbo-lean's native .olean window,
        # and large (> chunk_size) Lane 1 projects directly to Lane 2 so large Mathlib-free repos
        # verify incrementally in topological chunks instead of hitting all-or-nothing ci-verify timeouts.
        lane1_chunk_limit = (
            max(1, int(build_chunk_size))
            if build_chunk_size is not None
            else DEFAULT_LANE2_BUILD_CHUNK_SIZE
        )
        from .t0_pools import resolve_project_packages_dir

        has_parent_packages_dir = not resolve_project_packages_dir(proj_dir, repo_root=root_p).is_relative_to(
            proj_dir.resolve()
        )
        has_parent_path_dep = False
        if root_p != proj_dir and proj_dir.is_relative_to(root_p) and (proj_dir / "lake-manifest.json").is_file():
            try:
                _mdoc = json.loads((proj_dir / "lake-manifest.json").read_text(encoding="utf-8"))
                for _item in (_mdoc.get("packages") or []) if isinstance(_mdoc, dict) else []:
                    _pkg = _item.get("path") if isinstance(_item, dict) and isinstance(_item.get("path"), dict) else _item
                    if isinstance(_pkg, dict) and str(_pkg.get("type") or _item.get("type") or "").lower() == "path":
                        _rdir = str(_pkg.get("dir") or "")
                        if ".." in Path(_rdir).parts:
                            has_parent_path_dep = True
                            break
            except Exception:
                pass
        if (
            uses_mathlib
            or uses_cslib
            or not tl_compat
            or len(uncached_eligible) > lane1_chunk_limit
            or has_parent_packages_dir
            or has_parent_path_dep
        ):
            return _run_lane2_kernel_bwrap(
                lane2_name="lane2_cslib" if uses_cslib else ("lane2_mathlib" if uses_mathlib else "lane2_kernel_bwrap"),
                prefetched_already=False,
            )

        # Lane 1 (`turbo-lean ci-verify`): safely pre-fetch non-Mathlib pinned manifest packages
        # and safe in-repo ../ sibling paths before entering offline bwrap.
        from .t0_pools import prefetch_manifest_packages, resolve_t0_pkg_cache_dir

        prefetch_manifest_packages(
            proj_dir,
            root_p,
            pkg_cache_dir=resolve_t0_pkg_cache_dir(pools_dir),
            link_mode="hardlink",
            timeout_s=min(120.0, timeout_s),
        )

        extra_env: dict[str, str] = {"TURBO_LEAN_RECEIPT_SIGNING_KEY": seed_hex}
        if lean_num_threads is not None and int(lean_num_threads) > 0:
            nth = str(int(lean_num_threads))
            extra_env["LEAN_NUM_THREADS"] = nth
            extra_env["LAKE_JOBS"] = nth
        ci_env = _build_env(extra_env)

        def _invoke_turbo_ci(extra_excludes: list[str], receipt_path: Path, run_timeout: float) -> subprocess.CompletedProcess[str]:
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
            seen_ex: set[str] = set()
            for inf in ineligible_files:
                rel_in_proj = _project_rel_path(inf["path"], pr_norm)
                if rel_in_proj and rel_in_proj not in seen_ex:
                    seen_ex.add(rel_in_proj)
                    cmd.extend(["--exclude", rel_in_proj])
            for ex in extra_excludes:
                if ex and ex not in seen_ex:
                    seen_ex.add(ex)
                    cmd.extend(["--exclude", ex])
            return subprocess.run(
                cmd,
                cwd=str(proj_dir),
                env=ci_env,
                capture_output=True,
                text=True,
                timeout=run_timeout,
            )

        with tempfile.TemporaryDirectory(prefix="gigalean_t0_rcpt_") as rtd:
            receipt_path = Path(rtd).resolve() / "receipt.json"
            hygiene_rejected_rels: set[str] = set()
            hygiene_err_msg = ""

            try:
                ci_proc = _invoke_turbo_ci([], receipt_path, timeout_s)
            except subprocess.TimeoutExpired:
                now_iso = utcnow_iso()
                timeout_rows = [
                    {
                        "cone_sha256": f["cone_sha256"],
                        "source_sha256": f["source_sha256"],
                        "lean_toolchain": tc_norm,
                        "mathlib_rev": effective_mrev,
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

            ci_raw = _parse_json(ci_proc.stdout, ci_proc.stderr)
            ci_ok = bool(ci_raw.get("status") == "ci_verified" or ci_raw.get("ok", ci_proc.returncode == 0)) if ci_raw else (ci_proc.returncode == 0)

            # Hygiene Gate single-retry: if only a subset of files triggered CI Hygiene & Axiom Gate,
            # mark those offending files `t0_rejected` and retry once excluding them so clean files verify!
            if not ci_ok or not receipt_path.is_file():
                err_msg = str(ci_raw.get("error") or ci_proc.stderr.strip() or ci_proc.stdout.strip() or "ci-verify failed")[:600]
                offenders = _parse_hygiene_failed_files(err_msg)
                eligible_rels = {_project_rel_path(f["path"], pr_norm) for f in uncached_eligible}
                matched_offenders = [rel for rel in offenders if rel in eligible_rels]
                if matched_offenders and len(matched_offenders) < len(eligible_rels):
                    hygiene_rejected_rels.update(matched_offenders)
                    hygiene_err_msg = err_msg
                    if receipt_path.is_file():
                        try:
                            receipt_path.unlink()
                        except OSError:
                            pass
                    try:
                        rem = max(30.0, timeout_s - (time.perf_counter() - t_start))
                        ci_proc = _invoke_turbo_ci(sorted(hygiene_rejected_rels), receipt_path, rem)
                        ci_raw = _parse_json(ci_proc.stdout, ci_proc.stderr)
                        ci_ok = bool(ci_raw.get("status") == "ci_verified" or ci_raw.get("ok", ci_proc.returncode == 0)) if ci_raw else (ci_proc.returncode == 0)
                    except subprocess.TimeoutExpired:
                        ci_ok = False
                elif _should_fallback_to_lane2(err_msg):
                    return _run_lane2_kernel_bwrap(
                        lane2_name="lane2_kernel_bwrap",
                        prefetched_already=True,
                        fallback_reason=err_msg,
                    )

            elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
            now_iso = utcnow_iso()

            if not ci_ok or not receipt_path.is_file():
                err_msg = str(ci_raw.get("error") or ci_proc.stderr.strip() or ci_proc.stdout.strip() or "ci-verify failed")[:600]
                if _should_fallback_to_lane2(err_msg):
                    return _run_lane2_kernel_bwrap(
                        lane2_name="lane2_kernel_bwrap",
                        prefetched_already=True,
                        fallback_reason=err_msg,
                    )
                fail_status = "t0_rejected" if ("sorry" in err_msg.lower() or "axiom" in err_msg.lower() or "forbidden" in err_msg.lower() or "hygiene" in err_msg.lower()) else "t0_build_error"
                fail_rows = [
                    {
                        "cone_sha256": f["cone_sha256"],
                        "source_sha256": f["source_sha256"],
                        "lean_toolchain": tc_norm,
                        "mathlib_rev": effective_mrev,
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
                if rel_in_proj in hygiene_rejected_rels:
                    rejected_cnt += 1
                    receipts_out.append(
                        {
                            "cone_sha256": f["cone_sha256"],
                            "source_sha256": f["source_sha256"],
                            "lean_toolchain": tc_norm,
                            "mathlib_rev": effective_mrev,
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
                            "error_summary": hygiene_err_msg[:600] or "excluded by CI Hygiene & Axiom Gate",
                            "verified_at_utc": now_iso,
                        }
                    )
                    continue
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
                            "mathlib_rev": effective_mrev,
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
                            "mathlib_rev": effective_mrev,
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
    finally:
        if inherited_tc_created and proj_tc_file.is_file():
            try:
                proj_tc_file.unlink()
            except OSError:
                pass
