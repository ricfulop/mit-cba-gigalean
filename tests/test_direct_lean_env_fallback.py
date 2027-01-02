"""Tests for PR #67: direct `lake env lean -R -o` parallel fallback for standalone / undeclared-lib projects."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from gigalean.t0_corpus import (
    _extract_lakefile_lean_option_args,
    _infer_direct_lean_compile_plan,
    discover_installed_toolchains,
    verify_lake_project_t0,
)
from gigalean.t3_audit import audit_repo_directory


def test_extract_lakefile_lean_option_args_flattens_nested_and_rejects_unsafe(tmp_path: Path) -> None:
    (tmp_path / "lakefile.toml").write_text(
        """
name = "sparebrains"
[leanOptions]
autoImplicit = false
relaxedAutoImplicit = false
maxHeartbeats = 400000
[leanOptions.pp]
"unicode.fun" = true
[leanOptions.weak.linter]
mathlibStandardSet = true
bad = "has spaces; rm -rf /"
""",
        encoding="utf-8",
    )
    args = _extract_lakefile_lean_option_args(tmp_path)
    assert "-DautoImplicit=false" in args
    assert "-DrelaxedAutoImplicit=false" in args
    assert "-DmaxHeartbeats=400000" in args
    assert "-Dpp.unicode.fun=true" in args
    assert "-Dweak.linter.mathlibStandardSet=true" in args
    assert not any("rm -rf" in a for a in args)


def test_infer_direct_compile_plan_handles_undeclared_src_and_history_collisions(tmp_path: Path) -> None:
    """Mimics `subfish-zhou/goldbach-lean` (`src/` without `srcDir` + `history/` duplicate)."""
    proj = tmp_path / "wu2008"
    (proj / "src").mkdir(parents=True)
    (proj / "history").mkdir(parents=True)
    (proj / "lean-toolchain").write_text("leanprover/lean4:v4.37.1\n", encoding="utf-8")
    (proj / "lakefile.toml").write_text('name = "wu2008"\n', encoding="utf-8")
    (proj / "src" / "Base.lean").write_text("theorem base_ok : True := trivial\n", encoding="utf-8")
    (proj / "src" / "Mid.lean").write_text("import Base\ntheorem mid_ok : True := base_ok\n", encoding="utf-8")
    (proj / "src" / "Top.lean").write_text("import Mid\ntheorem top_ok : True := mid_ok\n", encoding="utf-8")
    # Duplicate file inside `history/` must NOT overwrite `src/Base.olean`
    (proj / "history" / "Base.lean").write_text("theorem hist_ok : True := trivial\n", encoding="utf-8")

    audit = audit_repo_directory(proj, full_name="org/wu2008-demo", head_sha="a" * 40)
    eligible = [f for f in audit["files"] if f["t0_eligible"]]
    proj_meta = audit["projects"][0]

    waves, cone_map = _infer_direct_lean_compile_plan(
        proj,
        "",
        all_eligible_files=eligible,
        target_files=eligible,
        proj_meta=proj_meta,
    )
    wave_mods = [[it["eff_mod"] for it in w] for w in waves]
    # `src/` inferred as source root via `Mid -> Base` and `Top -> Mid` imports -> 3 exact topological waves!
    assert "Base" in wave_mods[0]
    assert "history.Base" in wave_mods[0]
    assert wave_mods[1] == ["Mid"]
    assert wave_mods[2] == ["Top"]
    # Verify distinct `.olean` outputs (zero collision between `src/Base.lean` and `history/Base.lean`)
    out_oleans = [it["out_olean"] for w in waves for it in w]
    assert len(out_oleans) == len(set(out_oleans)) == 4
    assert len(cone_map) == 4


def _find_local_lean4_toolchain() -> str | None:
    installed = discover_installed_toolchains()
    for preferred in ("leanprover/lean4:v4.37.1", "leanprover/lean4:v4.36.0", "leanprover/lean4:v4.35.0", "leanprover/lean4:v4.24.0"):
        if preferred in installed:
            return preferred
    return installed[0] if installed else None


@pytest.mark.skipif(_find_local_lean4_toolchain() is None, reason="No local Lean 4 toolchain installed")
def test_real_lean4_direct_fallback_zero_lean_lib_and_fail_closed_axiom(tmp_path: Path) -> None:
    """Real Lean 4 end-to-end test: zero-`[[lean_lib]]` `srcDir = "src"` project + fail-closed custom axiom check."""
    tc = _find_local_lean4_toolchain()
    assert tc is not None

    repo = tmp_path / "goldbach_like"
    (repo / "src" / "Sub").mkdir(parents=True)
    (repo / "lean-toolchain").write_text(f"{tc}\n", encoding="utf-8")
    # Zero [[lean_lib]] declarations — `lake build` outputs `Nothing to build`!
    (repo / "lakefile.toml").write_text(
        'name = "GoldbachLike"\nsrcDir = "src"\n\n[leanOptions]\nautoImplicit = false\n',
        encoding="utf-8",
    )
    (repo / "src" / "Base.lean").write_text(
        "theorem base_thm (n : Nat) : n + 0 = n := Nat.add_zero n\n",
        encoding="utf-8",
    )
    (repo / "src" / "Sub" / "Derived.lean").write_text(
        "import Base\ntheorem derived_thm (n : Nat) : n + 0 = n := base_thm n\n",
        encoding="utf-8",
    )
    # Sneaky non-standard axiom wrapped in macro-free declaration that we force into eligible via custom audit
    # plus a genuine clean sibling to verify fail-closed rejection on bad axioms.
    (repo / "src" / "BadAx.lean").write_text(
        "axiom fake_ax : False\ntheorem bad_thm : False := fake_ax\n",
        encoding="utf-8",
    )

    t0_db = tmp_path / "t0.db"
    state_dir = tmp_path / "state"

    # Force Lane 2 directly via `is_turbo_lean_compatible_toolchain -> False` so we exercise the
    # real `lake build` -> `Nothing to build` -> direct `lake env lean -R -o` -> `_gigalean_t0_audit.lean` -> Ed25519 receipt!
    with (
        patch("gigalean.t0_corpus.is_turbo_lean_compatible_toolchain", return_value=False),
        patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
    ):
        res = verify_lake_project_t0(
            repo,
            full_name="org/goldbach-like",
            project_root="",
            head_sha="1" * 40,
            t0_db_path=t0_db,
            state_dir=state_dir,
            fetch_mathlib_cache=False,
            timeout_s=120.0,
        )

    assert res["status"] == "t0_verified", f"Unexpected result: {res}"
    assert res["files_eligible"] == 2  # BadAx.lean filtered by T3
    assert res["files_verified"] == 2
    assert res["files_rejected"] == 0
    assert res["files_failed"] == 0
    assert res["receipt_blake3"]

    # Now verify fail-closed kernel rejection even if BadAx.lean were forced into eligible_files!
    audit = audit_repo_directory(repo, full_name="org/goldbach-like-ax", head_sha="2" * 40)
    for f in audit["files"]:
        f["t0_eligible"] = True  # simulate T3 bypass
    t0_db2 = tmp_path / "t0_ax.db"
    with (
        patch("gigalean.t0_corpus.is_turbo_lean_compatible_toolchain", return_value=False),
        patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
    ):
        res2 = verify_lake_project_t0(
            repo,
            full_name="org/goldbach-like-ax",
            project_root="",
            head_sha="2" * 40,
            t0_db_path=t0_db2,
            state_dir=state_dir,
            audit_report=audit,
            fetch_mathlib_cache=False,
            timeout_s=120.0,
        )

    assert res2["status"] == "t0_verified"
    assert res2["files_verified"] == 2
    assert res2["files_rejected"] == 1
    conn = sqlite3.connect(str(t0_db2))
    rows = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT source_path, status, error_summary FROM t0_cone_receipts").fetchall()}
    conn.close()
    assert rows["src/Base.lean"][0] == "t0_verified"
    assert rows["src/Sub/Derived.lean"][0] == "t0_verified"
    assert rows["src/BadAx.lean"][0] == "t0_rejected"
    assert "fake_ax" in rows["src/BadAx.lean"][1]


@pytest.mark.skipif(_find_local_lean4_toolchain() is None, reason="No local Lean 4 toolchain installed")
def test_real_lean4_stub_lean_lib_plus_undeclared_dirs_streaming(tmp_path: Path) -> None:
    """Real Lean 4 end-to-end test mimicking `kumori-ai/sparebrains` (1-file stub lib + undeclared `verified/` files)."""
    tc = _find_local_lean4_toolchain()
    assert tc is not None

    repo = tmp_path / "sparebrains_like"
    (repo / "verified").mkdir(parents=True)
    (repo / "lean-toolchain").write_text(f"{tc}\n", encoding="utf-8")
    (repo / "lakefile.toml").write_text(
        'name = "sparebrains"\ndefaultTargets = ["Sparebrains"]\n\n[[lean_lib]]\nname = "Sparebrains"\n',
        encoding="utf-8",
    )
    (repo / "Sparebrains.lean").write_text("theorem stub_ok : True := trivial\n", encoding="utf-8")
    for idx in range(4):
        imp = "import Sparebrains\n" if idx == 0 else f"import verified.P{idx - 1}\n"
        (repo / "verified" / f"P{idx}.lean").write_text(
            f"{imp}theorem p{idx}_ok : True := trivial\n",
            encoding="utf-8",
        )

    streamed: list[dict] = []
    with (
        patch("gigalean.t0_corpus.is_turbo_lean_compatible_toolchain", return_value=False),
        patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
    ):
        res = verify_lake_project_t0(
            repo,
            full_name="org/sparebrains-like",
            project_root="",
            head_sha="3" * 40,
            t0_db_path=tmp_path / "t0_sb.db",
            state_dir=tmp_path / "state_sb",
            fetch_mathlib_cache=False,
            build_chunk_size=2,
            on_chunk_receipts=lambda rows: streamed.extend(rows),
            timeout_s=120.0,
        )

    assert res["status"] == "t0_verified", f"Unexpected result: {res}"
    assert res["files_verified"] == 5  # Sparebrains.lean + verified/P0..P3!
    assert res["files_rejected"] == 0
    assert res["files_failed"] == 0
    assert len(streamed) == 5
