# lfglabs-dev/lean-native

- **Upstream URL:** https://github.com/lfglabs-dev/lean-native
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `58b91a3adb5aec77ca2865084de42d9fc75c048b`
- **Formal Proof Files:** `964` (out of `1,348` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/lfglabs-dev__lean-native.jsonl.gz` (11.4 KB)
- **Upstream Git Size:** `17.47 MB` | **Stars:** `34` | **License:** `MIT`
- **Lean Toolchain:** `leanprover/lean4:v4.37.1` | **Last Pushed:** `2026-12-26T12:08:05Z`
- **Notes:** Formally verified optimizing compiler backend for Lean 4 (LCNF -> LNIR -> LLVM IR, parallel loop splitting, and opt-in GPU/MCU targets).

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo lfglabs-dev/lean-native
python3 scripts/gigalean.py fetch lfglabs-dev/lean-native --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 874 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 49 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 24 |
| [`analysis`](../by-domain/analysis.md) | 10 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 2 |
| [`number-theory`](../by-domain/number-theory.md) | 2 |
| [`algebra`](../by-domain/algebra.md) | 1 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 1 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `computer-science-verification` | `LeanNative` | 641 |
| `computer-science-verification` | `verification` | 203 |
| `hardware-circuits-zk` | `LeanNative` | 49 |
| `tensors-ml-gpu` | `LeanNative` | 22 |
| `computer-science-verification` | `benchmarks` | 19 |
| `analysis` | `LeanNative` | 10 |
| `computer-science-verification` | `Root` | 9 |
| `geometry-topology` | `LeanNative` | 2 |
| `number-theory` | `LeanNative` | 2 |
| `tensors-ml-gpu` | `Root` | 2 |
| `computer-science-verification` | `scripts` | 2 |
| `optimization-numerical` | `LeanNative` | 1 |
| `algebra` | `LeanNative` | 1 |
| `measure-dynamics` | `LeanNative` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`LeanNative/Proofs/LLVMAst/ModuleRoundtripProofs.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Proofs/LLVMAst/ModuleRoundtripProofs.lean)
- `analysis`: [`LeanNative/Analysis/AiPcc.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Analysis/AiPcc.lean)
- `analysis`: [`LeanNative/Analysis/AiPccJoin.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Analysis/AiPccJoin.lean)
- `analysis`: [`LeanNative/Tests/WaveNext1LachesisSpecLock.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Tests/WaveNext1LachesisSpecLock.lean)
- `computer-science-verification`: [`LeanNative.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative.lean)
- `computer-science-verification`: [`LeanNative/AMDGPU/AMDGCNMachine.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/AMDGPU/AMDGCNMachine.lean)
- `computer-science-verification`: [`LeanNative/AMDGPU/HsacoElf.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/AMDGPU/HsacoElf.lean)
- `geometry-topology`: [`LeanNative/Proofs/Par/Fold/Affine.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Proofs/Par/Fold/Affine.lean)
- `geometry-topology`: [`LeanNative/Proofs/RV32AffineMatch.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Proofs/RV32AffineMatch.lean)
- `hardware-circuits-zk`: [`LeanNative/Dataflow/Algebra.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Dataflow/Algebra.lean)
- `hardware-circuits-zk`: [`LeanNative/Dataflow/Extract.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Dataflow/Extract.lean)
- `hardware-circuits-zk`: [`LeanNative/Dataflow/GPUBridge.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Dataflow/GPUBridge.lean)
- `measure-dynamics`: [`LeanNative/Roadmap/Loop/Flow.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Roadmap/Loop/Flow.lean)
- `number-theory`: [`LeanNative/Proofs/Passes/CongruenceDagProofs.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Proofs/Passes/CongruenceDagProofs.lean)
- `number-theory`: [`LeanNative/Transform/CongruenceDag.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Transform/CongruenceDag.lean)
- `optimization-numerical`: [`LeanNative/Driver/Optimize.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/Driver/Optimize.lean)
- `tensors-ml-gpu`: [`LeanNative/CUDA/Eval.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/CUDA/Eval.lean)
- `tensors-ml-gpu`: [`LeanNative/CUDA/LachesisBridge.lean`](https://github.com/lfglabs-dev/lean-native/blob/58b91a3adb5aec77ca2865084de42d9fc75c048b/LeanNative/CUDA/LachesisBridge.lean)
