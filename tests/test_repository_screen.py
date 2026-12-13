"""Regression coverage for Git object screening and bounded admission."""

import hashlib
import json
from pathlib import Path

import pytest

from gigalean import crawler
from gigalean.common import read_json, write_json
from gigalean.repository_screen import ContentIndex, Fingerprint, screen_repositories

SHA = "a" * 40
REV = "b" * 40
ROOT = Path(__file__).resolve().parents[1]
RULE = next(r for r in read_json(ROOT / "config/registry.json")["auto_discover"] if r["type"] == "active_lean")


def ids(start=0, count=100):
    return {f"Lib/{i}.lean": hashlib.sha1(str(start + i).encode()).hexdigest() for i in range(count)}


def rec(name, source="active_lean"):
    return dict(full_name=name, discovery_source=source, auto_discovered=True, head_sha=SHA, formal_files=100)


def test_git_tree_preserves_unicode_and_ignores_submodules_and_symlinks():
    path = "lean/OAI/Analysis/Kappa₁.lean"
    raw = (f"100644 blob {SHA}\t{path}\0"
           f"120000 blob {SHA}\tLink.lean\0"
           f"160000 commit {REV}\tExternal.lean\0").encode()
    assert crawler.parse_git_tree(raw) == ([path], {path: SHA})


def test_identical_paths_different_contents_and_renamed_copy(tmp_path):
    records = [rec(n) for n in ("a/main", "b/copy", "c/distinct", "d/partial", "e/partial")]
    sample = ids()
    fingerprints = {
        "a/main": Fingerprint.from_tree(SHA, sample),
        "b/copy": Fingerprint.from_tree(SHA, {f"other/P{i}.lean": v for i, v in enumerate(sample.values())}),
        "c/distinct": Fingerprint.from_tree(SHA, ids(300)),
        "d/partial": Fingerprint.from_tree(SHA, ids(1)),
        "e/partial": Fingerprint.from_tree(SHA, ids(2)),
    }
    kept, index, report = screen_repositories(records, {"a/main", "e/partial"}, fingerprints, min_sources=50, max_new=5)
    assert {r["full_name"] for r in kept} == {"a/main", "c/distinct", "e/partial"}
    details = {r["full_name"]: r for r in report}
    assert details["b/copy"]["duplicate_of"] == "a/main"
    assert details["d/partial"]["status"] == "review_overlap"
    assert details["e/partial"]["status"] == "retained"
    index.save(tmp_path)
    assert ContentIndex.load(tmp_path) == index.entries


def test_truncated_stale_repeated_and_vendored_trees_do_not_qualify():
    rows = [rec(n) for n in ("a/truncated", "b/stale", "c/vendor", "d/missing")]
    rows[0]["truncated"] = True
    vendor = {"vendor/" + p: oid for p, oid in ids().items()}
    vendor.update({f"lib/{i}.lean": SHA for i in range(100)})
    fps = {"a/truncated": Fingerprint.from_tree(SHA, ids()), "b/stale": Fingerprint.from_tree(REV, ids()),
           "c/vendor": Fingerprint.from_tree(SHA, vendor)}
    kept, _, decisions = screen_repositories(rows, set(), fps, min_sources=50, max_new=1)
    assert not kept
    assert [r["status"] for r in decisions] == ["incomplete", "incomplete", "below_threshold", "incomplete"]
    assert decisions[2]["source_files"] == 1
    assert decisions[2]["distinct_files"] == 101


def test_admission_budget_never_removes_old_repos_or_explicit_submissions():
    rows = [rec(n) for n in ("a/main", "b/clone", "c/next", "d/last")]
    rows += [rec("e/submitted", "submission"), dict(rec("f/curated"), auto_discovered=False)]
    fps = {r["full_name"]: Fingerprint.from_tree(SHA, ids()) for r in rows}
    fps.update({"c/next": Fingerprint.from_tree(SHA, ids(200)), "d/last": Fingerprint.from_tree(SHA, ids(400))})
    kept, _, decisions = screen_repositories(rows, {"a/main", "b/clone"}, fps, min_sources=75, max_new=1)
    assert {r["full_name"] for r in kept} == {r["full_name"] for r in rows} - {"d/last"}
    assert next(r for r in decisions if r["full_name"] == "d/last")["status"] == "queued"


def test_active_search_paginates_skips_ineligible_and_rechecks_queued(monkeypatch):
    def gh(name, **kwargs):
        return dict(full_name=name, language="Lean", size=5500, pushed_at="now", stargazers_count=0, **kwargs)

    def fake(path, args=None):
        if path == "repos/a/queued":
            return gh("a/queued")
        assert "stars:" not in args["q"] and "size:>=5000" in args["q"]
        if args["page"] == "1":
            return {"items": [gh(f"a/b{i}", fork=True) for i in range(100)]}
        return {"items": [gh("a/main"), gh("a/unsafe", private=True), gh("a/old", archived=True),
                          gh("SKIP/Repo"), gh("a/recent"), gh("a/recent"), gh("a/rejected")]}
    monkeypatch.setattr(crawler, "gh_api_json", fake)
    past = [{"full_name": "a/queued", "status": "queued"},
            {"full_name": "a/rejected", "status": "below_threshold", "pushed_at": "now"}]
    result = crawler.active_lean_projects(dict(RULE, max_inspect=3), {"skip/repo", "a/main"}, past)
    assert [r["full_name"] for r in result] == ["a/queued", "a/recent"]


def test_failed_rechecks_cannot_starve_the_next_sync(tmp_path, monkeypatch):
    registry = read_json(ROOT / "config/registry.json")
    registry.update(curated_repos=[], auto_discover=[dict(RULE, max_repos=2)])
    write_json(tmp_path / "config/registry.json", registry)
    queue = [dict(full_name=n, status="queued", source_files=12000)
             for n in ("org/a", "org/b", "org/c", "org/d")]
    write_json(tmp_path / "api/discovery_screen.json", {"repositories": queue})
    seen = []
    def search(endpoint, args=None):
        if endpoint == "search/repositories":
            return {"items": []}
        seen.append(endpoint)
        if endpoint == "repos/org/a":
            return dict(full_name="org/a", language="Lean", size=5500, archived=True)
        raise OSError("temporary")
    monkeypatch.setattr(crawler, "gh_api_json", search)
    for _ in range(2):
        crawler.sync_all(tmp_path, skip_megatheorems=True)
    assert seen == [f"repos/org/{n}" for n in "abcd"]
    remaining = read_json(tmp_path / "api/discovery_screen.json")["repositories"]
    assert {r["full_name"] for r in remaining if r["status"] == "queued"} == {"org/b", "org/c", "org/d"}


def test_manifest_only_follows_pinned_direct_owner_dependencies(monkeypatch):
    rule = {"repo": "project/main"}
    pkg = dict(type="git", inherited=False, url="https://github.com/project/dep.git", rev=REV)
    packages = [pkg, dict(pkg, inherited=True, url="https://github.com/project/nested"),
                dict(pkg, url="https://github.com/elsewhere/external"), dict(pkg, type="path")]
    monkeypatch.setattr(crawler, "resolve_remote_head_sha", lambda *a: SHA)
    monkeypatch.setattr(crawler, "fetch_raw_text", lambda *a: json.dumps({"packages": packages}))
    assert crawler.lake_project_pins(rule) == {"project/main": SHA, "project/dep": REV}
    pkg["rev"] = "main"
    with pytest.raises(ValueError):
        crawler.lake_project_pins(rule)


def test_sync_queues_candidates_before_writing_shards_and_retries(tmp_path, monkeypatch):
    registry = read_json(ROOT / "config/registry.json")
    registry.update(curated_repos=[], auto_discover=[dict(RULE, min_sources=50, max_repos=1)])
    write_json(tmp_path / "config/registry.json", registry)
    repos = {"org/a": ids(), "org/b": ids(), "org/c": ids(200)}
    def search(endpoint, args=None):
        if endpoint == "search/repositories":
            return {"items": [dict(full_name=n, language="Lean", size=7000, pushed_at="2026-12-12T00:00:00Z")
                              for n in repos]}
        if "/git/trees/" in endpoint:
            paths = repos[endpoint.split("/git/trees/")[0].removeprefix("repos/")]
            return {"truncated": False, "tree": [dict(path=p, type="blob", sha=h) for p, h in paths.items()]}
        return dict(size=7000)
    monkeypatch.setattr(crawler, "gh_api_json", search)
    monkeypatch.setattr(crawler, "resolve_remote_head_sha", lambda *a, **kw: SHA)
    monkeypatch.setattr(crawler.subprocess, "run", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("API fallback")))
    summary, _, _ = crawler.sync_all(tmp_path, skip_megatheorems=True)
    assert summary["lean4_total_files"] == 100
    assert sorted(p.name for p in (tmp_path / "index/repos").iterdir()) == ["org__a.jsonl.gz"]
    report = read_json(tmp_path / "api/discovery_screen.json")
    assert [r["status"] for r in report["repositories"]] == ["admitted", "duplicate", "queued"]
    summary, _, _ = crawler.sync_all(tmp_path, skip_megatheorems=True)
    assert summary["lean4_total_files"] == 200
    assert set(ContentIndex.load(tmp_path)) == {"org/a", "org/c"}
    assert not (tmp_path / "index/repos/org__b.jsonl.gz").exists()
