# leanprover/con-leche

- **Upstream URL:** https://github.com/leanprover/con-leche
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`master`):** `0cc8c865ade2fa816108de13383d024f3fffac2d`
- **Formal Proof Files:** `1,378` (out of `2,764` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/leanprover__con-leche.jsonl.gz` (14.3 KB)
- **Upstream Git Size:** `98.20 MB` | **Stars:** `218` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.36.0` | **Last Pushed:** `2026-12-09T10:37:02Z`
- **Notes:** Official Lean FRO external Lean kernel checker with a formal proof of consistency.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo leanprover/con-leche
python3 scripts/gigalean.py fetch leanprover/con-leche --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 1,190 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 59 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 31 |
| [`number-theory`](../by-domain/number-theory.md) | 27 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 25 |
| [`algebra`](../by-domain/algebra.md) | 19 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 19 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 5 |
| [`combinatorics`](../by-domain/combinatorics.md) | 3 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tactics-meta-infrastructure` | `ConLeche` | 564 |
| `tactics-meta-infrastructure` | `tests` | 551 |
| `tactics-meta-infrastructure` | `whitepaper` | 60 |
| `tensors-ml-gpu` | `ConLeche` | 54 |
| `computer-science-verification` | `ConLeche` | 27 |
| `information-game-theory` | `tests` | 25 |
| `number-theory` | `ConLeche` | 21 |
| `logic-foundations` | `ConLeche` | 19 |
| `algebra` | `tests` | 11 |
| `algebra` | `ConLeche` | 8 |
| `tactics-meta-infrastructure` | `Root` | 5 |
| `geometry-topology` | `ConLeche` | 5 |
| `number-theory` | `whitepaper` | 5 |
| `tactics-meta-infrastructure` | `pinners` | 4 |
| `tactics-meta-infrastructure` | `scripts` | 4 |
| `computer-science-verification` | `tests` | 4 |
| `combinatorics` | `ConLeche` | 3 |
| `tensors-ml-gpu` | `pinners` | 3 |
| `tactics-meta-infrastructure` | `bridge` | 2 |
| `tensors-ml-gpu` | `tests` | 2 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`ConLeche/Driver/CompareModule.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Driver/CompareModule.lean)
- `algebra`: [`ConLeche/Frontend/Olean/Group.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Frontend/Olean/Group.lean)
- `algebra`: [`ConLeche/Frontend/Olean/Module.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Frontend/Olean/Module.lean)
- `combinatorics`: [`ConLeche/Driver/Graph.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Driver/Graph.lean)
- `combinatorics`: [`ConLeche/SetModel/GraphRec.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/SetModel/GraphRec.lean)
- `combinatorics`: [`ConLeche/Verify/Driver/Graph.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Verify/Driver/Graph.lean)
- `computer-science-verification`: [`ConLeche/Semantics/BasisRules.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Semantics/BasisRules.lean)
- `computer-science-verification`: [`ConLeche/Semantics/BasisTypes.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Semantics/BasisTypes.lean)
- `computer-science-verification`: [`ConLeche/Semantics/BasisTypesEq.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Semantics/BasisTypesEq.lean)
- `geometry-topology`: [`ConLeche/Verify/Cached/KnotC.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Verify/Cached/KnotC.lean)
- `geometry-topology`: [`ConLeche/Verify/Cached/KnotCongr.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Verify/Cached/KnotCongr.lean)
- `geometry-topology`: [`ConLeche/Verify/Knot.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/Verify/Knot.lean)
- `information-game-theory`: [`tests/e2e/src/corner_mutual_redex_other.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/tests/e2e/src/corner_mutual_redex_other.lean)
- `information-game-theory`: [`tests/e2e/src/corner_mutual_redex_other_refl.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/tests/e2e/src/corner_mutual_redex_other_refl.lean)
- `information-game-theory`: [`tests/e2e/src/corner_mutual_redex_other_vanish.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/tests/e2e/src/corner_mutual_redex_other_vanish.lean)
- `logic-foundations`: [`ConLeche/SetTheory/Basic.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/SetTheory/Basic.lean)
- `logic-foundations`: [`ConLeche/SetTheory/Core.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/SetTheory/Core.lean)
- `logic-foundations`: [`ConLeche/SetTheory/Derive/Choice.lean`](https://github.com/leanprover/con-leche/blob/0cc8c865ade2fa816108de13383d024f3fffac2d/ConLeche/SetTheory/Derive/Choice.lean)
