#!/usr/bin/env python3
"""Build api/leaderboard.json: Missing Lemma & @[megatheorem] Leaderboard.

Extracts real, SHA-pinned:
  1. @[megatheorem] missing-pillar axioms from google-deepmind/formal-papers (PaperLib),
     ranked by exact downstream fan-out (citing files & @[megatheorem_corollary] theorems).
  2. High-impact unproved `sorry` theorems/lemmas across flagship Lean 4 blueprints,
     conjecture archives, and applied verticals from GigaLean's declaration index.
  3. Non-test custom `axiom` assumptions in flagship blueprints & applied libraries
     (e.g., ImperialCollegeLondon/FLT, ArkLib, PhysLib, Sparkle).

Designed for autonomous proving fleets (Left to Solve, OpenResearch, Claude/Codex/Gemini)
and mathematicians looking for the highest-leverage lemmas to prove next.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.classifier import classify_file
from gigalean.common import github_blob_url, read_json, utcnow_iso, write_json
from gigalean.loogle_engine import normalize_lean_expr

# Regexes for Lean 4 comment-aware scanning
_MEGA_START_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?:(?:public|private|protected|noncomputable|unsafe|partial|local|scoped)\s+)*"
    r"megatheorem\s+(?P<name>[A-Za-z_][A-Za-z0-9_'.]*)"
)
_NS_OPEN_RE = re.compile(r"^\s*(?:namespace|section)\s+([A-Za-z_][A-Za-z0-9_'.]*)")
_NS_END_RE = re.compile(r"^\s*end(?:\s+([A-Za-z_][A-Za-z0-9_'.]*))?\s*$")

# Paths / names that are test fixtures, demos, or compiler internals — never leaderboard targets
_NOISE_PATH_RE = re.compile(
    r"(?:^|/)(?:test|tests|mathtest|mathlibtest|blasetest|axiomsweeptestfixtures|fixtures?|bench|benchmarks?|"
    r"example|examples|demo|demos|sandbox|scratch|scripts|playground|tmp|generated|lakefile|"
    r"meta/informal|util\.lean)(?:/|\.|$)",
    re.IGNORECASE,
)
_NOISE_NAME_RE = re.compile(
    r"(?:^|\.)(?:test_|_test|foo|bar|baz|example|dummy|tmp|scratch|knownin1980s|axiomSweep|tainted|"
    r"_native\.native_decide|sorryAx|propext|Classical\.choice|Quot\.sound|Lean\.ofReduceBool|Lean\.trustCompiler|"
    r"helper|proved_later|blackboxed|showcased|AxBoundedModelCheck|TRY1\.)",
    re.IGNORECASE,
)

# Generic Lean identifier suffixes that should never be searched standalone for FTS5 downstream refs
_GENERIC_SHORT_NAMES: frozenset[str] = frozenset({
    "finite", "infinite", "trans", "refl", "symm", "upper", "lower", "lower_bound", "upper_bound",
    "sigma", "equivalent", "conjecture", "helper", "dense", "lifts", "faithful", "eight", "basic",
    "main", "aux", "lemma", "theorem", "squarefree", "asymptotic", "trivial", "general", "exists",
    "unique", "mono", "monotone", "continuous", "measurable", "compact", "bounded", "smooth",
    "positive", "negative", "nonneg", "prime", "primes", "bound", "bounds", "sharp", "optimal",
    "part1", "part2", "case1", "case2", "step1", "step2", "version1", "version2", "default",
})

# Priority weights & per-repo caps for flagship repos so the leaderboard highlights
# the highest-leverage mathematical blueprints, open conjectures, and applied verticals.
FLAGSHIP_REPO_META: dict[str, dict[str, Any]] = {
    "google-deepmind/formal-papers": {"boost": 18.0, "cap_sorry": 15, "cap_axiom": 10, "label": "DeepMind PaperLib"},
    "ImperialCollegeLondon/FLT": {"boost": 17.0, "cap_sorry": 20, "cap_axiom": 10, "label": "Fermat's Last Theorem"},
    "AlexKontorovich/PrimeNumberTheoremAnd": {"boost": 16.0, "cap_sorry": 20, "cap_axiom": 5, "label": "PrimeNumberTheoremAnd"},
    "google-deepmind/formal-conjectures": {"boost": 15.5, "cap_sorry": 25, "cap_axiom": 5, "label": "Formal Conjectures"},
    "leanprover-community/riemann-hypothesis": {"boost": 16.0, "cap_sorry": 10, "cap_axiom": 5, "label": "Riemann Hypothesis"},
    "fpvandoorn/carleson": {"boost": 15.0, "cap_sorry": 10, "cap_axiom": 5, "label": "Carleson's Theorem"},
    "TauCetiProject/TauCetiRoadmap": {"boost": 13.0, "cap_sorry": 20, "cap_axiom": 5, "label": "TauCeti Roadmap"},
    "leanprover-community/physlib": {"boost": 13.5, "cap_sorry": 12, "cap_axiom": 5, "label": "PhysLib (HEPLean)"},
    "Timeroot/Lean-QuantumInfo": {"boost": 12.5, "cap_sorry": 12, "cap_axiom": 5, "label": "Lean-QuantumInfo"},
    "Verified-zkEVM/ArkLib": {"boost": 13.0, "cap_sorry": 12, "cap_axiom": 8, "label": "ArkLib (ZK Proofs)"},
    "Verified-zkEVM/VCVio": {"boost": 11.5, "cap_sorry": 10, "cap_axiom": 6, "label": "VCVio (Crypto)"},
    "Verilean/sparkle": {"boost": 12.0, "cap_sorry": 10, "cap_axiom": 6, "label": "Sparkle (Hardware/RTL)"},
    "opencompl/lean-mlir": {"boost": 11.0, "cap_sorry": 15, "cap_axiom": 6, "label": "Lean-MLIR (Compilers)"},
    "YaelDillies/cam-combi": {"boost": 12.0, "cap_sorry": 12, "cap_axiom": 5, "label": "CamCombi"},
    "kim-em/exotic-s4": {"boost": 13.0, "cap_sorry": 12, "cap_axiom": 5, "label": "Exotic S⁴"},
    "mo271/FormalBook": {"boost": 12.5, "cap_sorry": 10, "cap_axiom": 5, "label": "Proofs from THE BOOK"},
    "teorth/pfr": {"boost": 13.5, "cap_sorry": 10, "cap_axiom": 5, "label": "Polynomial Freiman–Ruzsa"},
    "ethereum/EthLib": {"boost": 11.5, "cap_sorry": 8, "cap_axiom": 6, "label": "Ethereum EthLib"},
    "lean-dojo/TorchLean": {"boost": 11.5, "cap_sorry": 8, "cap_axiom": 5, "label": "TorchLean"},
    "TensorLean/TensorLean": {"boost": 11.5, "cap_sorry": 8, "cap_axiom": 5, "label": "TensorLean"},
    "matheconlib/matheconlib": {"boost": 11.0, "cap_sorry": 8, "cap_axiom": 5, "label": "MathEconLib"},
    "leanprover/cslib": {"boost": 15.0, "cap_sorry": 15, "cap_axiom": 5, "label": "CSLib (Lean CS Library)"},
    "cslib-community/cslib-frontier": {"boost": 14.5, "cap_sorry": 20, "cap_axiom": 6, "label": "CSLib Frontier (TCS)"},
    "cslib-community/AlgoLib": {"boost": 12.0, "cap_sorry": 10, "cap_axiom": 5, "label": "CSLib AlgoLib"},
    "cslib-community/bignum": {"boost": 12.5, "cap_sorry": 10, "cap_axiom": 5, "label": "CSLib s2n-bignum"},
    "cslib-community/fad": {"boost": 11.5, "cap_sorry": 8, "cap_axiom": 4, "label": "CSLib Functional Algorithms"},
    "strata-org/Strata": {"boost": 12.5, "cap_sorry": 12, "cap_axiom": 6, "label": "Strata (IVL Framework)"},
    "strata-org/Strata-Boole": {"boost": 12.0, "cap_sorry": 10, "cap_axiom": 6, "label": "Strata-Boole (CSLib IVL)"},
    "sunblaze-ucb/verina": {"boost": 12.0, "cap_sorry": 12, "cap_axiom": 5, "label": "Verina (Verified Code)"},
    "trishullab/clever": {"boost": 11.5, "cap_sorry": 10, "cap_axiom": 5, "label": "CLEVER (Verified Code)"},
    "leanprover-community/mathlib4": {"boost": 10.0, "cap_sorry": 10, "cap_axiom": 0, "label": "Mathlib4"},
}

# Milestone / famous keyword boosts for formal-conjectures and major blueprints
_LANDMARK_RE = re.compile(
    r"(?:riemann|navier|yang_?mills|hodge|birch|swinnerton|poincare|p_?vs_?np|goldbach|collatz|"
    r"twin_?prime|erdos|fermat|mazur|odlyzko|carleson|hironaka|deligne|weil|langlands|gromov|"
    r"fefferman|kac|chebyshev|prime_?number|zeta|szemeredi|freiman|ruzsa|spectral_?gap|bellman|"
    r"kakeya|abc_?conjecture|schanuel|leopoldt|stark|k_?theory|milnor|serre|grothendieck|"
    r"bisimulation|myhill_?nerode|kleene|cook_?levin|savitch|immerman|turing|rice_?theorem|"
    r"church_?rosser|strong_?norm|confluence|soundness|completeness|termination|safety|liveness|"
    r"noninterference|barrington|valiant|shannon|hoare|wp_?sound|vc_?sound|mergesort|quicksort|"
    r"dijkstra|bignum|montgomery|sha256|ecdsa|tfnp|ppad|eopl)",
    re.IGNORECASE,
)


def _strip_comments_mask(lines: list[str]) -> list[bool]:
    """Return per-line boolean indicating whether the line starts inside a Lean block comment."""
    in_block = False
    inside: list[bool] = []
    for line in lines:
        inside.append(in_block)
        i = 0
        n = len(line)
        while i < n:
            if not in_block:
                if line[i : i + 2] == "--":
                    break
                if line[i : i + 2] == "/-":
                    in_block = True
                    i += 2
                    continue
            else:
                if line[i : i + 2] == "-/":
                    in_block = False
                    i += 2
                    continue
            i += 1
    return inside


def _extract_doc_above(lines: list[str], decl_idx: int) -> str:
    """Capture `/-- ... -/` docstring immediately preceding a declaration line."""
    j = decl_idx - 1
    while j >= 0:
        s = lines[j].strip()
        if not s or s.startswith("@[") or s.startswith("--"):
            j -= 1
            continue
        break
    if j < 0 or "-/" not in lines[j]:
        return ""
    end_j = j
    start_j = j
    while start_j >= 0 and "/--" not in lines[start_j]:
        start_j -= 1
        if end_j - start_j > 30:
            return ""
    if start_j < 0:
        return ""
    raw = "\n".join(lines[start_j : end_j + 1])
    raw = re.sub(r"^.*?/--", "", raw, flags=re.S)
    raw = re.sub(r"-/.*$", "", raw, flags=re.S)
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw[:360]


def _extract_megatheorem_sig(lines: list[str], start_idx: int, after_name: str) -> str:
    """Read multi-line megatheorem signature until blank line, next decl, or `:=`."""
    parts = [after_name.strip()]
    for k in range(start_idx + 1, min(len(lines), start_idx + 24)):
        ln = lines[k]
        st = ln.strip()
        if not st:
            break
        if st.startswith(("/--", "/-!", "@[", "theorem ", "lemma ", "def ", "end ", "namespace ", "section ", "megatheorem ", "public ", "private ")):
            break
        if st.startswith("--"):
            continue
        parts.append(st)
        if ":=" in st:
            break
    joined = " ".join(p for p in parts if p)
    if ":=" in joined:
        joined = joined.split(":=", 1)[0]
    sig = normalize_lean_expr(joined)
    # Strip trailing universe level dot prefix artifacts cleanly
    return sig[:460]


def extract_paperlib_megatheorems(
    paperlib_root: Path,
    head_sha: str,
    repo_name: str = "google-deepmind/formal-papers",
    decls_full_db: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Extract all real `megatheorem` declarations and exact downstream fan-out in PaperLib."""
    pl_dir = paperlib_root / "PaperLib"
    if not pl_dir.is_dir():
        return [], {"paperlib_files_scanned": 0, "megatheorem_count": 0}

    # Step 1: use rg -l (or git grep -l fallback) to find candidate files containing `megatheorem ` in <1s
    import shutil
    rg_bin = shutil.which("rg")
    if rg_bin:
        proc = subprocess.run(
            [rg_bin, "-l", "-g", "*.lean", "megatheorem ", "PaperLib"],
            cwd=str(paperlib_root),
            capture_output=True,
            text=True,
            check=False,
        )
    else:
        proc = subprocess.run(
            ["git", "-C", str(paperlib_root), "grep", "-l", "megatheorem ", "--", "PaperLib"],
            capture_output=True,
            text=True,
            check=False,
        )
    cand_files = [p.strip() for p in proc.stdout.splitlines() if p.strip().endswith(".lean")]

    megas: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for rel_path in sorted(cand_files):
        if rel_path == "PaperLib/Meta/Megatheorem.lean":
            continue
        fp = paperlib_root / rel_path
        if not fp.is_file():
            continue
        text = fp.read_text(encoding="utf-8", errors="ignore")
        lines = text.splitlines()
        in_block = _strip_comments_mask(lines)
        ns_stack: list[tuple[str, str]] = []

        for idx, line in enumerate(lines):
            if in_block[idx]:
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith("--") or stripped.startswith("/-"):
                continue

            m_open = _NS_OPEN_RE.match(line)
            if m_open:
                kw = "namespace" if "namespace" in line.split()[0:2] else "section"
                ns_stack.append((kw, m_open.group(1)))
                continue
            m_end = _NS_END_RE.match(line)
            if m_end and ns_stack:
                ns_stack.pop()
                continue

            m = _MEGA_START_RE.match(line)
            if not m:
                continue
            short_name = m.group("name").rstrip(".")
            if not short_name or short_name in {"via", "pillars", "command", "declarations", "axioms", "theorem"}:
                continue
            after_name = line[m.end() :]
            # Must look like a Lean declaration (universe params, binders, or `:`)
            sig = _extract_megatheorem_sig(lines, idx, after_name)
            if ":" not in sig:
                continue

            ns_prefix = ".".join(n for kw, n in ns_stack if kw == "namespace")
            full_name = f"{ns_prefix}.{short_name}" if ns_prefix and not short_name.startswith(ns_prefix + ".") else short_name
            uid = f"mega:{rel_path}:{idx + 1}:{full_name}"
            if uid in seen_ids:
                continue
            seen_ids.add(uid)

            doc = _extract_doc_above(lines, idx)
            dom, subarea, _, _ = classify_file({"full_name": repo_name, "default_domain": "formalized-papers-general"}, rel_path)
            megas.append(
                {
                    "id": uid,
                    "kind": "megatheorem",
                    "decl_kind": "megatheorem",
                    "name": full_name,
                    "short_name": short_name.split(".")[-1],
                    "repo": repo_name,
                    "path": rel_path,
                    "line": idx + 1,
                    "head_sha": head_sha,
                    "url": f"{github_blob_url(repo_name, head_sha, rel_path)}#L{idx + 1}",
                    "domain": dom,
                    "subarea": subarea,
                    "tier": "core-foundation",
                    "attributes": ["megatheorem"],
                    "type_sig": sig,
                    "doc": doc,
                    "downstream_files": 0,
                    "downstream_corollaries": 0,
                    "downstream_refs": 0,
                }
            )

    # Step 2: Measure exact downstream fan-out across all 40k+ PaperLib files using git grep -F
    # plus corollary counts from gigalean_decls_full.db (or PaperLib files with megatheorem_corollary).
    short_to_indices: dict[str, list[int]] = defaultdict(list)
    for i, m in enumerate(megas):
        sn = m["short_name"]
        if len(sn) >= 5:
            short_to_indices[sn].append(i)

    # Batch rg -F (Aho-Corasick, <2s across 40k files) with git grep fallback
    if short_to_indices:
        import shutil
        patterns = sorted(short_to_indices.keys())
        pat_file = paperlib_root / ".git" / "mega_patterns.txt"
        pat_file.write_text("\n".join(patterns) + "\n", encoding="utf-8")
        rg_bin = shutil.which("rg")
        try:
            if rg_bin:
                grep_files = subprocess.run(
                    [rg_bin, "-F", "-o", "--with-filename", "--no-line-number", "-g", "*.lean", "-f", str(pat_file), "PaperLib"],
                    cwd=str(paperlib_root),
                    capture_output=True,
                    text=True,
                    check=False,
                )
            else:
                grep_files = subprocess.run(
                    ["git", "-C", str(paperlib_root), "grep", "-F", "-o", "-f", str(pat_file), "--", "PaperLib"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            token_files: dict[str, set[str]] = defaultdict(set)
            token_occ: Counter[str] = Counter()
            for row in grep_files.stdout.splitlines():
                if ":" not in row:
                    continue
                fpath, tok = row.rsplit(":", 1)
                if fpath.endswith(".lean"):
                    token_files[tok].add(fpath)
                    token_occ[tok] += 1

            # Also map each file in PaperLib to how many @[megatheorem_corollary] declarations it has
            if rg_bin:
                cor_proc = subprocess.run(
                    [rg_bin, "-c", "--with-filename", "-g", "*.lean", "megatheorem_corollary", "PaperLib"],
                    cwd=str(paperlib_root),
                    capture_output=True,
                    text=True,
                    check=False,
                )
            else:
                cor_proc = subprocess.run(
                    ["git", "-C", str(paperlib_root), "grep", "-c", "megatheorem_corollary", "--", "PaperLib"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            file_cor_count: dict[str, int] = {}
            for row in cor_proc.stdout.splitlines():
                if ":" in row:
                    fp_s, cnt_s = row.rsplit(":", 1)
                    try:
                        file_cor_count[fp_s] = int(cnt_s)
                    except ValueError:
                        pass

            for tok, idxs in short_to_indices.items():
                files_set = token_files.get(tok, set())
                for i in idxs:
                    own_path = megas[i]["path"]
                    other_files = files_set - {own_path}
                    # Corollaries in the same file + downstream files that reference this megatheorem
                    cor_total = sum(file_cor_count.get(f, 0) for f in files_set)
                    # Total downstream references (other files + occurrences beyond the declaration line)
                    occ = max(0, token_occ.get(tok, 0) - 1)
                    megas[i]["downstream_files"] = len(other_files)
                    megas[i]["downstream_corollaries"] = cor_total
                    megas[i]["downstream_refs"] = len(other_files) + cor_total + min(occ, 200)
        finally:
            pat_file.unlink(missing_ok=True)

    # Also check cross-repo references in gigalean_decls_full.db if present (fast FTS5 lookup for top megatheorems)
    total_cor_db = 0
    if decls_full_db and decls_full_db.is_file():
        try:
            con = sqlite3.connect(str(decls_full_db))
            total_cor_db = con.execute("SELECT count(*) FROM decls_fts WHERE attrs MATCH 'megatheorem'").fetchone()[0]
            con.close()
        except Exception:
            total_cor_db = 0

    for m in megas:
        d_files = m["downstream_files"]
        d_cor = m["downstream_corollaries"]
        doc_bonus = 2.5 if m["doc"] else 0.0
        landmark_bonus = 4.5 if _LANDMARK_RE.search(m["name"] + " " + m["path"] + " " + m["doc"]) else 0.0
        sig_concise_bonus = 1.5 if 20 <= len(m["type_sig"]) <= 280 else 0.0
        # Smooth, non-saturating impact score in [45, 99.5] driven primarily by real downstream fan-out
        score = 46.0 + 7.2 * math.log1p(d_cor) + 6.8 * math.log1p(d_files) + 1.4 * math.log1p(m["downstream_refs"]) + doc_bonus + landmark_bonus + sig_concise_bonus
        m["impact_score"] = round(min(99.5, score), 1)
        if d_cor > 0 and d_files > 0:
            m["impact_reason"] = f"Unlocks {d_cor} @[megatheorem_corollary] uses across {d_files + 1} PaperLib files"
        elif d_cor > 0:
            m["impact_reason"] = f"Backs {d_cor} @[megatheorem_corollary] theorems in PaperLib"
        elif d_files > 0:
            m["impact_reason"] = f"Referenced across {d_files} downstream PaperLib modules"
        else:
            m["impact_reason"] = "Canonical PaperLib @[megatheorem] missing-pillar axiom"
        m["vbm_ref"] = f"{repo_name}:{m['path']}@{head_sha}#L{m['line']}"

    megas.sort(key=lambda x: (-x["impact_score"], -x["downstream_corollaries"], -x["downstream_files"], x["name"]))
    return megas, {
        "megatheorem_count": len(megas),
        "paperlib_corollaries_indexed": total_cor_db,
        "paperlib_head_sha": head_sha,
    }


def extract_decls_sorrys_and_axioms(
    decls_db: Path,
    repos_meta: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Extract high-impact `sorry` theorems/lemmas and blueprint `axiom`s from decls SQLite DB."""
    if not decls_db.is_file():
        return [], [], {"corpus_sorry_total": 0, "corpus_axiom_total": 0}

    con = sqlite3.connect(str(decls_db))
    repo_shas = {r[0]: r[1] for r in con.execute("SELECT repo, head_sha FROM repo_state")}
    total_sorrys_db = con.execute(
        "SELECT count(*) FROM decls_fts_content WHERE c10 = 0 AND c1 IN ('theorem', 'lemma')"
    ).fetchone()[0]
    total_axioms_db = con.execute("SELECT count(*) FROM decls_fts_content WHERE c1 = 'axiom'").fetchone()[0]

    # Collect candidate sorrys and axioms from flagship repos
    raw_sorrys: dict[str, list[dict[str, Any]]] = defaultdict(list)
    raw_axioms: dict[str, list[dict[str, Any]]] = defaultdict(list)

    flagship_set = set(FLAGSHIP_REPO_META.keys())

    # Scan sorry_free = 0 theorems/lemmas (fast: only ~41k rows in gigalean_decls.db!)
    for row in con.execute(
        "SELECT c0, c1, c2, c3, c5, c6, c7, c8, c9, c11 FROM decls_fts_content "
        "WHERE c10 = 0 AND c1 IN ('theorem', 'lemma')"
    ):
        name, kind, type_sig, conclusion, doc, repo, path, domain, line, attrs = row
        if repo not in flagship_set:
            continue
        if _NOISE_PATH_RE.search(path or "") or _NOISE_NAME_RE.search(name or ""):
            continue
        sig = (type_sig or "").strip()
        if len(sig) < 12 or sig in {": True", ": False", ": P", ": Prop"}:
            continue
        short_name = (name or "").split(".")[-1]
        if len(short_name) < 4:
            continue
        raw_sorrys[repo].append(
            {
                "name": name,
                "short_name": short_name,
                "decl_kind": kind,
                "type_sig": sig[:460],
                "conclusion": (conclusion or "")[:240],
                "doc": (doc or "").strip()[:360],
                "repo": repo,
                "path": path,
                "domain": domain or classify_file(repos_meta.get(repo) or {"full_name": repo}, path)[0],
                "line": int(line or 1),
                "attrs": [a for a in (attrs or "").split() if a],
            }
        )

    # Scan axioms across flagship repos
    for row in con.execute(
        "SELECT c0, c1, c2, c3, c5, c6, c7, c8, c9, c11 FROM decls_fts_content WHERE c1 = 'axiom'"
    ):
        name, kind, type_sig, conclusion, doc, repo, path, domain, line, attrs = row
        if repo not in flagship_set:
            continue
        if FLAGSHIP_REPO_META[repo]["cap_axiom"] <= 0:
            continue
        if _NOISE_PATH_RE.search(path or "") or _NOISE_NAME_RE.search(name or ""):
            continue
        sig = (type_sig or "").strip()
        if len(sig) < 10 or sig in {": True", ": False", ": P", ": Prop", ": Nat", ": Type"}:
            continue
        short_name = (name or "").split(".")[-1]
        if len(short_name) < 4:
            continue
        raw_axioms[repo].append(
            {
                "name": name,
                "short_name": short_name,
                "decl_kind": "axiom",
                "type_sig": sig[:460],
                "conclusion": (conclusion or "")[:240],
                "doc": (doc or "").strip()[:360],
                "repo": repo,
                "path": path,
                "domain": domain or classify_file(repos_meta.get(repo) or {"full_name": repo}, path)[0],
                "line": int(line or 1),
                "attrs": [a for a in (attrs or "").split() if a],
            }
        )

    # Pre-rank candidates per repo before doing FTS5 downstream reference lookups (so lookups are fast!)
    def _pre_score(it: dict[str, Any]) -> float:
        s = 0.0
        if it["doc"]:
            s += 15.0 + min(10.0, len(it["doc"]) / 40.0)
        if _LANDMARK_RE.search(it["name"] + " " + it["path"] + " " + it["doc"]):
            s += 22.0
        if "Millennium" in it["path"] or "Assumptions" in it["path"] or "Main" in it["path"]:
            s += 18.0
        if any("open" in a or "research" in a or "category" in a for a in it["attrs"]):
            s += 8.0
        if 25 <= len(it["type_sig"]) <= 260:
            s += 6.0
        if it["decl_kind"] == "theorem":
            s += 3.0
        return s

    def _count_downstream_fts(full_name: str, short_name: str, repo: str) -> int:
        # Avoid matching generic identifiers like `finite`, `trans`, `upper`
        sn_clean = re.sub(r"[^A-Za-z0-9_]", "", short_name)
        if sn_clean.lower() in _GENERIC_SHORT_NAMES or len(sn_clean) < 8:
            # Try the qualified name (last 2 components) if informative
            parts = [p for p in full_name.split(".") if p]
            if len(parts) >= 2:
                cand = f"{parts[-2]}.{parts[-1]}"
                if len(cand) < 12 or parts[-2].lower() in {"variants", "basic", "defs"}:
                    return 0
                query_tok = cand
            else:
                return 0
        else:
            query_tok = sn_clean
        try:
            # Restrict downstream reference search to the same repository for precision
            row = con.execute(
                "SELECT count(*) FROM decls_fts WHERE decls_fts MATCH ?",
                (f'repo:"{repo}" "{query_tok}"',),
            ).fetchone()
            return max(0, int(row[0] or 0) - 1)
        except Exception:
            return 0

    def _finalize(raw_map: dict[str, list[dict[str, Any]]], kind_label: str, cap_key: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for repo, items in raw_map.items():
            cfg = FLAGSHIP_REPO_META[repo]
            cap = int(cfg[cap_key])
            if cap <= 0 or not items:
                continue
            # Sort by pre-score and inspect top `cap * 4` via FTS5 for exact cross-references
            items.sort(key=lambda x: (-_pre_score(x), len(x["type_sig"]), x["name"]))
            pool = items[: max(cap * 4, 40)]
            sha = repo_shas.get(repo) or (repos_meta.get(repo) or {}).get("head_sha") or "main"
            tier = (repos_meta.get(repo) or {}).get("tier") or "conjectures-blueprints"
            scored_pool: list[dict[str, Any]] = []
            seen_names: set[str] = set()
            for it in pool:
                if it["name"] in seen_names:
                    continue
                seen_names.add(it["name"])
                refs = _count_downstream_fts(it["name"], it["short_name"], repo)
                is_landmark = bool(_LANDMARK_RE.search(it["name"] + " " + it["path"] + " " + it["doc"]))
                base = 46.0 if kind_label == "axiom" else 40.0
                score = (
                    base
                    + cfg["boost"]
                    + 6.5 * math.log1p(refs)
                    + (3.5 if it["doc"] else 0.0)
                    + (6.5 if is_landmark else 0.0)
                    + (5.5 if ("Millennium" in it["path"] or "Assumptions" in it["path"]) else 0.0)
                    + (2.0 if 20 <= len(it["type_sig"]) <= 280 else 0.0)
                )
                score = round(min(96.5, score), 1)
                if kind_label == "axiom":
                    if refs > 0:
                        reason = f"Custom axiom in {cfg['label']} referenced by {refs} indexed declarations"
                    else:
                        reason = f"Unproved external assumption in {cfg['label']} ({Path(it['path']).name})"
                else:
                    if refs > 0:
                        reason = f"Open sorry in {cfg['label']} referenced by {refs} indexed declarations"
                    elif "Millennium" in it["path"]:
                        reason = f"Formalized Clay Millennium Problem statement in {cfg['label']}"
                    else:
                        reason = f"Open sorry in {cfg['label']} ({Path(it['path']).name})"

                scored_pool.append(
                    {
                        "id": f"{kind_label}:{repo}:{it['path']}:{it['line']}:{it['name']}",
                        "kind": kind_label,
                        "decl_kind": it["decl_kind"],
                        "name": it["name"],
                        "short_name": it["short_name"],
                        "repo": repo,
                        "path": it["path"],
                        "line": it["line"],
                        "head_sha": sha,
                        "url": f"{github_blob_url(repo, sha, it['path'])}#L{it['line']}",
                        "domain": it["domain"],
                        "subarea": Path(it["path"]).parent.name or "general",
                        "tier": tier,
                        "attributes": it["attrs"][:5],
                        "type_sig": it["type_sig"],
                        "doc": it["doc"],
                        "downstream_files": 0,
                        "downstream_corollaries": 0,
                        "downstream_refs": refs,
                        "impact_score": score,
                        "impact_reason": reason,
                        "vbm_ref": f"{repo}:{it['path']}@{sha}#L{it['line']}",
                    }
                )
            scored_pool.sort(key=lambda x: (-x["impact_score"], -x["downstream_refs"], x["name"]))
            out.extend(scored_pool[:cap])
        out.sort(key=lambda x: (-x["impact_score"], -x["downstream_refs"], x["name"]))
        return out

    sorrys = _finalize(raw_sorrys, "sorry", "cap_sorry")
    axioms = _finalize(raw_axioms, "axiom", "cap_axiom")
    con.close()
    return sorrys, axioms, {
        "corpus_sorry_total": int(total_sorrys_db),
        "corpus_axiom_total": int(total_axioms_db),
    }


_DECL_SCAN_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?:@\[[^\]]*\]\s*)*"
    r"(?:(?:public|private|protected|noncomputable|unsafe|partial|local|scoped)\s+)*"
    r"(?P<kind>theorem|lemma|axiom)\s+(?P<name>[A-Za-z_][A-Za-z0-9_'.]*)"
)
_SORRY_BODY_RE = re.compile(r"\b(?:sorry|admit)\b")


def extract_repo_dir_sorrys_and_axioms(
    repo_dir: Path,
    repo_name: str,
    *,
    head_sha: str | None = None,
    repos_meta: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Scan a checked-out Lean 4 repository directly for leaderboard `sorry` and `axiom` targets.

    Enables incremental leaderboard updates for CSLib / CS-verification repositories without
    requiring a full rebuild of `gigalean_decls.db` or PaperLib.
    """
    repo_dir = Path(repo_dir).resolve()
    if not repo_dir.is_dir():
        return [], []

    sha = (head_sha or "").strip()
    if not sha and (repo_dir / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                sha = proc.stdout.strip()
        except Exception:
            pass
    if not sha:
        sha = ((repos_meta or {}).get(repo_name) or {}).get("head_sha") or "main"

    cfg = FLAGSHIP_REPO_META.get(
        repo_name,
        {"boost": 11.0, "cap_sorry": 12, "cap_axiom": 5, "label": repo_name},
    )
    repo_info = (repos_meta or {}).get(repo_name) or {"full_name": repo_name}
    tier = repo_info.get("tier") or "core-foundation"

    lean_files = sorted(
        p for p in repo_dir.rglob("*.lean")
        if ".lake" not in p.relative_to(repo_dir).parts and ".git" not in p.relative_to(repo_dir).parts
    )
    file_texts: dict[str, str] = {}
    raw_sorrys: list[dict[str, Any]] = []
    raw_axioms: list[dict[str, Any]] = []

    for fp in lean_files:
        rel_path = fp.relative_to(repo_dir).as_posix()
        if _NOISE_PATH_RE.search(rel_path):
            continue
        text = fp.read_text(encoding="utf-8", errors="ignore")
        file_texts[rel_path] = text
        lines = text.splitlines()
        in_block = _strip_comments_mask(lines)
        ns_stack: list[tuple[str, str]] = []

        for idx, line in enumerate(lines):
            if in_block[idx]:
                continue
            st = line.strip()
            if not st or st.startswith("--") or st.startswith("/-"):
                continue
            m_open = _NS_OPEN_RE.match(line)
            if m_open:
                kw = "namespace" if "namespace" in line.split()[0:2] else "section"
                ns_stack.append((kw, m_open.group(1)))
                continue
            m_end = _NS_END_RE.match(line)
            if m_end and ns_stack:
                ns_stack.pop()
                continue

            m = _DECL_SCAN_RE.match(line)
            if not m:
                continue
            dkind = m.group("kind")
            short_name = m.group("name").rstrip(".")
            if len(short_name) < 4 or _NOISE_NAME_RE.search(short_name):
                continue

            # Gather declaration span until the next top-level declaration or EOF (bounded)
            end_idx = min(len(lines), idx + 80)
            for k in range(idx + 1, end_idx):
                if in_block[k]:
                    continue
                if _DECL_SCAN_RE.match(lines[k]) or lines[k].startswith(("def ", "structure ", "inductive ", "class ", "instance ", "end ")):
                    end_idx = k
                    break
            block_lines = [
                re.sub(r"--.*$", "", lines[k])
                for k in range(idx, end_idx)
                if not in_block[k]
            ]
            block_text = "\n".join(block_lines)
            if dkind in ("theorem", "lemma") and not _SORRY_BODY_RE.search(block_text):
                continue

            sig = _extract_megatheorem_sig(lines, idx, line[m.end() :])
            if ":" not in sig or len(sig) < 10:
                continue
            ns_prefix = ".".join(n for kw, n in ns_stack if kw == "namespace")
            full_name = f"{ns_prefix}.{short_name}" if ns_prefix and not short_name.startswith(ns_prefix + ".") else short_name
            if _NOISE_NAME_RE.search(full_name):
                continue

            doc = _extract_doc_above(lines, idx)
            dom, subarea, _, _ = classify_file(repo_info, rel_path)
            item = {
                "name": full_name,
                "short_name": short_name.split(".")[-1],
                "decl_kind": dkind,
                "type_sig": sig[:460],
                "doc": doc,
                "repo": repo_name,
                "path": rel_path,
                "domain": dom,
                "subarea": subarea or (Path(rel_path).parent.name or "general"),
                "line": idx + 1,
                "attrs": [],
            }
            if dkind == "axiom":
                raw_axioms.append(item)
            else:
                raw_sorrys.append(item)

    def _finalize_scanned(items: list[dict[str, Any]], kind_label: str, cap_key: str) -> list[dict[str, Any]]:
        cap = int(cfg.get(cap_key, 0))
        if cap <= 0 or not items:
            return []
        scored: list[dict[str, Any]] = []
        seen: set[str] = set()
        for it in items:
            if it["name"] in seen:
                continue
            seen.add(it["name"])
            sn = it["short_name"]
            refs = 0
            if len(sn) >= 6 and sn.lower() not in _GENERIC_SHORT_NAMES:
                pat = re.compile(rf"\b{re.escape(sn)}\b")
                for fpath, ftext in file_texts.items():
                    c = len(pat.findall(ftext))
                    if fpath == it["path"]:
                        c = max(0, c - 1)
                    refs += c
            is_landmark = bool(_LANDMARK_RE.search(it["name"] + " " + it["path"] + " " + it["doc"]))
            base = 46.0 if kind_label == "axiom" else 40.0
            score = round(
                min(
                    96.5,
                    base
                    + float(cfg["boost"])
                    + 6.5 * math.log1p(refs)
                    + (3.5 if it["doc"] else 0.0)
                    + (6.5 if is_landmark else 0.0)
                    + (2.0 if 20 <= len(it["type_sig"]) <= 280 else 0.0),
                ),
                1,
            )
            if kind_label == "axiom":
                reason = (
                    f"Custom axiom in {cfg['label']} referenced {refs} times in repository"
                    if refs > 0
                    else f"Unproved external assumption in {cfg['label']} ({Path(it['path']).name})"
                )
            else:
                reason = (
                    f"Open sorry in {cfg['label']} referenced {refs} times in repository"
                    if refs > 0
                    else f"Open sorry in {cfg['label']} ({Path(it['path']).name})"
                )
            scored.append(
                {
                    "id": f"{kind_label}:{repo_name}:{it['path']}:{it['line']}:{it['name']}",
                    "kind": kind_label,
                    "decl_kind": it["decl_kind"],
                    "name": it["name"],
                    "short_name": sn,
                    "repo": repo_name,
                    "path": it["path"],
                    "line": it["line"],
                    "head_sha": sha,
                    "url": f"{github_blob_url(repo_name, sha, it['path'])}#L{it['line']}",
                    "domain": it["domain"],
                    "subarea": it["subarea"],
                    "tier": tier,
                    "attributes": it["attrs"],
                    "type_sig": it["type_sig"],
                    "doc": it["doc"],
                    "downstream_files": 0,
                    "downstream_corollaries": 0,
                    "downstream_refs": refs,
                    "impact_score": score,
                    "impact_reason": reason,
                    "vbm_ref": f"{repo_name}:{it['path']}@{sha}#L{it['line']}",
                }
            )
        scored.sort(key=lambda x: (-x["impact_score"], -x["downstream_refs"], x["name"]))
        return scored[:cap]

    return (
        _finalize_scanned(raw_sorrys, "sorry", "cap_sorry"),
        _finalize_scanned(raw_axioms, "axiom", "cap_axiom"),
    )


def build_leaderboard(
    repo_root: Path,
    *,
    paperlib_dir: Path | None = None,
    decls_db: Path | None = None,
    decls_full_db: Path | None = None,
    extra_repo_dirs: dict[str, Path] | None = None,
    merge_existing_entries: list[dict[str, Any]] | None = None,
    max_megatheorems: int = 220,
) -> dict[str, Any]:
    """Build the complete Missing Lemma / Megatheorem Leaderboard JSON document."""
    repos_doc = read_json(repo_root / "api" / "repos.json") or {}
    repos_meta = {r["full_name"]: r for r in repos_doc.get("repositories", [])}
    taxonomy = read_json(repo_root / "api" / "taxonomy.json") or {}
    domain_labels = {d["slug"]: d["label"] for d in taxonomy.get("domains", [])}

    # Resolve PaperLib SHA
    paperlib_sha = (repos_meta.get("google-deepmind/formal-papers") or {}).get("head_sha") or "main"
    if paperlib_dir and (paperlib_dir / ".git").exists():
        p = subprocess.run(["git", "-C", str(paperlib_dir), "rev-parse", "HEAD"], capture_output=True, text=True)
        if p.returncode == 0 and p.stdout.strip():
            paperlib_sha = p.stdout.strip()

    mega_entries: list[dict[str, Any]] = []
    mega_meta: dict[str, Any] = {"megatheorem_count": 0, "paperlib_corollaries_indexed": 0}
    if paperlib_dir and paperlib_dir.is_dir():
        mega_entries, mega_meta = extract_paperlib_megatheorems(
            paperlib_dir,
            head_sha=paperlib_sha,
            decls_full_db=decls_full_db,
        )

    db_path = decls_db or (repo_root / ".cache" / "gigalean_decls.db")
    sorry_entries, axiom_entries, db_meta = extract_decls_sorrys_and_axioms(db_path, repos_meta)

    scanned_repos: set[str] = set()
    extra_entries: list[dict[str, Any]] = []
    for rname, rdir in (extra_repo_dirs or {}).items():
        s_list, a_list = extract_repo_dir_sorrys_and_axioms(rdir, rname, repos_meta=repos_meta)
        extra_entries.extend(s_list + a_list)
        scanned_repos.add(rname)

    if scanned_repos:
        sorry_entries = [e for e in sorry_entries if e.get("repo") not in scanned_repos]
        axiom_entries = [e for e in axiom_entries if e.get("repo") not in scanned_repos]

    base_entries: list[dict[str, Any]] = []
    if merge_existing_entries:
        replaced_repos = scanned_repos | {e["repo"] for e in mega_entries + sorry_entries + axiom_entries}
        base_entries = [dict(e) for e in merge_existing_entries if e.get("repo") not in replaced_repos]

    combined = base_entries + mega_entries[:max_megatheorems] + sorry_entries + axiom_entries + extra_entries
    deduped: list[dict[str, Any]] = []
    seen_entry_ids: set[str] = set()
    for e in combined:
        eid = str(e.get("id") or "")
        if eid and eid in seen_entry_ids:
            continue
        if eid:
            seen_entry_ids.add(eid)
        deduped.append(e)
    all_entries = deduped
    all_entries.sort(
        key=lambda x: (
            -x["impact_score"],
            -(x["downstream_corollaries"] + x["downstream_files"] + x["downstream_refs"]),
            x["name"],
        )
    )
    for idx, entry in enumerate(all_entries, 1):
        entry["rank"] = idx
        entry["domain_label"] = domain_labels.get(entry["domain"], entry["domain"].replace("-", " ").title())

    # Aggregations by repo and domain
    repo_agg: dict[str, dict[str, Any]] = {}
    dom_agg: dict[str, dict[str, Any]] = {}
    for e in all_entries:
        r = e["repo"]
        if r not in repo_agg:
            repo_agg[r] = {
                "repo": r,
                "label": (FLAGSHIP_REPO_META.get(r) or {}).get("label", r),
                "entries": 0,
                "megatheorems": 0,
                "sorrys": 0,
                "axioms": 0,
                "downstream_corollaries": 0,
                "downstream_refs": 0,
            }
        ra = repo_agg[r]
        ra["entries"] += 1
        if e["kind"] == "megatheorem":
            ra["megatheorems"] += 1
        elif e["kind"] == "sorry":
            ra["sorrys"] += 1
        else:
            ra["axioms"] += 1
        ra["downstream_corollaries"] += int(e.get("downstream_corollaries", 0))
        ra["downstream_refs"] += int(e.get("downstream_refs", 0))

        d = e["domain"]
        if d not in dom_agg:
            dom_agg[d] = {
                "domain": d,
                "label": e["domain_label"],
                "entries": 0,
                "megatheorems": 0,
                "sorrys": 0,
                "axioms": 0,
                "downstream_refs": 0,
            }
        da = dom_agg[d]
        da["entries"] += 1
        if e["kind"] == "megatheorem":
            da["megatheorems"] += 1
        elif e["kind"] == "sorry":
            da["sorrys"] += 1
        else:
            da["axioms"] += 1
        da["downstream_refs"] += int(e.get("downstream_refs", 0))

    repos_list = sorted(repo_agg.values(), key=lambda x: (-x["entries"], -x["downstream_refs"], x["repo"]))
    domains_list = sorted(dom_agg.values(), key=lambda x: (-x["entries"], -x["downstream_refs"], x["domain"]))

    doc = {
        "generated_at_utc": utcnow_iso(),
        "methodology": (
            "Ranked by downstream fan-out (dependent @[megatheorem_corollary] theorems, citing PaperLib files, "
            "and cross-declaration references in GigaLean's FTS5 declaration index) combined with blueprint pillar "
            "status and signature completeness. Excludes compiler tests, benchmarks, and trivial placeholders."
        ),
        "summary": {
            "total_entries": len(all_entries),
            "megatheorem_count": sum(1 for e in all_entries if e["kind"] == "megatheorem"),
            "sorry_count": sum(1 for e in all_entries if e["kind"] == "sorry"),
            "axiom_count": sum(1 for e in all_entries if e["kind"] == "axiom"),
            "total_downstream_corollaries": sum(int(e.get("downstream_corollaries", 0)) for e in all_entries),
            "paperlib_corollaries_indexed": int(mega_meta.get("paperlib_corollaries_indexed", 0)),
            "total_downstream_refs": sum(int(e.get("downstream_refs", 0)) for e in all_entries),
            "repos_represented": len(repos_list),
            "domains_represented": len(domains_list),
            "corpus_sorry_total": int(db_meta.get("corpus_sorry_total", 0)),
            "corpus_axiom_total": int(db_meta.get("corpus_axiom_total", 0)),
        },
        "repos": repos_list,
        "domains": domains_list,
        "entries": all_entries,
    }
    return doc


def main() -> None:
    parser = argparse.ArgumentParser(description="Build GigaLean Missing Lemma / Megatheorem Leaderboard.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--paperlib-dir", type=Path, default=Path("/tmp/paperlib-scan"))
    parser.add_argument("--decls-db", type=Path, default=None)
    parser.add_argument("--decls-full-db", type=Path, default=None)
    parser.add_argument(
        "--scan-repo",
        action="append",
        default=[],
        help="Optional repo_name=/path/to/checkout entries to scan directly for sorry/axiom targets.",
    )
    parser.add_argument(
        "--merge-existing",
        action="store_true",
        help="Preserve existing leaderboard entries for repos not rebuilt in this invocation.",
    )
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    root = args.root.resolve()
    decls_db = args.decls_db or (root / ".cache" / "gigalean_decls.db")
    decls_full_db = args.decls_full_db or (root / ".cache" / "gigalean_decls_full.db")
    out_path = args.out or (root / "api" / "leaderboard.json")

    extra_repo_dirs: dict[str, Path] = {}
    for spec in args.scan_repo or []:
        if "=" not in spec:
            parser.error(f"--scan-repo expects OWNER/REPO=/path/to/checkout, got: {spec!r}")
        rname, rpath = spec.split("=", 1)
        if not rname.strip() or not rpath.strip():
            parser.error(f"--scan-repo expects non-empty OWNER/REPO=/path/to/checkout, got: {spec!r}")
        extra_repo_dirs[rname.strip()] = Path(rpath.strip()).expanduser().resolve()

    existing_entries: list[dict[str, Any]] | None = None
    if args.merge_existing and out_path.is_file():
        existing_doc = read_json(out_path) or {}
        existing_entries = list(existing_doc.get("entries") or [])

    doc = build_leaderboard(
        root,
        paperlib_dir=args.paperlib_dir if args.paperlib_dir.exists() else None,
        decls_db=decls_db,
        decls_full_db=decls_full_db if decls_full_db.exists() else None,
        extra_repo_dirs=extra_repo_dirs or None,
        merge_existing_entries=existing_entries,
    )
    write_json(out_path, doc)

    s = doc["summary"]
    print(f"Wrote {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
    print(
        f"Entries: {s['total_entries']} "
        f"(megatheorems={s['megatheorem_count']}, sorrys={s['sorry_count']}, axioms={s['axiom_count']}) "
        f"across {s['repos_represented']} repos & {s['domains_represented']} domains"
    )
    print(f"Top 15 leaderboard targets:")
    for e in doc["entries"][:15]:
        print(
            f"  #{e['rank']:3d} [{e['kind']:11s}] score={e['impact_score']:5.1f} "
            f"cor={e['downstream_corollaries']:3d} files={e['downstream_files']:2d} refs={e['downstream_refs']:4d}  "
            f"{e['repo']} :: {e['name']}"
        )


if __name__ == "__main__":
    main()
