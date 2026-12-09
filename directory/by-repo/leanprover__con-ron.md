# leanprover/con-ron

- **Upstream URL:** https://github.com/leanprover/con-ron
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`master`):** `27711c4d1d27fbde2db91f499705f6bb8f504dde`
- **Formal Proof Files:** `513` (out of `741` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/leanprover__con-ron.jsonl.gz` (5.6 KB)
- **Upstream Git Size:** `54.20 MB` | **Stars:** `53` | **License:** `Apache-2.0`
- **Lean Toolchain:** `n/a` | **Last Pushed:** `2026-12-09T10:37:05Z`
- **Notes:** Official Lean FRO Rust port of the con-leche verified external Lean 4 kernel checker.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo leanprover/con-ron
python3 scripts/gigalean.py fetch leanprover/con-ron --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 455 |
| [`number-theory`](../by-domain/number-theory.md) | 40 |
| [`algebra`](../by-domain/algebra.md) | 7 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 4 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 4 |
| [`category-theory`](../by-domain/category-theory.md) | 2 |
| [`analysis`](../by-domain/analysis.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `formalized-papers-general` | `proof` | 433 |
| `number-theory` | `proof` | 40 |
| `formalized-papers-general` | `scripts` | 22 |
| `algebra` | `proof` | 7 |
| `geometry-topology` | `proof` | 4 |
| `computer-science-verification` | `proof` | 4 |
| `category-theory` | `proof` | 1 |
| `analysis` | `proof` | 1 |
| `category-theory` | `scripts` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`proof/ConRon/Arena/Frontend/Olean/Group.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Arena/Frontend/Olean/Group.lean)
- `algebra`: [`proof/ConRon/Arena/Frontend/Olean/Module.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Arena/Frontend/Olean/Module.lean)
- `algebra`: [`proof/ConRon/Arena/Inductives/FieldTele.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Arena/Inductives/FieldTele.lean)
- `analysis`: [`proof/ConRon/Bridge/ExprOps/InstLP.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Bridge/ExprOps/InstLP.lean)
- `category-theory`: [`proof/ConRon/Arena/Monad.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Arena/Monad.lean)
- `category-theory`: [`scripts/testdata/arena-census/proof/ConRon/Arena/Monad.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/scripts/testdata/arena-census/proof/ConRon/Arena/Monad.lean)
- `computer-science-verification`: [`proof/ConRon/Refine/HashMap.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Refine/HashMap.lean)
- `computer-science-verification`: [`proof/ConRon/Refine/HashMap2.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Refine/HashMap2.lean)
- `computer-science-verification`: [`proof/ConRon/Refine/HashMap2WF.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Refine/HashMap2WF.lean)
- `formalized-papers-general`: [`proof/ConRon.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon.lean)
- `formalized-papers-general`: [`proof/ConRon/Arena.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Arena.lean)
- `formalized-papers-general`: [`proof/ConRon/Arena/Basis.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Arena/Basis.lean)
- `geometry-topology`: [`proof/ConRon/Bridge/Core/Knot.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Bridge/Core/Knot.lean)
- `geometry-topology`: [`proof/ConRon/Refine2/Checker/KnotHyp.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Refine2/Checker/KnotHyp.lean)
- `geometry-topology`: [`proof/ConRon/Refine2/Core/KnotRel.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Refine2/Core/KnotRel.lean)
- `number-theory`: [`proof/ConRon/Arena/Modular/CompareModule.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Arena/Modular/CompareModule.lean)
- `number-theory`: [`proof/ConRon/Arena/Modular/Graph.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Arena/Modular/Graph.lean)
- `number-theory`: [`proof/ConRon/Arena/Modular/Reach.lean`](https://github.com/leanprover/con-ron/blob/27711c4d1d27fbde2db91f499705f6bb8f504dde/proof/ConRon/Arena/Modular/Reach.lean)
