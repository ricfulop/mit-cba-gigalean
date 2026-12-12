# google-deepmind/code-verification

- **Upstream URL:** https://github.com/google-deepmind/code-verification
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `72cffaefbd014bdc9dea1765251eb851cf02914a`
- **Formal Proof Files:** `8,360` (out of `9,329` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/google-deepmind__code-verification.jsonl.gz` (89.9 KB)
- **Upstream Git Size:** `201.87 MB` | **Stars:** `349` | **License:** `NOASSERTION`
- **Lean Toolchain:** `leanprover/lean4:v4.35.0` | **Last Pushed:** `2026-12-09T23:18:41Z`
- **Notes:** Google DeepMind machine-code level formal verification of Signal security properties in Lean 4.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo google-deepmind/code-verification
python3 scripts/gigalean.py fetch google-deepmind/code-verification --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 8,080 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 145 |
| [`algebra`](../by-domain/algebra.md) | 54 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 15 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 15 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 12 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 12 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 10 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 9 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 3 |
| [`category-theory`](../by-domain/category-theory.md) | 2 |
| [`number-theory`](../by-domain/number-theory.md) | 2 |
| [`combinatorics`](../by-domain/combinatorics.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `computer-science-verification` | `Computational` | 3,175 |
| `computer-science-verification` | `LibsignalBinary` | 1,660 |
| `computer-science-verification` | `BugInjection` | 1,532 |
| `computer-science-verification` | `Symbolic` | 872 |
| `computer-science-verification` | `arm64-semantics` | 754 |
| `information-game-theory` | `Computational` | 143 |
| `computer-science-verification` | `third_party` | 49 |
| `algebra` | `third_party` | 29 |
| `computer-science-verification` | `DyLeanLemmas` | 18 |
| `tactics-meta-infrastructure` | `Computational` | 14 |
| `logic-foundations` | `arm64-semantics` | 12 |
| `algebra` | `arm64-semantics` | 11 |
| `computer-science-verification` | `comparator` | 11 |
| `probability-statistics` | `arm64-semantics` | 10 |
| `hardware-circuits-zk` | `BugInjection` | 9 |
| `geometry-topology` | `LibsignalBinary` | 8 |
| `algebra` | `LibsignalBinary` | 7 |
| `computer-science-verification` | `Root` | 5 |
| `tensors-ml-gpu` | `arm64-semantics` | 5 |
| `algebra` | `Computational` | 4 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Computational/Proofs/Kyber1024Delta/KpkeIdealBound.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/Computational/Proofs/Kyber1024Delta/KpkeIdealBound.lean)
- `algebra`: [`Computational/Proofs/Kyber1024Delta/NttAlgebra.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/Computational/Proofs/Kyber1024Delta/NttAlgebra.lean)
- `algebra`: [`Computational/Proofs/LibsignalCli/ConcreteX25519Group.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/Computational/Proofs/LibsignalCli/ConcreteX25519Group.lean)
- `algebraic-geometry`: [`Computational/Proofs/Fig8SchemeBridge.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/Computational/Proofs/Fig8SchemeBridge.lean)
- `algebraic-geometry`: [`LibsignalBinary/Proofs/SignalSession/SmScheme.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/LibsignalBinary/Proofs/SignalSession/SmScheme.lean)
- `algebraic-geometry`: [`LibsignalBinary/Specifications/LibsignalE2E/SchemeModel.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/LibsignalBinary/Specifications/LibsignalE2E/SchemeModel.lean)
- `category-theory`: [`BugInjection/Proofs/Spec/SyntheticEvictedChainSkippedKey/PtTrunc8Monad.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/BugInjection/Proofs/Spec/SyntheticEvictedChainSkippedKey/PtTrunc8Monad.lean)
- `category-theory`: [`DyLeanLemmas/DY/Trace/Monad.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/DyLeanLemmas/DY/Trace/Monad.lean)
- `combinatorics`: [`Symbolic/Specifications/Refinement/Statement/Matching.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/Symbolic/Specifications/Refinement/Statement/Matching.lean)
- `computer-science-verification`: [`BugInjection/Framework/CliSatisfiable.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/BugInjection/Framework/CliSatisfiable.lean)
- `computer-science-verification`: [`BugInjection/Framework/CliShape.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/BugInjection/Framework/CliShape.lean)
- `computer-science-verification`: [`BugInjection/Framework/CliShapePlaced.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/BugInjection/Framework/CliShapePlaced.lean)
- `geometry-topology`: [`Computational/Proofs/WordRAM/Compile/Auto/AstMetric.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/Computational/Proofs/WordRAM/Compile/Auto/AstMetric.lean)
- `geometry-topology`: [`LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraid.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraid.lean)
- `geometry-topology`: [`LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraidAck.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraidAck.lean)
- `hardware-circuits-zk`: [`BugInjection/Proofs/Spec/CliExec/FastEvalAlu.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/BugInjection/Proofs/Spec/CliExec/FastEvalAlu.lean)
- `hardware-circuits-zk`: [`BugInjection/Proofs/Spec/CliExec/Reloc/EvalAlu.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/BugInjection/Proofs/Spec/CliExec/Reloc/EvalAlu.lean)
- `hardware-circuits-zk`: [`BugInjection/Proofs/Spec/CliExec/Reloc/EvalAluArith.lean`](https://github.com/google-deepmind/code-verification/blob/72cffaefbd014bdc9dea1765251eb851cf02914a/BugInjection/Proofs/Spec/CliExec/Reloc/EvalAluArith.lean)
