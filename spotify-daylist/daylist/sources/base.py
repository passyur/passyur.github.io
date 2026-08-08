"""Source interface and the fallback chain."""

from __future__ import annotations

import abc
import datetime as dt
import logging

from ..errors import AllSourcesFailedError, DaylistError, PermanentError, TransientError
from ..models import DaylistSnapshot
from ..parsing import normalize, parse_title

log = logging.getLogger(__name__)


class Source(abc.ABC):
    """Something that can report the current daylist title."""

    #: Stable identifier recorded on each snapshot, so the output says where a
    #: title came from.
    name: str = "base"

    @abc.abstractmethod
    def fetch(self) -> DaylistSnapshot:
        """Return the current daylist, or raise a typed error."""

    def close(self) -> None:
        """Release resources.  Overridden only where there is state to drop."""


def make_snapshot(
    *,
    title: str,
    source: str,
    tz: dt.tzinfo,
    now: dt.datetime | None = None,
    playlist_id: str | None = None,
    description: str | None = None,
    snapshot_id: str | None = None,
    track_count: int | None = None,
    image_url: str | None = None,
    playlist_url: str | None = None,
) -> DaylistSnapshot:
    """Build a snapshot, deriving the parsed fields and local timestamps.

    Local date and time are what make the records readable later: a daylist is
    a local-time concept, and a UTC timestamp alone makes "which evening was
    this?" surprisingly hard to answer near midnight.
    """
    clean = normalize(title)
    if not clean:
        raise TransientError(f"{source} returned an empty title")

    captured = (now or dt.datetime.now(dt.timezone.utc)).astimezone(tz)
    segment, weekday, descriptors = parse_title(clean)

    return DaylistSnapshot(
        title=clean,
        captured_at=captured,
        source=source,
        playlist_id=playlist_id,
        description=normalize(description) if description else None,
        snapshot_id=snapshot_id,
        segment=segment,
        descriptors=descriptors,
        weekday=weekday,
        local_date=captured.strftime("%Y-%m-%d"),
        local_time=captured.strftime("%H:%M:%S"),
        track_count=track_count,
        image_url=image_url,
        playlist_url=playlist_url,
    )


class ChainSource(Source):
    """Try each source in order and return the first success.

    The point is graceful degradation: the official API is the richest source
    but the most likely to be closed off, while oEmbed and page scraping need
    no credentials at all.  A poll only fails when every option fails.
    """

    name = "chain"

    def __init__(self, sources: list[Source], *, quiet_permanent: bool = True) -> None:
        if not sources:
            raise ValueError("ChainSource needs at least one source")
        self.sources = sources
        self.quiet_permanent = quiet_permanent
        # Sources that failed permanently are skipped on later polls, so a
        # revoked token does not mean a doomed API call every 15 minutes
        # forever.  Cleared by reset().
        self._disabled: dict[str, str] = {}

    def reset(self) -> None:
        """Re-enable sources disabled by a permanent failure."""
        self._disabled.clear()

    def fetch(self) -> DaylistSnapshot:
        failures: dict[str, BaseException] = {}

        for source in self.sources:
            if source.name in self._disabled:
                failures[source.name] = PermanentError(
                    f"skipped: disabled after earlier failure ({self._disabled[source.name]})"
                )
                continue
            try:
                snapshot = source.fetch()
            except PermanentError as exc:
                log.warning("source %s failed permanently: %s", source.name, exc)
                if self.quiet_permanent:
                    self._disabled[source.name] = str(exc)
                failures[source.name] = exc
            except (DaylistError, OSError) as exc:
                log.info("source %s failed: %s", source.name, exc)
                failures[source.name] = exc
            except Exception as exc:  # noqa: BLE001 - a source bug must not kill the loop
                log.exception("source %s raised an unexpected error", source.name)
                failures[source.name] = exc
            else:
                if failures:
                    log.info(
                        "source %s succeeded after %d failure(s)", source.name, len(failures)
                    )
                return snapshot

        raise AllSourcesFailedError(failures)

    def close(self) -> None:
        for source in self.sources:
            try:
                source.close()
            except Exception:  # noqa: BLE001 - best effort during shutdown
                log.debug("error closing source %s", source.name, exc_info=True)
