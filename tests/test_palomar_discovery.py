"""Unit tests for Palomar Registry auto-discovery and badge metadata propagation."""

from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

from gigalean.crawler import (
    discover_repos,
    load_sticky_discovered_repos,
    parse_palomar_entries,
)


def test_parse_palomar_entries_aggregates_and_filters() -> None:
    entries = [
        {
            "id": "PALOMAR-2026-12-10-000059",
            "version": 1,
            "status": "registered",
            "source_omitted": False,
            "published_at": "2026-12-10T22:04:44Z",
            "title": "Written on the Wall II bounds",
            "abstract": "Graph theory bounds in Lean 4.",
            "classification": {"arxiv": ["math.CO"], "msc2020": ["05C69"]},
            "source": {"repository": "johnny-emp/WOWII", "commit": "abc123"},
            "trust": {"level": "high"},
        },
        {
            "id": "PALOMAR-2026-12-10-000010",
            "version": 2,
            "status": "registered",
            "source_omitted": False,
            "published_at": "2026-12-10T10:00:00Z",
            "title": "Conjecture A",
            "abstract": "Proof A",
            "source": {"repository": "miraleung/formal-conjectures-proofs"},
            "trust": {"level": "qualified"},
        },
        {
            "id": "PALOMAR-2026-12-10-000020",
            "version": 1,
            "status": "registered",
            "source_omitted": False,
            "published_at": "2026-12-10T18:00:00Z",
            "title": "Conjecture B",
            "abstract": "Proof B",
            "source": {"repository": "MiraLeung/formal-conjectures-proofs"},
            "trust": {"level": "high"},
        },
        # Should be filtered: PalomarArchive fork
        {
            "id": "PALOMAR-2026-12-10-000099",
            "version": 1,
            "status": "registered",
            "source": {"repository": "PalomarArchive/foo--bar"},
            "trust": {"level": "high"},
        },
        # Should be filtered: source_omitted
        {
            "id": "PALOMAR-2026-12-10-000098",
            "version": 1,
            "status": "registered",
            "source_omitted": True,
            "source": {"repository": "private/hidden-repo"},
            "trust": {"level": "high"},
        },
        # Should be filtered: excluded repo
        {
            "id": "PALOMAR-2026-12-10-000097",
            "version": 1,
            "status": "registered",
            "source": {"repository": "excluded/bad-repo"},
            "trust": {"level": "high"},
        },
        # Should be filtered: withdrawn status
        {
            "id": "PALOMAR-2026-12-10-000096",
            "version": 1,
            "status": "withdrawn",
            "source": {"repository": "someone/withdrawn-repo"},
            "trust": {"level": "high"},
        },
    ]

    rule = {
        "type": "palomar_registry",
        "site_url": "https://palomar-registry.org",
        "trust_levels": ["high", "qualified"],
        "max_repos": 10,
        "exclude": ["excluded/bad-repo"],
        "tier": "community-discovered",
        "proof_assistant": "lean4",
    }

    cfgs, meta_by_lower = parse_palomar_entries(entries, rule)
    assert [c["full_name"] for c in cfgs] == [
        "miraleung/formal-conjectures-proofs",
        "johnny-emp/WOWII",
    ]

    mira = cfgs[0]
    assert mira["palomar_verified"] is True
    assert mira["palomar_entries_count"] == 2
    assert mira["palomar_trust"] == "high"
    assert mira["palomar_latest_id"] == "PALOMAR-2026-12-10-000020"
    assert mira["palomar_url"] == "https://palomar-registry.org/entry?id=PALOMAR-2026-12-10-000020&version=1"
    assert mira["discovery_source"] == "palomar_registry"

    assert set(meta_by_lower.keys()) == {
        "miraleung/formal-conjectures-proofs",
        "johnny-emp/wowii",
    }


def test_discover_repos_stamps_curated_and_adds_new_palomar_repos(tmp_path: Path) -> None:
    registry = {
        "tiers": [
            {"slug": "formalized-papers"},
            {"slug": "community-discovered"},
        ],
        "curated_repos": [
            {
                "full_name": "NousResearch/math-and-science",
                "tier": "formalized-papers",
                "proof_assistant": "lean4",
                "default_domain": "formalized-papers-general",
            }
        ],
        "auto_discover": [
            {
                "type": "palomar_registry",
                "base_url": "https://data.palomar-registry.org",
                "site_url": "https://palomar-registry.org",
                "max_repos": 50,
            }
        ],
    }

    fake_cfgs = [
        {
            "full_name": "NousResearch/math-and-science",
            "tier": "community-discovered",
            "proof_assistant": "lean4",
            "default_domain": "formalized-papers-general",
            "auto_discovered": True,
            "discovery_source": "palomar_registry",
            "palomar_verified": True,
            "palomar_trust": "high",
            "palomar_entries_count": 3,
            "palomar_latest_id": "PALOMAR-2026-12-10-000001",
            "palomar_url": "https://palomar-registry.org/entry?id=PALOMAR-2026-12-10-000001&version=1",
        },
        {
            "full_name": "jquesnelle/deterministic-factoring-l12-almost-all-lean",
            "tier": "community-discovered",
            "proof_assistant": "lean4",
            "default_domain": "number-theory",
            "auto_discovered": True,
            "discovery_source": "palomar_registry",
            "palomar_verified": True,
            "palomar_trust": "high",
            "palomar_entries_count": 1,
            "palomar_latest_id": "PALOMAR-2026-12-10-000002",
            "palomar_url": "https://palomar-registry.org/entry?id=PALOMAR-2026-12-10-000002&version=1",
        },
    ]
    fake_meta = {
        c["full_name"].lower(): {
            "palomar_verified": True,
            "palomar_trust": c["palomar_trust"],
            "palomar_entries_count": c["palomar_entries_count"],
            "palomar_latest_id": c["palomar_latest_id"],
            "palomar_url": c["palomar_url"],
        }
        for c in fake_cfgs
    }

    with (
        mock.patch("gigalean.crawler.discover_from_palomar_registry", return_value=(fake_cfgs, fake_meta)),
        mock.patch("gigalean.crawler.gh_api_json", return_value={"size": 100}),
    ):
        cfgs, _ = discover_repos(registry, repo_root=tmp_path)

    by_name = {c["full_name"]: c for c in cfgs}
    # Curated repo keeps its curated tier and auto_discovered=False, while gaining palomar_verified!
    nous = by_name["NousResearch/math-and-science"]
    assert nous["tier"] == "formalized-papers"
    assert nous["auto_discovered"] is False
    assert nous["palomar_verified"] is True
    assert nous["palomar_entries_count"] == 3

    # New Palomar repo is added as auto-discovered.
    jq = by_name["jquesnelle/deterministic-factoring-l12-almost-all-lean"]
    assert jq["auto_discovered"] is True
    assert jq["discovery_source"] == "palomar_registry"
    assert jq["palomar_verified"] is True


def test_sticky_discovered_preserves_palomar_metadata(tmp_path: Path) -> None:
    api_dir = tmp_path / "api"
    api_dir.mkdir(parents=True)
    (api_dir / "repos.json").write_text(
        json.dumps(
            {
                "repositories": [
                    {
                        "full_name": "johnny-emp/WOWII",
                        "tier": "community-discovered",
                        "proof_assistant": "lean4",
                        "default_domain": "combinatorics",
                        "formal_files": 4,
                        "auto_discovered": True,
                        "discovery_source": "palomar_registry",
                        "palomar_verified": True,
                        "palomar_trust": "high",
                        "palomar_entries_count": 1,
                        "palomar_latest_id": "PALOMAR-2026-12-10-000059",
                        "palomar_url": "https://palomar-registry.org/entry?id=PALOMAR-2026-12-10-000059&version=1",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    sticky = load_sticky_discovered_repos(tmp_path, set(), {"community-discovered"})
    assert len(sticky) == 1
    assert sticky[0]["palomar_verified"] is True
    assert sticky[0]["palomar_latest_id"] == "PALOMAR-2026-12-10-000059"
    assert sticky[0]["palomar_url"].startswith("https://palomar-registry.org/entry?")
