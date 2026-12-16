"""The only code that talks to the internet. It obeys sources.yaml."""

import hashlib
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import httpx

from .sources import SourceList


class SourceStopped(Exception):
    """The site said no, so we leave it alone for the rest of the day."""


class FetchFailed(Exception):
    """The request did not produce usable data."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Collector:
    def __init__(
        self,
        sources: SourceList,
        db: sqlite3.Connection,
        raw_dir: Path,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ):
        self.sources, self.db, self.raw_dir = sources, db, raw_dir
        self.sleep, self.now = sleep, now
        self.client = httpx.Client(
            timeout=60,
            follow_redirects=False,  # a redirect could leave the approved address
            transport=transport,
        )
        self._asked_before = False
        self._rate_interval = 0.0

    def __enter__(self) -> "Collector":
        return self

    def __exit__(self, *_) -> None:
        self.client.close()

    def fetch(self, source: str, path: str = "", params: dict[str, str] | None = None, keep: bool = True, pressed: bool = False) -> bytes:
        """Download one file. keep=False skips the local copy, for files we never ask for twice. pressed=True means the user just asked for this page."""
        url = str(httpx.URL(self.sources.url_for(source, path, pressed), params=params or None))
        self._check_not_stopped(source)

        cached = self.db.execute("SELECT etag, file FROM http_cache WHERE url = ?", (url,)).fetchone()
        cached_file = self.raw_dir / cached["file"] if cached else None
        headers = {"User-Agent": self.sources.user_agent_for(source)}
        if cached and cached["etag"] and cached_file.exists():
            headers["If-None-Match"] = cached["etag"]

        if self._asked_before:
            self.sleep(max(self.sources.collector.seconds_between_requests, self._rate_interval))
        self._asked_before = True

        try:
            response = self.client.get(url, headers=headers)
        except httpx.HTTPError as error:
            self._log(source, url, None, 0, repr(error))
            raise FetchFailed(f"{source}: {error}") from error

        self._log(source, url, response.status_code, len(response.content), None)
        self._learn_rate_limit(response)
        if response.status_code in self.sources.collector.stop_for_day_on:
            reason = f"HTTP {response.status_code}"
            if retry_after := response.headers.get("Retry-After"):
                reason += f" (Retry-After: {retry_after})"
            self._stop(source, reason)
        if response.status_code == 304 and "If-None-Match" in headers:
            return cached_file.read_bytes()
        if response.status_code != 200:
            raise FetchFailed(f"{source} answered HTTP {response.status_code} for {url}", response.status_code)

        if keep:
            self._save(source, url, response)
        return response.content

    def _learn_rate_limit(self, response: httpx.Response) -> None:
        """Follow the dynamic spacing advertised by the site's rate-limit headers."""
        rules = [part.strip() for part in response.headers.get("X-Rate-Limit-Rules", "").split(",")]
        spacing = 0.0
        for rule in rules:
            limits = response.headers.get(f"X-Rate-Limit-{rule}")
            if not limits:
                continue
            for limit in limits.split(","):
                pieces = limit.strip().split(":")
                if len(pieces) != 3:
                    continue
                try:
                    hits, period, _ban = (int(piece) for piece in pieces)
                except ValueError:
                    continue
                if hits > 0 and period > 0:
                    spacing = max(spacing, period / hits)
        self._rate_interval = max(self._rate_interval, spacing)

    def _check_not_stopped(self, source: str) -> None:
        row = self.db.execute("SELECT stopped_on, reason FROM source_stops WHERE source = ?", (source,)).fetchone()
        if row and row["stopped_on"] == self.now().date().isoformat():
            raise SourceStopped(f"{source} is stopped for today ({row['reason']})")

    def _stop(self, source: str, reason: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO source_stops VALUES (?, ?, ?)",
                (source, self.now().date().isoformat(), reason),
            )
        raise SourceStopped(f"{source} said no ({reason}); stopped for today")

    def _log(self, source: str, url: str, status: int | None, size: int, note: str | None) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO fetch_log (source, url, fetched_at, status, bytes, note) VALUES (?, ?, ?, ?, ?, ?)",
                (source, url, self.now().isoformat(timespec="seconds"), status, size, note),
            )

    def _save(self, source: str, url: str, response: httpx.Response) -> None:
        name = f"{source}/{hashlib.sha256(url.encode()).hexdigest()[:16]}"
        target = self.raw_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".part")
        temporary.write_bytes(response.content)
        temporary.replace(target)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO http_cache VALUES (?, ?, ?, ?)",
                (url, response.headers.get("etag"), name, self.now().isoformat(timespec="seconds")),
            )
