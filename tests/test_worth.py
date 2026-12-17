from radar import prices, worth
from radar.character import Character, Item
from radar.db import connect

LEAGUE = "Test League"


def item(rarity, name, base, *lines):
    return Item(rarity=rarity, name=name, base=base, lines=list(lines))


def listed(db, *rows, type="UniqueArmours", snapshot=1, checked="2026-12-17T01:00:00-06:00"):
    db.execute("INSERT INTO unique_snapshots VALUES (?, ?, ?, 'x', ?, ?, 200)", (snapshot, LEAGUE, type, checked, checked))
    db.executemany("INSERT INTO unique_prices VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                   [(snapshot, f"{name} {base} {corrupted}", name, base, divine, listings, corrupted) for name, base, divine, listings, corrupted in rows])


def traded(db, hour, item_id, items, exalted):
    """`items` of `item_id` changed hands for `exalted` Exalted in this hour."""
    for one in (prices.EXALTED, item_id):
        db.execute("INSERT OR IGNORE INTO exchange_items (id) VALUES (?)", (one,))
    number = lambda one: db.execute("SELECT num FROM exchange_items WHERE id = ?", (one,)).fetchone()[0]
    db.execute("INSERT OR IGNORE INTO exchange_hours VALUES (?, ?, 1)", (LEAGUE, hour))
    db.execute("INSERT INTO exchange_trades VALUES (?, ?, ?, ?, ?, ?, 1, 1, 1, 1)", (LEAGUE, number(item_id), number(prices.EXALTED), hour, items, exalted))


def test_uniques_and_tree_jewels_are_priced_in_divine_and_chaos():
    db = connect(":memory:")
    listed(db, ("Headhunter", "Heavy Belt", 350.0, 40, 0), ("Agnar", "Vampiric Longsword", 2.4, 1000, 0),
           ("Agnar", "Runemastered Vampiric Longsword", 3.0, 90, 0), ("Heart of the Well", "Diamond", 2.0, 7000, 0),
           ("Rare Find", "Ring", 9.0, 3, 0), ("Kept", "Belt", 1.0, 500, 1), ("Kept", "Belt", 5.0, 100, 0))
    traded(db, 3600, prices.DIVINE, 1, 200)      # 1 Divine = 200 Exalted
    traded(db, 3600, prices.CHAOS, 25, 200)      # 25 Chaos = 200 Exalted, so 1 Divine = 25 Chaos
    you = Character(level=90, class_name="Duelist", ascendancy="", main=[], sets={}, gear={
        "Belt": item("UNIQUE", "Headhunter", "Heavy Belt"),
        "Weapon 1": item("UNIQUE", "Agnar", "Runemastered Vampiric Longsword"),
        "Ring 1": item("UNIQUE", "Rare Find", "Ring"),
        "Ring 2": item("UNIQUE", "Never Listed", "Ring"),
        "Helmet": item("RARE", "Doom Crown", "Greathelm"),
    }, jewels=[item("UNIQUE", "Heart of the Well", "Diamond"), item("RARE", "Grim Eye", "Ruby")])
    other = Character(level=80, class_name="Duelist", ascendancy="", main=[], sets={},
                      gear={"Belt": item("UNIQUE", "Kept", "Belt"), "Amulet": item("UNIQUE", "Kept", "Belt", "Corrupted")})

    found = worth.compare(db, LEAGUE, [you, other])
    assert found["chaos_per_divine"] == 25
    mine, theirs = found["people"]
    assert [(one["name"], one["divine"], one["chaos"]) for one in mine["priced"]] == [
        ("Headhunter", 350.0, 8750.0), ("Rare Find", 9.0, 225.0), ("Agnar", 3.0, 75.0), ("Heart of the Well", 2.0, 50.0)]
    assert mine["priced"][-1]["jewel"] and mine["priced"][-1]["slot"] == "Jewel 1"
    assert mine["priced"][1]["few"] and not mine["priced"][0]["few"]               # 3 listed: one seller sets it
    assert (mine["divine"], mine["chaos"]) == (364.0, 9100)
    assert {(one["name"], one["rarity"]) for one in mine["unpriced"]} == {("Never Listed", "unique"), ("Doom Crown", "rare"), ("Grim Eye", "rare")}
    # An uncorrupted copy is priced as uncorrupted and a corrupted one as corrupted, whichever more people list.
    assert [one["divine"] for one in theirs["priced"]] == [5.0, 1.0]


def test_without_an_exchange_rate_there_is_no_chaos():
    db = connect(":memory:")
    listed(db, ("Headhunter", "Heavy Belt", 350.0, 40, 0))
    one = Character(level=90, class_name="Duelist", ascendancy="", main=[], sets={}, gear={"Belt": item("UNIQUE", "Headhunter", "Heavy Belt")})
    found = worth.compare(db, LEAGUE, [one])
    assert found["chaos_per_divine"] is None and found["people"][0]["chaos"] is None and found["people"][0]["priced"][0]["chaos"] is None
