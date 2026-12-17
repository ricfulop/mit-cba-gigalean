# kim-em/hex-dev

- **Upstream URL:** https://github.com/kim-em/hex-dev
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `598a91041be27c9b4ac281a906187d76250c0403`
- **Formal Proof Files:** `5,849` (out of `58,146` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/kim-em__hex-dev.jsonl.gz` (62.1 KB)
- **Upstream Git Size:** `6.68 GB` | **Stars:** `26` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.37.0-rc2` | **Last Pushed:** `2026-12-17T06:15:53Z`
- **Notes:** Development monorepo for Hex: verified computational algebra in Lean 4 (Scott Morrison / Lean FRO).

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo kim-em/hex-dev
python3 scripts/gigalean.py fetch kim-em/hex-dev --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`algebra`](../by-domain/algebra.md) | 4,402 |
| [`combinatorics`](../by-domain/combinatorics.md) | 959 |
| [`linear-representation`](../by-domain/linear-representation.md) | 178 |
| [`number-theory`](../by-domain/number-theory.md) | 119 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 103 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 33 |
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 13 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 11 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 8 |
| [`analysis`](../by-domain/analysis.md) | 6 |
| [`quantum-computation-info`](../by-domain/quantum-computation-info.md) | 4 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 3 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 3 |
| [`hardware-circuits-zk`](../by-domain/hardware-circuits-zk.md) | 3 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 2 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 1 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `combinatorics` | `HexGraphIso` | 850 |
| `algebra` | `conformance` | 846 |
| `algebra` | `bench` | 591 |
| `algebra` | `HexRealClosureTheory` | 241 |
| `algebra` | `HexGroebnerTheory` | 223 |
| `algebra` | `HexConway` | 216 |
| `algebra` | `HexRealCoefficients` | 168 |
| `algebra` | `Root` | 146 |
| `algebra` | `HexPermGroup` | 122 |
| `algebra` | `HexRealClosure` | 105 |
| `algebra` | `HexInterval` | 100 |
| `algebra` | `HexGroebner` | 99 |
| `algebra` | `HexIntervalTheory` | 96 |
| `algebra` | `HexManual` | 72 |
| `linear-representation` | `conformance` | 59 |
| `algebra` | `HexGFqTheory` | 52 |
| `algebra` | `HexSignDet` | 52 |
| `algebra` | `HexRCF` | 44 |
| `algebra` | `HexRealRootsTheory` | 42 |
| `algebra` | `HexBerlekampZassenhausTheory` | 41 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Hex.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/Hex.lean)
- `algebra`: [`Hex/BenchOracle/Carriers.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/Hex/BenchOracle/Carriers.lean)
- `algebra`: [`Hex/BenchOracle/Flint.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/Hex/BenchOracle/Flint.lean)
- `algebraic-geometry`: [`HexIntFactor/DivisorEnumeration.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexIntFactor/DivisorEnumeration.lean)
- `algebraic-geometry`: [`HexPolySmith/Divisor.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexPolySmith/Divisor.lean)
- `algebraic-geometry`: [`HexSmith/Divisor.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexSmith/Divisor.lean)
- `analysis`: [`HexCoveringsTheory/Analytic.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexCoveringsTheory/Analytic.lean)
- `analysis`: [`HexDeterminant/CauchyBinet.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexDeterminant/CauchyBinet.lean)
- `analysis`: [`HexDeterminant/Laplace.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexDeterminant/Laplace.lean)
- `combinatorics`: [`HexBerlekampZassenhaus/Lattice.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexBerlekampZassenhaus/Lattice.lean)
- `combinatorics`: [`HexBerlekampZassenhausTheory/Lattice.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexBerlekampZassenhausTheory/Lattice.lean)
- `combinatorics`: [`HexBerlekampZassenhausTheory/Lattice/CandidateCorrectness.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexBerlekampZassenhausTheory/Lattice/CandidateCorrectness.lean)
- `computer-science-verification`: [`bench/HexRCF/BenchHash.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/bench/HexRCF/BenchHash.lean)
- `formalized-papers-general`: [`Examples/DeterminantKernelProof.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/Examples/DeterminantKernelProof.lean)
- `formalized-papers-general`: [`Examples/FiniteFields.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/Examples/FiniteFields.lean)
- `formalized-papers-general`: [`Examples/Release1.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/Examples/Release1.lean)
- `geometry-topology`: [`HexECPP/Affine.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexECPP/Affine.lean)
- `geometry-topology`: [`HexRootsTheory/RoucheHomotopy.lean`](https://github.com/kim-em/hex-dev/blob/598a91041be27c9b4ac281a906187d76250c0403/HexRootsTheory/RoucheHomotopy.lean)
