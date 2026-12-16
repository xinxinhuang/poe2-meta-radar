"""Creators' own versions of a published build. One press reads one creator's page and the code its Copy button gives, and keeps
the character here like any other. Nothing in this file runs on the schedule."""

import re
from datetime import date, datetime
from pathlib import Path

from . import catalog, character, view
from .character import Side
from .collector import Collector, FetchFailed
from .overview import Listed
from .published import SOURCE, build_page

COPY = re.compile(r'data-src="/api/build-pob\?b=(\d{1,12})"')     # the page's "Copy PoB" button; the first is the version it opens on


class NoCode(Exception):
    """The creator's page gives no code we can read."""


def _file(raw_dir: Path, video: str) -> Path:
    """The code once it is read, or an empty file when the page had none, so neither is asked for again."""
    return raw_dir / SOURCE / "builds" / f"{video}.txt"


def _tried(raw_dir: Path, video: str) -> str | None:
    """The day the page turned out to have no code."""
    file = _file(raw_dir, video)
    return date.fromtimestamp(file.stat().st_mtime).isoformat() if file.exists() and not file.stat().st_size else None


def read_code(collector: Collector, video: str, today: date) -> str:
    """The creator's code, from our own copy if we have it. A page without one is tried again on another day, as creators add them later."""
    file = _file(collector.raw_dir, video)
    if file.exists() and file.stat().st_size:
        return file.read_text(encoding="utf-8")
    if _tried(collector.raw_dir, video) == today.isoformat():
        raise NoCode
    code = ""
    try:
        page = collector.fetch(SOURCE, f"poe2/build/{video}", keep=False, pressed=True).decode("utf-8", "replace")
        if found := COPY.search(page):
            code = collector.fetch(SOURCE, "api/build-pob", {"b": found.group(1)}, keep=False, pressed=True).decode("utf-8", "replace").strip()
            character.read(code)
    except FetchFailed as error:
        if error.status not in (404, 410):      # only a page or code that is gone has an answer worth keeping
            raise
        code = ""
    except character.CodeRefused:
        code = ""
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(code, encoding="utf-8")
    if not code:
        raise NoCode
    return code


def creators(s: view.Subject, raw_dir: Path, listed: Listed | None, held: list[Side]) -> list[dict]:
    """Who published the build, with the version of each that can be loaded or already is. Those that are here or link a code come first."""
    by_page, found = {side.url: side for side in held if side.url}, []
    for creator in listed.creators if listed else []:
        # The newest one with a code on its card is the surest; a page without one may still hold a code
        pages = sorted(creator["pages"], key=lambda one: one["published"], reverse=True)
        pages.sort(key=lambda one: (_tried(raw_dir, one["video"]) is not None, not one["code"]))
        here = next((by_page[build_page(one["video"])] for one in pages if build_page(one["video"]) in by_page), None)
        version = None
        if here:
            plays = here.playing(s)
            version = {"character": here.name, "plays": None if plays.same_as(listed.playing) else f"{plays.skill_name} on {plays.where}", "address": plays.address}
        elif pages:
            one = pages[0]
            version = {**one, "character": None, "tried": _tried(raw_dir, one["video"])}
        found.append({**{key: value for key, value in creator.items() if key != "pages"}, "version": version})
    return sorted(found, key=lambda one: 2 if one["version"] is None else 0 if one["version"]["character"] or one["version"]["code"] and not one["version"]["tried"] else 1)


def keep(s: view.Subject, folder: Path, code: str, video: str, creator: str, build: catalog.Playing, now: datetime) -> Side:
    """Save it under the creator's name, without touching another character of that name. The list says which of its skills the video is
    about, which is better than the skill the code was left on."""
    url, packed = build_page(video), "".join(code.split())
    saved = character.load_all(folder)
    if same := next((side for side in saved if side.url == url or side.character == character.read(packed)), None):
        return same
    taken = {side.name.casefold() for side in saved}
    names = (creator, f"{creator}, {build.skill_name}", f"{creator}, {build.skill_name} on {build.where}", f"{creator}, {video}")
    side = character.save(folder, packed, now, next((name for name in names if name.casefold() not in taken), names[-1]), url)
    if not side.playing(s).same_as(build):
        own = next((skill.id for skill in side.character.skills
                    if catalog.playing(s.db, s.version, skill.id, "", side.character.ascendancy_id, "", "").skill == build.skill), None)
        if own and side.character.ascendancy_id == build.ascendancy:
            character.correct(folder, side.id, own)
            return next(one for one in character.load_all(folder) if one.id == side.id)
    return side
