"""The passive tree: its shape from the game files, and what the published trees take from it."""

import json
from copy import deepcopy

import pytest

from radar import builds, facts, view, web
from radar.db import connect
from test_builds import RECORD, record
from test_facts import TREE, sample
from test_web import client  # noqa: F401, the app with the sample data

CLAIM = {"gives": "25% more damage", "highlights": ["25%"]}
PASSIVES = {
    "nodes": [
        {**CLAIM, "name": "Overwhelm", "passive": "big", "evidence": [{"passive": "big", "says": "damage 25"}]},
        {**CLAIM, "name": "Giant's Blood", "passive": "key", "evidence": [{"passive": "key", "says": "giants_blood 1"}]},
    ],
    "amulet": {**CLAIM, "name": "Giant's Blood", "passive": "key", "evidence": [{"passive": "key", "says": "giants_blood 1"}],
               "emotions": ["Ire", "Guilt", "Greed"], "recipe": {"name": "R", "url": "https://r.example", "read": "today"},
               "seen_in": [{"name": "S", "url": "https://s.example", "read": "today"}]},
    "trees": [{"name": "One", "url": "https://one.example", "read": "today", "level": 80, "main": [2], "sets": {
        1: {"holds": "Two swords", "nodes": [4]}, 2: {"holds": "A talisman"}}}],
}


@pytest.fixture
def db():
    db = connect(":memory:")
    facts.import_files(db, "1.0", sample())
    return db


def with_passives(change=lambda passives: None):
    def apply(data):
        data["passives"] = deepcopy(PASSIVES)
        change(data["passives"])
    return apply


def test_passives_are_placed_and_joined_like_in_the_game(db):
    tree = view.tree_layout(db, "1.0")
    assert {node[0]: tuple(node[1:]) for node in tree["nodes"]} == {
        1: (0, 0, "start", "DUELIST"), 2: (0, 400, "small", "Damage"), 3: (100, 500, "small", "Damage"),   # a quarter turn clockwise
        4: (0, 500, "notable", "Overwhelm"), 5: (900, 500, "keystone", "Giant's Blood")}                   # and no ascendancy
    assert sorted(map(tuple, tree["links"])) == [(1, 2, 0), (2, 3, 100), (2, 4, 0), (3, 5, -100)]


def test_the_tree_is_added_to_a_version_imported_before_we_kept_it(db):
    class Site:
        asked = []

        def fetch(self, source, path=""):
            self.asked.append(path)
            return b"<title>RePoE version 1.0</title>" if not path else json.dumps(TREE).encode()

    with db:
        db.execute("DELETE FROM passive_nodes")
        db.execute("DELETE FROM passive_links")
        db.execute("DELETE FROM ascendancy_nodes")
    assert facts.update(Site(), db) == ("1.0", True) and len(view.tree_layout(db, "1.0")["nodes"]) == 5
    assert facts.update(Site(), db) == ("1.0", False) and Site.asked.count("passive_skill_trees/Default.min.json") == 1


@pytest.mark.parametrize("change", [
    lambda tree: tree.pop("groups"),
    lambda tree: tree["passives"].pop("5"),
    lambda tree: tree["groups"][1]["passives"][0].update(radius=9),
    lambda tree: tree["groups"][1]["passives"][0].update(splines=[0]),
])
def test_a_changed_tree_is_refused(db, change):
    tree = deepcopy(TREE)
    change(tree)
    with pytest.raises(facts.ImportRefused):
        facts.import_files(db, "1.1", sample(**{"passive_skill_trees/Default": tree}))
    assert db.execute("SELECT count(*) FROM game_versions").fetchone()[0] == 1


def test_passive_claims_are_checked_and_lost_ones_are_reported(db, tmp_path):
    report = builds.review(db, "1.0", record(tmp_path, with_passives()))
    assert [passive.name for passive, _ in report.passives] == ["Overwhelm", "Giant's Blood", "Giant's Blood"]
    assert not [problem for problem in report.problems if "Passive" in problem]
    lost = builds.review(db, "1.0", record(tmp_path, with_passives(lambda p: p["trees"][0]["main"].append(99)))).problems
    assert any("One: 1 of its passives are no longer on the tree" in problem for problem in lost)
    gone = builds.review(db, "1.0", record(tmp_path, with_passives(lambda p: p["nodes"][0].update(passive="Nothing")))).problems
    assert any("passive Nothing is not on the tree" in problem for problem in gone)


@pytest.mark.parametrize("change", [
    lambda p: p["trees"][0]["main"].append(4),                       # also listed under weapon set 1
    lambda p: p["trees"][0]["sets"].update({4: {"holds": "Too many"}}),
    lambda p: p["nodes"][0].update(evidence=[]),
    lambda p: p["amulet"].update(emotions=["Only one"]),
    lambda p: p.update(trees=[]),
])
def test_a_tree_that_cannot_be_right_is_refused(tmp_path, change):
    with pytest.raises(builds.BuildInvalid):
        record(tmp_path, with_passives(change))


def test_the_page_says_where_each_passive_is(client, monkeypatch, tmp_path):  # noqa: F811
    own = {**deepcopy(RECORD), "passives": deepcopy(PASSIVES)}
    monkeypatch.setattr(web.builds, "load", lambda file: builds.Build.model_validate(own))
    shown = client.get("/api/build").json()
    overwhelm, blood = shown["passives"]["nodes"]
    assert overwhelm["taken"] == [{"set": 1, "steps": 2, "extra": 0}] and overwhelm["kind"] == "notable"
    assert blood["taken"] == [{"set": None, "steps": None, "extra": 2}]      # past the other small passive
    assert shown["passives"]["amulet"]["emotions"][0] == {"name": "Ire", "url": None, "exalted": None}
    tree = shown["passives"]["trees"][0]
    assert tree["start"] == [1] and tree["main"] == [2] and [s["nodes"] for s in tree["sets"]] == [[4], []]
    assert {row["what"] for row in shown["data_sources"]} >= {"The passive tree", "The amulet recipe"}
    assert len(client.get("/api/tree").json()["nodes"]) == 5
