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
_DECL = re.compile(
    r"^\s*(?:(?:public|private|protected|noncomputable|unsafe|partial|local|scoped)\s+)*"
    r"(?P<kind>theorem|lemma|def|abbrev|structure|class|inductive|axiom|instance|opaque|megatheorem)\s+"
    r"(?P<name>[\w'.]+)"
)
_OPEN = re.compile(r"^\s*(?:public\s+|noncomputable\s+)?(namespace|section)(?:\s+([\w'.]+))?\s*$")
_END = re.compile(r"^\s*end(?:\s+([\w'.]+))?\s*$")
_TOKENS = re.compile(
    r":=|(?<!\S)\|(?=\s)|[()\[\]{}⦃⦄⟨⟩]"
    r"|(?<![\w.'])(?:where|by|let|have|match|do|termination_by|decreasing_by)(?![\w.'])"
)
_CLOSE = dict(zip("([{⦃⟨", ")]}⦄⟩"))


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
            if _DECL.match(line) or _ATTR.match(line) or _END.match(line) or _OPEN.match(line):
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


def declarations(lines: list[str], start_line: int = 1) -> Iterator[dict[str, Any]]:
    """Stream source order, keeping namespace and pending attribute state across pages."""
    scopes: list[tuple[str, str]] = []
    attrs: list[str] = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        opening = _OPEN.match(line)
        if opening:
            scopes.append((opening[1], opening[2] or ""))
        closing = _END.match(line)
        if closing and scopes:
            scopes.pop()
        while match := _ATTR.match(line):
            attrs.extend(a.strip() for a in match[1].split(",") if a.strip())
            line = line[match.end() :]
        if not line:
            continue
        match = _DECL.match(line)
        if match and number >= start_line:
            kind, name = match["kind"], match["name"]
            prefix = ".".join(n for k, n in scopes if k == "namespace")
            qualified = f"{prefix}.{name}" if prefix and "." not in name else name
            header = _header(lines, number - 1, line, kind)
            yield {
                "line": number,
                "kind": kind,
                "name": name,
                "qualified_name": qualified,
                "attributes": attrs,
                "signature": header or "",
                "header_status": "complete" if header else "uncertain",
                **({} if header else {"error": "uncertain_header"}),
            }
        attrs = []
