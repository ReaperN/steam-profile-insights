"""Typed data structures shared by the Steam exporter modules."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import NotRequired, TypedDict


class Game(TypedDict):
    """Shape of a game record returned by the Steam Web API."""

    appid: int
    name: str
    playtime_forever: int
    rtime_last_played: NotRequired[int]
    release_year: NotRequired[int]
    recent_only: NotRequired[bool]


def local_played_time(value: object) -> datetime | None:
    """Convert a valid positive Unix timestamp to the system's local time."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, tz=timezone.utc).astimezone()
    except (OverflowError, OSError, ValueError):
        return None


@dataclass(slots=True)
class AchievementResult:
    """Achievement totals for one game; None indicates an unavailable result."""

    total: int | None
    unlocked: int | None
