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
