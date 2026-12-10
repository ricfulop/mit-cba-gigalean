"""Unit tests for VBMVerifiedStore upstream change detection and cascade retraction."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.vbm_bridge import VBMVerifiedStore


def test_same_sha_noop_exact_and_prefix(tmp_path: Path) -> None:
    store = VBMVerifiedStore(tmp_path / "vbm.db")
    full_sha = "70d971189362b2c60fdf625255b49f6629e59e4b"
    store.register_block(
        "b_tau",
        "TauCeti lemma",
        "theorem b_tau : True := trivial",
        deps=[{"repo": "TauCetiProject/TauCeti", "path": "TauCeti/Basic.lean", "pinned_sha": full_sha}],
    )
    # Exact SHA match -> no impact
    res_exact = store.retract_from_changes(
        {"updated_repos": [{"repo": "TauCetiProject/TauCeti", "curr_sha": full_sha}]}
    )
    assert res_exact["audit"]["impacted_blocks"] == []
    assert res_exact["retraction"]["retracted_count"] == 0
    assert store.get_block("b_tau")["status"] == "ACTIVE"

    # 10-char prefix match (matching api/changes.json format) -> no impact
    res_prefix = store.retract_from_changes(
        {"updated_repos": [{"repo": "TauCetiProject/TauCeti", "curr_sha": full_sha[:10]}]}
    )
    assert res_prefix["audit"]["impacted_blocks"] == []
    assert store.get_block("b_tau")["status"] == "ACTIVE"


def test_changed_paths_scoping(tmp_path: Path) -> None:
    store = VBMVerifiedStore(tmp_path / "vbm.db")
    store.register_block(
        "b_hit",
        "Uses changed file",
        "theorem b_hit : True := trivial",
        deps=[{"repo": "TauCetiProject/TauCeti", "path": "TauCeti/Target.lean", "pinned_sha": "aaaaaaa111"}],
    )
    store.register_block(
        "b_safe",
        "Uses untouched file in same repo",
        "theorem b_safe : True := trivial",
        deps=[{"repo": "TauCetiProject/TauCeti", "path": "TauCeti/Other.lean", "pinned_sha": "aaaaaaa111"}],
    )
    res = store.retract_from_changes(
        {
            "updated_repos": [
                {
                    "repo": "TauCetiProject/TauCeti",
                    "curr_sha": "bbbbbbb222",
                    "changed_paths": ["TauCeti/Target.lean"],
                }
            ]
        }
    )
    assert res["retraction"]["retracted_blocks"] == ["b_hit"]
    assert res["retraction"]["surviving_poisoned"] == 0
    assert store.get_block("b_hit")["status"] == "RETRACTED"
    assert store.get_block("b_safe")["status"] == "ACTIVE"


def test_diamond_and_depth8_cascade_with_unrelated_controls(tmp_path: Path) -> None:
    store = VBMVerifiedStore(tmp_path / "vbm.db")
    # Diamond: root -> (left, right) -> join -> chain_5..chain_8
    store.register_block(
        "b_root",
        "Root megatheorem user",
        "theorem b_root : True := trivial",
        deps=[
            {
                "repo": "google-deepmind/formal-papers",
                "path": "PaperLib/Ramsey.lean",
                "pinned_sha": "sha_old_111",
                "is_megatheorem": True,
            }
        ],
    )
    store.register_block(
        "b_left",
        "Left diamond branch",
        "theorem b_left : True := b_root",
        deps=[{"repo": "vbm", "path": "b_root", "pinned_sha": "local"}],
    )
    store.register_block(
        "b_right",
        "Right diamond branch",
        "theorem b_right : True := b_root",
        deps=[{"repo": "clm", "path": "b_root", "pinned_sha": "local"}],
    )
    store.register_block(
        "b_join",
        "Diamond join",
        "theorem b_join : True := by exact b_left",
        deps=[
            {"repo": "vbm", "path": "b_left", "pinned_sha": "local"},
            {"repo": "vbm", "path": "b_right", "pinned_sha": "local"},
        ],
    )
    prev = "b_join"
    expected = {"b_root", "b_left", "b_right", "b_join"}
    for depth in range(5, 9):
        bid = f"b_chain_{depth}"
        store.register_block(
            bid,
            f"Depth {depth}",
            f"theorem {bid} : True := {prev}",
            deps=[{"repo": "vbm", "path": prev, "pinned_sha": "local"}],
        )
        expected.add(bid)
        prev = bid

    # Independent control blocks
    store.register_block(
        "ctrl_1",
        "Mathlib control",
        "theorem ctrl_1 : 1 = 1 := rfl",
        deps=[{"repo": "leanprover-community/mathlib4", "path": "Mathlib/Init/Zero.lean", "pinned_sha": "math_sha"}],
    )
    store.register_block(
        "ctrl_2",
        "Control dependent",
        "theorem ctrl_2 : 1 = 1 := ctrl_1",
        deps=[{"repo": "vbm", "path": "ctrl_1", "pinned_sha": "local"}],
    )

    # Unknown curr_sha (None) fails closed
    res = store.retract_from_changes(
        {
            "updated_repos": [
                {"repo": "google-deepmind/formal-papers", "curr_sha": None},
                {"repo": "leanprover-community/mathlib4", "curr_sha": "math_sha"},
            ]
        },
        reason="@[megatheorem] upstream discharged",
    )
    assert set(res["retraction"]["retracted_blocks"]) == expected
    assert res["retraction"]["cascade_hops"] == 7
    assert res["retraction"]["surviving_poisoned"] == 0
    for bid in expected:
        assert store.get_block(bid)["status"] == "RETRACTED"
    assert store.get_block("ctrl_1")["status"] == "ACTIVE"
    assert store.get_block("ctrl_2")["status"] == "ACTIVE"

    # Idempotent second run does nothing
    res2 = store.retract_from_changes(
        {"updated_repos": [{"repo": "google-deepmind/formal-papers", "curr_sha": "sha_new_222"}]}
    )
    assert res2["retraction"]["retracted_count"] == 0
    assert res2["retraction"]["surviving_poisoned"] == 0


def test_mixed_sha_pins_same_path_does_not_over_retract(tmp_path: Path) -> None:
    store = VBMVerifiedStore(tmp_path / "vbm.db")
    old_sha = "1111111aaaaaaa"
    curr_sha = "2222222bbbbbbb"
    store.register_block(
        "stale_blk",
        "Pinned to stale revision",
        "theorem stale_blk : True := trivial",
        deps=[{"repo": "TauCetiProject/TauCeti", "path": "TauCeti/Shared.lean", "pinned_sha": old_sha}],
    )
    store.register_block(
        "child_blk",
        "Depends on stale_blk",
        "theorem child_blk : True := stale_blk",
        deps=[{"repo": "vbm", "path": "stale_blk", "pinned_sha": "local"}],
    )
    store.register_block(
        "fresh_blk",
        "Already pinned to curr_sha",
        "theorem fresh_blk : True := trivial",
        deps=[{"repo": "TauCetiProject/TauCeti", "path": "TauCeti/Shared.lean", "pinned_sha": curr_sha}],
    )
    res = store.retract_from_changes(
        {"updated_repos": [{"repo": "TauCetiProject/TauCeti", "curr_sha": curr_sha}]}
    )
    assert res["retraction"]["retracted_blocks"] == ["child_blk", "stale_blk"]
    assert res["retraction"]["surviving_poisoned"] == 0
    assert store.get_block("stale_blk")["status"] == "RETRACTED"
    assert store.get_block("child_blk")["status"] == "RETRACTED"
    assert store.get_block("fresh_blk")["status"] == "ACTIVE"
