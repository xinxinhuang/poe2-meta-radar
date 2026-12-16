"""Everything an AI may read to explain one build, as one file: what the characters here use, the game's wording for it, and the rules.
Whoever writes the page gets the same packet, and its claims are checked against the same texts."""

import hashlib
import json
import re
from dataclasses import dataclass, field

from . import basic, catalog, character, facts, view, wording
from .character import SET_OF, SLOTS, Side

RULES = """\
Explain how this build works: what the player does, why each part is there, and what it needs.

- This file is all you have. Use no other knowledge of the game, and look nothing up. If the texts do not answer something, put it under `questions`.
- Every claim needs `evidence`: the id of a thing below, and `says`, words copied exactly from one line of its text. Quote the part that proves the claim, not just a part that mentions it.
- Put the thing the claim is about first in its evidence. Its picture is shown with the claim.
- If a claim is your own conclusion and the quoted words do not say it, put in `untested` what would have to be tried in the game.
- Write amounts in digits. Every number must be in one of the claim's own quotes. A number you worked out yourself makes the claim `untested`. `summary`, `story`, `about` and `questions` have no quotes, so they hold no numbers.
- `summary`, `story` and `about` only retell what the claims below them prove.
- Never say how many players do something, or what most players do. The app counts that itself.
- Call the characters `player 1`, `player 2` and so on.
- {advice}
- Leave out prices, where to buy things, loot filters and guides: nothing here tells you about them.
- A skill's text has the line for the level of the character's own gem, such as `Level 20:`, before what gear adds to it.
- Lines that start with `Player 1 has it` come from that character and can be quoted like the rest. Say what is on what, and which weapon set something is for, only with such a quote.
- Text shown as `name of an effect: 20` is the name the game's files use. You may quote it, but explain only what is clear from it.
- In a YAML list between `[` and `]`, a comma starts the next item. Put a text that has a comma in it between quotes.
- Write short, plain sentences for someone who plays the game but not this build. Explain a term of the game where you first need it.
"""
ADVICE = {
    True: "You may say what to take when more than half of the characters take it.",
    False: "There are too few characters here for advice. Say why player 1 uses something, never that the reader should use it, or that it is the best.",
}
FORMAT = """\
Answer with one YAML file in this shape. The example is about another build.

```yaml
summary: >-
  Make an enemy Parried, hit it with Engage to turn that into Frenzy Charges, then spend every charge on Eviscerate.
states:                        # what one step makes and another uses. `keyword` is a glossary id; without one, say in `about` what it is
  Parried enemy: {keyword: ParriedDebuff, picture: ParrySwordPlayer}      # `picture` is the id of a skill or passive below
jobs:                          # the steps, in the order they are done. 3 to 6 of them
  - id: apply-parried
    name: Apply Parried
    why: Engage only grants Frenzy Charges when it hits a Parried enemy.  # a claim, proven by the evidence of the step
    story: It starts with an opening. Greentusk in the off-hand makes one through Engage.
    picture: ParrySwordPlayer
    uses: []                   # names from `states`; every one must be made by some step
    makes: [Parried enemy]     # one at most, the thing a later step needs most
    evidence:
      - {skill: EngagePlayer, says: Gain Frenzy Charges when you Hit a Parried enemy}
    options:                   # each thing that does this job, or helps it
      - name: Greentusk in the off-hand
        gives: Engage applies Parried by itself, so player 1 never waits for an enemy to attack.
        highlights: [applies Parried by itself]       # words copied exactly from `gives`
        needs: [Greentusk in the off-hand]            # what must be true for it to work; "Nothing extra" if nothing
        evidence:
          - {unique: Greentusk Sanctuary Sword, says: Engage applies Parried on Hit while in Off-hand}
routes:                        # setups that join options of several steps. None is fine
  - name: Two Greentusks
    gives: Both hands hit separately, so one Engage applies Parried and also uses it.
    highlights: []
    steps:
      - {job: apply-parried, option: Greentusk in the off-hand, does: The off-hand applies Parried.}
      - {job: gain-charges, option: Engage, does: The main hand hits the Parried enemy.}
    needs: [Dual wielding]
    costs: [The off-hand cannot hold a shield]        # what is given up
    evidence:
      - {skill: EngagePlayer, says: "While Dual Wielding, both weapons Hit separately"}
    untested: The game does not say which hand hits first.
points:                        # every large ascendancy point below whose text you can explain
  - passive: ExampleNotable
    because: Engage costs mana, and this gives some of it back on every hit.
    evidence:
      - {passive: ExampleNotable, says: Leech 5% of Physical Attack Damage as Mana}
passives: []                   # the 5 to 12 keystones and notables that matter most to how the build works, in the same shape as `points`
questions: [What these texts do not answer]
```
"""
# Glossary entries for other parts of the game, which use the same words for something else
ELSEWHERE = ("Conquerors", "Incursion", "Monster")
# The kinds a quote can come from, as the build files name them, and what the packet calls each
TITLES = {"skill": "Skills and support gems", "unique": "Uniques", "mod": "Other items, and what their bases have built in", "passive": "Ascendancy points, keystones and notables",
          "keyword": "The game's glossary, for the words used above"}


@dataclass
class Thing:
    """Something a claim can point at, with the wording it can quote."""
    kind: str
    id: str
    name: str
    lines: list[str]
    source: str
    who: set[str] = field(default_factory=set)     # the ids of the characters that have it; nobody has a glossary entry
    note: str = ""
    picture: str = ""                              # what its art goes by: an id, or the name of an item
    facts: list[str] = field(default_factory=list)      # how a character uses it, from its code. They can be quoted too


@dataclass
class Packet:
    one: catalog.Playing
    version: str
    people: list[Side | None]        # player 1 first; None for one that is no longer here
    things: dict[tuple[str, str], Thing]

    @property
    def sure(self) -> str:
        return character.sureness(len(self.people) - 1)


def _tidy(text: str) -> list[str]:
    """The game breaks long lines with a slash, which nobody would copy."""
    return [" ".join(line.replace(" / ", " ").split()) for line in text.split("\n") if line.strip()]


def _at_level(lines: list[str], level: int) -> list[str]:
    """A gem's text has a line for each of its 40 levels. Only the character's own matters, before what its gear adds."""
    best: dict[str, int] = {}
    for line in lines:
        if found := re.match(r"Level (\d+): (.+)", line):
            kind, own = re.sub(r"\d+(\.\d+)?", "", found.group(2)), int(found.group(1))
            if own <= level:
                best[kind] = max(own, best.get(kind, 0))
    return [line for line in lines if not (found := re.match(r"Level (\d+): (.+)", line)) or best.get(re.sub(r"\d+(\.\d+)?", "", found.group(2))) == int(found.group(1))]


def is_point(thing: Thing) -> bool:
    return thing.note == "ascendancy point"


def collect(s: view.Subject, one: catalog.Playing, people: list[Side | None]) -> Packet:
    """The wording of everything these characters have, and of the glossary words it uses."""
    things: dict[tuple[str, str], Thing] = {}
    game = f"game data {s.version}"

    def add(kind: str, id: str, who: str, name: str, lines: list[str], source: str = game, note: str = "", fact: str = "", picture: str = "") -> None:
        if lines:
            thing = things.setdefault((kind, id), Thing(kind, id, name, [], source, note=note, picture=picture or id))
            thing.who.add(who)
            thing.lines += [line for line in lines if line not in thing.lines]      # another level of the same gem
            if fact and fact not in thing.facts:
                thing.facts.append(fact)

    texts = {(row["kind"], row["id"]): row for row in s.db.execute("SELECT kind, id, name, text FROM game_texts WHERE version = ?", (s.version,))}
    implicits = {row["name"]: json.loads(row["implicits"] or "[]") for row in s.db.execute("SELECT name, implicits FROM bases WHERE version = ? AND release_state = 'released'", (s.version,))}
    points = character.ascendancy_points(s)
    nodes = s.db.execute("SELECT number, id, name, kind FROM passive_nodes WHERE version = ? AND kind IN ('notable', 'keystone')", (s.version,)).fetchall()
    for at, side in enumerate(people, 1):
        if side is None:
            continue
        person = side.character
        for skill in person.skills:
            for gem, note in ((skill, "skill"), *((support, "support gem") for support in skill.supports)):
                if row := texts.get(("skill", gem.id)):
                    fact = f"Player {at} has it on {skill.name}" if note == "support gem" else f"Player {at} has it supported by {', '.join(one.name for one in skill.supports)}" if skill.supports else ""
                    add("skill", gem.id, side.id, gem.name or row["name"], _at_level(_tidy(row["text"]), gem.level) if note == "skill" else _tidy(row["text"]), note=note, fact=fact)
        for slot in SLOTS:
            item = person.gear.get(slot)
            if item is None:
                continue
            where = f"weapon set {SET_OF[slot]}" if slot in SET_OF else slot.lower()
            fact = f"Player {at} has it in {where}" if slot in SET_OF else ""
            for mod in implicits.get(item.base, []):
                add("mod", mod, side.id, item.base, _tidy(facts.mod_wording(s.db, s.version, mod) or ""), note="built in", fact=fact, picture=item.base)
            if item.rarity == "UNIQUE":
                rows = s.db.execute("SELECT item_id, text, seen_at FROM unique_texts WHERE name = ? ORDER BY item_id != ?, length(item_id)", (item.name, f"{item.name} {item.base}")).fetchall()
                if rows:
                    add("unique", rows[0]["item_id"], side.id, item.name, _tidy(rows[0]["text"]), f"poe.ninja, {rows[0]['seen_at'][:10]}", fact=fact, picture=item.name)
                else:
                    add("unique", item.name, side.id, item.name, _tidy("\n".join(item.lines)), f"player {at}'s own", fact=fact, picture=item.name)
            elif own := [line for line in item.lines if line not in item.built_in]:
                add("mod", f"player{at}-{slot.lower().replace(' ', '-')}", side.id, f"player {at}'s {item.base}, {where}", _tidy("\n".join(own)), f"player {at}'s own", fact=fact, picture=item.base)
        sets = {node: number for number, own in person.sets.items() for node in own}
        for node in points:
            if node["number"] in person.passives:
                add("passive", node["id"], side.id, node["name"], [line["text"] for line in wording.lines(s.db, s.version, node["text"])], note="ascendancy point")
        for node in nodes:
            free = node["name"].strip() == person.instilled
            if node["number"] in person.passives or free:
                name = node["name"].strip()
                told = node["kind"] == "keystone" and wording.keystone(s.db, s.version, name) or wording.lines(s.db, s.version, texts["passive", node["id"]]["text"])
                add("passive", node["id"], side.id, name, [line["text"] for line in told], note=node["kind"],
                    fact=f"Player {at} has it from the amulet" if free else f"Player {at} has it only for weapon set {sets[node['number']]}" if node["number"] in sets else f"Player {at} has it for every weapon set")
    used = "\n".join(line for thing in things.values() for line in thing.lines)
    for (kind, id), row in texts.items():
        if kind == "keyword" and not id.startswith(ELSEWHERE) and len(row["name"]) > 3 and row["text"] and re.search(rf"\b{re.escape(row['name'])}\b", used):
            things[kind, id] = Thing(kind, id, row["name"], _tidy(row["text"]), game)
    return Packet(one, s.version, people, things)


def player(number: int) -> str:
    return f"player {number}"


def _about(s: view.Subject, at: int, side: Side) -> list[str]:
    """What one character has, by the names used below. Its own name stays out."""
    person, found = side.character, basic._passives(s, [side])
    out = [f"### Player {at}, level {person.level}", "", "Weapon sets. Passives can be for one set only, and work while it is out:"]
    for number in (1, 2, 3):
        held = [person.gear[slot] for slot, own in SET_OF.items() if own == number and slot in person.gear]
        taken = [node["name"] for node in found["nodes"] if node["taken"][0]["set"] == number]
        if held:
            out.append(f"- Weapon set {number}: {' and '.join(item.name if item.rarity == 'UNIQUE' else item.base for item in held)}. Passives only for it: {', '.join(taken) or 'none that are keystones or notables'}")
    out += ["- Every weapon set: " + (", ".join(node["name"] for node in found["nodes"] if node["taken"][0]["set"] == 0) or "no keystones or notables"), "", "Skills, each with the support gems on it:"]
    out += [f"- {skill.name}: {', '.join(support.name for support in skill.supports) or 'no supports'}" for skill in person.skills]
    worn = [f"{item.name if item.rarity == 'UNIQUE' else item.base} ({slot.lower()})" for slot, item in person.gear.items() if slot not in SET_OF]
    return [*out, "", f"Other gear: {', '.join(worn) or 'none'}.", *([f"The amulet gives the passive {person.instilled} for free."] if person.instilled else []), ""]


def write(s: view.Subject, packet: Packet) -> str:
    people = [side for side in packet.people if side]
    numbers = {side.id: at for at, side in enumerate(packet.people, 1) if side}
    out = [f"# Explain this build: {packet.one.skill_name} on {packet.one.where}", "",
           f"The build is about the skill `{packet.one.skill}`. Game version {packet.version}. {len(people)} {'character' if len(people) == 1 else 'characters'} here.", "",
           "## Rules", "", RULES.format(advice=ADVICE[packet.sure == "enough"]), "## Format", "", FORMAT, "## The characters", ""]
    for at, side in enumerate(packet.people, 1):
        if side:
            out += _about(s, at, side)
    out += ["## What you may quote", "", "Each has the id to use in `evidence`, its name, who has it, and its text.", ""]
    for kind, title in TITLES.items():
        out += [f"### {title}", ""]
        for thing in packet.things.values():
            if thing.kind == kind:
                has = ", ".join(player(numbers[id]) for id in sorted(thing.who, key=numbers.get)) if thing.who and not thing.source.endswith("'s own") else ""
                out += [f"`{kind}: {thing.id}` {thing.name}{f' ({thing.note})' if thing.note else ''}{f', {has}' if has else ''}", *(f"  {line}" for line in [*thing.lines, *thing.facts]), ""]
    return "\n".join(out)


def rules_mark() -> str:
    """Changes when the rules or the format do, so a draft says which it was written by."""
    return hashlib.sha256((RULES + json.dumps(ADVICE, default=str, sort_keys=False) + FORMAT).encode()).hexdigest()[:8]
