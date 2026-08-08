from __future__ import annotations

import unittest

from daylist.errors import ConfigError
from daylist.ids import parse_playlist_id, playlist_uri, playlist_url

PLAYLIST_ID = "37i9dQZF1EP6YuccBxUcC1"


class ParsePlaylistIdTests(unittest.TestCase):
    def test_bare_id(self):
        self.assertEqual(parse_playlist_id(PLAYLIST_ID), PLAYLIST_ID)

    def test_share_link_with_tracking_parameters(self):
        link = f"https://open.spotify.com/playlist/{PLAYLIST_ID}?si=abc123&pt=xyz"
        self.assertEqual(parse_playlist_id(link), PLAYLIST_ID)

    def test_locale_prefixed_link(self):
        link = f"https://open.spotify.com/intl-de/playlist/{PLAYLIST_ID}"
        self.assertEqual(parse_playlist_id(link), PLAYLIST_ID)

    def test_uri_form(self):
        self.assertEqual(parse_playlist_id(f"spotify:playlist:{PLAYLIST_ID}"), PLAYLIST_ID)

    def test_surrounding_whitespace_is_tolerated(self):
        self.assertEqual(parse_playlist_id(f"  {PLAYLIST_ID}\n"), PLAYLIST_ID)

    def test_rejects_empty(self):
        with self.assertRaises(ConfigError):
            parse_playlist_id("   ")

    def test_rejects_a_non_spotify_url(self):
        with self.assertRaises(ConfigError):
            parse_playlist_id("https://example.com/playlist/abc")

    def test_rejects_an_album_url(self):
        with self.assertRaises(ConfigError):
            parse_playlist_id(f"https://open.spotify.com/album/{PLAYLIST_ID}")

    def test_rejects_garbage(self):
        with self.assertRaises(ConfigError):
            parse_playlist_id("not a playlist!")


class UrlHelperTests(unittest.TestCase):
    def test_round_trip(self):
        self.assertEqual(parse_playlist_id(playlist_url(PLAYLIST_ID)), PLAYLIST_ID)
        self.assertEqual(parse_playlist_id(playlist_uri(PLAYLIST_ID)), PLAYLIST_ID)


if __name__ == "__main__":
    unittest.main()
