"""The local web pages. They only read the database and are only reachable from this PC."""

from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

from . import art, builds, levels, neversink, prices, view
from . import db as database
from .paths import ART_DIR, BUILDS_DIR, DATA_DIR, DB_FILE, SOURCES_FILE
from .sources import load_sources

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
BUILD = "eviscerate"  # the only build until Step 10
_last: tuple[tuple, view.Subject] | None = None


def league_name() -> str:
    return load_sources(SOURCES_FILE).league.name


def loot_filter(db) -> view.Filter | None:
    return neversink.current(db, load_sources(SOURCES_FILE), DATA_DIR / "raw")


def subject(db) -> view.Subject:
    """Searching takes most of a second, so the result is kept until the build, game or price lists change."""
    global _last
    version = database.current_version(db)
    if version is None:
        raise HTTPException(503, "No game data yet. Run: python -m radar update-facts")
    file = BUILDS_DIR / f"{BUILD}.yaml"
    key = (str(DB_FILE), version, file.stat().st_mtime_ns, db.execute("SELECT max(id) FROM unique_snapshots").fetchone()[0])
    try:
        if _last is None or _last[0] != key:
            _last = key, view.prepare(db, version, league_name(), builds.load(file), None)
        return replace(_last[1], db=db, filter=loot_filter(db), art_folder=ART_DIR)
    except (builds.BuildInvalid, neversink.FilterChanged) as error:
        raise HTTPException(503, str(error)) from error


Mine = Annotated[int | None, Query(ge=1, le=100)]   # the player's own level; without it nothing is held back
Ahead = Annotated[int, Query(ge=0, le=20)]


def for_player(asked: view.Subject, mine: int | None, ahead: int) -> view.Subject:
    """From the level where every base can be used, there is nothing left to hold back."""
    top = max((base.required for base in asked.bases), default=0)
    return replace(asked, player=levels.Player(mine, ahead) if mine is not None and mine < top else None)


def send_page(name: str) -> FileResponse:
    return FileResponse(Path(__file__).with_name(name), headers={"Cache-Control": "no-cache"})


@app.get("/")
def map_page() -> FileResponse:
    return send_page("map.html")


@app.get("/items")
def items_page() -> FileResponse:
    return send_page("items.html")


@app.get("/prices")
def prices_page() -> FileResponse:
    return send_page("trends.html")


@app.get("/{name}")
def shared_file(name: Literal["style.css", "app.js"]) -> FileResponse:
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


@app.get("/api/build")
def build(mine: Mine = None, ahead: Ahead = 2) -> dict:
    with closing(database.connect(DB_FILE)) as db:
        return view.overview(for_player(subject(db), mine, ahead), asked=levels.Player(mine, ahead) if mine else None)


@app.get("/api/drop")
def drop(name: str, level: int = Query(82, ge=1, le=100), mine: Mine = None, ahead: Ahead = 2) -> dict:
    with closing(database.connect(DB_FILE)) as db:
        asked = for_player(subject(db), mine, ahead)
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
