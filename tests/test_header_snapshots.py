"""Tests for Lean 4.35+ shared Mathlib/stdlib header snapshots (`--incr-header-save` / `--incr-load`).

Covers:
  - Exact byte-0 header matching & false-miss rejection (Python + pure-POSIX `/bin/sh` wrapper).
  - Content-addressed invalidation (toolchain, githash, mathlib_rev, corrupt/truncated `.snap`).
  - Linux `bwrap` read-only overlay bind-mount ordering & pool seed exclusion.
  - Live Lean 4.37+ end-to-end interactive verifier (`t0_verifier.py`) with stdlib & synthetic
    Mathlib pools, Ed25519 receipts, fail-safe cold fallback, and soundness rejection (`sorry`,
    custom `axiom`, `unsafe`, type error, empty file).
  - Live Lean 4.37+ Lane 2 `verify_lake_project_t0` with selective `--incr-load` wrapper hits,
    clean leading-comment skips, and `trustLevel := 0` soundness rejection.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.ed25519 import GIGALEAN_SIGNATURE_ALG, verify_gigalean_receipt_signature
from gigalean.header_snapshots import (
    BWRAP_OVERLAY_MOUNT_PATH,
    BWRAP_STATS_MOUNT_DIR,
    HEADER_SNAPSHOT_SCHEMA_VERSION,
    POOL_SNAPSHOTS_DIRNAME,
    extract_exact_byte0_header,
    header_snapshots_enabled,
    list_ready_header_snapshots,
    make_snapshot_key,
    match_snapshot_for_source,
    normalize_snapshot_header,
    read_snapshot_wrapper_stats,
    resolve_toolchain_dir,
    snippet_imports_mathlib,
    stdlib_snapshots_dir,
    supports_header_snapshots,
    toolchain_version_supports_snapshots,
    warm_pool_header_snapshots,
    warm_stdlib_header_snapshots,
    write_snapshot_lean_wrapper,
)
from gigalean.t0_corpus import (
    _build_offline_bwrap_argv,
    init_t0_receipts_db,
    make_pool_key,
    query_cone_receipt,
    upsert_base_pool,
    verify_lake_project_t0,
)
from gigalean.t0_pools import pool_dir_for_key, seed_workspace_from_pool
from gigalean.t0_verifier import (
    discover_installed_toolchains,
    read_verifier_status,
    verify_lean_snippet_t0,
)
from gigalean.t3_audit import audit_repo_directory


def _write(base: Path, rel: str, content: str) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def _pick_snapshot_capable_toolchain() -> str | None:
    for tc in reversed(discover_installed_toolchains()):
        if supports_header_snapshots(tc):
            return tc
    return None


def test_extract_exact_byte0_header_rules() -> None:
    # Guaranteed hits
    assert extract_exact_byte0_header("import Mathlib\ntheorem a : True := trivial\n") == "import Mathlib\n"
    assert extract_exact_byte0_header("import Mathlib\n") == "import Mathlib\n"
    assert extract_exact_byte0_header("import Mathlib   \r\n\r\ntheorem a : True := trivial\r\n") == "import Mathlib\n"
    assert (
        extract_exact_byte0_header("import Mathlib\nimport Mathlib.Tactic\n\nset_option autoImplicit false\n")
        == "import Mathlib\nimport Mathlib.Tactic\n"
    )
    assert extract_exact_byte0_header("import Mathlib\n\n/-! # Module Doc -/\ntheorem a : True := trivial\n") == "import Mathlib\n"
    assert extract_exact_byte0_header("import Mathlib\n-- trailing comment\n/-- decl doc -/\ntheorem a : True := trivial\n") == "import Mathlib\n"

    # Guaranteed skips (prevent Lean --incr-load false-miss penalty)
    assert extract_exact_byte0_header("") is None
    assert extract_exact_byte0_header("\nimport Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header(" import Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("\ufeffimport Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("-- copyright\nimport Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("/- copyright -/\nimport Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("import  Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("import Mathlib -- inline\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("import all Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("public import Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("meta import Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("module\nimport Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("prelude\nimport Mathlib\ntheorem a : True := trivial\n") is None
    assert extract_exact_byte0_header("import Mathlib\n-- extra\nimport Init.Data.Nat.Basic\n") is None
    assert extract_exact_byte0_header("import Mathlib\n\nimport Mathlib.Tactic\n") is None
    assert extract_exact_byte0_header("import Mathlib\n/- block comment -/\ntheorem a : True := trivial\n") is None


def test_normalize_header_and_mathlib_detection() -> None:
    assert normalize_snapshot_header("Mathlib") == "import Mathlib\n"
    assert normalize_snapshot_header("import Mathlib.Tactic  ") == "import Mathlib.Tactic\n"
    with pytest.raises(ValueError):
        normalize_snapshot_header("import all Mathlib")
    with pytest.raises(ValueError):
        normalize_snapshot_header("import Mathlib; rm -rf /")

    assert snippet_imports_mathlib("import Mathlib\ntheorem a : True := trivial\n") is True
    assert snippet_imports_mathlib("-- hi\nimport Mathlib.Data.Nat.Prime.Basic\n") is True
    assert snippet_imports_mathlib("public import Mathlib.Tactic\n") is True
    assert snippet_imports_mathlib("import Lean\n-- import Mathlib\ntheorem a : True := trivial\n") is False
    assert snippet_imports_mathlib("theorem Mathlib_helper : True := trivial\n") is False

    assert toolchain_version_supports_snapshots("leanprover/lean4:v4.35.0") is True
    assert toolchain_version_supports_snapshots("leanprover/lean4:v4.37.1") is True
    assert toolchain_version_supports_snapshots("leanprover/lean4:v4.34.0") is False
    assert toolchain_version_supports_snapshots("leanprover/lean4:v4.24.0") is False


def test_snapshot_key_invalidation_and_corrupt_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tc = "leanprover/lean4:v4.37.1"
    rev = "a1b2c3d4e5f60000000000000000000000000000"
    k1 = make_snapshot_key(lean_toolchain=tc, mathlib_rev=rev, header="import Mathlib\n", lean_githash="deadbeef")
    k2 = make_snapshot_key(lean_toolchain="leanprover/lean4:v4.36.0", mathlib_rev=rev, header="import Mathlib\n", lean_githash="deadbeef")
    k3 = make_snapshot_key(lean_toolchain=tc, mathlib_rev="b" * 40, header="import Mathlib\n", lean_githash="deadbeef")
    k4 = make_snapshot_key(lean_toolchain=tc, mathlib_rev=rev, header="import Mathlib\n", lean_githash="cafebabe")
    assert len({k1, k2, k3, k4}) == 4

    sdir = tmp_path / "snaps"
    sdir.mkdir()
    snap_bytes = b"SNAP_PAYLOAD_BYTES"
    snap_p = sdir / f"{k1}.snap"
    snap_p.write_bytes(snap_bytes)
    meta_p = sdir / f"{k1}.meta.json"
    meta_doc = {
        "schema_version": HEADER_SNAPSHOT_SCHEMA_VERSION,
        "snapshot_key": k1,
        "lean_toolchain": tc,
        "lean_githash": "",
        "mathlib_rev": rev,
        "header": "import Mathlib\n",
        "size_bytes": len(snap_bytes),
    }
    meta_p.write_text(json.dumps(meta_doc), encoding="utf-8")

    # Exact rev + 12-char prefix match both succeed
    found = list_ready_header_snapshots(sdir, lean_toolchain=tc, mathlib_rev=rev)
    assert found == {"import Mathlib\n": snap_p.resolve()}
    found_prefix = list_ready_header_snapshots(sdir, lean_toolchain=tc, mathlib_rev=rev[:12])
    assert found_prefix == {"import Mathlib\n": snap_p.resolve()}

    # Wrong toolchain or wrong mathlib_rev rejected
    assert list_ready_header_snapshots(sdir, lean_toolchain="leanprover/lean4:v4.36.0", mathlib_rev=rev) == {}
    assert list_ready_header_snapshots(sdir, lean_toolchain=tc, mathlib_rev="f" * 40) == {}

    # Truncated/corrupted .snap rejected via size mismatch
    snap_p.write_bytes(b"SHORT")
    assert list_ready_header_snapshots(sdir, lean_toolchain=tc, mathlib_rev=rev) == {}
    snap_p.write_bytes(snap_bytes)
    assert match_snapshot_for_source("import Mathlib\ntheorem t : True := trivial\n", found) == ("import Mathlib\n", snap_p.resolve())

    # Global kill-switch disables snapshots cleanly
    monkeypatch.setenv("GIGALEAN_DISABLE_HEADER_SNAPSHOTS", "1")
    assert header_snapshots_enabled() is False
    assert list_ready_header_snapshots(sdir, lean_toolchain=tc, mathlib_rev=rev) == {}
    assert match_snapshot_for_source("import Mathlib\ntheorem t : True := trivial\n", found) is None


def test_bwrap_overlay_argv_and_pool_seed_excludes_snapshots(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    ov = tmp_path / "ov"
    st = tmp_path / "stats"
    argv = _build_offline_bwrap_argv(
        bwrap_bin="/usr/bin/bwrap",
        proj_dir=proj,
        scrubbed_env={"LEAN_SYSROOT": BWRAP_OVERLAY_MOUNT_PATH, "PATH": f"{BWRAP_OVERLAY_MOUNT_PATH}/bin:/usr/bin"},
        eff_cmd=[f"{BWRAP_OVERLAY_MOUNT_PATH}/bin/lake", "build", "--offline"],
        overlay_host_dir=ov,
        stats_host_dir=st,
    )
    tmpfs_idx = argv.index("--tmpfs")
    ov_idx = argv.index(BWRAP_OVERLAY_MOUNT_PATH)
    st_idx = argv.index(BWRAP_STATS_MOUNT_DIR)
    die_idx = argv.index("--die-with-parent")
    assert tmpfs_idx < ov_idx < st_idx < die_idx
    assert argv[ov_idx - 2] == "--ro-bind"
    assert argv[ov_idx - 1] == str(ov)
    assert argv[st_idx - 2] == "--bind"
    assert argv[st_idx - 1] == str(st)

    # Pool seeding must never symlink/copy .gigalean-header-snapshots into project/.lake/packages/mathlib
    pool = tmp_path / "pool"
    _write(pool, ".lake/build/lib/lean/Mathlib.olean", "olean")
    _write(pool, f"{POOL_SNAPSHOTS_DIRNAME}/Mathlib__1234.snap", "snap")
    ws_sym = tmp_path / "ws_sym"
    ws_sym.mkdir()
    seed_workspace_from_pool(pool, ws_sym, mode="symlink")
    assert not (ws_sym / ".lake" / "packages" / "mathlib" / POOL_SNAPSHOTS_DIRNAME).exists()

    ws_hl = tmp_path / "ws_hl"
    ws_hl.mkdir()
    seed_workspace_from_pool(pool, ws_hl, mode="hardlink")
    assert not (ws_hl / ".lake" / "packages" / "mathlib" / POOL_SNAPSHOTS_DIRNAME).exists()


def test_posix_wrapper_matching_and_shell_injection_safety(tmp_path: Path) -> None:
    snap = tmp_path / "mathlib.snap"
    snap.write_bytes(b"SNAP")
    Path(f"{snap}.deps").write_text("[]", encoding="utf-8")
    stats_file = tmp_path / "stats"
    fake_real = tmp_path / "real_lean"
    fake_real.write_text('#!/bin/sh\nprintf "SYSROOT=%s|ARGS=%s\\n" "$LEAN_SYSROOT" "$*"\n', encoding="utf-8")
    os.chmod(fake_real, 0o755)

    wrapper = write_snapshot_lean_wrapper(
        tmp_path / "lean_wrapper",
        real_lean_path=str(fake_real),
        real_sysroot="/opt/real-tc",
        header_snapshots={"import Mathlib\n": snap},
        stats_path=str(stats_file),
    )

    def _run_wrap(args: list[str]) -> str:
        r = subprocess.run(
            [str(wrapper), *args],
            env={"PATH": "/usr/bin:/bin", "LEAN_SYSROOT": "/tmp/.gigalean_tc_ov"},
            capture_output=True,
            text=True,
            check=True,
        )
        return r.stdout.strip()

    # Exact matches
    f_hit = _write(tmp_path, "Hit.lean", "import Mathlib\n\n/-! Doc -/\ntheorem a : True := trivial\n")
    out_hit = _run_wrap(["--setup=Hit.setup.json", "-o", "Hit.olean", str(f_hit)])
    assert out_hit.startswith(f"SYSROOT=/opt/real-tc|ARGS=--incr-load={snap.resolve()} ")

    f_crlf = _write(tmp_path, "Crlf.lean", "import Mathlib \r\n/-- decl doc -/\r\ntheorem b : True := trivial\r\n")
    out_crlf = _run_wrap(["-o", "Crlf.olean", str(f_crlf)])
    assert f"--incr-load={snap.resolve()}" in out_crlf

    # Skips (no --incr-load)
    for name, body in [
        ("LeadComment.lean", "-- header\nimport Mathlib\ntheorem a : True := trivial\n"),
        ("LeadBlank.lean", "\nimport Mathlib\ntheorem a : True := trivial\n"),
        ("DoubleSpace.lean", "import  Mathlib\ntheorem a : True := trivial\n"),
        ("ExtraImport.lean", "import Mathlib\n-- more\nimport Init.Data.Nat.Basic\n"),
        ("BlockComment.lean", "import Mathlib\n/- comment -/\ntheorem a : True := trivial\n"),
    ]:
        fp = _write(tmp_path, name, body)
        out_m = _run_wrap(["-o", "out.olean", str(fp)])
        assert "--incr-load=" not in out_m, f"{name} unexpectedly injected --incr-load: {out_m}"
        assert out_m.startswith("SYSROOT=/opt/real-tc|")

    # Non-compile flags must skip (and already-present --incr-load must not be double-injected)
    assert "--incr-load=" not in _run_wrap(["--run", str(f_hit)])
    assert "--incr-load=" not in _run_wrap(["--deps", str(f_hit)])
    assert "--incr-load=" not in _run_wrap(["--version"])
    assert _run_wrap([f"--incr-load={snap}", str(f_hit)]).count("--incr-load=") == 1

    # Shell-injection filename safety
    pwned = tmp_path / "pwned_marker"
    evil_file = _write(tmp_path, f"evil $(touch {pwned}).lean", "import Mathlib\ntheorem a : True := trivial\n")
    _run_wrap(["-o", "e.olean", str(evil_file)])
    assert not pwned.exists()

    st = read_snapshot_wrapper_stats(stats_file)
    assert st["hits"] == 3  # Hit.lean + Crlf.lean + evil_file
    assert st["misses"] == 5  # 5 non-matching compile invocations


def test_live_lean_437_stdlib_snapshot_verifier_and_soundness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tc = _pick_snapshot_capable_toolchain()
    if not tc:
        pytest.skip("No Lean >= v4.35.0 toolchain installed locally")

    # Older Lean 4.24 (if installed) must report unsupported cleanly
    if "leanprover/lean4:v4.24.0" in discover_installed_toolchains():
        assert supports_header_snapshots("leanprover/lean4:v4.24.0") is False

    state_dir = tmp_path / "state"
    warm = warm_stdlib_header_snapshots(state_dir, lean_toolchain=tc, headers=["import Lean"])
    assert warm["supported"] is True
    assert warm["ready_count"] == 1
    snap_path = Path(warm["snapshots"][0]["snapshot_path"])
    assert snap_path.is_file() and snap_path.stat().st_size > 1000
    assert (stat.S_IMODE(snap_path.stat().st_mode) & 0o222) == 0  # read-only 0444

    # Re-warming is instant cache hit
    warm2 = warm_stdlib_header_snapshots(state_dir, lean_toolchain=tc, headers=["import Lean"])
    assert warm2["snapshots"][0]["cached"] is True

    # Status reports warmed snapshot
    st = read_verifier_status(state_dir)
    assert st["header_snapshots"]["total_ready"] >= 1

    # 1. Valid `import Lean` snippet hits shared snapshot & produces valid RFC 8032 Ed25519 receipt
    info, rcpt = verify_lean_snippet_t0(
        "import Lean\ntheorem gl_snap_comm (a b : Nat) : a + b = b + a := Nat.add_comm a b\n",
        state_dir=state_dir,
        require_sandbox=False,
        toolchain=tc,
    )
    assert info["verified"] is True, info
    assert info["status"] == "t0_kernel_verified"
    assert info["header_snapshot_hit"] is True
    assert info["header_snapshot_header"] == "import Lean"
    assert info["receipt_verified"] is True
    assert rcpt is not None
    assert rcpt["signature_alg"] == GIGALEAN_SIGNATURE_ALG
    sig_ok, sig_err = verify_gigalean_receipt_signature(rcpt, expected_pubkey=info["ed25519_pubkey"])
    assert sig_ok is True, sig_err

    # 2. Soundness attacks MUST be rejected even without turbo-lean (proving trustLevel := 0 kernel audit catches all!)
    import gigalean.t0_verifier as verifier_mod

    monkeypatch.setattr(verifier_mod, "find_turbo_lean_binary", lambda: None)
    for label, bad_code in [
        ("type_error", "import Lean\ntheorem bad_type : False := trivial\n"),
        ("sorry", "import Lean\ntheorem bad_sorry : False := by sorry\n"),
        ("custom_axiom", "import Lean\naxiom bogus_ax : False\ntheorem bad_ax : False := bogus_ax\n"),
        ("unsafe_def", "import Lean\nunsafe def bad_u : Nat := 0\n"),
        ("empty_decls", "import Lean\n-- no declarations\n"),
    ]:
        bad_info, _ = verify_lean_snippet_t0(
            bad_code,
            state_dir=state_dir,
            require_sandbox=False,
            toolchain=tc,
        )
        assert bad_info["verified"] is False, f"{label} unexpectedly passed: {bad_info}"
        assert bad_info["status"] == "t0_rejected", f"{label}: {bad_info}"

    # 3. Automatic fail-safe cold fallback if snapshot bytes are corrupted on disk (same size so meta passes)
    os.chmod(snap_path, 0o644)
    orig_size = snap_path.stat().st_size
    snap_path.write_bytes(b"\x00" * orig_size)
    os.chmod(snap_path, 0o444)
    fb_info, fb_rcpt = verify_lean_snippet_t0(
        "import Lean\ntheorem gl_fallback_ok (n : Nat) : n + 0 = n := Nat.add_zero n\n",
        state_dir=state_dir,
        require_sandbox=False,
        toolchain=tc,
    )
    assert fb_info["verified"] is True, fb_info
    assert fb_info["header_snapshot_hit"] is False
    assert fb_rcpt is not None


def test_live_lean_437_synthetic_mathlib_pool_interactive_and_lane2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tc = _pick_snapshot_capable_toolchain()
    if not tc:
        pytest.skip("No Lean >= v4.35.0 toolchain installed locally")
    tc_dir = resolve_toolchain_dir(None, tc)
    assert tc_dir is not None

    pools_dir = tmp_path / "pools"
    t0_db = tmp_path / "t0.db"
    state_dir = tmp_path / "state"
    init_t0_receipts_db(t0_db)

    # 1. Build a real synthetic Mathlib git repo pool with Mathlib.lean and Mathlib/Tactic.lean
    tmp_pool_src = tmp_path / "pool_src"
    _write(tmp_pool_src, "lean-toolchain", f"{tc}\n")
    _write(
        tmp_pool_src,
        "lakefile.toml",
        'name = "mathlib"\ndefaultTargets = ["Mathlib"]\n[[lean_lib]]\nname = "Mathlib"\n',
    )
    _write(tmp_pool_src, "Mathlib/Tactic.lean", "import Lean\ndef mlMagic : Nat := 42\ntheorem ml_magic_eq : mlMagic = 42 := rfl\n")
    _write(tmp_pool_src, "Mathlib.lean", "import Mathlib.Tactic\n")
    _write(tmp_pool_src, "lake-manifest.json", json.dumps({"version": "1.1.0", "packagesDir": ".lake/packages", "packages": []}))
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", "init", "--quiet"], cwd=str(tmp_pool_src), env=git_env, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/leanprover-community/mathlib4"], cwd=str(tmp_pool_src), env=git_env, check=True)
    subprocess.run(["git", "add", "."], cwd=str(tmp_pool_src), env=git_env, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "init"], cwd=str(tmp_pool_src), env=git_env, check=True)
    mrev = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(tmp_pool_src), capture_output=True, text=True, check=True
    ).stdout.strip()
    pk = make_pool_key(tc, mrev)
    pool_dir = pool_dir_for_key(pools_dir, pk)
    pool_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp_pool_src.rename(pool_dir)

    build_pool = subprocess.run(
        [str(tc_dir / "bin" / "lake"), "build"],
        cwd=str(pool_dir),
        env={**os.environ, "LEAN_SYSROOT": str(tc_dir)},
        capture_output=True,
        text=True,
        timeout=120.0,
    )
    assert build_pool.returncode == 0, build_pool.stderr + build_pool.stdout

    upsert_base_pool(
        t0_db,
        {
            "pool_key": pk,
            "lean_toolchain": tc,
            "mathlib_rev": mrev,
            "pool_dir": str(pool_dir),
            "status": "ready",
            "olean_count": 2,
            "size_bytes": 10000,
            "warmed_at_utc": "2026-12-31T00:00:00Z",
            "last_used_at_utc": "2026-12-31T00:00:00Z",
        },
    )

    # Warm shared header snapshots (`import Mathlib`, `import Mathlib.Tactic`) inside the pool
    warm_pool = warm_pool_header_snapshots(pool_dir, lean_toolchain=tc, mathlib_rev=mrev)
    assert warm_pool["supported"] is True
    assert warm_pool["ready_count"] == 2

    # 2. Interactive gigalean-t0-verifier: Mathlib snippet hits snapshot!
    m_info, m_rcpt = verify_lean_snippet_t0(
        "import Mathlib\ntheorem use_ml : mlMagic = 42 := ml_magic_eq\n",
        state_dir=state_dir,
        require_sandbox=False,
        toolchain=tc,
        pools_dir=pools_dir,
        t0_db_path=t0_db,
    )
    assert m_info["verified"] is True, m_info
    assert m_info["mathlib_pool_used"] is True
    assert m_info["mathlib_rev"] == mrev
    assert m_info["header_snapshot_hit"] is True
    assert m_info["header_snapshot_header"] == "import Mathlib"
    assert m_rcpt is not None
    assert verify_gigalean_receipt_signature(m_rcpt, expected_pubkey=m_info["ed25519_pubkey"])[0] is True

    # Leading-comment Mathlib snippet skips --incr-load cleanly and still verifies via pool
    m_cold, _ = verify_lean_snippet_t0(
        "-- leading comment\nimport Mathlib\ntheorem use_ml_cold : mlMagic = 42 := ml_magic_eq\n",
        state_dir=state_dir,
        require_sandbox=False,
        toolchain=tc,
        pools_dir=pools_dir,
        t0_db_path=t0_db,
    )
    assert m_cold["verified"] is True, m_cold
    assert m_cold["mathlib_pool_used"] is True
    assert m_cold["header_snapshot_hit"] is False

    # Mathlib snippet with custom axiom is rejected
    m_bad, _ = verify_lean_snippet_t0(
        "import Mathlib\naxiom cheat : False\ntheorem bad_ml : False := cheat\n",
        state_dir=state_dir,
        require_sandbox=False,
        toolchain=tc,
        pools_dir=pools_dir,
        t0_db_path=t0_db,
    )
    assert m_bad["verified"] is False
    assert m_bad["status"] == "t0_rejected"

    # 3. Lane 2 corpus project (`verify_lake_project_t0`) with selective wrapper injection
    proj = tmp_path / "ml_consumer"
    _write(proj, "lean-toolchain", f"{tc}\n")
    _write(
        proj,
        "lakefile.toml",
        'name = "mlcons"\n'
        '[[require]]\nname = "mathlib"\ngit = "https://github.com/leanprover-community/mathlib4"\n'
        '[[lean_lib]]\nname = "MLCons"\n',
    )
    _write(proj, "MLCons/CleanSnap.lean", "import Mathlib\ntheorem c1 : mlMagic = 42 := ml_magic_eq\n")
    _write(proj, "MLCons/CleanTactic.lean", "import Mathlib.Tactic\n\n/-! Doc -/\ntheorem c2 : mlMagic = 42 := ml_magic_eq\n")
    _write(proj, "MLCons/LeadingComment.lean", "-- header comment\nimport Mathlib\ntheorem c3 : mlMagic = 42 := ml_magic_eq\n")
    _write(proj, "MLCons/UnsoundSnap.lean", "import Mathlib\naxiom sneaky : False\ntheorem c4 : False := sneaky\n")

    rep = audit_repo_directory(proj, full_name="live/mlcons", head_sha="c" * 40)
    # Mark all 4 files t0_eligible so Lane 2 itself proves soundness on UnsoundSnap even with --incr-load
    for f in rep["files"]:
        f["t0_eligible"] = True

    res = verify_lake_project_t0(
        proj,
        full_name="live/mlcons",
        project_root="",
        head_sha="c" * 40,
        t0_db_path=t0_db,
        state_dir=state_dir,
        pools_dir=pools_dir,
        audit_report=rep,
        require_sandbox=False,
        timeout_s=120.0,
    )
    assert res["ok"] is True, res
    assert res["lane"] == "lane2_mathlib"
    assert res["pool_hit"] is True
    assert res["header_snapshot_hits"] == 3  # CleanSnap, CleanTactic, UnsoundSnap
    assert res["header_snapshot_misses"] >= 1  # LeadingComment skipped cleanly
    assert res["files_verified"] == 3
    assert res["files_rejected"] == 1

    by_path = {f["path"]: query_cone_receipt(t0_db, f["cone_sha256"]) for f in rep["files"]}
    assert by_path["MLCons/CleanSnap.lean"]["verified"] is True
    assert by_path["MLCons/CleanTactic.lean"]["verified"] is True
    assert by_path["MLCons/LeadingComment.lean"]["verified"] is True
    assert by_path["MLCons/UnsoundSnap.lean"]["status"] == "t0_rejected"
