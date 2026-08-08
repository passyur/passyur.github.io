"""Pluggable output formats.

Importing the format modules is what populates the registry, so they are
imported here for their side effects even though the names are re-exported.
"""

from __future__ import annotations

from .base import (
    FIELDS,
    MultiWriter,
    WriteReport,
    Writer,
    available_formats,
    create_writer,
    register,
    render_fields,
)
from .formats import (
    CsvWriter,
    JsonArrayWriter,
    JsonlWriter,
    MarkdownWriter,
    TemplateWriter,
    TextWriter,
)
from .sqlite_writer import SqliteWriter

__all__ = [
    "CsvWriter",
    "FIELDS",
    "JsonArrayWriter",
    "JsonlWriter",
    "MarkdownWriter",
    "MultiWriter",
    "SqliteWriter",
    "TemplateWriter",
    "TextWriter",
    "WriteReport",
    "Writer",
    "available_formats",
    "create_writer",
    "register",
    "render_fields",
]
