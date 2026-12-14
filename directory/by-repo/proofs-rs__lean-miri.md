# proofs-rs/lean-miri

- **Upstream URL:** https://github.com/proofs-rs/lean-miri
- **Tier:** [`community-discovered`](../by-tier/community-discovered.md) | **Trust:** `community` (`github_search`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `dfb4ee6dc73190eb2e9f228e69327d1da77af9bd`
- **Formal Proof Files:** `1,813` (out of `5,870` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/proofs-rs__lean-miri.jsonl.gz` (21.6 KB)
- **Upstream Git Size:** `68.46 MB` | **Stars:** `41` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.35.0` | **Last Pushed:** `2026-12-14T00:05:51Z`
- **Notes:** Auto-discovered via 6-hourly rolling GitHub Lean 4 ecosystem sweep.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo proofs-rs/lean-miri
python3 scripts/gigalean.py fetch proofs-rs/lean-miri --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 777 |
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 771 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 227 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 21 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 7 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 5 |
| [`algebra`](../by-domain/algebra.md) | 2 |
| [`linear-representation`](../by-domain/linear-representation.md) | 1 |
| [`number-theory`](../by-domain/number-theory.md) | 1 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `formalized-papers-general` | `examples` | 771 |
| `tactics-meta-infrastructure` | `Miri` | 523 |
| `computer-science-verification` | `Miri` | 175 |
| `tactics-meta-infrastructure` | `tests` | 150 |
| `tactics-meta-infrastructure` | `MiriTests` | 82 |
| `computer-science-verification` | `MiriTests` | 46 |
| `tactics-meta-infrastructure` | `tools` | 16 |
| `probability-statistics` | `Miri` | 8 |
| `probability-statistics` | `MiriTests` | 8 |
| `hardware-circuits-zk` | `Miri` | 5 |
| `computer-science-verification` | `tests` | 5 |
| `probability-statistics` | `tests` | 5 |
| `tactics-meta-infrastructure` | `Root` | 3 |
| `measure-dynamics` | `tests` | 3 |
| `algebra` | `Miri` | 1 |
| `measure-dynamics` | `Miri` | 1 |
| `measure-dynamics` | `MiriTests` | 1 |
| `linear-representation` | `MiriTests` | 1 |
| `tensors-ml-gpu` | `MiriTests` | 1 |
| `tactics-meta-infrastructure` | `docbuild` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Miri/Input/ConcreteFieldShuffle.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/Miri/Input/ConcreteFieldShuffle.lean)
- `algebra`: [`tests/runtime_metadata/StrFieldProjection.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/tests/runtime_metadata/StrFieldProjection.lean)
- `computer-science-verification`: [`Miri/Concurrency/AtomicAccess.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/Miri/Concurrency/AtomicAccess.lean)
- `computer-science-verification`: [`Miri/Concurrency/AtomicDispatch.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/Miri/Concurrency/AtomicDispatch.lean)
- `computer-science-verification`: [`Miri/Concurrency/AtomicScalarMemory.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/Miri/Concurrency/AtomicScalarMemory.lean)
- `formalized-papers-general`: [`examples/body_vcgen/CheckGeneratedRows.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/examples/body_vcgen/CheckGeneratedRows.lean)
- `formalized-papers-general`: [`examples/body_vcgen/ProveReplayGenerated.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/examples/body_vcgen/ProveReplayGenerated.lean)
- `formalized-papers-general`: [`examples/body_vcgen/Replay.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/examples/body_vcgen/Replay.lean)
- `hardware-circuits-zk`: [`Miri/Input/CompilerCallPipeline.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/Miri/Input/CompilerCallPipeline.lean)
- `hardware-circuits-zk`: [`Miri/Input/CompilerLifecyclePipeline.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/Miri/Input/CompilerLifecyclePipeline.lean)
- `hardware-circuits-zk`: [`Miri/Interpreter/Native/Pipeline.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/Miri/Interpreter/Native/Pipeline.lean)
- `linear-representation`: [`MiriTests/Input/JsonNumberRepresentation.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/MiriTests/Input/JsonNumberRepresentation.lean)
- `measure-dynamics`: [`Miri/Interpreter/ControlFlow.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/Miri/Interpreter/ControlFlow.lean)
- `measure-dynamics`: [`MiriTests/ControlFlow/Transitions.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/MiriTests/ControlFlow/Transitions.lean)
- `measure-dynamics`: [`tests/eval_core/ActualControlFlowPrefix.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/tests/eval_core/ActualControlFlowPrefix.lean)
- `number-theory`: [`tests/execution/ImportedArithmetic.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/tests/execution/ImportedArithmetic.lean)
- `probability-statistics`: [`Miri/Input/CompilerCovariance.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/Miri/Input/CompilerCovariance.lean)
- `probability-statistics`: [`Miri/Input/CompilerRandomDispatch.lean`](https://github.com/proofs-rs/lean-miri/blob/dfb4ee6dc73190eb2e9f228e69327d1da77af9bd/Miri/Input/CompilerRandomDispatch.lean)
