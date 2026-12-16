# POE2 Meta Radar — Architecture, Data Collection and API-Risk Review

**Reviewed:** 15 December 2026 (America/Regina)  
**Scope:** static review of `radar/` and configuration, read-only inspection of `data/radar.db`, and review of the vendors' current public documentation.  
**Not done:** no collector or scraper was executed, and no project data endpoint was queried as part of this review. Vendor documentation was read online. The review itself did not change code; the automatic schedule was changed separately later on 15 December.

> **Follow-up (later on 15 December):** the five highest risks were addressed. The GGG catch-up gap, backups/version control, missing-picture retries and rate-limit spacing are fixed; the GGG User-Agent wording still needs vendor confirmation. The 25 ascendancy icons RePoE lacked were then recovered from PoE2DB's image CDN under a new image-only source entry, `poe2db_images`. See [RELIABILITY_FIXES.md](RELIABILITY_FIXES.md). The review text below is the pre-fix snapshot.

## 1. Bottom line

**This is not an HTML scraper.** It is a local, allow-listed Python collector that downloads structured JSON, images and one static filter file from four free public sources. There is no browser automation, no HTML parsing of game websites, no login, no CAPTCHA workaround and no trade-site API use.

- **What it is:** a single-user, local Path of Exile 2 assistant built with Python 3.12, SQLite, FastAPI and plain HTML/JS. It turns one build record into item advice, prices, a loot-filter comparison and a generated filter.
- **Current cash cost of all automatic sources:** **$0**. There are no paid API tiers or per-request charges in use and no API keys in the repository.
- **Current normal traffic:** at most **46 requests/day** without the missing-image retries discussed below, because the automatic schedule now allows at most three runs a day. With the **25 currently missing pictures** retried up to three times a day, the practical maximum is about **121 requests/day**.
- **Rate-limit risk at current usage:** **low**. Requests are sequential and spaced by 2 seconds; the app uses conditional requests where it can. It does not appear to be approaching any published limit. The largest burst was the initial 116-hour exchange backfill on 15 December.
- **The more serious risks are not quota exhaustion.** They are:
  1. **A permanently missing GGG exchange hour can block all future exchange collection.** This is a code-level catch-up defect and the first thing I would fix.
  2. **No backup/version control for `data/`**, even though unique-price history is the part that cannot simply be re-downloaded.
  3. **25 missing pictures are re-requested every run**, producing repeated 404s.
  4. **Limit handling and GGG User-Agent wording need policy review** before the app is publicized or distributed.
  5. **Future steps add new rules:** YouTube (Step 9) needs a key and quota/policy handling; Claude extraction (Step 8) would add a paid external API. Neither is implemented today.

> If only one data-safety action is taken: back up `data/`. If only one code fix is taken: make exchange catch-up skip permanently unavailable hours instead of stalling on the oldest missing one.

---

## 2. UML view

### 2.1 Module/class view

Boxes represent modules or important classes; arrows show the main call dependencies. Leaf helpers such as `levels.py` and `trade.py` are used by `view.py` and are omitted here for readability.

```mermaid
classDiagram
    direction LR

    class EntryPoints {
        <<entry>>
        +main()
        +scheduled_tick()
    }
    class Jobs {
        <<orchestrator>>
        +run_all()
    }
    class Scheduler {
        <<schedule_gate>>
        +claim()
    }
    class Collector {
        <<http_gateway>>
        +fetch()
    }
    class SourceList {
        <<allow_list>>
        +url_for()
        +user_agent_for()
    }
    class Source {
        <<config>>
        +status
        +base_url
        +needs_contact
    }
    class Facts {
        <<repoe_import>>
        +update()
    }
    class Prices {
        <<price_import>>
        +collect_exchange()
        +collect_uniques()
    }
    class Art {
        <<image_import>>
        +collect()
    }
    class NeverSink {
        <<filter_adapter>>
        +update()
        +judge()
    }
    class Builds {
        <<build_model>>
        +load()
        +review()
    }
    class Finder {
        <<matcher>>
        +find()
    }
    class MiniFilter {
        <<filter_writer>>
        +compose()
    }
    class View {
        <<read_model>>
        +prepare()
        +drop()
    }
    class Web {
        <<web_ui>>
        +build()
        +drop()
        +items()
        +history()
    }
    class Storage {
        <<storage>>
        radar_db
        raw_cache
        art_cache
    }

    SourceList "1" *-- "*" Source : contains
    Collector --> SourceList : checks
    Collector --> Storage : logs and caches
    Facts ..> Collector : fetches RePoE
    Prices ..> Collector : fetches exchange and uniques
    Art ..> Collector : fetches pictures
    NeverSink ..> Collector : fetches filter
    Jobs --> Facts
    Jobs --> Prices
    Jobs --> Art
    Jobs --> NeverSink
    Jobs --> Builds
    Jobs --> View : picture list
    Jobs --> Storage : run summary
    EntryPoints --> Scheduler : scheduled-tick
    EntryPoints --> Jobs : run
    EntryPoints --> Web
    EntryPoints ..> MiniFilter : CLI filter
    Scheduler --> Storage : reads and claims a slot
    Builds --> Storage
    Finder --> Builds
    Finder --> Storage
    MiniFilter --> Builds
    MiniFilter --> Finder
    View --> Finder
    View --> Prices
    View --> Art
    View --> NeverSink
    Web --> View
    Web --> Prices
    Web --> Storage
```

### 2.2 Request lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant T as Windows Task Scheduler
    participant M as radar.__main__
    participant G as scheduler.claim
    participant J as jobs.run_all
    participant C as Collector
    participant E as External source
    participant D as SQLite
    participant F as data/raw or data/art

    T->>M: on logon and every 15 minutes: pythonw -m radar scheduled-tick
    M->>M: load sources.yaml (including schedule settings)
    M->>G: claim(db, now, sources.schedule)
    G->>D: read or update schedule_state
    G-->>M: slot due, or wait
    alt no slot due
        M-->>T: exit quietly; no network request
    else slot due
        M->>M: log the slot; create Collector
        M->>J: run_all(collector, db, sources, clock)
        loop each job that needs the network
            J->>C: fetch(source, path, params, keep)
            C->>C: allow-list and contact checks
            C->>C: sleep 2 s after the first request
            C->>D: read source_stops and cached ETag
            C->>E: GET (If-None-Match when cached)
            E-->>C: 200 / 304 / 401 / 403 / 429 / error
            alt 401, 403 or 429
                C->>D: record source_stops for today
                C-->>J: SourceStopped
            else 200
                C->>D: insert fetch_log
                opt keep is true
                    C->>F: write raw bytes
                    C->>D: save URL and ETag
                end
                C-->>J: bytes
                J->>D: validate and insert typed rows
            else 304
                C->>F: read cached bytes
                C-->>J: bytes
            else other error
                C-->>J: FetchFailed
            end
        end
        J->>D: insert run summary
        Note over J: each job is caught separately, so a failed source does not stop the later jobs
    end
    Note over G: first run of a day waits for 6 hours after the previous run; then one slot every 6 hours, at most 3 per day; a missed slot is skipped
```

---

## 3. How the project is structured

The code is deliberately split into a thin collection layer, data-specific importers, a domain layer and a read-only local UI.

| Area | Files | Responsibility |
|---|---|---|
| Entry points | `radar/__main__.py`, `schedule.ps1` | CLI commands, Windows Task Scheduler entry point, local server launcher |
| Orchestration | `radar/jobs.py`, `radar/scheduler.py` | Runs the collection jobs in order and isolates failures; decides which automatic slots are due and records missed slots |
| HTTP gateway | `radar/collector.py`, `radar/sources.py` | The only general external-network code: allow-list, contact header, 2-second spacing, conditional GET, stop-for-today on 401/403/429, raw cache, fetch log |
| Game facts | `radar/facts.py`, `radar/art.py` | Imports RePoE JSON, validates it, stores versioned facts and picture paths; downloads only the pictures the build shows |
| Prices | `radar/prices.py` | GGG hourly exchange data and poe.ninja unique-item snapshots; keeps the two price sources separate |
| Filter logic | `radar/neversink.py`, `radar/minifilter.py` | Parses and evaluates filter rules; reads the player's chosen filter; writes a copy with build-specific rules on top |
| Domain | `radar/builds.py`, `radar/finder.py`, `radar/levels.py`, `radar/trade.py` | Build-record validation, item matching, level advice, trade-link generation |
| Read model/UI | `radar/view.py`, `radar/web.py`, `radar/map.html`, `radar/items.html`, `radar/trends.html`, `radar/app.js`, `radar/style.css` | Builds API/CLI answers from SQLite; serves three pages and four JSON endpoints on localhost |
| Storage | `radar/db.py`, `radar/paths.py`, `data/` | SQLite schema/migrations, data paths, raw responses, images, run log |
| Build data | `builds/eviscerate.yaml` | Data-driven description of jobs, options, evidence, routes and filter rules |
| Policy/config | `sources.yaml` | Source status, rate-limit-related settings, schedule rule, league and contact-setting name |
| Tests | `tests/` | Mocked network tests for collector, imports, prices, web and build logic |

Important points about the structure:

- `Collector` is the choke point for remote data. Outside it, the only network use is a **localhost** health check when starting the web server. `trade.py` only *builds* trade-site URLs and never opens them.
- The scheduled task calls `scheduled-tick`. It first asks `scheduler.claim` whether a slot is due; only then does it call the same `jobs.run_all` pipeline as the normal `run` command.
- The Windows task is created by `schedule.ps1`: it checks at logon and every 15 minutes while the user is logged in. The 6-hour interval, 3-slot cap and grace period are in the `schedule` section of `sources.yaml`.
- The web process is read-only against the database. It binds to `127.0.0.1`, with FastAPI's docs/OpenAPI routes disabled, and serves only local pages, local APIs and files under `data/art`.

---

## 4. How Python gets the data

### 4.1 What starts a collection

Windows Task Scheduler runs:

```text
.venv\Scripts\pythonw.exe -m radar scheduled-tick
```

at logon and every 15 minutes while the user is logged in. There are no fixed collection times. The first run of each local day starts on the first check at least 6 hours after the previous run. The next two slots fall 6 hours after that first start, so a PC started at 09:00 with no more recent run is due at 09:00, 15:00 and 21:00. If a slot is missed by more than the grace period, it is skipped and the next check moves to the following slot; it is not made up later. At most three slots are used per day. `scheduler.claim` records this in `schedule_state`.

The scheduler checks every 15 minutes, but it only starts Python's collection pipeline when a slot is due. A check that is not due exits without opening a network connection. `pythonw` has no console window; an actual run is written to `data/run.log`. A day boundary is local midnight: if the PC stays on across midnight, the new day's first run still waits for the six-hour gap after the previous night's last run.

`jobs.run_all` runs these six steps in order:

1. **Game facts** — read the RePoE index page, extract the game version from its title, and download the eight JSON files only when that version is new.
2. **Exchange prices** — find every complete hour missing between league launch and now, oldest first, and fetch one GGG file per hour.
3. **Unique prices** — fetch six poe.ninja item-overview categories, using ETags, and only store a new snapshot when the response digest changes.
4. **NeverSink filter** — fetch and parse the public filter at most once per day.
5. **Builds** — local-only: re-check every quoted claim against the imported game wording and flag `REVIEW` if the game version changed.
6. **Pictures** — derive the pictures needed by the build; download only those not already on disk; validate each as WebP.

Expected failures in one step are caught and recorded; later steps still run. The run summary is stored in the `runs` table.

### 4.2 What the HTTP gateway enforces

`radar/collector.py` creates one synchronous `httpx.Client` per run with:

- a 60-second timeout;
- redirects disabled, so a redirect cannot leave an approved host;
- no browser automation, fake User-Agent, login or CAPTCHA handling;
- a two-second wait between consecutive requests, regardless of which source is next;
- an allow-list check before every request: an unknown name, or a source marked `manual`/`blocked`, raises `SourceRefused` without making a request;
- a path check preventing absolute URLs, leading slashes, `..` or backslashes from escaping the configured base URL;
- a Windows user-setting lookup for the contact address; it is sent only to sources with `needs_contact: true`;
- a per-source stop record in SQLite for the current local day after HTTP 401, 403 or 429;
- ETag/`If-None-Match` conditional requests when a previous response was kept and cached;
- raw-content caching under `data/raw/<source>/<hash of URL>`;
- a row in `fetch_log` for every request, including failures.

### 4.3 What happens to the bytes

- **JSON** is validated with Pydantic models before being stored. A changed schema becomes a failed import, not silent bad data. Game facts are stored with the game version.
- **Exchange files** are not kept as raw files (`keep=False`), but each completed hour is reduced to rows in `exchange_hours` and `exchange_trades`. A failed hour is not stored.
- **Unique responses** are hashed. If the digest is unchanged, the latest snapshot's `last_checked_at` is updated and no new snapshot is inserted.
- **Images** are validated by their RIFF/WEBP header and written atomically from a `.part` file. Already-present images are skipped.
- **The loot filter** is stored as a raw file and parsed before being accepted.

### 4.4 How the app reads data

`view.py` is the common read model for both the CLI and the local pages. The web server calls `view` and `prices` functions, opens a read connection to SQLite per request, and never contacts an external source. The Map, Items and Prices pages are static HTML/JS files served by FastAPI.

---

## 5. What we actually contact

The source list is in `sources.yaml`. The collector refuses anything not marked `automatic`.

| Status | Source | What is requested |
|---|---|---|
| automatic | `repoe` | Index page, game-data JSON, and selected WebP images from `repoe-fork.github.io` |
| automatic | `ggg_currency_exchange` | Hourly JSON files from `web.poecdn.com/api/currency-exchange/poe2/` |
| automatic | `poe_ninja_economy` | Six `stash/current/item/overview` JSON categories from `poe.ninja/poe2/api/economy/` |
| automatic | `neversink_filter` | One raw `.filter` file from `raw.githubusercontent.com` |
| manual | `youtube_data_api` | Not implemented; becomes automatic only if a key is supplied in a later step |
| manual | `mobalytics` | Never fetched automatically; human paste/open |
| manual | `reddit` | Never fetched automatically; human paste/open |
| manual | `official_trade_site` | Never fetched automatically; the app builds links and a person clicks them |
| blocked | `maxroll` | Never contacted |
| blocked | `poe_ninja_builds` | Never contacted |

### What kind of sites are these?

- **RePoE** is a community-run static mirror of game data (GitHub Pages), not an official GGG API. It serves JSON and images.
- **GGG Currency Exchange** is an official, public, unauthenticated API endpoint on GGG's CDN. It is not the official trade site.
- **poe.ninja** is a community economy site exposing a documented public economy-data API. Its builds/profiles API is internal and is explicitly blocked in this project.
- **NeverSink's filter** is a public file in a GitHub repository, not a web page being scraped.
- **Official trade site** is never contacted by Python. Links are generated and opened in the user's browser.

The automated data is therefore **structured API/static-file data**, not rendered HTML. There is no BeautifulSoup, headless browser or DOM scraping in the project.

---

## 6. API restrictions, quotas and costs

### 6.1 Per-source limits and current usage

| Source | Auth / cost | Published limit or guidance (reviewed 15 Dec 2026) | What this app does | Headroom |
|---|---|---|---|---|
| RePoE / GitHub Pages | No key; **$0** | No published request quota for these static files. It is community hosting; don't abuse it. Game art is GGG's and is for local personal use. | Checks the index page each run; downloads the eight data files only on a version change; downloads pictures once. A normal day is 3 index requests plus currently up to 75 failed picture requests. | Very high for request volume; licensing still applies. |
| GGG Currency Exchange | No key. Contact in User-Agent; **$0** | **No fixed public number.** Limits are dynamic; GGG publishes `X-Rate-Limit-*` headers and `Retry-After`. It also warns that excessive 4xx responses can restrict access. History is hourly, never current-hour, and GGG may remove old entries. | One sequential request per missing hour, 2-second spacing, up to 24 requests/day at the maximum of three runs a day. Initial backfill on 15 Dec was 116 hourly files. No conditional request for exchange data. | Very high at 0.43 requests/sec peak. Not using the dynamic headers is a policy gap, not a current volume problem. |
| poe.ninja economy | No key. Contact in User-Agent; **$0** | No fixed numeric limit published. Docs ask for reasonable concurrency/volume, conditional requests, a descriptive User-Agent, no bypassing caching. PoE2 economy data refreshes roughly hourly; responses are HTTP-cached around 5 minutes. API has no SLA. | Six conditional category requests per run, up to 18/day. 2-second spacing. Does not call the builds/profiles API. | Very high. |
| NeverSink raw file | No key; **$0** | GitHub raw file, not a metered API. Filter is MIT-licensed; project uses it for comparison only. | One fetch per day per the app's own rule. | Very high. |
| YouTube Data API (planned) | API key required; **$0 within quota** | Current default: **100 `search.list` calls/day**, **100 `videos.insert` calls/day**, and **10,000 units/day** for other endpoints (Google's quota page, reviewed 15 Dec 2026). Quotas reset at midnight Pacific time. Additional data-use rules apply. | Not implemented. Planned watchlist of 5–10 creators at three runs/day would be 15–30 calls/day. If built with `search.list`, that is 15–30% of the 100-call bucket; using each channel's uploads playlist (`playlistItems.list`, 1 unit) would be far cheaper. | Medium for the search bucket; very high for other endpoints. |
| Official trade site | No key; **$0** | Undocumented website API; GGG policy does not allow third-party apps to use it. | No Python request. A generated URL is opened by the user's browser. | N/A |
| Claude extraction (planned Step 8) | Would need an API key; **paid per use** | Not in the code today. | None. | Future cost and data-sharing decision. |

**Bottom line on cost:** no automatic source currently has a dollar cost, an API key or a paid overage. The only quota-metered API among the planned data sources is YouTube, and the project does not call it yet; a future Claude extraction step would add a separate per-use paid API. "Over the limit" would mean throttling, a blocked call or an access review — not an automatic bill.

### 6.2 Non-quota restrictions that still matter

- **GGG** documents the Currency Exchange as public and unauthenticated, but its developer policy still requires an identifiable User-Agent. The policy's example format is `OAuth {clientId}/{version} (contact: {contact})`. This app sends `poe2-meta-radar/0.1 (contact: ...)`. That is a sensible contact string for a public endpoint, but it **does not match the literal OAuth-form example**; confirm there is an accepted public-client exception before publicizing the app.
- **GGG** says it cannot process new API applications right now. That affects OAuth features, not the public exchange endpoint used here.
- **poe.ninja** says desktop apps *should* proxy requests through their own backend so they can cache and control request volume. This app calls directly from the user's machine but does cache, identify itself and send very little traffic. That is acceptable for a personal local tool; it is a design deviation to resolve before distributing.
- **poe.ninja** explicitly withholds builds/profiles and other non-economy endpoints. The project correctly marks that source blocked.
- **Maxroll** is marked blocked based on its robots.txt notice; **Mobalytics** and **Reddit** are manual. These decisions are encoded in the allow-list and covered by tests.
- **YouTube** adds more than a quota: API clients must comply with the Developer Policies, including privacy/terms requirements, data refresh/deletion rules, and restrictions on derived metrics. The project's plan already limits itself to listing new uploads and avoids velocity/derived scores. The current default data-storage rule is refresh/delete within 30 days; a 2026 amendment allows up to 36 months for approved analytics use, not automatically.
- **GGG's game and art licensing** is personal, non-commercial use. The repo and UI carry the "not affiliated with or endorsed by Grinding Gear Games" notice, but the GGG art in `data/art` should not be redistributed.

---

## 7. What happens if a limit is hit?

The current behavior is deliberately conservative:

- **401, 403 or 429** → write a `source_stops` row for that source for the rest of the local day and raise `SourceStopped`. That source makes no more requests until tomorrow. Other sources still run.
- **304** → not an error; the cached file is used.
- **Other unexpected status or a network error** → `FetchFailed`; the job fails, and the next scheduled run tries again.
- **A schema change** → the import is refused and the last good data remains; the job fails.
- **No automatic retry, backoff, or `Retry-After` handling.** This is more cautious than necessary on 429, but it wastes the opportunity to resume at the server's stated time.

There is **no monetary overage**. If GGG, poe.ninja or GitHub starts throttling, the result is slower/failed collection or access being blocked, not a charge. For YouTube, exhausting quota would return quota errors until the daily reset; asking for a quota increase is a separate application/audit process.

### Are we likely to exceed a limit?

No, not with the configured schedule. The evidence:

- The maximum steady-state estimate is about **46 real requests/day**: GGG up to 24, poe.ninja up to 18, RePoE up to 3, NeverSink up to 1. The 25 missing pictures add up to 75 failed requests/day if left unresolved and all three slots run.
- All requests share one synchronous client and a global 2-second gap. The peak is therefore under 1 request/second even during the one-off backfill; average load is tiny.
- The project's own `fetch_log` currently contains no 401, 403 or 429 responses. The 404s are RePoE image paths.
- The initial GGG backfill of 116 hours completed at roughly one request every 2.3 seconds.

The realistic way to exceed a limit is not the normal schedule. It is **long downtime followed by an unbounded catch-up**, or a future YouTube implementation using `search.list` more often than intended. The GGG catch-up has no per-run request budget; the Windows task has a one-hour execution limit. At about 2.3 seconds per request, a full 90-day league would take around 80 minutes, so it could span two task runs. Progress is saved per hour, which makes this recoverable, but it is worth bounding explicitly.

---

## 8. Things worth worrying about

### 8.1 A missing GGG hour can wedge exchange collection — fix first

`prices.missing_hours` returns missing hours oldest-first. `prices.collect_exchange` loops over them and has no per-hour recovery:

```text
fetch hour 1 → success
fetch hour 2 → 404 / malformed JSON / refused schema → raises
```

Because hour 2 remains missing, the next run starts with hour 2 again. All later hours are never reached. GGG's documentation explicitly reserves the right to remove old history entries, and a league ending or an endpoint change can also make an old hour unavailable. The exchange job could therefore stop permanently while still looking like a normal failed job.

**Recommended change:** record unavailable hours separately (or skip them after a bounded retry), continue with newer hours, optionally cap catch-up per run, and alert when a gap is accepted. The important property is: one bad hour must not block later good hours.

### 8.2 25 pictures are retried on every run

The current build wants 137 pictures; 112 are on disk and **25 are missing**. They are ascendancy/passive icons that RePoE returns 404 for. `art.collect` has no negative cache, so it tries those 25 URLs on every run, up to three times a day. The next due run should report "25 not available".

- Impact: about 75 unnecessary 404s/day, avoidable load on RePoE's host, repeated log noise, and missing icons in the UI.
- It is not a published-limit problem, but it is exactly the kind of repeated failed traffic a public app should not produce.
- Fix options: cache known-missing URLs, remove unsupported references from the build file, or supply a fallback image. Do not delete the build evidence just to silence the log; record why a picture is unavailable.

### 8.3 No backup and no version control

The repository is **not a git repository**. `data/` is ignored by `.gitignore`, and it contains the SQLite database, raw responses and images. The database is about **106 MB** and already holds 116 exchange hours and the unique-price snapshots. Exchange history may be re-downloadable (unless GGG removes it); unique-price history cannot be reconstructed from the source once missed.

- **Recommended:** schedule a copy of `data/` to another drive/cloud location and initialize version control for code/config. Keep `data/` out of git; back it up separately.
- The README already tells the user to keep a copy of `data/`. That is a manual instruction, not an automated protection.

### 8.4 Rate-limit and policy handling is approximate

- GGG asks clients to parse `X-Rate-Limit-*` and `Retry-After`. This app does neither; it relies on fixed 2-second spacing and a daily stop. That has worked, but it does not literally follow the documented dynamic protocol.
- The GGG User-Agent format does not match the current documented OAuth example. Confirm whether a public unauthenticated endpoint has an exception.
- The allow-list is a manual snapshot of terms/robots decisions, not a live check. A site can change its policy without the collector noticing. Add a periodic review (for example each league or quarter) to `sources.yaml`; the file already records the check date.
- GGG treats repeated 4xx responses as a reason to restrict access. Normal operation avoids them, but any API path/query change that starts returning 404 would be retried at every run unless the source also returns 401/403/429.

### 8.5 Distribution changes the risk profile

For personal use, the current design is defensible: it stays outside the game process, reads no credentials, never calls the trade API, and uses documented public endpoints. Before sharing, publishing or monetizing it:

- Review GGG's terms and developer policy again. GGG prefers websites over installed tools; this is an installed local tool, and it also reads the game's item-filter setting and writes a filter file on explicit request. That is benign for the owner, but it is a policy question to settle for distribution.
- poe.ninja recommends a backend proxy for desktop clients. A distributed version should probably add one (and cache/rate-limit there) rather than sending every user's traffic direct.
- Add a project licence and preserve third-party notices. NeverSink's filter is MIT-licensed; GGG's art/data are separate and are not redistributed by this repo today.
- Keep the visible GGG disclaimer and do not use GGG logos in a way that implies endorsement.

### 8.6 Other, lower-priority items

- **Future YouTube and Claude steps:** they introduce an API key, quota/policy compliance and possibly a per-use bill. The current design explicitly limits YouTube to new uploads and excludes derived metrics, which is the right starting point. Prefer the channel uploads playlist over `search.list`, keep the key in the Windows user setting rather than `sources.yaml`, and include a quota-error path.
- **Catch-up is unbounded per run:** see §8.1. Add a per-run cap; this also keeps the task under its one-hour Windows limit.
- **Dependency reproducibility:** `pyproject.toml` uses broad lower bounds, has no lockfile, and lists `httpx2` as a dev dependency even though the code uses `httpx`. Not an API-limit risk, but it makes future setups less reproducible and adds an unused package. Pin/update intentionally and remove the unused dependency.
- **Price semantics:** the sources are listing/trade estimates, not guaranteed sale prices. Unique prices can be noisy and the Exalted/Divine conversion can age; the code already keeps the two sources separate and shows timestamps. Don't treat low-volume prices as exact.
- **League configuration is manual:** changing to a new league requires editing the league name and `prices_from` in `sources.yaml`. The code explicitly detects "league has vanished", so this fails loudly rather than silently.
- **Contact setting is an operational dependency:** if `POE2_RADAR_CONTACT` is empty or the task runs under another Windows user, GGG and poe.ninja are refused. It is currently set for this user; earlier runs failed for exactly this reason. Keep that in setup notes.
- **Proxy behavior is implicit:** `httpx.Client` defaults to trusting OS/environment proxy settings (`trust_env=True`), while the plan says the collector never uses proxies. If that is a hard rule, set `trust_env=False`; otherwise document that a system proxy may route requests and change the apparent source IP used for rate limiting.

---

## 9. Current state snapshot (at review time)

Read-only checks on 15 December 2026:

| Check | Result |
|---|---|
| Database | `data/radar.db`, about 106 MB |
| Game versions imported | 1.0.0.4 and 1.0.0.4.3; current is 1.0.0.4.3 |
| Build review | Local check now passes: all 95 claims match 1.0.0.4.3 |
| Exchange history | 118 hours, 123,639 trade rows; data is current through the stored 15:00 local hour |
| Unique snapshots | 6, one per poe.ninja category |
| Images | 112 files on disk; 137 wanted; 25 missing |
| Contact setting | Present (value not reproduced here) |
| API keys / secrets | None found in code or config; no `.env` file |
| Automatic schedule | The 16:17 check started the first run of the day. It completed OK, added 2 exchange hours, matched all 95 build claims, and reported 25 unavailable pictures. The next slot is due at 22:17:50. |
| Version control | Not a git repository |
| Tests | 153 passed after the automatic-schedule change; the network is mocked |

No API rate-limit failure (401/403/429) appears in the current fetch log. The only non-success responses are RePoE 404s for pictures.

---

## 10. Recommended order of work

1. **Make GGG catch-up gap-tolerant and bounded.** Don't let one missing/unavailable hour block later hours; record accepted gaps and cap per-run requests.
2. **Back up `data/` now, and put code under version control.** The database and unique-price history are not reproducible.
3. **Stop retrying the 25 known-missing images.** Cache misses or use a fallback.
4. **Harden the HTTP layer for the documented limits.** Parse GGG's rate-limit headers and `Retry-After`; keep the global spacing and daily stop. Confirm the correct GGG User-Agent form for a public client.
5. **Set a policy-review reminder.** Re-check `sources.yaml` verdicts and vendor terms each league/quarter, especially before changing what is automatic.
6. **Decide the distribution plan before adding more sources.** If this becomes multi-user, add a backend proxy for poe.ninja, review GGG's installed-tool terms, settle art/filter licensing, and add a project licence.
7. **Design Step 9 around quota and retention from the start.** Use uploads playlists rather than search where possible, budget quota per run, handle `quotaExceeded`, keep keys out of project files, and do not derive ranking/velocity metrics without the required YouTube permission.
8. **Housekeeping:** pin dependencies and remove the unused `httpx2` dev dependency.

---

## References

Local evidence:

- [`sources.yaml`](sources.yaml) — source whitelist, contact setting and stated per-source limits
- [`radar/collector.py`](radar/collector.py) — HTTP gateway, rate spacing, caching, source stops
- [`radar/sources.py`](radar/sources.py) — allow-list and User-Agent/contact logic
- [`radar/scheduler.py`](radar/scheduler.py) — due-slot rule for the automatic schedule
- [`SCHEDULING.md`](SCHEDULING.md) — full automatic-schedule design and operation
- [`RELIABILITY_FIXES.md`](RELIABILITY_FIXES.md) — follow-up fixes for the five highest risks
- [`radar/jobs.py`](radar/jobs.py) — job order and failure isolation
- [`radar/prices.py`](radar/prices.py) — exchange catch-up and unique snapshots
- [`radar/art.py`](radar/art.py) — picture discovery and download/retry behavior
- [`radar/neversink.py`](radar/neversink.py) — daily filter fetch and conditional request logic
- [`radar/web.py`](radar/web.py) — local read-only endpoints
- [`schedule.ps1`](schedule.ps1) — Windows task that checks the schedule
- [`MVP_PLAN.md`](MVP_PLAN.md) — design rationale and planned YouTube/AI steps

Vendor documentation reviewed on 15 December 2026:

- [GGG Developer Docs — API policies, guidelines and dynamic rate limits](https://www.pathofexile.com/developer/docs/index#ratelimits)
- [GGG API Reference — Currency Exchange](https://www.pathofexile.com/developer/docs/reference#currencyexchange)
- [GGG Terms of Use — personal licence, restrictions and Website APIs](https://www.pathofexile.com/legal/terms-of-use-and-privacy-policy)
- [poe.ninja API Reference](https://poe.ninja/docs/api)
- [YouTube Data API — quota calculator](https://developers.google.com/youtube/data/determine_quota_cost)
- [YouTube Data API — quota and compliance audits](https://developers.google.com/youtube/data/guides/quota_and_compliance_audits)
- [YouTube API Services — Developer Policies](https://developers.google.com/youtube/terms/developer-policies)
- [YouTube — additional policies for derived metrics and data storage](https://developers.google.com/youtube/terms/derived-metrics-policy)
- [RePoE PoE2 data mirror](https://repoe-fork.github.io/poe2/)
- [NeverSink PoE2 filter repository](https://github.com/NeverSinkDev/NeverSink-Filter-for-PoE2)
