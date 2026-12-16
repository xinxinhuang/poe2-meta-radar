"""The page of a build without a file: what the characters we hold of it use and share, without AI and without advice."""

import re
from types import SimpleNamespace

from . import art, builds, catalog, character, gear, prices, published, view, wording
from .character import SET_OF, Character, Side


def group(s: view.Subject, one: catalog.Playing, saved: list[Side], you: str) -> tuple[list[Side], list[Side]]:
    """Those the page is about, the main character or else the highest one first, and those who play the build but do not count."""
    alike = [side for side in saved if side.playing(s).same_as(one)]
    if not alike:
        return [], []
    lead = next((side for side in alike if side.id == you), None) or max(alike, key=lambda side: side.character.level)
    others = [side for side in alike if side is not lead]
    return [lead, *(side for side in others if not character.outside(s, side, lead))], [side for side in others if character.outside(s, side, lead)]


def _words(s: view.Subject, id: str) -> str:
    """What a skill or support gem does. The game breaks long lines with a slash."""
    row = s.db.execute("SELECT text FROM game_texts WHERE version = ? AND kind = 'skill' AND id = ?", (s.version, id)).fetchone()
    return row["text"].split("\n")[0].replace(" / ", " ") if row else ""


def _skills(s: view.Subject, one: catalog.Playing, people: list[Character]) -> list[dict]:
    """The build's own skill first, then what most of them use."""
    ids = {gem.name: gem.id for person in people for skill in person.skills for gem in (skill, *skill.supports)}

    def users(cells: list) -> list[int]:
        return [index for index, cell in enumerate(cells) if cell]

    rows = []
    for row in character._skills(s, people):
        gems = []
        for gem in row["gems"]:
            shown = next(cell for cell in gem["cells"] if cell)
            gems.append({**shown, "who": users(gem["cells"]), "says": _words(s, ids[shown["name"]])})
        rows.append({"name": row["name"], "url": row["url"], "who": users(row["cells"]), "says": _words(s, ids[row["name"]]), "gems": gems,
                     "main": catalog._skill(s.db, s.version, ids[row["name"]])[0] == one.skill})
    return sorted(rows, key=lambda row: (not row["main"], -len(row["who"]), -len(row["gems"])))


def _weapons(s: view.Subject, person: Character) -> list[dict]:
    """What it holds in each weapon set."""
    sets: dict[int, list[dict]] = {}
    for slot, number in SET_OF.items():
        if item := person.gear.get(slot):
            picture, stats = gear.picture(s, item), gear.weapon_stats(s, item)
            sets.setdefault(number, []).append({"name": item.name, "base": item.base, "kind": "unique" if item.rarity == "UNIQUE" else "base",
                                                "url": view._url(s, picture.path) if picture else None, "dps": stats and stats["dps"]})
    return [{"number": number, "items": items} for number, items in sorted(sets.items())]


def _uniques(s: view.Subject, people: list[Character]) -> list[dict]:
    latest = {row["item_id"]: row for row in prices.find_uniques(s.db, s.league, "")}
    rows = []
    for name in dict.fromkeys(name for person in people for name in person.uniques):
        picture, id = art.find(s.db, s.version, name), view.plain_id(latest, name)
        text = s.db.execute("SELECT text FROM unique_texts WHERE name = ? ORDER BY length(item_id) LIMIT 1", (name,)).fetchone()
        worn = next(item for person in people for item in person.gear.values() if item.rarity == "UNIQUE" and item.name == name)
        rows.append({"name": name, "base": worn.base, "who": [index for index, person in enumerate(people) if name in person.uniques],
                     "each": max(person.uniques.count(name) for person in people), "url": view._url(s, picture.path) if picture else None,
                     "lines": text["text"].split("\n") if text else worn.lines, "price": view._price(latest, id) if id else None, "trade": view._trade(s, "unique", name)})
    return sorted(rows, key=lambda row: (-len(row["who"]), row["name"]))


def _ascendancy(s: view.Subject, people: list[Character]) -> list[dict]:
    """The large ascendancy points anyone took. The game data does not say in which order."""
    rows = []
    for node in character.ascendancy_points(s):
        who = [index for index, person in enumerate(people) if node["number"] in person.passives]
        if who:
            picture = art.find(s.db, s.version, node["id"])
            rows.append({"name": node["name"], "who": who, "url": view._url(s, picture.path) if picture else None, "lines": wording.lines(s.db, s.version, node["text"])})
    return sorted(rows, key=lambda row: (-len(row["who"]), row["name"]))


def _passives(s: view.Subject, people: list[Side]) -> dict:
    """The same facts a full build gives for its tree, for every notable and keystone anyone took."""
    nodes, words, users = [], {}, {}
    for row in s.db.execute("""SELECT n.number, n.id, n.name, n.kind, t.text FROM passive_nodes n JOIN game_texts t ON t.version = n.version AND t.kind = 'passive' AND t.id = n.id
                               WHERE n.version = ? AND n.kind IN ('notable', 'keystone')""", (s.version,)):
        if who := [index for index, side in enumerate(people) if row["number"] in side.character.passives]:
            name = row["name"].strip()
            nodes.append(builds.Passive.model_construct(name=name, passive=row["id"], gives="", because="", highlights=[], untested=None, told_by=""))
            words[row["number"]] = row["kind"] == "keystone" and wording.keystone(s.db, s.version, name) or wording.lines(s.db, s.version, row["text"])
            users[row["number"]] = who
    plan = builds.Passives.model_construct(nodes=nodes, amulet=None, trees=[side.tree for side in people])
    found = view.passive_facts(view.replace(s, build=s.build.model_copy(update={"passives": plan})), SimpleNamespace(passives=[(node, []) for node in nodes]))
    for node in found["nodes"]:
        node |= {"lines": words[node["number"]], "who": users[node["number"]]}
    # Numbered in this order: the main character's own first, one weapon set after the other
    found["nodes"].sort(key=lambda node: (0 not in node["who"], node["taken"][0]["set"] or 0, -len(node["who"]), node["name"]))
    return found


def page(s: view.Subject, one: catalog.Playing, saved: list[Side], you: str) -> dict:
    """`basic` is what the characters use, and `passives` has the shape of a full build's, so the same tree draws it. Every `who`
    below is a list of places in `people`."""
    people, apart = group(s, one, saved, you)
    if not people:
        return {}
    characters, elsewhere = [side.character for side in people], {}
    for side in saved:
        if (plays := side.playing(s)).skill == one.skill and not plays.same_as(one):
            elsewhere.setdefault(plays.where, []).append(side.name)

    def about(side: Side) -> dict:
        person = side.character
        return {"id": side.id, "name": side.name, "level": person.level, "url": side.url, "league": character.league(s, side),
                "instilled": person.instilled, "weapons": _weapons(s, person)}

    return {"passives": _passives(s, people), "basic": {
        "people": [about(side) for side in people], "sure": character.sureness(len(people) - 1),
        "apart": [{"name": side.name, "why": character.outside(s, side, people[0])} for side in apart],
        # The same skill on another ascendancy can be compared for gems and gear, but says nothing about this ascendancy
        "elsewhere": [{"where": where, "names": names} for where, names in elsewhere.items()],
        "skills": _skills(s, one, characters), "uniques": _uniques(s, characters), "ascendancy": _ascendancy(s, characters),
        "videos": published.creators(s.db, one.ascendancy_name, one.skill_name) if one.ascendancy_name else []}}
