from __future__ import annotations

import unittest

from daylist.models import Segment
from daylist.parsing import (
    extract_segment,
    extract_weekday,
    looks_like_daylist,
    normalize,
    parse_title,
)


class ExtractSegmentTests(unittest.TestCase):
    def test_matches_each_daypart_as_a_suffix(self):
        cases = {
            "wistful bedroom pop early morning": Segment.EARLY_MORNING,
            "sunny indie morning": Segment.MORNING,
            "chaotic breakcore afternoon": Segment.AFTERNOON,
            "smoky jazz evening": Segment.EVENING,
            "hyperpop rage late night": Segment.LATE_NIGHT,
        }
        for title, expected in cases.items():
            with self.subTest(title=title):
                self.assertEqual(extract_segment(title)[0], expected)

    def test_early_morning_wins_over_morning(self):
        segment, remainder = extract_segment("dreamy folk early morning")
        self.assertEqual(segment, Segment.EARLY_MORNING)
        self.assertEqual(remainder, "dreamy folk")

    def test_does_not_match_inside_a_word(self):
        # "evening" appears inside "sevening"; only a whole-word match counts.
        segment, _ = extract_segment("nonsense sevening")
        self.assertIsNone(segment)

    def test_finds_a_daypart_that_is_not_the_suffix(self):
        segment, remainder = extract_segment("afternoon jazz for studying")
        self.assertEqual(segment, Segment.AFTERNOON)
        self.assertNotIn("afternoon", remainder)

    def test_unparseable_title_keeps_the_whole_string(self):
        segment, remainder = extract_segment("just some playlist")
        self.assertIsNone(segment)
        self.assertEqual(remainder, "just some playlist")

    def test_strips_separator_punctuation_before_the_daypart(self):
        segment, remainder = extract_segment("indie sleaze • evening")
        self.assertEqual(segment, Segment.EVENING)
        self.assertEqual(remainder, "indie sleaze")


class WeekdayTests(unittest.TestCase):
    def test_extracts_trailing_weekday(self):
        day, remainder = extract_weekday("sunny indie pop tuesday")
        self.assertEqual(day, "tuesday")
        self.assertEqual(remainder, "sunny indie pop")

    def test_leaves_text_alone_without_a_weekday(self):
        day, remainder = extract_weekday("sunny indie pop")
        self.assertIsNone(day)
        self.assertEqual(remainder, "sunny indie pop")


class ParseTitleTests(unittest.TestCase):
    def test_full_decomposition(self):
        segment, weekday, descriptors = parse_title("wistful bedroom pop tuesday afternoon")
        self.assertEqual(segment, Segment.AFTERNOON)
        self.assertEqual(weekday, "tuesday")
        self.assertEqual(descriptors, ("wistful", "bedroom", "pop"))

    def test_title_that_is_only_a_daypart(self):
        segment, weekday, descriptors = parse_title("late night")
        self.assertEqual(segment, Segment.LATE_NIGHT)
        self.assertIsNone(weekday)
        self.assertEqual(descriptors, ())

    def test_normalizes_whitespace_and_unicode(self):
        self.assertEqual(normalize("  chill     vibes  "), "chill vibes")


class LooksLikeDaylistTests(unittest.TestCase):
    def test_accepts_a_daypart_title(self):
        self.assertTrue(looks_like_daylist("nu jazz sunday evening"))

    def test_accepts_the_bare_brand_name(self):
        self.assertTrue(looks_like_daylist("daylist"))

    def test_rejects_ordinary_playlists(self):
        self.assertFalse(looks_like_daylist("Discover Weekly"))
        self.assertFalse(looks_like_daylist(""))


if __name__ == "__main__":
    unittest.main()
