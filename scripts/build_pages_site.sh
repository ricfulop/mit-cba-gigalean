#!/usr/bin/env bash
# Deterministic static bundle builder for Cloudflare Pages (gigalean.org) and GitHub Pages.
# Cloudflare Pages settings:
#   Build command:          bash scripts/build_pages_site.sh
#   Build output directory: _site

set -euo pipefail

OUT_DIR="${1:-_site}"
rm -rf "$OUT_DIR"
mkdir -p "$OUT_DIR/paper" "$OUT_DIR/assets/figs" "$OUT_DIR/skills"

cp -r docs/. "$OUT_DIR/"
cp llms.txt AGENTS.md "$OUT_DIR/"
cp -r api index "$OUT_DIR/"

# Automatically sync all fallback KPIs/badges from api/*.json and append content-hash cache-busters (?v=<sha10>)
python3 - "$OUT_DIR" <<'PY'
import hashlib, json, pathlib, re, sys
out = pathlib.Path(sys.argv[1])
idx = out / "index.html"

def load_json(p):
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except Exception:
        return {}

def fmt_compact(n):
    v = float(n or 0)
    if v >= 1e9:
        return f"{v / 1e9:.2f}".rstrip("0").rstrip(".") + "B"
    if v >= 1e6:
        s = f"{v / 1e6:.1f}" if v >= 1e8 else f"{v / 1e6:.2f}"
        return s.rstrip("0").rstrip(".") + "M"
    if v >= 1e4:
        return f"{v / 1e3:.1f}".rstrip("0").rstrip(".") + "k"
    return f"{int(v):,}"

def set_id(html, elem_id, val):
    return re.sub(rf'id="{re.escape(elem_id)}">[^<]+<', f'id="{elem_id}">{val}<', html)

if idx.is_file():
    html = idx.read_text(encoding="utf-8")
    s = load_json(out / "api" / "summary.json")
    g = load_json(out / "api" / "growth_timeline.json")
    p = load_json(out / "api" / "profiles.json")
    lb = load_json(out / "api" / "leaderboard.json")
    ts = load_json(out / "api" / "typesearch_stats.json")

    lean4_n = int(s.get("lean4_total_files") or g.get("total_lean4_files") or 0)
    repos_n = int(s.get("total_repositories") or g.get("total_lean4_repos") or 0)
    papers_n = int(s.get("total_formalized_papers") or 0)
    decls_n = int(ts.get("decl_count") or 0)
    res_n = int(p.get("profile_count") or len(p.get("profiles") or []) or 0)
    targets_n = int((lb.get("summary") or {}).get("total_entries") or 0)
    sm = g.get("summary_metrics") or {}
    ytd_x = sm.get("growth_2026_ytd_x")
    dbl_d = sm.get("doubling_time_30d_days") or sm.get("q4_2026_doubling_time_days")

    # Compute dynamic Applied Verticals unique repository count (matching docs/assets/app.js)
    r_doc = load_json(out / "api" / "repos.json")
    all_repos = r_doc.get("repositories") or []
    vert_specs = [
        (["lexifina/lean-us-law", "richardsondx/lean-canadian-law", "renoirvieir4/lean-brazilian-civil-code"], ["law-policy-compliance"], None, r"(?:^|[/_-])(law|statute|statutes|legal|civil[-_]?code|prawo|krlaw|legislation|constitutional|gdpr|copyright)(?:$|[/_.-])|law[-_]?lean|lean[-_]?law|germanlaw", r"(cedar|policy|premise|area[-_]?law|power[-_]?law|moore|conservation|newton|coulomb|ampere|faraday|gauss|ohms|hooke|scaling[-_]?law|benford|zipf|zero[-_]?one|strong[-_]?law|weak[-_]?law|large[-_]?numbers|iterated[-_]?log|tax[-_]?model)"),
        (["cedar-policy/cedar-spec", "OpenPremise/openpremise"], [], None, r"(?:^|[/_-])(cedar|rbac|abac|access[-_]?control|compliance|audit[-_]?policy|governance|policy[-_]?(?:engine|spec|lang|verify))(?:$|[/_.-])", r"(law[-_]|civil[-_]?code)"),
        (["matheconlib/matheconlib", "formal-applied-math/formal-mathfin", "nikhgarg/AppliedModelingLib"], [], None, r"(?:^|[/_-])(econ|econcs|econcslib|mathfin|finance|financial|auction|mechanism[-_]?design|social[-_]?choice|gametheory|game[-_]?theory|nash|voting|welfare|pricing|portfolio|microecon|macroecon|tax[-_]?models?|actuarial)(?:$|[/_.-])", None),
        (["quantum-atlas-ai/qatlib", "qedia/quantum-formal-verification", "QudeLeap/Lean-QuantumAlg", "LionSR/QICLean", "Timeroot/Lean-QuantumInfo", "QECLean/QECLean", "QECLean/bb-distance-lean", "google-deepmind/formal-quantum-computation", "Hayata-Yamasaki-Group/lean-quantum", "rhovision-org/quantum-logical-framework"], ["quantum-computation-info"], None, r"(?:^|[/_-])(quantum|qubit|qubits|qec|qeclean|qic|qiclean|qatlib|qiskit|zx[-_]?calc|stabilizer|forshor|grover|fqchem)(?:$|[/_.-])|quantum", r"(gravity|qft|quantum[-_]?gravity|yang[-_]?mills|quantum[-_]?field|quantum[-_]?group|quantum[-_]?ergod|pauli[-_]?group)"),
        (["Verilean/sparkle", "Easyoakland/HDLean", "opencompl/sail-riscv-lean", "VCA-EPFL/graphiti", "aquariuslab/computer", "verilog-proof/VerilLean", "matthunz/circuitlib"], [], None, r"(?:^|[/_-])(hdl|hdlean|verilog|verillean|rtl|riscv|risc[-_]?v|fpga|asic|circuitlib|cpu|sparkle|graphiti|chisel|hardware|silicon|netlist|rewire)(?:$|[/_.-])", r"(quantum|zk|evm|solana|isabelle|circuit[-_]?lower|boolean[-_]?circuit)"),
        ([], [], "materials-science-mechanics", r"(?:^|[/_-])(fracture|crystal|crystallograph|elasticit|materials?|formalchem|chemistry|molecular|atomistic|polymer|metallurg|continuum[-_]?mech|thermodynam)(?:$|[/_.-])", r"(lattice[-_]?crypto|lattice[-_]?qcd|lattice[-_]?point|lean4[-_]?alloy)"),
        (["lanyonai/AdvectionDiffusion", "lanyonai/MaxwellEquations", "lanyonai/GeneralRelativisticMaxwell", "lanyonai/BurgersEquation", "lanyonai/ElectrostaticVlasov", "lanyonai/CompressibleEuler", "lanyonai/IdealMHD", "lecopivo/SciLean", "AnandGokhale/LeanForControl", "mit-zardini-lab/leanncd", "openai/NavierStokesAndEuler", "physical-superintelligence/oqp-batch-2026"], [], None, r"(?:^|[/_-])(scilean|numlean|control|lyapunov|robotics|kalman|cfd|mhd|vlasov|navier|burgers|advection|maxwell|pde[-_]?solver|spectral[-_]?reg|fluid|plasma|optimal[-_]?control)(?:$|[/_.-])", r"(access[-_]?control|version[-_]?control)"),
        (["leanprover-community/physlib", "ricfulop/fuzzy-null-cone-gravity", "AxiomMath/AreaLaw2D", "MathePhysics/4D_Wilson_Loop_RG", "Pauli-Group/Hegemon"], [], None, r"(?:^|[/_-])(physlib|physics|hep|qft|gravity|relativity|yang[-_]?mills|wilson[-_]?loop|string[-_]?theory|cosmology|black[-_]?hole|lorentz|minkowski|spinor|gauge[-_]?theory|ising|heisenberg|neel|hubbard|condensed[-_]?matter|stat[-_]?mech|renormalization|conformal[-_]?field|causalsmith|lightlike)(?:$|[/_.-])", None),
        (["anthropics/FlashProve", "Verified-zkEVM/VCVio", "Verified-zkEVM/ArkLib", "longfellow-zk/longfellow-zk", "dalek-cryptography/curve25519-dalek", "succinctlabs/sp1-lean", "reilabs/lampe", "Verified-zkEVM/clean", "starkware-libs/formal-proofs"], [], None, r"(?:^|[/_-])(zk|zkevm|zksecurity|snark|stark|starkware|plonk|halo2|arklib|groth16|jolt|sp1|cairo|noir|circom|crypto|cryptography|curve25519|ed25519|bls12|secp256|poseidon|sha256|keccak|cipher|merkle|zcash|ironwood|xark|proximityprize|vcvio|flashprove|lampe|sphincs)(?:$|[/_.-])", r"(evm[-_]?asm|leanvm|ethlib|solana|svm)"),
        (["Verified-zkEVM/evm-asm", "leanEthereum/leanVM", "ethereum/EthLib", "lfglabs-dev/verity", "NethermindEth/LeanCIL", "MidTermDev/lean-Solana-client", "aeyakovenko/lean-svm"], [], None, r"(?:^|[/_-])(evm|ethereum|ethlib|leanethereum|leanvm|solidity|vyper|solana|solanalib|svm|smart[-_]?contract|blockchain|consensus|bft|raft|paxos|tendermint|defi|erc20|rollup|verity|leancil)(?:$|[/_.-])", r"(sphincs)"),
        (["opencompl/lean-mlir", "mlc-ai/tx-verify", "TensorLean/TensorLean.proof", "TensorLean/TensorLean", "LionSR/TNLean", "lean-dojo/TorchLean", "Robby955/FormalSLT", "Verilean/hesper", "Lean-MoDS/StatsMLlib", "leanprover/KLR"], [], None, r"(?:^|[/_-])(tensor|tensorlean|mlir|cuda|gpu|triton|torch|torchlean|autograd|matmul|thinmatmul|neural|transformer|diffusion[-_]?model|machine[-_]?learn|deep[-_]?learn|statsmllib|formalslt|klr|hesper|tnlean|tx[-_]?verify|backprop|gradient[-_]?descent)(?:$|[/_.-])", r"(bridge[-_]?and[-_]?torch)"),
        (["google-deepmind/code-verification", "chainreactors/vulnology", "eunomia-bpf/bpf-benchmark", "mit-pdos/perennial", "strata-org/Strata", "google/anneal", "hatter6822/seLe4n", "tacitresearch/lanes", "vihren-dev/belay"], [], None, r"(?:^|[/_-])(anneal|rust|miri|ebpf|bpf|se[lL]e4n|sel4|microkernel|os[-_]?kernel|compiler|llvm|wasm|webassembly|sqlite|etcd|perennial|distributed|security|vuln|vulnology|exploit|sandbox|memory[-_]?model|compcert|strata|belay|filesystem|database|tcp|tls|protocol[-_]?verify)(?:$|[/_.-])", r"(mlir|evm|solana|zksecurity|heat[-_]?kernel)"),
    ]
    vert_repos = set()
    for curated, pdoms, slice_dom, pat, excl in vert_specs:
        cset = set(curated)
        pset = set(pdoms)
        pre = re.compile(pat, re.I) if pat else None
        ere = re.compile(excl, re.I) if excl else None
        for r in all_repos:
            if not r.get("shard_files"):
                continue
            fn = r.get("full_name") or ""
            if fn in cset:
                vert_repos.add(fn)
                continue
            if slice_dom and (r.get("domain_counts") or {}).get(slice_dom, 0) > 0:
                vert_repos.add(fn)
                continue
            if ere and ere.search(fn):
                continue
            if (pset and r.get("primary_domain") in pset) or (pre and pre.search(fn)):
                vert_repos.add(fn)
    vert_n = len(vert_repos)

    if lean4_n > 0:
        html = set_id(html, "kpi-lean4", f"{lean4_n:,}")
        html = set_id(html, "badge-files", fmt_compact(lean4_n))
        html = set_id(html, "stats-kpi-files", fmt_compact(lean4_n))
        html = re.sub(r'\+[0-9,]+ verified Lean 4 proofs', f'+{lean4_n:,} verified Lean 4 proofs', html)
    if decls_n > 0:
        html = set_id(html, "kpi-decls", f"{decls_n:,}")
        html = set_id(html, "badge-decls", fmt_compact(decls_n))
        html = set_id(html, "stats-kpi-decls", fmt_compact(decls_n))
        html = re.sub(r'\+[0-9,]+ Lean 4 declarations', f'+{decls_n:,} Lean 4 declarations', html)
    if repos_n > 0:
        html = set_id(html, "badge-repos", f"{repos_n:,}")
        html = set_id(html, "stats-kpi-repos", f"{repos_n:,}")
        html = re.sub(r'declarations across [0-9,]+ repositories', f'declarations across {repos_n:,} repositories', html)
    if papers_n > 0:
        html = set_id(html, "kpi-papers", f"{papers_n:,}")
        html = set_id(html, "badge-papers", fmt_compact(papers_n))
        html = set_id(html, "stats-kpi-papers", f"{papers_n:,}")
    if res_n > 0:
        html = set_id(html, "badge-researchers", f"{res_n:,}")
        html = set_id(html, "stats-kpi-researchers", f"{res_n:,}")
    if targets_n > 0:
        html = set_id(html, "badge-leaderboard", f"{targets_n:,}")
        html = set_id(html, "stats-kpi-targets", f"{targets_n:,}")
    if ytd_x:
        html = set_id(html, "badge-growth", f"{ytd_x}×")
        html = set_id(html, "stats-kpi-ytd", f"{ytd_x}×")
    if dbl_d:
        html = set_id(html, "stats-kpi-double", f"{dbl_d} d")
    if vert_n > 0:
        html = re.sub(r'(id="badge-verticals"[^>]*>)[^<]+(<)', rf'\g<1>{vert_n:,}\g<2>', html)

    for rel in ("assets/styles.css", "assets/app.js"):
        f = out / rel
        if f.is_file():
            h = hashlib.sha256(f.read_bytes()).hexdigest()[:10]
            html = html.replace(f'"{rel}"', f'"{rel}?v={h}"')
    idx.write_text(html, encoding="utf-8")
PY

if [ -d skills ]; then
  cp -r skills/. "$OUT_DIR/skills/"
fi

if [ -f paper/gigalean_paper.pdf ]; then
  cp paper/gigalean_paper.pdf "$OUT_DIR/paper/gigalean_paper.pdf"
fi

if ls paper/figs/*.svg >/dev/null 2>&1; then
  cp paper/figs/*.svg "$OUT_DIR/assets/figs/"
fi

touch "$OUT_DIR/.nojekyll"

# Cloudflare Pages _headers for global edge caching + CORS for AI agents
cat > "$OUT_DIR/_headers" <<'EOF'
/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin

/api/*
  Access-Control-Allow-Origin: *
  Cache-Control: public, max-age=60, s-maxage=300, stale-while-revalidate=600

/index/*
  Access-Control-Allow-Origin: *
  Cache-Control: public, max-age=300, s-maxage=3600, stale-while-revalidate=86400

/llms.txt
  Access-Control-Allow-Origin: *
  Content-Type: text/plain; charset=utf-8
  Cache-Control: public, max-age=60, s-maxage=300

/install.sh
  Access-Control-Allow-Origin: *
  Content-Type: text/plain; charset=utf-8
  Cache-Control: public, max-age=60, s-maxage=300

/skills/*
  Access-Control-Allow-Origin: *
  Content-Type: text/markdown; charset=utf-8
  Cache-Control: public, max-age=300, s-maxage=3600

/.well-known/*
  Access-Control-Allow-Origin: *
  Content-Type: application/json; charset=utf-8
  Cache-Control: public, max-age=300, s-maxage=3600

/assets/*
  Cache-Control: public, max-age=3600, s-maxage=86400

/paper/*
  Cache-Control: public, max-age=3600, s-maxage=86400
EOF

echo "Built GigaLean static portal into $OUT_DIR/"
