"""Regression tests for Wolfram paclet, VBM headless MCP, and WolframInstitute repo curation."""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_registry_curates_wolfram_institute_lean_repos():
    reg = json.loads((REPO_ROOT / "config" / "registry.json").read_text(encoding="utf-8"))
    curated = reg["curated_repos"]
    names = [r["full_name"] for r in curated]
    assert len(names) == len(set(names)), "Duplicate full_name in curated_repos"
    for expected in (
        "WolframInstitute/LeanLink",
        "WolframInstitute/TuringMachine",
        "WolframInstitute/Rule30PrizeKit",
    ):
        assert expected in names

    org_blocks = [a for a in reg.get("auto_discover", []) if a.get("type") == "org_lean"]
    watched_orgs = {o["org"] for blk in org_blocks for o in blk.get("orgs", [])}
    assert "WolframInstitute" in watched_orgs


def test_docs_index_exposes_wolfram_paclet_and_vbm_headless_mcp():
    html = (REPO_ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    for needle in (
        "MITCBA/GigaLean",
        "https://github.com/ricfulop/gigalean-wolfram",
        "Wolfram/LeanLink",
        "VBMVerifyProofObject",
        "GigaLeanLLMTools[]",
        "https://vbm.gigalean.org/mcp/v1",
        "https://vbm.gigalean.org/.well-known/mcp.json",
    ):
        assert needle in html

    # Verify every new data-copy-target resolves to an existing id in docs/index.html
    for target_id in (
        "code-wolfram-install",
        "code-wolfram-leanlink",
        "code-dual-mcp-wolfram",
    ):
        assert f'data-copy-target="{target_id}"' in html
        assert re.search(rf'\bid="{re.escape(target_id)}"', html)
