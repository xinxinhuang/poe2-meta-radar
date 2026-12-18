"""Request-rate limits for sign-in, registration and the API."""

from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from radar import accounts, web
from radar.db import connect
from radar.rate_limit import SlidingWindowLimiter
from test_web import client  # noqa: F401, the app with the sample data

REMOTE = {"cf-connecting-ip": "198.51.100.20", "host": "buildrival.com", "x-forwarded-proto": "https"}


@pytest.fixture(autouse=True)
def clean_counters():
    web._traffic_limits.clear()
    web._failed_logins.clear()
    yield
    web._traffic_limits.clear()
    web._failed_logins.clear()


def test_sign_in_posts_are_rate_limited_per_client(client, monkeypatch):  # noqa: F811
    monkeypatch.setitem(web._traffic_limits.rules, "sign_in", (2, 60))
    client.cookies.clear()
    bad = {"username": "no-such-user", "password": "wrong-password"}
    for _ in range(2):
        assert client.post("/login", data=bad, headers=REMOTE, follow_redirects=False).status_code == 401
    refused = client.post("/login", data=bad, headers=REMOTE, follow_redirects=False)
    assert refused.status_code == 429 and "Too many attempts" in refused.text and "set-cookie" not in refused.headers
    assert 0 < int(refused.headers["retry-after"]) <= 60
    # One address filling its bucket does not lock out another address or this PC.
    elsewhere = {**REMOTE, "cf-connecting-ip": "198.51.100.21"}
    assert client.post("/login", data=bad, headers=elsewhere, follow_redirects=False).status_code == 401
    local = TestClient(web.app)
    local.cookies.clear()
    # The address bucket does not apply on loopback; durable username backoff still does.
    fresh = {"username": "local-only-name", "password": "wrong-password"}
    assert local.post("/login", data=fresh, follow_redirects=False).status_code == 401


def test_registration_posts_are_rate_limited_per_client(client, monkeypatch):  # noqa: F811
    monkeypatch.setitem(web._traffic_limits.rules, "register", (2, 60))
    client.cookies.clear()
    form = {"username": "not-registered", "password": "longenough", "confirm": "longenough"}
    for _ in range(2):
        assert client.post("/register", data=form, headers=REMOTE, follow_redirects=False).status_code == 400
    refused = client.post("/register", data=form, headers=REMOTE, follow_redirects=False)
    assert refused.status_code == 429 and "Too many attempts" in refused.text
    assert 0 < int(refused.headers["retry-after"]) <= 60
    elsewhere = {**REMOTE, "cf-connecting-ip": "198.51.100.22"}
    assert client.post("/register", data=form, headers=elsewhere, follow_redirects=False).status_code == 400
    local = TestClient(web.app)
    local.cookies.clear()
    invalid = {**form, "confirm": "different-password"}
    assert local.post("/register", data=invalid, follow_redirects=False).status_code == 400


def test_anonymous_api_is_rate_limited_per_address(client, monkeypatch):  # noqa: F811
    monkeypatch.setitem(web._traffic_limits.rules, "api_anonymous", (2, 60))
    client.cookies.clear()
    for _ in range(2):
        assert client.get("/api/nav", headers=REMOTE).status_code == 401
    refused = client.get("/api/nav", headers=REMOTE)
    assert refused.status_code == 429 and "Too many requests" in refused.json()["detail"]
    assert 0 < int(refused.headers["retry-after"]) <= 60
    elsewhere = {**REMOTE, "cf-connecting-ip": "198.51.100.23"}
    assert client.get("/api/nav", headers=elsewhere).status_code == 401


def test_signed_in_api_is_limited_per_account_not_per_address(client, monkeypatch):  # noqa: F811
    monkeypatch.setitem(web._traffic_limits.rules, "api_account", (1, 60))
    client.cookies.clear()
    with closing(connect(web.DB_FILE)) as db:
        alice = accounts.register(db, "alice-limit", "longenough", "longenough")
        bob = accounts.register(db, "bob-limit", "longenough", "longenough")
        alice_token = accounts.issue_api_token(db, alice.id)
        bob_token = accounts.issue_api_token(db, bob.id)
    alice_headers = {**REMOTE, "authorization": f"Bearer {alice_token}"}
    assert client.get("/api/nav", headers=alice_headers).status_code == 200
    second = client.get("/api/nav", headers=alice_headers)
    assert second.status_code == 429
    # Changing address does not get around an account's bucket.
    moved = {**alice_headers, "cf-connecting-ip": "198.51.100.24"}
    assert client.get("/api/nav", headers=moved).status_code == 429
    # A different signed-in account still has its own budget.
    bob_headers = {**REMOTE, "authorization": f"Bearer {bob_token}"}
    assert client.get("/api/nav", headers=bob_headers).status_code == 200


def test_limiter_forgets_old_hits_after_its_window():
    now = [100.0]
    limiter = SlidingWindowLimiter({"small": (2, 10)}, clock=lambda: now[0])
    assert limiter.hit("small", "one") == (True, 0)
    now[0] = 101.0
    assert limiter.hit("small", "one") == (True, 0)
    allowed, retry = limiter.hit("small", "one")
    assert not allowed and 0 < retry <= 10
    now[0] = 110.5
    assert limiter.hit("small", "one") == (True, 0)
    assert limiter.hit("small", "another")[0]       # keys have separate budgets
    limiter.clear()
    assert limiter.hit("small", "one") == (True, 0)
