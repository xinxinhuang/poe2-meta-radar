import json
from urllib.parse import parse_qs, unquote, urlsplit

from radar import builds, trade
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
