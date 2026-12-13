"""Tests for incremental profile snapshot syncing in gigalean/profiles.py."""

from __future__ import annotations

import json
from pathlib import Path

from gigalean.profiles import GigaLeanProfileStore
from scripts import build_profiles_index


NEIL = "neil-gershenfeld"
FUZZY_REPO = "ricfulop/fuzzy-null-cone-gravity"
GIGALEAN = {
    "paper_id": "mit-cba:gigalean",
    "title": "GigaLean: Toward a Global Library of Formal Knowledge",
    "url": "https://gigalean.org/paper/gigalean_paper.pdf",
    "authors": "Ric Fulop and Neil Gershenfeld",
}


def test_gigalean_paper_only_credit_in_snapshot_profile_and_feed(tmp_path, monkeypatch):
    api = tmp_path / "api"
    api.mkdir()
    repos = [{"full_name": FUZZY_REPO, "formal_files": 529}]
    (api / "repos.json").write_text(json.dumps({"repositories": repos}))
    monkeypatch.setattr(build_profiles_index, "_fetch_decl_counts", lambda root: {FUZZY_REPO: 23002})
    monkeypatch.setattr(build_profiles_index, "_fetch_openalex_author", lambda **kwargs: None)
    snap = build_profiles_index.build_profiles_snapshot(tmp_path, fetch_github=False)
    profiles = {p["handle"]: p for p in snap["profiles"]}
    credit, = profiles[NEIL]["attributions"]
    assert (credit["paper_id"], credit["repo"], credit["file_count"], credit["decl_count"]) == (
        "mit-cba:gigalean", "", 0, 0,
    )
    assert credit["role"] == "paper_author"
    assert GIGALEAN.items() <= credit.items()
    assert credit in profiles["ricfulop"]["attributions"]
    assert [p["handle"] for p in snap["repo_researchers"][FUZZY_REPO]] == ["ricfulop"]

    (api / "profiles.json").write_text(json.dumps(snap))
    store = GigaLeanProfileStore(tmp_path, tmp_path / "profiles.db")
    neil = store.get_profile(NEIL)
    assert not neil["claimed"] and not neil["repositories"]
    assert neil["stats"]["formal_files"] == neil["stats"]["decl_count"] == 0
    paper, = neil["papers"]
    assert GIGALEAN.items() <= paper.items()
    authors = store.get_attributions(paper_id="mit-cba:gigalean")
    assert {a["handle"] for a in authors} == {NEIL, "ricfulop"}
    ric, = store.get_attributions(repo=FUZZY_REPO)
    assert ric["handle"] == "ricfulop"
    assert set(ric["roles"]) == {"repo_owner", "paper_author", "formalizer"}
    assert store.follow("ricfulop", NEIL)[0]
    item, = store.following_feed("ricfulop")["items"]
    assert GIGALEAN.items() <= item.items()
    assert item["html_url"] == GIGALEAN["url"] and not item["repo"]


def test_gigalean_upgrade_retires_only_unchanged_generated_credit(tmp_path):
    old = {
        "role": "paper_author", "repo": FUZZY_REPO, "path": "", "paper_id": "mit-cba:fuzzy-gravity",
        "verified": True, "file_count": 529, "decl_count": 23002, "evidence": "MIT CBA co-author",
    }
    corrected = {"handle": NEIL, "attributions": [
        {**GIGALEAN, "role": "paper_author", "repo": "", "path": "", "verified": True},
    ]}
    store = GigaLeanProfileStore(tmp_path, tmp_path / "profiles.db")
    store.import_snapshot([{"handle": NEIL, "attributions": [old]}])
    assert store.get_profile(NEIL)["stats"]["formal_files"] == 529
    store.import_snapshot([corrected])
    store.import_snapshot([corrected])
    assert store.get_attributions(repo=FUZZY_REPO) == []
    assert [a["paper_id"] for a in store.get_profile(NEIL)["attributions"]] == ["mit-cba:gigalean"]

    edits = [{**old, "evidence": "Researcher note"}, {**old, "path": "Example.lean"}]
    with store._connect() as conn:
        conn.execute("UPDATE profiles SET claimed = 1, bio = 'My bio' WHERE handle = ?", (NEIL,))
    store.import_snapshot([{"handle": NEIL, "attributions": edits}])
    store.import_snapshot([corrected])
    neil = store.get_profile(NEIL)
    assert neil["claimed"] and neil["bio"] == "My bio"
    assert {a["path"]: a for a in neil["attributions"] if a["repo"]} == {a["path"]: a for a in edits}


def test_ensure_seeded_merges_updated_snapshot_without_overwriting_claimed(tmp_path: Path):
    api_dir = tmp_path / "api"
    api_dir.mkdir(parents=True)
    (api_dir / "repos.json").write_text(json.dumps({"repositories": []}), encoding="utf-8")

    snap1 = {
        "generated_at_utc": "2026-12-09T00:00:00Z",
        "profile_count": 1,
        "attribution_count": 1,
        "profiles": [
            {
                "handle": "alice",
                "display_name": "Alice Original",
                "bio": "Initial bio",
                "affiliation": "MIT",
                "location": "Cambridge",
                "avatar_url": "https://example.com/a.png",
                "website_url": "",
                "entity_type": "researcher",
                "claimed": False,
                "verified_level": "unclaimed",
                "metrics": {},
                "connected_accounts": [
                    {
                        "provider": "github",
                        "external_id": "alice",
                        "external_handle": "alice",
                        "external_url": "https://github.com/alice",
                        "verified": False,
                    }
                ],
                "attributions": [
                    {
                        "role": "repo_owner",
                        "repo": "alice/repo1",
                        "path": "",
                        "paper_id": "",
                        "file_count": 10,
                        "decl_count": 50,
                        "verified": True,
                        "evidence": "GitHub repository owner (@alice)",
                    }
                ],
            }
        ],
    }
    (api_dir / "profiles.json").write_text(json.dumps(snap1), encoding="utf-8")

    db_path = tmp_path / "profiles.db"
    store = GigaLeanProfileStore(repo_root=tmp_path, db_path=db_path)
    store.ensure_seeded()
    assert store.list_profiles()["total"] == 1

    # Simulate user claiming @alice and editing bio/display_name
    with store._connect() as conn:
        conn.execute(
            "UPDATE profiles SET claimed = 1, verified_level = 'github_verified', "
            "display_name = 'Alice Custom', bio = 'User edited bio' WHERE handle = 'alice'"
        )

    # Updated snapshot adds a new lab (@newlab) and a second repo for @alice
    snap2 = {
        "generated_at_utc": "2026-12-10T01:00:00Z",
        "profile_count": 2,
        "attribution_count": 3,
        "profiles": [
            {
                **snap1["profiles"][0],
                "display_name": "Alice Snapshot Overwrite Attempt",
                "bio": "Should not overwrite claimed bio",
                "attributions": snap1["profiles"][0]["attributions"]
                + [
                    {
                        "role": "repo_owner",
                        "repo": "alice/repo2",
                        "path": "",
                        "paper_id": "",
                        "file_count": 25,
                        "decl_count": 100,
                        "verified": True,
                        "evidence": "GitHub repository owner (@alice)",
                    }
                ],
            },
            {
                "handle": "newlab",
                "display_name": "New Lab",
                "bio": "Formal verification lab",
                "affiliation": "MIT CBA",
                "location": "Cambridge, MA",
                "avatar_url": "https://example.com/lab.png",
                "website_url": "https://newlab.org",
                "entity_type": "org",
                "claimed": False,
                "verified_level": "unclaimed",
                "metrics": {},
                "connected_accounts": [
                    {
                        "provider": "github",
                        "external_id": "newlab",
                        "external_handle": "newlab",
                        "external_url": "https://github.com/newlab",
                        "verified": False,
                    }
                ],
                "attributions": [
                    {
                        "role": "repo_owner",
                        "repo": "newlab/proofs",
                        "path": "",
                        "paper_id": "",
                        "file_count": 42,
                        "decl_count": 200,
                        "verified": True,
                        "evidence": "GitHub repository owner (@newlab)",
                    }
                ],
            },
        ],
    }
    (api_dir / "profiles.json").write_text(json.dumps(snap2), encoding="utf-8")

    # Re-open store against the same persistent DB -> should auto-import snap2!
    store2 = GigaLeanProfileStore(repo_root=tmp_path, db_path=db_path)
    store2.ensure_seeded()
    assert store2.list_profiles()["total"] == 2

    alice = store2.get_profile("alice")
    assert alice is not None
    assert alice["display_name"] == "Alice Custom"
    assert alice["bio"] == "User edited bio"
    assert alice["claimed"] is True
    assert len(alice["attributions"]) == 2

    newlab = store2.get_profile("newlab")
    assert newlab is not None
    assert newlab["entity_type"] == "org"
    assert newlab["display_name"] == "New Lab"
    assert newlab["bio"] == "Formal verification lab"
    assert len(newlab["attributions"]) == 1
