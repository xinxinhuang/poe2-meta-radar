"""Consistent copies of the database that holds the price history we cannot fetch again."""

import os
import sqlite3
from datetime import datetime
from pathlib import Path

from .sources import read_setting

SETTING = "POE2_RADAR_BACKUP"
FOLDER = "POE2 Meta Radar Backups"
KEEP = 14


def directory() -> Path:
    """Where backups go: a Windows setting if present, otherwise OneDrive, then Documents."""
    if configured := read_setting(SETTING):
        return Path(configured).expanduser()
    if one_drive := os.environ.get("OneDrive"):
        return Path(one_drive) / FOLDER
    return Path.home() / "Documents" / FOLDER


def _target(folder: Path, now: datetime) -> Path:
    return folder / f"radar-{now:%Y-%m-%d}.db"


def _prune(folder: Path, keep: int) -> None:
    backups = sorted(folder.glob("radar-????-??-??.db"))
    for old in backups[:-keep]:
        old.unlink()


def create(db_path: Path, folder: Path, now: datetime, keep: int = KEEP) -> Path:
    """Make one consistent SQLite copy for today and keep only the newest `keep` copies."""
    if not db_path.exists():
        raise FileNotFoundError(db_path)
    folder.mkdir(parents=True, exist_ok=True)
    target = _target(folder, now)
    temporary = target.with_name(f"{target.name}.{os.getpid()}.part")
    source = sqlite3.connect(db_path)
    destination = sqlite3.connect(temporary)
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    temporary.replace(target)
    _prune(folder, keep)
    return target


def daily(db_path: Path, folder: Path, now: datetime, keep: int = KEEP) -> Path | None:
    """Create today's backup unless it already exists. None means today's copy was already there."""
    target = _target(folder, now)
    if target.exists():
        return None
    return create(db_path, folder, now, keep)
