# Domain: Tensors, GPU Kernels & Verified ML (`tensors-ml-gpu`)

GPU/PTX kernel verification, verified neural networks, autograd, tensor compilers, and tensor networks.

- **Total Formal Files:** `81,669`
- **Contributing Repositories:** `137`
- **CLI Search:** `python3 scripts/gigalean.py search "<query>" --domain tensors-ml-gpu`

## Contributing Repositories
| Repository | Files in Domain | Total Repo Files | Pinned Head |
|---|---:|---:|---|
| [`AxiomMath/CFSG`](../by-repo/AxiomMath__CFSG.md) | 26,862 | 229,751 | `b74053fd` |
| [`agenticsnz/unsorry`](../by-repo/agenticsnz__unsorry.md) | 10,967 | 11,305 | `fa688d85` |
| [`opencompl/lean-mlir`](../by-repo/opencompl__lean-mlir.md) | 9,446 | 9,449 | `b8c4a771` |
| [`hiloopai/silmaril-lean`](../by-repo/hiloopai__silmaril-lean.md) | 9,415 | 51,783 | `2e2fe943` |
| [`TensorLean/TensorLean.proof`](../by-repo/TensorLean__TensorLean.proof.md) | 4,317 | 6,349 | `948dc9e9` |
| [`LionSR/TNLean`](../by-repo/LionSR__TNLean.md) | 4,272 | 4,281 | `350d93c3` |
| [`leochlon/tiny-bayes`](../by-repo/leochlon__tiny-bayes.md) | 2,050 | 4,514 | `c7f2ae61` |
| [`CocoSgt/riemann-hypothesis-lean`](../by-repo/CocoSgt__riemann-hypothesis-lean.md) | 1,581 | 174,793 | `7cbf7a0c` |
| [`Tomodovodoo/Riemann`](../by-repo/Tomodovodoo__Riemann.md) | 1,581 | 174,793 | `3c2640f0` |
| [`homeowmorphism/riemann-hypothesis-original`](../by-repo/homeowmorphism__riemann-hypothesis-original.md) | 1,581 | 174,795 | `dfb571ff` |
| [`lean-dojo/TorchLean`](../by-repo/lean-dojo__TorchLean.md) | 1,363 | 1,464 | `71f513f8` |
| [`LeanPool/lean-pool`](../by-repo/LeanPool__lean-pool.md) | 1,065 | 75,695 | `31d0a617` |
| [`argumentcomputer/ix`](../by-repo/argumentcomputer__ix.md) | 757 | 3,510 | `5cb57613` |
| [`anthropics/fermats-last-theorem`](../by-repo/anthropics__fermats-last-theorem.md) | 724 | 60,478 | `6e837e75` |
| [`brettkoonce/lean4-mlir`](../by-repo/brettkoonce__lean4-mlir.md) | 651 | 660 | `855ff2a5` |
| [`lambdaclass/concrete`](../by-repo/lambdaclass__concrete.md) | 470 | 528 | `9c6d25c7` |
| [`the-omega-institute/trureturing`](../by-repo/the-omega-institute__trureturing.md) | 425 | 31,975 | `2c59c13a` |
| [`mlc-ai/tx-verify`](../by-repo/mlc-ai__tx-verify.md) | 379 | 8,118 | `399dad55` |
| [`isitsolved/lean-receipts`](../by-repo/isitsolved__lean-receipts.md) | 332 | 10,151 | `d7f04300` |
| [`lean-dojo/SymLean`](../by-repo/lean-dojo__SymLean.md) | 322 | 768 | `27d1ee4c` |

## Top Auto-Classified Subareas
| Subarea / Package | Files |
|---|---:|
| `Certificates` | 17,377 |
| `CFSG` | 9,485 |
| `packages` | 9,346 |
| `Silmaril` | 9,302 |
| `SSA` | 9,253 |
| `TNLean` | 4,270 |
| `Development` | 3,147 |
| `DeepGEMM` | 2,086 |
| `FA2` | 1,908 |
| `pythia` | 1,842 |
| `Formalism` | 1,458 |
| `TorchLean` | 1,103 |
| `LeanPool` | 1,065 |
| `targets` | 844 |
| `IxC` | 573 |
| `benchmark-goals` | 499 |
| `tests` | 404 |
| `P2M` | 356 |
| `Theorems` | 356 |
| `D5` | 354 |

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
