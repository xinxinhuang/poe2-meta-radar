"""What a character's gear is worth, from the prices we already hold. Nothing here asks a site for anything.

Only uniques (worn or in the passive tree's jewel sockets) have a price: poe.ninja's latest unique lists. Rare, magic and
normal items are counted but not priced, as nobody publishes a price for one rare. Values are in Divine and in Chaos;
Chaos comes from the newest hour of the currency exchange that traded both, through Exalted, as the price pages do.
"""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from . import prices
from .character import Character, Item

FEW = 5     # fewer listed than this, and one seller can set the price


@dataclass(frozen=True)
class Rate:
    chaos_per_divine: float
    hour: int           # unix seconds, the start of the exchange hour it came from


def rate(db: sqlite3.Connection, league: str) -> Rate | None:
    """How many Chaos a Divine was worth in the newest hour that traded both."""
    rates = prices._hourly_rates(db, league)
    for hour in sorted(rates, reverse=True):
        known = rates[hour]
        if known.get(prices.DIVINE) and known.get(prices.CHAOS):
            return Rate(known[prices.DIVINE] / known[prices.CHAOS], hour)
    return None


def latest_uniques(db: sqlite3.Connection, league: str) -> tuple[dict[str, list[sqlite3.Row]], str | None]:
    """Every unique in the newest list of each kind, by lower-case name, and when the newest list was checked."""
    rows = db.execute(
        """SELECT p.name, p.base, p.divine, p.listings, p.corrupted, s.last_checked_at FROM unique_prices p
           JOIN unique_snapshots s ON s.id = p.snapshot
           WHERE s.id IN (SELECT max(id) FROM unique_snapshots WHERE league = ? GROUP BY type)""", (league,)).fetchall()
    found: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        found.setdefault(row["name"].casefold(), []).append(row)
    return found, max((row["last_checked_at"] for row in rows), default=None)


def _price(item: Item, known: dict[str, list[sqlite3.Row]]) -> sqlite3.Row | None:
    """The same unique on the same base if listed, else any base. An uncorrupted copy before a corrupted one,
    then the one most people list, as its price is the hardest for one seller to move."""
    rows = known.get(item.name.casefold(), [])
    rows = [row for row in rows if row["base"] == item.base] or rows
    corrupted = any(line.strip() == "Corrupted" for line in item.lines)
    return min(rows, key=lambda row: (bool(row["corrupted"]) != corrupted, -(row["listings"] or 0)), default=None)


def _worn(character: Character) -> list[tuple[str, Item]]:
    return [*character.gear.items(), *((f"Jewel {number}", jewel) for number, jewel in enumerate(character.jewels, 1))]


def gear(character: Character, known: dict[str, list[sqlite3.Row]], chaos_per_divine: float | None) -> dict:
    """One character's priced items, most valuable first, and what could not be priced."""
    priced, unpriced = [], []
    for slot, item in _worn(character):
        row = _price(item, known) if item.rarity == "UNIQUE" else None
        if row is None:
            unpriced.append({"slot": slot, "name": item.name, "base": item.base, "rarity": item.rarity.lower(),
                             "why": "Not on the price list" if item.rarity == "UNIQUE" else "Rares and magic items have no list price"})
            continue
        divine = row["divine"]
        priced.append({"slot": slot, "name": item.name, "base": item.base, "jewel": slot.startswith("Jewel"),
                       "divine": round(divine, 3), "chaos": round(divine * chaos_per_divine, 1) if chaos_per_divine else None,
                       "listings": row["listings"], "few": (row["listings"] or 0) < FEW, "same_base": row["base"] == item.base})
    priced.sort(key=lambda one: -one["divine"])
    total = sum(one["divine"] for one in priced)
    return {"divine": round(total, 2), "chaos": round(total * chaos_per_divine) if chaos_per_divine else None,
            "priced": priced, "unpriced": unpriced}


def compare(db: sqlite3.Connection, league: str, characters: list[Character]) -> dict:
    """Gear worth for everyone compared, in the order given."""
    known, checked = latest_uniques(db, league)
    found = rate(db, league)
    chaos = found.chaos_per_divine if found else None
    return {"chaos_per_divine": round(chaos, 2) if chaos else None,
            "rate_at": datetime.fromtimestamp(found.hour, UTC).isoformat() if found else None,
            "prices_at": checked, "people": [gear(one, known, chaos) for one in characters]}
