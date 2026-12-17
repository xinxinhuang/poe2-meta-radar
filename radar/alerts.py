"""Items that may be about to move, and whether earlier alerts were right.

The rules were chosen on 16 December 2026 by replaying five earlier leagues day by day, each judged only by the leagues before it.
`record` repeats that replay, so the page can say how often a rule was right at this point of a league, not only overall.
Nothing here buys, sells or asks a site for anything.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from statistics import median

from . import movers, pastleagues, prices
from .pastleagues import DAY, Curve, Key, day_of
from .patches import Announcement
from .sources import League

HOUR = 3600
WAIT = 7                # days until an alert is judged
MOVED = 0.2             # a price that moved less than this is called flat
WORTH, LISTED = 0.1, 5  # Divine, and number for sale. Below these one seller sets the price, or a trade is not worth the trouble.

AGREEING = 2            # earlier leagues in which it must have risen, with none in which it did not
FLOOD = 1.5             # this many times as many for sale as two days before
FLOOD_WORTH, FLOOD_LISTED = 1, 10
FLOOD_DAYS, FLOOD_SLACK = 2, 12 * HOUR
PATCH_DAYS = 4          # a patch is news for this long

STAGES = ((2, 3), (4, 7), (8, 14), (15, 30), (31, 60))      # parts of a league that behave differently
FEW = 10                # cases below which a record says too little


def stage_of(day: int) -> tuple[int, int] | None:
    return next((stage for stage in STAGES if stage[0] <= day <= stage[1]), None)


# --- The rules ---

def week_after(curve: Curve, day: int) -> float | None:
    """How a price changed in the week after this day of a league: 0.5 is half as much again."""
    nearest = lambda wanted: next((curve[wanted + off] for off in (0, -1, 1) if wanted + off in curve), None)
    then, later = nearest(day), nearest(day + WAIT)
    if not then or not later or then[0] < WORTH or then[1] < LISTED:
        return None
    return later[0] / then[0] - 1


def rises_again(changes: list[float]) -> bool:
    return len(changes) >= AGREEING and all(change >= MOVED for change in changes)


def is_flood(divine: float, listed: int, before: int) -> bool:
    return divine >= FLOOD_WORTH and before >= FLOOD_LISTED and listed >= FLOOD * before


# --- How the rules did in earlier leagues ---

def _tally(changes: list[tuple[float, Key]]) -> dict:
    values = [change for change, _ in changes]
    return {"cases": len(values), "items": len({key for _, key in changes}), "median": round(median(values), 3) if values else None,
            "rose": sum(v >= MOVED for v in values), "fell": sum(v <= -MOVED for v in values), "few": len(values) < FEW}


def record(leagues: dict[str, dict[Key, Curve]]) -> dict[str, dict]:
    """For each part of a league: what happened a week after each rule spoke, and to the uniques it did not speak of.
    An item counts once for each day the rule held, so `items` says how many different ones that were."""
    found = {}
    names = list(leagues)
    for first, last in STAGES:
        riser, others, flood, calm = [], [], [], []
        for number, league in enumerate(names):
            for key, curve in leagues[league].items():
                earlier = [leagues[name][key] for name in names[:number] if key in leagues[name]]
                for day in range(first, last + 1):
                    change = week_after(curve, day)
                    if change is None:
                        continue
                    past = [c for c in (week_after(one, day) for one in earlier) if c is not None]
                    if len(past) >= AGREEING:
                        (riser if rises_again(past) else others).append((change, key))
                    now, before = curve.get(day), curve.get(day - FLOOD_DAYS)
                    if now and before and now[0] >= FLOOD_WORTH and before[1] >= FLOOD_LISTED:
                        (flood if is_flood(*now, before[1]) else calm).append((change, key))
        found[f"{first}-{last}"] = {"riser": {"called": _tally(riser), "others": _tally(others)},
                                    "flood": {"called": _tally(flood), "others": _tally(calm)}}
    return found


# --- Raising alerts ---

@dataclass
class Listed:
    """One unique as poe.ninja has it now."""
    item_id: str
    name: str
    base: str
    divine: float
    listings: int
    checked: int
    points: list[prices.Point]

    def listed_before(self) -> int | None:
        """How many were for sale two days ago."""
        wanted = self.checked - FLOOD_DAYS * DAY
        near = [p for p in self.points if p.amount is not None and abs(p.time - wanted) <= FLOOD_SLACK]
        return min(near, key=lambda p: abs(p.time - wanted)).amount if near else None


def listed_now(db: sqlite3.Connection, league: str) -> list[Listed]:
    histories = prices.unique_histories(db, league)
    return [Listed(row["item_id"], row["name"], row["base"] or "", row["divine"], row["listings"] or 0,
                   int(datetime.fromisoformat(row["last_checked_at"]).timestamp()), histories[row["item_id"]])
            for row in prices.find_uniques(db, league, "")]


def started(league: League) -> float:
    return (league.started or league.prices_from).timestamp()


def past_of(item: Listed, leagues: dict[str, dict[Key, Curve]], day: int) -> list[dict]:
    """What it did in the week after this same day of each earlier league."""
    found = []
    for league, items in leagues.items():
        curve = items.get((item.name, item.base))
        if curve is None:      # some bases were renamed, which only matters when the name has more than one
            same = [one for (name, _), one in items.items() if name == item.name]
            curve = same[0] if len(same) == 1 else None
        if curve and (change := week_after(curve, day)) is not None:
            found.append({"league": league, "change": round(change, 3)})
    return found


def update(db: sqlite3.Connection, league: League, announcements: list[Announcement]) -> str:
    """Raise what the newest prices call for. An item gets one alert of a kind until that one has been judged. Returns a line for the log."""
    leagues, start = pastleagues.curves(db), started(league)
    patches: dict[str, list[sqlite3.Row]] = {}
    for row in db.execute("SELECT * FROM patch_lines ORDER BY released, rowid"):
        patches.setdefault(row["name"], []).append(row)
    counts: dict[str, int] = {}

    def add(item: Listed, kind: str, call: str, why: dict, ref: str = "") -> None:
        # A patch or announcement is news once. The others may speak again when the last one has been judged.
        said = db.execute("SELECT 1 FROM alerts WHERE league = ? AND kind = ? AND item_id = ? AND ref = ? AND (ref != '' OR raised_at > ?)",
                          (league.name, kind, item.item_id, ref, item.checked - WAIT * DAY)).fetchone()
        if not said:
            db.execute("""INSERT INTO alerts (league, kind, ref, call, item_id, name, base, raised_at, day, divine, listings, why)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (league.name, kind, ref, call, item.item_id, item.name, item.base, item.checked, day_of(item.checked, start),
                        item.divine, item.listings, json.dumps(why, ensure_ascii=False)))
            counts[kind] = counts.get(kind, 0) + 1

    with db:
        for item in listed_now(db, league.name):
            if item.divine < WORTH:
                continue
            if item.listings >= LISTED:
                past = past_of(item, leagues, day_of(item.checked, start))
                if rises_again([one["change"] for one in past]):
                    add(item, "riser", "rise", {"past": past})
                before = item.listed_before()
                if before is not None and is_flood(item.divine, item.listings, before):
                    add(item, "flood", "fall", {"before": before})
            for version in dict.fromkeys(row["version"] for row in patches.get(item.name, [])):
                about = [row for row in patches[item.name] if row["version"] == version]
                released = date.fromisoformat(about[0]["released"])
                if 0 <= (datetime.fromtimestamp(item.checked).date() - released).days <= PATCH_DAYS:
                    add(item, "patch", "", {"lines": [row["line"] for row in about], "released": about[0]["released"]}, version)
            for one in announcements:
                if expected := one.uniques.get(item.name):
                    add(item, "announced", expected.call, {"why": expected.why, "title": one.title, "url": one.url}, one.id)
    names = {"riser": "repeat risers", "flood": "listing floods", "patch": "patch mentions", "announced": "announced changes"}
    return ", ".join(f"{number} new {names[kind]}" for kind, number in counts.items()) or "nothing new"


# --- The scorecard ---

def _typical(items: list[Listed], raised: int, until: int) -> float | None:
    """What the middle unique did over the same days, so that a falling market does not make every warning look wise."""
    changes = []
    for item in items:
        then, later = movers.price_at(item.points, raised), movers.price_at(item.points, until)
        if then and later and then >= WORTH:
            changes.append(later / then - 1)
    return round(median(changes), 3) if len(changes) >= FEW else None


def _verdict(call: str, change: float) -> str:
    if abs(change) < MOVED:
        return "flat"
    return "" if not call else "right" if (change > 0) == (call == "rise") else "wrong"


_past: dict[tuple, tuple[dict[str, dict[Key, Curve]], dict[str, dict]]] = {}


def past(db: sqlite3.Connection) -> tuple[dict[str, dict[Key, Curve]], dict[str, dict]]:
    """Earlier leagues and how the rules did in them. They change only when `import-past-leagues` runs again, and the
    replay takes about 0.2 s, so both are kept until the leagues or their number of prices change."""
    file = next((row["file"] for row in db.execute("PRAGMA database_list") if row["name"] == "main"), "")
    key = (file or id(db), tuple(tuple(row) for row in db.execute("SELECT league, started FROM past_leagues ORDER BY started")),
           db.execute("SELECT count(*) FROM past_prices").fetchone()[0])
    if not file or key not in _past:
        leagues = pastleagues.curves(db)
        found = leagues, record(leagues)
        if not file:            # a database in memory, as in tests, is never kept
            return found
        _past.clear()
        _past[key] = found
    return _past[key]


def page(db: sqlite3.Connection, league: League, announcements: list[Announcement]) -> dict:
    """Everything the Alerts page shows."""
    (leagues, stages), start, items = past(db), started(league), listed_now(db, league.name)
    by_id = {item.item_id: item for item in items}
    checked = max((item.checked for item in items), default=None)
    day = day_of(checked, start) if checked else None
    typical: dict[tuple[int, int], float | None] = {}
    alerts = []
    for row in db.execute("SELECT * FROM alerts WHERE league = ? ORDER BY raised_at DESC, divine DESC", (league.name,)):
        item, due = by_id.get(row["item_id"]), row["raised_at"] + WAIT * DAY
        until = min(due, item.checked) if item else None
        price = movers.price_at(item.points, until) if item else None
        change = price / row["divine"] - 1 if price else None
        done = item is not None and item.checked >= due
        span = (row["raised_at"], until)
        if until and span not in typical:
            typical[span] = _typical(items, *span) if until > row["raised_at"] else None
        alerts.append({
            "id": row["id"], "kind": row["kind"], "ref": row["ref"], "call": row["call"], "item_id": row["item_id"], "name": row["name"], "base": row["base"],
            "raised_at": row["raised_at"], "due": due, "day": row["day"], "was": {"divine": row["divine"], "listings": row["listings"]},
            "now": {"divine": item.divine, "listings": item.listings} if item else None,
            "change": round(change, 3) if change is not None and until > row["raised_at"] else None, "typical": typical.get(span),
            "done": done, "verdict": _verdict(row["call"], change) if done and change is not None else None, "why": json.loads(row["why"]),
        })
    score = {}
    for kind in ("riser", "flood", "announced", "patch"):
        ours = [one for one in alerts if one["kind"] == kind]
        judged = [one for one in ours if one["done"] and one["change"] is not None]
        compared = [one["typical"] for one in judged if one["typical"] is not None]
        score[kind] = {"open": sum(not one["done"] for one in ours), "judged": len(judged),
                       **{word: sum(one["verdict"] == word for one in judged) for word in ("right", "wrong", "flat")},
                       "median": round(median(one["change"] for one in judged), 3) if judged else None,
                       "typical": round(median(compared), 3) if compared else None}
    return {"league": league.name, "day": day, "checked": checked, "wait": WAIT, "stage": stage_of(day) if day is not None else None,
            "stages": stages, "past_leagues": list(leagues), "orb": _orb(db, day), "alerts": alerts, "score": score,
            "announced": [one.model_dump(mode="json") for one in announcements]}


def _orb(db: sqlite3.Connection, day: int | None) -> list[dict]:
    """How the Divine Orb moved against Exalted in the two weeks after this day of each earlier league."""
    found = []
    for league, days in pastleagues.orb(db).items() if day is not None else ():
        if day in days and day + 14 in days:
            found.append({"league": league, "change": round(days[day + 14] / days[day] - 1, 3)})
    return found
