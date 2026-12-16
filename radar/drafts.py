"""Pages an AI wrote from a packet. Every claim is checked before it is kept, and again each time the page is shown. The checks catch an
invented quote, number or item. They cannot catch a wrong conclusion from a right quote, so a person marks ten claims of each draft."""

import hashlib
import json
import random
import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, ValidationError, model_validator

from . import art, builds, catalog, packet, view
from .builds import Claim, Evidence, Strict, Text
from .character import Side

SHEET = 10                         # claims of a draft for a person to mark
NEEDED = 0.9                       # how many of them must be right
DRAFTS_NEEDED = 3                  # one good page could be luck
Mark = Literal["right", "wrong", "unsure"]


class DraftInvalid(Exception):
    """The draft is not in the shape the packet asks for."""


class State(Strict):
    keyword: str | None = None
    about: str = ""
    picture: str | None = None

    @model_validator(mode="after")
    def says_what_it_is(self):
        if bool(self.keyword) == bool(self.about):
            raise ValueError("give either keyword or about")
        return self


class Option(Claim):
    needs: list[str] = Field(min_length=1)
    evidence: list[Evidence] = Field(min_length=1)
    untested: str | None = None


class Job(Strict):
    id: str = Text
    name: str = Text
    why: str = Text
    story: str = Text
    picture: str | None = None
    uses: list[str] = Field(default_factory=list)
    makes: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(min_length=1)
    untested: str | None = None
    options: list[Option] = Field(min_length=1)


class Route(Claim):
    steps: list[builds.RouteStep] = Field(min_length=2)
    needs: list[str] = Field(min_length=1)
    costs: list[str] = Field(min_length=1)
    evidence: list[Evidence] = Field(min_length=1)
    untested: str | None = None


class Reason(Strict):
    """Why a passive or an ascendancy point is there. What it does is shown in the game's own words."""
    passive: str = Text
    because: str = Text
    evidence: list[Evidence] = Field(min_length=1)
    untested: str | None = None


class Draft(Strict):
    summary: str = Text
    states: dict[str, State] = Field(default_factory=dict)
    jobs: list[Job] = Field(min_length=1)
    routes: list[Route] = Field(default_factory=list)
    points: list[Reason] = Field(default_factory=list)
    passives: list[Reason] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)


def read(text: str) -> Draft:
    """Every mistake in its shape at once, so one round of corrections can mend them all."""
    text = re.sub(r"\A.*?```ya?ml\n(.*?)```.*\Z", r"\1", text, flags=re.DOTALL)
    try:
        return Draft.model_validate(yaml.safe_load(text))
    except yaml.YAMLError as error:
        raise DraftInvalid(f"Not valid YAML: {error}") from error
    except ValidationError as error:
        raise DraftInvalid("\n".join(f"{' > '.join(map(str, one['loc'])) or 'top level'}: {one['msg']}" for one in error.errors())) from error


# --- The claims in a draft, and what is wrong with them ---

@dataclass
class Said:
    """One claim, wherever it stands in the draft."""
    id: str                        # its place, such as "way 2.1"
    kind: str                      # what the page calls it
    name: str
    thing: Job | Option | Route | Reason
    texts: list[str]               # every sentence of it

    @property
    def quotes(self) -> list[str]:
        return [evidence.says for evidence in self.thing.evidence]


def claims(draft: Draft, known: packet.Packet) -> list[Said]:
    def named(reason: Reason) -> str:
        found = known.things.get(("passive", reason.passive))
        return found.name if found else reason.passive

    out = []
    for at, job in enumerate(draft.jobs, 1):
        out.append(Said(f"step {at}", f"Step {at}", job.name, job, [job.name, job.why]))
        out += [Said(f"way {at}.{place}", f"A way to: {job.name.lower()}", way.name, way, [way.name, way.gives, *way.needs]) for place, way in enumerate(job.options, 1)]
    out += [Said(f"route {at}", "Setup", route.name, route, [route.name, route.gives, *route.needs, *route.costs, *(step.does for step in route.steps)]) for at, route in enumerate(draft.routes, 1)]
    out += [Said(f"point {at}", "Ascendancy point", named(point), point, [point.because]) for at, point in enumerate(draft.points, 1)]
    out += [Said(f"passive {at}", "Passive", named(passive), passive, [passive.because]) for at, passive in enumerate(draft.passives, 1)]
    return out


NUMBER = re.compile(r"\d+(?:\.\d+)?")
NAMED = re.compile(r"\b(player|weapon set) (\d+)\b", re.IGNORECASE)      # these numbers are names
COUNTED = re.compile(r"\b(most|many|all|every|few|some|half of the|\d+|two|three|four|five) (of the )?(players|characters|people|creators|builds)\b|\b\d+ (of|out of) \d+\b", re.IGNORECASE)
ADVICE = re.compile(r"\b(you should|should (take|use|get|pick|buy)|recommend\w*|the best|must-have|must have|optimal|worth (taking|getting|buying|using)|better than)\b"
                    r"|(^|[.;:!?] )(take|use|pick|choose|get|buy|add|swap|equip|prefer|avoid) ", re.IGNORECASE)


@dataclass
class Fault:
    claim: str                     # its id, or the field of the draft
    name: str
    says: str
    drops: bool                    # else it is only shown as untested


def finding(known: packet.Packet, evidence: Evidence) -> builds.Finding:
    thing = known.things.get((evidence.kind, evidence.id))
    if thing is None:
        return builds.Finding(evidence, "missing", evidence.id, "", "")
    wanted = builds.words_pattern(evidence.says)
    line = next((line for line in [*thing.lines, *thing.facts] if wanted.search(line)), None)
    source = f"player {found.group(1)}'s own" if line in thing.facts and (found := re.match(r"Player (\d+)", line)) else thing.source
    return builds.Finding(evidence, "found" if line else "changed", thing.name, line or "", source)


def _wording(known: packet.Packet, text: str) -> list[str]:
    """What no text may say, whatever its evidence."""
    out = []
    if found := COUNTED.search(text):
        out.append(f"it counts players (\"{found.group().strip()}\"), which is for the app to do")
    if known.sure != "enough" and (found := ADVICE.search(text)):
        out.append(f"it gives advice (\"{found.group().strip(' .;:!?')}\"), with too few characters for that")
    for what, number in NAMED.findall(text):
        if not 1 <= int(number) <= (len(known.people) if what.lower() == "player" else 3):
            out.append(f"there is no {what.lower()} {number}")
    if name := next((side.name for side in known.people if side and len(side.name) > 2 and re.search(rf"\b{re.escape(side.name)}\b", text, re.IGNORECASE)), None):
        out.append(f"it names {name}, whose name is not in the packet")
    return out


def _numbers(text: str) -> set[str]:
    return set(NUMBER.findall(NAMED.sub("", text)))


def has_it(known: packet.Packet, evidence: list[Evidence]) -> set[str] | None:
    """The characters that have everything a claim points at, the way it says they have it. None when it only points at the glossary."""
    owners = []
    for one in evidence:
        thing = known.things.get((one.kind, one.id))
        if thing is None or one.kind == "keyword":
            continue
        if any(builds.words_pattern(one.says).search(line) for line in thing.lines):
            owners.append(thing.who)
        else:      # "Player 1 has it on Sunder" holds for player 2 when the same can be said of them
            owners.append({side.id for at, side in enumerate(known.people, 1) if side and any(
                fact.startswith(f"Player {at} ") and builds.words_pattern(re.sub(r"\bplayer \d+", f"Player {at}", one.says, flags=re.IGNORECASE)).search(fact) for fact in thing.facts)})
    return set.intersection(*owners) if owners else None


def check(draft: Draft, known: packet.Packet) -> list[Fault]:
    faults = []
    for one in claims(draft, known):
        def fault(says: str, drops: bool = True) -> None:
            faults.append(Fault(one.id, one.name, says, drops))

        for evidence in one.thing.evidence:
            found = finding(known, evidence)
            if found.state == "missing":
                fault(f"the packet has no {evidence.kind} {evidence.id}")
            elif found.state == "changed":
                fault(f"{evidence.kind} {evidence.id} does not say \"{evidence.says}\"")
        for says in dict.fromkeys(says for text in one.texts for says in _wording(known, text)):
            fault(says)
        if one.id.startswith(("point", "passive")):
            thing = known.things.get(("passive", one.thing.passive))
            if thing is None or packet.is_point(thing) != one.id.startswith("point"):
                fault(f"no character here took {one.thing.passive} as {'an ascendancy point' if one.id.startswith('point') else 'a keystone or notable'}")
        if not one.thing.untested:
            quoted = {number for quote in one.quotes for number in NUMBER.findall(quote)}
            if strange := sorted({number for text in one.texts for number in _numbers(text)} - quoted):
                fault(f"{', '.join(strange)} {'is' if len(strange) == 1 else 'are'} in none of its quotes", drops=False)
            if has_it(known, one.thing.evidence) == set():
                fault("no character here has all of this together", drops=False)

    prose = [("summary", draft.summary), *(("question", text) for text in draft.questions), *((f"state {name}", state.about) for name, state in draft.states.items()),
             *((f"story of step {at}", job.story) for at, job in enumerate(draft.jobs, 1)), *((f"untested of {one.id}", one.thing.untested or "") for one in claims(draft, known))]
    for where, text in prose:
        says = _wording(known, text) + ([f"it has a number ({', '.join(sorted(_numbers(text)))}) and no quote"] if _numbers(text) and not where.startswith("untested") else [])
        faults += [Fault(where, "", one, where != "summary" and not where.startswith("story")) for one in says]
    for name, state in draft.states.items():
        if state.keyword and ("keyword", state.keyword) not in known.things:
            faults.append(Fault(f"state {name}", "", f"the packet has no keyword {state.keyword}", True))
    faults += [Fault("shape", "", one, False) for one in _shape(draft)]
    return faults


def _shape(draft: Draft) -> list[str]:
    """What the page needs to link the steps."""
    out, made, used = [], {name for job in draft.jobs for name in job.makes}, {name for job in draft.jobs for name in job.uses}
    if unknown := (made | used) - set(draft.states):
        out.append(f"not listed under states: {', '.join(sorted(unknown))}")
    if orphans := used - made:
        out.append(f"no step makes: {', '.join(sorted(orphans))}")
    out += [f"step {job.name} makes more than one state" for job in draft.jobs if len(job.makes) > 1]      # the map has room for one
    if len({job.id for job in draft.jobs}) < len(draft.jobs):
        out.append("two steps share an id")
    parts = [text for owner in [*draft.routes, *(way for job in draft.jobs for way in job.options)] for text in [*owner.needs, *getattr(owner, "costs", [])]]
    out += [f"\"{text}\" looks like the rest of a sentence that a comma cut in two. Put the whole text in quotes" for text in parts if text[0].islower()]
    known = {(job.id, way.name) for job in draft.jobs for way in job.options}
    return out + [f"setup {route.name}: step {step.job} has no option named {step.option}" for route in draft.routes for step in route.steps if (step.job, step.option) not in known]


def settle(draft: Draft, known: packet.Packet) -> tuple[Draft, int]:
    """What is left once every claim that failed is dropped or marked as untested, and how many were dropped. What was built on a dropped claim goes too."""
    faults = check(draft, known)
    dropped = {fault.claim for fault in faults if fault.drops}
    doubts = {fault.claim: fault.says for fault in faults if not fault.drops}
    if unfit := [fault for fault in faults if fault.claim == "summary" or fault.claim.startswith("story")]:
        raise DraftInvalid("\n".join(f"{fault.claim}: {fault.says}" for fault in unfit))
    gone = 0

    def keep(id: str, thing):
        nonlocal gone
        if id in dropped or f"untested of {id}" in dropped:
            gone += 1
            return None
        return thing.model_copy(update={"untested": f"The app could not confirm this: {doubts[id]}."}) if id in doubts else thing

    jobs = []
    for at, job in enumerate(draft.jobs, 1):
        ways = [kept for place, way in enumerate(job.options, 1) if (kept := keep(f"way {at}.{place}", way))]
        if (step := keep(f"step {at}", job)) and ways:
            jobs.append(step.model_copy(update={"options": ways}))
        else:
            gone += len(ways) + bool(step)
    if not jobs:
        raise DraftInvalid("No step is left once the claims that failed are dropped.")
    states = {name: state for name, state in draft.states.items() if f"state {name}" not in dropped and any(name in job.makes for job in jobs)}
    jobs = [job.model_copy(update={"uses": [name for name in job.uses if name in states], "makes": [name for name in job.makes if name in states]}) for job in jobs]
    ways = {(job.id, way.name) for job in jobs for way in job.options}
    routes = []
    for at, route in enumerate(draft.routes, 1):
        if kept := keep(f"route {at}", route):
            if all((step.job, step.option) in ways for step in kept.steps):
                routes.append(kept)
            else:
                gone += 1
    return draft.model_copy(update={
        "jobs": jobs, "states": states, "routes": routes, "points": [kept for at, point in enumerate(draft.points, 1) if (kept := keep(f"point {at}", point))],
        "passives": [kept for at, passive in enumerate(draft.passives, 1) if (kept := keep(f"passive {at}", passive))],
        "questions": [text for text in draft.questions if not _wording(known, text) and not _numbers(text)]}), gone


# --- Keeping them: one file for each build, in the data folder, which is not in Git ---

@dataclass
class Kept:
    address: str
    by: str                        # the model that wrote it
    rules: str                     # which rules it was given
    made_at: str
    version: str
    people: list[dict]             # player 1 first: the character's id, and what it was like then
    dropped: int
    draft: Draft
    sheet: list[str]               # the claims a person marks, picked when it was kept
    marks: dict[str, str]


def _file(folder: Path, address: str) -> Path:
    if not re.fullmatch(r"[\w-]{1,120}", address):
        raise KeyError(address)
    return folder / f"{address}.json"


def _likeness(side: Side) -> str:
    """Changes when the character does, so the page can say that its draft is about an earlier one."""
    one = side.character
    had = [one.level, sorted(one.passives), [[skill.id, *(gem.id for gem in skill.supports)] for skill in one.skills], [[slot, *item.lines] for slot, item in sorted(one.gear.items())]]
    return hashlib.sha256(json.dumps(had).encode()).hexdigest()[:12]


def _write(folder: Path, kept: Kept) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    file = _file(folder, kept.address)
    fresh = file.with_suffix(".new")
    fresh.write_text(json.dumps({**vars(kept), "draft": kept.draft.model_dump(exclude_none=True)}, ensure_ascii=False, indent=1), encoding="utf-8")
    fresh.replace(file)


def keep(folder: Path, draft: Draft, known: packet.Packet, by: str, now: datetime) -> Kept:
    """Drop what failed and save the rest. The claims to mark are picked by chance from the draft itself, so the same draft always has the same ones."""
    draft, dropped = settle(draft, known)
    stated = [one.id for one in claims(draft, known) if not one.thing.untested]
    picked = random.Random(draft.model_dump_json()).sample(stated, min(SHEET, len(stated)))
    kept = Kept(known.one.address, by, packet.rules_mark(), now.isoformat(timespec="seconds"), known.version,
                [{"id": side.id, "was": _likeness(side)} for side in known.people if side], dropped, draft, [id for id in stated if id in picked], {})
    _write(folder, kept)
    return kept


def load(folder: Path, address: str) -> Kept | None:
    try:
        held = json.loads(_file(folder, address).read_text(encoding="utf-8"))
        return Kept(**{**held, "draft": Draft.model_validate(held["draft"])})
    except (KeyError, OSError, ValueError, TypeError):
        return None


def addresses(folder: Path) -> list[str]:
    return sorted(file.stem for file in folder.glob("*.json"))


def remove(folder: Path, address: str) -> None:
    _file(folder, address).unlink(missing_ok=True)


def mark(folder: Path, address: str, claim: str, as_: Mark | None) -> bool:
    kept = load(folder, address)
    if kept is None or claim not in kept.sheet:
        return False
    kept.marks.pop(claim, None)
    if as_:
        kept.marks[claim] = as_
    _write(folder, kept)
    return True


def score(folder: Path) -> dict:
    """How the marked claims of every draft add up. What you cannot tell does not hold up, so it counts as wrong."""
    held = [kept for address in addresses(folder) if (kept := load(folder, address))]
    asked, marks = sum(len(kept.sheet) for kept in held), [one for kept in held for one in kept.marks.values()]
    right = marks.count("right")
    return {"drafts": len(held), "drafts_needed": DRAFTS_NEEDED, "asked": asked, "marked": len(marks), "right": right, "needed": NEEDED,
            "done": len(held) >= DRAFTS_NEEDED and len(marks) == asked, "passed": len(held) >= DRAFTS_NEEDED and len(marks) == asked and right >= NEEDED * asked}


# --- Showing one, laid over the basic page ---

@dataclass
class Laid:
    kept: Kept
    known: packet.Packet
    build: builds.Build            # its steps and setups, in the shape of a build file
    report: builds.Report
    draft: Draft                   # with the characters' names in it
    names: list[str]               # player 1 first

    def find(self, quote: Evidence) -> builds.Finding:
        """A quote as the page shows it, with the characters' names."""
        found = finding(self.known, quote)
        return replace(found, name=_called(found.name, self.names), line=_called(found.line, self.names), source=_called(found.source, self.names),
                       evidence=quote.model_copy(update={"says": _called(quote.says, self.names)}))


def _called(value, names: list[str]):
    """The same text with the characters' names where it says player 1."""
    if isinstance(value, str):
        return re.sub(r"\bplayer (\d+)\b", lambda found: names[int(found.group(1)) - 1] if 0 < int(found.group(1)) <= len(names) else found.group(), value, flags=re.IGNORECASE)
    if isinstance(value, list):
        return [_called(one, names) for one in value]
    if isinstance(value, dict):
        return {_called(key, names): one if key == "evidence" else _called(one, names) for key, one in value.items()}
    return value


def lay(s: view.Subject, one: catalog.Playing, kept: Kept, saved: list[Side]) -> Laid:
    """The quotes are looked up again in what the game and the characters say now."""
    of = {side.id: side for side in saved}
    people = [of.get(person["id"]) for person in kept.people]
    known = packet.collect(s, one, people)
    names = [side.name if side else "a character no longer here" for side in people]
    draft = Draft.model_validate(_called(kept.draft.model_dump(), names))

    def picture(id: str | None) -> str | None:
        found = art.find(s.db, s.version, id) if id else None
        return (found.path if view._url(s, found.path) or not found.gem else found.gem) if found else None

    def shown(evidence: list[Evidence]) -> dict[str, str]:
        """What a claim points at and has art, in its order. A glossary entry has none."""
        things = [thing for one in evidence if one.kind != "keyword" and (thing := known.things.get((one.kind, one.id)))]
        return {_called(thing.name, names): thing.picture for thing in things if picture(thing.picture)}

    jobs = [builds.Job(id=job.id, name=job.name, why=job.why, story=job.story, picture=job.picture if picture(job.picture) else None, uses=job.uses, makes=job.makes,
                       options=[builds.Option(**way.model_dump(), pictures=list(shown(way.evidence).values())[:1]) for way in job.options]) for job in draft.jobs]
    build = builds.Build(name=one.skill_name, key=builds.Key(skill=one.skill, ascendancy=one.ascendancy), character=one.where, reviewed_for=kept.version, summary=draft.summary, jobs=jobs,
                         states={name: builds.State(picture=picture(state.picture), keyword=state.keyword, about=state.about) for name, state in draft.states.items()},
                         routes=[builds.Route(**route.model_dump(), pictures=shown(route.evidence)) for route in draft.routes], questions=draft.questions)
    laid = Laid(kept, known, build, builds.Report(build, s.version, [], []), draft, names)
    laid.report = builds.Report(build, s.version, [(job, way, [laid.find(quote) for quote in way.evidence]) for job in build.jobs for way in job.options],
                                [(route, [laid.find(quote) for quote in route.evidence]) for route in build.routes])
    return laid


def _changes(laid: Laid, counted: list[str]) -> list[str]:
    """What is different from when the draft was written."""
    kept, out = laid.kept, []
    if kept.version != laid.known.version:
        out.append(f"the game was {kept.version} then and is {laid.known.version} now")
    for person, side in zip(kept.people, laid.known.people, strict=True):
        if side and _likeness(side) != person["was"]:
            out.append(f"{side.name} has changed")
    if gone := sum(side is None for side in laid.known.people):
        out.append(f"{gone} of its characters {'is' if gone == 1 else 'are'} no longer here")
    if new := len(set(counted) - {person["id"] for person in kept.people}):
        out.append(f"{new} more {'character plays' if new == 1 else 'characters play'} this build here")
    if kept.rules != packet.rules_mark():
        out.append("the rules for writing a draft have changed")
    return out


def dress(found: dict, laid: Laid, folder: Path) -> None:
    """Put the draft on the page's data: who has each thing, why each passive is there, and the claims to mark."""
    counted = [person["id"] for person in found["basic"]["people"]]
    known, draft = laid.known, laid.draft

    def who(evidence: list[Evidence]) -> list[int]:
        return [counted.index(id) for id in sorted(has_it(known, evidence) or ()) if id in counted]

    def sources(evidence: list[Evidence]) -> list[dict]:
        return view._sources([laid.find(quote) for quote in evidence])

    # Most support gems have no icon of their own, so they show the gem
    for picture in [job["picture"] for job in found["jobs"]] + [one for owner in [*found["routes"], *(way for job in found["jobs"] for way in job["options"])] for one in owner["pictures"]]:
        if picture and not picture["url"]:
            picture["url"], picture["gem"] = picture["gem"], None
    for shown, job in zip(found["jobs"], draft.jobs, strict=True):
        shown |= {"sources": sources(job.evidence), "untested": job.untested}
        for way, option in zip(shown["options"], job.options, strict=True):
            way["who"] = who(option.evidence)
    reasons = {known.things["passive", reason.passive].name: reason for reason in [*draft.points, *draft.passives] if ("passive", reason.passive) in known.things}
    for node in [*found["basic"]["ascendancy"], *found["passives"]["nodes"]]:
        if reason := reasons.get(node["name"]):
            node |= {"because": reason.because, "untested": reason.untested, "sources": sources(reason.evidence)}

    every = claims(draft, known)

    def about(one: Said) -> dict:
        thing, quotes = one.thing, {}
        for evidence in thing.evidence:
            held, whole = laid.find(evidence), known.things.get((evidence.kind, evidence.id))
            quoted = quotes.setdefault((evidence.kind, evidence.id), {"name": held.name, "quoted": [], "all": _called([*whole.lines, *whole.facts], laid.names) if whole else []})["quoted"]
            if (said := {"text": held.line or held.evidence.says, "state": held.state}) not in quoted:
                quoted.append(said)
        return {"id": one.id, "kind": one.kind, "name": _called(one.name, laid.names), "says": getattr(thing, "gives", None) or getattr(thing, "because", None) or thing.why,
                "needs": getattr(thing, "needs", []), "costs": getattr(thing, "costs", []), "steps": [step.does for step in getattr(thing, "steps", [])],
                "quotes": list(quotes.values()), "mark": laid.kept.marks.get(one.id)}

    found["draft"] = {"by": laid.kept.by, "made": laid.kept.made_at, "dropped": laid.kept.dropped, "claims": len(every), "untested": sum(bool(one.thing.untested) for one in every),
                      "from": len(laid.kept.people), "changes": _changes(laid, counted), "lost": sum(finding(known, quote).state != "found" for one in every for quote in one.thing.evidence),
                      "sheet": [about(one) for one in every if one.id in laid.kept.sheet], "score": score(folder)}
