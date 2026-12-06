"""Incrementally push commits from GitHub Actions (or local HEAD) to CBA Forgejo without hitting HTTP 413."""

from __future__ import annotations

import argparse
import os
import stat
import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_git(root: Path, *args: str, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", "-c", "credential.helper=", "-C", str(root), *args],
        capture_output=True,
        text=True,
        env=env,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")
    return res


def mirror_to_forgejo(
    root: Path,
    url: str,
    branch: str = "main",
    username: str = "ric.fulop",
) -> dict[str, str | int]:
    """Push missing commits between remote Forgejo tip and local HEAD sequentially."""
    tok = os.environ.get("FORGEJO_TOKEN", "").strip()
    if not tok:
        raise RuntimeError("FORGEJO_TOKEN is required to mirror to Forgejo.")

    with tempfile.TemporaryDirectory() as tmpdir:
        askpass = Path(tmpdir) / "askpass.sh"
        askpass.write_text(
            "#!/bin/sh\n"
            "case \"$1\" in\n"
            f"  *Username*|*username*) printf '%s\\n' '{username}' ;;\n"
            "  *) printf '%s\\n' \"$FORGEJO_TOKEN\" ;;\n"
            "esac\n",
            encoding="utf-8",
        )
        os.chmod(askpass, stat.S_IRUSR | stat.S_IXUSR)
        env = os.environ.copy()
        env["GIT_ASKPASS"] = str(askpass)
        env["GIT_TERMINAL_PROMPT"] = "0"

        local_head = _run_git(root, "rev-parse", "HEAD").stdout.strip()
        ls_res = _run_git(root, "ls-remote", url, f"refs/heads/{branch}", env=env, check=True).stdout.strip()
        remote_head = ls_res.split()[0] if ls_res else ""

        if remote_head == local_head:
            print(f"Forgejo already up to date at {local_head[:10]}.")
            return {"status": "up_to_date", "pushed_commits": 0, "head_sha": local_head}

        if remote_head:
            # Ensure local shallow clone has enough history or verify ancestry cleanly.
            anc = _run_git(root, "cat-file", "-e", f"{remote_head}^{{commit}}", check=False)
            if anc.returncode != 0:
                _run_git(root, "fetch", "--unshallow", check=False)
                _run_git(root, "fetch", url, f"refs/heads/{branch}", env=env, check=False)
            rev_range = f"{remote_head}..HEAD"
        else:
            rev_range = "HEAD"

        commits = _run_git(root, "rev-list", "--reverse", rev_range).stdout.splitlines()
        for i, sha in enumerate(commits, 1):
            _run_git(root, "push", "-q", url, f"{sha}:refs/heads/{branch}", env=env, check=True)
            print(f"Mirrored commit {i}/{len(commits)} to Forgejo: {sha[:10]}")

        return {"status": "mirrored", "pushed_commits": len(commits), "head_sha": local_head}


def main() -> None:
    parser = argparse.ArgumentParser(description="Mirror local HEAD commits sequentially to CBA Forgejo.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--url", default="https://forge.cba.mit.edu/ric.fulop/mit-cba-gigalean.git")
    parser.add_argument("--branch", default="main")
    parser.add_argument("--username", default="ric.fulop")
    args = parser.parse_args()

    res = mirror_to_forgejo(args.root.resolve(), args.url, branch=args.branch, username=args.username)
    print(res)


if __name__ == "__main__":
    main()
