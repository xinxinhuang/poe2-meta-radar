"""Curated notes on the valuable modifiers of unique items.

The guide lives in unique_values.yaml so adding another unique needs no code
change. It is deliberately separate from prices: a modifier's importance here
is a person's assessment, not a number inferred from listing prices.
"""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import yaml

from .trade import family

GUIDE_FILE = Path(__file__).with_name("unique_values.yaml")
VALUES = {"key", "good"}


@dataclass(frozen=True)
class Rule:
    match: str
    value: str
    label: str
    why: str
    inverted: bool = False

    def as_dict(self) -> dict:
        return {"value": self.value, "label": self.label, "why": self.why}


@dataclass(frozen=True)
class Catalogue:
    uniques: dict[str, tuple[Rule, ...]]
    corrupted: tuple[Rule, ...]


def _rules(rows: list[dict], where: str) -> tuple[Rule, ...]:
    rules, matches = [], set()
    for row in rows or []:
        rule = Rule(family(str(row["match"])), str(row["value"]), str(row["label"]), str(row["why"]), bool(row.get("inverted", False)))
        if rule.value not in VALUES:
            raise ValueError(f"{where}: value must be one of {sorted(VALUES)}, not {rule.value!r}")
        if not rule.match or not rule.label or not rule.why:
            raise ValueError(f"{where}: match, label and why are all required")
        if rule.match in matches:
            raise ValueError(f"{where}: more than one rule matches {rule.match!r}")
        matches.add(rule.match)
        rules.append(rule)
    return tuple(rules)


@lru_cache(maxsize=1)
def catalogue(path: str | Path = GUIDE_FILE) -> Catalogue:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    uniques = {str(name): _rules(rows, f"unique {name}") for name, rows in (raw.get("uniques") or {}).items()}
    return Catalogue(uniques, _rules(raw.get("corrupted") or [], "corrupted"))


def _found(rules: Iterable[Rule], lines: Iterable[str]) -> dict[str, dict]:
    found = {}
    for line in dict.fromkeys(lines):
        wording = family(line)
        if rule := next((rule for rule in rules if rule.match == wording), None):
            found[line] = rule.as_dict()
    return found


def highlights(name: str, lines: Iterable[str]) -> dict[str, dict]:
    """The curated notes for an intrinsic modifier of this unique, keyed by the item's wording."""
    return _found(catalogue().uniques.get(name, ()), lines)


def corrupted_highlights(lines: Iterable[str]) -> dict[str, dict]:
    """The curated notes for corruption enchantments, keyed by the item's wording."""
    return _found(catalogue().corrupted, lines)


def inverted_codes(codes: dict[str, int]) -> set[int]:
    """Trade stat numbers whose better rolls are the more negative ones, for the curated reversed wordings."""
    rules = (*catalogue().corrupted, *(rule for rules in catalogue().uniques.values() for rule in rules))
    return {codes[rule.match] for rule in rules if rule.inverted and rule.match in codes}
