"""Stable source identities. Tokens are locators, never authorization or evidence."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any, NamedTuple

_SHA = re.compile(r"[0-9a-f]{40}")
_REPO = re.compile(r"[\w.-]+/[\w.-]+", re.ASCII)


def is_commit(sha: str | None) -> bool:
    return bool(sha and _SHA.fullmatch(sha))


def valid_location(repo: str, path: str) -> bool:
    return (
        bool(_REPO.fullmatch(repo))
        and not re.search(r"[\x00-\x1f\\]", path)
        and all(p not in ("", ".", "..") for p in (repo + "/" + path).split("/"))
    )


def module_info(repo: str, path: str) -> dict[str, Any]:
    # Only claim a build root when it is known. Lake packages can set srcDir.
    core = repo == "leanprover/lean4" and bool(re.match(r"src/(Init|Lean|Std)(/|\.lean$)", path))
    module = (path[4:] if core else path).removesuffix(".lean").replace("/", ".")
    return {"module": module, "module_inferred": not core}


def _encode(fields: tuple) -> str:
    data = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class DeclKey(NamedTuple):
    repo: str
    sha: str
    path: str
    line: int
    name: str

    def encode(self) -> str | None:
        if not (
            is_commit(self.sha)
            and valid_location(self.repo, self.path)
            and self.path.endswith(".lean")
            and 0 < self.line < 2**63
            and self.name
        ):
            return None
        token = "gld1." + _encode(self)
        return token if len(token) <= 4096 else None

    @classmethod
    def decode(cls, token: str) -> DeclKey | None:
        if not isinstance(token, str) or not re.fullmatch(r"gld1\.[A-Za-z0-9_-]{1,4091}", token):
            return None
        try:
            fields = json.loads(base64.urlsafe_b64decode(token[5:] + "==="))
            if not isinstance(fields, list) or len(fields) != 5:
                return None
            key = cls(*fields)
            if type(key.line) is not int or not all(
                isinstance(v, str) for v in (key.repo, key.sha, key.path, key.name)
            ):
                return None
            return key if key.encode() == token else None
        except (ValueError, RecursionError):
            return None


def page_cursor(repo: str, path: str, sha: str, digest: str, line: int) -> str:
    binding = _encode((repo, path, sha, digest, line))
    return f"glp1.{line}.{digest}.{hashlib.sha256(binding.encode()).hexdigest()}"


def read_error(code: str) -> dict[str, Any]:
    result = {"ok": False, "error": code}
    if code == "stale_snapshot":
        result["retry"] = "Repeat gigalean_type_search and use the new decl_id."
    elif code == "invalid_cursor":
        result["retry"] = "Restart gigalean_read_decls without a cursor."
    return result


def read_status(result: dict[str, Any]) -> int:
    if result.get("ok") is not False:
        return 200
    return {
        "unknown_decl": 404,
        "stale_snapshot": 409,
        "source_unavailable": 502,
        "uncertain_header": 422,
    }.get(result["error"], 400)
