from __future__ import annotations

import datetime as dt
import tempfile
import unittest
from pathlib import Path

from daylist.config import Config, apply_env_overrides, load_config
from daylist.errors import ConfigError
from daylist.models import Segment

MINIMAL = """
[spotify]
playlist = "https://open.spotify.com/playlist/37i9dQZF1EP6YuccBxUcC1"

[[outputs]]
format = "jsonl"
path = "data/daylist.jsonl"
"""


class ConfigFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, text: str, name: str = "daylist.toml") -> str:
        path = self.tmp / name
        path.write_text(text)
        return str(path)

    def test_loads_a_minimal_toml_config(self):
        config = load_config(self.write(MINIMAL), env={})
        self.assertEqual(config.spotify.playlist_id, "37i9dQZF1EP6YuccBxUcC1")
        self.assertEqual(config.outputs, [{"format": "jsonl", "path": "data/daylist.jsonl"}])
        self.assertEqual(config.tracker.poll_interval, 900.0)

    def test_loads_json_config(self):
        path = self.write(
            '{"spotify": {"playlist": "37i9dQZF1EP6YuccBxUcC1"},'
            ' "outputs": [{"format": "csv", "path": "x.csv"}]}',
            "daylist.json",
        )
        config = load_config(path, env={})
        self.assertEqual(config.outputs[0]["format"], "csv")

    def test_missing_config_file_is_an_error(self):
        with self.assertRaises(ConfigError):
            load_config(str(self.tmp / "nope.toml"), env={})

    def test_malformed_toml_is_an_error(self):
        with self.assertRaises(ConfigError):
            load_config(self.write("this is not = = toml"), env={})

    def test_unknown_key_is_rejected(self):
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.write(MINIMAL + "\n[tracker]\npol_interval = 60\n"), env={})
        self.assertIn("pol_interval", str(ctx.exception))

    def test_segment_times_are_parsed(self):
        config = load_config(
            self.write(MINIMAL + '\n[tracker.segment_times]\nevening = "18:30"\n'), env={}
        )
        parsed = config.tracker.parsed_segment_times()
        self.assertEqual(parsed[Segment.EVENING], dt.time(18, 30))

    def test_unknown_segment_name_is_rejected(self):
        with self.assertRaises(ConfigError):
            load_config(
                self.write(MINIMAL + '\n[tracker.segment_times]\nbrunch = "11:00"\n'), env={}
            )

    def test_malformed_segment_time_is_rejected(self):
        with self.assertRaises(ConfigError):
            load_config(
                self.write(MINIMAL + '\n[tracker.segment_times]\nevening = "half six"\n'), env={}
            )


class ValidationTests(unittest.TestCase):
    def base(self) -> Config:
        config = Config()
        config.spotify.playlist = "37i9dQZF1EP6YuccBxUcC1"
        return config

    def test_defaults_validate(self):
        self.base().validate()

    def test_unknown_source_is_rejected(self):
        config = self.base()
        config.tracker.sources = ("webapi", "telepathy")
        with self.assertRaises(ConfigError):
            config.validate()

    def test_empty_sources_is_rejected(self):
        config = self.base()
        config.tracker.sources = ()
        with self.assertRaises(ConfigError):
            config.validate()

    def test_too_fast_polling_is_rejected(self):
        config = self.base()
        config.tracker.poll_interval = 5
        with self.assertRaises(ConfigError) as ctx:
            config.validate()
        self.assertIn("rate limits", str(ctx.exception))

    def test_backoff_below_poll_interval_is_rejected(self):
        config = self.base()
        config.tracker.max_backoff = 60
        with self.assertRaises(ConfigError):
            config.validate()

    def test_no_outputs_is_rejected(self):
        config = self.base()
        config.outputs = []
        with self.assertRaises(ConfigError):
            config.validate()

    def test_unknown_output_format_is_rejected(self):
        config = self.base()
        config.outputs = [{"format": "parquet", "path": "x"}]
        with self.assertRaises(ConfigError):
            config.validate()

    def test_bad_playlist_is_rejected(self):
        config = self.base()
        config.spotify.playlist = "https://example.com/nope"
        with self.assertRaises(ConfigError):
            config.validate()

    def test_unknown_timezone_is_rejected(self):
        config = self.base()
        config.tracker.timezone = "Mars/Olympus_Mons"
        with self.assertRaises(ConfigError):
            config.validate()

    def test_blank_timezone_falls_back_to_local(self):
        self.assertIsNotNone(Config().tracker.tzinfo())


class EnvOverrideTests(unittest.TestCase):
    def test_scalars_override_the_file(self):
        config = apply_env_overrides(
            Config(),
            {
                "DAYLIST_CLIENT_ID": "cid",
                "DAYLIST_PLAYLIST": "37i9dQZF1EP6YuccBxUcC1",
                "DAYLIST_POLL_INTERVAL": "600",
                "DAYLIST_TIMEZONE": "Europe/Berlin",
            },
        )
        self.assertEqual(config.spotify.client_id, "cid")
        self.assertEqual(config.tracker.poll_interval, 600.0)
        self.assertEqual(config.tracker.timezone, "Europe/Berlin")

    def test_non_numeric_interval_is_an_error(self):
        with self.assertRaises(ConfigError):
            apply_env_overrides(Config(), {"DAYLIST_POLL_INTERVAL": "soon"})

    def test_sources_list_is_split(self):
        config = apply_env_overrides(Config(), {"DAYLIST_SOURCES": "oembed, scrape"})
        self.assertEqual(config.tracker.sources, ("oembed", "scrape"))

    def test_outputs_are_parsed(self):
        config = apply_env_overrides(
            Config(), {"DAYLIST_OUTPUT": "jsonl:/var/lib/d.jsonl,csv:/var/lib/d.csv"}
        )
        self.assertEqual(
            config.outputs,
            [
                {"format": "jsonl", "path": "/var/lib/d.jsonl"},
                {"format": "csv", "path": "/var/lib/d.csv"},
            ],
        )

    def test_malformed_output_spec_is_an_error(self):
        with self.assertRaises(ConfigError):
            apply_env_overrides(Config(), {"DAYLIST_OUTPUT": "jsonl"})

    def test_empty_values_are_ignored(self):
        config = apply_env_overrides(Config(), {"DAYLIST_CLIENT_ID": ""})
        self.assertEqual(config.spotify.client_id, "")

    def test_log_json_flag(self):
        self.assertTrue(apply_env_overrides(Config(), {"DAYLIST_LOG_JSON": "true"}).logging.json)
        self.assertFalse(apply_env_overrides(Config(), {"DAYLIST_LOG_JSON": "no"}).logging.json)


if __name__ == "__main__":
    unittest.main()
