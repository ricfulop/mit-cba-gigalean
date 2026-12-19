# Verilean/sparkle

- **Upstream URL:** https://github.com/Verilean/sparkle
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `b50e1bbdd64a9a04795e3b9975c0ee7985616fa5`
- **Formal Proof Files:** `1,396` (out of `2,056` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/Verilean__sparkle.jsonl.gz` (15.6 KB)
- **Upstream Git Size:** `37.87 MB` | **Stars:** `215` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.36.0` | **Last Pushed:** `2026-12-19T05:28:59Z`
- **Notes:** Type-safe, formally verifiable hardware description language (HDL) compiler in Lean 4.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo Verilean/sparkle
python3 scripts/gigalean.py fetch Verilean/sparkle --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 1,016 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 280 |
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 38 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 25 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 20 |
| [`algebra`](../by-domain/algebra.md) | 9 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 3 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 2 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 2 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `hardware-circuits-zk` | `Tests` | 508 |
| `hardware-circuits-zk` | `IP` | 294 |
| `computer-science-verification` | `Tests` | 156 |
| `hardware-circuits-zk` | `Tools` | 122 |
| `computer-science-verification` | `IP` | 91 |
| `hardware-circuits-zk` | `Sparkle` | 57 |
| `formalized-papers-general` | `Examples` | 27 |
| `computer-science-verification` | `Sparkle` | 24 |
| `tensors-ml-gpu` | `Tests` | 19 |
| `formalized-papers-general` | `docs` | 11 |
| `hardware-circuits-zk` | `tutorial-extended` | 11 |
| `tactics-meta-infrastructure` | `IP` | 9 |
| `tactics-meta-infrastructure` | `proofs` | 9 |
| `algebra` | `Tests` | 7 |
| `hardware-circuits-zk` | `docs` | 7 |
| `tactics-meta-infrastructure` | `Tests` | 6 |
| `computer-science-verification` | `notes` | 6 |
| `hardware-circuits-zk` | `fpga` | 5 |
| `hardware-circuits-zk` | `proofs` | 5 |
| `hardware-circuits-zk` | `Root` | 3 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`IP/RV32/Decoder/Fields.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/IP/RV32/Decoder/Fields.lean)
- `algebra`: [`Tests/Drivers/Ed25519FieldHWTestMain.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/Tests/Drivers/Ed25519FieldHWTestMain.lean)
- `algebra`: [`Tests/Drivers/Ed25519FieldTestMain.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/Tests/Drivers/Ed25519FieldTestMain.lean)
- `computer-science-verification`: [`IP/Crypto/AESGCMHW.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/IP/Crypto/AESGCMHW.lean)
- `computer-science-verification`: [`IP/Crypto/AESHW.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/IP/Crypto/AESHW.lean)
- `computer-science-verification`: [`IP/Crypto/BIP32CKDHW.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/IP/Crypto/BIP32CKDHW.lean)
- `formalized-papers-general`: [`Examples/CDC.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/Examples/CDC.lean)
- `formalized-papers-general`: [`Examples/CDC/MultiClockSim.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/Examples/CDC/MultiClockSim.lean)
- `formalized-papers-general`: [`Examples/Counter.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/Examples/Counter.lean)
- `hardware-circuits-zk`: [`IP/Arbiter.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/IP/Arbiter.lean)
- `hardware-circuits-zk`: [`IP/Arbiter/RoundRobin.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/IP/Arbiter/RoundRobin.lean)
- `hardware-circuits-zk`: [`IP/BitNet.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/IP/BitNet.lean)
- `measure-dynamics`: [`Tests/RV32/TestFlow.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/Tests/RV32/TestFlow.lean)
- `measure-dynamics`: [`Tests/RV32/TestFlowMain.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/Tests/RV32/TestFlowMain.lean)
- `optimization-numerical`: [`IP/YOLOv8/Blocks/ConvBnSiLU.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/IP/YOLOv8/Blocks/ConvBnSiLU.lean)
- `optimization-numerical`: [`Tests/SVParser/OptimizeTest.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/Tests/SVParser/OptimizeTest.lean)
- `probability-statistics`: [`IP/Drone/StateEstimator.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/IP/Drone/StateEstimator.lean)
- `probability-statistics`: [`Tests/Compiler/SilentWireRegressionTest.lean`](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/Tests/Compiler/SilentWireRegressionTest.lean)
