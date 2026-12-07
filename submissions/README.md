# GigaLean Repository & Proof Submissions

External researchers, repository maintainers, and autonomous agents can submit new Lean 4 repositories or proof snippets in three ways:

1. **GitHub Issue Form (Easiest):** Open a `Submit Formal Repository` issue using `.github/ISSUE_TEMPLATE/submit-repo.yml` with the `repo-submission` label. CI checks git reachability with `git ls-remote`, generates `submissions/pending/sub-<id>.json` and `.formalization.yaml`, and opens a review PR.
2. **Pull Request:** Add a validated repository JSON file under `submissions/accepted/` (or `submissions/pending/` for review). `scripts/sync.py` automatically loads every `kind == "repository"` file in `submissions/accepted/` during each 6-hourly sync.
3. **MCP / REST API:** Call `gigalean_submit_proof` over `/mcp/v1` or `POST /api/v1/submissions` with `kind: "repository"` or `kind: "proof_snippet"`.

## Repository Submission JSON Schema
```json
{
  "kind": "repository",
  "title": "TensorLean GPU Kernels",
  "author": "TensorLean Contributors",
  "affiliation": "Research Lab",
  "domain": "tensors-ml-gpu",
  "proof_assistant": "lean4",
  "repo_url": "https://github.com/TensorLean/TensorLean",
  "tier": "community-discovered",
  "license": "Apache-2.0"
}
```
