# lfglabs-dev/lean-native

- **Upstream URL:** https://github.com/lfglabs-dev/lean-native
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `9e0154f7de8c7d2bf61d4f553100fdb191f869ba`
- **Formal Proof Files:** `1,414` (out of `1,940` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/lfglabs-dev__lean-native.jsonl.gz` (16.5 KB)
- **Upstream Git Size:** `31.41 MB` | **Stars:** `40` | **License:** `MIT`
- **Lean Toolchain:** `leanprover/lean4:v4.37.1` | **Last Pushed:** `2027-01-02T06:59:49Z`
- **Notes:** Formally verified optimizing compiler backend for Lean 4 (LCNF -> LNIR -> LLVM IR, parallel loop splitting, and opt-in GPU/MCU targets).

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo lfglabs-dev/lean-native
python3 scripts/gigalean.py fetch lfglabs-dev/lean-native --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 1,291 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 64 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 25 |
| [`analysis`](../by-domain/analysis.md) | 15 |
| [`number-theory`](../by-domain/number-theory.md) | 4 |
| [`algebra`](../by-domain/algebra.md) | 3 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 3 |
| [`linear-representation`](../by-domain/linear-representation.md) | 3 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 2 |
| [`category-theory`](../by-domain/category-theory.md) | 1 |
| [`combinatorics`](../by-domain/combinatorics.md) | 1 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 1 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `computer-science-verification` | `LeanNative` | 878 |
| `computer-science-verification` | `verification` | 360 |
| `hardware-circuits-zk` | `LeanNative` | 64 |
| `computer-science-verification` | `benchmarks` | 41 |
| `tensors-ml-gpu` | `LeanNative` | 23 |
| `analysis` | `LeanNative` | 15 |
| `computer-science-verification` | `Root` | 9 |
| `number-theory` | `LeanNative` | 4 |
| `algebraic-geometry` | `LeanNative` | 3 |
| `linear-representation` | `LeanNative` | 3 |
| `algebra` | `LeanNative` | 3 |
| `computer-science-verification` | `scripts` | 3 |
| `geometry-topology` | `LeanNative` | 2 |
| `tensors-ml-gpu` | `Root` | 2 |
| `optimization-numerical` | `LeanNative` | 1 |
| `measure-dynamics` | `LeanNative` | 1 |
| `combinatorics` | `benchmarks` | 1 |
| `category-theory` | `benchmarks` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`LeanNative/Proofs/LLVMAst/ModuleRoundtripProofs.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Proofs/LLVMAst/ModuleRoundtripProofs.lean)
- `algebra`: [`LeanNative/Tests/Wave11AlgebraTests.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Tests/Wave11AlgebraTests.lean)
- `algebra`: [`LeanNative/Tests/Wave2UnifiedAlgebraTests.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Tests/Wave2UnifiedAlgebraTests.lean)
- `algebraic-geometry`: [`LeanNative/Driver/DivisorFold.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Driver/DivisorFold.lean)
- `algebraic-geometry`: [`LeanNative/Driver/DivisorLaws.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Driver/DivisorLaws.lean)
- `algebraic-geometry`: [`LeanNative/Tests/DivisorFoldTests.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Tests/DivisorFoldTests.lean)
- `analysis`: [`LeanNative/Analysis/AiPcc.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Analysis/AiPcc.lean)
- `analysis`: [`LeanNative/Analysis/AiPccJoin.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Analysis/AiPccJoin.lean)
- `analysis`: [`LeanNative/Analysis/ModularDiv.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Analysis/ModularDiv.lean)
- `category-theory`: [`benchmarks/ordinary/programs/state_monad.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/benchmarks/ordinary/programs/state_monad.lean)
- `combinatorics`: [`benchmarks/ordinary/programs/graph_bfs.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/benchmarks/ordinary/programs/graph_bfs.lean)
- `computer-science-verification`: [`LeanNative.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative.lean)
- `computer-science-verification`: [`LeanNative/AMDGPU/AMDGCNMachine.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/AMDGPU/AMDGCNMachine.lean)
- `computer-science-verification`: [`LeanNative/AMDGPU/HsacoElf.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/AMDGPU/HsacoElf.lean)
- `geometry-topology`: [`LeanNative/Proofs/Par/Fold/Affine.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Proofs/Par/Fold/Affine.lean)
- `geometry-topology`: [`LeanNative/Proofs/RV32AffineMatch.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Proofs/RV32AffineMatch.lean)
- `hardware-circuits-zk`: [`LeanNative/Dataflow/AffineNest.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Dataflow/AffineNest.lean)
- `hardware-circuits-zk`: [`LeanNative/Dataflow/DomainPrune.lean`](https://github.com/lfglabs-dev/lean-native/blob/9e0154f7de8c7d2bf61d4f553100fdb191f869ba/LeanNative/Dataflow/DomainPrune.lean)
