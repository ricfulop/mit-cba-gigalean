"""Tests for Milestone 4: RFC 8032 Ed25519 receipts, Lane 2 kernel bwrap verification,
symlink Mathlib pool seeding, manifest-less synthesis, safe prefetch & ../ path materialization,
Hygiene Gate parsing, and Spot fleet overlap guard.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.ed25519 import (
    GIGALEAN_SIGNATURE_ALG,
    ed25519_pubkey_from_seed,
    ed25519_sign,
    ed25519_verify,
    sign_gigalean_receipt,
    verify_gigalean_receipt_signature,
)
from gigalean.t0_corpus import (
    _parse_hygiene_failed_files,
    _should_fallback_to_lane2,
    init_t0_receipts_db,
    is_turbo_lean_compatible_toolchain,
    make_pool_key,
    query_cone_receipt,
    upsert_base_pool,
    verify_lake_project_t0,
    verify_receipt_signature_cli,
)
from gigalean.t0_pools import (
    find_ready_pool_for_toolchain,
    pool_dir_for_key,
    prefetch_manifest_packages,
    seed_workspace_from_pool,
    synthesize_mathlib_manifest,
)
from gigalean.t0_verifier import discover_installed_toolchains
from gigalean.t3_audit import audit_repo_directory, init_t3_audit_db, upsert_repo_t3_audit
import scripts.gcp_t0_spot_fleet as fleet


def _write(base: Path, rel: str, content: str) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def test_ed25519_rfc8032_vector_and_receipt_signing() -> None:
    # RFC 8032 Section 7.1 TEST 1 (empty message)
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    exp_pub = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    exp_sig = (
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    pub = ed25519_pubkey_from_seed(seed)
    assert pub.hex() == exp_pub
    sig = ed25519_sign(seed, b"")
    assert sig.hex() == exp_sig
    assert ed25519_verify(pub, b"", sig) is True
    assert ed25519_verify(pub, b"x", sig) is False

    # Canonical receipt signing + tamper detection
    signed = sign_gigalean_receipt(
        {
            "schema_version": "gigalean-t0-kernel-v1",
            "lean_toolchain": "leanprover/lean4:v4.37.0",
            "forbidden_constructs_found": 0,
            "allowed_axioms": ["Classical.choice", "Quot.sound", "propext"],
            "per_file_interfaces": {"Demo/A.lean": "sha256:" + "1" * 64},
        },
        seed.hex(),
    )
    assert signed["signature_alg"] == GIGALEAN_SIGNATURE_ALG
    assert signed["ed25519_pubkey"] == exp_pub
    ok, err = verify_gigalean_receipt_signature(signed, expected_pubkey=exp_pub)
    assert ok is True, err
    ok_cli, err_cli = verify_receipt_signature_cli(signed, expected_pubkey=exp_pub)
    assert ok_cli is True, err_cli

    # Tampering any signed field fails closed
    tampered = dict(signed)
    tampered["allowed_axioms"] = ["propext"]
    ok_t, _ = verify_gigalean_receipt_signature(tampered)
    assert ok_t is False

    # Wrong expected_pubkey fails closed
    ok_pk, _ = verify_gigalean_receipt_signature(signed, expected_pubkey="0" * 64)
    assert ok_pk is False

    # Corrupted signature fails closed
    bad_sig = dict(signed)
    bad_sig["ed25519_signature"] = ("0" if signed["ed25519_signature"][0] != "0" else "1") + signed["ed25519_signature"][1:]
    ok_bs, _ = verify_gigalean_receipt_signature(bad_sig)
    assert ok_bs is False


def test_asgi_verifies_gigalean_ed25519_receipts_without_turbo_lean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gigalean.asgi_app import create_asgi_app
    import gigalean.asgi_app as asgi_mod
    import gigalean.t0_corpus as corpus_mod

    repo_dir = tmp_path / "mini_m4"
    _write(repo_dir, "lean-toolchain", "leanprover/lean4:v4.38.0-rc2\n")
    _write(repo_dir, "lakefile.toml", 'name = "m4"\n[[lean_lib]]\nname = "M4"\n')
    _write(repo_dir, "M4/A.lean", "theorem a : 1 = 1 := rfl\n")

    t3_db = tmp_path / "gigalean_t3_audit.db"
    t0_db = tmp_path / "gigalean_t0_receipts.db"
    init_t3_audit_db(t3_db)
    rep = audit_repo_directory(repo_dir, full_name="demo/m4", head_sha="a" * 40)
    upsert_repo_t3_audit(t3_db, rep)
    init_t0_receipts_db(t0_db)

    monkeypatch.setenv("GIGALEAN_T3_DB", str(t3_db))
    monkeypatch.setenv("GIGALEAN_T0_RECEIPTS_DB", str(t0_db))
    monkeypatch.setenv("GIGALEAN_T0_WORKER_KEYS", "m4-secret-key")
    monkeypatch.setenv("GIGALEAN_T0_VERIFY_SIGNATURES", "1")
    monkeypatch.setattr(asgi_mod, "find_turbo_lean_binary", lambda: None)
    monkeypatch.setattr(corpus_mod, "find_turbo_lean_binary", lambda: None)

    mock_root = tmp_path / "mock_root"
    _write(mock_root, "api/summary.json", json.dumps({"lean4_total_files": 1, "repository_count": 1}))
    _write(mock_root, "api/domains.json", json.dumps({"domains": []}))
    _write(mock_root, "api/repos.json", json.dumps({"repositories": []}))
    _write(mock_root, "index/manifest.json", json.dumps({"repositories": [], "domains": {}}))
    _write(mock_root, "index/domains.json", json.dumps({"domains": []}))
    app = create_asgi_app(mock_root)

    async def _post_receipts(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        body = json.dumps(payload).encode("utf-8")
        sent: list[dict[str, Any]] = []
        delivered = False

        async def receive() -> dict[str, Any]:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(msg: dict[str, Any]) -> None:
            sent.append(msg)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": "/api/v1/t0/receipts",
            "query_string": b"",
            "headers": [(b"x-gigalean-key", b"m4-secret-key"), (b"content-type", b"application/json")],
        }
        await app(scope, receive, send)
        start = next(m for m in sent if m["type"] == "http.response.start")
        raw = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return int(start["status"]), json.loads(raw)

    seed_hex = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
    good_rcpt = sign_gigalean_receipt(
        {
            "schema_version": "gigalean-t0-kernel-v1",
            "lean_toolchain": "leanprover/lean4:v4.38.0-rc2",
            "kernel_engine": "lean4-kernel-bwrap",
            "forbidden_constructs_found": 0,
            "allowed_axioms": ["Classical.choice", "Quot.sound", "propext"],
            "per_file_interfaces": {"M4/A.lean": "sha256:" + "e" * 64},
        },
        seed_hex,
    )
    bad_rcpt = dict(good_rcpt)
    bad_rcpt["lean_toolchain"] = "leanprover/lean4:v4.0.0"  # tampered after signing

    st, doc = asyncio.run(
        _post_receipts(
            {
                "receipts": [
                    {
                        "cone_sha256": rep["files"][0]["cone_sha256"],
                        "source_sha256": rep["files"][0]["source_sha256"],
                        "lean_toolchain": "leanprover/lean4:v4.38.0-rc2",
                        "lane": "lane2_kernel_bwrap",
                        "receipt": good_rcpt,
                        "provenance": {"repo": "demo/m4", "path": "M4/A.lean", "head_sha": "a" * 40},
                    },
                    {
                        "cone_sha256": "7" * 64,
                        "source_sha256": "6" * 64,
                        "lean_toolchain": "leanprover/lean4:v4.38.0-rc2",
                        "receipt": bad_rcpt,
                    },
                ]
            }
        )
    )
    assert st == 200
    assert doc["accepted"] == 1
    assert doc["rejected"] == 1
    assert doc["signature_verified"] is True

    stored = query_cone_receipt(t0_db, rep["files"][0]["cone_sha256"])
    assert stored is not None
    assert stored["verified"] is True
    assert stored["lane"] == "lane2_kernel_bwrap"


def test_symlink_pool_seeding_and_manifest_synthesis(tmp_path: Path) -> None:
    pools_dir = tmp_path / "pools"
    t0_db = tmp_path / "t0.db"
    init_t0_receipts_db(t0_db)

    tc = "leanprover/lean4:v4.37.0"
    mrev = "b19a33db33790000000000000000000000000000"
    pk = make_pool_key(tc, mrev)
    pdir = pool_dir_for_key(pools_dir, pk)

    _write(pdir, ".lake/build/lib/lean/Mathlib.olean", "mathlib-olean")
    _write(pdir, ".git/config", "[remote \"origin\"]\n\turl = https://github.com/leanprover-community/mathlib4\n")
    _write(pdir, ".git/HEAD", f"{mrev}\n")
    _write(pdir, ".lake/packages/batteries/Batteries.olean", "batt-olean")
    _write(pdir, ".lake/packages/proofwidgets/widget/package-lock.json", "{}\n")
    _write(
        pdir,
        "lake-manifest.json",
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {"name": "batteries", "type": "git", "url": "https://github.com/leanprover-community/batteries", "rev": "1" * 40}
                ],
            }
        ),
    )

    upsert_base_pool(
        t0_db,
        {
            "pool_key": pk,
            "lean_toolchain": tc,
            "mathlib_rev": mrev,
            "pool_dir": str(pdir),
            "status": "ready",
            "olean_count": 100,
            "size_bytes": 1024,
            "warmed_at_utc": "2026-06-01T00:00:00Z",
            "last_used_at_utc": "2026-06-01T00:00:00Z",
        },
    )

    match = find_ready_pool_for_toolchain(t0_db, pools_dir, lean_toolchain=tc)
    assert match == (pdir, mrev)

    proj = tmp_path / "manifestless_proj"
    proj.mkdir()
    stats = seed_workspace_from_pool(pdir, proj, mode="symlink")
    assert stats["symlinked"] >= 2
    mathlib_dir = proj / ".lake" / "packages" / "mathlib"
    assert (mathlib_dir / ".lake").is_dir() and not (mathlib_dir / ".lake").is_symlink()
    assert (mathlib_dir / ".lake" / "build").is_symlink()
    # Writable `.lake/config` shim lets Lean 4.27+ Lake cache compiled package configs without EROFS
    ws_lake_cfg = mathlib_dir / ".lake" / "config" / "mathlib"
    ws_lake_cfg.write_bytes(b"compiled-lake-cfg")
    assert not (pdir / ".lake" / "config" / "mathlib").exists()
    assert (proj / ".lake" / "packages" / "batteries" / "Batteries.olean").is_symlink()
    # Writable `.git/config` copy lets Lake rewrite remote URL without mutating the read-only pool
    ws_git_cfg = mathlib_dir / ".git" / "config"
    assert ws_git_cfg.is_file() and not ws_git_cfg.is_symlink()
    ws_git_cfg.write_text("[remote \"origin\"]\n\turl = https://github.com/leanprover-community/mathlib4.git\n", encoding="utf-8")
    assert "mathlib4.git" not in (pdir / ".git" / "config").read_text(encoding="utf-8")
    pw = proj / ".lake" / "packages" / "proofwidgets"
    assert pw.is_dir() and not pw.is_symlink()
    # Writable proofwidgets copy can accept new hash files without touching the pool
    (pw / "widget" / "package-lock.json.hash").write_text("ok\n", encoding="utf-8")
    assert not (pdir / ".lake" / "packages" / "proofwidgets" / "widget" / "package-lock.json.hash").exists()

    assert synthesize_mathlib_manifest(pdir, proj, mathlib_rev=mrev) is True
    syn = json.loads((proj / "lake-manifest.json").read_text(encoding="utf-8"))
    names = {p["name"] for p in syn["packages"]}
    assert "mathlib" in names and "batteries" in names
    # Does not clobber existing manifest
    assert synthesize_mathlib_manifest(pdir, proj, mathlib_rev="deadbeef") is False


def test_prefetch_materializes_safe_parent_paths_and_blocks_escapes(tmp_path: Path) -> None:
    outside = tmp_path / "outside_secret"
    _write(outside, "Secret.lean", "-- secret\n")

    repo = tmp_path / "monorepo"
    _write(repo, "core/Core.lean", "theorem c : True := trivial\n")
    _write(repo, "core/lakefile.toml", 'name = "core"\n')

    sub = repo / "subproj"
    _write(
        sub,
        "lake-manifest.json",
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [
                    {"name": "core", "type": "path", "dir": "../core"},
                    {"name": "escape", "type": "path", "dir": "../../outside_secret"},
                ],
            }
        ),
    )
    _write(sub, "lakefile.toml", 'name = "sub"\n[[require]]\nname = "core"\npath = "../core"\n')
    _write(sub, "lakefile.lean", 'import Lake\nrequire core from "../core"\n')

    summary = prefetch_manifest_packages(sub, repo, pkg_cache_dir=tmp_path / "pkgcache")
    assert summary["materialized_path"] == 1
    assert summary["skipped"] >= 1
    assert (sub / ".lake" / "packages" / "core" / "Core.lean").is_file()
    assert not (sub / ".lake" / "packages" / "escape").exists()

    rewritten_manifest = json.loads((sub / "lake-manifest.json").read_text(encoding="utf-8"))
    core_entry = next(p for p in rewritten_manifest["packages"] if p["name"] == "core")
    assert core_entry["dir"] == ".lake/packages/core"
    assert '".lake/packages/core"' in (sub / "lakefile.toml").read_text(encoding="utf-8")
    assert '".lake/packages/core"' in (sub / "lakefile.lean").read_text(encoding="utf-8")


def test_routing_helpers_hygiene_parser_and_lane2_fallback() -> None:
    assert is_turbo_lean_compatible_toolchain("leanprover/lean4:v4.31.0") is True
    assert is_turbo_lean_compatible_toolchain("leanprover/lean4:v4.37.1") is True
    assert is_turbo_lean_compatible_toolchain("leanprover/lean4:v4.30.0") is False
    assert is_turbo_lean_compatible_toolchain("leanprover/lean4:v4.19.0") is False
    assert is_turbo_lean_compatible_toolchain("leanprover/lean4:v4.38.0-rc2") is False

    hyg_err = 'CI Hygiene & Axiom Gate FAILED on 2 files: [("Lib/Bad1.lean", ["sorry"]), ("Lib/Bad2.lean", ["axiom"])]'
    assert _parse_hygiene_failed_files(hyg_err) == ["Lib/Bad1.lean", "Lib/Bad2.lean"]
    assert _should_fallback_to_lane2(hyg_err) is False

    assert _should_fallback_to_lane2("CI static Lake config validation failed: precompileModules = true") is True
    assert _should_fallback_to_lane2("Error: CI static module DAG validation failed") is True
    assert _should_fallback_to_lane2("Error: Unresolved non-toolchain import `Pbt` in untrusted verification") is True
    assert _should_fallback_to_lane2("Error: Untrusted import-digest header parse failed (fail-closed)") is True
    assert _should_fallback_to_lane2("failed to load Init.olean: <unsupported .olean format v5>") is True
    assert _should_fallback_to_lane2("Soundness hygiene violation: custom syntax delimiter token") is True
    assert _should_fallback_to_lane2("regular type mismatch error") is False


def test_spot_fleet_overlap_guard_skips_when_active_vms_exist(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(fleet, "_check_gcloud_auth", lambda project: (True, ""))
    monkeypatch.setattr(
        fleet,
        "_list_active_spot_vms",
        lambda project, running_only=True: (
            [{"name": "gigalean-t0-spot-bf2-s00", "zone": "us-east4-a", "status": "RUNNING"}],
            "",
        ),
    )
    run_calls: list[list[str]] = []
    monkeypatch.setattr(fleet.subprocess, "run", lambda args, **kw: run_calls.append(list(args)))

    rc = fleet.main(
        [
            "launch",
            "--project",
            "yoloneer",
            "--api-url",
            "https://api.gigalean.org",
            "--turbo-lean-gcs",
            "gs://yoloneer-gigalean-t0/bin/turbo-lean",
            "--count",
            "1",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["launched"] == 0
    assert out["skipped_reason"] == "active_fleet_running"
    assert [v["name"] for v in out["active_spot_vms"]] == ["gigalean-t0-spot-bf2-s00"]
    assert run_calls == []

    # --force bypasses overlap guard (dry-run verifies plan generated)
    rc_force = fleet.main(
        [
            "launch",
            "--project",
            "yoloneer",
            "--api-url",
            "https://api.gigalean.org",
            "--turbo-lean-gcs",
            "gs://yoloneer-gigalean-t0/bin/turbo-lean",
            "--force",
            "--dry-run",
            "--count",
            "1",
        ]
    )
    assert rc_force == 0
    out_f = json.loads(capsys.readouterr().out)
    assert out_f["dry_run"] is True
    assert len(out_f["instances"]) == 1


def test_live_lane2_kernel_verify_clean_and_reject_unsound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = discover_installed_toolchains()
    if not installed:
        pytest.skip("No elan Lean 4 toolchains installed locally")
    tc = installed[-1]

    import gigalean.t0_corpus as corpus_mod

    # Force Lane 2 even when turbo-lean is installed locally
    monkeypatch.setattr(corpus_mod, "find_turbo_lean_binary", lambda: None)

    proj = tmp_path / "l2_proj"
    _write(proj, "lean-toolchain", f"{tc}\n")
    _write(proj, "lakefile.toml", 'name = "l2test"\n[[lean_lib]]\nname = "L2Test"\n')
    _write(
        proj,
        "L2Test/Clean.lean",
        "theorem clean_add (n : Nat) : n + 0 = n := Nat.add_zero n\n"
        "theorem clean_choice (h : Exists (fun x : Nat => x = 0)) : Classical.choose h = 0 := Classical.choose_spec h\n",
    )
    _write(proj, "L2Test/AggClean.lean", "import L2Test.Clean\n")
    _write(
        proj,
        "L2Test/SneakyBad.lean",
        "axiom bogus_ax : False\n"
        "theorem bad_from_ax : False := bogus_ax\n"
        "unsafe def bad_u : Nat := 0\n",
    )
    _write(proj, "L2Test/AggBad.lean", "import L2Test.SneakyBad\n")
    # Plant a forged repo-committed .olean to verify Lane 2 wipes `.lake/build` before building
    forged = _write(proj, ".lake/build/lib/lean/L2Test/Clean.olean", "FORGED_OLEAN_BYTES")

    rep = audit_repo_directory(proj, full_name="live/l2sound", head_sha="b" * 40)
    # Force all 4 files to appear t0_eligible so we prove Lane 2's kernel audit itself catches
    # `SneakyBad` (bogus_ax + unsafe) and transitively rejects `AggBad` (0-decl aggregator)!
    for f in rep["files"]:
        f["t0_eligible"] = True

    t0_db = tmp_path / "l2_t0.db"
    state_dir = tmp_path / "state"
    res = verify_lake_project_t0(
        proj,
        full_name="live/l2sound",
        project_root="",
        head_sha="b" * 40,
        t0_db_path=t0_db,
        state_dir=state_dir,
        audit_report=rep,
        require_sandbox=False,
        timeout_s=120.0,
    )
    assert res["ok"] is True, res
    assert res["lane"] == "lane2_kernel_bwrap"
    assert res["files_verified"] == 2
    assert res["files_rejected"] == 2
    assert not (proj / "_gigalean_t0_audit.lean").exists()
    # Forged .olean bytes must have been replaced by a real Lean 4 .olean
    assert forged.read_bytes() != b"FORGED_OLEAN_BYTES"

    by_path = {f["path"]: query_cone_receipt(t0_db, f["cone_sha256"]) for f in rep["files"]}
    assert by_path["L2Test/Clean.lean"]["verified"] is True
    assert by_path["L2Test/Clean.lean"]["receipt"]["signature_alg"] == GIGALEAN_SIGNATURE_ALG
    assert by_path["L2Test/AggClean.lean"]["verified"] is True
    assert by_path["L2Test/SneakyBad.lean"]["status"] == "t0_rejected"
    assert by_path["L2Test/AggBad.lean"]["status"] == "t0_rejected"
