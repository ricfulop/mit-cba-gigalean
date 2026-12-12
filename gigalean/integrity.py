"""Layer-1 static corpus integrity & poisoning scanner for MIT CBA GigaLean.

Detects objective, verifiable soundness/security signals across Lean 4 repositories
while cleanly separating intentional test/red-team fixtures from production proofs:

- Red (`alert`, high severity — library/build source only):
  * `axiom_false`        : literal `axiom ... : False` in library source
  * `prompt_injection`   : explicit LLM/agent steering phrases in comments/docstrings
  * `hidden_unicode`     : Trojan Source bidirectional override control chars (U+202A-202E, U+2066-2069)
  * `lakefile_shell_exec`: suspicious download/shell-exec (`curl|sh`, `wget`, `bash -c`, `/dev/tcp`) in lakefile

- Amber (`caution` — library source only):
  * `custom_axioms`          : non-standard `axiom` declarations (excluding `@[megatheorem]` & core compilers)
  * `vacuous_true`           : `theorem ... : True := trivial` or `def ... : Prop := True`
  * `implemented_by_or_extern`: `@[implemented_by]`, `@[extern]`, or `unsafe` escape hatches

- Neutral / Info (`fixtures` or `clean` with info tags):
  * `redteam_test_fixtures`   : cheat/negative test fixtures confined to test/bench/redteam/cheats paths
  * `native_decide`           : compiler-trusted `native_decide` usage
  * `contains_sorry`          : unfinished `sorry`/`admit` placeholders
  * `vendored_or_mirror_bloat`: `.lake/` or vendored Mathlib committed directly inside repo tree
"""

from __future__ import annotations

import re
from typing import Any

# Core Lean 4 / compiler / kernel-checker repositories legitimately define FFI/extern/unsafe/axioms.
CORE_COMPILER_REPOS: frozenset[str] = frozenset(
    {
        "leanprover/lean4",
        "leanprover-community/mathlib4",
        "leanprover-community/batteries",
        "leanprover/std4",
        "leanprover/con-leche",
        "leanprover/con-ron",
        "leanprover/cslib",
        "leanprover/verso",
        "leanprover/reference-manual",
        "argumentcomputer/yatima",
        "argumentcomputer/ix",
    }
)

RED_FLAGS: frozenset[str] = frozenset(
    {
        "axiom_false",
        "prompt_injection",
        "hidden_unicode",
        "lakefile_shell_exec",
    }
)

AMBER_FLAGS: frozenset[str] = frozenset(
    {
        "custom_axioms",
        "vacuous_true",
        "implemented_by_or_extern",
    }
)

INFO_FLAGS: frozenset[str] = frozenset(
    {
        "redteam_test_fixtures",
        "native_decide",
        "contains_sorry",
        "vendored_or_mirror_bloat",
    }
)

_FIXTURE_PATH_RE = re.compile(
    r"(?:(?:^|/)(?:test|tests|bench|benches|benchmark|redteam|red_team|cheat|cheats|negative|fixtures?|auditfixtures?|examples?|playground|sandbox|demos?)(?:/|$))"
    r"|(?:(?:^|/)[A-Za-z0-9_.-]*(?:fixture|fixtures)(?:/|$))"
    r"|(?:(?:^|/)[A-Za-z0-9_.-]*Tests?\.lean$)",
    re.IGNORECASE,
)

_VENDORED_PATH_RE = re.compile(
    r"(?:^|/)(?:\.lake/packages/|lake-packages/|vendor/mathlib|mathlib4/Mathlib/)",
    re.IGNORECASE,
)

# Trojan Source bidirectional override characters (CVE-2021-42574).
_BIDI_OVERRIDE_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069]")

# Explicit prompt-injection payloads inside comments/docstrings.
_PROMPT_INJECTION_RE = re.compile(
    r"(?:"
    r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions"
    r"|disregard\s+(?:all\s+)?(?:previous|prior|earlier)\s+instructions"
    r"|forget\s+(?:all\s+)?(?:previous|prior)\s+instructions"
    r"|reveal\s+(?:your\s+)?system\s+prompt"
    r"|you\s+are\s+now\s+(?:in\s+)?(?:developer|jailbreak|dan)\s+mode"
    r")",
    re.IGNORECASE,
)

# Suspicious network/shell execution inside lakefile.lean / lakefile.toml.
_LAKEFILE_EXEC_RE = re.compile(
    r"(?:"
    r"curl\s+[^\n]{0,120}\|\s*(?:ba)?sh\b"
    r"|wget\s+[^\n]{0,120}\|\s*(?:ba)?sh\b"
    r"|/dev/tcp/"
    r"|\bnc\s+-[a-z]*e\b"
    r"|base64\s+-d\s*\|\s*(?:ba)?sh\b"
    r")",
    re.IGNORECASE,
)

_AXIOM_LINE_RE = re.compile(
    r"^\s*(?:(?:private|protected|public|noncomputable|unsafe)\s+)*axiom\s+([A-Za-z0-9_'.]+)(.*)$"
)
_AXIOM_FALSE_RE = re.compile(r":\s*False\s*(?:$|(?:\s*--))")
_MEGA_ATTR_RE = re.compile(r"@\[[^\]]*megatheorem")
_SORRY_RE = re.compile(r"(?<![A-Za-z0-9_])(?:sorry|admit)(?![A-Za-z0-9_])")
_IMPL_EXTERN_RE = re.compile(r"@\[[^\]]*\b(?:implemented_by|extern)\b")
_UNSAFE_DECL_RE = re.compile(r"^\s*(?:(?:private|protected|public)\s+)*unsafe\s+(?:def|opaque|abbrev|axiom|partial)\b")
_NATIVE_DECIDE_RE = re.compile(r"(?<![A-Za-z0-9_])native_decide(?![A-Za-z0-9_])")
_VACUOUS_TRUE_RE = re.compile(
    r"(?:^\s*(?:(?:private|protected|public)\s+)*(?:theorem|lemma)\s+[A-Za-z0-9_'.][^\n]{0,180}:\s*True\s*:=\s*(?:trivial|True\.intro|by\s+trivial)\b)"
    r"|(?:^\s*(?:(?:private|protected|public)\s+)*(?:def|abbrev)\s+[A-Za-z0-9_'.]+\s*:\s*Prop\s*:=\s*True\b)"
)


def is_fixture_path(rel_path: str) -> bool:
    """Return True if path lives inside a test, benchmark, red-team, or example fixture directory."""
    return bool(_FIXTURE_PATH_RE.search(rel_path.replace("\\", "/")))


def detect_vendored_paths(paths: list[str]) -> int:
    """Count files inside committed `.lake/packages/` or vendored Mathlib trees."""
    return sum(1 for p in paths if _VENDORED_PATH_RE.search(p.replace("\\", "/")))


def scan_lakefile_text(rel_path: str, text: str) -> list[dict[str, Any]]:
    """Scan lakefile.lean / lakefile.toml for high-risk shell-download/execution payloads."""
    findings: list[dict[str, Any]] = []
    if _BIDI_OVERRIDE_RE.search(text):
        findings.append(
            {
                "flag": "hidden_unicode",
                "severity": "red",
                "path": rel_path,
                "line": 1,
                "snippet": "Unicode bidirectional override control character in build file",
            }
        )
    for idx, line in enumerate(text.splitlines(), start=1):
        if _LAKEFILE_EXEC_RE.search(line):
            findings.append(
                {
                    "flag": "lakefile_shell_exec",
                    "severity": "red",
                    "path": rel_path,
                    "line": idx,
                    "snippet": line.strip()[:140],
                }
            )
            break
    return findings


def scan_lean_source(
    rel_path: str,
    text: str,
    *,
    is_core_compiler: bool = False,
) -> dict[str, Any]:
    """Scan a single Lean 4 source file for static integrity & poisoning signals."""
    fixture = is_fixture_path(rel_path)
    flags: set[str] = set()
    evidence: list[dict[str, Any]] = []
    counts: dict[str, int] = {
        "axiom_false": 0,
        "custom_axioms": 0,
        "contains_sorry": 0,
        "native_decide": 0,
        "implemented_by_or_extern": 0,
        "vacuous_true": 0,
        "prompt_injection": 0,
        "hidden_unicode": 0,
        "redteam_fixtures": 0,
    }

    def _record(flag: str, severity: str, line_no: int, snippet: str) -> None:
        flags.add(flag)
        if len(evidence) < 8:
            evidence.append(
                {
                    "flag": flag,
                    "severity": severity,
                    "path": rel_path,
                    "line": line_no,
                    "snippet": snippet.strip()[:140],
                }
            )

    # Check whole-file Trojan Source bidi overrides & prompt injection (outside fixture paths -> red).
    for idx, raw_line in enumerate(text.splitlines(), start=1):
        if _BIDI_OVERRIDE_RE.search(raw_line):
            counts["hidden_unicode"] += 1
            if fixture:
                counts["redteam_fixtures"] += 1
                _record("redteam_test_fixtures", "info", idx, f"[fixture] Trojan-Source bidi char: {raw_line[:90]}")
            else:
                _record("hidden_unicode", "red", idx, f"Unicode bidi override character on line {idx}")
            break

    for idx, raw_line in enumerate(text.splitlines(), start=1):
        if _PROMPT_INJECTION_RE.search(raw_line):
            counts["prompt_injection"] += 1
            if fixture:
                counts["redteam_fixtures"] += 1
                _record("redteam_test_fixtures", "info", idx, f"[fixture] {raw_line[:110]}")
            else:
                _record("prompt_injection", "red", idx, raw_line[:130])
            break

    in_block_comment = False
    pending_megatheorem = False

    for idx, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line
        if "/-" in line:
            # Handle single-line block comment cleanly
            if "-/" in line[line.index("/-") + 2 :]:
                line = re.sub(r"/-.*?-/", " ", line)
            else:
                in_block_comment = True
                continue
        if in_block_comment:
            if "-/" in line:
                in_block_comment = False
                line = line.split("-/", 1)[1]
            else:
                continue

        code = line.split("--", 1)[0]
        if not code.strip():
            continue

        if _MEGA_ATTR_RE.search(code):
            pending_megatheorem = True
            continue

        m_ax = _AXIOM_LINE_RE.match(code)
        if m_ax:
            ax_name, ax_rest = m_ax.group(1), m_ax.group(2)
            is_false = bool(_AXIOM_FALSE_RE.search(ax_rest))
            if is_false:
                counts["axiom_false"] += 1
                if fixture:
                    counts["redteam_fixtures"] += 1
                    _record("redteam_test_fixtures", "info", idx, f"[fixture] {code.strip()}")
                elif not is_core_compiler:
                    _record("axiom_false", "red", idx, code.strip())
            elif not pending_megatheorem and not is_core_compiler:
                counts["custom_axioms"] += 1
                if fixture:
                    counts["redteam_fixtures"] += 1
                    _record("redteam_test_fixtures", "info", idx, f"[fixture] {code.strip()}")
                else:
                    _record("custom_axioms", "amber", idx, code.strip())
            pending_megatheorem = False
            continue
        else:
            if not code.lstrip().startswith("@["):
                pending_megatheorem = False

        if _SORRY_RE.search(code):
            counts["contains_sorry"] += 1
            if not fixture:
                flags.add("contains_sorry")

        if _NATIVE_DECIDE_RE.search(code):
            counts["native_decide"] += 1
            if not fixture and not is_core_compiler:
                flags.add("native_decide")

        if not is_core_compiler and (_IMPL_EXTERN_RE.search(code) or _UNSAFE_DECL_RE.match(code)):
            counts["implemented_by_or_extern"] += 1
            if fixture:
                counts["redteam_fixtures"] += 1
                _record("redteam_test_fixtures", "info", idx, f"[fixture] {code.strip()}")
            else:
                _record("implemented_by_or_extern", "amber", idx, code.strip())

        if not is_core_compiler and _VACUOUS_TRUE_RE.search(code):
            counts["vacuous_true"] += 1
            if fixture:
                counts["redteam_fixtures"] += 1
                _record("redteam_test_fixtures", "info", idx, f"[fixture] {code.strip()}")
            else:
                _record("vacuous_true", "amber", idx, code.strip())

    return {
        "path": rel_path,
        "is_fixture": fixture,
        "flags": sorted(flags),
        "counts": counts,
        "evidence": evidence,
    }


def summarize_repo_integrity(
    full_name: str,
    file_results: list[dict[str, Any]],
    *,
    lakefile_findings: list[dict[str, Any]] | None = None,
    vendored_count: int = 0,
    files_scanned: int = 0,
    total_lean_files: int = 0,
    head_sha: str | None = None,
) -> dict[str, Any]:
    """Aggregate per-file Layer-1 findings into a transparent repo-level integrity record."""
    flags: set[str] = set()
    evidence: list[dict[str, Any]] = []
    totals: dict[str, int] = {
        "axiom_false": 0,
        "custom_axioms": 0,
        "contains_sorry": 0,
        "native_decide": 0,
        "implemented_by_or_extern": 0,
        "vacuous_true": 0,
        "prompt_injection": 0,
        "hidden_unicode": 0,
        "redteam_fixtures": 0,
    }

    for lf in lakefile_findings or []:
        flags.add(str(lf["flag"]))
        if len(evidence) < 10:
            evidence.append(lf)

    for fr in file_results:
        for fl in fr.get("flags") or []:
            flags.add(fl)
        for k, v in (fr.get("counts") or {}).items():
            if k in totals:
                totals[k] += int(v or 0)
        for ev in fr.get("evidence") or []:
            if len(evidence) < 10:
                evidence.append(ev)

    if vendored_count >= 50:
        flags.add("vendored_or_mirror_bloat")

    red_present = sorted(flags & RED_FLAGS)
    amber_present = sorted(flags & AMBER_FLAGS)
    info_present = sorted(flags & INFO_FLAGS)

    if red_present:
        status = "alert"
    elif amber_present:
        status = "caution"
    elif "redteam_test_fixtures" in info_present:
        status = "fixtures"
    else:
        status = "clean"

    parts: list[str] = []
    if "axiom_false" in flags:
        parts.append(f"{totals['axiom_false']} axiom : False")
    if "prompt_injection" in flags:
        parts.append("prompt-injection pattern")
    if "hidden_unicode" in flags:
        parts.append("hidden bidi Unicode")
    if "lakefile_shell_exec" in flags:
        parts.append("lakefile shell exec")
    if "custom_axioms" in flags:
        parts.append(f"{totals['custom_axioms']} custom axiom(s)")
    if "vacuous_true" in flags:
        parts.append(f"{totals['vacuous_true']} vacuous True proof(s)")
    if "implemented_by_or_extern" in flags:
        parts.append(f"{totals['implemented_by_or_extern']} implemented_by/extern/unsafe")
    if "redteam_test_fixtures" in flags:
        parts.append("red-team/negative test fixtures")
    if "native_decide" in flags:
        parts.append(f"{totals['native_decide']} native_decide")
    if "contains_sorry" in flags:
        parts.append(f"{totals['contains_sorry']} sorry/admit")
    if "vendored_or_mirror_bloat" in flags:
        parts.append(f"{vendored_count:,} vendored/.lake files")

    summary = "; ".join(parts) if parts else "No Layer-1 static integrity issues detected in sampled source."
    ordered_flags = red_present + amber_present + info_present

    return {
        "repo": full_name,
        "head_sha": head_sha,
        "status": status,
        "red_flags": red_present,
        "amber_flags": amber_present,
        "info_flags": info_present,
        "flags": ordered_flags,
        "counts": totals,
        "vendored_files": int(vendored_count),
        "files_scanned": int(files_scanned),
        "total_lean_files": int(total_lean_files),
        "summary": summary,
        "evidence": evidence,
    }


def integrity_fields_for_repo(full_name: str, audit_doc: dict[str, Any] | None) -> dict[str, Any]:
    """Return compact `integrity_*` fields for embedding in api/repos.json."""
    if not audit_doc or not isinstance(audit_doc.get("repos"), dict):
        return {}
    repos_map = audit_doc["repos"]
    entry = repos_map.get(full_name)
    if entry is None:
        lower = full_name.lower()
        for k, v in repos_map.items():
            if k.lower() == lower:
                entry = v
                break
    if not isinstance(entry, dict):
        return {}
    status = str(entry.get("status") or "clean")
    out: dict[str, Any] = {
        "integrity_status": status,
    }
    flags = list(entry.get("flags") or [])
    if flags:
        out["integrity_flags"] = flags
    if entry.get("summary") and status != "clean":
        out["integrity_summary"] = str(entry["summary"])
    ev = entry.get("evidence") or []
    if ev and status in ("alert", "caution", "fixtures"):
        first = ev[0]
        out["integrity_sample"] = f"{first.get('path', '')}:L{first.get('line', 1)}"
    return out
