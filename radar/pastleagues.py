"""What uniques cost in earlier leagues, to tell which ones tend to rise. Imported once from files downloaded by hand from
poe2scout; nothing here goes online. Days count from each league's start, so day 5 of one can be put beside day 5 of another."""

import gzip
import json
import sqlite3
from bisect import bisect
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median

DAY = 86400
LAST_DAY = 75
WORTH, LISTED = 0.1, 5      # an item is kept if it ever cost this many Divine with this many for sale

# Oldest first. Forbidden Rites ran beside Runes of Aldur, and its uniques are only known from day 8.
LEAGUES = {
    "Dawn of the Hunt": "2025-04-04T19:00:00+00:00",
    "Rise of the Abyssal": "2025-08-29T19:00:00+00:00",
    "Fate of the Vaal": "2025-12-12T19:00:00+00:00",
    "Runes of Aldur": "2026-05-29T19:00:00+00:00",
    "Forbidden Rites": "2026-09-04T19:00:00+00:00",
}

Key = tuple[str, str]                        # name and base
Curve = dict[int, tuple[float, int]]         # day -> price in Divine, number listed


def day_of(time: float, start: float) -> int:
    return round((time - start) / DAY)


def _seconds(text: str) -> float:
    """poe2scout writes seven decimals, which Python does not read."""
    return datetime.fromisoformat(text[:19] + "+00:00").timestamp()


def _rate(days: list[tuple[float, float]], time: float) -> float:
    """Exalted for one Divine at this moment, in a straight line between the averages of two days."""
    after = bisect(days, (time,))
    if after in (0, len(days)):
        return days[min(after, len(days) - 1)][1]
    (t0, before), (t1, later) = days[after - 1], days[after]
    return before + (later - before) * (time - t0) / (t1 - t0)


def import_files(db: sqlite3.Connection, folder: Path) -> list[str]:
    """Read every league whose files are in the folder. Importing again replaces what was there."""
    lines = []
    for league, started in LEAGUES.items():
        stem, start = league.lower().replace(" ", "-"), datetime.fromisoformat(started).timestamp()
        uniques, orb = folder / f"{stem}.uniques.jsonl", folder / f"{stem}.divine-daily.json"
        if not uniques.exists() or not orb.exists():
            lines.append(f"{league}: no files")
            continue
        averages = [(_seconds(row["Time"] + "T12:00:00"), row["Average"]) for row in json.loads(orb.read_text())["DailyStats"]]
        averages.sort()
        rows = []
        for text in uniques.open(encoding="utf-8"):
            item, readings = json.loads(text), defaultdict(list)
            for reading in item["History"]:
                time = _seconds(reading["Time"])
                if reading["Price"] and 0 <= (day := day_of(time, start)) <= LAST_DAY:
                    readings[day].append((reading["Price"] / _rate(averages, time), reading["Quantity"]))
            days = {day: (median(p for p, _ in found), round(median(n for _, n in found))) for day, found in readings.items()}
            if any(price >= WORTH and listed >= LISTED for price, listed in days.values()):
                rows += [(league, item["Name"], item["Type"], day, float(f"{price:.4g}"), listed) for day, (price, listed) in sorted(days.items())]
        with db:
            db.execute("DELETE FROM past_leagues WHERE league = ?", (league,))
            db.execute("INSERT INTO past_leagues VALUES (?, ?)", (league, int(start)))
            db.executemany("INSERT INTO past_prices VALUES (?,?,?,?,?,?)", rows)
            db.executemany("INSERT OR REPLACE INTO past_orb VALUES (?,?,?)",
                           [(league, day, round(value, 1)) for time, value in averages if 0 <= (day := day_of(time, start)) <= LAST_DAY])
        lines.append(f"{league}: {len({row[1:3] for row in rows})} uniques, {len(rows)} daily prices")
    return lines


def curves(db: sqlite3.Connection) -> dict[str, dict[Key, Curve]]:
    """Every earlier league, oldest first."""
    found: dict[str, dict[Key, Curve]] = {row["league"]: {} for row in db.execute("SELECT league FROM past_leagues ORDER BY started")}
    for league, name, base, day, divine, listings in db.execute("SELECT league, name, base, day, divine, listings FROM past_prices"):
        found[league].setdefault((name, base), {})[day] = (divine, listings)
    return found


def orb(db: sqlite3.Connection) -> dict[str, dict[int, float]]:
    found: dict[str, dict[int, float]] = {}
    for row in db.execute("SELECT o.* FROM past_orb o JOIN past_leagues l USING (league) ORDER BY l.started, o.day"):
        found.setdefault(row["league"], {})[row["day"]] = row["exalted"]
    return found
