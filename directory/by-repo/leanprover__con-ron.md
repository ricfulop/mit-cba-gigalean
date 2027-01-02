# leanprover/con-ron

- **Upstream URL:** https://github.com/leanprover/con-ron
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`master`):** `c404593b307e60bb22ee7e72d0d4e34fb3d491c8`
- **Formal Proof Files:** `557` (out of `787` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/leanprover__con-ron.jsonl.gz` (6.2 KB)
- **Upstream Git Size:** `51.32 MB` | **Stars:** `61` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.37.0` | **Last Pushed:** `2027-01-02T09:24:53Z`
- **Notes:** Official Lean FRO Rust port of the con-leche verified external Lean 4 kernel checker.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo leanprover/con-ron
python3 scripts/gigalean.py fetch leanprover/con-ron --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 498 |
| [`number-theory`](../by-domain/number-theory.md) | 41 |
| [`algebra`](../by-domain/algebra.md) | 7 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 4 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 4 |
| [`category-theory`](../by-domain/category-theory.md) | 2 |
| [`analysis`](../by-domain/analysis.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tactics-meta-infrastructure` | `proof` | 476 |
| `number-theory` | `proof` | 40 |
| `tactics-meta-infrastructure` | `scripts` | 22 |
| `algebra` | `proof` | 7 |
| `geometry-topology` | `proof` | 4 |
| `computer-science-verification` | `proof` | 4 |
| `number-theory` | `crates` | 1 |
| `category-theory` | `proof` | 1 |
| `analysis` | `proof` | 1 |
| `category-theory` | `scripts` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`proof/ConRon/Arena/Frontend/Olean/Group.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Arena/Frontend/Olean/Group.lean)
- `algebra`: [`proof/ConRon/Arena/Frontend/Olean/Module.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Arena/Frontend/Olean/Module.lean)
- `algebra`: [`proof/ConRon/Arena/Inductives/FieldTele.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Arena/Inductives/FieldTele.lean)
- `analysis`: [`proof/ConRon/Bridge/ExprOps/InstLP.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Bridge/ExprOps/InstLP.lean)
- `category-theory`: [`proof/ConRon/Arena/Monad.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Arena/Monad.lean)
- `category-theory`: [`scripts/testdata/arena-census/proof/ConRon/Arena/Monad.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/scripts/testdata/arena-census/proof/ConRon/Arena/Monad.lean)
- `computer-science-verification`: [`proof/ConRon/Refine/HashMap.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Refine/HashMap.lean)
- `computer-science-verification`: [`proof/ConRon/Refine/HashMap2.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Refine/HashMap2.lean)
- `computer-science-verification`: [`proof/ConRon/Refine/HashMap2WF.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Refine/HashMap2WF.lean)
- `geometry-topology`: [`proof/ConRon/Bridge/Core/Knot.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Bridge/Core/Knot.lean)
- `geometry-topology`: [`proof/ConRon/Refine2/Checker/KnotHyp.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Refine2/Checker/KnotHyp.lean)
- `geometry-topology`: [`proof/ConRon/Refine2/Core/KnotRel.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Refine2/Core/KnotRel.lean)
- `number-theory`: [`crates/con-ron/tests/fixtures/deep_congruence.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/crates/con-ron/tests/fixtures/deep_congruence.lean)
- `number-theory`: [`proof/ConRon/Arena/Modular/CompareModule.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Arena/Modular/CompareModule.lean)
- `number-theory`: [`proof/ConRon/Arena/Modular/Graph.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Arena/Modular/Graph.lean)
- `tactics-meta-infrastructure`: [`proof/ConRon.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon.lean)
- `tactics-meta-infrastructure`: [`proof/ConRon/Arena.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Arena.lean)
- `tactics-meta-infrastructure`: [`proof/ConRon/Arena/AxiomRule.lean`](https://github.com/leanprover/con-ron/blob/c404593b307e60bb22ee7e72d0d4e34fb3d491c8/proof/ConRon/Arena/AxiomRule.lean)
