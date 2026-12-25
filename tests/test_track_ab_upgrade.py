"""Tests for Track A (Sorry-Free Search Everywhere) and Track B (Global Lean 4 Discovery & Scaling)."""

from __future__ import annotations

import gzip
import json
import sqlite3
from datetime import date
from pathlib import Path

from gigalean.discovery_global import (
    discover_github_date_sliced,
    extract_git_urls_from_lake_manifest,
    extract_git_urls_from_text,
    generate_date_slices,
    generate_gharchive_bigquery_sql,
    parse_arxiv_atom_entries,
    parse_git_repo_url,
)
from gigalean.indexer import build_sqlite_fts
from gigalean.loogle_engine import (
    GigaLeanLoogleEngine,
    build_lookup_sidecar,
    extract_lean_declarations,
    scan_lean_sorry,
    strip_duplicate_inline_index,
    strip_lean_comments_and_strings,
    upsert_repo_decls,
)
from gigalean.mcp_server import MCP_TOOLS, GigaLeanMCPCore
from gigalean.repository_screen import pre_screen_tree
from gigalean.rlm_env import GigaLeanRLMEnv


# ---------------------------------------------------------------------------
# Track A: Comment/string-aware full-body sorry scanner
# ---------------------------------------------------------------------------


def test_strip_lean_comments_and_strings_handles_nested_and_escapes():
    src = (
        "-- sorry in line comment\n"
        "/- outer /- nested sorry -/ still comment admit -/\n"
        'def msg : String := "escaped \\"sorry\\" literal"\n'
        "theorem real_sorry : True := by\n"
        "  sorry\n"
    )
    cleaned = strip_lean_comments_and_strings(src)
    assert cleaned.count("\n") == src.count("\n")
    res_clean = scan_lean_sorry(cleaned)
    assert res_clean["sorry_count"] == 1
    assert res_clean["sorry_free"] is False
    assert res_clean["sorry_lines"] == [5]
    assert scan_lean_sorry(src)["sorry_count"] == 1


def test_extract_lean_declarations_detects_deep_sorry_admit_and_ignores_comments():
    # Proof body > 50 lines with sorry at line 60, plus a clean theorem with "sorry" only in comments/strings.
    long_tactics = "\n".join(f"  have h{i} : True := trivial" for i in range(55))
    src = f"""
namespace Demo

/-- Doc comment mentioning sorry and admit should not trigger. -/
theorem clean_with_comment (n : Nat) : n + 0 = n := by
  -- sorry not actually used
  let _s := "sorry"
  simp

theorem deep_sorry (n : Nat) : n = n := by
{long_tactics}
  sorry

lemma uses_admit : False := by
  admit

theorem uses_sorryAx : False := sorryAx False false

end Demo
"""
    decls = extract_lean_declarations(src, repo="org/demo", rel_path="Demo/SorryTest.lean")
    by_name = {d["n"]: d for d in decls}
    assert by_name["Demo.clean_with_comment"]["sf"] == 1
    assert by_name["Demo.deep_sorry"]["sf"] == 0
    assert by_name["Demo.uses_admit"]["sf"] == 0
    assert by_name["Demo.uses_sorryAx"]["sf"] == 0


# ---------------------------------------------------------------------------
# Track A: lookup.db sorry_free / sorry_files / repo_sorry_stats + API/MCP defaults
# ---------------------------------------------------------------------------


def _build_fixture_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "api").mkdir(parents=True)
    (root / "index" / "repos").mkdir(parents=True)
    (root / "config").mkdir(parents=True)

    shard_rows_clean = [
        {"r": "org/clean-repo", "p": "Clean/Add.lean", "m": "Clean.Add", "e": ".lean", "d": "algebra", "s": "Nat.add_comm_clean", "t": "curated", "a": "lean4", "sf": 1},
    ]
    shard_rows_mixed = [
        {"r": "org/mixed-repo", "p": "Mixed/CleanFile.lean", "m": "Mixed.CleanFile", "e": ".lean", "d": "algebra", "s": "Nat.add_comm_mixed_ok", "t": "community-discovered", "a": "lean4", "sf": 1},
        {"r": "org/mixed-repo", "p": "Mixed/SorryFile.lean", "m": "Mixed.SorryFile", "e": ".lean", "d": "algebra", "s": "Nat.add_comm_mixed_sorry", "t": "community-discovered", "a": "lean4", "sf": 0},
    ]
    for slug, rows in [("org__clean-repo.jsonl.gz", shard_rows_clean), ("org__mixed-repo.jsonl.gz", shard_rows_mixed)]:
        with gzip.open(root / "index" / "repos" / slug, "wt", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")

    repos_doc = {
        "repositories": [
            {
                "full_name": "org/clean-repo",
                "tier": "curated",
                "proof_assistant": "lean4",
                "head_sha": "aaaa1111bbbb2222",
                "formal_files": 1,
                "primary_domain": "algebra",
                "shard_files": ["index/repos/org__clean-repo.jsonl.gz"],
            },
            {
                "full_name": "org/mixed-repo",
                "tier": "community-discovered",
                "proof_assistant": "lean4",
                "head_sha": "cccc3333dddd4444",
                "formal_files": 2,
                "primary_domain": "algebra",
                "shard_files": ["index/repos/org__mixed-repo.jsonl.gz"],
            },
        ]
    }
    (root / "api" / "repos.json").write_text(json.dumps(repos_doc), encoding="utf-8")
    (root / "api" / "summary.json").write_text(json.dumps({"lean4_total_files": 3}), encoding="utf-8")
    (root / "api" / "taxonomy.json").write_text(json.dumps({"domains": [{"slug": "algebra", "files": 3}]}), encoding="utf-8")
    (root / "api" / "changes.json").write_text(json.dumps({"has_material_change": False}), encoding="utf-8")
    (root / "index" / "papers.jsonl.gz").write_bytes(gzip.compress(b""))
    (root / "index" / "manifest.json").write_text(
        json.dumps(
            {
                "shards": [
                    {
                        "repo": "org/clean-repo",
                        "trust_level": "curated",
                        "files": ["index/repos/org__clean-repo.jsonl.gz"],
                    },
                    {
                        "repo": "org/mixed-repo",
                        "trust_level": "community",
                        "files": ["index/repos/org__mixed-repo.jsonl.gz"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    # Build files FTS DB
    build_sqlite_fts(root, root / ".cache" / "gigalean.db", force=True)

    # Build decls DB + lookup.db sidecar
    decls_db = root / ".cache" / "gigalean_decls.db"
    upsert_repo_decls(
        decls_db,
        "org/clean-repo",
        "aaaa1111bbbb2222",
        1,
        [
            {"r": "org/clean-repo", "n": "Clean.add_comm", "k": "theorem", "t": "∀ a b : Nat, a + b = b + a", "c": "a + b = b + a", "p": "Clean/Add.lean", "l": 5, "d": "algebra", "sf": 1},
        ],
    )
    upsert_repo_decls(
        decls_db,
        "org/mixed-repo",
        "cccc3333dddd4444",
        2,
        [
            {"r": "org/mixed-repo", "n": "Mixed.add_comm_ok", "k": "theorem", "t": "∀ a b : Nat, a + b = b + a", "c": "a + b = b + a", "p": "Mixed/CleanFile.lean", "l": 5, "d": "algebra", "sf": 1},
            {"r": "org/mixed-repo", "n": "Mixed.add_comm_sorry", "k": "theorem", "t": "∀ a b : Nat, a + b = b + a", "c": "a + b = b + a", "p": "Mixed/SorryFile.lean", "l": 12, "d": "algebra", "sf": 0},
        ],
    )
    lookup_db = root / ".cache" / "lookup.db"
    build_lookup_sidecar(decls_db, lookup_db)
    return root


def test_lookup_sidecar_populates_sorry_tables_and_stats(tmp_path: Path):
    root = _build_fixture_repo(tmp_path)
    lookup_db = root / ".cache" / "lookup.db"
    conn = sqlite3.connect(str(lookup_db))
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(decls_index)").fetchall()}
        assert "sorry_free" in cols
        sf_rows = conn.execute("SELECT repo, path, sorry_count FROM sorry_files").fetchall()
        assert sf_rows == [("org/mixed-repo", "Mixed/SorryFile.lean", 1)]
        stats_rows = dict(
            (r[0], (r[1], r[2], r[3]))
            for r in conn.execute("SELECT repo, total_decls, sorry_decls, sorry_files FROM repo_sorry_stats").fetchall()
        )
        assert stats_rows["org/clean-repo"] == (1, 0, 0)
        assert stats_rows["org/mixed-repo"] == (2, 1, 1)
    finally:
        conn.close()


def test_env_and_mcp_default_sorry_free_true_with_opt_out(tmp_path: Path):
    root = _build_fixture_repo(tmp_path)
    env = GigaLeanRLMEnv(
        root,
        db_path=root / ".cache" / "gigalean.db",
        decls_db_path=root / ".cache" / "gigalean_decls.db",
    )

    # File search defaults to sorry_free=True
    default_hits = env.search("add_comm", limit=10)
    assert all(h["sorry_free"] is True for h in default_hits)
    assert not any(h["path"] == "Mixed/SorryFile.lean" for h in default_hits)

    all_hits = env.search("add_comm", limit=10, sorry_free=False)
    assert any(h["path"] == "Mixed/SorryFile.lean" and h["sorry_free"] is False for h in all_hits)

    # Repo sorry stats + filtering
    repos_all = env.repos()
    by_name = {r["full_name"]: r for r in repos_all}
    assert by_name["org/clean-repo"]["sorry_free_ratio"] == 1.0
    assert by_name["org/mixed-repo"]["sorry_decls"] == 1
    assert by_name["org/mixed-repo"]["sorry_free_ratio"] == 0.5
    only_clean = env.repos(sorry_free=True)
    assert [r["full_name"] for r in only_clean] == ["org/clean-repo"]

    # MCP server defaults sorry_free=True on search & type_search, opt-out with False
    mcp = GigaLeanMCPCore(root)
    mcp.env = env
    res_default = mcp.call_tool("gigalean_search", {"query": "add_comm"})
    hits_default = res_default["hits"] if isinstance(res_default, dict) else res_default
    assert hits_default and all(h["sorry_free"] is True for h in hits_default)
    assert not any(h["path"] == "Mixed/SorryFile.lean" for h in hits_default)

    res_optout = mcp.call_tool("gigalean_search", {"query": "add_comm", "sorry_free": False})
    hits_optout = res_optout["hits"] if isinstance(res_optout, dict) else res_optout
    assert any(h["path"] == "Mixed/SorryFile.lean" for h in hits_optout)

    ts_default = mcp.call_tool("gigalean_type_search", {"query": '"add_comm"', "include_upstream": False})
    assert ts_default["sorry_free"] is True
    assert not any(h["name"] == "Mixed.add_comm_sorry" for h in ts_default["hits"])

    ts_optout = mcp.call_tool("gigalean_type_search", {"query": '"add_comm"', "include_upstream": False, "sorry_free": False})
    assert ts_optout["sorry_free"] is False
    assert any(h["name"] == "Mixed.add_comm_sorry" for h in ts_optout["hits"])

    # Verify MCP schemas advertise sorry_free default=True
    tools_by_name = {t["name"]: t for t in MCP_TOOLS}
    for name in ("gigalean_search", "gigalean_type_search", "gigalean_type_search_batch", "gigalean_hybrid_search"):
        prop = tools_by_name[name]["inputSchema"]["properties"]["sorry_free"]
        assert prop["default"] is True


# ---------------------------------------------------------------------------
# Track B: Global Lean 4 Discovery & Pre-Screening
# ---------------------------------------------------------------------------


def test_parse_git_repo_url_supports_github_gitlab_and_codeberg():
    gh = parse_git_repo_url("https://github.com/project-89/Foundation.git")
    assert gh is not None
    assert gh["full_name"] == "project-89/Foundation"
    assert gh["git_url"] == "https://github.com/project-89/Foundation.git"

    gl = parse_git_repo_url("https://gitlab.inria.fr/formal/math/lean-demo.git")
    assert gl is not None
    assert gl["full_name"] == "gitlab.inria.fr:formal/math/lean-demo"
    assert gl["html_url"] == "https://gitlab.inria.fr/formal/math/lean-demo"

    cb = parse_git_repo_url("https://codeberg.org/alice/lean-topology")
    assert cb is not None
    assert cb["full_name"] == "codeberg.org:alice/lean-topology"

    assert parse_git_repo_url("https://github.com/topics/lean4") is None


def test_extract_git_urls_from_lake_manifest_and_gitmodules():
    manifest = json.dumps(
        {
            "version": "1.1.0",
            "packages": [
                {"name": "mathlib", "url": "https://github.com/leanprover-community/mathlib4"},
                {"name": "ext", "url": "https://gitlab.com/group/sub/lean-pkg.git"},
            ],
        }
    )
    pkgs = extract_git_urls_from_lake_manifest(manifest)
    assert [p["full_name"] for p in pkgs] == [
        "leanprover-community/mathlib4",
        "gitlab.com:group/sub/lean-pkg",
    ]

    gitmodules = """
[submodule "deps/foundation"]
    path = deps/foundation
    url = https://github.com/project-89/Foundation.git
[submodule "deps/cb"]
    url = https://codeberg.org/bob/lean-notes
"""
    sub = extract_git_urls_from_text(gitmodules)
    assert [s["full_name"] for s in sub] == ["project-89/Foundation", "codeberg.org:bob/lean-notes"]


def test_date_slices_and_adaptive_binary_subdivision():
    slices = generate_date_slices(date(2025, 1, 1), date(2025, 2, 15), step_days=20)
    assert slices[0] == (date(2025, 1, 1), date(2025, 1, 20))
    assert slices[-1][1] == date(2025, 2, 15)

    calls: list[str] = []

    def fake_gh(path: str, params: dict | None = None):
        q = (params or {}).get("q", "")
        calls.append(q)
        # Simulate >950 total_count on the first wide range so binary subdivision triggers.
        if "created:2025-01-01..2025-01-10" in q:
            return {"total_count": 1200, "items": []}
        return {
            "total_count": 1,
            "items": [
                {
                    "full_name": f"owner/repo_{len(calls)}",
                    "stargazers_count": 3,
                    "description": "Lean 4 proof",
                    "topics": ["lean4"],
                    "fork": False,
                    "private": False,
                    "archived": False,
                }
            ],
        }

    found, _meta = discover_github_date_sliced(
        fake_gh,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 1, 10),
        step_days=10,
        min_stars=1,
    )
    assert len(found) == 2
    assert any("2025-01-01..2025-01-05" in c for c in calls)
    assert any("2025-01-06..2025-01-10" in c for c in calls)


def test_parse_arxiv_atom_entries_extracts_repo_links():
    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2601.12345v1</id>
    <title>Formalizing Quantum Error Correction in Lean 4</title>
    <summary>Code available at https://github.com/example-lab/lean4-qec-paper and mirror https://codeberg.org/lab/qec.</summary>
  </entry>
</feed>
"""
    entries = parse_arxiv_atom_entries(atom_xml)
    assert len(entries) == 1
    assert {r["full_name"] for r in entries[0]["repos"]} == {"example-lab/lean4-qec-paper", "codeberg.org:lab/qec"}


def test_pre_screen_tree_accepts_real_lean4_and_rejects_templates():
    ok = pre_screen_tree(
        ["lean-toolchain", "lakefile.toml", "MyPkg/Basic.lean", "MyPkg/Core.lean", "MyPkg/Main.lean"],
        min_lean_files=3,
    )
    assert ok["admit"] is True and ok["reason"] == "ok"

    bad_marker = pre_screen_tree(["A.lean", "B.lean", "C.lean"], min_lean_files=3)
    assert bad_marker["admit"] is False and bad_marker["reason"] == "missing_lean4_marker"

    bad_nng = pre_screen_tree(
        ["lean-toolchain", "Game/Levels/TutorialWorld/L01.lean", "Game/Levels/AdditionWorld/L01.lean", "Game/Levels/AdditionWorld/L02.lean"],
        min_lean_files=3,
    )
    assert bad_nng["admit"] is False and bad_nng["reason"] == "starter_template"

    bad_few = pre_screen_tree(
        ["lean-toolchain", ".lake/packages/mathlib/A.lean", ".lake/packages/mathlib/B.lean", "Main.lean"],
        min_lean_files=3,
    )
    assert bad_few["admit"] is False and bad_few["reason"] == "starter_template"


def test_generate_gharchive_bigquery_sql_contains_expected_filters():
    sql = generate_gharchive_bigquery_sql(start_year=2023)
    assert "githubarchive.day.20*" in sql
    assert "lean-toolchain" in sql
    assert "_TABLE_SUFFIX >= '230101'" in sql


def test_strip_duplicate_inline_index_preserves_lookup_sidecar_and_privacy(tmp_path: Path):
    decls_db = tmp_path / "decls.db"
    lookup_db = tmp_path / "lookup.db"

    # Initial legacy write (includes duplicate inline decls_index)
    upsert_repo_decls(
        decls_db,
        "org/legacy",
        "11112222",
        1,
        [
            {"r": "org/legacy", "n": "Legacy.pub_thm", "k": "theorem", "t": "True", "c": "True", "p": "A.lean", "l": 1, "d": "algebra", "sf": 1},
            {"r": "org/legacy", "n": "Legacy.priv_thm", "k": "theorem", "t": "True", "c": "True", "p": "A.lean", "l": 2, "d": "algebra", "sf": 0, "priv": True},
        ],
        skip_inline_index=False,
    )
    # Strip duplicate inline index & vacuum
    res = strip_duplicate_inline_index(decls_db, vacuum=True)
    assert "decls_index" in res["dropped_objects"]
    assert res["vacuumed"] is True

    # Subsequent write with skip_inline_index=True (staging-swap mode)
    upsert_repo_decls(
        decls_db,
        "org/new",
        "33334444",
        1,
        [
            {"r": "org/new", "n": "New.priv_helper", "k": "lemma", "t": "True", "c": "True", "p": "B.lean", "l": 3, "d": "algebra", "sf": 1, "priv": True},
            {"r": "org/new", "n": "New.sorry_thm", "k": "theorem", "t": "False", "c": "False", "p": "B.lean", "l": 8, "d": "algebra", "sf": 0},
        ],
        skip_inline_index=True,
    )

    # Confirm decls.db stays free of duplicate decls_index/decls_repos tables
    conn = sqlite3.connect(str(decls_db))
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "decls_index" not in tables
        assert "decls_repos" not in tables
    finally:
        conn.close()

    # Confirm lookup.db sidecar rebuilds 100% of decls_index, is_private, sorry_free, sorry_files, repo_sorry_stats
    build_lookup_sidecar(decls_db, lookup_db, snapshot_id="snap-test")
    lconn = sqlite3.connect(str(lookup_db))
    try:
        rows = dict(
            (r[0], (r[1], r[2]))
            for r in lconn.execute("SELECT qualified_name, is_private, sorry_free FROM decls_index").fetchall()
        )
        assert rows["Legacy.pub_thm"] == (0, 1)
        assert rows["Legacy.priv_thm"] == (1, 0)
        assert rows["New.priv_helper"] == (1, 1)
        assert rows["New.sorry_thm"] == (0, 0)
        sf = lconn.execute("SELECT repo, path, sorry_count FROM sorry_files ORDER BY repo").fetchall()
        assert sf == [("org/legacy", "A.lean", 1), ("org/new", "B.lean", 1)]
    finally:
        lconn.close()


def test_decl_autosync_anchors_state_dir_outside_snapshots(tmp_path: Path):
    from gigalean.asgi_app import DeclAutoSyncManager

    snap_dir = tmp_path / "data" / "snapshots" / "snap-abc123"
    snap_dir.mkdir(parents=True)
    snap_db = snap_dir / "decls.db"
    snap_db.write_bytes(b"")
    mgr = DeclAutoSyncManager(tmp_path, snap_db)
    assert mgr.state_dir == (tmp_path / "data").resolve()
    assert mgr.snapshots_dir == (tmp_path / "data" / "snapshots").resolve()
    assert mgr.staging_dir == (tmp_path / "data" / "staging").resolve()


def test_limit_sync_io_degrades_gracefully_without_cgroup_v1(tmp_path: Path):
    from scripts.build_decl_index import _limit_sync_io

    db = tmp_path / "staging.db"
    db.write_bytes(b"")
    # Missing cgroup v1 blkio directory (e.g., Ubuntu 24.04 / cgroup v2) must not raise
    _limit_sync_io(db, 250, controller=tmp_path / "nonexistent_cgroup_v1_blkio")


def test_build_lookup_sidecar_incremental_update_matches_full_rebuild(tmp_path: Path):
    decls_db = tmp_path / "decls.db"
    prev_lookup = tmp_path / "prev_lookup.db"
    inc_lookup = tmp_path / "inc_lookup.db"
    full_lookup = tmp_path / "full_lookup.db"

    # Initial state: 3 repos (including sorry & private decls)
    upsert_repo_decls(
        decls_db,
        "org/unchanged",
        "sha-u1",
        1,
        [
            {"r": "org/unchanged", "n": "U.thm1", "k": "theorem", "t": "a = b", "c": "a = b", "p": "U/A.lean", "l": 10, "d": "algebra", "sf": 1},
            {"r": "org/unchanged", "n": "U.sorry1", "k": "lemma", "t": "False", "c": "False", "p": "U/B.lean", "l": 20, "d": "algebra", "sf": 0, "priv": True},
        ],
        skip_inline_index=True,
    )
    upsert_repo_decls(
        decls_db,
        "org/updated",
        "sha-old",
        1,
        [
            {"r": "org/updated", "n": "Upd.old_thm", "k": "theorem", "t": "True", "c": "True", "p": "Upd/Old.lean", "l": 5, "d": "algebra", "sf": 0},
        ],
        skip_inline_index=True,
    )
    upsert_repo_decls(
        decls_db,
        "org/highest",
        "sha-h1",
        1,
        [
            {"r": "org/highest", "n": "Hi.v1", "k": "theorem", "t": "x ≤ y", "c": "x ≤ y", "p": "Hi/A.lean", "l": 3, "d": "analysis", "sf": 1},
        ],
        skip_inline_index=True,
    )

    res0 = build_lookup_sidecar(decls_db, prev_lookup, snapshot_id="snap-v1")
    assert res0["incremental"] is False
    assert res0["rows_indexed"] == 4

    # Wave 2: update an interior repo, update the highest-rowid repo, and add a brand-new repo
    upsert_repo_decls(
        decls_db,
        "org/updated",
        "sha-new",
        2,
        [
            {"r": "org/updated", "n": "Upd.new_clean", "k": "theorem", "t": "a + b = b + a", "c": "a + b = b + a", "p": "Upd/New.lean", "l": 7, "d": "algebra", "sf": 1},
            {"r": "org/updated", "n": "Upd.new_priv", "k": "def", "t": "Nat", "c": "Nat", "p": "Upd/New.lean", "l": 12, "d": "algebra", "sf": 1, "priv": True},
        ],
        skip_inline_index=True,
    )
    upsert_repo_decls(
        decls_db,
        "org/highest",
        "sha-h2",
        1,
        [
            {"r": "org/highest", "n": "Hi.v2_sorry", "k": "theorem", "t": "x < y", "c": "x < y", "p": "Hi/B.lean", "l": 9, "d": "analysis", "sf": 0},
        ],
        skip_inline_index=True,
    )
    upsert_repo_decls(
        decls_db,
        "org/brand-new",
        "sha-bn1",
        1,
        [
            {"r": "org/brand-new", "n": "BN.main", "k": "theorem", "t": "P ↔ Q", "c": "P ↔ Q", "p": "BN/Main.lean", "l": 15, "d": "logic", "sf": 1},
            {"r": "org/brand-new", "n": "BN.todo", "k": "lemma", "t": "False", "c": "False", "p": "BN/Todo.lean", "l": 22, "d": "logic", "sf": 0},
        ],
        skip_inline_index=True,
    )

    changed = {"org/updated", "org/highest", "org/brand-new"}
    res_inc = build_lookup_sidecar(
        decls_db,
        inc_lookup,
        snapshot_id="snap-v2",
        prev_lookup_db=prev_lookup,
        changed_repos=changed,
        cache_mib=64,
        threads=2,
    )
    assert res_inc["incremental"] is True
    assert res_inc["rows_indexed"] == 7

    res_full = build_lookup_sidecar(decls_db, full_lookup, snapshot_id="snap-v2", cache_mib=64, threads=2)
    assert res_full["incremental"] is False
    assert res_full["rows_indexed"] == 7

    def _dump(db_p: Path) -> dict[str, list[tuple]]:
        c = sqlite3.connect(str(db_p))
        try:
            return {
                "decls_index": c.execute(
                    """
                    SELECT di.decl_rowid, r.repo, di.qualified_name, di.short_name, di.kind,
                           di.is_private, di.conclusion_head, di.sorry_free
                    FROM decls_index di
                    JOIN decls_repos r ON r.repo_id = di.repo_id
                    ORDER BY di.decl_rowid
                    """
                ).fetchall(),
                "sorry_files": c.execute(
                    "SELECT repo, path, sorry_count FROM sorry_files ORDER BY repo, path"
                ).fetchall(),
                "repo_sorry_stats": c.execute(
                    "SELECT repo, total_decls, sorry_decls, sorry_files FROM repo_sorry_stats ORDER BY repo"
                ).fetchall(),
                "repo_state": c.execute(
                    "SELECT repo, head_sha, decl_count, files_parsed FROM repo_state ORDER BY repo"
                ).fetchall(),
            }
        finally:
            c.close()

    assert _dump(inc_lookup) == _dump(full_lookup)


def test_build_lookup_sidecar_incremental_falls_back_on_legacy_schema(tmp_path: Path):
    decls_db = tmp_path / "decls.db"
    legacy_lookup = tmp_path / "legacy_lookup.db"
    out_lookup = tmp_path / "out_lookup.db"

    upsert_repo_decls(
        decls_db,
        "org/demo",
        "sha-1",
        1,
        [
            {"r": "org/demo", "n": "Demo.thm", "k": "theorem", "t": "True", "c": "True", "p": "Demo.lean", "l": 1, "d": "algebra", "sf": 0},
        ],
        skip_inline_index=True,
    )
    # Create a legacy lookup.db missing sorry_files & repo_sorry_stats
    conn = sqlite3.connect(str(legacy_lookup))
    try:
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("CREATE TABLE decls_index (decl_rowid INTEGER PRIMARY KEY, repo_id INTEGER, qualified_name TEXT)")
        conn.commit()
    finally:
        conn.close()

    res = build_lookup_sidecar(
        decls_db,
        out_lookup,
        snapshot_id="snap-legacy-upgrade",
        prev_lookup_db=legacy_lookup,
        changed_repos={"org/demo"},
    )
    assert res["incremental"] is False
    assert res["rows_indexed"] == 1
    chk = sqlite3.connect(str(out_lookup))
    try:
        assert chk.execute("SELECT repo, path, sorry_count FROM sorry_files").fetchall() == [("org/demo", "Demo.lean", 1)]
        assert chk.execute("SELECT repo, total_decls, sorry_decls, sorry_files FROM repo_sorry_stats").fetchall() == [
            ("org/demo", 1, 1, 1)
        ]
    finally:
        chk.close()


def test_loogle_engine_ensure_db_survives_blue_green_snapshot_prune(tmp_path: Path):
    import os
    import shutil

    root = _build_fixture_repo(tmp_path)
    snaps = root / "data" / "snapshots"
    snap1 = snaps / "snap-old"
    snap2 = snaps / "snap-new"
    snap1.mkdir(parents=True)
    snap2.mkdir(parents=True)

    shutil.copy2(root / ".cache" / "gigalean_decls.db", snap1 / "decls.db")
    shutil.copy2(root / ".cache" / "lookup.db", snap1 / "lookup.db")
    shutil.copy2(root / ".cache" / "gigalean_decls.db", snap2 / "decls.db")
    shutil.copy2(root / ".cache" / "lookup.db", snap2 / "lookup.db")

    cur_link = snaps / "current"
    os.symlink("snap-old", cur_link)
    top_link = root / "data" / "gigalean_decls.db"
    os.symlink("snapshots/current/decls.db", top_link)

    engine = GigaLeanLoogleEngine(root, db_path=top_link)
    assert engine.index_stats()["decl_count"] == 3

    # Blue/green swap to snap-new and prune snap-old (just like Wave 3 pruning Wave 1)
    tmp_link = snaps / ".current.next"
    os.symlink("snap-new", tmp_link)
    os.replace(tmp_link, cur_link)
    shutil.rmtree(snap1)

    # ensure_db() and index_stats() must follow snapshots/current cleanly without RuntimeError
    assert engine.ensure_db() == (snap2 / "decls.db").resolve()
    assert engine.index_stats()["decl_count"] == 3


def test_repo_level_arxiv_and_track_b_paper_linking(tmp_path: Path):
    from gigalean.classifier import extract_repo_paper_ids
    from gigalean.indexer import _reconcile_all_shards

    # Multi-arXiv description + homepage + notes from Track B discovery
    pids = extract_repo_paper_ids(
        {
            "full_name": "org/quantum-frontier",
            "description": "Formalizes arXiv:2607.19969v2 and https://alphaxiv.org/abs/2609.24653",
            "homepage": "https://arxiv.org/html/2609.29070v1",
            "notes": "Auto-discovered from arXiv:2607.19969",
        }
    )
    assert pids == ["arXiv:2607.19969", "arXiv:2609.24653", "arXiv:2609.29070"]

    # Aggregator repos ignore description arXiv mentions unless explicit paper_ids are provided
    assert extract_repo_paper_ids({"full_name": "openai/math", "description": "arXiv:2501.00001"}) == []

    # Verify _reconcile_all_shards links repo-level paper_ids into index/papers.jsonl.gz even on cached shards
    (tmp_path / "index" / "repos").mkdir(parents=True)
    shard = tmp_path / "index" / "repos" / "org__standalone.jsonl.gz"
    with gzip.open(shard, "wt", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "r": "org/standalone",
                    "p": "Standalone/Main.lean",
                    "m": "Standalone.Main",
                    "e": ".lean",
                    "d": "number-theory",
                    "s": "Main",
                    "t": "formalized-papers",
                    "a": "lean4",
                    "cm": "repo_prior",
                }
            )
            + "\n"
        )
    repo_records = [
        {
            "full_name": "org/standalone",
            "tier": "formalized-papers",
            "proof_assistant": "lean4",
            "head_sha": "abc123",
            "formal_files": 1,
            "primary_domain": "number-theory",
            "description": "Formalization of https://arxiv.org/abs/2601.12345v2",
            "paper_ids": ["arXiv:2601.99999"],
            "shard_files": ["index/repos/org__standalone.jsonl.gz"],
            "sample_paths_by_domain": {"number-theory": ["Standalone/Main.lean"]},
            "paper_count": 0,
        }
    ]
    _tax, papers_list, _doms, _meths = _reconcile_all_shards(tmp_path, repo_records)
    linked_ids = [p["paper_id"] for p in papers_list if p["repo"] == "org/standalone"]
    assert linked_ids == ["arXiv:2601.12345", "arXiv:2601.99999"]
    assert repo_records[0]["paper_count"] == 2
