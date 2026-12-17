"""Pictures of bases, uniques, skills, gems and passives. Each one is fetched once and then kept on this PC."""

import base64
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel

from .collector import Collector, FetchFailed
from .facts import ImportRefused, _parse

FILES = ["base_items", "uniques", "skill_gems", "passive_skill_trees/Default"]
BLANK = "BlankGem"  # the game's stand-in for gems without a picture of their own
FALLBACK_IMAGE_SOURCE = "poe2db_images"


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


class RawAscendancyPicture(BaseModel):
    name: str
    passive_tree_image: str | None = None


class RawTree(BaseModel):
    passives: dict[str, RawPassivePicture]


@dataclass
class Picture:
    kind: str           # base | unique | skill | support | passive
    name: str
    path: str | None    # of the icon or item
    gem: str | None = None


def icon_path(url: str | None) -> str | None:
    """The game's art path inside a poe.ninja icon address (an image on GGG's CDN).

    The address carries the path as URL-safe base64 JSON, for example
    [25, 14, {"f": "2DItems/Relics/RelicUnique4x1", ...}]. Only a path inside `Art/` is kept.
    """
    if not url or "/gen/image/" not in url:
        return None
    token = urlsplit(url).path.split("/gen/image/", 1)[1].split("/", 1)[0]
    try:
        payload = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        folder = payload[-1]["f"]
        if not isinstance(folder, str):
            return None
        path = "Art/" + folder.removesuffix(".dds")
        file_of(Path("."), path)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        return None
    return path


def import_paths(db: sqlite3.Connection, version: str, files: dict[str, bytes]) -> None:
    """Store where each thing's picture is. The pictures themselves are fetched later, and only when needed."""
    rows: dict[tuple[str, str], tuple[str, str]] = {}

    def add(kind: str, id: str, name: str, path: str | None) -> None:
        if path and BLANK not in path:
            rows.setdefault((kind, id), (name, path.removesuffix(".dds")))

    bases = _parse(dict[str, RawPictured], "base_items", files["base_items"]) if "base_items" in files else {}
    if "base_items" in files:
        for id, base in bases.items():
            add("base", id, base.name, base.visual_identity and base.visual_identity.dds_file)
    if "uniques" in files:
        uniques = _parse(dict[str, RawPictured], "uniques", files["uniques"])
        for unique in sorted(uniques.values(), key=lambda u: u.is_alternate_art):  # the normal picture wins
            add("unique", unique.name, unique.name, unique.visual_identity and unique.visual_identity.dds_file)
    if "skill_gems" in files:
        gems = _parse(dict[str, RawGemPicture], "skill_gems", files["skill_gems"])
        for gem in gems.values():
            if gem.base_item is None:
                continue
            item = bases.get(gem.base_item.id)
            for skill in gem.grants_skills:
                add("support" if gem.gem_type == "support" else "skill", skill, gem.base_item.display_name, gem.icon_dds_file)
                add("gem", skill, gem.base_item.display_name, item and item.visual_identity and item.visual_identity.dds_file)
    if "passive_skill_trees/Default" in files:
        tree = _parse(RawTree, "passive_skill_trees/Default", files["passive_skill_trees/Default"])
        for passive in tree.passives.values():
            add("passive", passive.id, passive.name, passive.icon)
    if "ascendancies" in files:
        ascendancies = _parse(dict[str, RawAscendancyPicture], "ascendancies", files["ascendancies"])
        for id, ascendancy in ascendancies.items():
            add("ascendancy", id, ascendancy.name, ascendancy.passive_tree_image)
    if not rows:
        raise ImportRefused("RePoE no longer names any pictures")
    with db:
        db.executemany("INSERT OR REPLACE INTO art VALUES (?,?,?,?,?)", [(version, *key, *value) for key, value in rows.items()])
    import_paths_clear_cache()


def update(collector: Collector, db: sqlite3.Connection, version: str) -> None:
    if not db.execute("SELECT 1 FROM art WHERE version = ? LIMIT 1", (version,)).fetchone():
        import_paths(db, version, {name: collector.fetch("repoe", f"{name}.min.json") for name in FILES})
    if not db.execute(
        "SELECT 1 FROM art WHERE version = ? AND kind = 'ascendancy' LIMIT 1", (version,)
    ).fetchone():
        import_paths(db, version, {"ascendancies": collector.fetch("repoe", "ascendancies.min.json")})
    add_unique_icons(db, version)


_art_index: dict[tuple, dict[str, Picture]] = {}
_art_conn: dict[tuple[int, str], dict[str, Picture]] = {}


def _db_tag(db: sqlite3.Connection) -> tuple[str | int, int]:
    row = db.execute("PRAGMA database_list").fetchone()
    if row and row[2]:
        try:
            return row[2], Path(row[2]).stat().st_mtime_ns
        except OSError:
            return row[2], 0
    return id(db), 0


def import_paths_clear_cache() -> None:
    _art_index.clear()
    _art_conn.clear()


def remember_unique_icons(db: sqlite3.Connection, icons: dict[str, str]) -> None:
    """Keep the art paths poe.ninja's icon addresses name, by unique name."""
    if not icons:
        return
    with db:
        db.executemany("INSERT OR REPLACE INTO unique_icons (name, path) VALUES (?, ?)", icons.items())


def add_unique_icons(db: sqlite3.Connection, version: str | None = None) -> int:
    """Give uniques RePoE's list leaves out the picture path poe.ninja names. Returns how many art rows were added."""
    if version is None:
        row = db.execute("SELECT version FROM game_versions ORDER BY imported_at DESC, rowid DESC LIMIT 1").fetchone()
        if row is None:
            return 0
        version = row["version"]
    with db:
        added = db.execute(
            """INSERT OR IGNORE INTO art (version, kind, id, name, path)
               SELECT ?, 'unique', name, name, path FROM unique_icons""", (version,)
        ).rowcount
    if added:
        import_paths_clear_cache()
    return added


def find(db: sqlite3.Connection, version: str, reference: str) -> Picture | None:
    """Look up a skill or passive id, a unique's name, or a base's name."""
    if not reference:
        return None
    fast = _art_conn.get((id(db), version))
    if fast is not None:
        return fast.get(reference)
    path_tag, mtime = _db_tag(db)
    if isinstance(path_tag, str):
        key = (path_tag, mtime, version)
        if key not in _art_index:
            by_id: dict[str, list[sqlite3.Row]] = {}
            by_base: dict[str, sqlite3.Row] = {}
            for row in db.execute("SELECT kind, id, name, path FROM art WHERE version = ?", (version,)):
                if row["kind"] == "base":
                    by_base.setdefault(row["name"], row)
                elif row["kind"] in ("unique", "skill", "support", "passive", "gem", "ascendancy"):
                    by_id.setdefault(row["id"], []).append(row)
            lookup: dict[str, Picture] = {}
            for name, row in by_base.items():
                lookup[name] = Picture("base", row["name"], row["path"], None)
            for ref, rows in by_id.items():
                gem = next((row["path"] for row in rows if row["kind"] == "gem"), None)
                main = next((row for row in rows if row["kind"] != "gem"), None)
                if main:
                    lookup[ref] = Picture(main["kind"], main["name"], main["path"], gem)
            _art_index.clear()
            _art_conn.clear()
            _art_index[key] = lookup
        if len(_art_conn) > 16:
            _art_conn.clear()
        _art_conn[id(db), version] = _art_index[key]
        return _art_index[key].get(reference)

    rows = db.execute(
        """SELECT kind, name, path FROM art
           WHERE version = ? AND kind IN ('unique', 'skill', 'support', 'passive', 'gem', 'ascendancy') AND id = ?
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


_held: set[tuple[str, str]] = set()


def held(folder: Path, path: str) -> bool:
    """Whether we hold a picture. Pictures are never deleted, so a yes is remembered and only a no asks the disk again.
    The price pages ask about some 1,400 pictures each time; one disk check each cost about 0.1 s per page."""
    key = (str(folder), path)
    if key in _held:
        return True
    if file_of(folder, path).exists():
        _held.add(key)
        return True
    return False


def collect(
    collector: Collector, folder: Path, paths: list[str],
    db: sqlite3.Connection | None = None, version: str | None = None, fallback: str | None = None,
) -> tuple[int, list[str]]:
    """Fetch the pictures we do not hold yet. Returns how many were added, and the ones that are not available."""
    added, missing = 0, []
    known_missing: dict[str, str] = {}
    if db is not None and version is not None:
        known_missing = {
            row["path"]: row["reason"] for row in db.execute("SELECT path, reason FROM art_missing WHERE version = ?", (version,))
        }

    def remember(path: str, reason: str) -> None:
        if db is not None and version is not None:
            _remember_missing(db, version, path, reason)

    def forget(path: str) -> None:
        if db is not None and version is not None:
            with db:
                db.execute("DELETE FROM art_missing WHERE version = ? AND path = ?", (version, path))

    for path in dict.fromkeys(paths):
        target = file_of(folder, path)
        if target.exists():
            continue
        # Older rows only name RePoE. With a fallback configured, try the fallback once before trusting them.
        if path in known_missing and (fallback is None or fallback in known_missing[path]):
            missing.append(path)
            continue
        source, primary_error = "repoe", None
        try:
            content = collector.fetch("repoe", f"{path}.webp", keep=False)
        except FetchFailed as error:
            if error.status not in (404, 410) or fallback is None:
                if error.status in (404, 410):
                    remember(path, f"repoe HTTP {error.status}")
                missing.append(path)
                continue
            primary_error = error
        if primary_error is not None:
            source = fallback
            try:
                content = collector.fetch(fallback, f"{path}.webp", keep=False)
            except FetchFailed as error:
                if error.status in (404, 410):
                    remember(path, f"repoe HTTP {primary_error.status}; {fallback} HTTP {error.status}")
                missing.append(path)
                continue
        if content[:4] != b"RIFF" or content[8:12] != b"WEBP":
            remember(path, f"{source} response is not WebP")
            missing.append(path)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".part")
        temporary.write_bytes(content)
        temporary.replace(target)
        forget(path)
        added += 1
    return added, missing


def _remember_missing(db: sqlite3.Connection, version: str, path: str, reason: str) -> None:
    with db:
        db.execute(
            "INSERT OR REPLACE INTO art_missing (version, path, reason, checked_at) VALUES (?,?,?,?)",
            (version, path, reason, datetime.now().astimezone().isoformat(timespec="seconds")),
        )
