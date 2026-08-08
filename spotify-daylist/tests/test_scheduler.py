from __future__ import annotations

import datetime as dt
import unittest
from zoneinfo import ZoneInfo

from daylist.models import Segment
from daylist.scheduler import Scheduler

NY = ZoneInfo("America/New_York")

TIMES = {
    Segment.EARLY_MORNING: dt.time(5, 0),
    Segment.MORNING: dt.time(9, 0),
    Segment.AFTERNOON: dt.time(12, 0),
    Segment.EVENING: dt.time(17, 0),
    Segment.LATE_NIGHT: dt.time(21, 0),
}


def scheduler(**kwargs) -> Scheduler:
    options = dict(
        tz=NY,
        segment_times=dict(TIMES),
        poll_interval=900.0,
        fast_poll_interval=120.0,
        boundary_window=1800.0,
        max_backoff=3600.0,
    )
    options.update(kwargs)
    return Scheduler(**options)


def at(hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 8, 8, hour, minute, tzinfo=NY)


class ExpectedSegmentTests(unittest.TestCase):
    def test_maps_times_to_dayparts(self):
        cases = {
            6: Segment.EARLY_MORNING,
            10: Segment.MORNING,
            13: Segment.AFTERNOON,
            18: Segment.EVENING,
            23: Segment.LATE_NIGHT,
        }
        for hour, expected in cases.items():
            with self.subTest(hour=hour):
                self.assertEqual(scheduler().expected_segment(at(hour)), expected)

    def test_after_midnight_is_still_late_night(self):
        # Before the first boundary of the day we are in yesterday's last daypart.
        self.assertEqual(scheduler().expected_segment(at(2)), Segment.LATE_NIGHT)

    def test_exactly_on_a_boundary_counts_as_the_new_daypart(self):
        self.assertEqual(scheduler().expected_segment(at(12, 0)), Segment.AFTERNOON)


class NextBoundaryTests(unittest.TestCase):
    def test_finds_the_next_boundary_today(self):
        self.assertEqual(scheduler().next_boundary(at(13, 30)), at(17, 0))

    def test_wraps_to_tomorrow_after_the_last_boundary(self):
        boundary = scheduler().next_boundary(at(23, 0))
        self.assertEqual(boundary.date(), dt.date(2026, 8, 9))
        self.assertEqual(boundary.time(), dt.time(5, 0))


class IntervalTests(unittest.TestCase):
    def test_polls_fast_when_the_current_daypart_is_unseen(self):
        delay = scheduler().interval(now=at(13, 0), seen_segments=set())
        self.assertEqual(delay, 120.0)

    def test_polls_fast_near_a_boundary(self):
        # 16:45 is 15 minutes from the 17:00 boundary, inside the 30m window.
        delay = scheduler().interval(now=at(16, 45), seen_segments={"afternoon"})
        self.assertEqual(delay, 120.0)

    def test_slow_poll_mid_daypart(self):
        delay = scheduler().interval(now=at(13, 0), seen_segments={"afternoon"})
        self.assertEqual(delay, 900.0)

    def test_never_sleeps_past_the_start_of_the_boundary_window(self):
        # 16:20 -> boundary window opens at 16:30, so sleep only 10 minutes
        # rather than overshooting the change by a full interval.
        delay = scheduler().interval(now=at(16, 20), seen_segments={"afternoon"})
        self.assertEqual(delay, 600.0)

    def test_seen_segments_of_none_disables_the_unseen_check(self):
        delay = scheduler().interval(now=at(13, 0), seen_segments=None)
        self.assertEqual(delay, 900.0)

    def test_delay_is_never_below_the_fast_interval(self):
        for hour in range(24):
            for minute in (0, 15, 29, 30, 31, 45, 59):
                with self.subTest(hour=hour, minute=minute):
                    delay = scheduler().interval(
                        now=at(hour, minute), seen_segments={s.value for s in Segment}
                    )
                    self.assertGreaterEqual(delay, 120.0)
                    self.assertLessEqual(delay, 900.0)


class BackoffTests(unittest.TestCase):
    def test_grows_with_consecutive_failures(self):
        sched = scheduler()
        first = [sched.backoff(1) for _ in range(50)]
        later = [sched.backoff(5) for _ in range(50)]
        self.assertLess(max(first), min(later))

    def test_is_capped(self):
        sched = scheduler()
        self.assertLessEqual(max(sched.backoff(99) for _ in range(50)), 3600.0)

    def test_is_jittered(self):
        sched = scheduler()
        self.assertGreater(len({sched.backoff(4) for _ in range(20)}), 1)

    def test_zero_failures_returns_the_fast_interval(self):
        self.assertEqual(scheduler().backoff(0), 120.0)


class DegenerateConfigTests(unittest.TestCase):
    def test_no_segment_times_still_produces_a_delay(self):
        sched = scheduler(segment_times={})
        self.assertIsNone(sched.expected_segment(at(12)))
        self.assertGreater(sched.interval(now=at(12), seen_segments=set()), 0)


if __name__ == "__main__":
    unittest.main()
