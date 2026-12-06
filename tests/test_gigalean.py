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


