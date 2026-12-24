"""Offline search -> read contract tests. Optionally exercise the SHA-256 checked Lean source."""

import asyncio
import hashlib
import http.client
import io
import json
import os
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

import pytest

from gigalean.asgi_app import create_asgi_app
from gigalean.common import repo_slug, write_json
from gigalean.decl_identity import DeclKey
from gigalean.loogle_engine import extract_lean_declarations, query_upstream_loogle, upsert_repo_decls
from gigalean.mcp_server import GigaLeanMCPCore, make_http_handler
from gigalean.rlm_env import GigaLeanRLMEnv
from gigalean.submissions import audit_lean_code
from test_asgi_app import _call_asgi

FIXTURES = Path(__file__).parent / "fixtures"
FIX = json.loads((FIXTURES / "read-layer-fixture.json").read_text())
OLD = json.loads((FIXTURES / "premises.json").read_text())
REPO, FILE, SHA = FIX["repo"], FIX["path"], FIX["head_sha"]
LOCATION = {"repo": REPO, "path": FILE}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("GIGALEAN_DECLS_DB", raising=False)

    def no_remote(*args, **kwargs):
        pytest.fail("Test attempted a remote source read")

    monkeypatch.setattr(urllib.request, "urlopen", no_remote)


def synthetic_source():
    lines = [""] * 1070
    lines[5] = "module"
    lines[7] = "prelude"
    for imp in FIX["imports"]:
        lines[imp["line"] - 1] = (
            ("public " if imp["public"] else "") + "import " + ("all " if imp["all"] else "") + imp["module"]
        )
    lines[32] = "namespace Nat"
    for i in range(199):
        lines[40 + i] = f"theorem filler{i} : True := trivial"
    lines[OLD["decl_slice"]["last_line"] - 1] = "theorem last : True := trivial"
    for row in FIX["declarations"]:
        lines[row["line"] - 1] = row["source_header"] + " := trivial"
    return "\n".join(lines)


def seed(root, files, sha=SHA):
    write_json(root / "api/repos.json", {"repositories": [{"full_name": REPO, "head_sha": sha}]})
    write_json(root / "index/manifest.json", {"shards": []})
    rows = []
    for path, src in files.items():
        blob = root / ".cache/blobs" / repo_slug(REPO) / sha / path
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(src.encode())
        rows.extend(extract_lean_declarations(src, repo=REPO, rel_path=path))
    upsert_repo_decls(root / ".cache/gigalean_decls.db", REPO, sha, len(files), rows)
    return GigaLeanRLMEnv(root)


def get(app, route, status=200, **args):
    code, _, body = asyncio.run(_call_asgi(app, "GET", "/api/v1/" + route, query=urlencode(args)))
    assert code == status, body[:500]
    return json.loads(body)


def rpc(app, tool=None, **args):
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    if tool:
        request.update(method="tools/call", params={"name": "gigalean_" + tool, "arguments": args})
    status, _, body = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=json.dumps(request).encode()))
    assert status == 200
    result = json.loads(body)["result"]
    if not tool:
        return {t["name"]: t["inputSchema"] for t in result["tools"]}
    out = result["structuredContent"]
    assert json.loads(result["content"][0]["text"]) == out
    assert result["isError"] == (out.get("ok") is False)
    return out


def check_contract(root, src):
    env = seed(root, {FILE: src})
    app = create_asgi_app(root)
    tools = rpc(app)
    assert tools["gigalean_get_decl"]["required"] == ["decl_id"]
    assert "cursor" in tools["gigalean_read_decls"]["properties"]
    for observed, target in zip(OLD["type_search"], FIX["declarations"], strict=True):
        query = observed["query"]
        result = env.type_search(query, sorry_free=True, **OLD["request"])
        assert result == rpc(app, "type_search", query=query, **OLD["request"])
        assert result == get(app, "typesearch", q=query, **OLD["request"])
        hit = next(h for h in result["hits"] if h["name"] == target["name"])
        assert hit["pinned"] and hit["head_sha"] == SHA
        assert hit["module"] == FIX["module"] and not hit["module_inferred"]
        assert hit["line"] == target["line"] and hit["url"] == observed["selected"]["url"]
        assert hit["transitive_status"] == "unknown"
        token = hit["decl_id"]
        out = env.get_decl(token)
        assert out == rpc(app, "get_decl", decl_id=token) == get(app, "decl", decl_id=token)
        assert out["source_header"] == target["source_header"] and out["elaborated_type"] is None
        assert out["name"] == target["name"] and out["url"] == hit["url"]
        assert out["transitive_status"] == "unknown" and out["sorry_scan_scope"] == "indexed_syntax_window"

    page_args = LOCATION.copy()
    lines = []
    while True:
        page = env.read_decls(REPO, FILE, cursor=page_args.get("cursor"))
        assert page == rpc(app, "read_decls", **page_args) == get(app, "decls", **page_args)
        assert page["transitive_status"] == "unknown" and page["sorry_scan_scope"] == "file_syntax"
        if not lines:
            assert page["decl_count"] == 200 and page["declarations"][-1]["line"] < 947
        lines.extend(d["line"] for d in page["declarations"])
        if not page["truncated"]:
            assert page["next_cursor"] is None
            break
        page_args["cursor"] = page["next_cursor"]
    assert lines == sorted(set(lines))
    assert lines == [d["line"] for d in env.read_decls(REPO, FILE, max_decls=9999)["declarations"]]
    assert all(lines.count(t["line"]) == 1 for t in FIX["declarations"])

    out = env.imports(REPO, FILE)
    assert out == rpc(app, "imports", **LOCATION) == get(app, "imports", **LOCATION)
    assert out["head_sha"] == SHA and out["module"] == FIX["module"]
    assert out["import_count"] == 13 and len({i["module"] for i in out["imports"]}) == 12
    assert [
        dict(line=int(i["line"]), module=i["module"], public=i["public"], all=i["all"]) for i in out["imports"]
    ] == FIX["imports"]
    assert all(i["resolved_repo"] == REPO for i in out["imports"])


def test_offline_contract(tmp_path):
    check_contract(tmp_path, synthetic_source())


def test_qualified_search_reaches_beyond_common_suffix_caps(tmp_path):
    name = "OAI.Yamabe.family"
    challenge = "lean/ComparatorChallenges/Yamabe.lean"
    solution = "lean/OAI/Yamabe.lean"
    env = seed(tmp_path, {
        challenge: f"theorem {name} : True := by sorry",
        "Other.lean": "\n".join(f"theorem Other{i}.family : True := trivial" for i in range(1100)),
        "Spec.lean": "theorem OAI.Yamabe.Family : True := trivial",
        solution: f"theorem {name} (n : Nat) : n = n := rfl",
    })
    for query in (name, f'"{name}"'):
        for repo in (REPO, None):
            hits = env.type_search(query, repo=repo, include_upstream=False, limit=3)["hits"]
            assert [h["path"] for h in hits[:2]] == [solution, challenge]
            assert [h["name"] for h in hits[:2]] == [name, name]
            for hit in hits[:2]:
                assert hit["head_sha"] == SHA
                assert env.get_decl(hit["decl_id"])["path"] == hit["path"]
            [top] = env.type_search(query, repo=repo, include_upstream=False, limit=1)["hits"]
            assert top["decl_id"] == hits[0]["decl_id"]


def test_relative_names_sections_root_and_universes(tmp_path):
    src = """namespace OAI.Test
section
theorem Nested.answer : True := trivial
end
noncomputable section
theorem _root_.Global.answer : True := trivial
end
theorem family.{u} (α : Type u) : True := trivial
theorem Nested.embedded : (by exact True) := trivial
axiom last : True
end OAI.Test
theorem outside : True := trivial"""
    env = seed(tmp_path, {FILE: src})
    names = [
        "OAI.Test.Nested.answer", "Global.answer", "OAI.Test.family",
        "OAI.Test.Nested.embedded", "OAI.Test.last", "outside",
    ]
    items = env.read_decls(REPO, FILE)["declarations"]
    assert [d["qualified_name"] for d in items] == names
    assert items[2]["name"] == "family"
    for name, item in zip(names, items, strict=True):
        [hit] = env.type_search(name, repo=REPO, include_upstream=False, limit=1)["hits"]
        assert (hit["name"], hit["line"]) == (name, item["line"])
        read = env.get_decl(hit["decl_id"])
        if name.endswith(".embedded"):
            assert read["error"] == "uncertain_header"
        else:
            assert read["source_header"] == src.splitlines()[item["line"] - 1].split(" :=")[0]


def test_legacy_indexed_names_still_require_exact_source_spelling(tmp_path):
    src = """namespace OAI.Test
theorem Nested.answer : True := trivial
theorem _root_.Global.answer : True := trivial
theorem family.{u} (α : Type u) : True := trivial
theorem Nested.embedded : (by exact True) := trivial
end OAI.Test"""
    env = seed(tmp_path, {FILE: src})
    rows = extract_lean_declarations(src, repo=REPO, rel_path=FILE)
    old = ["Nested.answer", "_root_.Global.answer", "family.", "Nested.embedded"]
    upsert_repo_decls(env.loogle.db_path, REPO, SHA, 1, [dict(r, n=n) for r, n in zip(rows, old, strict=True)])
    tokens = [DeclKey(REPO, SHA, FILE, i, name).encode() for i, name in enumerate(old, 2)]
    for token, name in zip(tokens[:3], old[:3], strict=True):
        assert env.get_decl(token)["name"] == name
    assert env.get_decl(tokens[3])["error"] == "uncertain_header"
    blob = tmp_path / ".cache/blobs" / repo_slug(REPO) / SHA / FILE
    blob.write_text(src.replace("Nested.answer", "Other.Nested.answer").replace("family.{u}", "family"))
    for token in (tokens[0], tokens[2]):
        assert env.get_decl(token)["error"] == "stale_snapshot"


def test_repair_names_is_pinned_repeatable_and_preserves_prior_ids(tmp_path):
    from scripts.repair_decl_names import repair_names

    src = "namespace Demo\ntheorem Part.answer : True := trivial\nend Demo"
    env = seed(tmp_path, {FILE: src})
    rows = extract_lean_declarations(src, repo=REPO, rel_path=FILE)
    rows[0]["n"] = "Part.answer"
    db = env.loogle.db_path
    upsert_repo_decls(db, REPO, SHA, 1, rows)
    key = DeclKey(REPO, SHA, FILE, 2, "Part.answer")

    def first():
        return env.type_search("Demo.Part.answer", repo=REPO, include_upstream=False)["hits"][0]

    plan = repair_names(env, REPO, SHA, [FILE])
    assert len(plan) == 1 and first()["decl_id"] == key.encode()
    with pytest.raises(LookupError, match="stale_snapshot"):
        repair_names(env, REPO, "a" * 40, [FILE], apply=True)
    assert repair_names(env, REPO, SHA, [FILE, FILE], apply=True) == plan
    assert repair_names(env, REPO, SHA, [FILE], apply=True) == []
    assert first()["name"] == "Demo.Part.answer"
    assert env.get_decl(first()["decl_id"])["ok"]
    assert env.get_decl(key.encode())["ok"]
    assert env.get_decl(key._replace(name="answer").encode())["error"] == "unknown_decl"
    assert env.get_decl(key._replace(line=3).encode())["error"] == "unknown_decl"
    blob = tmp_path / ".cache/blobs" / repo_slug(REPO) / SHA / FILE
    blob.write_text(src.replace("Demo", "Other"))
    for token in (key.encode(), first()["decl_id"]):
        assert env.get_decl(token)["error"] == "stale_snapshot"
    blob.write_text(src)
    upsert_repo_decls(db, REPO, "b" * 40, 1, rows)
    assert env.get_decl(key.encode())["error"] == "stale_snapshot"


def test_short_alias_after_section_and_unicode_qualified_search(tmp_path):
    from scripts.repair_decl_names import repair_names

    src = "namespace Demo\nsection\nend\ntheorem α : True := trivial\nend Demo"
    env = seed(tmp_path, {FILE: src})
    rows = extract_lean_declarations(src, repo=REPO, rel_path=FILE)
    rows[0]["n"] = "α"
    upsert_repo_decls(env.loogle.db_path, REPO, SHA, 1, rows)
    alias = DeclKey(REPO, SHA, FILE, 4, "α").encode()
    assert len(repair_names(env, REPO, SHA, [FILE], apply=True)) == 1
    assert env.get_decl(alias)["decl_id"] == alias
    for query in ("Demo.α", '"Demo.α"'):
        hit = env.type_search(query, repo=REPO, include_upstream=False)["hits"][0]
        assert hit["name"] == "Demo.α" and env.get_decl(hit["decl_id"])["ok"]


@pytest.mark.skipif(not os.environ.get("GIGALEAN_LEAN_LEMMAS"), reason="optional pinned Lean source")
def test_real_pinned_lean_source(tmp_path):
    data = Path(os.environ["GIGALEAN_LEAN_LEMMAS"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == FIX["sha256"] == OLD["module_sha256"]
    check_contract(tmp_path, data.decode())


def test_boundaries_and_comments(tmp_path):
    env = GigaLeanRLMEnv(tmp_path)
    src = "\n".join(f"theorem t{i} : True := trivial" for i in range(200))
    page = env.read_decls(REPO, FILE, text=src)
    assert page["decl_count"] == 200 and not page["truncated"] and page["next_cursor"] is None
    token = env.read_decls(REPO, FILE, text=src, max_decls=2)["next_cursor"]
    for repo, path, text in [(REPO, FILE, src + "\n"), ("other/repo", FILE, src), (REPO, "Other.lean", src)]:
        assert env.read_decls(repo, path, text=text, cursor=token)["error"] == "invalid_cursor"
    src = """/- header /- import Fake -/ -/
public /- nested /- x -/ -/ import Foo.Bar -- end
/- import Hide
-/ import all /- this one -/ Foo.Bar
import Baz
def x := "import Never"
"""
    out = env.imports("org/pkg", "src/X.lean", text=src)
    assert out["module_inferred"] and out["head_sha"] is None
    assert [i["line"] for i in out["imports"]] == ["2", "4", "5"]
    assert audit_lean_code(src)["imports"] == ["Foo.Bar", "Foo.Bar", "Baz"]
    split = env.imports("org/pkg", "X.lean", text="public /- comment\n-/ import all\n Foo.Bar")
    assert split["imports"] == [
        {"line": "1", "module": "Foo.Bar", "public": True, "all": True, "resolved_repo": None}
    ]


def test_unpinned_upstream(monkeypatch):
    raw = {"hits": [{"name": "Unpinned", "module": "Init.Nat", "type": "True"}]}
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(raw).encode()))
    [hit] = query_upstream_loogle('"Unpinned"')["hits"]
    assert hit["decl_id"] is None and not hit["pinned"] and hit["head_sha"] is None
    assert hit["sorry_scan_scope"] == "unavailable" and hit["transitive_status"] == "unknown"


def test_mcp_batch_exact_read_and_error(tmp_path):
    env = seed(tmp_path, {FILE: synthetic_source()})
    app = create_asgi_app(tmp_path)
    hit = env.type_search('"div_lt_div_right"', include_upstream=False)["hits"][0]
    calls = [
        {
            "jsonrpc": "2.0",
            "id": i,
            "method": "tools/call",
            "params": {"name": "gigalean_get_decl", "arguments": {"decl_id": token}},
        }
        for i, token in enumerate((hit["decl_id"], "bad"))
    ]
    status, _, body = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=json.dumps(calls).encode()))
    assert status == 200
    success, failure = json.loads(body)
    assert success["result"]["structuredContent"] == env.get_decl(hit["decl_id"])
    assert failure["result"]["isError"] and failure["result"]["structuredContent"]["error"] == "unknown_decl"


def test_homonyms_unknown_uncertain_and_long_headers(tmp_path):
    header = (
        'theorem sameName (s : String := ":=")\n'
        + "".join(f"    (parameter_{i} : Nat)\n" for i in range(45))
        + "    : True"
    )
    first = "namespace N\n" + header + " := by /- private -/ trivial"
    other = "namespace N\ntheorem sameName : False := by sorry"
    tricky = "def equations : Nat → Nat\n | n => n\ntheorem embedded : (by exact True) := trivial"
    env = seed(tmp_path, {"A.lean": first, "B.lean": other, "C.lean": tricky})
    hits = env.type_search('"sameName"', include_upstream=False)["hits"]
    assert len(hits) == 2 and hits[0]["decl_id"] != hits[1]["decl_id"]
    by_path = {h["path"]: env.get_decl(h["decl_id"]) for h in hits}
    assert by_path["A.lean"]["source_header"] == header and len(header) > 600
    assert by_path["B.lean"]["source_header"] == "theorem sameName : False"
    assert by_path["B.lean"]["sorry_free"] is False
    [equations] = env.type_search('"equations"', include_upstream=False)["hits"]
    assert env.get_decl(equations["decl_id"])["source_header"] == "def equations : Nat → Nat"
    [embedded] = env.type_search('"embedded"', include_upstream=False)["hits"]
    assert env.get_decl(embedded["decl_id"])["error"] == "uncertain_header"
    item = env.read_decls(REPO, "C.lean")["declarations"][-1]
    assert item["error"] == "uncertain_header" and item["signature"] == ""
    for token in (
        "junk",
        "gld1.a",
        "gld1." + "X" * 5000,
        DeclKey(REPO, SHA, "A.lean", 2, "N.other").encode(),
        DeclKey("unknown/repo", SHA, "A.lean", 2, "N.sameName").encode(),
    ):
        assert env.get_decl(token)["error"] == "unknown_decl"
    assert DeclKey(REPO, SHA, "../file.lean", 1, "T").encode() is None


def test_revision_change_with_warm_caches(tmp_path, monkeypatch):
    src = "import Foo\ntheorem changed : True := trivial\ntheorem more : True := trivial"
    env = seed(tmp_path, {FILE: src})
    app = create_asgi_app(tmp_path)
    query = dict(q='"changed"', include_upstream=False)
    old_id = get(app, "typesearch", **query)["hits"][0]["decl_id"]
    assert get(app, "decl", decl_id=old_id)["source_header"].endswith("True")
    assert get(app, "imports", **LOCATION)["imports"][0]["module"] == "Foo"
    token = get(app, "decls", **LOCATION, max_decls=1)["next_cursor"]
    assert get(app, "decls", **LOCATION)["decl_count"] == 2
    assert get(app, "decls", **LOCATION, cursor=token)["declarations"][0]["name"] == "more"
    new_sha = "b" * 40
    seed(tmp_path, {FILE: src.replace("True", "False").replace("Foo", "Bar")}, new_sha)
    new_id = get(app, "typesearch", **query)["hits"][0]["decl_id"]
    assert new_id != old_id
    assert get(app, "decl", decl_id=new_id)["source_header"].endswith("False")
    assert get(app, "imports", **LOCATION)["imports"][0]["module"] == "Bar"
    stale = get(app, "decl", 409, decl_id=old_id)
    assert stale == rpc(app, "get_decl", decl_id=old_id) == env.get_decl(old_id)
    assert stale["error"] == "stale_snapshot" and "gigalean_type_search" in stale["retry"]
    invalid = get(app, "decls", 400, cursor=token, **LOCATION)
    assert invalid == rpc(app, "read_decls", cursor=token, **LOCATION)
    assert invalid["error"] == "invalid_cursor"
    assert get(app, "decls", 400, cursor="", **LOCATION)["error"] == "invalid_cursor"
    assert get(app, "decl", 404, decl_id="junk")["error"] == "unknown_decl"
    assert get(app, "decls", 400, max_decls=0, **LOCATION)["error"] == "invalid_page_size"

    # The right file in a mutable checkout is still not evidence for this revision.
    mirror = tmp_path / "mirror" / REPO / FILE
    mirror.parent.mkdir(parents=True)
    mirror.write_text(src)
    (tmp_path / ".cache/blobs" / repo_slug(REPO) / new_sha / FILE).unlink()
    env = GigaLeanRLMEnv(tmp_path, mirror_root=tmp_path / "mirror")
    assert env.imports(REPO, FILE)["head_sha"] is None

    def unavailable(req, **kwargs):
        assert new_sha in req.full_url
        raise OSError("offline")

    monkeypatch.setattr(urllib.request, "urlopen", unavailable)
    assert env.get_decl(new_id)["error"] == "stale_snapshot"
    path = {"repo": REPO, "path": "Missing.lean"}
    missing = get(app, "decls", 502, **path)
    assert missing == rpc(app, "read_decls", **path) == env.read_decls(REPO, "Missing.lean")
    assert missing["error"] == "source_unavailable"


def test_sync_http_alias_and_exact_read(tmp_path):
    env = seed(tmp_path, {FILE: synthetic_source()})
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_http_handler(GigaLeanMCPCore(tmp_path)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    conn = http.client.HTTPConnection(*server.server_address, timeout=5)

    def request(route, **args):
        conn.request("GET", "/api/v1/" + route + "?" + urlencode(args))
        response = conn.getresponse()
        assert response.status == 200
        return json.loads(response.read())

    try:
        token = request("loogle", q='"div_le_div_right"', include_loogle=False)["hits"][0]["decl_id"]
        assert request("decl", decl_id=token) == env.get_decl(token)
        page = request("decls", **LOCATION)
        assert request("decls", **LOCATION, cursor=page["next_cursor"])["decl_count"] == 2
        assert request("imports", **LOCATION) == env.imports(REPO, FILE)
    finally:
        conn.close()
        server.shutdown()
        server.server_close()
        thread.join()


def test_missing_index_pin_is_not_taken_from_catalog(tmp_path):
    env = seed(tmp_path, {FILE: "theorem oldHit : True := trivial"})
    rows = extract_lean_declarations("theorem oldHit : True := trivial", repo=REPO, rel_path=FILE)
    upsert_repo_decls(env.loogle.db_path, REPO, None, 1, rows)
    [hit] = env.type_search('"oldHit"', include_upstream=False)["hits"]
    assert hit["decl_id"] is None and not hit["pinned"] and hit["head_sha"] is None


def test_different_catalog_head_does_not_retarget_index_hit(tmp_path):
    env = seed(tmp_path, {FILE: "theorem oldHit : True := trivial"})
    write_json(tmp_path / "api/repos.json", {"repositories": [{"full_name": REPO, "head_sha": "d" * 40}]})
    [hit] = env.type_search('"oldHit"', include_upstream=False)["hits"]
    assert env.get_decl(hit["decl_id"])["head_sha"] == SHA
    blob = tmp_path / ".cache/blobs" / repo_slug(REPO) / SHA / FILE
    blob.write_text("theorem wrongName : False := by sorry\ntheorem oldHit : True := trivial")
    assert env.get_decl(hit["decl_id"])["error"] == "stale_snapshot"
    write_json(tmp_path / "api/repos.json", {"repositories": []})
    assert env.get_decl(hit["decl_id"])["error"] == "unknown_decl"
