# FalkorDB/FalkorDB

- **Upstream URL:** https://github.com/FalkorDB/FalkorDB
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `8b674073b7b82b7947b3924d7b352c785c26043e`
- **Formal Proof Files:** `770` (out of `2,116` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/FalkorDB__FalkorDB.jsonl.gz` (8.8 KB)
- **Upstream Git Size:** `685.75 MB` | **Stars:** `10,594` | **License:** `NOASSERTION`
- **Lean Toolchain:** `n/a` | **Last Pushed:** `2026-12-24T01:12:44Z`
- **Notes:** Production Rust/GraphBLAS graph database with embedded Lean 4 formal verification models (718 .lean files; differentially audited by Diffo).

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo FalkorDB/FalkorDB
python3 scripts/gigalean.py fetch FalkorDB/FalkorDB --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 687 |
| [`combinatorics`](../by-domain/combinatorics.md) | 56 |
| [`linear-representation`](../by-domain/linear-representation.md) | 20 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 3 |
| [`algebra`](../by-domain/algebra.md) | 2 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 1 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `computer-science-verification` | `proofs` | 687 |
| `combinatorics` | `proofs` | 56 |
| `linear-representation` | `proofs` | 20 |
| `hardware-circuits-zk` | `proofs` | 3 |
| `algebra` | `proofs` | 2 |
| `measure-dynamics` | `proofs` | 1 |
| `geometry-topology` | `proofs` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`proofs/ops_aggregate/FalkorAggOps/GroupId.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/ops_aggregate/FalkorAggOps/GroupId.lean)
- `algebra`: [`proofs/redis_layer/RedisLayer/ModuleInit.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/redis_layer/RedisLayer/ModuleInit.lean)
- `combinatorics`: [`proofs/algo_udf/AlgoUdf/Graph.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/algo_udf/AlgoUdf/Graph.lean)
- `combinatorics`: [`proofs/endpoint_index/EndpointGraph.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/endpoint_index/EndpointGraph.lean)
- `combinatorics`: [`proofs/graph_persist/GraphPersist.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/graph_persist/GraphPersist.lean)
- `computer-science-verification`: [`proofs/algo_udf/AlgoUdf.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/algo_udf/AlgoUdf.lean)
- `computer-science-verification`: [`proofs/algo_udf/AlgoUdf/AlgoBfsReg.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/algo_udf/AlgoUdf/AlgoBfsReg.lean)
- `computer-science-verification`: [`proofs/algo_udf/AlgoUdf/AlgoGlue.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/algo_udf/AlgoUdf/AlgoGlue.lean)
- `geometry-topology`: [`proofs/native_index/FalkorNativeIndex/CchMetric.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/native_index/FalkorNativeIndex/CchMetric.lean)
- `hardware-circuits-zk`: [`proofs/cow_btree/FalkorCowBTree/Lookup.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/cow_btree/FalkorCowBTree/Lookup.lean)
- `hardware-circuits-zk`: [`proofs/optimizer_scan/OptimizerScan/IndexPipeline.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/optimizer_scan/OptimizerScan/IndexPipeline.lean)
- `hardware-circuits-zk`: [`proofs/redis_layer/RedisLayer/RelLookup.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/redis_layer/RedisLayer/RelLookup.lean)
- `linear-representation`: [`proofs/versioned_matrix/VersionedMatrix.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/versioned_matrix/VersionedMatrix.lean)
- `linear-representation`: [`proofs/versioned_matrix/VersionedMatrix/CountRows.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/versioned_matrix/VersionedMatrix/CountRows.lean)
- `linear-representation`: [`proofs/versioned_matrix/VersionedMatrix/Cow.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/versioned_matrix/VersionedMatrix/Cow.lean)
- `measure-dynamics`: [`proofs/algo_udf/AlgoUdf/MsfFlow.lean`](https://github.com/FalkorDB/FalkorDB/blob/8b674073b7b82b7947b3924d7b352c785c26043e/proofs/algo_udf/AlgoUdf/MsfFlow.lean)
