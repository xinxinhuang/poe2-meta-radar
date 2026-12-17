"""Saved build profiles: the builds the player actively chose to follow, kept locally in data/profiles.json."""

import hashlib
import json
from datetime import datetime
from pathlib import Path

from . import catalog


def _id(address: str) -> str:
    return hashlib.sha256(address.encode("utf-8")).hexdigest()[:12]


def _write(file: Path, rows: list[dict]) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_suffix(".part")
    part.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    part.replace(file)


def load_all(file: Path) -> list[dict]:
    """Every saved profile in the order the player created them."""
    if not file.is_file():
        return []
    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict) and row.get("id") and row.get("address")]


def save(file: Path, one: catalog.Playing, now: datetime, label: str = "") -> dict:
    """Save a chosen build as a profile. Choosing the same build again updates its label instead of duplicating it."""
    rows = load_all(file)
    pid = _id(one.address)
    clean_label = " ".join(label.split())
    existing = next((row for row in rows if row["id"] == pid or row["address"] == one.address), None)
    if existing:
        if clean_label:
            existing["label"] = clean_label
        existing["skill"] = one.skill_name
        existing["ascendancy"] = one.ascendancy
        existing["ascendancy_name"] = one.ascendancy_name
        existing["class_name"] = one.class_name
        _write(file, rows)
        return existing
    created = {
        "id": pid,
        "address": one.address,
        "skill": one.skill_name,
        "ascendancy": one.ascendancy,
        "ascendancy_name": one.ascendancy_name,
        "class_name": one.class_name,
        "label": clean_label,
        "created_at": now.isoformat(timespec="seconds"),
    }
    rows.append(created)
    _write(file, rows)
    return created


def remove(file: Path, id: str) -> bool:
    """Delete a saved profile by id. Returns True if a profile was removed."""
    rows = load_all(file)
    kept = [row for row in rows if row["id"] != id]
    if len(kept) == len(rows):
        return False
    _write(file, kept)
    return True
