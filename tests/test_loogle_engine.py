"""Unit and integration tests for GigaLean's Loogle-compatible declaration index & query engine."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.asgi_app import create_asgi_app
from gigalean.loogle_engine import (
    GigaLeanLoogleEngine,
    build_decls_sqlite_fts,
    extract_conclusion,
    extract_lean_declarations,
    parse_loogle_query,
    upsert_repo_decls,
    write_decl_shards,
)
from gigalean.mcp_server import GigaLeanMCPCore


def test_extract_lean_declarations_and_conclusions() -> None:
    src = """
namespace Demo.Algebra

/-- Multiplication is commutative on natural numbers. -/
@[simp]
theorem my_mul_comm (a b : Nat) : a * b = b * a := by
  exact Nat.mul_comm a b

lemma map_length {α β : Type} (f : α -> β) (l : List α) :
    (List.map f l).length = l.length := by
  simp

theorem incomplete_lemma (x : Nat) : x = x := by
  sorry

end Demo.Algebra
"""
    decls = extract_lean_declarations(src, repo="org/demo", rel_path="Demo/Algebra.lean", domain="algebra")
    assert len(decls) == 3
    assert decls[0]["n"] == "Demo.Algebra.my_mul_comm"
    assert decls[0]["k"] == "theorem"
    assert decls[0]["c"] == "a * b = b * a"
    assert decls[0]["sf"] == 1
    assert "simp" in decls[0]["a"]
    assert "commutative" in decls[0]["doc"]

    assert decls[1]["n"] == "Demo.Algebra.map_length"
    assert decls[1]["c"] == "(List.map f l).length = l.length"
    assert decls[2]["sf"] == 0
    assert extract_conclusion("(f : α -> β) -> List α -> List β") == "List β"


def test_loogle_query_parser_and_local_fts_matching(tmp_path: Path) -> None:
    parsed = parse_loogle_query('List.map, "len", |- _ = _, (?a -> ?b) -> List ?a -> List ?b')
    assert parsed["constants"] == ["List.map"]
    assert parsed["name_substrings"] == ["len"]
    assert parsed["conclusion_patterns"] == ["_ = _"]
    assert len(parsed["type_patterns"]) == 1

    src = """
namespace Toy
theorem nat_mul_comm (a b : Nat) : a * b = b * a := by exact Nat.mul_comm a b
def list_map {α β : Type} : (α → β) → List α → List β := List.map
theorem list_map_length {α β : Type} (f : α → β) (l : List α) : (List.map f l).length = l.length := by simp
theorem cont_add (f g : Real → Real) (s : Set Real) : ContinuousOn f s → ContinuousOn g s → ContinuousOn (fun x => f x + g x) s := by sorry
end Toy
"""
    decls = extract_lean_declarations(src, repo="org/toy", rel_path="Toy.lean", domain="algebra")
    write_decl_shards(tmp_path, "org/toy", decls)
    (tmp_path / "api").mkdir(parents=True, exist_ok=True)
    (tmp_path / "api" / "repos.json").write_text(
        json.dumps({"repositories": [{"full_name": "org/toy", "head_sha": "abc1234567890", "default_branch": "main"}]}),
        encoding="utf-8",
    )

    build_decls_sqlite_fts(tmp_path, force=True)
    eng = GigaLeanLoogleEngine(tmp_path)
    stats = eng.index_stats()
    assert stats["decl_count"] == 4
    assert stats["repo_count"] == 1

    # 1. Conclusion wildcard query
    res1 = eng.search("|- _ * _ = _ * _", include_loogle=False, limit=10)
    assert any(h["name"] == "Toy.nat_mul_comm" for h in res1["hits"])

    # 2. Structural type pattern with ?a, ?b metavariables
    res2 = eng.search("(?a -> ?b) -> List ?a -> List ?b", include_loogle=False, limit=10)
    assert any(h["name"] == "Toy.list_map" for h in res2["hits"])

    # 3. Comma-separated conjunction: constant + name substring + conclusion
    res3 = eng.search('List.map, "length", |- _ = _', include_loogle=False, limit=10)
    assert [h["name"] for h in res3["hits"]] == ["Toy.list_map_length"]
    assert res3["hits"][0]["url"].endswith("#L5")

    # 4. Conclusion after multiple arrows (ContinuousOn)
    res4 = eng.search("|- ContinuousOn _ _", include_loogle=False, limit=10)
    assert any(h["name"] == "Toy.cont_add" for h in res4["hits"])


def test_deployment_reuses_baked_index_when_external_shard_index_is_stale(tmp_path: Path) -> None:
    repo = "org/toy"
    external = tmp_path / "volume" / "decls.db"
    old = extract_lean_declarations("theorem older : True := by trivial", repo=repo, rel_path="Toy.lean", domain="algebra")
    write_decl_shards(tmp_path, repo, old)
    build_decls_sqlite_fts(tmp_path, db_path=external, force=True)

    new = extract_lean_declarations("theorem newer : True := by trivial", repo=repo, rel_path="Toy.lean", domain="algebra")
    write_decl_shards(tmp_path, repo, old + new)
    baked = build_decls_sqlite_fts(tmp_path, db_path=tmp_path / ".cache" / "gigalean_decls.db", force=True)

    engine = GigaLeanLoogleEngine(tmp_path, db_path=external)
    assert engine.ensure_db() == baked
    assert [hit["name"] for hit in engine.search_local_decls('"newer"', repo=repo)] == ["newer"]

    upsert_repo_decls(external, repo, "volume-head", 1, old)
    assert engine.ensure_db() == external
    assert engine.search_local_decls('"newer"', repo=repo) == []


def test_incremental_repo_replacement_uses_indexed_commit(tmp_path: Path) -> None:
    api_dir = tmp_path / "api"
    api_dir.mkdir()
    (api_dir / "repos.json").write_text(
        json.dumps({"repositories": [{"full_name": "org/toy", "head_sha": "catalog-head"}]}),
        encoding="utf-8",
    )
    db_path = tmp_path / "index.db"
    alpha = extract_lean_declarations(
        "theorem alpha : True := by trivial\n", repo="org/toy", rel_path="Toy.lean", domain="algebra"
    )
    bravo = extract_lean_declarations(
        "theorem bravo : True := by trivial\n", repo="org/toy", rel_path="Toy.lean", domain="algebra"
    )
    upsert_repo_decls(db_path, "org/toy", "first-indexed-head", 1, alpha)
    upsert_repo_decls(db_path, "org/toy-other", "other-indexed-head", 1, alpha)
    upsert_repo_decls(db_path, "org/toy", "second-indexed-head", 1, bravo)

    engine = GigaLeanLoogleEngine(tmp_path, db_path=db_path)
    assert engine.search_local_decls('"alpha"', repo="org/toy") == []
    assert [hit["name"] for hit in engine.search_local_decls('"alpha"', repo="org/toy-other")] == ["alpha"]
    [hit] = engine.search_local_decls('"bravo"', repo="org/toy")
    assert hit["head_sha"] == "second-indexed-head"
    assert "/blob/second-indexed-head/Toy.lean#L1" in hit["url"]


def test_loogle_mcp_tool_and_asgi_route() -> None:
    core = GigaLeanMCPCore(REPO_ROOT)
    tools = [t["name"] for t in core.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})["result"]["tools"]]
    assert "gigalean_type_search" in tools

    # Call MCP gigalean_type_search offline (include_upstream=False) against live declaration shards
    resp = core.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "gigalean_type_search", "arguments": {"query": "|- _ * _ = _ * _", "include_upstream": False, "limit": 5}},
        }
    )
    assert resp["result"]["isError"] is False
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["index_stats"]["decl_count"] > 100000
    assert payload["count"] > 0

    # Verify ASGI /api/v1/typesearch and /api/v1/typesearch/stats (plus legacy aliases)
    app = create_asgi_app(REPO_ROOT)

    async def _get(path: str, qs: str = "") -> tuple[int, bytes]:
        sent: list[dict[str, Any]] = []

        async def recv() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg: dict[str, Any]) -> None:
            sent.append(msg)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "https",
            "path": path,
            "query_string": qs.encode("utf-8"),
            "headers": [],
        }
        await app(scope, recv, send)
        st = next(m["status"] for m in sent if m["type"] == "http.response.start")
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return int(st), body

    st_stats, b_stats = asyncio.run(_get("/api/v1/typesearch/stats"))
    assert st_stats == 200
    assert json.loads(b_stats)["decl_count"] > 100000

    st_q, b_q = asyncio.run(_get("/api/v1/typesearch", "q=List.map&include_upstream=false&limit=5"))
    assert st_q == 200
    doc = json.loads(b_q)
    assert doc["count"] > 0

    # Legacy alias stays functional
    st_legacy, _ = asyncio.run(_get("/api/v1/loogle/stats"))
    assert st_legacy == 200


def test_pattern_to_regex_no_redos_on_consecutive_wildcards() -> None:
    import time
    from gigalean.loogle_engine import _pattern_to_regex

    rx = _pattern_to_regex("_ _ _ _ _ _ _ _ Foo _ _ _")
    t0 = time.perf_counter()
    hit = rx.search("a" * 120)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert hit is None
    assert elapsed_ms < 50.0, f"Wildcard regex took too long: {elapsed_ms:.1f} ms"
    assert _pattern_to_regex("_ _ Foo _").search("bar Foo baz") is not None


def test_scoped_exact_constant_skips_only_redundant_fts(tmp_path, monkeypatch):
    import sqlite3

    repo = "org/test"
    db = tmp_path / "index.db"
    rows = extract_lean_declarations(
        "theorem Nat.add_comm : True := trivial\n"
        "def uses : Nat.add_comm := by sorry\n"
        "def another : Nat.other := by sorry\n",
        repo=repo, rel_path="Test.lean", domain="algebra",
    )
    upsert_repo_decls(db, repo, "pin", 1, rows)
    engine = GigaLeanLoogleEngine(tmp_path, db_path=db)
    connect = sqlite3.connect
    sql = []

    def traced(*args, **kwargs):
        conn = connect(*args, **kwargs)
        conn.set_trace_callback(sql.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", traced)

    def search(q, **opts):
        sql.clear()
        hits = engine.search_local_decls(q, **{"repo": repo, "limit": 1, **opts})
        queries = [s for s in sql if "WHERE decls_fts MATCH" in s]
        return [h["name"] for h in hits], len(queries)

    # With B-tree `decls_index`, exact scoped lookups need 0 FTS scans (<= 1 legacy budget).
    names, fts_q = search("Nat.add_comm")
    assert names == ["Nat.add_comm"] and fts_q <= 1
    names, fts_q = search('"Nat.add_comm"')
    assert names == ["Nat.add_comm"] and fts_q <= 1
    names, fts_q = search("Nat.add_comm", limit=2)
    assert names == ["Nat.add_comm", "uses"] and fts_q <= 2
    assert search("Nat.add_comm", repo=None)[0] == ["Nat.add_comm"]
    names, fts_q = search("Nat.add_comm", kind="def")
    assert names == ["uses"] and fts_q <= 2
    names, fts_q = search("Nat.add_comm", domain="other")
    assert names == [] and fts_q <= 2
    names, fts_q = search("Nat.other")
    assert names == ["another"] and fts_q <= 2
    names, fts_q = search("Nat.add_comm, |- Nat.add_comm")
    assert names == ["uses"] and fts_q <= 2

    crowded = [dict(rows[0], n=f"Other{i}.add_comm") for i in range(150)]
    upsert_repo_decls(db, repo, "next", 1, crowded + rows)
    names, fts_q = search("Nat.add_comm")
    assert names == ["Nat.add_comm"] and fts_q <= 1


def test_cold_scoped_lookup_keeps_exact_hits_and_bounds_fallback(tmp_path, monkeypatch):
    import sqlite3
    from types import SimpleNamespace
    from gigalean import loogle_engine

    repo, name = "org/math", "OAI.NumberTheory.ABC.abc"
    db = tmp_path / "index.db"
    rows = extract_lean_declarations(
        f"theorem {name} : True := trivial\ndef uses : {name} := by sorry",
        repo=repo, rel_path="A.lean", domain="math",
    )
    # The equality checks must precede LIMIT even when another repository
    # saturates the same full-name posting list.
    other = [dict(rows[0], r="other/math", l=i + 1) for i in range(200)]
    upsert_repo_decls(db, "other/math", "other", 1, other)
    upsert_repo_decls(db, repo, "pin", 1, rows)
    engine = GigaLeanLoogleEngine(tmp_path, db_path=db)
    connect = sqlite3.connect
    timer = [0.0]
    monkeypatch.setenv("GIGALEAN_SQLITE_QUERY_TIMEOUT_SEC", "3.0")
    monkeypatch.setattr(loogle_engine, "time", SimpleNamespace(monotonic=lambda: timer[0]))

    class ColdConnection(sqlite3.Connection):
        def set_progress_handler(self, handler, n):
            # Run the real SQLite interrupt check even on this tiny database.
            return super().set_progress_handler(handler, 1 if handler else 0)

        def execute(self, sql, *args):
            if "WHERE decls_fts MATCH" in sql:
                timer[0] = 4.0
            return super().execute(sql, *args)

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: connect(*a, factory=ColdConnection, **kw))
    hits = engine.search_local_decls(name, repo=repo, domain="math", limit=25)
    assert [(h["repo"], h["name"]) for h in hits] == [(repo, name)]


def test_qualified_match_precedes_case_variants_and_challenges(tmp_path):
    repo = "org/math"
    name = "Test.fourExponentials"
    db = tmp_path / "index.db"
    challenge = "ComparatorChallenges/Problem.lean"
    solution = "Test/Proof.lean"
    rows = []
    for path, source in [
        ("Test/Spec.lean", "def Test.FourExponentials := True"),
        (challenge, f"theorem {name} : True := trivial"),
        (solution, f"theorem {name} (n : Nat) : n = n := by sorry"),
        ("Test/Uses.lean", f"def uses : {name} := by sorry"),
    ]:
        rows += extract_lean_declarations(source, repo=repo, rel_path=path, domain="math")
    upsert_repo_decls(db, repo, "pin", 4, rows)
    engine = GigaLeanLoogleEngine(tmp_path, db_path=db)
    for query in (name, f'"{name}"'):
        hits = engine.search_local_decls(query, repo=repo, domain="math")
        assert [h["path"] for h in hits[:3]] == [solution, challenge, "Test/Spec.lean"]
        assert not hits[0]["sorry_free"]
        assert [h["name"] for h in hits[3:]] == (["uses"] if query == name else [])
        assert not engine.search_local_decls(query, repo="org/other")
        assert not engine.search_local_decls(query, domain="other")
        defs = engine.search_local_decls(query, kind="def")
        assert [h["name"] for h in defs] == ["Test.FourExponentials"] + (["uses"] if query == name else [])
