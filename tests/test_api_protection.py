"""Tests for GigaLean API abuse protection: tiered rate limits, API key tier, MCP batch cap, query guards, and Scholar quota/cache."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from gigalean.asgi_app import TieredRateLimiter, create_asgi_app
from gigalean.profiles import GigaLeanProfileStore

REPO_ROOT = Path(__file__).resolve().parent.parent


async def _call_asgi(
    app: Any,
    method: str,
    path: str,
    *,
    query: str = "",
    body: bytes = b"",
    headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "query_string": query.encode("utf-8"),
        "headers": headers or [],
        "client": ("203.0.113.42", 12345),
    }
    sent_body = False

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    status = 500
    resp_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def send(msg: dict[str, Any]) -> None:
        nonlocal status
        if msg["type"] == "http.response.start":
            status = int(msg["status"])
            for k, v in msg.get("headers") or ():
                resp_headers[k.decode("latin1").lower()] = v.decode("latin1")
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    await app(scope, receive, send)
    return status, resp_headers, b"".join(chunks)


def test_tiered_rate_limiter_enforces_tiers_and_api_key_bypass(monkeypatch: Any):
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "1")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_READ_RPM", "180")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_READ_BURST", "3")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_WRITE_RPM", "12")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_WRITE_BURST", "2")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_APIKEY_RPM", "1200")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_APIKEY_BURST", "50")
    monkeypatch.setenv("GIGALEAN_API_KEYS", "glk_openresearch_test_secret")

    rl = TieredRateLimiter()

    # Health is always exempt
    for _ in range(10):
        ok, meta = rl.check(client_ip="198.51.100.5", method="GET", path="/api/v1/health")
        assert ok is True and meta["tier"] == "exempt"

    # Write tier enforces strict burst=2
    assert rl.check(client_ip="198.51.100.5", method="POST", path="/api/v1/profiles")[0] is True
    assert rl.check(client_ip="198.51.100.5", method="POST", path="/api/v1/profiles")[0] is True
    ok3, meta3 = rl.check(client_ip="198.51.100.5", method="POST", path="/api/v1/profiles")
    assert ok3 is False
    assert meta3["tier"] == "write"
    assert meta3["retry_after"] >= 1

    # Valid X-GigaLean-Key gets high-quota api_key tier
    ok_key, meta_key = rl.check(
        client_ip="198.51.100.5",
        method="POST",
        path="/mcp/v1",
        api_key="glk_openresearch_test_secret",
    )
    assert ok_key is True
    assert meta_key["tier"] == "api_key"
    assert meta_key["limit"] == 1200


def test_asgi_rate_limit_429_mcp_batch_cap_and_query_length_guard(monkeypatch: Any):
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "1")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_READ_BURST", "4")
    monkeypatch.setenv("GIGALEAN_MCP_MAX_BATCH", "3")

    app = create_asgi_app(REPO_ROOT)

    # 1. Oversized query rejected with 400
    st, hdrs, _ = asyncio.run(_call_asgi(app, "GET", "/api/v1/search", query="q=" + ("a" * 350)))
    assert st == 400
    assert hdrs.get("x-ratelimit-tier") == "read"

    # 2. MCP batch > 3 rejected with 400 JSON-RPC -32600
    big_batch = json.dumps([{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(5)]).encode()
    st2, _, body2 = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=big_batch))
    assert st2 == 400
    doc2 = json.loads(body2.decode())
    assert doc2["error"]["code"] == -32600

    # 3. Exhaust remaining read burst -> triggers 429 with Retry-After
    asyncio.run(_call_asgi(app, "GET", "/api/v1/domains"))
    asyncio.run(_call_asgi(app, "GET", "/api/v1/domains"))
    st429, hdrs429, body429 = asyncio.run(_call_asgi(app, "GET", "/api/v1/domains"))
    assert st429 == 429
    assert int(hdrs429.get("retry-after", "0")) >= 1
    assert "Rate limit exceeded" in json.loads(body429.decode())["error"]

    # 4. Health check remains 200 even after IP is rate-limited
    st_h, _, _ = asyncio.run(_call_asgi(app, "GET", "/api/v1/health"))
    assert st_h == 200


def test_scholar_paid_api_cache_and_daily_quota_cap(tmp_path: Path, monkeypatch: Any):
    api_dir = tmp_path / "api"
    api_dir.mkdir(parents=True)
    (api_dir / "repos.json").write_text(json.dumps({"repositories": []}), encoding="utf-8")

    monkeypatch.setenv("SERPAPI_API_KEY", "test_paid_key_1234567890")
    monkeypatch.setenv("GIGALEAN_SCHOLAR_CACHE_HOURS", "72")
    monkeypatch.setenv("GIGALEAN_SCHOLAR_DAILY_CAP", "1")

    calls: list[str] = []

    def _fake_fetch(sid: str) -> dict[str, Any]:
        calls.append(sid)
        return {
            "display_name": f"Author {sid}",
            "affiliation": "MIT",
            "h_index": 42,
            "i10_index": 80,
            "cited_by_count": 5000,
            "works_count": 10,
            "interests": ["Formal Verification"],
            "publications": [],
            "arxiv_ids": [],
            "co_authors": [],
        }

    import gigalean.profiles as prof_mod

    monkeypatch.setattr(prof_mod, "_fetch_serpapi_scholar_author", _fake_fetch)

    store = GigaLeanProfileStore(repo_root=tmp_path, db_path=tmp_path / "profiles.db")
    with store._connect() as conn:
        # 1st call hits upstream and caches
        res1, f1 = store._fetch_scholar_with_guard(conn, "SCHOLAR_AAA")
        assert res1 is not None and res1["h_index"] == 42
        assert f1["cached"] is False and f1["quota_capped"] is False
        assert calls == ["SCHOLAR_AAA"]

        # 2nd call for same ID hits 72h SQLite cache ($0, does not consume quota)
        res2, f2 = store._fetch_scholar_with_guard(conn, "SCHOLAR_AAA")
        assert res2 is not None and res2["h_index"] == 42
        assert f2["cached"] is True
        assert calls == ["SCHOLAR_AAA"]

        # 3rd call for a DIFFERENT Scholar ID hits daily cap=1 -> cleanly capped without calling upstream
        res3, f3 = store._fetch_scholar_with_guard(conn, "SCHOLAR_BBB")
        assert res3 is None
        assert f3["quota_capped"] is True
        assert calls == ["SCHOLAR_AAA"]
