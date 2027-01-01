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
