# Automatic collection and scheduling

**Last updated:** 15 December 2026  
**Applies to:** the automatic collector started by the Windows task `POE2 Meta Radar`.

The collector no longer runs at three fixed clock times. Windows wakes it up every 15 minutes, and the application decides whether a collection is actually due. The result is roughly every six hours, at most three runs a day, with a run skipped rather than caught up when the PC was off.

## 1. The short version

1. The Windows task checks at **logon** and then **every 15 minutes** while the user is logged in.
2. A **check** does not contact any website. It asks the app whether a collection slot is due.
3. The **first automatic run of a local day** starts once at least **6 hours** have passed since the previous automatic run, or immediately if there has never been one.
4. That first start is the anchor for the day. Two more slots fall **6 hours** and **12 hours** after it. No more than **3 automatic runs** are made in a local day.
5. If a slot is missed by more than the **30-minute grace period**, it is skipped. The next slot is still based on the anchor, not on when the PC came back.
6. Manual commands such as `radar run` do not use this rule and do not consume a slot.

The three numbers — 6 hours, 3 runs and 30 minutes — are in the `schedule` section of [`sources.yaml`](sources.yaml). The 15-minute check interval is in [`schedule.ps1`](schedule.ps1).

## 2. How the pieces fit

```mermaid
flowchart TD
    T[Windows Task Scheduler<br/>logon + every 15 minutes] -->|pythonw -m radar scheduled-tick| S[scheduled_tick]
    S --> C[radar.scheduler.claim]
    C <--> D[(radar.db<br/>schedule_state)]
    C -->|not due| X[exit quietly<br/>no network]
    C -->|due| J[jobs.run_all]
    J --> K[Collector and sources]
    J --> R[radar.db and data/run.log]
```

| Part | File | Job |
|---|---|---|
| Windows task registration | `schedule.ps1` | Creates or removes the task, its triggers and its settings |
| Windows task action | `radar/__main__.py` → `scheduled_tick()` | Opens the database, asks whether a slot is due, and starts the normal collection pipeline only if it is |
| Due-slot decision | `radar/scheduler.py` → `claim()` | Applies the six-hour, three-slot and grace rules; records the slot |
| Schedule state | `radar.db` → `schedule_state` | Remembers the day, anchor, slots used, next due time and last run start |
| Schedule settings | `sources.yaml` → `schedule` | Holds the 6-hour interval, daily maximum and grace period |
| Collection pipeline | `radar/jobs.py` | The same game facts, exchange prices, unique prices, filter, build checks and pictures used by `radar run` |

`schedule.ps1` is the only part that talks to Windows Task Scheduler. `Radar web` is not involved: the collection works with no browser or web server open.

## 3. The timing rule in detail

### Definitions

- **Day:** a local calendar day, using Windows' current local time. The day boundary is midnight.
- **Check:** one invocation of `scheduled-tick` by Task Scheduler. Almost all checks do nothing.
- **Automatic run:** a collection started by the scheduler.
- **Slot:** one of the day's three possible automatic runs. A skipped slot still counts as a slot used, so a day with skipped slots can have fewer than three runs.
- **Anchor:** the start time of the day's first automatic run. Later slots are calculated from the anchor.
- **Grace:** 30 minutes. A due slot can still start if its check happens within this window. After that it is missed and skipped.

### The algorithm

On each check, `claim(db, now, settings)` does the following:

1. **No state yet:** this is the first automatic run. Start it, set the anchor to now and set the next slot to anchor + 6 hours.
2. **A new local day:** the first run can start only if at least 6 hours have passed since the previous automatic run's start. If not, wait for another check.
3. **Same day:** if the day already has 3 slots used, wait until the next day.
4. **Advance over missed slots:** any slot more than 30 minutes late is skipped, without running anything. Move to the next slot.
5. **Due slot:** if the current time is within the grace window of the current slot, start a run and move to the next slot.
6. **Not due:** do nothing.

A slot that starts late inside the grace window does **not** move the later slots. For example, with an anchor at 09:00, if the 15:00 slot starts at 15:20, the last slot is still due at 21:00, not 21:20.

A run that starts and then fails still uses its slot. The next slot remains the next anchored slot; the failure does not create an extra retry of the same slot.

### What a day looks like

| Situation | Result |
|---|---|
| PC starts at 09:00 and stays on | Runs around 09:00, 15:00 and 21:00 |
| First run 09:00; PC is off from 14:00 to 18:00 | 15:00 is skipped; 21:00 still runs. Two runs that day |
| First run 09:00; PC stays off until 23:00 | 15:00 and 21:00 are both skipped; one run that day |
| First run 09:30 | Slots are 09:30, 15:30 and 21:30; checks may start them a few minutes late |
| 15:00 slot starts within 30 minutes after the due time | Slot is used; 21:00 remains the next due time |
| PC is off overnight and starts at 09:00 the next day | The first run starts once the 6-hour gap from the previous run has passed |
| PC stays on across midnight | The new day's first run still waits for the 6-hour gap. It can therefore land in the early morning |

The PC must be on, logged in and have a network connection for a check to happen. A check missed while the PC is off does not create a late extra collection; the normal slot rule applies.

### Why the first run can be late

The 15-minute trigger is a **check interval**, not a promise that a collection starts at an exact minute. A slot can start up to about 15 minutes after its nominal due time. The first run is immediate at logon because of the separate logon trigger, but later slots wait for the next check.

The first run of a new day is also subject to the 6-hour gap. If the previous run was at 21:00, the next morning's run is allowed from 03:00 onward; the first actual check after that starts it.

## 4. Windows Task Scheduler

The task is named **POE2 Meta Radar**. `schedule.ps1` registers it for the current user with:

| Setting | Value |
|---|---|
| Trigger 1 | At logon of the current user |
| Trigger 2 | A repeating time trigger every 15 minutes, without an end date |
| Action | `D:\Claude Code\poe2-meta-radar\.venv\Scripts\pythonw.exe -m radar scheduled-tick` |
| Working directory | The project folder |
| User session | Interactive: the task runs only while that Windows user is logged in |
| Network | Only when a network connection is available |
| Battery | Allowed to start on battery; not stopped when going onto battery |
| Overlap | Ignore new instances |
| Missed time | Run as soon as possible if available |
| Time limit | One hour per invocation; normal runs finish in a minute or two |
| Wake | Not enabled: this task does not wake a sleeping PC |

`pythonw.exe` has no console window. The task is not a permanent background process: Task Scheduler starts Python for each check and Python exits. Only a due slot opens the network.

The **NextRunTime** shown in Task Scheduler is the next 15-minute check, not necessarily the next collection. Use `data/run.log` or the `runs` table to see actual collections.

Task Scheduler may start a late check after the PC resumes, depending on its missed-task settings. The application still applies the same grace and slot rules, so a resume cannot create a run outside the rule.

### Creating, removing and pausing

From the project folder:

```powershell
.\schedule.ps1          # create or replace the task
.\schedule.ps1 -Remove  # delete the task
```

To pause collection without deleting the task, disable **POE2 Meta Radar** in Task Scheduler. Re-enable it to resume. Run `schedule.ps1` again after changing the trigger settings in the script.

## 5. Inside the application

When Task Scheduler starts the task:

1. `scheduled_tick()` ensures `data/` exists and loads `sources.yaml`.
2. It opens `data/radar.db` and calls `scheduler.claim()` with the current local time and the schedule settings.
3. `claim()` reads or updates the single `schedule_state` row.
4. If no slot is due, the process exits. Nothing is written to `run.log` and no HTTP client is created.
5. If a slot is due, the process opens `data/run.log`, writes a header such as `(first run today)` or `(slot 2 of 3)`, and calls the normal `jobs.run_all` pipeline.
6. Each job's result is stored in the existing `runs` table as before. The job's own failures and source rules are unchanged.
7. After the collection, the process makes today's database backup if it does not already exist. A backup failure is logged but does not undo or fail the collection. The backup details are in [README.md](README.md#backups-and-version-control).

### `schedule_state`

The database has one row:

```sql
CREATE TABLE schedule_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    day TEXT NOT NULL,             -- local date, e.g. 2026-12-15
    slots_used INTEGER NOT NULL,   -- 1..3 after a first run; a skipped slot also counts
    anchor INTEGER NOT NULL,       -- unix start time of the day's first run
    next_due INTEGER NOT NULL,     -- unix time of the next slot
    last_started INTEGER,          -- unix start time of the most recent actual run
    updated_at TEXT NOT NULL
);
```

The row survives a reboot. A new local day does not immediately discard the previous day's `last_started`; that value is what makes the new day wait for the 6-hour gap.

If the state cannot be read or written, the error is written to `data/run.log` as **schedule check failed**, and the task invocation returns an error.

## 6. Configuration

The schedule section in [`sources.yaml`](sources.yaml):

```yaml
schedule:
  hours_between_runs: 6
  max_runs_per_day: 3
  grace_minutes: 30
```

- `hours_between_runs` controls the gap between slots and the minimum gap before a new day's first run.
- `max_runs_per_day` controls how many slots the day may use.
- `grace_minutes` controls how late a due slot may still start.

The check interval is separate. It is 15 minutes in `schedule.ps1`:

```powershell
$checks = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 15)
```

After changing the check interval, run `schedule.ps1` again to replace the Windows triggers. Changing the YAML values does not require re-registering the task; the app reads them on its next check. A day's already-recorded `next_due` stays on the old anchor until a slot is consumed, so the cleanest time to change the interval is before a day's first run.

The Windows task should not be edited independently of `schedule.ps1`; the script is the source of truth for the triggers and action.

### Backups

The daily database backup runs after a due collection, not on its own 15-minute checks. The first due collection of the local day creates `OneDrive\POE2 Meta Radar Backups\radar-YYYY-MM-DD.db` if it is not already there; later slots see that file and skip the backup. This means a skipped collection slot also skips the backup opportunity, and a day with no collection has no new backup.

The destination can be overridden with the Windows user setting `POE2_RADAR_BACKUP`. Backups keep the newest 14 daily files. The manual backup command is independent of the schedule:

```powershell
.\.venv\Scripts\python -m radar backup
```

## 7. Checking what it is doing

Powershell:

```powershell
Get-ScheduledTaskInfo -TaskName 'POE2 Meta Radar' |
    Select-Object LastRunTime, LastTaskResult, NextRunTime

Get-Content .\data\run.log -Tail 30

.\.venv\Scripts\python -m radar status
```

Remember that **NextRunTime is the next check**. A successful check result means the tick process exited cleanly, not that a collection happened.

To inspect the stored schedule directly:

```powershell
@'
import sqlite3
from datetime import datetime
from radar.paths import DB_FILE

db = sqlite3.connect(DB_FILE)
db.row_factory = sqlite3.Row
row = db.execute("SELECT * FROM schedule_state WHERE id = 1").fetchone()
if row is None:
    print("No automatic run recorded yet")
else:
    print("Local day:", row["day"])
    print("Slots used:", row["slots_used"])
    print("Next slot:", datetime.fromtimestamp(row["next_due"]).astimezone().isoformat(timespec="seconds"))
'@ | .\.venv\Scripts\python -
```

The `runs` table and `data/run.log` contain only actual collections, not the frequent no-op checks.

## 8. What this means for the collected data

- **GGG exchange history:** skipped slots reduce the number of polling runs, not the hourly history. Each later run asks GGG for every hourly file it lacks. A run after a long gap can be longer and make more requests in one go.
- **poe.ninja unique prices:** these are current snapshots. There is no historical endpoint to fill in a skipped run, so fewer runs mean a coarser unique-price history.
- **RePoE, NeverSink, pictures and build checks:** they run with each automatic collection. Pictures already on disk are skipped. If RePoE lacks an icon, its one fallback request goes to PoE2DB's image CDN; paths missing from both are remembered in `art_missing` and skipped until the game version changes.
- **Manual runs:** `python -m radar run` (and `update-facts`) bypass the schedule and do not count as one of the day's automatic slots. The maximum of three applies to automatic runs.

## 9. Failure and edge cases

| Situation | Behaviour |
|---|---|
| User is logged out | The interactive task does not run. On the next logon, the logon trigger checks. |
| PC is off or asleep at a slot | The slot is skipped once it is more than 30 minutes late. The PC is not woken. |
| No network at check time | The task does not run. A later check within the grace period can still use the slot. |
| Task is still running when the next check fires | The new check is ignored. |
| Collection fails after a slot starts | The slot remains consumed; the next slot stays on its anchored schedule. |
| A stale or partial result | Errors are isolated per job by `jobs.run_all`, as before. |
| The PC stays on over midnight | The new day's first run waits for the six-hour gap; it can fall in the early morning. |
| The user runs `radar run` manually | It runs immediately and is independent of the schedule. |
| The task is disabled or deleted | No automatic checks. `schedule.ps1` recreates it. |

There is deliberately no quiet-hours window. The only time-of-day rule is the local day boundary.

## 10. Code map and tests

| File | Contents |
|---|---|
| `radar/scheduler.py` | `claim()` and the grace/missed-slot logic |
| `radar/__main__.py` | The hidden `scheduled-tick` entry point; the visible commands are unchanged |
| `radar/db.py` | `schedule_state` table and its migrations |
| `radar/sources.py` | `ScheduleSettings` and its validation |
| `sources.yaml` | The editable schedule numbers |
| `schedule.ps1` | Task registration, logon trigger and 15-minute check trigger |
| `tests/test_scheduler.py` | In-memory tests for the first run, six-hour slots, skipped slots, grace, day rollover and the cross-day gap |

At the time of this change, the full test suite passed: **161 tests**. The scheduler tests make no network calls.

The broader API and risk review is in [`ARCHITECTURE_AND_API_REVIEW.md`](ARCHITECTURE_AND_API_REVIEW.md). Setup and everyday commands are in [`README.md`](README.md).
