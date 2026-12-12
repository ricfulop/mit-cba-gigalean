"""Layer 2: Recursive Language Model (RLM) REPL environment over MIT CBA GigaLean."""

from __future__ import annotations

import re
import sqlite3
import tarfile
import urllib.request
from pathlib import Path
from typing import Any

from .common import github_blob_url, raw_github_url, read_json, repo_slug
from .indexer import build_sqlite_fts, iter_shard_records
from .submissions import audit_lean_code

# Maps Lean 4 top-level module root to canonical GigaLean repository.
MODULE_ROOT_TO_REPO: dict[str, str] = {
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

_LEAN_DECL_RE = re.compile(
    r"^\s*(?:(?:private|protected|noncomputable|unsafe|partial)\s+)*"
    r"(theorem|lemma|def|abbrev|structure|class|inductive|axiom|instance|opaque|theorem\*?)\s+"
    r"([A-Za-z0-9_'.]+)"
)
_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z0-9_.]+)")
_ATTR_RE = re.compile(r"^\s*@\[([^\]]+)\]")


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
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.mirror_root = Path(mirror_root).resolve() if mirror_root else None
        self.db_path = Path(db_path).resolve() if db_path else (self.repo_root / ".cache" / "gigalean.db")
        self._repos_by_name: dict[str, dict[str, Any]] | None = None

    def _ensure_db(self) -> Path:
        return build_sqlite_fts(self.repo_root, self.db_path, force=False)

    def _repo_map(self) -> dict[str, dict[str, Any]]:
        if self._repos_by_name is None:
            doc = read_json(self.repo_root / "api" / "repos.json", {})
            self._repos_by_name = {r["full_name"]: r for r in doc.get("repositories", [])}
        return self._repos_by_name

    def stats(self) -> dict[str, Any]:
        """Return api/summary.json metrics."""
        return read_json(self.repo_root / "api" / "summary.json", {})

    def domains(self) -> list[dict[str, Any]]:
        """Return auto-classified domains sorted by formal file count."""
        tax = read_json(self.repo_root / "api" / "taxonomy.json", {})
        return tax.get("domains", [])

    def repo_info(self, full_name: str) -> dict[str, Any] | None:
        """Return metadata and pinned SHA record for one repository."""
        return self._repo_map().get(full_name)

    def repos(
        self,
        *,
        tier: str | None = None,
        domain: str | None = None,
        assistant: str | None = None,
        trust_level: str | None = None,
        verified_only: bool = False,
        exclude_flagged: bool = False,
    ) -> list[dict[str, Any]]:
        """List repositories matching optional tier, domain, assistant, trust, or integrity filters."""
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
            out.append(r)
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
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Sub-10ms FTS5 search across all indexed modules with optional scoped filters."""
        db = self._ensure_db()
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
        fetch_limit = int(limit) * 2 if exclude_flagged else int(limit)
        params.append(fetch_limit)

        sql = (
            "SELECT repo, path, module, ext, domain, subarea, paper_id, tier, assistant, trust_level, bm25(files_fts) AS rank "
            f"FROM files_fts WHERE {' AND '.join(clauses)} ORDER BY rank LIMIT ?"
        )
        conn = sqlite3.connect(str(db))
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()

        rmap = self._repo_map()
        results: list[dict[str, Any]] = []
        for r_name, path, module, ext, dom, sub, pid, t, a, tl, rank in rows:
            rmeta = rmap.get(r_name, {})
            if exclude_flagged and rmeta.get("integrity_status") == "alert":
                continue
            sha = rmeta.get("head_sha") or rmeta.get("default_branch", "main")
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
                "head_sha": sha,
                "url": github_blob_url(r_name, sha, path),
                "score": round(-float(rank), 4),
            }
            if rmeta.get("integrity_status") and rmeta.get("integrity_status") != "clean":
                hit["integrity_status"] = rmeta["integrity_status"]
                if rmeta.get("integrity_flags"):
                    hit["integrity_flags"] = rmeta["integrity_flags"]
            results.append(hit)
            if len(results) >= int(limit):
                break
        return results

    def papers(
        self,
        query: str = "",
        *,
        domain: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Search distinct formalized papers (arXiv, journals, MIT CBA, AFP)."""
        db = self._ensure_db()
        conn = sqlite3.connect(str(db))
        try:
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
            rows = conn.execute(
                f"SELECT paper_id, repo, primary_domain, subarea, CAST(file_count AS INTEGER), sample_path, url "
                f"FROM papers_fts {where} ORDER BY CAST(file_count AS INTEGER) DESC LIMIT ?",
                params,
            ).fetchall()
        finally:
            conn.close()

        return [
            {
                "paper_id": pid,
                "repo": repo,
                "primary_domain": dom,
                "subarea": sub,
                "file_count": fc,
                "sample_path": sp,
                "url": url,
            }
            for pid, repo, dom, sub, fc, sp, url in rows
        ]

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

    @staticmethod
    def _file_payload(
        full_name: str,
        rel_path: str,
        head_sha: str,
        source: str,
        text: str,
    ) -> dict[str, Any]:
        return {
            "repo": full_name,
            "path": rel_path,
            "head_sha": head_sha,
            "source": source,
            "url": github_blob_url(full_name, head_sha, rel_path),
            "text": text,
            "chars": len(text),
            "lines": text.count("\n") + 1,
        }

    def fetch_file(self, full_name: str, rel_path: str) -> dict[str, Any]:
        """Fetch raw source text from local Forgejo mirror, LFS .tar.gz bundle, blob cache, or pinned URL."""
        rmeta = self._repo_map().get(full_name, {})
        head_sha = rmeta.get("head_sha") or rmeta.get("default_branch", "main")
        clean_path = rel_path.lstrip("/")

        # 1. Local directory mirror or unpacked LFS corpus fast-path.
        if self.mirror_root:
            for cand in (
                self.mirror_root / full_name / clean_path,
                self.mirror_root / "unpacked" / full_name / clean_path,
                self.mirror_root / full_name.split("/")[-1] / clean_path,
            ):
                if cand.is_file():
                    text = cand.read_text(encoding="utf-8", errors="replace")
                    return self._file_payload(full_name, clean_path, head_sha, "local_mirror", text)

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
                                    return self._file_payload(full_name, clean_path, head_sha, "local_lfs_bundle", text)
                except (tarfile.TarError, OSError):
                    pass

        # 2. Local pinned-SHA blob cache for fast repeated RLM sub-calls.
        cache_path = self.repo_root / ".cache" / "blobs" / repo_slug(full_name) / head_sha / clean_path
        if cache_path.is_file():
            text = cache_path.read_text(encoding="utf-8", errors="replace")
            return self._file_payload(full_name, clean_path, head_sha, "blob_cache", text)

        # 3. Immutable pinned-SHA remote fetch.
        url = raw_github_url(full_name, head_sha, clean_path)
        req = urllib.request.Request(url, headers={"User-Agent": "mit-cba-gigalean-rlm"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode("utf-8", errors="replace")
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(text, encoding="utf-8")
        return self._file_payload(full_name, clean_path, head_sha, "github_raw_pinned", text)

    def read_decls(
        self,
        full_name: str,
        rel_path: str,
        *,
        text: str | None = None,
        max_decls: int = 200,
    ) -> dict[str, Any]:
        """Extract declaration headers/signatures without proof bodies for low-token RLM inspection."""
        if text is None:
            fetched = self.fetch_file(full_name, rel_path)
            text = fetched["text"]
            head_sha = fetched["head_sha"]
            url = fetched["url"]
        else:
            rmeta = self._repo_map().get(full_name, {})
            head_sha = rmeta.get("head_sha") or "main"
            url = github_blob_url(full_name, head_sha, rel_path)

        lines = text.splitlines()
        decls: list[dict[str, Any]] = []
        pending_attrs: list[str] = []
        i = 0
        while i < len(lines) and len(decls) < max_decls:
            line = lines[i]
            attr_m = _ATTR_RE.match(line)
            if attr_m:
                pending_attrs.extend(a.strip() for a in attr_m.group(1).split(","))
                i += 1
                continue
            m = _LEAN_DECL_RE.match(line)
            if m:
                kind, name = m.group(1), m.group(2)
                sig_lines = [line]
                j = i + 1
                # Capture multi-line theorem signature up to proof body delimiter (`:=` or `where`).
                while j < len(lines) and j < i + 16:
                    cur = sig_lines[-1]
                    if ":=" in cur or re.search(r"\bwhere\s*$", cur):
                        break
                    nxt = lines[j]
                    if not nxt.strip() or _LEAN_DECL_RE.match(nxt) or _ATTR_RE.match(nxt):
                        break
                    sig_lines.append(nxt)
                    j += 1
                raw_sig = "\n".join(sig_lines)
                header = raw_sig.split(":= by")[0].split(":=")[0].strip()
                if len(header) > 600:
                    header = header[:597] + "..."
                decls.append(
                    {
                        "line": i + 1,
                        "kind": kind,
                        "name": name,
                        "attributes": pending_attrs,
                        "signature": header,
                    }
                )
                pending_attrs = []
                i = max(i + 1, j)
                continue
            if line.strip() and not line.strip().startswith("--"):
                pending_attrs = []
            i += 1

        raw_chars = len(text)
        slice_chars = sum(len(d["signature"]) + len(",".join(d["attributes"])) for d in decls)
        ratio = round(raw_chars / max(slice_chars, 1), 2)
        audit = audit_lean_code(text) if rel_path.endswith(".lean") else None
        return {
            "repo": full_name,
            "path": rel_path,
            "head_sha": head_sha,
            "url": url,
            "raw_chars": raw_chars,
            "raw_lines": len(lines),
            "decl_count": len(decls),
            "slice_chars": slice_chars,
            "compression_ratio": ratio,
            "sorry_count": len(audit["sorry_lines"]) if audit else 0,
            "sorry_free": audit["sorry_free"] if audit else True,
            "axiom_count": (len(audit["axioms"]) + len(audit["megatheorem_lines"])) if audit else 0,
            "axiom_free": audit["axiom_free"] if audit else True,
            "declarations": decls,
        }

    def imports(self, full_name: str, rel_path: str, *, text: str | None = None) -> dict[str, Any]:
        """Extract explicit imports and resolve target GigaLean repositories where known."""
        if text is None:
            text = self.fetch_file(full_name, rel_path)["text"]
        imps: list[dict[str, str | None]] = []
        for idx, line in enumerate(text.splitlines(), 1):
            m = _IMPORT_RE.match(line)
            if m:
                mod = m.group(1)
                root_pkg = mod.split(".", 1)[0]
                target_repo = MODULE_ROOT_TO_REPO.get(root_pkg)
                if target_repo is None and root_pkg in ("Paper", "Papers"):
                    target_repo = full_name
                imps.append({"line": str(idx), "module": mod, "resolved_repo": target_repo})
            elif line.strip() and not line.strip().startswith(("--", "/-")):
                if imps:
                    break
        return {"repo": full_name, "path": rel_path, "import_count": len(imps), "imports": imps}

    def megatheorems(self, full_name: str, rel_path: str, *, text: str | None = None) -> dict[str, Any]:
        """List @[megatheorem], @[megatheorem_corollary], and axiom declarations in a module."""
        parsed = self.read_decls(full_name, rel_path, text=text, max_decls=500)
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
            "  env.read_decls(repo, path)        # header signatures only (saves ~5-20x tokens)\n"
            "  env.imports(repo, path)           # resolve upstream import DAG\n"
            "  env.megatheorems(repo, path)      # inspect @[megatheorem] / axiom leaves\n"
            "  env.fetch_file(repo, path)        # full raw file at pinned commit SHA\n"
            "Strategy: ALWAYS narrow candidates with env.search / env.domain_slice / env.read_decls FIRST; invoke recursive sub-calls only on verified candidate modules.\n"
        )
