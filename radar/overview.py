"""Every build we know of, from the published list and the characters here: which are published most, which are new, and the rest.
It counts creators, so it says what is published, not what is played."""

import re
from dataclasses import dataclass
from datetime import date, timedelta

from . import art, catalog, published, view

TOP = 3
FEWEST = 2                # one creator alone makes no top build and no new one worth showing
NEW = 6
WEEK = timedelta(days=7)
RISING_AFTER = 14         # days of our own record before two weeks can be compared
UNUSED = "[DNT"           # ascendancies the game's files name but nobody can play


@dataclass
class Listed:
    """A build on the published list."""
    playing: catalog.Playing
    known: bool              # whether the game data has a skill of this name
    creators: list[dict]     # each with their first day with this build and their latest video, the latest first, and the videos that have a page of their own
    videos: int

    def since(self, after: date, until: date) -> int:
        """How many creators published it for the first time after one day, up to and including another."""
        return sum(after.isoformat() < one["first"] <= until.isoformat() for one in self.creators)


def _plain(name: str) -> str:
    """The list writes Master-at-Arms where the game has Master at Arms."""
    return re.sub(r"[\W_]", "", name.lower())


def _ascendancies(s: view.Subject) -> dict[str, str]:
    return {row["id"]: row["name"] for row in s.db.execute("SELECT id, name FROM art WHERE version = ? AND kind = 'ascendancy' ORDER BY id", (s.version,))
            if not row["name"].startswith(UNUSED)}


def listed(s: view.Subject) -> dict[str, Listed]:
    """The published builds of this league by their address. A skill or ascendancy the game data does not know keeps the list's name."""
    skills = {row["name"].lower(): (row["id"], row["name"]) for row in s.db.execute(
        "SELECT name, min(id) AS id FROM game_texts WHERE version = ? AND kind = 'skill' AND name != '' GROUP BY name", (s.version,))}
    names = _ascendancies(s)
    ascendancies = {_plain(name): (id, name) for id, name in names.items()}
    groups: dict[str, Listed] = {}
    for row in published.videos(s.db, s.league):       # the newest first
        skill, name = skills.get(row["skill"].lower(), (row["skill"], row["skill"]))
        id, ascendancy = ascendancies.get(_plain(row["ascendancy"]), (_plain(row["ascendancy"]), row["ascendancy"])) if row["ascendancy"] else ("", "")
        one = catalog.Playing(skill, name, id, ascendancy, catalog.class_of(id) if id in names else row["class_name"])
        build = groups.setdefault(one.address, Listed(one, row["skill"].lower() in skills, [], 0))
        build.videos += 1
        same = next((creator for creator in build.creators if creator["id"] == row["creator"]), None)
        if same:
            same["first"] = row["published"]
            same["videos"] += 1
        else:
            build.creators.append(same := {"id": row["creator"], "name": row["creator_name"], "title": row["title"], "first": row["published"], "published": row["published"],
                                   "videos": 1, "url": f"https://www.youtube.com/watch?v={row['video']}", "pages": []})
        if row["has_page"]:
            same["pages"].append({"video": row["video"], "title": row["title"], "published": row["published"], "code": bool(row["code_url"])})
    return groups


def _picture(s: view.Subject, id: str) -> art.Picture | None:
    return art.find(s.db, s.version, id)


def wanted_pictures(s: view.Subject) -> list[str]:
    """The ascendancies of the menu and the skill of every listed build, those most published first."""
    builds = sorted(listed(s).values(), key=lambda build: -len(build.creators))
    found = [_picture(s, id) for id in [*_ascendancies(s), *(build.playing.skill for build in builds)]]
    return list(dict.fromkeys(picture.path for picture in found if picture and picture.path))


def page(s: view.Subject, scope: str, full: list[catalog.Playing], saved: list[catalog.Playing], followed: list[catalog.Playing],
         main: catalog.Playing | None, drafted: list[str] = ()) -> dict:
    """`scope` is an ascendancy's id, a class, or nothing for all. `saved` is what each of your own characters plays, and `followed` the
    published ones we hold. `drafted` are the addresses with a draft by an AI. The lists hold addresses of `builds`, which has every build whatever the scope, so the page can search them all."""
    ascendancies, known, days = _ascendancies(s), listed(s), published.days(s.db)
    classes = list(dict.fromkeys(catalog.class_of(id) for id in ascendancies))
    if scope and scope not in ascendancies and scope not in classes:
        raise KeyError(scope)
    last = date.fromisoformat(days[-1]) if days else date.min + 2 * WEEK
    rising = len(days) >= RISING_AFTER

    everyone = {address: build.playing for address, build in known.items()}
    for one in [*full, *(one for one in [*saved, *followed] if one.skill)]:
        everyone.setdefault(one.address, one)
    cards = {}
    for address, one in everyone.items():
        build, held = known.get(address), sum(one.same_as(other) for other in [*saved, *followed])
        picture = _picture(s, one.skill)
        cards[address] = {
            "address": address, "skill": one.skill_name, "where": one.where, "ascendancy": one.ascendancy, "class": one.class_name,
            "url": view._url(s, picture.path) if picture else None, "known": build is None or build.known,
            "depth": "full" if any(catalog.opens(other, one, saved) for other in full) else "draft" if held and address in drafted else "basic" if held else "listed", "characters": held,
            "creators": len(build.creators) if build else 0, "videos": build.videos if build else 0,
            "new": build.since(last - WEEK, last) if build else 0, "week_before": build.since(last - 2 * WEEK, last - WEEK) if build else 0,
            "latest": build.creators[0]["published"] if build else ""}
    order = sorted(cards.values(), key=lambda card: (-card["creators"], card["skill"], card["where"]))
    inside = [card for card in order if scope in ("", card["ascendancy"], card["class"])]

    # A video that only names a class says nothing about an ascendancy, so it has no part in either list
    ranked = [card for card in inside if card["creators"] >= FEWEST and card["ascendancy"]]
    top = [card for card in ranked if card["creators"] >= ranked[min(TOP, len(ranked)) - 1]["creators"]]
    fresh = [card for card in ranked if card not in top and card["new"] >= FEWEST and (not rising or card["new"] > card["week_before"])]
    fresh.sort(key=lambda card: card["latest"], reverse=True)
    fresh.sort(key=lambda card: (card["week_before"] - card["new"], card["creators"]) if rising else (-card["new"], card["creators"]))
    yours = sorted((card for card in order if any(everyone[card["address"]].same_as(one) for one in saved)), key=lambda card: (not main or card["address"] != main.address, -card["characters"]))
    return {
        "league": s.league, "scope": scope, "scope_name": ascendancies.get(scope, scope), "days": len(days), "first_day": days[0] if days else None, "last_day": days[-1] if days else None,
        "rising": rising, "rising_after": RISING_AFTER, "unsorted": published.unsorted(s.db, s.league),
        "menu": [{"id": name, "name": name, "ascendancies": [
            {"id": id, "name": ascendancy, "url": view._url(s, picture.path) if (picture := _picture(s, id)) else None, "builds": sum(card["ascendancy"] == id for card in order)}
            for id, ascendancy in ascendancies.items() if catalog.class_of(id) == name]} for name in classes],
        "yours": [card["address"] for card in yours],
        "top": [{"address": card["address"], "rank": 1 + sum(other["creators"] > card["creators"] for other in top)} for card in top],
        "fresh": [card["address"] for card in fresh[:NEW]], "builds": order}
