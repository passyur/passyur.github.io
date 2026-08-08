"""oEmbed source -- unauthenticated, and the most likely fallback to survive.

``open.spotify.com/oembed`` is a public endpoint meant for embedding, so it is
not subject to the Web API's algorithmic-playlist restriction.  It returns the
playlist title and a thumbnail, and nothing else; no description, no snapshot
id.  For tracking titles that is exactly enough.
"""

from __future__ import annotations

import datetime as dt

from ..errors import NotFoundError, TransientError
from ..http import HttpClient
from ..ids import playlist_url
from ..models import DaylistSnapshot
from .base import Source, make_snapshot

OEMBED_URL = "https://open.spotify.com/oembed"


class OEmbedSource(Source):
    name = "oembed"

    def __init__(
        self,
        playlist_id: str,
        *,
        tz: dt.tzinfo,
        http: HttpClient | None = None,
    ) -> None:
        self.playlist_id = playlist_id
        self.tz = tz
        self.http = http or HttpClient()

    def fetch(self) -> DaylistSnapshot:
        url = playlist_url(self.playlist_id)
        payload = self.http.get_json(OEMBED_URL, params={"url": url})

        if not isinstance(payload, dict):
            raise TransientError(f"unexpected oEmbed payload type: {type(payload).__name__}")

        title = payload.get("title")
        if not isinstance(title, str) or not title.strip():
            raise NotFoundError(
                "oEmbed returned no title; the playlist may be private or the ID may be wrong"
            )

        return make_snapshot(
            title=title,
            source=self.name,
            tz=self.tz,
            playlist_id=self.playlist_id,
            image_url=payload.get("thumbnail_url"),
            playlist_url=url,
        )
