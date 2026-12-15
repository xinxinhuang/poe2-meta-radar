"""The base finder. It searches every base, modifier and unique for what a build's jobs want.

It works only from the phrases in each job's "wants", never from the options a person listed,
so it can turn up routes nobody wrote down."""

import json
import sqlite3
from dataclasses import dataclass, field

from . import facts
from .builds import Build, Job, Want, words_pattern

# Found in the data, but never picked up off the ground as gear.
NOT_GEAR = ("HiddenItem", "FishingRod")


@dataclass
class Base:
    id: str
    name: str
    item_class: str
    filter_class: str      # the name loot filters use, such as "Two Hand Swords"
    drop_level: int
    properties: dict
    rules: list[tuple[str, str]]   # (what is built in, the skill wording behind it or "")
    pool: str
    required: int = 0      # the character level needed to use it
    implicits: list[str] = field(default_factory=list)

    @property
    def physical_dps(self) -> float:
        p = self.properties
        if not p.get("attack_time"):
            return 0.0
        return (p["physical_damage_min"] + p["physical_damage_max"]) / 2 / p["attack_time"] * 1000


@dataclass
class Match:
    job: Job
    want: Want
    kind: str              # built-in | modifier | unique | strongest
    names: list[str]       # bases, or the unique; for a modifier, the item classes
    text: str              # the words that matched
    via: str = ""          # for a granted skill, the skill wording that matched
    item_level: int = 0
    bases: list[Base] = field(default_factory=list)
    item_id: str = ""
    item_class: str = ""   # for a unique, when its base is known


def droppable_bases(db: sqlite3.Connection, version: str) -> list[Base]:
    """Ordinary gear bases. Runeforged variants, event rewards and bases that only exist as uniques are left out."""
    skills_of: dict[str, list[str]] = {}
    for row in db.execute("SELECT name, text FROM game_texts WHERE version = ? AND kind = 'skill'", (version,)):
        skills_of.setdefault(row["name"], []).append(row["text"])
    text_of = dict(db.execute("SELECT id, text FROM game_texts WHERE version = ? AND kind = 'skill'", (version,)).fetchall())
    gem_names = {
        row["id"].lower(): row["name"] for row in db.execute("SELECT id, name FROM gems WHERE version = ?", (version,))
    }
    found = []
    for row in db.execute(
        f"""SELECT * FROM bases WHERE version = ? AND domain = 'item' AND release_state = 'released'
            AND pool IS NOT NULL AND item_class NOT IN ({','.join('?' * len(NOT_GEAR))}) ORDER BY drop_level, name""",
        (version, *NOT_GEAR),
    ):
        if (row["name"].startswith(("Runeforged ", "Runemastered ", "[DNT")) or "Unique" in row["id"] or "Demigod" in row["id"]
                or "not_for_sale" in json.loads(row["tags"])):
            continue
        rules = []
        for implicit in json.loads(row["implicits"]):
            skill = facts.GRANTED_SKILLS.get(implicit)
            rules.append((facts.mod_wording(db, version, implicit) or implicit, text_of.get(skill, "")))
        granted = [gem_names.get(gem.lower(), gem) for gem in json.loads(row["skills_granted"])]
        for name in granted:
            label = f"Grants skill: {name}" if len(granted) == 1 else f"Can grant {name}, one of {len(granted)} listed skills"
            rules.append((label, "\n".join(skills_of.get(name, []))))
        found.append(Base(row["id"], row["name"], row["item_class"], row["pool"].split("|")[0], row["drop_level"],
                          json.loads(row["properties"]), rules, row["pool"],
                          (json.loads(row["requirements"] or "null") or {}).get("level", 0), json.loads(row["implicits"])))
    return found


def _line_with(want: Want, text: str) -> str | None:
    """The first line holding one of the wanted phrases and none of the unwanted ones."""
    for line in text.split("\n"):
        if any(words_pattern(p).search(line) for p in want.finds) and not any(words_pattern(p).search(line) for p in want.skip):
            return line.strip()
    return None


def _built_in(job: Job, want: Want, bases: list[Base]) -> list[Match]:
    grouped: dict[tuple[str, str], Match] = {}
    for base in bases:
        for label, skill_text in base.rules:
            direct = _line_with(want, label)
            via = None if direct else _line_with(want, skill_text)
            if direct or via:
                match = grouped.setdefault((label, via or ""), Match(job, want, "built-in", [], label, via or ""))
                if base.name not in match.names:
                    match.names.append(base.name)
                    match.bases.append(base)
    return list(grouped.values())


def _rollable_rows(db: sqlite3.Connection, version: str) -> list[sqlite3.Row]:
    return db.execute(
        """SELECT p.pool, p.generation, p.family, p.item_level, m.text FROM pool_mods p
           JOIN mods m ON m.version = p.version AND m.id = p.mod_id
           WHERE p.version = ? AND p.generation IN ('prefix', 'suffix', 'corrupted') AND m.text IS NOT NULL
           ORDER BY p.item_level""",
        (version,),
    ).fetchall()


def _modifiers(rows: list[sqlite3.Row], job: Job, want: Want, bases: list[Base]) -> list[Match]:
    classes: dict[str, set[str]] = {}
    for base in bases:
        classes.setdefault(base.pool, set()).add(base.item_class)
    wanted = {text for text in {row["text"] for row in rows} if _line_with(want, text)}  # each wording is checked once
    best: dict[tuple, sqlite3.Row] = {}
    for row in rows:
        if row["text"] in wanted and row["pool"] in classes:
            for item_class in classes[row["pool"]]:
                best[item_class, row["generation"], row["family"]] = row  # rising level, so the top tier wins
    grouped: dict[tuple, Match] = {}
    for (item_class, generation, _), row in sorted(best.items()):
        text = row["text"].replace("\n", " / ") + (" (only by corrupting)" if generation == "corrupted" else "")
        match = grouped.setdefault((text, row["item_level"]), Match(job, want, "modifier", [], text, item_level=row["item_level"]))
        if item_class not in match.names:
            match.names.append(item_class)
    return sorted(grouped.values(), key=lambda m: (-m.item_level, m.text))


def _uniques(db: sqlite3.Connection, version: str, job: Job, want: Want, allowed: set[str]) -> list[Match]:
    base_class = dict(db.execute("SELECT name, item_class FROM bases WHERE version = ?", (version,)).fetchall())
    found: dict[str, Match] = {}
    for row in db.execute("SELECT item_id, name, text FROM unique_texts ORDER BY length(item_id)"):
        item_class = base_class.get(row["item_id"].removeprefix(row["name"]).strip())
        if item_class and item_class not in allowed:
            continue
        line = _line_with(want, row["text"])
        if line and row["name"] not in found:  # shortest id first: the plain version, not a Runeforged one
            found[row["name"]] = Match(job, want, "unique", [row["name"]], line, item_id=row["item_id"], item_class=item_class or "")
    return list(found.values())


def unique_base_name(db: sqlite3.Connection, name: str) -> str:
    rows = db.execute("SELECT item_id FROM unique_texts WHERE name = ?", (name,)).fetchall()
    return min((row["item_id"] for row in rows), key=len, default="").removeprefix(name).strip()  # Runeforged ones are longer


def strongest(job: Job, want: Want, bases: list[Base]) -> list[Match]:
    found = []
    for item_class in want.classes:
        ranked = sorted((b for b in bases if b.item_class == item_class), key=lambda b: -b.physical_dps)[:want.strongest]
        for place, base in enumerate(ranked, start=1):
            found.append(Match(job, want, "strongest", [base.name],
                               f"#{place} {item_class} for base physical damage per second ({base.physical_dps:.0f})", bases=[base]))
    return found


def find(db: sqlite3.Connection, version: str, build: Build, bases: list[Base] | None = None) -> list[Match]:
    bases = droppable_bases(db, version) if bases is None else bases
    rows = _rollable_rows(db, version)
    matches = []
    for job in build.jobs:
        for want in job.wants:
            allowed = set(want.classes or build.gear)
            usable = [base for base in bases if base.item_class in allowed]
            if want.strongest:
                matches += strongest(job, want, usable)
            else:
                matches += _built_in(job, want, usable)
                if want.list_uniques:
                    matches += _uniques(db, version, job, want, allowed)
                matches += _modifiers(rows, job, want, usable)
    return matches


def rollable(db: sqlite3.Connection, version: str, build: Build, base: Base, item_level: int) -> list[tuple[Job, Want, str, int, int]]:
    """Wanted modifiers this base can roll at this item level: (job, want, best text now, its level, level of the top tier)."""
    tiers: dict[tuple, list[sqlite3.Row]] = {}
    for row in db.execute(
        """SELECT p.generation, p.family, p.item_level, m.text FROM pool_mods p
           JOIN mods m ON m.version = p.version AND m.id = p.mod_id
           WHERE p.version = ? AND p.pool = ? AND p.generation IN ('prefix', 'suffix') AND m.text IS NOT NULL
           ORDER BY p.item_level""",
        (version, base.pool),
    ):
        tiers.setdefault((row["generation"], row["family"]), []).append(row)
    found = []
    for job in build.jobs:
        for want in job.wants:
            if want.strongest or base.item_class not in (want.classes or build.gear):
                continue
            for rows in tiers.values():
                wanted = [row for row in rows if _line_with(want, row["text"])]
                reachable = [row for row in wanted if row["item_level"] <= item_level]
                if reachable:
                    found.append((job, want, reachable[-1]["text"].replace("\n", " / "), reachable[-1]["item_level"], wanted[-1]["item_level"]))
    return found
