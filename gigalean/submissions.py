"""Proof and repository submission validation, Lean 4 static audit, and formalization.yaml export."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_URL_RE = re.compile(
    r"^https?://(?P<host>[A-Za-z0-9.-]+)/(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_ARXIV_RE = re.compile(r"^(?:arXiv:)?(\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+/\d{7})$", re.IGNORECASE)
_DECL_RE = re.compile(
    r"^\s*(?:(?:private|protected|noncomputable|unsafe|partial)\s+)*"
    r"(theorem|lemma|def|abbrev|structure|class|inductive|axiom|instance|opaque)\s+"
    r"([A-Za-z0-9_'.]+)"
)
_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z0-9_.]+)")
_SORRY_RE = re.compile(r"(?<![A-Za-z0-9_])sorry(?![A-Za-z0-9_])")
_MEGA_RE = re.compile(r"@\[(?:megatheorem|megatheorem_corollary)\b")


def audit_lean_code(code: str) -> dict[str, Any]:
    """Static syntax & axiom audit for submitted Lean 4 source code."""
    lines = code.splitlines()
    declarations: list[dict[str, Any]] = []
    imports: list[str] = []
    axioms: list[str] = []
    sorry_lines: list[int] = []
    megatheorem_lines: list[int] = []
    in_block_comment = False

    for idx, raw in enumerate(lines, start=1):
        line = raw
        if "/-" in line:
            in_block_comment = True
        if "-/" in line:
            in_block_comment = False
            continue
        if in_block_comment:
            continue
        stripped = line.split("--", 1)[0]
        if not stripped.strip():
            continue

        if _MEGA_RE.search(stripped):
            megatheorem_lines.append(idx)

        imp = _IMPORT_RE.match(stripped)
        if imp:
            imports.append(imp.group(1))

        decl = _DECL_RE.match(stripped)
        if decl:
            kind, name = decl.group(1), decl.group(2)
            declarations.append({"kind": kind, "name": name, "line": idx, "signature": stripped.strip()[:220]})
            if kind == "axiom":
                axioms.append(name)

        if _SORRY_RE.search(stripped):
            sorry_lines.append(idx)

    return {
        "line_count": len(lines),
        "char_count": len(code),
        "sha256": hashlib.sha256(code.encode("utf-8")).hexdigest(),
        "imports": imports,
        "declarations": declarations,
        "declaration_count": len(declarations),
        "axioms": axioms,
        "sorry_lines": sorry_lines,
        "megatheorem_lines": megatheorem_lines,
        "axiom_free": len(axioms) == 0 and len(megatheorem_lines) == 0,
        "sorry_free": len(sorry_lines) == 0,
    }


def validate_submission(payload: dict[str, Any]) -> tuple[bool, list[str], dict[str, Any]]:
    """Validate a repository or standalone Lean proof submission payload."""
    errors: list[str] = []
    kind = str(payload.get("kind") or "proof_snippet").strip().lower()
    if kind not in {"proof_snippet", "repository"}:
        errors.append("kind must be 'proof_snippet' or 'repository'.")

    title = str(payload.get("title") or "").strip()
    author = str(payload.get("author") or "").strip()
    affiliation = str(payload.get("affiliation") or "").strip()
    domain = str(payload.get("domain") or "formalized-papers-general").strip()
    assistant = str(payload.get("proof_assistant") or "lean4").strip().lower()
    lean_toolchain = str(payload.get("lean_toolchain") or "leanprover/lean4:v4.16.0").strip()
    paper_id = str(payload.get("paper_id") or "").strip()
    notes = str(payload.get("notes") or "").strip()
    license_name = str(payload.get("license") or "MIT").strip()

    if len(title) < 3:
        errors.append("title must be at least 3 characters.")
    if len(author) < 2:
        errors.append("author must be provided.")
    if assistant not in {"lean4", "isabelle", "rocq", "metamath", "multi"}:
        errors.append("proof_assistant must be one of lean4, isabelle, rocq, metamath, multi.")
    if paper_id and not (_ARXIV_RE.match(paper_id) or ":" in paper_id):
        errors.append("paper_id should be an arXiv ID (e.g. arXiv:2601.00032) or prefixed identifier.")

    normalized: dict[str, Any] = {
        "kind": kind,
        "title": title,
        "author": author,
        "affiliation": affiliation,
        "domain": domain,
        "proof_assistant": assistant,
        "lean_toolchain": lean_toolchain,
        "paper_id": paper_id or None,
        "license": license_name,
        "notes": notes,
        "submitted_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    if kind == "repository":
        repo_url = str(payload.get("repo_url") or "").strip()
        commit_sha = str(payload.get("commit_sha") or "").strip()
        tier = str(payload.get("tier") or "formalized-papers").strip()
        m = _REPO_URL_RE.match(repo_url)
        if not m:
            errors.append("repo_url must be a valid https://github.com/<owner>/<repo> or Forgejo repository URL.")
        else:
            normalized["repo_url"] = repo_url.rstrip("/")
            normalized["host"] = m.group("host")
            normalized["full_name"] = f"{m.group('owner')}/{m.group('repo')}"
        if commit_sha and not _SHA_RE.match(commit_sha):
            errors.append("commit_sha must be a 7-40 character hexadecimal Git SHA.")
        normalized["commit_sha"] = commit_sha or None
        normalized["tier"] = tier
    else:
        lean_code = str(payload.get("lean_code") or "").strip()
        if len(lean_code) < 12:
            errors.append("lean_code must contain a Lean 4 theorem, lemma, or definition.")
        else:
            audit = audit_lean_code(lean_code)
            if audit["declaration_count"] == 0:
                errors.append("lean_code must include at least one Lean 4 declaration (theorem, lemma, def, structure, etc.).")
            normalized["lean_code"] = lean_code
            normalized["audit"] = audit

    fingerprint_src = json.dumps(
        {k: normalized.get(k) for k in ("kind", "title", "author", "full_name", "lean_code")},
        sort_keys=True,
    )
    sub_id = "sub-" + hashlib.sha256(fingerprint_src.encode("utf-8")).hexdigest()[:12]
    normalized["submission_id"] = sub_id
    normalized["status"] = "pending_review"
    return (len(errors) == 0, errors, normalized)


def render_formalization_yaml(record: dict[str, Any]) -> str:
    """Emit mathlib-initiative/formalization.yaml compatible metadata for a submission."""
    lines = [
        f"# Generated by MIT CBA GigaLean (https://gigalean.org)",
        f"submission_id: {record.get('submission_id', '')}",
        f"title: {json.dumps(record.get('title', ''))}",
        f"author: {json.dumps(record.get('author', ''))}",
        f"affiliation: {json.dumps(record.get('affiliation', ''))}",
        f"proof_assistant: {record.get('proof_assistant', 'lean4')}",
        f"lean_toolchain: {json.dumps(record.get('lean_toolchain', ''))}",
        f"domain: {record.get('domain', 'formalized-papers-general')}",
        f"license: {record.get('license', 'MIT')}",
    ]
    if record.get("paper_id"):
        lines.append(f"paper_id: {json.dumps(record['paper_id'])}")
    if record.get("repo_url"):
        lines.append(f"repository: {record['repo_url']}")
    if record.get("commit_sha"):
        lines.append(f"commit_sha: {record['commit_sha']}")
    audit = record.get("audit")
    if isinstance(audit, dict):
        lines.append("audit:")
        lines.append(f"  declaration_count: {audit.get('declaration_count', 0)}")
        lines.append(f"  sorry_free: {'true' if audit.get('sorry_free') else 'false'}")
        lines.append(f"  axiom_free: {'true' if audit.get('axiom_free') else 'false'}")
        lines.append(f"  sha256: {audit.get('sha256', '')}")
    return "\n".join(lines) + "\n"


def resolve_submissions_dir(repo_root: Path) -> Path:
    """Resolve persistent submissions pending directory (honors GIGALEAN_SUBMISSIONS_DIR)."""
    env_dir = os.environ.get("GIGALEAN_SUBMISSIONS_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    return Path(repo_root).resolve() / "submissions" / "pending"


def _display_saved_path(path: Path, repo_root: Path) -> str:
    try:
        return str(path.relative_to(Path(repo_root).resolve()))
    except ValueError:
        return str(path)


def save_submission(repo_root: Path, payload: dict[str, Any]) -> tuple[bool, list[str], dict[str, Any]]:
    """Validate and persist a submission into submissions/pending/ (or GIGALEAN_SUBMISSIONS_DIR)."""
    ok, errors, record = validate_submission(payload)
    if not ok:
        return False, errors, record

    out_dir = resolve_submissions_dir(repo_root)
    out_dir.mkdir(parents=True, exist_ok=True)
    sub_id = record["submission_id"]

    meta_path = out_dir / f"{sub_id}.json"
    meta_path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    yaml_path = out_dir / f"{sub_id}.formalization.yaml"
    yaml_path.write_text(render_formalization_yaml(record), encoding="utf-8")

    if record["kind"] == "proof_snippet" and record.get("lean_code"):
        lean_path = out_dir / f"{sub_id}.lean"
        lean_path.write_text(record["lean_code"].rstrip() + "\n", encoding="utf-8")
        record["saved_lean_file"] = _display_saved_path(lean_path, repo_root)

    record["saved_meta_file"] = _display_saved_path(meta_path, repo_root)
    record["saved_yaml_file"] = _display_saved_path(yaml_path, repo_root)
    return True, [], record


def list_submissions(repo_root: Path, limit: int = 50) -> list[dict[str, Any]]:
    """Return recent pending/accepted submissions."""
    env_dir = os.environ.get("GIGALEAN_SUBMISSIONS_DIR", "").strip()
    roots: list[Path] = []
    if env_dir:
        roots.append(Path(env_dir).resolve())
    repo_subs = Path(repo_root).resolve() / "submissions"
    if repo_subs not in roots:
        roots.append(repo_subs)
    seen_ids: set[str] = set()
    files: list[Path] = []
    for base in roots:
        if base.exists():
            files.extend(base.rglob("sub-*.json"))
    items: list[dict[str, Any]] = []
    for p in sorted(files, key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            sid = str(doc.get("submission_id") or p.stem)
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            items.append(doc)
        except Exception:
            continue
        if len(items) >= limit:
            break
    return items
