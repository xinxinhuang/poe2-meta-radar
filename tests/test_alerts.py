import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

from radar import alerts, pastleagues, patches, prices
from radar.db import MIGRATIONS, connect
from radar.pastleagues import DAY
from radar.sources import League
from test_prices import FakeSite, uniques

START = datetime(2026, 12, 11, 19, tzinfo=timezone.utc)
LEAGUE = League(name="Our League", prices_from=datetime(2026, 12, 11, tzinfo=timezone.utc), started=START)
SWORD = ("Greentusk", "Sanctuary Sword")


@pytest.fixture
def db():
    return connect(":memory:")


def earlier(db, *changes, first=1.0):
    """One earlier league for each change: the price on every day to 5, and the price from day 12 on."""
    with db:
        for number, change in enumerate(changes):
            db.execute("INSERT INTO past_leagues VALUES (?, ?)", (f"League {number}", number))
            db.executemany("INSERT INTO past_prices VALUES (?,?,?,?,?,?)",
                           [(f"League {number}", *SWORD, day, first if day < 12 else first * (1 + change), 50) for day in range(1, 20)])


def see(db, day, divine=2.0, listed=50):
    data = uniques(divine)
    data["lines"][0] |= {"listingCount": listed, "sparkLine": {"data": []}}
    prices.collect_uniques(FakeSite(uniques=data), db, LEAGUE, ["UniqueWeapons"], START + timedelta(days=day))


def said(db, announcements=()):
    alerts.update(db, LEAGUE, list(announcements))
    return [(row["kind"], row["call"], row["day"]) for row in db.execute("SELECT * FROM alerts ORDER BY id")]


@pytest.mark.parametrize("changes, expected", [((0.5, 0.3), True), ((0.5,), False), ((0.5, 0.1), False), ((0.5, 0.3, -0.5), False)])
def test_a_riser_must_have_risen_in_every_earlier_league_and_in_two(db, changes, expected):
    earlier(db, *changes)
    see(db, 5)
    assert said(db) == ([("riser", "rise", 5)] if expected else [])


def test_a_thin_or_cheap_item_raises_nothing(db):
    earlier(db, 0.5, 0.5)
    see(db, 5, listed=4)
    assert said(db) == []
    see(db, 5.1, divine=0.05)
    assert said(db) == []


def test_a_flood_compares_with_two_days_before(db):
    see(db, 3, listed=20)
    see(db, 5, listed=29)
    assert said(db) == []
    see(db, 5.2, listed=30)
    assert said(db) == [("flood", "fall", 5)]
    assert json.loads(db.execute("SELECT why FROM alerts").fetchone()[0]) == {"before": 20}


def test_the_same_alert_is_not_repeated_until_it_is_judged(db):
    earlier(db, 0.5, 0.5)
    see(db, 5)
    assert len(said(db)) == 1
    see(db, 6, divine=2.1)
    assert len(said(db)) == 1
    with db:      # the item keeps rising in earlier leagues, so it qualifies on day 12 as well
        db.execute("UPDATE past_prices SET divine = day")
    see(db, 12.5, divine=2.2)
    assert len(said(db)) == 2


def test_an_alert_is_judged_after_a_week_and_keeps_its_first_price(db):
    earlier(db, 0.5, 0.5)
    see(db, 5, divine=2)
    said(db)
    see(db, 6, divine=3)
    one, = alerts.page(db, LEAGUE, [])["alerts"]
    assert (one["done"], one["verdict"], one["change"], one["was"]["divine"]) == (False, None, 0.5, 2)
    see(db, 11.5, divine=1)
    see(db, 12.5, divine=9)      # after the judging day, so only the price on that day counts
    found = alerts.page(db, LEAGUE, [])
    one, = found["alerts"]
    assert (one["done"], one["verdict"], one["change"]) == (True, "right", 1.5)
    assert (found["score"]["riser"]["judged"], found["score"]["riser"]["right"]) == (1, 1)


@pytest.mark.parametrize("call, change, verdict", [("rise", 0.2, "right"), ("rise", -0.5, "wrong"), ("fall", -0.5, "right"), ("fall", 0.1, "flat"), ("", 0.9, "")])
def test_verdicts(call, change, verdict):
    assert alerts._verdict(call, change) == verdict


def test_the_record_judges_each_league_only_by_those_before_it(db):
    earlier(db, 0.5, 0.5, -0.5)
    found = alerts.record(pastleagues.curves(db))["4-7"]["riser"]
    assert found["called"]["cases"] == found["called"]["fell"] == 3      # days 5 to 7 of the third league; day 4 ends before the change
    assert found["called"]["items"] == 1


def test_announced_and_patched_uniques_are_news_once(db):
    known = patches.Announcement(id="a", posted=date(2026, 12, 16), title="T", url="https://x.test", says=[],
                                 uniques={"Greentusk": {"call": "rise", "why": "W"}})
    with db:
        db.execute("INSERT INTO patch_lines VALUES ('1.0.0b', '2026-12-14', 'Greentusk', 'Greentusk now works.')")
    see(db, 5)
    assert said(db, [known]) == [("patch", "", 5), ("announced", "rise", 5)]
    see(db, 13, divine=3)
    assert len(said(db, [known])) == 2


def test_one_unique_in_two_recent_patch_versions_gets_one_alert_for_each(db):
    with db:
        db.execute("INSERT INTO patch_lines VALUES ('1.0.0b', '2026-12-14', 'Greentusk', 'Greentusk now works.')")
        db.execute("INSERT INTO patch_lines VALUES ('1.0.0c', '2026-12-16', 'Greentusk', 'Greentusk works better.')")
    see(db, 5)
    assert said(db) == [("patch", "", 5), ("patch", "", 5)]
    refs = [row[0] for row in db.execute("SELECT ref FROM alerts ORDER BY id")]
    assert refs == ["1.0.0b", "1.0.0c"]
    see(db, 6, divine=2.1)          # both patches are still news, but each was said once already
    assert len(said(db)) == 2


def test_upgrading_keeps_existing_alerts_and_accepts_two_patch_refs(tmp_path):
    path = tmp_path / "radar.db"
    old = sqlite3.connect(path)
    # Recreate the schema just before the alerts table gained its `ref` column, whatever migrations follow it.
    before_alerts_next = next(number for number, script in enumerate(MIGRATIONS, start=1) if "CREATE TABLE alerts_next" in script) - 1
    for number, script in enumerate(MIGRATIONS[:before_alerts_next], start=1):
        old.executescript(script)
        old.execute(f"PRAGMA user_version = {number}")
    old.execute("INSERT INTO alerts VALUES (7, 'Our League', 'riser', '', 'rise', 'x', 'N', 'B', 100, 5, 2.0, 50, '{}')")
    old.commit()
    old.close()
    db = connect(path)
    assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    assert [tuple(row) for row in db.execute("SELECT id, kind, ref, raised_at FROM alerts")] == [(7, "riser", "", 100)]
    fields = "league, kind, ref, call, item_id, name, base, raised_at, day, divine, listings, why"
    for version in ("1.0.0b", "1.0.0c"):
        db.execute(f"INSERT INTO alerts ({fields}) VALUES ('L','patch',?,'','i','N','B',100,5,2.0,50,'{{}}')", (version,))
    db.commit()
    assert db.execute("SELECT count(*) FROM alerts WHERE kind = 'patch'").fetchone()[0] == 2
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(f"INSERT INTO alerts ({fields}) VALUES ('L','patch','1.0.0c','','i','N','B',100,5,2.0,50,'{{}}')")


def test_patch_lines_name_uniques_not_skills_of_the_same_name():
    page = """{{version
| patchdate = December 14, 2026
}}
===Bug Fixes===
* Fixed a bug where [[Briarpatch]] could not be supported.
* Fixed a client crash with the Greentusk Unique Sword.
* Fixed a bug where the {{il|page=Briarpatch}} Unique Ring and {{il|Rite of Passage}} did nothing.<ref name="a">x</ref>
===Unique Items===
* '''Reworked''' [[Greentusk|Greentusk]]."""
    assert patches._released(page) == "2026-12-14"
    assert patches.lines_about(page, ["Briarpatch", "Rite of Passage", "Greentusk"]) == [
        ("Briarpatch", "Fixed a bug where the Briarpatch Unique Ring and Rite of Passage did nothing."),
        ("Rite of Passage", "Fixed a bug where the Briarpatch Unique Ring and Rite of Passage did nothing."),
        ("Greentusk", "Reworked Greentusk.")]


def test_the_wiki_answering_differently_is_refused(db):
    class Wiki:
        def fetch(self, *_, **__):
            return b'{"error": {}}'
    with pytest.raises(patches.NotesChanged):
        patches.update(Wiki(), db)


def test_the_announcements_file_is_valid_and_a_mistake_is_named(tmp_path):
    from radar.paths import ANNOUNCED_FILE
    assert patches.announced(ANNOUNCED_FILE)
    bad = tmp_path / "announced.yaml"
    bad.write_text("- id: a\n")
    with pytest.raises(patches.AnnouncementsInvalid, match="announced.yaml"):
        patches.announced(bad)


def test_past_leagues_are_read_in_divine(db, tmp_path):
    stem, start = tmp_path / "runes-of-aldur", datetime(2026, 5, 29, 19, tzinfo=timezone.utc)
    stamp = lambda day: (start + timedelta(days=day)).strftime("%Y-%m-%dT%H:%M:%S") + ".1234567Z"
    item = lambda name, price: json.dumps({"Name": name, "Type": "Ring", "History": [{"Time": stamp(3), "Price": price, "Quantity": 9}]})
    stem.with_suffix(".uniques.jsonl").write_text(item("Dear", 500) + "\n" + item("Cheap", 1), encoding="utf-8")
    stem.with_suffix(".divine-daily.json").write_text(json.dumps({"DailyStats": [{"Time": f"2026-06-0{n}", "Average": 100} for n in range(1, 4)]}))
    pastleagues.import_files(db, tmp_path)
    pastleagues.import_files(db, tmp_path)      # again changes nothing
    assert pastleagues.curves(db) == {"Runes of Aldur": {("Dear", "Ring"): {3: (5.0, 9)}}}
    assert pastleagues.orb(db)["Runes of Aldur"][3] == 100
    assert DAY == 86400
