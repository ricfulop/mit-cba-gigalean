"""Tests for PR #54: zero-trust dep build cache, writable bwrap repo_root, rev-mismatch prefetch, and self-Mathlib seeding."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from gigalean.t0_corpus import _build_offline_bwrap_argv
from gigalean.t0_pools import (
    _read_git_head_rev,
    find_uncached_dep_imports,
    harvest_dep_build_cache,
    prefetch_manifest_packages,
    seed_dep_build_cache,
    seed_workspace_from_pool,
)


def _make_manifest(proj_dir: Path, packages: list[dict]) -> None:
    (proj_dir / "lake-manifest.json").write_text(
        json.dumps({"version": "1.3.0", "packagesDir": ".lake/packages", "packages": packages}, indent=2),
        encoding="utf-8",
    )


def test_dep_build_cache_harvest_and_seed_atomic_boundary(tmp_path: Path) -> None:
    dep_cache = tmp_path / "dep-build-cache"
    tc = "leanprover/lean4:v4.36.0"
    mhash = "abc123def4567890"
    tau_rev = "d91980bdc255e6e50506be147ad9bcb88eb9fcc0"
    tau_url = "https://github.com/TauCetiProject/TauCeti"

    # Project 1 builds two TauCeti modules (one complete with .trace, one incomplete without .trace)
    p1 = tmp_path / "proj1"
    tau1 = p1 / ".lake" / "packages" / "TauCeti"
    (tau1 / "TauCeti" / "Prob").mkdir(parents=True)
    (tau1 / "TauCeti" / "Prob" / "Cdf.lean").write_text("def cdf := 1\n", encoding="utf-8")
    (tau1 / "TauCeti" / "Prob" / "Incomplete.lean").write_text("def inc := 2\n", encoding="utf-8")
    _make_manifest(
        p1,
        [
            {"name": "TauCeti", "type": "git", "url": tau_url, "rev": tau_rev, "subDir": None},
            {"name": "mathlib", "type": "git", "url": "https://github.com/leanprover-community/mathlib4", "rev": "a" * 40},
        ],
    )

    descs1, seed_stats1 = seed_dep_build_cache(
        p1,
        lean_toolchain=tc,
        manifest_deps_hash=mhash,
        dep_cache_dir=dep_cache,
    )
    assert len(descs1) == 1
    assert descs1[0]["name"] == "TauCeti"
    assert seed_stats1["seeded_modules"] == 0

    # Check find_uncached_dep_imports finds both uncached TauCeti modules and skips Mathlib/local
    missing = find_uncached_dep_imports(
        descs1,
        ["Mathlib.Data.Nat.Basic", "TauCeti.Prob.Cdf", "TauCeti.Prob.Incomplete", "Papers.Local"],
        local_modules={"Papers.Local"},
    )
    assert missing == ["TauCeti.Prob.Cdf", "TauCeti.Prob.Incomplete"]

    # Simulate kernel build outputs in proj1 (including short 15-char hash normalization!)
    lib_dir1 = tau1 / ".lake" / "build" / "lib" / "lean" / "TauCeti" / "Prob"
    ir_dir1 = tau1 / ".lake" / "build" / "ir" / "TauCeti" / "Prob"
    lib_dir1.mkdir(parents=True)
    ir_dir1.mkdir(parents=True)
    (lib_dir1 / "Cdf.olean").write_bytes(b"OLEAN_CDF")
    (lib_dir1 / "Cdf.olean.hash").write_text("985716560142465", encoding="utf-8")  # 15 chars -> padded to 16
    (lib_dir1 / "Cdf.ilean").write_bytes(b"ILEAN_CDF")
    (lib_dir1 / "Cdf.trace").write_text('{"depHash":"abcd"}', encoding="utf-8")
    (ir_dir1 / "Cdf.c").write_text("/* c */", encoding="utf-8")
    (ir_dir1 / "Cdf.c.hash").write_text("1234567890abcdef", encoding="utf-8")
    # Incomplete module (no .trace) must NOT be harvested
    (lib_dir1 / "Incomplete.olean").write_bytes(b"PARTIAL")

    h_stats = harvest_dep_build_cache(descs1)
    assert h_stats["harvested_modules"] == 1

    # Project 2 with IDENTICAL manifest_deps_hash gets symlinked Cdf artifacts and skips Cdf in missing_dep_imports!
    p2 = tmp_path / "proj2"
    tau2 = p2 / ".lake" / "packages" / "TauCeti"
    (tau2 / "TauCeti" / "Prob").mkdir(parents=True)
    (tau2 / "TauCeti" / "Prob" / "Cdf.lean").write_text("def cdf := 1\n", encoding="utf-8")
    (tau2 / "TauCeti" / "Prob" / "Incomplete.lean").write_text("def inc := 2\n", encoding="utf-8")
    _make_manifest(
        p2,
        [{"name": "TauCeti", "type": "git", "url": tau_url, "rev": tau_rev, "subDir": None}],
    )
    descs2, seed_stats2 = seed_dep_build_cache(
        p2,
        lean_toolchain=tc,
        manifest_deps_hash=mhash,
        dep_cache_dir=dep_cache,
        link_mode="symlink",
    )
    assert seed_stats2["seeded_modules"] == 1
    seeded_olean = tau2 / ".lake" / "build" / "lib" / "lean" / "TauCeti" / "Prob" / "Cdf.olean"
    seeded_hash = tau2 / ".lake" / "build" / "lib" / "lean" / "TauCeti" / "Prob" / "Cdf.olean.hash"
    seeded_c = tau2 / ".lake" / "build" / "ir" / "TauCeti" / "Prob" / "Cdf.c"
    assert seeded_olean.is_symlink() and seeded_olean.read_bytes() == b"OLEAN_CDF"
    assert seeded_hash.read_text(encoding="utf-8") == "0985716560142465"
    assert seeded_c.is_symlink() and seeded_c.read_text(encoding="utf-8") == "/* c */"
    assert not (tau2 / ".lake" / "build" / "lib" / "lean" / "TauCeti" / "Prob" / "Incomplete.olean").exists()

    # Cdf is now cached -> only Incomplete remains uncached!
    missing2 = find_uncached_dep_imports(
        descs2,
        ["TauCeti.Prob.Cdf", "TauCeti.Prob.Incomplete"],
        local_modules=set(),
    )
    assert missing2 == ["TauCeti.Prob.Incomplete"]

    # Re-harvesting symlinked files is a clean no-op
    h_stats2 = harvest_dep_build_cache(descs2)
    assert h_stats2["harvested_modules"] == 0

    # Project 3 with a DIFFERENT manifest_deps_hash is completely isolated (0 cache hits)
    p3 = tmp_path / "proj3"
    (p3 / ".lake" / "packages" / "TauCeti").mkdir(parents=True)
    _make_manifest(
        p3,
        [{"name": "TauCeti", "type": "git", "url": tau_url, "rev": tau_rev, "subDir": None}],
    )
    _, seed_stats3 = seed_dep_build_cache(
        p3,
        lean_toolchain=tc,
        manifest_deps_hash="different_hash_99",
        dep_cache_dir=dep_cache,
    )
    assert seed_stats3["seeded_modules"] == 0


def test_bwrap_argv_binds_writable_repo_root_for_nested_subprojects(tmp_path: Path) -> None:
    repo_root = tmp_path / "gigalean_t0_proj_abc"
    proj_dir = repo_root / "lib"
    proj_dir.mkdir(parents=True)

    argv_nested = _build_offline_bwrap_argv(
        bwrap_bin="/usr/bin/bwrap",
        proj_dir=proj_dir,
        scrubbed_env={"HOME": "/tmp"},
        eff_cmd=["lake", "build", "--offline"],
        writable_root=repo_root,
    )
    bind_idx = argv_nested.index("--bind")
    assert argv_nested[bind_idx + 1] == str(repo_root.resolve())
    assert argv_nested[bind_idx + 2] == str(repo_root.resolve())

    # Unrelated writable_root is ignored (fail-closed to proj_dir)
    unrelated = tmp_path / "other"
    unrelated.mkdir()
    argv_unrelated = _build_offline_bwrap_argv(
        bwrap_bin="/usr/bin/bwrap",
        proj_dir=proj_dir,
        scrubbed_env={"HOME": "/tmp"},
        eff_cmd=["lake", "build", "--offline"],
        writable_root=unrelated,
    )
    bind_idx2 = argv_unrelated.index("--bind")
    assert argv_unrelated[bind_idx2 + 1] == str(proj_dir)


def test_seed_workspace_skip_mathlib_self_and_prefetch_replaces_rev_mismatch(tmp_path: Path) -> None:
    pool_dir = tmp_path / "pool_mathlib"
    (pool_dir / ".lake" / "packages" / "batteries" / ".git").mkdir(parents=True)
    old_rev = "1" * 40
    want_rev = "2" * 40
    (pool_dir / ".lake" / "packages" / "batteries" / ".git" / "HEAD").write_text(f"{old_rev}\n", encoding="utf-8")
    (pool_dir / ".lake" / "packages" / "aesop" / ".git").mkdir(parents=True)
    aesop_rev = "3" * 40
    (pool_dir / ".lake" / "packages" / "aesop" / ".git" / "HEAD").write_text(f"{aesop_rev}\n", encoding="utf-8")

    proj_dir = tmp_path / "mathlib4_self"
    proj_dir.mkdir()
    seed_workspace_from_pool(pool_dir, proj_dir, mode="symlink", skip_mathlib_self=True)
    assert not (proj_dir / ".lake" / "packages" / "mathlib").exists()
    assert (proj_dir / ".lake" / "packages" / "batteries").is_dir()
    assert _read_git_head_rev(proj_dir / ".lake" / "packages" / "batteries") == old_rev

    # Pre-populate pkg_cache with the exact wanted batteries rev
    pkg_cache = tmp_path / "pkg-cache"
    bat_url = "https://github.com/leanprover-community/batteries"
    import hashlib

    h8 = hashlib.sha256(bat_url.lower().encode("utf-8")).hexdigest()[:8]
    cached_bat = pkg_cache / f"batteries__{want_rev[:16]}_{h8}"
    (cached_bat / ".git").mkdir(parents=True)
    (cached_bat / ".git" / "HEAD").write_text(f"{want_rev}\n", encoding="utf-8")
    (cached_bat / ".gigalean_ready").write_text(f"{want_rev}\n", encoding="utf-8")
    (cached_bat / "Batteries.lean").write_text("-- wanted rev\n", encoding="utf-8")

    _make_manifest(
        proj_dir,
        [
            {"name": "batteries", "type": "git", "url": bat_url, "rev": want_rev},
            {"name": "aesop", "type": "git", "url": "https://github.com/leanprover-community/aesop", "rev": aesop_rev},
        ],
    )
    summary = prefetch_manifest_packages(
        proj_dir,
        proj_dir,
        pkg_cache_dir=pkg_cache,
        link_mode="symlink_src",
    )
    assert summary["cached_git"] == 1
    assert summary["skipped"] == 1  # aesop matched exact rev and stayed untouched!
    assert _read_git_head_rev(proj_dir / ".lake" / "packages" / "batteries") == want_rev
    assert (proj_dir / ".lake" / "packages" / "batteries" / "Batteries.lean").is_file()


def test_audit_repo_directory_exposes_imports_for_dep_build_cache(tmp_path: Path) -> None:
    from gigalean.t3_audit import audit_repo_directory

    repo = tmp_path / "formal_paper"
    (repo / "Paper").mkdir(parents=True)
    tau = repo / ".lake" / "packages" / "TauCeti"
    (tau / "TauCeti" / "Prob").mkdir(parents=True)
    (tau / "TauCeti" / "Prob" / "Cdf.lean").write_text("def cdf := 1\n", encoding="utf-8")
    (repo / "lean-toolchain").write_text("leanprover/lean4:v4.36.0\n", encoding="utf-8")
    (repo / "lakefile.toml").write_text('name = "paper"\n[[lean_lib]]\nname = "Paper"\n', encoding="utf-8")
    _make_manifest(
        repo,
        [
            {
                "name": "TauCeti",
                "type": "git",
                "url": "https://github.com/TauCetiProject/TauCeti",
                "rev": "d91980bdc255e6e50506be147ad9bcb88eb9fcc0",
                "subDir": None,
            }
        ],
    )
    (repo / "Paper" / "Main.lean").write_text(
        "import TauCeti.Prob.Cdf\ntheorem ok : True := trivial\n",
        encoding="utf-8",
    )

    audit = audit_repo_directory(repo, full_name="google-deepmind/formal-papers-demo", head_sha="a" * 40)
    files = audit["files"]
    assert len(files) == 1
    assert files[0]["imports"] == ["TauCeti.Prob.Cdf"]

    descs, _ = seed_dep_build_cache(
        repo,
        lean_toolchain="leanprover/lean4:v4.36.0",
        manifest_deps_hash="mhash123",
        dep_cache_dir=tmp_path / "dep-cache",
    )
    missing = find_uncached_dep_imports(descs, files[0]["imports"], local_modules={"Paper.Main"})
    assert missing == ["TauCeti.Prob.Cdf"]


def test_parse_kernel_audit_signals_and_out_of_process_conflict_eviction(tmp_path: Path) -> None:
    import subprocess
    from gigalean.t0_corpus import _parse_kernel_audit_signals, verify_lake_project_t0

    bad_mod, needs_split, err_msg = _parse_kernel_audit_signals(
        "SPLIT|import Def.Data.Nat.MaxPrimeFac failed, environment already contains 'Nat.maxPrimeFac'\n"
    )
    assert bad_mod == "Def.Data.Nat.MaxPrimeFac"
    assert needs_split is True
    assert "Nat.maxPrimeFac" in err_msg

    repo_dir = tmp_path / "conflict_repo"
    (repo_dir / "Demo").mkdir(parents=True)
    (repo_dir / "lean-toolchain").write_text("leanprover/lean4:v4.36.0\n", encoding="utf-8")
    (repo_dir / "lakefile.toml").write_text(
        'name = "demo"\n[[require]]\nname = "mathlib"\n[[lean_lib]]\nname = "Demo"\n',
        encoding="utf-8",
    )
    for mod in ("A", "Bad", "C"):
        (repo_dir / "Demo" / f"{mod}.lean").write_text(f"theorem t_{mod} : True := trivial\n", encoding="utf-8")

    audit_calls: list[list[str]] = []

    def fake_bwrap(cmd_args, *, proj_dir, **_kwargs):
        if cmd_args[:2] == ["lake", "build"]:
            for mod in ("A", "Bad", "C"):
                ol = Path(proj_dir) / ".lake" / "build" / "lib" / "lean" / "Demo" / f"{mod}.olean"
                ol.parent.mkdir(parents=True, exist_ok=True)
                ol.write_bytes(b"fake-olean")
            return subprocess.CompletedProcess(cmd_args, 0, stdout="ok", stderr="")
        mods = list(cmd_args[5:])
        audit_calls.append(mods)
        if "Demo.Bad" in mods and len(mods) > 1:
            return subprocess.CompletedProcess(
                cmd_args,
                0,
                stdout="SPLIT|import Demo.Bad failed, environment already contains 'Nat.maxPrimeFac'\n",
                stderr="",
            )
        if mods == ["Demo.Bad"]:
            return subprocess.CompletedProcess(
                cmd_args,
                0,
                stdout="ERR|Demo.Bad|import Demo.Bad failed, environment already contains 'Nat.maxPrimeFac'\n",
                stderr="",
            )
        lines = [f"OK|{m}|decls=1|axioms=propext|unsafe=|imports=" for m in mods]
        return subprocess.CompletedProcess(cmd_args, 0, stdout="\n".join(lines) + "\n", stderr="")

    with (
        patch("gigalean.t0_corpus.discover_installed_toolchains", return_value=["leanprover/lean4:v4.36.0"]),
        patch("gigalean.t0_corpus._has_bwrap", return_value=False),
        patch("gigalean.t0_corpus._run_offline_bwrap_command", side_effect=fake_bwrap),
        patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
    ):
        res = verify_lake_project_t0(
            repo_dir,
            full_name="org/conflict-demo",
            project_root="",
            head_sha="c" * 40,
            t0_db_path=tmp_path / "t0.db",
            state_dir=tmp_path / "state",
            fetch_mathlib_cache=False,
        )

    assert res["status"] == "t0_verified"
    assert res["files_verified"] == 2
    assert res["files_rejected"] == 1
    assert audit_calls == [
        ["Demo.A", "Demo.Bad", "Demo.C"],
        ["Demo.Bad"],
        ["Demo.A", "Demo.C"],
    ]


def test_pool_matches_expected_toolchain(tmp_path: Path) -> None:
    from gigalean.t0_pools import _pool_matches_expected_toolchain

    pdir = tmp_path / "pool"
    pdir.mkdir()
    assert _pool_matches_expected_toolchain(pdir, "leanprover/lean4:v4.33.1")
    (pdir / "lean-toolchain").write_text("leanprover/lean4:v4.33.0\n", encoding="utf-8")
    assert not _pool_matches_expected_toolchain(pdir, "leanprover/lean4:v4.33.1")
    assert _pool_matches_expected_toolchain(pdir, "leanprover/lean4:v4.33.0")


def test_t0_coverage_swr_cache_behavior(tmp_path: Path, monkeypatch) -> None:
    import time
    from gigalean.asgi_app import ProductionGigaLeanRuntime

    rt = ProductionGigaLeanRuntime.__new__(ProductionGigaLeanRuntime)
    import threading

    rt.repo_root = tmp_path
    rt._t0_coverage_cache = {}
    rt._t0_coverage_stale = set()
    rt._t0_coverage_refreshing = set()
    rt._t0_coverage_lock = threading.Lock()
    rt._t0_queue_cache = {}
    rt._t0_queue_lock = threading.Lock()

    calls = {"n": 0}

    def fake_query(*_args, **_kwargs):
        calls["n"] += 1
        return {"available": True, "t0_verified_unique_cones": calls["n"] * 100}

    monkeypatch.setenv("GIGALEAN_T0_COVERAGE_CACHE_TTL_SEC", "60")
    monkeypatch.setenv("GIGALEAN_T0_COVERAGE_SWR_SEC", "0.02")

    with patch("gigalean.asgi_app.query_t0_coverage", side_effect=fake_query):
        r1 = rt.t0_coverage_cached()
        assert r1["t0_verified_unique_cones"] == 100
        assert calls["n"] == 1

        # Write invalidation under SWR marks stale without evicting or blocking
        rt.invalidate_t0_coverage_cache()
        r2 = rt.t0_coverage_cached()
        assert r2["t0_verified_unique_cones"] == 100
        assert calls["n"] == 1

        # Once SWR interval passes, next request returns stale immediately and refreshes in background
        time.sleep(0.03)
        r3 = rt.t0_coverage_cached()
        assert r3["t0_verified_unique_cones"] == 100
        for _ in range(50):
            if calls["n"] >= 2:
                break
            time.sleep(0.01)
        assert calls["n"] == 2
        time.sleep(0.01)
        r4 = rt.t0_coverage_cached()
        assert r4["t0_verified_unique_cones"] == 200

        # When SWR=0 (default), invalidation clears synchronously
        monkeypatch.setenv("GIGALEAN_T0_COVERAGE_SWR_SEC", "0")
        rt.invalidate_t0_coverage_cache()
        r5 = rt.t0_coverage_cached()
        assert r5["t0_verified_unique_cones"] == 300
        assert calls["n"] == 3


def test_prefetch_copies_patched_packages_with_exact_origin_and_nested_subpkg_lake(tmp_path: Path) -> None:
    import hashlib
    import subprocess
    from gigalean.t0_pools import _normalize_git_cache_url

    proj_dir = tmp_path / "oai_proj"
    (proj_dir / "patches").mkdir(parents=True)
    (proj_dir / "patches" / "iut-lean4341.patch").write_text("--- a/Iut/Basic.lean\n+++ b/Iut/Basic.lean\n", encoding="utf-8")

    pkg_cache = tmp_path / "pkg-cache"
    iut_rev = "d9465c111ec4073709f67e9fccec7e3eb374a816"
    iut_url_manifest = "https://github.com/lana-agents/iut.git"
    iut_ck = f"iut__{iut_rev[:16]}_{hashlib.sha256(_normalize_git_cache_url(iut_url_manifest).encode('utf-8')).hexdigest()[:8]}"
    iut_cache = pkg_cache / iut_ck
    (iut_cache / "Iut").mkdir(parents=True)
    (iut_cache / "Iut" / "Basic.lean").write_text("-- original\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet"], cwd=str(iut_cache), check=True)
    # Deliberately store origin without `.git` in cache to verify exact manifest URL restoration
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/lana-agents/iut"], cwd=str(iut_cache), check=True)
    (iut_cache / ".gigalean_ready").write_text(f"{iut_rev}\n", encoding="utf-8")

    hammer_rev = "7837bca6f664176a" + "0" * 24
    hammer_url = "https://github.com/JOSHCLUNE/LeanHammer.git"
    hammer_ck = f"Hammer__{hammer_rev[:16]}_{hashlib.sha256(_normalize_git_cache_url(hammer_url).encode('utf-8')).hexdigest()[:8]}"
    hammer_cache = pkg_cache / hammer_ck
    (hammer_cache / "HammerCore" / "Src").mkdir(parents=True)
    (hammer_cache / "HammerCore" / "lakefile.toml").write_text('name = "HammerCore"\n', encoding="utf-8")
    (hammer_cache / "HammerCore" / "Src" / "Core.lean").write_text("def core := 1\n", encoding="utf-8")
    (hammer_cache / ".gigalean_ready").write_text(f"{hammer_rev}\n", encoding="utf-8")

    _make_manifest(
        proj_dir,
        [
            {"name": "«iut»", "type": "git", "url": iut_url_manifest, "rev": iut_rev, "subDir": None},
            {"name": "Hammer", "type": "git", "url": hammer_url, "rev": hammer_rev, "subDir": None},
        ],
    )

    res = prefetch_manifest_packages(proj_dir, proj_dir, pkg_cache_dir=pkg_cache, link_mode="symlink_src")
    assert res["cached_git"] == 2

    # 1. Patched `iut` must be a real writable copy (no symlinks) with exact manifest origin URL
    dst_iut = proj_dir / ".lake" / "packages" / "iut"
    assert (dst_iut / "Iut").is_dir() and not (dst_iut / "Iut").is_symlink()
    assert not (dst_iut / "Iut" / "Basic.lean").is_symlink()
    (dst_iut / "Iut" / "Basic.lean").write_text("-- patched\n", encoding="utf-8")
    assert (iut_cache / "Iut" / "Basic.lean").read_text(encoding="utf-8") == "-- original\n"
    got_origin = subprocess.run(
        ["git", "-C", str(dst_iut), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert got_origin == iut_url_manifest

    # 2. Unpatched `Hammer` with nested sub-package `HammerCore` gets a real writable `HammerCore/.lake`
    dst_hc = proj_dir / ".lake" / "packages" / "Hammer" / "HammerCore"
    assert dst_hc.is_dir() and not dst_hc.is_symlink()
    assert (dst_hc / ".lake").is_dir() and not (dst_hc / ".lake").is_symlink()
    assert (dst_hc / "Src").is_symlink()


def test_v10_capital_patches_dir_replaces_symlinked_pool_pkg(tmp_path: Path) -> None:
    import hashlib
    from gigalean.t0_pools import _normalize_git_cache_url

    proj_dir = tmp_path / "omega_codex"
    (proj_dir / "Patches").mkdir(parents=True)
    (proj_dir / "Patches" / "cslib-lean4341.patch").write_text("--- a/Cslib.lean\n+++ b/Cslib.lean\n", encoding="utf-8")

    # Pre-seed `.lake/packages/cslib` as a symlink into a read-only pool at the EXACT same rev
    ro_pool_cslib = tmp_path / "ro_pool_cslib"
    cslib_rev = "22b39634cb3d" + "0" * 28
    (ro_pool_cslib / ".git").mkdir(parents=True)
    (ro_pool_cslib / ".git" / "HEAD").write_text(f"{cslib_rev}\n", encoding="utf-8")
    (ro_pool_cslib / "Cslib.lean").write_text("-- pool\n", encoding="utf-8")
    (proj_dir / ".lake" / "packages").mkdir(parents=True)
    (proj_dir / ".lake" / "packages" / "cslib").symlink_to(ro_pool_cslib)

    pkg_cache = tmp_path / "pkg-cache"
    cslib_url = "https://github.com/leanprover/cslib.git"
    ck = f"cslib__{cslib_rev[:16]}_{hashlib.sha256(_normalize_git_cache_url(cslib_url).encode('utf-8')).hexdigest()[:8]}"
    c_dir = pkg_cache / ck
    (c_dir / ".git").mkdir(parents=True)
    (c_dir / ".git" / "HEAD").write_text(f"{cslib_rev}\n", encoding="utf-8")
    (c_dir / "Cslib.lean").write_text("-- fresh writable\n", encoding="utf-8")
    (c_dir / ".gigalean_ready").write_text(f"{cslib_rev}\n", encoding="utf-8")

    _make_manifest(
        proj_dir,
        [{"name": "cslib", "type": "git", "url": cslib_url, "rev": cslib_rev, "subDir": None}],
    )
    res = prefetch_manifest_packages(proj_dir, proj_dir, pkg_cache_dir=pkg_cache, link_mode="symlink_src")
    assert res["cached_git"] == 1
    dst_cslib = proj_dir / ".lake" / "packages" / "cslib"
    assert dst_cslib.is_dir() and not dst_cslib.is_symlink()
    assert not (dst_cslib / "Cslib.lean").is_symlink()
    assert (dst_cslib / "Cslib.lean").read_text(encoding="utf-8") == "-- fresh writable\n"


def test_v10_kernel_audit_guillemets_and_old_lean_script() -> None:
    from gigalean.t0_corpus import _parse_kernel_audit_output, _render_kernel_audit_script

    parsed = _parse_kernel_audit_output(
        "OK|«2008».Putnam2008A1|decls=3|axioms=propext,Classical.choice|unsafe=|imports=Mathlib,«2008».Common\n"
        "ERR|«2024».Bad|duplicate decl\n"
    )
    assert "2008.Putnam2008A1" in parsed
    assert parsed["2008.Putnam2008A1"]["ok"] is True
    assert parsed["2008.Putnam2008A1"]["imports"] == ["Mathlib", "2008.Common"]
    assert "2024.Bad" in parsed and parsed["2024.Bad"]["ok"] is False

    old_script = _render_kernel_audit_script("leanprover/lean4:v4.8.0")
    assert "getUsedConstantsAsSet" not in old_script
    assert "cinfo.type.getUsedConstants" in old_script
    new_script = _render_kernel_audit_script("leanprover/lean4:v4.36.0")
    assert "cinfo.getUsedConstantsAsSet.toList" in new_script


def test_v10_dep_cache_cross_manifest_mathlib_rev_sharing_and_isolation(tmp_path: Path) -> None:
    dep_cache = tmp_path / "dep-cache"
    tc = "leanprover/lean4:v4.36.0"
    mrev_a = "fc4f59e577fe" + "0" * 28
    mrev_b = "111111111111" + "0" * 28
    tau_rev = "d91980bdc255" + "0" * 28
    tau_url = "https://github.com/TauCetiProject/TauCeti"

    p1 = tmp_path / "paper1"
    (p1 / ".lake" / "packages" / "TauCeti").mkdir(parents=True)
    _make_manifest(p1, [{"name": "TauCeti", "type": "git", "url": tau_url, "rev": tau_rev}])
    descs1, _ = seed_dep_build_cache(
        p1,
        lean_toolchain=tc,
        manifest_deps_hash="manifest_hash_paper1",
        mathlib_rev=mrev_a,
        dep_cache_dir=dep_cache,
        gcs_cache_uri="",
    )
    lib1 = p1 / ".lake" / "packages" / "TauCeti" / ".lake" / "build" / "lib" / "lean" / "TauCeti"
    lib1.mkdir(parents=True)
    (lib1 / "A.olean").write_bytes(b"OLEAN_A")
    (lib1 / "A.trace").write_text('{"depHash":"1"}', encoding="utf-8")
    assert harvest_dep_build_cache(descs1)["harvested_modules"] == 1
    # Ensure no `.tmp_*` files were left inside `build/`
    assert not list((Path(descs1[0]["cache_dir"]) / "build").rglob(".tmp_*"))

    # Different root manifest_deps_hash, SAME mathlib_rev -> MUST HIT!
    p2 = tmp_path / "conjecture_repo"
    (p2 / ".lake" / "packages" / "TauCeti").mkdir(parents=True)
    _make_manifest(p2, [{"name": "TauCeti", "type": "git", "url": tau_url, "rev": tau_rev}])
    _, stats2 = seed_dep_build_cache(
        p2,
        lean_toolchain=tc,
        manifest_deps_hash="manifest_hash_conjecture_different",
        mathlib_rev=mrev_a,
        dep_cache_dir=dep_cache,
        gcs_cache_uri="",
    )
    assert stats2["seeded_modules"] == 1

    # Different mathlib_rev -> MUST BE ISOLATED (0 hits)!
    p3 = tmp_path / "other_mathlib"
    (p3 / ".lake" / "packages" / "TauCeti").mkdir(parents=True)
    _make_manifest(p3, [{"name": "TauCeti", "type": "git", "url": tau_url, "rev": tau_rev}])
    _, stats3 = seed_dep_build_cache(
        p3,
        lean_toolchain=tc,
        manifest_deps_hash="manifest_hash_paper1",
        mathlib_rev=mrev_b,
        dep_cache_dir=dep_cache,
        gcs_cache_uri="",
    )
    assert stats3["seeded_modules"] == 0


def test_v10_dep_cache_gcs_monotonic_merge_and_cas(tmp_path: Path) -> None:
    import subprocess
    from gigalean.t0_pools import (
        _validate_and_clean_dep_cache_tree,
        restore_dep_build_cache_from_gcs,
        upload_dep_build_cache_to_gcs,
    )

    # 1. Symlink rejection in archive validation
    bad_stage = tmp_path / "bad_stage"
    (bad_stage / "build" / "lib").mkdir(parents=True)
    (bad_stage / "build" / "lib" / "Evil.olean").symlink_to("/etc/passwd")
    ok_bad, err_bad, _ = _validate_and_clean_dep_cache_tree(bad_stage)
    assert not ok_bad and "symlink rejected" in err_bad

    # 2. Fake GCS object store supporting generation CAS + merge-before-upload
    gcs_store: dict[str, tuple[str, bytes]] = {}
    gen_counter = {"n": 100}

    def _mk_cache_dir(root: Path, mods: list[str]) -> Path:
        cdir = root / "leanprover_lean4_v4.36.0__fc4f59e577fe__TauCeti__d91980bdc255__abcdef012345"
        lib = cdir / "build" / "lib" / "lean" / "TauCeti"
        lib.mkdir(parents=True, exist_ok=True)
        for m in mods:
            (lib / f"{m}.olean").write_bytes(f"OLEAN_{m}".encode("utf-8"))
            (lib / f"{m}.trace").write_text('{"depHash":"ok"}', encoding="utf-8")
        return cdir

    # Seed remote GCS with archive containing ModA + ModB at generation "101"
    vm_remote = _mk_cache_dir(tmp_path / "vm_remote", ["ModA", "ModB"])
    remote_tar = tmp_path / "remote.tar.gz"
    subprocess.run(["tar", "-czf", str(remote_tar), "-C", str(vm_remote), "build"], check=True)
    uri_base = "gs://test-bucket/pools"
    obj_uri = f"{uri_base}/dep-cache/v1/linux-x86_64/{vm_remote.name}.tar.gz"
    meta_uri = f"{uri_base}/dep-cache/v1/linux-x86_64/{vm_remote.name}.meta.json"
    gcs_store[obj_uri] = ("101", remote_tar.read_bytes())
    gcs_store[meta_uri] = ("102", json.dumps({"module_count": 2}).encode("utf-8"))

    real_run = subprocess.run

    def fake_run(cmd, **_kwargs):
        if cmd[0] == "/fake/gcloud":
            if cmd[1:4] == ["storage", "objects", "describe"]:
                uri = cmd[4]
                if uri in gcs_store:
                    return subprocess.CompletedProcess(cmd, 0, stdout=gcs_store[uri][0] + "\n", stderr="")
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="404 not found")
            if cmd[1:3] == ["storage", "cat"]:
                uri = cmd[3]
                if uri in gcs_store:
                    return subprocess.CompletedProcess(cmd, 0, stdout=gcs_store[uri][1].decode("utf-8"), stderr="")
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="404 not found")
            if cmd[1:3] == ["storage", "cp"]:
                args = cmd[3:]
                if_gen = None
                if args[0].startswith("--if-generation-match="):
                    if_gen = args[0].split("=", 1)[1]
                    args = args[1:]
                src, dst = args[0], args[1]
                if src.startswith("gs://"):
                    if src not in gcs_store:
                        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="404 not found")
                    Path(dst).write_bytes(gcs_store[src][1])
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                cur_gen = gcs_store[dst][0] if dst in gcs_store else "0"
                if if_gen is not None and if_gen != cur_gen:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="412 PreconditionFailed")
                gen_counter["n"] += 1
                gcs_store[dst] = (str(gen_counter["n"]), Path(src).read_bytes())
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return real_run(cmd, **_kwargs)

    # Local VM has ModB + ModC + ModD -> sync MUST merge ModA first, then upload union {ModA, ModB, ModC, ModD} (4 mods)!
    vm_local = _mk_cache_dir(tmp_path / "vm_local", ["ModB", "ModC", "ModD"])
    with (
        patch("gigalean.t0_pools._find_gcs_cli", return_value=("gcloud", "/fake/gcloud")),
        patch("gigalean.t0_pools.shutil.which", return_value=None),
        patch("gigalean.t0_pools.subprocess.run", side_effect=fake_run),
    ):
        ul = upload_dep_build_cache_to_gcs(
            vm_local,
            gcs_cache_uri=uri_base,
            min_modules=2,
            min_growth_modules=1,
            platform_tag="linux-x86_64",
        )
        assert ul["ok"] is True
        assert ul["uploaded"] is True
        assert ul["merged_from_remote"] == 1
        assert ul["local_modules"] == 4
        assert (vm_local / "build" / "lib" / "lean" / "TauCeti" / "ModA.olean").is_file()

        # Fresh VM restores all 4 merged modules from GCS
        vm_fresh = tmp_path / "vm_fresh" / vm_remote.name
        dl = restore_dep_build_cache_from_gcs(
            vm_fresh,
            gcs_cache_uri=uri_base,
            platform_tag="linux-x86_64",
        )
        assert dl["hit"] is True
        assert dl["local_modules"] == 4
        for m in ("ModA", "ModB", "ModC", "ModD"):
            assert (vm_fresh / "build" / "lib" / "lean" / "TauCeti" / f"{m}.olean").is_file()


def test_fetch_remote_queue_retries_transient_errors_and_covering_indexes(tmp_path: Path) -> None:
    import io
    import json
    import sqlite3
    import urllib.error

    from gigalean.t0_corpus import init_t0_receipts_db
    from gigalean.t3_audit import init_t3_audit_db
    import scripts.run_t0_corpus_worker as worker_mod

    # 1. Covering indexes created cleanly in both schemas
    t3_db = init_t3_audit_db(tmp_path / "t3.db")
    t0_db = init_t0_receipts_db(tmp_path / "t0.db")
    with sqlite3.connect(str(t3_db)) as c3:
        idx3 = {r[0] for r in c3.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    assert "idx_file_t3_cone_cover" in idx3
    with sqlite3.connect(str(t0_db)) as c0:
        idx0 = {r[0] for r in c0.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    assert "idx_t0_cone_status_cone" in idx0

    # 2. _fetch_remote_queue retries TimeoutError + HTTP 503 and returns payload on 3rd try
    class _FakeResp:
        def __init__(self, payload: dict) -> None:
            self._data = json.dumps(payload).encode("utf-8")

        def read(self) -> bytes:
            return self._data

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    calls = {"n": 0}

    def fake_urlopen(_req, timeout=None):
        calls["n"] += 1
        assert timeout == 90.0
        if calls["n"] == 1:
            raise TimeoutError("The read operation timed out")
        if calls["n"] == 2:
            raise urllib.error.HTTPError("https://api.gigalean.org/api/v1/t0/queue", 503, "Busy", {}, io.BytesIO(b""))
        return _FakeResp({"queue": [{"repo": "org/demo", "project_root": "."}]})

    with (
        patch.object(worker_mod.urllib.request, "urlopen", side_effect=fake_urlopen),
        patch.object(worker_mod.time, "sleep", return_value=None),
    ):
        q = worker_mod._fetch_remote_queue("https://api.gigalean.org", limit=5)
    assert calls["n"] == 3
    assert q == [{"repo": "org/demo", "project_root": "."}]


def test_monorepo_parent_packages_dir_resolution_and_seeding(tmp_path: Path) -> None:
    import json
    from gigalean.t0_pools import (
        describe_cacheable_dep_packages,
        prefetch_manifest_packages,
        resolve_project_packages_dir,
        seed_workspace_from_pool,
    )

    repo_root = tmp_path / "monorepo"
    proj_dir = repo_root / "papers" / "2301.00246"
    lib_dir = repo_root / "lib"
    proj_dir.mkdir(parents=True)
    (lib_dir / ".lake" / "build").mkdir(parents=True)
    (lib_dir / ".lake" / "build" / "forged.olean").write_bytes(b"forged")
    (lib_dir / "Topcomb.lean").write_text("-- lib\n", encoding="utf-8")

    tau_rev = "d91980bdc255e6e50506be147ad9bcb88eb9fcc0"
    (proj_dir / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.3.0",
                "packagesDir": "../../.lake/packages",
                "packages": [
                    {"type": "path", "name": "topcomb", "dir": "../../lib"},
                    {
                        "type": "git",
                        "name": "TauCeti",
                        "url": "https://github.com/TauCetiProject/TauCeti",
                        "rev": tau_rev,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    # Resolves safely inside repo_root
    resolved = resolve_project_packages_dir(proj_dir, repo_root=repo_root)
    assert resolved == (repo_root / ".lake" / "packages").resolve()

    # Rejects escape outside repo_root
    escape_proj = repo_root / "bad"
    escape_proj.mkdir()
    (escape_proj / "lake-manifest.json").write_text(
        json.dumps({"packagesDir": "../../../../outside"}), encoding="utf-8"
    )
    assert resolve_project_packages_dir(escape_proj, repo_root=repo_root) == (escape_proj / ".lake" / "packages").resolve()

    # Mathlib pool seeding honors shared packagesDir
    pool_dir = tmp_path / "mathlib_pool"
    (pool_dir / ".lake" / "packages" / "aesop").mkdir(parents=True)
    (pool_dir / "Mathlib.lean").write_text("-- m\n", encoding="utf-8")
    seed_workspace_from_pool(pool_dir, proj_dir, mode="symlink", repo_root=repo_root)
    assert (repo_root / ".lake" / "packages" / "mathlib").is_dir()
    assert (repo_root / ".lake" / "packages" / "aesop").is_dir()

    # Prefetch populates git dep in shared packagesDir & cleans sibling path dep's forged build
    import hashlib
    from gigalean.t0_pools import _normalize_git_cache_url

    pkg_cache = tmp_path / "pkg-cache"
    ck = f"TauCeti__{tau_rev[:16]}_{hashlib.sha256(_normalize_git_cache_url('https://github.com/TauCetiProject/TauCeti').encode('utf-8')).hexdigest()[:8]}"
    cached_tau = pkg_cache / ck
    (cached_tau / "TauCeti").mkdir(parents=True)
    (cached_tau / "TauCeti" / "A.lean").write_text("-- tau\n", encoding="utf-8")
    (cached_tau / ".gigalean_ready").write_text(f"{tau_rev}\n", encoding="utf-8")

    pref = prefetch_manifest_packages(proj_dir, repo_root, pkg_cache_dir=pkg_cache, link_mode="symlink_src")
    assert pref["cached_git"] == 1
    assert (repo_root / ".lake" / "packages" / "TauCeti").is_dir()
    # Forged sibling build cleaned fail-closed, without copying ../../lib into packagesDir
    assert not (lib_dir / ".lake" / "build").exists()
    assert not (repo_root / ".lake" / "packages" / "topcomb").exists()

    # Dep-build-cache discovery finds TauCeti in shared packagesDir
    descs = describe_cacheable_dep_packages(
        proj_dir,
        lean_toolchain="leanprover/lean4:v4.36.0",
        manifest_deps_hash="abc123",
        dep_cache_dir=tmp_path / "dep-cache",
        mathlib_rev="fc4f59e577feb1a4956671bc04ac18aaaf8cd842",
        repo_root=repo_root,
    )
    assert [d["name"] for d in descs] == ["TauCeti"]


def test_fast_strip_comments_and_parallel_t3_audit_equivalence(tmp_path: Path, monkeypatch) -> None:
    import random
    from gigalean.t3_audit import _strip_comments_and_strings, audit_repo_directory
    from scripts.gcp_t0_spot_fleet import SPOT_MACHINE_CATALOG

    assert "c2-standard-60" in SPOT_MACHINE_CATALOG
    assert SPOT_MACHINE_CATALOG["c2-standard-60"]["vcpus"] == 60

    # Reference char-by-char implementation to guarantee 100% bit-for-bit equivalence.
    def _ref_strip(text: str) -> list[str]:
        if not text:
            return []
        out_lines: list[str] = []
        cur: list[str] = []
        n = len(text)
        i = 0
        block_depth = 0
        in_str = False
        raw_hashes = 0
        while i < n:
            ch = text[i]
            if ch == "\n":
                out_lines.append("".join(cur))
                cur = []
                i += 1
                continue
            if ch == "\r":
                i += 1
                continue
            if block_depth > 0:
                if ch == "/" and i + 1 < n and text[i + 1] == "-":
                    block_depth += 1
                    cur.append("  ")
                    i += 2
                elif ch == "-" and i + 1 < n and text[i + 1] == "/":
                    block_depth -= 1
                    cur.append("  ")
                    i += 2
                else:
                    cur.append(" ")
                    i += 1
                continue
            if raw_hashes > 0:
                if ch == '"' and text[i + 1 : i + 1 + raw_hashes] == "#" * raw_hashes:
                    cur.append(" " * (1 + raw_hashes))
                    i += 1 + raw_hashes
                    raw_hashes = 0
                else:
                    cur.append(" ")
                    i += 1
                continue
            if in_str:
                if ch == "\\":
                    cur.append(" ")
                    if i + 1 < n and text[i + 1] not in ("\n", "\r"):
                        cur.append(" ")
                        i += 2
                    else:
                        i += 1
                elif ch == '"':
                    in_str = False
                    cur.append(" ")
                    i += 1
                else:
                    cur.append(" ")
                    i += 1
                continue
            if ch == "/" and i + 1 < n and text[i + 1] == "-":
                block_depth = 1
                cur.append("  ")
                i += 2
                continue
            if ch == "-" and i + 1 < n and text[i + 1] == "-":
                while i < n and text[i] not in ("\n", "\r"):
                    i += 1
                continue
            if ch == "«":
                end = text.find("»", i + 1)
                if end != -1 and "\n" not in text[i:end]:
                    cur.append(text[i : end + 1])
                    i = end + 1
                    continue
            if ch == "'":
                if i + 2 < n and text[i + 1] not in ("\\", "\n", "\r") and text[i + 2] == "'":
                    cur.append(text[i : i + 3])
                    i += 3
                    continue
                if i + 3 < n and text[i + 1] == "\\" and text[i + 2] not in ("\n", "\r") and text[i + 3] == "'":
                    cur.append(text[i : i + 4])
                    i += 4
                    continue
            if ch == "r" and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in ("_", "'"))):
                j = i + 1
                while j < n and text[j] == "#":
                    j += 1
                if j > i + 1 and j < n and text[j] == '"':
                    raw_hashes = j - (i + 1)
                    cur.append(" " * (j - i + 1))
                    i = j + 1
                    continue
            if ch == '"':
                in_str = True
                cur.append(" ")
                i += 1
                continue
            cur.append(ch)
            i += 1
        if cur:
            out_lines.append("".join(cur))
        return out_lines

    cases = [
        "",
        "theorem t : True := trivial\n",
        "/- outer /- inner \"sorry\" -/ still comment -/ theorem a : True := trivial -- sorry\r\n",
        'def s := "escaped \\" quote \\\\\nnext line sorry" -- tail\r\n',
        'def raw1 := r##"contains "# and "sorry"\nline2"## + foor#"real string sorry"\n',
        "def ch1 := '\"' ; def ch2 := '\\\"' ; def «sorry \"/-» := 1\n",
        "def unclosed_guil := «abc\ndef» \"str\" /- unclosed",
        "def cr_only := 1\r-- comment\r\ntheorem ok : 1 = 1 := rfl",
    ]
    rng = random.Random(42)
    tokens = ["/-", "-/", "--", '"', "\\", "'", "«", "»", "r#", 'r##"', '"##', '"#', "foor#", "\n", "\r\n", "sorry", " ", "x"]
    for _ in range(150):
        cases.append("".join(rng.choices(tokens, k=rng.randint(1, 60))))

    for idx, sample in enumerate(cases):
        assert _strip_comments_and_strings(sample) == _ref_strip(sample), f"mismatch on case {idx}: {sample!r}"

    # Verify parallel vs serial audit_repo_directory produce bit-for-bit identical results.
    repo = tmp_path / "mini_mega"
    (repo / "Lib").mkdir(parents=True)
    (repo / "lean-toolchain").write_text("leanprover/lean4:v4.36.0\n", encoding="utf-8")
    (repo / "lakefile.toml").write_text('name = "mini"\n[[lean_lib]]\nname = "Lib"\n', encoding="utf-8")
    for k in range(24):
        imp = f"import Lib.M{k - 1}\n" if k > 0 else ""
        (repo / "Lib" / f"M{k}.lean").write_text(f"{imp}theorem t{k} : True := trivial\n", encoding="utf-8")

    monkeypatch.setenv("GIGALEAN_T3_PARALLEL", "0")
    serial = audit_repo_directory(repo, full_name="org/mini_mega")
    monkeypatch.setenv("GIGALEAN_T3_PARALLEL", "1")
    monkeypatch.setenv("GIGALEAN_T3_PARALLEL_MIN_FILES", "4")
    parallel = audit_repo_directory(repo, full_name="org/mini_mega")
    serial.pop("audited_at_utc", None)
    parallel.pop("audited_at_utc", None)
    assert parallel == serial
    assert len(parallel["files"]) == 24


def test_keep_parent_paths_in_place_preserves_manifest_and_cleans_builds(tmp_path: Path) -> None:
    import json
    from gigalean.t0_pools import prefetch_manifest_packages

    repo_root = tmp_path / "code_verification"
    proj_dir = repo_root / "formal" / "Bridge"
    spec_dir = repo_root / "formal" / "Spec"
    proj_dir.mkdir(parents=True)
    (spec_dir / ".lake" / "build").mkdir(parents=True)
    (spec_dir / ".lake" / "build" / "forged.olean").write_bytes(b"forged")
    (spec_dir / "build").mkdir(parents=True)
    (spec_dir / "build" / "legacy.olean").write_bytes(b"forged")

    manifest_raw = json.dumps(
        {
            "version": "1.3.0",
            "packagesDir": ".lake/packages",
            "packages": [{"type": "path", "name": "spec", "dir": "../Spec"}],
        }
    )
    (proj_dir / "lake-manifest.json").write_text(manifest_raw, encoding="utf-8")

    summary = prefetch_manifest_packages(
        proj_dir,
        repo_root,
        pkg_cache_dir=tmp_path / "pkg-cache",
        keep_parent_paths_in_place=True,
    )
    assert summary["materialized_path"] == 0
    assert summary["skipped"] == 1
    assert not (proj_dir / ".lake" / "packages" / "spec").exists()
    assert not (spec_dir / ".lake" / "build").exists()
    assert not (spec_dir / "build").exists()
    assert json.loads((proj_dir / "lake-manifest.json").read_text(encoding="utf-8"))["packages"][0]["dir"] == "../Spec"


def test_symlink_pkg_with_writable_lake_handles_depth2_and_depth3_nested_subpackages(tmp_path: Path) -> None:
    from gigalean.t0_pools import _symlink_pkg_with_writable_lake

    src_pkg = tmp_path / "pkg-cache" / "IsaWitness__abcdef1234567890_12345678"
    (src_pkg / "model" / "runtime" / "Src").mkdir(parents=True)
    (src_pkg / "model" / "runtime" / "lakefile.toml").write_text('name = "runtime"\n', encoding="utf-8")
    (src_pkg / "model" / "runtime" / "Src" / "Lib.lean").write_text("def x := 1\n", encoding="utf-8")
    (src_pkg / "model" / "docs").mkdir(parents=True)
    (src_pkg / "model" / "docs" / "README.md").write_text("docs\n", encoding="utf-8")
    (src_pkg / "top_assets").mkdir(parents=True)
    (src_pkg / "top_assets" / "a.txt").write_text("ok\n", encoding="utf-8")

    dst_pkg = tmp_path / "workspace" / ".lake" / "packages" / "IsaWitness"
    _symlink_pkg_with_writable_lake(src_pkg, dst_pkg)

    # Ancestor `model` and nested subpackage `model/runtime` must be real writable dirs with `.lake/`
    assert (dst_pkg / "model").is_dir() and not (dst_pkg / "model").is_symlink()
    assert (dst_pkg / "model" / "runtime").is_dir() and not (dst_pkg / "model" / "runtime").is_symlink()
    assert (dst_pkg / "model" / "runtime" / ".lake").is_dir()
    assert not (dst_pkg / "model" / "runtime" / ".lake").is_symlink()
    # Unrelated sibling dirs stay zero-copy symlinks
    assert (dst_pkg / "top_assets").is_symlink()
    assert (dst_pkg / "model" / "docs").is_symlink()
    assert (dst_pkg / "model" / "runtime" / "Src").is_symlink()
    # Writing into nested `.lake/` never touches `src_pkg`
    (dst_pkg / "model" / "runtime" / ".lake" / "config.trace").write_text("ok\n", encoding="utf-8")
    assert not (src_pkg / "model" / "runtime" / ".lake").exists()


def test_materialize_writable_package_builds_copies_without_mutating_pool(tmp_path: Path) -> None:
    from gigalean.t0_pools import materialize_writable_package_builds, synthesize_mathlib_manifest

    pool_dir = tmp_path / "pool"
    for pkg in ("importGraph", "batteries", "customPkg"):
        b = pool_dir / ".lake" / "packages" / pkg / ".lake" / "build" / "lib" / "lean" / pkg
        b.mkdir(parents=True)
        (b / "Mod.olean").write_bytes(f"pool-{pkg}".encode("utf-8"))
        (b / "Mod.trace").write_text("orig-trace", encoding="utf-8")
    ml_b = pool_dir / ".lake" / "build" / "lib" / "lean" / "Mathlib"
    ml_b.mkdir(parents=True)
    (ml_b / "Init.olean").write_bytes(b"pool-mathlib")
    (pool_dir / "lake-manifest.json").write_text(
        json.dumps({"version": "1.1.0", "packagesDir": ".lake/packages", "packages": []}),
        encoding="utf-8",
    )

    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    seed_workspace_from_pool(pool_dir, proj_dir, mode="symlink")

    cust_build = proj_dir / ".lake" / "packages" / "customPkg" / ".lake" / "build"
    ig_build = proj_dir / ".lake" / "packages" / "importGraph" / ".lake" / "build"
    bat_build = proj_dir / ".lake" / "packages" / "batteries" / ".lake" / "build"
    ml_build = proj_dir / ".lake" / "packages" / "mathlib" / ".lake" / "build"
    assert cust_build.is_symlink() and ig_build.is_symlink() and bat_build.is_symlink() and ml_build.is_symlink()

    # Targeted EROFS on a non-core package materializes ONLY that package
    err_cust = (
        "error: .lake/packages/customPkg/.lake/build/lib/lean/customPkg/Mod.trace: "
        "read-only file system (error code: 30)"
    )
    mat0 = materialize_writable_package_builds(proj_dir, err_text=err_cust)
    assert mat0 == ["customPkg"]
    assert cust_build.is_dir() and not cust_build.is_symlink()
    assert ig_build.is_symlink() and bat_build.is_symlink() and ml_build.is_symlink()

    # Targeted EROFS on a core Mathlib pool subpackage (`importGraph`) batch-materializes all remaining
    # tiny core non-`mathlib` pool packages (`importGraph` + `batteries`) in one retry, keeping `mathlib` symlinked!
    err_ig = (
        "error: .lake/packages/importGraph/.lake/build/lib/lean/ImportGraph/Widget.trace: "
        "read-only file system (error code: 30)"
    )
    mat1 = materialize_writable_package_builds(proj_dir, err_text=err_ig)
    assert mat1 == ["importGraph", "batteries"]
    assert ig_build.is_dir() and not ig_build.is_symlink()
    assert bat_build.is_dir() and not bat_build.is_symlink()
    assert ml_build.is_symlink()

    # Verify independent inode copy (writing workspace copy MUST NOT mutate shared pool!)
    ws_trace = ig_build / "lib" / "lean" / "importGraph" / "Mod.trace"
    pool_trace = pool_dir / ".lake" / "packages" / "importGraph" / ".lake" / "build" / "lib" / "lean" / "importGraph" / "Mod.trace"
    assert ws_trace.stat().st_ino != pool_trace.stat().st_ino
    ws_trace.write_text("rebuilt-trace", encoding="utf-8")
    assert pool_trace.read_text(encoding="utf-8") == "orig-trace"

    # Resolved pool realpath in error text targets `mathlib`
    mat3 = materialize_writable_package_builds(proj_dir, err_text=f"error: {pool_dir}/.lake/build/lib/lean/Mathlib/Init.trace: read-only file system")
    assert mat3 == ["mathlib"]
    assert ml_build.is_dir() and not ml_build.is_symlink()

    # `synthesize_mathlib_manifest` honors monorepo parent `packagesDir` from `lakefile.toml`
    mono_repo = tmp_path / "mono"
    sub_proj = mono_repo / "notes" / "000126" / "lean"
    sub_proj.mkdir(parents=True)
    (sub_proj / "lakefile.toml").write_text(
        'name = "paper"\npackagesDir = "../../000017/.lake/packages"\n',
        encoding="utf-8",
    )
    assert synthesize_mathlib_manifest(pool_dir, sub_proj, mathlib_rev="a" * 40, repo_root=mono_repo)
    syn_doc = json.loads((sub_proj / "lake-manifest.json").read_text(encoding="utf-8"))
    assert syn_doc["packagesDir"] == "../../000017/.lake/packages"


def test_lane2_rofs_retry_recovers_non_chunked_and_chunked_builds(tmp_path: Path) -> None:
    import subprocess
    from gigalean.t0_corpus import verify_lake_project_t0

    pool_dir = tmp_path / "pool"
    ig_b = pool_dir / ".lake" / "packages" / "importGraph" / ".lake" / "build" / "lib" / "lean" / "ImportGraph"
    ig_b.mkdir(parents=True)
    (ig_b / "Widget.trace").write_text("pool-trace", encoding="utf-8")
    (pool_dir / ".lake" / "build" / "lib" / "lean").mkdir(parents=True)

    for label, chunk_sz in (("non_chunked", 100), ("chunked", 1)):
        repo_dir = tmp_path / f"repo_{label}"
        (repo_dir / "Demo").mkdir(parents=True)
        (repo_dir / "lean-toolchain").write_text("leanprover/lean4:v4.36.0\n", encoding="utf-8")
        (repo_dir / "lakefile.toml").write_text(
            'name = "demo"\n[[require]]\nname = "mathlib"\n[[lean_lib]]\nname = "Demo"\n',
            encoding="utf-8",
        )
        for mod in ("A", "B"):
            (repo_dir / "Demo" / f"{mod}.lean").write_text(f"theorem t_{mod} : True := trivial\n", encoding="utf-8")

        build_attempts = {"n": 0}

        def fake_bwrap(cmd_args, *, proj_dir, **_kwargs):
            if cmd_args[:2] == ["lake", "build"]:
                build_attempts["n"] += 1
                ig_build_p = Path(proj_dir) / ".lake" / "packages" / "importGraph" / ".lake" / "build"
                if ig_build_p.is_symlink():
                    return subprocess.CompletedProcess(
                        cmd_args,
                        1,
                        stdout="",
                        stderr=(
                            "error: .lake/packages/importGraph/.lake/build/lib/lean/ImportGraph/Widget.trace: "
                            "read-only file system (error code: 30)\n"
                        ),
                    )
                for mod in ("A", "B"):
                    ol = Path(proj_dir) / ".lake" / "build" / "lib" / "lean" / "Demo" / f"{mod}.olean"
                    ol.parent.mkdir(parents=True, exist_ok=True)
                    ol.write_bytes(b"fake-olean")
                return subprocess.CompletedProcess(cmd_args, 0, stdout="ok", stderr="")
            mods = list(cmd_args[5:])
            lines = [f"OK|{m}|decls=1|axioms=propext|unsafe=|imports=" for m in mods]
            return subprocess.CompletedProcess(cmd_args, 0, stdout="\n".join(lines) + "\n", stderr="")

        with (
            patch("gigalean.t0_corpus.discover_installed_toolchains", return_value=["leanprover/lean4:v4.36.0"]),
            patch("gigalean.t0_corpus._has_bwrap", return_value=False),
            patch("gigalean.t0_corpus._run_offline_bwrap_command", side_effect=fake_bwrap),
            patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
            patch("gigalean.t0_pools.find_ready_pool_dir", return_value=None),
            patch("gigalean.t0_pools.find_or_restore_gcs_pool_for_toolchain", return_value=(pool_dir, "a" * 40)),
        ):
            res = verify_lake_project_t0(
                repo_dir,
                full_name=f"org/rofs-{label}",
                project_root="",
                head_sha="d" * 40,
                t0_db_path=tmp_path / f"t0_{label}.db",
                state_dir=tmp_path / f"state_{label}",
                pools_dir=tmp_path / "pools",
                fetch_mathlib_cache=False,
                build_chunk_size=chunk_sz,
            )

        assert res["status"] == "t0_verified", f"{label} failed: {res}"
        assert res["files_verified"] == 2
        assert build_attempts["n"] >= 2
        assert (ig_b / "Widget.trace").read_text(encoding="utf-8") == "pool-trace"
