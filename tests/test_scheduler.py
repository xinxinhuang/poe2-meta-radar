from datetime import datetime, timedelta, timezone

from radar.db import connect
from radar.scheduler import claim
from radar.sources import ScheduleSettings


TZ = timezone(timedelta(hours=-6))


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=TZ)


def test_first_run_of_the_day_then_two_more_six_hours_apart():
    db = connect(":memory:")
    settings = ScheduleSettings()

    first = claim(db, at(15, 9), settings)
    assert (first.run, first.slot) == (True, 1)
    assert first.next_due == at(15, 15)

    assert not claim(db, at(15, 9, 1), settings).run
    assert not claim(db, at(15, 14, 59), settings).run

    second = claim(db, at(15, 15), settings)
    assert (second.run, second.slot) == (True, 2)
    assert second.next_due == at(15, 21)

    third = claim(db, at(15, 21), settings)
    assert (third.run, third.slot) == (True, 3)

    finished = claim(db, at(15, 21, 1), settings)
    assert not finished.run
    assert "daily limit" in finished.reason


def test_a_slot_missed_while_the_pc_was_off_is_skipped_not_made_up():
    db = connect(":memory:")
    settings = ScheduleSettings()
    assert claim(db, at(15, 9), settings).run

    missed = claim(db, at(15, 18), settings)
    assert not missed.run
    assert "skipped 1" in missed.reason

    third = claim(db, at(15, 21), settings)
    assert (third.run, third.slot) == (True, 3)


def test_missing_both_later_slots_does_not_trigger_a_late_run():
    db = connect(":memory:")
    settings = ScheduleSettings()
    assert claim(db, at(15, 9), settings).run

    assert not claim(db, at(15, 23), settings).run
    assert db.execute("SELECT slots_used FROM schedule_state").fetchone()[0] == 3


def test_a_tick_inside_the_grace_window_still_runs():
    db = connect(":memory:")
    settings = ScheduleSettings()
    assert claim(db, at(15, 9), settings).run

    second = claim(db, at(15, 15, 25), settings)
    assert (second.run, second.slot) == (True, 2)


def test_the_next_local_day_starts_a_fresh_allowance():
    db = connect(":memory:")
    settings = ScheduleSettings()
    for hour in (9, 15, 21):
        assert claim(db, at(15, hour), settings).run
    assert not claim(db, at(15, 22), settings).run

    next_day = claim(db, at(16, 8), settings)
    assert (next_day.run, next_day.slot) == (True, 1)


def test_a_new_day_still_waits_for_the_interval_after_the_last_run():
    db = connect(":memory:")
    settings = ScheduleSettings()
    for hour in (9, 15, 21):
        assert claim(db, at(15, hour), settings).run

    too_soon = claim(db, at(16, 0, 1), settings)
    assert not too_soon.run
    assert "gap after the previous run" in too_soon.reason

    next_day = claim(db, at(16, 3), settings)
    assert (next_day.run, next_day.slot) == (True, 1)
