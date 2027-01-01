"""Shared Lean 4.35+ header snapshots (`--incr-header-save` / `--incr-load`) for GigaLean T0 verification.

Uses unmodified official Lean 4 (`v4.35.0+`) incremental header snapshots to amortize
repeated heavy import loading (e.g. `import Mathlib`, `import Mathlib.Tactic`, `import Std`,
`import Lean`) across both:
  1. Interactive single-file T0 verification (`gigalean-t0-verifier` / `api.gigalean.org`), and
  2. Lane 2 offline `bwrap` corpus builds (`gigalean/t0_corpus.py` + `gigalean/t0_pools.py`).

Soundness & performance invariants:
  - Snapshots are ONLY built locally from pinned official Lean 4 toolchains and verified
    base pools — never accepted from untrusted repositories.
  - Snapshots are content-addressed by `(schema_version, lean_toolchain, lean_githash,
    mathlib_rev, canonical_header)` and promoted atomically with read-only `0444` permissions
    (compatible with `bwrap --ro-bind / /`).
  - Exact byte-0 header matching: Lean's `--incr-load` incurs a reload penalty if a file has
    leading comments/whitespace before `import`, non-single spaces, or additional `import` lines
    after comments. Both Python (`extract_exact_byte0_header`) and the pure-POSIX `/bin/sh`
    `lean` wrapper only inject `--incr-load` on guaranteed exact matches (zero false-miss cost).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Iterable

from .common import utcnow_iso
from .t0_verifier import _build_env, normalize_toolchain_id

HEADER_SNAPSHOT_SCHEMA_VERSION = 1
MIN_HEADER_SNAPSHOT_LEAN_MINOR = 35
POOL_SNAPSHOTS_DIRNAME = ".gigalean-header-snapshots"

DEFAULT_MATHLIB_SNAPSHOT_HEADERS: tuple[str, ...] = (
    "import Mathlib\n",
    "import Mathlib.Tactic\n",
)
DEFAULT_STDLIB_SNAPSHOT_HEADERS: tuple[str, ...] = (
    "import Std\n",
    "import Lean\n",
)

BWRAP_OVERLAY_MOUNT_PATH = "/tmp/.gigalean_tc_ov"
BWRAP_STATS_MOUNT_DIR = "/tmp/.gigalean_snap_stats"

_LEAN4_VERSION_RE = re.compile(r"^leanprover/lean4:v?(\d+)\.(\d+)\.(\d+)")
_SINGLE_IMPORT_LINE_RE = re.compile(r"^import ([A-Za-z_][A-Za-z0-9_'.]*)[ \t]*$")
_BARE_MODULE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_'.]*$")
_RESERVED_IMPORT_MODS: frozenset[str] = frozenset({"all", "public", "meta"})

_PROBE_CACHE_LOCK = threading.Lock()
_SUPPORT_CACHE: dict[tuple[str, float], bool] = {}
_GITHASH_CACHE: dict[tuple[str, float], str] = {}

_BUILD_LOCKS_GUARD = threading.Lock()
_BUILD_LOCKS: dict[str, threading.Lock] = {}


def header_snapshots_enabled() -> bool:
    """Global kill-switch (`GIGALEAN_DISABLE_HEADER_SNAPSHOTS=1` disables all snapshot use)."""
    raw = (os.environ.get("GIGALEAN_DISABLE_HEADER_SNAPSHOTS") or "").strip().lower()
    return raw not in ("1", "true", "yes", "on")


def _parse_configured_headers(env_var: str, defaults: tuple[str, ...]) -> tuple[str, ...]:
    raw = (os.environ.get(env_var) or "").strip()
    if not raw:
        return defaults
    out: list[str] = []
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        try:
            norm = normalize_snapshot_header(item)
        except ValueError:
            continue
        if norm not in out:
            out.append(norm)
    return tuple(out) if out else defaults


def configured_mathlib_snapshot_headers() -> tuple[str, ...]:
    return _parse_configured_headers("GIGALEAN_MATHLIB_SNAPSHOT_HEADERS", DEFAULT_MATHLIB_SNAPSHOT_HEADERS)


def configured_stdlib_snapshot_headers() -> tuple[str, ...]:
    return _parse_configured_headers("GIGALEAN_STDLIB_SNAPSHOT_HEADERS", DEFAULT_STDLIB_SNAPSHOT_HEADERS)


def normalize_snapshot_header(header: str) -> str:
    """Validate and canonicalize a header specification (e.g. `'Mathlib'` -> `'import Mathlib\\n'`)."""
    raw = (header or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        raise ValueError("empty header specification")
    lines = [ln.rstrip(" \t") for ln in raw.split("\n") if ln.strip()]
    if not lines:
        raise ValueError("empty header specification")
    canonical: list[str] = []
    for ln in lines:
        m = _SINGLE_IMPORT_LINE_RE.match(ln)
        if m:
            mod = m.group(1)
        elif _BARE_MODULE_RE.match(ln):
            mod = ln
        else:
            raise ValueError(f"unsupported header line for snapshot: {ln!r}")
        if mod in _RESERVED_IMPORT_MODS:
            raise ValueError(f"unsupported Lean module modifier in header: {ln!r}")
        canonical.append(f"import {mod}")
    return "\n".join(canonical) + "\n"


def extract_exact_byte0_header(source_text: str) -> str | None:
    """Extract the canonical leading import header ONLY when Lean `--incr-load` is guaranteed to hit.

    Empirically verified on Lean 4.35–4.37:
      - Byte 0 MUST begin directly with `import <Mod>` (single space, no UTF-8 BOM, no leading
        blank line, no leading comment, no `prelude`/`module`/`public`/`meta`).
      - Trailing blank lines, `--` line comments, `/-!` module docstrings, and `/--` docstrings
        after the import block still hit `--incr-load` cleanly.
      - Any additional `import` (or `public`/`meta`/`prelude`/`module`) appearing after a blank
        line or comment causes `--incr-load` to discard and re-import (slower than cold), so we
        return `None` to skip `--incr-load` with zero false-miss penalty.
      - Plain `/- ... -/` block comments directly after the imports also return `None`
        conservatively (matching the POSIX shell wrapper).
    """
    if not source_text or source_text.startswith("\ufeff"):
        return None
    if not source_text.startswith("import "):
        return None

    imports: list[str] = []
    phase = 0  # 0 = leading imports, 1 = post-import comment/blank lookahead
    for idx, raw_line in enumerate(source_text.splitlines()):
        if idx >= 64:
            return None
        line = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        if phase == 0:
            if line.startswith("import "):
                m = _SINGLE_IMPORT_LINE_RE.match(line)
                if not m or m.group(1) in _RESERVED_IMPORT_MODS:
                    return None
                imports.append(f"import {m.group(1)}")
                continue
            if not imports:
                return None
            phase = 1

        # phase == 1: scan past blank lines and `--` comments to ensure no second import follows
        stripped = line.lstrip(" \t")
        if not stripped or stripped.startswith("--"):
            continue
        if stripped.startswith("/-!") or stripped.startswith("/--"):
            break
        if stripped.startswith("/-"):
            return None
        if (
            stripped == "import"
            or stripped.startswith("import ")
            or stripped.startswith("import\t")
            or stripped.startswith("public ")
            or stripped.startswith("meta ")
            or stripped == "prelude"
            or stripped.startswith("prelude ")
            or stripped == "module"
            or stripped.startswith("module ")
        ):
            return None
        break

    if not imports:
        return None
    return "\n".join(imports) + "\n"


def snippet_imports_mathlib(source_text: str) -> bool:
    """Return True if `source_text` contains a top-level `import Mathlib` or `import Mathlib.*`."""
    if not source_text:
        return False
    return bool(re.search(r"^[ \t]*(?:(?:public|meta)[ \t]+)?import[ \t]+(?:all[ \t]+)?Mathlib(?:\.|[ \t\r]|$)", source_text, re.MULTILINE))


def resolve_toolchain_dir(elan_home: str | None, toolchain: str) -> Path | None:
    """Resolve `$ELAN_HOME/toolchains/<dir>` for `toolchain`."""
    tc_norm = normalize_toolchain_id(toolchain) if (toolchain or "").strip() else ""
    if not tc_norm:
        return None
    eff_elan = (elan_home or "").strip()
    if not eff_elan:
        eff_elan = str(_build_env().get("ELAN_HOME") or (Path.home() / ".elan"))
    tc_root = Path(eff_elan) / "toolchains"
    if not tc_root.is_dir():
        return None
    cand_tcs = [tc_norm]
    if tc_norm.startswith("leanprover/lean4:nightly-"):
        cand_tcs.append("leanprover/lean4-nightly:" + tc_norm.split(":", 1)[1])
    elif tc_norm.startswith("leanprover/lean4-nightly:nightly-"):
        cand_tcs.append("leanprover/lean4:" + tc_norm.split(":", 1)[1])
    elif tc_norm.startswith("leanprover/lean4:"):
        tag = tc_norm.split(":", 1)[1]
        if tag and tag[0].isdigit():
            cand_tcs.append(f"leanprover/lean4:v{tag}")
        elif tag.startswith("v") and len(tag) > 1 and tag[1].isdigit():
            cand_tcs.append(f"leanprover/lean4:{tag[1:]}")
    for cand_tc in cand_tcs:
        direct = tc_root / cand_tc.replace("/", "--").replace(":", "---")
        if direct.is_dir() and (direct / "bin").is_dir():
            return direct
    for entry in tc_root.iterdir():
        if not entry.is_dir() or not (entry / "bin").is_dir():
            continue
        cand_id = normalize_toolchain_id(entry.name.replace("---", ":").replace("--", "/"))
        if cand_id in cand_tcs:
            return entry
    return None


def _toolchain_lean_mtime(tc_dir: Path) -> float:
    lean_bin = tc_dir / "bin" / "lean"
    try:
        return lean_bin.stat().st_mtime
    except OSError:
        return 0.0


def get_lean_githash(tc_dir: Path) -> str:
    """Return cached `lean --githash` for `tc_dir` (empty string on error)."""
    lean_bin = tc_dir / "bin" / "lean"
    if not lean_bin.is_file():
        return ""
    key = (str(lean_bin.resolve()), _toolchain_lean_mtime(tc_dir))
    with _PROBE_CACHE_LOCK:
        cached = _GITHASH_CACHE.get(key)
    if cached is not None:
        return cached
    gh = ""
    try:
        proc = subprocess.run(
            [str(lean_bin), "--githash"],
            env={**_build_env(), "LEAN_SYSROOT": str(tc_dir)},
            capture_output=True,
            text=True,
            timeout=10.0,
        )
        if proc.returncode == 0:
            gh = proc.stdout.strip().splitlines()[0].strip() if proc.stdout.strip() else ""
    except Exception:
        gh = ""
    with _PROBE_CACHE_LOCK:
        _GITHASH_CACHE[key] = gh
    return gh


def toolchain_version_supports_snapshots(toolchain: str | None) -> bool:
    """Fast version-number check: official Lean 4.35.0+ (or Lean 5+)."""
    if not (toolchain or "").strip():
        return False
    tc_norm = normalize_toolchain_id(toolchain)
    m = _LEAN4_VERSION_RE.match(tc_norm)
    if not m:
        return False
    major, minor = int(m.group(1)), int(m.group(2))
    return major > 4 or (major == 4 and minor >= MIN_HEADER_SNAPSHOT_LEAN_MINOR)


def supports_header_snapshots(toolchain: str | None, *, elan_home: str | None = None) -> bool:
    """Return True iff `toolchain` is installed and its `lean` binary supports `--incr-header-save` & `--incr-load`."""
    if not header_snapshots_enabled() or not (toolchain or "").strip():
        return False
    tc_dir = resolve_toolchain_dir(elan_home, toolchain)
    if tc_dir is None:
        return False
    lean_bin = tc_dir / "bin" / "lean"
    if not lean_bin.is_file() or not os.access(lean_bin, os.X_OK):
        return False
    key = (str(lean_bin.resolve()), _toolchain_lean_mtime(tc_dir))
    with _PROBE_CACHE_LOCK:
        cached = _SUPPORT_CACHE.get(key)
    if cached is not None:
        return cached

    supported = False
    try:
        proc = subprocess.run(
            [str(lean_bin), "--help"],
            env={**_build_env(), "LEAN_SYSROOT": str(tc_dir)},
            capture_output=True,
            text=True,
            timeout=10.0,
        )
        help_txt = (proc.stdout or "") + "\n" + (proc.stderr or "")
        supported = ("--incr-header-save" in help_txt) and ("--incr-load" in help_txt)
    except Exception:
        supported = False

    with _PROBE_CACHE_LOCK:
        _SUPPORT_CACHE[key] = supported
    return supported


def _tc_slug(toolchain: str) -> str:
    tc_norm = normalize_toolchain_id(toolchain)
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in tc_norm).strip("_")[:64] or "lean"


def pool_snapshots_dir(pool_dir: Path) -> Path:
    return Path(pool_dir).resolve() / POOL_SNAPSHOTS_DIRNAME


def stdlib_snapshots_dir(state_dir: Path, toolchain: str) -> Path:
    return Path(state_dir).resolve() / "header-snapshots" / _tc_slug(toolchain)


def collect_pool_lean_paths(pool_dir: Path) -> list[Path]:
    """Collect `.olean` library directories inside a warmed Mathlib/Lake pool (zero `lake` startup)."""
    root = Path(pool_dir).resolve()
    paths: list[Path] = []
    seen: set[Path] = set()

    def _add_pkg(pkg_root: Path) -> None:
        for rel in (Path(".lake/build/lib/lean"), Path(".lake/build/lib"), Path("build/lib/lean"), Path("build/lib")):
            cand = pkg_root / rel
            if cand.is_dir():
                rc = cand.resolve()
                if rc not in seen:
                    seen.add(rc)
                    paths.append(rc)
                break

    _add_pkg(root)
    pkgs_dir = root / ".lake" / "packages"
    if pkgs_dir.is_dir():
        for entry in sorted(pkgs_dir.iterdir()):
            if entry.is_dir():
                _add_pkg(entry)
    return paths


def collect_pool_shared_lib_dirs(pool_dir: Path) -> list[Path]:
    """Collect native `.so`/`.dylib` directories inside a warmed pool (if present)."""
    root = Path(pool_dir).resolve()
    dirs: list[Path] = []
    seen: set[Path] = set()

    def _check_pkg(pkg_root: Path) -> None:
        cand = pkg_root / ".lake" / "build" / "lib"
        if not cand.is_dir():
            return
        try:
            has_shared = any(
                f.name.endswith((".so", ".dylib"))
                for f in cand.iterdir()
                if f.is_file() or f.is_symlink()
            )
        except OSError:
            has_shared = False
        if has_shared:
            rc = cand.resolve()
            if rc not in seen:
                seen.add(rc)
                dirs.append(rc)

    _check_pkg(root)
    pkgs_dir = root / ".lake" / "packages"
    if pkgs_dir.is_dir():
        for entry in sorted(pkgs_dir.iterdir()):
            if entry.is_dir():
                _check_pkg(entry)
    return dirs


def _resolve_pool_lean_path_via_lake(pool_dir: Path, tc_dir: Path, timeout_s: float = 30.0) -> str:
    lake_bin = tc_dir / "bin" / "lake"
    if not lake_bin.is_file():
        return ""
    env = _build_env({"LEAN_SYSROOT": str(tc_dir)})
    env["PATH"] = os.pathsep.join([str(tc_dir / "bin"), env.get("PATH", "")])
    try:
        proc = subprocess.run(
            [str(lake_bin), "env", "printenv", "LEAN_PATH"],
            cwd=str(pool_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except Exception:
        pass
    return ""


def make_snapshot_key(
    *,
    lean_toolchain: str,
    mathlib_rev: str | None,
    header: str,
    lean_githash: str = "",
) -> str:
    """Content-addressed filename stem bound to schema, toolchain, githash, pool rev, and header."""
    tc_norm = normalize_toolchain_id(lean_toolchain)
    rev = (mathlib_rev or "").strip().lower()
    norm_hdr = normalize_snapshot_header(header)
    first_mod = norm_hdr.splitlines()[0].removeprefix("import ").strip()
    mod_slug = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in first_mod).strip("_")[:36] or "hdr"
    material = f"v{HEADER_SNAPSHOT_SCHEMA_VERSION}|{tc_norm}|{lean_githash.strip()}|{rev}|{norm_hdr}"
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]
    return f"{mod_slug}__{digest}"


def _snapshot_paths(snap_dir: Path, snap_key: str) -> tuple[Path, Path, Path]:
    base = Path(snap_dir).resolve()
    snap = base / f"{snap_key}.snap"
    return snap, Path(f"{snap}.deps"), base / f"{snap_key}.meta.json"


def _validate_snapshot_meta(
    meta: dict[str, Any],
    snap_path: Path,
    *,
    expected_toolchain: str | None = None,
    expected_mathlib_rev: str | None = None,
    expected_githash: str = "",
) -> bool:
    if not isinstance(meta, dict):
        return False
    if int(meta.get("schema_version") or 0) != HEADER_SNAPSHOT_SCHEMA_VERSION:
        return False
    if not snap_path.is_file():
        return False
    try:
        st_size = snap_path.stat().st_size
    except OSError:
        return False
    exp_size = int(meta.get("size_bytes") or 0)
    if st_size <= 0 or (exp_size > 0 and st_size != exp_size):
        return False
    exp_deps_size = int(meta.get("deps_size_bytes") or 0)
    if exp_deps_size > 0:
        deps_path = Path(f"{snap_path}.deps")
        if not deps_path.is_file():
            return False
        try:
            if deps_path.stat().st_size != exp_deps_size:
                return False
        except OSError:
            return False
    hdr = str(meta.get("header") or "")
    try:
        if normalize_snapshot_header(hdr) != hdr:
            return False
    except ValueError:
        return False
    if expected_toolchain:
        if normalize_toolchain_id(str(meta.get("lean_toolchain") or "")) != normalize_toolchain_id(expected_toolchain):
            return False
    if expected_mathlib_rev is not None:
        meta_rev = str(meta.get("mathlib_rev") or "").strip().lower()
        exp_rev = expected_mathlib_rev.strip().lower()
        if meta_rev != exp_rev:
            if not (exp_rev and len(exp_rev) >= 7 and meta_rev.startswith(exp_rev)):
                return False
    meta_gh = str(meta.get("lean_githash") or "").strip()
    if expected_githash and meta_gh and meta_gh != expected_githash:
        return False
    return True


def list_header_snapshot_records(
    snap_dir: Path,
    *,
    lean_toolchain: str | None = None,
    mathlib_rev: str | None = None,
    elan_home: str | None = None,
) -> list[dict[str, Any]]:
    """Return validated metadata records for all ready `.snap` files in `snap_dir`."""
    sdir = Path(snap_dir)
    if not sdir.is_dir():
        return []
    exp_gh = ""
    if lean_toolchain:
        tc_dir = resolve_toolchain_dir(elan_home, lean_toolchain)
        if tc_dir is not None:
            exp_gh = get_lean_githash(tc_dir)

    records: list[dict[str, Any]] = []
    for meta_path in sorted(sdir.glob("*.meta.json")):
        snap_key = meta_path.name[: -len(".meta.json")]
        snap_path = sdir / f"{snap_key}.snap"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not _validate_snapshot_meta(
            meta,
            snap_path,
            expected_toolchain=lean_toolchain,
            expected_mathlib_rev=mathlib_rev,
            expected_githash=exp_gh,
        ):
            continue
        rec = dict(meta)
        rec["snapshot_key"] = snap_key
        rec["snapshot_path"] = str(snap_path.resolve())
        records.append(rec)
    return records


def list_ready_header_snapshots(
    snap_dir: Path,
    *,
    lean_toolchain: str,
    mathlib_rev: str | None = None,
    elan_home: str | None = None,
) -> dict[str, Path]:
    """Return `{canonical_header_str: snap_path}` for every valid snapshot in `snap_dir`."""
    if not header_snapshots_enabled():
        return {}
    out: dict[str, Path] = {}
    for rec in list_header_snapshot_records(
        snap_dir,
        lean_toolchain=lean_toolchain,
        mathlib_rev=mathlib_rev,
        elan_home=elan_home,
    ):
        hdr = str(rec.get("header") or "")
        sp = Path(str(rec.get("snapshot_path") or ""))
        if hdr and sp.is_file():
            out[hdr] = sp
    return out


def match_snapshot_for_source(source_text: str, snapshots: dict[str, Path]) -> tuple[str, Path] | None:
    """Return `(canonical_header, snap_path)` iff `source_text` is a guaranteed exact `--incr-load` hit."""
    if not snapshots or not header_snapshots_enabled():
        return None
    hdr = extract_exact_byte0_header(source_text)
    if hdr is None:
        return None
    cand = snapshots.get(hdr)
    if cand is not None and cand.is_file():
        return hdr, cand
    return None


def build_header_snapshot(
    snap_dir: Path,
    *,
    header: str,
    lean_toolchain: str,
    mathlib_rev: str | None = None,
    pool_dir: Path | None = None,
    elan_home: str | None = None,
    timeout_s: float = 300.0,
    force: bool = False,
) -> dict[str, Any]:
    """Build and atomically store a read-only (`0444`) Lean 4.35+ `--incr-header-save` snapshot."""
    t0 = time.perf_counter()
    tc_norm = normalize_toolchain_id(lean_toolchain)
    rev_norm = (mathlib_rev or "").strip().lower()
    try:
        norm_hdr = normalize_snapshot_header(header)
    except ValueError as exc:
        return {
            "ok": False,
            "supported": True,
            "header": header,
            "lean_toolchain": tc_norm,
            "error": str(exc),
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }

    if not header_snapshots_enabled():
        return {
            "ok": False,
            "supported": False,
            "skipped": True,
            "header": norm_hdr,
            "lean_toolchain": tc_norm,
            "error": "header snapshots disabled via GIGALEAN_DISABLE_HEADER_SNAPSHOTS",
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }

    tc_dir = resolve_toolchain_dir(elan_home, tc_norm)
    if tc_dir is None:
        return {
            "ok": False,
            "supported": False,
            "header": norm_hdr,
            "lean_toolchain": tc_norm,
            "error": f"toolchain '{tc_norm}' not installed",
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }

    if not supports_header_snapshots(tc_norm, elan_home=elan_home):
        return {
            "ok": False,
            "supported": False,
            "skipped": True,
            "header": norm_hdr,
            "lean_toolchain": tc_norm,
            "error": f"toolchain '{tc_norm}' does not support --incr-header-save / --incr-load (requires Lean >= v4.35.0)",
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }

    githash = get_lean_githash(tc_dir)
    snap_key = make_snapshot_key(
        lean_toolchain=tc_norm,
        mathlib_rev=rev_norm or None,
        header=norm_hdr,
        lean_githash=githash,
    )
    out_dir = Path(snap_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    snap_path, snap_deps_path, meta_path = _snapshot_paths(out_dir, snap_key)

    lock_key = str(snap_path)
    with _BUILD_LOCKS_GUARD:
        lock = _BUILD_LOCKS.setdefault(lock_key, threading.Lock())

    with lock:
        if not force and meta_path.is_file() and snap_path.is_file():
            try:
                existing_meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if _validate_snapshot_meta(
                    existing_meta,
                    snap_path,
                    expected_toolchain=tc_norm,
                    expected_mathlib_rev=rev_norm,
                    expected_githash=githash,
                ):
                    return {
                        "ok": True,
                        "supported": True,
                        "cached": True,
                        "header": norm_hdr,
                        "lean_toolchain": tc_norm,
                        "mathlib_rev": rev_norm or None,
                        "snapshot_key": snap_key,
                        "snapshot_path": str(snap_path),
                        "size_bytes": snap_path.stat().st_size,
                        "deps_size_bytes": snap_deps_path.stat().st_size if snap_deps_path.is_file() else 0,
                        "elapsed_sec": round(time.perf_counter() - t0, 3),
                    }
            except Exception:
                pass

        lean_bin = tc_dir / "bin" / "lean"
        env = _build_env({"LEAN_SYSROOT": str(tc_dir)})
        env["PATH"] = os.pathsep.join([str(tc_dir / "bin"), env.get("PATH", "")])

        cwd = Path(pool_dir).resolve() if pool_dir is not None else out_dir
        lean_paths: list[str] = []
        if pool_dir is not None:
            lean_paths = [str(p) for p in collect_pool_lean_paths(pool_dir)]
            sh_dirs = [str(p) for p in collect_pool_shared_lib_dirs(pool_dir)]
            if sh_dirs:
                for lib_var in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
                    prev = env.get(lib_var, "")
                    env[lib_var] = os.pathsep.join([*sh_dirs, prev] if prev else sh_dirs)
        if lean_paths:
            env["LEAN_PATH"] = os.pathsep.join(lean_paths)

        tmp_snap = out_dir / f".{snap_key}.{os.getpid()}.{secrets.token_hex(4)}.snap.tmp"
        tmp_snap_deps = Path(f"{tmp_snap}.deps")
        tmp_meta = out_dir / f".{snap_key}.{os.getpid()}.{secrets.token_hex(4)}.meta.tmp"
        try:
            with tempfile.TemporaryDirectory(prefix="gigalean_hdr_save_") as td:
                hdr_file = Path(td) / "_Header.lean"
                hdr_file.write_text(norm_hdr, encoding="utf-8")

                def _run_save(run_env: dict[str, str]) -> subprocess.CompletedProcess[str]:
                    return subprocess.run(
                        [str(lean_bin), f"--incr-header-save={tmp_snap}", str(hdr_file)],
                        cwd=str(cwd),
                        env=run_env,
                        capture_output=True,
                        text=True,
                        timeout=timeout_s,
                    )

                proc = _run_save(env)
                combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
                # If pool has unusual build/packages layout, resolve LEAN_PATH via pinned `lake env` and retry once
                if proc.returncode != 0 and pool_dir is not None and "unknown module prefix" in combined:
                    lake_lp = _resolve_pool_lean_path_via_lake(Path(pool_dir), tc_dir)
                    if lake_lp and lake_lp != env.get("LEAN_PATH", ""):
                        for p_rm in (tmp_snap, tmp_snap_deps):
                            if p_rm.exists():
                                p_rm.unlink(missing_ok=True)
                        retry_env = dict(env)
                        retry_env["LEAN_PATH"] = lake_lp
                        proc = _run_save(retry_env)
                        combined = (proc.stderr or "") + "\n" + (proc.stdout or "")

            if proc.returncode != 0 or not tmp_snap.is_file() or tmp_snap.stat().st_size <= 0:
                detail = combined.strip()[-400:] or f"lean --incr-header-save exited with rc={proc.returncode}"
                return {
                    "ok": False,
                    "supported": True,
                    "cached": False,
                    "header": norm_hdr,
                    "lean_toolchain": tc_norm,
                    "mathlib_rev": rev_norm or None,
                    "snapshot_key": snap_key,
                    "error": detail,
                    "elapsed_sec": round(time.perf_counter() - t0, 3),
                }

            size_bytes = tmp_snap.stat().st_size
            deps_size_bytes = tmp_snap_deps.stat().st_size if tmp_snap_deps.is_file() else 0

            # Promote sidecar `.snap.deps` BEFORE `.snap` and `.meta.json` so readers never see a half-published snapshot
            if tmp_snap_deps.is_file():
                try:
                    os.chmod(tmp_snap_deps, 0o444)
                except OSError:
                    pass
                if snap_deps_path.exists():
                    try:
                        os.chmod(snap_deps_path, 0o644)
                    except OSError:
                        pass
                os.replace(tmp_snap_deps, snap_deps_path)

            try:
                os.chmod(tmp_snap, 0o444)
            except OSError:
                pass
            if snap_path.exists():
                try:
                    os.chmod(snap_path, 0o644)
                except OSError:
                    pass
            os.replace(tmp_snap, snap_path)

            build_sec = round(time.perf_counter() - t0, 3)
            meta_doc = {
                "schema_version": HEADER_SNAPSHOT_SCHEMA_VERSION,
                "snapshot_key": snap_key,
                "lean_toolchain": tc_norm,
                "lean_githash": githash,
                "mathlib_rev": rev_norm or None,
                "header": norm_hdr,
                "size_bytes": size_bytes,
                "deps_size_bytes": deps_size_bytes,
                "build_sec": build_sec,
                "created_at_utc": utcnow_iso(),
            }
            tmp_meta.write_text(json.dumps(meta_doc, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp_meta, meta_path)

            return {
                "ok": True,
                "supported": True,
                "cached": False,
                "header": norm_hdr,
                "lean_toolchain": tc_norm,
                "mathlib_rev": rev_norm or None,
                "snapshot_key": snap_key,
                "snapshot_path": str(snap_path),
                "size_bytes": size_bytes,
                "deps_size_bytes": deps_size_bytes,
                "elapsed_sec": build_sec,
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "supported": True,
                "cached": False,
                "header": norm_hdr,
                "lean_toolchain": tc_norm,
                "mathlib_rev": rev_norm or None,
                "snapshot_key": snap_key,
                "error": f"lean --incr-header-save timed out after {int(timeout_s)}s",
                "elapsed_sec": round(time.perf_counter() - t0, 3),
            }
        finally:
            for p in (tmp_snap, tmp_snap_deps, tmp_meta):
                if p.exists():
                    try:
                        os.chmod(p, 0o644)
                    except OSError:
                        pass
                    try:
                        p.unlink()
                    except OSError:
                        pass


def warm_pool_header_snapshots(
    pool_dir: Path,
    *,
    lean_toolchain: str,
    mathlib_rev: str | None,
    headers: Iterable[str] | None = None,
    elan_home: str | None = None,
    timeout_s: float = 300.0,
    force: bool = False,
) -> dict[str, Any]:
    """Warm default Mathlib header snapshots (`import Mathlib`, `import Mathlib.Tactic`) inside `pool_dir`."""
    t0 = time.perf_counter()
    tc_norm = normalize_toolchain_id(lean_toolchain)
    if not header_snapshots_enabled():
        return {"supported": False, "skipped": True, "reason": "disabled", "snapshots": [], "ready_count": 0}
    if not supports_header_snapshots(tc_norm, elan_home=elan_home):
        return {
            "supported": False,
            "skipped": True,
            "reason": f"toolchain '{tc_norm}' does not support --incr-header-save",
            "snapshots": [],
            "ready_count": 0,
        }

    hdr_list = list(headers) if headers is not None else list(configured_mathlib_snapshot_headers())
    sdir = pool_snapshots_dir(pool_dir)
    results: list[dict[str, Any]] = []
    for hdr in hdr_list:
        rem = max(30.0, timeout_s - (time.perf_counter() - t0))
        res = build_header_snapshot(
            sdir,
            header=hdr,
            lean_toolchain=tc_norm,
            mathlib_rev=mathlib_rev,
            pool_dir=pool_dir,
            elan_home=elan_home,
            timeout_s=rem,
            force=force,
        )
        results.append(res)
    ready_cnt = sum(1 for r in results if r.get("ok"))
    return {
        "supported": True,
        "skipped": False,
        "lean_toolchain": tc_norm,
        "mathlib_rev": (mathlib_rev or "").strip().lower() or None,
        "snapshots_dir": str(sdir),
        "ready_count": ready_cnt,
        "total_bytes": sum(int(r.get("size_bytes") or 0) for r in results if r.get("ok")),
        "snapshots": results,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


def warm_stdlib_header_snapshots(
    state_dir: Path,
    *,
    lean_toolchain: str,
    headers: Iterable[str] | None = None,
    elan_home: str | None = None,
    timeout_s: float = 120.0,
    force: bool = False,
) -> dict[str, Any]:
    """Warm stdlib header snapshots (`import Std`, `import Lean`) under `state_dir/header-snapshots/`."""
    t0 = time.perf_counter()
    tc_norm = normalize_toolchain_id(lean_toolchain)
    if not header_snapshots_enabled():
        return {"supported": False, "skipped": True, "reason": "disabled", "snapshots": [], "ready_count": 0}
    if not supports_header_snapshots(tc_norm, elan_home=elan_home):
        return {
            "supported": False,
            "skipped": True,
            "reason": f"toolchain '{tc_norm}' does not support --incr-header-save",
            "snapshots": [],
            "ready_count": 0,
        }

    hdr_list = list(headers) if headers is not None else list(configured_stdlib_snapshot_headers())
    sdir = stdlib_snapshots_dir(state_dir, tc_norm)
    results: list[dict[str, Any]] = []
    for hdr in hdr_list:
        rem = max(20.0, timeout_s - (time.perf_counter() - t0))
        res = build_header_snapshot(
            sdir,
            header=hdr,
            lean_toolchain=tc_norm,
            mathlib_rev=None,
            pool_dir=None,
            elan_home=elan_home,
            timeout_s=rem,
            force=force,
        )
        results.append(res)
    ready_cnt = sum(1 for r in results if r.get("ok"))
    return {
        "supported": True,
        "skipped": False,
        "lean_toolchain": tc_norm,
        "snapshots_dir": str(sdir),
        "ready_count": ready_cnt,
        "total_bytes": sum(int(r.get("size_bytes") or 0) for r in results if r.get("ok")),
        "snapshots": results,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


def _header_to_wrapper_key(header: str) -> str:
    """Convert canonical `'import A\\nimport B\\n'` -> `'import A;import B;'` for single-line POSIX `case`."""
    norm = normalize_snapshot_header(header)
    return ";".join(norm.splitlines()) + ";"


def write_snapshot_lean_wrapper(
    wrapper_path: Path,
    *,
    real_lean_path: str,
    real_sysroot: str,
    header_snapshots: dict[str, Path],
    stats_path: str | None = None,
) -> Path:
    """Generate a pure-POSIX `/bin/sh` `lean` wrapper that selectively injects `--incr-load=<snap>`.

    Safety & performance properties:
      - Zero external binaries invoked during header parsing (pure POSIX shell builtins).
      - All variables and untrusted filenames strictly double-quoted; zero `eval`.
      - Sets `LEAN_SYSROOT` back to `real_sysroot` before `exec`ing unmodified `real_lean_path`
        so ELF/Mach-O `$ORIGIN`/`@rpath` and `findSysroot` always match snapshot build time.
      - Never injects `--incr-load` on non-compile invocations (`--run`, `--deps`, `--print-*`,
        `--version`, `--incr-*`, etc.) or on files whose byte-0 header could miss.
    """
    case_lines: list[str] = []
    for raw_hdr, snap_p in sorted(header_snapshots.items()):
        try:
            key = _header_to_wrapper_key(raw_hdr)
        except ValueError:
            continue
        case_lines.append(f"      {shlex.quote(key)}) snap={shlex.quote(str(Path(snap_p).resolve()))} ;;")

    case_block = "\n".join(case_lines) if case_lines else "      '') snap='' ;;"
    stats_quoted = shlex.quote(stats_path) if stats_path else "''"

    script = f"""#!/bin/sh
REAL_LEAN={shlex.quote(real_lean_path)}
REAL_SYSROOT={shlex.quote(real_sysroot)}
STATS_FILE={stats_quoted}

skip=0
target=""
expect_val=0
for arg in "$@"; do
  if [ "$expect_val" -eq 1 ]; then
    expect_val=0
    continue
  fi
  case "$arg" in
    --run|--deps|--src-deps|--deps-json|--print-prefix|--print-libdir|--version|-v|--githash|--help|-h|--server|--worker|--stdin|--incr-load=*|--incr-header-save=*|--incr-save=*)
      skip=1
      break
      ;;
    -o|-i|-c|-b|-R|-D|-M|-T|-j|-E|--o|--i|--c|--bc|--root|--dir|--setup|--plugin|--load-dynlib|--trust|--threads|--memory|--timeout|--output|--ilean)
      expect_val=1
      ;;
    -*)
      ;;
    *.lean)
      if [ -n "$target" ]; then
        skip=1
        break
      fi
      target="$arg"
      ;;
  esac
done

if [ "$skip" -eq 0 ] && [ -n "$target" ] && [ -f "$target" ]; then
  cr=$(printf '\\r')
  hdr=""
  phase=0
  line_no=0
  ok=1
  while IFS= read -r raw_line || [ -n "$raw_line" ]; do
    line_no=$((line_no + 1))
    if [ "$line_no" -gt 64 ]; then
      ok=0
      break
    fi
    line=${{raw_line%"$cr"}}
    if [ "$phase" -eq 0 ]; then
      case "$line" in
        "import "*)
          rest=${{line#"import "}}
          case "$rest" in
            " "*|"	"*|"")
              ok=0
              break
              ;;
          esac
          while :; do
            case "$rest" in
              *" ") rest=${{rest%" "}} ;;
              *"	") rest=${{rest%"	"}} ;;
              *) break ;;
            esac
          done
          case "$rest" in
            *" "*|*"	"*|*"--"*|*"/-"*|"all"|"public"|"meta")
              ok=0
              break
              ;;
          esac
          hdr="${{hdr}}import ${{rest}};"
          ;;
        *)
          if [ -z "$hdr" ]; then
            ok=0
            break
          fi
          phase=1
          ;;
      esac
    fi
    if [ "$phase" -eq 1 ]; then
      trimmed="$line"
      while :; do
        case "$trimmed" in
          " "*) trimmed=${{trimmed#" "}} ;;
          "	"*) trimmed=${{trimmed#"	"}} ;;
          *) break ;;
        esac
      done
      case "$trimmed" in
        ""|"--"*)
          ;;
        "/-!"*|"/--"*)
          break
          ;;
        "/-"*)
          ok=0
          break
          ;;
        "import "*|"import"|"import	"*|"public "*|"meta "*|"prelude"|"prelude "*|"module"|"module "*)
          ok=0
          break
          ;;
        *)
          break
          ;;
      esac
    fi
  done < "$target"

  if [ "$ok" -eq 1 ] && [ -n "$hdr" ]; then
    snap=""
    case "$hdr" in
{case_block}
    esac
    if [ -n "$snap" ] && [ -r "$snap" ] && [ -r "${{snap}}.deps" ]; then
      if [ -n "$STATS_FILE" ]; then
        printf 'H\\n' >> "$STATS_FILE" 2>/dev/null || true
      fi
      LEAN_SYSROOT="$REAL_SYSROOT" exec "$REAL_LEAN" "--incr-load=$snap" "$@"
    fi
  fi
  if [ -n "$STATS_FILE" ]; then
    printf 'M\\n' >> "$STATS_FILE" 2>/dev/null || true
  fi
fi

LEAN_SYSROOT="$REAL_SYSROOT" exec "$REAL_LEAN" "$@"
"""
    wp = Path(wrapper_path)
    wp.parent.mkdir(parents=True, exist_ok=True)
    wp.write_text(script, encoding="utf-8")
    os.chmod(wp, 0o755)
    return wp


def build_sysroot_overlay(
    tc_dir: Path,
    overlay_dir: Path,
    *,
    header_snapshots: dict[str, Path],
    stats_path: str | None = None,
) -> Path:
    """Create a lightweight ephemeral Lean sysroot overlay so `lake build` routes `lean` through our wrapper.

    Because `lake` resolves `lean` relative to `dirname(dirname(realpath(argv[0])))`,
    we copy/hardlink the tiny (~50 KB) `lake` stub binary into `<overlay>/bin/lake`,
    symlink `lib/`, `include/`, `share/`, and all other `bin/*` binaries to `<tc_dir>`,
    and install the snapshot wrapper at `<overlay>/bin/lean` which `exec`s unmodified
    `<tc_dir>/bin/lean` (preserving ELF/Mach-O rpaths and `LEAN_SYSROOT` completely).
    """
    src_tc = Path(tc_dir).resolve()
    ov = Path(overlay_dir).resolve()
    ov_bin = ov / "bin"
    ov_bin.mkdir(parents=True, exist_ok=True)

    for entry in sorted((src_tc / "bin").iterdir()):
        dst = ov_bin / entry.name
        if entry.name == "lean":
            continue
        if entry.name == "lake":
            try:
                os.link(entry, dst)
            except OSError:
                shutil.copy2(entry, dst)
                os.chmod(dst, 0o755)
        else:
            os.symlink(entry, dst)

    for sub in ("lib", "include", "share"):
        src_sub = src_tc / sub
        if src_sub.exists():
            os.symlink(src_sub, ov / sub)

    write_snapshot_lean_wrapper(
        ov_bin / "lean",
        real_lean_path=str(src_tc / "bin" / "lean"),
        real_sysroot=str(src_tc),
        header_snapshots=header_snapshots,
        stats_path=stats_path,
    )
    return ov


def read_snapshot_wrapper_stats(stats_file: Path) -> dict[str, int]:
    """Read atomic `H`/`M` counters written by the snapshot `lean` wrapper."""
    sp = Path(stats_file)
    if not sp.is_file():
        return {"hits": 0, "misses": 0}
    try:
        lines = sp.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"hits": 0, "misses": 0}
    hits = sum(1 for ln in lines if ln.strip() == "H")
    misses = sum(1 for ln in lines if ln.strip() == "M")
    return {"hits": hits, "misses": misses}
