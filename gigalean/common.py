"""Shared path, hashing, and deterministic JSON helpers for MIT CBA GigaLean."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def repo_slug(full_name: str) -> str:
    """Convert owner/repo into a safe filename stem."""
    return full_name.replace("/", "__")


def utcnow_iso() -> str:
    """Return current UTC timestamp formatted in ISO-8601 Z notation."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path: Path, default: Any = None) -> Any:
    """Read UTF-8 JSON file if present, else return default."""
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    """Write formatted UTF-8 JSON deterministically with trailing newline."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def sha256_file(path: Path) -> str:
    """Return hex SHA-256 digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def github_blob_url(full_name: str, head_sha: str, rel_path: str) -> str:
    """Build immutable GitHub blob URL pinned at a specific commit SHA."""
    return f"https://github.com/{full_name}/blob/{head_sha}/{rel_path}"


def github_tree_url(full_name: str, head_sha: str, rel_dir: str = "") -> str:
    """Build immutable GitHub tree URL pinned at a specific commit SHA."""
    suffix = f"/{rel_dir.strip('/')}" if rel_dir.strip("/") else ""
    return f"https://github.com/{full_name}/tree/{head_sha}{suffix}"


def raw_github_url(full_name: str, head_sha: str, rel_path: str) -> str:
    """Build raw content URL pinned at a specific commit SHA."""
    return f"https://raw.githubusercontent.com/{full_name}/{head_sha}/{rel_path}"
