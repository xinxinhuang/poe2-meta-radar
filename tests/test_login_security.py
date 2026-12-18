"""Durable per-username backoff and Turnstile protection for password login."""

import asyncio
import base64
from contextlib import closing
from urllib.parse import parse_qs

import httpx
from fastapi.testclient import TestClient

from radar import accounts, turnstile, web
from radar.db import connect
from test_web import client  # noqa: F401, the app with the sample data

REMOTE = {"cf-connecting-ip": "198.51.100.30", "host": "buildrival.com", "x-forwarded-proto": "https"}
TOKEN = "test-turnstile-token"


def basic(username, password):
    return "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()


def test_durable_username_backoff_is_exponential_and_resets(tmp_path):
    db = connect(tmp_path / "accounts.db")
    alice = accounts.register(db, "Alice", "longenough", "longenough")
    now = 2_000_000_000
    for _ in range(accounts.LOGIN_FREE_ATTEMPTS):
        assert accounts.login(db, "Alice", "wrong", at=now) == (None, 0)
    assert accounts.login(db, "ALICE", "wrong", at=now) == (None, accounts.LOGIN_BACKOFF_BASE)

    # A fresh connection still sees the lock: this is not the in-memory address limiter.
    db.close()
    db = connect(tmp_path / "accounts.db")
    assert accounts.login(db, "alice", "longenough", at=now + accounts.LOGIN_BACKOFF_BASE - 1) == (None, 1)
    assert accounts.login(db, "alice", "longenough", at=now + accounts.LOGIN_BACKOFF_BASE) == (alice, 0)
    assert db.execute("SELECT count(*) FROM login_attempts WHERE username_key = 'alice'").fetchone()[0] == 0

    expected = [0, 0, 0, 15, 30, 60, 120, 240, 480, 900, 900]
    for want in expected:
        assert accounts.record_login_failure(db, "another-name", at=now) == want
    assert accounts.record_login_failure(db, "another-name", at=now + accounts.LOGIN_BACKOFF_FORGET) == 0


def test_form_and_basic_auth_share_the_durable_backoff(client, monkeypatch):  # noqa: F811
    client.cookies.clear()
    with closing(connect(web.DB_FILE)) as db:
        accounts.register(db, "alice", "longenough", "longenough")
    bad = {"username": "alice", "password": "wrong-password"}
    for _ in range(accounts.LOGIN_FREE_ATTEMPTS):
        assert client.post("/login", data=bad, headers=REMOTE, follow_redirects=False).status_code == 401
    blocked = client.post("/login", data=bad, headers=REMOTE, follow_redirects=False)
    assert blocked.status_code == 429 and blocked.headers["retry-after"] == str(accounts.LOGIN_BACKOFF_BASE)

    # Simulate a restart: both in-memory layers are empty, yet the database still blocks the username.
    web._failed_logins.clear()
    web._traffic_limits.clear()

    def must_not_hash(*args, **kwargs):
        raise AssertionError("password hashing happened while the durable backoff was active")

    monkeypatch.setattr(accounts, "_verify_password", must_not_hash)
    moved = {**REMOTE, "cf-connecting-ip": "198.51.100.31"}
    form = client.post("/login", data={"username": "ALICE", "password": "longenough"}, headers=moved, follow_redirects=False)
    assert form.status_code == 429 and form.headers["retry-after"] == str(accounts.LOGIN_BACKOFF_BASE)
    fallback = client.get("/api/nav", headers={**moved, "authorization": basic("alice", "longenough")})
    assert fallback.status_code == 429 and fallback.headers["retry-after"] == str(accounts.LOGIN_BACKOFF_BASE)
    assert not client.cookies


def test_wrong_basic_password_records_backoff_before_it_can_be_retried(client, monkeypatch):  # noqa: F811
    client.cookies.clear()
    with closing(connect(web.DB_FILE)) as db:
        accounts.register(db, "alice", "longenough", "longenough")
    calls = []
    original = accounts._verify_password

    def counted(encoded, supplied):
        calls.append(supplied)
        return original(encoded, supplied)

    monkeypatch.setattr(accounts, "_verify_password", counted)
    for attempt in range(accounts.LOGIN_FREE_ATTEMPTS + 1):
        headers = {**REMOTE, "cf-connecting-ip": f"198.51.100.{40 + attempt}", "authorization": basic("alice", "wrong")}
        answer = client.get("/api/nav", headers=headers)
        assert answer.status_code == (429 if attempt == accounts.LOGIN_FREE_ATTEMPTS else 401)
    assert len(calls) == accounts.LOGIN_FREE_ATTEMPTS + 1
    blocked = client.get("/api/nav", headers={**REMOTE, "cf-connecting-ip": "198.51.100.50",
                                              "authorization": basic("ALICE", "longenough")})
    assert blocked.status_code == 429 and len(calls) == accounts.LOGIN_FREE_ATTEMPTS + 1


def test_basic_auth_cannot_skip_the_address_bucket_with_a_dummy_cookie(client, monkeypatch):  # noqa: F811
    client.cookies.clear()
    assert client.post("/register", data={"username": "alice", "password": "longenough", "confirm": "longenough"},
                       follow_redirects=False).status_code == 303
    client.cookies.clear()
    monkeypatch.setitem(web._traffic_limits.rules, "api_anonymous", (1, 60))
    calls = []
    original = accounts._verify_password

    def counted(encoded, supplied):
        calls.append(supplied)
        return original(encoded, supplied)

    monkeypatch.setattr(accounts, "_verify_password", counted)
    first = client.get("/api/nav", headers={**REMOTE, "authorization": basic("alice", "wrong")})
    assert first.status_code == 401 and len(calls) == 1
    second = client.get("/api/nav", headers={**REMOTE, "cookie": "radar_session=not-a-session",
                                              "authorization": basic("alice", "wrong")})
    assert second.status_code == 429 and len(calls) == 1


def test_turnstile_widget_appears_only_on_remote_forms(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv(web.TURNSTILE_SITE_SETTING, "site-key-public")
    monkeypatch.setenv(web.TURNSTILE_SECRET_SETTING, "secret-key-private")
    client.cookies.clear()
    login = client.get("/login", headers=REMOTE)
    assert login.status_code == 200 and 'class="cf-turnstile"' in login.text
    assert 'data-sitekey="site-key-public"' in login.text and 'data-action="login"' in login.text
    assert "challenges.cloudflare.com/turnstile/v0/api.js" in login.text
    register = client.get("/register?invite=abcd-efgh", headers=REMOTE)
    assert 'data-action="register"' in register.text and 'data-sitekey="site-key-public"' in register.text
    local = TestClient(web.app)
    local.cookies.clear()
    local_page = local.get("/login")
    assert "cf-turnstile" not in local_page.text and "challenges.cloudflare.com" not in local_page.text
    assert "secret-key-private" not in login.text + register.text


def test_turnstile_verification_checks_action_hostname_and_reports_outage():
    seen = {}

    def accepts(request):
        seen.update(parse_qs(request.content.decode()))
        return httpx.Response(200, json={"success": True, "hostname": "buildrival.com", "action": "login"})

    good = asyncio.run(turnstile.verify(TOKEN, "203.0.113.5", "secret", "login", "buildrival.com",
                                        transport=httpx.MockTransport(accepts)))
    assert good.ok and seen["secret"] == ["secret"] and seen["response"] == [TOKEN] and seen["remoteip"] == ["203.0.113.5"]

    wrong_action = asyncio.run(turnstile.verify(TOKEN, "203.0.113.5", "secret", "register", "buildrival.com",
                                                transport=httpx.MockTransport(accepts)))
    assert not wrong_action.ok and wrong_action.reason == "action-mismatch"

    def wrong_host(request):
        return httpx.Response(200, json={"success": True, "hostname": "evil.example", "action": "login"})

    bad_host = asyncio.run(turnstile.verify(TOKEN, "203.0.113.5", "secret", "login", "buildrival.com",
                                            transport=httpx.MockTransport(wrong_host)))
    assert not bad_host.ok and bad_host.reason == "hostname-mismatch"

    def down(request):
        raise httpx.ConnectError("offline", request=request)

    unavailable = asyncio.run(turnstile.verify(TOKEN, "203.0.113.5", "secret", "login", "buildrival.com",
                                               transport=httpx.MockTransport(down)))
    assert not unavailable.ok and unavailable.unavailable
    assert not asyncio.run(turnstile.verify("", "203.0.113.5", "secret", "login", "buildrival.com")).ok


def test_turnstile_must_pass_before_password_or_invite_is_touched(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv(web.TURNSTILE_SITE_SETTING, "site-key")
    monkeypatch.setenv(web.TURNSTILE_SECRET_SETTING, "secret-key")
    client.cookies.clear()
    with closing(connect(web.DB_FILE)) as db:
        accounts.register(db, "alice", "longenough", "longenough")
        invite = accounts.create_invite(db, 1)

    async def rejected(*args, **kwargs):
        return turnstile.TurnstileResult(False, reason="challenge-rejected")

    monkeypatch.setattr(web.turnstile, "verify", rejected)

    def must_not_hash(*args, **kwargs):
        raise AssertionError("password was hashed before Turnstile passed")

    monkeypatch.setattr(accounts, "_hash_password", must_not_hash)
    monkeypatch.setattr(accounts, "_verify_password", must_not_hash)
    form = {"username": "new-user", "password": "longenough", "confirm": "longenough", "invite": invite}
    signup = client.post("/register", data=form, headers=REMOTE, follow_redirects=False)
    assert signup.status_code == 400 and "human verification" in signup.text
    signin = client.post("/login", data={"username": "alice", "password": "longenough"}, headers=REMOTE, follow_redirects=False)
    assert signin.status_code == 400 and "human verification" in signin.text
    with closing(connect(web.DB_FILE)) as db:
        assert db.execute("SELECT uses_left FROM invites WHERE code = ?", (invite,)).fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM users WHERE username_key = 'new-user'").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM login_attempts").fetchone()[0] == 0


def test_turnstile_passes_before_hashing_and_a_verified_token_cannot_be_replayed(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv(web.TURNSTILE_SITE_SETTING, "site-key")
    monkeypatch.setenv(web.TURNSTILE_SECRET_SETTING, "secret-key")
    client.cookies.clear()
    with closing(connect(web.DB_FILE)) as db:
        accounts.register(db, "alice", "longenough", "longenough")
        invite = accounts.create_invite(db, 1)
    events = []
    seen = {}

    async def accepted(*args, **kwargs):
        events.append("turnstile")
        seen["args"] = args
        return turnstile.TurnstileResult(True)

    original_verify = accounts._verify_password
    original_hash = accounts._hash_password

    def hashed(encoded, supplied):
        events.append("password")
        return original_verify(encoded, supplied)

    def hashed_new(password, salt=None):
        events.append("hash")
        return original_hash(password, salt)

    monkeypatch.setattr(web.turnstile, "verify", accepted)
    monkeypatch.setattr(accounts, "_verify_password", hashed)
    monkeypatch.setattr(accounts, "_hash_password", hashed_new)
    login = client.post("/login", data={"username": "alice", "password": "longenough", "cf-turnstile-response": TOKEN},
                        headers=REMOTE, follow_redirects=False)
    assert login.status_code == 303 and events == ["turnstile", "password"]
    assert seen["args"][3:5] == ("login", "buildrival.com")
    client.cookies.clear()
    replay = client.post("/login", data={"username": "alice", "password": "longenough", "cf-turnstile-response": TOKEN},
                         headers=REMOTE, follow_redirects=False)
    assert replay.status_code == 400 and "already used" in replay.text and events == ["turnstile", "password", "turnstile"]
    events.clear()
    signup = client.post("/register", data={"username": "new-user", "password": "longenough", "confirm": "longenough",
                                             "invite": invite, "cf-turnstile-response": "signup-token"},
                         headers=REMOTE, follow_redirects=False)
    assert signup.status_code == 303 and events == ["turnstile", "hash"]
    with closing(connect(web.DB_FILE)) as db:
        assert db.execute("SELECT uses_left FROM invites WHERE code = ?", (invite,)).fetchone()[0] == 0


def test_local_login_and_registration_do_not_need_turnstile(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv(web.TURNSTILE_SITE_SETTING, "site-key")
    monkeypatch.setenv(web.TURNSTILE_SECRET_SETTING, "secret-key")
    local = TestClient(web.app)
    local.cookies.clear()
    assert local.post("/register", data={"username": "local-user", "password": "longenough", "confirm": "longenough"},
                      follow_redirects=False).status_code == 303
