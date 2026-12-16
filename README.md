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
| `.venv\Scripts\python -m radar price "Divine Orb"` | Shows the latest price, its source and its time |
| `.venv\Scripts\python -m radar packet sunder titan` | Writes down everything an AI may read to explain a build that your characters play, without their names |
| `.venv\Scripts\python -m radar draft <address> <file>` | Checks a page that an AI wrote from that packet. Add `--keep` to drop what fails and show the rest on the build's page |
| `.venv\Scripts\python -m radar web` | Opens http://localhost:8810 with four pages: Builds (the builds of your saved characters, then for any class or ascendancy the three that most creators published, the new ones and the rest, with a search. It counts videos on poebuilds.cc, so what is published and not what is played. Open one to see what we know: only who published it, with a Load button for each creator whose character can be read from poebuilds.cc, a basic page of what the characters you loaded use and share, without AI or advice, a draft by AI that says what was checked and asks you to mark ten of its claims, or a full page. On a full page: pick an ascendancy for its path, key stats and most-used points, click any picture for details, with a search box and trade site links), Items (check a drop, browse what the build wants), Prices, and Characters (your characters beside others). Set your level on a full build page or on Items, and lists and trade searches only show what you can use. Ctrl+C stops it. |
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

Set up the Chrome button once: open `chrome://extensions`, turn on Developer mode, press Load unpacked and choose the `chrome-extension` folder. Then pin "PoE2 character to Meta Radar" from the puzzle menu.

After that: open any character on poe.ninja, yours or another player's, and press the gold arrow. The app saves it and opens http://localhost:8810/me. The app must be running. Pressing it again on the same character updates that one. A Path of Building code can also be pasted on the page.

Choose a main character, then press as many others as you like to put them beside it. There are four tabs:

- **Overview:** points for everyone, so you see at a glance who to study; what to do next, with a small moving map from your tree to each passive (press it to see it on the big tree); where the others get each resistance; and the numbers side by side. With several others, a suggestion needs more than half of them to agree.
- **Passive tree:** pick a character and press Play to watch that tree grow, with a ring where it leaves your path. "Stack everyone" puts every tree on top of each other. Gold is shared with your main character, blue is what others have without it, red is only theirs; brighter and thicker means more of them took it, and the number is how many.
- **Skills and gems:** each support gem has its own row, so the same gem lines up across the characters.
- **Gear:** pick a slot to see everyone's item on one card, drawn like the game's own tooltip, with a straight row for each modifier. Prefixes are blue and suffixes teal. "Popular mods" above them shows how many of the others have each one, your own roll and the best of theirs. Press a name there to light it up on the card; Escape lets go. A gold row means many of the others have that modifier, and the brighter it is, the more. Purple is harder to get: a high tier, or one that needs an essence or desecration. The app has no prices, so "Prices" opens the trade site.
  - "Find similar" searches for something like an item. Choose 50%, 80% or 100% at the top.
  - Drag a modifier onto your own item (or click it) to plan a better one. It takes the place of a prefix or suffix, and "Find this" searches for the result. ★ marks a must-have.
  - Drop a modifier on one that is already in the plan (or click "+ or") when either of them will do. The search then needs one of the two.

Saved characters also appear on the passive tree of their build's page. A build is a main skill on an ascendancy; suggestions come only from characters that play the same one as yours. For a build without a page of its own it takes three others, in this league and within 15 levels of yours (or both 85 or higher); with one or two you see the differences. If Path of Building names the wrong main skill, pick the right one on the Characters page.

Characters are kept in `data/characters` on this PC, one file each. GGG is not taking new apps for its own sign-in at the moment, which is why the app cannot fetch your character itself.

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
