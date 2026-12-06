# MIT CBA GigaLean Repository

**A continually auto-updated, auto-classified, agent-searchable megarepo and 3-layer RLM–CLM inference substrate linking the global Lean 4 & formal proof ecosystem.**

> **Last Sync:** `2026-12-06T22:09:58Z` · **Tracked Repositories:** `78` · **Auto-Classified Domains:** `22` · **Search Index:** `6.82 MB` (`754x` smaller than Lean 4 upstream git history)

---

## Live Corpus Totals

| Headline Metric | Exact Count | Delta (Prev Sync) | Notes |
|---|---:|---:|---|
| **Lean 4 `.lean` Files** | **402,049** | `+250` | Across 74 Lean 4 repositories (`truncated: false`) |
| **Grand Total Formal Proof Files** | **412,896** | `+250` | Lean 4 + Isabelle AFP + Rocq MathComp + Metamath |
| **Tracked Repositories** | **78** | `+1` | Incl. 42 `google-deepmind/formal-papers-*` period archives |
| **Distinct Formalized Papers** | **25,259** | `0` | Plus **1,043** Isabelle AFP entries |
| **MIT CBA Lean 4 Files** | **276** | — | [`ricfulop/fuzzy-null-cone-gravity`](directory/by-repo/ricfulop__fuzzy-null-cone-gravity.md) |
| **PaperLib `@[megatheorem]` Axioms** | **588** | `0` | `701` corollary files tagged |
| **All Repository Files (Any Ext.)** | **712,971** | — | Untruncated `git ls-tree` across all linked heads |
| **Upstream Source Mirror Footprint** | **5.02 GB** (Lean 4) | — | **17.83 GB** all 77 repos; compressed index is **6.82 MB** |

## MIT CBA Original Formalizations

- **[`ricfulop/fuzzy-null-cone-gravity`](https://github.com/ricfulop/fuzzy-null-cone-gravity)** (`276` `.lean` files · `MIT` · `head` `1dcaa9a66d` · toolchain `Lean 4`) — Fuzzy-sphere completion of algebraic null-cone quantum gravity: APS PRD manuscript, 50 kernel-verified Lean 4.36.0 theorems, and reproducible numerical verification ([directory](directory/by-repo/ricfulop__fuzzy-null-cone-gravity.md))
  - Modules: Paper 1: Null-Cone UV Completion (6), Exploratory: wave15_audit_x15b_one_loop (5), Exploratory: wave25_XC1_P4_global_base_audit (3), Exploratory: wave14_gate2_1loop_dispersion_closure (2), Exploratory: wave15_track15b_ir_matched_1loop_graviton (2), Exploratory: wave21_track21e_conditional_dark_stress_bridge (2), Exploratory: wave21_track21f_dark_entropy_nonphantom (2), Exploratory: wave21_track21g_discriminating_island_observable_map (2)
- **[`ricfulop/mit-cba-gigalean-corpus`](https://github.com/ricfulop/mit-cba-gigalean-corpus)** (`0` `.lean` files · `MIT` · `head` `3109931272` · toolchain `Lean 4`) — GitHub LFS Lean 4 source archive (.tar.gz bundles per repo) for MIT CBA GigaLean — auto-synced every 6h and pull-mirrored to CBA Forgejo ([directory](directory/by-repo/ricfulop__mit-cba-gigalean-corpus.md))

## Three-Layer RLM–CLM Architecture & Technical Paper

1. **Layer 1 — Continually Auto-Updated Index & Optional Forgejo Source Mirror:** Blobless partial-clone crawler + deterministic `mtime=0` per-repo `.jsonl.gz` shards + multi-signal domain autoclassifier + `api/*.json`.
2. **Layer 2 — RLM Inference REPL (`gigalean/rlm_env.py`):** Exposes `search()`, `papers()`, `domain_slice()`, `read_decls()`, `imports()`, and `megatheorems()` for Recursive Language Models (narrow with FTS5/metadata first; invoke recursive sub-calls only on verified candidate modules).
3. **Layer 3 — CLM Verified Persistence & Retraction (`gigalean/clm_bridge.py`):** Stores Lean-verified cross-repo bridges pinned to exact upstream SHAs and cascades retractions cleanly whenever upstream repos or `@[megatheorem]` statuses shift.

- **Technical Paper:** [paper/gigalean_paper.tex](paper/gigalean_paper.tex) | [paper/gigalean_paper.pdf](paper/gigalean_paper.pdf)
- **Agent Guide & Single-Fetch Discovery:** [AGENTS.md](AGENTS.md) · [llms.txt](llms.txt) · [Interactive Web Search UI](docs/index.html)

## Auto-Classified Domain Directory

Browse the full taxonomy in [`directory/`](directory/README.md) or query via `python3 scripts/gigalean.py search "<query>" --domain <slug>`.

| Domain | Formal Files | Share | Repos | Directory |
|---|---:|---:|---:|---|
| [Formalized Research Papers (General / Multi-Domain)](directory/by-domain/formalized-papers-general.md) (`formalized-papers-general`) | 178,591 | 43.25% | 46 | [`by-domain/formalized-papers-general.md`](directory/by-domain/formalized-papers-general.md) |
| [Analysis & PDEs](directory/by-domain/analysis.md) (`analysis`) | 36,527 | 8.85% | 36 | [`by-domain/analysis.md`](directory/by-domain/analysis.md) |
| [Algebra, Rings, Groups & Fields](directory/by-domain/algebra.md) (`algebra`) | 33,933 | 8.22% | 38 | [`by-domain/algebra.md`](directory/by-domain/algebra.md) |
| [Geometry & Topology](directory/by-domain/geometry-topology.md) (`geometry-topology`) | 25,818 | 6.25% | 33 | [`by-domain/geometry-topology.md`](directory/by-domain/geometry-topology.md) |
| [Number Theory](directory/by-domain/number-theory.md) (`number-theory`) | 18,237 | 4.42% | 41 | [`by-domain/number-theory.md`](directory/by-domain/number-theory.md) |
| [Computer Science, Complexity & Verification](directory/by-domain/computer-science-verification.md) (`computer-science-verification`) | 18,177 | 4.40% | 27 | [`by-domain/computer-science-verification.md`](directory/by-domain/computer-science-verification.md) |
| [Probability & Statistics](directory/by-domain/probability-statistics.md) (`probability-statistics`) | 17,362 | 4.20% | 32 | [`by-domain/probability-statistics.md`](directory/by-domain/probability-statistics.md) |
| [Combinatorics & Graph Theory](directory/by-domain/combinatorics.md) (`combinatorics`) | 16,919 | 4.10% | 33 | [`by-domain/combinatorics.md`](directory/by-domain/combinatorics.md) |
| [Linear Algebra & Representation Theory](directory/by-domain/linear-representation.md) (`linear-representation`) | 13,610 | 3.30% | 36 | [`by-domain/linear-representation.md`](directory/by-domain/linear-representation.md) |
| [Optimization & Numerical Analysis](directory/by-domain/optimization-numerical.md) (`optimization-numerical`) | 9,126 | 2.21% | 32 | [`by-domain/optimization-numerical.md`](directory/by-domain/optimization-numerical.md) |
| [Measure Theory & Dynamical Systems](directory/by-domain/measure-dynamics.md) (`measure-dynamics`) | 8,070 | 1.95% | 32 | [`by-domain/measure-dynamics.md`](directory/by-domain/measure-dynamics.md) |
| [Algebraic Geometry & Commutative Algebra](directory/by-domain/algebraic-geometry.md) (`algebraic-geometry`) | 7,983 | 1.93% | 26 | [`by-domain/algebraic-geometry.md`](directory/by-domain/algebraic-geometry.md) |
| [Isabelle/HOL Archive of Formal Proofs](directory/by-domain/isabelle-afp.md) (`isabelle-afp`) | 7,006 | 1.70% | 1 | [`by-domain/isabelle-afp.md`](directory/by-domain/isabelle-afp.md) |
| [Category Theory & Homological Algebra](directory/by-domain/category-theory.md) (`category-theory`) | 4,986 | 1.21% | 27 | [`by-domain/category-theory.md`](directory/by-domain/category-theory.md) |
| [Information Theory & Game Theory](directory/by-domain/information-game-theory.md) (`information-game-theory`) | 4,299 | 1.04% | 27 | [`by-domain/information-game-theory.md`](directory/by-domain/information-game-theory.md) |
| [Tactics, Meta-Programming & Core Infrastructure](directory/by-domain/tactics-meta-infrastructure.md) (`tactics-meta-infrastructure`) | 3,751 | 0.91% | 13 | [`by-domain/tactics-meta-infrastructure.md`](directory/by-domain/tactics-meta-infrastructure.md) |
| [Theoretical Physics & Quantum Gravity](directory/by-domain/theoretical-physics-quantum-gravity.md) (`theoretical-physics-quantum-gravity`) | 3,736 | 0.90% | 29 | [`by-domain/theoretical-physics-quantum-gravity.md`](directory/by-domain/theoretical-physics-quantum-gravity.md) |
| [Logic, Set Theory & Model Theory](directory/by-domain/logic-foundations.md) (`logic-foundations`) | 3,546 | 0.86% | 26 | [`by-domain/logic-foundations.md`](directory/by-domain/logic-foundations.md) |
| [Open Mathematical Conjectures](directory/by-domain/open-conjectures.md) (`open-conjectures`) | 771 | 0.19% | 3 | [`by-domain/open-conjectures.md`](directory/by-domain/open-conjectures.md) |
| [AI Provers, Autoformalization & Benchmarks](directory/by-domain/ai-provers-benchmarks.md) (`ai-provers-benchmarks`) | 402 | 0.10% | 5 | [`by-domain/ai-provers-benchmarks.md`](directory/by-domain/ai-provers-benchmarks.md) |
| [Rocq / Coq Mathematical Components](directory/by-domain/rocq-mathcomp.md) (`rocq-mathcomp`) | 38 | 0.01% | 1 | [`by-domain/rocq-mathcomp.md`](directory/by-domain/rocq-mathcomp.md) |
| [Metamath Formal Database](directory/by-domain/metamath-foundations.md) (`metamath-foundations`) | 8 | 0.00% | 1 | [`by-domain/metamath-foundations.md`](directory/by-domain/metamath-foundations.md) |

**Classification signals:** `namespace` = `169,809` · `keyword` = `53,239` · `repo_prior` = `189,848`

## Linked Repositories by Tier

### MIT CBA Original Formalizations (2 repos · 276 formal files)

| Repository | Assistant | Formal Files | Papers | Primary Domain | Pinned Head | Directory |
|---|---|---:|---:|---|---|---|
| [`ricfulop/fuzzy-null-cone-gravity`](https://github.com/ricfulop/fuzzy-null-cone-gravity) | `lean4` | 276 | 252 | `theoretical-physics-quantum-gravity` | [`1dcaa9a6`](https://github.com/ricfulop/fuzzy-null-cone-gravity/tree/1dcaa9a66d27dddeccf051bb9dc58b0efc1e0bbb) | [`card`](directory/by-repo/ricfulop__fuzzy-null-cone-gravity.md) |
| [`ricfulop/mit-cba-gigalean-corpus`](https://github.com/ricfulop/mit-cba-gigalean-corpus) | `lean4` | 0 | — | `theoretical-physics-quantum-gravity` | [`31099312`](https://github.com/ricfulop/mit-cba-gigalean-corpus/tree/3109931272d171803ed325d7ca5e12d6b24a80a1) | [`card`](directory/by-repo/ricfulop__mit-cba-gigalean-corpus.md) |

### Core Lean 4 Foundations & AI-Scale Libraries (9 repos · 175,147 formal files)

| Repository | Assistant | Formal Files | Papers | Primary Domain | Pinned Head | Directory |
|---|---|---:|---:|---|---|---|
| [`google-deepmind/formal-papers`](https://github.com/google-deepmind/formal-papers) | `lean4` | 84,024 | — | `analysis` | [`91adefe6`](https://github.com/google-deepmind/formal-papers/tree/91adefe6461210c45db016e24d90cbff62062886) | [`card`](directory/by-repo/google-deepmind__formal-papers.md) |
| [`TauCetiProject/TauCeti`](https://github.com/TauCetiProject/TauCeti) | `lean4` | 61,348 | — | `algebra` | [`c1b405a5`](https://github.com/TauCetiProject/TauCeti/tree/c1b405a572ca8a5533de0e2396d51c61330b9871) | [`card`](directory/by-repo/TauCetiProject__TauCeti.md) |
| [`cslib-community/cslib-frontier`](https://github.com/cslib-community/cslib-frontier) | `lean4` | 18,443 | — | `computer-science-verification` | [`ddc67db7`](https://github.com/cslib-community/cslib-frontier/tree/ddc67db79f9321d143f0a44f576cbfe1c1fb977f) | [`card`](directory/by-repo/cslib-community__cslib-frontier.md) |
| [`leanprover-community/mathlib4`](https://github.com/leanprover-community/mathlib4) | `lean4` | 9,374 | — | `algebra` | [`e47bb543`](https://github.com/leanprover-community/mathlib4/tree/e47bb54395afdff63598e17ec9949c29f2c26a0d) | [`card`](directory/by-repo/leanprover-community__mathlib4.md) |
| [`TauCetiProject/TauCetiRoadmap`](https://github.com/TauCetiProject/TauCetiRoadmap) | `lean4` | 1,059 | — | `formalized-papers-general` | [`30890deb`](https://github.com/TauCetiProject/TauCetiRoadmap/tree/30890deb7caa242bb487de665af0ec55803b7474) | [`card`](directory/by-repo/TauCetiProject__TauCetiRoadmap.md) |
| [`leanprover/cslib`](https://github.com/leanprover/cslib) | `lean4` | 380 | — | `computer-science-verification` | [`63e8565c`](https://github.com/leanprover/cslib/tree/63e8565ceb0f89a64f8323371b8d014c39eadd7a) | [`card`](directory/by-repo/leanprover__cslib.md) |
| [`leanprover-community/batteries`](https://github.com/leanprover-community/batteries) | `lean4` | 285 | — | `tactics-meta-infrastructure` | [`647da92a`](https://github.com/leanprover-community/batteries/tree/647da92a5d4481809bf0f1d3fbe6165a219efbe2) | [`card`](directory/by-repo/leanprover-community__batteries.md) |
| [`TauCetiProject/TauCetiRoadmapJobs`](https://github.com/TauCetiProject/TauCetiRoadmapJobs) | `lean4` | 234 | — | `formalized-papers-general` | [`3b8dbd5a`](https://github.com/TauCetiProject/TauCetiRoadmapJobs/tree/3b8dbd5ad2a92f370ba05a2ed2ad7f949fd4e273) | [`card`](directory/by-repo/TauCetiProject__TauCetiRoadmapJobs.md) |
| [`mathlib-initiative/formalization.yaml`](https://github.com/mathlib-initiative/formalization.yaml) | `lean4` | 0 | — | `tactics-meta-infrastructure` | [`99c678e5`](https://github.com/mathlib-initiative/formalization.yaml/tree/99c678e569c7c4c0772db297c5ddd5e4c9b6322e) | [`card`](directory/by-repo/mathlib-initiative__formalization.yaml.md) |

### Formalized Research Papers Archives (43 repos · 213,326 formal files)

| Repository | Assistant | Formal Files | Papers | Primary Domain | Pinned Head | Directory |
|---|---|---:|---:|---|---|---|
| [`google-deepmind/formal-papers-2026`](https://github.com/google-deepmind/formal-papers-2026) | `lean4` | 42,092 | 4,913 | `formalized-papers-general` | [`8cd73cea`](https://github.com/google-deepmind/formal-papers-2026/tree/8cd73ceae7ea5b64c09aafdc37ce69971b5175cc) | [`card`](directory/by-repo/google-deepmind__formal-papers-2026.md) |
| [`google-deepmind/formal-papers-2025`](https://github.com/google-deepmind/formal-papers-2025) | `lean4` | 36,817 | 4,264 | `formalized-papers-general` | [`9723d7c6`](https://github.com/google-deepmind/formal-papers-2025/tree/9723d7c647bd42b3c8f451f3913d535195da94a2) | [`card`](directory/by-repo/google-deepmind__formal-papers-2025.md) |
| [`google-deepmind/formal-papers-2024`](https://github.com/google-deepmind/formal-papers-2024) | `lean4` | 35,021 | 4,111 | `formalized-papers-general` | [`f5424021`](https://github.com/google-deepmind/formal-papers-2024/tree/f54240219dccbd2a3aeddb0ced92be0e4e48a41e) | [`card`](directory/by-repo/google-deepmind__formal-papers-2024.md) |
| [`google-deepmind/formal-papers-2023`](https://github.com/google-deepmind/formal-papers-2023) | `lean4` | 30,777 | 3,601 | `formalized-papers-general` | [`1e4c7d23`](https://github.com/google-deepmind/formal-papers-2023/tree/1e4c7d23e361139bdff36f2cbcafacf8fba34ad2) | [`card`](directory/by-repo/google-deepmind__formal-papers-2023.md) |
| [`google-deepmind/formal-papers-2022`](https://github.com/google-deepmind/formal-papers-2022) | `lean4` | 26,442 | 3,098 | `formalized-papers-general` | [`52d0e0da`](https://github.com/google-deepmind/formal-papers-2022/tree/52d0e0da7256318b16298f175e93b54a529e2bbd) | [`card`](directory/by-repo/google-deepmind__formal-papers-2022.md) |
| [`google-deepmind/formal-papers-2021`](https://github.com/google-deepmind/formal-papers-2021) | `lean4` | 24,016 | 2,789 | `formalized-papers-general` | [`d4ca9d07`](https://github.com/google-deepmind/formal-papers-2021/tree/d4ca9d07245d647a7eda14468002f2cd8b870042) | [`card`](directory/by-repo/google-deepmind__formal-papers-2021.md) |
| [`google-deepmind/formal-papers-2020`](https://github.com/google-deepmind/formal-papers-2020) | `lean4` | 5,681 | 710 | `formalized-papers-general` | [`342492a2`](https://github.com/google-deepmind/formal-papers-2020/tree/342492a20651e670a8f1390efded7cc0f9f37a10) | [`card`](directory/by-repo/google-deepmind__formal-papers-2020.md) |
| [`google-deepmind/formal-papers-2019`](https://github.com/google-deepmind/formal-papers-2019) | `lean4` | 2,579 | 308 | `formalized-papers-general` | [`9274a67c`](https://github.com/google-deepmind/formal-papers-2019/tree/9274a67ceb38922703dd3db367e7e84302c83026) | [`card`](directory/by-repo/google-deepmind__formal-papers-2019.md) |
| [`google-deepmind/formal-papers-2018`](https://github.com/google-deepmind/formal-papers-2018) | `lean4` | 1,790 | 214 | `formalized-papers-general` | [`f049b067`](https://github.com/google-deepmind/formal-papers-2018/tree/f049b067bc61c28892c6aa83ca78c45e88ed4389) | [`card`](directory/by-repo/google-deepmind__formal-papers-2018.md) |
| [`google-deepmind/formal-papers-2017`](https://github.com/google-deepmind/formal-papers-2017) | `lean4` | 1,194 | 149 | `formalized-papers-general` | [`694903d8`](https://github.com/google-deepmind/formal-papers-2017/tree/694903d867ac6dd71a1f6e1deead8a460dfb68af) | [`card`](directory/by-repo/google-deepmind__formal-papers-2017.md) |
| [`google-deepmind/formal-papers-2015`](https://github.com/google-deepmind/formal-papers-2015) | `lean4` | 1,107 | 141 | `formalized-papers-general` | [`86526e0c`](https://github.com/google-deepmind/formal-papers-2015/tree/86526e0c537b5df6b755a4ef734b7e76619cf309) | [`card`](directory/by-repo/google-deepmind__formal-papers-2015.md) |
| [`google-deepmind/formal-papers-2014`](https://github.com/google-deepmind/formal-papers-2014) | `lean4` | 1,012 | 125 | `formalized-papers-general` | [`ebc9ccaf`](https://github.com/google-deepmind/formal-papers-2014/tree/ebc9ccaf8547b33b47219f47a4171d6a061847c5) | [`card`](directory/by-repo/google-deepmind__formal-papers-2014.md) |
| [`google-deepmind/formal-papers-2016`](https://github.com/google-deepmind/formal-papers-2016) | `lean4` | 955 | 121 | `formalized-papers-general` | [`3d3df5b7`](https://github.com/google-deepmind/formal-papers-2016/tree/3d3df5b702825f17f4224e2964643138b20abd8e) | [`card`](directory/by-repo/google-deepmind__formal-papers-2016.md) |
| [`google-deepmind/formal-papers-2012`](https://github.com/google-deepmind/formal-papers-2012) | `lean4` | 727 | 102 | `formalized-papers-general` | [`8fd37c9a`](https://github.com/google-deepmind/formal-papers-2012/tree/8fd37c9adafdec579e1d0cce4bcc3e158d14b907) | [`card`](directory/by-repo/google-deepmind__formal-papers-2012.md) |
| [`google-deepmind/formal-papers-2013`](https://github.com/google-deepmind/formal-papers-2013) | `lean4` | 722 | 109 | `formalized-papers-general` | [`550824a9`](https://github.com/google-deepmind/formal-papers-2013/tree/550824a976dc26769b432fc5d66efff5976c7eb6) | [`card`](directory/by-repo/google-deepmind__formal-papers-2013.md) |
| [`google-deepmind/formal-papers-2010`](https://github.com/google-deepmind/formal-papers-2010) | `lean4` | 658 | 73 | `formalized-papers-general` | [`fce07941`](https://github.com/google-deepmind/formal-papers-2010/tree/fce07941ab404b8455757e9f1cc73bd5e43565b3) | [`card`](directory/by-repo/google-deepmind__formal-papers-2010.md) |
| [`google-deepmind/formal-papers-2009`](https://github.com/google-deepmind/formal-papers-2009) | `lean4` | 489 | 61 | `formalized-papers-general` | [`98439247`](https://github.com/google-deepmind/formal-papers-2009/tree/984392471057eaae920a53ee1d17efe5a0e58224) | [`card`](directory/by-repo/google-deepmind__formal-papers-2009.md) |
| [`google-deepmind/formal-papers-2011`](https://github.com/google-deepmind/formal-papers-2011) | `lean4` | 454 | 59 | `formalized-papers-general` | [`21319a76`](https://github.com/google-deepmind/formal-papers-2011/tree/21319a761c2cd4756ca2b5c301849058c6bc8737) | [`card`](directory/by-repo/google-deepmind__formal-papers-2011.md) |
| [`AxiomMath/AreaLaw2D`](https://github.com/AxiomMath/AreaLaw2D) | `lean4` | 335 | 1 | `theoretical-physics-quantum-gravity` | [`7768136b`](https://github.com/AxiomMath/AreaLaw2D/tree/7768136b2e90d736e5de25a6d857b2ea4fdea7b2) | [`card`](directory/by-repo/AxiomMath__AreaLaw2D.md) |
| [`google-deepmind/formal-papers-2008`](https://github.com/google-deepmind/formal-papers-2008) | `lean4` | 314 | 43 | `formalized-papers-general` | [`f350ee08`](https://github.com/google-deepmind/formal-papers-2008/tree/f350ee0841943bc3517626f0c3b6fc75730b0f26) | [`card`](directory/by-repo/google-deepmind__formal-papers-2008.md) |
| [`google-deepmind/formal-papers-2007`](https://github.com/google-deepmind/formal-papers-2007) | `lean4` | 20 | 3 | `formalized-papers-general` | [`e2df9586`](https://github.com/google-deepmind/formal-papers-2007/tree/e2df9586ada391360da4a14ac17f3db7b861f13e) | [`card`](directory/by-repo/google-deepmind__formal-papers-2007.md) |
| [`google-deepmind/formal-papers-2001`](https://github.com/google-deepmind/formal-papers-2001) | `lean4` | 17 | 1 | `linear-representation` | [`3ee79061`](https://github.com/google-deepmind/formal-papers-2001/tree/3ee79061ba12c2bb12830076bc77b23c5e0c3fdb) | [`card`](directory/by-repo/google-deepmind__formal-papers-2001.md) |
| [`google-deepmind/formal-papers-2006`](https://github.com/google-deepmind/formal-papers-2006) | `lean4` | 15 | 2 | `formalized-papers-general` | [`757af3fa`](https://github.com/google-deepmind/formal-papers-2006/tree/757af3fad4131864cc573886de10914df312bbda) | [`card`](directory/by-repo/google-deepmind__formal-papers-2006.md) |
| [`google-deepmind/formal-papers-2005`](https://github.com/google-deepmind/formal-papers-2005) | `lean4` | 13 | 2 | `formalized-papers-general` | [`652a0aa3`](https://github.com/google-deepmind/formal-papers-2005/tree/652a0aa3789797ea6e9a5fe0b15efe837a1cb026) | [`card`](directory/by-repo/google-deepmind__formal-papers-2005.md) |
| [`google-deepmind/formal-papers-2004`](https://github.com/google-deepmind/formal-papers-2004) | `lean4` | 12 | 2 | `formalized-papers-general` | [`7e49e8b8`](https://github.com/google-deepmind/formal-papers-2004/tree/7e49e8b85c697f4a34af3ca8995153abd9ec0f49) | [`card`](directory/by-repo/google-deepmind__formal-papers-2004.md) |
| [`google-deepmind/formal-papers-2000`](https://github.com/google-deepmind/formal-papers-2000) | `lean4` | 11 | 2 | `formalized-papers-general` | [`73e6f75e`](https://github.com/google-deepmind/formal-papers-2000/tree/73e6f75e0a15d451610945b21d6dfc7932efaa57) | [`card`](directory/by-repo/google-deepmind__formal-papers-2000.md) |
| [`google-deepmind/formal-papers-1990s`](https://github.com/google-deepmind/formal-papers-1990s) | `lean4` | 9 | — | `formalized-papers-general` | [`b7d574de`](https://github.com/google-deepmind/formal-papers-1990s/tree/b7d574de39a34abc00f1770daaf1a3cda42aa588) | [`card`](directory/by-repo/google-deepmind__formal-papers-1990s.md) |
| [`google-deepmind/formal-papers-2002`](https://github.com/google-deepmind/formal-papers-2002) | `lean4` | 9 | 2 | `formalized-papers-general` | [`d094cce4`](https://github.com/google-deepmind/formal-papers-2002/tree/d094cce4294edbe082ba961c4bfffc83d34253d4) | [`card`](directory/by-repo/google-deepmind__formal-papers-2002.md) |
| [`google-deepmind/formal-papers-1980s`](https://github.com/google-deepmind/formal-papers-1980s) | `lean4` | 8 | — | `formalized-papers-general` | [`b1afa630`](https://github.com/google-deepmind/formal-papers-1980s/tree/b1afa63019f3e5dfa6d504b8027203fa4c617967) | [`card`](directory/by-repo/google-deepmind__formal-papers-1980s.md) |
| [`google-deepmind/formal-papers-1940s`](https://github.com/google-deepmind/formal-papers-1940s) | `lean4` | 5 | — | `measure-dynamics` | [`6a915694`](https://github.com/google-deepmind/formal-papers-1940s/tree/6a915694333b15777301311d60ef9cdfc3259baf) | [`card`](directory/by-repo/google-deepmind__formal-papers-1940s.md) |
| [`google-deepmind/formal-papers-2003`](https://github.com/google-deepmind/formal-papers-2003) | `lean4` | 5 | 1 | `formalized-papers-general` | [`6d15decc`](https://github.com/google-deepmind/formal-papers-2003/tree/6d15decc6cf69f74a7602cd03658a45daee55fe0) | [`card`](directory/by-repo/google-deepmind__formal-papers-2003.md) |
| [`google-deepmind/formal-papers-1930s`](https://github.com/google-deepmind/formal-papers-1930s) | `lean4` | 4 | — | `formalized-papers-general` | [`2c6f4c64`](https://github.com/google-deepmind/formal-papers-1930s/tree/2c6f4c640b8b4476e33b6a16f192b2d7f719846b) | [`card`](directory/by-repo/google-deepmind__formal-papers-1930s.md) |
| [`google-deepmind/formal-papers-1950s`](https://github.com/google-deepmind/formal-papers-1950s) | `lean4` | 3 | — | `formalized-papers-general` | [`246fa7c2`](https://github.com/google-deepmind/formal-papers-1950s/tree/246fa7c2bb8732909f4470416ec3585868e5aa2e) | [`card`](directory/by-repo/google-deepmind__formal-papers-1950s.md) |
| [`google-deepmind/formal-papers-1600s`](https://github.com/google-deepmind/formal-papers-1600s) | `lean4` | 2 | — | `number-theory` | [`a2533c9e`](https://github.com/google-deepmind/formal-papers-1600s/tree/a2533c9edb3492c9cf3045e0582d6b6122f28ee6) | [`card`](directory/by-repo/google-deepmind__formal-papers-1600s.md) |
| [`google-deepmind/formal-papers-1900s`](https://github.com/google-deepmind/formal-papers-1900s) | `lean4` | 2 | — | `optimization-numerical` | [`118d8141`](https://github.com/google-deepmind/formal-papers-1900s/tree/118d8141b2178555683afb5b45fc2494582ee1e3) | [`card`](directory/by-repo/google-deepmind__formal-papers-1900s.md) |
| [`google-deepmind/formal-papers-1910s`](https://github.com/google-deepmind/formal-papers-1910s) | `lean4` | 2 | — | `number-theory` | [`96058be6`](https://github.com/google-deepmind/formal-papers-1910s/tree/96058be6e80094c6c7df73dab8b12ff80f8e00a1) | [`card`](directory/by-repo/google-deepmind__formal-papers-1910s.md) |
| [`google-deepmind/formal-papers-1500s`](https://github.com/google-deepmind/formal-papers-1500s) | `lean4` | 1 | — | `formalized-papers-general` | [`a49f5de4`](https://github.com/google-deepmind/formal-papers-1500s/tree/a49f5de47324c73e3a38fdb9ba207ad3d5e37c66) | [`card`](directory/by-repo/google-deepmind__formal-papers-1500s.md) |
| [`google-deepmind/formal-papers-1700s`](https://github.com/google-deepmind/formal-papers-1700s) | `lean4` | 1 | — | `formalized-papers-general` | [`b1e3dfc0`](https://github.com/google-deepmind/formal-papers-1700s/tree/b1e3dfc050440e6ebfefd17ae326a4163fd27468) | [`card`](directory/by-repo/google-deepmind__formal-papers-1700s.md) |
| [`google-deepmind/formal-papers-1800s`](https://github.com/google-deepmind/formal-papers-1800s) | `lean4` | 1 | — | `number-theory` | [`7857b1c3`](https://github.com/google-deepmind/formal-papers-1800s/tree/7857b1c3623547b02dc8e472f6eeb6be57127f64) | [`card`](directory/by-repo/google-deepmind__formal-papers-1800s.md) |
| [`google-deepmind/formal-papers-1920s`](https://github.com/google-deepmind/formal-papers-1920s) | `lean4` | 1 | — | `formalized-papers-general` | [`6e76d892`](https://github.com/google-deepmind/formal-papers-1920s/tree/6e76d892bb0e04cd5a25474c12017cb676bcd207) | [`card`](directory/by-repo/google-deepmind__formal-papers-1920s.md) |
| [`google-deepmind/formal-papers-1960s`](https://github.com/google-deepmind/formal-papers-1960s) | `lean4` | 1 | — | `optimization-numerical` | [`5bd503d0`](https://github.com/google-deepmind/formal-papers-1960s/tree/5bd503d0d8dc448bfcef1d1c00b699ef909ef390) | [`card`](directory/by-repo/google-deepmind__formal-papers-1960s.md) |
| [`google-deepmind/formal-papers-1970s`](https://github.com/google-deepmind/formal-papers-1970s) | `lean4` | 1 | — | `formalized-papers-general` | [`e0f57c34`](https://github.com/google-deepmind/formal-papers-1970s/tree/e0f57c3436928fd9e46200c30cff43fab4378a17) | [`card`](directory/by-repo/google-deepmind__formal-papers-1970s.md) |
| [`google-deepmind/formal-papers-pre1500`](https://github.com/google-deepmind/formal-papers-pre1500) | `lean4` | 1 | — | `formalized-papers-general` | [`ff987f67`](https://github.com/google-deepmind/formal-papers-pre1500/tree/ff987f67291105abf3ad9b80a7748a1f9044f1a9) | [`card`](directory/by-repo/google-deepmind__formal-papers-pre1500.md) |

### Open Conjectures, Domain Libraries & Blueprints (13 repos · 12,792 formal files)

| Repository | Assistant | Formal Files | Papers | Primary Domain | Pinned Head | Directory |
|---|---|---:|---:|---|---|---|
| [`plby/Erdos90`](https://github.com/plby/Erdos90) | `lean4` | 5,271 | — | `algebra` | [`2062b0e6`](https://github.com/plby/Erdos90/tree/2062b0e6c9770c81e397bfe41148e90b92ca0567) | [`card`](directory/by-repo/plby__Erdos90.md) |
| [`google-deepmind/formal-conjectures`](https://github.com/google-deepmind/formal-conjectures) | `lean4` | 2,227 | — | `combinatorics` | [`e1528c85`](https://github.com/google-deepmind/formal-conjectures/tree/e1528c85e79cbeb98f16943eeef9079c068c79e7) | [`card`](directory/by-repo/google-deepmind__formal-conjectures.md) |
| [`leanprover-community/physlib`](https://github.com/leanprover-community/physlib) | `lean4` | 1,746 | — | `theoretical-physics-quantum-gravity` | [`1381c143`](https://github.com/leanprover-community/physlib/tree/1381c143267c0fbc541750aea316389c9ecb30bb) | [`card`](directory/by-repo/leanprover-community__physlib.md) |
| [`teorth/equational_theories`](https://github.com/teorth/equational_theories) | `lean4` | 1,347 | — | `algebra` | [`8328d767`](https://github.com/teorth/equational_theories/tree/8328d7670ca8db44e00e33bd0e484853d8409bdf) | [`card`](directory/by-repo/teorth__equational_theories.md) |
| [`alpha-squared-labs/Lean-Goldbach`](https://github.com/alpha-squared-labs/Lean-Goldbach) | `lean4` | 1,026 | — | `number-theory` | [`a6bda044`](https://github.com/alpha-squared-labs/Lean-Goldbach/tree/a6bda044bbd8c179aca1031c19e93a379beed934) | [`card`](directory/by-repo/alpha-squared-labs__Lean-Goldbach.md) |
| [`leanprover-community/lean-liquid`](https://github.com/leanprover-community/lean-liquid) | `lean4` | 412 | — | `algebraic-geometry` | [`ee479587`](https://github.com/leanprover-community/lean-liquid/tree/ee4795874a99ea5f9d85bd0b364425f07b932377) | [`card`](directory/by-repo/leanprover-community__lean-liquid.md) |
| [`ImperialCollegeLondon/FLT`](https://github.com/ImperialCollegeLondon/FLT) | `lean4` | 271 | — | `number-theory` | [`9b206551`](https://github.com/ImperialCollegeLondon/FLT/tree/9b206551518fab091d7c5170fece4e0f414646cc) | [`card`](directory/by-repo/ImperialCollegeLondon__FLT.md) |
| [`AlexKontorovich/PrimeNumberTheoremAnd`](https://github.com/AlexKontorovich/PrimeNumberTheoremAnd) | `lean4` | 235 | — | `number-theory` | [`471f10c8`](https://github.com/AlexKontorovich/PrimeNumberTheoremAnd/tree/471f10c8164d59ed782680c5cd5d884e632e43c9) | [`card`](directory/by-repo/AlexKontorovich__PrimeNumberTheoremAnd.md) |
| [`fpvandoorn/carleson`](https://github.com/fpvandoorn/carleson) | `lean4` | 129 | — | `analysis` | [`cda88b75`](https://github.com/fpvandoorn/carleson/tree/cda88b755539ed32a86b5af7de69cd04f80750e0) | [`card`](directory/by-repo/fpvandoorn__carleson.md) |
| [`teorth/analysis`](https://github.com/teorth/analysis) | `lean4` | 109 | — | `analysis` | [`554b68e7`](https://github.com/teorth/analysis/tree/554b68e71ada4b4af7d48e860179a67400fc4ec7) | [`card`](directory/by-repo/teorth__analysis.md) |
| [`BruceLoveLee000/erdos-lean-proofs`](https://github.com/BruceLoveLee000/erdos-lean-proofs) | `lean4` | 14 | — | `open-conjectures` | [`80247e42`](https://github.com/BruceLoveLee000/erdos-lean-proofs/tree/80247e42e2e54148667da9bd5cfe6ff62e633569) | [`card`](directory/by-repo/BruceLoveLee000__erdos-lean-proofs.md) |
| [`AxiomMath/gdm-formal-conjectures`](https://github.com/AxiomMath/gdm-formal-conjectures) | `lean4` | 5 | — | `open-conjectures` | [`7944bd15`](https://github.com/AxiomMath/gdm-formal-conjectures/tree/7944bd15b135bc0cecfca5d65798dd92ea707259) | [`card`](directory/by-repo/AxiomMath__gdm-formal-conjectures.md) |
| [`teorth/erdosproblems`](https://github.com/teorth/erdosproblems) | `lean4` | 0 | — | `open-conjectures` | [`3c68f896`](https://github.com/teorth/erdosproblems/tree/3c68f89625581208d3f2b47d754403d5893ee74b) | [`card`](directory/by-repo/teorth__erdosproblems.md) |

### AI Provers, Autoformalization & Toolchains (8 repos · 545 formal files)

| Repository | Assistant | Formal Files | Papers | Primary Domain | Pinned Head | Directory |
|---|---|---:|---:|---|---|---|
| [`ByteDance-Seed/Seed-Prover`](https://github.com/ByteDance-Seed/Seed-Prover) | `lean4` | 503 | — | `ai-provers-benchmarks` | [`38c59ceb`](https://github.com/ByteDance-Seed/Seed-Prover/tree/38c59cebaf969ac259196eb091757518d5b54c67) | [`card`](directory/by-repo/ByteDance-Seed__Seed-Prover.md) |
| [`LLM4Rocq/babel-formal`](https://github.com/LLM4Rocq/babel-formal) | `multi` | 37 | — | `ai-provers-benchmarks` | [`71c2aa9b`](https://github.com/LLM4Rocq/babel-formal/tree/71c2aa9bc78e6d41c5421f8ae8e9f551c12f570b) | [`card`](directory/by-repo/LLM4Rocq__babel-formal.md) |
| [`Sanexxxx777/ProofForge`](https://github.com/Sanexxxx777/ProofForge) | `lean4` | 2 | — | `ai-provers-benchmarks` | [`d25b797a`](https://github.com/Sanexxxx777/ProofForge/tree/d25b797a8330716d8d08148269bd159fa290858f) | [`card`](directory/by-repo/Sanexxxx777__ProofForge.md) |
| [`lean-dojo/LeanDojo`](https://github.com/lean-dojo/LeanDojo) | `lean4` | 2 | — | `ai-provers-benchmarks` | [`7a9f600b`](https://github.com/lean-dojo/LeanDojo/tree/7a9f600b250a89a62e991c05ffe81ba033018e6e) | [`card`](directory/by-repo/lean-dojo__LeanDojo.md) |
| [`InternLM/InternLM-Math`](https://github.com/InternLM/InternLM-Math) | `lean4` | 1 | — | `ai-provers-benchmarks` | [`eaead17b`](https://github.com/InternLM/InternLM-Math/tree/eaead17b7b95670f0592f5b818080fb6762f3fdf) | [`card`](directory/by-repo/InternLM__InternLM-Math.md) |
| [`Goedel-LM/Goedel-Prover`](https://github.com/Goedel-LM/Goedel-Prover) | `lean4` | 0 | — | `ai-provers-benchmarks` | [`d80349d9`](https://github.com/Goedel-LM/Goedel-Prover/tree/d80349d93a80305765492014f0b395cec46e5023) | [`card`](directory/by-repo/Goedel-LM__Goedel-Prover.md) |
| [`deepseek-ai/DeepSeek-Prover-V2`](https://github.com/deepseek-ai/DeepSeek-Prover-V2) | `lean4` | 0 | — | `ai-provers-benchmarks` | [`e598a57e`](https://github.com/deepseek-ai/DeepSeek-Prover-V2/tree/e598a57ea3284997d4a2a168a069fdd5064afbc8) | [`card`](directory/by-repo/deepseek-ai__DeepSeek-Prover-V2.md) |
| [`harmonic-ai/aristotle`](https://github.com/harmonic-ai/aristotle) | `lean4` | 0 | — | `ai-provers-benchmarks` | [`b122f1cb`](https://github.com/harmonic-ai/aristotle/tree/b122f1cb4d00be5b0e05ffb2f5a20659e36ad0f1) | [`card`](directory/by-repo/harmonic-ai__aristotle.md) |

### Cross-Assistant Reference Libraries (3 repos · 10,810 formal files)

| Repository | Assistant | Formal Files | Papers | Primary Domain | Pinned Head | Directory |
|---|---|---:|---:|---|---|---|
| [`isabelle-prover/mirror-afp-devel`](https://github.com/isabelle-prover/mirror-afp-devel) | `isabelle` | 10,651 | 1,043 | `isabelle-afp` | [`f2b4e548`](https://github.com/isabelle-prover/mirror-afp-devel/tree/f2b4e54831ba40d94977c6d2ca96442e738c7969) | [`card`](directory/by-repo/isabelle-prover__mirror-afp-devel.md) |
| [`math-comp/math-comp`](https://github.com/math-comp/math-comp) | `rocq` | 150 | — | `algebra` | [`371dde09`](https://github.com/math-comp/math-comp/tree/371dde094e342916b9901264f5630608580e5b3f) | [`card`](directory/by-repo/math-comp__math-comp.md) |
| [`metamath/set.mm`](https://github.com/metamath/set.mm) | `metamath` | 9 | — | `metamath-foundations` | [`db6f8940`](https://github.com/metamath/set.mm/tree/db6f8940b8f5e9dca09cc6ab19769932713cd477) | [`card`](directory/by-repo/metamath__set.mm.md) |

## Quickstart for Agents & Humans

```bash
# Build/query the <10ms local SQLite FTS5 search index over all formal files
python3 scripts/gigalean.py stats
python3 scripts/gigalean.py search "graviton" --limit 10
python3 scripts/gigalean.py search "Navier" --domain analysis --limit 10
python3 scripts/gigalean.py papers "2601" --limit 10

# Extract theorem/axiom declarations only (zero-bloat RLM slice) & check imports
python3 scripts/gigalean.py decls ricfulop/fuzzy-null-cone-gravity paper1/lean4/lean4_path2_uv_completion.lean
python3 scripts/gigalean.py imports google-deepmind/formal-papers PaperLib/Analysis/Basic.lean

# Mirror all Lean 4 upstream repos (4.84 GB) onto CBA Forgejo for LAN-speed RLM inference
python3 scripts/setup_forgejo_mirrors.py --host forge.cba.mit.edu --owner ric.fulop --dry-run
```
