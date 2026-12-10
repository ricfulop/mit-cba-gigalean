# leanprover/lean4

- **Upstream URL:** https://github.com/leanprover/lean4
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`master`):** `97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5`
- **Formal Proof Files:** `8,582` (out of `15,882` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/leanprover__lean4.jsonl.gz` (91.6 KB)
- **Upstream Git Size:** `7.71 GB` | **Stars:** `10,811` | **License:** `Apache-2.0`
- **Lean Toolchain:** `build/release/stage1` | **Last Pushed:** `2026-12-10T02:11:11Z`
- **Notes:** Official Lean 4 programming language, standard library (Init/Std), kernel, and theorem prover.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo leanprover/lean4
python3 scripts/gigalean.py fetch leanprover/lean4 --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 7,980 |
| [`algebra`](../by-domain/algebra.md) | 235 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 112 |
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 96 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 39 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 28 |
| [`number-theory`](../by-domain/number-theory.md) | 20 |
| [`category-theory`](../by-domain/category-theory.md) | 19 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 18 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 16 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 5 |
| [`combinatorics`](../by-domain/combinatorics.md) | 4 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 4 |
| [`linear-representation`](../by-domain/linear-representation.md) | 3 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 2 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tactics-meta-infrastructure` | `tests` | 5,124 |
| `tactics-meta-infrastructure` | `Lean` | 1,491 |
| `tactics-meta-infrastructure` | `Init` | 683 |
| `tactics-meta-infrastructure` | `Std` | 454 |
| `algebra` | `tests` | 232 |
| `tactics-meta-infrastructure` | `lake` | 172 |
| `computer-science-verification` | `tests` | 65 |
| `formalized-papers-general` | `doc` | 60 |
| `computer-science-verification` | `Std` | 45 |
| `information-game-theory` | `tests` | 38 |
| `tactics-meta-infrastructure` | `doc` | 36 |
| `formalized-papers-general` | `tests` | 36 |
| `tensors-ml-gpu` | `tests` | 28 |
| `number-theory` | `tests` | 20 |
| `theoretical-physics-quantum-gravity` | `tests` | 18 |
| `probability-statistics` | `tests` | 15 |
| `category-theory` | `Std` | 9 |
| `tactics-meta-infrastructure` | `script` | 8 |
| `category-theory` | `tests` | 8 |
| `tactics-meta-infrastructure` | `LeanExport` | 5 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`src/lake/Lake/Build/Module.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/src/lake/Lake/Build/Module.lean)
- `algebra`: [`src/lake/Lake/Build/ModuleArtifacts.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/src/lake/Lake/Build/ModuleArtifacts.lean)
- `algebra`: [`src/lake/Lake/Config/Module.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/src/lake/Lake/Config/Module.lean)
- `algebraic-geometry`: [`tests/elab/ppMotives.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/tests/elab/ppMotives.lean)
- `category-theory`: [`src/Std/Do/WP/Monad.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/src/Std/Do/WP/Monad.lean)
- `category-theory`: [`src/Std/WP/Monad.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/src/Std/WP/Monad.lean)
- `category-theory`: [`src/Std/WP/Monad/Basic.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/src/Std/WP/Monad/Basic.lean)
- `combinatorics`: [`tests/elab/grindLatticeNorm.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/tests/elab/grindLatticeNorm.lean)
- `combinatorics`: [`tests/elab/vcgenDepAssertionLattice.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/tests/elab/vcgenDepAssertionLattice.lean)
- `combinatorics`: [`tests/pkg/find_matching_decl/FindMatchingDecl.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/tests/pkg/find_matching_decl/FindMatchingDecl.lean)
- `computer-science-verification`: [`src/Std/Http/Data/URI/Parser.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/src/Std/Http/Data/URI/Parser.lean)
- `computer-science-verification`: [`src/Std/Http/Protocol/H1.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/src/Std/Http/Protocol/H1.lean)
- `computer-science-verification`: [`src/Std/Http/Protocol/H1/Config.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/src/Std/Http/Protocol/H1/Config.lean)
- `formalized-papers-general`: [`doc/examples/Certora2022/ex1.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/doc/examples/Certora2022/ex1.lean)
- `formalized-papers-general`: [`doc/examples/Certora2022/ex10.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/doc/examples/Certora2022/ex10.lean)
- `formalized-papers-general`: [`doc/examples/Certora2022/ex11.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/doc/examples/Certora2022/ex11.lean)
- `hardware-circuits-zk`: [`tests/elab/irDeclLookup.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/tests/elab/irDeclLookup.lean)
- `hardware-circuits-zk`: [`tests/elab/timeZoneLookup.lean`](https://github.com/leanprover/lean4/blob/97fe6dd85ffeed2451c4a5cd759c0520f4b5cfe5/tests/elab/timeZoneLookup.lean)
