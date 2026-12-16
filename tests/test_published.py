import gzip
from datetime import datetime, timezone

import pytest

from radar import published
from radar.collector import FetchFailed
from radar.db import connect
from radar.paths import SOURCES_FILE
from radar.sources import SourceRefused, load_sources

NOON = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)


def card(video, creator="carn", ascendancy="Master-at-Arms", age="3d", links="", more=""):
    return (f'<div class="build-group-wrap"><span class="build-card-tag--date build-card-date-slot">{age}\nago</span>'
            f'<div class="build-card" data-class-slug="duelist"><div class="build-card-portrait"><img src="x" alt="{ascendancy}" width="1"></div>'
            f'<div class="build-card-body"><a href="https://www.youtube.com/watch?v={video}" target="_blank" class="build-card-title" title="x">Swords &amp; {video}</a>'
            f'<span class="build-card-tag build-card-tag--metric">53.3k</span><span class="build-card-tag build-card-tag--version now">1.0 Conquerors</span>'
            f'<span class="build-card-tag build-card-tag--class" data-class-slug="duelist">Duelist</span>'
            f'<a href="/poe2/author/{creator}" class="build-card-tag build-card-tag--author">{creator.title()}</a>{links}</div></div></div>{more}')


def episode(video, age="1d"):
    return (f'<div class="build-series-episodes"><div class="build-series-episode-row"><span class="build-card-tag--date">{age}\nago</span>'
            f'<a class="build-series-title" href="https://www.youtube.com/watch?v={video}" target="_blank">Update</a></div></div>')


def section(skills, *cards):
    names = "".join(f'<h2 class="skill-header-name text-nudge-down">{skill}</h2>' for skill in skills)
    return f'<section class="skill-group" id="x"><header>{names}</header>{"".join(cards)}</section>'


def page(*sections):
    filler = section(["Arc"], *(card(f"filler{n}", f"maker{n}") for n in range(published.FEWEST)))
    return "".join([filler, *sections])


def read(*sections):
    return {video.id: video for video in published.parse(page(*sections), NOON)}


class Site:
    def __init__(self, raw_dir, text):
        self.raw_dir, self.text, self.asked = raw_dir, text, []

    def fetch(self, source, path="", params=None, keep=True):
        self.asked.append((source, path))
        return self.text.encode()


@pytest.fixture
def db():
    return connect(":memory:")


def test_a_card_says_who_what_and_when():
    links = '<a href="/poe2/build/aaa" class="build-card-tag">Details</a><a href="https://pobb.in/xyz" class="build-card-tag">pob</a>'
    video = read(section(["Eviscerate"], card("aaa", links=links)))["aaa"]
    assert (video.title, video.creator, video.creator_name) == ("Swords & aaa", "carn", "Carn")
    assert (video.ascendancy, video.class_name, video.league) == ("Master-at-Arms", "Duelist", "1.0 Conquerors")
    assert (video.published, video.skills) == ("2026-12-13", {"Eviscerate"})
    assert video.code_url == "https://pobb.in/xyz" and video.has_page


def test_a_series_is_several_videos_by_one_creator():
    found = read(section(["Eviscerate"], card("aaa", age="6d", more=episode("bbb"))))
    assert (found["aaa"].published, found["bbb"].published) == ("2026-12-10", "2026-12-15")
    assert found["bbb"].creator == "carn" and found["bbb"].ascendancy == "Master-at-Arms"


def test_pairs_classes_and_unsorted_videos():
    found = read(section(["Ancestral Warrior Totem", "Sunder"], card("aaa")), section(["Sunder"], card("aaa")),
                 section(["Cyclone"], card("ccc", ascendancy="Duelist")), section(["Uncategorized"], card("ddd")))
    assert found["aaa"].skills == {"Ancestral Warrior Totem", "Sunder"}
    assert found["ccc"].ascendancy is None
    assert found["ddd"].skills == set()


@pytest.mark.parametrize("age, day", [("5min", "2026-12-16"), ("13h", "2026-12-15"), ("2w", "2026-12-02"), ("1mo", "2026-11-16")])
def test_ages_become_days(age, day):
    assert read(section(["Eviscerate"], card("aaa", age=age)))["aaa"].published == day


@pytest.mark.parametrize("text", ["<html></html>", page(section(["Eviscerate"], card("aaa").replace("/poe2/author/", "/people/")))])
def test_a_changed_page_is_refused(text):
    with pytest.raises(published.ListChanged):
        published.parse(text, NOON)


def test_the_list_is_asked_for_once_a_day_and_its_page_is_kept(db, tmp_path):
    site = Site(tmp_path, page(section(["Eviscerate"], card("aaa"))))
    assert published.update(site, db, NOON) == f"{published.FEWEST + 1} new videos, 1 day on record"
    before = list(map(tuple, db.execute("SELECT * FROM published_videos")))
    assert published.update(site, db, NOON.replace(hour=18)) == "already read today"
    assert site.asked == [("poebuilds_cc", "poe2/skills")]
    assert list(map(tuple, db.execute("SELECT * FROM published_videos"))) == before
    assert gzip.decompress((tmp_path / "poebuilds_cc" / "2026-12-16.html.gz").read_bytes()).decode() == site.text


def test_first_seen_stays_when_a_later_day_adds_to_it(db, tmp_path):
    site = Site(tmp_path, page(section(["Eviscerate"], card("aaa"))))
    published.update(site, db, NOON)
    site.text = page(section(["Eviscerate"], card("aaa", age="1w"), card("bbb", "new", age="2h")), section(["Sunder"], card("ccc", age="2h")))
    assert published.update(site, db, NOON.replace(day=17)) == "2 new videos, 2 days on record"
    old = db.execute("SELECT published, first_seen, last_seen FROM published_videos WHERE video = 'aaa'").fetchone()
    assert tuple(old) == ("2026-12-13", "2026-12-16", "2026-12-17")
    assert published.first_seen(db, "Master-at-Arms", "Eviscerate") == "2026-12-16"
    assert published.first_seen(db, "Master-at-Arms", "Sunder") == "2026-12-17"
    assert published.first_seen(db, "Titan", "Sunder") is None


def test_a_page_we_could_not_read_is_not_asked_for_again_that_day(db, tmp_path):
    site = Site(tmp_path, "<html>a new design</html>")
    for _ in range(2):
        with pytest.raises(published.ListChanged):
            published.update(site, db, NOON)
    assert len(site.asked) == 1
    assert not published.read_on(db, "2026-12-16")


def test_a_failed_request_leaves_no_day(db, tmp_path):
    class Down(Site):
        def fetch(self, *_, **__):
            raise FetchFailed("down")
    with pytest.raises(FetchFailed):
        published.update(Down(tmp_path, ""), db, NOON)
    assert not published.read_on(db, "2026-12-16")


def test_only_the_list_page_may_be_read():
    sources = load_sources(SOURCES_FILE)
    assert sources.url_for("poebuilds_cc", "poe2/skills") == "https://www.poebuilds.cc/poe2/skills"
    for path in ("", "poe2/build/4CgLynVjLSQ", "api/build-pob", "poe2/top", "poe2/skills/../build/x", "poe2/author/carn"):
        with pytest.raises(SourceRefused):
            sources.url_for("poebuilds_cc", path)


def test_a_press_opens_one_build_page_and_its_code_and_nothing_else():
    sources = load_sources(SOURCES_FILE)
    for path in ("poe2/build/4CgLynVjLSQ", "api/build-pob"):
        assert sources.url_for("poebuilds_cc", path, pressed=True) == f"https://www.poebuilds.cc/{path}"
    for path in ("", "poe2/build/", "poe2/build/4CgLynVjLSQ/top", "poe2/build/../../secret", "api/gem-tip", "poe2/top", "poe2/author/carn"):
        with pytest.raises(SourceRefused):
            sources.url_for("poebuilds_cc", path, pressed=True)
    with pytest.raises(SourceRefused):      # a press changes nothing for the other sources
        sources.url_for("poe_ninja_builds", "x", pressed=True)
