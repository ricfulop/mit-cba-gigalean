"""Tests for incremental profile snapshot syncing in gigalean/profiles.py."""

from __future__ import annotations

import json
from pathlib import Path

from gigalean.profiles import GigaLeanProfileStore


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
    assert store.summary()["total_profiles"] == 1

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
    assert store2.summary()["total_profiles"] == 2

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
