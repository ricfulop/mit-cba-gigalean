"""Unit tests for GigaLean MCP server, HTTP REST API, and Lean 4 proof submissions."""

from __future__ import annotations

import json
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.mcp_server import GigaLeanMCPCore, make_http_handler
from gigalean.submissions import audit_lean_code, render_formalization_yaml, save_submission, validate_submission


def test_audit_lean_code_clean_and_flagged() -> None:
    clean = """
import Mathlib.Data.Real.Basic

theorem sq_nonneg_demo (x : Real) : 0 ≤ x ^ 2 := by
  exact sq_nonneg x
"""
    res = audit_lean_code(clean)
    assert res["declaration_count"] == 1
    assert res["declarations"][0]["name"] == "sq_nonneg_demo"
    assert res["sorry_free"] is True
    assert res["axiom_free"] is True
    assert res["imports"] == ["Mathlib.Data.Real.Basic"]

    flagged = """
@[megatheorem]
axiom unproven_gap : True

lemma todo_proof : True := by
  sorry
"""
    res2 = audit_lean_code(flagged)
    assert res2["declaration_count"] == 2
    assert res2["sorry_free"] is False
    assert res2["axiom_free"] is False
    assert len(res2["sorry_lines"]) == 1
    assert len(res2["megatheorem_lines"]) == 1


def test_submission_validation_and_save(tmp_path: Path) -> None:
    ok, errors, rec = save_submission(
        tmp_path,
        {
            "kind": "proof_snippet",
            "title": "Fuzzy Null Cone Test Lemma",
            "author": "MIT CBA Researcher",
            "affiliation": "MIT CBA",
            "domain": "theoretical-physics-quantum-gravity",
            "paper_id": "arXiv:2601.00032",
            "lean_code": "theorem zero_le_demo (n : Nat) : 0 ≤ n := Nat.zero_le n",
        },
    )
    assert ok, f"Unexpected errors: {errors}"
    assert rec["submission_id"].startswith("sub-")
    assert (tmp_path / rec["saved_meta_file"]).exists()
    assert (tmp_path / rec["saved_lean_file"]).exists()
    assert (tmp_path / rec["saved_yaml_file"]).exists()
    yaml_txt = render_formalization_yaml(rec)
    assert "sorry_free: true" in yaml_txt

    ok_bad, errs_bad, _ = validate_submission({"kind": "repository", "title": "x", "author": "", "repo_url": "not-a-url"})
    assert not ok_bad
    assert len(errs_bad) >= 2


def test_mcp_jsonrpc_and_http_endpoints(tmp_path: Path) -> None:
    core = GigaLeanMCPCore(REPO_ROOT)

    init_resp = core.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "mit-cba-gigalean"

    tools_resp = core.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
    assert "gigalean_search" in tool_names
    assert "gigalean_read_decls" in tool_names
    assert "gigalean_submit_proof" in tool_names

    stats_resp = core.handle_jsonrpc(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "gigalean_stats", "arguments": {}}}
    )
    assert stats_resp["result"]["isError"] is False
    parsed_stats = json.loads(stats_resp["result"]["content"][0]["text"])
    assert parsed_stats["lean4_total_files"] > 300000

    res_resp = core.handle_jsonrpc(
        {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "gigalean://skills/gigalean/SKILL.md"}}
    )
    assert "MIT CBA GigaLean Skill" in res_resp["result"]["contents"][0]["text"]

    # Spin up ephemeral HTTP server on port 0 and verify REST + Streamable HTTP MCP
    handler = make_http_handler(core)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=5) as r:
            health = json.loads(r.read().decode("utf-8"))
            assert health["status"] == "ok"

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/search?q=graviton&limit=5", timeout=10) as r:
            search_res = json.loads(r.read().decode("utf-8"))
            assert search_res["count"] > 0

        mcp_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/mcp/v1",
            data=json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/list", "params": {}}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(mcp_req, timeout=5) as r:
            mcp_out = json.loads(r.read().decode("utf-8"))
            assert len(mcp_out["result"]["tools"]) >= 10
    finally:
        server.shutdown()
        server.server_close()


def test_issue_form_parser() -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from validate_submission import parse_issue_form_body

    issue_md = """### Repository URL

https://github.com/TensorLean/TensorLean

### Title

TensorLean GPU PTX Verification

### Author / Organization

TensorLean Authors

### Primary Domain

tensors-ml-gpu

### Proof Assistant

lean4

### License

Apache-2.0
"""
    payload = parse_issue_form_body(issue_md)
    assert payload["kind"] == "repository"
    assert payload["repo_url"] == "https://github.com/TensorLean/TensorLean"
    assert payload["domain"] == "tensors-ml-gpu"
    ok, errs, rec = validate_submission(payload)
    assert ok, errs
    assert rec["full_name"] == "TensorLean/TensorLean"
