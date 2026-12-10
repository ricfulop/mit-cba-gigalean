# vjeux/lean-bench

- **Upstream URL:** https://github.com/vjeux/lean-bench
- **Tier:** [`core-foundation`](../by-tier/core-foundation.md) | **Trust:** `verified_core` (`curated`) | **Proof Assistant:** [`lean4`](../by-assistant/lean4.md)
- **Pinned Commit (`main`):** `05164e870ec2639d46b4e937f2c5a067ac39e1ec`
- **Formal Proof Files:** `907` (out of `1,279` total files; `truncated: false`)
- **Compressed Shard(s):** `index/repos/vjeux__lean-bench.jsonl.gz` (15.1 KB)
- **Upstream Git Size:** `4.24 MB` | **Stars:** `3` | **License:** `Apache-2.0`
- **Lean Toolchain:** `n/a` | **Last Pushed:** `2026-12-08T15:30:25Z`
- **Notes:** Performance benchmark suite for Lean 4 toolchains across 20 Lean programs.

## Agent Commands
```bash
python3 scripts/gigalean.py search "<query>" --repo vjeux/lean-bench
python3 scripts/gigalean.py fetch vjeux/lean-bench --dest .cache/checkouts
```

## Auto-Classified Domains
| Domain | Files |
|---|---:|
| [`algebra`](../by-domain/algebra.md) | 327 |
| [`number-theory`](../by-domain/number-theory.md) | 194 |
| [`tactics-meta-infrastructure`](../by-domain/tactics-meta-infrastructure.md) | 155 |
| [`algebraic-geometry`](../by-domain/algebraic-geometry.md) | 93 |
| [`geometry-topology`](../by-domain/geometry-topology.md) | 53 |
| [`measure-dynamics`](../by-domain/measure-dynamics.md) | 25 |
| [`linear-representation`](../by-domain/linear-representation.md) | 22 |
| [`tensors-ml-gpu`](../by-domain/tensors-ml-gpu.md) | 17 |
| [`quantum-computation-info`](../by-domain/quantum-computation-info.md) | 5 |
| [`theoretical-physics-quantum-gravity`](../by-domain/theoretical-physics-quantum-gravity.md) | 5 |
| [`probability-statistics`](../by-domain/probability-statistics.md) | 4 |
| [`combinatorics`](../by-domain/combinatorics.md) | 3 |
| [`optimization-numerical`](../by-domain/optimization-numerical.md) | 3 |
| [`computer-science-verification`](../by-domain/computer-science-verification.md) | 1 |

## Top Subareas
| Domain | Subarea | Files |
|---|---|---:|
| `algebra` | `mathlib-v4.35.0-module` | 97 |
| `algebra` | `mathlib-v4.36.0-module` | 97 |
| `tactics-meta-infrastructure` | `core` | 54 |
| `number-theory` | `mathlib-v4.35.0-ported` | 44 |
| `number-theory` | `mathlib-v4.36.0` | 44 |
| `number-theory` | `grh` | 44 |
| `algebra` | `mathlib-v4.35.0-ported` | 41 |
| `algebra` | `mathlib-v4.36.0` | 41 |
| `algebra` | `grh` | 41 |
| `tactics-meta-infrastructure` | `mathlib-v4.35.0-ported` | 33 |
| `tactics-meta-infrastructure` | `mathlib-v4.36.0` | 33 |
| `number-theory` | `mathlib-v4.35.0-module` | 31 |
| `number-theory` | `mathlib-v4.36.0-module` | 31 |
| `tactics-meta-infrastructure` | `grh` | 28 |
| `algebraic-geometry` | `mathlib-v4.35.0-ported` | 19 |
| `algebraic-geometry` | `mathlib-v4.36.0` | 19 |
| `algebraic-geometry` | `grh` | 19 |
| `algebraic-geometry` | `mathlib-v4.35.0-module` | 18 |
| `algebraic-geometry` | `mathlib-v4.36.0-module` | 18 |
| `geometry-topology` | `mathlib-v4.35.0-ported` | 11 |

## Sample Module Links (Pinned SHA)

- `algebra`: [`mathlib-v4.35.0-module/bench/Aesop.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/bench/Aesop.lean)
- `algebra`: [`mathlib-v4.35.0-module/bench/MathlibStartup.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/bench/MathlibStartup.lean)
- `algebra`: [`mathlib-v4.35.0-module/bench/MathlibTactics.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/bench/MathlibTactics.lean)
- `algebraic-geometry`: [`mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/AcyclicTests.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/AcyclicTests.lean)
- `algebraic-geometry`: [`mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/BijectiveComparisons.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/BijectiveComparisons.lean)
- `algebraic-geometry`: [`mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/ClosedClasses.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/grh/Lib/Cohomology/Etale/ClosedClasses.lean)
- `combinatorics`: [`mathlib-v4.35.0-ported/grh/Lib/General/NumberTheory/StableLattice.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-ported/grh/Lib/General/NumberTheory/StableLattice.lean)
- `combinatorics`: [`mathlib-v4.36.0/grh/Lib/General/NumberTheory/StableLattice.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.36.0/grh/Lib/General/NumberTheory/StableLattice.lean)
- `combinatorics`: [`mathlib/grh/Lib/General/NumberTheory/StableLattice.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib/grh/Lib/General/NumberTheory/StableLattice.lean)
- `computer-science-verification`: [`core/ParserMacro.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/core/ParserMacro.lean)
- `geometry-topology`: [`mathlib-v4.35.0-module/grh/Lib/Adelic/Cartan/ProjectiveModules.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/grh/Lib/Adelic/Cartan/ProjectiveModules.lean)
- `geometry-topology`: [`mathlib-v4.35.0-module/grh/Lib/Cohomology/Hodge/CupProduct.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/grh/Lib/Cohomology/Hodge/CupProduct.lean)
- `geometry-topology`: [`mathlib-v4.35.0-module/grh/Lib/Cohomology/Hodge/HodgeSite.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/grh/Lib/Cohomology/Hodge/HodgeSite.lean)
- `linear-representation`: [`mathlib-v4.35.0-module/grh/Lib/Adelic/Unitary/SpaceGram.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/grh/Lib/Adelic/Unitary/SpaceGram.lean)
- `linear-representation`: [`mathlib-v4.35.0-module/grh/Lib/General/Geometry/TensorPowers.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/grh/Lib/General/Geometry/TensorPowers.lean)
- `linear-representation`: [`mathlib-v4.35.0-ported/grh/Lib/Adelic/Unitary/SpaceGram.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-ported/grh/Lib/Adelic/Unitary/SpaceGram.lean)
- `measure-dynamics`: [`mathlib-v4.35.0-module/grh/Lib/Adelic/QuotientMeasure/Packing.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/grh/Lib/Adelic/QuotientMeasure/Packing.lean)
- `measure-dynamics`: [`mathlib-v4.35.0-module/grh/Lib/Adelic/QuotientMeasure/PeriodicMean.lean`](https://github.com/vjeux/lean-bench/blob/05164e870ec2639d46b4e937f2c5a067ac39e1ec/mathlib-v4.35.0-module/grh/Lib/Adelic/QuotientMeasure/PeriodicMean.lean)
