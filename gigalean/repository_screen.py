"""Screen incoming Lean repositories using pinned Git objects. No source checkout."""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

SAMPLE_SIZE = 64
MIN_FILES = 50
# FracMinHash threshold: retain all 16-hex blob prefixes < FRAC_MAX_HEX (scale = 1/16 = 6.25%).
# Unlike fixed bottom-k MinHash alone, FracMinHash preserves unbiased asymmetric containment
# even when a 100-file repository is embedded inside a 100,000-file aggregator repository.
FRAC_MAX_HEX = "1000000000000000"
MIN_CONTAINMENT_SUPPORT = 6
_MAX_HEX_SENTINEL = "ffffffffffffffff"
_IGNORED = frozenset(
    ".lake lake-packages mathlib vendor vendored external third-party third_party dependencies "
    "node_modules lean4 checkpoint checkpoints backup backups archive archives build dist cache".split()
)
_TEMPLATE_MARKERS = (
    "game/levels/tutorialworld",
    "game/levels/additionworld",
    "naturalnumbergame",
    "nng4/game/levels",
)


def pre_screen_tree(paths: Sequence[str], *, min_lean_files: int = 3) -> dict[str, Any]:
    """Cheap pre-clone / tree-level quality filter for discovered Lean 4 repositories.

    Requires a Lean 4 toolchain/lakefile marker and at least `min_lean_files` non-vendored
    `.lean` source files, and rejects unmodified starter/course templates (e.g. NNG4 clones
    or bare `lake init` skeletons).
    """
    norm_paths = [str(p).lstrip("./") for p in paths if p]
    lower_paths = [p.lower() for p in norm_paths]

    has_lean4_marker = any(
        lp == "lean-toolchain"
        or lp.endswith("/lean-toolchain")
        or lp in ("lakefile.toml", "lakefile.lean")
        or lp.endswith("/lakefile.toml")
        or lp.endswith("/lakefile.lean")
        for lp in lower_paths
    )
    is_template = any(any(m in lp for m in _TEMPLATE_MARKERS) for lp in lower_paths)

    source_lean: list[str] = []
    for p, lp in zip(norm_paths, lower_paths):
        if not lp.endswith(".lean"):
            continue
        dirs = lp.split("/")[:-1]
        if _IGNORED.intersection(dirs):
            continue
        source_lean.append(p)

    # Reject bare `lake init` starter skeletons (e.g. only Main.lean + <Pkg>/Basic.lean)
    if len(source_lean) <= 2 and all(
        Path(p).name.lower() in {"main.lean", "basic.lean", "lakefile.lean"} for p in source_lean
    ):
        is_template = True

    if is_template:
        return {
            "admit": False,
            "reason": "starter_template",
            "source_lean_files": len(source_lean),
            "has_lean4_marker": has_lean4_marker,
            "is_template": True,
        }
    if not has_lean4_marker:
        return {
            "admit": False,
            "reason": "missing_lean4_marker",
            "source_lean_files": len(source_lean),
            "has_lean4_marker": False,
            "is_template": False,
        }
    if len(source_lean) < max(1, int(min_lean_files)):
        return {
            "admit": False,
            "reason": "below_min_lean_files",
            "source_lean_files": len(source_lean),
            "has_lean4_marker": True,
            "is_template": False,
        }
    return {
        "admit": True,
        "reason": "ok",
        "source_lean_files": len(source_lean),
        "has_lean4_marker": True,
        "is_template": False,
    }


@dataclass(frozen=True)
class Fingerprint:
    head_sha: str
    distinct_files: int
    source_files: int
    digest: str
    sample: tuple[str, ...]
    frac_sample: tuple[str, ...] = ()

    @classmethod
    def from_tree(cls, sha: str, blobs: dict[str, str]) -> Fingerprint:
        """Use all distinct blobs for equality and non-vendored ones for admission."""
        unique = set()
        sources = set()
        for path, oid in blobs.items():
            if not path.endswith(".lean"):
                continue
            if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", oid):
                raise ValueError("missing or invalid Git blob ID")
            unique.add(oid)
            if not _IGNORED.intersection(path.lower().split("/")[:-1]):
                sources.add(oid)
        ordered = sorted(unique)
        digest = hashlib.sha256("\n".join(ordered).encode("ascii")).hexdigest()
        sample = tuple(h[:16] for h in ordered[:SAMPLE_SIZE])
        frac_sample = tuple(h[:16] for h in ordered if h[:16] < FRAC_MAX_HEX)
        return cls(sha, len(unique), len(sources), digest, sample, frac_sample)

    def coverage_threshold(self) -> str:
        """Return max 16-hex prefix h such that ALL distinct blobs <= h are present in sample|frac_sample."""
        if self.distinct_files <= len(self.sample):
            return _MAX_HEX_SENTINEL
        t = self.sample[-1] if self.sample else ""
        if self.frac_sample and FRAC_MAX_HEX > t:
            return FRAC_MAX_HEX
        return t

    def all_sketch_hashes(self) -> set[str]:
        if self.frac_sample:
            return set(self.sample).union(self.frac_sample)
        return set(self.sample)


def estimate_fingerprint_overlap(
    fp_a: Fingerprint,
    fp_b: Fingerprint,
    *,
    min_support: int = MIN_CONTAINMENT_SUPPORT,
) -> dict[str, Any]:
    """Compute unbiased Jaccard and directional asymmetric containment between two repository fingerprints.

    Uses threshold-aligned FracMinHash + bottom-k MinHash sketches so both symmetric forks and
    asymmetric subset/superset aggregator mirrors (arbitrary size ratios) are detected cleanly.
    """
    if fp_a.digest == fp_b.digest and fp_a.distinct_files > 0:
        return {
            "exact_duplicate": True,
            "estimated_jaccard": 1.0,
            "containment_a_in_b": 1.0,
            "containment_b_in_a": 1.0,
            "support_a": fp_a.distinct_files,
            "support_b": fp_b.distinct_files,
            "shared_hashes": fp_a.distinct_files,
        }

    # Exact comparison when both repositories fit completely inside bottom-k samples
    if fp_a.distinct_files <= len(fp_a.sample) and fp_b.distinct_files <= len(fp_b.sample):
        sa = set(fp_a.sample)
        sb = set(fp_b.sample)
        inter = len(sa & sb)
        union = len(sa | sb)
        return {
            "exact_duplicate": False,
            "estimated_jaccard": (inter / union) if union else 0.0,
            "containment_a_in_b": (inter / len(sa)) if sa else 0.0,
            "containment_b_in_a": (inter / len(sb)) if sb else 0.0,
            "support_a": len(sa),
            "support_b": len(sb),
            "shared_hashes": inter,
        }

    t_a = fp_a.coverage_threshold()
    t_b = fp_b.coverage_threshold()
    t = min(t_a, t_b)
    if not t:
        return {
            "exact_duplicate": False,
            "estimated_jaccard": 0.0,
            "containment_a_in_b": 0.0,
            "containment_b_in_a": 0.0,
            "support_a": 0,
            "support_b": 0,
            "shared_hashes": 0,
        }

    sa = {h for h in fp_a.all_sketch_hashes() if h <= t}
    sb = {h for h in fp_b.all_sketch_hashes() if h <= t}
    inter = len(sa & sb)
    union = len(sa | sb)

    # Also evaluate classic bottom-k union Jaccard for similar-sized repos (high precision)
    jacc_bottom_k = 0.0
    if fp_a.sample and fp_b.sample:
        u_bk = sorted(set(fp_a.sample).union(fp_b.sample))[:SAMPLE_SIZE]
        if u_bk:
            jacc_bottom_k = len(set(u_bk).intersection(fp_a.sample, fp_b.sample)) / len(u_bk)

    jacc_aligned = (inter / union) if union else 0.0
    # Prefer aligned threshold estimate when union has strong support, else fall back to bottom-k
    est_jaccard = jacc_aligned if union >= min_support else jacc_bottom_k

    # Directional containment is valid when the numerator set has sufficient support (or is exact)
    exact_a = t >= _MAX_HEX_SENTINEL or len(sa) == fp_a.distinct_files
    exact_b = t >= _MAX_HEX_SENTINEL or len(sb) == fp_b.distinct_files
    c_a_in_b = (inter / len(sa)) if (len(sa) >= min_support or (exact_a and sa)) else 0.0
    c_b_in_a = (inter / len(sb)) if (len(sb) >= min_support or (exact_b and sb)) else 0.0

    return {
        "exact_duplicate": False,
        "estimated_jaccard": round(est_jaccard, 6),
        "containment_a_in_b": round(c_a_in_b, 6),
        "containment_b_in_a": round(c_b_in_a, 6),
        "support_a": len(sa),
        "support_b": len(sb),
        "shared_hashes": inter,
    }


class ContentIndex:
    """Exact digest duplicate detection + FracMinHash/bottom-k Jaccard & asymmetric containment."""

    def __init__(self) -> None:
        self.entries: dict[str, Fingerprint] = {}
        self._by_digest: dict[str, str] = {}
        self._by_hash: dict[str, list[str]] = defaultdict(list)

    def add(self, name: str, fp: Fingerprint) -> None:
        self.entries[name] = fp
        self._by_digest.setdefault(fp.digest, name)
        for h in fp.all_sketch_hashes():
            self._by_hash[h].append(name)

    def match(
        self,
        fp: Fingerprint,
        *,
        jaccard_threshold: float = 0.85,
        containment_threshold: float = 0.85,
        min_support: int = MIN_CONTAINMENT_SUPPORT,
    ) -> dict[str, Any]:
        if fp.distinct_files < MIN_FILES:
            return {}
        if name := self._by_digest.get(fp.digest):
            return {"duplicate_of": name, "reference_sha": self.entries[name].head_sha}
        names = {n for h in fp.all_sketch_hashes() for n in self._by_hash.get(h, ())}
        best_jaccard: dict[str, Any] = {}
        best_subset: dict[str, Any] = {}
        contained_existing: list[dict[str, Any]] = []

        for n in sorted(names):
            other = self.entries[n]
            ov = estimate_fingerprint_overlap(fp, other, min_support=min_support)
            jacc = float(ov["estimated_jaccard"])
            c_in_other = float(ov["containment_a_in_b"])
            c_of_other = float(ov["containment_b_in_a"])

            small, large = sorted((other.distinct_files, fp.distinct_files))
            if small >= 0.8 * large and jacc >= jaccard_threshold and jacc > best_jaccard.get("estimated_jaccard", 0.0):
                best_jaccard = {
                    "overlaps": n,
                    "reference_sha": other.head_sha,
                    "estimated_jaccard": jacc,
                    "estimated_containment": max(c_in_other, c_of_other),
                    "relation": "near_duplicate",
                }
            elif c_in_other >= containment_threshold and c_in_other > best_subset.get("estimated_containment", 0.0):
                best_subset = {
                    "overlaps": n,
                    "subset_of": n,
                    "reference_sha": other.head_sha,
                    "estimated_jaccard": jacc,
                    "estimated_containment": c_in_other,
                    "relation": "subset_mirror",
                }
            elif c_of_other >= containment_threshold and fp.distinct_files > other.distinct_files:
                contained_existing.append(
                    {
                        "repo": n,
                        "reference_sha": other.head_sha,
                        "distinct_files": other.distinct_files,
                        "estimated_containment": c_of_other,
                        "estimated_jaccard": jacc,
                    }
                )

        if best_jaccard:
            return best_jaccard
        if best_subset:
            return best_subset
        if contained_existing:
            contained_existing.sort(key=lambda x: (-x["distinct_files"], -x["estimated_containment"], x["repo"]))
            top = contained_existing[0]
            return {
                "overlaps": top["repo"],
                "reference_sha": top["reference_sha"],
                "estimated_jaccard": top["estimated_jaccard"],
                "estimated_containment": top["estimated_containment"],
                "relation": "superset_aggregator",
                "contains_repos": [c["repo"] for c in contained_existing[:20]],
                "contains_count": len(contained_existing),
            }
        return {}

    @classmethod
    def audit_catalog(
        cls,
        entries: dict[str, Fingerprint],
        *,
        min_files: int = 20,
        jaccard_threshold: float = 0.80,
        containment_threshold: float = 0.80,
        min_support: int = MIN_CONTAINMENT_SUPPORT,
    ) -> dict[str, Any]:
        """Audit all existing catalog fingerprints for exact duplicates, forks, subset mirrors, and aggregators."""
        idx = cls()
        eligible = {n: fp for n, fp in entries.items() if fp.distinct_files >= min_files}
        for name, fp in sorted(eligible.items()):
            idx.add(name, fp)

        by_digest: dict[str, list[str]] = defaultdict(list)
        for name, fp in sorted(eligible.items()):
            by_digest[fp.digest].append(name)
        exact_groups = [
            {
                "digest": dg,
                "distinct_files": eligible[names[0]].distinct_files,
                "repos": names,
            }
            for dg, names in sorted(by_digest.items())
            if len(names) > 1
        ]

        seen_pairs: set[tuple[str, str]] = set()
        near_duplicates: list[dict[str, Any]] = []
        subset_mirrors: list[dict[str, Any]] = []
        superset_map: dict[str, list[dict[str, Any]]] = defaultdict(list)

        for name_a, fp_a in sorted(eligible.items()):
            cands = {n for h in fp_a.all_sketch_hashes() for n in idx._by_hash.get(h, ()) if n > name_a}
            for name_b in sorted(cands):
                pair = (name_a, name_b)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                fp_b = eligible[name_b]
                if fp_a.digest == fp_b.digest:
                    continue
                ov = estimate_fingerprint_overlap(fp_a, fp_b, min_support=min_support)
                jacc = float(ov["estimated_jaccard"])
                c_ab = float(ov["containment_a_in_b"])
                c_ba = float(ov["containment_b_in_a"])
                if jacc >= jaccard_threshold:
                    near_duplicates.append(
                        {
                            "repo_a": name_a,
                            "repo_b": name_b,
                            "files_a": fp_a.distinct_files,
                            "files_b": fp_b.distinct_files,
                            "estimated_jaccard": jacc,
                            "containment_a_in_b": c_ab,
                            "containment_b_in_a": c_ba,
                        }
                    )
                elif c_ab >= containment_threshold or c_ba >= containment_threshold:
                    if c_ab >= c_ba:
                        sub_r, sup_r, sub_f, sup_f, cont = name_a, name_b, fp_a.distinct_files, fp_b.distinct_files, c_ab
                    else:
                        sub_r, sup_r, sub_f, sup_f, cont = name_b, name_a, fp_b.distinct_files, fp_a.distinct_files, c_ba
                    rec = {
                        "subset_repo": sub_r,
                        "superset_repo": sup_r,
                        "subset_files": sub_f,
                        "superset_files": sup_f,
                        "estimated_containment": cont,
                        "estimated_jaccard": jacc,
                    }
                    subset_mirrors.append(rec)
                    superset_map[sup_r].append(rec)

        near_duplicates.sort(key=lambda r: (-r["estimated_jaccard"], -max(r["files_a"], r["files_b"])))
        subset_mirrors.sort(key=lambda r: (-r["estimated_containment"], -r["subset_files"]))
        aggregators = [
            {
                "repo": sup_r,
                "distinct_files": eligible[sup_r].distinct_files,
                "contained_repo_count": len(items),
                "contained_repos": [it["subset_repo"] for it in sorted(items, key=lambda x: -x["subset_files"])[:20]],
            }
            for sup_r, items in sorted(superset_map.items(), key=lambda kv: (-len(kv[1]), -eligible[kv[0]].distinct_files))
        ]

        # Flag redundant repos accurately:
        # - For exact duplicate groups: all non-first members are mirrors.
        # - For near-duplicate pairs: the smaller repo is flagged.
        # - For multi-repo aggregators (>=2 contained repos, e.g. mega-bundles): flag the
        #   superset aggregator itself (not the original upstream repos it bundled!).
        # - For 1-to-1 subset containment (e.g. mizar/openai-math inside openai/math): flag the subset.
        aggregator_set = {sup_r for sup_r, items in superset_map.items() if len(items) >= 2}
        flagged_repos: set[str] = set(aggregator_set)
        for grp in exact_groups:
            flagged_repos.update(grp["repos"][1:])
        for nd in near_duplicates:
            flagged_repos.add(nd["repo_b"] if nd["files_a"] >= nd["files_b"] else nd["repo_a"])
        for sm in subset_mirrors:
            if sm["superset_repo"] not in aggregator_set:
                flagged_repos.add(sm["subset_repo"])

        return {
            "fingerprinted_repos": len(entries),
            "eligible_repos": len(eligible),
            "exact_duplicate_groups": exact_groups,
            "exact_duplicate_group_count": len(exact_groups),
            "near_duplicate_pairs": near_duplicates,
            "near_duplicate_pair_count": len(near_duplicates),
            "subset_mirror_pairs": subset_mirrors,
            "subset_mirror_pair_count": len(subset_mirrors),
            "superset_aggregators": aggregators,
            "superset_aggregator_count": len(aggregators),
            "flagged_overlap_repos": sorted(flagged_repos),
            "flagged_overlap_repo_count": len(flagged_repos),
        }

    def save(self, root: Path) -> None:
        path = root / "index" / "lean-content.json.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {}
        for n, fp in self.entries.items():
            d = asdict(fp)
            if not d.get("frac_sample"):
                d.pop("frac_sample", None)
            payload[n] = d
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        path.write_bytes(gzip.compress(raw.encode(), compresslevel=6, mtime=0))

    @staticmethod
    def load(root: Path) -> dict[str, Fingerprint]:
        path = root / "index" / "lean-content.json.gz"
        if not path.exists():
            return {}
        with gzip.open(path, "rt", encoding="utf-8") as src:
            rows = json.load(src)
        return {
            n: Fingerprint(
                head_sha=v["head_sha"],
                distinct_files=int(v["distinct_files"]),
                source_files=int(v["source_files"]),
                digest=v["digest"],
                sample=tuple(v["sample"]),
                frac_sample=tuple(v.get("frac_sample") or ()),
            )
            for n, v in rows.items()
        }


def screen_repositories(
    records: Iterable[dict],
    previous: set[str],
    fingerprints: dict[str, Fingerprint],
    *,
    min_sources: int,
    max_new: int,
) -> tuple[list[dict], ContentIndex, list[dict]]:
    """Preserve existing listings, curated projects and submissions. Defer uncertain new bulk imports."""
    def key(r: dict) -> tuple:
        bulk = r.get("discovery_source") == "active_lean"
        fp = fingerprints.get(r["full_name"])
        return (r["full_name"] not in previous, bool(r.get("auto_discovered")),
                bulk, -fp.source_files if bulk and fp else 0, -int(r.get("stars") or 0),
                -int(r.get("formal_files") or 0), r["full_name"])

    index = ContentIndex()
    kept = []
    report = []
    admitted = 0
    for rec in sorted(records, key=key):
        name = rec["full_name"]
        fp = fingerprints.get(name)
        if fp and (fp.head_sha != rec.get("head_sha") or rec.get("truncated")):
            fp = None
        incoming = (name not in previous and rec.get("auto_discovered")
                    and rec.get("discovery_source") not in {"submission", "lake_project"})
        bulk = incoming and rec.get("discovery_source") == "active_lean"
        match = index.match(fp) if fp else {}
        status = "admitted" if incoming else "retained"
        if incoming and "duplicate_of" in match:
            status = "duplicate"
        elif incoming and "overlaps" in match:
            status = "review_overlap"
        elif bulk:
            if not fp:
                status = "incomplete"
            elif fp.source_files < min_sources:
                status = "below_threshold"
            elif admitted >= max_new:
                status = "queued"
            else:
                admitted += 1
        if bulk or match:
            report.append({
                "full_name": name, "head_sha": rec.get("head_sha"), "status": status,
                "default_branch": rec.get("default_branch") or "main", "stars": int(rec.get("stars") or 0),
                "pushed_at": rec.get("pushed_at"), "formal_files": rec["formal_files"],
                "distinct_files": fp.distinct_files if fp else None,
                "source_files": fp.source_files if fp else None, **match,
            })
        if status in {"admitted", "retained"}:
            kept.append(rec)
            if fp and rec["formal_files"] >= MIN_FILES:
                index.add(name, fp)
    return kept, index, report
