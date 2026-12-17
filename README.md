# POE2 Meta Radar

Turns how a Path of Exile 2 build works into a list of drops worth picking up, with the reason for each.
The plan is in [MVP_PLAN.md](MVP_PLAN.md). The sites it may contact are in [sources.yaml](sources.yaml).

Run these from this folder:

| Command | What it does |
|---|---|
| `.venv\Scripts\python -m radar sources` | Shows which sources are automatic, manual or blocked |
| `.venv\Scripts\python -m radar update-facts` | Imports game data when there is a new version |
| `.venv\Scripts\python -m radar base "Khanda"` | Shows a base's built-in modifiers and top tiers. Part of a name also works. |
| `.venv\Scripts\python -m radar build eviscerate` | Shows how the build works, with conditions and sources, and checks every source |
| `.venv\Scripts\python -m radar find eviscerate` | Searches all items for what the build needs, with reasons, and shows what your loot filter does with each. Add `--all` to list every base. |
| `.venv\Scripts\python -m radar drop "Balanced Longsword" --level 82` | An item dropped: shows what it is good for at that item level |
| `.venv\Scripts\python -m radar filter eviscerate --mine 65` | Copies your loot filter and puts this build's rules on top, for your level. Run it again without `--mine` to keep the level. |
| `.venv\Scripts\python -m radar run` | Collects game data, prices and the NeverSink filter now |
| `.venv\Scripts\python -m radar status` | Shows recent runs and any gaps in the price history |
| `.venv\Scripts\python -m radar backup` | Makes today's snapshot of the database |
| `.venv\Scripts\python -m radar alerts` | Checks the prices already held for anything about to move, without asking any site |
| `.venv\Scripts\python -m radar price "Divine Orb"` | Shows the latest price, its source and its time |
| `.venv\Scripts\python -m radar packet sunder titan` | Writes down everything an AI may read to explain a build that your characters play, without their names |
| `.venv\Scripts\python -m radar draft <address> <file>` | Checks a page that an AI wrote from that packet. Add `--keep` to drop what fails and show the rest on the build's page |
| `.venv\Scripts\python -m radar web` | Opens http://localhost:8810 with six pages: Builds (the builds of your saved characters, then for any class or ascendancy the three that most creators published, the new ones and the rest, with a search. It counts videos on poebuilds.cc, so what is published and not what is played. Open one to see what we know: only who published it, with a Load button for each creator whose character can be read from poebuilds.cc, a basic page of what the characters you loaded use and share, without AI or advice, a draft by AI that says what was checked and asks you to mark ten of its claims, or a full page. On a full page: pick an ascendancy for its path, key stats and most-used points, click any picture for details, with a search box and trade site links), Items (check a drop, browse what the build wants), Prices (what rises or falls fastest over 24 hours and since league start, and a chart for any item), Alerts (uniques that may be about to rise or fall, with how often each sign was right in earlier leagues and a scorecard of its own calls), Characters (your characters beside others), and Snapshots (manual captures of a poe.ninja builds table, with popular main skills, DPS distributions, common keystones and every captured row). Set your level on a full build page or on Items, and lists and trade searches only show what you can use. Ctrl+C stops it. |
| `.venv\Scripts\python -m pytest` | Runs the tests |

## Scheduled runs

`schedule.ps1` creates a Windows task, "POE2 Meta Radar", that checks at logon and every 15 minutes while you are logged in. The first run of each local day starts on the first check at least 6 hours after the previous run. Further slots are 6 hours after that day's first start, up to 3 slots a day. If the PC is off for a slot, that slot is skipped and is not made up later; the next check moves on to the next slot. The task only checks the schedule each time; it does not start a collection unless a slot is due. Run `schedule.ps1 -Remove` to delete the task. Each actual run is recorded in `data/run.log`.

Those rules are in the `schedule` section of `sources.yaml` (`hours_between_runs`, `max_runs_per_day` and `grace_minutes`). The 15-minute check interval is in `schedule.ps1`.

Days are local calendar days. If the PC is left on past midnight, the next day's first run still waits for the six-hour gap after the previous night's last run.

See [SCHEDULING.md](SCHEDULING.md) for the full timing rules, Task Scheduler setup, configuration and troubleshooting.

poe.ninja and GGG ask for a contact, so prices need the Windows user setting `POE2_RADAR_CONTACT`. The contact is sent only to those two. Do not write it in any project file.

## Backups and version control

After an automatic collection, the app makes today's backup of `data/radar.db` if it does not exist yet. The backup uses SQLite's online backup API, so it is a consistent copy, and the newest 14 daily copies are kept. By default they go to `OneDrive\POE2 Meta Radar Backups`. Set the Windows user setting `POE2_RADAR_BACKUP` to a different folder to override that. The manual command `.venv\Scripts\python -m radar backup` makes or replaces today's copy.

The database holds the price history that cannot be downloaded again. Files under `data/raw` and `data/art` can be fetched again, so they are not copied. The code and build records are under Git; `data/` and `.venv/` are ignored.

## Loot filter comparison

`find` and `drop` compare with the filter selected in your game, such as one synced from FilterBlade. They read the game's own copy and never change it. With the mini filter selected, they still compare with the filter it was copied from. If none is selected, they use NeverSink's public filter, which the scheduled run downloads once a day.

## Mini filter

`filter` writes `Radar Eviscerate.filter` next to the game's other filters. Choose it in the game's Options. Drops for this build show in green, and your own rules decide everything else. Your own filter is never changed.

The copy does not receive FilterBlade updates. Run the command again when your level or your filter changes, then reload it in the game. To copy a different filter, select that one in the game first.

## Characters

Set up the Chrome button once: sign in, open **Account**, press **Download Chrome extension**, unzip that file, then open `chrome://extensions`, turn on Developer mode, press Load unpacked and choose the unzipped folder. The zip carries a private token for your account. On an unshared local copy, choosing the `chrome-extension` folder from this project also works. Pin "PoE2 pages to Meta Radar" from the puzzle menu. After replacing an older copy, press Reload on its card in `chrome://extensions` (version 2.5).

After that: open any character on poe.ninja, yours or another player's, and press the gold arrow. The app saves it and opens http://localhost:8810/me. The app must be running. Pressing it again on the same character updates that one. A Path of Building code can also be pasted on the page.

Choose a main character, then press as many others as you like to put them beside it. There are four tabs:

Saved characters have a small **×** at the end of their chip (and beside the main-character picker) for quick deletion with no warning. A small external-link icon just before the × opens that character's original page: the poe.ninja profile for your saved characters, or the creator's page for followed creator characters. The **Undo** and **Redo** controls sit just under the character picker card. After a delete, **Undo** lights up; **Redo** lights up after an undo, and both stay muted when there is nothing to reverse. `Ctrl+Z` / `Ctrl+Y` work too. Deleted characters are kept in the account's private `.trash` folder and `/api/characters/{id}/restore` brings them back.

- **Overview:** points for everyone, so you see at a glance who to study; what to do next, with a small moving map from your tree to each passive (press it to see it on the big tree); where the others get each resistance; and the numbers side by side. With several others, a suggestion needs more than half of them to agree.
- **Passive tree:** pick a character and press Play to watch that tree grow, with a ring where it leaves your path. "Stack everyone" puts every tree on top of each other. Gold is shared with your main character, blue is what others have without it, red is only theirs; brighter and thicker means more of them took it, and the number is how many.
- **Skills and gems:** each support gem has its own row, so the same gem lines up across the characters.
- **Gear:** pick a slot to see everyone's item on one card, drawn like the game's own tooltip, with a straight row for each modifier. The item's picture and sockets sit at the top of each column, under the item's name, for every slot. Prefixes are blue and suffixes teal. "Popular mods" above them shows how many of the others have each one, your own roll and the best of theirs. Press a name there to light it up on the card; Escape lets go. A gold row means many of the others have that modifier, and the brighter it is, the more. Purple is harder to get: a high tier, or one that needs an essence or desecration. The app has no prices, so "Prices" opens the trade site.
  - "Find similar" searches for something like an item. Choose 50%, 80% or 100% at the top.
  - Drag a modifier onto your own item (or click it) to plan a better one. It takes the place of a prefix or suffix, and "Find this" searches for the result. ★ marks a must-have.
  - When the compared items are uniques, the lines the trade site recognises are draggable too. They appear in the plan under "Other modifiers", outside the prefix and suffix places, so a unique can seed a rare-item search; ★ forces one to stay in when the DPS or defence baseline would otherwise cover it.
  - Drop a modifier on one that is already in the plan (or click "+ or") when either of them will do. The search then needs one of the two.

Saved characters also appear on the passive tree of their build's page. A build is a main skill on an ascendancy; suggestions come only from characters that play the same one as yours. For a build without a page of its own it takes three others, in this league and within 15 levels of yours (or both 85 or higher); with one or two you see the differences. If Path of Building names the wrong main skill, pick the right one on the Characters page.

Characters are kept in `data/characters` on a single-PC copy. On a shared copy the host's stay there and each registered account's are kept under `data/users/<id>/characters`. GGG is not taking new apps for its own sign-in at the moment, which is why the app cannot fetch your character itself.

## Sharing with friends

Run `share.bat` (or `powershell -File share.ps1 -Port 8811`). It starts a password-protected copy of the app, checks that it is gated, prints an owner password, and opens a Cloudflare quick tunnel. On the host PC, `start.bat` still opens your local copy on http://localhost:8810.

Send friends the tunnel link, never the owner password. On the sign-in page they choose **Create an account** and pick their own username and password; they are then signed in to their own empty collection. Each account has its own characters, build profiles, snapshots, AI-draft marks and Chrome-extension token under `data/users/<id>/`. Only the build guides, game data, prices and published builds are shared. The original files in `data/characters`, `data/profiles.json`, `data/snapshots` and `data/drafts` stay with the host's owner account. The Account button at the bottom of the left rail shows who is signed in, lets them download an extension zip preconfigured for their account, and signs out.

`share.ps1` generates a new random owner password each run. If you shared an older password, do not reuse it: restart the sharing script so friends cannot sign in as the owner. The host signs in with the username left blank and that new owner password. There is no email address or password reset in this version.

Outside a direct visit on the host's own localhost, the app never falls back to the owner account: a visitor at a tunnel, proxy or public URL must sign in or register, even if `POE2_RADAR_PASSWORD` was not set. For a permanent public deployment, set that variable to a strong private owner password, keep `data/` on persistent storage, run one server process, and terminate HTTPS in front of it.

Removing a build profile on the Builds page also removes the saved characters playing that build and stops its followed creator characters appearing on the Characters page; the confirmation names how many saved characters go with it.

## Layout and profiles

The default page is **Price trends** at http://localhost:8810/prices; opening `/` goes there. The bare `/` URL still opens a build map when it has `?build=<address>`, and the Builds overview lives at `/builds`.

Every app page shares a slim dark rail on the left (a horizontal strip on phones), built by `radar/shell.js` and `radar/shell.css` with a small `/api/nav` answer. Prices, Builds, Characters, Items, Alerts, Snapshots and Account are icon links; the old text navigation at the top of each page is gone. The large circle at the top is the active build profile (the small circles below are the others; clicking one switches to it). The **+** button reveals a new empty circle labelled **New profile**, which opens the class → ascendancy → skill wizard at `/builds?new=1`. With no profiles yet the large circle shows a grey **?** and opens the same wizard. The old **M** mark is gone, since Prices is already in the rail.

The class step is now a grid of ten large base-class portrait tiles (`radar/portraits/`, the game's class faces) showing just the class name. Hovering or focusing a tile gently lifts and zooms it, zooms the face, and slides its whole card over with large full-height ascendancy portraits and names; clicking one goes straight to the skill step. Clicking the tile itself still opens the separate ascendancy step. The gradient on each face runs from the top down so the class name stays legible. The wizard card backdrop is gone. A viewport-wide canvas dot field (`/wizard-bg.js`, loaded on every page including Account, login and registration) is the global background: it sits behind the header, content and footer, drifts diagonally right/down at 45° very slowly, and subtly waves around the moving cursor everywhere. Choosing an ascendancy sends a small ripple through the dots; saving the final build sends larger multi-ring waves, fades the wizard out, and brings the new build page in with a short rise-and-fade transition.

The Characters page no longer greets a new account with a long paragraph. Clicking **Add a character** opens a three-step illustrated setup guide: download the account's extension zip, load it in Chrome (open `chrome://extensions`, turn on Developer mode, Load unpacked, choose the unzipped folder), then save a character from poe.ninja with the gold arrow. The small browser mock animates the Developer-mode switch, Load unpacked button and arrow; a Path of Building code can still be pasted in the fallback drawer. Existing characters stay on the page below it.

## Builds-table snapshots

Open a Path of Exile 2 builds list on poe.ninja, such as a class-filtered view of Conquerors of Wraeclast, and wait for its table to render. Press the same gold arrow button: on a builds list it now captures every rendered row instead of looking for a character. It sends only to the app on this PC and opens http://localhost:8810/snapshots.

Each snapshot keeps the league and filters, the page's reported character count, the displayed columns, and every original cell, image path and link. The useful fields are named for you: character and link, level, Life, ES, EHP, displayed DPS, the main skill read from the icon beside DPS, and keystones. The Snapshots page shows how many rows were captured against the count reported above the table, ranks main skills, plots displayed DPS by skill (each build a dot, the middle 50% a band, median a gold tick), lists common keystones, and shows a filterable builds table. The raw snapshot is kept at `data/snapshots/<id>.json` on this PC.

One press is one manual capture of the rows currently rendered, not the whole ladder: on 16 December 2026 the Master at Arms table reported 26,722 characters and rendered 100 rows. The page says this on every snapshot. DPS is also rounded by poe.ninja for display (`45k`, `1.4M`), so medians and ranges come from those displayed values, not exact character exports. It is the skill beside DPS, not the character's complete set of linked gems. The extension makes no requests to poe.ninja and reads nothing until pressed.

## Build records

Each file in `builds/` describes one build as jobs, with several ways to do each job. Every option must give its conditions and quote the game's own words. Edit the file, then run `radar build <name>` to check it.

The map is drawn from each job's `uses` and `makes`, which name entries under `states`. `story` is the text told for that step, and `pictures` says what to show. `trade` on an option searches the trade site for a modifier instead of the pictured item. `routes` join options from several jobs into one setup and say what it costs.

`passives` adds the passive tree: `nodes` are the keystones and notables worth heading for, `amulet` is the one to instill, and `trees` are the passives published characters took, as the game's own numbers, with a list for each weapon set.

`survey` and `ascendancies` add the ascendancy picker. The survey is the hand-counted list of published builds; each ascendancy gives its `points` in the order to take them, the small passives each one costs through `through`, the choices at `pick`, the words of `gives` to mark in yellow under `highlights` (they must match it exactly; options and routes take them too), and the published `guides` whose `takes` the page counts. Every point and choice still quotes the game's words and is checked by `radar build`.

Each job's `wants` are the phrases the finder searches for. They should describe an effect, never name an item, so that the finder can turn up options nobody listed.

Scheduled runs check the quotes again. If a patch changes the wording, or the game version moves on, the run log says `REVIEW`. Once you have reread the build, set `reviewed_for` to the new version.

## Pictures

The pictures a build shows are GGG's art, fetched once for this PC. RePoE is the first source, including the ascendancy class illustrations from its `ascendancies` file. When RePoE answers 404 or 410 for an icon, the same art path is tried once on PoE2DB's image CDN, listed as `poe2db_images` in `sources.yaml`. Paths missing from both are remembered in `art_missing` for the current game version and are not requested again until that version changes.

## Setup

To set up on a new machine: `python -m venv .venv`, then `.venv\Scripts\python -m pip install -e ".[dev]"`.

The database and downloads live in `data/`. The scheduled backup protects the database; game data and pictures can be downloaded again, but unique prices cannot, and GGG may remove old exchange hours.

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
