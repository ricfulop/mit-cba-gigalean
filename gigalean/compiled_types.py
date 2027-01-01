"""Local compiled `.olean` elaborated-type index & query engine for GigaLean.

Closes the elaboration gap beyond external Mathlib Loogle:
- Extracts kernel-elaborated types, stripped conclusions, and exact kernel constant
  dependencies (`Expr.getUsedConstants`) from ANY compiled Lean 4 `.olean` library
  (Lean core `Init`/`Std`/`Lean`, Mathlib, Batteries, Physlib, FLT, community Lake
  projects, and T0-verified proof submissions) via `scripts/extract_olean_types.lean`.
- Stores records in an immutable-read-compatible SQLite sidecar (`compiled_types.db`)
  with:
    1. `compiled_decls` (full elaborated types, conclusions, metadata, canonical sig hash)
    2. `compiled_const_deps` (inverted B-tree index mapping kernel constants like `Nat.gcd`
       or `Finset.sum` to declaration IDs, resolving dot notation, coercions, and macros)
    3. `compiled_fts` (FTS5 index over name, elaborated_type, conclusion, const_deps)
- Serves lock-free read-only queries (`type_match_mode = "elaborated_olean"`) and
  O(log N) `elaborated_type` hydration for `get_decl`.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

from .common import utcnow_iso
from .dedup import (
    LEAN_ALIAS_MAP,
    decl_sig_fingerprint,
    deduplicate_decl_hits,
    normalize_lean_aliases,
)
from .snapshot import ReadOnlySQLitePool, extract_conclusion_head, lean_version_matches, open_readonly_sqlite

COMPILED_SCHEMA_VERSION = "1"
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_'.]*")
_STOP_CONSTANTS = frozenset(
    {
        "Prop",
        "Type",
        "Sort",
        "True",
        "False",
        "fun",
        "let",
        "in",
        "by",
        "if",
        "then",
        "else",
        "match",
        "with",
        "forall",
        "exists",
    }
)


class _PathLockState:
    __slots__ = ("lock", "depth")

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.depth = 0


_COMPILED_DB_LOCKS_GUARD = threading.Lock()
_COMPILED_DB_LOCKS: dict[Path, _PathLockState] = {}


@contextlib.contextmanager
def _compiled_db_write_lock(db_path: Path) -> Iterator[None]:
    """Serialize multithreaded and multi-process writes to `compiled_types.db` (re-entrant)."""
    target = Path(db_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with _COMPILED_DB_LOCKS_GUARD:
        state = _COMPILED_DB_LOCKS.get(target)
        if state is None:
            state = _PathLockState()
            _COMPILED_DB_LOCKS[target] = state
    lock_file = target.parent / f".{target.name}.lock"
    with state.lock:
        if state.depth > 0 or fcntl is None:
            state.depth += 1
            try:
                yield
            finally:
                state.depth -= 1
            return
        with lock_file.open("a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            state.depth = 1
            try:
                yield
            finally:
                state.depth = 0
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass


def _short_name(name: str) -> str:
    s = (name or "").rstrip(".")
    return s.rsplit(".", 1)[-1] if "." in s else s


def _module_to_rel_path(module: str) -> str:
    m = (module or "").strip()
    if not m:
        return ""
    return m.replace(".", "/") + ".lean"


def find_lean_binary_and_sysroot(toolchain: str | None = None) -> tuple[Path | None, Path | None]:
    """Locate a usable `lean` executable and its sysroot directory across elan and PATH."""
    env_bin = (os.environ.get("GIGALEAN_LEAN_BIN") or "").strip()
    if env_bin:
        p = Path(env_bin).expanduser().resolve()
        if p.is_file() and os.access(p, os.X_OK):
            return p, p.parent.parent

    # Check elan toolchain directories (preferring requested toolchain, then newest v4.*)
    elan_roots: list[Path] = []
    if os.environ.get("ELAN_HOME"):
        elan_roots.append(Path(os.environ["ELAN_HOME"]).expanduser())
    elan_roots.extend([Path("/mnt/gigalean-data/elan"), Path.home() / ".elan"])

    wanted_norm = ""
    if toolchain:
        wanted_norm = (
            toolchain.strip()
            .replace("/", "--")
            .replace(":", "---")
        )

    candidates: list[Path] = []
    for root in elan_roots:
        tc_dir = root / "toolchains"
        if not tc_dir.is_dir():
            continue
        for entry in sorted(tc_dir.iterdir(), reverse=True):
            lean_exe = entry / "bin" / "lean"
            if lean_exe.is_file() and os.access(lean_exe, os.X_OK):
                if wanted_norm and wanted_norm in entry.name:
                    return lean_exe.resolve(), entry.resolve()
                candidates.append(entry.resolve())

    if candidates:
        best = candidates[0]
        return (best / "bin" / "lean").resolve(), best

    found = shutil.which("lean")
    if found:
        p = Path(found).resolve()
        try:
            proc = subprocess.run([str(p), "--print-prefix"], capture_output=True, text=True, timeout=5.0)
            if proc.returncode == 0 and proc.stdout.strip():
                return p, Path(proc.stdout.strip()).resolve()
        except Exception:
            pass
        return p, p.parent.parent
    return None, None


def extract_olean_records(
    modules: list[str],
    *,
    repo: str = "",
    commit_sha: str = "",
    toolchain: str = "",
    search_paths: list[Path | str] | None = None,
    include_deps: bool = False,
    include_internal: bool = False,
    max_decls: int = 0,
    lean_bin: Path | str | None = None,
    sysroot: Path | str | None = None,
    extractor_script: Path | None = None,
    timeout_sec: float = 180.0,
) -> list[dict[str, Any]]:
    """Run `scripts/extract_olean_types.lean` on compiled `.olean` modules and parse JSONL records."""
    if not modules:
        return []
    script = extractor_script or (Path(__file__).resolve().parent.parent / "scripts" / "extract_olean_types.lean")
    if not script.is_file():
        raise FileNotFoundError(f"Extractor Lean script not found: {script}")

    if lean_bin is not None:
        lbin = Path(lean_bin).expanduser().resolve()
        sroot = Path(sysroot).expanduser().resolve() if sysroot else lbin.parent.parent
    else:
        lbin_opt, sroot_opt = find_lean_binary_and_sysroot(toolchain or None)
        if lbin_opt is None:
            raise RuntimeError("No Lean 4 binary found (checked GIGALEAN_LEAN_BIN, ELAN_HOME, ~/.elan, PATH).")
        lbin = lbin_opt
        sroot = Path(sysroot).expanduser().resolve() if sysroot else sroot_opt

    cmd: list[str] = [str(lbin), "--run", str(script), "--"]
    if sroot is not None:
        cmd.extend(["--sysroot", str(sroot)])
    for sp in search_paths or []:
        cmd.extend(["--search-path", str(Path(sp).resolve())])
    for mod in modules:
        cmd.extend(["--module", str(mod).strip()])
    if repo:
        cmd.extend(["--repo", repo])
    if commit_sha:
        cmd.extend(["--commit", commit_sha])
    if toolchain:
        cmd.extend(["--toolchain", toolchain])
    if include_deps:
        cmd.append("--include-deps")
    if include_internal:
        cmd.append("--include-internal")
    if max_decls > 0:
        cmd.extend(["--max-decls", str(int(max_decls))])

    env = dict(os.environ)
    bin_dir = str(lbin.parent)
    env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        env=env,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:800]
        raise RuntimeError(f"extract_olean_types.lean failed (exit {proc.returncode}): {detail}")

    records: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        s = line.strip()
        if not s or not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict) and obj.get("name"):
                records.append(obj)
        except json.JSONDecodeError:
            continue
    return records


def _manifest_pkg_rev(lake_dir: Path, package_name: str) -> str:
    manifest_p = lake_dir / "lake-manifest.json"
    if not manifest_p.is_file():
        return ""
    try:
        doc = json.loads(manifest_p.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return ""
    target = package_name.strip().lower()
    for raw in doc.get("packages") or []:
        if not isinstance(raw, dict):
            continue
        pkg = raw.get("git") if isinstance(raw.get("git"), dict) else raw
        if not isinstance(pkg, dict):
            continue
        name = str(pkg.get("name") or raw.get("name") or "").strip().lower()
        if name == target:
            rev = str(pkg.get("rev") or "").strip()
            if rev:
                return rev
    return ""


def _lake_lib_dir(pkg_root: Path) -> Path | None:
    for rel in (Path(".lake") / "build" / "lib" / "lean", Path(".lake") / "build" / "lib"):
        cand = pkg_root / rel
        if cand.is_dir():
            return cand
    return None


def discover_lake_olean_modules(
    lake_dir: Path | str,
    *,
    package_name: str | None = None,
    module_prefix: str | None = None,
) -> tuple[list[Path], list[str], str, str]:
    """Discover `.olean` search paths, modules, toolchain, and git SHA for a built Lake project or package.

    When `package_name` is set (e.g. `"cslib"`), extracts target `.olean` modules from
    `<lake_dir>/.lake/packages/<package_name>` while including the root project and ALL
    sibling `.lake/packages/*` build libs in `search_paths` so transitive Mathlib/Batteries
    imports resolve cleanly during `Lean.importModules`.
    """
    lake_root = Path(lake_dir).resolve()
    search_paths: list[Path] = []
    seen_sp: set[Path] = set()

    def _add_sp(p: Path | None) -> None:
        if p is None or not p.is_dir():
            return
        rp = p.resolve()
        if rp not in seen_sp:
            seen_sp.add(rp)
            search_paths.append(rp)

    root_lib = _lake_lib_dir(lake_root)
    _add_sp(root_lib)

    pkg_dir = lake_root / ".lake" / "packages"
    pkg_roots: dict[str, Path] = {}
    if pkg_dir.is_dir():
        for pkg in sorted(pkg_dir.iterdir()):
            real_pkg = pkg.resolve() if pkg.is_symlink() else pkg
            if not real_pkg.is_dir():
                continue
            pkg_roots[pkg.name.lower()] = real_pkg
            _add_sp(_lake_lib_dir(real_pkg))

    target_root = lake_root
    target_lib = root_lib
    if package_name:
        wanted = package_name.strip().lower()
        found_pkg = pkg_roots.get(wanted)
        if found_pkg is not None:
            target_root = found_pkg
            target_lib = _lake_lib_dir(found_pkg)
        else:
            target_lib = None

    prefix_norm = (module_prefix or "").strip().strip(".")
    modules: list[str] = []
    if target_lib is not None and target_lib.is_dir():
        for olean in sorted(target_lib.rglob("*.olean")):
            rel = olean.relative_to(target_lib).with_suffix("")
            mod = ".".join(rel.parts)
            if not mod:
                continue
            if prefix_norm and not (mod == prefix_norm or mod.startswith(prefix_norm + ".")):
                continue
            modules.append(mod)

    toolchain = ""
    for tc_cand in (lake_root / "lean-toolchain", target_root / "lean-toolchain"):
        if tc_cand.is_file():
            toolchain = tc_cand.read_text(encoding="utf-8", errors="replace").strip()
            if toolchain:
                break

    commit_sha = ""
    try:
        proc = subprocess.run(
            ["git", "-C", str(target_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        if proc.returncode == 0:
            commit_sha = proc.stdout.strip()
    except Exception:
        pass
    if not commit_sha and package_name:
        commit_sha = _manifest_pkg_rev(lake_root, package_name)

    return search_paths, modules, toolchain, commit_sha


def index_cslib_pool_compiled_types(
    pool_dir: Path | str,
    output_db: Path | str,
    *,
    repo: str = "leanprover/cslib",
    commit_sha: str = "",
    toolchain: str = "",
    modules: list[str] | None = None,
    module_prefix: str = "Cslib",
    append: bool = True,
    include_deps: bool = False,
    include_internal: bool = False,
    max_decls: int = 0,
    batch_size: int = 32,
    lean_bin: Path | str | None = None,
    sysroot: Path | str | None = None,
    timeout_sec: float = 300.0,
) -> dict[str, Any]:
    """Extract elaborated kernel types from a built CSLib `.olean` pool (or cslib-using Lake project) into `compiled_types.db`."""
    pool_root = Path(pool_dir).resolve()
    if not pool_root.is_dir():
        return {"ok": False, "error": f"CSLib pool directory not found: {pool_root}", "pool_dir": str(pool_root)}

    # Auto-detect standalone leanprover/cslib pool vs downstream project with `.lake/packages/cslib`.
    sp, discovered_mods, detected_tc, detected_sha = discover_lake_olean_modules(
        pool_root,
        package_name=None,
        module_prefix=module_prefix,
    )
    if not discovered_mods:
        sp, discovered_mods, detected_tc, detected_sha = discover_lake_olean_modules(
            pool_root,
            package_name="cslib",
            module_prefix=module_prefix,
        )

    target_mods = [str(m).strip() for m in modules if str(m).strip()] if modules else discovered_mods
    if not target_mods:
        return {
            "ok": False,
            "error": f"No compiled `{module_prefix}` .olean modules found under {pool_root}",
            "pool_dir": str(pool_root),
        }

    eff_tc = (toolchain or detected_tc).strip()
    eff_sha = (commit_sha or detected_sha).strip()
    if not eff_tc:
        _, detected_sr = find_lean_binary_and_sysroot()
        if detected_sr is not None:
            eff_tc = detected_sr.name.replace("---", ":").replace("--", "/")

    records: list[dict[str, Any]] = []
    step = max(1, int(batch_size))
    remaining_cap = int(max_decls) if max_decls > 0 else 0
    for off in range(0, len(target_mods), step):
        chunk = target_mods[off : off + step]
        chunk_max = remaining_cap if max_decls > 0 else 0
        extracted = extract_olean_records(
            chunk,
            repo=repo,
            commit_sha=eff_sha,
            toolchain=eff_tc,
            search_paths=sp,
            include_deps=include_deps,
            include_internal=include_internal,
            max_decls=chunk_max,
            lean_bin=lean_bin,
            sysroot=sysroot,
            timeout_sec=timeout_sec,
        )
        records.extend(extracted)
        if max_decls > 0:
            remaining_cap = max(0, remaining_cap - len(extracted))
            if remaining_cap == 0:
                break

    if not records:
        return {
            "ok": False,
            "error": f"Extracted 0 declarations from {len(target_mods)} CSLib module(s) in {pool_root}",
            "pool_dir": str(pool_root),
            "modules_scanned": len(target_mods),
        }

    out_path = Path(output_db).resolve()
    with _compiled_db_write_lock(out_path):
        if append and out_path.is_file():
            meta = upsert_compiled_records(out_path, records)
        else:
            meta = build_compiled_types_db(out_path, records)
    return {
        "ok": True,
        "output": str(out_path),
        "pool_dir": str(pool_root),
        "repo": repo,
        "commit_sha": eff_sha,
        "toolchain": eff_tc,
        "modules_extracted": len(target_mods),
        "extracted_decls": len(records),
        **meta,
    }


def index_ready_cslib_pools(
    t0_db_path: Path | str,
    pools_dir: Path | str,
    output_db: Path | str,
    *,
    append: bool = True,
    module_prefix: str = "Cslib",
    batch_size: int = 32,
    max_decls: int = 0,
    lean_bin: Path | str | None = None,
    sysroot: Path | str | None = None,
    timeout_sec: float = 300.0,
) -> dict[str, Any]:
    """Sweep all ready pre-warmed CSLib `.olean` pools registered in `t0_receipts.db` into `compiled_types.db`."""
    from .t0_corpus import list_base_pools

    t0_p = Path(t0_db_path)
    out_p = Path(output_db).resolve()
    results: list[dict[str, Any]] = []
    seen_dirs: set[Path] = set()
    first = True

    ready_db_pools: list[dict[str, Any]] = []
    if t0_p.is_file():
        for pool in list_base_pools(t0_p):
            raw_dir = str(pool.get("pool_dir") or "").strip()
            if raw_dir:
                try:
                    # Record ALL DB-known pool dirs (including failed/warming) so FS fallback never indexes them.
                    seen_dirs.add(Path(raw_dir).resolve())
                except OSError:
                    pass
            if str(pool.get("status") or "") != "ready":
                continue
            is_cslib = str(pool.get("pool_kind") or "") == "cslib" or bool(pool.get("cslib_rev"))
            if not is_cslib or not raw_dir:
                continue
            pdir = Path(raw_dir).resolve()
            if not pdir.is_dir():
                continue
            ready_db_pools.append(pool)

    # Collect fallback filesystem `<toolchain>__cslib_<rev>__<hash>` dirs not tracked in SQLite first
    # so DB-registered ready pools (sorted oldest -> newest) always take precedence on overlapping decls.
    fs_fallback_dirs: list[Path] = []
    p_root = Path(pools_dir).resolve()
    if p_root.is_dir():
        for entry in sorted(p_root.iterdir()):
            if not entry.is_dir() or "__cslib_" not in entry.name or entry.name.startswith(".tmp_"):
                continue
            rp = entry.resolve()
            if rp in seen_dirs or not (rp / ".lake" / "build").is_dir():
                continue
            seen_dirs.add(rp)
            fs_fallback_dirs.append(rp)
    fs_fallback_dirs.sort(key=lambda p: (p.stat().st_mtime if p.exists() else 0.0, p.name))

    for rp in fs_fallback_dirs:
        try:
            res = index_cslib_pool_compiled_types(
                rp,
                out_p,
                module_prefix=module_prefix,
                append=(append or not first),
                batch_size=batch_size,
                max_decls=max_decls,
                lean_bin=lean_bin,
                sysroot=sysroot,
                timeout_sec=timeout_sec,
            )
        except Exception as exc:
            res = {"ok": False, "pool_dir": str(rp), "error": str(exc)[:300]}
        results.append(res)
        if res.get("ok"):
            first = False

    # Sort DB-registered ready pools oldest -> newest so freshest CSLib pool executes last and wins upserts.
    ready_db_pools.sort(
        key=lambda p: (
            str(p.get("last_used_at_utc") or ""),
            str(p.get("warmed_at_utc") or ""),
            str(p.get("pool_key") or ""),
        )
    )

    processed_ready: set[Path] = set()
    for pool in ready_db_pools:
        pdir = Path(str(pool.get("pool_dir") or "")).resolve()
        if pdir in processed_ready:
            continue
        processed_ready.add(pdir)
        try:
            res = index_cslib_pool_compiled_types(
                pdir,
                out_p,
                commit_sha=str(pool.get("cslib_rev") or ""),
                toolchain=str(pool.get("lean_toolchain") or ""),
                module_prefix=module_prefix,
                append=(append or not first),
                batch_size=batch_size,
                max_decls=max_decls,
                lean_bin=lean_bin,
                sysroot=sysroot,
                timeout_sec=timeout_sec,
            )
        except Exception as exc:
            res = {"ok": False, "pool_dir": str(pdir), "error": str(exc)[:300]}
        results.append(res)
        if res.get("ok"):
            first = False

    succeeded = [r for r in results if r.get("ok")]
    return {
        "ok": bool(succeeded) or not results,
        "output": str(out_p),
        "pools_found": len(results),
        "pools_indexed": len(succeeded),
        "total_extracted_decls": sum(int(r.get("extracted_decls") or 0) for r in succeeded),
        "results": results,
    }


def _init_compiled_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS compiled_decls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo TEXT NOT NULL,
            module TEXT NOT NULL,
            path TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL,
            short_name TEXT NOT NULL,
            kind TEXT NOT NULL,
            elaborated_type TEXT NOT NULL,
            conclusion TEXT NOT NULL,
            conclusion_head TEXT NOT NULL,
            const_deps_json TEXT NOT NULL,
            conclusion_const_deps_json TEXT NOT NULL,
            binder_arity INTEGER NOT NULL DEFAULT 0,
            is_prop INTEGER NOT NULL DEFAULT 0,
            is_private INTEGER NOT NULL DEFAULT 0,
            sorry_free INTEGER NOT NULL DEFAULT 1,
            commit_sha TEXT NOT NULL DEFAULT '',
            toolchain TEXT NOT NULL DEFAULT '',
            canonical_sig_hash TEXT NOT NULL DEFAULT '',
            UNIQUE(repo, module, name)
        );

        CREATE TABLE IF NOT EXISTS compiled_const_deps (
            const_name TEXT NOT NULL,
            short_const TEXT NOT NULL,
            in_conclusion INTEGER NOT NULL DEFAULT 0,
            decl_id INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_cdecl_name ON compiled_decls(name);
        CREATE INDEX IF NOT EXISTS idx_cdecl_short ON compiled_decls(short_name);
        CREATE INDEX IF NOT EXISTS idx_cdecl_repo_name ON compiled_decls(repo, name);
        CREATE INDEX IF NOT EXISTS idx_cdecl_concl_head ON compiled_decls(conclusion_head);
        CREATE INDEX IF NOT EXISTS idx_cdecl_sig_hash ON compiled_decls(canonical_sig_hash);

        CREATE INDEX IF NOT EXISTS idx_cdeps_const ON compiled_const_deps(const_name, in_conclusion, decl_id);
        CREATE INDEX IF NOT EXISTS idx_cdeps_short ON compiled_const_deps(short_const, in_conclusion, decl_id);
        CREATE INDEX IF NOT EXISTS idx_cdeps_decl ON compiled_const_deps(decl_id);

        CREATE VIRTUAL TABLE IF NOT EXISTS compiled_fts USING fts5(
            name,
            elaborated_type,
            conclusion,
            const_deps,
            repo,
            module,
            tokenize = "unicode61 tokenchars '_'''"
        );
        """
    )


def _normalize_record(rec: Mapping[str, Any]) -> dict[str, Any] | None:
    name = str(rec.get("name") or "").strip()
    elab = str(rec.get("elaborated_type") or rec.get("type_sig") or "").strip()
    if not name or not elab:
        return None
    repo = str(rec.get("repo") or "").strip()
    module = str(rec.get("module") or "").strip()
    path = str(rec.get("path") or _module_to_rel_path(module)).strip()
    short_n = str(rec.get("short_name") or _short_name(name)).strip()
    kind = str(rec.get("kind") or "theorem").strip()
    concl = str(rec.get("conclusion") or elab).strip()
    concl_head = str(rec.get("conclusion_head") or extract_conclusion_head(concl)).strip()

    raw_deps = rec.get("const_deps") or []
    deps = sorted({str(c).strip() for c in raw_deps if str(c).strip()})
    raw_cdeps = rec.get("conclusion_const_deps") or []
    cdeps = sorted({str(c).strip() for c in raw_cdeps if str(c).strip()})
    if not cdeps and deps:
        cdeps = [c for c in deps if _short_name(c) in concl or c in concl]

    sig_hash = str(rec.get("canonical_sig_hash") or decl_sig_fingerprint(kind, elab, concl))
    return {
        "repo": repo,
        "module": module,
        "path": path,
        "name": name,
        "short_name": short_n,
        "kind": kind,
        "elaborated_type": elab,
        "conclusion": concl,
        "conclusion_head": concl_head,
        "const_deps": deps,
        "conclusion_const_deps": cdeps,
        "binder_arity": int(rec.get("binder_arity") or 0),
        "is_prop": 1 if rec.get("is_prop", kind == "theorem") else 0,
        "is_private": 1 if rec.get("is_private", False) else 0,
        "sorry_free": 1 if rec.get("sorry_free", True) else 0,
        "commit_sha": str(rec.get("commit_sha") or "").strip(),
        "toolchain": str(rec.get("toolchain") or "").strip(),
        "canonical_sig_hash": sig_hash,
    }


def _refresh_meta(conn: sqlite3.Connection) -> dict[str, Any]:
    decl_count = int(conn.execute("SELECT COUNT(*) FROM compiled_decls").fetchone()[0])
    repos = [r[0] for r in conn.execute("SELECT DISTINCT repo FROM compiled_decls WHERE repo != '' ORDER BY repo").fetchall()]
    toolchains = [
        r[0] for r in conn.execute("SELECT DISTINCT toolchain FROM compiled_decls WHERE toolchain != '' ORDER BY toolchain").fetchall()
    ]
    built_at = utcnow_iso()
    meta_rows = {
        "schema_version": COMPILED_SCHEMA_VERSION,
        "built_at_utc": built_at,
        "decl_count": str(decl_count),
        "repo_count": str(len(repos)),
        "repos_json": json.dumps(repos),
        "toolchains_json": json.dumps(toolchains),
    }
    conn.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", list(meta_rows.items()))
    return {
        "schema_version": COMPILED_SCHEMA_VERSION,
        "built_at_utc": built_at,
        "decl_count": decl_count,
        "repo_count": len(repos),
        "repos": repos,
        "toolchains": toolchains,
    }


def upsert_compiled_records(db_path: Path | str, records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Create or incrementally upsert elaborated `.olean` declaration records into `compiled_types.db`."""
    target = Path(db_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with _compiled_db_write_lock(target):
        conn = sqlite3.connect(str(target), timeout=30.0)
        try:
            conn.execute("PRAGMA journal_mode = DELETE;")
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute("PRAGMA temp_store = MEMORY;")
            _init_compiled_schema(conn)

            upserted = 0
            with conn:
                for raw in records:
                    rec = _normalize_record(raw)
                    if rec is None:
                        continue
                    existing = conn.execute(
                        "SELECT id FROM compiled_decls WHERE repo = ? AND module = ? AND name = ?",
                        (rec["repo"], rec["module"], rec["name"]),
                    ).fetchone()
                    if existing is not None:
                        decl_id = int(existing[0])
                        conn.execute(
                            """
                            UPDATE compiled_decls
                            SET path = ?, short_name = ?, kind = ?, elaborated_type = ?, conclusion = ?,
                                conclusion_head = ?, const_deps_json = ?, conclusion_const_deps_json = ?,
                                binder_arity = ?, is_prop = ?, is_private = ?, sorry_free = ?,
                                commit_sha = ?, toolchain = ?, canonical_sig_hash = ?
                            WHERE id = ?
                            """,
                            (
                                rec["path"],
                                rec["short_name"],
                                rec["kind"],
                                rec["elaborated_type"],
                                rec["conclusion"],
                                rec["conclusion_head"],
                                json.dumps(rec["const_deps"], ensure_ascii=False),
                                json.dumps(rec["conclusion_const_deps"], ensure_ascii=False),
                                rec["binder_arity"],
                                rec["is_prop"],
                                rec["is_private"],
                                rec["sorry_free"],
                                rec["commit_sha"],
                                rec["toolchain"],
                                rec["canonical_sig_hash"],
                                decl_id,
                            ),
                        )
                        conn.execute("DELETE FROM compiled_const_deps WHERE decl_id = ?", (decl_id,))
                        conn.execute("DELETE FROM compiled_fts WHERE rowid = ?", (decl_id,))
                    else:
                        cur = conn.execute(
                            """
                            INSERT INTO compiled_decls (
                                repo, module, path, name, short_name, kind, elaborated_type,
                                conclusion, conclusion_head, const_deps_json, conclusion_const_deps_json,
                                binder_arity, is_prop, is_private, sorry_free, commit_sha, toolchain, canonical_sig_hash
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                rec["repo"],
                                rec["module"],
                                rec["path"],
                                rec["name"],
                                rec["short_name"],
                                rec["kind"],
                                rec["elaborated_type"],
                                rec["conclusion"],
                                rec["conclusion_head"],
                                json.dumps(rec["const_deps"], ensure_ascii=False),
                                json.dumps(rec["conclusion_const_deps"], ensure_ascii=False),
                                rec["binder_arity"],
                                rec["is_prop"],
                                rec["is_private"],
                                rec["sorry_free"],
                                rec["commit_sha"],
                                rec["toolchain"],
                                rec["canonical_sig_hash"],
                            ),
                        )
                        decl_id = int(cur.lastrowid)

                    cdep_set = set(rec["conclusion_const_deps"])
                    all_deps = sorted(set(rec["const_deps"]) | cdep_set)
                    if all_deps:
                        conn.executemany(
                            "INSERT INTO compiled_const_deps (const_name, short_const, in_conclusion, decl_id) VALUES (?, ?, ?, ?)",
                            [
                                (c, _short_name(c), 1 if c in cdep_set else 0, decl_id)
                                for c in all_deps
                            ],
                        )
                    conn.execute(
                        "INSERT INTO compiled_fts(rowid, name, elaborated_type, conclusion, const_deps, repo, module) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            decl_id,
                            rec["name"],
                            rec["elaborated_type"],
                            rec["conclusion"],
                            " ".join(all_deps),
                            rec["repo"],
                            rec["module"],
                        ),
                    )
                    upserted += 1

                meta = _refresh_meta(conn)
                meta["upserted"] = upserted
                return meta
        finally:
            conn.close()


def build_compiled_types_db(output_db: Path | str, records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Atomically build a clean, immutable-read-ready `compiled_types.db` from an iterable of records."""
    target = Path(output_db).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with _compiled_db_write_lock(target):
        fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
        os.close(fd)
        tmp_db = Path(tmp_name)
        try:
            meta = upsert_compiled_records(tmp_db, records)
            conn = sqlite3.connect(str(tmp_db), timeout=30.0)
            try:
                conn.execute("INSERT INTO compiled_fts(compiled_fts) VALUES ('optimize');")
                conn.execute("ANALYZE;")
                conn.commit()
            finally:
                conn.close()
            os.replace(tmp_db, target)
            return meta
        finally:
            if tmp_db.exists():
                try:
                    tmp_db.unlink()
                except OSError:
                    pass


def iter_jsonl_records(paths: Iterable[Path | str]) -> Iterator[dict[str, Any]]:
    for p in paths:
        with Path(p).open("r", encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                    if isinstance(obj, dict):
                        yield obj
                except json.JSONDecodeError:
                    continue


_OP_KERNEL_CONSTANTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("++", ("HAppend.hAppend", "Append.append", "List.append", "Array.append")),
    ("+", ("HAdd.hAdd", "Add.add", "Nat.add", "Int.add")),
    ("*", ("HMul.hMul", "Mul.mul", "Nat.mul", "Int.mul")),
    ("/", ("HDiv.hDiv", "Div.div", "Nat.div", "Int.div")),
    ("%", ("HMod.hMod", "Mod.mod", "Nat.mod", "Int.mod")),
    ("^", ("HPow.hPow", "Pow.pow", "Nat.pow", "Int.pow")),
    ("≤", ("LE.le", "Nat.le", "Int.le")),
    ("<=", ("LE.le", "Nat.le", "Int.le")),
    ("∣", ("Dvd.dvd", "Nat.dvd")),
    ("∈", ("Membership.mem",)),
    ("↔", ("Iff",)),
)


def _extract_operator_const_groups(patterns: Iterable[str]) -> list[tuple[str, ...]]:
    """Map surface Lean 4 operators (`+`, `*`, `++`, `≤`, `∣`, `∈`, `↔`) to kernel `const_deps` alternatives."""
    groups: list[tuple[str, ...]] = []
    seen: set[tuple[str, ...]] = set()
    for pat in patterns:
        norm = normalize_lean_aliases(pat)
        # Check `++` before `+` so `++` doesn't falsely require `HAdd.hAdd`
        work = norm
        for sym, alts in _OP_KERNEL_CONSTANTS:
            if sym in work:
                if sym == "++":
                    work = work.replace("++", " ")
                if alts not in seen:
                    seen.add(alts)
                    groups.append(alts)
    return groups


def _expand_query_constants(parsed: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """Extract canonical kernel-level constant names from parsed Loogle query.

    Returns `(all_constants, conclusion_constants)` with Lean aliases (`ℕ`->`Nat`, `∑`->`Finset.sum`, ...)
    expanded so queries using surface notation match kernel `compiled_const_deps`.
    """
    all_c: list[str] = []
    concl_c: list[str] = []
    seen_all: set[str] = set()
    seen_concl: set[str] = set()

    def _add(tok: str, in_concl: bool) -> None:
        clean = tok.strip().strip(".")
        if not clean or clean in _STOP_CONSTANTS or clean.startswith("?"):
            return
        if len(clean) < 2 and clean not in {"Eq", "Or", "LT", "LE"}:
            return
        if clean not in seen_all:
            seen_all.add(clean)
            all_c.append(clean)
        if in_concl and clean not in seen_concl:
            seen_concl.add(clean)
            concl_c.append(clean)

    def _scan_expr(expr: str, in_concl: bool) -> None:
        norm = normalize_lean_aliases(expr)
        for m in _IDENT_RE.finditer(norm):
            tok = m.group(0)
            if tok.startswith("_"):
                continue
            # Ignore standalone lowercase single-letter variables (`a`, `b`, `f`, `x`)
            if len(tok) <= 2 and tok[0].islower() and "." not in tok:
                continue
            _add(tok, in_concl)

    for c in parsed.get("constants") or []:
        c_norm = LEAN_ALIAS_MAP.get(c, c)
        _add(c_norm, False)
    for pat in parsed.get("conclusion_patterns") or []:
        _scan_expr(pat, True)
    for pat in parsed.get("type_patterns") or []:
        _scan_expr(pat, False)

    return all_c, concl_c


class CompiledTypeIndex:
    """Lock-free read-only query & `elaborated_type` hydration engine over `compiled_types.db`."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        pool: ReadOnlySQLitePool | None = None,
        pool_size: int = 16,
    ) -> None:
        self.db_path = Path(db_path).resolve() if db_path else (pool.db_path if pool is not None else None)
        self._owns_pool = pool is None
        if pool is not None:
            self._pool: ReadOnlySQLitePool | None = pool
        elif self.db_path is not None and self.db_path.is_file():
            self._pool = ReadOnlySQLitePool(self.db_path, max_size=pool_size, cache_kib=16384)
        else:
            self._pool = None

    @property
    def available(self) -> bool:
        return self._pool is not None

    def close(self) -> None:
        if self._owns_pool and self._pool is not None:
            self._pool.close_all()

    def stats(self) -> dict[str, Any]:
        if self._pool is None:
            return {
                "available": False,
                "decl_count": 0,
                "repo_count": 0,
                "repos": [],
                "toolchains": [],
                "built_at_utc": None,
            }
        try:
            with self._pool.acquire() as conn:
                meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            return {
                "available": True,
                "schema_version": meta.get("schema_version") or COMPILED_SCHEMA_VERSION,
                "decl_count": int(meta.get("decl_count") or 0),
                "repo_count": int(meta.get("repo_count") or 0),
                "repos": json.loads(meta.get("repos_json") or "[]"),
                "toolchains": json.loads(meta.get("toolchains_json") or "[]"),
                "built_at_utc": meta.get("built_at_utc"),
            }
        except sqlite3.Error:
            return {
                "available": False,
                "decl_count": 0,
                "repo_count": 0,
                "repos": [],
                "toolchains": [],
                "built_at_utc": None,
            }

    def lookup(
        self,
        name: str,
        *,
        repo: str | None = None,
        module: str | None = None,
    ) -> dict[str, Any] | None:
        """Exact O(log N) lookup of a declaration's elaborated kernel type for `get_decl` hydration."""
        if self._pool is None or not name:
            return None
        qname = name.strip()
        try:
            with self._pool.acquire() as conn:
                clauses = ["name = ?"]
                params: list[Any] = [qname]
                if repo:
                    clauses.append("repo = ?")
                    params.append(repo)
                if module:
                    clauses.append("module = ?")
                    params.append(module)
                row = conn.execute(
                    f"""
                    SELECT repo, module, path, name, short_name, kind, elaborated_type, conclusion,
                           const_deps_json, conclusion_const_deps_json, binder_arity, is_prop,
                           is_private, sorry_free, commit_sha, toolchain, canonical_sig_hash
                    FROM compiled_decls
                    WHERE {' AND '.join(clauses)}
                    ORDER BY is_private ASC, sorry_free DESC
                    LIMIT 1
                    """,
                    params,
                ).fetchone()
                if row is None and repo:
                    # Fallback across repo boundary for re-exported core/Mathlib names if exact repo wasn't compiled
                    row = conn.execute(
                        """
                        SELECT repo, module, path, name, short_name, kind, elaborated_type, conclusion,
                               const_deps_json, conclusion_const_deps_json, binder_arity, is_prop,
                               is_private, sorry_free, commit_sha, toolchain, canonical_sig_hash
                        FROM compiled_decls
                        WHERE name = ?
                        ORDER BY is_private ASC, sorry_free DESC
                        LIMIT 1
                        """,
                        (qname,),
                    ).fetchone()
            if row is None:
                return None
            return {
                "repo": row[0],
                "module": row[1],
                "path": row[2],
                "name": row[3],
                "short_name": row[4],
                "kind": row[5],
                "elaborated_type": row[6],
                "conclusion": row[7],
                "const_deps": json.loads(row[8] or "[]"),
                "conclusion_const_deps": json.loads(row[9] or "[]"),
                "binder_arity": int(row[10] or 0),
                "is_prop": bool(row[11]),
                "is_private": bool(row[12]),
                "sorry_free": bool(row[13]),
                "commit_sha": row[14] or None,
                "lean_toolchain": row[15] or None,
                "canonical_sig_hash": row[16] or "",
            }
        except sqlite3.Error:
            return None

    def search(
        self,
        query: str,
        *,
        repo: str | None = None,
        domain: str | None = None,
        kind: str | None = None,
        exclude_private: bool = False,
        prefer_mathlib: bool = False,
        prefer_cslib: bool = False,
        sorry_free: bool = False,
        lean_version: str | None = None,
        commit_sha: str | None = None,
        deduplicate: bool = True,
        limit: int = 25,
        repo_meta: Mapping[str, Mapping[str, Any]] | None = None,
        timing_out: dict[str, float] | None = None,
    ) -> list[dict[str, Any]]:
        """Search compiled `.olean` declarations matching kernel-elaborated types & constant dependencies."""
        if self._pool is None or not query.strip():
            return []

        from .classifier import REVIEWED_DOMAINS, classify_file, contextual_domain
        from .loogle_engine import (
            CSLIB_CORE_REPOS,
            _compile_pattern_spec,
            _match_pattern_spec,
            is_cslib_core_repo,
            is_mathlib_core_repo,
            parse_loogle_query,
        )

        t0 = time.monotonic()
        parsed = parse_loogle_query(query)
        compiled_concl = [_compile_pattern_spec(p) for p in parsed["conclusion_patterns"]]
        compiled_type = [_compile_pattern_spec(p) for p in parsed["type_patterns"]]
        all_consts, concl_consts = _expand_query_constants(parsed)

        eff_limit = max(1, min(int(limit), 100))
        fetch_cap = max(200, min(eff_limit * 16, 1000))
        domain_req = (domain or "").strip().lower()

        base_filters: list[str] = []
        base_params: list[Any] = []
        if repo:
            base_filters.append("d.repo = ?")
            base_params.append(repo)
        if kind:
            base_filters.append("d.kind = ?")
            base_params.append(kind)
        if exclude_private:
            base_filters.append("d.is_private = 0")
        if sorry_free:
            base_filters.append("d.sorry_free = 1")

        filter_sql = (" AND " + " AND ".join(base_filters)) if base_filters else ""
        select_cols = (
            "d.id, d.repo, d.module, d.path, d.name, d.short_name, d.kind, d.elaborated_type, "
            "d.conclusion, d.const_deps_json, d.conclusion_const_deps_json, d.binder_arity, "
            "d.is_prop, d.is_private, d.sorry_free, d.commit_sha, d.toolchain, d.canonical_sig_hash"
        )

        raw_rows: list[tuple[Any, ...]] = []
        seen_ids: set[int] = set()

        def _add(rows: list[tuple[Any, ...]]) -> int:
            added = 0
            for r in rows:
                rid = int(r[0])
                if rid not in seen_ids:
                    seen_ids.add(rid)
                    raw_rows.append(r)
                    added += 1
            return added

        names_q = list(parsed["name_substrings"]) + (
            list(parsed["constants"]) if not compiled_concl and not compiled_type else []
        )
        op_concl_groups = _extract_operator_const_groups(parsed["conclusion_patterns"])
        op_type_groups = _extract_operator_const_groups(parsed["type_patterns"])
        query_consts = sorted(
            list(dict.fromkeys([*concl_consts, *all_consts])),
            key=lambda c: (0 if "." in c else 1, -len(c), c),
        )

        def _run_sql_pass(
            conn: sqlite3.Connection,
            extra_filter_sql: str,
            extra_params: list[Any],
            stage_cap: int,
        ) -> None:
            pass_filter_sql = filter_sql + extra_filter_sql
            pass_params = [*base_params, *extra_params]
            pass_added = 0

            # 1. Exact/prefix name lookup when query has name_substrings or single constant
            for nq in names_q[:2]:
                upper = nq[:-1] + chr(ord(nq[-1]) + 1) if nq else ""
                if "." in nq:
                    pass_added += _add(
                        conn.execute(
                            f"SELECT {select_cols} FROM compiled_decls d WHERE (d.name = ? OR (d.name >= ? AND d.name < ?)){pass_filter_sql} LIMIT ?",
                            [nq, nq, upper, *pass_params, stage_cap],
                        ).fetchall()
                    )
                else:
                    pass_added += _add(
                        conn.execute(
                            f"SELECT {select_cols} FROM compiled_decls d WHERE (d.short_name = ? OR (d.short_name >= ? AND d.short_name < ?)){pass_filter_sql} LIMIT ?",
                            [nq, nq, upper, *pass_params, stage_cap],
                        ).fetchall()
                    )

            # 2. Inverted kernel constant-dependency intersection (`compiled_const_deps`)
            if query_consts or op_concl_groups or op_type_groups:
                dep_joins: list[str] = []
                dep_params: list[Any] = []
                join_idx = 0
                for const in query_consts[:4]:
                    alias = f"cd{join_idx}"
                    join_idx += 1
                    in_concl_only = const in concl_consts and bool(compiled_concl)
                    if "." in const:
                        cond = f"{alias}.const_name = ?"
                        dep_params.append(const)
                    else:
                        cond = f"({alias}.const_name = ? OR {alias}.short_const = ?)"
                        dep_params.extend([const, const])
                    if in_concl_only:
                        cond = f"({cond} AND {alias}.in_conclusion = 1)"
                    dep_joins.append(
                        f"JOIN compiled_const_deps {alias} ON {alias}.decl_id = d.id AND {cond}"
                    )
                for in_concl_op, group in [
                    *((True, g) for g in op_concl_groups[:2]),
                    *((False, g) for g in op_type_groups[:1]),
                ]:
                    if join_idx >= 5:
                        break
                    alias = f"cd{join_idx}"
                    join_idx += 1
                    ph = ",".join("?" for _ in group)
                    cond = f"{alias}.const_name IN ({ph})"
                    dep_params.extend(group)
                    if in_concl_op:
                        cond = f"({cond} AND {alias}.in_conclusion = 1)"
                    dep_joins.append(
                        f"JOIN compiled_const_deps {alias} ON {alias}.decl_id = d.id AND {cond}"
                    )
                sql = (
                    f"SELECT DISTINCT {select_cols} FROM compiled_decls d {' '.join(dep_joins)} "
                    f"WHERE 1=1{pass_filter_sql} ORDER BY d.binder_arity ASC, length(d.elaborated_type) ASC LIMIT ?"
                )
                pass_added += _add(conn.execute(sql, [*dep_params, *pass_params, stage_cap]).fetchall())

            # 3. FTS5 fallback over elaborated types & const_deps when this pass found fewer than eff_limit rows
            if pass_added < eff_limit:
                fts_toks: list[str] = []
                for ns in parsed["name_substrings"][:2]:
                    clean = ns.replace('"', '""')
                    fts_toks.append(f'name : "{clean}"*')
                for c in (query_consts or parsed["constants"])[:3]:
                    clean = c.replace('"', '""')
                    fts_toks.append(f'"{clean}"')
                if fts_toks:
                    fts_q = " AND ".join(fts_toks)
                    try:
                        _add(
                            conn.execute(
                                f"""
                                SELECT {select_cols}
                                FROM compiled_fts f
                                JOIN compiled_decls d ON d.id = f.rowid
                                WHERE compiled_fts MATCH ?{pass_filter_sql}
                                LIMIT ?
                                """,
                                [fts_q, *pass_params, stage_cap],
                            ).fetchall()
                        )
                    except sqlite3.OperationalError:
                        pass

        try:
            with self._pool.acquire() as conn:
                # Dedicated SQL priority pre-passes prevent 200k+ Mathlib/Lean rows from starving
                # `prefer_cslib` or `domain`-filtered compiled hits behind `fetch_cap`.
                if not repo:
                    if prefer_cslib:
                        cs_repos = sorted(CSLIB_CORE_REPOS)
                        ph_cs = ",".join("?" for _ in cs_repos)
                        _run_sql_pass(conn, f" AND LOWER(d.repo) IN ({ph_cs})", cs_repos, fetch_cap)
                    if domain_req:
                        dom_repos: set[str] = set()
                        for r_name, rules in REVIEWED_DOMAINS.items():
                            if any((dom or "").lower() == domain_req for dom in rules.values()):
                                dom_repos.add(r_name.lower())
                        for r_name, rm in (repo_meta or {}).items():
                            pdom = str(rm.get("primary_domain") or rm.get("default_domain") or "").strip().lower()
                            if pdom == domain_req:
                                dom_repos.add(str(r_name).lower())
                        if dom_repos:
                            sorted_dom = sorted(dom_repos)
                            # Keep SQL IN-list bounded so SQLite parameter limits are never exceeded
                            if len(sorted_dom) <= 200:
                                ph_dom = ",".join("?" for _ in sorted_dom)
                                _run_sql_pass(conn, f" AND LOWER(d.repo) IN ({ph_dom})", sorted_dom, fetch_cap)

                _run_sql_pass(conn, "", [], fetch_cap)
        except sqlite3.Error:
            return []

        if timing_out is not None:
            timing_out["compiled_db_ms"] = round((time.monotonic() - t0) * 1000.0, 2)

        csha_req = (commit_sha or "").strip().lower()
        scored: list[tuple[float, dict[str, Any]]] = []
        for row in raw_rows:
            (
                _rid,
                r_repo,
                r_mod,
                r_path,
                r_name,
                r_short,
                r_kind,
                r_elab,
                r_concl,
                r_deps_j,
                r_cdeps_j,
                r_arity,
                r_is_prop,
                r_is_priv,
                r_sf,
                r_sha,
                r_tc,
                r_sig_hash,
            ) = row
            if lean_version and not lean_version_matches(r_tc, lean_version):
                continue
            if csha_req and (not r_sha or not (r_sha.lower() == csha_req or r_sha.lower().startswith(csha_req))):
                continue
            r_domain = contextual_domain(r_repo, r_path)
            if not r_domain:
                rm = (repo_meta or {}).get(r_repo) or {}
                r_domain = classify_file(
                    {
                        "full_name": r_repo,
                        "tier": str(rm.get("tier") or ""),
                        "default_domain": str(
                            rm.get("primary_domain") or rm.get("default_domain") or "formalized-papers-general"
                        ),
                    },
                    r_path,
                )[0]
            if domain_req and (r_domain or "").lower() != domain_req:
                continue

            deps = json.loads(r_deps_j or "[]")
            cdeps = json.loads(r_cdeps_j or "[]")
            deps_set = set(deps) | {_short_name(c) for c in deps}
            cdeps_set = set(cdeps) | {_short_name(c) for c in cdeps}

            score = 0.0
            ok = True

            # Verify name_substrings
            name_low = r_name.lower()
            for ns in parsed["name_substrings"]:
                nl = ns.lower()
                if nl not in name_low:
                    ok = False
                    break
                if r_name == ns or r_short == ns:
                    score += 8.0
                elif r_short.lower().startswith(nl):
                    score += 5.0
                else:
                    score += 3.0
            if not ok:
                continue

            # Verify constants against BOTH kernel `const_deps` AND declaration name/type!
            for c in parsed["constants"]:
                c_canon = LEAN_ALIAS_MAP.get(c, c)
                c_short = _short_name(c_canon)
                if c_canon in deps_set or c_short in deps_set or c in deps_set:
                    score += 6.0 if (c_canon in cdeps_set or c_short in cdeps_set) else 4.5
                elif r_name == c or r_name.endswith("." + c) or r_short == c:
                    score += 6.5
                else:
                    ok = False
                    break
            if not ok:
                continue

            r_concl_alias = normalize_lean_aliases(r_concl)
            r_elab_alias = normalize_lean_aliases(r_elab)

            # Verify conclusion patterns strictly against the elaborated conclusion
            target_concl = r_concl or r_elab
            target_concl_alias = r_concl_alias or r_elab_alias
            for spec in compiled_concl:
                m_concl = _match_pattern_spec(spec, target_concl, target_concl_alias)
                if m_concl is None:
                    ok = False
                    break
                score += 6.0 + m_concl
            if not ok:
                continue

            # Verify type patterns against full elaborated_type
            for spec in compiled_type:
                m_ty = _match_pattern_spec(spec, r_elab, r_elab_alias)
                if m_ty is None:
                    ok = False
                    break
                score += 4.5 + m_ty
            if not ok:
                continue

            if concl_consts and all((c in cdeps_set or _short_name(c) in cdeps_set) for c in concl_consts):
                score += 2.5

            is_mathlib_core = is_mathlib_core_repo(r_repo)
            is_cslib_core = is_cslib_core_repo(r_repo)
            hit: dict[str, Any] = {
                "source": "gigalean_compiled_olean",
                "type_match_mode": "elaborated_olean",
                "name": r_name,
                "kind": r_kind,
                "type_sig": r_elab,
                "elaborated_type": r_elab,
                "conclusion": r_concl,
                "doc": "",
                "module": r_mod,
                "repo": r_repo,
                "path": r_path,
                "domain": r_domain,
                "line": None,
                "head_sha": r_sha or None,
                "commit_sha": r_sha or None,
                "lean_toolchain": r_tc or None,
                "is_private": bool(r_is_priv),
                "is_prop": bool(r_is_prop),
                "binder_arity": int(r_arity or 0),
                "sorry_free": bool(r_sf),
                "sorry_scan_scope": "compiled_olean_kernel",
                "transitive_status": "kernel_checked" if r_sf else "contains_sorry",
                "const_deps": deps,
                "conclusion_const_deps": cdeps,
                "canonical_sig_hash": r_sig_hash,
                "is_mathlib_core": is_mathlib_core,
                "is_cslib_core": is_cslib_core,
                "is_foundation_core": bool(is_mathlib_core or (prefer_cslib and is_cslib_core)),
                "pinned": bool(r_sha),
                "decl_id": None,
            }
            scored.append((score, hit))

        use_core_priority = bool(prefer_mathlib or prefer_cslib)

        def _rank(pair: tuple[float, dict[str, Any]]) -> tuple[Any, ...]:
            sc, h = pair
            is_boosted = (prefer_mathlib and h.get("is_mathlib_core", False)) or (
                prefer_cslib and h.get("is_cslib_core", False)
            )
            core_first = (not is_boosted) if use_core_priority else False
            return (core_first, h["is_private"], not h["sorry_free"], -sc, len(h["elaborated_type"]), h["name"])

        scored.sort(key=_rank)
        ranked_hits = [h for _, h in scored]
        if deduplicate:
            ranked_hits, _ = deduplicate_decl_hits(ranked_hits, repo_meta=repo_meta)
        return ranked_hits[:eff_limit]
