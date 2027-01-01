"""Layer 2: Recursive Language Model (RLM) REPL environment over MIT CBA GigaLean."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import tarfile
import tempfile
import time
import urllib.request
from http.client import HTTPException
from itertools import islice
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .common import github_blob_url, raw_github_url, read_json, repo_slug
from .decl_identity import DeclKey, is_commit, module_info, page_cursor, read_error, valid_location
from .formalization_manifest import canonical_paper_url
from .indexer import build_sqlite_fts, iter_shard_records
from .lean_source import declarations, import_statements, uncomment
from .loogle_engine import GigaLeanLoogleEngine, StaleSnapshotError
from .snapshot import SnapshotManager, lean_version_matches
from .submissions import audit_lean_code
from .verify_loop import hybrid_search as _hybrid_search
from .verify_loop import subgoal_retrieve as _subgoal_retrieve

# Maps Lean 4 top-level module root to canonical GigaLean repository.
MODULE_ROOT_TO_REPO: dict[str, str] = {
    "Init": "leanprover/lean4",
    "Lean": "leanprover/lean4",
    "Std": "leanprover/lean4",
    "Lake": "leanprover/lean4",
    "Mathlib": "leanprover-community/mathlib4",
    "Batteries": "leanprover-community/batteries",
    "TauCeti": "TauCetiProject/TauCeti",
    "TauCetiRoadmap": "TauCetiProject/TauCetiRoadmap",
    "TauCetiRoadmapJobs": "TauCetiProject/TauCetiRoadmapJobs",
    "Cslib": "leanprover/cslib",
    "CslibFrontier": "cslib-community/cslib-frontier",
    "PaperLib": "google-deepmind/formal-papers",
    "Physlib": "leanprover-community/physlib",
    "FLT": "ImperialCollegeLondon/FLT",
    "EquationalTheories": "teorth/equational_theories",
    "PrimeNumberTheoremAnd": "AlexKontorovich/PrimeNumberTheoremAnd",
    "Carleson": "fpvandoorn/carleson",
    "Liquid": "leanprover-community/lean-liquid",
    "FormalConjectures": "google-deepmind/formal-conjectures",
    "TensorLean": "TensorLean/TensorLean",
    "TorchLean": "lean-dojo/TorchLean",
    "TensorLib": "leanprover/TensorLib",
    "SciLean": "lecopivo/SciLean",
    "Hesper": "Verilean/hesper",
    "SuperTensor": "lambdaclass/supertensor_lean",
    "TNLean": "LionSR/TNLean",
    "LeanMLIR": "opencompl/lean-mlir",
    "Sparkle": "Verilean/sparkle",
    "VerilLean": "verilog-proof/VerilLean",
    "Graphiti": "VCA-EPFL/graphiti",
    "CircuitLib": "matthunz/circuitlib",
    "Clean": "Verified-zkEVM/clean",
    "ArkLib": "Verified-zkEVM/ArkLib",
    "ZkLean": "GaloisInc/zkLean",
    "ProvenZK": "reilabs/proven-zk",
    "Lampe": "reilabs/lampe",
    "VR1CS": "lambdaclass/vr1cs_lean",
    "ZkLinalg": "math-inc/ZkLinalg",
    "QuantumInfo": "Timeroot/Lean-QuantumInfo",
    "QECLean": "QECLean/QECLean",
}


def _sanitize_fts_query(query: str) -> str:
    """Turn arbitrary user/agent search text into a safe FTS5 MATCH expression."""
    tokens = re.findall(r"[A-Za-z0-9_]+", query)
    if not tokens:
        return '""'
    # Quote each token with prefix wildcard if >= 3 chars for fast partial matching.
    parts = [f'"{tok}"*' if len(tok) >= 3 else f'"{tok}"' for tok in tokens]
    return " AND ".join(parts)


class GigaLeanRLMEnv:
    """Programmatic REPL environment allowing RLM agents to search, slice, and traverse GigaLean."""

    def __init__(
        self,
        repo_root: Path | str,
        *,
        mirror_root: Path | str | None = None,
        db_path: Path | str | None = None,
        decls_db_path: Path | str | None = None,
        snapshot_manager: SnapshotManager | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.mirror_root = Path(mirror_root).resolve() if mirror_root else None
        self.db_path = Path(db_path).resolve() if db_path else (self.repo_root / ".cache" / "gigalean.db")
        self.loogle = GigaLeanLoogleEngine(
            self.repo_root,
            db_path=decls_db_path,
            snapshot_manager=snapshot_manager,
        )
        self.snapshots = self.loogle.snapshots
        if self.snapshots._explicit_files_db is None:
            self.snapshots._explicit_files_db = self.db_path

    def _ensure_db(self) -> Path:
        db = build_sqlite_fts(self.repo_root, self.db_path, force=False)
        self.snapshots._explicit_files_db = db
        return db

    def snapshot_id(self) -> str:
        """Return the active atomic snapshot identifier shared across all serving endpoints."""
        return self.snapshots.get_active().snapshot_id

    def _repo_map(self) -> dict[str, dict[str, Any]]:
        return self.loogle.repo_map()

    def stats(self) -> dict[str, Any]:
        """Return api/summary.json metrics bound to the active atomic snapshot_id."""
        doc = read_json(self.repo_root / "api" / "summary.json", {})
        if isinstance(doc, dict):
            out = dict(doc)
            out["snapshot_id"] = self.snapshot_id()
            audit_path = self.repo_root / "api" / "dedup_audit.json"
            if audit_path.is_file():
                audit = read_json(audit_path, {})
                if isinstance(audit, dict) and audit:
                    out["dedup_audit"] = audit
            return out
        return {}

    def domains(self) -> list[dict[str, Any]]:
        """Return auto-classified domains sorted by formal file count."""
        tax = read_json(self.repo_root / "api" / "taxonomy.json", {})
        return tax.get("domains", [])

    def repo_info(self, full_name: str) -> dict[str, Any] | None:
        """Return metadata and atomic snapshot-consistent commit SHA for one repository."""
        base = self._repo_map().get(full_name)
        if base is None:
            return None
        handle = self.snapshots.get_active()
        active_sha = handle.indexed_commit_sha_for(full_name)
        if active_sha and active_sha != base.get("head_sha"):
            return {**base, "head_sha": active_sha, "commit_sha": active_sha}
        return base

    def _t3_t0_paths(self) -> tuple[Path, Path]:
        from .t0_corpus import resolve_t0_receipts_db_path
        from .t3_audit import resolve_t3_db_path

        t3_p = resolve_t3_db_path(self.repo_root)
        t0_p = resolve_t0_receipts_db_path(self.repo_root, t3_db_path=t3_p)
        return t3_p, t0_p

    def repos(
        self,
        *,
        tier: str | None = None,
        domain: str | None = None,
        assistant: str | None = None,
        trust_level: str | None = None,
        verified_only: bool = False,
        exclude_flagged: bool = False,
        sorry_free: bool = False,
        t0_only: bool = False,
        max_sorry_ratio: float | None = None,
    ) -> list[dict[str, Any]]:
        """List repositories matching optional tier, domain, assistant, trust, integrity, sorry-free, or T0-only filters."""
        from .t0_corpus import lookup_repos_t0_summary

        sorry_map = self.loogle.repo_sorry_stats_map()
        t3_p, t0_p = self._t3_t0_paths()
        t0_map = lookup_repos_t0_summary(t3_p, t0_p)
        out = []
        for r in self._repo_map().values():
            if tier and r.get("tier") != tier:
                continue
            if assistant and r.get("proof_assistant") != assistant:
                continue
            if domain and r.get("domain_counts", {}).get(domain, 0) <= 0:
                continue
            r_tl = r.get("trust_level", "curated")
            if trust_level and r_tl != trust_level:
                continue
            if verified_only and r_tl not in ("verified_core", "curated"):
                continue
            if exclude_flagged and r.get("integrity_status") == "alert":
                continue
            sstats = sorry_map.get(r["full_name"])
            if sstats:
                s_decls = int(sstats.get("sorry_decls", 0))
                t_decls = int(sstats.get("total_decls", 0))
                if sorry_free and s_decls > 0:
                    continue
                if max_sorry_ratio is not None and t_decls > 0 and (s_decls / t_decls) > float(max_sorry_ratio):
                    continue
                item = {**r, **sstats}
            else:
                item = dict(r)
            t0_info = t0_map.get(r["full_name"])
            if t0_info:
                item.update(t0_info)
            else:
                item.setdefault("t0_verified_files", 0)
                item.setdefault("t0_verified_pct", 0.0)
                item.setdefault("assurance_level", "T5")
            if t0_only and int(item.get("t0_verified_files") or 0) <= 0:
                continue
            out.append(item)
        return sorted(out, key=lambda r: (-r.get("formal_files", 0), r["full_name"]))

    def search(
        self,
        query: str,
        *,
        domain: str | None = None,
        repo: str | None = None,
        assistant: str | None = None,
        tier: str | None = None,
        trust_level: str | None = None,
        verified_only: bool = False,
        exclude_flagged: bool = False,
        sorry_free: bool = True,
        t0_only: bool = False,
        lean_version: str | None = None,
        commit_sha: str | None = None,
        limit: int = 25,
        timing_out: dict[str, float] | None = None,
    ) -> list[dict[str, Any]]:
        """Sub-10ms lock-free FTS5 search across all indexed modules with optional scoped filters."""
        self._ensure_db()
        fts_expr = _sanitize_fts_query(query)
        clauses = ["files_fts MATCH ?"]
        params: list[Any] = [fts_expr]
        if domain:
            clauses.append("domain = ?")
            params.append(domain)
        if repo:
            clauses.append("repo = ?")
            params.append(repo)
        if assistant:
            clauses.append("assistant = ?")
            params.append(assistant)
        if tier:
            clauses.append("tier = ?")
            params.append(tier)
        if trust_level:
            clauses.append("trust_level = ?")
            params.append(trust_level)
        if verified_only:
            clauses.append("trust_level IN ('verified_core', 'curated')")
        needs_post_filter = bool(exclude_flagged or lean_version or commit_sha or sorry_free or t0_only)
        fetch_limit = min(600, int(limit) * 10) if t0_only else (min(500, int(limit) * 6) if needs_post_filter else int(limit))

        t_db = time.monotonic()
        with self.snapshots.acquire() as handle:
            if handle.files_pool is None:
                if timing_out is not None:
                    timing_out["db_ms"] = 0.0
                return []
            sf_col = "sorry_free" if handle.files_has_sorry_free else "'1'"
            q_clauses = list(clauses)
            q_params = list(params)
            if sorry_free and handle.files_has_sorry_free:
                q_clauses.append("sorry_free != '0'")
            q_params.append(fetch_limit)
            sql = (
                f"SELECT repo, path, module, ext, domain, subarea, paper_id, tier, assistant, trust_level, {sf_col}, bm25(files_fts) AS rank "
                f"FROM files_fts WHERE {' AND '.join(q_clauses)} ORDER BY rank LIMIT ?"
            )
            with handle.files_pool.acquire() as conn:
                rows = conn.execute(sql, q_params).fetchall()
            sorry_map = (
                self.loogle.sorry_files_for_candidates([(str(r[0]), str(r[1])) for r in rows])
                if rows
                else {}
            )
            if timing_out is not None:
                timing_out["db_ms"] = round((time.monotonic() - t_db) * 1000.0, 2)

            rmap = self._repo_map()
            csha_filter = (commit_sha or "").strip().lower()
            candidates: list[dict[str, Any]] = []
            for r_name, path, module, ext, dom, sub, pid, t, a, tl, row_sf, rank in rows:
                rmeta = rmap.get(r_name, {})
                if exclude_flagged and rmeta.get("integrity_status") == "alert":
                    continue
                file_sorry_cnt = int(sorry_map.get((str(r_name), str(path)), 0))
                is_file_sorry_free = (file_sorry_cnt == 0) and (str(row_sf) != "0")
                if sorry_free and not is_file_sorry_free:
                    continue
                sha = handle.commit_sha_for(r_name) or rmeta.get("default_branch", "main")
                toolchain = handle.toolchain_for(r_name)
                if lean_version and not lean_version_matches(toolchain, lean_version):
                    continue
                if csha_filter and not (sha.lower() == csha_filter or sha.lower().startswith(csha_filter)):
                    continue
                hit: dict[str, Any] = {
                    "repo": r_name,
                    "path": path,
                    "module": module,
                    "ext": ext,
                    "domain": dom,
                    "subarea": sub,
                    "paper_id": pid or None,
                    "tier": t,
                    "assistant": a,
                    "trust_level": tl,
                    "sorry_free": is_file_sorry_free,
                    "sorry_count": file_sorry_cnt,
                    "head_sha": sha,
                    "commit_sha": sha,
                    "lean_toolchain": toolchain,
                    "snapshot_id": handle.snapshot_id,
                    "url": github_blob_url(r_name, sha, path),
                    "score": round(-float(rank), 4),
                }
                if rmeta.get("integrity_status") and rmeta.get("integrity_status") != "clean":
                    hit["integrity_status"] = rmeta["integrity_status"]
                    if rmeta.get("integrity_flags"):
                        hit["integrity_flags"] = rmeta["integrity_flags"]
                candidates.append(hit)

            from .t0_corpus import assurance_rank_boost, enrich_hits_with_assurance

            t3_p, t0_p = self._t3_t0_paths()
            enrich_hits_with_assurance(candidates, t3_db_path=t3_p, t0_db_path=t0_p)
            if t0_only:
                candidates = [h for h in candidates if h.get("t0_verified")]
            for h in candidates:
                boost = assurance_rank_boost(h.get("assurance_level"))
                if boost:
                    h["score"] = round(float(h["score"]) + boost, 4)
            candidates.sort(key=lambda h: -float(h.get("score") or 0.0))
            results = candidates[: int(limit)]

            if results:
                try:
                    from .analytics import record_search_hits, resolve_analytics_db_path

                    record_search_hits(
                        resolve_analytics_db_path(self.repo_root),
                        [(str(h.get("repo") or ""), str(h.get("path") or "")) for h in results],
                    )
                except Exception:
                    pass
            return results

    def papers(
        self,
        query: str = "",
        *,
        domain: str | None = None,
        limit: int = 25,
        timing_out: dict[str, float] | None = None,
    ) -> list[dict[str, Any]]:
        """Search distinct formalized papers (arXiv, journals, MIT CBA, AFP)."""
        self._ensure_db()
        clauses: list[str] = []
        params: list[Any] = []
        if query.strip():
            clauses.append("papers_fts MATCH ?")
            params.append(_sanitize_fts_query(query))
        if domain:
            clauses.append("primary_domain = ?")
            params.append(domain)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        t_db = time.monotonic()
        with self.snapshots.acquire() as handle:
            if handle.files_pool is None:
                if timing_out is not None:
                    timing_out["db_ms"] = 0.0
                return []
            with handle.files_pool.acquire() as conn:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(papers_fts)").fetchall()}
                has_rich = {"title", "authors", "source_url"}.issubset(cols)
                if has_rich:
                    rows = conn.execute(
                        f"SELECT paper_id, repo, primary_domain, subarea, CAST(file_count AS INTEGER), sample_path, url, title, authors, source_url "
                        f"FROM papers_fts {where} ORDER BY CAST(file_count AS INTEGER) DESC LIMIT ?",
                        params,
                    ).fetchall()
                else:
                    rows = conn.execute(
                        f"SELECT paper_id, repo, primary_domain, subarea, CAST(file_count AS INTEGER), sample_path, url "
                        f"FROM papers_fts {where} ORDER BY CAST(file_count AS INTEGER) DESC LIMIT ?",
                        params,
                    ).fetchall()
        if timing_out is not None:
            timing_out["db_ms"] = round((time.monotonic() - t_db) * 1000.0, 2)

        out_papers: list[dict[str, Any]] = []
        for row in rows:
            pid, repo, dom, sub, fc, sp, url = row[:7]
            title = row[7] if len(row) > 7 else ""
            authors_str = row[8] if len(row) > 8 else ""
            source_url = row[9] if len(row) > 9 else ""
            item: dict[str, Any] = {
                "paper_id": pid,
                "repo": repo,
                "primary_domain": dom,
                "subarea": sub,
                "file_count": fc,
                "sample_path": sp,
                "url": url,
            }
            resolved_src = source_url or canonical_paper_url(pid)
            if resolved_src:
                item["source_url"] = resolved_src
            if title:
                item["title"] = title
            if authors_str:
                item["authors"] = [a.strip() for a in authors_str.split(",") if a.strip()]
            out_papers.append(item)
        return out_papers

    def domain_slice(self, domain_slug: str, limit: int = 100) -> list[dict[str, Any]]:
        """Stream up to `limit` records belonging to one auto-classified domain without building SQLite."""
        domains_idx = read_json(self.repo_root / "index" / "domains.json", {})
        info = domains_idx.get(domain_slug)
        if not info:
            return []
        rmap = self._repo_map()
        out: list[dict[str, Any]] = []
        for entry in info.get("repos", []):
            r_name = entry["repo"]
            sha = (rmap.get(r_name) or {}).get("head_sha") or "main"
            for shard_rel in entry.get("shards", []):
                sp = self.repo_root / shard_rel
                if not sp.exists():
                    continue
                for rec in iter_shard_records(sp):
                    if rec["d"] == domain_slug:
                        out.append(
                            {
                                "repo": r_name,
                                "path": rec["p"],
                                "module": rec["m"],
                                "domain": rec["d"],
                                "subarea": rec["s"],
                                "paper_id": rec.get("pid"),
                                "head_sha": sha,
                                "url": github_blob_url(r_name, sha, rec["p"]),
                            }
                        )
                        if len(out) >= limit:
                            return out
        return out

    def _file_payload(
        self,
        full_name: str,
        rel_path: str,
        head_sha: str | None,
        source: str,
        text: str,
    ) -> dict[str, Any]:
        url = github_blob_url(full_name, head_sha, quote(rel_path)) if head_sha else None
        return {
            "repo": full_name,
            "path": rel_path,
            "head_sha": head_sha,
            "source": source,
            "url": url,
            "text": text,
            "chars": len(text),
            "lines": text.count("\n") + 1,
        }

    def fetch_file(self, full_name: str, rel_path: str, *, revision: str | None = None) -> dict[str, Any]:
        """Fetch raw source text from local Forgejo mirror, LFS .tar.gz bundle, blob cache, or pinned URL."""
        rmeta = self.repo_info(full_name) or {}
        head_sha = revision or rmeta.get("head_sha") or rmeta.get("default_branch", "main")
        clean_path = rel_path.lstrip("/")
        if not valid_location(full_name, clean_path) or not valid_location(full_name, head_sha):
            raise ValueError("Invalid repository, path or revision")
        if revision is not None and (not is_commit(revision) or not rmeta):
            raise ValueError("Invalid pinned revision or repository")

        cache_path = self.repo_root / ".cache" / "blobs" / repo_slug(full_name) / head_sha / clean_path
        if is_commit(head_sha) and cache_path.is_file():
            text = cache_path.read_bytes().decode("utf-8")
            return self._file_payload(full_name, clean_path, head_sha, "blob_cache", text)
        # Preserve offline mirror reads for legacy callers. Never label mutable
        # bytes with the catalog commit or use them for an exact read.
        if self.mirror_root and revision is None:
            for cand in (
                self.mirror_root / full_name / clean_path,
                self.mirror_root / "unpacked" / full_name / clean_path,
                self.mirror_root / full_name.split("/")[-1] / clean_path,
            ):
                if cand.is_file():
                    text = cand.read_text(encoding="utf-8", errors="replace")
                    return self._file_payload(full_name, clean_path, None, "local_mirror", text)

            # 1b. Direct compressed bundle lookup (zero-unpack read from GitHub/Forgejo LFS bundles/*.tar.gz).
            slug = repo_slug(full_name)
            for bundle_path in (
                self.mirror_root / "bundles" / f"{slug}.tar.gz",
                self.mirror_root / f"{slug}.tar.gz",
            ):
                if not bundle_path.is_file():
                    continue
                try:
                    with tarfile.open(bundle_path, "r:gz") as tf:
                        for member_name in (clean_path, f"./{clean_path}"):
                            try:
                                member = tf.getmember(member_name)
                            except KeyError:
                                continue
                            if member.isfile():
                                fh = tf.extractfile(member)
                                if fh is not None:
                                    text = fh.read().decode("utf-8", errors="replace")
                                    return self._file_payload(full_name, clean_path, None, "local_lfs_bundle", text)
                except (tarfile.TarError, OSError):
                    pass

        # Cache only immutable fetches.
        url = raw_github_url(full_name, quote(head_sha), quote(clean_path))
        req = urllib.request.Request(url, headers={"User-Agent": "mit-cba-gigalean-rlm"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
            text = data.decode("utf-8")
        if is_commit(head_sha):
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=cache_path.parent, delete=False) as tmp:
                tmp.write(data)
            Path(tmp.name).replace(cache_path)
        if not is_commit(head_sha):
            return self._file_payload(full_name, clean_path, None, "github_raw", text)
        return self._file_payload(full_name, clean_path, head_sha, "github_raw_pinned", text)

    def type_search(self, query: str, *, include_upstream: bool = True, **filters: Any) -> dict[str, Any]:
        """Return indexed hits with stable IDs, plus optional unpinned upstream results."""
        return self.loogle.search(query, include_loogle=include_upstream, **filters)

    def type_search_batch(self, queries: list[str], *, include_upstream: bool = False, **filters: Any) -> dict[str, Any]:
        """Run up to 16 type-search queries in one batched RPC with Mathlib-first merging."""
        return self.loogle.batch_search(queries, include_loogle=include_upstream, **filters)

    def hybrid_search(self, query: str, **filters: Any) -> dict[str, Any]:
        """Stage 1 (Chat 1.2): Initial hybrid retrieval across declarations, modules, and papers."""
        return _hybrid_search(self, query, **filters)

    def subgoal_retrieve(self, **kwargs: Any) -> dict[str, Any]:
        """Stage 3 (v10 P1): Mid-proof diagnostic-driven batched lemma retrieval."""
        return _subgoal_retrieve(self, **kwargs)

    def get_decl(self, decl_id: str, *, timing_out: dict[str, float] | None = None) -> dict[str, Any]:
        """Revalidate the indexed location on every read against the active immutable snapshot."""
        key = DeclKey.decode(decl_id)
        if not key or not self.repo_info(key.repo):
            return read_error("unknown_decl")
        t_db = time.monotonic()
        try:
            row = self.loogle.lookup_decl(key)
            if timing_out is not None:
                timing_out["db_ms"] = round((time.monotonic() - t_db) * 1000.0, 2)
            if not row:
                return read_error("unknown_decl")
            src = self.fetch_file(key.repo, key.path, revision=key.sha)
        except (StaleSnapshotError, LookupError, OSError, HTTPException, ValueError):
            if timing_out is not None:
                timing_out["db_ms"] = round((time.monotonic() - t_db) * 1000.0, 2)
            return read_error("stale_snapshot")
        if src["head_sha"] != key.sha:
            return read_error("stale_snapshot")
        kind, sorry_free, alias_target = row
        lines = list(uncomment(src["text"]))
        # A repaired ID must validate against its canonical scope, even when the
        # old token happens to match the unqualified spelling in the source.
        item = next(declarations(lines, key.line, indexed_name=None if alias_target else key.name), None)
        if not item or (item["line"], item["qualified_name"], item["kind"]) != (key.line, alias_target or key.name, kind):
            return read_error("stale_snapshot")
        if item["header_status"] != "complete":
            return {**read_error("uncertain_header"), "header_status": "uncertain"}
        handle = self.snapshots.get_active()
        paper_link = self.loogle.paper_resolver.resolve(
            key.repo,
            key.path,
            self.repo_info(key.repo),
            decl_name=key.name,
        )
        from .t0_corpus import enrich_hits_with_assurance

        compiled = self.loogle.lookup_compiled_type(key.name, repo=key.repo)
        decl_out: dict[str, Any] = {
            "ok": True, "decl_id": decl_id, "pinned": True,
            "repo": key.repo, "path": key.path, "head_sha": key.sha, "commit_sha": key.sha,
            "lean_toolchain": handle.toolchain_for(key.repo),
            "snapshot_id": handle.snapshot_id,
            "line": key.line,
            **module_info(key.repo, key.path),
            "url": f"{src['url']}#L{key.line}", "name": key.name, "kind": kind,
            "is_private": bool(item.get("is_private", False)),
            "source_header": item["signature"], "header_status": "complete",
            "elaborated_type": compiled["elaborated_type"] if compiled else None,
            "sorry_free": sorry_free, "sorry_scan_scope": "indexed_syntax_window",
            "transitive_status": "unknown",
            **(paper_link or {}),
        }
        if compiled:
            decl_out["compiled_const_deps"] = compiled.get("const_deps") or []
            decl_out["compiled_toolchain"] = compiled.get("lean_toolchain")
        t3_p, t0_p = self._t3_t0_paths()
        enrich_hits_with_assurance([decl_out], t3_db_path=t3_p, t0_db_path=t0_p)
        return decl_out

    def _read_source(self, repo: str, path: str, text: str | None) -> dict[str, Any]:
        if text is not None:
            # Inline Python input is useful offline but has no authenticated Git revision.
            return {"text": text, "head_sha": None, "url": None}
        try:
            return self.fetch_file(repo, path)
        except (OSError, HTTPException, UnicodeError):
            return read_error("source_unavailable")
        except ValueError:
            return read_error("invalid_location")

    def read_decls(
        self,
        full_name: str,
        rel_path: str,
        *,
        text: str | None = None,
        max_decls: int = 200,
        cursor: str | None = None,
        after_id: int | None = None,
    ) -> dict[str, Any]:
        """Read a page of source headers. Supports keyset pagination via `cursor` or `after_id` (line)."""
        if type(max_decls) is not int or max_decls < 1:
            return read_error("invalid_page_size")
        start = 1
        revision = (self.repo_info(full_name) or {}).get("head_sha") or ""
        if cursor is not None:
            if not isinstance(cursor, str) or not re.fullmatch(r"glp1\.[1-9][0-9]{0,9}(\.[a-f0-9]{64}){2}", cursor):
                return read_error("invalid_cursor")
            _, number, expected_digest, _ = cursor.split(".")
            start = int(number)
            if cursor != page_cursor(full_name, rel_path, revision, expected_digest, start):
                return read_error("invalid_cursor")
        elif after_id is not None:
            if type(after_id) is not int or after_id < 0:
                return read_error("invalid_cursor")
            start = after_id + 1
        src = self._read_source(full_name, rel_path, text)
        if "error" in src:
            return src
        text, head_sha = src["text"], src["head_sha"]
        digest = hashlib.sha256(text.encode()).hexdigest()

        def token(line: int) -> str:
            return page_cursor(full_name, rel_path, head_sha or revision, digest, line)

        if cursor is not None and token(start) != cursor:
            return read_error("invalid_cursor")
        lines = list(uncomment(text))
        decls = list(islice(declarations(lines, start), max_decls + 1))
        if cursor is not None and (not decls or decls[0]["line"] != start):
            return read_error("invalid_cursor")
        next_cursor = token(decls.pop()["line"]) if len(decls) > max_decls else None
        slice_chars = sum(len(d["signature"]) + len(",".join(d["attributes"])) for d in decls)
        audit = audit_lean_code(text, cleaned_lines=lines) if rel_path.endswith(".lean") else None
        handle = self.snapshots.get_active()
        paper_link = self.loogle.paper_resolver.resolve(
            full_name,
            rel_path,
            self.repo_info(full_name),
        )
        from .t0_corpus import enrich_hits_with_assurance

        out_doc = {
            "repo": full_name,
            "path": rel_path,
            "head_sha": head_sha,
            "commit_sha": head_sha,
            "lean_toolchain": handle.toolchain_for(full_name),
            "snapshot_id": handle.snapshot_id,
            "url": src["url"],
            **(paper_link or {}),
            "raw_chars": len(text),
            "raw_lines": len(lines),
            "decl_count": len(decls),
            "truncated": next_cursor is not None,
            "next_cursor": next_cursor,
            "last_line": decls[-1]["line"] if decls else None,
            "slice_chars": slice_chars,
            "compression_ratio": round(len(text) / max(slice_chars, 1), 2),
            "sorry_count": len(audit["sorry_lines"]) if audit else 0,
            "sorry_free": audit["sorry_free"] if audit else True,
            "sorry_scan_scope": "file_syntax" if audit else "unavailable",
            "transitive_status": "unknown",
            "axiom_count": (len(audit["axioms"]) + len(audit["megatheorem_lines"])) if audit else 0,
            "axiom_free": audit["axiom_free"] if audit else True,
            "declarations": decls,
        }
        t3_p, t0_p = self._t3_t0_paths()
        enrich_hits_with_assurance([out_doc], t3_db_path=t3_p, t0_db_path=t0_p)
        return out_doc

    def imports(self, full_name: str, rel_path: str, *, text: str | None = None) -> dict[str, Any]:
        """Preserve repeated imports, source order, line numbers and visibility modifiers."""
        src = self._read_source(full_name, rel_path, text)
        if "error" in src:
            return src
        imps = list(import_statements(list(uncomment(src["text"]))))
        for item in imps:
            root = item["module"].split(".", 1)[0]
            item["resolved_repo"] = full_name if root in ("Paper", "Papers") else MODULE_ROOT_TO_REPO.get(root)
        return {
            "repo": full_name, "path": rel_path, "head_sha": src["head_sha"],
            **module_info(full_name, rel_path), "import_count": len(imps), "imports": imps,
        }

    def megatheorems(self, full_name: str, rel_path: str, *, text: str | None = None) -> dict[str, Any]:
        """List @[megatheorem], @[megatheorem_corollary], and axiom declarations in a module."""
        parsed = self.read_decls(full_name, rel_path, text=text, max_decls=500)
        if "error" in parsed:
            return parsed
        flagged = []
        for d in parsed["declarations"]:
            attrs = d.get("attributes", [])
            is_mega = any("megatheorem" in a for a in attrs)
            is_axiom = d["kind"] == "axiom"
            if is_mega or is_axiom:
                flagged.append(d)
        return {
            "repo": full_name,
            "path": rel_path,
            "head_sha": parsed["head_sha"],
            "flagged_count": len(flagged),
            "flagged_declarations": flagged,
        }

    def prompt_summary(self) -> str:
        """Return compact <2 KB system-prompt cheat sheet for an RLM root agent."""
        s = self.stats()
        top_doms = ", ".join(f"{k}={v:,}" for k, v in list(s.get("domain_counts", {}).items())[:8])
        return (
            f"# GigaLean RLM Environment ({s.get('checked_at_utc', 'unknown')})\n"
            f"- Lean 4 files: {s.get('lean4_total_files', 0):,} | Grand total: {s.get('grand_total_formal_files', 0):,} across {s.get('total_repositories', 0)} repos\n"
            f"- Formalized papers: {s.get('total_formalized_papers', 0):,} (+{s.get('afp_entries', 0):,} AFP) | MIT CBA Lean: {s.get('mit_cba_lean_files', 0):,}\n"
            f"- Top domains: {top_doms}\n"
            "Available REPL methods on `env`:\n"
            "  env.search(query, domain=None, repo=None, assistant=None, tier=None, trust_level=None, verified_only=False, limit=25)\n"
            "  env.papers(query='', domain=None, limit=25)\n"
            "  env.domain_slice(domain_slug, limit=100)\n"
            "  env.type_search(query, include_upstream=False)  # pinned local hits have decl_id\n"
            "  env.get_decl(decl_id)            # exact source header, retry search on stale_snapshot\n"
            "  env.read_decls(repo, path, cursor=None)  # pass next_cursor while truncated\n"
            "  env.imports(repo, path)           # resolve upstream import DAG\n"
            "  env.megatheorems(repo, path)      # inspect @[megatheorem] / axiom leaves\n"
            "  env.fetch_file(repo, path)        # check head_sha before using full source\n"
            "Strategy: ALWAYS narrow candidates with env.search / env.domain_slice / env.read_decls FIRST; invoke recursive sub-calls only on verified candidate modules.\n"
        )
