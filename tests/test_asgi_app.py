"""Tests for production ASGI server (gigalean/asgi_app.py) and Cloudflare Pages build script."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.asgi_app import create_asgi_app


async def _call_asgi(
    asgi_app: Any,
    method: str,
    path: str,
    *,
    query: str = "",
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    sent: list[dict[str, Any]] = []
    delivered = False

    async def receive() -> dict[str, Any]:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "query_string": query.encode("utf-8"),
        "headers": [(b"content-type", b"application/json")],
    }
    await asgi_app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in start["headers"]}
    payload = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return int(start["status"]), headers, payload


def test_asgi_health_head_stats_search_and_mcp() -> None:
    app = create_asgi_app(REPO_ROOT)

    # GET + HEAD health
    st, hdrs, body = asyncio.run(_call_asgi(app, "GET", "/api/v1/health"))
    assert st == 200
    assert hdrs["access-control-allow-origin"] == "*"
    assert json.loads(body)["engine"] == "asgi-uvicorn"

    st_h, hdrs_h, body_h = asyncio.run(_call_asgi(app, "HEAD", "/api/v1/health"))
    assert st_h == 200
    assert body_h == b""
    assert int(hdrs_h["content-length"]) > 0

    # Cached stats endpoint
    st_s, hdrs_s, body_s = asyncio.run(_call_asgi(app, "GET", "/api/v1/stats"))
    assert st_s == 200
    assert "s-maxage=300" in hdrs_s["cache-control"]
    assert json.loads(body_s)["lean4_total_files"] > 100000

    # Fast FTS5 search & papers
    st_q, hdrs_q, body_q = asyncio.run(_call_asgi(app, "GET", "/api/v1/search", query="q=Riemann&limit=5"))
    assert st_q == 200
    assert "s-maxage=120" in hdrs_q["cache-control"]
    assert json.loads(body_q)["count"] > 0

    st_p, _, body_p = asyncio.run(_call_asgi(app, "GET", "/api/v1/papers", query="q=2601&limit=5"))
    assert st_p == 200
    assert json.loads(body_p)["count"] > 0

    # Streamable HTTP MCP POST
    mcp_body = json.dumps({"jsonrpc": "2.0", "id": 42, "method": "tools/list", "params": {}}).encode("utf-8")
    st_m, _, body_m = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=mcp_body))
    assert st_m == 200
    assert len(json.loads(body_m)["result"]["tools"]) >= 10

    # Oversized payload guard (413)
    st_big, _, _ = asyncio.run(_call_asgi(app, "POST", "/mcp/v1", body=b"x" * (600 * 1024)))
    assert st_big == 413


def test_cloudflare_pages_build_script(tmp_path: Path) -> None:
    out_dir = tmp_path / "pages_site"
    subprocess.run(
        ["bash", str(REPO_ROOT / "scripts" / "build_pages_site.sh"), str(out_dir)],
        cwd=str(REPO_ROOT),
        check=True,
    )
    assert (out_dir / "index.html").is_file()
    assert (out_dir / "_headers").is_file()
    assert (out_dir / "CNAME").is_file()
    assert (out_dir / "llms.txt").is_file()
    assert (out_dir / "api" / "summary.json").is_file()
    assert (out_dir / "paper" / "gigalean_paper.pdf").is_file()
    assert (out_dir / "skills" / "gigalean" / "SKILL.md").is_file()
    headers_txt = (out_dir / "_headers").read_text(encoding="utf-8")
    assert "Access-Control-Allow-Origin: *" in headers_txt


def test_openapi_typed_schemas_and_llms_txt_routes() -> None:
    spec = json.loads((REPO_ROOT / "api" / "openapi.json").read_text(encoding="utf-8"))
    schemas = spec.get("components", {}).get("schemas", {})
    assert len(schemas) >= 20

    def _check_refs(node: object) -> None:
        if isinstance(node, dict):
            if "$ref" in node:
                ref = str(node["$ref"])
                assert ref.startswith("#/components/schemas/"), f"Unexpected $ref: {ref}"
                name = ref.split("/")[-1]
                assert name in schemas, f"Missing schema component: {name}"
            for v in node.values():
                _check_refs(v)
        elif isinstance(node, list):
            for item in node:
                _check_refs(item)

    _check_refs(spec)

    for path, methods in spec["paths"].items():
        for method, op in methods.items():
            for code, resp in op["responses"].items():
                if code == "202":
                    continue
                content = resp.get("content", {}).get("application/json", {})
                assert "schema" in content, f"{method.upper()} {path} {code} is missing a typed JSON response schema"

    llms = (REPO_ROOT / "llms.txt").read_text(encoding="utf-8")
    for required in (
        "https://api.gigalean.org/api/openapi.json",
        "https://api.gigalean.org/api/v1/search",
        "https://api.gigalean.org/mcp/v1",
        "https://api.gigalean.org/api/v1/submissions",
        "https://api.gigalean.org/api/v1/vbm/audit",
    ):
        assert required in llms, f"llms.txt missing route: {required}"

    app = create_asgi_app(REPO_ROOT)
    st, _, body = asyncio.run(_call_asgi(app, "GET", "/api/v1/vbm/audit"))
    assert st == 200
    vbm_doc = json.loads(body.decode("utf-8"))
    assert "affected" in vbm_doc and "stats" in vbm_doc
    assert "active_blocks" in vbm_doc["stats"]

    # Ensure OpenAPI 1.1.0 includes Type Search, candidate watchlist, decls manifest, and fixed count schemas
    assert spec["info"]["version"] == "1.1.0"
    for expected_path in (
        "/api/v1/typesearch",
        "/api/v1/typesearch/stats",
        "/api/candidates.json",
        "/index/decls_manifest.json",
        "/.well-known/mcp.json",
    ):
        assert expected_path in spec["paths"], f"Missing OpenAPI path: {expected_path}"
    summary_props = schemas["SummaryResponse"]["properties"]
    assert summary_props["tier_counts"]["additionalProperties"]["$ref"] == "#/components/schemas/TierCountEntry"
    assert summary_props["assistant_counts"]["additionalProperties"]["$ref"] == "#/components/schemas/BucketCountEntry"
    assert summary_props["trust_level_counts"]["additionalProperties"]["$ref"] == "#/components/schemas/BucketCountEntry"

