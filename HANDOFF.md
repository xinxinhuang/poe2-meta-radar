# Handoff: POE2 Meta Radar

Written 15 December 2026, 14:45 local time; Step 7 added shortly after; the automatic schedule was changed later that day. Read this first, then [MVP_PLAN.md](MVP_PLAN.md) for the reasoning and [README.md](README.md) for the commands.

## What this is

A personal Path of Exile 2 app that runs on the user's PC. It turns how one build works (Duelist, Master at Arms, Eviscerate / Engage) into a list of drops worth picking up, with the reason and source for each. Facts come first and opinions later.

**Next:** [BUILDS_PLAN.md](BUILDS_PLAN.md), the plan of 16 December for any build instead of only Eviscerate. A0 (MetaRoad removed), L (the published list, read once a day and kept as our own record), A (any build fits), B (a basic page for any build), C (the front page) and D (Find more) are done. E1 (a draft by AI, written in a Claude Code chat) is built, with one of three drafts written; see "Drafts by AI" below. E2 (a paid button) needs the user's own yes, and only if E1 passes. `radar/catalog.py` decides which build a character plays, from the game's ids; `radar/published.py` keeps the list. `radar/overview.py` makes the front page from that list and the characters here, and prepares no build. Its rules: creators count once, two or more are needed for the top 3 or New, everyone level with third place is shown, and "New this week" becomes "Rising" by itself once 14 days are on record. `/` is the front page, `/?in=Warrior1` one ascendancy, `/?build=Warrior1-SunderPlayer` one build. `radar/basic.py` makes the page of a build without a file, and `radar/wording.py` finds the game's sentence for a passive's effect. Who counts as another player of a build (within 15 levels or both 85+, this league) and how many it takes for advice (3) are in `radar/character.py` under "Who counts"; a build with a file keeps its older rule. `radar/versions.py` loads a creator's character when the user presses Load on a build: their build page, then the code its Copy button gives, both through the collector with `pressed=True`, which is the only way `on_press` in `sources.yaml` opens. Codes are kept in `data/raw/poebuilds_cc/builds`, an empty file meaning the page had none that day. Characters loaded this way have `Side.creators`: they come after the user's own and are never taken for theirs. The user said yes on 16 December to reading poebuilds.cc's list page once a day, and to those two requests for each press; nothing else on the site.

## Where it stands

Steps 0 to 6 of the plan are done. **Step 7, the mini filter, is built and its file is in the game folder, but nobody has loaded it in the game yet.** That test is the user's to do.

Checked when this was written:

| Check | Result |
|---|---|
| Tests | 303 passed (16 December, after step E1 of BUILDS_PLAN.md) |
| Build record | All 130 claims match game version 1.0.0.4.3 |
| Exchange prices | 94 hours with trades, newest 15 Dec 13:00, none missing |
| Scheduled run | The 14:00 run succeeded. The old fixed 08:00/14:00/20:00 schedule has since been replaced by the first-check-then-every-6-hours rule. |

Added after the plan's Step 6, all at the user's request:

- **Prices page:** trend charts since league launch.
- **Own filter:** comparisons use the FilterBlade filter selected in the user's game.
- **Map page:** game pictures joined as a knowledge map. Click a picture to open its card; click outside to close it.
- **Ascendancy section on the map:** pick Master at Arms, Titan or Knight. One card per point, in the order to take them, with our pick and how many of the published guides take it; everything else is behind a click. Ascendancy points carry a gold label and passive points a neutral one. Key words are marked yellow inside the sentence (`highlights` in the build file, checked to be in `gives`), on the cards, the map options and the routes. The survey found 12 of 13 Eviscerate builds on Master at Arms, 1 on Titan and 0 on Knight. Counts are read by hand from poebuilds.cc and the linked guides; no automatic source provides them.
- **Data sources "?"** beside the title: what each figure is, whose it is (content creators, ladder players, game files or prices), how many, and when. Built by `view.data_sources`.
- **Warcry swap route:** why people carry Amor Mandragora. The user saw it on many of poe.ninja's top Master at Arms characters. It gives Skill Speed after a Ferocious Roar; whether that stays after a weapon swap is untested on a Duelist.
- **Search box** on the map, and **trade site links** for items, gems and modifiers.
- **Two Greentusks route:** one setup that joins options from several steps.
- **Level dials:** "Your level" and "Look ahead", which limit lists, pictures and trade searches.

The user confirmed in Chrome that trade links open filled in, including the level limit.

## Reliability fixes, later on 15 December

- A GGG exchange hour that answers 404/410 is recorded in `exchange_gaps` and skipped; newer hours are still fetched. `radar status` shows unavailable hours.
- Missing art paths are remembered in `art_missing` for the current game version and are not requested again until it changes. The 25 ascendancy icons RePoE lacks, and the ascendancy class illustrations, are fetched once from PoE2DB's image CDN (`poe2db_images` in `sources.yaml`).
- `radar backup` makes a consistent SQLite copy in `OneDrive\POE2 Meta Radar Backups`; scheduled collections make the day's copy after the first due run. `POE2_RADAR_BACKUP` overrides the folder. The code is now a Git repository.
- GGG rate-limit headers affect request spacing, and a 429 stop records any `Retry-After` value.
- **The five follow-up items** are detailed in [RELIABILITY_FIXES.md](RELIABILITY_FIXES.md). At that point the full suite passed with 161 tests.
- **Weapon DPS & performance optimizations** (7×–11.6× faster `/api/compare`, 3×–4.5× faster `/api/build`, GZip compression, `start.bat` launcher, and exact PoE2 weapon DPS display/search baselines) are documented in [PERFORMANCE_OPTIMIZATIONS.md](PERFORMANCE_OPTIMIZATIONS.md) (231 tests passing).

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
| `radar/facts.py`, `radar/art.py` | Import game data and pictures (RePoE, with a PoE2DB image fallback) |
| `radar/prices.py` | Exchange and unique prices. The two sources are never blended. |
| `radar/finder.py` | Finds bases, modifiers and uniques that match what the build wants |
| `radar/neversink.py` | Runs a loot filter's rules on an item, and finds the user's own filter |
| `radar/minifilter.py` | Turns the build's `filter` rules into a copy of the user's filter |
| `radar/levels.py` | Best base at a level, and whether the next one is worth the wait |
| `radar/trade.py` | Builds trade site links, and works out the site's number for each modifier |
| `radar/view.py` | Prepares everything the Map and Items pages show |
| `radar/modifiers.py` | Reads an item's lines back into modifiers: prefix or suffix, tier, source, how hard to get |
| `radar/gear.py` | The Gear tab: a row for each modifier across characters, and the search for a planned item |
| `radar/character.py` | Reads characters from Path of Building codes, keeps them, and compares one with many |
| `radar/packet.py`, `radar/drafts.py` | What an AI may read about a build, and the checks, storage and marks of what it wrote |
| `radar/web.py` | Local server. `/api/build` and `/api/drop` take `mine` (level) and `ahead`. |
| `radar/app.js`, `style.css` | Shared by the build and Items pages, including the level dials |
| `radar/builds.html`, `map.html`, `items.html`, `trends.html`, `me.html` | The front page, one build, and the Items, Prices and Characters pages |
| `radar/jobs.py`, `radar/scheduler.py`, `schedule.ps1` | The scheduled run, the due-slot rule and the Windows task that checks it |

## Drafts by AI

When the user asks to analyse a build ("analyse Sunder on Titan"), it needs at least one loaded character that plays it. Loading is the user's press, not Claude's. Then:

1. `radar packet sunder titan` writes `data/drafts/<address>.packet.md`. Read it whole. It holds the rules and the format.
2. Write the YAML from that file alone: no web, no other knowledge of the game, not the Eviscerate file. Keep it in the scratchpad.
3. `radar draft <address> <file>` lists the faults. Correct them once. Then reread every claim against all the lines of the things it quotes, because the checks cannot see a line that says otherwise.
4. `radar draft <address> <file> --keep --by "Claude Opus 5.5"` drops what still fails and shows the rest on the build's page.

- **The measure:** 10 claims of each of three builds (Sunder on Master at Arms, Sunder on Titan, Shadow Assault on Assassin), marked by the user on the page. It passes at 27 of 30. Claude never marks its own claims.
- **Marks are the user's work.** `--keep` refuses to write over a draft that has marks unless `--replace` is added; ask first. They are in the draft's own file in `data/drafts`, which is not in Git or in the backup.
- **Players are numbers** in the packet and the draft. The page puts the names in when it is shown.
- **Quotes are looked up again on every view,** so after a patch the cards say which wording changed, and the page says what else did.
- Changing `RULES`, `ADVICE` or `FORMAT` in `radar/packet.py` makes every kept draft say that the rules have changed.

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
- **Git covers the code, not the data.** `data/` (146 MB) holds unique price history that cannot be downloaded again.

## Step 7, the mini filter: built, waiting for the game test

`python -m radar filter eviscerate --mine 65` writes `Radar Eviscerate.filter` into the game folder: 10 green rules, then the user's own filter byte for byte. It is done when it loads in the game without errors and highlights a test drop.

- **Rules** are under `filter` in `builds/eviscerate.yaml`. They pick bases by unique, built-in modifier or strength, so a patch or a new level changes the lists by itself. Bases above the user's reach are left out, except for uniques.
- **Level** is kept in the copy's header, so making it again needs no arguments. It does not follow the level dial on the pages.
- **Comparing:** `neversink.chosen()` recognises a copy of ours by its first line and reads the original instead. If the original has changed since, the filter's label says so.
- **Safety:** the command never replaces a file it did not make.
- **Not verified:** the exact `item_filter` value the game saves for a local filter. With and without `.filter` both work.
- **If the game reports an unknown base,** the name came from RePoE. About 45 sword, shield and glove bases never appear in NeverSink's filter, so those names are the first to suspect.
- **Trade-off:** our rules come first, so an exceptional drop of one of these bases shows in our green instead of FilterBlade's colour.

## The passive tree

Built 15 December. It sits under the ascendancy section on the Map page.

- **Drawn by us, not a picture.** `facts` stores every passive's position and every line from RePoE in `passive_nodes` and `passive_links`; `/api/tree` sends them and `drawTree` in `map.html` draws them. Gold is for points every weapon uses; sets 1, 2 and 3 are red, green and blue.
- **Whose trees:** CyclonDefinitiv (level 89, shown first) and FGKorbyn21 (level 83, a Fire version). Their exact passives and weapon sets came from the build code on their poebuilds.cc pages, read once by hand. They are lists of game numbers under `passives > trees` in the build file. FGKorbyn21's newer page has the same tree.
- **14 key passives** under `passives > nodes`. Which weapon set each belongs to, and how many points in it is, is worked out from the trees, never typed in.
- **Amulet:** the build file can name a notable to instil (`passives > amulet`), but no build uses it now. The one it had came from MetaRoad, which was removed on 16 December because its terms forbid reusing its data. What other characters instil still shows on the Characters page.
- **After a patch,** `radar build` says if a tree uses a passive that is gone.
- **Still open:** what top players take. poe.ninja's builds API is closed to other apps, so do not collect it. The user may send a screenshot of its passives list, filtered to Master at Arms and Eviscerate. Show it beside the creators, never as one number.

## Characters page

Page `/me`, linked from every page. First built 15 December, changed the same day to keep several characters and compare one with any number of others.

- **Where characters come from:** `chrome-extension/`, one button the user presses on a poe.ninja character page they have open. It reads the Path of Building code the page shows, sends it to this app (`POST /api/characters`) and opens `/me?loaded=<id>`. It has `activeTab`, `scripting` and access to `localhost:8810` only, asks poe.ninja for nothing, and must stay that way: poe.ninja's builds API is closed to other apps, and it showed a bot check to an automated browser. Never let it walk through a list of characters. Pasting a code still works.
- **Why not our own sign-in:** GGG's developer docs say it is "currently unable to process new applications", and every account request needs a registered app. Signing in with Steam would only prove who someone is; the character data is GGG's. Check that page again now and then. The API would return the same things, so only `character.read` needs a second version. **Never** use another app's client id or the user's website cookie to get round this.
- **Keeping them:** `data/characters/<id>.json`, not in Git. The id comes from the name, so loading a name again updates it.
- **Comparing:** `character.compare` takes a list of `Side`s, saved or followed (`builds/characters/`, named by `character` on each tree). The first is the main character. Every list in its answer is in that order, so the page only draws columns. `GET /api/compare?you=<id>&with=<id>&with=<id>`; without a choice it uses the followed characters.
- **What to do next:** resistances under 75% first. Everything else needs more than half of the others to have it. Our own ascendancy path and amulet count only when a followed character is among them.
- **Stacked tree:** colour says whose (gold shared with the main character, blue only others, red only the main one), strength says how many. Notables and keystones carry the count. The main character's tree on its own is drawn by kind of point instead (gold main, red, green and blue for weapon sets 1, 2 and 3). `radar/tree.js` holds the board, zoom and drag for both pages, and its styles are in `style.css`.
- **Skills and gems:** one row for each support gem family, so Close Combat I and II share a row, marked "Same gem" instead of "Same". Gem levels are the gem's own, without gear. "Sort by most matches" reorders the columns for each skill on its own: closest to the main character first, and its gems on top (`sortedSkill`). Exact names only break ties.
- **What was compared last** is remembered in the browser. A character that was just loaded joins the others.
- **Numbers** (damage, effective health, life, armour) are in codes from poe.ninja. The two followed characters' codes have none, so the page says so. Resistances are worked out for them: gear and passives with weapon set 1, less 60% for the campaign. This gave exactly Path of Building's numbers for the characters that have both, apart from what the next line calls "Other effects".
- **Where resistance comes from:** `_resistances` adds up gear lines and passives. What Path of Building counts beyond that is "Other effects", such as a Mageblood's Legacy of Bismuth. Places are ordered by how much they give the others in total.
- **Points** (`POINTS`): damage 35 and survival 30, as a share of the best one compared; resistances 20; level 15. Only a rough guide, and it changes with who is compared. A code without damage or health gets no total, never a guess.
- **The main character is gold** everywhere on the page: a solid name tag (`.you`), a thin outline around its column or row (no tint: the user found it hazy), and its name in gold in sentences (`markMain` runs after each drawing, so new text needs nothing special).
- **Which kind of point to spend:** (added 16 December) every passive suggestion says main, red, green or blue. `character._take` picks the kind most of those who took it used; a tie goes to main. Another kind someone used is offered beside it when it takes the main character fewer points (`cheaper`).
- **Weapon sets are matched by their weapons, never by number** (`_same_sets`): shared uniques first, then weapon class. Erdo keeps the Greentusks in set 3 and the others in set 2. A set without a match counts for no colour and is shown as "Another weapon set".
- **Distance depends on the kind of point** (`_ways`): a point carries on from a main passive or one of its own set, and cannot pass through another set's passive. No passive is in two sets in any of the eight codes read.
- **"Unused" weapon set points:** every set has the same number to spend, so a set that used fewer than the fullest one has the rest free. Checked on the codes: main points plus the fullest set is 132 for all four level 96 characters. How many more a character could still get is not in the code, so the page does not say.
- **The way to a passive:** in "What to do next", `wayTo` walks from the passive to the nearest one the main character has, over the same links `view.points_away` counts, with the same kind of point, so the line always has as many steps as the server says. The small map is drawn by `drawWay`; pressing it draws the same route over the main character's own tree. The line moves with SVG's own animation, and stands still for people who turned motion off.
- **Playing a tree:** `routeOf` in `me.html` finds when each passive is reached, walking from the class's start, and `showMoment(time)` draws that moment, so the slider works both ways. The page opens on the character with the most points beside the main one, as everyone stacked was hard to read.
- **Searches for similar gear:** at 50%, 80% or 100%, at least that share of the item's modifiers, each at least that share as strong (`trade.similar`). 100% asks for the same base; below that, the item class, up to two levels above the main character. Runes, enchantments, built-in modifiers and "reduced" ones are left out.
- **Reading modifiers** (`modifiers.read`): lines of one modifier carry the same mark in Path of Building. Pairs are tried first, then single lines, then a line that two modifiers were added up into (shown with "≈"). Runes and built-in lines are kept apart.
- **How hard to get** (`Mod.hard`): 2 does not roll by itself (essence, desecrated, special), 1 is one of the top two tiers from modifier level 55, 0 is the rest. The game data has neither drop chances nor prices, so this is not a price, and the page must not say it is.
- **Planning an item:** kept in the browser (`meta-radar.compare.plans`), by main character and slot. Three prefixes and three suffixes, one each for charms and flasks. A full side loses the one fewest of the others have. A built-in modifier sets the base; otherwise the item class is searched. `POST /api/plan` makes the link: must-haves in an "and" group, the rest in a "count" group, so that the dial's share of all of them is needed.
- **The Gear tab's card:** one card in the look of the game's tooltip holds everyone's item, a column for each character and a straight row for each modifier (`drawSheet`). The user asked for this twice: first all modifiers on the card instead of a table, then one joined card instead of separate ones, so keep the rows straight. `arrange` gives a modifier that two or more have a row of its own; what only one has shares the rows after it. Prefixes are blue, suffixes teal, here, on the board and in the plan. A unique beside rares fills the whole space of the prefixes and suffixes; uniques among themselves line up.
- **One line for each modifier:** `fitLines` tries smaller letters, then shorter words ("inc.", "Res"), the same for everyone who has that modifier, and only then a second line. The full wording is in the tooltip. `fitCards` cuts the card in even parts when a character would get less than 165px, so nobody needs sideways scrolling.
- **Popular mods** (`drawBoard`) sits above the card: who has each one (one block for each of the others, in card order), the main character's own roll, and the strongest of the others'. On the card the count is on the left and the row is gold, with a clear step down from 5/5 to 4/5. Pointing at a modifier lights it up everywhere (`trace`); pressing its name in the board pins it and dims who lacks it, and Escape lets go. Runes are never gold.
- **Attributes an item needs are left out on purpose.** For a Montante the game data and poe.ninja say 64 Str and 46 Dex, while the user's game shows 154 and 110 (15 December 2026). The level comes from the item itself.
- **"Or" in a plan:** a planned modifier keeps its alternatives in `or` (prefixes with prefixes, suffixes with suffixes, six at most). They take one place and count as one modifier. One of them is always needed, as the site cannot put a choice inside its "count" group: each choice is a "count" group of its own with a minimum of 1 (`trade._any_of`). The user wants the faint "or" to become a menu later, with "count" and "if" as well.
- **Modifier numbers** (`trade_codes` table): the trade site's numbers are a hash of the game's own stat names, so they are worked out from RePoE, not fetched from the site. `stat_translations/stat_descriptions` says which stats share a line. On 15 December 2026 all of them were in the public list of the open-source price checker Exiled Exchange 2, apart from fishing rod modifiers. Keep the rule that only modifiers an item can roll, desecrated ones and essence ones get a number: 9 of the `conquerors` ones and others are unknown to the site, and one unknown number breaks the whole search. A modifier with several lines has a number for each; a line is kept only when a modifier with that line alone settles which is whose. A search has not been opened on the trade site by us.
- **Tested** in Chrome 159; the user has loaded characters with it from poe.ninja. Version 2.0 saved players from the builds list under their account name, as that address is `/character/<account>/<name>`; 2.1 fixes it. The same code loaded again under another name takes the new name. Version 2.2 also sends the address of the page, so the app can link back to it. Addresses outside `https://poe.ninja/poe2/` are dropped.
- **Pictures** of a character are fetched in the background as soon as it is compared, each one once, from the same two sources as before. The page looks again every 8 seconds until they are in. Nothing else is collected outside the schedule.
- **Not in this version:** comparing jewels, or following progress over time.

## Questions only the game can answer

These belong to the Two Greentusks route. The user has been told how to test them:

1. Does one Engage both apply Parried and grant charges, starting from none?
2. Does the enemy stay Parried after swapping to the two-handed sword?

No guide covering this pairing was found. When the user reports back, update the route's `untested` notes in `builds/eviscerate.yaml`.

## Later

Step 8 is opinions from pasted guides, Step 9 a creator watchlist (needs the user's YouTube API key). Step 10 (a second build, Cyclone) is replaced by [BUILDS_PLAN.md](BUILDS_PLAN.md).
