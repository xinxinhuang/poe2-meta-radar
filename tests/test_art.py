import json

import pytest

from radar import art, facts
from radar.collector import FetchFailed
from radar.db import connect
from test_facts import sample

WEBP = b"RIFF\x04\x00\x00\x00WEBPrest"


def pictured():
    """The facts sample, with pictures added the way RePoE names them."""
    files = {name: json.loads(content) for name, content in sample().items()}
    files["base_items"]["sword"]["visual_identity"] = {"dds_file": "Art/Sword.dds"}
    files["base_items"]["gem-item"] = {"name": "Engage", "visual_identity": {"dds_file": "Art/EngageGem.dds"}}
    files["base_items"]["blank"] = {"name": "Big Hit", "visual_identity": {"dds_file": "Art/BlankGem.dds"}}
    files["skill_gems"]["gem"].update(icon_dds_file="Art/Engage.dds", base_item={"id": "gem-item", "display_name": "Engage"})
    files["skill_gems"]["support"].update(icon_dds_file="Art/BigHit.dds", base_item={"id": "blank", "display_name": "Big Hit"},
                                          grants_skills=["SupportBigHit"])
    files["uniques"] = {
        "1": {"name": "Greentusk", "is_alternate_art": True, "visual_identity": {"dds_file": "Art/Other.dds"}},
        "2": {"name": "Greentusk", "visual_identity": {"dds_file": "Art/Greentusk.dds"}}}
    files["passive_skill_trees/Default"]["passives"]["7"]["icon"] = "Art/Third.dds"
    return {name: json.dumps(files[name]).encode() for name in art.FILES}


@pytest.fixture
def db():
    db = connect(":memory:")
    facts.import_files(db, "1.0", sample())
    art.import_paths(db, "1.0", pictured())
    return db


@pytest.mark.parametrize("asked, expected", [
    ("Test Sword", ("base", "Test Sword", "Art/Sword", None)),
    ("Greentusk", ("unique", "Greentusk", "Art/Greentusk", None)),        # not the alternate art
    ("EngagePlayer", ("skill", "Engage", "Art/Engage", "Art/EngageGem")),
    ("SupportBigHit", ("support", "Big Hit", "Art/BigHit", None)),        # a blank gem is no picture
    ("Third", ("passive", "Manifold Master", "Art/Third", None)),
])
def test_everything_is_found_by_the_name_the_build_uses(db, asked, expected):
    found = art.find(db, "1.0", asked)
    assert (found.kind, found.name, found.path, found.gem) == expected


def test_an_unknown_name_has_no_picture(db):
    assert art.find(db, "1.0", "Nothing") is None


def test_each_picture_is_fetched_once_and_bad_ones_are_reported(tmp_path):
    class Site:
        def __init__(self):
            self.asked = []

        def fetch(self, source, path, keep):
            assert source == "repoe" and keep is False
            self.asked.append(path)
            if "Gone" in path:
                raise FetchFailed("404")
            return b"<html>" if "Page" in path else WEBP

    site, paths = Site(), ["Art/A b", "Art/A b", "Art/Gone", "Art/Page"]
    assert art.collect(site, tmp_path, paths) == (1, ["Art/Gone", "Art/Page"])
    assert site.asked == ["Art/A b.webp", "Art/Gone.webp", "Art/Page.webp"]
    assert art.collect(site, tmp_path, ["Art/A b"]) == (0, []) and len(site.asked) == 3


def test_known_missing_pictures_are_not_requested_again(tmp_path):
    class Site:
        def __init__(self):
            self.asked = []

        def fetch(self, source, path, keep):
            self.asked.append(path)
            if "Gone" in path:
                raise FetchFailed("not found", 404)
            return b"<html>" if "Page" in path else WEBP

    db = connect(":memory:")
    site, paths = Site(), ["Art/A b", "Art/Gone", "Art/Page"]
    assert art.collect(site, tmp_path, paths, db, "1.0") == (1, ["Art/Gone", "Art/Page"])
    assert len(site.asked) == 3

    again = Site()
    assert art.collect(again, tmp_path, paths, db, "1.0") == (0, ["Art/Gone", "Art/Page"])
    assert again.asked == []
    assert db.execute("SELECT count(*) FROM art_missing WHERE version = '1.0'").fetchone()[0] == 2


@pytest.mark.parametrize("path", ["../secret", "Art/../../secret", "C:/Windows/x", "Art/a\\..\\b", "data/radar.db", "Art/a:b"])
def test_only_game_art_can_be_asked_for(tmp_path, path):
    with pytest.raises(ValueError):
        art.file_of(tmp_path, path)
