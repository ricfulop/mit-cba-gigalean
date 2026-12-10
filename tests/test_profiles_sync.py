"""Tests for incremental snapshot syncing in GigaLeanProfileStore.ensure_seeded()."""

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
                "entity_type": "researcher",
                "claimed": False,
                "verified_level": "unclaimed",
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
                        "decl_count": 100,
                        "verified": True,
                        "evidence": "owner",
                    }
                ],
            }
        ],
    }
    (api_dir / "profiles.json").write_text(json.dumps(snap1), encoding="utf-8")

    db_path = tmp_path / "profiles.db"
    store = GigaLeanProfileStore(tmp_path, db_path=db_path)
    store.ensure_seeded()

    # Simulate user claiming @alice and customizing bio & display_name
    store.upsert_profile(
        "alice",
        {
            "display_name": "Dr. Alice Custom",
            "bio": "User-edited custom bio",
            "affiliation": "MIT CBA",
            "claimed": True,
            "verified_level": "github_verified",
        },
    )

    # Now api/profiles.json gets updated with a new org (@newlab) and a second repo for @alice
    snap2 = {
        "generated_at_utc": "2026-12-10T01:30:00Z",
        "profile_count": 2,
        "attribution_count": 3,
        "profiles": [
            {
                "handle": "alice",
                "display_name": "Alice Snapshot Overwrite Attempt",
                "bio": "Should not overwrite claimed bio",
                "affiliation": "Old Org",
                "entity_type": "researcher",
                "claimed": False,
                "verified_level": "unclaimed",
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
                        "file_count": 12,
                        "decl_count": 150,
                        "verified": True,
                        "evidence": "owner",
                    },
                    {
                        "role": "repo_owner",
                        "repo": "alice/repo2",
                        "path": "",
                        "paper_id": "",
                        "file_count": 25,
                        "decl_count": 250,
                        "verified": True,
                        "evidence": "owner",
                    },
                ],
            },
            {
                "handle": "newlab",
                "display_name": "New Formal Lab",
                "bio": "Formal verification lab",
                "affiliation": "Cambridge",
                "entity_type": "org",
                "claimed": False,
                "verified_level": "unclaimed",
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
                        "repo": "newlab/core",
                        "path": "",
                        "paper_id": "",
                        "file_count": 42,
                        "decl_count": 500,
                        "verified": True,
                        "evidence": "owner",
                    }
                ],
            },
        ],
    }
    (api_dir / "profiles.json").write_text(json.dumps(snap2), encoding="utf-8")

    # New GigaLeanProfileStore instance pointing at the same persistent DB should incrementally merge snap2
    store2 = GigaLeanProfileStore(tmp_path, db_path=db_path)
    store2.ensure_seeded()

    alice = store2.get_profile("alice")
    assert alice is not None
    assert alice["display_name"] == "Dr. Alice Custom"
    assert alice["bio"] == "User-edited custom bio"
    assert alice["claimed"] is True
    alice_repos = {a["repo"] for a in alice["attributions"]}
    assert alice_repos == {"alice/repo1", "alice/repo2"}

    newlab = store2.get_profile("newlab")
    assert newlab is not None
    assert newlab["entity_type"] == "org"
    assert newlab["display_name"] == "New Formal Lab"
    assert [a["repo"] for a in newlab["attributions"]] == ["newlab/core"]
