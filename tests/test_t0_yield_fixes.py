"""Unit tests for v4 T0 yield fixes:
1. Pool `.hash` leading-zero & mtime normalization (fixes read-only bwrap EROFS on Lake 5.0).
2. Guillemet-wrapped Lake package names (`«lean-native»`, `«cslib-frontier»`) in `prefetch_manifest_packages`.
3. O(V+E) memoized kernel audit script rendering (`loadExts` gating on Lean < 4.18, compiler aux unsafe filter).
4. Official Lean FRO date-pinned nightly toolchains allowed by `is_official_lean_toolchain`.
5. Actionable Lake build error extraction without local-changes warning drowning stdout errors.
6. Non-library `lib_roots` filtering and `unknown target` stripping in Lane 2 builds.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from unittest import mock

import pytest

from gigalean.t0_corpus import (
    T0_VERIFIER_STRATEGY_VERSION,
    _extract_lake_build_error,
    _lean4_minor_version,
    _render_kernel_audit_script,
    _run_offline_bwrap_command,
    _should_fallback_to_lane2,
    _toolchain_nightly_aliases,
    is_official_lean_toolchain,
    verify_lake_project_t0,
)
from gigalean.t0_pools import (
    _normalize_git_cache_url,
    normalize_pool_hash_files,
    prefetch_manifest_packages,
)


def test_normalize_pool_hash_files_pads_short_hex_and_fixes_mtime(tmp_path: Path) -> None:
    pool_dir = tmp_path / "pool"
    mod_dir = pool_dir / ".lake" / "build" / "lib" / "lean" / "Mathlib" / "Topology" / "Order"
    mod_dir.mkdir(parents=True)

    art = mod_dir / "Real.olean"
    art.write_bytes(b"olean-data")
    short_hash = mod_dir / "Real.olean.hash"
    short_hash.write_bytes(b"985716560142465")

    pi_art = mod_dir / "Pi.olean.private"
    pi_art.write_bytes(b"pi-private")
    pi_hash = mod_dir / "Pi.olean.private.hash"
    pi_hash.write_bytes(b"52969465956927")

    ok_art = mod_dir / "Ok.olean"
    ok_art.write_bytes(b"ok")
    ok_hash = mod_dir / "Ok.olean.hash"
    ok_hash.write_bytes(b"a7a0d1dd4a13e3c0")
    # Make ok_hash older than ok_art so mtime repair is exercised
    t_art = ok_art.stat().st_mtime_ns
    os.utime(ok_hash, ns=(t_art - 5_000_000_000, t_art - 5_000_000_000))

    stats = normalize_pool_hash_files(pool_dir)
    assert stats["scanned"] == 3
    assert stats["padded"] == 2
    assert stats["touched"] >= 1
    assert short_hash.read_bytes() == b"0985716560142465"
    assert pi_hash.read_bytes() == b"0052969465956927"
    assert ok_hash.read_bytes() == b"a7a0d1dd4a13e3c0"
    assert ok_hash.stat().st_mtime_ns >= ok_art.stat().st_mtime_ns

    # Second call short-circuits via sentinel marker
    stats2 = normalize_pool_hash_files(pool_dir)
    assert stats2["skipped_cached"] == 1
    assert stats2["scanned"] == 0


def test_prefetch_manifest_packages_strips_guillemets_and_handles_existing_cache(tmp_path: Path) -> None:
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    pkg_cache = tmp_path / "pkg-cache"
    manifest = {
        "version": "1.3.0",
        "packagesDir": ".lake/packages",
        "packages": [
            {
                "url": "https://github.com/Th0rgal/lean-native.git",
                "type": "git",
                "rev": "6a5159a4c3d9dae8f3fe15fe5afdb06c58863f23",
                "name": "\u00ablean-native\u00bb",
            },
            {
                "url": "https://github.com/cslib-community/cslib-frontier.git",
                "type": "git",
                "rev": "3edaa3ebf95cb6efbcf06b44c874b0aa74d90b6c",
                "name": "\u00abcslib-frontier\u00bb",
            },
        ],
    }
    (proj_dir / "lake-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    # Pre-seed the expected cache entries so no real network call is needed
    import hashlib

    for name, url, rev in (
        ("lean-native", "https://github.com/Th0rgal/lean-native.git", "6a5159a4c3d9dae8f3fe15fe5afdb06c58863f23"),
        ("cslib-frontier", "https://github.com/cslib-community/cslib-frontier.git", "3edaa3ebf95cb6efbcf06b44c874b0aa74d90b6c"),
    ):
        ck = f"{name}__{rev[:16]}_{hashlib.sha256(_normalize_git_cache_url(url).encode('utf-8')).hexdigest()[:8]}"
        cdir = pkg_cache / ck
        cdir.mkdir(parents=True)
        (cdir / ".gigalean_ready").write_text(f"{rev}\n", encoding="utf-8")
        (cdir / "lakefile.toml").write_text(f'name = "{name}"\n', encoding="utf-8")
        (cdir / "Src").mkdir()
        (cdir / "Src" / "Main.lean").write_text("def x := 1\n", encoding="utf-8")

    res = prefetch_manifest_packages(proj_dir, proj_dir, pkg_cache_dir=pkg_cache, link_mode="symlink_src")
    assert res["cached_git"] == 2
    assert res["skipped"] == 0
    dst_cf = proj_dir / ".lake" / "packages" / "cslib-frontier"
    assert (dst_cf / "lakefile.toml").is_file()
    assert (dst_cf / "Src").is_symlink()
    assert (dst_cf / ".lake").is_dir() and not (dst_cf / ".lake").is_symlink()
    assert _normalize_git_cache_url("https://github.com/TauCetiProject/TauCeti.git/") == _normalize_git_cache_url(
        "https://github.com/TauCetiProject/TauCeti"
    )


def test_official_toolchain_nightly_opt_in_and_fail_closed_default() -> None:
    assert is_official_lean_toolchain("leanprover/lean4:v4.36.0")
    assert is_official_lean_toolchain("leanprover/lean4:v4.37.0-rc2")
    # Default fail-closed rejects nightlies unless opted in
    assert not is_official_lean_toolchain("leanprover/lean4:nightly-2026-11-05")
    assert is_official_lean_toolchain("leanprover/lean4:nightly-2026-11-05", allow_nightlies=True)
    assert is_official_lean_toolchain("leanprover/lean4-nightly:nightly-2026-11-17", allow_nightlies=True)
    assert not is_official_lean_toolchain("evilorg/lean4:v4.36.0", allow_nightlies=True)
    assert not is_official_lean_toolchain("leanprover/lean4:nightly", allow_nightlies=True)
    assert not is_official_lean_toolchain("leanprover/lean4:main", allow_nightlies=True)


def test_render_kernel_audit_script_gates_load_exts_by_lean_version() -> None:
    s36 = _render_kernel_audit_script("leanprover/lean4:v4.36.0")
    assert "(loadExts := false)" in s36
    assert "NameHashSet" in s36
    assert "collectUnionAxioms" in s36
    assert "isStandardAxiom" in s36
    assert "isCompilerAuxUnsafe" in s36
    assert "def auditBatch" in s36
    assert "SPLIT|" in s36
    assert "(← IO.getStdout).flush" in s36

    s17 = _render_kernel_audit_script("leanprover/lean4:v4.17.0-rc1")
    assert "(loadExts := false)" not in s17
    assert "(trustLevel := 0)" in s17

    s10 = _render_kernel_audit_script("leanprover/lean4:v4.10.0")
    assert "(loadExts := false)" not in s10

    assert _lean4_minor_version("leanprover/lean4:v4.17.0-rc1") == 17
    assert _lean4_minor_version("leanprover/lean4:nightly-2026-11-05") == 20
    assert T0_VERIFIER_STRATEGY_VERSION == "v12-direct-units-dots-batch-rofs-submodules"


def test_extract_lake_build_error_surfaces_stdout_erofs_over_stderr_local_changes() -> None:
    stdout = (
        "✖ [1229/1370] Replaying Mathlib.Data.List.Find\n"
        "error: read-only file system (error code: 30)\n"
        "  file: /scratch/tmp/proj/.lake/packages/mathlib/.lake/build/Find.olean.private.hash\n"
    )
    stderr = (
        "warning: mathlib: repository has local changes:\n"
        "  /scratch/tmp/proj/.lake/packages/mathlib\n"
        "warning: Qq: repository has local changes:\n"
        "  /scratch/tmp/proj/.lake/packages/Qq\n"
        "error: build failed\n"
    )
    msg = _extract_lake_build_error(stdout, stderr)
    assert "read-only file system" in msg
    assert "Find.olean.private.hash" in msg
    assert "has local changes" not in msg


def test_lane2_filters_non_library_scripts_via_lib_roots(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repo"
    (repo_dir / "MyLib").mkdir(parents=True)
    (repo_dir / "scripts").mkdir(parents=True)
    (repo_dir / "lean-toolchain").write_text("leanprover/lean4:v4.36.0\n", encoding="utf-8")
    (repo_dir / "lakefile.toml").write_text(
        'name = "demo"\n[[require]]\nname = "mathlib"\n[[lean_lib]]\nname = "MyLib"\nroots = ["MyLib"]\n',
        encoding="utf-8",
    )
    (repo_dir / "MyLib" / "Thm.lean").write_text("theorem ok : True := trivial\n", encoding="utf-8")
    (repo_dir / "scripts" / "PrintAxioms.lean").write_text("def helper : Nat := 1\n", encoding="utf-8")

    t0_db = tmp_path / "t0.db"
    state_dir = tmp_path / "state"
    build_cmds: list[list[str]] = []

    def fake_bwrap(cmd_args, *, proj_dir, **_kwargs):
        build_cmds.append(list(cmd_args))
        if cmd_args[:2] == ["lake", "build"]:
            olean = Path(proj_dir) / ".lake" / "build" / "lib" / "lean" / "MyLib" / "Thm.olean"
            olean.parent.mkdir(parents=True, exist_ok=True)
            olean.write_bytes(b"fake-olean")
            return subprocess.CompletedProcess(cmd_args, 0, stdout="ok", stderr="")
        return subprocess.CompletedProcess(
            cmd_args,
            0,
            stdout="OK|MyLib.Thm|decls=1|axioms=propext|unsafe=|imports=\n",
            stderr="",
        )

    with (
        mock.patch("gigalean.t0_corpus.discover_installed_toolchains", return_value=["leanprover/lean4:v4.36.0"]),
        mock.patch("gigalean.t0_corpus._has_bwrap", return_value=False),
        mock.patch("gigalean.t0_corpus._run_offline_bwrap_command", side_effect=fake_bwrap),
        mock.patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
    ):
        res = verify_lake_project_t0(
            repo_dir,
            full_name="org/demo",
            project_root="",
            head_sha="a" * 40,
            t0_db_path=t0_db,
            state_dir=state_dir,
            fetch_mathlib_cache=False,
        )

    assert res["status"] == "t0_verified"
    assert res["files_verified"] == 1
    assert build_cmds[0] == ["lake", "build", "--offline", "MyLib.Thm"]


def test_offline_bwrap_disables_lake_artifact_cache_and_sets_writable_cache_dir(tmp_path: Path) -> None:
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    captured: dict[str, object] = {}

    def fake_run(cmd, *, cwd, env=None, **_kwargs):
        captured["cmd"] = cmd
        captured["env"] = env
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    with (
        mock.patch("gigalean.t0_corpus.platform.system", return_value="Linux"),
        mock.patch("gigalean.t0_corpus.shutil.which", return_value="/usr/bin/bwrap"),
        mock.patch("gigalean.t0_corpus.subprocess.run", side_effect=fake_run),
        mock.patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
    ):
        _run_offline_bwrap_command(
            ["lake", "build", "--offline"],
            proj_dir=proj_dir,
            bwrap_ok=True,
            elan_home="/scratch/elan",
            lean_num_threads=4,
            timeout_s=60.0,
        )

    argv = captured["cmd"]
    assert isinstance(argv, list)
    assert "LAKE_ARTIFACT_CACHE=false" in argv
    assert "LAKE_NO_CACHE=1" in argv
    assert "LAKE_RESTORE_ARTIFACTS=false" in argv
    assert "LAKE_CACHE_DIR=/tmp/lake-cache" in argv


def test_parent_repo_root_path_dep_materializes_without_recursion(tmp_path: Path) -> None:
    from scripts.run_t0_corpus_worker import _detect_relative_parent_deps, materialize_project_workdir

    repo = tmp_path / "repo"
    bp = repo / "Blueprint"
    src = repo / "PDEAtlas"
    bp.mkdir(parents=True)
    src.mkdir(parents=True)
    (repo / "lakefile.toml").write_text('name = "PDEAtlas"\n', encoding="utf-8")
    (src / "Main.lean").write_text("theorem pde : True := trivial\n", encoding="utf-8")
    (bp / "lakefile.toml").write_text('name = "bp"\n[[require]]\nname = "PDEAtlas"\npath = ".."\n', encoding="utf-8")
    (bp / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [{"type": "path", "name": "PDEAtlas", "dir": ".."}],
            }
        ),
        encoding="utf-8",
    )

    deps = _detect_relative_parent_deps(repo, "Blueprint")
    assert "." in deps

    work = tmp_path / "work"
    materialize_project_workdir(repo, work, "Blueprint", extra_rel_dirs=deps)
    assert (work / "lakefile.toml").is_file()
    assert (work / "PDEAtlas" / "Main.lean").is_file()

    res = prefetch_manifest_packages(work / "Blueprint", work, pkg_cache_dir=tmp_path / "pc")
    assert res["materialized_path"] == 1
    dst_pkg = work / "Blueprint" / ".lake" / "packages" / "PDEAtlas"
    assert (dst_pkg / "lakefile.toml").is_file()
    assert (dst_pkg / "PDEAtlas" / "Main.lean").is_file()
    assert not (dst_pkg / "Blueprint").exists()


def test_toolchain_v_prefix_aliases_and_lane1_fallback_markers() -> None:
    assert "leanprover/lean4:v4.3.0" in _toolchain_nightly_aliases("leanprover/lean4:4.3.0")
    assert "leanprover/lean4:4.3.0" in _toolchain_nightly_aliases("leanprover/lean4:v4.3.0")
    assert _should_fallback_to_lane2("Error: CI native module build failed")
    assert _should_fallback_to_lane2("turbo-lean: building the proof worker for leanprover/lean4:v4.36.0")


def test_lane2_audit_timeout_preserves_partial_verified_modules(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repo"
    (repo_dir / "Demo").mkdir(parents=True)
    (repo_dir / "lean-toolchain").write_text("leanprover/lean4:v4.36.0\n", encoding="utf-8")
    (repo_dir / "lakefile.toml").write_text(
        'name = "demo"\n[[require]]\nname = "mathlib"\n[[lean_lib]]\nname = "Demo"\n',
        encoding="utf-8",
    )
    (repo_dir / "Demo" / "A.lean").write_text("theorem a : True := trivial\n", encoding="utf-8")
    (repo_dir / "Demo" / "B.lean").write_text("theorem b : True := trivial\n", encoding="utf-8")

    def fake_bwrap(cmd_args, *, proj_dir, **_kwargs):
        if cmd_args[:2] == ["lake", "build"]:
            for mod in ("A", "B"):
                ol = Path(proj_dir) / ".lake" / "build" / "lib" / "lean" / "Demo" / f"{mod}.olean"
                ol.parent.mkdir(parents=True, exist_ok=True)
                ol.write_bytes(b"fake-olean")
            return subprocess.CompletedProcess(cmd_args, 0, stdout="ok", stderr="")
        raise subprocess.TimeoutExpired(
            cmd_args,
            120.0,
            output="OK|Demo.A|decls=1|axioms=propext|unsafe=|imports=\n",
        )

    with (
        mock.patch("gigalean.t0_corpus.discover_installed_toolchains", return_value=["leanprover/lean4:v4.36.0"]),
        mock.patch("gigalean.t0_corpus._has_bwrap", return_value=False),
        mock.patch("gigalean.t0_corpus._run_offline_bwrap_command", side_effect=fake_bwrap),
        mock.patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
    ):
        res = verify_lake_project_t0(
            repo_dir,
            full_name="org/demo",
            project_root="",
            head_sha="b" * 40,
            t0_db_path=tmp_path / "t0.db",
            state_dir=tmp_path / "state",
            fetch_mathlib_cache=False,
        )

    assert res["status"] == "t0_verified"
    assert res["files_verified"] == 1
    assert res["files_rejected"] == 1
