"""Gear side by side, modifier by modifier, and searches for gear like it or planned from it."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Callable
from functools import cache
from typing import TYPE_CHECKING

from . import anoints, art, modifiers, trade, unique_values, view

if TYPE_CHECKING:
    from .character import Character, Item

SHARES = (50, 80, 100)
# The game's names for item classes that a player would not use
CLASS_WORDS = {"Warstaff": "quarterstaff", "Targe": "shield", "CrestShield": "shield", "TowerShield": "shield", "UtilityFlask": "charm",
               "LifeFlask": "life flask", "ManaFlask": "mana flask"}
AMOUNT = re.compile(rf"[+-]?{trade.NUMBER}%?(?: to {trade.NUMBER}%?)?")
ELEMENTS = ("Fire", "Cold", "Lightning", "Chaos")
# Modifiers whose sole job on a weapon is to build up its own damage per second
WEAPON_DAMAGE_LINES = {
    "#% increased physical damage",
    "#% increased attack speed",
    "#% reduced attack speed",
    *(f"adds # to # {kind} damage" for kind in ("physical", "fire", "cold", "lightning", "chaos")),
}
DEFENCE_LINES_BY_KEY = {
    "ar": {"# to armour", "#% increased armour", "#% increased armour and evasion", "#% increased armour and energy shield",
           "#% increased armour, evasion and energy shield"},
    "ev": {"# to evasion rating", "#% increased evasion rating", "#% reduced evasion rating", "#% increased armour and evasion",
           "#% increased evasion and energy shield", "#% increased armour, evasion and energy shield"},
    "es": {"# to maximum energy shield", "#% increased energy shield", "#% increased armour and energy shield",
           "#% increased evasion and energy shield", "#% increased armour, evasion and energy shield"},
    "block": {"#% increased block chance", "#% reduced block chance"},
}
DEFENCE_AFFECTED_BY = {
    "# to armour": {"ar"},
    "#% increased armour": {"ar"},
    "# to evasion rating": {"ev"},
    "#% increased evasion rating": {"ev"},
    "#% reduced evasion rating": {"ev"},
    "# to maximum energy shield": {"es"},
    "#% increased energy shield": {"es"},
    "#% increased armour and evasion": {"ar", "ev"},
    "#% increased armour and energy shield": {"ar", "es"},
    "#% increased evasion and energy shield": {"ev", "es"},
    "#% increased armour, evasion and energy shield": {"ar", "ev", "es"},
    "#% increased block chance": {"block"},
    "#% reduced block chance": {"block"},
}
ARMOUR_SLOTS = {"Helmet", "Body Armour", "Gloves", "Boots", "Weapon 2", "Weapon 2 Swap", "Weapon 2 Set 3"}


def base_lookup(s: view.Subject) -> tuple[dict[str, sqlite3.Row], dict[str, sqlite3.Row], list[sqlite3.Row]]:
    """Pre-indexed bases for one game version, so comparing 130 items does not query SQLite 400 times."""
    by_id: dict[str, sqlite3.Row] = {}
    by_name: dict[str, sqlite3.Row] = {}
    ordered = s.db.execute("""SELECT id, name, item_class, pool, requirements, properties, implicits FROM bases
                              WHERE version = ? ORDER BY length(name) DESC, pool IS NULL""", (s.version,)).fetchall()
    for row in ordered:
        by_id[row["id"]] = row
        by_name.setdefault(row["name"], row)
    short = [row for row in ordered if len(row["name"]) > 3]
    return by_id, by_name, short


def base_row(s: view.Subject, item: Item, index=None):
    """A magic item only has its full name, with the base somewhere inside it."""
    if index is not None:
        by_id, by_name, short = index
        if item.base_id and item.base_id in by_id:
            return by_id[item.base_id]
        if item.base in by_name:
            return by_name[item.base]
        if item.base == item.name:
            return next((row for row in short if row["name"] in item.name), None)
        return None
    if item.base_id:
        found = s.db.execute("SELECT name, item_class, pool, requirements, properties, implicits FROM bases WHERE version = ? AND id = ?",
                             (s.version, item.base_id)).fetchone()
        if found is not None:
            return found
    return s.db.execute("""SELECT name, item_class, pool, requirements, properties, implicits FROM bases
                           WHERE version = ? AND (name = ? OR (? AND length(name) > 3 AND instr(?, name) > 0))
                           ORDER BY length(name) DESC, pool IS NULL LIMIT 1""",
                        (s.version, item.base, item.base == item.name, item.name)).fetchone()


def weapon_stats(s: view.Subject, item: Item, base=None) -> dict | None:
    """A weapon's own damage, speed, critical chance and damage per second, worked out the way the game and poe.ninja show them."""
    base = base_row(s, item) if base is None else base
    if base is None:
        return None
    props = json.loads(base["properties"] or "{}")
    if not props.get("attack_time"):
        return None
    phys_min, phys_max = props.get("physical_damage_min", 0), props.get("physical_damage_max", 0)
    added: dict[str, list[float]] = {kind: [0.0, 0.0] for kind in ("Physical", *ELEMENTS)}
    converted: dict[str, float] = {kind: 0.0 for kind in ELEMENTS}
    for mod_id in json.loads(base["implicits"] or "[]"):
        row = s.db.execute("SELECT stats FROM mods WHERE version = ? AND id = ?", (s.version, mod_id)).fetchone()
        for stat in json.loads(row["stats"]) if row else ():
            sid, value = stat["id"], stat["min"]
            for kind in ELEMENTS:
                low = kind.lower()
                if sid == f"local_weapon_implicit_hidden_%_base_damage_is_{low}":
                    converted[kind] += value
                elif sid == f"local_weapon_implicit_hidden_added_minimum_{low}_damage":
                    added[kind][0] += value
                elif sid == f"local_weapon_implicit_hidden_added_maximum_{low}_damage":
                    added[kind][1] += value

    inc_phys = inc_aps = inc_crit = flat_crit = 0.0
    override_crit: float | None = None
    no_phys, quality_damage = False, True
    for line in item.lines:
        if line == "No Physical Damage":
            no_phys = True
        elif line == "Quality does not increase Damage":
            quality_damage = False
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Physical Damage", line):
            inc_phys += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Attack Speed", line):
            inc_aps += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
        elif found := re.fullmatch(r"1% increased Attack Speed per (\d+)% Quality", line):
            inc_aps += item.quality // int(found.group(1))
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Critical Hit Chance", line):
            inc_crit += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
        elif found := re.fullmatch(r"1% increased Critical Hit Chance per (\d+)% Quality", line):
            inc_crit += item.quality // int(found.group(1))
        elif found := re.fullmatch(r"\+(\d+(?:\.\d+)?)% to Critical Hit Chance", line):
            flat_crit += float(found.group(1))
        elif found := re.fullmatch(r"This Weapon's Critical Hit Chance is (\d+(?:\.\d+)?)%", line):
            override_crit = float(found.group(1))
        elif found := re.fullmatch(r"Adds (\d+(?:\.\d+)?) to (\d+(?:\.\d+)?) (Physical|Fire|Cold|Lightning|Chaos) [Dd]amage", line):
            kind = found.group(3).title()
            added[kind][0] += float(found.group(1))
            added[kind][1] += float(found.group(2))

    kept_phys = max(0.0, 1.0 - sum(converted.values()) / 100.0)
    quality_mult = (1.0 + item.quality / 100.0) if quality_damage else 1.0
    if no_phys:
        pmin = pmax = 0
    else:
        pmin = round((phys_min * kept_phys + added["Physical"][0]) * max(0.0, 1.0 + inc_phys / 100.0) * quality_mult)
        pmax = round((phys_max * kept_phys + added["Physical"][1]) * max(0.0, 1.0 + inc_phys / 100.0) * quality_mult)

    other_ranges: dict[str, list[int]] = {}
    for kind in ELEMENTS:
        emin = round(phys_min * converted[kind] / 100.0 + added[kind][0])
        emax = round(phys_max * converted[kind] / 100.0 + added[kind][1])
        if emin or emax:
            other_ranges[kind] = [emin, emax]

    aps = round(1000.0 / props["attack_time"] * max(0.0, 1.0 + inc_aps / 100.0), 2)
    base_crit = props.get("critical_strike_chance", 0) / 100.0
    crit = round(override_crit if override_crit is not None else min(100.0, (base_crit + flat_crit) * max(0.0, 1.0 + inc_crit / 100.0)), 2)
    phys_avg = (pmin + pmax) / 2.0
    other_avg = sum((low + high) / 2.0 for low, high in other_ranges.values())
    pdps = round(phys_avg * aps, 1)
    edps = round(other_avg * aps, 1)
    dps = round((phys_avg + other_avg) * aps, 1)
    if dps <= 0:
        return None
    return {
        "quality": item.quality,
        "physical": [pmin, pmax] if (pmin or pmax) else None,
        "added": other_ranges,
        "aps": aps,
        "crit": crit,
        "pdps": round(pdps),
        "edps": round(edps),
        "dps": round(dps),
    }


def _covered_defence_lines(active_keys: set[str]) -> set[str]:
    """A hybrid modifier like '% increased Armour and Evasion' is only omitted when every defence it raises has a baseline."""
    return {fam for fam, needs in DEFENCE_AFFECTED_BY.items() if needs <= active_keys}


def defence_stats(s: view.Subject, item: Item, base=None, *, allow_belt: bool = False) -> dict | None:
    """An armour piece's or shield's own Armour, Evasion, Energy Shield and Block chance, worked out as the game shows them."""
    base = base_row(s, item) if base is None else base
    if base is None:
        return None
    if base["item_class"] == "Belt" and not allow_belt:
        return None
    props = json.loads(base["properties"] or "{}")
    flat = {"ar": 0.0, "ev": 0.0, "es": 0.0}
    inc = {"ar": 0.0, "ev": 0.0, "es": 0.0}
    inc_block = 0.0
    for line in item.lines:
        if found := re.fullmatch(r"\+(\d+(?:\.\d+)?) to Armour", line):
            flat["ar"] += float(found.group(1))
        elif found := re.fullmatch(r"\+(\d+(?:\.\d+)?) to Evasion Rating", line):
            flat["ev"] += float(found.group(1))
        elif found := re.fullmatch(r"\+(\d+(?:\.\d+)?) to maximum Energy Shield", line):
            flat["es"] += float(found.group(1))
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Armour", line):
            inc["ar"] += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Evasion Rating", line):
            inc["ev"] += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Energy Shield", line):
            inc["es"] += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Armour and Evasion", line):
            val = float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
            inc["ar"] += val; inc["ev"] += val
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Armour and Energy Shield", line):
            val = float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
            inc["ar"] += val; inc["es"] += val
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Evasion and Energy Shield", line):
            val = float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
            inc["ev"] += val; inc["es"] += val
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Armour, Evasion and Energy Shield", line):
            val = float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
            inc["ar"] += val; inc["ev"] += val; inc["es"] += val
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Block chance", line):
            inc_block += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)

    has_base_def = any(k in props for k in ("armour", "evasion", "energy_shield", "block"))
    if not has_base_def and item.armour is None and item.evasion is None and item.energy_shield is None:
        return None
    q_mult = 1.0 + item.quality / 100.0
    values: dict[str, int] = {}
    for key, prop_name, explicit in (("ar", "armour", item.armour), ("ev", "evasion", item.evasion), ("es", "energy_shield", item.energy_shield)):
        raw = props.get(prop_name, 0)
        base_val = raw.get("min", 0) if isinstance(raw, dict) else raw
        computed = round((base_val + flat[key]) * max(0.0, 1.0 + inc[key] / 100.0) * q_mult) if (base_val or (has_base_def and flat[key])) else 0
        final = explicit if explicit is not None else computed
        if final > 0:
            values[key] = final
    block = round(props["block"] * max(0.0, 1.0 + inc_block / 100.0)) if props.get("block") else 0
    if not values and not block:
        return None
    return {
        "quality": item.quality,
        "ar": values.get("ar", 0),
        "ev": values.get("ev", 0),
        "es": values.get("es", 0),
        "total": sum(values.values()),
        "block": block,
    }


def _accessory_summary(item: Item, item_class: str) -> list[str]:
    """Quick at-a-glance totals on jewellery and belts: Life, total Elemental/Chaos Resistance, Spirit, Movement Speed, Charm Slots."""
    life = spirit = move = elem_res = chaos_res = 0.0
    charm_slots = item.charm_slots or 0
    for line in item.lines:
        if found := re.fullmatch(r"\+(\d+(?:\.\d+)?) to maximum Life", line):
            life += float(found.group(1))
        elif found := re.fullmatch(r"\+(\d+(?:\.\d+)?) to Spirit", line):
            spirit += float(found.group(1))
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% increased Movement Speed", line):
            move += float(found.group(1))
        elif found := re.fullmatch(r"Has (\d+) Charm Slots?", line):
            charm_slots = max(charm_slots, int(found.group(1)))
        elif found := re.fullmatch(r"([+-]\d+(?:\.\d+)?)% to (all Elemental|(?:Fire|Cold|Lightning|Chaos)(?: and (?:Fire|Cold|Lightning|Chaos))*) Resistances?", line):
            amt, target = float(found.group(1)), found.group(2)
            if target == "all Elemental":
                elem_res += amt * 3
            else:
                for el in ("Fire", "Cold", "Lightning"):
                    if el in target:
                        elem_res += amt
                if "Chaos" in target:
                    chaos_res += amt
    chips = []
    if item_class == "Belt" and charm_slots:
        chips.append(f"{charm_slots} charm {'slot' if charm_slots == 1 else 'slots'}")
    if move:
        chips.append(f"+{round(move)}% move")
    if life:
        chips.append(f"+{round(life)} Life")
    if spirit:
        chips.append(f"+{round(spirit)} Spirit")
    if elem_res:
        chips.append(f"{'+' if elem_res > 0 else ''}{round(elem_res)}% elem res")
    if chaos_res:
        chips.append(f"{'+' if chaos_res > 0 else ''}{round(chaos_res)}% chaos res")
    return chips


def flask_stats(s: view.Subject, item: Item, base=None) -> dict | None:
    """A flask's or charm's recovery, duration, charges per use and total uses, including quality and local modifiers."""
    base = base_row(s, item) if base is None else base
    if base is None:
        return None
    props = json.loads(base["properties"] or "{}")
    if "charges_max" not in props:
        return None
    inc_rec = inc_rate = inc_dur = inc_max = inc_used = flat_max = 0.0
    less_rec = less_dur = 0.0
    instant = False
    for line in item.lines:
        if line == "Instant Recovery":
            instant = True
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) (?:Life |Mana |Amount )?Recovered", line):
            inc_rec += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% less (?:Life |Mana |Amount )?Recovered", line):
            less_rec += float(found.group(1))
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Recovery rate", line):
            inc_rate += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Duration", line):
            inc_dur += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% less Duration", line):
            less_dur += float(found.group(1))
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) maximum [Cc]harges", line):
            inc_max += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)
        elif found := re.fullmatch(r"\+(\d+(?:\.\d+)?) to Maximum Charges", line, re.IGNORECASE):
            flat_max += float(found.group(1))
        elif found := re.fullmatch(r"(\d+(?:\.\d+)?)% (increased|reduced) Charges per use", line):
            inc_used += float(found.group(1)) * (1 if found.group(2) == "increased" else -1)

    q_mult = 1.0 + item.quality / 100.0
    raw_rec = props.get("life_per_use") or props.get("mana_per_use") or 0
    rec_kind = "Life" if props.get("life_per_use") else "Mana" if props.get("mana_per_use") else ""
    recovered = round(raw_rec * max(0.0, 1.0 + inc_rec / 100.0) * max(0.0, 1.0 - less_rec / 100.0) * q_mult) if raw_rec else 0
    base_dur = (props.get("duration") or 0) / 10.0
    if raw_rec:
        duration = 0.0 if instant else round(base_dur / max(0.1, 1.0 + inc_rate / 100.0), 1)
    else:
        duration = round(base_dur * max(0.0, 1.0 + inc_dur / 100.0) * max(0.0, 1.0 - less_dur / 100.0) * q_mult, 1)
    max_charges = math.floor((props["charges_max"] + flat_max) * max(0.0, 1.0 + inc_max / 100.0))
    per_use = max(1, math.floor(props["charges_per_use"] * max(0.0, 1.0 + inc_used / 100.0)))
    uses = max_charges // per_use if per_use else 0
    per_sec = round(recovered / duration) if recovered and duration > 0 else None
    return {
        "quality": item.quality,
        "recovered": recovered or None,
        "kind": rec_kind,
        "instant": instant,
        "per_sec": per_sec,
        "duration": duration,
        "charges_per_use": per_use,
        "charges_max": max_charges,
        "uses": uses,
    }


def picture(s: view.Subject, item: Item, base=None) -> art.Picture | None:
    if found := art.find(s.db, s.version, item.name if item.rarity == "UNIQUE" else item.base):
        return found
    row = base_row(s, item) if base is None else base
    return art.find(s.db, s.version, row["name"]) if row else None


def _resolve_socket(s: view.Subject, sock, by_id: dict | None = None) -> tuple[str, art.Picture | None]:
    if sock.kind == "rune":
        name = sock.name
        if not name and sock.id:
            row = by_id.get(sock.id) if by_id is not None else s.db.execute("SELECT name FROM bases WHERE version = ? AND id = ?", (s.version, sock.id)).fetchone()
            name = row["name"] if row else sock.id.rsplit("/", 1)[-1]
        return name, art.find(s.db, s.version, name) if name else None
    if sock.kind == "jewel":
        pic = art.find(s.db, s.version, sock.name if sock.rarity == "UNIQUE" else sock.base) or art.find(s.db, s.version, sock.base)
        return sock.name, pic
    return "", None


def socket_pictures(s: view.Subject, item: Item) -> list[art.Picture]:
    return [pic for sock in item.sockets if (pic := _resolve_socket(s, sock)[1]) is not None]


def _shown_sockets(s: view.Subject, item: Item, by_id: dict | None = None) -> list[dict]:
    out = []
    for sock in item.sockets:
        name, pic = _resolve_socket(s, sock, by_id)
        out.append({
            "kind": sock.kind,
            "name": name,
            "base": sock.base if sock.base and sock.base != name else "",
            "url": view._url(s, pic.path) if pic else None,
            "lines": sock.lines if sock.kind == "jewel" else item.added if sock.kind == "rune" else [],
        })
    return out


def class_words(item_class: str) -> str:
    return CLASS_WORDS.get(item_class) or item_class.replace(" Hand ", "-handed ").lower()


def _kind(item_class: str) -> str:
    """The item class, if the trade site can search for it."""
    return item_class if item_class in trade.CATEGORIES else ""


def _beyond(s: view.Subject, base) -> int | None:
    """The level a base needs, when that is more than you will have soon."""
    required = (json.loads(base["requirements"] or "null") or {}).get("level", 0)
    return required if s.reach is not None and required > s.reach else None


def _own_level(s: view.Subject, base) -> int | None:
    """Cap at the character's reach, or if this specific base needs a higher level, cap at that next closest usable level."""
    if s.reach is None:
        return None
    beyond = _beyond(s, base)
    return beyond if beyond is not None else s.reach


def similar(s: view.Subject, item: Item, codes: Callable[[str | None], dict[str, int]],
            weapon: dict | None = None, base=None, defence: dict | None = None) -> dict | None:
    """Searches for items like this one. At 100% it is the same base, below that anything worn in the same place that you can use.
    For a rare or magic weapon or armour piece, its own DPS or defences replace the local rolls that produced them."""
    base = base_row(s, item) if base is None else base
    if base is None:
        return None
    weapon = weapon_stats(s, item, base) if weapon is None else weapon
    defence = defence_stats(s, item, base) if defence is None else defence
    kind = _kind(base["item_class"])
    use_dps = bool(weapon and item.rarity != "UNIQUE" and kind)
    use_def = bool(not use_dps and defence and item.rarity != "UNIQUE" and kind)
    def_keys = {k for k in ("ar", "ev", "es", "block") if defence and defence.get(k, 0) > 0} if use_def else set()
    omitted = WEAPON_DAMAGE_LINES if use_dps else _covered_defence_lines(def_keys) if use_def else set()
    own_lines = [line for line in item.own if trade.family(line) not in omitted] if omitted else item.own
    known = codes(base["pool"])
    mods = trade.wanted(own_lines, known, unique_values.inverted_codes(known))
    dps = weapon["dps"] if use_dps else None
    pdps = weapon["pdps"] if use_dps and not weapon["edps"] else None
    eq_def = {k: defence[k] for k in def_keys} if use_def else {}

    def link_level(share: int) -> int | None:
        if item.rarity == "UNIQUE" or share == 100 or not kind or (not mods and not use_dps and not use_def):
            return _own_level(s, base)
        return s.reach

    def link(share: int) -> str:
        cap = link_level(share)
        if item.rarity == "UNIQUE":
            return trade.similar(s.league, share, mods, cap, name=item.name, base=base["name"])
        if share == 100 or not kind or (not mods and not use_dps and not use_def):
            return trade.similar(s.league, share, mods, cap, base=base["name"], dps=dps, pdps=pdps, **eq_def)
        return trade.similar(s.league, share, mods, cap, item_class=kind, dps=dps, pdps=pdps, **eq_def)

    return {"mods": len(mods), "dps": weapon["dps"] if use_dps else None,
            "defence": eq_def if use_def else None,
            "links": {share: {"url": link(share), "needs": trade.needed(share, len(mods)), "max_level": link_level(share)} for share in SHARES}}


def _shown(s: view.Subject, item: Item | None, codes: Callable, base=None, by_id: dict | None = None) -> dict | None:
    if item is None:
        return None
    base = base_row(s, item) if base is None else base
    item_class = base["item_class"] if base else ""
    unique, found = item.rarity == "UNIQUE", picture(s, item, base)
    weapon = weapon_stats(s, item, base)
    defence = None if weapon else defence_stats(s, item, base)
    flask = None if (weapon or defence) else flask_stats(s, item, base)
    summary = _accessory_summary(item, item_class) if not weapon and not flask else []
    # Enchantments not attached to a rune socket are corruption enchantments on a corrupted item. Keep them out of the rune
    # section so the card can name them for what they are. The guide is curated separately from the game facts.
    corrupted_lines = list(dict.fromkeys(item.enchanted)) if unique and "Corrupted" in item.lines else []
    parts = {"added": [line for line in item.added if line not in corrupted_lines], "base": item.built_in,
             "own": [line for line in item.own if line not in modifiers.FLAGS], "corrupted": corrupted_lines} if unique else None
    intrinsic = [line for name, lines in (parts or {}).items() if name != "corrupted" for line in lines]
    notes = unique_values.highlights(item.name, intrinsic) if unique else {}
    notes |= unique_values.corrupted_highlights(corrupted_lines)
    # A unique's own lines are not modifiers of a rare, but some of them are still wordings the trade site can search for.
    # Mark those so they can be selected; the rest would only be "not searched for".
    plannable = list(dict.fromkeys(
        line for lines in (parts or {}).values() for line in lines
        if base and (trade.wanted([line], codes(base["pool"])) or anoints.searchable(line))
    )) if unique else []
    anointed = anoints.details(item.added)
    return {"name": item.name, "base": item.base if item.base != item.name else "", "rarity": item.rarity.title(),
            "kind": "unique" if unique else "base", "url": view._url(s, found.path) if found else None,
            "weapon": weapon, "defence": defence, "flask": flask, "summary": summary,
            "sockets": _shown_sockets(s, item, by_id),
            "similar": similar(s, item, codes, weapon, base, defence),
            "class": item_class, "class_words": class_words(item_class) if item_class else "",
            "type": base["name"] if base else "",
            "item_level": item.item_level, "needs_level": item.needs_level or None,
            "flags": [line for line in item.lines if line in modifiers.FLAGS],
            # A unique's modifiers are only here. Those of any other item are rows of their own.
            "parts": parts, "plannable": plannable, "highlights": notes, "anoints": anointed}


def _amount(lines: list[str]) -> str:
    """Only what differs from one item to the next: "+154", "32 to 47"."""
    return ", ".join(" ".join(AMOUNT.findall(line)) for line in lines if AMOUNT.search(line)) or "Yes"


def _label(lines: list[str]) -> str:
    return " and ".join(re.sub(trade.NUMBER, "#", line) for line in lines)


def _cell(lines: list[str], mod: modifiers.Mod | None = None) -> dict:
    return {"lines": lines, "amount": _amount(lines), **({"tier": mod.tier, "tiers": mod.tiers, "level": mod.level, "hard": mod.hard, "about": mod.about} if mod else {})}


def _row(wording: str, cells: list[dict | None], generation: str, source: str = "") -> dict:
    first = next(cell for cell in cells if cell)
    return {"id": f"{generation}/{wording}", "text": _label(first["lines"]), "generation": generation, "source": source,
            "count": sum(cell is not None for cell in cells[1:]), "hard": max(cell.get("hard", 0) for cell in cells if cell), "cells": cells}


def _modifier_rows(read: list[list[modifiers.Mod]]) -> list[dict]:
    """One row for each modifier anyone has. What most of the others have comes first, then what is hardest to get."""
    rows = []
    for key in dict.fromkeys((mod.wording, mod.generation, mod.source) for mods in read for mod in mods):
        cells = []
        for mods in read:
            same = [mod for mod in mods if (mod.wording, mod.generation, mod.source) == key]
            # Now and then an item has one twice, such as a crafted one on top of its own
            cells.append(_cell([line for mod in same for line in mod.lines], min(same, key=lambda mod: mod.tier or 0)) if same else None)
        rows.append(_row(key[0], cells, key[1], key[2]))
    return sorted(rows, key=lambda row: (-row["count"], -row["hard"], row["generation"], row["text"]))


def _plain_rows(lines: list[list[str]], generation: str) -> list[dict]:
    rows = []
    for wording in dict.fromkeys(trade.family(line) for own in lines for line in own):
        cells = [[line for line in own if trade.family(line) == wording] for own in lines]
        rows.append(_row(wording, [_cell(found) if found else None for found in cells], generation))
    return sorted(rows, key=lambda row: -row["count"])


def _price(s: view.Subject, row: dict, items: list[dict | None], bases: list, codes: Callable) -> str | None:
    """A search for this modifier alone, at least as strong as the weakest of the others has it. The site shows what that costs."""
    having = [(at, trade.wanted(cell["lines"], codes(bases[at]["pool"]))) for at, cell in enumerate(row["cells"]) if cell and bases[at]]
    having = [(at, mods) for at, mods in having if mods and len(mods) == len(row["cells"][at]["lines"]) and _kind(items[at]["class"])]
    if not having:
        return None
    at, mods = min([one for one in having if one[0]] or having, key=lambda one: sum(mod.amount or 0 for mod in one[1]))
    return trade.similar(s.league, 100, mods, s.reach, item_class=items[at]["class"])


def compare(s: view.Subject, people: list[Character], slots: tuple[str, ...]) -> list[dict]:
    """Each slot anyone fills, with a row for each modifier. The first person is the main character."""
    codes = cache(lambda pool: trade.codes(s.db, s.version, pool))
    kinds = cache(lambda pool: modifiers.kinds(s.db, s.version, pool))
    index = base_lookup(s)
    found = []
    for slot in slots:
        worn = [one.gear.get(slot) for one in people]
        if not any(worn):
            continue
        bases = [base_row(s, item, index) if item else None for item in worn]
        items = [_shown(s, item, codes, base, index[0]) for item, base in zip(worn, bases)]
        plain = [item if item and item.rarity != "UNIQUE" else None for item in worn]       # a unique's modifiers are nowhere else
        rows = _modifier_rows([modifiers.read(item.made, kinds(base["pool"])) if item and base else [] for item, base in zip(plain, bases)])
        for row in rows:
            row["price"] = _price(s, row, items, bases, codes)
        found.append({"slot": slot, "items": items, "wearers": sum(item is not None for item in plain[1:]), "rows": rows,
                      "built_in": _plain_rows([item.built_in if item else [] for item in plain], "base"),
                      "added": _plain_rows([item.added if item else [] for item in plain], "added")})
    return found


def plan(s: view.Subject, share: int, base: str, only_base: bool, mods: list[tuple[list[tuple[list[str], str]], bool]],
         *, dps: float | None = None, pdps: float | None = None,
         ar: float | None = None, ev: float | None = None, es: float | None = None, block: float | None = None,
         unique: str = "", corrupted: bool | None = None, quality: int | None = None, open_sockets: int | None = None) -> dict:
    """The search for an item someone put together. Each place on it has one modifier, or several when any of them will do, and whether the
    item must have it. A modifier is its lines and the base it was seen on, which settles what its wording means. The item needs this
    share of the places, and always those with a choice. When a weapon DPS or armour defence baseline is set, local rolls covered by that
    equipment filter are left out of the modifier count unless marked must-have or part of an 'or' choice."""
    @cache
    def named(name: str):
        row = s.db.execute("SELECT name, item_class, pool, requirements FROM bases WHERE version = ? AND name = ? ORDER BY pool IS NULL LIMIT 1", (s.version, name)).fetchone()
        if row is None:
            raise KeyError(name)
        return row, trade.codes(s.db, s.version, row["pool"])

    row, _ = named(base)
    inverted = unique_values.inverted_codes(trade.codes(s.db, s.version, row["pool"]))
    has_dps = bool((dps and dps > 0) or (pdps and pdps > 0))
    active_def = {k for k, v in (("ar", ar), ("ev", ev), ("es", es), ("block", block)) if v and v > 0}
    covered = (WEAPON_DAMAGE_LINES if has_dps else set()) | _covered_defence_lines(active_def)
    kind, found, must, either, left_out, by_dps = _kind(row["item_class"]), [], set(), [], [], []
    for choices, needed in mods:
        if covered and not needed and len(choices) == 1 and all(trade.family(line) in covered for line in choices[0][0]):
            by_dps += choices[0][0]
            continue
        known = []
        for lines, seen_on in choices:
            kept = [line for line in lines if not (covered and not needed and len(choices) == 1 and trade.family(line) in covered)]
            by_dps += [line for line in lines if line not in kept]
            anointed = anoints.trade_stats(kept)
            searched = [trade.wanted([line], named(seen_on or base)[1], inverted, anointed) for line in kept]
            left_out += [line for line, mod in zip(kept, searched) if not mod]
            if any(searched):
                known.append([one for mod in searched for one in mod])
        if len(known) > 1:
            either.append(known)
        elif known:
            found += known[0]
            must |= {mod.stat or mod.code for mod in known[0] if needed}
    wanted, exact = trade.together(found), only_base or not kind
    cap = _own_level(s, row) if exact else s.reach
    unique = unique.strip()
    url = trade.planned(s.league, share, [mod for mod in wanted if (mod.stat or mod.code) in must], [mod for mod in wanted if (mod.stat or mod.code) not in must],
                        cap, either=either, dps=dps, pdps=pdps, ar=ar, ev=ev, es=es, block=block,
                        **({"base": row["name"]} if exact or unique else {"item_class": kind}),
                        name=unique, corrupted=corrupted, quality=quality, open_sockets=open_sockets)
    return {"url": url, "mods": len(wanted) + len(either), "needs": max(len(must) + len(either), trade.needed(share, len(wanted) + len(either))),
            "left_out": left_out, "by_dps": by_dps, "dps": dps, "pdps": pdps, "ar": ar, "ev": ev, "es": es, "block": block,
            "only": row["name"] if exact else "", "needs_level": _beyond(s, row) if exact else None, "max_level": cap}
