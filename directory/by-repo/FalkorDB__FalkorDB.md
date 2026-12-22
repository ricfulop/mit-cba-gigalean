# FalkorDB/FalkorDB

- **Upstream URL:** https://github.com/FalkorDB/FalkorDB
- **Tier:** [`systems-hardware-physics`](../by-tier/systems-hardware-physics.md) | **Trust:** `curated` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `18b5429c549170ad5dd7f328676e8d633421aad5`
- **Formal Proof Files:** `733` (out of `2,074` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/FalkorDB__FalkorDB.jsonl.gz` (8.5 KB)
- **Upstream Git Size:** `684.80 MB` | **Stars:** `10,596` | **License:** `NOASSERTION`
- **Lean Toolchain:** `n/a` | **Last Pushed:** `2026-12-22T16:14:40Z`
- **Notes:** Production Rust/GraphBLAS graph database with embedded Lean 4 formal verification models (718 .lean files; differentially audited by Diffo).

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo FalkorDB/FalkorDB
python3 scripts/gigalean.py fetch FalkorDB/FalkorDB --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 655 |
| [`combinatorics`](../by-domain/combinatorics.md) | 52 |
| [`linear-representation`](../by-domain/linear-representation.md) | 19 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 3 |
| [`algebra`](../by-domain/algebra.md) | 2 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 1 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `computer-science-verification` | `proofs` | 655 |
| `combinatorics` | `proofs` | 52 |
| `linear-representation` | `proofs` | 19 |
| `hardware-circuits-zk` | `proofs` | 3 |
| `algebra` | `proofs` | 2 |
| `measure-dynamics` | `proofs` | 1 |
| `geometry-topology` | `proofs` | 1 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`proofs/ops_aggregate/FalkorAggOps/GroupId.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/ops_aggregate/FalkorAggOps/GroupId.lean)
- `algebra`: [`proofs/redis_layer/RedisLayer/ModuleInit.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/redis_layer/RedisLayer/ModuleInit.lean)
- `combinatorics`: [`proofs/algo_udf/AlgoUdf/Graph.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/algo_udf/AlgoUdf/Graph.lean)
- `combinatorics`: [`proofs/endpoint_index/EndpointGraph.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/endpoint_index/EndpointGraph.lean)
- `combinatorics`: [`proofs/graph_persist/GraphPersist.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/graph_persist/GraphPersist.lean)
- `computer-science-verification`: [`proofs/algo_udf/AlgoUdf.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/algo_udf/AlgoUdf.lean)
- `computer-science-verification`: [`proofs/algo_udf/AlgoUdf/AlgoBfsReg.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/algo_udf/AlgoUdf/AlgoBfsReg.lean)
- `computer-science-verification`: [`proofs/algo_udf/AlgoUdf/AlgoGlue.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/algo_udf/AlgoUdf/AlgoGlue.lean)
- `geometry-topology`: [`proofs/native_index/FalkorNativeIndex/CchMetric.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/native_index/FalkorNativeIndex/CchMetric.lean)
- `hardware-circuits-zk`: [`proofs/cow_btree/FalkorCowBTree/Lookup.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/cow_btree/FalkorCowBTree/Lookup.lean)
- `hardware-circuits-zk`: [`proofs/optimizer_scan/OptimizerScan/IndexPipeline.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/optimizer_scan/OptimizerScan/IndexPipeline.lean)
- `hardware-circuits-zk`: [`proofs/redis_layer/RedisLayer/RelLookup.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/redis_layer/RedisLayer/RelLookup.lean)
- `linear-representation`: [`proofs/versioned_matrix/VersionedMatrix.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/versioned_matrix/VersionedMatrix.lean)
- `linear-representation`: [`proofs/versioned_matrix/VersionedMatrix/CountRows.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/versioned_matrix/VersionedMatrix/CountRows.lean)
- `linear-representation`: [`proofs/versioned_matrix/VersionedMatrix/Cow.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/versioned_matrix/VersionedMatrix/Cow.lean)
- `measure-dynamics`: [`proofs/algo_udf/AlgoUdf/MsfFlow.lean`](https://github.com/FalkorDB/FalkorDB/blob/18b5429c549170ad5dd7f328676e8d633421aad5/proofs/algo_udf/AlgoUdf/MsfFlow.lean)
