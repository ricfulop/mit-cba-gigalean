# Domain: Tensors, GPU Kernels & Verified ML (`tensors-ml-gpu`)

GPU/PTX kernel verification, verified neural networks, autograd, tensor compilers, and tensor networks.

- **Total Formal Files:** `53,856`
- **Contributing Repositories:** `92`
- **CLI Search:** `python3 scripts/gigalean.py search "<query>" --domain tensors-ml-gpu`

## Contributing Repositories
| Repository | Files in Domain | Total Repo Files | Pinned Head |
|---|---:|---:|---|
| [`AxiomMath/CFSG`](../by-repo/AxiomMath__CFSG.md) | 26,862 | 229,751 | `b74053fd` |
| [`opencompl/lean-mlir`](../by-repo/opencompl__lean-mlir.md) | 9,446 | 9,449 | `b8c4a771` |
| [`TensorLean/TensorLean.proof`](../by-repo/TensorLean__TensorLean.proof.md) | 4,317 | 6,349 | `948dc9e9` |
| [`LionSR/TNLean`](../by-repo/LionSR__TNLean.md) | 4,272 | 4,281 | `350d93c3` |
| [`CocoSgt/riemann-hypothesis-lean`](../by-repo/CocoSgt__riemann-hypothesis-lean.md) | 1,581 | 174,793 | `7cbf7a0c` |
| [`lean-dojo/TorchLean`](../by-repo/lean-dojo__TorchLean.md) | 1,363 | 1,464 | `71f513f8` |
| [`LeanPool/lean-pool`](../by-repo/LeanPool__lean-pool.md) | 1,065 | 75,695 | `31d0a617` |
| [`argumentcomputer/ix`](../by-repo/argumentcomputer__ix.md) | 757 | 3,510 | `5cb57613` |
| [`anthropics/fermats-last-theorem`](../by-repo/anthropics__fermats-last-theorem.md) | 724 | 60,478 | `6e837e75` |
| [`lambdaclass/concrete`](../by-repo/lambdaclass__concrete.md) | 470 | 528 | `9c6d25c7` |
| [`isitsolved/lean-receipts`](../by-repo/isitsolved__lean-receipts.md) | 332 | 10,150 | `33588d74` |
| [`Verilean/hesper`](../by-repo/Verilean__hesper.md) | 285 | 442 | `38fba720` |
| [`google-deepmind/formal-papers-2026`](../by-repo/google-deepmind__formal-papers-2026.md) | 257 | 42,257 | `74af66e0` |
| [`google-deepmind/formal-papers-2025`](../by-repo/google-deepmind__formal-papers-2025.md) | 200 | 37,162 | `6ef2753c` |
| [`google-deepmind/formal-papers-2024`](../by-repo/google-deepmind__formal-papers-2024.md) | 171 | 35,266 | `8c34f76d` |
| [`google-deepmind/formal-papers-2023`](../by-repo/google-deepmind__formal-papers-2023.md) | 162 | 30,950 | `1e0b6083` |
| [`AxiomMath/LeanEval-solutions`](../by-repo/AxiomMath__LeanEval-solutions.md) | 150 | 89,563 | `88fe48fb` |
| [`google-deepmind/formal-papers-2022`](../by-repo/google-deepmind__formal-papers-2022.md) | 126 | 26,624 | `d343daaa` |
| [`CBirkbeck/resolutionOfSingularities`](../by-repo/CBirkbeck__resolutionOfSingularities.md) | 122 | 38,416 | `621033a6` |
| [`digama0/lean4lean`](../by-repo/digama0__lean4lean.md) | 110 | 113 | `23fd0341` |

## Top Auto-Classified Subareas
| Subarea / Package | Files |
|---|---:|
| `Certificates` | 17,377 |
| `CFSG` | 9,485 |
| `SSA` | 9,253 |
| `TNLean` | 4,270 |
| `DeepGEMM` | 2,086 |
| `FA2` | 1,908 |
| `TorchLean` | 1,103 |
| `LeanPool` | 1,065 |
| `Development` | 1,049 |
| `IxC` | 573 |
| `Formalism` | 486 |
| `P2M` | 356 |
| `Theorems` | 356 |
| `receipts` | 332 |
| `Tests` | 208 |
| `FA3` | 198 |
| `Hesper` | 164 |
| `stacks` | 145 |
| `Concrete` | 143 |
| `legacy` | 123 |

## Sample Indexed Modules

- [`google-deepmind/formal-papers` `scripts/KernelCheck.lean`](https://github.com/google-deepmind/formal-papers/blob/e40841e338ca701766205118b02a9f4339ceef94/scripts/KernelCheck.lean)
- [`facebookresearch/atlas-lean` `Atlas/CPythonListsort/Code/Correctness/MergeLoRegressionKernel.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/Atlas/CPythonListsort/Code/Correctness/MergeLoRegressionKernel.lean)
- [`facebookresearch/atlas-lean` `CSLibExt/MachineLearning/NeuralNetworks/BarronApproximation.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/CSLibExt/MachineLearning/NeuralNetworks/BarronApproximation.lean)
- [`facebookresearch/atlas-lean` `CSLibExt/MachineLearning/NeuralNetworks/BarronInverseApproximation.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/CSLibExt/MachineLearning/NeuralNetworks/BarronInverseApproximation.lean)
- [`facebookresearch/atlas-lean` `CSLibExt/MachineLearning/NeuralNetworks/BarronSpace.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/CSLibExt/MachineLearning/NeuralNetworks/BarronSpace.lean)
- [`facebookresearch/atlas-lean` `CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassing.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassing.lean)
- [`facebookresearch/atlas-lean` `CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingAggregationLimits.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingAggregationLimits.lean)
- [`facebookresearch/atlas-lean` `CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingGIN.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingGIN.lean)
- [`facebookresearch/atlas-lean` `CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingWL.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingWL.lean)
- [`facebookresearch/atlas-lean` `CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingWLEquality.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingWLEquality.lean)
- [`facebookresearch/atlas-lean` `CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingWLEquitable.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingWLEquitable.lean)
- [`facebookresearch/atlas-lean` `CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingWLStabilization.lean`](https://github.com/facebookresearch/atlas-lean/blob/318818235c2ad117413fb337069da2550ba04241/CSLibExt/MachineLearning/NeuralNetworks/GraphMessagePassingWLStabilization.lean)
