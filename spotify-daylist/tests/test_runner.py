from __future__ import annotations

import datetime as dt
import json
import tempfile
import threading
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

from daylist.config import Config
from daylist.errors import AllSourcesFailedError, ConfigError, PermanentError, TransientError, WriterError
from daylist.models import DaylistSnapshot, Segment
from daylist.runner import Runner
from daylist.writers import Writer, create_writer

NY = ZoneInfo("America/New_York")
PLAYLIST = "37i9dQZF1EP6YuccBxUcC1"


def snapshot(title="wistful pop afternoon", local_date="2026-08-08", segment=Segment.AFTERNOON):
    return DaylistSnapshot(
        title=title,
        captured_at=dt.datetime(2026, 8, 8, 14, 0, tzinfo=NY),
        source="stub",
        segment=segment,
        local_date=local_date,
        local_time="14:00:00",
    )


class StubChain:
    """Stands in for the source chain; yields queued results in order."""

    def __init__(self, results) -> None:
        self.results = list(results)
        self.calls = 0
        self.resets = 0
        self.closed = False

    def fetch(self):
        result = self.results[min(self.calls, len(self.results) - 1)]
        self.calls += 1
        if isinstance(result, BaseException):
            raise result
        return result

    def reset(self) -> None:
        self.resets += 1

    def close(self) -> None:
        self.closed = True


class ExplodingWriter(Writer):
    name = "boom"

    def write(self, snapshot: DaylistSnapshot) -> None:
        raise WriterError("no disk")


class RunnerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.out = self.tmp / "daylist.jsonl"

    def config(self, **tracker) -> Config:
        config = Config()
        config.spotify.playlist = PLAYLIST
        config.tracker.sources = ("oembed",)
        config.tracker.timezone = "America/New_York"
        config.tracker.state_file = str(self.tmp / "state.json")
        for key, value in tracker.items():
            setattr(config.tracker, key, value)
        config.outputs = [{"format": "jsonl", "path": str(self.out)}]
        config.validate()
        return config

    def runner(self, results, **tracker) -> Runner:
        runner = Runner(self.config(**tracker))
        runner.sources = StubChain(results)
        self.addCleanup(runner.close)
        return runner

    def records(self) -> list[dict]:
        if not self.out.exists():
            return []
        return [json.loads(line) for line in self.out.read_text().splitlines() if line.strip()]


class PollTests(RunnerTestCase):
    def test_first_poll_records(self):
        runner = self.runner([snapshot()])
        result = runner.poll_once()

        self.assertTrue(result.changed)
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.records()[0]["title"], "wistful pop afternoon")

    def test_repeat_of_the_same_daylist_is_not_recorded(self):
        runner = self.runner([snapshot(), snapshot()])
        runner.poll_once()
        result = runner.poll_once()

        self.assertFalse(result.changed)
        self.assertEqual(len(self.records()), 1)

    def test_a_new_title_is_recorded(self):
        runner = self.runner([snapshot("a afternoon"), snapshot("b evening", segment=Segment.EVENING)])
        runner.poll_once()
        runner.poll_once()

        self.assertEqual([r["title"] for r in self.records()], ["a afternoon", "b evening"])

    def test_the_same_title_on_a_new_day_is_recorded_again(self):
        runner = self.runner([snapshot(local_date="2026-08-08"), snapshot(local_date="2026-08-09")])
        runner.poll_once()
        runner.poll_once()
        self.assertEqual(len(self.records()), 2)

    def test_force_records_an_unchanged_title(self):
        runner = self.runner([snapshot(), snapshot()])
        runner.poll_once()
        self.assertTrue(runner.poll_once(force=True).changed)
        self.assertEqual(len(self.records()), 2)

    def test_record_unchanged_logs_every_poll(self):
        runner = self.runner([snapshot(), snapshot()], record_unchanged=True)
        runner.poll_once()
        runner.poll_once()
        self.assertEqual(len(self.records()), 2)

    def test_state_survives_a_restart(self):
        first = self.runner([snapshot()])
        first.poll_once()
        first.close()

        second = self.runner([snapshot()])
        result = second.poll_once()

        self.assertFalse(result.changed)
        self.assertEqual(len(self.records()), 1)


class FailureTests(RunnerTestCase):
    def test_source_failure_is_reported_not_raised(self):
        runner = self.runner([AllSourcesFailedError({"oembed": TransientError("down")})])
        result = runner.poll_once()

        self.assertIsNotNone(result.error)
        self.assertIsNone(result.snapshot)
        self.assertEqual(runner.state.consecutive_failures, 1)
        self.assertEqual(self.records(), [])

    def test_an_unexpected_exception_does_not_escape(self):
        runner = self.runner([RuntimeError("bug in a source")])
        result = runner.poll_once()
        self.assertIsInstance(result.error, RuntimeError)

    def test_recovery_clears_the_failure_count(self):
        runner = self.runner([AllSourcesFailedError({"oembed": TransientError("x")}), snapshot()])
        runner.poll_once()
        runner.poll_once()
        self.assertEqual(runner.state.consecutive_failures, 0)
        self.assertEqual(len(self.records()), 1)

    def test_total_writer_failure_does_not_advance_state(self):
        runner = self.runner([snapshot(), snapshot()])
        runner.writers.writers = [ExplodingWriter(self.tmp / "boom")]

        first = runner.poll_once()
        self.assertFalse(first.changed)
        self.assertIsNotNone(first.error)

        # Nothing was persisted, so once the sink recovers the next poll must
        # retry this snapshot rather than treat it as already recorded.
        runner.writers.writers = [create_writer({"format": "jsonl", "path": str(self.out)})]

        second = runner.poll_once()
        self.assertTrue(second.changed)
        self.assertEqual(len(self.records()), 1)

    def test_partial_writer_failure_still_advances(self):
        runner = self.runner([snapshot(), snapshot()])
        runner.writers.writers = [
            ExplodingWriter(self.tmp / "boom"),
            create_writer({"format": "jsonl", "path": str(self.out)}),
        ]

        self.assertTrue(runner.poll_once().changed)
        self.assertFalse(runner.poll_once().changed)
        self.assertEqual(len(self.records()), 1)


class DelayTests(RunnerTestCase):
    def test_backoff_applies_after_a_failure(self):
        runner = self.runner([AllSourcesFailedError({"oembed": TransientError("x")})])
        runner.poll_once()
        self.assertLessEqual(runner.next_delay(), runner.config.tracker.fast_poll_interval)

    def test_backoff_grows_with_repeated_failures(self):
        runner = self.runner([AllSourcesFailedError({"oembed": TransientError("x")})])
        for _ in range(6):
            runner.poll_once()
        self.assertGreater(runner.next_delay(), runner.config.tracker.fast_poll_interval)

    def test_normal_delay_after_success(self):
        runner = self.runner([snapshot()])
        runner.poll_once()
        delay = runner.next_delay()
        self.assertGreaterEqual(delay, runner.config.tracker.fast_poll_interval)
        self.assertLessEqual(delay, runner.config.tracker.poll_interval)


class LoopTests(RunnerTestCase):
    def fast_runner(self, results, **tracker) -> Runner:
        """A runner whose between-poll wait is a no-op."""
        runner = self.runner(results, **tracker)
        runner._sleep = lambda _delay: None  # type: ignore[method-assign]
        return runner

    def test_max_polls_bounds_the_loop(self):
        runner = self.fast_runner([snapshot()])
        runner.run(max_polls=3, install_signals=False)
        self.assertEqual(runner.sources.calls, 3)

    def test_sources_are_re_enabled_after_a_long_backoff(self):
        runner = self.fast_runner(
            [AllSourcesFailedError({"oembed": PermanentError("revoked")})],
            poll_interval=900,
            fast_poll_interval=120,
            max_backoff=900,
        )
        runner.run(max_polls=12, install_signals=False)
        self.assertGreater(runner.sources.resets, 0)

    def test_stop_breaks_out_of_the_sleep(self):
        runner = self.runner(
            [snapshot(), snapshot()], poll_interval=3600, fast_poll_interval=3600, max_backoff=3600
        )
        timer = threading.Timer(0.2, runner.stop)
        timer.start()
        self.addCleanup(timer.cancel)

        start = dt.datetime.now()
        runner.run(install_signals=False)
        elapsed = (dt.datetime.now() - start).total_seconds()

        self.assertLess(elapsed, 30)

    def test_loop_keeps_going_through_failures(self):
        runner = self.fast_runner(
            [
                AllSourcesFailedError({"oembed": PermanentError("revoked")}),
                AllSourcesFailedError({"oembed": TransientError("down")}),
                snapshot(),
            ]
        )
        runner.run(max_polls=3, install_signals=False)
        self.assertEqual(len(self.records()), 1)

    def test_close_releases_sources_and_saves_state(self):
        runner = self.runner([snapshot()])
        runner.poll_once()
        runner.close()
        self.assertTrue(runner.sources.closed)
        self.assertTrue(Path(runner.state.path).exists())


class ConstructionTests(RunnerTestCase):
    def test_missing_playlist_is_a_config_error(self):
        config = self.config()
        config.spotify.playlist = ""
        with self.assertRaises(ConfigError) as ctx:
            Runner(config)
        self.assertIn("share it to copy the link", str(ctx.exception))

    def test_webapi_without_credentials_falls_back_to_other_sources(self):
        config = self.config()
        config.tracker.sources = ("webapi", "oembed")
        runner = Runner(config)
        self.addCleanup(runner.close)
        self.assertEqual([s.name for s in runner.sources.sources], ["oembed"])

    def test_webapi_alone_without_credentials_is_a_config_error(self):
        config = self.config()
        config.tracker.sources = ("webapi",)
        with self.assertRaises(ConfigError):
            Runner(config)


if __name__ == "__main__":
    unittest.main()
