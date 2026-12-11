# kim-em/hex-dev

- **Upstream URL:** https://github.com/kim-em/hex-dev
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `0f6d1a338a87d0706c72e68a189d900049c73fba`
- **Formal Proof Files:** `6,107` (out of `39,552` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/kim-em__hex-dev.jsonl.gz` (62.2 KB)
- **Upstream Git Size:** `3.66 GB` | **Stars:** `27` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.35.0-rc3` | **Last Pushed:** `2026-12-11T06:17:45Z`
- **Notes:** Development monorepo for Hex: verified computational algebra in Lean 4 (Scott Morrison / Lean FRO).

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo kim-em/hex-dev
python3 scripts/gigalean.py fetch kim-em/hex-dev --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`algebra`](../by-domain/algebra.md) | 3,851 |
| [`combinatorics`](../by-domain/combinatorics.md) | 959 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 946 |
| [`linear-representation`](../by-domain/linear-representation.md) | 156 |
| [`number-theory`](../by-domain/number-theory.md) | 121 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 27 |
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 13 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 11 |
| [`analysis`](../by-domain/analysis.md) | 5 |
| [`quantum-computation-info`](../by-domain/quantum-computation-info.md) | 4 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 3 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 3 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 3 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 2 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 1 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 1 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `tensors-ml-gpu` | `experiments` | 864 |
| `combinatorics` | `HexGraphIso` | 850 |
| `algebra` | `conformance` | 739 |
| `algebra` | `bench` | 560 |
| `algebra` | `adapters` | 353 |
| `algebra` | `HexConway` | 213 |
| `algebra` | `HexRealClosure` | 145 |
| `algebra` | `HexPermGroup` | 122 |
| `algebra` | `Root` | 118 |
| `algebra` | `HexInterval` | 100 |
| `algebra` | `HexIntervalTheory` | 96 |
| `algebra` | `HexManual` | 64 |
| `algebra` | `HexGroebner` | 62 |
| `linear-representation` | `conformance` | 59 |
| `algebra` | `HexSignDet` | 54 |
| `algebra` | `experiments` | 45 |
| `algebra` | `HexRealRootsTheory` | 42 |
| `algebra` | `HexBerlekampZassenhausTheory` | 41 |
| `algebra` | `HexIntFactor` | 39 |
| `algebra` | `HexRCF` | 39 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Hex.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/Hex.lean)
- `algebra`: [`Hex/BenchOracle/Carriers.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/Hex/BenchOracle/Carriers.lean)
- `algebra`: [`Hex/BenchOracle/Flint.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/Hex/BenchOracle/Flint.lean)
- `algebraic-geometry`: [`HexIntFactor/DivisorEnumeration.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexIntFactor/DivisorEnumeration.lean)
- `algebraic-geometry`: [`HexPolySmith/Divisor.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexPolySmith/Divisor.lean)
- `algebraic-geometry`: [`HexSmith/Divisor.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexSmith/Divisor.lean)
- `analysis`: [`HexDeterminant/CauchyBinet.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexDeterminant/CauchyBinet.lean)
- `analysis`: [`HexDeterminant/Laplace.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexDeterminant/Laplace.lean)
- `analysis`: [`HexRoots/Cauchy.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexRoots/Cauchy.lean)
- `combinatorics`: [`HexBerlekampZassenhaus/Lattice.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexBerlekampZassenhaus/Lattice.lean)
- `combinatorics`: [`HexBerlekampZassenhausTheory/Lattice.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexBerlekampZassenhausTheory/Lattice.lean)
- `combinatorics`: [`HexBerlekampZassenhausTheory/Lattice/CandidateCorrectness.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexBerlekampZassenhausTheory/Lattice/CandidateCorrectness.lean)
- `computer-science-verification`: [`bench/HexRCF/BenchHash.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/bench/HexRCF/BenchHash.lean)
- `formalized-papers-general`: [`Examples/DeterminantKernelProof.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/Examples/DeterminantKernelProof.lean)
- `formalized-papers-general`: [`Examples/FiniteFields.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/Examples/FiniteFields.lean)
- `formalized-papers-general`: [`Examples/Release1.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/Examples/Release1.lean)
- `geometry-topology`: [`HexECPP/Affine.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexECPP/Affine.lean)
- `geometry-topology`: [`HexRootsTheory/RoucheHomotopy.lean`](https://github.com/kim-em/hex-dev/blob/0f6d1a338a87d0706c72e68a189d900049c73fba/HexRootsTheory/RoucheHomotopy.lean)
