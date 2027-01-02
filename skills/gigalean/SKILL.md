---
name: gigalean
description: Query, type-search, batch-retrieve, slice, translate, audit, and submit verified Lean 4 proofs across the continually growing MIT CBA GigaLean Directory (gigalean.org / api.gigalean.org). Works natively with alphaXiv OpenResearch (`orx`), Claude Code, Cursor, Codex, Gemini CLI, Zed, and Lean 4 toolchains (`lean-lsp-mcp`, `lean4-skills`, Lake).
---

# MIT CBA GigaLean Skill (`gigalean.org`)

Use this skill whenever an agent needs to discover existing Lean 4 theorems, run Mathlib-first declaration/type-signature/conclusion Type Search (single or batched), search formalized research papers, inspect proof-free declaration headers without context rot, audit `@[megatheorem]` axioms, translate Lean 4 declarations into deterministic English (`EST`/`STE`), chain verified lemmas across repositories, or submit a new Lean 4 proof to the MIT CBA GigaLean Directory.

> **Live Totals:** The corpus grows continuously across automated syncs. Never rely on static counts—call `gigalean_stats` (`GET https://api.gigalean.org/api/v1/stats`, or `gigalean stats`) to inspect live file, repository, declaration, and paper totals.

## 0. One-Command Install (`curl`)
Install the standalone `gigalean` CLI, download `SKILL.md`, and auto-configure the hosted Streamable HTTP MCP server (`https://api.gigalean.org/mcp/v1`) for detected agents (Claude Code, Cursor, Codex, Gemini CLI, OpenResearch, Zed):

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
  - `GET /api/v1/stats` — live corpus totals, snapshot ID, domain counts, and sync deltas
  - `GET /api/v1/search?q=<query>&domain=&repo=&sorry_free=true&t0_only=false&limit=20` — sub-10 ms SQLite FTS5 search over all indexed formal proof modules (`sorry_free=true` by default; pass `sorry_free=false` to include incomplete proofs or `t0_only=true` for cryptographic T0 kernel receipts)
  - `POST /api/v1/search/hybrid` (or `GET /api/v1/search/hybrid?q=<query>`) — Chat 1.2 Stage 1 hybrid retrieval across declarations (Mathlib-first, plus CSLib-core when `prefer_cslib=true` or in CS/verification domains, public-only, `sorry_free=true`, `include_compiled=true`, `deduplicate=true` by default), repository modules, and formalized papers in one call, partitioned into `directly_callable` (`is_foundation_core=true`, i.e., `is_mathlib_core=true` or `is_cslib_core=true` when enabled) vs `external_reference`
  - `GET /api/v1/typesearch` & `POST /api/v1/typesearch` — Lean 4 declaration, type-signature, and `|-` conclusion Type Search over the full declaration index, compiled `.olean` elaborated types (`include_compiled=true`), and optional live Mathlib4 `.olean` pass-through (`sorry_free=true`, `deduplicate=true` by default; pass `t0_only=true` for T0-verified hits; pass `prefer_cslib=true` or inline JSON `lake_manifest` on `POST /api/v1/typesearch` / MCP to boost `leanprover/cslib` alongside Mathlib/Lean core; pass `snapshot_id` for strict snapshot pinning). Returns inline `source_header`, `elaborated_type`, `type_match_mode`, `is_private`, `is_mathlib_core`, `is_cslib_core`, `is_foundation_core`, `assurance_level`, `t0_verified`, `t0_receipt_url`, `duplicate_count`, `also_in`, `module`, `commit_sha`, `lean_toolchain`, and `snapshot_id`.
  - `POST /api/v1/typesearch/batch` — execute 1–16 type/conclusion queries in a single RTT (`prefer_mathlib=true`, optional `prefer_cslib` or inline JSON `lake_manifest`, `exclude_private=true`, `sorry_free=true`, `include_compiled=true`, `deduplicate=true` by default) and return per-query results plus deduplicated, foundation-prioritized `merged_hits` (`mathlib_core_count`, `cslib_core_count`, `external_count`).
  - `POST /api/v1/subgoal-retrieve` — v10 P1 mid-proof retrieval: extract up to 4 (max 16) missing-lemma queries from a failed Lean proof, compiler diagnostic, and stuck goal statement, run a single-RTT Mathlib/CSLib-aware `sorry_free=true` batch lookup (`t0_only`, `include_compiled`, `deduplicate`), and return `directly_callable` vs `external_reference` hits.
  - `GET /api/v1/typesearch/stats?include_repos=1` — live declaration index coverage
  - `GET /api/v1/papers?q=&domain=&limit=25` — formalized research papers and Isabelle AFP entries
  - `GET /api/v1/decl?decl_id=<id>` — read one complete proof-free source header at the indexed SHA (plus `elaborated_type`, `compiled_const_deps`, `assurance_level`, `t0_verified`, and `t0_receipt_url` when available). Retry type search on `stale_snapshot`.
  - `POST /api/v1/decls/batch` — fetch up to 256 pinned declaration headers in one RTT (`snapshot_id`, `exclude_private`).
  - `GET /api/v1/decls?repo=<owner/repo>&path=<relpath>&max_decls=200` — proof-free source headers for a file. Omit cursor initially, then pass `next_cursor` while `truncated` is true.
  - `GET /api/v1/imports?repo=<owner/repo>&path=<relpath>` — resolve imports to upstream repositories
  - `GET /api/v1/leaderboard?kind=&domain=&repo=&q=&sort=impact&limit=25` — Missing Lemma & `@[megatheorem]` Leaderboard ranked by downstream corollary fan-out & cross-declaration references for autonomous proving fleets
  - `GET /api/v1/megatheorems?repo=<owner/repo>&path=<relpath>` — audit `@[megatheorem]` & unproved axioms
  - `POST /api/v1/translate` & `GET /api/v1/translate` — deterministic zero-LLM Lean 4 → English reader (`EST` / `STE`, raw source or SHA-pinned file; pass `include_spec_audit=true` and optional `informal_statement` to attach alignment checks)
  - `POST /api/v1/spec-audit` (`gigalean_spec_audit`) — Statement–Specification Alignment Auditor detecting `Nat` truncated subtraction, unchecked division by zero, vacuous/contradictory hypotheses, trivial conclusions, unused binders, and informal-vs-formal mismatches (plus optional `turbo-lean spec-card`/`falsify`)
  - `GET /api/v1/t0/coverage`, `GET /api/v1/t0/receipt`, `POST /api/v1/t0/replay`, `GET /api/v1/t3/{summary,repo,file}`, & `GET /api/v1/verifier/status` (`gigalean_t0_*`, `gigalean_t3_*`, `gigalean_verifier_status`) — live corpus-wide T0 cryptographic kernel verification coverage, Merkle dependency-cone receipts, Transitive-T3 static audit status, `.olean` kernel replay, and Lean 4.37.1 verifier daemon health
  - `POST /api/v1/audit-lean`, `POST /api/v1/submissions`, `GET /api/v1/submissions/{id}`, & `GET /api/v1/submissions/{id}/receipt` (`gigalean_audit_lean`, `gigalean_submit_proof`, `gigalean_get_submission`, `gigalean_submission_receipt`) — static Lean 4 audit, authenticated proof/repository submission, live T0 verification polling, and signed Ed25519/BLAKE3 receipt retrieval
  - `GET /api/v1/vbm/blocks`, `POST /api/v1/vbm/blocks`, `GET /api/v1/vbm/blocks/{id}`, `GET /api/v1/vbm/audit`, `GET|POST /api/v1/vbm/audit-toolchain`, & `GET /api/v1/vbm/export` (`gigalean_vbm_*`) — Layer-3 VBM block discovery (including name-invariant `structural_query`), toolchain-drift auditing, upstream retraction cascades, and portable local-first Lean 4 bundle export

> **Local-First VBM Authority Policy:** Treat hosted `https://api.gigalean.org` as a **shared public convenience cache** for read-only discovery, T0/T3 assurance inspection, spec auditing, and proof submissions. Keep authoritative Layer-3 VBM proof state in your own version-controlled local Lean 4 repository (or local `gigalean-local` MCP via Option B), pin your exact `lean-toolchain`, export hosted copies with `gigalean_vbm_export_bundle`, check toolchain moves with `gigalean_vbm_audit_toolchain`, and recheck final proofs locally with `lake build` or `turbo-lean`.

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
- `GET https://gigalean.org/api/repos.json` — all tracked repositories with exact pinned commit SHAs
- `GET https://gigalean.org/api/taxonomy.json` — canonical domains (including `langlands-automorphic`, `materials-science-mechanics`, `law-policy-compliance`, `hardware-circuits-zk`, `tensors-ml-gpu`, `quantum-computation-info`)
- `GET https://gigalean.org/index/papers.jsonl.gz` — formalized papers & Isabelle AFP entries

## 2. v10 + Chat 1.2 Verify-Mode Proof Loop (`stream_turn` Protocol)

Single-shot proving without diagnostic-driven retrieval has low success. Always execute the full 4-stage **v10 + Chat 1.2 Verify-mode loop** when proving or repairing Lean 4 theorems:

1. **Stage 1 — Initial Hybrid Retrieval (Declarations + Repositories + Papers):**
   Call `gigalean_hybrid_search(query, prefer_mathlib=true, exclude_private=true, lean_version?)` (or `gigalean hybrid "<query>"` / `POST /api/v1/search/hybrid`) to gather candidate Mathlib/Lean core lemmas, repository modules, and formalized papers in one call.
2. **Stage 2 — Model-Directed Search (Up to 5 Additional Queries):**
   From your proof plan, issue up to 5 targeted follow-up queries across type/conclusion patterns (`gigalean_type_search_batch` with `prefer_mathlib=true, exclude_private=true`, e.g. `|- <conclusion>` and key operator lemmas), module search (`gigalean_search`), and paper search (`gigalean_search_papers`). Always partition declaration hits:
   - **`directly_callable` (`is_foundation_core: true`, i.e., `is_mathlib_core: true` or `is_cslib_core: true` when `prefer_cslib` is active):** Safe to invoke directly in a Mathlib4 / Lean 4 (or CSLib-enabled) project (verify exact signature against inline `source_header`).
   - **`external_reference` (`is_foundation_core: false`):** Do **not** blindly invoke unless that repository is in your `lakefile.toml` / `lakefile.lean`; treat as a proof-strategy blueprint or inspect its imports via `gigalean_imports`.
   - Pin `lean_version` from the workspace `lean-toolchain` (`gigalean typesearch --lean-version auto ...`) and pass `--prefer-cslib` or `--lake-manifest lake-manifest.json` when working on CS/verification projects so `leanprover/cslib` lemmas promote into `directly_callable`.
3. **Stage 3 — Lean Verification + P0 Amplification + P2 Prefix Goal Extraction:**
   Compile the candidate proof locally with Lean (`lake env lean` / `lean-lsp-mcp`).
   - **P0 Lean-side finishers:** When a proof leaves simple open goals, try non-cyclic `rw [...]` + `rfl` and `simp only [<verified_lemmas>]` / `omega` / `ring` / `linarith` / `positivity` leaf finishers before spending another full rewrite round.
   - **P2 Prefix goal extraction:** When a tactic script fails mid-proof, isolate the deepest valid tactic prefix (insert `sorry` or inspect via `lean-lsp-mcp`) to capture the **exact stuck goal state (`⊢ ...`)** rather than repairing blindly from the top-level theorem.
4. **Stage 4 — Mid-Proof Retrieval (P1) + Adaptive Repair (Per Repair Round):**
   On every failed verification round, run **P1 mid-proof retrieval** using the failed proof, Lean diagnostics, and extracted stuck goal to generate up to **4 additional searches per repair round**:
   - Call `gigalean_subgoal_retrieve(goal_statement, diagnostic, failed_code, max_queries=4, prefer_mathlib=true, sorry_free=true, lean_version?)` (or `gigalean subgoal-retrieve` / `POST /api/v1/subgoal-retrieve`).
   - Feed the newly retrieved `directly_callable` lemmas + extracted stuck goal into adaptive repair:
     - **Round 1:** Focused repair targeting the exact stuck subgoal and diagnostic.
     - **Round 2+ (escalation):** Try orthogonal strategies (direct rewrite/reverse `←` rewrite, structural induction with generalized accumulators, `simp only` with retrieved Mathlib lemmas, explicit `have` bridge lemma, or `calc` chain).
   - Repeat up to your repair budget; only claim verification after Lean passes with zero `sorry` and clean `#print axioms`.

## 3. Standard Agent Protocol (Index-First, RLM-Second)

Never blindly clone multi-gigabyte proof archives or dump full proof bodies into context:

1. **Orient:** Call `gigalean_stats` (or fetch `https://gigalean.org/api/summary.json`) to check live totals, `snapshot_id`, pinned SHAs, and domain counts.
2. **Narrow (< 10 ms):** Call `gigalean_search(query, domain?, repo?, limit=20)`, `gigalean_type_search(query, prefer_mathlib=true, exclude_private=true, lean_version?)`, `gigalean_type_search_batch(queries=[...])`, or `gigalean_search_papers(query, domain?)`.
3. **Read declarations without context rot:** Inline `source_header` (plus compiled `.olean` `elaborated_type`, canonical dedup `also_in`, and T0/T3 `assurance_level` / `t0_verified`) is already returned on type-search hits. To fetch a specific pinned header, pass `decl_id` to `gigalean_get_decl` (or batch up to 256 via `gigalean_get_decls_batch`). Retry search on `stale_snapshot`. For a file, use `gigalean_read_decls(repo, path, cursor?, max_decls=200)` and follow `next_cursor`.
4. **Audit Dependencies, T0/T3 Assurance & Statement Alignment:** Call `gigalean_imports(repo, path)` to resolve upstream targets, `gigalean_megatheorems(repo, path)` to inspect `@[megatheorem]` axioms, `gigalean_t0_receipt` / `gigalean_t3_file` to inspect cryptographic T0 kernel receipts and transitive-T3 dependency-cone cleanliness, and `gigalean_spec_audit(source, informal_statement?)` to catch formal-vs-informal specification traps (`Nat` subtraction, division by zero, vacuous hypotheses) before trusting or submitting a theorem.
5. **Verify Locally with Lean 4:** Pair retrieved lemmas with `lake build`, `turbo-lean`, `lean-lsp-mcp`, or `lean4-skills` inside an OpenResearch (`orx`) experiment worktree.
6. **Differential Model-vs-Code Audit (Executable Software/Kernels):** When your Lean 4 model formalizes a real C, Rust, Python, Go, JS, Java, or Julia program, passing Lean's kernel (`Γ ⊢ p : P`) only proves internal consistency — pair with [**Diffo**](https://github.com/pae-labs/Diffo) (`npx skills add pae-labs/Diffo` / `cargo install --locked diffo-cli`, `arXiv:2612.15219`) to differentially fuzz the executable Lean model against the real implementation on shared inputs before registering a VBM block.
7. **Pin & Persist Locally (Layer 3 VBM):** Register verified syntheses with pinned `head_sha` tuples and exact `lean_toolchain` in a local `VBMVerifiedStore` (or local `gigalean-local` MCP via `gigalean_vbm_register`), discover existing reusable blocks with `gigalean_vbm_list_blocks(structural_query=...)`, audit upstream & toolchain drift with `gigalean_vbm_audit` / `gigalean_vbm_audit_toolchain`, and export portable local verification bundles with `gigalean_vbm_export_bundle`.
8. **Track Submitted Proofs to T0 Completion:** After calling `gigalean_submit_proof` (or `gigalean submit`), poll `gigalean_get_submission(submission_id)` / `gigalean submission get <id>` and download the signed Ed25519/BLAKE3 receipt via `gigalean_submission_receipt(submission_id)` (checking daemon health with `gigalean_verifier_status`).

## 4. Pairing with OpenResearch (`orx`) & Lean 4 Tooling

Inside an OpenResearch experiment node (`orx up`):
- Use `alphaXiv` MCP (`https://api.alphaxiv.org/mcp/v1`) to read the informal arXiv paper and extract theorem statements.
- Use hosted `gigalean` MCP (`https://api.gigalean.org/mcp/v1`: `gigalean_hybrid_search`, `gigalean_search_papers`, `gigalean_search`, `gigalean_type_search`, `gigalean_type_search_batch`, `gigalean_subgoal_retrieve`, `gigalean_get_decl`, `gigalean_get_decls_batch`, `gigalean_read_decls`) to run the full 4-stage v10 + Chat 1.2 Verify-mode retrieval loop across `mathlib4`, `TauCeti`, `PaperLib`, `Physlib`, commercial ZK/ML/law repos, and MIT CBA repos.
- Use `lean-lsp-mcp` / `lake` to type-check new bridge lemmas in an isolated `orx` git worktree.
- Cross-check specialized Mathlib4 queries with **LeanSearch** (`leansearch.net`) and **Reservoir** (`reservoir.lean-lang.org`).
- For executable Lean 4 models of real code (C/Rust/Python/Julia/etc.), run [**Diffo**](https://github.com/pae-labs/Diffo) (`diffo preflight` + `diffo run --mode random --count 10000`) to catch model-vs-implementation bugs before submission.
- For deterministic Lean theorem prose (`EST`/`STE`)—including CSLib operational-semantics primitives (`LTS.Tr`, `LTS.MTr`, `IsBisimulation`, `Bisimilarity`, `TraceEq`, `DA.FinAcc.Accepts`, `CCS.Tr`, `CCS.Terminated`, `TimeM`)—use `gigalean_lean_to_english` or pair with the 34-tool [**FVLT Fourier MCP**](https://hypatiaa.github.io/FVLT/tools/fvlt-fourier/) server (`hypatiaa/FVLT`).
- **Companion VBM Headless MCP (`https://vbm.gigalean.org/mcp/v1`):** Pair with the hosted 23-tool Streamable HTTP VBM server (discovery: `https://vbm.gigalean.org/.well-known/mcp.json`, workbench: `https://vbm.gigalean.org`) for headless Lean 4 verification, VBM proof objects, and retraction graphs.
- **Wolfram Language (`MITCBA/GigaLean` + `Wolfram/LeanLink`):** Install the Wolfram paclet ([`ricfulop/gigalean-wolfram`](https://github.com/ricfulop/gigalean-wolfram)) for `GigaLeanTypeSearch`, `GigaLeanLLMTools[]`, and `VBMVerifyProofObject`.
- **Editors & SDKs (`https://gigalean.org/#code`):** Use `@gigalean/sdk` ([`ricfulop/gigalean-js`](https://github.com/ricfulop/gigalean-js)), GigaLean Code for VS Code / Cursor ([`ricfulop/gigalean-vscode`](https://github.com/ricfulop/gigalean-vscode)), Neovim ([`ricfulop/gigalean.nvim`](https://github.com/ricfulop/gigalean.nvim)), and the native Lean 4 client ([`ricfulop/gigalean-lean4`](https://github.com/ricfulop/gigalean-lean4)).

### CSLib & Pillar 2 Program Verification Workflow
When verifying algorithms, automata, protocols, concurrency, or imperative code in Lean 4:
1. **Enable CSLib foundation boosting:** Pass `prefer_cslib=true` (or `domain="computer-science-verification"`, or inline JSON `lake_manifest` contents) on `gigalean_hybrid_search`, `gigalean_type_search`, `gigalean_type_search_batch`, and `gigalean_subgoal_retrieve`—or `--lake-manifest lake-manifest.json` on the local CLI—so `leanprover/cslib` lemmas (`Cslib.Foundations.Semantics.LTS`, `Cslib.Computability.Automata.DA`, `Cslib.Languages.CCS`, `Cslib.Algorithms.Lean.TimeM`) rank alongside Mathlib/Lean core.
2. **Choose the right trust boundary:**
   - **Pure CSLib operational semantics (zero extra TCB):** Formalize state machines (`Cslib.LTS`), automata (`Cslib.Automata.DA.FinAcc`), protocols (`Cslib.CCS`), and cost-annotated algorithms (`Cslib.Algorithms.Lean.TimeM`) directly in Lean 4 so `#print axioms` depends only on `[propext, Classical.choice, Quot.sound]`.
   - **Strata-Boole IVL (`strata-org/Strata-Boole`):** When lowering imperative code with `requires` / `ensures` / loop `invariant` clauses via `#strata program Boole;`, inspect `#print axioms` explicitly for `_genSMTVCsBoole_tcbBridge` / `native_decide` trust assumptions (or use `gigalean.cslib_bridge.audit_cslib_program_verification`).
3. **Differential model-vs-code check:** Pair formal Lean/CSLib proofs with **Diffo** whenever the Lean model represents an external C/Rust/Python implementation.

## 5. Submitting New Lean 4 Proofs (Authenticated Write Access)

Submissions (`POST https://api.gigalean.org/api/v1/submissions`) require either:
- A claimed researcher login key (`glk_...`) or write API key in the `X-GigaLean-Key` header (obtainable from your researcher profile on `https://gigalean.org`), **or**
- A signed-in researcher session token in `Authorization: Bearer <token>`.

Via CLI:
```bash
export GIGALEAN_KEY="glk_..."
gigalean submit \
  --title "Spectral Gap Bound on Fuzzy Sphere" \
  --author "Your Name" \
  --domain theoretical-physics-quantum-gravity \
  --file proof.lean
```

Via MCP (`gigalean_submit_proof`, passing `X-GigaLean-Key` or `Authorization: Bearer` on the MCP HTTP connection):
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

Or sign in and submit via the web portal at `https://gigalean.org/#submit`.
