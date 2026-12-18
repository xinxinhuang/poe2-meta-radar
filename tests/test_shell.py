"""The left navigation rail, its price-trends front page, and its profile endpoint."""

from test_web import client  # noqa: F401, the app with the sample data


def test_price_trends_is_the_front_page_and_builds_has_its_own_url(client):  # noqa: F811
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 303 and home.headers["location"] == "/prices"
    prices = client.get("/prices")
    assert prices.status_code == 200 and "Price trends" in prices.text
    builds = client.get("/builds")
    assert builds.status_code == 200 and 'id="menu"' in builds.text and "Builds" in builds.text
    # A build-map link still lives at /?build=<address>.
    assert 'id="stations"' in client.get("/", params={"build": "x"}).text


def test_every_app_page_loads_the_shared_rail_instead_of_the_old_top_nav(client):  # noqa: F811
    for path in ("/prices", "/builds", "/items", "/alerts", "/me", "/snapshots"):
        page = client.get(path)
        assert page.status_code == 200
        assert '/shell.css' in page.text and '/shell.js' in page.text and '/wizard-bg.js' in page.text
        assert '<nav aria-label="Pages">' not in page.text
    for path in ("/login", "/register", "/account"):
        assert '/wizard-bg.js' in client.get(path).text
    shell = client.get("/shell.js")
    stylesheet = client.get("/shell.css")
    assert shell.status_code == 200 and stylesheet.status_code == 200
    script = shell.text
    for target in ('href="/prices"', 'href="/builds"', 'href="/me"', 'href="/items"', 'href="/alerts"', 'href="/snapshots"', 'href="/account"', '"/api/nav"'):
        assert target in script
    assert "rail-profile-empty" in script and 'a.textContent = "?"' in script
    assert 'href = "/builds?new=1"' in script or 'href="/builds?new=1"' in script
    assert ".rail-add.open .rail-new" in stylesheet.text and "@media (max-width: 760px)" in stylesheet.text


def test_rail_endpoint_lists_the_account_and_saved_profile_circles(client):  # noqa: F811
    empty = client.get("/api/nav").json()
    assert empty["account"] == {"name": "Owner", "owner": True, "signed_in": False}
    assert empty["profiles"] == []
    made = client.post("/api/profiles", json={"address": "Duelist1-EvisceratePlayer", "label": "Test main"}).json()
    rail = client.get("/api/nav").json()
    assert len(rail["profiles"]) == 1
    saved = rail["profiles"][0]
    assert (saved["id"], saved["skill"], saved["where"], saved["label"], saved["address"]) == (
        made["id"], made["skill"], made["ascendancy_name"], "Test main", "Duelist1-EvisceratePlayer",
    )


def test_characters_onboarding_has_three_illustrated_steps(client):  # noqa: F811
    html = client.get("/me").text
    assert "Three steps, about a minute." in html
    assert "Developer mode" in html and "Load unpacked" in html and "chrome://extensions" in html
    assert "Download the extension" in html and "Save your character" in html
    assert "mock-switch" in html and "mock-extension" in html
    assert "mock-unzip" in html and html.count("mock-piece") >= 4 and "mock-dir" in html
    assert "setup-address" in html and "setup-copy-btn" in html and "setup-mark" in html and "setup-url-address" in html
    # The old paragraph that crammed the whole extension setup into one line is gone.
    assert "unzip, open <code>chrome://extensions</code>" not in html


def test_characters_have_quick_delete_with_top_undo_and_redo(client):  # noqa: F811
    html = client.get("/me").text
    for marker in ('id="undo-delete"', 'id="redo-delete"', "char-chip-x", "main-delete", "function quickDelete", "async function undoDelete", "async function redoDelete"):
        assert marker in html
    assert "char-chip-link" in html and "profileLinkIcon" in html and "Open original page for" in html
    assert 'confirm(`Remove ' not in html
    assert "Remove a saved character" not in html
    assert "beforeunload" not in html and "confirm(" not in html.split("async function quickDelete", 1)[1].split("function drawPick", 1)[0]


def test_gear_search_keeps_the_useful_note_and_drops_the_extra_controls(client):  # noqa: F811
    html = client.get("/me").text
    # The level presets, per-player anchor and long "how the search works" tips are gone.
    for gone in (
        "Max level:", "Searching up to level", "Or anchor to one compared player", "function levelSwitch",
        "function anchor(", "Custom fixed floor", "Covered by ${meta.short} baseline", "as strong", "always with",
        "taken-out\" }, el(\"h4\"", "button.poe-dps",
    ):
        assert gone not in html
    # The useful caveat remains, a removed modifier can still be restored, and the baseline is one short line.
    for kept in (
        "Not searched for: ${unsupported}", "Removed (${plan.out.length})", "Use ${state.like}% of the median",
        "Already counted in the ${meta.label} minimum", "${refInfo.fromOthers ? \"others'\" : \"your\"} median: ",
        'className: "poe-dps"', "function uniqueGuide", "function itemFilters", "Corrupted modifiers", "Selected modifiers",
        "20%+ quality", "1+ open socket",
    ):
        assert kept in html
    # Pressing a DPS or defence figure no longer silently anchors the search to that player.
    assert 'className: "poe-dps", type: "button"' not in html


def test_gear_uses_a_paper_doll_loadout_with_zoom_and_anoint_recipes(client):  # noqa: F811
    html = client.get("/me").text
    for marker in ("function drawLoadout", "function chooseSlot", "function anointGuide", 'className: "loadout"', 'className: "slot doll-slot"',
                   "Weapon 1 Set 3", "prefers-reduced-motion", "transform: scale(1.8)", "transform: scale(1.5)", 'className: "loadout-focus"',
                   'className: "focus-art-wrap"', 'className: "focus-name"',
                   "transition: transform .2s", "anoint.searchable", "mod.anoint.recipes[0].emotions",
                   "Two notables share this name; both recipes are shown."):
        assert marker in html
    assert "page-next" not in html and "page-prev" not in html and "rotateY(" not in html
    assert "transform: scale(1.08)" not in html and "transform: scale(1.15)" not in html and "transform: scale(2)" not in html and "transform: scale(2.5)" not in html
    assert 'className: "chip slot"' not in html


def test_class_picker_uses_large_base_class_portraits_with_hover_ascendancies(client):  # noqa: F811
    html = client.get("/builds").text
    assert "class-card" in html and "class-portrait" in html and "class-asc-panel" in html and "class-asc-bg" in html
    assert "class-asc-title" not in html and "class-hint" not in html
    assert "/portraits/${encodeURIComponent(group.name)}" in html
    assert 'className: "choice-card"' not in html
    assert "wizard-mode" in html and "wizard-stage" in html and "/wizard-bg.js" in html
    bg = client.get("/wizard-bg.js")
    assert bg.status_code == 200 and "window.WizardBG" in bg.text and "prefers-reduced-motion" in bg.text
    assert "wizard-mode" not in bg.text          # the dot field is global, not gated to the wizard
    for name in ("Druid", "Duelist", "Huntress", "Mercenary", "Monk", "Ranger", "Shadow", "Sorceress", "Warrior", "Witch"):
        portrait = client.get(f"/portraits/{name}")
        assert portrait.status_code == 200 and portrait.headers["content-type"] == "image/png"
        assert portrait.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert client.get("/portraits/NotAClass").status_code == 404


def test_login_art_is_a_public_dotted_grey_background(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("POE2_RADAR_PASSWORD", "test-secret")
    login = client.get("/login")
    assert login.status_code == 200
    assert '<body class="auth-login">' in login.text
    assert '<div class="auth-backdrop" aria-hidden="true"></div>' in login.text
    assert 'url("/login-bg.jpg")' in login.text and 'rel="preload" as="image" href="/login-bg.jpg"' in login.text
    # The artwork is blurred, desaturated and lightened before the circular dot mask is applied.
    assert "filter: blur(4px) grayscale(.8) saturate(.32) brightness(1.12) contrast(.86)" in login.text
    assert "mask-image: radial-gradient(circle at center" in login.text
    assert "--surface: rgba(252,252,250,.89)" in login.text
    # Registration keeps the plain shared form appearance.
    assert '<body class="auth-login">' not in client.get("/register").text
    # Both the artwork and the auth pages' shared assets load before a visitor has signed in.
    art = client.get("/login-bg.jpg", follow_redirects=False)
    assert art.status_code == 200 and art.headers["content-type"] == "image/jpeg"
    assert art.headers["cache-control"] == "public, max-age=86400"
    assert art.content[:2] == b"\xff\xd8" and len(art.content) > 100_000
    for asset, content_type in (("/shell.css", "text/css"), ("/wizard-bg.js", "javascript")):
        response = client.get(asset, follow_redirects=False)
        assert response.status_code == 200 and content_type in response.headers["content-type"]
    assert "auth-login" in client.get("/wizard-bg.js").text


def test_sign_in_register_and_account_screens_use_the_buildrival_name(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("POE2_RADAR_PASSWORD", raising=False)
    client.cookies.clear()
    for path in ("/login", "/register", "/account"):
        page = client.get(path)
        assert page.status_code == 200
        assert '<div class="brand"><i>B</i>BuildRival</div>' in page.text
        assert "<title>BuildRival —" in page.text
        assert "Meta Radar" not in page.text
    assert "← Back to BuildRival" in client.get("/login").text
