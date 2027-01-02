"""Deterministic Markdown directory, README, llms.txt, and AGENTS.md renderer."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as _xml_escape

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


def _fmt_short_count(val: int) -> str:
    n = int(val)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M".replace(".00M", "M")
    if n >= 1_000:
        return f"{round(n / 1_000)}k"
    return str(n)


def _parse_iso_day(date_str: str) -> float:
    return datetime.strptime(date_str[:10], "%Y-%m-%d").timestamp()


def render_growth_svg(repo_root: Path, growth: dict[str, Any]) -> Path | None:
    """Render a deterministic dual-panel SVG growth chart for GitHub README light/dark display."""
    series = growth.get("series") or []
    if len(series) < 2:
        return None

    out_path = repo_root / "docs" / "assets" / "figs" / "growth_readme.svg"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    sm = growth.get("summary_metrics") or {}
    snap = str(growth.get("snapshot_date") or series[-1].get("date") or "")
    tot_files = int(growth.get("total_lean4_files") or series[-1].get("total_files") or 0)
    tot_repos = int(growth.get("total_lean4_repos") or series[-1].get("repo_count") or 0)
    ytd_x = sm.get("growth_2026_ytd_x", 0)
    double_d = sm.get("doubling_time_30d_days") or sm.get("q4_2026_doubling_time_days", 0)

    # Dimensions: 960 x 350 with light rounded surface card so GitHub dark & light themes both look crisp
    W, H = 960, 350
    times = [_parse_iso_day(p["date"]) for p in series]
    t_min, t_max = times[0], max(times[-1], times[0] + 86400.0)

    # Left panel: stacked cumulative Lean 4 files (2022 -> now)
    lp = {"x": 58, "y": 76, "w": 520, "h": 212}
    max_y = max(int(p.get("total_files") or 0) for p in series) * 1.08
    max_y = max(max_y, 1000.0)

    def lx(t: float) -> float:
        return lp["x"] + ((t - t_min) / (t_max - t_min)) * lp["w"]

    def ly(v: float) -> float:
        return lp["y"] + lp["h"] * (1.0 - v / max_y)

    # Right panel: cumulative Lean 4 repos (2022 -> now)
    rp = {"x": 640, "y": 76, "w": 292, "h": 212}
    max_r = max(int(p.get("repo_count") or 0) for p in series) * 1.10
    max_r = max(max_r, 50.0)

    def rx(t: float) -> float:
        return rp["x"] + ((t - t_min) / (t_max - t_min)) * rp["w"]

    def ry(v: float) -> float:
        return rp["y"] + rp["h"] * (1.0 - v / max_r)

    # Build stacked polygons: core -> community -> papers -> frontier (bottom to top)
    layers = [
        ("core", "#4f46e5", "Core Foundations"),
        ("community", "#d97706", "Community & Research"),
        ("papers", "#0f766e", "DeepMind Formal Papers"),
        ("frontier", "#b31b1b", "Frontier Lab & Agents"),
    ]
    cum_prev = [0.0] * len(series)
    area_paths: list[str] = []
    for key, color, _ in layers:
        cum_curr = [cum_prev[i] + float(series[i].get(key) or 0) for i in range(len(series))]
        top_pts = " ".join(f"{lx(times[i]):.1f},{ly(cum_curr[i]):.1f}" for i in range(len(series)))
        bot_pts = " ".join(
            f"{lx(times[i]):.1f},{ly(cum_prev[i]):.1f}" for i in range(len(series) - 1, -1, -1)
        )
        area_paths.append(f'  <polygon points="{top_pts} {bot_pts}" fill="{color}" fill-opacity="0.86" />')
        cum_prev = cum_curr

    total_line = " ".join(f"{lx(times[i]):.1f},{ly(float(series[i].get('total_files') or 0)):.1f}" for i in range(len(series)))

    # Choose 4 clean Y grid ticks for left panel
    raw_step = max_y / 4.0
    mag = 10 ** int(len(str(int(raw_step))) - 1) if raw_step >= 1 else 1
    step = max(mag, round(raw_step / mag) * mag)
    l_ticks = [0]
    v = step
    while v < max_y * 0.99:
        l_ticks.append(int(v))
        v += step

    # Choose 4 clean Y grid ticks for right panel
    r_step_raw = max_r / 4.0
    r_mag = 10 ** max(0, int(len(str(int(r_step_raw))) - 1)) if r_step_raw >= 1 else 1
    r_step = max(r_mag, round(r_step_raw / r_mag) * r_mag)
    r_ticks = [0]
    rv = r_step
    while rv < max_r * 0.99:
        r_ticks.append(int(rv))
        rv += r_step

    # Year ticks on X axes
    years = ["2022", "2023", "2024", "2025", "2026"]
    x_ticks: list[tuple[float, str]] = []
    for yr in years:
        ts = _parse_iso_day(f"{yr}-01-01")
        if t_min <= ts <= t_max:
            x_ticks.append((ts, yr))

    # Right panel area + line
    r_top = " ".join(f"{rx(times[i]):.1f},{ry(float(series[i].get('repo_count') or 0)):.1f}" for i in range(len(series)))
    r_area = f"{r_top} {rx(times[-1]):.1f},{ry(0):.1f} {rx(times[0]):.1f},{ry(0):.1f}"

    svg: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="GigaLean Lean 4 Ecosystem Growth and Telemetry">',
        "  <style>",
        "    text { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; }",
        "    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }",
        "  </style>",
        f'  <rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="12" fill="#ffffff" stroke="#d8dee9" />',
        '  <text x="24" y="30" font-size="16" font-weight="700" fill="#0e1a2b">Lean 4 Ecosystem Growth &amp; Telemetry (gigalean.org/#stats)</text>',
        f'  <text x="24" y="48" font-size="12" fill="#4a5668">Snapshot {_xml_escape(snap)} · {tot_files:,} .lean files ({ytd_x}× 2026 YTD) · {double_d}-day 30d doubling time · {tot_repos:,} Lean 4 repos</text>',
        # Legend on top right
        '  <g transform="translate(515, 18)">',
        '    <rect x="0" y="0" width="10" height="10" rx="2" fill="#b31b1b" /><text x="14" y="9" font-size="11" fill="#334155">Frontier &amp; Agents</text>',
        '    <rect x="115" y="0" width="10" height="10" rx="2" fill="#0f766e" /><text x="129" y="9" font-size="11" fill="#334155">DM Papers</text>',
        '    <rect x="198" y="0" width="10" height="10" rx="2" fill="#d97706" /><text x="212" y="9" font-size="11" fill="#334155">Community</text>',
        '    <rect x="282" y="0" width="10" height="10" rx="2" fill="#4f46e5" /><text x="296" y="9" font-size="11" fill="#334155">Core</text>',
        "  </g>",
        # Panel titles
        f'  <text x="{lp["x"]}" y="{lp["y"] - 10}" font-size="12" font-weight="600" fill="#0e1a2b">Cumulative Lean 4 Proof Files (2022–2026)</text>',
        f'  <text x="{rp["x"]}" y="{rp["y"] - 10}" font-size="12" font-weight="600" fill="#0e1a2b">Tracked Lean 4 Repositories</text>',
    ]

    # Left gridlines & Y labels
    for tk in l_ticks:
        yy = ly(float(tk))
        svg.append(f'  <line x1="{lp["x"]}" y1="{yy:.1f}" x2="{lp["x"] + lp["w"]}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1" />')
        svg.append(f'  <text x="{lp["x"] - 8}" y="{yy + 4:.1f}" text-anchor="end" font-size="10.5" class="mono" fill="#64748b">{_fmt_short_count(tk)}</text>')

    # Stacked areas & top stroke
    svg.extend(area_paths)
    svg.append(f'  <polyline points="{total_line}" fill="none" stroke="#0e1a2b" stroke-width="1.6" />')

    # Latest point callout on left chart
    last_lx = lx(times[-1])
    last_ly = ly(float(tot_files))
    svg.append(f'  <circle cx="{last_lx:.1f}" cy="{last_ly:.1f}" r="3.5" fill="#1966ff" stroke="#ffffff" stroke-width="1.5" />')
    svg.append(f'  <rect x="{last_lx - 88:.1f}" y="{max(lp["y"] + 2, last_ly - 24):.1f}" width="84" height="20" rx="4" fill="#0e1a2b" />')
    svg.append(f'  <text x="{last_lx - 46:.1f}" y="{max(lp["y"] + 16, last_ly - 10):.1f}" text-anchor="middle" font-size="11" font-weight="600" class="mono" fill="#ffffff">{_fmt_short_count(tot_files)} files</text>')

    # Left X labels
    for ts, yr in x_ticks:
        xx = lx(ts)
        svg.append(f'  <text x="{xx:.1f}" y="{lp["y"] + lp["h"] + 18}" text-anchor="middle" font-size="11" class="mono" fill="#64748b">{yr}</text>')

    # Right gridlines & Y labels
    for tk in r_ticks:
        yy = ry(float(tk))
        svg.append(f'  <line x1="{rp["x"]}" y1="{yy:.1f}" x2="{rp["x"] + rp["w"]}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1" />')
        svg.append(f'  <text x="{rp["x"] - 8}" y="{yy + 4:.1f}" text-anchor="end" font-size="10.5" class="mono" fill="#64748b">{tk:,}</text>')

    # Right repo area + line + callout
    svg.append(f'  <polygon points="{r_area}" fill="#1966ff" fill-opacity="0.16" />')
    svg.append(f'  <polyline points="{r_top}" fill="none" stroke="#1966ff" stroke-width="2" />')
    last_rx = rx(times[-1])
    last_ry = ry(float(tot_repos))
    svg.append(f'  <circle cx="{last_rx:.1f}" cy="{last_ry:.1f}" r="3.5" fill="#1966ff" stroke="#ffffff" stroke-width="1.5" />')
    svg.append(f'  <rect x="{last_rx - 86:.1f}" y="{max(rp["y"] + 2, last_ry - 24):.1f}" width="82" height="20" rx="4" fill="#1966ff" />')
    svg.append(f'  <text x="{last_rx - 45:.1f}" y="{max(rp["y"] + 16, last_ry - 10):.1f}" text-anchor="middle" font-size="11" font-weight="600" class="mono" fill="#ffffff">{tot_repos:,} repos</text>')

    # Right X labels
    for ts, yr in x_ticks:
        xx = rx(ts)
        svg.append(f'  <text x="{xx:.1f}" y="{rp["y"] + rp["h"] + 18}" text-anchor="middle" font-size="11" class="mono" fill="#64748b">{yr}</text>')

    # Footer caption
    svg.append(
        f'  <text x="24" y="{H - 14}" font-size="10.5" fill="#64748b">Auto-updated every 6 hours from api/growth_timeline.json · MIT Center for Bits and Atoms · https://www.gigalean.org/#stats</text>'
    )
    svg.append("</svg>\n")

    out_path.write_text("\n".join(svg), encoding="utf-8")
    return out_path


def render_readme_only(repo_root: Path) -> None:
    """Re-render README.md and docs/assets/figs/growth_readme.svg from current api/*.json."""
    registry = read_json(repo_root / "config" / "registry.json", {})
    summary = read_json(repo_root / "api" / "summary.json", {})
    repos_doc = read_json(repo_root / "api" / "repos.json", {})
    taxonomy = read_json(repo_root / "api" / "taxonomy.json", {})
    changes = read_json(repo_root / "api" / "changes.json", {})
    growth = read_json(repo_root / "api" / "growth_timeline.json", {})

    repos: list[dict[str, Any]] = repos_doc.get("repositories", [])
    domains: list[dict[str, Any]] = taxonomy.get("domains", [])
    tier_meta_by_slug = {t["slug"]: t for t in registry.get("tiers", [])}

    if growth:
        render_growth_svg(repo_root, growth)
    _render_readme(repo_root, registry, summary, repos, domains, changes, tier_meta_by_slug, growth=growth)


def render_all(repo_root: Path) -> None:
    """Render README.md, llms.txt, AGENTS.md, growth_readme.svg, and browsable directory/**/*.md."""
    registry = read_json(repo_root / "config" / "registry.json", {})
    summary = read_json(repo_root / "api" / "summary.json", {})
    repos_doc = read_json(repo_root / "api" / "repos.json", {})
    taxonomy = read_json(repo_root / "api" / "taxonomy.json", {})
    changes = read_json(repo_root / "api" / "changes.json", {})
    growth = read_json(repo_root / "api" / "growth_timeline.json", {})

    repos: list[dict[str, Any]] = repos_doc.get("repositories", [])
    domains: list[dict[str, Any]] = taxonomy.get("domains", [])
    tier_meta_by_slug = {t["slug"]: t for t in registry.get("tiers", [])}

    if growth:
        render_growth_svg(repo_root, growth)
    _render_readme(repo_root, registry, summary, repos, domains, changes, tier_meta_by_slug, growth=growth)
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
    *,
    growth: dict[str, Any] | None = None,
) -> None:
    deltas = summary.get("deltas_since_previous", {})
    grand_total = max(1, int(summary.get("grand_total_formal_files", 0)))
    lean4_total = int(summary.get("lean4_total_files", 0))
    upstream_lean4_kb = int(summary.get("upstream_size_kb_lean4", 0))
    upstream_all_kb = int(summary.get("upstream_size_kb_all", 0))
    idx_bytes = int(summary.get("index_gz_bytes", 0))
    comp_ratio = (upstream_lean4_kb * 1024 / max(idx_bytes, 1)) if upstream_lean4_kb else 0.0

    # Live declaration / lemma counts (prefer api/typesearch_stats.json from Fly.io full corpus, fallback to decls_manifest.json)
    ts_stats = read_json(repo_root / "api" / "typesearch_stats.json", {}) or {}
    decl_manifest = read_json(repo_root / "index" / "decls_manifest.json", {}) or {}
    decl_count = int(
        summary.get("typesearch_decl_count")
        or ts_stats.get("decl_count")
        or decl_manifest.get("decl_count")
        or 0
    )
    decl_repos = int(
        summary.get("typesearch_repo_count")
        or ts_stats.get("repo_count")
        or decl_manifest.get("repo_count")
        or 0
    )
    profiles_doc = read_json(repo_root / "api" / "profiles.json", {}) or {}
    profile_count = int(profiles_doc.get("profile_count") or len(profiles_doc.get("profiles") or []))
    lb_doc = read_json(repo_root / "api" / "leaderboard.json", {}) or {}
    lb_sum = lb_doc.get("summary") or {}
    lb_total = int(lb_sum.get("total_entries") or 0)
    lb_mega = int(lb_sum.get("megatheorem_count") or 0)
    lb_cor = int(lb_sum.get("total_downstream_corollaries") or 0)
    lb_sorry = int(lb_sum.get("sorry_count") or 0)

    decl_short = _fmt_short_count(decl_count) if decl_count else "100M+"
    lean4_short = _fmt_short_count(lean4_total) if lean4_total else "4M+"

    lines: list[str] = [
        "# MIT CBA GigaLean (`gigalean.org`)",
        "",
        f"**Agent-native real-time search, Type Search, RLM declaration slicing, and SHA-pinned proof chaining across {decl_short}+ Lean 4 lemmas & declarations and {lean4_short}+ formal proof files across {summary.get('total_repositories', 0):,} repositories.** Built at the [MIT Center for Bits and Atoms](https://cba.mit.edu).",
        "",
        f"> **Last Sync:** `{summary.get('checked_at_utc', '')}` · **Lemmas & Decls:** `{decl_count:,}` · **Lean 4 Files:** `{lean4_total:,}` · **Repos:** `{summary.get('total_repositories', 0):,}` · **Papers:** `{summary.get('total_formalized_papers', 0):,}` · **Search Index:** `{_fmt_bytes(idx_bytes)}` (`{comp_ratio:,.0f}x` smaller than upstream git)",
        "",
        "[**Live Portal (`gigalean.org`)**](https://www.gigalean.org) · [**Type Search (`#typesearch`)**](https://www.gigalean.org/#typesearch) · [**Growth Stats (`#stats`)**](https://www.gigalean.org/#stats) · [**Missing Lemma Leaderboard (`#leaderboard`)**](https://www.gigalean.org/#leaderboard) · [**Lean → English (`#translate`)**](https://www.gigalean.org/#translate) · [**MCP & REST API (`#mcp`)**](https://www.gigalean.org/#mcp)",
        "",
        "---",
        "",
        "## What GigaLean Indexes",
        "",
        "GigaLean gives autonomous theorem provers, coding agents, and mathematicians sub-10 ms, untruncated access to the global Lean 4 and cross-assistant proof ecosystem without multi-hundred-GB clones.",
        "",
        "| Capability / Corpus | Live Scale | Where to Use |",
        "|---|---:|---|",
        f"| **Lean 4 Lemmas & Declarations (Type Search)** | **{decl_count:,}** (`{decl_short}+`) | Across `{decl_repos:,}` repos + live Mathlib4 `.olean` pass-through ([Type Search](https://www.gigalean.org/#typesearch)) |",
        f"| **Lean 4 `.lean` Proof Files** | **{lean4_total:,}** (`{lean4_short}+`) | Across `{summary.get('lean4_repositories', 0):,}` Lean 4 repos (`{summary.get('grand_total_formal_files', 0):,}` incl. Isabelle AFP, Rocq, Metamath) |",
        f"| **Formalized Research Papers** | **{summary.get('total_formalized_papers', 0):,}** | Plus `{summary.get('afp_entries', 0):,}` Isabelle/HOL AFP entries, cross-linked to arXiv & alphaXiv ([Papers](https://www.gigalean.org/#papers)) |",
        f"| **Researcher Profiles** | **{profile_count:,}** | Verified `@handle` profiles linking GitHub, ORCID, and formalized papers ([Researchers](https://www.gigalean.org/#researchers)) |",
        f"| **Missing Lemma / `@[megatheorem]` Leaderboard** | **{lb_total:,} targets** | `{lb_mega:,}` PaperLib `@[megatheorem]` axioms (`{lb_cor:,}` corollaries unlocked) + `{lb_sorry:,}` flagship `sorry`s ([Leaderboard](https://www.gigalean.org/#leaderboard)) |",
        f"| **Auto-Classified Domains & Applied Verticals** | **{summary.get('domain_count', 0)} domains** | Pure math, physics, ZK/crypto, verified GPU kernels & compilers, hardware/RTL, quantum, law & materials ([Verticals](https://www.gigalean.org/#verticals)) |",
        "",
        "## What You Can Do with the API & MCP Server",
        "",
        f"The hosted REST API (`https://api.gigalean.org`, OpenAPI 3.1 `v1.3.0`) and 35-tool / 6-resource MCP 2025-11-25 server (`https://api.gigalean.org/mcp/v1`) let AI agents, theorem provers, and researchers run live formal-math and program-verification workflows directly over **`{decl_count:,}` (`{decl_short}+`) Lean 4 lemmas**:",
        "",
        f"- **Real-time inference & premise retrieval over {decl_short}+ lemmas:** Inside a proof loop, query by conclusion (`|- ...`), type signature pattern, compiled `.olean` elaborated type, constant, or name substring (`gigalean_type_search` / `GET` or `POST /api/v1/typesearch` with optional `lake_manifest`, `prefer_cslib=auto`, `include_compiled=true`, `deduplicate=true`) to find an existing proved lemma in milliseconds instead of reproving it from scratch.",
        f"- **Cross-repository proof chaining:** Resolve Lean 4 import graphs across Mathlib4, CSLib, TauCeti, PaperLib, Physlib, ArkLib, and `{summary.get('total_repositories', 0):,}` repos (`gigalean_imports`, `gigalean_get_decl`, `gigalean_get_decls_batch`) to chain verified lemmas from separate projects into new theorems, with every dependency pinned to an exact commit SHA.",
        "- **Zero-context-rot RLM declaration slicing & spec auditing:** Strip proof bodies on the fly (`gigalean_read_decls` / `GET /api/v1/decls`, ~3.9× fewer tokens) with automatic `sorry`, custom-`axiom`, and `@[megatheorem]` audits, plus statement–specification alignment checks (`gigalean_spec_audit` / `POST /api/v1/spec-audit`) that catch `Nat` subtraction, division-by-zero, and vacuous-hypothesis traps.",
        "- **T0 cryptographic kernel verification & Transitive-T3 audits:** Inspect live corpus-wide T0 verification coverage and signed Ed25519/BLAKE3 cone receipts (`gigalean_t0_coverage`, `gigalean_t0_receipt`, `gigalean_t3_summary`, `gigalean_t3_repo`, `gigalean_t3_file`) backed by `turbo-lean` + `bwrap` kernel replay, or filter retrieval strictly to T0-verified lemmas with `t0_only=true`.",
        "- **Autonomous proving-fleet dispatch & verified submission:** Pull ranked high-impact `sorry` lemmas and PaperLib `@[megatheorem]` axioms ordered by downstream corollary fan-out (`gigalean_leaderboard` / `GET /api/v1/leaderboard`), prove them locally with Lean 4, submit via `gigalean_submit_proof` (`POST /api/v1/submissions`), and poll live T0 verification & signed receipts (`gigalean_get_submission`, `gigalean_submission_receipt`).",
        "- **Local-first SHA-pinned VBM persistence & headless VBM MCP:** Search reusable blocks by name-invariant structural signature (`gigalean_vbm_list_blocks`), audit upstream SHA and Lean toolchain drift (`gigalean_vbm_audit`, `gigalean_vbm_audit_toolchain`), export portable local Lean 4 bundles (`gigalean_vbm_export_bundle`), and pair with the companion **VBM Headless MCP** (`https://vbm.gigalean.org/mcp/v1`).",
        f"- **Deterministic Lean → English & literature discovery:** Translate raw Lean 4 declarations or any pinned GigaLean file into readable EST/STE English without an LLM (`gigalean_lean_to_english` / `POST /api/v1/translate`, with optional `include_spec_audit=true`), and search `{summary.get('total_formalized_papers', 0):,}` formalized papers and `{profile_count:,}` researcher profiles.",
        "",
        "## Quick Start: Install, MCP Server & REST API",
        "",
        "### 1. One-Command Install (`gigalean` CLI + MCP + Agent `SKILL.md`)",
        "",
        "Installs the zero-dependency `gigalean` CLI to `~/.local/bin`, downloads [`SKILL.md`](skills/gigalean/SKILL.md), and auto-configures the hosted Streamable HTTP MCP server (`https://api.gigalean.org/mcp/v1`) for detected agents (Claude Code, Cursor, Codex, Gemini CLI, OpenResearch, Zed):",
        "",
        "```sh",
        "curl -fsSL https://gigalean.org/install.sh | sh",
        "",
        "# Optional: also clone mit-cba-gigalean locally for offline SQLite FTS5 & private Layer-3 VBM",
        "curl -fsSL https://gigalean.org/install.sh | sh -s -- --local",
        "",
        f"# Verify setup and query {decl_short}+ lemmas from your terminal",
        "gigalean doctor",
        "gigalean typesearch '|- _ * _ = _ * _'",
        "gigalean leaderboard --kind megatheorem --limit 10",
        "gigalean t0-coverage",
        "```",
        "",
        "### 2. Connect via MCP (`https://api.gigalean.org/mcp/v1` · 35 Tools · 6 Resources · Zero Local Setup)",
        "",
        "GigaLean runs a hosted **MCP 2025-11-25 Streamable HTTP** server (`v1.3.0`)—no local clone or API key required for reads:",
        "",
        "**Claude Code:**",
        "```sh",
        "claude mcp add -s user --transport http gigalean https://api.gigalean.org/mcp/v1",
        "```",
        "",
        "**Cursor, Codex, OpenResearch (`orx`), Gemini CLI (`mcp.json`):**",
        "```json",
        "{",
        '  "mcpServers": {',
        '    "gigalean": {',
        '      "url": "https://api.gigalean.org/mcp/v1"',
        "    }",
        "  }",
        "}",
        "```",
        "",
        "<details>",
        "<summary><strong>All 35 Hosted MCP Tools, 6 Resources &amp; Local Stdio Option</strong> — click to expand</summary>",
        "",
        "| MCP Tool(s) | REST Equivalent | What It Does |",
        "|---|---|---|",
        f"| `gigalean_type_search` | `GET` / `POST /api/v1/typesearch` | Search `{decl_short}+` Lean 4 lemma/theorem names, type signatures, compiled `.olean` types &amp; `\\|-` conclusions + Mathlib4 `.olean` (`prefer_mathlib`, `prefer_cslib`, `lake_manifest`, `exclude_private`, `sorry_free`, `t0_only`, `include_compiled`, `deduplicate`, `lean_version`, `snapshot_id`) |",
        "| `gigalean_type_search_batch` | `POST /api/v1/typesearch/batch` | Batch up to 16 type/conclusion queries in one RTT with Mathlib/CSLib-first ranking &amp; deduplicated `merged_hits` |",
        "| `gigalean_hybrid_search` | `POST /api/v1/search/hybrid` | Chat 1.2 Stage 1 hybrid retrieval across declarations, repos/modules, and papers (`directly_callable` vs `external_reference`, `include_compiled`, `deduplicate`) |",
        "| `gigalean_subgoal_retrieve` | `POST /api/v1/subgoal-retrieve` | v10 P1 mid-proof retrieval from failed proof + Lean diagnostics (up to 4 queries/round, foundation-first, `sorry_free=true`, `include_compiled`, `deduplicate`) |",
        "| `gigalean_get_decl`, `gigalean_get_decls_batch`, `gigalean_read_decls` | `GET /api/v1/decl`, `POST /api/v1/decls/batch`, `GET /api/v1/decls` | Layer-2 RLM declaration slicing (single, batch up to 256, or paginated file headers with compiled `elaborated_type`, T0/T3 assurance &amp; sorry/axiom counts) |",
        f"| `gigalean_search` | `GET /api/v1/search` | Sub-10 ms SQLite FTS5 search across `{lean4_short}+` formal proof modules (`sorry_free=true`, optional `t0_only=true`) |",
        f"| `gigalean_search_papers` | `GET /api/v1/papers` | Search `{summary.get('total_formalized_papers', 0):,}` formalized research papers and `{summary.get('afp_entries', 0):,}` Isabelle AFP entries |",
        "| `gigalean_lean_to_english`, `gigalean_spec_audit`, `gigalean_audit_lean` | `POST /api/v1/translate`, `/api/v1/spec-audit`, `/api/v1/audit-lean` | Deterministic Lean 4 → English reader (EST/STE), statement–specification alignment auditor, and dry-run static sorry/axiom/megatheorem audit |",
        "| `gigalean_t0_coverage`, `gigalean_t0_receipt`, `gigalean_verifier_status` | `GET /api/v1/t0/coverage`, `/api/v1/t0/receipt`, `/api/v1/verifier/status` | Live corpus-wide T0 cryptographic kernel coverage, signed Ed25519/BLAKE3 cone receipts, and Lean 4.37.1 `turbo-lean` + `bwrap` verifier health |",
        "| `gigalean_t3_summary`, `gigalean_t3_repo`, `gigalean_t3_file` | `GET /api/v1/t3/{summary,repo,file}` | Transitive-T3 static dependency-cone cleanliness summaries, per-repo status, and per-file audit details |",
        "| `gigalean_leaderboard` | `GET /api/v1/leaderboard` | Ranked Missing Lemma &amp; `@[megatheorem]` targets for autonomous proving fleets |",
        "| `gigalean_imports`, `gigalean_megatheorems` | `GET /api/v1/imports`, `GET /api/v1/megatheorems` | Resolve Lean 4 imports back to upstream repos and audit `@[megatheorem]` axioms/corollaries |",
        "| `gigalean_search_researchers`, `gigalean_get_researcher` | `GET /api/v1/profiles`, `GET /api/v1/profiles/{handle}` | Look up verified `@handle` researcher profiles, ORCID, repos &amp; formalized papers |",
        "| `gigalean_vbm_list_blocks`, `gigalean_vbm_get_block`, `gigalean_vbm_register`, `gigalean_vbm_audit`, `gigalean_vbm_audit_toolchain`, `gigalean_vbm_export_bundle` | `GET`/`POST /api/v1/vbm/*` | Layer-3 VBM block discovery (including name-invariant `structural_query`), SHA-pinned registration, upstream &amp; toolchain-drift audits, and portable Lean 4 bundle export |",
        "| `gigalean_submit_proof`, `gigalean_get_submission`, `gigalean_submission_receipt` | `POST`/`GET /api/v1/submissions/*` | Submit a Lean 4 proof or repository (static audit + `formalization.yaml` + T0 verification queue), poll verification status, and fetch signed receipts |",
        f"| `gigalean_stats`, `gigalean_domains`, `gigalean_repos` | `GET /api/v1/stats`, `/api/v1/domains`, `/api/v1/repos` | Live corpus totals, `{summary.get('domain_count', len(domains))}` domains, and SHA-pinned repository catalog |",
        "",
        "**6 MCP Resources:** `gigalean://llms.txt`, `gigalean://api/summary.json`, `gigalean://api/leaderboard.json`, `gigalean://api/openapi.json`, `gigalean://api/t0-coverage.json`, `gigalean://skills/gigalean/SKILL.md`.",
        "",
        "For private Layer-3 VBM persistence on disk, run the local stdio/HTTP server:",
        "```sh",
        "python3 scripts/gigalean_mcp.py --transport stdio",
        "# or Streamable HTTP + REST on localhost:8420",
        "python3 scripts/gigalean_mcp.py --transport http --host 127.0.0.1 --port 8420",
        "```",
        "",
        "</details>",
        "",
        "### 3. Hosted REST API (`https://api.gigalean.org` · OpenAPI 3.1 `v1.3.0`)",
        "",
        "```sh",
        f"# Type Search across {decl_short}+ Lean 4 lemmas & declarations (+ compiled .olean & CSLib)",
        'curl -s "https://api.gigalean.org/api/v1/typesearch?q=%7C-+_+*+_+%3D+_+*_&limit=10"',
        "",
        "# Sub-10 ms FTS5 module search by topic & domain",
        'curl -s "https://api.gigalean.org/api/v1/search?q=Riemann&domain=number-theory&limit=10"',
        "",
        "# Layer-2 RLM declaration slice (signatures only + sorry/axiom audit)",
        'curl -s "https://api.gigalean.org/api/v1/decls?repo=ricfulop/fuzzy-null-cone-gravity&path=paper1/lean4/lean4_path2_uv_completion.lean"',
        "",
        "# Deterministic Lean 4 -> English mathematical statement reading (+ optional spec audit)",
        'curl -s -X POST https://api.gigalean.org/api/v1/translate -H "Content-Type: application/json" \\',
        """  -d '{"source":"theorem positive_step : ∀ n : ℕ, n > 0 → n + 1 > 1 := by omega","register":"est","include_spec_audit":true}'""",
        "",
        "# Missing Lemma & @[megatheorem] proving-fleet feed + live T0 coverage",
        'curl -s "https://api.gigalean.org/api/v1/leaderboard?kind=megatheorem&limit=10"',
        'curl -s "https://api.gigalean.org/api/v1/t0/coverage"',
        "```",
        "",
        "**Discovery manifests, editors & integrations:** [OpenAPI 3.1 (`api/openapi.json`)](https://api.gigalean.org/api/openapi.json) · [`.well-known/mcp.json`](https://gigalean.org/.well-known/mcp.json) · [`llms.txt`](https://gigalean.org/llms.txt) · [`SKILL.md`](https://gigalean.org/skills/gigalean/SKILL.md) · [VBM Headless MCP (`vbm.gigalean.org/mcp/v1`)](https://vbm.gigalean.org/) · [VS Code / Cursor (`gigalean-vscode`)](https://github.com/ricfulop/gigalean-vscode) · [TypeScript/JS SDK (`gigalean-js`)](https://github.com/ricfulop/gigalean-js) · [Neovim (`gigalean.nvim`)](https://github.com/ricfulop/gigalean.nvim) · [Native Lean 4 Client (`gigalean-lean4`)](https://github.com/ricfulop/gigalean-lean4) · [Wolfram Language Paclet (`MITCBA/GigaLean`)](https://github.com/ricfulop/gigalean-wolfram)",
        "",
        "## Key Features on `gigalean.org`",
        "",
        f"- **[Type & Declaration Search (`#typesearch`)](https://www.gigalean.org/#typesearch):** Query `{decl_count:,}` Lean 4 lemmas, theorems, definitions, and axioms by name substring, constant, structural type pattern, compiled `.olean` elaborated type, or `|-` conclusion across `{decl_repos:,}` repositories with CSLib foundation boosting, canonical mirror deduplication, T0-only filtering, and live Mathlib4 `.olean` unification.",
        "- **[T0 Kernel Verification & Spec Alignment (`#stats` / `#translate`)](https://www.gigalean.org/#stats):** Track corpus-wide `turbo-lean` + `bwrap` T0 cryptographic kernel receipts, Transitive-T3 dependency-cone audits, and statement–specification alignment checks (`gigalean_spec_audit`).",
        "- **[RLM Declaration Slicer & Lean → English (`#translate`)](https://www.gigalean.org/#translate):** Strip proof bodies on demand (~3.9× fewer context tokens) with live `sorry`/axiom audits, and translate Lean 4 declarations deterministically into readable EST/STE English.",
        "- **[Missing Lemma / `@[megatheorem]` Leaderboard (`#leaderboard`)](https://www.gigalean.org/#leaderboard):** High-impact unproved `sorry`s, PaperLib `@[megatheorem]` axioms, and blueprint axioms ranked by downstream corollary fan-out—ready to feed autonomous proving fleets like Left to Solve and OpenResearch.",
        "- **[Applied Verticals (`#verticals`)](https://www.gigalean.org/#verticals):** Dedicated showcases for ZK circuits & crypto (`ArkLib`, `EthLib`), verified GPU kernels & compilers (`lean-mlir`, `TorchLean`, `NoCompiler`), hardware/RTL & quantum (`sparkle`, `QECLean`, `InVeil`), formal law & policy (`lean-us-law`, `cedar-spec`), and materials science.",
        "- **[SHA-Pinned VBM Persistence & Proof Submissions (`#submit`)](https://www.gigalean.org/#submit):** Every file, declaration, and citation pins to an exact upstream commit SHA; submit standalone Lean 4 proofs or Git repositories with instant static `sorry`/axiom auditing, `formalization.yaml` generation, and live T0 kernel verification.",
        "",
    ]

    # Top-of-README Lean 4 Ecosystem Growth & Telemetry (synced from api/growth_timeline.json)
    if growth and growth.get("summary_metrics"):
        sm = growth.get("summary_metrics") or {}
        shares = sm.get("cohort_shares_pct") or {}
        snap_date = growth.get("snapshot_date") or ""
        g_files = int(growth.get("total_lean4_files") or lean4_total)
        g_repos = int(growth.get("total_lean4_repos") or summary.get("lean4_repositories", 0))
        svg_rel = "docs/assets/figs/growth_readme.svg"
        lines.extend(
            [
                "## Lean 4 Ecosystem Growth & Telemetry",
                "",
                f"Live commit-tree telemetry from [**gigalean.org/#stats**](https://www.gigalean.org/#stats) (snapshot `{snap_date}` · [`api/growth_timeline.json`](api/growth_timeline.json)):",
                "",
            ]
        )
        if (repo_root / svg_rel).is_file():
            lines.extend(
                [
                    f"[![Lean 4 Ecosystem Growth & Telemetry]({svg_rel})](https://www.gigalean.org/#stats)",
                    "",
                ]
            )
        dbl_30 = sm.get("doubling_time_30d_days") or sm.get("q4_2026_doubling_time_days", 0)
        dbl_14 = sm.get("doubling_time_14d_days")
        dbl_note = f"`{dbl_14}d` 14-day pace" if dbl_14 else f"vs `{sm.get('cagr_2022_to_2026_jan_pct', 0)}%/yr` pre-2026 CAGR"
        lines.extend(
            [
                "| Lean 4 `.lean` Files | 2026 YTD Growth | 30-Day Doubling Time | Tracked Lean 4 Repos |",
                "|---:|---:|---:|---:|",
                f"| **{g_files:,}** (`{sm.get('growth_2022_to_now_x', 0)}×` since Jan 2022) | **{sm.get('growth_2026_ytd_x', 0)}×** (`+{int(sm.get('added_since_2026_09_01', 0)):,}` since Sep 1) | **{dbl_30} days** ({dbl_note}) | **{g_repos:,}** (`+{int(sm.get('repos_added_in_2026', 0)):,}` in 2026) |",
                "",
                f"**Cohort shares ({snap_date}):** Community & Research `{shares.get('community', 0)}%` · Frontier Lab & Agent Corpora `{shares.get('frontier', 0)}%` · DeepMind Formal Papers `{shares.get('papers', 0)}%` · Core Foundations `{shares.get('core', 0)}%`",
                "",
            ]
        )
        milestones = growth.get("milestones") or []
        if milestones:
            lines.extend(
                [
                    "<details>",
                    "<summary><strong>Historical Milestones (2022–2026) &amp; Top Surge Repositories</strong> — click to expand</summary>",
                    "",
                    "| Date | Total `.lean` Files | Repos | Frontier &amp; Agents | DM Papers | Community | Core |",
                    "|---|---:|---:|---:|---:|---:|---:|",
                ]
            )
            for m in milestones:
                lines.append(
                    f"| `{m['date']}` | **{int(m.get('total_files', 0)):,}** | {int(m.get('repo_count', 0)):,} | {int(m.get('frontier', 0)):,} | {int(m.get('papers', 0)):,} | {int(m.get('community', 0)):,} | {int(m.get('core', 0)):,} |"
                )
            top_surge = growth.get("top_surge_repos") or []
            if top_surge:
                lines.extend(
                    [
                        "",
                        "**Top Repositories Driving the 2026 Surge:**",
                        "",
                        "| Repository | `.lean` Files | Launch Date | Cohort |",
                        "|---|---:|---|---|",
                    ]
                )
                for tr in top_surge[:10]:
                    lines.append(
                        f"| [`{tr['repo']}`](https://github.com/{tr['repo']}) | **{int(tr.get('formal_files', 0)):,}** | `{tr.get('launch_date', '')}` | `{tr.get('cohort', '')}` |"
                    )
            lines.extend(["", "</details>", ""])

    mit_repos = [r for r in repos if r["tier"] == "mit-cba"]
    mit_links = ", ".join(
        f"[`{r['full_name']}`](directory/by-repo/{repo_slug(r['full_name'])}.md)"
        for r in mit_repos
    ) or "[`ricfulop/fuzzy-null-cone-gravity`](directory/by-repo/ricfulop__fuzzy-null-cone-gravity.md)"

    lines.extend(
        [
        "## Live Corpus Totals",
        "",
        "| Headline Metric | Exact Count | Delta (Prev Sync) | Notes |",
        "|---|---:|---:|---|",
        f"| **Lean 4 Lemmas & Declarations** | **{decl_count:,}** | — | Indexed across {decl_repos:,} repos + live Mathlib4 `.olean` pass-through |",
        f"| **Lean 4 `.lean` Files** | **{lean4_total:,}** | `{_fmt_delta(deltas.get('lean4_files_delta', 0))}` | Across {summary.get('lean4_repositories', 0)} Lean 4 repositories (`truncated: false`) |",
        f"| **Grand Total Formal Proof Files** | **{summary.get('grand_total_formal_files', 0):,}** | `{_fmt_delta(deltas.get('grand_total_delta', 0))}` | Lean 4 + Isabelle AFP + Rocq MathComp + Metamath |",
        f"| **Tracked Repositories** | **{summary.get('total_repositories', 0)}** | `{_fmt_delta(deltas.get('repos_delta', 0))}` | Incl. {summary.get('formal_papers_period_repos', 0)} `google-deepmind/formal-papers-*` period archives |",
        f"| **Distinct Formalized Papers** | **{summary.get('total_formalized_papers', 0):,}** | `{_fmt_delta(deltas.get('papers_delta', 0))}` | Plus **{summary.get('afp_entries', 0):,}** Isabelle AFP entries |",
        f"| **MIT CBA Lean 4 Files** | **{summary.get('mit_cba_lean_files', 0):,}** | — | {mit_links} |",
        f"| **PaperLib `@[megatheorem]` Axioms** | **{summary.get('megatheorem_decl_files', 0):,}** | `{_fmt_delta(deltas.get('megatheorem_decl_delta', 0))}` | `{summary.get('megatheorem_corollary_files', 0):,}` corollary files tagged |",
        f"| **All Repository Files (Any Ext.)** | **{summary.get('total_all_repo_files', 0):,}** | — | Untruncated `git ls-tree` across all linked heads |",
        f"| **Upstream Source Mirror Footprint** | **{_fmt_kb(upstream_lean4_kb)}** (Lean 4) | — | **{_fmt_kb(upstream_all_kb)}** all {summary.get('total_repositories', len(repos))} repos; compressed index is **{_fmt_bytes(idx_bytes)}** |",
        "",
    ])

    # Featured MIT CBA section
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
        "- `GET https://api.gigalean.org/api/v1/repos?tier=&domain=&assistant=&trust_level=&verified_only=&sorry_free=&t0_only=`: Filterable repository catalog with pinned commit SHAs, Lean toolchains, and T0/T3 assurance coverage",
        "- `GET https://api.gigalean.org/api/v1/search?q=<query>&domain=&repo=&assistant=&tier=&sorry_free=true&t0_only=false&limit=25`: Sub-10ms SQLite FTS5 search over all formal modules (`sorry_free=true` by default; `t0_only=true` restricts to T0 kernel-verified modules)",
        "- `POST https://api.gigalean.org/api/v1/search/hybrid` (or `GET /api/v1/search/hybrid?q=<query>`): Chat 1.2 Stage 1 hybrid retrieval across declarations (`prefer_mathlib=true`, `prefer_cslib=auto`, `exclude_private=true`, `sorry_free=true`, `include_compiled=true`, `deduplicate=true`), repository modules, and formalized papers in one call, partitioned into `directly_callable` (`is_foundation_core=true`: Mathlib/Lean core, plus CSLib in CS/verification domains or cslib manifests) vs `external_reference`",
        "- `GET https://api.gigalean.org/api/v1/typesearch?q=<pattern>&repo=&domain=&kind=&prefer_mathlib=true&prefer_cslib=auto&exclude_private=true&sorry_free=true&t0_only=false&include_compiled=true&deduplicate=true&lean_version=&include_upstream=true&limit=25` (and `POST /api/v1/typesearch` with JSON body + inline `lake_manifest`): Type Search — Lean 4 declaration, compiled `.olean` elaborated-type, and conclusion (`|- ...`, `(?a -> ?b) -> List ?a -> List ?b`, `\"substr\"`) search across GigaLean decl shards + optional live Mathlib4 `.olean` pass-through",
        "- `POST https://api.gigalean.org/api/v1/typesearch/batch`: Batch up to 16 type/conclusion queries in one RTT (`prefer_mathlib=true`, `prefer_cslib=auto`, `exclude_private=true`, `sorry_free=true`, `include_compiled=true`, `deduplicate=true` by default) with deduplicated foundation-prioritized `merged_hits`",
        "- `POST https://api.gigalean.org/api/v1/subgoal-retrieve`: v10 P1 mid-proof retrieval — extract up to 4 (max 16) missing-lemma queries from a failed Lean proof, compiler diagnostic, and stuck goal statement, returning foundation-first `sorry_free=true` hits split into `directly_callable` vs `external_reference`",
        "- `POST https://api.gigalean.org/api/v1/decls/batch`: Batch up to 256 pinned declaration header lookups in one RTT",
        "- `GET https://api.gigalean.org/api/v1/typesearch/stats`: Indexed Lean 4 declaration count and repository coverage for Type Search",
        "- `GET https://api.gigalean.org/api/v1/papers?q=&domain=&limit=25`: Search formalized research papers and Isabelle AFP entries",
        "- `GET https://api.gigalean.org/api/v1/decl?decl_id=<id>` reads one complete proof-free source header at the indexed SHA (plus compiled `elaborated_type` and T0/T3 assurance metadata). Retry type search on `stale_snapshot`.",
        "- `GET https://api.gigalean.org/api/v1/decls?repo=<owner/repo>&path=<relpath>&max_decls=200` returns source headers. Omit cursor initially, then pass `next_cursor` while `truncated` is true.",
        "- `GET https://api.gigalean.org/api/v1/imports?repo=<owner/repo>&path=<relpath>`: Resolve Lean 4 imports back to upstream GigaLean repositories",
        "- `GET https://api.gigalean.org/api/v1/leaderboard?kind=&domain=&repo=&q=&sort=impact&limit=25`: Missing Lemma & `@[megatheorem]` Leaderboard ranked by downstream corollary fan-out and cross-declaration references for proving fleets",
        "- `GET https://api.gigalean.org/api/v1/megatheorems?repo=<owner/repo>&path=<relpath>`: Audit `@[megatheorem]` declarations and axioms",
        "- `POST https://api.gigalean.org/api/v1/translate` (and `GET /api/v1/translate`): Deterministic zero-LLM Lean 4 -> English reader (`EST`/`STE`; set `include_spec_audit=true` for alignment checks)",
        "- `POST https://api.gigalean.org/api/v1/spec-audit`: Statement-specification alignment auditor detecting `Nat` subtraction, division-by-zero, vacuous hypotheses, and informal-vs-formal mismatches",
        "- `GET https://api.gigalean.org/api/v1/t0/coverage`, `GET /api/v1/t0/receipt`, `GET /api/v1/t0/pools`, `GET /api/v1/t0/queue`, `POST /api/v1/t0/replay`: Live corpus-wide T0 cryptographic kernel verification coverage, Merkle dependency-cone receipts, base pools, and `.olean` kernel replay",
        "- `GET https://api.gigalean.org/api/v1/t3/summary`, `GET /api/v1/t3/repo`, `GET /api/v1/t3/file`, `GET /api/v1/t3/queue`: Transitive-T3 static dependency-cone audit reports and T0-eligibility work queue",
        "- `GET https://api.gigalean.org/api/v1/vbm/blocks`, `POST https://api.gigalean.org/api/v1/vbm/blocks`, `GET https://api.gigalean.org/api/v1/vbm/blocks/{id}`, `GET https://api.gigalean.org/api/v1/vbm/audit`, `GET|POST https://api.gigalean.org/api/v1/vbm/audit-toolchain`, `GET https://api.gigalean.org/api/v1/vbm/export`: Layer 3 Verified Block Model (VBM) convenience registry (list/search including name-invariant `structural_query`, upstream SHA & toolchain-drift audits, and portable local-first Lean 4 bundle export)",
        "- `GET https://api.gigalean.org/api/v1/trending`, `GET /api/v1/profiles`, `GET /api/v1/profiles/{handle}`, `GET /api/v1/attributions`: Live trending formalization feed and researcher attribution profiles",
        "",
        "## Streamable HTTP MCP, One-Command Install & Agent Skill",
        "- One-command setup (CLI + MCP + SKILL.md): `curl -fsSL https://gigalean.org/install.sh | sh` (pass `--local` for local clone + private Layer-3 VBM)",
        "- [MCP Discovery Manifest](https://gigalean.org/.well-known/mcp.json): Machine-readable MCP 2025-11-25 server metadata (`stdio` + Streamable HTTP)",
        "- [Agent Skill Guide](https://gigalean.org/skills/gigalean/SKILL.md): End-to-end RLM–VBM workflow instructions for coding & research agents",
        "- `POST https://api.gigalean.org/mcp/v1` (and `GET https://api.gigalean.org/mcp/v1` for server info): JSON-RPC 2.0 Streamable HTTP MCP endpoint exposing all 35 tools (`gigalean_stats`, `gigalean_hybrid_search`, `gigalean_search`, `gigalean_type_search`, `gigalean_type_search_batch`, `gigalean_subgoal_retrieve`, `gigalean_leaderboard`, `gigalean_search_papers`, `gigalean_get_decl`, `gigalean_get_decls_batch`, `gigalean_read_decls`, `gigalean_imports`, `gigalean_megatheorems`, `gigalean_domains`, `gigalean_repos`, `gigalean_lean_to_english`, `gigalean_spec_audit`, `gigalean_audit_lean`, `gigalean_t0_coverage`, `gigalean_t0_receipt`, `gigalean_t3_summary`, `gigalean_t3_repo`, `gigalean_t3_file`, `gigalean_verifier_status`, `gigalean_vbm_list_blocks`, `gigalean_vbm_get_block`, `gigalean_vbm_register`, `gigalean_vbm_audit`, `gigalean_vbm_audit_toolchain`, `gigalean_vbm_export_bundle`, `gigalean_search_researchers`, `gigalean_get_researcher`, `gigalean_submit_proof`, `gigalean_get_submission`, `gigalean_submission_receipt`) and 6 resources (`llms.txt`, `summary.json`, `leaderboard.json`, `openapi.json`, `t0-coverage.json`, `SKILL.md`)",
        "- **Companion VBM Headless MCP & Workbench:** `POST https://vbm.gigalean.org/mcp/v1` (discovery: `https://vbm.gigalean.org/.well-known/mcp.json`, workbench: `https://vbm.gigalean.org`) — 23-tool headless Lean 4 & Verified Block Model verification MCP server",
        "- **Editors, SDKs & Scientific Integrations (`https://gigalean.org/#code`):** TypeScript/JS SDK (`@gigalean/sdk`, `https://github.com/ricfulop/gigalean-js`), VS Code / Cursor (`https://github.com/ricfulop/gigalean-vscode`), Neovim (`https://github.com/ricfulop/gigalean.nvim`), Native Lean 4 Client (`https://github.com/ricfulop/gigalean-lean4`), and Wolfram Language Paclet (`MITCBA/GigaLean`, `https://github.com/ricfulop/gigalean-wolfram`, paired with `Wolfram/LeanLink`)",
        "",
        "## v10 + Chat 1.2 Verify-Mode Proof Loop (High-Success Retrieval & Repair)",
        "1. **Stage 1 — Initial Hybrid Retrieval:** Call `gigalean_hybrid_search` (`POST /api/v1/search/hybrid`) across declarations, repositories/modules, and papers (`prefer_mathlib=true`, `prefer_cslib=auto`, `exclude_private=true`, `sorry_free=true`, `include_compiled=true`, `deduplicate=true`; pass `t0_only=true` for cryptographic kernel receipts).",
        "2. **Stage 2 — Model-Directed Search (up to 5 additional queries):** Issue up to 5 targeted follow-up queries via `gigalean_type_search_batch` (`POST /api/v1/typesearch/batch`), `gigalean_search`, and `gigalean_search_papers`. Invoke `directly_callable` (`is_foundation_core=true`: Mathlib 4 core + CSLib when active) lemmas directly and treat `external_reference` hits as blueprints unless imported.",
        "3. **Stage 3 — Mid-Proof Retrieval (P1, up to 4 queries per repair round):** When Lean verification fails, extract the stuck prefix goal state (P2) and call `gigalean_subgoal_retrieve` (`POST /api/v1/subgoal-retrieve`) with `goal_statement`, `diagnostic`, and `failed_code`.",
        "4. **Stage 4 — Adaptive Repair, Spec Audit & Local-First VBM:** Apply newly retrieved foundation-first lemmas and extracted stuck proof goals; try bounded `rw`/`simp only` finishers (P0), audit theorem statements with `gigalean_spec_audit` before trusting/submitting, and persist authoritative proofs in a local-first VBM store pinned to your exact `lean-toolchain`.",
        "",
        "## Proof & Repository Submissions (T0 Lean 4.37.1 Verification)",
        "- `POST https://api.gigalean.org/api/v1/submissions`: Submit a new Lean 4 proof snippet or formal repository (runs instant static sorry/axiom audit, emits `formalization.yaml`, and queues Lean 4 snippets for live `bwrap`-sandboxed T0 `turbo-lean` kernel verification on `leanprover/lean4:v4.37.1`)",
        "- `GET https://api.gigalean.org/api/v1/submissions`: List queued and T0-verified proof submissions",
        "- `GET https://api.gigalean.org/api/v1/submissions/{id}`: Poll live T0 verification tier (`static_checked` → `t0_kernel_verified` / `t0_rejected`) and receipt metadata",
        "- `GET https://api.gigalean.org/api/v1/submissions/{id}/receipt`: Download the signed Ed25519/BLAKE3 `VerificationReceipt` JSON for offline verification via `turbo-lean verify-receipt`",
        "- `GET https://api.gigalean.org/api/v1/verifier/status`: Live T0 Lean 4.37.1 `turbo-lean` + `bwrap` sandbox verifier status & Ed25519 public key",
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
        "- `gigalean/rlm_env.py` (`GigaLeanRLMEnv`): `hybrid_search()`, `subgoal_retrieve()`, `search()`, `papers()`, `domain_slice()`, `fetch_file()`, `type_search()`, `type_search_batch()`, `get_decl()`, `read_decls()`, `imports()`, `megatheorems()`",
        "- `gigalean/vbm_bridge.py` (`VBMVerifiedStore`, local-first authoritative store): `register_block()`, `search_blocks()`, `get_block_with_receipt()`, `audit_upstream_changes()`, `audit_toolchain_drift()`, `retract_on_toolchain_change()`, `export_local_bundle()`, `retract_affected()`, `extract_structural_signature()`",
        "- `gigalean/spec_alignment.py`: `audit_statement_alignment()`",
        "- CLI: `python3 scripts/gigalean.py {stats,domains,repos,search,papers,typesearch,typesearch-batch,hybrid,subgoal-retrieve,decl,decls,imports,megatheorems,translate,spec-audit,audit-lean,t0-coverage,t0-receipt,t3,vbm,fetch,rlm-demo} --json`",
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
