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
    # Registering or signing in still works on a hosted copy even if the host forgot to set an owner password,
    # but only with an invite code made by the owner.
    with connect(web.DB_FILE) as db:
        code = accounts.create_invite(db, 1)
    registered = client.post(
        "/register",
        data={"username": "webuser", "password": "longenough", "confirm": "longenough", "next": "/me", "invite": code},
        headers=remote, follow_redirects=False,
    )
    assert registered.status_code == 303
    assert "people" not in client.get("/api/compare", headers=remote).json()


def test_invite_codes_are_used_up_only_by_a_successful_registration(tmp_path):
    db = connect(tmp_path / "accounts.db")
    code = accounts.create_invite(db, 2, now="2026-12-17T00:00:00+00:00")
    assert len(code) == 8 and set(code) <= set(accounts.INVITE_ALPHABET)
    with pytest.raises(accounts.AccountError, match="need an invite"):
        accounts.register(db, "alice", "longenough", "longenough", need_invite=True)
    with pytest.raises(accounts.AccountError, match="not valid"):
        accounts.register(db, "alice", "longenough", "longenough", invite="ZZZZ-ZZZZ", need_invite=True)
    # Typed with a dash and in lower case still counts.
    alice = accounts.register(db, "alice", "longenough", "longenough", invite=accounts.show_invite(code).lower(), need_invite=True)
    # A taken username fails without spending a use.
    with pytest.raises(accounts.AccountError, match="already taken"):
        accounts.register(db, "ALICE", "longenough", "longenough", invite=code, need_invite=True)
    [listed] = accounts.list_invites(db)
    assert listed["uses_left"] == 1 and listed["used_by"] == ["alice"]
    accounts.register(db, "bob", "longenough", "longenough", invite=code, need_invite=True)
    with pytest.raises(accounts.AccountError, match="used up"):
        accounts.register(db, "carol", "longenough", "longenough", invite=code, need_invite=True)
    assert accounts.list_invites(db)[0]["used_by"] == ["alice", "bob"]
    # Without need_invite (this PC) no code is asked for or recorded.
    dave = accounts.register(db, "dave", "longenough", "longenough", invite=code)
    assert db.execute("SELECT invite FROM users WHERE id = ?", (dave.id,)).fetchone()[0] is None
    assert db.execute("SELECT invite FROM users WHERE id = ?", (alice.id,)).fetchone()[0] == code
    accounts.delete_invite(db, accounts.show_invite(code))
    assert accounts.list_invites(db) == []
    with pytest.raises(accounts.AccountError):
        accounts.create_invite(db, 0)


def test_visitors_through_the_tunnel_need_an_invite_and_only_the_owner_makes_them(client):  # noqa: F811
    client.cookies.clear()
    remote = {"cf-connecting-ip": "203.0.113.9", "host": "buildrival.com"}
    form = client.get("/register?invite=abcd-efgh", headers=remote)
    assert 'name="invite"' in form.text and 'value="ABCD-EFGH"' in form.text
    # On this PC itself the field is not shown.
    assert 'name="invite"' not in client.get("/register").text
    refused = client.post("/register", data={"username": "stranger", "password": "longenough", "confirm": "longenough"},
                          headers=remote, follow_redirects=False)
    assert refused.status_code == 400 and "invite code" in refused.text

    # The local owner makes an invite from the Account page; a post from another site is refused.
    assert client.post("/account/invites", data={"uses": "1"}, headers={"origin": "https://evil.example"},
                       follow_redirects=False).status_code == 403
    made = client.post("/account/invites", data={"uses": "1"}, headers={"origin": "http://testserver"}, follow_redirects=False)
    assert made.status_code == 303
    with connect(web.DB_FILE) as db:
        [invite] = accounts.list_invites(db)
    page = client.get("/account").text
    assert "Invite friends" in page and accounts.show_invite(invite["code"]) in page
    assert f"https://buildrival.com/register?invite={accounts.show_invite(invite['code'])}" in page

    friend = TestClient(web.app)
    joined = friend.post("/register", data={"username": "friend", "password": "longenough", "confirm": "longenough",
                                            "invite": invite["code"], "next": "/me"}, headers=remote, follow_redirects=False)
    assert joined.status_code == 303
    # A signed-in friend neither sees nor makes invites.
    assert "Invite friends" not in friend.get("/account", headers=remote).text
    assert friend.post("/account/invites", data={"uses": "5"}, headers=remote, follow_redirects=False).status_code == 403
    assert "friend" in client.get("/account").text   # listed under "Joined with it"
    again = TestClient(web.app).post("/register", data={"username": "second", "password": "longenough", "confirm": "longenough",
                                                        "invite": invite["code"]}, headers=remote, follow_redirects=False)
    assert again.status_code == 400 and "used up" in again.text

    assert client.post("/account/invites/delete", data={"code": invite["code"]}, follow_redirects=False).status_code == 303
    with connect(web.DB_FILE) as db:
        assert accounts.list_invites(db) == []


def test_plain_http_through_the_tunnel_is_sent_to_https_and_never_reads_a_form(client):  # noqa: F811
    client.cookies.clear()
    plain = {"cf-connecting-ip": "203.0.113.9", "host": "buildrival.com", "x-forwarded-proto": "http", "cf-visitor": '{"scheme":"http"}'}
    page = client.get("/login?next=/me", headers=plain, follow_redirects=False)
    assert page.status_code == 301 and page.headers["location"] == "https://buildrival.com/login?next=/me"
    posted = client.post("/login", data={"username": "a", "password": "b"}, headers=plain, follow_redirects=False)
    assert posted.status_code == 403 and "set-cookie" not in posted.headers
    secure = {"cf-connecting-ip": "203.0.113.9", "host": "buildrival.com", "x-forwarded-proto": "https"}
    answer = client.get("/login", headers=secure)
    assert answer.status_code == 200 and answer.headers["strict-transport-security"].startswith("max-age=")
    assert answer.headers["x-frame-options"] == "DENY" and answer.headers["x-content-type-options"] == "nosniff"
    # On this PC itself plain http stays as it is, without HSTS.
    local = client.get("/login")
    assert local.status_code == 200 and "strict-transport-security" not in local.headers


def test_oversized_sign_in_and_registration_forms_are_refused(client):  # noqa: F811
    big = "x" * (web._FORM_LIMIT + 1)
    assert client.post("/login", data={"username": big, "password": "b"}, follow_redirects=False).status_code == 413
    assert client.post("/register", data={"username": big}, follow_redirects=False).status_code == 413


def test_extension_tokens_expire_unused_slide_when_used_and_can_be_stopped(tmp_path):
    db = connect(tmp_path / "accounts.db")
    alice = accounts.register(db, "alice", "longenough", "longenough")
    start = 2_000_000_000
    old = accounts.issue_api_token(db, alice.id, at=start)
    busy = accounts.issue_api_token(db, alice.id, at=start)
    day = 24 * 60 * 60
    # Used on day 80, the busy one gets 90 more days; the unused one ends on day 90.
    assert accounts.account_from_api_token(db, busy, at=start + 80 * day) == alice
    assert accounts.account_from_api_token(db, old, at=start + 91 * day) is None
    assert accounts.account_from_api_token(db, busy, at=start + 160 * day) == alice
    assert db.execute("SELECT count(*) FROM api_tokens").fetchone()[0] == 1   # the expired one is gone
    [listed] = [row for row in db.execute("SELECT id, last_used_at FROM api_tokens")]
    assert listed["last_used_at"]
    third = accounts.issue_api_token(db, alice.id)
    assert {row["id"] for row in accounts.list_api_tokens(db, alice.id)} >= {listed["id"]}
    assert accounts.revoke_api_tokens(db, alice.id, listed["id"]) == 1
    assert accounts.account_from_api_token(db, busy) is None and accounts.account_from_api_token(db, third) == alice
    # Someone else's id does nothing; "all" stops every one of this account's.
    bob = accounts.register(db, "bob", "longenough", "longenough")
    bobs = accounts.issue_api_token(db, bob.id)
    assert accounts.revoke_api_tokens(db, alice.id, accounts.list_api_tokens(db, bob.id)[0]["id"]) == 0
    assert accounts.revoke_api_tokens(db, alice.id) == 1
    assert accounts.account_from_api_token(db, third) is None and accounts.account_from_api_token(db, bobs) == bob


def test_the_account_page_lists_extensions_and_stops_them(client):  # noqa: F811
    client.cookies.clear()
    assert "No downloaded extension" in client.get("/account").text
    assert client.get("/extension.zip").status_code == 200
    page = client.get("/account").text
    assert "Stop this extension" in page and "not used yet" in page
    with connect(web.DB_FILE) as db:
        [token] = accounts.list_api_tokens(db, accounts.OWNER)
    assert client.post("/account/tokens/revoke", data={"id": str(token["id"])}, headers={"origin": "https://evil.example"},
                       follow_redirects=False).status_code == 403
    assert client.post("/account/tokens/revoke", data={"id": str(token["id"])}, follow_redirects=False).status_code == 303
    assert "No downloaded extension" in client.get("/account").text


def test_registered_accounts_have_limits_and_trash_goes_first(client, monkeypatch, tmp_path):  # noqa: F811
    client.cookies.clear()
    assert client.post("/register", data={"username": "alice", "password": "longenough", "confirm": "longenough"},
                       follow_redirects=False).status_code == 303
    monkeypatch.setattr(web, "ACCOUNT_SNAPSHOTS", 1)
    assert client.post("/api/snapshots", json=captured()).status_code == 200
    refused = client.post("/api/snapshots", json=captured())
    assert refused.status_code == 413 and "1 snapshots" in refused.json()["detail"]

    monkeypatch.setattr(web, "ACCOUNT_SNAPSHOTS", 50)
    [account] = [row["id"] for row in connect(web.DB_FILE).execute("SELECT id FROM users WHERE username = 'alice'")]
    trash = web.USERS_DIR / account / "characters" / ".trash"
    trash.mkdir(parents=True)
    (trash / "old.json").write_bytes(b"x" * 5000)
    used = web._bytes_in(web.USERS_DIR / account)
    monkeypatch.setattr(web, "ACCOUNT_BYTES", used)      # full: the trash is emptied before refusing
    assert client.post("/api/snapshots", json=captured()).status_code == 200 and not (trash / "old.json").exists()
    monkeypatch.setattr(web, "ACCOUNT_BYTES", 10)        # full with nothing in the trash
    full = client.post("/api/snapshots", json=captured())
    assert full.status_code == 413 and "full" in full.json()["detail"]
    # The owner's own files have no limit.
    client.post("/logout", follow_redirects=False)
    assert client.post("/api/snapshots", json=captured()).status_code == 200


def test_requests_over_the_body_limit_are_refused_however_they_are_sent(client):  # noqa: F811
    big = b"x" * (web.BODY_LIMIT + 1)
    assert client.post("/api/characters", content=big, headers={"content-type": "application/json"}).status_code == 413

    def chunks():
        for _ in range(web.BODY_LIMIT // 65536 + 2):
            yield b"x" * 65536
    assert client.post("/api/characters", content=chunks(), headers={"content-type": "application/json"}).status_code == 413
    assert client.post("/login", content=chunks(), headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 413
