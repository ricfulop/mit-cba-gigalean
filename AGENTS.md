# AGENTS.md — MIT CBA GigaLean Repository

## Purpose
GigaLean gives autonomous agents, provers, and Recursive Language Models (RLMs) real-time, untruncated discovery across the global Lean 4 and cross-assistant proof ecosystem without multi-GB blind clones.

- Current indexed scale (`2027-01-02T08:48:18Z`): **14,266,344** `.lean` files (**14,277,529** total formal files across **8526** repos).

## Standard Agent Workflow (Index-First, RLM-Second)
1. **Check totals / pinned SHAs:** Read `api/summary.json` or run `python3 scripts/gigalean.py stats --json`.
2. **Narrow candidates via FTS5 or domain shards (`<10ms`):**
   ```bash
   python3 scripts/gigalean.py search "graviton" --domain theoretical-physics-quantum-gravity --json
   python3 scripts/gigalean.py papers "2601" --json
   ```
3. **Inspect declaration signatures only (save 5–20x context tokens):**
   ```bash
   python3 scripts/gigalean.py decls ricfulop/fuzzy-null-cone-gravity paper1/lean4/lean4_path2_uv_completion.lean --json
   python3 scripts/gigalean.py imports google-deepmind/formal-papers PaperLib/Analysis/Basic.lean --json
   ```
4. **Use inside Python RLM harnesses:**
   ```python
   from gigalean.rlm_env import GigaLeanRLMEnv
   env = GigaLeanRLMEnv('.', mirror_root=None)  # or local Forgejo mirror path
   hits = env.search('Noetherian', domain='algebraic-geometry', limit=10)
   decls = env.read_decls(hits[0]['repo'], hits[0]['path'])
   ```
5. **Pin every citation/dependency to exact `head_sha`:** Never cite `main` mutably when persisting VBM knowledge; register dependencies in `VBMVerifiedStore` (`gigalean/vbm_bridge.py`) so `audit_upstream_changes()` detects upstream moves cleanly.
