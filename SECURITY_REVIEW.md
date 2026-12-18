# BuildRival security review

Originally reviewed 17 December 2026; updated the same evening after all remediations and live checks below. Scope: this checkout, the live `buildrival.com` / `www.buildrival.com` endpoints, the Cloudflare Tunnel setup, the Windows keeper task, and the local permissions relevant to running the app here. This was a non-destructive review: I did not create a live account, send an invite, brute-force a password, or attempt a denial-of-service.

## Current assessment

**The tunnel does not expose the whole PC.** It publishes only HTTP to the app on loopback port 8810 for two hostnames. Windows, RDP, SMB, and other local services are not mapped through it. Visitors still have to get through the app's login boundary.

**HTTPS is enforced at the edge and in the app.** Cloudflare **Always Use HTTPS** is active: live checks show plain HTTP on both apex and `www` gets its 301 directly from Cloudflare, before the request reaches this PC. The app also keeps `https_only` as defense in depth: tunnel HTTP GET/HEAD gets a 301, HTTP form POSTs get 403 before the body is read, and HTTPS responses send HSTS for 180 days. The HTTPS login/register pages carry the protective headers and strict nonce CSP described below.

**Bursts are now limited first, before password work.** Sign-in POSTs, registration POSTs, anonymous API calls by address, and signed-in API calls by account have independent sliding-window limits. A separate SQLite-backed per-username backoff survives restarts and is shared by the HTML form and HTTP Basic auth. Turnstile is active on remote login and registration since 20:46 on 17 December (Managed widget; both keys in the Windows user environment). Repeated abuse gets 429 with `Retry-After`; loopback use is unchanged. The owner also enabled two-factor authentication on the Cloudflare account.

**Resources are bounded.** Every request body is capped at 2 MB as it arrives, sign-in/registration/invite forms at 16 KiB; pasted character codes at 300 KB; snapshots at 500 rows by 24 cells with per-cell limits; registered accounts have storage, character, and snapshot limits. Extension tokens expire after 90 days without use and can be revoked individually.

**Invite-only registration is live.** A public registration POST without a code was refused with 400 and the public form contains the invite field. Unauthenticated `/api/items`, `/api/nav`, and `/api/builds` returned 401, and forged forwarding/host headers did not turn a visitor into the local owner.

**Remaining risks are ordinary operational ones:** the per-address and per-account buckets are in-process (reset on restart), the local folder ACL is broad on a shared PC, and the app still runs under the desktop user on this PC. Turnstile is active and the pages now enforce a strict per-response nonce CSP. For an open or untrusted audience, move the web app to a small VPS or a dedicated VM under a service account with no personal files. That contains the consequence of a future app bug; it is not because the tunnel currently exposes the desktop.

## Findings and status

| Priority | Finding | Status / mitigation |
|---|---|---|
| **High** | Plain HTTP was a working sign-in endpoint, with no HSTS; cookies on an HTTP request lacked `Secure` | **Fixed at both layers 17 Dec:** Cloudflare **Always Use HTTPS** is active at the edge (HTTP 301 directly from Cloudflare). App fallback: tunnel HTTP GET/HEAD gets 301, HTTP form POSTs get 403 before the body is read, HTTPS responses send HSTS (`max-age=15552000`) |
| **Medium** | Unauthenticated POST bodies were uncapped, there were no general request rate limits, and password guessing could be spread across addresses | **Fixed in the app 17 Dec:** bodies over 2 MB get 413 (even without `Content-Length`); sign-in/registration/invite forms over 16 KiB get 413. Pre-auth sliding-window limits: 20 sign-in POSTs per 5 min per address (plus the existing 10-failure lockout), 10 registration POSTs per 15 min per address, 30 anonymous API requests per min per address, 120 signed-in API requests per min per account. Durable per-username backoff (SQLite, migration 20): after 3 free failures, 15s -> 30s -> 60s ... capped at 15 min; a correct login clears it and 24h without a failure forgets it. Both form login and Basic auth call the same `accounts.login` gate before password scrypt. A Managed Turnstile widget is **active** on remote login/register with server-side Siteverify validation of action, hostname and token before hashing a password or spending an invite; verified tokens are hashed and consumed once. Loopback form/IP buckets are exempt; durable username backoff still applies |
| **Medium** (lower with invite-only trusted users) | A signed-in account could submit arbitrarily large snapshots and saved data could grow without bound | **Fixed in the app 17 Dec:** request bodies cap at 2 MB; snapshots allow at most 500 rows × 24 cells, trim overlong cell text/images/links to fixed limits, and keep at most 24 headers/filters. Pasted character codes are capped at 300 KB. Registered accounts are limited to 100 characters, 50 snapshots and a 20 MB storage budget checked before each write (`ensure_room`); quick-deleted characters in `.trash` are cleared first when full. The owner's local files are unlimited. A single bounded write can cross the 20 MB check before the next write is refused |
| **Low–medium** | No CSP/frame-ancestors, `X-Content-Type-Options`, Referrer-Policy, or Permissions-Policy | **Fixed 17 Dec:** nosniff, Referrer-Policy same-origin, X-Frame-Options DENY, Permissions-Policy camera/microphone/location off, and a full per-response nonce CSP for scripts and styles: `default-src 'none'; script-src 'nonce-…' 'strict-dynamic'; script-src-attr 'none'; style-src 'self' 'nonce-…'; style-src-attr 'none'; img-src 'self'; connect-src 'self' https://challenges.cloudflare.com; frame-src https://challenges.cloudflare.com; form-action 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'`. Every script/style tag gets a fresh 144-bit nonce; inline event/style attributes are forbidden. `tests/test_csp.py` and Chrome checks found zero violations across every page and Turnstile |
| **Low** | Extension bearer tokens never expired and had no per-token revoke UI | **Fixed 17 Dec:** tokens expire after 90 days without use (each use slides the date forward; migration 19). The Account page lists download/last-use/expiry dates with Stop and Stop all. Only hashes are stored |
| **Low, local only** | Inherited NTFS permissions let other local users read/write the checkout and `data/` | Open. Not reachable through the tunnel; restrict ACLs or use a dedicated service account/VM |
| **Low** | Dev venv has an outdated `pip`; `cloudflared` is one release behind; dependencies use lower-bound ranges | Open. Not a public exploit path found; update tools and pin a tested dependency set |

### 1. HTTPS and browser headers — verified behavior

After the fix, live checks on 17 December gave:

- `GET http://buildrival.com/login` → **301** `https://buildrival.com/login`
- `GET http://www.buildrival.com/login` → **301** `https://www.buildrival.com/login`
- `POST http://buildrival.com/login` → **403** (no login, no cookie; body not processed)
- `GET https://buildrival.com/login` → **200** with `Strict-Transport-Security: max-age=15552000`
- HTTPS login and registration pages carry `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, and the per-response nonce CSP described below.

Cloudflare now handles the HTTP-to-HTTPS redirect at the edge, so plain HTTP no longer reaches this PC. The app-side redirect remains as a fallback (and for defensive behavior if the zone setting ever changes), but an HTTP request already sent by a browser could not have its credentials protected by an app redirect alone. HSTS is sent by the app on every proxied HTTPS response. Local `http://localhost:8810` intentionally stays plain HTTP for the owner on this PC.

### 1a. Content Security Policy — full nonce policy

Every HTML response builds one fresh 144-bit nonce via `secrets.token_urlsafe(18)` in [`_html_response`](radar/web.py). The server puts that nonce on **every** `<script>` and `<style>` tag (including external `/app.js`, `/shell.js`, `/tree.js`, `/wizard-bg.js`, `/shell.css`, `/style.css`, and the Cloudflare Turnstile script) and sets the nonce only in that response's CSP header. Generated auth/account pages and the seven static HTML files go through the same helper. Two requests never share a nonce. Responses are `no-store` for auth/account and `no-cache` for app pages and assets.

The enforced policy is:

```text
default-src 'none';
script-src 'nonce-<random>' 'strict-dynamic'; script-src-attr 'none';
style-src 'self' 'nonce-<random>'; style-src-attr 'none';
img-src 'self';
connect-src 'self' https://challenges.cloudflare.com;
frame-src https://challenges.cloudflare.com;
form-action 'self';
base-uri 'none'; object-src 'none'; frame-ancestors 'none'
```

Turnstile's script tag receives the same nonce; Cloudflare propagates that nonce to its dynamically loaded resources under `strict-dynamic`, and the two Cloudflare endpoints are allowed for its frame and connection. No `'unsafe-inline'`, `'unsafe-eval'`, `*`, or broad `https:` source appears. Inline markup `on*` handlers and `style=` attributes are forbidden. The SVG passive-tree helper used `setAttribute("style", …)`, which the browser correctly blocked under `style-src-attr 'none'`; it now assigns the allowed CSSOM `node.style.cssText` from the trusted script. No markup event-handler or style attributes exist in the templates.

Verification: the test client checks every page (login, register, account, prices, items, builds, me, alerts, snapshots and the build map), a fresh nonce per response, every script/style tag carrying it, no event/style attributes, private Turnstile secret absent, and non-HTML assets not rewritten. In real headless Chrome all ten pages, including dynamic map/SVG styling, reported **zero** `securitypolicyviolation` events; the public `buildrival.com` and `www.buildrival.com` login pages loaded the Turnstile widget with the enforced policy and zero CSP violations. Headless Chrome's Turnstile evaluation still ends in error 600010 because Cloudflare classifies automation as a bot; that is unrelated to CSP and requires a manual browser to solve.

### 2. Request limits and rate limiting

Implementation in [radar/web.py](radar/web.py) and [radar/rate_limit.py](radar/rate_limit.py):

- `_small_form` rejects sign-in, registration, invite and token-revoke forms over 16 KiB with 413 before parsing.
- `BodyLimit` is an ASGI middleware that returns 413 for any request body over 2 MB, whether the declared Content-Length is truthful or absent; it wraps the app outside the other middleware.
- `_pre_auth_limit` runs at the start of the auth middleware before a session lookup or password check. Sign-in/registration POSTs get their address bucket before the form is read; anonymous API requests and Basic-auth requests get the anonymous address bucket before `_account_from_request` can hash a password. After the account is known, its 120/min bucket is charged before the handler. It returns HTML 429 for form endpoints and JSON 429 for the API, with `Retry-After`.
- Rules: sign-in 20 POSTs / 5 min per client address; registration 10 POSTs / 15 min per address; anonymous API 30 requests / min per address; signed-in API 120 requests / min per account. The existing per-address failed-login lockout remains 10 failures / 5 min, now also bounded and pruned so random addresses cannot grow memory without limit.
- The limiter is thread-safe, uses monotonic time, forgets entries after their window, and caps the number of keys at 8192. Loopback requests are exempt so local tooling and the owner's app behave as before.

The sliding-window buckets are in-memory for this one-process app, so a restart resets only those address/account budgets. They do not expire durable username backoff. The backoff table is pruned of failures older than 24h and bounded to 20,000 keys; it stores only normalized usernames/counters, not passwords. A distributed botnet rotating usernames can still reach the login form and cost Turnstile/Siteverify traffic; the lock is that any single username cannot be guessed more than three times per backoff cycle before waiting, no matter which address or auth method is used. A compromised invited account is still limited per account (120 API requests/min).

Turnstile is active: a Managed widget is configured for the site, and `POE2_RADAR_TURNSTILE_SITE_KEY` plus `POE2_RADAR_TURNSTILE_SECRET` are saved in the Windows user environment (never committed). The keeper was restarted and the live apex, `www` and `/register` pages serve the widget. If either key is later missing, the widget and server check are disabled so the existing limits and backoff still work. The widget's JS is loaded only on remote login/register pages; loopback is left offline-friendly. Server checks require the returned `action` and `hostname` to match and call Siteverify before hashing a password or spending an invite. A token must pass once per request; the app keeps a SHA-256 replay ledger for 10 minutes because Cloudflare's own single-use detection is eventually consistent. If Siteverify fails/times out, the form returns 503 rather than allowing the password check. Live checks confirmed a missing or bogus token gets 400 before any session/cookie, password hash or invite use; a rejected token did not create a username-failure record. The legacy Basic-auth path has no Turnstile challenge, but all its password checks (including owner-password-under-any-username compatibility) now pass through the durable backoff and first-layer address bucket. Rotate the secret in Cloudflare and update the user environment variable if it is ever exposed.

### 3. Snapshot, request and storage limits

Implementation in [radar/snapshots.py](radar/snapshots.py) and [radar/web.py](radar/web.py):

- Request body cap 2 MB applies before Pydantic parses a snapshot, regardless of Content-Length.
- Capture at most 500 rows, 24 cells per row, 24 headers/filters. Per cell: text capped at 400 chars; at most 12 images (160-char alt/title, 800-char src) and 12 links (160-char text, 800-char href). Overlong individual cell values are truncated rather than discarding a whole table; excess rows/cells/headers are refused.
- `Pasted.code` is at most 300,000 characters; character names/URLs keep their existing smaller limits.
- Registered accounts: max 100 saved characters, 50 snapshots, and a 20 MB pre-write storage budget (`ensure_room` walks only that account's data under `data/users/<id>`). When the budget is reached, quick-deleted characters in the account's `.trash` are cleared oldest-first before refusing with 413 and a readable message. The owner account is unlimited because it is local.
- The uploaded snapshot's raw `cells` are retained for fidelity, so limits focus on shape and total size rather than dropping columns.

The quota check and the write it permits are held under one storage lock, so simultaneous uploads cannot both spend the same free space. Residual: a registered account just under 20 MB can still cross the threshold by one bounded write (at most about 2 MB of input plus normalized overhead) before later writes are refused. If you need a hard byte ceiling, lower the threshold or add an exact encoded-size check before committing the file.

### 4. Extension tokens

Implementation in [radar/accounts.py](radar/accounts.py), migration 19 in [radar/db.py](radar/db.py), and the Account page in [radar/web.py](radar/web.py):

- New tokens have `expires_at = now + 90 days`; using a token before expiry slides its expiry to 90 days from use. Expired tokens are deleted when next presented.
- At most 10 active tokens per account remain (the existing newest-ten policy).
- The Account page lists each downloaded extension's creation date, last-used date (updated at most about once a day on active use), and expiry date, with **Stop this extension** and **Stop all extensions** forms. Revocation checks account ownership and requires same-origin POST.
- Bearer tokens remain separate from the browser session. Logging out of the web session still does not revoke extension tokens; use Stop/Stop all or let them expire.
- Tokens are stored only as SHA-256 hashes; the plaintext appears only in the downloaded zip's config.

### 5. Local access, maintenance and hosting

- **Local ACL (open, local only).** The checkout and `data/` inherit `Authenticated Users: Modify` and `Users: Read` from the drive; the repo root also has an explicit non-inherited ACE for an unresolved sandbox SID. On a single-user PC this is low risk. Another local account on a shared PC could read or alter app data/code. Restrict the folder to the running account, SYSTEM and Administrators, or run the app in a dedicated VM/service account. The Cloudflare credential folder grants only SYSTEM, Administrators and the current user.
- **Maintenance (open).** `pip-audit` flagged advisories against `pip 25.0.1` in the dev venv; it did not flag the installed web/runtime packages (FastAPI, Starlette, Uvicorn, HTTPX, Pydantic, PyYAML, AnyIO, h11). Update pip and pin a tested dependency set. Installed `cloudflared` is 2026.12.1; 2026.12.2 is newer and should be installed deliberately (autoupdate is disabled by config).
- **VPS before strangers.** Move the web app to a non-admin service account on a VPS/VM with no personal files; keep the collector scheduled there if it must write it. A VM on this PC still shares its CPU/disk and hypervisor. This is containment, not a response to an observed compromise.

## What held up

- **Tunnel scope.** `%USERPROFILE%\.cloudflared\config.yml` routes only `buildrival.com` and `www.buildrival.com` to `http://127.0.0.1:8810`; every other hostname gets 404. Only one `cloudflared.exe` runs. Port 8810 listens only on `127.0.0.1` and `::1`.
- **Owner fallback is not reachable through the named tunnel.** `_is_local_request` requires direct loopback, a localhost Host, and no CDN/proxy headers. Public requests with spoofed `Host`, `X-Forwarded-For`, or `CF-Connecting-IP` got 401/403 from Cloudflare/the app.
- **Authentication is applied before handlers.** Unauthenticated API calls return 401; pages redirect to `/login`. Docs/OpenAPI are disabled or gated. Requests for `/data/radar.db`, `/radar/web.py`, `/.git/config`, and encoded `../` under `/art/` returned no file content.
- **Invite controls.** Only an authenticated owner can call invite forms; Origin is checked; uses are consumed atomically with successful account creation and failures do not spend a use. Invite links contain the code in the query string by design; those URLs may appear in browser history or Cloudflare's request logs, so treat them as secrets.
- **Per-account separation.** Tests check characters, profiles, snapshots and extension tokens across owner/Alice/Bob accounts; an account cannot fetch another's object by id. The new per-account storage quota walks only the user's folder.
- **No obvious RCE/SSRF/traversal primitive found.** No subprocess/system/eval/exec calls, unsafe pickle/YAML loads, or extraction of uploaded archives in the web path. SQL uses parameters apart from constant migration text. Outbound HTTP goes through the fixed source allowlist; user-controlled image/character links are validated to expected hosts; profile labels render as text. HTML/account values are escaped or set via DOM textContent/properties. This is code review, not a proof against unknown bugs.
- **Credentials.** Passwords are salted scrypt; session and API tokens are stored only as hashes; cookies are HttpOnly, SameSite=Lax, and Secure over HTTPS. Session expiry/revocation and token expiry/revocation are covered by tests. No secret files are tracked in Git; tunnel credentials live outside the repo.
- **Tests.** Full suite after all changes: **445 passed** (`pytest -q` on 17 December 2026), including Turnstile/backoff tests in `tests/test_login_security.py` and nonce-policy tests in `tests/test_csp.py`.

## What compromise would mean beyond the database

The app runs in the Windows logon session under `hxxis`, at medium integrity without an elevated administrator token (the Administrators group is deny-only). A remotely exploitable app bug would still be serious: code would run with the user's rights. Beyond the app database and files, that could reach files the account can read, use outbound network access to local/home-LAN services, consume CPU/disk, and persist under the user profile. It is not Windows Remote Desktop or administrator control, but it is more than "just files and the database." A dedicated non-admin VM/VPS limits that blast radius if an application-layer bug appears later.

## Remaining next steps (not done today)

1. Before strangers use the site, move it to a VPS/VM, restrict folder ACLs, and pin/update production dependencies. A stricter Trusted Types policy would require replacing the remaining trusted `innerHTML` SVG snippets with DOM construction; the current nonce CSP already blocks untrusted inline scripts and event/style attributes.
2. Optionally add the one free Cloudflare rate-limit rule on `/login` as a burst floor (not a replacement), and evaluate Bot Fight Mode/leaked-password rules later after testing for false positives.
3. Optional polish: exact pre-write reservation for the 20 MB account budget, and a "sign out everywhere" action that also revokes extension tokens.

Cloudflare Always Use HTTPS, Cloudflare 2FA and Turnstile are configured and verified. No further changes are planned today.
