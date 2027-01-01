"""Standalone Pillar 2 Program-Verification Bridge for CSLib & Strata-Boole IVL.

Provides deterministic contract extraction, trust-boundary auditing, and specification-to-Lean
lowering for:
  1. Strata-Boole Intermediate Verification Language (`#strata program Boole; ... #end` with
     `procedure`, `requires`, `ensures`, `modifies`, loop `invariant`, `assert`, and
     `smtVCsCorrectBoole` / `gen_smt_vcs_boole` verification conditions).
  2. Pure CSLib operational semantics (`Cslib.Foundations.Semantics.LTS`, `DA.FinAcc`,
     `Cslib.Languages.CCS`, `Cslib.Algorithms.Lean.TimeM`, `LambdaCalculus`, `Circuit`).

Designed as an additive, zero-dependency module that complements GigaLean's statement alignment
and T0 verification pipelines without coupling to external SMT solvers or altering shared VBM
modules.
"""

from __future__ import annotations

import re
from typing import Any

STANDARD_LEAN_AXIOMS: frozenset[str] = frozenset(
    {
        "propext",
        "Classical.choice",
        "Quot.sound",
    }
)

BOOLE_TCB_AXIOM_MARKERS: tuple[str, ...] = (
    "_genSMTVCsBoole_tcbBridge",
    "_native.native_decide",
    "Lean.ofReduceBool",
    "Lean.trustCompiler",
    "sorryAx",
)

CSLIB_SEMANTIC_FAMILIES: dict[str, dict[str, Any]] = {
    "lts": {
        "label": "Labelled Transition Systems & Bisimulation",
        "imports": (
            "Cslib.Foundations.Semantics.LTS.Basic",
            "Cslib.Foundations.Semantics.LTS.Bisimulation",
            "Cslib.Foundations.Semantics.LTS.TraceEq",
            "Cslib.Foundations.Semantics.FLTS.Basic",
        ),
        "markers": (
            "Cslib.LTS",
            "LTS.Tr",
            "LTS.MTr",
            "IsBisimulation",
            "Bisimilarity",
            "WeakBisimilarity",
            "TraceEq",
            "IsTerminal",
        ),
    },
    "automata_da": {
        "label": "Deterministic & Finite-Acceptance Automata",
        "imports": (
            "Cslib.Computability.Automata.DA.Basic",
            "Cslib.Computability.Automata.NFA.Basic",
        ),
        "markers": (
            "DA.FinAcc",
            "Acceptor.Accepts",
            ".Accepts",
            "DA.run",
            "MyhillNerode",
        ),
    },
    "ccs": {
        "label": "Calculus of Communicating Systems (Process Algebra)",
        "imports": (
            "Cslib.Languages.CCS.Basic",
            "Cslib.Languages.CCS.Semantics",
            "Cslib.Languages.CCS.BehaviouralTheory",
        ),
        "markers": (
            "CCS.Process",
            "CCS.Act",
            "CCS.Tr",
            "CCS.lts",
            "CCS.Terminated",
        ),
    },
    "time_m": {
        "label": "Time-Instrumented Verified Algorithms (TimeM)",
        "imports": (
            "Cslib.Algorithms.Lean.TimeM",
            "Cslib.Algorithms.Lean.MergeSort.MergeSort",
        ),
        "markers": (
            "TimeM",
            "TimeM.ret",
            "TimeM.time",
            "TimeM.mergeSort",
            "TimeM.pure",
        ),
    },
    "lambda_calculus": {
        "label": "Lambda Calculus & Type Safety",
        "imports": (
            "Cslib.Languages.LambdaCalculus.LocallyNameless.Stlc.Safety",
            "Cslib.Languages.LambdaCalculus.LocallyNameless.Fsub.Safety",
        ),
        "markers": (
            "LocallyNameless",
            "StrongNorm",
            "AlphaEquiv",
            "LambdaCalculus",
        ),
    },
    "circuits": {
        "label": "Boolean Circuits & Complexity",
        "imports": (
            "Cslib.Computability.Circuit.Basic",
            "Cslib.Computability.Circuit.Complexity",
        ),
        "markers": (
            "Cslib.Computability.Circuit",
            "Circuit.Depth",
            "Circuit.Complexity",
        ),
    },
}

_STRATA_BLOCK_RE = re.compile(r"#strata\b(.*?)#end\b", re.DOTALL)
_BOOLE_HEADER_RE = re.compile(r"\bprogram\s+Boole\s*;", re.IGNORECASE)
_PROC_RE = re.compile(
    r"\bprocedure\s+(?P<name>[A-Za-z_][A-Za-z0-9_']*)\s*"
    r"\((?P<params>[^)]*)\)\s*"
    r"(?:returns\s*\((?P<returns>[^)]*)\))?",
    re.DOTALL,
)
_SPEC_BLOCK_RE = re.compile(r"\bspec\s*\{(?P<body>[^}]*)\}", re.DOTALL)
_REQUIRES_RE = re.compile(r"\brequires\s+(?:\[[^\]]+\]\s*:\s*)?(?P<expr>[^;]+);", re.DOTALL)
_ENSURES_RE = re.compile(r"\bensures\s+(?:\[[^\]]+\]\s*:\s*)?(?P<expr>[^;]+);", re.DOTALL)
_MODIFIES_RE = re.compile(r"\bmodifies\s+(?P<vars>[^;]+);", re.DOTALL)
_INVARIANT_RE = re.compile(
    r"\binvariant\s+(?:\[[^\]]+\]\s*:\s*)?(?P<expr>[^\n{;]+)",
    re.MULTILINE,
)
_ASSERT_RE = re.compile(
    r"\bassert\s+(?:\[(?P<label>[^\]]+)\]\s*:\s*)?(?P<expr>[^;]+);",
    re.DOTALL,
)
_LOOP_RE = re.compile(r"\b(while|for)\b([^{;]*)\{", re.DOTALL)
_VC_THEOREM_RE = re.compile(
    r"\b(?:theorem|lemma)\s+(?P<name>[A-Za-z_][A-Za-z0-9_'.]*)\b[^:]*:\s*"
    r"[^\n:=]*\bsmtVCsCorrectBoole\s+(?P<prog>[A-Za-z_][A-Za-z0-9_'.]*)",
    re.DOTALL,
)
_DECL_RE = re.compile(
    r"^\s*(?:@\[[^\]]*\]\s*)*"
    r"(?:(?:private|protected|public|noncomputable|unsafe|partial)\s+)*"
    r"(?P<kind>theorem|lemma|def|abbrev|structure|inductive|axiom)\s+"
    r"(?P<name>[A-Za-z_][A-Za-z0-9_'.]*)",
    re.MULTILINE,
)
_IMPORT_RE = re.compile(r"^\s*(?:public\s+|private\s+)?import\s+([A-Za-z0-9_.]+)", re.MULTILINE)
_ESCAPE_HATCH_RE = re.compile(r"\b(sorry|admit|axiom|implemented_by|extern|unsafe)\b")
_AXIOM_LINE_RE = re.compile(r"depends on axioms:\s*\[([^\]]*)\]", re.DOTALL)


def _strip_lean_comments(source: str) -> str:
    """Remove `--` line comments and nested `/- ... -/` block comments while keeping strings."""
    out: list[str] = []
    depth = 0
    in_str = False
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if depth:
            if ch == "/" and nxt == "-":
                depth += 1
                i += 2
                continue
            if ch == "-" and nxt == "/":
                depth -= 1
                i += 2
                if depth == 0:
                    out.append(" ")
                continue
            if ch == "\n":
                out.append("\n")
            i += 1
            continue
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "-":
            depth = 1
            i += 2
            continue
        if ch == "-" and nxt == "-":
            while i + 1 < n and source[i + 1] != "\n":
                i += 1
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _parse_axioms_output(axioms_output: str | None) -> list[str]:
    if not axioms_output:
        return []
    matches = list(_AXIOM_LINE_RE.finditer(axioms_output))
    if matches:
        out: list[str] = []
        for m in matches:
            for tok in m.group(1).split(","):
                tok = tok.strip()
                if tok and tok not in out:
                    out.append(tok)
        return out
    lines = [
        ln.strip()
        for ln in axioms_output.splitlines()
        if ln.strip() and "does not depend on any axioms" not in ln
    ]
    if not lines:
        return []
    return [tok.strip() for ln in lines for tok in re.split(r"[,\s]+", ln) if tok.strip()]


def extract_boole_program_contract(source: str) -> dict[str, Any]:
    """Extract structured procedures, specs, invariants, assertions, and VC theorems from Strata-Boole Lean source."""
    cleaned = _strip_lean_comments(source or "")
    blocks = [m.group(1) for m in _STRATA_BLOCK_RE.finditer(cleaned) if _BOOLE_HEADER_RE.search(m.group(1))]
    procedures: list[dict[str, Any]] = []
    all_asserts: list[dict[str, str]] = []
    all_invariants: list[str] = []
    loops_total = 0
    loops_without_invariant = 0

    for blk in blocks:
        proc_matches = list(_PROC_RE.finditer(blk))
        for idx, pm in enumerate(proc_matches):
            start = pm.start()
            end = proc_matches[idx + 1].start() if idx + 1 < len(proc_matches) else len(blk)
            chunk = blk[start:end]

            spec_m = _SPEC_BLOCK_RE.search(chunk)
            spec_body = spec_m.group("body") if spec_m else ""
            requires = [_normalize_ws(r.group("expr")) for r in _REQUIRES_RE.finditer(spec_body)]
            ensures = [_normalize_ws(e.group("expr")) for e in _ENSURES_RE.finditer(spec_body)]
            modifies: list[str] = []
            for mod_m in _MODIFIES_RE.finditer(spec_body):
                modifies.extend(v.strip() for v in mod_m.group("vars").split(",") if v.strip())

            invariants = [_normalize_ws(inv.group("expr")) for inv in _INVARIANT_RE.finditer(chunk)]
            asserts = [
                {
                    "label": (am.group("label") or "").strip(),
                    "expr": _normalize_ws(am.group("expr")),
                }
                for am in _ASSERT_RE.finditer(chunk)
            ]

            proc_loops = list(_LOOP_RE.finditer(chunk))
            proc_missing_inv = 0
            for lm in proc_loops:
                header = lm.group(2) or ""
                if not re.search(r"\binvariant\b", header):
                    proc_missing_inv += 1
            loops_total += len(proc_loops)
            loops_without_invariant += proc_missing_inv
            all_invariants.extend(invariants)
            all_asserts.extend(asserts)

            procedures.append(
                {
                    "name": pm.group("name"),
                    "params": _normalize_ws(pm.group("params") or ""),
                    "returns": _normalize_ws(pm.group("returns") or ""),
                    "requires": requires,
                    "ensures": ensures,
                    "modifies": modifies,
                    "invariants": invariants,
                    "asserts": asserts,
                    "loop_count": len(proc_loops),
                    "loops_without_invariant": proc_missing_inv,
                }
            )

    vc_theorems = [
        {"theorem": m.group("name"), "program": m.group("prog")}
        for m in _VC_THEOREM_RE.finditer(cleaned)
    ]
    uses_gen_smt_vcs = bool(re.search(r"\bgen_smt_vcs_boole\b", cleaned))
    imports = sorted(set(_IMPORT_RE.findall(cleaned)))

    return {
        "is_boole_module": bool(blocks) or any("StrataBoole" in imp for imp in imports),
        "boole_block_count": len(blocks),
        "imports": imports,
        "procedures": procedures,
        "invariants": all_invariants,
        "asserts": all_asserts,
        "loop_count": loops_total,
        "loops_without_invariant": loops_without_invariant,
        "vc_theorems": vc_theorems,
        "uses_gen_smt_vcs_boole": uses_gen_smt_vcs,
    }


def _is_vacuous_boole_requires(expr: str) -> bool:
    norm = _normalize_ws(expr).strip("()")
    if re.fullmatch(r"(?:false|False|0\s*==\s*1|1\s*==\s*0)", norm):
        return True
    # Detect simple direct contradiction `x < 0 && x > 0` or `x >= c && x < c`
    m_lt = re.search(r"\b([A-Za-z_][A-Za-z0-9_']*)\s*<\s*(-?\d+)\b", norm)
    m_gt = re.search(r"\b([A-Za-z_][A-Za-z0-9_']*)\s*(?:>|>=)\s*(-?\d+)\b", norm)
    if m_lt and m_gt and m_lt.group(1) == m_gt.group(1):
        if int(m_gt.group(2)) >= int(m_lt.group(2)):
            return True
    return False


def audit_boole_verification_unit(
    source: str,
    *,
    axioms_output: str | None = None,
) -> dict[str, Any]:
    """Audit a Strata-Boole Lean 4 module for spec completeness and explicit TCB trust boundaries."""
    cleaned = _strip_lean_comments(source or "")
    contract = extract_boole_program_contract(source)
    findings: list[dict[str, Any]] = []
    tcb_axioms: list[str] = []

    parsed_axioms = _parse_axioms_output(axioms_output)
    for ax in parsed_axioms:
        if ax not in STANDARD_LEAN_AXIOMS:
            tcb_axioms.append(ax)

    if contract["uses_gen_smt_vcs_boole"]:
        findings.append(
            {
                "code": "tcb_bridge_dependency",
                "severity": "info",
                "message": (
                    "Uses Strata-Boole `gen_smt_vcs_boole`, which introduces a trusted SMT/VC bridge "
                    "(`_genSMTVCsBoole_tcbBridge` and `_native.native_decide`) beyond Lean's standard kernel axioms."
                ),
            }
        )

    for ax in tcb_axioms:
        if any(marker in ax for marker in BOOLE_TCB_AXIOM_MARKERS):
            findings.append(
                {
                    "code": "nonstandard_tcb_axiom_observed",
                    "severity": "warning" if "sorryAx" not in ax else "high",
                    "axiom": ax,
                    "message": f"Observed non-standard trust-boundary axiom `{ax}` in `#print axioms` output.",
                }
            )

    for proc in contract["procedures"]:
        if not proc["ensures"] and not proc["asserts"]:
            findings.append(
                {
                    "code": "missing_ensures_postcondition",
                    "severity": "warning",
                    "procedure": proc["name"],
                    "message": (
                        f"Procedure `{proc['name']}` has neither `ensures` postconditions nor `assert` "
                        "obligations; VC pass proves only absence of runtime errors."
                    ),
                }
            )
        for req in proc["requires"]:
            if _is_vacuous_boole_requires(req):
                findings.append(
                    {
                        "code": "vacuous_requires_precondition",
                        "severity": "high",
                        "procedure": proc["name"],
                        "expression": req,
                        "message": f"Procedure `{proc['name']}` has vacuous precondition `requires {req}`.",
                    }
                )
        if proc["loops_without_invariant"] > 0:
            findings.append(
                {
                    "code": "loop_missing_invariant",
                    "severity": "warning",
                    "procedure": proc["name"],
                    "count": proc["loops_without_invariant"],
                    "message": (
                        f"Procedure `{proc['name']}` has {proc['loops_without_invariant']} loop(s) "
                        "without an explicit `invariant` clause."
                    ),
                }
            )

    if contract["boole_block_count"] > 0 and not contract["vc_theorems"]:
        findings.append(
            {
                "code": "missing_vc_theorem",
                "severity": "warning",
                "message": "Found `#strata program Boole;` block with no `smtVCsCorrectBoole` verification theorem.",
            }
        )

    # Strip `#strata ... #end` bodies before checking Lean escape hatches
    lean_only = _STRATA_BLOCK_RE.sub("", cleaned)
    escape_hits = sorted(set(_ESCAPE_HATCH_RE.findall(lean_only)))
    if escape_hits:
        findings.append(
            {
                "code": "unproved_escape_hatch",
                "severity": "high",
                "tokens": escape_hits,
                "message": f"Lean wrapper contains unproved/escape-hatch tokens: {', '.join(escape_hits)}.",
            }
        )

    has_high = any(f["severity"] == "high" for f in findings)
    if has_high or not contract["vc_theorems"]:
        trust_level = "unverified"
    elif contract["uses_gen_smt_vcs_boole"] or tcb_axioms:
        trust_level = "smt_tcb_bridge"
    else:
        trust_level = "pure_kernel"

    return {
        "ok": True,
        "mode": "strata_boole",
        "trust_level": trust_level,
        "standard_axioms_only": not tcb_axioms and not contract["uses_gen_smt_vcs_boole"] and not escape_hits,
        "tcb_axioms": tcb_axioms,
        "contract": contract,
        "findings": findings,
        "trust_boundary_note": (
            "Strata-Boole translates imperative `#strata program Boole;` specs to Strata Core and "
            "discharges SMT/VC obligations via `gen_smt_vcs_boole` (TCB bridge + native_decide). "
            "For zero-TCB proofs depending only on `[propext, Classical.choice, Quot.sound]`, "
            "verify directly against CSLib operational semantics (`Cslib.LTS`, `DA.FinAcc`, `CCS`, `TimeM`)."
        ),
    }


def extract_cslib_semantics_contract(source: str) -> dict[str, Any]:
    """Extract CSLib operational-semantics families, imports, and declarations from Lean 4 source."""
    cleaned = _strip_lean_comments(source or "")
    imports = sorted(set(_IMPORT_RE.findall(cleaned)))
    cslib_imports = [imp for imp in imports if imp == "Cslib" or imp.startswith("Cslib.")]

    families: list[str] = []
    for fam_id, meta in CSLIB_SEMANTIC_FAMILIES.items():
        if any(
            imp in meta["imports"]
            or any(imp.startswith(p.rsplit(".", 1)[0] + ".") or imp == p.rsplit(".", 1)[0] for p in meta["imports"])
            for imp in cslib_imports
        ):
            families.append(fam_id)
            continue
        if any(re.search(rf"\b{re.escape(mk)}\b", cleaned) for mk in meta["markers"]):
            families.append(fam_id)

    declarations = [
        {"kind": m.group("kind"), "name": m.group("name")}
        for m in _DECL_RE.finditer(cleaned)
    ]
    theorem_names = [d["name"] for d in declarations if d["kind"] in ("theorem", "lemma")]
    escape_hits = sorted(set(_ESCAPE_HATCH_RE.findall(cleaned)))

    return {
        "is_cslib_module": bool(cslib_imports) or bool(families),
        "families": families,
        "family_labels": [CSLIB_SEMANTIC_FAMILIES[f]["label"] for f in families],
        "cslib_imports": cslib_imports,
        "all_imports": imports,
        "declaration_count": len(declarations),
        "theorem_count": len(theorem_names),
        "theorems": theorem_names,
        "escape_hatches": escape_hits,
        "pure_kernel_eligible": bool(theorem_names) and not escape_hits,
    }


def audit_cslib_program_verification(
    source: str,
    *,
    axioms_output: str | None = None,
) -> dict[str, Any]:
    """Unified Pillar 2 verifier audit across Strata-Boole IVL and pure CSLib operational semantics."""
    boole_contract = extract_boole_program_contract(source)
    cslib_contract = extract_cslib_semantics_contract(source)

    if boole_contract["is_boole_module"] and not cslib_contract["is_cslib_module"]:
        return audit_boole_verification_unit(source, axioms_output=axioms_output)

    parsed_axioms = _parse_axioms_output(axioms_output)
    nonstandard_axioms = [ax for ax in parsed_axioms if ax not in STANDARD_LEAN_AXIOMS]
    findings: list[dict[str, Any]] = []

    if cslib_contract["escape_hatches"]:
        findings.append(
            {
                "code": "unproved_escape_hatch",
                "severity": "high",
                "tokens": cslib_contract["escape_hatches"],
                "message": f"Module contains unproved/escape-hatch tokens: {', '.join(cslib_contract['escape_hatches'])}.",
            }
        )
    if nonstandard_axioms:
        findings.append(
            {
                "code": "nonstandard_axiom_observed",
                "severity": "high" if any("sorryAx" in a for a in nonstandard_axioms) else "warning",
                "axioms": nonstandard_axioms,
                "message": f"Non-standard axioms observed: {', '.join(nonstandard_axioms)}.",
            }
        )
    if cslib_contract["is_cslib_module"] and not cslib_contract["theorems"]:
        findings.append(
            {
                "code": "no_proved_theorems",
                "severity": "warning",
                "message": "CSLib module defines structures/definitions without proved `theorem`/`lemma` properties.",
            }
        )

    if boole_contract["is_boole_module"]:
        boole_audit = audit_boole_verification_unit(source, axioms_output=axioms_output)
        findings.extend(boole_audit["findings"])
        mode = "hybrid_boole_cslib"
        trust_level = boole_audit["trust_level"]
    else:
        mode = "cslib_operational_semantics" if cslib_contract["is_cslib_module"] else "generic_lean"
        if any(f["severity"] == "high" for f in findings) or not cslib_contract["theorems"]:
            trust_level = "unverified"
        elif nonstandard_axioms:
            trust_level = "smt_tcb_bridge"
        else:
            trust_level = "pure_kernel"

    return {
        "ok": True,
        "mode": mode,
        "trust_level": trust_level,
        "standard_axioms_only": not nonstandard_axioms and not cslib_contract["escape_hatches"] and not boole_contract["uses_gen_smt_vcs_boole"],
        "tcb_axioms": nonstandard_axioms,
        "cslib_contract": cslib_contract,
        "boole_contract": boole_contract if boole_contract["is_boole_module"] else None,
        "findings": findings,
    }


def lower_spec_to_boole(spec: dict[str, Any]) -> str:
    """Deterministically lower a structured imperative procedure spec into a Strata-Boole Lean 4 module."""
    name = str(spec.get("name") or "verifiedProc").strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_']*", name):
        raise ValueError(f"Invalid procedure name: {name!r}")

    params = spec.get("params") or []
    returns = spec.get("returns") or []
    requires = [str(r).strip() for r in (spec.get("requires") or []) if str(r).strip()]
    ensures = [str(e).strip() for e in (spec.get("ensures") or []) if str(e).strip()]
    modifies = [str(m).strip() for m in (spec.get("modifies") or []) if str(m).strip()]
    body_lines = [str(line).rstrip() for line in (spec.get("body") or []) if str(line).strip()]
    asserts = spec.get("asserts") or []

    param_str = ", ".join(f"{p['name']} : {p['type']}" for p in params)
    ret_str = ", ".join(f"{r['name']} : {r['type']}" for r in returns)
    sig_line = f"procedure {name} ({param_str})" + (f" returns ({ret_str})" if ret_str else "")

    lines: list[str] = [
        "import StrataBoole.MetaVerifier",
        "",
        "open Strata",
        "",
        f"def {name}Program : StrataDDM.Program :=",
        "#strata",
        "program Boole;",
        "",
        sig_line,
        "spec {",
    ]
    for r in requires:
        lines.append(f"  requires ({r});")
    for e in ensures:
        lines.append(f"  ensures ({e});")
    if modifies:
        lines.append(f"  modifies {', '.join(modifies)};")
    lines.append("}")
    lines.append("{")
    for bl in body_lines:
        lines.append(f"  {bl}")
    for idx, a in enumerate(asserts):
        if isinstance(a, dict):
            lbl = str(a.get("label") or f"assert_{idx}").strip()
            expr = str(a.get("expr") or "").strip()
            if expr:
                lines.append(f"  assert [{lbl}]: ({expr});")
        elif str(a).strip():
            lines.append(f"  assert [assert_{idx}]: ({str(a).strip()});")
    lines.extend(
        [
            "};",
            "#end",
            "",
            "open Strata.SMT",
            "",
            f"theorem {name}_smtVCsCorrectBoole : smtVCsCorrectBoole {name}Program := by",
            "  gen_smt_vcs_boole",
            "  all_goals (try grind)",
            "",
        ]
    )
    return "\n".join(lines)


def lower_spec_to_cslib_lts(spec: dict[str, Any]) -> str:
    """Deterministically lower a finite state-machine specification into a zero-TCB `Cslib.LTS` Lean 4 module."""
    namespace = str(spec.get("namespace") or "CslibBridge.Generated").strip()
    state_type = str(spec.get("state_type") or "State").strip()
    label_type = str(spec.get("label_type") or "Action").strip()
    states = [str(s).strip() for s in (spec.get("states") or []) if str(s).strip()]
    labels = [str(l).strip() for l in (spec.get("labels") or []) if str(l).strip()]
    transitions = spec.get("transitions") or []
    safe_states = [str(s).strip() for s in (spec.get("safe_states") or states) if str(s).strip()]
    init_state = str(spec.get("init_state") or (states[0] if states else "")).strip()

    if not states or not labels or not init_state:
        raise ValueError("LTS spec requires non-empty `states`, `labels`, and `init_state`.")
    for ident in [state_type, label_type, *states, *labels, *safe_states, init_state]:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_']*", ident):
            raise ValueError(f"Invalid Lean identifier in LTS spec: {ident!r}")

    safe_set = set(safe_states)
    lines: list[str] = [
        "import Cslib.Foundations.Semantics.LTS.Basic",
        "",
        "open Cslib",
        "",
        f"namespace {namespace}",
        "",
        f"inductive {state_type} where",
    ]
    for s in states:
        lines.append(f"  | {s}")
    lines.append("  deriving DecidableEq, Repr")
    lines.append("")
    lines.append(f"inductive {label_type} where")
    for l in labels:
        lines.append(f"  | {l}")
    lines.append("  deriving DecidableEq, Repr")
    lines.append("")
    lines.append(f"inductive Step : {state_type} → {label_type} → {state_type} → Prop where")
    for idx, tr in enumerate(transitions):
        src = str(tr["from"]).strip()
        act = str(tr["label"]).strip()
        dst = str(tr["to"]).strip()
        cname = str(tr.get("name") or f"step_{idx}").strip()
        lines.append(f"  | {cname} : Step .{src} .{act} .{dst}")
    lines.extend(
        [
            "",
            f"def lts : LTS {state_type} {label_type} where",
            "  Tr := Step",
            "",
            f"def IsSafe : {state_type} → Prop",
        ]
    )
    for s in states:
        lines.append(f"  | .{s} => {'True' if s in safe_set else 'False'}")
    lines.extend(
        [
            "",
            f"theorem step_preserves_safe {{s s' : {state_type}}} {{a : {label_type}}}",
            "    (hs : IsSafe s) (ht : lts.Tr s a s') : IsSafe s' := by",
            "  cases ht <;> simp_all [IsSafe]",
            "",
            f"theorem mtr_preserves_safe {{s s' : {state_type}}} {{tr : List {label_type}}}",
            "    (hs : IsSafe s) (hm : lts.MTr s tr s') : IsSafe s' := by",
            "  induction hm with",
            "  | refl => exact hs",
            "  | stepL hstep _ ih => exact ih (step_preserves_safe hs hstep)",
            "",
            f"theorem init_safety_invariant {{s : {state_type}}} {{tr : List {label_type}}}",
            f"    (hm : lts.MTr .{init_state} tr s) : IsSafe s :=",
            "  mtr_preserves_safe (by simp [IsSafe]) hm",
            "",
            f"end {namespace}",
            "",
        ]
    )
    return "\n".join(lines)
