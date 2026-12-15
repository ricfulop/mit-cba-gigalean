"""Dry-run or apply source-checked name corrections to selected files at one pinned revision."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gigalean.decl_identity import DeclKey, is_commit, valid_location
from gigalean.lean_source import declarations, uncomment
from gigalean.loogle_engine import extract_lean_declarations
from gigalean.rlm_env import GigaLeanRLMEnv


def repair_names(env: GigaLeanRLMEnv, repo: str, sha: str, paths: list[str], *, apply: bool = False) -> list[dict]:
    """Match both parsers and the original row. Never change a pin, header, score or file count."""
    if not is_commit(sha) or not paths or any(not valid_location(repo, p) or not p.endswith(".lean") for p in paths):
        raise ValueError("Expected a pinned revision and relative Lean paths")
    uri = env.loogle.db_path.as_uri()
    corrections = []
    with sqlite3.connect(uri + "?mode=ro", uri=True) as conn:
        if conn.execute("SELECT head_sha FROM repo_state WHERE repo=?", (repo,)).fetchone() != (sha,):
            raise LookupError("stale_snapshot")
        for path in sorted(set(paths)):
            src = env.fetch_file(repo, path, revision=sha)
            if src["head_sha"] != sha:
                raise LookupError("stale_snapshot")
            parsed = {(d["line"], d["kind"]): d["qualified_name"] for d in declarations(list(uncomment(src["text"])))}
            fresh = {(d["l"], d["k"]): d["n"] for d in extract_lean_declarations(src["text"], repo=repo, rel_path=path)}
            phrase = 'path : "' + path.replace('"', '""') + '"'
            rows = conn.execute(
                "SELECT rowid, line, kind, name FROM decls_fts WHERE decls_fts MATCH ? AND repo=? AND path=?",
                (phrase, repo, path),
            )
            for rowid, line, kind, old in rows:
                new = fresh.get((line, kind))
                if new == old or not new or new != parsed.get((line, kind)):
                    continue
                short = old.removeprefix("_root_.").removesuffix(".")
                if new != short and not new.endswith("." + short):
                    continue
                key = DeclKey(repo, sha, path, line, old).encode()
                if key:
                    corrections.append(dict(rowid=rowid, path=path, line=line, kind=kind, old=old, new=new, old_id=key))

    if not apply or not corrections:
        return corrections
    with sqlite3.connect(uri + "?mode=rw", uri=True) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT head_sha FROM repo_state WHERE repo=?", (repo,)).fetchone() != (sha,):
            raise LookupError("stale_snapshot")
        conn.execute("CREATE TABLE IF NOT EXISTS decl_name_alias (old_id TEXT PRIMARY KEY, name TEXT NOT NULL)")
        has_idx = bool(
            conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='decls_index'").fetchone()
        )
        for c in corrections:
            updated = conn.execute(
                "UPDATE decls_fts SET name=? WHERE rowid=? AND repo=? AND path=? AND line=? AND kind=? AND name=?",
                (c["new"], c["rowid"], repo, c["path"], c["line"], c["kind"], c["old"]),
            )
            if updated.rowcount != 1:
                raise LookupError("stale_snapshot")
            if has_idx:
                short_new = c["new"].rsplit(".", 1)[-1]
                conn.execute(
                    "UPDATE decls_index SET qualified_name=?, short_name=? WHERE decl_rowid=?",
                    (c["new"], short_new, c["rowid"]),
                )
            conn.execute("INSERT OR REPLACE INTO decl_name_alias VALUES (?, ?)", (c["old_id"], c["new"]))
    return corrections


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--db-path", type=Path, required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--apply", action="store_true", help="Commit all corrections in one transaction")
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args()
    env = GigaLeanRLMEnv(args.root, decls_db_path=args.db_path)
    rows = repair_names(env, args.repo, args.sha, args.paths, apply=args.apply)
    print(json.dumps(dict(repo=args.repo, head_sha=args.sha, applied=args.apply, changes=rows), ensure_ascii=False))


if __name__ == "__main__":
    main()
