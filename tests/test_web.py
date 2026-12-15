import pytest
from fastapi.testclient import TestClient

from radar import facts, neversink, prices, web
from radar.db import connect
from radar.prices import DIVINE, EXALTED
from test_finder import PARRY, build, data
from test_prices import LEAGUE, FakeSite, at, market, uniques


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
    monkeypatch.setattr(web, "league_name", lambda: LEAGUE.name)
    monkeypatch.setattr(web.builds, "load", lambda file: build(PARRY, physical))
    monkeypatch.setattr(web, "loot_filter", lambda db: (neversink.parse("Hide\n Rarity Normal Magic\nShow\n"), "your filter Mine"))
    return TestClient(web.app)


def test_the_build_page_shows_items_with_reasons_filter_and_price(client):
    assert "Build map" in client.get("/").text and "Check a drop" in client.get("/items").text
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


def test_a_new_price_list_refreshes_the_kept_search(client):
    assert client.get("/api/build").json()["prices_checked"]
    kept = web._last[1]
    client.get("/api/build")
    assert web._last[1] is kept
    with connect(web.DB_FILE) as db:
        db.execute("INSERT INTO unique_snapshots SELECT id + 1, league, type, 'new', collected_at, last_checked_at, exalted_per_divine FROM unique_snapshots")
    client.get("/api/build")
    assert web._last[1] is not kept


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
