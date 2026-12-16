"""Which modifiers an item really has: prefix or suffix, which tier, and how hard each is to get.

An item only shows lines of text. One modifier can write two lines, and two modifiers can add up in one line, so the lines
are matched with what the game says can be on that kind of item. The game's data has no drop chances and no prices."""

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import combinations
from pathlib import Path

from .trade import NUMBER, family

FLAGS = {"Corrupted", "Mirrored", "Sanctified", "Split", "Unidentified"}      # about the item, not modifiers
TOP_TIERS, HIGH_LEVEL = 2, 55          # a good roll: one of the best tiers, and only on items of a high level
ROLL = re.compile(rf"\((-?{NUMBER})-+({NUMBER})\)|({NUMBER})")


@dataclass(frozen=True)
class Kind:
    """One tier of one modifier."""
    generation: str
    family: str
    level: int
    lines: tuple[tuple[str, tuple[tuple[float, float], ...]], ...]      # the wording of each line, and the range of each number
    source: str = ""              # where it comes from when it cannot roll by itself
    tier: int | None = None       # 1 is the best
    tiers: int = 0


@dataclass
class Mod:
    lines: list[str]
    generation: str = ""          # empty when the game's data does not explain the line
    level: int = 0
    source: str = ""
    tier: int | None = None
    tiers: int = 0
    about: bool = False           # its numbers are estimates, as two modifiers were added up in one line

    @property
    def wording(self) -> str:
        return "\n".join(sorted(family(line) for line in self.lines))

    @property
    def hard(self) -> int:
        """0 is ordinary, 1 is a high tier, 2 does not roll by itself at all."""
        if self.source:
            return 2
        return int(self.tier is not None and self.tier <= TOP_TIERS and self.level >= HIGH_LEVEL)


def _ranges(line: str) -> tuple[tuple[float, float], ...]:
    return tuple((float(low or fixed), float(high or fixed)) for low, high, fixed in ROLL.findall(line))


def _fits(line: str, ranges: tuple[tuple[float, float], ...]) -> bool:
    numbers = [low for low, _ in _ranges(line)]
    return len(numbers) == len(ranges) and all(low <= number <= high for number, (low, high) in zip(numbers, ranges))


def _source(mod: sqlite3.Row) -> str:
    return "essence" if mod["id"].startswith("Essence") else "desecrated" if mod["domain"] == "desecrated" else "special"


_special_cache: dict[tuple, list[Kind]] = {}
_pool_cache: dict[tuple, list[Kind]] = {}


def _db_tag(db: sqlite3.Connection) -> tuple[str | int, int]:
    row = db.execute("PRAGMA database_list").fetchone()
    if row and row[2]:
        try:
            return row[2], Path(row[2]).stat().st_mtime_ns
        except OSError:
            return row[2], 0
    return id(db), db.total_changes


def kinds(db: sqlite3.Connection, version: str, pool: str | None) -> list[Kind]:
    """What can be on an item: what it can roll first, then what needs something special."""
    tag, stamp = _db_tag(db)
    pool_key = (tag, stamp, version, pool)
    if pool_key in _pool_cache:
        return _pool_cache[pool_key]

    spec_key = (tag, stamp, version)
    if spec_key not in _special_cache:
        special = db.execute("""SELECT id, text, generation, family, required_level, domain FROM mods WHERE version = ? AND text IS NOT NULL
                                AND generation IN ('prefix', 'suffix') AND (domain IN ('desecrated', 'conquerors') OR id LIKE 'Essence%')""", (version,))
        _special_cache[spec_key] = [
            Kind(mod["generation"], mod["family"], mod["required_level"], tuple((family(line), _ranges(line)) for line in mod["text"].split("\n")), _source(mod))
            for mod in special
        ]

    rolls = db.execute("""SELECT m.text, p.generation, p.family, p.item_level FROM pool_mods p JOIN mods m ON m.version = p.version AND m.id = p.mod_id
                          WHERE p.version = ? AND p.pool = ? AND p.generation IN ('prefix', 'suffix') AND m.text IS NOT NULL""", (version, pool)).fetchall()
    found, levels = [], defaultdict(set)
    for mod in rolls:
        lines = tuple((family(line), _ranges(line)) for line in mod["text"].split("\n"))
        levels[mod["family"], tuple(wording for wording, _ in lines)].add(mod["item_level"])
        found.append(Kind(mod["generation"], mod["family"], mod["item_level"], lines))
    ranked = []
    for kind in found:
        tiers = sorted(levels[kind.family, tuple(wording for wording, _ in kind.lines)], reverse=True)
        ranked.append(replace(kind, tier=tiers.index(kind.level) + 1, tiers=len(tiers)))
    result = sorted(ranked, key=lambda kind: kind.level) + _special_cache[spec_key]
    if isinstance(tag, str):
        _pool_cache[pool_key] = result
    return result


def _mod(kind: Kind, lines: list[str], about: bool = False) -> Mod:
    order = [wording for wording, _ in kind.lines]
    return Mod(sorted(lines, key=lambda line: order.index(family(line))), kind.generation, kind.level, kind.source, kind.tier, kind.tiers, about)


def _share(line: str, whole: float, first: tuple[float, float], second: tuple[float, float]) -> tuple[str, str] | None:
    """Split one number between two modifiers that were added up, near the middle of what both allow."""
    low, high = max(first[0], whole - second[1]), min(first[1], whole - second[0])
    if low > high:
        return None
    part = round((low + high) / 2)
    part = part if low <= part <= high else low
    return tuple(re.sub(NUMBER, f"{amount:g}", line, count=1) for amount in (part, whole - part))


def read(lines: list[tuple[str, str]], known: list[Kind]) -> list[Mod]:
    """The modifiers behind these lines, given as (text, mark). Path of Building marks how a line was made, and lines of one modifier share that."""
    lines = [(text, mark) for text, mark in lines if text not in FLAGS]
    single, double = defaultdict(list), defaultdict(list)
    for kind in known:
        if len(kind.lines) == 1:
            single[kind.lines[0][0]].append(kind)
        elif len(kind.lines) == 2:
            double[frozenset(wording for wording, _ in kind.lines)].append(kind)
    wordings = [family(text) for text, _ in lines]
    found: dict[int, Mod | None] = {}

    def pairs():
        """Two lines that could be one modifier, with the range each needs."""
        for one, other in combinations(range(len(lines)), 2):
            if lines[one][1] == lines[other][1]:
                for kind in double.get(frozenset((wordings[one], wordings[other])), []):
                    yield one, other, kind, dict(kind.lines)

    for one, other, kind, needs in pairs():
        if one not in found and other not in found and all(_fits(lines[at][0], needs[wordings[at]]) for at in (one, other)):
            found[one], found[other] = _mod(kind, [lines[one][0], lines[other][0]]), None

    unsure = []
    for at, (text, _) in enumerate(lines):
        fitting = [kind for kind in single[wordings[at]] if _fits(text, kind.lines[0][1])] if at not in found else []
        if len({kind.generation for kind in fitting}) > 1:
            unsure.append((at, text, fitting))
        elif fitting:
            found[at] = _mod(fitting[0], [text])
    for at, text, fitting in unsure:       # a few can be either; an item never has more than three of one
        full = sum(mod is not None and mod.generation == fitting[0].generation for mod in found.values()) >= 3
        found[at] = _mod(next((kind for kind in fitting if kind.generation != fitting[0].generation), fitting[0]) if full else fitting[0], [text])

    # What is left may be half of a modifier whose other half was added to another line: 10% Light Radius beside +377 to Accuracy
    extra = []
    for one, other, kind, needs in pairs():
        if one in found and other in found:
            continue
        for half, whole in ((one, other), (other, one)):
            amounts = _ranges(lines[whole][0])
            taken = [at for at in (half, whole) if at in found and (found[at] is None or len(found[at].lines) > 1)]
            if taken or len(amounts) != 1 or not _fits(lines[half][0], needs[wordings[half]]):
                continue
            split = next(((rest, parts) for rest in reversed(single[wordings[whole]]) if not rest.source
                          and (parts := _share(lines[whole][0], amounts[0][0], needs[wordings[whole]][0], rest.lines[0][1][0]))), None)
            if split:
                rest, (joined, alone) = split
                found[half], found[whole] = _mod(kind, [lines[half][0], joined], True), None
                extra.append(_mod(rest, [alone], True))
                break

    for at, (text, _) in enumerate(lines):
        if at in found:
            continue
        # Stronger than any roll, such as after corrupting: the best tier below it
        below = [kind for kind in single[wordings[at]] if not kind.source and len(kind.lines[0][1]) == len(_ranges(text))
                 and all(number >= low for (number, _), (low, _) in zip(_ranges(text), kind.lines[0][1]))]
        found[at] = _mod(below[-1], [text]) if below else Mod([text])
    return [mod for _, mod in sorted(found.items()) if mod] + extra
