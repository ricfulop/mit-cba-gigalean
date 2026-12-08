---
name: gigalean
description: Query, slice, audit, and submit verified Lean 4 proofs across the 400,000+ file MIT CBA GigaLean Directory (gigalean.org). Works natively with alphaXiv OpenResearch (`orx`), Claude Code, Cursor, Codex, Gemini CLI, and Lean 4 toolchains (`lean-lsp-mcp`, `lean4-skills`, Lake).
---

# MIT CBA GigaLean Skill (`gigalean.org`)

Use this skill whenever an agent needs to discover existing Lean 4 theorems, search 25,000+ formalized research papers, inspect declaration signatures without context rot, audit `@[megatheorem]` axioms, chain verified lemmas across repositories, or submit a new Lean 4 proof to the MIT CBA GigaLean Directory.

## 1. Connect GigaLean to OpenResearch (`orx`) & Coding Agents

### Option A — Local Stdio MCP Server (Zero-Latency SQLite FTS5, ~2.8 ms p50)
Add to your OpenResearch / Claude Code / Cursor / Codex MCP config:

```json
{
  "mcpServers": {
    "gigalean": {
      "command": "python3",
      "args": ["/path/to/mit-cba-gigalean/scripts/gigalean_mcp.py", "--transport", "stdio"]
    }
  }
}
```

### Option B — Streamable HTTP MCP + REST Server (LAN / Cluster / Forgejo)
Run the server once for your lab or OpenResearch cluster:

```bash
python3 scripts/gigalean_mcp.py --transport http --host 127.0.0.1 --port 8420
```

Connect via Streamable HTTP MCP (`http://127.0.0.1:8420/mcp/v1`) or REST (`http://127.0.0.1:8420/api/v1/search?q=graviton`).

### Option C — Zero-Install Web Orientation (No Local Clone Required)
Fetch live metadata directly from `https://gigalean.org`:
- `GET https://gigalean.org/llms.txt` — single-fetch agent orientation & 22-domain map
- `GET https://gigalean.org/api/summary.json` — exact live totals, deltas, and compression metrics
- `GET https://gigalean.org/api/repos.json` — all 77 tracked repositories with pinned commit SHAs
- `GET https://gigalean.org/index/papers.jsonl.gz` — 25,259+ formalized papers & 1,043 AFP entries

## 2. Standard Agent Protocol (Index-First, RLM-Second)

Never blindly clone multi-gigabyte proof archives or dump full proof bodies into context:

1. **Orient:** Call `gigalean_stats` (or fetch `api/summary.json`) to check pinned SHAs and domain counts.
2. **Narrow (< 10 ms):** Call `gigalean_search(query, domain?, repo?, limit=20)`, `gigalean_type_search(query, repo?, domain?, kind?, include_upstream=true)` (Type Search: Lean 4 declaration, type-signature & `|-` conclusion search across GigaLean + Mathlib4 `.olean`), or `gigalean_search_papers(query, domain?)`.
3. **Slice Declarations (3.7×–5.5× token savings):** Call `gigalean_read_decls(repo, path)` to extract `theorem`, `lemma`, `def`, `structure`, `axiom`, and `@[megatheorem]` signatures with proof bodies stripped.
4. **Audit Dependencies & Axioms:** Call `gigalean_imports(repo, path)` to resolve upstream `Mathlib`/`TauCeti`/`PaperLib`/`Physlib` targets and `gigalean_megatheorems(repo, path)` to verify whether any unproved axioms are assumed.
5. **Verify Locally with Lean 4:** Pair retrieved lemmas with `lake build`, `lean-lsp-mcp`, or `lean4-skills` inside an OpenResearch (`orx`) experiment worktree.
6. **Pin & Persist (Layer 3 VBM):** Register verified syntheses with `gigalean_vbm_register` pinned to exact `head_sha` tuples so `gigalean_vbm_audit` detects upstream moves cleanly.

## 3. Pairing with OpenResearch (`orx`) & Lean 4 Tooling

Inside an OpenResearch experiment node (`orx up`):
- Use `alphaXiv` MCP (`https://api.alphaxiv.org/mcp/v1`) to read the informal arXiv paper and extract theorem statements.
- Use `gigalean` MCP (`gigalean_search_papers` / `gigalean_search` / `gigalean_read_decls`) to locate existing Lean 4 prerequisites across `mathlib4`, `TauCeti`, `PaperLib`, `Physlib`, and MIT CBA repos.
- Use `lean-lsp-mcp` / `lake` to type-check new bridge lemmas in an isolated `orx` git worktree.
- Cross-check specialized type queries with **Loogle** (`loogle.lean-lang.org`), **LeanSearch** (`leansearch.net`), and **Reservoir** (`reservoir.lean-lang.org`).

## 4. Submitting New Lean 4 Proofs

Submit verified Lean 4 snippets or repositories directly from an agent via MCP:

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

Or submit via the web portal at `https://gigalean.org/#submit` or REST `POST /api/v1/submissions`.
