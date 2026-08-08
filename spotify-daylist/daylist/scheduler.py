"""Deciding when to poll next.

The daylist changes five times a day at roughly-known local times, so polling
at a flat interval either wastes requests all day or catches changes late.  The
scheduler polls slowly in the middle of a daypart and speeds up around the
boundaries and whenever the current daypart has not been captured yet.

Spotify publishes no refresh schedule and the real times drift, so the
boundaries are hints for pacing only.  Nothing here decides what gets recorded.
"""

from __future__ import annotations

import datetime as dt
import random
from dataclasses import dataclass

from .models import Segment


@dataclass
class Scheduler:
    tz: dt.tzinfo
    segment_times: dict[Segment, dt.time]
    poll_interval: float = 900.0
    fast_poll_interval: float = 120.0
    boundary_window: float = 1800.0
    max_backoff: float = 3600.0

    def _ordered(self) -> list[tuple[dt.time, Segment]]:
        return sorted(((t, s) for s, t in self.segment_times.items()), key=lambda pair: pair[0])

    def now(self) -> dt.datetime:
        return dt.datetime.now(self.tz)

    def expected_segment(self, now: dt.datetime | None = None) -> Segment | None:
        """Which daypart Spotify is probably serving right now."""
        ordered = self._ordered()
        if not ordered:
            return None
        moment = (now or self.now()).astimezone(self.tz)
        current = moment.time()
        candidates = [seg for boundary, seg in ordered if boundary <= current]
        # Before the first boundary of the day we are still in the last
        # daypart of the previous day -- late night runs past midnight.
        return candidates[-1] if candidates else ordered[-1][1]

    def next_boundary(self, now: dt.datetime | None = None) -> dt.datetime:
        """The next local time a daypart is expected to change."""
        ordered = self._ordered()
        moment = (now or self.now()).astimezone(self.tz)
        if not ordered:
            return moment + dt.timedelta(seconds=self.poll_interval)

        for boundary, _ in ordered:
            candidate = dt.datetime.combine(moment.date(), boundary, tzinfo=self.tz)
            if candidate > moment:
                return candidate
        first = ordered[0][0]
        return dt.datetime.combine(moment.date() + dt.timedelta(days=1), first, tzinfo=self.tz)

    def interval(
        self,
        *,
        now: dt.datetime | None = None,
        seen_segments: set[str] | None = None,
    ) -> float:
        """Seconds to wait before the next poll.

        Fast when the current daypart is still missing or a boundary is close;
        otherwise the slow interval, but never sleeping past the start of the
        next boundary window.
        """
        moment = (now or self.now()).astimezone(self.tz)
        expected = self.expected_segment(moment)

        if expected is not None and seen_segments is not None:
            if expected.value not in seen_segments:
                return self.fast_poll_interval

        seconds_to_boundary = (self.next_boundary(moment) - moment).total_seconds()
        if seconds_to_boundary <= self.boundary_window:
            return self.fast_poll_interval

        # Wake up exactly when the boundary window opens rather than
        # overshooting it and catching the change a full interval late.
        return max(
            self.fast_poll_interval,
            min(self.poll_interval, seconds_to_boundary - self.boundary_window),
        )

    def backoff(self, consecutive_failures: int) -> float:
        """Exponential backoff with jitter, capped at ``max_backoff``.

        Jitter matters even for a single instance: a fixed retry cadence that
        lines up with a provider-side outage window retries at exactly the
        wrong moment every time.
        """
        if consecutive_failures <= 0:
            return self.fast_poll_interval
        window = min(self.fast_poll_interval * (2 ** (consecutive_failures - 1)), self.max_backoff)
        return random.uniform(window / 2, window)
