"""Wave 1 parity tests: MCP 35-tool coverage, POST /api/v1/typesearch, VBM structural search, OpenAPI 1.3.0, and CLI."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.asgi_app import TieredRateLimiter, create_asgi_app  # noqa: E402
from gigalean.mcp_server import GigaLeanMCPCore, MCP_RESOURCES, MCP_TOOLS, SERVER_INFO  # noqa: E402
from gigalean.submissions import save_submission  # noqa: E402
from gigalean.vbm_bridge import VBMVerifiedStore, extract_structural_signature  # noqa: E402


async def _call_asgi(
    asgi_app: Any,
    method: str,
    path: str,
    *,
    query: str = "",
    body: bytes = b"",
    extra_headers: list[tuple[bytes, bytes]] | None = None,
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

    req_headers: list[tuple[bytes, bytes]] = [(b"content-type", b"application/json")]
    if extra_headers:
        req_headers.extend(extra_headers)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "query_string": query.encode("utf-8"),
        "headers": req_headers,
    }
    await asgi_app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in start["headers"]}
    payload = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return int(start["status"]), headers, payload


def test_mcp_35_tools_6_resources_and_new_tool_calls(tmp_path: Path, monkeypatch: Any) -> None:
    assert SERVER_INFO["version"] == "1.3.0"
    assert len(MCP_TOOLS) == 35
    assert len(MCP_RESOURCES) == 6

    names = {t["name"] for t in MCP_TOOLS}
    for expected in (
        "gigalean_get_submission",
        "gigalean_submission_receipt",
        "gigalean_verifier_status",
        "gigalean_t3_summary",
        "gigalean_t3_repo",
        "gigalean_t3_file",
        "gigalean_audit_lean",
        "gigalean_vbm_list_blocks",
    ):
        assert expected in names, f"Missing MCP tool: {expected}"

    # Verify new properties on existing tool schemas
    by_name = {t["name"]: t["inputSchema"]["properties"] for t in MCP_TOOLS}
    assert "snapshot_id" in by_name["gigalean_type_search"]
    for tname in ("gigalean_hybrid_search", "gigalean_subgoal_retrieve"):
        assert "include_compiled" in by_name[tname]
        assert "deduplicate" in by_name[tname]

    monkeypatch.setenv("GIGALEAN_VBM_DB", str(tmp_path / "vbm.db"))
    monkeypatch.setenv("GIGALEAN_SUBMISSIONS_DIR", str(tmp_path / "subs"))
    core = GigaLeanMCPCore(REPO_ROOT)

    # New resources
    res_openapi = core.read_resource("gigalean://api/openapi.json")
    assert json.loads(res_openapi["text"])["info"]["version"] == "1.3.0"
    res_t0 = core.read_resource("gigalean://api/t0-coverage.json")
    assert isinstance(json.loads(res_t0["text"]), dict)

    # gigalean_audit_lean
    audit = core.call_tool("gigalean_audit_lean", {"lean_code": "theorem t : 1 = 1 := rfl"})
    assert audit["ok"] is True
    assert audit["audit"]["sorry_free"] is True

    # gigalean_verifier_status & gigalean_t3_summary
    vstat = core.call_tool("gigalean_verifier_status", {})
    assert isinstance(vstat, dict) and "online" in vstat
    t3sum = core.call_tool("gigalean_t3_summary", {"top_pools": 5})
    assert isinstance(t3sum, dict)

    # gigalean_get_submission & gigalean_submission_receipt
    ok, errs, rec = save_submission(
        REPO_ROOT,
        {
            "kind": "proof_snippet",
            "title": "Wave 1 Submission Lookup Test",
            "author": "Test",
            "domain": "algebra",
            "lean_code": "theorem wave1_ok : True := trivial",
        },
    )
    assert ok and not errs
    sub_out = core.call_tool("gigalean_get_submission", {"submission_id": rec["submission_id"]})
    assert sub_out["ok"] is True
    assert sub_out["submission"]["submission_id"] == rec["submission_id"]

    rcpt_out = core.call_tool("gigalean_submission_receipt", {"submission_id": rec["submission_id"]})
    assert rcpt_out["ok"] is False and rcpt_out["error"] == "not_found"

    # gigalean_type_search stale_snapshot handling
    stale = core.call_tool(
        "gigalean_type_search",
        {"query": "Nat.add_comm", "snapshot_id": "snap-definitely-stale", "include_upstream": False},
    )
    assert stale.get("error") == "stale_snapshot"


def test_vbm_structural_signature_and_search_blocks(tmp_path: Path) -> None:
    sig1 = extract_structural_signature("theorem add_comm_a (n m : Nat) : n + m = m + n := by omega")
    sig2 = extract_structural_signature("lemma add_comm_b (x y : Nat) : x + y = y + x := Nat.add_comm x y")
    assert sig1 == sig2
    assert "_v0 + _v1 = _v1 + _v0" in sig1

    store = VBMVerifiedStore(tmp_path / "vbm_struct.db")
    reg = store.register_block(
        "vbm:test1",
        "Commutativity of Nat addition",
        "theorem my_add_comm (n m : Nat) : n + m = m + n := by omega",
        deps=[{"repo": "leanprover-community/mathlib4", "path": "Mathlib/Init/Zero.lean", "pinned_sha": "abcdef1234567"}],
        domain="algebra",
    )
    assert reg["domain"] == "algebra"
    assert reg["structural_signature"] == sig1

    store.register_block(
        "vbm:test2",
        "Reflexivity of equality",
        "theorem my_refl (a : Int) : a = a := rfl",
        deps=[],
        domain="logic-foundations",
    )

    # Search by name-invariant structural query with different names/variables
    res_struct = store.search_blocks(structural_query="lemma other_name (p q : Nat) : p + q = q + p := sorry")
    assert res_struct["ok"] is True
    assert res_struct["count"] == 1
    assert res_struct["blocks"][0]["block_id"] == "vbm:test1"
    assert res_struct["blocks"][0]["structural_match"] == "exact"

    # Search by domain
    res_dom = store.search_blocks(domain="logic-foundations")
    assert res_dom["count"] == 1
    assert res_dom["blocks"][0]["block_id"] == "vbm:test2"


def test_asgi_post_typesearch_snapshot_vbm_list_and_hybrid_flags(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("GIGALEAN_VBM_DB", str(tmp_path / "vbm_asgi.db"))
    assert TieredRateLimiter.classify_tier("POST", "/api/v1/typesearch") == "read"
    assert TieredRateLimiter.classify_tier("POST", "/api/v1/loogle") == "read"

    app = create_asgi_app(REPO_ROOT)

    # GET /api/v1/typesearch with stale snapshot_id -> 409
    st_stale, _, body_stale = asyncio.run(
        _call_asgi(
            app,
            "GET",
            "/api/v1/typesearch",
            query="q=Nat.add_comm&include_upstream=false&snapshot_id=snap-bogus-0000",
        )
    )
    assert st_stale == 409
    assert json.loads(body_stale)["error"] == "stale_snapshot"

    # POST /api/v1/typesearch with inline lake_manifest mentioning cslib -> prefer_cslib=True
    manifest = json.dumps({"packages": [{"name": "cslib", "url": "https://github.com/leanprover/cslib"}]})
    st_post, _, body_post = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/typesearch",
            body=json.dumps(
                {
                    "query": "Nat.add_comm",
                    "lake_manifest": manifest,
                    "include_upstream": False,
                    "include_compiled": False,
                    "deduplicate": False,
                    "limit": 5,
                }
            ).encode("utf-8"),
        )
    )
    assert st_post == 200
    ts_doc = json.loads(body_post)
    assert ts_doc["prefer_cslib"] is True
    assert ts_doc["deduplicated"] is False

    # POST /api/v1/typesearch stale snapshot -> 409
    st_post_stale, _, _ = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/typesearch",
            body=json.dumps(
                {"query": "Nat.add_comm", "include_upstream": False, "snapshot_id": "snap-bogus-9999"}
            ).encode("utf-8"),
        )
    )
    assert st_post_stale == 409

    # POST /api/v1/search/hybrid & /api/v1/subgoal-retrieve accept include_compiled & deduplicate
    st_hyb, _, body_hyb = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/search/hybrid",
            body=json.dumps({"query": "Nat.add_comm", "include_compiled": False, "deduplicate": False, "limit": 5}).encode("utf-8"),
        )
    )
    assert st_hyb == 200
    hyb_doc = json.loads(body_hyb)
    assert hyb_doc["include_compiled"] is False
    assert hyb_doc["deduplicate"] is False

    st_subg, _, body_subg = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/subgoal-retrieve",
            body=json.dumps(
                {
                    "goal_statement": "n + m = m + n",
                    "include_compiled": False,
                    "deduplicate": False,
                    "max_queries": 2,
                }
            ).encode("utf-8"),
        )
    )
    assert st_subg == 200
    subg_doc = json.loads(body_subg)
    assert subg_doc["include_compiled"] is False
    assert subg_doc["deduplicate"] is False

    # POST /api/v1/vbm/blocks then GET /api/v1/vbm/blocks with structural_query
    st_reg, _, _ = asyncio.run(
        _call_asgi(
            app,
            "POST",
            "/api/v1/vbm/blocks",
            body=json.dumps(
                {
                    "block_id": "vbm:asgi_demo",
                    "statement_title": "ASGI Structural Search Demo",
                    "lean_statement": "theorem demo_mul (x y : Nat) : x * y = y * x := Nat.mul_comm x y",
                    "domain": "number-theory",
                    "dependencies": [],
                }
            ).encode("utf-8"),
        )
    )
    assert st_reg == 201

    st_list, _, body_list = asyncio.run(
        _call_asgi(
            app,
            "GET",
            "/api/v1/vbm/blocks",
            query="domain=number-theory&structural_query=lemma+foo+(a+b+:+Nat)+:+a+*+b+%3D+b+*+a+:=+sorry",
        )
    )
    assert st_list == 200
    list_doc = json.loads(body_list)
    assert list_doc["ok"] is True
    assert list_doc["count"] == 1
    assert list_doc["blocks"][0]["block_id"] == "vbm:asgi_demo"
    assert list_doc["blocks"][0]["structural_match"] == "exact"


def test_openapi_v1_3_endpoints_and_cli_subcommands(tmp_path: Path) -> None:
    spec = json.loads((REPO_ROOT / "api" / "openapi.json").read_text(encoding="utf-8"))
    assert spec["info"]["version"] == "1.3.0"
    for p in (
        "/api/v1/spec-audit",
        "/api/v1/translate",
        "/api/v1/t0/coverage",
        "/api/v1/t0/receipt",
        "/api/v1/t0/pools",
        "/api/v1/t0/queue",
        "/api/v1/t0/replay",
        "/api/v1/t3/summary",
        "/api/v1/t3/repo",
        "/api/v1/t3/file",
        "/api/v1/t3/queue",
        "/api/v1/vbm/register",
        "/api/v1/vbm/audit-toolchain",
        "/api/v1/vbm/export",
        "/api/v1/submissions/{submission_id}",
        "/api/v1/submissions/{submission_id}/receipt",
        "/api/v1/verifier/status",
        "/api/v1/trending",
        "/api/v1/profiles",
        "/api/v1/profiles/{handle}",
        "/api/v1/attributions",
    ):
        assert p in spec["paths"], f"Missing OpenAPI 1.3.0 path: {p}"
    assert "post" in spec["paths"]["/api/v1/typesearch"]
    assert "get" in spec["paths"]["/api/v1/vbm/blocks"]
    assert spec["components"]["schemas"]["SubmissionRequest"]["properties"]["lean_toolchain"]["default"] == "leanprover/lean4:v4.37.1"
    assert len(spec["components"]["schemas"]["McpInfoResponse"]["properties"]["tools"]["example"]) == 35

    # Verify new CLI subcommands in install.sh & scripts/gigalean.py
    fake_home = tmp_path / "home"
    bin_dir = tmp_path / "bin"
    env = os.environ.copy()
    env.update({"HOME": str(fake_home), "GIGALEAN_HOME": str(fake_home / ".gigalean"), "GIGALEAN_SKIP_CLAUDE_CLI": "1"})
    subprocess.run(
        ["sh", str(REPO_ROOT / "docs" / "install.sh"), "--bin-dir", str(bin_dir), "--no-skill", "--no-mcp", "--no-doctor"],
        env=env,
        check=True,
    )
    cli = bin_dir / "gigalean"
    help_out = subprocess.check_output([str(cli), "--help"], env=env, text=True)
    for cmd in ("spec-audit", "t0-coverage", "t0-receipt", "t0-replay", "t3", "vbm", "verifier-status", "submission"):
        assert cmd in help_out, f"Missing CLI subcommand in install.sh: {cmd}"
    ts_help = subprocess.check_output([str(cli), "typesearch", "--help"], env=env, text=True)
    for flag in ("--prefer-cslib", "--lake-manifest", "--t0-only", "--no-compiled", "--no-deduplicate"):
        assert flag in ts_help, f"Missing typesearch flag: {flag}"

    local_help = subprocess.check_output([sys.executable, str(REPO_ROOT / "scripts" / "gigalean.py"), "--help"], text=True)
    for cmd in ("typesearch-batch", "hybrid", "subgoal-retrieve", "translate", "spec-audit", "audit-lean", "t0-coverage", "t3", "vbm"):
        assert cmd in local_help, f"Missing local CLI subcommand: {cmd}"


def test_docs_and_discovery_manifests_match_v1_3_0() -> None:
    mcp_manifest = json.loads((REPO_ROOT / "docs" / ".well-known" / "mcp.json").read_text(encoding="utf-8"))
    assert mcp_manifest["version"] == "1.3.0"
    assert mcp_manifest["tools_count"] == len(MCP_TOOLS) == 35
    assert mcp_manifest["resources_count"] == len(MCP_RESOURCES) == 6
    assert mcp_manifest["vbm_mcp_url"] == "https://vbm.gigalean.org/mcp/v1"
    assert mcp_manifest["wolfram_paclet"] == "https://github.com/ricfulop/gigalean-wolfram"

    docs_skill = (REPO_ROOT / "docs" / "skills" / "gigalean" / "SKILL.md").read_text(encoding="utf-8")
    root_skill = (REPO_ROOT / "skills" / "gigalean" / "SKILL.md").read_text(encoding="utf-8")
    assert docs_skill == root_skill
    assert "https://vbm.gigalean.org/mcp/v1" in docs_skill
    assert "https://github.com/ricfulop/gigalean-wolfram" in docs_skill

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "18-tool MCP server" not in readme
    assert "All 18 Hosted MCP Tools" not in readme
    for tool in MCP_TOOLS:
        assert tool["name"] in readme, f"README.md missing MCP tool: {tool['name']}"

    llms_txt = (REPO_ROOT / "llms.txt").read_text(encoding="utf-8")
    assert "https://vbm.gigalean.org/mcp/v1" in llms_txt
    assert "https://github.com/ricfulop/gigalean-wolfram" in llms_txt

    html = (REPO_ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    for needle in (
        "typesearch-prefer-cslib",
        "typesearch-include-compiled",
        "typesearch-deduplicate",
        "https://github.com/leanprover/cslib",
        "https://github.com/lfglabs-dev/turbo-lean",
        "https://vbm.gigalean.org/",
    ):
        assert needle in html, f"docs/index.html missing: {needle}"
    assert "GigaLean's 2.8M files" not in html

    app_js = (REPO_ROOT / "docs" / "assets" / "app.js").read_text(encoding="utf-8")
    for needle in ("prefer_cslib", "include_compiled", "deduplicate", "elaborated_olean", "duplicate_count"):
        assert needle in app_js, f"docs/assets/app.js missing: {needle}"
