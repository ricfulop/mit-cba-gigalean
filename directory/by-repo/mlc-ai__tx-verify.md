# mlc-ai/tx-verify

- **Upstream URL:** https://github.com/mlc-ai/tx-verify
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `399dad554150824bb6e3784d8479808ff0c10e7b`
- **Formal Proof Files:** `8,118` (out of `8,578` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/mlc-ai__tx-verify.jsonl.gz` (80.5 KB)
- **Upstream Git Size:** `29.74 MB` | **Stars:** `117` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.35.0` | **Last Pushed:** `2026-11-28T19:13:16Z`
- **Notes:** MLC AI formal verification of tensor programs and compiler transformations in Lean 4.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo mlc-ai/tx-verify
python3 scripts/gigalean.py fetch mlc-ai/tx-verify --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 5,552 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 995 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 888 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 379 |
| [`linear-representation`](../by-domain/linear-representation.md) | 172 |
| [`algebra`](../by-domain/algebra.md) | 73 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 34 |
| [`number-theory`](../by-domain/number-theory.md) | 11 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 7 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 4 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 2 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `formalized-papers-general` | `Kernels` | 4,982 |
| `computer-science-verification` | `Kernels` | 740 |
| `measure-dynamics` | `Kernels` | 510 |
| `measure-dynamics` | `Lemmas` | 464 |
| `formalized-papers-general` | `Lemmas` | 276 |
| `tensors-ml-gpu` | `Kernels` | 184 |
| `formalized-papers-general` | `Tests` | 180 |
| `tensors-ml-gpu` | `Lemmas` | 170 |
| `computer-science-verification` | `Lemmas` | 141 |
| `formalized-papers-general` | `Core` | 105 |
| `linear-representation` | `Lemmas` | 76 |
| `linear-representation` | `Kernels` | 39 |
| `algebra` | `Lemmas` | 39 |
| `linear-representation` | `Tests` | 39 |
| `tactics-meta-infrastructure` | `Kernels` | 26 |
| `algebra` | `Kernels` | 26 |
| `measure-dynamics` | `Tests` | 21 |
| `tensors-ml-gpu` | `Tests` | 21 |
| `linear-representation` | `Core` | 18 |
| `number-theory` | `Kernels` | 11 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Assumption/IdealReal.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Assumption/IdealReal.lean)
- `algebra`: [`Core/Async/BulkGroup.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Core/Async/BulkGroup.lean)
- `algebra`: [`Core/Tc/TcGroup.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Core/Tc/TcGroup.lean)
- `computer-science-verification`: [`Kernels/BlockSum/Proof/Protocol/Events.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Kernels/BlockSum/Proof/Protocol/Events.lean)
- `computer-science-verification`: [`Kernels/BlockSum/Proof/Protocol/Sync.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Kernels/BlockSum/Proof/Protocol/Sync.lean)
- `computer-science-verification`: [`Kernels/FlashAttn4Fwd/Proof/Protocol/BaseWord.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Kernels/FlashAttn4Fwd/Proof/Protocol/BaseWord.lean)
- `formalized-papers-general`: [`Assumption/ApproxExact.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Assumption/ApproxExact.lean)
- `formalized-papers-general`: [`Assumption/ClusterScopeMbar.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Assumption/ClusterScopeMbar.lean)
- `formalized-papers-general`: [`Assumption/CommitOrder.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Assumption/CommitOrder.lean)
- `hardware-circuits-zk`: [`Assumption/TcLdDataflow.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Assumption/TcLdDataflow.lean)
- `hardware-circuits-zk`: [`Core/Tc/TcPipeline.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Core/Tc/TcPipeline.lean)
- `hardware-circuits-zk`: [`Kernels/Fp16Gemm8192/Audit/PipelineSchedule.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Kernels/Fp16Gemm8192/Audit/PipelineSchedule.lean)
- `linear-representation`: [`Core/Async/Tensor/TensorAddress.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Core/Async/Tensor/TensorAddress.lean)
- `linear-representation`: [`Core/Async/Tensor/TensorAllocation.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Core/Async/Tensor/TensorAllocation.lean)
- `linear-representation`: [`Core/Async/Tensor/TensorCopy.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Core/Async/Tensor/TensorCopy.lean)
- `logic-foundations`: [`Kernels/InklingRelDecode/Proof/Common/DataOrdinal.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Kernels/InklingRelDecode/Proof/Common/DataOrdinal.lean)
- `logic-foundations`: [`Kernels/InklingRelDecode/Proof/Common/ElectOrdinal.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Kernels/InklingRelDecode/Proof/Common/ElectOrdinal.lean)
- `logic-foundations`: [`Kernels/InklingRelDecode/Proof/Common/ShuffleOrdinal.lean`](https://github.com/mlc-ai/tx-verify/blob/399dad554150824bb6e3784d8479808ff0c10e7b/Kernels/InklingRelDecode/Proof/Common/ShuffleOrdinal.lean)
