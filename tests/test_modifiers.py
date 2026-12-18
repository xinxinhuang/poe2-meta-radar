"""Modifiers are read back from the lines of an item, rated, and put in a search of their own."""

import json
from urllib.parse import unquote

import pytest

from radar import gear, modifiers, trade, web
from radar.character import Item
from radar.db import connect
from test_web import client  # noqa: F401, the app with the sample data

MODS = [("Phys1", "item", "prefix", "Phys", 1, "(40-60)% increased Physical Damage"), ("Phys2", "item", "prefix", "Phys", 60, "(61-99)% increased Physical Damage"),
        ("Both1", "item", "prefix", "Both", 1, "(10-30)% increased Physical Damage\n+(5-50) to Accuracy Rating"),
        ("Acc1", "item", "suffix", "Acc", 1, "+(20-100) to Accuracy Rating"),
        ("EssenceSkill", "item", "suffix", "E", 72, "+3 to Level of all Attack Skills"), ("AbyssA", "desecrated", "suffix", "D", 65, "(5-9)% increased Dread"),
        ("ConquerorA", "conquerors", "suffix", "C", 65, "Trigger Chunks on kill")]


@pytest.fixture
def known():
    db = connect(":memory:")
    db.execute("INSERT INTO game_versions VALUES ('1', 'now')")
    for mod, domain, generation, family, level, text in MODS:
        db.execute("INSERT INTO mods VALUES ('1', ?, '', ?, ?, ?, ?, ?, '[]')", (mod, domain, generation, family, level, text))
        if domain == "item" and not mod.startswith("Essence"):
            db.execute("INSERT INTO pool_mods VALUES ('1', 'sword', ?, ?, ?, ?)", (generation, family, mod, level))
    return modifiers.kinds(db, "1", "sword")


def found(known, *lines):
    return [(mod.lines, mod.generation, mod.tier, mod.hard, mod.about) for mod in modifiers.read([line if isinstance(line, tuple) else (line, "") for line in lines], known)]


def test_each_line_gets_its_tier_and_how_hard_it_is(known):
    assert found(known, "80% increased Physical Damage", "+60 to Accuracy Rating", "Corrupted") == [
        (["80% increased Physical Damage"], "prefix", 1, 1, False), (["+60 to Accuracy Rating"], "suffix", 1, 0, False)]


def test_what_does_not_roll_says_where_it_comes_from(known):
    mods = modifiers.read([("+3 to Level of all Attack Skills", "crafted"), ("7% increased Dread", "desecrated"), ("Trigger Chunks on kill", ""), ("Unheard of", "")], known)
    assert [(mod.source, mod.hard, mod.generation) for mod in mods] == [("essence", 2, "suffix"), ("desecrated", 2, "suffix"), ("special", 2, "suffix"), ("", 0, "")]


def test_two_lines_can_be_one_modifier(known):
    # In any order, but only when Path of Building marks them the same way
    assert found(known, ("+30 to Accuracy Rating", "fractured"), ("20% increased Physical Damage", "fractured")) == [
        (["20% increased Physical Damage", "+30 to Accuracy Rating"], "prefix", 1, 0, False)]
    assert len(found(known, ("+30 to Accuracy Rating", "fractured"), ("20% increased Physical Damage", ""))) == 2


def test_one_line_can_be_two_modifiers(known):
    both, alone = modifiers.read([("110% increased Physical Damage", ""), ("+10 to Accuracy Rating", "")], known)
    assert both.about and alone.about and len(both.lines) == 2 and alone.lines[0].endswith("% increased Physical Damage")
    assert sum(int(mod.lines[0].split("%")[0]) for mod in (both, alone)) == 110


def test_stronger_than_any_roll_is_the_best_tier(known):
    assert found(known, "140% increased Physical Damage") == [(["140% increased Physical Damage"], "prefix", 1, 1, False)]


def test_a_line_shared_by_two_modifiers_has_one_number():
    class Site:
        def fetch(self, source, path=""):
            return b"[]"

    db = connect(":memory:")
    db.execute("INSERT INTO game_versions VALUES ('1', 'now')")
    db.execute("INSERT INTO bases VALUES ('1', 'b', 'B', 'Ring', 'item', 'released', 1, '{}', '{}', '[]', '[]', '[]', 'ring')")
    for mod, text, names in (("One", "+(1-2) to Armour", ["armour"]), ("Two", "+(1-2) to Armour\n+(1-2) Odd", ["armour", "odd"])):
        db.execute("INSERT INTO mods VALUES ('1', ?, '', 'item', 'prefix', ?, 1, ?, ?)", (mod, mod, text, json.dumps([{"id": name} for name in names])))
        db.execute("INSERT INTO pool_mods VALUES ('1', 'ring', 'prefix', ?, ?, 1)", (mod, mod))
    trade.update(Site(), db, "1")
    assert [tuple(row) for row in db.execute("SELECT mod_id, line, code FROM trade_codes ORDER BY mod_id")] == [
        ("One", "# to armour", trade.code(["armour"])), ("Two", "# to armour", trade.code(["armour"]))]


def searched(url):
    return json.loads(unquote(url.split("?q=")[1]))["query"]


def test_a_planned_item_always_has_what_it_must():
    must, nice = [trade.Wanted(1, 100)], [trade.Wanted(2, 10), trade.Wanted(3, None), trade.Wanted(4, 8)]
    half = searched(trade.planned("L", 50, must, nice, 69, item_class="Ring"))["stats"]
    assert half[0] == {"type": "and", "filters": [{"id": "explicit.stat_1", "value": {"min": 50}}]}
    assert half[1]["type"] == "count" and half[1]["value"] == {"min": 1} and half[1]["filters"][1] == {"id": "explicit.stat_3"}
    assert [group["type"] for group in searched(trade.planned("L", 50, must + nice[:1], nice[1:]))["stats"]] == ["and"]      # already half of them


def test_either_of_two_will_do():
    one, two, three, plain = (trade.Wanted(code, 10) for code in (1, 2, 3, 4))
    stats = searched(trade.planned("L", 100, [], [plain], either=[[[one], [two, three]]], item_class="Ring"))["stats"]
    groups = [(group["type"], group.get("value"), [one["id"][-1] for one in group["filters"]]) for group in stats[1:]]
    # "1, or 2 with 3" is "1 or 2" and also "1 or 3"
    assert groups == [("count", {"min": 1}, ["1", "2"]), ("count", {"min": 1}, ["1", "3"]), ("count", {"min": 1}, ["4"])]
    # What is asked for anyway comes on top
    stats = searched(trade.planned("L", 100, [one], [], either=[[[trade.Wanted(1, 5)], [two]]]))["stats"]
    assert [one["value"]["min"] for one in stats[1]["filters"]] == [15, 10]


def test_a_choice_counts_as_one_modifier(client):  # noqa: F811
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        row = db.execute("SELECT name, pool FROM bases WHERE pool IS NOT NULL AND item_class = 'Two Hand Sword'").fetchone()
        lines = [line.replace("#", "5") for line in ("#% odd", "#% even", "#% third")]
        with db:
            version = db.execute("SELECT version FROM bases LIMIT 1").fetchone()[0]
            db.executemany("INSERT INTO trade_codes VALUES (?, ?, ?, ?)", [(version, f"T{n}", trade.family(line), n) for n, line in enumerate(lines, 901)])
    ask = lambda mods: client.post("/api/plan", json={"share": 50, "base": row["name"], "mods": mods}).json()
    odd, even, third = ({"lines": [line]} for line in lines)
    found = ask([{**odd, "alternatives": [even]}, third])
    assert (found["mods"], found["needs"]) == (2, 1)
    assert [[one["id"] for one in group["filters"]] for group in searched(found["url"])["stats"]] == [[], ["explicit.stat_901", "explicit.stat_902"]]
    # An alternative the site does not know leaves an ordinary modifier behind
    found = ask([{**odd, "alternatives": [{"lines": ["Unheard of"]}]}, third])
    assert found["left_out"] == ["Unheard of"] and searched(found["url"])["stats"][1]["value"] == {"min": 1} and len(searched(found["url"])["stats"][1]["filters"]) == 2


def test_the_plan_is_searched_by_class_or_by_base(client):  # noqa: F811
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        base = next(row["name"] for row in db.execute("SELECT name, item_class FROM bases WHERE pool IS NOT NULL") if row["item_class"] in trade.CATEGORIES)
    body = {"share": 80, "level": 69, "base": base, "mods": [{"lines": ["Nothing we know"]}]}
    any_of_them, only = client.post("/api/plan", json=body).json(), client.post("/api/plan", json={**body, "only_base": True}).json()
    assert "type" not in searched(any_of_them["url"]) and searched(only["url"])["type"] == base == only["only"]
    assert any_of_them["left_out"] == ["Nothing we know"] and any_of_them["mods"] == 0
    assert client.post("/api/plan", json={**body, "base": "No such base"}).status_code == 404
    assert client.post("/api/plan", json={**body, "share": 10}).status_code == 422


def test_the_rows_start_with_what_most_of_the_others_have():
    def mod(text, **more):
        return modifiers.Mod([text], "prefix", **more)

    rows = gear._modifier_rows([[mod("5 to Own")], [mod("10% Common"), mod("7 Rare", source="essence")], [mod("20% Common"), mod("3 Plain")]])
    assert [(row["text"], row["count"], row["hard"]) for row in rows] == [("#% Common", 2, 0), ("# Rare", 1, 2), ("# Plain", 1, 0), ("# to Own", 0, 0)]
    assert [cell and cell["amount"] for cell in rows[0]["cells"]] == [None, "10%", "20%"]


def test_words_for_item_classes():
    assert [gear.class_words(name) for name in ("Two Hand Sword", "TowerShield", "Body Armour")] == ["two-handed sword", "shield", "body armour"]
    assert Item("RARE", "A", "B", []).own == []


def test_gear_plan_keeps_character_level_cap_and_next_closest_base_level(client):  # noqa: F811
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        row = db.execute("SELECT name, requirements FROM bases WHERE pool IS NOT NULL AND item_class = 'Two Hand Sword' LIMIT 1").fetchone()
    base = row["name"]
    # Level 80 (at/above top base level in fixture) still keeps the req_filters.lvl.max cap
    at_80 = client.post("/api/plan", json={"share": 80, "level": 80, "base": base, "mods": []}).json()
    assert at_80["max_level"] == 80
    assert searched(at_80["url"])["filters"]["req_filters"] == {"filters": {"lvl": {"max": 80}}}

    # Level 75 with an exact higher-level base caps at that base's required level (next closest), never uncapped
    req_lvl = (json.loads(row["requirements"] or "null") or {}).get("level", 0)
    if req_lvl > 50:
        below = client.post("/api/plan", json={"share": 100, "level": 50, "base": base, "only_base": True, "mods": []}).json()
        assert below["needs_level"] == req_lvl and below["max_level"] == req_lvl
        assert searched(below["url"])["filters"]["req_filters"] == {"filters": {"lvl": {"max": req_lvl}}}

    # Uncapped ("Any") omits req_filters
    any_lvl = client.post("/api/plan", json={"share": 80, "level": None, "base": base, "mods": []}).json()
    assert any_lvl["max_level"] is None
    assert "req_filters" not in searched(any_lvl["url"]).get("filters", {})


def test_a_unique_plan_pins_the_item_and_sends_the_chosen_item_filters(client):  # noqa: F811
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        row = db.execute("SELECT name FROM bases WHERE pool IS NOT NULL AND item_class = 'Helmet' LIMIT 1").fetchone()
        if row is None:
            row = db.execute("SELECT name FROM bases WHERE pool IS NOT NULL LIMIT 1").fetchone()
        version = db.execute("SELECT version FROM game_versions LIMIT 1").fetchone()[0]
        with db:
            db.executemany("INSERT OR REPLACE INTO special_trade_codes VALUES (?, ?, ?, ?)", [
                (version, "UniqueLessEnemies", "require # fewer enemies to be surrounded", 2267564181),
                (version, "CorruptionSpirit", "# to spirit", 3981240776),
            ])
    base = row["name"]
    body = {"share": 80, "level": 69, "base": base, "unique": "Constricting Command",
            "corrupted": True, "quality": 20, "open_sockets": 1,
            "mods": [{"lines": ["Require 4 fewer enemies to be Surrounded"], "base": base},
                     {"lines": ["+27 to Spirit"], "base": base}]}
    found = client.post("/api/plan", json=body).json()
    query = searched(found["url"])
    assert query["name"] == "Constricting Command" and query["type"] == base
    assert query["stats"][1]["filters"] == [
        {"id": "explicit.stat_2267564181", "value": {"max": -3.2}},
        {"id": "explicit.stat_3981240776", "value": {"min": 21.6}},
    ]
    assert query["filters"]["misc_filters"]["filters"]["corrupted"] == {"option": "true"}
    assert query["filters"]["type_filters"]["filters"]["quality"] == {"min": 20}
    assert query["filters"]["equipment_filters"]["filters"]["rune_sockets"] == {"min": 1}
    assert query["filters"]["req_filters"]["filters"]["lvl"]["max"] == 69
    clean = client.post("/api/plan", json={**body, "level": 70, "corrupted": False, "quality": None, "open_sockets": None, "mods": []}).json()
    cq = searched(clean["url"])
    assert cq["name"] == "Constricting Command" and cq["filters"]["misc_filters"]["filters"]["corrupted"] == {"option": "false"}
    assert "quality" not in cq["filters"].get("type_filters", {}).get("filters", {}) and "equipment_filters" not in cq["filters"]
    for bad in ({"quality": 101}, {"open_sockets": -1}):
        assert client.post("/api/plan", json={**body, **bad}).status_code == 422


def test_an_anointed_amulet_modifier_is_searchable_with_its_enchant_stat(client):  # noqa: F811
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        base = db.execute("SELECT name FROM bases WHERE pool IS NOT NULL LIMIT 1").fetchone()
    assert base is not None
    found = client.post("/api/plan", json={"share": 100, "level": 75, "base": base["name"],
                                           "mods": [{"lines": ["Allocates Killer Instinct"], "base": base["name"]}]}).json()
    assert (found["mods"], found["needs"], found["left_out"]) == (1, 1, [])
    query = searched(found["url"])
    assert query["stats"][1]["filters"] == [{"id": "enchant.stat_2954116742|56453"}]
    assert "name" not in query and "category" in query["filters"]["type_filters"]["filters"]
