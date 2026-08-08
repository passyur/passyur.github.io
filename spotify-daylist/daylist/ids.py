"""Playlist identifier handling.

Users copy whatever the Spotify app gives them -- a share link with tracking
query parameters, a ``spotify:playlist:`` URI, or a bare ID.  All three should
just work.
"""

from __future__ import annotations

import re
import urllib.parse

from .errors import ConfigError

#: Spotify base-62 IDs are 22 characters, but the length is not contractual,
#: so accept a permissive range and let the API reject anything truly wrong.
_ID_RE = re.compile(r"^[A-Za-z0-9]{16,40}$")
_URI_RE = re.compile(r"^spotify:playlist:([A-Za-z0-9]+)$")


def parse_playlist_id(value: str) -> str:
    """Extract a playlist ID from a link, URI, or bare ID."""
    if not value or not value.strip():
        raise ConfigError("playlist identifier is empty")
    candidate = value.strip()

    match = _URI_RE.match(candidate)
    if match:
        return match.group(1)

    if candidate.startswith(("http://", "https://")):
        parts = urllib.parse.urlsplit(candidate)
        if "spotify.com" not in (parts.hostname or ""):
            raise ConfigError(f"not a Spotify URL: {value!r}")
        segments = [seg for seg in parts.path.split("/") if seg]
        # Locale-prefixed links look like /intl-de/playlist/<id>.
        if "playlist" in segments:
            index = segments.index("playlist")
            if index + 1 < len(segments):
                candidate = segments[index + 1]
            else:
                raise ConfigError(f"no playlist ID in URL: {value!r}")
        else:
            raise ConfigError(f"not a playlist URL: {value!r}")

    if not _ID_RE.match(candidate):
        raise ConfigError(
            f"could not read a playlist ID from {value!r}; expected a share link, "
            "a spotify:playlist: URI, or the bare ID"
        )
    return candidate


def playlist_url(playlist_id: str) -> str:
    return f"https://open.spotify.com/playlist/{playlist_id}"


def playlist_uri(playlist_id: str) -> str:
    return f"spotify:playlist:{playlist_id}"
