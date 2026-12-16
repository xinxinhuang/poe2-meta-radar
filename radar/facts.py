"""Import game facts from RePoE and answer questions about item bases."""

import json
import math
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from .collector import Collector

FILES = ["base_items", "mods", "mods_by_base", "skill_gems", "uniques"]
TREE = "passive_skill_trees/Default"
TEXT_FILES = ["skills", "keywords", TREE]


# The game files give these built-in modifiers no display text. This wording is
# ours, read from the modifier's internal name, so it is always shown as such.
OUR_WORDING = {
    "SwordImplicitDisplayOffHandParry1": "Grants skill: Parry (while in off-hand)",
    "SwordImplicitGrantsTwoHandParry1": "Grants skill: Parry (two-handed)",
    "DaggerImplicitGrantsOffHandParry1": "Grants skill: Parry (while in off-hand)",
    "BucklerImplicitDisplayParry1": "Grants skill: Parry",
    "ShieldImplicitDisplayRaiseShield1": "Grants skill: Raise Shield",
    "SpearImplicitDisplaySpearThrow1": "Grants skill: Spear Throw",
    "TrapImplicitDisplayShrapnelTrap1": "Grants skill: Shrapnel Trap",
}
# The skill behind each of them, so its rules can be read.
GRANTED_SKILLS = {
    "SwordImplicitDisplayOffHandParry1": "ParrySwordPlayer",
    "SwordImplicitGrantsTwoHandParry1": "ParrySwordTwoHandPlayer",
    "DaggerImplicitGrantsOffHandParry1": "ParryDaggerPlayer",
    "BucklerImplicitDisplayParry1": "ParryPlayer",
    "ShieldImplicitDisplayRaiseShield1": "ShieldBlockPlayer",
    "SpearImplicitDisplaySpearThrow1": "SpearThrowPlayer",
    "TrapImplicitDisplayShrapnelTrap1": "ShrapnelTrapThrowPlayer",
}


class ImportRefused(Exception):
    """The new data looks wrong, so the last good copy stays in place."""


# --- The parts of each file we rely on. A changed format fails here. ---

class RawBase(BaseModel):
    name: str
    item_class: str
    domain: str
    release_state: str
    drop_level: int
    tags: list[str]
    implicits: list[str]
    properties: dict
    requirements: dict | None = None
    skills_granted: list[str] = Field(default_factory=list)


class RawStat(BaseModel):
    id: str
    min: float
    max: float


class RawMod(BaseModel):
    name: str
    domain: str
    generation_type: str
    type: str
    required_level: int
    stats: list[RawStat]
    text: str | None = None


class RawPool(BaseModel):
    bases: list[str]
    mods: dict[str, dict[str, dict[str, int]]]  # generation -> family -> mod id -> item level


class RawGemItem(BaseModel):
    display_name: str
    release_state: str


class RawGem(BaseModel):
    base_item: RawGemItem | None = None
    gem_type: str
    tags: list[str] | None = None
    grants_skills: list[str] = Field(default_factory=list)
    crafting_types: list[str] = Field(default_factory=list)
    recommended_supports: list[str] = Field(default_factory=list)


class RawStatSet(BaseModel):
    static: dict = Field(default_factory=dict)
    per_level: dict[int, dict] = Field(default_factory=dict)


class RawSkill(BaseModel):
    active_skill: dict | None = None
    per_level: dict[int, dict] = Field(default_factory=dict)
    stat_sets: list[RawStatSet] = Field(default_factory=list)


class RawKeyword(BaseModel):
    term: str
    definition: str


class RawPassive(BaseModel):
    id: str
    name: str
    ascendancy: str | None = None
    stats: dict[str, float] = Field(default_factory=dict)
    is_keystone: bool = False
    is_notable: bool = False
    is_jewel_socket: bool = False


class RawPlace(BaseModel):
    hash: int
    radius: int                    # which ring of the group it is on, and
    position_clockwise: int        # how many steps round it, from the top
    connections: list[int]
    splines: list[int]             # how each of those lines bends


class RawGroup(BaseModel):
    x: float
    y: float
    passives: list[RawPlace]


class RawTree(BaseModel):
    passives: dict[str, RawPassive]


class RawLayout(RawTree):
    groups: list[RawGroup] = Field(min_length=1)
    orbit_radii: list[float]
    skills_per_orbit: list[int]
    roots: list[int]


class RawUnique(BaseModel):
    id: str
    name: str
    item_class: str


def _parse(model, name: str, content: bytes):
    try:
        data = TypeAdapter(model).validate_json(content)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise ImportRefused(f"{name} has changed format: {first['msg']} at {where}") from error
    if not data:
        raise ImportRefused(f"{name} is empty")
    return data


def clean_text(text: str) -> str:
    """Turn '[ParriedDebuff|Parried]' into 'Parried' and '[Physical]' into 'Physical'."""
    return re.sub(r"\[(?:[^\[\]|]*\|)?([^\[\]|]*)\]", r"\1", text)


def published_version(collector: Collector) -> str:
    page = collector.fetch("repoe").decode("utf-8")
    found = re.search(r"<title>[^<]*version\s+([0-9][0-9a-z.]*)\s*</title>", page)
    if not found:
        raise ImportRefused("RePoE's index page no longer shows a game version")
    return found.group(1)


def update(collector: Collector, db: sqlite3.Connection) -> tuple[str, bool]:
    """Import whatever we lack of the published version. Returns (version, imported)."""
    version = published_version(collector)

    def download(names: list[str]) -> dict[str, bytes]:
        return {name: collector.fetch("repoe", f"{name}.min.json") for name in names}

    if not db.execute("SELECT 1 FROM game_versions WHERE version = ?", (version,)).fetchone():
        import_files(db, version, download(FILES + TEXT_FILES))
        return version, True
    if not db.execute("SELECT 1 FROM game_texts WHERE version = ? LIMIT 1", (version,)).fetchone():
        rows = _text_rows(version, download(["skill_gems"] + TEXT_FILES))
        with db:
            db.executemany("INSERT INTO game_texts VALUES (?,?,?,?,?)", rows)
        return version, True
    if not db.execute("SELECT 1 FROM passive_nodes WHERE version = ? LIMIT 1", (version,)).fetchone():
        layout = _layout_rows(version, download([TREE]))
        with db:
            _store_layout(db, layout)
        return version, True
    return version, False


Layout = tuple[list[tuple], list[tuple], list[tuple]]


def _layout_rows(version: str, files: dict[str, bytes]) -> Layout:
    """Where each passive is on the main tree, and the lines between them."""
    tree = _parse(RawLayout, TREE, files[TREE])
    places, links = {}, []
    roots = set(tree.roots)
    try:
        for group in tree.groups:
            for place in group.passives:
                passive = tree.passives[str(place.hash)]
                if passive.ascendancy:
                    continue
                angle = 2 * math.pi * place.position_clockwise / tree.skills_per_orbit[place.radius]
                radius = tree.orbit_radii[place.radius]
                kind = ("start" if place.hash in roots else "keystone" if passive.is_keystone else "notable" if passive.is_notable
                        else "jewel" if passive.is_jewel_socket else "small")
                places[place.hash] = (group, place, (version, place.hash, passive.id, passive.name, kind,
                                      group.x + radius * math.sin(angle), group.y - radius * math.cos(angle)))
        for group, place, _ in places.values():
            for other, spline in zip(place.connections, place.splines, strict=True):
                if other not in places:
                    continue
                there, end, _ = places[other]
                if spline == 0 and there is group and end.radius == place.radius:     # both on one ring: follow it
                    steps = tree.skills_per_orbit[place.radius]
                    ahead = (end.position_clockwise - place.position_clockwise) % steps
                    bend = tree.orbit_radii[place.radius] * (1 if ahead <= steps / 2 else -1)
                else:
                    bend = math.copysign(tree.orbit_radii[abs(spline)], spline) if 0 < abs(spline) < len(tree.orbit_radii) else 0
                links.append((version, place.hash, other, bend))
    except (KeyError, IndexError, ValueError) as error:
        raise ImportRefused(f"{TREE} has changed format: {error!r} in the layout") from error
    ascendancies = [(version, int(number), passive.id) for number, passive in tree.passives.items() if passive.ascendancy]
    return [row for *_, row in places.values()], links, ascendancies


def _store_layout(db: sqlite3.Connection, layout: Layout) -> None:
    nodes, links, ascendancies = layout
    db.executemany("INSERT INTO passive_nodes VALUES (?,?,?,?,?,?,?)", nodes)
    db.executemany("INSERT OR IGNORE INTO passive_links VALUES (?,?,?,?)", links)
    db.executemany("INSERT INTO ascendancy_nodes VALUES (?,?,?)", ascendancies)


def _skill_lines(skill: RawSkill, gem: RawGem, gem_names: dict[str, str]) -> list[str]:
    """Every rule of a skill. Rules and costs that change with level name the level they start at."""
    lines = [(skill.active_skill or {}).get("description") or ""]
    for stat_set in skill.stat_sets:
        lines += stat_set.static.get("stat_text", {}).values()
        shown: dict[str, str] = {}
        for level in sorted(stat_set.per_level):
            for stat, text in (stat_set.per_level[level].get("stat_text") or {}).items():
                if shown.get(stat) != text:
                    shown[stat] = text
                    lines.append(f"Level {level}: {text}")
    for level in sorted(skill.per_level):
        lines += [f"Level {level}: Costs {amount} {kind}" for kind, amount in (skill.per_level[level].get("costs") or {}).items()]
    if gem.tags:
        lines.append("Gem tags: " + ", ".join(gem.tags))
    supports = [gem_names[s] for s in gem.recommended_supports if s in gem_names]
    if supports:
        lines.append("Recommended supports: " + ", ".join(supports))
    return [clean_text(line).replace("\r", "").replace("\n", " / ") for line in dict.fromkeys(lines) if line]


def _text_rows(version: str, files: dict[str, bytes]) -> list[tuple]:
    gems = _parse(dict[str, RawGem], "skill_gems", files["skill_gems"])
    skills = _parse(dict[str, RawSkill], "skills", files["skills"])
    keywords = _parse(dict[str, RawKeyword], "keywords", files["keywords"])
    tree = _parse(RawTree, "passive_skill_trees/Default", files["passive_skill_trees/Default"])
    gem_names = {id: gem.base_item.display_name for id, gem in gems.items() if gem.base_item}
    rows = {}
    for id, gem in gems.items():
        if gem.base_item and gem.base_item.release_state == "released":
            for skill in gem.grants_skills:
                if skill in skills:
                    lines = _skill_lines(skills[skill], gem, gem_names)
                    rows["skill", skill] = (gem.base_item.display_name, "\n".join(lines))
    for id, keyword in keywords.items():
        rows["keyword", id] = (keyword.term, clean_text(keyword.definition).replace("\r", ""))
    for passive in tree.passives.values():
        stats = "\n".join(f"{stat} {value:g}" for stat, value in passive.stats.items())
        rows["passive", passive.id] = (passive.name, stats)
    return [(version, kind, id, name, text) for (kind, id), (name, text) in rows.items()]


def import_files(db: sqlite3.Connection, version: str, files: dict[str, bytes]) -> None:
    bases = _parse(dict[str, RawBase], "base_items", files["base_items"])
    mods = _parse(dict[str, RawMod], "mods", files["mods"])
    pools = _parse(dict[str, dict[str, RawPool]], "mods_by_base", files["mods_by_base"])
    gems = _parse(dict[str, RawGem], "skill_gems", files["skill_gems"])
    uniques = _parse(dict[str, RawUnique], "uniques", files["uniques"])

    pool_of: dict[str, str] = {}
    pool_rows = []
    for item_class, by_tags in pools.items():
        for tags, pool in by_tags.items():
            pool_id = f"{item_class}|{tags}"
            pool_of.update(dict.fromkeys(pool.bases, pool_id))
            for generation, families in pool.mods.items():
                for family, tiers in families.items():
                    for mod_id, item_level in tiers.items():
                        if mod_id not in mods:
                            raise ImportRefused(f"mods_by_base names an unknown modifier: {mod_id}")
                        pool_rows.append((version, pool_id, generation, family, mod_id, item_level))

    texts = _text_rows(version, files)
    layout = _layout_rows(version, files)

    with db:  # all or nothing
        db.execute(
            "INSERT INTO game_versions VALUES (?, ?)",
            (version, datetime.now(timezone.utc).isoformat()),
        )
        db.executemany(
            "INSERT INTO bases VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (version, id, b.name, b.item_class, b.domain, b.release_state, b.drop_level,
                 json.dumps(b.requirements or {}), json.dumps(b.properties), json.dumps(b.tags),
                 json.dumps(b.implicits), json.dumps(b.skills_granted), pool_of.get(id))
                for id, b in bases.items()
            ],
        )
        db.executemany(
            "INSERT INTO mods VALUES (?,?,?,?,?,?,?,?,?)",
            [
                (version, id, m.name, m.domain, m.generation_type, m.type, m.required_level,
                 clean_text(m.text) if m.text else None, json.dumps([s.model_dump() for s in m.stats]))
                for id, m in mods.items()
            ],
        )
        db.executemany("INSERT INTO pool_mods VALUES (?,?,?,?,?,?)", pool_rows)
        db.executemany(
            "INSERT INTO gems VALUES (?,?,?,?,?,?,?)",
            [
                (version, id, g.base_item.display_name, g.gem_type, g.base_item.release_state,
                 json.dumps(g.crafting_types), json.dumps(g.recommended_supports))
                for id, g in gems.items() if g.base_item
            ],
        )
        db.executemany(
            "INSERT INTO uniques VALUES (?,?,?,?)",
            [(version, key, u.name, u.item_class) for key, u in uniques.items()],
        )
        db.executemany("INSERT INTO game_texts VALUES (?,?,?,?,?)", texts)
        _store_layout(db, layout)


# --- Questions ---

@dataclass
class TopTier:
    generation: str
    family: str
    item_level: int
    text: str


@dataclass
class BaseRecord:
    version: str
    id: str
    name: str
    item_class: str
    drop_level: int
    requirements: dict
    properties: dict
    built_in: list[str]
    top_tiers: list[TopTier]


def find_bases(db: sqlite3.Connection, version: str, text: str) -> list[sqlite3.Row]:
    """Exact name first; otherwise every equippable base containing the text."""
    query = """SELECT id, name, item_class, drop_level FROM bases
               WHERE version = ? AND domain = 'item' AND release_state = 'released'
                 AND pool IS NOT NULL AND name NOT LIKE '%[DNT%' AND {} ORDER BY name, drop_level, id"""
    exact = db.execute(query.format("name = ? COLLATE NOCASE"), (version, text)).fetchall()
    return exact or db.execute(query.format("instr(lower(name), lower(?)) > 0"), (version, text)).fetchall()


def _stat_wording(stats: list[dict]) -> str:
    return ", ".join(
        f"{s['id']} {s['min']:g}" if s["min"] == s["max"] else f"{s['id']} {s['min']:g}-{s['max']:g}" for s in stats
    )


def mod_wording(db: sqlite3.Connection, version: str, mod_id: str) -> str | None:
    """The modifier's text, marked when the wording is not the game's. None if it does not exist."""
    mod = db.execute("SELECT text, stats FROM mods WHERE version = ? AND id = ?", (version, mod_id)).fetchone()
    if mod is None:
        return None
    if mod["text"]:
        return mod["text"]
    if mod_id in OUR_WORDING:
        return f"{OUR_WORDING[mod_id]} (our wording)"
    return f"{_stat_wording(json.loads(mod['stats']))} (no game text)"


def _built_in(db: sqlite3.Connection, version: str, implicits: list[str], skills: list[str]) -> list[str]:
    lines = []
    for skill in skills:
        gem = db.execute(
            "SELECT name FROM gems WHERE version = ? AND id = ? COLLATE NOCASE", (version, skill)
        ).fetchone()
        lines.append(f"Grants skill: {gem['name'] if gem else skill}")
    return lines + [mod_wording(db, version, implicit) or f"{implicit} (no game text)" for implicit in implicits]


def describe_base(db: sqlite3.Connection, version: str, base_id: str) -> BaseRecord:
    row = db.execute("SELECT * FROM bases WHERE version = ? AND id = ?", (version, base_id)).fetchone()
    if row is None:
        raise KeyError(base_id)
    tiers = db.execute(
        """SELECT p.generation, p.family, p.item_level, m.text, m.id AS mod_id
           FROM pool_mods p JOIN mods m ON m.version = p.version AND m.id = p.mod_id
           WHERE p.version = ? AND p.pool = ? AND p.generation IN ('prefix', 'suffix')
           ORDER BY p.item_level""",
        (version, row["pool"]),
    ).fetchall()
    top: dict[tuple[str, str], TopTier] = {}
    for tier in tiers:  # rising item level, so the last one wins
        top[tier["generation"], tier["family"]] = TopTier(
            tier["generation"], tier["family"], tier["item_level"], tier["text"] or tier["mod_id"]
        )
    return BaseRecord(
        version=version, id=row["id"], name=row["name"], item_class=row["item_class"],
        drop_level=row["drop_level"], requirements=json.loads(row["requirements"]),
        properties=json.loads(row["properties"]),
        built_in=_built_in(db, version, json.loads(row["implicits"]), json.loads(row["skills_granted"])),
        top_tiers=sorted(top.values(), key=lambda t: (t.generation, -t.item_level, t.family)),
    )
