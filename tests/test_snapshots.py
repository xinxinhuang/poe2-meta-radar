"""Builds-table snapshots: what the browser saw, rounded DPS, skill popularity, and the local API."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from radar import snapshots, web

LIST = "https://poe.ninja/poe2/builds/conquerorsofwraeclast?class=Master+at+Arms"
NOW = datetime(2026, 12, 16, 16, 30, tzinfo=timezone.utc)
HEADERS = ["Name", "Level", "Life", "ES", "EHP", "DPS", "Keystones"]


def image(name):
    return {"alt": name, "title": "", "src": f"https://example.test/{name}.webp"}


def cell(text="", images=(), links=()):
    return {"text": text, "images": list(images), "links": list(links)}


def captured(name="erdo", skill="Eviscerate", dps="107k", level="98", life="2656", es="62", ehp="14k",
             keystones=("Giant's Blood",), href=None, **extra):
    slug = f"account-{level}"
    href = href or f"/poe2/builds/conquerorsofwraeclast/character/{slug}/{name}#i=4&search=class%3DMaster%2Bat%2BArms"
    return {
        "url": extra.pop("url", LIST), "title": "Master at Arms builds - Conquerors of Wraeclast - Path of Exile 2 - poe.ninja",
        "league": "Conquerors of Wraeclast", "time_machine": "Latest snapshot", "filters": ["Master at Arms"],
        "declared_total": extra.pop("declared_total", 26722), "headers": extra.pop("headers", HEADERS),
        "rows": extra.pop("rows", [{"cells": [
            cell(name, links=[{"text": name, "href": href}]), cell(level, [image("Master at Arms")]), cell(life),
            cell(es), cell(ehp), cell(dps, [image(skill)]), cell("", [image(one) for one in keystones]),
        ]}]),
    } | extra


def capture(**changes):
    return snapshots.Capture.model_validate(captured(**changes))


def rows(*people):
    return {"rows": [{"cells": (
        cell(person[0], links=[{"text": person[0], "href": f"/poe2/builds/x/character/account/{person[0]}"}]),
        cell("98", [image("Master at Arms")]), cell("2000"), cell("0"), cell("15k"),
        cell(person[2], [image(person[1])]),
        cell("", [image("Giant's Blood")] if len(person) < 4 else [image(one) for one in person[3]]),
    )} for person in people]}


@pytest.mark.parametrize("text, expected", [
    ("107k", 107000), ("1.4M", 1_400_000), ("2.9k", 2900), ("838k", 838000), ("45k", 45000),
    ("0", 0), (" 2,337 ", 2337), ("1.4 M", 1_400_000), ("", None), ("—", None), ("lots", None), (".5M", None),
])
def test_only_compact_display_numbers_become_estimates(text, expected):
    assert snapshots.displayed_number(text) == expected


@pytest.mark.parametrize("url, accepted", [
    (LIST, True), ("https://poe.ninja/poe2/builds/conquerorsofwraeclast/", True),
    ("https://poe.ninja/poe2/builds/conquerorsofwraeclast", True),
    ("https://poe.ninja/poe2/builds/conquerorsofwraeclast/character/acc/name", False),
    ("https://poe.ninja/poe2/builds", False), ("https://poe.ninja/poe2/economy", False),
    ("http://poe.ninja/poe2/builds/conquerorsofwraeclast", False),
    ("https://poe.ninja.evil.test/poe2/builds/conquerorsofwraeclast", False),
    ("https://user@poe.ninja/poe2/builds/conquerorsofwraeclast", False),
])
def test_only_poe2_builds_lists_are_accepted(url, accepted):
    assert snapshots.builds_url(url) is accepted


def test_a_row_keeps_every_cell_and_gets_its_useful_fields():
    raw = captured(
        name="Одна", skill="Earthshatter", dps="45k", ehp="30k", keystones=("Giant's Blood", "Blood Magic"),
        headers=HEADERS + ["Custom"], rows=[{"cells": [
            cell("Одна", links=[{"text": "Одна", "href": "/poe2/builds/conquerorsofwraeclast/character/account-98/name#i=4"}]),
            cell("98", [image("Master at Arms")]), cell("2337"), cell("0"), cell("30k"), cell("45k", [image("Earthshatter")]),
            cell("", [image("Giant's Blood"), image("Blood Magic")]), cell("not needed for the chart"),
        ]}],
    )
    kept = snapshots.normalize(snapshots.Capture.model_validate(raw), "one", NOW.isoformat())
    row = kept["rows"][0]
    assert (row["name"], row["url"]) == ("Одна", "https://poe.ninja/poe2/builds/conquerorsofwraeclast/character/account-98/name")
    assert (row["level"], row["life"], row["es"], row["ehp"], row["dps"]) == (98, 2337, 0, 30000, 45000)
    assert (row["dps_text"], row["skill"], row["skills"]) == ("45k", "Earthshatter", ["Earthshatter"])
    assert row["keystones"] == ["Giant's Blood", "Blood Magic"]
    assert kept["headers"][-1] == "Custom" and row["cells"][-1]["text"] == "not needed for the chart"
    assert kept["filters"] == ["Master at Arms"] and kept["league"] == "Conquerors of Wraeclast"
    assert kept["version"] == snapshots.VERSION and kept["id"] == "one"
    outside = captured(rows=[{"cells": [
        cell("x", links=[{"text": "x", "href": "https://example.test/poe2/builds/x/character/a/x"}]), *([cell("")] * 6),
    ]}])
    assert snapshots.normalize(capture(**outside), "one", NOW.isoformat())["rows"][0]["url"] == ""


def test_skill_rankings_keep_rounded_dps_as_a_distribution_not_a_fake_exact_number():
    raw = captured(**rows(
        ("a", "Eviscerate", "100k"), ("b", "Eviscerate", "300k"), ("c", "Eviscerate", "200k"),
        ("d", "Sunder", "50k"), ("e", "Sunder", "1.4M"), ("f", "", "50k", [],),
    ))
    kept = snapshots.normalize(capture(**raw), "one", NOW.isoformat())
    result = snapshots.stats(kept)
    assert (result["captured"], result["attributed"], result["unattributed"]) == (6, 5, 1)
    assert result["dps"] == {"samples": 6, "min": 50000, "q1": 62500, "median": 150000, "q3": 275000, "max": 1400000, "mean": 350000}
    evis, sunder = result["skills"]
    assert [(one["name"], one["count"], one["share"], one["dps_count"]) for one in result["skills"]] == [
        ("Eviscerate", 3, 0.5, 3), ("Sunder", 2, 1 / 3, 2)]
    assert {key: evis[key] for key in ("min", "q1", "median", "q3", "max", "mean")} == {
        "min": 100000, "q1": 150000, "median": 200000, "q3": 250000, "max": 300000, "mean": 200000}
    assert {key: sunder[key] for key in ("min", "q1", "median", "q3", "max")} == {
        "min": 50000, "q1": 387500, "median": 725000, "q3": 1062500, "max": 1400000}
    assert result["keystones"] == [{"name": "Giant's Blood", "count": 5, "share": 5 / 6}]
    assert kept["id"] == "one" and "stats" not in kept          # derived again on every read


def test_missing_and_zero_dps_stay_in_popularity_but_not_in_the_damage_chart():
    raw = capture(**rows(("a", "Sunder", "100k"), ("b", "Sunder", "0"), ("c", "Sunder", "")))
    kept = snapshots.normalize(raw, "one", NOW.isoformat())
    sunder = snapshots.stats(kept)["skills"][0]
    assert (sunder["count"], sunder["dps_count"], sunder["median"], sunder["max"]) == (3, 1, 100000, 100000)
    raw = capture(**rows(("a", "Sunder", "0")))
    sunder = snapshots.stats(snapshots.normalize(raw, "one", NOW.isoformat()))["skills"][0]
    assert (sunder["count"], sunder["dps_count"], sunder["median"], sunder["max"]) == (1, 0, None, None)


def test_snapshots_are_separate_atomic_files_newest_first(tmp_path):
    folder = tmp_path / "snapshots"
    assert snapshots.listing(folder) == []
    first = snapshots.save(folder, capture(), NOW)
    second = snapshots.save(folder, capture(name="erdo", dps="108k"), NOW)
    third = snapshots.save(folder, capture(name="another", dps="99k"), NOW + timedelta(seconds=1))
    assert (first["id"], second["id"], third["id"]) == ("20261216T163000", "20261216T163000-2", "20261216T163001")
    assert snapshots.load(folder, first["id"]) == first
    listed = snapshots.listing(folder)
    assert [one["id"] for one in listed] == [third["id"], second["id"], first["id"]]
    assert [(one["captured"], one["declared_total"], one["filters"]) for one in listed] == [(1, 26722, ["Master at Arms"])] * 3
    assert not list(folder.glob("*.new"))

    (folder / "broken.json").write_text("{not json")
    (folder / "other.json").write_text(json.dumps({"version": 1, "id": "other", "rows": "no"}))
    assert len(snapshots.listing(folder)) == 3
    for bad in ("../20261216T163000", "", "nope", "other"):
        with pytest.raises(KeyError):
            snapshots.load(folder, bad)
    assert snapshots.remove(folder, second["id"]) is True and snapshots.remove(folder, second["id"]) is False
    assert [one["id"] for one in snapshots.listing(folder)] == [third["id"], first["id"]]


def test_refuses_a_changed_or_partly_loaded_table_with_a_readable_reason():
    missing_dps = captured(headers=["Name", "Level", "Life", "ES", "EHP", "Keystones"], rows=[{"cells": [cell("x")] * 6}])
    with pytest.raises(snapshots.SnapshotRefused, match="no longer shows DPS"):
        snapshots.normalize(snapshots.Capture.model_validate(missing_dps), "one", NOW.isoformat())
    short = captured(rows=[{"cells": [cell("x")] * 3}])
    with pytest.raises(snapshots.SnapshotRefused, match="3 cells but the table has 7 columns"):
        snapshots.normalize(snapshots.Capture.model_validate(short), "one", NOW.isoformat())
    without_name = captured(rows=[{"cells": [cell(""), cell("98"), cell("1"), cell("0"), cell("1k"), cell("45k", [image("Sunder")]), cell("")]}])
    with pytest.raises(snapshots.SnapshotRefused, match="has no name"):
        snapshots.normalize(snapshots.Capture.model_validate(without_name), "one", NOW.isoformat())
    with pytest.raises(ValueError, match="same name"):
        capture(headers=HEADERS + ["DPS"], rows=[{"cells": [cell("x")] * 8}])
    with pytest.raises(ValueError, match="Path of Exile 2 builds list"):
        capture(url="https://poe.ninja/poe2/builds/conquerorsofwraeclast/character/a/b")


def test_snapshot_api_roundtrip_and_page(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "SNAPSHOTS_DIR", tmp_path / "snapshots")
    client = TestClient(web.app)
    page = client.get("/snapshots")
    assert page.status_code == 200 and "Meta snapshots" in page.text and "Popular main skills" in page.text
    assert client.get("/style.css").status_code == 200
    for path in ("/builds", "/items", "/prices", "/me", "/snapshots"):
        assert '/shell.js' in client.get(path).text
    assert 'href="/snapshots"' in client.get("/shell.js").text
    assert client.get("/api/snapshots").json() == {"snapshots": []}
    sent = client.post("/api/snapshots", json=captured(**rows(("a", "Eviscerate", "107k"), ("b", "Sunder", "1.4M"))))
    assert sent.status_code == 200
    kept = sent.json()
    assert (kept["captured"], kept["captured_at"]) and kept["id"]
    listed = client.get("/api/snapshots").json()["snapshots"]
    assert listed[0]["id"] == kept["id"] and listed[0]["captured"] == 2
    found = client.get(f"/api/snapshots/{kept['id']}").json()
    assert [(one["name"], one["count"], one["median"]) for one in found["stats"]["skills"]] == [("Sunder", 1, 1400000), ("Eviscerate", 1, 107000)]
    assert found["rows"][0]["name"] == "a" and found["headers"] == HEADERS
    assert client.get("/api/snapshots/nope").status_code == 404
    assert client.delete("/api/snapshots/nope").status_code == 404
    assert client.delete(f"/api/snapshots/{kept['id']}").json() == {}
    assert client.get("/api/snapshots").json() == {"snapshots": []}
    short = client.post("/api/snapshots", json=captured(rows=[{"cells": [cell("x")] * 3}]))
    assert short.status_code == 422 and isinstance(short.json()["detail"], str)
    assert "cells" in short.json()["detail"]
    wrong_host = client.post("/api/snapshots", json=captured(url="https://example.test/poe2/builds/x"))
    assert wrong_host.status_code == 422


def test_over_long_cells_are_trimmed_but_too_many_rows_are_refused():
    long = captured(rows=[{"cells": [cell("y" * 5000, [image("A" * 500)] * 30, links=[{"text": "t", "href": "h" * 3000}] * 30)]}],
                    headers=["Name"])
    kept = snapshots.Capture.model_validate(long).rows[0].cells[0]
    assert len(kept.text) == 400 and len(kept.images) == 12 and len(kept.images[0].alt) == 160
    assert len(kept.links) == 12 and len(kept.links[0].href) == 800
    with pytest.raises(ValueError):
        capture(rows=[{"cells": [cell("x")]}] * 501, headers=["Name"])
