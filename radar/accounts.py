"""Accounts for a shared copy of the app.

The owner keeps the original data files under data/. Everyone who registers gets a
small user id and their own folders under data/users/. Only password hashes, session
hashes and extension-token hashes are stored; the secrets themselves are never written.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone

USERNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$")
RESERVED_USERNAMES = {"owner", "radar", "admin", "support"}
PASSWORD_MIN = 8
PASSWORD_MAX = 200
SESSION_SECONDS = 30 * 24 * 60 * 60
OWNER = "owner"
LOGIN_FREE_ATTEMPTS = 3
LOGIN_BACKOFF_BASE = 15
LOGIN_BACKOFF_MAX = 15 * 60
LOGIN_BACKOFF_FORGET = 24 * 60 * 60
LOGIN_ATTEMPT_LIMIT = 20_000
TURNSTILE_REPLAY_SECONDS = 10 * 60


class AccountError(ValueError):
    """A registration problem whose message can be shown to the person."""


@dataclass(frozen=True)
class Account:
    id: str
    username: str
    owner: bool = False


OWNER_ACCOUNT = Account(OWNER, "owner", True)


def _now(now: float | None = None) -> int:
    return int(time.time() if now is None else now)


def _now_text(now: str | None = None) -> str:
    return now or datetime.now(timezone.utc).isoformat(timespec="seconds")


def _account(row) -> Account:
    return Account(row["id"], row["username"], row["id"] == OWNER)


def valid_username(raw: str) -> str:
    name = (raw or "").strip()
    if not USERNAME.fullmatch(name):
        raise AccountError("Username must be 3–32 characters: letters, numbers, dots, dashes or underscores, starting with a letter or number.")
    if name.casefold() in RESERVED_USERNAMES:
        raise AccountError("That username is reserved. Choose another.")
    return name


def check_password(password: str, confirm: str | None = None) -> None:
    if not isinstance(password, str) or not PASSWORD_MIN <= len(password) <= PASSWORD_MAX or len(password.encode("utf-8")) > 512:
        raise AccountError(f"Password must be at least {PASSWORD_MIN} characters and no more than {PASSWORD_MAX}.")
    if confirm is not None and password != confirm:
        raise AccountError("The two passwords do not match.")


def _hash_password(password: str, salt: bytes | None = None) -> str:
    """scrypt with a fresh salt; the stored form names its parameters so they can be raised later."""
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1${}${}".format(
        base64.urlsafe_b64encode(salt).decode("ascii").rstrip("="),
        base64.urlsafe_b64encode(digest).decode("ascii").rstrip("="),
    )


def _verify_password(encoded: str, password: str) -> bool:
    try:
        scheme, n, r, p, salt_text, digest_text = encoded.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.urlsafe_b64decode(salt_text + "=" * (-len(salt_text) % 4))
        expected = base64.urlsafe_b64decode(digest_text + "=" * (-len(digest_text) % 4))
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


INVITE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I/L, so a code read aloud survives
INVITE_LENGTH = 8
INVITE_MAX_USES = 50


def invite_key(raw: str | None) -> str:
    """The stored form of a code: dashes, spaces and case do not matter when someone types it."""
    return re.sub(r"[^A-Za-z0-9]", "", raw or "").upper()[:32]


def show_invite(code: str) -> str:
    return f"{code[:4]}-{code[4:]}" if len(code) == INVITE_LENGTH else code


def create_invite(db: sqlite3.Connection, uses: int = 1, now: str | None = None) -> str:
    if not isinstance(uses, int) or not 1 <= uses <= INVITE_MAX_USES:
        raise AccountError(f"An invite can be used 1 to {INVITE_MAX_USES} times.")
    while True:
        code = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(INVITE_LENGTH))
        try:
            with db:
                db.execute("INSERT INTO invites (code, created_at, uses_left) VALUES (?, ?, ?)", (code, _now_text(now), uses))
            return code
        except sqlite3.IntegrityError:
            continue


def list_invites(db: sqlite3.Connection) -> list[dict]:
    """Newest first, each with the usernames that joined with it."""
    used: dict[str, list[str]] = {}
    for row in db.execute("SELECT invite, username FROM users WHERE invite IS NOT NULL ORDER BY created_at"):
        used.setdefault(row["invite"], []).append(row["username"])
    return [{"code": row["code"], "created_at": row["created_at"], "uses_left": row["uses_left"], "used_by": used.get(row["code"], [])}
            for row in db.execute("SELECT code, created_at, uses_left FROM invites ORDER BY created_at DESC, rowid DESC")]


def delete_invite(db: sqlite3.Connection, code: str) -> None:
    """Stop a code working. Accounts already made with it are kept."""
    with db:
        db.execute("DELETE FROM invites WHERE code = ?", (invite_key(code),))


def register(db: sqlite3.Connection, username: str, password: str, confirm: str | None, now: str | None = None,
             invite: str | None = None, need_invite: bool = False) -> Account:
    """Create a normal account. Usernames differ only by case, and the owner name is reserved.

    With need_invite, a valid invite code is used up in the same transaction as the new account,
    so a taken username or any other failure leaves the code's uses untouched."""
    name = valid_username(username)
    check_password(password, confirm)
    code = invite_key(invite) if need_invite else ""
    if need_invite and not code:
        raise AccountError("You need an invite code to create an account here. Ask the person who sent you the link.")
    user_id = "u_" + secrets.token_hex(8)
    try:
        with db:
            if need_invite:
                taken = db.execute("UPDATE invites SET uses_left = uses_left - 1 WHERE code = ? AND uses_left > 0", (code,))
                if taken.rowcount != 1:
                    raise AccountError("That invite code is not valid or has been used up.")
            db.execute(
                "INSERT INTO users (id, username, username_key, password_hash, created_at, invite) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, name, name.casefold(), _hash_password(password), _now_text(now), code or None),
            )
    except sqlite3.IntegrityError:
        raise AccountError("That username is already taken. Sign in or choose another.") from None
    return Account(user_id, name)


def login_key(username: str | None) -> str:
    """The durable counter key. Blank and `owner` name the same owner login; long names are hashed."""
    key = (username or "").strip().casefold()
    if key in ("", OWNER):
        return OWNER
    if len(key) > 64:
        return "sha256:" + hashlib.sha256(key.encode("utf-8")).hexdigest()
    return key


def login_wait(db: sqlite3.Connection, username: str | None, at: float | None = None) -> int:
    """Seconds this username must wait before another password check, or zero."""
    stamp = _now(at)
    row = db.execute(
        "SELECT last_failed_at, blocked_until FROM login_attempts WHERE username_key = ?",
        (login_key(username),),
    ).fetchone()
    if row is None:
        return 0
    if stamp - row["last_failed_at"] >= LOGIN_BACKOFF_FORGET:
        with db:
            db.execute("DELETE FROM login_attempts WHERE username_key = ?", (login_key(username),))
        return 0
    return max(0, int(row["blocked_until"]) - stamp)


def _login_delay(failures: int) -> int:
    """15s after the fourth consecutive failure, doubling to a 15-minute cap."""
    if failures <= LOGIN_FREE_ATTEMPTS:
        return 0
    steps = min(failures - LOGIN_FREE_ATTEMPTS - 1, 20)
    return min(LOGIN_BACKOFF_MAX, LOGIN_BACKOFF_BASE * 2 ** steps)


def record_login_failure(db: sqlite3.Connection, username: str | None, at: float | None = None) -> int:
    """Increment the durable failure count and return the resulting wait in seconds."""
    stamp = _now(at)
    key = login_key(username)
    with db:
        db.execute("DELETE FROM login_attempts WHERE last_failed_at < ?", (stamp - LOGIN_BACKOFF_FORGET,))
        db.execute(
            """INSERT INTO login_attempts (username_key, failures, last_failed_at, blocked_until)
               VALUES (?, 1, ?, 0)
               ON CONFLICT(username_key) DO UPDATE SET
                 failures = CASE WHEN excluded.last_failed_at - login_attempts.last_failed_at >= ?
                                 THEN 1 ELSE login_attempts.failures + 1 END,
                 last_failed_at = excluded.last_failed_at""",
            (key, stamp, LOGIN_BACKOFF_FORGET),
        )
        failures = db.execute("SELECT failures FROM login_attempts WHERE username_key = ?", (key,)).fetchone()["failures"]
        total = db.execute("SELECT count(*) FROM login_attempts").fetchone()[0]
        if total > LOGIN_ATTEMPT_LIMIT:
            db.execute(
                "DELETE FROM login_attempts WHERE username_key IN "
                "(SELECT username_key FROM login_attempts ORDER BY last_failed_at, username_key LIMIT ?)",
                (total - LOGIN_ATTEMPT_LIMIT,),
            )
        delay = _login_delay(failures)
        if delay:
            db.execute("UPDATE login_attempts SET blocked_until = ? WHERE username_key = ?", (stamp + delay, key))
        return delay


def clear_login_failures(db: sqlite3.Connection, username: str | None) -> None:
    """A correct password clears this username's streak. Other usernames are untouched."""
    with db:
        db.execute("DELETE FROM login_attempts WHERE username_key = ?", (login_key(username),))


def login(db: sqlite3.Connection, username: str | None, supplied: str, owner_password: str = "",
          at: float | None = None) -> tuple[Account | None, int]:
    """Check one password behind the durable per-username backoff.

    Returns (account, retry_after). A blocked username returns (None, seconds) without hashing any password.
    Blank/`owner` uses the owner environment password; every other name uses a users-table password.
    """
    stamp = _now(at)
    key = login_key(username)
    wait = login_wait(db, username, stamp)
    if wait:
        return None, wait
    raw = (username or "").strip()
    account = None
    if key == OWNER:
        if owner_password and supplied and hmac.compare_digest(supplied.encode("utf-8"), owner_password.encode("utf-8")):
            account = OWNER_ACCOUNT
    elif raw and len(raw) <= 64 and supplied:
        row = db.execute("SELECT id, username, password_hash FROM users WHERE username_key = ?", (key,)).fetchone()
        if row is not None and _verify_password(row["password_hash"], supplied):
            account = _account(row)
    if account is None:
        return None, record_login_failure(db, username, stamp)
    clear_login_failures(db, username)
    return account, 0


def authenticate(db: sqlite3.Connection, username: str, password: str, at: float | None = None) -> Account | None:
    """Compatibility wrapper for normal accounts; it now also applies the durable username backoff."""
    account, _ = login(db, username, password, at=at)
    return account


def consume_turnstile_token(db: sqlite3.Connection, token: str, at: float | None = None) -> bool:
    """Record a Cloudflare-verified token once; only its SHA-256 hash is kept."""
    if not token:
        return False
    stamp = _now(at)
    digest = _token_hash(token)
    with db:
        db.execute("DELETE FROM turnstile_tokens WHERE expires_at <= ?", (stamp,))
        inserted = db.execute(
            "INSERT OR IGNORE INTO turnstile_tokens (token_hash, expires_at) VALUES (?, ?)",
            (digest, stamp + TURNSTILE_REPLAY_SECONDS),
        )
    return inserted.rowcount == 1


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(db: sqlite3.Connection, user_id: str, now: float | None = None) -> str:
    """Return a new random session token and keep only its hash."""
    token = secrets.token_urlsafe(32)
    stamp = _now(now)
    with db:
        db.execute("DELETE FROM sessions WHERE expires_at <= ?", (stamp,))
        db.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (_token_hash(token), user_id, _now_text(), stamp + SESSION_SECONDS),
        )
    return token


def revoke_session(db: sqlite3.Connection, token: str) -> None:
    if token:
        with db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def account_from_session(db: sqlite3.Connection, token: str, now: float | None = None) -> Account | None:
    if not token:
        return None
    stamp = _now(now)
    row = db.execute("SELECT user_id, expires_at FROM sessions WHERE token_hash = ?", (_token_hash(token),)).fetchone()
    if row is None:
        return None
    if row["expires_at"] <= stamp:
        with db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
        return None
    if row["user_id"] == OWNER:
        return OWNER_ACCOUNT
    user = db.execute("SELECT id, username FROM users WHERE id = ?", (row["user_id"],)).fetchone()
    return _account(user) if user else None


TOKEN_SECONDS = 90 * 24 * 60 * 60     # an extension unused this long stops working
TOKEN_TOUCH_SECONDS = 24 * 60 * 60    # how often a busy token's dates are written back


def issue_api_token(db: sqlite3.Connection, user_id: str, now: str | None = None, at: float | None = None) -> str:
    """Return a bearer token for a downloaded extension, keeping only its hash. At most ten remain per account."""
    token = secrets.token_urlsafe(32)
    with db:
        db.execute("INSERT INTO api_tokens (user_id, token_hash, created_at, expires_at) VALUES (?, ?, ?, ?)",
                   (user_id, _token_hash(token), _now_text(now), _now(at) + TOKEN_SECONDS))
        db.execute(
            "DELETE FROM api_tokens WHERE user_id = ? AND id NOT IN "
            "(SELECT id FROM api_tokens WHERE user_id = ? ORDER BY id DESC LIMIT 10)",
            (user_id, user_id),
        )
    return token


def account_from_api_token(db: sqlite3.Connection, token: str, at: float | None = None) -> Account | None:
    """The account a token belongs to, if it has not expired. Using it moves its expiry 90 days on."""
    if not token:
        return None
    stamp = _now(at)
    row = db.execute("SELECT id, user_id, expires_at, last_used_at FROM api_tokens WHERE token_hash = ?", (_token_hash(token),)).fetchone()
    if row is None:
        return None
    if row["expires_at"] is not None and row["expires_at"] <= stamp:
        with db:
            db.execute("DELETE FROM api_tokens WHERE id = ?", (row["id"],))
        return None
    if row["expires_at"] is None or row["expires_at"] - stamp < TOKEN_SECONDS - TOKEN_TOUCH_SECONDS:
        with db:
            db.execute("UPDATE api_tokens SET last_used_at = ?, expires_at = ? WHERE id = ?",
                       (datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds"), stamp + TOKEN_SECONDS, row["id"]))
    if row["user_id"] == OWNER:
        return OWNER_ACCOUNT
    user = db.execute("SELECT id, username FROM users WHERE id = ?", (row["user_id"],)).fetchone()
    return _account(user) if user else None


def list_api_tokens(db: sqlite3.Connection, user_id: str) -> list[dict]:
    """One row per downloaded extension still able to save, newest first. Never the token itself."""
    return [dict(row) for row in db.execute(
        "SELECT id, created_at, last_used_at, expires_at FROM api_tokens WHERE user_id = ? AND (expires_at IS NULL OR expires_at > ?) "
        "ORDER BY id DESC", (user_id, _now()))]


def revoke_api_tokens(db: sqlite3.Connection, user_id: str, token_id: int | None = None) -> int:
    """Stop one of this account's extensions, or all of them when token_id is None."""
    with db:
        if token_id is None:
            return db.execute("DELETE FROM api_tokens WHERE user_id = ?", (user_id,)).rowcount
        return db.execute("DELETE FROM api_tokens WHERE user_id = ? AND id = ?", (user_id, token_id)).rowcount
