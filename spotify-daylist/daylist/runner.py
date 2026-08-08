"""The polling loop.

Design rule for this file: **the loop does not exit on error.**  This process
is meant to run for months on a box nobody logs into.  Anything that can be
retried is retried with backoff; anything that cannot is logged loudly and
re-probed periodically, because the usual fix (re-authorizing, editing config)
happens out of band and the process should notice on its own when it lands.
"""

from __future__ import annotations

import datetime as dt
import logging
import signal
import threading
import time
from typing import Callable

from .auth import SpotifyAuth, TokenStore
from .config import Config, load_config
from .errors import AllSourcesFailedError, ConfigError, DaylistError
from .http import HttpClient
from .ids import parse_playlist_id
from .models import DaylistSnapshot, PollResult
from .scheduler import Scheduler
from .sources import ChainSource, OEmbedSource, ScrapeSource, Source, WebApiSource
from .state import State
from .writers import MultiWriter, create_writer

log = logging.getLogger(__name__)

#: How often to log "still alive, nothing changed" when all is quiet.
HEARTBEAT_SECONDS = 3600.0


def build_auth(config: Config, http: HttpClient) -> SpotifyAuth | None:
    """Construct the auth helper, or None when it is not configured."""
    if not config.spotify.client_id:
        return None
    return SpotifyAuth(
        config.spotify.client_id,
        store=TokenStore(config.spotify.token_file),
        http=http,
        client_secret=config.spotify.client_secret or None,
        redirect_uri=config.spotify.redirect_uri,
        scopes=tuple(config.spotify.scopes),
    )


def build_sources(
    config: Config,
    *,
    playlist_id: str,
    tz: dt.tzinfo,
    http: HttpClient,
    auth: SpotifyAuth | None,
) -> ChainSource:
    """Assemble the source chain named in config, skipping unusable entries."""
    sources: list[Source] = []
    for name in config.tracker.sources:
        if name == "webapi":
            if auth is None:
                log.warning("skipping the webapi source: spotify.client_id is not configured")
                continue
            if not auth.has_credentials():
                log.warning(
                    "skipping the webapi source: no stored token at %s (run `daylist login`)",
                    auth.store.path,
                )
                continue
            sources.append(WebApiSource(playlist_id, auth, tz=tz, http=http))
        elif name == "oembed":
            sources.append(OEmbedSource(playlist_id, tz=tz, http=http))
        elif name == "scrape":
            sources.append(ScrapeSource(playlist_id, tz=tz, http=http))

    if not sources:
        raise ConfigError(
            "no usable sources. Enable 'oembed' (needs no credentials) in tracker.sources, "
            "or run `daylist login` to authorize the webapi source."
        )
    log.info("source chain: %s", " -> ".join(s.name for s in sources))
    return ChainSource(sources)


def build_writers(config: Config) -> MultiWriter:
    writers = [create_writer(entry) for entry in config.outputs]
    log.info(
        "outputs: %s", ", ".join(f"{w.name} -> {w.path}" for w in writers) or "none"
    )
    return MultiWriter(writers)


class Runner:
    """Owns one tracking session: sources, writers, state, and the loop."""

    def __init__(self, config: Config, *, http: HttpClient | None = None) -> None:
        self.config = config
        self.http = http or HttpClient(timeout=config.tracker.request_timeout)
        self._stop = threading.Event()
        self._reload = threading.Event()
        # Separate from _stop so a reload can cut the sleep short without the
        # loop mistaking it for a shutdown.
        self._wake = threading.Event()
        self._last_heartbeat = 0.0
        self._build()

    def _build(self) -> None:
        config = self.config
        if not config.spotify.playlist:
            raise ConfigError(
                "no playlist configured. Open your daylist in Spotify, share it to copy the "
                "link, and set spotify.playlist (or DAYLIST_PLAYLIST). "
                "`daylist discover` can find it for you once you have authorized."
            )
        self.playlist_id = parse_playlist_id(config.spotify.playlist)
        self.tz = config.tracker.tzinfo()
        self.auth = build_auth(config, self.http)
        self.sources = build_sources(
            config, playlist_id=self.playlist_id, tz=self.tz, http=self.http, auth=self.auth
        )
        self.writers = build_writers(config)
        self.state = State(config.tracker.state_file).load()
        self.scheduler = Scheduler(
            tz=self.tz,
            segment_times=config.tracker.parsed_segment_times(),
            poll_interval=config.tracker.poll_interval,
            fast_poll_interval=config.tracker.fast_poll_interval,
            boundary_window=config.tracker.boundary_window,
            max_backoff=config.tracker.max_backoff,
        )

    # -- one poll ----------------------------------------------------------

    def poll_once(self, *, force: bool = False) -> PollResult:
        """Fetch, decide whether it is new, and write.  Never raises."""
        try:
            snapshot = self.sources.fetch()
        except AllSourcesFailedError as exc:
            self.state.record_failure(exc)
            self.state.save()
            if exc.all_permanent:
                log.error(
                    "every source failed permanently (%s consecutive). %s",
                    self.state.consecutive_failures,
                    exc,
                )
            else:
                log.warning("poll failed (%s consecutive): %s", self.state.consecutive_failures, exc)
            return PollResult(error=exc)
        except Exception as exc:  # noqa: BLE001 - the loop must survive anything
            log.exception("unexpected error while fetching the daylist")
            self.state.record_failure(exc)
            self.state.save()
            return PollResult(error=exc)

        changed = force or self.config.tracker.record_unchanged or self.state.is_new(snapshot)
        if not changed:
            log.debug("daylist unchanged: %r", snapshot.title)
            self.state.record_success(snapshot, changed=False)
            self.state.save()
            self._maybe_heartbeat(snapshot)
            return PollResult(snapshot=snapshot, changed=False)

        return self._record(snapshot)

    def _record(self, snapshot: DaylistSnapshot) -> PollResult:
        report = self.writers.write_all(snapshot)

        if not report.any_succeeded:
            # Nothing landed anywhere: do not advance state, so the next poll
            # tries this same snapshot again instead of dropping it.
            log.error("could not write the daylist to any output (%s)", report.describe_failures())
            self.state.record_failure(DaylistError(report.describe_failures()))
            self.state.save()
            return PollResult(snapshot=snapshot, changed=False, error=DaylistError("all writers failed"))

        if report.failed:
            # Partial success: advance anyway, since re-writing next poll would
            # duplicate the record in every sink that did work.
            log.error(
                "recorded to %d output(s) but %d failed (%s)",
                len(report.succeeded),
                len(report.failed),
                report.describe_failures(),
            )

        segment = snapshot.segment.value if snapshot.segment else "unknown segment"
        log.info(
            "new daylist [%s via %s]: %r -> %s",
            segment,
            snapshot.source,
            snapshot.title,
            ", ".join(report.succeeded),
        )

        self.state.record_success(snapshot, changed=True)
        self.state.save()
        self._last_heartbeat = time.time()
        return PollResult(snapshot=snapshot, changed=True, written_to=report.succeeded)

    def _maybe_heartbeat(self, snapshot: DaylistSnapshot) -> None:
        now = time.time()
        if now - self._last_heartbeat >= HEARTBEAT_SECONDS:
            self._last_heartbeat = now
            log.info(
                "still tracking; current daylist is %r (%d recorded so far)",
                snapshot.title,
                self.state.total_changes,
            )

    # -- the loop ----------------------------------------------------------

    def next_delay(self) -> float:
        if self.state.consecutive_failures:
            delay = self.scheduler.backoff(self.state.consecutive_failures)
            log.debug("backing off %.0fs after %d failure(s)", delay, self.state.consecutive_failures)
            return delay

        now = dt.datetime.now(self.tz)
        seen = self.state.seen_today(now.strftime("%Y-%m-%d"))
        return self.scheduler.interval(now=now, seen_segments=seen)

    def run(self, *, max_polls: int | None = None, install_signals: bool = True) -> int:
        """Poll until stopped.  Returns a process exit code."""
        if install_signals:
            self._install_signal_handlers()

        log.info(
            "tracking playlist %s in %s (poll %.0fs, fast %.0fs)",
            self.playlist_id,
            self.tz,
            self.config.tracker.poll_interval,
            self.config.tracker.fast_poll_interval,
        )
        polls = 0
        try:
            while not self._stop.is_set():
                if self._reload.is_set():
                    self._reload.clear()
                    self._reload_config()

                self.poll_once()
                polls += 1
                if max_polls is not None and polls >= max_polls:
                    break

                delay = self.next_delay()
                # After a long backoff, re-enable sources that were disabled by
                # a permanent failure: the operator may have fixed things.
                if delay >= self.config.tracker.max_backoff / 2:
                    self.sources.reset()

                log.debug("sleeping %.0fs", delay)
                self._sleep(delay)
        finally:
            self.close()

        log.info("stopped after %d poll(s); %d change(s) recorded", polls, self.state.total_changes)
        return 0

    def _sleep(self, delay: float) -> None:
        """Wait between polls, interruptible by a signal.

        A seam rather than ``time.sleep`` so shutdown and reload are immediate
        instead of waiting out a 15-minute interval -- and so tests can run the
        loop without waiting out real intervals.
        """
        self._wake.wait(delay)
        self._wake.clear()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def close(self) -> None:
        self.state.save()
        self.writers.close()
        self.sources.close()

    def _install_signal_handlers(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            log.debug("not on the main thread; skipping signal handlers")
            return

        def handle_stop(signum: int, _frame: object) -> None:
            log.info(
                "received %s; finishing the current poll and shutting down",
                signal.Signals(signum).name,
            )
            self.stop()

        def handle_reload(signum: int, _frame: object) -> None:
            log.info("received %s; reloading configuration", signal.Signals(signum).name)
            self._reload.set()
            self._wake.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, handle_stop)
            except (ValueError, OSError):  # pragma: no cover - restricted environments
                log.debug("could not install a handler for %s", sig)

        hup = getattr(signal, "SIGHUP", None)
        if hup is not None:
            try:
                signal.signal(hup, handle_reload)
            except (ValueError, OSError):  # pragma: no cover
                log.debug("could not install a SIGHUP handler")

    def _reload_config(self) -> None:
        """Re-read config and rebuild.  Keeps the old setup if the new one is bad."""
        try:
            config = load_config(self.config.source_path)
            old_writers, old_sources = self.writers, self.sources
            self.config = config
            self._build()
            old_writers.close()
            old_sources.close()
            log.info("configuration reloaded from %s", config.source_path or "defaults")
        except (ConfigError, OSError) as exc:
            log.error("reload failed, keeping the previous configuration: %s", exc)


def run_forever(config: Config, *, http: HttpClient | None = None) -> int:
    return Runner(config, http=http).run()


PollHook = Callable[[PollResult], None]
