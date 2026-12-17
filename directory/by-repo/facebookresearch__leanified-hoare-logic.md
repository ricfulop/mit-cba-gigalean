# facebookresearch/leanified-hoare-logic

- **Upstream URL:** https://github.com/facebookresearch/leanified-hoare-logic
- **Tier:** [`community-discovered`](../by-tier/community-discovered.md) | **Trust:** `community` (`github_search`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `1cd8c69c00f9295cbe2bd82861cafbd2684ea480`
- **Formal Proof Files:** `1,384` (out of `1,483` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/facebookresearch__leanified-hoare-logic.jsonl.gz` (13.6 KB)
- **Upstream Git Size:** `2.08 MB` | **Stars:** `54` | **License:** `NOASSERTION`
- **Lean Toolchain:** `leanprover/lean4:v4.35.0` | **Last Pushed:** `2026-12-15T13:51:25Z`
- **Notes:** Auto-discovered via 6-hourly rolling GitHub Lean 4 ecosystem sweep.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo facebookresearch/leanified-hoare-logic
python3 scripts/gigalean.py fetch facebookresearch/leanified-hoare-logic --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 745 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 603 |
| [`number-theory`](../by-domain/number-theory.md) | 21 |
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 12 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 2 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `optimization-numerical` | `tasks` | 396 |
| `computer-science-verification` | `tasks` | 336 |
| `computer-science-verification` | `LHL` | 224 |
| `optimization-numerical` | `LHL` | 199 |
| `computer-science-verification` | `refs` | 85 |
| `computer-science-verification` | `concurrency` | 56 |
| `computer-science-verification` | `grade` | 35 |
| `formalized-papers-general` | `LHL` | 12 |
| `number-theory` | `tasks` | 12 |
| `optimization-numerical` | `refs` | 8 |
| `number-theory` | `LHL` | 6 |
| `computer-science-verification` | `model-proofs` | 4 |
| `computer-science-verification` | `runner` | 4 |
| `number-theory` | `refs` | 3 |
| `logic-foundations` | `LHL` | 2 |
| `computer-science-verification` | `Root` | 1 |
| `tensors-ml-gpu` | `grade` | 1 |

## Sample Module Links (Pinned SHA)

- `computer-science-verification`: [`LHL.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL.lean)
- `computer-science-verification`: [`LHL/Assembly.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Assembly.lean)
- `computer-science-verification`: [`LHL/Assembly/Hoare.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Assembly/Hoare.lean)
- `formalized-papers-general`: [`LHL/Examples/Hoare.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Examples/Hoare.lean)
- `formalized-papers-general`: [`LHL/Examples/HoareLoop.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Examples/HoareLoop.lean)
- `formalized-papers-general`: [`LHL/Examples/HoareMixed.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Examples/HoareMixed.lean)
- `logic-foundations`: [`LHL/Logic/Contracts.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Logic/Contracts.lean)
- `logic-foundations`: [`LHL/Logic/Tables.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Logic/Tables.lean)
- `number-theory`: [`LHL/Bench/Textbook/Collatz.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Bench/Textbook/Collatz.lean)
- `number-theory`: [`LHL/Bench/Textbook/CollatzWf.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Bench/Textbook/CollatzWf.lean)
- `number-theory`: [`LHL/Bench/Textbook/IsPrime.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Bench/Textbook/IsPrime.lean)
- `optimization-numerical`: [`LHL/Bench/Svd.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Bench/Svd.lean)
- `optimization-numerical`: [`LHL/Bench/Svd/ArraysArrayAssertLoopDep.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Bench/Svd/ArraysArrayAssertLoopDep.lean)
- `optimization-numerical`: [`LHL/Bench/Svd/ArraysArrayAssertLoopDepWf.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/LHL/Bench/Svd/ArraysArrayAssertLoopDepWf.lean)
- `tensors-ml-gpu`: [`grade/tests/cases/adv_skip_kernel_tc.lean`](https://github.com/facebookresearch/leanified-hoare-logic/blob/1cd8c69c00f9295cbe2bd82861cafbd2684ea480/grade/tests/cases/adv_skip_kernel_tc.lean)
