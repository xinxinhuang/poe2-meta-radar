"""The source list: which sites the collector may touch."""

import os
import re
import sys
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field


class SourceRefused(Exception):
    """The source list does not allow this request."""


class Status(StrEnum):
    automatic = "automatic"
    manual = "manual"
    blocked = "blocked"


class Source(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: Status
    base_url: str | None = None
    needs_contact: bool = False
    only: list[str] | None = None      # the only pages we may ask for; leave it out for the whole address
    on_press: str | None = None        # a pattern for pages we may also ask for, one for each press by the user and never on the schedule


class CollectorSettings(BaseModel):
    user_agent: str
    contact_setting: str | None = None
    contact: str | None = None  # filled in by load_sources, never from the file
    seconds_between_requests: float = 2.0
    stop_for_day_on: list[int]


class ScheduleSettings(BaseModel):
    hours_between_runs: float = Field(default=6, gt=0)
    max_runs_per_day: int = Field(default=3, ge=1)
    grace_minutes: float = Field(default=30, ge=0)


class League(BaseModel):
    name: str
    prices_from: datetime
    started: datetime | None = None      # when people could play, for comparing days with earlier leagues


class SourceList(BaseModel):
    collector: CollectorSettings
    schedule: ScheduleSettings = Field(default_factory=ScheduleSettings)
    league: League | None = None
    sources: dict[str, Source]

    def url_for(self, name: str, path: str, pressed: bool = False) -> str:
        """Return the full address, or raise SourceRefused."""
        source = self.sources.get(name)
        if source is None:
            raise SourceRefused(f"{name} is not in the source list")
        if source.status is not Status.automatic:
            raise SourceRefused(f"{name} is marked {source.status.value}, not automatic")
        if not source.base_url:
            raise SourceRefused(f"{name} has no base_url")
        if source.needs_contact and not self.collector.contact:
            raise SourceRefused(f"{name} asks for a contact, and the Windows setting {self.collector.contact_setting} is empty")
        # Keep every request inside the approved address.
        parts = urlsplit(path)
        if parts.scheme or parts.netloc or path.startswith("/") or ".." in path or "\\" in path:
            raise SourceRefused(f"{path!r} is outside the approved address for {name}")
        by_hand = pressed and source.on_press is not None and re.fullmatch(source.on_press, path) is not None
        if source.only is not None and path not in source.only and not by_hand:
            raise SourceRefused(f"{name} may only be asked for {', '.join(source.only)}, not {path!r}")
        return source.base_url.rstrip("/") + "/" + path

    def user_agent_for(self, name: str) -> str:
        """Share the contact only with sources that ask for one."""
        if self.sources[name].needs_contact:
            return f"{self.collector.user_agent} (contact: {self.collector.contact})"
        return self.collector.user_agent


def read_setting(name: str) -> str | None:
    """Read a Windows user setting, including one saved after this program's parent started."""
    if value := os.environ.get(name, "").strip():
        return value
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                return str(winreg.QueryValueEx(key, name)[0]).strip() or None
        except FileNotFoundError:
            pass
    return None


def load_sources(path: Path) -> SourceList:
    sources = SourceList.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    setting = sources.collector.contact_setting
    sources.collector.contact = read_setting(setting) if setting else None
    return sources
