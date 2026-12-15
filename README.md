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
| `.venv\Scripts\python -m radar web` | Opens http://localhost:8810 with three pages: Map (how the build works, click any picture for details, with a search box and trade site links), Items (check a drop, browse what the build wants) and Prices. Set your level on the first two, and lists and trade searches only show what you can use. Ctrl+C stops it. |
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

## Build records

Each file in `builds/` describes one build as jobs, with several ways to do each job. Every option must give its conditions and quote the game's own words. Edit the file, then run `radar build <name>` to check it.

The map is drawn from each job's `uses` and `makes`, which name entries under `states`. `story` is the text told for that step, and `pictures` says what to show. `trade` on an option searches the trade site for a modifier instead of the pictured item. `routes` join options from several jobs into one setup and say what it costs.

Each job's `wants` are the phrases the finder searches for. They should describe an effect, never name an item, so that the finder can turn up options nobody listed.

Scheduled runs check the quotes again. If a patch changes the wording, or the game version moves on, the run log says `REVIEW`. Once you have reread the build, set `reviewed_for` to the new version.

## Setup

To set up on a new machine: `python -m venv .venv`, then `.venv\Scripts\python -m pip install -e ".[dev]"`.

The database and downloads live in `data/`. The scheduled backup protects the database; game data and pictures can be downloaded again, but unique prices cannot, and GGG may remove old exchange hours.

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
