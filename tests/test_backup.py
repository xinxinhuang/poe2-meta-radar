import sqlite3
from datetime import datetime, timezone

from radar import backup


NOW = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)


def make_db(path):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE prices (id INTEGER PRIMARY KEY, value REAL)")
    db.execute("INSERT INTO prices (value) VALUES (1.5)")
    db.commit()
    db.close()


def test_a_backup_is_a_consistent_copy_and_old_copies_are_pruned(tmp_path):
    source = tmp_path / "radar.db"
    make_db(source)
    folder = tmp_path / "backups"
    folder.mkdir()
    for day in (10, 11, 12):
        (folder / f"radar-2026-12-{day}.db").write_bytes(b"old")

    target = backup.create(source, folder, NOW, keep=2)

    assert target.name == "radar-2026-12-15.db"
    copy = sqlite3.connect(target)
    assert copy.execute("SELECT value FROM prices").fetchone() == (1.5,)
    copy.close()
    assert sorted(path.name for path in folder.glob("radar-*.db")) == [
        "radar-2026-12-12.db", "radar-2026-12-15.db"]


def test_the_daily_backup_is_made_once(tmp_path):
    source = tmp_path / "radar.db"
    make_db(source)
    folder = tmp_path / "backups"

    assert backup.daily(source, folder, NOW) == folder / "radar-2026-12-15.db"
    assert backup.daily(source, folder, NOW) is None
