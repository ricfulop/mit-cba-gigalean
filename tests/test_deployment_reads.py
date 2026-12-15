"""The API can reuse its baked catalog and sync Lean without checking out unrelated data."""

import sqlite3
import subprocess

import pytest

from gigalean.common import write_json
from gigalean.indexer import build_sqlite_fts
from gigalean.rlm_env import GigaLeanRLMEnv
from scripts.build_decl_index import _clone_repo_lean_files


def test_baked_catalog_only_opens_read_only(tmp_path, monkeypatch):
    root = tmp_path / "asset # folder"
    write_json(root / "index/manifest.json", {"shards": []})
    db = build_sqlite_fts(root)
    original = sqlite3.connect
    opens = []

    def connect(dsn, *args, **opts):
        assert opts.get("uri") and dsn in {
            db.as_uri() + "?mode=ro",
            db.as_uri() + "?mode=ro&immutable=1",
        }
        opens.append(dsn)
        return original(dsn, *args, **opts)

    monkeypatch.setattr(sqlite3, "connect", connect)
    env = GigaLeanRLMEnv(root)
    assert env._ensure_db() == db
    assert env.search("probe") == []
    assert env.papers("probe") == []
    assert len(opens) >= 1


@pytest.mark.parametrize("sparse", [True, False])
def test_sync_checkout_only_lean(tmp_path, monkeypatch, sparse):
    origin = tmp_path / "upstream"
    checkout = tmp_path / "work"
    checkout.mkdir()
    origin.mkdir()

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(origin), *args], text=True
        ).strip()

    git("init", "--quiet")
    for rel in (
        "Root.lean",
        "source/Nested.lean",
        "docs/file.json",
        "X.bin",
        "source/not.lean.md",
    ):
        p = origin / rel
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(b"fixture")
    git("add", ".")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=fixture@example.net",
        "commit",
        "-qm",
        "first",
    )
    pin = git("rev-parse", "HEAD")
    (origin / "Root.lean").write_text("different head")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=fixture@example.net",
        "commit",
        "-qam",
        "second",
    )
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "url." + origin.as_uri() + ".insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://github.com/fixture/corpus.git")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    paths, err = _clone_repo_lean_files(
        {"head_sha": pin, "formal_files": 2, "total_repo_files": 1000 if sparse else 5},
        "fixture/corpus",
        str(checkout),
    )
    assert err is None
    visible = {
        p.relative_to(checkout).as_posix()
        for p in checkout.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }
    assert visible == {"Root.lean", "source/Nested.lean"}
    assert set(paths) == {checkout / rel for rel in visible}
    assert all(p.read_bytes() == b"fixture" for p in paths)
