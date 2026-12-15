# Handoff: POE2 Meta Radar

Written 15 December 2026, 14:45 local time; Step 7 added shortly after; the automatic schedule was changed later that day. Read this first, then [MVP_PLAN.md](MVP_PLAN.md) for the reasoning and [README.md](README.md) for the commands.

## What this is

A personal Path of Exile 2 app that runs on the user's PC. It turns how one build works (Duelist, Master at Arms, Eviscerate / Engage) into a list of drops worth picking up, with the reason and source for each. Facts come first and opinions later.

## Where it stands

Steps 0 to 6 of the plan are done. **Step 7, the mini filter, is built and its file is in the game folder, but nobody has loaded it in the game yet.** That test is the user's to do.

Checked when this was written:

| Check | Result |
|---|---|
| Tests | 147 passed (after Step 7) |
| Build record | All 60 claims match game version 1.0.0.4.3 |
| Exchange prices | 94 hours with trades, newest 15 Dec 13:00, none missing |
| Scheduled run | The 14:00 run succeeded. The old fixed 08:00/14:00/20:00 schedule has since been replaced by the first-check-then-every-6-hours rule. |

Added after the plan's Step 6, all at the user's request:

- **Prices page:** trend charts since league launch.
- **Own filter:** comparisons use the FilterBlade filter selected in the user's game.
- **Map page:** game pictures joined as a knowledge map. Click a picture to open its card; click outside to close it.
- **Search box** on the map, and **trade site links** for items, gems and modifiers.
- **Two Greentusks route:** one setup that joins options from several steps.
- **Level dials:** "Your level" and "Look ahead", which limit lists, pictures and trade searches.

The user confirmed in Chrome that trade links open filled in, including the level limit.

## Reliability fixes, later on 15 December

- A GGG exchange hour that answers 404/410 is recorded in `exchange_gaps` and skipped; newer hours are still fetched. `radar status` shows unavailable hours.
- Missing art paths are remembered in `art_missing` for the current game version, so the 25 unavailable pictures are reported but not requested again until the version changes.
- `radar backup` makes a consistent SQLite copy in `OneDrive\POE2 Meta Radar Backups`; scheduled collections make the day's copy after the first due run. `POE2_RADAR_BACKUP` overrides the folder. The code is now a Git repository.
- GGG rate-limit headers affect request spacing, and a 429 stop records any `Retry-After` value.
- The five follow-up items are detailed in [RELIABILITY_FIXES.md](RELIABILITY_FIXES.md). The full suite passed with 161 tests.

## What the user asked for

- **Collection runs at most three times a day**, so sites are not hit often. The first run of the day starts once six hours have passed since the previous run; then one is due six hours after that first start, at most three slots. A slot missed while the PC is off is skipped. The Windows task itself checks at logon and every 15 minutes while the user is logged in.
- **Going step by step:** the user has said yes to each step before it began.
- **Details on demand:** they disliked a story panel that was always open, then found "?" buttons one click too many. Clicking the picture itself is what they settled on.
- **Level:** results a level or two above theirs are welcome, because they will get there soon. They gave level 65 as their current level.
- **Filter:** they play with their own FilterBlade filter, not NeverSink's public one. It was Semi-Strict; by Step 7 the game had "DuelistYX" (3-STRICT) selected.
- **Browser:** they use Chrome at http://localhost:8810.

## Limits already in place

- **Sources:** [sources.yaml](sources.yaml) marks each site automatic, manual or blocked, and `Collector.fetch` refuses anything not automatic. The collector waits 2 seconds between requests and stops for the day on 401, 403 or 429.
- **Trade site:** it is manual, because GGG does not allow use of its undocumented APIs. The app only builds links and a person clicks them. In the built-in browser the site shows a human check, which was not attempted.
- **Contact address:** the user chose one for the collector. It is in the Windows user setting `POE2_RADAR_CONTACT`, goes only to poe.ninja and GGG, and is kept out of project files.
- **Game folder:** the app reads the selected filter and the `item_filter` line of the game settings. It writes one file there, `Radar <build>.filter`, and only when the `filter` command is run. The user was told it never logs in and never changes their filter. The same folder holds a login credentials file, which was not opened.
- **Pictures:** they are GGG's art, for this PC only. Each is fetched once.

## How the code fits together

| File | Job |
|---|---|
| `builds/eviscerate.yaml` | The build: jobs, options, evidence, routes, trade modifier codes. Its header explains every field. |
| `radar/builds.py` | Loads the build and checks each quote against the game's wording |
| `radar/facts.py`, `radar/art.py` | Import game data and pictures |
| `radar/prices.py` | Exchange and unique prices. The two sources are never blended. |
| `radar/finder.py` | Finds bases, modifiers and uniques that match what the build wants |
| `radar/neversink.py` | Runs a loot filter's rules on an item, and finds the user's own filter |
| `radar/minifilter.py` | Turns the build's `filter` rules into a copy of the user's filter |
| `radar/levels.py` | Best base at a level, and whether the next one is worth the wait |
| `radar/trade.py` | Builds trade site links |
| `radar/view.py` | Prepares everything the Map and Items pages show |
| `radar/web.py` | Local server. `/api/build` and `/api/drop` take `mine` (level) and `ahead`. |
| `radar/app.js`, `style.css` | Shared by the Map and Items pages, including the level dials |
| `radar/map.html`, `items.html`, `trends.html` | The three pages |
| `radar/jobs.py`, `radar/scheduler.py`, `schedule.ps1` | The scheduled run, the due-slot rule and the Windows task that checks it |

## Things that are easy to trip over

- **Restart after Python changes.** HTML, CSS and JS only need a refresh. The server may already be running on port 8810; the start command says so if it is.
- **Preview entry:** `poe2-meta-radar` in `D:\Claude Code\.claude\launch.json`, one folder above the project.
- **Two meanings of level.** `drop_level` is where a base starts dropping. `required` is the character level needed to use it. They differ on 76 bases.
- **"Max" is level 80**, the highest requirement of any base in the game data. The user guessed 81.
- **Repeated base names:** Ornate Buckler exists at levels 54 and 65. `view._base` picks the right one for the player's level.
- **Level advice compares plain base damage or defence only.** It ignores critical chance and modifiers.
- **Not limited by the user's level:** support gem searches, the modifier tiers shown, and filter verdicts (judged at item level 82).
- **White, magic and rare items have no automatic price.**
- **After a patch,** the run log says `REVIEW`. Reread the build, then set `reviewed_for` in its file.
- **No git repository.** Nothing here is under version control. `data/` (146 MB) holds unique price history that cannot be downloaded again.

## Step 7, the mini filter: built, waiting for the game test

`python -m radar filter eviscerate --mine 65` writes `Radar Eviscerate.filter` into the game folder: 10 green rules, then the user's own filter byte for byte. It is done when it loads in the game without errors and highlights a test drop.

- **Rules** are under `filter` in `builds/eviscerate.yaml`. They pick bases by unique, built-in modifier or strength, so a patch or a new level changes the lists by itself. Bases above the user's reach are left out, except for uniques.
- **Level** is kept in the copy's header, so making it again needs no arguments. It does not follow the level dial on the pages.
- **Comparing:** `neversink.chosen()` recognises a copy of ours by its first line and reads the original instead. If the original has changed since, the filter's label says so.
- **Safety:** the command never replaces a file it did not make.
- **Not verified:** the exact `item_filter` value the game saves for a local filter. With and without `.filter` both work.
- **If the game reports an unknown base,** the name came from RePoE. About 45 sword, shield and glove bases never appear in NeverSink's filter, so those names are the first to suspect.
- **Trade-off:** our rules come first, so an exceptional drop of one of these bases shows in our green instead of FilterBlade's colour.

## Questions only the game can answer

These belong to the Two Greentusks route. The user has been told how to test them:

1. Does one Engage both apply Parried and grant charges, starting from none?
2. Does the enemy stay Parried after swapping to the two-handed sword?

No guide covering this pairing was found. When the user reports back, update the route's `untested` notes in `builds/eviscerate.yaml`.

## Later

Step 8 is opinions from pasted guides, Step 9 a creator watchlist (needs the user's YouTube API key), and Step 10 a second build, Cyclone.
