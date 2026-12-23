"""Tests for the Missing Lemma / Megatheorem Leaderboard and curl install.sh."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path

from gigalean.asgi_app import create_asgi_app
from gigalean.leaderboard import GigaLeanLeaderboard
from gigalean.mcp_server import GigaLeanMCPCore

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_asgi_get(app, path: str, query_string: str = "") -> tuple[int, dict[str, str], bytes]:
    body_chunks: list[bytes] = []
    status_holder: list[int] = [0]
    headers_holder: dict[str, str] = {}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            status_holder[0] = msg["status"]
            for k, v in msg.get("headers") or []:
                headers_holder[k.decode("latin1").lower()] = v.decode("latin1")
        elif msg["type"] == "http.response.body":
            body_chunks.append(msg.get("body") or b"")

    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": query_string.encode("utf-8"),
        "headers": [],
    }
    asyncio.run(app(scope, receive, send))
    return status_holder[0], headers_holder, b"".join(body_chunks)


def test_leaderboard_json_and_filtering() -> None:
    lb = GigaLeanLeaderboard(REPO_ROOT)
    doc = lb.load()
    assert doc["summary"]["total_entries"] > 100
    assert doc["summary"]["megatheorem_count"] > 50
    assert doc["summary"]["sorry_count"] > 50

    megas = lb.query(kind="megatheorem", limit=10)
    assert megas["count"] == 10
    assert all(e["kind"] == "megatheorem" for e in megas["entries"])
    assert all(e["head_sha"] and e["url"].startswith("https://github.com/") for e in megas["entries"])

    sorrys = lb.query(kind="sorry", sort="refs", limit=10)
    assert sorrys["count"] == 10
    assert all(e["kind"] == "sorry" for e in sorrys["entries"])

    mazur = lb.query(q="mazur", limit=10)
    assert mazur["total_matched"] >= 1
    assert any("mazur" in e["name"].lower() for e in mazur["entries"])


def test_leaderboard_mcp_tool_and_asgi_endpoint() -> None:
    core = GigaLeanMCPCore(REPO_ROOT)
    tool_names = [t["name"] for t in core.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]]
    assert "gigalean_leaderboard" in tool_names

    res = core.call_tool("gigalean_leaderboard", {"kind": "megatheorem", "limit": 5})
    assert res["count"] == 5
    assert all(e["kind"] == "megatheorem" for e in res["entries"])

    app = create_asgi_app(REPO_ROOT)
    status, _, raw = _run_asgi_get(app, "/api/v1/leaderboard", "kind=megatheorem&limit=5")
    assert status == 200
    payload = json.loads(raw.decode("utf-8"))
    assert payload["count"] == 5
    assert payload["entries"][0]["kind"] == "megatheorem"


def test_install_sh_isolated_home(tmp_path: Path) -> None:
    install_sh = REPO_ROOT / "docs" / "install.sh"
    assert install_sh.is_file()

    # Check POSIX shell syntax
    chk = subprocess.run(["sh", "-n", str(install_sh)], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stderr

    # Simulate an isolated HOME with Cursor, Codex, Gemini, OpenResearch, and Zed dirs
    fake_home = tmp_path / "home"
    (fake_home / ".cursor").mkdir(parents=True)
    (fake_home / ".codex").mkdir(parents=True)
    (fake_home / ".gemini").mkdir(parents=True)
    (fake_home / ".config" / "openresearch").mkdir(parents=True)
    (fake_home / ".config" / "zed").mkdir(parents=True)
    # Seed existing Cursor and Zed configs to verify non-destructive merge
    (fake_home / ".cursor" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"existing": {"url": "https://example.com/mcp"}}}),
        encoding="utf-8",
    )
    (fake_home / ".config" / "zed" / "settings.json").write_text(
        json.dumps({"theme": "One Dark", "context_servers": {"other": {"url": "https://example.com/mcp"}}}),
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    env = os.environ.copy()
    env.update(
        {
            "HOME": str(fake_home),
            "GIGALEAN_HOME": str(fake_home / ".gigalean"),
            "GIGALEAN_SKIP_CLAUDE_CLI": "1",
        }
    )

    proc = subprocess.run(
        ["sh", str(install_sh), "--bin-dir", str(bin_dir), "--no-skill", "--no-doctor"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr

    cli = bin_dir / "gigalean"
    assert cli.is_file() and os.access(cli, os.X_OK)

    # Verify CLI runs cleanly (--help)
    h = subprocess.run([str(cli), "--help"], env=env, capture_output=True, text=True)
    assert h.returncode == 0
    assert "leaderboard" in h.stdout
    assert "typesearch" in h.stdout
    assert "typesearch-batch" in h.stdout
    assert "hybrid" in h.stdout
    assert "subgoal-retrieve" in h.stdout
    assert "translate" in h.stdout
    assert "submit" in h.stdout
    assert "decl," in h.stdout
    page_help = subprocess.check_output([str(cli), "decls", "--help"], env=env, text=True)
    assert "--cursor" in page_help and "--max-decls" in page_help
    ts_help = subprocess.check_output([str(cli), "typesearch", "--help"], env=env, text=True)
    assert "--prefer-mathlib" in ts_help and "--include-private" in ts_help and "--sorry-free" in ts_help and "--lean-version" in ts_help
    hyb_help = subprocess.check_output([str(cli), "hybrid", "--help"], env=env, text=True)
    assert "--limit" in hyb_help and "--paper-limit" in hyb_help and "--verified-only" in hyb_help
    p1_help = subprocess.check_output([str(cli), "subgoal-retrieve", "--help"], env=env, text=True)
    assert "--goal" in p1_help and "--diagnostic" in p1_help and "--max-queries" in p1_help

    # Verify non-destructive MCP merges across clients
    cursor_cfg = json.loads((fake_home / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
    assert "existing" in cursor_cfg["mcpServers"]
    assert cursor_cfg["mcpServers"]["gigalean"]["url"] == "https://api.gigalean.org/mcp/v1"

    codex_toml = (fake_home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert "[mcp_servers.gigalean]" in codex_toml

    gemini_cfg = json.loads((fake_home / ".gemini" / "settings.json").read_text(encoding="utf-8"))
    assert gemini_cfg["mcpServers"]["gigalean"]["url"] == "https://api.gigalean.org/mcp/v1"

    orx_cfg = json.loads((fake_home / ".config" / "openresearch" / "mcp.json").read_text(encoding="utf-8"))
    assert orx_cfg["mcpServers"]["gigalean"]["url"] == "https://api.gigalean.org/mcp/v1"

    zed_cfg = json.loads((fake_home / ".config" / "zed" / "settings.json").read_text(encoding="utf-8"))
    assert zed_cfg["theme"] == "One Dark"
    assert "other" in zed_cfg["context_servers"]
    assert zed_cfg["context_servers"]["gigalean"]["url"] == "https://api.gigalean.org/mcp/v1"

    # Re-run to verify idempotency (Codex TOML shouldn't duplicate section)
    proc2 = subprocess.run(
        ["sh", str(install_sh), "--bin-dir", str(bin_dir), "--no-skill", "--no-doctor"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc2.returncode == 0, proc2.stderr
    codex_toml2 = (fake_home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert codex_toml2.count("[mcp_servers.gigalean]") == 1
