"""What GGG changed or says it will change. Patch notes come from the wiki's copies of them. Announcements are written by hand in
announced.yaml, because no source we may read automatically carries them."""

import json
import re
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from .collector import Collector

SOURCE, PAGES = "poe2wiki", "Version 1."


class NotesChanged(Exception):
    """The wiki no longer answers the way this module reads it."""


class AnnouncementsInvalid(Exception):
    """announced.yaml has a mistake in it."""


# --- Patch notes ---

def _released(page: str) -> str:
    text = re.search(r"patchdate\s*=\s*([^\n|]+)", page)
    for form in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text.group(1).strip(), form).date().isoformat() if text else ""
        except ValueError:
            continue
    return ""


def _plain(line: str) -> str:
    """A line of the wiki's markup as a person reads it."""
    line = re.sub(r"<ref[^>]*>.*?</ref>|<[^>]+>", "", line)
    line = re.sub(r"\{\{\w+\|(?:[^|{}]*\|)*([^|{}]*)\}\}", lambda m: m.group(1).removeprefix("page="), line)
    line = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", line)
    return re.sub(r"'{2,}|\{\{[^}]*\}\}", "", line).strip("*#: ")


def lines_about(page: str, uniques: list[str]) -> list[tuple[str, str]]:
    """(unique, line) for each line that names one. Skills can share a unique's name, so the line or its heading must speak of uniques."""
    if not uniques:
        return []
    names = re.compile(r"(?<![\w'])(" + "|".join(re.escape(name) for name in sorted(uniques, key=len, reverse=True)) + r")(?![\w])")
    found, heading = {}, ""
    for raw in page.splitlines():
        if raw.startswith("="):
            heading = raw.strip("= ")
        elif raw.lstrip().startswith(("*", "#")):
            line = _plain(raw)
            if ("nique" in line or "nique" in heading) and not re.search(r"\bcrash", line):      # a fixed crash moves no price
                for name in names.findall(line):
                    found[name, line] = None
    return list(found)


def update(collector: Collector, db: sqlite3.Connection) -> str:
    """Read every 1.x patch page in one request. Returns a line for the log."""
    content = collector.fetch(SOURCE, "api.php", {
        "action": "query", "generator": "allpages", "gapprefix": PAGES, "gaplimit": "50",
        "prop": "revisions", "rvprop": "content", "rvslots": "main", "format": "json", "formatversion": "2"})
    try:
        pages = {page["title"].removeprefix("Version "): page["revisions"][0]["slots"]["main"]["content"]
                 for page in json.loads(content)["query"]["pages"] if page.get("revisions")}
    except (KeyError, TypeError, ValueError) as error:
        raise NotesChanged(f"the wiki's answer has changed: {error!r}") from error
    uniques = [row["name"] for row in db.execute("SELECT DISTINCT name FROM unique_prices")]
    with db:
        for version, page in pages.items():
            if released := _released(page):
                db.execute("DELETE FROM patch_lines WHERE version = ?", (version,))
                db.executemany("INSERT INTO patch_lines VALUES (?,?,?,?)",
                               [(version, released, name, line) for name, line in lines_about(page, uniques)])
    newest = max(pages, key=lambda version: (_released(pages[version]), version), default="none")
    return f"{len(pages)} versions, newest {newest}"


# --- Announcements ---

class Expected(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call: Literal["rise", "fall"]
    why: str


class Announcement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    posted: date
    title: str
    url: str
    says: list[str]
    live: bool = False                  # set to true once the change is in the game
    uniques: dict[str, Expected]        # by the unique's name; one without a price yet gets its alert when the first price comes


def announced(file: Path) -> list[Announcement]:
    """Newest first."""
    if not file.exists():
        return []
    try:
        found = [Announcement.model_validate(one) for one in yaml.safe_load(file.read_text(encoding="utf-8")) or []]
    except (yaml.YAMLError, ValidationError) as error:
        raise AnnouncementsInvalid(f"{file.name}: {error}") from error
    return sorted(found, key=lambda one: one.posted, reverse=True)
