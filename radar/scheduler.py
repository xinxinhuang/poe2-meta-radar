"""When an automatic run is due: first after the day starts, then every interval, at most three slots.

The first check of a local day starts a run, unless the previous day's last run was less
than one interval ago; then it waits for the rest of that gap. Further slots fall a fixed
interval after the day's first start. If the PC was off for a slot, the slot is skipped
instead of being made up later: the next tick advances to the next slot, if there is one.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
import sqlite3

from .sources import ScheduleSettings


@dataclass(frozen=True)
class Claim:
    run: bool
    reason: str
    slot: int | None = None
    next_due: datetime | None = None


def _local(epoch: int, now: datetime) -> datetime:
    return datetime.fromtimestamp(epoch, now.tzinfo)


def _first_run(db: sqlite3.Connection, today: str, now_epoch: int, interval: int, now: datetime,
               stamp: str) -> Claim:
    due = now_epoch + interval
    with db:
        db.execute(
            """INSERT OR REPLACE INTO schedule_state
               (id, day, slots_used, anchor, next_due, last_started, updated_at)
               VALUES (1, ?, 1, ?, ?, ?, ?)""",
            (today, now_epoch, due, now_epoch, stamp),
        )
    return Claim(True, "first run today", 1, _local(due, now))


def claim(db: sqlite3.Connection, now: datetime, settings: ScheduleSettings) -> Claim:
    """Decide whether the scheduler should start a collection now, and record the slot if so."""
    interval = int(timedelta(hours=settings.hours_between_runs).total_seconds())
    grace = int(timedelta(minutes=settings.grace_minutes).total_seconds())
    maximum = settings.max_runs_per_day
    today = now.date().isoformat()
    stamp = now.isoformat(timespec="seconds")
    now_epoch = int(now.timestamp())

    row = db.execute(
        "SELECT day, slots_used, anchor, next_due, last_started FROM schedule_state WHERE id = 1"
    ).fetchone()

    if row is None:
        return _first_run(db, today, now_epoch, interval, now, stamp)
    if row["day"] != today:
        last = row["last_started"]
        if last is not None and now_epoch < last + interval:
            return Claim(False, "waiting for the gap after the previous run")
        return _first_run(db, today, now_epoch, interval, now, stamp)

    slots, anchor, due = row["slots_used"], row["anchor"], row["next_due"]
    if slots >= maximum:
        return Claim(False, "daily limit reached")

    skipped = 0
    while slots < maximum and now_epoch > due + grace:
        slots += 1
        skipped += 1
        due = anchor + interval * slots

    if slots >= maximum:
        with db:
            db.execute(
                "UPDATE schedule_state SET slots_used = ?, next_due = ?, updated_at = ? WHERE id = 1",
                (slots, due, stamp),
            )
        return Claim(False, f"daily limit reached; skipped {skipped} missed slot(s)")

    if now_epoch >= due:
        slot = slots + 1
        slots += 1
        due = anchor + interval * slots
        with db:
            db.execute(
                """UPDATE schedule_state
                   SET slots_used = ?, next_due = ?, last_started = ?, updated_at = ? WHERE id = 1""",
                (slots, due, now_epoch, stamp),
            )
        reason = f"slot {slot} of {maximum}"
        if skipped:
            reason += f"; skipped {skipped} missed slot(s)"
        return Claim(True, reason, slot, _local(due, now))

    if skipped:
        with db:
            db.execute(
                "UPDATE schedule_state SET slots_used = ?, next_due = ?, updated_at = ? WHERE id = 1",
                (slots, due, stamp),
            )
    return Claim(False, f"skipped {skipped} missed slot(s); next slot is later" if skipped else "waiting for the next slot")
