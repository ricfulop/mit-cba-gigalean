"""Configure LAN-speed Forgejo pull mirrors for MIT CBA GigaLean upstream repositories."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser(description="Create/list Forgejo pull mirrors for GigaLean upstream repos.")
    parser.add_argument("--host", default="forge.cba.mit.edu", help="Forgejo hostname.")
    parser.add_argument("--owner", default="gigalean-mirrors", help="Target Forgejo user or org namespace.")
    parser.add_argument("--assistant", default="lean4", choices=["lean4", "all"], help="Mirror Lean 4 only (~4.84 GB) or all repos (~17.65 GB).")
    parser.add_argument("--execute", action="store_true", help="Actually invoke `fj repo migrate --mirror`. Default is dry-run.")
    args = parser.parse_args()

    repos_path = REPO_ROOT / "api" / "repos.json"
    if not repos_path.exists():
        raise SystemExit("Run scripts/sync.py first to populate api/repos.json.")

    repos = json.loads(repos_path.read_text(encoding="utf-8")).get("repositories", [])
    if args.assistant == "lean4":
        selected = [r for r in repos if r["proof_assistant"] == "lean4"]
    else:
        selected = repos

    total_kb = sum(int(r.get("upstream_size_kb", 0)) for r in selected)
    print(f"Target host={args.host} owner={args.owner} repos={len(selected)} estimated_disk={total_kb / 1024 / 1024:.2f} GB")

    for r in selected:
        src_url = f"https://github.com/{r['full_name']}.git"
        mirror_name = r["full_name"].replace("/", "__")
        cmd = [
            "fj", "-H", args.host, "repo", "migrate",
            "--mirror", "--service", "git",
            src_url, f"{args.owner}/{mirror_name}",
        ]
        if not args.execute:
            print("DRY-RUN:", " ".join(cmd))
        else:
            res = subprocess.run(cmd, capture_output=True, text=True)
            status = "OK" if res.returncode == 0 else f"ERR: {res.stderr.strip()[:120]}"
            print(f"{mirror_name}: {status}")


if __name__ == "__main__":
    main()
