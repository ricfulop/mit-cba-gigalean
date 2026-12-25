# leanprover/con-leche

- **Upstream URL:** https://github.com/leanprover/con-leche
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`master`):** `542178dca2a26d2e2c69d4fde1a1a822f7495ae8`
- **Formal Proof Files:** `1,387` (out of `2,855` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/leanprover__con-leche.jsonl.gz` (14.4 KB)
- **Upstream Git Size:** `100.27 MB` | **Stars:** `236` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.37.0` | **Last Pushed:** `2026-12-25T19:02:53Z`
- **Notes:** Official Lean FRO external Lean kernel checker with a formal proof of consistency.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo leanprover/con-leche
python3 scripts/gigalean.py fetch leanprover/con-leche --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 1,193 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 64 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 27 |
| [`number-theory`](../by-domain/number-theory.md) | 26 |
| [`algebra`](../by-domain/algebra.md) | 25 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 25 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 19 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 6 |
| [`combinatorics`](../by-domain/combinatorics.md) | 2 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tactics-meta-infrastructure` | `tests` | 575 |
| `tactics-meta-infrastructure` | `ConLeche` | 542 |
| `tactics-meta-infrastructure` | `whitepaper` | 60 |
| `tensors-ml-gpu` | `ConLeche` | 56 |
| `information-game-theory` | `tests` | 25 |
| `computer-science-verification` | `ConLeche` | 23 |
| `number-theory` | `ConLeche` | 20 |
| `logic-foundations` | `ConLeche` | 19 |
| `algebra` | `ConLeche` | 14 |
| `algebra` | `tests` | 11 |
| `geometry-topology` | `ConLeche` | 6 |
| `tensors-ml-gpu` | `pinners` | 6 |
| `tactics-meta-infrastructure` | `pinners` | 6 |
| `number-theory` | `whitepaper` | 5 |
| `tactics-meta-infrastructure` | `Root` | 4 |
| `tactics-meta-infrastructure` | `scripts` | 4 |
| `computer-science-verification` | `tests` | 4 |
| `combinatorics` | `ConLeche` | 2 |
| `tactics-meta-infrastructure` | `bridge` | 2 |
| `tensors-ml-gpu` | `tests` | 2 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`ConLeche/Driver/CompareModule.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Driver/CompareModule.lean)
- `algebra`: [`ConLeche/Frontend/Olean/Group.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Frontend/Olean/Group.lean)
- `algebra`: [`ConLeche/Frontend/Olean/Module.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Frontend/Olean/Module.lean)
- `combinatorics`: [`ConLeche/Driver/Graph.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Driver/Graph.lean)
- `combinatorics`: [`ConLeche/Verify/Driver/Graph.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Verify/Driver/Graph.lean)
- `computer-science-verification`: [`ConLeche/Semantics/BasisRules.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Semantics/BasisRules.lean)
- `computer-science-verification`: [`ConLeche/Semantics/BasisTypes.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Semantics/BasisTypes.lean)
- `computer-science-verification`: [`ConLeche/Semantics/BasisTypesEq.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Semantics/BasisTypesEq.lean)
- `geometry-topology`: [`ConLeche/Verify/Cached/KnotC.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Verify/Cached/KnotC.lean)
- `geometry-topology`: [`ConLeche/Verify/Cached/KnotCongr.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Verify/Cached/KnotCongr.lean)
- `geometry-topology`: [`ConLeche/Verify/Knot.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Verify/Knot.lean)
- `information-game-theory`: [`tests/e2e/src/corner_mutual_redex_other.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/tests/e2e/src/corner_mutual_redex_other.lean)
- `information-game-theory`: [`tests/e2e/src/corner_mutual_redex_other_refl.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/tests/e2e/src/corner_mutual_redex_other_refl.lean)
- `information-game-theory`: [`tests/e2e/src/corner_mutual_redex_other_vanish.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/tests/e2e/src/corner_mutual_redex_other_vanish.lean)
- `logic-foundations`: [`ConLeche/SetTheory/Basic.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/SetTheory/Basic.lean)
- `logic-foundations`: [`ConLeche/SetTheory/Core.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/SetTheory/Core.lean)
- `logic-foundations`: [`ConLeche/SetTheory/Derive/Choice.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/SetTheory/Derive/Choice.lean)
- `number-theory`: [`ConLeche/Driver/Modular.lean`](https://github.com/leanprover/con-leche/blob/542178dca2a26d2e2c69d4fde1a1a822f7495ae8/ConLeche/Driver/Modular.lean)
