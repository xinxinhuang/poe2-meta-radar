"""The page of a build nobody wrote a file for: made from the characters here, in the game's own words."""

import json

from radar import character, facts, web, wording
from radar.db import connect
from radar.published import record
from test_character import GREENTUSK, export, gem, pack
from test_facts import sample
from test_published import NOON, card, page, section
from test_web import client  # noqa: F401, the app with the sample data

LEAGUE_PAGE = "https://poe.ninja/poe2/builds/testleague/character/a/b"


def effect(id, text, low, high=None):
    high = low if high is None else high
    return {"name": "", "domain": "item", "generation_type": "unique", "type": "T", "required_level": 1, "text": text, "stats": [{"id": id, "min": low, "max": high}]}


def test_a_passive_gets_the_games_sentence_only_when_there_is_no_doubt():
    db = connect(":memory:")
    mods = json.loads(sample()["mods"]) | {
        "a": effect("stun_+%", "15% increased Stun Buildup", 15), "b": effect("stun_+%", "(20-30)% increased Stun Buildup", 20, 30),
        "c": effect("speed_+%", "(5-10)% reduced Attack Speed", -10, -5), "d": effect("splash", "Strikes deal Splash Damage", 1),
        "e": effect("regeneration_per_minute", "Regenerate 10 Life per second", 600),                      # another unit
        "f": effect("charms", "Has +1 Charm Slot", 1), "g": effect("charms", "Has +2 Charm Slots", 2),     # two wordings
        "h": effect("rage", "Gain 5 Rage, at most every 2 seconds", 5)}                                    # a number of its own
    facts.import_files(db, "1.0", sample(mods=mods))

    def told(text):
        return [(line["text"], line["game"]) for line in wording.lines(db, "1.0", text)]
    assert told("stun_+% 40\nspeed_+% -3\nsplash 1") == [("40% increased Stun Buildup", True), ("3% reduced Attack Speed", True), ("Strikes deal Splash Damage", True)]
    assert told("speed_+% 3\nsplash 2\nregeneration_per_minute 600\ncharms 1\nrage 5") == [
        ("speed +%: 3", False), ("splash: 2", False), ("regeneration per minute: 600", False), ("charms: 1", False), ("rage: 5", False)]
    assert told("dummy_display_choice 1") == [] and told("") == []
    assert [line["text"] for line in wording.keystone(db, "1.0", "Parried")] == ["Takes 50% more Attack Damage"] and wording.keystone(db, "1.0", "Nothing") == []


def keeper(client):  # noqa: F811
    def keep(name, *skills, url=LEAGUE_PAGE, ascendancy="Duelist1", **more):
        text = export(skills="".join(f"<Skill>{skill}</Skill>" for skill in skills), **more).replace('ascendancyInternalId="Duelist1"', f'ascendancyInternalId="{ascendancy}"')
        return client.post("/api/characters", json={"code": pack(text), "name": name, "url": url}).json()["id"]
    return keep


def test_a_lone_character_has_a_page_without_advice(client):  # noqa: F811
    with web.closing(connect(web.DB_FILE)) as db:
        db.executemany("INSERT INTO game_texts VALUES ('1.0', 'skill', ?, ?, ?)", [("SunderPlayer", "Sunder", "Slams the / ground.\nMore"), ("HeftPlayer", "Heft", "Hits harder")])
        db.execute("INSERT OR REPLACE INTO art VALUES ('1.0', 'ascendancy', 'Duelist1', 'Master at Arms', 'Art/a')")
        record(db, page(section(["Sunder"], card("new", age="1d"), card("old", age="5d"), card("titan", "other", ascendancy="Titan"))).replace("1.0 Conquerors", "1.0 Test").encode(), NOON, web.BUILDS_DIR)

    you = keeper(client)("Mace", gem("Leap"), gem("Sunder") + gem("Heft", support=True), nodes="1,2,4,5,7", level=96,
                         items=GREENTUSK.format(1, enchant="", rune=""), slots='<Slot name="Weapon 1" itemId="1"/>')
    client.put(f"/api/characters/{you}/skill", json={"skill": "SunderPlayer"})
    shown = client.get("/api/build", params={"you": you}).json()
    basic, nodes = shown["basic"], shown["passives"]["nodes"]
    assert (shown["build"]["address"], shown["build"]["full"], shown["jobs"]) == ("Duelist1-SunderPlayer", False, [])
    assert basic["sure"] == "none" and [(one["name"], one["league"]) for one in basic["people"]] == [("Mace", "current")]
    assert [(skill["name"], skill["main"], skill["says"]) for skill in basic["skills"]] == [("Sunder", True, "Slams the ground."), ("Leap", False, "")]
    assert [(one["name"], one["says"]) for one in basic["skills"][0]["gems"]] == [("Heft", "Hits harder")]
    assert [(one["name"], one["who"], one["price"]["divine"], one["lines"]) for one in basic["uniques"]] == [("Greentusk", [0], 0.5, ["Engage applies Parried on Hit"])]
    assert basic["people"][0]["weapons"][0]["items"][0]["name"] == "Greentusk"
    assert [(point["name"], point["lines"]) for point in basic["ascendancy"]] == [("Manifold Master", [{"text": "third set: 1", "game": False}])]
    assert [(node["name"], node["kind"], node["taken"][0]["set"]) for node in nodes] == [("Giant's Blood", "keystone", 0), ("Overwhelm", "notable", 0)]
    assert [(one["title"], one["url"][-3:], one["first"], one["videos"]) for one in shown["published"]] == [("Swords & new", "new", "2026-12-11", 2)]


def test_who_counts_and_how_sure_that_makes_the_page(client):  # noqa: F811
    keep = keeper(client)
    you = keep("Mace", gem("Sunder"), level=96)
    keep("Young", gem("Sunder"), level=80)                                                    # 16 levels below, and not yet 85
    keep("Past", gem("Sunder"), level=97, url=LEAGUE_PAGE.replace("testleague", "oldleague"))
    keep("Titus", gem("Sunder"), level=96, ascendancy="Warrior1")
    keep("Evis", gem("Eviscerate"), level=96)

    def both():
        basic = client.get("/api/build", params={"you": you}).json()["basic"]
        beside = client.get("/api/compare", params={"you": you}).json()
        assert basic["sure"] == beside["sure"] and [one["name"] for one in basic["people"]] == [one["name"] for one in beside["people"]]
        return basic, beside
    basic, beside = both()
    assert basic["sure"] == "none" and [one["name"] for one in basic["people"]] == ["Mace"]
    assert basic["apart"] == [{"name": "Young", "why": "is level 80, too far from level 96"}, {"name": "Past", "why": "is from another league"}]
    assert basic["elsewhere"] == [{"where": "Master at Arms", "names": ["Titus"]}]            # its name comes from the code, its ascendancy from the id

    ids = {one["name"]: one["id"] for one in beside["choices"]}
    chosen = client.get("/api/compare", params={"you": you, "with": [ids["Young"], ids["Evis"]]}).json()
    assert [one["outside"] for one in chosen["people"]] == ["", "is level 80, too far from level 96", ""] and chosen["peers"] == []

    keep("Two", gem("Sunder"), gem("Leap"), level=85)
    keep("Three", gem("Sunder"), gem("Leap"), level=99, url="")                               # no page, so its league is not known, but it counts
    basic, beside = both()
    assert basic["sure"] == "few" and basic["people"][2]["league"] == "unknown"
    assert [(step["title"], step["why"]) for step in beside["next"]] == [("Leap", "Two and Three use it, and you do not have it.")]
    keep("Four", gem("Sunder"), level=90)
    basic, beside = both()
    assert basic["sure"] == "enough" and [(step["title"], step["why"]) for step in beside["next"]] == [("Add Leap", "2 of 3 use it, and you do not have it.")]
    assert [skill["who"] for skill in basic["skills"]] == [[0, 1, 2, 3], [1, 2]]

    # Seen from someone else, the same build starts with them. Without a choice it starts with the highest.
    asked = {"build": "Duelist1-SunderPlayer"}
    assert client.get("/api/build", params=asked).json()["basic"]["people"][0]["name"] == "Mace"
    assert client.get("/api/build", params=asked | {"you": ids["Evis"]}).json()["basic"]["people"][0]["name"] == "Three"
    assert "basic" not in client.get("/api/build", params={"build": "Duelist1-EvisceratePlayer"}).json()


def test_levels_are_near_or_both_settled():
    def outside(theirs, yours):
        sides = [character.Side("x", "x", character.Character(level, "", "", [], {}), None) for level in (theirs, yours)]
        return bool(character.outside(None, *sides))
    assert [outside(*pair) for pair in ((55, 70), (54, 70), (85, 100), (84, 100), (84, 99))] == [False, True, False, True, False]
