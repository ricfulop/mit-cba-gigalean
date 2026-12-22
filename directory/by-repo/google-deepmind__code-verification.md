# google-deepmind/code-verification

- **Upstream URL:** https://github.com/google-deepmind/code-verification
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `af5086ea93b3b41e989462d01991333ff78d5553`
- **Formal Proof Files:** `8,184` (out of `9,209` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/google-deepmind__code-verification.jsonl.gz` (89.6 KB)
- **Upstream Git Size:** `235.27 MB` | **Stars:** `371` | **License:** `NOASSERTION`
- **Lean Toolchain:** `leanprover/lean4:v4.36.0` | **Last Pushed:** `2026-12-19T18:10:44Z`
- **Notes:** Google DeepMind machine-code level formal verification of Signal security properties in Lean 4.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo google-deepmind/code-verification
python3 scripts/gigalean.py fetch google-deepmind/code-verification --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 7,868 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 143 |
| [`algebra`](../by-domain/algebra.md) | 67 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 21 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 19 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 16 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 15 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 14 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 9 |
| [`number-theory`](../by-domain/number-theory.md) | 4 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 3 |
| [`category-theory`](../by-domain/category-theory.md) | 3 |
| [`combinatorics`](../by-domain/combinatorics.md) | 1 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `computer-science-verification` | `Computational` | 2,582 |
| `computer-science-verification` | `LibsignalBinary` | 1,670 |
| `computer-science-verification` | `arm64-semantics` | 1,590 |
| `computer-science-verification` | `BugInjection` | 1,402 |
| `computer-science-verification` | `Symbolic` | 532 |
| `information-game-theory` | `Computational` | 140 |
| `computer-science-verification` | `third_party` | 54 |
| `algebra` | `third_party` | 39 |
| `probability-statistics` | `arm64-semantics` | 19 |
| `logic-foundations` | `arm64-semantics` | 19 |
| `computer-science-verification` | `DyLeanLemmas` | 18 |
| `tactics-meta-infrastructure` | `Computational` | 14 |
| `hardware-circuits-zk` | `arm64-semantics` | 14 |
| `algebra` | `arm64-semantics` | 13 |
| `computer-science-verification` | `comparator` | 11 |
| `tensors-ml-gpu` | `arm64-semantics` | 10 |
| `algebra` | `LibsignalBinary` | 8 |
| `geometry-topology` | `LibsignalBinary` | 8 |
| `computer-science-verification` | `Root` | 5 |
| `algebra` | `Computational` | 4 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Computational/Proofs/Kyber1024Delta/KpkeIdealBound.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/Computational/Proofs/Kyber1024Delta/KpkeIdealBound.lean)
- `algebra`: [`Computational/Proofs/Kyber1024Delta/NttAlgebra.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/Computational/Proofs/Kyber1024Delta/NttAlgebra.lean)
- `algebra`: [`Computational/Proofs/LibsignalCli/ConcreteX25519Group.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/Computational/Proofs/LibsignalCli/ConcreteX25519Group.lean)
- `algebraic-geometry`: [`Computational/Proofs/Fig8SchemeBridge.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/Computational/Proofs/Fig8SchemeBridge.lean)
- `algebraic-geometry`: [`LibsignalBinary/Proofs/SignalSession/SmScheme.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/LibsignalBinary/Proofs/SignalSession/SmScheme.lean)
- `algebraic-geometry`: [`LibsignalBinary/Specifications/LibsignalE2E/SchemeModel.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/LibsignalBinary/Specifications/LibsignalE2E/SchemeModel.lean)
- `category-theory`: [`BugInjection/Proofs/Spec/SyntheticEvictedChainSkippedKey/PtTrunc8Monad.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/BugInjection/Proofs/Spec/SyntheticEvictedChainSkippedKey/PtTrunc8Monad.lean)
- `category-theory`: [`DyLeanLemmas/DY/Trace/Monad.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/DyLeanLemmas/DY/Trace/Monad.lean)
- `category-theory`: [`third_party/iris-lean-675fa39d/Iris/Algebra/Enriched.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/third_party/iris-lean-675fa39d/Iris/Algebra/Enriched.lean)
- `combinatorics`: [`Symbolic/Specifications/Refinement/Statement/Matching.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/Symbolic/Specifications/Refinement/Statement/Matching.lean)
- `computer-science-verification`: [`BugInjection/Framework/CliSatisfiable.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/BugInjection/Framework/CliSatisfiable.lean)
- `computer-science-verification`: [`BugInjection/Framework/CliShape.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/BugInjection/Framework/CliShape.lean)
- `computer-science-verification`: [`BugInjection/Framework/CliShapePlaced.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/BugInjection/Framework/CliShapePlaced.lean)
- `geometry-topology`: [`Computational/Proofs/WordRAM/Compile/Auto/AstMetric.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/Computational/Proofs/WordRAM/Compile/Auto/AstMetric.lean)
- `geometry-topology`: [`LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraid.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraid.lean)
- `geometry-topology`: [`LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraidAck.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraidAck.lean)
- `hardware-circuits-zk`: [`Computational/Proofs/WordRAM/Form1/AutoV3/PipelineTransport.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/Computational/Proofs/WordRAM/Form1/AutoV3/PipelineTransport.lean)
- `hardware-circuits-zk`: [`LibsignalBinary/Proofs/Crypto/Curve25519/EdwardsTablesFromLookup.lean`](https://github.com/google-deepmind/code-verification/blob/af5086ea93b3b41e989462d01991333ff78d5553/LibsignalBinary/Proofs/Crypto/Curve25519/EdwardsTablesFromLookup.lean)
