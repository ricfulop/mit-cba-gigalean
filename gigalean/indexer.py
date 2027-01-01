"""Deterministic compressed sharding, API JSON aggregation, and SQLite FTS5 indexing."""

from __future__ import annotations

import gzip
import io
import json
import os
import sqlite3
import threading
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .classifier import (
    CANONICAL_DOMAINS,
    DOMAIN_BY_SLUG,
    REVIEWED_DOMAINS,
    classify_file,
    extract_repo_paper_ids,
    match_manifest_paper_dir,
    module_name_from_path,
)
from .common import github_blob_url, github_tree_url, read_json, repo_slug, sha256_file, write_json
from .dedup import compute_concentration_stats
from .formalization_manifest import canonical_paper_url

SHARD_MAX_ROWS = 25_000
SHARD_MAX_GZ_BYTES = 650_000


def derive_trust_level(repo_cfg: dict[str, Any]) -> str:
    """Classify repository trust level into verified_core, curated, or community."""
    explicit = repo_cfg.get("trust_level")
    if explicit in {"verified_core", "curated", "community"}:
        return str(explicit)
    tier = str(repo_cfg.get("tier") or "")
    auto_disc = bool(repo_cfg.get("auto_discovered", False))
    if tier in ("mit-cba", "core-foundation") and not auto_disc:
        return "verified_core"
    if not auto_disc and tier != "community-discovered":
        return "curated"
    return "community"


def _gzip_lines_bytes(lines: list[str]) -> bytes:
    """Serialize lines into deterministic gzip bytes (mtime=0)."""
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=6, mtime=0) as gz:
        for line in lines:
            gz.write(line.encode("utf-8"))
            gz.write(b"\n")
    return buf.getvalue()


def _write_gzip_lines(path: Path, lines: list[str]) -> None:
    """Write deterministic gzip file (mtime=0) so identical rows stay byte-identical."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as raw_fh:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, compresslevel=6, mtime=0) as gz:
            for line in lines:
                gz.write(line.encode("utf-8"))
                gz.write(b"\n")


def _chunk_lines_for_shards(
    lines: list[str],
    max_rows: int | None = None,
    max_gz_bytes: int | None = None,
) -> list[bytes]:
    """Split JSONL lines into deterministic gzip payloads bounded by row and byte caps."""
    row_limit = SHARD_MAX_ROWS if max_rows is None else max_rows
    byte_limit = SHARD_MAX_GZ_BYTES if max_gz_bytes is None else max_gz_bytes
    if not lines:
        return [_gzip_lines_bytes([])]

    payloads: list[bytes] = []

    def _emit_bounded(chunk: list[str]) -> None:
        gz_bytes = _gzip_lines_bytes(chunk)
        if len(gz_bytes) <= byte_limit or len(chunk) <= 1:
            payloads.append(gz_bytes)
            return
        mid = len(chunk) // 2
        _emit_bounded(chunk[:mid])
        _emit_bounded(chunk[mid:])

    for idx in range(0, len(lines), row_limit):
        _emit_bounded(lines[idx : idx + row_limit])
    return payloads


def iter_shard_records(shard_path: Path):
    """Yield decoded JSON dicts from a .jsonl.gz shard."""
    with gzip.open(shard_path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def read_shard_paths(repo_root: Path, shard_rel_paths: list[str]) -> list[str]:
    """Read sorted relative file paths back from existing repo shard(s)."""
    paths: list[str] = []
    for rel in shard_rel_paths:
        sp = repo_root / rel
        if sp.exists():
            paths.extend(rec["p"] for rec in iter_shard_records(sp))
    return sorted(set(paths))


def write_repo_shards(
    repo_root: Path,
    repo_cfg: dict[str, Any],
    formal_paths: list[str],
) -> dict[str, Any]:
    """Classify and serialize all formal paths for one repo into deterministic .jsonl.gz shards."""
    full_name = repo_cfg["full_name"]
    slug = repo_slug(full_name)
    tier = repo_cfg["tier"]
    trust_level = derive_trust_level(repo_cfg)
    assistant = repo_cfg["proof_assistant"]
    repos_dir = repo_root / "index" / "repos"
    repos_dir.mkdir(parents=True, exist_ok=True)

    # Remove stale shards ONLY for this exact repo before writing current parts.
    exact_shard = repos_dir / f"{slug}.jsonl.gz"
    if exact_shard.exists():
        exact_shard.unlink()
    for old in repos_dir.glob(f"{slug}__part*.jsonl.gz"):
        old.unlink()

    sorted_paths = sorted(set(formal_paths))
    lines: list[str] = []
    domain_counts: Counter[str] = Counter()
    subarea_counts: Counter[str] = Counter()
    method_counts: Counter[str] = Counter()
    paper_set: set[str] = set()
    sample_by_domain: dict[str, list[str]] = defaultdict(list)

    for rel_path in sorted_paths:
        domain_slug, subarea, paper_id, method = classify_file(repo_cfg, rel_path)
        ext = "." + rel_path.rsplit(".", 1)[-1] if "." in rel_path else ""
        rec: dict[str, Any] = {
            "r": full_name,
            "p": rel_path,
            "m": module_name_from_path(rel_path),
            "e": ext,
            "d": domain_slug,
            "s": subarea,
            "t": tier,
            "tl": trust_level,
            "a": assistant,
            "cm": method,
        }
        if paper_id:
            rec["pid"] = paper_id
            paper_set.add(paper_id)
        lines.append(json.dumps(rec, separators=(",", ":"), ensure_ascii=False))
        domain_counts[domain_slug] += 1
        subarea_counts[f"{domain_slug}::{subarea}"] += 1
        method_counts[method] += 1
        if len(sample_by_domain[domain_slug]) < 6:
            sample_by_domain[domain_slug].append(rel_path)

    shard_rel_paths: list[str] = []
    total_gz_bytes = 0
    payloads = _chunk_lines_for_shards(lines)
    if len(payloads) == 1:
        shard_path = repos_dir / f"{slug}.jsonl.gz"
        shard_path.write_bytes(payloads[0])
        shard_rel_paths.append(f"index/repos/{slug}.jsonl.gz")
        total_gz_bytes += len(payloads[0])
    else:
        for part, payload in enumerate(payloads, start=1):
            shard_name = f"{slug}__part{part:02d}.jsonl.gz"
            shard_path = repos_dir / shard_name
            shard_path.write_bytes(payload)
            shard_rel_paths.append(f"index/repos/{shard_name}")
            total_gz_bytes += len(payload)

    top_subareas = []
    for key, count in subarea_counts.most_common(25):
        dom, sub = key.split("::", 1)
        top_subareas.append({"domain": dom, "subarea": sub, "count": count})

    return {
        "formal_files": len(sorted_paths),
        **({"reviewed_domains": REVIEWED_DOMAINS[full_name]} if full_name in REVIEWED_DOMAINS else {}),
        "shard_files": shard_rel_paths,
        "index_gz_bytes": total_gz_bytes,
        "domain_counts": dict(sorted(domain_counts.items())),
        "method_counts": dict(sorted(method_counts.items())),
        "top_subareas": top_subareas,
        "paper_count": len(paper_set),
        "sample_paths_by_domain": dict(sorted(sample_by_domain.items())),
    }


def _reconcile_all_shards(
    repo_root: Path,
    repo_records: list[dict[str, Any]],
) -> tuple[
    dict[str, Any],
    list[dict[str, Any]],
    dict[str, Any],
    Counter[str],
]:
    """Re-aggregate domain, subarea, method, and paper catalogs directly from shards."""
    domain_totals: Counter[str] = Counter()
    domain_repos: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    domain_subareas: dict[str, Counter[str]] = defaultdict(Counter)
    domain_samples: dict[str, list[dict[str, str]]] = defaultdict(list)
    method_totals: Counter[str] = Counter()

    repo_by_name = {r["full_name"]: r for r in repo_records}
    paper_acc: dict[tuple[str, str], dict[str, Any]] = {}

    for repo in repo_records:
        fn = repo["full_name"]
        head_sha = repo.get("head_sha") or repo.get("default_branch", "main")
        for shard_rel in repo.get("shard_files", []):
            sp = repo_root / shard_rel
            if not sp.exists():
                continue
            for rec in iter_shard_records(sp):
                dom = rec["d"]
                sub = rec.get("s", "")
                cm = rec.get("cm", "repo_prior")
                domain_totals[dom] += 1
                domain_repos[dom][fn] += 1
                if sub:
                    domain_subareas[dom][sub] += 1
                method_totals[cm] += 1
                if len(domain_samples[dom]) < 15:
                    domain_samples[dom].append(
                        {"repo": fn, "path": rec["p"], "module": rec["m"], "head_sha": head_sha}
                    )
                pid = rec.get("pid")
                if pid:
                    key = (fn, pid)
                    entry = paper_acc.get(key)
                    if entry is None:
                        parts = rec["p"].split("/")
                        manifest_papers = repo.get("manifest_papers") if isinstance(repo.get("manifest_papers"), dict) else {}
                        manifest_dirs = repo.get("manifest_paper_dirs") or [k for k in manifest_papers.keys() if k]
                        matched_mdir = match_manifest_paper_dir(manifest_dirs, rec["p"]) if manifest_dirs else None
                        m_meta = (
                            manifest_papers.get(matched_mdir)
                            if matched_mdir is not None
                            else manifest_papers.get("")
                        )
                        if matched_mdir:
                            paper_url = github_tree_url(fn, head_sha, matched_mdir)
                        elif fn.startswith("google-deepmind/formal-papers-") and len(parts) >= 2:
                            paper_url = github_tree_url(fn, head_sha, f"{parts[0]}/{parts[1]}")
                        elif fn == "isabelle-prover/mirror-afp-devel" and len(parts) >= 2:
                            paper_url = github_tree_url(fn, head_sha, f"{parts[0]}/{parts[1]}")
                        elif fn in ("ricfulop/fuzzy-null-cone-gravity", "ricfulop/mit-cba-vbm"):
                            paper_url = github_tree_url(fn, head_sha, "/".join(parts[:-1]))
                        elif fn in ("isitsolved/journal", "isitsolved/lean-receipts") and len(parts) >= 2:
                            paper_url = github_tree_url(fn, head_sha, f"{parts[0]}/{parts[1]}")
                        elif fn == "google-deepmind/formal-conjectures" and len(parts) >= 3:
                            paper_url = github_tree_url(fn, head_sha, "/".join(parts[:3]))
                        elif fn == "lefttosolve2/open-math-agents":
                            paper_url = github_blob_url(fn, head_sha, rec["p"])
                        else:
                            paper_url = github_tree_url(fn, head_sha, "")
                        source_url = (
                            (m_meta or {}).get("source_url")
                            or canonical_paper_url(pid)
                        )
                        entry = {
                            "paper_id": pid,
                            "repo": fn,
                            "tier": rec["t"],
                            "assistant": rec["a"],
                            "subarea": sub,
                            "domain_counts": Counter(),
                            "file_count": 0,
                            "sample_path": rec["p"],
                            "url": paper_url,
                            "source_url": source_url,
                            "manifest_meta": m_meta if isinstance(m_meta, dict) else None,
                        }
                        paper_acc[key] = entry
                    entry["domain_counts"][dom] += 1
                    entry["file_count"] += 1

        # Merge repo-level paper IDs (from description, homepage, notes, and Track B arXiv discovery)
        # so standalone single-paper repos & multi-arXiv repos appear in index/papers.jsonl.gz even on cached syncs.
        formal_files = int(repo.get("formal_files") or 0)
        if formal_files > 0:
            repo_pids = extract_repo_paper_ids(repo)
            if repo_pids:
                prim_dom = str(repo.get("primary_domain") or repo.get("default_domain") or "formalized-papers-general")
                sample_paths = repo.get("sample_paths_by_domain") or {}
                first_sample = ""
                if isinstance(sample_paths, dict):
                    for plist in sample_paths.values():
                        if isinstance(plist, list) and plist:
                            first_sample = str(plist[0])
                            break
                repo_url = str(repo.get("html_url") or github_tree_url(fn, head_sha, ""))
                root_manifest = (
                    (repo.get("manifest_papers") or {}).get("")
                    if isinstance(repo.get("manifest_papers"), dict)
                    else None
                )
                for rpid in repo_pids:
                    key = (fn, rpid)
                    if key not in paper_acc:
                        paper_acc[key] = {
                            "paper_id": rpid,
                            "repo": fn,
                            "tier": str(repo.get("tier") or "community-discovered"),
                            "assistant": str(repo.get("proof_assistant") or "lean4"),
                            "subarea": rpid,
                            "domain_counts": Counter({prim_dom: formal_files}),
                            "file_count": formal_files,
                            "sample_path": first_sample,
                            "url": repo_url,
                            "source_url": (root_manifest or {}).get("source_url") or canonical_paper_url(rpid),
                            "manifest_meta": root_manifest if isinstance(root_manifest, dict) else None,
                        }
            repo_distinct_papers = sum(1 for (rfn, _) in paper_acc if rfn == fn)
            if repo_distinct_papers > int(repo.get("paper_count") or 0):
                repo["paper_count"] = repo_distinct_papers

    papers_list: list[dict[str, Any]] = []
    for (_, _), info in sorted(paper_acc.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        primary_domain = info["domain_counts"].most_common(1)[0][0]
        m_meta = info.get("manifest_meta") if isinstance(info.get("manifest_meta"), dict) else {}
        p_out: dict[str, Any] = {
            "paper_id": info["paper_id"],
            "repo": info["repo"],
            "tier": info["tier"],
            "assistant": info["assistant"],
            "primary_domain": primary_domain,
            "subarea": info["subarea"],
            "file_count": info["file_count"],
            "sample_path": info["sample_path"],
            "url": info["url"],
        }
        if info.get("source_url"):
            p_out["source_url"] = info["source_url"]
        if m_meta.get("title"):
            p_out["title"] = m_meta["title"]
        if m_meta.get("authors"):
            p_out["authors"] = m_meta["authors"]
        if m_meta.get("year") is not None:
            p_out["year"] = m_meta["year"]
        if m_meta.get("arxiv_id"):
            p_out["arxiv_id"] = m_meta["arxiv_id"]
        if m_meta.get("doi"):
            p_out["doi"] = m_meta["doi"]
        if m_meta.get("axioms"):
            p_out["axioms"] = m_meta["axioms"]
        if m_meta.get("review_status"):
            p_out["review_status"] = m_meta["review_status"]
        if m_meta.get("manifest_path"):
            p_out["manifest_path"] = m_meta["manifest_path"]
        papers_list.append(p_out)

    # Write index/papers.jsonl.gz deterministically.
    papers_path = repo_root / "index" / "papers.jsonl.gz"
    _write_gzip_lines(
        papers_path,
        [json.dumps(p, separators=(",", ":"), ensure_ascii=False) for p in papers_list],
    )

    # Build taxonomy.json and index/domains.json.
    taxonomy_domains: list[dict[str, Any]] = []
    domains_shard_map: dict[str, Any] = {}
    for dmeta in CANONICAL_DOMAINS:
        slug = dmeta["slug"]
        count = int(domain_totals.get(slug, 0))
        if count == 0:
            continue
        contributing = sorted(domain_repos[slug].items(), key=lambda kv: (-kv[1], kv[0]))
        taxonomy_domains.append(
            {
                "slug": slug,
                "label": dmeta["label"],
                "description": dmeta["description"],
                "formal_files": count,
                "repo_count": len(contributing),
                "top_repos": [{"repo": r, "count": c} for r, c in contributing[:20]],
                "top_subareas": [
                    {"subarea": s, "count": c} for s, c in domain_subareas[slug].most_common(20)
                ],
                "sample_modules": domain_samples[slug],
            }
        )
        domains_shard_map[slug] = {
            "label": dmeta["label"],
            "formal_files": count,
            "repos": [
                {
                    "repo": r,
                    "count": c,
                    "shards": repo_by_name[r].get("shard_files", []),
                }
                for r, c in contributing
            ],
        }

    taxonomy_domains.sort(key=lambda d: (-d["formal_files"], d["slug"]))
    taxonomy = {
        "domain_count": len(taxonomy_domains),
        "total_formal_files": sum(d["formal_files"] for d in taxonomy_domains),
        "domains": taxonomy_domains,
    }
    return taxonomy, papers_list, domains_shard_map, method_totals


def compute_changes(prev_summary: dict[str, Any] | None, prev_repos: list[dict[str, Any]] | None, curr_summary: dict[str, Any], curr_repos: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute deltas between previous sync state and current sync state."""
    if not prev_summary or not prev_repos:
        return {
            "is_baseline": True,
            "checked_at_utc": curr_summary["checked_at_utc"],
            "lean4_files_delta": 0,
            "grand_total_delta": 0,
            "repos_delta": 0,
            "papers_delta": 0,
            "megatheorem_decl_delta": 0,
            "megatheorem_corollary_delta": 0,
            "added_repos": [],
            "updated_repos": [],
            "has_material_change": True,
        }

    prev_map = {r["full_name"]: r for r in prev_repos}
    curr_map = {r["full_name"]: r for r in curr_repos}
    added = sorted(set(curr_map) - set(prev_map))
    updated = []
    for fn, r in sorted(curr_map.items()):
        pr = prev_map.get(fn)
        if pr is None:
            continue
        if pr.get("head_sha") != r.get("head_sha") or pr.get("formal_files") != r.get("formal_files"):
            updated.append(
                {
                    "repo": fn,
                    "prev_sha": (pr.get("head_sha") or "")[:10],
                    "curr_sha": (r.get("head_sha") or "")[:10],
                    "file_delta": int(r.get("formal_files", 0)) - int(pr.get("formal_files", 0)),
                    "pushed_at": r.get("pushed_at"),
                }
            )

    lean4_delta = curr_summary["lean4_total_files"] - int(prev_summary.get("lean4_total_files", 0))
    grand_delta = curr_summary["grand_total_formal_files"] - int(prev_summary.get("grand_total_formal_files", 0))
    repos_delta = curr_summary["total_repositories"] - int(prev_summary.get("total_repositories", 0))
    papers_delta = curr_summary["total_formalized_papers"] - int(prev_summary.get("total_formalized_papers", 0))
    mega_decl_delta = curr_summary["megatheorem_decl_files"] - int(prev_summary.get("megatheorem_decl_files", 0))
    mega_cor_delta = curr_summary["megatheorem_corollary_files"] - int(prev_summary.get("megatheorem_corollary_files", 0))

    has_change = bool(
        added or updated or lean4_delta or grand_delta or repos_delta or papers_delta or mega_decl_delta or mega_cor_delta
    )
    return {
        "is_baseline": False,
        "checked_at_utc": curr_summary["checked_at_utc"],
        "lean4_files_delta": lean4_delta,
        "grand_total_delta": grand_delta,
        "repos_delta": repos_delta,
        "papers_delta": papers_delta,
        "megatheorem_decl_delta": mega_decl_delta,
        "megatheorem_corollary_delta": mega_cor_delta,
        "added_repos": added,
        "updated_repos": updated,
        "has_material_change": has_change,
    }


def write_catalog_and_apis(
    repo_root: Path,
    registry: dict[str, Any],
    repo_records: list[dict[str, Any]],
    checked_at_utc: str,
    crawl_stats: dict[str, Any],
    megatheorem_stats: dict[str, int],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Persist api/*.json, index/{manifest,domains,papers.jsonl.gz}, and snapshots history."""
    prev_summary = read_json(repo_root / "api" / "summary.json")
    prev_repos_doc = read_json(repo_root / "api" / "repos.json") or {}
    prev_repos = prev_repos_doc.get("repositories") if isinstance(prev_repos_doc, dict) else None

    taxonomy, papers_list, domains_shard_map, method_totals = _reconcile_all_shards(repo_root, repo_records)

    lean4_files = sum(r["formal_files"] for r in repo_records if r["proof_assistant"] == "lean4")
    cross_files = sum(r["formal_files"] for r in repo_records if r["proof_assistant"] != "lean4")
    grand_total = sum(r["formal_files"] for r in repo_records)
    total_all_repo_files = sum(int(r.get("total_repo_files", 0)) for r in repo_records)
    mit_cba_files = sum(r["formal_files"] for r in repo_records if r["tier"] == "mit-cba")
    total_gz_bytes = sum(int(r.get("index_gz_bytes", 0)) for r in repo_records)
    papers_gz_path = repo_root / "index" / "papers.jsonl.gz"
    papers_gz_bytes = papers_gz_path.stat().st_size if papers_gz_path.exists() else 0

    upstream_kb_all = sum(int(r.get("upstream_size_kb", 0)) for r in repo_records)
    upstream_kb_lean4 = sum(int(r.get("upstream_size_kb", 0)) for r in repo_records if r["proof_assistant"] == "lean4")

    afp_entries = sum(1 for p in papers_list if p["repo"] == "isabelle-prover/mirror-afp-devel")
    formalized_paper_entries = len(
        {p["paper_id"] for p in papers_list if p["repo"] != "isabelle-prover/mirror-afp-devel"}
    )
    period_repo_count = sum(1 for r in repo_records if r["full_name"].startswith("google-deepmind/formal-papers-"))

    tier_counts: dict[str, dict[str, Any]] = {}
    for tier_meta in registry["tiers"]:
        tslug = tier_meta["slug"]
        t_repos = [r for r in repo_records if r["tier"] == tslug]
        tier_counts[tslug] = {
            "label": tier_meta["label"],
            "repositories": len(t_repos),
            "formal_files": sum(r["formal_files"] for r in t_repos),
            "upstream_size_kb": sum(int(r.get("upstream_size_kb", 0)) for r in t_repos),
            "index_gz_bytes": sum(int(r.get("index_gz_bytes", 0)) for r in t_repos),
        }

    assistant_counts: dict[str, dict[str, Any]] = defaultdict(lambda: {"repositories": 0, "formal_files": 0})
    trust_level_counts: dict[str, dict[str, Any]] = defaultdict(lambda: {"repositories": 0, "formal_files": 0})
    for r in repo_records:
        a = r["proof_assistant"]
        assistant_counts[a]["repositories"] += 1
        assistant_counts[a]["formal_files"] += r["formal_files"]
        tl = r.get("trust_level") or derive_trust_level(r)
        trust_level_counts[tl]["repositories"] += 1
        trust_level_counts[tl]["formal_files"] += r["formal_files"]

    lean4_file_counts = {
        r["full_name"]: int(r.get("formal_files") or 0)
        for r in repo_records
        if r.get("proof_assistant") == "lean4"
    }
    all_file_counts = {
        r["full_name"]: int(r.get("formal_files") or 0)
        for r in repo_records
    }
    file_concentration = {
        "lean4": compute_concentration_stats(lean4_file_counts, top_list_limit=10),
        "all": compute_concentration_stats(all_file_counts, top_list_limit=10),
    }

    summary: dict[str, Any] = {
        "name": registry["name"],
        "slug": registry["slug"],
        "checked_at_utc": checked_at_utc,
        "lean4_total_files": lean4_files,
        "cross_assistant_total_files": cross_files,
        "grand_total_formal_files": grand_total,
        "total_all_repo_files": total_all_repo_files,
        "total_repositories": len(repo_records),
        "lean4_repositories": sum(1 for r in repo_records if r["proof_assistant"] == "lean4"),
        "cross_assistant_repositories": sum(1 for r in repo_records if r["proof_assistant"] != "lean4"),
        "formal_papers_period_repos": period_repo_count,
        "total_formalized_papers": formalized_paper_entries,
        "afp_entries": afp_entries,
        "mit_cba_lean_files": mit_cba_files,
        "megatheorem_decl_files": int(megatheorem_stats.get("megatheorem_decl_files", 0)),
        "megatheorem_corollary_files": int(megatheorem_stats.get("megatheorem_corollary_files", 0)),
        "domain_count": taxonomy["domain_count"],
        "index_gz_bytes": total_gz_bytes + papers_gz_bytes,
        "repos_index_gz_bytes": total_gz_bytes,
        "papers_index_gz_bytes": papers_gz_bytes,
        "upstream_size_kb_lean4": upstream_kb_lean4,
        "upstream_size_kb_all": upstream_kb_all,
        "classifier_method_counts": dict(sorted(method_totals.items())),
        "tier_counts": tier_counts,
        "trust_level_counts": dict(sorted(trust_level_counts.items())),
        "assistant_counts": dict(sorted(assistant_counts.items())),
        "domain_counts": {d["slug"]: d["formal_files"] for d in taxonomy["domains"]},
        "file_concentration": file_concentration,
        "crawl_stats": crawl_stats,
        "truncated_repositories": [r["full_name"] for r in repo_records if r.get("truncated")],
    }

    changes = compute_changes(prev_summary, prev_repos, summary, repo_records)
    summary["deltas_since_previous"] = {
        "lean4_files_delta": changes["lean4_files_delta"],
        "grand_total_delta": changes["grand_total_delta"],
        "repos_delta": changes["repos_delta"],
        "papers_delta": changes["papers_delta"],
        "megatheorem_decl_delta": changes["megatheorem_decl_delta"],
        "megatheorem_corollary_delta": changes["megatheorem_corollary_delta"],
    }

    manifest = {
        "version": 2,
        "checked_at_utc": checked_at_utc,
        "total_formal_files": grand_total,
        "lean4_total_files": lean4_files,
        "total_papers": len(papers_list),
        "papers_shard": "index/papers.jsonl.gz",
        "shards": [
            {
                "repo": r["full_name"],
                "tier": r["tier"],
                "trust_level": r.get("trust_level") or derive_trust_level(r),
                "discovery_source": r.get("discovery_source", "curated"),
                "proof_assistant": r["proof_assistant"],
                "head_sha": r.get("head_sha"),
                "formal_files": r["formal_files"],
                "files": r.get("shard_files", []),
                **({"reviewed_domains": r["reviewed_domains"]} if r.get("reviewed_domains") else {}),
            }
            for r in sorted(repo_records, key=lambda x: (-x["formal_files"], x["full_name"]))
        ],
    }

    write_json(repo_root / "index" / "manifest.json", manifest)
    write_json(repo_root / "index" / "domains.json", domains_shard_map)
    write_json(repo_root / "api" / "taxonomy.json", taxonomy)
    write_json(
        repo_root / "api" / "repos.json",
        {"checked_at_utc": checked_at_utc, "repository_count": len(repo_records), "repositories": repo_records},
    )
    write_json(repo_root / "api" / "changes.json", changes)
    write_json(repo_root / "api" / "summary.json", summary)

    # Append snapshot history only on first run or when material state changed.
    hist_path = repo_root / "history" / "snapshots.jsonl"
    hist_path.parent.mkdir(parents=True, exist_ok=True)
    if changes["is_baseline"] or changes["has_material_change"] or not hist_path.exists():
        row = {
            "checked_at_utc": checked_at_utc,
            "lean4_total_files": lean4_files,
            "grand_total_formal_files": grand_total,
            "total_repositories": len(repo_records),
            "total_formalized_papers": formalized_paper_entries,
            "afp_entries": afp_entries,
            "mit_cba_lean_files": mit_cba_files,
            "megatheorem_decl_files": summary["megatheorem_decl_files"],
            "megatheorem_corollary_files": summary["megatheorem_corollary_files"],
            "index_gz_bytes": summary["index_gz_bytes"],
        }
        with hist_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    return summary, taxonomy, changes


def build_sqlite_fts(repo_root: Path, db_path: Path | None = None, force: bool = False) -> Path:
    """Build or refresh local SQLite FTS5 search database from compressed shards."""
    db_path = db_path or (repo_root / ".cache" / "gigalean.db")
    manifest_path = repo_root / "index" / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Missing {manifest_path}; run sync.py first.")

    manifest_sig = sha256_file(manifest_path)
    if db_path.exists() and not force:
        try:
            # This database is baked into the API image. A writable open can force
            # the container to copy the entire file into its overlay on startup.
            conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
            row = conn.execute("SELECT value FROM meta WHERE key='manifest_sha256'").fetchone()
            cols = [c[1] for c in conn.execute("PRAGMA table_info(files_fts)").fetchall()]
            conn.close()
            if row and row[0] == manifest_sig and "trust_level" in cols and "sorry_free" in cols:
                return db_path
        except sqlite3.Error:
            pass

    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = db_path.with_name(f"{db_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    manifest = read_json(manifest_path, {})
    conn = sqlite3.connect(str(tmp_path))
    try:
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            """
            CREATE VIRTUAL TABLE files_fts USING fts5(
                repo, path, module, ext, domain, subarea, paper_id, tier, assistant, trust_level,
                sorry_free UNINDEXED,
                tokenize='unicode61'
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE papers_fts USING fts5(
                paper_id, repo, primary_domain, subarea, file_count UNINDEXED, sample_path, url UNINDEXED,
                title, authors, source_url UNINDEXED,
                tokenize='unicode61'
            )
            """
        )

        batch: list[tuple[str, ...]] = []
        for shard_info in manifest.get("shards", []):
            shard_tl = shard_info.get("trust_level", "curated")
            for rel in shard_info.get("files", []):
                sp = repo_root / rel
                if not sp.exists():
                    continue
                for rec in iter_shard_records(sp):
                    batch.append(
                        (
                            rec["r"],
                            rec["p"],
                            rec["m"],
                            rec["e"],
                            rec["d"],
                            rec.get("s", ""),
                            rec.get("pid", ""),
                            rec["t"],
                            rec["a"],
                            rec.get("tl") or shard_tl,
                            "0" if rec.get("sf") == 0 else "1",
                        )
                    )
                    if len(batch) >= 10_000:
                        conn.executemany(
                            "INSERT INTO files_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            batch,
                        )
                        batch.clear()
        if batch:
            conn.executemany("INSERT INTO files_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", batch)

        papers_gz = repo_root / manifest.get("papers_shard", "index/papers.jsonl.gz")
        if papers_gz.exists():
            pbatch = [
                (
                    p["paper_id"],
                    p["repo"],
                    p["primary_domain"],
                    p.get("subarea", ""),
                    str(p.get("file_count", 0)),
                    p.get("sample_path", ""),
                    p.get("url", ""),
                    p.get("title", ""),
                    ", ".join(p.get("authors") or []) if isinstance(p.get("authors"), list) else str(p.get("authors") or ""),
                    p.get("source_url", ""),
                )
                for p in iter_shard_records(papers_gz)
            ]
            conn.executemany("INSERT INTO papers_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", pbatch)

        conn.execute("INSERT INTO meta VALUES ('manifest_sha256', ?)", (manifest_sig,))
        conn.commit()
    finally:
        conn.close()

    tmp_path.replace(db_path)
    return db_path
