"""Deterministic Lean 4 -> English mathematical statement reader (EST & STE registers).

Adapted from the Apache-2.0 source-reading Lean-to-English translator in Robin Miller's
FVLT project (https://github.com/hypatiaa/FVLT, https://hypatiaa.github.io/FVLT/viewers_latest/lean_to_english.html)
and extended for GigaLean declarations (theorem, lemma, def, abbrev, example, axiom, megatheorem)
and SHA-pinned file translation via MCP and REST APIs.

Design principles:
- 100% deterministic, zero-LLM, no hallucination.
- Preserves variables, binders, assumptions, and conclusions in Lean order.
- Retains unexpanded Lean predicates, macros, and custom notation verbatim in ‹source notation›.
- Supports EST (English for Science and Technology, flowing prose) and STE (separate sentences).
"""

from __future__ import annotations

import re
from typing import Any

MAX_INPUT_CHARS = 50_000

_OPEN_DELIMS = "([{⟨⦃"
_CLOSE_DELIMS = ")]}⟩⦄"

_TYPE_WORDS: dict[str, str] = {
    "Nat": "natural numbers",
    "ℕ": "natural numbers",
    "Int": "integers",
    "ℤ": "integers",
    "Rat": "rational numbers",
    "ℚ": "rational numbers",
    "Real": "real numbers",
    "ℝ": "real numbers",
    "Complex": "complex numbers",
    "ℂ": "complex numbers",
    "Prop": "propositions",
    "Bool": "Boolean values",
    "String": "strings",
    "Unit": "the unit type",
    "Cslib.LTS": "labelled transition systems",
    "LTS": "labelled transition systems",
    "Cslib.Automata.DA.FinAcc": "deterministic finite-acceptance automata",
    "DA.FinAcc": "deterministic finite-acceptance automata",
    "Cslib.CCS.Process": "CCS processes",
    "CCS.Process": "CCS processes",
    "Cslib.CCS.Act": "CCS actions",
    "CCS.Act": "CCS actions",
    "Cslib.TimeM": "time-instrumented computations",
    "TimeM": "time-instrumented computations",
}

_ATOM_WORDS: dict[str, str] = {
    "Complex.I": "the imaginary unit i",
    "Real.pi": "pi (π)",
    "Complex.pi": "‹Complex.pi›",
    "CCS.Act.τ": "the internal (silent) CCS action τ",
    "Act.τ": "the internal (silent) CCS action τ",
}

_FUNC_WORDS: dict[str, str] = {
    "Complex.exp": "the complex exponential",
    "Real.exp": "the real exponential",
    "Real.sin": "the sine",
    "Real.cos": "the cosine",
    "Real.tan": "the tangent",
    "Real.log": "the real logarithm",
    "Real.sqrt": "the real square root",
    "Complex.conj": "complex conjugation",
    "Complex.abs": "complex absolute value",
    "Cslib.TimeM.ret": "the return value",
    "TimeM.ret": "the return value",
    "Cslib.TimeM.time": "the step-count time cost",
    "TimeM.time": "the step-count time cost",
    "Cslib.TimeM.pure": "the zero-cost pure computation",
    "TimeM.pure": "the zero-cost pure computation",
    "Cslib.Automata.DA.run": "the deterministic automaton run",
    "DA.run": "the deterministic automaton run",
}

_REL_OPS = ("≤", "≥", "≠", "∈", "∉", "⊆", "⊂", "∣", "<=", ">=", "!=", "=", "<", ">")
_REL_WORDS: dict[str, str] = {
    "=": "equals",
    "≠": "does not equal",
    "!=": "does not equal",
    "<": "is less than",
    ">": "is greater than",
    "≤": "is less than or equal to",
    "<=": "is less than or equal to",
    "≥": "is greater than or equal to",
    ">=": "is greater than or equal to",
    "∈": "belongs to",
    "∉": "does not belong to",
    "⊆": "is a subset of",
    "⊂": "is a proper subset of",
    "∣": "divides",
}

_DECL_HEADER_RE = re.compile(
    r"^(?:@\[[^\]]*\]\s*)*"
    r"(?:(?:private|protected|public|noncomputable|unsafe|partial)\s+)*"
    r"(theorem|lemma|example|def|abbrev|axiom|megatheorem)\b\s*",
    re.UNICODE,
)
_IDENT_RE = re.compile(r"^[A-Za-z_\u00C0-\u024F\u0370-\u03FF][A-Za-z0-9_'₀-₉\u00C0-\u024F\u0370-\u03FF]*$", re.UNICODE)
_NUMBER_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")
_BINDER_NAMES_RE = re.compile(r"^[A-Za-z0-9_'₀-₉.\s\u00C0-\u024F\u0370-\u03FF]+$", re.UNICODE)
_QUANT_START_RE = re.compile(r"^(∀|∃!?)(?=\s|[({⦃A-Za-z_\u00C0-\u024F\u0370-\u03FF])", re.UNICODE)
_COMPLEX_KW_RE = re.compile(r"(?:^|\s)(?:let|if|match|fun|by|do|show|have|calc)(?:\s|$)", re.UNICODE)
_DEF_COMPLEX_RE = re.compile(r"[;|=<>≤≥↔→∀∃∧∨]|\b(?:let|if|match|fun|by|do|show|have|calc)\b", re.UNICODE)
_PRIME_RE = re.compile(r"^Nat\.Prime\s+([A-Za-z0-9_'₀-₉\u00C0-\u024F\u0370-\u03FF]+)$", re.UNICODE)
_SORRY_RE = re.compile(r"\b(?:sorry|admit)\b", re.UNICODE)


class _ParseError(ValueError):
    pass


def _clean_comments(s: str) -> str:
    out: list[str] = []
    depth = 0
    quote = False
    i = 0
    n = len(s)
    while i < n:
        a = s[i]
        b = s[i + 1] if i + 1 < n else ""
        if depth:
            if a == "/" and b == "-":
                depth += 1
                i += 2
                continue
            if a == "-" and b == "/":
                depth -= 1
                i += 2
                if depth == 0:
                    out.append(" ")
                continue
            if a == "\n":
                out.append("\n")
            i += 1
            continue
        if quote:
            out.append(a)
            if a == "\\" and i + 1 < n:
                out.append(s[i + 1])
                i += 2
                continue
            if a == '"':
                quote = False
            i += 1
            continue
        if a == '"':
            quote = True
            out.append(a)
            i += 1
            continue
        if a == "/" and b == "-":
            depth = 1
            i += 2
            continue
        if a == "-" and b == "-":
            while i + 1 < n and s[i + 1] != "\n":
                i += 1
            out.append(" ")
            i += 1
            continue
        out.append(a)
        i += 1
    if depth or quote:
        raise _ParseError("Unclosed comment or string.")
    return "".join(out).strip()


def _scan(s: str, visit) -> Any:
    stack: list[str] = []
    quote = False
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                quote = False
            i += 1
            continue
        if c == '"':
            quote = True
            i += 1
            continue
        if c in _OPEN_DELIMS:
            stack.append(c)
            i += 1
            continue
        if c in _CLOSE_DELIMS:
            if not stack or _OPEN_DELIMS.index(stack[-1]) != _CLOSE_DELIMS.index(c):
                lo = max(0, i - 12)
                raise _ParseError(f"Unbalanced delimiters near {s[lo : i + 12]}")
            stack.pop()
            i += 1
            continue
        if not stack:
            v = visit(i)
            if v is not None:
                return v
        i += 1
    if stack or quote:
        raise _ParseError("Unclosed delimiters in statement.")
    return None


def _top(s: str, ops: tuple[str, ...] | list[str]) -> tuple[int, str] | None:
    def _visit(idx: int):
        for op in ops:
            if s.startswith(op, idx):
                return (idx, op)
        return None

    return _scan(s, _visit)


def _bracket_end(s: str) -> int:
    stack: list[str] = []
    quote = False
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                quote = False
            i += 1
            continue
        if c == '"':
            quote = True
            i += 1
            continue
        if c in _OPEN_DELIMS:
            stack.append(c)
        elif c in _CLOSE_DELIMS:
            if not stack or _OPEN_DELIMS.index(stack[-1]) != _CLOSE_DELIMS.index(c):
                raise _ParseError("Mismatched binder delimiters.")
            stack.pop()
            if not stack:
                return i
        i += 1
    raise _ParseError("Unclosed binder or expression.")


def _strip_parens(s: str) -> str:
    s = s.strip()
    while s.startswith("(") and _bracket_end(s) == len(s) - 1:
        s = s[1:-1].strip()
    return s


def _exact(s: str) -> str:
    return "‹" + re.sub(r"\s+", " ", s.strip()) + "›"


def _split_app_tokens(s: str) -> list[str]:
    """Split a Lean application expression into top-level whitespace-delimited tokens."""
    tokens: list[str] = []
    buf: list[str] = []
    stack: list[str] = []
    quote = False
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if quote:
            buf.append(c)
            if c == "\\" and i + 1 < n:
                buf.append(s[i + 1])
                i += 2
                continue
            if c == '"':
                quote = False
            i += 1
            continue
        if c == '"':
            quote = True
            buf.append(c)
            i += 1
            continue
        if c in _OPEN_DELIMS:
            stack.append(c)
            buf.append(c)
            i += 1
            continue
        if c in _CLOSE_DELIMS:
            if stack:
                stack.pop()
            buf.append(c)
            i += 1
            continue
        if not stack and c.isspace():
            if buf:
                tokens.append("".join(buf))
                buf = []
            i += 1
            continue
        buf.append(c)
        i += 1
    if buf:
        tokens.append("".join(buf))
    return tokens


_CSLIB_BISIM_INFIX_RE = re.compile(r"^(.+?)\s+(~|≈)\[([^\]]+)\]\s+(.+)$", re.UNICODE)


def _cslib_predicate_reading(s: str) -> str | None:
    """Deterministically render canonical CSLib operational-semantics and automata predicates."""
    m_bisim = _CSLIB_BISIM_INFIX_RE.fullmatch(s)
    if m_bisim:
        lhs, op, lts_spec, rhs = (g.strip() for g in m_bisim.groups())
        if lhs and rhs and lts_spec:
            rel_word = "is bisimilar to" if op == "~" else "is weakly bisimilar to"
            return f"{_exact(lhs)} {rel_word} {_exact(rhs)} under LTS {_exact(lts_spec)}"

    toks = _split_app_tokens(s)
    if len(toks) < 2:
        return None
    head, args = toks[0], toks[1:]

    if head in ("Cslib.LTS.IsBisimulation", "LTS.IsBisimulation", "IsBisimulation") and len(args) == 3:
        return f"relation {_exact(args[2])} is a bisimulation between LTS {_exact(args[0])} and LTS {_exact(args[1])}"
    if head in ("Cslib.LTS.IsWeakBisimulation", "LTS.IsWeakBisimulation", "IsWeakBisimulation") and len(args) == 3:
        return f"relation {_exact(args[2])} is a weak bisimulation between LTS {_exact(args[0])} and LTS {_exact(args[1])}"
    if head in ("Cslib.LTS.Bisimilarity", "LTS.Bisimilarity", "Bisimilarity") and len(args) == 4:
        return f"state {_exact(args[2])} is bisimilar to state {_exact(args[3])} across LTS {_exact(args[0])} and LTS {_exact(args[1])}"
    if head in ("Cslib.LTS.WeakBisimilarity", "LTS.WeakBisimilarity", "WeakBisimilarity") and len(args) == 4:
        return f"state {_exact(args[2])} is weakly bisimilar to state {_exact(args[3])} across LTS {_exact(args[0])} and LTS {_exact(args[1])}"
    if head in ("Cslib.LTS.TraceEq", "LTS.TraceEq", "TraceEq") and len(args) == 4:
        return f"state {_exact(args[2])} is trace-equivalent to state {_exact(args[3])} across LTS {_exact(args[0])} and LTS {_exact(args[1])}"
    def _is_value_receiver(expr_head: str, suffix: str) -> bool:
        recv = expr_head[: -len(suffix)]
        if not recv:
            return False
        leaf = recv.rsplit(".", 1)[-1]
        return bool(leaf) and leaf[0].islower()

    if head in ("Cslib.LTS.IsTerminal", "LTS.IsTerminal", "IsTerminal") and len(args) == 2:
        return f"state {_exact(args[1])} is terminal (has no outgoing transitions) in LTS {_exact(args[0])}"
    if head.endswith(".IsTerminal") and len(args) == 1 and _is_value_receiver(head, ".IsTerminal"):
        lts = head[: -len(".IsTerminal")]
        return f"state {_exact(args[0])} is terminal (has no outgoing transitions) in LTS {_exact(lts)}"
    if head in ("Cslib.LTS.MTr", "LTS.MTr", "MTr") and len(args) == 4:
        return f"state {_exact(args[1])} transitions along trace {_exact(args[2])} to state {_exact(args[3])} in LTS {_exact(args[0])}"
    if head.endswith(".MTr") and len(args) == 3 and _is_value_receiver(head, ".MTr"):
        lts = head[: -len(".MTr")]
        return f"state {_exact(args[0])} transitions along trace {_exact(args[1])} to state {_exact(args[2])} in LTS {_exact(lts)}"
    if head in ("Cslib.LTS.Tr", "LTS.Tr") and len(args) == 4:
        return f"state {_exact(args[1])} transitions via {_exact(args[2])} to state {_exact(args[3])} in LTS {_exact(args[0])}"
    if head in ("Cslib.CCS.Tr", "CCS.Tr") and len(args) == 3:
        return f"CCS process {_exact(args[0])} transitions via {_exact(args[1])} to {_exact(args[2])}"
    if head.endswith(".Tr") and len(args) == 3 and _is_value_receiver(head, ".Tr"):
        lts = head[: -len(".Tr")]
        return f"state {_exact(args[0])} transitions via {_exact(args[1])} to state {_exact(args[2])} in LTS {_exact(lts)}"
    if head in ("Cslib.CCS.Terminated", "CCS.Terminated") and len(args) == 1:
        return f"CCS process {_exact(args[0])} is terminated"
    if head in (
        "Cslib.Automata.Acceptor.Accepts",
        "Cslib.Automata.DA.FinAcc.Accepts",
        "Acceptor.Accepts",
        "DA.FinAcc.Accepts",
    ) and len(args) == 2:
        return f"automaton {_exact(args[0])} accepts input {_exact(args[1])}"
    if head.endswith(".Accepts") and len(args) == 1 and _is_value_receiver(head, ".Accepts"):
        aut = head[: -len(".Accepts")]
        return f"automaton {_exact(aut)} accepts input {_exact(args[0])}"
    return None


def _type_words(t: str) -> str:
    if t in _TYPE_WORDS:
        return _TYPE_WORDS[t]
    toks = _split_app_tokens(t.strip())
    if len(toks) == 3 and toks[0] in ("Cslib.LTS", "LTS"):
        return f"labelled transition systems over {_exact(toks[1])} with labels {_exact(toks[2])}"
    if len(toks) == 3 and toks[0] in ("Cslib.Automata.DA.FinAcc", "DA.FinAcc"):
        return f"deterministic finite-acceptance automata over states {_exact(toks[1])} and alphabet {_exact(toks[2])}"
    if len(toks) == 2 and toks[0] in ("Cslib.TimeM", "TimeM"):
        return f"time-instrumented computations returning {_exact(toks[1])}"
    if len(toks) == 3 and toks[0] in ("Cslib.CCS.Process", "CCS.Process"):
        return f"CCS processes over channel names {_exact(toks[1])} and constants {_exact(toks[2])}"
    if len(toks) == 2 and toks[0] in ("Cslib.CCS.Act", "CCS.Act"):
        return f"CCS actions over channel names {_exact(toks[1])}"
    return f"the Lean type {_exact(t)}"


def _split_binder(raw: str, delim: str) -> dict[str, Any]:
    c = _top(raw, [":"])
    if c is not None and c[0] + 1 < len(raw) and raw[c[0] + 1] == "=":
        raise _ParseError("Default-value binders are not supported.")
    if c is None:
        if delim == "[":
            return {"names": [], "type": raw.strip(), "kind": "instance"}
        return {"names": raw.strip().split(), "type": None, "kind": "inferred"}
    ns = raw[: c[0]].strip()
    ty = raw[c[0] + 1 :].strip()
    if not ty or not ns:
        raise _ParseError("Incomplete binder.")
    if not _BINDER_NAMES_RE.fullmatch(ns):
        raise _ParseError(f"Unsupported binder pattern: {ns}")
    kind = "instance" if delim == "[" else ("implicit" if delim in ("{", "⦃") else "explicit")
    return {"names": ns.split(), "type": ty, "kind": kind}


def _quant_binders(s: str) -> list[dict[str, Any]]:
    s = s.strip()
    out: list[dict[str, Any]] = []
    while s and s[0] in "([{⦃":
        end = _bracket_end(s)
        out.append(_split_binder(s[1:end], s[0]))
        s = s[end + 1 :].strip()
    if s:
        out.append(_split_binder(s, "("))
    if not out:
        raise _ParseError("Missing quantified variable.")
    return out


def translate_lean(
    source: str,
    *,
    register: str = "est",
    mode: str = "declaration",
) -> dict[str, Any]:
    """Deterministically translate a Lean 4 declaration or proposition into English.

    Args:
        source: Lean 4 declaration (`theorem`, `lemma`, `def`, `abbrev`, `example`, `axiom`, `megatheorem`)
            or standalone proposition.
        register: ``"est"`` (scientific English prose) or ``"ste"`` (one sentence per line).
        mode: ``"declaration"`` (auto-parse declaration header) or ``"proposition"``.

    Returns:
        Structured dict with ``ok``, ``english``, ``formal``, ``name``, ``kind``, ``binders``,
        ``notes``, ``register``, ``mode``, and ``attribution``.
    """
    reg = "ste" if str(register or "").lower() == "ste" else "est"
    md = "proposition" if str(mode or "").lower() == "proposition" else "declaration"
    notes: list[str] = []

    def _add_note(msg: str) -> None:
        if msg not in notes:
            notes.append(msg)

    def _term_reading(src: str, depth: int = 0) -> str:
        if depth > 45:
            raise _ParseError("Definition expression nested too deeply.")
        s = _strip_parens(src)
        if not s:
            raise _ParseError("Missing definition expression.")
        if s in _ATOM_WORDS:
            return _ATOM_WORDS[s]
        if _IDENT_RE.fullmatch(s) or _NUMBER_RE.fullmatch(s):
            return s
        colon = _top(s, [":"])
        if colon is not None and (colon[0] + 1 >= len(s) or s[colon[0] + 1] != "="):
            left = s[: colon[0]].strip()
            ty = s[colon[0] + 1 :].strip()
            if not left or not ty:
                raise _ParseError("Incomplete type ascription.")
            return f"({_term_reading(left, depth + 1)}, interpreted in {_type_words(ty)})"
        if _DEF_COMPLEX_RE.search(s):
            _add_note("A definition subexpression was preserved as source notation.")
            return _exact(s)
        for group in ((" + ", " - "), (" * ", " / ")):
            last: tuple[int, str] | None = None

            def _visit_bin(idx: int, _grp=group):
                nonlocal last
                for op in _grp:
                    if s.startswith(op, idx):
                        last = (idx, op)
                return None

            _scan(s, _visit_bin)
            if last is not None:
                l_part = s[: last[0]]
                r_part = s[last[0] + len(last[1]) :]
                a = _term_reading(l_part, depth + 1)
                b = _term_reading(r_part, depth + 1)
                word = {" + ": "plus", " - ": "minus", " * ": "multiplied by", " / ": "divided by"}[last[1]]
                return f"({a} {word} {b})"
        pow_op = _top(s, [" ^ "])
        if pow_op is not None:
            l_part = _term_reading(s[: pow_op[0]], depth + 1)
            r_part = _term_reading(s[pow_op[0] + len(pow_op[1]) :], depth + 1)
            return f"({l_part} raised to the power {r_part})"
        for fn, words in _FUNC_WORDS.items():
            if s.startswith(fn + " "):
                arg = s[len(fn) :].strip()
                if arg.startswith("(") and _bracket_end(arg) == len(arg) - 1:
                    return f"{words} of {_term_reading(arg, depth + 1)}"
                if _IDENT_RE.fullmatch(arg) or re.fullmatch(r"[0-9]+", arg):
                    return f"{words} of {_term_reading(arg, depth + 1)}"
        _add_note("An unexpanded definition term is retained in ‹Lean source notation›.")
        return _exact(s)

    def _render(src: str, depth: int = 0) -> str:
        if depth > 55:
            raise _ParseError("Expression is nested too deeply.")
        s = _strip_parens(src)
        if not s:
            raise _ParseError("Missing proposition.")
        qm = _QUANT_START_RE.match(s)
        if qm:
            q = qm.group(1)
            rest = s[len(q) :].strip()
            comma = _top(rest, [","])
            if comma is None:
                raise _ParseError("Quantifier has no top-level comma.")
            bs = _quant_binders(rest[: comma[0]])
            body = _render(rest[comma[0] + 1 :], depth + 1)
            intro = "; ".join(
                ", ".join(b["names"]) + (f" in {_type_words(b['type'])}" if b["type"] else " (type inferred)")
                for b in bs
            )
            prefix = "for every " if q == "∀" else ("there exists a unique " if q == "∃!" else "there exists ")
            mid = "" if q == "∀" else "such that "
            return f"{prefix}{intro}, {mid}({body})"
        if _top(s, ["∀", "∃"]) is not None:
            _add_note("An unparenthesized nested quantifier was retained as source notation to avoid misreading its scope.")
            return f"{_exact(s)} holds"
        for group in (("↔", "<->"), ("→", "->"), ("∨", "\\/"), ("∧", "/\\")):
            p = _top(s, group)
            if p is not None:
                a = _render(s[: p[0]], depth + 1)
                b = _render(s[p[0] + len(p[1]) :], depth + 1)
                if group[0] == "→":
                    return f"if ({a}), then ({b})"
                word = {"↔": "if and only if", "∨": "or", "∧": "and"}[group[0]]
                return f"({a}) {word} ({b})"
        if s.startswith("¬"):
            return f"it is not the case that ({_render(s[1:], depth + 1)})"
        if _COMPLEX_KW_RE.search(s) or "|" in s or ";" in s:
            _add_note("A complex or custom expression was retained as exact source notation.")
            return f"{_exact(s)} holds"
        p = _top(s, _REL_OPS)
        if p is not None:
            l_part = s[: p[0]].strip()
            r_part = s[p[0] + len(p[1]) :].strip()
            if not l_part or not r_part:
                raise _ParseError("Incomplete relation.")
            if _top(r_part, _REL_OPS) is not None or _top(l_part, _REL_OPS) is not None:
                _add_note("A chained relation was retained as source notation.")
                return f"{_exact(s)} holds"
            return f"{_exact(l_part)} {_REL_WORDS[p[1]]} {_exact(r_part)}"
        if s == "True":
            return "the proposition True holds"
        if s == "False":
            return "the proposition False holds"
        pm = _PRIME_RE.fullmatch(s)
        if pm:
            return f"{_exact(pm.group(1))} is a prime natural number"
        cslib_reading = _cslib_predicate_reading(s)
        if cslib_reading is not None:
            return cslib_reading
        _add_note("Unexpanded Lean predicates and expressions are retained in ‹source notation›.")
        return f"{_exact(s)} holds"

    def _binder_text(b: dict[str, Any]) -> str:
        names = ", ".join(b["names"])
        if b["kind"] == "instance":
            return f"Assume an instance{(' ' + names) if names else ''} of {_exact(b['type'])}."
        if not b["type"]:
            return f"Let {names} be inferred by Lean."
        ty = _strip_parens(b["type"])
        if _cslib_predicate_reading(ty) is not None:
            return f"Assume ({_render(ty)}) (named {names})."
        if (
            _top(ty, ["↔", "→", "∨", "∧", "≤", "≥", "≠", "∈", "∉", "⊆", "⊂", "∣", "=", "<", ">"]) is not None
            and not re.match(r"^(?:Type|Sort)\b", ty)
        ):
            if (
                _top(ty, ["↔", "∨", "∧", "≤", "≥", "≠", "∈", "∉", "⊆", "⊂", "∣", "=", "<", ">"]) is not None
                and _top(ty, ["→", "->"]) is None
            ):
                return f"Assume ({_render(ty)}) (named {names})."
        suffix = " (implicit)." if b["kind"] == "implicit" else "."
        return f"Let {names} range over {_type_words(b['type'])}{suffix}"

    try:
        raw = str(source or "")
        if len(raw) > MAX_INPUT_CHARS:
            raise _ParseError(f"Input exceeds {MAX_INPUT_CHARS:,} characters.")
        s = _clean_comments(raw)
        if not s:
            raise _ParseError("Paste a Lean declaration or proposition.")

        name = ""
        binders: list[dict[str, Any]] = []
        has_proof = False
        kind = "proposition"
        result_type: str | None = None

        if md == "declaration":
            m = _DECL_HEADER_RE.match(s)
            if not m:
                raise _ParseError(
                    "Expected one theorem, lemma, example, def, abbrev, axiom, or megatheorem. "
                    "Remove imports/namespace lines or select proposition mode."
                )
            kind = m.group(1)
            s = s[m.end() :].strip()
            if kind != "example":
                nm = re.match(r"^[^\s(\[{⦃:=]+", s, re.UNICODE)
                if not nm:
                    raise _ParseError("The declaration needs a name.")
                name = nm.group(0)
                s = s[len(name) :].strip()
            else:
                name = "example"

            while s and s[0] in "([{⦃":
                end = _bracket_end(s)
                binders.append(_split_binder(s[1:end], s[0]))
                s = s[end + 1 :].strip()

            if kind in ("def", "abbrev"):
                assign = _top(s, [":="])
                if assign is None:
                    raise _ParseError("Expected ':=' and a definition body.")
                head = s[: assign[0]].strip()
                if head:
                    if not head.startswith(":"):
                        raise _ParseError("Unsupported definition signature.")
                    result_type = head[1:].strip()
                    if not result_type:
                        raise _ParseError("Missing result type.")
                prop = s[assign[0] + 2 :].strip()
                if not prop:
                    raise _ParseError("Missing definition body.")
                _scan(prop, lambda _: None)
                if re.match(r"^(?:by|where)\b", prop):
                    _add_note("Tactic or equation-style definitions require Lean elaboration.")
                lines = [_binder_text(b) for b in binders]
                arg_str = ", ".join(nm for b in binders for nm in b["names"])
                res_clause = (
                    f" with result in {_type_words(result_type)}"
                    if result_type
                    else " (result type inferred by Lean)"
                )
                lines.append(f"Define {name}{f'({arg_str})' if arg_str else ''}{res_clause}.")
                lines.append(f"Its value is {_term_reading(prop)}.")
                _add_note(
                    "Type annotations are preserved; actual coercion insertion and arithmetic instances "
                    "require elaboration. Natural-number subtraction is truncated at zero."
                )
                formal = (f": {result_type} :=\n" if result_type else ":=\n") + prop
                return {
                    "ok": True,
                    "name": name,
                    "kind": kind,
                    "binders": binders,
                    "formal": formal,
                    "english": "\n".join(lines) if reg == "ste" else " ".join(lines),
                    "has_proof": False,
                    "register": reg,
                    "mode": md,
                    "notes": notes,
                    "attribution": "Deterministic Lean-to-English reader inspired by FVLT / Robin Miller (Apache-2.0)",
                }

            if not s.startswith(":") or s.startswith(":="):
                raise _ParseError("Expected ':' and an explicit proposition after the binders.")
            s = s[1:].strip()
            assign = _top(s, [":="])
            if assign is not None:
                has_proof = True
                s = s[: assign[0]].strip()
            prop = s
        else:
            prop = s
            if _top(s, [":="]) is not None:
                raise _ParseError("Proposition mode does not accept a proof or definition.")

        _scan(prop, lambda _: None)
        if _SORRY_RE.search(prop):
            _add_note("The statement contains sorry/admit; no validity is established.")
        if kind in ("axiom", "megatheorem"):
            _add_note(f"Declared as {kind}; treated as an assumed statement rather than a kernel-proved theorem.")

        clause = _render(prop)
        lines = [_binder_text(b) for b in binders]
        if lines:
            lines.append(f"Then {clause}.")
        else:
            lines.append(f"{clause[0].upper() + clause[1:]}.")

        return {
            "ok": True,
            "name": name,
            "kind": kind,
            "binders": binders,
            "formal": prop,
            "english": "\n".join(lines) if reg == "ste" else " ".join(lines),
            "has_proof": has_proof,
            "register": reg,
            "mode": md,
            "notes": notes,
            "attribution": "Deterministic Lean-to-English reader inspired by FVLT / Robin Miller (Apache-2.0)",
        }
    except _ParseError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "register": reg,
            "mode": md,
            "notes": notes,
            "attribution": "Deterministic Lean-to-English reader inspired by FVLT / Robin Miller (Apache-2.0)",
        }


def translate_declarations(
    declarations: list[dict[str, Any]],
    *,
    register: str = "est",
    declaration_filter: str | None = None,
    max_decls: int = 25,
) -> dict[str, Any]:
    """Translate a list of sliced GigaLean declarations into deterministic EST/STE English."""
    reg = "ste" if str(register or "").lower() == "ste" else "est"
    cap = max(1, min(int(max_decls or 25), 100))
    needle = (declaration_filter or "").strip().lower()

    out: list[dict[str, Any]] = []
    translated_ok = 0
    for d in declarations:
        if not isinstance(d, dict):
            continue
        dname = str(d.get("name") or "")
        dkind = str(d.get("kind") or "")
        if needle and needle not in dname.lower():
            continue
        if dkind not in ("theorem", "lemma", "def", "abbrev", "example", "axiom", "megatheorem"):
            continue
        sig = str(d.get("signature") or d.get("header") or "").strip()
        if not sig:
            type_sig = str(d.get("type_sig") or "").strip()
            sig = f"{dkind} {dname} {type_sig}".strip()
        # Strip trailing `:= by ...` placeholder from RLM slicer so translator parses cleanly.
        clean_sig = re.sub(r":=\s*by\s*\.\.\.\s*$", ":= by sorry", sig)
        res = translate_lean(clean_sig, register=reg, mode="declaration")
        if res.get("ok"):
            translated_ok += 1
        out.append(
            {
                "name": dname,
                "kind": dkind,
                "line": d.get("line"),
                "ok": bool(res.get("ok")),
                "english": res.get("english") if res.get("ok") else None,
                "formal": res.get("formal") if res.get("ok") else sig,
                "error": res.get("error") if not res.get("ok") else None,
                "notes": res.get("notes") or [],
            }
        )
        if len(out) >= cap:
            break

    return {
        "ok": True,
        "register": reg,
        "mode": "file",
        "count": len(out),
        "translated_ok": translated_ok,
        "declarations": out,
        "attribution": "Deterministic Lean-to-English reader inspired by FVLT / Robin Miller (Apache-2.0)",
    }
