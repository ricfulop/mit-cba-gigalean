# MilesCranmer/julia-in-lean

- **Upstream URL:** https://github.com/MilesCranmer/julia-in-lean
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `de862b56ffbf2dd2ea210b82b3c235b0550624ec`
- **Formal Proof Files:** `1,821` (out of `3,603` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/MilesCranmer__julia-in-lean.jsonl.gz` (21.0 KB)
- **Upstream Git Size:** `25.14 MB` | **Stars:** `43` | **License:** `Apache-2.0`
- **Lean Toolchain:** `n/a` | **Last Pushed:** `2026-11-08T01:33:48Z`
- **Notes:** Executable Lean 4 formalization of Julia semantics & numerical routines (1,821 .lean files; audited in Diffo benchmark).

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo MilesCranmer/julia-in-lean
python3 scripts/gigalean.py fetch MilesCranmer/julia-in-lean --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 1,760 |
| [`combinatorics`](../by-domain/combinatorics.md) | 15 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 14 |
| [`algebra`](../by-domain/algebra.md) | 9 |
| [`number-theory`](../by-domain/number-theory.md) | 6 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 5 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 4 |
| [`analysis`](../by-domain/analysis.md) | 2 |
| [`linear-representation`](../by-domain/linear-representation.md) | 2 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 2 |
| [`category-theory`](../by-domain/category-theory.md) | 1 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `computer-science-verification` | `julia-base` | 1,583 |
| `computer-science-verification` | `dynamicexpressions` | 177 |
| `probability-statistics` | `julia-base` | 14 |
| `combinatorics` | `julia-base` | 12 |
| `algebra` | `julia-base` | 8 |
| `number-theory` | `julia-base` | 6 |
| `information-game-theory` | `julia-base` | 4 |
| `hardware-circuits-zk` | `julia-base` | 4 |
| `combinatorics` | `dynamicexpressions` | 3 |
| `logic-foundations` | `julia-base` | 2 |
| `algebra` | `dynamicexpressions` | 1 |
| `analysis` | `dynamicexpressions` | 1 |
| `information-game-theory` | `dynamicexpressions` | 1 |
| `linear-representation` | `dynamicexpressions` | 1 |
| `linear-representation` | `julia-base` | 1 |
| `analysis` | `julia-base` | 1 |
| `category-theory` | `julia-base` | 1 |
| `tensors-ml-gpu` | `julia-base` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`dynamicexpressions/DynExpr/Expressions/Algebra.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/dynamicexpressions/DynExpr/Expressions/Algebra.lean)
- `algebra`: [`julia-base/JuliaLean/Proofs/base/abstractset/ProofSetAlgebra.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/julia-base/JuliaLean/Proofs/base/abstractset/ProofSetAlgebra.lean)
- `algebra`: [`julia-base/JuliaLean/Proofs/base/module/access_bounds.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/julia-base/JuliaLean/Proofs/base/module/access_bounds.lean)
- `analysis`: [`dynamicexpressions/DynExpr/Model/OperatorEnum.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/dynamicexpressions/DynExpr/Model/OperatorEnum.lean)
- `analysis`: [`julia-base/JuliaLean/Proofs/base/show/operatorFacts.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/julia-base/JuliaLean/Proofs/base/show/operatorFacts.lean)
- `category-theory`: [`julia-base/JuliaLean/Proofs/base/traits/type_categories.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/julia-base/JuliaLean/Proofs/base/traits/type_categories.lean)
- `combinatorics`: [`dynamicexpressions/DynExpr/NodeBase/GraphEq.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/dynamicexpressions/DynExpr/NodeBase/GraphEq.lean)
- `combinatorics`: [`dynamicexpressions/DynExpr/NodeUtils/GraphIndex.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/dynamicexpressions/DynExpr/NodeUtils/GraphIndex.lean)
- `combinatorics`: [`dynamicexpressions/DynExpr/StringsParse/Roundtrip/Graph.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/dynamicexpressions/DynExpr/StringsParse/Roundtrip/Graph.lean)
- `computer-science-verification`: [`dynamicexpressions/Audit.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/dynamicexpressions/Audit.lean)
- `computer-science-verification`: [`dynamicexpressions/DynExpr.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/dynamicexpressions/DynExpr.lean)
- `computer-science-verification`: [`dynamicexpressions/DynExpr/Deriv.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/dynamicexpressions/DynExpr/Deriv.lean)
- `hardware-circuits-zk`: [`julia-base/JuliaLean/Proofs/base/dict/LookupQ.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/julia-base/JuliaLean/Proofs/base/dict/LookupQ.lean)
- `hardware-circuits-zk`: [`julia-base/JuliaLean/Proofs/base/dict/ProofLookup.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/julia-base/JuliaLean/Proofs/base/dict/ProofLookup.lean)
- `hardware-circuits-zk`: [`julia-base/JuliaLean/Proofs/base/ryu/utils/LookupBounds.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/julia-base/JuliaLean/Proofs/base/ryu/utils/LookupBounds.lean)
- `information-game-theory`: [`dynamicexpressions/DynExpr/NodeUtils/IndexCapacity.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/dynamicexpressions/DynExpr/NodeUtils/IndexCapacity.lean)
- `information-game-theory`: [`julia-base/JuliaLean/CRuntime/ParallelMark/ActualCapacity/Source.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/julia-base/JuliaLean/CRuntime/ParallelMark/ActualCapacity/Source.lean)
- `information-game-theory`: [`julia-base/JuliaLean/Proofs/base/channels/channel_entries.lean`](https://github.com/MilesCranmer/julia-in-lean/blob/de862b56ffbf2dd2ea210b82b3c235b0550624ec/julia-base/JuliaLean/Proofs/base/channels/channel_entries.lean)
