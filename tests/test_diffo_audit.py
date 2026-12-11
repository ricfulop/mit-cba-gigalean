"""Unit tests for Diffo differential audit receipts and crawler badge propagation."""

from __future__ import annotations

import json
from pathlib import Path

from gigalean.crawler import _diffo_fields_for_repo
from scripts.record_diffo_audit import diffo_fields_for_repo, load_diffo_audits, upsert_diffo_audit


def test_upsert_diffo_audit_and_repos_json_update(tmp_path: Path) -> None:
    api_dir = tmp_path / "api"
    api_dir.mkdir(parents=True)
    (api_dir / "repos.json").write_text(
        json.dumps(
            {
                "repositories": [
                    {"full_name": "lanyonai/AdvectionDiffusion", "formal_files": 21},
                    {"full_name": "leanprover-community/mathlib4", "formal_files": 7000},
                ]
            }
        ),
        encoding="utf-8",
    )

    entry = upsert_diffo_audit(
        tmp_path,
        repo="lanyonai/AdvectionDiffusion",
        status="passed",
        pinned_sha="71d2724e00000000000000000000000000000000",
        mode="random",
        inputs_tested=10000,
        discrepancies_found=0,
        report_url="https://github.com/ricfulop/mit-cba-gigalean/actions/runs/12345",
    )
    assert entry["status"] == "passed"
    assert "0 discrepancies across 10,000" in entry["summary"]

    doc = load_diffo_audits(tmp_path)
    assert doc["total_audited"] == 1
    assert "lanyonai/AdvectionDiffusion" in doc["audits"]

    # Case-insensitive lookup in both script and crawler helper
    fields_script = diffo_fields_for_repo("LanyonAI/AdvectionDiffusion", doc)
    fields_crawler = _diffo_fields_for_repo("LanyonAI/AdvectionDiffusion", doc)
    assert fields_script == fields_crawler
    assert fields_crawler["diffo_audited"] is True
    assert fields_crawler["diffo_status"] == "passed"
    assert fields_crawler["diffo_report_url"].endswith("/runs/12345")

    # api/repos.json should have been updated for the target repo only
    updated = json.loads((api_dir / "repos.json").read_text(encoding="utf-8"))
    by_name = {r["full_name"]: r for r in updated["repositories"]}
    assert by_name["lanyonai/AdvectionDiffusion"]["diffo_audited"] is True
    assert by_name["lanyonai/AdvectionDiffusion"]["diffo_status"] == "passed"
    assert "diffo_audited" not in by_name["leanprover-community/mathlib4"]


def test_seeded_diffo_audits_file_valid() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    doc = load_diffo_audits(repo_root)
    assert doc["total_audited"] >= 18
    assert "Broyojo/python-formalization" in doc["audits"]
    assert "pae-labs/Diffo" in doc["audits"]
    assert doc["audits"]["Broyojo/python-formalization"]["status"] == "passed"
