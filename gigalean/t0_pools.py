"""Pre-warmed Mathlib `.olean` base pool manager for Milestone 2 corpus T0 verification.

Because >80% of Mathlib-dependent community repositories cluster onto a small number of
`(lean_toolchain, mathlib_rev)` release tags, pre-warming each popular base pool ONCE via
Mathlib's official Azure CDN cache (`lake exe cache get`) and overlaying `.lake/packages`
+ `.lake/build` via zero-copy NVMe hardlinks amortizes Mathlib startup from ~45 minutes
down to milliseconds per project.
"""

from __future__ import annotations

import configparser
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import tomllib
from typing import Any

from .common import utcnow_iso
from .header_snapshots import (
    POOL_SNAPSHOTS_DIRNAME,
    list_ready_header_snapshots,
    pool_snapshots_dir,
    warm_pool_header_snapshots,
)
from .t0_corpus import (
    _connect_ro,
    _connect_rw,
    init_t0_receipts_db,
    list_base_pools,
    make_cslib_pool_key,
    make_pool_key,
    upsert_base_pool,
)
from .t0_verifier import _build_env, find_turbo_lean_binary, normalize_toolchain_id
from .t3_audit import parse_lake_manifest

MATHLIB_GIT_URL = "https://github.com/leanprover-community/mathlib4"
CSLIB_GIT_URL = "https://github.com/leanprover/cslib"
POOL_GCS_CACHE_SCHEMA_VERSION = "v1"

_SAFE_PKG_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_SAFE_GIT_REV_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_SAFE_GIT_FULL_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_SAFE_GIT_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:[-+.][A-Za-z0-9._-]+)?$")
_LAKEFILE_PATH_CHAIN_RE = re.compile(r"""(?:["'][^"'\n]{1,256}["'])(?:\s*/\s*["'][^"'\n]{1,128}["'])*""")
_GIT_LS_TREE_SUBMOD_RE = re.compile(r"^160000\s+commit\s+([0-9a-fA-F]{40})\t")
_GIT_LS_FILES_SUBMOD_RE = re.compile(r"^160000\s+([0-9a-fA-F]{40})\s+\d+\t")
_PLAIN_LAKE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CORE_MATHLIB_POOL_PKG_NAMES = frozenset(
    {
        "mathlib",
        "batteries",
        "aesop",
        "qq",
        "importgraph",
        "proofwidgets",
        "plausible",
        "leansearchclient",
        "cli",
    }
)
_SHORT_HEX_HASH_RE = re.compile(r"^[0-9a-fA-F]{1,15}$")
_HASH_NORMALIZED_MARKER = ".gigalean_hashes_v1"
_SAFE_GCS_URI_RE = re.compile(r"^gs://[a-z0-9][a-z0-9._-]{1,220}(/[A-Za-z0-9._/-]+)?$")
_SAFE_POOL_DIR_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,160}$")
_PKG_FETCH_LOCKS_GUARD = threading.Lock()
_PKG_FETCH_LOCKS: dict[str, threading.Lock] = {}
_POOL_WARM_LOCKS_GUARD = threading.Lock()
_POOL_WARM_LOCKS: dict[str, threading.Lock] = {}
_DEP_CACHE_LOCKS_GUARD = threading.Lock()
_DEP_CACHE_LOCKS: dict[str, threading.Lock] = {}
_DEP_CACHE_CLEANED_GUARD = threading.Lock()
_DEP_CACHE_CLEANED: set[str] = set()
_GCS_DEP_CACHE_CHECKED_GUARD = threading.Lock()
_GCS_DEP_CACHE_CHECKED: set[str] = set()
_GCS_DEP_CACHE_MERGED_GEN: dict[str, str] = {}
# Packages that Lake may touch during offline builds (e.g. proofwidgets writes widget/package-lock.json.hash).
_WRITABLE_POOL_PACKAGES: frozenset[str] = frozenset({"proofwidgets"})
# Core packages provided by Mathlib base pools (excluded from incremental self-built dep build cache).
_CORE_MATHLIB_POOL_PACKAGES: frozenset[str] = frozenset(
    {
        "mathlib",
        "batteries",
        "aesop",
        "qq",
        "proofwidgets",
        "importgraph",
        "leansearchclient",
        "plausible",
        "cli",
    }
)
# External module prefixes covered by Lean stdlib or Mathlib base pools.
_CORE_IMPORT_PREFIXES: frozenset[str] = frozenset(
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
        "LeanSearchClient",
        "Plausible",
        "Cli",
    }
)
_DEP_BUILD_LIB_SUFFIXES: tuple[str, ...] = (
    ".olean",
    ".olean.hash",
    ".olean.private",
    ".olean.private.hash",
    ".olean.server",
    ".olean.server.hash",
    ".ilean",
    ".ilean.hash",
    ".ir",
    ".ir.hash",
    ".ir.sig",
    ".ir.sig.hash",
    ".trace",
)
_DEP_BUILD_IR_SUFFIXES: tuple[str, ...] = (".c", ".c.hash")


def _get_pool_warm_lock(lock_key: str) -> threading.Lock:
    with _POOL_WARM_LOCKS_GUARD:
        lock = _POOL_WARM_LOCKS.get(lock_key)
        if lock is None:
            lock = threading.Lock()
            _POOL_WARM_LOCKS[lock_key] = lock
        return lock


def _get_dep_cache_lock(cache_key: str) -> threading.Lock:
    with _DEP_CACHE_LOCKS_GUARD:
        lock = _DEP_CACHE_LOCKS.get(cache_key)
        if lock is None:
            lock = threading.Lock()
            _DEP_CACHE_LOCKS[cache_key] = lock
        return lock


def resolve_t0_pkg_cache_dir(pools_dir: Path | None = None) -> Path:
    """Resolve persistent NVMe cache directory for prefetched non-Mathlib Lake git packages."""
    env_dir = (os.environ.get("GIGALEAN_T0_PKG_CACHE_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    if pools_dir is not None:
        return (Path(pools_dir).resolve().parent / "pkg-cache").resolve()
    return (resolve_t0_pools_dir().parent / "pkg-cache").resolve()


def resolve_t0_dep_build_cache_dir(pools_dir: Path | None = None) -> Path:
    """Resolve persistent NVMe cache directory for self-built pinned dependency `.lake/build` artifacts."""
    env_dir = (os.environ.get("GIGALEAN_T0_DEP_BUILD_CACHE_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    if pools_dir is not None:
        return (Path(pools_dir).resolve().parent / "dep-build-cache").resolve()
    return (resolve_t0_pools_dir().parent / "dep-build-cache").resolve()


def dep_build_cache_enabled() -> bool:
    """Return True unless explicitly disabled via `GIGALEAN_DISABLE_DEP_BUILD_CACHE=1`."""
    raw = (os.environ.get("GIGALEAN_DISABLE_DEP_BUILD_CACHE") or "").strip().lower()
    return raw not in ("1", "true", "yes")


def _cp_hardlink_dir(src_dir: Path, dst_dir: Path) -> bool:
    """Fast native `cp -al` directory hardlink copy on Linux (230x faster than Python os.walk)."""
    if platform.system() != "Linux" or not src_dir.is_dir() or dst_dir.exists():
        return False
    dst_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            ["cp", "-al", str(src_dir), str(dst_dir)],
            capture_output=True,
            timeout=120.0,
        )
        if proc.returncode == 0:
            return True
    except Exception:
        pass
    # Clean up any partial directory created by a failed/cross-device `cp -al` so copytree fallback succeeds.
    shutil.rmtree(dst_dir, ignore_errors=True)
    return False


def _cp_symlink_dir(src_dir: Path, dst_dir: Path) -> bool:
    """Fast native `cp -as` directory symlink tree on Linux (creates writable dirs + absolute read-only symlinks)."""
    if platform.system() != "Linux" or not src_dir.is_dir() or dst_dir.exists() or dst_dir.is_symlink():
        return False
    src_abs = Path(src_dir).resolve()
    dst_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            ["cp", "-as", str(src_abs), str(dst_dir)],
            capture_output=True,
            timeout=120.0,
        )
        if proc.returncode == 0:
            return True
    except Exception:
        pass
    shutil.rmtree(dst_dir, ignore_errors=True)
    return False


def normalize_pool_hash_files(pool_dir: Path, *, force: bool = False) -> dict[str, int]:
    """Repair upstream Mathlib `lake exe cache get` `.hash` files for read-only `bwrap` mounts.

    Upstream Mathlib cache occasionally writes 14-15 char `.hash` files when a 64-bit hex hash
    happens to be all decimal digits with leading zeros (e.g. `985716560142465` instead of
    `0985716560142465`). Lake 5.0's `Hash.ofHex?` requires exactly 16 hex chars, so during
    `Replaying ...` inside a read-only `--ro-bind / /` bwrap sandbox Lake attempts to rewrite
    the `.hash` file and crashes with `EROFS: read-only file system (error code: 30)`.
    """
    root = Path(pool_dir).resolve()
    lake_root = root / ".lake"
    stats = {"scanned": 0, "padded": 0, "touched": 0, "skipped_cached": 0}
    if not lake_root.is_dir():
        return stats
    marker = root / _HASH_NORMALIZED_MARKER
    if not force and marker.is_file():
        stats["skipped_cached"] = 1
        return stats

    skip_dirs = {".git", POOL_SNAPSHOTS_DIRNAME}
    for dirpath, dirnames, filenames in os.walk(lake_root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for fn in filenames:
            if not fn.endswith(".hash"):
                continue
            hp = Path(dirpath) / fn
            if hp.is_symlink():
                continue
            stats["scanned"] += 1
            try:
                st_h = hp.stat()
            except OSError:
                continue
            art_p = Path(dirpath) / fn[:-5]
            art_mtime_ns: int | None = None
            try:
                if art_p.exists():
                    art_mtime_ns = art_p.stat().st_mtime_ns
            except OSError:
                art_mtime_ns = None

            rewritten = False
            if 0 < st_h.st_size < 20:
                try:
                    raw = hp.read_bytes().strip()
                    raw_txt = raw.decode("ascii", errors="strict")
                except Exception:
                    raw_txt = ""
                if _SHORT_HEX_HASH_RE.fullmatch(raw_txt):
                    padded_bytes = raw_txt.lower().zfill(16).encode("ascii")
                    tmp_p = hp.with_name(f".{fn}.{os.getpid()}.tmp")
                    try:
                        tmp_p.write_bytes(padded_bytes)
                        os.chmod(tmp_p, st_h.st_mode & 0o777)
                        os.replace(tmp_p, hp)
                        stats["padded"] += 1
                        rewritten = True
                    except OSError:
                        try:
                            if tmp_p.exists():
                                tmp_p.unlink()
                        except OSError:
                            pass

            if art_mtime_ns is not None:
                try:
                    cur_mtime_ns = hp.stat().st_mtime_ns if rewritten else st_h.st_mtime_ns
                    if cur_mtime_ns < art_mtime_ns:
                        new_ns = art_mtime_ns + 1_000_000
                        os.utime(hp, ns=(new_ns, new_ns))
                        stats["touched"] += 1
                except OSError:
                    pass

    try:
        marker.write_text(f"scanned={stats['scanned']} padded={stats['padded']} touched={stats['touched']}\n", encoding="utf-8")
    except OSError:
        pass
    return stats


def resolve_t0_pools_dir(repo_root: Path | None = None, *, explicit: Path | str | None = None) -> Path:
    """Resolve persistent NVMe directory for pre-warmed Mathlib `.olean` base pools."""
    if explicit:
        return Path(explicit).resolve()
    env_dir = (os.environ.get("GIGALEAN_T0_POOLS_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    nvme = Path("/mnt/gigalean-data")
    if nvme.is_dir():
        return (nvme / "t0-pools").resolve()
    base = Path(repo_root).resolve() if repo_root is not None else Path.cwd().resolve()
    return (base / ".cache" / "t0-pools").resolve()


def resolve_t0_pool_gcs_uri(explicit: str | None = None) -> str | None:
    """Resolve and validate the optional GCS bucket/prefix URI for shared Mathlib pool caching."""
    raw = (explicit if explicit is not None else os.environ.get("GIGALEAN_T0_POOL_GCS_URI", "")).strip()
    if not raw:
        return None
    norm = raw.rstrip("/")
    if not _SAFE_GCS_URI_RE.fullmatch(norm) or "/../" in f"{norm}/" or norm.endswith("/.."):
        raise ValueError(f"Invalid GCS pool cache URI (expected gs://<bucket>[/<prefix>]): {raw!r}")
    return norm


def _pool_cache_platform_tag() -> str:
    sys_name = platform.system().strip().lower() or "unknown"
    mach = platform.machine().strip().lower() or "unknown"
    if mach in ("amd64", "x64"):
        mach = "x86_64"
    elif mach == "aarch64":
        mach = "arm64"
    return f"{sys_name}-{mach}"


def pool_gcs_object_uri(
    gcs_cache_uri: str,
    pool_dir_name: str,
    *,
    ext: str = ".tar.zst",
    platform_tag: str | None = None,
) -> str:
    """Return canonical platform-scoped GCS object URI for a Mathlib base pool archive."""
    base = resolve_t0_pool_gcs_uri(gcs_cache_uri)
    if not base:
        raise ValueError("gcs_cache_uri is empty")
    clean_name = pool_dir_name.strip()
    if not _SAFE_POOL_DIR_NAME_RE.fullmatch(clean_name) or clean_name in (".", ".."):
        raise ValueError(f"Unsafe pool_dir_name for GCS object key: {pool_dir_name!r}")
    plat = (platform_tag or _pool_cache_platform_tag()).strip().lower()
    return f"{base}/{POOL_GCS_CACHE_SCHEMA_VERSION}/{plat}/{clean_name}{ext}"


def _find_gcs_cli(env: dict[str, str]) -> tuple[str, str] | None:
    """Locate `gcloud` (preferred) or `gsutil` binary on PATH."""
    path_val = env.get("PATH")
    gcloud_bin = shutil.which("gcloud", path=path_val)
    if gcloud_bin:
        return ("gcloud", gcloud_bin)
    gsutil_bin = shutil.which("gsutil", path=path_val)
    if gsutil_bin:
        return ("gsutil", gsutil_bin)
    return None


def _is_gcs_precondition_failed(stderr: str) -> bool:
    low = (stderr or "").lower()
    return (
        "preconditionfailed" in low
        or "pre-conditions you specified did not hold" in low
        or "preconditions you specified did not hold" in low
        or "status=412" in low
        or "http 412" in low
        or "412 " in low
    )


def _run_two_stage_pipe(
    cmd1: list[str],
    cmd2: list[str],
    *,
    env: dict[str, str],
    timeout_s: float,
) -> tuple[int, int, str]:
    """Run `cmd1 | cmd2` safely with independent stderr capture and strict deadline cleanup."""
    deadline = time.monotonic() + max(5.0, float(timeout_s))
    with tempfile.TemporaryFile() as err1, tempfile.TemporaryFile() as err2:
        p1 = subprocess.Popen(cmd1, stdout=subprocess.PIPE, stderr=err1, env=env)
        try:
            p2 = subprocess.Popen(cmd2, stdin=p1.stdout, stdout=subprocess.DEVNULL, stderr=err2, env=env)
        except Exception:
            p1.kill()
            p1.wait()
            raise
        assert p1.stdout is not None
        p1.stdout.close()
        try:
            rc2 = p2.wait(timeout=max(1.0, deadline - time.monotonic()))
            rc1 = p1.wait(timeout=max(1.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            for proc in (p2, p1):
                try:
                    proc.kill()
                except OSError:
                    pass
            for proc in (p2, p1):
                try:
                    proc.wait(timeout=5.0)
                except Exception:
                    pass
            raise
        err1.seek(0)
        err2.seek(0)
        err_msg = (err1.read(2048) + b"\n" + err2.read(2048)).decode("utf-8", errors="replace").strip()
        return rc1, rc2, err_msg


def _validate_extracted_pool_tree(staging_dir: Path) -> tuple[bool, str]:
    """Validate an archive-restored pool directory before atomic promotion into `pools_dir`."""
    root = Path(staging_dir).resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        for name in (*dirnames, *filenames):
            p = dp / name
            if p.is_symlink():
                try:
                    raw_target = os.readlink(p)
                except OSError as exc:
                    return False, f"unreadable symlink {p.name}: {exc}"
                if os.path.isabs(raw_target):
                    return False, f"absolute symlink rejected in pool archive: {p.relative_to(root)} -> {raw_target}"
                resolved = (p.parent / raw_target).resolve()
                if not resolved.is_relative_to(root):
                    return False, f"escaping symlink rejected in pool archive: {p.relative_to(root)} -> {raw_target}"

    # Remove any stray header snapshots from legacy archives so snapshots are always built path-exact locally.
    stray_snaps = root / POOL_SNAPSHOTS_DIRNAME
    if stray_snaps.exists() or stray_snaps.is_symlink():
        if stray_snaps.is_symlink() or stray_snaps.is_file():
            stray_snaps.unlink(missing_ok=True)
        else:
            shutil.rmtree(stray_snaps, ignore_errors=True)

    if not (root / ".lake" / "build").is_dir():
        return False, "extracted pool archive missing .lake/build directory"
    oleans, _ = _measure_dir_oleans(root)
    if oleans <= 0:
        return False, "extracted pool archive contains 0 .olean artifacts"
    return True, ""


def restore_mathlib_pool_from_gcs(
    target_dir: Path,
    *,
    gcs_cache_uri: str,
    timeout_s: float = 300.0,
    platform_tag: str | None = None,
) -> dict[str, Any]:
    """Best-effort restore of a pre-warmed Mathlib base pool archive from GCS into `target_dir`.

    Validates archive integrity (zero escaping/absolute symlinks, `.lake/build` + `.olean`s present)
    in an isolated staging directory before atomically promoting into `target_dir`. Always fails
    open (`{"hit": False, ...}`) on cache miss or transient errors so callers fall back to GitHub +
    Mathlib's Azure CDN cache seamlessly.
    """
    t0 = time.perf_counter()
    target = Path(target_dir).resolve()
    env = _build_env({"CLOUDSDK_CORE_DISABLE_PROMPTS": "1"})
    cli = _find_gcs_cli(env)
    if cli is None:
        return {"hit": False, "reason": "no_gcs_cli", "elapsed_sec": round(time.perf_counter() - t0, 2)}
    cli_kind, cli_bin = cli

    try:
        base_uri = resolve_t0_pool_gcs_uri(gcs_cache_uri)
    except ValueError as exc:
        return {"hit": False, "reason": "invalid_uri", "error": str(exc), "elapsed_sec": round(time.perf_counter() - t0, 2)}
    if not base_uri:
        return {"hit": False, "reason": "disabled", "elapsed_sec": round(time.perf_counter() - t0, 2)}

    zstd_bin = shutil.which("zstd", path=env.get("PATH"))
    exts = (".tar.zst", ".tar.gz") if zstd_bin else (".tar.gz",)
    target.parent.mkdir(parents=True, exist_ok=True)
    nonce = f"{os.getpid()}_{threading.get_ident()}_{int(time.time() * 1000)}"
    last_err = ""

    for ext in exts:
        try:
            obj_uri = pool_gcs_object_uri(base_uri, target.name, ext=ext, platform_tag=platform_tag)
        except ValueError as exc:
            return {"hit": False, "reason": "invalid_pool_name", "error": str(exc), "elapsed_sec": round(time.perf_counter() - t0, 2)}

        tmp_archive = target.parent / f".gcs_dl_{target.name}_{nonce}{ext}"
        staging_dir = target.parent / f".gcs_stage_{target.name}_{nonce}"
        try:
            dl_cmd = (
                [cli_bin, "storage", "cp", obj_uri, str(tmp_archive)]
                if cli_kind == "gcloud"
                else [cli_bin, "-q", "cp", obj_uri, str(tmp_archive)]
            )
            dl_timeout = max(30.0, float(timeout_s) * 0.6)
            try:
                dl_proc = subprocess.run(dl_cmd, env=env, capture_output=True, text=True, timeout=dl_timeout)
            except subprocess.TimeoutExpired:
                last_err = f"GCS download timed out after {int(dl_timeout)}s for {obj_uri}"
                continue
            if dl_proc.returncode != 0 or not tmp_archive.is_file() or tmp_archive.stat().st_size <= 0:
                last_err = (dl_proc.stderr or dl_proc.stdout or "").strip()[-300:]
                continue

            archive_bytes = tmp_archive.stat().st_size
            shutil.rmtree(staging_dir, ignore_errors=True)
            staging_dir.mkdir(parents=True, exist_ok=True)

            extract_timeout = max(30.0, float(timeout_s) - (time.perf_counter() - t0))
            if ext == ".tar.zst":
                assert zstd_bin is not None
                try:
                    rc1, rc2, err_msg = _run_two_stage_pipe(
                        [zstd_bin, "-dc", "-q", str(tmp_archive)],
                        ["tar", "--no-same-owner", "--no-same-permissions", "-xf", "-", "-C", str(staging_dir)],
                        env=env,
                        timeout_s=extract_timeout,
                    )
                except subprocess.TimeoutExpired:
                    last_err = f"tar/zstd extraction timed out for {obj_uri}"
                    continue
                if rc1 != 0 or rc2 != 0:
                    last_err = f"tar/zstd extraction failed (rc={rc1},{rc2}): {err_msg[-300:]}"
                    continue
            else:
                try:
                    ex_proc = subprocess.run(
                        ["tar", "--no-same-owner", "--no-same-permissions", "-xzf", str(tmp_archive), "-C", str(staging_dir)],
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=extract_timeout,
                    )
                except subprocess.TimeoutExpired:
                    last_err = f"tar -xzf timed out for {obj_uri}"
                    continue
                if ex_proc.returncode != 0:
                    last_err = f"tar -xzf failed: {(ex_proc.stderr or ex_proc.stdout).strip()[-300:]}"
                    continue

            ok_valid, valid_err = _validate_extracted_pool_tree(staging_dir)
            if not ok_valid:
                last_err = valid_err
                continue

            oleans, sz = _measure_dir_oleans(staging_dir)
            backup_dir: Path | None = None
            if target.exists() or target.is_symlink():
                backup_dir = target.parent / f".gcs_old_{target.name}_{nonce}"
                shutil.rmtree(backup_dir, ignore_errors=True)
                target.rename(backup_dir)
            try:
                staging_dir.rename(target)
            except Exception as exc:
                if backup_dir is not None and backup_dir.exists() and not target.exists():
                    try:
                        backup_dir.rename(target)
                    except OSError:
                        pass
                last_err = f"failed to promote extracted pool: {exc}"
                continue
            finally:
                if backup_dir is not None and backup_dir.exists():
                    shutil.rmtree(backup_dir, ignore_errors=True)

            return {
                "hit": True,
                "object_uri": obj_uri,
                "archive_bytes": archive_bytes,
                "olean_count": oleans,
                "size_bytes": sz,
                "elapsed_sec": round(time.perf_counter() - t0, 2),
            }
        finally:
            tmp_archive.unlink(missing_ok=True)
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)

    return {
        "hit": False,
        "reason": "miss",
        "error": last_err[:300],
        "elapsed_sec": round(time.perf_counter() - t0, 2),
    }


def upload_mathlib_pool_to_gcs(
    pool_dir: Path,
    *,
    gcs_cache_uri: str,
    pool_key: str = "",
    lean_toolchain: str = "",
    mathlib_rev: str = "",
    olean_count: int = 0,
    timeout_s: float = 600.0,
    platform_tag: str | None = None,
) -> dict[str, Any]:
    """Pack a warmed Mathlib base pool (excluding machine-local header snapshots) and upload to GCS.

    Uses create-if-absent precondition (`--if-generation-match=0`) so concurrent Spot VMs racing on
    the same pool never corrupt or overwrite each other (`412 PreconditionFailed` is treated as a
    clean `already_exists` success).
    """
    t0 = time.perf_counter()
    pdir = Path(pool_dir).resolve()
    if not pdir.is_dir() or not (pdir / ".lake" / "build").is_dir():
        return {
            "ok": False,
            "uploaded": False,
            "error": "pool_dir missing .lake/build",
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }

    env = _build_env({"CLOUDSDK_CORE_DISABLE_PROMPTS": "1", "COPYFILE_DISABLE": "1"})
    cli = _find_gcs_cli(env)
    if cli is None:
        return {
            "ok": False,
            "uploaded": False,
            "error": "neither gcloud nor gsutil found in PATH",
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }
    cli_kind, cli_bin = cli

    try:
        base_uri = resolve_t0_pool_gcs_uri(gcs_cache_uri)
        if not base_uri:
            return {"ok": False, "uploaded": False, "error": "empty gcs_cache_uri", "elapsed_sec": round(time.perf_counter() - t0, 2)}
        zstd_bin = shutil.which("zstd", path=env.get("PATH"))
        ext = ".tar.zst" if zstd_bin else ".tar.gz"
        plat = (platform_tag or _pool_cache_platform_tag()).strip().lower()
        obj_uri = pool_gcs_object_uri(base_uri, pdir.name, ext=ext, platform_tag=plat)
        meta_uri = pool_gcs_object_uri(base_uri, pdir.name, ext=".meta.json", platform_tag=plat)
    except ValueError as exc:
        return {"ok": False, "uploaded": False, "error": str(exc), "elapsed_sec": round(time.perf_counter() - t0, 2)}

    nonce = f"{os.getpid()}_{threading.get_ident()}_{int(time.time() * 1000)}"
    tmp_archive = pdir.parent / f".gcs_ul_{pdir.name}_{nonce}{ext}"
    tmp_meta = pdir.parent / f".gcs_ul_{pdir.name}_{nonce}.meta.json"
    tar_excludes = [
        f"--exclude={POOL_SNAPSHOTS_DIRNAME}",
        f"--exclude=./{POOL_SNAPSHOTS_DIRNAME}",
    ]

    try:
        pack_timeout = max(60.0, float(timeout_s) * 0.5)
        if ext == ".tar.zst":
            assert zstd_bin is not None
            try:
                rc1, rc2, err_msg = _run_two_stage_pipe(
                    ["tar", "-cf", "-", *tar_excludes, "-C", str(pdir), "."],
                    [zstd_bin, "-T0", "-3", "-q", "-f", "-o", str(tmp_archive)],
                    env=env,
                    timeout_s=pack_timeout,
                )
            except subprocess.TimeoutExpired:
                return {
                    "ok": False,
                    "uploaded": False,
                    "object_uri": obj_uri,
                    "error": f"tar/zstd packing timed out after {int(pack_timeout)}s",
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                }
            if rc1 != 0 or rc2 != 0 or not tmp_archive.is_file() or tmp_archive.stat().st_size <= 0:
                return {
                    "ok": False,
                    "uploaded": False,
                    "object_uri": obj_uri,
                    "error": f"tar/zstd packing failed (rc={rc1},{rc2}): {err_msg[-300:]}",
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                }
        else:
            try:
                pk_proc = subprocess.run(
                    ["tar", "-czf", str(tmp_archive), *tar_excludes, "-C", str(pdir), "."],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=pack_timeout,
                )
            except subprocess.TimeoutExpired:
                return {
                    "ok": False,
                    "uploaded": False,
                    "object_uri": obj_uri,
                    "error": f"tar -czf timed out after {int(pack_timeout)}s",
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                }
            if pk_proc.returncode != 0 or not tmp_archive.is_file() or tmp_archive.stat().st_size <= 0:
                return {
                    "ok": False,
                    "uploaded": False,
                    "object_uri": obj_uri,
                    "error": f"tar -czf failed: {(pk_proc.stderr or pk_proc.stdout).strip()[-300:]}",
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                }

        archive_bytes = tmp_archive.stat().st_size
        upload_timeout = max(60.0, float(timeout_s) - (time.perf_counter() - t0))
        ul_cmd = (
            [cli_bin, "storage", "cp", "--if-generation-match=0", str(tmp_archive), obj_uri]
            if cli_kind == "gcloud"
            else [cli_bin, "-q", "-h", "x-goog-if-generation-match:0", "cp", str(tmp_archive), obj_uri]
        )
        try:
            ul_proc = subprocess.run(ul_cmd, env=env, capture_output=True, text=True, timeout=upload_timeout)
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "uploaded": False,
                "object_uri": obj_uri,
                "archive_bytes": archive_bytes,
                "error": f"GCS upload timed out after {int(upload_timeout)}s",
                "elapsed_sec": round(time.perf_counter() - t0, 2),
            }

        if ul_proc.returncode != 0:
            err_txt = (ul_proc.stderr or ul_proc.stdout or "").strip()
            if _is_gcs_precondition_failed(err_txt):
                return {
                    "ok": True,
                    "uploaded": False,
                    "already_exists": True,
                    "object_uri": obj_uri,
                    "archive_bytes": archive_bytes,
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                }
            return {
                "ok": False,
                "uploaded": False,
                "object_uri": obj_uri,
                "archive_bytes": archive_bytes,
                "error": err_txt[-300:],
                "elapsed_sec": round(time.perf_counter() - t0, 2),
            }

        # Best-effort sidecar metadata JSON for pool observability
        try:
            meta_doc = {
                "schema_version": 1,
                "pool_key": pool_key,
                "pool_dir_name": pdir.name,
                "lean_toolchain": lean_toolchain,
                "mathlib_rev": mathlib_rev,
                "platform": plat,
                "archive_uri": obj_uri,
                "archive_bytes": archive_bytes,
                "olean_count": int(olean_count),
                "uploaded_at_utc": utcnow_iso(),
            }
            tmp_meta.write_text(json.dumps(meta_doc, indent=2) + "\n", encoding="utf-8")
            meta_cmd = (
                [cli_bin, "storage", "cp", "--if-generation-match=0", str(tmp_meta), meta_uri]
                if cli_kind == "gcloud"
                else [cli_bin, "-q", "-h", "x-goog-if-generation-match:0", "cp", str(tmp_meta), meta_uri]
            )
            subprocess.run(meta_cmd, env=env, capture_output=True, text=True, timeout=30.0)
        except Exception:
            pass

        return {
            "ok": True,
            "uploaded": True,
            "already_exists": False,
            "object_uri": obj_uri,
            "archive_bytes": archive_bytes,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }
    finally:
        tmp_archive.unlink(missing_ok=True)
        tmp_meta.unlink(missing_ok=True)


def pool_dir_for_key(pools_dir: Path, pool_key: str) -> Path:
    """Deterministic filesystem-safe directory path for a `(lean_toolchain, mathlib_rev)` pool."""
    tc, _, rev = pool_key.partition("|")
    tc_slug = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in tc).strip("_")[:48] or "lean"
    rev_slug = (rev[:12] if rev else "nomathlib")
    digest = hashlib.sha256(pool_key.encode("utf-8")).hexdigest()[:10]
    return Path(pools_dir).resolve() / f"{tc_slug}__{rev_slug}__{digest}"


def cslib_pool_dir_for_key(pools_dir: Path, pool_key: str) -> Path:
    """Deterministic filesystem-safe directory path for a pre-warmed CSLib `.olean` overlay pool."""
    parts = pool_key.split("|")
    tc = parts[0] if parts else ""
    crev_part = parts[2] if len(parts) >= 3 else ""
    crev = crev_part.removeprefix("cslib:")
    tc_slug = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in tc).strip("_")[:40] or "lean"
    crev_clean = "".join(ch for ch in crev if ch in "0123456789abcdefABCDEF")
    crev_slug = (crev_clean[:12] if crev_clean else "nocslib")
    digest = hashlib.sha256(pool_key.encode("utf-8")).hexdigest()[:10]
    root = Path(pools_dir).resolve()
    cand = (root / f"{tc_slug}__cslib_{crev_slug}__{digest}").resolve()
    if not cand.is_relative_to(root):
        raise ValueError(f"CSLib pool path escaped pools_dir: {cand}")
    return cand


def _cslib_pool_links_intact(pool_dir: Path) -> bool:
    """Return False if any package symlink inside a ready CSLib overlay pool is dangling."""
    pkgs_dir = pool_dir / ".lake" / "packages"
    if not pkgs_dir.is_dir():
        return True
    try:
        for entry in pkgs_dir.iterdir():
            if entry.is_symlink() and not entry.exists():
                return False
            if entry.is_dir():
                for child in entry.iterdir():
                    if child.is_symlink() and not child.exists():
                        return False
    except OSError:
        return False
    return True


def _measure_dir_oleans(root: Path) -> tuple[int, int]:
    olean_cnt = 0
    total_bytes = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            fp = Path(dirpath) / fn
            try:
                st = fp.lstat()
            except OSError:
                continue
            total_bytes += st.st_size
            if fn.endswith(".olean"):
                olean_cnt += 1
    return olean_cnt, total_bytes


def find_ready_pool_dir(
    t0_db_path: Path,
    pools_dir: Path,
    *,
    lean_toolchain: str,
    mathlib_rev: str | None,
) -> Path | None:
    """Return path to a ready base pool on disk (and bump `last_used_at_utc`) if available."""
    if not mathlib_rev:
        return None
    pk = make_pool_key(lean_toolchain, mathlib_rev)
    t0_db = Path(t0_db_path)
    pool_path: Path | None = None

    if t0_db.is_file():
        try:
            conn = _connect_ro(t0_db)
            try:
                row = conn.execute(
                    "SELECT pool_dir, status FROM t0_base_pools WHERE pool_key = ?",
                    (pk,),
                ).fetchone()
                if row and str(row[1]) == "ready":
                    cand = Path(str(row[0]))
                    if cand.is_dir() and (cand / ".lake").is_dir():
                        pool_path = cand
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    if pool_path is None:
        cand = pool_dir_for_key(pools_dir, pk)
        if cand.is_dir() and (cand / ".lake" / "build").is_dir():
            pool_path = cand

    if pool_path is not None and t0_db.is_file():
        try:
            conn_w = _connect_rw(t0_db)
            try:
                conn_w.execute(
                    "UPDATE t0_base_pools SET last_used_at_utc = ? WHERE pool_key = ?",
                    (utcnow_iso(), pk),
                )
                conn_w.commit()
            finally:
                conn_w.close()
        except sqlite3.Error:
            pass
    return pool_path


def find_ready_pool_for_toolchain(
    t0_db_path: Path,
    pools_dir: Path,
    *,
    lean_toolchain: str,
) -> tuple[Path, str] | None:
    """Find the most-recently-used ready Mathlib pool matching `lean_toolchain` (for manifest-less repos)."""
    tc_norm = normalize_toolchain_id(lean_toolchain)
    if not tc_norm:
        return None
    t0_db = Path(t0_db_path)
    if t0_db.is_file():
        try:
            conn = _connect_ro(t0_db)
            try:
                cols = {str(c[1]) for c in conn.execute("PRAGMA table_info(t0_base_pools)").fetchall()}
                cslib_filter = "AND COALESCE(cslib_rev, '') = ''" if "cslib_rev" in cols else ""
                kind_filter = "AND COALESCE(pool_kind, 'mathlib') = 'mathlib'" if "pool_kind" in cols else ""
                rows = conn.execute(
                    f"""
                    SELECT pool_dir, mathlib_rev
                    FROM t0_base_pools
                    WHERE status = 'ready' AND lean_toolchain = ? AND COALESCE(mathlib_rev, '') != ''
                          {cslib_filter} {kind_filter}
                    ORDER BY last_used_at_utc DESC, olean_count DESC
                    """,
                    (tc_norm,),
                ).fetchall()
                for pdir_s, mrev_s in rows:
                    cand = Path(str(pdir_s))
                    if cand.is_dir() and (cand / ".lake" / "build").is_dir():
                        return cand, str(mrev_s)
            finally:
                conn.close()
        except sqlite3.Error:
            pass
    # Fallback filesystem scan of pools_dir matching normalized toolchain slug
    p_root = Path(pools_dir)
    if p_root.is_dir():
        tc_slug = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in tc_norm).strip("_")[:48]
        for entry in sorted(p_root.iterdir()):
            if (
                entry.is_dir()
                and entry.name.startswith(f"{tc_slug}__")
                and "__cslib_" not in entry.name
                and (entry / ".lake" / "build").is_dir()
            ):
                parts = entry.name.split("__")
                rev_guess = parts[1] if len(parts) >= 2 else ""
                return entry, rev_guess
    return None


_GCS_POOL_INDEX_LOCK = threading.Lock()
_GCS_POOL_INDEX_CACHE: dict[tuple[str, str], tuple[float, list[str]]] = {}


def _list_gcs_pool_meta_uris(
    base_uri: str,
    *,
    platform_tag: str | None = None,
    ttl_s: float = 180.0,
) -> list[str]:
    """List `<base_uri>/v1/<platform>/*.meta.json` with a short in-process TTL cache."""
    plat = (platform_tag or _pool_cache_platform_tag()).strip()
    ckey = (base_uri.rstrip("/"), plat)
    now = time.monotonic()
    with _GCS_POOL_INDEX_LOCK:
        cached = _GCS_POOL_INDEX_CACHE.get(ckey)
        if cached is not None and (now - cached[0]) < ttl_s:
            return list(cached[1])
    env = _build_env({"CLOUDSDK_CORE_DISABLE_PROMPTS": "1"})
    cli = _find_gcs_cli(env)
    if cli is None:
        return []
    cli_kind, cli_bin = cli
    prefix_glob = f"{base_uri.rstrip('/')}/v1/{plat}/*.meta.json"
    cmd = [cli_bin, "storage", "ls", prefix_glob] if cli_kind == "gcloud" else [cli_bin, "ls", prefix_glob]
    try:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=20.0)
    except (subprocess.TimeoutExpired, OSError):
        return []
    uris = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip().endswith(".meta.json")]
    with _GCS_POOL_INDEX_LOCK:
        _GCS_POOL_INDEX_CACHE[ckey] = (time.monotonic(), uris)
    return list(uris)


def find_or_restore_gcs_pool_for_toolchain(
    t0_db_path: Path,
    pools_dir: Path,
    *,
    lean_toolchain: str,
    gcs_cache_uri: str | None = None,
    timeout_s: float = 240.0,
) -> tuple[Path, str] | None:
    """Find a local ready Mathlib pool for `lean_toolchain`, or restore one from GCS if available.

    Used for manifest-less repos (`mathlib_rev=None`) that declare `require mathlib` in their
    lakefile so offline bwrap builds can seed a compatible pre-warmed Mathlib pool without hitting GitHub.
    """
    local_hit = find_ready_pool_for_toolchain(t0_db_path, pools_dir, lean_toolchain=lean_toolchain)
    if local_hit is not None:
        return local_hit
    tc_norm = normalize_toolchain_id(lean_toolchain)
    if not tc_norm:
        return None
    try:
        eff_gcs = resolve_t0_pool_gcs_uri(gcs_cache_uri)
    except ValueError:
        return None
    if not eff_gcs:
        return None
    tc_slug = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in tc_norm).strip("_")[:48]
    if not tc_slug:
        return None
    meta_uris = _list_gcs_pool_meta_uris(eff_gcs)
    cand_uri = ""
    for uri in meta_uris:
        fname = uri.rsplit("/", 1)[-1]
        if fname.startswith(f"{tc_slug}__") and "__cslib_" not in fname:
            cand_uri = uri
            break
    if not cand_uri:
        return None
    env = _build_env({"CLOUDSDK_CORE_DISABLE_PROMPTS": "1"})
    cli = _find_gcs_cli(env)
    if cli is None:
        return None
    cli_kind, cli_bin = cli
    cat_cmd = [cli_bin, "storage", "cat", cand_uri] if cli_kind == "gcloud" else [cli_bin, "cat", cand_uri]
    try:
        proc = subprocess.run(cat_cmd, env=env, capture_output=True, text=True, timeout=20.0)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        meta = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    mrev = str(meta.get("mathlib_rev") or "").strip().lower()
    if not mrev:
        return None
    wres = warm_mathlib_pool(
        pools_dir,
        t0_db_path,
        lean_toolchain=tc_norm,
        mathlib_rev=mrev,
        timeout_s=timeout_s,
        warm_header_snapshots=False,
        gcs_cache_uri=eff_gcs,
    )
    if wres.get("ok") and wres.get("pool_dir"):
        pdir = Path(str(wres["pool_dir"]))
        if pdir.is_dir() and (pdir / ".lake" / "build").is_dir():
            return pdir, mrev
    return None


def _find_ready_cslib_pool_match(
    t0_db_path: Path,
    pools_dir: Path,
    *,
    lean_toolchain: str,
    cslib_rev: str | None = None,
    mathlib_rev: str | None = None,
) -> tuple[Path, str, str | None] | None:
    """Return `(pool_path, pool_key, mathlib_rev)` for an intact ready CSLib pool and touch LRU timestamps."""
    tc_norm = normalize_toolchain_id(lean_toolchain) if (lean_toolchain or "").strip() else ""
    if not tc_norm:
        return None
    crev = (cslib_rev or "").strip().lower()
    mrev = (mathlib_rev or "").strip().lower() or None
    t0_db = Path(t0_db_path)
    pool_path: Path | None = None
    matched_key: str | None = None
    matched_mrev: str | None = mrev

    def _is_valid_cand(cand: Path) -> bool:
        return cand.is_dir() and (cand / ".lake" / "build").is_dir() and _cslib_pool_links_intact(cand)

    if t0_db.is_file():
        try:
            conn = _connect_ro(t0_db)
            try:
                cols = {str(c[1]) for c in conn.execute("PRAGMA table_info(t0_base_pools)").fetchall()}
                if crev and mrev:
                    pk = make_cslib_pool_key(tc_norm, mrev, crev)
                    row = conn.execute(
                        "SELECT pool_key, pool_dir, status, mathlib_rev FROM t0_base_pools WHERE pool_key = ?",
                        (pk,),
                    ).fetchone()
                    if row and str(row[2]) == "ready":
                        cand = Path(str(row[1]))
                        if _is_valid_cand(cand):
                            matched_key = str(row[0])
                            matched_mrev = (str(row[3] or "").strip() or mrev)
                            pool_path = cand
                if pool_path is None and crev and "cslib_rev" in cols:
                    rows = conn.execute(
                        """
                        SELECT pool_key, pool_dir, mathlib_rev
                        FROM t0_base_pools
                        WHERE status = 'ready' AND lean_toolchain = ? AND LOWER(COALESCE(cslib_rev, '')) = ?
                        ORDER BY last_used_at_utc DESC, olean_count DESC
                        """,
                        (tc_norm, crev),
                    ).fetchall()
                    for pk_s, pdir_s, mrev_s in rows:
                        cand = Path(str(pdir_s))
                        if _is_valid_cand(cand):
                            matched_key = str(pk_s)
                            matched_mrev = (str(mrev_s or "").strip() or mrev)
                            pool_path = cand
                            break
                if pool_path is None and not crev and "pool_kind" in cols:
                    rows = conn.execute(
                        """
                        SELECT pool_key, pool_dir, mathlib_rev
                        FROM t0_base_pools
                        WHERE status = 'ready' AND pool_kind = 'cslib' AND lean_toolchain = ?
                        ORDER BY last_used_at_utc DESC, olean_count DESC
                        """,
                        (tc_norm,),
                    ).fetchall()
                    for pk_s, pdir_s, mrev_s in rows:
                        cand = Path(str(pdir_s))
                        if _is_valid_cand(cand):
                            matched_key = str(pk_s)
                            matched_mrev = (str(mrev_s or "").strip() or mrev)
                            pool_path = cand
                            break
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    if pool_path is None and crev and mrev:
        pk = make_cslib_pool_key(tc_norm, mrev, crev)
        cand = cslib_pool_dir_for_key(pools_dir, pk)
        if _is_valid_cand(cand):
            matched_key = pk
            matched_mrev = mrev
            pool_path = cand

    if pool_path is not None and matched_key and t0_db.is_file():
        now = utcnow_iso()
        try:
            conn_w = _connect_rw(t0_db)
            try:
                conn_w.execute(
                    "UPDATE t0_base_pools SET last_used_at_utc = ? WHERE pool_key = ?",
                    (now, matched_key),
                )
                if matched_mrev:
                    backing_pk = make_pool_key(tc_norm, matched_mrev)
                    conn_w.execute(
                        "UPDATE t0_base_pools SET last_used_at_utc = ? WHERE pool_key = ?",
                        (now, backing_pk),
                    )
                conn_w.commit()
            finally:
                conn_w.close()
        except sqlite3.Error:
            pass
    if pool_path is None or matched_key is None:
        return None
    return pool_path, matched_key, matched_mrev


def find_ready_cslib_pool_dir(
    t0_db_path: Path,
    pools_dir: Path,
    *,
    lean_toolchain: str,
    cslib_rev: str | None = None,
    mathlib_rev: str | None = None,
) -> Path | None:
    """Return path to a ready pre-warmed CSLib `.olean` overlay pool (and bump `last_used_at_utc`)."""
    match = _find_ready_cslib_pool_match(
        t0_db_path,
        pools_dir,
        lean_toolchain=lean_toolchain,
        cslib_rev=cslib_rev,
        mathlib_rev=mathlib_rev,
    )
    return match[0] if match is not None else None


def synthesize_mathlib_manifest(
    pool_dir: Path,
    project_dir: Path,
    *,
    mathlib_rev: str = "",
    repo_root: Path | None = None,
) -> bool:
    """Generate a valid `lake-manifest.json` from a warmed Mathlib pool for manifest-less Mathlib repos."""
    proj_p = Path(project_dir).resolve()
    dst_manifest = proj_p / "lake-manifest.json"
    if dst_manifest.is_file():
        return False
    pool_manifest = Path(pool_dir) / "lake-manifest.json"
    if not pool_manifest.is_file():
        return False
    try:
        pm = json.loads(pool_manifest.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(pm, dict):
        return False
    rev = mathlib_rev.strip()
    if not rev:
        try:
            res = subprocess.run(
                ["git", "-C", str(pool_dir), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=5.0,
            )
            if res.returncode == 0:
                rev = res.stdout.strip()
        except Exception:
            rev = ""
    if not rev:
        return False
    pkgs = list(pm.get("packages") or [])
    if not any(isinstance(p, dict) and str(p.get("name") or "").lower() == "mathlib" for p in pkgs):
        pkgs.append(
            {
                "url": MATHLIB_GIT_URL,
                "type": "git",
                "subDir": None,
                "scope": "leanprover-community",
                "rev": rev,
                "name": "mathlib",
                "manifestFile": "lake-manifest.json",
                "inputRev": rev,
                "inherited": False,
                "configFile": (
                    "lakefile.toml"
                    if (Path(pool_dir) / "lakefile.toml").is_file() and not (Path(pool_dir) / "lakefile.lean").is_file()
                    else "lakefile.lean"
                ),
            }
        )
    dst_pkgs = resolve_project_packages_dir(proj_p, repo_root=repo_root)
    packages_dir_rel = os.path.relpath(dst_pkgs, proj_p).replace("\\", "/")
    doc = {
        "version": pm.get("version", "1.1.0"),
        "packagesDir": packages_dir_rel,
        "packages": pkgs,
    }
    dst_manifest.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return True


def list_pool_header_snapshots(
    pool_dir: Path,
    *,
    lean_toolchain: str,
    mathlib_rev: str | None = None,
    elan_home: str | None = None,
) -> dict[str, Path]:
    """Return `{canonical_header_str: snap_path}` for ready header snapshots inside `pool_dir`."""
    return list_ready_header_snapshots(
        pool_snapshots_dir(pool_dir),
        lean_toolchain=lean_toolchain,
        mathlib_rev=mathlib_rev,
        elan_home=elan_home,
    )


def _symlink_pkg_with_writable_git(src_pkg: Path, dst_pkg: Path) -> None:
    """Create a ~1 ms zero-copy symlinked package dir with writable `.git` & `.lake/config` shims.

    Inside read-only `bwrap --ro-bind / /`:
      - Lake runs `git remote set-url origin ...` whenever a community repo's `lake-manifest.json`
        spells a git URL differently (e.g. with/without `.git`), requiring writable `.git/config`.
      - Lean 4.27+ Lake writes compiled package config caches under `.lake/config/<pkg>` and
        `.lake/*.trace` inside dependency packages (e.g. `.lake/packages/mathlib/.lake/config/mathlib`).
    Keeping `.lake/build`, `.lake/packages`, and source directories as top-level symlinks while
    giving `.git/config` and `.lake/config` tiny writable copies inside the ephemeral workspace
    prevents `Read-only file system (error code: 30)` failures at near-zero disk cost.
    """
    dst_pkg.mkdir(parents=True, exist_ok=True)
    for entry in sorted(src_pkg.iterdir()):
        if entry.name == POOL_SNAPSHOTS_DIRNAME:
            continue
        dst_e = dst_pkg / entry.name
        if dst_e.exists() or dst_e.is_symlink():
            continue
        if entry.name == ".git" and entry.is_dir():
            dst_e.mkdir(parents=True, exist_ok=True)
            for g_entry in sorted(entry.iterdir()):
                dst_g = dst_e / g_entry.name
                if dst_g.exists() or dst_g.is_symlink():
                    continue
                if g_entry.name in ("config", "HEAD", "FETCH_HEAD") and g_entry.is_file():
                    shutil.copy2(g_entry, dst_g)
                else:
                    os.symlink(g_entry, dst_g)
        elif entry.name == ".lake" and entry.is_dir():
            dst_e.mkdir(parents=True, exist_ok=True)
            for l_entry in sorted(entry.iterdir()):
                dst_l = dst_e / l_entry.name
                if dst_l.exists() or dst_l.is_symlink():
                    continue
                if l_entry.name == "config" and l_entry.is_dir():
                    shutil.copytree(l_entry, dst_l, symlinks=True)
                elif l_entry.is_file():
                    try:
                        if l_entry.stat().st_size <= 4 * 1024 * 1024:
                            shutil.copy2(l_entry, dst_l)
                        else:
                            os.symlink(l_entry, dst_l)
                    except OSError:
                        os.symlink(l_entry, dst_l)
                else:
                    os.symlink(l_entry, dst_l)
            (dst_e / "config").mkdir(parents=True, exist_ok=True)
        else:
            os.symlink(entry, dst_e)


def _detect_patched_package_stems(project_dir: Path) -> set[str]:
    """Return lowercased patch stems from `project_dir/[Pp]atches/*.patch` (e.g. `iut-lean4341`)."""
    proj = Path(project_dir)
    if not proj.is_dir():
        return set()
    stems: set[str] = set()
    try:
        for entry in proj.iterdir():
            if not entry.is_dir() or entry.name.lower() != "patches":
                continue
            for p in entry.iterdir():
                if p.is_file() and p.suffix.lower() == ".patch":
                    stems.add(p.stem.lower())
    except OSError:
        return set()
    return stems


def _pkg_has_project_patch(pkg_name: str, patch_stems: set[str]) -> bool:
    """Return True iff `pkg_name` matches a compatibility patch under `project_dir/patches/`."""
    if not patch_stems:
        return False
    low = pkg_name.strip("«»").strip().lower()
    if not low:
        return False
    if low in patch_stems:
        return True
    prefix_dash = low + "-"
    prefix_under = low + "_"
    return any(s.startswith(prefix_dash) or s.startswith(prefix_under) for s in patch_stems)


_SUBPKG_DISCOVERY_SKIP_DIRS = frozenset(
    {
        ".git",
        ".lake",
        "build",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".github",
        ".cache",
        "target",
        "dist",
        POOL_SNAPSHOTS_DIRNAME,
    }
)


def _discover_nested_subpackages(
    src_root: Path,
    *,
    max_depth: int = 3,
    max_dirs_scanned: int = 512,
) -> set[tuple[str, ...]]:
    """Bounded BFS discovering nested Lake subpackages (containing `lakefile.{toml,lean}`) up to `max_depth`."""
    from collections import deque

    found: set[tuple[str, ...]] = set()
    q: deque[tuple[Path, tuple[str, ...]]] = deque([(src_root, ())])
    scanned = 0
    while q and scanned < max_dirs_scanned:
        cur_dir, rel_parts = q.popleft()
        depth = len(rel_parts)
        if depth >= max_depth:
            continue
        try:
            entries = sorted(os.scandir(cur_dir), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            if name in _SUBPKG_DISCOVERY_SKIP_DIRS or name.startswith("."):
                continue
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            scanned += 1
            if scanned > max_dirs_scanned:
                break
            child_path = Path(entry.path)
            child_rel = (*rel_parts, name)
            if (child_path / "lakefile.toml").is_file() or (child_path / "lakefile.lean").is_file():
                found.add(child_rel)
            if len(child_rel) < max_depth:
                q.append((child_path, child_rel))
    return found


def _symlink_pkg_with_writable_lake(
    src_pkg: Path,
    dst_pkg: Path,
    *,
    sub_dir: str | None = None,
    max_subpkg_depth: int = 3,
) -> None:
    """Create a ~1 ms zero-copy symlinked package dir for prefetched source repos with writable `.git` and `.lake`.

    Used for huge prefetched git dependencies (e.g. `PaperLib` 85K files, `TauCeti` 34K files,
    `cslib-frontier` 14K files) inside Lane 2 offline `bwrap`: keeps immutable source trees as
    single top-level symlinks into `pkg_cache_dir` while giving `.git/{config,HEAD,FETCH_HEAD}`
    tiny writable copies and `.lake/` a fresh writable workspace directory.

    When `sub_dir` is specified (e.g. `lake-manifest.json` `"subDir": "lean"` for `OAI` or
    `"third_party/..."`), materializes only the path components along `sub_dir` as writable
    directories with a fresh writable `<sub_dir>/.lake/` so Lake never hits EROFS writing into
    the read-only `/scratch/pkg-cache` bind mount. Also discovers nested sub-packages up to
    depth `max_subpkg_depth` (e.g. `Hammer/HammerCore`, `IsaWitness/model/runtime`) and gives
    every nested sub-package writable ancestor directories and a fresh writable `.lake/`.
    """
    writable_subpkg_paths: set[tuple[str, ...]] = set()
    sub_parts: tuple[str, ...] = ()
    if sub_dir:
        cleaned = str(sub_dir).replace("\\", "/").strip("/")
        raw_parts = [p for p in cleaned.split("/") if p and p not in (".", "..")]
        if raw_parts:
            sub_parts = tuple(raw_parts)
            writable_subpkg_paths.add(sub_parts)

    writable_subpkg_paths.update(_discover_nested_subpackages(src_pkg, max_depth=max_subpkg_depth))
    if sub_parts:
        sub_root = src_pkg.joinpath(*sub_parts)
        if sub_root.is_dir() and not sub_root.is_symlink():
            for nested in _discover_nested_subpackages(sub_root, max_depth=max_subpkg_depth):
                writable_subpkg_paths.add(sub_parts + nested)

    ancestor_dirs: set[tuple[str, ...]] = set()
    for sp in writable_subpkg_paths:
        for i in range(1, len(sp) + 1):
            ancestor_dirs.add(sp[:i])

    def _link_level(cur_src: Path, cur_dst: Path, cur_rel: tuple[str, ...]) -> None:
        is_root = len(cur_rel) == 0
        cur_dst.mkdir(parents=True, exist_ok=True)
        for entry in sorted(cur_src.iterdir()):
            if entry.name in (POOL_SNAPSHOTS_DIRNAME, ".gigalean_ready", ".lake"):
                continue
            dst_e = cur_dst / entry.name
            if dst_e.exists() or dst_e.is_symlink():
                continue
            child_rel = (*cur_rel, entry.name)
            if is_root and entry.name == ".git" and entry.is_dir():
                dst_e.mkdir(parents=True, exist_ok=True)
                for g_entry in sorted(entry.iterdir()):
                    dst_g = dst_e / g_entry.name
                    if dst_g.exists() or dst_g.is_symlink():
                        continue
                    if g_entry.name in ("config", "HEAD", "FETCH_HEAD") and g_entry.is_file():
                        shutil.copy2(g_entry, dst_g)
                    else:
                        os.symlink(g_entry, dst_g)
            elif child_rel in ancestor_dirs and entry.is_dir() and not entry.is_symlink():
                _link_level(entry, dst_e, child_rel)
            else:
                os.symlink(entry, dst_e)
        if is_root or cur_rel in writable_subpkg_paths:
            (cur_dst / ".lake").mkdir(parents=True, exist_ok=True)

    _link_level(src_pkg, dst_pkg, ())


def _copy_file_writable(src: Path, dst: Path) -> None:
    """Copy a single file to a brand-new writable regular file (never hardlinking shared pools)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    try:
        st_mode = src.stat().st_mode & 0o777
        os.chmod(dst, st_mode | 0o600)
    except OSError:
        pass


def _copy_tree_writable(
    src: Path,
    dst: Path,
    *,
    skip_names: frozenset[str] = frozenset(),
) -> None:
    """Real byte-copy `src` into `dst`, dereferencing symlinks so every output file is an independent writable inode.

    CRITICAL SOUNDNESS/SAFETY INVARIANT: Never hardlinks into shared `/scratch/pools`,
    `/scratch/pkg-cache`, or `/scratch/dep-build-cache` so mutations inside `bwrap` can never
    corrupt shared read-only caches.
    """
    src_real = src.resolve()
    if src_real.is_file():
        _copy_file_writable(src_real, dst)
        return
    if not src_real.is_dir():
        return

    if not skip_names and shutil.which("cp"):
        proc = subprocess.run(
            ["cp", "-R", "-L", str(src_real), str(dst)],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            if shutil.which("chmod"):
                subprocess.run(["chmod", "-R", "u+w", str(dst)], capture_output=True, text=True)
            return
        shutil.rmtree(dst, ignore_errors=True)

    dst.mkdir(parents=True, exist_ok=True)
    for entry in sorted(src_real.iterdir()):
        if entry.name in skip_names:
            continue
        dst_e = dst / entry.name
        try:
            target = entry.resolve(strict=True)
        except OSError:
            continue
        if target.is_dir():
            _copy_tree_writable(target, dst_e)
        elif target.is_file():
            _copy_file_writable(target, dst_e)


def _materialize_symlink_entry_writable(
    entry: Path,
    *,
    skip_names: frozenset[str] = frozenset(),
    keep_symlinks_named: frozenset[str] = frozenset(),
) -> bool:
    """Replace a symlink `entry` with an independent writable copy (never hardlinking source)."""
    if not entry.is_symlink():
        return False
    try:
        real = entry.resolve(strict=True)
    except OSError:
        entry.unlink(missing_ok=True)
        return True
    tmp_dst = entry.parent / f".tmp_rw_{entry.name}_{os.getpid()}_{threading.get_ident()}"
    shutil.rmtree(tmp_dst, ignore_errors=True)
    try:
        if real.is_dir() and keep_symlinks_named:
            tmp_dst.mkdir(parents=True, exist_ok=True)
            for child in sorted(real.iterdir()):
                if child.name in skip_names:
                    continue
                dst_c = tmp_dst / child.name
                if child.name in keep_symlinks_named:
                    os.symlink(child.resolve(), dst_c)
                else:
                    _copy_tree_writable(child, dst_c)
        else:
            _copy_tree_writable(real, tmp_dst, skip_names=skip_names)
        entry.unlink()
        tmp_dst.rename(entry)
        return True
    except Exception:
        shutil.rmtree(tmp_dst, ignore_errors=True)
        return False


def _dereference_symlinks_in_dir(root_dir: Path) -> int:
    """Replace any symlinked files/dirs inside `root_dir` with independent writable copies."""
    replaced = 0
    if not root_dir.is_dir() or root_dir.is_symlink():
        return 0
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dp = Path(dirpath)
        for dn in list(dirnames):
            cand = dp / dn
            if cand.is_symlink():
                if _materialize_symlink_entry_writable(cand):
                    replaced += 1
                dirnames.remove(dn)
        for fn in filenames:
            cand = dp / fn
            if cand.is_symlink():
                if _materialize_symlink_entry_writable(cand):
                    replaced += 1
    return replaced


_ROFS_PKG_PATH_RE = re.compile(r"(?:^|[/\\])packages[/\\]([A-Za-z0-9._-]+)(?:[/\\]|$)")
_ROFS_PKGCACHE_RE = re.compile(r"pkg-cache[/\\]([A-Za-z0-9._-]+?)__[0-9a-fA-F]{8,}")


def materialize_writable_package_builds(
    project_dir: Path,
    *,
    repo_root: Path | None = None,
    err_text: str = "",
) -> list[str]:
    """Convert read-only symlinked pool/pkg-cache packages into writable copies after Lake hits EROFS.

    Preserves pre-built `.olean`/`.trace` files via real copies (NEVER hardlinks!) so Lake only
    rebuilds the few stale modules (e.g. when a project sets custom package-wide `leanOptions`
    causing `importGraph` or `batteries` to rebuild 1 module) without mutating shared pools or
    `pkg-cache`.

    When `err_text` names specific failing packages (via `.lake/packages/<pkg>/`,
    `pkg-cache/<pkg>__<rev>`, or a resolved symlink target inside `err_text`), materializes ONLY
    those packages first. Falls back to remaining symlinked packages (non-`mathlib` before
    `mathlib`) if no named package needed conversion.
    """
    pkgs_dir = resolve_project_packages_dir(project_dir, repo_root=repo_root)
    if not pkgs_dir.is_dir():
        return []

    all_pkgs: dict[str, Path] = {}
    try:
        for entry in sorted(pkgs_dir.iterdir()):
            if entry.name.startswith(".tmp_rw_"):
                continue
            if entry.is_symlink() or entry.is_dir():
                all_pkgs[entry.name] = entry
    except OSError:
        return []
    if not all_pkgs:
        return []

    by_lower = {name.lower(): name for name in all_pkgs}
    matched_names: list[str] = []
    seen_matched: set[str] = set()

    def _add_match(raw_name: str) -> None:
        key = raw_name.strip("«»").strip().lower()
        canonical = by_lower.get(key)
        if canonical and canonical not in seen_matched:
            seen_matched.add(canonical)
            matched_names.append(canonical)

    txt = err_text or ""
    if txt:
        for m in _ROFS_PKG_PATH_RE.finditer(txt):
            _add_match(m.group(1))
        for m in _ROFS_PKGCACHE_RE.finditer(txt):
            _add_match(m.group(1))
        # Also match resolved realpaths (e.g. `/scratch/pools/lean_4_36__<rev>/.lake/build/...` -> `mathlib`).
        for name, p_dir in all_pkgs.items():
            if name in seen_matched:
                continue
            probe_paths: list[Path] = [p_dir, p_dir / ".lake", p_dir / ".lake" / "build"]
            for pp in probe_paths:
                if pp.is_symlink():
                    try:
                        rp = str(pp.resolve())
                    except OSError:
                        continue
                    if rp and rp in txt:
                        _add_match(name)
                        break

    def _materialize_pkg(pkg_dir: Path) -> bool:
        if pkg_dir.is_symlink():
            return _materialize_symlink_entry_writable(
                pkg_dir,
                skip_names=frozenset({POOL_SNAPSHOTS_DIRNAME, ".gigalean_ready"}),
            )
        lake_dir = pkg_dir / ".lake"
        if lake_dir.is_symlink():
            return _materialize_symlink_entry_writable(
                lake_dir,
                skip_names=frozenset({POOL_SNAPSHOTS_DIRNAME}),
                keep_symlinks_named=frozenset({"packages"}),
            )
        build_dir = lake_dir / "build"
        if build_dir.is_symlink():
            return _materialize_symlink_entry_writable(build_dir)
        if build_dir.is_dir():
            if _dereference_symlinks_in_dir(build_dir) > 0:
                return True
        # `.lake/build` is already writable (or absent): EROFS came from a symlinked subdir
        # (e.g. deep nested subpackage or generated files) or a symlinked `.lake`/`.git` entry.
        changed = False
        try:
            top_entries = sorted(pkg_dir.iterdir())
        except OSError:
            return False
        symlink_entries = [e for e in top_entries if e.is_symlink() and e.name not in (".lake", ".git")]
        if txt and symlink_entries:
            targeted = []
            for e in symlink_entries:
                try:
                    rp = str(e.resolve())
                except OSError:
                    rp = ""
                if (f"/{e.name}/" in txt or f"/{e.name}:" in txt) or (rp and rp in txt):
                    targeted.append(e)
            for e in targeted:
                if _materialize_symlink_entry_writable(e):
                    changed = True
        if not changed:
            for e in symlink_entries:
                if _materialize_symlink_entry_writable(e):
                    changed = True
        if not changed and lake_dir.is_dir():
            for l_e in sorted(lake_dir.iterdir()):
                if l_e.name == "packages" or not l_e.is_symlink():
                    continue
                if _materialize_symlink_entry_writable(l_e):
                    changed = True
        if not changed and (pkg_dir / ".git").is_dir():
            for g_e in sorted((pkg_dir / ".git").iterdir()):
                if g_e.is_symlink() and g_e.name != "objects":
                    if _materialize_symlink_entry_writable(g_e):
                        changed = True
        return changed

    # When EROFS hits any core non-`mathlib` Mathlib pool subpackage (`batteries`, `importGraph`,
    # `aesop`, `Qq`, etc.), custom package-wide `leanOptions` almost always invalidate the other
    # tiny core pool subpackages too. Batch-materialize all still-symlinked core non-`mathlib`
    # subpackages (<1s total on NVMe) in one retry instead of burning retries one package at a time,
    # while still deferring multi-GB `mathlib` unless `mathlib` itself was named in `err_text`.
    core_non_mathlib = _CORE_MATHLIB_POOL_PKG_NAMES - {"mathlib"}
    if any(n.lower() in core_non_mathlib for n in matched_names):
        for name, p_dir in all_pkgs.items():
            if name in seen_matched or name.lower() not in core_non_mathlib:
                continue
            if p_dir.is_symlink() or (p_dir / ".lake").is_symlink() or (p_dir / ".lake" / "build").is_symlink():
                seen_matched.add(name)
                matched_names.append(name)

    materialized: list[str] = []
    for name in matched_names:
        if _materialize_pkg(all_pkgs[name]):
            materialized.append(name)
    if materialized:
        return materialized

    # Fallback when `err_text` didn't identify a still-symlinked package: materialize remaining
    # symlinked non-`mathlib` packages first, leaving `mathlib` (~4.5 GB) for a subsequent retry
    # only if no smaller symlinked package remains.
    non_mathlib = [n for n in all_pkgs if n.lower() != "mathlib"]
    for name in non_mathlib:
        p_dir = all_pkgs[name]
        if p_dir.is_symlink() or (p_dir / ".lake").is_symlink() or (p_dir / ".lake" / "build").is_symlink():
            if _materialize_pkg(p_dir):
                materialized.append(name)
    if materialized:
        return materialized

    mathlib_name = by_lower.get("mathlib")
    if mathlib_name and _materialize_pkg(all_pkgs[mathlib_name]):
        materialized.append(mathlib_name)
    return materialized


def _normalize_git_cache_url(url: str) -> str:
    """Normalize HTTPS git URL for cache-key deduplication (strips trailing `/` and `.git`)."""
    u = (url or "").strip().rstrip("/")
    if u.lower().endswith(".git"):
        u = u[:-4]
    return u.lower()


def _copy_parent_path_pkg(cand: Path, dst_pkg: Path, *, proj_p: Path) -> None:
    """Materialize a local `../` path dependency into `dst_pkg`, guarding against self-recursion when `cand` is an ancestor of `proj_p`."""
    cand_real = cand.resolve()
    proj_real = proj_p.resolve()
    if proj_real == cand_real or proj_real.is_relative_to(cand_real):
        # `cand` is an ancestor directory (e.g. `dir = ".."` pointing to repo root):
        # skip `proj_p`'s top-level branch as well as `.git`/`.lake` so we never recurse into `dst_pkg`.
        rel_proj = proj_real.relative_to(cand_real)
        skip_top = rel_proj.parts[0] if rel_proj.parts else ""
        dst_pkg.mkdir(parents=True, exist_ok=True)
        for entry in sorted(cand_real.iterdir()):
            if entry.name in (".git", ".lake", skip_top):
                continue
            dst_e = dst_pkg / entry.name
            if dst_e.exists() or dst_e.is_symlink():
                continue
            if entry.is_symlink():
                try:
                    os.symlink(os.readlink(entry), dst_e)
                except OSError:
                    pass
            elif entry.is_dir():
                if not _cp_hardlink_dir(entry, dst_e):
                    shutil.rmtree(dst_e, ignore_errors=True)
                    shutil.copytree(entry, dst_e, ignore=shutil.ignore_patterns(".git", ".lake"), symlinks=True)
            else:
                try:
                    os.link(entry, dst_e)
                except OSError:
                    shutil.copy2(entry, dst_e)
        return
    if not _cp_hardlink_dir(cand_real, dst_pkg):
        shutil.rmtree(dst_pkg, ignore_errors=True)
        shutil.copytree(cand_real, dst_pkg, ignore=shutil.ignore_patterns(".git", ".lake"), symlinks=True)


def _read_git_head_rev(pkg_dir: Path) -> str:
    """Fast sub-millisecond read of a package checkout's checked-out commit SHA (empty if unknown)."""
    head_file = pkg_dir / ".git" / "HEAD"
    try:
        if head_file.is_file():
            raw = head_file.read_text(encoding="utf-8", errors="ignore").strip()
            if _SAFE_GIT_REV_RE.match(raw):
                return raw.lower()
    except OSError:
        pass
    if not (pkg_dir / ".git").exists():
        return ""
    try:
        proc = subprocess.run(
            ["git", "-C", str(pkg_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if proc.returncode == 0:
            rev = proc.stdout.strip().lower()
            if _SAFE_GIT_REV_RE.match(rev):
                return rev
    except Exception:
        pass
    return ""


def resolve_project_packages_dir(
    project_dir: Path,
    *,
    repo_root: Path | None = None,
) -> Path:
    """Resolve Lake's `packagesDir` for `project_dir`, honoring monorepo parent paths inside `repo_root`.

    Many monorepos (e.g. `Florian-Fr/Lean`, `anthropics/FlashProve`, `Goldbach-Proofs/binary-goldbach-chowla`)
    declare `"packagesDir": "../../.lake/packages"` or `"../lean/.lake/packages"` in `lake-manifest.json`
    (or `lakefile.toml`). Whenever that relative path stays strictly inside `repo_root` (and never
    collides with `repo_root` or `project_dir` itself), honor it so pools, prefetched git deps, and
    dep-build-caches materialize where `lake build --offline` actually looks.
    """
    proj_p = Path(project_dir).resolve()
    bound_p = Path(repo_root).resolve() if repo_root is not None else proj_p
    if not proj_p.is_relative_to(bound_p):
        bound_p = proj_p
    default_dir = proj_p / ".lake" / "packages"
    raw_rel = ""
    manifest_p = proj_p / "lake-manifest.json"
    if manifest_p.is_file():
        try:
            doc = json.loads(manifest_p.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                raw_rel = str(doc.get("packagesDir") or "").strip()
        except Exception:
            raw_rel = ""
    if not raw_rel:
        toml_p = proj_p / "lakefile.toml"
        if toml_p.is_file():
            try:
                m_pd = re.search(r'^\s*packagesDir\s*=\s*"([^"]+)"', toml_p.read_text(encoding="utf-8", errors="replace"), re.MULTILINE)
                if m_pd:
                    raw_rel = m_pd.group(1).strip()
            except OSError:
                raw_rel = ""
    if not raw_rel or raw_rel.startswith(("/", "\\")) or ":" in raw_rel.split("/", 1)[0]:
        return default_dir
    cand = (proj_p / raw_rel).resolve()
    if not cand.is_relative_to(bound_p) or cand == bound_p or cand == proj_p:
        return default_dir
    return cand


def seed_workspace_from_pool(
    pool_dir: Path,
    project_dir: Path,
    *,
    mode: str = "hardlink",
    skip_mathlib_self: bool = False,
    repo_root: Path | None = None,
) -> dict[str, int]:
    """Overlay pre-warmed Mathlib `.lake` artifacts into `project_dir`.

    Modes:
      - `hardlink` (default): Uses native Linux `cp -al` (~2.8s vs 650s Python walk) when
        destination directories don't exist yet, falling back to non-clobbering Python
        `os.link` / `shutil.copy2` so existing project files are never overwritten. Keeps
        all paths strictly inside `project_dir` (compatible with `turbo-lean ci-verify`).
      - `symlink`: ~30 ms zero-copy symlinks for immutable pool packages (`mathlib`,
        `batteries`, `aesop`, `Qq`, etc.) with tiny writable `.git/config` shims plus
        `cp -al`/copy for writable packages (`proofwidgets`). Ideal for offline `bwrap`
        + `lake build` Lane 2 verification.
    """
    src_pool = Path(pool_dir).resolve()
    dst_proj = Path(project_dir).resolve()
    stats = {"hardlinked": 0, "symlinked": 0, "copied": 0, "skipped": 0}

    if mode == "symlink":
        dst_pkgs = resolve_project_packages_dir(dst_proj, repo_root=repo_root)
        dst_pkgs.mkdir(parents=True, exist_ok=True)
        if not skip_mathlib_self:
            mathlib_dst = dst_pkgs / "mathlib"
            if not mathlib_dst.exists() and not mathlib_dst.is_symlink():
                _symlink_pkg_with_writable_git(src_pool, mathlib_dst)
                stats["symlinked"] += 1
            else:
                stats["skipped"] += 1
        src_pkgs = src_pool / ".lake" / "packages"
        if src_pkgs.is_dir():
            for entry in sorted(src_pkgs.iterdir()):
                dst_p = dst_pkgs / entry.name
                if dst_p.exists() or dst_p.is_symlink():
                    stats["skipped"] += 1
                    continue
                if entry.name in _WRITABLE_POOL_PACKAGES and entry.is_dir():
                    if _cp_hardlink_dir(entry, dst_p):
                        stats["hardlinked"] += 1
                    else:
                        shutil.copytree(entry, dst_p, symlinks=True)
                        stats["copied"] += 1
                elif entry.is_dir():
                    _symlink_pkg_with_writable_git(entry, dst_p)
                    stats["symlinked"] += 1
                else:
                    os.symlink(entry, dst_p)
                    stats["symlinked"] += 1
        return stats

    def _overlay_tree(src_root: Path, dst_root: Path) -> None:
        if not src_root.is_dir():
            return
        if not dst_root.exists() and _cp_hardlink_dir(src_root, dst_root):
            # Remove .git if copied from a package root (keep clean)
            git_sub = dst_root / ".git"
            if git_sub.is_dir():
                shutil.rmtree(git_sub, ignore_errors=True)
            stats["hardlinked"] += 1
            return
        for dirpath, dirnames, filenames in os.walk(src_root):
            dirnames[:] = [d for d in dirnames if d not in (".git", POOL_SNAPSHOTS_DIRNAME)]
            rel_dir = Path(dirpath).relative_to(src_root)
            out_dir = dst_root / rel_dir
            out_dir.mkdir(parents=True, exist_ok=True)
            for fn in filenames:
                src_f = Path(dirpath) / fn
                dst_f = out_dir / fn
                if dst_f.exists() or dst_f.is_symlink():
                    stats["skipped"] += 1
                    continue
                if src_f.is_symlink():
                    try:
                        os.symlink(os.readlink(src_f), dst_f)
                        stats["hardlinked"] += 1
                    except OSError:
                        stats["skipped"] += 1
                    continue
                try:
                    os.link(src_f, dst_f)
                    stats["hardlinked"] += 1
                except OSError:
                    try:
                        shutil.copy2(src_f, dst_f)
                        stats["copied"] += 1
                    except OSError:
                        stats["skipped"] += 1

    # 1. Dependency packages (per-package so pre-existing packages never get clobbered)
    src_pkgs_root = src_pool / ".lake" / "packages"
    dst_pkgs_root = resolve_project_packages_dir(dst_proj, repo_root=repo_root)
    if src_pkgs_root.is_dir():
        dst_pkgs_root.mkdir(parents=True, exist_ok=True)
        for pkg_entry in sorted(src_pkgs_root.iterdir()):
            if pkg_entry.is_dir():
                _overlay_tree(pkg_entry, dst_pkgs_root / pkg_entry.name)

    # 2. Mathlib itself as a package inside project/.lake/packages/mathlib
    if not skip_mathlib_self:
        mathlib_dst = dst_pkgs_root / "mathlib"
        _overlay_tree(src_pool / ".lake" / "build", mathlib_dst / ".lake" / "build")
        _overlay_tree(src_pool / "Mathlib", mathlib_dst / "Mathlib")
        for meta_fn in ("Mathlib.lean", "lakefile.lean", "lakefile.toml", "lake-manifest.json", "lean-toolchain"):
            sf = src_pool / meta_fn
            df = mathlib_dst / meta_fn
            if sf.is_file() and not df.exists():
                df.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(sf, df)
                    stats["hardlinked"] += 1
                except OSError:
                    shutil.copy2(sf, df)
                    stats["copied"] += 1

    return stats


def seed_workspace_from_cslib_pool(
    cslib_pool_dir: Path,
    project_dir: Path,
    *,
    mode: str = "symlink",
    include_transitive_packages: bool = True,
    repo_root: Path | None = None,
) -> dict[str, int]:
    """Overlay a pre-warmed CSLib `.olean` pool into `project_dir`'s Lake `packagesDir`/cslib.

    Also overlays any missing transitive packages (e.g. `mathlib`, `batteries`, `aesop`)
    from `cslib_pool_dir/.lake/packages` without clobbering already-seeded packages.
    """
    src_cslib = Path(cslib_pool_dir).resolve()
    dst_proj = Path(project_dir).resolve()
    dst_pkgs = resolve_project_packages_dir(dst_proj, repo_root=repo_root)
    dst_pkgs.mkdir(parents=True, exist_ok=True)
    stats = {"hardlinked": 0, "symlinked": 0, "copied": 0, "skipped": 0}

    cslib_dst = dst_pkgs / "cslib"
    if mode == "symlink":
        if not cslib_dst.exists() and not cslib_dst.is_symlink():
            _symlink_pkg_with_writable_git(src_cslib, cslib_dst)
            stats["symlinked"] += 1
        else:
            stats["skipped"] += 1
        if include_transitive_packages:
            src_pkgs = src_cslib / ".lake" / "packages"
            if src_pkgs.is_dir():
                for entry in sorted(src_pkgs.iterdir()):
                    dst_p = dst_pkgs / entry.name
                    if dst_p.exists() or dst_p.is_symlink():
                        stats["skipped"] += 1
                        continue
                    real_entry = entry.resolve() if entry.is_symlink() else entry
                    if entry.name in _WRITABLE_POOL_PACKAGES and real_entry.is_dir():
                        if _cp_hardlink_dir(real_entry, dst_p):
                            stats["hardlinked"] += 1
                        else:
                            shutil.copytree(real_entry, dst_p, symlinks=True)
                            stats["copied"] += 1
                    elif real_entry.is_dir():
                        _symlink_pkg_with_writable_git(real_entry, dst_p)
                        stats["symlinked"] += 1
                    else:
                        os.symlink(real_entry, dst_p)
                        stats["symlinked"] += 1
        return stats

    def _overlay_tree(src_root: Path, dst_root: Path, *, _visited: set[Path] | None = None) -> None:
        real_root = src_root.resolve()
        if not real_root.is_dir():
            return
        visited = set(_visited) if _visited is not None else set()
        if real_root in visited:
            return
        visited.add(real_root)

        # Dereference symlinked package subdirectories (e.g. `mathlib/.lake -> <mathlib_pool>/.lake`)
        # so `mode="hardlink"` always materializes self-contained hardlinked/copied files on both Linux and macOS.
        try:
            children = sorted(src_root.iterdir())
        except OSError:
            return
        has_symlink_child = any(c.is_symlink() for c in children)
        if (
            not has_symlink_child
            and not dst_root.exists()
            and not (real_root / POOL_SNAPSHOTS_DIRNAME).exists()
            and _cp_hardlink_dir(real_root, dst_root)
        ):
            git_sub = dst_root / ".git"
            if git_sub.is_dir():
                shutil.rmtree(git_sub, ignore_errors=True)
            stats["hardlinked"] += 1
            return

        dst_root.mkdir(parents=True, exist_ok=True)
        for entry in children:
            if entry.name in (".git", POOL_SNAPSHOTS_DIRNAME):
                continue
            dst_entry = dst_root / entry.name
            target = entry.resolve() if entry.is_symlink() else entry
            if not target.exists():
                stats["skipped"] += 1
                continue
            if target.is_dir():
                _overlay_tree(target, dst_entry, _visited=visited)
            elif target.is_file():
                if dst_entry.exists() or dst_entry.is_symlink():
                    stats["skipped"] += 1
                    continue
                try:
                    os.link(target, dst_entry)
                    stats["hardlinked"] += 1
                except OSError:
                    try:
                        shutil.copy2(target, dst_entry)
                        stats["copied"] += 1
                    except OSError:
                        stats["skipped"] += 1

    if include_transitive_packages:
        src_pkgs = src_cslib / ".lake" / "packages"
        if src_pkgs.is_dir():
            for pkg_entry in sorted(src_pkgs.iterdir()):
                real_pkg = pkg_entry.resolve() if pkg_entry.is_symlink() else pkg_entry
                if real_pkg.is_dir() and not (dst_pkgs / pkg_entry.name).exists():
                    _overlay_tree(real_pkg, dst_pkgs / pkg_entry.name)

    _overlay_tree(src_cslib / ".lake" / "build", cslib_dst / ".lake" / "build")
    _overlay_tree(src_cslib / "Cslib", cslib_dst / "Cslib")
    for meta_fn in ("Cslib.lean", "lakefile.toml", "lakefile.lean", "lake-manifest.json", "lean-toolchain"):
        sf = src_cslib / meta_fn
        df = cslib_dst / meta_fn
        if sf.is_file() and not df.exists():
            df.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(sf, df)
                stats["hardlinked"] += 1
            except OSError:
                shutil.copy2(sf, df)
                stats["copied"] += 1

    return stats


def _format_lake_manifest_name(raw_name: str) -> str:
    """Format a Lake package name for `lake-manifest.json` (wrapping hyphenated names in `«...»`)."""
    clean = (raw_name or "").strip().strip("«»").strip()
    if not clean:
        return ""
    return clean if _PLAIN_LAKE_IDENT_RE.fullmatch(clean) else f"«{clean}»"


def _detect_pkg_config_file(pkg_root: Path) -> str:
    """Detect whether a Lake package directory uses `lakefile.toml` or `lakefile.lean`."""
    toml_p = Path(pkg_root) / "lakefile.toml"
    lean_p = Path(pkg_root) / "lakefile.lean"
    if toml_p.is_file() and not lean_p.is_file():
        return "lakefile.toml"
    if lean_p.is_file():
        return "lakefile.lean"
    return "lakefile.toml" if toml_p.is_file() else "lakefile.lean"


def _resolve_git_tag_rev(
    url: str,
    tag: str,
    *,
    git_env: dict[str, str],
    timeout_s: float = 20.0,
) -> str:
    """Resolve an immutable SemVer/release git tag to its exact 40-hex commit SHA via `git ls-remote`."""
    if not url.startswith("https://") or not _SAFE_GIT_TAG_RE.fullmatch(tag):
        return ""
    try:
        proc = subprocess.run(
            ["git", "ls-remote", "--tags", url, f"refs/tags/{tag}^{{}}", f"refs/tags/{tag}"],
            env=git_env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except Exception:
        return ""
    if proc.returncode != 0:
        return ""
    peeled = ""
    direct = ""
    for line in (proc.stdout or "").splitlines():
        parts = line.strip().split()
        if len(parts) < 2:
            continue
        sha, ref = parts[0].strip().lower(), parts[1].strip()
        if not _SAFE_GIT_REV_RE.fullmatch(sha) or len(sha) != 40:
            continue
        if ref == f"refs/tags/{tag}^{{}}":
            peeled = sha
        elif ref == f"refs/tags/{tag}":
            direct = sha
    return peeled or direct


def _extract_toml_require_entries(toml_path: Path) -> list[dict[str, Any]]:
    """Statically parse pinned `[[require]]` entries from a declarative `lakefile.toml` (zero code execution)."""
    if not toml_path.is_file():
        return []
    try:
        doc = tomllib.loads(toml_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []
    if not isinstance(doc, dict):
        return []
    reqs = doc.get("require")
    if isinstance(reqs, dict):
        reqs = [reqs]
    if not isinstance(reqs, list):
        return []
    out: list[dict[str, Any]] = []
    for req in reqs:
        if not isinstance(req, dict):
            continue
        raw_name = str(req.get("name") or "").strip()
        name = raw_name.strip("«»").strip()
        if not name or not _SAFE_PKG_NAME_RE.match(name) or name in (".", ".."):
            continue
        git_url = str(req.get("git") or "").strip()
        raw_rev = str(req.get("rev") or "").strip()
        raw_path = str(req.get("path") or "").strip()
        sub_dir = str(req.get("subDir") or "").strip() or None
        if git_url and git_url.startswith("https://") and (
            _SAFE_GIT_REV_RE.fullmatch(raw_rev) or _SAFE_GIT_TAG_RE.fullmatch(raw_rev)
        ):
            out.append(
                {
                    "type": "git",
                    "name": _format_lake_manifest_name(name),
                    "url": git_url,
                    "rev": raw_rev,
                    "inputRev": raw_rev,
                    "subDir": sub_dir,
                    "scope": str(req.get("scope") or "").strip(),
                    "_source": "toml",
                }
            )
        elif raw_path:
            out.append(
                {
                    "type": "path",
                    "name": _format_lake_manifest_name(name),
                    "dir": raw_path,
                    "scope": str(req.get("scope") or "").strip(),
                    "_source": "toml",
                }
            )
    return out


def _read_nested_package_deps(pkg_root: Path) -> list[dict[str, Any]]:
    """Read transitive dependencies from a prefetched package's `lake-manifest.json` and declarative `lakefile.toml`."""
    entries: list[dict[str, Any]] = []
    seen_local: set[str] = set()
    m_path = Path(pkg_root) / "lake-manifest.json"
    if m_path.is_file():
        try:
            mdoc = json.loads(m_path.read_text(encoding="utf-8"))
        except Exception:
            mdoc = None
        if isinstance(mdoc, dict) and isinstance(mdoc.get("packages"), list):
            for raw_item in mdoc.get("packages") or []:
                if not isinstance(raw_item, dict):
                    continue
                pkg = raw_item.get("git") if isinstance(raw_item.get("git"), dict) else (
                    raw_item.get("path") if isinstance(raw_item.get("path"), dict) else raw_item
                )
                if not isinstance(pkg, dict):
                    continue
                raw_name = str(pkg.get("name") or raw_item.get("name") or "").strip()
                clean = raw_name.strip("«»").strip()
                if not clean or not _SAFE_PKG_NAME_RE.match(clean) or clean in (".", ".."):
                    continue
                low = clean.lower()
                if low in seen_local:
                    continue
                seen_local.add(low)
                item_copy = dict(pkg)
                item_copy.setdefault("type", str(raw_item.get("type") or ("git" if pkg.get("rev") else "path")))
                item_copy["name"] = _format_lake_manifest_name(clean)
                item_copy["_source"] = "transitive_manifest"
                entries.append(item_copy)
    for toml_req in _extract_toml_require_entries(Path(pkg_root) / "lakefile.toml"):
        clean = str(toml_req.get("name") or "").strip("«»").strip()
        low = clean.lower()
        if clean and low not in seen_local:
            seen_local.add(low)
            entries.append(toml_req)
    return entries


def _remove_path_or_symlink(path: Path) -> None:
    """Safely remove a file, symlink, or directory tree without failing on symlinks."""
    try:
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def _find_case_insensitive_pkg_dir(dst_pkgs: Path, pkg_name: str) -> tuple[str, Path] | None:
    """Locate an existing seeded package directory inside `dst_pkgs` (exact or case-insensitive)."""
    direct = dst_pkgs / pkg_name
    if direct.exists() or direct.is_symlink():
        return pkg_name, direct
    low = pkg_name.lower()
    if not dst_pkgs.is_dir():
        return None
    try:
        for entry in sorted(dst_pkgs.iterdir()):
            if entry.name.lower() == low and (entry.exists() or entry.is_symlink()):
                return entry.name, entry
    except OSError:
        return None
    return None


def _parse_gitmodules_https(repo_dir: Path) -> dict[str, str]:
    """Statically parse `.gitmodules` via stdlib `configparser` (zero git hooks) for safe HTTPS submodules."""
    repo_p = Path(repo_dir).resolve()
    gm_path = repo_p / ".gitmodules"
    if not gm_path.is_file():
        return {}
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(gm_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}
    out: dict[str, str] = {}
    for sec in parser.sections():
        if not sec.strip().lower().startswith("submodule"):
            continue
        raw_path = (parser.get(sec, "path", fallback="") or "").strip().strip('"').strip("'")
        raw_url = (parser.get(sec, "url", fallback="") or "").strip().strip('"').strip("'")
        if not raw_path or not raw_url or not raw_url.startswith("https://"):
            continue
        norm_raw = raw_path.replace("\\", "/")
        if norm_raw.startswith("/") or (len(norm_raw) >= 2 and norm_raw[1] == ":"):
            continue
        norm_path = norm_raw.strip("/")
        if not norm_path or ".." in Path(norm_path).parts:
            continue
        try:
            resolved = (repo_p / norm_path).resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(repo_p) or resolved == repo_p:
            continue
        out[norm_path] = raw_url
    return out


def _read_pinned_submodule_rev(
    repo_dir: Path,
    sub_path: str,
    *,
    git_env: dict[str, str],
) -> str:
    """Read the exact 40-hex `160000` gitlink commit SHA pinned in `HEAD` (or index) for `sub_path`."""
    repo_p = Path(repo_dir).resolve()
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_p), "ls-tree", "HEAD", "--", sub_path],
            env=git_env,
            capture_output=True,
            text=True,
            timeout=10.0,
        )
        if proc.returncode == 0:
            for ln in (proc.stdout or "").splitlines():
                m = _GIT_LS_TREE_SUBMOD_RE.match(ln)
                if m:
                    return m.group(1).lower()
    except Exception:
        pass
    try:
        proc2 = subprocess.run(
            ["git", "-C", str(repo_p), "ls-files", "--stage", "--", sub_path],
            env=git_env,
            capture_output=True,
            text=True,
            timeout=10.0,
        )
        if proc2.returncode == 0:
            for ln in (proc2.stdout or "").splitlines():
                m = _GIT_LS_FILES_SUBMOD_RE.match(ln)
                if m:
                    return m.group(1).lower()
    except Exception:
        pass
    return ""


def _find_matching_submodule(
    rel_in_repo: str,
    gitmodules: dict[str, str],
) -> tuple[str, str, str] | None:
    """Find the longest `.gitmodules` entry matching `rel_in_repo` (`sub_path` or `sub_path/...`)."""
    norm = (rel_in_repo or "").replace("\\", "/").strip("/")
    if not norm or not gitmodules:
        return None
    best_path = ""
    for sub_path in gitmodules:
        if norm == sub_path or norm.startswith(sub_path + "/"):
            if len(sub_path) > len(best_path):
                best_path = sub_path
    if not best_path:
        return None
    inner = norm[len(best_path) + 1 :] if len(norm) > len(best_path) else ""
    return best_path, gitmodules[best_path], inner


def _dir_needs_submodule_populate(target_dir: Path) -> bool:
    """Return True iff `target_dir` is absent or an empty git submodule placeholder directory."""
    if target_dir.is_symlink():
        return not target_dir.exists()
    if not target_dir.exists():
        return True
    if not target_dir.is_dir():
        return False
    try:
        for child in target_dir.iterdir():
            if child.name != ".git":
                return False
        return True
    except OSError:
        return False


def _extract_lakefile_referenced_submodules(
    proj_dir: Path,
    repo_dir: Path,
    gitmodules: dict[str, str],
) -> list[tuple[str, str, str]]:
    """Statically scan `lakefile.{toml,lean}` string path literals for referenced `.gitmodules` paths."""
    if not gitmodules:
        return []
    proj_p = Path(proj_dir).resolve()
    repo_p = Path(repo_dir).resolve()
    found: dict[str, tuple[str, str, str]] = {}
    for lf_name in ("lakefile.toml", "lakefile.lean"):
        lf_path = proj_p / lf_name
        if not lf_path.is_file():
            continue
        try:
            txt = lf_path.read_text(encoding="utf-8", errors="replace")[:131072]
        except OSError:
            continue
        for m in _LAKEFILE_PATH_CHAIN_RE.finditer(txt):
            segs = re.findall(r"""["']([^"'\n]+)["']""", m.group(0))
            if not segs:
                continue
            expr = "/".join(s.strip() for s in segs if s.strip()).replace("\\", "/")
            if not expr or expr.startswith("/") or "://" in expr:
                continue
            try:
                cand = (proj_p / expr).resolve()
            except OSError:
                continue
            if not cand.is_relative_to(repo_p) or cand == repo_p:
                continue
            rel_repo = cand.relative_to(repo_p).as_posix().strip("/")
            match = _find_matching_submodule(rel_repo, gitmodules)
            if match is not None and match[0] not in found:
                found[match[0]] = match
    return list(found.values())


def _fetch_git_rev_to_cache(
    name: str,
    url: str,
    rev: str,
    *,
    cache_root: Path,
    git_env: dict[str, str],
    timeout_s: float,
) -> tuple[Path | None, bool, str]:
    """Thread-safely shallow-fetch an exact pinned HTTPS git commit into `cache_root`.

    Returns `(cached_dir, was_fetched_fresh, error_msg)`.
    """
    norm_url = _normalize_git_cache_url(url)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", (name or "pkg").strip())[:64] or "pkg"
    cache_key = f"{safe_name}__{rev[:16]}_{hashlib.sha256(norm_url.encode('utf-8')).hexdigest()[:8]}"
    cached_dir = cache_root / cache_key
    with _PKG_FETCH_LOCKS_GUARD:
        lock = _PKG_FETCH_LOCKS.setdefault(cache_key, threading.Lock())
    with lock:
        ready_marker = cached_dir / ".gigalean_ready"
        if ready_marker.is_file():
            return cached_dir, False, ""
        shutil.rmtree(cached_dir, ignore_errors=True)
        cached_dir.mkdir(parents=True, exist_ok=True)
        per_cmd_timeout = max(480.0, float(timeout_s))
        for cmd in (
            ["git", "init", "--quiet"],
            ["git", "remote", "add", "origin", url],
            ["git", "fetch", "--depth=1", "--no-tags", "origin", rev],
            ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
        ):
            try:
                p = subprocess.run(
                    cmd,
                    cwd=str(cached_dir),
                    env=git_env,
                    capture_output=True,
                    text=True,
                    timeout=per_cmd_timeout,
                )
            except subprocess.TimeoutExpired:
                shutil.rmtree(cached_dir, ignore_errors=True)
                return None, False, f"prefetch {name} timed out"
            if p.returncode != 0:
                shutil.rmtree(cached_dir, ignore_errors=True)
                return None, False, f"prefetch {name} failed: {(p.stderr or p.stdout).strip()[-160:]}"
        ready_marker.write_text(f"{rev}\n", encoding="utf-8")
        return cached_dir, True, ""


def prefetch_manifest_packages(
    project_dir: Path,
    repo_dir: Path,
    *,
    pkg_cache_dir: Path | None = None,
    link_mode: str = "hardlink",
    timeout_s: float = 120.0,
    max_packages: int = 128,
    keep_parent_paths_in_place: bool = False,
    max_transitive_depth: int = 2,
) -> dict[str, Any]:
    """Safely pre-fetch pinned `lake-manifest.json` packages before entering offline `bwrap`.

    Never executes `lakefile.lean`, `.gitmodules` hooks, or arbitrary Lake code on the host:
      - `type == "git"` with HTTPS URL and pinned hex `rev` (or immutable SemVer tag in declarative
        `lakefile.toml`): shallow-fetched at exact pinned commit SHA into a shared content-keyed
        `pkg_cache_dir`, then linked into `.lake/packages/<name>`.
      - `type == "path"` with relative `dir` (e.g. `../core` in monorepos): validated to stay
        strictly inside `repo_dir`, materialized into `.lake/packages/<name>`, and rewritten
        in workspace-local `lake-manifest.json` (and `lakefile.toml` when simple `path = "..."`)
        to eliminate `..` traversal errors.
      - Broken local/external `type == "path"` Mathlib/core pool dependencies (e.g.
        `dir = "/Users/.../.lake/packages/mathlib"` or `"../../mathlib4"`): when a compatible
        Mathlib base pool has already been seeded into `dst_pkgs`, rewrites workspace-local
        `lake-manifest.json` and `lakefile.{toml,lean}` to `<packagesDir>/<pkg>` and keeps
        inherited core transitive pool revs coherent.
      - Safe pinned HTTPS git submodules (`.gitmodules` + `git ls-tree HEAD` `160000` gitlink SHA):
        when a path dependency or `lakefile.{toml,lean}` `srcDir` points to an empty git submodule
        placeholder inside `repo_dir`, shallow-fetches the exact pinned commit via `pkg_cache_dir`
        and materializes it into `repo_dir / <sub_path>` with writable `.lake/` (zero git hooks).
      - Declarative `lakefile.toml` missing-manifest completion (pure stdlib `tomllib`): if a
        pinned HTTPS git or safe in-repo path `[[require]]` is missing from (or lacks)
        `lake-manifest.json`, fetches/validates it and adds the canonical entry to workspace-local
        `lake-manifest.json`.
      - Bounded recursive transitive manifest prefetching (`depth <= max_transitive_depth`):
        inspects prefetched non-core git packages and in-repo path packages for transitive
        `lake-manifest.json` / declarative `lakefile.toml` dependencies (e.g. `OAI/lean` -> `iut`,
        `folio/quantum-observable-universe/lean` -> `«schoenflies-lean»`), prefetching and
        registering missing transitive entries into workspace-local `lake-manifest.json`.
    """
    from collections import deque

    proj_p = Path(project_dir).resolve()
    repo_p = Path(repo_dir).resolve()
    manifest_p = proj_p / "lake-manifest.json"
    summary: dict[str, Any] = {
        "fetched_git": 0,
        "cached_git": 0,
        "materialized_path": 0,
        "rewritten_external_mathlib": 0,
        "fetched_submodules": 0,
        "cached_submodules": 0,
        "synthesized_from_toml": 0,
        "transitive_added": 0,
        "skipped": 0,
        "errors": [],
    }

    dst_pkgs = resolve_project_packages_dir(proj_p, repo_root=repo_p)
    pkgs_inside_proj = dst_pkgs.is_relative_to(proj_p)
    packages_dir_rel = os.path.relpath(dst_pkgs, proj_p).replace("\\", "/")
    cache_root = Path(pkg_cache_dir).resolve() if pkg_cache_dir is not None else resolve_t0_pkg_cache_dir()
    git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    gitmodules = _parse_gitmodules_https(repo_p)
    populated_submodules: set[str] = set()

    def _populate_submodule_if_needed(sub_path: str, sub_url: str, *, inner_sub_dir: str = "") -> bool:
        if sub_path in populated_submodules:
            return True
        target_sub_dir = (repo_p / sub_path).resolve()
        if not target_sub_dir.is_relative_to(repo_p) or target_sub_dir == repo_p:
            return False
        if not _dir_needs_submodule_populate(target_sub_dir):
            populated_submodules.add(sub_path)
            return True
        pinned_rev = _read_pinned_submodule_rev(repo_p, sub_path, git_env=git_env)
        if not _SAFE_GIT_FULL_SHA_RE.fullmatch(pinned_rev):
            return False
        sub_name = Path(sub_path).name or "submodule"
        cached_sub, fetched_fresh, fetch_err = _fetch_git_rev_to_cache(
            sub_name,
            sub_url,
            pinned_rev,
            cache_root=cache_root,
            git_env=git_env,
            timeout_s=timeout_s,
        )
        if cached_sub is None:
            if fetch_err:
                summary["errors"].append(fetch_err)
            return False
        if fetched_fresh:
            summary["fetched_submodules"] += 1
        else:
            summary["cached_submodules"] += 1

        _remove_path_or_symlink(target_sub_dir)
        target_sub_dir.parent.mkdir(parents=True, exist_ok=True)
        if link_mode == "copy":
            shutil.copytree(
                cached_sub,
                target_sub_dir,
                ignore=shutil.ignore_patterns(".gigalean_ready", POOL_SNAPSHOTS_DIRNAME),
                symlinks=True,
            )
        elif link_mode == "symlink":
            os.symlink(cached_sub, target_sub_dir)
        elif link_mode == "symlink_src":
            _symlink_pkg_with_writable_lake(cached_sub, target_sub_dir, sub_dir=inner_sub_dir or None)
        elif not _cp_hardlink_dir(cached_sub, target_sub_dir):
            shutil.rmtree(target_sub_dir, ignore_errors=True)
            shutil.copytree(
                cached_sub,
                target_sub_dir,
                ignore=shutil.ignore_patterns(".gigalean_ready", POOL_SNAPSHOTS_DIRNAME),
                symlinks=True,
            )
        # Fail-closed: remove any committed build outputs inside the submodule root or subDir.
        _remove_path_or_symlink(target_sub_dir / ".lake" / "build")
        _remove_path_or_symlink(target_sub_dir / "build")
        if inner_sub_dir:
            inner_abs = (target_sub_dir / inner_sub_dir).resolve()
            if inner_abs.is_relative_to(target_sub_dir):
                _remove_path_or_symlink(inner_abs / ".lake" / "build")
                _remove_path_or_symlink(inner_abs / "build")
        populated_submodules.add(sub_path)
        return True

    # Populate any `.gitmodules` entries referenced directly in `lakefile.{toml,lean}` (e.g.
    # `lean_lib BEEP where srcDir := "vendor/BEEP/lean"` in `FormalProof4FHE`) even if not in `lake-manifest.json`.
    if gitmodules:
        for sub_path, sub_url, inner_sub in _extract_lakefile_referenced_submodules(proj_p, repo_p, gitmodules):
            _populate_submodule_if_needed(sub_path, sub_url, inner_sub_dir=inner_sub)

    doc: dict[str, Any] | None = None
    if manifest_p.is_file():
        try:
            loaded = json.loads(manifest_p.read_text(encoding="utf-8"))
        except Exception as exc:
            summary["errors"].append(f"invalid lake-manifest.json: {exc}")
            return summary
        if not isinstance(loaded, dict) or not isinstance(loaded.get("packages"), list):
            return summary
        doc = loaded
    else:
        root_toml_reqs = _extract_toml_require_entries(proj_p / "lakefile.toml")
        if not root_toml_reqs:
            return summary
        doc = {
            "version": "1.1.0",
            "packagesDir": packages_dir_rel,
            "packages": [],
        }

    dst_pkgs.mkdir(parents=True, exist_ok=True)
    patch_stems = _detect_patched_package_stems(proj_p)
    manifest_mutated = False
    path_rewrites: list[tuple[str, str]] = []

    def _record_path_rewrite(old_dir: str, new_dir: str) -> None:
        if not old_dir or old_dir == new_dir:
            return
        pair = (old_dir, new_dir)
        if pair not in path_rewrites:
            path_rewrites.append(pair)
        trimmed = old_dir.rstrip("/")
        if trimmed and trimmed != old_dir and (trimmed, new_dir) not in path_rewrites:
            path_rewrites.append((trimmed, new_dir))
        elif trimmed and (trimmed + "/", new_dir) not in path_rewrites:
            path_rewrites.append((trimmed + "/", new_dir))

    # Queue items: (raw_item, pkg_dict, depth, parent_root, is_from_root_manifest, parent_is_git)
    work_q: deque[tuple[dict[str, Any], dict[str, Any], int, Path, bool, bool]] = deque()
    manifest_pkg_names: set[str] = set()
    manifest_entry_by_lower: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    enqueued_names: set[str] = set()
    rewrote_external_mathlib = False

    def _is_rewritable_external_core_path(low_n: str, raw_d: str, base_p: Path) -> tuple[str, Path] | None:
        if low_n not in _CORE_MATHLIB_POOL_PKG_NAMES or not raw_d:
            return None
        try:
            cand_p = (base_p / raw_d).resolve()
        except OSError:
            return None
        if cand_p.is_dir() and cand_p.is_relative_to(repo_p):
            return None
        return _find_case_insensitive_pkg_dir(dst_pkgs, low_n)

    for raw_item in list(doc.get("packages") or [])[:max_packages]:
        if not isinstance(raw_item, dict):
            continue
        pkg = raw_item.get("git") if isinstance(raw_item.get("git"), dict) else (
            raw_item.get("path") if isinstance(raw_item.get("path"), dict) else raw_item
        )
        if not isinstance(pkg, dict):
            continue
        raw_name = str(pkg.get("name") or raw_item.get("name") or "").strip()
        clean_name = raw_name.strip("«»").strip()
        if clean_name:
            low = clean_name.lower()
            manifest_pkg_names.add(low)
            manifest_entry_by_lower[low] = (raw_item, pkg)
            enqueued_names.add(low)
            p_type0 = str(pkg.get("type") or raw_item.get("type") or ("git" if pkg.get("rev") else "path")).strip().lower()
            if p_type0 == "path" and low == "mathlib":
                if _is_rewritable_external_core_path(low, str(pkg.get("dir") or "").strip(), proj_p) is not None:
                    rewrote_external_mathlib = True
        work_q.append((raw_item, pkg, 0, proj_p, True, False))

    # Append any pinned declarative `lakefile.toml` `[[require]]` entries missing from `lake-manifest.json`,
    # plus any broken external core-pool `path` entry (e.g. `path = "../../mathlib4"` after manifest synthesis).
    for toml_entry in _extract_toml_require_entries(proj_p / "lakefile.toml"):
        clean_name = str(toml_entry.get("name") or "").strip("«»").strip()
        low = clean_name.lower()
        if not clean_name:
            continue
        if low not in enqueued_names:
            enqueued_names.add(low)
            if toml_entry.get("type") == "path" and low == "mathlib":
                if _is_rewritable_external_core_path(low, str(toml_entry.get("dir") or "").strip(), proj_p) is not None:
                    rewrote_external_mathlib = True
            work_q.append((toml_entry, toml_entry, 0, proj_p, False, False))
        elif toml_entry.get("type") == "path":
            raw_d = str(toml_entry.get("dir") or "").strip()
            seeded_hit = _is_rewritable_external_core_path(low, raw_d, proj_p)
            if seeded_hit is not None:
                if low == "mathlib":
                    rewrote_external_mathlib = True
                work_q.append((toml_entry, toml_entry, 0, proj_p, False, False))

    def _enqueue_transitive(pkg_root: Path, *, next_depth: int, parent_is_git: bool) -> None:
        if next_depth > max_transitive_depth or not pkg_root.is_dir():
            return
        patch_stems.update(_detect_patched_package_stems(pkg_root))
        for dep in _read_nested_package_deps(pkg_root):
            c_name = str(dep.get("name") or "").strip("«»").strip()
            low_n = c_name.lower()
            if not c_name or low_n in enqueued_names:
                continue
            enqueued_names.add(low_n)
            work_q.append((dep, dep, next_depth, pkg_root, False, parent_is_git))

    processed_count = 0
    while work_q and processed_count < max_packages:
        raw_item, pkg, depth, parent_root, is_in_manifest, parent_is_git = work_q.popleft()
        processed_count += 1

        raw_name = str(pkg.get("name") or raw_item.get("name") or "").strip()
        # Lake wraps hyphenated Lean identifiers in French guillemets (`«lean-native»`, `«cslib-frontier»`)
        # in lake-manifest.json while materializing them on disk without guillemets.
        name = raw_name.strip("«»").strip()
        if not name or not _SAFE_PKG_NAME_RE.match(name) or name in (".", ".."):
            summary["skipped"] += 1
            continue
        low_name = name.lower()
        dst_pkg = dst_pkgs / name
        pkg_type = str(pkg.get("type") or raw_item.get("type") or ("git" if pkg.get("rev") else "path")).strip().lower()

        if pkg_type == "path":
            raw_dir = str(pkg.get("dir") or "").strip()
            if not raw_dir:
                summary["skipped"] += 1
                continue
            cand = (parent_root / raw_dir).resolve()
            if parent_is_git:
                # For nested path subpackages inside a prefetched git repo (e.g. `Hammer/HammerCore`),
                # keep them scoped inside `parent_root` and scan their own transitive deps only.
                if cand.is_dir() and cand.is_relative_to(parent_root.resolve()):
                    _enqueue_transitive(cand, next_depth=depth + 1, parent_is_git=True)
                summary["skipped"] += 1
                continue

            # If `cand` points inside `repo_p` to an empty/missing git submodule placeholder,
            # safely prefetch the exact pinned HTTPS commit from `.gitmodules` + `git ls-tree HEAD`.
            if cand.is_relative_to(repo_p) and gitmodules:
                cand_rel_repo = cand.relative_to(repo_p).as_posix().strip("/")
                sub_match = _find_matching_submodule(cand_rel_repo, gitmodules)
                if sub_match is not None:
                    sub_path, sub_url, inner_sub = sub_match
                    _populate_submodule_if_needed(sub_path, sub_url, inner_sub_dir=inner_sub)

            if not cand.is_dir() or not cand.is_relative_to(repo_p):
                # Rewrite broken author-local / out-of-repo Mathlib (or core Mathlib pool) path deps
                # (e.g. `/Users/sjm/.../.lake/packages/mathlib`, `../../mathlib4`) to the already-seeded
                # Mathlib pool package under `<packagesDir>/<name>`.
                seeded_hit = _is_rewritable_external_core_path(low_name, raw_dir, parent_root)
                if seeded_hit is not None:
                    actual_pkg_name, actual_dst_pkg = seeded_hit
                    new_rel = f"{packages_dir_rel}/{actual_pkg_name}"
                    cfg_file = _detect_pkg_config_file(actual_dst_pkg)
                    if is_in_manifest:
                        pkg["dir"] = new_rel
                        pkg["configFile"] = cfg_file
                    elif low_name in manifest_entry_by_lower:
                        ex_raw, ex_pkg = manifest_entry_by_lower[low_name]
                        for stale_k in ("url", "rev", "inputRev", "subDir"):
                            ex_pkg.pop(stale_k, None)
                            if ex_raw is not ex_pkg:
                                ex_raw.pop(stale_k, None)
                        ex_pkg["type"] = "path"
                        ex_pkg["dir"] = new_rel
                        ex_pkg["configFile"] = cfg_file
                        if ex_raw is not ex_pkg:
                            ex_raw["type"] = "path"
                    else:
                        new_entry = {
                            "type": "path",
                            "scope": str(pkg.get("scope") or "").strip(),
                            "name": _format_lake_manifest_name(name),
                            "manifestFile": "lake-manifest.json",
                            "inherited": depth > 0,
                            "dir": new_rel,
                            "configFile": cfg_file,
                        }
                        doc["packages"].append(new_entry)
                        manifest_pkg_names.add(low_name)
                        manifest_entry_by_lower[low_name] = (new_entry, new_entry)
                    manifest_mutated = True
                    _record_path_rewrite(raw_dir, new_rel)
                    summary["rewritten_external_mathlib"] += 1
                    if low_name == "mathlib":
                        rewrote_external_mathlib = True
                    continue
                summary["skipped"] += 1
                continue
            # Fail-closed: clean any repo-committed build artifacts in sibling/nested path deps.
            _remove_path_or_symlink(cand / ".lake" / "build")
            _remove_path_or_symlink(cand / "build")
            _enqueue_transitive(cand, next_depth=depth + 1, parent_is_git=False)

            rel_from_proj = os.path.relpath(cand, proj_p).replace("\\", "/")
            if not is_in_manifest and low_name not in manifest_pkg_names:
                new_dir_val = rel_from_proj
                if ".." in Path(rel_from_proj).parts and not keep_parent_paths_in_place and pkgs_inside_proj:
                    if not dst_pkg.exists() and not dst_pkg.is_symlink():
                        _copy_parent_path_pkg(cand, dst_pkg, proj_p=proj_p)
                    new_dir_val = f"{packages_dir_rel}/{name}"
                    summary["materialized_path"] += 1
                new_entry = {
                    "type": "path",
                    "scope": str(pkg.get("scope") or "").strip(),
                    "name": _format_lake_manifest_name(name),
                    "manifestFile": "lake-manifest.json",
                    "inherited": depth > 0,
                    "dir": new_dir_val,
                    "configFile": _detect_pkg_config_file(cand),
                }
                doc["packages"].append(new_entry)
                manifest_pkg_names.add(low_name)
                manifest_entry_by_lower[low_name] = (new_entry, new_entry)
                manifest_mutated = True
                if depth == 0:
                    summary["synthesized_from_toml"] += 1
                else:
                    summary["transitive_added"] += 1
                continue

            if ".." not in Path(raw_dir).parts:
                summary["skipped"] += 1
                continue
            if keep_parent_paths_in_place or not pkgs_inside_proj:
                # Lane 2 mounts `repo_root` writable directly (or the project uses a shared parent
                # `packagesDir`), so sibling `../` path deps work in place without copying them into
                # `.lake/packages/` (which breaks nested `../` relative paths inside those libraries).
                summary["skipped"] += 1
                continue
            if not dst_pkg.exists() and not dst_pkg.is_symlink():
                _copy_parent_path_pkg(cand, dst_pkg, proj_p=proj_p)
            new_rel = f"{packages_dir_rel}/{name}"
            pkg["dir"] = new_rel
            manifest_mutated = True
            _record_path_rewrite(raw_dir, new_rel)
            summary["materialized_path"] += 1
            continue

        if pkg_type != "git":
            summary["skipped"] += 1
            continue

        url = str(pkg.get("url") or "").strip()
        raw_rev = str(pkg.get("rev") or "").strip()
        input_rev = str(pkg.get("inputRev") or raw_rev).strip()
        sub_dir_val = str(pkg.get("subDir") or "").strip() or None
        if not url.startswith("https://"):
            summary["skipped"] += 1
            continue
        if _SAFE_GIT_REV_RE.fullmatch(raw_rev):
            rev = raw_rev.lower()
        elif _SAFE_GIT_TAG_RE.fullmatch(raw_rev):
            rev = _resolve_git_tag_rev(url, raw_rev, git_env=git_env)
            if not rev:
                summary["skipped"] += 1
                continue
        else:
            summary["skipped"] += 1
            continue

        if dst_pkg.exists() or dst_pkg.is_symlink():
            # If a fallback Mathlib/CSLib pool pre-seeded a package at a different commit than
            # `lake-manifest.json` pins (e.g. when verifying `leanprover-community/mathlib4` itself),
            # OR if the project carries a `[Pp]atches/<pkg>*.patch` and the seeded package contains
            # read-only symlinks (which `git apply` rejects with `beyond a symbolic link`), replace
            # it with a clean writable checkout from `pkg_cache` at the exact pinned rev.
            # Exception: when a broken external `mathlib` path was rewritten to the seeded pool's
            # `mathlib`, sync `inherited` core Mathlib pool deps to the pool's coherent `have_rev`
            # instead of deleting pre-built pool `.olean`s and forcing a full Mathlib rebuild.
            replaced_mismatch = False
            have_rev = _read_git_head_rev(dst_pkg)
            needs_writable_patch_replace = False
            if _pkg_has_project_patch(name, patch_stems):
                if dst_pkg.is_symlink():
                    needs_writable_patch_replace = True
                elif dst_pkg.is_dir():
                    try:
                        needs_writable_patch_replace = any(e.is_symlink() for e in dst_pkg.iterdir())
                    except OSError:
                        needs_writable_patch_replace = True
            rev_mismatch = bool(have_rev and (have_rev != rev if len(rev) == 40 else not have_rev.startswith(rev)))
            if (
                rev_mismatch
                and rewrote_external_mathlib
                and low_name in _CORE_MATHLIB_POOL_PKG_NAMES
                and bool(pkg.get("inherited"))
                and not needs_writable_patch_replace
                and have_rev
            ):
                pkg["rev"] = have_rev
                manifest_mutated = True
                rev_mismatch = False
            if rev_mismatch or needs_writable_patch_replace:
                try:
                    if dst_pkg.is_symlink():
                        dst_pkg.unlink()
                    else:
                        shutil.rmtree(dst_pkg, ignore_errors=True)
                    replaced_mismatch = True
                except OSError:
                    replaced_mismatch = False
            if not replaced_mismatch:
                existing_root = dst_pkg
                if sub_dir_val:
                    sub_c = (dst_pkg / sub_dir_val).resolve()
                    if sub_c.is_dir():
                        existing_root = sub_c
                if not is_in_manifest and low_name not in manifest_pkg_names:
                    new_entry = {
                        "url": url,
                        "type": "git",
                        "subDir": sub_dir_val,
                        "scope": str(pkg.get("scope") or "").strip(),
                        "rev": have_rev or rev,
                        "name": _format_lake_manifest_name(name),
                        "manifestFile": "lake-manifest.json",
                        "inputRev": input_rev or rev,
                        "inherited": depth > 0,
                        "configFile": _detect_pkg_config_file(existing_root),
                    }
                    doc["packages"].append(new_entry)
                    manifest_pkg_names.add(low_name)
                    manifest_entry_by_lower[low_name] = (new_entry, new_entry)
                    manifest_mutated = True
                    if depth == 0:
                        summary["synthesized_from_toml"] += 1
                    else:
                        summary["transitive_added"] += 1
                if low_name not in _CORE_MATHLIB_POOL_PKG_NAMES:
                    _enqueue_transitive(existing_root, next_depth=depth + 1, parent_is_git=True)
                summary["skipped"] += 1
                continue

        cached_dir, fetched_fresh, fetch_err = _fetch_git_rev_to_cache(
            name,
            url,
            rev,
            cache_root=cache_root,
            git_env=git_env,
            timeout_s=timeout_s,
        )
        if cached_dir is None:
            if fetch_err:
                summary["errors"].append(fetch_err)
            continue
        if fetched_fresh:
            summary["fetched_git"] += 1
        else:
            summary["cached_git"] += 1

        needs_writable_copy = link_mode == "copy" or _pkg_has_project_patch(name, patch_stems)
        if needs_writable_copy:
            # Projects with `patches/<pkg>*.patch` (e.g. `openai/math` running `git apply` in
            # `lakefile.lean`) require real writable directories (git rejects patching across
            # symlinks) and exact `origin` URLs without ever mutating shared `pkg_cache_dir`.
            shutil.copytree(
                cached_dir,
                dst_pkg,
                ignore=shutil.ignore_patterns(".gigalean_ready", POOL_SNAPSHOTS_DIRNAME),
                symlinks=True,
            )
            if (dst_pkg / ".git").exists():
                try:
                    subprocess.run(
                        ["git", "-C", str(dst_pkg), "remote", "set-url", "origin", url],
                        env=git_env,
                        capture_output=True,
                        text=True,
                        timeout=10.0,
                    )
                except Exception:
                    pass
        elif link_mode == "symlink":
            os.symlink(cached_dir, dst_pkg)
        elif link_mode == "symlink_src":
            _symlink_pkg_with_writable_lake(cached_dir, dst_pkg, sub_dir=sub_dir_val)
        elif not _cp_hardlink_dir(cached_dir, dst_pkg):
            shutil.rmtree(dst_pkg, ignore_errors=True)
            shutil.copytree(cached_dir, dst_pkg, symlinks=True)

        pkg_sub_root = cached_dir
        if sub_dir_val:
            cand_sub = (cached_dir / sub_dir_val).resolve()
            if cand_sub.is_dir() and cand_sub.is_relative_to(cached_dir.resolve()):
                pkg_sub_root = cand_sub

        if not is_in_manifest and low_name not in manifest_pkg_names:
            resolved_rev = _read_git_head_rev(cached_dir) or rev
            doc["packages"].append(
                {
                    "url": url,
                    "type": "git",
                    "subDir": sub_dir_val,
                    "scope": str(pkg.get("scope") or "").strip(),
                    "rev": resolved_rev,
                    "name": _format_lake_manifest_name(name),
                    "manifestFile": "lake-manifest.json",
                    "inputRev": input_rev or resolved_rev,
                    "inherited": depth > 0,
                    "configFile": _detect_pkg_config_file(pkg_sub_root),
                }
            )
            manifest_pkg_names.add(low_name)
            manifest_mutated = True
            if depth == 0:
                summary["synthesized_from_toml"] += 1
            else:
                summary["transitive_added"] += 1

        if low_name not in _CORE_MATHLIB_POOL_PKG_NAMES:
            _enqueue_transitive(pkg_sub_root, next_depth=depth + 1, parent_is_git=True)

    if manifest_mutated:
        manifest_p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        if path_rewrites:
            for lf_name in ("lakefile.toml", "lakefile.lean"):
                lf_path = proj_p / lf_name
                if not lf_path.is_file():
                    continue
                try:
                    txt = lf_path.read_text(encoding="utf-8")
                    updated = txt
                    for old_d, new_d in path_rewrites:
                        updated = updated.replace(f'"{old_d}"', f'"{new_d}"').replace(f"'{old_d}'", f"'{new_d}'")
                    if updated != txt:
                        lf_path.write_text(updated, encoding="utf-8")
                except OSError:
                    pass

    return summary


def _dep_build_cache_key(
    *,
    lean_toolchain: str,
    manifest_deps_hash: str,
    pkg_name: str,
    pkg_rev: str,
    pkg_url: str,
    sub_dir: str | None = None,
    mathlib_rev: str | None = None,
) -> str:
    """Build deterministic NVMe/GCS cache directory key for a self-built pinned dependency package.

    When `mathlib_rev` is supplied, keys by `(lean_toolchain, mathlib_rev, pkg_name, pkg_rev, pkg_url, sub_dir)`
    so identical pinned deps (e.g. `TauCeti`, `PaperLib`, `cslib-frontier`, `cslib`) are shared across all
    repositories pinning the same toolchain and Mathlib base pool instead of fragmenting by unrelated sibling
    entries in each root repo's `lake-manifest.json`. Falls back to `manifest_deps_hash` when `mathlib_rev` is unset.
    """
    tc_norm = normalize_toolchain_id(lean_toolchain)
    safe_tc = re.sub(r"[^A-Za-z0-9._-]+", "_", tc_norm).strip("_")[:48] or "tc"
    safe_pkg = re.sub(r"[^A-Za-z0-9._-]+", "_", pkg_name).strip("_")[:48] or "pkg"
    eff_scope = (mathlib_rev or "").strip().lower() or (manifest_deps_hash or "nomani").strip()
    scope_slug = re.sub(r"[^A-Za-z0-9._-]+", "_", eff_scope).strip("_")[:16] or "nomani"
    norm_url = _normalize_git_cache_url(pkg_url)
    sub_norm = (sub_dir or "").replace("\\", "/").strip("/")
    sig = hashlib.sha256(f"{tc_norm}|{eff_scope}|{pkg_name}|{pkg_rev.lower()}|{norm_url}|{sub_norm}".encode("utf-8")).hexdigest()[:12]
    return f"{safe_tc}__{scope_slug}__{safe_pkg}__{pkg_rev[:12].lower()}__{sig}"


def dep_cache_gcs_object_uri(
    gcs_cache_uri: str,
    cache_key: str,
    *,
    ext: str = ".tar.zst",
    platform_tag: str | None = None,
) -> str:
    """Return canonical platform-scoped GCS object URI for a zero-trust self-built dep build cache."""
    base = resolve_t0_pool_gcs_uri(gcs_cache_uri)
    if not base:
        raise ValueError("gcs_cache_uri is empty")
    clean_key = cache_key.strip()
    if not _SAFE_POOL_DIR_NAME_RE.fullmatch(clean_key) or clean_key in (".", ".."):
        raise ValueError(f"Unsafe dep cache_key for GCS object key: {cache_key!r}")
    plat = (platform_tag or _pool_cache_platform_tag()).strip().lower()
    return f"{base}/dep-cache/{POOL_GCS_CACHE_SCHEMA_VERSION}/{plat}/{clean_key}{ext}"


def _prune_incomplete_dep_cache_modules(cache_build: Path) -> int:
    """Remove any `.olean` lacking a matching `.trace` commit marker inside a dep cache build tree."""
    cache_lib = Path(cache_build) / "lib"
    if not cache_lib.is_dir():
        return 0
    pruned = 0
    for dirpath, _dirnames, filenames in os.walk(cache_lib):
        fn_set = set(filenames)
        dp = Path(dirpath)
        for fn in filenames:
            if fn.startswith(".tmp_"):
                try:
                    (dp / fn).unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            if not fn.endswith(".olean"):
                continue
            stem = fn[:-6]
            if f"{stem}.trace" not in fn_set:
                for suf in _DEP_BUILD_LIB_SUFFIXES:
                    if suf == ".trace":
                        continue
                    cand = dp / (stem + suf)
                    if cand.exists() or cand.is_symlink():
                        try:
                            cand.unlink(missing_ok=True)
                        except OSError:
                            pass
                pruned += 1
    return pruned


def _count_complete_dep_cache_modules(cache_build: Path) -> int:
    """Count complete (`.trace` + `.olean`) modules inside a dep build cache directory."""
    cache_lib = Path(cache_build) / "lib"
    if not cache_lib.is_dir():
        return 0
    total = 0
    for _dirpath, _dirnames, filenames in os.walk(cache_lib):
        fn_set = set(filenames)
        for fn in filenames:
            if fn.endswith(".trace") and not fn.startswith(".tmp_"):
                stem = fn[:-6]
                if stem and f"{stem}.olean" in fn_set:
                    total += 1
    return total


def _validate_and_clean_dep_cache_tree(staging_dir: Path) -> tuple[bool, str, int]:
    """Validate an archive-restored zero-trust dep build cache (forbids all symlinks; requires complete modules)."""
    root = Path(staging_dir).resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        for name in (*dirnames, *filenames):
            p = dp / name
            if p.is_symlink():
                return False, f"symlink rejected in dep-cache archive: {p.relative_to(root)}", 0
    build_dir = root / "build"
    if not (build_dir / "lib").is_dir():
        return False, "extracted dep-cache archive missing build/lib directory", 0
    _prune_incomplete_dep_cache_modules(build_dir)
    mod_count = _count_complete_dep_cache_modules(build_dir)
    if mod_count <= 0:
        return False, "extracted dep-cache archive contains 0 complete modules", 0
    return True, "", mod_count


def _gcs_object_generation(
    cli_kind: str,
    cli_bin: str,
    obj_uri: str,
    *,
    env: dict[str, str],
    timeout_s: float = 20.0,
) -> str | None:
    """Return remote GCS object generation string, `'0'` if absent (404), or `None` on transient error."""
    cmd = (
        [cli_bin, "storage", "objects", "describe", obj_uri, "--format=value(generation)"]
        if cli_kind == "gcloud"
        else [cli_bin, "stat", obj_uri]
    )
    try:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout_s)
    except Exception:
        return None
    if proc.returncode == 0:
        if cli_kind == "gcloud":
            gen = (proc.stdout or "").strip().splitlines()[0].strip() if (proc.stdout or "").strip() else ""
            return gen if gen.isdigit() else None
        for ln in (proc.stdout or "").splitlines():
            if "generation:" in ln.lower():
                val = ln.split(":", 1)[1].strip()
                if val.isdigit():
                    return val
        return None
    err_low = ((proc.stderr or "") + "\n" + (proc.stdout or "")).lower()
    if (
        "not found" in err_low
        or "404" in err_low
        or "no urls matched" in err_low
        or "matched no objects" in err_low
        or "does not exist" in err_low
    ):
        return "0"
    return None


def _gcs_read_json(
    cli_kind: str,
    cli_bin: str,
    obj_uri: str,
    *,
    env: dict[str, str],
    timeout_s: float = 20.0,
) -> dict[str, Any] | None:
    """Read a small JSON sidecar from GCS, returning `None` on miss or error."""
    cmd = (
        [cli_bin, "storage", "cat", obj_uri]
        if cli_kind == "gcloud"
        else [cli_bin, "-q", "cat", obj_uri]
    )
    try:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout_s)
    except Exception:
        return None
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return None
    try:
        doc = json.loads(proc.stdout)
        return doc if isinstance(doc, dict) else None
    except Exception:
        return None


def _merge_dep_cache_trees(src_build: Path, dst_cache_dir: Path, *, cache_key: str) -> int:
    """Atomically merge complete modules from `src_build` into `dst_cache_dir/build` (monotonic union)."""
    src_lib = Path(src_build) / "lib"
    if not src_lib.is_dir():
        return 0
    src_ir = Path(src_build) / "ir"
    dst_root = Path(dst_cache_dir).resolve()
    dst_build = dst_root / "build"
    dst_lib = dst_build / "lib"
    dst_ir = dst_build / "ir"
    tmp_dir = dst_root / ".tmp"
    lock = _get_dep_cache_lock(cache_key)
    merged = 0

    for dirpath, _dirnames, filenames in os.walk(src_lib):
        fn_set = set(filenames)
        cur_dir = Path(dirpath)
        rel_dir = cur_dir.relative_to(src_lib)
        for fn in filenames:
            if not fn.endswith(".trace") or fn.startswith(".tmp_"):
                continue
            stem = fn[:-6]
            olean_name = f"{stem}.olean"
            if not stem or olean_name not in fn_set:
                continue
            dst_lib_dir = dst_lib / rel_dir
            dst_trace = dst_lib_dir / fn
            dst_olean = dst_lib_dir / olean_name
            if dst_trace.is_file() and dst_olean.is_file():
                continue

            staged_pairs: list[tuple[Path, Path]] = []
            try:
                tmp_dir.mkdir(parents=True, exist_ok=True)
                ok_stage = True
                for suf in _DEP_BUILD_LIB_SUFFIXES:
                    if suf == ".trace":
                        continue
                    cand = stem + suf
                    if cand not in fn_set:
                        continue
                    sf = cur_dir / cand
                    if sf.is_symlink() or not sf.is_file():
                        continue
                    st = _stage_cache_file(sf, tmp_dir, dst_name=cand, normalize_hash=suf.endswith(".hash"))
                    if st is not None:
                        staged_pairs.append((st, dst_lib_dir / cand))
                    elif suf == ".olean":
                        ok_stage = False
                        break
                if not ok_stage or not any(d.name == olean_name for _, d in staged_pairs):
                    continue

                ir_rel = _ir_rel_dir_from_lib_rel(rel_dir)
                src_ir_dir = src_ir / ir_rel
                if src_ir_dir.is_dir():
                    dst_ir_dir = dst_ir / ir_rel
                    for suf in _DEP_BUILD_IR_SUFFIXES:
                        sf_ir = src_ir_dir / (stem + suf)
                        if sf_ir.is_symlink() or not sf_ir.is_file():
                            continue
                        st_ir = _stage_cache_file(sf_ir, tmp_dir, dst_name=stem + suf, normalize_hash=suf.endswith(".hash"))
                        if st_ir is not None:
                            staged_pairs.append((st_ir, dst_ir_dir / (stem + suf)))

                st_trace = _stage_cache_file(cur_dir / fn, tmp_dir, dst_name=fn, normalize_hash=False)
                if st_trace is None:
                    continue
                staged_pairs.append((st_trace, dst_trace))

                with lock:
                    if dst_trace.is_file() and dst_olean.is_file():
                        continue
                    for st_p, final_p in staged_pairs:
                        final_p.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(st_p, final_p)
                    staged_pairs.clear()
                    merged += 1
            finally:
                for st_p, _ in staged_pairs:
                    try:
                        st_p.unlink(missing_ok=True)
                    except OSError:
                        pass
    return merged


def restore_dep_build_cache_from_gcs(
    cache_dir: Path,
    *,
    gcs_cache_uri: str,
    merge_existing: bool = True,
    timeout_s: float = 180.0,
    platform_tag: str | None = None,
) -> dict[str, Any]:
    """Best-effort restore (or monotonic merge) of a zero-trust self-built dep build cache from GCS."""
    t0 = time.perf_counter()
    target = Path(cache_dir).resolve()
    cache_key = target.name
    env = _build_env({"CLOUDSDK_CORE_DISABLE_PROMPTS": "1"})
    cli = _find_gcs_cli(env)
    if cli is None:
        return {"hit": False, "reason": "no_gcs_cli", "elapsed_sec": round(time.perf_counter() - t0, 2)}
    cli_kind, cli_bin = cli

    try:
        base_uri = resolve_t0_pool_gcs_uri(gcs_cache_uri)
    except ValueError as exc:
        return {"hit": False, "reason": "invalid_uri", "error": str(exc), "elapsed_sec": round(time.perf_counter() - t0, 2)}
    if not base_uri:
        return {"hit": False, "reason": "disabled", "elapsed_sec": round(time.perf_counter() - t0, 2)}

    zstd_bin = shutil.which("zstd", path=env.get("PATH"))
    exts = (".tar.zst", ".tar.gz") if zstd_bin else (".tar.gz",)
    target.parent.mkdir(parents=True, exist_ok=True)
    nonce = f"{os.getpid()}_{threading.get_ident()}_{int(time.time() * 1000)}"
    last_err = ""

    for ext in exts:
        try:
            obj_uri = dep_cache_gcs_object_uri(base_uri, cache_key, ext=ext, platform_tag=platform_tag)
        except ValueError as exc:
            return {"hit": False, "reason": "invalid_cache_key", "error": str(exc), "elapsed_sec": round(time.perf_counter() - t0, 2)}

        remote_gen = _gcs_object_generation(cli_kind, cli_bin, obj_uri, env=env)
        if remote_gen == "0":
            continue

        tmp_archive = target.parent / f".gcs_dep_dl_{cache_key}_{nonce}{ext}"
        staging_dir = target.parent / f".gcs_dep_stage_{cache_key}_{nonce}"
        try:
            dl_cmd = (
                [cli_bin, "storage", "cp", obj_uri, str(tmp_archive)]
                if cli_kind == "gcloud"
                else [cli_bin, "-q", "cp", obj_uri, str(tmp_archive)]
            )
            dl_timeout = max(30.0, float(timeout_s) * 0.6)
            try:
                dl_proc = subprocess.run(dl_cmd, env=env, capture_output=True, text=True, timeout=dl_timeout)
            except subprocess.TimeoutExpired:
                last_err = f"GCS dep-cache download timed out after {int(dl_timeout)}s for {obj_uri}"
                continue
            if dl_proc.returncode != 0 or not tmp_archive.is_file() or tmp_archive.stat().st_size <= 0:
                last_err = (dl_proc.stderr or dl_proc.stdout or "").strip()[-300:]
                continue

            archive_bytes = tmp_archive.stat().st_size
            shutil.rmtree(staging_dir, ignore_errors=True)
            staging_dir.mkdir(parents=True, exist_ok=True)
            extract_timeout = max(30.0, float(timeout_s) - (time.perf_counter() - t0))
            if ext == ".tar.zst":
                assert zstd_bin is not None
                try:
                    rc1, rc2, err_msg = _run_two_stage_pipe(
                        [zstd_bin, "-dc", "-q", str(tmp_archive)],
                        ["tar", "--no-same-owner", "--no-same-permissions", "-xf", "-", "-C", str(staging_dir)],
                        env=env,
                        timeout_s=extract_timeout,
                    )
                except subprocess.TimeoutExpired:
                    last_err = f"tar/zstd extraction timed out for {obj_uri}"
                    continue
                if rc1 != 0 or rc2 != 0:
                    last_err = f"tar/zstd extraction failed (rc={rc1},{rc2}): {err_msg[-300:]}"
                    continue
            else:
                try:
                    ex_proc = subprocess.run(
                        ["tar", "--no-same-owner", "--no-same-permissions", "-xzf", str(tmp_archive), "-C", str(staging_dir)],
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=extract_timeout,
                    )
                except subprocess.TimeoutExpired:
                    last_err = f"tar -xzf timed out for {obj_uri}"
                    continue
                if ex_proc.returncode != 0:
                    last_err = f"tar -xzf failed: {(ex_proc.stderr or ex_proc.stdout).strip()[-300:]}"
                    continue

            ok_valid, valid_err, remote_mods = _validate_and_clean_dep_cache_tree(staging_dir)
            if not ok_valid:
                last_err = valid_err
                continue

            lock = _get_dep_cache_lock(cache_key)
            merged_modules = 0
            target_build = target / "build"
            if merge_existing and (target_build / "lib").is_dir():
                merged_modules = _merge_dep_cache_trees(staging_dir / "build", target, cache_key=cache_key)
            else:
                with lock:
                    if (target_build / "lib").is_dir() and merge_existing:
                        pass
                    else:
                        target.mkdir(parents=True, exist_ok=True)
                        if target_build.exists() or target_build.is_symlink():
                            shutil.rmtree(target_build, ignore_errors=True)
                        (staging_dir / "build").rename(target_build)
                        merged_modules = remote_mods
                if merged_modules == 0 and (staging_dir / "build" / "lib").is_dir():
                    merged_modules = _merge_dep_cache_trees(staging_dir / "build", target, cache_key=cache_key)

            with _DEP_CACHE_CLEANED_GUARD:
                _DEP_CACHE_CLEANED.add(str(target))
            if remote_gen and remote_gen != "0":
                with _GCS_DEP_CACHE_CHECKED_GUARD:
                    _GCS_DEP_CACHE_MERGED_GEN[f"{target}|{base_uri}"] = remote_gen

            local_mods = _count_complete_dep_cache_modules(target_build)
            return {
                "hit": True,
                "object_uri": obj_uri,
                "archive_bytes": archive_bytes,
                "remote_modules": remote_mods,
                "merged_modules": merged_modules,
                "local_modules": local_mods,
                "remote_generation": remote_gen or "",
                "elapsed_sec": round(time.perf_counter() - t0, 2),
            }
        finally:
            tmp_archive.unlink(missing_ok=True)
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)

    return {
        "hit": False,
        "reason": "miss",
        "error": last_err[:300],
        "elapsed_sec": round(time.perf_counter() - t0, 2),
    }


def upload_dep_build_cache_to_gcs(
    cache_dir: Path,
    *,
    gcs_cache_uri: str,
    min_modules: int = 100,
    min_growth_modules: int = 100,
    timeout_s: float = 300.0,
    platform_tag: str | None = None,
) -> dict[str, Any]:
    """Monotonic-union sync & CAS upload of a local self-built dep build cache to GCS.

    Pull-merges any unseen remote archive generation FIRST so local becomes the union of all
    workers' self-built `.olean`s, then packs an instant frozen hardlink snapshot and uploads
    with `--if-generation-match=<expected_gen>` so concurrent Spot VMs never regress coverage.
    """
    t0 = time.perf_counter()
    cdir = Path(cache_dir).resolve()
    cache_key = cdir.name
    cbuild = cdir / "build"
    if not (cbuild / "lib").is_dir():
        return {"ok": False, "uploaded": False, "reason": "no_local_build", "elapsed_sec": round(time.perf_counter() - t0, 2)}

    env = _build_env({"CLOUDSDK_CORE_DISABLE_PROMPTS": "1", "COPYFILE_DISABLE": "1"})
    cli = _find_gcs_cli(env)
    if cli is None:
        return {"ok": False, "uploaded": False, "reason": "no_gcs_cli", "elapsed_sec": round(time.perf_counter() - t0, 2)}
    cli_kind, cli_bin = cli

    try:
        base_uri = resolve_t0_pool_gcs_uri(gcs_cache_uri)
        if not base_uri:
            return {"ok": False, "uploaded": False, "reason": "disabled", "elapsed_sec": round(time.perf_counter() - t0, 2)}
        zstd_bin = shutil.which("zstd", path=env.get("PATH"))
        ext = ".tar.zst" if zstd_bin else ".tar.gz"
        plat = (platform_tag or _pool_cache_platform_tag()).strip().lower()
        obj_uri = dep_cache_gcs_object_uri(base_uri, cache_key, ext=ext, platform_tag=plat)
        meta_uri = dep_cache_gcs_object_uri(base_uri, cache_key, ext=".meta.json", platform_tag=plat)
    except ValueError as exc:
        return {"ok": False, "uploaded": False, "error": str(exc), "elapsed_sec": round(time.perf_counter() - t0, 2)}

    # Step 1: Inspect remote generation + sidecar metadata
    expected_gen = _gcs_object_generation(cli_kind, cli_bin, obj_uri, env=env)
    if expected_gen is None:
        return {"ok": False, "uploaded": False, "error": f"failed to inspect GCS generation for {obj_uri}", "elapsed_sec": round(time.perf_counter() - t0, 2)}

    remote_meta = _gcs_read_json(cli_kind, cli_bin, meta_uri, env=env) if expected_gen != "0" else None
    remote_mods = int((remote_meta or {}).get("module_count") or (remote_meta or {}).get("olean_count") or 0)
    merged_from_remote = 0
    gen_cache_key = f"{cdir}|{base_uri}"
    with _GCS_DEP_CACHE_CHECKED_GUARD:
        last_merged_gen = _GCS_DEP_CACHE_MERGED_GEN.get(gen_cache_key)

    # Step 2: Pull-merge any unseen remote archive generation FIRST (monotonic union CRDT)
    if expected_gen != "0" and expected_gen != last_merged_gen:
        pull_res = restore_dep_build_cache_from_gcs(
            cdir,
            gcs_cache_uri=base_uri,
            merge_existing=True,
            timeout_s=min(180.0, float(timeout_s) * 0.5),
            platform_tag=plat,
        )
        if pull_res.get("hit"):
            merged_from_remote = int(pull_res.get("merged_modules") or 0)
            remote_mods = max(remote_mods, int(pull_res.get("remote_modules") or 0))
            if pull_res.get("remote_generation"):
                expected_gen = str(pull_res["remote_generation"])

    # Step 3: Check whether our union has enough new modules to justify uploading
    local_mods = _count_complete_dep_cache_modules(cbuild)
    eff_min_growth = min(500, max(int(min_growth_modules), int(remote_mods * 0.05))) if remote_mods > 0 else 0
    if local_mods < int(min_modules) or (remote_mods > 0 and local_mods < remote_mods + eff_min_growth):
        return {
            "ok": True,
            "uploaded": False,
            "reason": "below_threshold",
            "cache_key": cache_key,
            "local_modules": local_mods,
            "remote_modules": remote_mods,
            "merged_from_remote": merged_from_remote,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }

    # Step 4: Create a frozen point-in-time hardlink snapshot under the per-key lock (~50ms on Linux)
    nonce = f"{os.getpid()}_{threading.get_ident()}_{int(time.time() * 1000)}"
    snap_dir = cdir.parent / f".gcs_dep_snap_{cache_key}_{nonce}"
    tmp_archive = cdir.parent / f".gcs_dep_ul_{cache_key}_{nonce}{ext}"
    tmp_meta = cdir.parent / f".gcs_dep_ul_{cache_key}_{nonce}.meta.json"
    try:
        lock = _get_dep_cache_lock(cache_key)
        with lock:
            snap_dir.mkdir(parents=True, exist_ok=True)
            snap_build = snap_dir / "build"
            if not _cp_hardlink_dir(cbuild, snap_build):
                shutil.copytree(cbuild, snap_build, symlinks=False)
        _prune_incomplete_dep_cache_modules(snap_dir / "build")
        snap_mods = _count_complete_dep_cache_modules(snap_dir / "build")
        if snap_mods < int(min_modules):
            return {
                "ok": True,
                "uploaded": False,
                "reason": "below_threshold_after_prune",
                "cache_key": cache_key,
                "local_modules": snap_mods,
                "remote_modules": remote_mods,
                "merged_from_remote": merged_from_remote,
                "elapsed_sec": round(time.perf_counter() - t0, 2),
            }

        pack_timeout = max(60.0, float(timeout_s) * 0.5)
        if ext == ".tar.zst":
            assert zstd_bin is not None
            rc1, rc2, err_msg = _run_two_stage_pipe(
                ["tar", "-cf", "-", "-C", str(snap_dir), "build"],
                [zstd_bin, "-T0", "-3", "-q", "-f", "-o", str(tmp_archive)],
                env=env,
                timeout_s=pack_timeout,
            )
            if rc1 != 0 or rc2 != 0 or not tmp_archive.is_file() or tmp_archive.stat().st_size <= 0:
                return {
                    "ok": False,
                    "uploaded": False,
                    "object_uri": obj_uri,
                    "error": f"tar/zstd packing failed (rc={rc1},{rc2}): {err_msg[-300:]}",
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                }
        else:
            pk_proc = subprocess.run(
                ["tar", "-czf", str(tmp_archive), "-C", str(snap_dir), "build"],
                env=env,
                capture_output=True,
                text=True,
                timeout=pack_timeout,
            )
            if pk_proc.returncode != 0 or not tmp_archive.is_file() or tmp_archive.stat().st_size <= 0:
                return {
                    "ok": False,
                    "uploaded": False,
                    "object_uri": obj_uri,
                    "error": f"tar -czf failed: {(pk_proc.stderr or pk_proc.stdout).strip()[-300:]}",
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                }

        archive_bytes = tmp_archive.stat().st_size
        upload_timeout = max(60.0, float(timeout_s) - (time.perf_counter() - t0))
        ul_cmd = (
            [cli_bin, "storage", "cp", f"--if-generation-match={expected_gen}", str(tmp_archive), obj_uri]
            if cli_kind == "gcloud"
            else [cli_bin, "-q", "-h", f"x-goog-if-generation-match:{expected_gen}", "cp", str(tmp_archive), obj_uri]
        )
        ul_proc = subprocess.run(ul_cmd, env=env, capture_output=True, text=True, timeout=upload_timeout)
        if ul_proc.returncode != 0:
            err_txt = (ul_proc.stderr or ul_proc.stdout or "").strip()
            if _is_gcs_precondition_failed(err_txt):
                return {
                    "ok": True,
                    "uploaded": False,
                    "raced": True,
                    "cache_key": cache_key,
                    "object_uri": obj_uri,
                    "local_modules": snap_mods,
                    "merged_from_remote": merged_from_remote,
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                }
            return {
                "ok": False,
                "uploaded": False,
                "object_uri": obj_uri,
                "archive_bytes": archive_bytes,
                "error": err_txt[-300:],
                "elapsed_sec": round(time.perf_counter() - t0, 2),
            }

        new_gen = _gcs_object_generation(cli_kind, cli_bin, obj_uri, env=env) or ""
        if new_gen and new_gen != "0":
            with _GCS_DEP_CACHE_CHECKED_GUARD:
                _GCS_DEP_CACHE_MERGED_GEN[gen_cache_key] = new_gen

        try:
            meta_doc = {
                "schema_version": 1,
                "cache_key": cache_key,
                "platform": plat,
                "archive_uri": obj_uri,
                "archive_bytes": archive_bytes,
                "module_count": int(snap_mods),
                "olean_count": int(snap_mods),
                "generation": new_gen,
                "uploaded_at_utc": utcnow_iso(),
            }
            tmp_meta.write_text(json.dumps(meta_doc, indent=2) + "\n", encoding="utf-8")
            meta_cmd = (
                [cli_bin, "storage", "cp", str(tmp_meta), meta_uri]
                if cli_kind == "gcloud"
                else [cli_bin, "-q", "cp", str(tmp_meta), meta_uri]
            )
            subprocess.run(meta_cmd, env=env, capture_output=True, text=True, timeout=30.0)
        except Exception:
            pass

        return {
            "ok": True,
            "uploaded": True,
            "cache_key": cache_key,
            "object_uri": obj_uri,
            "archive_bytes": archive_bytes,
            "local_modules": snap_mods,
            "remote_modules": remote_mods,
            "merged_from_remote": merged_from_remote,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "uploaded": False,
            "cache_key": cache_key,
            "object_uri": obj_uri,
            "error": f"dep-cache GCS sync timed out after {int(timeout_s)}s",
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }
    finally:
        tmp_archive.unlink(missing_ok=True)
        tmp_meta.unlink(missing_ok=True)
        if snap_dir.exists():
            shutil.rmtree(snap_dir, ignore_errors=True)


def sync_all_dep_build_caches_with_gcs(
    dep_cache_dir: Path,
    *,
    gcs_cache_uri: str,
    min_modules: int = 100,
    min_growth_modules: int = 100,
    timeout_s: float = 300.0,
    platform_tag: str | None = None,
) -> dict[str, Any]:
    """Monotonically pull-merge and publish every eligible local dep build cache directory to GCS."""
    root = Path(dep_cache_dir).resolve()
    summary: dict[str, Any] = {
        "scanned": 0,
        "uploaded": 0,
        "merged_modules": 0,
        "raced": 0,
        "errors": 0,
        "details": [],
    }
    if not root.is_dir():
        return summary
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if not (entry / "build" / "lib").is_dir():
            continue
        summary["scanned"] += 1
        res = upload_dep_build_cache_to_gcs(
            entry,
            gcs_cache_uri=gcs_cache_uri,
            min_modules=min_modules,
            min_growth_modules=min_growth_modules,
            timeout_s=timeout_s,
            platform_tag=platform_tag,
        )
        summary["merged_modules"] += int(res.get("merged_from_remote") or 0)
        if res.get("uploaded"):
            summary["uploaded"] += 1
            summary["details"].append(res)
        elif res.get("raced"):
            summary["raced"] += 1
        elif not res.get("ok"):
            summary["errors"] += 1
            summary["details"].append(res)
        elif int(res.get("merged_from_remote") or 0) > 0:
            summary["details"].append(res)
    return summary


def describe_cacheable_dep_packages(
    project_dir: Path,
    *,
    lean_toolchain: str,
    manifest_deps_hash: str,
    dep_cache_dir: Path,
    skip_pkg_names: set[str] | None = None,
    mathlib_rev: str | None = None,
    repo_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Return descriptors for prefetched non-core pinned git dependencies eligible for incremental `.lake/build` caching."""
    proj_p = Path(project_dir).resolve()
    manifest_p = proj_p / "lake-manifest.json"
    if not manifest_p.is_file() or not (lean_toolchain or "").strip():
        return []
    try:
        doc = json.loads(manifest_p.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(doc, dict) or not isinstance(doc.get("packages"), list):
        return []

    dst_pkgs = resolve_project_packages_dir(proj_p, repo_root=repo_root)
    if not dst_pkgs.is_dir():
        return []

    cache_root = Path(dep_cache_dir).resolve()
    skip_lower = {s.strip().lower() for s in (skip_pkg_names or set())} | set(_CORE_MATHLIB_POOL_PACKAGES)
    out: list[dict[str, Any]] = []

    for raw_item in doc.get("packages") or []:
        if not isinstance(raw_item, dict):
            continue
        pkg = raw_item.get("git") if isinstance(raw_item.get("git"), dict) else raw_item
        if not isinstance(pkg, dict):
            continue
        pkg_type = str(pkg.get("type") or raw_item.get("type") or ("git" if pkg.get("rev") else "path")).strip().lower()
        if pkg_type != "git":
            continue
        raw_name = str(pkg.get("name") or raw_item.get("name") or "").strip()
        name = raw_name.strip("«»").strip()
        if not name or not _SAFE_PKG_NAME_RE.match(name) or name.lower() in skip_lower:
            continue
        url = str(pkg.get("url") or "").strip()
        rev = str(pkg.get("rev") or "").strip()
        if not url.startswith("https://") or not _SAFE_GIT_REV_RE.match(rev):
            continue
        dst_pkg = dst_pkgs / name
        if not dst_pkg.is_dir() or dst_pkg.is_symlink():
            continue
        sub_dir = str(pkg.get("subDir") or "").strip().replace("\\", "/").strip("/") or None
        src_root = (dst_pkg / sub_dir) if sub_dir else dst_pkg
        if not src_root.is_dir():
            continue
        lake_dir = src_root / ".lake"
        if lake_dir.is_symlink():
            continue
        lake_dir.mkdir(parents=True, exist_ok=True)
        cache_key = _dep_build_cache_key(
            lean_toolchain=lean_toolchain,
            manifest_deps_hash=manifest_deps_hash,
            pkg_name=name,
            pkg_rev=rev,
            pkg_url=url,
            sub_dir=sub_dir,
            mathlib_rev=mathlib_rev,
        )
        out.append(
            {
                "name": name,
                "rev": rev,
                "url": url,
                "sub_dir": sub_dir,
                "pkg_dir": dst_pkg,
                "src_root": src_root,
                "lake_dir": lake_dir,
                "cache_key": cache_key,
                "cache_dir": cache_root / cache_key,
            }
        )
    return out


def _ir_rel_dir_from_lib_rel(rel_dir: Path) -> Path:
    parts = rel_dir.parts
    if parts and parts[0] == "lean":
        return Path(*parts[1:]) if len(parts) > 1 else Path(".")
    return rel_dir


def seed_dep_build_cache(
    project_dir: Path,
    *,
    lean_toolchain: str,
    manifest_deps_hash: str,
    dep_cache_dir: Path,
    skip_pkg_names: set[str] | None = None,
    link_mode: str = "symlink",
    mathlib_rev: str | None = None,
    gcs_cache_uri: str | None = None,
    repo_root: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Overlay previously self-built `.lake/build` artifacts for pinned non-core git dependencies.

    Only seeds modules whose atomic commit marker (`.trace`) and `.olean` both exist in the
    local NVMe cache (optionally lazy-restored from our zero-trust GCS bucket on first access).
    Uses fast native `cp -as` on Linux under a per-key lock (creating writable build dirs with
    read-only absolute symlinks in ~50ms even at 50K+ modules) with a portable Python fallback.
    """
    descriptors = describe_cacheable_dep_packages(
        project_dir,
        lean_toolchain=lean_toolchain,
        manifest_deps_hash=manifest_deps_hash,
        dep_cache_dir=dep_cache_dir,
        skip_pkg_names=skip_pkg_names,
        mathlib_rev=mathlib_rev,
        repo_root=repo_root,
    )
    eff_gcs_uri: str | None = None
    if gcs_cache_uri != "":
        try:
            eff_gcs_uri = resolve_t0_pool_gcs_uri(gcs_cache_uri)
        except ValueError:
            eff_gcs_uri = None

    stats = {"packages_checked": len(descriptors), "packages_hit": 0, "seeded_modules": 0, "seeded_files": 0, "gcs_restored": 0}
    for desc in descriptors:
        cache_dir = Path(desc["cache_dir"]).resolve()
        cache_key = str(desc.get("cache_key") or cache_dir.name)
        if eff_gcs_uri:
            chk_key = f"{cache_dir}|{eff_gcs_uri}"
            need_gcs_check = False
            with _GCS_DEP_CACHE_CHECKED_GUARD:
                if chk_key not in _GCS_DEP_CACHE_CHECKED:
                    _GCS_DEP_CACHE_CHECKED.add(chk_key)
                    need_gcs_check = True
            if need_gcs_check:
                pull_res = restore_dep_build_cache_from_gcs(
                    cache_dir,
                    gcs_cache_uri=eff_gcs_uri,
                    merge_existing=True,
                )
                if pull_res.get("hit"):
                    stats["gcs_restored"] += 1

        cache_build = cache_dir / "build"
        cache_lib = cache_build / "lib"
        if not cache_lib.is_dir():
            continue
        dst_build = Path(desc["lake_dir"]) / "build"

        # Fast path on Linux: single native `cp -as` under the per-key lock (~50ms at 50K+ modules).
        if link_mode == "symlink" and platform.system() == "Linux" and not dst_build.exists() and not dst_build.is_symlink():
            lock = _get_dep_cache_lock(cache_key)
            with lock:
                cdir_s = str(cache_dir)
                need_clean = False
                with _DEP_CACHE_CLEANED_GUARD:
                    if cdir_s not in _DEP_CACHE_CLEANED:
                        _DEP_CACHE_CLEANED.add(cdir_s)
                        need_clean = True
                if need_clean:
                    _prune_incomplete_dep_cache_modules(cache_build)
                fast_ok = _cp_symlink_dir(cache_build, dst_build)
            if fast_ok:
                pkg_mods = _count_complete_dep_cache_modules(cache_build)
                if pkg_mods > 0:
                    stats["packages_hit"] += 1
                    stats["seeded_modules"] += pkg_mods
                continue

        cache_ir = cache_build / "ir"
        dst_lib_root = dst_build / "lib"
        dst_ir_root = dst_build / "ir"
        pkg_mods = 0
        for dirpath, _dirnames, filenames in os.walk(cache_lib):
            fn_set = set(filenames)
            cur_dir = Path(dirpath)
            rel_dir = cur_dir.relative_to(cache_lib)
            for fn in filenames:
                if not fn.endswith(".trace") or fn.startswith(".tmp_"):
                    continue
                stem = fn[:-6]
                if not stem or f"{stem}.olean" not in fn_set:
                    continue
                dst_lib_dir = dst_lib_root / rel_dir
                dst_lib_dir.mkdir(parents=True, exist_ok=True)
                linked_any = False
                for suf in _DEP_BUILD_LIB_SUFFIXES:
                    cand_name = stem + suf
                    if cand_name not in fn_set:
                        continue
                    src_f = cur_dir / cand_name
                    dst_f = dst_lib_dir / cand_name
                    if dst_f.exists() or dst_f.is_symlink():
                        continue
                    try:
                        if link_mode == "symlink":
                            os.symlink(src_f, dst_f)
                        else:
                            shutil.copy2(src_f, dst_f)
                        stats["seeded_files"] += 1
                        linked_any = True
                    except OSError:
                        pass
                ir_rel = _ir_rel_dir_from_lib_rel(rel_dir)
                src_ir_dir = cache_ir / ir_rel
                if src_ir_dir.is_dir():
                    for suf in _DEP_BUILD_IR_SUFFIXES:
                        src_ir_f = src_ir_dir / (stem + suf)
                        if not src_ir_f.is_file():
                            continue
                        dst_ir_dir = dst_ir_root / ir_rel
                        dst_ir_dir.mkdir(parents=True, exist_ok=True)
                        dst_ir_f = dst_ir_dir / (stem + suf)
                        if dst_ir_f.exists() or dst_ir_f.is_symlink():
                            continue
                        try:
                            if link_mode == "symlink":
                                os.symlink(src_ir_f, dst_ir_f)
                            else:
                                shutil.copy2(src_ir_f, dst_ir_f)
                            stats["seeded_files"] += 1
                        except OSError:
                            pass
                if linked_any:
                    pkg_mods += 1
                    stats["seeded_modules"] += 1
        if pkg_mods > 0:
            stats["packages_hit"] += 1
    return descriptors, stats


def _stage_cache_file(
    src: Path,
    tmp_dir: Path,
    *,
    dst_name: str,
    normalize_hash: bool = False,
) -> Path | None:
    """Copy a single build artifact into `tmp_dir` outside `build/` ready for atomic `os.replace`."""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / f".tmp_{os.getpid()}_{threading.get_ident()}_{time.monotonic_ns()}_{dst_name}"
    try:
        if normalize_hash:
            raw = src.read_text(encoding="utf-8", errors="ignore").strip()
            if _SHORT_HEX_HASH_RE.match(raw):
                tmp.write_text(raw.zfill(16), encoding="utf-8")
            else:
                shutil.copy2(src, tmp)
        else:
            shutil.copy2(src, tmp)
        return tmp
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def _atomic_copy_cache_file(src: Path, dst: Path, *, normalize_hash: bool = False, tmp_dir: Path | None = None) -> bool:
    """Atomically publish a freshly built artifact file into the shared NVMe dep build cache."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    stage_root = tmp_dir if tmp_dir is not None else dst.parent
    tmp = _stage_cache_file(src, stage_root, dst_name=dst.name, normalize_hash=normalize_hash)
    if tmp is None:
        return False
    try:
        os.replace(tmp, dst)
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def harvest_dep_build_cache(dep_descriptors: list[dict[str, Any]]) -> dict[str, int]:
    """Atomically harvest newly kernel-compiled dependency modules into the local NVMe dep cache.

    Stages artifacts into `cache_dir/.tmp` (outside `build/`) and acquires the per-key lock only
    for the sub-millisecond `os.replace` commit batch (publishing `.trace` LAST) so concurrent
    `cp -as` seeders and GCS snapshot packers never observe half-written modules or `.tmp_*` files.
    Skips symlinked files (already served from the cache).
    """
    stats = {"harvested_modules": 0, "harvested_files": 0, "skipped_existing": 0}
    for desc in dep_descriptors:
        src_build = Path(desc["lake_dir"]) / "build"
        src_lib = src_build / "lib"
        if not src_lib.is_dir():
            continue
        src_ir = src_build / "ir"
        cache_dir = Path(desc["cache_dir"]).resolve()
        cache_key = str(desc.get("cache_key") or cache_dir.name)
        cache_build = cache_dir / "build"
        cache_lib = cache_build / "lib"
        cache_ir = cache_build / "ir"
        tmp_dir = cache_dir / ".tmp"
        lock = _get_dep_cache_lock(cache_key)

        for dirpath, _dirnames, filenames in os.walk(src_lib):
            fn_set = set(filenames)
            cur_dir = Path(dirpath)
            rel_dir = cur_dir.relative_to(src_lib)
            for fn in filenames:
                if not fn.endswith(".olean"):
                    continue
                olean_p = cur_dir / fn
                if olean_p.is_symlink():
                    continue
                stem = fn[:-6]
                trace_name = f"{stem}.trace"
                if trace_name not in fn_set:
                    continue
                trace_p = cur_dir / trace_name
                if trace_p.is_symlink() or not trace_p.is_file():
                    continue

                dst_lib_dir = cache_lib / rel_dir
                dst_trace = dst_lib_dir / trace_name
                dst_olean = dst_lib_dir / fn
                if dst_trace.is_file() and dst_olean.is_file():
                    stats["skipped_existing"] += 1
                    continue

                staged_pairs: list[tuple[Path, Path]] = []
                try:
                    copied_ok = True
                    for suf in _DEP_BUILD_LIB_SUFFIXES:
                        if suf == ".trace":
                            continue
                        cand_name = stem + suf
                        if cand_name not in fn_set:
                            continue
                        sf = cur_dir / cand_name
                        if sf.is_symlink() or not sf.is_file():
                            continue
                        st = _stage_cache_file(sf, tmp_dir, dst_name=cand_name, normalize_hash=suf.endswith(".hash"))
                        if st is not None:
                            staged_pairs.append((st, dst_lib_dir / cand_name))
                        elif suf == ".olean":
                            copied_ok = False
                            break
                    if not copied_ok or not any(d.name == fn for _, d in staged_pairs):
                        continue

                    ir_rel = _ir_rel_dir_from_lib_rel(rel_dir)
                    src_ir_dir = src_ir / ir_rel
                    if src_ir_dir.is_dir():
                        dst_ir_dir = cache_ir / ir_rel
                        for suf in _DEP_BUILD_IR_SUFFIXES:
                            sf_ir = src_ir_dir / (stem + suf)
                            if sf_ir.is_symlink() or not sf_ir.is_file():
                                continue
                            st_ir = _stage_cache_file(sf_ir, tmp_dir, dst_name=stem + suf, normalize_hash=suf.endswith(".hash"))
                            if st_ir is not None:
                                staged_pairs.append((st_ir, dst_ir_dir / (stem + suf)))

                    st_trace = _stage_cache_file(trace_p, tmp_dir, dst_name=trace_name, normalize_hash=False)
                    if st_trace is None:
                        continue
                    # Publish `.trace` LAST inside the per-key lock so concurrent seeders observe an atomic complete module.
                    staged_pairs.append((st_trace, dst_trace))

                    with lock:
                        if dst_trace.is_file() and dst_olean.is_file():
                            stats["skipped_existing"] += 1
                            continue
                        mod_files = 0
                        for st_p, final_p in staged_pairs:
                            final_p.parent.mkdir(parents=True, exist_ok=True)
                            os.replace(st_p, final_p)
                            mod_files += 1
                        staged_pairs.clear()
                        stats["harvested_modules"] += 1
                        stats["harvested_files"] += mod_files
                finally:
                    for st_p, _ in staged_pairs:
                        try:
                            st_p.unlink(missing_ok=True)
                        except OSError:
                            pass
    return stats


def find_uncached_dep_imports(
    dep_descriptors: list[dict[str, Any]],
    imported_modules: list[str] | set[str],
    *,
    local_modules: set[str],
) -> list[str]:
    """Return sorted external dependency modules imported by a project that lack a cached `.olean`."""
    if not dep_descriptors or not imported_modules:
        return []
    candidates: list[str] = []
    seen: set[str] = set()
    for raw_mod in imported_modules:
        mod = str(raw_mod or "").strip()
        if not mod or mod in seen or mod in local_modules:
            continue
        top = mod.split(".", 1)[0]
        if top in _CORE_IMPORT_PREFIXES:
            continue
        seen.add(mod)
        parts = [p for p in mod.split(".") if p]
        if not parts:
            continue
        rel_lean = Path(*parts).with_suffix(".lean")
        rel_olean = Path(*parts).with_suffix(".olean")
        for desc in dep_descriptors:
            src_root = Path(desc["src_root"])
            has_src = (
                (src_root / rel_lean).is_file()
                or (src_root / "src" / rel_lean).is_file()
                or (src_root / "lean" / rel_lean).is_file()
            )
            if not has_src:
                continue
            lake_dir = Path(desc["lake_dir"])
            has_olean = (
                (lake_dir / "build" / "lib" / "lean" / rel_olean).is_file()
                or (lake_dir / "build" / "lib" / rel_olean).is_file()
            )
            if not has_olean:
                candidates.append(mod)
            break
    candidates.sort()
    return candidates


def warm_mathlib_pool(
    pools_dir: Path,
    t0_db_path: Path,
    *,
    lean_toolchain: str,
    mathlib_rev: str,
    timeout_s: float = 900.0,
    run_seed_oleans: bool = False,
    warm_header_snapshots: bool = True,
    gcs_cache_uri: str | None = None,
) -> dict[str, Any]:
    """Clone Mathlib at pinned `mathlib_rev`, pull prebuilt `.olean` cache (or restore from GCS), and register pool."""
    tc_norm = normalize_toolchain_id(lean_toolchain)
    mrev = mathlib_rev.strip()
    pk = make_pool_key(tc_norm, mrev)
    with _get_pool_warm_lock(f"mathlib:{pk}"):
        return _warm_mathlib_pool_locked(
            pools_dir,
            t0_db_path,
            lean_toolchain=tc_norm,
            mathlib_rev=mrev,
            timeout_s=timeout_s,
            run_seed_oleans=run_seed_oleans,
            warm_header_snapshots=warm_header_snapshots,
            gcs_cache_uri=gcs_cache_uri,
        )


def _pool_matches_expected_toolchain(pdir: Path, expected_tc: str) -> bool:
    """Return True iff `pdir/lean-toolchain` (if present) matches `expected_tc` after normalization."""
    tc_p = pdir / "lean-toolchain"
    if not tc_p.is_file():
        return True
    try:
        actual_tc = normalize_toolchain_id(tc_p.read_text(encoding="utf-8", errors="replace").strip())
    except OSError:
        return True
    want_tc = normalize_toolchain_id(expected_tc)
    return not actual_tc or not want_tc or actual_tc == want_tc


def _warm_mathlib_pool_locked(
    pools_dir: Path,
    t0_db_path: Path,
    *,
    lean_toolchain: str,
    mathlib_rev: str,
    timeout_s: float = 900.0,
    run_seed_oleans: bool = False,
    warm_header_snapshots: bool = True,
    gcs_cache_uri: str | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    tc_norm = normalize_toolchain_id(lean_toolchain)
    mrev = mathlib_rev.strip()
    pk = make_pool_key(tc_norm, mrev)
    target_dir = pool_dir_for_key(pools_dir, pk)
    init_t0_receipts_db(t0_db_path)

    eff_gcs_uri: str | None = None
    gcs_uri_error = ""
    try:
        eff_gcs_uri = resolve_t0_pool_gcs_uri(gcs_cache_uri)
    except ValueError as exc:
        gcs_uri_error = str(exc)

    existing = find_ready_pool_dir(t0_db_path, pools_dir, lean_toolchain=tc_norm, mathlib_rev=mrev)
    if existing is not None and not _pool_matches_expected_toolchain(existing, tc_norm):
        shutil.rmtree(existing, ignore_errors=True)
        existing = None
    if existing is not None:
        normalize_pool_hash_files(existing)
        snap_info: dict[str, Any] = {}
        if warm_header_snapshots:
            try:
                snap_info = warm_pool_header_snapshots(
                    existing,
                    lean_toolchain=tc_norm,
                    mathlib_rev=mrev,
                    timeout_s=min(300.0, timeout_s),
                )
            except Exception as exc:
                snap_info = {"supported": False, "error": str(exc)[:300], "ready_count": 0}
        oleans, sz = _measure_dir_oleans(existing)
        return {
            "ok": True,
            "pool_key": pk,
            "lean_toolchain": tc_norm,
            "mathlib_rev": mrev,
            "pool_dir": str(existing),
            "status": "ready",
            "cached": True,
            "gcs_hit": False,
            "olean_count": oleans,
            "size_bytes": sz,
            "header_snapshots": snap_info,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }

    now = utcnow_iso()
    upsert_base_pool(
        t0_db_path,
        {
            "pool_key": pk,
            "lean_toolchain": tc_norm,
            "mathlib_rev": mrev,
            "pool_dir": str(target_dir),
            "status": "warming",
            "warmed_at_utc": now,
            "last_used_at_utc": now,
        },
    )

    env = _build_env()
    target_dir.parent.mkdir(parents=True, exist_ok=True)

    # 0. Fast-path: restore pre-warmed Mathlib pool archive from regional GCS cache (seconds vs 3-6 min CDN fetch)
    if eff_gcs_uri:
        gcs_res = restore_mathlib_pool_from_gcs(
            target_dir,
            gcs_cache_uri=eff_gcs_uri,
            timeout_s=min(600.0, timeout_s),
        )
        if gcs_res.get("hit") and not _pool_matches_expected_toolchain(target_dir, tc_norm):
            shutil.rmtree(target_dir, ignore_errors=True)
            gcs_res = {"hit": False, "error": "gcs_pool_toolchain_mismatch"}
        if gcs_res.get("hit"):
            normalize_pool_hash_files(target_dir, force=True)
            if run_seed_oleans:
                binary = find_turbo_lean_binary()
                if binary:
                    try:
                        subprocess.run(
                            [binary, "--no-telemetry", "seed-oleans", "--json", "--project-dir", str(target_dir)],
                            cwd=str(target_dir),
                            env=env,
                            capture_output=True,
                            text=True,
                            timeout=timeout_s,
                        )
                    except Exception:
                        pass
            snap_info = {}
            if warm_header_snapshots:
                try:
                    snap_info = warm_pool_header_snapshots(
                        target_dir,
                        lean_toolchain=tc_norm,
                        mathlib_rev=mrev,
                        timeout_s=min(300.0, timeout_s),
                    )
                except Exception as exc:
                    snap_info = {"supported": False, "error": str(exc)[:300], "ready_count": 0}
            oleans, sz = _measure_dir_oleans(target_dir)
            done_at = utcnow_iso()
            upsert_base_pool(
                t0_db_path,
                {
                    "pool_key": pk,
                    "lean_toolchain": tc_norm,
                    "mathlib_rev": mrev,
                    "pool_dir": str(target_dir),
                    "status": "ready",
                    "olean_count": oleans,
                    "size_bytes": sz,
                    "warmed_at_utc": done_at,
                    "last_used_at_utc": done_at,
                    "error_summary": "",
                },
            )
            return {
                "ok": True,
                "pool_key": pk,
                "lean_toolchain": tc_norm,
                "mathlib_rev": mrev,
                "pool_dir": str(target_dir),
                "status": "ready",
                "cached": True,
                "gcs_hit": True,
                "gcs_object_uri": str(gcs_res.get("object_uri") or ""),
                "gcs_restore_sec": float(gcs_res.get("elapsed_sec") or 0.0),
                "olean_count": oleans,
                "size_bytes": sz,
                "header_snapshots": snap_info,
                "elapsed_sec": round(time.perf_counter() - t0, 2),
            }

    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)
    target_dir.mkdir(parents=True, exist_ok=True)

    def _fail(msg: str) -> dict[str, Any]:
        upsert_base_pool(
            t0_db_path,
            {
                "pool_key": pk,
                "lean_toolchain": tc_norm,
                "mathlib_rev": mrev,
                "pool_dir": str(target_dir),
                "status": "failed",
                "error_summary": msg[:600],
            },
        )
        return {
            "ok": False,
            "pool_key": pk,
            "lean_toolchain": tc_norm,
            "mathlib_rev": mrev,
            "pool_dir": str(target_dir),
            "status": "failed",
            "error_summary": msg[:600],
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }

    # 1. Shallow clone mathlib4 at exact pinned commit SHA (with origin remote set so
    #    offline `bwrap` lake builds never attempt to mutate read-only `.git/config`).
    git_steps = (
        ["git", "init", "--quiet"],
        ["git", "remote", "add", "origin", MATHLIB_GIT_URL],
        ["git", "fetch", "--depth=1", "--no-tags", "origin", mrev],
        ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
    )
    for cmd in git_steps:
        try:
            res = subprocess.run(cmd, cwd=str(target_dir), env=env, capture_output=True, text=True, timeout=min(300.0, timeout_s))
        except subprocess.TimeoutExpired:
            return _fail(f"git {cmd[1]} timed out while fetching mathlib {mrev[:12]}")
        if res.returncode != 0:
            return _fail(f"git {cmd[1]} failed: {(res.stderr or res.stdout).strip()[-400:]}")

    # 1b. Enforce exact requested lean-toolchain when a downstream repo pins a patch toolchain
    #     (e.g. v4.33.1) against a mathlib commit whose own `lean-toolchain` says v4.33.0.
    tc_overridden = False
    pool_tc_file = target_dir / "lean-toolchain"
    if pool_tc_file.is_file() and not _pool_matches_expected_toolchain(target_dir, tc_norm):
        try:
            pool_tc_file.write_text(f"{tc_norm}\n", encoding="utf-8")
            tc_overridden = True
        except OSError:
            pass

    # 2. Fetch prebuilt .oleans from Mathlib's official Azure CDN cache (avoids 45-min local compile)
    try:
        cache_proc = subprocess.run(
            ["lake", "exe", "cache", "get"],
            cwd=str(target_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return _fail(f"lake exe cache get timed out after {int(timeout_s)}s")
    except FileNotFoundError:
        return _fail("lake binary not found in PATH / ELAN_HOME")

    oleans_after_cache, _ = _measure_dir_oleans(target_dir)
    if (cache_proc.returncode != 0 or oleans_after_cache == 0) and tc_overridden:
        rem_build_s = max(60.0, float(timeout_s) - (time.perf_counter() - t0))
        try:
            build_proc = subprocess.run(
                ["lake", "build", "Mathlib"],
                cwd=str(target_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=rem_build_s,
            )
            if build_proc.returncode != 0:
                return _fail(f"lake build Mathlib (toolchain override {tc_norm}) failed: {(build_proc.stderr or build_proc.stdout).strip()[-400:]}")
        except subprocess.TimeoutExpired:
            return _fail(f"lake build Mathlib (toolchain override {tc_norm}) timed out after {int(rem_build_s)}s")
    elif cache_proc.returncode != 0:
        return _fail(f"lake exe cache get failed: {(cache_proc.stderr or cache_proc.stdout).strip()[-400:]}")

    # 3. Optionally adopt .oleans into turbo-lean's shared machine CAS
    if run_seed_oleans:
        binary = find_turbo_lean_binary()
        if binary:
            try:
                subprocess.run(
                    [binary, "--no-telemetry", "seed-oleans", "--json", "--project-dir", str(target_dir)],
                    cwd=str(target_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
            except Exception:
                pass

    oleans, sz = _measure_dir_oleans(target_dir)
    if oleans == 0:
        return _fail("lake exe cache get completed but produced 0 .olean artifacts")

    # 3b. Repair any 14-15 char `.hash` files from upstream `lake exe cache get` before read-only bwrap / GCS upload.
    normalize_pool_hash_files(target_dir, force=True)

    # 4. Best-effort pre-warming of Lean 4.35+ shared header snapshots (`import Mathlib`, `import Mathlib.Tactic`)
    snap_info: dict[str, Any] = {}
    if warm_header_snapshots:
        try:
            snap_info = warm_pool_header_snapshots(
                target_dir,
                lean_toolchain=tc_norm,
                mathlib_rev=mrev,
                timeout_s=min(300.0, timeout_s),
            )
            if snap_info.get("ready_count", 0) > 0:
                oleans, sz = _measure_dir_oleans(target_dir)
        except Exception as exc:
            snap_info = {"supported": False, "error": str(exc)[:300], "ready_count": 0}

    done_at = utcnow_iso()
    upsert_base_pool(
        t0_db_path,
        {
            "pool_key": pk,
            "lean_toolchain": tc_norm,
            "mathlib_rev": mrev,
            "pool_dir": str(target_dir),
            "status": "ready",
            "olean_count": oleans,
            "size_bytes": sz,
            "warmed_at_utc": done_at,
            "last_used_at_utc": done_at,
            "error_summary": "",
        },
    )

    # 5. Best-effort write-through upload to shared GCS pool cache so future Spot VMs warm in seconds
    gcs_upload: dict[str, Any] | None = None
    if eff_gcs_uri:
        try:
            gcs_upload = upload_mathlib_pool_to_gcs(
                target_dir,
                gcs_cache_uri=eff_gcs_uri,
                pool_key=pk,
                lean_toolchain=tc_norm,
                mathlib_rev=mrev,
                olean_count=oleans,
                timeout_s=max(600.0, timeout_s),
            )
        except Exception as exc:
            gcs_upload = {"ok": False, "uploaded": False, "error": str(exc)[:300]}
    elif gcs_uri_error:
        gcs_upload = {"ok": False, "uploaded": False, "error": gcs_uri_error}

    res_out: dict[str, Any] = {
        "ok": True,
        "pool_key": pk,
        "lean_toolchain": tc_norm,
        "mathlib_rev": mrev,
        "pool_dir": str(target_dir),
        "status": "ready",
        "cached": False,
        "gcs_hit": False,
        "olean_count": oleans,
        "size_bytes": sz,
        "header_snapshots": snap_info,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
    }
    if gcs_upload is not None:
        res_out["gcs_upload"] = gcs_upload
    return res_out


def warm_cslib_pool(
    pools_dir: Path,
    t0_db_path: Path,
    *,
    lean_toolchain: str,
    cslib_rev: str,
    mathlib_rev: str | None = None,
    timeout_s: float = 1200.0,
    lean_num_threads: int | None = None,
    run_seed_oleans: bool = False,
    warm_header_snapshots: bool = True,
    compiled_types_db: Path | None = None,
    gcs_cache_uri: str | None = None,
) -> dict[str, Any]:
    """Build and cache a pre-warmed `leanprover/cslib` `.olean` overlay pool atop its pinned Mathlib pool."""
    t0 = time.perf_counter()
    tc_norm = normalize_toolchain_id(lean_toolchain)
    crev = cslib_rev.strip()
    resolved_mrev = (mathlib_rev or "").strip() or None

    if not _SAFE_GIT_REV_RE.fullmatch(crev):
        return {
            "ok": False,
            "pool_key": "",
            "pool_kind": "cslib",
            "lean_toolchain": tc_norm,
            "mathlib_rev": resolved_mrev,
            "cslib_rev": crev,
            "pool_dir": "",
            "status": "failed",
            "error_summary": f"Invalid cslib_rev (expected 7-40 hex SHA): {crev[:64]!r}",
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }
    if resolved_mrev is not None and not _SAFE_GIT_REV_RE.fullmatch(resolved_mrev):
        return {
            "ok": False,
            "pool_key": "",
            "pool_kind": "cslib",
            "lean_toolchain": tc_norm,
            "mathlib_rev": resolved_mrev,
            "cslib_rev": crev,
            "pool_dir": "",
            "status": "failed",
            "error_summary": f"Invalid mathlib_rev (expected 7-40 hex SHA): {resolved_mrev[:64]!r}",
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }

    with _get_pool_warm_lock(f"cslib:{tc_norm}:{crev.lower()}"):
        return _warm_cslib_pool_locked(
            pools_dir,
            t0_db_path,
            lean_toolchain=tc_norm,
            cslib_rev=crev,
            mathlib_rev=resolved_mrev,
            timeout_s=timeout_s,
            lean_num_threads=lean_num_threads,
            run_seed_oleans=run_seed_oleans,
            warm_header_snapshots=warm_header_snapshots,
            compiled_types_db=compiled_types_db,
            gcs_cache_uri=gcs_cache_uri,
            t0=t0,
        )


def _warm_cslib_pool_locked(
    pools_dir: Path,
    t0_db_path: Path,
    *,
    lean_toolchain: str,
    cslib_rev: str,
    mathlib_rev: str | None = None,
    timeout_s: float = 1200.0,
    lean_num_threads: int | None = None,
    run_seed_oleans: bool = False,
    warm_header_snapshots: bool = True,
    compiled_types_db: Path | None = None,
    gcs_cache_uri: str | None = None,
    t0: float | None = None,
) -> dict[str, Any]:
    t0 = t0 if t0 is not None else time.perf_counter()
    tc_norm = normalize_toolchain_id(lean_toolchain)
    crev = cslib_rev.strip()
    resolved_mrev = (mathlib_rev or "").strip() or None
    init_t0_receipts_db(t0_db_path)

    def _maybe_index_compiled_types(pdir: Path, rev_val: str) -> dict[str, Any] | None:
        if compiled_types_db is None:
            return None
        try:
            from .compiled_types import index_cslib_pool_compiled_types

            return index_cslib_pool_compiled_types(
                pdir,
                compiled_types_db,
                commit_sha=rev_val,
                toolchain=tc_norm,
                append=True,
                timeout_sec=min(300.0, timeout_s),
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:300]}

    existing_match = _find_ready_cslib_pool_match(
        t0_db_path,
        pools_dir,
        lean_toolchain=tc_norm,
        cslib_rev=crev,
        mathlib_rev=resolved_mrev,
    )
    if existing_match is not None:
        existing, pk_existing, existing_mrev = existing_match
        oleans, sz = _measure_dir_oleans(existing / ".lake" / "build")
        ct_info = _maybe_index_compiled_types(existing, crev)
        res_cached: dict[str, Any] = {
            "ok": True,
            "pool_key": pk_existing,
            "pool_kind": "cslib",
            "lean_toolchain": tc_norm,
            "mathlib_rev": existing_mrev,
            "cslib_rev": crev,
            "pool_dir": str(existing),
            "status": "ready",
            "cached": True,
            "olean_count": oleans,
            "size_bytes": sz,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }
        if ct_info is not None:
            res_cached["compiled_types"] = ct_info
        return res_cached

    env = _build_env()
    env["ELAN_TOOLCHAIN"] = tc_norm
    if lean_num_threads is not None and int(lean_num_threads) > 0:
        nth = str(int(lean_num_threads))
        env["LEAN_NUM_THREADS"] = nth
        env["LAKE_JOBS"] = nth

    pools_root = Path(pools_dir).resolve()
    pools_root.mkdir(parents=True, exist_ok=True)
    staging_dir = pools_root / f".tmp_cslib_{crev[:12]}_{os.getpid()}_{threading.get_ident()}_{int(time.time() * 1000)}"
    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    target_dir: Path | None = None
    renamed_to_target = False
    pk = make_cslib_pool_key(tc_norm, resolved_mrev, crev)

    def _fail(msg: str) -> dict[str, Any]:
        if not renamed_to_target and staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        recorded_dir = str(target_dir) if (renamed_to_target and target_dir is not None) else ""
        upsert_base_pool(
            t0_db_path,
            {
                "pool_key": pk,
                "pool_kind": "cslib",
                "lean_toolchain": tc_norm,
                "mathlib_rev": resolved_mrev,
                "cslib_rev": crev,
                "pool_dir": recorded_dir,
                "status": "failed",
                "error_summary": msg[:600],
            },
        )
        return {
            "ok": False,
            "pool_key": pk,
            "pool_kind": "cslib",
            "lean_toolchain": tc_norm,
            "mathlib_rev": resolved_mrev,
            "cslib_rev": crev,
            "pool_dir": recorded_dir,
            "status": "failed",
            "error_summary": msg[:600],
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }

    # 1. Shallow-clone leanprover/cslib at exact pinned commit SHA.
    git_steps = (
        ["git", "init", "--quiet"],
        ["git", "remote", "add", "origin", CSLIB_GIT_URL],
        ["git", "fetch", "--depth=1", "--no-tags", "origin", "--", crev],
        ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
    )
    for cmd in git_steps:
        try:
            res = subprocess.run(
                cmd,
                cwd=str(staging_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=min(300.0, timeout_s),
            )
        except subprocess.TimeoutExpired:
            return _fail(f"git {cmd[1]} timed out while fetching cslib {crev[:12]}")
        if res.returncode != 0:
            return _fail(f"git {cmd[1]} failed: {(res.stderr or res.stdout).strip()[-400:]}")

    # 2. Discover pinned mathlib_rev from cslib's lake-manifest.json if caller did not supply one.
    manifest_p = staging_dir / "lake-manifest.json"
    if not resolved_mrev and manifest_p.is_file():
        try:
            parsed_m = parse_lake_manifest(manifest_p.read_text(encoding="utf-8", errors="replace"))
            if parsed_m.get("mathlib_rev"):
                cand_mrev = str(parsed_m["mathlib_rev"]).strip()
                if _SAFE_GIT_REV_RE.fullmatch(cand_mrev):
                    resolved_mrev = cand_mrev
        except OSError:
            pass

    pk = make_cslib_pool_key(tc_norm, resolved_mrev, crev)
    target_dir = cslib_pool_dir_for_key(pools_dir, pk)
    if not target_dir.resolve().is_relative_to(pools_root):
        return _fail(f"CSLib pool path escaped pools_dir: {target_dir}")

    # Check cache again now that resolved_mrev is known.
    existing_resolved_match = _find_ready_cslib_pool_match(
        t0_db_path,
        pools_dir,
        lean_toolchain=tc_norm,
        cslib_rev=crev,
        mathlib_rev=resolved_mrev,
    )
    if existing_resolved_match is not None:
        existing_resolved, pk_res, res_mrev = existing_resolved_match
        shutil.rmtree(staging_dir, ignore_errors=True)
        oleans, sz = _measure_dir_oleans(existing_resolved / ".lake" / "build")
        ct_info = _maybe_index_compiled_types(existing_resolved, crev)
        res_existing: dict[str, Any] = {
            "ok": True,
            "pool_key": pk_res,
            "pool_kind": "cslib",
            "lean_toolchain": tc_norm,
            "mathlib_rev": res_mrev,
            "cslib_rev": crev,
            "pool_dir": str(existing_resolved),
            "status": "ready",
            "cached": True,
            "olean_count": oleans,
            "size_bytes": sz,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }
        if ct_info is not None:
            res_existing["compiled_types"] = ct_info
        return res_existing

    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)
    staging_dir.rename(target_dir)
    renamed_to_target = True

    now = utcnow_iso()
    upsert_base_pool(
        t0_db_path,
        {
            "pool_key": pk,
            "pool_kind": "cslib",
            "lean_toolchain": tc_norm,
            "mathlib_rev": resolved_mrev,
            "cslib_rev": crev,
            "pool_dir": str(target_dir),
            "status": "warming",
            "warmed_at_utc": now,
            "last_used_at_utc": now,
        },
    )

    # 3. Warm/reuse CSLib's pinned Mathlib base pool and overlay it via zero-copy symlinks.
    if resolved_mrev:
        mres = warm_mathlib_pool(
            pools_dir,
            t0_db_path,
            lean_toolchain=tc_norm,
            mathlib_rev=resolved_mrev,
            timeout_s=min(900.0, timeout_s),
            run_seed_oleans=run_seed_oleans,
            warm_header_snapshots=warm_header_snapshots,
            gcs_cache_uri=gcs_cache_uri,
        )
        if not mres.get("ok"):
            return _fail(f"mathlib base pool warm failed: {mres.get('error_summary', 'unknown')}")
        seed_workspace_from_pool(Path(str(mres["pool_dir"])), target_dir, mode="symlink")

    # 4. Prefetch any non-Mathlib pinned dependencies declared by CSLib's lake-manifest.json.
    prefetch_manifest_packages(
        target_dir,
        target_dir,
        pkg_cache_dir=resolve_t0_pkg_cache_dir(pools_dir),
        link_mode="hardlink",
        timeout_s=min(120.0, timeout_s),
    )

    # 5. Compile Cslib .oleans against the seeded Mathlib pool.
    remaining_s = max(60.0, timeout_s - (time.perf_counter() - t0))
    try:
        build_proc = subprocess.run(
            ["lake", "build", "--offline", "Cslib"],
            cwd=str(target_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=remaining_s,
        )
        combined = (build_proc.stderr or "") + "\n" + (build_proc.stdout or "")
        if build_proc.returncode != 0 and "--offline" in combined and "unknown" in combined.lower():
            build_proc = subprocess.run(
                ["lake", "build", "Cslib"],
                cwd=str(target_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=max(60.0, timeout_s - (time.perf_counter() - t0)),
            )
    except subprocess.TimeoutExpired:
        return _fail(f"lake build Cslib timed out after {int(timeout_s)}s")
    except FileNotFoundError:
        return _fail("lake binary not found in PATH / ELAN_HOME")

    if build_proc.returncode != 0:
        return _fail(f"lake build Cslib failed: {(build_proc.stderr or build_proc.stdout).strip()[-400:]}")

    # 6. Optionally adopt built Cslib .oleans into turbo-lean CAS.
    if run_seed_oleans:
        binary = find_turbo_lean_binary()
        if binary:
            try:
                subprocess.run(
                    [binary, "--no-telemetry", "seed-oleans", "--json", "--project-dir", str(target_dir)],
                    cwd=str(target_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=min(300.0, timeout_s),
                )
            except Exception:
                pass

    oleans, sz = _measure_dir_oleans(target_dir / ".lake" / "build")
    if oleans == 0:
        return _fail("lake build Cslib completed but produced 0 .olean artifacts")

    normalize_pool_hash_files(target_dir, force=True)

    # 7. Optionally extract kernel-elaborated CSLib types into `compiled_types.db` (best-effort).
    ct_info = _maybe_index_compiled_types(target_dir, crev)

    done_at = utcnow_iso()
    upsert_base_pool(
        t0_db_path,
        {
            "pool_key": pk,
            "pool_kind": "cslib",
            "lean_toolchain": tc_norm,
            "mathlib_rev": resolved_mrev,
            "cslib_rev": crev,
            "pool_dir": str(target_dir),
            "status": "ready",
            "olean_count": oleans,
            "size_bytes": sz,
            "warmed_at_utc": done_at,
            "last_used_at_utc": done_at,
            "error_summary": "",
        },
    )
    res_built: dict[str, Any] = {
        "ok": True,
        "pool_key": pk,
        "pool_kind": "cslib",
        "lean_toolchain": tc_norm,
        "mathlib_rev": resolved_mrev,
        "cslib_rev": crev,
        "pool_dir": str(target_dir),
        "status": "ready",
        "cached": False,
        "olean_count": oleans,
        "size_bytes": sz,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
    }
    if ct_info is not None:
        res_built["compiled_types"] = ct_info
    return res_built


def prune_pools(pools_dir: Path, t0_db_path: Path, *, max_bytes: int) -> dict[str, Any]:
    """LRU-evict oldest warmed pools when total disk footprint exceeds `max_bytes`.

    Preserves referential integrity between CSLib overlay pools and their backing Mathlib pools:
    a Mathlib pool's effective LRU timestamp is at least the newest dependent CSLib pool's
    timestamp, and if a Mathlib pool must be evicted, any remaining dependent CSLib pools are
    cascade-evicted in the same transaction so dangling symlinks are never left behind.
    """
    pools = [p for p in list_base_pools(t0_db_path) if p["status"] == "ready"]
    dependents_by_mathlib: dict[str, list[dict[str, Any]]] = {}
    for p in pools:
        if str(p.get("pool_kind") or "mathlib") == "cslib" and p.get("mathlib_rev"):
            backing_pk = make_pool_key(str(p.get("lean_toolchain") or ""), str(p.get("mathlib_rev") or ""))
            dependents_by_mathlib.setdefault(backing_pk, []).append(p)

    def _effective_lru_key(p: dict[str, Any]) -> tuple[str, int, str]:
        lu = str(p.get("last_used_at_utc") or "")
        is_mathlib = str(p.get("pool_kind") or "mathlib") != "cslib"
        if is_mathlib:
            deps = dependents_by_mathlib.get(p["pool_key"]) or []
            for d in deps:
                d_lu = str(d.get("last_used_at_utc") or "")
                if d_lu > lu:
                    lu = d_lu
        # On equal timestamps, evict overlay CSLib pools before their backing Mathlib pool
        return (lu, 1 if is_mathlib else 0, str(p["pool_key"]))

    pools.sort(key=_effective_lru_key)
    total_bytes = sum(int(p["size_bytes"]) for p in pools)
    evicted: list[str] = []
    evicted_set: set[str] = set()
    freed = 0

    conn = _connect_rw(t0_db_path) if Path(t0_db_path).is_file() else None
    try:
        def _evict_one(entry: dict[str, Any]) -> None:
            nonlocal total_bytes, freed
            pk_e = str(entry["pool_key"])
            if pk_e in evicted_set:
                return
            pdir = Path(entry["pool_dir"])
            if pdir.is_dir():
                shutil.rmtree(pdir, ignore_errors=True)
            if conn is not None:
                conn.execute("DELETE FROM t0_base_pools WHERE pool_key = ?", (pk_e,))
            evicted_set.add(pk_e)
            evicted.append(pk_e)
            sz = int(entry["size_bytes"])
            total_bytes -= sz
            freed += sz

        for p in pools:
            if total_bytes <= max_bytes:
                break
            if p["pool_key"] in evicted_set:
                continue
            # If evicting a backing Mathlib pool, cascade-evict any dependent CSLib overlay pools first
            if str(p.get("pool_kind") or "mathlib") != "cslib":
                for dep in dependents_by_mathlib.get(p["pool_key"]) or []:
                    _evict_one(dep)
                if total_bytes <= max_bytes:
                    break
            _evict_one(p)
        if conn is not None and evicted:
            conn.commit()
    finally:
        if conn is not None:
            conn.close()

    return {
        "evicted_pools": evicted,
        "evicted_count": len(evicted),
        "freed_bytes": freed,
        "remaining_bytes": max(0, total_bytes),
        "max_bytes": max_bytes,
    }
