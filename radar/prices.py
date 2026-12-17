"""Collect prices from GGG's hourly exchange and poe.ninja. The two are never blended."""

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import BaseModel, Field, ValidationError

from . import art
from .collector import Collector, FetchFailed
from .facts import clean_text
from .sources import League

HOUR = 3600
EXALTED = "Metadata/Items/Currency/CurrencyAddModToRare"
DIVINE = "Metadata/Items/Currency/CurrencyModValues"
CHAOS = "Metadata/Items/Currency/CurrencyRerollRare"
PERMANENT_GAP_STATUSES = {404, 410}


class PricesRefused(Exception):
    """The price data looks wrong, so it was not stored."""


# --- GGG currency exchange ---

class RawMarket(BaseModel):
    league: str
    market_pair: tuple[str, str]
    volume_traded: dict[str, int]
    lowest_ratio: dict[str, int]
    highest_ratio: dict[str, int]


class RawHour(BaseModel):
    next_change_id: int
    markets: list[RawMarket]


def missing_hours(db: sqlite3.Connection, league: League, now: datetime) -> list[int]:
    """Every finished hour we do not hold yet, oldest first."""
    first = int(league.prices_from.timestamp()) // HOUR * HOUR
    this_hour = int(now.timestamp()) // HOUR * HOUR
    held = {row["hour"] for row in db.execute("SELECT hour FROM exchange_hours WHERE league = ?", (league.name,))}
    gaps = {row["hour"] for row in db.execute("SELECT hour FROM exchange_gaps WHERE league = ?", (league.name,))}
    return [hour for hour in range(first, this_hour, HOUR) if hour not in held and hour not in gaps]


def exchange_gaps(db: sqlite3.Connection, league: str) -> list[sqlite3.Row]:
    """Finished hours GGG says it no longer has. They are left out of missing_hours."""
    return db.execute(
        "SELECT hour, reason, noted_at FROM exchange_gaps WHERE league = ? ORDER BY hour", (league,)
    ).fetchall()


def _record_gap(db: sqlite3.Connection, league: str, hour: int, reason: str) -> None:
    with db:
        db.execute(
            "INSERT OR REPLACE INTO exchange_gaps (league, hour, reason, noted_at) VALUES (?,?,?,?)",
            (league, hour, reason, datetime.now().astimezone().isoformat(timespec="seconds")),
        )


def collect_exchange(collector: Collector, db: sqlite3.Connection, league: League, now: datetime) -> int:
    """Fetch every missing hour. Returns how many were added."""
    added = 0
    for hour in missing_hours(db, league, now):
        try:
            content = collector.fetch("ggg_currency_exchange", str(hour), keep=False)
        except FetchFailed as error:
            if error.status in PERMANENT_GAP_STATUSES:
                _record_gap(db, league.name, hour, f"HTTP {error.status}")
                continue
            raise
        try:
            data = RawHour.model_validate_json(content)
        except ValidationError as error:
            raise PricesRefused(f"GGG's exchange format has changed: {error.errors()[0]['msg']}") from error
        if data.next_change_id <= hour:
            break  # GGG has not finished this hour yet; the next run will ask again
        _store_hour(db, league.name, hour, data)
        added += 1
    return added


def _store_hour(db: sqlite3.Connection, league: str, hour: int, data: RawHour) -> None:
    ours = [m for m in data.markets if m.league == league]
    if data.markets and not ours:
        before = db.execute(
            "SELECT 1 FROM exchange_hours WHERE league = ? AND markets > 0 AND hour < ? LIMIT 1", (league, hour)
        ).fetchone()
        if before:
            raise PricesRefused(f"{league!r} has vanished from the exchange. Has the league ended or been renamed?")
    with db:
        rows = []
        for market in ours:
            a, b = market.market_pair
            if market.volume_traded[a] and market.volume_traded[b]:
                rows.append((
                    league, _item_number(db, a), _item_number(db, b), hour,
                    market.volume_traded[a], market.volume_traded[b],
                    market.lowest_ratio[a], market.lowest_ratio[b],
                    market.highest_ratio[a], market.highest_ratio[b],
                ))
        db.executemany("INSERT OR REPLACE INTO exchange_trades VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        db.execute("INSERT OR REPLACE INTO exchange_hours VALUES (?, ?, ?)", (league, hour, len(rows)))


def _item_number(db: sqlite3.Connection, item_id: str) -> int:
    row = db.execute("SELECT num FROM exchange_items WHERE id = ?", (item_id,)).fetchone()
    return row["num"] if row else db.execute("INSERT INTO exchange_items (id) VALUES (?)", (item_id,)).lastrowid


# --- poe.ninja uniques ---

class RawTrend(BaseModel):
    data: list[float | None] = Field(default_factory=list)


class RawText(BaseModel):
    text: str


class RawLine(BaseModel):
    itemId: str
    name: str
    baseType: str | None = None
    primaryValue: float
    listingCount: int | None = None
    corrupted: bool = False
    icon: str | None = None
    sparkLine: RawTrend = Field(default_factory=RawTrend)
    implicitModifiers: list[RawText] = Field(default_factory=list)
    explicitModifiers: list[RawText] = Field(default_factory=list)


class RawCore(BaseModel):
    primary: str
    rates: dict[str, float]


class RawUniques(BaseModel):
    core: RawCore
    lines: list[RawLine] = Field(min_length=1)


def store_unique_texts(db: sqlite3.Connection, data: RawUniques, stamp: str) -> None:
    """Keep each unique's latest wording. One text line per rule."""
    rows = []
    for line in data.lines:
        rules = [rule.text for rule in line.implicitModifiers + line.explicitModifiers]
        if rules:
            rows.append((line.itemId, line.name, clean_text("\n".join(rules)).replace("\r", ""), stamp))
    db.executemany("INSERT OR REPLACE INTO unique_texts VALUES (?,?,?,?)", rows)


def collect_uniques(
    collector: Collector, db: sqlite3.Connection, league: League, types: list[str], now: datetime
) -> int:
    """Store a snapshot for each type whose prices changed. Returns how many changed."""
    changed = 0
    for kind in types:
        content = collector.fetch(
            "poe_ninja_economy", "stash/current/item/overview", {"league": league.name, "type": kind}
        )
        digest = hashlib.sha256(content).hexdigest()
        stamp = now.isoformat(timespec="seconds")
        latest = db.execute(
            "SELECT id, digest FROM unique_snapshots WHERE league = ? AND type = ? ORDER BY id DESC LIMIT 1",
            (league.name, kind),
        ).fetchone()
        try:
            data = RawUniques.model_validate_json(content)
        except ValidationError as error:
            raise PricesRefused(f"poe.ninja's {kind} looks wrong: {error.errors()[0]['msg']}") from error
        if data.core.primary != "divine" or not data.core.rates.get("exalted"):
            raise PricesRefused(f"poe.ninja now prices {kind} in {data.core.primary!r}, not divine")
        # Even an unchanged price list can name the picture of a unique RePoE's list leaves out.
        art.remember_unique_icons(db, {line.name: path for line in data.lines if (path := art.icon_path(line.icon))})
        if latest and latest["digest"] == digest:
            with db:
                db.execute("UPDATE unique_snapshots SET last_checked_at = ? WHERE id = ?", (stamp, latest["id"]))
            continue
        with db:
            snapshot = db.execute(
                """INSERT INTO unique_snapshots
                   (league, type, digest, collected_at, last_checked_at, exalted_per_divine) VALUES (?,?,?,?,?,?)""",
                (league.name, kind, digest, stamp, stamp, data.core.rates["exalted"]),
            ).lastrowid
            db.executemany(
                """INSERT INTO unique_prices (snapshot, item_id, name, base, divine, listings, corrupted, week_trend)
                   VALUES (?,?,?,?,?,?,?,?)""",
                [(snapshot, l.itemId, l.name, l.baseType, l.primaryValue, l.listingCount, l.corrupted,
                  json.dumps(l.sparkLine.data)) for l in data.lines],
            )
            store_unique_texts(db, data, stamp)
        changed += 1
    art.add_unique_icons(db)
    return changed


# --- Questions ---

@dataclass
class Point:
    time: int  # unix seconds; for the exchange, the start of the hour
    exalted: float | None
    divine: float | None
    amount: int | None  # traded in the hour (exchange) or listed for sale (uniques)
    estimated: bool = False


def _pair(db: sqlite3.Connection, league: str, item: str, currency: str) -> dict[int, tuple[int, int]]:
    """Per hour: (amount of item, amount of currency) that changed hands for each other."""
    found = {}
    for first, second, columns in ((item, currency, "traded_a, traded_b"), (currency, item, "traded_b, traded_a")):
        for hour, of_item, of_currency in db.execute(
            f"""SELECT hour, {columns} FROM exchange_trades WHERE league = ?
                AND item_a = (SELECT num FROM exchange_items WHERE id = ?)
                AND item_b = (SELECT num FROM exchange_items WHERE id = ?)""",
            (league, first, second),
        ):
            found[hour] = (of_item, of_currency)
    return found


def _hourly_rates(db: sqlite3.Connection, league: str) -> dict[int, dict[str, float]]:
    """For every hour, the latest known Exalted value of each main currency."""
    to_exalted = {c: _pair(db, league, c, EXALTED) for c in (DIVINE, CHAOS)}
    rates, known = {}, {EXALTED: 1.0}
    for (hour,) in db.execute("SELECT hour FROM exchange_hours WHERE league = ? ORDER BY hour", (league,)):
        for currency, pair in to_exalted.items():
            if hour in pair:
                known[currency] = pair[hour][1] / pair[hour][0]
        rates[hour] = dict(known)
    return rates


def _exchange_points(item_id: str, quotes: dict[str, dict[int, tuple[int, int]]], rates: dict[int, dict[str, float]]) -> list[Point]:
    """One price per hour traded, taken from whichever main currency bought the most of the item.

    Choosing by value instead would let a few wildly overpriced trades win.
    """
    if item_id == EXALTED:
        quotes = {DIVINE: quotes.get(DIVINE, {})}
    elif item_id in (DIVINE, CHAOS) and quotes.get(EXALTED):
        quotes = {EXALTED: quotes[EXALTED]}  # priced directly, never through each other
    points = []
    for hour in sorted({h for pair in quotes.values() for h in pair}):
        offers = [
            (pair[hour][0], pair[hour][1] * rates[hour][currency])
            for currency, pair in quotes.items() if hour in pair and currency in rates[hour]
        ]
        if offers:
            amount, value = max(offers)
            exalted = 1.0 if item_id == EXALTED else value / amount
            points.append(Point(hour, exalted, exalted / rates[hour][DIVINE] if DIVINE in rates[hour] else None, amount))
    return points


def exchange_history(db: sqlite3.Connection, league: str, item_id: str) -> list[Point]:
    quotes = {c: _pair(db, league, item_id, c) for c in (EXALTED, DIVINE, CHAOS) if c != item_id}
    return _exchange_points(item_id, quotes, _hourly_rates(db, league))


def exchange_histories(db: sqlite3.Connection, league: str) -> dict[str, list[Point]]:
    """The same for every item at once, in one pass over the trades."""
    ids = dict(db.execute("SELECT num, id FROM exchange_items"))
    main = {num: id for num, id in ids.items() if id in (EXALTED, DIVINE, CHAOS)}
    quotes: dict[str, dict[str, dict[int, tuple[int, int]]]] = {}
    marks = ",".join("?" * len(main))
    for a, b, hour, traded_a, traded_b in db.execute(
        f"""SELECT item_a, item_b, hour, traded_a, traded_b FROM exchange_trades
            WHERE league = ? AND (item_a IN ({marks}) OR item_b IN ({marks}))""",
        (league, *main, *main),
    ):
        if b in main:
            quotes.setdefault(ids[a], {}).setdefault(main[b], {})[hour] = (traded_a, traded_b)
        if a in main:
            quotes.setdefault(ids[b], {}).setdefault(main[a], {})[hour] = (traded_b, traded_a)
    rates = _hourly_rates(db, league)
    return {item_id: _exchange_points(item_id, pairs, rates) for item_id, pairs in quotes.items()}


_UNIQUE_ROWS = """SELECT p.item_id, s.collected_at, s.exalted_per_divine, p.divine, p.listings, p.week_trend
                  FROM unique_prices p JOIN unique_snapshots s ON s.id = p.snapshot WHERE s.league = ?"""


def unique_history(db: sqlite3.Connection, league: str, item_id: str) -> list[Point]:
    return _unique_points(db.execute(_UNIQUE_ROWS + " AND p.item_id = ? ORDER BY s.id", (league, item_id)).fetchall())


def unique_histories(db: sqlite3.Connection, league: str) -> dict[str, list[Point]]:
    """The same for every unique at once."""
    rows: dict[str, list[sqlite3.Row]] = {}
    for row in db.execute(_UNIQUE_ROWS + " ORDER BY s.id", (league,)):
        rows.setdefault(row["item_id"], []).append(row)
    return {item_id: _unique_points(found) for item_id, found in rows.items()}


def _unique_points(rows: list[sqlite3.Row]) -> list[Point]:
    """Our own snapshots, preceded by daily estimates from poe.ninja's trend at the first snapshot."""
    if not rows:
        return []
    points = [
        Point(int(datetime.fromisoformat(row["collected_at"]).timestamp()),
              row["divine"] * row["exalted_per_divine"], row["divine"], row["listings"])
        for row in rows
    ]
    trend = json.loads(rows[0]["week_trend"] or "[]")
    if not trend or trend[-1] is None or trend[-1] <= -100:
        return points
    first = datetime.fromisoformat(rows[0]["collected_at"])
    start_price = rows[0]["divine"] / (1 + trend[-1] / 100)
    earlier = [
        Point(int((first - timedelta(days=len(trend) - 1 - day)).timestamp()),
              None, start_price * (1 + change / 100), None, estimated=True)
        for day, change in enumerate(trend[:-1]) if change is not None
    ]
    return earlier + points


def find_exchange_items(db: sqlite3.Connection, version: str, text: str) -> list[sqlite3.Row]:
    query = """SELECT i.id, b.name FROM exchange_items i JOIN bases b ON b.id = i.id AND b.version = ?
               WHERE {} ORDER BY b.name"""
    exact = db.execute(query.format("b.name = ? COLLATE NOCASE"), (version, text)).fetchall()
    return exact or db.execute(query.format("instr(lower(b.name), lower(?)) > 0"), (version, text)).fetchall()


def find_uniques(db: sqlite3.Connection, league: str, text: str) -> list[sqlite3.Row]:
    query = """SELECT p.*, s.exalted_per_divine, s.last_checked_at FROM unique_prices p
               JOIN unique_snapshots s ON s.id = p.snapshot
               WHERE s.id IN (SELECT max(id) FROM unique_snapshots WHERE league = ? GROUP BY type)
                 AND {} ORDER BY p.name, p.divine"""
    exact = db.execute(query.format("p.name = ? COLLATE NOCASE"), (league, text)).fetchall()
    return exact or db.execute(query.format("instr(lower(p.name), lower(?)) > 0"), (league, text)).fetchall()


def priced_items(db: sqlite3.Connection, league: str, version: str | None) -> list[dict]:
    """Everything with a price history, for the picker on the trends page. `picture` is a path, which we may not hold yet."""
    exchange = db.execute(
        """SELECT i.id, coalesce(b.name, i.id) AS name, a.path AS picture FROM exchange_items i
           LEFT JOIN bases b ON b.id = i.id AND b.version = ?
           LEFT JOIN art a ON a.version = ? AND a.kind = 'base' AND a.id = i.id""",
        (version, version),
    )
    uniques = db.execute(
        """SELECT DISTINCT p.item_id, p.name, a.path AS picture FROM unique_prices p
           JOIN unique_snapshots s ON s.id = p.snapshot
           LEFT JOIN art a ON a.version = ? AND a.kind = 'unique' AND a.id = p.name WHERE s.league = ?""",
        (version, league),
    )
    found = [{"kind": "exchange", "id": row["id"], "name": row["name"], "detail": "", "picture": row["picture"]} for row in exchange]
    found += [
        {"kind": "unique", "id": row["item_id"], "name": row["name"],
         "detail": row["item_id"].removeprefix(row["name"]).strip(), "picture": row["picture"]}
        for row in uniques
    ]
    return sorted(found, key=lambda item: (item["name"].lower(), item["detail"]))
