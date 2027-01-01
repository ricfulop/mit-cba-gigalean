"""Async T0 Lean 4.37.1 kernel verification daemon & receipt generator for GigaLean submissions.

Runs natively on the Linux host (``gigalean-t0-verifier.service``) where ``bubblewrap``
(``bwrap``) provides OS-level mount/PID/network isolation without requiring elevated
Docker privileges on ``gigalean-api``.

Each standalone Lean 4 proof snippet submitted via ``POST /api/v1/submissions`` is:
1. Audited with ``turbo-lean audit-spec --require-nonempty`` (~1-15 ms anti-vacuity gate).
2. Kernel-replayed inside ``turbo-lean ci-verify --mode untrusted --receipt ...`` on
   ``leanprover/lean4:v4.37.1`` with strict zero-unsafe / standard-axioms-only policy
   and signed with GigaLean's persistent Ed25519 receipt signing key.
3. Offline-verified via ``turbo-lean verify-receipt --require-signature --verify-pubkey``.
4. Persisted back atomically to ``sub-<id>.json`` + ``sub-<id>.receipt.json``.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import Any

DEFAULT_LEAN_TOOLCHAIN = "leanprover/lean4:v4.37.1"
VERIFIER_AUTHORITY_NOTE = (
    "Hosted verifier checks standalone snippets against installed Lean toolchains "
    "(default leanprover/lean4:v4.37.1). Keep authoritative proof state in a local VBM "
    "store or version-controlled repository and recheck final proofs locally."
)


def normalize_toolchain_id(toolchain: str | None) -> str:
    """Normalize a Lean toolchain specifier (`v4.36.0`, `leanprover--lean4---v4.36.0`, etc.)."""
    raw = (toolchain or "").strip()
    if not raw:
        return DEFAULT_LEAN_TOOLCHAIN
    if "---" in raw and "--" in raw:
        org_repo, tag = raw.split("---", 1)
        return f"{org_repo.replace('--', '/')}:{tag}"
    if "/" not in raw and ":" not in raw:
        tag = raw if raw.startswith("v") else f"v{raw}"
        return f"leanprover/lean4:{tag}"
    return raw


def discover_installed_toolchains() -> list[str]:
    """Return sorted list of Lean toolchains installed under ELAN_HOME/toolchains."""
    env = _build_env()
    elan_home = Path(env.get("ELAN_HOME") or (Path.home() / ".elan"))
    tc_dir = elan_home / "toolchains"
    found: list[str] = []
    if tc_dir.is_dir():
        for entry in sorted(tc_dir.iterdir()):
            if entry.is_dir() and "---" in entry.name:
                norm = normalize_toolchain_id(entry.name)
                if norm not in found:
                    found.append(norm)
    return found


_STRICT_TURBO_LEAN_TOML = """# GigaLean T0 quarantine policy: strict standard axioms only, zero unsafe/FFI.
[axioms]
allow = ["propext", "Classical.choice", "Quot.sound"]

[unsafe]
allow = []
"""


def resolve_t0_state_dir(repo_root: Path | None = None) -> Path:
    env_dir = (os.environ.get("GIGALEAN_T0_STATE_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    sub_env = (os.environ.get("GIGALEAN_SUBMISSIONS_DIR") or "").strip()
    if sub_env:
        # e.g. /data/submissions/pending -> /data/t0-verifier
        sub_p = Path(sub_env).resolve()
        if sub_p.name == "pending" and sub_p.parent.name == "submissions":
            return sub_p.parent.parent / "t0-verifier"
        return sub_p.parent / "t0-verifier"
    if repo_root is not None:
        return Path(repo_root).resolve() / "submissions" / "t0-verifier"
    return Path("/mnt/gigalean-data/t0-verifier")


def find_turbo_lean_binary() -> str | None:
    env_bin = (os.environ.get("TURBO_LEAN_BIN") or "").strip()
    if env_bin and os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin
    found = shutil.which("turbo-lean")
    if found:
        return found
    for cand in (
        Path("/mnt/gigalean-data/bin/turbo-lean"),
        Path("/usr/local/bin/turbo-lean"),
        Path.home() / ".local" / "bin" / "turbo-lean",
    ):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _has_bwrap() -> bool:
    if platform.system() != "Linux":
        return False
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return False
    try:
        p = subprocess.run(
            [bwrap, "--ro-bind", "/", "/", "--unshare-all", "--die-with-parent", "/bin/true"],
            capture_output=True,
            timeout=5.0,
        )
        return p.returncode == 0
    except Exception:
        return False


def _build_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    for prefix in (
        "/mnt/gigalean-data/bin",
        "/mnt/gigalean-data/elan/bin",
        str(Path.home() / ".local" / "bin"),
        str(Path.home() / ".elan" / "bin"),
        "/usr/local/bin",
    ):
        if os.path.isdir(prefix) and prefix not in parts:
            parts.insert(0, prefix)
    env["PATH"] = os.pathsep.join(parts)
    if not env.get("ELAN_HOME"):
        for cand in ("/mnt/gigalean-data/elan", str(Path.home() / ".elan")):
            if os.path.isdir(cand):
                env["ELAN_HOME"] = cand
                break
    if not env.get("TURBO_LEAN_HOME") and os.path.isdir("/mnt/gigalean-data/turbo-lean-cache"):
        env["TURBO_LEAN_HOME"] = "/mnt/gigalean-data/turbo-lean-cache"
    if extra:
        env.update(extra)
    return env


def _parse_json(stdout: str, stderr: str) -> dict[str, Any]:
    for text in (stdout, stderr):
        s = (text or "").strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        first = s.find("{")
        last = s.rfind("}")
        if first != -1 and last > first:
            try:
                obj = json.loads(s[first : last + 1])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                pass
    return {}


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _turbo_lean_version(binary: str) -> str:
    try:
        p = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=5.0, env=_build_env())
        return (p.stdout or p.stderr or "").strip()
    except Exception:
        return ""


def ensure_signing_key(state_dir: Path) -> tuple[str, str]:
    """Ensure a persistent 32-byte Ed25519 hex signing seed exists and return ``(seed_hex, pubkey_hex)``."""
    state_dir.mkdir(parents=True, exist_ok=True)
    key_path = state_dir / "signing.key"
    pub_path = state_dir / "pubkey.hex"

    env_key = (os.environ.get("TURBO_LEAN_RECEIPT_SIGNING_KEY") or "").strip()
    if env_key and len(env_key) == 64:
        seed = env_key
    elif key_path.is_file():
        seed = key_path.read_text(encoding="utf-8").strip()
    else:
        seed = secrets.token_hex(32)
        key_path.write_text(seed + "\n", encoding="utf-8")
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass

    pubkey = pub_path.read_text(encoding="utf-8").strip() if pub_path.is_file() else ""
    return seed, pubkey


def _cache_pubkey(state_dir: Path, pubkey: str) -> None:
    if not pubkey:
        return
    pub_path = state_dir / "pubkey.hex"
    try:
        if not pub_path.is_file() or pub_path.read_text(encoding="utf-8").strip() != pubkey:
            pub_path.write_text(pubkey.strip() + "\n", encoding="utf-8")
    except OSError:
        pass


def _materialize_project(proj: Path, lean_code: str, *, toolchain: str = DEFAULT_LEAN_TOOLCHAIN) -> Path:
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "lean-toolchain").write_text(f"{toolchain}\n", encoding="utf-8")
    (proj / "lakefile.toml").write_text(
        'name = "gigalean_submission"\n'
        'defaultTargets = ["Submission"]\n\n'
        "[[lean_lib]]\n"
        'name = "Submission"\n',
        encoding="utf-8",
    )
    (proj / "turbo-lean.toml").write_text(_STRICT_TURBO_LEAN_TOML, encoding="utf-8")
    src = proj / "Submission.lean"
    body = lean_code if lean_code.endswith("\n") else lean_code + "\n"
    src.write_text(body, encoding="utf-8")
    return src


def _resolve_verifier_pools_and_db(
    pools_dir: Path | None = None,
    t0_db_path: Path | None = None,
) -> tuple[Path | None, Path | None]:
    """Best-effort resolution of host Mathlib base pools directory and T0 receipts DB."""
    from .t0_corpus import resolve_t0_receipts_db_path
    from .t0_pools import resolve_t0_pools_dir

    eff_pools: Path | None = Path(pools_dir).resolve() if pools_dir is not None else None
    if eff_pools is None:
        cand = resolve_t0_pools_dir()
        if cand.is_dir():
            eff_pools = cand
    eff_db: Path | None = Path(t0_db_path).resolve() if t0_db_path is not None else None
    if eff_db is None:
        cand_db = resolve_t0_receipts_db_path()
        if cand_db.is_file():
            eff_db = cand_db
    return eff_pools, eff_db


def summarize_verifier_header_snapshots(
    state_dir: Path,
    *,
    pools_dir: Path | None = None,
    t0_db_path: Path | None = None,
) -> dict[str, Any]:
    """Summarize pre-warmed stdlib and Mathlib header snapshots available to this verifier host."""
    from .header_snapshots import (
        header_snapshots_enabled,
        list_header_snapshot_records,
        pool_snapshots_dir,
    )

    enabled = header_snapshots_enabled()
    stdlib_items: list[dict[str, Any]] = []
    stdlib_root = Path(state_dir).resolve() / "header-snapshots"
    if enabled and stdlib_root.is_dir():
        for tc_sub in sorted(stdlib_root.iterdir()):
            if not tc_sub.is_dir():
                continue
            for rec in list_header_snapshot_records(tc_sub):
                stdlib_items.append(
                    {
                        "lean_toolchain": str(rec.get("lean_toolchain") or ""),
                        "header": str(rec.get("header") or "").strip(),
                        "snapshot_key": str(rec.get("snapshot_key") or ""),
                        "size_bytes": int(rec.get("size_bytes") or 0),
                    }
                )

    pool_items: list[dict[str, Any]] = []
    eff_pools, _ = _resolve_verifier_pools_and_db(pools_dir=pools_dir, t0_db_path=t0_db_path)
    if enabled and eff_pools is not None and eff_pools.is_dir():
        for entry in sorted(eff_pools.iterdir()):
            if not entry.is_dir():
                continue
            sdir = pool_snapshots_dir(entry)
            if not sdir.is_dir():
                continue
            for rec in list_header_snapshot_records(sdir):
                pool_items.append(
                    {
                        "lean_toolchain": str(rec.get("lean_toolchain") or ""),
                        "mathlib_rev": rec.get("mathlib_rev"),
                        "header": str(rec.get("header") or "").strip(),
                        "snapshot_key": str(rec.get("snapshot_key") or ""),
                        "size_bytes": int(rec.get("size_bytes") or 0),
                    }
                )

    return {
        "enabled": enabled,
        "total_ready": len(stdlib_items) + len(pool_items),
        "stdlib_snapshots": stdlib_items,
        "mathlib_pool_snapshots": pool_items,
    }


def warm_verifier_header_snapshots(
    state_dir: Path,
    *,
    toolchains: list[str] | tuple[str, ...] | None = None,
    pools_dir: Path | None = None,
    t0_db_path: Path | None = None,
    timeout_s: float = 180.0,
    force: bool = False,
) -> dict[str, Any]:
    """Pre-warm stdlib (`import Std`, `import Lean`) and ready Mathlib pool header snapshots for 4.35+ toolchains."""
    from .header_snapshots import (
        header_snapshots_enabled,
        supports_header_snapshots,
        warm_pool_header_snapshots,
        warm_stdlib_header_snapshots,
    )
    from .t0_pools import find_ready_pool_for_toolchain

    t0 = time.perf_counter()
    if not header_snapshots_enabled():
        return {"enabled": False, "stdlib": [], "mathlib_pools": [], "elapsed_sec": 0.0}

    tc_list = list(toolchains) if toolchains else (discover_installed_toolchains() or [DEFAULT_LEAN_TOOLCHAIN])
    eff_pools, eff_db = _resolve_verifier_pools_and_db(pools_dir=pools_dir, t0_db_path=t0_db_path)

    stdlib_results: list[dict[str, Any]] = []
    pool_results: list[dict[str, Any]] = []
    for raw_tc in tc_list:
        tc_norm = normalize_toolchain_id(raw_tc)
        if not supports_header_snapshots(tc_norm):
            continue
        stdlib_results.append(
            warm_stdlib_header_snapshots(
                state_dir,
                lean_toolchain=tc_norm,
                timeout_s=min(120.0, timeout_s),
                force=force,
            )
        )
        if eff_pools is not None:
            match = find_ready_pool_for_toolchain(
                eff_db or (eff_pools.parent / "gigalean_t0_receipts.db"),
                eff_pools,
                lean_toolchain=tc_norm,
            )
            if match is not None:
                pdir, mrev = match
                pool_results.append(
                    warm_pool_header_snapshots(
                        pdir,
                        lean_toolchain=tc_norm,
                        mathlib_rev=mrev or None,
                        timeout_s=timeout_s,
                        force=force,
                    )
                )

    return {
        "enabled": True,
        "stdlib": stdlib_results,
        "mathlib_pools": pool_results,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


def _verify_snippet_direct_kernel(
    lean_code: str,
    *,
    state_dir: Path,
    toolchain: str,
    require_sandbox: bool,
    max_memory_mb: int,
    timeout_s: float,
    bwrap_ok: bool,
    binary: str | None,
    tl_ver: str,
    pool_dir: Path | None,
    mathlib_rev: str | None,
    matched_snapshot: tuple[str, Path] | None,
    t0: float,
    now_iso: str,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Verify a standalone snippet via offline `bwrap` + direct `lean [--incr-load=<snap>]` + `trustLevel := 0` audit."""
    from .ed25519 import sign_gigalean_receipt, verify_gigalean_receipt_signature
    from .header_snapshots import (
        collect_pool_lean_paths,
        collect_pool_shared_lib_dirs,
        resolve_toolchain_dir,
    )
    from .t0_corpus import (
        _LEAN4_KERNEL_AUDIT_SCRIPT,
        _parse_kernel_audit_output,
        _run_offline_bwrap_command,
        STANDARD_LEAN_AXIOMS,
    )

    tc_norm = normalize_toolchain_id(toolchain)
    mode = "untrusted" if bwrap_ok else "trusted"
    sandbox_backend = "bwrap" if bwrap_ok else "trusted_host"
    seed_hex, _ = ensure_signing_key(state_dir)
    env = _build_env()
    elan_home = str(env.get("ELAN_HOME") or (Path.home() / ".elan"))
    tc_dir = resolve_toolchain_dir(elan_home, tc_norm)
    if tc_dir is None:
        return (
            {
                "status": "toolchain_unsupported",
                "verified": False,
                "stage": "toolchain_check",
                "toolchain": tc_norm,
                "turbo_lean_version": tl_ver,
                "sandbox_backend": sandbox_backend,
                "header_snapshot_hit": False,
                "mathlib_pool_used": pool_dir is not None,
                "reasons": [f"Lean toolchain '{tc_norm}' not installed under ELAN_HOME"],
                "checked_at_utc": now_iso,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            },
            None,
        )

    with tempfile.TemporaryDirectory(prefix="gigalean_t0_snap_") as td:
        proj = Path(td).resolve() / "proj"
        src = _materialize_project(proj, lean_code, toolchain=tc_norm)

        # Stage 1: fast anti-vacuity / forbidden-syntax static specification audit when turbo-lean is present
        if binary:
            spec_proc = subprocess.run(
                [
                    binary,
                    "--no-telemetry",
                    "audit-spec",
                    "--json",
                    "--require-nonempty",
                    "--project-dir",
                    str(proj),
                    str(src),
                ],
                cwd=str(proj),
                env=env,
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            spec_raw = _parse_json(spec_proc.stdout, spec_proc.stderr)
            spec_ok = bool(spec_raw.get("ok", spec_proc.returncode == 0)) if spec_raw else (spec_proc.returncode == 0)
            if not spec_ok:
                reason = str(spec_raw.get("error") or spec_proc.stderr.strip() or "audit-spec flagged vacuous/trivial/empty spec")[:400]
                return (
                    {
                        "status": "t0_rejected",
                        "verified": False,
                        "stage": "audit_spec",
                        "toolchain": tc_norm,
                        "turbo_lean_version": tl_ver,
                        "sandbox_backend": sandbox_backend,
                        "header_snapshot_hit": False,
                        "mathlib_pool_used": pool_dir is not None,
                        "reasons": [reason],
                        "audit_spec": spec_raw,
                        "checked_at_utc": now_iso,
                        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    },
                    None,
                )

        lean_paths: list[str] = [str(proj)]
        direct_env: dict[str, str] = {}
        if pool_dir is not None:
            lean_paths.extend(str(p) for p in collect_pool_lean_paths(pool_dir))
            sh_dirs = [str(p) for p in collect_pool_shared_lib_dirs(pool_dir)]
            if sh_dirs:
                sh_joined = os.pathsep.join(sh_dirs)
                direct_env["LD_LIBRARY_PATH"] = sh_joined
                direct_env["DYLD_LIBRARY_PATH"] = sh_joined
        direct_env["LEAN_PATH"] = os.pathsep.join(lean_paths)

        olean_path = proj / "Submission.olean"
        used_snapshot = matched_snapshot is not None
        base_compile_args = [
            "lean",
            "-M",
            str(max_memory_mb),
            "-R",
            str(proj),
            "-o",
            str(olean_path),
            str(src),
        ]
        compile_args = (
            ["lean", f"--incr-load={matched_snapshot[1]}", *base_compile_args[1:]]
            if matched_snapshot is not None
            else base_compile_args
        )

        # Stage 2: offline bwrap direct kernel elaboration & typechecking
        try:
            rem = max(10.0, timeout_s - (time.perf_counter() - t0))
            comp_proc = _run_offline_bwrap_command(
                compile_args,
                proj_dir=proj,
                bwrap_ok=bwrap_ok,
                elan_home=elan_home,
                lean_num_threads=None,
                timeout_s=rem,
                toolchain=tc_norm,
                extra_env=direct_env,
            )
            combined_comp = (comp_proc.stderr or "") + "\n" + (comp_proc.stdout or "")
            if (
                used_snapshot
                and comp_proc.returncode != 0
                and (
                    "incr-load" in combined_comp.lower()
                    or "snapshot" in combined_comp.lower()
                    or "failed to load" in combined_comp.lower()
                    or (matched_snapshot is not None and str(matched_snapshot[1]) in combined_comp)
                    or ".snap" in combined_comp.lower()
                )
            ):
                # Fail-safe automatic cold fallback if snapshot load itself errored
                used_snapshot = False
                if olean_path.exists():
                    olean_path.unlink(missing_ok=True)
                rem = max(10.0, timeout_s - (time.perf_counter() - t0))
                comp_proc = _run_offline_bwrap_command(
                    base_compile_args,
                    proj_dir=proj,
                    bwrap_ok=bwrap_ok,
                    elan_home=elan_home,
                    lean_num_threads=None,
                    timeout_s=rem,
                    toolchain=tc_norm,
                    extra_env=direct_env,
                )
                combined_comp = (comp_proc.stderr or "") + "\n" + (comp_proc.stdout or "")
        except subprocess.TimeoutExpired:
            return (
                {
                    "status": "t0_rejected",
                    "verified": False,
                    "stage": "lean_compile",
                    "toolchain": tc_norm,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "header_snapshot_hit": used_snapshot,
                    "header_snapshot_header": matched_snapshot[0].strip() if used_snapshot and matched_snapshot else None,
                    "mathlib_pool_used": pool_dir is not None,
                    "mathlib_rev": mathlib_rev,
                    "reasons": [f"kernel verification timed out after {int(timeout_s)}s"],
                    "checked_at_utc": now_iso,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
                None,
            )

        if comp_proc.returncode != 0 or not olean_path.is_file():
            err_detail = (comp_proc.stderr.strip() or comp_proc.stdout.strip() or "lean kernel compilation failed")[:600]
            return (
                {
                    "status": "t0_rejected",
                    "verified": False,
                    "stage": "lean_compile",
                    "toolchain": tc_norm,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "header_snapshot_hit": used_snapshot,
                    "header_snapshot_header": matched_snapshot[0].strip() if used_snapshot and matched_snapshot else None,
                    "mathlib_pool_used": pool_dir is not None,
                    "mathlib_rev": mathlib_rev,
                    "reasons": [err_detail],
                    "checked_at_utc": now_iso,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
                None,
            )

        # Stage 3: offline bwrap trustLevel := 0 transitive axiom & unsafe audit
        audit_script = proj / "_gigalean_t0_audit.lean"
        audit_script.write_text(_LEAN4_KERNEL_AUDIT_SCRIPT, encoding="utf-8")
        try:
            audit_timeout = max(15.0, min(60.0, timeout_s - (time.perf_counter() - t0) + 15.0))
            audit_proc = _run_offline_bwrap_command(
                ["lean", "--run", audit_script.name, "Submission"],
                proj_dir=proj,
                bwrap_ok=bwrap_ok,
                elan_home=elan_home,
                lean_num_threads=None,
                timeout_s=audit_timeout,
                toolchain=tc_norm,
                extra_env=direct_env,
            )
            audit_results = _parse_kernel_audit_output(audit_proc.stdout)
        except subprocess.TimeoutExpired:
            return (
                {
                    "status": "t0_rejected",
                    "verified": False,
                    "stage": "kernel_audit",
                    "toolchain": tc_norm,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "header_snapshot_hit": used_snapshot,
                    "mathlib_pool_used": pool_dir is not None,
                    "mathlib_rev": mathlib_rev,
                    "reasons": ["kernel transitive axiom audit timed out"],
                    "checked_at_utc": now_iso,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
                None,
            )
        finally:
            audit_script.unlink(missing_ok=True)

        ares = audit_results.get("Submission")
        reject_reason = ""
        if not ares:
            reject_reason = (audit_proc.stderr.strip() or audit_proc.stdout.strip() or "missing kernel audit entry for Submission")[:500]
        elif not ares.get("ok"):
            reject_reason = f"kernel audit error: {ares.get('error', 'unknown')}"[:500]
        elif int(ares.get("decls") or 0) <= 0:
            reject_reason = "submission defines 0 kernel declarations"
        elif ares.get("unsafe"):
            reject_reason = f"unsafe declarations detected: {', '.join(list(ares['unsafe'])[:8])}"
        else:
            extra_ax = sorted(set(ares.get("axioms") or []) - STANDARD_LEAN_AXIOMS)
            if extra_ax:
                reject_reason = f"non-standard axioms detected: {', '.join(extra_ax[:8])}"

        if reject_reason:
            return (
                {
                    "status": "t0_rejected",
                    "verified": False,
                    "stage": "kernel_audit",
                    "toolchain": tc_norm,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "header_snapshot_hit": used_snapshot,
                    "header_snapshot_header": matched_snapshot[0].strip() if used_snapshot and matched_snapshot else None,
                    "mathlib_pool_used": pool_dir is not None,
                    "mathlib_rev": mathlib_rev,
                    "reasons": [reject_reason],
                    "checked_at_utc": now_iso,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
                None,
            )

        # Stage 4: RFC 8032 Ed25519 receipt signing & offline verification
        olean_sha256 = hashlib.sha256(olean_path.read_bytes()).hexdigest()
        source_sha256 = hashlib.sha256(src.read_bytes()).hexdigest()
        used_axioms = sorted(set(ares.get("axioms") or [])) or sorted(STANDARD_LEAN_AXIOMS)
        raw_receipt = {
            "schema_version": "gigalean-t0-kernel-v1",
            "mode": mode,
            "lane": "interactive_mathlib_snapshot" if pool_dir is not None else "interactive_header_snapshot",
            "kernel_engine": "lean4-kernel-bwrap",
            "sandbox_backend": sandbox_backend,
            "lean_toolchain": tc_norm,
            "mathlib_rev": mathlib_rev,
            "source_sha256": source_sha256,
            "files_audited": 1,
            "forbidden_constructs_found": 0,
            "allowed_axioms": used_axioms,
            "per_file_interfaces": {"Submission.lean": f"sha256:{olean_sha256}"},
            "header_snapshot_hit": used_snapshot,
            "header_snapshot_header": matched_snapshot[0].strip() if used_snapshot and matched_snapshot else None,
            "verified_at_utc": now_iso,
        }
        signed_receipt = sign_gigalean_receipt(raw_receipt, seed_hex)
        pubkey = str(signed_receipt.get("ed25519_pubkey") or "")
        _cache_pubkey(state_dir, pubkey)

        sig_ok, sig_err = verify_gigalean_receipt_signature(signed_receipt, expected_pubkey=pubkey)
        receipt_bytes = json.dumps(signed_receipt, sort_keys=True).encode("utf-8")
        receipt_sha256 = hashlib.sha256(receipt_bytes).hexdigest()
        if not sig_ok:
            return (
                {
                    "status": "t0_rejected",
                    "verified": False,
                    "stage": "verify_receipt",
                    "toolchain": tc_norm,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "header_snapshot_hit": used_snapshot,
                    "mathlib_pool_used": pool_dir is not None,
                    "reasons": [sig_err or "receipt signature verification failed"],
                    "checked_at_utc": now_iso,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
                signed_receipt,
            )

        elaborated_decls = _extract_submission_elaborated_decls(
            olean_path=olean_path,
            toolchain=tc_norm,
            search_paths=[Path(p) for p in lean_paths],
        )

        t0_result: dict[str, Any] = {
            "status": "t0_kernel_verified",
            "verified": True,
            "toolchain": tc_norm,
            "turbo_lean_version": tl_ver,
            "sandbox_backend": sandbox_backend,
            "kernel_engine": "lean4-kernel-bwrap",
            "ed25519_pubkey": pubkey,
            "receipt_blake3": str(signed_receipt.get("receipt_blake3") or ""),
            "receipt_sha256": receipt_sha256,
            "receipt_verified": True,
            "allowed_axioms": used_axioms,
            "header_snapshot_hit": used_snapshot,
            "header_snapshot_header": matched_snapshot[0].strip() if used_snapshot and matched_snapshot else None,
            "mathlib_pool_used": pool_dir is not None,
            "mathlib_rev": mathlib_rev,
            "reasons": [],
            "verified_at_utc": now_iso,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
        if elaborated_decls:
            t0_result["elaborated_decls"] = elaborated_decls
        return t0_result, signed_receipt


def _extract_submission_elaborated_decls(
    *,
    olean_path: Path,
    toolchain: str,
    search_paths: list[Path],
) -> list[dict[str, Any]]:
    """Best-effort extraction of kernel-elaborated declaration types from a verified Submission.olean."""
    if not olean_path.is_file():
        return []
    try:
        from .compiled_types import extract_olean_records, upsert_compiled_records

        raw_decls = extract_olean_records(
            ["Submission"],
            repo="gigalean/t0-submissions",
            toolchain=toolchain,
            search_paths=search_paths,
            timeout_sec=20.0,
        )
        compiled_db_env = (os.environ.get("GIGALEAN_COMPILED_TYPES_DB") or "").strip()
        if compiled_db_env and raw_decls:
            upsert_compiled_records(Path(compiled_db_env), raw_decls)
        return [
            {
                "name": d.get("name"),
                "kind": d.get("kind"),
                "elaborated_type": d.get("elaborated_type"),
                "conclusion": d.get("conclusion"),
                "const_deps": d.get("const_deps") or [],
                "sorry_free": bool(d.get("sorry_free", True)),
            }
            for d in raw_decls[:64]
        ]
    except Exception:
        return []


def verify_lean_snippet_t0(
    lean_code: str,
    *,
    state_dir: Path,
    require_sandbox: bool = False,
    max_memory_mb: int = 2048,
    timeout_s: float = 90.0,
    toolchain: str = DEFAULT_LEAN_TOOLCHAIN,
    pools_dir: Path | None = None,
    t0_db_path: Path | None = None,
    use_header_snapshots: bool = True,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Run full T0 kernel verification on a standalone Lean snippet.

    Supports both:
      - Plain snippets via `turbo-lean ci-verify`, and
      - `import Mathlib*` / pre-warmed header snapshot snippets (`import Mathlib`,
        `import Mathlib.Tactic`, `import Std`, `import Lean`) via offline `bwrap` +
        direct `lean --incr-load=<snap>` + `trustLevel := 0` kernel audit + RFC 8032 Ed25519 receipt.

    Returns ``(t0_verification_record, receipt_dict_or_none)``.
    """
    from .header_snapshots import (
        header_snapshots_enabled,
        list_ready_header_snapshots,
        match_snapshot_for_source,
        snippet_imports_mathlib,
        stdlib_snapshots_dir,
        supports_header_snapshots,
    )
    from .t0_pools import find_ready_pool_for_toolchain, list_pool_header_snapshots

    t0 = time.perf_counter()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tc_norm = normalize_toolchain_id(toolchain)
    binary = find_turbo_lean_binary()
    tl_ver = _turbo_lean_version(binary) if binary else ""
    bwrap_ok = _has_bwrap()

    if require_sandbox and not bwrap_ok:
        return (
            {
                "status": "t0_rejected",
                "verified": False,
                "toolchain": tc_norm,
                "turbo_lean_version": tl_ver,
                "sandbox_backend": "missing_bwrap",
                "reasons": ["bwrap sandbox required for untrusted T0 verification"],
                "checked_at_utc": now_iso,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            },
            None,
        )

    imports_mathlib = snippet_imports_mathlib(lean_code)
    snaps_active = bool(use_header_snapshots and header_snapshots_enabled() and supports_header_snapshots(tc_norm))

    if imports_mathlib:
        eff_pools, eff_db = _resolve_verifier_pools_and_db(pools_dir=pools_dir, t0_db_path=t0_db_path)
        pool_match = (
            find_ready_pool_for_toolchain(
                eff_db or (eff_pools.parent / "gigalean_t0_receipts.db"),
                eff_pools,
                lean_toolchain=tc_norm,
            )
            if eff_pools is not None
            else None
        )
        if pool_match is None:
            return (
                {
                    "status": "t0_rejected",
                    "verified": False,
                    "stage": "mathlib_pool",
                    "toolchain": tc_norm,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": "bwrap" if bwrap_ok else "trusted_host",
                    "header_snapshot_hit": False,
                    "mathlib_pool_used": False,
                    "reasons": [
                        f"Snippet imports Mathlib, but no pre-warmed Mathlib pool for '{tc_norm}' is available on this verifier host."
                    ],
                    "checked_at_utc": now_iso,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
                None,
            )
        pool_dir, mrev = pool_match
        pool_snaps = (
            list_pool_header_snapshots(pool_dir, lean_toolchain=tc_norm, mathlib_rev=mrev or None)
            if snaps_active
            else {}
        )
        matched_snap = match_snapshot_for_source(lean_code, pool_snaps)
        return _verify_snippet_direct_kernel(
            lean_code,
            state_dir=state_dir,
            toolchain=tc_norm,
            require_sandbox=require_sandbox,
            max_memory_mb=max_memory_mb,
            timeout_s=timeout_s,
            bwrap_ok=bwrap_ok,
            binary=binary,
            tl_ver=tl_ver,
            pool_dir=pool_dir,
            mathlib_rev=mrev or None,
            matched_snapshot=matched_snap,
            t0=t0,
            now_iso=now_iso,
        )

    if snaps_active:
        stdlib_snaps = list_ready_header_snapshots(
            stdlib_snapshots_dir(state_dir, tc_norm),
            lean_toolchain=tc_norm,
            mathlib_rev=None,
        )
        matched_stdlib = match_snapshot_for_source(lean_code, stdlib_snaps)
        if matched_stdlib is not None:
            return _verify_snippet_direct_kernel(
                lean_code,
                state_dir=state_dir,
                toolchain=tc_norm,
                require_sandbox=require_sandbox,
                max_memory_mb=max_memory_mb,
                timeout_s=timeout_s,
                bwrap_ok=bwrap_ok,
                binary=binary,
                tl_ver=tl_ver,
                pool_dir=None,
                mathlib_rev=None,
                matched_snapshot=matched_stdlib,
                t0=t0,
                now_iso=now_iso,
            )

    if not binary:
        return (
            {
                "status": "unavailable",
                "verified": False,
                "toolchain": tc_norm,
                "turbo_lean_version": "",
                "sandbox_backend": "unavailable",
                "header_snapshot_hit": False,
                "mathlib_pool_used": False,
                "reasons": ["turbo-lean binary not installed"],
                "checked_at_utc": now_iso,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            },
            None,
        )

    mode = "untrusted" if bwrap_ok else "trusted"
    sandbox_backend = "bwrap" if bwrap_ok else "trusted_host"
    seed_hex, cached_pub = ensure_signing_key(state_dir)
    env = _build_env()

    with tempfile.TemporaryDirectory(prefix="gigalean_t0_") as td:
        proj = Path(td) / "proj"
        src = _materialize_project(proj, lean_code, toolchain=toolchain)
        receipt_path = Path(td) / "receipt.json"

        # Stage 1: fast anti-narrowing / anti-vacuity specification audit (~1-15 ms)
        spec_proc = subprocess.run(
            [binary, "--no-telemetry", "audit-spec", "--json", "--require-nonempty", "--project-dir", str(proj), str(src)],
            cwd=str(proj),
            env=env,
            capture_output=True,
            text=True,
            timeout=15.0,
        )
        spec_raw = _parse_json(spec_proc.stdout, spec_proc.stderr)
        spec_ok = bool(spec_raw.get("ok", spec_proc.returncode == 0)) if spec_raw else (spec_proc.returncode == 0)
        if not spec_ok:
            reason = str(spec_raw.get("error") or spec_proc.stderr.strip() or "audit-spec flagged vacuous/trivial/empty spec")[:400]
            return (
                {
                    "status": "t0_rejected",
                    "verified": False,
                    "stage": "audit_spec",
                    "toolchain": toolchain,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "reasons": [reason],
                    "audit_spec": spec_raw,
                    "checked_at_utc": now_iso,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
                None,
            )

        # Stage 2: sandboxed kernel replay + axiom/FFI hygiene + signed Ed25519/BLAKE3 receipt
        ci_env = dict(env)
        ci_env["TURBO_LEAN_RECEIPT_SIGNING_KEY"] = seed_hex
        try:
            ci_proc = subprocess.run(
                [
                    binary,
                    "--no-telemetry",
                    "ci-verify",
                    "--json",
                    "--mode",
                    mode,
                    "--project-dir",
                    str(proj),
                    "--max-memory-mb",
                    str(max_memory_mb),
                    "--receipt",
                    str(receipt_path),
                ],
                cwd=str(proj),
                env=ci_env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return (
                {
                    "status": "t0_rejected",
                    "verified": False,
                    "stage": "ci_verify",
                    "toolchain": toolchain,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "reasons": [f"kernel verification timed out after {int(timeout_s)}s"],
                    "checked_at_utc": now_iso,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
                None,
            )

        ci_raw = _parse_json(ci_proc.stdout, ci_proc.stderr)
        ci_ok = bool(ci_raw.get("ok", ci_proc.returncode == 0)) if ci_raw else (ci_proc.returncode == 0)
        if not ci_ok or not receipt_path.is_file():
            err_detail = str(ci_raw.get("error") or ci_proc.stderr.strip() or ci_proc.stdout.strip() or "ci-verify failed")[:600]
            return (
                {
                    "status": "t0_rejected",
                    "verified": False,
                    "stage": "ci_verify",
                    "toolchain": toolchain,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "reasons": [err_detail],
                    "checked_at_utc": now_iso,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
                None,
            )

        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        pubkey = str(receipt.get("ed25519_pubkey") or cached_pub or "")
        _cache_pubkey(state_dir, pubkey)

        # Stage 3: offline cryptographic signature verification
        vr_cmd = [binary, "--no-telemetry", "verify-receipt", "--json", "--require-signature", str(receipt_path)]
        if pubkey:
            vr_cmd.extend(["--verify-pubkey", pubkey])
        vr_proc = subprocess.run(vr_cmd, env=env, capture_output=True, text=True, timeout=15.0)
        receipt_verified = vr_proc.returncode == 0
        receipt_bytes = json.dumps(receipt, sort_keys=True).encode("utf-8")
        receipt_sha256 = hashlib.sha256(receipt_bytes).hexdigest()

        if not receipt_verified:
            return (
                {
                    "status": "t0_rejected",
                    "verified": False,
                    "stage": "verify_receipt",
                    "toolchain": toolchain,
                    "turbo_lean_version": tl_ver,
                    "sandbox_backend": sandbox_backend,
                    "reasons": [(vr_proc.stderr or vr_proc.stdout or "receipt signature verification failed")[:400]],
                    "checked_at_utc": now_iso,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
                receipt,
            )

        # Optional: extract kernel-elaborated declaration types from compiled Submission.olean
        olean_lib = proj / ".lake" / "build" / "lib" / "lean"
        if not olean_lib.is_dir():
            olean_lib = proj / ".lake" / "build" / "lib"
        elaborated_decls = _extract_submission_elaborated_decls(
            olean_path=olean_lib / "Submission.olean",
            toolchain=str(receipt.get("lean_toolchain") or toolchain),
            search_paths=[olean_lib],
        )

        t0_result: dict[str, Any] = {
            "status": "t0_kernel_verified",
            "verified": True,
            "toolchain": str(receipt.get("lean_toolchain") or toolchain),
            "turbo_lean_version": tl_ver,
            "sandbox_backend": sandbox_backend,
            "kernel_engine": str(receipt.get("kernel_engine") or "standard"),
            "ed25519_pubkey": pubkey,
            "receipt_blake3": str(receipt.get("receipt_blake3") or ""),
            "receipt_sha256": receipt_sha256,
            "receipt_verified": True,
            "allowed_axioms": ["propext", "Classical.choice", "Quot.sound"],
            "header_snapshot_hit": False,
            "mathlib_pool_used": False,
            "reasons": [],
            "verified_at_utc": now_iso,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
        if elaborated_decls:
            t0_result["elaborated_decls"] = elaborated_decls
        return t0_result, receipt


def enqueue_t0_verification(sub_id: str, state_dir: Path) -> Path:
    """Atomically enqueue a submission ID for asynchronous host T0 verification."""
    qdir = state_dir / "queue"
    qdir.mkdir(parents=True, exist_ok=True)
    target = qdir / f"{sub_id}.json"
    _atomic_write_json(
        target,
        {
            "submission_id": sub_id,
            "queued_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )
    return target


def verify_submission_by_id(
    sub_id: str,
    submissions_dir: Path,
    state_dir: Path,
    *,
    require_sandbox: bool = False,
    max_memory_mb: int = 2048,
    timeout_s: float = 90.0,
    pools_dir: Path | None = None,
    t0_db_path: Path | None = None,
    use_header_snapshots: bool = True,
) -> dict[str, Any] | None:
    """Verify ``sub-<id>.json`` on disk and atomically persist T0 status + signed receipt."""
    meta_path = submissions_dir / f"{sub_id}.json"
    if not meta_path.is_file():
        return None
    record = json.loads(meta_path.read_text(encoding="utf-8"))
    if record.get("kind") != "proof_snippet" or record.get("proof_assistant", "lean4") != "lean4":
        return record
    lean_code = str(record.get("lean_code") or "").strip()
    if not lean_code:
        return record

    requested_toolchain = normalize_toolchain_id(str(record.get("lean_toolchain") or DEFAULT_LEAN_TOOLCHAIN))
    installed = discover_installed_toolchains()
    # Respect the submission's pinned toolchain: if installed locally, verify with that exact
    # toolchain; if absent on this host, fail closed cleanly instead of silently verifying on a
    # different Lean version (e.g. v4.37.1 when v4.36.0 was requested).
    if installed and requested_toolchain not in installed:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        t0_info: dict[str, Any] = {
            "status": "toolchain_unsupported",
            "verified": False,
            "stage": "toolchain_check",
            "requested_toolchain": requested_toolchain,
            "toolchain": DEFAULT_LEAN_TOOLCHAIN,
            "toolchain_mismatch": True,
            "supported_toolchains": installed,
            "reasons": [
                f"Requested toolchain '{requested_toolchain}' is not installed on this hosted verifier "
                f"(installed: {', '.join(installed)}). Recheck locally against your pinned lean-toolchain."
            ],
            "authority_note": VERIFIER_AUTHORITY_NOTE,
            "checked_at_utc": now_iso,
            "elapsed_ms": 0.0,
        }
        receipt = None
    else:
        t0_info, receipt = verify_lean_snippet_t0(
            lean_code,
            state_dir=state_dir,
            require_sandbox=require_sandbox,
            max_memory_mb=max_memory_mb,
            timeout_s=timeout_s,
            toolchain=requested_toolchain,
            pools_dir=pools_dir,
            t0_db_path=t0_db_path,
            use_header_snapshots=use_header_snapshots,
        )
        t0_info["requested_toolchain"] = requested_toolchain
        verified_tc = normalize_toolchain_id(str(t0_info.get("toolchain") or requested_toolchain))
        t0_info["toolchain"] = verified_tc
        t0_info["toolchain_mismatch"] = verified_tc.lower() != requested_toolchain.lower()
        t0_info["authority_note"] = VERIFIER_AUTHORITY_NOTE

    # Attach deterministic statement-alignment check (non-blocking metadata alongside T0 verdict).
    try:
        from .spec_alignment import audit_statement_alignment

        align = audit_statement_alignment(
            lean_code,
            informal_statement=str(record.get("title") or ""),
            run_turbo_lean=False,
        )
        t0_info["spec_alignment"] = {
            "alignment_status": align.get("alignment_status"),
            "severity_counts": align.get("severity_counts"),
            "findings": align.get("findings"),
            "verification_scope": align.get("verification_scope"),
        }
    except Exception:
        pass

    if receipt is not None:
        receipt_path = submissions_dir / f"{sub_id}.receipt.json"
        _atomic_write_json(receipt_path, receipt)
        t0_info["receipt_file"] = receipt_path.name

    record["t0_verification"] = t0_info
    if t0_info.get("verified"):
        record["verification_tier"] = "t0_kernel_verified"
        record["status"] = "t0_verified"
        # Optional opt-in write-back into corpus `gigalean_t0_receipts.db` when the submission
        # carries an explicit cone_sha256 or pinned (repo, path) matching an indexed cone.
        wb_cone = str(record.get("cone_sha256") or "").strip()
        wb_repo = str(record.get("repo") or "").strip()
        wb_path = str(record.get("path") or "").strip()
        if receipt is not None and (wb_cone or (wb_repo and wb_path)) and record.get("writeback_t0", True):
            try:
                from .t0_corpus import resolve_t0_receipts_db_path
                from .t0_replay import writeback_t0_receipt_for_vbm
                from .t3_audit import resolve_t3_db_path

                t3_p = resolve_t3_db_path()
                t0_p = resolve_t0_receipts_db_path(t3_db_path=t3_p)
                wb_res = writeback_t0_receipt_for_vbm(
                    t0_db_path=t0_p,
                    t3_db_path=t3_p,
                    cone_sha256=wb_cone or None,
                    repo=wb_repo,
                    path=wb_path,
                    head_sha=str(record.get("head_sha") or ""),
                    lean_toolchain=str(t0_info.get("toolchain") or requested_toolchain),
                    t0_receipt=receipt,
                    lane="submission_writeback",
                )
                t0_info["corpus_writeback"] = wb_res
            except Exception:
                pass
    elif t0_info.get("status") == "t0_rejected":
        record["verification_tier"] = "t0_rejected"
        record["status"] = "t0_rejected"
    elif t0_info.get("status") == "toolchain_unsupported":
        record["verification_tier"] = "toolchain_unsupported"
        record["status"] = "toolchain_unsupported"
    _atomic_write_json(meta_path, record)
    return record


def read_verifier_status(state_dir: Path, *, pools_dir: Path | None = None) -> dict[str, Any]:
    """Read live host verifier heartbeat status (used by ``GET /api/v1/verifier/status``)."""
    installed_toolchains = discover_installed_toolchains()
    snap_summary = summarize_verifier_header_snapshots(state_dir, pools_dir=pools_dir)
    status_path = state_dir / "status.json"
    if status_path.is_file():
        try:
            data = json.loads(status_path.read_text(encoding="utf-8"))
            updated_ts = float(data.get("updated_at_epoch", 0.0) or 0.0)
            age_s = max(0.0, time.time() - updated_ts)
            data["heartbeat_age_s"] = round(age_s, 1)
            data["online"] = age_s < 120.0
            data.setdefault("supported_toolchains", installed_toolchains or [DEFAULT_LEAN_TOOLCHAIN])
            data.setdefault("authority_note", VERIFIER_AUTHORITY_NOTE)
            data.setdefault("header_snapshots", snap_summary)
            return data
        except Exception:
            pass
    binary = find_turbo_lean_binary()
    pub_path = state_dir / "pubkey.hex"
    pubkey = pub_path.read_text(encoding="utf-8").strip() if pub_path.is_file() else ""
    return {
        "online": False,
        "mode": "local_check",
        "turbo_lean_installed": bool(binary),
        "turbo_lean_version": _turbo_lean_version(binary) if binary else "",
        "lean_toolchain": DEFAULT_LEAN_TOOLCHAIN,
        "supported_toolchains": installed_toolchains or [DEFAULT_LEAN_TOOLCHAIN],
        "authority_note": VERIFIER_AUTHORITY_NOTE,
        "bwrap_sandbox": _has_bwrap(),
        "ed25519_pubkey": pubkey,
        "header_snapshots": snap_summary,
        "queue_depth": len(list((state_dir / "queue").glob("sub-*.json"))) if (state_dir / "queue").is_dir() else 0,
    }


def _bootstrap_pubkey(state_dir: Path, *, require_sandbox: bool) -> str:
    _, pub = ensure_signing_key(state_dir)
    if pub:
        return pub
    t0_info, _ = verify_lean_snippet_t0(
        "theorem gigalean_verifier_selftest (a b : Nat) : a + b = b + a := Nat.add_comm a b\n",
        state_dir=state_dir,
        require_sandbox=require_sandbox,
        timeout_s=60.0,
    )
    return str(t0_info.get("ed25519_pubkey") or "")


def run_daemon(
    submissions_dir: Path,
    state_dir: Path,
    *,
    require_sandbox: bool = True,
    poll_interval_s: float = 1.5,
    max_memory_mb: int = 2048,
    timeout_s: float = 90.0,
    pools_dir: Path | None = None,
    use_header_snapshots: bool = True,
    warm_snapshots_on_start: bool = True,
) -> None:
    """Long-running host verification daemon (for ``gigalean-t0-verifier.service``)."""
    try:
        os.nice(10)
    except OSError:
        pass

    submissions_dir.mkdir(parents=True, exist_ok=True)
    qdir = state_dir / "queue"
    qdir.mkdir(parents=True, exist_ok=True)

    binary = find_turbo_lean_binary()
    tl_ver = _turbo_lean_version(binary) if binary else ""
    bwrap_ok = _has_bwrap()
    pubkey = _bootstrap_pubkey(state_dir, require_sandbox=require_sandbox)

    if use_header_snapshots and warm_snapshots_on_start:
        try:
            warm_res = warm_verifier_header_snapshots(
                state_dir,
                pools_dir=pools_dir,
                timeout_s=max(120.0, timeout_s),
            )
            print(
                f"[gigalean-t0-verifier] warmed header snapshots: "
                f"stdlib={sum(r.get('ready_count', 0) for r in warm_res.get('stdlib', []))} "
                f"mathlib={sum(r.get('ready_count', 0) for r in warm_res.get('mathlib_pools', []))} "
                f"({warm_res.get('elapsed_sec', 0.0)}s)",
                flush=True,
            )
        except Exception as exc:
            print(f"[gigalean-t0-verifier] WARN header snapshot warm failed: {exc}", file=sys.stderr, flush=True)

    stop = False

    def _handle_sig(_signum: int, _frame: Any) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    verified_count = 0
    rejected_count = 0
    last_heartbeat = 0.0

    def _write_heartbeat() -> None:
        nonlocal last_heartbeat
        now = time.time()
        _atomic_write_json(
            state_dir / "status.json",
            {
                "online": True,
                "mode": "host_daemon",
                "lean_toolchain": DEFAULT_LEAN_TOOLCHAIN,
                "supported_toolchains": discover_installed_toolchains() or [DEFAULT_LEAN_TOOLCHAIN],
                "authority_note": VERIFIER_AUTHORITY_NOTE,
                "turbo_lean_version": tl_ver,
                "bwrap_sandbox": bwrap_ok,
                "require_sandbox": require_sandbox,
                "ed25519_pubkey": pubkey,
                "header_snapshots": summarize_verifier_header_snapshots(state_dir, pools_dir=pools_dir),
                "verified_count": verified_count,
                "rejected_count": rejected_count,
                "queue_depth": len(list(qdir.glob("sub-*.json"))),
                "pid": os.getpid(),
                "updated_at_epoch": now,
                "updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        )
        last_heartbeat = now

    _write_heartbeat()
    print(
        f"[gigalean-t0-verifier] started: toolchain={DEFAULT_LEAN_TOOLCHAIN} "
        f"turbo_lean={tl_ver!r} bwrap={bwrap_ok} pubkey={pubkey[:16]}...",
        flush=True,
    )

    while not stop:
        # Collect queued items from queue dir OR crash-recovered queued metadata files
        work_ids: list[str] = []
        for qfile in sorted(qdir.glob("sub-*.json"), key=lambda p: p.stat().st_mtime):
            work_ids.append(qfile.stem)

        if not work_ids:
            for meta in sorted(submissions_dir.glob("sub-*.json"), key=lambda p: p.stat().st_mtime):
                try:
                    doc = json.loads(meta.read_text(encoding="utf-8"))
                    if (
                        doc.get("kind") == "proof_snippet"
                        and doc.get("proof_assistant", "lean4") == "lean4"
                        and (doc.get("t0_verification") or {}).get("status") == "queued"
                    ):
                        work_ids.append(str(doc.get("submission_id") or meta.stem))
                        break
                except Exception:
                    continue

        if work_ids:
            for sid in work_ids:
                if stop:
                    break
                qfile = qdir / f"{sid}.json"
                try:
                    res = verify_submission_by_id(
                        sid,
                        submissions_dir,
                        state_dir,
                        require_sandbox=require_sandbox,
                        max_memory_mb=max_memory_mb,
                        timeout_s=timeout_s,
                        pools_dir=pools_dir,
                        use_header_snapshots=use_header_snapshots,
                    )
                    if res is not None:
                        t0v = res.get("t0_verification") or {}
                        if t0v.get("verified"):
                            verified_count += 1
                            if not pubkey and t0v.get("ed25519_pubkey"):
                                pubkey = str(t0v["ed25519_pubkey"])
                        elif t0v.get("status") == "t0_rejected":
                            rejected_count += 1
                        print(
                            f"[gigalean-t0-verifier] {sid}: status={t0v.get('status')} "
                            f"snap_hit={bool(t0v.get('header_snapshot_hit'))} "
                            f"mathlib={bool(t0v.get('mathlib_pool_used'))} "
                            f"elapsed_ms={t0v.get('elapsed_ms')}",
                            flush=True,
                        )
                except Exception as exc:
                    print(f"[gigalean-t0-verifier] error verifying {sid}: {exc}", file=sys.stderr, flush=True)
                finally:
                    try:
                        if qfile.exists():
                            qfile.unlink()
                    except OSError:
                        pass
                _write_heartbeat()
        else:
            if time.time() - last_heartbeat >= 15.0:
                _write_heartbeat()
            time.sleep(poll_interval_s)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GigaLean T0 turbo-lean + bwrap proof verifier")
    parser.add_argument("--daemon", action="store_true", help="Run persistent host verification loop")
    parser.add_argument("--submissions-dir", default="/mnt/gigalean-data/submissions/pending")
    parser.add_argument("--state-dir", default="/mnt/gigalean-data/t0-verifier")
    parser.add_argument("--pools-dir", default="", help="Optional Mathlib base pools directory for Mathlib snippet verification")
    parser.add_argument("--require-sandbox", action="store_true", help="Require Linux bwrap sandbox (fail closed)")
    parser.add_argument("--max-memory-mb", type=int, default=2048)
    parser.add_argument("--timeout-s", type=float, default=90.0)
    parser.add_argument("--verify-id", default="", help="Verify a single submission ID and exit")
    parser.add_argument("--warm-header-snapshots", action="store_true", help="Pre-warm stdlib and Mathlib header snapshots and exit")
    parser.add_argument("--no-header-snapshots", action="store_true", help="Disable Lean 4.35+ shared header snapshots")
    args = parser.parse_args(argv)

    sub_dir = Path(args.submissions_dir).resolve()
    st_dir = Path(args.state_dir).resolve()
    p_dir = Path(args.pools_dir).resolve() if args.pools_dir else None

    if args.warm_header_snapshots:
        res = warm_verifier_header_snapshots(st_dir, pools_dir=p_dir, timeout_s=max(120.0, args.timeout_s))
        print(json.dumps(res, indent=2))
        return 0

    if args.verify_id:
        res = verify_submission_by_id(
            args.verify_id,
            sub_dir,
            st_dir,
            require_sandbox=args.require_sandbox,
            max_memory_mb=args.max_memory_mb,
            timeout_s=args.timeout_s,
            pools_dir=p_dir,
            use_header_snapshots=not args.no_header_snapshots,
        )
        print(json.dumps(res or {"error": "not_found"}, indent=2))
        return 0 if res else 1

    if args.daemon:
        run_daemon(
            sub_dir,
            st_dir,
            require_sandbox=args.require_sandbox,
            max_memory_mb=args.max_memory_mb,
            timeout_s=args.timeout_s,
            pools_dir=p_dir,
            use_header_snapshots=not args.no_header_snapshots,
        )
        return 0

    print(json.dumps(read_verifier_status(st_dir, pools_dir=p_dir), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
