"""Tests for GigaLean trending inference (`scripts/build_trending.py`) and `/api/v1/trending`."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.build_trending import build_trending


def test_build_trending_scores_stars_and_proof_velocity(tmp_path: Path):
    api_dir = tmp_path / "api"
    api_dir.mkdir(parents=True)

    now = datetime(2026, 12, 10, 1, 0, 0, tzinfo=timezone.utc)
    t24 = now - timedelta(hours=24)
    t72 = now - timedelta(hours=72)

    cur_repos = {
        "acme/star-rocket": {
            "full_name": "acme/star-rocket",
            "html_url": "https://github.com/acme/star-rocket",
            "stars": 500,
            "formal_files": 40,
            "head_sha": "sha3",
            "pushed_at": (now - timedelta(hours=2)).isoformat(),
            "primary_domain": "computer-science-verification",
            "description": "Fast-rising verification repo",
        },
        "lab/active-prover": {
            "full_name": "lab/active-prover",
            "html_url": "https://github.com/lab/active-prover",
            "stars": 25,
            "formal_files": 1200,
            "head_sha": "p3",
            "pushed_at": (now - timedelta(hours=1)).isoformat(),
            "primary_domain": "algebra",
            "description": "High-velocity Lean 4 formalization",
        },
        "old/quiet-lib": {
            "full_name": "old/quiet-lib",
            "html_url": "https://github.com/old/quiet-lib",
            "stars": 1000,
            "formal_files": 500,
            "head_sha": "q1",
            "pushed_at": (now - timedelta(days=30)).isoformat(),
            "primary_domain": "analysis",
            "description": "Dormant repo",
        },
    }

    prev_24 = {
        "acme/star-rocket": {"full_name": "acme/star-rocket", "stars": 200, "formal_files": 38, "head_sha": "sha2"},
        "lab/active-prover": {"full_name": "lab/active-prover", "stars": 20, "formal_files": 400, "head_sha": "p2"},
        "old/quiet-lib": {"full_name": "old/quiet-lib", "stars": 1000, "formal_files": 500, "head_sha": "q1"},
    }
    prev_72 = {
        "acme/star-rocket": {"full_name": "acme/star-rocket", "stars": 150, "formal_files": 30, "head_sha": "sha1"},
        "lab/active-prover": {"full_name": "lab/active-prover", "stars": 15, "formal_files": 100, "head_sha": "p1"},
        "old/quiet-lib": {"full_name": "old/quiet-lib", "stars": 1000, "formal_files": 500, "head_sha": "q1"},
    }

    (api_dir / "repos.json").write_text(
        json.dumps({"generated_at_utc": now.isoformat(), "repositories": list(cur_repos.values())}),
        encoding="utf-8",
    )
    (api_dir / "profiles.json").write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "handle": "jane-doe",
                        "display_name": "Jane Doe",
                        "entity_type": "researcher",
                        "attributions": [{"repo": "acme/star-rocket"}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    doc = build_trending(
        tmp_path,
        include_hn=False,
        limit=10,
        snapshots_override=[(now, cur_repos), (t24, prev_24), (t72, prev_72)],
    )

    assert doc["snapshots_analyzed"] == 3
    assert doc["window_24h_hours"] == 24.0
    assert doc["overall"][0]["repo"] == "acme/star-rocket"
    assert doc["overall"][0]["stars_delta_24h"] == 300
    assert doc["overall"][0]["researcher_handle"] == "jane-doe"
    assert doc["stars"][0]["repo"] == "acme/star-rocket"
    assert doc["proofs"][0]["repo"] == "lab/active-prover"
    assert doc["proofs"][0]["files_delta_24h"] == 800
    assert doc["proofs"][0]["updates_72h"] == 2
    # Dormant repo with zero deltas should not appear in surging stars or active proofs
    assert all(x["repo"] != "old/quiet-lib" for x in doc["stars"])
    assert all(x["repo"] != "old/quiet-lib" for x in doc["proofs"])


def test_build_trending_respects_registry_trending_exclude(tmp_path: Path):
    api_dir = tmp_path / "api"
    cfg_dir = tmp_path / "config"
    api_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)

    now = datetime(2026, 12, 21, 1, 0, 0, tzinfo=timezone.utc)
    t24 = now - timedelta(hours=24)

    cur_repos = {
        "anthropics/rattle": {
            "full_name": "anthropics/rattle",
            "html_url": "https://github.com/anthropics/rattle",
            "stars": 26000,
            "formal_files": 643,
            "head_sha": "r2",
            "pushed_at": (now - timedelta(hours=1)).isoformat(),
            "primary_domain": "tactics-meta-infrastructure",
            "description": "Excluded repo",
        },
        "openai/math": {
            "full_name": "openai/math",
            "html_url": "https://github.com/openai/math",
            "stars": 21800,
            "formal_files": 235903,
            "head_sha": "m2",
            "pushed_at": (now - timedelta(hours=2)).isoformat(),
            "primary_domain": "tactics-meta-infrastructure",
            "description": "Included repo",
        },
    }
    prev_24 = {
        "anthropics/rattle": {"full_name": "anthropics/rattle", "stars": 21000, "formal_files": 600, "head_sha": "r1"},
        "openai/math": {"full_name": "openai/math", "stars": 21400, "formal_files": 212000, "head_sha": "m1"},
    }

    (cfg_dir / "registry.json").write_text(
        json.dumps({"trending_exclude": ["Anthropics/Rattle"]}),
        encoding="utf-8",
    )
    (api_dir / "repos.json").write_text(
        json.dumps({"generated_at_utc": now.isoformat(), "repositories": list(cur_repos.values())}),
        encoding="utf-8",
    )

    doc = build_trending(
        tmp_path,
        include_hn=False,
        limit=10,
        snapshots_override=[(now, cur_repos), (t24, prev_24)],
    )

    assert doc["total_repos_scored"] == 1
    for bucket in ("overall", "stars", "proofs"):
        repos = [x["repo"] for x in doc[bucket]]
        assert "anthropics/rattle" not in repos
        assert "openai/math" in repos


def test_repo_registry_excludes_rattle_from_trending():
    repo_root = Path(__file__).resolve().parents[1]
    reg = json.loads((repo_root / "config" / "registry.json").read_text(encoding="utf-8"))
    excluded = {str(x).strip().lower() for x in reg.get("trending_exclude") or []}
    assert "anthropics/rattle" in excluded

    trending = json.loads((repo_root / "api" / "trending.json").read_text(encoding="utf-8"))
    for bucket in ("overall", "stars", "proofs"):
        assert all(
            str(item.get("repo") or "").strip().lower() != "anthropics/rattle"
            for item in trending.get(bucket) or []
        )


def test_asgi_get_trending_filters_registry_excludes(tmp_path: Path):
    from gigalean.asgi_app import ProductionGigaLeanRuntime

    (tmp_path / "api").mkdir(parents=True)
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "config" / "registry.json").write_text(
        json.dumps({"trending_exclude": ["anthropics/rattle"]}),
        encoding="utf-8",
    )
    (tmp_path / "api" / "trending.json").write_text(
        json.dumps(
            {
                "overall": [
                    {"repo": "anthropics/rattle", "domain": "tactics-meta-infrastructure"},
                    {"repo": "openai/math", "domain": "tactics-meta-infrastructure"},
                ],
                "stars": [
                    {"repo": "anthropics/rattle", "domain": "tactics-meta-infrastructure"},
                    {"repo": "openai/math", "domain": "tactics-meta-infrastructure"},
                ],
                "proofs": [{"repo": "openai/math", "domain": "tactics-meta-infrastructure"}],
            }
        ),
        encoding="utf-8",
    )

    rt = ProductionGigaLeanRuntime.__new__(ProductionGigaLeanRuntime)
    rt.repo_root = tmp_path
    rt._trending_cache = None

    res = rt.get_trending(category="overall", limit=10)
    assert [x["repo"] for x in res["overall"]] == ["openai/math"]
    assert [x["repo"] for x in res["stars"]] == ["openai/math"]
    assert [x["repo"] for x in res["items"]] == ["openai/math"]
