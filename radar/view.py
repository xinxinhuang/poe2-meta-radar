"""Answers the app's questions about a build as plain data, so the page and the commands always agree."""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from . import art, builds, finder, levels, neversink, prices, trade

RARITIES = ("Normal", "Magic", "Rare")
Filter = tuple[list[neversink.Rule], str]


@dataclass
class Subject:
    """Everything needed to answer questions about one build."""
    db: sqlite3.Connection
    version: str
    league: str
    build: builds.Build
    filter: Filter | None
    bases: list[finder.Base]
    found: list[finder.Match]
    art_folder: Path | None = None
    player: levels.Player | None = None    # without one, nothing is held back for its level
    report: builds.Report | None = None
    verdict_cache: dict[tuple, list[str]] = None

    @property
    def reach(self) -> int | None:
        return self.player.reach if self.player else None

    def too_high(self, base: finder.Base | None) -> bool:
        return self.player is not None and base is not None and base.required > self.reach


def option_pictures(s: Subject, option: builds.Option) -> list[art.Picture]:
    """The pictures the build names, or else whatever the evidence points at."""
    if option.pictures:
        return [picture for name in option.pictures if (picture := art.find(s.db, s.version, name))]
    for evidence in option.evidence:
        id = evidence.id
        if evidence.kind == "unique":
            row = s.db.execute("SELECT name FROM unique_texts WHERE item_id = ?", (id,)).fetchone()
            id = row["name"] if row else id
        if evidence.kind in ("skill", "passive", "unique") and (picture := art.find(s.db, s.version, id)):
            return [picture]
    return []


def wanted_pictures(s: Subject) -> tuple[list[str], list[str]]:
    """Every picture this build's pages show, and any name in the build file that has none."""
    build = s.build
    named = [name for job in build.jobs for name in [job.picture, *(p for o in job.options for p in o.pictures)] if name]
    named += [name for route in build.routes for name in route.pictures.values()]
    named += [name for ascendancy in build.ascendancies for name in ascendancy.pictures]
    named += [ascendancy.id for ascendancy in build.ascendancies]
    if passives := build.passives:
        named += [node.passive for node in passives.nodes]
        if passives.amulet:
            named += [passives.amulet.passive, *passives.amulet.emotions]
    ranked = {item_class for job in build.jobs for want in job.wants if want.strongest for item_class in want.classes}
    items = {base.name for base in s.bases if base.item_class in ranked}    # any of these can be the best at some level
    items |= {base.name for match in s.found for base in match.bases} | {m.names[0] for m in s.found if m.kind == "unique"}
    pictures = [art.find(s.db, s.version, name) for name in [*named, *sorted(items)]]
    pictures += [p for job in build.jobs for option in job.options for p in option_pictures(s, option)]
    paths = [path for p in pictures if p for path in (p.path, p.gem) if path]
    paths += [path for path in [build.portrait, *(state.picture for state in build.states.values())] if path]
    return list(dict.fromkeys(paths)), sorted({n for n in named if art.find(s.db, s.version, n) is None})


def _url(s: Subject, path: str | None) -> str | None:
    """The address of a picture we hold, so the page never asks for one that is missing."""
    return f"/art/{path}" if path and s.art_folder and art.file_of(s.art_folder, path).exists() else None


def _base(s: Subject, name: str) -> finder.Base | None:
    """A few names are used by two bases. Then it is the higher one this character can use, or else the lower one."""
    named = sorted((base for base in s.bases if base.name == name), key=lambda base: base.required)
    usable = [base for base in named if not s.too_high(base)]
    return usable[-1] if usable else named[0] if named else None


def _advice(s: Subject, picture: art.Picture, option: builds.Option | None = None) -> levels.Advice | None:
    """For a pictured base: the best one like it for this character. If the option relies on something
    built into the base, such as Parry, the others must have it too."""
    shown = _base(s, picture.name) if picture.kind == "base" else None
    if s.player is None or shown is None:
        return None
    needed = {e.mod for e in option.evidence if e.mod in shown.implicits} if option else set()
    return levels.advise([b for b in s.bases if b.item_class == shown.item_class and needed <= set(b.implicits)], s.player)


def _picture(s: Subject, reference: str | art.Picture | None, option: builds.Option | None = None) -> dict | None:
    """A picture, its trade link, and for a base the one that suits the character's level."""
    picture = art.find(s.db, s.version, reference) if isinstance(reference, str) else reference
    advice = _advice(s, picture, option) if picture else None
    if advice and advice.pick:
        picture = art.find(s.db, s.version, advice.pick.name) or art.Picture("base", advice.pick.name, "", None)
    item = picture and (_base(s, picture.name) if picture.kind == "base" else _unique_base(s, picture.name) if picture.kind == "unique" else None)
    return {"kind": picture.kind, "name": picture.name, "url": _url(s, picture.path), "gem": _url(s, picture.gem),
            "trade": _trade(s, picture.kind, picture.name, picture.gem),
            "level": item.required if item else None, "too_high": s.too_high(item),
            "advice": advice and {"lines": advice.lines, "jump": advice.jump}} if picture else None


def _trade(s: Subject, kind: str, name: str, gem: str | None = None) -> str | None:
    """Where to look for this on the trade site, or None if it cannot be traded."""
    if kind == "unique":
        base = _unique_base(s, name)
        return trade.unique(s.league, name, finder.unique_base_name(s.db, name), None if s.too_high(base) else s.reach)
    if kind == "base":
        return trade.base(s.league, name, None if s.too_high(_base(s, name)) else s.reach)
    if kind == "support":   # support gems have no level requirement to search by
        return trade.base(s.league, name) if gem else None
    # A skill whose gem has no picture, such as Parry, is granted by an item: there is no gem to buy.
    return trade.base(s.league, name, s.reach) if gem else None


def _state(s: Subject, state: builds.State) -> dict:
    row = s.db.execute("SELECT text FROM game_texts WHERE version = ? AND kind = 'keyword' AND id = ?", (s.version, state.keyword)).fetchone()
    return {"picture": _url(s, state.picture), "about": row["text"] if row else state.about, "from_game": row is not None}


def _image(s: Subject, name: str) -> str | None:
    picture = _picture(s, name)
    return picture and picture["url"]


def prepare(db: sqlite3.Connection, version: str, league: str, build: builds.Build, loot_filter: Filter | None) -> Subject:
    bases = finder.droppable_bases(db, version)
    return Subject(db, version, league, build, loot_filter, bases, finder.find(db, version, build, bases),
                   report=builds.review(db, version, build), verdict_cache={})


def _verdicts(s: Subject, base: finder.Base, level: int, rarities=RARITIES) -> list[str] | None:
    """What the loot filter does with this base at each rarity: highlighted, shown or hidden."""
    if s.filter is None:
        return None
    key = (id(s.filter[0]), base.id, level, rarities)
    if s.verdict_cache is not None and key in s.verdict_cache:
        return s.verdict_cache[key]
    result = [
        neversink.judge(s.filter[0], neversink.item(base.name, base.filter_class, rarity, level, base.drop_level, base.properties)).state
        for rarity in rarities
    ]
    if s.verdict_cache is not None:
        s.verdict_cache[key] = result
    return result


def _unique_base(s: Subject, name: str) -> finder.Base | None:
    return _base(s, finder.unique_base_name(s.db, name))


def _matches(s: Subject, job: builds.Job, want: builds.Want) -> tuple[list[finder.Match], int]:
    """What was found for a want that this character can use, and how many things need a higher level."""
    found = [match for match in s.found if match.want is want]
    if s.player is None:
        return found, 0
    if want.strongest:   # ranked again among what is within reach
        return finder.strongest(job, want, [base for base in s.bases if not s.too_high(base)]), 0
    usable, above = [], 0
    for match in found:
        if match.kind == "unique" and s.too_high(_unique_base(s, match.names[0])):
            above += 1
        elif match.bases:
            kept = [base for base in match.bases if not s.too_high(base)]
            above += len(match.bases) - len(kept)
            if kept:
                usable.append(replace(match, bases=kept, names=[base.name for base in kept]))
        else:
            usable.append(match)
    return usable, above


def _price(prices_now: dict, item_id: str) -> dict | None:
    row = prices_now.get(item_id)
    if row is None:
        return None
    rate = row["exalted_per_divine"]
    return {"id": item_id, "divine": row["divine"], "exalted": row["divine"] * rate if rate else None, "listed": row["listings"]}


def plain_id(prices_now: dict, name: str) -> str | None:
    """A unique's plain version has the shortest id; Runeforged ones are longer."""
    return min((row["item_id"] for row in prices_now.values() if row["name"] == name), key=len, default=None)


def _match(s: Subject, match: finder.Match, level: int, prices_now: dict) -> dict:
    data = {"kind": match.kind, "names": match.names, "text": match.text, "via": match.via, "level": match.item_level,
            "class": match.item_class, "required": None, "bases": [], "price": None, "filter": None, "image": None, "trade": None}
    if match.kind == "unique":
        base = _unique_base(s, match.names[0])
        data["required"] = base.required if base else None
        data["image"] = _image(s, match.names[0])
        data["trade"] = _trade(s, "unique", match.names[0])
        data["price"] = _price(prices_now, match.item_id)
        data["filter"] = _verdicts(s, base, level, ("Unique",)) if base else None
    else:
        data["bases"] = [
            {"name": base.name, "class": base.item_class, "level": base.drop_level, "required": base.required,
             "image": _image(s, base.name), "trade": _trade(s, "base", base.name), "filter": _verdicts(s, base, level)}
            for base in sorted(match.bases, key=lambda base: -base.drop_level)
        ]
    return data


def _sources(findings: list[builds.Finding]) -> list[dict]:
    return [{"name": f.name, "quote": f.quote() if f.state == "found" else "", "state": f.state, "source": f.source} for f in findings]


def _seen(pages: list[builds.Seen]) -> list[dict]:
    return [{"name": page.name, "url": page.url, "read": page.read} for page in pages]


def _route(s: Subject, route: builds.Route, findings: list[builds.Finding], prices_now: dict) -> dict:
    """A route, with each step given as its place on the map."""
    jobs = [job.id for job in s.build.jobs]
    steps = []
    for step in route.steps:
        job = s.build.jobs[jobs.index(step.job)]
        steps.append({"step": jobs.index(step.job), "does": step.does,
                      "way": next(i for i, option in enumerate(job.options) if option.name == step.option)})
    return {"name": route.name, "gives": route.gives, "highlights": route.highlights, "seen_in": _seen(route.seen_in), "needs": route.needs, "costs": route.costs, "untested": route.untested,
            "steps": steps, "sources": _sources(findings),
            "pictures": (pictures := [{**picture, "caption": caption} for caption, name in route.pictures.items() if (picture := _picture(s, name))]),
            "trades": _trades(s, pictures),
            "buy": [{"name": id, "count": count, "price": _price(prices_now, id)} for id, count in route.buy.items()]}


def _ascendancy(s: Subject, ascendancy: builds.Ascendancy, report: builds.Report) -> dict:
    """An ascendancy's path, and how many of the guides we read take each part of it."""
    findings = {id(thing): found for owner, thing, found in report.ascendancies if owner is ascendancy}
    hero = art.find(s.db, s.version, ascendancy.id)

    def small(passive: str) -> dict:
        picture = art.find(s.db, s.version, passive)
        return {"name": picture.name if picture else passive, "url": _url(s, picture.path) if picture else None}

    def told(thing: builds.Choice, picture: str | None, guides: list[builds.Guide]) -> dict:
        def taken(same: bool) -> list[int]:
            among = [guide for guide in guides if guide.same_build is same]
            return [sum(thing.name in guide.takes for guide in among), len(among)]
        return {"name": thing.name, "gives": thing.gives, "because": thing.because, "highlights": thing.highlights,
                "untested": thing.untested, "told_by": thing.told_by,
                "url": small(picture)["url"] if picture else None, "sources": _sources(findings[id(thing)]),
                "same_build": taken(True), "others": taken(False)}

    points = []
    for point in ascendancy.points:
        names = {choice.name for choice in point.choices}
        chose = [guide for guide in ascendancy.guides if names & set(guide.takes)]   # only guides that say which they took
        points.append({**told(point, point.passive, ascendancy.guides), "through": [small(passive) for passive in point.through],
                       "cost": point.cost, "after": point.after, "skip": point.skip,
                       "choices": [{**told(choice, choice.picture, chose), "pick": choice.name in point.pick} for choice in point.choices]})
    return {"id": ascendancy.id, "name": ascendancy.name, "of": ascendancy.of, "builds": ascendancy.builds, "ladder": ascendancy.ladder,
            "fits": ascendancy.fits, "order": ascendancy.order, "hero": _url(s, hero.path) if hero else None,
            "url": small(f"Ascendancy{ascendancy.id}Start")["url"], "points": points,
            "guides": [guide.model_dump() for guide in ascendancy.guides]}


_tree_cache: dict[tuple, dict] = {}


def tree_layout(db: sqlite3.Connection, version: str) -> dict:
    """The whole passive tree, for the page to draw."""
    row = db.execute("PRAGMA database_list").fetchone()
    tag = row[2] if row and row[2] else None
    count = db.execute("SELECT count(*) FROM passive_nodes WHERE version = ?", (version,)).fetchone()[0]
    if tag and (tag, version, count) in _tree_cache:
        return _tree_cache[tag, version, count]
    nodes = db.execute("SELECT number, name, kind, x, y FROM passive_nodes WHERE version = ?", (version,))
    links = db.execute("SELECT a, b, bend FROM passive_links WHERE version = ?", (version,))
    layout = {"nodes": [[n["number"], round(n["x"]), round(n["y"]), n["kind"], n["name"]] for n in nodes],
              "links": [[link["a"], link["b"], round(link["bend"])] for link in links]}
    if tag:
        _tree_cache.clear()
        _tree_cache[tag, version, count] = layout
    return layout


def _walk(neighbours: dict[int, set[int]], start: set[int], allowed: set[int] | None = None) -> dict[int, int]:
    """How many points each passive is from the start, going only through the allowed ones."""
    steps, edge = dict.fromkeys(start, 0), list(start)
    while edge:
        reached = []
        for node in edge:
            for other in neighbours[node]:
                if other not in steps and (allowed is None or other in allowed):
                    steps[other] = steps[node] + 1
                    reached.append(other)
        edge = reached
    return steps


def passive_graph(s: Subject) -> tuple[list[sqlite3.Row], dict[int, set[int]]]:
    """Every passive on the main tree, and the ones each is joined to."""
    neighbours = defaultdict(set)
    for link in s.db.execute("SELECT a, b FROM passive_links WHERE version = ?", (s.version,)):
        neighbours[link["a"]].add(link["b"])
        neighbours[link["b"]].add(link["a"])
    return s.db.execute("SELECT number, id, name, kind FROM passive_nodes WHERE version = ?", (s.version,)).fetchall(), neighbours


def points_away(neighbours: dict[int, set[int]], taken: set[int], allowed: set[int] | None = None) -> dict[int, int]:
    """How many more points each passive is from the ones already taken, going only through the allowed ones."""
    return _walk(neighbours, taken, allowed)


def passive_facts(s: Subject, report: builds.Report) -> dict | None:
    """The passives worth heading for, and where each published tree has them."""
    passives = s.build.passives
    if passives is None:
        return None
    rows, neighbours = passive_graph(s)
    numbers, kinds = {row["id"]: row["number"] for row in rows}, {row["id"]: row["kind"] for row in rows}
    starts = {row["number"] for row in rows if row["kind"] == "start"}
    known, trees = set(numbers.values()), []
    for tree in passives.trees:
        belongs = {node: 0 for node in tree.main if node in known}
        belongs |= {node: number for number, weapons in tree.sets.items() for node in weapons.nodes if node in known}
        # A character starts where its class does: the one start its passives touch
        start = {node for node in starts if neighbours[node] & set(belongs)}
        shared = {node for node, number in belongs.items() if number == 0}
        paths = {number: _walk(neighbours, start, shared | {node for node, own in belongs.items() if own == number}) for number in (0, *tree.sets)}
        trees.append((tree, belongs, start, paths, _walk(neighbours, start | set(belongs))))
    findings = {id(thing): found for thing, found in report.passives}

    def told(thing: builds.Passive) -> dict:
        number, picture = numbers.get(thing.passive), art.find(s.db, s.version, thing.passive)
        return {"name": thing.name, "gives": thing.gives, "because": thing.because, "highlights": thing.highlights,
                "untested": thing.untested, "told_by": thing.told_by, "sources": _sources(findings[id(thing)]),
                "url": _url(s, picture.path) if picture else None, "number": number, "kind": kinds.get(thing.passive, "notable"),
                # For each tree: the weapon set it belongs to (0 is all of them), its place on the path, or how much further it is
                "taken": [{"set": belongs.get(number), "steps": paths[belongs[number]].get(number) if number in belongs else None,
                           "extra": beyond.get(number)} for _, belongs, _, paths, beyond in trees]}

    def emotion(name: str) -> dict:
        items = [row for row in prices.find_exchange_items(s.db, s.version, name) if row["name"] == name]
        traded = prices.exchange_history(s.db, s.league, items[0]["id"]) if items else []
        return {"name": name, "url": _image(s, name), "exalted": traded[-1].exalted if traded else None}

    amulet = passives.amulet
    return {"nodes": [told(node) for node in passives.nodes],
            "amulet": amulet and {**told(amulet), "emotions": [emotion(name) for name in amulet.emotions],
                                  "recipe": _seen([amulet.recipe])[0], "seen_in": _seen(amulet.seen_in)},
            "trees": [{"name": tree.name, "url": tree.url, "read": tree.read, "level": tree.level, "note": tree.note, "start": sorted(start),
                       "main": [node for node, number in belongs.items() if number == 0],
                       "sets": [{"number": number, "holds": weapons.holds, "nodes": [node for node in weapons.nodes if node in known]}
                                for number, weapons in sorted(tree.sets.items())]}
                      for tree, belongs, start, *_ in trees]}


def _handed(item_class: str) -> str:
    return item_class.lower().replace(" hand", "-handed")


def _trades(s: Subject, pictures: list[dict | None], wanted: builds.TradeSearch | None = None, any_like_it: bool = True) -> list[dict]:
    """The trade site searches to offer, most useful first."""
    within = f" up to level {s.reach}" if s.player else ""
    links = []
    if wanted:
        links.append((f"{_handed(wanted.item_class).capitalize()}s with this{within}",
                      trade.mods(s.league, wanted.item_class, list(wanted.mods.values()), s.reach)))
    for picture in pictures:
        if picture and picture["trade"]:
            links.append((picture["name"], picture["trade"]))
            base = _base(s, picture["name"]) if picture["kind"] == "base" else None
            if base and base.physical_dps and any_like_it:
                links.append((f"Any {_handed(base.item_class)}{within} that beats a plain {base.name}",
                              trade.stronger(s.league, base.item_class, base.physical_dps, s.reach)))
    return [{"label": label, "url": url} for label, url in dict(links).items()]


def player_facts(s: Subject, asked: levels.Player | None) -> dict:
    """What the level dial shows: the limits, and the advice for the build's main weapon."""
    main = next((want.classes[0] for job in s.build.jobs for want in job.wants if want.strongest), None)
    weapons = [base for base in s.bases if base.item_class == main]
    advice = levels.advise(weapons, s.player) if s.player and weapons else None
    return {"top": max((base.required for base in s.bases), default=0), "level": asked.level if asked else None, "reach": s.reach,
            "weapon": f"{_handed(main).capitalize()}s" if main else None, "advice": advice and {"lines": advice.lines, "jump": advice.jump}}


def _option_prices(s: Subject, option: builds.Option, prices_now: dict) -> list[dict]:
    """What the uniques an option relies on cost now."""
    priced = dict.fromkeys(e.unique for e in option.evidence if e.unique)
    names = {id: row["name"] for id in priced if (row := s.db.execute("SELECT name FROM unique_texts WHERE item_id = ?", (id,)).fetchone())}
    return [{"name": names.get(id, id), "price": price} for id in priced if (price := _price(prices_now, id))]


def list_names(names) -> str:
    *first, last = names
    return f"{', '.join(first)} and {last}" if first else last


def data_sources(s: Subject, prices_checked: str | None) -> list[dict]:
    """Where everything on the page comes from. `who` is whose choices or facts they are."""
    guides = [guide for ascendancy in s.build.ascendancies for guide in ascendancy.guides]
    newest = s.db.execute("SELECT max(hour) FROM exchange_hours WHERE league = ?", (s.league,)).fetchone()[0]
    rows = []

    def add(what: str, who: str, name: str, url: str | None, size: str, when: str | None, note: str) -> None:
        rows.append({"what": what, "who": who, "name": name, "url": url, "size": size, "when": when, "note": note})

    if survey := s.build.survey:
        add("Which ascendancies people build", "creators", survey.name, survey.url, f"{survey.listed} {s.build.name} builds", survey.read, survey.about)
    if guides:
        unopened = sum(not guide.opened for guide in guides)
        add("Which points and choices they take", "creators", "Published guides", None,
            f"{len(guides)} guides, {sum(guide.same_build for guide in guides)} for {s.build.name}", guides[0].read,
            (f"{unopened} of them we know only from a search summary. " if unopened else "") + "A small sample read by hand: what creators suggest, not what most players do. Each ascendancy lists its guides.")
    if passives := s.build.passives:
        add("The passive tree", "creators", list_names(tree.name for tree in passives.trees), None, f"{len(passives.trees)} {s.build.name} characters", passives.trees[0].read,
            "The exact passives these creators took, read from their published builds. Where each one sits comes from the game's own files.")
        if passives.amulet:
            add("The amulet recipe", "game", passives.amulet.recipe.name, passives.amulet.recipe.url, passives.amulet.name, passives.amulet.recipe.read,
                "The game files do not list recipes. In the game, hold Alt over a notable to see its own.")
    if ladder := s.build.ladder:
        add("How many people play each ascendancy", "players", ladder.name, ladder.url, f"{ladder.listed:,} characters", ladder.read, ladder.about)
    add("Item, skill and passive wording", "game", "RePoE", "https://repoe-fork.github.io/poe2/", f"Game version {s.version}", None,
        "Taken from the game's own files. Every claim is checked against them again after a patch.")
    add("Unique prices", "prices", "poe.ninja economy", "https://poe.ninja/poe2/economy", s.league, prices_checked, "Asking prices, checked at most three times a day.")
    if newest:
        add("Currency, essence and rune prices", "prices", "Official currency exchange", None, s.league,
            datetime.fromtimestamp(newest, timezone.utc).isoformat(), "Completed trades, published hourly by Grinding Gear Games. Used on the Prices page.")
    return rows


def _with_saved(s: Subject, saved: list[builds.Tree]) -> Subject:
    """The same build with the characters you saved as more trees to show."""
    if not saved or s.build.passives is None:
        return s
    trees = [*s.build.passives.trees, *saved]
    return replace(s, build=s.build.model_copy(update={"passives": s.build.passives.model_copy(update={"trees": trees})}))


def overview(s: Subject, level: int = 82, asked: levels.Player | None = None, saved: list[builds.Tree] | None = None) -> dict:
    """The whole build: each job with its options and the items found for it."""
    report = s.report or builds.review(s.db, s.version, s.build)
    latest = {row["item_id"]: row for row in prices.find_uniques(s.db, s.league, "")}
    prices_checked = min((row["last_checked_at"] for row in latest.values()), default=None)
    jobs = []
    for job in s.build.jobs:
        options = [
            {"name": option.name, "gives": option.gives, "highlights": option.highlights, "seen_in": _seen(option.seen_in),
             "prices": _option_prices(s, option, latest), "needs": option.needs, "untested": option.untested,
             "pictures": (pictures := [_picture(s, picture, option) for picture in option_pictures(s, option)]),
             "wants": list(option.trade.mods) if option.trade else [], "trades": _trades(s, pictures, option.trade, any_like_it=option.trade is not None),
             "sources": _sources(findings)}
            for owner, option, findings in report.findings if owner is job
        ]
        wants = []
        for want in job.wants:
            matches, above = _matches(s, job, want)
            wants.append({"name": want.name, "because": want.because, "above": above,
                          "items": [_match(s, match, level, latest) for match in matches]})
        picture = _picture(s, job.picture)
        jobs.append({"id": job.id, "name": job.name, "why": job.why, "story": job.story or job.why, "picture": picture, "trades": _trades(s, [picture]),
                     "uses": job.uses, "makes": job.makes, "options": options, "wants": wants})
    return {
        "name": s.build.name, "character": s.build.character, "summary": s.build.summary, "questions": s.build.questions,
        "portrait": _url(s, s.build.portrait), "states": {name: _state(s, state) for name, state in s.build.states.items()},
        "version": s.version, "league": s.league, "jobs": jobs, "level": level, "player": player_facts(s, asked),
        "routes": [_route(s, route, findings, latest) for route, findings in report.routes],
        "survey": s.build.survey and s.build.survey.model_dump(),
        "ascendancies": [_ascendancy(s, a, report) for a in sorted(s.build.ascendancies, key=lambda a: -a.builds)],
        "passives": passive_facts(_with_saved(s, saved or []), report),
        "check": report.summary, "check_ok": not report.problems and not report.unreviewed,
        "filter": s.filter[1] if s.filter else None,
        "prices_checked": prices_checked, "data_sources": data_sources(s, prices_checked),
        "classes": {base.item_class: base.filter_class for base in s.bases},
        "gear": s.build.gear,
        "droppable": sorted({base.name for base in s.bases} | set(_unique_names(s.db).values())),
    }


def _unique_names(db: sqlite3.Connection) -> dict[str, str]:
    return {row["name"].lower(): row["name"] for row in db.execute("SELECT DISTINCT name FROM unique_texts")}


def suggestions(s: Subject, name: str) -> list[str]:
    """Names that contain this text, or the one name that matches it exactly."""
    wanted = " ".join(name.lower().split())
    everything = {base.name.lower(): base.name for base in s.bases} | _unique_names(s.db)
    if not wanted:
        return []
    return [everything[wanted]] if wanted in everything else sorted(n for key, n in everything.items() if wanted in key)


def drop(s: Subject, name: str, level: int) -> dict:
    """An item dropped: what can it do for this build? `name` must be an exact name from `suggestions`."""
    if name in _unique_names(s.db).values():
        return _unique_drop(s, name, level)
    base = next(base for base in s.bases if base.name == name)
    same_class = sorted((b.physical_dps for b in s.bases if b.item_class == base.item_class), reverse=True)
    return {
        "name": name, "kind": "base", "required": base.required, "too_high": s.too_high(base), "image": _image(s, name), "trade": _trade(s, "base", name), "class": base.item_class, "level": level, "drop_level": base.drop_level,
        "rank": [same_class.index(base.physical_dps) + 1, len(same_class)] if base.physical_dps else None,
        "reasons": [_reason(m) for m in s.found if any(b.id == base.id for b in m.bases)],
        "rolls": [{"job": job.name, "because": want.because, "text": text, "level": own, "top": top}
                  for job, want, text, own, top in finder.rollable(s.db, s.version, s.build, base, level)],
        "price": None, "filter": _verdicts(s, base, level),
    }


def _unique_drop(s: Subject, name: str, level: int) -> dict:
    matches = [m for m in s.found if m.kind == "unique" and name in m.names]
    priced = prices.find_uniques(s.db, s.league, name)
    # The plain version has the shortest id; Runeforged ones are longer.
    item_id = matches[0].item_id if matches else min((row["item_id"] for row in priced), key=len, default=None)
    base_name = (item_id or "").removeprefix(name).strip()
    base = next((b for b in s.bases if b.name == base_name), None)
    return {
        "name": name, "kind": "unique", "required": base.required if base else None, "too_high": s.too_high(base), "image": _image(s, name), "trade": _trade(s, "unique", name), "class": base.item_class if base else "", "base": base_name, "level": level,
        "drop_level": None, "rank": None, "rolls": [], "reasons": [_reason(m) for m in matches],
        "price": _price({row["item_id"]: row for row in priced}, item_id),
        "filter": _verdicts(s, base, level, ("Unique",)) if base else None,
    }


def _reason(match: finder.Match) -> dict:
    return {"job": match.job.name, "text": match.text, "because": match.want.because, "via": match.via}
