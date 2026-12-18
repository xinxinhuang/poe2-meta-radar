"""Amulet anoints: the three Liquid Emotions, in order, and the trade filter for the notable."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .trade import family

RECIPES_FILE = Path(__file__).with_name("anoint_recipes.json")
ALLOCATES = re.compile(r"^Allocates (.+)$")


@dataclass(frozen=True)
class Emotion:
    tier: int
    name: str


@dataclass(frozen=True)
class Recipe:
    node: int
    emotions: tuple[Emotion, ...]

    @property
    def stat(self) -> str:
        return f"enchant.stat_2954116742|{self.node}"


@dataclass(frozen=True)
class Anoint:
    name: str
    recipes: tuple[Recipe, ...]

    @property
    def searchable(self) -> bool:
        # Two pairs of notables share a name. Their two recipes are both shown, but
        # without the tree node the item's line cannot say which trade filter is meant.
        return len(self.recipes) == 1

    def as_dict(self) -> dict:
        return {"name": self.name, "searchable": self.searchable, "recipes": [
            {"node": recipe.node, "stat": recipe.stat,
             "emotions": [{"tier": emotion.tier, "name": emotion.name} for emotion in recipe.emotions]}
            for recipe in self.recipes
        ]}


@lru_cache(maxsize=1)
def catalogue(path: str | Path = RECIPES_FILE) -> dict[str, Anoint]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    emotions = {tier: name for tier, name in raw["emotions"]}
    found: dict[str, list[Recipe]] = defaultdict(list)
    for row in raw["recipes"]:
        steps = tuple(Emotion(tier, emotions[tier]) for tier in row["emotions"])
        if len(steps) != 3:
            raise ValueError(f"Anoint {row['name']!r} has {len(steps)} emotions, expected three")
        found[row["name"]].append(Recipe(row["node"], steps))
    return {name: Anoint(name, tuple(recipes)) for name, recipes in found.items()}


def read(line: str) -> Anoint | None:
    """The anoint a modifier line grants, or None when it is not an Allocates enchantment."""
    if match := ALLOCATES.fullmatch(line.strip()):
        return catalogue().get(match.group(1))
    return None


def details(lines: list[str]) -> dict[str, dict]:
    """Recipe details keyed by the lines that carry them, for a character's added lines."""
    return {line: anoint.as_dict() for line in dict.fromkeys(lines) if (anoint := read(line))}


def searchable(line: str) -> bool:
    anoint = read(line)
    return bool(anoint and anoint.searchable)


def trade_stats(lines: list[str]) -> dict[str, str]:
    """Full trade stat ids for anointed lines, keyed by the trade site's normalized wording."""
    return {family(line): anoint.recipes[0].stat for line in lines
            if (anoint := read(line)) and anoint.searchable}
