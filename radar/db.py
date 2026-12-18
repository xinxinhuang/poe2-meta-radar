"""SQLite storage. Every game fact carries the game version it came from."""

import sqlite3
from pathlib import Path

# Each entry upgrades the database by one version. Never edit an old entry; add a new one.
MIGRATIONS = [
    """
CREATE TABLE fetch_log (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL, url TEXT NOT NULL, fetched_at TEXT NOT NULL,
    status INTEGER, bytes INTEGER, note TEXT
);
CREATE TABLE http_cache (
    url TEXT PRIMARY KEY, etag TEXT, file TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE source_stops (
    source TEXT PRIMARY KEY, stopped_on TEXT NOT NULL, reason TEXT NOT NULL
);

CREATE TABLE game_versions (
    version TEXT PRIMARY KEY, imported_at TEXT NOT NULL
);
CREATE TABLE bases (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    id TEXT NOT NULL, name TEXT NOT NULL, item_class TEXT NOT NULL, domain TEXT NOT NULL,
    release_state TEXT NOT NULL, drop_level INTEGER NOT NULL,
    requirements TEXT NOT NULL, properties TEXT NOT NULL, tags TEXT NOT NULL,
    implicits TEXT NOT NULL, skills_granted TEXT NOT NULL, pool TEXT,
    PRIMARY KEY (version, id)
);
CREATE INDEX bases_name ON bases (version, name);
CREATE TABLE mods (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    id TEXT NOT NULL, name TEXT NOT NULL, domain TEXT NOT NULL, generation TEXT NOT NULL,
    family TEXT NOT NULL, required_level INTEGER NOT NULL, text TEXT, stats TEXT NOT NULL,
    PRIMARY KEY (version, id)
);
-- Bases that can roll the same modifiers share one pool.
CREATE TABLE pool_mods (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    pool TEXT NOT NULL, generation TEXT NOT NULL, family TEXT NOT NULL,
    mod_id TEXT NOT NULL, item_level INTEGER NOT NULL,
    PRIMARY KEY (version, pool, generation, mod_id)
);
CREATE TABLE gems (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    id TEXT NOT NULL, name TEXT NOT NULL, gem_type TEXT NOT NULL, release_state TEXT NOT NULL,
    crafting_types TEXT NOT NULL, recommended_supports TEXT NOT NULL,
    PRIMARY KEY (version, id)
);
CREATE TABLE uniques (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    id TEXT NOT NULL, name TEXT NOT NULL, item_class TEXT NOT NULL,
    PRIMARY KEY (version, id)
);
""",
    """
-- One row per finished hour, so a gap is simply a missing hour. Times are unix seconds.
CREATE TABLE exchange_hours (
    league TEXT NOT NULL, hour INTEGER NOT NULL, markets INTEGER NOT NULL,
    PRIMARY KEY (league, hour)
);
CREATE TABLE exchange_items (num INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE);
-- Amounts of each item traded for the other within the hour, and the extreme ratios (a : b).
CREATE TABLE exchange_trades (
    league TEXT NOT NULL, item_a INTEGER NOT NULL REFERENCES exchange_items,
    item_b INTEGER NOT NULL REFERENCES exchange_items, hour INTEGER NOT NULL,
    traded_a INTEGER NOT NULL, traded_b INTEGER NOT NULL,
    low_a INTEGER NOT NULL, low_b INTEGER NOT NULL, high_a INTEGER NOT NULL, high_b INTEGER NOT NULL,
    PRIMARY KEY (league, item_a, item_b, hour)
) WITHOUT ROWID;
CREATE INDEX exchange_trades_b ON exchange_trades (league, item_b, item_a, hour);

CREATE TABLE unique_snapshots (
    id INTEGER PRIMARY KEY, league TEXT NOT NULL, type TEXT NOT NULL, digest TEXT NOT NULL,
    collected_at TEXT NOT NULL, last_checked_at TEXT NOT NULL,
    exalted_per_divine REAL NOT NULL
);
CREATE INDEX unique_snapshots_latest ON unique_snapshots (league, type, id);
CREATE TABLE unique_prices (
    snapshot INTEGER NOT NULL REFERENCES unique_snapshots ON DELETE CASCADE,
    item_id TEXT NOT NULL, name TEXT NOT NULL, base TEXT, divine REAL NOT NULL,
    listings INTEGER, corrupted INTEGER NOT NULL,
    PRIMARY KEY (snapshot, item_id)
);
CREATE INDEX unique_prices_name ON unique_prices (name);

CREATE TABLE runs (
    id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT NOT NULL,
    ok INTEGER NOT NULL, summary TEXT NOT NULL
);
""",
    """
-- poe.ninja's seven daily changes (percent, oldest first), to look back before our first snapshot.
ALTER TABLE unique_prices ADD COLUMN week_trend TEXT;
""",
    """
-- The game's own wording, one line per rule, so build records can be checked against it.
CREATE TABLE game_texts (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    kind TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL,
    PRIMARY KEY (version, kind, id)
);
-- Unique item wording comes from poe.ninja, which shows no game version, so it is dated instead.
CREATE TABLE unique_texts (
    item_id TEXT PRIMARY KEY, name TEXT NOT NULL, text TEXT NOT NULL, seen_at TEXT NOT NULL
);
""",
    """
-- Where each thing's picture is, as a path inside the game's art folder.
CREATE TABLE art (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    kind TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, path TEXT NOT NULL,
    PRIMARY KEY (version, kind, id)
);
CREATE INDEX art_by_name ON art (version, name);
""",
    """
-- The automatic schedule's current day, its first slot and the next slot to try.
CREATE TABLE schedule_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    day TEXT NOT NULL,
    slots_used INTEGER NOT NULL,
    anchor INTEGER NOT NULL,
    next_due INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
""",
    """
-- Keep the actual start of the last automatic run, so a new day's first run
-- still waits for the full interval after the previous day's last run.
ALTER TABLE schedule_state ADD COLUMN last_started INTEGER;
UPDATE schedule_state SET last_started = anchor WHERE last_started IS NULL;
""",
    """
-- GGG exchange hours it no longer serves (404/410), and artwork paths RePoE lacks.
CREATE TABLE exchange_gaps (
    league TEXT NOT NULL,
    hour INTEGER NOT NULL,
    reason TEXT NOT NULL,
    noted_at TEXT NOT NULL,
    PRIMARY KEY (league, hour)
);
CREATE TABLE art_missing (
    version TEXT NOT NULL,
    path TEXT NOT NULL,
    reason TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (version, path)
);
""",
    """
-- The passive tree as the game draws it, without the ascendancies. `number` is what planners store for a passive.
CREATE TABLE passive_nodes (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    number INTEGER NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,
    kind TEXT NOT NULL, x REAL NOT NULL, y REAL NOT NULL,
    PRIMARY KEY (version, number)
);
-- The line between two passives. `bend` is 0 for a straight one, or else its radius; below 0 it bends the other way.
CREATE TABLE passive_links (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    a INTEGER NOT NULL, b INTEGER NOT NULL, bend REAL NOT NULL,
    PRIMARY KEY (version, a, b)
);
-- Ascendancy passives are drawn elsewhere, so only their numbers are kept, to recognise them in a character.
CREATE TABLE ascendancy_nodes (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    number INTEGER NOT NULL, id TEXT NOT NULL,
    PRIMARY KEY (version, number)
);
""",
    """
-- The trade site's number for each modifier an ordinary item can roll. `line` is its wording with every number as #.
CREATE TABLE trade_codes (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    mod_id TEXT NOT NULL, line TEXT NOT NULL, code INTEGER NOT NULL,
    PRIMARY KEY (version, mod_id)
);
CREATE INDEX trade_codes_by_line ON trade_codes (version, line);
""",
    # A modifier can have several lines, each with its own number. The next update of the game data fills it again.
    """
DROP TABLE trade_codes;
CREATE TABLE trade_codes (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    mod_id TEXT NOT NULL, line TEXT NOT NULL, code INTEGER NOT NULL,
    PRIMARY KEY (version, mod_id, line)
);
CREATE INDEX trade_codes_by_line ON trade_codes (version, line);
""",
    """
-- The list of published builds, read once a day. The page itself is kept as a file, so a day can be read again.
CREATE TABLE published_days (
    source TEXT NOT NULL, day TEXT NOT NULL, read_at TEXT NOT NULL, file TEXT NOT NULL, videos INTEGER NOT NULL,
    PRIMARY KEY (source, day)
);
-- `creator` is the site's own id for one. `published` is worked out from an age, so it can be a day off.
CREATE TABLE published_videos (
    source TEXT NOT NULL, video TEXT NOT NULL, title TEXT NOT NULL, creator TEXT NOT NULL, creator_name TEXT NOT NULL,
    class_name TEXT NOT NULL, ascendancy TEXT, league TEXT NOT NULL, published TEXT NOT NULL,
    code_url TEXT, has_page INTEGER NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
    PRIMARY KEY (source, video)
);
CREATE TABLE published_skills (
    source TEXT NOT NULL, video TEXT NOT NULL, skill TEXT NOT NULL,
    PRIMARY KEY (source, video, skill),
    FOREIGN KEY (source, video) REFERENCES published_videos ON DELETE CASCADE
);
""",
    """
-- What uniques cost on each day of earlier leagues, in Divine. Imported once from files by `radar import-past-leagues`.
CREATE TABLE past_leagues (league TEXT PRIMARY KEY, started INTEGER NOT NULL);
CREATE TABLE past_prices (
    league TEXT NOT NULL REFERENCES past_leagues ON DELETE CASCADE,
    name TEXT NOT NULL, base TEXT NOT NULL, day INTEGER NOT NULL, divine REAL NOT NULL, listings INTEGER NOT NULL,
    PRIMARY KEY (league, name, base, day)
) WITHOUT ROWID;
-- The Divine Orb itself, in Exalted.
CREATE TABLE past_orb (
    league TEXT NOT NULL REFERENCES past_leagues ON DELETE CASCADE, day INTEGER NOT NULL, exalted REAL NOT NULL,
    PRIMARY KEY (league, day)
) WITHOUT ROWID;

-- Lines of GGG's patch notes that name a unique.
CREATE TABLE patch_lines (
    version TEXT NOT NULL, released TEXT NOT NULL, name TEXT NOT NULL, line TEXT NOT NULL,
    PRIMARY KEY (version, name, line)
);

-- What the radar said and the price at that moment. Never changed afterwards, so it can be judged by what came next.
-- `call` is rise or fall, or empty when the alert only says that something happened. `ref` is the patch or announcement.
CREATE TABLE alerts (
    id INTEGER PRIMARY KEY,
    league TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, call TEXT NOT NULL,
    item_id TEXT NOT NULL, name TEXT NOT NULL, base TEXT NOT NULL,
    raised_at INTEGER NOT NULL, day INTEGER NOT NULL, divine REAL NOT NULL, listings INTEGER, why TEXT NOT NULL,
    UNIQUE (league, kind, item_id, raised_at)
);
""",
    """
-- A patch version or announcement is part of what an alert says. The same unique can be
-- named by two patch versions in one run, and those are two separate pieces of news.
CREATE TABLE alerts_next (
    id INTEGER PRIMARY KEY,
    league TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, call TEXT NOT NULL,
    item_id TEXT NOT NULL, name TEXT NOT NULL, base TEXT NOT NULL,
    raised_at INTEGER NOT NULL, day INTEGER NOT NULL, divine REAL NOT NULL, listings INTEGER, why TEXT NOT NULL,
    UNIQUE (league, kind, item_id, ref, raised_at)
);
INSERT INTO alerts_next (id, league, kind, ref, call, item_id, name, base, raised_at, day, divine, listings, why)
SELECT id, league, kind, ref, call, item_id, name, base, raised_at, day, divine, listings, why FROM alerts;
DROP TABLE alerts;
ALTER TABLE alerts_next RENAME TO alerts;
""",
    """
-- Accounts on a shared copy of the app. The host is the special `owner` id and keeps the original data files.
-- Passwords, login sessions and extension tokens are stored only as hashes.
CREATE TABLE users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    username_key TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE INDEX sessions_by_user ON sessions (user_id);
CREATE TABLE api_tokens (
    id INTEGER PRIMARY KEY,
    user_id TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE INDEX api_tokens_by_user ON api_tokens (user_id);
""",
    """
-- The art path poe.ninja's icon address names for each unique. Its price list knows new uniques
-- that RePoE's list of pictures does not name yet, so the art table takes their path from here.
CREATE TABLE unique_icons (
    name TEXT PRIMARY KEY, path TEXT NOT NULL
);
""",
    """
-- The trade site's numbers for unique and corruption modifiers. They live apart from trade_codes
-- so those extra wordings cannot change which number an ordinary item's modifier uses.
CREATE TABLE special_trade_codes (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    mod_id TEXT NOT NULL, line TEXT NOT NULL, code INTEGER NOT NULL,
    PRIMARY KEY (version, mod_id, line)
);
CREATE INDEX special_trade_codes_by_line ON special_trade_codes (version, line);
-- Which sets of numbers have been filled for a game version; an older database rebuilds them once.
CREATE TABLE trade_code_sources (
    version TEXT NOT NULL REFERENCES game_versions ON DELETE CASCADE,
    source TEXT NOT NULL,
    PRIMARY KEY (version, source)
);
""",
    """
-- Invite codes. Registering from outside this PC needs one; the owner makes them on the Account page.
-- uses_left counts down to 0; a used-up code stays listed so the owner sees who joined with it.
CREATE TABLE invites (
    code TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    uses_left INTEGER NOT NULL
);
-- The invite each account registered with; empty for accounts made on this PC or before invites.
ALTER TABLE users ADD COLUMN invite TEXT;
""",
    """
-- Extension tokens expire after 90 days without use; each use pushes the date on. Tokens made before
-- this get 90 days from the upgrade. last_used_at is shown on the Account page beside a revoke button.
ALTER TABLE api_tokens ADD COLUMN last_used_at TEXT;
ALTER TABLE api_tokens ADD COLUMN expires_at INTEGER;
UPDATE api_tokens SET expires_at = CAST(strftime('%s', 'now') AS INTEGER) + 90 * 86400;
""",
    """
-- Failed sign-in counters keyed by normalized username, so backoff survives restarts and follows one
-- account across client addresses. Times are unix seconds. No passwords are stored here.
CREATE TABLE login_attempts (
    username_key TEXT PRIMARY KEY,
    failures INTEGER NOT NULL,
    last_failed_at INTEGER NOT NULL,
    blocked_until INTEGER NOT NULL
);
CREATE INDEX login_attempts_last_failed ON login_attempts(last_failed_at);
-- Successfully verified Turnstile tokens already used by this copy of the app; only hashes are stored.
CREATE TABLE turnstile_tokens (
    token_hash TEXT PRIMARY KEY,
    expires_at INTEGER NOT NULL
);
CREATE INDEX turnstile_tokens_expiry ON turnstile_tokens(expires_at);
""",
]


def connect(path: Path | str) -> sqlite3.Connection:
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA temp_store = MEMORY")
    db.execute("PRAGMA cache_size = -32000")
    found = db.execute("PRAGMA user_version").fetchone()[0]
    if found > len(MIGRATIONS):
        db.close()
        raise RuntimeError(f"Database is version {found}; this code only knows {len(MIGRATIONS)}")
    for number, script in enumerate(MIGRATIONS[found:], start=found + 1):
        # Two requests can open an older database at once after an update. If the other connection
        # has already applied this migration, skip it; a rollback clears any failed partial script.
        if db.execute("PRAGMA user_version").fetchone()[0] >= number:
            continue
        try:
            db.executescript(f"BEGIN; {script} PRAGMA user_version = {number}; COMMIT;")
        except sqlite3.OperationalError:
            db.rollback()
            if db.execute("PRAGMA user_version").fetchone()[0] < number:
                raise
    return db


def current_version(db: sqlite3.Connection) -> str | None:
    row = db.execute("SELECT version FROM game_versions ORDER BY imported_at DESC, rowid DESC LIMIT 1").fetchone()
    return row["version"] if row else None
