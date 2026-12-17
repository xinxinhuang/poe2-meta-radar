"""What rises and falls fastest: over the last 24 hours, and since the league began.

Changes are measured in Divine. Exalted loses value all league long, so measured in Exalted nearly everything
seems to rise. The order is the same either way, as every item is divided by the same rate.
"""

import sqlite3
from bisect import bisect_left
from datetime import datetime
from statistics import median

from .prices import DIVINE, HOUR, Point, exchange_histories, find_uniques, unique_histories

DAY = 24 * HOUR
WINDOW = 6 * HOUR      # one hour alone jumps about, so a price is the middle of the hourly prices in six
HOURS_NEEDED = 4       # of those six, with trades
WORTH_NEEDED = 5       # Divine that changed hands in those six
FIRST_DAY_HOURS = 6    # hours with trades in an item's first day, to compare with it
LISTED_NEEDED = 20     # uniques for sale; with fewer, one seller sets the price
WIDEST_GAP = 36 * HOUR # between two prices of a unique, to say what it cost in between
TREND_STEPS = 40


def _between(points: list[Point], start: int, end: int) -> list[Point]:
    """Those with a Divine price, from `start` up to but not including `end`."""
    return [p for p in points if start <= p.time < end and p.divine is not None]


def _trusted(points: list[Point]) -> bool:
    return len(points) >= HOURS_NEEDED and sum(p.divine * p.amount for p in points) >= WORTH_NEEDED


def _change(now: float, before: float | None) -> float | None:
    return round(now / before - 1, 4) if before else None


def _trend(points: list[Point], start: int, end: int) -> list[float | None]:
    """The middle price of each even step from the league's start to now, for a small line."""
    step = max(WINDOW, -(-(end - start) // TREND_STEPS))
    found: dict[int, list[float]] = {}
    for p in points:
        if p.divine is not None and start <= p.time < end:
            found.setdefault((p.time - start) // step, []).append(p.divine)
    return [float(f"{median(found[n]):.4g}") if n in found else None for n in range(-(-(end - start) // step))]


def price_at(points: list[Point], time: int) -> float | None:
    """A unique's price at a time between two we know, in a straight line from one to the other."""
    after = bisect_left(points, time, key=lambda p: p.time)
    if after == len(points):
        return points[-1].divine
    if points[after].time == time:
        return points[after].divine
    if after == 0 or points[after].time - points[after - 1].time > WIDEST_GAP:
        return None
    left, right = points[after - 1], points[after]
    return left.divine + (right.divine - left.divine) * (time - left.time) / (right.time - left.time)


def _well_listed(points: list[Point]) -> list[Point]:
    """A unique's prices from times when enough were for sale. The daily estimates are worked out from our first price, so they count only if it does."""
    ours = [p for p in points if not p.estimated]
    first_counts = bool(ours) and (ours[0].amount or 0) >= LISTED_NEEDED
    return [p for p in points if (first_counts if p.estimated else (p.amount or 0) >= LISTED_NEEDED)]


def _exchange(histories: dict[str, list[Point]], names: dict[str, str], start: int, end: int) -> tuple[list[dict], int]:
    found, thin = [], 0
    for item_id, points in histories.items():
        if item_id == DIVINE or not points:
            continue
        now = _between(points, end - WINDOW, end)
        if not _trusted(now):
            thin += 1
            continue
        day_ago = _between(points, end - DAY - WINDOW, end - DAY)
        first_day = _between(points, points[0].time, points[0].time + DAY)
        price = median(p.divine for p in now)
        # An item that began trading today has no first day to compare with yet.
        settled = len(first_day) >= FIRST_DAY_HOURS and points[0].time + DAY <= end - WINDOW
        found.append({
            "kind": "exchange", "id": item_id, "name": names.get(item_id, item_id), "detail": "",
            "divine": price, "exalted": median(p.exalted for p in now),
            "day": _change(price, median(p.divine for p in day_ago) if _trusted(day_ago) else None),
            "league": _change(price, median(p.divine for p in first_day) if settled else None),
            "since": points[0].time, "amount": sum(p.amount for p in _between(points, end - DAY, end)),
            "trend": _trend(points, start, end),
        })
    return found, thin


def _uniques(db: sqlite3.Connection, league: str, start: int) -> tuple[list[dict], int, int | None]:
    histories, latest = unique_histories(db, league), find_uniques(db, league, "")
    found, thin, checked = [], 0, None
    for row in latest:
        points, now = histories[row["item_id"]], int(datetime.fromisoformat(row["last_checked_at"]).timestamp())
        checked = min(checked or now, now)
        if (row["listings"] or 0) < LISTED_NEEDED:
            thin += 1
            continue
        solid = _well_listed(points)
        from_start = solid[0].time == points[0].time and points[0].time <= now - DAY
        found.append({
            "kind": "unique", "id": row["item_id"], "name": row["name"], "detail": row["item_id"].removeprefix(row["name"]).strip(),
            "divine": row["divine"], "exalted": row["divine"] * row["exalted_per_divine"],
            "day": _change(row["divine"], price_at(solid, now - DAY)),
            "league": _change(row["divine"], points[0].divine) if from_start else None,
            "since": points[0].time, "amount": row["listings"],
            "trend": _trend(points, min(start, points[0].time), now + 1),
        })
    return found, thin, checked


def _divine_orb(points: list[Point], end: int) -> dict | None:
    """The yardstick itself, which can only be measured in Exalted."""
    middle = lambda start, stop: median(prices) if (prices := [p.exalted for p in points if start <= p.time < stop]) else None
    now = middle(end - WINDOW, end)
    if now is None:
        return None
    return {"kind": "exchange", "id": DIVINE, "exalted": now, "day": _change(now, middle(end - DAY - WINDOW, end - DAY)),
            "league": _change(now, middle(points[0].time, points[0].time + DAY))}


def movers(db: sqlite3.Connection, league: str, version: str | None) -> dict:
    """Every item with a price we can trust, with how it changed. The page sorts them."""
    first, last = db.execute(
        "SELECT min(hour), max(hour) FROM exchange_hours WHERE league = ? AND markets > 0", (league,)).fetchone()
    result = {"league": league, "start": first, "end": None, "checked": None, "divine_orb": None,
              "exchange": [], "uniques": [], "thin": {"exchange": 0, "uniques": 0}}
    if first is not None:
        end = last + HOUR
        histories = exchange_histories(db, league)
        names = dict(db.execute("SELECT i.id, b.name FROM exchange_items i JOIN bases b ON b.id = i.id AND b.version = ?", (version,)))
        result["end"], result["divine_orb"] = end, _divine_orb(histories.get(DIVINE, []), end)
        result["exchange"], result["thin"]["exchange"] = _exchange(histories, names, first, end)
    result["uniques"], result["thin"]["uniques"], result["checked"] = _uniques(db, league, first if first is not None else 2**40)
    return result
