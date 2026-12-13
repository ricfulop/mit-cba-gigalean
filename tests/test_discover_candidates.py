"""Tests for Lean Zulip candidate extraction and discovery in scripts/discover_candidates.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_discover_module():
    spec = importlib.util.spec_from_file_location(
        "discover_candidates", REPO_ROOT / "scripts" / "discover_candidates.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_discovery_screens_copies_and_rechecks_pins(tmp_path, monkeypatch):
    dc = _load_discover_module()
    pinned = "a" * 40
    items = [
        dict(full_name=name, status=status, source_files=12000, head_sha=pinned, default_branch="main", stars=0)
        for name, status in [("lab/zero", "queued"), ("lab/copy", "duplicate"), ("lab/near", "review_overlap")]
    ]
    items[1].update(duplicate_of="lab/source", reference_sha=pinned)
    items[2].update(overlaps="lab/source", reference_sha=pinned)
    def reference(sha):
        dc.write_json(tmp_path / "api/repos.json", {"repositories": [dict(full_name="lab/source", head_sha=sha)]})
    reference(pinned)
    dc.write_json(tmp_path / "api/discovery_screen.json", {"repositories": items})
    monkeypatch.setattr(dc, "discover_from_reservoir_index", lambda rule: ([], {}))
    monkeypatch.setattr(dc, "gh_api_json", lambda *args: {
        "items": [{"full_name": "lab/copy", "stargazers_count": 300, "language": "Lean"}]
    })
    monkeypatch.setattr(dc, "resolve_remote_head_sha", lambda name, branch: pinned if name == "lab/zero" else "b" * 40)
    report = dc._collect_candidates(tmp_path, include_zulip=False)
    by_name = {r["full_name"]: r for r in report["candidates"]}
    assert set(by_name) == {"lab/zero", "lab/near", "lab/copy"}
    assert by_name["lab/zero"]["content_screen"]["head_sha"] == pinned
    assert "content_screen" not in by_name["lab/near"]
    assert "content_screen" not in by_name["lab/copy"]
    monkeypatch.setattr(dc, "resolve_remote_head_sha", lambda *args: pinned)
    def candidates():
        return {r["full_name"] for r in dc._collect_candidates(tmp_path, include_zulip=False)["candidates"]}
    assert "lab/copy" not in candidates()
    reference("c" * 40)
    assert "lab/copy" in candidates()


def test_extract_zulip_github_mentions_filters_and_ranks():
    dc = _load_discover_module()
    messages = [
        {
            "id": 1,
            "timestamp": 1000,
            "display_recipient": "Project announcements",
            "subject": "Old repo",
            "content": "Check https://github.com/old/repo-too-old.",
        },
        {
            "id": 2,
            "timestamp": 5000,
            "display_recipient": "Project announcements",
            "subject": "Belay SQLite verifier",
            "content": (
                "Announcing https://github.com/vihren-dev/belay.git! "
                "Also ignore https://github.com/sponsors/someone and "
                "https://github.com/already/indexed."
            ),
        },
        {
            "id": 3,
            "timestamp": 5100,
            "display_recipient": "AI authored projects",
            "subject": "Belay follow-up",
            "content": "More proofs in https://github.com/vihren-dev/belay/blob/main/README.md and https://github.com/org/other-lean.",
        },
    ]

    ranked = dc._extract_zulip_github_mentions(
        messages,
        cutoff_ts=2000,
        skip_lower={"already/indexed"},
    )
    assert [r["full_name"] for r in ranked] == ["vihren-dev/belay", "org/other-lean"]
    assert ranked[0]["zulip_mentions"] == 2
    assert ranked[0]["zulip_channel"] == "AI authored projects"
    assert ranked[1]["zulip_mentions"] == 1


def test_discover_from_zulip_channels_verifies_lean_and_canonicalizes(monkeypatch):
    dc = _load_discover_module()

    fake_messages = [
        {
            "id": 10,
            "timestamp": 9_999_999_999,
            "display_recipient": "Project announcements",
            "subject": "New Lean verifiers",
            "content": (
                "1) https://github.com/vihren-dev/belay "
                "2) https://github.com/Verified-zkEVM/VCV-io "
                "3) https://github.com/random/python-only "
                "4) https://github.com/some/forked-lean"
            ),
        }
    ]
    monkeypatch.setattr(dc, "_fetch_zulip_channel_messages", lambda ch, **kw: fake_messages)

    fake_gh = {
        "repos/vihren-dev/belay": {
            "full_name": "vihren-dev/belay",
            "html_url": "https://github.com/vihren-dev/belay",
            "stargazers_count": 15,
            "default_branch": "main",
            "pushed_at": "2026-12-08T12:00:00Z",
            "description": "Lean-based verification of SQLite schema migrations",
            "language": "Lean",
            "topics": ["lean4"],
            "fork": False,
            "private": False,
            "archived": False,
        },
        # Renamed repo canonicalizes to already-indexed Verified-zkEVM/VCVio
        "repos/Verified-zkEVM/VCV-io": {
            "full_name": "Verified-zkEVM/VCVio",
            "language": "Lean",
            "fork": False,
            "private": False,
            "archived": False,
        },
        "repos/random/python-only": {
            "full_name": "random/python-only",
            "language": "Python",
            "topics": [],
            "fork": False,
            "private": False,
            "archived": False,
        },
        "repos/some/forked-lean": {
            "full_name": "some/forked-lean",
            "language": "Lean",
            "fork": True,
            "private": False,
            "archived": False,
        },
    }
    monkeypatch.setattr(dc, "gh_api_json", lambda path, params=None: fake_gh[path])

    cands = dc.discover_from_zulip_channels(
        channels=("Project announcements",),
        lookback_days=30,
        skip_lower={"verified-zkevm/vcvio"},
    )
    assert len(cands) == 1
    assert cands[0]["full_name"] == "vihren-dev/belay"
    assert cands[0]["discovery_source"] == "lean_zulip"
    assert cands[0]["zulip_channel"] == "Project announcements"
    assert cands[0]["zulip_mentions"] == 1
