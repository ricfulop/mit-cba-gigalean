"""Screen incoming Lean repositories using pinned Git objects. No source checkout."""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

SAMPLE_SIZE = 64
MIN_FILES = 50
_IGNORED = frozenset(
    ".lake lake-packages mathlib vendor vendored external third-party third_party dependencies "
    "node_modules lean4 checkpoint checkpoints backup backups archive archives build dist cache".split()
)


@dataclass(frozen=True)
class Fingerprint:
    head_sha: str
    distinct_files: int
    source_files: int
    digest: str
    sample: tuple[str, ...]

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
        return cls(sha, len(unique), len(sources), digest, tuple(h[:16] for h in ordered[:SAMPLE_SIZE]))


class ContentIndex:
    """Only a complete content digest can identify an exact copy. Samples are advisory."""

    def __init__(self) -> None:
        self.entries: dict[str, Fingerprint] = {}
        self._by_digest: dict[str, str] = {}
        self._by_hash: dict[str, list[str]] = defaultdict(list)

    def add(self, name: str, fp: Fingerprint) -> None:
        self.entries[name] = fp
        self._by_digest.setdefault(fp.digest, name)
        for h in fp.sample:
            self._by_hash[h].append(name)

    def match(self, fp: Fingerprint) -> dict:
        if fp.distinct_files < MIN_FILES:
            return {}
        if name := self._by_digest.get(fp.digest):
            return {"duplicate_of": name, "reference_sha": self.entries[name].head_sha}
        names = {n for h in fp.sample for n in self._by_hash.get(h, ())}
        best = {}
        for n in sorted(names):
            other = self.entries[n]
            small, large = sorted((other.distinct_files, fp.distinct_files))
            if small < 0.8 * large:
                continue
            # The k smallest hashes in the union are a shared sample for Jaccard.
            union = sorted(set(fp.sample).union(other.sample))[:SAMPLE_SIZE]
            overlap = len(set(union).intersection(fp.sample, other.sample)) / len(union)
            if overlap >= 0.85 and overlap > best.get("estimated_jaccard", 0):
                best = {"overlaps": n, "reference_sha": other.head_sha, "estimated_jaccard": overlap}
        return best

    def save(self, root: Path) -> None:
        path = root / "index" / "lean-content.json.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps({n: asdict(fp) for n, fp in self.entries.items()}, sort_keys=True, separators=(",", ":"))
        path.write_bytes(gzip.compress(raw.encode(), compresslevel=6, mtime=0))

    @staticmethod
    def load(root: Path) -> dict[str, Fingerprint]:
        path = root / "index" / "lean-content.json.gz"
        if not path.exists():
            return {}
        with gzip.open(path, "rt", encoding="utf-8") as src:
            rows = json.load(src)
        return {n: Fingerprint(**{**v, "sample": tuple(v["sample"])}) for n, v in rows.items()}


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
