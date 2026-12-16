"""Find more: one press loads one creator's character, and nothing is read that nobody asked for."""

import os

import pytest

from radar import web
from radar.collector import FetchFailed, SourceStopped
from radar.db import connect
from radar.published import record
from test_character import export, gem, pack
from test_overview import builds  # noqa: F401, the front page over a published list
from test_published import NOON, card, page, section
from test_web import client  # noqa: F401, the app with the sample data

SUNDER, CYCLONE = "Duelist1-SunderPlayer", "Duelist1-CyclonePlayer"
DETAILS = '<a href="/poe2/build/{}" class="build-card-tag">Details</a>'
LINKED = DETAILS + '<a href="https://pobb.in/xyz" class="build-card-tag">pob</a>'


def copy(number):
    return f'<button type="button" class="cs-copy" data-src="/api/build-pob?b={number}"></button>'


class Site:
    """poebuilds.cc as the app sees it. It keeps what was asked."""
    def __init__(self):
        self.pages, self.codes, self.asked = {}, {}, []

    def __call__(self, sources, db, raw_dir):
        self.raw_dir = raw_dir
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def fetch(self, source, path="", params=None, keep=True, pressed=False):
        assert (source, keep, pressed) == ("poebuilds_cc", False, True)
        self.asked.append(path if params is None else f"{path}?b={params['b']}")
        found = self.codes.get(params["b"]) if params else self.pages.get(path.removeprefix("poe2/build/"))
        if isinstance(found, Exception):
            raise found
        if found is None:
            raise FetchFailed("gone", 404)
        return found.encode()


@pytest.fixture
def site(builds, tmp_path, monkeypatch):  # noqa: F811
    found = Site()
    monkeypatch.setattr(web, "Collector", found)
    monkeypatch.setattr(web, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(web, "loot_filter", lambda db: None)
    return found


@pytest.fixture
def press(client, builds, site):  # noqa: F811
    def publish(*sections):
        builds(*sections)
        return lambda video, build=SUNDER: client.post(f"/api/versions/{video}", json={"build": build})
    return publish


def versions(client, build=SUNDER):  # noqa: F811
    return {one["name"]: one["version"] for one in client.get("/api/build", params={"build": build}).json()["published"]}


def code(*skills, **more):
    return pack(export(skills="".join(f"<Skill>{gem(skill)}</Skill>" for skill in skills), **more))


def test_one_press_loads_one_creator(press, site, client):  # noqa: F811
    load = press(section(["Sunder"], card("one", "ann", links=LINKED.format("one")), card("two", "bob", links=DETAILS.format("two")), card("three", "cat")))
    before = versions(client)
    assert (before["Ann"]["video"], before["Ann"]["code"], before["Bob"]["code"], before["Cat"]) == ("one", True, False, None)
    assert site.asked == []                                       # looking at the build reads nothing
    site.pages["one"], site.codes["7"] = copy(7) + copy(8), code("Sunder", level=92)
    assert load("one").json() == {"id": load("one").json()["id"], "name": "Ann", "level": 92, "same": True, "plays": "Sunder on Master at Arms", "address": SUNDER}
    assert site.asked == ["poe2/build/one", "api/build-pob?b=7"]      # two requests, and none for the second press

    shown = client.get("/api/build", params={"build": SUNDER}).json()
    assert [(one["name"], one["league"]) for one in shown["basic"]["people"]] == [("Ann", "current")]
    assert versions(client)["Ann"] == {"character": "Ann", "plays": None, "address": SUNDER}
    # Removed and loaded again, it comes from our own copy
    client.delete(f"/api/characters/{load('one').json()['id']}")
    assert versions(client)["Ann"]["character"] is None and load("one").json()["name"] == "Ann" and len(site.asked) == 2


def test_a_page_without_a_code_is_remembered_for_the_day(press, site, client):  # noqa: F811
    load = press(section(["Sunder"], card("one", "ann", links=DETAILS.format("one")), card("two", "bob", links=DETAILS.format("two")), card("three", "cat", links=DETAILS.format("three"))))
    site.pages |= {"one": "nothing to copy", "two": copy(5)}
    site.codes["5"] = "not a code"
    for video in ("one", "two", "three"):                          # no button, a code that cannot be read, a page that is gone
        answer = load(video)
        assert answer.status_code == 422 and "no character code" in answer.json()["detail"]
    asked = len(site.asked)
    assert load("one").status_code == 422 and len(site.asked) == asked
    assert versions(client)["Ann"]["tried"] and not web.CHARACTERS_DIR.exists()
    # Another day it may have one
    os.utime(web.DATA_DIR / "raw" / "poebuilds_cc" / "builds" / "one.txt", (0, 0))
    site.pages["one"], site.codes["7"] = copy(7), code("Sunder")
    assert load("one").json()["same"] is True


def test_trouble_at_the_site_is_said_and_not_kept(press, site, client):  # noqa: F811
    load = press(section(["Sunder"], card("one", "ann", links=DETAILS.format("one"))))
    site.pages["one"] = FetchFailed("busy", 500)
    assert load("one").status_code == 502 and versions(client)["Ann"]["tried"] is None
    site.pages["one"] = SourceStopped("no")
    assert load("one").status_code == 503 and "until tomorrow" in load("one").json()["detail"]


def test_only_versions_on_the_list_can_be_pressed(press, site, client):  # noqa: F811
    load = press(section(["Sunder"], card("one", "ann", links=DETAILS.format("one")), card("bare", "bob")), section(["Cyclone"], card("other", "cat", links=DETAILS.format("other"))))
    assert [load(video).status_code for video in ("bare", "other", "unknown")] == [404, 404, 404]
    assert load("one", "Nope-Nope").status_code == 404
    assert client.post("/api/versions/a.b", json={"build": SUNDER}).status_code == 422 and client.post("/api/versions/one").status_code == 422
    assert site.asked == []


def test_the_list_says_which_skill_a_video_is_about(press, site, client):  # noqa: F811
    load = press(section(["Sunder"], card("one", "ann", links=DETAILS.format("one")), card("two", "bob", links=DETAILS.format("two"))))
    site.pages |= {"one": copy(1), "two": copy(2)}
    site.codes |= {"1": code("Cyclone", "Sunder"), "2": code("Cyclone", level=80)}
    assert load("one").json()["same"] is True                       # the code was left on Cyclone, but has Sunder too
    other = load("two").json()                                     # this one has no Sunder at all, so it counts where it belongs
    assert (other["same"], other["plays"], other["address"]) == (False, "Cyclone on Master at Arms", CYCLONE)
    assert versions(client)["Bob"] == {"character": "Bob", "plays": "Cyclone on Master at Arms", "address": CYCLONE}


def test_a_creator_never_replaces_your_character_or_becomes_yours(press, site, client, builds):  # noqa: F811
    load = press(section(["Sunder"], card("one", "ann", links=DETAILS.format("one"))), section(["Cyclone"], card("two", "bob", links=DETAILS.format("two"))))
    site.pages |= {"one": copy(1), "two": copy(2)}
    site.codes |= {"1": code("Sunder", level=90), "2": code("Cyclone", level=91)}
    load("two", CYCLONE)
    mine = client.post("/api/characters", json={"code": code("Sunder", level=70), "name": "Ann"}).json()["id"]
    assert load("one").json()["name"] == "Ann, Sunder"
    shown = builds()
    cards = {build["address"]: build for build in shown["builds"]}
    assert shown["yours"] == [SUNDER] and (cards[SUNDER]["characters"], cards[CYCLONE]["characters"], cards[CYCLONE]["depth"]) == (2, 1, "basic")
    # Yours stays the main character although a creator's was added first
    assert client.get("/api/compare").json()["people"][0]["id"] == mine
    assert client.get("/api/build").json()["build"]["address"] == SUNDER


def test_the_surest_version_of_a_creator_is_offered(press, client):  # noqa: F811
    press(section(["Sunder"], card("new", "ann", age="1d", links=DETAILS.format("new")), card("old", "ann", age="4d", links=LINKED.format("old")), card("solo", "bob", age="1d", links=DETAILS.format("solo"))))
    shown = client.get("/api/build", params={"build": SUNDER}).json()["published"]
    assert [(one["name"], one["url"][-3:], one["version"]["video"]) for one in shown] == [("Ann", "new", "old"), ("Bob", "olo", "solo")]


def test_another_leagues_version_is_not_counted(client):  # noqa: F811
    with web.closing(connect(web.DB_FILE)) as db:
        record(db, page(section(["Sunder"], card("one", "ann", links=DETAILS.format("one")))).encode(), NOON, web.BUILDS_DIR)
        assert [web.character.league(web.subject(db), web.character.Side("a", "A", None, None, url=f"https://www.poebuilds.cc/poe2/build/{video}")) for video in ("one", "nope")] == ["other", "unknown"]
