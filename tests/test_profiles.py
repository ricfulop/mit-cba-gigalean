"""Tests for GigaLean researcher profiles, proof attribution, connected services, follow graph, ASGI API, and MCP tools."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from gigalean.asgi_app import create_asgi_app
from gigalean.mcp_server import GigaLeanMCPCore
from gigalean.profiles import GigaLeanProfileStore, _parse_scholar_response, normalize_handle, parse_bibtex_entries

REPO_ROOT = Path(__file__).resolve().parent.parent


async def _asgi_req(
    app,
    method: str,
    path: str,
    *,
    query: str = "",
    body: dict | None = None,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[int, dict]:
    raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": raw_body, "more_body": False}

    resp_status = 500
    chunks: list[bytes] = []

    async def send(msg):
        nonlocal resp_status
        if msg["type"] == "http.response.start":
            resp_status = int(msg["status"])
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode("utf-8"),
        "headers": headers or [],
    }
    await app(scope, receive, send)
    raw = b"".join(chunks)
    return resp_status, (json.loads(raw.decode("utf-8")) if raw else {})


def test_profile_store_seed_create_claim_and_follow(tmp_path: Path) -> None:
    db = tmp_path / "profiles.db"
    store = GigaLeanProfileStore(REPO_ROOT, db_path=db)

    # Seeded curated researcher linked to FormalGen / arXiv:2611.41809
    markus = store.get_profile("markus-j-buehler")
    assert markus is not None
    assert markus["display_name"] == "Markus J. Buehler"
    assert any(r["repo"] == "lamm-mit/FormalGen" for r in markus["repositories"])
    assert any(p["paper_id"] == "arXiv:2611.41809" for p in markus["papers"])
    assert any(a["provider"] == "alphaxiv" for a in markus["connected_accounts"])

    # Create a new researcher profile with connected services (offline auto_enrich=False)
    ok, errs, res = store.create_or_claim_profile(
        {
            "handle": "Ada Lovelace",
            "display_name": "Ada Lovelace",
            "affiliation": "MIT CBA",
            "github": "ricfulop",
            "orcid": "0000-0001-2345-6789",
            "alphaxiv": "@ada-lovelace",
        },
        auto_enrich=False,
    )
    assert ok and not errs and res is not None
    prof = res["profile"]
    assert prof["handle"] == normalize_handle("Ada Lovelace") == "ada-lovelace"
    assert prof["claimed"] is True
    # GitHub repo auto-matching should link ricfulop/fuzzy-null-cone-gravity automatically
    assert any(r["repo"] == "ricfulop/fuzzy-null-cone-gravity" for r in prof["repositories"])

    # Follow Markus and check Following Feed
    f_ok, f_err, f_res = store.follow("ada-lovelace", "markus-j-buehler")
    assert f_ok and not f_err and f_res["following"] is True
    assert f_res["target_followers_count"] == 1

    feed = store.following_feed("ada-lovelace")
    assert feed["following_count"] == 1
    assert any(it["repo"] == "lamm-mit/FormalGen" for it in feed["items"])

    # Unfollow
    u_ok, u_err, u_res = store.unfollow("ada-lovelace", "markus-j-buehler")
    assert u_ok and not u_err and u_res["following"] is False
    assert u_res["target_followers_count"] == 0


def test_asgi_and_mcp_profile_endpoints(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GIGALEAN_PROFILES_DB", str(tmp_path / "asgi_profiles.db"))
    app = create_asgi_app(REPO_ROOT)

    st, data = asyncio.run(_asgi_req(app, "GET", "/api/v1/profiles", query="q=Buehler"))
    assert st == 200
    assert any(p["handle"] == "markus-j-buehler" for p in data["profiles"])

    st, prof_res = asyncio.run(_asgi_req(app, "GET", "/api/v1/profiles/markus-j-buehler"))
    assert st == 200
    assert prof_res["profile"]["handle"] == "markus-j-buehler"

    st, attr_res = asyncio.run(_asgi_req(app, "GET", "/api/v1/attributions", query="repo=lamm-mit/FormalGen"))
    assert st == 200
    handles = {r["handle"] for r in attr_res["researchers"]}
    assert "markus-j-buehler" in handles

    # Create profile via POST and follow markus-j-buehler via API
    st, created = asyncio.run(
        _asgi_req(
            app,
            "POST",
            "/api/v1/profiles",
            body={"handle": "test-prover", "display_name": "Test Prover", "auto_enrich": False},
        )
    )
    assert st == 201 and created["ok"] is True
    tok = created["session_token"]

    st, f_res = asyncio.run(
        _asgi_req(
            app,
            "POST",
            "/api/v1/profiles/markus-j-buehler/follow",
            body={},
            headers=[(b"authorization", f"Bearer {tok}".encode("ascii"))],
        )
    )
    assert st == 200 and f_res["following"] is True

    st, feed = asyncio.run(_asgi_req(app, "GET", "/api/v1/profiles/test-prover/following-feed"))
    assert st == 200 and len(feed["items"]) >= 1

    st, uf_res = asyncio.run(
        _asgi_req(
            app,
            "DELETE",
            "/api/v1/profiles/markus-j-buehler/follow",
            headers=[(b"authorization", f"Bearer {tok}".encode("ascii"))],
        )
    )
    assert st == 200 and uf_res["following"] is False

    # MCP tools check
    core = GigaLeanMCPCore(REPO_ROOT)
    mcp_res = core.call_tool("gigalean_get_researcher", {"handle": "@markus-j-buehler"})
    assert mcp_res["found"] is True
    assert mcp_res["profile"]["handle"] == "markus-j-buehler"
    mcp_list = core.call_tool("gigalean_search_researchers", {"query": "FormalGen", "limit": 10})
    assert any(p["handle"] == "markus-j-buehler" for p in mcp_list["profiles"])


def test_scholar_bibtex_parser_and_import_endpoint(tmp_path: Path, monkeypatch) -> None:
    sample_bib = """
@article{marom2026formalgen,
  title={{FormalGen}: Agentic formalization and verification of physical mechanisms for compositional design},
  author={Marom, Lee and Buehler, Markus J},
  journal={arXiv preprint arXiv:2611.41809},
  year={2026}
}

@inproceedings{doe2025verified,
  title={Verified Circuits in Lean 4},
  author={Doe, Jane},
  booktitle={Proceedings of ITP},
  eprint={2501.00001},
  archivePrefix={arXiv},
  year={2025}
}
"""
    entries = parse_bibtex_entries(sample_bib)
    assert len(entries) == 2
    assert entries[0]["arxiv_id"] == "arXiv:2611.41809"
    assert entries[0]["title"].startswith("FormalGen:")
    assert entries[1]["arxiv_id"] == "arXiv:2501.00001"

    monkeypatch.setenv("GIGALEAN_PROFILES_DB", str(tmp_path / "bib_profiles.db"))
    app = create_asgi_app(REPO_ROOT)

    st, created = asyncio.run(
        _asgi_req(
            app,
            "POST",
            "/api/v1/profiles",
            body={
                "handle": "scholar-tester",
                "display_name": "Scholar Tester",
                "scholar": "https://scholar.google.com/citations?user=AbCdEfGhIjKl",
                "auto_enrich": False,
            },
        )
    )
    assert st == 201 and created["ok"] is True

    st, imp = asyncio.run(
        _asgi_req(
            app,
            "POST",
            "/api/v1/profiles/scholar-tester/import-bibtex",
            body={"bibtex": sample_bib},
            headers=[(b"authorization", ("Bearer " + created["session_token"]).encode("ascii"))],
        )
    )
    assert st == 200 and imp["ok"] is True
    assert imp["imported_count"] == 2
    assert imp["matched_formalized_count"] >= 1
    assert any(m["repo"] == "lamm-mit/FormalGen" for m in imp["matched_formalized"])
    assert any(p["paper_id"] == "arXiv:2611.41809" for p in imp["profile"]["papers"])
    assert len(imp["profile"]["metrics"]["imported_publications"]) == 2

    st, provs = asyncio.run(_asgi_req(app, "GET", "/api/v1/auth/providers"))
    assert st == 200
    assert "scholar_serpapi" in provs["providers"]
    assert provs["providers"]["semanticscholar"]["enabled"] is True
    assert provs["providers"]["openalex"]["enabled"] is True

    # Verify SearchAPI.io cited_by.table.rows normalization
    parsed = _parse_scholar_response(
        "N-PCwJ4AAAAJ",
        {
            "author": {
                "name": "Ric Fulop",
                "affiliations": "Massachusetts Institute of Technology",
                "interests": [{"title": "Materials"}, {"title": "Manufacturing"}],
            },
            "cited_by": {
                "table": {
                    "headers": ["", "All", "Since 2021"],
                    "rows": [["Citations", "3341", "2347"], ["h-index", "31", "26"], ["i10-index", "64", "55"]],
                }
            },
            "articles": [{"title": "Fabricating multi-part assemblies", "year": 2017, "cited_by": {"total": 585}}],
        },
        "searchapi",
    )
    assert parsed is not None
    assert parsed["h_index"] == 31
    assert parsed["i10_index"] == 64
    assert parsed["cited_by_count"] == 3341
    assert parsed["interests"] == ["Materials", "Manufacturing"]
    assert parsed["publications"][0]["cited_by"] == 585
