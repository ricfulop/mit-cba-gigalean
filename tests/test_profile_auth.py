"""Offline profile access tests using a temporary ASGI app and profile store."""

import asyncio
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from gigalean import profiles
from gigalean.asgi_app import create_asgi_app


@pytest.fixture
def api(tmp_path, monkeypatch):
    db = tmp_path / "profiles.db"
    monkeypatch.setenv("GIGALEAN_PROFILES_DB", str(db))
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")
    (tmp_path / "index").mkdir()
    (tmp_path / "index/manifest.json").write_text("{}")
    app = create_asgi_app(tmp_path)
    return app, profiles.GigaLeanProfileStore(tmp_path, db)


def call(app, path, body=None, *, token="", method="POST", status=200, query="", extra=()):
    messages = []

    async def receive():
        return {"type": "http.request", "body": json.dumps(body or {}).encode()}

    async def send(message):
        messages.append(message)

    headers = [(b"content-type", b"application/json"), *extra]
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    scope = {
        "type": "http", "method": method, "path": path if path.startswith("/") else "/api/v1/" + path,
        "query_string": query.encode(), "headers": headers,
    }
    asyncio.run(app(scope, receive, send))
    start, payload = messages
    if isinstance(status, tuple):
        assert start["status"] in status
    else:
        assert start["status"] == status
    assert dict(start["headers"])[b"cache-control"] == b"no-store"
    return json.loads(payload["body"])


def claim(app, handle):
    return call(app, "profiles", {"handle": handle, "auto_enrich": False}, status=201)["session_token"]


def test_key_login_rotation_logout_and_expiry(api, tmp_path):
    app, store = api
    owner = claim(app, "ada")
    before = call(app, "auth/me", method="GET", token=owner)
    assert before["can_create_login_key"] and not before["has_login_key"]
    key = call(app, "auth/key", token=owner)
    assert key["handle"] == "ada"
    credentials = {"handle": "@ada", "login_key": key["login_key"]}
    with sqlite3.connect(store.db_path) as conn:
        saved, = conn.execute("SELECT key_hash FROM login_keys").fetchone()
        assert saved == hashlib.sha256(credentials["login_key"].encode()).hexdigest()
    call(app, "auth/login", {**credentials, "handle": "grace"}, status=401)
    call(app, "auth/login", {**credentials, "login_key": "glk_" + "x" * 43}, status=401)
    call(app, "auth/login", {"handle": "ada"}, status=401)
    call(app, "auth/key", status=401)
    call(app, "/profiles.db", method="GET", status=404)

    restarted = create_asgi_app(tmp_path)
    second = call(restarted, "auth/login", credentials)["session_token"]
    assert second != owner
    me = call(app, "auth/me", method="GET", token=second)
    assert me["authenticated"] and me["has_login_key"] and me["can_create_login_key"]
    assert key["login_key"] not in json.dumps(me)
    replacement = call(restarted, "auth/key", token=owner)
    assert replacement["login_key"] != credentials["login_key"]
    call(app, "auth/login", credentials, status=401)
    call(app, "auth/me", token=second, method="GET", status=401)
    call(app, "auth/key", token=second, status=401)
    third = call(app, "auth/login", replacement)["session_token"]
    for _ in range(2):
        call(app, "auth/logout", token=owner)
    call(app, "auth/me", token=owner, method="GET", status=401)
    assert call(app, "auth/me", token=third, method="GET")["profile"]["handle"] == "ada"
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("UPDATE sessions SET expires_at='2000-01-01T00:00:00Z'")
    call(app, "auth/key", token=third, status=401)
    call(app, "profiles", {"handle": "ada"}, token=third, status=401)


def test_existing_claims_and_profile_writes_require_owner(api):
    app, store = api
    token = claim(app, "ada")
    other = claim(app, "grace")
    for endpoint, payload in [
        ("profiles", {"handle": "ADA", "display_name": "Alice"}),
        ("profiles/ada/connect", {"github": "another", "auto_enrich": False}),
        ("profiles/ada/claim-proof", {"repo": "someone/project"}),
        ("profiles/ada/import-bibtex", {"bibtex": "@article{foo, title={A title}, year={2026}}"}),
    ]:
        call(app, endpoint, payload, status=401)
        call(app, endpoint, payload, status=403, token=other)
        result = call(app, endpoint, payload, token=token)
        assert result["ok"] and "session_token" not in result
    assert store.get_profile("ada")["display_name"] == "Alice"
    for method, suffix in [("POST", "follow"), ("DELETE", "follow"), ("POST", "unfollow")]:
        call(app, "profiles/grace/" + suffix, {"follower": "ada"}, query="follower=ada",
             method=method, extra=[(b"x-gigalean-handle", b"ada")], status=401)
    followed = call(app, "profiles/grace/follow", {"follower": "grace"}, token=token)
    assert followed["following"] and followed["follower"] == "ada"
    assert not call(app, "profiles/grace/follow", token=token, method="DELETE")["following"]
    call(app, "profiles/grace/follow", token=token)
    assert not call(app, "profiles/grace/unfollow", token=token)["following"]


def add_legacy_session(store, handle, token, provider="web", expiry="2099-01-01T00:00:00Z"):
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("INSERT INTO sessions VALUES (?, ?, ?, '2020-01-01T00:00:00Z', ?)",
                     (hashlib.sha256(token.encode()).hexdigest(), handle, provider, expiry))


def test_legacy_session_requires_offline_recovery(api):
    app, store = api
    store.import_snapshot([{"handle": "older", "claimed": True}])
    legacy = "old-web-session"
    add_legacy_session(store, "older", legacy)
    status = call(app, "auth/me", token=legacy, method="GET", status=401)
    assert status["recovery_required"] and not status["can_create_login_key"]
    call(app, "auth/key", token=legacy, status=403)
    call(app, "profiles", {"handle": "older"}, token=legacy, status=403)
    call(app, "auth/recover", {"handle": "older"}, status=404)
    key = store.provision_login_key("older")
    call(app, "auth/key", token=legacy, status=401)
    returned = call(app, "auth/login", {"handle": "older", "login_key": key})
    assert returned["profile"]["handle"] == "older"
    store.provision_login_key("older")
    call(app, "auth/key", token=returned["session_token"], status=401)
    with pytest.raises(ValueError):
        store.provision_login_key("missing")


def test_manual_approval_promotes_one_live_original_browser(api):
    app, store = api
    store.import_snapshot([{"handle": name, "claimed": True} for name in ("ada", "grace")])
    add_legacy_session(store, "ada", "original")
    add_legacy_session(store, "ada", "other-window", "github")
    add_legacy_session(store, "grace", "unrelated", "orcid")
    old = call(app, "auth/me", token="original", method="GET", status=401)
    assert old["recovery_handle"] == "ada"
    reference = old["recovery_reference"]
    assert len(reference) == 24
    assert "original" not in json.dumps(old)
    assert hashlib.sha256(b"original").hexdigest() not in json.dumps(old)
    call(app, "auth/login", {"handle": "ada", "login_key": reference}, status=401)
    call(app, "auth/key", token=reference, status=401)
    call(app, "auth/approve", {"handle": "ada", "reference": reference}, status=404)
    with pytest.raises(ValueError):
        store.approve_legacy_session("grace", reference)
    with pytest.raises(ValueError):
        store.approve_legacy_session("ada", reference[:-1])
    store.approve_legacy_session("ada", reference)
    with pytest.raises(ValueError):
        store.approve_legacy_session("ada", reference)
    assert call(app, "auth/me", token="original", method="GET")["can_create_login_key"]
    assert not call(app, "auth/me", token="other-window", method="GET", status=401).get("recovery_required")
    assert call(app, "auth/me", token="unrelated", method="GET", status=401)["recovery_required"]
    credentials = call(app, "auth/key", token="original")
    call(app, "auth/logout", token="original")
    call(app, "auth/login", credentials)


@pytest.mark.parametrize("reason", ["expired", "revoked", "replaced"])
def test_legacy_approval_cannot_resurrect_stale_session(api, reason):
    app, store = api
    store.import_snapshot([{"handle": "ada", "claimed": True}])
    add_legacy_session(store, "ada", "old-browser")
    status = call(app, "auth/me", token="old-browser", method="GET", status=401)
    if reason == "expired":
        with sqlite3.connect(store.db_path) as conn:
            conn.execute("UPDATE sessions SET expires_at='2000-01-01T00:00:00Z'")
    elif reason == "revoked":
        call(app, "auth/logout", token="old-browser")
    else:
        store.provision_login_key("ada")
    with pytest.raises(ValueError):
        store.approve_legacy_session("ada", status["recovery_reference"])
    call(app, "auth/key", token="old-browser", status=401)


def test_first_claim_is_exclusive_across_workers(api, tmp_path):
    app, store = api
    store.import_snapshot([{"handle": "reserved", "claimed": False}])
    another = create_asgi_app(tmp_path)

    def attempt(worker):
        return call(worker, "profiles", {"handle": "reserved", "auto_enrich": False}, status=(201, 401))

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(attempt, (app, another)))
    winners = [result["session_token"] for result in responses if result["ok"]]
    assert len(winners) == 1
    assert call(app, "auth/me", token=winners[0], method="GET")["authenticated"]


def test_claim_session_arrives_before_external_lookup(api, monkeypatch):
    app, store = api
    attempted = []
    monkeypatch.setattr(profiles, "_fetch_github_profile", lambda name: attempted.append(name))
    payload = {"handle": "returning", "github": "example", "auto_enrich": True}
    first = call(app, "profiles", payload, status=201)
    assert first["enrichment_pending"] and not attempted
    token = first["session_token"]
    assert call(app, "auth/me", method="GET", token=token)["authenticated"]
    second = call(app, "profiles", payload, token=token)
    assert attempted == ["example"] and "session_token" not in second
    assert store.get_profile("returning")["connected_accounts"]


def test_revocation_during_external_enrichment_rolls_back_connection(api, monkeypatch):
    app, store = api
    token = claim(app, "ada")

    def revoke(login):
        store.logout(token)
        return {"login": login}

    monkeypatch.setattr(profiles, "_fetch_github_profile", revoke)
    call(app, "profiles/ada/connect", {"github": "another"}, token=token, status=401)
    assert not store.get_profile("ada")["connected_accounts"]


def test_oauth_redirects_and_duplicate_claim_do_not_issue_sessions(api, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    app, store = api
    claim(app, "ada")
    monkeypatch.setenv("GITHUB_OAUTH_CLIENT_ID", "local-test")
    monkeypatch.setenv("GITHUB_OAUTH_CLIENT_SECRET", "local-test")
    monkeypatch.setattr(profiles, "_http_post_form_json", lambda *a, **kw: {"access_token": "test"})
    monkeypatch.setattr(profiles, "_http_get_json", lambda *a, **kw: {"login": "another"})
    ok, _ = store.build_oauth_authorize_url("github", redirect_url="https://gigalean.org.example.com")
    assert not ok
    ok, url = store.build_oauth_authorize_url("github", claim_handle="ada")
    assert ok
    state = parse_qs(urlsplit(url).query)["state"][0]
    query = "code=test&state=" + state
    for provider in ("github", "orcid"):
        assert store.oauth_providers_status()[provider]["enabled"] is False
        call(app, f"auth/{provider}", method="GET", status=501)
        call(app, f"auth/{provider}/callback", query=query, method="GET", status=501)
    with pytest.raises(profiles.ProfileAuthError):
        store.complete_oauth_callback("github", "test", state)
    assert not store.complete_oauth_callback("github", "test", state)[0]
