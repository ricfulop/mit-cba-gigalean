"""Deterministic Markdown directory, README, llms.txt, and AGENTS.md renderer."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from .common import github_blob_url, read_json, repo_slug


def _fmt_bytes(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024 * 1024:
        return f"{num_bytes / (1024 ** 3):.2f} GB"
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 ** 2):.2f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes} B"


def _fmt_kb(kb: int) -> str:
    return _fmt_bytes(int(kb) * 1024)


def _fmt_delta(val: int) -> str:
    if val > 0:
        return f"+{val:,}"
    return f"{val:,}"


def _sync_markdown_dir(target_dir: Path, files: dict[str, str]) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    for existing in target_dir.glob("*.md"):
        if existing.name not in files:
            existing.unlink()
    for name, content in files.items():
        (target_dir / name).write_text(content, encoding="utf-8")


def render_all(repo_root: Path) -> None:
    """Render README.md, llms.txt, AGENTS.md, and browsable directory/**/*.md."""
    registry = read_json(repo_root / "config" / "registry.json", {})
    summary = read_json(repo_root / "api" / "summary.json", {})
    repos_doc = read_json(repo_root / "api" / "repos.json", {})
    taxonomy = read_json(repo_root / "api" / "taxonomy.json", {})
    changes = read_json(repo_root / "api" / "changes.json", {})

    repos: list[dict[str, Any]] = repos_doc.get("repositories", [])
    domains: list[dict[str, Any]] = taxonomy.get("domains", [])
    tier_meta_by_slug = {t["slug"]: t for t in registry.get("tiers", [])}

    _render_readme(repo_root, registry, summary, repos, domains, changes, tier_meta_by_slug)
    _render_llms_txt(repo_root, summary, repos, domains)
    _render_agents_md(repo_root, summary)
    _render_directory(repo_root, registry, summary, repos, domains, tier_meta_by_slug)


def _render_readme(
    repo_root: Path,
    registry: dict[str, Any],
    summary: dict[str, Any],
    repos: list[dict[str, Any]],
    domains: list[dict[str, Any]],
    changes: dict[str, Any],
    tier_meta_by_slug: dict[str, dict[str, Any]],
) -> None:
    deltas = summary.get("deltas_since_previous", {})
    grand_total = max(1, int(summary.get("grand_total_formal_files", 0)))
    lean4_total = int(summary.get("lean4_total_files", 0))
    upstream_lean4_kb = int(summary.get("upstream_size_kb_lean4", 0))
    upstream_all_kb = int(summary.get("upstream_size_kb_all", 0))
    idx_bytes = int(summary.get("index_gz_bytes", 0))
    comp_ratio = (upstream_lean4_kb * 1024 / max(idx_bytes, 1)) if upstream_lean4_kb else 0.0

    lines: list[str] = [
        "# MIT CBA GigaLean Repository",
        "",
        "**A continually auto-updated, auto-classified, agent-searchable megarepo and 3-layer RLM–VBM inference substrate linking the global Lean 4 & formal proof ecosystem.**",
        "",
        f"> **Last Sync:** `{summary.get('checked_at_utc', '')}` · **Tracked Repositories:** `{summary.get('total_repositories', 0)}` · **Auto-Classified Domains:** `{summary.get('domain_count', 0)}` · **Search Index:** `{_fmt_bytes(idx_bytes)}` (`{comp_ratio:,.0f}x` smaller than Lean 4 upstream git history)",
        "",
        "---",
        "",
        "## Live Corpus Totals",
        "",
        "| Headline Metric | Exact Count | Delta (Prev Sync) | Notes |",
        "|---|---:|---:|---|",
        f"| **Lean 4 `.lean` Files** | **{lean4_total:,}** | `{_fmt_delta(deltas.get('lean4_files_delta', 0))}` | Across {summary.get('lean4_repositories', 0)} Lean 4 repositories (`truncated: false`) |",
        f"| **Grand Total Formal Proof Files** | **{summary.get('grand_total_formal_files', 0):,}** | `{_fmt_delta(deltas.get('grand_total_delta', 0))}` | Lean 4 + Isabelle AFP + Rocq MathComp + Metamath |",
        f"| **Tracked Repositories** | **{summary.get('total_repositories', 0)}** | `{_fmt_delta(deltas.get('repos_delta', 0))}` | Incl. {summary.get('formal_papers_period_repos', 0)} `google-deepmind/formal-papers-*` period archives |",
        f"| **Distinct Formalized Papers** | **{summary.get('total_formalized_papers', 0):,}** | `{_fmt_delta(deltas.get('papers_delta', 0))}` | Plus **{summary.get('afp_entries', 0):,}** Isabelle AFP entries |",
        f"| **MIT CBA Lean 4 Files** | **{summary.get('mit_cba_lean_files', 0):,}** | — | [`ricfulop/fuzzy-null-cone-gravity`](directory/by-repo/ricfulop__fuzzy-null-cone-gravity.md) |",
        f"| **PaperLib `@[megatheorem]` Axioms** | **{summary.get('megatheorem_decl_files', 0):,}** | `{_fmt_delta(deltas.get('megatheorem_decl_delta', 0))}` | `{summary.get('megatheorem_corollary_files', 0):,}` corollary files tagged |",
        f"| **All Repository Files (Any Ext.)** | **{summary.get('total_all_repo_files', 0):,}** | — | Untruncated `git ls-tree` across all linked heads |",
        f"| **Upstream Source Mirror Footprint** | **{_fmt_kb(upstream_lean4_kb)}** (Lean 4) | — | **{_fmt_kb(upstream_all_kb)}** all {summary.get('total_repositories', len(repos))} repos; compressed index is **{_fmt_bytes(idx_bytes)}** |",
        "",
    ]

    # Featured MIT CBA section
    mit_repos = [r for r in repos if r["tier"] == "mit-cba"]
    if mit_repos:
        lines.extend(["## MIT CBA Original Formalizations", ""])
        for r in mit_repos:
            sha10 = (r.get("head_sha") or "")[:10]
            lines.append(
                f"- **[`{r['full_name']}`]({r['html_url']})** (`{r['formal_files']:,}` `.lean` files · `{r.get('license', 'MIT')}` · `head` `{sha10}` · toolchain `{r.get('lean_toolchain') or 'Lean 4'}`) — {r.get('description') or r.get('notes', '')} ([directory](directory/by-repo/{repo_slug(r['full_name'])}.md))"
            )
            subs = ", ".join(f"{s['subarea']} ({s['count']})" for s in r.get("top_subareas", [])[:8])
            if subs:
                lines.append(f"  - Modules: {subs}")
        lines.append("")

    # Three-Layer RLM-VBM Architecture & Technical Paper
    lines.extend(
        [
            "## Three-Layer RLM–VBM Architecture & Technical Paper",
            "",
            "1. **Layer 1 — Continually Auto-Updated Index & Optional Forgejo Source Mirror:** Blobless partial-clone crawler + deterministic `mtime=0` per-repo `.jsonl.gz` shards + multi-signal domain autoclassifier + `api/*.json`.",
            "2. **Layer 2 — RLM Inference REPL (`gigalean/rlm_env.py`):** Exposes `search()`, `papers()`, `domain_slice()`, `type_search()`, `get_decl()`, `read_decls()`, `imports()`, and `megatheorems()` for Recursive Language Models (narrow with FTS5/metadata first; invoke recursive sub-calls only on verified candidate modules).",
            "3. **Layer 3 — VBM Verified Persistence & Retraction (`gigalean/vbm_bridge.py`):** Stores Lean-verified cross-repo bridges pinned to exact upstream SHAs in the Verified Block Model (VBM) store and cascades retractions cleanly whenever upstream repos or `@[megatheorem]` statuses shift.",
            "",
            "- [GigaLean: Toward a Global Library of Formal Knowledge (preprint v5, PDF)](paper/gigalean_paper.pdf) · [LaTeX for the earlier draft](paper/gigalean_paper.tex)",
            "- **Agent Guide & Single-Fetch Discovery:** [AGENTS.md](AGENTS.md) · [llms.txt](llms.txt) · [Interactive Web Search UI](docs/index.html)",
            "",
        ]
    )

    # Auto-classified domain table
    lines.extend(
        [
            "## Auto-Classified Domain Directory",
            "",
            "Browse the full taxonomy in [`directory/`](directory/README.md) or query via `python3 scripts/gigalean.py search \"<query>\" --domain <slug>`.",
            "",
            "| Domain | Formal Files | Share | Repos | Directory |",
            "|---|---:|---:|---:|---|",
        ]
    )
    for d in domains:
        pct = 100.0 * d["formal_files"] / grand_total
        lines.append(
            f"| [{d['label']}](directory/by-domain/{d['slug']}.md) (`{d['slug']}`) | {d['formal_files']:,} | {pct:.2f}% | {d['repo_count']} | [`by-domain/{d['slug']}.md`](directory/by-domain/{d['slug']}.md) |"
        )
    lines.append("")

    # Classifier provenance
    cm = summary.get("classifier_method_counts", {})
    if cm:
        lines.append(
            f"**Classification signals:** `namespace` = `{cm.get('namespace', 0):,}` · `keyword` = `{cm.get('keyword', 0):,}` · `repo_prior` = `{cm.get('repo_prior', 0):,}`"
        )
        lines.append("")

    # Tiered Repository Registry
    lines.extend(["## Linked Repositories by Tier", ""])
    repos_by_tier: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in repos:
        repos_by_tier[r["tier"]].append(r)

    for tier_cfg in registry.get("tiers", []):
        tslug = tier_cfg["slug"]
        t_repos = repos_by_tier.get(tslug, [])
        if not t_repos:
            continue
        t_total = sum(r["formal_files"] for r in t_repos)
        lines.extend(
            [
                f"### {tier_cfg['label']} ({len(t_repos)} repos · {t_total:,} formal files)",
                "",
                "| Repository | Assistant | Trust | Formal Files | Papers | Primary Domain | Pinned Head | Directory |",
                "|---|---|---|---|---:|---|---|---|",
            ]
        )
        for r in t_repos:
            sha = (r.get("head_sha") or "")[:8] or "n/a"
            sha_link = f"[`{sha}`]({r['html_url']}/tree/{r['head_sha']})" if r.get("head_sha") else "`n/a`"
            pcount = f"{r['paper_count']:,}" if r.get("paper_count") else "—"
            tl = r.get("trust_level", "curated")
            lines.append(
                f"| [`{r['full_name']}`]({r['html_url']}) | `{r['proof_assistant']}` | `{tl}` | {r['formal_files']:,} | {pcount} | `{r.get('primary_domain', '')}` | {sha_link} | [`card`](directory/by-repo/{repo_slug(r['full_name'])}.md) |"
            )
        lines.append("")

    # Agent Quickstart
    lines.extend(
        [
            "## Quickstart for Agents & Humans",
            "",
            "```bash",
            "# Build/query the <10ms local SQLite FTS5 search index over all formal files",
            "python3 scripts/gigalean.py stats",
            "python3 scripts/gigalean.py search \"graviton\" --limit 10",
            "python3 scripts/gigalean.py search \"Navier\" --domain analysis --limit 10",
            "python3 scripts/gigalean.py papers \"2601\" --limit 10",
            "",
            "# Extract theorem/axiom declarations only (zero-bloat RLM slice) & check imports",
            "python3 scripts/gigalean.py decls ricfulop/fuzzy-null-cone-gravity paper1/lean4/lean4_path2_uv_completion.lean",
            "python3 scripts/gigalean.py imports google-deepmind/formal-papers PaperLib/Analysis/Basic.lean",
            "",
            "# Mirror all Lean 4 upstream repos (4.84 GB) onto CBA Forgejo for LAN-speed RLM inference",
            "python3 scripts/setup_forgejo_mirrors.py --host forge.cba.mit.edu --owner ric.fulop --dry-run",
            "```",
            "",
        ]
    )

    (repo_root / "README.md").write_text("\n".join(lines), encoding="utf-8")


def _render_llms_txt(
    repo_root: Path,
    summary: dict[str, Any],
    repos: list[dict[str, Any]],
    domains: list[dict[str, Any]],
) -> None:
    lines = [
        "# MIT CBA GigaLean Repository",
        "",
        f"> Continually auto-updated, auto-classified index of {summary.get('lean4_total_files', 0):,} Lean 4 files ({summary.get('grand_total_formal_files', 0):,} total formal proof files across {summary.get('total_repositories', 0)} repositories, {summary.get('total_formalized_papers', 0):,} formalized papers, and {summary.get('mit_cba_lean_files', 0):,} MIT CBA Lean files). Last sync: {summary.get('checked_at_utc', '')}.",
        "",
        "## Live Hosted REST API (https://api.gigalean.org)",
        "- [OpenAPI 3.1 Specification (Typed Schemas)](https://api.gigalean.org/api/openapi.json): Full machine-readable schemas for all REST, submission, and MCP endpoints",
        "- `GET https://api.gigalean.org/api/v1/health`: Service health check and MCP endpoint metadata",
        "- `GET https://api.gigalean.org/api/v1/stats`: Live corpus totals, domain counts, and sync deltas",
        f"- `GET https://api.gigalean.org/api/v1/domains`: {len(domains)} formal proof domains with counts and top repositories",
        "- `GET https://api.gigalean.org/api/v1/repos?tier=&domain=&assistant=`: Filterable repository catalog with pinned commit SHAs",
        "- `GET https://api.gigalean.org/api/v1/search?q=<query>&domain=&repo=&assistant=&tier=&limit=25`: Sub-10ms SQLite FTS5 search over all formal modules",
        "- `GET https://api.gigalean.org/api/v1/typesearch?q=<pattern>&repo=&domain=&kind=&include_upstream=true&limit=25`: Type Search — Lean 4 declaration, type-signature & conclusion (`|- ...`, `(?a -> ?b) -> List ?a -> List ?b`, `\"substr\"`) search across GigaLean decl shards + optional live Mathlib4 `.olean` pass-through",
        "- `GET https://api.gigalean.org/api/v1/typesearch/stats`: Indexed Lean 4 declaration count and repository coverage for Type Search",
        "- `GET https://api.gigalean.org/api/v1/papers?q=&domain=&limit=25`: Search formalized research papers and Isabelle AFP entries",
        "- `GET https://api.gigalean.org/api/v1/decl?decl_id=<id>` reads one complete proof-free source header at the indexed SHA. Retry type search on `stale_snapshot`.",
        "- `GET https://api.gigalean.org/api/v1/decls?repo=<owner/repo>&path=<relpath>&max_decls=200` returns source headers. Omit cursor initially, then pass `next_cursor` while `truncated` is true.",
        "- `GET https://api.gigalean.org/api/v1/imports?repo=<owner/repo>&path=<relpath>`: Resolve Lean 4 imports back to upstream GigaLean repositories",
        "- `GET https://api.gigalean.org/api/v1/leaderboard?kind=&domain=&repo=&q=&sort=impact&limit=25`: Missing Lemma & `@[megatheorem]` Leaderboard ranked by downstream corollary fan-out and cross-declaration references for proving fleets",
        "- `GET https://api.gigalean.org/api/v1/megatheorems?repo=<owner/repo>&path=<relpath>`: Audit `@[megatheorem]` declarations and axioms",
        "- `GET https://api.gigalean.org/api/v1/vbm/audit`: Audit Layer 3 Verified Block Model (VBM) blocks against upstream SHA changes",
        "",
        "## Streamable HTTP MCP, One-Command Install & Agent Skill",
        "- One-command setup (CLI + MCP + SKILL.md): `curl -fsSL https://gigalean.org/install.sh | sh` (pass `--local` for local clone + private Layer-3 VBM)",
        "- [MCP Discovery Manifest](https://gigalean.org/.well-known/mcp.json): Machine-readable MCP 2025-11-25 server metadata (`stdio` + Streamable HTTP)",
        "- [Agent Skill Guide](https://gigalean.org/skills/gigalean/SKILL.md): End-to-end RLM–VBM workflow instructions for coding & research agents",
        "- `POST https://api.gigalean.org/mcp/v1` (and `GET https://api.gigalean.org/mcp/v1` for server info): JSON-RPC 2.0 Streamable HTTP MCP endpoint including `gigalean_stats`, `gigalean_search`, `gigalean_type_search`, `gigalean_leaderboard`, `gigalean_search_papers`, `gigalean_get_decl`, `gigalean_read_decls`, `gigalean_imports`, `gigalean_megatheorems`, `gigalean_domains`, `gigalean_repos`, `gigalean_vbm_register`, `gigalean_vbm_audit`, `gigalean_submit_proof`",
        "",
        "## Proof & Repository Submissions",
        "- `POST https://api.gigalean.org/api/v1/submissions`: Submit a new Lean 4 proof snippet or formal repository (runs static sorry/axiom audit and returns generated `formalization.yaml`)",
        "- `GET https://api.gigalean.org/api/v1/submissions`: List queued and validated proof submissions",
        "",
        "## Rate Limits, API Keys, Status & Bulk Access",
        "- **Live Status Page**: https://status.gigalean.org (60s checks across Portal, REST API, MCP JSON-RPC, Type Search, Profiles, and Repositories)",
        "- **Anonymous limits (no key required)**: `180 req/min` (`60` burst) on read/search/MCP endpoints, `60 req/min` on VBM provenance registration, `12 req/min` on profile/submission writes; MCP JSON-RPC batches capped at `20` calls",
        "- **High-volume research agents (`X-GigaLean-Key`)**: Pass `X-GigaLean-Key: <key>` for `1,200 req/min` (`200` burst)",
        "- **Bulk downloads**: Prefer zero-rate-limit static CDN shards at `https://gigalean.org/api/*.json` and `https://gigalean.org/index/repos/*.jsonl.gz`",
        "- `POST https://api.gigalean.org/api/v1/audit-lean`: Dry-run static Lean 4 declaration, `sorry`, axiom, and `@[megatheorem]` audit on raw Lean code",
        "- MCP tool `gigalean_submit_proof` or web portal Submit Proof modal at `https://gigalean.org`",
        "",
        "## Static Read-Only Index & Shards (https://gigalean.org)",
        "- [Summary Totals](api/summary.json): Live Lean 4 & grand totals, tier & trust counts, compression metrics, and deltas",
        "- [Missing Lemma & Megatheorem Leaderboard](api/leaderboard.json): Ranked high-impact sorrys, PaperLib `@[megatheorem]` axioms, and blueprint axioms with downstream fan-out",
        "- [Repository Catalog](api/repos.json): Every linked repo with exact pinned commit SHA, Lean toolchain, trust level, and domain counts",
        f"- [Domain Taxonomy](api/taxonomy.json): {summary.get('domain_count', len(domains))}-domain autoclassified breakdown with subareas and sample modules",
        "- [Latest Sync Changes](api/changes.json): Newly updated commits, file deltas, and added repositories",
        "- [Shard Manifest](index/manifest.json): Compressed `.jsonl.gz` shard directory (one file per repo)",
        "- [Domain-to-Shard Map](index/domains.json): Map from domain slug to relevant `.jsonl.gz` shards for scoped search",
        "- [Formalized Papers Catalog](index/papers.jsonl.gz): Deduplicated catalog of arXiv/journal/AFP/MIT-CBA formalized papers",
        "- [Directory Overview](directory/README.md): Human- and agent-readable directory organized by domain, tier, assistant, and repo",
        "",
        "## RLM & VBM Python Interfaces",
        "- `gigalean/rlm_env.py` (`GigaLeanRLMEnv`): `search()`, `papers()`, `domain_slice()`, `fetch_file()`, `type_search()`, `get_decl()`, `read_decls()`, `imports()`, `megatheorems()`",
        "- `gigalean/vbm_bridge.py` (`VBMVerifiedStore`): `register_block()`, `audit_upstream_changes()`, `retract_affected()`",
        "- CLI: `python3 scripts/gigalean.py {stats,domains,repos,search,papers,typesearch,decl,decls,imports,fetch,rlm-demo} --json`",
        "",
        f"## Auto-Classified Domains ({summary.get('domain_count', len(domains))})",
    ]
    for d in domains:
        lines.append(
            f"- [{d['label']} ({d['formal_files']:,} files)](directory/by-domain/{d['slug']}.md): `{d['slug']}`"
        )
    lines.extend(["", "## Highlighted Repositories"])
    for r in sorted(repos, key=lambda x: (-x["formal_files"], x["full_name"]))[:20]:
        shards_str = ", ".join(f"`{s}`" for s in r.get("shard_files", [])) or "none"
        lines.append(
            f"- [{r['full_name']} ({r['formal_files']:,} {r['proof_assistant']} files)](directory/by-repo/{repo_slug(r['full_name'])}.md): {shards_str}"
        )
    lines.append("")
    (repo_root / "llms.txt").write_text("\n".join(lines), encoding="utf-8")


def _render_agents_md(repo_root: Path, summary: dict[str, Any]) -> None:
    content = "\n".join(
        [
            "# AGENTS.md — MIT CBA GigaLean Repository",
            "",
            "## Purpose",
            "GigaLean gives autonomous agents, provers, and Recursive Language Models (RLMs) real-time, untruncated discovery across the global Lean 4 and cross-assistant proof ecosystem without multi-GB blind clones.",
            "",
            f"- Current indexed scale (`{summary.get('checked_at_utc', '')}`): **{summary.get('lean4_total_files', 0):,}** `.lean` files (**{summary.get('grand_total_formal_files', 0):,}** total formal files across **{summary.get('total_repositories', 0)}** repos).",
            "",
            "## Standard Agent Workflow (Index-First, RLM-Second)",
            "1. **Check totals / pinned SHAs:** Read `api/summary.json` or run `python3 scripts/gigalean.py stats --json`.",
            "2. **Narrow candidates via FTS5 or domain shards (`<10ms`):**",
            "   ```bash",
            "   python3 scripts/gigalean.py search \"graviton\" --domain theoretical-physics-quantum-gravity --json",
            "   python3 scripts/gigalean.py papers \"2601\" --json",
            "   ```",
            "3. **Inspect declaration signatures only (save 5–20x context tokens):**",
            "   ```bash",
            "   python3 scripts/gigalean.py decls ricfulop/fuzzy-null-cone-gravity paper1/lean4/lean4_path2_uv_completion.lean --json",
            "   python3 scripts/gigalean.py imports google-deepmind/formal-papers PaperLib/Analysis/Basic.lean --json",
            "   ```",
            "4. **Use inside Python RLM harnesses:**",
            "   ```python",
            "   from gigalean.rlm_env import GigaLeanRLMEnv",
            "   env = GigaLeanRLMEnv('.', mirror_root=None)  # or local Forgejo mirror path",
            "   hits = env.search('Noetherian', domain='algebraic-geometry', limit=10)",
            "   decls = env.read_decls(hits[0]['repo'], hits[0]['path'])",
            "   ```",
            "5. **Pin every citation/dependency to exact `head_sha`:** Never cite `main` mutably when persisting VBM knowledge; register dependencies in `VBMVerifiedStore` (`gigalean/vbm_bridge.py`) so `audit_upstream_changes()` detects upstream moves cleanly.",
            "",
        ]
    )
    (repo_root / "AGENTS.md").write_text(content, encoding="utf-8")


def _render_directory(
    repo_root: Path,
    registry: dict[str, Any],
    summary: dict[str, Any],
    repos: list[dict[str, Any]],
    domains: list[dict[str, Any]],
    tier_meta_by_slug: dict[str, dict[str, Any]],
) -> None:
    dir_root = repo_root / "directory"
    dir_root.mkdir(parents=True, exist_ok=True)

    # directory/README.md
    idx_lines = [
        "# MIT CBA GigaLean Directory",
        "",
        f"Untruncated, auto-classified directory of **{summary.get('grand_total_formal_files', 0):,}** formal files (**{summary.get('lean4_total_files', 0):,}** `.lean`) as of `{summary.get('checked_at_utc', '')}`.",
        "",
        "## Browse Views",
        "- **By Domain:** `directory/by-domain/<domain-slug>.md`",
        "- **By Tier:** `directory/by-tier/<tier-slug>.md`",
        "- **By Proof Assistant:** `directory/by-assistant/<assistant>.md`",
        "- **By Repository:** `directory/by-repo/<owner>__<repo>.md`",
        "",
        "## Domains Summary",
        "| Domain | Files | Repos |",
        "|---|---:|---:|",
    ]
    for d in domains:
        idx_lines.append(f"| [{d['label']}](by-domain/{d['slug']}.md) | {d['formal_files']:,} | {d['repo_count']} |")
    idx_lines.append("")
    (dir_root / "README.md").write_text("\n".join(idx_lines), encoding="utf-8")

    # by-domain/*.md
    repo_map = {r["full_name"]: r for r in repos}
    domain_files: dict[str, str] = {}
    for d in domains:
        slug = d["slug"]
        dl = [
            f"# Domain: {d['label']} (`{slug}`)",
            "",
            f"{d['description']}",
            "",
            f"- **Total Formal Files:** `{d['formal_files']:,}`",
            f"- **Contributing Repositories:** `{d['repo_count']}`",
            f"- **CLI Search:** `python3 scripts/gigalean.py search \"<query>\" --domain {slug}`",
            "",
            "## Contributing Repositories",
            "| Repository | Files in Domain | Total Repo Files | Pinned Head |",
            "|---|---:|---:|---|",
        ]
        for tr in d.get("top_repos", []):
            rn = tr["repo"]
            rm = repo_map.get(rn, {})
            sha = (rm.get("head_sha") or "")[:8] or "n/a"
            dl.append(f"| [`{rn}`](../by-repo/{repo_slug(rn)}.md) | {tr['count']:,} | {rm.get('formal_files', 0):,} | `{sha}` |")
        dl.extend(["", "## Top Auto-Classified Subareas", "| Subarea / Package | Files |", "|---|---:|"])
        for ts in d.get("top_subareas", []):
            dl.append(f"| `{ts['subarea']}` | {ts['count']:,} |")
        dl.extend(["", "## Sample Indexed Modules", ""])
        for sm in d.get("sample_modules", [])[:12]:
            burl = github_blob_url(sm["repo"], sm["head_sha"], sm["path"])
            dl.append(f"- [`{sm['repo']}` `{sm['path']}`]({burl})")
        dl.append("")
        domain_files[f"{slug}.md"] = "\n".join(dl)
    _sync_markdown_dir(dir_root / "by-domain", domain_files)

    # by-tier/*.md
    tier_files: dict[str, str] = {}
    repos_by_tier: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in repos:
        repos_by_tier[r["tier"]].append(r)
    for tslug, tmeta in tier_meta_by_slug.items():
        tr_list = repos_by_tier.get(tslug, [])
        tl = [
            f"# Tier: {tmeta['label']} (`{tslug}`)",
            "",
            tmeta["description"],
            "",
            f"- **Repositories:** `{len(tr_list)}` | **Total Formal Files:** `{sum(r['formal_files'] for r in tr_list):,}`",
            "",
            "| Repository | Assistant | Trust | Formal Files | Primary Domain | Head SHA |",
            "|---|---|---|---:|---|---|",
        ]
        for r in tr_list:
            sha = (r.get("head_sha") or "")[:10] or "n/a"
            trust = r.get("trust_level", "curated")
            tl.append(
                f"| [`{r['full_name']}`](../by-repo/{repo_slug(r['full_name'])}.md) | `{r['proof_assistant']}` | `{trust}` | {r['formal_files']:,} | `{r.get('primary_domain', '')}` | `{sha}` |"
            )
        tl.append("")
        tier_files[f"{tslug}.md"] = "\n".join(tl)
    _sync_markdown_dir(dir_root / "by-tier", tier_files)

    # by-assistant/*.md
    asst_files: dict[str, str] = {}
    repos_by_asst: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in repos:
        repos_by_asst[r["proof_assistant"]].append(r)
    for asst, alist in sorted(repos_by_asst.items()):
        al = [
            f"# Proof Assistant: `{asst}`",
            "",
            f"- **Repositories:** `{len(alist)}` | **Total Formal Files:** `{sum(r['formal_files'] for r in alist):,}`",
            "",
            "| Repository | Tier | Formal Files | Primary Domain |",
            "|---|---|---:|---|",
        ]
        for r in sorted(alist, key=lambda x: (-x["formal_files"], x["full_name"])):
            al.append(
                f"| [`{r['full_name']}`](../by-repo/{repo_slug(r['full_name'])}.md) | `{r['tier']}` | {r['formal_files']:,} | `{r.get('primary_domain', '')}` |"
            )
        al.append("")
        asst_files[f"{asst}.md"] = "\n".join(al)
    _sync_markdown_dir(dir_root / "by-assistant", asst_files)

    # by-repo/*.md
    repo_files: dict[str, str] = {}
    for r in repos:
        fn = r["full_name"]
        sha = r.get("head_sha") or "main"
        rl = [
            f"# {fn}",
            "",
            f"- **Upstream URL:** {r['html_url']}",
            f"- **Tier:** [`{r['tier']}`](../by-tier/{r['tier']}.md) | **Trust:** `{r.get('trust_level', 'curated')}` (`{r.get('discovery_source', 'curated')}`) | **Proof Assistant:** [`{r['proof_assistant']}`](../by-assistant/{r['proof_assistant']}.md)",
            f"- **Pinned Commit (`{r.get('default_branch', 'main')}`):** `{sha}`",
            f"- **Formal Proof Files:** `{r['formal_files']:,}` (out of `{r.get('total_repo_files', 0):,}` total files; `truncated: {str(r.get('truncated', False)).lower()}`)",
            f"- **Compressed Shard(s):** `{'`, `'.join(r.get('shard_files', [])) or 'none'}` ({_fmt_bytes(int(r.get('index_gz_bytes', 0)))})",
            f"- **Upstream Git Size:** `{_fmt_kb(int(r.get('upstream_size_kb', 0)))}` | **Stars:** `{r.get('stars', 0):,}` | **License:** `{r.get('license', 'Unknown')}`",
            f"- **Lean Toolchain:** `{r.get('lean_toolchain') or 'n/a'}` | **Last Pushed:** `{r.get('pushed_at') or 'n/a'}`",
        ]
        if r.get("notes"):
            rl.append(f"- **Notes:** {r['notes']}")
        rl.extend(
            [
                "",
                "## Agent Commands",
                "```bash",
                f"python3 scripts/gigalean.py search \"<query>\" --repo {fn}",
                f"python3 scripts/gigalean.py fetch {fn} --dest .cache/checkouts",
                "```",
                "",
                "## Auto-Classified Domains",
                "| Domain | Files |",
                "|---|---:|",
            ]
        )
        for dslug, dcnt in sorted(r.get("domain_counts", {}).items(), key=lambda kv: (-kv[1], kv[0])):
            rl.append(f"| [`{dslug}`](../by-domain/{dslug}.md) | {dcnt:,} |")
        if r.get("top_subareas"):
            rl.extend(["", "## Top Subareas", "| Domain | Subarea | Files |", "|---|---|---:|"])
            for ts in r["top_subareas"][:20]:
                rl.append(f"| `{ts['domain']}` | `{ts['subarea']}` | {ts['count']:,} |")
        samples = r.get("sample_paths_by_domain", {})
        if samples:
            rl.extend(["", "## Sample Module Links (Pinned SHA)", ""])
            shown = 0
            for dslug, plist in sorted(samples.items()):
                for p in plist[:3]:
                    rl.append(f"- `{dslug}`: [`{p}`]({github_blob_url(fn, sha, p)})")
                    shown += 1
                    if shown >= 18:
                        break
                if shown >= 18:
                    break
        rl.append("")
        repo_files[f"{repo_slug(fn)}.md"] = "\n".join(rl)
    _sync_markdown_dir(dir_root / "by-repo", repo_files)
