"""Durable run state.

The point of persisting state is restart behaviour: without it, every restart
looks like "the daylist changed" and writes a duplicate record.  With it, the
tracker picks up exactly where it left off.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from .models import DaylistSnapshot

log = logging.getLogger(__name__)

#: Keep a couple of weeks of "which segments did we see" for the status
#: command.  Unbounded growth in a file rewritten on every poll is a slow leak.
MAX_SEEN_ENTRIES = 100


class State:
    """Mutable run state, persisted as JSON."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path).expanduser()
        self.last_identity: list[Any] | None = None
        self.last_snapshot: dict[str, Any] | None = None
        self.last_success_at: float | None = None
        self.last_poll_at: float | None = None
        self.last_error: str | None = None
        self.consecutive_failures: int = 0
        self.total_polls: int = 0
        self.total_changes: int = 0
        self.seen: dict[str, str] = {}

    # -- persistence -------------------------------------------------------

    def load(self) -> "State":
        try:
            raw = self.path.read_text("utf-8")
        except FileNotFoundError:
            log.debug("no state file at %s; starting fresh", self.path)
            return self
        except OSError as exc:
            log.warning("cannot read state file %s (%s); starting fresh", self.path, exc)
            return self

        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError(f"expected an object, got {type(data).__name__}")
        except ValueError as exc:
            # Losing state costs at most one duplicate record; refusing to
            # start would cost the whole day's tracking.
            log.warning("state file %s is unreadable (%s); starting fresh", self.path, exc)
            return self

        self.last_identity = data.get("last_identity")
        self.last_snapshot = data.get("last_snapshot")
        self.last_success_at = data.get("last_success_at")
        self.last_poll_at = data.get("last_poll_at")
        self.last_error = data.get("last_error")
        self.consecutive_failures = int(data.get("consecutive_failures", 0) or 0)
        self.total_polls = int(data.get("total_polls", 0) or 0)
        self.total_changes = int(data.get("total_changes", 0) or 0)
        seen = data.get("seen")
        self.seen = dict(seen) if isinstance(seen, dict) else {}
        return self

    def save(self) -> None:
        payload = {
            "last_identity": self.last_identity,
            "last_snapshot": self.last_snapshot,
            "last_success_at": self.last_success_at,
            "last_poll_at": self.last_poll_at,
            "last_error": self.last_error,
            "consecutive_failures": self.consecutive_failures,
            "total_polls": self.total_polls,
            "total_changes": self.total_changes,
            "seen": self.seen,
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            with tmp.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except OSError as exc:
            # State is an optimisation, not the product.  Log and keep running;
            # the records themselves are already on disk.
            log.error("cannot persist state to %s: %s", self.path, exc)

    # -- updates -----------------------------------------------------------

    def is_new(self, snapshot: DaylistSnapshot) -> bool:
        return list(snapshot.identity()) != (self.last_identity or None)

    def record_success(self, snapshot: DaylistSnapshot, *, changed: bool) -> None:
        now = time.time()
        self.last_poll_at = now
        self.last_success_at = now
        self.last_error = None
        self.consecutive_failures = 0
        self.total_polls += 1
        if changed:
            self.total_changes += 1
            self.last_identity = list(snapshot.identity())
            self.last_snapshot = snapshot.to_dict()
            if snapshot.local_date and snapshot.segment:
                self._remember(f"{snapshot.local_date}/{snapshot.segment.value}", snapshot.title)

    def record_failure(self, error: BaseException) -> None:
        self.last_poll_at = time.time()
        self.last_error = f"{type(error).__name__}: {error}"
        self.consecutive_failures += 1
        self.total_polls += 1

    def _remember(self, key: str, title: str) -> None:
        self.seen[key] = title
        if len(self.seen) > MAX_SEEN_ENTRIES:
            for stale in sorted(self.seen)[: len(self.seen) - MAX_SEEN_ENTRIES]:
                del self.seen[stale]

    def seen_today(self, local_date: str) -> set[str]:
        """Segments already recorded for a given local date."""
        prefix = f"{local_date}/"
        return {key[len(prefix) :] for key in self.seen if key.startswith(prefix)}
