# anthropics/FlashProve

- **Upstream URL:** https://github.com/anthropics/FlashProve
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `c0b901329435f3060a9b98720529ef1d5575ae69`
- **Formal Proof Files:** `7,736` (out of `9,619` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/anthropics__FlashProve.jsonl.gz` (69.0 KB)
- **Upstream Git Size:** `216.29 MB` | **Stars:** `1,345` | **License:** `Apache-2.0`
- **Lean Toolchain:** `n/a` | **Last Pushed:** `2026-12-18T16:02:56Z`
- **Notes:** Anthropic research prototype for zero-knowledge proofs of AI inference formalized in Lean 4.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo anthropics/FlashProve
python3 scripts/gigalean.py fetch anthropics/FlashProve --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 3,904 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 3,429 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 169 |
| [`number-theory`](../by-domain/number-theory.md) | 97 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 40 |
| [`linear-representation`](../by-domain/linear-representation.md) | 32 |
| [`algebra`](../by-domain/algebra.md) | 29 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 14 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 11 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 5 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 4 |
| [`category-theory`](../by-domain/category-theory.md) | 1 |
| [`combinatorics`](../by-domain/combinatorics.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tactics-meta-infrastructure` | `lean` | 3,429 |
| `hardware-circuits-zk` | `readable` | 2,356 |
| `hardware-circuits-zk` | `lean-spec` | 1,377 |
| `hardware-circuits-zk` | `proved` | 169 |
| `computer-science-verification` | `readable` | 142 |
| `number-theory` | `readable` | 95 |
| `theoretical-physics-quantum-gravity` | `readable` | 39 |
| `computer-science-verification` | `lean-spec` | 22 |
| `linear-representation` | `readable` | 20 |
| `optimization-numerical` | `readable` | 14 |
| `algebra` | `lean-spec` | 13 |
| `linear-representation` | `lean-spec` | 10 |
| `algebra` | `readable` | 9 |
| `algebra` | `proved` | 7 |
| `tensors-ml-gpu` | `lean-spec` | 6 |
| `information-game-theory` | `lean-spec` | 5 |
| `computer-science-verification` | `proved` | 5 |
| `tensors-ml-gpu` | `readable` | 5 |
| `logic-foundations` | `readable` | 4 |
| `linear-representation` | `proved` | 2 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`lean-spec/Proofs/Blind/RingBelow.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/Blind/RingBelow.lean)
- `algebra`: [`lean-spec/Proofs/Blind/Rings.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/Blind/Rings.lean)
- `algebra`: [`lean-spec/Proofs/Extra/LiftRing.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/Extra/LiftRing.lean)
- `category-theory`: [`proved/FV/Lower/Monad.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/proved/FV/Lower/Monad.lean)
- `combinatorics`: [`readable/Chain/Tiling.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/readable/Chain/Tiling.lean)
- `computer-science-verification`: [`lean-spec/Proofs/Bridge/Compiler.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/Bridge/Compiler.lean)
- `computer-science-verification`: [`lean-spec/Proofs/Closed/Protocol.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/Closed/Protocol.lean)
- `computer-science-verification`: [`lean-spec/Proofs/Compiler/Agree.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/Compiler/Agree.lean)
- `hardware-circuits-zk`: [`client/Rule.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/client/Rule.lean)
- `hardware-circuits-zk`: [`lean-spec/DescriptionCheck.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/DescriptionCheck.lean)
- `hardware-circuits-zk`: [`lean-spec/ExtraCheck.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/ExtraCheck.lean)
- `information-game-theory`: [`lean-spec/Proofs/Bridge/LateGame.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/Bridge/LateGame.lean)
- `information-game-theory`: [`lean-spec/Proofs/Earlier/Page/GameErrors.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/Earlier/Page/GameErrors.lean)
- `information-game-theory`: [`lean-spec/Proofs/MasterPicked/Game.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/MasterPicked/Game.lean)
- `linear-representation`: [`lean-spec/Proofs/Checks/MatricesEq.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/Checks/MatricesEq.lean)
- `linear-representation`: [`lean-spec/Proofs/Family/MatrixEntries.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/Family/MatrixEntries.lean)
- `linear-representation`: [`lean-spec/Proofs/MasterRuns/Matrices.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/lean-spec/Proofs/MasterRuns/Matrices.lean)
- `logic-foundations`: [`readable/Direct/HonestLogic.lean`](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/readable/Direct/HonestLogic.lean)
