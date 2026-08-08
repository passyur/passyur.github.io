"""Finding the daylist's playlist ID.

There is no API that says "give me my daylist" -- it is not exposed as a
category, and its ID is per-user.  What does work: once you have opened the
daylist in a Spotify client, it usually shows up in ``/me/playlists``, owned by
Spotify with a title that ends in a daypart.  That is what this searches for.

If discovery finds nothing, the fallback is manual and reliable: share the
daylist from the app and paste the link.  The ID is stable per user, so this is
a one-time step.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass

from .auth import SpotifyAuth
from .errors import AuthExpiredError, TransientError
from .http import HttpClient
from .ids import playlist_url
from .parsing import extract_segment, looks_like_daylist

log = logging.getLogger(__name__)

API_BASE = "https://api.spotify.com/v1"
PAGE_SIZE = 50
MAX_PAGES = 10


@dataclass(frozen=True)
class Candidate:
    playlist_id: str
    name: str
    owner: str
    url: str
    description: str | None = None

    @property
    def confidence(self) -> str:
        """How sure we are, so the CLI can rank and label candidates."""
        segment, _ = extract_segment(self.name)
        if self.owner.lower() == "spotify" and segment is not None:
            return "high"
        if segment is not None:
            return "medium"
        return "low"


def _get(http: HttpClient, auth: SpotifyAuth, path: str, **params: object) -> dict:
    url = f"{API_BASE}{path}"
    try:
        token = auth.access_token()
        response = http.request("GET", url, headers={"Authorization": f"Bearer {token}"}, params=params)
    except AuthExpiredError:
        token = auth.access_token(force_refresh=True)
        response = http.request("GET", url, headers={"Authorization": f"Bearer {token}"}, params=params)

    payload = response.json()
    if not isinstance(payload, dict):
        raise TransientError(f"unexpected payload from {path}: {type(payload).__name__}")
    return payload


def current_user(http: HttpClient, auth: SpotifyAuth) -> dict:
    """Fetch the authorized profile -- used to prove credentials work."""
    return _get(http, auth, "/me")


def discover_daylist(
    http: HttpClient,
    auth: SpotifyAuth,
    *,
    max_pages: int = MAX_PAGES,
) -> list[Candidate]:
    """Return daylist candidates from the user's playlists, best first."""
    candidates: list[Candidate] = []
    offset = 0

    for _ in range(max_pages):
        payload = _get(http, auth, "/me/playlists", limit=PAGE_SIZE, offset=offset)
        items = payload.get("items") or []
        if not isinstance(items, list):
            break

        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or ""
            playlist_id = item.get("id")
            if not playlist_id or not looks_like_daylist(name):
                continue
            owner = (item.get("owner") or {}).get("display_name") or (
                item.get("owner") or {}
            ).get("id", "")
            candidates.append(
                Candidate(
                    playlist_id=playlist_id,
                    name=name,
                    owner=str(owner),
                    url=(item.get("external_urls") or {}).get("spotify")
                    or playlist_url(playlist_id),
                    description=item.get("description") or None,
                )
            )

        if not payload.get("next") or len(items) < PAGE_SIZE:
            break
        offset += PAGE_SIZE

    ranking = {"high": 0, "medium": 1, "low": 2}
    candidates.sort(key=lambda c: ranking[c.confidence])
    log.debug("discovery examined playlists and found %d candidate(s)", len(candidates))
    return candidates


def probe(playlist_id: str, tz: dt.tzinfo, http: HttpClient) -> str | None:
    """Confirm an ID resolves, using the unauthenticated oEmbed endpoint.

    Cheap sanity check for `daylist check`: it proves the ID is real without
    needing credentials at all.
    """
    from .sources.oembed import OEmbedSource

    try:
        return OEmbedSource(playlist_id, tz=tz, http=http).fetch().title
    except Exception as exc:  # noqa: BLE001 - this is a diagnostic, not a dependency
        log.debug("probe of %s failed: %s", playlist_id, exc)
        return None
