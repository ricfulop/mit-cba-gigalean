# leanprover/con-leche

- **Upstream URL:** https://github.com/leanprover/con-leche
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`master`):** `441d63e48b1f2cca06757332e5c9b988435ba1bc`
- **Formal Proof Files:** `1,298` (out of `2,718` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/leanprover__con-leche.jsonl.gz` (13.6 KB)
- **Upstream Git Size:** `92.13 MB` | **Stars:** `235` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.37.0` | **Last Pushed:** `2026-12-24T07:56:54Z`
- **Notes:** Official Lean FRO external Lean kernel checker with a formal proof of consistency.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo leanprover/con-leche
python3 scripts/gigalean.py fetch leanprover/con-leche --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 1,109 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 59 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 27 |
| [`number-theory`](../by-domain/number-theory.md) | 27 |
| [`algebra`](../by-domain/algebra.md) | 25 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 25 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 19 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 5 |
| [`combinatorics`](../by-domain/combinatorics.md) | 2 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tactics-meta-infrastructure` | `tests` | 556 |
| `tactics-meta-infrastructure` | `ConLeche` | 477 |
| `tactics-meta-infrastructure` | `whitepaper` | 60 |
| `tensors-ml-gpu` | `ConLeche` | 51 |
| `information-game-theory` | `tests` | 25 |
| `computer-science-verification` | `ConLeche` | 23 |
| `number-theory` | `ConLeche` | 21 |
| `logic-foundations` | `ConLeche` | 19 |
| `algebra` | `ConLeche` | 14 |
| `algebra` | `tests` | 11 |
| `tensors-ml-gpu` | `pinners` | 6 |
| `tactics-meta-infrastructure` | `pinners` | 6 |
| `geometry-topology` | `ConLeche` | 5 |
| `number-theory` | `whitepaper` | 5 |
| `tactics-meta-infrastructure` | `Root` | 4 |
| `tactics-meta-infrastructure` | `scripts` | 4 |
| `computer-science-verification` | `tests` | 4 |
| `combinatorics` | `ConLeche` | 2 |
| `tactics-meta-infrastructure` | `bridge` | 2 |
| `tensors-ml-gpu` | `tests` | 2 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`ConLeche/Driver/CompareModule.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Driver/CompareModule.lean)
- `algebra`: [`ConLeche/Frontend/Olean/Group.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Frontend/Olean/Group.lean)
- `algebra`: [`ConLeche/Frontend/Olean/Module.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Frontend/Olean/Module.lean)
- `combinatorics`: [`ConLeche/Driver/Graph.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Driver/Graph.lean)
- `combinatorics`: [`ConLeche/Verify/Driver/Graph.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Verify/Driver/Graph.lean)
- `computer-science-verification`: [`ConLeche/Semantics/BasisRules.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Semantics/BasisRules.lean)
- `computer-science-verification`: [`ConLeche/Semantics/BasisTypes.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Semantics/BasisTypes.lean)
- `computer-science-verification`: [`ConLeche/Semantics/BasisTypesEq.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Semantics/BasisTypesEq.lean)
- `geometry-topology`: [`ConLeche/Verify/Cached/KnotC.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Verify/Cached/KnotC.lean)
- `geometry-topology`: [`ConLeche/Verify/Cached/KnotCongr.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Verify/Cached/KnotCongr.lean)
- `geometry-topology`: [`ConLeche/Verify/Knot.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Verify/Knot.lean)
- `information-game-theory`: [`tests/e2e/src/corner_mutual_redex_other.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/tests/e2e/src/corner_mutual_redex_other.lean)
- `information-game-theory`: [`tests/e2e/src/corner_mutual_redex_other_refl.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/tests/e2e/src/corner_mutual_redex_other_refl.lean)
- `information-game-theory`: [`tests/e2e/src/corner_mutual_redex_other_vanish.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/tests/e2e/src/corner_mutual_redex_other_vanish.lean)
- `logic-foundations`: [`ConLeche/SetTheory/Basic.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/SetTheory/Basic.lean)
- `logic-foundations`: [`ConLeche/SetTheory/Core.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/SetTheory/Core.lean)
- `logic-foundations`: [`ConLeche/SetTheory/Derive/Choice.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/SetTheory/Derive/Choice.lean)
- `number-theory`: [`ConLeche/Driver/Modular.lean`](https://github.com/leanprover/con-leche/blob/441d63e48b1f2cca06757332e5c9b988435ba1bc/ConLeche/Driver/Modular.lean)
