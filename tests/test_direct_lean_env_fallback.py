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


def test_interleave_and_depth2_prefix_inference_without_builds_txt(tmp_path: Path) -> None:
    """Verifies round-robin parent-dir interleaving and depth-2 directory root inference."""
    from gigalean.t0_corpus import _interleave_by_parent_dir

    items = [
        ("ex01", "a"),
        ("ex01", "b"),
        ("ex01", "c"),
        ("ex02", "a"),
        ("ex02", "b"),
        ("ex03", "a"),
    ]
    out = _interleave_by_parent_dir(items, lambda x: x[0])
    assert out[:3] == [("ex01", "a"), ("ex02", "a"), ("ex03", "a")]
    assert out[3:5] == [("ex01", "b"), ("ex02", "b")]
    assert out[5:] == [("ex01", "c")]

    proj = tmp_path / "depth2_demo"
    (proj / "quantum-proofs" / "clock-test").mkdir(parents=True)
    (proj / "lean-toolchain").write_text("leanprover/lean4:v4.37.1\n", encoding="utf-8")
    (proj / "lakefile.toml").write_text('name = "depth2"\n', encoding="utf-8")
    (proj / "quantum-proofs" / "clock-test" / "QuerySpread.lean").write_text(
        "theorem qs_ok : True := trivial\n", encoding="utf-8"
    )
    (proj / "quantum-proofs" / "clock-test" / "ClockInstances.lean").write_text(
        "import QuerySpread\ntheorem ci_ok : True := qs_ok\n", encoding="utf-8"
    )
    audit = audit_repo_directory(proj, full_name="org/depth2-demo", head_sha="b" * 40)
    eligible = [f for f in audit["files"] if f["t0_eligible"]]
    waves, _ = _infer_direct_lean_compile_plan(
        proj, "", all_eligible_files=eligible, target_files=eligible, proj_meta=audit["projects"][0]
    )
    assert [[it["eff_mod"] for it in w] for w in waves] == [["QuerySpread"], ["ClockInstances"]]
    assert Path(waves[0][0]["src_root"]).name == "clock-test"


@pytest.mark.skipif(_find_local_lean4_toolchain() is None, reason="No local Lean 4 toolchain installed")
def test_real_lean4_sparebrains_dot_filenames_and_duplicate_theorems(tmp_path: Path) -> None:
    """Real Lean 4 end-to-end test: dot-containing filenames + hyphenated filenames + duplicate theorem names."""
    tc = _find_local_lean4_toolchain()
    assert tc is not None

    repo = tmp_path / "sparebrains_dots"
    ex1 = repo / "verified" / "mil" / "mil_c02_s01_ex01"
    ex2 = repo / "verified" / "mil" / "mil_c02_s01_ex02"
    ex1.mkdir(parents=True)
    ex2.mkdir(parents=True)
    (repo / "lean-toolchain").write_text(f"{tc}\n", encoding="utf-8")
    (repo / "lakefile.toml").write_text(
        'name = "sparebrains"\ndefaultTargets = ["Sparebrains"]\n\n[[lean_lib]]\nname = "Sparebrains"\n',
        encoding="utf-8",
    )
    (repo / "Sparebrains.lean").write_text("theorem stub_ok : True := trivial\n", encoding="utf-8")
    # Two LLM proofs of the EXACT same theorem name inside ex1 (one with hyphens, one with a literal dot + hash!)
    (ex1 / "agnes-agnes-2-5-flash.lean").write_text(
        "theorem mil_c02_s01_ex01 : True := trivial\n", encoding="utf-8"
    )
    (ex1 / "groq-gpt-oss-safeguard-20b.35d1f7f50db6.lean").write_text(
        "theorem mil_c02_s01_ex01 : True := by exact trivial\n", encoding="utf-8"
    )
    # Two more LLM proofs of a second theorem inside ex2 (round-robin interleaved with ex1!)
    (ex2 / "mistral-devstral.lean").write_text(
        "theorem mil_c02_s01_ex02 : True := trivial\n", encoding="utf-8"
    )
    (ex2 / "groq-gptoss.0183285a.lean").write_text(
        "theorem mil_c02_s01_ex02 : True := by exact trivial\n", encoding="utf-8"
    )

    streamed: list[dict] = []
    with (
        patch("gigalean.t0_corpus.is_turbo_lean_compatible_toolchain", return_value=False),
        patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
    ):
        res = verify_lake_project_t0(
            repo,
            full_name="org/sparebrains-dots",
            project_root="",
            head_sha="5" * 40,
            t0_db_path=tmp_path / "t0_dots.db",
            state_dir=tmp_path / "state_dots",
            fetch_mathlib_cache=False,
            build_chunk_size=2,
            on_chunk_receipts=lambda rows: streamed.extend(rows),
            timeout_s=120.0,
        )

    assert res["status"] == "t0_verified", f"Unexpected result: {res}"
    assert res["files_verified"] == 5
    assert res["files_rejected"] == 0
    assert res["files_failed"] == 0
    assert len(streamed) == 5


@pytest.mark.skipif(_find_local_lean4_toolchain() is None, reason="No local Lean 4 toolchain installed")
def test_real_lean4_builds_txt_multi_unit_colliding_names_and_shared_sibling(tmp_path: Path) -> None:
    """Real Lean 4 end-to-end test mimicking `anthropics/crypto-notes/notes/000012-pq-zcash/lean`."""
    tc = _find_local_lean4_toolchain()
    assert tc is not None

    repo = tmp_path / "crypto_notes"
    std_lean = repo / "notes" / "000014-standards" / "lean"
    (std_lean / "Forms").mkdir(parents=True)
    (std_lean / "Forms" / "Core.lean").write_text("theorem std_core_ok : True := trivial\n", encoding="utf-8")

    pq = repo / "notes" / "000012-pq-zcash" / "lean"
    (pq / "quantum-proofs" / "clock-test").mkdir(parents=True)
    (pq / "commitments" / "unit-a").mkdir(parents=True)
    (pq / "shared" / "base").mkdir(parents=True)
    (pq / "shared" / "standards").mkdir(parents=True)
    (pq / "lean-toolchain").write_text(f"{tc}\n", encoding="utf-8")
    (pq / "lakefile.toml").write_text('name = "pqzcash"\n', encoding="utf-8")
    # Poison build.py to prove GigaLean NEVER executes repo build scripts
    (pq / "build.py").write_text(
        "SHARED = ['shared/standards', '../../000014-standards/lean']\n"
        "raise RuntimeError('MUST NEVER EXECUTE build.py')\n",
        encoding="utf-8",
    )
    (pq / "builds.txt").write_text(
        "shared/base\n"
        "quantum-proofs/clock-test | shared/base\n"
        "commitments/unit-a\n",
        encoding="utf-8",
    )
    (pq / "shared" / "standards" / "StdWord.lean").write_text(
        "theorem std_word_ok : True := trivial\n", encoding="utf-8"
    )
    (pq / "shared" / "base" / "BaseHelper.lean").write_text(
        "theorem base_helper_ok : True := trivial\n", encoding="utf-8"
    )
    # Deliberately colliding `Basic.lean` inside TWO separate units!
    (pq / "quantum-proofs" / "clock-test" / "Basic.lean").write_text(
        "theorem clock_basic_ok : True := trivial\n", encoding="utf-8"
    )
    (pq / "quantum-proofs" / "clock-test" / "Clock.lean").write_text(
        "import Basic\nimport BaseHelper\nimport StdWord\nimport Forms.Core\n"
        "theorem clock_all_ok : True := by\n"
        "  have _ := clock_basic_ok\n"
        "  have _ := base_helper_ok\n"
        "  have _ := std_word_ok\n"
        "  exact std_core_ok\n",
        encoding="utf-8",
    )
    (pq / "commitments" / "unit-a" / "Basic.lean").write_text(
        "theorem unit_a_basic_ok : True := trivial\n", encoding="utf-8"
    )
    (pq / "commitments" / "unit-a" / "Check.lean").write_text(
        "import Basic\ntheorem unit_a_check_ok : True := unit_a_basic_ok\n", encoding="utf-8"
    )

    with (
        patch("gigalean.t0_corpus.is_turbo_lean_compatible_toolchain", return_value=False),
        patch("gigalean.t0_corpus.header_snapshots_enabled", return_value=False),
    ):
        res = verify_lake_project_t0(
            repo,
            full_name="org/pq-zcash-demo",
            project_root="notes/000012-pq-zcash/lean",
            head_sha="6" * 40,
            t0_db_path=tmp_path / "t0_pq.db",
            state_dir=tmp_path / "state_pq",
            fetch_mathlib_cache=False,
            timeout_s=120.0,
        )

    assert res["status"] == "t0_verified", f"Unexpected result: {res}"
    assert res["files_verified"] == 6  # StdWord, BaseHelper, clock-test/{Basic,Clock}, unit-a/{Basic,Check}!
    assert res["files_rejected"] == 0
    assert res["files_failed"] == 0
