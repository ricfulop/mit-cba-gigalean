"""Unit tests for MIT CBA GigaLean classifier, indexer, RLM env, CLM bridge, and renderer."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.classifier import classify_file
from gigalean.clm_bridge import CLMVerifiedStore
from gigalean.common import read_json, sha256_file, write_json
from gigalean.indexer import build_sqlite_fts, write_catalog_and_apis, write_repo_shards
from gigalean.renderer import render_all
from gigalean.rlm_env import GigaLeanRLMEnv


def _sample_registry() -> dict:
    return read_json(REPO_ROOT / "config" / "registry.json")


def test_classifier_namespaces_and_papers() -> None:
    dom, sub, pid, meth = classify_file(
        {"full_name": "google-deepmind/formal-papers", "tier": "core-foundation", "default_domain": "formalized-papers-general"},
        "PaperLib/Analysis/NavierStokes/Energy.lean",
    )
    assert dom == "analysis"
    assert sub == "Analysis"
    assert pid is None
    assert meth == "namespace"

    dom, sub, pid, meth = classify_file(
        {"full_name": "ricfulop/fuzzy-null-cone-gravity", "tier": "mit-cba", "default_domain": "theoretical-physics-quantum-gravity", "paper_style": "fuzzy-gravity"},
        "paper1/lean4/lean4_path2_uv_completion.lean",
    )
    assert dom == "theoretical-physics-quantum-gravity"
    assert sub == "Paper 1: Null-Cone UV Completion"
    assert pid == "mit-cba:fuzzy-gravity-paper1"
    assert meth == "namespace"

    dom, sub, pid, meth = classify_file(
        {"full_name": "google-deepmind/formal-papers-2026", "tier": "formalized-papers", "default_domain": "formalized-papers-general", "paper_style": "formal-papers-period"},
        "arxiv/2601.00032/Papers/arxiv_2601_00032/RiemannZetaPrimeBound.lean",
    )
    assert dom == "number-theory"
    assert pid == "arXiv:2601.00032"
    assert meth == "keyword"

    dom, sub, pid, _ = classify_file(
        {"full_name": "isabelle-prover/mirror-afp-devel", "tier": "cross-assistant", "default_domain": "isabelle-afp", "paper_style": "afp"},
        "thys/Prime_Number_Theorem/Prime_Number_Theorem.thy",
    )
    assert dom == "number-theory"
    assert sub == "Prime_Number_Theorem"
    assert pid == "afp:Prime_Number_Theorem"


def test_deterministic_shards_indexer_rlm_and_cli(tmp_path: Path) -> None:
    # Seed config/registry.json into isolated tmp repo root.
    reg = _sample_registry()
    write_json(tmp_path / "config" / "registry.json", reg)

    mit_cfg = next(r for r in reg["curated_repos"] if r["full_name"] == "ricfulop/fuzzy-null-cone-gravity")
    gdm_cfg = next(r for r in reg["curated_repos"] if r["full_name"] == "google-deepmind/formal-papers")
    p26_cfg = {
        "full_name": "google-deepmind/formal-papers-2026",
        "tier": "formalized-papers",
        "proof_assistant": "lean4",
        "default_domain": "formalized-papers-general",
        "paper_style": "formal-papers-period",
        "notes": "2026 test",
    }

    mit_paths = [
        "paper1/lean4/lean4_path2_uv_completion.lean",
        "exploratory/bmn_3mat_kms_bootstrap/bmn3_su2_su3_theorems.lean",
    ]
    gdm_paths = ["PaperLib/Analysis/NavierBasic.lean", "PaperLib/Probability/MarkovGap.lean"]
    p26_paths = ["arxiv/2601.00032/Papers/arxiv_2601_00032/RiemannZeta.lean"]

    s1 = write_repo_shards(tmp_path, mit_cfg, mit_paths)
    h1 = sha256_file(tmp_path / s1["shard_files"][0])
    s1_again = write_repo_shards(tmp_path, mit_cfg, mit_paths)
    h2 = sha256_file(tmp_path / s1_again["shard_files"][0])
    assert h1 == h2, "Expected deterministic mtime=0 gzip shards."

    s2 = write_repo_shards(tmp_path, gdm_cfg, gdm_paths)
    s3 = write_repo_shards(tmp_path, p26_cfg, p26_paths)
    # Regression guard: writing prefix-parent repo after child must not unlink child shard.
    s2_recheck = write_repo_shards(tmp_path, gdm_cfg, gdm_paths)
    assert s2_recheck["shard_files"] == s2["shard_files"]
    assert (tmp_path / s3["shard_files"][0]).exists(), "Prefix glob must not delete formal-papers-2026 shard."

    repo_records = [
        {
            "full_name": mit_cfg["full_name"],
            "html_url": f"https://github.com/{mit_cfg['full_name']}",
            "tier": mit_cfg["tier"],
            "proof_assistant": "lean4",
            "default_domain": mit_cfg["default_domain"],
            "primary_domain": "theoretical-physics-quantum-gravity",
            "default_branch": "main",
            "head_sha": "1111111111111111111111111111111111111111",
            "pushed_at": "2026-12-06T00:00:00Z",
            "stars": 1,
            "open_issues": 0,
            "license": "MIT",
            "lean_toolchain": "leanprover/lean:v4.36.0",
            "upstream_size_kb": 1024,
            "total_repo_files": 10,
            "truncated": False,
            **s1,
        },
        {
            "full_name": gdm_cfg["full_name"],
            "html_url": f"https://github.com/{gdm_cfg['full_name']}",
            "tier": gdm_cfg["tier"],
            "proof_assistant": "lean4",
            "default_domain": gdm_cfg["default_domain"],
            "primary_domain": "analysis",
            "default_branch": "main",
            "head_sha": "2222222222222222222222222222222222222222",
            "pushed_at": "2026-12-06T00:00:00Z",
            "stars": 736,
            "open_issues": 9,
            "license": "Apache-2.0",
            "lean_toolchain": "leanprover/lean:v4.36.0",
            "upstream_size_kb": 1200000,
            "total_repo_files": 100,
            "truncated": False,
            **s2,
        },
        {
            "full_name": p26_cfg["full_name"],
            "html_url": f"https://github.com/{p26_cfg['full_name']}",
            "tier": p26_cfg["tier"],
            "proof_assistant": "lean4",
            "default_domain": p26_cfg["default_domain"],
            "primary_domain": "number-theory",
            "default_branch": "main",
            "head_sha": "3333333333333333333333333333333333333333",
            "pushed_at": "2026-12-06T00:00:00Z",
            "stars": 18,
            "open_issues": 5,
            "license": "Apache-2.0",
            "lean_toolchain": None,
            "upstream_size_kb": 68000,
            "total_repo_files": 20,
            "truncated": False,
            **s3,
        },
    ]

    summary, taxonomy, changes = write_catalog_and_apis(
        tmp_path,
        reg,
        repo_records,
        "2026-12-06T18:00:00Z",
        {"duration_sec": 0.1, "status_counts": {"cloned_fresh": 3}},
        {"megatheorem_decl_files": 588, "megatheorem_corollary_files": 701},
    )
    render_all(tmp_path)

    assert summary["grand_total_formal_files"] == 5
    assert summary["lean4_total_files"] == 5
    assert summary["mit_cba_lean_files"] == 2
    assert summary["total_formalized_papers"] == 3
    assert sum(d["formal_files"] for d in taxonomy["domains"]) == 5
    assert changes["is_baseline"] is True
    assert (tmp_path / "README.md").exists()
    assert (tmp_path / "llms.txt").exists()
    assert (tmp_path / "directory" / "by-domain" / "theoretical-physics-quantum-gravity.md").exists()

    # Populate a local mirror file to test RLM REPL operations offline.
    mirror = tmp_path / "mirror"
    lean_sample = mirror / "google-deepmind" / "formal-papers" / "PaperLib" / "Analysis" / "NavierBasic.lean"
    lean_sample.parent.mkdir(parents=True, exist_ok=True)
    lean_sample.write_text(
        "\n".join(
            [
                "import Mathlib.Analysis.NormedSpace.Basic",
                "import PaperLib.MeasureTheory.Basic",
                "",
                "@[megatheorem \"Navier-Stokes local regularity\"]",
                "axiom local_regularity (x : Nat) : x = x",
                "",
                "@[megatheorem_corollary]",
                "theorem energy_bound (n : Nat) : n + 0 = n := by",
                "  simp",
                "",
            ]
        ),
        encoding="utf-8",
    )

    build_sqlite_fts(tmp_path, force=True)
    env = GigaLeanRLMEnv(tmp_path, mirror_root=mirror)
    assert len(env.prompt_summary()) < 2048

    hits = env.search("NavierBasic", domain="analysis")
    assert len(hits) == 1
    assert hits[0]["repo"] == "google-deepmind/formal-papers"

    phits = env.papers("2601")
    assert len(phits) == 1 and phits[0]["paper_id"] == "arXiv:2601.00032"

    sliced = env.domain_slice("theoretical-physics-quantum-gravity", limit=10)
    assert len(sliced) == 2

    decls = env.read_decls("google-deepmind/formal-papers", "PaperLib/Analysis/NavierBasic.lean")
    assert decls["decl_count"] == 2
    assert decls["compression_ratio"] > 1.0

    imps = env.imports("google-deepmind/formal-papers", "PaperLib/Analysis/NavierBasic.lean")
    assert [i["resolved_repo"] for i in imps["imports"]] == [
        "leanprover-community/mathlib4",
        "google-deepmind/formal-papers",
    ]

    mega = env.megatheorems("google-deepmind/formal-papers", "PaperLib/Analysis/NavierBasic.lean")
    assert mega["flagged_count"] == 2

    # CLI check via subprocess against tmp_path.
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "gigalean.py"), "--root", str(tmp_path), "search", "Riemann", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    cli_hits = json.loads(proc.stdout)
    assert len(cli_hits) == 1 and cli_hits[0]["domain"] == "number-theory"


def test_clm_bridge_retraction_cascade(tmp_path: Path) -> None:
    store = CLMVerifiedStore(tmp_path / "clm.db")
    store.register_block(
        "b_root",
        "Upstream Navier bound holds",
        "theorem b_root : True := trivial",
        deps=[{"repo": "google-deepmind/formal-papers", "path": "PaperLib/Analysis/NavierBasic.lean", "head_sha": "abc123", "is_megatheorem": True}],
    )
    store.register_block(
        "b_child",
        "Derived gravity energy bound",
        "theorem b_child : True := b_root",
        deps=[{"repo": "clm", "path": "b_root", "head_sha": "abc123"}],
    )
    store.register_block(
        "b_unrelated",
        "Independent Mathlib lemma",
        "theorem b_unrel : 1 = 1 := rfl",
        deps=[{"repo": "leanprover-community/mathlib4", "path": "Mathlib/Init/Zero.lean", "head_sha": "def456"}],
    )

    audit = store.audit_upstream_changes(
        {"updated_repos": [{"repo": "google-deepmind/formal-papers", "curr_sha": "zzz999"}]}
    )
    assert len(audit["impacted_blocks"]) == 1
    assert audit["impacted_blocks"][0]["block_id"] == "b_root"

    ret = store.retract_affected(
        [("google-deepmind/formal-papers", "PaperLib/Analysis/NavierBasic.lean")],
        reason="Upstream @[megatheorem] statement revised",
    )
    assert ret["retracted_blocks"] == ["b_child", "b_root"]
    assert ret["cascade_hops"] == 2
    assert ret["surviving_poisoned"] == 0
    assert store.get_block("b_unrelated")["status"] == "ACTIVE"


def test_chunked_push_bin_packing() -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from chunked_push import batch_paths_by_size

    items = [
        ("a.gz", 600_000),
        ("b.gz", 500_000),
        ("c.gz", 200_000),
        ("d.gz", 100_000),
        ("huge.gz", 850_000),
    ]
    batches = batch_paths_by_size(items, max_bytes=700_000)
    flattened = sorted(p for b in batches for p in b)
    assert flattened == ["a.gz", "b.gz", "c.gz", "d.gz", "huge.gz"]
    size_map = dict(items)
    for b in batches:
        total = sum(size_map[p] for p in b)
        if len(b) > 1:
            assert total <= 700_000
    assert ["huge.gz"] in batches


def test_rlm_env_reads_lfs_bundle(tmp_path: Path) -> None:
    write_json(
        tmp_path / "api" / "repos.json",
        {
            "repositories": [
                {
                    "full_name": "ricfulop/fuzzy-null-cone-gravity",
                    "head_sha": "deadbeef01",
                    "default_branch": "main",
                }
            ]
        },
    )
    corpus_root = tmp_path / "corpus"
    bundles_dir = corpus_root / "bundles"
    bundles_dir.mkdir(parents=True)
    bundle_file = bundles_dir / "ricfulop__fuzzy-null-cone-gravity.tar.gz"

    lean_text = "theorem fuzzy_ok : True := trivial\n".encode("utf-8")
    with tarfile.open(bundle_file, "w:gz") as tf:
        info = tarfile.TarInfo("paper1/lean4/demo.lean")
        info.size = len(lean_text)
        tf.addfile(info, io.BytesIO(lean_text))

    env = GigaLeanRLMEnv(tmp_path, mirror_root=corpus_root)
    fetched = env.fetch_file("ricfulop/fuzzy-null-cone-gravity", "paper1/lean4/demo.lean")
    assert fetched["source"] == "local_lfs_bundle"
    assert fetched["text"].strip() == "theorem fuzzy_ok : True := trivial"


def test_new_vertical_classification_and_inference() -> None:
    from gigalean.classifier import infer_repo_default_domain

    dom, _, _, meth = classify_file(
        {"full_name": "TensorLean/TensorLean", "tier": "systems-hardware-physics", "default_domain": "tensors-ml-gpu"},
        "TensorLean/PTX/FlashAttention.lean",
    )
    assert dom == "tensors-ml-gpu" and meth == "namespace"

    dom, _, _, meth = classify_file(
        {"full_name": "Verilean/sparkle", "tier": "systems-hardware-physics", "default_domain": "hardware-circuits-zk"},
        "Sparkle/Verilog/Adder.lean",
    )
    assert dom == "hardware-circuits-zk" and meth == "namespace"

    dom, _, _, meth = classify_file(
        {"full_name": "QECLean/QECLean", "tier": "systems-hardware-physics", "default_domain": "quantum-computation-info"},
        "QECLean/Stabilizer/SurfaceCode.lean",
    )
    assert dom == "quantum-computation-info" and meth == "namespace"

    assert infer_repo_default_domain("TensorLean/TensorLean", "NVIDIA GPU PTX kernel verification") == "tensors-ml-gpu"
    assert infer_repo_default_domain("Verified-zkEVM/clean", "Lean circuit DSL") == "hardware-circuits-zk"
    assert infer_repo_default_domain("QECLean/QECLean", "Quantum error correction stabilizer codes") == "quantum-computation-info"


def test_project_subject_precedes_ambiguous_tokens_only_in_reviewed_contexts() -> None:
    from gigalean.classifier import DOMAIN_BY_SLUG, MATERIALS, REVIEWED_DOMAINS, infer_repo_default_domain

    for name, rules in REVIEWED_DOMAINS.items():
        for prefix, domain in rules.items():
            assert domain in DOMAIN_BY_SLUG
            assert not prefix or prefix.endswith("/")
            assert classify_file({"full_name": name}, prefix + "Lattice.lean")[0] == domain
    assert infer_repo_default_domain("lamm-mit/multiscale-fracture-lean") == MATERIALS
    assert infer_repo_default_domain("another/lattice-fracture") == MATERIALS
    assert classify_file({"full_name": "lanyonai/IdealMHD"}, "proofs/ideal_mhd_1d.lean")[0] == "theoretical-physics-quantum-gravity"
    assert classify_file({"full_name": "openai/math"}, "lean/OAI/MathematicalPhysics/Elasticity/Basic.lean")[0] == MATERIALS
    for name, path in [
        ("leanprover-community/mathlib4", "Mathlib/Order/Lattice/Basic.lean"),
        ("example/lattice-crypto", "Lattice/Encryption.lean"),
        ("facebookresearch/atlas-lean", "Domains/Economics/Consumer/Elasticity.lean"),
        ("facebookresearch/atlas-lean", "Domains/MaterialsScienceFiction/Example.lean"),
        ("openai/math", "lean/OAI/Combinatorics/Lattice.lean"),
        ("example/demo", "Lectures/Materials.lean"),
    ]:
        assert classify_file({"full_name": name}, path)[0] != MATERIALS


def test_reviewed_prefix_reclassifies_unchanged_sha_once(tmp_path: Path, monkeypatch) -> None:
    from gigalean import crawler
    from gigalean.classifier import MATERIALS, REVIEWED_DOMAINS

    repo = {"full_name": "sample/research", "tier": "community-discovered",
            "proof_assistant": "lean4", "default_domain": "combinatorics"}
    paths = ["Lattice.lean", "Crystals/Lattice.lean"]
    previous = {**repo, **write_repo_shards(tmp_path, repo, paths), "head_sha": "same-sha"}
    monkeypatch.setattr(crawler, "resolve_remote_head_sha", lambda *args, **kwargs: "same-sha")
    monkeypatch.setitem(REVIEWED_DOMAINS, repo["full_name"], {"Crystals/": MATERIALS})

    def scan(record):
        return crawler._scan_and_shard_one(tmp_path, repo, None, (".lean",), record, False, False)

    updated, status = scan(previous)
    assert status == "reclassified"
    assert updated["domain_counts"] == {MATERIALS: 1, "combinatorics": 1}
    assert scan(updated)[1] == "cached_sha_hit"
    monkeypatch.delitem(REVIEWED_DOMAINS, repo["full_name"])
    assert scan(updated)[0]["domain_counts"] == {"combinatorics": 2}


def test_corpus_domain_change_reclassifies_cached_commit(tmp_path: Path, monkeypatch) -> None:
    from gigalean import crawler

    repo = {
        "full_name": "lexifina/lean-us-law",
        "tier": "community-discovered",
        "proof_assistant": "lean4",
        "default_domain": "logic-foundations",
    }
    path = "Logic/Rules.lean"
    previous = {**repo, **write_repo_shards(tmp_path, repo, [path]), "head_sha": "same-sha"}
    monkeypatch.setattr(crawler, "resolve_remote_head_sha", lambda *args, **kwargs: "same-sha")

    updated, status = crawler._scan_and_shard_one(
        tmp_path, {**repo, "default_domain": "law-policy-compliance"}, None, (".lean",), previous, False, False
    )

    assert status == "reclassified"
    assert updated["head_sha"] == previous["head_sha"]
    assert updated["primary_domain"] == "law-policy-compliance"
    assert updated["domain_counts"] == {"law-policy-compliance": 1}


def test_reservoir_parser_submissions_and_trust_filtering(tmp_path: Path) -> None:
    from gigalean.crawler import discover_repos, parse_reservoir_metadata_dir

    res_dir = tmp_path / "reservoir"
    pkg_a = res_dir / "alice" / "gpu_verify"
    pkg_a.mkdir(parents=True)
    write_json(
        pkg_a / "metadata.json",
        {
            "name": "gpu_verify",
            "fullName": "alice/gpu_verify",
            "description": "CUDA kernel PTX verifier in Lean 4",
            "stars": 42,
            "keywords": ["cuda", "ptx"],
            "license": "MIT",
            "sources": [{"type": "git", "host": "github", "fullName": "alice/gpu_verify", "defaultBranch": "main"}],
        },
    )
    pkg_low = res_dir / "bob" / "tiny"
    pkg_low.mkdir(parents=True)
    write_json(
        pkg_low / "metadata.json",
        {
            "name": "tiny",
            "fullName": "bob/tiny",
            "stars": 2,
            "sources": [{"type": "git", "host": "github", "fullName": "bob/tiny", "defaultBranch": "main"}],
        },
    )
    cfgs, meta = parse_reservoir_metadata_dir(
        res_dir,
        {"min_stars": 15, "max_repos": 10, "tier": "community-discovered", "proof_assistant": "lean4"},
    )
    assert len(cfgs) == 1
    assert cfgs[0]["full_name"] == "alice/gpu_verify"
    assert cfgs[0]["default_domain"] == "tensors-ml-gpu"
    assert meta["alice/gpu_verify"]["stargazers_count"] == 42

    # Accepted submission wiring into discover_repos(skip_discovery=True)
    reg = _sample_registry()
    write_json(
        tmp_path / "submissions" / "accepted" / "sub-demo123.json",
        {
            "kind": "repository",
            "submission_id": "sub-demo123",
            "title": "Demo Circuit Library",
            "author": "Tester",
            "full_name": "demo-org/demo-circuits",
            "tier": "community-discovered",
            "domain": "hardware-circuits-zk",
            "proof_assistant": "lean4",
        },
    )
    discovered, _ = discover_repos(reg, repo_root=tmp_path, skip_discovery=True)
    names = {c["full_name"]: c for c in discovered}
    assert "demo-org/demo-circuits" in names
    assert names["demo-org/demo-circuits"]["discovery_source"] == "submission"

    # Trust-level FTS filtering and read_decls sorry/axiom signals
    comm_cfg = names["demo-org/demo-circuits"]
    core_cfg = next(r for r in reg["curated_repos"] if r["full_name"] == "leanprover-community/mathlib4")
    s_comm = write_repo_shards(tmp_path, comm_cfg, ["DemoCircuits/Mux.lean"])
    s_core = write_repo_shards(tmp_path, core_cfg, ["Mathlib/Algebra/MuxCore.lean"])
    records = [
        {
            "full_name": comm_cfg["full_name"],
            "html_url": "https://github.com/demo-org/demo-circuits",
            "tier": "community-discovered",
            "trust_level": "community",
            "discovery_source": "submission",
            "proof_assistant": "lean4",
            "default_domain": "hardware-circuits-zk",
            "primary_domain": "hardware-circuits-zk",
            "default_branch": "main",
            "head_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            **s_comm,
        },
        {
            "full_name": core_cfg["full_name"],
            "html_url": "https://github.com/leanprover-community/mathlib4",
            "tier": "core-foundation",
            "trust_level": "verified_core",
            "discovery_source": "curated",
            "proof_assistant": "lean4",
            "default_domain": "tactics-meta-infrastructure",
            "primary_domain": "algebra",
            "default_branch": "main",
            "head_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            **s_core,
        },
    ]
    summary, _, _ = write_catalog_and_apis(
        tmp_path,
        reg,
        records,
        "2026-12-07T00:00:00Z",
        {"duration_sec": 0.1, "status_counts": {"cloned_fresh": 2}},
        {"megatheorem_decl_files": 0, "megatheorem_corollary_files": 0},
    )
    assert summary["trust_level_counts"]["verified_core"]["repositories"] == 1
    assert summary["trust_level_counts"]["community"]["repositories"] == 1

    build_sqlite_fts(tmp_path, force=True)
    env = GigaLeanRLMEnv(tmp_path)
    all_hits = env.search("Mux")
    verified_hits = env.search("Mux", verified_only=True)
    assert len(all_hits) == 2
    assert len(verified_hits) == 1
    assert verified_hits[0]["repo"] == "leanprover-community/mathlib4"
    assert verified_hits[0]["trust_level"] == "verified_core"

    decls = env.read_decls(
        "demo-org/demo-circuits",
        "DemoCircuits/Mux.lean",
        text="theorem mux_wip : True := by sorry\n",
    )
    assert decls["sorry_count"] == 1
    assert decls["sorry_free"] is False
    assert decls["axiom_free"] is True


def test_byte_capped_shard_splitting(tmp_path: Path, monkeypatch) -> None:
    import gigalean.indexer as indexer
    from gigalean.indexer import _chunk_lines_for_shards, read_shard_paths

    monkeypatch.setattr(indexer, "SHARD_MAX_GZ_BYTES", 2_000)
    monkeypatch.setattr(indexer, "SHARD_MAX_ROWS", 500)

    cfg = {
        "full_name": "demo-org/deep-paths",
        "tier": "curated",
        "proof_assistant": "lean4",
        "default_domain": "number-theory",
    }
    paths = [
        f"DeepLib/Section_{i:03d}/Submodule_{(i * 37) % 97:02d}/VeryLongTheoremIdentifier_{(i * 13) % 997:03d}.lean"
        for i in range(180)
    ]
    info = write_repo_shards(tmp_path, cfg, paths)
    assert len(info["shard_files"]) > 1
    for rel in info["shard_files"]:
        shard_path = tmp_path / rel
        assert "__part" in shard_path.name
        assert shard_path.stat().st_size <= 2_000

    assert read_shard_paths(tmp_path, info["shard_files"]) == sorted(paths)
    direct_chunks = _chunk_lines_for_shards([f"row-{i:04d}-" + ("x" * 60) for i in range(12)], max_rows=3, max_gz_bytes=400)
    assert len(direct_chunks) >= 4
    assert all(len(c) <= 400 for c in direct_chunks)


def test_ref_api_and_github_trees_fallback(monkeypatch) -> None:
    import gigalean.crawler as crawler

    def fake_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs.get("timeout", 25))

    head_sha = "deadbeef" * 5
    seen_calls: list[tuple[str, dict[str, str] | None]] = []

    def fake_gh_api(endpoint: str, query_params: dict[str, str] | None = None, retries: int = 3):
        seen_calls.append((endpoint, query_params))
        if endpoint == "repos/org/huge-repo/git/ref/heads/main":
            return {"object": {"sha": head_sha}}
        if endpoint == f"repos/org/huge-repo/git/trees/{head_sha}":
            if query_params and query_params.get("recursive") == "1":
                return {"truncated": True, "tree": []}
            return {
                "truncated": False,
                "tree": [
                    {"path": "README.md", "type": "blob", "sha": "b0"},
                    {"path": "proofs", "type": "tree", "sha": "sub_proofs"},
                    {"path": "statements", "type": "tree", "sha": "sub_stmts"},
                ],
            }
        if endpoint == "repos/org/huge-repo/git/trees/sub_proofs":
            return {"truncated": False, "tree": [{"path": "A/Thm1.lean", "type": "blob", "sha": "b1"}]}
        if endpoint == "repos/org/huge-repo/git/trees/sub_stmts":
            return {"truncated": False, "tree": [{"path": "B/Stmt1.lean", "type": "blob", "sha": "b2"}]}
        raise AssertionError(f"Unexpected endpoint: {endpoint} ({query_params})")

    monkeypatch.setattr(crawler.subprocess, "run", fake_timeout)
    monkeypatch.setattr(crawler, "gh_api_json", fake_gh_api)

    resolved = crawler.resolve_remote_head_sha("org/huge-repo", "main")
    assert resolved == head_sha

    paths, truncated = crawler.list_repo_paths_via_github_trees("org/huge-repo", head_sha)
    assert truncated is False
    assert paths == ["README.md", "proofs/A/Thm1.lean", "statements/B/Stmt1.lean"]
    assert ("repos/org/huge-repo/git/ref/heads/main", None) in seen_calls


def test_rolling_discovery_placeholders_and_sticky_retention(tmp_path: Path) -> None:
    from datetime import datetime, timezone
    from gigalean.crawler import expand_search_query, load_sticky_discovered_repos

    fixed = datetime(2026, 12, 8, 3, 0, tzinfo=timezone.utc)
    q = expand_search_query(
        "language:Lean created:>={since_days_30} pushed:>={since_days_14}",
        now=fixed,
    )
    assert q == "language:Lean created:>=2026-11-08 pushed:>=2026-11-24"

    (tmp_path / "api").mkdir(parents=True, exist_ok=True)
    (tmp_path / "api" / "repos.json").write_text(
        json.dumps(
            {
                "repositories": [
                    {
                        "full_name": "org/kept-discovered",
                        "auto_discovered": True,
                        "formal_files": 42,
                        "tier": "community-discovered",
                        "proof_assistant": "lean4",
                        "primary_domain": "algebra",
                        "discovery_source": "github_search",
                    },
                    {
                        "full_name": "org/excluded-repo",
                        "auto_discovered": True,
                        "formal_files": 10,
                        "tier": "community-discovered",
                    },
                    {
                        "full_name": "org/empty-repo",
                        "auto_discovered": True,
                        "formal_files": 0,
                        "tier": "community-discovered",
                    },
                    {
                        "full_name": "org/curated-repo",
                        "auto_discovered": False,
                        "formal_files": 100,
                        "tier": "core-foundation",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    retained = load_sticky_discovered_repos(
        tmp_path,
        exclude={"org/excluded-repo"},
        allowed_tiers={"community-discovered", "core-foundation"},
    )
    assert [r["full_name"] for r in retained] == ["org/kept-discovered"]
    assert retained[0]["default_domain"] == "algebra"


def test_generalized_paper_id_extraction() -> None:
    dom, sub, pid, _ = classify_file(
        {"full_name": "lefttosolve2/open-math-agents", "default_domain": "open-conjectures"},
        "proofs/arxiv-1801.01878.lean",
    )
    assert pid == "arXiv:1801.01878"
    assert sub == "arXiv:1801.01878"

    _, _, pid2, _ = classify_file(
        {"full_name": "lefttosolve2/open-math-agents", "default_domain": "open-conjectures"},
        "proofs/Arxiv.0805.3777.cprank_le_of_square_slices.lean",
    )
    assert pid2 == "arXiv:0805.3777"

    _, _, pid3, _ = classify_file(
        {"full_name": "google-deepmind/formal-conjectures", "default_domain": "open-conjectures"},
        "FormalConjectures/Arxiv/0911.2077/Conjecture6_3.lean",
    )
    assert pid3 == "arXiv:0911.2077"

    _, _, pid4, _ = classify_file(
        {"full_name": "isitsolved/journal", "default_domain": "open-conjectures"},
        "papers/iis-2611-00011v3-an-unconditional-prime-race/files/PrimeRace.lean",
    )
    assert pid4 == "journal:iis-2611-00011"

    _, _, pid5, _ = classify_file(
        {
            "full_name": "0thernes/catalytic-register-frontiers",
            "default_domain": "computer-science-verification",
            "description": "Zero-Mathlib Lean 4 results extending Vinciguerra's paper (arXiv:2609.18692)",
        },
        "Catalytic/Main.lean",
    )
    assert pid5 == "arXiv:2609.18692"

    _, _, pid6, _ = classify_file(
        {
            "full_name": "fpvandoorn/carleson",
            "default_domain": "analysis",
            "description": "A formalized proof of Carleson's theorem in Lean",
        },
        "Carleson/Basic.lean",
    )
    assert pid6 == "paper:fpvandoorn/carleson"


def test_dedupe_by_head_sha(tmp_path: Path) -> None:
    import gzip
    from gigalean.crawler import _dedupe_by_head_sha

    dup_shard = tmp_path / "index" / "repos" / "old__repo.jsonl.gz"
    dup_shard.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(dup_shard, "wt", encoding="utf-8") as fh:
        fh.write('{"p":"Main.lean"}\n')
    keep_shard = tmp_path / "index" / "repos" / "new__repo.jsonl.gz"
    with gzip.open(keep_shard, "wt", encoding="utf-8") as fh:
        fh.write('{"p":"Main.lean"}\n')
    disjoint_shard = tmp_path / "index" / "repos" / "other__disjoint.jsonl.gz"
    with gzip.open(disjoint_shard, "wt", encoding="utf-8") as fh:
        fh.write('{"p":"CompletelyDifferent.lean"}\n')

    records = [
        {
            "full_name": "old/repo",
            "head_sha": "fa651dc100000000000000000000000000000000",
            "formal_files": 2817,
            "stars": 100,
            "auto_discovered": True,
            "shard_files": ["index/repos/old__repo.jsonl.gz"],
        },
        {
            "full_name": "new/repo",
            "head_sha": "fa651dc100000000000000000000000000000000",
            "formal_files": 2817,
            "stars": 100,
            "auto_discovered": False,
            "shard_files": ["index/repos/new__repo.jsonl.gz"],
        },
        {
            "full_name": "other/disjoint",
            "head_sha": "fa651dc100000000000000000000000000000000",
            "formal_files": 2817,
            "stars": 5,
            "auto_discovered": True,
            "shard_files": ["index/repos/other__disjoint.jsonl.gz"],
        },
    ]
    counts: dict[str, int] = {}
    kept = _dedupe_by_head_sha(tmp_path, records, counts)
    assert [r["full_name"] for r in kept] == ["new/repo", "other/disjoint"]
    assert counts["filtered_duplicate_sha"] == 1
    assert keep_shard.exists()
    assert disjoint_shard.exists()
    assert not dup_shard.exists()


def test_mit_cba_vbm_registered_and_classified() -> None:
    reg = json.loads((REPO_ROOT / "config" / "registry.json").read_text(encoding="utf-8"))
    vbm_cfg = next(r for r in reg["curated_repos"] if r["full_name"] == "ricfulop/mit-cba-vbm")
    assert vbm_cfg["tier"] == "mit-cba"
    assert vbm_cfg["paper_style"] == "mit-cba-vbm"

    dom, sub, pid, method = classify_file(vbm_cfg, "lean_demos/cba_innovations/CbaFabLabScaling.lean")
    assert dom == "computer-science-verification"
    assert sub == "MIT CBA Innovations"
    assert pid == "mit-cba:vbm-cba-innovations"
    assert method == "namespace"

    dom2, sub2, pid2, _ = classify_file(vbm_cfg, "lean_demos/physics/QuantumEntanglementChsh.lean")
    assert dom2 == "theoretical-physics-quantum-gravity"
    assert sub2 == "VBM Physics Demos"
    assert pid2 == "mit-cba:vbm-physics"

    dom3, sub3, pid3, _ = classify_file(vbm_cfg, "inference/v10/lean_v8/VbmV8/Kernel.lean")
    assert dom3 == "ai-provers-benchmarks"
    assert sub3 == "VBM v10 Lean Kernel Daemon"
    assert pid3 == "mit-cba:vbm-kernel-v10"









