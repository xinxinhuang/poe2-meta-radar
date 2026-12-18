from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from radar import facts, neversink, prices, web
from radar.db import connect
from radar.prices import DIVINE, EXALTED
from test_finder import PARRY, build, data
from test_prices import LEAGUE, FakeSite, at, icon_url, market, uniques


def test_page_and_histories(tmp_path, monkeypatch):
    path = tmp_path / "radar.db"
    db = connect(path)
    site = FakeSite([market(DIVINE, EXALTED, 1, 200)], uniques=uniques())
    prices.collect_exchange(site, db, LEAGUE, at(2))
    prices.collect_uniques(site, db, LEAGUE, ["UniqueWeapons"], at(2))
    db.close()
    monkeypatch.setattr(web, "DB_FILE", path)
    monkeypatch.setattr(web, "league_name", lambda: LEAGUE.name)
    client = TestClient(web.app)

    assert "Price trends" in client.get("/prices").text
    items = client.get("/api/items").json()["items"]
    assert {(i["kind"], i["name"], i["detail"]) for i in items} >= {("unique", "Greentusk", "Sanctuary Sword")}
    for item in items:
        assert client.get("/api/history", params={"kind": item["kind"], "id": item["id"]}).json()
    assert client.get("/api/history", params={"kind": "unique", "id": "Nothing"}).status_code == 404


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "radar.db"
    db = connect(path)
    facts.import_files(db, "1.0", data())
    prices.collect_uniques(FakeSite(uniques=uniques()), db, LEAGUE, ["UniqueWeapons"], at(2))
    with db:
        db.execute("INSERT OR REPLACE INTO unique_texts VALUES ('Greentusk Sanctuary Sword', 'Greentusk', 'Engage applies Parried on Hit', 'now')")
    db.close()
    (tmp_path / "eviscerate.yaml").write_text("read by the fake loader")
    physical = {"name": "Physical", "because": "B", "finds": ["Physical Damage"], "classes": ["Two Hand Sword"]}
    monkeypatch.setattr(web, "DB_FILE", path)
    monkeypatch.setattr(web, "BUILDS_DIR", tmp_path)
    monkeypatch.setattr(web, "CHARACTERS_DIR", tmp_path / "saved")
    monkeypatch.setattr(web, "USERS_DIR", tmp_path / "users")
    monkeypatch.setattr(web, "DRAFTS_DIR", tmp_path / "drafts")
    monkeypatch.setattr(web, "SNAPSHOTS_DIR", tmp_path / "snapshots")
    monkeypatch.setattr(web, "PROFILES_FILE", tmp_path / "profiles.json")
    monkeypatch.setattr(web, "fetch_pictures", lambda paths, version: None)     # no test goes online
    monkeypatch.setattr(web, "league_name", lambda: LEAGUE.name)
    monkeypatch.setattr(web.builds, "load", lambda file: build(PARRY, physical))
    monkeypatch.setattr(web, "loot_filter", lambda db: (neversink.parse("Hide\n Rarity Normal Magic\nShow\n"), "your filter Mine"))
    monkeypatch.delenv(web.TURNSTILE_SITE_SETTING, raising=False)
    monkeypatch.delenv(web.TURNSTILE_SECRET_SETTING, raising=False)
    web._traffic_limits.clear()
    web._failed_logins.clear()
    return TestClient(web.app)


def test_the_build_page_shows_items_with_reasons_filter_and_price(client):
    assert 'id="stations"' in client.get("/", params={"build": "any"}).text and "Check a drop" in client.get("/items").text
    assert client.get("/style.css").status_code == client.get("/app.js").status_code == 200
    shown = client.get("/api/build").json()
    assert shown["filter"] == "your filter Mine" and shown["questions"] == []
    parry, physical = shown["jobs"][0]["wants"]
    buckler = next(item for item in parry["items"] if item["names"] == ["Test Buckler"])
    assert buckler["via"] and buckler["bases"][0]["filter"] == ["hidden", "hidden", "shown"]
    greentusk = next(item for item in parry["items"] if item["kind"] == "unique")
    assert greentusk["price"]["divine"] == 0.5 and greentusk["price"]["exalted"] == 100
    assert physical["items"][0]["level"] == 82
    assert {"Greentusk", "Test Sword"} <= set(shown["droppable"])


def test_checking_a_drop_depends_on_its_level(client):
    low, high = (client.get("/api/drop", params={"name": "test sword", "level": level}).json() for level in (50, 82))
    assert low["reasons"][0]["text"].startswith("Grants skill: Parry")
    assert (low["rolls"][0]["level"], low["rolls"][0]["top"]) == (1, 82) and high["rolls"][0]["level"] == 82
    assert low["rank"] == [2, 2] and low["price"] is None
    unique = client.get("/api/drop", params={"name": "Greentusk"}).json()
    assert unique["price"]["divine"] == 0.5 and unique["reasons"][0]["because"] == "B"


@pytest.mark.parametrize("asked, status", [
    ({"name": "Nothing"}, 404), ({"name": "Test"}, 404), ({"name": ""}, 404),
    ({"name": "Test Sword", "level": 0}, 422), ({"name": "Test Sword", "level": "x"}, 422)])
def test_bad_questions_get_a_clear_refusal(client, asked, status):
    assert client.get("/api/drop", params=asked).status_code == status


def test_priced_items_show_the_pictures_we_hold_and_ask_for_the_rest(client, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(web, "ART_DIR", tmp_path / "art")
    monkeypatch.setattr(web, "_asked", set())
    monkeypatch.setattr(web, "fetch_pictures", lambda paths, version: asked.append(paths))
    with closing(connect(web.DB_FILE)) as db, db:
        db.execute("INSERT OR REPLACE INTO art VALUES ('1.0', 'unique', 'Greentusk', 'Greentusk', 'Art/Greentusk')")
    item = lambda: next(i for i in client.get("/api/items").json()["items"] if i["name"] == "Greentusk")
    assert item()["picture"] is None
    item()
    assert asked == [["Art/Greentusk"]]      # once, however often the page looks again
    (tmp_path / "art" / "Art").mkdir(parents=True)
    (tmp_path / "art" / "Art" / "Greentusk.webp").write_bytes(b"RIFF")
    assert item()["picture"] == "/art/Art/Greentusk"
    assert client.get("/api/items").json()["fetching"] is False


def test_movers_are_kept_until_prices_are_collected_again(client):
    def listed(divine, hour):
        prices_now = uniques(divine)
        prices_now["lines"][0]["listingCount"] = 30
        with closing(connect(web.DB_FILE)) as db:
            prices.collect_uniques(FakeSite(uniques=prices_now), db, LEAGUE, ["UniqueWeapons"], at(hour))
        return client.get("/api/movers").json()["uniques"][0]

    assert client.get("/api/movers").json()["uniques"] == []      # only 10 listed
    assert (listed(1, 10)["divine"], listed(1, 10)["day"]) == (1, None)
    assert (listed(2, 34)["divine"], listed(2, 34)["day"]) == (2, 1)


def test_a_new_price_list_refreshes_the_kept_search(client):
    assert client.get("/api/build").json()["prices_checked"]
    kept = next(kept for (_, name, _), kept in web._kept.items() if name)
    client.get("/api/build")
    assert kept in web._kept.values()
    with connect(web.DB_FILE) as db:
        db.execute("INSERT INTO unique_snapshots SELECT id + 1, league, type, 'new', collected_at, last_checked_at, exalted_per_divine FROM unique_snapshots")
    client.get("/api/build")
    assert kept not in web._kept.values()


def test_only_pictures_we_hold_are_offered(client, tmp_path, monkeypatch):
    from radar import art
    from test_art import WEBP, pictured

    monkeypatch.setattr(web, "ART_DIR", tmp_path / "art")
    with connect(web.DB_FILE) as db:
        art.import_paths(db, "1.0", pictured())
    unique = lambda: next(i for i in client.get("/api/build").json()["jobs"][0]["wants"][0]["items"] if i["kind"] == "unique")
    assert unique()["image"] is None
    art.file_of(web.ART_DIR, "Art/Greentusk").parent.mkdir(parents=True)
    art.file_of(web.ART_DIR, "Art/Greentusk").write_bytes(WEBP)
    assert unique()["image"] == "/art/Art/Greentusk"
    shown = client.get(unique()["image"])
    assert shown.content == WEBP and shown.headers["content-type"] == "image/webp"
    assert client.get("/art/Art/Nothing").status_code == client.get("/art/%2e%2e/radar.db").status_code == 404


def test_a_route_points_at_its_place_on_the_map_with_a_price(client, monkeypatch):
    plan = build(PARRY).model_dump(exclude_none=True) | {"routes": [{
        "name": "R", "gives": "G", "needs": ["N"], "costs": ["C"], "buy": {"Greentusk Test Sword": 2, "Nothing": 1},
        "steps": [{"job": "j", "option": "O", "does": "First"}, {"job": "j", "option": "O", "does": "Second"}],
        "evidence": [{"keyword": "ParriedDebuff", "says": "Attack"}]}]}
    monkeypatch.setattr(web.builds, "load", lambda file: web.builds.Build.model_validate(plan))
    route = client.get("/api/build").json()["routes"][0]
    assert route["steps"][0] == {"step": 0, "way": 0, "does": "First"}
    assert [item["count"] for item in route["buy"]] == [2, 1] and route["buy"][1]["price"] is None


def test_only_things_that_can_be_bought_link_to_the_trade_site(client, monkeypatch):
    from radar import art
    from test_art import pictured

    with connect(web.DB_FILE) as db:
        art.import_paths(db, "1.0", pictured())
    plan = build(PARRY)
    plan.jobs[0].options[0].pictures = ["Greentusk", "Test Sword", "EngagePlayer", "SupportBigHit", "Third"]
    monkeypatch.setattr(web.builds, "load", lambda file: plan)
    job = client.get("/api/build").json()["jobs"][0]
    links = {p["name"]: p["trade"] for p in job["options"][0]["pictures"]}
    assert "Greentusk" in links["Greentusk"] and "Test%20Sword" in links["Test Sword"] and "Engage" in links["Engage"]
    assert links["Big Hit"] is links["Manifold Master"] is None    # no gem of its own, and a passive
    assert client.get("/api/drop", params={"name": "Greentusk", "level": 82}).json()["trade"]


def test_your_level_holds_back_what_you_cannot_use(client):
    # Every sword in the sample needs level 79
    def bases(**asked):
        shown = client.get("/api/build", params=asked).json()
        return shown, [base["name"] for want in shown["jobs"][0]["wants"] for item in want["items"] for base in item["bases"]]

    low, names = bases(mine=70, ahead=2)
    assert names == [] and low["jobs"][0]["wants"][0]["above"] >= 2 and low["player"]["reach"] == 72
    near, names = bases(mine=77, ahead=2)
    assert "Test Sword" in names and near["player"]["reach"] == 79
    top, names = bases(mine=79)
    assert "Test Sword" in names and top["player"]["reach"] is None and top["player"]["level"] == 79
    assert bases()[0]["player"]["level"] is None
    assert client.get("/api/build", params={"mine": 0}).status_code == 422


def test_a_drop_says_when_you_cannot_use_it_yet(client):
    asked = {"name": "Test Sword", "level": 82}
    low = client.get("/api/drop", params={**asked, "mine": 70}).json()
    assert low["required"] == 79 and low["too_high"] and "req_filters" not in low["trade"]   # a search would come back empty
    assert not client.get("/api/drop", params={**asked, "mine": 78}).json()["too_high"]


def test_the_build_page_offers_ascendancy_paths_and_counts_the_guides(client, monkeypatch, tmp_path):
    from radar import art
    from test_art import WEBP, pictured

    monkeypatch.setattr(web, "ART_DIR", tmp_path / "art")
    with connect(web.DB_FILE) as db:
        art.import_paths(db, "1.0", pictured())
    plan = build(PARRY).model_dump(exclude_none=True)
    plan["survey"] = {
        "listed": 2, "name": "poebuilds.cc", "url": "https://www.poebuilds.cc/poe2?skill=Test",
        "read": "15 Dec 2026", "about": "Published builds.",
    }
    plan["ascendancies"] = [{
        "id": "Duelist1", "name": "Master at Arms", "of": "Duelist", "builds": 1,
        "ladder": "Most played", "fits": "Fits", "order": "Ours",
        "points": [{
            "name": "First", "passive": "Third", "gives": "Key point stat and more", "because": "B",
            "highlights": ["Key point stat"],
            "evidence": [{"passive": "Third", "says": "third_set 1"}], "pick": ["Pick"],
            "choices": [{"name": "Pick", "gives": "A Key choice stat", "highlights": ["Key choice stat"],
                         "evidence": [{"passive": "Third", "says": "third_set 1"}]}],
        }],
        "guides": [{"name": "Guide", "url": "https://example.com/guide", "read": "15 Dec 2026",
                    "same_build": True, "takes": ["First", "Pick"]}],
    }]
    plan["ascendancies"][0]["guides"].append({
        "name": "Other guide", "url": "https://example.com/other", "read": "15 Dec 2026",
        "same_build": False, "takes": ["First"],
    })
    plan["ascendancies"].append({**plan["ascendancies"][0], "id": "Duelist2", "name": "Knight", "builds": 0})
    monkeypatch.setattr(web.builds, "load", lambda file: web.builds.Build.model_validate(plan))

    assert 'id="ascendancy"' in client.get("/", params={"build": "any"}).text
    choices = client.get("/api/build").json()["ascendancies"]
    assert [choice["name"] for choice in choices] == ["Master at Arms", "Knight"]
    asc = choices[0]
    assert (asc["name"], asc["builds"], asc["of"]) == ("Master at Arms", 1, "Duelist")
    point = asc["points"][0]
    assert point["same_build"] == [1, 1] and point["others"] == [1, 1]
    assert point["choices"][0]["same_build"] == [1, 1] and point["choices"][0]["others"] == [0, 0]
    assert point["choices"][0]["pick"] is True
    assert point["highlights"] == ["Key point stat"] and point["choices"][0]["highlights"] == ["Key choice stat"]
    assert point["url"] is None and point["through"] == []
    assert asc["hero"] is None

    banner = art.file_of(web.ART_DIR, "Art/2DArt/BaseClassIllustrations/WeaponmasterAscendancy")
    banner.parent.mkdir(parents=True)
    banner.write_bytes(WEBP)
    assert client.get("/api/build").json()["ascendancies"][0]["hero"] == "/art/Art/2DArt/BaseClassIllustrations/WeaponmasterAscendancy"


def test_the_page_says_whose_data_it_shows(client, monkeypatch):
    plan = build(PARRY).model_dump(exclude_none=True)
    seen = {"name": "Counter", "url": "https://example.com", "read": "15 Dec 2026", "about": "A"}
    plan |= {"survey": seen | {"listed": 13}, "ladder": seen | {"listed": 119250}}
    monkeypatch.setattr(web.builds, "load", lambda file: web.builds.Build.model_validate(plan))
    shown = client.get("/api/build").json()
    rows = {row["what"]: row for row in shown["data_sources"]}
    assert {row["who"] for row in rows.values()} == {"creators", "players", "game", "prices"}
    assert rows["How many people play each ascendancy"]["size"] == "119,250 characters"
    assert rows["Unique prices"]["when"] == shown["prices_checked"]
    assert "Which points and choices they take" not in rows    # no guides in this build


def test_guides_we_never_opened_are_counted_apart():
    from radar import db as database, view
    from radar.paths import BUILDS_DIR

    record = web.builds.load(BUILDS_DIR / "eviscerate.yaml")
    subject = view.Subject(database.connect(":memory:"), "1.0", "League", record, None, [], [])
    row = next(row for row in view.data_sources(subject, None) if row["what"].startswith("Which points"))
    unopened = [guide for ascendancy in record.ascendancies for guide in ascendancy.guides if not guide.opened]
    assert unopened and row["note"].startswith(f"{len(unopened)} of them we know only from a search summary")


def test_an_option_shows_its_price_and_who_uses_it(client, monkeypatch):
    plan = build(PARRY).model_dump(exclude_none=True)
    plan["jobs"][0]["options"][0] |= {
        "highlights": ["G"], "seen_in": [{"name": "Guide", "url": "https://example.com/guide", "read": "15 Dec 2026"}],
        "evidence": [{"unique": "Greentusk Sanctuary Sword", "says": "Parried"}]}
    monkeypatch.setattr(web.builds, "load", lambda file: web.builds.Build.model_validate(plan))
    option = client.get("/api/build").json()["jobs"][0]["options"][0]
    assert [(p["name"], p["price"]["divine"]) for p in option["prices"]] == [("Greentusk", 0.5)]
    assert option["highlights"] == ["G"] and option["seen_in"][0]["url"] == "https://example.com/guide"


def test_the_alerts_page_works_before_anything_was_raised(client, monkeypatch, tmp_path):
    monkeypatch.setattr(web, "ANNOUNCED_FILE", tmp_path / "none.yaml")
    assert "Price alerts" in client.get("/alerts").text
    found = client.get("/api/alerts").json()
    assert (found["alerts"], found["announced"], found["past_leagues"], found["score"]["riser"]["judged"]) == ([], [], [], 0)
    (tmp_path / "none.yaml").write_text("- id: a\n")
    assert client.get("/api/alerts").status_code == 503


def test_an_alert_gets_the_picture_its_unique_icon_names(client, tmp_path, monkeypatch):
    from radar import art
    from test_art import WEBP

    monkeypatch.setattr(web, "ART_DIR", tmp_path / "art")
    monkeypatch.setattr(web, "_asked", set())
    asked = []
    monkeypatch.setattr(web, "fetch_pictures", lambda paths, version: asked.append(paths))
    path = "Art/2DItems/Armours/Gloves/Uniques/Darkreach"
    data = uniques(2.0)
    data["lines"][0]["icon"] = icon_url()
    league = web.load_sources(web.SOURCES_FILE).league
    with closing(connect(web.DB_FILE)) as db:
        prices.collect_uniques(FakeSite(uniques=data), db, league, ["UniqueWeapons"], at(30))
        with db:
            db.execute(
                "INSERT INTO alerts (league, kind, ref, call, item_id, name, base, raised_at, day, divine, listings, why) "
                "VALUES (?, 'riser', '', 'rise', 'Greentusk Sanctuary Sword', 'Greentusk', 'Sanctuary Sword', ?, 1, 2, 10, ?)",
                (league.name, int(at(30).timestamp()), '{"past": []}'))
    one = client.get("/api/alerts").json()["alerts"][0]
    assert (one["name"], one["picture"]) == ("Greentusk", None)
    assert asked == [[path]]        # asked for in the background

    art.file_of(web.ART_DIR, path).parent.mkdir(parents=True)
    art.file_of(web.ART_DIR, path).write_bytes(WEBP)
    one = client.get("/api/alerts").json()["alerts"][0]
    assert one["picture"] == f"/art/{path}"
    assert client.get(one["picture"]).content == WEBP
    assert next(item for item in client.get("/api/items").json()["items"] if item["name"] == "Greentusk")["picture"] == f"/art/{path}"


def test_password_protection_gates_pages_and_apis(client, monkeypatch):
    monkeypatch.setenv("POE2_RADAR_PASSWORD", "test-secret")
    web._failed_logins.clear()

    # Pages redirect to /login preserving query string; APIs return 401
    redirect = client.get("/items?build=a&mine=65", follow_redirects=False)
    assert redirect.status_code == 303
    assert redirect.headers["location"] == "/login?next=/items%3Fbuild%3Da%26mine%3D65"
    assert client.get("/api/items").status_code == 401
    assert client.post("/api/profiles", json={"address": "a"}).status_code == 401

    # Wrong password is rejected
    bad = client.post("/login", data={"password": "wrong", "next": "/items?build=a&mine=65"}, follow_redirects=False)
    assert bad.status_code == 401
    assert "Incorrect password" in bad.text

    # Open redirects are neutralized
    good_evil = client.post("/login", data={"password": "test-secret", "next": "//evil.example"}, follow_redirects=False)
    assert good_evil.status_code == 303 and good_evil.headers["location"] == "/"

    # Right password sets session cookie and unlocks pages and APIs
    client.cookies.clear()
    ok = client.post("/login", data={"password": "test-secret", "next": "/items?build=a&mine=65"}, follow_redirects=False)
    assert ok.status_code == 303 and ok.headers["location"] == "/items?build=a&mine=65"
    assert client.get("/items").status_code == 200
    assert client.get("/api/items").status_code == 200

    # Logout revokes session cookie
    out = client.post("/logout", follow_redirects=False)
    assert out.status_code == 303 and out.headers["location"] == "/login"
    assert client.get("/api/items").status_code == 401

    # HTTP Basic auth works as a fallback
    assert client.get("/api/items", auth=("friend", "test-secret")).status_code == 200
    assert client.get("/api/items", auth=("friend", "nope")).status_code == 401


def test_extension_zip_is_gated_and_preconfigured(client, monkeypatch):
    import io, json, zipfile

    monkeypatch.setenv("POE2_RADAR_PASSWORD", "zip-secret")
    web._failed_logins.clear()
    unauth = client.get("/extension.zip", follow_redirects=False)
    assert unauth.status_code == 303 and unauth.headers["location"].startswith("/login")

    resp = client.get(
        "/extension.zip",
        auth=("friend", "zip-secret"),
        headers={"x-forwarded-proto": "https", "host": "demo-tunnel.trycloudflare.com"},
    )
    assert resp.status_code == 200 and resp.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        names = set(zf.namelist())
        assert "poe2-meta-radar-extension/manifest.json" in names
        assert "poe2-meta-radar-extension/background.js" in names
        assert "poe2-meta-radar-extension/options.html" in names
        assert "poe2-meta-radar-extension/options.js" in names
        cfg = json.loads(zf.read("poe2-meta-radar-extension/config.json"))
        assert set(cfg) == {"server", "token"} and cfg["server"] == "https://demo-tunnel.trycloudflare.com" and cfg["token"]
        # The token in the zip works as a bearer token and does not reveal the owner password.
        assert "zip-secret" not in cfg["token"]
        assert client.get("/api/items", headers={"authorization": f"Bearer {cfg['token']}"}).status_code == 200
