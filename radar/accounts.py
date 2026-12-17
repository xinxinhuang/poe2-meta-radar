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


def register(db: sqlite3.Connection, username: str, password: str, confirm: str | None, now: str | None = None) -> Account:
    """Create a normal account. Usernames differ only by case, and the owner name is reserved."""
    name = valid_username(username)
    check_password(password, confirm)
    user_id = "u_" + secrets.token_hex(8)
    try:
        with db:
            db.execute(
                "INSERT INTO users (id, username, username_key, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, name, name.casefold(), _hash_password(password), _now_text(now)),
            )
    except sqlite3.IntegrityError:
        raise AccountError("That username is already taken. Sign in or choose another.") from None
    return Account(user_id, name)


def authenticate(db: sqlite3.Connection, username: str, password: str) -> Account | None:
    key = (username or "").strip().casefold()
    if not key or len(key) > 64 or not password:
        return None
    row = db.execute("SELECT id, username, password_hash FROM users WHERE username_key = ?", (key,)).fetchone()
    if row is None or not _verify_password(row["password_hash"], password):
        return None
    return _account(row)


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


def issue_api_token(db: sqlite3.Connection, user_id: str, now: str | None = None) -> str:
    """Return a bearer token for a downloaded extension, keeping only its hash. At most ten remain per account."""
    token = secrets.token_urlsafe(32)
    with db:
        db.execute("INSERT INTO api_tokens (user_id, token_hash, created_at) VALUES (?, ?, ?)", (user_id, _token_hash(token), _now_text(now)))
        db.execute(
            "DELETE FROM api_tokens WHERE user_id = ? AND id NOT IN "
            "(SELECT id FROM api_tokens WHERE user_id = ? ORDER BY id DESC LIMIT 10)",
            (user_id, user_id),
        )
    return token


def account_from_api_token(db: sqlite3.Connection, token: str) -> Account | None:
    if not token:
        return None
    row = db.execute("SELECT user_id FROM api_tokens WHERE token_hash = ?", (_token_hash(token),)).fetchone()
    if row is None:
        return None
    if row["user_id"] == OWNER:
        return OWNER_ACCOUNT
    user = db.execute("SELECT id, username FROM users WHERE id = ?", (row["user_id"],)).fetchone()
    return _account(user) if user else None
