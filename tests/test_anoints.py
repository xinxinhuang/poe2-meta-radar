"""Anointed amulet notables: recipes, their order, and their trade filters."""

import json
from urllib.parse import unquote

from radar import anoints, trade


def test_killer_instinct_recipe_is_three_emotions_in_exact_order():
    found = anoints.read("Allocates Killer Instinct")
    assert found and found.name == "Killer Instinct" and found.searchable
    assert len(found.recipes) == 1
    recipe = found.recipes[0]
    assert recipe.node == 56453 and recipe.stat == "enchant.stat_2954116742|56453"
    assert [(emotion.tier, emotion.name) for emotion in recipe.emotions] == [
        (3, "Diluted Liquid Greed"), (4, "Liquid Paranoia"), (3, "Diluted Liquid Greed")]
    details = anoints.details(["Allocates Killer Instinct", "+58 to maximum Life", "Allocates Nothing"])
    assert list(details) == ["Allocates Killer Instinct"]
    assert details["Allocates Killer Instinct"]["recipes"][0]["emotions"][1] == {"tier": 4, "name": "Liquid Paranoia"}


def test_all_curated_instill_recipes_are_present_and_duplicate_names_are_kept_apart():
    book = anoints.catalogue()
    assert len(book) == 940 and sum(len(one.recipes) for one in book.values()) == 942
    # Two pairs share a printed name. Both orders are real recipes, so neither is silently picked.
    for name in ("Devastation", "Strike True"):
        assert len(book[name].recipes) == 2 and not book[name].searchable
    assert all(len(recipe.emotions) == 3 for one in book.values() for recipe in one.recipes)
    assert anoints.read("Allocates Arsonist").recipes[0].emotions[0].name == "Concentrated Liquid Isolation"
    assert anoints.read("Allocates Nothing") is None and not anoints.searchable("Allocates Nothing")


def test_anoint_is_searched_by_its_enchant_stat_without_a_value():
    named = anoints.trade_stats(["Allocates Killer Instinct"])
    wanted = trade.wanted(["Allocates Killer Instinct"], {}, named=named)
    assert [(mod.code, mod.amount, mod.stat) for mod in wanted] == [(0, None, "enchant.stat_2954116742|56453")]
    search = trade.planned("L", 100, [], wanted, 75, item_class="Amulet")
    query = json.loads(unquote(search.split("?q=")[1]))["query"]
    assert query["stats"][1]["filters"] == [{"id": "enchant.stat_2954116742|56453"}]
    assert anoints.trade_stats(["Allocates Devastation"]) == {}
    assert search.startswith("https://www.pathofexile.com/trade2/search/poe2/L?q=")
