"""Pull structure out of a daylist title.

Titles look like ``"wistful bedroom pop tuesday afternoon"``: some descriptor
words, an optional weekday, then the daypart.  Spotify does not document this
shape and has changed it before, so every step here degrades to "leave it in
the descriptors" rather than raising.  A title we cannot parse is still a title
worth recording.
"""

from __future__ import annotations

import re
import unicodedata

from .models import SEGMENTS_BY_LENGTH, Segment

WEEKDAYS: tuple[str, ...] = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

_WHITESPACE = re.compile(r"\s+")
# Trailing separators Spotify has used between the descriptors and the daypart.
_TRAILING_JUNK = re.compile(r"[\s•·,\-–—]+$")


def normalize(title: str) -> str:
    """Collapse whitespace and unicode variants without changing the wording."""
    folded = unicodedata.normalize("NFKC", title)
    return _WHITESPACE.sub(" ", folded).strip()


def _strip_suffix(text: str, suffix: str) -> str | None:
    """Remove ``suffix`` from ``text`` if it ends there on a word boundary."""
    if not text.lower().endswith(suffix):
        return None
    head = text[: len(text) - len(suffix)]
    if head and not head[-1].isspace() and not _TRAILING_JUNK.search(head[-1]):
        return None  # matched mid-word, e.g. "evening" inside "sevening"
    return _TRAILING_JUNK.sub("", head)


def extract_segment(title: str) -> tuple[Segment | None, str]:
    """Return ``(segment, remainder)``.

    Prefers a suffix match, because that is where the daypart lives; falls back
    to a whole-word match anywhere so a reworded title still classifies.
    """
    cleaned = normalize(title)
    lowered = cleaned.lower()

    for segment in SEGMENTS_BY_LENGTH:
        head = _strip_suffix(cleaned, segment.value)
        if head is not None:
            return segment, head.strip()

    for segment in SEGMENTS_BY_LENGTH:
        pattern = re.compile(rf"\b{re.escape(segment.value)}\b")
        match = pattern.search(lowered)
        if match:
            remainder = cleaned[: match.start()] + " " + cleaned[match.end() :]
            return segment, _WHITESPACE.sub(" ", remainder).strip(" -,")
    return None, cleaned


def extract_weekday(text: str) -> tuple[str | None, str]:
    """Split a trailing weekday off ``text``."""
    for day in WEEKDAYS:
        head = _strip_suffix(text, day)
        if head is not None:
            return day, head.strip()
    return None, text


def parse_title(title: str) -> tuple[Segment | None, str | None, tuple[str, ...]]:
    """Decompose a title into ``(segment, weekday, descriptors)``."""
    segment, remainder = extract_segment(title)
    weekday, remainder = extract_weekday(remainder)
    descriptors = tuple(word for word in remainder.split(" ") if word)
    return segment, weekday, descriptors


def looks_like_daylist(name: str) -> bool:
    """Heuristic used by discovery to pick the daylist out of a playlist list.

    Spotify does not flag the daylist in any API response, so we match on the
    only thing that distinguishes it: a title that ends in a daypart.
    """
    if not name:
        return False
    if normalize(name).lower() == "daylist":
        return True
    segment, _ = extract_segment(name)
    return segment is not None
