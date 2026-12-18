"""Manual snapshots of a poe.ninja builds list, kept on this PC.

The Chrome extension reads the table the person already has open. Nothing here contacts poe.ninja: this
module checks what the browser saw, keeps every displayed cell, and ranks the main-skill icon that sits
beside the displayed DPS. DPS on that page is rounded for display (``107k``, ``1.4M``), so the numbers
kept here are the displayed values, not an exact Path of Building export.
"""

from __future__ import annotations

import json
import math
import re
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

VERSION = 1
ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
DISPLAY_NUMBER = re.compile(r"^([0-9]+(?:\.[0-9]+)?)\s*([kmb])?$", re.IGNORECASE)
MULTIPLIER = {"": 1, "k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


class SnapshotRefused(ValueError):
    """The browser sent a table this app cannot understand; the message is for the person."""


# Limits (17 December 2026): a real poe.ninja table rendered 100 rows of 7 cells, at most 3 pictures and
# 1 link a cell, 23 characters of text and 217-character picture addresses, about 190 KB saved. These caps
# sit well above that and keep one snapshot from a signed-in account to roughly 1-2 MB.


def _trimmed(value, model, info):
    """Cut an over-long text or list down to its limit instead of refusing the whole table over one cell.
    A row, column or table count past its limit is still refused."""
    limit = next((getattr(rule, "max_length", None) for rule in model.model_fields[info.field_name].metadata
                  if getattr(rule, "max_length", None) is not None), None)
    if limit is not None and isinstance(value, (str, list)) and len(value) > limit:
        return value[:limit]
    return value


class CaptureImage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    alt: str = Field("", max_length=160)
    title: str = Field("", max_length=160)
    src: str = Field("", max_length=800)

    _cut = field_validator("alt", "title", "src", mode="before")(lambda value, info: _trimmed(value, CaptureImage, info))


class CaptureLink(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field("", max_length=160)
    href: str = Field("", max_length=800)

    _cut = field_validator("text", "href", mode="before")(lambda value, info: _trimmed(value, CaptureLink, info))


class CaptureCell(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field("", max_length=400)
    images: list[CaptureImage] = Field(default_factory=list, max_length=12)
    links: list[CaptureLink] = Field(default_factory=list, max_length=12)

    _cut = field_validator("text", "images", "links", mode="before")(lambda value, info: _trimmed(value, CaptureCell, info))


class CaptureRow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    cells: list[CaptureCell] = Field(min_length=1, max_length=24)


class Capture(BaseModel):
    """The browser's view of one builds table. Column order is kept exactly as shown."""

    model_config = ConfigDict(extra="ignore")

    url: str = Field(min_length=1, max_length=1500)
    title: str = Field("", max_length=500)
    league: str = Field("", max_length=120)
    time_machine: str = Field("", max_length=80)
    filters: list[str] = Field(default_factory=list, max_length=24)
    declared_total: int | None = Field(None, ge=0, le=10_000_000_000)
    headers: list[str] = Field(min_length=1, max_length=24)
    rows: list[CaptureRow] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def is_a_builds_list(self):
        if not builds_url(self.url):
            raise ValueError("Only poe.ninja's Path of Exile 2 builds list can be snapshotted here")
        if len(self.headers) != len({_key(header) for header in self.headers}):
            raise ValueError("The table has two columns with the same name")
        return self


def builds_url(url: str) -> bool:
    """A list URL such as /poe2/builds/conquerorsofwraeclast?class=Master+at+Arms, not a character page."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    path = [part for part in parts.path.split("/") if part]
    return (parts.scheme == "https" and parts.hostname == "poe.ninja" and parts.port is None
            and not parts.username and not parts.password and len(path) == 3
            and path[:2] == ["poe2", "builds"] and path[2] != "character")


def displayed_number(text: str) -> int | None:
    """The integer a rounded table number denotes: 107k -> 107000, 1.4M -> 1400000.

    These are estimates because the site already rounded its display. An empty, dash or unusual value
    is unknown rather than zero.
    """
    cleaned = re.sub(r"[,\s\u00a0]", "", text or "")
    found = DISPLAY_NUMBER.fullmatch(cleaned)
    if not found:
        return None
    return round(float(found.group(1)) * MULTIPLIER[(found.group(2) or "").lower()])


def _key(header: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", header.lower())).strip()


def _name(image: CaptureImage) -> str:
    return " ".join((image.alt or image.title or "").split())


def _image_names(images: list[CaptureImage]) -> list[str]:
    return list(dict.fromkeys(name for image in images if (name := _name(image))))


def _character_url(page: str, cell: CaptureCell) -> str:
    """The absolute character link without its row anchor, so it opens the character rather than a table jump."""
    link = next((link for link in cell.links if "/character/" in link.href), cell.links[0] if cell.links else None)
    if link is None or not link.href:
        return ""
    try:
        parts = urlsplit(urljoin(page, link.href))
    except ValueError:
        return ""
    if parts.scheme != "https" or parts.hostname not in ("poe.ninja", "www.poe.ninja"):
        return ""
    return parts._replace(fragment="").geturl()


def _text(value: str) -> str:
    return " ".join(value.split())


def normalize(capture: Capture, id: str, captured_at: str) -> dict:
    """Turn the browser's cells into a saved snapshot with named, numeric fields plus every original cell."""
    headers = [_text(header) for header in capture.headers]
    if any(not header for header in headers):
        raise SnapshotRefused("The builds table has a column with no heading. Refresh poe.ninja, wait for the rows, then press the button again.")
    keys = [_key(header) for header in headers]

    def column(*names: str) -> int | None:
        return next((index for index, key in enumerate(keys) if key in names), None)

    named = {"name": column("name"), "level": column("level"), "life": column("life"),
             "es": column("es", "energy shield"), "ehp": column("ehp", "effective hit points", "effective health"),
             "dps": column("dps"), "keystones": column("keystones")}
    if named["name"] is None or named["dps"] is None:
        missing = " and ".join(label for label in ("Name", "DPS") if named[label.lower()] is None)
        raise SnapshotRefused(f"The builds table no longer shows {missing}. poe.ninja may have changed its layout; refresh it or update the extension.")

    rows = []
    for number, row in enumerate(capture.rows, start=1):
        if len(row.cells) != len(headers):
            raise SnapshotRefused(f"Build {number} has {len(row.cells)} cells but the table has {len(headers)} columns. Wait for poe.ninja to finish loading, then press the button again.")
        cells = row.cells

        def cell(label: str) -> CaptureCell | None:
            index = named[label]
            return cells[index] if index is not None else None

        name_cell = cells[named["name"]]
        name = _text(next((link.text for link in name_cell.links if _text(link.text)), "")) or _text(name_cell.text)
        if not name:
            raise SnapshotRefused(f"Build {number} has no name. Wait for the table to finish loading and try again.")

        dps_cell = cells[named["dps"]]
        dps_text = _text(dps_cell.text)
        skills = _image_names(dps_cell.images)
        keystone_cell = cell("keystones")
        keystones = _image_names(keystone_cell.images) if keystone_cell else []

        def value(label: str) -> int | None:
            found = cell(label)
            return displayed_number(found.text) if found else None

        level = value("level")
        rows.append({
            "name": name,
            "url": _character_url(capture.url, name_cell),
            "level": level,
            "life": value("life"),
            "es": value("es"),
            "ehp": value("ehp"),
            "dps": displayed_number(dps_text),
            "dps_text": dps_text,
            "skill": skills[0] if skills else "",
            "skills": skills,
            "keystones": keystones,
            "cells": [found.model_dump() for found in cells],
        })

    return {
        "version": VERSION,
        "id": id,
        "captured_at": captured_at,
        "url": capture.url,
        "title": _text(capture.title),
        "league": _text(capture.league),
        "time_machine": _text(capture.time_machine),
        "filters": [_text(value) for value in capture.filters if _text(value)],
        "declared_total": capture.declared_total,
        "headers": headers,
        "rows": rows,
    }


def _percentile(ordered: list[int], q: float) -> float:
    """Linear percentile on sorted values; with one value it is that value."""
    place = (len(ordered) - 1) * q
    low, high = math.floor(place), math.ceil(place)
    return ordered[low] + (ordered[high] - ordered[low]) * (place - low)


def _describe(values: list[int]) -> dict:
    ordered = sorted(values)
    return {"min": ordered[0], "q1": round(_percentile(ordered, 0.25)), "median": round(statistics.median(ordered)),
            "q3": round(_percentile(ordered, 0.75)), "max": ordered[-1], "mean": round(statistics.mean(ordered))}


def stats(snapshot: dict) -> dict:
    """Skill popularity and displayed-DPS distribution inside one captured table slice."""
    rows = snapshot["rows"]
    total = len(rows)
    grouped: dict[str, list[dict]] = {}
    unnamed = 0
    for row in rows:
        skill = row.get("skill") or ""
        if not skill:
            unnamed += 1
            continue
        grouped.setdefault(skill, []).append(row)

    def values(people: list[dict]) -> list[int]:
        return [row["dps"] for row in people if isinstance(row.get("dps"), (int, float)) and row["dps"] > 0]

    skills = []
    for name, people in grouped.items():
        positive = values(people)
        found = {"name": name, "count": len(people), "share": len(people) / total,
                 "dps_count": len(positive), "min": None, "q1": None, "median": None,
                 "q3": None, "max": None, "mean": None}
        if positive:
            found |= _describe(positive)
        skills.append(found)
    skills.sort(key=lambda found: (-found["count"], -(found["median"] or -1), found["name"].casefold()))

    keystones = Counter(name for row in rows for name in dict.fromkeys(row.get("keystones", [])))
    overall = values(rows)
    return {
        "captured": total,
        "attributed": total - unnamed,
        "unattributed": unnamed,
        "dps": {"samples": len(overall), **(_describe(overall) if overall else {})},
        "skills": skills,
        "keystones": [{"name": name, "count": count, "share": count / total}
                      for name, count in sorted(keystones.items(), key=lambda pair: (-pair[1], pair[0].casefold()))],
    }


def detail(snapshot: dict) -> dict:
    """A snapshot with the rankings the page draws, computed fresh so older files follow newer rules."""
    return snapshot | {"stats": stats(snapshot)}


def _read(file: Path) -> dict:
    kept = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(kept, dict) or kept.get("version") != VERSION or not isinstance(kept.get("rows"), list) or not isinstance(kept.get("id"), str):
        raise ValueError("not a builds snapshot")
    return kept


def save(folder: Path, capture: Capture, now: datetime | None = None) -> dict:
    """Keep one new snapshot. Repeated presses make separate time-stamped records."""
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    folder.mkdir(parents=True, exist_ok=True)
    base = now.strftime("%Y%m%dT%H%M%S")
    id, suffix = base, 2
    while (folder / f"{id}.json").exists():
        id, suffix = f"{base}-{suffix}", suffix + 1
    kept = normalize(capture, id, now.isoformat(timespec="seconds"))
    fresh = folder / f"{id}.new"
    fresh.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
    fresh.replace(folder / f"{id}.json")
    return kept


def load(folder: Path, id: str) -> dict:
    if not ID.fullmatch(id):
        raise KeyError(id)
    try:
        kept = _read(folder / f"{id}.json")
    except (OSError, ValueError, TypeError, KeyError):
        raise KeyError(id) from None
    if kept["id"] != id:
        raise KeyError(id)
    return kept


def listing(folder: Path) -> list[dict]:
    """Metadata for the picker, newest first. A broken file is skipped rather than hiding the others."""
    found = []
    if not folder.exists():
        return found
    for file in folder.glob("*.json"):
        try:
            kept = _read(file)
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if not ID.fullmatch(kept["id"]) or file.stem != kept["id"]:
            continue
        found.append({"id": kept["id"], "captured_at": kept.get("captured_at", ""), "url": kept.get("url", ""),
                      "title": kept.get("title", ""), "league": kept.get("league", ""), "filters": kept.get("filters", []),
                      "time_machine": kept.get("time_machine", ""), "captured": len(kept["rows"]),
                      "declared_total": kept.get("declared_total")})
    return sorted(found, key=lambda one: (one["captured_at"], one["id"]), reverse=True)


def remove(folder: Path, id: str) -> bool:
    if not ID.fullmatch(id):
        return False
    file = folder / f"{id}.json"
    try:
        file.unlink()
    except FileNotFoundError:
        return False
    return True
