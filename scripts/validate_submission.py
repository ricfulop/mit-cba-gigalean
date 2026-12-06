#!/usr/bin/env python3
"""Validate a GigaLean Lean 4 proof or repository submission JSON file (CLI & CI intake)."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.submissions import render_formalization_yaml, validate_submission


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate a GigaLean proof or repository submission.")
    parser.add_argument("input", type=Path, help="Path to submission JSON file.")
    parser.add_argument("--check-lean", action="store_true", help="If lean binary is installed, run `lean` on proof snippets.")
    parser.add_argument("--emit-yaml", action="store_true", help="Print mathlib-initiative/formalization.yaml metadata.")
    args = parser.parse_args()

    payload = json.loads(args.input.read_text(encoding="utf-8"))
    ok, errors, record = validate_submission(payload)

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

    result = {"ok": ok, "errors": errors, "submission": record, "lean_check": lean_check}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.emit_yaml and ok:
        print("\n--- formalization.yaml ---")
        print(render_formalization_yaml(record))
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
