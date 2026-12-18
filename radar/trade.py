"""Links that open the official trade site with a search filled in.

The app never visits the trade site itself: its search API is not open to apps, so a person has to
click. The site has no documented link format. This is the one open-source price checkers use."""

import json
import math
import re
import sqlite3
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from urllib.parse import quote

# The site's own names for the item classes we search by
CATEGORIES = {
    "One Hand Sword": "weapon.onesword", "Two Hand Sword": "weapon.twosword", "Dagger": "weapon.dagger",
    "Buckler": "armour.buckler", "Targe": "armour.shield", "CrestShield": "armour.shield", "TowerShield": "armour.shield",
    "Body Armour": "armour.chest", "Helmet": "armour.helmet", "Gloves": "armour.gloves", "Boots": "armour.boots",
    "Belt": "accessory.belt", "Ring": "accessory.ring", "Amulet": "accessory.amulet",
    "One Hand Axe": "weapon.oneaxe", "Two Hand Axe": "weapon.twoaxe", "One Hand Mace": "weapon.onemace", "Two Hand Mace": "weapon.twomace",
    "Claw": "weapon.claw", "Spear": "weapon.spear", "Flail": "weapon.flail", "Bow": "weapon.bow", "Crossbow": "weapon.crossbow",
    "Wand": "weapon.wand", "Sceptre": "weapon.sceptre", "Staff": "weapon.staff", "Warstaff": "weapon.warstaff", "Talisman": "weapon.talisman",
    "Quiver": "armour.quiver", "Focus": "armour.focus",
}
DESCRIPTIONS = "stat_translations/stat_descriptions"
NUMBER = r"\d+(?:\.\d+)?"
SPECIAL_CODES = "unique-corrupted-v1"


# --- The site's numbers for modifiers ---

def _hash(data: bytes, seed: int) -> int:
    """MurmurHash2, which the game uses for its own names."""
    factor, mask = 0x5BD1E995, 0xFFFFFFFF
    found, whole = (seed ^ len(data)) & mask, len(data) - len(data) % 4
    for at in range(0, whole, 4):
        part = int.from_bytes(data[at:at + 4], "little") * factor & mask
        found = found * factor & mask ^ (part ^ part >> 24) * factor & mask
    if rest := data[whole:]:
        found = (found ^ int.from_bytes(rest, "little")) * factor & mask
    found = (found ^ found >> 13) * factor & mask
    return found ^ found >> 15


def code(stats: list[str]) -> int:
    """The site's number for a modifier, worked out from the game's names for what it changes. Checked against known ones in the tests."""
    return _hash(b"".join(_hash(stat.encode(), 0xC58F1A7B).to_bytes(4, "little") for stat in stats), 0x02312233)


def family(line: str) -> str:
    """The same modifier with other numbers: "+26 to Dexterity" and "+(15-17) to Dexterity"."""
    return re.sub(rf"[+-]?(?:\(-?{NUMBER}-+{NUMBER}\)|{NUMBER})", "#", line).lower()


def _code_rows(mods: list[sqlite3.Row], together: dict[str, list[str]]) -> list[tuple[str, str, int]]:
    """A row for each modifier line whose number is settled by the modifier itself."""
    rows, several, alone = [], [], {}
    for mod in mods:
        groups = {tuple(together.get(stat["id"], [stat["id"]])) for stat in json.loads(mod["stats"])}
        lines, numbers = [family(line) for line in mod["text"].split("\n")], {code(list(group)) for group in groups}
        if len(lines) > 1:
            several.append((mod["id"], lines, numbers))
        elif len(numbers) == 1:
            rows.append((mod["id"], lines[0], *numbers))
            alone.setdefault(lines[0], set()).update(numbers)
    for mod_id, lines, numbers in several:
        rows += [(mod_id, line, *both) for line in lines if len(both := alone.get(line, set()) & numbers) == 1]
    return rows


def update(collector, db: sqlite3.Connection, version: str) -> None:
    """Work out the trade site's numbers for each game version. Ordinary modifiers keep their own table; unique and corruption
    modifiers are kept apart so adding their wording cannot change the number an ordinary modifier needs. A modifier with
    several lines has a number for each, and a line is kept only when its modifier settles which number is meant. Whatever
    no item can get any more is left out: the site does not know those, and one unknown number makes it refuse the search."""
    if db.execute("SELECT 1 FROM trade_code_sources WHERE version = ? AND source = ?", (version, SPECIAL_CODES)).fetchone():
        return
    together: dict[str, list[str]] = {}      # stats the game describes in one line, such as the lowest and highest damage added
    for entry in json.loads(collector.fetch("repoe", f"{DESCRIPTIONS}.min.json")):
        for stat in entry["ids"]:
            together.setdefault(stat, entry["ids"])
    ordinary = db.execute("""SELECT id, text, stats FROM mods WHERE version = :version AND text IS NOT NULL AND generation IN ('prefix', 'suffix')
                             AND (domain = 'desecrated' OR id LIKE 'Essence%' OR id IN (SELECT mod_id FROM pool_mods WHERE version = :version AND pool IN
                                  (SELECT pool FROM bases WHERE version = :version AND release_state = 'released')))""", {"version": version}).fetchall()
    rows = _code_rows(ordinary, together)
    # Unique and corruption wordings can repeat with different numbers on different items. Only the unambiguous ones are useful
    # without knowing which item they came from; keeping them separate leaves every pool's ordinary modifier lookup unchanged.
    extra = _code_rows(db.execute("SELECT id, text, stats FROM mods WHERE version = ? AND text IS NOT NULL AND domain = 'item' "
                                  "AND generation IN ('unique', 'corrupted')", (version,)).fetchall(), together)
    line_codes = {}
    for mod_id, line, number in extra:
        line_codes.setdefault(line, set()).add(number)
    special = {(mod_id, line): number for mod_id, line, number in extra if len(line_codes[line]) == 1}
    with db:
        db.execute("DELETE FROM trade_codes WHERE version = ?", (version,))
        db.executemany("INSERT INTO trade_codes VALUES (?,?,?,?)", [(version, *row) for row in rows])
        db.execute("DELETE FROM special_trade_codes WHERE version = ?", (version,))
        db.executemany("INSERT INTO special_trade_codes VALUES (?,?,?,?)", [(version, mod_id, line, number) for (mod_id, line), number in special.items()])
        db.execute("INSERT OR REPLACE INTO trade_code_sources VALUES (?,?)", (version, SPECIAL_CODES))
    _codes_index.clear()


_codes_index: dict[tuple, tuple[dict[str, int], dict[str | None, dict[str, int]]]] = {}


def _db_tag(db: sqlite3.Connection) -> tuple[str | int, int]:
    row = db.execute("PRAGMA database_list").fetchone()
    if row and row[2]:
        try:
            return row[2], Path(row[2]).stat().st_mtime_ns
        except OSError:
            return row[2], 0
    return id(db), db.total_changes


def codes(db: sqlite3.Connection, version: str, pool: str | None) -> dict[str, int]:
    """The number for each wording on one kind of item. Some wordings have two, one for the item itself and one for everything you do.
    What the item can roll decides; otherwise only a wording with a single number is used."""
    key = (*_db_tag(db), version)
    if key not in _codes_index:
        found: dict[str, set[int]] = {}
        by_mod: dict[str, list[tuple[str, int]]] = {}
        for row in db.execute("SELECT mod_id, line, code FROM trade_codes WHERE version = ?", (version,)):
            found.setdefault(row["line"], set()).add(row["code"])
            by_mod.setdefault(row["mod_id"], []).append((row["line"], row["code"]))
        ordinary = {line: next(iter(numbers)) for line, numbers in found.items() if len(numbers) == 1}
        specials: dict[str, set[int]] = {}
        for row in db.execute("SELECT line, code FROM special_trade_codes WHERE version = ?", (version,)):
            specials.setdefault(row["line"], set()).add(row["code"])
        special = {line: next(iter(numbers)) for line, numbers in specials.items() if len(numbers) == 1}
        base = special | ordinary
        ambiguous = {line for line, numbers in found.items() if len(numbers) > 1}
        by_pool: dict[str, dict[str, set[int]]] = {}
        if ambiguous:
            ambiguous_mods = {mod_id: [(line, num) for line, num in pairs if line in ambiguous] for mod_id, pairs in by_mod.items()}
            ambiguous_mods = {mod_id: pairs for mod_id, pairs in ambiguous_mods.items() if pairs}
            for row in db.execute("SELECT pool, mod_id FROM pool_mods WHERE version = ?", (version,)):
                if pairs := ambiguous_mods.get(row["mod_id"]):
                    target = by_pool.setdefault(row["pool"], {})
                    for line, num in pairs:
                        target.setdefault(line, set()).add(num)
        merged = {
            pool_id: base | {line: next(iter(numbers)) for line, numbers in lines.items() if len(numbers) == 1}
            for pool_id, lines in by_pool.items()
        }
        _codes_index.clear()
        _codes_index[key] = (base, merged)
    base, merged = _codes_index[key]
    return merged.get(pool, base) if pool is not None else base


# --- Links ---

@dataclass
class Wanted:
    """One modifier to look for, and how strong it is on the item it comes from."""
    code: int
    amount: float | None
    inverted: bool = False      # a stronger roll is the more negative trade value (for example "fewer enemies")
    stat: str = ""             # a full trade stat id when it is not the usual explicit.stat_<code> (anoints)


def wanted(lines: list[str], known: dict[str, int], inverted: set[int] | frozenset[int] = (),
           named: dict[str, str] | None = None) -> list[Wanted]:
    """The modifiers of an item that the site can search for. One that takes something away is left out, as less of it is better."""
    found = []
    for line in lines:
        numbers = [float(number) for number in re.findall(rf"-?{NUMBER}", line)]
        wording = family(line)
        named_stat = (named or {}).get(wording)
        if ((number := known.get(wording)) is None and not named_stat) or any(amount < 0 for amount in numbers) or re.search(r"\b(reduced|less)\b", line):
            continue
        if named_stat:
            found.append(Wanted(0, None, stat=named_stat))
            continue
        found.append(Wanted(number, sum(numbers) / len(numbers) if numbers else None, number in inverted))      # "Adds 10 to 20" is searched by its average
    return together(found)


def together(mods: list[Wanted]) -> list[Wanted]:
    """The site adds up whatever has the same number on an item."""
    found: dict[int | str, Wanted] = {}
    for mod in mods:
        key = mod.stat or mod.code
        before = found.get(key)
        found[key] = Wanted(mod.code, (before.amount or 0) + mod.amount, before.inverted if before else mod.inverted, before.stat if before else mod.stat) if before and mod.amount is not None else before or mod
    return list(found.values())


def needed(share: int, count: int) -> int:
    return math.ceil(count * share / 100)


def _filters(mods: list[Wanted], share: int) -> list[dict]:
    """Each modifier at least this share as strong."""
    def bound(mod: Wanted) -> dict:
        if not mod.amount:
            return {}
        value = math.floor(abs(mod.amount) * share / 10) / 10
        return {"value": {"max": -value} if mod.inverted else {"min": value}}
    return [{"id": mod.stat or f"explicit.stat_{mod.code}", **bound(mod)} for mod in mods]


def _equipment(dps: float | None = None, pdps: float | None = None, *,
               ar: float | None = None, ev: float | None = None, es: float | None = None, block: float | None = None) -> dict:
    shown = {key: {"min": value} for key, value in (("dps", dps), ("pdps", pdps), ("ar", ar), ("ev", ev), ("es", es), ("block", block))
             if value and value > 0}
    return {"equipment_filters": {"filters": shown}} if shown else {}


def similar(league: str, share: int, mods: list[Wanted], level: int | None = None, *,
            name: str = "", base: str = "", item_class: str = "", dps: float | None = None, pdps: float | None = None,
            ar: float | None = None, ev: float | None = None, es: float | None = None, block: float | None = None) -> str:
    """Items with at least this share of the modifiers, each at least this share as strong."""
    query: dict = {**({"name": name} if name else {}), **({"type": base} if base else {})}
    if mods:
        query["stats"] = [{"type": "count", "value": {"min": needed(share, len(mods))}, "filters": _filters(mods, share)}]
    scale = lambda val: math.floor(val * share / 100) if val else None
    filters = (_category(item_class) if item_class else {}) | _equipment(
        scale(dps), scale(pdps), ar=scale(ar), ev=scale(ev), es=scale(es), block=scale(block))
    return _link(league, query, level, filters or None)


def _any_of(choices: list[list[Wanted]], share: int) -> list[dict]:
    """One of these modifiers is enough. The site cannot put a modifier with two numbers inside such a group, so "A, or B with C" is asked
    as "A or B" and also "A or C", which is the same."""
    groups = []
    for picked in product(*choices):
        weakest: dict[int, Wanted] = {}
        for mod in picked:
            if mod.code not in weakest or (mod.amount or 0) < (weakest[mod.code].amount or 0):
                weakest[mod.code] = mod
        groups.append({"type": "count", "value": {"min": 1}, "filters": _filters(list(weakest.values()), share)})
    return groups


def planned(league: str, share: int, must: list[Wanted], nice: list[Wanted], level: int | None = None, *,
            either: list[list[list[Wanted]]] = (), base: str = "", item_class: str = "",
            dps: float | None = None, pdps: float | None = None,
            ar: float | None = None, ev: float | None = None, es: float | None = None, block: float | None = None,
            name: str = "", corrupted: bool | None = None, quality: int | None = None, open_sockets: int | None = None) -> str:
    """Items with all of the first modifiers, one of each `either`, and enough of the others to reach this share of them all.
    Each `either` is a list of modifiers, and a modifier is one or more numbers."""
    rest = needed(share, len(must) + len(nice) + len(either)) - len(must) - len(either)
    had = {mod.code: mod.amount or 0 for mod in must}       # comes on top, as the site adds up what has the same number
    either = [[[Wanted(one.code, one.amount and one.amount + had.get(one.code, 0)) for one in mod] for mod in choices] for choices in either]
    stats = [{"type": "and", "filters": _filters(must, share)}, *(group for choices in either for group in _any_of(choices, share))]
    if rest > 0:
        stats.append({"type": "count", "value": {"min": rest}, "filters": _filters(nice, share)})
    filters = (_category(item_class) if item_class else {}) | _equipment(dps, pdps, ar=ar, ev=ev, es=es, block=block)
    if quality:
        filters.setdefault("type_filters", {}).setdefault("filters", {})["quality"] = {"min": quality}
    if open_sockets:
        filters.setdefault("equipment_filters", {}).setdefault("filters", {})["rune_sockets"] = {"min": open_sockets}
    if corrupted is not None:
        filters.setdefault("misc_filters", {}).setdefault("filters", {})["corrupted"] = {"option": "true" if corrupted else "false"}
    return _link(league, {"stats": stats, **({"name": name} if name else {}), **({"type": base} if base else {})}, level, filters or None)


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
