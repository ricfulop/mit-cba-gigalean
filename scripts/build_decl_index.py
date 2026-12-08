#!/usr/bin/env python3
"""Build GigaLean's syntax-level Lean 4 declaration & type-signature index (`index/decls/*.jsonl.gz`).

Shallow-clones selected flagship Lean 4 repositories in parallel, parses declarations using
`gigalean.loogle_engine.extract_lean_declarations()`, writes deterministic gzipped JSONL shards
under `index/decls/`, updates `index/decls_manifest.json`, and builds `.cache/gigalean_decls.db`.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.common import read_json, utcnow_iso, write_json
from gigalean.loogle_engine import build_decls_sqlite_fts, extract_lean_declarations, write_decl_shards

DEFAULT_FLAGSHIP_REPOS: list[str] = [
    "ricfulop/fuzzy-null-cone-gravity",
    "leanprover-community/mathlib4",
    "leanprover-community/batteries",
    "leanprover-community/physlib",
    "ImperialCollegeLondon/FLT",
    "AlexKontorovich/PrimeNumberTheoremAnd",
    "fpvandoorn/carleson",
    "teorth/equational_theories",
    "teorth/pfr",
    "leanprover-community/riemann-hypothesis",
    "google-deepmind/formal-conjectures",
    "TensorLean/TensorLean",
    "lean-dojo/TorchLean",
    "Verilean/sparkle",
    "Verified-zkEVM/clean",
    "Verified-zkEVM/ArkLib",
    "Timeroot/Lean-QuantumInfo",
    "QECLean/QECLean",
    "mit-zardini-lab/leanncd",
    "cedar-policy/cedar-spec",
    "leanprover/con-leche",
    "kim-em/exotic-s4",
    "mo271/FormalBook",
    "YaelDillies/cam-combi",
    "TauCetiProject/TauCetiRoadmap",
]


def _load_domain_map_for_repo(repo_root: Path, repo_meta: dict[str, Any]) -> dict[str, str]:
    """Read path -> domain map from existing repo index shards."""
    out: dict[str, str] = {}
    for rel in repo_meta.get("shard_files") or []:
        p = repo_root / rel
        if not p.is_file():
            continue
        try:
            with gzip.open(p, "rt", encoding="utf-8") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    out[row.get("p", "")] = row.get("d", "")
        except Exception:
            continue
    return out


def _index_one_repo(
    repo_root: Path,
    full_name: str,
    repo_meta: dict[str, Any],
    *,
    max_files: int = 0,
) -> dict[str, Any]:
    t0 = time.monotonic()
    branch = str(repo_meta.get("default_branch") or "main")
    default_dom = str(repo_meta.get("primary_domain") or repo_meta.get("default_domain") or "formalized-papers-general")
    dom_map = _load_domain_map_for_repo(repo_root, repo_meta)

    with tempfile.TemporaryDirectory(prefix="gigalean_decls_") as tmpdir:
        cmd = [
            "git",
            "clone",
            "--depth=1",
            "--single-branch",
            "--branch",
            branch,
            f"https://github.com/{full_name}.git",
            tmpdir,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if res.returncode != 0:
            # Retry without explicit --branch in case default branch moved
            res2 = subprocess.run(
                ["git", "clone", "--depth=1", "--single-branch", f"https://github.com/{full_name}.git", tmpdir],
                capture_output=True,
                text=True,
                timeout=240,
            )
            if res2.returncode != 0:
                return {"repo": full_name, "error": res2.stderr.strip()[:160], "decl_count": 0, "shard_files": [], "gz_bytes": 0}

        root_p = Path(tmpdir)
        lean_files = sorted(
            p for p in root_p.rglob("*.lean")
            if ".lake" not in p.parts and "lake-packages" not in p.parts and ".git" not in p.parts
        )
        if max_files > 0:
            lean_files = lean_files[:max_files]

        all_decls: list[dict[str, Any]] = []
        for fpath in lean_files:
            rel = fpath.relative_to(root_p).as_posix()
            try:
                src = fpath.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            dom = dom_map.get(rel, default_dom)
            all_decls.extend(
                extract_lean_declarations(
                    src,
                    repo=full_name,
                    rel_path=rel,
                    domain=dom,
                )
            )

    info = write_decl_shards(repo_root, full_name, all_decls)
    info["files_parsed"] = len(lean_files)
    info["head_sha"] = repo_meta.get("head_sha")
    info["elapsed_sec"] = round(time.monotonic() - t0, 2)
    return info


def main() -> None:
    parser = argparse.ArgumentParser(description="Build GigaLean Lean 4 declaration & type-signature index.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--repos", nargs="*", default=None, help="Specific owner/repo list (defaults to flagship set).")
    parser.add_argument("--max-workers", type=int, default=6)
    parser.add_argument("--max-files-per-repo", type=int, default=0)
    args = parser.parse_args()

    repo_root = args.root.resolve()
    repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    repo_map = {r["full_name"]: r for r in repos_doc.get("repositories", [])}

    targets = [r for r in (args.repos or DEFAULT_FLAGSHIP_REPOS) if r in repo_map]
    print(f"Indexing Lean 4 declarations across {len(targets)} flagship repositories...", flush=True)

    t0 = time.monotonic()
    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.max_workers) as ex:
        futs = {
            ex.submit(_index_one_repo, repo_root, fn, repo_map[fn], max_files=args.max_files_per_repo): fn
            for fn in targets
        }
        for fut in concurrent.futures.as_completed(futs):
            fn = futs[fut]
            try:
                res = fut.result()
            except Exception as exc:
                res = {"repo": fn, "error": str(exc), "decl_count": 0, "shard_files": [], "gz_bytes": 0}
            results.append(res)
            status = f"ERR: {res['error']}" if res.get("error") else f"{res['decl_count']:,} decls ({res.get('files_parsed', 0):,} files, {res['gz_bytes']/1e6:.2f} MB, {res.get('elapsed_sec', 0)}s)"
            print(f"  {fn:42s} -> {status}", flush=True)

    results.sort(key=lambda r: (-int(r.get("decl_count") or 0), r["repo"]))
    total_decls = sum(int(r.get("decl_count") or 0) for r in results)
    total_gz = sum(int(r.get("gz_bytes") or 0) for r in results)
    manifest = {
        "checked_at_utc": utcnow_iso(),
        "repo_count": sum(1 for r in results if int(r.get("decl_count") or 0) > 0),
        "decl_count": total_decls,
        "total_gz_bytes": total_gz,
        "duration_sec": round(time.monotonic() - t0, 2),
        "repositories": results,
    }
    write_json(repo_root / "index" / "decls_manifest.json", manifest)

    db_path = build_decls_sqlite_fts(repo_root, force=True)
    print(
        f"=== Declaration Index Complete: {total_decls:,} decls across {manifest['repo_count']} repos "
        f"({total_gz/1e6:.2f} MB gz) -> {db_path} ({manifest['duration_sec']}s) ==="
    )


if __name__ == "__main__":
    main()
