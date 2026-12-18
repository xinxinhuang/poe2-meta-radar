"""Your own character: reading a Path of Building code, keeping it, and comparing it."""

import base64
import zlib
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from radar import builds, catalog, character, gear, trade, web
from radar.paths import BUILDS_DIR
from test_builds import RECORD
from test_tree import PASSIVES
from test_web import client  # noqa: F401, the app with the sample data

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


def export(level=65, nodes="1,2", set1="", items="", slots="", skills="", stats="", root="PathOfBuilding2", before=""):
    return f"""{before}<{root}><Build level="{level}" className="Duelist" ascendClassName="Master at Arms">{stats}</Build>
      <Tree activeSpec="2"><Spec nodes="9"/><Spec nodes="{nodes}" ascendancyInternalId="Duelist1"><WeaponSet1 nodes="{set1}"/></Spec></Tree>
      <Items activeItemSet="1">{items}<ItemSet id="1">{slots}</ItemSet></Items>
      <Skills activeSkillSet="1"><SkillSet id="1">{skills}</SkillSet></Skills></{root}>"""


def pack(text):
    return base64.urlsafe_b64encode(zlib.compress(text.encode())).decode().rstrip("=")


def gem(name, level=1, support=False, **more):
    kind = "SupportGem" if support else "SkillGem"
    rest = " ".join(f'{key}="{value}"' for key, value in more.items())
    return f'<Gem gemId="Metadata/Items/Gems/{kind}{name}" skillId="{name}Player" nameSpec="{name}" level="{level}" {rest}/>'


GREENTUSK = "<Item id=\"{}\">Rarity: UNIQUE\nGreentusk\nSanctuary Sword\nItem Level: 11\nImplicits: 1\n{{enchant}}{{rune}}Parried lasts longer\nAdds 11 to 15 Physical Damage</Item>"


def test_a_character_is_read_from_its_code():
    you = character.read(pack(export(
        nodes="1,2,4", set1="4",
        items=GREENTUSK.format(7) + "<Item id=\"8\">Rarity: RARE\nRune Rosary\nSolar Amulet\nImplicits: 1\n{enchant}Allocates Bestial Rage</Item>",
        slots='<Slot name="Weapon 1 Set 3" itemId="7"/><Slot name="Amulet" itemId="8"/><Slot name="Ring 1" itemId="0"/>',
        skills=f'<Skill enabled="true">{gem("Eviscerate", 18)}{gem("Momentum", support=True)}{gem("Off", support=True, enabled="false")}</Skill>'
               f'<Skill enabled="false">{gem("Unused")}</Skill><Skill>{gem("PlayerDefaultSword")}</Skill>',
        stats='<PlayerStat stat="ColdResist" value="41"/>')))
    assert (you.level, you.ascendancy, you.main, you.sets) == (65, "Master at Arms", [1, 2], {1: [4]})   # the tree in use, not the first
    assert you.uniques == ["Greentusk"] and you.gear["Weapon 1 Set 3"].lines == ["Parried lasts longer", "Adds 11 to 15 Physical Damage"]
    assert set(you.gear) == {"Weapon 1 Set 3", "Amulet"} and you.instilled == "Bestial Rage"
    assert [(skill.name, skill.level, skill.quality, [gem.name for gem in skill.supports]) for skill in you.skills] == [("Eviscerate", 18, 0, ["Momentum"])]
    assert you.stats == {"ColdResist": 41}


@pytest.mark.parametrize("code, message", [
    ("", "Paste a Path of Building code"),
    ("https://pobb.in/abc", "That is a link"),
    ("hello world", "not a Path of Building code"),
    ("x" * 600_000, "far longer"),
    (pack(export())[:-20], "cut short|not a Path of Building code"),
    (pack(export(root="PathOfBuilding")), "Path of Exile 1"),
    (pack("<Other/>"), "not a Path of Building export"),
    (pack("<PathOfBuilding2/>"), "no character"),
    (pack("<broken"), "damaged"),
    (pack(export(level="many")), "format"),
    (pack(export(before='<!DOCTYPE a [<!ENTITY b "c">]>')), "never does"),
    (pack(" " * (character.LARGEST_EXPORT + 10)), "cut short"),     # a small code that unpacks to something huge
])
def test_anything_else_is_refused_with_a_reason(code, message):
    with pytest.raises(character.CodeRefused, match=message):
        character.read(code)


def test_several_characters_are_kept_and_the_same_name_updates_one(tmp_path):
    folder = tmp_path / "saved"
    assert character.load_all(folder) == []
    first = character.save(folder, pack(export(level=70)), NOW, "Одна")
    character.save(folder, pack(export(level=80)), NOW + timedelta(hours=1), "Another")
    with pytest.raises(character.CodeRefused):
        character.save(folder, "hello world", NOW, "Одна")
    assert character.save(folder, pack(export(level=71)), NOW + timedelta(hours=2), " одна ").id == first.id
    assert [(side.name, side.character.level) for side in character.load_all(folder)] == [("одна", 71), ("Another", 80)]   # still the first one added
    assert character.save(folder, pack(export(level=65)), NOW).name == "Level 65 Master at Arms"

    character.save(folder, pack(export(level=80)), NOW, "Renamed")           # the same code under another name
    assert [side.name for side in character.load_all(folder)] == ["Level 65 Master at Arms", "одна", "Renamed"]
    (folder / "broken.json").write_text("{}")
    assert len(character.load_all(folder)) == 3
    character.remove(folder, "../" + first.id)
    character.remove(folder, first.id)
    assert [side.name for side in character.load_all(folder)] == ["Level 65 Master at Arms", "Renamed"]


def test_the_followed_characters_match_the_trees_the_map_draws():
    # Eviscerate's two creator codes were placeholders and were removed on 17 December 2026; a tree may still name one.
    for tree in (tree for tree in builds.load(BUILDS_DIR / "eviscerate.yaml").passives.trees if tree.character):
        them = character.read((BUILDS_DIR / "characters" / tree.character).read_text(encoding="utf-8"))
        assert them.level == tree.level and set(tree.main) <= set(them.main)
        assert {number: set(weapons.nodes) for number, weapons in tree.sets.items() if weapons.nodes} == {
            number: set(nodes) & set(tree.sets[number].nodes) for number, nodes in them.sets.items() if nodes}


def test_you_are_compared_with_the_build(client, monkeypatch, tmp_path):  # noqa: F811
    plan = {**deepcopy(RECORD), "passives": deepcopy(PASSIVES)}
    plan["passives"]["trees"][0]["character"] = "one.txt"
    (tmp_path / "characters").mkdir()
    (tmp_path / "characters" / "one.txt").write_text(pack(export(
        level=89, nodes="1,2,4", set1="4", items=GREENTUSK.format(1) + GREENTUSK.format(2),
        slots='<Slot name="Weapon 1" itemId="1"/><Slot name="Weapon 2" itemId="2"/>',
        skills=f'<Skill>{gem("Engage")}{gem("Haste", support=True)}</Skill><Skill>{gem("Eviscerate")}{gem("Momentum", support=True)}</Skill>')))
    monkeypatch.setattr(web.builds, "load", lambda file: builds.Build.model_validate(plan))

    assert "people" not in client.get("/api/compare").json() and "Characters" in client.get("/me").text
    assert client.get("/tree.js").status_code == 200
    assert client.post("/api/characters", json={"code": "hello world"}).status_code == 422
    assert client.post("/api/characters", content='{"code": "a"}', headers={"Content-Type": "text/plain"}).status_code == 422
    mine = pack(export(items=GREENTUSK.format(1), slots='<Slot name="Weapon 1" itemId="1"/>', skills=f'<Skill>{gem("Eviscerate")}{gem("Haste I", support=True)}</Skill>',
                       stats='<PlayerStat stat="FireResist" value="75"/><PlayerStat stat="ColdResist" value="41"/>'))
    assert client.post("/api/characters", json={"code": mine, "name": "x" * 61}).status_code == 422
    kept = client.post("/api/characters", json={"code": mine, "name": "Scion of Tests"}).json()
    assert (kept["name"], kept["level"]) == ("Scion of Tests", 65)

    found = client.get("/api/compare").json()                  # beside the published one until others are chosen
    assert [(one["name"], one["level"]) for one in found["people"]] == [("Scion of Tests", 65), ("One", 89)]
    assert [(number["name"], number["values"]) for number in found["numbers"]] == [
        ("Fire Resistance", [75, -60]), ("Cold Resistance", [41, -60]), ("Lightning Resistance", [-60, -60])]    # worked out when the code has none
    assert [step["title"] for step in found["next"]] == ["Raise Cold Resistance to 75%", "Add Engage", "Get Greentusk", "Take Overwhelm",
                                                         "Instill Giant's Blood on your amulet", "Support Eviscerate with Momentum"]
    assert next(step for step in found["next"] if step["title"] == "Take Overwhelm")["points"] == 1
    overwhelm = next(node for node in found["passives"] if node["name"] == "Overwhelm")       # the published one spent a weapon set point
    assert (overwhelm["spent"], overwhelm["as_yours"], overwhelm["take"]) == ([1], [1], {"set": 1, "points": 1, "cheaper": None})
    assert found["people"][1]["sets"] == [{"number": 1, "holds": "Two swords", "nodes": [4]}]
    assert next(step for step in found["next"] if step["title"] == "Get Greentusk")["price"]["divine"] == 0.5
    assert [row["slot"] for row in found["gear"]] == ["Weapon 1", "Weapon 2"] and found["gear"][1]["items"][0] is None

    # Two more players. Every list keeps the order the characters were asked for in.
    def player(name, level, nodes, skills):
        return client.post("/api/characters", json={"name": name, "code": pack(export(
            level=level, nodes=nodes, skills=skills, slots='<Slot name="Amulet" itemId="8"/>',
            items="<Item id=\"8\">Rarity: RARE\nRune Rosary\nSolar Amulet\nImplicits: 1\n{enchant}Allocates Overwhelm</Item>"))}).json()["id"]

    linked = f'<Skill>{gem("Eviscerate", 20)}{gem("Haste II", support=True)}{gem("Momentum", support=True)}</Skill><Skill>{gem("Eviscerate")}</Skill>'
    rival, third = player("Rival", 90, "1,2,3,5", linked + f'<Skill>{gem("Leap")}</Skill>'), player("Third", 91, "1,2,4,3,5", linked)
    asked = {"you": kept["id"], "with": [rival, third]}
    group = client.get("/api/compare", params=asked).json()
    assert [one["name"] for one in group["people"]] == ["Scion of Tests", "Rival", "Third"]
    assert [(node["name"], node["who"], node["points"]) for node in group["passives"]] == [("Giant's Blood", [1, 2], 2), ("Overwhelm", [2], 1)]
    eviscerate, leap = group["skills"]
    assert (eviscerate["count"], [cell["level"] for cell in eviscerate["cells"]], leap["cells"][0]) == (3, [1, 20, 20], None)
    assert [([one and one["name"] for one in row["cells"]], row["count"], row["exact"]) for row in eviscerate["gems"]] == [
        (["Haste I", "Haste II", "Haste II"], 3, False), ([None, "Momentum", "Momentum"], 2, True)]
    steps = {step["title"]: step["why"] for step in group["next"]}
    assert steps["Instill Overwhelm on your amulet"] == "Your amulet has no free notable yet. Both have it."
    assert "Add Leap" not in steps and "Take Overwhelm" not in steps      # only one of the two has them
    assert steps["Take Giant's Blood"].startswith("Both take it.")

    # One other: what that one has. Nobody is beside themselves, and an unknown character is left out.
    beside = client.get("/api/compare", params={"you": kept["id"], "with": [rival, rival, kept["id"], "gone"]}).json()
    assert [one["name"] for one in beside["people"]] == ["Scion of Tests", "Rival"]
    assert next(step["why"] for step in beside["next"] if step["title"] == "Add Leap") == "Rival uses it, and you do not have it."

    trees = client.get("/api/build").json()["passives"]["trees"]
    assert [tree["name"] for tree in trees] == ["One", "Scion of Tests", "Rival", "Third"] and trees[1]["sets"][0]["holds"] == "Greentusk"
    for id in (kept["id"], rival, third):
        client.delete(f"/api/characters/{id}")
    assert len(client.get("/api/build").json()["passives"]["trees"]) == 1 and "people" not in client.get("/api/compare").json()


def test_only_the_same_build_gives_advice(client, monkeypatch, tmp_path):  # noqa: F811
    plan = {**deepcopy(RECORD), "name": "Eviscerate", "passives": deepcopy(PASSIVES)}
    plan["passives"]["trees"][0]["character"] = "one.txt"
    (tmp_path / "characters").mkdir()
    # The creator's code was left on another skill, but it still plays the build that follows it
    (tmp_path / "characters" / "one.txt").write_text(pack(export(level=89, nodes="1,2,4", skills=f'<Skill>{gem("Leap")}</Skill><Skill>{gem("Eviscerate")}</Skill>')))
    monkeypatch.setattr(web.builds, "load", lambda file: builds.Build.model_validate(plan))

    def keep(name, *skills, nodes="1,2", **more):
        text = export(nodes=nodes, skills="".join(f"<Skill>{gem(skill)}</Skill>" for skill in skills), **more)
        return client.post("/api/characters", json={"code": pack(text), "name": name}).json()["id"]

    def compare(you, *others):
        return client.get("/api/compare", params={"you": you, "with": others}).json()

    evis, sunder = keep("Evis", "Eviscerate"), keep("Mace", "Sunder", "Eviscerate")
    mine = compare(evis)
    assert (mine["build"]["address"], mine["build"]["full"]) == ("Duelist1-EvisceratePlayer", True)
    assert [one["name"] for one in mine["people"]] == ["Evis", "One"] and mine["peers"] == [1]

    alone = compare(sunder)                                    # nobody else here plays Sunder, so nobody gives advice
    assert alone["build"] == {"address": "Duelist1-SunderPlayer", "skill": "Sunder", "where": "Master at Arms", "ascended": True, "full": False}
    assert [one["name"] for one in alone["people"]] == ["Mace"] and alone["peers"] == [] and alone["next"] == [] and alone["ascendancy"] == []
    assert alone["own_skills"] == [{"id": "SunderPlayer", "name": "Sunder"}, {"id": "EvisceratePlayer", "name": "Eviscerate"}]
    beside = compare(sunder, evis, "test-0", "eviscerate-0")   # others can still be put beside it, without their advice
    assert [one["name"] for one in beside["people"]] == ["Mace", "Evis", "One"] and beside["peers"] == [] and beside["next"] == []
    assert next(node for node in beside["passives"] if node["name"] == "Overwhelm")["who"] == [2]

    second = keep("Mace two", "Sunder", "Leap", nodes="1,2,4")
    group = compare(sunder)
    assert [one["name"] for one in group["people"]] == ["Mace", "Mace two"]
    assert [step["title"] for step in group["next"]] == ["Leap", "Overwhelm"]      # one other shows a difference, not advice
    assert (group["sure"], mine["sure"], alone["sure"]) == ("few", "enough", "none") and group["next"][0]["why"].startswith("Mace two uses it")
    assert compare(sunder, second, evis)["next"] == group["next"]

    # What Path of Building says is a guess, which you can correct. Loading the character again keeps the correction.
    assert client.put(f"/api/characters/{sunder}/skill", json={"skill": "LeapPlayer"}).status_code == 404
    assert client.put("/api/characters/nobody/skill", json={"skill": ""}).status_code == 404
    assert client.put(f"/api/characters/{sunder}/skill", json={"skill": "EvisceratePlayer"}).status_code == 200
    keep("Mace", "Sunder", "Eviscerate", level=66)
    corrected = compare(sunder)
    assert (corrected["build"]["address"], corrected["plays"]) == ("Duelist1-EvisceratePlayer", "EvisceratePlayer")
    assert [one["name"] for one in corrected["people"]] == ["Mace", "One"]
    assert client.put(f"/api/characters/{sunder}/skill", json={"skill": ""}).status_code == 200
    assert compare(sunder)["build"]["skill"] == "Sunder"

    # The pages follow your main character, or the build in their address
    def page(**asked):
        found = client.get("/api/build", params=asked).json()
        return found["build"]["skill"], found["build"]["full"], len(found["jobs"])
    assert page(you=evis) == ("Eviscerate", True, 1) and page(you=sunder) == ("Sunder", False, 0)
    assert page(you=sunder, build="Duelist1-EvisceratePlayer") == ("Eviscerate", True, 1)
    assert client.get("/api/build", params={"build": "Duelist1-Nothing"}).status_code == 404
    assert [tree["name"] for tree in client.get("/api/build", params={"you": evis}).json()["passives"]["trees"]] == ["One", "Evis"]
    assert client.get("/api/drop", params={"name": "Greentusk", "you": sunder}).json()["reasons"] == []


def test_side_by_side_lists_ascendancy_points_taken_besides_the_path(client, monkeypatch):  # noqa: F811
    from test_finder import PARRY, build

    plan = build(PARRY).model_dump(exclude_none=True)
    plan["survey"] = {"listed": 1, "name": "poebuilds.cc", "url": "https://example.test/builds",
                      "read": "today", "about": "Published builds."}
    plan["ascendancies"] = [{
        "id": "Duelist1", "name": "Master at Arms", "of": "Duelist", "builds": 1,
        "fits": "Fits", "order": "Ours",
        "points": [
            {"name": "Manifold Master", "passive": "Third", "gives": "G", "because": "B",
             "evidence": [{"passive": "Third", "says": "third_set 1"}]},
            {"name": "Extra Point", "passive": "ExtraNode", "gives": "G", "because": "B", "skip": True,
             "evidence": [{"passive": "ExtraNode", "says": "extra 1"}]},
        ],
    }]
    monkeypatch.setattr(web.builds, "load", lambda file: web.builds.Build.model_validate(plan))
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        with db:
            db.execute("INSERT INTO ascendancy_nodes VALUES ('1.0', 8, 'ExtraNode')")
            db.execute("INSERT INTO game_texts VALUES ('1.0', 'passive', 'ExtraNode', 'Extra Point', 'extra 1')")

    def keep(name, nodes):
        code = pack(export(level=90, nodes=nodes, skills=f'<Skill>{gem("Eviscerate")}</Skill>'))
        answer = client.post("/api/characters", json={"code": code, "name": name})
        assert answer.status_code == 200
        return answer.json()["id"]

    you, other = keep("You", "1,2,7"), keep("Other", "1,2,8")
    rows = client.get("/api/compare", params={"you": you, "with": [other]}).json()["ascendancy"]
    assert rows == [
        {"name": "Manifold Master", "have": [True, False]},
        {"name": "Extra Point", "have": [False, True]},
    ]


def test_followed_characters_go_when_their_build_profile_is_removed(client, monkeypatch, tmp_path):  # noqa: F811
    plan = {**deepcopy(RECORD), "passives": deepcopy(PASSIVES)}
    plan["passives"]["trees"][0]["character"] = "one.txt"
    (tmp_path / "characters").mkdir()
    (tmp_path / "characters" / "one.txt").write_text(pack(export(level=89, nodes="1,2,4", skills=f'<Skill>{gem("Eviscerate")}</Skill>')))
    monkeypatch.setattr(web.builds, "load", lambda file: builds.Build.model_validate(plan))
    mace = client.post("/api/characters", json={"name": "Mace", "code": pack(export(level=80, skills=f'<Skill>{gem("Sunder")}</Skill>'))}).json()["id"]
    followed = "eviscerate-0"

    # Without a saved Eviscerate character or profile its creator character is not part of this account's comparison.
    alone = client.get("/api/compare", params={"you": mace, "with": followed}).json()
    assert [one["name"] for one in alone["people"]] == ["Mace"]
    assert followed not in {one["id"] for one in alone["choices"]}

    # Saving the profile brings its creator character in; deleting the profile takes it out again.
    profile = client.post("/api/profiles", json={"address": "Duelist1-EvisceratePlayer"}).json()
    linked = client.get("/api/compare", params={"you": mace, "with": followed}).json()
    assert [one["name"] for one in linked["people"]] == ["Mace", "One"]
    assert client.delete(f"/api/profiles/{profile['id']}").json() == {"removed_characters": []}
    gone = client.get("/api/compare", params={"you": mace, "with": followed}).json()
    assert [one["name"] for one in gone["people"]] == ["Mace"]
    assert followed not in {one["id"] for one in gone["choices"]}


def test_a_quickly_deleted_character_can_be_restored_for_undo(client):  # noqa: F811
    code = pack(export(level=70, skills=f'<Skill>{gem("Eviscerate")}</Skill>'))
    kept = client.post("/api/characters", json={"name": "Oops", "code": code}).json()["id"]
    assert any(one["id"] == kept for one in client.get("/api/compare").json()["choices"])

    removed = client.delete(f"/api/characters/{kept}")
    assert removed.status_code == 200 and removed.json() == {"id": kept, "undo": True}
    assert kept not in {one["id"] for one in client.get("/api/compare").json()["choices"]}

    restored = client.post(f"/api/characters/{kept}/restore")
    assert restored.status_code == 200 and restored.json() == {"id": kept, "restored": True}
    assert kept in {one["id"] for one in client.get("/api/compare").json()["choices"]}
    # It is already active again, so it cannot be restored twice, and an unknown id is not there.
    assert client.post(f"/api/characters/{kept}/restore").status_code == 409
    assert client.post("/api/characters/doesnotexist/restore").status_code == 404


def test_choices_keep_the_original_profile_url(client):  # noqa: F811
    code = pack(export(level=70, skills=f'<Skill>{gem("Eviscerate")}</Skill>'))
    page = "https://poe.ninja/poe2/builds/conquerorsofwraeclast/character/Owner-1/UrlOwner"
    kept = client.post("/api/characters", json={"name": "UrlOwner", "code": code, "url": page}).json()["id"]
    choices = client.get("/api/compare").json()["choices"]
    assert all("url" in one for one in choices)
    assert next(one for one in choices if one["id"] == kept)["url"] == page


def test_one_build_however_its_skill_is_spelled(client):  # noqa: F811
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        db.executemany("INSERT INTO game_texts VALUES ('1.0', 'skill', ?, 'Spark', '')", [("SparkPlayer",), ("UniqueTriggeredSparkPlayer",)])
        one, two = (catalog.playing(db, "1.0", id, "", "Witch3b", "Abyssal Lich", "Witch") for id in ("SparkPlayer", "UniqueTriggeredSparkPlayer"))
        assert one == two and one.address == "Witch3b-SparkPlayer" and catalog.class_of("Witch3b") == "Witch"
        starting = catalog.playing(db, "1.0", "SparkPlayer", "Spark", "", "", "Witch")
        assert not one.same_as(starting) and catalog.fits(one, starting)
        unknown = catalog.playing(db, "1.0", "", "", "Witch3b", "Abyssal Lich", "Witch")
        assert not unknown.same_as(unknown) and not catalog.fits(one, unknown)


def armed(sets=None, main=(), **weapons):
    """A character with these weapons, as (name, base, rarity), and these passives."""
    places = {"one": "Weapon 1", "two": "Weapon 1 Swap", "three": "Weapon 1 Set 3"}
    return character.Character(90, "Duelist", "Master at Arms", list(main), sets or {},
                               gear={places[place]: character.Item(name=name, base=base, rarity=rarity, lines=[]) for place, (name, base, rarity) in weapons.items()})


def test_weapon_sets_are_matched_by_the_weapons_in_them():
    s = SimpleNamespace(bases=[SimpleNamespace(name=name, item_class=kind) for name, kind in
                               [("Montante", "Two Hand Sword"), ("Khanda", "Two Hand Sword"), ("Sanctuary Sword", "Two Hand Sword"), ("Changeling Talisman", "Talisman")]])
    sword, other, tusk, talisman = ("Fang", "Montante", "RARE"), ("Bite", "Khanda", "RARE"), ("Greentusk", "Sanctuary Sword", "UNIQUE"), ("Amor", "Changeling Talisman", "UNIQUE")
    you = armed(one=sword, two=tusk, three=talisman)
    assert character._same_sets(s, you, armed(one=other, two=tusk, three=talisman)) == {1: 1, 2: 2, 3: 3}
    assert character._same_sets(s, you, armed(one=other, two=talisman, three=tusk)) == {1: 1, 2: 3, 3: 2}
    assert character._same_sets(s, you, armed(one=other, three=tusk)) == {1: 1, 3: 2}          # a set without weapons is not guessed
    assert character._same_sets(s, you, armed(two=("Wall", "Tower Shield", "RARE"))) == {}


def test_a_point_only_carries_on_from_its_own_kind():
    # 1 (main) - 2 (red) - 9, and the long way round 1 - 3 - 4 - 9
    links = [(1, 2), (2, 9), (1, 3), (3, 4), (4, 9)]
    near = {node: {b if a == node else a for a, b in links if node in (a, b)} for node in (1, 2, 3, 4, 9)}
    ways = character._ways(near, armed({1: [2]}, main=[1]), set(near))
    assert [ways[kind][9] for kind in range(4)] == [3, 1, 3, 3]
    assert character._take(ways, 9, [0, 0, 1]) == {"set": 0, "points": 3, "cheaper": {"set": 1, "points": 1}}
    assert character._take(ways, 9, [1, 1, 0]) == {"set": 1, "points": 1, "cheaper": None}
    assert character._take(ways, 9, [0, 1])["set"] == 0                                         # a tie goes to main, which every weapon uses
    assert character._take(ways, 9, [0, 0]) == {"set": 0, "points": 3, "cheaper": None}         # nobody used red, so it is not offered
    assert character._take(ways, 9, [None]) == {"set": 0, "points": 3, "cheaper": None}
    assert character._take({kind: {} for kind in range(4)}, 9, [0]) is None                     # out of reach


def side(name, level=90, items="", slots="", stats=""):
    one = character.read(pack(export(level=level, nodes="1,2", items=items, slots=slots, stats=stats, skills=f'<Skill>{gem("Eviscerate")}</Skill>')))
    return character.Side(name, name, one, character.as_tree(one, name), saved_at="now")


def ring(number, *lines):
    return f'<Item id="{number}">Rarity: RARE\nDoom Grip {number}\nTopaz Ring\nImplicits: 2\n{{enchant}}{{rune}}+10% to Fire Resistance\n+30% to Lightning Resistance\n' + "\n".join(lines) + "</Item>"


def stats(**numbers):
    return "".join(f'<PlayerStat stat="{name}" value="{value}"/>' for name, value in numbers.items())


def test_resistances_are_traced_to_where_they_come_from(client):  # noqa: F811
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        asked = web.subject(db)
        rings = '<Slot name="Ring 1" itemId="1"/><Slot name="Ring 2" itemId="2"/>'
        you = side("You", stats=stats(FireResist=-60, ColdResist=-60, LightningResist=-60))
        rival = side("Rival", items=ring(1, "+20% to all Elemental Resistances", "+5% to Maximum Fire Resistance") + ring(2, "+12% to Fire and Chaos Resistances"), slots=rings,
                     stats=stats(FireResist=37, FireResistOverCap=0, ColdResist=-40, LightningResist=20))
        swap = side("Swap", items=ring(1), slots='<Slot name="Ring 1" itemId="1"/><Slot name="Weapon 1 Swap" itemId="1"/>')
        found = character.compare(asked, [you, rival, swap])
    fire, cold, lightning = found["resistances"]
    assert fire["places"] == [{"source": "Rings", "count": 2, "average": 31, "yours": 0}, {"source": "Other effects", "count": 1, "average": 45, "yours": 0}]
    assert cold["places"] == [{"source": "Rings", "count": 1, "average": 20, "yours": 0}]
    assert lightning["places"][0] == {"source": "Rings", "count": 2, "average": 55, "yours": 0}      # the second weapon set is not in hand
    values = {row["name"]: (row["values"], row["notes"][2]) for row in found["numbers"] if row["unit"] == "%"}
    assert values["Lightning Resistance"] == ([-60, 20, -30], "From its gear and passives")
    step = next(step for step in found["next"] if step.get("element") == "Fire")
    assert step["why"] == "Yours is -60%, as Path of Building works it out. They get it mostly from rings (about 31%)."


def test_points_go_to_those_whose_numbers_are_known(client):  # noqa: F811
    best = stats(CombinedDPS=1000, TotalEHP=4000, FireResist=75, ColdResist=75, LightningResist=75)
    weak = stats(CombinedDPS=100, TotalEHP=2000, FireResist=-20, ColdResist=0, LightningResist=75)
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        rows = character.compare(web.subject(db), [side("You", 60, stats=weak), side("Best", 100, stats=best), side("Unknown", 80)])["points"]
    assert [row["total"] for row in rows] == [4 + 15 + 7 + 9, 100, None]
    assert sum(character.POINTS.values()) == 100 and [part["points"] for part in rows[2]["parts"]] == [None, None, 0, 12]


def test_its_page_is_kept_only_when_it_is_on_poe_ninja(tmp_path):
    page = "https://poe.ninja/poe2/builds/league/character/acc-1/%E8%B4%96"
    assert character.save(tmp_path, pack(export()), NOW, "One", page).url == page
    assert character.save(tmp_path, pack(export(level=70)), NOW, "One").url == page          # pasting a code later keeps it
    for other in ("javascript:alert(1)", "https://poe.ninja.example/poe2/a", page + "?a=b", page + "\n"):
        assert character.save(tmp_path, pack(export()), NOW, "Two", other).url == ""


def test_pictures_of_a_new_character_are_fetched_once(client, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(web, "fetch_pictures", lambda paths, version: asked.append(paths))
    monkeypatch.setattr(web, "_asked", set())
    monkeypatch.setattr(character, "wanted_pictures", lambda s, people: ["Art/Missing"])
    for name in ("One", "Two"):
        client.post("/api/characters", json={"code": pack(export()), "name": name})
        client.post("/api/characters", json={"code": pack(export(level=66)), "name": "Other"})
    assert client.get("/api/compare").json()["fetching"] and not client.get("/api/compare").json()["fetching"] and asked == [["Art/Missing"]]


def test_an_item_has_a_search_for_others_like_it(client):  # noqa: F811
    codes = {"#% to fire resistance": 1, "# to maximum life": 2, "#% to lightning resistance": 3}
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        asked = web.subject(db)
        base = db.execute("SELECT name FROM bases WHERE name = 'Topaz Ring'").fetchone() or db.execute("SELECT name FROM bases WHERE properties NOT LIKE '%attack_time%' LIMIT 1").fetchone()
        item = character._item(f"Rarity: RARE\nDoom\n{base['name']}\nImplicits: 2\n{{enchant}}{{rune}}+10% to Fire Resistance\n+30% to Lightning Resistance\n+40 to maximum Life\n{{desecrated}}+21% to Fire Resistance\nCorrupted")
        assert item.own == ["+40 to maximum Life", "+21% to Fire Resistance", "Corrupted"] and len(item.lines) == 5
        found = gear.similar(asked, item, lambda pool: codes)
    assert found["mods"] == 2 and [found["links"][share]["needs"] for share in (50, 80, 100)] == [1, 2, 2]


def test_a_weapon_shows_its_exact_dps_and_searches_by_dps_baseline(client):  # noqa: F811
    from urllib.parse import parse_qs, unquote, urlsplit
    import json

    vortex_edge = """Rarity: RARE
Vortex Edge
Greatsword
Item Level: 73
Quality: 20
Implicits: 3
{enchant}{rune}40% increased Physical Damage
{enchant}{rune}Bonded: 40% increased effect of Fully Broken Armour
25% increased Melee Strike Range with this weapon
{fractured}+234 to Accuracy Rating
154% increased Physical Damage
15% reduced Attribute Requirements
Grants 4 Life per Enemy Hit
{desecrated}30% increased Physical Damage
{desecrated}+62 to Accuracy Rating
{crafted}+3 to Level of all Attack Skills"""
    item = character._item(vortex_edge)
    assert item.quality == 20
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        with db:
            ver = db.execute("SELECT version FROM game_versions LIMIT 1").fetchone()[0]
            db.execute(
                """INSERT OR REPLACE INTO bases VALUES (?, 'FourTwoHandSword16', 'Greatsword', 'Two Hand Sword', 'item', 'released', 73,
                   '{"level": 73}', '{"attack_time": 1000, "critical_strike_chance": 750, "physical_damage_min": 81, "physical_damage_max": 190}',
                   '[]', '[]', '[]', 'Two Hand Sword|default')""",
                (ver,),
            )
            db.executemany(
                "INSERT OR REPLACE INTO trade_codes VALUES (?, ?, ?, ?)",
                [(ver, "Phys", "#% increased physical damage", 1509134228),
                 (ver, "Acc", "# to accuracy rating", 8001),
                 (ver, "Skill", "# to level of all attack skills", 8002)],
            )
        asked = web.subject(db)
        stats = gear.weapon_stats(asked, item)
        assert stats == {
            "quality": 20, "physical": [315, 739], "added": {},
            "aps": 1.0, "crit": 7.5, "pdps": 527, "edps": 0, "dps": 527,
        }
        sim = gear.similar(asked, item, lambda pool: trade.codes(db, ver, pool), stats)
        assert sim["dps"] == 527 and sim["mods"] == 2  # local % phys is replaced by equipment pdps/dps
        q80 = json.loads(parse_qs(urlsplit(sim["links"][80]["url"]).query)["q"][0])["query"]
        assert q80["filters"]["equipment_filters"]["filters"] == {"dps": {"min": 421}, "pdps": {"min": 421}}

    planned = client.post("/api/plan", json={
        "share": 80, "level": 75, "base": "Greatsword", "pdps": 500,
        "mods": [
            {"lines": ["154% increased Physical Damage"]},
            {"lines": ["+3 to Level of all Attack Skills"], "must": True},
            {"lines": ["+234 to Accuracy Rating"]},
        ],
    }).json()
    assert planned["by_dps"] == ["154% increased Physical Damage"]
    assert planned["mods"] == 2
    pq = json.loads(unquote(planned["url"].split("?q=")[1]))["query"]
    assert pq["filters"]["equipment_filters"]["filters"] == {"pdps": {"min": 500}}


def test_armour_flasks_and_accessories_show_their_stats_and_defence_baselines(client):  # noqa: F811
    from urllib.parse import parse_qs, unquote, urlsplit
    import json

    rapture_veil = """Rarity: RARE
Rapture Veil
Warlord Cuirass
Item Level: 81
Quality: 20
Implicits: 3
{enchant}{rune}40% increased Armour, Evasion and Energy Shield
{enchant}{rune}Bonded: +40 to maximum Life
{enchant}{rune}Bonded: +40 to maximum Mana
+16% of Armour also applies to Elemental Damage
99% increased Armour
+206 to maximum Life
+34% to Cold Resistance
+25% to Lightning Resistance
{desecrated}+82 to Armour
{desecrated}39% increased Armour
{crafted}+34% to Fire Resistance"""
    flask_text = """Rarity: MAGIC
Bubbling Ultimate Life Flask of the Abundant
Quality: 8
Implicits: 0
29% of Recovery applied Instantly
58% increased maximum Charges"""
    armour_item, flask_item = character._item(rapture_veil), character._item(flask_text)
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        with db:
            ver = db.execute("SELECT version FROM game_versions LIMIT 1").fetchone()[0]
            db.execute(
                """INSERT OR REPLACE INTO bases VALUES (?, 'WarlordCuirass', 'Warlord Cuirass', 'Body Armour', 'item', 'released', 80,
                   '{"level": 80}', '{"armour": {"min": 496, "max": 496}, "movement_speed": -500}',
                   '[]', '[]', '[]', 'Body Armour|str')""",
                (ver,),
            )
            db.execute(
                """INSERT OR REPLACE INTO bases VALUES (?, 'UltLifeFlask', 'Ultimate Life Flask', 'LifeFlask', 'item', 'released', 60,
                   '{"level": 60}', '{"charges_max": 75, "charges_per_use": 10, "duration": 30, "life_per_use": 920}',
                   '[]', '[]', '[]', 'LifeFlask|default')""",
                (ver,),
            )
            db.executemany(
                "INSERT OR REPLACE INTO trade_codes VALUES (?, ?, ?, ?)",
                [(ver, "ArFlat", "# to armour", 8101),
                 (ver, "ArInc", "#% increased armour", 8102),
                 (ver, "Life", "# to maximum life", 8103),
                 (ver, "Cold", "#% to cold resistance", 8104)],
            )
        asked = web.subject(db)
        defence = gear.defence_stats(asked, armour_item)
        assert defence == {"quality": 20, "ar": 1928, "ev": 0, "es": 0, "total": 1928, "block": 0}
        assert gear._accessory_summary(armour_item, "Body Armour") == ["+206 Life", "+93% elem res"]
        sim = gear.similar(asked, armour_item, lambda pool: trade.codes(db, ver, pool), base=gear.base_row(asked, armour_item), defence=defence)
        assert sim["defence"] == {"ar": 1928} and sim["mods"] == 2   # local +Armour and %Armour are replaced by equipment ar
        q80 = json.loads(parse_qs(urlsplit(sim["links"][80]["url"]).query)["q"][0])["query"]
        assert q80["filters"]["equipment_filters"]["filters"] == {"ar": {"min": 1542}}

        fstats = gear.flask_stats(asked, flask_item)
        assert (fstats["recovered"], fstats["kind"], fstats["duration"], fstats["charges_max"], fstats["uses"]) == (994, "Life", 3.0, 118, 11)

    planned = client.post("/api/plan", json={
        "share": 80, "level": 82, "base": "Warlord Cuirass", "ar": 1500,
        "mods": [
            {"lines": ["99% increased Armour"]},
            {"lines": ["+82 to Armour"]},
            {"lines": ["+206 to maximum Life"], "must": True},
            {"lines": ["+34% to Cold Resistance"]},
        ],
    }).json()
    assert planned["by_dps"] == ["99% increased Armour", "+82 to Armour"]
    assert planned["mods"] == 2
    pq = json.loads(unquote(planned["url"].split("?q=")[1]))["query"]
    assert pq["filters"]["equipment_filters"]["filters"] == {"ar": {"min": 1500}}


def test_socketed_runes_soul_cores_and_weapon_jewels_are_read_and_shown(client):  # noqa: F811
    items_xml = (
        '<Item id="1">Rarity: RARE\nKraken Thirst\nMontante\nItem Level: 57\nLevelReq: 56\nQuality: 20\nSockets: S S\nRune: Iron Rune\nRune: Greater Iron Rune\n'
        'Implicits: 2\n{enchant}{rune}34% increased Physical Damage\n19% increased Area of Effect for Attacks\n104% increased Physical Damage</Item>'
        '<Item id="2">Rarity: RARE\nChimeric Stinger\nOrnate Longsword\nSockets: J\nImplicits: 1\nBejewelled\n131% increased Physical Damage</Item>'
        '<Item id="3">Rarity: RARE\nRapture Ember\nRuby\nImplicits: 0\n15% increased Critical Damage Bonus\n13% increased Melee Damage</Item>'
        '<Item id="4">Rarity: UNIQUE\nQueen of the Forest\nSmuggler Coat\nSockets: S S\nRune: Lesser Desert Rune\nRune: None\nImplicits: 1\n{enchant}{rune}+10% to Fire Resistance\n294% increased Evasion Rating\nCorrupted</Item>'
    )
    slots_xml = (
        '<Slot name="Weapon 1" itemId="1"/>'
        '<Slot name="Weapon 2" itemId="2"/><Slot name="Weapon 2 Jewel Socket 1" itemId="3"/>'
        '<Slot name="Body Armour" itemId="4"/>'
    )
    one = character.read(pack(export(items=items_xml, slots=slots_xml)))
    assert [(s.kind, s.name) for s in one.gear["Weapon 1"].sockets] == [("rune", "Iron Rune"), ("rune", "Greater Iron Rune")]
    assert [(s.kind, s.name, s.base, len(s.lines)) for s in one.gear["Weapon 2"].sockets] == [("jewel", "Rapture Ember", "Ruby", 2)]
    assert [(s.kind, s.name) for s in one.gear["Body Armour"].sockets] == [("rune", "Lesser Desert Rune"), ("empty", "")]

    with web.closing(web.database.connect(web.DB_FILE)) as db:
        asked = web.subject(db, with_filter=False)
        compared = gear.compare(asked, [one], ("Weapon 1", "Weapon 2", "Body Armour"))
        w1, w2, body = (row["items"][0]["sockets"] for row in compared)
        assert [s["name"] for s in w1] == ["Iron Rune", "Greater Iron Rune"]
        assert w2[0]["kind"] == "jewel" and w2[0]["name"] == "Rapture Ember" and w2[0]["lines"] == ["15% increased Critical Damage Bonus", "13% increased Melee Damage"]
        assert [s["kind"] for s in body] == ["rune", "empty"]
        # What the cards print: levels from the item itself, and a unique's modifiers by where they come from
        rare, _, unique = (row["items"][0] for row in compared)
        assert (rare["item_level"], rare["needs_level"], rare["flags"], rare["parts"]) == (57, 56, [], None)
        assert unique["flags"] == ["Corrupted"] and unique["parts"] == {"added": ["+10% to Fire Resistance"], "base": [], "own": ["294% increased Evasion Rating"], "corrupted": []}


def test_a_unique_marks_only_what_the_trade_site_can_search_for():
    item = character.Item(
        "UNIQUE", "The Flame of Hope", "Tribal Bow", [],
        added=["Adds 34 to 40 Fire Damage", "Bow Attacks fire an additional Arrow"],
        built_in=["Grants Skill: Level 20 Blazing Vortex"],
        made=[("Adds 194 to 479 Fire Damage", ""), ("17% increased Attack Speed", ""), ("Avatar of Fire", "")],
    )
    one = character.Character(level=98, class_name="Shadow", ascendancy="Infiltrator", main=[], sets={}, gear={"Weapon 1": item})
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        shown = gear.compare(web.subject(db, with_filter=False), [one], ("Weapon 1",))[0]["items"][0]
    assert shown["plannable"] == ["Adds 34 to 40 Fire Damage", "Bow Attacks fire an additional Arrow", "Adds 194 to 479 Fire Damage", "17% increased Attack Speed", "Avatar of Fire"]
    assert "Grants Skill: Level 20 Blazing Vortex" not in shown["plannable"]


def test_constricting_command_highlights_its_key_and_valuable_corrupted_mods(client):  # noqa: F811
    item = character._item(
        "Rarity: UNIQUE\nConstricting Command\nTest Sword\nImplicits: 3\n"
        "{enchant}15% increased Area of Effect\n{enchant}+27 to Spirit\n"
        "{enchant}{rune}Bonded: 50% reduced Slowing Potency of Debuffs on You\n"
        "+116 to maximum Life\n+11 to all Attributes\n9.7 Life Regeneration per second\n"
        "Require 4 fewer enemies to be Surrounded\nCorrupted"
    )
    assert (item.enchanted, item.added, item.own[-1]) == (
        ["15% increased Area of Effect", "+27 to Spirit"],
        ["15% increased Area of Effect", "+27 to Spirit", "Bonded: 50% reduced Slowing Potency of Debuffs on You"], "Corrupted",
    )
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        version = db.execute("SELECT version FROM game_versions LIMIT 1").fetchone()[0]
        with db:
            db.executemany("INSERT OR REPLACE INTO special_trade_codes VALUES (?, ?, ?, ?)", [
                (version, "UniqueLessEnemies", "require # fewer enemies to be surrounded", 2267564181),
                (version, "CorruptionArea", "#% increased area of effect", 280731498),
                (version, "CorruptionSpirit", "# to spirit", 3981240776),
            ])
        asked = web.subject(db, with_filter=False)
        shown = gear._shown(asked, item, lambda pool: trade.codes(db, asked.version, pool))
    assert shown["parts"]["corrupted"] == ["15% increased Area of Effect", "+27 to Spirit"]
    assert shown["parts"]["added"] == ["Bonded: 50% reduced Slowing Potency of Debuffs on You"]
    assert "15% increased Area of Effect" not in shown["parts"]["added"]
    assert shown["highlights"]["Require 4 fewer enemies to be Surrounded"]["value"] == "key"
    assert {line: note["value"] for line, note in shown["highlights"].items() if note["value"] == "good"} == {
        "15% increased Area of Effect": "good", "+27 to Spirit": "good"}
    assert "Bonded: 50% reduced Slowing Potency of Debuffs on You" not in shown["highlights"]
    assert {"Require 4 fewer enemies to be Surrounded", "15% increased Area of Effect", "+27 to Spirit"} <= set(shown["plannable"])


def test_an_anointed_amulet_line_carries_its_recipe_in_the_comparison(client):  # noqa: F811
    item = character.Item("RARE", "Test Amulet", "Test Sword", ["Allocates Killer Instinct"],
                          added=["Allocates Killer Instinct"], made=[("Allocates Killer Instinct", "enchant")])
    with web.closing(web.database.connect(web.DB_FILE)) as db:
        asked = web.subject(db, with_filter=False)
        shown = gear._shown(asked, item, lambda pool: {})
    assert list(shown["anoints"]) == ["Allocates Killer Instinct"]
    detail = shown["anoints"]["Allocates Killer Instinct"]
    assert detail["name"] == "Killer Instinct" and detail["searchable"]
    assert [step["name"] for step in detail["recipes"][0]["emotions"]] == [
        "Diluted Liquid Greed", "Liquid Paranoia", "Diluted Liquid Greed"]


def test_jewels_in_the_passive_tree_are_read_from_the_tree_in_use():
    jewels = ('<Item id="5">Rarity: UNIQUE\nHeart of the Well\nDiamond\nImplicits: 0\nSomething</Item>'
              '<Item id="6">Rarity: RARE\nGrim Eye\nRuby\nImplicits: 0\n+10 to Strength</Item>')
    code = export(items=jewels).replace('<Spec nodes="1,2" ascendancyInternalId="Duelist1">',
        '<Spec nodes="1,2" ascendancyInternalId="Duelist1"><Sockets><Socket nodeId="10" itemId="5"/><Socket nodeId="11" itemId="0"/>'
        '<Socket nodeId="12" itemId="6"/></Sockets>')
    you = character.read(pack(code))
    assert [(one.rarity, one.name, one.base) for one in you.jewels] == [("UNIQUE", "Heart of the Well", "Diamond"), ("RARE", "Grim Eye", "Ruby")]
