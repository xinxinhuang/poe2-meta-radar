import pytest

from radar import movers, prices
from radar.prices import CHAOS, DIVINE, EXALTED, HOUR
from test_prices import LAUNCH, LEAGUE, FakeSite, at, db, market, uniques  # noqa: F401


def trade(db, hours, markets_at):
    """Fill hours 0 to `hours`, with the markets `markets_at` gives for each."""
    for hour in range(hours):
        prices.collect_exchange(FakeSite(markets_at(hour)), db, LEAGUE, at(hour + 1))


def one(found, id, kind="exchange"):
    return next(item for item in found[kind] if item["id"] == id)


def test_all_histories_at_once_match_one_at_a_time(db):
    trade(db, 3, lambda hour: [market(DIVINE, EXALTED, 10, 2000 + hour), market("Rune", DIVINE, 4, 2), market(CHAOS, "Rune", 90, 3),
                               market(CHAOS, EXALTED, 10, 90), market("Rune", "Orb", 1, 1)][hour % 2:])
    together = prices.exchange_histories(db, LEAGUE.name)
    assert set(together) == {DIVINE, EXALTED, CHAOS, "Rune"}
    for id, points in together.items():
        assert points == prices.exchange_history(db, LEAGUE.name, id)


def test_changes_are_in_divine_so_falling_exalted_is_not_a_rise(db):
    # Exalted halves after a day. The rune keeps its Divine price; the orb keeps its Exalted price.
    trade(db, 48, lambda hour: [market(DIVINE, EXALTED, 10, 1000 if hour < 24 else 2000), market("Rune", DIVINE, 20, 20),
                                market("Orb", EXALTED, 100, 10000)])
    found = movers.movers(db, LEAGUE.name, None)
    assert (one(found, "Rune")["day"], one(found, "Rune")["league"]) == (0, 0)
    assert (one(found, "Orb")["day"], one(found, "Orb")["league"]) == (-0.5, -0.5)
    assert (found["divine_orb"]["exalted"], found["divine_orb"]["day"]) == (200, 1)
    assert DIVINE not in [item["id"] for item in found["exchange"]]
    assert (found["start"], found["end"]) == (LAUNCH, LAUNCH + 48 * HOUR)
    assert one(found, "Orb")["trend"] == [1, 1, 1, 1, 0.5, 0.5, 0.5, 0.5]


def test_one_wild_hour_does_not_make_a_riser(db):
    trade(db, 48, lambda hour: [market(DIVINE, EXALTED, 10, 2000), market("Rune", DIVINE, 20, 20 if hour != 46 else 20000)])
    found = one(movers.movers(db, LEAGUE.name, None), "Rune")
    assert (found["divine"], found["day"]) == (1, 0)


@pytest.mark.parametrize("amount, hours", [(1, range(48)), (100, range(0, 48, 3))])
def test_thinly_traded_items_are_counted_not_ranked(db, amount, hours):
    trade(db, 48, lambda hour: [market(DIVINE, EXALTED, 10, 2000)] + [market("Rune", EXALTED, amount, 100 * amount)] * (hour in hours))
    found = movers.movers(db, LEAGUE.name, None)
    assert "Rune" not in [item["id"] for item in found["exchange"]]
    assert found["thin"]["exchange"] == 1


def test_a_new_item_has_a_price_but_nothing_to_compare_with(db):
    trade(db, 48, lambda hour: [market(DIVINE, EXALTED, 10, 2000)] + [market("Rune", DIVINE, 20, 20)] * (hour >= 40))
    found = one(movers.movers(db, LEAGUE.name, None), "Rune")
    assert (found["divine"], found["day"], found["league"], found["since"]) == (1, None, None, LAUNCH + 40 * HOUR)


def test_uniques_are_compared_with_a_day_before_and_their_first_day(db):
    data = uniques(0.2)
    data["lines"][0] |= {"sparkLine": {"data": [None, 0, -50, -80]}, "listingCount": 30}
    prices.collect_uniques(FakeSite(uniques=data), db, LEAGUE, ["UniqueWeapons"], at(96))
    found = one(movers.movers(db, LEAGUE.name, None), "Greentusk Sanctuary Sword", "uniques")
    assert (found["day"], found["league"], found["exalted"], found["detail"]) == (-0.6, -0.8, 40, "Sanctuary Sword")
    # The same list half a day later: the price holds, and the day before lies halfway between 0.5 and 0.2.
    prices.collect_uniques(FakeSite(uniques=data), db, LEAGUE, ["UniqueWeapons"], at(108))
    assert one(movers.movers(db, LEAGUE.name, None), "Greentusk Sanctuary Sword", "uniques")["day"] == round(0.2 / 0.35 - 1, 4)


def test_uniques_with_few_sellers_are_left_out(db):
    prices.collect_uniques(FakeSite(uniques=uniques()), db, LEAGUE, ["UniqueWeapons"], at(96))
    found = movers.movers(db, LEAGUE.name, None)
    assert (found["uniques"], found["thin"]["uniques"], found["end"]) == ([], 1, None)


def test_a_long_gap_is_not_filled_with_a_guess():
    points = [prices.Point(0, None, 1.0, 50), prices.Point(100 * HOUR, None, 3.0, 50)]
    assert movers.price_at(points, 50 * HOUR) is None
    assert movers.price_at(points, 100 * HOUR) == 3.0


def test_an_empty_database_has_no_movers(db):
    found = movers.movers(db, LEAGUE.name, None)
    assert (found["exchange"], found["uniques"], found["divine_orb"]) == ([], [], None)


def test_an_earlier_price_from_a_single_seller_is_not_compared_with(db):
    for divine, listed, hour in ((0.3, 1, 72), (2, 25, 96)):
        data = uniques(divine)
        data["lines"][0] |= {"sparkLine": {"data": [0, 100]}, "listingCount": listed}
        prices.collect_uniques(FakeSite(uniques=data), db, LEAGUE, ["UniqueWeapons"], at(hour))
    found = one(movers.movers(db, LEAGUE.name, None), "Greentusk Sanctuary Sword", "uniques")
    assert (found["divine"], found["day"], found["league"]) == (2, None, None)
