"""The local web pages. They are only reachable from this PC, and the only thing they can save is characters you load."""

import threading
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi import Path as PathParameter
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import art, basic, builds, catalog, character, drafts, gear, levels, neversink, overview, prices, versions, view
from . import db as database
from .collector import Collector, FetchFailed, SourceStopped
from .paths import ART_DIR, BUILDS_DIR, CHARACTERS_DIR, DATA_DIR, DB_FILE, DRAFTS_DIR, SOURCES_FILE
from .sources import SourceRefused, load_sources

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)
_kept: dict[tuple, view.Subject] = {}     # one for each build file that was opened, and one for builds without a file


def league_name() -> str:
    return load_sources(SOURCES_FILE).league.name


def loot_filter(db) -> view.Filter | None:
    return neversink.current(db, load_sources(SOURCES_FILE), DATA_DIR / "raw")


def subject(db, full: tuple[Path, builds.Build] | None = None, *, with_filter: bool = True) -> view.Subject:
    """The game data with one build's file, or with no build. Searching takes most of a second, so the result is kept until the
    build, game or price lists change."""
    version = database.current_version(db)
    if version is None:
        raise HTTPException(503, "No game data yet. Run: python -m radar update-facts")
    data = (str(DB_FILE), version, db.execute("SELECT max(id) FROM unique_snapshots").fetchone()[0])
    key = (data, full and full[0].stem, full and full[0].stat().st_mtime_ns)
    try:
        if key not in _kept:
            for old in list(_kept):      # what this one replaces
                if old[0] != data or old[1] == key[1]:
                    _kept.pop(old, None)
            _kept[key] = view.prepare(db, version, league_name(), full[1] if full else catalog.BLANK, None)
        return replace(_kept[key], db=db, filter=loot_filter(db) if with_filter else None, art_folder=ART_DIR)
    except neversink.FilterChanged as error:
        raise HTTPException(503, str(error)) from error


@dataclass
class Builds:
    """Every build we know of here: those with a file, and those your characters play."""
    nothing: view.Subject                                    # the game data alone
    full: list[tuple[Path, builds.Build, catalog.Playing]]
    saved: list[character.Side]

    def file_for(self, one: catalog.Playing) -> tuple[Path, builds.Build] | None:
        saved = [side.playing(self.nothing) for side in self.saved]
        return next(((file, build) for file, build, plays in self.full if catalog.opens(plays, one, saved)), None)

    def followed(self) -> list[character.Side]:
        return [side for file, build, _ in self.full for side in character.follow(file, build)]

    def main(self, you: str) -> character.Side | None:
        return next((side for side in self.saved if side.id == you), self.saved[0] if self.saved else None)

    def asked(self, address: str, you: str) -> catalog.Playing | None:
        """The build with this address, here or on the published list, or else the one your main character plays, or else the first with a full page."""
        played = [side.playing(self.nothing) for side in self.saved]
        if address:
            found = next((plays for plays in [*(plays for *_, plays in self.full), *played] if plays.address == address), None)
            found = found or (listed := overview.listed(self.nothing).get(address)) and listed.playing
            if found is None:
                raise HTTPException(404, "No build here has that address")
            return found
        main = self.main(you)
        return main.playing(self.nothing) if main else self.full[0][2] if self.full else None

    def facts(self, one: catalog.Playing | None) -> dict:
        """What the pages need to name a build, and which others can be opened."""
        return {"build": one and {"address": one.address, "skill": one.skill_name, "where": one.where, "ascended": bool(one.ascendancy), "full": self.file_for(one) is not None},
                "full_builds": [{"address": plays.address, "skill": plays.skill_name, "where": plays.where} for *_, plays in self.full]}


def known_builds(db) -> Builds:
    nothing = subject(db, with_filter=False)
    try:
        files = catalog.files(BUILDS_DIR)
    except builds.BuildInvalid as error:
        raise HTTPException(503, str(error)) from error
    return Builds(nothing, [(file, build, catalog.of_build(db, nothing.version, build)) for file, build in files], character.load_all(CHARACTERS_DIR))


Mine = Annotated[int | None, Query(ge=1, le=100)]   # the player's own level; without it nothing is held back
Ahead = Annotated[int, Query(ge=0, le=20)]


def for_player(asked: view.Subject, mine: int | None, ahead: int) -> view.Subject:
    """From the level where every base can be used, there is nothing left to hold back."""
    top = max((base.required for base in asked.bases), default=0)
    return replace(asked, player=levels.Player(mine, ahead) if mine is not None and mine < top else None)


def send_page(name: str) -> FileResponse:
    return FileResponse(Path(__file__).with_name(name), headers={"Cache-Control": "no-cache"})


@app.get("/")
def builds_page(address: Annotated[str, Query(alias="build")] = "") -> FileResponse:
    """All builds, or the page of one."""
    return send_page("map.html" if address else "builds.html")


@app.get("/items")
def items_page() -> FileResponse:
    return send_page("items.html")


@app.get("/prices")
def prices_page() -> FileResponse:
    return send_page("trends.html")


@app.get("/me")
def my_page() -> FileResponse:
    return send_page("me.html")


@app.get("/{name}")
def shared_file(name: Literal["style.css", "app.js", "tree.js"]) -> FileResponse:
    return send_page(name)


@app.get("/art/{path:path}")
def picture(path: str) -> FileResponse:
    try:
        file = art.file_of(ART_DIR, path)
    except ValueError:
        raise HTTPException(404) from None
    if not file.is_file():
        raise HTTPException(404)
    return FileResponse(file, media_type="image/webp", headers={"Cache-Control": "max-age=86400"})


Address = Annotated[str, Query(alias="build", max_length=200)]     # see catalog.Playing.address


@app.get("/api/build")
def build(tasks: BackgroundTasks, address: Address = "", you: str = "", mine: Mine = None, ahead: Ahead = 2) -> dict:
    """A build's page. One without a file gets a basic page, from the characters here that play it, and who has published it."""
    with closing(database.connect(DB_FILE)) as db:
        known = known_builds(db)
        one = known.asked(address, you)
        full = known.file_for(one) if one else None
        asked = subject(db, full)
        home = catalog.of_build(db, asked.version, full[1]) if full else one
        alike = [side.tree for side in known.saved if home and catalog.fits(home, side.playing(asked))]
        alone = [side for side in known.saved if one and side.playing(asked).same_as(one)] if not full else []
        draft = drafts.load(DRAFTS_DIR, one.address) if alone else None
        laid = drafts.lay(asked, one, draft, alone) if draft and {person["id"] for person in draft.people} & {side.id for side in alone} else None
        found = view.overview(replace(asked, build=laid.build, report=laid.report) if laid else for_player(asked, mine, ahead), asked=levels.Player(mine, ahead) if mine else None, saved=alike)
        listed = overview.listed(asked).get(home.address) if home else None
        found |= {"published": versions.creators(asked, DATA_DIR / "raw", listed, [*known.saved, *known.followed()]), "known": listed is None or listed.known}
        if one and not full:
            main = known.main(you)
            found |= basic.page(asked, one, known.saved, main.id if main else "")
            fetch_missing(tasks, asked, character.wanted_pictures(asked, [side.character for side in alone]))
        if laid:
            drafts.dress(found, laid, DRAFTS_DIR)
        return {**found, **known.facts(one)}


@app.get("/api/builds")
def all_builds(tasks: BackgroundTasks, scope: Annotated[str, Query(alias="in", max_length=60)] = "", you: str = "") -> dict:
    """The front page. It reads the list and the characters here, and prepares none of the builds."""
    with closing(database.connect(DB_FILE)) as db:
        known = known_builds(db)
        asked, main = replace(known.nothing, art_folder=ART_DIR), known.main(you)
        try:
            own, others = [side for side in known.saved if not side.creators], [side for side in known.saved if side.creators]
            others += [side for side in known.followed() if side.character not in [one.character for one in known.saved]]
            found = overview.page(asked, scope, [plays for *_, plays in known.full], [side.playing(asked) for side in own], [side.playing(asked) for side in others],
                                  main and main.playing(asked), drafts.addresses(DRAFTS_DIR))
        except KeyError:
            raise HTTPException(404, "No class or ascendancy has that name") from None
        return {**found, "fetching": fetch_missing(tasks, asked, overview.wanted_pictures(asked))}


class Marked(BaseModel):
    claim: str = Field(max_length=40)
    mark: drafts.Mark | None = None      # nothing takes the mark away


DraftAddress = Annotated[str, PathParameter(pattern=r"^[\w-]{1,120}$")]


# This takes JSON only, so a page on another site cannot send it.
@app.post("/api/drafts/{address}/marks")
def mark_claim(address: DraftAddress, marked: Marked) -> dict:
    """What a person says of one claim. The answer is how all drafts stand."""
    if not drafts.mark(DRAFTS_DIR, address, marked.claim, marked.mark):
        raise HTTPException(404, "No draft here asks about that claim")
    return drafts.score(DRAFTS_DIR)


@app.delete("/api/drafts/{address}")
def remove_draft(address: DraftAddress) -> dict:
    drafts.remove(DRAFTS_DIR, address)
    return {}


class Wanted(BaseModel):
    build: str = Field(max_length=200)      # the address of the build the press was on


_pressing = threading.Lock()      # one creator at a time, and a double press finds the first one's answer


# This takes JSON only, so a page on another site cannot press it.
@app.post("/api/versions/{video}")
def load_version(video: Annotated[str, PathParameter(pattern=r"^[\w-]{1,20}$")], wanted: Wanted) -> dict:
    """Read one creator's version of a build and keep it here. At most two requests, and none when we have read it before."""
    with _pressing, closing(database.connect(DB_FILE)) as db:
        nothing = subject(db, with_filter=False)
        listed = overview.listed(nothing).get(wanted.build)
        creator = next((one for one in listed.creators if any(page["video"] == video for page in one["pages"])), None) if listed else None
        if creator is None:
            raise HTTPException(404, "The published list has no such version of this build")
        now = datetime.now().astimezone()
        try:
            with Collector(load_sources(SOURCES_FILE), db, DATA_DIR / "raw") as collector:
                code = versions.read_code(collector, video, now.date())
        except versions.NoCode:
            raise HTTPException(422, f"{creator['name']}’s page has no character code we can read.") from None
        except (SourceStopped, SourceRefused) as error:
            raise HTTPException(503, "poebuilds.cc turned us away, so the app leaves it alone until tomorrow.") from error
        except FetchFailed as error:
            raise HTTPException(502, "poebuilds.cc did not answer as expected. Try again later.") from error
        side = versions.keep(nothing, CHARACTERS_DIR, code, video, creator["name"], listed.playing, now)
        plays = side.playing(nothing)
        return {"id": side.id, "name": side.name, "level": side.character.level, "same": plays.same_as(listed.playing),
                "plays": f"{plays.skill_name or 'No skill'} on {plays.where}", "address": plays.address}


class Pasted(BaseModel):
    code: str
    name: str = Field("", max_length=60)
    url: str = Field("", max_length=400)      # its page on poe.ninja, to open it again later


# This takes JSON only, so a page on another site cannot send it without the browser asking first.
@app.post("/api/characters")
def keep_character(pasted: Pasted) -> dict:
    try:
        kept = character.save(CHARACTERS_DIR, pasted.code, datetime.now().astimezone(), pasted.name, pasted.url)
    except character.CodeRefused as error:
        raise HTTPException(422, str(error)) from error
    return {"id": kept.id, "name": kept.name, "level": kept.character.level}


class Skill(BaseModel):
    skill: str = Field(max_length=200)      # one of the character's own skills, or nothing to go by its code again


@app.put("/api/characters/{id}/skill")
def correct_skill(id: str, chosen: Skill) -> dict:
    if not character.correct(CHARACTERS_DIR, id, chosen.skill):
        raise HTTPException(404, "That character is not saved here, or does not have that skill")
    return {}


@app.delete("/api/characters/{id}")
def forget_character(id: str) -> dict:
    character.remove(CHARACTERS_DIR, id)
    return {}


_fetching = threading.Lock()
_asked: set[str] = set()      # each picture is asked for once while the app runs; the scheduled run tries the rest again


def fetch_pictures(paths: list[str], version: str) -> None:
    """Runs after the page has its answer, so a new character gets its pictures without waiting for the next scheduled run."""
    with _fetching, closing(database.connect(DB_FILE)) as db, Collector(load_sources(SOURCES_FILE), db, DATA_DIR / "raw") as collector:
        for path in paths:
            try:
                art.collect(collector, ART_DIR, [path], db, version, fallback=art.FALLBACK_IMAGE_SOURCE)
            except SourceStopped:
                return


def missing_pictures(asked: view.Subject, wanted: list[str]) -> list[str]:
    known = {row["path"] for row in asked.db.execute("SELECT path FROM art_missing WHERE version = ?", (asked.version,))} | _asked
    return [path for path in wanted if path not in known and not art.file_of(ART_DIR, path).exists()]


def fetch_missing(tasks: BackgroundTasks, asked: view.Subject, wanted: list[str]) -> bool:
    """Get the pictures we lack once the page has its answer. Returns whether any are on their way."""
    if missing := missing_pictures(asked, wanted):
        _asked.update(missing)
        tasks.add_task(fetch_pictures, missing, asked.version)
    return bool(missing) or _fetching.locked()


AHEAD = 2   # levels above yours that gear searches may include


@app.get("/api/compare")
def compare(tasks: BackgroundTasks, you: str = "", beside: Annotated[list[str], Query(alias="with")] = []) -> dict:
    """Your character beside any number of others. Without a valid choice those are the published characters of the same build, or else
    the saved ones that play it. Nobody else is put beside you unless you choose them. Nothing is compared until one is saved."""
    with closing(database.connect(DB_FILE)) as db:
        known = known_builds(db)
        followed = known.followed()
        everyone = {side.id: side for side in [*known.saved, *followed]}
        if not known.saved:
            return {"choices": []}
        main = everyone.get(you) or known.saved[0]
        plays = main.playing(known.nothing)
        full = known.file_for(plays)
        asked = subject(db, full, with_filter=False)
        others = [everyone[id] for id in dict.fromkeys(beside) if id in everyone and id != main.id]
        others = others or [side for side in followed if side.id != main.id and full and side.build is full[1]]
        others = others or [side for side in known.saved if side.id != main.id and side.playing(asked).same_as(plays) and (full or not character.outside(asked, side, main))]
        people = [main, *others]
        found = {**known.facts(plays), "choices": character.choices(asked, list(everyone.values())), "plays": main.plays,
                 "own_skills": list({skill.name: {"id": skill.id, "name": skill.name} for skill in main.character.skills}.values())}
        return {**found, "reach": main.character.level + AHEAD, "fetching": fetch_missing(tasks, asked, character.wanted_pictures(asked, [side.character for side in people])),
                **character.compare(for_player(asked, main.character.level, AHEAD), people)}


class Choice(BaseModel):
    lines: list[Annotated[str, Field(max_length=300)]] = Field(max_length=6)
    base: str = Field("", max_length=100)      # what it was seen on


class PlannedMod(Choice):
    must: bool = False
    alternatives: list[Choice] = Field([], max_length=5)       # any one of these will do as well


class Planned(BaseModel):
    """An item put together on the page from modifiers that others have."""
    share: Literal[50, 80, 100]
    level: int | None = Field(None, ge=1, le=120)
    base: str = Field(max_length=100)
    only_base: bool = False
    dps: float | None = Field(None, ge=0, le=50000)
    pdps: float | None = Field(None, ge=0, le=50000)
    ar: float | None = Field(None, ge=0, le=50000)
    ev: float | None = Field(None, ge=0, le=50000)
    es: float | None = Field(None, ge=0, le=50000)
    block: float | None = Field(None, ge=0, le=100)
    mods: list[PlannedMod] = Field(max_length=12)


@app.post("/api/plan")
def plan(wanted: Planned) -> dict:
    with closing(database.connect(DB_FILE)) as db:
        asked = subject(db, with_filter=False)      # the same for every build
        try:
            return gear.plan(for_player(asked, wanted.level, 0), wanted.share, wanted.base, wanted.only_base,
                             [([(one.lines, one.base) for one in (mod, *mod.alternatives)], mod.must) for mod in wanted.mods],
                             dps=wanted.dps, pdps=wanted.pdps, ar=wanted.ar, ev=wanted.ev, es=wanted.es, block=wanted.block)
        except KeyError:
            raise HTTPException(404, "No gear base has that name") from None


@app.get("/api/tree")
def tree() -> dict:
    with closing(database.connect(DB_FILE)) as db:
        return view.tree_layout(db, subject(db, with_filter=False).version)


@app.get("/api/drop")
def drop(name: str, level: int = Query(82, ge=1, le=100), address: Address = "", you: str = "", mine: Mine = None, ahead: Ahead = 2) -> dict:
    with closing(database.connect(DB_FILE)) as db:
        known = known_builds(db)
        one = known.asked(address, you)
        asked = for_player(subject(db, known.file_for(one) if one else None), mine, ahead)
        names = view.suggestions(asked, name)
        if len(names) != 1:
            raise HTTPException(404, "No gear base or unique has that name")
        return view.drop(asked, names[0], level)


@app.get("/api/items")
def items() -> dict:
    league = league_name()
    with closing(database.connect(DB_FILE)) as db:
        return {"league": league, "items": prices.priced_items(db, league, database.current_version(db))}


@app.get("/api/history")
def history(kind: Literal["exchange", "unique"], id: str) -> list[dict]:
    look_up = prices.exchange_history if kind == "exchange" else prices.unique_history
    with closing(database.connect(DB_FILE)) as db:
        points = look_up(db, league_name(), id)
    if not points:
        raise HTTPException(404, "No prices for this item")
    return [asdict(point) for point in points]
