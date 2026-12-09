# leanprover/LNSym

- **Upstream URL:** https://github.com/leanprover/LNSym
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e`
- **Formal Proof Files:** `214` (out of `266` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/leanprover__LNSym.jsonl.gz` (2.8 KB)
- **Upstream Git Size:** `488.40 MB` | **Stars:** `131` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.35.0` | **Last Pushed:** `2026-11-29T00:09:47Z`
- **Notes:** AWS / Lean FRO Armv8 native code symbolic simulator and cryptographic binary verifier in Lean 4.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo leanprover/LNSym
python3 scripts/gigalean.py fetch leanprover/LNSym --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 149 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 32 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 22 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 9 |
| [`algebra`](../by-domain/algebra.md) | 1 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `formalized-papers-general` | `Arm` | 66 |
| `formalized-papers-general` | `Proofs` | 33 |
| `tactics-meta-infrastructure` | `Tactics` | 26 |
| `formalized-papers-general` | `Tests` | 19 |
| `computer-science-verification` | `Tests` | 13 |
| `formalized-papers-general` | `Root` | 11 |
| `formalized-papers-general` | `Specs` | 8 |
| `formalized-papers-general` | `Benchmarks` | 7 |
| `tactics-meta-infrastructure` | `Tests` | 6 |
| `tensors-ml-gpu` | `Benchmarks` | 5 |
| `formalized-papers-general` | `Correctness` | 5 |
| `computer-science-verification` | `Proofs` | 5 |
| `computer-science-verification` | `Arm` | 4 |
| `tensors-ml-gpu` | `Proofs` | 2 |
| `tensors-ml-gpu` | `Tests` | 2 |
| `hardware-circuits-zk` | `Arm` | 1 |
| `algebra` | `Proofs` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Proofs/Experiments/VCGen/SHA512Groups.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Proofs/Experiments/VCGen/SHA512Groups.lean)
- `computer-science-verification`: [`Arm/Insts/DPSFP/Crypto_aes.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Arm/Insts/DPSFP/Crypto_aes.lean)
- `computer-science-verification`: [`Arm/Insts/DPSFP/Crypto_four_reg.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Arm/Insts/DPSFP/Crypto_four_reg.lean)
- `computer-science-verification`: [`Arm/Insts/DPSFP/Crypto_three_reg_sha512.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Arm/Insts/DPSFP/Crypto_three_reg_sha512.lean)
- `formalized-papers-general`: [`AWSLCELFTests.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/AWSLCELFTests.lean)
- `formalized-papers-general`: [`Arm.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Arm.lean)
- `formalized-papers-general`: [`Arm/Attr.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Arm/Attr.lean)
- `hardware-circuits-zk`: [`Arm/Insts/DPSFP/Advanced_simd_table_lookup.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Arm/Insts/DPSFP/Advanced_simd_table_lookup.lean)
- `tactics-meta-infrastructure`: [`Tactics/Aggregate.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Tactics/Aggregate.lean)
- `tactics-meta-infrastructure`: [`Tactics/Attr.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Tactics/Attr.lean)
- `tactics-meta-infrastructure`: [`Tactics/BvOmegaBench.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Tactics/BvOmegaBench.lean)
- `tensors-ml-gpu`: [`Benchmarks/SHA512_150_noKernel_noLint.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Benchmarks/SHA512_150_noKernel_noLint.lean)
- `tensors-ml-gpu`: [`Benchmarks/SHA512_225_noKernel_noLint.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Benchmarks/SHA512_225_noKernel_noLint.lean)
- `tensors-ml-gpu`: [`Benchmarks/SHA512_400_noKernel_noLint.lean`](https://github.com/leanprover/LNSym/blob/9dbef107d4ffc5d1e9b0816c5b3f70d97c4de57e/Benchmarks/SHA512_400_noKernel_noLint.lean)
