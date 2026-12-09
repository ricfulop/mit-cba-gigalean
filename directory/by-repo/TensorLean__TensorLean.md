# TensorLean/TensorLean

- **Upstream URL:** https://github.com/TensorLean/TensorLean
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `6d255d5dcb2ecf30fdbe3d6a91edb3d5ff33c6a2`
- **Formal Proof Files:** `176` (out of `190` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/TensorLean__TensorLean.jsonl.gz` (2.3 KB)
- **Upstream Git Size:** `3.63 MB` | **Stars:** `285` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.34.1` | **Last Pushed:** `2026-12-08T10:56:23Z`
- **Notes:** Formal verification framework for NVIDIA GPU kernels (FlashAttention, DeepGEMM, PTX) in Lean 4.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo TensorLean/TensorLean
python3 scripts/gigalean.py fetch TensorLean/TensorLean --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 140 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 36 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tactics-meta-infrastructure` | `lean` | 140 |
| `tensors-ml-gpu` | `specs` | 36 |

## Sample Module Links (Pinned SHA)

- `tactics-meta-infrastructure`: [`lean/Frontend.lean`](https://github.com/TensorLean/TensorLean/blob/6d255d5dcb2ecf30fdbe3d6a91edb3d5ff33c6a2/lean/Frontend.lean)
- `tactics-meta-infrastructure`: [`lean/Frontend/Anchors.lean`](https://github.com/TensorLean/TensorLean/blob/6d255d5dcb2ecf30fdbe3d6a91edb3d5ff33c6a2/lean/Frontend/Anchors.lean)
- `tactics-meta-infrastructure`: [`lean/Frontend/AssertedPtx.lean`](https://github.com/TensorLean/TensorLean/blob/6d255d5dcb2ecf30fdbe3d6a91edb3d5ff33c6a2/lean/Frontend/AssertedPtx.lean)
- `tensors-ml-gpu`: [`specs/CUDA/deepgemm/src/deep_gemm/include/deep_gemm/common/types.lean`](https://github.com/TensorLean/TensorLean/blob/6d255d5dcb2ecf30fdbe3d6a91edb3d5ff33c6a2/specs/CUDA/deepgemm/src/deep_gemm/include/deep_gemm/common/types.lean)
- `tensors-ml-gpu`: [`specs/CUDA/deepgemm/src/deep_gemm/include/deep_gemm/epilogue/operators.lean`](https://github.com/TensorLean/TensorLean/blob/6d255d5dcb2ecf30fdbe3d6a91edb3d5ff33c6a2/specs/CUDA/deepgemm/src/deep_gemm/include/deep_gemm/epilogue/operators.lean)
- `tensors-ml-gpu`: [`specs/CUDA/deepgemm/src/deep_gemm/include/deep_gemm/impls/sm100_bf16_gemm.lean`](https://github.com/TensorLean/TensorLean/blob/6d255d5dcb2ecf30fdbe3d6a91edb3d5ff33c6a2/specs/CUDA/deepgemm/src/deep_gemm/include/deep_gemm/impls/sm100_bf16_gemm.lean)
