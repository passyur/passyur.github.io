from __future__ import annotations

import unittest

from daylist.discovery import Candidate, discover_daylist
from tests.support import client, json_response
from tests.test_sources import StubAuth


def playlist(name: str, pid: str = "abc123def456ghi789jkl0", owner: str = "Spotify") -> dict:
    return {
        "id": pid,
        "name": name,
        "owner": {"display_name": owner, "id": owner.lower()},
        "external_urls": {"spotify": f"https://open.spotify.com/playlist/{pid}"},
    }


def page(items: list[dict], next_url: str | None = None) -> dict:
    return {"items": items, "next": next_url}


class ConfidenceTests(unittest.TestCase):
    def test_spotify_owned_daypart_title_is_high(self):
        self.assertEqual(
            Candidate("id", "moody jazz evening", "Spotify", "u").confidence, "high"
        )

    def test_user_owned_daypart_title_is_medium(self):
        self.assertEqual(Candidate("id", "moody jazz evening", "jacob", "u").confidence, "medium")

    def test_no_daypart_is_low(self):
        self.assertEqual(Candidate("id", "road trip", "Spotify", "u").confidence, "low")


class DiscoverTests(unittest.TestCase):
    def test_finds_the_daylist_among_ordinary_playlists(self):
        http = client(
            [
                json_response(
                    page(
                        [
                            playlist("Discover Weekly"),
                            playlist("wistful bedroom pop tuesday afternoon", pid="daylistid00000000000000"),
                            playlist("gym"),
                        ]
                    )
                )
            ]
        )
        found = discover_daylist(http, StubAuth())

        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].playlist_id, "daylistid00000000000000")

    def test_ranks_high_confidence_first(self):
        http = client(
            [
                json_response(
                    page(
                        [
                            playlist("chill evening", pid="userowned0000000000000", owner="jacob"),
                            playlist("hyperpop late night", pid="spotifyowned000000000"),
                        ]
                    )
                )
            ]
        )
        found = discover_daylist(http, StubAuth())
        self.assertEqual([c.confidence for c in found], ["high", "medium"])

    def test_returns_empty_when_nothing_matches(self):
        http = client([json_response(page([playlist("Discover Weekly"), playlist("gym")]))])
        self.assertEqual(discover_daylist(http, StubAuth()), [])

    def test_stops_paging_on_a_short_page(self):
        http = client([json_response(page([playlist("moody evening")], next_url=None))])
        self.assertEqual(len(discover_daylist(http, StubAuth())), 1)

    def test_tolerates_junk_items(self):
        http = client([json_response({"items": ["not a dict", {"name": "x evening"}, None]})])
        # The item without an id is skipped rather than crashing discovery.
        self.assertEqual(discover_daylist(http, StubAuth()), [])


if __name__ == "__main__":
    unittest.main()
