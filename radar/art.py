"""Pictures of bases, uniques, skills, gems and passives. Each one is fetched once and then kept on this PC."""

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from .collector import Collector, FetchFailed
from .facts import ImportRefused, _parse

FILES = ["base_items", "uniques", "skill_gems", "passive_skill_trees/Default"]
BLANK = "BlankGem"  # the game's stand-in for gems without a picture of their own


class RawVisual(BaseModel):
    dds_file: str | None = None


class RawPictured(BaseModel):
    name: str
    visual_identity: RawVisual | None = None
    is_alternate_art: bool = False


class RawGemItem(BaseModel):
    id: str
    display_name: str


class RawGemPicture(BaseModel):
    base_item: RawGemItem | None = None
    gem_type: str
    grants_skills: list[str] = []
    icon_dds_file: str | None = None


class RawPassivePicture(BaseModel):
    id: str
    name: str
    icon: str | None = None


class RawTree(BaseModel):
    passives: dict[str, RawPassivePicture]


@dataclass
class Picture:
    kind: str           # base | unique | skill | support | passive
    name: str
    path: str | None    # of the icon or item
    gem: str | None = None


def import_paths(db: sqlite3.Connection, version: str, files: dict[str, bytes]) -> None:
    """Store where each thing's picture is. The pictures themselves are fetched later, and only when needed."""
    bases = _parse(dict[str, RawPictured], "base_items", files["base_items"])
    uniques = _parse(dict[str, RawPictured], "uniques", files["uniques"])
    gems = _parse(dict[str, RawGemPicture], "skill_gems", files["skill_gems"])
    tree = _parse(RawTree, "passive_skill_trees/Default", files["passive_skill_trees/Default"])
    rows: dict[tuple[str, str], tuple[str, str]] = {}

    def add(kind: str, id: str, name: str, path: str | None) -> None:
        if path and BLANK not in path:
            rows.setdefault((kind, id), (name, path.removesuffix(".dds")))

    for id, base in bases.items():
        add("base", id, base.name, base.visual_identity and base.visual_identity.dds_file)
    for unique in sorted(uniques.values(), key=lambda u: u.is_alternate_art):  # the normal picture wins
        add("unique", unique.name, unique.name, unique.visual_identity and unique.visual_identity.dds_file)
    for gem in gems.values():
        if gem.base_item is None:
            continue
        item = bases.get(gem.base_item.id)
        for skill in gem.grants_skills:
            add("support" if gem.gem_type == "support" else "skill", skill, gem.base_item.display_name, gem.icon_dds_file)
            add("gem", skill, gem.base_item.display_name, item and item.visual_identity and item.visual_identity.dds_file)
    for passive in tree.passives.values():
        add("passive", passive.id, passive.name, passive.icon)
    if not rows:
        raise ImportRefused("RePoE no longer names any pictures")
    with db:
        db.executemany("INSERT OR REPLACE INTO art VALUES (?,?,?,?,?)", [(version, *key, *value) for key, value in rows.items()])


def update(collector: Collector, db: sqlite3.Connection, version: str) -> None:
    if not db.execute("SELECT 1 FROM art WHERE version = ? LIMIT 1", (version,)).fetchone():
        import_paths(db, version, {name: collector.fetch("repoe", f"{name}.min.json") for name in FILES})


def find(db: sqlite3.Connection, version: str, reference: str) -> Picture | None:
    """Look up a skill or passive id, a unique's name, or a base's name."""
    rows = db.execute(
        """SELECT kind, name, path FROM art
           WHERE version = ? AND kind IN ('unique', 'skill', 'support', 'passive', 'gem') AND id = ?
           UNION ALL SELECT kind, name, path FROM art WHERE version = ? AND kind = 'base' AND name = ?""",
        (version, reference, version, reference),
    ).fetchall()
    gem = next((row["path"] for row in rows if row["kind"] == "gem"), None)
    main = next((row for row in rows if row["kind"] != "gem"), None)
    return Picture(main["kind"], main["name"], main["path"], gem) if main else None


def file_of(folder: Path, path: str) -> Path:
    """Where a picture is kept. Refuses anything that is not a plain path to game art."""
    if not re.fullmatch(r"Art/[\w /'&.,()-]+", path) or ".." in path:
        raise ValueError(f"{path!r} is not a picture path")
    return folder / f"{path}.webp"


def collect(
    collector: Collector, folder: Path, paths: list[str],
    db: sqlite3.Connection | None = None, version: str | None = None,
) -> tuple[int, list[str]]:
    """Fetch the pictures we do not hold yet. Returns how many were added, and the ones that are not available."""
    added, missing = 0, []
    known_missing: set[str] = set()
    if db is not None and version is not None:
        known_missing = {
            row["path"] for row in db.execute("SELECT path FROM art_missing WHERE version = ?", (version,))
        }
    for path in dict.fromkeys(paths):
        target = file_of(folder, path)
        if target.exists():
            continue
        if path in known_missing:
            missing.append(path)
            continue
        try:
            content = collector.fetch("repoe", f"{path}.webp", keep=False)
        except FetchFailed as error:
            if db is not None and version is not None and error.status in (404, 410):
                _remember_missing(db, version, path, f"HTTP {error.status}")
            missing.append(path)
            continue
        if content[:4] != b"RIFF" or content[8:12] != b"WEBP":
            if db is not None and version is not None:
                _remember_missing(db, version, path, "response is not WebP")
            missing.append(path)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".part")
        temporary.write_bytes(content)
        temporary.replace(target)
        added += 1
    return added, missing


def _remember_missing(db: sqlite3.Connection, version: str, path: str, reason: str) -> None:
    with db:
        db.execute(
            "INSERT OR REPLACE INTO art_missing (version, path, reason, checked_at) VALUES (?,?,?,?)",
            (version, path, reason, datetime.now().astimezone().isoformat(timespec="seconds")),
        )
