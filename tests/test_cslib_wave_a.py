"""Regression & integration tests for CSLib Wave A areas (#3, #4, #5, #6, #7)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.classifier import classify_file, contextual_domain
from gigalean.cslib_bridge import (
    audit_boole_verification_unit,
    audit_cslib_program_verification,
    extract_boole_program_contract,
    extract_cslib_semantics_contract,
    lower_spec_to_boole,
    lower_spec_to_cslib_lts,
)
from gigalean.lean_to_english import translate_lean
from gigalean.loogle_engine import GigaLeanLoogleEngine, upsert_repo_decls
from scripts.build_leaderboard import (
    FLAGSHIP_REPO_META,
    build_leaderboard,
    extract_repo_dir_sorrys_and_axioms,
)


def test_area3_leaderboard_flagship_cslib_and_direct_repo_scan(tmp_path: Path) -> None:
    # 1. Verify CSLib & CS-verification flagship repos are registered
    for repo in (
        "leanprover/cslib",
        "cslib-community/cslib-frontier",
        "cslib-community/AlgoLib",
        "cslib-community/bignum",
        "strata-org/Strata-Boole",
        "sunblaze-ucb/verina",
        "trishullab/clever",
    ):
        assert repo in FLAGSHIP_REPO_META

    # 2. Verify direct repo directory scanning harvests real sorrys/axioms while ignoring tests
    fake_repo = tmp_path / "cslib-frontier"
    (fake_repo / "CslibFrontier" / "Complexity").mkdir(parents=True)
    (fake_repo / "CslibFrontierTests").mkdir(parents=True)
    (fake_repo / "CslibFrontier" / "Complexity" / "CookLevin.lean").write_text(
        """
namespace CslibFrontier.Complexity

/-- Cook-Levin NP-completeness reduction for 3-SAT circuits. -/
theorem cook_levin_sat_np_complete (n : Nat) : n = n := by
  sorry

theorem uses_cook_levin (n : Nat) : n = n := by
  exact cook_levin_sat_np_complete n

/-- External oracle assumption for circuit depth. -/
axiom circuit_depth_assumption (d : Nat) : d ≥ 0

end CslibFrontier.Complexity
""",
        encoding="utf-8",
    )
    (fake_repo / "CslibFrontierTests" / "DummyTest.lean").write_text(
        "theorem test_ignored_sorry (n : Nat) : n = n := by sorry\n",
        encoding="utf-8",
    )

    sorrys, axioms = extract_repo_dir_sorrys_and_axioms(
        fake_repo,
        "cslib-community/cslib-frontier",
        head_sha="a" * 40,
    )
    assert len(sorrys) == 1
    assert sorrys[0]["name"] == "CslibFrontier.Complexity.cook_levin_sat_np_complete"
    assert sorrys[0]["domain"] == "computer-science-verification"
    assert sorrys[0]["downstream_refs"] >= 1
    assert len(axioms) == 1
    assert axioms[0]["name"] == "CslibFrontier.Complexity.circuit_depth_assumption"

    # 3. Verify merge_existing preserves existing entries while adding scanned CSLib targets
    fake_root = tmp_path / "root"
    (fake_root / "api").mkdir(parents=True)
    (fake_root / "api" / "repos.json").write_text(json.dumps({"repositories": []}), encoding="utf-8")
    (fake_root / "api" / "taxonomy.json").write_text(
        json.dumps({"domains": [{"slug": "computer-science-verification", "label": "Computer Science, Complexity & Verification"}]}),
        encoding="utf-8",
    )
    existing = [
        {
            "id": "mega:PaperLib/Test.lean:1:ExistingMega",
            "kind": "megatheorem",
            "decl_kind": "megatheorem",
            "name": "ExistingMega",
            "short_name": "ExistingMega",
            "repo": "google-deepmind/formal-papers",
            "path": "PaperLib/Test.lean",
            "line": 1,
            "head_sha": "b" * 40,
            "url": "https://github.com/google-deepmind/formal-papers/blob/" + "b" * 40 + "/PaperLib/Test.lean#L1",
            "domain": "analysis",
            "subarea": "Analysis",
            "tier": "core-foundation",
            "attributes": ["megatheorem"],
            "type_sig": ": True",
            "doc": "",
            "downstream_files": 5,
            "downstream_corollaries": 10,
            "downstream_refs": 15,
            "impact_score": 80.0,
            "impact_reason": "Existing",
            "vbm_ref": "google-deepmind/formal-papers:PaperLib/Test.lean@" + "b" * 40 + "#L1",
        }
    ]
    doc = build_leaderboard(
        fake_root,
        decls_db=tmp_path / "nonexistent.db",
        extra_repo_dirs={"cslib-community/cslib-frontier": fake_repo},
        merge_existing_entries=existing,
    )
    assert doc["summary"]["total_entries"] == 3
    repos = {e["repo"] for e in doc["entries"]}
    assert repos == {"google-deepmind/formal-papers", "cslib-community/cslib-frontier"}

    # 4. Scanning a repo inside a `.lake/packages/...` parent dir MUST still find its `.lean` files
    nested_repo = tmp_path / "workspace" / ".lake" / "packages" / "cslib-frontier"
    (nested_repo / "CslibFrontier").mkdir(parents=True)
    (nested_repo / ".lake" / "build").mkdir(parents=True)
    (nested_repo / "CslibFrontier" / "Goal.lean").write_text(
        "theorem nested_sorry (n : Nat) : n = n := by sorry\n", encoding="utf-8"
    )
    (nested_repo / ".lake" / "build" / "Ignored.lean").write_text(
        "theorem inner_lake_ignored : True := by sorry\n", encoding="utf-8"
    )
    nested_s, _nested_a = extract_repo_dir_sorrys_and_axioms(
        nested_repo, "cslib-community/cslib-frontier", head_sha="d" * 40
    )
    assert [e["name"] for e in nested_s] == ["nested_sorry"]

    # 5. Live `--scan-repo` replaces stale `decls_db` sorry/axiom rows for the same repo (no duplicates)
    stale_db = tmp_path / "stale_decls.db"
    upsert_repo_decls(
        stale_db,
        "cslib-community/cslib-frontier",
        "1" * 40,
        1,
        [
            {
                "n": "CslibFrontier.stale_old_sorry",
                "k": "theorem",
                "p": "CslibFrontier/Old.lean",
                "l": 3,
                "d": "computer-science-verification",
                "s": ": True",
                "has_sorry": 1,
            },
            {
                "n": "CslibFrontier.stale_old_axiom",
                "k": "axiom",
                "p": "CslibFrontier/Old.lean",
                "l": 7,
                "d": "computer-science-verification",
                "s": ": True",
                "has_sorry": 0,
            },
        ],
    )
    doc_dedup = build_leaderboard(
        fake_root,
        decls_db=stale_db,
        extra_repo_dirs={"cslib-community/cslib-frontier": fake_repo},
    )
    names_dedup = {e["name"] for e in doc_dedup["entries"]}
    assert "CslibFrontier.stale_old_sorry" not in names_dedup
    assert "CslibFrontier.stale_old_axiom" not in names_dedup
    assert "CslibFrontier.Complexity.cook_levin_sat_np_complete" in names_dedup
    assert "CslibFrontier.Complexity.circuit_depth_assumption" in names_dedup


def test_area4_registry_curation_and_cslib_domain_classification(tmp_path: Path) -> None:
    reg = json.loads((REPO_ROOT / "config" / "registry.json").read_text(encoding="utf-8"))
    curated_names = [r["full_name"] for r in reg["curated_repos"]]
    # Ensure no duplicate full_names in curated_repos
    assert len(curated_names) == len(set(curated_names))
    for expected in (
        "leanprover/cslib",
        "cslib-community/cslib-frontier",
        "cslib-community/AlgoLib",
        "cslib-community/bignum",
        "cslib-community/CSwL",
        "cslib-community/alc",
        "strata-org/Strata-Boole",
        "strata-org/Strata-Python",
        "Shilun-Allan-Li/tcslib",
        "gametheoryinlean/EconCSLib",
        "trishullab/clever",
    ):
        assert expected in curated_names

    # Ensure cslib-community org is tracked in auto_discover org_lean
    org_entries = [
        o["org"]
        for rule in reg["auto_discover"]
        if rule.get("type") == "org_lean"
        for o in rule.get("orgs", [])
    ]
    assert "cslib-community" in org_entries

    # Previously misclassified leanprover/cslib paths now classify under computer-science-verification
    cslib_cfg = {"full_name": "leanprover/cslib", "tier": "core-foundation", "default_domain": "computer-science-verification"}
    for path, expected_subarea in (
        ("Cslib/Foundations/Order/Huntington.lean", "Foundations"),
        ("Cslib/Logics/Modal/Semantics.lean", "Logics"),
        ("Cslib/Init.lean", "Init.lean"),
        ("Cslib/Tactic/Basic.lean", "Tactic"),
        ("Cslib/Foundations/Semantics/LTS/Bisimulation.lean", "Foundations"),
    ):
        dom, subarea, _, _ = classify_file(cslib_cfg, path)
        assert dom == "computer-science-verification", f"{path} classified as {dom}"
        assert subarea == expected_subarea

    # Verify mit-cba-vbm cslib_demos classifies under computer-science-verification
    vbm_cfg = {"full_name": "ricfulop/mit-cba-vbm", "tier": "mit-cba", "paper_style": "mit-cba-vbm", "default_domain": "formalized-papers-general"}
    dom, subarea, pid, _ = classify_file(vbm_cfg, "cslib_demos/CslibDemos/Concurrency/CsMutexLts.lean")
    assert dom == "computer-science-verification"
    assert "Concurrency" in subarea
    assert pid == "mit-cba:vbm-cslib-demos"

    # Verify stale indexed leanprover/cslib row (algebra) is transparently relabeled on search
    assert contextual_domain("leanprover/cslib", "Cslib/Foundations/Order/Huntington.lean") == "computer-science-verification"
    db = tmp_path / "decls.db"
    sha = "c" * 40
    upsert_repo_decls(
        db,
        "leanprover/cslib",
        sha,
        1,
        [{"n": "Cslib.Order.huntington_axiom", "p": "Cslib/Foundations/Order/Huntington.lean", "l": 37, "d": "algebra"}],
    )
    engine = GigaLeanLoogleEngine(tmp_path, db_path=db)
    hits = engine.search_local_decls("huntington_axiom", domain="computer-science-verification", limit=5)
    assert len(hits) == 1
    assert hits[0]["domain"] == "computer-science-verification"
    assert not engine.search_local_decls("huntington_axiom", domain="algebra", limit=5)


def test_area5_cs_verification_datasets_metadata() -> None:
    doc = json.loads((REPO_ROOT / "config" / "datasets.json").read_text(encoding="utf-8"))
    assert doc["version"] == 1
    by_id = {d["id"]: d for d in doc["datasets"]}
    assert len(by_id) == len(doc["datasets"])  # unique IDs
    for req_id, expected_license in (
        ("sunblaze-ucb/verina", "Apache-2.0"),
        ("quinn-dougherty/fvapps", "MIT"),
        ("amitayusht/clever", "MIT"),
        ("leanprover/cslib", "Apache-2.0"),
        ("cslib-community/cslib-frontier", "Apache-2.0"),
    ):
        assert req_id in by_id
        entry = by_id[req_id]
        assert entry["license"] == expected_license
        assert entry["domain"] == "computer-science-verification"
        assert entry["url"].startswith("https://")


def test_area6_lean_to_english_cslib_vocab_and_skill_docs() -> None:
    r_lts = translate_lean(
        "theorem step_safe (lts : LTS State Label) (s s' : State) (μ : Label) "
        "(ht : lts.Tr s μ s') : lts.MTr s [μ] s' := by sorry"
    )
    assert r_lts["ok"] is True
    assert "labelled transition systems over ‹State› with labels ‹Label›" in r_lts["english"]
    assert "Assume (state ‹s› transitions via ‹μ› to state ‹s'› in LTS ‹lts›) (named ht)." in r_lts["english"]
    assert "state ‹s› transitions along trace ‹[μ]› to state ‹s'› in LTS ‹lts›" in r_lts["english"]

    r_bisim = translate_lean(
        "theorem refine_trace (h : IsBisimulation lts1 lts2 rel) : s1 ~[lts1, lts2] s2 := by sorry"
    )
    assert r_bisim["ok"] is True
    assert "relation ‹rel› is a bisimulation between LTS ‹lts1› and LTS ‹lts2›" in r_bisim["english"]
    assert "‹s1› is bisimilar to ‹s2› under LTS ‹lts1, lts2›" in r_bisim["english"]

    r_dfa = translate_lean(
        "theorem accepts_valid (a : DA.FinAcc State Sym) : a.Accepts [x, y] := by sorry"
    )
    assert r_dfa["ok"] is True
    assert "deterministic finite-acceptance automata" in r_dfa["english"]
    assert "automaton ‹a› accepts input ‹[x, y]›" in r_dfa["english"]

    r_ccs = translate_lean("theorem done_term : CCS.Terminated doneSystem := by sorry")
    assert r_ccs["ok"] is True
    assert "CCS process ‹doneSystem› is terminated" in r_ccs["english"]

    r_timem = translate_lean("def costOf (m : TimeM Nat) : Nat := TimeM.time m")
    assert r_timem["ok"] is True
    assert "time-instrumented computations returning ‹Nat›" in r_timem["english"]
    assert "the step-count time cost of m" in r_timem["english"]

    # Regression: Mathlib CategoryTheory.Limits.IsTerminal MUST NOT be misclassified as CSLib LTS
    r_cat = translate_lean("theorem term_obj (X : C) : CategoryTheory.Limits.IsTerminal X := by sorry")
    assert r_cat["ok"] is True
    assert "in LTS" not in r_cat["english"]

    # Genuine dot-notation and qualified CSLib LTS IsTerminal still render accurately
    r_lts_term_dot = translate_lean("theorem dot_term (lts : LTS S L) (s : S) : lts.IsTerminal s := by sorry")
    assert "terminal (has no outgoing transitions) in LTS ‹lts›" in r_lts_term_dot["english"]
    r_lts_term_qual = translate_lean("theorem qual_term (lts : LTS S L) (s : S) : Cslib.LTS.IsTerminal lts s := by sorry")
    assert "terminal (has no outgoing transitions) in LTS ‹lts›" in r_lts_term_qual["english"]

    skill_txt = (REPO_ROOT / "skills" / "gigalean" / "SKILL.md").read_text(encoding="utf-8")
    assert "prefer_cslib" in skill_txt
    assert "lake_manifest" in skill_txt
    assert "Strata-Boole" in skill_txt
    assert "is_cslib_core" in skill_txt


def test_area7_boole_and_cslib_program_verification_bridge() -> None:
    boole_src = """
import StrataBoole.MetaVerifier
open Strata

def findMaxProg : StrataDDM.Program :=
#strata
program Boole;

procedure FindMax(A : Array, n : int) returns (max : int)
spec {
  requires (n >= 1);
  ensures (∀ i:int . 0 <= i && i < n ==> A[i] <= max);
}
{
  max := A[0];
  while (i < n)
    invariant (1 <= i && i <= n)
  {
    i := i + 1;
  }
  assert [done]: (i == n);
};
#end

open Strata.SMT
theorem findMax_smtVCsCorrectBoole : smtVCsCorrectBoole findMaxProg := by
  gen_smt_vcs_boole
"""
    contract = extract_boole_program_contract(boole_src)
    assert contract["is_boole_module"] is True
    assert len(contract["procedures"]) == 1
    proc = contract["procedures"][0]
    assert proc["name"] == "FindMax"
    assert proc["requires"] == ["(n >= 1)"]
    assert len(proc["ensures"]) == 1
    assert proc["loop_count"] == 1
    assert proc["loops_without_invariant"] == 0
    assert len(proc["asserts"]) == 1 and proc["asserts"][0]["label"] == "done"

    audit = audit_boole_verification_unit(
        boole_src,
        axioms_output=(
            "'findMax_smtVCsCorrectBoole' depends on axioms: [propext, Classical.choice, Quot.sound, "
            "findMax_smtVCsCorrectBoole._genSMTVCsBoole_tcbBridge_1_2]"
        ),
    )
    assert audit["trust_level"] == "smt_tcb_bridge"
    assert audit["standard_axioms_only"] is False
    codes = {f["code"] for f in audit["findings"]}
    assert "tcb_bridge_dependency" in codes
    assert "nonstandard_tcb_axiom_observed" in codes

    # Vacuous requires & missing loop invariant detection
    bad_boole = """
#strata
program Boole;
procedure Bad(n : int) returns (r : int)
spec {
  requires (n < 0 && n > 0);
}
{
  while (n > 0) {
    n := n - 1;
  }
};
#end
"""
    bad_audit = audit_boole_verification_unit(bad_boole)
    bad_codes = {f["code"] for f in bad_audit["findings"]}
    assert bad_audit["trust_level"] == "unverified"
    assert "vacuous_requires_precondition" in bad_codes
    assert "missing_ensures_postcondition" in bad_codes
    assert "loop_missing_invariant" in bad_codes
    assert "missing_vc_theorem" in bad_codes

    # Lowering to Strata-Boole round-trips cleanly through the extractor
    lowered_boole = lower_spec_to_boole(
        {
            "name": "clampNonNeg",
            "params": [{"name": "x", "type": "int"}],
            "returns": [{"name": "r", "type": "int"}],
            "requires": ["x >= -100"],
            "ensures": ["r >= 0"],
            "body": ["if (x < 0) { r := 0; } else { r := x; }"],
        }
    )
    lowered_audit = audit_cslib_program_verification(lowered_boole)
    assert lowered_audit["mode"] == "strata_boole"
    assert lowered_audit["trust_level"] == "smt_tcb_bridge"
    assert lowered_audit["contract"]["procedures"][0]["name"] == "clampNonNeg"

    # Lowering to pure zero-TCB Cslib.LTS passes contract extraction & pure_kernel audit
    lowered_lts = lower_spec_to_cslib_lts(
        {
            "namespace": "CslibBridge.Gate",
            "state_type": "GateState",
            "label_type": "GateAct",
            "states": ["closed", "open", "fault"],
            "labels": ["unlock", "lock"],
            "transitions": [
                {"name": "open_gate", "from": "closed", "label": "unlock", "to": "open"},
                {"name": "close_gate", "from": "open", "label": "lock", "to": "closed"},
            ],
            "safe_states": ["closed", "open"],
            "init_state": "closed",
        }
    )
    sem = extract_cslib_semantics_contract(lowered_lts)
    assert sem["is_cslib_module"] is True
    assert sem["families"] == ["lts"]
    assert sem["pure_kernel_eligible"] is True
    lts_audit = audit_cslib_program_verification(
        lowered_lts,
        axioms_output="'CslibBridge.Gate.init_safety_invariant' depends on axioms: [propext, Classical.choice, Quot.sound]",
    )
    assert lts_audit["mode"] == "cslib_operational_semantics"
    assert lts_audit["trust_level"] == "pure_kernel"
    assert lts_audit["standard_axioms_only"] is True
    zero_ax_audit = audit_cslib_program_verification(
        lowered_lts,
        axioms_output="'CslibBridge.Gate.init_safety_invariant' does not depend on any axioms",
    )
    assert zero_ax_audit["trust_level"] == "pure_kernel"
    assert zero_ax_audit["tcb_axioms"] == []
    assert zero_ax_audit["standard_axioms_only"] is True

    # ---- Regression suite for audit soundness & validation edge cases ----
    # 1. Disjunction requires (x < 0 || x >= 10) is NOT vacuous; conjunction (x < 0 && x >= 0) IS vacuous;
    #    VC theorem with typed binders matches; string literals containing "sorry"/"axiom" are ignored;
    #    nested `{}` inside spec {} parses cleanly; compiler warning prose in axioms_output is ignored.
    disj_boole = """
import StrataBoole.MetaVerifier
def okProg : StrataDDM.Program :=
#strata
program Boole;
procedure RangeCheck(x : int) returns (r : int)
spec {
  requires (x < 0 || x >= 10);
  ensures (r == x);
}
{
  r := x;
};
#end
def docMsg : String := "never use sorry or axiom here"
theorem okProg_vc (h : True) : smtVCsCorrectBoole okProg := by
  gen_smt_vcs_boole
"""
    disj_audit = audit_boole_verification_unit(
        disj_boole,
        axioms_output=(
            "warning: unused variable 'h'\n"
            "'okProg_vc' depends on axioms: [propext, Classical.choice, Quot.sound, "
            "okProg_vc._genSMTVCsBoole_tcbBridge_1_0]"
        ),
    )
    disj_codes = {f["code"] for f in disj_audit["findings"]}
    assert "vacuous_requires_precondition" not in disj_codes
    assert "unproved_escape_hatch" not in disj_codes
    assert "missing_vc_theorem" not in disj_codes
    assert "unknown_nonstandard_axiom" not in disj_codes
    assert disj_audit["trust_level"] == "smt_tcb_bridge"

    # 2. Unknown custom non-standard axiom -> HIGH severity & unverified (both Boole and CSLib paths)
    unknown_ax_audit = audit_cslib_program_verification(
        lowered_lts,
        axioms_output="'CslibBridge.Gate.init_safety_invariant' depends on axioms: [propext, MyCustom.unsoundAx]",
    )
    assert unknown_ax_audit["trust_level"] == "unverified"
    assert any(f["code"] == "unknown_nonstandard_axiom" and f["severity"] == "high" for f in unknown_ax_audit["findings"])

    # 3. `native_decide` is NOT pure_kernel -> caps at smt_tcb_bridge and sets standard_axioms_only=False
    nd_lts = lowered_lts + "\ntheorem check_dec : 1 + 1 = 2 := by native_decide\n"
    nd_audit = audit_cslib_program_verification(nd_lts)
    assert nd_audit["trust_level"] == "smt_tcb_bridge"
    assert nd_audit["standard_axioms_only"] is False
    assert any(f["code"] == "native_decide_tcb" for f in nd_audit["findings"])

    # 4. Hybrid Boole + CSLib module: strips `#strata` from CSLib contract, propagates HIGH findings, no duplicate axiom findings
    hybrid_src = """
import Cslib.Foundations.Semantics.LTS.Basic
import StrataBoole.MetaVerifier
def badHybridProg : StrataDDM.Program :=
#strata
program Boole;
procedure Vac(x : int) returns (r : int)
spec {
  requires (x < 0 && x >= 0);
  ensures (r == 0);
}
{
  r := 0;
};
#end
theorem hybrid_lts_ok : True := trivial
theorem badHybridProg_vc : smtVCsCorrectBoole badHybridProg := by
  gen_smt_vcs_boole
"""
    hybrid_audit = audit_cslib_program_verification(
        hybrid_src,
        axioms_output="'badHybridProg_vc' depends on axioms: [propext, badHybridProg_vc._genSMTVCsBoole_tcbBridge_1_0]",
    )
    assert hybrid_audit["mode"] == "hybrid_boole_cslib"
    assert hybrid_audit["trust_level"] == "unverified"
    tcb_ax_findings = [f for f in hybrid_audit["findings"] if f["code"] == "nonstandard_tcb_axiom_observed"]
    assert len(tcb_ax_findings) == 1

    # 5. lower_spec_to_cslib_lts validates namespace, transitions, and init/safe states strictly
    import pytest

    base_spec = {
        "namespace": "CslibBridge.Gate",
        "states": ["closed", "open"],
        "labels": ["unlock"],
        "transitions": [{"name": "step_open", "from": "closed", "label": "unlock", "to": "open"}],
        "safe_states": ["closed", "open"],
        "init_state": "closed",
    }
    for bad_override in (
        {"namespace": "Bad Namespace; #eval 1"},
        {"init_state": "nonexistent"},
        {"safe_states": ["open"], "init_state": "closed"},
        {"transitions": [{"name": "bad name!", "from": "closed", "label": "unlock", "to": "open"}]},
        {"transitions": [{"name": "s1", "from": "ghost", "label": "unlock", "to": "open"}]},
        {"transitions": [{"name": "s1", "from": "closed", "label": "bad_act", "to": "open"}]},
        {
            "transitions": [
                {"name": "dup", "from": "closed", "label": "unlock", "to": "open"},
                {"name": "dup", "from": "open", "label": "unlock", "to": "closed"},
            ]
        },
    ):
        bad_spec = {**base_spec, **bad_override}
        with pytest.raises(ValueError):
            lower_spec_to_cslib_lts(bad_spec)
