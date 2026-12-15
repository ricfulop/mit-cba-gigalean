# kim-em/hex-dev

- **Upstream URL:** https://github.com/kim-em/hex-dev
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `56e5b96e734ad2fb324f1fa4449023d225e89877`
- **Formal Proof Files:** `5,756` (out of `48,189` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/kim-em__hex-dev.jsonl.gz` (61.1 KB)
- **Upstream Git Size:** `6.65 GB` | **Stars:** `26` | **License:** `Apache-2.0`
- **Lean Toolchain:** `leanprover/lean4:v4.37.0-rc2` | **Last Pushed:** `2026-12-15T06:24:29Z`
- **Notes:** Development monorepo for Hex: verified computational algebra in Lean 4 (Scott Morrison / Lean FRO).

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo kim-em/hex-dev
python3 scripts/gigalean.py fetch kim-em/hex-dev --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`algebra`](../by-domain/algebra.md) | 4,318 |
| [`combinatorics`](../by-domain/combinatorics.md) | 959 |
| [`linear-representation`](../by-domain/linear-representation.md) | 178 |
| [`number-theory`](../by-domain/number-theory.md) | 119 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 101 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 27 |
| [`formalized-papers-general`](../by-domain/formalized-papers-general.md) | 13 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 11 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 8 |
| [`analysis`](../by-domain/analysis.md) | 6 |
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
| `combinatorics` | `HexGraphIso` | 850 |
| `algebra` | `conformance` | 791 |
| `algebra` | `bench` | 586 |
| `algebra` | `adapters` | 384 |
| `algebra` | `HexGroebnerTheory` | 220 |
| `algebra` | `HexConway` | 216 |
| `algebra` | `HexRealClosure` | 147 |
| `algebra` | `Root` | 137 |
| `algebra` | `HexPermGroup` | 122 |
| `algebra` | `HexInterval` | 100 |
| `algebra` | `HexIntervalTheory` | 96 |
| `algebra` | `HexGroebner` | 89 |
| `algebra` | `HexManual` | 66 |
| `linear-representation` | `conformance` | 59 |
| `algebra` | `HexSignDet` | 54 |
| `algebra` | `HexGFqTheory` | 52 |
| `algebra` | `HexRCF` | 43 |
| `algebra` | `HexRealRootsTheory` | 42 |
| `algebra` | `HexBerlekampZassenhausTheory` | 41 |
| `algebra` | `HexIntFactor` | 39 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`Hex.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/Hex.lean)
- `algebra`: [`Hex/BenchOracle/Carriers.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/Hex/BenchOracle/Carriers.lean)
- `algebra`: [`Hex/BenchOracle/Flint.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/Hex/BenchOracle/Flint.lean)
- `algebraic-geometry`: [`HexIntFactor/DivisorEnumeration.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexIntFactor/DivisorEnumeration.lean)
- `algebraic-geometry`: [`HexPolySmith/Divisor.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexPolySmith/Divisor.lean)
- `algebraic-geometry`: [`HexSmith/Divisor.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexSmith/Divisor.lean)
- `analysis`: [`HexCoveringsTheory/Analytic.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexCoveringsTheory/Analytic.lean)
- `analysis`: [`HexDeterminant/CauchyBinet.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexDeterminant/CauchyBinet.lean)
- `analysis`: [`HexDeterminant/Laplace.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexDeterminant/Laplace.lean)
- `combinatorics`: [`HexBerlekampZassenhaus/Lattice.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexBerlekampZassenhaus/Lattice.lean)
- `combinatorics`: [`HexBerlekampZassenhausTheory/Lattice.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexBerlekampZassenhausTheory/Lattice.lean)
- `combinatorics`: [`HexBerlekampZassenhausTheory/Lattice/CandidateCorrectness.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexBerlekampZassenhausTheory/Lattice/CandidateCorrectness.lean)
- `computer-science-verification`: [`bench/HexRCF/BenchHash.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/bench/HexRCF/BenchHash.lean)
- `formalized-papers-general`: [`Examples/DeterminantKernelProof.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/Examples/DeterminantKernelProof.lean)
- `formalized-papers-general`: [`Examples/FiniteFields.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/Examples/FiniteFields.lean)
- `formalized-papers-general`: [`Examples/Release1.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/Examples/Release1.lean)
- `geometry-topology`: [`HexECPP/Affine.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexECPP/Affine.lean)
- `geometry-topology`: [`HexRootsTheory/RoucheHomotopy.lean`](https://github.com/kim-em/hex-dev/blob/56e5b96e734ad2fb324f1fa4449023d225e89877/HexRootsTheory/RoucheHomotopy.lean)
