"""Characters read from Path of Building codes: keeping several, and comparing one with any number of others.

Path of Building signs in to Path of Exile itself, so this app never sees an account, a password or a token."""

import base64
import binascii
import hashlib
import json
import re
import sqlite3
import zlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cache, cached_property
from pathlib import Path
from xml.etree import ElementTree

from . import art, builds, catalog, finder, gear, prices, published, trade, view

LONGEST_CODE = 500_000           # characters; real ones are about 10,000
LARGEST_EXPORT = 10_000_000      # bytes once unpacked, so a tiny code cannot fill the memory
# What every character or its weapon has, which nobody chooses
BASIC = re.compile(r"SkillGemPlayerDefault|SkillGemParry|SkillGemShieldBlock")
BASIC_NAMES = {"", "Dodge Roll", "Raise Shield", "Parry"}
SLOTS = ("Weapon 1", "Weapon 2", "Weapon 1 Swap", "Weapon 2 Swap", "Weapon 1 Set 3", "Weapon 2 Set 3", "Helmet", "Body Armour",
         "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Ring 3", "Belt", "Charm 1", "Charm 2", "Charm 3", "Flask 1", "Flask 2")
SET_OF = {"Weapon 1": 1, "Weapon 2": 1, "Weapon 1 Swap": 2, "Weapon 2 Swap": 2, "Weapon 1 Set 3": 3, "Weapon 2 Set 3": 3}
RESISTANCES = {"FireResist": "Fire", "ColdResist": "Cold", "LightningResist": "Lightning"}
RESISTANCE_CAP = 75
CAMPAIGN_PENALTY = 60            # what finishing the campaign takes from each of these resistances
DAMAGE, HEALTH = "CombinedDPS", "TotalEHP"
NUMBERS = [(DAMAGE, "Damage per second", ""), (HEALTH, "Effective health", ""), ("Life", "Life", ""), ("Armour", "Armour", "")]


class CodeRefused(Exception):
    """What was pasted is not a character we can read. The message is for the person who pasted it."""


@dataclass
class Socketed:
    kind: str            # "rune" | "jewel" | "empty"
    name: str = ""
    base: str = ""
    rarity: str = ""
    id: str = ""
    lines: list[str] = field(default_factory=list)


@dataclass
class Item:
    rarity: str
    name: str
    base: str            # the same as the name for magic and normal items
    lines: list[str]     # its modifiers, as the game words them
    made: list[tuple[str, str]] = field(default_factory=list)    # those it was found or made with, and Path of Building's mark for how
    built_in: list[str] = field(default_factory=list)            # what its base always has
    added: list[str] = field(default_factory=list)               # runes and enchantments
    enchanted: list[str] = field(default_factory=list)           # enchantments not bound to a rune socket (often corruption)
    sockets: list[Socketed] = field(default_factory=list)
    quality: int = 0
    base_id: str = ""    # Path of Building's internal base id, when the export names it
    armour: int | None = None
    evasion: int | None = None
    energy_shield: int | None = None
    charm_slots: int | None = None
    item_level: int | None = None
    needs_level: int | None = None       # to wear it, which a modifier can raise above what its base needs

    @property
    def own(self) -> list[str]:
        return [text for text, _ in self.made]


@dataclass
class Skill:
    id: str
    name: str
    level: int
    quality: int
    supports: list["Support"]


@dataclass
class Support:
    id: str
    name: str


@dataclass
class Character:
    level: int
    class_name: str
    ascendancy: str
    main: list[int]                        # passives used with every weapon set
    sets: dict[int, list[int]]             # and those used only with one
    gear: dict[str, Item] = field(default_factory=dict)
    skills: list[Skill] = field(default_factory=list)
    stats: dict[str, float] = field(default_factory=dict)    # only what Path of Building worked out itself
    main_skill: str = ""                                     # the skill its damage is for
    main_skill_id: str = ""
    ascendancy_id: str = ""                                  # as the game knows it, such as Duelist1
    jewels: list[Item] = field(default_factory=list)          # in the passive tree's jewel sockets

    @cached_property
    def passives(self) -> set[int]:
        return {*self.main, *(node for nodes in self.sets.values() for node in nodes)}

    @property
    def uniques(self) -> list[str]:
        return [item.name for item in self.gear.values() if item.rarity == "UNIQUE"]

    @property
    def instilled(self) -> str | None:
        amulet = self.gear.get("Amulet")
        found = [match.group(1) for line in (amulet.lines if amulet else []) if (match := re.match(r"Allocates (.+)", line))]
        return found[0] if found else None


def unpack(code: str) -> str:
    """The export inside a Path of Building code."""
    text = "".join(code.split())
    if not text:
        raise CodeRefused("Paste a Path of Building code first.")
    if text.startswith("http"):
        raise CodeRefused("That is a link. Open it, copy the code itself, and paste that.")
    if len(text) > LONGEST_CODE:
        raise CodeRefused("That is far longer than a Path of Building code.")
    try:
        packed = base64.b64decode(text.replace("-", "+").replace("_", "/") + "=" * (-len(text) % 4), validate=True)
        reader = zlib.decompressobj()
        export = reader.decompress(packed, LARGEST_EXPORT)
        if not reader.eof:
            raise CodeRefused("The code is cut short. Copy all of it and try again.")
        return export.decode("utf-8")
    except (binascii.Error, zlib.error, UnicodeDecodeError) as error:
        raise CodeRefused("That is not a Path of Building code. It is one long line of letters and numbers.") from error


def _numbers(text: str | None) -> list[int]:
    return [int(number) for number in (text or "").split(",") if number.strip()]


def _item(text: str) -> Item:
    lines = [line.strip() for line in text.strip().split("\n") if line.strip()]
    rarity = lines[0].removeprefix("Rarity:").strip().upper() if lines and lines[0].startswith("Rarity:") else "NORMAL"
    names = lines[1:3] if rarity in ("RARE", "UNIQUE") else lines[1:2]
    start = next((at for at, line in enumerate(lines) if line.startswith("Implicits:")), len(lines)) + 1
    headers = lines[:start - 1]
    quality = next((int(found.group(1)) for line in headers if (found := re.match(r"Quality:\s*\+?(\d+)", line))), 0)
    base_id = next((line.removeprefix("Base Type Id:").strip() for line in headers if line.startswith("Base Type Id:")), "")
    header_int = lambda key: next((int(found.group(1)) for line in headers if (found := re.match(rf"{key}:\s*(\d+)", line))), None)
    socket_tokens = next((line.removeprefix("Sockets:").split() for line in headers if line.startswith("Sockets:")), [])
    runes = [(line.removeprefix("Rune:").strip(), "") for line in headers if line.startswith("Rune:")]
    runes += [("", line.removeprefix("Rune ID:").strip()) for line in headers if line.startswith("Rune ID:")]
    sockets: list[Socketed] = []
    rune_at = 0
    for token in socket_tokens:
        if token == "J":
            sockets.append(Socketed("empty_jewel"))
        else:
            r_name, r_id = runes[rune_at] if rune_at < len(runes) else ("", "")
            rune_at += 1
            if (r_name and r_name != "None") or (r_id and r_id != "None"):
                sockets.append(Socketed("rune", name="" if r_name == "None" else r_name, id="" if r_id == "None" else r_id))
            else:
                sockets.append(Socketed("empty"))
    built_in = re.sub(r"\D", "", lines[start - 1]) if start <= len(lines) else ""
    item = Item(rarity, names[0] if names else "Unknown item", names[-1] if names else "", [], sockets=sockets, quality=quality, base_id=base_id,
                armour=header_int("Armour"), evasion=header_int("Evasion"), energy_shield=header_int("Energy Shield"),
                charm_slots=header_int("Charm Slots"), item_level=header_int("Item Level"), needs_level=header_int("LevelReq"))
    for at, line in enumerate(lines[start:]):
        marks, text = re.findall(r"\{([^}]*)\}", re.match(r"(\{[^}]*\})*", line).group()), re.sub(r"^(\{[^}]*\})+", "", line).strip()
        if not text:
            continue
        item.lines.append(text)
        if {"enchant", "rune"} & set(marks):
            item.added.append(text)
            if "enchant" in marks and "rune" not in marks:
                item.enchanted.append(text)
        elif at < int(built_in or 0):
            item.built_in.append(text)
        else:
            item.made.append((text, next((mark for mark in marks if mark in ("fractured", "desecrated", "crafted")), "")))
    return item


def _main_skill(build: ElementTree.Element, used: ElementTree.Element | None) -> tuple[str, str]:
    """Its name and id, or two empty texts. Built-in weapon attacks and defensive skills are never a main skill."""
    groups, chosen = list(used) if used is not None else [], int(build.get("mainSocketGroup") or 1)
    if not 0 < chosen <= len(groups):
        return "", ""
    active = [
        (gem.get("nameSpec", ""), gem.get("skillId", ""))
        for gem in groups[chosen - 1].findall("Gem")
        if "SupportGem" not in gem.get("gemId", "") and not BASIC.search(gem.get("gemId", ""))
        and gem.get("nameSpec", "") not in BASIC_NAMES
    ]
    place = groups[chosen - 1].get("mainActiveSkill") or "1"
    return active[int(place) - 1] if place.isdigit() and 0 < int(place) <= len(active) else active[0] if active else ("", "")


def _chosen(parent: ElementTree.Element | None, tag: str, active: str) -> ElementTree.Element | None:
    """Path of Building can hold several trees, item sets and skill sets. This is the one in use."""
    if parent is None:
        return None
    found = parent.findall(tag)
    wanted = parent.get(active, "1")
    by_id = next((one for one in found if one.get("id") == wanted), None)
    by_place = found[int(wanted) - 1] if wanted.isdigit() and 0 < int(wanted) <= len(found) else None
    return by_id if by_id is not None else by_place if by_place is not None else found[0] if found else None


def read(code: str) -> Character:
    export = unpack(code)
    if "<!DOCTYPE" in export or "<!ENTITY" in export:
        raise CodeRefused("That code holds something a Path of Building export never does.")
    try:
        root = ElementTree.fromstring(export)
    except ElementTree.ParseError as error:
        raise CodeRefused("The code unpacks, but what is inside is damaged. Export it again.") from error
    if root.tag != "PathOfBuilding2":
        raise CodeRefused("That is a Path of Exile 1 build. Use Path of Building for PoE2." if root.tag == "PathOfBuilding"
                          else "That is not a Path of Building export.")
    build, spec = root.find("Build"), _chosen(root.find("Tree"), "Spec", "activeSpec")
    if build is None or spec is None:
        raise CodeRefused("The export has no character or passive tree in it.")
    try:
        sets = {number: _numbers(own.get("nodes")) for number in (1, 2, 3) if (own := spec.find(f"WeaponSet{number}")) is not None}
        apart = {node for nodes in sets.values() for node in nodes}
        gear, skills = {}, []
        holder = root.find("Items")
        items = {item.get("id"): _item(item.text or "") for item in (holder if holder is not None else []) if item.tag == "Item"}
        worn, used = _chosen(holder, "ItemSet", "activeItemSet"), _chosen(root.find("Skills"), "SkillSet", "activeSkillSet")
        jewel_slots: dict[str, list[Item]] = {}
        for slot in worn if worn is not None else []:
            sname, iid = slot.get("name", ""), slot.get("itemId", "")
            if slot.tag == "Slot" and sname in SLOTS and iid in items:
                gear[sname] = items[iid]
            elif slot.tag == "Slot" and (jmatch := re.fullmatch(r"(.+) Jewel Socket \d+", sname)) and iid in items:
                jewel_slots.setdefault(jmatch.group(1), []).append(items[iid])
        for sname, jewels in jewel_slots.items():
            if sname in gear:
                it, j_iter = gear[sname], iter(jewels)
                updated = []
                for sock in it.sockets:
                    if sock.kind == "empty_jewel" and (jewel := next(j_iter, None)) is not None:
                        updated.append(Socketed("jewel", name=jewel.name, base=jewel.base, rarity=jewel.rarity, lines=jewel.lines))
                    else:
                        updated.append(sock)
                for jewel in j_iter:
                    updated.append(Socketed("jewel", name=jewel.name, base=jewel.base, rarity=jewel.rarity, lines=jewel.lines))
                gear[sname] = replace(it, sockets=updated)
        for group in used if used is not None else []:
            gems = [gem for gem in group.findall("Gem") if gem.get("enabled") != "false"]
            active = [gem for gem in gems if "SupportGem" not in gem.get("gemId", "")]
            supports = [Support(gem.get("skillId", ""), gem.get("nameSpec", "")) for gem in gems if "SupportGem" in gem.get("gemId", "")]
            skills += [Skill(gem.get("skillId", ""), gem.get("nameSpec", ""), int(gem.get("level", 1)), int(gem.get("quality") or 0), supports)
                       for gem in active if group.get("enabled") != "false" and not BASIC.search(gem.get("gemId", ""))
                       and gem.get("nameSpec", "") not in BASIC_NAMES]
        sockets = spec.find("Sockets")
        jewels = [items[socket.get("itemId", "")] for socket in (sockets if sockets is not None else [])
                  if socket.tag == "Socket" and socket.get("itemId", "0") != "0" and socket.get("itemId", "") in items]
        main_skill, main_skill_id = _main_skill(build, used)
        return Character(
            level=int(build.get("level", 1)), class_name=build.get("className", ""), ascendancy=build.get("ascendClassName", ""),
            main=[node for node in dict.fromkeys(_numbers(spec.get("nodes"))) if node not in apart], sets=sets, gear=gear, skills=skills, jewels=jewels,
            stats={stat.get("stat", ""): float(stat.get("value", 0)) for stat in build.findall("PlayerStat")},
            main_skill=main_skill, main_skill_id=main_skill_id, ascendancy_id=spec.get("ascendancyInternalId", ""))
    except ValueError as error:
        raise CodeRefused("The export is in a format this app does not know yet.") from error


# --- Keeping them. One file for each character, on this PC only, in the data folder, which is not in Git. ---

@dataclass
class Side:
    """One character in a comparison: one you saved, or a published one the build follows."""
    id: str
    name: str
    character: Character
    tree: builds.Tree
    url: str = ""        # its page, if we know it
    read: str = ""       # when a published character was read
    saved_at: str = ""   # when a saved one was last loaded
    added_at: str = ""
    plays: str = ""      # the main skill's id when you corrected what Path of Building says
    build: builds.Build | None = None    # for a published one, the build that follows it

    @property
    def creators(self) -> bool:
        """Loaded from a creator's page, so it is someone to learn from and never your own."""
        return self.url.startswith("https://www.poebuilds.cc/")

    def playing(self, s: view.Subject) -> catalog.Playing:
        """A published character plays the build that follows it, whatever skill its code was left on."""
        if self.build:
            return catalog.of_build(s.db, s.version, self.build)
        one = self.character
        skill, name = next(((skill.id, skill.name) for skill in one.skills if skill.id == self.plays), (one.main_skill_id, one.main_skill))
        return catalog.playing(s.db, s.version, skill, name, one.ascendancy_id, one.ascendancy, one.class_name)


def _id(name: str) -> str:
    """Names can be in any script, so the file is named after a short fingerprint of the name."""
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:12]


PAGE = re.compile(r"https://poe\.ninja/poe2/[\w%./-]{1,300}|https://www\.poebuilds\.cc/poe2/build/([\w-]{1,20})")


def save(folder: Path, code: str, now: datetime, name: str = "", url: str = "") -> Side:
    """Loading a name again updates it. The same code under another name is the same character, so it takes the new name."""
    character, time = read(code), now.isoformat()
    name = " ".join(name.split()) or f"Level {character.level} {character.ascendancy or character.class_name}"
    file = folder / f"{_id(name)}.json"
    packed = "".join(code.split())
    before = _load(file) if file.exists() else None
    for other in folder.glob("*.json"):
        if other != file and f'"code": "{packed}"' in other.read_text(encoding="utf-8"):
            before = before or _load(other)
            other.unlink()
    folder.mkdir(parents=True, exist_ok=True)
    _write(file, {"name": name, "added_at": before.added_at if before else time, "saved_at": time, "code": packed,
                  "url": url if PAGE.fullmatch(url) else before.url if before else "", "plays": before.plays if before else ""})
    return _load(file)


def _write(file: Path, kept: dict) -> None:
    fresh = file.with_suffix(".new")
    fresh.write_text(json.dumps(kept), encoding="utf-8")
    fresh.replace(file)


def correct(folder: Path, id: str, skill: str) -> bool:
    """Keep which of its skills a saved character is really about. An empty one goes back to what its code says."""
    file = next((file for file in folder.glob("*.json") if file.stem == id), None)
    side = _load(file) if file else None
    if side is None or skill and skill not in {one.id for one in side.character.skills}:
        return False
    _write(file, json.loads(file.read_text(encoding="utf-8")) | {"plays": skill})
    return True


_saved_cache: dict[tuple[str, int, int], Side | None] = {}
_follow_cache: dict[tuple[str, int, int], Character] = {}


def _load(file: Path) -> Side | None:
    """None when it can no longer be read: it is easy to load again."""
    try:
        stat = file.stat()
    except OSError:
        return None
    key = (str(file), stat.st_mtime_ns, stat.st_size)
    if key in _saved_cache:
        return _saved_cache[key]
    try:
        kept = json.loads(file.read_text(encoding="utf-8"))
        character = read(kept["code"])
        side = Side(file.stem, kept["name"], character, as_tree(character, kept["name"]), url=kept.get("url", ""), saved_at=kept["saved_at"], added_at=kept["added_at"], plays=kept.get("plays", ""))
    except (CodeRefused, OSError, ValueError, KeyError, TypeError):
        side = None
    _saved_cache[key] = side
    return side


def load_all(folder: Path) -> list[Side]:
    """Every saved character, the first one added first and creators' after your own."""
    return sorted(filter(None, map(_load, folder.glob("*.json"))), key=lambda side: (side.creators, side.added_at, side.name))


def remove(folder: Path, id: str) -> None:
    for file in folder.glob("*.json"):
        if file.stem == id:
            file.unlink()


def stash(folder: Path, id: str) -> bool:
    """Move a saved character to the account's private trash so a quick delete can be undone."""
    for file in folder.glob("*.json"):
        if file.stem == id:
            trash = folder / ".trash"
            trash.mkdir(exist_ok=True)
            file.replace(trash / file.name)
            return True
    return False


def restore(folder: Path, id: str) -> bool:
    """Bring a stashed character back. Never overwrite a character already saved under the same id."""
    trash = folder / ".trash"
    if not trash.is_dir():
        return False
    for file in trash.glob("*.json"):
        if file.stem == id:
            target = folder / file.name
            if target.exists():
                return False
            folder.mkdir(parents=True, exist_ok=True)
            file.replace(target)
            return True
    return False


# --- Who counts ---

NEAR = 15                # levels apart that still compare
SETTLED = 85             # from here on, characters are far enough along to compare with each other
ENOUGH = 3               # fewer others than this show differences, not advice


def league(s: view.Subject, side: Side) -> str:
    """Only a page on poe.ninja, or the list of published builds, says which league a character is in: "current", "other" or "unknown"."""
    if side.creators and (page := PAGE.fullmatch(side.url)):
        return {True: "current", False: "other", None: "unknown"}[published.of_league(s.db, page.group(1), s.league)]
    found = re.search(r"poe\.ninja/poe2/builds/([\w-]+)", side.url)
    if not found:
        return "unknown"
    return "current" if found.group(1).lower().startswith(re.sub(r"\W", "", s.league.lower())) else "other"


def outside(s: view.Subject, side: Side, main: Side) -> str:
    """Why someone who plays the same build still says little about the main character, or nothing when they count."""
    theirs, yours = side.character.level, main.character.level
    if league(s, side) == "other":
        return "is from another league"
    return "" if abs(theirs - yours) <= NEAR or min(theirs, yours) >= SETTLED else f"is level {theirs}, too far from level {yours}"


def sureness(others: int) -> str:
    return "enough" if others >= ENOUGH else "few" if others else "none"


# --- Comparing ---

def as_tree(character: Character, name: str) -> builds.Tree:
    """The character's passives in the shape the passive tree is drawn from."""
    def held(number: int) -> str:
        return view.list_names([item.name for slot, item in character.gear.items() if SET_OF.get(slot) == number] or ["No weapon"])

    return builds.Tree.model_construct(name=name, url="", read="", level=character.level, note="", main=character.main,
                                       sets={number: builds.WeaponSet.model_construct(holds=held(number), nodes=nodes) for number, nodes in character.sets.items()})


def _gem_art(found: art.Picture) -> str:
    """Support gems are known by the gem itself, skills by their icon."""
    return found.gem if found.kind == "support" and found.gem else found.path


def _gem_family(name: str) -> str:
    """Rapid Attacks I and Rapid Attacks II are one gem in two strengths."""
    return re.sub(r" [IVX]+$", "", name)


def _skills(s: view.Subject, people: list[Character]) -> list[dict]:
    """Each skill anyone uses, with its support gems lined up: one row for a gem, however many have it."""
    def picture(id: str) -> str | None:
        found = art.find(s.db, s.version, id)
        return view._url(s, _gem_art(found)) if found else None

    # A skill can be there twice, such as from a gem and from an item. The one with the most supports is the one in use.
    used = [{skill.name: skill for skill in sorted(one.skills, key=lambda skill: len(skill.supports))} for one in people]
    rows = []
    for name in dict.fromkeys(skill.name for one in people for skill in one.skills):
        cells = [own.get(name) for own in used]
        gems = []
        for family in dict.fromkeys(_gem_family(gem.name) for skill in cells if skill for gem in skill.supports):
            linked = [next((gem for gem in skill.supports if _gem_family(gem.name) == family), None) if skill else None for skill in cells]
            gems.append({"cells": [gem and {"name": gem.name, "url": picture(gem.id)} for gem in linked], "count": sum(map(bool, linked)),
                         "exact": len({gem.name for gem in linked if gem}) == 1})
        rows.append({"name": name, "url": picture(next(skill.id for skill in cells if skill)), "count": sum(map(bool, cells)),
                     "cells": [skill and {"level": skill.level, "quality": skill.quality} for skill in cells],
                     "gems": sorted(gems, key=lambda gem: (-gem["count"], not gem["cells"][0]))})
    return sorted(rows, key=lambda row: (-row["count"], not row["cells"][0]))


def _ascendancy(s: view.Subject, one: Character) -> list[dict]:
    """The points of our path for this ascendancy, and whether the character has them."""
    ids = {row["number"]: row["id"] for row in s.db.execute("SELECT number, id FROM ascendancy_nodes WHERE version = ?", (s.version,))}
    taken = {ids[node] for node in one.passives if node in ids}
    path = next((a for a in s.build.ascendancies if a.id == one.ascendancy_id), None)
    return [{"name": point.name, "passive": point.passive, "have": point.passive in taken, "because": point.because}
            for point in path.points if not point.skip] if path else []


def ascendancy_points(s: view.Subject) -> list[sqlite3.Row]:
    """The large points of every ascendancy. The small ones between them and the place each one starts are named as such in their ids."""
    return s.db.execute("""SELECT a.number, a.id, t.name, t.text FROM ascendancy_nodes a JOIN game_texts t ON t.version = a.version AND t.kind = 'passive' AND t.id = a.id
                           WHERE a.version = ? AND t.name != '' AND a.id NOT LIKE '%Small%' AND a.id NOT LIKE '%Start%'""", (s.version,)).fetchall()


def _same_sets(s: view.Subject, you: Character, other: Character) -> dict[int, int]:
    """For each weapon set of the other character, the one of yours that does the same job. Players put the same weapons in
    different sets, so the number alone says nothing. Sets pair up by the uniques in them first, then by the kinds of weapon.
    A set with no weapon in it, or with weapons you have nowhere, is left out."""
    classes = {base.name: base.item_class for base in s.bases}

    def held(one: Character) -> dict[int, tuple[set[str], set[str]]]:
        found: dict[int, tuple[set[str], set[str]]] = {}
        for slot, item in one.gear.items():
            if slot in SET_OF:
                uniques, kinds = found.setdefault(SET_OF[slot], (set(), set()))
                kinds.add(classes.get(item.base, item.base))
                if item.rarity == "UNIQUE":
                    uniques.add(item.name)
        return found

    mine, theirs, same = held(you), held(other), {}
    pairs = [(len(mine[own][0] & theirs[number][0]), len(mine[own][1] & theirs[number][1]), own == number, own, number) for own in mine for number in theirs]
    for uniques, kinds, _, own, number in sorted(pairs, reverse=True):
        if (uniques or kinds) and number not in same and own not in same.values():
            same[number] = own
    return same


def _ways(neighbours: dict[int, set[int]], you: Character, known: set[int]) -> dict[int, dict[int, int]]:
    """For each kind of point (0 is a main point, 1 to 3 a weapon set's), how many of them each passive takes. Such a point can
    only carry on from a main passive or one of its own set, and it cannot pass through what another set took."""
    ways = {}
    for kind in range(4):
        blocked = {node for number, nodes in you.sets.items() if number != kind for node in nodes}
        ways[kind] = view.points_away(neighbours, {*you.main, *you.sets.get(kind, [])} & known, known - blocked)
    return ways


def _take(ways: dict[int, dict[int, int]], number: int, spent: list[int | None]) -> dict | None:
    """Which kind of point to spend on a passive: the one most of those who took it used, in terms of your own weapon sets.
    A main point wins a tie, as it works with every weapon. `cheaper` is another kind someone used that takes you fewer points."""
    counts = Counter(kind for kind in spent if kind is not None)
    order = [kind for kind in sorted({0, *counts}, key=lambda kind: (-counts[kind], kind)) if number in ways[kind]]
    if not order:
        return None
    best = order[0]
    cheaper = min((kind for kind in order[1:] if counts[kind] and ways[kind][number] < ways[best][number]), key=lambda kind: ways[kind][number], default=None)
    return {"set": best, "points": ways[best][number], "cheaper": None if cheaper is None else {"set": cheaper, "points": ways[cheaper][number]}}


def _passives(s: view.Subject, people: list[Character], peers: list[int]) -> list[dict]:
    """Every notable and keystone anyone took, the most taken first, which kind of point each of them spent on it, and what it
    takes the main character. Those who play the same build decide that, when any of them took it. `spent` is the weapon set each one used, 0 for a main point, and `as_yours` the same in the main
    character's sets, or None when that one has no such set."""
    rows, neighbours = view.passive_graph(s)
    known = {row["number"] for row in rows}
    ways = _ways(neighbours, people[0], known)
    same = [{number: number for number in (1, 2, 3)} if index == 0 else _same_sets(s, people[0], one) for index, one in enumerate(people)]
    used = [{node: number for number, nodes in one.sets.items() for node in nodes} for one in people]
    ours = {node.passive: node for node in s.build.passives.nodes} if s.build.passives else {}
    found = []
    for row in rows:
        who = [index for index, one in enumerate(people) if row["number"] in one.passives]
        if who and row["kind"] in ("notable", "keystone"):
            picture, note = art.find(s.db, s.version, row["id"]), ours.get(row["id"])
            spent = [used[index].get(row["number"], 0) for index in who]
            as_yours = [same[index].get(number) if number else 0 for index, number in zip(who, spent)]
            votes = [set for index, set in zip(who, as_yours) if index in peers] or as_yours
            take = None if who[0] == 0 else _take(ways, row["number"], votes)
            found.append({"number": row["number"], "name": row["name"], "kind": row["kind"], "who": who, "spent": spent, "as_yours": as_yours,
                          "take": take, "points": 0 if who[0] == 0 else take["points"] if take else None,
                          "url": view._url(s, picture.path) if picture else None,
                          "gives": note.gives if note else "", "highlights": note.highlights if note else [], "because": note.because if note else ""})
    return sorted(found, key=lambda node: (-len(node["who"]), node["who"][0] != 0, node["name"]))


# --- Where resistance comes from ---

SOURCES = {"Weapon 1": "Weapons", "Weapon 2": "Weapons", "Ring 1": "Rings", "Ring 2": "Rings", "Ring 3": "Rings"}
PASSIVE_RESISTANCES = {"base_resist_all_elements_%": tuple(RESISTANCES.values()),
                       **{f"base_{name.lower()}_damage_resistance_%": (name,) for name in RESISTANCES.values()}}


def _resistances(s: view.Subject, people: list[Character]) -> list[dict[str, dict[str, float]]]:
    """For each character and element, how much every slot and the passives give with the first weapon set in hand."""
    passive_rows = [
        (row["number"], [(stat, float(amount)) for line in row["text"].split("\n") if " " in line for stat, amount in (line.rsplit(" ", 1),)])
        for row in s.db.execute("""SELECT n.number, t.text FROM (SELECT version, number, id FROM passive_nodes UNION ALL SELECT version, number, id FROM ascendancy_nodes) n
                                   JOIN game_texts t ON t.version = n.version AND t.kind = 'passive' AND t.id = n.id
                                   WHERE n.version = ? AND t.text LIKE '%resist%'""", (s.version,))
    ]
    results = []
    for one in people:
        found: dict[str, dict[str, float]] = {name: {} for name in RESISTANCES.values()}

        def add(name: str, source: str, amount: float) -> None:
            found[name][source] = found[name].get(source, 0) + amount

        for slot, item in one.gear.items():
            if SET_OF.get(slot, 1) != 1:
                continue
            for line in item.lines:
                if match := re.fullmatch(r"([+-]\d+(?:\.\d+)?)% to (all Elemental|(?:Fire|Cold|Lightning|Chaos)(?: and (?:Fire|Cold|Lightning|Chaos))*) Resistances?", line):
                    for name in found:
                        if name in match.group(2) or match.group(2) == "all Elemental":
                            add(name, SOURCES.get(slot, slot), float(match.group(1)))
        taken = {*one.main, *one.sets.get(1, [])}
        for number, pairs in passive_rows:
            if number in taken:
                for stat, amount in pairs:
                    for name in PASSIVE_RESISTANCES.get(stat, ()):
                        add(name, "Passives", amount)
        for stat, name in RESISTANCES.items():       # whatever else Path of Building counted, such as a belt that works like a flask
            if stat in one.stats:
                rest = one.stats[stat] + one.stats.get(f"{stat}OverCap", 0) + CAMPAIGN_PENALTY - sum(found[name].values())
                if rest >= 1:
                    add(name, "Other effects", rest)
        results.append(found)
    return results


def _sources(every: list[dict[str, dict[str, float]]]) -> list[dict]:
    """For each element, where the others get it, the place that gives the most first, beside what the main character has there."""
    yours, others = every[0], every[1:]
    rows = []
    for name in RESISTANCES.values():
        places = []
        for source in dict.fromkeys(source for own in others for source in own[name]):
            amounts = [own[name][source] for own in others if own[name].get(source, 0) > 0]
            if amounts:
                places.append({"source": source, "count": len(amounts), "average": round(sum(amounts) / len(amounts)), "yours": round(yours[name].get(source, 0))})
        rows.append({"element": name, "places": sorted(places, key=lambda place: (place["source"] == "Other effects", -place["count"] * place["average"]))})
    return rows


def _resistance(one: Character, stat: str, sources: dict[str, float]) -> float:
    """As Path of Building has it, or else worked out from the gear and passives."""
    return one.stats[stat] if stat in one.stats else min(RESISTANCE_CAP, sum(sources.values()) - CAMPAIGN_PENALTY)


# --- Points: one number to see at a glance who is furthest along ---

POINTS = {"Damage": 35, "Survival": 30, "Resistances": 20, "Level": 15}


def _points(people: list[Character], resistances: list[list[float]]) -> list[dict]:
    """Damage and survival count against the best one here. A code without those numbers gets no total, as a guess would mislead."""
    best = {stat: max((one.stats.get(stat, 0) for one in people), default=0) for stat in (DAMAGE, HEALTH)}
    rows = []
    for one, own in zip(people, resistances):
        shares = {"Damage": one.stats[DAMAGE] / best[DAMAGE] if DAMAGE in one.stats and best[DAMAGE] else None,
                  "Survival": one.stats[HEALTH] / best[HEALTH] if HEALTH in one.stats and best[HEALTH] else None,
                  "Resistances": sum(min(RESISTANCE_CAP, max(0, value)) for value in own) / len(own) / RESISTANCE_CAP, "Level": one.level / 100}
        parts = [{"name": name, "most": most, "points": None if shares[name] is None else round(most * shares[name])} for name, most in POINTS.items()]
        known = all(part["points"] is not None for part in parts)
        rows.append({"total": sum(part["points"] for part in parts) if known else None, "parts": parts})
    return rows


PASSIVES_SUGGESTED = 4


def _next_steps(s: view.Subject, people: list[Side], peers: list[int], passives: list[dict], published: bool, places: list[dict], advise: bool) -> list[dict]:
    """What the main character could change, most important first. Only those who play the same build (`peers`) count. It takes
    more than half of them to suggest something, and each line says how many of them it comes from. Without `advise` there are too few
    of them for that, so each line only says what they have that the main character does not."""
    you, others = people[0].character, [people[index] for index in peers]
    characters, many = [side.character for side in others], len(others)
    steps: list[dict] = []

    def add(kind: str, title: str, why: str, picture: str | None = None, **more) -> None:
        found = art.find(s.db, s.version, picture) if picture else None
        steps.append({"kind": kind, "title": title, "why": why, "url": view._url(s, found.path) if found else None, **more})

    def they(count: int, several: str, one: str) -> str:
        if many == 1:
            return f"{others[0].name} {one}"
        if not advise:
            return f"{view.list_names([other.name for other in others])} {several}"
        return f"{f'{count} of {many}' if count < many else 'Both' if many == 2 else f'All {many}'} {several}"

    def title(does: str, what: str) -> str:
        return f"{does} {what}" if advise else what

    def common(names: list[list[str]]) -> list[tuple[str, int]]:
        """What more than half of them have, the most shared first."""
        counts = Counter(name for own in names for name in dict.fromkeys(own))
        return [(name, count) for name, count in counts.most_common() if count * 2 > many]

    def top(element: str) -> list[str]:
        """The three places where more than half of them have it."""
        row = next(row for row in places if row["element"] == element)
        return [f"{place['source'].lower()} (about {place['average']}%)" for place in row["places"] if place["count"] * 2 > many and place["average"] >= 10 and place["source"] != "Other effects"][:3]

    if published and s.build.ascendancies and you.ascendancy_id not in {a.id for a in s.build.ascendancies if a.builds}:
        best = max(s.build.ascendancies, key=lambda a: a.builds)
        add("Ascendancy", f"This build is played as {best.name}", f"Your character is {you.ascendancy or 'not ascended yet'}. {best.builds} of {s.build.survey.listed} published builds use {best.name}.", best.id)
    for stat, name in RESISTANCES.items():
        if stat in you.stats and you.stats[stat] < RESISTANCE_CAP:
            add("Defence", f"Raise {name} Resistance to {RESISTANCE_CAP}%", f"Yours is {you.stats[stat]:.0f}%, as Path of Building works it out."
                + (f" {'They get' if many > 1 else f'{others[0].name} gets'} it mostly from {view.list_names(popular)}." if (popular := top(name)) else ""), element=name)
    own = {skill.name: skill for skill in sorted(you.skills, key=lambda skill: len(skill.supports))}
    skills = common([[skill.name for skill in one.skills] for one in characters])
    ids = {skill.name: skill.id for one in characters for skill in one.skills}
    for name, count in skills:
        if name not in own:
            picture = art.find(s.db, s.version, ids[name])
            add("Skill", title("Add", name), f"{they(count, 'use', 'uses')} it, and you do not have it.", ids[name],
                trade=view._trade(s, picture.kind, picture.name, picture.gem) if picture else None)
    latest = {row["item_id"]: row for row in prices.find_uniques(s.db, s.league, "")}
    for name, count in common([one.uniques for one in characters]):
        wanted = min(one.uniques.count(name) for one in characters if name in one.uniques)
        if (short := wanted - you.uniques.count(name)) > 0:
            cheapest = view.plain_id(latest, name)
            base = finder.unique_base_name(s.db, name)
            add("Gear", title("Get", name) + (f", {short} of them" if short > 1 else ""),
                f"{they(count, 'wear', 'wears')} {'two' if wanted == 2 else 'one'}. You have {you.uniques.count(name) or 'none'}."
                + (f" It is {'an' if base[0] in 'AEIOU' else 'a'} {base}." if base else ""), name,
                trade=view._trade(s, "unique", name), price=view._price(latest, cheapest) if cheapest else None)
    theirs = common([[point["passive"] for point in _ascendancy(s, one) if point["have"]] for one in characters if one.ascendancy_id == you.ascendancy_id])
    if missing := next((point for point in _ascendancy(s, you) if not point["have"] and (published or point["passive"] in dict(theirs))), None):
        add("Ascendancy", f"Next ascendancy point: {missing['name']}", missing["because"] or "It is the next one on our path.", missing["passive"])
    # What most of them take comes first, with keystones last as they ask the most of your gear, then what is nearest
    taken = {node["number"]: len({*node["who"]} & {*peers}) for node in passives}
    lacking = [node for node in passives if node["who"][0] != 0 and node["points"] is not None and taken[node["number"]] * 2 > many]
    for node in sorted(lacking, key=lambda node: (-taken[node["number"]], node["kind"] == "keystone", node["points"]))[:PASSIVES_SUGGESTED]:
        steps.append({"kind": "Passive", "title": title("Take", node["name"]), "why": f"{they(taken[node['number']], 'take', 'takes')} it. {node['gives']} {node['because']}".strip(),
                      "url": node["url"], "points": node["points"], "number": node["number"]})
    amulet = s.build.passives.amulet if published and s.build.passives else None
    shared = common([[one.instilled] for one in characters if one.instilled])
    if amulet or shared:
        name = amulet.name if amulet else shared[0][0]
        row = s.db.execute("SELECT id FROM passive_nodes WHERE version = ? AND name = ?", (s.version, name)).fetchone()
        if you.instilled != name:
            add("Amulet", title("Instill", name) + " on your amulet" * advise, (f"Yours has {you.instilled}. " if you.instilled else "Your amulet has no free notable yet. ")
                + (amulet.gives if amulet else f"{they(shared[0][1], 'have', 'has')} it."), row["id"] if row else None)
    for name, count in skills:
        linked = common([[support.name for skill in one.skills if skill.name == name for support in skill.supports] for one in characters])
        if name in own and (gone := [support for support, _ in linked if support not in {gem.name for gem in own[name].supports}]):
            add("Support gem", f"Support {name} with {view.list_names(gone)}" if advise else f"{name} with {view.list_names(gone)}", f"{they(dict(linked)[gone[-1]], 'link', 'links')} {'this' if len(gone) == 1 else 'these'}.", ids[name])
    return steps


def _ascendancy_rows(s: view.Subject, characters: list[Character], paths: list[list[dict] | None]) -> list[dict]:
    """The build's path, then every other large ascendancy point a compared character has taken.

    The path in a build file is advice and may skip points real characters use (Infiltrator's stolen
    targets and The Grand Heist, for example). Side by side must still account for those.
    """
    rows = [{"name": point["name"], "have": [path[index]["have"] if path is not None else None for path in paths]}
            for index, point in enumerate(paths[0])]
    shown = {point["passive"] for point in paths[0]} | {point["name"] for point in paths[0]}
    taken = []
    for node in ascendancy_points(s):
        if node["id"] in shown or node["name"] in shown:
            continue
        have = [node["number"] in one.passives if path is not None else None for one, path in zip(characters, paths)]
        if any(have):
            taken.append({"name": node["name"], "have": have})
    taken.sort(key=lambda row: (-sum(1 for value in row["have"] if value is True), row["name"]))
    return rows + taken


def _read_followed(file: Path) -> Character:
    stat = file.stat()
    key = (str(file), stat.st_mtime_ns, stat.st_size)
    if key not in _follow_cache:
        _follow_cache[key] = read(file.read_text(encoding="utf-8"))
    return _follow_cache[key]


def follow(file: Path, build: builds.Build) -> list[Side]:
    """The published characters a build file names, read from their own codes."""
    trees = build.passives.trees if build.passives else []
    return [Side(f"{file.stem}-{number}", tree.name, _read_followed(file.parent / "characters" / tree.character), tree, tree.url, tree.read, build=build)
            for number, tree in enumerate(trees) if tree.character]


def wanted_pictures(s: view.Subject, characters: list[Character]) -> list[str]:
    """Pictures of what these characters wear and use. Some items and skills have none, which is fine."""
    found = [art.find(s.db, s.version, gem.id) for one in characters for skill in one.skills for gem in (skill, *skill.supports)]
    found += [art.find(s.db, s.version, row["id"]) for row in s.db.execute("SELECT number, id FROM passive_nodes WHERE version = ? AND kind IN ('notable', 'keystone')", (s.version,))
              if any(row["number"] in one.passives for one in characters)]
    found += [art.find(s.db, s.version, node["id"]) for node in ascendancy_points(s) if any(node["number"] in one.passives for one in characters)]
    found += [gear.picture(s, item) for one in characters for item in one.gear.values()]
    found += [pic for one in characters for item in one.gear.values() for pic in gear.socket_pictures(s, item)]
    return list(dict.fromkeys(_gem_art(picture) for picture in found if picture and picture.path))


def _about(side: Side) -> dict:
    one = side.character
    return {"id": side.id, "name": side.name, "url": side.url, "read": side.read, "saved_at": side.saved_at, "level": one.level,
            "class": one.ascendancy or one.class_name, "points": len(one.passives), "nodes": sorted(one.passives),
            "sets": [{"number": number, "holds": side.tree.sets[number].holds if number in side.tree.sets else "", "nodes": nodes} for number, nodes in sorted(one.sets.items())]}


def choices(s: view.Subject, sides: list[Side]) -> list[dict]:
    return [{"id": side.id, "name": side.name, "level": side.character.level, "class": side.character.ascendancy or side.character.class_name,
             "saved": bool(side.saved_at), "url": side.url, "build": (plays := side.playing(s)).address, "skill": plays.skill_name} for side in sides]


def compare(s: view.Subject, people: list[Side]) -> dict:
    """The first character, yours, beside any number of others. Every list below is in the order of `people`. Those who play another
    build are shown beside you, but only those who play the same one (`peers`) decide what is suggested. A build without a file has
    nobody but its players to go by, so there they must also be near your level and in this league."""
    characters = [side.character for side in people]
    yours = people[0].playing(s)
    peers = [index for index, side in enumerate(people) if index and ((plays := side.playing(s)).same_as(yours) or side.build and catalog.fits(plays, yours))]
    basic = s.build.key is None
    why = {index: outside(s, people[index], people[0]) for index in peers} if basic else {}
    peers = [index for index in peers if not why.get(index)]
    passives = _passives(s, characters, peers)
    paths = [_ascendancy(s, one) if one.ascendancy_id == characters[0].ascendancy_id else None for one in characters]
    published = any(not people[index].saved_at for index in peers)
    every = _resistances(s, characters)
    places = _sources(every)
    resistances = [[_resistance(one, stat, own[name]) for stat, name in RESISTANCES.items()] for one, own in zip(characters, every)]
    return {
        "people": [_about(side) | {"outside": why.get(index, "")} for index, side in enumerate(people)], "peers": peers,
        "sure": sureness(len(peers)) if basic else "enough" if peers else "none",
        "points": _points(characters, resistances),
        "numbers": [{"name": name, "unit": unit, "values": [round(one.stats[stat]) if stat in one.stats else None for one in characters],
                     "notes": [one.main_skill if stat == DAMAGE and stat in one.stats else "" for one in characters]}
                    for stat, name, unit in NUMBERS if any(stat in one.stats for one in characters)]
        + [{"name": f"{name} Resistance", "unit": "%", "element": name, "wanted": RESISTANCE_CAP, "values": [round(own[index]) for own in resistances],
            "notes": ["" if stat in one.stats else "From its gear and passives" for one in characters]}
           for index, (stat, name) in enumerate(RESISTANCES.items())],
        "resistances": places,
        "next": _next_steps(s, people, peers, passives, published, _sources([every[0], *(every[index] for index in peers)]), not basic or len(peers) >= ENOUGH),
        "ascendancy": _ascendancy_rows(s, characters, paths),
        "passives": passives,
        "skills": _skills(s, characters),
        "gear": gear.compare(s, characters, SLOTS),
    }
