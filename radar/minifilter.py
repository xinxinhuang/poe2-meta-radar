"""The mini filter: a few rules for one build, placed above a copy of the player's own loot filter.

The game uses the first rule that matches, so these decide for the build's items and the original
decides for everything else. The original file is only read."""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from . import finder, levels, neversink
from .builds import Build, BuildInvalid, LootRule

# Green is hardly used by NeverSink's filter, so these stand out as ours.
LOOKS = {
    "best": ["SetFontSize 45", "SetTextColor 0 0 0 255", "SetBorderColor 255 255 255 255", "SetBackgroundColor 60 255 120 255",
             "PlayAlertSound 6 300", "PlayEffect Green", "MinimapIcon 0 Green Star"],
    "good": ["SetFontSize 42", "SetTextColor 90 255 140 255", "SetBorderColor 90 255 140 255", "SetBackgroundColor 0 50 20 255",
             "PlayAlertSound 2 300", "PlayEffect Green", "MinimapIcon 1 Green Kite"],
    "craft": ["SetFontSize 40", "SetTextColor 200 200 200 255", "SetBorderColor 90 255 140 255", "SetBackgroundColor 0 50 20 255",
              "PlayEffect Green Temp", "MinimapIcon 2 Green Kite"],
}


# 1.0.0c renamed these Reforging currencies on 16 December 2026. NeverSink's 1.0.0b filter still
# lists their old names, and a BaseType the game no longer knows stops the whole filter loading.
# Use the new names until the filter we copy has caught up; rename them there, not in the original.
RENAMED_BASES = {
    "Crimson Copper": "Sanguar Resin",
    "Crimson Leather": "Sanguar Thread",
    "Crimson Silver": "Sanguar Oil",
}


class NotWritten(Exception):
    """The copy could not be made. Nothing was changed."""


@dataclass
class Block:
    rule: LootRule
    bases: list[finder.Base]   # empty when every one needs a higher level, and then the rule is left out

    @property
    def lines(self) -> list[str]:
        names = " ".join(f'"{name}"' for name in dict.fromkeys(base.name for base in self.bases))
        conditions = [f"UnidentifiedItemTier >= {self.rule.tier}"] if self.rule.tier else []
        conditions += [f"ItemLevel >= {self.rule.item_level}"] if self.rule.item_level else []
        conditions += ["Mirrored False", "Corrupted False"] if self.rule.look == "craft" else []
        conditions += [f"Rarity {' '.join(self.rule.rarity)}", f"BaseType == {names}"]
        return [f"# {self.rule.because}", f"Show # {self.rule.name}", *(f"\t{line}" for line in conditions + LOOKS[self.rule.look]), ""]


def _bases_for(rule: LootRule, db: sqlite3.Connection, bases: list[finder.Base], reach: int) -> list[finder.Base]:
    if rule.uniques:   # at any level: one found early is worth keeping
        wanted = {name: finder.unique_base_name(db, name) for name in rule.uniques}
        if unknown := [name for name, base in wanted.items() if not any(b.name == base for b in bases)]:
            raise BuildInvalid(f"filter rule {rule.name}: no known base for {', '.join(unknown)}")
        return [base for base in bases if base.name in wanted.values()]
    if rule.mods:
        found = [base for base in bases if set(rule.mods) & set(base.implicits)]
    else:
        found = [base for base in bases if base.item_class in rule.classes]
    if not found:
        raise BuildInvalid(f"filter rule {rule.name}: nothing in the game data matches it")
    usable = sorted((base for base in found if base.required <= reach), key=lambda base: -levels.power(base))
    if rule.mods:
        return usable
    picked = []
    for item_class in rule.classes:
        by_name = {base.name: base for base in reversed(usable) if base.item_class == item_class}   # a few names are used twice
        picked += sorted(by_name.values(), key=lambda base: -levels.power(base))[:rule.strongest]
    return picked


def blocks(db: sqlite3.Connection, build: Build, bases: list[finder.Base], player: levels.Player | None) -> list[Block]:
    """The build's rules in order, with the bases this character can use."""
    reach = player.reach if player else 100
    chosen = {rule.name: _bases_for(rule, db, bases, reach) for rule in build.filter if not rule.same_bases}
    rares = [base for rule in build.filter if not rule.same_bases and "Rare" in rule.rarity for base in chosen[rule.name]]
    return [Block(rule, rares if rule.same_bases else chosen[rule.name]) for rule in build.filter]


def _renamed(text: str) -> str:
    """Put the names a patch has replaced into filter text, quoted as BaseType values are."""
    for old, new in RENAMED_BASES.items():
        text = text.replace(f'"{old}"', f'"{new}"')
    return text


def compose(made: list[Block], build: Build, player: levels.Player | None, original: neversink.Chosen) -> str:
    level = f"{player.level} {player.ahead}" if player else "any"
    head = [f"{neversink.COPY_OF}{original.name}", f"{neversink.COPY_LEVEL}{level}",
            f"# Rules for {build.name}. Your own filter follows them unchanged.", ""]
    rules = [line for block in made if block.bases for line in block.lines]
    return _renamed("\r\n".join([*head, *rules, neversink.COPY_STARTS, ""]) + original.text)


def file_for(build: Build, folder: Path) -> Path:
    return folder / f"Radar {build.name}.filter"


def saved_player(file: Path) -> levels.Player | None:
    """The level the last copy was made for, so that making it again needs no arguments."""
    if not file.exists():
        return None
    line = next((line for line in neversink.read(file).splitlines()[:5] if line.startswith(neversink.COPY_LEVEL)), "")
    numbers = line.removeprefix(neversink.COPY_LEVEL).split()
    return levels.Player(*map(int, numbers)) if len(numbers) == 2 else None


def write(file: Path, text: str) -> None:
    """Replaces our own earlier copy, and never any other file."""
    if file.exists() and not neversink.read(file).startswith(neversink.COPY_OF):
        raise NotWritten(f"{file} was not made by this app, so it was left alone")
    neversink.parse(text)   # a file we cannot read ourselves must not reach the game
    unfinished = file.with_suffix(".tmp")
    unfinished.write_bytes(text.encode("utf-8"))
    unfinished.replace(file)
