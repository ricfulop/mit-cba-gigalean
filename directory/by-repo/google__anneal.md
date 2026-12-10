# google/anneal

- **Upstream URL:** https://github.com/google/anneal
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `f63dd962dcc1297e6cb68469443e1fe09df8414b`
- **Formal Proof Files:** `1,329` (out of `3,225` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/google__anneal.jsonl.gz` (15.4 KB)
- **Upstream Git Size:** `299.51 MB` | **Stars:** `3,803` | **License:** `Apache-2.0`
- **Lean Toolchain:** `n/a` | **Last Pushed:** `2026-12-10T23:39:47Z`
- **Notes:** Google Anneal (https://anneal.rs): formal verification for Rust programs (including unsafe Rust) in Lean 4 via mechanized rustc MIR semantics, lean-miri/MiniRust refinement proofs, and auditable receipts.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo google/anneal
python3 scripts/gigalean.py fetch google/anneal --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 1,246 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 48 |
| [`algebra`](../by-domain/algebra.md) | 8 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 7 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 5 |
| [`number-theory`](../by-domain/number-theory.md) | 5 |
| [`linear-representation`](../by-domain/linear-representation.md) | 2 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 2 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 2 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 2 |
| [`combinatorics`](../by-domain/combinatorics.md) | 1 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `computer-science-verification` | `vendor` | 595 |
| `computer-science-verification` | `theory` | 420 |
| `computer-science-verification` | `tests` | 115 |
| `computer-science-verification` | `correspondence` | 52 |
| `computer-science-verification` | `ci` | 40 |
| `tactics-meta-infrastructure` | `trusted` | 35 |
| `computer-science-verification` | `trusted` | 17 |
| `tactics-meta-infrastructure` | `experimental` | 13 |
| `algebra` | `theory` | 8 |
| `computer-science-verification` | `tools` | 7 |
| `probability-statistics` | `vendor` | 7 |
| `number-theory` | `theory` | 5 |
| `hardware-circuits-zk` | `vendor` | 5 |
| `theoretical-physics-quantum-gravity` | `tests` | 2 |
| `linear-representation` | `tests` | 2 |
| `tensors-ml-gpu` | `theory` | 1 |
| `information-game-theory` | `theory` | 1 |
| `measure-dynamics` | `theory` | 1 |
| `combinatorics` | `theory` | 1 |
| `tensors-ml-gpu` | `trusted` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`theory/Anneal/Interop/AssuranceAlgebra.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/theory/Anneal/Interop/AssuranceAlgebra.lean)
- `algebra`: [`theory/Anneal/RepAlgebra.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/theory/Anneal/RepAlgebra.lean)
- `algebra`: [`theory/Anneal/RepAlgebra/Canaries.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/theory/Anneal/RepAlgebra/Canaries.lean)
- `combinatorics`: [`theory/Anneal/PureLift/LoanGraph.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/theory/Anneal/PureLift/LoanGraph.lean)
- `computer-science-verification`: [`ci/fixtures/canaries/Pass2CanaryClaims.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/ci/fixtures/canaries/Pass2CanaryClaims.lean)
- `computer-science-verification`: [`ci/fixtures/canaries/Pass2CanaryFixtures.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/ci/fixtures/canaries/Pass2CanaryFixtures.lean)
- `computer-science-verification`: [`ci/fixtures/canaries/Pass2CanaryProofs.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/ci/fixtures/canaries/Pass2CanaryProofs.lean)
- `hardware-circuits-zk`: [`vendor/lean-miri/Miri/Input/CompilerCallPipeline.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/vendor/lean-miri/Miri/Input/CompilerCallPipeline.lean)
- `hardware-circuits-zk`: [`vendor/lean-miri/Miri/Input/CompilerLifecyclePipeline.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/vendor/lean-miri/Miri/Input/CompilerLifecyclePipeline.lean)
- `hardware-circuits-zk`: [`vendor/lean-miri/Miri/Interpreter/Native/Pipeline.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/vendor/lean-miri/Miri/Interpreter/Native/Pipeline.lean)
- `information-game-theory`: [`theory/Anneal/MediaDsp/EntropyMath.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/theory/Anneal/MediaDsp/EntropyMath.lean)
- `linear-representation`: [`tests/corpora/spin/Proof.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/tests/corpora/spin/Proof.lean)
- `linear-representation`: [`tests/corpora/spin/Spec.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/tests/corpora/spin/Spec.lean)
- `measure-dynamics`: [`theory/Anneal/MirSymExec/V2/Canaries/CoreControlFlow.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/theory/Anneal/MirSymExec/V2/Canaries/CoreControlFlow.lean)
- `measure-dynamics`: [`vendor/lean-miri/Miri/Interpreter/ControlFlow.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/vendor/lean-miri/Miri/Interpreter/ControlFlow.lean)
- `number-theory`: [`theory/Anneal/Backend/CongruenceDagCtx.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/theory/Anneal/Backend/CongruenceDagCtx.lean)
- `number-theory`: [`theory/Anneal/GaloisCodec.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/theory/Anneal/GaloisCodec.lean)
- `number-theory`: [`theory/Anneal/GaloisCodec/Canaries.lean`](https://github.com/google/anneal/blob/f63dd962dcc1297e6cb68469443e1fe09df8414b/theory/Anneal/GaloisCodec/Canaries.lean)
