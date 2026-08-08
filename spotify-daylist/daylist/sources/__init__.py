"""Daylist sources, in the order the chain prefers them."""

from __future__ import annotations

from .base import ChainSource, Source, make_snapshot
from .oembed import OEmbedSource
from .scrape import ScrapeSource
from .webapi import WebApiSource

#: Names accepted in config, mapped for validation and help text.
SOURCE_NAMES: tuple[str, ...] = ("webapi", "oembed", "scrape")

__all__ = [
    "ChainSource",
    "OEmbedSource",
    "SOURCE_NAMES",
    "ScrapeSource",
    "Source",
    "WebApiSource",
    "make_snapshot",
]
