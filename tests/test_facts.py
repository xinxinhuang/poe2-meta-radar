import json

import pytest

from radar import facts
from radar.db import connect, current_version


def place(number, radius, position, *links, bends=None):
    return {"hash": number, "radius": radius, "position_clockwise": position, "connections": list(links), "splines": bends or [0] * len(links)}


# A start, two small passives on a ring, a notable inside it, and a keystone in another group
TREE = {
    "passives": {
        "1": {"id": "start", "name": "DUELIST"},
        "2": {"id": "small_a", "name": "Damage"},
        "3": {"id": "small_b", "name": "Damage"},
        "4": {"id": "big", "name": "Overwhelm", "is_notable": True, "stats": {"damage": 25}},
        "5": {"id": "key", "name": "Giant's Blood", "is_keystone": True, "stats": {"giants_blood": 1}},
        "7": {"id": "Third", "name": "Manifold Master", "ascendancy": "Duelist1", "stats": {"third_set": 1}},
    },
    "groups": [
        {"x": 0, "y": 0, "passives": [place(1, 0, 0, 2), place(7, 0, 0)]},
        {"x": 0, "y": 500, "passives": [place(2, 1, 0, 3, 4), place(3, 1, 1, 5, 7, bends=[-1, 0]), place(4, 0, 0)]},
        {"x": 900, "y": 500, "passives": [place(5, 0, 0)]},
    ],
    "orbit_radii": [0, 100], "skills_per_orbit": [1, 4], "roots": [1],
}


def sample(**changes):
    sword = {"name": "Test Sword", "item_class": "Two Hand Sword", "domain": "item", "release_state": "released",
             "drop_level": 79, "tags": ["sword"], "implicits": ["SwordImplicitGrantsTwoHandParry1", "Mystery"],
             "properties": {"attack_time": 833}, "requirements": {"level": 79}}
    mod = {"domain": "item", "generation_type": "prefix", "type": "Phys", "stats": []}
    files = {
        "base_items": {"sword": sword},
        "mods": {
            "Phys1": {**mod, "name": "Heavy", "required_level": 1, "text": "40% increased [Physical] Damage"},
            "Phys8": {**mod, "name": "Merciless", "required_level": 82, "text": "170% increased [Physical] Damage"},
            "SwordImplicitGrantsTwoHandParry1": {**mod, "name": "", "generation_type": "unique", "required_level": 1},
            "Mystery": {**mod, "name": "", "generation_type": "unique", "required_level": 1,
                        "stats": [{"id": "odd_stat", "min": 5, "max": 5}]},
        },
        "mods_by_base": {"Two Hand Swords": {"sword,default": {
            "bases": ["sword"], "mods": {"prefix": {"Phys": {"Phys8": 82, "Phys1": 1}}, "corrupted": {"Phys": {"Phys1": 1}}}}}},
        "skill_gems": {"gem": {"base_item": {"display_name": "Engage", "release_state": "released"}, "gem_type": "active",
                               "grants_skills": ["EngagePlayer"], "tags": ["attack", "sword"], "recommended_supports": ["support"]},
                       "support": {"base_item": {"display_name": "Big Hit", "release_state": "released"}, "gem_type": "support"}},
        "skills": {"EngagePlayer": {
            "active_skill": {"description": "Hits a [ParriedDebuff|Parried] enemy."},
            "per_level": {"1": {"costs": {"Mana": 10}}, "2": {"costs": {"Mana": 11}}},
            "stat_sets": [{"static": {"stat_text": {"a": "Knocks Back\nEnemies"}},
                           "per_level": {"1": {"stat_text": {"b": "Grants 1"}}, "2": {"stat_text": {"b": "Grants 1"}},
                                         "10": {"stat_text": {"b": "Grants 2"}}}}]}},
        "keywords": {"ParriedDebuff": {"term": "Parried", "definition": "Takes 50% more [Attack] Damage"}},
        "passive_skill_trees/Default": TREE,
        "uniques": {"u": {"id": "Greentusk", "name": "Greentusk", "item_class": "Sword"}},
    }
    return {name: json.dumps(changes.get(name, content)).encode() for name, content in files.items()}


@pytest.fixture
def db():
    return connect(":memory:")


def test_base_shows_built_in_modifiers_and_top_tiers(db):
    facts.import_files(db, "1.0", sample())
    base = facts.describe_base(db, "1.0", "sword")
    assert base.built_in == ["Grants skill: Parry (two-handed) (our wording)", "odd_stat 5 (no game text)"]
    assert [(t.generation, t.item_level, t.text) for t in base.top_tiers] == [
        ("prefix", 82, "170% increased Physical Damage")]


@pytest.mark.parametrize("broken", [
    {"base_items": {"sword": {"name": "Only a name"}}},
    {"mods": {}},
    {"mods_by_base": {"Swords": {"x": {"bases": ["sword"], "mods": {"prefix": {"F": {"Missing": 1}}}}}}},
])
def test_bad_data_leaves_the_last_good_copy_alone(db, broken):
    facts.import_files(db, "1.0", sample())
    with pytest.raises(facts.ImportRefused):
        facts.import_files(db, "1.1", sample(**broken))
    assert current_version(db) == "1.0"
    assert facts.describe_base(db, "1.0", "sword").name == "Test Sword"


def test_versions_are_kept_side_by_side(db):
    facts.import_files(db, "1.0", sample())
    facts.import_files(db, "1.1", sample())
    assert current_version(db) == "1.1"
    assert db.execute("SELECT count(*) FROM bases").fetchone()[0] == 2


def test_update_skips_a_version_we_have(db):
    class FakeCollector:
        asked = []

        def fetch(self, source, path=""):
            self.asked.append(path)
            return sample()[path.removesuffix(".min.json")] if path else b"<title>RePoE - PoE2 version 1.0.0.4</title>"

    collector = FakeCollector()
    assert facts.update(collector, db) == ("1.0.0.4", True)
    collector.asked.clear()
    assert facts.update(collector, db) == ("1.0.0.4", False)
    assert collector.asked == [""]


def test_wording_is_added_to_a_version_imported_before_we_kept_it(db):
    class FakeCollector:
        def fetch(self, source, path=""):
            return sample()[path.removesuffix(".min.json")] if path else b"<title>RePoE - PoE2 version 1.0</title>"

    facts.import_files(db, "1.0", sample())
    before = db.execute("SELECT * FROM game_texts ORDER BY kind").fetchall()
    db.execute("DELETE FROM game_texts")
    db.commit()
    assert facts.update(FakeCollector(), db) == ("1.0", True)
    assert db.execute("SELECT * FROM game_texts ORDER BY kind").fetchall() == before
    assert db.execute("SELECT count(*) FROM bases").fetchone()[0] == 1


def test_skill_wording_names_the_level_each_rule_starts_at(db):
    facts.import_files(db, "1.0", sample())
    text = db.execute("SELECT text FROM game_texts WHERE id = 'EngagePlayer'").fetchone()[0]
    assert text.split("\n") == [
        "Hits a Parried enemy.", "Knocks Back / Enemies", "Level 1: Grants 1", "Level 10: Grants 2",
        "Level 1: Costs 10 Mana", "Level 2: Costs 11 Mana", "Gem tags: attack, sword", "Recommended supports: Big Hit"]


def test_search_prefers_an_exact_name(db):
    facts.import_files(db, "1.0", sample())
    assert len(facts.find_bases(db, "1.0", "test sword")) == 1
    assert len(facts.find_bases(db, "1.0", "SWORD")) == 1
    assert facts.find_bases(db, "1.0", "axe") == []


def test_game_markup_is_cleaned():
    assert facts.clean_text("[ParriedDebuff|Parried] and [Physical]") == "Parried and Physical"
