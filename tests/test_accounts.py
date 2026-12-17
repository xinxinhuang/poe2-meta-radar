"""Registration, sign-in, and keeping each account's saved things apart."""

from fastapi.testclient import TestClient

import pytest

from radar import accounts, web
from radar.db import connect
from test_character import export, pack
from test_snapshots import captured
from test_web import client  # noqa: F401, the app with the sample data


def test_passwords_are_hashed_and_registration_is_validated(tmp_path):
    db = connect(tmp_path / "accounts.db")
    alice = accounts.register(db, "Alice", "correct horse", "correct horse")
    row = db.execute("SELECT * FROM users WHERE id = ?", (alice.id,)).fetchone()
    assert alice.id.startswith("u_") and row["username_key"] == "alice"
    assert row["password_hash"].startswith("scrypt$") and "correct horse" not in row["password_hash"]
    assert accounts.authenticate(db, "alice", "correct horse") == alice
    assert accounts.authenticate(db, "alice", "wrong horse") is None
    assert accounts.authenticate(db, "nobody", "correct horse") is None

    with pytest.raises(accounts.AccountError, match="already taken"):
        accounts.register(db, "ALICE", "another pass", "another pass")
    for username in ("ab", "a b c", "owner", "x" * 33, "-dash"):
        with pytest.raises(accounts.AccountError):
            accounts.register(db, username, "longenough", "longenough")
    with pytest.raises(accounts.AccountError, match="at least 8"):
        accounts.register(db, "bob", "short", "short")
    with pytest.raises(accounts.AccountError, match="do not match"):
        accounts.register(db, "bob", "longenough", "different")

    bob = accounts.register(db, "Bob", "longenough", "longenough")
    assert accounts.authenticate(db, "BOB", "longenough") == bob != alice

    # Login sessions expire, are stored only as hashes, and logout actually revokes them.
    token = accounts.create_session(db, alice.id, now=10_000_000)
    assert token not in {row["token_hash"] for row in db.execute("SELECT token_hash FROM sessions")}
    assert accounts.account_from_session(db, token, now=10_000_001) == alice
    accounts.revoke_session(db, token)
    assert accounts.account_from_session(db, token, now=10_000_001) is None
    token = accounts.create_session(db, alice.id, now=10_000_000)
    assert accounts.account_from_session(db, token, now=10_000_000 + accounts.SESSION_SECONDS + 1) is None
    assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0

    api_token = accounts.issue_api_token(db, bob.id)
    assert accounts.account_from_api_token(db, api_token) == bob
    assert api_token not in {row["token_hash"] for row in db.execute("SELECT token_hash FROM api_tokens")}
    assert accounts.account_from_api_token(db, "not-a-token") is None


def test_registration_page_creates_an_account_and_signs_in(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("POE2_RADAR_PASSWORD", "owner-secret")
    web._failed_logins.clear()
    client.cookies.clear()

    login = client.get("/login", follow_redirects=False)
    assert login.status_code == 200 and "Create an account" in login.text and "/register?next=" in login.text
    form = client.get("/register", follow_redirects=False)
    assert form.status_code == 200 and 'name="confirm"' in form.text and "Create account" in form.text

    bad = client.post("/register", data={"username": "alice", "password": "short", "confirm": "short", "next": "/me"}, follow_redirects=False)
    assert bad.status_code == 400 and "at least 8" in bad.text and 'value="alice"' in bad.text
    good = client.post("/register", data={"username": "Alice", "password": "longenough", "confirm": "longenough", "next": "/me"}, follow_redirects=False)
    assert good.status_code == 303 and good.headers["location"] == "/me" and "radar_session" in good.cookies
    account = client.get("/account")
    assert account.status_code == 200 and "Alice" in account.text and "Signed in as" in account.text
    assert "people" not in client.get("/api/compare").json()
    assert client.get("/api/profiles").json() == {"profiles": []}
    # A signed-in person goes back to where they were going instead of seeing the form again.
    assert client.get("/register", follow_redirects=False).status_code == 303

    out = client.post("/logout", follow_redirects=False)
    assert out.status_code == 303 and out.headers["location"] == "/login"
    assert client.get("/api/compare").status_code == 401
    assert client.get("/register", follow_redirects=False).status_code == 200

    duplicate = client.post("/register", data={"username": "alice", "password": "longenough", "confirm": "longenough"}, follow_redirects=False)
    assert duplicate.status_code == 400 and "already taken" in duplicate.text
    bad_login = client.post("/login", data={"username": "alice", "password": "wrong-password"}, follow_redirects=False)
    assert bad_login.status_code == 401 and "Incorrect password" in bad_login.text
    good_login = client.post("/login", data={"username": "ALICE", "password": "longenough", "next": "/account"}, follow_redirects=False)
    assert good_login.status_code == 303 and good_login.headers["location"] == "/account"
    assert "Alice" in client.get("/account").text
    evil = client.post("/login", data={"username": "alice", "password": "longenough", "next": "/\\evil.example"}, follow_redirects=False)
    assert evil.status_code == 303 and evil.headers["location"] == "/"

    # The host still signs in with the owner password and no username.
    owner = TestClient(web.app)
    owner_login = owner.post("/login", data={"password": "owner-secret", "next": "/"}, follow_redirects=False)
    assert owner_login.status_code == 303 and owner_login.headers["location"] == "/"
    assert owner.get("/api/items").status_code == 200


def test_owner_and_registered_accounts_keep_data_apart(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("POE2_RADAR_PASSWORD", "owner-secret")
    web._failed_logins.clear()
    owner, alice, bob = TestClient(web.app), TestClient(web.app), TestClient(web.app)
    assert owner.post("/login", data={"password": "owner-secret"}, follow_redirects=False).status_code == 303
    assert alice.post("/register", data={"username": "alice", "password": "longenough", "confirm": "longenough", "next": "/me"}, follow_redirects=False).status_code == 303
    assert bob.post("/register", data={"username": "bob", "password": "longenough", "confirm": "longenough", "next": "/me"}, follow_redirects=False).status_code == 303

    made = {}
    for who, name, level in ((owner, "OwnerOnly", 70), (alice, "AliceOnly", 80), (bob, "BobOnly", 90)):
        made[name] = who.post("/api/characters", json={"code": pack(export(level=level)), "name": name}).json()["id"]
    for who, name in ((owner, "OwnerOnly"), (alice, "AliceOnly"), (bob, "BobOnly")):
        shown = who.get("/api/compare").json()
        assert [person["name"] for person in shown["people"]] == [name]
        assert shown["people"][0]["id"] == made[name]
        # Asking for another account's character by id does not disclose it.
        other = next(one for one in ("OwnerOnly", "AliceOnly", "BobOnly") if one != name)
        assert [person["name"] for person in who.get("/api/compare", params={"with": made[other]}).json()["people"]] == [name]

    # Build profiles belong to the account that saved them.
    saved = alice.post("/api/profiles", json={"address": "Duelist1-EvisceratePlayer"}).json()
    assert [one["id"] for one in alice.get("/api/profiles").json()["profiles"]] == [saved["id"]]
    assert owner.get("/api/profiles").json() == {"profiles": []}
    assert bob.get("/api/profiles").json() == {"profiles": []}
    assert owner.delete(f"/api/profiles/{saved['id']}").status_code == 404
    assert bob.delete(f"/api/profiles/{saved['id']}").status_code == 404

    # Snapshots are private in the same way.
    kept = alice.post("/api/snapshots", json=captured()).json()
    assert [one["id"] for one in alice.get("/api/snapshots").json()["snapshots"]] == [kept["id"]]
    assert owner.get("/api/snapshots").json() == {"snapshots": []}
    assert bob.get(f"/api/snapshots/{kept['id']}").status_code == 404
    assert bob.delete(f"/api/snapshots/{kept['id']}").status_code == 404

    # Deleting a character only removes it from the account that owns it.
    assert owner.delete(f"/api/characters/{made['OwnerOnly']}").status_code == 200
    assert [person["name"] for person in owner.get("/api/compare").json().get("people", [])] == []
    assert [person["name"] for person in alice.get("/api/compare").json()["people"]] == ["AliceOnly"]
    assert [person["name"] for person in bob.get("/api/compare").json()["people"]] == ["BobOnly"]

    # The zip Alice downloads carries a token for Alice, not the host password or another account.
    import io, json, zipfile
    zipped = alice.get("/extension.zip", headers={"host": "demo.example"})
    with zipfile.ZipFile(io.BytesIO(zipped.content)) as archive:
        config = json.loads(archive.read("poe2-meta-radar-extension/config.json"))
    assert config["server"] == "http://demo.example" and set(config) == {"server", "token"} and "owner-secret" not in config["token"]
    by_token = TestClient(web.app).get("/api/compare", headers={"authorization": f"Bearer {config['token']}"}).json()
    assert [person["name"] for person in by_token["people"]] == ["AliceOnly"]


def test_local_copy_is_the_owner_until_someone_registers_or_signs_in(client):  # noqa: F811
    client.cookies.clear()
    assert client.get("/login").status_code == 200
    assert client.get("/api/profiles").status_code == 200
    assert client.post("/register", data={"username": "localuser", "password": "longenough", "confirm": "longenough", "next": "/me"}, follow_redirects=False).status_code == 303
    assert "localuser" in client.get("/account").text
    client.post("/logout", follow_redirects=False)
    assert "Owner" in client.get("/account").text


def test_a_proxied_visitor_never_falls_back_to_the_owner_without_a_password(client):  # noqa: F811
    client.cookies.clear()
    remote = {"cf-connecting-ip": "203.0.113.9"}
    assert client.get("/api/compare", headers=remote, follow_redirects=False).status_code == 401
    page = client.get("/me", headers=remote, follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"] == "/login?next=/me"
    assert client.get("/login", headers=remote).status_code == 200
    # Registering or signing in still works on a hosted copy even if the host forgot to set an owner password.
    registered = client.post(
        "/register",
        data={"username": "webuser", "password": "longenough", "confirm": "longenough", "next": "/me"},
        headers=remote, follow_redirects=False,
    )
    assert registered.status_code == 303
    assert "people" not in client.get("/api/compare", headers=remote).json()
