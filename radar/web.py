"""The web pages. On this PC they open as the host; a shared copy asks each visitor to register or sign in and keeps their saved data apart."""

import base64
import hashlib
import hmac
import html
import io
import json
import math
import os
import re
import secrets
import threading
import time
import zipfile
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qs, quote, urlsplit

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParameter
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from . import accounts, alerts, art, basic, builds, catalog, character, drafts, gear, levels, movers, neversink, overview, patches, prices, profiles, snapshots, turnstile, versions, view, worth
from . import db as database
from .collector import Collector, FetchFailed, SourceStopped
from .paths import ANNOUNCED_FILE, ART_DIR, BUILDS_DIR, CHARACTERS_DIR, DATA_DIR, DB_FILE, DRAFTS_DIR, EXTENSION_DIR, PROFILES_FILE, SNAPSHOTS_DIR, SOURCES_FILE, USERS_DIR
from .rate_limit import SlidingWindowLimiter
from .sources import SourceRefused, load_sources

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)
_movers: dict[tuple, dict] = {}            # the newest answer of /api/movers, until prices are collected again
_kept: dict[tuple, view.Subject] = {}     # one for each build file that was opened, and one for builds without a file

_COOKIE = "radar_session"
_LOGIN_WINDOW = 300.0
_LOGIN_LIMIT = 10
_failed_logins: dict[str, list[float]] = {}
_login_lock = threading.Lock()
_FAILED_LOGINS_MAX = 4096
_traffic_limits = SlidingWindowLimiter({
    "sign_in": (20, 5 * 60),          # every sign-in POST, before the password is checked
    "register": (10, 15 * 60),        # every registration POST, including bad invite codes
    "api_account": (120, 60),         # signed-in API requests, per account
    "api_anonymous": (30, 60),        # unauthenticated API requests, per client address
}, max_keys=8192)


def access_password() -> str:
    return os.environ.get("POE2_RADAR_PASSWORD", "")


def _same_secret(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _safe_next(target: str) -> str:
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target and "\r" not in target and "\n" not in target:
        return target
    return "/"


def _plain_http_visit(request: Request) -> bool:
    """Cloudflare says which scheme the visitor used: X-Forwarded-Proto and CF-Visitor carry it."""
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    visitor = request.headers.get("cf-visitor", "").replace(" ", "").lower()
    return proto == "http" or '"scheme":"http"' in visitor


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def _client_key(request: Request) -> str:
    for header in ("cf-connecting-ip", "x-forwarded-for"):
        value = request.headers.get(header, "").split(",")[0].strip()
        if value:
            return value
    return request.client.host if request.client else "unknown"


def _is_local_request(request: Request) -> bool:
    """A direct visit on this PC, not a tunnel or reverse proxy. Only such a visit can fall back to the host account."""
    if any(name in request.headers for name in ("cf-connecting-ip", "x-forwarded-for", "x-forwarded-host", "forwarded")):
        return False
    host = (urlsplit("//" + request.headers.get("host", "")).hostname or "").lower()
    if host not in ("localhost", "127.0.0.1", "::1", "testserver"):
        return False
    client = request.client.host if request.client else ""
    return client in ("127.0.0.1", "::1", "localhost", "testclient")


def _needs_invite(request: Request) -> bool:
    """Registering through a tunnel or proxy needs an invite code; on this PC itself it does not."""
    return not _is_local_request(request)


def _same_origin(request: Request) -> bool:
    """A form post from one of this site's own pages. Browsers send Origin with every POST, so a page on
    another site cannot make the local owner (who needs no cookie on this PC) create or delete invites."""
    origin = request.headers.get("origin")
    if origin is None:
        return True
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip().lower()
    return bool(host) and urlsplit(origin).netloc.lower() == host


PUBLIC_URL = os.environ.get("BUILDRIVAL_URL", "https://buildrival.com").rstrip("/")
TURNSTILE_SITE_SETTING = "POE2_RADAR_TURNSTILE_SITE_KEY"
TURNSTILE_SECRET_SETTING = "POE2_RADAR_TURNSTILE_SECRET"


def _request_hostname(request: Request) -> str:
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    return (urlsplit("//" + host).hostname or "").lower()


def _turnstile_keys() -> tuple[str, str]:
    """Both keys must be set; while either is absent remote forms work as before without Turnstile."""
    site = os.environ.get(TURNSTILE_SITE_SETTING, "").strip()
    secret = os.environ.get(TURNSTILE_SECRET_SETTING, "").strip()
    return (site, secret) if site and secret else ("", "")


def _turnstile_site_key(request: Request) -> str:
    """Turnstile runs on tunnel visits only; localhost keeps its direct-owner workflow and tests offline."""
    if _is_local_request(request):
        return ""
    return _turnstile_keys()[0]


@dataclass(frozen=True)
class UserSpace:
    """The folders one signed-in account may read and write."""
    account: accounts.Account
    characters_dir: Path
    snapshots_dir: Path
    profiles_file: Path
    drafts_dir: Path


def owner_space() -> UserSpace:
    return UserSpace(accounts.OWNER_ACCOUNT, CHARACTERS_DIR, SNAPSHOTS_DIR, PROFILES_FILE, DRAFTS_DIR)


def space_for(account: accounts.Account) -> UserSpace:
    if account.owner:
        return owner_space()
    base = USERS_DIR / account.id
    return UserSpace(account, base / "characters", base / "snapshots", base / "profiles.json", base / "drafts")


def account_of(request: Request) -> accounts.Account:
    return getattr(request.state, "account", None) or accounts.OWNER_ACCOUNT


def user_space(request: Request) -> UserSpace:
    return space_for(account_of(request))


# What one registered account may keep under data/users/<id>. The owner's own files have no limit.
ACCOUNT_BYTES = 20 * 1024 * 1024
ACCOUNT_CHARACTERS = 100
ACCOUNT_SNAPSHOTS = 50
_storage_lock = threading.Lock()    # one quota check and write at a time for every account


def _bytes_in(folder: Path) -> int:
    return sum(file.stat().st_size for file in folder.rglob("*") if file.is_file()) if folder.is_dir() else 0


def ensure_room(space: UserSpace, kind: Literal["characters", "snapshots", "other"]) -> None:
    """Refuse a new save that would take a registered account past its limits.

    Quick-deleted characters wait in the account's trash for Undo; when the account is full they go first,
    oldest first, before anything is refused."""
    if space.account.owner:
        return
    if kind == "characters" and len(list(space.characters_dir.glob("*.json"))) >= ACCOUNT_CHARACTERS:
        raise HTTPException(413, f"This account already keeps {ACCOUNT_CHARACTERS} characters. Delete some first.")
    if kind == "snapshots" and len(list(space.snapshots_dir.glob("*.json"))) >= ACCOUNT_SNAPSHOTS:
        raise HTTPException(413, f"This account already keeps {ACCOUNT_SNAPSHOTS} snapshots. Delete some first.")
    base = USERS_DIR / space.account.id
    used = _bytes_in(base)
    if used < ACCOUNT_BYTES:
        return
    trash = space.characters_dir / ".trash"
    for file in sorted(trash.glob("*.json"), key=lambda one: one.stat().st_mtime) if trash.is_dir() else []:
        used -= file.stat().st_size
        file.unlink(missing_ok=True)
        if used < ACCOUNT_BYTES:
            return
    raise HTTPException(413, f"This account's saved data is full ({ACCOUNT_BYTES // (1024 * 1024)} MB). Delete some snapshots or characters first.")


def _account_from_request(request: Request, password: str) -> accounts.Account | None:
    """Resolve a bearer extension token, a session cookie, or Basic auth to an account."""
    auth = request.headers.get("authorization", "")
    cookie = request.cookies.get(_COOKIE, "")
    if not auth and not cookie:
        return None
    with closing(database.connect(DB_FILE)) as db:
        if auth.lower().startswith("bearer "):
            found = accounts.account_from_api_token(db, auth[7:].strip())
            if found:
                return found
        if cookie:
            found = accounts.account_from_session(db, cookie)
            if found:
                return found
        if auth.lower().startswith("basic "):
            try:
                decoded = base64.b64decode(auth[6:].strip()).decode("utf-8")
                username, supplied = decoded.split(":", 1)
            except (ValueError, UnicodeDecodeError):
                return None
            found, wait = _basic_login(db, username, supplied, password)
            if wait:
                request.state.login_wait = max(getattr(request.state, "login_wait", 0), wait)
            return found
    return None


def _basic_login(db, username: str, supplied: str, owner_password: str) -> tuple[accounts.Account | None, int]:
    """Basic auth shares the durable backoff. The owner password keeps legacy any-username support."""
    if accounts.login_key(username) == accounts.OWNER:
        return accounts.login(db, username, supplied, owner_password)
    owner_wait = accounts.login_wait(db, accounts.OWNER)
    if owner_password and supplied and _same_secret(supplied, owner_password):
        if owner_wait:
            return None, owner_wait
        accounts.clear_login_failures(db, accounts.OWNER)
        return accounts.OWNER_ACCOUNT, 0
    found, wait = accounts.login(db, username, supplied)
    if found is None:
        if owner_wait:
            wait = max(wait, owner_wait)
        elif owner_password:
            # A wrong Basic guess may be aimed at the owner password under any username. Count it there too.
            wait = max(wait, accounts.record_login_failure(db, accounts.OWNER))
    return found, wait


def _set_session_cookie(response: Response, token: str, request: Request) -> None:
    response.set_cookie(_COOKIE, token, max_age=accounts.SESSION_SECONDS, httponly=True,
                        samesite="lax", secure=_is_https(request), path="/")


_AUTH_STYLE = """
:root { color-scheme: light dark; --plane: #f4f4f5; --surface: #ffffff; --ink: #191919; --ink-2: #666666; --border: rgba(11,11,11,.12); --accent: #1f6cc4; --warn: #b42318; }
@media (prefers-color-scheme: dark) { :root { --plane: #0b0b0b; --surface: #191919; --ink: #efefef; --ink-2: #9c9c9c; --border: rgba(255,255,255,.12); --accent: #62a8f5; --warn: #f97066; } }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 24px; background: var(--plane); color: var(--ink); font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { position: relative; z-index: 1; width: 100%; max-width: 420px; }
.brand { display: flex; align-items: center; gap: 10px; margin-bottom: 14px; color: var(--ink-2); font-size: 13px; font-weight: 750; letter-spacing: .01em; }
.brand i { display: inline-grid; place-items: center; width: 28px; height: 28px; border-radius: 7px; background: var(--accent); color: #fff; font-style: normal; font-weight: 800; letter-spacing: 0; }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 26px; box-shadow: 0 12px 34px rgba(0,0,0,.06); }
h1 { margin: 0 0 8px; font-size: 23px; line-height: 1.2; letter-spacing: -.01em; }
.lead { margin: 0 0 20px; color: var(--ink-2); font-size: 14px; }
.field { margin-top: 14px; }
label { display: block; margin-bottom: 6px; font-size: 13px; font-weight: 600; }
input[type=text], input[type=password] { width: 100%; padding: 10px 12px; border: 1px solid var(--border); border-radius: 8px; background: var(--plane); color: var(--ink); font: inherit; }
input:focus { outline: 2px solid color-mix(in srgb, var(--accent) 45%, transparent); outline-offset: 1px; border-color: var(--accent); }
button, .button { display: block; width: 100%; margin-top: 20px; padding: 11px 14px; border: 0; border-radius: 8px; background: var(--accent); color: #fff; font: inherit; font-weight: 600; text-align: center; text-decoration: none; cursor: pointer; }
.alt { margin: 16px 0 0; color: var(--ink-2); font-size: 13px; text-align: center; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
.hint { margin: 6px 0 0; color: var(--ink-2); font-size: 12px; }
.err { margin: 0 0 14px; padding: 9px 11px; border-radius: 8px; background: color-mix(in srgb, var(--warn) 10%, transparent); color: var(--warn); font-size: 13px; font-weight: 600; }
.notice { margin: 0 0 14px; padding: 9px 11px; border-radius: 8px; background: color-mix(in srgb, var(--accent) 9%, transparent); color: var(--ink-2); font-size: 13px; }
.back { display: block; margin-top: 16px; text-align: center; font-size: 13px; color: var(--ink-2); }

/* The sign-in screen keeps a light palette: the artwork sits in a light-grey dotted screen, softened and blurred. */
body.auth-login { color-scheme: light; --plane: #f0f2ef; --surface: rgba(252,252,250,.89); --ink: #1b211e; --ink-2: #59615d; --border: rgba(26,34,29,.14); --accent: #1f6cc4; --warn: #b42318; background: #e7e9e6; overflow-x: hidden; }
.auth-backdrop { --halo-x: clamp(270px, calc(36vw - 15px), 460px); --halo-y: clamp(500px, 56vh, 600px); position: fixed; inset: 0; z-index: 0; overflow: hidden; pointer-events: none; background: radial-gradient(ellipse at 50% 36%, #eff0ee 0%, #e7e9e6 54%, #dee2de 100%); }
.auth-backdrop::before {
  content: ""; position: absolute; inset: -16px;
  background: #d8dbd8 url("/login-bg.jpg") 50% 40% / cover no-repeat;
  filter: blur(4px) grayscale(.8) saturate(.32) brightness(1.12) contrast(.86);
  -webkit-mask-image: radial-gradient(circle at center, #000 0 2px, transparent 2.45px);
  mask-image: radial-gradient(circle at center, #000 0 2px, transparent 2.45px);
  -webkit-mask-size: 9px 9px; mask-size: 9px 9px;
  -webkit-mask-position: center; mask-position: center;
  -webkit-mask-repeat: repeat; mask-repeat: repeat;
  opacity: .9;
}
.auth-backdrop::after {
  content: ""; position: absolute; inset: 0;
  background:
    radial-gradient(ellipse var(--halo-x) var(--halo-y) at 50% 50%, rgba(231,233,230,.95) 0%, rgba(231,233,230,.88) 45%, rgba(231,233,230,.52) 78%, rgba(231,233,230,0) 100%),
    linear-gradient(180deg, rgba(231,233,230,.5) 0%, rgba(231,233,230,.06) 24%, rgba(231,233,230,.06) 76%, rgba(231,233,230,.48) 100%);
}
.auth-login main { z-index: 1; }
.auth-login #wizard-bg { display: none; }
.auth-login .card { background: var(--surface); border-radius: 16px; box-shadow: 0 26px 64px rgba(25,34,29,.16), 0 3px 10px rgba(25,34,29,.07); -webkit-backdrop-filter: blur(18px) saturate(.85); backdrop-filter: blur(18px) saturate(.85); }
@media (max-width: 620px) {
  .auth-backdrop { --halo-x: 290px; --halo-y: 530px; }
  .auth-backdrop::after {
    background:
      radial-gradient(ellipse var(--halo-x) var(--halo-y) at 50% 50%, rgba(231,233,230,.95) 0%, rgba(231,233,230,.88) 45%, rgba(231,233,230,.52) 78%, rgba(231,233,230,0) 100%),
      linear-gradient(180deg, rgba(231,233,230,.25) 0%, rgba(231,233,230,0) 24%, rgba(231,233,230,0) 76%, rgba(231,233,230,.34) 100%);
  }
}
"""


def _auth_html(mode: str, next_url: str = "/", error: str = "", username: str = "", local: bool = False, notice: str = "",
               invite: str = "", need_invite: bool = False, turnstile_key: str = "") -> str:
    """The sign-in and registration pages. Their styling is inline so they still look right before a session exists."""
    login = mode == "login"
    title = "Sign in" if login else "Create your account"
    lead = ("Your characters, build profiles and snapshots stay private to your account."
            if login else "Create an account for your own characters, build profiles and snapshots. Build guides and prices are shared.")
    safe_next = html.escape(_safe_next(next_url), quote=True)
    safe_name = html.escape(username, quote=True)
    error_html = f'<p class="err" role="alert">{html.escape(error)}</p>' if error else ""
    notice_html = f'<p class="notice">{html.escape(notice)}</p>' if notice else ""
    register_next = html.escape(next_url if next_url not in ("", "/") else "/me", quote=True)
    turnstile_html = (f'\n  <div class="cf-turnstile" data-sitekey="{html.escape(turnstile_key, quote=True)}" '
                      f'data-action="{mode}" data-theme="auto"></div>') if turnstile_key else ""
    turnstile_script = ('\n<script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>'
                        if turnstile_key else "")
    if login:
        local_html = '<p class="notice">This copy is not shared yet. You can register an account here, or use the app as its local owner.</p>' if local else ""
        fields = f"""
  <div class="field">
    <label for="username">Username</label>
    <input id="username" name="username" type="text" value="{safe_name}" maxlength="32" autocomplete="username" autocapitalize="none" spellcheck="false" autofocus>
  </div>
  <div class="field">
    <label for="password">Password</label>
    <input id="password" name="password" type="password" maxlength="200" autocomplete="current-password" required>
  </div>
  <p class="hint">App owner: leave the username blank and enter the owner password.</p>{turnstile_html}
  <button type="submit">Sign in</button>
  <p class="alt">New here? <a href="/register?next={register_next}">Create an account</a></p>"""
    else:
        local_html = ""
        invite_html = ""
        if need_invite:
            focus = "" if invite else " autofocus"
            invite_html = f"""
  <div class="field">
    <label for="invite">Invite code</label>
    <input id="invite" name="invite" type="text" value="{html.escape(invite, quote=True)}" maxlength="32" autocomplete="off" autocapitalize="characters" spellcheck="false" required{focus}>
    <p class="hint">Accounts here are by invite for now. Ask the person who sent you the link for a code.</p>
  </div>"""
        name_focus = " autofocus" if not need_invite or invite else ""
        fields = f"""{invite_html}
  <div class="field">
    <label for="username">Username</label>
    <input id="username" name="username" type="text" value="{safe_name}" minlength="3" maxlength="32" pattern="[A-Za-z0-9][A-Za-z0-9_.\\-]{{2,31}}" autocomplete="username" autocapitalize="none" spellcheck="false" required{name_focus}>
    <p class="hint">3–32 characters: letters, numbers, dots, dashes or underscores.</p>
  </div>
  <div class="field">
    <label for="password">Password</label>
    <input id="password" name="password" type="password" minlength="8" maxlength="200" autocomplete="new-password" required>
    <p class="hint">At least 8 characters.</p>
  </div>
  <div class="field">
    <label for="confirm">Confirm password</label>
    <input id="confirm" name="confirm" type="password" minlength="8" maxlength="200" autocomplete="new-password" required>
  </div>{turnstile_html}
  <button type="submit">Create account</button>
  <p class="alt">Already have an account? <a href="/login?next={safe_next}">Sign in</a></p>"""
    action = "/login" if login else "/register"
    back = '<a class="back" href="/">← Back to BuildRival</a>' if local else ""
    body_class = ' class="auth-login"' if login else ""
    backdrop = '<div class="auth-backdrop" aria-hidden="true"></div>\n' if login else ""
    preload = '<link rel="preload" as="image" href="/login-bg.jpg">\n' if login else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BuildRival — {title}</title>
<style>{_AUTH_STYLE}</style>
<link rel="stylesheet" href="/shell.css">
<script src="/wizard-bg.js" defer></script>
{preload}</head>
<body{body_class}>
{backdrop}<main>
  <div class="brand"><i>B</i>BuildRival</div>
  <section class="card">
    <h1>{title}</h1>
    <p class="lead">{lead}</p>
    {notice_html}{error_html}{local_html}
    <form method="post" action="{action}">
      <input type="hidden" name="next" value="{safe_next}">
      {fields}
    </form>
  </section>
  {back}
</main>{turnstile_script}
</body>
</html>"""


def _account_html(account: accounts.Account, signed_in: bool, shared: bool, invites: list[dict] | None = None,
                  tokens: list[dict] | None = None) -> str:
    name = "Owner (host)" if account.owner else account.username
    intro = ("The original data files belong to the host account: its characters, build profiles, snapshots and drafts stay here."
             if account.owner else "Your characters, build profiles, snapshots and extension token belong only to this account.")
    shared_line = ("Build guides, item prices and published builds are shared by everyone." if shared
                   else f"Friends use {urlsplit(PUBLIC_URL).netloc} and need an invite code from the card below to create their own accounts.")
    signout = ('<form method="post" action="/logout"><button class="secondary" type="submit">Sign out</button></form>' if signed_in else "")
    invites_html = _invites_html(invites) if account.owner and invites is not None else ""
    tokens_html = _tokens_html(tokens or [])
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BuildRival — Account</title>
<style>{_AUTH_STYLE}
.user {{ margin: 0 0 4px; font-size: 19px; font-weight: 650; }}
.sub {{ margin: 0 0 18px; color: var(--ink-2); font-size: 13px; }}
.actions {{ display: grid; gap: 8px; margin-top: 18px; }}
.actions .button {{ margin-top: 0; }}
.secondary {{ background: transparent; color: var(--ink); border: 1px solid var(--border); }}
.split {{ display: flex; gap: 8px; }}
.split > * {{ flex: 1; }}
body.has-rail {{ display: block; }}
#invites, #extensions {{ margin-top: 16px; }}
#invites h2, #extensions h2 {{ margin: 0 0 6px; font-size: 17px; }}
#extensions li.invite button {{ margin-top: 8px; }}
.invite-make {{ margin-top: 14px; align-items: stretch; }}
.invite-make select {{ padding: 10px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); color: var(--ink); font: inherit; }}
.invite-make button {{ margin-top: 0; }}
ul.invites {{ list-style: none; margin: 16px 0 0; padding: 0; display: grid; gap: 10px; }}
li.invite {{ padding: 12px; border: 1px solid var(--border); border-radius: 10px; }}
li.invite.spent {{ opacity: .6; }}
.invite-head {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; }}
.invite-head code {{ font-size: 17px; font-weight: 650; letter-spacing: .06em; }}
li.invite .split {{ margin-top: 10px; }}
li.invite button {{ margin-top: 0; padding: 8px 10px; font-size: 13px; }}
body.has-rail main {{ max-width: 468px; margin: 40px auto 56px; padding: 0 24px; }}
@media (max-width: 760px) {{ body.has-rail main {{ margin: 28px auto 42px; padding: 0 18px; }} }}
</style>
<link rel="stylesheet" href="/shell.css">
<script src="/shell.js" defer></script>
<script src="/wizard-bg.js" defer></script>
</head>
<body class="has-rail">
<main>
  <div class="brand"><i>B</i>BuildRival</div>
  <section class="card">
    <p class="sub">Signed in as</p>
    <p class="user">{html.escape(name)}</p>
    <p class="lead">{intro}</p>
    <p class="lead">{shared_line}</p>
    <div class="actions">
      <a class="button" href="/prices">Back to the app</a>
      <a class="button secondary" href="/extension.zip" download="poe2-meta-radar-extension.zip">Download Chrome extension</a>
    </div>
    <p class="hint">The extension zip is pre-configured for this account, so it can save characters and builds tables to your own collection. Reload it in chrome://extensions after replacing an older copy.</p>
    {signout}
  </section>
  {tokens_html}
  {invites_html}
</main>
</body>
</html>"""


def _day(text: str | None) -> str:
    return text[:10] if text else ""


def _tokens_html(tokens: list[dict]) -> str:
    """Each downloaded extension that can still save to this account, with a way to stop it."""
    if not tokens:
        return """
  <section class="card" id="extensions">
    <h2>Chrome extensions</h2>
    <p class="hint">No downloaded extension can save to this account. Download one above to start.</p>
  </section>"""
    rows = []
    for token in tokens:
        used = f"last used {_day(token['last_used_at'])}" if token["last_used_at"] else "not used yet"
        ends = datetime.fromtimestamp(token["expires_at"]).strftime("%Y-%m-%d") if token["expires_at"] else ""
        rows.append(f"""
      <li class="invite">
        <div class="invite-head"><span>Downloaded {html.escape(_day(token['created_at']))}</span><span class="hint">{html.escape(used)}</span></div>
        <p class="hint">Stops working {html.escape(ends)} unless it is used before then.</p>
        <form method="post" action="/account/tokens/revoke"><input type="hidden" name="id" value="{int(token['id'])}"><button class="secondary" type="submit">Stop this extension</button></form>
      </li>""")
    return f"""
  <section class="card" id="extensions">
    <h2>Chrome extensions</h2>
    <p class="lead">Each extension zip you download carries its own key. A key stops working after 90 days without use, or when you stop it here. Stop one you no longer use, or that someone else may have.</p>
    <ul class="invites">{"".join(rows)}</ul>
    <form method="post" action="/account/tokens/revoke"><input type="hidden" name="id" value="all"><button class="secondary" type="submit">Stop all extensions</button></form>
  </section>"""


def _invites_html(invites: list[dict]) -> str:
    """The owner's card for making, copying and stopping invite codes."""
    rows = []
    for item in invites:
        code = item["code"]
        shown = html.escape(accounts.show_invite(code))
        link = html.escape(f"{PUBLIC_URL}/register?invite={accounts.show_invite(code)}", quote=True)
        left = item["uses_left"]
        state = "used up" if left <= 0 else ("1 use left" if left == 1 else f"{left} uses left")
        who = ", ".join(html.escape(name) for name in item["used_by"])
        joined = f'<p class="hint">Joined with it: {who}</p>' if who else ""
        copy = (f'<button type="button" class="secondary copy" data-link="{link}">Copy link</button>' if left > 0 else "")
        rows.append(f"""
      <li class="invite{' spent' if left <= 0 else ''}">
        <div class="invite-head"><code>{shown}</code><span class="hint">{state}</span></div>
        {joined}
        <div class="split">
          {copy}
          <form method="post" action="/account/invites/delete"><input type="hidden" name="code" value="{html.escape(code, quote=True)}"><button class="secondary" type="submit">{'Remove' if left <= 0 else 'Stop this code'}</button></form>
        </div>
      </li>""")
    listing = f'<ul class="invites">{"".join(rows)}</ul>' if rows else '<p class="hint">No invite codes yet.</p>'
    return f"""
  <section class="card" id="invites">
    <h2>Invite friends</h2>
    <p class="lead">Creating an account on {html.escape(urlsplit(PUBLIC_URL).netloc)} needs an invite code. Send a friend the link; the code is already filled in.</p>
    <form method="post" action="/account/invites" class="split invite-make">
      <select name="uses" aria-label="How many people can use it">
        <option value="1">For 1 person</option>
        <option value="5">For 5 people</option>
        <option value="20">For 20 people</option>
      </select>
      <button type="submit">Make an invite</button>
    </form>
    {listing}
  </section>
  <script>
  document.querySelectorAll("button.copy").forEach(function (button) {{
    button.addEventListener("click", function () {{
      navigator.clipboard.writeText(button.dataset.link).then(function () {{
        button.textContent = "Copied";
        setTimeout(function () {{ button.textContent = "Copy link"; }}, 1500);
      }});
    }});
  }});
  </script>"""


_FORM_LIMIT = 16 * 1024   # sign-in, registration and invite forms are a few hundred bytes


async def _small_form(request: Request, limit: int = _FORM_LIMIT) -> dict[str, list[str]]:
    """Read a small form post, refusing anything larger before it is held in memory."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, "Form too large")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise HTTPException(413, "Form too large")
    return parse_qs(body.decode("utf-8", errors="ignore"))


_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
HSTS = "max-age=15552000"   # 180 days; https only, sent by every proxied https answer
_CSP_TAG = re.compile(r"<(script|style)\b([^>]*)>", re.IGNORECASE)


def _page_policy(nonce: str) -> str:
    """Strict policy for HTML pages. Scripts load only with this response's nonce; Turnstile is the only remote origin."""
    return (
        "default-src 'none'; "
        f"script-src 'nonce-{nonce}' 'strict-dynamic'; script-src-attr 'none'; "
        f"style-src 'self' 'nonce-{nonce}'; style-src-attr 'none'; "
        "img-src 'self'; connect-src 'self' https://challenges.cloudflare.com; "
        "frame-src https://challenges.cloudflare.com; form-action 'self'; "
        "base-uri 'none'; object-src 'none'; frame-ancestors 'none'"
    )


def _html_response(request: Request, body: str, status_code: int = 200, headers: dict[str, str] | None = None) -> HTMLResponse:
    """One fresh nonce per HTML response, put on every script/style element and in the CSP header."""
    nonce = getattr(request.state, "csp_nonce", "")
    if not nonce:
        nonce = secrets.token_urlsafe(18)
        request.state.csp_nonce = nonce

    def with_nonce(match: re.Match) -> str:
        attrs = match.group(2)
        if re.search(r"\bnonce\s*=", attrs, re.IGNORECASE):
            return match.group(0)
        return f'<{match.group(1)}{attrs} nonce="{nonce}">'

    clean_headers = dict(headers or {})
    clean_headers["Content-Security-Policy"] = _page_policy(nonce)
    return HTMLResponse(_CSP_TAG.sub(with_nonce, body), status_code=status_code, headers=clean_headers)


async def _turnstile_problem(request: Request, body: dict[str, list[str]], action: str) -> tuple[str, int] | None:
    """Return a readable error when remote human verification fails; consume a valid token exactly once."""
    if not _turnstile_site_key(request):
        return None
    secret = _turnstile_keys()[1]
    token = ((body.get("cf-turnstile-response") or [""])[0]).strip()
    result = await turnstile.verify(token, _client_key(request), secret, action, _request_hostname(request))
    if result.unavailable:
        return "Human verification is temporarily unavailable. Please try again in a moment.", 503
    if not result.ok:
        return "Complete the human verification and try again.", 400
    with closing(database.connect(DB_FILE)) as db:
        if not accounts.consume_turnstile_token(db, token, at=time.time()):
            return "That verification was already used. Refresh the page and try again.", 400
    return None


def _prune_failed_logins(now: float) -> None:
    """Drop expired failure records so a stream of different addresses cannot grow the map forever."""
    if len(_failed_logins) > _FAILED_LOGINS_MAX:
        for key, attempts in list(_failed_logins.items()):
            if not attempts or now - attempts[-1] >= _LOGIN_WINDOW:
                _failed_logins.pop(key, None)
        while len(_failed_logins) > _FAILED_LOGINS_MAX:
            _failed_logins.pop(next(iter(_failed_logins)))


def _hit_traffic_limit(request: Request, rule: str, key: str) -> Response | None:
    allowed, retry = _traffic_limits.hit(rule, key)
    if allowed:
        return None
    if rule in ("sign_in", "register"):
        login = rule == "sign_in"
        message = "Too many attempts. Wait a few minutes and try again."
        target = "/" if login else "/me"
        return _html_response(request, _auth_html("login" if login else "register", target, message,
                                                  turnstile_key=_turnstile_site_key(request)), status_code=429,
                              headers={"Cache-Control": "no-store", "Retry-After": str(retry)})
    return JSONResponse({"detail": "Too many requests. Slow down and try again shortly."}, status_code=429,
                        headers={"Retry-After": str(retry)})


def _anonymous_api_precharged(request: Request, local: bool) -> bool:
    """Whether this API request must spend its address bucket before credentials are even examined."""
    if local or not request.url.path.startswith("/api/"):
        return False
    auth = request.headers.get("authorization", "").lower()
    # Basic always costs a password check if reached. A cookie plus Basic must not let a dummy cookie skip the IP layer.
    return auth.startswith("basic ") or (not request.cookies.get(_COOKIE) and not auth.startswith("bearer "))


def _pre_auth_limit(request: Request, local: bool) -> Response | None:
    """The request-rate layer runs before any form read, password hash, or API handler."""
    if local:
        return None
    path = request.url.path
    if request.method == "POST" and path in ("/login", "/register"):
        return _hit_traffic_limit(request, "sign_in" if path == "/login" else "register", _client_key(request))
    if _anonymous_api_precharged(request, local):
        return _hit_traffic_limit(request, "api_anonymous", _client_key(request))
    return None


@app.middleware("http")
async def require_password(request: Request, call_next):
    password = access_password()
    path = request.url.path
    local = _is_local_request(request)
    if limited := _pre_auth_limit(request, local):
        return limited
    anonymous_precharged = _anonymous_api_precharged(request, local)
    signed = _account_from_request(request, password)
    request.state.account = signed or (accounts.OWNER_ACCOUNT if not password and local else None)
    request.state.signed_in = signed is not None
    if wait := getattr(request.state, "login_wait", 0):
        return JSONResponse({"detail": "Too many attempts. Try again later."}, status_code=429,
                            headers={"Retry-After": str(int(wait))})
    if not local and path.startswith("/api/"):
        if request.state.account is not None:
            if limited := _hit_traffic_limit(request, "api_account", request.state.account.id):
                return limited
        elif not anonymous_precharged:
            if limited := _hit_traffic_limit(request, "api_anonymous", _client_key(request)):
                return limited
    if request.state.account is not None or path in ("/login", "/register", "/logout", "/favicon.ico", "/login-bg.jpg", "/shell.css", "/wizard-bg.js"):
        return await call_next(request)
    if path.startswith("/api/") or path.startswith("/art/") or request.method not in ("GET", "HEAD"):
        return JSONResponse({"detail": "Sign in required"}, status_code=401)
    target = path + (f"?{request.url.query}" if request.url.query else "")
    dest = f"/login?next={quote(target, safe='/')}" if target and target != "/" else "/login"
    return RedirectResponse(dest, status_code=303)


@app.middleware("http")
async def https_only(request: Request, call_next):
    """Visitors through the tunnel only ever talk to the app over https.

    Defined after require_password, so it runs first: a plain-http page is redirected before any
    form is read, and a plain-http form post is refused rather than processed. Visits on this PC
    itself (http://localhost:8810) are left alone."""
    proxied = not _is_local_request(request)
    secure = _is_https(request)
    if proxied and _plain_http_visit(request):
        host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
        if request.method in ("GET", "HEAD") and host:
            target = f"https://{host}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
            response: Response = RedirectResponse(target, status_code=301)
        else:
            response = JSONResponse({"detail": "Use https"}, status_code=403)
    else:
        response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if proxied and secure:
        response.headers.setdefault("Strict-Transport-Security", HSTS)
    return response


@app.get("/login", include_in_schema=False)
def login_page(request: Request, next: str = "/", error: str = "") -> Response:
    next_url = _safe_next(next)
    if getattr(request.state, "signed_in", False):
        return RedirectResponse(next_url, status_code=303)
    message = "Incorrect password. Check the username too and try again." if error else ""
    local = not access_password() and _is_local_request(request)
    turnstile_key = _turnstile_site_key(request)
    return _html_response(request, _auth_html("login", next_url, message, local=local, turnstile_key=turnstile_key),
                          headers={"Cache-Control": "no-store"})


@app.post("/login", include_in_schema=False)
async def login_submit(request: Request) -> Response:
    password = access_password()
    local = not password and _is_local_request(request)
    body = await _small_form(request)
    username = (body.get("username") or [""])[0].strip()
    supplied = (body.get("password") or [""])[0]
    next_url = _safe_next((body.get("next") or ["/"])[0])
    turnstile_key = _turnstile_site_key(request)
    client = _client_key(request)
    now = time.monotonic()
    with _login_lock:
        recent = [ts for ts in _failed_logins.get(client, []) if now - ts < _LOGIN_WINDOW]
        if len(recent) >= _LOGIN_LIMIT:
            _failed_logins[client] = recent
            retry = max(1, math.ceil(_LOGIN_WINDOW - (now - recent[0])))
            return _html_response(request, _auth_html("login", next_url, "Too many attempts. Wait a few minutes and try again.",
                                                      username=username, local=local, turnstile_key=turnstile_key),
                                  status_code=429, headers={"Cache-Control": "no-store", "Retry-After": str(retry)})
    if problem := await _turnstile_problem(request, body, "login"):
        message, status = problem
        headers = {"Cache-Control": "no-store"}
        if status == 503:
            headers["Retry-After"] = "5"
        return _html_response(request, _auth_html("login", next_url, message, username=username, local=local,
                                                  turnstile_key=turnstile_key), status_code=status, headers=headers)
    token = ""
    account = None
    wait = 0
    with closing(database.connect(DB_FILE)) as db:
        account, wait = accounts.login(db, username, supplied, password)
        if account:
            old = request.cookies.get(_COOKIE, "")
            if old:
                accounts.revoke_session(db, old)
            token = accounts.create_session(db, account.id)
    if account:
        with _login_lock:
            _failed_logins.pop(client, None)
        response = RedirectResponse(next_url, status_code=303)
        _set_session_cookie(response, token, request)
        return response
    with _login_lock:
        recent.append(now)
        _failed_logins[client] = recent
        _prune_failed_logins(now)
    if wait:
        message = ("Too many attempts. Wait a few minutes and try again." if wait >= 60
                   else f"Too many attempts. Try again in {wait} seconds.")
        return _html_response(request, _auth_html("login", next_url, message, username=username, local=local,
                                                  turnstile_key=turnstile_key),
                              status_code=429, headers={"Cache-Control": "no-store", "Retry-After": str(wait)})
    return _html_response(request, _auth_html("login", next_url, "Incorrect password. Check the username too and try again.",
                                              username=username, local=local, turnstile_key=turnstile_key),
                          status_code=401, headers={"Cache-Control": "no-store"})


@app.get("/register", include_in_schema=False)
def register_page(request: Request, next: str = "/me", invite: str = "") -> Response:
    next_url = _safe_next(next)
    if getattr(request.state, "signed_in", False):
        return RedirectResponse(next_url, status_code=303)
    local = not access_password() and _is_local_request(request)
    shown = accounts.show_invite(accounts.invite_key(invite))
    turnstile_key = _turnstile_site_key(request)
    return _html_response(request, _auth_html("register", next_url, local=local, invite=shown, need_invite=_needs_invite(request),
                                              turnstile_key=turnstile_key),
                          headers={"Cache-Control": "no-store"})


@app.post("/register", include_in_schema=False)
async def register_submit(request: Request) -> Response:
    body = await _small_form(request)
    username = (body.get("username") or [""])[0]
    password = (body.get("password") or [""])[0]
    confirm = (body.get("confirm") or [""])[0]
    invite = (body.get("invite") or [""])[0][:64]
    next_url = _safe_next((body.get("next") or ["/me"])[0])
    need_invite = _needs_invite(request)
    turnstile_key = _turnstile_site_key(request)
    if problem := await _turnstile_problem(request, body, "register"):
        message, status = problem
        headers = {"Cache-Control": "no-store"}
        if status == 503:
            headers["Retry-After"] = "5"
        local = not access_password() and _is_local_request(request)
        return _html_response(request, _auth_html("register", next_url, message, username=username, local=local, invite=invite,
                                                  need_invite=need_invite, turnstile_key=turnstile_key),
                              status_code=status, headers=headers)
    try:
        with closing(database.connect(DB_FILE)) as db:
            created = accounts.register(db, username, password, confirm, invite=invite, need_invite=need_invite)
            old = request.cookies.get(_COOKIE, "")
            if old:
                accounts.revoke_session(db, old)
            token = accounts.create_session(db, created.id)
    except accounts.AccountError as error:
        local = not access_password() and _is_local_request(request)
        return _html_response(request, _auth_html("register", next_url, str(error), username=username, local=local, invite=invite,
                                                  need_invite=need_invite, turnstile_key=turnstile_key),
                              status_code=400, headers={"Cache-Control": "no-store"})
    response = RedirectResponse(next_url, status_code=303)
    _set_session_cookie(response, token, request)
    return response


@app.get("/account", include_in_schema=False)
def account_page(request: Request) -> Response:
    shared = bool(access_password()) or not _is_local_request(request)
    account = account_of(request)
    invites = None
    with closing(database.connect(DB_FILE)) as db:
        if account.owner:
            invites = accounts.list_invites(db)
        tokens = accounts.list_api_tokens(db, account.id)
    return _html_response(request, _account_html(account, getattr(request.state, "signed_in", False), shared, invites, tokens),
                          headers={"Cache-Control": "no-store"})


def _owner_form(request: Request) -> None:
    if not account_of(request).owner:
        raise HTTPException(403, "Only the owner can manage invites")
    if not _same_origin(request):
        raise HTTPException(403, "This form must be sent from this site")


@app.post("/account/tokens/revoke", include_in_schema=False)
async def revoke_tokens(request: Request) -> Response:
    """Stop one downloaded extension of the signed-in account, or all of them."""
    if not _same_origin(request):
        raise HTTPException(403, "This form must be sent from this site")
    body = await _small_form(request)
    chosen = (body.get("id") or [""])[0]
    if chosen != "all" and not chosen.isdigit():
        raise HTTPException(400, "Choose an extension to stop")
    with closing(database.connect(DB_FILE)) as db:
        accounts.revoke_api_tokens(db, account_of(request).id, None if chosen == "all" else int(chosen))
    return RedirectResponse("/account#extensions", status_code=303)


@app.post("/account/invites", include_in_schema=False)
async def make_invite(request: Request) -> Response:
    _owner_form(request)
    body = await _small_form(request)
    try:
        uses = int((body.get("uses") or ["1"])[0])
        with closing(database.connect(DB_FILE)) as db:
            accounts.create_invite(db, uses)
    except (ValueError, accounts.AccountError):
        raise HTTPException(400, "Choose how many people can use the invite") from None
    return RedirectResponse("/account#invites", status_code=303)


@app.post("/account/invites/delete", include_in_schema=False)
async def stop_invite(request: Request) -> Response:
    _owner_form(request)
    body = await _small_form(request)
    with closing(database.connect(DB_FILE)) as db:
        accounts.delete_invite(db, (body.get("code") or [""])[0])
    return RedirectResponse("/account#invites", status_code=303)


@app.post("/logout", include_in_schema=False)
def logout(request: Request) -> Response:
    token = request.cookies.get(_COOKIE, "")
    if token:
        with closing(database.connect(DB_FILE)) as db:
            accounts.revoke_session(db, token)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(_COOKIE, path="/")
    return response


def league_name() -> str:
    return load_sources(SOURCES_FILE).league.name


def loot_filter(db) -> view.Filter | None:
    return neversink.current(db, load_sources(SOURCES_FILE), DATA_DIR / "raw")


def subject(db, full: tuple[Path, builds.Build] | None = None, *, with_filter: bool = True) -> view.Subject:
    """The game data with one build's file, or with no build. Searching takes most of a second, so the result is kept until the
    build, game or price lists change."""
    version = database.current_version(db)
    if version is None:
        raise HTTPException(503, "No game data yet. Run: python -m radar update-facts")
    data = (str(DB_FILE), version, db.execute("SELECT max(id) FROM unique_snapshots").fetchone()[0])
    key = (data, full and full[0].stem, full and full[0].stat().st_mtime_ns)
    try:
        if key not in _kept:
            for old in list(_kept):      # what this one replaces
                if old[0] != data or old[1] == key[1]:
                    _kept.pop(old, None)
            _kept[key] = view.prepare(db, version, league_name(), full[1] if full else catalog.BLANK, None)
        return replace(_kept[key], db=db, filter=loot_filter(db) if with_filter else None, art_folder=ART_DIR)
    except neversink.FilterChanged as error:
        raise HTTPException(503, str(error)) from error


@dataclass
class Builds:
    """Every build we know of here: those with a file, and those your characters play."""
    nothing: view.Subject                                    # the game data alone
    full: list[tuple[Path, builds.Build, catalog.Playing]]
    saved: list[character.Side]

    def file_for(self, one: catalog.Playing) -> tuple[Path, builds.Build] | None:
        saved = [side.playing(self.nothing) for side in self.saved]
        return next(((file, build) for file, build, plays in self.full if catalog.opens(plays, one, saved)), None)

    def followed(self) -> list[character.Side]:
        return [side for file, build, _ in self.full for side in character.follow(file, build)]

    def main(self, you: str) -> character.Side | None:
        return next((side for side in self.saved if side.id == you), self.saved[0] if self.saved else None)

    def asked(self, address: str, you: str) -> catalog.Playing | None:
        """The build with this address, here or on the published list, or else the one your main character plays, or else the first with a full page."""
        played = [side.playing(self.nothing) for side in self.saved]
        if address:
            found = next((plays for plays in [*(plays for *_, plays in self.full), *played] if plays.address == address), None)
            found = found or (listed := overview.listed(self.nothing).get(address)) and listed.playing
            if found is None:
                raise HTTPException(404, "No build here has that address")
            return found
        main = self.main(you)
        return main.playing(self.nothing) if main else self.full[0][2] if self.full else None

    def facts(self, one: catalog.Playing | None) -> dict:
        """What the pages need to name a build, and which others can be opened."""
        return {"build": one and {"address": one.address, "skill": one.skill_name, "where": one.where, "ascended": bool(one.ascendancy), "full": self.file_for(one) is not None},
                "full_builds": [{"address": plays.address, "skill": plays.skill_name, "where": plays.where} for *_, plays in self.full]}


def known_builds(db, space: UserSpace | None = None) -> Builds:
    """Everything this account can open: shared build files and creators, plus its own saved characters."""
    space = space or owner_space()
    nothing = subject(db, with_filter=False)
    try:
        files = catalog.files(BUILDS_DIR)
    except builds.BuildInvalid as error:
        raise HTTPException(503, str(error)) from error
    return Builds(nothing, [(file, build, catalog.of_build(db, nothing.version, build)) for file, build in files], character.load_all(space.characters_dir))


Mine = Annotated[int | None, Query(ge=1, le=100)]   # the player's own level; without it nothing is held back
Ahead = Annotated[int, Query(ge=0, le=20)]


def for_player(asked: view.Subject, mine: int | None, ahead: int) -> view.Subject:
    """From the level where every base can be used, there is nothing left to hold back."""
    top = max((base.required for base in asked.bases), default=0)
    return replace(asked, player=levels.Player(mine, ahead) if mine is not None and mine < top else None)


def for_gear_level(asked: view.Subject, level: int | None, ahead: int = 0) -> view.Subject:
    """Trade searches keep the character's level cap even above the highest base requirement (high-tier mods still need higher levels)."""
    if level is None or ahead < 0:
        return replace(asked, player=None)
    capped_ahead = max(0, min(100, level + ahead) - level)
    return replace(asked, player=levels.Player(level, capped_ahead))


def send_page(request: Request, name: str) -> HTMLResponse:
    """Serve an HTML file with a fresh CSP nonce on every script and style element."""
    text = Path(__file__).with_name(name).read_text(encoding="utf-8")
    return _html_response(request, text, headers={"Cache-Control": "no-cache"})


def send_asset(name: str) -> FileResponse:
    return FileResponse(Path(__file__).with_name(name), headers={"Cache-Control": "no-cache"})


@app.get("/")
def home(request: Request, address: Annotated[str, Query(alias="build")] = "") -> Response:
    """Price trends is the front page. A link to a particular build still opens its build map."""
    if address:
        return send_page(request, "map.html")
    return RedirectResponse("/prices", status_code=303)


@app.get("/builds")
def builds_page(request: Request) -> Response:
    """All builds and the saved-profile wizard."""
    return send_page(request, "builds.html")


@app.get("/items")
def items_page(request: Request) -> Response:
    return send_page(request, "items.html")


@app.get("/prices")
def prices_page(request: Request) -> Response:
    return send_page(request, "trends.html")


@app.get("/alerts")
def alerts_page(request: Request) -> Response:
    return send_page(request, "alerts.html")


@app.get("/me")
def my_page(request: Request) -> Response:
    return send_page(request, "me.html")


@app.get("/snapshots")
def snapshots_page(request: Request) -> Response:
    return send_page(request, "snapshots.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)


@app.get("/login-bg.jpg", include_in_schema=False)
def login_background() -> FileResponse:
    """The artwork behind the sign-in card; public so it can load before anyone is signed in."""
    return FileResponse(Path(__file__).with_name("login-bg.jpg"), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


_CLASS_PORTRAITS = {"Druid", "Duelist", "Huntress", "Mercenary", "Monk", "Ranger", "Shadow", "Sorceress", "Warrior", "Witch"}


@app.get("/portraits/{name}", include_in_schema=False)
def class_portrait(name: str) -> FileResponse:
    """Base-class faces for the profile wizard (the game's class portraits)."""
    if name not in _CLASS_PORTRAITS:
        raise HTTPException(404)
    file = Path(__file__).with_name("portraits") / f"{name}.png"
    if not file.is_file():
        raise HTTPException(404)
    return FileResponse(file, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


_EXTENSION_FILES = ("manifest.json", "background.js", "options.html", "options.js", "icon.png")


@app.get("/extension.zip", include_in_schema=False)
def download_extension(request: Request) -> Response:
    """Pack the Chrome extension with this site's URL and a private token for the signed-in account."""
    if not EXTENSION_DIR.is_dir():
        raise HTTPException(404, "Chrome extension files not found")
    scheme = "https" if _is_https(request) else "http"
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    origin = f"{scheme}://{host}" if host else "http://localhost:8810"
    prefix = "poe2-meta-radar-extension/"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in _EXTENSION_FILES:
            source = EXTENSION_DIR / name
            if not source.is_file():
                continue
            if name == "manifest.json":
                manifest = json.loads(source.read_text(encoding="utf-8"))
                hosts = list(manifest.get("host_permissions", []))
                pattern = f"{origin}/*"
                if not origin.endswith(".trycloudflare.com") and pattern not in hosts:
                    hosts.append(pattern)
                manifest["host_permissions"] = hosts
                archive.writestr(prefix + name, json.dumps(manifest, indent=2) + "\n")
            else:
                archive.write(source, arcname=prefix + name)
        with closing(database.connect(DB_FILE)) as db:
            token = accounts.issue_api_token(db, account_of(request).id)
        config = {"server": origin, "token": token}
        archive.writestr(prefix + "config.json", json.dumps(config, indent=2) + "\n")
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="poe2-meta-radar-extension.zip"', "Cache-Control": "no-store"},
    )


@app.get("/{name}")
def shared_file(name: Literal["style.css", "app.js", "tree.js", "shell.css", "shell.js", "wizard-bg.js"]) -> FileResponse:
    return send_asset(name)


@app.get("/art/{path:path}")
def picture(path: str) -> FileResponse:
    try:
        file = art.file_of(ART_DIR, path)
    except ValueError:
        raise HTTPException(404) from None
    if not file.is_file():
        raise HTTPException(404)
    return FileResponse(file, media_type="image/webp", headers={"Cache-Control": "max-age=86400"})


Address = Annotated[str, Query(alias="build", max_length=200)]     # see catalog.Playing.address


@app.get("/api/build")
def build(request: Request, tasks: BackgroundTasks, address: Address = "", you: str = "", mine: Mine = None, ahead: Ahead = 2) -> dict:
    """A build's page. One without a file gets a basic page, from the characters here that play it, and who has published it."""
    with closing(database.connect(DB_FILE)) as db:
        space = user_space(request)
        known = known_builds(db, space)
        one = known.asked(address, you)
        full = known.file_for(one) if one else None
        asked = subject(db, full)
        home = catalog.of_build(db, asked.version, full[1]) if full else one
        alike = [side.tree for side in known.saved if home and catalog.fits(home, side.playing(asked))]
        alone = [side for side in known.saved if one and side.playing(asked).same_as(one)] if not full else []
        draft = drafts.load(space.drafts_dir, one.address) if alone else None
        laid = drafts.lay(asked, one, draft, alone) if draft and {person["id"] for person in draft.people} & {side.id for side in alone} else None
        found = view.overview(replace(asked, build=laid.build, report=laid.report) if laid else for_player(asked, mine, ahead), asked=levels.Player(mine, ahead) if mine else None, saved=alike)
        listed = overview.listed(asked).get(home.address) if home else None
        found |= {"published": versions.creators(asked, DATA_DIR / "raw", listed, [*known.saved, *known.followed()]), "known": listed is None or listed.known}
        if one and not full:
            main = known.main(you)
            found |= basic.page(asked, one, known.saved, main.id if main else "")
            fetch_missing(tasks, db, asked.version, character.wanted_pictures(asked, [side.character for side in alone]))
        elif full:
            fetch_missing(tasks, db, asked.version, view.wanted_pictures(asked)[0])
        if laid:
            drafts.dress(found, laid, space.drafts_dir)
        return {**found, **known.facts(one)}


@app.get("/api/builds")
def all_builds(request: Request, tasks: BackgroundTasks, scope: Annotated[str, Query(alias="in", max_length=60)] = "", you: str = "") -> dict:
    """The front page. It reads the list and the characters here, and prepares none of the builds."""
    with closing(database.connect(DB_FILE)) as db:
        space = user_space(request)
        known = known_builds(db, space)
        asked, main = replace(known.nothing, art_folder=ART_DIR), known.main(you)
        try:
            own, others = [side for side in known.saved if not side.creators], [side for side in known.saved if side.creators]
            others += [side for side in known.followed() if side.character not in [one.character for one in known.saved]]
            found = overview.page(asked, scope, [plays for *_, plays in known.full], [side.playing(asked) for side in own], [side.playing(asked) for side in others],
                                  main and main.playing(asked), drafts.addresses(space.drafts_dir))
        except KeyError:
            raise HTTPException(404, "No class or ascendancy has that name") from None
        saved_profiles = overview.profile_stories(asked, profiles.load_all(space.profiles_file), found, known.full, own, space.drafts_dir)
        return {**found, "profiles": saved_profiles, "fetching": fetch_missing(tasks, db, asked.version, overview.wanted_pictures(asked))}


class ChosenProfile(BaseModel):
    address: str = Field(min_length=1, max_length=200)
    label: str = Field("", max_length=60)


ProfileId = Annotated[str, PathParameter(pattern=r"^[0-9a-f]{12}$")]


@app.get("/api/profiles")
def list_profiles(request: Request) -> dict:
    return {"profiles": profiles.load_all(user_space(request).profiles_file)}


@app.get("/api/nav")
def sidebar_nav(request: Request) -> dict:
    """The small amount of data the left rail needs: who is signed in and the saved profiles as circles."""
    account = account_of(request)
    with closing(database.connect(DB_FILE)) as db:
        version = database.current_version(db)
        rows = profiles.load_all(user_space(request).profiles_file)

        def picture(query: str, params: tuple) -> str | None:
            if not version:
                return None
            found = db.execute(query, (version, *params)).fetchone()
            path = found["path"] if found else None
            return f"/art/{path}" if path and art.held(ART_DIR, path) else None

        found = []
        for row in rows:
            image = picture("SELECT path FROM art WHERE version = ? AND kind = 'skill' AND name = ? LIMIT 1", (row.get("skill", ""),))
            image = image or picture("SELECT path FROM art WHERE version = ? AND kind = 'ascendancy' AND id = ? LIMIT 1", (row.get("ascendancy", ""),))
            found.append({"id": row["id"], "address": row["address"], "label": row.get("label", ""), "skill": row.get("skill", ""),
                          "where": row.get("ascendancy_name") or row.get("class_name") or "", "image": image})
    name = "Owner" if account.owner else account.username
    return {"account": {"name": name, "owner": account.owner, "signed_in": bool(getattr(request.state, "signed_in", False))},
            "profiles": found}


# This takes JSON only, so a page on another site cannot send it without the browser asking first.
@app.post("/api/profiles")
def create_profile(chosen: ChosenProfile, request: Request) -> dict:
    with closing(database.connect(DB_FILE)) as db:
        space = user_space(request)
        known = known_builds(db, space)
        one = known.asked(chosen.address, "")
        if not one or not one.skill:
            raise HTTPException(404, "No build here has that address")
        with _storage_lock:
            ensure_room(space, "other")
            kept = profiles.save(space.profiles_file, one, datetime.now().astimezone(), chosen.label)
        return kept


@app.delete("/api/profiles/{id}")
def delete_profile(id: ProfileId, request: Request) -> dict:
    space = user_space(request)
    saved = profiles.load_all(space.profiles_file)
    found = next((row for row in saved if row["id"] == id), None)
    if found is None:
        raise HTTPException(404, "No saved profile has that id")
    with closing(database.connect(DB_FILE)) as db:
        known = known_builds(db, space)
        removed = [side.id for side in known.saved if side.playing(known.nothing).address == found["address"]]
    profiles.remove(space.profiles_file, id)
    for character_id in removed:
        character.remove(space.characters_dir, character_id)
    return {"removed_characters": removed}


class Marked(BaseModel):
    claim: str = Field(max_length=40)
    mark: drafts.Mark | None = None      # nothing takes the mark away


DraftAddress = Annotated[str, PathParameter(pattern=r"^[\w-]{1,120}$")]


# This takes JSON only, so a page on another site cannot send it.
@app.post("/api/drafts/{address}/marks")
def mark_claim(address: DraftAddress, marked: Marked, request: Request) -> dict:
    """What a person says of one claim. The answer is how all drafts stand."""
    space = user_space(request)
    folder = space.drafts_dir
    with _storage_lock:
        ensure_room(space, "other")
        if not drafts.mark(folder, address, marked.claim, marked.mark):
            raise HTTPException(404, "No draft here asks about that claim")
    return drafts.score(folder)


@app.delete("/api/drafts/{address}")
def remove_draft(address: DraftAddress, request: Request) -> dict:
    drafts.remove(user_space(request).drafts_dir, address)
    return {}


class Wanted(BaseModel):
    build: str = Field(max_length=200)      # the address of the build the press was on


_pressing = threading.Lock()      # one creator at a time, and a double press finds the first one's answer


# This takes JSON only, so a page on another site cannot press it.
@app.post("/api/versions/{video}")
def load_version(video: Annotated[str, PathParameter(pattern=r"^[\w-]{1,20}$")], wanted: Wanted, request: Request) -> dict:
    """Read one creator's version of a build and keep it here. At most two requests, and none when we have read it before."""
    with _pressing, closing(database.connect(DB_FILE)) as db:
        nothing = subject(db, with_filter=False)
        listed = overview.listed(nothing).get(wanted.build)
        creator = next((one for one in listed.creators if any(page["video"] == video for page in one["pages"])), None) if listed else None
        if creator is None:
            raise HTTPException(404, "The published list has no such version of this build")
        now = datetime.now().astimezone()
        try:
            with Collector(load_sources(SOURCES_FILE), db, DATA_DIR / "raw") as collector:
                code = versions.read_code(collector, video, now.date())
        except versions.NoCode:
            raise HTTPException(422, f"{creator['name']}’s page has no character code we can read.") from None
        except (SourceStopped, SourceRefused) as error:
            raise HTTPException(503, "poebuilds.cc turned us away, so the app leaves it alone until tomorrow.") from error
        except FetchFailed as error:
            raise HTTPException(502, "poebuilds.cc did not answer as expected. Try again later.") from error
        space = user_space(request)
        with _storage_lock:
            ensure_room(space, "characters")
            side = versions.keep(nothing, space.characters_dir, code, video, creator["name"], listed.playing, now)
        plays = side.playing(nothing)
        return {"id": side.id, "name": side.name, "level": side.character.level, "same": plays.same_as(listed.playing),
                "plays": f"{plays.skill_name or 'No skill'} on {plays.where}", "address": plays.address}


class Pasted(BaseModel):
    code: str = Field(max_length=300_000)      # a Path of Building code; real ones are well under 100 KB
    name: str = Field("", max_length=60)
    url: str = Field("", max_length=400)      # its page on poe.ninja, to open it again later


# This takes JSON only, so a page on another site cannot send it without the browser asking first.
@app.post("/api/characters")
def keep_character(pasted: Pasted, request: Request) -> dict:
    space = user_space(request)
    with _storage_lock:
        ensure_room(space, "characters")
        try:
            kept = character.save(space.characters_dir, pasted.code, datetime.now().astimezone(), pasted.name, pasted.url)
        except character.CodeRefused as error:
            raise HTTPException(422, str(error)) from error
    return {"id": kept.id, "name": kept.name, "level": kept.character.level}


class Skill(BaseModel):
    skill: str = Field(max_length=200)      # one of the character's own skills, or nothing to go by its code again


@app.put("/api/characters/{id}/skill")
def correct_skill(id: str, chosen: Skill, request: Request) -> dict:
    if not character.correct(user_space(request).characters_dir, id, chosen.skill):
        raise HTTPException(404, "That character is not saved here, or does not have that skill")
    return {}


@app.delete("/api/characters/{id}")
def forget_character(id: str, request: Request) -> dict:
    if not character.stash(user_space(request).characters_dir, id):
        raise HTTPException(404, "No saved character has that id")
    return {"id": id, "undo": True}


@app.post("/api/characters/{id}/restore")
def restore_character(id: str, request: Request) -> dict:
    """Undo a quick delete within this account's saved characters."""
    folder = user_space(request).characters_dir
    if any(file.stem == id for file in folder.glob("*.json")):
        raise HTTPException(409, "That character is already saved")
    if not character.restore(folder, id):
        raise HTTPException(404, "No deleted character has that id")
    return {"id": id, "restored": True}


@app.post("/api/snapshots")
def keep_snapshot(capture: snapshots.Capture, request: Request) -> dict:
    """Save the rows the Chrome extension read from a builds table the person had open."""
    space = user_space(request)
    with _storage_lock:
        ensure_room(space, "snapshots")
        try:
            kept = snapshots.save(space.snapshots_dir, capture)
        except snapshots.SnapshotRefused as error:
            raise HTTPException(422, str(error)) from error
    return {"id": kept["id"], "captured": len(kept["rows"]), "captured_at": kept["captured_at"]}


@app.get("/api/snapshots")
def snapshot_history(request: Request) -> dict:
    return {"snapshots": snapshots.listing(user_space(request).snapshots_dir)}


@app.get("/api/snapshots/{id}")
def one_snapshot(id: str, request: Request) -> dict:
    try:
        return snapshots.detail(snapshots.load(user_space(request).snapshots_dir, id))
    except KeyError:
        raise HTTPException(404, "No builds snapshot here has that id") from None


@app.delete("/api/snapshots/{id}")
def forget_snapshot(id: str, request: Request) -> dict:
    if not snapshots.remove(user_space(request).snapshots_dir, id):
        raise HTTPException(404, "No builds snapshot here has that id")
    return {}


_fetching = threading.Lock()
_asked: set[str] = set()      # each picture is asked for once while the app runs; the scheduled run tries the rest again


def fetch_pictures(paths: list[str], version: str) -> None:
    """Runs after the page has its answer, so a new character gets its pictures without waiting for the next scheduled run."""
    with _fetching, closing(database.connect(DB_FILE)) as db, Collector(load_sources(SOURCES_FILE), db, DATA_DIR / "raw") as collector:
        for path in paths:
            try:
                art.collect(collector, ART_DIR, [path], db, version, fallback=art.FALLBACK_IMAGE_SOURCE)
            except SourceStopped:
                return


def missing_pictures(db, version: str, wanted: list[str]) -> list[str]:
    known = {row["path"] for row in db.execute("SELECT path FROM art_missing WHERE version = ?", (version,))} | _asked
    return [path for path in wanted if path not in known and not art.held(ART_DIR, path)]


def fetch_missing(tasks: BackgroundTasks, db, version: str, wanted: list[str]) -> bool:
    """Get the pictures we lack once the page has its answer. Returns whether any are on their way."""
    if missing := missing_pictures(db, version, wanted):
        _asked.update(missing)
        tasks.add_task(fetch_pictures, missing, version)
    return bool(missing) or _fetching.locked()


AHEAD = 2   # levels above yours that gear searches may include


@app.get("/api/compare")
def compare(request: Request, tasks: BackgroundTasks, you: str = "", beside: Annotated[list[str], Query(alias="with")] = [],
            ahead: Annotated[int, Query(ge=-1, le=20)] = AHEAD) -> dict:
    """Your character beside any number of others. Without a valid choice those are the published characters of the same build, or else
    the saved ones that play it. Nobody else is put beside you unless you choose them. Nothing is compared until one is saved."""
    with closing(database.connect(DB_FILE)) as db:
        space = user_space(request)
        known = known_builds(db, space)
        # Followed creator characters belong to the builds this account actually has: a saved character or a profile.
        # Deleting a profile therefore removes its old creators from the Characters page and remembered comparisons.
        saved = known.saved
        mine_builds = {side.playing(known.nothing).address for side in saved}
        mine_builds |= {row["address"] for row in profiles.load_all(space.profiles_file)}
        followed = [side for side in known.followed() if side.playing(known.nothing).address in mine_builds]
        everyone = {side.id: side for side in [*saved, *followed]}
        if not known.saved:
            return {"choices": []}
        main = everyone.get(you) or known.saved[0]
        plays = main.playing(known.nothing)
        full = known.file_for(plays)
        asked = subject(db, full, with_filter=False)
        others = [everyone[id] for id in dict.fromkeys(beside) if id in everyone and id != main.id]
        others = others or [side for side in followed if side.id != main.id and full and side.build is full[1]]
        others = others or [side for side in known.saved if side.id != main.id and side.playing(asked).same_as(plays) and (full or not character.outside(asked, side, main))]
        people = [main, *others]
        reach = None if ahead < 0 else min(100, main.character.level + ahead)
        found = {**known.facts(plays), "choices": character.choices(asked, list(everyone.values())), "plays": main.plays,
                 "own_skills": list({skill.name: {"id": skill.id, "name": skill.name} for skill in main.character.skills}.values())}
        valued, wanted = gear_worth(db, asked.version, people)
        return {**found, "reach": reach, "ahead": ahead, "worth": valued,
                "fetching": fetch_missing(tasks, db, asked.version, [*character.wanted_pictures(asked, [side.character for side in people]), *wanted]),
                **character.compare(for_gear_level(asked, main.character.level, ahead), people)}


def gear_worth(db, version: str | None, people: list[character.Side]) -> tuple[dict, list[str]]:
    """What each compared character's uniques and jewels are worth, with their pictures, and the pictures we still lack."""
    valued = worth.compare(db, league_name(), [side.character for side in people])
    paths = dict(db.execute("SELECT id, path FROM art WHERE version = ? AND kind = 'unique'", (version,))) if version else {}
    wanted = []
    for one in valued["people"]:
        for item in one["priced"]:
            path = paths.get(item["name"])
            item["picture"] = f"/art/{path}" if path and art.held(ART_DIR, path) else None
            if path and not item["picture"]:
                wanted.append(path)
    return valued, list(dict.fromkeys(wanted))


class Choice(BaseModel):
    lines: list[Annotated[str, Field(max_length=300)]] = Field(max_length=6)
    base: str = Field("", max_length=100)      # what it was seen on


class PlannedMod(Choice):
    must: bool = False
    alternatives: list[Choice] = Field([], max_length=5)       # any one of these will do as well


class Planned(BaseModel):
    """An item put together on the page from modifiers that others have."""
    share: Literal[50, 80, 100]
    level: int | None = Field(None, ge=1, le=120)
    base: str = Field(max_length=100)
    unique: str = Field("", max_length=100)
    only_base: bool = False
    corrupted: bool | None = None
    quality: int | None = Field(None, ge=0, le=100)
    open_sockets: int | None = Field(None, ge=0, le=12)
    dps: float | None = Field(None, ge=0, le=50000)
    pdps: float | None = Field(None, ge=0, le=50000)
    ar: float | None = Field(None, ge=0, le=50000)
    ev: float | None = Field(None, ge=0, le=50000)
    es: float | None = Field(None, ge=0, le=50000)
    block: float | None = Field(None, ge=0, le=100)
    mods: list[PlannedMod] = Field(max_length=12)


@app.post("/api/plan")
def plan(wanted: Planned) -> dict:
    with closing(database.connect(DB_FILE)) as db:
        asked = subject(db, with_filter=False)      # the same for every build
        try:
            return gear.plan(for_gear_level(asked, wanted.level, 0), wanted.share, wanted.base, wanted.only_base,
                             [([(one.lines, one.base) for one in (mod, *mod.alternatives)], mod.must) for mod in wanted.mods],
                             dps=wanted.dps, pdps=wanted.pdps, ar=wanted.ar, ev=wanted.ev, es=wanted.es, block=wanted.block,
                             unique=wanted.unique, corrupted=wanted.corrupted, quality=wanted.quality, open_sockets=wanted.open_sockets)
        except KeyError:
            raise HTTPException(404, "No gear base has that name") from None


@app.get("/api/tree")
def tree() -> dict:
    with closing(database.connect(DB_FILE)) as db:
        return view.tree_layout(db, subject(db, with_filter=False).version)


@app.get("/api/drop")
def drop(request: Request, name: str, level: int = Query(82, ge=1, le=100), address: Address = "", you: str = "", mine: Mine = None, ahead: Ahead = 2) -> dict:
    with closing(database.connect(DB_FILE)) as db:
        known = known_builds(db, user_space(request))
        one = known.asked(address, you)
        asked = for_player(subject(db, known.file_for(one) if one else None), mine, ahead)
        names = view.suggestions(asked, name)
        if len(names) != 1:
            raise HTTPException(404, "No gear base or unique has that name")
        return view.drop(asked, names[0], level)


@app.get("/api/items")
def items(tasks: BackgroundTasks) -> dict:
    league = league_name()
    with closing(database.connect(DB_FILE)) as db:
        version = database.current_version(db)
        found = prices.priced_items(db, league, version)
        wanted = list(dict.fromkeys(item["picture"] for item in found if item["picture"]))
        held = {path for path in wanted if art.held(ART_DIR, path)}
        for item in found:
            item["picture"] = f"/art/{item['picture']}" if item["picture"] in held else None
        return {"league": league, "items": found, "fetching": fetch_missing(tasks, db, version, wanted)}


@app.get("/api/movers")
def price_movers() -> dict:
    """How every item's price changed in 24 hours and since the league began."""
    league = league_name()
    with closing(database.connect(DB_FILE)) as db:
        version = database.current_version(db)
        key = (str(DB_FILE), league, version, *db.execute(
            """SELECT (SELECT max(hour) FROM exchange_hours WHERE league = :league),
                      (SELECT count(*) FROM exchange_hours WHERE league = :league),
                      (SELECT max(id) FROM unique_snapshots WHERE league = :league),
                      (SELECT max(last_checked_at) FROM unique_snapshots WHERE league = :league)""", {"league": league}).fetchone())
        found = _movers.get(key)
        if found is None:
            found = movers.movers(db, league, version)
            _movers.clear()
            _movers[key] = found
        return found


@app.get("/api/alerts")
def price_alerts(tasks: BackgroundTasks) -> dict:
    """What may be about to move, and how earlier alerts turned out."""
    try:
        announcements = patches.announced(ANNOUNCED_FILE)
    except patches.AnnouncementsInvalid as error:
        raise HTTPException(503, str(error)) from error
    with closing(database.connect(DB_FILE)) as db:
        version = database.current_version(db)
        art.add_unique_icons(db, version)
        found = alerts.page(db, load_sources(SOURCES_FILE).league, announcements)
        paths = dict(db.execute("SELECT id, path FROM art WHERE version = ? AND kind = 'unique'", (version,)))
        wanted = []
        for one in found["alerts"]:
            path = paths.get(one["name"])
            held = bool(path) and art.held(ART_DIR, path)
            one["picture"] = f"/art/{path}" if held else None
            if path and not held:
                wanted.append(path)
        found["fetching"] = fetch_missing(tasks, db, version, wanted) if version else False
        return found


@app.get("/api/history")
def history(kind: Literal["exchange", "unique"], id: str) -> list[dict]:
    look_up = prices.exchange_history if kind == "exchange" else prices.unique_history
    with closing(database.connect(DB_FILE)) as db:
        points = look_up(db, league_name(), id)
    if not points:
        raise HTTPException(404, "No prices for this item")
    return [asdict(point) for point in points]


BODY_LIMIT = 2 * 1024 * 1024      # the largest real request, a builds-table snapshot, is about 200 KB


class _TooLarge(Exception):
    pass


class BodyLimit:
    """Refuse any request body over BODY_LIMIT before the app holds it all in memory.

    Added last, so it wraps every other middleware: it counts the bytes as they arrive, whatever the
    Content-Length header claims."""

    def __init__(self, inner, limit: int = BODY_LIMIT):
        self.inner = inner
        self.limit = limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        declared = dict(scope.get("headers") or []).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > self.limit:
            return await JSONResponse({"detail": "Request too large"}, status_code=413)(scope, receive, send)
        received = 0
        started = False
        too_large = False

        async def counted():
            nonlocal received, too_large
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    too_large = True
                    raise _TooLarge
            return message

        async def watched(message):
            nonlocal started
            if too_large:
                return      # whatever the app makes of the cut-off body, the answer is 413
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.inner(scope, counted, watched)
        except BaseException:
            if not too_large:
                raise
        if too_large and not started:
            await JSONResponse({"detail": "Request too large"}, status_code=413)(scope, receive, send)


app.add_middleware(BodyLimit)
