"""Conservative Lean source reads. These are syntax scans, never elaboration."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

_COMMENT = re.compile(r'/-|-/|--|"(?:[^"\\]|\\.)*"|«[^»]*»|"')
_BLOCK = re.compile(r"/-|-/")
_LITERAL = re.compile(r'"(?:[^"\\]|\\.)*"|«[^»]*»')
_IMPORT = re.compile(
    r"^\s*(?P<public>public\s+)?(?:meta\s+)?import\s+(?P<all>all\s+)?"
    r"(?P<module>(?:[\w']+|«[^»]+»)(?:\.(?:[\w']+|«[^»]+»))*)\s*$"
)
_ATTR = re.compile(r"^\s*@\[([^\]]+)\]\s*")
DECL_START = re.compile(
    r"^\s*(?P<mods>(?:(?:public|private|protected|noncomputable|unsafe|partial|local|scoped)\s+)*)"
    r"(?P<kind>theorem|lemma|def|abbrev|structure|class|inductive|axiom|instance|opaque|megatheorem)\s+"
    r"(?P<name>[\w']+(?:\.[\w']+)*)"
)
SCOPE_COMMAND = re.compile(
    r"^\s*(?:@\[[^\]]+\]\s*)*(?:public\s+)?(?:noncomputable\s+)?"
    r"(namespace|section|end)(?:\s+([\w'.]+))?\s*(?:--.*)?$"
)
_TOKENS = re.compile(
    r":=|(?<!\S)\|(?=\s)|[()\[\]{}⦃⦄⟨⟩]"
    r"|(?<![\w.'])(?:where|by|let|have|match|do|termination_by|decreasing_by)(?![\w.'])"
)
_CLOSE = dict(zip("([{⦃⟨", ")]}⦄⟩"))


class LeanScopes:
    """Each section needs its own end, even when it contributes no name."""

    def __init__(self) -> None:
        self._stack: list[str] = []

    def update(self, line: str) -> bool:
        command = SCOPE_COMMAND.match(line)
        if not command:
            return False
        if command[1] == "end":
            if self._stack:
                self._stack.pop()
        else:
            self._stack.append((command[2] or "") if command[1] == "namespace" else "")
        return True

    def qualify(self, name: str) -> str:
        if name.startswith("_root_."):
            return name.removeprefix("_root_.")
        return ".".join(filter(None, [*self._stack, name]))


def uncomment(source: str) -> Iterator[str]:
    """Preserve line and column positions across comments, including nested /- ... -/."""
    depth = 0
    in_string = False
    for raw in source.splitlines():
        pos = 0
        parts = []
        while pos < len(raw):
            if in_string:
                end = re.search(r'^(?:[^"\\]|\\.)*"', raw[pos:])
                size = end.end() if end else len(raw) - pos
                parts.append(" " * size)
                in_string = not end
                pos += size
                continue
            m = (_BLOCK if depth else _COMMENT).search(raw, pos)
            if not m:
                if not depth:
                    parts.append(raw[pos:])
                break
            tok = m.group()
            parts.append(" " * (m.start() - pos) if depth else raw[pos : m.start()])
            if tok == "--":
                break
            if tok == "/-":
                depth += 1
                parts.append("  ")
            elif tok == "-/" and depth:
                depth -= 1
                parts.append("  ")
            else:
                in_string = tok == '"'
                parts.append(tok)
            pos = m.end()
        yield "".join(parts).rstrip()


def import_statements(lines: list[str]) -> Iterator[dict[str, Any]]:
    pending = ""
    start = 0
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line in ("module", "prelude"):
            continue
        if not pending:
            start = number
        statement = pending + line
        if re.fullmatch(r"(?:public\s+)?(?:meta\s+)?import(?:\s+all)?|public(?:\s+meta)?|meta", statement):
            pending = statement + " "
            continue
        pending = ""
        m = _IMPORT.match(statement)
        if not m or m["module"] == "all":
            break
        yield {"line": str(start), "module": m["module"], "public": bool(m["public"]), "all": bool(m["all"])}


def _header(lines: list[str], start: int, first: str, kind: str) -> str | None:
    """Return an entire header or abstain. Never use the clipped FTS type as a fallback."""
    parts: list[str] = []
    stack: list[str] = []
    for i in range(start, len(lines)):
        line = first if i == start else lines[i]
        if i > start and not stack and line.strip():
            if DECL_START.match(line) or _ATTR.match(line) or SCOPE_COMMAND.match(line):
                break
            if kind in ("axiom", "opaque") and not line[0].isspace() and not line.startswith(":"):
                break
        code = _LITERAL.sub(lambda m: " " * len(m.group()), line)
        if '"' in code:  # unterminated or multi-line literal
            return None
        for m in _TOKENS.finditer(code):
            tok = m.group()
            if tok in _CLOSE:
                stack.append(_CLOSE[tok])
            elif tok in _CLOSE.values():
                if not stack or stack.pop() != tok:
                    return None
            elif tok == "by" or (
                not stack and tok in ("let", "have", "match", "do", "termination_by", "decreasing_by")
            ):
                return None  # embedded proof or ambiguous assignment
            elif not stack and tok in (":=", "where", "|"):
                if tok == "|" and "=>" not in code[m.end() :]:
                    return None
                return "\n".join([*parts, line[: m.start()].rstrip()]).strip()
        parts.append(line)
    if not stack and kind in ("axiom", "opaque") and ":" in " ".join(parts):
        return "\n".join(parts).strip()
    return None


def declarations(
    lines: list[str], start_line: int = 1, *, indexed_name: str | None = None
) -> Iterator[dict[str, Any]]:
    """Stream source order, keeping namespace and pending attribute state across pages."""
    scopes = LeanScopes()
    attrs: list[str] = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        if scopes.update(line):
            attrs = []
            continue
        while match := _ATTR.match(line):
            attrs.extend(a.strip() for a in match[1].split(",") if a.strip())
            line = line[match.end() :]
        if not line:
            continue
        match = DECL_START.match(line)
        if match and number >= start_line:
            kind, name = match["kind"], match["name"]
            mods = match.group("mods") or ""
            is_private = bool(re.search(r"\bprivate\b", mods))
            qualified = scopes.qualify(name)
            if indexed_name is not None:
                # Old rows treated dotted names as absolute and kept the dot of .{u}.
                legacy = name + ("." if line.startswith(".{", match.end()) else "")
                if "." in legacy and indexed_name == legacy:
                    qualified = legacy
            header = _header(lines, number - 1, line, kind)
            yield {
                "line": number,
                "kind": kind,
                "name": name,
                "qualified_name": qualified,
                "is_private": is_private,
                "attributes": attrs,
                "signature": header or "",
                "header_status": "complete" if header else "uncertain",
                **({} if header else {"error": "uncertain_header"}),
            }
        attrs = []
