"""Build profiles and filtering basic weapon attacks from the Builds page."""

from radar import character, web
from radar.db import connect
from test_character import export, gem, pack
from test_overview import builds  # noqa: F401
from test_overview import videos
from test_web import client  # noqa: F401


def test_basic_weapon_attacks_are_not_chosen_as_main_skill():
    sword_slash = '<Gem gemId="Metadata/Items/Gem/SkillGemPlayerDefaultSwordSword" skillId="MeleeSwordSwordPlayer" nameSpec="Sword Slash" level="1"/>'
    you = character.read(pack(export(
        skills=f'<Skill enabled="true">{sword_slash}{gem("Momentum", support=True)}</Skill>'
               f'<Skill enabled="true">{gem("Eviscerate", 18)}</Skill>',
    )))
    assert (you.main_skill, you.main_skill_id) == ("", "")
    assert [skill.name for skill in you.skills] == ["Eviscerate"]


def test_profiles_can_be_created_deduplicated_and_deleted(builds, client):  # noqa: F811
    builds(videos("Cyclone", "a", "b", "c"), videos("Sunder", "a", "b"))
    assert client.get("/api/profiles").json() == {"profiles": []}

    created = client.post("/api/profiles", json={"address": "Duelist1-CyclonePlayer"}).json()
    assert (created["address"], created["skill"], created["ascendancy_name"], created["class_name"]) == (
        "Duelist1-CyclonePlayer", "Cyclone", "Master at Arms", "Duelist"
    )
    # Picking the same build again updates instead of creating a duplicate
    again = client.post("/api/profiles", json={"address": "Duelist1-CyclonePlayer", "label": "League starter"}).json()
    assert again["id"] == created["id"] and again["label"] == "League starter"
    assert len(client.get("/api/profiles").json()["profiles"]) == 1

    second = client.post("/api/profiles", json={"address": "Duelist1-SunderPlayer"}).json()
    assert [row["address"] for row in client.get("/api/profiles").json()["profiles"]] == [
        "Duelist1-CyclonePlayer", "Duelist1-SunderPlayer",
    ]
    assert client.post("/api/profiles", json={"address": "Duelist1-Nonexistent"}).status_code == 404

    assert client.delete(f"/api/profiles/{created['id']}").status_code == 200
    assert [row["id"] for row in client.get("/api/profiles").json()["profiles"]] == [second["id"]]
    assert client.delete(f"/api/profiles/{created['id']}").status_code == 404


def test_deleting_a_profile_also_removes_the_characters_on_that_build(builds, client):  # noqa: F811
    builds(videos("Cyclone", "a", "b", "c"), videos("Sunder", "a", "b"))
    cyclone = client.post("/api/characters", json={"name": "Whirl", "code": pack(export(level=90, skills=f'<Skill>{gem("Cyclone")}</Skill>'))}).json()["id"]
    sunder = client.post("/api/characters", json={"name": "Slam", "code": pack(export(level=90, skills=f'<Skill>{gem("Sunder")}</Skill>'))}).json()["id"]
    first = client.post("/api/profiles", json={"address": "Duelist1-CyclonePlayer"}).json()
    second = client.post("/api/profiles", json={"address": "Duelist1-SunderPlayer"}).json()
    assert {one["name"] for one in client.get("/api/compare").json()["choices"]} == {"Whirl", "Slam"}
    assert {one["id"] for one in client.get("/api/builds").json()["profiles"]} == {first["id"], second["id"]}

    removed = client.delete(f"/api/profiles/{first['id']}")
    assert removed.status_code == 200 and removed.json() == {"removed_characters": [cyclone]}
    # The other profile and its character are untouched.
    assert [one["id"] for one in client.get("/api/profiles").json()["profiles"]] == [second["id"]]
    assert [one["name"] for one in client.get("/api/compare").json()["choices"]] == ["Slam"]
    assert client.get("/api/compare", params={"you": cyclone}).json()["people"][0]["id"] == sunder


def test_builds_api_enriches_saved_profiles_with_story_data(builds, client):  # noqa: F811
    with web.closing(connect(web.DB_FILE)) as db, db:
        db.execute(
            "INSERT OR REPLACE INTO game_texts VALUES ('1.0', 'skill', 'CyclonePlayer', 'Cyclone', ?)",
            ("Channel to spin rapidly, damaging targets around you and moving forward.\nDeals 100% of base damage",),
        )
    builds(videos("Cyclone", "a", "b", "c"), videos("Sunder", "a", "b"))

    saved = client.post("/api/profiles", json={"address": "Duelist1-CyclonePlayer"}).json()
    shown = client.get("/api/builds").json()
    assert len(shown["profiles"]) == 1
    story = shown["profiles"][0]
    assert story["id"] == saved["id"]
    assert story["summary"] == "Channel to spin rapidly, damaging targets around you and moving forward."
    assert story["ascendancy_rank"] == {"rank": 1, "tied": 1, "total": 2}
    assert story["league_rank"] == {"rank": 1, "tied": 1}
    assert len(story["recent_creators"]) == 3
    cyclone_card = next(one for one in shown["builds"] if one["address"] == "Duelist1-CyclonePlayer")
    assert cyclone_card["blurb"] == "Channel to spin rapidly, damaging targets around you and moving forward."
