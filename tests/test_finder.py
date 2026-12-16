import json

import pytest

from radar import builds, facts, finder
from radar.db import connect
from test_facts import sample


def data():
    files = {name: json.loads(content) for name, content in sample().items()}
    sword = files["base_items"]["sword"]
    sword["properties"] = {"attack_time": 1000, "physical_damage_min": 50, "physical_damage_max": 150}
    for key, name, changes in (
        ("plain", "Plain Sword", {"implicits": [], "properties": {"attack_time": 500, "physical_damage_min": 50, "physical_damage_max": 150}}),
        ("variant", "Runeforged Test Sword", {}),
        ("SwordUnique1", "Only A Unique", {}),
        ("buckler", "Test Buckler", {"item_class": "Buckler", "implicits": ["BucklerImplicitDisplayParry1"], "properties": {}}),
    ):
        files["base_items"][key] = {**sword, "name": name, **changes}
        pool = "Bucklers" if key == "buckler" else "Two Hand Swords"
        files["mods_by_base"].setdefault(pool, {}).setdefault(f"{key},default", {
            "bases": [key], "mods": {"prefix": {"Phys": {"Phys8": 82, "Phys1": 1}}}})
    files["mods"]["BucklerImplicitDisplayParry1"] = files["mods"]["SwordImplicitGrantsTwoHandParry1"]
    for skill in ("ParryPlayer", "ParrySwordTwoHandPlayer"):
        files["skills"][skill] = {"active_skill": {"description": "Block a blow.\nInflicts [ParriedDebuff|Parried] on Hit"},
                                  "per_level": {}, "stat_sets": []}
        files["skill_gems"][f"gem-{skill}"] = {**files["skill_gems"]["gem"], "grants_skills": [skill]}
    return {name: json.dumps(content).encode() for name, content in files.items()}


@pytest.fixture
def db():
    db = connect(":memory:")
    facts.import_files(db, "1.0", data())
    for item_id, name, text in (
        ("Greentusk Test Sword", "Greentusk", "Engage applies Parried on Hit"),
        ("Greentusk Runeforged Test Sword", "Greentusk", "Engage applies Parried on Hit"),
        ("Moss Plain Sword", "Moss", "Enemies resist Parried"),
    ):
        db.execute("INSERT INTO unique_texts VALUES (?, ?, ?, 'now')", (item_id, name, text))
    return db


def build(*wants, gear=("Two Hand Sword", "Buckler")):
    return builds.Build.model_validate({
        "name": "T", "key": {"skill": "EvisceratePlayer", "ascendancy": "Duelist1"}, "character": "C", "reviewed_for": "1.0", "summary": "S", "gear": list(gear),
        "jobs": [{"id": "j", "name": "J", "why": "W", "wants": list(wants), "options": [
            {"name": "O", "gives": "G", "needs": ["N"], "evidence": [{"keyword": "ParriedDebuff", "says": "Attack"}]}]}]})


PARRY = {"name": "Parry", "because": "B", "finds": ["Inflicts Parried on Hit", "applies Parried"]}


def test_routes_are_found_from_the_rules_alone(db):
    found = finder.find(db, "1.0", build(PARRY))
    assert [(m.kind, m.names) for m in found] == [
        ("built-in", ["Test Buckler"]), ("built-in", ["Test Sword"]), ("unique", ["Greentusk"])]
    assert found[0].via == "Block a blow. / Inflicts Parried on Hit"
    assert found[2].item_id == "Greentusk Test Sword"


def test_gear_the_build_cannot_wear_is_left_out(db):
    found = finder.find(db, "1.0", build(PARRY, gear=["Buckler"]))
    assert [m.names for m in found] == [["Test Buckler"]]


def test_variants_and_unique_only_bases_are_not_drops_to_look_for(db):
    assert {b.name for b in finder.droppable_bases(db, "1.0")} == {"Test Sword", "Plain Sword", "Test Buckler"}


def test_modifiers_show_the_best_tier_and_respect_skip(db):
    want = {"name": "P", "because": "B", "finds": ["Physical Damage"], "classes": ["Two Hand Sword"]}
    (match, corrupted) = finder.find(db, "1.0", build(want))
    assert (match.text, match.item_level, match.names) == ("170% increased Physical Damage", 82, ["Two Hand Sword"])
    assert corrupted.text.endswith("(only by corrupting)")
    assert finder.find(db, "1.0", build({**want, "skip": ["increased"]})) == []


def test_strongest_counts_speed_as_well_as_damage(db):
    want = {"name": "S", "because": "B", "strongest": 1, "classes": ["Two Hand Sword"]}
    (match,) = finder.find(db, "1.0", build(want))
    assert match.names == ["Plain Sword"] and "(200)" in match.text


def test_a_drop_only_offers_what_its_level_allows(db):
    record = build({"name": "P", "because": "B", "finds": ["Physical Damage"]})
    base = next(b for b in finder.droppable_bases(db, "1.0") if b.name == "Test Sword")
    low, high = (finder.rollable(db, "1.0", record, base, level) for level in (50, 82))
    assert [(text, level, top) for _, _, text, level, top in low] == [("40% increased Physical Damage", 1, 82)]
    assert high[0][3] == 82


def test_a_want_must_say_what_to_look_for():
    with pytest.raises(ValueError):
        build({"name": "P", "because": "B"})
