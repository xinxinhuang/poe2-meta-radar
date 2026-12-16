from datetime import datetime

import httpx
import pytest

from radar.collector import Collector, FetchFailed, SourceStopped
from radar.db import connect
from radar.paths import SOURCES_FILE
from radar.sources import SourceList, SourceRefused, load_sources


def source_list(contact=None):
    return SourceList.model_validate({
        "collector": {"user_agent": "test/1", "contact": contact, "stop_for_day_on": [401, 403, 429]},
        "sources": {
            "good": {"status": "automatic", "base_url": "https://good.test/data/"},
            "polite": {"status": "automatic", "base_url": "https://polite.test/", "needs_contact": True},
            "byhand": {"status": "manual", "base_url": "https://byhand.test/"},
            "banned": {"status": "blocked", "base_url": "https://banned.test/"},
        },
    })


class Site:
    """A pretend website that records every request it receives."""

    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []

    def __call__(self, request):
        self.requests.append(request)
        answer = self.responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def build(tmp_path):
    def make(site, contact=None, clock=None):
        sleeps = []
        clock = clock or [datetime(2026, 12, 15, 8)]
        collector = Collector(source_list(contact), connect(":memory:"), tmp_path,
                              httpx.MockTransport(site), sleeps.append, lambda: clock[0])
        return collector, sleeps
    return make


@pytest.mark.parametrize("name", ["banned", "byhand", "unknown"])
def test_refused_sources_are_never_contacted(build, name):
    site = Site()
    collector, _ = build(site)
    with pytest.raises(SourceRefused):
        collector.fetch(name)
    assert site.requests == []


def test_real_source_list_refuses_what_the_plan_forbids():
    sources = load_sources(SOURCES_FILE)
    for name in ("maxroll", "poe_ninja_builds", "mobalytics", "reddit", "official_trade_site", "youtube_data_api"):
        with pytest.raises(SourceRefused):
            sources.url_for(name, "")


def test_the_poe2db_image_source_is_only_the_image_cdn():
    sources = load_sources(SOURCES_FILE)
    assert sources.url_for("poe2db_images", "Art/icon.webp") == "https://cdn.poe2db.tw/image/Art/icon.webp"
    with pytest.raises(SourceRefused):
        sources.url_for("poe2db_images", "https://poe2db.tw/us/Master_at_Arms")


@pytest.mark.parametrize("path", ["https://banned.test/x", "//banned.test/x", "/other", "../other", "a/../../b", "..\\b"])
def test_cannot_leave_the_approved_address(build, path):
    site = Site()
    collector, _ = build(site)
    with pytest.raises(SourceRefused):
        collector.fetch("good", path)
    assert site.requests == []


def test_redirect_is_not_followed(build):
    site = Site(httpx.Response(302, headers={"location": "https://banned.test/"}))
    collector, _ = build(site)
    with pytest.raises(FetchFailed):
        collector.fetch("good")
    assert len(site.requests) == 1


def test_contact_is_required_when_a_site_asks_for_one(build):
    site = Site(httpx.Response(200, content=b"ok"))
    with pytest.raises(SourceRefused):
        build(site)[0].fetch("polite")
    assert site.requests == []
    build(site, contact="https://example.test")[0].fetch("polite")
    assert site.requests[0].headers["user-agent"] == "test/1 (contact: https://example.test)"


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_no_stops_the_source_until_tomorrow(build, status):
    clock = [datetime(2026, 12, 15, 8)]
    site = Site(httpx.Response(status), httpx.Response(200, content=b"ok"))
    collector, _ = build(site, clock=clock)
    with pytest.raises(SourceStopped):
        collector.fetch("good", "a")
    clock[0] = datetime(2026, 12, 15, 20)
    with pytest.raises(SourceStopped):
        collector.fetch("good", "b")
    assert len(site.requests) == 1
    clock[0] = datetime(2026, 12, 16, 8)
    assert collector.fetch("good", "b") == b"ok"


def test_unchanged_files_are_not_downloaded_again(build):
    site = Site(httpx.Response(200, content=b"data", headers={"etag": '"v1"'}), httpx.Response(304))
    collector, sleeps = build(site)
    assert collector.fetch("good", "f.json") == b"data"
    assert collector.fetch("good", "f.json") == b"data"
    assert site.requests[1].headers["if-none-match"] == '"v1"'
    assert sleeps == [2.0]


def test_rate_limit_headers_increase_the_spacing_between_requests(build):
    site = Site(
        httpx.Response(200, content=b"one", headers={"x-rate-limit-rules": "client", "x-rate-limit-client": "2:10:10"}),
        httpx.Response(200, content=b"two"),
    )
    collector, sleeps = build(site)

    collector.fetch("good", "a")
    collector.fetch("good", "b")

    assert sleeps == [5.0]


def test_a_429_stop_records_retry_after(build):
    site = Site(httpx.Response(429, headers={"Retry-After": "12"}))
    collector, _ = build(site)
    with pytest.raises(SourceStopped) as stopped:
        collector.fetch("good", "a")
    assert "Retry-After: 12" in str(stopped.value)


def test_network_error_is_reported_and_logged(build):
    collector, _ = build(Site(httpx.ConnectError("offline")))
    with pytest.raises(FetchFailed):
        collector.fetch("good")
    assert "offline" in collector.db.execute("SELECT note FROM fetch_log").fetchone()["note"]


def test_a_failed_response_keeps_its_http_status(build):
    collector, _ = build(Site(httpx.Response(404)))
    with pytest.raises(FetchFailed) as failed:
        collector.fetch("good", "missing")
    assert failed.value.status == 404
