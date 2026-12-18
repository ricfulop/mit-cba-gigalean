# ethereum/EthLib

- **Upstream URL:** https://github.com/ethereum/EthLib
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`master`):** `f2131a160ef38679906888ecc5ac34cc2a81553d`
- **Formal Proof Files:** `2,594` (out of `41,449` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/ethereum__EthLib.jsonl.gz` (28.1 KB)
- **Upstream Git Size:** `204.52 MB` | **Stars:** `145` | **License:** `CC0-1.0`
- **Lean Toolchain:** `leanprover/lean4:v4.36.0` | **Last Pushed:** `2026-12-18T12:16:00Z`
- **Notes:** Formally verified Ethereum protocol primitives written in Lean 4.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo ethereum/EthLib
python3 scripts/gigalean.py fetch ethereum/EthLib --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 1,382 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 1,122 |
| [`logic-foundations`](../by-domain/logic-foundations.md) | 54 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 22 |
| [`algebra`](../by-domain/algebra.md) | 5 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 3 |
| [`number-theory`](../by-domain/number-theory.md) | 3 |
| [`combinatorics`](../by-domain/combinatorics.md) | 1 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 1 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `computer-science-verification` | `EthLib` | 1,382 |
| `hardware-circuits-zk` | `EthLib` | 1,077 |
| `logic-foundations` | `EthLib` | 54 |
| `hardware-circuits-zk` | `scripts` | 41 |
| `probability-statistics` | `EthLib` | 22 |
| `algebra` | `EthLib` | 4 |
| `number-theory` | `EthLib` | 3 |
| `measure-dynamics` | `EthLib` | 3 |
| `hardware-circuits-zk` | `Root` | 2 |
| `combinatorics` | `EthLib` | 1 |
| `optimization-numerical` | `EthLib` | 1 |
| `algebra` | `scripts` | 1 |
| `hardware-circuits-zk` | `site` | 1 |
| `hardware-circuits-zk` | `tests` | 1 |
| `tensors-ml-gpu` | `tests` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`EthLib/Execution/Proofs/Blocks/SystemCall/HistoryRing.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Proofs/Blocks/SystemCall/HistoryRing.lean)
- `algebra`: [`EthLib/Execution/Proofs/Evm/Precompiles/AltBn128/Group.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Proofs/Evm/Precompiles/AltBn128/Group.lean)
- `algebra`: [`EthLib/Execution/Proofs/Evm/Precompiles/Bls12381/Group.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Proofs/Evm/Precompiles/Bls12381/Group.lean)
- `combinatorics`: [`EthLib/Consensus/Proofs/ShufflePermutation.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Consensus/Proofs/ShufflePermutation.lean)
- `computer-science-verification`: [`EthLib/Base/ByHash.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Base/ByHash.lean)
- `computer-science-verification`: [`EthLib/Base/Proofs/ByHash.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Base/Proofs/ByHash.lean)
- `computer-science-verification`: [`EthLib/Consensus.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Consensus.lean)
- `hardware-circuits-zk`: [`EthLib.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib.lean)
- `hardware-circuits-zk`: [`EthLib/Base.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Base.lean)
- `hardware-circuits-zk`: [`EthLib/Base/Address.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Base/Address.lean)
- `logic-foundations`: [`EthLib/Execution/Proofs/Evm/Logic.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Proofs/Evm/Logic.lean)
- `logic-foundations`: [`EthLib/Execution/Proofs/Evm/Logic/Accounts.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Proofs/Evm/Logic/Accounts.lean)
- `logic-foundations`: [`EthLib/Execution/Proofs/Evm/Logic/Branch.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Proofs/Evm/Logic/Branch.lean)
- `measure-dynamics`: [`EthLib/Execution/Evm/Instructions/ControlFlow.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Evm/Instructions/ControlFlow.lean)
- `measure-dynamics`: [`EthLib/Execution/Evm/Measure.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Evm/Measure.lean)
- `measure-dynamics`: [`EthLib/Execution/Proofs/Evm/Instructions/ControlFlow.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Proofs/Evm/Instructions/ControlFlow.lean)
- `number-theory`: [`EthLib/Execution/Evm/Instructions/Arithmetic.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Evm/Instructions/Arithmetic.lean)
- `number-theory`: [`EthLib/Execution/Proofs/Evm/Instructions/Arithmetic.lean`](https://github.com/ethereum/EthLib/blob/f2131a160ef38679906888ecc5ac34cc2a81553d/EthLib/Execution/Proofs/Evm/Instructions/Arithmetic.lean)
