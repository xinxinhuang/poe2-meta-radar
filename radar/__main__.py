"""Command line: python -m radar <command>"""

import argparse
import os
import socket
import sys
import traceback
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import db as database
from . import alerts, backup, builds, facts, finder, jobs, levels, minifilter, neversink, pastleagues, patches, prices, scheduler, trade, view
from .collector import Collector
from .paths import ANNOUNCED_FILE, BUILDS_DIR, DATA_DIR, DB_FILE, DRAFTS_DIR, SOURCES_FILE
from .sources import load_sources


def show_sources(args) -> None:
    sources = load_sources(SOURCES_FILE)
    for name, source in sorted(sources.sources.items(), key=lambda item: item[1].status):
        waiting = source.needs_contact and not sources.collector.contact
        print(f"{source.status.value:<10} {name}{'   (waiting for a contact)' if waiting else ''}")


def update_facts(args) -> None:
    db = database.connect(DB_FILE)
    with Collector(load_sources(SOURCES_FILE), db, DATA_DIR / "raw") as collector:
        version, imported = facts.update(collector, db)
        trade.update(collector, db, version)
    print(f"Imported game version {version}" if imported else f"Already up to date: {version}")


def show_base(args) -> None:
    db = database.connect(DB_FILE)
    version = database.current_version(db)
    if version is None:
        sys.exit("No game data yet. Run: python -m radar update-facts")
    found = facts.find_bases(db, version, args.name)
    if not found:
        sys.exit(f"No base matches {args.name!r} in game version {version}")
    if len({row["name"] for row in found}) > 1:
        print(f"{len(found)} bases match {args.name!r}:")
        for row in found:
            print(f"  {row['name']}  ({row['item_class']}, level {row['drop_level']})")
        return
    for row in found:
        print_base(facts.describe_base(db, version, row["id"]))


def print_base(base: facts.BaseRecord) -> None:
    print(f"\n{base.name}  |  {base.item_class}  |  drops from level {base.drop_level}  |  game {base.version}")
    print("Built in: " + ("; ".join(base.built_in) if base.built_in else "nothing"))
    for generation, title in (("prefix", "PREFIXES"), ("suffix", "SUFFIXES")):
        print(f"\n  {title:<9} top tier")
        for tier in (t for t in base.top_tiers if t.generation == generation):
            print(f"  ilvl {tier.item_level:>3}  {tier.text.replace(chr(10), ' / ')}")


def open_facts():
    db = database.connect(DB_FILE)
    version = database.current_version(db)
    if version is None:
        sys.exit("No game data yet. Run: python -m radar update-facts")
    return db, version


def open_build(name: str) -> builds.Build:
    file = next((f for f in BUILDS_DIR.glob("*.yaml") if f.stem == name.lower()), None)
    if file is None:
        sys.exit("Builds: " + (", ".join(sorted(f.stem for f in BUILDS_DIR.glob("*.yaml"))) or "none yet"))
    return builds.load(file)


def open_filter(db, level: int) -> view.Filter | None:
    saved = neversink.current(db, load_sources(SOURCES_FILE), DATA_DIR / "raw")
    if saved is None:
        print("No loot filter found, so nothing is compared with one. Run: python -m radar run")
        return None
    print(f"Compared with {saved[1]}, for a plain item of level {level} from an area of the same level.")
    return saved


def names(found: list[str], most: int = 8) -> str:
    return ", ".join(found[:most]) + (f" and {len(found) - most} more" if len(found) > most else "")


def show_finds(args) -> None:
    db, version = open_facts()
    build = open_build(args.name)
    bases = finder.droppable_bases(db, version)
    by_name = {base.name: base for base in bases}
    print(f"{build.name}  |  game {version}  |  searched {len(bases)} bases, their modifiers and all priced uniques")
    loot_filter = open_filter(db, args.level)
    rules = loot_filter[0] if loot_filter else None
    job_shown = want_shown = kind_shown = None
    titles = {"built-in": "Built into bases", "unique": "Uniques", "modifier": "Can roll on", "strongest": "Bases"}
    found = finder.find(db, version, build, bases)
    for match in found:
        if match.job is not job_shown:
            job_shown = match.job
            print(f"\n{match.job.name.upper()}")
        if match.want is not want_shown:
            want_shown, kind_shown = match.want, None
            print(f"\n  {match.want.name}. {match.want.because}")
        if match.kind != kind_shown:
            kind_shown = match.kind
            print(f"    {titles[match.kind]}")
        level = f"  (item level {match.item_level}+)" if match.item_level > 1 else ""
        print(f"      * {names(match.names, len(match.names) if args.all else 8)}: {match.text}{level}")
        if match.via:
            print(f"          because that skill says \"{match.via}\"")
        if rules and match.kind == "unique":
            base = by_name.get(match.item_id.removeprefix(match.names[0]).strip())
            if base:
                print(f"          Filter: {neversink.describe(rules, [base], args.level, ('Unique',))}  ({base.name})")
        elif rules and match.bases:
            print(f"          Filter: {neversink.describe(rules, match.bases, args.level)}")
    empty = [want.name for job in build.jobs for want in job.wants if not any(m.want is want for m in found)]
    if empty:
        print(f"\nNOTHING FOUND for {names(empty)}. The game's wording may have changed.")


def show_drop(args) -> None:
    """The other direction: an item dropped, so what is it good for?"""
    db, version = open_facts()
    league, loot_filter = load_sources(SOURCES_FILE).league.name, open_filter(db, args.level)
    for file in sorted(BUILDS_DIR.glob("*.yaml")):
        subject = view.prepare(db, version, league, builds.load(file), loot_filter)
        matching = view.suggestions(subject, args.name)
        if not matching:
            sys.exit(f"No gear base or unique matches {args.name!r} in game version {version}")
        if len(matching) > 1:
            sys.exit(f"{len(matching)} names match {args.name!r}: {names(matching, 25)}")
        print_drop(view.drop(subject, matching[0], args.level), subject)


def make_filter(args) -> None:
    """Writes a copy of the player's own filter with the build's rules on top."""
    db, version = open_facts()
    build = open_build(args.name)
    if not build.filter:
        sys.exit(f"{build.name} has no filter rules in its build file.")
    original = neversink.chosen(neversink.game_folders())
    if original is None:
        sys.exit("No loot filter is selected in the game. Choose yours in Options, then run this again.")
    file = minifilter.file_for(build, original.folder)
    player = levels.Player(args.mine, args.ahead) if args.mine else minifilter.saved_player(file)
    made = minifilter.blocks(db, build, finder.droppable_bases(db, version), player)
    minifilter.write(file, minifilter.compose(made, build, player, original))
    rules, label = neversink.own_filter(neversink.game_folders())
    print(f"{build.name}  |  game {version}  |  " + (f"level {player.level}, looking {player.ahead} ahead" if player else "all levels"))
    print(f"Copied from {label}. Below, what that filter does with plain drops at item level 82.")
    for block in made:
        print(f"\n  * {block.rule.name}: {names(list(dict.fromkeys(base.name for base in block.bases))) or 'left out, all need a higher level'}")
        print(f"      {block.rule.because}")
        if block.bases and not block.rule.tier:
            print(f"      Your filter: {neversink.describe(rules, block.bases, 82, block.rule.rarity)}")
    print(f"\nWritten: {file}\nIn the game: Options, then choose \"{file.stem}\" as the item filter. "
          "Already chosen? Press reload there.\nRun this again when your level or your own filter changes.")


def print_drop(drop: dict, subject: view.Subject) -> None:
    unique = drop["kind"] == "unique"
    print(f"\n{drop['name']}  |  {'unique' if unique else drop['class']}  |  item level {drop['level']}  |  for {subject.build.name}")
    if drop["drop_level"] and drop["level"] < drop["drop_level"]:
        print(f"  Note: this base only drops from level {drop['drop_level']}.")
    if drop["rank"]:
        print(f"  Base physical damage per second: number {drop['rank'][0]} of {drop['rank'][1]}")
    print("  Already on it" if drop["reasons"] else "  Nothing on it that this build searches for.")
    for reason in drop["reasons"]:
        print(f"    * {reason['job']}: {reason['text']}\n        {reason['because']}")
    if not unique:
        print("  Could roll at this level" if drop["rolls"] else "  No modifier this build wants can roll at this level.")
    for roll in drop["rolls"]:
        better = f"a better tier needs item level {roll['top']}" if roll["top"] > roll["level"] else "best tier"
        print(f"    * {roll['job']}: {roll['text']}  ({better})")
    if drop["price"]:
        print(f"  Price: {drop['price']['divine']:,.3g} Divine  [poe.ninja, {drop['price']['listed'] or 0:,} listed]")
    if drop["filter"]:
        labels = ["unique"] if unique else ["white", "magic", "rare"]
        print("  Filter: " + "; ".join(f"{label} {state}" for label, state in zip(labels, drop["filter"])))


def show_proof(findings: list[builds.Finding], untested: str | None) -> None:
    for finding in findings:
        if finding.state == "found":
            print(f"      source  {finding.name}: \"{finding.quote()}\"  [{finding.source}]")
        else:
            print(f"      REVIEW  {finding.evidence.kind} {finding.evidence.id}: {finding.state}")
    if untested:
        print(f"      UNTESTED  {untested}")


def show_build(args) -> None:
    db, version = open_facts()
    report = builds.review(db, version, open_build(args.name))
    build = report.build
    print(f"{build.name}  |  {build.character}  |  game {version}\n{build.summary}")
    job_shown = None
    for job, option, findings in report.findings:
        if job is not job_shown:
            job_shown = job
            print(f"\n{job.name.upper()}\n{job.why}")
        print(f"\n  * {option.name}: {option.gives}")
        for need in option.needs:
            print(f"      needs   {need}")
        for page in option.seen_in:
            print(f"      seen in {page.name}: {page.url}")
        show_proof(findings, option.untested)
    if build.routes:
        print("\nROUTES")
    for route, findings in report.routes:
        print(f"\n  * {route.name}: {route.gives}")
        for step in route.steps:
            print(f"      uses    {step.option}: {step.does}")
        for need in route.needs:
            print(f"      needs   {need}")
        for cost in route.costs:
            print(f"      costs   {cost}")
        show_proof(findings, route.untested)
    if build.ascendancies:
        print(f"\nASCENDANCIES, by how many of {build.survey.listed} published builds use them ({build.survey.name}, {build.survey.read})")
    for ascendancy in sorted(build.ascendancies, key=lambda a: -a.builds):
        path = [f"{point.name} ({point.cost})" for point in ascendancy.points if not point.skip]
        print(f"\n  * {ascendancy.name} ({ascendancy.of}), {ascendancy.builds} builds. {ascendancy.fits}\n      path    {', '.join(path)}")
        for owner, thing, findings in report.ascendancies:
            if owner is ascendancy:
                print(f"    {'point' if isinstance(thing, builds.Point) else '  choice'} {thing.name}: {thing.gives}")
                if thing.told_by:
                    print(f"      told by {thing.told_by}")
                show_proof(findings, thing.untested)
    if build.passives:
        print("\nPASSIVE TREE, from " + view.list_names(f"{tree.name} (level {tree.level})" for tree in build.passives.trees))
    for passive, findings in report.passives:
        print(f"\n  * {passive.name}: {passive.gives}")
        if passive is build.passives.amulet:
            print(f"      instill {', '.join(passive.emotions)} ({passive.recipe.url})")
        if passive.told_by:
            print(f"      told by {passive.told_by}")
        show_proof(findings, passive.untested)
    if build.questions:
        print("\nSTILL OPEN")
        for question in build.questions:
            print(f"  ? {question}")
    print("\n" + report.summary)
    for problem in report.problems:
        print(f"  - {problem}")
    if report.problems or report.unreviewed:
        sys.exit(1)


def find_playing(words: str):
    """The build the characters here play that has this address, or these words in its name."""

    from . import basic, packet, web      # the web pages know which builds there are

    with closing(database.connect(DB_FILE)) as db:
        known = web.known_builds(db)
        playing = {one.address: one for one in (side.playing(known.nothing) for side in known.saved) if one.skill}
        found = [one for one in playing.values() if one.address == words] or [
            one for one in playing.values() if all(word in f"{one.skill_name} {one.where}".lower() for word in words.lower().split())]
        if len(found) != 1:
            sys.exit(f"{len(found) or 'No'} builds here match {words!r}. The characters here play:\n" + "\n".join(f"  {one.address}  {one.skill_name} on {one.where}" for one in playing.values()))
        one = found[0]
        if known.file_for(one):
            sys.exit(f"{one.skill_name} on {one.where} has a full page, so it needs no draft.")
        collected = packet.collect(known.nothing, one, basic.group(known.nothing, one, known.saved, "")[0])
        return collected, packet.write(known.nothing, collected)


def write_packet(args) -> None:
    collected, text = find_playing(" ".join(args.build))
    DRAFTS_DIR.mkdir(parents=True, exist_ok=True)
    file = DRAFTS_DIR / f"{collected.one.address}.packet.md"
    file.write_text(text, encoding="utf-8")
    print(f"{file}\n{collected.one.skill_name} on {collected.one.where}: {len(collected.people)} {'character' if len(collected.people) == 1 else 'characters'}, {len(text):,} letters")


def check_draft(args) -> None:
    from . import drafts

    collected, _ = find_playing(args.build)
    try:
        draft = drafts.read(Path(args.file).read_text(encoding="utf-8"))
        faults = drafts.check(draft, collected)
        for fault in faults:
            print(f"{fault.claim}{f' ({fault.name})' if fault.name else ''}: {fault.says}{'' if fault.drops else '  (mend it)' if fault.claim == 'shape' else '  (mend it, or it is shown as untested)'}")
        print(f"{len(drafts.claims(draft, collected))} claims, {len(faults)} {'problem' if len(faults) == 1 else 'problems'}")
        if not args.keep:
            return
        held = drafts.load(DRAFTS_DIR, collected.one.address)
        if held and held.marks and not args.replace:
            sys.exit(f"The draft kept here has {len(held.marks)} claims marked by a person. Add --replace to write over them.")
        kept = drafts.keep(DRAFTS_DIR, draft, collected, args.by, datetime.now().astimezone())
        print(f"Kept, with {kept.dropped} dropped and {len(kept.sheet)} to mark: http://localhost:8810/?build={kept.address}")
    except drafts.DraftInvalid as error:
        sys.exit(f"The draft cannot be used:\n{error}")


def local(seconds: int) -> str:
    return datetime.fromtimestamp(seconds).strftime("%d %b %H:%M")


def run_all(args) -> None:
    sources, db = load_sources(SOURCES_FILE), database.connect(DB_FILE)
    with Collector(sources, db, DATA_DIR / "raw") as collector:
        ok, lines = jobs.run_all(collector, db, sources, lambda: datetime.now().astimezone())
    db.close()
    print("\n".join(lines))
    if not ok:
        sys.exit(1)


def import_past(args) -> None:
    with closing(database.connect(DB_FILE)) as db:
        print("\n".join(pastleagues.import_files(db, DATA_DIR / "raw" / "poe2scout")))


def show_alerts(args) -> None:
    """Check the prices we hold, without asking any site, and list what has not been judged yet."""
    league, known = load_sources(SOURCES_FILE).league, patches.announced(ANNOUNCED_FILE)
    with closing(database.connect(DB_FILE)) as db:
        print(alerts.update(db, league, known))
        for one in alerts.page(db, league, known)["alerts"]:
            if not one["done"]:
                print(f"  {one['kind']:9} {one['call'] or '-':4} {one['name']} ({one['base']}): {one['was']['divine']:.3g} Divine, {one['was']['listings']} listed, raised {local(one['raised_at'])}")


def make_backup(args) -> None:
    target = backup.create(DB_FILE, backup.directory(), datetime.now().astimezone())
    print(f"Backed up to {target}")


def show_status(args) -> None:
    league, db = load_sources(SOURCES_FILE).league, database.connect(DB_FILE)
    missing = prices.missing_hours(db, league, datetime.now().astimezone())
    gaps = prices.exchange_gaps(db, league.name)
    held = db.execute(
        "SELECT count(*), max(hour) FROM exchange_hours WHERE league = ? AND markets > 0", (league.name,)
    ).fetchone()
    newest = local(held[1]) if held[1] else "none"
    print(f"Exchange hours with trades: {held[0]}, newest {newest}; missing: {len(missing)}; unavailable: {len(gaps)}")
    for gap in gaps[-5:]:
        print(f"  unavailable hour {local(gap['hour'])}: {gap['reason']}")
    for run in db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 5"):
        print(f"\n{run['started_at']}  {'OK' if run['ok'] else 'PROBLEM'}")
        print("  " + run["summary"].replace("\n", "\n  "))


def show_price(args) -> None:
    league, db = load_sources(SOURCES_FILE).league.name, database.connect(DB_FILE)
    version = database.current_version(db)
    items = prices.find_exchange_items(db, version, args.name) if version else []
    uniques = prices.find_uniques(db, league, args.name)
    if not db.execute("SELECT 1 FROM exchange_hours UNION ALL SELECT 1 FROM unique_snapshots LIMIT 1").fetchone():
        sys.exit("No prices collected yet. Run: python -m radar status")
    if not items and not uniques:
        sys.exit(f"No price known for {args.name!r}. Rare items and white bases have no automatic price source.")
    for item in items[:25]:
        history = prices.exchange_history(db, league, item["id"])
        if not history:
            print(f"{item['name']}: no trades for a main currency")
            continue
        price = history[-1]
        earlier = next((p for p in reversed(history) if p.time <= price.time - 24 * prices.HOUR), None)
        change = f" ({price.exalted / earlier.exalted - 1:+.0%} since {local(earlier.time)})" if earlier else ""
        print(f"{item['name']}: {price.exalted:,.4g} Exalted{change}"
              f"  [GGG exchange, hour from {local(price.time)}, {price.amount:,} traded]")
    for line in uniques[:25]:
        checked = datetime.fromisoformat(line["last_checked_at"])
        variant = line["item_id"].removeprefix(line["name"]).strip()
        print(f"{line['name']} ({variant}): {line['divine'] * line['exalted_per_divine']:,.4g} Exalted"
              f" = {line['divine']:,.3g} Divine"
              f"  [poe.ninja, checked {checked:%d %b %H:%M}, {line['listings'] or 0:,} listed]")
    if max(len(items), len(uniques)) > 25:
        print("More matches exist; use a longer name.")


def serve(args) -> None:
    import threading
    import webbrowser

    import httpx
    import uvicorn

    address = f"http://localhost:{args.port}"
    with socket.socket() as probe:
        probe.settimeout(1)
        taken = probe.connect_ex(("127.0.0.1", args.port)) == 0
    if taken:
        try:
            probe_resp = httpx.get(f"{address}/app.js", timeout=5, follow_redirects=False)
            ours = "/api/build" in probe_resp.text or (probe_resp.status_code == 303 and probe_resp.headers.get("location", "").startswith("/login"))
        except httpx.HTTPError:
            ours = False
        if not ours:
            sys.exit(f"Another program is using port {args.port}. Try: radar web --port {args.port + 1}")
        print(f"Already running at {address}")
        if args.open:
            webbrowser.open(address)
        return
    if args.password:
        os.environ["POE2_RADAR_PASSWORD"] = args.password
    if os.environ.get("POE2_RADAR_PASSWORD"):
        print(f"Running at {address} (password protected). Press Ctrl+C to stop.", flush=True)
    else:
        print(f"Running at {address}. Press Ctrl+C to stop.", flush=True)
    if args.open:
        threading.Timer(1, webbrowser.open, [address]).start()
    uvicorn.Server(uvicorn.Config("radar.web:app", port=args.port, log_level="warning")).run(sockets=_listen(args.port))


def _listen(port: int) -> list[socket.socket]:
    """This PC only, on both of its own addresses. Windows tries "localhost" as ::1 first and waits about two seconds
    before falling back to 127.0.0.1, which the extension and any script that says localhost paid on every request."""
    found = []
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            one = socket.socket(family, socket.SOCK_STREAM)
        except OSError:
            continue
        try:
            if family == socket.AF_INET6:
                one.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            one.bind((host, port))
        except OSError:
            one.close()
            if family == socket.AF_INET:
                raise
            continue
        one.set_inheritable(True)
        found.append(one)
    return found


def scheduled_tick() -> None:
    """Entry point for Windows Task Scheduler: start a run only when a slot is due."""
    DATA_DIR.mkdir(exist_ok=True)
    try:
        sources = load_sources(SOURCES_FILE)
        db = database.connect(DB_FILE)
        try:
            due = scheduler.claim(db, datetime.now().astimezone(), sources.schedule)
        finally:
            db.close()
    except Exception:
        with (DATA_DIR / "run.log").open("a", encoding="utf-8", buffering=1) as log:
            print(f"\n== {datetime.now():%Y-%m-%d %H:%M}  schedule check failed", file=log)
            traceback.print_exc(file=log)
        raise

    if not due.run:
        return

    with (DATA_DIR / "run.log").open("a", encoding="utf-8", buffering=1) as log:
        sys.stdout = sys.stderr = log
        print(f"\n== {datetime.now():%Y-%m-%d %H:%M}  ({due.reason})")
        code = 0
        try:
            run_all(None)
        except SystemExit as stopped:
            code = stopped.code if isinstance(stopped.code, int) else 1
        except Exception:
            traceback.print_exc()
            code = 1
        try:
            made = backup.daily(DB_FILE, backup.directory(), datetime.now().astimezone())
            print(f"backup: {made}" if made else "backup: today's copy already exists")
        except Exception as error:
            print(f"backup: FAILED - {error}")
        if code:
            sys.exit(code)


def main() -> None:
    if sys.argv[1:] == ["scheduled-tick"]:
        return scheduled_tick()
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="radar")
    commands = parser.add_subparsers(required=True)
    commands.add_parser("sources", help="show which sources are allowed").set_defaults(run=show_sources)
    commands.add_parser("update-facts", help="import game data if there is a new version").set_defaults(run=update_facts)
    commands.add_parser("run", help="collect everything now").set_defaults(run=run_all)
    commands.add_parser("status", help="show recent runs and any price gaps").set_defaults(run=show_status)
    commands.add_parser("backup", help="make today's copy of the database").set_defaults(run=make_backup)
    commands.add_parser("import-past-leagues", help="read the files of earlier leagues in data/raw/poe2scout").set_defaults(run=import_past)
    commands.add_parser("alerts", help="check the prices we hold for anything about to move").set_defaults(run=show_alerts)
    price = commands.add_parser("price", help="look up a price")
    price.add_argument("name")
    price.set_defaults(run=show_price)
    web = commands.add_parser("web", help="open the build and price pages")
    web.add_argument("--port", type=int, default=8810)
    web.add_argument("--no-open", dest="open", action="store_false", help="do not open a browser")
    web.add_argument("--password", default="", help="host/owner password; visitors register their own accounts (or set POE2_RADAR_PASSWORD)")
    web.set_defaults(run=serve)
    build = commands.add_parser("build", help="show how a build works and check its sources")
    build.add_argument("name", nargs="?", default="")
    build.set_defaults(run=show_build)
    packed = commands.add_parser("packet", help="write down everything an AI may read to explain a build")
    packed.add_argument("build", nargs="+", help="its address, or words from its name such as: sunder titan")
    packed.set_defaults(run=write_packet)
    draft = commands.add_parser("draft", help="check a page that an AI wrote from a packet, and keep it")
    draft.add_argument("build")
    draft.add_argument("file")
    draft.add_argument("--keep", action="store_true", help="drop the claims that failed and show the rest on the build's page")
    draft.add_argument("--by", default="an AI", metavar="MODEL", help="which model wrote it")
    draft.add_argument("--replace", action="store_true", help="with --keep: also over a draft that a person has marked")
    draft.set_defaults(run=check_draft)
    find = commands.add_parser("find", help="search all items for what a build needs")
    find.add_argument("name", nargs="?", default="")
    find.add_argument("--level", type=int, default=82, help="item level to compare with your loot filter")
    find.add_argument("--all", action="store_true", help="list every base instead of the first 8")
    find.set_defaults(run=show_finds)
    drop = commands.add_parser("drop", help="an item dropped: what is it good for?")
    drop.add_argument("name")
    drop.add_argument("--level", type=int, default=82, help="its item level")
    drop.set_defaults(run=show_drop)
    mini = commands.add_parser("filter", help="copy your loot filter and put a build's rules on top")
    mini.add_argument("name", nargs="?", default="")
    mini.add_argument("--mine", type=int, choices=range(1, 101), metavar="LEVEL", help="your level; left out, the last one is used again")
    mini.add_argument("--ahead", type=int, choices=range(0, 21), metavar="LEVELS", default=2, help="with --mine: also accept items this many levels above yours")
    mini.set_defaults(run=make_filter)
    base = commands.add_parser("base", help="look up an item base")
    base.add_argument("name")
    base.set_defaults(run=show_base)
    args = parser.parse_args()
    try:
        args.run(args)
    except jobs.EXPECTED as error:
        sys.exit(f"Stopped: {error}")


if __name__ == "__main__":
    main()
