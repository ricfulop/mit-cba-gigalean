"""Domain changes must take effect on existing, SHA-pinned declaration rows."""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.decl_identity import DeclKey
from gigalean.loogle_engine import GigaLeanLoogleEngine, upsert_repo_decls


MATERIALS = "materials-science-mechanics"
FRACTURE = "lamm-mit/multiscale-fracture-lean"
ATLAS = "facebookresearch/atlas-lean"


def test_reviewed_repo_relabels_stale_rows_without_changing_pins(tmp_path):
    db = tmp_path / "declarations.db"
    sha = "a" * 40
    path = "LatticeFracture/Main.lean"
    name = "LatticeFracture.biharmonic_chain_supersonic"
    stale = {"n": name, "p": path, "l": 117, "d": "combinatorics"}
    (tmp_path / "api").mkdir()
    (tmp_path / "api/repos.json").write_text(
        json.dumps({"repositories": [{"full_name": FRACTURE, "head_sha": sha}]})
    )
    upsert_repo_decls(db, FRACTURE, sha, 1, [stale])
    engine = GigaLeanLoogleEngine(tmp_path, db_path=db)
    search = engine.search_local_decls
    expected = DeclKey(FRACTURE, sha, path, 117, name)

    for query in (name, f'"{name}"', "supersonic"):
        for repo in (None, FRACTURE):
            for domain in (None, MATERIALS):
                [hit] = search(query, repo=repo, domain=domain, limit=1)
                assert hit["domain"] == MATERIALS
                assert DeclKey.decode(hit["decl_id"]) == expected
            assert not search(query, repo=repo, domain="combinatorics")
        assert not search(query, domain=MATERIALS, repo=ATLAS)
        assert not search(query, domain=MATERIALS, kind="def")
    assert engine.lookup_decl(expected) == ("theorem", True, None)


def test_mixed_repo_filters_exact_prefix_before_candidate_cap(tmp_path):
    db = tmp_path / "declarations.db"
    name = "Example.Composition"
    stale = {"n": name, "d": "algebra"}
    # FTS ignores case. These paths match its candidate tokens in either domain.
    decoys = [dict(stale, p=f"Domains/Materialsscience/Composition{i}.lean") for i in range(1100)]
    paths = [
        "Domains/MaterialsScience/Quantities/Composition.lean",
        "DomainsTest/MaterialsScience/Quantities/Composition.lean",
    ]
    rows = decoys + [dict(stale, p=p) for p in paths]
    upsert_repo_decls(db, ATLAS, "b" * 40, len(rows), rows)
    search = GigaLeanLoogleEngine(tmp_path, db_path=db).search_local_decls

    for query in (name, '"Composition"'):
        hits = search(query, domain=MATERIALS)
        assert {h["path"] for h in hits} == set(paths)
        assert all(h["domain"] == MATERIALS for h in hits)
        [other] = search(query, repo=ATLAS, domain="algebra", limit=1)
        assert other["path"].startswith("Domains/Materialsscience/")

    current = dict(stale, p="Mathlib/Order/Lattice.lean", d="combinatorics")
    moved = [dict(current, p="LatticeFracture/Main.lean", l=i + 1) for i in range(1100)]
    upsert_repo_decls(db, FRACTURE, "c" * 40, 1, moved)
    upsert_repo_decls(db, "org/math", "d" * 40, 1, [current])
    assert search('"Composition"', domain="combinatorics", limit=1)[0]["repo"] == "org/math"
    upsert_repo_decls(db, "org/new", "e" * 40, 1, [dict(current, d=MATERIALS)])
    assert search('"Composition"', repo="org/new", domain=MATERIALS)[0]["repo"] == "org/new"


def test_materials_search_survives_expensive_fts_domain_intersection(tmp_path, monkeypatch):
    import sqlite3

    db = tmp_path / "cold.db"
    row = {"n": "LatticeFracture.biharmonic_chain_supersonic", "p": "LatticeFracture/Main.lean",
           "l": 117, "d": "combinatorics"}
    upsert_repo_decls(db, FRACTURE, "e" * 40, 1, [row])
    upsert_repo_decls(db, "org/unrelated", "f" * 40, 1, [dict(row, p="Other.lean")])
    connect = sqlite3.connect

    class ColdIndex(sqlite3.Connection):
        def execute(self, sql, args=()):
            if "decls_fts MATCH" in sql and " OR " in args[0]:
                raise sqlite3.OperationalError("interrupted")
            return super().execute(sql, args)

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: connect(*a, factory=ColdIndex, **kw))
    search = GigaLeanLoogleEngine(tmp_path, db_path=db).search_local_decls
    for q in ("supersonic", '"supersonic"', "biharmonic_chain_supersonic"):
        assert [h["repo"] for h in search(q, domain=MATERIALS)] == [FRACTURE]
