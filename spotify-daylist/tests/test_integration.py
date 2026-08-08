"""End-to-end runs against a local HTTP server.

Everything else in the suite uses a fake opener.  This exercises the real
path -- sockets, HTTP parsing, source chain, writers, state file -- so a
regression in the wiring between those pieces cannot pass unnoticed.
"""

from __future__ import annotations

import csv
import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from daylist.config import Config
from daylist.http import HttpClient
from daylist.runner import Runner

PLAYLIST = "37i9dQZF1EP6YuccBxUcC1"


class FakeSpotify:
    """A loopback stand-in for open.spotify.com's oEmbed and page endpoints."""

    def __init__(self) -> None:
        self.title = "wistful bedroom pop tuesday afternoon"
        self.status = 200
        self.requests = 0
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def oembed_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/oembed"

    def _handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:  # noqa: N802
                outer.requests += 1
                if outer.status != 200:
                    self.send_error(outer.status)
                    return
                body = json.dumps(
                    {
                        "title": outer.title,
                        "thumbnail_url": "https://img.test/1.jpg",
                        "provider_name": "Spotify",
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                """Quiet."""

        return Handler

    def __enter__(self) -> "FakeSpotify":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> bool:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
        return False


def direct_client() -> HttpClient:
    """An HttpClient that ignores proxy environment variables."""
    return HttpClient(
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({})),
        max_attempts=2,
        sleep=lambda _s: None,
    )


class IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def config(self) -> Config:
        config = Config()
        config.spotify.playlist = PLAYLIST
        config.tracker.sources = ("oembed",)
        config.tracker.timezone = "America/New_York"
        config.tracker.state_file = str(self.tmp / "state.json")
        config.outputs = [
            {"format": "jsonl", "path": str(self.tmp / "daylist.jsonl")},
            {"format": "csv", "path": str(self.tmp / "daylist.csv")},
            {"format": "sqlite", "path": str(self.tmp / "daylist.db")},
            {
                "format": "template",
                "path": str(self.tmp / "daylist.txt"),
                "template": "{local_date} [{segment}] {title}",
            },
        ]
        config.validate()
        return config

    def test_full_day_of_changes_lands_in_every_format(self):
        titles = [
            "gentle acoustic tuesday early morning",
            "upbeat funk tuesday morning",
            "wistful bedroom pop tuesday afternoon",
            "smoky jazz tuesday evening",
            "hypnotic drum and bass tuesday late night",
        ]

        with FakeSpotify() as spotify:
            with mock.patch("daylist.sources.oembed.OEMBED_URL", spotify.oembed_url):
                runner = Runner(self.config(), http=direct_client())
                self.addCleanup(runner.close)

                for title in titles:
                    spotify.title = title
                    self.assertTrue(runner.poll_once().changed, title)
                    # Polling again mid-daypart must not duplicate the record.
                    self.assertFalse(runner.poll_once().changed, title)

        lines = (self.tmp / "daylist.jsonl").read_text().strip().splitlines()
        self.assertEqual([json.loads(line)["title"] for line in lines], titles)

        segments = [json.loads(line)["segment"] for line in lines]
        self.assertEqual(
            segments, ["early morning", "morning", "afternoon", "evening", "late night"]
        )

        rows = list(csv.DictReader((self.tmp / "daylist.csv").read_text().splitlines()))
        self.assertEqual([row["title"] for row in rows], titles)

        text = (self.tmp / "daylist.txt").read_text().strip().splitlines()
        self.assertEqual(len(text), 5)
        self.assertIn("[early morning] gentle acoustic tuesday early morning", text[0])

        import sqlite3

        with sqlite3.connect(self.tmp / "daylist.db") as conn:
            db_titles = [r[0] for r in conn.execute("SELECT title FROM daylist ORDER BY id")]
        self.assertEqual(db_titles, titles)

    def test_restart_does_not_duplicate_the_current_daylist(self):
        with FakeSpotify() as spotify:
            with mock.patch("daylist.sources.oembed.OEMBED_URL", spotify.oembed_url):
                first = Runner(self.config(), http=direct_client())
                first.poll_once()
                first.close()

                second = Runner(self.config(), http=direct_client())
                result = second.poll_once()
                second.close()

        self.assertFalse(result.changed)
        self.assertEqual(len((self.tmp / "daylist.jsonl").read_text().strip().splitlines()), 1)

    def test_server_errors_do_not_stop_the_loop(self):
        with FakeSpotify() as spotify:
            with mock.patch("daylist.sources.oembed.OEMBED_URL", spotify.oembed_url):
                runner = Runner(self.config(), http=direct_client())
                self.addCleanup(runner.close)
                runner._sleep = lambda _delay: None  # type: ignore[method-assign]

                spotify.status = 503
                runner.run(max_polls=2, install_signals=False)
                self.assertEqual(runner.state.consecutive_failures, 2)
                self.assertFalse((self.tmp / "daylist.jsonl").exists())

                # Recovery needs no restart and no intervention.
                spotify.status = 200
                runner.run(max_polls=1, install_signals=False)

        self.assertEqual(runner.state.consecutive_failures, 0)
        self.assertEqual(len((self.tmp / "daylist.jsonl").read_text().strip().splitlines()), 1)

    def test_a_dead_endpoint_is_survivable(self):
        # Nothing listening on the port at all: connection refused every time.
        with mock.patch("daylist.sources.oembed.OEMBED_URL", "http://127.0.0.1:9/oembed"):
            runner = Runner(self.config(), http=direct_client())
            self.addCleanup(runner.close)
            result = runner.poll_once()

        self.assertIsNotNone(result.error)
        self.assertEqual(runner.state.consecutive_failures, 1)


if __name__ == "__main__":
    unittest.main()
