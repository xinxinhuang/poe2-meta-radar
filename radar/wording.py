"""What a passive does, as a sentence. The passive data only names its effects, such as `stun_threshold_+% 20`. Item modifiers give
the same effects with the sentence the game shows, so a sentence is taken from there when it leaves no doubt."""

import json
import re
import sqlite3
from collections import defaultdict

NUMBER = re.compile(r"\((\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\)|\d+(?:\.\d+)?")
HIDDEN = ("dummy_", "display_")       # notes to the game itself, which say nothing to a player

_kept: dict[tuple, dict[tuple, str]] = {}


def _sentences(db: sqlite3.Connection, version: str) -> dict[tuple, str]:
    """An effect's sentence, with {} where its number goes. A sentence without a number is kept for its one value only."""
    count = db.execute("SELECT count(*) FROM mods WHERE version = ?", (version,)).fetchone()[0]
    key = (db.execute("PRAGMA database_list").fetchone()[2] or id(db), version, count)
    if key in _kept:
        return _kept[key]
    found = defaultdict(set)
    for text, stats in db.execute("SELECT text, stats FROM mods WHERE version = ? AND text IS NOT NULL", (version,)):
        effects = json.loads(stats)
        if len(effects) != 1 or "\n" in text:
            continue
        (effect,), numbers = effects, list(NUMBER.finditer(text))
        low, high = effect["min"], effect["max"]
        if not numbers and low == high:
            found[effect["id"], low < 0, high].add(text)
        elif len(numbers) == 1 and low * high >= 0:
            shown = [part for part in numbers[0].groups() if part] or [numbers[0].group()]
            if {float(part) for part in shown} == {abs(low), abs(high)}:       # else the game shows it in another unit
                found[effect["id"], high < 0 or low < 0, None].add(NUMBER.sub("{}", text))
    _kept.clear()
    _kept[key] = {effect: texts.pop() for effect, texts in found.items() if len(texts) == 1}
    return _kept[key]


def lines(db: sqlite3.Connection, version: str, text: str) -> list[dict]:
    """Each effect of a passive. `game` is False when we hold no sentence for it: then it is the name the game's files use."""
    known, told = _sentences(db, version), []
    for line in filter(None, text.split("\n")):
        effect, _, amount = line.rpartition(" ")
        if not effect or effect.startswith(HIDDEN):
            continue
        value = float(amount)
        sentence = known.get((effect, value < 0, None)) or known.get((effect, value < 0, value))
        told.append({"text": sentence.replace("{}", f"{abs(value):g}"), "game": True} if sentence
                    else {"text": f"{' '.join(effect.replace('_', ' ').split())}: {value:g}", "game": False})
    return told


def keystone(db: sqlite3.Connection, version: str, name: str) -> list[dict]:
    """A keystone's effect is only its own name, but the game's glossary explains nearly all of them."""
    row = db.execute("SELECT text FROM game_texts WHERE version = ? AND kind = 'keyword' AND name = ? ORDER BY id LIMIT 1", (version, name)).fetchone()
    return [{"text": line, "game": True} for line in row["text"].split("\n") if line.strip()] if row else []
