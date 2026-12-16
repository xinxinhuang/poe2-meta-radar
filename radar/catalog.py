"""Which build is which. A build is a main skill on an ascendancy, known by the game's own ids, so two spellings never make two builds."""

import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import builds

# For a build nobody has written a file for yet: the game data without any advice
BLANK = builds.Build.model_construct(name="", character="", reviewed_for="", summary="", key=None, jobs=[])


@dataclass(frozen=True)
class Playing:
    """What a character plays. Either half can be missing: no skill in its code, or not ascended yet."""
    skill: str               # "" when it is not known
    skill_name: str
    ascendancy: str          # "" before the first ascendancy
    ascendancy_name: str
    class_name: str

    @property
    def address(self) -> str:
        """The build's own place on the pages."""
        return f"{self.ascendancy or self.class_name}-{self.skill}"

    @property
    def where(self) -> str:
        return self.ascendancy_name or self.class_name

    def same_as(self, other: "Playing") -> bool:
        return bool(self.skill) and (self.skill, self.ascendancy, self.class_name) == (other.skill, other.ascendancy, other.class_name)


def _skill(db: sqlite3.Connection, version: str, id: str, name: str = "") -> tuple[str, str]:
    """One id for a skill. The gem, what it triggers and its totem each have their own, but share the gem's name."""
    row = db.execute("SELECT name FROM game_texts WHERE version = ? AND kind = 'skill' AND id = ?", (version, id)).fetchone()
    if row is None or not row["name"]:
        return id, name or id
    first = db.execute("SELECT min(id) FROM game_texts WHERE version = ? AND kind = 'skill' AND name = ?", (version, row["name"])).fetchone()[0]
    return first, name or row["name"]


def _ascendancy_name(db: sqlite3.Connection, version: str, id: str) -> str:
    row = db.execute("SELECT name FROM art WHERE version = ? AND kind = 'ascendancy' AND id = ?", (version, id)).fetchone()
    return row["name"] if row else ""


def class_of(ascendancy: str) -> str:
    """Duelist1 and Witch3b are named after their class."""
    return re.sub(r"\d.*$", "", ascendancy)


def playing(db: sqlite3.Connection, version: str, skill: str, skill_name: str, ascendancy: str, ascendancy_name: str, class_name: str) -> Playing:
    id, name = _skill(db, version, skill, skill_name) if skill else ("", "")
    return Playing(id, name, ascendancy, ascendancy_name, class_name)


def of_build(db: sqlite3.Connection, version: str, build: builds.Build) -> Playing:
    key = build.key
    return playing(db, version, key.skill, build.name, key.ascendancy, _ascendancy_name(db, version, key.ascendancy) or key.ascendancy, class_of(key.ascendancy))


@lru_cache(maxsize=32)
def _read(file: Path, changed: int) -> builds.Build:
    return builds.load(file)


def files(folder: Path) -> list[tuple[Path, builds.Build]]:
    """Every build that has a file, with a full page of its own."""
    return [(file, _read(file, file.stat().st_mtime_ns)) for file in sorted(folder.glob("*.yaml"))]


def fits(full: Playing, one: Playing) -> bool:
    """Whether a character plays the build of a file. Before its first ascendancy, the right class and skill are enough."""
    return full.same_as(one) or bool(one.skill) and not one.ascendancy and (full.skill, full.class_name) == (one.skill, one.class_name)


def opens(full: Playing, one: Playing, saved: list[Playing]) -> bool:
    """Whether a build's address leads to the page of a file. A class alone does so only for a character here that has not ascended yet:
    videos that name no ascendancy could be about another one."""
    return full.same_as(one) or fits(full, one) and any(one.same_as(other) for other in saved)
