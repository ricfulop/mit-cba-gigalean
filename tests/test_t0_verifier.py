"""Tests for Phase 4 GigaLean T0 turbo-lean kernel verifier & ASGI submission receipt routes."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import pytest

from gigalean.submissions import get_submission, get_submission_receipt, save_submission
from gigalean.t0_verifier import (
    DEFAULT_LEAN_TOOLCHAIN,
    find_turbo_lean_binary,
    read_verifier_status,
    verify_submission_by_id,
)


def test_submission_defaults_to_lean_4_37_1_and_enqueues_t0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sub_dir = tmp_path / "submissions" / "pending"
    state_dir = tmp_path / "t0-verifier"
    monkeypatch.setenv("GIGALEAN_SUBMISSIONS_DIR", str(sub_dir))
    monkeypatch.setenv("GIGALEAN_T0_STATE_DIR", str(state_dir))

    ok, errors, rec = save_submission(
        tmp_path,
        {
            "kind": "proof_snippet",
            "title": "Nat add_comm check",
            "author": "Test Researcher",
            "lean_code": "theorem nat_add_comm_gl (a b : Nat) : a + b = b + a := Nat.add_comm a b\n",
        },
    )
    assert ok, errors
    assert rec["lean_toolchain"] == DEFAULT_LEAN_TOOLCHAIN
    assert rec["verification_tier"] == "static_checked"
    assert rec["t0_verification"]["status"] == "queued"
    assert (state_dir / "queue" / f"{rec['submission_id']}.json").is_file()
    loaded = get_submission(tmp_path, rec["submission_id"])
    assert loaded is not None
    assert loaded["submission_id"] == rec["submission_id"]


@pytest.mark.skipif(not find_turbo_lean_binary(), reason="turbo-lean not installed")
def test_t0_verifier_verifies_valid_and_rejects_sorry_and_vacuous(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sub_dir = tmp_path / "submissions" / "pending"
    state_dir = tmp_path / "t0-verifier"
    monkeypatch.setenv("GIGALEAN_SUBMISSIONS_DIR", str(sub_dir))
    monkeypatch.setenv("GIGALEAN_T0_STATE_DIR", str(state_dir))

    # 1. Valid Lean 4.37.1 proof -> T0 kernel verified + signed Ed25519 receipt
    ok, errors, rec = save_submission(
        tmp_path,
        {
            "kind": "proof_snippet",
            "title": "Valid Add Assoc",
            "author": "GigaLean Test",
            "lean_code": "theorem valid_assoc (a b c : Nat) : (a + b) + c = a + (b + c) := by omega\n",
        },
    )
    assert ok, errors
    sid = rec["submission_id"]
    updated = verify_submission_by_id(sid, sub_dir, state_dir, require_sandbox=False)
    assert updated is not None
    assert updated["verification_tier"] == "t0_kernel_verified", updated
    assert updated["status"] == "t0_verified"
    assert updated["t0_verification"]["verified"] is True
    assert updated["t0_verification"]["receipt_verified"] is True
    assert updated["t0_verification"]["ed25519_pubkey"]
    receipt = get_submission_receipt(tmp_path, sid)
    assert receipt is not None
    assert receipt.get("ed25519_signature")
    assert receipt.get("receipt_blake3")

    # 2. Sorry proof -> rejected
    ok2, _, rec2 = save_submission(
        tmp_path,
        {
            "kind": "proof_snippet",
            "title": "Sorry Attack",
            "author": "GigaLean Test",
            "lean_code": "theorem bad_sorry_gl (a b : Nat) : a + b = b + a := by sorry\n",
        },
    )
    assert ok2
    upd2 = verify_submission_by_id(rec2["submission_id"], sub_dir, state_dir, require_sandbox=False)
    assert upd2 is not None
    assert upd2["verification_tier"] == "t0_rejected"
    assert upd2["t0_verification"]["verified"] is False

    # 3. Vacuous precondition -> rejected at audit-spec stage
    ok3, _, rec3 = save_submission(
        tmp_path,
        {
            "kind": "proof_snippet",
            "title": "Vacuous Attack",
            "author": "GigaLean Test",
            "lean_code": "theorem bad_vac_gl (n : Nat) (h : n < 0) : n = 7 := by omega\n",
        },
    )
    assert ok3
    upd3 = verify_submission_by_id(rec3["submission_id"], sub_dir, state_dir, require_sandbox=False)
    assert upd3 is not None
    assert upd3["verification_tier"] == "t0_rejected"
    assert upd3["t0_verification"]["stage"] == "audit_spec"

    # 4. Status reflects cached pubkey
    st = read_verifier_status(state_dir)
    assert st["ed25519_pubkey"] == updated["t0_verification"]["ed25519_pubkey"]


@pytest.mark.skipif(not find_turbo_lean_binary(), reason="turbo-lean not installed")
def test_asgi_verifier_status_and_submission_receipt_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gigalean.asgi_app import create_asgi_app

    async def _call_asgi(asgi_app, method: str, path: str):
        sent = []
        delivered = False

        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": b"", "more_body": False}
            return {"type": "http.disconnect"}

        async def send(msg):
            sent.append(msg)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "https",
            "path": path,
            "query_string": b"",
            "headers": [],
        }
        await asgi_app(scope, receive, send)
        start = next(m for m in sent if m["type"] == "http.response.start")
        payload = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return int(start["status"]), {}, payload

    repo_root = Path(__file__).resolve().parent.parent
    sub_dir = tmp_path / "submissions" / "pending"
    state_dir = tmp_path / "t0-verifier"
    monkeypatch.setenv("GIGALEAN_SUBMISSIONS_DIR", str(sub_dir))
    monkeypatch.setenv("GIGALEAN_T0_STATE_DIR", str(state_dir))

    ok, errors, rec = save_submission(
        repo_root,
        {
            "kind": "proof_snippet",
            "title": "ASGI Receipt Route Test",
            "author": "GigaLean Test",
            "lean_code": "theorem asgi_add_zero (n : Nat) : n + 0 = n := Nat.add_zero n\n",
        },
    )
    assert ok, errors
    sid = rec["submission_id"]
    upd = verify_submission_by_id(sid, sub_dir, state_dir, require_sandbox=False)
    assert upd is not None and upd["verification_tier"] == "t0_kernel_verified"

    app = create_asgi_app(repo_root)
    st_code, _, st_body = asyncio.run(_call_asgi(app, "GET", "/api/v1/verifier/status"))
    assert st_code == 200
    st_json = json.loads(st_body)
    assert st_json["lean_toolchain"] == DEFAULT_LEAN_TOOLCHAIN
    assert st_json["ed25519_pubkey"]

    sub_code, _, sub_body = asyncio.run(_call_asgi(app, "GET", f"/api/v1/submissions/{sid}"))
    assert sub_code == 200
    sub_json = json.loads(sub_body)
    assert sub_json["submission"]["verification_tier"] == "t0_kernel_verified"

    rec_code, _, rec_body = asyncio.run(_call_asgi(app, "GET", f"/api/v1/submissions/{sid}/receipt"))
    assert rec_code == 200
    rec_json = json.loads(rec_body)
    assert rec_json["submission_id"] == sid
    assert rec_json["receipt"]["ed25519_signature"]
