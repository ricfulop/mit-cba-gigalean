#!/usr/bin/env python3
"""Run the MIT CBA GigaLean MCP (stdio or Streamable HTTP) & REST API server."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.mcp_server import GigaLeanMCPCore, serve_http, serve_stdio


def main() -> None:
    parser = argparse.ArgumentParser(description="MIT CBA GigaLean MCP & REST API Server.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="Path to mit-cba-gigalean repo root.")
    parser.add_argument("--mirror-root", type=Path, default=None, help="Optional local Forgejo/Git mirror root.")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default="stdio",
        help="MCP transport: 'stdio' for OpenResearch/Claude/Cursor/Codex, 'http' for Streamable HTTP + REST + Web UI.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind host (http transport only).")
    parser.add_argument("--port", type=int, default=8420, help="HTTP bind port (http transport only; auto-advances if busy).")
    args = parser.parse_args()

    core = GigaLeanMCPCore(args.root, mirror_root=args.mirror_root)
    if args.transport == "stdio":
        serve_stdio(core)
    else:
        serve_http(core, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
