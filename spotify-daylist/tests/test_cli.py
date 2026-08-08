from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from daylist.cli import EXIT_CONFIG, EXIT_ERROR, EXIT_OK, main
from daylist.config import load_config


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_formats_lists_every_format_and_field(self):
        code, out, _ = run(["formats"])
        self.assertEqual(code, EXIT_OK)
        for fmt in ("jsonl", "csv", "json", "markdown", "sqlite", "template", "text"):
            self.assertIn(fmt, out)
        self.assertIn("{title}", out)
        self.assertIn("{segment}", out)

    def test_init_writes_a_config_that_loads(self):
        path = self.tmp / "daylist.toml"
        code, out, _ = run(["init", str(path)])

        self.assertEqual(code, EXIT_OK)
        self.assertTrue(path.exists())
        self.assertIn("Next steps", out)

        # The example must be valid once a playlist is filled in.
        text = path.read_text().replace(
            'playlist = ""', 'playlist = "37i9dQZF1EP6YuccBxUcC1"'
        )
        path.write_text(text)
        config = load_config(str(path), env={})
        self.assertEqual(config.spotify.playlist_id, "37i9dQZF1EP6YuccBxUcC1")
        self.assertEqual(len(config.outputs), 2)

    def test_init_refuses_to_clobber(self):
        path = self.tmp / "daylist.toml"
        path.write_text("keep me")
        code, _, err = run(["init", str(path)])

        self.assertEqual(code, EXIT_ERROR)
        self.assertIn("--force", err)
        self.assertEqual(path.read_text(), "keep me")

    def test_init_force_overwrites(self):
        path = self.tmp / "daylist.toml"
        path.write_text("old")
        self.assertEqual(run(["init", str(path), "--force"])[0], EXIT_OK)
        self.assertIn("[spotify]", path.read_text())

    def test_missing_config_file_exits_with_the_config_code(self):
        code, _, err = run(["--config", str(self.tmp / "nope.toml"), "check"])
        self.assertEqual(code, EXIT_CONFIG)
        self.assertIn("configuration error", err)

    def test_check_without_a_playlist_explains_what_to_do(self):
        path = self.tmp / "daylist.toml"
        path.write_text(
            '[spotify]\nplaylist = ""\n\n[[outputs]]\nformat = "jsonl"\npath = "d.jsonl"\n'
        )
        code, out, _ = run(["--config", str(path), "check"])

        self.assertEqual(code, EXIT_CONFIG)
        self.assertIn("NOT SET", out)
        self.assertIn("Copy link", out)

    def test_status_with_no_history(self):
        path = self.tmp / "daylist.toml"
        path.write_text(
            f'[spotify]\nplaylist = "37i9dQZF1EP6YuccBxUcC1"\n\n'
            f'[tracker]\nstate_file = "{self.tmp / "state.json"}"\n\n'
            f'[[outputs]]\nformat = "jsonl"\npath = "{self.tmp / "d.jsonl"}"\n'
        )
        code, out, _ = run(["--config", str(path), "status"])

        self.assertEqual(code, EXIT_OK)
        self.assertIn("nothing recorded yet", out)

    def test_login_without_a_client_id_explains_the_dashboard_step(self):
        path = self.tmp / "daylist.toml"
        path.write_text(
            '[spotify]\nplaylist = "37i9dQZF1EP6YuccBxUcC1"\n\n'
            '[[outputs]]\nformat = "jsonl"\npath = "d.jsonl"\n'
        )
        code, _, err = run(["--config", str(path), "login"])

        self.assertEqual(code, EXIT_CONFIG)
        self.assertIn("developer.spotify.com", err)

    def test_no_command_is_a_usage_error(self):
        with self.assertRaises(SystemExit):
            run([])


if __name__ == "__main__":
    unittest.main()
