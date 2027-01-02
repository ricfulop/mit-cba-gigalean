/* MIT CBA GigaLean Web Portal (https://gigalean.org)
   Zero-backend static CDN + optional live GigaLean MCP/REST API integration. */

(() => {
  "use strict";

  const FORGEJO_REPO = "https://forge.cba.mit.edu/ric.fulop/mit-cba-gigalean";
  const GITHUB_REPO = "https://github.com/ricfulop/mit-cba-gigalean";

  const CURATED_HIGHLIGHTS = [
    {
      id: "mit-cba-fuzzy",
      title: "Fuzzy-Sphere Completion of Algebraic Null-Cone Quantum Gravity (276 Lean 4 Modules)",
      repo: "ricfulop/fuzzy-null-cone-gravity",
      samplePath: "exploratory/bmn_3mat_kms_bootstrap/bmn3_su2_su3_theorems.lean",
      tier: "mit-cba",
      assistant: "lean4",
      domain: "theoretical-physics-quantum-gravity",
      paperId: "mit-cba:fuzzy-gravity-paper1",
      desc: "MIT Center for Bits and Atoms original Lean 4 formalizations spanning manuscripts 1–4 and exploratory waves 7–25: null-cone UV completion, BMN 3-matrix KMS bootstrap, SU(2)/SU(3) theorems, and IKKT holomorphic flow.",
      snippet: `theorem bmn3_su2_su3_casimir_gap (N : Nat) (hN : 2 ≤ N) :\n    0 < spectralGap (fuzzyLaplacian N) := by ... -- 44 decls · 5.50× RLM slice`,
    },
    {
      id: "gdm-formal-papers",
      title: "Google DeepMind PaperLib & Formalized Papers (84,024+ Core Modules)",
      repo: "google-deepmind/formal-papers",
      samplePath: "PaperLib/Algebra/AffineMonoid/Basic.lean",
      tier: "core-foundation",
      assistant: "lean4",
      domain: "algebra",
      paperId: null,
      desc: "Shared Lean 4 PaperLib across 31 mathematical and computer science subfields, alongside 588 @[megatheorem] private-axiom tracking files and 701 @[megatheorem_corollary] files.",
      snippet: `theorem affineMonoid_finitelyGenerated [Monoid M] :\n    Submonoid.FG (closure S) := by ... -- 92 decls · 5.01× RLM slice · 3 Mathlib imports`,
    },
    {
      id: "tauceti-library",
      title: "TauCeti: AI-Authored & AI-Reviewed Lean 4 Library Downstream of Mathlib",
      repo: "TauCetiProject/TauCeti",
      samplePath: "TauCeti/AlgebraicGeometry/Noetherian.lean",
      tier: "core-foundation",
      assistant: "lean4",
      domain: "algebraic-geometry",
      paperId: null,
      desc: "Large-scale AI-maintained Lean 4 library bridging newly formalized research theorems toward Mathlib4 across algebra, analysis, number theory, and algebraic geometry.",
      snippet: `theorem isNoetherianRing_of_finitePresentation {R S : Type*} [CommRing R]\n    [CommRing S] [Algebra R S] : IsNoetherianRing S := by ...`,
    },
    {
      id: "formal-papers-2026",
      title: "2026 Formalized Research Papers Archive (42,000+ Lean 4 Modules, 4,900+ Papers)",
      repo: "google-deepmind/formal-papers-2026",
      samplePath: null,
      tier: "formalized-papers",
      assistant: "lean4",
      domain: "formalized-papers-general",
      paperId: "arXiv:2601",
      desc: "Continually expanding 2026 arXiv formalization archive captured with zero GitHub REST API truncation via blobless partial git clones and six-hourly SHA-pinned diffs.",
      snippet: `-- Indexed untruncated via git ls-tree HEAD (3.64 MB tree objects vs. GB blobs)\n-- Cross-linked to arXiv & alphaXiv across 42 period repositories`,
    },
    {
      id: "mathlib4-core",
      title: "Mathlib4: Canonical Community Mathematical Library for Lean 4",
      repo: "leanprover-community/mathlib4",
      samplePath: "Mathlib/Analysis/Calculus/FDeriv/Basic.lean",
      tier: "core-foundation",
      assistant: "lean4",
      domain: "analysis",
      paperId: null,
      desc: "Foundational Layer 1 Lean 4 mathematics library spanning 9,374+ modules, 297,871+ theorems, and 2.5M+ lines of community-reviewed formalized mathematics.",
      snippet: `theorem HasFDerivAt.comp (hg : HasFDerivAt g g' (f x)) (hf : HasFDerivAt f f' x) :\n    HasFDerivAt (g ∘ f) (g'.comp f') x := by ...`,
    },
    {
      id: "physlib-hep",
      title: "PhysLib (HEPLean): Theoretical & High-Energy Physics in Lean 4",
      repo: "leanprover-community/physlib",
      samplePath: null,
      tier: "conjectures-blueprints",
      assistant: "lean4",
      domain: "theoretical-physics-quantum-gravity",
      paperId: null,
      desc: "Machine-checked theoretical physics library covering Lorentz group representations, quantum mechanics, QFT anomalies, and standard-model algebra.",
      snippet: `-- 1,746 Lean 4 files bridged with MIT CBA fuzzy-null-cone-gravity\n-- Queryable in < 4.4 ms via GigaLean SQLite FTS5`,
    },
    {
      id: "formal-conjectures",
      title: "Formal Conjectures & Millennium Problems in Lean 4",
      repo: "google-deepmind/formal-conjectures",
      samplePath: "FormalConjectures/Millennium/NavierStokes.lean",
      tier: "conjectures-blueprints",
      assistant: "lean4",
      domain: "open-conjectures",
      paperId: null,
      desc: "Formalized statements of open problems from Erdős, OEIS, arXiv, and the Clay Millennium Prize Problems ready for autonomous proving agents and verification.",
      snippet: `@[category research open]\ntheorem navier_stokes_existence_smoothness : Prop := ...`,
    },
    {
      id: "leanprover-cslib",
      title: "CSLib: Canonical Lean Computer Science Library (cslib.io)",
      repo: "leanprover/cslib",
      samplePath: "Cslib/Foundations/Semantics/LTS/Basic.lean",
      tier: "core-foundation",
      assistant: "lean4",
      domain: "computer-science-verification",
      paperId: null,
      desc: "Canonical Apache-2.0 Lean 4 Computer Science Library (cslib.io) spanning 415+ modules and 6,233+ declarations across labeled transition systems, bisimulation, deterministic automata, CCS process calculus, verified algorithms with TimeM complexity, and distributed protocols.",
      snippet: `structure LTS (State Label : Type*) where\n  Tr : State → Label → State → Prop -- 415 modules · 6,233+ decls · cslib.io`,
    },
    {
      id: "cslib-frontier",
      title: "CSLib Frontier: Theoretical Computer Science & Verification in Lean 4",
      repo: "cslib-community/cslib-frontier",
      samplePath: null,
      tier: "core-foundation",
      assistant: "lean4",
      domain: "computer-science-verification",
      paperId: null,
      desc: "Over 29,000 Lean 4 modules (605,000+ declarations) formalizing automata theory, complexity classes, distributed verification, and programming-language metatheory.",
      snippet: `-- 29,085 Lean 4 modules · 605,263+ declarations · theoretical CS & verification`,
    },
    {
      id: "google-anneal",
      title: "Google Anneal: Formal Verification for Rust & Unsafe MIR in Lean 4",
      repo: "google/anneal",
      samplePath: "trusted/correspondence/Trusted/Correspondence/Simulation.lean",
      tier: "systems-hardware-physics",
      assistant: "lean4",
      domain: "computer-science-verification",
      paperId: null,
      desc: "Google's open-source Lean 4 verifier for Rust programs (anneal.rs): mechanized rustc MIR semantics, kernel-checked lean-miri/MiniRust refinement proofs, sandboxed proof replay, and auditable receipts.",
      snippet: `def SimulationInv (rp : RefProg) (p : Program) (s : State) (rs : RefState) :\n    Prop := ... -- 1,325 Lean 4 modules · rustc MIR ↔ lean-miri refinement`,
    },
    {
      id: "langlands-gln",
      title: "Langlands Program & Automorphic Forms for GL_n in Lean 4",
      repo: "constantterm/gln",
      samplePath: "AutomorphicForms/GeneralLinear/NumberFields/AutomorphicForms/LanglandsLemma/LanglandsLemma.lean",
      tier: "conjectures-blueprints",
      assistant: "lean4",
      domain: "langlands-automorphic",
      paperId: null,
      desc: "Large-scale Lean 4 formalization (~129,500 files, 1.55M declarations) spanning Langlands reciprocity and functoriality for GL_n over number fields, Ramanujan, Selberg, Artin, ABC, Zilber–Pink, Grand Riemann, and Fontaine–Mazur.",
      snippet: `-- 129,497 Lean 4 modules · 1,549,073 declarations · Langlands reciprocity, automorphic forms & motives`,
    },
  ];

  const APPLIED_VERTICALS = [
    {
      id: "formal-law",
      label: "Formal Law & Statutes",
      description: "Machine-checked statutory codes, legislative Acts, and legal cross-reference verification.",
      sampleRepo: "lexifina/lean-us-law",
      samplePath: "Godel.lean",
      primaryDomains: ["law-policy-compliance"],
      matchPattern: /(?:^|[/_-])(law|statute|statutes|legal|civil[-_]?code|prawo|krlaw|legislation|constitutional|gdpr|copyright)(?:$|[/_.-])|law[-_]?lean|lean[-_]?law|germanlaw/i,
      excludePattern: /(cedar|policy|premise|area[-_]?law|power[-_]?law|moore|conservation|newton|coulomb|ampere|faraday|gauss|ohms|hooke|scaling[-_]?law|benford|zipf|zero[-_]?one|strong[-_]?law|weak[-_]?law|large[-_]?numbers|iterated[-_]?log|tax[-_]?model)/i,
      repos: [
        "lexifina/lean-us-law",
        "richardsondx/lean-canadian-law",
        "renoirvieir4/lean-brazilian-civil-code",
      ],
    },
    {
      id: "policy-compliance",
      label: "Policy, Access Control & Compliance",
      description: "Authorization policy engines, security invariants, and formal compliance claims.",
      sampleRepo: "cedar-policy/cedar-spec",
      samplePath: "cedar-lean/Cedar/Thm/Authorization/Authorizer.lean",
      matchPattern: /(?:^|[/_-])(cedar|rbac|abac|access[-_]?control|compliance|audit[-_]?policy|governance|policy[-_]?(?:engine|spec|lang|verify))(?:$|[/_.-])/i,
      excludePattern: /(law[-_]|civil[-_]?code)/i,
      repos: [
        "cedar-policy/cedar-spec",
        "OpenPremise/openpremise",
      ],
    },
    {
      id: "economics-finance",
      label: "Economics & Quantitative Finance",
      description: "Mathematical economics, welfare and game theory, derivatives pricing, and applied decision models.",
      sampleRepo: "matheconlib/matheconlib",
      samplePath: "ApiStability.lean",
      matchPattern: /(?:^|[/_-])(econ|econcs|econcslib|mathfin|finance|financial|auction|mechanism[-_]?design|social[-_]?choice|gametheory|game[-_]?theory|nash|voting|welfare|pricing|portfolio|microecon|macroecon|tax[-_]?models?|actuarial)(?:$|[/_.-])/i,
      repos: [
        "matheconlib/matheconlib",
        "formal-applied-math/formal-mathfin",
        "nikhgarg/AppliedModelingLib",
      ],
    },
    {
      id: "quantum-computing",
      label: "Quantum Computing & QEC",
      description: "Quantum algorithms, quantum information theory, stabilizer codes, and fault-tolerant error correction.",
      sampleRepo: "Timeroot/Lean-QuantumInfo",
      samplePath: "QuantumLib.lean",
      primaryDomains: ["quantum-computation-info"],
      matchPattern: /(?:^|[/_-])(quantum|qubit|qubits|qec|qeclean|qic|qiclean|qatlib|qiskit|zx[-_]?calc|stabilizer|forshor|grover|fqchem)(?:$|[/_.-])|quantum/i,
      excludePattern: /(gravity|qft|quantum[-_]?gravity|yang[-_]?mills|quantum[-_]?field|quantum[-_]?group|quantum[-_]?ergod|pauli[-_]?group)/i,
      repos: [
        "quantum-atlas-ai/qatlib",
        "qedia/quantum-formal-verification",
        "QudeLeap/Lean-QuantumAlg",
        "LionSR/QICLean",
        "Timeroot/Lean-QuantumInfo",
        "QECLean/QECLean",
        "QECLean/bb-distance-lean",
        "google-deepmind/formal-quantum-computation",
        "Hayata-Yamasaki-Group/lean-quantum",
        "rhovision-org/quantum-logical-framework",
      ],
    },
    {
      id: "classical-hardware",
      label: "Classical Hardware, HDL & RTL",
      description: "Type-safe hardware description languages, RTL synthesis, dataflow circuits, and CPU/ISA verification.",
      sampleRepo: "Verilean/sparkle",
      samplePath: "Examples/Sparkle16/ISA.lean",
      matchPattern: /(?:^|[/_-])(hdl|hdlean|verilog|verillean|rtl|riscv|risc[-_]?v|fpga|asic|circuitlib|cpu|sparkle|graphiti|chisel|hardware|silicon|netlist|rewire)(?:$|[/_.-])/i,
      excludePattern: /(quantum|zk|evm|solana|isabelle|circuit[-_]?lower|boolean[-_]?circuit)/i,
      repos: [
        "Verilean/sparkle",
        "Easyoakland/HDLean",
        "opencompl/sail-riscv-lean",
        "VCA-EPFL/graphiti",
        "aquariuslab/computer",
        "verilog-proof/VerilLean",
        "matthunz/circuitlib",
      ],
    },
    {
      id: "materials-science-mechanics",
      label: "Materials Science & Mechanics",
      description: "Markus Buehler’s MIT LAMM work on fracture and computational materials design, plus elasticity, atomistic and molecular mechanics, crystallography, phase transitions, thermodynamics, transport, composites and multiscale modeling.",
      domain: "materials-science-mechanics",
      matchPattern: /(?:^|[/_-])(fracture|crystal|crystallograph|elasticit|materials?|formalchem|chemistry|molecular|atomistic|polymer|metallurg|continuum[-_]?mech|thermodynam)(?:$|[/_.-])/i,
      excludePattern: /(lattice[-_]?crypto|lattice[-_]?qcd|lattice[-_]?point|lean4[-_]?alloy)/i,
      sampleRepo: "lamm-mit/multiscale-fracture-lean",
      samplePath: "LatticeFracture/Main.lean",
    },
    {
      id: "materials-physics-control",
      label: "Scientific Computing, PDEs & Control",
      description: "Numerical solvers for advection, diffusion, plasma flow and electromagnetism, plus scientific computing and control design.",
      sampleRepo: "lanyonai/AdvectionDiffusion",
      samplePath: "proofs/advection_diffusion_full_1d.lean",
      matchPattern: /(?:^|[/_-])(scilean|numlean|control|lyapunov|robotics|kalman|cfd|mhd|vlasov|navier|burgers|advection|maxwell|pde[-_]?solver|spectral[-_]?reg|fluid|plasma|optimal[-_]?control)(?:$|[/_.-])/i,
      excludePattern: /(access[-_]?control|version[-_]?control)/i,
      repos: [
        "lanyonai/AdvectionDiffusion",
        "lanyonai/MaxwellEquations",
        "lanyonai/GeneralRelativisticMaxwell",
        "lanyonai/BurgersEquation",
        "lanyonai/ElectrostaticVlasov",
        "lanyonai/CompressibleEuler",
        "lanyonai/IdealMHD",
        "lecopivo/SciLean",
        "AnandGokhale/LeanForControl",
        "mit-zardini-lab/leanncd",
        "openai/NavierStokesAndEuler",
        "physical-superintelligence/oqp-batch-2026",
      ],
    },
    {
      id: "theoretical-physics",
      label: "Theoretical Physics & Quantum Gravity",
      description: "High-energy physics, null-cone quantum gravity, 2D entanglement area laws, and renormalization group flows.",
      sampleRepo: "ricfulop/fuzzy-null-cone-gravity",
      samplePath: "exploratory/bmn_3mat_kms_bootstrap/bmn3_su2_su3_theorems.lean",
      matchPattern: /(?:^|[/_-])(physlib|physics|hep|qft|gravity|relativity|yang[-_]?mills|wilson[-_]?loop|string[-_]?theory|cosmology|black[-_]?hole|lorentz|minkowski|spinor|gauge[-_]?theory|ising|heisenberg|neel|hubbard|condensed[-_]?matter|stat[-_]?mech|renormalization|conformal[-_]?field|causalsmith|lightlike)(?:$|[/_.-])/i,
      repos: [
        "leanprover-community/physlib",
        "ricfulop/fuzzy-null-cone-gravity",
        "AxiomMath/AreaLaw2D",
        "MathePhysics/4D_Wilson_Loop_RG",
        "Pauli-Group/Hegemon",
      ],
    },
    {
      id: "zk-cryptography",
      label: "Zero-Knowledge Proofs & Cryptography",
      description: "SNARK/STARK/IOP soundness, AI inference ZK proofs, identity proofs, and elliptic-curve primitives.",
      sampleRepo: "Verified-zkEVM/ArkLib",
      samplePath: "ArkLib/Commitments/Functional/Basic.lean",
      matchPattern: /(?:^|[/_-])(zk|zkevm|zksecurity|snark|stark|starkware|plonk|halo2|arklib|groth16|jolt|sp1|cairo|noir|circom|crypto|cryptography|curve25519|ed25519|bls12|secp256|poseidon|sha256|keccak|cipher|merkle|zcash|ironwood|xark|proximityprize|vcvio|flashprove|lampe|sphincs)(?:$|[/_.-])/i,
      excludePattern: /(evm[-_]?asm|leanvm|ethlib|solana|svm)/i,
      repos: [
        "anthropics/FlashProve",
        "Verified-zkEVM/VCVio",
        "Verified-zkEVM/ArkLib",
        "longfellow-zk/longfellow-zk",
        "dalek-cryptography/curve25519-dalek",
        "succinctlabs/sp1-lean",
        "reilabs/lampe",
        "Verified-zkEVM/clean",
        "starkware-libs/formal-proofs",
      ],
    },
    {
      id: "blockchain-vms",
      label: "Blockchain, Smart Contracts & VMs",
      description: "Ethereum and Solana VM semantics, EVM assembly, smart-contract compilers, and consensus primitives.",
      sampleRepo: "leanEthereum/leanVM",
      samplePath: "formal/Statement/Corollaries.lean",
      matchPattern: /(?:^|[/_-])(evm|ethereum|ethlib|leanethereum|leanvm|solidity|vyper|solana|solanalib|svm|smart[-_]?contract|blockchain|consensus|bft|raft|paxos|tendermint|defi|erc20|rollup|verity|leancil)(?:$|[/_.-])/i,
      excludePattern: /(sphincs)/i,
      repos: [
        "Verified-zkEVM/evm-asm",
        "leanEthereum/leanVM",
        "ethereum/EthLib",
        "lfglabs-dev/verity",
        "NethermindEth/LeanCIL",
        "MidTermDev/lean-Solana-client",
        "aeyakovenko/lean-svm",
      ],
    },
    {
      id: "tensors-gpu-ml",
      label: "Tensors, GPU Kernels & Verified ML",
      description: "MLIR tensor compilers, CUDA/GPU kernel proofs, tensor networks, autograd, and statistical learning theory.",
      sampleRepo: "opencompl/lean-mlir",
      samplePath: "LeanMLIR/LeanMLIR/Dialects/LLVM/Basic.lean",
      matchPattern: /(?:^|[/_-])(tensor|tensorlean|mlir|cuda|gpu|triton|torch|torchlean|autograd|matmul|thinmatmul|neural|transformer|diffusion[-_]?model|machine[-_]?learn|deep[-_]?learn|statsmllib|formalslt|klr|hesper|tnlean|tx[-_]?verify|backprop|gradient[-_]?descent)(?:$|[/_.-])/i,
      excludePattern: /(bridge[-_]?and[-_]?torch)/i,
      repos: [
        "opencompl/lean-mlir",
        "mlc-ai/tx-verify",
        "TensorLean/TensorLean.proof",
        "TensorLean/TensorLean",
        "LionSR/TNLean",
        "lean-dojo/TorchLean",
        "Robby955/FormalSLT",
        "Verilean/hesper",
        "Lean-MoDS/StatsMLlib",
        "leanprover/KLR",
      ],
    },
    {
      id: "systems-compilers-security",
      label: "Systems, Compilers, Rust & Security",
      description: "Rust/MIR refinement, Signal/SQLite machine-code proofs, microkernels, eBPF, storage, and vulnerability semantics.",
      sampleRepo: "google/anneal",
      samplePath: "trusted/correspondence/Trusted/Correspondence/Simulation.lean",
      matchPattern: /(?:^|[/_-])(anneal|rust|miri|ebpf|bpf|se[lL]e4n|sel4|microkernel|os[-_]?kernel|compiler|llvm|wasm|webassembly|sqlite|etcd|perennial|distributed|security|vuln|vulnology|exploit|sandbox|memory[-_]?model|compcert|strata|belay|filesystem|database|tcp|tls|protocol[-_]?verify)(?:$|[/_.-])/i,
      excludePattern: /(mlir|evm|solana|zksecurity|heat[-_]?kernel)/i,
      repos: [
        "google-deepmind/code-verification",
        "chainreactors/vulnology",
        "eunomia-bpf/bpf-benchmark",
        "mit-pdos/perennial",
        "strata-org/Strata",
        "google/anneal",
        "hatter6822/seLe4n",
        "tacitresearch/lanes",
        "vihren-dev/belay",
      ],
    },
  ];

  const state = {
    summary: null,
    repos: [],
    reposByName: new Map(),
    taxonomy: { domains: [] },
    changes: null,
    papers: null,
    shardCache: new Map(),
    bucketCache: new Map(),
    bucketManifest: undefined,
    activeView: "explore",
    exploreSort: "size",
    verticalsSort: "size",
    expandedVerticals: new Set(),
    tierFilter: "",
    searchQuery: "",
    sorryFree: localStorage.getItem("gigalean_sorry_free") !== "0",
    t0Only: localStorage.getItem("gigalean_t0_only") === "1",
    repoSorryFreeOnly: false,
    apiBase: localStorage.getItem("gigalean_api_base") || "",
    apiOnline: false,
    saved: loadSaved(),
    submitKind: "proof_snippet",
    paperPage: 1,
    modPage: 1,
    lbPage: 1,
    lbKind: "",
    lbSort: "impact",
    leaderboard: null,
    leaderboardById: new Map(),
    growthData: null,
    statsMode: "linear",
    liveLean4Files: 5145729,
    liveDeclCount: 118148167,
    liveResearcherCount: 0,
    session: { status: "guest" },
    get myHandle() { return this.session.profile?.handle || ""; },
    followingSet: new Set(),
    profilesList: [],
    profilesByHandle: new Map(),
    repoResearchers: {},
    researchersTab: "researcher",
    researchersPage: 1,
    activeProfileHandle: "",
    activeProfileTab: "repos",
  };

  function loadSaved() {
    try {
      return JSON.parse(localStorage.getItem("gigalean_saved") || "[]");
    } catch {
      return [];
    }
  }

  function persistSaved() {
    localStorage.setItem("gigalean_saved", JSON.stringify(state.saved));
    updateSavedBadge();
  }

  const fmt = (n) => Number(n || 0).toLocaleString();
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");

  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.remove("show"), 2600);
  }

  async function copyText(text, label = "Copied to clipboard") {
    try {
      await navigator.clipboard.writeText(text);
      showToast(label);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      showToast(label);
    }
  }

  async function fetchRel(rel) {
    const cleanRel = String(rel || "").replace(/^\/+/, "");
    // Prefer the live hosted API (updated every 6h on Fly.io) for dynamic JSON
    // summaries/telemetry when serving from gigalean.org/pages.dev/workers.dev,
    // with transparent fallback to the same-origin static CDN bundle.
    const apiBase = getApiBase();
    if (
      apiBase &&
      (cleanRel.startsWith("api/") || cleanRel === "index/decls_manifest.json")
    ) {
      try {
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), 3500);
        const resp = await fetch(`${apiBase}/${cleanRel}`, { signal: ctrl.signal });
        clearTimeout(timer);
        if (resp.ok) return resp;
      } catch {
        // fall back to same-origin static CDN bundle
      }
    }
    const decPath = decodeURIComponent(window.location.pathname || "");
    const prefixes = decPath.startsWith("/@") ? ["/", "./", "../"] : ["./", "/", "../"];
    for (const prefix of prefixes) {
      try {
        const resp = await fetch(prefix + cleanRel);
        if (resp.ok) return resp;
      } catch {
        // try next prefix
      }
    }
    throw new Error(`Could not fetch ${rel}`);
  }

  async function fetchJson(rel) {
    return (await fetchRel(rel)).json();
  }

  async function fetchGzipJsonl(rel) {
    const resp = await fetchRel(rel);
    if (typeof DecompressionStream === "undefined") {
      throw new Error("Browser does not support DecompressionStream('gzip').");
    }
    const ds = new DecompressionStream("gzip");
    const text = await new Response(resp.body.pipeThrough(ds)).text();
    return text
      .split("\n")
      .filter(Boolean)
      .map((line) => JSON.parse(line));
  }

  function defaultApiBase() {
    const host = (window.location.hostname || "").toLowerCase();
    if (
      host === "gigalean.org" ||
      host === "www.gigalean.org" ||
      host.endsWith(".pages.dev") ||
      host.endsWith(".workers.dev")
    ) {
      return "https://api.gigalean.org";
    }
    return "";
  }

  function getApiBase() {
    if (state.apiBase) return state.apiBase.replace(/\/+$/, "");
    return defaultApiBase();
  }

  async function probeApi(customBase) {
    const base = (customBase !== undefined ? customBase : getApiBase()).replace(/\/+$/, "");
    const url = `${base}/api/v1/health`;
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 1600);
      const resp = await fetch(url, { signal: ctrl.signal });
      clearTimeout(timer);
      if (resp.ok) {
        const data = await resp.json();
        if (data && data.status === "ok") {
          state.apiOnline = true;
          updateApiBadge(base || window.location.origin);
          return true;
        }
      }
    } catch {
      // static mode
    }
    state.apiOnline = false;
    updateApiBadge(null);
    return false;
  }

  function updateApiBadge(connectedUrl) {
    const badge = document.getElementById("api-mode-badge");
    if (!badge) return;
    if (connectedUrl) {
      badge.textContent = "Live FTS5 + MCP API";
      badge.className = "tag good mono";
    } else {
      badge.textContent = "Zero-backend CDN mode";
      badge.className = "tag mono";
    }
  }

  /* Theme */
  function initTheme() {
    const saved = localStorage.getItem("gigalean_theme");
    if (saved === "dark" || (!saved && window.matchMedia("(prefers-color-scheme: dark)").matches)) {
      document.documentElement.setAttribute("data-theme", "dark");
    }
    syncThemeLabel();
  }

  function toggleTheme() {
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const next = isDark ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("gigalean_theme", next);
    syncThemeLabel();
  }

  function syncThemeLabel() {
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const lbl = document.getElementById("theme-label");
    if (lbl) lbl.textContent = isDark ? "Light theme" : "Dark theme";
  }

  /* Navigation */
  function switchView(viewName, opts = {}) {
    if (byId("backup-dialog").open) closeBackupEmails();
    state.activeView = viewName;
    document.querySelectorAll(".view-section").forEach((el) => el.classList.remove("active"));
    const target = document.getElementById(`view-${viewName}`);
    if (target) target.classList.add("active");
    if (viewName === "code" || viewName === "mcp") {
      const slot = viewName === "code" ? target : document.getElementById("mcp-integrations");
      slot.append(document.getElementById("integrations"));
    }

    document.querySelectorAll("[data-nav]").forEach((btn) => {
      const isActive =
        (btn.dataset.nav === viewName && !btn.dataset.mcpFocus) ||
        (viewName === "profile" && btn.dataset.nav === "researchers");
      btn.classList.toggle("active", isActive);
    });

    if (viewName === "verticals") renderAppliedVerticals();
    if (viewName === "researchers") renderResearchers();
    if (viewName === "papers") renderPapers();
    if (viewName === "leaderboard") loadLeaderboard();
    if (viewName === "typesearch") {
      hydrateTypeSearchMeta();
      const q = (opts.query ?? document.getElementById("typesearch-q")?.value ?? "").trim();
      if (opts.query !== undefined && document.getElementById("typesearch-q")) {
        document.getElementById("typesearch-q").value = opts.query;
      }
      if (q) runTypeSearch();
    }
    if (viewName === "modules") {
      const sel = document.getElementById("mod-repo");
      if (opts.repo && sel) {
        sel.value = opts.repo;
        state.modPage = 1;
      }
      loadSelectedRepoShard();
    }
    if (viewName === "saved") renderSaved();
    if (viewName === "stats") renderStatsView();
    if (viewName === "translator") initTranslatorView(opts);
    if (viewName === "mcp" && opts.focus === "openresearch") {
      setTimeout(() => document.getElementById("openresearch-anchor")?.scrollIntoView({ behavior: "smooth" }), 50);
    }
    if (!opts.skipHash) {
      if (viewName === "profile" && opts.handle) {
        const cleanPath = `/@${encodeURIComponent(opts.handle)}`;
        if (window.location.protocol.startsWith("http")) {
          history.pushState({ view: "profile", handle: opts.handle }, "", cleanPath);
        } else {
          history.replaceState(null, "", `#@${opts.handle}`);
        }
      } else if (decodeURIComponent(window.location.pathname || "").startsWith("/@")) {
        history.pushState({ view: viewName }, "", `/#${viewName}`);
      } else {
        history.replaceState(null, "", `#${viewName}`);
      }
    }
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  /* Highlight Lean 4 snippet (single-pass tokenizer so HTML attributes are never re-matched) */
  function highlightLean(src) {
    const safe = esc(src);
    return safe.replace(
      /(--[^\n]*)|\b(theorem|lemma|megatheorem|def|abbrev|structure|class|inductive|axiom|instance|import|by|where|noncomputable|public|private|protected|sorry)\b/g,
      (match, comment, kw) => {
        if (comment) return `<span class="cm">${comment}</span>`;
        if (kw) return `<span class="kw">${kw}</span>`;
        return match;
      }
    );
  }

  /* External ecosystem links for any paper/module */
  function arxivLinks(paperId) {
    if (!paperId) return "";
    const m = /^arXiv:(\d{4}\.\d{4,5})/i.exec(paperId);
    if (!m) return "";
    const id = m[1];
    return `
      <a class="act-pill" href="https://www.alphaxiv.org/abs/${esc(id)}" target="_blank" rel="noopener">Read on alphaXiv</a>
      <a class="act-pill" href="https://arxiv.org/abs/${esc(id)}" target="_blank" rel="noopener">arXiv:${esc(id)}</a>
    `;
  }

  function isSaved(id) {
    return state.saved.some((item) => item.id === id);
  }

  function toggleSave(item) {
    const idx = state.saved.findIndex((x) => x.id === item.id);
    if (idx >= 0) {
      state.saved.splice(idx, 1);
      showToast("Removed from Saved Library");
    } else {
      state.saved.unshift({ ...item, savedAt: new Date().toISOString() });
      showToast("Saved to your Library");
    }
    persistSaved();
    if (state.activeView === "explore") renderExplore();
    if (state.activeView === "saved") renderSaved();
  }

  function updateSavedBadge() {
    const el = document.getElementById("badge-saved");
    if (el) el.textContent = String(state.saved.length);
  }

  function updateHeroTitle() {
    const heroEl = document.getElementById("hero-title");
    if (!heroEl) return;
    heroEl.textContent = `Agentic access to all +${fmt(state.liveLean4Files)} verified Lean 4 proofs and +${fmt(state.liveDeclCount)} Lean 4 declarations on the web`;
  }

  function fmtCompactNum(n) {
    const v = Number(n || 0);
    if (v >= 1e9) return `${(v / 1e9).toFixed(2).replace(/\.00$/, "")}B`;
    if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e8 ? 1 : 2).replace(/\.00$/, "")}M`;
    if (v >= 1e4) return `${(v / 1e3).toFixed(1).replace(/\.0$/, "")}k`;
    return fmt(v);
  }

  function syncAllLiveStats() {
    const setText = (id, val) => {
      const el = document.getElementById(id);
      if (el && val !== undefined && val !== null && val !== "") el.textContent = String(val);
    };
    const s = state.summary || {};
    const d = state.growthData || {};
    const sm = d.summary_metrics || {};
    const ts = state.typeSearchManifest || {};
    const lb = state.leaderboard?.summary || {};

    const decls = Number(ts.decl_count || state.liveDeclCount || 0);
    const lean4 = Number(s.lean4_total_files || d.total_lean4_files || state.liveLean4Files || 0);
    const repos = Number(s.total_repositories || d.total_lean4_repos || 0);
    const papers = Number(s.total_formalized_papers || 0);
    const researchers = Number(state.liveResearcherCount || state.profilesList.length || 0);
    const targets = Number(lb.total_entries || 0);

    if (decls > 0) {
      state.liveDeclCount = decls;
      setText("kpi-decls", fmt(decls));
      setText("badge-decls", fmtCompactNum(decls));
      setText("stats-kpi-decls", fmtCompactNum(decls));
      setText("ts-stat-decls", fmtCompactNum(decls));
    }
    if (ts.compiled_decl_count !== undefined && ts.compiled_decl_count !== null) {
      const compiledDecls = Math.max(0, Number(ts.compiled_decl_count || 0));
      const compiledRepos = Math.max(0, Number(ts.compiled_repo_count || 0));
      const compiledLabel = compiledDecls > 0 ? fmtCompactNum(compiledDecls) : "0";
      setText("stats-kpi-compiled-decls", compiledLabel);
      setText("ts-stat-compiled", compiledLabel);
      const compTitle = compiledDecls > 0
        ? `${fmt(compiledDecls)} kernel-elaborated .olean declarations across ${fmt(compiledRepos)} repos`
        : "Compiled .olean elaborated-type index not yet populated on host";
      const elStatsComp = document.getElementById("stats-kpi-compiled-decls");
      if (elStatsComp && elStatsComp.parentElement) elStatsComp.parentElement.title = compTitle;
      const elTsComp = document.getElementById("ts-stat-compiled");
      if (elTsComp && elTsComp.parentElement) elTsComp.parentElement.title = compTitle;
    }
    if (ts.declarations_served !== undefined && ts.declarations_served !== null) {
      const declsServed = Math.max(0, Number(ts.declarations_served || 0));
      const declsServed24h = Math.max(0, Number(ts.declarations_served_24h || 0));
      const servedLabel = declsServed >= 1e4 ? fmtCompactNum(declsServed) : fmt(declsServed);
      const served24hLabel = declsServed24h >= 1e4 ? fmtCompactNum(declsServed24h) : fmt(declsServed24h);
      setText("stats-kpi-decls-served", servedLabel);
      setText("ts-stat-served", servedLabel);
      setText("ts-stat-served-24h", served24hLabel);
      const servedTitle = `${fmt(declsServed)} cumulative declarations served (${fmt(declsServed24h)} in last 24h)`;
      const elStatsServed = document.getElementById("stats-kpi-decls-served");
      if (elStatsServed && elStatsServed.parentElement) elStatsServed.parentElement.title = servedTitle;
      const elTsServed = document.getElementById("ts-stat-served");
      if (elTsServed && elTsServed.parentElement) elTsServed.parentElement.title = servedTitle;
    }
    if (lean4 > 0) {
      state.liveLean4Files = lean4;
      setText("kpi-lean4", fmt(lean4));
      setText("badge-files", fmtCompactNum(lean4));
      setText("stats-kpi-files", fmtCompactNum(lean4));
    }
    if (repos > 0) {
      setText("badge-repos", fmt(repos));
      setText("stats-kpi-repos", fmt(repos));
    }
    if (papers > 0) {
      setText("kpi-papers", fmt(papers));
      setText("badge-papers", fmtCompactNum(papers));
      setText("stats-kpi-papers", fmt(papers));
    }
    if (researchers > 0) {
      setText("badge-researchers", fmt(researchers));
      setText("stats-kpi-researchers", fmt(researchers));
    }
    if (sm.growth_2026_ytd_x) {
      const ytd = `${sm.growth_2026_ytd_x}×`;
      setText("badge-growth", ytd);
      setText("stats-kpi-ytd", ytd);
    }
    const dblDays = sm.doubling_time_30d_days || sm.q4_2026_doubling_time_days;
    if (dblDays) {
      setText("stats-kpi-double", `${dblDays} d`);
    }
    if (targets > 0) {
      setText("badge-leaderboard", fmt(targets));
      setText("stats-kpi-targets", fmt(targets));
    }
    if (state.repos.length > 0) {
      const vStats = computeAppliedVerticals();
      const badgeVert = document.getElementById("badge-verticals");
      if (badgeVert && vStats.uniqueRepos > 0) {
        badgeVert.textContent = fmt(vStats.uniqueRepos);
        badgeVert.title = `${fmt(vStats.uniqueRepos)} applied-vertical repositories across ${vStats.items.length} verticals (${fmtCompactNum(vStats.totalFiles)} Lean files)`;
      }
    }
    updateHeroTitle();
  }

  /* Hydrate Header, KPIs, Domains, Repos, Right Rail */
  function hydrateOverview() {
    const s = state.summary || {};
    const lean4 = s.lean4_total_files || state.liveLean4Files;
    const papers = s.total_formalized_papers || 28195;
    const reposN = s.total_repositories || 468;
    const idxBytes = s.index_gz_bytes || 7145862;
    const upLeanKb = s.upstream_size_kb_lean4 || 5262700;
    const compX = Math.round((upLeanKb * 1024) / Math.max(1, idxBytes));

    state.liveLean4Files = lean4;
    syncAllLiveStats();
    const heroSubEl = document.getElementById("hero-sub");
    if (heroSubEl) {
      heroSubEl.textContent = `MIT CBA GigaLean Directory · ${fmt(reposN)} proof repositories · ${fmt(papers)}+ formalized papers`;
    }

    const kpiCompEl = document.getElementById("kpi-comp");
    if (kpiCompEl) kpiCompEl.textContent = `${compX}×`;
    document.getElementById("live-sync-tag").textContent = `Synced ${s.checked_at_utc || "live"}`;

    const pulseDeltaEl = document.getElementById("pulse-delta");
    if (pulseDeltaEl) {
      const deltas = s.deltas_since_previous || {};
      pulseDeltaEl.textContent = `+${fmt(deltas.lean4_files_delta ?? 0)} Lean 4 files`;
      document.getElementById("pulse-sub").textContent = `+${fmt(deltas.papers_delta ?? 0)} papers · ${(s.truncated_repositories || []).length} truncations`;
      document.getElementById("pulse-mega").textContent = `${fmt(s.megatheorem_decl_files || 588)} @[megatheorem] files`;
    }

    // Populate domain selectors
    const doms = state.taxonomy.domains || [];
    const domainOpts = doms.map((d) => `<option value="${esc(d.slug)}">${esc(d.label)} (${fmt(d.formal_files)})</option>`).join("");
    document.getElementById("paper-domain").innerHTML = `<option value="">All ${doms.length} domains</option>` + domainOpts;
    document.getElementById("sub-domain").innerHTML = domainOpts;

    // Populate repo filters & shard selector ranked strictly by proof file count
    const tiers = [...new Set(state.repos.map((r) => r.tier))];
    const assts = [...new Set(state.repos.map((r) => r.proof_assistant))];
    document.getElementById("repo-tier").innerHTML =
      `<option value="">All tiers</option>` + tiers.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join("");
    document.getElementById("repo-asst").innerHTML =
      `<option value="">All assistants</option>` + assts.map((a) => `<option value="${esc(a)}">${esc(a)}</option>`).join("");

    const sortedByProofs = [...state.repos].sort(
      (a, b) => (b.formal_files || 0) - (a.formal_files || 0) || a.full_name.localeCompare(b.full_name)
    );
    document.getElementById("mod-repo").innerHTML = sortedByProofs
      .map((r) => `<option value="${esc(r.full_name)}">${esc(r.full_name)} (${fmt(r.formal_files)} files)</option>`)
      .join("");

    // Right rail top repos ranked strictly by number of formal proof files
    const railRepos = sortedByProofs.slice(0, 6);

    document.getElementById("rail-top-repos").innerHTML = railRepos
      .map(
        (r) => `
      <div class="repo-row">
        <div class="repo-row-info">
          <div class="repo-row-name" title="${esc(r.full_name)}">${esc(r.full_name.split("/")[1])}</div>
          <div class="repo-row-sub">${fmt(r.formal_files)} ${esc(r.proof_assistant)} files · ${(r.head_sha || "").slice(0, 7)}</div>
        </div>
        <button class="btn tinted sm" type="button" data-open-shard="${esc(r.full_name)}">Inspect</button>
      </div>`
      )
      .join("");

    const palomarCount = state.repos.filter((r) => isPalomarVerified(r)).length;
    const palBtn = document.getElementById("repo-palomar-btn");
    if (palBtn) {
      palBtn.textContent = palomarCount ? `✓ Palomar Verified (${fmt(palomarCount)})` : "✓ Palomar Verified";
      palBtn.style.display = palomarCount ? "" : "none";
    }
    const diffoCount = state.repos.filter((r) => isDiffoAudited(r)).length;
    const diffoBtn = document.getElementById("repo-diffo-btn");
    if (diffoBtn) {
      diffoBtn.textContent = diffoCount ? `✓ Diffo Audited (${fmt(diffoCount)})` : "✓ Diffo Audited";
      diffoBtn.style.display = diffoCount ? "" : "none";
    }

    renderRepos();
    renderAppliedVerticals();
    renderExplore();
  }

  function computeAppliedVerticals() {
    const items = APPLIED_VERTICALS.map((v) => {
      const byRepo = new Map();
      const curatedSet = new Set(v.repos || []);
      const primaryDomains = new Set(v.primaryDomains || []);

      for (const name of curatedSet) {
        const r = state.reposByName.get(name);
        if (r?.shard_files?.length) {
          byRepo.set(r.full_name, { ...r, _isWhole: true });
        }
      }

      for (const r of state.repos) {
        if (!r?.shard_files?.length) continue;
        const fn = r.full_name;
        const excluded = Boolean(v.excludePattern && v.excludePattern.test(fn));
        if (v.domain && r.domain_counts?.[v.domain] > 0) {
          if (!byRepo.has(fn)) {
            byRepo.set(fn, { ...r, formal_files: r.domain_counts[v.domain], _isWhole: false });
          }
        }
        if (excluded || byRepo.has(fn)) continue;
        if (
          (primaryDomains.size && primaryDomains.has(r.primary_domain)) ||
          (v.matchPattern && v.matchPattern.test(fn))
        ) {
          byRepo.set(fn, { ...r, _isWhole: true });
        }
      }

      const featured = [...byRepo.values()];
      const files = featured.reduce((total, r) => total + (r.formal_files || 0), 0);
      return { ...v, featured, files, repoCount: featured.length };
    }).filter((v) => v.repoCount > 0);

    const wholeRepos = new Set();
    const allRepoNames = new Set();
    for (const v of items) {
      for (const r of v.featured) {
        allRepoNames.add(r.full_name);
        if (r._isWhole) wholeRepos.add(r.full_name);
      }
    }
    let totalFiles = 0;
    for (const name of wholeRepos) {
      totalFiles += state.reposByName.get(name)?.formal_files || 0;
    }
    for (const v of items) {
      for (const r of v.featured) {
        if (!r._isWhole && !wholeRepos.has(r.full_name)) {
          totalFiles += r.formal_files || 0;
        }
      }
    }
    return { items, uniqueRepos: allRepoNames.size, totalFiles };
  }

  function renderAppliedVerticals() {
    const cardsEl = document.getElementById("applied-vertical-cards");
    const statusEl = document.getElementById("verticals-status");
    const badgeEl = document.getElementById("badge-verticals");
    if (!cardsEl) return;

    const filterQ = (document.getElementById("verticals-q")?.value || "").trim().toLowerCase();
    const sortMode = state.verticalsSort === "repos" ? "repos" : "size";

    const { items, uniqueRepos: allUniqueRepos, totalFiles: allTotalFiles } = computeAppliedVerticals();

    if (badgeEl && allUniqueRepos > 0) {
      badgeEl.textContent = fmt(allUniqueRepos);
      badgeEl.title = `${fmt(allUniqueRepos)} applied-vertical repositories across ${items.length} verticals (${fmtCompactNum(allTotalFiles)} Lean files)`;
    }

    const filtered = filterQ
      ? items.filter(
          (v) =>
            v.label.toLowerCase().includes(filterQ) ||
            v.description.toLowerCase().includes(filterQ) ||
            v.featured.some((r) => r.full_name.toLowerCase().includes(filterQ))
        )
      : items;

    filtered.sort((a, b) =>
      sortMode === "repos"
        ? b.repoCount - a.repoCount || b.files - a.files || a.label.localeCompare(b.label)
        : b.files - a.files || b.repoCount - a.repoCount || a.label.localeCompare(b.label)
    );

    const wholeRepos = new Set();
    const uniqueRepoSet = new Set();
    for (const v of filtered) {
      for (const r of v.featured) {
        uniqueRepoSet.add(r.full_name);
        if (r._isWhole) wholeRepos.add(r.full_name);
      }
    }
    const uniqueRepos = uniqueRepoSet.size;
    let totalFiles = 0;
    for (const name of wholeRepos) {
      totalFiles += state.reposByName.get(name)?.formal_files || 0;
    }
    for (const v of filtered) {
      for (const r of v.featured) {
        if (!r._isWhole && !wholeRepos.has(r.full_name)) {
          totalFiles += r.formal_files || 0;
        }
      }
    }
    const maxMetric = Math.max(1, ...filtered.map((v) => (sortMode === "repos" ? v.repoCount : v.files)));

    if (statusEl) {
      statusEl.textContent = `Showing ${filtered.length} applied & commercial verticals · ${fmt(totalFiles)} Lean files across ${fmt(uniqueRepos)} tracked repositories · sorted by ${sortMode === "repos" ? "repository count" : "size"}`;
    }

    if (!filtered.length) {
      cardsEl.innerHTML = `<div class="panel-card" style="grid-column:1 / -1;">No applied vertical matched <strong>${esc(filterQ)}</strong>.</div>`;
      return;
    }

    cardsEl.innerHTML = filtered
      .map(({ id, label, description, domain, featured, files, repoCount, sampleRepo, samplePath }) => {
        const hasSampleRepo = featured.some((r) => r.full_name === sampleRepo);
        const metricVal = sortMode === "repos" ? repoCount : files;
        const barW = Math.max(3, (100 * metricVal) / maxMetric).toFixed(1);
        const badgeText = sortMode === "repos" ? `${fmt(repoCount)} repos` : `${fmt(files)}`;
        const sortedRepos = [...featured].sort((a, b) => (b.formal_files || 0) - (a.formal_files || 0));
        const isExpanded = state.expandedVerticals.has(id) || Boolean(filterQ);
        const visibleRepos = isExpanded ? sortedRepos : sortedRepos.slice(0, 10);
        const hiddenCount = sortedRepos.length - visibleRepos.length;
        return `
        <article class="domain-card">
          <div>
            <div class="domain-card-head">
              <h3 class="domain-card-title">${esc(label)}</h3>
              <span class="domain-count">${badgeText}</span>
            </div>
            <div class="bar-track" style="margin:8px 0 8px;"><div class="bar-fill" style="width:${barW}%"></div></div>
            <p class="domain-card-desc">${esc(description)}</p>
          </div>
          <div>
            <div class="domain-meta-row" style="margin-bottom:8px;">
              <span>${fmt(files)} Lean files</span>
              <span>·</span>
              <span>${fmt(repoCount)} tracked ${repoCount === 1 ? "repo" : "repos"}</span>
            </div>
            <div class="domain-card-actions">
              ${visibleRepos
                .map(
                  (r) => `
                <button class="act-pill" type="button" data-open-shard="${esc(r.full_name)}" data-shard-q="${esc(r._isWhole ? "" : (domain || ""))}"
                  title="${esc(r.full_name)} (${fmt(r.formal_files)} files)"
                  aria-label="Browse module shards for ${esc(r.full_name)}">${esc(r.full_name.split("/")[1])}</button>
              `
                )
                .join("")}
              ${
                hiddenCount > 0
                  ? `<button class="act-pill" type="button" data-toggle-vertical="${esc(id)}">+${fmt(hiddenCount)} more</button>`
                  : sortedRepos.length > 10 && !filterQ
                  ? `<button class="act-pill" type="button" data-toggle-vertical="${esc(id)}">Show fewer</button>`
                  : ""
              }
              ${
                hasSampleRepo
                  ? `<button class="act-pill" type="button" data-slice-repo="${esc(sampleRepo)}"
                data-slice-path="${esc(samplePath)}">Inspect proof</button>`
                  : ""
              }
            </div>
          </div>
        </article>`;
      })
      .join("");
  }

  /* Explore Feed (All formal proof domains sorted by size or repo count + live search) */
  async function renderExplore() {
    const feedEl = document.getElementById("explore-feed");
    const statusEl = document.getElementById("explore-status");
    const sortControlsEl = document.getElementById("explore-sort-controls");
    const q = state.searchQuery.trim();
    const tier = state.tierFilter;

    if (sortControlsEl) sortControlsEl.style.display = q ? "none" : "inline-flex";

    if (q) {
      // If local/hosted FTS5 API is connected, run sub-10ms live FTS5 search!
      if (state.apiOnline) {
        const filterParts = [];
        if (state.t0Only) filterParts.push("T0 verified only");
        else if (state.sorryFree) filterParts.push("sorry-free only");
        else filterParts.push("including sorry");
        const filterNote = filterParts.join(", ");
        statusEl.textContent = `Searching ${fmt(state.summary?.grand_total_formal_files || 0)} modules via SQLite FTS5 for "${q}" (${filterNote})...`;
        try {
          const params = new URLSearchParams({
            q,
            limit: "25",
            sorry_free: state.sorryFree ? "true" : "false",
            t0_only: state.t0Only ? "true" : "false",
          });
          if (tier) params.set("tier", tier);
          const resp = await fetch(`${getApiBase()}/api/v1/search?${params.toString()}`);
          const data = await resp.json();
          const hits = data.results || [];
          statusEl.textContent = `FTS5 returned ${hits.length} ranked formal proof hits for "${q}" (${filterNote}).`;
          feedEl.innerHTML = hits.length
            ? hits.map((h) => renderFtsHitCard(h)).join("")
            : `<div class="panel-card">No FTS5 hits found for <strong>${esc(q)}</strong>${state.t0Only ? ` with <strong>T0 verified only</strong> enabled. <button class="btn sm" type="button" data-disable-t0-only style="margin-left:8px;">Show all indexed proofs</button>` : state.sorryFree ? ` with <strong>Sorry-free only</strong> enabled. <button class="btn sm" type="button" data-disable-sorry-free style="margin-left:8px;">Include proofs with sorry</button>` : ". Try switching to Formal Papers or clearing tier filters."}</div>`;
          return;
        } catch {
          // fallback to static client search
        }
      }

      // Static CDN search across curated cards, 77 repos, and 25,259+ papers!
      statusEl.textContent = `Searching repositories & formalized papers for "${q}"...`;
      const ql = q.toLowerCase();
      const matchedRepos = state.repos.filter(
        (r) =>
          (!tier || r.tier === tier) &&
          (r.full_name.toLowerCase().includes(ql) ||
            (r.notes || "").toLowerCase().includes(ql) ||
            (r.primary_domain || "").toLowerCase().includes(ql))
      );

      if (!state.papers) {
        try {
          state.papers = await fetchGzipJsonl("index/papers.jsonl.gz");
        } catch {
          state.papers = [];
        }
      }
      const matchedPapers = state.papers
        .filter(
          (p) =>
            p.paper_id.toLowerCase().includes(ql) ||
            p.repo.toLowerCase().includes(ql) ||
            (p.primary_domain || "").toLowerCase().includes(ql) ||
            (p.subarea || "").toLowerCase().includes(ql)
        )
        .slice(0, 20);

      const cards = [];
      matchedRepos.slice(0, 8).forEach((r) => cards.push(renderRepoFeedCard(r)));
      matchedPapers.forEach((p) => cards.push(renderPaperFeedCard(p)));

      statusEl.textContent = `Found ${matchedRepos.length} repositories and ${matchedPapers.length}${matchedPapers.length === 20 ? "+" : ""} papers matching "${q}".`;
      feedEl.innerHTML = cards.length
        ? cards.join("")
        : `<div class="panel-card">No direct repo/paper match for <strong>${esc(q)}</strong> in static index. Open <strong>Module Shards</strong> to search inside individual repository files, or connect the local FTS5 MCP server for full 412k-file search.</div>`;
      return;
    }

    // Default Explore feed: all auto-classified formal proof domains (including applied & commercial)
    const allDomains = state.taxonomy.domains || [];
    const tierRepos = tier ? state.repos.filter((r) => r.tier === tier) : state.repos;
    const tierCountsByDomain = new Map();
    const tierReposByDomain = new Map();
    if (tier) {
      for (const r of tierRepos) {
        const dc = r.domain_counts || {};
        for (const [slug, cnt] of Object.entries(dc)) {
          if (cnt > 0) {
            tierCountsByDomain.set(slug, (tierCountsByDomain.get(slug) || 0) + cnt);
            tierReposByDomain.set(slug, (tierReposByDomain.get(slug) || 0) + 1);
          }
        }
      }
    }

    const sortMode = state.exploreSort === "repos" ? "repos" : "size";
    const domains = allDomains
      .map((d) => ({
        ...d,
        active_files: tier ? tierCountsByDomain.get(d.slug) || 0 : d.formal_files || 0,
        active_repos: tier ? tierReposByDomain.get(d.slug) || 0 : d.repo_count || 0,
      }))
      .filter((d) => d.active_files > 0)
      .sort((a, b) =>
        sortMode === "repos"
          ? b.active_repos - a.active_repos || b.active_files - a.active_files || a.label.localeCompare(b.label)
          : b.active_files - a.active_files || b.active_repos - a.active_repos || a.label.localeCompare(b.label)
      );

    const grand = Math.max(1, domains.reduce((acc, d) => acc + d.active_files, 0));
    const maxMetric = Math.max(
      1,
      ...domains.map((d) => (sortMode === "repos" ? d.active_repos : d.active_files))
    );

    statusEl.textContent = `Explore ${domains.length} formal proof domains${tier ? ` in "${tier}"` : ""} · ${fmt(grand)} indexed modules · sorted by ${sortMode === "repos" ? "number of repos" : "size"}`;
    feedEl.innerHTML = `<div class="domain-grid">${domains
      .map((d) => {
        const pct = ((100 * d.active_files) / grand).toFixed(1);
        const metricVal = sortMode === "repos" ? d.active_repos : d.active_files;
        const barW = Math.max(3, (100 * metricVal) / maxMetric).toFixed(1);
        const badgeText = sortMode === "repos" ? `${fmt(d.active_repos)} repos` : fmt(d.active_files);
        const topRepo = (d.top_repos || [])[0]?.repo || "";
        const sample = (d.sample_modules || []).find((m) => m.repo && m.path);
        const dirUrl = `${GITHUB_REPO}/blob/main/directory/by-domain/${encodeURIComponent(d.slug)}.md`;
        return `
        <article class="domain-card">
          <div>
            <div class="domain-card-head">
              <h3 class="domain-card-title">
                <a href="#papers" data-domain-jump="${esc(d.slug)}">${esc(d.label)}</a>
              </h3>
              <span class="domain-count">${badgeText}</span>
            </div>
            <div class="bar-track" style="margin:8px 0 8px;"><div class="bar-fill" style="width:${barW}%"></div></div>
            <p class="domain-card-desc">${esc(d.description || "")}</p>
          </div>
          <div>
            <div class="domain-meta-row" style="margin-bottom:8px;">
              <span>${sortMode === "repos" ? `${fmt(d.active_files)} files (${pct}%)` : `${pct}% of corpus`}</span>
              <span>·</span>
              <span>${fmt(d.active_repos)} repos</span>
              ${topRepo ? `<span>·</span><span class="tag mono" style="padding:1px 7px;">${esc(topRepo.split("/")[1])}</span>` : ""}
            </div>
            <div class="domain-card-actions">
              <button class="act-pill" type="button" data-domain-jump="${esc(d.slug)}">Papers</button>
              ${topRepo ? `<button class="act-pill" type="button" data-open-shard="${esc(topRepo)}" data-shard-q="${esc(d.slug)}">Shards</button>` : ""}
              ${sample ? `<button class="act-pill" type="button" data-slice-repo="${esc(sample.repo)}" data-slice-path="${esc(sample.path)}">Sample Decl</button>` : ""}
              <a class="act-pill" href="${esc(dirUrl)}" target="_blank" rel="noopener">Index ↗</a>
            </div>
          </div>
        </article>`;
      })
      .join("")}</div>`;
  }

  function renderAuthorChips(repoName) {
    if (!repoName) return "";
    const list = state.repoResearchers[repoName];
    if (!list || !list.length) return "";
    const roleLabel = {
      paper_author: "Author",
      formalizer: "Formalizer",
      repo_owner: "Owner",
      git_author: "Contributor",
      lean_header_author: "Author",
      submitter: "Submitter",
    };
    return `<div class="author-chips-row">${list
      .slice(0, 4)
      .map(
        (r) => `
      <button class="author-chip" type="button" data-open-profile="${esc(r.handle)}" title="Open @${esc(r.handle)} researcher profile">
        ${profileUrl(r.avatar_url) ? `<img src="${esc(profileUrl(r.avatar_url))}" alt="" loading="lazy" />` : ""}
        <span>${esc(r.display_name || r.handle)}</span>
        <span style="color:var(--taste-ink-soft);font-weight:500;">${esc(roleLabel[r.role] || r.role || "")}</span>
      </button>`
      )
      .join("")}</div>`;
  }

  function isPalomarVerified(r) {
    return Boolean(r && (r.palomar_verified || r.discovery_source === "palomar_registry"));
  }

  function renderPalomarBadge(r) {
    if (!isPalomarVerified(r)) return "";
    const href = r.palomar_url || `https://palomar-registry.org/?q=${encodeURIComponent(r.full_name || "")}`;
    const n = Number(r.palomar_entries_count || 0);
    const trust = r.palomar_trust === "qualified" ? "qualified" : "high-trust";
    const tip =
      n > 1
        ? `Multi-kernel verified on Palomar Registry (${n} ${trust} entries)`
        : `Multi-kernel verified on Palomar Registry (${trust}${r.palomar_latest_id ? ` · ${r.palomar_latest_id}` : ""})`;
    return `<a class="tag palomar" href="${esc(href)}" target="_blank" rel="noopener" title="${esc(tip)}">✓ Palomar Verified ↗</a>`;
  }

  function isDiffoAudited(r) {
    return Boolean(r && (r.diffo_audited || r.has_diffo_config));
  }

  function renderDiffoBadge(r) {
    if (!isDiffoAudited(r)) return "";
    const href = r.diffo_report_url || "https://github.com/pae-labs/Diffo/blob/main/docs/trophies/README.md";
    if (!r.diffo_audited && r.has_diffo_config) {
      return `<a class="tag diffo" href="${esc(r.html_url || href)}" target="_blank" rel="noopener" title="Contains diffo.toml differential testing harness">Diffo Harness</a>`;
    }
    const st = String(r.diffo_status || "audited");
    const tip = r.diffo_summary || "Differentially audited with Diffo (Lean model vs. target code)";
    if (st === "findings") {
      const n = Number(r.diffo_discrepancies || 0);
      const label = n > 0 ? `⚠ Diffo Audited (${n} ${n === 1 ? "finding" : "findings"}) ↗` : "⚠ Diffo Findings ↗";
      return `<a class="tag diffo-findings" href="${esc(href)}" target="_blank" rel="noopener" title="${esc(tip)}">${label}</a>`;
    }
    return `<a class="tag diffo" href="${esc(href)}" target="_blank" rel="noopener" title="${esc(tip)}">✓ Diffo Audited ↗</a>`;
  }

  function renderIntegrityBadge(r) {
    if (!r) return "";
    const st = String(r.integrity_status || "");
    if (!st || st === "clean") return "";
    const sha = r.head_sha || r.default_branch || "main";
    let href = "api/integrity_audit.json";
    if (r.integrity_sample && r.full_name) {
      const m = /^(.+):L(\d+)$/.exec(r.integrity_sample);
      if (m) {
        href = `https://github.com/${r.full_name}/blob/${sha}/${m[1]}#L${m[2]}`;
      }
    }
    const tip = r.integrity_summary || (r.integrity_flags || []).join(", ");
    if (st === "alert") {
      return `<a class="tag integrity-alert" href="${esc(href)}" target="_blank" rel="noopener" title="${esc(`Layer-1 Integrity Alert: ${tip}`)}">⚠ Integrity Alert ↗</a>`;
    }
    if (st === "caution") {
      const n = (r.integrity_flags || []).filter((f) => ["custom_axioms", "vacuous_true", "implemented_by_or_extern"].includes(f)).length || 1;
      return `<a class="tag integrity-caution" href="${esc(href)}" target="_blank" rel="noopener" title="${esc(`Layer-1 Caution: ${tip}`)}">⚑ Caution (${n}) ↗</a>`;
    }
    if (st === "fixtures") {
      return `<a class="tag integrity-fixture" href="${esc(href)}" target="_blank" rel="noopener" title="${esc(`Neutral: ${tip} (confined to test/bench/redteam directories)`) }">Test / Red-Team Fixtures</a>`;
    }
    return "";
  }

  function renderAssuranceBadge(h) {
    if (!h) return "";
    const lvl = h.assurance_level || "";
    if (lvl === "T0" || h.t0_verified) {
      const apiBase = getApiBase() || "https://api.gigalean.org";
      const rel = h.t0_receipt_url || (h.cone_sha256 ? `/api/v1/t0/receipt?cone=${encodeURIComponent(h.cone_sha256)}` : "");
      const href = rel ? (rel.startsWith("http") ? rel : `${apiBase}${rel}`) : "";
      const mode = h.t0_verification_mode === "t0_replayed" ? "T0 Replayed" : "T0 Verified";
      const lane = h.t0_lane ? ` · ${h.t0_lane}` : "";
      const coneTip = h.cone_sha256 ? ` · cone ${String(h.cone_sha256).slice(0, 12)}…` : "";
      const tip = `Lean 4 kernel verified (${mode}${lane}${coneTip}) — click to inspect signed Ed25519 receipt`;
      if (href) {
        return `<a class="tag t0-verified" href="${esc(href)}" target="_blank" rel="noopener" title="${esc(tip)}">✓ ${esc(mode)} ↗</a>`;
      }
      return `<span class="tag t0-verified" title="${esc(tip)}">✓ ${esc(mode)}</span>`;
    }
    if (lvl === "T3-transitive-clean") {
      return `<span class="tag t3-clean" title="Transitive import DAG audited clean (zero local or transitive sorry/axiom/unsafe)">T3 Clean</span>`;
    }
    if (lvl === "T3-sorry") {
      return `<span class="tag warn" title="Transitive import DAG contains a local or imported sorry, non-standard axiom, or unsafe declaration">T3 Sorry/Axiom</span>`;
    }
    return "";
  }

  function renderFtsHitCard(h) {
    const sha = (h.head_sha || "").slice(0, 8);
    const id = `${h.repo}:${h.path}`;
    const saved = isSaved(id);
    const repoRec = state.reposByName.get(h.repo);
    return `
    <article class="feed-card">
      <h3 class="card-title"><a href="${esc(h.blob_url)}" target="_blank" rel="noopener"><code>${esc(h.module || h.path)}</code></a></h3>
      <div class="card-meta">
        <span class="tag crimson">${esc((h.assistant || "lean4").toUpperCase())}</span>
        ${renderAssuranceBadge(h)}
        ${renderPalomarBadge(repoRec)}
        ${renderDiffoBadge(repoRec)}
        ${renderIntegrityBadge(repoRec)}
        <span class="tag">${esc(h.domain)}</span>
        <span class="tag mono">${esc(h.repo)}@${esc(sha)}</span>
        ${h.sorry_free === false ? `<span class="tag warn">contains sorry${h.sorry_count ? ` (${fmt(h.sorry_count)})` : ""}</span>` : ""}
        ${h.paper_id ? `<span class="tag good mono">${esc(h.paper_id)}</span>` : ""}
      </div>
      ${renderAuthorChips(h.repo)}
      <p class="card-desc" style="font-family:var(--taste-mono);font-size:12.5px;color:var(--taste-ink-soft);">${esc(h.path)}</p>
      <div class="card-footer">
        <div class="footer-left">
          <button class="act-pill" type="button" data-slice-repo="${esc(h.repo)}" data-slice-path="${esc(h.path)}">Slice Decls (RLM)</button>
          <button class="act-pill ${saved ? "saved" : ""}" type="button" data-save-custom='${esc(JSON.stringify({ id, title: h.path, repo: h.repo, url: h.blob_url, domain: h.domain }))}'>${saved ? "★ Saved" : "☆ Save"}</button>
          <button class="act-pill" type="button" data-copy-vbm="${esc(h.repo)}:${esc(h.path)}@${esc(h.head_sha || sha)}">Copy VBM Ref</button>
        </div>
        <div class="footer-right">
          ${arxivLinks(h.paper_id)}
          <a class="act-pill" href="${esc(h.blob_url)}" target="_blank" rel="noopener">Source ↗</a>
        </div>
      </div>
    </article>`;
  }

  function renderRepoFeedCard(r) {
    const sha = (r.head_sha || "").slice(0, 8) || "main";
    return `
    <article class="feed-card">
      <h3 class="card-title"><a href="${esc(r.html_url)}" target="_blank" rel="noopener">${esc(r.full_name)}</a></h3>
      <div class="card-meta">
        <span class="tag crimson">${esc(r.proof_assistant.toUpperCase())}</span>
        ${renderPalomarBadge(r)}
        ${renderDiffoBadge(r)}
        ${renderIntegrityBadge(r)}
        <span class="tag">${esc(r.tier)}</span>
        <span class="tag">${esc(r.primary_domain || "")}</span>
        <span class="tag mono">SHA ${esc(sha)}</span>
        <span>${fmt(r.formal_files)} formal files</span>
      </div>
      ${renderAuthorChips(r.full_name)}
      <p class="card-desc">${esc(r.notes || r.description || "Tracked formal mathematics repository in MIT CBA GigaLean.")}</p>
      <div class="card-footer">
        <div class="footer-left">
          <button class="act-pill" type="button" data-open-shard="${esc(r.full_name)}">Browse ${fmt(r.formal_files)} Files</button>
          <button class="act-pill" type="button" data-copy-vbm="${esc(r.full_name)}@${esc(r.head_sha || sha)}">Copy SHA Ref</button>
        </div>
        <div class="footer-right">
          <a class="act-pill" href="${esc(r.html_url)}" target="_blank" rel="noopener">GitHub ↗</a>
        </div>
      </div>
    </article>`;
  }

  function renderPaperFeedCard(p) {
    const id = `paper:${p.paper_id}`;
    const saved = isSaved(id);
    return `
    <article class="feed-card">
      <h3 class="card-title"><a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.paper_id)}</a></h3>
      <div class="card-meta">
        <span class="tag crimson">${esc(p.primary_domain)}</span>
        <span class="tag mono">${esc(p.repo)}</span>
        ${p.subarea ? `<span class="tag">${esc(p.subarea)}</span>` : ""}
        <span>${fmt(p.file_count)} formal files</span>
      </div>
      ${renderAuthorChips(p.repo)}
      <div class="card-footer">
        <div class="footer-left">
          <a class="act-pill" href="${esc(p.url)}" target="_blank" rel="noopener">Open Lean Proof ↗</a>
          ${arxivLinks(p.paper_id)}
          <button class="act-pill ${saved ? "saved" : ""}" type="button" data-save-custom='${esc(JSON.stringify({ id, title: p.paper_id, repo: p.repo, url: p.url, domain: p.primary_domain }))}'>${saved ? "★ Saved" : "☆ Save"}</button>
        </div>
        <div class="footer-right">
          <button class="act-pill" type="button" data-open-shard="${esc(p.repo)}" data-shard-q="${esc(p.paper_id.replace(/^(?:arXiv|journal|paper):/i, ""))}">Inspect Files</button>
        </div>
      </div>
    </article>`;
  }

  /* Google-style numbered pagination bar */
  function renderPager(el, totalItems, pageSize, currentPage, onPageChange) {
    if (!el) return;
    const totalPages = Math.max(1, Math.ceil(totalItems / pageSize));
    if (totalItems <= pageSize) {
      el.innerHTML = "";
      return;
    }
    const page = Math.max(1, Math.min(currentPage, totalPages));
    const start = (page - 1) * pageSize + 1;
    const end = Math.min(totalItems, page * pageSize);

    // Build compact Google-style page window: [1, ..., p-2, p-1, p, p+1, p+2, ..., totalPages]
    const pages = [];
    const add = (x) => {
      if (pages[pages.length - 1] !== x) pages.push(x);
    };
    add(1);
    if (page - 2 > 2) add("…");
    for (let i = Math.max(2, page - 2); i <= Math.min(totalPages - 1, page + 2); i++) add(i);
    if (page + 2 < totalPages - 1) add("…");
    if (totalPages > 1) add(totalPages);

    el.innerHTML = `
      <span class="pager-info">Showing ${fmt(start)}–${fmt(end)} of ${fmt(totalItems)} · Page ${fmt(page)} of ${fmt(totalPages)}</span>
      <div class="pager-controls">
        <button class="pager-btn" type="button" data-page="${page - 1}" ${page <= 1 ? "disabled" : ""}>← Prev</button>
        ${pages
          .map((p) =>
            p === "…"
              ? `<span class="pager-ellipsis">…</span>`
              : `<button class="pager-btn ${p === page ? "active" : ""}" type="button" data-page="${p}" ${p === page ? 'aria-current="page"' : ""}>${fmt(p)}</button>`
          )
          .join("")}
        <button class="pager-btn" type="button" data-page="${page + 1}" ${page >= totalPages ? "disabled" : ""}>Next →</button>
      </div>`;

    el.querySelectorAll("button[data-page]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = Number(btn.dataset.page);
        if (!Number.isFinite(next) || next < 1 || next > totalPages || next === page) return;
        onPageChange(next);
        el.closest(".panel-card")?.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
  }

  /* Formalized Papers View */
  async function renderPapers() {
    const statusEl = document.getElementById("paper-status");
    const listEl = document.getElementById("papers-list");
    const pagerEl = document.getElementById("paper-pager");
    if (!state.papers) {
      statusEl.textContent = "Decompressing index/papers.jsonl.gz in-browser...";
      try {
        state.papers = await fetchGzipJsonl("index/papers.jsonl.gz");
      } catch (err) {
        statusEl.textContent = `Could not load papers catalog: ${err.message}`;
        return;
      }
    }
    const q = (document.getElementById("paper-q").value || "").trim().toLowerCase();
    const dom = document.getElementById("paper-domain").value;
    const src = document.getElementById("paper-source").value;
    const matched = state.papers.filter(
      (p) =>
        (!dom || p.primary_domain === dom) &&
        (!src || p.paper_id.startsWith(src)) &&
        (!q ||
          p.paper_id.toLowerCase().includes(q) ||
          p.repo.toLowerCase().includes(q) ||
          (p.subarea || "").toLowerCase().includes(q))
    );
    const pageSize = 50;
    const totalPages = Math.max(1, Math.ceil(matched.length / pageSize));
    state.paperPage = Math.max(1, Math.min(state.paperPage || 1, totalPages));
    const startIdx = (state.paperPage - 1) * pageSize;
    const shown = matched.slice(startIdx, startIdx + pageSize);
    statusEl.textContent = matched.length
      ? `Matched ${fmt(matched.length)} of ${fmt(state.papers.length)} cataloged formalized papers & AFP entries (showing ${fmt(startIdx + 1)}–${fmt(startIdx + shown.length)}).`
      : `No papers matched your filter across ${fmt(state.papers.length)} entries.`;
    listEl.innerHTML = shown.map((p) => renderPaperFeedCard(p)).join("");
    renderPager(pagerEl, matched.length, pageSize, state.paperPage, (nextPage) => {
      state.paperPage = nextPage;
      renderPapers();
    });
  }

  async function loadBucketManifest() {
    if (state.bucketManifest !== undefined) return state.bucketManifest;
    try {
      const resp = await fetchRel("index/buckets/manifest.json");
      const ct = (resp.headers.get("content-type") || "").toLowerCase();
      if (!ct.includes("json")) {
        state.bucketManifest = null;
        return null;
      }
      const data = await resp.json();
      state.bucketManifest = data && data.repos ? data : null;
    } catch {
      state.bucketManifest = null;
    }
    return state.bucketManifest;
  }

  async function fetchBucketRows(bucketRel) {
    if (state.bucketCache.has(bucketRel)) {
      return state.bucketCache.get(bucketRel);
    }
    const rows = await fetchGzipJsonl(bucketRel);
    if (state.bucketCache.size >= 12) {
      const firstKey = state.bucketCache.keys().next().value;
      if (firstKey) state.bucketCache.delete(firstKey);
    }
    state.bucketCache.set(bucketRel, rows);
    return rows;
  }

  function buildRepoFileUrl(repo, fn, sha, relPath) {
    const base = (repo && repo.html_url) || `https://github.com/${fn}`;
    if (base.includes("gitlab.")) {
      return `${base}/-/blob/${sha}/${relPath}`;
    }
    if (base.includes("codeberg.org")) {
      return `${base}/src/commit/${sha}/${relPath}`;
    }
    return `${base}/blob/${sha}/${relPath}`;
  }

  /* Module Shards View (progressive first-shard render + concurrent batch streaming + pagination) */
  async function loadSelectedRepoShard() {
    const fn = document.getElementById("mod-repo").value;
    const q = (document.getElementById("mod-q").value || "").trim().toLowerCase();
    const repo = state.reposByName.get(fn);
    if (!repo) return;
    const statusEl = document.getElementById("mod-status");
    const bodyEl = document.getElementById("mod-body");
    const pagerEl = document.getElementById("mod-pager");
    const reqId = (state.shardReqId = (state.shardReqId || 0) + 1);
    const sha = repo.head_sha || repo.default_branch || "main";
    const pageSize = 100;

    const renderRows = (rows, loadingNote = "") => {
      if (state.shardReqId !== reqId) return;
      const matched = q
        ? rows.filter(
            (x) =>
              x.p.toLowerCase().includes(q) ||
              (x.s || "").toLowerCase().includes(q) ||
              (x.pid || "").toLowerCase().includes(q) ||
              (x.d || "").toLowerCase().includes(q)
          )
        : rows;
      const totalPages = Math.max(1, Math.ceil(matched.length / pageSize));
      state.modPage = Math.max(1, Math.min(state.modPage || 1, totalPages));
      const startIdx = (state.modPage - 1) * pageSize;
      const shown = matched.slice(startIdx, startIdx + pageSize);
      statusEl.textContent =
        (matched.length
          ? `Matched ${fmt(matched.length)} of ${fmt(rows.length)} files in ${fn} @ ${sha.slice(0, 8)} (showing ${fmt(startIdx + 1)}–${fmt(startIdx + shown.length)}).`
          : `Matched 0 of ${fmt(rows.length)} files in ${fn} @ ${sha.slice(0, 8)}.`) +
        (loadingNote ? ` ${loadingNote}` : "");

      if (!shown.length) {
        bodyEl.innerHTML = `<tr><td colspan="4" style="padding:20px;text-align:center;color:var(--taste-ink-soft);">${
          loadingNote || `No files matched "${esc(q)}" in ${esc(fn)}. Try clearing the filter box above.`
        }</td></tr>`;
        if (pagerEl) pagerEl.innerHTML = "";
        return;
      }

      bodyEl.innerHTML = shown
        .map((x) => {
          const url = buildRepoFileUrl(repo, fn, sha, x.p);
          return `<tr>
            <td>
              <a href="${esc(url)}" target="_blank" rel="noopener"><code style="word-break:break-all;">${esc(x.p)}</code></a>
              ${x.s ? `<div style="font-size:11.5px;color:var(--taste-ink-soft);">${esc(x.s)}</div>` : ""}
            </td>
            <td><span class="tag">${esc(x.d)}</span></td>
            <td><code style="font-size:11.5px;">${esc(x.pid || "—")}</code></td>
            <td class="num"><button class="btn tinted sm" type="button" data-slice-repo="${esc(fn)}" data-slice-path="${esc(x.p)}">Slice Decls</button></td>
          </tr>`;
        })
        .join("");

      renderPager(pagerEl, matched.length, pageSize, state.modPage, (nextPage) => {
        state.modPage = nextPage;
        renderRows(rows, loadingNote);
      });
    };

    const cached = state.shardCache.get(fn);
    if (cached) {
      renderRows(cached);
      return;
    }

    const shardFiles = repo.shard_files || [];
    if (!shardFiles.length) {
      statusEl.textContent = `No shard files indexed for ${fn}.`;
      bodyEl.innerHTML = `<tr><td colspan="4" style="padding:20px;text-align:center;color:var(--taste-ink-soft);">No shard files available for ${esc(fn)}.</td></tr>`;
      return;
    }

    const bucketManifest = await loadBucketManifest();
    if (state.shardReqId !== reqId) return;
    const bucketRel = bucketManifest && bucketManifest.repos ? bucketManifest.repos[fn] : null;
    if (bucketRel) {
      statusEl.textContent = `Decompressing packed shard bucket for ${fn}...`;
      bodyEl.innerHTML = `<tr><td colspan="4" style="padding:22px;text-align:center;color:var(--taste-ink-soft);">Loading ${esc(fn)} from packed shard bucket…</td></tr>`;
      try {
        const allBucketRows = await fetchBucketRows(bucketRel);
        if (state.shardReqId !== reqId) return;
        const rows = allBucketRows.filter((rec) => rec && rec.r === fn);
        state.shardCache.set(fn, rows);
        renderRows(rows);
        return;
      } catch {
        if (state.shardReqId !== reqId) return;
      }
    }

    statusEl.textContent = `Decompressing pinned gzip shard 1/${shardFiles.length} for ${fn}...`;
    bodyEl.innerHTML = `<tr><td colspan="4" style="padding:22px;text-align:center;color:var(--taste-ink-soft);">Loading ${esc(fn)} (${shardFiles.length} compressed shard${shardFiles.length === 1 ? "" : "s"})…</td></tr>`;

    const rows = [];
    try {
      // Load first shard immediately so rows appear in <300ms even for 190k-file repos
      rows.push(...(await fetchGzipJsonl(shardFiles[0])));
      if (state.shardReqId !== reqId) return;
      if (shardFiles.length === 1) {
        state.shardCache.set(fn, rows);
        renderRows(rows);
        return;
      }
      renderRows(rows, `(streaming shards 2–${shardFiles.length} in background…)`);

      // Stream remaining shards concurrently in batches of 3
      for (let i = 1; i < shardFiles.length; i += 3) {
        const batch = shardFiles.slice(i, i + 3);
        const chunks = await Promise.all(batch.map((sf) => fetchGzipJsonl(sf)));
        if (state.shardReqId !== reqId) return;
        for (const c of chunks) rows.push(...c);
        const doneN = Math.min(shardFiles.length, i + batch.length);
        renderRows(rows, doneN < shardFiles.length ? `(loaded ${doneN}/${shardFiles.length} shards…)` : "");
      }
      state.shardCache.set(fn, rows);
      renderRows(rows);
    } catch (err) {
      if (state.shardReqId !== reqId) return;
      statusEl.textContent = `Failed to load shard: ${err.message}`;
      bodyEl.innerHTML = `<tr><td colspan="4" style="padding:20px;text-align:center;color:var(--taste-accent);">Failed to load shard for ${esc(fn)}: ${esc(err.message)}</td></tr>`;
    }
  }

  /* Type & Declaration Search */
  function looksLikeTypeSearchQuery(q) {
    const s = (q || "").trim();
    return /^(?:\|-|⊢)/.test(s) || /(?:^|[\s,(])(?:\|-|⊢|\?[A-Za-z_]|->|→)/.test(s) || /"[^"]+"/.test(s);
  }

  async function hydrateTypeSearchMeta() {
    if (state.typeSearchManifest) return;
    let manifest = null;
    let fromLiveApi = false;
    const apiBase = getApiBase();
    if (apiBase) {
      try {
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), 3500);
        const resp = await fetch(`${apiBase}/api/v1/typesearch/stats?include_repos=1`, { signal: ctrl.signal });
        clearTimeout(timer);
        if (resp.ok) {
          manifest = await resp.json();
          fromLiveApi = true;
        }
      } catch {
        manifest = null;
      }
    }
    if (!manifest || !manifest.decl_count) {
      try {
        manifest = await fetchJson("index/decls_manifest.json");
      } catch {
        return;
      }
    }
    state.typeSearchManifest = manifest;
    if (manifest.decl_count && fromLiveApi) {
      state.liveDeclCount = manifest.decl_count;
    }
    syncAllLiveStats();
    const sel = document.getElementById("typesearch-repo");
    if (sel && Array.isArray(manifest.repositories)) {
      const opts = manifest.repositories
        .filter((r) => (r.decl_count || 0) > 0)
        .map((r) => `<option value="${esc(r.repo)}">${esc(r.repo)} (${fmt(r.decl_count)} decls)</option>`)
        .join("");
      sel.innerHTML = `<option value="">All ${manifest.repo_count || ""} indexed repos + Mathlib4</option>${opts}`;
    }
    const st = document.getElementById("typesearch-status");
    if (st && !(document.getElementById("typesearch-q")?.value || "").trim() && manifest.decl_count) {
      const compN = Number(manifest.compiled_decl_count || 0);
      const servedN = Number(manifest.declarations_served || 0);
      const compNote = compN > 0 ? ` · ${fmt(compN)} elaborated .olean types` : "";
      const servedNote = servedN > 0 ? ` · ${fmt(servedN)} declarations served` : "";
      st.textContent = `Ready · ${fmt(manifest.decl_count)} Lean 4 declarations indexed across ${manifest.repo_count} repositories${compNote}${servedNote} + live Mathlib4 (.olean) pass-through.`;
    }
  }

  function renderTypeSearchHitCard(h) {
    const isOlean = h.source === "loogle_olean";
    const shaShort = h.head_sha ? `@${h.head_sha.slice(0, 8)}` : "";
    const lineTag = h.line ? `:L${h.line}` : "";
    const sigText = `${h.kind && h.kind !== "declaration" ? `${h.kind} ` : ""}${h.name} ${h.type_sig || ""}`.trim();
    const canSlice = Boolean(h.repo && h.path);
    const vbmRef = `${h.repo}:${h.path || h.module || h.name}${h.head_sha ? `@${h.head_sha}` : ""}${h.line ? `#L${h.line}` : ""}`;
    const repoRec = state.reposByName.get(h.repo);
    const foundationBadge = h.is_cslib_core
      ? `<span class="tag good" title="CSLib Foundation Core (directly callable in CSLib projects)">CSLib Core</span>`
      : h.is_mathlib_core && !isOlean
        ? `<span class="tag good" title="Mathlib / Lean 4 Core (directly callable)">Mathlib/Core</span>`
        : h.is_foundation_core && !isOlean
          ? `<span class="tag good" title="Foundation Core (directly callable)">Foundation Core</span>`
          : "";
    const compiledBadge =
      !isOlean && (h.type_match_mode === "elaborated_olean" || h.elaborated_type)
        ? `<span class="tag palomar mono" title="${esc(h.elaborated_type ? `Elaborated .olean type: ${h.elaborated_type}` : "Matched against compiled .olean elaborated type")}">.olean type</span>`
        : "";
    const dupCount = Number(h.duplicate_count || 0);
    const alsoInList = Array.isArray(h.also_in)
      ? h.also_in
          .slice(0, 6)
          .map((m) => (typeof m === "string" ? m : m?.repo ? `${m.repo}${m.path ? `:${m.path}` : ""}` : ""))
          .filter(Boolean)
      : [];
    const mirrorBadge =
      dupCount > 1
        ? `<span class="tag mono" title="${esc(`Canonical hit deduplicated across ${dupCount} copies${alsoInList.length ? ` · also in: ${alsoInList.join(", ")}` : ""}`)}">+${fmt(dupCount - 1)} mirror${dupCount - 1 === 1 ? "" : "s"}</span>`
        : "";
    const showElabLine =
      Boolean(h.elaborated_type) &&
      String(h.elaborated_type).trim() !== String(h.type_sig || "").trim();
    return `
    <article class="feed-card">
      <h3 class="card-title"><a href="${esc(h.url)}" target="_blank" rel="noopener"><code>${esc(h.name)}</code></a></h3>
      <div class="card-meta">
        <span class="tag ${isOlean ? "good" : "crimson"}">${isOlean ? "Mathlib4 .olean" : "GigaLean Decl"}</span>
        ${foundationBadge}
        ${compiledBadge}
        ${mirrorBadge}
        ${renderAssuranceBadge(h)}
        ${renderPalomarBadge(repoRec)}
        ${renderDiffoBadge(repoRec)}
        ${renderIntegrityBadge(repoRec)}
        ${h.kind && h.kind !== "declaration" ? `<span class="tag mono">${esc(h.kind)}</span>` : ""}
        <span class="tag mono">${esc(h.repo)}${esc(shaShort)}${esc(lineTag)}</span>
        ${h.paper_id ? (h.paper_url ? `<a class="tag good" href="${esc(h.paper_url)}" target="_blank" rel="noopener" title="${esc(h.paper_title || h.paper_id)}">Paper: ${esc(h.paper_id)}${h.paper_ref ? ` · ${esc(h.paper_ref)}` : ""} ↗</a>` : `<span class="tag good">Paper: ${esc(h.paper_id)}</span>`) : ""}
        ${h.sorry_free === false ? `<span class="tag warn">contains sorry</span>` : ""}
        ${(h.attributes || []).slice(0, 3).map((a) => `<span class="tag mono">@[${esc(a)}]</span>`).join("")}
      </div>
      ${renderAuthorChips(h.repo)}
      <pre class="code-preview" style="margin:8px 0 8px;max-height:170px;overflow:auto;">${highlightLean(sigText)}</pre>
      ${showElabLine ? `<div style="font-size:11.5px;color:var(--taste-ink-soft);font-family:var(--taste-mono);margin:-2px 0 8px;overflow-x:auto;white-space:nowrap;" title="Compiled .olean elaborated type"><strong>.olean:</strong> ${esc(h.elaborated_type)}</div>` : ""}
      ${h.doc ? `<p class="card-desc" style="font-size:12.5px;margin:0 0 8px;">${esc(h.doc)}</p>` : ""}
      <div class="card-footer">
        <div class="footer-left">
          ${canSlice ? `<button class="act-pill" type="button" data-slice-repo="${esc(h.repo)}" data-slice-path="${esc(h.path)}">Slice Decls (RLM)</button>` : ""}
          <button class="act-pill" type="button" data-read-english="${esc(sigText)}">Read in English</button>
          <button class="act-pill" type="button" data-copy-vbm="${esc(vbmRef)}">Copy VBM Ref</button>
        </div>
        <div class="footer-right">
          ${h.module ? `<span class="tag mono" style="font-size:11px;">${esc(h.module)}</span>` : ""}
          <a class="act-pill" href="${esc(h.url)}" target="_blank" rel="noopener">Source ↗</a>
        </div>
      </div>
    </article>`;
  }

  async function runTypeSearch() {
    const qEl = document.getElementById("typesearch-q");
    const statusEl = document.getElementById("typesearch-status");
    const listEl = document.getElementById("typesearch-results");
    if (!qEl || !statusEl || !listEl) return;

    const q = qEl.value.trim();
    if (!q) {
      statusEl.textContent = "Enter a Type Search query (e.g. |- _ * _ = _ * _ or (?a -> ?b) -> List ?a -> List ?b).";
      listEl.innerHTML = "";
      return;
    }

    const repo = document.getElementById("typesearch-repo")?.value || "";
    const kind = document.getElementById("typesearch-kind")?.value || "";
    const includeUpstream = document.getElementById("typesearch-include-upstream")?.checked !== false;
    const preferCslib = document.getElementById("typesearch-prefer-cslib")?.checked ? "true" : "auto";
    const includeCompiled = document.getElementById("typesearch-include-compiled")?.checked !== false;
    const deduplicate = document.getElementById("typesearch-deduplicate")?.checked !== false;
    const sorryFree = Boolean(state.sorryFree);
    const t0Only = Boolean(state.t0Only);
    const reqId = (state.typeSearchReqId = (state.typeSearchReqId || 0) + 1);

    const filterLabel = t0Only ? "T0 verified only" : sorryFree ? "sorry-free only" : "including sorry";
    statusEl.textContent = `Running Type Search for ${q} (${filterLabel})...`;
    listEl.innerHTML = `<div style="padding:20px;text-align:center;color:var(--taste-ink-soft);">Searching GigaLean declaration shards${includeUpstream && !t0Only ? " + Mathlib4 (.olean)" : ""}…</div>`;

    const apiBase = getApiBase();
    let data = null;

    if (apiBase) {
      try {
        const params = new URLSearchParams({
          q,
          limit: "30",
          include_upstream: includeUpstream && !t0Only ? "true" : "false",
          sorry_free: sorryFree ? "true" : "false",
          t0_only: t0Only ? "true" : "false",
          prefer_cslib: preferCslib,
          include_compiled: includeCompiled ? "true" : "false",
          deduplicate: deduplicate ? "true" : "false",
        });
        if (repo) params.set("repo", repo);
        if (kind) params.set("kind", kind);
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), 30000);
        const resp = await fetch(`${apiBase}/api/v1/typesearch?${params.toString()}`, { signal: ctrl.signal });
        clearTimeout(timer);
        if (resp.ok) data = await resp.json();
      } catch {
        data = null;
      }
    }

    // Graceful browser fallback directly to external Mathlib4 .olean endpoint if API is unreachable
    if (!data && includeUpstream) {
      try {
        const resp = await fetch(`https://loogle.lean-lang.org/json?q=${encodeURIComponent(q)}`);
        if (resp.ok) {
          const raw = await resp.json();
          const hits = (raw.hits || []).slice(0, 30).map((it) => {
            const mod = it.module || "";
            const rel = mod ? `${mod.replace(/\./g, "/")}.lean` : "";
            const rName = mod.startsWith("Init.") || mod.startsWith("Lean.") || mod.startsWith("Std.")
              ? "leanprover/lean4"
              : mod.startsWith("Batteries.")
                ? "leanprover-community/batteries"
                : "leanprover-community/mathlib4";
            return {
              name: it.name || "",
              kind: "declaration",
              type_sig: (it.type || "").trim(),
              doc: it.doc || "",
              module: mod,
              repo: rName,
              path: rel,
              url: rel ? `https://github.com/${rName}/blob/${rName.endsWith("mathlib4") ? "master" : "main"}/${rel}` : `https://loogle.lean-lang.org/?q=${encodeURIComponent(q)}`,
              source: "loogle_olean",
            };
          });
          data = {
            query: q,
            count: hits.length,
            local_count: 0,
            loogle_count: hits.length,
            loogle_header: raw.header || raw.error || null,
            hits,
          };
        }
      } catch {
        // ignore
      }
    }

    if (state.typeSearchReqId !== reqId) return;

    if (!data) {
      statusEl.textContent = "Could not reach GigaLean Type Search API. Try again in a moment.";
      listEl.innerHTML = "";
      return;
    }

    const hits = data.hits || [];
    const idxStats = data.index_stats || {};
    const compHits = Number(data.compiled_count || 0);
    const compPart = compHits > 0 ? `, ${fmt(compHits)} elaborated .olean` : "";
    const statsNote = idxStats.decl_count ? ` · ${fmt(idxStats.decl_count)} local decls across ${idxStats.repo_count} repos` : "";
    const sfLabel = t0Only ? "T0 verified only" : sorryFree ? "sorry-free only" : "including sorry";
    statusEl.textContent = `Found ${fmt(hits.length)} matching declarations (${data.local_count || 0} GigaLean cross-repo${compPart}, ${data.loogle_count || 0} Mathlib4 .olean · ${sfLabel}${statsNote}).${data.loogle_header ? ` ${data.loogle_header}` : ""}`;

    if (apiBase && hits.length > 0 && state.typeSearchManifest && state.typeSearchManifest.declarations_served !== undefined) {
      state.typeSearchManifest.declarations_served = Number(state.typeSearchManifest.declarations_served || 0) + hits.length;
      state.typeSearchManifest.declarations_served_24h = Number(state.typeSearchManifest.declarations_served_24h || 0) + hits.length;
      syncAllLiveStats();
    }

    if (!hits.length) {
      listEl.innerHTML = `<div style="padding:20px;text-align:center;color:var(--taste-ink-soft);">No declarations matched <code>${esc(q)}</code>${t0Only ? ` with <strong>T0 verified only</strong> enabled. <button class="btn sm" type="button" data-disable-t0-only style="margin-left:8px;">Show all indexed declarations</button>` : sorryFree ? ` with <strong>Sorry-free only</strong> enabled. <button class="btn sm" type="button" data-disable-sorry-free style="margin-left:8px;">Include declarations with sorry</button>` : `. Try a broader constant name, <code>|- ...</code> conclusion pattern, or <code>"substring"</code>.`}</div>`;
      return;
    }
    listEl.innerHTML = hits.map(renderTypeSearchHitCard).join("");
  }

  /* Missing Lemma / Megatheorem Leaderboard */
  async function hydrateLeaderboardBadge() {
    if (state.leaderboard) return;
    try {
      const doc = await fetchJson("api/leaderboard.json");
      state.leaderboard = doc;
      state.leaderboardById = new Map((doc.entries || []).map((e) => [e.id, e]));
      syncAllLiveStats();
      if (state.activeView === "leaderboard") {
        populateLeaderboardFilters();
        renderLeaderboard();
      }
    } catch {
      // ignore on non-leaderboard views
    }
  }

  function populateLeaderboardFilters() {
    const doc = state.leaderboard;
    if (!doc) return;
    const s = doc.summary || {};
    const set = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };
    set("lb-kpi-mega", fmt(s.megatheorem_count || 0));
    set("lb-kpi-cor", fmt(s.total_downstream_corollaries || 0));
    set("lb-kpi-sorry", fmt(s.sorry_count || 0));
    set("lb-kpi-repos", fmt(s.repos_represented || 0));
    set("badge-leaderboard", fmt(s.total_entries || 0));
    set(
      "lb-updated-tag",
      doc.generated_at_utc ? `Synced ${doc.generated_at_utc.replace("T", " ").replace("Z", " UTC")}` : "SHA-pinned"
    );
    set(
      "lb-corpus-note",
      s.corpus_sorry_total
        ? `${fmt(s.corpus_sorry_total)} sorrys & ${fmt(s.paperlib_corollaries_indexed || s.total_downstream_corollaries || 0)} corollaries audited`
        : ""
    );
    set("lb-methodology", doc.methodology || "");

    const domSel = document.getElementById("lb-domain");
    if (domSel && domSel.options.length <= 1 && Array.isArray(doc.domains)) {
      domSel.innerHTML =
        `<option value="">All ${doc.domains.length} domains</option>` +
        doc.domains
          .map((d) => `<option value="${esc(d.domain)}">${esc(d.label)} (${fmt(d.entries)})</option>`)
          .join("");
    }

    const repoSel = document.getElementById("lb-repo");
    if (repoSel && repoSel.options.length <= 1 && Array.isArray(doc.repos)) {
      repoSel.innerHTML =
        `<option value="">All ${doc.repos.length} repositories</option>` +
        doc.repos
          .map((r) => `<option value="${esc(r.repo)}">${esc(r.repo)} (${fmt(r.entries)})</option>`)
          .join("");
    }
  }

  async function loadLeaderboard() {
    const statusEl = document.getElementById("lb-status");
    const listEl = document.getElementById("lb-list");
    if (!state.leaderboard) {
      if (statusEl) statusEl.textContent = "Loading Missing Lemma Leaderboard...";
      if (listEl) listEl.innerHTML = `<div style="padding:20px;text-align:center;color:var(--taste-ink-soft);">Loading ranked missing lemmas &amp; @[megatheorem] targets…</div>`;
      try {
        const doc = await fetchJson("api/leaderboard.json");
        state.leaderboard = doc;
        state.leaderboardById = new Map((doc.entries || []).map((e) => [e.id, e]));
      } catch (err) {
        if (statusEl) statusEl.textContent = `Could not load api/leaderboard.json (${err.message}).`;
        if (listEl) listEl.innerHTML = "";
        return;
      }
    }
    populateLeaderboardFilters();
    renderLeaderboard();
  }

  function renderLeaderboardCard(e, displayRank) {
    const shaShort = e.head_sha ? `@${e.head_sha.slice(0, 8)}` : "";
    const rankCls = displayRank === 1 ? "top-1" : displayRank <= 3 ? "top-3" : "";
    const kindBadge =
      e.kind === "megatheorem"
        ? `<span class="tag mega">@[megatheorem]</span>`
        : e.kind === "axiom"
          ? `<span class="tag axiom-tag">blueprint axiom</span>`
          : `<span class="tag warn">sorry · ${esc(e.decl_kind || "theorem")}</span>`;

    const fanoutParts = [];
    if (e.downstream_corollaries > 0) fanoutParts.push(`${fmt(e.downstream_corollaries)} corollaries`);
    if (e.downstream_files > 0) fanoutParts.push(`${fmt(e.downstream_files)} files`);
    if (!fanoutParts.length && e.downstream_refs > 0) fanoutParts.push(`${fmt(e.downstream_refs)} indexed refs`);
    const fanoutTag = fanoutParts.length ? `<span class="tag good">Unlocks ${esc(fanoutParts.join(" · "))}</span>` : "";

    const declKeyword = e.decl_kind || (e.kind === "megatheorem" ? "megatheorem" : e.kind === "axiom" ? "axiom" : "theorem");
    const sigText = `${declKeyword} ${e.name} ${e.type_sig || ""}`.trim();

    return `
    <article class="feed-card">
      <div class="lb-card-head">
        <div class="lb-title-wrap">
          <span class="lb-rank ${rankCls}">#${displayRank}</span>
          <h3 class="card-title" style="margin:0;"><a href="${esc(e.url)}" target="_blank" rel="noopener"><code>${esc(e.name)}</code></a></h3>
        </div>
        <span class="lb-score-pill" title="Downstream fan-out &amp; blueprint impact score">Impact ${Number(e.impact_score || 0).toFixed(1)}</span>
      </div>
      <div class="card-meta">
        ${kindBadge}
        ${fanoutTag}
        <span class="tag mono">${esc(e.repo)}${esc(shaShort)}:L${e.line || 1}</span>
        <span class="tag">${esc(e.domain_label || e.domain || "")}</span>
      </div>
      <pre class="code-preview" style="margin:8px 0 6px;max-height:165px;overflow:auto;">${highlightLean(sigText)}</pre>
      ${e.doc ? `<p class="card-desc" style="font-size:12.5px;margin:0 0 4px;">${esc(e.doc)}</p>` : ""}
      ${e.impact_reason ? `<div class="lb-reason">${esc(e.impact_reason)}</div>` : ""}
      <div class="card-footer">
        <div class="footer-left">
          <button class="act-pill" type="button" data-slice-repo="${esc(e.repo)}" data-slice-path="${esc(e.path)}">Slice Decls (RLM)</button>
          <button class="act-pill" type="button" data-read-english="${esc(sigText)}">Read in English</button>
          <button class="act-pill" type="button" data-lb-copy-spec="${esc(e.id)}">Copy Agent Spec</button>
          <button class="act-pill" type="button" data-lb-claim="${esc(e.id)}">Claim / Submit Proof</button>
        </div>
        <div class="footer-right">
          <button class="act-pill" type="button" data-copy-vbm="${esc(e.vbm_ref || "")}">Copy VBM Ref</button>
          <a class="act-pill" href="${esc(e.url)}" target="_blank" rel="noopener">Source ↗</a>
        </div>
      </div>
    </article>`;
  }

  function renderLeaderboard() {
    const doc = state.leaderboard;
    const statusEl = document.getElementById("lb-status");
    const listEl = document.getElementById("lb-list");
    const pagerEl = document.getElementById("lb-pager");
    if (!doc || !statusEl || !listEl) return;

    const q = (document.getElementById("lb-q")?.value || "").trim().toLowerCase();
    const dom = document.getElementById("lb-domain")?.value || "";
    const repo = document.getElementById("lb-repo")?.value || "";
    const sort = document.getElementById("lb-sort")?.value || state.lbSort || "impact";
    state.lbSort = sort;

    // Keep Fleet Feed curl command synchronized with active filters
    const fleetCmdEl = document.getElementById("lb-fleet-cmd");
    if (fleetCmdEl) {
      const qs = new URLSearchParams();
      if (state.lbKind) qs.set("kind", state.lbKind);
      if (dom) qs.set("domain", dom);
      if (repo) qs.set("repo", repo);
      if (q) qs.set("q", q);
      if (sort && sort !== "impact") qs.set("sort", sort);
      qs.set("limit", "25");
      fleetCmdEl.textContent = `curl -s "https://api.gigalean.org/api/v1/leaderboard?${qs.toString()}"`;
    }

    const terms = q ? q.split(/\s+/).filter(Boolean) : [];
    let items = (doc.entries || []).filter((e) => {
      if (state.lbKind && e.kind !== state.lbKind) return false;
      if (dom && e.domain !== dom) return false;
      if (repo && e.repo !== repo) return false;
      if (terms.length) {
        const hay = `${e.name} ${e.repo} ${e.path} ${e.domain} ${e.domain_label || ""} ${e.doc || ""} ${e.type_sig || ""}`.toLowerCase();
        if (!terms.every((t) => hay.includes(t))) return false;
      }
      return true;
    });

    if (sort === "fanout") {
      items.sort(
        (a, b) =>
          (b.downstream_corollaries + b.downstream_files) - (a.downstream_corollaries + a.downstream_files) ||
          b.downstream_refs - a.downstream_refs ||
          b.impact_score - a.impact_score
      );
    } else if (sort === "refs") {
      items.sort((a, b) => b.downstream_refs - a.downstream_refs || b.impact_score - a.impact_score);
    } else if (sort === "shortest") {
      items.sort((a, b) => (a.type_sig || "").length - (b.type_sig || "").length || b.impact_score - a.impact_score);
    } else {
      items.sort((a, b) => (a.rank || 999999) - (b.rank || 999999) || b.impact_score - a.impact_score);
    }

    const pageSize = 25;
    const totalPages = Math.max(1, Math.ceil(items.length / pageSize));
    state.lbPage = Math.max(1, Math.min(state.lbPage, totalPages));
    const offset = (state.lbPage - 1) * pageSize;
    const slice = items.slice(offset, offset + pageSize);

    const kindDesc =
      state.lbKind === "megatheorem"
        ? "@[megatheorem] axioms"
        : state.lbKind === "sorry"
          ? "high-impact sorrys"
          : state.lbKind === "axiom"
            ? "blueprint axioms"
            : "missing-lemma & @[megatheorem] targets";
    statusEl.textContent = `Showing ${fmt(slice.length)} of ${fmt(items.length)} ${kindDesc} (ranked by ${sort}).`;

    if (!slice.length) {
      listEl.innerHTML = `<div style="padding:20px;text-align:center;color:var(--taste-ink-soft);">No leaderboard targets matched the current filters.</div>`;
      if (pagerEl) pagerEl.innerHTML = "";
      return;
    }

    listEl.innerHTML = slice.map((e, i) => renderLeaderboardCard(e, offset + i + 1)).join("");
    renderPager(pagerEl, items.length, pageSize, state.lbPage, (p) => {
      state.lbPage = p;
      renderLeaderboard();
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
  }

  function openClaimModalForTarget(entry) {
    const backdrop = document.getElementById("submit-backdrop");
    if (!backdrop || !entry) return;
    // Switch to proof snippet tab
    document.querySelector('[data-submit-kind="proof_snippet"]')?.click();
    const setVal = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.value = val;
    };
    setVal("sub-title", `Discharge ${entry.short_name || entry.name} (${entry.repo})`);
    const domSel = document.getElementById("sub-domain");
    if (domSel && entry.domain) {
      const opt = Array.from(domSel.options).find((o) => o.value === entry.domain);
      if (opt) domSel.value = entry.domain;
    }
    const kindWord = entry.decl_kind === "lemma" ? "lemma" : "theorem";
    const skeleton = [
      `-- Discharges ${entry.kind}: ${entry.name}`,
      `-- Upstream target: ${entry.vbm_ref || entry.url}`,
      `import Mathlib`,
      ``,
      `${kindWord} ${entry.short_name || entry.name} ${entry.type_sig || ": True"} := by`,
      `  -- paste verified, sorry-free Lean 4 proof here`,
    ].join("\n");
    setVal("sub-code", skeleton);
    setVal("sub-notes", `Discharges ${entry.kind} at ${entry.vbm_ref || entry.url}`);
    updateLiveLeanAudit();
    document.getElementById("submit-result")?.classList.remove("visible");
    backdrop.classList.add("open");
  }

  /* Stats & Growth Telemetry View */
  async function hydrateGrowthBadge() {
    if (state.growthData) {
      syncAllLiveStats();
      return;
    }
    try {
      state.growthData = await fetchJson("api/growth_timeline.json");
      syncAllLiveStats();
      if (state.activeView === "stats") renderStatsView();
    } catch {
      // stay with fallback until user visits #stats
    }
  }

  async function renderStatsView() {
    const subEl = document.getElementById("stats-subtitle");
    if (!state.growthData) {
      try {
        state.growthData = await fetchJson("api/growth_timeline.json");
      } catch (err) {
        if (subEl) subEl.textContent = `Could not load api/growth_timeline.json (${err.message}).`;
        return;
      }
    }
    const d = state.growthData;
    const sm = d.summary_metrics || {};
    const fmtK = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(2).replace(/\.00$/, "")}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : String(n));
    syncAllLiveStats();
    const declNote = state.liveDeclCount ? ` · ${fmt(state.liveDeclCount)} declarations` : "";
    const resNote = state.liveResearcherCount ? ` · ${fmt(state.liveResearcherCount)} researchers` : "";
    if (subEl) {
      const d30 = sm.doubling_time_30d_days || sm.q4_2026_doubling_time_days || 0;
      const d14 = sm.doubling_time_14d_days;
      const paceNote = d14 ? `${d30}-day 30d doubling time · ${d14}-day 14d pace` : `${d30}-day doubling time`;
      subEl.textContent = `Snapshot ${d.snapshot_date} · ${fmt(state.summary?.lean4_total_files || d.total_lean4_files)} Lean 4 files across ${fmt(state.summary?.total_repositories || d.total_lean4_repos)} repos${declNote}${resNote} · +${fmt(sm.added_since_2026_09_01 || 0)} added in the last ${sm.days_since_2026_09_01 || 98} days (${sm.cagr_2022_to_2026_jan_pct || 0}%/yr pre-2026 CAGR → ${paceNote}).`;
    }
    const methEl = document.getElementById("stats-methodology");
    if (methEl) {
      methEl.textContent = `Methodology: Exact git ls-tree commit-history snapshots for ${d.exact_git_repos_count} of the largest Lean 4 repositories (${fmt(d.exact_git_files_covered)} files, ${d.exact_git_coverage_pct}% of corpus) combined with GitHub GraphQL createdAt→pushedAt trajectories for the remaining ${d.total_lean4_repos - d.exact_git_repos_count} Lean 4 repositories. Updated automatically every 6 hours.`;
    }

    const COLORS = {
      frontier: "#b31b1b",
      papers: "#0f766e",
      community: "#d97706",
      core: "#4f46e5",
    };
    const parseT = (dt) => Date.parse(`${dt}T00:00:00Z`);

    // 1. Main cumulative chart
    const drawMain = (mode) => {
      state.statsMode = mode;
      const svg = document.getElementById("stats-main-svg");
      const box = document.getElementById("stats-main-box");
      if (!svg || !box) return;
      const W = Math.max(320, box.clientWidth || 680);
      const H = 300;
      const pad = { t: 20, r: 16, b: 30, l: 54 };
      const cw = W - pad.l - pad.r;
      const ch = H - pad.t - pad.b;

      const pts = mode === "zoom2026" ? d.series.filter((p) => p.date >= "2026-01-01") : d.series;
      if (!pts.length) return;
      const tMin = parseT(pts[0].date);
      const tMax = parseT(pts[pts.length - 1].date);
      const xOf = (dt) => pad.l + ((parseT(dt) - tMin) / Math.max(1, tMax - tMin)) * cw;
      const maxY = Math.max(...pts.map((p) => p.total_files)) * 1.06;
      const isLog = mode === "log";
      const minLog = 3000;
      const yOf = (v) => {
        if (isLog) {
          const frac = (Math.log10(Math.max(minLog, v)) - Math.log10(minLog)) / (Math.log10(maxY) - Math.log10(minLog));
          return pad.t + ch * (1 - frac);
        }
        return pad.t + ch * (1 - v / maxY);
      };

      const niceStep = (span, target) => {
        const raw = span / Math.max(1, target);
        const pow = Math.pow(10, Math.floor(Math.log10(Math.max(1, raw))));
        const frac = raw / pow;
        const nice = frac <= 1 ? 1 : frac <= 2 ? 2 : frac <= 2.5 ? 2.5 : frac <= 5 ? 5 : 10;
        return nice * pow;
      };
      const buildLinearTicks = (ceiling, targetCount) => {
        const step = niceStep(ceiling, targetCount);
        const ticks = [];
        for (let v = 0; v <= ceiling; v += step) ticks.push(Math.round(v));
        return ticks;
      };
      const yTicks = isLog
        ? [5000, 10000, 50000, 100000, 500000, 1000000, 2000000, 5000000, 10000000].filter((v) => v <= maxY * 1.05)
        : buildLinearTicks(maxY, 5);
      const lastDate = pts[pts.length - 1].date;
      const xTicks =
        mode === "zoom2026"
          ? [
              ["2026-01-01", "Jan"],
              ["2026-03-01", "Mar"],
              ["2026-05-01", "May"],
              ["2026-07-01", "Jul"],
              ["2026-09-01", "Sep"],
              ["2026-11-01", "Nov"],
              [lastDate, "Now"],
            ]
          : [
              ["2022-01-01", "2022"],
              ["2023-01-01", "2023"],
              ["2024-01-01", "2024"],
              ["2025-01-01", "2025"],
              ["2026-01-01", "2026"],
              [lastDate, "Now"],
            ];

      let out = `<defs><clipPath id="clip-stats-main"><rect x="${pad.l}" y="${pad.t}" width="${cw}" height="${ch}" /></clipPath></defs>`;
      for (const tv of yTicks) {
        const y = yOf(tv);
        if (y < pad.t - 2 || y > pad.t + ch + 2) continue;
        out += `<line x1="${pad.l}" x2="${pad.l + cw}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" stroke="var(--taste-line-soft)" stroke-dasharray="2 3" />`;
        out += `<text x="${pad.l - 8}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" fill="var(--taste-ink-muted)" font-size="10.5" font-family="var(--taste-mono)">${fmtK(tv)}</text>`;
      }
      for (const [dt, lbl] of xTicks) {
        out += `<text x="${xOf(dt).toFixed(1)}" y="${H - 8}" text-anchor="${lbl === "Now" ? "end" : "middle"}" fill="var(--taste-ink-muted)" font-size="10.5" font-family="var(--taste-mono)">${lbl}</text>`;
      }

      if (isLog) {
        const lineFor = (fn, color, w) => {
          const dp = pts.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(p.date).toFixed(1)},${yOf(fn(p)).toFixed(1)}`).join(" ");
          return `<path d="${dp}" fill="none" stroke="${color}" stroke-width="${w}" clip-path="url(#clip-stats-main)" />`;
        };
        out += lineFor((p) => p.core, COLORS.core, 1.8);
        out += lineFor((p) => p.community, COLORS.community, 1.8);
        out += lineFor((p) => p.frontier, COLORS.frontier, 2.0);
        out += lineFor((p) => p.total_files, "var(--taste-ink)", 2.5);
      } else {
        const keys = ["core", "community", "papers", "frontier"];
        const cum = pts.map(() => 0);
        for (const k of keys) {
          const lower = cum.slice();
          const upper = pts.map((p, i) => (cum[i] += p[k]));
          const topL = pts.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(p.date).toFixed(1)},${yOf(upper[i]).toFixed(1)}`).join(" ");
          const botL = pts
            .slice()
            .reverse()
            .map((p, ri) => `L${xOf(p.date).toFixed(1)},${yOf(lower[pts.length - 1 - ri]).toFixed(1)}`)
            .join(" ");
          out += `<path d="${topL} ${botL} Z" fill="${COLORS[k]}" fill-opacity="0.82" clip-path="url(#clip-stats-main)" />`;
        }
        const totL = pts.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(p.date).toFixed(1)},${yOf(p.total_files).toFixed(1)}`).join(" ");
        out += `<path d="${totL}" fill="none" stroke="var(--taste-ink)" stroke-width="1.6" stroke-opacity="0.75" clip-path="url(#clip-stats-main)" />`;
      }

      const annos =
        mode === "zoom2026"
          ? [
              ["2026-09-03", "Anthropic FLT", 22, "end"],
              ["2026-10-06", "OpenAI Math", 44, "end"],
              ["2026-10-27", "Axiom CFSG", 66, "end"],
              ["2026-12-04", "DM Papers", 10, "end"],
            ]
          : [
              ["2024-01-01", "Mathlib4 13k", 34, "start"],
              ["2026-01-01", "Jan '26: 52.6k", 52, "end"],
              ["2026-10-27", `Q4 Surge → ${fmtK(d.total_lean4_files)}`, 10, "end"],
            ];
      for (const [dt, lbl, yOff, align] of annos) {
        const x = xOf(dt);
        if (x < pad.l + 10 || x > pad.l + cw - 4) continue;
        out += `<line x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${pad.t + yOff}" y2="${pad.t + ch}" stroke="var(--taste-ink-muted)" stroke-dasharray="3 3" opacity="0.6" />`;
        out += `<text x="${(x + (align === "end" ? -6 : 6)).toFixed(1)}" y="${pad.t + yOff + 8}" text-anchor="${align}" fill="var(--taste-ink)" font-size="10.5" font-weight="600">${esc(lbl)}</text>`;
      }

      out += `<line id="st-xhair" x1="0" x2="0" y1="${pad.t}" y2="${pad.t + ch}" stroke="var(--taste-ink)" stroke-width="1" stroke-dasharray="2 2" style="display:none" />`;
      out += `<circle id="st-xdot" r="4" fill="var(--taste-ink)" stroke="var(--taste-ground)" stroke-width="2" style="display:none" />`;
      out += `<rect id="st-hit" x="${pad.l}" y="${pad.t}" width="${cw}" height="${ch}" fill="transparent" style="cursor:crosshair" />`;
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.innerHTML = out;

      const tt = document.getElementById("stats-main-tt");
      const xhair = document.getElementById("st-xhair");
      const xdot = document.getElementById("st-xdot");
      const hit = document.getElementById("st-hit");
      if (hit && tt) {
        hit.addEventListener("mousemove", (e) => {
          const rect = svg.getBoundingClientRect();
          const mx = ((e.clientX - rect.left) / rect.width) * W;
          let best = pts[0], bestD = Infinity;
          for (const p of pts) {
            const dist = Math.abs(xOf(p.date) - mx);
            if (dist < bestD) { bestD = dist; best = p; }
          }
          const bx = xOf(best.date), by = yOf(best.total_files);
          xhair.setAttribute("x1", bx); xhair.setAttribute("x2", bx); xhair.style.display = "block";
          xdot.setAttribute("cx", bx); xdot.setAttribute("cy", by); xdot.style.display = "block";
          tt.innerHTML = `
            <div style="font-weight:700;margin-bottom:4px;font-family:var(--taste-mono);">${esc(best.date)} · ${fmt(best.repo_count)} repos</div>
            <div style="display:flex;justify-content:space-between;gap:12px;"><span>Frontier &amp; Agents</span><span>${fmt(best.frontier)}</span></div>
            <div style="display:flex;justify-content:space-between;gap:12px;"><span>DeepMind Papers</span><span>${fmt(best.papers)}</span></div>
            <div style="display:flex;justify-content:space-between;gap:12px;"><span>Community</span><span>${fmt(best.community)}</span></div>
            <div style="display:flex;justify-content:space-between;gap:12px;"><span>Core Foundations</span><span>${fmt(best.core)}</span></div>
            <div style="display:flex;justify-content:space-between;gap:12px;border-top:1px solid var(--taste-line-soft);margin-top:4px;padding-top:4px;font-weight:700;"><span>Total Lean 4</span><span>${fmt(best.total_files)}</span></div>`;
          tt.style.display = "block";
          const xPx = (bx / W) * box.clientWidth;
          tt.style.left = `${bx > W * 0.62 ? Math.max(8, xPx - 208) : Math.min(box.clientWidth - 205, xPx + 12)}px`;
          tt.style.top = "10px";
        });
        hit.addEventListener("mouseleave", () => {
          xhair.style.display = "none";
          xdot.style.display = "none";
          tt.style.display = "none";
        });
      }
    };

    // 2. Repo count over time chart
    const drawRepos = () => {
      const svg = document.getElementById("stats-repo-svg");
      const box = document.getElementById("stats-repo-box");
      if (!svg || !box) return;
      const W = Math.max(240, box.clientWidth || 310);
      const H = 310;
      const pad = { t: 14, r: 12, b: 26, l: 42 };
      const cw = W - pad.l - pad.r;
      const ch = H - pad.t - pad.b;
      const pts = d.series;
      const tMin = parseT(pts[0].date), tMax = parseT(pts[pts.length - 1].date);
      const xOf = (dt) => pad.l + ((parseT(dt) - tMin) / Math.max(1, tMax - tMin)) * cw;
      const maxR = Math.max(480, Math.ceil((d.total_lean4_repos || 452) / 100) * 100);
      const yOf = (r) => pad.t + ch * (1 - r / maxR);
      const repoStep = maxR <= 500 ? 100 : maxR <= 1200 ? 250 : maxR <= 2500 ? 500 : 1000;
      const repoTicks = [];
      for (let v = 0; v <= maxR; v += repoStep) repoTicks.push(v);
      let out = "";
      for (const tv of repoTicks) {
        const y = yOf(tv);
        out += `<line x1="${pad.l}" x2="${pad.l + cw}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" stroke="var(--taste-line-soft)" stroke-dasharray="2 3" />`;
        out += `<text x="${pad.l - 6}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" fill="var(--taste-ink-muted)" font-size="10.5" font-family="var(--taste-mono)">${tv}</text>`;
      }
      for (const [dt, lbl] of [["2022-01-01", "'22"], ["2023-01-01", "'23"], ["2024-01-01", "'24"], ["2025-01-01", "'25"], ["2026-01-01", "'26"], [pts[pts.length - 1].date, "Now"]]) {
        out += `<text x="${xOf(dt).toFixed(1)}" y="${H - 6}" text-anchor="${lbl === "Now" ? "end" : "middle"}" fill="var(--taste-ink-muted)" font-size="10.5" font-family="var(--taste-mono)">${lbl}</text>`;
      }
      const line = pts.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(p.date).toFixed(1)},${yOf(p.repo_count).toFixed(1)}`).join(" ");
      const area = `${line} L${xOf(pts[pts.length - 1].date).toFixed(1)},${yOf(0).toFixed(1)} L${xOf(pts[0].date).toFixed(1)},${yOf(0).toFixed(1)} Z`;
      out += `<path d="${area}" fill="#d97706" fill-opacity="0.2" />`;
      out += `<path d="${line}" fill="none" stroke="#d97706" stroke-width="2.2" />`;
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.innerHTML = out;
    };

    // 3. Top 10 surge bars
    const barsEl = document.getElementById("stats-top-bars");
    if (barsEl && Array.isArray(d.top_surge_repos)) {
      const top10 = d.top_surge_repos.slice(0, 10);
      const maxF = Math.max(1, top10[0]?.formal_files || 1);
      barsEl.innerHTML = top10
        .map(
          (b) => `
        <div class="stats-bar-row">
          <div class="stats-bar-meta">
            <a class="stats-bar-name" href="https://github.com/${esc(b.repo)}" target="_blank" rel="noopener">${esc(b.repo)}</a>
            <span class="stats-bar-num">${fmtK(b.formal_files)} · ${esc((b.launch_date || "").slice(0, 7))}</span>
          </div>
          <div class="stats-bar-track">
            <div class="stats-bar-fill" style="width:${((b.formal_files / maxF) * 100).toFixed(1)}%;background:${COLORS[b.cohort] || COLORS.frontier};"></div>
          </div>
        </div>`
        )
        .join("");
    }

    // 4. Milestone table
    const mBody = document.getElementById("stats-milestones-body");
    if (mBody && Array.isArray(d.milestones)) {
      mBody.innerHTML = d.milestones
        .map(
          (m) => `<tr>
          <td><code>${esc(m.date)}</code></td>
          <td class="num"><strong>${fmt(m.total_files)}</strong></td>
          <td class="num">${fmt(m.repo_count)}</td>
          <td class="num">${fmt(m.frontier)}</td>
          <td class="num">${fmt(m.papers)}</td>
          <td class="num">${fmt(m.community)}</td>
          <td class="num">${fmt(m.core)}</td>
        </tr>`
        )
        .join("");
    }

    // Bind segmented mode toggle once
    const seg = document.getElementById("stats-mode-seg");
    if (seg && !seg.dataset.bound) {
      seg.dataset.bound = "1";
      seg.querySelectorAll("button[data-stats-mode]").forEach((btn) => {
        btn.addEventListener("click", () => {
          seg.querySelectorAll("button").forEach((b) => b.classList.remove("active"));
          btn.classList.add("active");
          drawMain(btn.dataset.statsMode);
        });
      });
    }

    drawMain(state.statsMode || "linear");
    drawRepos();
    renderT0CoveragePanel();
    renderElaboratedAndServePanel();
  }

  async function renderElaboratedAndServePanel() {
    const subEl = document.getElementById("elab-serve-subtitle");
    const reposBarsEl = document.getElementById("elab-repos-bars");
    const epBarsEl = document.getElementById("elab-serve-endpoint-bars");
    const jsonLink = document.getElementById("elab-serve-json-link");
    const apiBase = getApiBase() || "https://api.gigalean.org";
    if (jsonLink) jsonLink.href = `${apiBase}/api/v1/typesearch/stats`;

    let stats = null;
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 12000);
      const resp = await fetch(`${apiBase}/api/v1/typesearch/stats`, { signal: ctrl.signal });
      clearTimeout(timer);
      if (resp.ok) stats = await resp.json();
    } catch {
      stats = null;
    }

    const setKpi = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };

    if (!stats) {
      if (subEl) subEl.textContent = "Live Elaborated-Type Index & declarations-served telemetry is available when connected to api.gigalean.org.";
      if (reposBarsEl) reposBarsEl.innerHTML = `<div style="font-size:12px;color:var(--taste-ink-muted);">Offline / static CDN mode — connect live API for real-time telemetry.</div>`;
      if (epBarsEl) epBarsEl.innerHTML = `<div style="font-size:12px;color:var(--taste-ink-muted);">—</div>`;
      return;
    }

    const prevRepos = state.typeSearchManifest?.repositories;
    state.typeSearchManifest = {
      ...(state.typeSearchManifest || {}),
      ...stats,
      ...(Array.isArray(prevRepos) && !Array.isArray(stats.repositories) ? { repositories: prevRepos } : {}),
    };
    syncAllLiveStats();

    const compDecls = Number(stats.compiled_decl_count || 0);
    const compRepos = Number(stats.compiled_repo_count || 0);
    const compRepoList = Array.isArray(stats.compiled_repos) ? stats.compiled_repos : [];
    const compToolchains = Array.isArray(stats.compiled_toolchains) ? stats.compiled_toolchains : [];
    const compBuiltAt = stats.compiled_built_at_utc ? String(stats.compiled_built_at_utc) : "";
    const servedAll = Number(stats.declarations_served || 0);
    const served24h = Number(stats.declarations_served_24h || 0);
    const served7d = Number(stats.declarations_served_7d || 0);
    const servedLocal = Number(stats.local_declarations_served || 0);
    const servedElab = Number(stats.elaborated_declarations_served || 0);
    const servedUp = Number(stats.upstream_declarations_served || 0);
    const serveReqs = Number(stats.decl_serve_requests || 0);
    const byChannel = stats.decl_serves_by_channel || {};
    const byEndpoint = Array.isArray(stats.decl_serves_by_endpoint) ? stats.decl_serves_by_endpoint : [];

    setKpi("elab-kpi-decls", compDecls >= 1e4 ? fmtCompactNum(compDecls) : fmt(compDecls));
    setKpi("elab-kpi-repos", fmt(compRepos));
    setKpi("elab-kpi-served-total", servedAll >= 1e4 ? fmtCompactNum(servedAll) : fmt(servedAll));
    setKpi("elab-kpi-served-24h", served24h >= 1e4 ? fmtCompactNum(served24h) : fmt(served24h));
    setKpi("elab-kpi-served-elab", servedElab >= 1e4 ? fmtCompactNum(servedElab) : fmt(servedElab));
    setKpi("elab-kpi-serve-reqs", serveReqs >= 1e4 ? fmtCompactNum(serveReqs) : fmt(serveReqs));

    if (subEl) {
      const tcNote = compToolchains.length ? ` · ${compToolchains.slice(0, 2).join(", ")}` : "";
      const builtNote = compBuiltAt ? ` · index built ${compBuiltAt.replace("T", " ").replace("Z", " UTC")}` : "";
      const elabSummary = compDecls > 0
        ? `${fmt(compDecls)} elaborated .olean types across ${fmt(compRepos)} repo${compRepos === 1 ? "" : "s"}${tcNote}${builtNote}`
        : "Elaborated .olean index awaiting initial pool build";
      const serveSummary = `${fmt(servedAll)} declarations served (${fmt(served24h)} / 24h · ${fmt(served7d)} / 7d)`;
      subEl.textContent = `${elabSummary} · ${serveSummary}`;
    }

    const renderBar = (label, count, maxVal, color, extra = "") => {
      const pct = maxVal > 0 ? Math.max(count > 0 ? 3 : 0, (100 * count) / maxVal) : 0;
      return `
        <div class="stats-bar-row">
          <div class="stats-bar-meta">
            <span class="stats-bar-name">${esc(label)}</span>
            <span class="stats-bar-num">${fmt(count)}${extra ? ` · ${esc(extra)}` : ""}</span>
          </div>
          <div class="stats-bar-track">
            <div class="stats-bar-fill" style="width:${pct.toFixed(1)}%;background:${color};"></div>
          </div>
        </div>`;
    };

    if (reposBarsEl) {
      const parts = [];
      const maxS = Math.max(1, servedLocal, servedElab, servedUp, servedAll);
      if (servedAll > 0) {
        parts.push(renderBar("Syntactic Decls Served (gigalean_decls)", servedLocal, maxS, "#2563eb"));
        parts.push(renderBar("Elaborated .olean Types Served", servedElab, maxS, "#0f766e"));
        parts.push(renderBar("Upstream Mathlib4 Loogle Served", servedUp, maxS, "#7c3aed"));
      }
      const restN = Number(byChannel.rest || 0);
      const mcpN = Number(byChannel.mcp || 0);
      if (restN > 0 || mcpN > 0) {
        const maxC = Math.max(1, restN, mcpN);
        parts.push(renderBar("REST API Channel", restN, maxC, "#b31b1b"));
        parts.push(renderBar("MCP Agent Channel", mcpN, maxC, "#d97706"));
      }
      if (compRepoList.length > 0) {
        const chips = compRepoList
          .slice(0, 12)
          .map((r) => `<span class="tag mono" style="font-size:11px;">${esc(r)}</span>`)
          .join("");
        parts.push(`<div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:4px;align-items:center;"><span style="font-size:11px;color:var(--taste-ink-muted);margin-right:2px;">Indexed .olean repos:</span>${chips}${compRepoList.length > 12 ? `<span style="font-size:11px;color:var(--taste-ink-muted);">+${fmt(compRepoList.length - 12)} more</span>` : ""}</div>`);
      } else if (compDecls === 0) {
        parts.push(`<div style="font-size:12px;color:var(--taste-ink-muted);margin-top:4px;">No compiled <code>.olean</code> repos indexed yet — run <code>build_compiled_types_index.py --from-gcs-pools</code> on host to populate.</div>`);
      }
      reposBarsEl.innerHTML = parts.length
        ? parts.join("")
        : `<div style="font-size:12px;color:var(--taste-ink-muted);">No declarations served recorded yet.</div>`;
    }

    if (epBarsEl) {
      const epLabels = {
        typesearch: "/typesearch",
        typesearch_batch: "/typesearch/batch",
        hybrid_search: "/search/hybrid",
        subgoal_retrieve: "/subgoal-retrieve",
        get_decl: "/decl",
        read_decls: "/decls",
        decls_batch: "/decls/batch",
      };
      const epColors = {
        rest: "#b31b1b",
        mcp: "#0f766e",
      };
      const rows = byEndpoint.filter((r) => Number(r.declarations_served || 0) > 0).slice(0, 8);
      const maxE = rows.length ? Math.max(1, ...rows.map((r) => Number(r.declarations_served || 0))) : 1;
      epBarsEl.innerHTML = rows.length
        ? rows
            .map((r) => {
              const ch = String(r.channel || "rest").toLowerCase();
              const ep = String(r.endpoint || "unknown");
              const label = `${ch.toUpperCase()} · ${epLabels[ep] || ep}`;
              const reqs = Number(r.requests || 0);
              return renderBar(label, Number(r.declarations_served || 0), maxE, epColors[ch] || "#4f46e5", `${fmt(reqs)} req${reqs === 1 ? "" : "s"}`);
            })
            .join("")
        : `<div style="font-size:12px;color:var(--taste-ink-muted);">Awaiting live declaration-serving traffic…</div>`;
    }
  }

  async function renderT0CoveragePanel() {
    const subEl = document.getElementById("t0-cov-subtitle");
    const laneBarsEl = document.getElementById("t0-cov-lane-bars");
    const t3BarsEl = document.getElementById("t0-cov-t3-bars");
    const jsonLink = document.getElementById("t0-cov-json-link");
    const apiBase = getApiBase() || "https://api.gigalean.org";
    if (jsonLink) jsonLink.href = `${apiBase}/api/v1/t0/coverage`;

    let cov = null;
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 12000);
      const resp = await fetch(`${apiBase}/api/v1/t0/coverage`, { signal: ctrl.signal });
      clearTimeout(timer);
      if (resp.ok) cov = await resp.json();
    } catch {
      cov = null;
    }

    const setKpi = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };

    if (!cov || !cov.available) {
      if (subEl) subEl.textContent = "Live T0 receipt telemetry is available when connected to api.gigalean.org.";
      if (laneBarsEl) laneBarsEl.innerHTML = `<div style="font-size:12px;color:var(--taste-ink-muted);">Offline / static CDN mode — connect live API for real-time T0 coverage.</div>`;
      if (t3BarsEl) t3BarsEl.innerHTML = `<div style="font-size:12px;color:var(--taste-ink-muted);">—</div>`;
      return;
    }

    const elig = Number(cov.t0_eligible_files || 0);
    const verFiles = Number(cov.t0_verified_files || 0);
    const verCones = Number(cov.t0_verified_unique_cones || 0);
    const audRepos = Number(cov.t3_audited_repos || 0);
    const verRepos = Number(cov.t0_verified_repos || 0);
    const hotTot = Number(cov.hot_file_hits_total || 0);
    const hotT0 = Number(cov.hot_file_hits_t0_verified || 0);
    const t3Clean = Number(cov.t3_transitive_clean_files || 0);
    const t3Sorry = Number(cov.t3_transitive_sorry_files || 0);
    const t3Axiom = Number(cov.t3_transitive_axiom_files || 0);
    const audFiles = Number(cov.total_audited_files || 0);

    setKpi("t0-kpi-file-pct", `${Number(cov.t0_verified_pct_of_eligible || 0).toFixed(2)}%`);
    setKpi("t0-kpi-repo-pct", `${Number(cov.repo_weighted_t0_pct || 0).toFixed(1)}%`);
    setKpi("t0-kpi-query-pct", hotTot > 0 ? `${Number(cov.query_weighted_t0_pct || 0).toFixed(1)}%` : "—");
    setKpi("t0-kpi-cones", fmt(verCones));
    setKpi("t0-kpi-amp", `${Number(cov.dedup_amplification_ratio || 1).toFixed(2)}×`);
    setKpi("t0-kpi-t3-clean", fmt(t3Clean));

    if (subEl) {
      const upd = cov.updated_at_utc ? ` · updated ${cov.updated_at_utc.replace("T", " ").replace("Z", " UTC")}` : "";
      const qNote = hotTot > 0 ? ` · ${fmt(hotT0)}/${fmt(hotTot)} hot query hits T0` : "";
      subEl.textContent = `${fmt(verFiles)} T0-verified files across ${fmt(verRepos)}/${fmt(audRepos)} audited repos (${fmt(elig)} T0-eligible files)${qNote}${upd}`;
    }

    const renderBar = (label, count, maxVal, color, extra = "") => {
      const pct = maxVal > 0 ? Math.max(count > 0 ? 3 : 0, (100 * count) / maxVal) : 0;
      return `
        <div class="stats-bar-row">
          <div class="stats-bar-meta">
            <span class="stats-bar-name">${esc(label)}</span>
            <span class="stats-bar-num">${fmt(count)}${extra ? ` · ${esc(extra)}` : ""}</span>
          </div>
          <div class="stats-bar-track">
            <div class="stats-bar-fill" style="width:${pct.toFixed(1)}%;background:${color};"></div>
          </div>
        </div>`;
    };

    if (laneBarsEl) {
      const lanes = cov.verified_by_lane || {};
      const laneLabels = {
        lane1_lake: ["Lane 1 · turbo-lean Lake", "#0f766e"],
        lane2_kernel_bwrap: ["Lane 2 · Lean 4 Kernel (bwrap)", "#2563eb"],
        lane2_mathlib: ["Lane 2 · Mathlib Base Pools", "#7c3aed"],
        federated_replay: ["Federated .olean Replay", "#d97706"],
        vbm_writeback: ["VBM / Local Write-Back", "#059669"],
      };
      const rows = Object.entries(lanes)
        .filter(([, v]) => Number(v) > 0)
        .sort((a, b) => Number(b[1]) - Number(a[1]));
      const maxL = rows.length ? Math.max(1, ...rows.map(([, v]) => Number(v))) : 1;
      laneBarsEl.innerHTML = rows.length
        ? rows
            .map(([k, v]) => {
              const meta = laneLabels[k] || [k, "#0f766e"];
              return renderBar(meta[0], Number(v), maxL, meta[1]);
            })
            .join("")
        : `<div style="font-size:12px;color:var(--taste-ink-muted);">No verified cones recorded yet.</div>`;
    }

    if (t3BarsEl) {
      const modes = cov.verified_by_mode || {};
      const maxT = Math.max(1, audFiles, t3Clean, t3Sorry, t3Axiom, verFiles);
      const bars = [
        renderBar("T0 Kernel Verified Files", verFiles, maxT, "#0f766e", `${Number(cov.t0_verified_pct_of_audited || 0).toFixed(2)}%`),
        renderBar("T3 Transitive-Clean Files", t3Clean, maxT, "#2563eb", `${Number(cov.t3_clean_pct_of_audited || 0).toFixed(1)}%`),
        renderBar("T3 Transitive-Sorry Files", t3Sorry, maxT, "#d97706"),
        renderBar("T3 Transitive-Axiom Files", t3Axiom, maxT, "#b31b1b"),
      ];
      const elab = Number(modes.t0_elaborated || 0);
      const repl = Number(modes.t0_replayed || 0);
      if (elab > 0 || repl > 0) {
        bars.push(
          `<div style="font-size:11.5px;color:var(--taste-ink-soft);margin-top:6px;">Provenance: <strong>${fmt(elab)}</strong> elaborated locally/Spot · <strong>${fmt(repl)}</strong> kernel-replayed (federated)</div>`
        );
      }
      t3BarsEl.innerHTML = bars.join("");
    }
  }

  /* Repositories View */
  function renderRepos() {
    const q = (document.getElementById("repo-q").value || "").trim().toLowerCase();
    const t = document.getElementById("repo-tier").value;
    const a = document.getElementById("repo-asst").value;
    const integ = document.getElementById("repo-integrity")?.value || "";
    const palOnly = Boolean(state.repoPalomarOnly);
    const diffoOnly = Boolean(state.repoDiffoOnly);
    const sfOnly = Boolean(state.repoSorryFreeOnly);
    const list = state.repos
      .filter(
        (r) =>
          (!t || r.tier === t) &&
          (!a || r.proof_assistant === a) &&
          (!integ ||
            (integ === "hide_alerts" ? r.integrity_status !== "alert" : (r.integrity_status || "clean") === integ)) &&
          (!palOnly || isPalomarVerified(r)) &&
          (!diffoOnly || isDiffoAudited(r)) &&
          (!sfOnly || (Number(r.sorry_decls || 0) === 0 && r.sorry_free_ratio !== 0)) &&
          (!q ||
            r.full_name.toLowerCase().includes(q) ||
            (r.primary_domain || "").toLowerCase().includes(q) ||
            (r.notes || "").toLowerCase().includes(q) ||
            (r.integrity_summary || "").toLowerCase().includes(q) ||
            (isPalomarVerified(r) && "palomar verified".includes(q)) ||
            (isDiffoAudited(r) && "diffo audited".includes(q)))
      )
      .sort((a, b) => (b.formal_files || 0) - (a.formal_files || 0) || a.full_name.localeCompare(b.full_name));
    const activeBadges = [
      palOnly ? "Palomar Verified" : "",
      diffoOnly ? "Diffo Audited" : "",
      sfOnly ? "100% Sorry-free" : "",
      integ ? `integrity:${integ}` : "",
    ].filter(Boolean);
    document.getElementById("repo-status").textContent = `Showing ${list.length} of ${state.repos.length} tracked repositories${activeBadges.length ? ` (${activeBadges.join(" + ")} only)` : ""}.`;
    document.getElementById("repos-body").innerHTML = list
      .map((r) => {
        const sha = (r.head_sha || "").slice(0, 8) || "n/a";
        const palBadge = renderPalomarBadge(r);
        const diffoBadge = renderDiffoBadge(r);
        const integBadge = renderIntegrityBadge(r);
        const sfBadge =
          typeof r.sorry_free_ratio === "number" && r.total_decls > 0
            ? r.sorry_decls === 0
              ? `<span class="tag good" title="${fmt(r.total_decls)} indexed declarations, 0 sorry">100% sorry-free</span>`
              : `<span class="tag" title="${fmt(r.sorry_decls)} sorry decls out of ${fmt(r.total_decls)}">${Math.round(r.sorry_free_ratio * 100)}% sorry-free</span>`
            : "";
        return `<tr>
          <td>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <a href="${esc(r.html_url)}" target="_blank" rel="noopener"><strong><code>${esc(r.full_name)}</code></strong></a>
              ${palBadge}
              ${diffoBadge}
              ${sfBadge}
              ${integBadge}
            </div>
            ${r.lean_toolchain ? `<div style="font-size:11px;color:var(--taste-ink-soft);">${esc(r.lean_toolchain)}</div>` : ""}
            ${renderAuthorChips(r.full_name)}
          </td>
          <td><span class="tag">${esc(r.tier)}</span></td>
          <td><code>${esc(r.proof_assistant)}</code></td>
          <td class="num"><strong>${fmt(r.formal_files)}</strong></td>
          <td><code>${esc(sha)}</code></td>
          <td class="num"><button class="btn sm" type="button" data-open-shard="${esc(r.full_name)}">Shard</button></td>
        </tr>`;
      })
      .join("");
  }

  /* Saved Library View */
  function renderSaved() {
    const el = document.getElementById("saved-list");
    if (!state.saved.length) {
      el.innerHTML = `<div style="padding:24px 12px;text-align:center;color:var(--taste-ink-soft);">No saved proofs or papers yet. Click <strong>☆ Save</strong> on any card in Explore or Formal Papers to bookmark it here.</div>`;
      return;
    }
    el.innerHTML = state.saved
      .map(
        (item) => `
      <article class="feed-card">
        <h3 class="card-title"><a href="${esc(item.url || "#")}" target="_blank" rel="noopener">${esc(item.title)}</a></h3>
        <div class="card-meta">
          <span class="tag crimson">${esc(item.domain || "formal-proof")}</span>
          <span class="tag mono">${esc(item.repo || "")}</span>
        </div>
        <div class="card-footer">
          <div class="footer-left">
            <a class="act-pill" href="${esc(item.url || "#")}" target="_blank" rel="noopener">Open ↗</a>
            <button class="act-pill saved" type="button" data-remove-saved="${esc(item.id)}">Remove</button>
          </div>
        </div>
      </article>`
      )
      .join("");
  }

  /* Layer 2 RLM Declaration Slicer (Live in Browser OR via API) */
  function clientSliceLean(code) {
    const lines = code.split(/\r?\n/);
    const declRe =
      /^\s*(?:(?:private|protected|noncomputable|unsafe|partial)\s+)*(theorem|lemma|def|abbrev|structure|class|inductive|axiom|instance|opaque)\s+([A-Za-z0-9_'.]+)/;
    const importRe = /^\s*import\s+([A-Za-z0-9_.]+)/;
    const attrRe = /^\s*@\[([^\]]+)\]/;
    const decls = [];
    const imports = [];
    const megas = [];
    let pendingAttrs = [];

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const imp = importRe.exec(line);
      if (imp) {
        imports.push(imp[1]);
        continue;
      }
      const attr = attrRe.exec(line);
      if (attr) {
        pendingAttrs.push(attr[1]);
        if (/megatheorem/i.test(attr[1])) megas.push({ line: i + 1, attr: attr[1] });
        continue;
      }
      const m = declRe.exec(line);
      if (m) {
        let sig = line.trim();
        let j = i + 1;
        while (j < lines.length && j < i + 6 && !/:=\s*by\b|:=/.test(sig) && lines[j].trim() && !declRe.test(lines[j])) {
          sig += "\n  " + lines[j].trim();
          j++;
        }
        sig = sig.replace(/:=\s*by[\s\S]*$/, ":= by ...").replace(/:=[\s\S]*$/, ":= ...");
        decls.push({ kind: m[1], name: m[2], line: i + 1, attrs: [...pendingAttrs], signature: sig });
        pendingAttrs = [];
      } else if (line.trim() === "") {
        pendingAttrs = [];
      }
    }
    const slicedText = decls.map((d) => (d.attrs.length ? `@[${d.attrs.join(", ")}]\n` : "") + d.signature).join("\n\n");
    return {
      raw_chars: code.length,
      slice_chars: slicedText.length,
      reduction_x: slicedText.length > 0 ? Number((code.length / slicedText.length).toFixed(2)) : 1,
      declarations: decls,
      imports,
      megatheorems: megas,
      sliced_text: slicedText || "-- No standard Lean 4 declarations detected in file.",
    };
  }

  async function openSliceDrawer(repoName, filePath) {
    const backdrop = document.getElementById("drawer-backdrop");
    const titleEl = document.getElementById("drawer-title");
    const subEl = document.getElementById("drawer-sub");
    const bodyEl = document.getElementById("drawer-body");

    const repoMeta = state.reposByName.get(repoName) || {};
    const sha = repoMeta.head_sha || repoMeta.default_branch || "main";
    const blobUrl = `https://github.com/${repoName}/blob/${sha}/${filePath}`;
    const rawUrl = `https://raw.githubusercontent.com/${repoName}/${sha}/${filePath}`;

    titleEl.textContent = filePath.split("/").pop() || filePath;
    subEl.textContent = `${repoName} @ ${sha.slice(0, 10)} · ${filePath}`;
    bodyEl.innerHTML = `<p style="color:var(--taste-ink-soft);">Fetching pinned source and slicing Lean 4 declarations...</p>`;
    backdrop.classList.add("open");

    try {
      let result = null;
      if (state.apiOnline) {
        try {
          const ctrl = new AbortController();
          const timer = setTimeout(() => ctrl.abort(), 3500);
          const resp = await fetch(
            `${getApiBase()}/api/v1/decls?repo=${encodeURIComponent(repoName)}&path=${encodeURIComponent(filePath)}`,
            { signal: ctrl.signal }
          );
          clearTimeout(timer);
          if (resp.ok) {
            const apiData = await resp.json();
            const decls = apiData.declarations || [];
            const slicedText = decls
              .map((d) => {
                const attrs = (d.attributes || []).length ? `@[${d.attributes.join(", ")}]\n` : "";
                return attrs + (d.signature || d.header || `${d.kind} ${d.name}`);
              })
              .join("\n\n");
            result = {
              raw_chars: apiData.raw_chars || 0,
              slice_chars: apiData.slice_chars || slicedText.length,
              reduction_x: apiData.compression_ratio || Number(((apiData.raw_chars || 1) / Math.max(1, slicedText.length)).toFixed(2)),
              declarations: decls,
              imports: apiData.imports || [],
              megatheorems: decls.filter((d) => d.kind === "axiom" || (d.attributes || []).some((a) => /megatheorem/i.test(a))),
              sliced_text: slicedText || "-- No declarations returned.",
            };
          }
        } catch {
          // API unreachable or slow — fall back seamlessly to pinned GitHub raw source
          result = null;
        }
      }
      if (!result) {
        const rawResp = await fetch(rawUrl);
        if (!rawResp.ok) throw new Error(`HTTP ${rawResp.status} fetching pinned source from GitHub`);
        const text = await rawResp.text();
        result = clientSliceLean(text);
      }

      const pySnippet = `from gigalean.rlm_env import GigaLeanRLMEnv\nenv = GigaLeanRLMEnv(".")\ndecls = env.read_decls("${repoName}", "${filePath}")`;

      bodyEl.innerHTML = `
        <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px;">
          <span class="tag crimson">${result.declarations.length} declarations</span>
          <span class="tag good">${result.reduction_x}× smaller (${fmt(result.raw_chars)} → ${fmt(result.slice_chars)} chars)</span>
          <span class="tag">${result.imports.length} imports</span>
          ${
            result.megatheorems.length
              ? `<span class="tag warn">${result.megatheorems.length} axiom / @[megatheorem]</span>`
              : `<span class="tag good">0 @[megatheorem] axioms</span>`
          }
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px;">
          <a class="btn primary sm" href="${esc(blobUrl)}" target="_blank" rel="noopener">View Full File on GitHub ↗</a>
          <button class="btn sm" type="button" id="drawer-read-english">Read in English</button>
          <button class="btn sm" type="button" id="drawer-copy-slice">Copy Sliced Decls</button>
          <button class="btn sm" type="button" id="drawer-copy-vbm">Copy VBM Pin</button>
        </div>
        <div id="drawer-english-panel" style="display:none;margin-bottom:16px;"></div>
        ${
          result.imports.length
            ? `<h3 style="margin:0 0 6px;font-family:var(--taste-display);font-size:15px;">Resolved Imports</h3>
               <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:14px;">${result.imports
                 .slice(0, 24)
                 .map((imp) => `<span class="tag mono">${esc(imp)}</span>`)
                 .join("")}</div>`
            : ""
        }
        <h3 style="margin:0 0 6px;font-family:var(--taste-display);font-size:15px;">Declaration Signatures (Proof Bodies Stripped)</h3>
        <pre class="code-preview" style="max-height:360px;overflow:auto;">${highlightLean(result.sliced_text)}</pre>
        <h3 style="margin:14px 0 6px;font-family:var(--taste-display);font-size:15px;">RLM Python Access</h3>
        <pre class="code-block">${esc(pySnippet)}</pre>
      `;

      document.getElementById("drawer-copy-slice")?.addEventListener("click", () => copyText(result.sliced_text, "Sliced declarations copied"));
      document.getElementById("drawer-copy-vbm")?.addEventListener("click", () =>
        copyText(JSON.stringify({ repo: repoName, path: filePath, pinned_sha: sha }, null, 2), "VBM pinned dependency copied")
      );
      let drawerEngStyle = "est";
      const renderDrawerEnglish = () => {
        const panel = document.getElementById("drawer-english-panel");
        if (!panel) return;
        const translatable = (result.declarations || []).filter((d) =>
          ["theorem", "lemma", "def", "abbrev", "example", "axiom", "megatheorem"].includes(d.kind)
        );
        const rows = translatable.slice(0, 30).map((d) => {
          const rawSig = (d.signature || d.header || `${d.kind} ${d.name}`).replace(/:=\s*by\s*\.\.\.\s*$/, ":= by sorry");
          const tr = translateLeanSource(rawSig, drawerEngStyle, "declaration");
          return { decl: d, rawSig, tr };
        });
        const okCount = rows.filter((x) => x.tr.ok).length;
        panel.innerHTML = `
          <div class="inline-english-box" style="margin:0;">
            <div class="inline-english-head">
              <span>Deterministic English Reading (${okCount}/${rows.length} declarations · ${drawerEngStyle.toUpperCase()})</span>
              <div style="display:flex;gap:6px;align-items:center;">
                <button class="act-pill" type="button" id="drawer-eng-toggle-style">${drawerEngStyle === "est" ? "Switch to STE" : "Switch to EST"}</button>
                <button class="act-pill" type="button" id="drawer-eng-hide">Hide</button>
              </div>
            </div>
            ${
              rows.length
                ? `<div style="display:flex;flex-direction:column;gap:10px;max-height:320px;overflow:auto;padding-right:4px;">
                    ${rows
                      .map(
                        ({ decl, rawSig, tr }) => `
                      <div style="padding-bottom:8px;border-bottom:1px solid var(--taste-line-soft);">
                        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:3px;">
                          <code style="font-size:12px;font-weight:600;">${esc(decl.kind)} ${esc(decl.name)}</code>
                          <button class="act-pill" type="button" data-open-translator="${esc(rawSig)}">Open in Translator</button>
                        </div>
                        <div class="inline-english-prose" style="font-size:14px;">${esc(tr.ok ? tr.english : `Source signature: ${rawSig}`)}</div>
                      </div>`
                      )
                      .join("")}
                  </div>`
                : `<div class="inline-english-note">No theorem/lemma/def declarations found in this file.</div>`
            }
          </div>`;
        panel.style.display = "block";
        document.getElementById("drawer-eng-toggle-style")?.addEventListener("click", () => {
          drawerEngStyle = drawerEngStyle === "est" ? "ste" : "est";
          renderDrawerEnglish();
        });
        document.getElementById("drawer-eng-hide")?.addEventListener("click", () => {
          panel.style.display = "none";
        });
      };
      document.getElementById("drawer-read-english")?.addEventListener("click", () => {
        const panel = document.getElementById("drawer-english-panel");
        if (!panel) return;
        if (panel.style.display === "block") {
          panel.style.display = "none";
        } else {
          renderDrawerEnglish();
        }
      });
    } catch (err) {
      bodyEl.innerHTML = `
        <div class="panel-card">
          <p style="margin:0 0 10px;"><strong>Live fetch notice:</strong> ${esc(err.message)}</p>
          <p style="margin:0 0 12px;color:var(--taste-ink-soft);">You can still open the exact SHA-pinned source directly or slice via the local CLI:</p>
          <pre class="code-block">python3 scripts/gigalean.py decls ${esc(repoName)} ${esc(filePath)} --json</pre>
          <a class="btn primary sm" href="${esc(blobUrl)}" target="_blank" rel="noopener">Open Pinned Source on GitHub ↗</a>
        </div>`;
    }
  }

  /* Deterministic Lean 4 -> English Reader (adapted from Robin Miller / FVLT, Apache-2.0) */
  const LTE_EXAMPLES = [
    "theorem equality_symmetry {α : Type} {a b : α} (h : a = b) : b = a := by\n  exact h.symm",
    "theorem natural_add_zero (n : Nat) : n + 0 = n := by\n  simp",
    "theorem positive_step : ∀ n : ℕ, n > 0 → n + 1 > 1 := by\n  omega",
    "lemma swap_and (P Q : Prop) : P ∧ Q ↔ Q ∧ P := by\n  constructor\n  · intro h; exact ⟨h.2, h.1⟩\n  · intro h; exact ⟨h.2, h.1⟩",
    "theorem witness_three : ∃ n : ℕ, n = 3 := by\n  exact ⟨3, rfl⟩",
    "theorem prime_two : Nat.Prime 2 := by\n  decide",
    "def leftTooth (q a : ℕ) : ℂ :=\n  Complex.exp (Complex.I * Real.pi * (a : ℂ) * ((q - 1 : ℕ) : ℂ) / (q : ℂ))",
    "@[megatheorem]\naxiom spectral_gap_positive (n : ℕ) (h : n > 1) : ∀ ε : ℝ, ε > 0 → ∃ N : ℕ, N ≥ n",
  ];

  function translateLeanSource(input, style = "est", mode = "declaration") {
    const notes = [];
    const addNote = (msg) => {
      if (!notes.includes(msg)) notes.push(msg);
    };
    const fail = (msg) => {
      throw new Error(msg);
    };
    const OPEN = "([{⟨⦃";
    const CLOSE = ")]}⟩⦄";

    function clean(s) {
      let out = "";
      let depth = 0;
      let quote = false;
      for (let i = 0; i < s.length; i++) {
        const a = s[i];
        const b = s[i + 1];
        if (depth) {
          if (a === "/" && b === "-") {
            depth++;
            i++;
          } else if (a === "-" && b === "/") {
            depth--;
            i++;
            if (!depth) out += " ";
          } else if (a === "\n") {
            out += "\n";
          }
          continue;
        }
        if (quote) {
          out += a;
          if (a === "\\" && i + 1 < s.length) out += s[++i];
          else if (a === '"') quote = false;
          continue;
        }
        if (a === '"') {
          quote = true;
          out += a;
          continue;
        }
        if (a === "/" && b === "-") {
          depth = 1;
          i++;
          continue;
        }
        if (a === "-" && b === "-") {
          while (i + 1 < s.length && s[i + 1] !== "\n") i++;
          out += " ";
          continue;
        }
        out += a;
      }
      if (depth || quote) fail("Unclosed comment or string.");
      return out.trim();
    }

    function scan(s, visit) {
      const stack = [];
      let q = false;
      for (let i = 0; i < s.length; i++) {
        const c = s[i];
        if (q) {
          if (c === "\\") {
            i++;
            continue;
          }
          if (c === '"') q = false;
          continue;
        }
        if (c === '"') {
          q = true;
          continue;
        }
        if (OPEN.includes(c)) {
          stack.push(c);
          continue;
        }
        if (CLOSE.includes(c)) {
          const a = stack.pop();
          if (!a || OPEN.indexOf(a) !== CLOSE.indexOf(c)) {
            fail("Unbalanced delimiters near " + s.slice(Math.max(0, i - 12), i + 12));
          }
          continue;
        }
        if (!stack.length) {
          const v = visit(i);
          if (v !== undefined) return v;
        }
      }
      if (stack.length || q) fail("Unclosed delimiters in statement.");
      return undefined;
    }

    function top(s, ops) {
      return scan(s, (i) => {
        for (const op of ops) {
          if (s.startsWith(op, i)) return { i, op };
        }
        return undefined;
      });
    }

    function bracketEnd(s) {
      const st = [];
      let q = false;
      for (let i = 0; i < s.length; i++) {
        const c = s[i];
        if (q) {
          if (c === "\\") i++;
          else if (c === '"') q = false;
          continue;
        }
        if (c === '"') {
          q = true;
          continue;
        }
        if (OPEN.includes(c)) {
          st.push(c);
        } else if (CLOSE.includes(c)) {
          const a = st.pop();
          if (!a || OPEN.indexOf(a) !== CLOSE.indexOf(c)) fail("Mismatched binder delimiters.");
          if (!st.length) return i;
        }
      }
      fail("Unclosed binder or expression.");
    }

    function strip(s) {
      let cur = s.trim();
      while (cur.startsWith("(") && bracketEnd(cur) === cur.length - 1) {
        cur = cur.slice(1, -1).trim();
      }
      return cur;
    }

    const exact = (s) => `‹${s.trim().replace(/\s+/g, " ")}›`;

    function typeWords(t) {
      const types = {
        Nat: "natural numbers",
        "ℕ": "natural numbers",
        Int: "integers",
        "ℤ": "integers",
        Rat: "rational numbers",
        "ℚ": "rational numbers",
        Real: "real numbers",
        "ℝ": "real numbers",
        Complex: "complex numbers",
        "ℂ": "complex numbers",
        Prop: "propositions",
        Bool: "Boolean values",
        String: "strings",
        Unit: "the unit type",
      };
      return types[t] || `the Lean type ${exact(t)}`;
    }

    function splitBinder(raw, delim) {
      const c = top(raw, [":"]);
      if (c && raw[c.i + 1] === "=") fail("Default-value binders are not supported.");
      if (!c) {
        if (delim === "[") return { names: [], type: raw.trim(), kind: "instance" };
        return { names: raw.trim().split(/\s+/), type: null, kind: "inferred" };
      }
      const ns = raw.slice(0, c.i).trim();
      const ty = raw.slice(c.i + 1).trim();
      if (!ty || !ns) fail("Incomplete binder.");
      if (!/^[\p{L}\p{N}_'₀-₉.\s]+$/u.test(ns)) fail("Unsupported binder pattern: " + ns);
      return {
        names: ns.split(/\s+/),
        type: ty,
        kind: delim === "[" ? "instance" : delim === "{" || delim === "⦃" ? "implicit" : "explicit",
      };
    }

    function quantBinders(s) {
      let cur = s.trim();
      const out = [];
      while (cur && "([{⦃".includes(cur[0])) {
        const end = bracketEnd(cur);
        out.push(splitBinder(cur.slice(1, end), cur[0]));
        cur = cur.slice(end + 1).trim();
      }
      if (cur) out.push(splitBinder(cur, "("));
      if (!out.length) fail("Missing quantified variable.");
      return out;
    }

    function termReading(source, depth = 0) {
      if (depth > 45) fail("Definition expression nested too deeply.");
      const s = strip(source);
      if (!s) fail("Missing definition expression.");
      const atom = { "Complex.I": "the imaginary unit i", "Real.pi": "pi (π)", "Complex.pi": "‹Complex.pi›" };
      if (Object.prototype.hasOwnProperty.call(atom, s)) return atom[s];
      if (/^[\p{L}_][\p{L}\p{N}_'₀-₉]*$/u.test(s) || /^[0-9]+(?:\.[0-9]+)?$/.test(s)) return s;
      const colon = top(s, [":"]);
      if (colon && s[colon.i + 1] !== "=") {
        const left = s.slice(0, colon.i).trim();
        const ty = s.slice(colon.i + 1).trim();
        if (!left || !ty) fail("Incomplete type ascription.");
        return `(${termReading(left, depth + 1)}, interpreted in ${typeWords(ty)})`;
      }
      if (/[;|=<>≤≥↔→∀∃∧∨]/u.test(s) || /\b(let|if|match|fun|by|do|show|have|calc)\b/u.test(s)) {
        addNote("A definition subexpression was preserved as source notation.");
        return exact(s);
      }
      for (const group of [[" + ", " - "], [" * ", " / "]]) {
        let last = null;
        scan(s, (i) => {
          for (const op of group) {
            if (s.startsWith(op, i)) last = { i, op };
          }
        });
        if (last) {
          const l = s.slice(0, last.i);
          const r = s.slice(last.i + last.op.length);
          const w = { " + ": "plus", " - ": "minus", " * ": "multiplied by", " / ": "divided by" };
          return `(${termReading(l, depth + 1)} ${w[last.op]} ${termReading(r, depth + 1)})`;
        }
      }
      const pow = top(s, [" ^ "]);
      if (pow) {
        return `(${termReading(s.slice(0, pow.i), depth + 1)} raised to the power ${termReading(s.slice(pow.i + pow.op.length), depth + 1)})`;
      }
      const funcs = {
        "Complex.exp": "the complex exponential",
        "Real.exp": "the real exponential",
        "Real.sin": "the sine",
        "Real.cos": "the cosine",
        "Real.tan": "the tangent",
        "Real.log": "the real logarithm",
        "Real.sqrt": "the real square root",
        "Complex.conj": "complex conjugation",
        "Complex.abs": "complex absolute value",
      };
      for (const [fn, words] of Object.entries(funcs)) {
        if (s.startsWith(fn + " ")) {
          const arg = s.slice(fn.length).trim();
          if (arg.startsWith("(") && bracketEnd(arg) === arg.length - 1) return `${words} of ${termReading(arg, depth + 1)}`;
          if (/^[\p{L}_][\p{L}\p{N}_'₀-₉]*$|^[0-9]+$/u.test(arg)) return `${words} of ${termReading(arg, depth + 1)}`;
        }
      }
      addNote("An unexpanded definition term is retained in ‹Lean source notation›.");
      return exact(s);
    }

    function render(src, depth = 0) {
      if (depth > 55) fail("Expression is nested too deeply.");
      const s = strip(src);
      if (!s) fail("Missing proposition.");
      if (/^(∀|∃[!]?)(?=\s|[({⦃\p{L}_])/u.test(s)) {
        const q = s.match(/^(∀|∃!?)/u)[0];
        const r = s.slice(q.length).trim();
        const comma = top(r, [","]);
        if (!comma) fail("Quantifier has no top-level comma.");
        const bs = quantBinders(r.slice(0, comma.i));
        const body = render(r.slice(comma.i + 1), depth + 1);
        const intro = bs.map((b) => b.names.join(", ") + (b.type ? ` in ${typeWords(b.type)}` : " (type inferred)")).join("; ");
        return `${q === "∀" ? "for every " : q === "∃!" ? "there exists a unique " : "there exists "}${intro}, ${q === "∀" ? "" : "such that "}(${body})`;
      }
      if (top(s, ["∀", "∃"])) {
        addNote("An unparenthesized nested quantifier was retained as source notation to avoid misreading its scope.");
        return `${exact(s)} holds`;
      }
      for (const group of [["↔", "<->"], ["→", "->"], ["∨", "\\/"], ["∧", "/\\"]]) {
        const p = top(s, group);
        if (p) {
          const a = render(s.slice(0, p.i), depth + 1);
          const b = render(s.slice(p.i + p.op.length), depth + 1);
          if (group[0] === "→") return `if (${a}), then (${b})`;
          const word = { "↔": "if and only if", "∨": "or", "∧": "and" }[group[0]];
          return `(${a}) ${word} (${b})`;
        }
      }
      if (s.startsWith("¬")) return `it is not the case that (${render(s.slice(1), depth + 1)})`;
      if (/(^|\s)(let|if|match|fun|by|do|show|have|calc)(\s|$)/u.test(s) || /[|;]/.test(s)) {
        addNote("A complex or custom expression was retained as exact source notation.");
        return `${exact(s)} holds`;
      }
      const rels = ["≤", "≥", "≠", "∈", "∉", "⊆", "⊂", "∣", "<=", ">=", "!=", "=", "<", ">"];
      const p = top(s, rels);
      if (p) {
        const l = s.slice(0, p.i).trim();
        const r = s.slice(p.i + p.op.length).trim();
        if (!l || !r) fail("Incomplete relation.");
        if (top(r, rels) || top(l, rels)) {
          addNote("A chained relation was retained as source notation.");
          return `${exact(s)} holds`;
        }
        const words = {
          "=": "equals",
          "≠": "does not equal",
          "!=": "does not equal",
          "<": "is less than",
          ">": "is greater than",
          "≤": "is less than or equal to",
          "<=": "is less than or equal to",
          "≥": "is greater than or equal to",
          ">=": "is greater than or equal to",
          "∈": "belongs to",
          "∉": "does not belong to",
          "⊆": "is a subset of",
          "⊂": "is a proper subset of",
          "∣": "divides",
        };
        return `${exact(l)} ${words[p.op]} ${exact(r)}`;
      }
      if (s === "True") return "the proposition True holds";
      if (s === "False") return "the proposition False holds";
      if (/^Nat\.Prime\s+[\p{L}\p{N}_'₀-₉]+$/u.test(s)) return `${exact(s.slice(10))} is a prime natural number`;
      addNote("Unexpanded Lean predicates and expressions are retained in ‹source notation›.");
      return `${exact(s)} holds`;
    }

    function binderText(b) {
      const n = b.names.join(", ");
      if (b.kind === "instance") return `Assume an instance${n ? " " + n : ""} of ${exact(b.type)}.`;
      if (!b.type) return `Let ${n} be inferred by Lean.`;
      const t = strip(b.type);
      if (top(t, ["↔", "→", "∨", "∧", "≤", "≥", "≠", "∈", "∉", "⊆", "⊂", "∣", "=", "<", ">"]) && !/^(Type|Sort)\b/.test(b.type)) {
        if (top(t, ["↔", "∨", "∧", "≤", "≥", "≠", "∈", "∉", "⊆", "⊂", "∣", "=", "<", ">"]) && !top(t, ["→", "->"])) {
          return `Assume (${render(t)}) (named ${n}).`;
        }
      }
      return `Let ${n} range over ${typeWords(b.type)}${b.kind === "implicit" ? " (implicit)." : "."}`;
    }

    try {
      const rawStr = String(input || "");
      if (rawStr.length > 50000) fail("Input exceeds 50,000 characters.");
      let s = clean(rawStr);
      let name = "";
      const binders = [];
      let proof = false;
      let prop = "";
      let kind = "proposition";
      let resultType = null;
      if (!s) fail("Paste a Lean declaration or proposition.");

      if (mode === "declaration") {
        const m = s.match(
          /^(?:@\[[^\]]*\]\s*)*(?:(?:private|protected|public|noncomputable|unsafe|partial)\s+)*(theorem|lemma|example|def|abbrev|axiom|megatheorem)\b\s*/u
        );
        if (!m) {
          fail("Expected one theorem, lemma, example, def, abbrev, axiom, or megatheorem. Remove imports/namespace lines or select Proposition mode.");
        }
        kind = m[1];
        s = s.slice(m[0].length).trim();
        if (kind !== "example") {
          const nm = s.match(/^[^\s([{⦃:=]+/u);
          if (!nm) fail("The declaration needs a name.");
          name = nm[0];
          s = s.slice(name.length).trim();
        } else {
          name = "example";
        }
        while (s && "([{⦃".includes(s[0])) {
          const end = bracketEnd(s);
          binders.push(splitBinder(s.slice(1, end), s[0]));
          s = s.slice(end + 1).trim();
        }
        if (kind === "def" || kind === "abbrev") {
          const assignment = top(s, [":="]);
          if (!assignment) fail("Expected ':=' and a definition body.");
          const head = s.slice(0, assignment.i).trim();
          if (head) {
            if (!head.startsWith(":")) fail("Unsupported definition signature.");
            resultType = head.slice(1).trim();
            if (!resultType) fail("Missing result type.");
          }
          prop = s.slice(assignment.i + 2).trim();
          if (!prop) fail("Missing definition body.");
          scan(prop, () => undefined);
          if (/^(by|where)\b/.test(prop)) addNote("Tactic or equation-style definitions require Lean elaboration.");
          const lines = binders.map(binderText);
          const args = binders.flatMap((b) => b.names).join(", ");
          lines.push(`Define ${name}${args ? `(${args})` : ""}${resultType ? ` with result in ${typeWords(resultType)}` : " (result type inferred by Lean)"}.`);
          lines.push(`Its value is ${termReading(prop)}.`);
          addNote("Type annotations are preserved; actual coercion insertion and arithmetic instances require elaboration. Natural-number subtraction is truncated at zero.");
          return {
            ok: true,
            name,
            kind,
            binders,
            prop: (resultType ? `: ${resultType} :=\n` : ":=\n") + prop,
            english: style === "ste" ? lines.join("\n") : lines.join(" "),
            proof: false,
            notes,
          };
        }
        if (!s.startsWith(":") || s.startsWith(":=")) fail("Expected ':' and an explicit proposition after the binders.");
        s = s.slice(1).trim();
        const assignment = top(s, [":="]);
        if (assignment) {
          proof = true;
          s = s.slice(0, assignment.i).trim();
        }
        prop = s;
      } else {
        prop = s;
        if (top(s, [":="])) fail("Proposition mode does not accept a proof or definition.");
      }

      scan(prop, () => undefined);
      if (/\b(sorry|admit)\b/u.test(prop)) addNote("The statement contains sorry/admit; no validity is established.");
      if (kind === "axiom" || kind === "megatheorem") {
        addNote(`Declared as ${kind}; treated as an assumed statement rather than a kernel-proved theorem.`);
      }
      const clause = render(prop);
      const lines = binders.map(binderText);
      if (lines.length) {
        lines.push(`Then ${clause}.`);
      } else {
        lines.push(`${clause.charAt(0).toUpperCase() + clause.slice(1)}.`);
      }
      return {
        ok: true,
        name,
        kind,
        binders,
        prop,
        english: style === "ste" ? lines.join("\n") : lines.join(" "),
        proof,
        notes,
      };
    } catch (err) {
      return { ok: false, error: err.message || String(err), notes };
    }
  }

  let translatorReady = false;

  function runTranslatorUI() {
    const inp = document.getElementById("lte-input");
    const modeEl = document.getElementById("lte-mode");
    const styleEl = document.getElementById("lte-style");
    const statusEl = document.getElementById("lte-status");
    const engEl = document.getElementById("lte-english");
    const formalEl = document.getElementById("lte-formal");
    const notesEl = document.getElementById("lte-notes");
    const copyBtn = document.getElementById("lte-copy");
    const kindEl = document.getElementById("lte-kind-badge");
    if (!inp || !statusEl || !engEl) return;

    const r = translateLeanSource(inp.value, styleEl?.value || "est", modeEl?.value || "declaration");
    statusEl.className = `translator-status${r.ok ? "" : " err"}`;
    statusEl.textContent = r.ok
      ? `Translation complete · ${(styleEl?.value || "est").toUpperCase()}${r.name ? ` · ${r.kind} ${r.name}` : ""}`
      : "Unable to read this source";
    engEl.textContent = r.ok ? r.english : r.error;
    if (formalEl) formalEl.innerHTML = r.ok ? highlightLean(r.prop) : "";
    if (notesEl) notesEl.textContent = r.ok ? r.notes.join("\n") : "Try a single definition, theorem, lemma, or axiom — or switch Input to Proposition only.";
    if (copyBtn) copyBtn.disabled = !r.ok;
    if (kindEl) kindEl.textContent = r.ok ? `${r.kind || "declaration"}` : "error";
  }

  function initTranslatorView(opts = {}) {
    const inp = document.getElementById("lte-input");
    const exSel = document.getElementById("lte-examples");
    const modeEl = document.getElementById("lte-mode");
    const styleEl = document.getElementById("lte-style");
    if (!inp) return;

    if (!translatorReady) {
      translatorReady = true;
      const loadSelectedExample = () => {
        if (modeEl) modeEl.value = "declaration";
        const idx = Number(exSel?.value || 0);
        inp.value = LTE_EXAMPLES[idx] || LTE_EXAMPLES[0];
        runTranslatorUI();
      };
      exSel?.addEventListener("change", loadSelectedExample);
      document.getElementById("lte-load")?.addEventListener("click", loadSelectedExample);
      document.getElementById("lte-run")?.addEventListener("click", runTranslatorUI);
      modeEl?.addEventListener("change", runTranslatorUI);
      styleEl?.addEventListener("change", runTranslatorUI);
      document.getElementById("lte-clear")?.addEventListener("click", () => {
        inp.value = "";
        document.getElementById("lte-english").textContent = "";
        document.getElementById("lte-formal").textContent = "";
        document.getElementById("lte-notes").textContent = "";
        const st = document.getElementById("lte-status");
        if (st) {
          st.className = "translator-status";
          st.textContent = "Paste Lean 4 source to begin.";
        }
        const cb = document.getElementById("lte-copy");
        if (cb) cb.disabled = true;
        inp.focus();
      });
      document.getElementById("lte-copy")?.addEventListener("click", () => {
        const txt = document.getElementById("lte-english")?.textContent || "";
        if (txt) copyText(txt, "English reading copied");
      });
      inp.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
          e.preventDefault();
          runTranslatorUI();
        }
      });
    }

    if (opts.source) {
      if (modeEl) modeEl.value = opts.mode || "declaration";
      inp.value = opts.source;
      runTranslatorUI();
    } else if (!inp.value.trim()) {
      const idx = Number(exSel?.value || 0);
      inp.value = LTE_EXAMPLES[idx] || LTE_EXAMPLES[0];
      runTranslatorUI();
    }
  }

  function toggleInlineEnglish(cardEl, rawLean) {
    if (!cardEl) return;
    const existing = cardEl.querySelector(".inline-english-box");
    if (existing) {
      existing.remove();
      return;
    }
    const cleanLean = String(rawLean || "").replace(/:=\s*by\s*\.\.\.\s*$/, ":= by sorry");
    let curStyle = "est";
    const box = document.createElement("div");
    box.className = "inline-english-box";

    const renderBox = () => {
      let r = translateLeanSource(cleanLean, curStyle, "declaration");
      if (!r.ok) {
        const propFallback = translateLeanSource(cleanLean, curStyle, "proposition");
        if (propFallback.ok) r = propFallback;
      }
      box.innerHTML = `
        <div class="inline-english-head">
          <span>English Reading (${curStyle.toUpperCase()} · Deterministic)</span>
          <div style="display:flex;gap:6px;align-items:center;">
            <button class="act-pill" type="button" data-inline-toggle-style>${curStyle === "est" ? "STE" : "EST"}</button>
            <button class="act-pill" type="button" data-open-translator="${esc(cleanLean)}">Open in Translator</button>
          </div>
        </div>
        <div class="inline-english-prose">${esc(r.ok ? r.english : r.error)}</div>
        ${r.ok && r.notes.length ? `<div class="inline-english-note">${esc(r.notes[0])}</div>` : ""}`;
      box.querySelector("[data-inline-toggle-style]")?.addEventListener("click", (ev) => {
        ev.stopPropagation();
        curStyle = curStyle === "est" ? "ste" : "est";
        renderBox();
      });
    };

    renderBox();
    const footer = cardEl.querySelector(".card-footer");
    if (footer) cardEl.insertBefore(box, footer);
    else cardEl.appendChild(box);
  }

  /* Proof Submission Modal & Live Client-Side Lean Audit */
  function auditLeanClient(code) {
    const lines = code.split(/\r?\n/);
    const declRe =
      /^\s*(?:(?:private|protected|noncomputable|unsafe|partial)\s+)*(theorem|lemma|def|abbrev|structure|class|inductive|axiom|instance|opaque)\s+([A-Za-z0-9_'.]+)/;
    const decls = [];
    const axioms = [];
    const sorries = [];
    let megas = 0;
    for (let i = 0; i < lines.length; i++) {
      const stripped = lines[i].split("--")[0];
      if (/@\[(?:megatheorem|megatheorem_corollary)\b/.test(stripped)) megas++;
      const m = declRe.exec(stripped);
      if (m) {
        decls.push({ kind: m[1], name: m[2] });
        if (m[1] === "axiom") axioms.push(m[2]);
      }
      if (/(?<![A-Za-z0-9_])sorry(?![A-Za-z0-9_])/.test(stripped)) sorries.push(i + 1);
    }
    return { decls, axioms, sorries, megas };
  }

  function updateLiveLeanAudit() {
    const code = document.getElementById("sub-code").value || "";
    const box = document.getElementById("live-lean-audit");
    if (!code.trim()) {
      box.innerHTML = `<span class="tag">Paste Lean 4 code above for instant static audit</span>`;
      return;
    }
    const a = auditLeanClient(code);
    box.innerHTML = `
      <span class="tag ${a.decls.length ? "good" : "warn"}">${a.decls.length} declaration${a.decls.length === 1 ? "" : "s"}</span>
      <span class="tag ${a.sorries.length === 0 ? "good" : "warn"}">${a.sorries.length === 0 ? "sorry-free" : `${a.sorries.length} sorry line(s)`}</span>
      <span class="tag ${a.axioms.length === 0 && a.megas === 0 ? "good" : "warn"}">${a.axioms.length === 0 && a.megas === 0 ? "axiom-free" : `${a.axioms.length} axiom / ${a.megas} megatheorem`}</span>
      ${a.decls.slice(0, 3).map((d) => `<span class="tag mono">${esc(d.kind)} ${esc(d.name)}</span>`).join("")}
    `;
  }

  function collectSubmissionPayload() {
    const kind = state.submitKind;
    const base = {
      kind,
      title: document.getElementById("sub-title").value.trim(),
      author: document.getElementById("sub-author").value.trim(),
      affiliation: document.getElementById("sub-affiliation").value.trim(),
      domain: document.getElementById("sub-domain").value,
      paper_id: document.getElementById("sub-paper-id").value.trim() || undefined,
      lean_toolchain: document.getElementById("sub-toolchain").value.trim(),
      notes: document.getElementById("sub-notes").value.trim(),
    };
    if (kind === "repository") {
      base.repo_url = document.getElementById("sub-repo-url").value.trim();
      base.commit_sha = document.getElementById("sub-commit-sha").value.trim() || undefined;
      base.tier = document.getElementById("sub-tier").value;
      base.proof_assistant = document.getElementById("sub-assistant").value;
    } else {
      base.proof_assistant = "lean4";
      base.lean_code = document.getElementById("sub-code").value.trim();
    }
    return base;
  }

  function buildFormalizationYaml(p) {
    const lines = [
      `# Generated by MIT CBA GigaLean (https://gigalean.org)`,
      `title: ${JSON.stringify(p.title || "Untitled Formalization")}`,
      `author: ${JSON.stringify(p.author || "")}`,
      `affiliation: ${JSON.stringify(p.affiliation || "")}`,
      `proof_assistant: ${p.proof_assistant || "lean4"}`,
      `lean_toolchain: ${JSON.stringify(p.lean_toolchain || "leanprover/lean4:v4.16.0")}`,
      `domain: ${p.domain || "formalized-papers-general"}`,
    ];
    if (p.paper_id) lines.push(`paper_id: ${JSON.stringify(p.paper_id)}`);
    if (p.repo_url) lines.push(`repository: ${p.repo_url}`);
    if (p.commit_sha) lines.push(`commit_sha: ${p.commit_sha}`);
    if (p.notes) lines.push(`notes: ${JSON.stringify(p.notes)}`);
    return lines.join("\n") + "\n";
  }

  function openTrackerSubmission(baseUrl) {
    const p = collectSubmissionPayload();
    if (!p.title || !p.author) {
      showToast("Please fill in Title and Author first.");
      return;
    }
    const issueTitle = `[Proof Submission] ${p.title}`;
    const body = [
      `### MIT CBA GigaLean Proof Submission`,
      ``,
      "```json",
      JSON.stringify(p, null, 2),
      "```",
      ``,
      "```yaml",
      buildFormalizationYaml(p).trim(),
      "```",
    ].join("\n");
    const url = `${baseUrl}/issues/new?title=${encodeURIComponent(issueTitle)}&body=${encodeURIComponent(body)}`;
    window.open(url, "_blank", "noopener");
  }

  function downloadYamlFile() {
    const p = collectSubmissionPayload();
    const yaml = buildFormalizationYaml(p);
    const blob = new Blob([yaml], { type: "text/yaml;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "formalization.yaml";
    a.click();
    URL.revokeObjectURL(a.href);
    showToast("Downloaded formalization.yaml");
  }

  async function handleApiSubmission(e) {
    e.preventDefault();
    const resEl = document.getElementById("submit-result");
    const payload = collectSubmissionPayload();
    if (payload.kind === "proof_snippet" && !payload.lean_code) {
      resEl.className = "submit-result visible";
      resEl.innerHTML = `<strong>Missing Lean 4 code:</strong> Paste a theorem or lemma before submitting.`;
      return;
    }
    if (payload.kind === "repository" && !payload.repo_url) {
      resEl.className = "submit-result visible";
      resEl.innerHTML = `<strong>Missing repository URL:</strong> Enter a GitHub or Forgejo URL.`;
      return;
    }

    if (state.apiOnline) {
      try {
        const apiBase = getApiBase();
        const headers = { "Content-Type": "application/json" };
        const sessionTok = localStorage.getItem("gigalean_session_token") || "";
        if (sessionTok && apiBase === defaultApiBase()) {
          headers.Authorization = `Bearer ${sessionTok}`;
        }
        const resp = await fetch(`${apiBase}/api/v1/submissions`, {
          method: "POST",
          headers,
          body: JSON.stringify(payload),
        });
        const data = await resp.json();
        resEl.className = "submit-result visible";
        if (resp.ok && data.ok) {
          const sub = data.submission || {};
          const sid = sub.submission_id || "";
          const isSnippet = sub.kind === "proof_snippet" && sub.proof_assistant === "lean4";
          resEl.innerHTML = `
            <div style="color:var(--taste-good);font-weight:600;margin-bottom:6px;">✓ Proof submitted to GigaLean intake queue (${esc(sid)})</div>
            <div>Saved to <code>${esc(sub.saved_meta_file || "")}</code>.</div>
            ${isSnippet ? `<div id="t0-verify-status" style="margin-top:8px;"><span class="tag">⏳ Queued for live T0 Lean 4.37.1 kernel verification (turbo-lean + bwrap)...</span></div>` : ""}
          `;
          showToast("Proof submitted to GigaLean API!");
          if (isSnippet && sid) {
            pollSubmissionT0Status(apiBase, sid);
          }
          return;
        }
        const errText = data.error || (data.errors || ["Unknown error"]).join(" ");
        resEl.innerHTML = `<strong style="color:var(--taste-accent);">Submission failed:</strong> ${esc(errText)}`;
        return;
      } catch (err) {
        // fall through to static guidance
      }
    }

    // Static CDN mode fallback: store draft locally + guide one-click GitHub/Forgejo intake
    const drafts = JSON.parse(localStorage.getItem("gigalean_submissions") || "[]");
    drafts.unshift({ ...payload, savedAt: new Date().toISOString() });
    localStorage.setItem("gigalean_submissions", JSON.stringify(drafts.slice(0, 20)));
    resEl.className = "submit-result visible";
    resEl.innerHTML = `
      <div style="font-weight:600;margin-bottom:6px;">Static CDN mode detected — submission validated &amp; staged locally.</div>
      <div style="color:var(--taste-ink-soft);margin-bottom:8px;">Complete submission via one-click GitHub/Forgejo intake (automated CI validates &amp; indexes it), or start <code>python3 scripts/gigalean_mcp.py --transport http</code> to submit directly via API.</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button class="btn primary sm" type="button" id="res-gh-btn">Open GitHub Submission ↗</button>
        <button class="btn sm" type="button" id="res-fj-btn">Open MIT CBA Forgejo ↗</button>
        <button class="btn sm" type="button" id="res-copy-json">Copy Submission JSON</button>
      </div>
    `;
    document.getElementById("res-gh-btn")?.addEventListener("click", () => openTrackerSubmission(GITHUB_REPO));
    document.getElementById("res-fj-btn")?.addEventListener("click", () => openTrackerSubmission(FORGEJO_REPO));
    document.getElementById("res-copy-json")?.addEventListener("click", () => copyText(JSON.stringify(payload, null, 2), "Submission JSON copied"));
  }

  async function pollSubmissionT0Status(apiBase, subId) {
    const statusEl = document.getElementById("t0-verify-status");
    if (!statusEl) return;
    for (let attempt = 0; attempt < 15; attempt++) {
      await new Promise((r) => setTimeout(r, 1500));
      try {
        const resp = await fetch(`${apiBase}/api/v1/submissions/${encodeURIComponent(subId)}`, { cache: "no-store" });
        if (!resp.ok) continue;
        const data = await resp.json();
        const t0 = (data.submission || {}).t0_verification || {};
        if (t0.status === "t0_kernel_verified" && t0.verified) {
          const receiptUrl = `${apiBase}/api/v1/submissions/${encodeURIComponent(subId)}/receipt`;
          const blake = (t0.receipt_blake3 || "").slice(0, 16);
          const sandbox = t0.sandbox_backend || "bwrap";
          statusEl.innerHTML = `
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:6px;">
              <span class="tag good" style="font-weight:600;">✓ T0 Kernel Verified (${esc(t0.toolchain || "Lean 4.37.1")} · ${esc(sandbox)} · Ed25519)</span>
              <a class="btn sm" href="${esc(receiptUrl)}" target="_blank" rel="noopener">View VerificationReceipt JSON ↗</a>
            </div>
            ${blake ? `<div style="font-size:12px;color:var(--taste-ink-soft);margin-top:4px;">BLAKE3: <code>${esc(blake)}…</code> · ${esc(Math.round(t0.elapsed_ms || 0))} ms</div>` : ""}
          `;
          return;
        }
        if (t0.status === "t0_rejected") {
          const reasons = (t0.reasons || ["Kernel verification failed"]).join("; ");
          statusEl.innerHTML = `<span class="tag warn">✗ T0 Kernel Rejected: ${esc(reasons)}</span>`;
          return;
        }
      } catch (_err) {
        // retry
      }
    }
  }

  /* Event Wiring */
  function bindEvents() {
    document.querySelectorAll("[data-toggle-theme]").forEach((btn) => btn.addEventListener("click", toggleTheme));

    document.getElementById("rail-toggle")?.addEventListener("click", () => {
      document.getElementById("app-shell").classList.toggle("rail-collapsed");
    });

    document.querySelectorAll("[data-nav]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.preventDefault();
        switchView(el.dataset.nav, { focus: el.dataset.mcpFocus });
      });
    });

    // Global pill search
    const searchForm = document.getElementById("global-search-form");
    const searchInput = document.getElementById("global-search-input");
    const clearBtn = document.getElementById("global-search-clear");

    searchForm.addEventListener("submit", (e) => {
      e.preventDefault();
      state.searchQuery = searchInput.value;
      clearBtn.classList.toggle("visible", !!state.searchQuery.trim());
      if (state.activeView === "papers") {
        document.getElementById("paper-q").value = state.searchQuery;
        renderPapers();
      } else if (state.activeView === "leaderboard") {
        const lbQ = document.getElementById("lb-q");
        if (lbQ) lbQ.value = state.searchQuery;
        state.lbPage = 1;
        renderLeaderboard();
      } else if (state.activeView === "typesearch" || looksLikeTypeSearchQuery(state.searchQuery)) {
        switchView("typesearch", { query: state.searchQuery });
      } else if (state.activeView === "verticals") {
        const vQ = document.getElementById("verticals-q");
        if (vQ) vQ.value = state.searchQuery;
        renderAppliedVerticals();
      } else if (state.activeView === "researchers") {
        const rQ = document.getElementById("researchers-q");
        if (rQ) rQ.value = state.searchQuery;
        renderResearchers();
      } else if (state.activeView === "repos") {
        document.getElementById("repo-q").value = state.searchQuery;
        const palomarCount = state.repos.filter((r) => isPalomarVerified(r)).length;
    const palBtn = document.getElementById("repo-palomar-btn");
    if (palBtn) {
      palBtn.textContent = palomarCount ? `✓ Palomar Verified (${fmt(palomarCount)})` : "✓ Palomar Verified";
      palBtn.style.display = palomarCount ? "" : "none";
    }
    const diffoCount = state.repos.filter((r) => isDiffoAudited(r)).length;
    const diffoBtn = document.getElementById("repo-diffo-btn");
    if (diffoBtn) {
      diffoBtn.textContent = diffoCount ? `✓ Diffo Audited (${fmt(diffoCount)})` : "✓ Diffo Audited";
      diffoBtn.style.display = diffoCount ? "" : "none";
    }

    renderRepos();
      } else {
        switchView("explore");
        renderExplore();
      }
    });

    searchInput.addEventListener("input", () => {
      clearBtn.classList.toggle("visible", !!searchInput.value.trim());
    });

    clearBtn.addEventListener("click", () => {
      searchInput.value = "";
      state.searchQuery = "";
      clearBtn.classList.remove("visible");
      renderExplore();
    });

    // Tier chips
    document.querySelectorAll("[data-tier-filter]").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.querySelectorAll("[data-tier-filter]").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        state.tierFilter = chip.dataset.tierFilter;
        switchView("explore");
        renderExplore();
      });
    });

    // Right rail "Try asking" quick queries
    document.querySelectorAll("[data-quick-query]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const q = btn.dataset.quickQuery;
        const targetView = btn.dataset.quickView || "explore";
        searchInput.value = q;
        state.searchQuery = q;
        clearBtn.classList.add("visible");
        if (targetView === "papers") {
          document.getElementById("paper-q").value = q;
          switchView("papers");
        } else {
          switchView("explore");
          renderExplore();
        }
      });
    });

    // Explore domain sort toggle (Size vs. Repos)
    document.querySelectorAll("[data-explore-sort]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.exploreSort === "repos" ? "repos" : "size";
        state.exploreSort = mode;
        document.querySelectorAll("[data-explore-sort]").forEach((b) => {
          const isAct = b.dataset.exploreSort === mode;
          b.classList.toggle("active", isAct);
          b.setAttribute("aria-pressed", isAct ? "true" : "false");
        });
        renderExplore();
      });
    });

    // Applied Verticals filter & sort toggle (Size vs. Repos)
    document.getElementById("verticals-q")?.addEventListener("input", renderAppliedVerticals);
    document.querySelectorAll("[data-verticals-sort]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.verticalsSort === "repos" ? "repos" : "size";
        state.verticalsSort = mode;
        document.querySelectorAll("[data-verticals-sort]").forEach((b) => {
          const isAct = b.dataset.verticalsSort === mode;
          b.classList.toggle("active", isAct);
          b.setAttribute("aria-pressed", isAct ? "true" : "false");
        });
        renderAppliedVerticals();
      });
    });

    // Researchers directory filters, tabs & profile modals
    document.querySelectorAll("[data-res-tab]").forEach((tab) => {
      tab.addEventListener("click", () => {
        document.querySelectorAll("[data-res-tab]").forEach((t) => {
          t.classList.remove("active");
          t.setAttribute("aria-selected", "false");
        });
        tab.classList.add("active");
        tab.setAttribute("aria-selected", "true");
        state.researchersTab = tab.dataset.resTab || "researcher";
        state.researchersPage = 1;
        renderResearchers();
      });
    });
    ["researchers-q", "researchers-sort"].forEach((id) =>
      document.getElementById(id)?.addEventListener("input", () => {
        state.researchersPage = 1;
        renderResearchers();
      })
    );
    document.getElementById("researchers-my-profile-btn")?.addEventListener("click", () => {
      if (state.myHandle) openProfile(state.myHandle);
    });

    const profileBackdrop = document.getElementById("profile-backdrop");
    bindProfileAccess();
    bindBackupEmails();
    document.getElementById("close-profile-modal")?.addEventListener("click", () => profileBackdrop?.classList.remove("open"));
    document.getElementById("cancel-profile-btn")?.addEventListener("click", () => profileBackdrop?.classList.remove("open"));
    profileBackdrop?.addEventListener("click", (e) => {
      if (e.target === profileBackdrop) profileBackdrop.classList.remove("open");
    });
    document.getElementById("profile-builder-form")?.addEventListener("submit", handleProfileFormSubmit);
    document.getElementById("prof-bib-file")?.addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const text = await file.text();
      const ta = document.getElementById("prof-bibtex");
      if (ta) ta.value = text;
      showToast(`Loaded ${file.name} (${fmt(text.length)} chars)`);
    });

    const claimBackdrop = document.getElementById("claim-proof-backdrop");
    document.getElementById("close-claim-proof-modal")?.addEventListener("click", () => claimBackdrop?.classList.remove("open"));
    claimBackdrop?.addEventListener("click", (e) => {
      if (e.target === claimBackdrop) claimBackdrop.classList.remove("open");
    });
    document.getElementById("claim-proof-form")?.addEventListener("submit", handleClaimProofSubmit);

    // Leaderboard filters, kind tabs, sort, and fleet API copy
    document.querySelectorAll("[data-lb-kind]").forEach((tab) => {
      tab.addEventListener("click", () => {
        document.querySelectorAll("[data-lb-kind]").forEach((t) => {
          t.classList.remove("active");
          t.setAttribute("aria-selected", "false");
        });
        tab.classList.add("active");
        tab.setAttribute("aria-selected", "true");
        state.lbKind = tab.dataset.lbKind || "";
        state.lbPage = 1;
        renderLeaderboard();
      });
    });
    ["lb-q", "lb-domain", "lb-repo", "lb-sort"].forEach((id) =>
      document.getElementById(id)?.addEventListener("input", () => {
        state.lbPage = 1;
        renderLeaderboard();
      })
    );
    document.getElementById("lb-copy-api-btn")?.addEventListener("click", () => {
      const cmd = document.getElementById("lb-fleet-cmd")?.textContent || 'curl -s "https://api.gigalean.org/api/v1/leaderboard?limit=25"';
      copyText(cmd, "Fleet API command copied");
    });

    // Global & Type Search sorry-free toggle (default ON, synced across views)
    function syncSorryFreeControls() {
      const on = Boolean(state.sorryFree);
      const pill = document.getElementById("global-sorry-free-toggle");
      if (pill) {
        pill.classList.toggle("active", on);
        pill.setAttribute("aria-pressed", on ? "true" : "false");
        pill.textContent = on ? "✓ Sorry-free only" : "Including sorry";
      }
      const tsCb = document.getElementById("typesearch-sorry-free");
      if (tsCb) tsCb.checked = on;
    }

    function setSorryFree(enabled) {
      state.sorryFree = Boolean(enabled);
      localStorage.setItem("gigalean_sorry_free", state.sorryFree ? "1" : "0");
      syncSorryFreeControls();
      if (state.activeView === "explore" && state.searchQuery.trim()) renderExplore();
      if (state.activeView === "typesearch" && (document.getElementById("typesearch-q")?.value || "").trim()) {
        runTypeSearch();
      }
    }

    syncSorryFreeControls();
    document.getElementById("global-sorry-free-toggle")?.addEventListener("click", () => {
      setSorryFree(!state.sorryFree);
      showToast(state.sorryFree ? "Sorry-free filter ON" : "Sorry-free filter OFF (showing all proofs)");
    });
    document.getElementById("typesearch-sorry-free")?.addEventListener("change", (e) => {
      setSorryFree(Boolean(e.currentTarget.checked));
    });
    document.addEventListener("click", (e) => {
      const btn = e.target?.closest?.("[data-disable-sorry-free]");
      if (btn) {
        setSorryFree(false);
        showToast("Sorry-free filter OFF — showing all proofs");
      }
    });

    // Global & Type Search T0-only toggle (synced across Explore + Type Search)
    function syncT0OnlyControls() {
      const on = Boolean(state.t0Only);
      const pill = document.getElementById("global-t0-only-toggle");
      if (pill) {
        pill.classList.toggle("active", on);
        pill.setAttribute("aria-pressed", on ? "true" : "false");
        pill.textContent = on ? "✓ T0 verified only" : "T0 verified only";
      }
      const tsCb = document.getElementById("typesearch-t0-only");
      if (tsCb) tsCb.checked = on;
    }

    function setT0Only(enabled) {
      state.t0Only = Boolean(enabled);
      localStorage.setItem("gigalean_t0_only", state.t0Only ? "1" : "0");
      syncT0OnlyControls();
      if (state.activeView === "explore" && state.searchQuery.trim()) renderExplore();
      if (state.activeView === "typesearch" && (document.getElementById("typesearch-q")?.value || "").trim()) {
        runTypeSearch();
      }
    }

    syncT0OnlyControls();
    document.getElementById("global-t0-only-toggle")?.addEventListener("click", () => {
      setT0Only(!state.t0Only);
      showToast(state.t0Only ? "T0 kernel-verified filter ON" : "T0 filter OFF (showing all indexed proofs)");
    });
    document.getElementById("typesearch-t0-only")?.addEventListener("change", (e) => {
      setT0Only(Boolean(e.currentTarget.checked));
    });
    document.addEventListener("click", (e) => {
      const btn = e.target?.closest?.("[data-disable-t0-only]");
      if (btn) {
        setT0Only(false);
        showToast("T0 filter OFF — showing all indexed proofs");
      }
    });

    // Paper, Shard, Repo, Type Search live filters
    document.getElementById("typesearch-form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      runTypeSearch();
    });
    [
      "typesearch-repo",
      "typesearch-kind",
      "typesearch-include-upstream",
      "typesearch-prefer-cslib",
      "typesearch-include-compiled",
      "typesearch-deduplicate",
    ].forEach((id) =>
      document.getElementById(id)?.addEventListener("change", () => {
        if ((document.getElementById("typesearch-q")?.value || "").trim()) runTypeSearch();
      })
    );
    document.querySelectorAll("[data-ts-example]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const qEl = document.getElementById("typesearch-q");
        if (qEl) qEl.value = btn.dataset.tsExample;
        runTypeSearch();
      });
    });
    ["paper-q", "paper-domain", "paper-source"].forEach((id) =>
      document.getElementById(id)?.addEventListener("input", () => {
        state.paperPage = 1;
        renderPapers();
      })
    );
    ["mod-repo", "mod-q"].forEach((id) =>
      document.getElementById(id)?.addEventListener("input", () => {
        state.modPage = 1;
        loadSelectedRepoShard();
      })
    );
    ["repo-q", "repo-tier", "repo-asst", "repo-integrity"].forEach((id) =>
      document.getElementById(id)?.addEventListener("input", renderRepos)
    );
    document.getElementById("repo-palomar-btn")?.addEventListener("click", (e) => {
      state.repoPalomarOnly = !state.repoPalomarOnly;
      e.currentTarget.classList.toggle("active", state.repoPalomarOnly);
      e.currentTarget.setAttribute("aria-pressed", state.repoPalomarOnly ? "true" : "false");
      renderRepos();
    });
    document.getElementById("repo-diffo-btn")?.addEventListener("click", (e) => {
      state.repoDiffoOnly = !state.repoDiffoOnly;
      e.currentTarget.classList.toggle("active", state.repoDiffoOnly);
      e.currentTarget.setAttribute("aria-pressed", state.repoDiffoOnly ? "true" : "false");
      renderRepos();
    });
    document.getElementById("repo-sorry-free-btn")?.addEventListener("click", (e) => {
      state.repoSorryFreeOnly = !state.repoSorryFreeOnly;
      e.currentTarget.classList.toggle("active", state.repoSorryFreeOnly);
      e.currentTarget.setAttribute("aria-pressed", state.repoSorryFreeOnly ? "true" : "false");
      renderRepos();
    });

    // Resources live filter
    document.getElementById("resources-q")?.addEventListener("input", (e) => {
      const q = (e.target.value || "").trim().toLowerCase();
      document.querySelectorAll("#resources-container [data-res-group]").forEach((group) => {
        let visible = 0;
        group.querySelectorAll(".res-card").forEach((card) => {
          const match = !q || card.textContent.toLowerCase().includes(q);
          card.style.display = match ? "" : "none";
          if (match) visible++;
        });
        group.style.display = visible > 0 ? "" : "none";
      });
    });

    document.querySelectorAll("[data-guide-target]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = document.getElementById(btn.dataset.guideTarget);
        if (target instanceof HTMLDetailsElement) target.open = true;
        (target.querySelector("summary") || target).focus({ preventScroll: true });
        target.scrollIntoView({ block: "start" });
      });
    });
    document.querySelectorAll("[data-copy-target]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = document.getElementById(btn.dataset.copyTarget);
        if (target) copyText(target.textContent, btn.dataset.copyLabel || "Snippet copied");
      });
    });

    // API endpoint tester
    const apiInput = document.getElementById("api-base-input");
    if (apiInput) apiInput.value = state.apiBase || defaultApiBase() || "http://127.0.0.1:8420";
    document.getElementById("api-test-btn")?.addEventListener("click", async () => {
      const val = (apiInput.value || "").trim().replace(/\/+$/, "");
      const status = document.getElementById("api-test-status");
      status.textContent = `Testing ${val}/api/v1/health...`;
      const ok = await probeApi(val);
      if (ok) {
        state.apiBase = val;
        localStorage.setItem("gigalean_api_base", val);
        status.innerHTML = `<span style="color:var(--taste-good);font-weight:600;">✓ Connected to live GigaLean MCP + FTS5 API at ${esc(val)}</span>`;
        showToast("Connected to live GigaLean API");
      } else {
        status.innerHTML = `<span style="color:var(--taste-accent);">Could not reach ${esc(val)}/api/v1/health. Staying in zero-backend static mode.</span>`;
      }
    });
    document.getElementById("api-reset-btn")?.addEventListener("click", () => {
      state.apiBase = "";
      state.apiOnline = false;
      localStorage.removeItem("gigalean_api_base");
      updateApiBadge(null);
      document.getElementById("api-test-status").textContent = "Switched back to zero-backend static CDN mode.";
    });

    // Submit Proof modal
    const submitBackdrop = document.getElementById("submit-backdrop");
    document.querySelectorAll("[data-open-submit]").forEach((btn) =>
      btn.addEventListener("click", () => {
        submitBackdrop.classList.add("open");
        document.getElementById("submit-result").classList.remove("visible");
      })
    );
    document.getElementById("close-submit-modal")?.addEventListener("click", () => submitBackdrop.classList.remove("open"));
    submitBackdrop.addEventListener("click", (e) => {
      if (e.target === submitBackdrop) submitBackdrop.classList.remove("open");
    });

    document.querySelectorAll("[data-submit-kind]").forEach((tab) => {
      tab.addEventListener("click", () => {
        document.querySelectorAll("[data-submit-kind]").forEach((t) => {
          t.classList.remove("active");
          t.setAttribute("aria-selected", "false");
        });
        tab.classList.add("active");
        tab.setAttribute("aria-selected", "true");
        state.submitKind = tab.dataset.submitKind;
        document.getElementById("submit-snippet-fields").style.display = state.submitKind === "proof_snippet" ? "block" : "none";
        document.getElementById("submit-repo-fields").style.display = state.submitKind === "repository" ? "block" : "none";
      });
    });

    document.getElementById("sub-code")?.addEventListener("input", updateLiveLeanAudit);
    document.getElementById("download-yaml-btn")?.addEventListener("click", downloadYamlFile);
    document.getElementById("submit-github-btn")?.addEventListener("click", () => openTrackerSubmission(GITHUB_REPO));
    document.getElementById("submit-forgejo-btn")?.addEventListener("click", () => openTrackerSubmission(FORGEJO_REPO));
    document.getElementById("submit-proof-form")?.addEventListener("submit", handleApiSubmission);

    // Drawer close
    const drawerBackdrop = document.getElementById("drawer-backdrop");
    document.getElementById("close-drawer")?.addEventListener("click", () => drawerBackdrop.classList.remove("open"));
    drawerBackdrop.addEventListener("click", (e) => {
      if (e.target === drawerBackdrop) drawerBackdrop.classList.remove("open");
    });

    // Global ESC key
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        submitBackdrop.classList.remove("open");
        drawerBackdrop.classList.remove("open");
        document.getElementById("profile-backdrop")?.classList.remove("open");
        document.getElementById("claim-proof-backdrop")?.classList.remove("open");
      }
    });

    // Delegated dynamic actions (Slice Decls, Read in English, Open Translator, Browse Shard, Save, Copy SHA, Domain Jump)
    document.addEventListener("click", (e) => {
      const readEngBtn = e.target.closest("[data-read-english]");
      if (readEngBtn) {
        toggleInlineEnglish(readEngBtn.closest(".feed-card"), readEngBtn.dataset.readEnglish || "");
        return;
      }
      const openTransBtn = e.target.closest("[data-open-translator]");
      if (openTransBtn) {
        document.getElementById("drawer-backdrop")?.classList.remove("open");
        switchView("translator", { source: openTransBtn.dataset.openTranslator || "" });
        return;
      }
      const toggleVertBtn = e.target.closest("[data-toggle-vertical]");
      if (toggleVertBtn) {
        const vid = toggleVertBtn.dataset.toggleVertical;
        if (state.expandedVerticals.has(vid)) state.expandedVerticals.delete(vid);
        else state.expandedVerticals.add(vid);
        renderAppliedVerticals();
        return;
      }
      const sliceBtn = e.target.closest("[data-slice-repo]");
      if (sliceBtn) {
        openSliceDrawer(sliceBtn.dataset.sliceRepo, sliceBtn.dataset.slicePath);
        return;
      }
      const shardBtn = e.target.closest("[data-open-shard]");
      if (shardBtn) {
        const repoName = shardBtn.dataset.openShard;
        const sq = shardBtn.dataset.shardQ || "";
        document.getElementById("mod-q").value = sq;
        switchView("modules", { repo: repoName });
        return;
      }
      const saveCardBtn = e.target.closest("[data-save-card]");
      if (saveCardBtn) {
        const item = CURATED_HIGHLIGHTS.find((x) => x.id === saveCardBtn.dataset.saveCard);
        if (item) {
          toggleSave({
            id: item.id,
            title: item.title,
            repo: item.repo,
            domain: item.domain,
            url: `https://github.com/${item.repo}`,
          });
        }
        return;
      }
      const saveCustomBtn = e.target.closest("[data-save-custom]");
      if (saveCustomBtn) {
        try {
          toggleSave(JSON.parse(saveCustomBtn.dataset.saveCustom));
        } catch {
          // ignore
        }
        return;
      }
      const rmSavedBtn = e.target.closest("[data-remove-saved]");
      if (rmSavedBtn) {
        state.saved = state.saved.filter((x) => x.id !== rmSavedBtn.dataset.removeSaved);
        persistSaved();
        renderSaved();
        showToast("Removed from Saved Library");
        return;
      }
      const lbSpecBtn = e.target.closest("[data-lb-copy-spec]");
      if (lbSpecBtn) {
        const entry = state.leaderboardById.get(lbSpecBtn.dataset.lbCopySpec);
        if (entry) {
          const spec = {
            task: `Prove ${entry.kind} ${entry.name} without sorry or custom axioms`,
            repo: entry.repo,
            head_sha: entry.head_sha,
            path: entry.path,
            line: entry.line,
            declaration: entry.name,
            kind: entry.kind,
            type_sig: entry.type_sig,
            downstream_corollaries: entry.downstream_corollaries,
            downstream_files: entry.downstream_files,
            downstream_refs: entry.downstream_refs,
            vbm_ref: entry.vbm_ref,
            source_url: entry.url,
            submit_endpoint: "POST https://api.gigalean.org/api/v1/submissions",
          };
          copyText(JSON.stringify(spec, null, 2), "Proving-fleet JSON spec copied");
        }
        return;
      }
      const lbClaimBtn = e.target.closest("[data-lb-claim]");
      if (lbClaimBtn) {
        const entry = state.leaderboardById.get(lbClaimBtn.dataset.lbClaim);
        if (entry) openClaimModalForTarget(entry);
        return;
      }
      const vbmBtn = e.target.closest("[data-copy-vbm]");
      if (vbmBtn) {
        copyText(vbmBtn.dataset.copyVbm, "Pinned SHA reference copied");
        return;
      }
      const openProfBtn = e.target.closest("[data-open-profile]");
      if (openProfBtn) {
        e.preventDefault();
        openProfile(openProfBtn.dataset.openProfile);
        return;
      }
      const followBtn = e.target.closest("[data-follow-handle]");
      if (followBtn) {
        e.preventDefault();
        toggleFollow(followBtn.dataset.followHandle);
        return;
      }
      if (e.target.closest("[data-open-profile-modal]")) {
        if (state.myHandle) openProfile(state.myHandle);
        else openProfileModal();
        return;
      }
      if (e.target.closest("[data-backup-emails]")) {
        openBackupEmails();
        return;
      }
      const editProfBtn = e.target.closest("[data-edit-profile]");
      if (editProfBtn) {
        e.preventDefault();
        openProfileModal(editProfBtn.dataset.editProfile);
        return;
      }
      const claimProofBtn = e.target.closest("[data-open-claim-proof]");
      if (claimProofBtn) {
        e.preventDefault();
        openClaimProofModal(claimProofBtn.dataset.openClaimProof);
        return;
      }
      const profTabBtn = e.target.closest("[data-profile-tab]");
      if (profTabBtn) {
        state.activeProfileTab = profTabBtn.dataset.profileTab || "repos";
        const cur = state.profilesByHandle.get(state.activeProfileHandle);
        if (cur) renderProfileDetail(cur);
        return;
      }
      const domJump = e.target.closest("[data-domain-jump]");
      if (domJump) {
        e.preventDefault();
        document.getElementById("paper-domain").value = domJump.dataset.domainJump;
        switchView("papers");
      }
    });

    window.addEventListener("popstate", () => {
      const m = /^\/@([^/]+)/.exec(decodeURIComponent(window.location.pathname || ""));
      if (m) {
        openProfile(m[1], { skipHash: true });
      }
    });
  }

  /* =====================================================================
     RESEARCHER PROFILES, CONNECTED SERVICES, PROOF ATTRIBUTION & FOLLOWS
     ===================================================================== */
  const SERVICE_META = {
    github: { label: "GitHub", prefix: "" },
    orcid: { label: "ORCID", prefix: "" },
    alphaxiv: { label: "alphaXiv", prefix: "" },
    openalex: { label: "OpenAlex", prefix: "" },
    semanticscholar: { label: "Semantic Scholar", prefix: "" },
    scholar: { label: "Google Scholar", prefix: "" },
    x: { label: "X", prefix: "" },
    linkedin: { label: "LinkedIn", prefix: "" },
    website: { label: "Website", prefix: "" },
  };

  const PROFILE_API = defaultApiBase() || (location.protocol.startsWith("http") ? location.origin : "");
  const SESSION_KEY = "gigalean_session_token";
  const HANDLE_KEY = "gigalean_my_handle";
  const byId = (id) => document.getElementById(id);

  // A custom search server must never receive profile credentials.
  async function profileRequest(path, payload, token = "") {
    const headers = { Accept: "application/json" };
    if (token) headers.Authorization = `Bearer ${token}`;
    if (payload) headers["Content-Type"] = "application/json";
    const resp = await fetch(`${PROFILE_API}/api/v1/${path}`, {
      method: payload ? "POST" : "GET",
      body: payload ? JSON.stringify(payload) : undefined,
      headers, cache: "no-store", redirect: "error", signal: AbortSignal.timeout(20000),
    });
    const data = await resp.json();
    return { resp, data };
  }

  let approvalTimer;
  function resetAccessDialog() {
    clearInterval(approvalTimer);
    byId("check-approval").disabled = false;
    byId("sign-in-form").reset();
    byId("issued-key").value = "";
    byId("access-status").textContent = "";
    byId("recovery-reference").value = "";
    if (byId("access-dialog").open) byId("access-dialog").close();
  }

  function setSession(next) {
    closeBackupEmails();
    state.session = next;
    const handle = state.myHandle;
    if (handle) {
      localStorage.setItem(HANDLE_KEY, handle);
      state.profilesByHandle.set(handle, next.profile);
    }
    if (!next.token) {
      localStorage.removeItem(SESSION_KEY);
      localStorage.removeItem(HANDLE_KEY);
    }
    localStorage.removeItem("gigalean_following");
    state.followingSet = new Set((next.profile?.following || []).map((p) => p.handle));
    const pending = next.status === "checking";
    const label = handle ? `@${handle}` : next.token ? "Profile access" : "Create Profile";
    byId("rail-profile-label").textContent = label;
    byId("rail-profile-btn").setAttribute("aria-label", label);
    byId("rail-profile-btn").disabled = pending;
    const myBtn = byId("researchers-my-profile-btn");
    myBtn.hidden = !handle;
    myBtn.textContent = label;
    byId("view-researchers").querySelector("[data-backup-emails]").hidden = !handle;
    byId("view-researchers").querySelector("[data-open-profile-modal]").hidden = !!next.token;
    byId("profile-login-hint").hidden = !!next.token;
    document.querySelectorAll("[data-access]").forEach((btn) => {
      const action = pending ? "Checking session…" : handle ? "Sign out" : "Sign in";
      btn.disabled = pending;
      btn.title = action;
      btn.setAttribute("aria-label", action);
      (btn.querySelector(".nav-label") || btn).textContent = action;
    });
    document.querySelectorAll("[data-login-key]").forEach((btn) => {
      btn.hidden = !handle || !next.can_create_login_key;
      btn.textContent = next.has_login_key ? "Sign-in key" : "Create sign-in key";
    });
    resetAccessDialog();
    byId("profile-backdrop").classList.remove("open");
    byId("claim-proof-backdrop").classList.remove("open");
    byId("profile-builder-form").reset();
    byId("claim-proof-form").reset();
    delete byId("claim-proof-form").dataset.targetHandle;
    byId("researchers-list").replaceChildren();
    byId("researchers-status").textContent = "";
    byId("following-feed-list").replaceChildren();
    byId("profile-detail-root").replaceChildren();
    if (state.activeView === "researchers") renderResearchers();
    if (state.activeView === "profile" && state.activeProfileHandle) openProfile(state.activeProfileHandle, { skipHash: true });
  }

  async function restoreSession({ checkApproval = false } = {}) {
    if (checkApproval && state.session.status !== "legacy") return;
    const token = localStorage.getItem(SESSION_KEY);
    const dialog = byId("access-dialog");
    const check = byId("check-approval");
    const waiting = () => dialog.open && !dialog.hasAttribute("aria-busy") && byId("sign-in-form").hidden;
    if (checkApproval && (!waiting() || check.disabled || state.session.token !== token)) return;
    if (!token) {
      setSession({ status: "guest" });
      return;
    }
    // Leave the reference visible while checking an open recovery dialog.
    const checking = checkApproval ? state.session : { status: "checking", token };
    if (checkApproval) check.disabled = true;
    else setSession(checking);
    const current = () => state.session === checking && token === localStorage.getItem(SESSION_KEY) &&
      (!checkApproval || waiting());
    try {
      const { resp, data } = await profileRequest("auth/me", null, token);
      if (!current()) return;
      if (resp.ok && data.authenticated === true && data.can_create_login_key === true && data.profile?.handle) {
        setSession({ status: "owner", token, profile: data.profile,
          has_login_key: data.has_login_key, can_create_login_key: data.can_create_login_key });
        if (data.profile.session_provider === "recovered" && data.has_login_key === false) openAccess(true);
      } else if (resp.status === 401 && data.recovery_required) {
        if (checkApproval) {
          byId("access-status").textContent = "Approval is still pending. Keep this browser signed in.";
          return;
        }
        setSession({ status: "legacy", token, handle: data.recovery_handle, reference: data.recovery_reference });
        openAccess();
      } else if (resp.status === 401) {
        setSession({ status: "guest" });
        showToast("Your session expired. Sign in to manage your profile.");
      } else {
        throw new Error();
      }
    } catch {
      if (!current()) return;
      if (checkApproval) {
        byId("access-status").textContent = "Couldn’t check approval. Try again when you’re online.";
        return;
      }
      setSession({ status: "offline", token });
      showToast("Couldn’t check your session. Retry under Sign in.");
    } finally {
      if (checkApproval && state.session === checking) check.disabled = false;
    }
  }

  function openAccess(manageKey = false) {
    const session = state.session;
    if (session.status === "checking" || byId("access-dialog").open) return;
    const owner = !!state.myHandle;
    const hasKey = session.has_login_key;
    const legacy = session.status === "legacy";
    let title = "Sign in";
    let hint = "Use the key you saved when you claimed your profile.";
    if (owner) {
      title = `${manageKey ? "Sign-in key" : "Sign out"} · @${state.myHandle}`;
      hint = hasKey ? "Make sure you have your sign-in key before signing out on this browser."
        : "Create and save a sign-in key before signing out. Without it, returning requires ownership verification.";
      if (manageKey && hasKey) hint = "Replacing your key disables the old key and signs out other sessions.";
      if (manageKey && !hasKey) {
        title = "Create your sign-in key";
        hint = `You’re signed in as @${state.myHandle}. Create a key to sign in on other devices. Save it in your password manager. You’ll see it only once.`;
      }
    } else if (legacy) {
      title = `Recover @${session.handle}`;
      hint = "Your earlier claim needs ownership verification. Signing out cancels this browser’s recovery reference.";
      approvalTimer = setInterval(() => {
        if (!document.hidden) restoreSession({ checkApproval: true });
      }, 20000);
    } else if (session.status === "offline") {
      hint = "Couldn’t check your saved session. Retry or sign in with your key.";
    }
    byId("access-title").textContent = title;
    byId("legacy-recovery").hidden = !legacy;
    byId("no-key-hint").hidden = legacy;
    byId("recovery-reference").value = session.reference || "";
    byId("access-hint").textContent = hint;
    byId("access-status").textContent = "";
    byId("sign-in-form").hidden = owner || legacy;
    byId("retry-session").hidden = session.status !== "offline";
    byId("login-handle").value = session.handle || localStorage.getItem(HANDLE_KEY) || "";
    byId("saved-key").hidden = true;
    byId("make-key").hidden = !session.can_create_login_key || (!manageKey && hasKey);
    byId("make-key").textContent = hasKey ? "Replace sign-in key" : "Create sign-in key";
    byId("sign-out").hidden = !session.token || manageKey;
    byId("sign-out").textContent = owner && !hasKey ? "Sign out without a key" : "Sign out";
    byId("profile-backdrop").classList.remove("open");
    byId("access-dialog").showModal();
    if (!owner && !legacy) {
      const handle = byId("login-handle");
      (handle.value ? byId("login-key") : handle).focus();
    }
  }

  function bindProfileAccess() {
    const dialog = byId("access-dialog");
    const status = byId("access-status");
    const key = byId("issued-key");
    dialog.addEventListener("cancel", (e) => {
      e.preventDefault();
      if (!dialog.hasAttribute("aria-busy")) resetAccessDialog();
    });
    byId("close-access").addEventListener("click", resetAccessDialog);
    byId("saved-key-done").addEventListener("click", resetAccessDialog);
    byId("retry-session").addEventListener("click", restoreSession);
    const checkApproval = () => restoreSession({ checkApproval: true });
    byId("check-approval").addEventListener("click", checkApproval);
    window.addEventListener("focus", checkApproval);
    byId("use-saved-key").addEventListener("click", () => {
      clearInterval(approvalTimer);
      byId("legacy-recovery").hidden = true;
      byId("access-title").textContent = "Sign in";
      byId("access-hint").textContent = "Enter your existing sign-in key. Close this dialog to return to recovery.";
      status.textContent = "";
      byId("sign-in-form").hidden = false;
      byId("login-key").focus();
    });
    document.querySelectorAll("[data-access]").forEach((btn) => btn.addEventListener("click", () => openAccess()));
    document.querySelectorAll("[data-login-key]").forEach((btn) => btn.addEventListener("click", () => openAccess(true)));
    byId("view-public-profile").addEventListener("click", () => {
      resetAccessDialog();
      openProfile(state.session.handle);
    });
    async function copyField(input, message) {
      try {
        await navigator.clipboard.writeText(input.value);
        status.textContent = message;
      } catch {
        input.select();
        status.textContent = "Copy the selected text manually.";
      }
    }
    byId("copy-key").addEventListener("click", () => copyField(key, "Copied. Save it in your password manager."));
    byId("copy-reference").addEventListener("click", () => copyField(byId("recovery-reference"), "Recovery reference copied."));

    async function handleAccess(action) {
      if (dialog.hasAttribute("aria-busy")) return;
      const session = state.session;
      const login = action === "login";
      const logout = action === "logout";
      const body = login ? {
        handle: byId("login-handle").value.trim().replace(/^@/, "").toLowerCase(),
        login_key: byId("login-key").value.trim(),
      } : {};
      byId("login-key").value = "";
      dialog.setAttribute("aria-busy", "true");
      dialog.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      status.textContent = "Please wait…";
      let revoked = false;
      try {
        const { resp, data } = await profileRequest(`auth/${action}`, body, login ? "" : session.token);
        if (session !== state.session || (!logout && !dialog.open)) return;
        if (logout) {
          revoked = resp.ok && data.ok;
        } else if (!resp.ok || !data.ok) {
          if (!login && resp.status === 401) return restoreSession();
          status.textContent = login ? "Couldn’t sign in. Check your handle and key." : "Couldn’t create a key. Please retry.";
        } else if (login && data.session_token) {
          localStorage.setItem(SESSION_KEY, data.session_token);
          await restoreSession();
          if (state.session.token === data.session_token && state.myHandle) openProfile(state.myHandle);
        } else if (!login && data.login_key && data.handle === state.myHandle) {
          session.has_login_key = true;
          byId("access-title").textContent = "Save your sign-in key";
          byId("access-hint").textContent = `Store this key with @${state.myHandle} in a password manager. You won’t see it again.`;
          byId("make-key").hidden = byId("sign-out").hidden = true;
          document.querySelectorAll("[data-login-key]").forEach((btn) => { btn.textContent = "Sign-in key"; });
          byId("saved-key").hidden = false;
          key.value = data.login_key;
          key.select();
          status.textContent = "";
        } else {
          status.textContent = "Couldn’t confirm this change. Please retry.";
        }
      } catch {
        if (session === state.session) status.textContent = "Couldn’t reach GigaLean. Check your connection and retry.";
      } finally {
        dialog.removeAttribute("aria-busy");
        dialog.querySelectorAll("button").forEach((b) => { b.disabled = false; });
        if (logout && session === state.session) {
          setSession({ status: "guest" });
          showToast(revoked ? "Signed out." : "Signed out locally. Server revocation could not be confirmed.");
        }
      }
    }
    byId("sign-in-form").addEventListener("submit", (e) => {
      e.preventDefault();
      handleAccess("login");
    });
    byId("make-key").addEventListener("click", () => handleAccess("key"));
    byId("sign-out").addEventListener("click", () => handleAccess("logout"));
    window.addEventListener("storage", (e) => {
      if (e.key === SESSION_KEY || e.key === null) restoreSession();
    });
    window.addEventListener("pagehide", resetAccessDialog);
    window.addEventListener("pageshow", (e) => { if (e.persisted) restoreSession(); });
  }

  // Keep private contact information out of the public profile cache and browser storage.
  let backupRequest = 0;
  function closeBackupEmails() {
    ++backupRequest;
    const dialog = byId("backup-dialog");
    if (dialog.open) dialog.close();
    byId("backup-owner").textContent = "";
    byId("backup-list").replaceChildren();
    byId("backup-add").reset();
    byId("backup-status").textContent = "";
    byId("backup-retry").hidden = true;
    byId("backup-controls").disabled = true;
  }

  function openBackupEmails() {
    if (!state.myHandle || byId("backup-dialog").open) return;
    byId("backup-owner").textContent = `@${state.myHandle}`;
    byId("backup-dialog").showModal();
    updateBackupEmails();
  }

  function renderBackupEmails({ emails, limit, email_delivery_enabled: autoEmail }, added) {
    const list = byId("backup-list");
    const previous = new Set(Array.from(list.children, row => row.dataset.emailId));
    const openIds = new Set(Array.from(list.querySelectorAll("li details[open]"), d => d.closest("li")?.dataset.emailId));
    byId("backup-add").hidden = emails.length >= limit;
    list.replaceChildren();
    for (const { id, email, verified } of emails) {
      const item = document.createElement("li");
      item.dataset.emailId = id;
      const message = `Please send a backup email verification code for @${state.myHandle}. Reference ${id}.`;
      const contact = byId("no-key-hint").querySelector("a").href.split("?")[0];
      const keepOpen = (added && !previous.has(id)) || openIds.has(id);
      const instructions = autoEmail
        ? `<div class="backup-row" style="margin:6px 0 8px;">
            <span class="modal-sub" style="margin:0;">We send a 24-hour verification code to this inbox.</span>
            <button class="btn sm" type="button" data-send-code>Send code</button>
          </div>`
        : `<p class="modal-sub"><a href="${esc(contact)}?subject=GigaLean%20backup%20email&amp;body=${encodeURIComponent(message)}">Request a code from support</a> using this address. Support will send the code to the saved inbox. It expires after 24 hours.</p>`;
      item.innerHTML = `
        <div class="backup-row">
          <strong>${esc(email)}</strong>
          <span class="tag ${verified ? "good" : "warn"}">${verified ? "Verified" : "Pending"}</span>
          <button class="btn sm" type="button" data-remove-email aria-label="Remove ${esc(email)}">Remove</button>
        </div>
        ${verified ? "" : `<details ${keepOpen ? "open" : ""}>
          <summary>Verify this email</summary>
          ${instructions}
          <p class="modal-sub">Reference <code>${esc(id)}</code></p>
          <form method="post" autocomplete="off">
            <label for="code-${esc(id)}">Verification code</label>
            <div class="backup-row">
              <input class="field-input" id="code-${esc(id)}" type="text" required maxlength="24" autocapitalize="none" spellcheck="false">
              <button class="btn sm primary" type="submit">Verify</button>
            </div>
          </form>
        </details>`}`;
      list.append(item);
    }
  }

  async function updateBackupEmails(action = "list", body = null) {
    const dialog = byId("backup-dialog");
    const controls = byId("backup-controls");
    const status = byId("backup-status");
    const session = state.session;
    if (!dialog.open || !state.myHandle || (action !== "list" && controls.disabled)) return;
    const request = ++backupRequest;
    const current = () => request === backupRequest && session === state.session && dialog.open;
    controls.disabled = true;
    byId("backup-retry").hidden = true;
    status.textContent = action === "list" ? "Loading emails…" : action === "send-code" ? "Sending verification code…" : "Saving…";
    try {
      const suffix = action === "verify" || action === "remove" || action === "send-code" ? `/${action}` : "";
      const { resp, data } = await profileRequest("auth/backup-emails" + suffix, body, session.token);
      if (!current()) return;
      if (resp.status === 401 || resp.status === 403) return restoreSession();
      if (!resp.ok || !data.ok || !Array.isArray(data.emails)) {
        status.textContent = data.error || "Couldn’t update backup emails. Please reload.";
        byId("backup-retry").hidden = action !== "list" && resp.status !== 404 && resp.status !== 409 && resp.status !== 429;
        controls.disabled = action === "list";
        return;
      }
      renderBackupEmails(data, action === "add");
      if (action === "add") byId("backup-add").reset();
      controls.disabled = false;
      const verified = data.emails.find(entry => entry.id === body?.id && entry.verified);
      const addMsg = data.code_sent
        ? `Verification code sent to ${data.sent_to || body?.email || "your inbox"}. Check your inbox (and spam) and paste it below.`
        : data.delivery_error
          ? `Email saved, but sending the code failed (${data.delivery_error}). Click "Send code" to retry.`
          : "Email saved. Verify it before using it for recovery.";
      status.textContent = {
        list: data.emails.length ? "" : "No backup emails yet.",
        add: addMsg,
        "send-code": `Verification code sent to ${data.sent_to || "your inbox"}. Check your inbox (and spam); it expires in 24 hours.`,
        verify: verified ? `Verified ${verified.email}.` : "Check the verification status above.",
        remove: "Backup email removed.",
      }[action];
      if (data.emails.length >= data.limit) status.textContent += " Remove an email to add another.";
      if (action === "list" && !data.emails.length) byId("backup-address").focus();
    } catch {
      if (!current()) return;
      status.textContent = "Couldn’t confirm your backup emails. Reload to check the saved list.";
      byId("backup-retry").hidden = false;
    }
  }

  function bindBackupEmails() {
    byId("close-backup").addEventListener("click", closeBackupEmails);
    byId("backup-dialog").addEventListener("cancel", (e) => {
      e.preventDefault();
      closeBackupEmails();
    });
    window.addEventListener("pagehide", closeBackupEmails);
    byId("backup-retry").addEventListener("click", () => updateBackupEmails());
    byId("backup-add").addEventListener("submit", (e) => {
      e.preventDefault();
      updateBackupEmails("add", { email: byId("backup-address").value.trim() });
    });
    byId("backup-list").addEventListener("submit", (e) => {
      e.preventDefault();
      const input = e.target.querySelector("input");
      const code = input.value.trim();
      input.value = "";
      updateBackupEmails("verify", { id: e.target.closest("li").dataset.emailId, code });
    });
    byId("backup-list").addEventListener("click", (e) => {
      const sendBtn = e.target.closest("[data-send-code]");
      if (sendBtn) {
        const item = sendBtn.closest("li");
        if (item) updateBackupEmails("send-code", { id: item.dataset.emailId });
        return;
      }
      const button = e.target.closest("[data-remove-email]");
      if (!button) return;
      const item = button.closest("li");
      if (window.confirm(`Remove ${item.querySelector("strong").textContent} from your backup emails?`)) {
        updateBackupEmails("remove", { id: item.dataset.emailId });
      }
    });
  }

  function profileUrl(value) {
    try {
      const url = new URL(value);
      if (url.protocol === "https:" || url.protocol === "http:") return url.href;
    } catch {}
    return "";
  }

  function avatarHtml(prof, large = false) {
    const cls = large ? "researcher-avatar-lg" : "researcher-avatar";
    const avatar = profileUrl(prof.avatar_url);
    if (avatar) {
      return `<img class="${cls}" src="${esc(avatar)}" alt="${esc(prof.display_name || prof.handle)}" loading="lazy" />`;
    }
    const initials = String(prof.display_name || prof.handle || "?")
      .split(/[\s._-]+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((s) => s[0].toUpperCase())
      .join("");
    return `<span class="${cls} researcher-avatar-fallback">${esc(initials || "G")}</span>`;
  }

  function verifiedBadgeHtml(prof) {
    if (prof.verified_level === "orcid_verified") return `<span class="tag good">ORCID Verified</span>`;
    if (prof.verified_level === "github_verified") return `<span class="tag good">GitHub Verified</span>`;
    if (prof.claimed) return `<span class="tag good">Claimed</span>`;
    if (prof.entity_type === "org") return `<span class="tag">Org / Lab</span>`;
    return "";
  }

  function renderServicePills(accounts) {
    if (!accounts || !accounts.length) return "";
    return `<div class="service-pills">${accounts
      .map((a) => {
        const meta = SERVICE_META[a.provider] || { label: a.provider };
        const tip = a.external_handle ? `${meta.label}: ${a.external_handle}` : meta.label;
        const url = profileUrl(a.external_url);
        if (!url) return `<span class="service-pill">${esc(meta.label)}</span>`;
        return `<a class="service-pill" href="${esc(url)}" target="_blank" rel="noopener" title="${esc(tip)}">${esc(meta.label)}${a.verified ? " ✓" : ""} ↗</a>`;
      })
      .join("")}</div>`;
  }

  function profileStatsFromSeed(p) {
    if (p.stats) return p.stats;
    const attrs = p.attributions || [];
    const seenR = new Set();
    const seenP = new Set();
    let files = 0;
    let decls = 0;
    for (const a of attrs) {
      if (a.repo && !seenR.has(a.repo)) {
        seenR.add(a.repo);
        files += Number(a.file_count || 0);
        decls += Number(a.decl_count || 0);
      }
      if (a.paper_id) seenP.add(a.paper_id);
    }
    return {
      formal_files: files,
      decl_count: decls,
      repo_count: seenR.size,
      paper_count: seenP.size,
      followers_count: 0,
      following_count: 0,
    };
  }

  async function loadProfilesBootstrap() {
    // 1. Load static snapshot for instant zero-backend rendering + repo->researcher chips
    try {
      const snap = await fetchJson("api/profiles.json");
      if (snap && Array.isArray(snap.profiles)) {
        state.profilesList = snap.profiles.map((p) => ({ ...p, stats: profileStatsFromSeed(p) }));
        state.profilesByHandle = new Map(state.profilesList.map((p) => [p.handle, p]));
        state.repoResearchers = snap.repo_researchers || {};
        state.liveResearcherCount = Math.max(
          state.liveResearcherCount || 0,
          Number(snap.profile_count || state.profilesList.length || 0)
        );
        syncAllLiveStats();
      }
    } catch {
      // ok if static snapshot missing
    }

    // 2. Hydrate live from api.gigalean.org (picks up newly created profiles, follows & claims)
    const apiBase = PROFILE_API;
    if (apiBase) {
      try {
        const [idxResp, profResp] = await Promise.all([
          fetch(`${apiBase}/api/v1/profiles/repo-index`),
          fetch(`${apiBase}/api/v1/profiles?limit=1`).catch(() => null),
        ]);
        if (idxResp && idxResp.ok) {
          const d = await idxResp.json();
          if (d && d.repo_researchers) state.repoResearchers = { ...state.repoResearchers, ...d.repo_researchers };
        }
        if (profResp && profResp.ok) {
          const pd = await profResp.json();
          const liveTotal = Number(pd?.summary?.total_profiles || pd?.total || 0);
          if (liveTotal > 0) {
            state.liveResearcherCount = liveTotal;
            syncAllLiveStats();
          }
        }
      } catch {
        // stay with static snapshot
      }
    }

    // Re-render repos / researchers / active profile with live attribution chips
    const palomarCount = state.repos.filter((r) => isPalomarVerified(r)).length;
    const palBtn = document.getElementById("repo-palomar-btn");
    if (palBtn) {
      palBtn.textContent = palomarCount ? `✓ Palomar Verified (${fmt(palomarCount)})` : "✓ Palomar Verified";
      palBtn.style.display = palomarCount ? "" : "none";
    }
    const diffoCount = state.repos.filter((r) => isDiffoAudited(r)).length;
    const diffoBtn = document.getElementById("repo-diffo-btn");
    if (diffoBtn) {
      diffoBtn.textContent = diffoCount ? `✓ Diffo Audited (${fmt(diffoCount)})` : "✓ Diffo Audited";
      diffoBtn.style.display = diffoCount ? "" : "none";
    }

    renderRepos();
    if (state.activeView === "researchers") renderResearchers();
    if (state.activeView === "profile" && state.activeProfileHandle) {
      openProfile(state.activeProfileHandle, { skipHash: true });
    }
  }

  const MIN_CLAIMED_PROFILES_FOR_TAB = 12;

  function updateClaimedProfilesTab(claimedCount) {
    const tab = document.querySelector('[data-res-tab="claimed"]');
    if (!tab) return;
    const show = Number(claimedCount || 0) >= MIN_CLAIMED_PROFILES_FOR_TAB;
    tab.hidden = !show;
    if (!show && state.researchersTab === "claimed") {
      state.researchersTab = "researcher";
      document.querySelectorAll("[data-res-tab]").forEach((t) => {
        const active = t.dataset.resTab === "researcher";
        t.classList.toggle("active", active);
        t.setAttribute("aria-selected", active ? "true" : "false");
      });
    }
  }

  async function renderResearchers() {
    const session = state.session;
    const listEl = document.getElementById("researchers-list");
    const pagerEl = document.getElementById("researchers-pager");
    const feedEl = document.getElementById("following-feed-list");
    const filterBar = document.getElementById("researchers-filter-bar");
    const statusEl = document.getElementById("researchers-status");
    if (!listEl || !statusEl) return;

    if (state.researchersTab === "following") {
      listEl.style.display = "none";
      if (pagerEl) pagerEl.innerHTML = "";
      if (filterBar) filterBar.style.display = "none";
      if (feedEl) feedEl.style.display = "flex";
      await renderFollowingFeed();
      return;
    }

    listEl.style.display = "grid";
    if (filterBar) filterBar.style.display = "flex";
    if (feedEl) feedEl.style.display = "none";

    const q = (document.getElementById("researchers-q")?.value || "").trim();
    const etype =
      state.researchersTab === "researcher" || state.researchersTab === "org"
        ? state.researchersTab
        : "";
    const sort = document.getElementById("researchers-sort")?.value || "files";
    const claimedOnly = state.researchersTab === "claimed";
    const pageSize = 30;
    const currentPage = Math.max(1, state.researchersPage || 1);
    const offset = (currentPage - 1) * pageSize;

    let items = [];
    let total = 0;

    // Prefer live API so newly claimed/created profiles & follower counts show immediately
    const apiBase = PROFILE_API;
    let loadedFromApi = false;
    if (apiBase) {
      try {
        const params = new URLSearchParams({ sort, limit: String(pageSize), offset: String(offset) });
        if (q) params.set("q", q);
        if (etype) params.set("entity_type", etype);
        if (claimedOnly) params.set("claimed", "1");
        const resp = await fetch(`${apiBase}/api/v1/profiles?${params.toString()}`);
        if (resp.ok) {
          const data = await resp.json();
          if (session !== state.session) return;
          items = data.profiles || [];
          total = data.total ?? items.length;
          loadedFromApi = true;
          const liveTotal = Number(data.summary?.total_profiles || total || 0);
          if (liveTotal > 0) {
            state.liveResearcherCount = liveTotal;
            syncAllLiveStats();
          }
          if (data.summary && typeof data.summary.claimed_profiles === "number") {
            updateClaimedProfilesTab(data.summary.claimed_profiles);
          }
          items.forEach(cacheProfileSummary);
          const maxPage = Math.max(1, Math.ceil(total / pageSize));
          if (currentPage > maxPage) {
            state.researchersPage = maxPage;
            return renderResearchers();
          }
        }
      } catch {
        // fallback below
      }
    }

    if (session !== state.session) return;
    if (!loadedFromApi) {
      updateClaimedProfilesTab(state.profilesList.filter((p) => p.claimed).length);
      const ql = q.toLowerCase();
      items = state.profilesList.filter((p) => {
        if (claimedOnly && !p.claimed) return false;
        if (etype && p.entity_type !== etype) return false;
        if (!ql) return true;
        return (
          p.handle.toLowerCase().includes(ql) ||
          (p.display_name || "").toLowerCase().includes(ql) ||
          (p.affiliation || "").toLowerCase().includes(ql) ||
          (p.bio || "").toLowerCase().includes(ql) ||
          (p.attributions || []).some((a) => (a.repo || "").toLowerCase().includes(ql) || (a.paper_id || "").toLowerCase().includes(ql))
        );
      });
      items.sort((a, b) => {
        const sa = a.stats || profileStatsFromSeed(a);
        const sb = b.stats || profileStatsFromSeed(b);
        if (sort === "repos") return sb.repo_count - sa.repo_count || sb.formal_files - sa.formal_files;
        if (sort === "decls") return sb.decl_count - sa.decl_count || sb.formal_files - sa.formal_files;
        if (sort === "followers") return sb.followers_count - sa.followers_count || sb.formal_files - sa.formal_files;
        if (sort === "papers") return sb.paper_count - sa.paper_count || sb.formal_files - sa.formal_files;
        return sb.formal_files - sa.formal_files || sb.repo_count - sa.repo_count;
      });
      total = items.length;
      const maxPage = Math.max(1, Math.ceil(total / pageSize));
      const clampedPage = Math.max(1, Math.min(currentPage, maxPage));
      state.researchersPage = clampedPage;
      const startIdx = (clampedPage - 1) * pageSize;
      items = items.slice(startIdx, startIdx + pageSize);
    }

    const entityLabel =
      state.researchersTab === "org"
        ? "labs & orgs"
        : claimedOnly
        ? "claimed researcher profiles"
        : "researchers";
    const startNum = total ? (state.researchersPage - 1) * pageSize + 1 : 0;
    const endNum = total ? startNum + items.length - 1 : 0;
    statusEl.textContent = total
      ? `Showing ${fmt(startNum)}–${fmt(endNum)} of ${fmt(total)} ${entityLabel}${q ? ` matching "${q}"` : ""}`
      : `Showing 0 of 0 ${entityLabel}${q ? ` matching "${q}"` : ""}`;
    if (!items.length) {
      listEl.innerHTML = `<div class="panel-card" style="grid-column:1 / -1;">No researchers matched your filter.</div>`;
      if (pagerEl) pagerEl.innerHTML = "";
      return;
    }

    renderPager(pagerEl, total, pageSize, state.researchersPage, (nextPage) => {
      state.researchersPage = nextPage;
      renderResearchers();
      document.getElementById("view-researchers")?.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    listEl.innerHTML = items
      .map((p) => {
        const st = p.stats || profileStatsFromSeed(p);
        const isFollowing = state.followingSet.has(p.handle);
        const isMe = state.myHandle && state.myHandle === p.handle;
        return `
        <article class="researcher-card">
          <div>
            <div class="researcher-card-head">
              <div class="researcher-ident">
                ${avatarHtml(p, false)}
                <div style="min-width:0;">
                  <button class="researcher-name-btn" type="button" data-open-profile="${esc(p.handle)}">${esc(p.display_name || p.handle)}</button>
                  <div class="researcher-handle">@${esc(p.handle)}</div>
                  ${p.affiliation ? `<div class="researcher-affil">${esc(p.affiliation)}</div>` : ""}
                </div>
              </div>
              <div style="display:flex;gap:6px;align-items:center;flex-shrink:0;">
                ${verifiedBadgeHtml(p)}
                ${
                  isMe
                    ? `<button class="btn sm" type="button" data-edit-profile="${esc(p.handle)}">Edit</button>`
                    : `<button class="btn sm ${isFollowing ? "following-active" : "tinted"}" type="button" data-follow-handle="${esc(p.handle)}">${isFollowing ? "Following ✓" : "+ Follow"}</button>`
                }
              </div>
            </div>
            ${p.bio ? `<p class="domain-card-desc" style="margin:8px 0 6px;">${esc(p.bio.slice(0, 180))}${p.bio.length > 180 ? "…" : ""}</p>` : ""}
            ${renderServicePills((p.connected_accounts || []).slice(0, 4))}
          </div>
          <div>
            <div class="domain-meta-row" style="margin:8px 0;">
              <span><strong>${fmt(st.formal_files)}</strong> files</span>
              ${st.decl_count ? `<span>·</span><span><strong>${fmt(st.decl_count)}</strong> decls</span>` : ""}
              <span>·</span>
              <span><strong>${fmt(st.repo_count)}</strong> ${st.repo_count === 1 ? "repo" : "repos"}</span>
              ${st.followers_count ? `<span>·</span><span><strong>${fmt(st.followers_count)}</strong> followers</span>` : ""}
            </div>
            <div class="domain-card-actions">
              <button class="act-pill" type="button" data-open-profile="${esc(p.handle)}">Open /@${esc(p.handle)}</button>
              ${(p.top_repos || p.attributions || [])
                .slice(0, 2)
                .filter((r) => r.repo)
                .map((r) => `<button class="act-pill" type="button" data-open-shard="${esc(r.repo)}">${esc(r.repo.split("/")[1])}</button>`)
                .join("")}
            </div>
          </div>
        </article>`;
      })
      .join("");
  }

  function cacheProfileSummary(profile) {
    const attributions = state.profilesByHandle.get(profile.handle)?.attributions;
    state.profilesByHandle.set(profile.handle, attributions?.some(isStandalonePaper) ? { attributions, ...profile } : profile);
  }

  function isStandalonePaper(paper) {
    return !paper.repo && paper.paper_id && paper.title;
  }

  function paperSummaryHtml(paper) {
    const url = profileUrl(paper.url);
    const title = esc(paper.title);
    return `
      <h3 class="card-title">${url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${title}</a>` : title}</h3>
      ${paper.authors ? `<p class="card-desc">${esc(paper.authors)}</p>` : ""}
      <div class="card-meta">
        ${(paper.roles || []).map((role) => `<span class="tag good">${esc(role.replace(/_/g, " "))}</span>`).join("")}
        ${url ? `<a class="act-pill" href="${esc(url)}" target="_blank" rel="noopener">Read paper${url.endsWith(".pdf") ? " (PDF)" : ""} ↗</a>` : ""}
      </div>`;
  }

  async function renderFollowingFeed() {
    const feedEl = document.getElementById("following-feed-list");
    const statusEl = document.getElementById("researchers-status");
    if (!feedEl) return;

    if (!state.myHandle) {
      statusEl.textContent = "Sign in to see updates from researchers you follow.";
      feedEl.innerHTML = "";
      return;
    }

    const session = state.session;
    statusEl.textContent = `Loading Following Feed for @${state.myHandle}...`;
    let items = [];
    const apiBase = PROFILE_API;
    if (apiBase) {
      try {
        const resp = await fetch(`${apiBase}/api/v1/profiles/${encodeURIComponent(state.myHandle)}/following-feed?limit=40`);
        if (resp.ok) {
          const data = await resp.json();
          items = data.items || [];
        }
      } catch {
        // fallback below
      }
    }

    if (session !== state.session || state.researchersTab !== "following") return;
    if (!items.length && state.followingSet.size > 0) {
      // Static fallback from followed profiles' attributions
      const papers = new Map();
      for (const h of state.followingSet) {
        const prof = state.profilesByHandle.get(h);
        if (!prof) continue;
        for (const a of prof.attributions || prof.top_repos || []) {
          const researcher = { handle: prof.handle, display_name: prof.display_name, avatar_url: prof.avatar_url, role: a.role || "repo_owner" };
          if (!a.repo) {
            if (!isStandalonePaper(a)) continue;
            if (!papers.has(a.paper_id)) papers.set(a.paper_id, { ...a, researchers: [] });
            papers.get(a.paper_id).researchers.push(researcher);
            continue;
          }
          const rm = state.reposByName.get(a.repo) || {};
          items.push({
            repo: a.repo,
            paper_id: a.paper_id || "",
            file_count: a.file_count || rm.formal_files || 0,
            primary_domain: rm.primary_domain || "",
            description: rm.notes || rm.description || "",
            pushed_at: rm.pushed_at || "",
            html_url: rm.html_url || `https://github.com/${a.repo}`,
            head_sha: rm.head_sha || "",
            researchers: [researcher],
          });
        }
      }
      items.push(...papers.values());
    }

    if (!items.length) {
      statusEl.textContent = `@${state.myHandle} is following ${state.followingSet.size} researchers.`;
      feedEl.innerHTML = `
        <div class="panel-card" style="text-align:center;padding:24px;">
          <p style="margin:0 0 10px;color:var(--taste-ink-soft);">You're not following any researchers yet. Click <strong>+ Follow</strong> on any researcher profile (like <code>@markus-j-buehler</code>, <code>@teorth</code>, or <code>@kbuzzard</code>) to build your personalized Lean 4 proof feed.</p>
          <button class="btn sm" type="button" data-open-profile="markus-j-buehler">View @markus-j-buehler</button>
          <button class="btn sm" type="button" data-open-profile="teorth" style="margin-left:6px;">View @teorth</button>
          <button class="btn sm" type="button" data-open-profile="kbuzzard" style="margin-left:6px;">View @kbuzzard</button>
        </div>`;
      return;
    }

    const content = items.some(isStandalonePaper) ? (items.length === 1 ? "paper" : "items") : "proofs & repositories";
    const followed = state.followingSet.size;
    statusEl.textContent = `Following Feed for @${state.myHandle} · ${items.length} ${content} from ${followed} followed ${followed === 1 ? "researcher" : "researchers"}`;
    feedEl.innerHTML = items
      .map(
        (it) => `
      <article class="feed-card">
        <div class="author-chips-row" style="margin-top:0;margin-bottom:8px;">
          ${(it.researchers || [])
            .map(
              (r) => `
            <button class="author-chip" type="button" data-open-profile="${esc(r.handle)}">
              ${profileUrl(r.avatar_url) ? `<img src="${esc(profileUrl(r.avatar_url))}" alt="" />` : ""}
              <span>${esc(r.display_name || r.handle)}</span>
              <span style="color:var(--taste-ink-soft);">@${esc(r.handle)}</span>
            </button>`
            )
            .join("")}
        </div>
        ${isStandalonePaper(it) ? paperSummaryHtml(it) : `
        <h3 class="card-title"><a href="${esc(profileUrl(it.html_url))}" target="_blank" rel="noopener">${esc(it.repo || it.paper_id)}</a></h3>
        <div class="card-meta">
          ${it.primary_domain ? `<span class="tag crimson">${esc(it.primary_domain)}</span>` : ""}
          ${it.paper_id ? `<span class="tag good mono">${esc(it.paper_id)}</span>` : ""}
          <span><strong>${fmt(it.file_count)}</strong> Lean files</span>
          ${it.pushed_at ? `<span>· updated ${esc(it.pushed_at.slice(0, 10))}</span>` : ""}
        </div>
        ${it.description ? `<p class="card-desc">${esc(it.description)}</p>` : ""}
        <div class="card-footer">
          <div class="footer-left">
            ${it.repo ? `<button class="act-pill" type="button" data-open-shard="${esc(it.repo)}">Browse Shards</button>` : ""}
            ${arxivLinks(it.paper_id)}
          </div>
          <div class="footer-right">
            <a class="act-pill" href="${esc(profileUrl(it.html_url))}" target="_blank" rel="noopener">Source ↗</a>
          </div>
        </div>`}
      </article>`
      )
      .join("");
  }

  async function openProfile(rawHandle, opts = {}) {
    const handle = String(rawHandle || "").replace(/^@/, "").trim().toLowerCase();
    if (!handle) return;
    state.activeProfileHandle = handle;
    state.activeProfileTab = "repos";
    switchView("profile", { handle, skipHash: opts.skipHash });

    const root = document.getElementById("profile-detail-root");
    if (root) root.innerHTML = `<div class="panel-card">Loading <code>@${esc(handle)}</code>...</div>`;

    const session = state.session;
    let prof = null;
    const apiBase = PROFILE_API;
    if (apiBase) {
      try {
        const viewerQs = state.myHandle ? `?viewer=${encodeURIComponent(state.myHandle)}` : "";
        const resp = await fetch(`${apiBase}/api/v1/profiles/${encodeURIComponent(handle)}${viewerQs}`);
        if (resp.ok) {
          const data = await resp.json();
          prof = data.profile || null;
        }
      } catch {
        // fallback to static cache
      }
    }

    if (state.session !== session || state.activeProfileHandle !== handle) return;
    if (!prof) {
      const cached = state.profilesByHandle.get(handle);
      if (cached) {
        prof = {
          ...cached,
          stats: profileStatsFromSeed(cached),
          repositories: (cached.attributions || [])
            .filter((a) => a.repo)
            .map((a) => {
              const rm = state.reposByName.get(a.repo) || {};
              return {
                repo: a.repo,
                roles: [a.role],
                file_count: a.file_count || rm.formal_files || 0,
                decl_count: a.decl_count || 0,
                verified: a.verified,
                evidence: a.evidence || "",
                primary_domain: rm.primary_domain || "",
                html_url: rm.html_url || `https://github.com/${a.repo}`,
              };
            }),
          papers: (cached.attributions || [])
            .filter((a) => a.paper_id)
            .map((a) => ({ ...a, roles: [a.role] })),
          followers: [],
          following: [],
        };
      }
    }

    if (!prof) {
      if (root) {
        root.innerHTML = `
          <div class="panel-card">
            <h2 style="margin-top:0;">@${esc(handle)} isn't on GigaLean yet</h2>
            ${!state.session.token ? `<button class="btn primary" type="button" data-edit-profile="${esc(handle)}">Claim @${esc(handle)}</button>` : ""}
          </div>`;
      }
      return;
    }

    if (!prof.repositories?.length && prof.papers?.some(isStandalonePaper)) state.activeProfileTab = "papers";
    state.profilesByHandle.set(prof.handle, prof);
    if (state.myHandle && prof.viewer_is_following === true) state.followingSet.add(prof.handle);
    if (state.myHandle && prof.viewer_is_following === false) state.followingSet.delete(prof.handle);
    renderProfileDetail(prof);
  }

  function renderProfileDetail(prof) {
    const root = document.getElementById("profile-detail-root");
    if (!root) return;
    const st = prof.stats || profileStatsFromSeed(prof);
    const isMe = state.myHandle && state.myHandle === prof.handle;
    const isFollowing = state.followingSet.has(prof.handle);
    const metrics = prof.metrics || {};
    const tab = state.activeProfileTab || "repos";

    let tabBody = "";
    if (tab === "repos") {
      const repos = prof.repositories || prof.top_repos || [];
      tabBody = repos.length
        ? `<div class="feed-list">${repos
            .map(
              (r) => `
            <article class="feed-card">
              <h3 class="card-title"><a href="${esc(profileUrl(r.html_url) || `https://github.com/${r.repo}`)}" target="_blank" rel="noopener">${esc(r.repo)}</a></h3>
              <div class="card-meta">
                ${(r.roles || []).map((role) => `<span class="tag good">${esc(role.replace(/_/g, " "))}</span>`).join("")}
                ${r.primary_domain ? `<span class="tag crimson">${esc(r.primary_domain)}</span>` : ""}
                <span><strong>${fmt(r.file_count)}</strong> Lean files</span>
                ${r.decl_count ? `<span>· <strong>${fmt(r.decl_count)}</strong> declarations</span>` : ""}
              </div>
              ${r.evidence ? `<p class="card-desc" style="font-size:12.5px;color:var(--taste-ink-soft);">Attribution: ${esc(r.evidence)}</p>` : ""}
              <div class="card-footer">
                <div class="footer-left">
                  <button class="act-pill" type="button" data-open-shard="${esc(r.repo)}">Browse Shards</button>
                  <button class="act-pill" type="button" data-ts-repo-jump="${esc(r.repo)}">Search Declarations</button>
                </div>
                <div class="footer-right">
                  <a class="act-pill" href="${esc(profileUrl(r.html_url) || `https://github.com/${r.repo}`)}" target="_blank" rel="noopener">GitHub ↗</a>
                </div>
              </div>
            </article>`
            )
            .join("")}</div>`
        : `<div class="panel-card">No attributed Lean 4 repositories yet.</div>`;
    } else if (tab === "papers") {
      const papers = prof.papers || [];
      const importedPubs = (metrics.imported_publications || []).slice(0, 60);
      const papersHtml = papers.length
        ? `<div class="feed-list">${papers
            .map(
              (p) => isStandalonePaper(p) ? `<article class="feed-card">${paperSummaryHtml(p)}</article>` : `
            <article class="feed-card">
              <h3 class="card-title">${esc(p.paper_id)}</h3>
              <div class="card-meta">
                ${(p.roles || []).map((role) => `<span class="tag good">${esc(role.replace(/_/g, " "))}</span>`).join("")}
                ${p.repo ? `<span class="tag mono">${esc(p.repo)}</span>` : ""}
                <span><strong>${fmt(p.file_count)}</strong> formal files</span>
              </div>
              ${p.evidence ? `<p class="card-desc" style="font-size:12.5px;color:var(--taste-ink-soft);">${esc(p.evidence)}</p>` : ""}
              <div class="card-footer">
                <div class="footer-left">
                  ${arxivLinks(p.paper_id)}
                  ${p.repo ? `<button class="act-pill" type="button" data-open-shard="${esc(p.repo)}">Inspect Lean Proof</button>` : ""}
                </div>
              </div>
            </article>`
            )
            .join("")}</div>`
        : `<div class="panel-card" style="margin-bottom:12px;">No linked formalized papers yet. Connect <strong>Google Scholar</strong> (URL or <code>.bib</code> export), <strong>ORCID</strong>, or <strong>Semantic Scholar</strong> to auto-match papers against GigaLean's 28,000+ formalized papers.</div>`;

      const pubsHtml = importedPubs.length
        ? `<h3 style="margin:18px 0 10px;font-size:16px;">Imported Scholar / Semantic Scholar Publications (${fmt(importedPubs.length)})</h3>
           <div class="feed-list">${importedPubs
             .map(
               (pub) => `
             <article class="feed-card">
               <h3 class="card-title">${profileUrl(pub.url) ? `<a href="${esc(profileUrl(pub.url))}" target="_blank" rel="noopener">${esc(pub.title)}</a>` : esc(pub.title)}</h3>
               <div class="card-meta">
                 ${pub.formalized_repo ? `<span class="tag good">Formalized in Lean 4</span>` : ""}
                 ${pub.arxiv_id ? `<span class="tag mono">${esc(pub.arxiv_id)}</span>` : ""}
                 ${pub.year ? `<span class="tag">${esc(pub.year)}</span>` : ""}
                 ${pub.venue ? `<span class="tag">${esc(pub.venue.slice(0, 60))}</span>` : ""}
                 ${pub.cited_by ? `<span>${fmt(pub.cited_by)} citations</span>` : ""}
               </div>
               ${pub.authors ? `<p class="card-desc" style="font-size:12.5px;color:var(--taste-ink-soft);">${esc(pub.authors)}</p>` : ""}
               <div class="card-footer">
                 <div class="footer-left">
                   ${arxivLinks(pub.arxiv_id)}
                   ${pub.formalized_repo ? `<button class="act-pill" type="button" data-open-shard="${esc(pub.formalized_repo)}">Inspect Lean Proof</button>` : ""}
                 </div>
               </div>
             </article>`
             )
             .join("")}</div>`
        : "";
      tabBody = papersHtml + pubsHtml;
    } else if (tab === "following" || tab === "followers") {
      const people = tab === "following" ? prof.following || [] : prof.followers || [];
      tabBody = people.length
        ? `<div class="researcher-grid">${people
            .map(
              (u) => `
            <article class="researcher-card">
              <div class="researcher-card-head">
                <div class="researcher-ident">
                  ${avatarHtml(u, false)}
                  <div>
                    <button class="researcher-name-btn" type="button" data-open-profile="${esc(u.handle)}">${esc(u.display_name || u.handle)}</button>
                    <div class="researcher-handle">@${esc(u.handle)}</div>
                    ${u.affiliation ? `<div class="researcher-affil">${esc(u.affiliation)}</div>` : ""}
                  </div>
                </div>
                <button class="act-pill" type="button" data-open-profile="${esc(u.handle)}">View</button>
              </div>
            </article>`
            )
            .join("")}</div>`
        : `<div class="panel-card">No ${tab} yet.</div>`;
    }

    root.innerHTML = `
      <article class="panel-card" style="margin-bottom:14px;">
        <div class="profile-hero-top">
          <div class="profile-hero-left">
            ${avatarHtml(prof, true)}
            <div style="min-width:0;">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <h2 id="profile-display-name" style="margin:0;font-size:22px;">${esc(prof.display_name || prof.handle)}</h2>
                ${verifiedBadgeHtml(prof)}
              </div>
              <div class="researcher-handle" style="margin-top:2px;">gigalean.org/@${esc(prof.handle)}</div>
              ${prof.affiliation ? `<div style="font-size:13.5px;margin-top:4px;font-weight:500;">${esc(prof.affiliation)}${prof.location ? ` · <span style="color:var(--taste-ink-soft);font-weight:400;">${esc(prof.location)}</span>` : ""}</div>` : ""}
            </div>
          </div>
          <div class="profile-hero-actions">
            ${
              isMe
                ? `<button class="btn primary sm" type="button" data-edit-profile="${esc(prof.handle)}">Edit / Connect Services</button>
                   <button class="btn sm" type="button" data-backup-emails>Backup emails</button>
                   <button class="btn sm tinted" type="button" data-open-claim-proof="${esc(prof.handle)}">+ Link Proof</button>`
                : `<button class="btn sm ${isFollowing ? "following-active" : "primary"}" type="button" data-follow-handle="${esc(prof.handle)}">${isFollowing ? "Following ✓" : "+ Follow"}</button>
                   ${!state.session.token && !prof.claimed ? `<button class="btn sm tinted" type="button" data-edit-profile="${esc(prof.handle)}">Claim Profile</button>` : ""}`
            }
            <button class="btn sm" type="button" data-copy-vbm="https://gigalean.org/@${esc(prof.handle)}">Share URL</button>
          </div>
        </div>

        <div class="profile-hero-body">
          ${prof.bio ? `<p class="profile-bio">${esc(prof.bio)}</p>` : ""}
          <div class="profile-meta-strip">
            ${
              metrics.h_index || metrics.cited_by_count || (metrics.interests || []).length
                ? `<div class="profile-metrics-inline">
                    ${metrics.h_index ? `<span class="tag mono">h-index ${fmt(metrics.h_index)}</span>` : ""}
                    ${metrics.i10_index ? `<span class="tag mono">i10-index ${fmt(metrics.i10_index)}</span>` : ""}
                    ${metrics.works_count ? `<span class="tag mono">${fmt(metrics.works_count)} works</span>` : ""}
                    ${metrics.cited_by_count ? `<span class="tag mono">${fmt(metrics.cited_by_count)} citations</span>` : ""}
                    ${(metrics.interests || []).slice(0, 4).map((t) => `<span class="tag">${esc(t)}</span>`).join("")}
                  </div>`
                : ""
            }
            ${renderServicePills(prof.connected_accounts || [])}
          </div>
        </div>

        <div class="profile-kpi-grid">
          <div class="mini-kpi"><div class="v">${fmt(st.formal_files)}</div><div class="k">Lean 4 files</div></div>
          <div class="mini-kpi"><div class="v">${fmt(st.decl_count)}</div><div class="k">Declarations</div></div>
          <div class="mini-kpi"><div class="v">${fmt(st.repo_count)}</div><div class="k">Repositories</div></div>
          <div class="mini-kpi"><div class="v">${fmt(st.paper_count)}</div><div class="k">Papers</div></div>
          <div class="mini-kpi"><div class="v">${fmt(st.followers_count)}</div><div class="k">Followers</div></div>
        </div>

        <div class="seg-tabs" role="tablist">
          <button class="seg-tab ${tab === "repos" ? "active" : ""}" type="button" data-profile-tab="repos">Proofs &amp; Repos (${fmt(st.repo_count)})</button>
          <button class="seg-tab ${tab === "papers" ? "active" : ""}" type="button" data-profile-tab="papers">${prof.papers?.some(isStandalonePaper) ? "Papers" : "Formalized Papers"} (${fmt(st.paper_count)})</button>
          <button class="seg-tab ${tab === "following" ? "active" : ""}" type="button" data-profile-tab="following">Following (${fmt(st.following_count)})</button>
          <button class="seg-tab ${tab === "followers" ? "active" : ""}" type="button" data-profile-tab="followers">Followers (${fmt(st.followers_count)})</button>
        </div>
      </article>
      ${tabBody}
    `;

    root.querySelectorAll("[data-ts-repo-jump]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const repoSel = document.getElementById("typesearch-repo");
        if (repoSel) repoSel.value = btn.dataset.tsRepoJump;
        switchView("typesearch");
      });
    });
  }

  async function toggleFollow(targetHandle) {
    const th = String(targetHandle || "").replace(/^@/, "").toLowerCase();
    if (!state.myHandle) return openAccess();
    if (!th || th === state.myHandle) return;
    const session = state.session;
    const action = state.followingSet.has(th) ? "unfollow" : "follow";
    try {
      const { resp, data } = await profileRequest(`profiles/${encodeURIComponent(th)}/${action}`, {}, session.token);
      if (state.session !== session) return;
      if (resp.status === 401) return restoreSession();
      if (!resp.ok || !data.ok) throw new Error();
      if (data.following) state.followingSet.add(th);
      else state.followingSet.delete(th);
      showToast(data.following ? `Now following @${th}` : `Unfollowed @${th}`);
      if (state.activeView === "profile" && state.activeProfileHandle === th) openProfile(th, { skipHash: true });
      else renderResearchers();
    } catch {
      if (session === state.session) showToast("Couldn’t update your follows. Please retry.");
    }
  }

  function openProfileModal(prefillHandle = "") {
    const backdrop = document.getElementById("profile-backdrop");
    if (!backdrop) return;
    if (state.session.token && !state.myHandle) return openAccess();
    if (state.myHandle && prefillHandle !== state.myHandle) return;
    const existing = prefillHandle ? state.profilesByHandle.get(prefillHandle.toLowerCase()) : null;
    if (!state.myHandle && existing?.claimed) return openAccess();
    byId("profile-modal-title").textContent = state.myHandle ? "Edit your profile" : "Create or claim your profile";
    byId("prof-handle").readOnly = !!state.myHandle;
    const setVal = (id, v) => {
      const el = document.getElementById(id);
      if (el) el.value = v || "";
    };
    setVal("prof-handle", prefillHandle || state.myHandle || "");
    setVal("prof-name", existing?.display_name || "");
    setVal("prof-affiliation", existing?.affiliation || "");
    setVal("prof-bio", existing?.bio || "");
    setVal("prof-type", existing?.entity_type || "researcher");

    const accByProv = new Map((existing?.connected_accounts || []).map((a) => [a.provider, a]));
    setVal("prof-github", accByProv.get("github")?.external_handle || "");
    setVal("prof-orcid", accByProv.get("orcid")?.external_id || "");
    setVal("prof-alphaxiv", accByProv.get("alphaxiv")?.external_handle || "");
    setVal("prof-scholar", accByProv.get("scholar")?.external_url || "");
    setVal("prof-s2", accByProv.get("semanticscholar")?.external_url || "");
    setVal("prof-x", accByProv.get("x")?.external_handle || "");
    setVal("prof-website", existing?.website_url || accByProv.get("website")?.external_url || "");
    setVal("prof-bibtex", "");

    const resEl = document.getElementById("profile-modal-result");
    if (resEl) {
      resEl.className = "submit-result";
      resEl.innerHTML = "";
    }
    backdrop.classList.add("open");
  }

  async function finishProfileImport(payload, owner) {
    const handle = owner.profile.handle;
    try {
      const { resp, data } = await profileRequest("profiles", { ...payload, handle }, owner.token);
      if (state.session !== owner) return;
      if (!resp.ok || !data.ok) throw new Error("Import failed");
      state.profilesByHandle.set(handle, data.profile);
      if (state.activeView === "profile" && state.activeProfileHandle === handle) {
        openProfile(handle, { skipHash: true });
      }
      showToast("Public account details imported.");
    } catch {
      if (state.session === owner) showToast("Your profile is saved. Retry the account import from Edit Profile.");
    }
  }

  async function handleProfileFormSubmit(e) {
    e.preventDefault();
    const session = state.session;
    if (session.token && !state.myHandle) return openAccess();
    const btn = document.getElementById("save-profile-btn");
    const resEl = document.getElementById("profile-modal-result");
    const payload = {
      handle: (document.getElementById("prof-handle")?.value || "").trim(),
      display_name: (document.getElementById("prof-name")?.value || "").trim(),
      affiliation: (document.getElementById("prof-affiliation")?.value || "").trim(),
      bio: (document.getElementById("prof-bio")?.value || "").trim(),
      entity_type: document.getElementById("prof-type")?.value || "researcher",
      github: (document.getElementById("prof-github")?.value || "").trim(),
      orcid: (document.getElementById("prof-orcid")?.value || "").trim(),
      alphaxiv: (document.getElementById("prof-alphaxiv")?.value || "").trim(),
      scholar: (document.getElementById("prof-scholar")?.value || "").trim(),
      semanticscholar: (document.getElementById("prof-s2")?.value || "").trim(),
      x: (document.getElementById("prof-x")?.value || "").trim(),
      website: (document.getElementById("prof-website")?.value || "").trim(),
      bibtex: (document.getElementById("prof-bibtex")?.value || "").trim(),
      auto_enrich: true,
    };

    if (btn) {
      btn.disabled = true;
      btn.textContent = "Building profile & matching proofs...";
    }
    try {
      const { resp, data } = await profileRequest("profiles", payload, session.token);
      if (session !== state.session) return;
      if (resp.status === 401 && session.token) return restoreSession();
      if (!resp.ok || !data.ok) {
        if (resEl) {
          resEl.className = "submit-result visible";
          resEl.innerHTML = `<strong style="color:var(--taste-accent);">Error:</strong> ${esc((data.errors || [data.error || "Could not save profile"]).join(" "))}`;
        }
        return;
      }
      const prof = data.profile;
      state.profilesByHandle.set(prof.handle, prof);
      if (data.session_token) {
        localStorage.setItem(SESSION_KEY, data.session_token);
        await restoreSession();
        if (state.session.token !== data.session_token || state.myHandle !== prof.handle) return;
      }

      const summaryBits = (data.enrichment || []).map((x) => {
        if (x.provider === "github") return `GitHub @${x.handle} (${x.matched_repos || 0} repos matched)`;
        if (x.provider === "openalex") return `OpenAlex ${x.openalex_id} (${x.matched_formalized_papers || 0} papers matched)`;
        if (x.provider === "semanticscholar") return `Semantic Scholar (${x.matched_formalized_papers || 0} papers matched)`;
        if (x.provider === "scholar_bibtex") return `BibTeX (${x.imported_entries} pubs, ${x.matched_formalized_papers} formalized)`;
        if (x.provider === "scholar") return x.serpapi_enriched ? `Google Scholar (${x.matched_formalized_papers || 0} formalized)` : "Google Scholar linked";
        if (x.provider === "orcid") return `ORCID ${x.orcid}`;
        if (x.provider === "alphaxiv") return `alphaXiv ${x.handle}`;
        return x.provider;
      });
      document.getElementById("profile-backdrop")?.classList.remove("open");
      showToast(`Profile @${prof.handle} ready!${summaryBits.length ? " Synced: " + summaryBits.join(", ") : ""}`);
      openProfile(prof.handle);
      if (data.session_token && state.session.can_create_login_key) {
        openAccess(true);
        if (data.enrichment_pending) finishProfileImport(payload, state.session);
      }
    } catch (err) {
      if (session !== state.session) return;
      if (resEl) {
        resEl.className = "submit-result visible";
        resEl.innerHTML = `<strong style="color:var(--taste-accent);">Network error:</strong> ${esc(err.message)}`;
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Auto-Build & Save Profile";
      }
    }
  }

  function openClaimProofModal(handle) {
    const h = String(handle || state.myHandle || "").replace(/^@/, "");
    if (!state.myHandle || h !== state.myHandle) return openAccess();
    const lbl = document.getElementById("claim-proof-handle-lbl");
    if (lbl) lbl.textContent = `@${h}`;
    const form = document.getElementById("claim-proof-form");
    if (form) form.dataset.targetHandle = h;
    const resEl = document.getElementById("claim-proof-result");
    if (resEl) {
      resEl.className = "submit-result";
      resEl.innerHTML = "";
    }
    document.getElementById("claim-proof-backdrop")?.classList.add("open");
  }

  async function handleClaimProofSubmit(e) {
    e.preventDefault();
    const form = e.currentTarget;
    const session = state.session;
    const handle = form.dataset.targetHandle;
    if (!state.myHandle || handle !== state.myHandle) return;
    const resEl = document.getElementById("claim-proof-result");
    const payload = {
      repo: (document.getElementById("claim-repo")?.value || "").trim(),
      paper_id: (document.getElementById("claim-paper")?.value || "").trim(),
      role: document.getElementById("claim-role")?.value || "formalizer",
      evidence: (document.getElementById("claim-evidence")?.value || "").trim(),
    };
    try {
      const { resp, data } = await profileRequest(`profiles/${encodeURIComponent(handle)}/claim-proof`, payload, session.token);
      if (session !== state.session) return;
      if (resp.status === 401) return restoreSession();
      if (!resp.ok || !data.ok) {
        if (resEl) {
          resEl.className = "submit-result visible";
          resEl.innerHTML = `<strong style="color:var(--taste-accent);">Error:</strong> ${esc(data.error || "Could not link proof")}`;
        }
        return;
      }
      document.getElementById("claim-proof-backdrop")?.classList.remove("open");
      showToast(`Linked proof to @${handle}!`);
      openProfile(handle, { skipHash: true });
    } catch (err) {
      if (session !== state.session) return;
      if (resEl) {
        resEl.className = "submit-result visible";
        resEl.innerHTML = `<strong style="color:var(--taste-accent);">Error:</strong> ${esc(err.message)}`;
      }
    }
  }

  /* Bootstrap */
  async function init() {
    initTheme();
    updateSavedBadge();
    bindEvents();
    if (window.location.hash.includes("auth_token=")) history.replaceState(null, "", window.location.pathname);
    restoreSession();

    // Handle /@handle (and Cloudflare-encoded /%40handle) clean profile URLs & deep links
    const decPath = decodeURIComponent(window.location.pathname || "");
    const pathProfileMatch = /^\/@([^/]+)\/?$/.exec(decPath);
    const rawHash = (window.location.hash || "").replace("#", "");
    const hash =
      rawHash === "loogle"
        ? "typesearch"
        : rawHash === "megatheorems"
          ? "leaderboard"
          : rawHash === "lean-to-english" || rawHash === "fvlt"
            ? "translator"
            : rawHash;
    let initialProfileHandle = pathProfileMatch ? pathProfileMatch[1] : "";
    if (!initialProfileHandle && rawHash.startsWith("@")) {
      initialProfileHandle = decodeURIComponent(rawHash.slice(1));
    }

    if (initialProfileHandle) {
      state.activeProfileHandle = initialProfileHandle.toLowerCase();
      switchView("profile", { handle: state.activeProfileHandle, skipHash: true });
    } else if (hash === "submit") {
      document.getElementById("submit-backdrop").classList.add("open");
    } else if (["explore", "verticals", "researchers", "typesearch", "translator", "leaderboard", "papers", "modules", "repos", "stats", "paper", "saved", "resources", "code", "mcp"].includes(hash)) {
      switchView(hash, { skipHash: true });
    }

    try {
      const [summary, reposDoc, taxonomy, diffoDoc, integrityDoc] = await Promise.all([
        fetchJson("api/summary.json"),
        fetchJson("api/repos.json"),
        fetchJson("api/taxonomy.json"),
        fetchJson("api/diffo_audits.json").catch(() => null),
        fetchJson("api/integrity_audit.json").catch(() => null),
      ]);
      state.summary = summary;
      state.repos = reposDoc.repositories || [];
      if (diffoDoc && diffoDoc.audits) {
        const auditsByLower = new Map(
          Object.entries(diffoDoc.audits).map(([k, v]) => [k.toLowerCase(), v])
        );
        state.repos.forEach((r) => {
          const entry = auditsByLower.get((r.full_name || "").toLowerCase());
          if (entry && !r.diffo_audited) {
            r.diffo_audited = true;
            r.diffo_status = entry.status || "audited";
            if (entry.report_url) r.diffo_report_url = entry.report_url;
            if (entry.summary) r.diffo_summary = entry.summary;
            if (entry.discrepancies_found != null) r.diffo_discrepancies = entry.discrepancies_found;
            if (entry.issues_fixed != null) r.diffo_fixed = entry.issues_fixed;
          }
        });
      }
      if (integrityDoc && integrityDoc.repos) {
        const integByLower = new Map(
          Object.entries(integrityDoc.repos).map(([k, v]) => [k.toLowerCase(), v])
        );
        state.repos.forEach((r) => {
          const entry = integByLower.get((r.full_name || "").toLowerCase());
          if (entry && !r.integrity_status) {
            r.integrity_status = entry.status || "clean";
            if (entry.flags && entry.flags.length) r.integrity_flags = entry.flags;
            if (entry.summary && r.integrity_status !== "clean") r.integrity_summary = entry.summary;
            if (Array.isArray(entry.evidence) && entry.evidence.length) {
              const first = entry.evidence[0];
              r.integrity_sample = `${first.path || ""}:L${first.line || 1}`;
            }
          }
        });
      }
      state.reposByName = new Map(state.repos.map((r) => [r.full_name, r]));
      state.taxonomy = taxonomy;
      hydrateOverview();
      if (state.activeView === "modules") loadSelectedRepoShard();
    } catch (err) {
      document.getElementById("explore-status").textContent = `Could not load api/*.json (${err.message}).`;
    }

    // Load researcher profiles, repo attribution index, Trending Repos & Proofs, Live Status ticks, Leaderboard, Type Search, + live API probe
    bindMobileDrawer();
    loadProfilesBootstrap();
    loadTrending();
    loadLiveStatusBadge();
    hydrateLeaderboardBadge();
    hydrateGrowthBadge();
    hydrateTypeSearchMeta();
    probeApi();
  }

  function bindMobileDrawer() {
    const menuBtn = document.getElementById("mobile-menu-btn");
    const closeBtn = document.getElementById("mobile-drawer-close");
    const backdrop = document.getElementById("mobile-drawer-backdrop");
    const rail = document.getElementById("primary-left-rail");
    if (!menuBtn || !rail) return;

    const setOpen = (open) => {
      document.body.classList.toggle("mobile-nav-open", open);
      menuBtn.setAttribute("aria-expanded", open ? "true" : "false");
      if (backdrop) backdrop.setAttribute("aria-hidden", open ? "false" : "true");
      if (open) {
        closeBtn?.focus({ preventScroll: true });
      }
    };

    menuBtn.addEventListener("click", () => {
      setOpen(!document.body.classList.contains("mobile-nav-open"));
    });
    closeBtn?.addEventListener("click", () => {
      setOpen(false);
      menuBtn.focus({ preventScroll: true });
    });
    backdrop?.addEventListener("click", () => setOpen(false));

    // Close drawer automatically when any nav/action item inside it is tapped
    rail.addEventListener("click", (e) => {
      if (!document.body.classList.contains("mobile-nav-open")) return;
      const interactive = e.target.closest("button[data-nav], a[data-nav], button[data-open-submit], button[data-open-profile-modal], button[data-access], a[href]");
      if (interactive) setOpen(false);
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && document.body.classList.contains("mobile-nav-open")) {
        setOpen(false);
        menuBtn.focus({ preventScroll: true });
      }
    });

    window.addEventListener("resize", () => {
      if (window.innerWidth > 820 && document.body.classList.contains("mobile-nav-open")) {
        setOpen(false);
      }
    });
  }

  async function loadLiveStatusBadge() {
    const STATUS_URL = "https://status.gigalean.org/api/v1/endpoints/statuses";
    const pill = document.getElementById("live-status-pill");
    const railLink = document.getElementById("rail-status-link");
    const dots = [document.getElementById("live-status-dot"), document.getElementById("rail-status-dot")].filter(Boolean);
    const labelEl = document.getElementById("live-status-label");
    const mainTicks = document.getElementById("live-status-ticks");
    const railTicks = document.getElementById("rail-status-ticks");
    if (!pill && !railLink) return;

    const renderTicks = (container, states, count) => {
      if (!container) return;
      const padded = states.slice(-count);
      while (padded.length < count) padded.unshift("empty");
      container.innerHTML = padded
        .map((st) => `<span class="st-tick ${st}"></span>`)
        .join("");
    };

    try {
      const resp = await fetch(STATUS_URL, { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const endpoints = await resp.json();
      if (!Array.isArray(endpoints) || !endpoints.length) return;

      const totalEps = endpoints.length;
      let upCount = 0;
      let coreDown = false;
      let maxHistory = 0;

      endpoints.forEach((ep) => {
        const res = Array.isArray(ep.results) ? ep.results : [];
        if (res.length > maxHistory) maxHistory = res.length;
        const latest = res[res.length - 1];
        const ok = latest ? Boolean(latest.success) : true;
        if (ok) {
          upCount += 1;
        } else if (String(ep.group || "").toLowerCase().includes("core")) {
          coreDown = true;
        }
      });

      // Build aggregate per-tick status across the last 7 checks (aligned from newest backward)
      const tickCount = Math.min(7, Math.max(1, maxHistory));
      const tickStates = [];
      for (let back = tickCount - 1; back >= 0; back--) {
        let checked = 0;
        let failed = 0;
        let coreFailed = false;
        endpoints.forEach((ep) => {
          const res = Array.isArray(ep.results) ? ep.results : [];
          const idx = res.length - 1 - back;
          if (idx >= 0 && res[idx]) {
            checked += 1;
            if (!res[idx].success) {
              failed += 1;
              if (String(ep.group || "").toLowerCase().includes("core")) coreFailed = true;
            }
          }
        });
        if (!checked) tickStates.push("empty");
        else if (coreFailed) tickStates.push("down");
        else if (failed > 0) tickStates.push("warn");
        else tickStates.push("up");
      }

      const overall = coreDown ? "down" : upCount < totalEps ? "warn" : "up";
      dots.forEach((d) => {
        d.className = `status-dot ${overall}`;
      });
      if (labelEl) {
        labelEl.textContent = overall === "up" ? "API & MCP" : overall === "warn" ? "Degraded" : "Outage";
      }
      renderTicks(mainTicks, tickStates, 7);
      renderTicks(railTicks, tickStates, 5);

      const summary = `${upCount}/${totalEps} endpoints operational — click to open status.gigalean.org`;
      if (pill) pill.title = summary;
      if (railLink) railLink.title = summary;
    } catch {
      // Keep default subtle operational pill linking to status.gigalean.org
    }
  }

  let trendingDocCache = null;
  let trendingActiveTab = "overall";

  function fmtCompactDelta(n) {
    const abs = Math.abs(n || 0);
    if (abs >= 1000000) return `${(abs / 1000000).toFixed(1)}M`;
    if (abs >= 10000) return `${(abs / 1000).toFixed(1)}k`;
    return fmt(abs);
  }

  function renderTrending(tab) {
    const el = document.getElementById("rail-trending");
    if (!el || !trendingDocCache) return;
    trendingActiveTab = tab || trendingActiveTab || "overall";

    const tabsEl = document.getElementById("rail-trending-tabs");
    if (tabsEl) {
      tabsEl.querySelectorAll("[data-trend-tab]").forEach((btn) => {
        const active = btn.dataset.trendTab === trendingActiveTab;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-selected", active ? "true" : "false");
      });
    }

    const winEl = document.getElementById("rail-trending-window");
    if (winEl && trendingDocCache.window_24h_hours) {
      const h = Math.round(trendingDocCache.window_24h_hours);
      winEl.textContent = h > 0 ? `${h}h live` : "Live";
    }

    const items = (trendingDocCache[trendingActiveTab] || []).slice(0, 14);
    if (!items.length) {
      el.innerHTML = `<div style="font-size:12px;color:var(--taste-ink-soft);padding:6px 0;">No trending items yet.</div>`;
      return;
    }

    el.innerHTML = items
      .map((item) => {
        const s24 = Number(item.stars_delta_24h || 0);
        const s7d = Number(item.stars_delta_7d || 0);
        const f24 = Number(item.files_delta_24h || 0);
        const f7d = Number(item.files_delta_7d || 0);
        const pushes = Number(item.updates_72h || 0);

        let badgeText = "";
        let badgeClass = "trend-badge";
        if (trendingActiveTab === "proofs") {
          if (f24 > 0) {
            badgeText = `+${fmtCompactDelta(f24)} files`;
            badgeClass = "trend-badge trend-badge-proof";
          } else if (f7d > 0) {
            badgeText = `+${fmtCompactDelta(f7d)} files`;
            badgeClass = "trend-badge trend-badge-proof";
          } else if (pushes > 0) {
            badgeText = `${pushes} pushes`;
            badgeClass = "trend-badge trend-badge-proof";
          }
        } else if (s24 > 0) {
          badgeText = `+${fmtCompactDelta(s24)}★`;
          badgeClass = "trend-badge trend-badge-star";
        } else if (s7d > 0) {
          badgeText = `+${fmtCompactDelta(s7d)}★ / 72h`;
          badgeClass = "trend-badge trend-badge-star";
        } else if (f24 > 0) {
          badgeText = `+${fmtCompactDelta(f24)} files`;
          badgeClass = "trend-badge trend-badge-proof";
        } else if (pushes > 0) {
          badgeText = `${pushes} pushes`;
          badgeClass = "trend-badge trend-badge-proof";
        } else if (item.signals && item.signals.length) {
          badgeText = item.signals[0];
        }

        const subParts = [];
        if (item.stars > 0) subParts.push(`${fmtCompactDelta(item.stars)}★`);
        if (item.formal_files > 0) subParts.push(`${fmtCompactDelta(item.formal_files)} files`);
        if (trendingActiveTab !== "proofs" && f24 > 0) {
          subParts.push(`+${fmtCompactDelta(f24)} new`);
        } else if (trendingActiveTab === "proofs" && s24 > 0) {
          subParts.push(`+${fmtCompactDelta(s24)}★`);
        } else if (pushes >= 2 && !badgeText.includes("pushes")) {
          subParts.push(`${pushes} pushes`);
        }
        if (item.domain_label) subParts.push(item.domain_label);

        const repoName = item.name || (item.repo || "").split("/")[1] || item.repo;
        const rHandle = item.researcher_handle || (item.owner || "").toLowerCase();

        return `
        <div class="trend-item">
          <div class="trend-item-head">
            <button class="trend-repo-btn" type="button" data-open-shard="${esc(item.repo)}" title="${esc(item.repo)}">${esc(repoName)}</button>
            ${badgeText ? `<span class="${badgeClass}">${esc(badgeText)}</span>` : ""}
          </div>
          <div class="trend-meta">
            ${
              rHandle
                ? `<button class="trend-handle-btn" type="button" data-open-profile="${esc(rHandle)}" title="View @${esc(rHandle)} profile">@${esc(rHandle)}</button>`
                : ""
            }
            ${subParts.length ? `<span class="trend-stats">${esc(subParts.join(" · "))}</span>` : ""}
          </div>
          ${item.description ? `<p class="trend-desc">${esc(item.description)}</p>` : ""}
          <div class="trend-actions">
            <button class="trend-inspect-btn" type="button" data-open-shard="${esc(item.repo)}">Inspect proofs →</button>
            <span class="trend-ext-links">
              ${
                item.hn_url && item.hn_points > 0
                  ? `<a class="trend-link" href="${esc(item.hn_url)}" target="_blank" rel="noopener">HN ${fmt(item.hn_points)} ↗</a>`
                  : ""
              }
              <a class="trend-link" href="${esc(item.html_url)}" target="_blank" rel="noopener">GitHub ↗</a>
            </span>
          </div>
        </div>`;
      })
      .join("");
  }

  async function loadTrending() {
    const el = document.getElementById("rail-trending");
    if (!el) return;

    const tabsEl = document.getElementById("rail-trending-tabs");
    if (tabsEl && !tabsEl.dataset.bound) {
      tabsEl.dataset.bound = "1";
      tabsEl.querySelectorAll("[data-trend-tab]").forEach((btn) => {
        btn.addEventListener("click", () => renderTrending(btn.dataset.trendTab));
      });
    }

    // 1. Instant render from static CDN snapshot
    try {
      const staticDoc = await fetchJson("api/trending.json");
      if (staticDoc && (staticDoc.overall || staticDoc.stars || staticDoc.proofs)) {
        trendingDocCache = staticDoc;
        renderTrending(trendingActiveTab);
      }
    } catch {
      // fall through to live API
    }

    // 2. Hydrate freshest velocity snapshot from api.gigalean.org
    const apiBase = getApiBase();
    if (apiBase) {
      try {
        const resp = await fetch(`${apiBase}/api/v1/trending?limit=25`);
        if (resp.ok) {
          const liveDoc = await resp.json();
          if (liveDoc && (liveDoc.overall?.length || liveDoc.stars?.length || liveDoc.proofs?.length)) {
            trendingDocCache = liveDoc;
            renderTrending(trendingActiveTab);
          }
        }
      } catch {
        // keep static render
      }
    }

    if (!trendingDocCache) {
      el.innerHTML = `<div style="font-size:12px;color:var(--taste-ink-soft);padding:6px 0;">Unable to load trending repos right now.</div>`;
    }
  }

  init();
})();
