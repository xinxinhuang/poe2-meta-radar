"""Build records: how a build works, as jobs with options. Every claim must point at the
game's own wording, which is checked again whenever the game data changes."""

import re
import sqlite3
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from . import facts, trade

KINDS = ("skill", "keyword", "passive", "mod", "unique")
Text = Field(min_length=1)


class BuildInvalid(Exception):
    """The build file itself is wrong, whatever the game data says."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(Strict):
    """One thing to look up, and the words it must contain."""
    skill: str | None = None
    keyword: str | None = None
    passive: str | None = None
    mod: str | None = None
    unique: str | None = None
    says: str = Text

    @model_validator(mode="after")
    def points_at_one_thing(self):
        if sum(getattr(self, kind) is not None for kind in KINDS) != 1:
            raise ValueError(f"give exactly one of: {', '.join(KINDS)}")
        return self

    @property
    def kind(self) -> str:
        return next(kind for kind in KINDS if getattr(self, kind) is not None)

    @property
    def id(self) -> str:
        return getattr(self, self.kind)


class TradeSearch(Strict):
    """A trade site search for a modifier, for options that are not about one named item."""
    item_class: str = Text
    mods: dict[str, str] = Field(min_length=1)  # the modifier in words: the trade site's code for it

    @model_validator(mode="after")
    def the_site_knows_the_class(self):
        if self.item_class not in trade.CATEGORIES:
            raise ValueError(f"no trade site category for {self.item_class}")
        return self


class Claim(Strict):
    """Something the build can use, told in a sentence or two. The highlights are the words in it to see first."""
    name: str = Text
    gives: str = Text
    highlights: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def highlights_are_in_the_sentence(self):
        marked = [False] * len(self.gives)
        for words in self.highlights:
            start = self.gives.find(words) if words.strip() else -1
            if start < 0:
                raise ValueError(f"{self.name}: \"{words}\" is highlighted but is not in what it gives")
            if any(marked[start:start + len(words)]):
                raise ValueError(f"{self.name}: \"{words}\" overlaps another highlight")
            marked[start:start + len(words)] = [True] * len(words)
        return self


class Seen(Strict):
    """A page, read by a person, that says or shows something."""
    name: str = Text
    url: str = Field(pattern=r"^https://")
    read: str = Text                           # when it was read


class Option(Claim):
    needs: list[str] = Field(min_length=1)     # the conditions; say "nothing extra" rather than leave it out
    evidence: list[Evidence] = Field(min_length=1)
    untested: str | None = None                # our own conclusion, which the game data does not state
    pictures: list[str] = Field(default_factory=list)  # skill or passive ids, unique or base names; else taken from the evidence
    trade: TradeSearch | None = None           # without it, the pictured items are what to search for
    seen_in: list[Seen] = Field(default_factory=list)    # guides that use it or explain it


class Want(Strict):
    """What the base finder should look for on items, in the game's own phrases."""
    name: str = Text
    because: str = Text
    finds: list[str] = Field(default_factory=list)  # any one of these phrases
    skip: list[str] = Field(default_factory=list)   # but none of these on the same line
    strongest: int = Field(default=0, ge=0)         # or instead: this many bases with the most physical damage
    list_uniques: bool = True                       # false when the stat is too common to be worth listing
    classes: list[str] = Field(default_factory=list)     # item classes; leave out for all of the build's gear

    @model_validator(mode="after")
    def looks_for_something(self):
        if bool(self.finds) == bool(self.strongest):
            raise ValueError("give either finds or strongest")
        if self.strongest and not self.classes:
            raise ValueError("strongest needs classes")
        return self


class Job(Strict):
    id: str = Text
    name: str = Text
    why: str = Text
    story: str = ""                            # the same job, told as one step of the story
    picture: str | None = None
    uses: list[str] = Field(default_factory=list)   # the states this job needs, and
    makes: list[str] = Field(default_factory=list)  # the states it creates; together they link the jobs on the map
    wants: list[Want] = Field(default_factory=list)
    options: list[Option] = Field(min_length=1)


class State(Strict):
    """Something that passes from one job to the next."""
    picture: str | None = None                 # a path inside the game's art folder
    keyword: str | None = None                 # explained in the game's words, or
    about: str = ""                            # in ours


class RouteStep(Strict):
    job: str = Text
    option: str = Text
    does: str = Text                           # what this option contributes on this route


class Route(Claim):
    """Options from several jobs that work as one setup."""
    steps: list[RouteStep] = Field(min_length=2)
    needs: list[str] = Field(min_length=1)
    costs: list[str] = Field(min_length=1)     # what you give up; every setup gives up something
    evidence: list[Evidence] = Field(min_length=1)
    untested: str | None = None
    pictures: dict[str, str] = Field(default_factory=dict)  # caption: skill id, unique or base name
    buy: dict[str, int] = Field(default_factory=dict)       # priced unique: how many
    seen_in: list[Seen] = Field(default_factory=list)


class LootRule(Strict):
    """One rule of the mini filter. A filter cannot see an unidentified item's modifiers, so rules choose bases."""
    name: str = Text
    because: str = Text
    look: Literal["best", "good", "craft"]
    rarity: list[Literal["Normal", "Magic", "Rare", "Unique"]] = Field(default=["Rare"], min_length=1)
    item_level: int = Field(default=0, ge=0, le=100)
    tier: int = Field(default=0, ge=0, le=5)   # the least unidentified tier; higher tiers hold better modifiers
    # Which bases, in one of four ways:
    uniques: list[str] = Field(default_factory=list)     # the bases these uniques drop on
    mods: list[str] = Field(default_factory=list)        # bases with one of these built in
    strongest: int = Field(default=0, ge=0)              # this many of the best bases in each of these classes
    classes: list[str] = Field(default_factory=list)
    same_bases: bool = False                             # every base the other rules look for as a rare

    @model_validator(mode="after")
    def chooses_bases_one_way(self):
        if sum(map(bool, (self.uniques, self.mods, self.strongest, self.same_bases))) != 1:
            raise ValueError("give exactly one of: uniques, mods, strongest, same_bases")
        if bool(self.strongest) != bool(self.classes):
            raise ValueError("strongest and classes go together")
        if any(text != " ".join(text.split()) for text in (self.name, self.because)):
            raise ValueError("name and because must each be one line")
        return self


class Choice(Claim):
    """One of the things an ascendancy point lets you pick."""
    because: str = ""                          # what it does for this build
    picture: str | None = None                 # a skill or passive id
    evidence: list[Evidence] = Field(default_factory=list)
    told_by: str = ""                          # who says so, when the game data holds no wording for it
    untested: str | None = None

    @model_validator(mode="after")
    def says_where_it_comes_from(self):
        if not self.evidence and not self.told_by:
            raise ValueError(f"{self.name}: give evidence, or told_by")
        return self


class Point(Choice):
    """A large ascendancy point and the small ones on the way to it. Each costs one point; choices are free."""
    passive: str = Text
    through: list[str] = Field(default_factory=list)     # the small passives before it
    after: str | None = None                   # the larger point this one grows from
    skip: bool = False                         # worth knowing about, but not part of the path
    choices: list[Choice] = Field(default_factory=list)
    pick: list[str] = Field(default_factory=list)        # the choices we suggest for this build

    @property
    def cost(self) -> int:
        return len(self.through) + 1


class Guide(Seen):
    """A published build or guide, and what it takes."""
    opened: bool = True                        # false when we only know it second-hand, such as from a search summary
    same_build: bool = False                   # it plays this build, not just this ascendancy
    takes: list[str] = Field(min_length=1)     # names of points and choices
    note: str = ""


ASCENDANCY_POINTS = 8


class Ascendancy(Strict):
    id: str = Text                             # the game's id, such as Duelist1
    name: str = Text
    of: str = Text                             # its class
    builds: int = Field(ge=0)                  # how many of the surveyed builds use it
    ladder: str = ""                           # how many people play it, when a source we may use says so
    fits: str = Text
    order: str = Text                          # where the order of the points comes from
    points: list[Point] = Field(min_length=1)  # in the order to take them
    guides: list[Guide] = Field(default_factory=list)

    @model_validator(mode="after")
    def the_path_can_be_taken(self):
        taken = set()
        for point in self.points:
            if point.after and point.after not in taken:
                raise ValueError(f"{self.name}: {point.name} comes before {point.after}, which it grows from")
            taken.add(point.name)
            if unknown := set(point.pick) - {choice.name for choice in point.choices}:
                raise ValueError(f"{self.name}: {point.name} has no choice named {', '.join(sorted(unknown))}")
        if (cost := sum(point.cost for point in self.points if not point.skip)) > ASCENDANCY_POINTS:
            raise ValueError(f"{self.name}: the path costs {cost} points, and there are {ASCENDANCY_POINTS}")
        known = taken | {choice.name for point in self.points for choice in point.choices}
        for guide in self.guides:
            if unknown := set(guide.takes) - known:
                raise ValueError(f"{self.name}: guide {guide.name} takes something unknown: {', '.join(sorted(unknown))}")
        return self

    @property
    def pictures(self) -> list[str]:
        things = [thing for point in self.points for thing in (*point.through, point.passive, *(c.picture for c in point.choices))]
        return [f"Ascendancy{self.id}Start", *filter(None, things)]


class Passive(Choice):
    """A passive worth knowing about. Which trees take it, and for which weapon set, is read from the trees."""
    passive: str = Text


class Amulet(Passive):
    """The notable to instill on the amulet, which then costs no passive point."""
    emotions: list[str] = Field(min_length=3, max_length=3)   # what it takes, in order
    recipe: Seen                               # the game files do not hold the recipes
    seen_in: list[Seen] = Field(min_length=1)


class WeaponSet(Strict):
    holds: str = Text
    nodes: list[int] = Field(default_factory=list)


class Tree(Seen):
    """The passives one published character took, as the numbers the game gives them."""
    level: int = Field(ge=1, le=100)
    note: str = ""
    character: str = ""                        # its Path of Building code, a file in builds/characters, to compare yours with
    main: list[int] = Field(min_length=1)      # used with every weapon set
    sets: dict[int, WeaponSet] = Field(default_factory=dict)  # used only while that set is out

    @model_validator(mode="after")
    def each_passive_is_taken_once(self):
        taken = [*self.main, *(node for weapons in self.sets.values() for node in weapons.nodes)]
        if len(taken) != len(set(taken)):
            raise ValueError(f"{self.name}: a passive is listed twice")
        if not set(self.sets) <= {1, 2, 3}:
            raise ValueError(f"{self.name}: weapon sets are 1, 2 and 3")
        return self


class Passives(Strict):
    """The passive tree: what to head for, and the published trees that show where it is."""
    nodes: list[Passive] = Field(min_length=1)
    amulet: Amulet | None = None
    trees: list[Tree] = Field(min_length=1)


class Survey(Seen):
    """A count of builds or characters, read by hand: no source we may collect from gives it."""
    listed: int = Field(ge=1)
    about: str = Text


class Key(Strict):
    """What makes a build: its main skill on an ascendancy, by the game's own ids. Names are only for the page."""
    skill: str = Text
    ascendancy: str = Text


class Build(Strict):
    name: str = Text
    key: Key
    character: str = Text
    reviewed_for: str = Text                   # the game version a person last read this against
    summary: str = Text
    gear: list[str] = Field(default_factory=list)  # item classes this build can wear
    portrait: str | None = None                # a picture path inside the game's art folder
    states: dict[str, State] = Field(default_factory=dict)  # what passes between jobs
    jobs: list[Job] = Field(min_length=1)
    routes: list[Route] = Field(default_factory=list)
    survey: Survey | None = None               # published builds
    ladder: Survey | None = None               # characters people really play, as someone else counted them
    ascendancies: list[Ascendancy] = Field(default_factory=list)
    passives: Passives | None = None
    filter: list[LootRule] = Field(default_factory=list)    # the mini filter, first match first
    questions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def routes_use_options_that_exist(self):
        known = {(job.id, option.name) for job in self.jobs for option in job.options}
        for route in self.routes:
            for step in route.steps:
                if (step.job, step.option) not in known:
                    raise ValueError(f"route {route.name}: job {step.job} has no option named {step.option}")
        return self

    @model_validator(mode="after")
    def the_survey_adds_up(self):
        if self.ascendancies and self.survey is None:
            raise ValueError("ascendancies need a survey")
        if self.survey and sum(a.builds for a in self.ascendancies) > self.survey.listed:
            raise ValueError("the ascendancies use more builds than the survey lists")
        return self

    @model_validator(mode="after")
    def job_ids_are_unique(self):
        ids = [job.id for job in self.jobs]
        if len(ids) != len(set(ids)):
            raise ValueError("two jobs share an id")
        return self

    @model_validator(mode="after")
    def every_state_is_made_by_a_job(self):
        used = {state for job in self.jobs for state in job.uses}
        made = {state for job in self.jobs for state in job.makes}
        if unknown := (used | made) - set(self.states):
            raise ValueError(f"not listed under states: {', '.join(sorted(unknown))}")
        if orphans := used - made:
            raise ValueError(f"no job makes: {', '.join(sorted(orphans))}")
        return self


def load(path: Path) -> Build:
    try:
        return Build.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as error:
        raise BuildInvalid(f"{path.name} is not valid YAML: {error}") from error
    except ValidationError as error:
        first = error.errors()[0]
        where = " > ".join(str(part) for part in first["loc"])
        raise BuildInvalid(f"{path.name}: {first['msg']} ({where or 'top level'})") from error


@dataclass
class Finding:
    evidence: Evidence
    state: Literal["found", "changed", "missing"]
    name: str          # what the evidence points at, as the game names it
    line: str          # the full line the words were found in
    source: str

    def quote(self, room: int = 110) -> str:
        """The words that matter, with as much of the line around them as fits."""
        if len(self.line) <= room:
            return self.line
        start = words_pattern(self.evidence.says).search(self.line).start()
        cut = self.line[start:start + max(room, len(self.evidence.says))]
        if start + len(cut) < len(self.line):
            cut = cut[:max(cut.rfind(" "), len(self.evidence.says))].rstrip(" ,.") + " ..."
        return ("... " if start else "") + cut


@lru_cache(maxsize=None)
def words_pattern(says: str) -> re.Pattern:
    """Whole words and numbers only, so "5% chance" does not match "25% chance"."""
    return re.compile(r"(?<![\w.])" + re.escape(says) + r"(?!\w)", re.IGNORECASE)


def _look_up(db: sqlite3.Connection, version: str, evidence: Evidence) -> tuple[str, str, str] | None:
    """(name, text, source), or None if the game data has no such thing."""
    game = f"game data {version}"
    if evidence.kind == "unique":
        row = db.execute("SELECT name, text, seen_at FROM unique_texts WHERE item_id = ?", (evidence.id,)).fetchone()
        return (row["name"], row["text"], f"poe.ninja, {row['seen_at'][:10]}") if row else None
    if evidence.kind == "mod":
        text = facts.mod_wording(db, version, evidence.id)
        return (_where_mod_appears(db, version, evidence.id), text, game) if text else None
    row = db.execute(
        "SELECT name, text FROM game_texts WHERE version = ? AND kind = ? AND id = ?",
        (version, evidence.kind, evidence.id),
    ).fetchone()
    return (row["name"], row["text"], game) if row else None


def _where_mod_appears(db: sqlite3.Connection, version: str, mod_id: str) -> str:
    built_in = db.execute(
        """SELECT count(DISTINCT name) FROM bases, json_each(bases.implicits)
           WHERE version = ? AND json_each.value = ? AND release_state = 'released'
             AND pool IS NOT NULL AND name NOT LIKE '%[DNT%'""",
        (version, mod_id),
    ).fetchone()[0]
    if built_in:
        return f"Built into {built_in} base{'s' if built_in > 1 else ''}"
    level = db.execute(
        "SELECT min(item_level) FROM pool_mods WHERE version = ? AND mod_id = ?", (version, mod_id)
    ).fetchone()[0]
    return f"Modifier, item level {level}+" if level else "Modifier"


def check(db: sqlite3.Connection, version: str, evidence: Evidence) -> Finding:
    found = _look_up(db, version, evidence)
    if found is None:
        return Finding(evidence, "missing", evidence.id, "", "")
    name, text, source = found
    wanted = words_pattern(evidence.says)
    line = next((line.strip() for line in text.split("\n") if wanted.search(line)), None)
    return Finding(evidence, "found" if line else "changed", name, line or "", source)


@dataclass
class Report:
    build: Build
    version: str
    findings: list[tuple[Job, Option, list[Finding]]]
    routes: list[tuple[Route, list[Finding]]]
    ascendancies: list[tuple[Ascendancy, Choice, list[Finding]]] = field(default_factory=list)   # points and their choices
    passives: list[tuple[Passive, list[Finding]]] = field(default_factory=list)     # the amulet's too
    lost: list[str] = field(default_factory=list)         # passives in a published tree that the game no longer has

    @property
    def problems(self) -> list[str]:
        claims = [(f"{job.name} > {option.name}", findings) for job, option, findings in self.findings]
        claims += [(f"Route > {route.name}", findings) for route, findings in self.routes]
        claims += [(f"{ascendancy.name} > {thing.name}", findings) for ascendancy, thing, findings in self.ascendancies]
        claims += [(f"Passive tree > {passive.name}", findings) for passive, findings in self.passives]
        return self.lost + [
            f"{where}: {finding.evidence.kind} {finding.evidence.id} "
            + ("no longer says" if finding.state == "changed" else "was not found; expected")
            + f" \"{finding.evidence.says}\""
            for where, findings in claims for finding in findings if finding.state != "found"
        ]

    @property
    def unreviewed(self) -> bool:
        return self.version != self.build.reviewed_for

    @property
    def summary(self) -> str:
        if self.problems:
            return f"REVIEW {self.build.name}: {len(self.problems)} claims no longer match the game data"
        if self.unreviewed:
            return f"REVIEW {self.build.name}: wording still matches, but the game is now {self.version}"
        claims = sum(len(findings) for *_, findings in [*self.findings, *self.routes, *self.ascendancies, *self.passives])
        return f"{self.build.name}, all {claims} claims match {self.version}"


def _lost_passives(db: sqlite3.Connection, version: str, passives: Passives) -> list[str]:
    known = {row["number"]: row["id"] for row in db.execute("SELECT number, id FROM passive_nodes WHERE version = ?", (version,))}
    named = [(thing.name, thing.passive) for thing in (*passives.nodes, passives.amulet) if thing]
    lost = [f"Passive tree > {name}: passive {id} is not on the tree" for name, id in named if id not in set(known.values())]
    for tree in passives.trees:
        taken = {*tree.main, *(node for weapons in tree.sets.values() for node in weapons.nodes)}
        if gone := taken - set(known):
            lost.append(f"Passive tree > {tree.name}: {len(gone)} of its passives are no longer on the tree")
    return lost


def review(db: sqlite3.Connection, version: str, build: Build) -> Report:
    passives = build.passives
    return Report(build, version, [
        (job, option, [check(db, version, evidence) for evidence in option.evidence])
        for job in build.jobs for option in job.options
    ], [(route, [check(db, version, evidence) for evidence in route.evidence]) for route in build.routes], [
        (ascendancy, thing, [check(db, version, evidence) for evidence in thing.evidence])
        for ascendancy in build.ascendancies for point in ascendancy.points for thing in (point, *point.choices)
    ], [
        (thing, [check(db, version, evidence) for evidence in thing.evidence])
        for thing in (*passives.nodes, passives.amulet) if thing
    ] if passives else [], _lost_passives(db, version, passives) if passives else [])
