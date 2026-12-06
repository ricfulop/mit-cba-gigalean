"""Configure LAN-speed Forgejo pull mirrors for MIT CBA GigaLean via Forgejo REST API."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.common import utcnow_iso, write_json


def _api_call(
    host: str,
    token: str,
    method: str,
    endpoint: str,
    payload: dict[str, Any] | None = None,
    timeout: int = 30,
) -> tuple[int, Any]:
    url = f"https://{host}/api/v1/{endpoint.lstrip('/')}"
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = body[:300]
        return exc.code, parsed


def ensure_public_org(host: str, token: str, org_name: str) -> str:
    """Check if `org_name` exists on Forgejo or create it cleanly."""
    st, _ = _api_call(host, token, "GET", f"orgs/{org_name}", timeout=20)
    if st == 200:
        return "already_exists"
    st_post, body = _api_call(
        host,
        token,
        "POST",
        "orgs",
        {
            "username": org_name,
            "full_name": "MIT CBA GigaLean Mirrors",
            "description": "Pull mirrors of upstream Lean 4 repositories indexed by MIT CBA GigaLean.",
            "visibility": "public",
            "repo_admin_change_team_access": True,
        },
        timeout=30,
    )
    if st_post in (200, 201):
        return "created"
    if st_post in (401, 403):
        return f"forbidden_{st_post}: {body}"
    return f"error_{st_post}: {body}"


def mirror_one_repo(
    host: str,
    token: str,
    owner: str,
    repo: dict[str, Any],
    interval: str = "8h",
) -> dict[str, Any]:
    """Create or verify a single Forgejo pull mirror idempotently via POST /api/v1/repos/migrate."""
    src_name = repo["full_name"]
    mirror_name = src_name.replace("/", "__")
    mirror_full = f"{owner}/{mirror_name}"
    mirror_url = f"https://{host}/{mirror_full}"

    st, existing = _api_call(host, token, "GET", f"repos/{mirror_full}", timeout=20)
    if st == 200:
        return {
            "source_repo": src_name,
            "mirror_repo": mirror_full,
            "mirror_url": existing.get("html_url", mirror_url) if isinstance(existing, dict) else mirror_url,
            "upstream_size_kb": int(repo.get("upstream_size_kb", 0)),
            "status": "already_exists",
        }

    desc = (repo.get("description") or repo.get("notes") or f"Pull mirror of {src_name}").strip()
    if len(desc) > 240:
        desc = desc[:237] + "..."

    st_m, body = _api_call(
        host,
        token,
        "POST",
        "repos/migrate",
        {
            "clone_addr": f"https://github.com/{src_name}.git",
            "repo_owner": owner,
            "repo_name": mirror_name,
            "mirror": True,
            "mirror_interval": interval,
            "private": False,
            "service": "git",
            "description": desc,
        },
        timeout=600,
    )
    if st_m in (200, 201):
        return {
            "source_repo": src_name,
            "mirror_repo": mirror_full,
            "mirror_url": body.get("html_url", mirror_url) if isinstance(body, dict) else mirror_url,
            "upstream_size_kb": int(repo.get("upstream_size_kb", 0)),
            "status": "mirrored",
        }
    return {
        "source_repo": src_name,
        "mirror_repo": mirror_full,
        "mirror_url": mirror_url,
        "upstream_size_kb": int(repo.get("upstream_size_kb", 0)),
        "status": f"error_{st_m}: {str(body)[:180]}",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Create/verify Forgejo pull mirrors for GigaLean upstream repos.")
    parser.add_argument("--host", default="forge.cba.mit.edu", help="Forgejo hostname.")
    parser.add_argument("--owner", default="gigalean-mirrors", help="Target Forgejo user or org namespace.")
    parser.add_argument("--assistant", default="lean4", choices=["lean4", "all"], help="Mirror Lean 4 only or all repos.")
    parser.add_argument("--interval", default="8h", help="Forgejo automatic pull-mirror sync interval.")
    parser.add_argument("--workers", type=int, default=3, help="Concurrent migrate workers.")
    parser.add_argument("--create-org", action="store_true", help="Attempt to create public --owner org first.")
    parser.add_argument("--execute", action="store_true", help="Execute API migrations. Default is dry-run.")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "api" / "forgejo_mirrors.json")
    args = parser.parse_args()

    repos_path = REPO_ROOT / "api" / "repos.json"
    if not repos_path.exists():
        raise SystemExit("Run scripts/sync.py first to populate api/repos.json.")

    repos = json.loads(repos_path.read_text(encoding="utf-8")).get("repositories", [])
    selected = [r for r in repos if r["proof_assistant"] == "lean4"] if args.assistant == "lean4" else repos
    total_kb = sum(int(r.get("upstream_size_kb", 0)) for r in selected)
    print(f"Target host={args.host} owner={args.owner} repos={len(selected)} estimated_disk={total_kb / 1024 / 1024:.2f} GiB")

    if not args.execute:
        for r in selected[:12]:
            mirror_name = r["full_name"].replace("/", "__")
            print(f"DRY-RUN: POST https://{args.host}/api/v1/repos/migrate -> {args.owner}/{mirror_name} (from https://github.com/{r['full_name']}.git)")
        if len(selected) > 12:
            print(f"... ({len(selected) - 12} more repos)")
        return

    token = os.environ.get("FORGEJO_TOKEN", "").strip()
    if not token:
        raise SystemExit("FORGEJO_TOKEN environment variable is required with --execute.")

    if args.create_org:
        org_status = ensure_public_org(args.host, token, args.owner)
        print(f"ORG {args.owner}: {org_status}")
        if org_status.startswith(("forbidden_", "error_")):
            raise SystemExit(f"Cannot prepare target org {args.owner}: {org_status}")

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [
            ex.submit(mirror_one_repo, args.host, token, args.owner, r, args.interval)
            for r in selected
        ]
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            results.append(res)
            print(f"  {res['mirror_repo']}: {res['status']}")

    results.sort(key=lambda r: r["source_repo"])
    succeeded = sum(1 for r in results if r["status"] in ("mirrored", "already_exists"))
    failed = len(results) - succeeded
    manifest = {
        "host": args.host,
        "owner": args.owner,
        "assistant_scope": args.assistant,
        "mirror_interval": args.interval,
        "updated_at_utc": utcnow_iso(),
        "total": len(results),
        "succeeded": succeeded,
        "failed": failed,
        "estimated_upstream_kb": total_kb,
        "mirrors": results,
    }
    write_json(args.out, manifest)
    print(f"DONE: {succeeded}/{len(results)} mirrors ready ({failed} failed) -> {args.out}")


if __name__ == "__main__":
    main()
