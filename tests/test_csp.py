"""Per-response nonce CSP for every HTML page."""

import re
from html.parser import HTMLParser

import pytest

from test_web import client  # noqa: F401, the app with the sample data

PAGES = ("/login", "/register", "/account", "/prices", "/items", "/builds", "/me", "/snapshots", "/?build=anything")
REMOTE = {"cf-connecting-ip": "198.51.100.60", "host": "buildrival.com", "x-forwarded-proto": "https"}


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag.lower(), {name.lower(): value for name, value in attrs}))


def inspect(page):
    header = page.headers["content-security-policy"]
    found = re.search(r"script-src 'nonce-([A-Za-z0-9_-]+)' 'strict-dynamic'", header)
    assert found, header
    nonce = found.group(1)
    parser = Tags()
    parser.feed(page.text)
    tags = [attrs for tag, attrs in parser.elements if tag in ("script", "style")]
    assert tags and all(attrs.get("nonce") == nonce for attrs in tags)
    assert not any(any(name.startswith("on") for name in attrs) for tag, attrs in parser.elements if tag != "html")
    assert not any("style" in attrs for tag, attrs in parser.elements)
    return nonce, header, tags


def test_every_html_page_has_a_fresh_strict_nonce_policy(client):  # noqa: F811
    client.cookies.clear()
    seen = set()
    for path in PAGES:
        page = client.get(path)
        assert page.status_code == 200, (path, page.status_code)
        nonce, header, tags = inspect(page)
        assert nonce not in seen
        seen.add(nonce)
        assert len(nonce) >= 20
        assert "default-src 'none'" in header
        assert "script-src-attr 'none'" in header
        assert f"style-src 'self' 'nonce-{nonce}'" in header
        assert "style-src-attr 'none'" in header
        assert "img-src 'self'" in header
        assert "connect-src 'self' https://challenges.cloudflare.com" in header
        assert "frame-src https://challenges.cloudflare.com" in header
        assert "form-action 'self'" in header and "base-uri 'none'" in header
        assert "object-src 'none'" in header and "frame-ancestors 'none'" in header
        assert "'unsafe-inline'" not in header and "'unsafe-eval'" not in header
        assert page.headers["x-frame-options"] == "DENY" and page.headers["x-content-type-options"] == "nosniff"

    first = client.get("/prices")
    second = client.get("/prices")
    assert inspect(first)[0] != inspect(second)[0] != nonce


def test_turnstile_script_receives_the_same_nonce_and_origin_allowance(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("POE2_RADAR_TURNSTILE_SITE_KEY", "public-test-sitekey")
    monkeypatch.setenv("POE2_RADAR_TURNSTILE_SECRET", "private-test-secret")
    client.cookies.clear()
    page = client.get("/login", headers=REMOTE)
    nonce, header, tags = inspect(page)
    cloudflare = [attrs for attrs in tags if "challenges.cloudflare.com" in (attrs.get("src") or "")]
    assert cloudflare and cloudflare[0]["nonce"] == nonce
    assert "private-test-secret" not in page.text and "private-test-secret" not in header


def test_html_error_responses_keep_the_nonce_policy(client):  # noqa: F811
    client.cookies.clear()
    failed = client.post("/login", data={"username": "unlucky-name", "password": "wrong-password"}, follow_redirects=False)
    assert failed.status_code == 401
    assert inspect(failed)[0]


def test_non_html_assets_are_not_rewritten(client):  # noqa: F811
    for path in ("/style.css", "/app.js", "/shell.js"):
        answer = client.get(path)
        assert answer.status_code == 200 and "nonce-" not in answer.headers["content-security-policy"]


def test_svg_tree_sets_dynamic_styles_through_cssom_not_a_style_attribute(client):  # noqa: F811
    script = client.get("/tree.js").text
    assert 'node.style.cssText = value' in script
    assert 'node.setAttribute("style"' not in script and "node.setAttribute('style'" not in script
