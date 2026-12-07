#!/usr/bin/env python3
"""Validate a GigaLean Lean 4 proof or repository submission JSON file or GitHub Issue body."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.submissions import render_formalization_yaml, save_submission, validate_submission

_ISSUE_HEADER_MAP = {
    "repository url": "repo_url",
    "title": "title",
    "author / organization": "author",
    "author": "author",
    "affiliation": "affiliation",
    "primary domain": "domain",
    "domain": "domain",
    "proof assistant": "proof_assistant",
    "tier": "tier",
    "paper id (optional)": "paper_id",
    "paper id": "paper_id",
    "commit sha (optional)": "commit_sha",
    "commit sha": "commit_sha",
    "license": "license",
    "notes": "notes",
    "lean code": "lean_code",
}


def parse_issue_form_body(body: str) -> dict[str, Any]:
    """Parse a GitHub Issue Form markdown body (`### Label\\n\\nValue`) into a submission dict."""
    sections: dict[str, str] = {}
    current_key: str | None = None
    buf: list[str] = []

    for line in body.splitlines():
        m = re.match(r"^###\s+(.+?)\s*$", line)
        if m:
            if current_key is not None:
                sections[current_key] = "\n".join(buf).strip()
            current_key = m.group(1).strip().lower()
            buf = []
        elif current_key is not None:
            buf.append(line)
    if current_key is not None:
        sections[current_key] = "\n".join(buf).strip()

    payload: dict[str, Any] = {}
    for raw_label, val in sections.items():
        if not val or val == "_No response_":
            continue
        field = _ISSUE_HEADER_MAP.get(raw_label)
        if not field:
            continue
        if field == "domain" and " " in val:
            val = val.split()[0].strip("`")
        if field == "lean_code":
            val = re.sub(r"^```[a-zA-Z0-9_-]*\n|\n```$", "", val.strip())
        payload[field] = val

    if payload.get("repo_url") and not payload.get("lean_code"):
        payload["kind"] = "repository"
    else:
        payload["kind"] = "proof_snippet"
    return payload


def verify_remote_git_repo(repo_url: str) -> tuple[bool, str | None, str | None]:
    """Confirm repository URL is reachable via git ls-remote and return HEAD SHA."""
    res = subprocess.run(
        ["git", "ls-remote", repo_url.rstrip("/") + ".git", "HEAD"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return False, None, (res.stderr.strip()[:160] or "git ls-remote returned empty HEAD")
    return True, res.stdout.strip().split()[0], None


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate a GigaLean proof or repository submission.")
    parser.add_argument("input", nargs="?", type=Path, help="Path to submission JSON file.")
    parser.add_argument("--from-issue-body", type=Path, default=None, help="Parse a GitHub Issue Form markdown body file.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="Repository root for --save.")
    parser.add_argument("--save", action="store_true", help="Persist valid submission into submissions/pending/.")
    parser.add_argument("--verify-remote", action="store_true", help="Verify repository URL reachability with git ls-remote.")
    parser.add_argument("--check-lean", action="store_true", help="If lean binary is installed, run `lean` on proof snippets.")
    parser.add_argument("--emit-yaml", action="store_true", help="Print mathlib-initiative/formalization.yaml metadata.")
    args = parser.parse_args()

    if args.from_issue_body:
        payload = parse_issue_form_body(args.from_issue_body.read_text(encoding="utf-8"))
    elif args.input:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
    else:
        parser.error("Either input JSON path or --from-issue-body is required.")

    ok, errors, record = validate_submission(payload)

    remote_check: dict[str, Any] | None = None
    if ok and args.verify_remote and record.get("kind") == "repository" and record.get("repo_url"):
        reachable, head_sha, err = verify_remote_git_repo(record["repo_url"])
        remote_check = {"reachable": reachable, "head_sha": head_sha, "error": err}
        if not reachable:
            ok = False
            errors.append(f"Remote repository check failed: {err}")
        elif not record.get("commit_sha") and head_sha:
            record["commit_sha"] = head_sha

    lean_check: dict[str, object] | None = None
    if ok and args.check_lean and record.get("kind") == "proof_snippet":
        lean_bin = shutil.which("lean")
        if lean_bin:
            with tempfile.TemporaryDirectory() as tmp:
                f = Path(tmp) / "Submission.lean"
                f.write_text(record["lean_code"] + "\n", encoding="utf-8")
                proc = subprocess.run([lean_bin, str(f)], capture_output=True, text=True, timeout=60)
                lean_check = {
                    "ran": True,
                    "exit_code": proc.returncode,
                    "stdout": proc.stdout[-2000:],
                    "stderr": proc.stderr[-2000:],
                }
                if proc.returncode != 0:
                    ok = False
                    errors.append(f"Lean kernel check failed (exit {proc.returncode}).")
        else:
            lean_check = {"ran": False, "note": "lean binary not found on PATH; ran static audit only."}

    if ok and args.save:
        saved_ok, saved_errs, saved_rec = save_submission(args.root.resolve(), {**payload, "commit_sha": record.get("commit_sha")})
        if not saved_ok:
            ok = False
            errors.extend(saved_errs)
        else:
            record = saved_rec

    result = {"ok": ok, "errors": errors, "submission": record, "remote_check": remote_check, "lean_check": lean_check}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.emit_yaml and ok:
        print("\n--- formalization.yaml ---")
        print(render_formalization_yaml(record))
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
