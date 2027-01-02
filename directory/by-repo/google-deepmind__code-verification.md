# google-deepmind/code-verification

- **Upstream URL:** https://github.com/google-deepmind/code-verification
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `f7d4b32a9cb7426ea5c939809674062520db28e9`
- **Formal Proof Files:** `9,463` (out of `10,638` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/google-deepmind__code-verification.jsonl.gz` (104.5 KB)
- **Upstream Git Size:** `283.81 MB` | **Stars:** `394` | **License:** `NOASSERTION`
- **Lean Toolchain:** `leanprover/lean4:v4.37.0` | **Last Pushed:** `2026-12-30T22:22:09Z`
- **Notes:** Google DeepMind machine-code level formal verification of Signal security properties in Lean 4.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo google-deepmind/code-verification
python3 scripts/gigalean.py fetch google-deepmind/code-verification --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 9,105 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 144 |
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 36 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 36 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 29 |
| [`algebra`](../by-domain/algebra.md) | 26 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 25 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 16 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 14 |
| [`number-theory`](../by-domain/number-theory.md) | 11 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 9 |
| [`category-theory`](../by-domain/category-theory.md) | 3 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 3 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 3 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 2 |
| [`combinatorics`](../by-domain/combinatorics.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `computer-science-verification` | `asm-verify` | 2,947 |
| `computer-science-verification` | `Computational` | 2,679 |
| `computer-science-verification` | `LibsignalBinary` | 1,451 |
| `computer-science-verification` | `BugInjection` | 1,395 |
| `computer-science-verification` | `Symbolic` | 535 |
| `information-game-theory` | `Computational` | 141 |
| `computer-science-verification` | `third_party` | 57 |
| `formalized-papers-general` | `third_party` | 36 |
| `probability-statistics` | `asm-verify` | 33 |
| `hardware-circuits-zk` | `asm-verify` | 27 |
| `logic-foundations` | `asm-verify` | 25 |
| `computer-science-verification` | `DyLeanLemmas` | 21 |
| `tactics-meta-infrastructure` | `Computational` | 14 |
| `algebra` | `asm-verify` | 14 |
| `tensors-ml-gpu` | `asm-verify` | 12 |
| `computer-science-verification` | `comparator` | 11 |
| `number-theory` | `asm-verify` | 9 |
| `geometry-topology` | `LibsignalBinary` | 8 |
| `computer-science-verification` | `Root` | 5 |
| `algebra` | `LibsignalBinary` | 5 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Computational/Proofs/Kyber1024Delta/KpkeIdealBound.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/Computational/Proofs/Kyber1024Delta/KpkeIdealBound.lean)
- `algebra`: [`Computational/Proofs/Kyber1024Delta/NttAlgebra.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/Computational/Proofs/Kyber1024Delta/NttAlgebra.lean)
- `algebra`: [`Computational/Proofs/LibsignalCli/ConcreteX25519Group.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/Computational/Proofs/LibsignalCli/ConcreteX25519Group.lean)
- `algebraic-geometry`: [`Computational/Proofs/Fig8SchemeBridge.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/Computational/Proofs/Fig8SchemeBridge.lean)
- `algebraic-geometry`: [`LibsignalBinary/Specifications/LibsignalE2E/SchemeModel.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/LibsignalBinary/Specifications/LibsignalE2E/SchemeModel.lean)
- `category-theory`: [`BugInjection/Proofs/Spec/SyntheticEvictedChainSkippedKey/PtTrunc8Monad.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/BugInjection/Proofs/Spec/SyntheticEvictedChainSkippedKey/PtTrunc8Monad.lean)
- `category-theory`: [`DyLeanLemmas/DY/Trace/Monad.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/DyLeanLemmas/DY/Trace/Monad.lean)
- `category-theory`: [`third_party/dylean/DY/Trace/Monad.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/third_party/dylean/DY/Trace/Monad.lean)
- `combinatorics`: [`Symbolic/Specifications/Refinement/Statement/Matching.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/Symbolic/Specifications/Refinement/Statement/Matching.lean)
- `computer-science-verification`: [`BugInjection/Framework/CliSatisfiable.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/BugInjection/Framework/CliSatisfiable.lean)
- `computer-science-verification`: [`BugInjection/Framework/CliShape.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/BugInjection/Framework/CliShape.lean)
- `computer-science-verification`: [`BugInjection/Framework/CliShapePlaced.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/BugInjection/Framework/CliShapePlaced.lean)
- `formalized-papers-general`: [`third_party/dylean/Examples/ACME.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/third_party/dylean/Examples/ACME.lean)
- `formalized-papers-general`: [`third_party/dylean/Examples/ACME/Specification.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/third_party/dylean/Examples/ACME/Specification.lean)
- `formalized-papers-general`: [`third_party/dylean/Examples/ACME/WithDEO/Attack.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/third_party/dylean/Examples/ACME/WithDEO/Attack.lean)
- `geometry-topology`: [`Computational/Proofs/WordRAM/Compile/Auto/AstMetric.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/Computational/Proofs/WordRAM/Compile/Auto/AstMetric.lean)
- `geometry-topology`: [`LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraid.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraid.lean)
- `geometry-topology`: [`LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraidAck.lean`](https://github.com/google-deepmind/code-verification/blob/f7d4b32a9cb7426ea5c939809674062520db28e9/LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraidAck.lean)
