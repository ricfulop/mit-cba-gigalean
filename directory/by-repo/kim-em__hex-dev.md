# kim-em/hex-dev

- **Upstream URL:** https://github.com/kim-em/hex-dev
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `5510d40473c0977be38195283ee92fb133e1297f`
- **Formal Proof Files:** `6,460` (out of `40,252` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/kim-em__hex-dev.jsonl.gz` (65.8 KB)
- **Upstream Git Size:** `6.39 GB` | **Stars:** `27` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.35.0` | **Last Pushed:** `2026-12-12T11:43:25Z`
- **Notes:** Development monorepo for Hex: verified computational algebra in Lean 4 (Scott Morrison / Lean FRO).

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo kim-em/hex-dev
python3 scripts/gigalean.py fetch kim-em/hex-dev --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`algebra`](../by-domain/algebra.md) | 4,169 |
| [`combinatorics`](../by-domain/combinatorics.md) | 959 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 951 |
| [`linear-representation`](../by-domain/linear-representation.md) | 180 |
| [`number-theory`](../by-domain/number-theory.md) | 121 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 27 |
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 13 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 11 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 8 |
| [`analysis`](../by-domain/analysis.md) | 5 |
| [`quantum-computation-info`](../by-domain/quantum-computation-info.md) | 4 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 3 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 3 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 2 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 2 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 1 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tensors-ml-gpu` | `experiments` | 864 |
| `combinatorics` | `HexGraphIso` | 850 |
| `algebra` | `conformance` | 769 |
| `algebra` | `bench` | 565 |
| `algebra` | `adapters` | 373 |
| `algebra` | `HexConway` | 216 |
| `algebra` | `HexGroebnerTheory` | 176 |
| `algebra` | `HexRealClosure` | 147 |
| `algebra` | `Root` | 127 |
| `algebra` | `HexPermGroup` | 122 |
| `algebra` | `HexInterval` | 100 |
| `algebra` | `HexIntervalTheory` | 96 |
| `algebra` | `HexGroebner` | 85 |
| `algebra` | `HexManual` | 66 |
| `linear-representation` | `conformance` | 59 |
| `algebra` | `HexSignDet` | 54 |
| `algebra` | `HexGFqTheory` | 52 |
| `algebra` | `experiments` | 45 |
| `algebra` | `HexRCF` | 43 |
| `algebra` | `HexRealRootsTheory` | 42 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Hex.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/Hex.lean)
- `algebra`: [`Hex/BenchOracle/Carriers.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/Hex/BenchOracle/Carriers.lean)
- `algebra`: [`Hex/BenchOracle/Flint.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/Hex/BenchOracle/Flint.lean)
- `algebraic-geometry`: [`HexIntFactor/DivisorEnumeration.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexIntFactor/DivisorEnumeration.lean)
- `algebraic-geometry`: [`HexPolySmith/Divisor.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexPolySmith/Divisor.lean)
- `algebraic-geometry`: [`HexSmith/Divisor.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexSmith/Divisor.lean)
- `analysis`: [`HexDeterminant/CauchyBinet.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexDeterminant/CauchyBinet.lean)
- `analysis`: [`HexDeterminant/Laplace.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexDeterminant/Laplace.lean)
- `analysis`: [`HexRoots/Cauchy.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexRoots/Cauchy.lean)
- `combinatorics`: [`HexBerlekampZassenhaus/Lattice.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexBerlekampZassenhaus/Lattice.lean)
- `combinatorics`: [`HexBerlekampZassenhausTheory/Lattice.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexBerlekampZassenhausTheory/Lattice.lean)
- `combinatorics`: [`HexBerlekampZassenhausTheory/Lattice/CandidateCorrectness.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexBerlekampZassenhausTheory/Lattice/CandidateCorrectness.lean)
- `computer-science-verification`: [`bench/HexRCF/BenchHash.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/bench/HexRCF/BenchHash.lean)
- `formalized-papers-general`: [`Examples/DeterminantKernelProof.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/Examples/DeterminantKernelProof.lean)
- `formalized-papers-general`: [`Examples/FiniteFields.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/Examples/FiniteFields.lean)
- `formalized-papers-general`: [`Examples/Release1.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/Examples/Release1.lean)
- `geometry-topology`: [`HexECPP/Affine.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexECPP/Affine.lean)
- `geometry-topology`: [`HexRootsTheory/RoucheHomotopy.lean`](https://github.com/kim-em/hex-dev/blob/5510d40473c0977be38195283ee92fb133e1297f/HexRootsTheory/RoucheHomotopy.lean)
