"""SQLite output, for querying the history rather than just appending to it."""

from __future__ import annotations

import sqlite3
from typing import Any

from ..errors import WriterError
from ..models import DaylistSnapshot
from .base import Writer, register

SCHEMA = """
CREATE TABLE IF NOT EXISTS daylist (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at   TEXT    NOT NULL,
    local_date    TEXT,
    local_time    TEXT,
    segment       TEXT,
    title         TEXT    NOT NULL,
    descriptors   TEXT,
    weekday       TEXT,
    description   TEXT,
    source        TEXT    NOT NULL,
    playlist_id   TEXT,
    snapshot_id   TEXT,
    track_count   INTEGER,
    playlist_url  TEXT,
    image_url     TEXT
);

-- Makes re-inserting the same daylist a no-op, so a replayed log or an
-- overlapping restart cannot duplicate rows.
CREATE UNIQUE INDEX IF NOT EXISTS daylist_identity
    ON daylist (local_date, segment, title);

CREATE INDEX IF NOT EXISTS daylist_captured_at ON daylist (captured_at);
"""

INSERT = """
INSERT OR IGNORE INTO daylist (
    captured_at, local_date, local_time, segment, title, descriptors, weekday,
    description, source, playlist_id, snapshot_id, track_count, playlist_url, image_url
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


@register
class SqliteWriter(Writer):
    """Appends to a SQLite table, ignoring exact repeats."""

    name = "sqlite"

    def __init__(self, path: Any, *, timeout: float = 10.0, **options: Any) -> None:
        super().__init__(path, **options)
        self.timeout = timeout

    def _connect(self) -> sqlite3.Connection:
        self._ensure_parent()
        conn = sqlite3.connect(self.path, timeout=self.timeout)
        # WAL keeps a concurrent reader (a dashboard, a query) from blocking
        # the writer, which matters for a process meant to run untouched.
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def write(self, snapshot: DaylistSnapshot) -> None:
        row = (
            snapshot.captured_at.isoformat(),
            snapshot.local_date,
            snapshot.local_time,
            snapshot.segment.value if snapshot.segment else None,
            snapshot.title,
            " ".join(snapshot.descriptors) or None,
            snapshot.weekday,
            snapshot.description,
            snapshot.source,
            snapshot.playlist_id,
            snapshot.snapshot_id,
            snapshot.track_count,
            snapshot.playlist_url,
            snapshot.image_url,
        )
        try:
            with self._connect() as conn:
                conn.executescript(SCHEMA)
                conn.execute(INSERT, row)
        except sqlite3.Error as exc:
            raise WriterError(f"sqlite write to {self.path} failed: {exc}") from exc
