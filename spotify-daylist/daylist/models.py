"""Core data types: the daypart enum and the snapshot record."""

from __future__ import annotations

import datetime as dt
import enum
from dataclasses import dataclass, field, asdict
from typing import Any


class Segment(enum.Enum):
    """The five daylist refreshes Spotify publishes per day.

    ``NIGHT`` and ``MIDDAY`` are tolerated extras: Spotify has been observed
    using variant wording, and a title we cannot classify is still worth
    recording, so the parser never fails on an unexpected daypart.
    """

    EARLY_MORNING = "early morning"
    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"
    LATE_NIGHT = "late night"
    NIGHT = "night"
    MIDDAY = "midday"

    @property
    def canonical(self) -> bool:
        """Whether this is one of the five documented dayparts."""
        return self in _CANONICAL

    @classmethod
    def from_text(cls, text: str) -> "Segment | None":
        want = " ".join(text.lower().split())
        for member in cls:
            if member.value == want:
                return member
        return None

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


_CANONICAL = frozenset(
    {
        Segment.EARLY_MORNING,
        Segment.MORNING,
        Segment.AFTERNOON,
        Segment.EVENING,
        Segment.LATE_NIGHT,
    }
)

#: Longest-first so "early morning" wins over "morning" during suffix matching.
SEGMENTS_BY_LENGTH: tuple[Segment, ...] = tuple(
    sorted(Segment, key=lambda s: len(s.value), reverse=True)
)


@dataclass(frozen=True)
class DaylistSnapshot:
    """One observation of the daylist.

    ``captured_at`` is when *we* saw it, not when Spotify generated it -- there
    is no generation timestamp in any available response.
    """

    title: str
    captured_at: dt.datetime
    source: str
    playlist_id: str | None = None
    description: str | None = None
    snapshot_id: str | None = None
    segment: Segment | None = None
    descriptors: tuple[str, ...] = ()
    weekday: str | None = None
    local_date: str | None = None
    local_time: str | None = None
    track_count: int | None = None
    image_url: str | None = None
    playlist_url: str | None = None

    def identity(self) -> tuple[str, str | None, str | None]:
        """Value used to decide whether the daylist actually changed.

        ``snapshot_id`` alone is too twitchy -- Spotify bumps it when track
        order shifts under an unchanged title -- and the title alone is too
        coarse, since a title can legitimately repeat on a later day.  Pairing
        title with the local date and segment captures "a new daylist".
        """
        return (self.title, self.local_date, self.segment.value if self.segment else None)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["captured_at"] = self.captured_at.isoformat()
        data["segment"] = self.segment.value if self.segment else None
        data["descriptors"] = list(self.descriptors)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DaylistSnapshot":
        payload = dict(data)
        captured = payload.get("captured_at")
        if isinstance(captured, str):
            payload["captured_at"] = dt.datetime.fromisoformat(captured)
        segment = payload.get("segment")
        payload["segment"] = Segment.from_text(segment) if isinstance(segment, str) else None
        payload["descriptors"] = tuple(payload.get("descriptors") or ())
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in payload.items() if k in known})


@dataclass
class PollResult:
    """Outcome of a single poll, for logging and the status command."""

    snapshot: DaylistSnapshot | None = None
    changed: bool = False
    written_to: list[str] = field(default_factory=list)
    error: BaseException | None = None
