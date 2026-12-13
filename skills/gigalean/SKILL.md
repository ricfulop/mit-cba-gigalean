---
name: gigalean
description: Query, type-search, slice, audit, and submit verified Lean 4 proofs across 2.1M+ files, 468+ repositories, searchable domains, 28,000+ formalized papers, and millions of declarations via the MIT CBA GigaLean Directory (gigalean.org / api.gigalean.org). Works natively with alphaXiv OpenResearch (`orx`), Claude Code, Cursor, Codex, Gemini CLI, and Lean 4 toolchains (`lean-lsp-mcp`, `lean4-skills`, Lake).
---

# MIT CBA GigaLean Skill (`gigalean.org`)

Use this skill whenever an agent needs to discover existing Lean 4 theorems, run declaration/type-signature/conclusion Type Search, search 28,000+ formalized research papers, inspect declaration signatures without context rot, audit `@[megatheorem]` axioms, chain verified lemmas across repositories, or submit a new Lean 4 proof to the MIT CBA GigaLean Directory.

## 0. One-Command Install (`curl`)
Install the standalone `gigalean` CLI, download `SKILL.md`, and auto-configure the hosted Streamable HTTP MCP server (`https://api.gigalean.org/mcp/v1`) for detected agents (Claude Code, Cursor, Codex, Gemini CLI, OpenResearch):

```bash
curl -fsSL https://gigalean.org/install.sh | sh
```

Add `--local` (`curl -fsSL https://gigalean.org/install.sh | sh -s -- --local`) to also clone `mit-cba-gigalean` into `~/.gigalean/repo` for offline SQLite FTS5 & private Layer-3 VBM persistence.

## 1. Connect GigaLean to OpenResearch (`orx`) & Coding Agents

### Option A — Hosted Streamable HTTP MCP & REST API (Recommended · Zero Local Setup)
Connect directly to the hosted production service on `https://api.gigalean.org` (no local clone required):

```json
{
  "mcpServers": {
    "gigalean": {
      "url": "https://api.gigalean.org/mcp/v1"
    }
  }
}
```

- **Streamable HTTP MCP endpoint:** `POST https://api.gigalean.org/mcp/v1` (supports MCP protocol versions `2025-11-25`, `2025-06-18`, `2025-03-26`, and `2024-11-05`; `GET /mcp/v1` with `Accept: text/event-stream` returns `405 Method Not Allowed` per spec).
- **Hosted REST API (`https://api.gigalean.org`):**
  - `GET /api/openapi.json` — OpenAPI 3.1 spec with typed request/response schemas
  - `GET /api/v1/search?q=<query>&domain=&repo=&limit=20` — sub-10 ms SQLite FTS5 search over 2.11M+ formal files across 468+ repositories
  - `GET /api/v1/typesearch?q=<pattern>&repo=&domain=&kind=&include_upstream=true&limit=25` — Lean 4 declaration, type-signature, and `|-` conclusion Type Search (4.37M+ declarations scaling to full corpus + optional Mathlib4 `.olean` pass-through)
  - `GET /api/v1/typesearch/stats?include_repos=1` — live declaration index coverage
  - `GET /api/v1/papers?q=&domain=&limit=25` — 28,195+ formalized papers + 1,043 Isabelle AFP entries
  - `GET /api/v1/decl?decl_id=<id>` reads one complete proof-free source header at the indexed SHA. Retry type search on `stale_snapshot`.
  - `GET /api/v1/decls?repo=<owner/repo>&path=<relpath>&max_decls=200` returns source headers. Omit cursor initially, then pass `next_cursor` while `truncated` is true.
  - `GET /api/v1/imports?repo=<owner/repo>&path=<relpath>` — resolve imports to upstream repositories
  - `GET /api/v1/leaderboard?kind=&domain=&repo=&q=&sort=impact&limit=25` — Missing Lemma & `@[megatheorem]` Leaderboard ranked by downstream corollary fan-out & cross-declaration references for autonomous proving fleets
  - `GET /api/v1/megatheorems?repo=<owner/repo>&path=<relpath>` — audit `@[megatheorem]` & unproved axioms
  - `POST /api/v1/translate` & `GET /api/v1/translate` — deterministic zero-LLM Lean 4 → English reader (`EST` / `STE`, raw source or SHA-pinned file)
  - `POST /api/v1/audit-lean` & `POST /api/v1/submissions` — static Lean 4 audit and public proof/repository submission

> **Read-Only vs. Layer-3 VBM Persistence:** Treat hosted `https://api.gigalean.org` as a **shared public service** for read-only discovery (`gigalean_search`, `gigalean_type_search`, `gigalean_search_papers`, `gigalean_get_decl`, `gigalean_read_decls`, `gigalean_imports`, `gigalean_megatheorems`) and public proof submissions (`gigalean_submit_proof`). For private or per-project **Layer-3 VBM** persistence (`gigalean_vbm_register` / `gigalean_vbm_audit`), run GigaLean locally via Option B so your verified block store stays isolated on your own disk.

### Option B — Local Stdio / HTTP MCP Daemon (Private Layer-3 VBM & Optional Local Full-Corpus DB)
For local-first VBM persistence or querying a local full-corpus `gigalean_decls_full.db` alongside hosted `gigalean`:

```json
{
  "mcpServers": {
    "gigalean-local": {
      "command": "python3",
      "args": ["/path/to/mit-cba-gigalean/scripts/gigalean_mcp.py", "--transport", "stdio"]
    }
  }
}
```

Or run a local Streamable HTTP daemon:

```bash
python3 scripts/gigalean_mcp.py --transport http --host 127.0.0.1 --port 8420
```

### Option C — Static CDN Orientation (`https://gigalean.org`)
Fetch live static snapshots directly from Cloudflare Edge:
- `GET https://gigalean.org/llms.txt` — agent orientation, REST/MCP endpoints, and current domain map
- `GET https://gigalean.org/.well-known/mcp.json` — machine-readable MCP & OpenAPI discovery manifest
- `GET https://gigalean.org/api/summary.json` — live corpus totals, deltas, and domain counts
- `GET https://gigalean.org/api/repos.json` — all 468+ tracked repositories with exact pinned commit SHAs
- `GET https://gigalean.org/api/taxonomy.json` — canonical domains (including `materials-science-mechanics`, `law-policy-compliance`, `hardware-circuits-zk`, `tensors-ml-gpu`, `quantum-computation-info`)
- `GET https://gigalean.org/index/papers.jsonl.gz` — 28,195+ formalized papers & 1,043 AFP entries

## 2. Standard Agent Protocol (Index-First, RLM-Second)

Never blindly clone multi-gigabyte proof archives or dump full proof bodies into context:

1. **Orient:** Call `gigalean_stats` (or fetch `https://gigalean.org/api/summary.json`) to check pinned SHAs and domain counts.
2. **Narrow (< 10 ms):** Call `gigalean_search(query, domain?, repo?, limit=20)`, `gigalean_type_search(query, repo?, domain?, kind?, include_upstream=true)` (Type Search: Lean 4 declaration, type-signature & `|-` conclusion search across GigaLean + Mathlib4 `.olean`), or `gigalean_search_papers(query, domain?)`.
3. **Read a declaration.** Pass the pinned hit’s `decl_id` to `gigalean_get_decl`. A null ID indicates an unpinned hit. Retry search on `stale_snapshot`. Treat `uncertain_header` as missing. For a file, use `gigalean_read_decls(repo, path, cursor?, max_decls=200)` and follow `next_cursor`. A syntax scan alone leaves `transitive_status` unknown.
4. **Audit Dependencies & Axioms:** Call `gigalean_imports(repo, path)` to resolve upstream `Mathlib`/`TauCeti`/`PaperLib`/`Physlib` targets and `gigalean_megatheorems(repo, path)` to find syntactically declared axioms. Use Lean to check transitive assumptions.
5. **Verify Locally with Lean 4:** Pair retrieved lemmas with `lake build`, `lean-lsp-mcp`, or `lean4-skills` inside an OpenResearch (`orx`) experiment worktree.
6. **Differential Model-vs-Code Audit (Executable Software/Kernels):** When your Lean 4 model formalizes a real C, Rust, Python, Go, JS, Java, or Julia program, passing Lean's kernel (`Γ ⊢ p : P`) only proves internal consistency — pair with [**Diffo**](https://github.com/pae-labs/Diffo) (`npx skills add pae-labs/Diffo` / `cargo install --locked diffo-cli`, `arXiv:2612.15219`) to differentially fuzz the executable Lean model against the real implementation on shared inputs before registering a VBM block.
7. **Pin & Persist Locally (Layer 3 VBM):** Register verified syntheses in a local `VBMVerifiedStore` (or local `gigalean-local` MCP via `gigalean_vbm_register`) pinned to exact `head_sha` tuples so `gigalean_vbm_audit` detects upstream moves cleanly.

## 3. Pairing with OpenResearch (`orx`) & Lean 4 Tooling

Inside an OpenResearch experiment node (`orx up`):
- Use `alphaXiv` MCP (`https://api.alphaxiv.org/mcp/v1`) to read the informal arXiv paper and extract theorem statements.
- Use hosted `gigalean` MCP (`https://api.gigalean.org/mcp/v1`: `gigalean_search_papers`, `gigalean_search`, `gigalean_type_search`, `gigalean_get_decl`, `gigalean_read_decls`) to locate existing Lean 4 prerequisites across `mathlib4`, `TauCeti`, `PaperLib`, `Physlib`, commercial ZK/ML/law repos, and MIT CBA repos.
- Use `lean-lsp-mcp` / `lake` to type-check new bridge lemmas in an isolated `orx` git worktree.
- Cross-check specialized Mathlib4 queries with **LeanSearch** (`leansearch.net`) and **Reservoir** (`reservoir.lean-lang.org`).
- For executable Lean 4 models of real code (C/Rust/Python/Julia/etc.), run [**Diffo**](https://github.com/pae-labs/Diffo) (`diffo preflight` + `diffo run --mode random --count 10000`) to catch model-vs-implementation bugs before submission.
- For deterministic Lean theorem prose (`EST`/`STE`) or arithmetic Fourier / Möbius shell computations, use `gigalean_lean_to_english` or pair with the 34-tool [**FVLT Fourier MCP**](https://hypatiaa.github.io/FVLT/tools/fvlt-fourier/) server (`hypatiaa/FVLT`).

## 4. Submitting New Lean 4 Proofs

Submit verified Lean 4 snippets or repositories directly from an agent via MCP (`gigalean_submit_proof`) or REST (`POST https://api.gigalean.org/api/v1/submissions`):

```json
{
  "tool": "gigalean_submit_proof",
  "arguments": {
    "kind": "proof_snippet",
    "title": "Spectral Gap Bound on Fuzzy Sphere",
    "author": "Your Name",
    "affiliation": "MIT CBA",
    "domain": "theoretical-physics-quantum-gravity",
    "paper_id": "arXiv:2601.00001",
    "lean_code": "theorem example_bound (n : Nat) : 0 ≤ n := Nat.zero_le n"
  }
}
```

Or submit via the web portal at `https://gigalean.org/#submit`.
