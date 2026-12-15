from datetime import datetime, timezone

import pytest

from radar import neversink
from radar.db import connect
from radar.neversink import FilterChanged, item, judge, parse
from radar.sources import SourceList

FILTER = """
#Show
#   BaseType == "Commented Out"
Show # a note
    Rarity Rare
    SetFontSize 40
    Continue
Show
    Class == "Bucklers"
    BaseType == "Desert Buckler" "#1 Buckler"
    ItemLevel >= 75
    PlayEffect Red
Hide
    Rarity Normal Magic
    AreaLevel >= 65
Show
"""


def verdict(name, rarity, level, text=FILTER):
    found = judge(parse(text), item(name, "Bucklers", rarity, level))
    return found.state, found.by_name


@pytest.mark.parametrize("drop, expected", [
    (("Desert Buckler", "Normal", 80), ("highlighted", True)),
    (("Desert Buckler", "Normal", 70), ("hidden", False)),     # named, but only from level 75
    (("#1 Buckler", "Normal", 80), ("highlighted", True)),     # a # inside quotes is not a note
    (("Leather Buckler", "Magic", 80), ("hidden", False)),
    (("Leather Buckler", "Magic", 20), ("shown", False)),
    (("Leather Buckler", "Rare", 80), ("shown", False)),       # carried on past Continue
    (("Commented Out", "Normal", 80), ("hidden", False)),
])
def test_rules_run_top_to_bottom_like_the_game(drop, expected):
    assert verdict(*drop) == expected


def test_partial_names_only_count_without_the_exact_sign():
    assert verdict("Desert Buckler", "Rare", 80, 'Hide\n BaseType "Desert"\n') == ("hidden", True)
    assert verdict("Desert Buckler", "Rare", 80, 'Hide\n BaseType == "Desert"\n') == ("shown", False)


def test_rarity_can_be_compared():
    assert verdict("X", "Rare", 1, "Hide\n Rarity >= Rare\n")[0] == "hidden"
    assert verdict("X", "Magic", 1, "Hide\n Rarity >= Rare\n")[0] == "shown"


def test_an_unknown_condition_stops_instead_of_guessing():
    with pytest.raises(FilterChanged, match="NewThing"):
        verdict("X", "Rare", 1, "Show\n NewThing True\n")
    with pytest.raises(FilterChanged):
        parse("<html>not a filter</html>")


def test_the_filter_is_fetched_once_a_day():
    db = connect(":memory:")
    sources = SourceList.model_validate({
        "collector": {"user_agent": "t", "stop_for_day_on": []},
        "league": {"name": "L", "prices_from": datetime(2026, 12, 11, tzinfo=timezone.utc)},
        "sources": {"neversink_filter": {"status": "automatic", "base_url": "https://filter.test/", "file": "a.filter"}}})
    now = datetime(2026, 12, 15, 14, tzinfo=timezone.utc)

    class Site:
        asked = 0

        def fetch(self, source, path):
            self.asked += 1
            columns = [row[1] for row in db.execute("PRAGMA table_info(fetch_log)")]
            values = {"source": source, "url": path, "status": 200, "fetched_at": now.isoformat()}
            used = [c for c in columns if c in values]
            db.execute(f"INSERT INTO fetch_log ({','.join(used)}) VALUES ({','.join('?' * len(used))})", [values[c] for c in used])
            return FILTER.encode()

    site = Site()
    assert neversink.update(site, db, sources, now) == "up to date"
    assert neversink.update(site, db, sources, now) == "already checked today" and site.asked == 1
    assert neversink.update(site, db, sources, now.replace(day=16)) == "up to date" and site.asked == 2


def game_folder(tmp_path, chosen, text="#name:Mine\n# TYPE:     2-SEMI-STRICT\nHide\n Rarity Rare\n"):
    (tmp_path / "OnlineFilters").mkdir()
    (tmp_path / "OnlineFilters" / "abc").write_text(text, encoding="utf-8")
    (tmp_path / "poe2_production_Config.ini").write_text(f"[UI]\nitem_filter={chosen}\nitem_filter_loaded_successfully=x\n")
    return tmp_path


def test_the_filter_selected_in_the_game_is_used(tmp_path):
    rules, label = neversink.own_filter([tmp_path / "missing", game_folder(tmp_path, "abc")])
    assert label == "your filter Mine (2-SEMI-STRICT)"
    assert judge(rules, item("X", "Bucklers", "Rare", 80)).state == "hidden"


@pytest.mark.parametrize("chosen", ["", "gone", "../poe2_production_Config.ini/nope"])
def test_no_usable_choice_falls_back(tmp_path, chosen):
    assert neversink.own_filter([game_folder(tmp_path, chosen)]) is None
