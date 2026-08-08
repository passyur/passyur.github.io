from __future__ import annotations

import gzip
import json
import unittest
import urllib.error

from daylist.errors import (
    AuthExpiredError,
    NotFoundError,
    PermanentError,
    RateLimitedError,
    TransientError,
)
from daylist.http import HttpClient, _redact
from tests.support import FakeOpener, FakeResponse, client, http_error, json_response


class RequestTests(unittest.TestCase):
    def test_returns_parsed_json(self):
        http = client([json_response({"name": "late night"})])
        self.assertEqual(http.get_json("https://example.test/x"), {"name": "late night"})

    def test_decodes_gzip_bodies(self):
        payload = gzip.compress(json.dumps({"ok": True}).encode())
        http = client([FakeResponse(payload, header_map={"Content-Encoding": "gzip"})])
        self.assertEqual(http.get_json("https://example.test/x"), {"ok": True})

    def test_query_parameters_are_appended(self):
        opener = FakeOpener([json_response({})])
        http = HttpClient(opener=opener, sleep=lambda _s: None)
        http.request("GET", "https://example.test/x", params={"a": "1", "b": None})
        self.assertIn("a=1", opener.requests[0].full_url)
        self.assertNotIn("b=", opener.requests[0].full_url)

    def test_invalid_json_is_transient(self):
        http = client([FakeResponse(b"<html>nope</html>")], max_attempts=1)
        with self.assertRaises(TransientError):
            http.get_json("https://example.test/x")


class RetryTests(unittest.TestCase):
    def test_retries_a_500_then_succeeds(self):
        opener = FakeOpener([http_error(500), json_response({"ok": 1})])
        http = HttpClient(opener=opener, max_attempts=3, sleep=lambda _s: None)
        self.assertEqual(http.get_json("https://example.test/x"), {"ok": 1})
        self.assertEqual(len(opener.requests), 2)

    def test_gives_up_after_max_attempts(self):
        opener = FakeOpener([http_error(503)])
        http = HttpClient(opener=opener, max_attempts=3, sleep=lambda _s: None)
        with self.assertRaises(TransientError):
            http.get_json("https://example.test/x")
        self.assertEqual(len(opener.requests), 3)

    def test_does_not_retry_a_permanent_error(self):
        opener = FakeOpener([http_error(400)])
        http = HttpClient(opener=opener, max_attempts=3, sleep=lambda _s: None)
        with self.assertRaises(PermanentError):
            http.get_json("https://example.test/x")
        self.assertEqual(len(opener.requests), 1)

    def test_network_errors_are_transient(self):
        opener = FakeOpener([urllib.error.URLError("dns went away")])
        http = HttpClient(opener=opener, max_attempts=1, sleep=lambda _s: None)
        with self.assertRaises(TransientError):
            http.get_json("https://example.test/x")

    def test_retry_after_header_drives_the_delay(self):
        slept: list[float] = []
        opener = FakeOpener([http_error(429, header_map={"Retry-After": "7"}), json_response({})])
        http = HttpClient(opener=opener, max_attempts=2, sleep=slept.append)
        http.get_json("https://example.test/x")
        self.assertEqual(slept, [7.0])

    def test_absurd_retry_after_is_clamped(self):
        slept: list[float] = []
        opener = FakeOpener(
            [http_error(429, header_map={"Retry-After": "999999"}), json_response({})]
        )
        http = HttpClient(opener=opener, max_attempts=2, sleep=slept.append)
        http.get_json("https://example.test/x")
        self.assertEqual(slept, [3600.0])


class ClassificationTests(unittest.TestCase):
    def test_401_is_auth_expired(self):
        http = client([http_error(401)], max_attempts=1)
        with self.assertRaises(AuthExpiredError):
            http.get_json("https://example.test/x")

    def test_404_mentions_the_api_restriction(self):
        http = client([http_error(404)], max_attempts=1)
        with self.assertRaises(NotFoundError) as ctx:
            http.get_json("https://example.test/x")
        self.assertIn("Web API access", str(ctx.exception))

    def test_403_is_permanent_and_explains_itself(self):
        http = client([http_error(403)], max_attempts=1)
        with self.assertRaises(PermanentError) as ctx:
            http.get_json("https://example.test/x")
        self.assertIn("algorithmic", str(ctx.exception))

    def test_429_carries_retry_after(self):
        http = client([http_error(429, header_map={"Retry-After": "12"})], max_attempts=1)
        with self.assertRaises(RateLimitedError) as ctx:
            http.get_json("https://example.test/x")
        self.assertEqual(ctx.exception.retry_after, 12.0)


class RedactionTests(unittest.TestCase):
    def test_strips_query_values(self):
        redacted = _redact("https://accounts.spotify.com/api/token?code=SECRET&state=xyz")
        self.assertNotIn("SECRET", redacted)
        self.assertIn("code=", redacted)

    def test_leaves_plain_urls_alone(self):
        url = "https://open.spotify.com/playlist/abc"
        self.assertEqual(_redact(url), url)


if __name__ == "__main__":
    unittest.main()
