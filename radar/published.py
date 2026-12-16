"""The builds creators publish, as poebuilds.cc lists them. One page is read once a day and kept, so that what is new or
rising can be told from our own record instead of one day's list."""

import gzip
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html import unescape
from pathlib import Path

from .collector import Collector

SOURCE, PAGE = "poebuilds_cc", "poe2/skills"
FEWEST = 50                    # fewer videos than this means the page changed, not that people stopped publishing
UNSORTED = "Uncategorized"     # the section for videos the site could not name a skill for


class ListChanged(Exception):
    """The page no longer looks the way this module reads it. The raw copy is kept, so the day can be read again later."""


@dataclass
class Video:
    id: str                    # YouTube's id
    title: str
    creator: str               # the site's own name for the creator in its addresses, which stays the same
    creator_name: str
    class_name: str
    ascendancy: str | None     # None when the site only knows the class
    league: str
    published: str             # a day, worked out from "5d ago"
    skills: set[str] = field(default_factory=set)      # more than one when the build is about a pair
    code_url: str | None = None      # where its Path of Building code is, when the card links one
    has_page: bool = False           # the site has a page of its own for this video


HOURS = {"min": 1 / 60, "m": 1 / 60, "h": 1, "d": 24, "w": 24 * 7, "mo": 24 * 30, "y": 24 * 365}
AGE = re.compile(r'build-card-tag--date[^>]*>\s*(\d+)\s*(min|mo|[mhdwy])\s+ago')
VIDEO = r'href="https://www\.youtube\.com/watch\?v=([\w-]+)"'
CODE = re.compile(r'href="(https://(?:pobb\.in/|poe\.ninja/poe2/pob/|maxroll\.gg/poe2/pob/|pob\.codes/)[^"]+)"')


def _first(pattern: str, text: str, what: str) -> str:
    found = re.search(pattern, text, re.S)
    if not found:
        raise ListChanged(f"a video on the list has no {what}")
    return unescape(found.group(1)).strip()


def _day(text: str, read_at: datetime) -> str:
    found = AGE.search(text)
    if not found:
        raise ListChanged("a video on the list has no age")
    return (read_at - timedelta(hours=int(found.group(1)) * HOURS[found.group(2)])).date().isoformat()


def parse(html: str, read_at: datetime) -> list[Video]:
    """Every video on the page. A series is one card with more videos by the same creator under it, each with its own date."""
    found: dict[str, Video] = {}
    cards = 0

    def add(video: Video, skills: list[str]) -> None:
        found.setdefault(video.id, video).skills.update(skills)

    for section in html.split('<section class="skill-group"')[1:]:
        skills = [unescape(name).strip() for name in re.findall(r'<h2 class="skill-header-name[^>]*>(.*?)</h2>', section, re.S)]
        if not skills:
            raise ListChanged("a section of the list names no skill")
        skills = [name for name in skills if name != UNSORTED]
        for group in section.split('<div class="build-group-wrap')[1:]:
            card, *rest = group.split('<div class="build-series-episodes"')
            class_name = _first(r'build-card-tag--class"[^>]*>(.*?)<', card, "class")
            portrait = _first(r'build-card-portrait"><img[^>]*?alt="([^"]*)"', card, "ascendancy")
            video = Video(
                id=_first(VIDEO, card, "address"), title=_first(r'class="build-card-title"[^>]*>(.*?)</a>', card, "title"),
                creator=_first(r'href="/poe2/author/([^"]+)"', card, "creator"),
                creator_name=_first(r'build-card-tag--author">(.*?)</a>', card, "creator"),
                class_name=class_name, ascendancy=portrait if portrait != class_name else None,
                league=_first(r'build-card-tag--version[^>]*>(.*?)<', card, "league"), published=_day(card, read_at),
                code_url=unescape(code.group(1)) if (code := CODE.search(card)) else None, has_page='href="/poe2/build/' in card)
            cards += 1
            add(video, skills)
            for episode in "".join(rest).split('<div class="build-series-episode-row"')[1:]:
                code = CODE.search(episode)
                add(Video(id=_first(VIDEO, episode, "address"), title=_first(r'class="build-series-title"[^>]*>(.*?)</a>', episode, "title"),
                          creator=video.creator, creator_name=video.creator_name, class_name=class_name, ascendancy=video.ascendancy,
                          league=video.league, published=_day(episode, read_at),
                          code_url=unescape(code.group(1)) if code else None, has_page='href="/poe2/build/' in episode), skills)
    if cards != html.count('class="build-card-body"') or len(found) < FEWEST:
        raise ListChanged(f"{cards} cards read, {html.count('class=\"build-card-body\"')} on the page")
    return list(found.values())


def record(db: sqlite3.Connection, html: bytes, read_at: datetime, raw_dir: Path) -> int:
    """Keep one day's page and what it says. A day that is already kept is left as it is. Returns how many videos are new to us."""
    day = read_at.date().isoformat()
    if read_on(db, day):
        return 0
    file = _file(raw_dir, day)
    file.parent.mkdir(parents=True, exist_ok=True)
    fresh = file.with_suffix(".part")
    fresh.write_bytes(gzip.compress(html, mtime=0))
    fresh.replace(file)
    videos = parse(html.decode("utf-8"), read_at)
    known = {row["video"] for row in db.execute("SELECT video FROM published_videos WHERE source = ?", (SOURCE,))}
    with db:
        db.execute("INSERT INTO published_days VALUES (?, ?, ?, ?, ?)", (SOURCE, day, read_at.isoformat(timespec="seconds"), file.name, len(videos)))
        # The first date we worked out stays: "2w ago" says less than the "3d ago" it was before
        db.executemany(
            """INSERT INTO published_videos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT (source, video) DO UPDATE SET title = excluded.title, creator = excluded.creator, creator_name = excluded.creator_name,
                   class_name = excluded.class_name, ascendancy = excluded.ascendancy, league = excluded.league,
                   code_url = excluded.code_url, has_page = excluded.has_page, last_seen = excluded.last_seen""",
            [(SOURCE, v.id, v.title, v.creator, v.creator_name, v.class_name, v.ascendancy, v.league, v.published, v.code_url, v.has_page, day, day) for v in videos])
        for video in videos:     # the site corrects itself now and then, so a video's skills are the ones it has today
            db.execute("DELETE FROM published_skills WHERE source = ? AND video = ?", (SOURCE, video.id))
        db.executemany("INSERT INTO published_skills VALUES (?, ?, ?)", [(SOURCE, video.id, skill) for video in videos for skill in sorted(video.skills)])
    return sum(video.id not in known for video in videos)


def _file(raw_dir: Path, day: str) -> Path:
    return raw_dir / SOURCE / f"{day}.html.gz"


def read_on(db: sqlite3.Connection, day: str) -> bool:
    return db.execute("SELECT 1 FROM published_days WHERE source = ? AND day = ?", (SOURCE, day)).fetchone() is not None


def update(collector: Collector, db: sqlite3.Connection, now: datetime) -> str:
    """Read the list, at most once a day however often the schedule runs."""
    day = now.date().isoformat()
    if read_on(db, day):
        return "already read today"
    kept = _file(collector.raw_dir, day)     # a page we could not read earlier today is tried again from our own copy
    page = gzip.decompress(kept.read_bytes()) if kept.exists() else collector.fetch(SOURCE, PAGE, keep=False)
    added = record(db, page, now, collector.raw_dir)
    days = db.execute("SELECT count(*) FROM published_days WHERE source = ?", (SOURCE,)).fetchone()[0]
    return f"{added} new videos, {days} {'day' if days == 1 else 'days'} on record"


def first_seen(db: sqlite3.Connection, ascendancy: str, skill: str) -> str | None:
    """The first day our own record has this build, by the names the list uses."""
    return db.execute(
        """SELECT min(first_seen) FROM published_videos JOIN published_skills USING (source, video)
           WHERE ascendancy = ? AND skill = ?""", (ascendancy, skill)).fetchone()[0]


def build_page(video: str) -> str:
    """The site's own page for a video, for those that have one."""
    return f"https://www.poebuilds.cc/poe2/build/{video}"


def of_league(db: sqlite3.Connection, video: str, league: str) -> bool | None:
    """Whether a video on the list is about this league. None when the list never had it."""
    row = db.execute("SELECT league FROM published_videos WHERE source = ? AND video = ?", (SOURCE, video)).fetchone()
    return _in_league(row["league"], league) if row else None


def days(db: sqlite3.Connection) -> list[str]:
    """The days we hold the list of, the first one first."""
    return [row["day"] for row in db.execute("SELECT day FROM published_days WHERE source = ? ORDER BY day", (SOURCE,))]


def _in_league(label: str, league: str) -> bool:
    """The list says "1.0 Conquerors" for Conquerors of Wraeclast."""
    words = re.findall(r"[^\W\d_]+", label.lower())
    return bool(words) and set(words) <= set(re.findall(r"[^\W\d_]+", league.lower()))


def videos(db: sqlite3.Connection, league: str) -> list[sqlite3.Row]:
    """This league's videos, the newest first, with a row for each skill a video is about."""
    rows = db.execute("""SELECT video, title, creator, creator_name, class_name, ascendancy, league, published, code_url, has_page, skill
                         FROM published_videos JOIN published_skills USING (source, video) ORDER BY published DESC, video""").fetchall()
    return [row for row in rows if _in_league(row["league"], league)]


def unsorted(db: sqlite3.Connection, league: str) -> int:
    """How many of them the site could not name a skill for."""
    return sum(_in_league(row["league"], league) for row in db.execute(
        "SELECT league FROM published_videos v WHERE NOT EXISTS (SELECT 1 FROM published_skills s WHERE s.source = v.source AND s.video = v.video)"))
