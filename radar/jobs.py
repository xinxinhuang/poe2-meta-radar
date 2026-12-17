"""The scheduled run: each source is collected on its own, so one failure never stops the others."""

import sqlite3
from collections.abc import Callable
from datetime import datetime

from . import alerts, art, builds, catalog, character, facts, minifilter, neversink, overview, patches, prices, published, trade, view
from .collector import Collector, FetchFailed, SourceStopped
from .db import current_version
from .paths import ANNOUNCED_FILE, ART_DIR, BUILDS_DIR, CHARACTERS_DIR
from .sources import SourceList, SourceRefused

EXPECTED = (SourceRefused, SourceStopped, FetchFailed, facts.ImportRefused, prices.PricesRefused, builds.BuildInvalid,
            neversink.FilterChanged, minifilter.NotWritten, published.ListChanged, patches.NotesChanged, patches.AnnouncementsInvalid)


def run_all(
    collector: Collector, db: sqlite3.Connection, sources: SourceList, clock: Callable[[], datetime]
) -> tuple[bool, list[str]]:
    started = clock()
    league = sources.league
    types = sources.sources["poe_ninja_economy"].unique_types

    def game_facts() -> str:
        version, imported = facts.update(collector, db)
        trade.update(collector, db, version)
        return f"{'imported' if imported else 'up to date,'} {version}"

    def exchange() -> str:
        added = prices.collect_exchange(collector, db, league, started)
        missing = len(prices.missing_hours(db, league, started))
        gaps = len(prices.exchange_gaps(db, league.name))
        text = f"{added} hours added, {missing} still missing"
        return f"{text}, {gaps} unavailable" if gaps else text

    def uniques() -> str:
        return f"{prices.collect_uniques(collector, db, league, types, started)} of {len(types)} lists changed"

    def community_filter() -> str:
        return neversink.update(collector, db, sources, started)

    def published_builds() -> str:
        return published.update(collector, db, started)

    def patch_notes() -> str:
        return patches.update(collector, db)

    def price_alerts() -> str:
        return alerts.update(db, league, patches.announced(ANNOUNCED_FILE))

    def build_records() -> str:
        version = current_version(db)
        if version is None:
            return "waiting for game data"
        found = [builds.review(db, version, builds.load(file)).summary for file in sorted(BUILDS_DIR.glob("*.yaml"))]
        return "; ".join(found) or "none yet"

    def pictures() -> str:
        version = current_version(db)
        if version is None:
            return "waiting for game data"
        art.update(collector, db, version)
        wanted, unknown = [], []
        sides = character.load_all(CHARACTERS_DIR)
        for file, build in catalog.files(BUILDS_DIR):
            paths, names = view.wanted_pictures(view.prepare(db, version, league.name, build, None))
            wanted, unknown = wanted + paths, unknown + names
            sides += character.follow(file, build)
        anyone = view.prepare(db, version, league.name, catalog.BLANK, None)
        wanted += character.wanted_pictures(anyone, [side.character for side in sides]) + overview.wanted_pictures(anyone)
        wanted += [item["picture"] for item in prices.priced_items(db, league.name, version) if item["picture"]]
        added, missing = art.collect(collector, ART_DIR, wanted, db, version, fallback=art.FALLBACK_IMAGE_SOURCE)
        problems = [f"{len(missing)} not available" if missing else "", f"REVIEW, no picture for {', '.join(unknown)}" if unknown else ""]
        return "; ".join([f"{added} added", *filter(None, problems)])

    steps = (("game facts", game_facts), ("exchange prices", exchange), ("unique prices", uniques),
             ("NeverSink filter", community_filter), ("published builds", published_builds), ("patch notes", patch_notes), ("alerts", price_alerts),
             ("builds", build_records), ("pictures", pictures))
    ok, lines = True, []
    for name, job in steps:
        try:
            lines.append(f"{name}: {job()}")
        except EXPECTED as error:
            ok = False
            lines.append(f"{name}: FAILED - {error}")
    with db:
        db.execute(
            "INSERT INTO runs (started_at, finished_at, ok, summary) VALUES (?, ?, ?, ?)",
            (started.isoformat(timespec="seconds"), clock().isoformat(timespec="seconds"), ok, "\n".join(lines)),
        )
    return ok, lines
