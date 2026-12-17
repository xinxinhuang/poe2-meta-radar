"""The front page: which builds are published most, which are new, and what each address leads to."""

from datetime import timedelta

import pytest

from radar import art, overview, web
from radar.db import connect
from radar.published import record
from test_basic import keeper
from test_character import gem
from test_published import NOON, card, page, section
from test_web import client  # noqa: F401, the app with the sample data

NAMES = [("Duelist1", "Master at Arms"), ("Duelist2", "Knight"), ("Duelist3", "[DNT-UNUSED] Waterman"), ("Warrior1", "Titan")]


def videos(skill, *creators, ascendancy="Master-at-Arms", age="1d"):
    return section([skill], *(card(f"{skill}-{ascendancy}-{creator}-{age}".replace(" ", ""), creator, ascendancy, age) for creator in creators))


@pytest.fixture
def builds(client, monkeypatch):  # noqa: F811
    """The front page over a published list, with the game's skills and ascendancies."""
    monkeypatch.setattr(web, "league_name", lambda: "Conquerors of Wraeclast")
    with web.closing(connect(web.DB_FILE)) as db, db:
        db.executemany("INSERT OR REPLACE INTO game_texts VALUES ('1.0', 'skill', ?, ?, '')", [(f"{name}Player", name) for name in ("Sunder", "Cyclone", "Leap", "Perforate", "Arc")])
        db.execute("DELETE FROM art WHERE kind = 'ascendancy'")
        db.executemany("INSERT INTO art VALUES ('1.0', 'ascendancy', ?, ?, 'Art/a')", NAMES)
    art.import_paths_clear_cache()

    def show(*sections, scope="", days=1, **more):
        with web.closing(connect(web.DB_FILE)) as db:
            if sections:
                filler = page().replace("1.0 Conquerors", "0.4 Druids")       # the list is refused when it is short, so it needs some others
                record(db, (filler + "".join(sections)).encode(), NOON, web.BUILDS_DIR)
            with db:
                db.executemany("INSERT OR IGNORE INTO published_days VALUES ('poebuilds_cc', ?, '', '', 1)", [((NOON - timedelta(days=n)).date().isoformat(),) for n in range(days)])
        return client.get("/api/builds", params={"in": scope, **more}).json()
    return show


def top(shown):
    return [(one["rank"], one["address"]) for one in shown["top"]]


def test_a_tie_for_third_place_is_shown_whole(builds):
    shown = builds(videos("Cyclone", "a", "b", "c", "d"), videos("Sunder", "a", "b", "c"), videos("Leap", "a", "b"), videos("Perforate", "c", "d"),
                   videos("Sunder", "a", "e", ascendancy="Titan"), videos("Cyclone", "a", ascendancy="Knight"))
    assert top(shown) == [(1, "Duelist1-CyclonePlayer"), (2, "Duelist1-SunderPlayer"), (3, "Duelist1-LeapPlayer"), (3, "Duelist1-PerforatePlayer"), (3, "Warrior1-SunderPlayer")]
    # One creator is no top build, however few there are
    assert top(builds(scope="Duelist2")) == [] and top(builds(scope="Warrior1")) == [(1, "Warrior1-SunderPlayer")]
    assert len(builds(scope="Duelist")["top"]) == 4
    # Whatever the choice, the page can search every build
    assert builds(scope="Warrior1")["builds"] == shown["builds"]


def test_creators_count_once_and_only_this_leagues(builds):
    old = card("old", "z").replace("1.0 Conquerors", "0.4 Druids")
    shown = builds(videos("Cyclone", "a", "a2"), videos("Cyclone", "a", age="3d"), section(["Cyclone"], old))
    one = next(build for build in shown["builds"] if build["skill"] == "Cyclone")
    assert (one["creators"], one["videos"], one["depth"], one["characters"]) == (2, 3, "listed", 0)


def test_new_means_a_creators_first_video_of_the_build(builds):
    filler = [videos(skill, "a", "b", "c", "d") for skill in ("Cyclone", "Leap", "Arc")]
    shown = builds(*filler, videos("Sunder", "a", "b"), videos("Sunder", "a", age="9d"), videos("Perforate", "a", "b"))
    cards = {build["address"]: build for build in shown["builds"]}
    # One creator made the same build before this week and posted again
    assert (cards["Duelist1-SunderPlayer"]["creators"], cards["Duelist1-SunderPlayer"]["new"], cards["Duelist1-SunderPlayer"]["week_before"]) == (2, 1, 1)
    assert (shown["rising"], shown["days"], shown["fresh"]) == (False, 1, ["Duelist1-PerforatePlayer"])


def test_rising_waits_for_two_weeks_of_our_own_record(builds):
    filler = [videos(skill, "a", "b", "c", "d", "e") for skill in ("Cyclone", "Leap", "Arc")]
    steady = [videos("Sunder", "a", "b"), videos("Sunder", "c", "d", age="9d")]
    assert builds(*filler, *steady, videos("Perforate", "a", "b", "c"), days=13)["rising"] is False
    assert builds(days=13)["fresh"] == ["Duelist1-PerforatePlayer", "Duelist1-SunderPlayer"]
    shown = builds(days=14)
    assert shown["rising"] and shown["fresh"] == ["Duelist1-PerforatePlayer"]        # as many as the week before is not rising


def test_what_the_list_leaves_out_is_not_guessed(builds, client):  # noqa: F811
    shown = builds(videos("Sunder", "a", "b", "c", ascendancy="Duelist"), videos("Companion", "a", "b"), videos("Uncategorized", "a"))
    cards = {build["address"]: build for build in shown["builds"]}
    assert (cards["Duelist-SunderPlayer"]["where"], cards["Duelist-SunderPlayer"]["ascendancy"]) == ("Duelist", "")
    assert top(shown) == [(1, "Duelist1-Companion")] and not cards["Duelist1-Companion"]["known"]
    assert shown["unsorted"] == 1
    assert client.get("/api/build", params={"build": "Duelist1-Companion"}).json()["known"] is False


def test_a_listed_build_has_its_own_address_and_never_anothers_page(builds, client):  # noqa: F811
    builds(videos("Cyclone", "a", "b", ascendancy="Titan"), videos("Eviscerate", "a", ascendancy="Duelist"))
    shown = client.get("/api/build", params={"build": "Warrior1-CyclonePlayer"}).json()
    assert (shown["build"]["where"], shown["build"]["full"], shown["jobs"], len(shown["published"]), "basic" in shown) == ("Titan", False, [], 2, False)
    # A video that names only the class may be about another ascendancy, so it does not lead to the page of a file
    address = next(build["address"] for build in builds()["builds"] if build["where"] == "Duelist")
    assert client.get("/api/build", params={"build": address}).json()["build"]["full"] is False
    assert client.get("/api/build", params={"build": "Warrior1-LeapPlayer"}).status_code == 404


def test_your_own_builds_come_first_even_when_nobody_published_them(builds, client):  # noqa: F811
    keep = keeper(client)
    first, second = keep("Mace", gem("Sunder")), keep("Spin", gem("Cyclone"))
    for id, skill in ((first, "SunderPlayer"), (second, "CyclonePlayer")):
        client.put(f"/api/characters/{id}/skill", json={"skill": skill})
    shown = builds(videos("Cyclone", "a", "b"), you=second)
    cards = {build["address"]: build for build in shown["builds"]}
    assert shown["yours"] == ["Duelist1-CyclonePlayer", "Duelist1-SunderPlayer"]
    assert [(cards[address]["depth"], cards[address]["characters"], cards[address]["creators"]) for address in shown["yours"]] == [("basic", 1, 2), ("basic", 1, 0)]
    assert builds(scope="Warrior1", you=second)["yours"] == shown["yours"]          # they stay, whatever is chosen


def test_the_menu_leaves_out_what_nobody_can_play(builds, client):  # noqa: F811
    shown = builds()
    assert [(one["name"], [own["name"] for own in one["ascendancies"]]) for one in shown["menu"]] == [("Duelist", ["Master at Arms", "Knight"]), ("Warrior", ["Titan"])]
    assert (shown["top"], shown["fresh"], shown["days"]) == ([], [], 1)
    assert client.get("/api/builds", params={"in": "Duelist3"}).status_code == 404


def test_before_the_first_list_the_page_still_opens(client):  # noqa: F811
    shown = client.get("/api/builds").json()
    assert (shown["days"], shown["last_day"], shown["top"], shown["rising"]) == (0, None, [], False)
    assert 'id="menu"' in client.get("/builds").text and 'id="stations"' in client.get("/", params={"build": "x"}).text
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 303 and home.headers["location"] == "/prices"


def test_pictures_of_the_most_published_come_first(builds):
    builds(videos("Cyclone", "a", "b"), videos("Sunder", "a"))
    with web.closing(connect(web.DB_FILE)) as db:
        with db:
            db.executemany("INSERT OR REPLACE INTO art VALUES ('1.0', 'skill', ?, ?, ?)", [("SunderPlayer", "Sunder", "Art/s"), ("CyclonePlayer", "Cyclone", "Art/c"), ("LeapPlayer", "Leap", "Art/l")])
        art.import_paths_clear_cache()
        assert overview.wanted_pictures(web.known_builds(db).nothing) == ["Art/a", "Art/c", "Art/s"]
