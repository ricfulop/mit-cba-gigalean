# aurora-silicon/vane

- **Upstream URL:** https://github.com/aurora-silicon/vane
- **Tier:** [`community-discovered`](../by-tier/community-discovered.md) | **Trust:** `community` (`github_search`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `a86c4a14f6d391c02e9b80ee11f20e8c2a86b130`
- **Formal Proof Files:** `215` (out of `309` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/aurora-silicon__vane.jsonl.gz` (2.6 KB)
- **Upstream Git Size:** `11.35 MB` | **Stars:** `11` | **License:** `MIT`
- **Lean Toolchain:** `n/a` | **Last Pushed:** `2026-12-17T04:54:40Z`
- **Notes:** Auto-discovered via 6-hourly rolling GitHub Lean 4 ecosystem sweep.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo aurora-silicon/vane
python3 scripts/gigalean.py fetch aurora-silicon/vane --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 197 |
| [`combinatorics`](../by-domain/combinatorics.md) | 5 |
| [`linear-representation`](../by-domain/linear-representation.md) | 5 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 3 |
| [`information-game-theory`](../by-domain/information-game-theory.md) | 2 |
| [`number-theory`](../by-domain/number-theory.md) | 2 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tensors-ml-gpu` | `Vane` | 141 |
| `tensors-ml-gpu` | `Test` | 54 |
| `combinatorics` | `Vane` | 5 |
| `linear-representation` | `Test` | 3 |
| `computer-science-verification` | `Vane` | 3 |
| `tensors-ml-gpu` | `Root` | 2 |
| `information-game-theory` | `Vane` | 2 |
| `linear-representation` | `Vane` | 2 |
| `number-theory` | `Test` | 1 |
| `number-theory` | `Vane` | 1 |
| `hardware-circuits-zk` | `Vane` | 1 |

## Sample Module Links (Pinned SHA)

- `combinatorics`: [`Vane/Graph.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Vane/Graph.lean)
- `combinatorics`: [`Vane/IR/Graph.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Vane/IR/Graph.lean)
- `combinatorics`: [`Vane/Proofs/TilingBridge.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Vane/Proofs/TilingBridge.lean)
- `computer-science-verification`: [`Vane/Proofs/ConcurrentSync/Core.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Vane/Proofs/ConcurrentSync/Core.lean)
- `computer-science-verification`: [`Vane/Proofs/DonatedConcurrent.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Vane/Proofs/DonatedConcurrent.lean)
- `computer-science-verification`: [`Vane/Spec/ConcurrentMachine.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Vane/Spec/ConcurrentMachine.lean)
- `hardware-circuits-zk`: [`Vane/IR/Pipeline.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Vane/IR/Pipeline.lean)
- `information-game-theory`: [`Vane/Backend/ChannelSplit.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Vane/Backend/ChannelSplit.lean)
- `information-game-theory`: [`Vane/Proofs/MachineFootprint/VerifyNeChannelReduce.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Vane/Proofs/MachineFootprint/VerifyNeChannelReduce.lean)
- `linear-representation`: [`Test/Matrix.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Test/Matrix.lean)
- `linear-representation`: [`Test/OnnxTensorOps.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Test/OnnxTensorOps.lean)
- `linear-representation`: [`Test/TensorIR.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Test/TensorIR.lean)
- `number-theory`: [`Test/Partition.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Test/Partition.lean)
- `number-theory`: [`Vane/Backend/Partition.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Vane/Backend/Partition.lean)
- `tensors-ml-gpu`: [`Main.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Main.lean)
- `tensors-ml-gpu`: [`Test/AllocReach.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Test/AllocReach.lean)
- `tensors-ml-gpu`: [`Test/AneBackend.lean`](https://github.com/aurora-silicon/vane/blob/a86c4a14f6d391c02e9b80ee11f20e8c2a86b130/Test/AneBackend.lean)
