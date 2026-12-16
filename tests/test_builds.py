from copy import deepcopy

import pytest
import yaml

from radar import builds, facts
from radar.db import connect
from radar.paths import BUILDS_DIR
from test_facts import sample

RECORD = {
    "name": "Test", "key": {"skill": "EvisceratePlayer", "ascendancy": "Duelist1"}, "character": "Duelist", "reviewed_for": "1.0", "summary": "Loop",
    "jobs": [{"id": "gain", "name": "Gain charges", "why": "Needed", "options": [{
        "name": "Engage", "gives": "Charges", "needs": ["A Parried enemy"],
        "evidence": [
            {"skill": "EngagePlayer", "says": "level 10: grants 2"},
            {"keyword": "ParriedDebuff", "says": "50% more Attack Damage"},
            {"passive": "Third", "says": "third_set 1"},
            {"mod": "SwordImplicitGrantsTwoHandParry1", "says": "Parry (two-handed)"},
            {"mod": "Phys8", "says": "170% increased"},
            {"unique": "Greentusk Sanctuary Sword", "says": "applies Parried"},
        ]}]}],
}


@pytest.fixture
def db():
    db = connect(":memory:")
    facts.import_files(db, "1.0", sample())
    db.execute("INSERT INTO unique_texts VALUES ('Greentusk Sanctuary Sword', 'Greentusk', 'Engage applies Parried', '2026-12-15T13:00')")
    return db


def record(tmp_path, change=lambda data: None):
    data = deepcopy(RECORD)
    change(data)
    file = tmp_path / "test.yaml"
    file.write_text(yaml.safe_dump(data), encoding="utf-8")
    return builds.load(file)


def option(data):
    return data["jobs"][0]["options"][0]


def test_every_kind_of_source_is_found_and_named(db, tmp_path):
    report = builds.review(db, "1.0", record(tmp_path))
    assert report.problems == [] and not report.unreviewed
    findings = report.findings[0][2]
    assert [f.name for f in findings] == [
        "Engage", "Parried", "Manifold Master", "Built into 1 base", "Modifier, item level 82+", "Greentusk"]
    assert findings[0].line == "Level 10: Grants 2" and findings[0].source == "game data 1.0"
    assert findings[5].source == "poe.ninja, 2026-12-15"


def test_a_patch_that_changes_the_wording_flags_the_build(db, tmp_path):
    changed = sample()
    changed["skills"] = changed["skills"].replace(b"Grants 2", b"Grants 1 less")
    facts.import_files(db, "1.1", changed)
    report = builds.review(db, "1.1", record(tmp_path))
    assert len(report.problems) == 1 and "no longer says" in report.problems[0]
    assert report.summary.startswith("REVIEW")


def test_a_new_version_asks_for_a_review_even_when_the_wording_matches(db, tmp_path):
    facts.import_files(db, "1.1", sample())
    report = builds.review(db, "1.1", record(tmp_path))
    assert report.problems == [] and report.summary.startswith("REVIEW")


def test_part_of_a_number_does_not_count(db, tmp_path):
    def cut(data):
        option(data)["evidence"] = [{"mod": "Phys8", "says": "70% increased"}]  # the game says 170%
    assert len(builds.review(db, "1.0", record(tmp_path, cut)).problems) == 1


def test_long_lines_are_quoted_around_the_words_that_matter():
    evidence = builds.Evidence(skill="a", says="the words")
    finding = builds.Finding(evidence, "found", "A", "lead " * 40 + "the words " + "tail " * 40, "")
    assert finding.quote(30) == "... the words tail tail tail tail ..."


def test_an_unknown_source_is_reported(db, tmp_path):
    def rename(data):
        option(data)["evidence"] = [{"skill": "Nonsense", "says": "anything"}]
    report = builds.review(db, "1.0", record(tmp_path, rename))
    assert "was not found" in report.problems[0]


@pytest.mark.parametrize("change", [
    lambda data: option(data).pop("needs"),
    lambda data: option(data).update(needs=[]),
    lambda data: option(data).update(evidence=[]),
    lambda data: option(data).update(evidence=[{"says": "no source"}]),
    lambda data: option(data).update(evidence=[{"skill": "a", "mod": "b", "says": "two sources"}]),
    lambda data: option(data).update(evidence=[{"skill": "a", "says": ""}]),
    lambda data: option(data).update(sourse="typo"),
    lambda data: data["jobs"].append(data["jobs"][0]),
    lambda data: data.update(jobs=[]),
])
def test_an_option_without_conditions_or_a_source_is_refused(tmp_path, change):
    with pytest.raises(builds.BuildInvalid):
        record(tmp_path, change)


def test_broken_yaml_is_refused(tmp_path):
    (tmp_path / "bad.yaml").write_text("name: [", encoding="utf-8")
    with pytest.raises(builds.BuildInvalid):
        builds.load(tmp_path / "bad.yaml")


def test_the_eviscerate_record_covers_the_five_jobs():
    build = builds.load(BUILDS_DIR / "eviscerate.yaml")
    assert [job.id for job in build.jobs] == [
        "apply-parried", "gain-charges", "spend-charges", "deal-damage", "sustain-mana"]


@pytest.mark.parametrize("changes, message", [
    ({"uses": ["Mana"]}, "not listed under states"),
    ({"uses": ["Charges"]}, "no job makes"),
])
def test_the_map_cannot_show_a_step_that_nothing_feeds(tmp_path, changes, message):
    def change(data):
        data["states"] = {"Charges": {}}
        data["jobs"][0].update(changes)
    with pytest.raises(builds.BuildInvalid, match=message):
        record(tmp_path, change)


ROUTE = {"name": "Both", "gives": "All of it", "needs": ["Two swords"], "costs": ["Damage"],
         "steps": [{"job": "gain", "option": "Engage", "does": "Opens"}, {"job": "gain", "option": "Engage", "does": "Follows"}],
         "evidence": [{"keyword": "ParriedDebuff", "says": "50% more Attack Damage"}]}


def test_a_route_is_checked_against_the_game_like_any_option(db, tmp_path):
    report = builds.review(db, "1.0", record(tmp_path, lambda data: data.update(routes=[ROUTE])))
    assert report.problems == [] and "all 7 claims" in report.summary
    wrong = ROUTE | {"evidence": [{"keyword": "ParriedDebuff", "says": "60% more"}]}
    problems = builds.review(db, "1.0", record(tmp_path, lambda data: data.update(routes=[wrong]))).problems
    assert len(problems) == 1 and problems[0].startswith("Route > Both")


def test_a_route_cannot_use_an_option_that_is_not_there(tmp_path):
    wrong = ROUTE | {"steps": [ROUTE["steps"][0], {"job": "gain", "option": "Gone", "does": "Nothing"}]}
    with pytest.raises(builds.BuildInvalid, match="no option named Gone"):
        record(tmp_path, lambda data: data.update(routes=[wrong]))


SURVEY = {
    "listed": 2, "name": "poebuilds.cc", "url": "https://www.poebuilds.cc/poe2?skill=Test",
    "read": "15 Dec 2026", "about": "Two published builds.",
}


def ascendancy(**changes):
    point = {
        "name": "First", "passive": "Third", "gives": "G", "because": "B",
        "evidence": [{"passive": "Third", "says": "third_set 1"}],
        "pick": ["Pick"],
        "choices": [{"name": "Pick", "gives": "G", "evidence": [{"passive": "Third", "says": "third_set 1"}]}],
    }
    return {
        "id": "Duelist1", "name": "Master at Arms", "of": "Duelist", "builds": 1,
        "ladder": "Ladder", "fits": "Fits", "order": "Order",
        "points": [point],
        "guides": [{"name": "Guide", "url": "https://example.com/guide", "read": "15 Dec 2026",
                    "same_build": True, "takes": ["First", "Pick"]}],
    } | changes


def test_ascendancies_need_a_survey(tmp_path):
    with pytest.raises(builds.BuildInvalid, match="ascendancies need a survey"):
        record(tmp_path, lambda data: data.update(ascendancies=[ascendancy()]))


def test_an_ascendancy_path_must_be_takeable(tmp_path):
    def wrong_after(data):
        data.update(survey=SURVEY)
        asc = ascendancy()
        asc["points"][0]["after"] = "First"
        data["ascendancies"] = [asc]

    with pytest.raises(builds.BuildInvalid, match="First comes before First"):
        record(tmp_path, wrong_after)

    def too_expensive(data):
        data.update(survey=SURVEY)
        asc = ascendancy()
        asc["points"][0]["through"] = ["A"] * 8
        data["ascendancies"] = [asc]

    with pytest.raises(builds.BuildInvalid, match="path costs 9 points"):
        record(tmp_path, too_expensive)


@pytest.mark.parametrize("change, message", [
    (lambda asc: asc["guides"][0].update(takes=["First", "Nope"]), "takes something unknown: Nope"),
    (lambda asc: asc["points"][0].update(pick=["Nope"]), "has no choice named Nope"),
    (lambda asc: asc.update(builds=3), "use more builds than the survey lists"),
])
def test_an_ascendancy_cannot_name_things_that_are_not_there(tmp_path, change, message):
    def bad(data):
        data.update(survey=SURVEY)
        asc = ascendancy()
        change(asc)
        data["ascendancies"] = [asc]

    with pytest.raises(builds.BuildInvalid, match=message):
        record(tmp_path, bad)


@pytest.mark.parametrize("highlights, message", [
    (["30% more"], "is not in what it gives"),
    ([" "], "is not in what it gives"),
    (["20% more damage", "damage while"], "overlaps another highlight"),
])
def test_highlights_are_words_from_the_sentence(tmp_path, highlights, message):
    def point(data):
        data.update(survey=SURVEY)
        asc = ascendancy()
        asc["points"][0].update(gives="Deal 20% more damage while moving", highlights=highlights)
        data["ascendancies"] = [asc]

    def option(data):
        data["jobs"][0]["options"][0].update(gives="Deal 20% more damage while moving", highlights=highlights)

    for change in (point, option):
        with pytest.raises(builds.BuildInvalid, match=message):
            record(tmp_path, change)


def test_everything_on_the_eviscerate_map_has_its_key_words_marked():
    build = builds.load(BUILDS_DIR / "eviscerate.yaml")
    points = [point for ascendancy in build.ascendancies for point in ascendancy.points]
    options = [option for job in build.jobs for option in job.options]
    plain = [thing.name for thing in (*options, *points, *(c for p in points for c in p.choices)) if not thing.highlights]
    assert plain == []


def test_ascendancy_claims_are_checked_against_the_game_like_any_option(db, tmp_path):
    report = builds.review(db, "1.0", record(tmp_path, lambda data: data.update(survey=SURVEY, ascendancies=[ascendancy()])))
    assert report.problems == [] and "all 8 claims" in report.summary

    def wrong(data):
        data.update(survey=SURVEY)
        asc = ascendancy()
        asc["points"][0]["choices"][0]["evidence"] = [{"passive": "Third", "says": "third_set 2"}]
        data["ascendancies"] = [asc]

    problems = builds.review(db, "1.0", record(tmp_path, wrong)).problems
    assert len(problems) == 1 and problems[0].startswith("Master at Arms > Pick")
