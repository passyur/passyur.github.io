from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from daylist.models import DaylistSnapshot, Segment
from daylist.state import MAX_SEEN_ENTRIES, State

TZ = dt.timezone.utc


def snapshot(title="a afternoon", local_date="2026-08-08", segment=Segment.AFTERNOON):
    return DaylistSnapshot(
        title=title,
        captured_at=dt.datetime(2026, 8, 8, 14, 0, tzinfo=TZ),
        source="oembed",
        segment=segment,
        local_date=local_date,
    )


class StateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "state.json"
        self.addCleanup(self._tmp.cleanup)

    def test_missing_file_starts_clean(self):
        state = State(self.path).load()
        self.assertEqual(state.total_polls, 0)
        self.assertIsNone(state.last_snapshot)

    def test_round_trip(self):
        state = State(self.path).load()
        state.record_success(snapshot(), changed=True)
        state.save()

        reloaded = State(self.path).load()
        self.assertEqual(reloaded.total_changes, 1)
        self.assertEqual(reloaded.last_snapshot["title"], "a afternoon")
        self.assertFalse(reloaded.is_new(snapshot()))

    def test_corrupt_state_does_not_raise(self):
        self.path.write_text("{{{ not json")
        state = State(self.path).load()
        self.assertEqual(state.total_polls, 0)

    def test_non_object_state_does_not_raise(self):
        self.path.write_text("[1, 2, 3]")
        state = State(self.path).load()
        self.assertEqual(state.total_polls, 0)

    def test_is_new_detects_a_different_title(self):
        state = State(self.path)
        state.record_success(snapshot("a afternoon"), changed=True)
        self.assertTrue(state.is_new(snapshot("b afternoon")))

    def test_is_new_detects_the_same_title_on_a_new_day(self):
        state = State(self.path)
        state.record_success(snapshot(local_date="2026-08-08"), changed=True)
        self.assertTrue(state.is_new(snapshot(local_date="2026-08-09")))

    def test_failure_tracking(self):
        state = State(self.path)
        state.record_failure(RuntimeError("boom"))
        state.record_failure(RuntimeError("boom"))
        self.assertEqual(state.consecutive_failures, 2)
        self.assertIn("boom", state.last_error)

        state.record_success(snapshot(), changed=True)
        self.assertEqual(state.consecutive_failures, 0)
        self.assertIsNone(state.last_error)

    def test_seen_today_lists_recorded_segments(self):
        state = State(self.path)
        state.record_success(snapshot(segment=Segment.MORNING), changed=True)
        state.record_success(snapshot(title="b afternoon"), changed=True)

        self.assertEqual(state.seen_today("2026-08-08"), {"morning", "afternoon"})
        self.assertEqual(state.seen_today("2026-08-09"), set())

    def test_seen_history_is_bounded(self):
        state = State(self.path)
        for day in range(MAX_SEEN_ENTRIES + 25):
            state._remember(f"2026-01-{day:03d}/morning", "t")
        self.assertLessEqual(len(state.seen), MAX_SEEN_ENTRIES)

    def test_save_is_atomic_and_leaves_no_temp_file(self):
        state = State(self.path)
        state.record_success(snapshot(), changed=True)
        state.save()

        self.assertTrue(self.path.exists())
        self.assertFalse(self.path.with_name(self.path.name + ".tmp").exists())
        json.loads(self.path.read_text())

    def test_save_to_an_unwritable_path_does_not_raise(self):
        # State is an optimisation; losing it must never take the process down.
        state = State(Path("/proc/definitely/not/writable/state.json"))
        state.record_success(snapshot(), changed=True)
        state.save()


if __name__ == "__main__":
    unittest.main()
