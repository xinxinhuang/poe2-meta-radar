import base64
import hashlib
import json
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from radar import jobs, prices
from radar.collector import FetchFailed
from radar.db import MIGRATIONS, connect
from radar.prices import CHAOS, DIVINE, EXALTED, HOUR
from radar.sources import League, SourceList, load_sources

LAUNCH = int(datetime(2026, 12, 11, tzinfo=timezone.utc).timestamp())
LEAGUE = League(name="Test League", prices_from=datetime(2026, 12, 11, tzinfo=timezone.utc))


def at(hours, minutes=5):
    return datetime.fromtimestamp(LAUNCH + hours * HOUR + minutes * 60, timezone.utc)


def market(a, b, traded_a, traded_b, league="Test League"):
    both = lambda x, y: {a: x, b: y}
    return {"league": league, "market_pair": [a, b], "volume_traded": both(traded_a, traded_b),
            "lowest_ratio": both(1, 1), "highest_ratio": both(1, 1)}


class FakeSite:
    """Stands in for the collector. Hours listed in `unfinished` point back at themselves."""

    def __init__(self, markets=(), unfinished=(), uniques=None, broken=()):
        self.markets, self.unfinished, self.uniques, self.broken = list(markets), set(unfinished), uniques, set(broken)
        self.asked, self._folder = [], tempfile.TemporaryDirectory()
        self.raw_dir = Path(self._folder.name)

    def fetch(self, source, path="", params=None, keep=True):
        self.asked.append(path)
        if source in self.broken:
            raise FetchFailed(f"{source} is down")
        if source == "ggg_currency_exchange":
            hour = int(path)
            done = hour not in self.unfinished
            return json.dumps({"next_change_id": hour + HOUR if done else hour, "markets": self.markets if done else []}).encode()
        if source == "poe_ninja_economy":
            return json.dumps(self.uniques).encode()
        if source == "neversink_filter":
            return b"Show\n  Rarity Rare\n"
        return b"<title>RePoE - PoE2 version 1.0.0.4</title>"


def uniques(divine=0.5, primary="divine"):
    return {"core": {"primary": primary, "rates": {"exalted": 200}},
            "lines": [{"itemId": "Greentusk Sanctuary Sword", "name": "Greentusk", "baseType": "Sanctuary Sword",
                       "primaryValue": divine, "listingCount": 10}]}


def icon_url(folder="2DItems/Armours/Gloves/Uniques/Darkreach"):
    """A poe.ninja icon address in the shape its economy lists use."""
    token = base64.urlsafe_b64encode(json.dumps(
        [25, 14, {"f": folder, "w": 2, "h": 2, "scale": 1, "realm": "poe2"}]).encode()).decode().rstrip("=")
    return f"https://web.poecdn.com/gen/image/{token}/0123456789/Darkreach.png"


@pytest.fixture
def db():
    return connect(":memory:")


def test_missed_runs_are_caught_up_without_gaps(db):
    site = FakeSite([market(DIVINE, EXALTED, 10, 2000)])
    assert prices.collect_exchange(site, db, LEAGUE, at(3)) == 3
    site.asked.clear()
    # The PC was off for two days.
    assert prices.collect_exchange(site, db, LEAGUE, at(51)) == 48
    assert site.asked[0] == str(LAUNCH + 3 * HOUR)
    assert prices.missing_hours(db, LEAGUE, at(51)) == []


def test_interrupted_catch_up_resumes_where_it_stopped(db):
    class Drops(FakeSite):
        def fetch(self, source, path="", **rest):
            if path == str(LAUNCH + 2 * HOUR):
                raise FetchFailed("offline")
            return super().fetch(source, path, **rest)

    with pytest.raises(FetchFailed):
        prices.collect_exchange(Drops(), db, LEAGUE, at(5))
    site = FakeSite()
    assert prices.collect_exchange(site, db, LEAGUE, at(5)) == 3
    assert site.asked[0] == str(LAUNCH + 2 * HOUR)


def test_a_removed_hour_is_recorded_and_later_hours_are_still_fetched(db):
    class Gone(FakeSite):
        def fetch(self, source, path="", **rest):
            if source == "ggg_currency_exchange" and path == str(LAUNCH + HOUR):
                raise FetchFailed("GGG no longer has this hour", 404)
            return super().fetch(source, path, **rest)

    site = Gone([market(DIVINE, EXALTED, 10, 2000)])
    assert prices.collect_exchange(site, db, LEAGUE, at(4)) == 3
    assert site.asked == [str(LAUNCH + hour * HOUR) for hour in (0, 2, 3)]
    assert prices.missing_hours(db, LEAGUE, at(4)) == []
    assert [(row["hour"], row["reason"]) for row in prices.exchange_gaps(db, LEAGUE.name)] == [
        (LAUNCH + HOUR, "HTTP 404")]


def test_a_transient_failure_is_not_recorded_as_a_permanent_gap(db):
    class Down(FakeSite):
        def fetch(self, source, path="", **rest):
            if source == "ggg_currency_exchange" and path == str(LAUNCH + HOUR):
                raise FetchFailed("server error", 500)
            return super().fetch(source, path, **rest)

    with pytest.raises(FetchFailed):
        prices.collect_exchange(Down(), db, LEAGUE, at(3))
    assert prices.exchange_gaps(db, LEAGUE.name) == []
    assert prices.missing_hours(db, LEAGUE, at(3)) == [LAUNCH + HOUR, LAUNCH + 2 * HOUR]


def test_unfinished_hour_is_left_for_the_next_run(db):
    last = LAUNCH + 2 * HOUR
    assert prices.collect_exchange(FakeSite(unfinished=[last]), db, LEAGUE, at(3)) == 2
    assert prices.missing_hours(db, LEAGUE, at(3)) == [last]
    assert prices.collect_exchange(FakeSite(), db, LEAGUE, at(3)) == 1


def test_current_hour_is_never_requested(db):
    site = FakeSite()
    prices.collect_exchange(site, db, LEAGUE, at(2, minutes=59))
    assert str(LAUNCH + 2 * HOUR) not in site.asked


def test_other_leagues_and_idle_markets_are_not_stored(db):
    site = FakeSite([market(DIVINE, EXALTED, 10, 2000), market(CHAOS, EXALTED, 0, 0),
                     market(CHAOS, DIVINE, 5, 5, league="Standard")])
    prices.collect_exchange(site, db, LEAGUE, at(1))
    assert db.execute("SELECT count(*) FROM exchange_trades").fetchone()[0] == 1


def test_a_vanished_league_is_reported(db):
    prices.collect_exchange(FakeSite([market(DIVINE, EXALTED, 1, 200)]), db, LEAGUE, at(1))
    with pytest.raises(prices.PricesRefused):
        prices.collect_exchange(FakeSite([market(DIVINE, EXALTED, 1, 200, league="Next League")]), db, LEAGUE, at(2))


@pytest.mark.parametrize("pair", [("Rune", DIVINE, 4, 2), (DIVINE, "Rune", 2, 4)])
def test_price_converts_to_exalted_in_either_order(db, pair):
    # 4 runes for 2 Divine, with Divine at 200 Exalted: one rune is 100 Exalted.
    prices.collect_exchange(FakeSite([market(*pair), market(EXALTED, DIVINE, 2000, 10)]), db, LEAGUE, at(1))
    assert prices.exchange_history(db, LEAGUE.name, "Rune") == [prices.Point(LAUNCH, 100, 0.5, 4)]
    assert prices.exchange_history(db, LEAGUE.name, EXALTED)[0].divine == 1 / 200
    assert prices.exchange_history(db, LEAGUE.name, "Unknown") == []


def test_price_uses_the_busiest_currency(db):
    site = FakeSite([market("Rune", EXALTED, 1, 999), market("Rune", DIVINE, 400, 200), market(DIVINE, EXALTED, 10, 2000)])
    prices.collect_exchange(site, db, LEAGUE, at(1))
    assert prices.exchange_history(db, LEAGUE.name, "Rune")[0].exalted == 100


def test_a_few_overpriced_trades_do_not_set_the_price(db):
    site = FakeSite([market("Orb", EXALTED, 8000, 800), market("Orb", DIVINE, 100, 20), market(DIVINE, EXALTED, 10, 2000)])
    prices.collect_exchange(site, db, LEAGUE, at(1))
    assert prices.exchange_history(db, LEAGUE.name, "Orb")[0].exalted == 0.1


def test_main_currency_is_priced_directly(db):
    site = FakeSite([market(DIVINE, EXALTED, 10, 2000), market(DIVINE, CHAOS, 500, 15000), market(CHAOS, EXALTED, 10, 90)])
    prices.collect_exchange(site, db, LEAGUE, at(1))
    assert prices.exchange_history(db, LEAGUE.name, DIVINE)[0].exalted == 200


def test_quiet_hours_are_skipped_and_rates_carry_over(db):
    busy, quiet, last = [market(DIVINE, EXALTED, 1, 200), market("Rune", DIVINE, 2, 1)], [], [market("Rune", DIVINE, 4, 1)]
    for hour, markets in enumerate((busy, quiet, last), start=1):
        prices.collect_exchange(FakeSite(markets), db, LEAGUE, at(hour))
    points = prices.exchange_history(db, LEAGUE.name, "Rune")
    assert [(p.time - LAUNCH) // HOUR for p in points] == [0, 2]
    assert [p.exalted for p in points] == [100, 50]


def test_unique_history_looks_back_with_marked_estimates(db):
    data = uniques(0.2)
    data["lines"][0]["sparkLine"] = {"data": [None, 0, -50, -80]}
    prices.collect_uniques(FakeSite(uniques=data), db, LEAGUE, ["UniqueWeapons"], at(96))
    points = prices.unique_history(db, LEAGUE.name, "Greentusk Sanctuary Sword")
    assert [(p.time, round(p.divine, 6), p.estimated) for p in points] == [
        (int(at(48).timestamp()), 1.0, True), (int(at(72).timestamp()), 0.5, True), (int(at(96).timestamp()), 0.2, False)]
    assert [p.exalted for p in points][:2] == [None, None]


def test_unique_prices_keep_history_but_not_duplicates(db):
    collect = lambda data, hour: prices.collect_uniques(FakeSite(uniques=data), db, LEAGUE, ["UniqueWeapons"], at(hour))
    assert [collect(uniques(0.5), 8), collect(uniques(0.5), 14), collect(uniques(0.2), 20)] == [1, 0, 1]
    assert [r["divine"] for r in db.execute("SELECT divine FROM unique_prices ORDER BY snapshot")] == [0.5, 0.2]
    found = prices.find_uniques(db, LEAGUE.name, "greentusk")
    assert [row["divine"] for row in found] == [0.2]
    assert db.execute("SELECT last_checked_at FROM unique_snapshots WHERE id = 1").fetchone()[0] == at(14).isoformat(timespec="seconds")


def test_a_unique_icon_address_fills_the_art_path_repoe_has_not_named(db):
    with db:
        db.execute("INSERT INTO game_versions VALUES ('1.0', 'now')")
    data = uniques()
    data["lines"][0]["icon"] = icon_url()
    prices.collect_uniques(FakeSite(uniques=data), db, LEAGUE, ["UniqueWeapons"], at(2))
    path = "Art/2DItems/Armours/Gloves/Uniques/Darkreach"
    assert db.execute("SELECT path FROM unique_icons WHERE name = 'Greentusk'").fetchone()[0] == path
    assert db.execute("SELECT path FROM art WHERE version = '1.0' AND kind = 'unique' AND id = 'Greentusk'").fetchone()[0] == path


def test_an_unchanged_list_still_remembers_its_icons(db):
    """A list first stored before icons were kept still names its pictures on the next run."""
    data = uniques()
    data["lines"][0]["icon"] = icon_url()
    content = json.dumps(data).encode()
    with db:
        db.execute("INSERT INTO game_versions VALUES ('1.0', 'now')")
        db.execute("INSERT INTO unique_snapshots (league, type, digest, collected_at, last_checked_at, exalted_per_divine) "
                   "VALUES (?, 'UniqueWeapons', ?, ?, ?, 200)", (LEAGUE.name, hashlib.sha256(content).hexdigest(),
                                                                  at(2).isoformat(), at(2).isoformat()))
    assert prices.collect_uniques(FakeSite(uniques=data), db, LEAGUE, ["UniqueWeapons"], at(8)) == 0
    assert db.execute("SELECT count(*) FROM unique_icons").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM art WHERE kind = 'unique' AND id = 'Greentusk'").fetchone()[0] == 1
    assert db.execute("SELECT last_checked_at FROM unique_snapshots").fetchone()[0] == at(8).isoformat(timespec="seconds")


@pytest.mark.parametrize("bad", [uniques(primary="chaos"), {"core": {"primary": "divine", "rates": {"exalted": 1}}, "lines": []}])
def test_strange_unique_data_is_refused(db, bad):
    with pytest.raises(prices.PricesRefused):
        prices.collect_uniques(FakeSite(uniques=bad), db, LEAGUE, ["UniqueWeapons"], at(1))
    assert db.execute("SELECT count(*) FROM unique_snapshots").fetchone()[0] == 0


def test_one_failed_source_does_not_stop_the_others(db):
    sources = SourceList.model_validate({
        "collector": {"user_agent": "t", "stop_for_day_on": []},
        "league": LEAGUE.model_dump(),
        "sources": {"poe_ninja_economy": {"status": "automatic", "unique_types": ["UniqueWeapons"]},
                    "neversink_filter": {"status": "automatic", "base_url": "https://filter.test/", "file": "a.filter"}},
    })
    db.execute("INSERT INTO game_versions VALUES ('1.0.0.4', 'now')")
    site = FakeSite([market(DIVINE, EXALTED, 1, 200)], uniques=uniques(), broken=["ggg_currency_exchange"])
    ok, lines = jobs.run_all(site, db, sources, lambda: at(2))
    assert not ok
    assert "FAILED" in lines[1] and lines[2] == "unique prices: 1 of 1 lists changed"
    assert db.execute("SELECT ok FROM runs").fetchone()[0] == 0


def test_an_older_database_is_upgraded_and_keeps_its_data(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(MIGRATIONS[0] + "PRAGMA user_version = 1;")
    old.execute("INSERT INTO game_versions VALUES ('1.0', 'now')")
    old.commit()
    old.close()
    db = connect(path)
    assert db.execute("SELECT version FROM game_versions").fetchone()[0] == "1.0"
    assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0


def test_contact_comes_from_the_setting_not_the_file(tmp_path, monkeypatch):
    file = tmp_path / "sources.yaml"
    file.write_text("collector: {user_agent: t, contact_setting: RADAR_TEST_CONTACT, stop_for_day_on: []}\n"
                    "sources:\n  a: {status: automatic, needs_contact: true}\n  b: {status: automatic}\n")
    assert load_sources(file).collector.contact is None
    monkeypatch.setenv("RADAR_TEST_CONTACT", "someone")
    sources = load_sources(file)
    assert sources.user_agent_for("a") == "t (contact: someone)"
    assert sources.user_agent_for("b") == "t"
