#!/usr/bin/env python3
"""Record or update a Diffo differential-audit receipt in api/diffo_audits.json.

Used by `.github/workflows/diffo-audit.yml` after running `diffo-cli` against an
executable Lean 4 model and its target implementation, and by `gigalean/crawler.py`
to project `diffo_audited` badge metadata onto `api/repos.json`.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_diffo_audits(repo_root: Path) -> dict[str, Any]:
    path = repo_root / "api" / "diffo_audits.json"
    if not path.is_file():
        return {
            "schema_version": 1,
            "updated_at_utc": utcnow_iso(),
            "tool": "pae-labs/Diffo",
            "paper": "https://arxiv.org/abs/2612.15219",
            "audits": {},
        }
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("audits"), dict):
            return doc
    except Exception:
        pass
    return {
        "schema_version": 1,
        "updated_at_utc": utcnow_iso(),
        "tool": "pae-labs/Diffo",
        "paper": "https://arxiv.org/abs/2612.15219",
        "audits": {},
    }


def diffo_fields_for_repo(full_name: str, audits_doc: dict[str, Any] | None) -> dict[str, Any]:
    """Return compact `diffo_*` fields for a repo record in api/repos.json."""
    if not audits_doc or not isinstance(audits_doc.get("audits"), dict):
        return {}
    audits = audits_doc["audits"]
    entry = audits.get(full_name)
    if entry is None:
        lower = full_name.lower()
        for k, v in audits.items():
            if k.lower() == lower:
                entry = v
                break
    if not isinstance(entry, dict):
        return {}
    status = str(entry.get("status") or "audited")
    out: dict[str, Any] = {
        "diffo_audited": True,
        "diffo_status": status,
    }
    if entry.get("report_url"):
        out["diffo_report_url"] = str(entry["report_url"])
    if entry.get("summary"):
        out["diffo_summary"] = str(entry["summary"])
    if entry.get("audited_at_utc"):
        out["diffo_audited_at"] = str(entry["audited_at_utc"])
    if entry.get("discrepancies_found") is not None:
        out["diffo_discrepancies"] = int(entry["discrepancies_found"])
    if entry.get("issues_fixed") is not None:
        out["diffo_fixed"] = int(entry["issues_fixed"])
    return out


def upsert_diffo_audit(
    repo_root: Path,
    *,
    repo: str,
    status: str = "passed",
    pinned_sha: str | None = None,
    mode: str = "random",
    inputs_tested: int = 0,
    discrepancies_found: int = 0,
    issues_fixed: int = 0,
    source: str = "github_action",
    report_url: str | None = None,
    summary: str | None = None,
    unit: str | None = None,
    target_lang: str | None = None,
    tool_version: str = "diffo-cli",
    update_repos_json: bool = True,
) -> dict[str, Any]:
    """Insert or update a repository's Diffo audit receipt and optionally refresh api/repos.json."""
    doc = load_diffo_audits(repo_root)
    now = utcnow_iso()
    norm_status = status if status in {"passed", "audited", "findings", "config_detected"} else "audited"
    if not summary:
        if norm_status == "passed":
            summary = f"0 discrepancies across {inputs_tested:,} differential inputs ({mode})" if inputs_tested else "Differential audit passed (0 discrepancies)"
        elif norm_status == "findings":
            summary = f"{discrepancies_found} discrepancy(ies) found ({issues_fixed} fixed)"
        else:
            summary = "Differentially audited with Diffo"

    entry: dict[str, Any] = {
        "repo": repo,
        "status": norm_status,
        "pinned_sha": pinned_sha,
        "audited_at_utc": now,
        "source": source,
        "tool_version": tool_version,
        "mode": mode,
        "inputs_tested": int(inputs_tested),
        "discrepancies_found": int(discrepancies_found),
        "issues_fixed": int(issues_fixed),
        "summary": summary,
        "report_url": report_url or "https://github.com/pae-labs/Diffo/blob/main/docs/trophies/README.md",
    }
    if unit:
        entry["unit"] = unit
    if target_lang:
        entry["target_lang"] = target_lang

    # Preserve canonical casing if an entry already existed under different case
    existing_key = next((k for k in doc["audits"] if k.lower() == repo.lower()), repo)
    if existing_key != repo:
        del doc["audits"][existing_key]
    doc["audits"][repo] = entry
    doc["updated_at_utc"] = now
    doc["total_audited"] = len(doc["audits"])

    out_path = repo_root / "api" / "diffo_audits.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if update_repos_json:
        repos_path = repo_root / "api" / "repos.json"
        if repos_path.is_file():
            try:
                rdoc = json.loads(repos_path.read_text(encoding="utf-8"))
                changed = False
                for rec in rdoc.get("repositories", []):
                    if isinstance(rec, dict) and str(rec.get("full_name", "")).lower() == repo.lower():
                        rec.update(diffo_fields_for_repo(rec["full_name"], doc))
                        changed = True
                if changed:
                    repos_path.write_text(json.dumps(rdoc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            except Exception as exc:
                print(f"[diffo] warning updating api/repos.json: {exc}", file=sys.stderr)

    return entry


def main() -> int:
    ap = argparse.ArgumentParser(description="Record a Diffo differential audit receipt in GigaLean.")
    ap.add_argument("--repo", required=True, help="GitHub repository full name (owner/repo)")
    ap.add_argument("--status", default="passed", choices=["passed", "audited", "findings", "config_detected"])
    ap.add_argument("--pinned-sha", default=None)
    ap.add_argument("--mode", default="random")
    ap.add_argument("--inputs-tested", type=int, default=0)
    ap.add_argument("--discrepancies", type=int, default=0)
    ap.add_argument("--fixed", type=int, default=0)
    ap.add_argument("--source", default="github_action")
    ap.add_argument("--report-url", default=None)
    ap.add_argument("--summary", default=None)
    ap.add_argument("--unit", default=None)
    ap.add_argument("--target-lang", default=None)
    ap.add_argument("--tool-version", default="diffo-cli")
    ap.add_argument("--no-update-repos", action="store_true")
    args = ap.parse_args()

    entry = upsert_diffo_audit(
        REPO_ROOT,
        repo=args.repo,
        status=args.status,
        pinned_sha=args.pinned_sha,
        mode=args.mode,
        inputs_tested=args.inputs_tested,
        discrepancies_found=args.discrepancies,
        issues_fixed=args.fixed,
        source=args.source,
        report_url=args.report_url,
        summary=args.summary,
        unit=args.unit,
        target_lang=args.target_lang,
        tool_version=args.tool_version,
        update_repos_json=not args.no_update_repos,
    )
    print(json.dumps(entry, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
