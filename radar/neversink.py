"""Works out what a loot filter would do with an item, by running its rules as the game does.

It prefers the filter selected in the game, and falls back to NeverSink's public one."""

import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx

from .collector import Collector
from .sources import SourceList

SOURCE = "neversink_filter"
STYLES = {"SetFontSize", "SetTextColor", "SetBorderColor", "SetBackgroundColor", "PlayAlertSound",
          "PlayAlertSoundPositional", "CustomAlertSound", "PlayEffect", "MinimapIcon", "DisableDropSound",
          "EnableDropSound"}
LOUD = {"PlayAlertSound", "PlayAlertSoundPositional", "CustomAlertSound", "PlayEffect", "MinimapIcon"}
RARITIES = ["Normal", "Magic", "Rare", "Unique"]
COPY_OF = "# POE2 Meta Radar copy of: "          # the first line of a copy made by minifilter.py
COPY_LEVEL = "# Made for level: "
COPY_STARTS = "# POE2 Meta Radar rules end here. The original filter starts on the next line."
COMPARE = {"": lambda a, b: a == b, "=": lambda a, b: a == b, "==": lambda a, b: a == b, "!": lambda a, b: a != b,
           "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}


class FilterChanged(Exception):
    """The filter uses something we cannot judge, so no verdict would be trustworthy."""


@dataclass
class Rule:
    show: bool
    conditions: list[tuple[str, str, list[str]]] = field(default_factory=list)
    styles: set[str] = field(default_factory=set)
    goes_on: bool = False


@dataclass
class Verdict:
    state: str          # highlighted | shown | hidden
    by_name: bool       # the deciding rule lists this base by name


_parsed_cache: dict[str, list[Rule]] = {}


def parse(text: str) -> list[Rule]:
    if text in _parsed_cache:
        return _parsed_cache[text]
    rules: list[Rule] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = re.sub(r'#(?=(?:[^"]*"[^"]*")*[^"]*$).*', "", raw).strip()
        if not line:
            continue
        word, _, rest = line.partition(" ")
        if word in ("Show", "Hide"):
            rules.append(Rule(show=word == "Show"))
        elif not rules:
            raise FilterChanged(f"line {number}: {word} stands outside any rule")
        elif word == "Continue":
            rules[-1].goes_on = True
        elif word in STYLES:
            rules[-1].styles.add(word)
        else:
            operator, values = re.match(r"\s*([<>=!]*)\s*(.*)", rest).groups()
            rules[-1].conditions.append((word, operator, [a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', values)]))
    if not rules:
        raise FilterChanged("the filter holds no rules")
    if len(_parsed_cache) > 8:
        _parsed_cache.clear()
    _parsed_cache[text] = rules
    return rules


def item(name: str, item_class: str, rarity: str, item_level: int, drop_level: int = 1,
         properties: dict | None = None, width: int = 1, height: int = 1) -> dict:
    """A plain fresh drop: unidentified unless white, no sockets, quality or corruption, lowest modifier tier."""
    properties = properties or {}
    return {
        "BaseType": name, "Class": item_class, "Rarity": rarity, "ItemLevel": item_level, "AreaLevel": item_level,
        "DropLevel": drop_level, "Width": width, "Height": height,
        "BaseArmour": _defence(properties, "armour"), "BaseEvasion": _defence(properties, "evasion"),
        "BaseEnergyShield": _defence(properties, "energy_shield"),
        "Identified": rarity == "Normal", "UnidentifiedItemTier": 1 if rarity != "Normal" else 0,
        "Quality": 0, "Sockets": 0, "StackSize": 1, "GemLevel": 0, "WaystoneTier": 0,
        "Corrupted": False, "TwiceCorrupted": False, "Mirrored": False, "AnyEnchantment": False, "HasExplicitMod": [],
        "AlwaysShow": False, "HasVaalUniqueMod": False, "IsVaalUnique": False,  # special items only
    }


def _defence(properties: dict, name: str) -> int:
    value = properties.get(name, 0)
    return value.get("min", 0) if isinstance(value, dict) else value


def _matches(drop: dict, name: str, operator: str, values: list[str]) -> bool:
    if name not in drop:
        raise FilterChanged(f"the filter now uses {name}, which we cannot judge")
    held = drop[name]
    if name == "HasExplicitMod":
        return False  # nothing is visible on a fresh drop
    if name in ("BaseType", "Class"):
        return held in values if operator == "==" else any(value.lower() in held.lower() for value in values)
    if name == "Rarity":
        if operator in ("", "=", "=="):
            return held in values
        return COMPARE[operator](RARITIES.index(held), RARITIES.index(values[0]))
    if isinstance(held, bool):
        return held == (values[0].lower() == "true")
    return any(COMPARE[operator](held, int(value)) for value in values)


def judge(rules: list[Rule], drop: dict) -> Verdict:
    show, styles, named = True, set(), False
    for rule in rules:
        if all(_matches(drop, *condition) for condition in rule.conditions):
            show, styles = rule.show, styles | rule.styles
            named = any(name == "BaseType" for name, *_ in rule.conditions)
            if not rule.goes_on:
                break
    return Verdict("hidden" if not show else "highlighted" if styles & LOUD else "shown", named)


def describe(rules: list[Rule], bases: list, item_level: int, rarities=("Normal", "Magic", "Rare")) -> str:
    """What the filter does with these bases when they drop, in one line."""
    parts = []
    for rarity in rarities:
        counts: dict[str, int] = {}
        for base in bases:
            verdict = judge(rules, item(base.name, base.filter_class, rarity, item_level, base.drop_level, base.properties))
            words = verdict.state if verdict.state == "hidden" else f"{verdict.state} {'by name' if verdict.by_name else 'by a general rule'}"
            counts[words] = counts.get(words, 0) + 1
        label = {"Normal": "white", "Magic": "magic", "Rare": "rare", "Unique": "unique"}[rarity]
        parts.append(f"{label} " + (next(iter(counts)) if len(counts) == 1 else
                                    ", ".join(f"{n} {words}" for words, n in sorted(counts.items(), key=lambda c: -c[1]))))
    return "; ".join(parts)


def update(collector: Collector, db: sqlite3.Connection, sources: SourceList, now: datetime) -> str:
    """Fetch the filter, at most once a day."""
    file = sources.sources[SOURCE].file
    asked = db.execute("SELECT max(fetched_at) FROM fetch_log WHERE source = ? AND status IN (200, 304)", (SOURCE,)).fetchone()[0]
    if asked and asked[:10] == now.date().isoformat():
        return "already checked today"
    parse(collector.fetch(SOURCE, file).decode("utf-8-sig"))
    return "up to date"


def game_folders() -> list[Path]:
    homes = [Path(os.environ["OneDrive"])] if os.environ.get("OneDrive") else []
    return [home / "Documents" / "My Games" / "Path of Exile 2" for home in [*homes, Path.home()]]


def read(file: Path) -> str:
    """The text with its line endings as they are, so that a copy is exact."""
    return file.read_bytes().decode("utf-8-sig")


@dataclass
class Chosen:
    """The filter the player chose, before any rules of ours."""
    folder: Path
    name: str
    text: str
    outdated: bool = False   # a copy of ours is in use, and the original has changed since


def chosen(folders: list[Path]) -> Chosen | None:
    """The filter selected in the game. Only the item_filter line of the game's settings is used, and nothing is written.
    If that is a copy made by `minifilter`, the answer is the filter it was made from, so we never compare with our own rules."""
    for folder in folders:
        settings = folder / "poe2_production_Config.ini"
        if not settings.exists():
            continue
        line = re.search(r"^item_filter=(.+)$", settings.read_text(encoding="utf-8-sig", errors="replace"), re.MULTILINE)
        file = _filter_file(folder, line.group(1)) if line else None
        if file is None:
            continue
        text = read(file)
        if not text.startswith(COPY_OF):
            return Chosen(folder, file.name, text)
        name = text.splitlines()[0].removeprefix(COPY_OF)
        copied = text.partition(COPY_STARTS)[2].removeprefix("\r\n")
        original = _filter_file(folder, name)
        now = read(original) if original else copied
        return Chosen(folder, name, now, outdated=now != copied)
    return None


def _filter_file(folder: Path, name: str) -> Path | None:
    name = Path(name.strip()).name  # a bare file name, so it cannot point outside the folder
    places = (folder / "OnlineFilters" / name, folder / name, folder / f"{name}.filter")
    return next((file for file in places if file.is_file()), None)


def own_filter(folders: list[Path]) -> tuple[list[Rule], str] | None:
    """The chosen filter's rules, and what to call it."""
    found = chosen(folders)
    if found is None:
        return None
    title = re.search(r"^#name:(.+)$", found.text, re.MULTILINE)
    strictness = re.search(r"^# TYPE:\s*(.+)$", found.text, re.MULTILINE)
    label = f"your filter {title.group(1).strip() if title else Path(found.name).stem}"
    label += f" ({strictness.group(1).strip()})" if strictness else ""
    return parse(found.text), label + ("; it has changed since your Radar copy was made" if found.outdated else "")


def load(db: sqlite3.Connection, sources: SourceList, raw_dir: Path) -> tuple[list[Rule], str] | None:
    """The saved filter's rules and its version, or None before the first download."""
    url = str(httpx.URL(sources.url_for(SOURCE, sources.sources[SOURCE].file)))
    row = db.execute("SELECT file FROM http_cache WHERE url = ?", (url,)).fetchone()
    if row is None or not (raw_dir / row["file"]).exists():
        return None
    text = (raw_dir / row["file"]).read_text(encoding="utf-8-sig")
    version = re.search(r"^# VERSION:\s*(\S+)", text, re.MULTILINE)
    return parse(text), "NeverSink's public filter " + (version.group(1) if version else "(unknown version)")


def current(db: sqlite3.Connection, sources: SourceList, raw_dir: Path) -> tuple[list[Rule], str] | None:
    """The filter to compare with: the player's own, or else the public one."""
    return own_filter(game_folders()) or load(db, sources, raw_dir)
