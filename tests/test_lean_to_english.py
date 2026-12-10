"""Unit tests for deterministic Lean 4 -> English reader, MCP tool, and REST endpoint."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from gigalean.asgi_app import TieredRateLimiter, create_asgi_app
from gigalean.lean_to_english import translate_declarations, translate_lean
from gigalean.mcp_server import GigaLeanMCPCore, MCP_TOOLS

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_translate_canonical_examples_est_and_ste() -> None:
    r1 = translate_lean(
        "theorem equality_symmetry {α : Type} {a b : α} (h : a = b) : b = a := by\n  exact h.symm",
        register="est",
    )
    assert r1["ok"] is True
    assert r1["name"] == "equality_symmetry"
    assert r1["kind"] == "theorem"
    assert "Assume (‹a› equals ‹b›) (named h)." in r1["english"]
    assert "Then ‹b› equals ‹a›." in r1["english"]

    r_ste = translate_lean(
        "theorem equality_symmetry {α : Type} {a b : α} (h : a = b) : b = a := by exact h.symm",
        register="ste",
    )
    assert r_ste["ok"] is True
    assert "\n" in r_ste["english"]

    r_quant = translate_lean("theorem positive_step : ∀ n : ℕ, n > 0 → n + 1 > 1 := by omega")
    assert r_quant["ok"] is True
    assert "For every n in natural numbers" in r_quant["english"]
    assert "if (‹n› is greater than ‹0›), then (‹n + 1› is greater than ‹1›)" in r_quant["english"]

    r_prime = translate_lean("theorem prime_two : Nat.Prime 2 := by decide")
    assert r_prime["ok"] is True
    assert "‹2› is a prime natural number." in r_prime["english"]

    r_def = translate_lean(
        "def leftTooth (q a : ℕ) : ℂ :=\n  Complex.exp (Complex.I * Real.pi * (a : ℂ) * ((q - 1 : ℕ) : ℂ) / (q : ℂ))"
    )
    assert r_def["ok"] is True
    assert r_def["kind"] == "def"
    assert "Define leftTooth(q, a) with result in complex numbers." in r_def["english"]
    assert "the complex exponential of" in r_def["english"]
    assert "the imaginary unit i" in r_def["english"]

    r_mega = translate_lean(
        "@[megatheorem]\naxiom spectral_gap_positive (n : ℕ) (h : n > 1) : ∀ ε : ℝ, ε > 0 → ∃ N : ℕ, N ≥ n"
    )
    assert r_mega["ok"] is True
    assert r_mega["kind"] == "axiom"
    assert any("Declared as axiom" in n for n in r_mega["notes"])


def test_translate_proposition_mode_and_errors() -> None:
    ok = translate_lean("∀ n : ℕ, n + 0 = n", mode="proposition")
    assert ok["ok"] is True
    assert "For every n in natural numbers" in ok["english"]

    bad = translate_lean("theorem foo : True := trivial", mode="proposition")
    assert bad["ok"] is False

    bad_delim = translate_lean("theorem foo (n : ℕ : n = n")
    assert bad_delim["ok"] is False


def test_translate_declarations_batch() -> None:
    decls = [
        {"kind": "theorem", "name": "t1", "line": 10, "signature": "theorem t1 (n : ℕ) : n + 0 = n := by ..."},
        {"kind": "lemma", "name": "t2", "line": 20, "signature": "lemma t2 (P Q : Prop) : P ∧ Q ↔ Q ∧ P := by ..."},
        {"kind": "structure", "name": "IgnoredStruct", "line": 30, "signature": "structure IgnoredStruct"},
    ]
    res = translate_declarations(decls, register="est")
    assert res["ok"] is True
    assert res["count"] == 2
    assert res["translated_ok"] == 2
    assert res["declarations"][0]["name"] == "t1"
    assert "natural numbers" in res["declarations"][0]["english"]


def test_mcp_tool_and_asgi_translate_endpoint() -> None:
    tool_names = {t["name"] for t in MCP_TOOLS}
    assert "gigalean_lean_to_english" in tool_names

    core = GigaLeanMCPCore(REPO_ROOT)
    mcp_res = core.call_tool(
        "gigalean_lean_to_english",
        {"source": "theorem witness_three : ∃ n : ℕ, n = 3 := by exact ⟨3, rfl⟩", "register": "est"},
    )
    assert mcp_res["ok"] is True
    assert "There exists n in natural numbers" in mcp_res["english"]

    # Rate-limiter keeps POST /api/v1/translate on the generous read tier (not strict write tier).
    assert TieredRateLimiter.classify_tier("POST", "/api/v1/translate") == "read"

    app = create_asgi_app(REPO_ROOT)

    async def _call(method: str, path: str, body: bytes = b"", qs: bytes = b"") -> tuple[int, dict]:
        sent = False
        status_code = 0
        chunks: list[bytes] = []

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            nonlocal status_code
            if msg["type"] == "http.response.start":
                status_code = msg["status"]
            elif msg["type"] == "http.response.body":
                chunks.append(msg.get("body", b""))

        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "query_string": qs,
            "headers": [(b"content-type", b"application/json")],
            "client": ("127.0.0.1", 55555),
        }
        await app(scope, receive, send)
        return status_code, json.loads(b"".join(chunks).decode("utf-8"))

    st, doc = asyncio.run(
        _call(
            "POST",
            "/api/v1/translate",
            json.dumps({"source": "theorem prime_two : Nat.Prime 2 := by decide", "register": "ste"}).encode("utf-8"),
        )
    )
    assert st == 200
    assert doc["ok"] is True
    assert "prime natural number" in doc["english"]
