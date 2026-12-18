# Handoff: taking the app online as BuildRival

Written 17 December 2026. Read this before any work on the domain, hosting, the rename or rare-item prices. The rest of the app is in [HANDOFF.md](HANDOFF.md).

## Decisions the user made

- **Public name: BuildRival.** The user bought **buildrival.com** at Cloudflare Registrar on 17 December 2026 ("Default account" in the Cloudflare dashboard). Other names considered, in case one is wanted later: geardiff, divwise, gearrival (.com and .gg looked free), ghostbuild.gg, buildgap.gg.
- **Core feature from now on:** load your character and one to five others, list what yours lacks (defences, damage, key modifiers, gems, passives), price what closing each gap costs, and rank them as "best upgrades per Divine". Prices, the passive tree, alerts and the rest support that.
- The user worries that rare-item prices are not accurate. The agreed answer is in "Rare prices" below.

## Not decided yet (ask the user first)

- The hosting plan: the PC now, a VPS later (see "Hosting").
- Trimming the duplicate patch data and shortening old trade history.
- Renaming "Meta Radar" to BuildRival in the pages, the rail, the extension and the sign-in screen.

## The live site (set up 17 December 2026)

**https://buildrival.com is live from this PC** through a permanent Cloudflare Tunnel. Checked that evening:
- `/` redirects to `/login`.
- `/api/items` gives 401 to an outside visitor.
- `www.buildrival.com/login` gives 200.
- http://localhost:8810 still opens as the owner without signing in.

How it is wired:
- **Tunnel:** `buildrival`, id `1d7e13f7-db7f-4dff-aed6-0b7774cffeb9`. Its settings are `%USERPROFILE%\.cloudflared\config.yml`; it sends buildrival.com and www.buildrival.com to `http://127.0.0.1:8810` and everything else to 404. The secrets are `cert.pem` and `<id>.json` in the same folder. They are not in git; keep them out of it.
- **DNS:** the CNAMEs for `buildrival.com` and `www` were added by `cloudflared tunnel route dns`.
- **Keeper:** [`site.ps1`](site.ps1), run hidden by the Windows task **`BuildRival site`** at logon. Install it with `site.ps1 -Install` and remove it with `site.ps1 -Remove`. Every minute it:
  - starts the web app on 8810 (pythonw, logs to `data/web-server.*.log`) if nothing listens there;
  - checks that a request carrying `cf-connecting-ip` gets **401** from `/api/items`;
  - runs `cloudflared tunnel run buildrival` only while that check passes, and stops the tunnel if it ever fails.
- **Logs:** the keeper writes to `data/site.log` and cloudflared to `data/tunnel.log`.
- **If the DeepSeek agent restarts 8810 by hand:** the keeper notices within a minute. If 8810 is down, the keeper starts its own copy.
- **Extension:** `chrome-extension/manifest.json` now allows `https://buildrival.com/*` and `https://www.buildrival.com/*`. The zip from Account → Download Chrome extension is already set up for whatever site it was downloaded from (`web.py`, extension download).
- **Not tested yet:** register a test account on https://buildrival.com, download its extension zip and save one poe.ninja character with it.
- cloudflared 2026.12.1 is at `C:\Program Files (x86)\cloudflared\cloudflared.exe`. It reports 2026.12.2 as newer. `share.ps1`, the old quick-tunnel route on 8811, is unchanged.
- **Invite codes (17 December 2026):** registering through the tunnel needs an invite code; on this PC it does not (`web._needs_invite`). The owner makes codes on http://localhost:8810/account, in the "Invite friends" card, for 1, 5 or 20 people. The card copies a link `https://buildrival.com/register?invite=XXXX-XXXX` (`BUILDRIVAL_URL` changes the site), shows who joined with each code and can stop a code. Codes are kept in the `invites` table, and `users.invite` records which code each account used (migration 18). A failed registration does not spend a code. The invite forms refuse posts whose `Origin` is another site.
- **HTTPS only (17 December 2026):** the `https_only` middleware in `web.py` sends tunnel visits that Cloudflare marks as http (`X-Forwarded-Proto` or `CF-Visitor`) a 301 to https, and refuses their form posts with 403. HTTPS answers carry HSTS (180 days) and security headers; local visits are left alone. Sign-in, registration and invite forms over 16 KiB get 413.
- **Limits and tokens (17 December 2026):**
  - Every request body is capped at 2 MB (`BodyLimit`, outermost middleware).
  - Snapshots are capped at 500 rows × 24 cells; over-long cell text, pictures and links are trimmed, not refused.
  - Each registered account may keep 100 characters, 50 snapshots and 20 MB (`web.ensure_room`). Trashed characters go first; the owner has no limit.
  - Extension tokens expire after 90 days without use, sliding with each use (migration 19).
  - The Account page lists every downloaded extension with Stop and Stop all buttons.
  - Request-rate limits (`web._traffic_limits` + `radar/rate_limit.py`): per client address, 20 sign-in POSTs per 5 minutes and 10 registration POSTs per 15 minutes, with the existing 10 failed sign-in attempts per 5 minutes; 30 anonymous API requests per minute per address; 120 signed-in API requests per minute per account. Refusals are 429 with `Retry-After`. Loopback is exempt; the counters are in memory and reset on restart. `tests/test_rate_limit.py` covers them.
  - Durable username backoff (`accounts.login` + `login_attempts` table, migration 20): after 3 failed passwords, waits 15s, then doubles up to 15 minutes; correct login clears it and 24h idle forgets it. Shared by the HTML form and Basic auth, checked before scrypt. Survives restarts and address changes.
  - Turnstile (`radar/turnstile.py`, `web._turnstile_problem`): when **both** `POE2_RADAR_TURNSTILE_SITE_KEY` and `POE2_RADAR_TURNSTILE_SECRET` are set, remote login and registration show a Managed widget and require server-side Siteverify success for action `login`/`register` and the matching hostname before any password hash or invite use. Verified tokens are hashed into `turnstile_tokens` so this app accepts each once (10-minute ledger). If either env key is missing, Turnstile stays off and the other limits still apply. Localhost never shows the widget. Create the widget for both `buildrival.com` and `www.buildrival.com`; a missing secret is never committed.
- **Turnstile is active (17 December 2026, 20:46):** a Managed widget is saved for the account, and both `POE2_RADAR_TURNSTILE_SITE_KEY` and `POE2_RADAR_TURNSTILE_SECRET` are saved in the Windows user environment (not in the repo). The keeper/worker was restarted so it inherited them. Live checks: both login hostnames and `/register` serve the widget, a login without a token gets 400 before any session/cookie or username-failure record, and a bogus registration token gets 400. Cloudflare's headless-browser check returns error 600010 by design for automated Chrome; test manually in an Incognito window if needed. Rotate the secret in Cloudflare and update the user environment variable if it is ever exposed.
- **Strict nonce CSP (17 December 2026, 21:01):** every HTML response gets a fresh 144-bit nonce from `web._html_response`; every `<script>`/`<style>` tag gets it and the CSP header allows only `script-src 'nonce-…' 'strict-dynamic'`, `style-src 'self' 'nonce-…'`, same-origin images/connect, Turnstile's challenges.cloudflare.com endpoints for script/frame/connect, `form-action 'self'`, no `base-uri`, no objects or framing. Inline event/style attributes are forbidden. `radar/tree.js` sets SVG style through `node.style.cssText` because Chrome blocks `setAttribute("style")` under the policy. Tests: `tests/test_csp.py` plus real-Chrome checks of all local pages and both public login hostnames with Turnstile: zero CSP violations.
- **Still open:** the local folder ACL, maintenance updates/pinned dependencies, and moving to a VPS before strangers use the site. Optional edge extras: one free Cloudflare rate-limit rule, Bot Fight Mode, leaked-credential rules. See [SECURITY_REVIEW.md](SECURITY_REVIEW.md).
- **Owner sign-in from outside does not work:** `POE2_RADAR_PASSWORD` is not set, so the owner can only use the PC. The sign-in page still shows the hint "App owner: leave the username blank…".
- **To take the site down:** `Stop-ScheduledTask -TaskName 'BuildRival site'` and stop `cloudflared.exe`. To remove it for good, also run `cloudflared tunnel delete buildrival` and delete the two CNAMEs in the Cloudflare dashboard.

### Why the tunnel can point at 8810 directly

`web._is_local_request` treats a request as the host only when it has no `cf-connecting-ip`, `x-forwarded-*` or `forwarded` header, its host is localhost and it comes from 127.0.0.1. Cloudflare adds `cf-connecting-ip`, so every visitor through the tunnel must sign in. API calls get 401, and pages redirect to /login. The owner keeps full access on the PC through http://localhost:8810. To sign in as owner from outside, `POE2_RADAR_PASSWORD` would have to be set; it is not set now. `share.ps1`, the old quick-tunnel route on 8811, stays as it is.

## Size and growth (measured 17 December 2026)

- Whole folder: 439 MB. `data/` is about 270 MB of that.
- `data/radar.db` is 161 MB. Most of it is game data held **three times**, once per patch (1.0.0.4, 1.0.0.4.3, 1.0.0.5: `pool_mods` has 102,627 rows for each, `mods` 18,697). Every patch adds roughly another 40–50 MB.
- `exchange_trades`: 183,978 rows in 151 hours of one league, about 30,000 rows or ~3 MB a day on disk, ~1 GB a year if kept forever.
- `data/raw`: 83 MB (repoe 43 MB, poe2scout 36 MB). `data/art`: 22 MB.
- Proposed trim (not approved): keep the latest two patches of game data; after 30 days keep one exchange row per item pair per day. That keeps it under about 500 MB.

## Hosting

The app is a live FastAPI server with accounts, SQLite and an extension that posts to it, so it needs a real server, not static hosting.

| Option | Cost | Catch |
|---|---|---|
| A. This PC + named Cloudflare Tunnel | $0 + domain | Up only while the PC is on. Collection already skips missed slots. |
| B. Small Linux VPS, e.g. Hetzner | ~$5–7 a month | The Windows collector task becomes a systemd timer. Back up to Cloudflare R2 (free tier). |
| C. Oracle Cloud Always Free | $0 | Fussy signup; idle free machines can be taken back. |
| D. Serverless (Workers and similar) | ~$0 | Means rewriting the Python app. Rejected. |

Proposed: A now, B once people other than the user rely on it. Chrome Web Store is $5 once, so friends can install the extension without Developer mode. Data collection stays at three runs a day (the user's rule) wherever it runs.

## Rare prices

The app gives no price for white, magic or rare items today. The plan:

1. **Price what you'd buy, not what they own.** For each gap, run a trade search for the missing modifiers (`trade.wanted` already builds these). The cost is a real asking price, not a guess about someone else's rare.
2. **Show a range and a confidence label, never one number.**
   - **Market:** currency and uniques with 20 or more listed.
   - **Estimate:** rares, from the lower quarter of about 10 comparable listings with each key modifier at about 80% of its value, because asking prices run high.
   - **Not priced (n items):** everything else. The gear worth card already counts such items.
3. **Run rare searches from the user's browser** through the extension, only on click, cached for a day. That uses each user's own trade-site rate limit, not one server address.

## Phases

1. **Phase 0:** domain (done), tunnel and keeper (done 17 December), trim the data, rename to BuildRival (the pages still say "POE2 Meta Radar").
2. **Phase 1:** the gap list, cheapest-fix trade search per gap, "best upgrades per Divine", confidence labels.
3. **Phase 2:** VPS, nightly backup, Chrome Web Store, GGG app registration and a "not affiliated with Grinding Gear Games" line.

## Risks to raise with the user

- **GGG's developer terms:** read them before a public launch. A public site probably needs its own registered GGG app and a contact in its requests (`POE2_RADAR_CONTACT` is already sent to poe.ninja and GGG). Keep "Path of Exile" and "PoE" out of the name and domain.
- **Other agents:** a DeepSeek Harness agent also edits this folder and restarts 8810. On 17 December there was uncommitted work in `radar/web.py`, `trade.py`, `gear.py`, `anoints.py`, `unique_values.*` and others that this handoff did not touch.
