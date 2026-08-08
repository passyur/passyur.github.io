"""Last-resort source: read the public playlist page's Open Graph tags.

This is the most fragile option -- it depends on Spotify's page markup, which
they change without notice -- so it sits last in the chain.  It is here because
when both other sources are refused, a title is still better than a gap in the
record.
"""

from __future__ import annotations

import datetime as dt
import re
from html.parser import HTMLParser

from ..errors import NotFoundError, TransientError
from ..http import HttpClient
from ..ids import playlist_url
from ..models import DaylistSnapshot
from .base import Source, make_snapshot

#: Enough bytes to cover <head>; the full page is megabytes of hydration JSON.
MAX_BYTES = 512_000

_TITLE_SUFFIX = re.compile(
    r"\s*(\||-)\s*(playlist\s+by\s+.*|spotify.*)$", re.IGNORECASE
)


class _HeadParser(HTMLParser):
    """Collects the meta tags and <title> from a page head, then stops."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title: str | None = None
        self.done = False
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
            return
        if tag != "meta":
            return
        values = {k.lower(): (v or "") for k, v in attrs}
        key = values.get("property") or values.get("name")
        if key and "content" in values:
            self.meta.setdefault(key.lower(), values["content"])

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "head":
            self.done = True

    def handle_data(self, data: str) -> None:
        if self._in_title and data.strip():
            self.title = (self.title or "") + data


def extract_title(html_text: str) -> tuple[str | None, str | None]:
    """Return ``(title, description)`` from a playlist page's head."""
    parser = _HeadParser()
    try:
        parser.feed(html_text)
    except Exception as exc:  # noqa: BLE001 - malformed markup should not crash the loop
        raise TransientError(f"could not parse the playlist page: {exc}") from exc

    title = parser.meta.get("og:title") or parser.meta.get("twitter:title")
    if not title and parser.title:
        title = _TITLE_SUFFIX.sub("", parser.title).strip()

    description = parser.meta.get("og:description") or parser.meta.get("description")
    return (title.strip() if title else None, description.strip() if description else None)


class ScrapeSource(Source):
    name = "scrape"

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
        response = self.http.request(
            "GET",
            url,
            headers={"Accept": "text/html,application/xhtml+xml", "Accept-Language": "en"},
        )
        title, description = extract_title(response.text(limit=MAX_BYTES))

        if not title:
            raise NotFoundError(
                f"no title found in the page markup for {url}; Spotify's markup may have changed"
            )
        if title.lower() in {"spotify", "spotify - web player"}:
            # A generic title means we were served the shell page, not the
            # playlist -- usually a soft block or a redirect to login.
            raise TransientError(f"page for {url} returned a generic title ({title!r})")

        return make_snapshot(
            title=title,
            source=self.name,
            tz=self.tz,
            playlist_id=self.playlist_id,
            description=description,
            playlist_url=url,
        )
