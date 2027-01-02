"""Tests for PR #68: declarative lakefile.toml missing-manifest completion & bounded transitive git prefetching."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from gigalean.t0_corpus import discover_installed_toolchains, verify_lake_project_t0
from gigalean.t0_pools import (
    _extract_toml_require_entries,
    _format_lake_manifest_name,
    _normalize_git_cache_url,
    prefetch_manifest_packages,
)


def _seed_pkg_cache(pkg_cache: Path, *, name: str, url: str, rev: str) -> Path:
    norm_url = _normalize_git_cache_url(url)
    ck = f"{name}__{rev[:16]}_{hashlib.sha256(norm_url.encode('utf-8')).hexdigest()[:8]}"
    d = pkg_cache / ck
    d.mkdir(parents=True, exist_ok=True)
    (d / ".git").mkdir(exist_ok=True)
    (d / ".git" / "HEAD").write_text(f"{rev}\n", encoding="utf-8")
    (d / ".gigalean_ready").write_text(f"{rev}\n", encoding="utf-8")
    return d


def test_format_lake_manifest_name_and_extract_toml_requires_safety(tmp_path: Path) -> None:
    assert _format_lake_manifest_name("Diaz") == "Diaz"
    assert _format_lake_manifest_name("schoenflies-lean") == "«schoenflies-lean»"
    assert _format_lake_manifest_name("«doc-gen4»") == "«doc-gen4»"

    toml_p = tmp_path / "lakefile.toml"
    toml_p.write_text(
        """
name = "demo"
[[require]]
name = "Diaz"
git = "https://github.com/carlok/diaz-modulus-lean.git"
rev = "f3e3eec0ebb6d6fbcee448bf7391694f316a1720"

[[require]]
name = "doc-gen4"
git = "https://github.com/leanprover/doc-gen4.git"
rev = "v4.34.1"

[[require]]
name = "moving-branch"
git = "https://github.com/example/repo.git"
rev = "main"

[[require]]
name = "unsafe-scheme"
git = "ssh://git@github.com/example/repo.git"
rev = "f3e3eec0ebb6d6fbcee448bf7391694f316a1720"

[[require]]
name = "InfoGeometryCore"
path = "lib/InfoGeometryCore"
""",
        encoding="utf-8",
    )
    reqs = _extract_toml_require_entries(toml_p)
    by_name = {r["name"]: r for r in reqs}
    assert set(by_name.keys()) == {"Diaz", "«doc-gen4»", "InfoGeometryCore"}
    assert by_name["Diaz"]["type"] == "git"
    assert by_name["«doc-gen4»"]["rev"] == "v4.34.1"
    assert by_name["InfoGeometryCore"]["type"] == "path"


def test_prefetch_completes_missing_manifest_from_toml_and_recurses_git_and_path_deps(tmp_path: Path) -> None:
    """Covers `carlok/openai-math-v436-four-exp`, `litlfred/qou`, and `AnabLab/section-conjecture`."""
    pkg_cache = tmp_path / "pkg-cache"

    # Case 1: Manifest-less `lakefile.toml` with git dep `Diaz` -> transitive git dep `ExtraDep`
    diaz_url = "https://github.com/carlok/diaz-modulus-lean.git"
    diaz_rev = "f3e3eec0ebb6d6fbcee448bf7391694f316a1720"
    extra_url = "https://github.com/example/extra-lib.git"
    extra_rev = "1111111111111111111111111111111111111111"

    diaz_c = _seed_pkg_cache(pkg_cache, name="Diaz", url=diaz_url, rev=diaz_rev)
    (diaz_c / "lakefile.toml").write_text('name = "Diaz"\n', encoding="utf-8")
    (diaz_c / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {"type": "git", "name": "«extra-lib»", "url": extra_url, "rev": extra_rev, "subDir": None}
                ],
            }
        ),
        encoding="utf-8",
    )
    extra_c = _seed_pkg_cache(pkg_cache, name="extra-lib", url=extra_url, rev=extra_rev)
    (extra_c / "lakefile.lean").write_text("-- lean\n", encoding="utf-8")

    proj1 = tmp_path / "manifestless_repo"
    proj1.mkdir()
    (proj1 / "lakefile.toml").write_text(
        f'name = "OAIFourExp"\n[[require]]\nname = "Diaz"\ngit = "{diaz_url}"\nrev = "{diaz_rev}"\n',
        encoding="utf-8",
    )
    s1 = prefetch_manifest_packages(proj1, proj1, pkg_cache_dir=pkg_cache, link_mode="symlink_src")
    assert s1["synthesized_from_toml"] == 1
    assert s1["transitive_added"] == 1
    assert s1["cached_git"] == 2
    assert (proj1 / ".lake" / "packages" / "Diaz" / ".lake").is_dir()
    assert (proj1 / ".lake" / "packages" / "extra-lib" / ".lake").is_dir()
    m1 = json.loads((proj1 / "lake-manifest.json").read_text(encoding="utf-8"))
    by_n1 = {p["name"]: p for p in m1["packages"]}
    assert by_n1["Diaz"]["configFile"] == "lakefile.toml"
    assert by_n1["Diaz"]["inherited"] is False
    assert by_n1["«extra-lib»"]["configFile"] == "lakefile.lean"
    assert by_n1["«extra-lib»"]["inherited"] is True

    # Case 2: Root `lake-manifest.json` with path subpkg (`qou`) whose nested manifest pins `«schoenflies-lean»`
    sch_url = "https://github.com/litlfred/schoenflies-lean"
    sch_rev = "3e53b378cf289b84a120e9323b82af96e5d647f1"
    sch_c = _seed_pkg_cache(pkg_cache, name="schoenflies-lean", url=sch_url, rev=sch_rev)
    (sch_c / "lakefile.toml").write_text('name = "schoenflies-lean"\n', encoding="utf-8")

    qou_repo = tmp_path / "qou_repo"
    sub_qou = qou_repo / "folio" / "qou" / "lean"
    sub_qou.mkdir(parents=True)
    (qou_repo / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {"type": "path", "name": "qou", "dir": "folio/qou/lean", "configFile": "lakefile.toml"}
                ],
            }
        ),
        encoding="utf-8",
    )
    (sub_qou / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {"type": "git", "name": "«schoenflies-lean»", "url": sch_url, "rev": sch_rev, "subDir": None}
                ],
            }
        ),
        encoding="utf-8",
    )
    s2 = prefetch_manifest_packages(qou_repo, qou_repo, pkg_cache_dir=pkg_cache, link_mode="symlink_src")
    assert s2["transitive_added"] == 1
    assert (qou_repo / ".lake" / "packages" / "schoenflies-lean" / ".lake").is_dir()
    m2 = json.loads((qou_repo / "lake-manifest.json").read_text(encoding="utf-8"))
    by_n2 = {p["name"]: p for p in m2["packages"]}
    assert "«schoenflies-lean»" in by_n2
    assert by_n2["«schoenflies-lean»"]["rev"] == sch_rev

    # Case 3: `OAI` git package with `subDir: "lean"` whose `lean/lake-manifest.json` pins `iut` + `lean/patches/iut.patch`
    oai_url = "https://github.com/openai/math.git"
    oai_rev = "25d68c071b4859f800ddbe07a3d51f37830104d2"
    iut_url = "https://github.com/lana-agents/iut.git"
    iut_rev = "d9465c111ec4073709f67e9fccec7e3eb374a816"

    oai_c = _seed_pkg_cache(pkg_cache, name="OAI", url=oai_url, rev=oai_rev)
    (oai_c / "lean" / "patches").mkdir(parents=True)
    (oai_c / "lean" / "patches" / "iut-lean4341.patch").write_text("--- a/x\n+++ b/x\n", encoding="utf-8")
    (oai_c / "lean" / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.2.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {"type": "git", "name": "«iut»", "url": iut_url, "rev": iut_rev, "subDir": None}
                ],
            }
        ),
        encoding="utf-8",
    )
    iut_c = _seed_pkg_cache(pkg_cache, name="iut", url=iut_url, rev=iut_rev)
    (iut_c / "Iut").mkdir()
    (iut_c / "Iut" / "Basic.lean").write_text("-- iut\n", encoding="utf-8")
    (iut_c / "lakefile.toml").write_text('name = "iut"\n', encoding="utf-8")

    sec_repo = tmp_path / "section_conjecture"
    sec_repo.mkdir()
    (sec_repo / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.2.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {"type": "git", "name": "OAI", "url": oai_url, "rev": oai_rev, "subDir": "lean"}
                ],
            }
        ),
        encoding="utf-8",
    )
    s3 = prefetch_manifest_packages(sec_repo, sec_repo, pkg_cache_dir=pkg_cache, link_mode="symlink_src")
    assert s3["transitive_added"] == 1
    dst_iut = sec_repo / ".lake" / "packages" / "iut"
    # Because `OAI/lean/patches/iut-lean4341.patch` exists, transitive `iut` was copied writable (not symlinked)!
    assert (dst_iut / "Iut").is_dir() and not (dst_iut / "Iut").is_symlink()


def _find_local_lean4_toolchain() -> str | None:
    installed = discover_installed_toolchains()
    for preferred in ("leanprover/lean4:v4.37.1", "leanprover/lean4:v4.36.0", "leanprover/lean4:v4.35.0", "leanprover/lean4:v4.24.0"):
        if preferred in installed:
            return preferred
    return installed[0] if installed else None


@pytest.mark.skipif(_find_local_lean4_toolchain() is None, reason="No local Lean 4 toolchain installed")
def test_real_lean4_missing_toml_path_dep_manifest_completion_end_to_end(tmp_path: Path) -> None:
    """Real Lean 4 end-to-end test: stale `lake-manifest.json` missing a hyphenated `[[require]]` in `lakefile.toml`."""
    tc = _find_local_lean4_toolchain()
    assert tc is not None

    repo = tmp_path / "stale_manifest_repo"
    (repo / "lib" / "helper-pkg" / "HelperPkg").mkdir(parents=True)
    (repo / "MainLib").mkdir(parents=True)
    (repo / "lean-toolchain").write_text(f"{tc}\n", encoding="utf-8")
    (repo / "lib" / "helper-pkg" / "lakefile.toml").write_text(
        'name = "helper-pkg"\n[[lean_lib]]\nname = "HelperPkg"\n',
        encoding="utf-8",
    )
    (repo / "lib" / "helper-pkg" / "HelperPkg" / "Basic.lean").write_text(
        "theorem helper_ok : True := trivial\n",
        encoding="utf-8",
    )
    (repo / "lakefile.toml").write_text(
        'name = "rootpkg"\n[[require]]\nname = "helper-pkg"\npath = "lib/helper-pkg"\n[[lean_lib]]\nname = "MainLib"\n',
        encoding="utf-8",
    )
    # Deliberately stale empty `lake-manifest.json` missing `helper-pkg`!
    (repo / "lake-manifest.json").write_text(
        json.dumps({"version": "1.1.0", "packagesDir": ".lake/packages", "packages": []}),
        encoding="utf-8",
    )
    (repo / "MainLib" / "Main.lean").write_text(
        "import HelperPkg.Basic\ntheorem main_ok : True := helper_ok\n",
        encoding="utf-8",
    )

    with (
        patch("gigalean.t0_corpus.is_turbo_lean_compatible_toolchain", return_value=False),
        patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
    ):
        res = verify_lake_project_t0(
            repo,
            full_name="org/stale-manifest-demo",
            project_root="",
            head_sha="4" * 40,
            t0_db_path=tmp_path / "t0.db",
            state_dir=tmp_path / "state",
            fetch_mathlib_cache=False,
            timeout_s=120.0,
        )

    assert res["status"] == "t0_verified", f"Unexpected result: {res}"
    assert res["files_verified"] >= 1
    assert res["files_rejected"] == 0
    assert res["files_failed"] == 0
