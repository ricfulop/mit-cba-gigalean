"""Declaration-level canonical fingerprinting, deduplication, and corpus concentration metrics.

Addresses two structural limitations in corpus counting and search:
1. Repository concentration: a small number of very large repositories dominate raw file
   and declaration totals. `compute_concentration_stats` reports exact Lorenz/Gini,
   Herfindahl-Hirschman Index (HHI), effective repository count (`1 / HHI`), and top-k shares.
2. Declaration duplication: copy-pasted lemmas across generated variants inside one repository
   and cross-repository mirrors/aggregators inflate raw totals and crowd top-k search slots.
   `canonicalize_signature` + `decl_sig_fingerprint` / `decl_name_sig_fingerprint` produce
   alpha-normalized, notation-normalized 64-bit fingerprints for index-time auditing and
   search-time result collapsing with canonical provenance ranking.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import Any

# Surface ASCII -> Unicode operator normalization (kept aligned with loogle_engine)
_ASCII_TO_UNICODE_OPS: tuple[tuple[str, str], ...] = (
    ("<->", "↔"),
    ("->", "→"),
    ("<-", "←"),
    ("<=", "≤"),
    (">=", "≥"),
    ("!=", "≠"),
    ("/\\", "∧"),
    ("\\/", "∨"),
)

# Lean 4 surface notation aliases -> canonical Mathlib / Lean core constant names.
# Applied cleanly at token boundaries so `ℕ` and `Nat`, `ℝ` and `Real`, `¬` and `Not`, etc.
# map to the same canonical representation for both fingerprinting and type search matching.
LEAN_ALIAS_MAP: dict[str, str] = {
    "ℕ": "Nat",
    "ℤ": "Int",
    "ℚ": "Rat",
    "ℝ": "Real",
    "ℂ": "Complex",
    "×": "Prod",
    "¬": "Not",
    "∘": "Function.comp",
    "∑": "Finset.sum",
    "∏": "Finset.prod",
    "∅": "EmptyCollection.emptyCollection",
    "⊤": "Top.top",
    "⊥": "Bot.bot",
}

# Bidirectional alias groups for query expansion and matching
LEAN_ALIAS_GROUPS: tuple[tuple[str, ...], ...] = (
    ("ℕ", "Nat"),
    ("ℤ", "Int"),
    ("ℚ", "Rat"),
    ("ℝ", "Real"),
    ("ℂ", "Complex"),
    ("×", "Prod"),
    ("¬", "Not"),
    ("∘", "Function.comp"),
    ("∑", "Finset.sum"),
    ("∏", "Finset.prod"),
    ("∈", "Membership.mem"),
    ("⊆", "HasSubset.Subset"),
    ("↔", "Iff"),
    ("∧", "And"),
    ("∨", "Or"),
)

_UNICODE_ALIAS_RE = re.compile("|".join(re.escape(k) for k in sorted(LEAN_ALIAS_MAP, key=len, reverse=True)))
_BINDER_GROUP_RE = re.compile(r"([(\[{⦃])([^()\[\]{}⦃⦄:]+?)\s*:\s*([^()\[\]{}⦃⦄]+?)([)\]\}⦄])")
_QUANT_BINDER_RE = re.compile(r"([∀∃])\s*([^,:.()\[\]{}]+?)(?:\s*:\s*([^,]+?))?\s*,")
_IDENT_TOKEN_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_']*\b")

_TRUST_RANK: dict[str, int] = {
    "verified_core": 0,
    "curated": 1,
    "community": 2,
}

_CORE_REPOS: frozenset[str] = frozenset(
    {
        "leanprover-community/mathlib4",
        "leanprover/lean4",
        "leanprover-community/batteries",
        "leanprover-community/aesop",
        "leanprover-community/qq",
        "leanprover-community/importgraph",
        "leanprover-community/proofwidgets4",
        "leanprover/cslib",
    }
)


def normalize_lean_aliases(expr: str) -> str:
    """Normalize ASCII operators, quantifiers, and common Lean Unicode type/notation aliases."""
    out = str(expr or "")
    if not out:
        return ""
    for a, u in _ASCII_TO_UNICODE_OPS:
        out = out.replace(a, u)
    out = re.sub(r"\bforall\b", "∀", out)
    out = re.sub(r"\bexists\b", "∃", out)

    def _sub_alias(m: re.Match[str]) -> str:
        rep = LEAN_ALIAS_MAP[m.group(0)]
        return f" {rep} "

    out = _UNICODE_ALIAS_RE.sub(_sub_alias, out)
    out = re.sub(r"\s+", " ", out).strip()
    return out


def _extract_leading_binder_vars(sig: str) -> tuple[list[str], str]:
    """Collect binder variable names from leading `(x y : T)`, `{α : Type}`, `∀ x : T, ...`."""
    bound: list[str] = []
    seen: set[str] = set()

    def _add_vars(raw_vars: str) -> None:
        for tok in raw_vars.strip().split():
            clean = tok.strip("()[]{}")
            if (
                clean
                and clean != "_"
                and re.fullmatch(r"[A-Za-z_α-ωΑ-Ω][A-Za-z0-9_'α-ωΑ-Ω]*", clean)
                and clean not in {"fun", "let", "in", "Type", "Prop", "Sort"}
                and clean not in seen
            ):
                seen.add(clean)
                bound.append(clean)

    # Scan prefix before top-level `:` (the declaration binders)
    depth = 0
    colon_idx = -1
    for i, ch in enumerate(sig):
        if ch in "([{⦃":
            depth += 1
        elif ch in ")]}⦄" and depth > 0:
            depth -= 1
        elif depth == 0 and ch == ":":
            nxt = sig[i + 1 : i + 2]
            prv = sig[i - 1 : i]
            if nxt not in ("=", ":") and prv != ":":
                colon_idx = i
                break

    prefix = sig[:colon_idx] if colon_idx >= 0 else ""
    body = sig[colon_idx + 1 :].strip() if colon_idx >= 0 else sig

    for m in _BINDER_GROUP_RE.finditer(prefix):
        lhs = m.group(2).strip()
        # Instance binders like `[Ring α]` have no variable names on LHS of `:`
        if m.group(1) == "[" and ":" not in m.group(0):
            continue
        _add_vars(lhs)

    for m in _QUANT_BINDER_RE.finditer(body):
        _add_vars(m.group(2))

    # Rebuild normalized prefix with binder variable names erased to positional slots
    norm_prefix = _BINDER_GROUP_RE.sub(
        lambda m: f"{m.group(1)}_ : {m.group(3).strip()}{m.group(4)}"
        if m.group(1) != "["
        else f"[{m.group(3).strip()}]",
        prefix,
    )
    return bound, (f"{norm_prefix.strip()} : {body}" if norm_prefix.strip() else body)


def canonicalize_signature(type_sig: str, conclusion: str = "") -> str:
    """Alpha- and notation-normalize a Lean declaration signature for deduplication.

    Examples:
      `(a b : ℕ) : a + b = b + a` and `(m n : Nat) : m + n = n + m`
      both canonicalize to `(_ : Nat) : _v0 + _v1 = _v1 + _v0`.
    """
    raw = (type_sig or "").strip() or (conclusion or "").strip()
    if not raw:
        return ""
    norm = normalize_lean_aliases(raw)
    bound_vars, canonical = _extract_leading_binder_vars(norm)
    if bound_vars:
        # Replace bound variable names consistently with positional `_v0`, `_v1`, ...
        # Avoid touching qualified paths like `.x` or `Foo.x`.
        mapping = {var: f"_v{idx}" for idx, var in enumerate(bound_vars)}
        pat = re.compile(
            r"(?<![A-Za-z0-9_.'])(" + "|".join(re.escape(v) for v in sorted(mapping, key=len, reverse=True)) + r")(?![A-Za-z0-9_'])"
        )
        canonical = pat.sub(lambda m: mapping[m.group(1)], canonical)
    canonical = re.sub(r"\s+", " ", canonical).strip()
    return canonical


def decl_sig_fingerprint(kind: str, type_sig: str, conclusion: str = "") -> str:
    """Deterministic 64-bit hex fingerprint of a declaration's alpha-normalized mathematical statement."""
    canon = canonicalize_signature(type_sig, conclusion)
    if not canon:
        return ""
    payload = f"{(kind or 'theorem').strip().lower()}|{canon}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def decl_name_sig_fingerprint(name: str, kind: str, type_sig: str, conclusion: str = "") -> str:
    """Deterministic 64-bit hex fingerprint combining short declaration name + canonical signature.

    Safe for search-time result collapsing: collapses identical theorems copied across
    repositories or intra-repo variant files while preserving distinct theorems that happen
    to share a short conclusion (e.g. `True` or `0 ≤ _`).
    """
    short = (name or "").rstrip(".").rsplit(".", 1)[-1].strip()
    canon = canonicalize_signature(type_sig, conclusion)
    k = (kind or "theorem").strip().lower()
    if not canon:
        payload = f"{short}|{k}|{(type_sig or '').strip()}|{(conclusion or '').strip()}"
    else:
        payload = f"{short}|{k}|{canon}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def compute_concentration_stats(
    counts_by_repo: Mapping[str, int],
    *,
    top_ks: Sequence[int] = (1, 5, 10, 25, 50, 100),
    top_list_limit: int = 15,
) -> dict[str, Any]:
    """Compute exact corpus concentration metrics (Gini, HHI, effective repo count, top-k shares)."""
    positive: list[tuple[str, int]] = [
        (str(repo), int(cnt)) for repo, cnt in counts_by_repo.items() if int(cnt or 0) > 0
    ]
    n = len(positive)
    total = sum(cnt for _, cnt in positive)
    if n == 0 or total <= 0:
        return {
            "total": 0,
            "repo_count": 0,
            "non_empty_repos": 0,
            "gini": 0.0,
            "hhi": 0.0,
            "effective_repo_count": 0.0,
            "mean": 0.0,
            "median": 0.0,
            "p90": 0,
            "p99": 0,
            "top_k_shares": {f"top_{k}": 0.0 for k in top_ks},
            "top_repos": [],
        }

    desc = sorted(positive, key=lambda kv: (-kv[1], kv[0]))
    asc_vals = sorted(cnt for _, cnt in positive)

    # Exact Gini coefficient: G = (2 * sum_{i=1..n} i * x_i) / (n * sum x_i) - (n + 1) / n
    weighted_sum = sum((idx + 1) * val for idx, val in enumerate(asc_vals))
    gini = max(0.0, min(1.0, (2.0 * weighted_sum) / (n * total) - (n + 1.0) / n))

    # Herfindahl-Hirschman Index & effective number of repositories (1 / HHI)
    hhi = sum((val / total) ** 2 for val in asc_vals)
    effective_repos = (1.0 / hhi) if hhi > 0 else 0.0

    def _pct(p: float) -> int:
        idx = min(n - 1, max(0, int(round(p / 100.0 * (n - 1)))))
        return int(asc_vals[idx])

    mid = n // 2
    median = float(asc_vals[mid]) if n % 2 == 1 else (asc_vals[mid - 1] + asc_vals[mid]) / 2.0

    top_k_shares: dict[str, float] = {}
    for k in top_ks:
        s = sum(cnt for _, cnt in desc[:k])
        top_k_shares[f"top_{k}"] = round(s / total, 6)

    top_repos = [
        {
            "repo": repo,
            "count": cnt,
            "share": round(cnt / total, 6),
            "share_pct": round(100.0 * cnt / total, 3),
        }
        for repo, cnt in desc[: max(1, int(top_list_limit))]
    ]

    return {
        "total": int(total),
        "repo_count": len(counts_by_repo),
        "non_empty_repos": n,
        "gini": round(gini, 6),
        "hhi": round(hhi, 6),
        "effective_repo_count": round(effective_repos, 2),
        "mean": round(total / n, 2),
        "median": round(median, 2),
        "p90": _pct(90),
        "p99": _pct(99),
        "top_k_shares": top_k_shares,
        "top_repos": top_repos,
    }


def _provenance_rank(
    hit: Mapping[str, Any],
    repo_meta: Mapping[str, Mapping[str, Any]] | None,
    mirror_repos: frozenset[str] | set[str] | None,
) -> tuple[Any, ...]:
    """Rank canonical owner among duplicate declarations: core > curated > community, non-mirror, sorry-free."""
    repo = str(hit.get("repo") or "")
    rm = (repo_meta or {}).get(repo) or {}
    is_core = 0 if (
        repo.lower() in _CORE_REPOS
        or bool(hit.get("is_mathlib_core"))
        or bool(hit.get("is_cslib_core"))
    ) else 1
    tl = str(rm.get("trust_level") or ("verified_core" if is_core == 0 else "community"))
    tl_rank = _TRUST_RANK.get(tl, 2)
    is_mirror = 1 if (mirror_repos and repo in mirror_repos) else 0
    is_private = 1 if hit.get("is_private") else 0
    has_sorry = 0 if hit.get("sorry_free", True) else 1
    not_t0 = 0 if hit.get("t0_verified") else 1
    stars = -int(rm.get("stars") or 0)
    path_depth = str(hit.get("path") or "").count("/")
    return (is_core, tl_rank, is_mirror, is_private, has_sorry, not_t0, stars, path_depth, repo, str(hit.get("path") or ""))


def deduplicate_decl_hits(
    hits: Sequence[dict[str, Any]],
    *,
    repo_meta: Mapping[str, Mapping[str, Any]] | None = None,
    mirror_repos: frozenset[str] | set[str] | None = None,
    max_also_in: int = 5,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Collapse duplicate declaration hits while preserving canonical provenance and rank order.

    Returns `(deduped_hits, stats)` where each returned hit carries:
      - `canonical_sig_hash`: 64-bit canonical signature fingerprint
      - `duplicate_count`: total copies observed among candidates (1 if unique)
      - `also_in`: up to `max_also_in` alternate `{repo, path, line}` copies (when `duplicate_count > 1`)
    """
    if not hits:
        return [], {"raw_candidates": 0, "unique_declarations": 0, "collapsed_duplicates": 0}

    groups: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    order: list[str] = []

    for idx, hit in enumerate(hits):
        sig_hash = decl_sig_fingerprint(
            str(hit.get("kind") or "theorem"),
            str(hit.get("type_sig") or ""),
            str(hit.get("conclusion") or ""),
        )
        key = decl_name_sig_fingerprint(
            str(hit.get("name") or ""),
            str(hit.get("kind") or "theorem"),
            str(hit.get("type_sig") or ""),
            str(hit.get("conclusion") or ""),
        )
        # Preserve distinct visibility (private vs public homonyms) and blank signatures
        priv_tag = "1" if hit.get("is_private") else "0"
        if not sig_hash:
            key = f"raw:{idx}:{priv_tag}:{key}"
        else:
            key = f"{priv_tag}:{key}"
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append((idx, hit))

    deduped: list[dict[str, Any]] = []
    for key in order:
        members = groups[key]
        # Choose canonical owner: prefer higher provenance only when within the same duplicate group.
        # Keep the group at the position of its highest-ranked appearance in the input list.
        if len(members) == 1:
            chosen = dict(members[0][1])
            chosen["canonical_sig_hash"] = decl_sig_fingerprint(
                str(chosen.get("kind") or "theorem"),
                str(chosen.get("type_sig") or ""),
                str(chosen.get("conclusion") or ""),
            )
            chosen["duplicate_count"] = 1
            deduped.append(chosen)
            continue

        # Sort members by provenance, preserving input score priority if explicitly annotated
        ranked_members = sorted(
            members,
            key=lambda pair: (
                _provenance_rank(pair[1], repo_meta, mirror_repos),
                pair[0],
            ),
        )
        chosen = dict(ranked_members[0][1])
        chosen["canonical_sig_hash"] = decl_sig_fingerprint(
            str(chosen.get("kind") or "theorem"),
            str(chosen.get("type_sig") or ""),
            str(chosen.get("conclusion") or ""),
        )
        chosen["duplicate_count"] = len(members)
        also_in: list[dict[str, Any]] = []
        seen_alt: set[tuple[str, str]] = {(str(chosen.get("repo") or ""), str(chosen.get("path") or ""))}
        for _, alt in ranked_members[1:]:
            rp = (str(alt.get("repo") or ""), str(alt.get("path") or ""))
            if rp in seen_alt:
                continue
            seen_alt.add(rp)
            also_in.append(
                {
                    "repo": alt.get("repo"),
                    "path": alt.get("path"),
                    "line": alt.get("line"),
                }
            )
            if len(also_in) >= max_also_in:
                break
        if also_in:
            chosen["also_in"] = also_in
        deduped.append(chosen)

    stats = {
        "raw_candidates": len(hits),
        "unique_declarations": len(deduped),
        "collapsed_duplicates": len(hits) - len(deduped),
    }
    return deduped, stats
