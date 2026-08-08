from __future__ import annotations

import csv
import datetime as dt
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from daylist.errors import ConfigError, WriterError
from daylist.models import DaylistSnapshot, Segment
from daylist.writers import MultiWriter, Writer, available_formats, create_writer

TZ = dt.timezone.utc


def snapshot(title: str = "wistful bedroom pop afternoon", **overrides) -> DaylistSnapshot:
    base = dict(
        title=title,
        captured_at=dt.datetime(2026, 8, 8, 14, 30, tzinfo=TZ),
        source="oembed",
        playlist_id="37i9dQZF1EP6YuccBxUcC1",
        segment=Segment.AFTERNOON,
        descriptors=("wistful", "bedroom", "pop"),
        local_date="2026-08-08",
        local_time="14:30:00",
    )
    base.update(overrides)
    return DaylistSnapshot(**base)


class WriterTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def build(self, fmt: str, name: str = "out", **options) -> Writer:
        return create_writer({"format": fmt, "path": str(self.tmp / name), **options})


class JsonlTests(WriterTestCase):
    def test_one_object_per_line(self):
        writer = self.build("jsonl", "d.jsonl")
        writer.write(snapshot("a afternoon"))
        writer.write(snapshot("b evening"))

        lines = (self.tmp / "d.jsonl").read_text().strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["title"], "a afternoon")
        self.assertEqual(json.loads(lines[1])["title"], "b evening")

    def test_creates_missing_parent_directories(self):
        writer = create_writer({"format": "jsonl", "path": str(self.tmp / "a/b/c.jsonl")})
        writer.write(snapshot())
        self.assertTrue((self.tmp / "a/b/c.jsonl").exists())

    def test_keeps_non_ascii_readable(self):
        writer = self.build("jsonl", "d.jsonl")
        writer.write(snapshot("café dreamcore late night"))
        self.assertIn("café", (self.tmp / "d.jsonl").read_text())


class CsvTests(WriterTestCase):
    def test_writes_header_once(self):
        writer = self.build("csv", "d.csv")
        writer.write(snapshot("a afternoon"))
        writer.write(snapshot("b evening"))

        rows = list(csv.reader((self.tmp / "d.csv").read_text().splitlines()))
        self.assertEqual(rows[0][0], "captured_at")
        self.assertEqual(len(rows), 3)

    def test_custom_column_subset(self):
        writer = self.build("csv", "d.csv", columns=["local_date", "segment", "title"])
        writer.write(snapshot())
        rows = list(csv.reader((self.tmp / "d.csv").read_text().splitlines()))
        self.assertEqual(rows[0], ["local_date", "segment", "title"])
        self.assertEqual(rows[1], ["2026-08-08", "afternoon", "wistful bedroom pop afternoon"])

    def test_commas_in_a_title_stay_in_one_field(self):
        writer = self.build("csv", "d.csv", columns=["title"])
        writer.write(snapshot("moody, dramatic, orchestral evening"))
        rows = list(csv.reader((self.tmp / "d.csv").read_text().splitlines()))
        self.assertEqual(rows[1], ["moody, dramatic, orchestral evening"])

    def test_rejects_an_unknown_column(self):
        with self.assertRaises(ConfigError):
            self.build("csv", "d.csv", columns=["nope"])


class JsonArrayTests(WriterTestCase):
    def test_accumulates_a_valid_array(self):
        writer = self.build("json", "d.json")
        writer.write(snapshot("a afternoon"))
        writer.write(snapshot("b evening"))

        data = json.loads((self.tmp / "d.json").read_text())
        self.assertEqual([entry["title"] for entry in data], ["a afternoon", "b evening"])

    def test_quarantines_a_corrupt_file_and_keeps_going(self):
        path = self.tmp / "d.json"
        path.write_text("{ this is not json")
        writer = create_writer({"format": "json", "path": str(path)})
        writer.write(snapshot())

        self.assertEqual(len(json.loads(path.read_text())), 1)
        self.assertTrue(list(self.tmp.glob("d.json.corrupt-*")))

    def test_rejects_a_json_object_at_the_top_level(self):
        path = self.tmp / "d.json"
        path.write_text('{"not": "an array"}')
        writer = create_writer({"format": "json", "path": str(path)})
        with self.assertRaises(WriterError):
            writer.write(snapshot())


class MarkdownTests(WriterTestCase):
    def test_table_header_then_rows(self):
        writer = self.build("markdown", "d.md", title="daylist history")
        writer.write(snapshot())
        text = (self.tmp / "d.md").read_text()
        self.assertIn("# daylist history", text)
        self.assertIn("| local date | local time | segment | title | source |", text)
        self.assertIn("| wistful bedroom pop afternoon |", text)

    def test_escapes_pipes_so_rows_do_not_split(self):
        writer = self.build("markdown", "d.md")
        writer.write(snapshot("weird | title evening"))
        body = (self.tmp / "d.md").read_text().splitlines()[-1]

        self.assertIn(r"weird \| title evening", body)
        # 5 columns means 6 cell delimiters; the escaped pipe is not one.
        delimiters = body.count("|") - body.count(r"\|")
        self.assertEqual(delimiters, 6)


class TemplateTests(WriterTestCase):
    def test_uses_the_supplied_line_format(self):
        writer = self.build("template", "d.txt", template="{local_date} [{segment}] {title}")
        writer.write(snapshot())
        self.assertEqual(
            (self.tmp / "d.txt").read_text().strip(),
            "2026-08-08 [afternoon] wistful bedroom pop afternoon",
        )

    def test_writes_the_header_once(self):
        writer = self.build("template", "d.txt", template="{title}", header="# titles")
        writer.write(snapshot("a afternoon"))
        writer.write(snapshot("b evening"))
        self.assertEqual(
            (self.tmp / "d.txt").read_text().splitlines(), ["# titles", "a afternoon", "b evening"]
        )

    def test_rejects_an_unknown_field_at_construction(self):
        with self.assertRaises(ConfigError) as ctx:
            self.build("template", "d.txt", template="{nope}")
        self.assertIn("nope", str(ctx.exception))

    def test_rejects_a_malformed_template(self):
        with self.assertRaises(ConfigError):
            self.build("template", "d.txt", template="{unclosed")

    def test_empty_optional_fields_render_as_blank(self):
        writer = self.build("template", "d.txt", template="[{description}]{title}")
        writer.write(snapshot(description=None))
        self.assertTrue((self.tmp / "d.txt").read_text().startswith("[]"))


class TextTests(WriterTestCase):
    def test_titles_only(self):
        writer = self.build("text", "d.txt")
        writer.write(snapshot("a afternoon"))
        writer.write(snapshot("b evening"))
        self.assertEqual((self.tmp / "d.txt").read_text(), "a afternoon\nb evening\n")


class SqliteTests(WriterTestCase):
    def test_inserts_a_row(self):
        writer = self.build("sqlite", "d.db")
        writer.write(snapshot())

        with sqlite3.connect(self.tmp / "d.db") as conn:
            rows = conn.execute("SELECT title, segment, source FROM daylist").fetchall()
        self.assertEqual(rows, [("wistful bedroom pop afternoon", "afternoon", "oembed")])

    def test_repeating_the_same_daylist_does_not_duplicate(self):
        writer = self.build("sqlite", "d.db")
        writer.write(snapshot())
        writer.write(snapshot())

        with sqlite3.connect(self.tmp / "d.db") as conn:
            count = conn.execute("SELECT COUNT(*) FROM daylist").fetchone()[0]
        self.assertEqual(count, 1)

    def test_a_new_day_is_a_new_row(self):
        writer = self.build("sqlite", "d.db")
        writer.write(snapshot())
        writer.write(snapshot(local_date="2026-08-09"))

        with sqlite3.connect(self.tmp / "d.db") as conn:
            count = conn.execute("SELECT COUNT(*) FROM daylist").fetchone()[0]
        self.assertEqual(count, 2)


class RegistryTests(WriterTestCase):
    def test_every_format_is_constructible(self):
        for fmt in available_formats():
            with self.subTest(fmt=fmt):
                self.build(fmt, f"out.{fmt}").write(snapshot())

    def test_unknown_format_is_a_config_error(self):
        with self.assertRaises(ConfigError):
            create_writer({"format": "yaml", "path": "x"})

    def test_missing_path_is_a_config_error(self):
        with self.assertRaises(ConfigError):
            create_writer({"format": "jsonl"})

    def test_unknown_option_is_a_config_error(self):
        with self.assertRaises(ConfigError):
            create_writer({"format": "text", "path": "x", "bogus": 1})


class _ExplodingWriter(Writer):
    name = "boom"

    def write(self, snapshot: DaylistSnapshot) -> None:
        raise WriterError("disk is on fire")


class MultiWriterTests(WriterTestCase):
    def test_one_failure_does_not_stop_the_others(self):
        good = self.build("jsonl", "d.jsonl")
        multi = MultiWriter([_ExplodingWriter(self.tmp / "boom"), good])

        report = multi.write_all(snapshot())

        self.assertTrue(report.any_succeeded)
        self.assertEqual(len(report.failed), 1)
        self.assertIn("disk is on fire", report.describe_failures())
        self.assertEqual(len((self.tmp / "d.jsonl").read_text().strip().splitlines()), 1)

    def test_reports_total_failure(self):
        multi = MultiWriter([_ExplodingWriter(self.tmp / "boom")])
        report = multi.write_all(snapshot())
        self.assertFalse(report.any_succeeded)

    def test_write_raises_when_anything_failed(self):
        multi = MultiWriter([_ExplodingWriter(self.tmp / "boom")])
        with self.assertRaises(WriterError):
            multi.write(snapshot())


if __name__ == "__main__":
    unittest.main()
