from __future__ import annotations

import datetime as dt
import unittest
from zoneinfo import ZoneInfo

from daylist.errors import (
    AllSourcesFailedError,
    NotFoundError,
    PermanentError,
    TransientError,
)
from daylist.models import Segment
from daylist.sources import ChainSource, OEmbedSource, ScrapeSource, Source, WebApiSource
from daylist.sources.base import make_snapshot
from daylist.sources.scrape import extract_title
from daylist.sources.webapi import clean_description
from tests.support import FakeOpener, FakeResponse, client, http_error, json_response

NY = ZoneInfo("America/New_York")
PLAYLIST = "37i9dQZF1EP6YuccBxUcC1"


class StubAuth:
    def __init__(self, token: str = "tok") -> None:
        self.token = token
        self.forced = 0

    def access_token(self, *, force_refresh: bool = False) -> str:
        if force_refresh:
            self.forced += 1
            self.token = f"{self.token}-refreshed"
        return self.token

    def has_credentials(self) -> bool:
        return True


class MakeSnapshotTests(unittest.TestCase):
    def test_derives_parsed_and_local_fields(self):
        now = dt.datetime(2026, 8, 8, 20, 5, tzinfo=dt.timezone.utc)
        snap = make_snapshot(
            title="  wistful bedroom pop   tuesday afternoon ",
            source="test",
            tz=NY,
            now=now,
        )
        self.assertEqual(snap.title, "wistful bedroom pop tuesday afternoon")
        self.assertEqual(snap.segment, Segment.AFTERNOON)
        self.assertEqual(snap.weekday, "tuesday")
        self.assertEqual(snap.descriptors, ("wistful", "bedroom", "pop"))
        self.assertEqual(snap.local_date, "2026-08-08")
        self.assertEqual(snap.local_time, "16:05:00")  # UTC-4 in August

    def test_empty_title_is_transient(self):
        with self.assertRaises(TransientError):
            make_snapshot(title="   ", source="test", tz=NY)

    def test_identity_ignores_snapshot_id_churn(self):
        now = dt.datetime(2026, 8, 8, 20, 5, tzinfo=dt.timezone.utc)
        first = make_snapshot(title="a afternoon", source="t", tz=NY, now=now, snapshot_id="x")
        second = make_snapshot(title="a afternoon", source="t", tz=NY, now=now, snapshot_id="y")
        self.assertEqual(first.identity(), second.identity())


class OEmbedSourceTests(unittest.TestCase):
    def test_reads_the_title(self):
        http = client([json_response({"title": "sunny indie pop afternoon", "thumbnail_url": "u"})])
        snap = OEmbedSource(PLAYLIST, tz=NY, http=http).fetch()

        self.assertEqual(snap.title, "sunny indie pop afternoon")
        self.assertEqual(snap.segment, Segment.AFTERNOON)
        self.assertEqual(snap.source, "oembed")
        self.assertEqual(snap.image_url, "u")
        self.assertEqual(snap.playlist_id, PLAYLIST)

    def test_missing_title_is_not_found(self):
        http = client([json_response({"thumbnail_url": "u"})], max_attempts=1)
        with self.assertRaises(NotFoundError):
            OEmbedSource(PLAYLIST, tz=NY, http=http).fetch()

    def test_sends_the_playlist_url_as_a_parameter(self):
        opener = FakeOpener([json_response({"title": "x evening"})])
        http = client([])
        http._opener = opener
        OEmbedSource(PLAYLIST, tz=NY, http=http).fetch()
        self.assertIn(PLAYLIST, opener.requests[0].full_url)


class WebApiSourceTests(unittest.TestCase):
    PAYLOAD = {
        "name": "hypnotic drum and bass late night",
        "description": "your daylist &amp; <a href='#'>more</a>",
        "snapshot_id": "abc",
        "images": [{"url": "https://img.test/1.jpg"}],
        "tracks": {"total": 50},
        "external_urls": {"spotify": "https://open.spotify.com/playlist/x"},
    }

    def test_maps_the_full_payload(self):
        http = client([json_response(self.PAYLOAD)])
        snap = WebApiSource(PLAYLIST, StubAuth(), tz=NY, http=http).fetch()

        self.assertEqual(snap.title, "hypnotic drum and bass late night")
        self.assertEqual(snap.segment, Segment.LATE_NIGHT)
        self.assertEqual(snap.snapshot_id, "abc")
        self.assertEqual(snap.track_count, 50)
        self.assertEqual(snap.image_url, "https://img.test/1.jpg")
        self.assertEqual(snap.description, "your daylist & more")

    def test_sends_a_bearer_token(self):
        opener = FakeOpener([json_response(self.PAYLOAD)])
        http = client([])
        http._opener = opener
        WebApiSource(PLAYLIST, StubAuth("secret"), tz=NY, http=http).fetch()
        self.assertEqual(opener.requests[0].get_header("Authorization"), "Bearer secret")

    def test_retries_once_after_a_401(self):
        auth = StubAuth()
        opener = FakeOpener([http_error(401), json_response(self.PAYLOAD)])
        http = client([], max_attempts=1)
        http._opener = opener

        snap = WebApiSource(PLAYLIST, auth, tz=NY, http=http).fetch()

        self.assertEqual(auth.forced, 1)
        self.assertEqual(snap.title, "hypnotic drum and bass late night")
        self.assertEqual(opener.requests[1].get_header("Authorization"), "Bearer tok-refreshed")

    def test_404_surfaces_as_not_found(self):
        http = client([http_error(404)], max_attempts=1)
        with self.assertRaises(NotFoundError):
            WebApiSource(PLAYLIST, StubAuth(), tz=NY, http=http).fetch()

    def test_payload_without_a_name_is_transient(self):
        http = client([json_response({"snapshot_id": "abc"})], max_attempts=1)
        with self.assertRaises(TransientError):
            WebApiSource(PLAYLIST, StubAuth(), tz=NY, http=http).fetch()


class CleanDescriptionTests(unittest.TestCase):
    def test_unescapes_and_strips_markup(self):
        self.assertEqual(clean_description("a &amp; <b>b</b>"), "a & b")

    def test_empty_becomes_none(self):
        self.assertIsNone(clean_description(""))
        self.assertIsNone(clean_description(None))


PAGE = """
<!doctype html><html><head>
<meta property="og:title" content="moody synthwave evening">
<meta property="og:description" content="your daylist">
<title>moody synthwave evening - playlist by Spotify | Spotify</title>
</head><body>...</body></html>
"""


class ScrapeSourceTests(unittest.TestCase):
    def test_prefers_open_graph_tags(self):
        http = client([FakeResponse(PAGE.encode())])
        snap = ScrapeSource(PLAYLIST, tz=NY, http=http).fetch()
        self.assertEqual(snap.title, "moody synthwave evening")
        self.assertEqual(snap.description, "your daylist")
        self.assertEqual(snap.segment, Segment.EVENING)

    def test_falls_back_to_the_title_tag(self):
        page = "<html><head><title>jazzy lofi afternoon - playlist by Spotify | Spotify</title></head></html>"
        title, _ = extract_title(page)
        self.assertEqual(title, "jazzy lofi afternoon")

    def test_no_title_anywhere_is_not_found(self):
        http = client([FakeResponse(b"<html><head></head></html>")], max_attempts=1)
        with self.assertRaises(NotFoundError):
            ScrapeSource(PLAYLIST, tz=NY, http=http).fetch()

    def test_generic_shell_page_is_transient(self):
        page = '<html><head><meta property="og:title" content="Spotify"></head></html>'
        http = client([FakeResponse(page.encode())], max_attempts=1)
        with self.assertRaises(TransientError):
            ScrapeSource(PLAYLIST, tz=NY, http=http).fetch()


class _StubSource(Source):
    def __init__(self, name: str, result):
        self.name = name
        self.result = result
        self.calls = 0

    def fetch(self):
        self.calls += 1
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def _snap(title="x afternoon"):
    return make_snapshot(title=title, source="stub", tz=NY)


class ChainSourceTests(unittest.TestCase):
    def test_returns_the_first_success_without_calling_the_rest(self):
        first = _StubSource("a", _snap("from a afternoon"))
        second = _StubSource("b", _snap("from b afternoon"))

        snap = ChainSource([first, second]).fetch()

        self.assertEqual(snap.title, "from a afternoon")
        self.assertEqual(second.calls, 0)

    def test_falls_through_a_transient_failure(self):
        chain = ChainSource([_StubSource("a", TransientError("nope")), _StubSource("b", _snap())])
        self.assertEqual(chain.fetch().title, "x afternoon")

    def test_raises_when_everything_fails(self):
        chain = ChainSource(
            [_StubSource("a", TransientError("a down")), _StubSource("b", NotFoundError("b gone"))]
        )
        with self.assertRaises(AllSourcesFailedError) as ctx:
            chain.fetch()
        self.assertEqual(set(ctx.exception.failures), {"a", "b"})
        self.assertFalse(ctx.exception.all_permanent)

    def test_all_permanent_is_flagged(self):
        chain = ChainSource([_StubSource("a", PermanentError("revoked"))])
        with self.assertRaises(AllSourcesFailedError) as ctx:
            chain.fetch()
        self.assertTrue(ctx.exception.all_permanent)

    def test_a_permanently_failed_source_is_skipped_next_time(self):
        broken = _StubSource("a", PermanentError("revoked"))
        good = _StubSource("b", _snap())
        chain = ChainSource([broken, good])

        chain.fetch()
        chain.fetch()

        self.assertEqual(broken.calls, 1)
        self.assertEqual(good.calls, 2)

    def test_reset_re_enables_a_disabled_source(self):
        broken = _StubSource("a", PermanentError("revoked"))
        chain = ChainSource([broken, _StubSource("b", _snap())])

        chain.fetch()
        chain.reset()
        chain.fetch()

        self.assertEqual(broken.calls, 2)

    def test_an_unexpected_exception_does_not_escape(self):
        chain = ChainSource([_StubSource("a", RuntimeError("bug")), _StubSource("b", _snap())])
        self.assertEqual(chain.fetch().title, "x afternoon")

    def test_rejects_an_empty_chain(self):
        with self.assertRaises(ValueError):
            ChainSource([])


if __name__ == "__main__":
    unittest.main()
