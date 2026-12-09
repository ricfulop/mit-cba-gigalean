"""Chunked git commit and push helper to stay below strict HTTPS reverse-proxy limits."""

from __future__ import annotations

import argparse
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def batch_paths_by_size(
    items: list[tuple[str, int]],
    max_bytes: int = 700_000,
) -> list[list[str]]:
    """Bin-pack (path, size_bytes) items descending into batches <= max_bytes."""
    ordered = sorted(items, key=lambda kv: (-int(kv[1]), kv[0]))
    batches: list[list[str]] = []
    batch_sizes: list[int] = []
    for path_str, size in ordered:
        placed = False
        for i, cur in enumerate(batch_sizes):
            if cur + size <= max_bytes:
                batches[i].append(path_str)
                batch_sizes[i] += size
                placed = True
                break
        if not placed:
            batches.append([path_str])
            batch_sizes.append(int(size))
    return batches


def _git(root: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", "-c", "credential.helper=", "-C", str(root), *args],
        capture_output=True,
        text=True,
        env=env,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")
    return res


def _changed_entries(root: Path) -> tuple[list[tuple[str, int]], list[str]]:
    res = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "-z"],
        capture_output=True,
        check=True,
    )
    raw = res.stdout.decode("utf-8", errors="replace").split("\0")
    present: list[tuple[str, int]] = []
    deleted: list[str] = []
    idx = 0
    while idx < len(raw):
        entry = raw[idx]
        idx += 1
        if not entry:
            continue
        status = entry[:2]
        path_str = entry[3:]
        if "R" in status or "C" in status:
            if idx < len(raw) and raw[idx]:
                path_str = raw[idx]
                idx += 1
        full = root / path_str
        if "D" in status and not full.exists():
            deleted.append(path_str)
        elif full.is_file():
            present.append((path_str, full.stat().st_size))
        elif full.is_dir():
            for child in full.rglob("*"):
                if child.is_file() and ".git" not in child.parts:
                    present.append((str(child.relative_to(root)), child.stat().st_size))
    return present, deleted


def chunked_commit_and_push(
    root: Path,
    *,
    remote: str = "origin",
    branch: str = "main",
    max_bytes: int = 700_000,
    commit_prefix: str = "chore(sync): update GigaLean index",
    dry_run: bool = False,
) -> list[str]:
    """Commit pending changes in size-bounded batches and push each commit sequentially."""
    present, deleted = _changed_entries(root)
    if not present and not deleted:
        print("No working-tree changes to commit or push.")
        return []

    batches = batch_paths_by_size(present, max_bytes=max_bytes)
    if deleted:
        if batches:
            batches[0].extend(deleted)
        else:
            batches.append(deleted)

    if dry_run:
        for i, b in enumerate(batches, 1):
            print(f"DRY-RUN batch {i}/{len(batches)}: {len(b)} paths")
        return []

    created_shas: list[str] = []
    total = len(batches)
    for i, bpaths in enumerate(batches, 1):
        _git(root, "add", "-A", "--", *bpaths)
        diff = _git(root, "diff", "--cached", "--name-only").stdout.strip()
        if not diff:
            continue
        _git(root, "commit", "-q", "-m", f"{commit_prefix} (batch {i}/{total})")
        created_shas.append(_git(root, "rev-parse", "HEAD").stdout.strip())

    if not created_shas:
        return []

    tok = os.environ.get("FORGEJO_TOKEN", "").strip()
    env = os.environ.copy()
    with tempfile.TemporaryDirectory() as tmpdir:
        if tok:
            askpass = Path(tmpdir) / "askpass.sh"
            askpass.write_text(
                "#!/bin/sh\n"
                "case \"$1\" in\n"
                "  *Username*|*username*) printf '%s\\n' 'ric.fulop' ;;\n"
                "  *) printf '%s\\n' \"$FORGEJO_TOKEN\" ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            os.chmod(askpass, stat.S_IRUSR | stat.S_IXUSR)
            env["GIT_ASKPASS"] = str(askpass)
            env["GIT_TERMINAL_PROMPT"] = "0"

        def _rebase_onto_remote() -> list[str]:
            _git(root, "fetch", "-q", remote, branch, env=env)
            remote_ref = f"{remote}/{branch}"
            try:
                _git(root, "rebase", "-q", remote_ref, env=env)
            except RuntimeError:
                _git(root, "rebase", "--abort", check=False, env=env)
                # In rebase, 'theirs' keeps the newly generated sync commit on conflict.
                _git(root, "rebase", "-q", "-X", "theirs", remote_ref, env=env)
            revs = _git(root, "rev-list", "--reverse", f"{remote_ref}..HEAD", env=env).stdout.splitlines()
            return [r.strip() for r in revs if r.strip()]

        # Rebase before pushing in case concurrent commits landed on main during the sync run.
        created_shas = _rebase_onto_remote() or created_shas

        def _push_batches(shas: list[str], attempts: int = 4) -> list[str]:
            current = list(shas)
            for attempt in range(1, attempts + 1):
                try:
                    for i, sha in enumerate(current, 1):
                        _git(root, "push", "-q", remote, f"{sha}:refs/heads/{branch}", env=env)
                        print(f"Pushed batch {i}/{len(current)}: {sha[:10]}")
                    _git(root, "push", "-q", remote, branch, env=env)
                    return current
                except RuntimeError as exc:
                    if attempt == attempts:
                        raise
                    delay = 2 * attempt
                    print(f"Push failed (attempt {attempt}/{attempts}), rebasing & retrying in {delay}s: {exc}", file=sys.stderr)
                    time.sleep(delay)
                    if "fetch first" in str(exc) or "non-fast-forward" in str(exc):
                        current = _rebase_onto_remote()
                        if not current:
                            return []
            return current

        created_shas = _push_batches(created_shas)

    return created_shas


def main() -> None:
    parser = argparse.ArgumentParser(description="Chunked commit & sequential push for Forgejo.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--branch", default="main")
    parser.add_argument("--max-bytes", type=int, default=700_000)
    parser.add_argument("--prefix", default="chore(sync): update GigaLean index")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    chunked_commit_and_push(
        args.root.resolve(),
        remote=args.remote,
        branch=args.branch,
        max_bytes=args.max_bytes,
        commit_prefix=args.prefix,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
