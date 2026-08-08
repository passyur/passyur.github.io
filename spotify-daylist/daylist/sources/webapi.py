"""Official Web API source.

Richest of the three -- it is the only one that returns the description,
snapshot id, and track count -- but also the one most likely to be refused.
Since 27 Nov 2024 Spotify returns 404 on algorithmic playlists (daylist among
them) for apps created after that date, which is why the chain exists.
"""

from __future__ import annotations

import datetime as dt
import html
import logging
import re

from ..auth import SpotifyAuth
from ..errors import AuthExpiredError, TransientError
from ..http import HttpClient
from ..ids import playlist_url
from ..models import DaylistSnapshot
from .base import Source, make_snapshot

log = logging.getLogger(__name__)

API_BASE = "https://api.spotify.com/v1"

#: Ask only for what we record.  Smaller responses, and no listening data.
PLAYLIST_FIELDS = "name,description,snapshot_id,images(url),tracks(total),external_urls(spotify)"

_TAG_RE = re.compile(r"<[^>]+>")


def clean_description(raw: str | None) -> str | None:
    """Spotify descriptions arrive HTML-escaped and may contain anchors."""
    if not raw:
        return None
    text = html.unescape(_TAG_RE.sub(" ", raw))
    return " ".join(text.split()) or None


class WebApiSource(Source):
    name = "webapi"

    def __init__(
        self,
        playlist_id: str,
        auth: SpotifyAuth,
        *,
        tz: dt.tzinfo,
        http: HttpClient | None = None,
    ) -> None:
        self.playlist_id = playlist_id
        self.auth = auth
        self.tz = tz
        self.http = http or HttpClient()

    def fetch(self) -> DaylistSnapshot:
        payload = self._get_playlist()

        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            raise TransientError("playlist response had no usable name field")

        images = payload.get("images") or []
        image_url = images[0].get("url") if images and isinstance(images[0], dict) else None
        tracks = payload.get("tracks") or {}
        external = payload.get("external_urls") or {}

        return make_snapshot(
            title=name,
            source=self.name,
            tz=self.tz,
            playlist_id=self.playlist_id,
            description=clean_description(payload.get("description")),
            snapshot_id=payload.get("snapshot_id"),
            track_count=tracks.get("total") if isinstance(tracks, dict) else None,
            image_url=image_url,
            playlist_url=external.get("spotify") or playlist_url(self.playlist_id),
        )

    def _get_playlist(self) -> dict:
        url = f"{API_BASE}/playlists/{self.playlist_id}"
        params = {"fields": PLAYLIST_FIELDS, "additional_types": "track"}

        try:
            token = self.auth.access_token()
            response = self.http.request(
                "GET", url, headers={"Authorization": f"Bearer {token}"}, params=params
            )
        except AuthExpiredError:
            # The stored expiry can be wrong after a suspend/resume or a clock
            # correction; force one refresh before giving up.
            log.info("access token rejected; forcing a refresh and retrying once")
            token = self.auth.access_token(force_refresh=True)
            response = self.http.request(
                "GET", url, headers={"Authorization": f"Bearer {token}"}, params=params
            )

        payload = response.json()
        if not isinstance(payload, dict):
            raise TransientError(f"unexpected playlist payload type: {type(payload).__name__}")
        return payload
