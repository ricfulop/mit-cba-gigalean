"""Tests for PR B: broken external mathlib path rewriting, 1-hop path-dep mathlib_rev, and pinned HTTPS git submodules."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from gigalean.t0_corpus import (
    _resolve_in_repo_path_mathlib_rev,
    init_t0_receipts_db,
    verify_lake_project_t0,
)
from gigalean.t0_pools import (
    _extract_lakefile_referenced_submodules,
    _normalize_git_cache_url,
    _parse_gitmodules_https,
    _read_pinned_submodule_rev,
    prefetch_manifest_packages,
    resolve_t0_pkg_cache_dir,
    synthesize_mathlib_manifest,
)
from gigalean.t0_verifier import discover_installed_toolchains


def _seed_pkg_cache(pkg_cache: Path, name: str, url: str, rev: str) -> Path:
    norm_url = _normalize_git_cache_url(url)
    safe_name = name.strip()
    ck = f"{safe_name}__{rev[:16]}_{hashlib.sha256(norm_url.encode('utf-8')).hexdigest()[:8]}"
    cdir = pkg_cache / ck
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / ".gigalean_ready").write_text(f"{rev}\n", encoding="utf-8")
    return cdir


def _init_git_repo_with_gitlinks(repo_dir: Path, gitlinks: list[tuple[str, str]]) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init", "--quiet"], cwd=str(repo_dir), env=env, check=True)
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), env=env, check=True)
    for sub_path, sha in gitlinks:
        (repo_dir / sub_path).mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "update-index", "--add", "--cacheinfo", f"160000,{sha},{sub_path}"],
            cwd=str(repo_dir),
            env=env,
            check=True,
        )
    subprocess.run(["git", "commit", "--quiet", "-m", "init"], cwd=str(repo_dir), env=env, check=True)


def test_parse_gitmodules_https_filters_unsafe_urls_and_paths(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".gitmodules").write_text(
        """
[submodule "vendor/ArkLib"]
\tpath = vendor/ArkLib
\turl = https://github.com/Verified-zkEVM/ArkLib.git
[submodule "vendor/BEEP"]
\tpath = vendor/BEEP
\turl = https://github.com/worldfnd/BEEP.git
[submodule "bad_ssh"]
\tpath = vendor/BadSSH
\turl = git@github.com:org/repo.git
[submodule "bad_file"]
\tpath = vendor/BadFile
\turl = file:///etc/passwd
[submodule "bad_ext"]
\tpath = vendor/BadExt
\turl = ext::sh -c echo pwned
[submodule "bad_escape"]
\tpath = ../outside_repo
\turl = https://github.com/org/escape.git
[submodule "bad_abs"]
\tpath = /tmp/abs_escape
\turl = https://github.com/org/abs.git
""".lstrip(),
        encoding="utf-8",
    )

    parsed = _parse_gitmodules_https(repo)
    assert parsed == {
        "vendor/ArkLib": "https://github.com/Verified-zkEVM/ArkLib.git",
        "vendor/BEEP": "https://github.com/worldfnd/BEEP.git",
    }


def test_broken_external_mathlib_path_rewrite_and_coherent_inherited_revs(tmp_path: Path) -> None:
    # Case 1: Author laptop absolute path in lakefile.lean + lake-manifest.json (shanjiaming/lean-pl-fix style)
    repo1 = tmp_path / "lean_pl_fix"
    repo1.mkdir()
    bad_abs = "/Users/sjm/miniconda3/cache/v4.21.0-rc3/hash/.lake/packages/mathlib"
    (repo1 / "lakefile.lean").write_text(
        f'import Lake\nopen Lake DSL\npackage «newton»\nrequire mathlib from "{bad_abs}"\n',
        encoding="utf-8",
    )
    pool_bat_rev = "1111111111111111111111111111111111111111"
    stale_bat_rev = "2222222222222222222222222222222222222222"
    other_old_rev = "3333333333333333333333333333333333333333"
    other_new_rev = "4444444444444444444444444444444444444444"

    manifest1 = {
        "version": "1.1.0",
        "packagesDir": ".lake/packages",
        "packages": [
            {
                "type": "git",
                "url": "https://github.com/leanprover-community/batteries",
                "rev": stale_bat_rev,
                "name": "batteries",
                "inherited": True,
                "configFile": "lakefile.toml",
            },
            {
                "type": "path",
                "scope": "",
                "name": "mathlib",
                "manifestFile": "lake-manifest.json",
                "inherited": False,
                "dir": bad_abs,
                "configFile": "lakefile.lean",
            },
            {
                "type": "git",
                "url": "https://github.com/org/otherpkg",
                "rev": other_new_rev,
                "name": "otherpkg",
                "inherited": False,
                "configFile": "lakefile.toml",
            },
        ],
    }
    (repo1 / "lake-manifest.json").write_text(json.dumps(manifest1), encoding="utf-8")

    # Pre-seed Mathlib pool packages into .lake/packages (simulating seed_workspace_from_pool)
    dst_pkgs1 = repo1 / ".lake" / "packages"
    (dst_pkgs1 / "mathlib").mkdir(parents=True)
    (dst_pkgs1 / "mathlib" / "lakefile.lean").write_text("import Lake\n", encoding="utf-8")
    (dst_pkgs1 / "batteries" / ".git").mkdir(parents=True)
    (dst_pkgs1 / "batteries" / ".git" / "HEAD").write_text(f"{pool_bat_rev}\n", encoding="utf-8")
    (dst_pkgs1 / "batteries" / "sentinel.olean").write_bytes(b"keep-pool-olean")
    # Non-core mismatching package MUST still be replaced from pkg_cache
    (dst_pkgs1 / "otherpkg" / ".git").mkdir(parents=True)
    (dst_pkgs1 / "otherpkg" / ".git" / "HEAD").write_text(f"{other_old_rev}\n", encoding="utf-8")

    pkg_cache = tmp_path / "pkg_cache"
    c_other = _seed_pkg_cache(pkg_cache, "otherpkg", "https://github.com/org/otherpkg", other_new_rev)
    (c_other / "lakefile.toml").write_text('name = "otherpkg"\n', encoding="utf-8")
    (c_other / "NEW_REV.txt").write_text("fresh\n", encoding="utf-8")

    res1 = prefetch_manifest_packages(repo1, repo1, pkg_cache_dir=pkg_cache, link_mode="symlink_src")
    assert res1["rewritten_external_mathlib"] == 1
    assert res1["cached_git"] == 1

    # Verify lakefile.lean & lake-manifest.json rewritten cleanly
    assert '".lake/packages/mathlib"' in (repo1 / "lakefile.lean").read_text(encoding="utf-8")
    assert bad_abs not in (repo1 / "lakefile.lean").read_text(encoding="utf-8")
    m1_after = json.loads((repo1 / "lake-manifest.json").read_text(encoding="utf-8"))
    by_name1 = {p["name"]: p for p in m1_after["packages"]}
    assert by_name1["mathlib"]["dir"] == ".lake/packages/mathlib"
    assert by_name1["batteries"]["rev"] == pool_bat_rev
    # Seeded batteries .olean preserved (not deleted!)
    assert (dst_pkgs1 / "batteries" / "sentinel.olean").is_file()
    # Non-core otherpkg was properly replaced with pinned other_new_rev
    assert (dst_pkgs1 / "otherpkg" / "NEW_REV.txt").is_file()

    # Case 2: Out-of-repo relative path in nested subproject + lakefile.toml (longfellow-zk/formal style)
    repo2 = tmp_path / "longfellow"
    proj2 = repo2 / "formal"
    proj2.mkdir(parents=True)
    (proj2 / "lakefile.toml").write_text(
        'name = "formal_circuits"\n[[require]]\nname = "mathlib"\npath = "../../mathlib4"\nrev = "v4.31.0"\n',
        encoding="utf-8",
    )
    # Simulate synthesize_mathlib_manifest creating a git manifest before prefetch runs
    fake_pool = tmp_path / "fake_pool"
    fake_pool.mkdir()
    (fake_pool / "lakefile.lean").write_text("import Lake\n", encoding="utf-8")
    (fake_pool / "lake-manifest.json").write_text(
        json.dumps({"version": "1.1.0", "packagesDir": ".lake/packages", "packages": []}),
        encoding="utf-8",
    )
    assert synthesize_mathlib_manifest(fake_pool, proj2, mathlib_rev="a" * 40, repo_root=repo2)
    (proj2 / ".lake" / "packages" / "mathlib").mkdir(parents=True)
    (proj2 / ".lake" / "packages" / "mathlib" / "lakefile.lean").write_text("import Lake\n", encoding="utf-8")

    res2 = prefetch_manifest_packages(
        proj2,
        repo2,
        pkg_cache_dir=pkg_cache,
        link_mode="symlink_src",
        keep_parent_paths_in_place=True,
    )
    assert res2["rewritten_external_mathlib"] == 1
    assert 'path = ".lake/packages/mathlib"' in (proj2 / "lakefile.toml").read_text(encoding="utf-8")
    m2_after = json.loads((proj2 / "lake-manifest.json").read_text(encoding="utf-8"))
    mathlib_e = next(p for p in m2_after["packages"] if p["name"] == "mathlib")
    assert mathlib_e["type"] == "path"
    assert mathlib_e["dir"] == ".lake/packages/mathlib"
    assert "url" not in mathlib_e


def test_resolve_in_repo_path_mathlib_rev_monorepo_sibling_and_packages_dir(tmp_path: Path) -> None:
    repo = tmp_path / "crypto_notes"
    base_note = repo / "notes" / "000017-base"
    base_note.mkdir(parents=True)
    expected_rev = "deadbeef" * 5
    (base_note / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {
                        "type": "git",
                        "name": "mathlib",
                        "url": "https://github.com/leanprover-community/mathlib4",
                        "rev": expected_rev,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # Subproject 1: inherits via shared `packagesDir` in lakefile.toml
    note_a = repo / "notes" / "000126" / "lean"
    note_a.mkdir(parents=True)
    (note_a / "lakefile.toml").write_text(
        'name = "note_a"\npackagesDir = "../../000017-base/.lake/packages"\n',
        encoding="utf-8",
    )
    assert _resolve_in_repo_path_mathlib_rev(note_a, repo) == expected_rev

    # Subproject 2: inherits via 1-hop `[[require]] path = "../../000017-base"`
    note_b = repo / "notes" / "000127" / "lean"
    note_b.mkdir(parents=True)
    (note_b / "lakefile.toml").write_text(
        'name = "note_b"\n[[require]]\nname = "Base"\npath = "../../000017-base"\n',
        encoding="utf-8",
    )
    assert _resolve_in_repo_path_mathlib_rev(note_b, repo) == expected_rev

    # Subproject 3: escaping path outside repo_root MUST NOT be read
    outside = tmp_path / "outside_proj"
    outside.mkdir()
    (outside / "lake-manifest.json").write_text(
        (base_note / "lake-manifest.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    note_esc = repo / "notes" / "000128"
    note_esc.mkdir(parents=True)
    (note_esc / "lakefile.toml").write_text(
        'name = "note_esc"\n[[require]]\nname = "Esc"\npath = "../../../outside_proj"\n',
        encoding="utf-8",
    )
    assert _resolve_in_repo_path_mathlib_rev(note_esc, repo) is None


def test_pinned_https_submodule_prefetch_manifest_and_lakefile_srcdir_only(tmp_path: Path) -> None:
    repo = tmp_path / "fhe_repo"
    repo.mkdir()
    ark_rev = "a1" * 20
    beep_rev = "b2" * 20
    oai_rev = "c3" * 20
    unused_rev = "d4" * 20
    trans_rev = "e5" * 20

    (repo / ".gitmodules").write_text(
        """
[submodule "vendor/ArkLib"]
\tpath = vendor/ArkLib
\turl = https://github.com/Verified-zkEVM/ArkLib.git
[submodule "vendor/BEEP"]
\tpath = vendor/BEEP
\turl = https://github.com/worldfnd/BEEP.git
[submodule "external_refs/openai-math"]
\tpath = external_refs/openai-math
\turl = https://github.com/openai/math.git
[submodule "external_refs/Unused"]
\tpath = external_refs/Unused
\turl = https://github.com/org/Unused.git
""".lstrip(),
        encoding="utf-8",
    )
    (repo / "lakefile.lean").write_text(
        """import Lake
open Lake DSL
package Demo
require Arklib from "vendor/ArkLib"
require OAI from "external_refs" / "openai-math" / "lean"
lean_lib BEEP where
  srcDir := "vendor/BEEP/lean"
""",
        encoding="utf-8",
    )
    (repo / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.3.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {
                        "type": "path",
                        "name": "Arklib",
                        "dir": "vendor/ArkLib",
                        "configFile": "lakefile.toml",
                    },
                    {
                        "type": "path",
                        "name": "OAI",
                        "dir": "external_refs/openai-math/lean",
                        "configFile": "lakefile.toml",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    _init_git_repo_with_gitlinks(
        repo,
        [
            ("vendor/ArkLib", ark_rev),
            ("vendor/BEEP", beep_rev),
            ("external_refs/openai-math", oai_rev),
            ("external_refs/Unused", unused_rev),
        ],
    )

    git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    assert _read_pinned_submodule_rev(repo, "vendor/ArkLib", git_env=git_env) == ark_rev
    assert _read_pinned_submodule_rev(repo, "vendor/BEEP", git_env=git_env) == beep_rev

    gm = _parse_gitmodules_https(repo)
    lf_refs = {sp for sp, _u, _in in _extract_lakefile_referenced_submodules(repo, repo, gm)}
    assert lf_refs == {"vendor/ArkLib", "vendor/BEEP", "external_refs/openai-math"}
    assert "external_refs/Unused" not in lf_refs

    # Pre-seed pkg_cache for all 3 referenced submodules + ArkLib's transitive git dep (NOT Unused!)
    pkg_cache = tmp_path / "pkg_cache"
    c_ark = _seed_pkg_cache(pkg_cache, "ArkLib", "https://github.com/Verified-zkEVM/ArkLib.git", ark_rev)
    (c_ark / "lakefile.toml").write_text('name = "Arklib"\n', encoding="utf-8")
    (c_ark / "Arklib.lean").write_text("def arkVal : Nat := 1\n", encoding="utf-8")
    # Committed forged build artifact that MUST be stripped fail-closed!
    (c_ark / "build" / "lib").mkdir(parents=True)
    (c_ark / "build" / "lib" / "Forged.olean").write_bytes(b"forged")
    (c_ark / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {
                        "type": "git",
                        "name": "CompPoly",
                        "url": "https://github.com/Verified-zkEVM/CompPoly",
                        "rev": trans_rev,
                        "inputRev": trans_rev,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    c_trans = _seed_pkg_cache(pkg_cache, "CompPoly", "https://github.com/Verified-zkEVM/CompPoly", trans_rev)
    (c_trans / "lakefile.toml").write_text('name = "CompPoly"\n', encoding="utf-8")

    c_beep = _seed_pkg_cache(pkg_cache, "BEEP", "https://github.com/worldfnd/BEEP.git", beep_rev)
    (c_beep / "lean").mkdir(parents=True)
    (c_beep / "lean" / "BEEP.lean").write_text("def beepVal : Nat := 2\n", encoding="utf-8")

    c_oai = _seed_pkg_cache(pkg_cache, "openai-math", "https://github.com/openai/math.git", oai_rev)
    (c_oai / "lean").mkdir(parents=True)
    (c_oai / "lean" / "lakefile.toml").write_text('name = "OAI"\n', encoding="utf-8")

    res = prefetch_manifest_packages(repo, repo, pkg_cache_dir=pkg_cache, link_mode="symlink_src")
    assert res["cached_submodules"] == 3
    assert res["fetched_submodules"] == 0
    assert res["transitive_added"] == 1
    assert res["errors"] == []

    # Referenced submodules populated with writable .lake/ and NO forged build dir
    assert (repo / "vendor" / "ArkLib" / "Arklib.lean").is_file()
    assert (repo / "vendor" / "ArkLib" / ".lake").is_dir() and not (repo / "vendor" / "ArkLib" / ".lake").is_symlink()
    assert not (repo / "vendor" / "ArkLib" / "build").exists()
    assert (repo / "vendor" / "BEEP" / "lean" / "BEEP.lean").is_file()
    assert (repo / "external_refs" / "openai-math" / "lean" / ".lake").is_dir()
    assert not (repo / "external_refs" / "openai-math" / "lean" / ".lake").is_symlink()
    # Unreferenced submodule left strictly empty
    assert list((repo / "external_refs" / "Unused").iterdir()) == []
    # Transitive git dep from ArkLib added to root manifest and prefetched
    assert (repo / ".lake" / "packages" / "CompPoly" / "lakefile.toml").is_file()
    m_after = json.loads((repo / "lake-manifest.json").read_text(encoding="utf-8"))
    assert any(p["name"] == "CompPoly" for p in m_after["packages"])


def _pick_local_lean_toolchain() -> str | None:
    installed = discover_installed_toolchains()
    for tc in installed:
        if "v4.24" in tc or "v4.2" in tc or "v4.3" in tc:
            return tc
    return installed[0] if installed else None


def test_real_lean4_broken_external_mathlib_path_and_submodule_end_to_end(tmp_path: Path) -> None:
    tc = _pick_local_lean_toolchain()
    if not tc or not shutil.which("lake"):
        pytest.skip("local Lean 4 toolchain / lake not installed")

    t0_db = init_t0_receipts_db(tmp_path / "t0.db")
    state_dir = tmp_path / "state"
    pools_dir = tmp_path / "pools"
    pools_dir.mkdir(parents=True)
    pkg_cache = resolve_t0_pkg_cache_dir(pools_dir)
    pkg_cache.mkdir(parents=True)

    # --- Part A: Broken external author-laptop path for `mathlib` rewritten to seeded pool ---
    # Build a tiny real Lean 4 package posing as a pre-warmed `mathlib` pool so Lake compiles offline.
    fake_pool = pools_dir / "leanprover_lean4_test__deadbeef1234__0000000001"
    fake_pool.mkdir(parents=True)
    (fake_pool / "lean-toolchain").write_text(f"{tc}\n", encoding="utf-8")
    (fake_pool / "lakefile.toml").write_text(
        'name = "mathlib"\ndefaultTargets = ["Mathlib"]\n[[lean_lib]]\nname = "Mathlib"\n',
        encoding="utf-8",
    )
    (fake_pool / "Mathlib").mkdir()
    (fake_pool / "Mathlib" / "Basic.lean").write_text("theorem mathlib_ok : 1 + 1 = 2 := rfl\n", encoding="utf-8")
    (fake_pool / "Mathlib.lean").write_text("import Mathlib.Basic\n", encoding="utf-8")
    subprocess.run(["lake", "build"], cwd=str(fake_pool), check=True, capture_output=True, text=True, timeout=120)
    assert (fake_pool / ".lake" / "build" / "lib" / "lean" / "Mathlib.olean").is_file()

    # Register fake_pool as ready in t0_db so verify_lake_project_t0 finds & seeds it for `tc`.
    from gigalean.t0_corpus import make_pool_key, upsert_base_pool

    fake_mrev = "a" * 40
    upsert_base_pool(
        t0_db,
        {
            "pool_key": make_pool_key(tc, fake_mrev),
            "lean_toolchain": tc,
            "mathlib_rev": fake_mrev,
            "pool_dir": str(fake_pool),
            "status": "ready",
            "olean_count": 2,
            "size_bytes": 1024,
        },
    )

    proj_a = tmp_path / "proj_broken_mathlib"
    proj_a.mkdir()
    (proj_a / "lean-toolchain").write_text(f"{tc}\n", encoding="utf-8")
    broken_dir = "/Users/nonexistent_laptop/miniconda3/.lake/packages/mathlib"
    (proj_a / "lakefile.lean").write_text(
        f'import Lake\nopen Lake DSL\npackage «BrokenMathlib»\nrequire mathlib from "{broken_dir}"\n@[default_target] lean_lib BrokenMathlib\n',
        encoding="utf-8",
    )
    (proj_a / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {
                        "type": "path",
                        "scope": "",
                        "name": "mathlib",
                        "manifestFile": "lake-manifest.json",
                        "inherited": False,
                        "dir": broken_dir,
                        "configFile": "lakefile.toml",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (proj_a / "BrokenMathlib.lean").write_text(
        "import Mathlib.Basic\ntheorem uses_pool_mathlib : 1 + 1 = 2 := mathlib_ok\n",
        encoding="utf-8",
    )

    res_a = verify_lake_project_t0(
        proj_a,
        full_name="org/broken-mathlib",
        project_root="",
        head_sha="1" * 40,
        t0_db_path=t0_db,
        pools_dir=pools_dir,
        state_dir=state_dir,
        require_sandbox=False,
        timeout_s=120.0,
    )
    assert res_a["ok"] is True, res_a
    assert res_a["status"] == "t0_verified", res_a
    assert res_a["pool_hit"] is True
    assert res_a["files_verified"] == 1
    assert '".lake/packages/mathlib"' in (proj_a / "lakefile.lean").read_text(encoding="utf-8")

    # --- Part B: Real Lean 4 end-to-end verification with path + srcDir pinned HTTPS submodules ---
    sub_pkg_rev = "12" * 20
    beep_sub_rev = "34" * 20
    sub_pkg_url = "https://github.com/example/SubPkg.git"
    beep_sub_url = "https://github.com/example/BeepSub.git"

    c_sub = _seed_pkg_cache(pkg_cache, "SubPkg", sub_pkg_url, sub_pkg_rev)
    (c_sub / "lean-toolchain").write_text(f"{tc}\n", encoding="utf-8")
    (c_sub / "lakefile.toml").write_text(
        'name = "SubPkg"\ndefaultTargets = ["SubPkg"]\n[[lean_lib]]\nname = "SubPkg"\n',
        encoding="utf-8",
    )
    (c_sub / "SubPkg.lean").write_text("theorem sub_helper : 2 + 2 = 4 := rfl\n", encoding="utf-8")

    c_beep = _seed_pkg_cache(pkg_cache, "BeepSub", beep_sub_url, beep_sub_rev)
    (c_beep / "lean").mkdir()
    (c_beep / "lean" / "BeepMod.lean").write_text("theorem beep_helper : 3 + 3 = 6 := rfl\n", encoding="utf-8")

    proj_b = tmp_path / "proj_submodules"
    proj_b.mkdir()
    (proj_b / "lean-toolchain").write_text(f"{tc}\n", encoding="utf-8")
    (proj_b / ".gitmodules").write_text(
        f'[submodule "vendor/SubPkg"]\n\tpath = vendor/SubPkg\n\turl = {sub_pkg_url}\n'
        f'[submodule "vendor/BeepSub"]\n\tpath = vendor/BeepSub\n\turl = {beep_sub_url}\n',
        encoding="utf-8",
    )
    (proj_b / "lakefile.lean").write_text(
        """import Lake
open Lake DSL
package «SubDemo»
require SubPkg from "vendor/SubPkg"
lean_lib BeepMod where
  srcDir := "vendor/BeepSub/lean"
@[default_target]
lean_lib SubDemo
""",
        encoding="utf-8",
    )
    (proj_b / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {
                        "type": "path",
                        "scope": "",
                        "name": "SubPkg",
                        "manifestFile": "lake-manifest.json",
                        "inherited": False,
                        "dir": "vendor/SubPkg",
                        "configFile": "lakefile.toml",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (proj_b / "SubDemo.lean").write_text(
        "import SubPkg\nimport BeepMod\ntheorem combined : 2 + 2 = 4 ∧ 3 + 3 = 6 := ⟨sub_helper, beep_helper⟩\n",
        encoding="utf-8",
    )
    _init_git_repo_with_gitlinks(proj_b, [("vendor/SubPkg", sub_pkg_rev), ("vendor/BeepSub", beep_sub_rev)])

    # Ensure Lane 2 runs (passing build_chunk_size=0? No, pass a tiny mathlib-free test forcing Lane 2 via pools_dir + env or turbo-lean fallback)
    res_b = verify_lake_project_t0(
        proj_b,
        full_name="org/sub-demo",
        project_root="",
        head_sha="2" * 40,
        t0_db_path=t0_db,
        pools_dir=pools_dir,
        state_dir=state_dir,
        require_sandbox=False,
        timeout_s=120.0,
    )
    assert res_b["ok"] is True, res_b
    assert res_b["status"] == "t0_verified", res_b
    assert res_b["files_verified"] == 1
