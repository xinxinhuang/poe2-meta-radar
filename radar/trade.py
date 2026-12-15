"""Links that open the official trade site with a search filled in.

The app never visits the trade site itself: its search API is not open to apps, so a person has to
click. The site has no documented link format. This is the one open-source price checkers use."""

import json
from urllib.parse import quote

# The site's own names for the item classes we search by
CATEGORIES = {
    "One Hand Sword": "weapon.onesword", "Two Hand Sword": "weapon.twosword", "Dagger": "weapon.dagger",
    "Buckler": "armour.buckler", "Targe": "armour.shield", "CrestShield": "armour.shield", "TowerShield": "armour.shield",
    "Body Armour": "armour.chest", "Helmet": "armour.helmet", "Gloves": "armour.gloves", "Boots": "armour.boots",
    "Belt": "accessory.belt", "Ring": "accessory.ring", "Amulet": "accessory.amulet",
}


def _link(league: str, query: dict, level: int | None, filters: dict | None = None) -> str:
    """`level` keeps out anything that needs a higher character level."""
    filters = dict(filters or {})
    if level is not None:
        filters["req_filters"] = {"filters": {"lvl": {"max": level}}}
    search = {"query": {"status": {"option": "available"}, "stats": [{"type": "and", "filters": []}], "filters": filters, **query},
              "sort": {"price": "asc"}}
    return (f"https://www.pathofexile.com/trade2/search/poe2/{quote(league, safe='')}"
            f"?q={quote(json.dumps(search, separators=(',', ':')), safe='')}")


def _category(item_class: str) -> dict:
    return {"type_filters": {"filters": {"category": {"option": CATEGORIES[item_class]}}}}


def unique(league: str, name: str, base: str, level: int | None = None) -> str:
    return _link(league, {"name": name, "type": base} if base else {"name": name}, level)


def base(league: str, name: str, level: int | None = None) -> str:
    """Also used for gems, which the site lists as base items."""
    return _link(league, {"type": name}, level)


def mods(league: str, item_class: str, codes: list[str], level: int | None = None) -> str:
    """Any item of this class that has all of these modifiers."""
    return _link(league, {"stats": [{"type": "and", "filters": [{"id": code} for code in codes]}]}, level, _category(item_class))


def stronger(league: str, item_class: str, physical_dps: float, level: int | None = None) -> str:
    """Any weapon of this class with more physical damage per second than this."""
    return _link(league, {}, level, _category(item_class) | {"equipment_filters": {"filters": {"pdps": {"min": int(physical_dps) + 1}}}})
