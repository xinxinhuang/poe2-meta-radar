# BuildRival security review

Reviewed 17 December 2026. Scope: the source in this checkout, the live `buildrival.com` / `www.buildrival.com` endpoints, the Cloudflare Tunnel configuration, the Cloudflare keeper task, and the host permissions relevant to running the app here. This was a non-destructive review: I did not create an account, send an invite, brute-force a password, or attempt a denial-of-service.

## Bottom line

**The tunnel does not expose your whole PC.** It publishes only HTTP to the app on loopback port 8810 for two hostnames. Windows itself, RDP, SMB, and other local services are not mapped through it. A visitor still has to get through the app's login boundary to reach app data.

**There is one issue to fix before sending anyone the link: the site accepts plain HTTP.** Both `http://buildrival.com/login` and `http://www.buildrival.com/login` return the real sign-in page with status 200. They do not redirect to HTTPS and send no HSTS header. A remote network attacker on an HTTP visit can read or alter the credentials and session traffic. Enabling Cloudflare's **Always Use HTTPS** and HSTS is the first action; this is an edge setting, not a code change.

**The invite gate is working live.** A public `POST /register` without an invite returned 400 and "You need an invite code"; the public registration page contains the invite field. Unauthenticated `/api/items`, `/api/nav`, and `/api/builds` all returned 401, and forged forwarding/host headers did not turn a visitor into the local owner.

If the site will be open to more than a few people you trust, move the web app to a small VPS or a dedicated VM running under a service account with no personal files. That is mainly to contain the consequence of a future app bug, not because the tunnel currently exposes the desktop. A VM on the same PC isolates files better than running here directly, but still shares the PC's CPU/disk and hypervisor; a separate VPS is stronger.

## Findings

| Priority | Finding | Current status |
|---|---|---|
| **High** | Plain HTTP sign-in is accepted; no HTTPS redirect or HSTS; cookies on an HTTP request do not receive `Secure` | **Fixed in the app 17 Dec:** tunnel visits marked http get a 301 to https (forms get 403, never read) and https answers send HSTS (180 days). Turning on Cloudflare **Always Use HTTPS** too is still recommended |
| **Medium** | Unauthenticated login/registration POST bodies are read without a size cap; no general request rate limit | Partly fixed 17 Dec: login, registration and invite forms over 16 KiB get 413. Rate limits still open |
| **Medium** (lower with invite-only trusted users) | An authenticated account can submit very large snapshots; saved data can grow memory and disk use sharply | **Fixed 17 Dec:** every request body over 2 MB gets 413, even with no declared size (`BodyLimit`). Snapshots allow at most 500 rows × 24 cells; over-long text, pictures and links in a cell are trimmed. Pasted codes are capped at 300 KB. Each registered account may keep 100 characters, 50 snapshots and 20 MB (`ensure_room`; trashed characters are deleted first) |
| **Low–medium** | No CSP/frame-ancestors, `X-Content-Type-Options`, Referrer-Policy, or Permissions-Policy on the public pages | **Fixed 17 Dec** (`https_only` in web.py): nosniff, Referrer-Policy same-origin, X-Frame-Options DENY, CSP frame-ancestors/object-src/base-uri, Permissions-Policy. A full script CSP is still open |
| **Low** | Extension bearer tokens do not expire and have no self-service per-token revoke UI | **Fixed 17 Dec:** a token stops working after 90 days without use, and each use moves that date on (migration 19). The Account page lists each downloaded extension with its download and last-use dates, with Stop and Stop all |
| **Low, local only** | Inherited NTFS permissions let other local users read/write this checkout and `data/` | Open |
| **Low** | Dev venv has an outdated `pip`; `cloudflared` is one release behind | Open |

### 1. High — plain HTTP is a working sign-in endpoint

Live checks:

- `GET https://buildrival.com/login` → 200
- `GET https://www.buildrival.com/login` → 200
- `GET http://buildrival.com/login` → 200, no `Location`
- `GET http://www.buildrival.com/login` → 200, no `Location`
- `Strict-Transport-Security` absent on both HTTP and HTTPS responses

Why this matters: TLS from this PC to Cloudflare (inside the `cloudflared` outbound connection) does not encrypt the browser-to-Cloudflare hop. If someone opens the HTTP page, their username, password, invite code and session cookie are exposed on that leg. [`_is_https`](radar/web.py#L58-L60) trusts `X-Forwarded-Proto`, and [`_set_session_cookie`](radar/web.py#L157-L159) sets `Secure` only when that returns true. A session created through plain HTTP therefore gets a usable cookie without `Secure`. Browsers can then send that cookie over HTTP as well.

Fix at the edge:

1. Cloudflare dashboard → the `buildrival.com` zone → **SSL/TLS → Edge Certificates**.
2. Turn on **Always Use HTTPS**. Confirm `http://buildrival.com/login` and `http://www.buildrival.com/login` now return an HTTPS redirect instead of 200.
3. Enable **HSTS** after HTTPS works (start with a modest max-age, then raise it). HSTS only helps future visits after a browser has seen the HTTPS header; it is not a substitute for the redirect.
4. As defense in depth, make the app reject or redirect a proxied non-HTTPS request before parsing credentials. A redirect at the app still cannot protect credentials already sent over the first HTTP request, so the Cloudflare setting is the real fix.

### 2. Medium — unauthenticated request bodies and missing general rate limits

[`require_password`](radar/web.py#L419-L433) lets `/login` and `/register` through without an account, as it must. Both POST handlers then call `await request.body()` with no size limit ([login](radar/web.py#L447-L450), [registration](radar/web.py#L500-L501)). There is no middleware that caps request bodies. An unauthenticated caller can therefore make the Python process buffer large request bodies. Cloudflare's plan-dependent request-size limit reduces the maximum per request but does not remove this risk.

The login lockout is per client IP only (10 failed attempts in five minutes), and failed-login state is kept in an in-memory dictionary keyed by IP. There is no corresponding cap on registration attempts or cheap API reads. Invite codes make account creation much harder, but they do not stop bots from hitting `/login`, `/register`, or an existing invited account's expensive endpoints.

Suggested fix: cap the two form bodies before `await request.body()` (for example 16 KiB), add edge rate limits for `/login`, `/register`, and `/api/*`, and cap/prune the failed-login map. Consider a per-account request budget for expensive endpoints.

### 3. Medium — oversized snapshots can exhaust memory or disk

[`Capture`](radar/snapshots.py#L61-L73) allows up to 2,000 rows, each with up to 40 cells. Each cell can contain 40 images (2,000-character `src` plus two 300-character labels) and 40 links (2,000-character `href` plus a 300-character label), plus 2,000 characters of text. The normalized result keeps the raw cells as well as derived fields ([snapshot normalization](radar/snapshots.py#L182-L209)). A single invited account can therefore send a very large JSON document and make the app retain a greatly expanded copy in its user folder.

This is an authenticated resource-exhaustion risk, not a route to another user's data. It is more important if an invite can reach someone untrusted or if an account is shared. Cap the snapshot request as a whole, tighten field and row limits, drop cell data that the UI does not need, and add a per-account storage quota. Do the same for other large JSON writes before opening registration beyond trusted people.

### 4. Low–medium — missing browser hardening headers

The public login/register responses had none of: Content-Security-Policy, X-Frame-Options, Referrer-Policy, Permissions-Policy, X-Content-Type-Options, or HSTS. Missing HSTS is already part of finding 1. The rest are defense-in-depth gaps against clickjacking, MIME sniffing and referrer leakage.

I did not find an obvious user-controlled HTML/script injection sink. Dynamic page content generally goes through `textContent`/DOM properties; login and account strings are HTML-escaped; static files use a small allowlist; file paths are checked before reading. That is a code-review result, not a guarantee. Before adding a full CSP, account for the app's inline styles/scripts; start with frame-ancestors/object-src restrictions and add the low-risk headers, then tighten CSP after browser testing.

### 5. Low — extension tokens outlive logout

[`issue_api_token`](radar/accounts.py#L212-L222) creates bearer tokens with no expiry and keeps the newest ten per account. Logging out revokes only the browser session cookie ([`logout`](radar/web.py#L565-L573)); it does not revoke extension tokens. There is no token list or per-token revoke in the Account page. The token is embedded only in the downloaded extension zip and is never placed in a URL, but a copied zip/config can be used until it is displaced or removed from the database. Add expiry, last-used metadata and a revoke control, and offer "sign out everywhere" if the app gets more users.

### 6. Low, local only — inherited folder permissions

The checkout and `data/` inherit `Authenticated Users: Modify` and `Users: Read` from the drive. For a single-person PC this is mostly theoretical; on a shared PC another local account could read or alter app data and code. It is not exposed by the tunnel. Restrict the app folder to the account running it, SYSTEM and Administrators, or move production to a dedicated service account/VM. The Cloudflare credential folder, by contrast, grants only SYSTEM, Administrators and the current user.

### 7. Small maintenance items

- `pip-audit` found advisories against `pip 25.0.1` in the development venv. It did not flag the installed web/runtime packages (FastAPI, Starlette, Uvicorn, HTTPX, Pydantic, PyYAML, AnyIO, h11). The running server does not serve pip, so this is not a public exploit path; update pip when convenient.
- Installed `cloudflared` is 2026.12.1; it reports 2026.12.2 as newer. Keep it updated and retain `no-autoupdate` only if updates are handled deliberately.
- Dependencies in `pyproject.toml` use lower-bound ranges rather than exact versions. Pin a tested set for production so a later install cannot silently change the stack.

## What held up

- **Tunnel scope.** `%USERPROFILE%\.cloudflared\config.yml` routes only `buildrival.com` and `www.buildrival.com` to `http://127.0.0.1:8810`; every other hostname gets 404. Only one `cloudflared.exe` was running. Port 8810 listens on `127.0.0.1` and `::1` only; no public interface is bound to it.
- **Owner fallback is not reachable through the named tunnel.** [`_is_local_request`](radar/web.py#L71-L79) requires direct loopback, a localhost Host, and no CDN/proxy headers. Public requests with spoofed `Host`, `X-Forwarded-For`, or `CF-Connecting-IP` still got 401/403 from Cloudflare/the app.
- **Authentication is applied before page/API handlers.** Unauthenticated API requests return 401; pages redirect to `/login`. FastAPI docs/OpenAPI routes are disabled or behind the login gate. Requests for `/data/radar.db`, `/radar/web.py`, `/.git/config`, and encoded `../` under `/art/` got no file content.
- **Invite-only registration is live.** GET `/register` includes the invite field; POST without a code was refused with 400. Only an authenticated owner can call the invite forms, and the server checks the request Origin. Invite uses are consumed atomically with account creation and failures do not consume a use. These were verified against the live edge where possible and by the account tests.
- **Per-account data separation.** The test suite checks characters, profiles, snapshots and extension tokens across owner/Alice/Bob accounts; an account cannot fetch another account's object by id.
- **No obvious RCE/SSRF/traversal primitive found.** No `subprocess`, `os.system`, `eval`, `exec`, unsafe pickle/YAML load, or zip extraction of uploaded files was found. SQL is parameterized apart from constant migration text. Outbound HTTP goes through the fixed source allowlist in `sources.py`; user-controlled image/character URLs are validated to expected hosts, and profile labels are rendered as text.
- **Credential storage.** Passwords use salted scrypt; session and API tokens are stored only as hashes; cookies are HttpOnly and SameSite=Lax. Session expiry and login revocation behave as tested. No secret files are tracked in Git, and `.cloudflared` holds the tunnel credentials outside the repository.
- **Tests.** The full suite passed after the rebrand: **419 passed**.

## What a compromise would mean beyond the database

The app runs in your Windows logon session under `hxxis`, at medium integrity and without an elevated administrator token (the Administrators group is deny-only there). A remotely exploitable app bug would still be serious: code would run with your user's rights. Besides reading the database and app files, that could let an attacker read other files your account can access, use the PC's outbound network to reach local or home-LAN services, consume CPU/disk, and persist under your user profile. It is not the same as giving someone Windows Remote Desktop or administrator control, but it is more than "just files and the database." Running in a dedicated VM/VPS as a non-admin service account limits that blast radius.

I found no practical path to such code execution in this review. The purpose of the VM/VPS recommendation is containment if an application-layer bug appears later.

## Suggested order

1. Enable **Always Use HTTPS** and HSTS on the Cloudflare zone; verify the two HTTP URLs redirect.
2. Add form-body caps and edge rate limits before sharing the link more widely.
3. Tighten snapshot upload limits/storage quota and per-account API budgets.
4. Add the low-risk security headers and a tested CSP; add token expiry/revocation.
5. For an open or untrusted audience, deploy to a dedicated VPS/VM and move data collection there on a schedule. Keep only the tunnel connector on the PC if you choose a VM elsewhere.

## Rebrand completed during this review

The sign-in, registration and Account screens in [radar/web.py](radar/web.py) now show **BuildRival** (the "B" mark, page titles, and local back link), and [tests/test_shell.py](tests/test_shell.py) covers those three screens. The live HTTPS login page was reloaded and showed the new brand. The rest of the app's older "Meta Radar" wording was intentionally left alone for this scoped change.
