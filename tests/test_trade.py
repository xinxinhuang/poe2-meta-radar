import json
from urllib.parse import parse_qs, unquote, urlsplit

from radar import builds, trade
from radar.db import connect
from radar.paths import BUILDS_DIR


def opened(link):
    """The league and search a link carries."""
    parts = urlsplit(link)
    assert parts.scheme == "https" and parts.netloc == "www.pathofexile.com"
    return unquote(parts.path), json.loads(parse_qs(parts.query)["q"][0])


def test_a_unique_is_searched_by_name_and_base():
    path, search = opened(trade.unique("My League", "Doedre's Damning", "Ring & Co"))
    assert path == "/trade2/search/poe2/My League"
    assert (search["query"]["name"], search["query"]["type"]) == ("Doedre's Damning", "Ring & Co")
    assert "type" not in opened(trade.unique("L", "Unknown", ""))[1]["query"]


def test_modifiers_are_searched_on_one_item_class():
    query = opened(trade.mods("L", "Two Hand Sword", ["explicit.stat_1", "explicit.stat_2"]))[1]["query"]
    assert [f["id"] for f in query["stats"][0]["filters"]] == ["explicit.stat_1", "explicit.stat_2"]
    assert query["filters"]["type_filters"]["filters"]["category"]["option"] == "weapon.twosword"


def test_every_kind_of_gear_the_build_wears_can_be_searched():
    assert set(builds.load(BUILDS_DIR / "eviscerate.yaml").gear) <= set(trade.CATEGORIES)


def test_a_level_keeps_out_what_needs_more():
    limit = {"filters": {"lvl": {"max": 67}}}
    for link in (trade.base("L", "Greatsword", 67), trade.unique("L", "A", "B", 67), trade.mods("L", "Two Hand Sword", ["x"], 67),
                 trade.stronger("L", "Two Hand Sword", 106.7, 67)):
        assert opened(link)[1]["query"]["filters"]["req_filters"] == limit
    assert "req_filters" not in opened(trade.base("L", "Greatsword"))[1]["query"]["filters"]


def test_stronger_weapons_are_searched_by_damage():
    filters = opened(trade.stronger("L", "Two Hand Sword", 106.7))[1]["query"]["filters"]
    assert filters["equipment_filters"]["filters"]["pdps"]["min"] == 107


def test_modifier_numbers_match_the_ones_the_site_uses():
    known = {("base_maximum_life",): 3299347043, ("base_fire_damage_resistance_%",): 3372524247, ("local_attack_speed_+%",): 210067635,
             ("local_minimum_added_physical_damage", "local_maximum_added_physical_damage"): 1940865751,
             ("local_physical_damage_+%", "local_weapon_no_physical_damage"): 1509134228, ("melee_skill_gem_level_+",): 9187492}
    assert {stats: trade.code(list(stats)) for stats in known} == known


def test_wording_is_compared_without_its_numbers():
    assert trade.family("+26 to Dexterity") == trade.family("+(15-17) to Dexterity") == "# to dexterity"
    assert trade.family("Adds 4 to 6.5 Fire Damage") == "adds # to # fire damage"


def test_what_the_item_can_roll_decides_between_two_numbers():
    db = connect(":memory:")
    db.execute("INSERT INTO game_versions VALUES ('1', 'now')")
    for mod, line, number, pool in (("Own", "#% speed", 1, "sword"), ("All", "#% speed", 2, "gloves"), ("Life", "# life", 3, "gloves")):
        db.execute("INSERT INTO trade_codes VALUES ('1', ?, ?, ?)", (mod, line, number))
        db.execute("INSERT INTO pool_mods VALUES ('1', ?, 'suffix', 'F', ?, 1)", (pool, mod))
    assert trade.codes(db, "1", "sword") == {"#% speed": 1, "# life": 3}
    assert trade.codes(db, "1", "gloves") == {"#% speed": 2, "# life": 3}
    assert trade.codes(db, "1", None) == {"# life": 3}


def test_only_modifiers_an_item_can_roll_get_a_number():
    class Site:
        asked = []

        def fetch(self, source, path=""):
            self.asked.append(path)
            return json.dumps([{"English": [], "ids": ["low", "high"]}]).encode()

    db = connect(":memory:")
    db.execute("INSERT INTO game_versions VALUES ('1', 'now')")
    db.execute("""INSERT INTO bases VALUES ('1', 'b', 'B', 'Ring', 'item', 'released', 1, '{}', '{}', '[]', '[]', '[]', 'ring')""")
    for mod, domain, text, names in (("Damage", "item", "Adds (1-2) to (3-4) Damage", ["low", "high"]), ("Old", "item", "(1-2) Old", ["old"]),
                                     ("Dark", "desecrated", "(1-2) Dark", ["dark"]), ("Both", "item", "(1-2) A\n(1-2) B", ["a", "b"])):
        db.execute("INSERT INTO mods VALUES ('1', ?, '', ?, 'prefix', 'F', 1, ?, ?)", (mod, domain, text, json.dumps([{"id": name} for name in names])))
        if mod in ("Damage", "Both"):
            db.execute("INSERT INTO pool_mods VALUES ('1', 'ring', 'prefix', 'F', ?, 1)", (mod,))
    trade.update(Site(), db, "1")
    trade.update(Site(), db, "1")
    assert dict(db.execute("SELECT line, code FROM trade_codes").fetchall()) == {"adds # to # damage": trade.code(["low", "high"]), "# dark": trade.code(["dark"])}
    assert Site.asked == ["stat_translations/stat_descriptions.min.json"]


def test_something_similar_is_searched_by_share():
    known = {"# to maximum life": 1, "adds # to # cold damage": 2, "#% to fire resistance": 3, "#% reduced cost": 4}
    mods = trade.wanted(["+101 to maximum Life", "Adds 10 to 20 Cold Damage", "+20% to Fire Resistance", "+10% to Fire Resistance", "15% reduced Cost", "Corrupted"], known)
    assert [(mod.code, mod.amount) for mod in mods] == [(1, 101), (2, 15), (3, 30)]
    assert trade.wanted(["-11% to Fire Resistance"], known) == []

    query = opened(trade.similar("L", 50, mods, 69, item_class="Ring"))[1]["query"]
    assert query["stats"] == [{"type": "count", "value": {"min": 2}, "filters": [
        {"id": "explicit.stat_1", "value": {"min": 50.5}}, {"id": "explicit.stat_2", "value": {"min": 7.5}}, {"id": "explicit.stat_3", "value": {"min": 15}}]}]
    assert query["filters"]["type_filters"]["filters"]["category"]["option"] == "accessory.ring" and query["filters"]["req_filters"]["filters"]["lvl"]["max"] == 69
    same = opened(trade.similar("L", 100, mods, base="Gold Ring"))[1]["query"]
    assert same["type"] == "Gold Ring" and same["stats"][0]["value"]["min"] == 3 and same["stats"][0]["filters"][0]["value"]["min"] == 101
    assert opened(trade.similar("L", 80, [], name="Mageblood", base="Utility Belt"))[1]["query"]["stats"] == [{"type": "and", "filters": []}]


def test_unique_and_corruption_codes_stay_out_of_the_ordinary_table():
    class Site:
        asked = []

        def fetch(self, source, path=""):
            self.asked.append(path)
            return json.dumps([{"English": [], "ids": ["offset"]}]).encode()

    db = connect(":memory:")
    db.execute("INSERT INTO game_versions VALUES ('1', 'now')")
    for mod_id, generation, text, stat in (
        ("Key", "unique", "Require (4-2) fewer enemies", "offset"),
        ("Spirit", "corrupted", "+(20-30) to Spirit", "spirit"),
        ("Odd", "unique", "(1-2) Shared wording", "other"),
        ("Odd2", "corrupted", "(1-2) Shared wording", "another"),
    ):
        db.execute("INSERT INTO mods VALUES ('1', ?, '', 'item', ?, 'F', 1, ?, ?)", (mod_id, generation, text, json.dumps([{"id": stat}])))
    trade.update(Site(), db, "1")
    trade.update(Site(), db, "1")
    assert Site.asked == ["stat_translations/stat_descriptions.min.json"]
    assert db.execute("SELECT COUNT(*) FROM trade_codes").fetchone()[0] == 0
    known = trade.codes(db, "1", "helmet")
    assert known["require # fewer enemies"] == trade.code(["offset"])
    assert known["# to spirit"] == trade.code(["spirit"])
    assert "#% shared wording" not in known


def test_a_unique_plan_can_be_pinned_and_filtered_by_corruption_quality_and_open_sockets():
    wanted = [trade.Wanted(2267564181, 4, inverted=True)]
    url = trade.planned("L", 80, [], wanted, 75, name="Constricting Command", base="Viper Cap",
                        corrupted=True, quality=20, open_sockets=1)
    query = opened(url)[1]["query"]
    assert query["name"] == "Constricting Command" and query["type"] == "Viper Cap"
    assert query["stats"][1]["filters"] == [{"id": "explicit.stat_2267564181", "value": {"max": -3.2}}]
    assert query["filters"]["misc_filters"]["filters"]["corrupted"] == {"option": "true"}
    assert query["filters"]["type_filters"]["filters"]["quality"] == {"min": 20}
    assert query["filters"]["equipment_filters"]["filters"]["rune_sockets"] == {"min": 1}
    clean = opened(trade.planned("L", 100, [], [], 75, name="Constricting Command", base="Viper Cap", corrupted=False))[1]["query"]
    assert clean["filters"] == {"misc_filters": {"filters": {"corrupted": {"option": "false"}}}, "req_filters": {"filters": {"lvl": {"max": 75}}}}
    assert opened(trade.planned("L", 100, [], [], 75, name="Constricting Command", base="Viper Cap", quality=0, open_sockets=0))[1]["query"]["filters"] == {"req_filters": {"filters": {"lvl": {"max": 75}}}}
