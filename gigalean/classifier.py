"""Multi-signal deterministic domain, subarea, and paper autoclassifier."""

from __future__ import annotations

import re
from typing import Any

CANONICAL_DOMAINS: list[dict[str, str]] = [
    {
        "slug": "analysis",
        "label": "Analysis & PDEs",
        "description": "Real, complex, functional, harmonic, and PDE analysis.",
    },
    {
        "slug": "algebra",
        "label": "Algebra, Rings, Groups & Fields",
        "description": "Abstract algebra, groups, rings, fields, order theory, and equational theories.",
    },
    {
        "slug": "number-theory",
        "label": "Number Theory",
        "description": "Analytic and algebraic number theory, primes, zeta functions, and Diophantine geometry.",
    },
    {
        "slug": "langlands-automorphic",
        "label": "Langlands Program & Automorphic Forms",
        "description": "Langlands reciprocity and functoriality, automorphic forms and representations, Shimura varieties, p-adic modular forms, Galois representations, and anabelian geometry.",
    },
    {
        "slug": "probability-statistics",
        "label": "Probability & Statistics",
        "description": "Stochastic processes, martingales, Markov diffusions, concentration, and statistical theory.",
    },
    {
        "slug": "combinatorics",
        "label": "Combinatorics & Graph Theory",
        "description": "Extremal, enumerative, additive combinatorics, graphs, hypergraphs, and matroids.",
    },
    {
        "slug": "geometry-topology",
        "label": "Geometry & Topology",
        "description": "Euclidean, differential, symplectic, low-dimensional geometry, knots, and algebraic topology.",
    },
    {
        "slug": "algebraic-geometry",
        "label": "Algebraic Geometry & Commutative Algebra",
        "description": "Schemes, varieties, condensed mathematics, commutative algebra, and sheaf cohomology.",
    },
    {
        "slug": "linear-representation",
        "label": "Linear Algebra & Representation Theory",
        "description": "Matrices, spectral theory, Lie/group representations, and quantum groups.",
    },
    {
        "slug": "category-theory",
        "label": "Category Theory & Homological Algebra",
        "description": "Categories, functors, monads, topoi, infinity-categories, and noncommutative geometry.",
    },
    {
        "slug": "logic-foundations",
        "label": "Logic, Set Theory & Model Theory",
        "description": "Mathematical logic, proof theory, computability theory, ZFC sets, and model theory.",
    },
    {
        "slug": "law-policy-compliance",
        "label": "Law, Policy & Compliance",
        "description": "Formal models of statutes, authorization policy languages, and compliance rules.",
    },
    {
        "slug": "materials-science-mechanics",
        "label": "Materials Science & Mechanics",
        "description": "Fracture, elasticity, atomistic and molecular mechanics, crystallography, phase transitions, thermodynamics, transport, and computational design of composites and multiscale materials.",
    },
    {
        "slug": "measure-dynamics",
        "label": "Measure Theory & Dynamical Systems",
        "description": "Ergodic theory, chaos, ODE/PDE flows, invariant measures, and Lebesgue integration.",
    },
    {
        "slug": "optimization-numerical",
        "label": "Optimization & Numerical Analysis",
        "description": "Convex and nonconvex optimization, SDP/LP bounds, numerical methods, and scientific computing.",
    },
    {
        "slug": "information-game-theory",
        "label": "Information Theory & Game Theory",
        "description": "Shannon entropy, coding theory, mechanism design, Nash equilibria, and consumer duality.",
    },
    {
        "slug": "computer-science-verification",
        "label": "Computer Science, Complexity & Verification",
        "description": "Automata, algorithms, complexity, compilers, cryptography, concurrency, and formal verification.",
    },
    {
        "slug": "theoretical-physics-quantum-gravity",
        "label": "Theoretical Physics & Quantum Gravity",
        "description": "Null-cone quantum gravity, IKKT/BFSS matrices, QFT, gauge theory, relativity, and entanglement.",
    },
    {
      "slug": "open-conjectures",
      "label": "Open Mathematical Conjectures",
      "description": "Open conjecture statements across Erdos problems, OEIS, and benchmark challenge suites.",
    },
    {
      "slug": "formalized-papers-general",
      "label": "Formalized Research Papers (General / Multi-Domain)",
      "description": "Standalone paper modules classified by period/arXiv/journal identifier lacking narrower token cues.",
    },
    {
      "slug": "ai-provers-benchmarks",
      "label": "AI Provers, Autoformalization & Benchmarks",
      "description": "Automated theorem provers, Lean REPL harnesses, evaluation suites, and cross-prover translation.",
    },
    {
      "slug": "tactics-meta-infrastructure",
      "label": "Tactics, Meta-Programming & Core Infrastructure",
      "description": "Lean 4 metaprogramming, tactics, data utilities, stdlib extensions, and build tooling.",
    },
    {
      "slug": "isabelle-afp",
      "label": "Isabelle/HOL Archive of Formal Proofs",
      "description": "Isabelle/HOL AFP entries not matched into a narrower subject token domain.",
    },
    {
      "slug": "rocq-mathcomp",
      "label": "Rocq / Coq Mathematical Components",
      "description": "Rocq / Coq Mathematical Components formalizations.",
    },
    {
      "slug": "metamath-foundations",
      "label": "Metamath Formal Database",
      "description": "Metamath formal axiom and theorem databases.",
    },
    {
      "slug": "tensors-ml-gpu",
      "label": "Tensors, GPU Kernels & Verified ML",
      "description": "GPU/PTX kernel verification, verified neural networks, autograd, tensor compilers, and tensor networks.",
    },
    {
      "slug": "hardware-circuits-zk",
      "label": "Hardware, Circuit Design & ZK Systems",
      "description": "Formally verified HDLs, RTL, Verilog, digital/dataflow circuits, R1CS, SNARK/STARK, and zkVM verification.",
    },
    {
      "slug": "quantum-computation-info",
      "label": "Quantum Computing, Information & Error Correction",
      "description": "Quantum circuits, quantum information theory, quantum error correction, and quantum algorithms.",
    },
]

DOMAIN_BY_SLUG: dict[str, dict[str, str]] = {d["slug"]: d for d in CANONICAL_DOMAINS}

# Reviewed project contexts. An empty prefix covers a specialist repository.
# Mixed collections use only named directories, never ambiguous words such as
# "lattice", "ideal", "transport" or "elasticity" anywhere in a filename.
MATERIALS = "materials-science-mechanics"
LANGLANDS = "langlands-automorphic"
CS_VERIFICATION = "computer-science-verification"
REVIEWED_DOMAINS: dict[str, dict[str, str]] = {
    "leanprover/cslib": {"": CS_VERIFICATION},
    "cslib-community/cslib-frontier": {"": CS_VERIFICATION},
    "cslib-community/AlgoLib": {"": CS_VERIFICATION},
    "cslib-community/bignum": {"": CS_VERIFICATION},
    "cslib-community/fad": {"": CS_VERIFICATION},
    "cslib-community/CSwL": {"": CS_VERIFICATION},
    "cslib-community/alc": {"": CS_VERIFICATION},
    "strata-org/Strata": {"": CS_VERIFICATION},
    "strata-org/Strata-Boole": {"": CS_VERIFICATION},
    "strata-org/Strata-Python": {"": CS_VERIFICATION},
    "Shilun-Allan-Li/tcslib": {"": CS_VERIFICATION},
    "constantterm/gln": {"": LANGLANDS},
    "math-yiluo/Langlands-lib": {"": LANGLANDS},
    "Deicyde/Langlands": {"": LANGLANDS},
    "kdwong/ABPTV": {"": LANGLANDS},
    "ANR-FALSE/PadicModForms": {"": LANGLANDS},
    "Langlandsproject/Langlands": {"": LANGLANDS},
    "lamm-mit/multiscale-fracture-lean": {"": MATERIALS},
    "lamm-mit/FormalGen": {"": MATERIALS},
    "lamm-mit/Principia": {"": MATERIALS},
    "openai/math": {"lean/OAI/MathematicalPhysics/Elasticity/": MATERIALS},
    "google-deepmind/formal-papers": {"PaperLib/Analysis/Elasticity/": MATERIALS},
    "leanprover-community/physlib": {"Physlib/CondensedMatter/": MATERIALS},
    "facebookresearch/atlas-lean": {
        "Domains/MaterialsScience/": MATERIALS,
        "DomainsTest/MaterialsScience/": MATERIALS,
        **{
            f"{root}/{area}/": MATERIALS
            for root in ("PhyslibExt", "PhyslibExtTest")
            for area in ("CondensedMatter", "ContinuumMechanics", "Elasticity", "Thermodynamics")
        },
    },
    "lanyonai/IdealMHD": {"": "theoretical-physics-quantum-gravity"},
    "lanyonai/AdvectionDiffusion": {"": "analysis"},
    "lanyonai/BurgersEquation": {"": "analysis"},
    "lanyonai/CompressibleEuler": {"": "analysis"},
    "Easyoakland/HDLean": {"": "hardware-circuits-zk"},
    **{
        repo: {"": "quantum-computation-info"}
        for repo in (
            "quantum-atlas-ai/qatlib",
            "QudeLeap/Lean-QuantumAlg",
            "LionSR/QICLean",
            "Timeroot/Lean-QuantumInfo",
            "qedia/quantum-formal-verification",
            "Hayata-Yamasaki-Group/lean-quantum",
            "DakeBU/QuantumComputinglib-QuantumComputingBench",
            "inQWIRE/LeanQuantum",
            "duckki/quantum-computing-lean",
            "Maokami/vqc_in_lean",
        )
    },
}


def contextual_domain(full_name: str, rel_path: str) -> str | None:
    """Resolve the same reviewed subject for shards and previously indexed declarations."""
    rules = REVIEWED_DOMAINS.get(full_name)
    if rules:
        for prefix, domain in rules.items():
            if rel_path.startswith(prefix):
                return domain
    return None


# Direct directory segment -> canonical domain mapping (PaperLib, TauCeti, Mathlib, Physlib, Cslib).
NAMESPACE_AREA_MAP: dict[str, str] = {
    "analysis": "analysis",
    "pdes": "analysis",
    "pde": "analysis",
    "functionalanalysis": "analysis",
    "harmonicanalysis": "analysis",
    "complexanalysis": "analysis",
    "carleson": "analysis",
    "algebra": "algebra",
    "fieldtheory": "algebra",
    "grouptheory": "algebra",
    "ringtheory": "algebra",
    "order": "algebra",
    "equationaltheories": "algebra",
    "numbertheory": "number-theory",
    "flt": "number-theory",
    "primenumbertheoremand": "number-theory",
    "langlands": LANGLANDS,
    "automorphicforms": LANGLANDS,
    "automorphic": LANGLANDS,
    "padicmodforms": LANGLANDS,
    "shimura": LANGLANDS,
    "anabeliangeometry": LANGLANDS,
    "padichodgetheory": LANGLANDS,
    "functoriality": LANGLANDS,
    "probability": "probability-statistics",
    "statistics": "probability-statistics",
    "markovdiffusionoperators": "probability-statistics",
    "combinatorics": "combinatorics",
    "geometry": "geometry-topology",
    "topology": "geometry-topology",
    "algebraictopology": "geometry-topology",
    "knottheory": "geometry-topology",
    "lowdimtopology": "geometry-topology",
    "algebraicgeometry": "algebraic-geometry",
    "commutativealgebra": "algebraic-geometry",
    "condensed": "algebraic-geometry",
    "liquid": "algebraic-geometry",
    "linearalgebra": "linear-representation",
    "representationtheory": "linear-representation",
    "quantumgroups": "linear-representation",
    "categorytheory": "category-theory",
    "noncommutativegeometry": "category-theory",
    "logic": "logic-foundations",
    "modeltheory": "logic-foundations",
    "settheory": "logic-foundations",
    "computability": "computer-science-verification",
    "measuretheory": "measure-dynamics",
    "dynamics": "measure-dynamics",
    "optimization": "optimization-numerical",
    "numericalanalysis": "optimization-numerical",
    "numerics": "optimization-numerical",
    "informationtheory": "information-game-theory",
    "gametheory": "information-game-theory",
    "consumertheoryduality": "information-game-theory",
    "data": "tactics-meta-infrastructure",
    "meta": "tactics-meta-infrastructure",
    "tactic": "tactics-meta-infrastructure",
    "tactics": "tactics-meta-infrastructure",
    "util": "tactics-meta-infrastructure",
    "control": "tactics-meta-infrastructure",
    "lean": "tactics-meta-infrastructure",
    "init": "tactics-meta-infrastructure",
    "basic": "tactics-meta-infrastructure",
    "examples": "formalized-papers-general",
    "rankoneconverse": "analysis",
    "physlib": "theoretical-physics-quantum-gravity",
    "electromagnetism": "theoretical-physics-quantum-gravity",
    "quantummechanics": "theoretical-physics-quantum-gravity",
    "relativity": "theoretical-physics-quantum-gravity",
    "classicalmechanics": "theoretical-physics-quantum-gravity",
    "statisticalmechanics": "theoretical-physics-quantum-gravity",
    "qft": "theoretical-physics-quantum-gravity",
    "cosmology": "theoretical-physics-quantum-gravity",
    "condensedmatter": "theoretical-physics-quantum-gravity",
    "optics": "theoretical-physics-quantum-gravity",
    "thermodynamics": "theoretical-physics-quantum-gravity",
    "units": "theoretical-physics-quantum-gravity",
    "mathematics": "tactics-meta-infrastructure",
    "cslib": "computer-science-verification",
    "cslibfrontier": "computer-science-verification",
    "cslibdemos": "computer-science-verification",
    "boole": "computer-science-verification",
    "strataboole": "computer-science-verification",
    "strata": "computer-science-verification",
    "ccs": "computer-science-verification",
    "lts": "computer-science-verification",
    "flts": "computer-science-verification",
    "algolib": "computer-science-verification",
    "bignum": "computer-science-verification",
    "tcslib": "computer-science-verification",
    "automata": "computer-science-verification",
    "languages": "computer-science-verification",
    "algorithms": "computer-science-verification",
    "complexity": "computer-science-verification",
    "cryptography": "computer-science-verification",
    "concurrency": "computer-science-verification",
    "verification": "computer-science-verification",
    "semantics": "computer-science-verification",
    "ssreflect": "rocq-mathcomp",
    "fingroup": "algebra",
    "solvable": "algebra",
    "character": "linear-representation",
    "field": "algebra",
    "scilean": "optimization-numerical",
    "openmathagents": "open-conjectures",
    "leanreceipts": "open-conjectures",
    "tensorlean": "tensors-ml-gpu",
    "torchlean": "tensors-ml-gpu",
    "tensorlib": "tensors-ml-gpu",
    "supertensor": "tensors-ml-gpu",
    "supertensorlean": "tensors-ml-gpu",
    "hesper": "tensors-ml-gpu",
    "tnlean": "tensors-ml-gpu",
    "mlir": "tensors-ml-gpu",
    "leanmlir": "tensors-ml-gpu",
    "ssa": "tensors-ml-gpu",
    "autograd": "tensors-ml-gpu",
    "neural": "tensors-ml-gpu",
    "gpu": "tensors-ml-gpu",
    "ptx": "tensors-ml-gpu",
    "cuda": "tensors-ml-gpu",
    "tensornetwork": "tensors-ml-gpu",
    "sparkle": "hardware-circuits-zk",
    "circuitlib": "hardware-circuits-zk",
    "verillean": "hardware-circuits-zk",
    "graphiti": "hardware-circuits-zk",
    "clean": "hardware-circuits-zk",
    "arklib": "hardware-circuits-zk",
    "zklean": "hardware-circuits-zk",
    "provenzk": "hardware-circuits-zk",
    "lampe": "hardware-circuits-zk",
    "vr1cs": "hardware-circuits-zk",
    "vr1cslean": "hardware-circuits-zk",
    "zklinalg": "hardware-circuits-zk",
    "r1cs": "hardware-circuits-zk",
    "verilog": "hardware-circuits-zk",
    "rtl": "hardware-circuits-zk",
    "hdl": "hardware-circuits-zk",
    "hardware": "hardware-circuits-zk",
    "circuits": "hardware-circuits-zk",
    "circuit": "hardware-circuits-zk",
    "snark": "hardware-circuits-zk",
    "stark": "hardware-circuits-zk",
    "zkevm": "hardware-circuits-zk",
    "chip": "hardware-circuits-zk",
    "alu": "hardware-circuits-zk",
    "fpga": "hardware-circuits-zk",
    "dataflow": "hardware-circuits-zk",
    "quantuminfo": "quantum-computation-info",
    "leanquantuminfo": "quantum-computation-info",
    "qeclean": "quantum-computation-info",
    "quantumcomputation": "quantum-computation-info",
    "formalquantumcomputation": "quantum-computation-info",
    "leanquantum": "quantum-computation-info",
    "qubit": "quantum-computation-info",
    "qubits": "quantum-computation-info",
    "qec": "quantum-computation-info",
    "stabilizer": "quantum-computation-info",
    "quantumcircuit": "quantum-computation-info",
    "quantumcircuits": "quantum-computation-info",
}

# Weighted keyword patterns checked only when namespace mapping does not already lock the domain.
DOMAIN_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    (
        "theoretical-physics-quantum-gravity",
        (
            "gravity", "graviton", "ikkt", "bfss", "quantum", "relativity", "lorentz",
            "lorentzian", "spinor", "cosmology", "cosmo", "flrw", "orientifold", "susy",
            "fermion", "fermionic", "boson", "gauge", "yang", "mills", "thimble", "thimbles",
            "causal", "diamond", "fuzzy", "null", "kms", "entanglement", "arealaw",
            "hamiltonian", "lagrangian", "schrodinger", "dirac", "feynman", "maxwell",
            "einstein", "minkowski", "de", "sitter", "holography", "blackhole", "physics",
        ),
    ),
    (
        "tensors-ml-gpu",
        (
            "ptx", "cuda", "gpu", "kernel", "autograd", "backprop", "nn", "neural",
            "conv2d", "matmul", "gemm", "flashattention", "mlir", "ssa", "egraph",
            "tensorlean", "torchlean", "tensorlib", "supertensor", "hesper", "tnlean",
            "triton", "warp",
        ),
    ),
    (
        "hardware-circuits-zk",
        (
            "circuit", "circuits", "verilog", "rtl", "hdl", "hardware", "fpga", "asic",
            "netlist", "logicgate", "adder", "alu", "mux", "flipflop", "latch", "pipeline",
            "dataflow", "r1cs", "snark", "stark", "plonk", "fri", "zkevm", "zkvm", "zk",
            "air", "lookup", "poseidon", "noir", "yul", "sparkle", "verillean", "arklib",
            "zklean",
        ),
    ),
    (
        "quantum-computation-info",
        (
            "qubit", "qubits", "qec", "stabilizer", "stabilizers", "kraus", "cptp",
            "povm", "bloch", "cliffordgate", "pauli", "hadamardgate", "cnot", "toffoli",
            "surfacecode", "toriccode", "quantuminfo", "quantumcircuit", "teleportation",
            "bellstate", "shor", "grover",
        ),
    ),
    (
        "langlands-automorphic",
        (
            "langlands", "automorphic", "shimura", "anabelian", "maass",
            "cuspform", "cuspforms", "satake", "selberg", "functoriality",
            "padicmodforms", "fontainemazur",
        ),
    ),
    (
        "number-theory",
        (
            "prime", "primes", "goldbach", "zeta", "riemann", "modular", "elliptic",
            "diophantine", "fermat", "galois", "cyclotomic", "dirichlet", "padic", "adic",
            "collatz", "pell", "partition", "sieve", "ramanujan", "hecke",
            "classfield", "arithmetic", "congruence", "quadratic", "reciprocity",
        ),
    ),
    (
        "probability-statistics",
        (
            "probability", "probabilistic", "stochastic", "markov", "martingale", "brownian",
            "gaussian", "poisson", "bernoulli", "bayes", "bayesian", "variance",
            "covariance", "regression", "estimator", "concentration", "hoeffding",
            "subgaussian", "diffusion", "fokker", "planck", "mcmc", "random", "percolation",
        ),
    ),
    (
        "combinatorics",
        (
            "graph", "graphs", "hypergraph", "ramsey", "matroid", "combinatorics",
            "combinatorial", "turan", "coloring", "matching", "spanning", "planar",
            "bipartite", "poset", "lattice", "permutation", "catalan", "stirling",
            "steiner", "tiling", "incidence", "szemeredi", "erdos", "circulant",
        ),
    ),
    (
        "computer-science-verification",
        (
            "automata", "automaton", "turing", "lambda", "compiler", "crypto", "rsa",
            "ecdsa", "aes", "hash", "merkle", "blockchain", "consensus", "paxos", "raft",
            "byzantine", "distributed", "concurrent", "petri", "bisimulation", "smt", "sat",
            "parser", "lexer", "typecheck", "bytecode", "wasm", "riscv", "protocol",
            "sorting", "dijkstra", "huffman", "compression", "security", "protocol",
        ),
    ),
    (
        "optimization-numerical",
        (
            "optimization", "optimize", "convex", "sdp", "semidefinite", "gradient",
            "descent", "newton", "simplex", "polytope", "bandit", "regret", "minimax",
            "quadrature", "spline", "interpolation", "fem", "finiteelement", "runge",
            "kutta", "eigenvalue", "svd", "lu", "cholesky", "krylov", "nash",
        ),
    ),
    (
        "information-game-theory",
        (
            "shannon", "entropy", "mutual", "channel", "capacity", "ldpc", "reed",
            "solomon", "hamming", "errorcorrecting", "game", "auction", "mechanism",
            "voting", "arrow", "equilibrium", "shapley",
        ),
    ),
    (
        "analysis",
        (
            "sobolev", "banach", "hilbert", "fourier", "laplace", "harmonic", "holomorphic",
            "meromorphic", "analytic", "cauchy", "riemannian", "navier", "stokes",
            "heat", "wave", "poincare", "holder", "lp", "hardy", "besov", "spectral",
            "operator", "semigroup", "fredholm", "tauberian", "asymptotic",
        ),
    ),
    (
        "algebraic-geometry",
        (
            "scheme", "schemes", "variety", "varieties", "sheaf", "sheaves", "grothendieck",
            "etale", "zariski", "noetherian", "hilbertpolynomial", "divisor", "cohomological",
            "condensed", "perfectoid", "motives", "chow", "moduli", "toric",
        ),
    ),
    (
        "geometry-topology",
        (
            "manifold", "manifolds", "homotopy", "homology", "cohomology", "knot",
            "braid", "simplicial", "cw", "fundamental", "geodesic", "curvature", "metric",
            "riemannian", "symplectic", "polyhedron", "convexhull", "euclidean", "affine",
            "projective", "homeomorphism", "compactness",
        ),
    ),
    (
        "linear-representation",
        (
            "matrix", "matrices", "tensor", "tensors", "lie", "weyl", "character",
            "representation", "irreducible", "jordan", "gram", "schmidt", "frobenius",
            "clifford", "spin", "heisenberg",
        ),
    ),
    (
        "category-theory",
        (
            "category", "categories", "functor", "functors", "monad", "adjunction",
            "topos", "yoneda", "kan", "operad", "enriched", "monoidal", "abelian",
        ),
    ),
    (
        "measure-dynamics",
        (
            "measure", "measurable", "lebesgue", "borel", "ergodic", "dynamical",
            "bifurcation", "attractor", "lyapunov", "hausdorff", "fractal", "flow",
        ),
    ),
    (
        "logic-foundations",
        (
            "logic", "modal", "intuitionistic", "godel", "incompleteness", "forcing",
            "ultrafilter", "ordinal", "cardinal", "zfc", "peano", "modeltheory",
            "propositional", "firstorder", "sat", "cutelimination",
        ),
    ),
    (
        "algebra",
        (
            "group", "groups", "ring", "rings", "field", "fields", "polynomial", "ideal",
            "magma", "monoid", "semigroup", "quasigroup", "lattice", "boolean", "galois",
            "quaternion", "module", "algebra",
        ),
    ),
]

_STOP_AREA_NAMES = {"mathlib", "paperlib", "tauceti", "taucetiroadmap", "taucetiroadmapjobs", "physlib", "cslib", "batteries", "src", "theories", "thys"}


def split_tokens(text: str) -> list[str]:
    """Split a path into normalized lowercase alphanumeric tokens (camelCase + separators)."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    spaced = re.sub(r"[^A-Za-z0-9]+", " ", spaced).lower()
    return [tok for tok in spaced.split() if len(tok) >= 2]


def module_name_from_path(rel_path: str) -> str:
    """Convert a relative formal source path into a dotted module identifier."""
    trimmed = re.sub(r"\.(lean|thy|v|mm)$", "", rel_path)
    return trimmed.replace("/", ".")


def _subarea_for_fuzzy_gravity(rel_path: str) -> tuple[str, str | None]:
    parts = rel_path.split("/")
    top = parts[0]
    if top == "paper1":
        return "Paper 1: Null-Cone UV Completion", "mit-cba:fuzzy-gravity-paper1"
    if top == "paper2":
        return "Paper 2: Fuzzy Null-Cone Gravity", "mit-cba:fuzzy-gravity-paper2"
    if top == "paper3_su3_kms":
        return "Paper 3: SU(3) KMS Bootstrap", "mit-cba:fuzzy-gravity-paper3"
    if top == "paper4_4d_graviton_bootstrap":
        return "Paper 4: 4D Graviton Bootstrap", "mit-cba:fuzzy-gravity-paper4"
    if top == "exploratory" and len(parts) >= 2:
        topic = parts[1]
        if topic == "toe_bridges" and len(parts) >= 3:
            topic = f"toe_bridges/{parts[2]}"
        return f"Exploratory: {topic}", f"mit-cba:fuzzy-gravity/{topic}"
    return top, "mit-cba:fuzzy-gravity"


_VBM_DEMO_CATEGORIES: dict[str, tuple[str, str, str]] = {
    "cba_innovations": ("MIT CBA Innovations", "mit-cba:vbm-cba-innovations", "computer-science-verification"),
    "physics": ("VBM Physics Demos", "mit-cba:vbm-physics", "theoretical-physics-quantum-gravity"),
    "gnc_orbital": ("VBM GNC & Orbital Demos", "mit-cba:vbm-gnc-orbital", "optimization-numerical"),
    "hardware": ("VBM Hardware & EDA Demos", "mit-cba:vbm-hardware", "hardware-circuits-zk"),
    "aerospace": ("VBM Aerospace & Robotics Demos", "mit-cba:vbm-aerospace", "materials-science-mechanics"),
    "biomed": ("VBM Biomedical & Genomics Demos", "mit-cba:vbm-biomed", "optimization-numerical"),
    "energy": ("VBM Energy, Materials & Grid Demos", "mit-cba:vbm-energy", "materials-science-mechanics"),
    "ai_safety": ("VBM AI Safety & Alignment Demos", "mit-cba:vbm-ai-safety", "ai-provers-benchmarks"),
    "zk_finance_rf": ("VBM ZK, Crypto, Finance & RF Demos", "mit-cba:vbm-zk-finance-rf", "hardware-circuits-zk"),
    "paper_and_core": ("VBM Paper & Core Kernel Demos", "mit-cba:vbm-paper-core", "ai-provers-benchmarks"),
}


def _subarea_for_mit_cba_vbm(rel_path: str) -> tuple[str, str | None, str | None]:
    parts = rel_path.split("/")
    top = parts[0]
    if top == "lean_demos" and len(parts) >= 2:
        cat = parts[1]
        if cat in _VBM_DEMO_CATEGORIES:
            return _VBM_DEMO_CATEGORIES[cat]
        return f"VBM Demos: {cat}", f"mit-cba:vbm-{cat}", None
    if top == "cslib_demos":
        domain = parts[2] if len(parts) >= 3 and parts[1] == "CslibDemos" else (parts[1] if len(parts) >= 2 else "Core")
        return f"VBM CSLib Demos: {domain}", "mit-cba:vbm-cslib-demos", CS_VERIFICATION
    if top == "inference":
        return "VBM v10 Lean Kernel Daemon", "mit-cba:vbm-kernel-v10", "ai-provers-benchmarks"
    return top, "mit-cba:vbm", None


_PATH_ARXIV_RE = re.compile(
    r"(?:^|[/._-])arxiv[/_.\s:-]*((?:0[7-9]|1[0-9]|2[0-9])(?:0[1-9]|1[0-2])[._-]\d{4,5})(?:v\d+)?(?=$|[^0-9])",
    re.IGNORECASE,
)
_IIS_JOURNAL_RE = re.compile(r"^papers/(iis-\d{4}-\d{5})(?:v\d+)?[-/]", re.IGNORECASE)
_DESC_ARXIV_RE = re.compile(
    r"(?:(?:arxiv|alphaxiv)\.org/(?:abs|pdf|html)/|arxiv[:\s#]+)([0-9]{4}\.[0-9]{4,5}|[a-z-]+(?:\.[a-z-]+)?/[0-9]{7})(?:v\d+)?",
    re.IGNORECASE,
)
_STANDALONE_PAPER_DESC_RE = re.compile(
    r"\b("
    r"formaliz\w*\s+(?:of\s+)?(?:the\s+)?(?:paper|book|monograph|manuscript)"
    r"|lean\s*4?\s+(?:formalization|proof)\s+(?:of|for)\s+(?:the\s+)?(?:paper|book|monograph|manuscript)"
    r"|formalized\s+proof\s+of\b.*\btheorem"
    r"|calculus\s+formalized\s+in\s+lean"
    r")\b",
    re.IGNORECASE,
)
_MULTI_TOPIC_AGGREGATOR_REPOS = frozenset(
    {
        "leanprover-community/mathlib4",
        "leanprover-community/physlib",
        "leanprover/lean4",
        "leanprover/cslib",
        "cslib-community/cslib-frontier",
        "google-deepmind/formal-papers",
        "google-deepmind/formal-conjectures",
        "lefttosolve2/open-math-agents",
        "openai/math",
        "LeanPool/lean-pool",
        "facebookresearch/atlas-lean",
        "dwrensha/compfiles",
        "AxiomMath/CFSG-applications",
    }
)


def extract_repo_paper_ids(repo_cfg: dict[str, Any]) -> list[str]:
    """Extract all distinct repo-level paper IDs from explicit config, arXiv links, or single-paper metadata.

    Scans `paper_id`, `paper_ids`, `description`, `homepage`, and `notes` (including Track B arXiv
    discovery annotations), deduplicating while preserving order.
    """
    out: list[str] = []
    seen: set[str] = set()

    def _add(pid: str) -> None:
        cleaned = str(pid or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)

    explicit = str(repo_cfg.get("paper_id") or "").strip()
    if explicit:
        _add(explicit)
    for raw in repo_cfg.get("paper_ids") or []:
        _add(str(raw))

    full_name = str(repo_cfg.get("full_name") or "")
    if (
        not full_name
        or full_name in _MULTI_TOPIC_AGGREGATOR_REPOS
        or full_name.startswith("google-deepmind/formal-papers")
        or full_name.startswith("TauCetiProject/TauCeti")
    ):
        return out

    desc = str(repo_cfg.get("description") or "")
    homepage = str(repo_cfg.get("homepage") or "")
    notes = str(repo_cfg.get("notes") or "")
    for m in _DESC_ARXIV_RE.finditer(f"{desc} {homepage} {notes}"):
        raw_id = m.group(1)
        _add(f"arXiv:{raw_id.lower() if '/' in raw_id else raw_id}")

    if not out and _STANDALONE_PAPER_DESC_RE.search(desc):
        _add(f"paper:{full_name}")

    return out


def _extract_repo_level_paper_id(repo_cfg: dict[str, Any]) -> str | None:
    """Detect primary repo-level paper_id from explicit config, arXiv citation, or single-paper description."""
    pids = extract_repo_paper_ids(repo_cfg)
    return pids[0] if pids else None


def manifest_paper_id_for_dir(manifest_dir: str) -> str:
    """Derive a canonical paper_id from a nested formalization.yaml parent directory."""
    clean = manifest_dir.strip("/")
    parts = [p for p in clean.split("/") if p]
    if len(parts) >= 2:
        kind, ident = parts[0].lower(), parts[1]
        if kind == "arxiv":
            return f"arXiv:{ident}"
        if kind == "journals":
            return f"journal:{ident}"
        if kind == "other":
            return f"other:{ident}"
    return f"paper:{clean}"


def match_manifest_paper_dir(manifest_dirs: list[str] | tuple[str, ...], rel_path: str) -> str | None:
    """Return the most specific nested formalization.yaml directory prefix containing rel_path."""
    best: str | None = None
    for raw in manifest_dirs:
        mdir = str(raw or "").strip("/")
        if not mdir:
            continue
        if rel_path.startswith(mdir + "/"):
            if best is None or len(mdir) > len(best):
                best = mdir
    return best


def _extract_paper_id_and_raw_subarea(repo_cfg: dict[str, Any], rel_path: str) -> tuple[str | None, str]:
    style = repo_cfg.get("paper_style", "")
    parts = rel_path.split("/")
    full_name = repo_cfg.get("full_name", "")

    if style == "fuzzy-gravity":
        subarea, pid = _subarea_for_fuzzy_gravity(rel_path)
        return pid, subarea

    if style == "mit-cba-vbm":
        subarea, pid, _ = _subarea_for_mit_cba_vbm(rel_path)
        return pid, subarea

    if style == "area-law":
        return "axiom:AreaLaw2D", parts[0] if len(parts) > 1 else "AreaLaw2D"

    if style == "afp" and len(parts) >= 2 and parts[0] == "thys":
        entry = parts[1]
        return f"afp:{entry}", entry

    if style == "formal-papers-period" or full_name.startswith("google-deepmind/formal-papers-"):
        if len(parts) >= 2:
            kind, ident = parts[0], parts[1]
            if kind == "arxiv":
                return f"arXiv:{ident}", f"arXiv:{ident}"
            if kind == "journals":
                return f"journal:{ident}", f"journal:{ident}"
            if kind == "other":
                return f"other:{ident}", f"other:{ident}"
        return None, parts[0] if len(parts) > 1 else "Root"

    # Multi-paper repositories with nested package-level formalization.yaml manifests
    # (e.g. arxiv/<id>/formalization.yaml, journals/<slug>/formalization.yaml, other/<slug>/formalization.yaml).
    # Files outside any manifest directory (such as Comparison/ or shared utilities) stay searchable
    # Lean declarations without generating synthetic paper entries.
    manifest_dirs = repo_cfg.get("manifest_paper_dirs") or []
    if manifest_dirs:
        matched_dir = match_manifest_paper_dir(manifest_dirs, rel_path)
        if matched_dir is not None:
            pid = manifest_paper_id_for_dir(matched_dir)
            return pid, pid
        return None, parts[0] if len(parts) > 1 else "Root"

    # Generic cross-repo paper ID extraction from structured paths:
    # 1. IsItSolved Journal entries (papers/iis-YYMM-NNNNNvK-...)
    m_iis = _IIS_JOURNAL_RE.match(rel_path)
    if m_iis:
        ident = m_iis.group(1).lower()
        return f"journal:{ident}", ident

    # 2. Explicit arXiv ID in file path (open-math-agents, formal-conjectures, lean-receipts, etc.)
    m_arxiv = _PATH_ARXIV_RE.search(rel_path)
    if m_arxiv:
        aid = re.sub(r"[._-]", ".", m_arxiv.group(1))
        return f"arXiv:{aid}", f"arXiv:{aid}"

    # 3. Repo-level paper_id (explicit, arXiv link in description/homepage, or single-paper formalization)
    repo_pid = _extract_repo_level_paper_id(repo_cfg)

    if full_name == "google-deepmind/formal-papers" and len(parts) >= 2 and parts[0] == "PaperLib":
        return None, parts[1]

    if full_name.startswith("TauCetiProject/TauCeti") and len(parts) >= 2 and parts[0] in ("TauCeti", "TauCetiRoadmap", "TauCetiRoadmapJobs"):
        return None, parts[1]

    if full_name == "leanprover-community/mathlib4" and len(parts) >= 2 and parts[0] == "Mathlib":
        return None, parts[1]

    if full_name == "leanprover-community/physlib" and len(parts) >= 2 and parts[0] == "Physlib":
        return None, parts[1]

    if full_name in ("leanprover/cslib", "cslib-community/cslib-frontier") and len(parts) >= 2 and parts[0].lower() in ("cslib", "cslibfrontier"):
        return None, parts[1]

    if full_name == "google-deepmind/formal-conjectures" and len(parts) >= 2 and parts[0] == "FormalConjectures":
        return None, parts[1]

    if len(parts) >= 2:
        return repo_pid, parts[1] if parts[0].lower() in _STOP_AREA_NAMES else parts[0]
    return repo_pid, "Root"


def _match_namespace(parts: list[str]) -> str | None:
    """Inspect leading path segments for an exact mathematical namespace match."""
    # Check segments 1, 0, 2 in priority order so PaperLib/Analysis wins over PaperLib.
    candidates = []
    if len(parts) >= 2:
        candidates.append(parts[1])
    if len(parts) >= 1:
        candidates.append(parts[0])
    if len(parts) >= 3:
        candidates.append(parts[2])

    for seg in candidates:
        key = re.sub(r"[^a-z0-9]", "", seg.lower())
        if key in _STOP_AREA_NAMES:
            continue
        if key in NAMESPACE_AREA_MAP:
            return NAMESPACE_AREA_MAP[key]
    return None


def _match_keywords(rel_path: str) -> str | None:
    tokens = set(split_tokens(rel_path))
    if not tokens:
        return None
    best_domain: str | None = None
    best_hits = 0
    for domain_slug, kws in DOMAIN_KEYWORDS:
        hits = sum(1 for kw in kws if kw in tokens)
        if hits > best_hits:
            best_hits = hits
            best_domain = domain_slug
    return best_domain if best_hits >= 1 else None


def infer_repo_default_domain(
    full_name: str,
    description: str = "",
    keywords: list[str] | None = None,
) -> str:
    """Infer a canonical domain slug from repository name, description, and metadata keywords."""
    reviewed = contextual_domain(full_name, "")
    if reviewed:
        return reviewed
    repo_part = full_name.split("/")[-1]
    for seg in [repo_part] + list(keywords or []):
        key = re.sub(r"[^a-z0-9]", "", str(seg).lower())
        if key in NAMESPACE_AREA_MAP:
            return NAMESPACE_AREA_MAP[key]

    joined = " ".join([repo_part, description or "", " ".join(keywords or [])])
    if re.search(r"\b(materials science|lattice fracture|fracture mechanics|computational materials design)\b",
                 " ".join(split_tokens(joined))):
        return MATERIALS
    tokens = set(split_tokens(joined))
    if "formal" in tokens and ("conjecture" in tokens or "conjectures" in tokens or "erdos" in tokens):
        return "open-conjectures"
    if "scilean" in tokens or "scientific" in tokens:
        return "optimization-numerical"
    if "quantum" in tokens and ("info" in tokens or "circuit" in tokens or "circuits" in tokens or "error" in tokens):
        return "quantum-computation-info"

    kw_dom = _match_keywords(joined)
    if kw_dom is not None:
        return kw_dom
    if "tactic" in tokens or "tactics" in tokens or "mathlib" in tokens or "lake" in tokens:
        return "tactics-meta-infrastructure"
    return "formalized-papers-general"


def classify_file(repo_cfg: dict[str, Any], rel_path: str) -> tuple[str, str, str | None, str]:
    """Classify a single formal file into (domain_slug, subarea, paper_id, method)."""
    parts = [p for p in rel_path.split("/") if p]
    paper_id, subarea = _extract_paper_id_and_raw_subarea(repo_cfg, rel_path)
    full_name = repo_cfg.get("full_name", "")
    tier = repo_cfg.get("tier", "")
    default_domain = repo_cfg.get("default_domain", "formalized-papers-general")

    reviewed = contextual_domain(full_name, rel_path)
    if reviewed:
        method = "repo_prior" if "" in REVIEWED_DOMAINS[full_name] else "namespace"
        return reviewed, subarea, paper_id, method

    # These curated corpora model specialized domains even when paths contain generic terms.
    if default_domain in {"law-policy-compliance", MATERIALS, LANGLANDS}:
        return default_domain, subarea, paper_id, "repo_prior"

    # MIT CBA original repos and AI prover suites preserve curated domain unless narrow sub-domain overrides.
    if tier == "mit-cba":
        if repo_cfg.get("paper_style") == "mit-cba-vbm":
            _, _, cat_domain = _subarea_for_mit_cba_vbm(rel_path)
            if cat_domain and cat_domain in DOMAIN_BY_SLUG:
                return cat_domain, subarea, paper_id, "namespace"
        return default_domain, subarea, paper_id, "namespace"

    # Rule 1: Exact namespace hierarchy mapping.
    ns_domain = _match_namespace(parts)
    if ns_domain is not None:
        # Preserve open-conjectures identity when inside formal-conjectures top dir unless sub-folder is Erdos/Wikipedia/etc.
        if full_name == "google-deepmind/formal-conjectures" and len(parts) >= 2 and parts[1].lower() in ("erdosproblems", "wikipedia", "oeis", "arXiv"):
            return "open-conjectures", subarea, paper_id, "namespace"
        return ns_domain, subarea, paper_id, "namespace"

    # Rule 2: Token/keyword inference for standalone papers, conjectures, blueprints, and AFP entries.
    kw_domain = _match_keywords(rel_path)
    if kw_domain is not None and tier != "ai-provers":
        return kw_domain, subarea, paper_id, "keyword"

    # Rule 3: Repository prior fallback.
    if default_domain not in DOMAIN_BY_SLUG:
        default_domain = "formalized-papers-general"
    return default_domain, subarea, paper_id, "repo_prior"
