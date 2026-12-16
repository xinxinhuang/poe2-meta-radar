"""What an AI wrote is checked against the packet it wrote from, and shown with its faults taken out."""
import json
from types import SimpleNamespace

import pytest

from radar import drafts, packet, web
from radar.db import connect
from test_basic import gem, keeper
from test_web import client  # noqa: F401

ADDRESS = "Duelist1-SunderPlayer"
GOOD = """\
summary: Slam with Sunder.
states:
  Cracked ground: {about: The ground that was hit.}
jobs:
  - id: slam
    name: Slam
    why: Sunder slams the ground.
    story: It all starts with player 1 and a slam.
    makes: [Cracked ground]
    evidence: [{skill: SunderPlayer, says: Slams the ground}]
    options:
      - name: Sunder
        gives: Player 1 hits 5 enemies.
        highlights: [5 enemies]
        needs: [Nothing extra]
        evidence: [{skill: SunderPlayer, says: Hits 5 enemies}]
      - name: Heft on Sunder
        gives: Each slam deals 30% more damage.
        needs: [Nothing extra]
        evidence: [{skill: HeftPlayer, says: 30% more damage}, {skill: HeftPlayer, says: Player 1 has it on Sunder}]
  - id: jump
    name: Jump
    why: Leap moves player 1.
    story: Then player 1 jumps.
    uses: [Cracked ground]
    evidence: [{skill: LeapPlayer, says: Jumps}]
    options:
      - name: Leap
        gives: It jumps far.
        needs: [Nothing extra]
        evidence: [{skill: LeapPlayer, says: Jumps}]
routes:
  - name: Both
    gives: Slam and jump.
    steps: [{job: slam, option: Sunder, does: Slam.}, {job: jump, option: Leap, does: Jump.}]
    needs: [Nothing extra]
    costs: [Time]
    evidence: [{skill: SunderPlayer, says: Slams}]
points:
  - {passive: Master, because: It allows a third set., evidence: [{passive: Master, says: "third set: 1"}]}
passives:
  - {passive: Giant, because: One hand is enough., evidence: [{keyword: Hand, says: one hand}]}
questions: [What breaks first]
"""


def a_packet(people=1):
    """Player 1 has everything, player 2 only Heft on Sunder, player 3 Heft on Leap."""
    sides = [SimpleNamespace(id=name.lower(), name=name) for name in ("Brakka", "Corvin", "Dunmere", "Elsin")[:people]]
    things = [packet.Thing("skill", "SunderPlayer", "Sunder", ["Slams the ground.", "Hits 5 enemies"], "game", {"brakka", "corvin"}),
              packet.Thing("skill", "HeftPlayer", "Heft", ["Supported Skills deal 30% more damage"], "game", {side.id for side in sides},
                           facts=[f"Player {at} has it on {'Leap' if at == 3 else 'Sunder'}" for at in range(1, people + 1)]),
              packet.Thing("skill", "LeapPlayer", "Leap", ["Jumps"], "game", {"brakka"}),
              packet.Thing("passive", "Master", "Manifold Master", ["third set: 1"], "game", {"brakka"}, "ascendancy point"),
              packet.Thing("passive", "Giant", "Giant's Blood", ["Two-Handed"], "game", {"brakka"}, "keystone"),
              packet.Thing("keyword", "Hand", "Hand", ["one hand"], "game")]
    return packet.Packet(SimpleNamespace(address=ADDRESS), "1.0", sides, {(thing.kind, thing.id): thing for thing in things})


def faults(old="", new="", people=1):
    assert old in GOOD
    return [(fault.claim, fault.says, fault.drops) for fault in drafts.check(drafts.read(GOOD.replace(old, new, 1)), a_packet(people))]


def test_a_sound_draft_has_no_faults_also_when_the_answer_has_words_around_it():
    assert faults() == []
    assert drafts.read(f"Here it is:\n```yaml\n{GOOD}```\nDone.") == drafts.read(GOOD)


@pytest.mark.parametrize("old, new, claim, says, drops", [
    ("says: Hits 5 enemies", "says: Hits 6 enemies", "way 1.1", "does not say", True),
    ("skill: LeapPlayer, says: Jumps}]\n    options", "skill: HopPlayer, says: Jumps}]\n    options", "step 2", "the packet has no skill HopPlayer", True),
    ("hits 5 enemies", "hits 5 enemies in 2 seconds", "way 1.1", "2 is in none of its quotes", False),
    ("It jumps far", "Most players jump far", "way 2.1", "counts players", True),
    ("It jumps far", "You should jump", "way 2.1", "gives advice", True),
    ("It jumps far", "It is quick. Use it often", "way 2.1", "gives advice", True),
    ("It jumps far", "Brakka jumps far", "way 2.1", "names Brakka", True),
    ("It jumps far", "Player 2 jumps far", "way 2.1", "no player 2", True),
    ("passive: Master, because", "passive: Giant, because", "point 1", "as an ascendancy point", True),
    ("passive: Giant, because", "passive: Master, because", "passive 1", "as a keystone or notable", True),
    ("Slam with Sunder.", "Slam 3 times.", "summary", "no quote", False),
    ("{about: The ground that was hit.}", "{keyword: Ground}", "state Cracked ground", "no keyword Ground", True),
    ("costs: [Time]", "costs: [Time, which is short]", "shape", "comma", False),
    ("option: Leap, does", "option: Hop, does", "shape", "no option named Hop", False),
])
def test_what_the_packet_does_not_prove_is_a_fault(old, new, claim, says, drops):
    found = faults(old, new)
    assert [one for one in found if one[0] == claim and says in one[1] and one[2] == drops], found


def test_numbers_that_are_names_need_no_quote():
    assert faults("It jumps far", "Player 1 jumps with weapon set 2") == []


def test_advice_is_allowed_from_three_others():
    assert not [fault for fault in faults("It jumps far", "You should jump", people=4) if "advice" in fault[1]]


def test_the_app_counts_who_has_it_the_way_the_claim_says():
    known, draft = a_packet(3), drafts.read(GOOD)
    assert drafts.has_it(known, draft.jobs[0].options[1].evidence) == {"brakka", "corvin"}
    assert drafts.has_it(known, draft.passives[0].evidence) is None
    both = draft.jobs[0].options[1].evidence + draft.jobs[1].options[0].evidence
    assert drafts.has_it(known, both) == {"brakka"}


def test_what_failed_is_dropped_with_everything_built_on_it():
    draft, gone = drafts.settle(drafts.read(GOOD.replace("It jumps far", "Most players jump far").replace("hits 5 enemies.", "hits 5 enemies in 2 seconds.")), a_packet())
    assert [job.id for job in draft.jobs] == ["slam"] and draft.routes == [] and gone == 3       # the way, its step, and the setup
    assert "2 is in none of its quotes" in draft.jobs[0].options[0].untested


def test_a_state_goes_with_the_step_that_made_it():
    draft, _ = drafts.settle(drafts.read(GOOD.replace("Sunder slams the ground.", "Most players slam.")), a_packet())
    assert [(job.id, job.uses) for job in draft.jobs] == [("jump", [])] and draft.states == {}


@pytest.mark.parametrize("text, says", [("jobs: [", "Not valid YAML"), ("summary: x", "jobs"), (GOOD.replace("summary:", "price: 3\nsummary:"), "price"), (GOOD.replace("[5 enemies]", "[9 enemies]"), "highlighted")])
def test_a_draft_in_another_shape_is_refused(text, says):
    with pytest.raises(drafts.DraftInvalid, match=says):
        drafts.read(text)


# --- On the page ---

@pytest.fixture
def drafted(client):  # noqa: F811
    """A character that plays Sunder, and a draft about it."""
    with web.closing(connect(web.DB_FILE)) as db:
        db.executemany("INSERT INTO game_texts VALUES ('1.0', 'skill', ?, ?, ?)", [
            ("SunderPlayer", "Sunder", "Slams the / ground.\nHits 5 enemies\nLevel 1: Costs 3 Mana\nLevel 2: Costs 4 Mana"), ("HeftPlayer", "Heft", "Supported Skills deal 30% more damage"), ("LeapPlayer", "Leap", "Jumps")])
        db.commit()
    keep = keeper(client)
    you = keep("Brakka", gem("Leap"), gem("Sunder") + gem("Heft", support=True), nodes="1,2,4,5,7", level=96)
    client.put(f"/api/characters/{you}/skill", json={"skill": "SunderPlayer"})
    client.you, client.keep = you, keep
    return client


def collected():
    with web.closing(connect(web.DB_FILE)) as db:
        known = web.known_builds(db)
        one = known.asked(ADDRESS, "")
        people = web.basic.group(known.nothing, one, known.saved, "")[0]
        found = packet.collect(known.nothing, one, people)
        return found, packet.write(known.nothing, found)


def keep_draft(text):
    found, _ = collected()
    text = text.replace("Master", next(id for kind, id in found.things if kind == "passive" and packet.is_point(found.things[kind, id]))).split("passives:")[0] + "questions: [What breaks first]\n"
    return drafts.keep(web.DRAFTS_DIR, drafts.read(text), found, "Model", web.datetime.now().astimezone())


def test_the_packet_has_no_names_and_only_the_level_of_the_gem(drafted):
    found, text = collected()
    assert "Brakka" not in text and "player 1" in text
    assert found.things["skill", "HeftPlayer"].facts == ["Player 1 has it on Sunder"]
    assert sum(line.startswith("Level") for line in found.things["skill", "SunderPlayer"].lines) == 1


def test_a_draft_is_shown_marked_and_removed(drafted):
    assert "draft" not in drafted.get("/api/build", params={"build": ADDRESS}).json()
    keep_draft(GOOD.replace("It jumps far", "Most players jump far"))
    shown = drafted.get("/api/build", params={"build": ADDRESS}).json()
    assert [job["name"] for job in shown["jobs"]] == ["Slam"] and shown["basic"]["people"][0]["name"] == "Brakka"
    sunder, heft = shown["jobs"][0]["options"]
    assert sunder["gives"] == "Brakka hits 5 enemies." and sunder["who"] == heft["who"] == [0]
    assert [source["quote"] for source in heft["sources"]][1] == "Brakka has it on Sunder"
    draft = shown["draft"]
    assert (draft["by"], draft["dropped"], draft["changes"], draft["lost"]) == ("Model", 3, [], 0)
    assert any(point.get("because") == "It allows a third set." for point in shown["basic"]["ascendancy"])
    cards = {card["address"]: card["depth"] for card in drafted.get("/api/builds").json()["builds"]}
    assert cards[ADDRESS] == "draft"

    claim = draft["sheet"][0]["id"]
    score = drafted.post(f"/api/drafts/{ADDRESS}/marks", json={"claim": claim, "mark": "right"}).json()
    assert (score["marked"], score["right"], score["done"]) == (1, 1, False)
    assert drafted.get("/api/build", params={"build": ADDRESS}).json()["draft"]["sheet"][0]["mark"] == "right"
    assert drafted.post(f"/api/drafts/{ADDRESS}/marks", json={"claim": claim, "mark": None}).json()["marked"] == 0
    assert drafted.post(f"/api/drafts/{ADDRESS}/marks", json={"claim": "way 9.9", "mark": "right"}).status_code == 404
    assert drafted.post(f"/api/drafts/{ADDRESS}/marks", json={"claim": claim, "mark": "fine"}).status_code == 422

    assert drafted.delete(f"/api/drafts/{ADDRESS}").status_code == 200
    assert "draft" not in drafted.get("/api/build", params={"build": ADDRESS}).json()


def test_the_page_says_what_changed_since(drafted):
    keep_draft(GOOD)
    file = web.DRAFTS_DIR / f"{ADDRESS}.json"
    held = json.loads(file.read_text(encoding="utf-8"))
    held["version"], held["people"][0]["was"], held["rules"] = "0.9", "other", "other"
    held["people"].append({"id": "gone", "was": ""})
    file.write_text(json.dumps(held), encoding="utf-8")
    more = drafted.keep("Corvin", gem("Sunder"), nodes="1,2,4", level=96)
    drafted.put(f"/api/characters/{more}/skill", json={"skill": "SunderPlayer"})
    changes = " / ".join(drafted.get("/api/build", params={"build": ADDRESS, "you": drafted.you}).json()["draft"]["changes"])
    for part in ("the game was 0.9", "Brakka has changed", "1 of its characters is", "1 more character plays", "rules"):
        assert part in changes
    with web.closing(connect(web.DB_FILE)) as db:
        db.execute("UPDATE game_texts SET text = 'Slams the ground.' WHERE id = 'SunderPlayer'")
        db.commit()
    assert drafted.get("/api/build", params={"build": ADDRESS, "you": drafted.you}).json()["draft"]["lost"] == 1
    drafted.delete(f"/api/characters/{drafted.you}")      # nobody the draft is about is left
    assert "draft" not in drafted.get("/api/build", params={"build": ADDRESS}).json()


def test_a_broken_file_shows_the_basic_page(drafted):
    web.DRAFTS_DIR.mkdir()
    (web.DRAFTS_DIR / f"{ADDRESS}.json").write_text("{", encoding="utf-8")
    shown = drafted.get("/api/build", params={"build": ADDRESS})
    assert shown.status_code == 200 and "draft" not in shown.json()


def test_three_drafts_pass_at_nine_in_ten(tmp_path, monkeypatch):
    monkeypatch.setattr(drafts, "_likeness", lambda side: "")
    known, draft = a_packet(), drafts.read(GOOD)
    for number in range(3):
        known.one.address = f"build-{number}"
        kept = drafts.keep(tmp_path, draft, known, "Model", web.datetime.now())
        for claim in kept.sheet:
            drafts.mark(tmp_path, kept.address, claim, "right")
    assert len(kept.sheet) == len(drafts.claims(draft, known)) == 8      # fewer than ten, so all of them
    assert drafts.score(tmp_path) | {"passed": True, "done": True, "right": 24} == drafts.score(tmp_path)
    for claim in kept.sheet[:3]:
        drafts.mark(tmp_path, kept.address, claim, "unsure")
    assert not drafts.score(tmp_path)["passed"]
