# vjeux/lean-bench

- **Upstream URL:** https://github.com/vjeux/lean-bench
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `b3618c8c4e6a06ed22f1846b1639bd893a8acdf2`
- **Formal Proof Files:** `741` (out of `1,113` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/vjeux__lean-bench.jsonl.gz` (12.4 KB)
- **Upstream Git Size:** `4.91 MB` | **Stars:** `3` | **License:** `Apache-2.0`
- **Lean Toolchain:** `n/a` | **Last Pushed:** `2026-12-12T12:07:49Z`
- **Notes:** Performance benchmark suite for Lean 4 toolchains across 20 Lean programs.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo vjeux/lean-bench
python3 scripts/gigalean.py fetch vjeux/lean-bench --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`algebra`](../by-domain/algebra.md) | 326 |
| [`number-theory`](../by-domain/number-theory.md) | 150 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 82 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 74 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 42 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 20 |
| [`linear-representation`](../by-domain/linear-representation.md) | 16 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 13 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 4 |
| [`quantum-computation-info`](../by-domain/quantum-computation-info.md) | 4 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 4 |
| [`combinatorics`](../by-domain/combinatorics.md) | 2 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 2 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 2 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `algebra` | `mathlib-v4.35.0-module` | 97 |
| `algebra` | `mathlib-v4.36.0-module` | 97 |
| `number-theory` | `mathlib-v4.35.0-ported` | 44 |
| `number-theory` | `mathlib-v4.36.0` | 44 |
| `algebra` | `mathlib-v4.35.0-ported` | 41 |
| `algebra` | `mathlib-v4.36.0` | 41 |
| `algebra` | `build` | 40 |
| `tactics-meta-infrastructure` | `mathlib-v4.35.0-ported` | 33 |
| `tactics-meta-infrastructure` | `mathlib-v4.36.0` | 33 |
| `number-theory` | `mathlib-v4.35.0-module` | 31 |
| `number-theory` | `mathlib-v4.36.0-module` | 31 |
| `algebraic-geometry` | `mathlib-v4.35.0-ported` | 19 |
| `algebraic-geometry` | `mathlib-v4.36.0` | 19 |
| `algebraic-geometry` | `mathlib-v4.35.0-module` | 18 |
| `algebraic-geometry` | `mathlib-v4.36.0-module` | 18 |
| `geometry-topology` | `mathlib-v4.35.0-ported` | 11 |
| `geometry-topology` | `mathlib-v4.36.0` | 11 |
| `tactics-meta-infrastructure` | `core` | 10 |
| `geometry-topology` | `mathlib-v4.35.0-module` | 10 |
| `geometry-topology` | `mathlib-v4.36.0-module` | 10 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`build/ModulePkg/ModulePkg.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/build/ModulePkg/ModulePkg.lean)
- `algebra`: [`build/ModulePkg/ModulePkg/A0.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/build/ModulePkg/ModulePkg/A0.lean)
- `algebra`: [`build/ModulePkg/ModulePkg/A1.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/build/ModulePkg/ModulePkg/A1.lean)
- `algebraic-geometry`: [`mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/AcyclicTests.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/AcyclicTests.lean)
- `algebraic-geometry`: [`mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/BijectiveComparisons.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/BijectiveComparisons.lean)
- `algebraic-geometry`: [`mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/ClosedClasses.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/ClosedClasses.lean)
- `combinatorics`: [`mathlib-v4.35.0-ported/grh/Lib/General/NumberTheory/StableLattice.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-ported/grh/Lib/General/NumberTheory/StableLattice.lean)
- `combinatorics`: [`mathlib-v4.36.0/grh/Lib/General/NumberTheory/StableLattice.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.36.0/grh/Lib/General/NumberTheory/StableLattice.lean)
- `computer-science-verification`: [`core/BvSat.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/core/BvSat.lean)
- `computer-science-verification`: [`core/ParserMacro.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/core/ParserMacro.lean)
- `geometry-topology`: [`mathlib-v4.35.0-module/grh/Lib/Adelic/Cartan/ProjectiveModules.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-module/grh/Lib/Adelic/Cartan/ProjectiveModules.lean)
- `geometry-topology`: [`mathlib-v4.35.0-module/grh/Lib/Cohomology/Hodge/CupProduct.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-module/grh/Lib/Cohomology/Hodge/CupProduct.lean)
- `geometry-topology`: [`mathlib-v4.35.0-module/grh/Lib/Cohomology/Hodge/HodgeSite.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-module/grh/Lib/Cohomology/Hodge/HodgeSite.lean)
- `linear-representation`: [`mathlib-v4.35.0-module/grh/Lib/Adelic/Unitary/SpaceGram.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-module/grh/Lib/Adelic/Unitary/SpaceGram.lean)
- `linear-representation`: [`mathlib-v4.35.0-module/grh/Lib/General/Geometry/TensorPowers.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-module/grh/Lib/General/Geometry/TensorPowers.lean)
- `linear-representation`: [`mathlib-v4.35.0-ported/grh/Lib/Adelic/Unitary/SpaceGram.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-ported/grh/Lib/Adelic/Unitary/SpaceGram.lean)
- `measure-dynamics`: [`mathlib-v4.35.0-module/grh/Lib/Adelic/QuotientMeasure/Packing.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-module/grh/Lib/Adelic/QuotientMeasure/Packing.lean)
- `measure-dynamics`: [`mathlib-v4.35.0-module/grh/Lib/Adelic/QuotientMeasure/PeriodicMean.lean`](https://github.com/vjeux/lean-bench/blob/b3618c8c4e6a06ed22f1846b1639bd893a8acdf2/mathlib-v4.35.0-module/grh/Lib/Adelic/QuotientMeasure/PeriodicMean.lean)
