# google-deepmind/code-verification

- **Upstream URL:** https://github.com/google-deepmind/code-verification
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `4cdd81c5efb0751f32b1871545e1c4cb3158473e`
- **Formal Proof Files:** `9,582` (out of `10,520` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/google-deepmind__code-verification.jsonl.gz` (97.7 KB)
- **Upstream Git Size:** `201.87 MB` | **Stars:** `342` | **License:** `NOASSERTION`
- **Lean Toolchain:** `leanprover/lean4:v4.35.0` | **Last Pushed:** `2026-12-08T23:34:21Z`
- **Notes:** Google DeepMind machine-code level formal verification of Signal security properties in Lean 4.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo google-deepmind/code-verification
python3 scripts/gigalean.py fetch google-deepmind/code-verification --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 7,685 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 1,644 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 134 |
| [`algebra`](../by-domain/algebra.md) | 54 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 14 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 12 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 12 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 11 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 7 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 3 |
| [`category-theory`](../by-domain/category-theory.md) | 2 |
| [`linear-representation`](../by-domain/linear-representation.md) | 2 |
| [`number-theory`](../by-domain/number-theory.md) | 2 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tactics-meta-infrastructure` | `Computational` | 2,492 |
| `tactics-meta-infrastructure` | `BugInjection` | 2,436 |
| `tactics-meta-infrastructure` | `LibsignalBinary` | 1,161 |
| `computer-science-verification` | `LibsignalBinary` | 921 |
| `tactics-meta-infrastructure` | `Symbolic` | 848 |
| `tactics-meta-infrastructure` | `arm64-semantics` | 712 |
| `computer-science-verification` | `Computational` | 696 |
| `information-game-theory` | `Computational` | 133 |
| `algebra` | `arm64-semantics` | 39 |
| `tactics-meta-infrastructure` | `DyLeanLemmas` | 17 |
| `geometry-topology` | `LibsignalBinary` | 12 |
| `logic-foundations` | `arm64-semantics` | 12 |
| `computer-science-verification` | `arm64-semantics` | 11 |
| `computer-science-verification` | `Symbolic` | 10 |
| `probability-statistics` | `arm64-semantics` | 10 |
| `tactics-meta-infrastructure` | `comparator` | 9 |
| `algebra` | `LibsignalBinary` | 8 |
| `tactics-meta-infrastructure` | `Root` | 5 |
| `tensors-ml-gpu` | `Computational` | 5 |
| `tensors-ml-gpu` | `arm64-semantics` | 5 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Computational/Proofs/Kyber1024Delta/KpkeIdealBound.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/Computational/Proofs/Kyber1024Delta/KpkeIdealBound.lean)
- `algebra`: [`Computational/Proofs/Kyber1024Delta/NttAlgebra.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/Computational/Proofs/Kyber1024Delta/NttAlgebra.lean)
- `algebra`: [`Computational/Proofs/LibsignalCli/ConcreteX25519Group.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/Computational/Proofs/LibsignalCli/ConcreteX25519Group.lean)
- `algebraic-geometry`: [`Computational/Proofs/Fig8SchemeBridge.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/Computational/Proofs/Fig8SchemeBridge.lean)
- `algebraic-geometry`: [`LibsignalBinary/Proofs/SignalSession/SmScheme.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/LibsignalBinary/Proofs/SignalSession/SmScheme.lean)
- `algebraic-geometry`: [`LibsignalBinary/Specifications/LibsignalE2E/SchemeModel.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/LibsignalBinary/Specifications/LibsignalE2E/SchemeModel.lean)
- `category-theory`: [`BugInjection/Proofs/Spec/SyntheticEvictedChainSkippedKey/PtTrunc8Monad.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/BugInjection/Proofs/Spec/SyntheticEvictedChainSkippedKey/PtTrunc8Monad.lean)
- `category-theory`: [`DyLeanLemmas/DY/Trace/Monad.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/DyLeanLemmas/DY/Trace/Monad.lean)
- `computer-science-verification`: [`BugInjection/Proofs/Spec/CliExec/FastEvalAes.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/BugInjection/Proofs/Spec/CliExec/FastEvalAes.lean)
- `computer-science-verification`: [`BugInjection/Proofs/Spec/CliExec/FastEvalCryptoSimd.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/BugInjection/Proofs/Spec/CliExec/FastEvalCryptoSimd.lean)
- `computer-science-verification`: [`BugInjection/Proofs/Spec/RealPrims/CryptoEval.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/BugInjection/Proofs/Spec/RealPrims/CryptoEval.lean)
- `geometry-topology`: [`Computational/Proofs/WordRAM/Compile/Auto/AstMetric.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/Computational/Proofs/WordRAM/Compile/Auto/AstMetric.lean)
- `geometry-topology`: [`Computational/Proofs/WordRAM/Form1/Composition/HaltedKindDlBraidKEOK.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/Computational/Proofs/WordRAM/Form1/Composition/HaltedKindDlBraidKEOK.lean)
- `geometry-topology`: [`LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraid.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/LibsignalBinary/Proofs/Spqr/ChunkedRecvCtBraid.lean)
- `hardware-circuits-zk`: [`BugInjection/Proofs/Spec/CliExec/FastEvalAlu.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/BugInjection/Proofs/Spec/CliExec/FastEvalAlu.lean)
- `hardware-circuits-zk`: [`Computational/Proofs/WordRAM/Form1/AutoV3/PipelineTransport.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/Computational/Proofs/WordRAM/Form1/AutoV3/PipelineTransport.lean)
- `hardware-circuits-zk`: [`LibsignalBinary/Proofs/Crypto/Curve25519/EdwardsTablesFromLookup.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/LibsignalBinary/Proofs/Crypto/Curve25519/EdwardsTablesFromLookup.lean)
- `information-game-theory`: [`Computational/Proofs/E2E/Relabel/GameEq.lean`](https://github.com/google-deepmind/code-verification/blob/4cdd81c5efb0751f32b1871545e1c4cb3158473e/Computational/Proofs/E2E/Relabel/GameEq.lean)
