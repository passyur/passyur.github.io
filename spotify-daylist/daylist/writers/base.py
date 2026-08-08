"""Writer interface, shared file helpers, and the format registry.

Output format is pluggable: the runner only knows :class:`Writer`, so adding a
format means adding one class and one ``@register`` line.  Several writers can
run at once -- a machine-readable log plus a human-readable one is the common
setup.
"""

from __future__ import annotations

import abc
import logging
import os
from dataclasses import dataclass
from dataclasses import field as dc_field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..errors import ConfigError, WriterError
from ..models import DaylistSnapshot

log = logging.getLogger(__name__)

#: Canonical column order, used by every tabular format and as the set of
#: names available to the template format.
FIELDS: tuple[str, ...] = (
    "captured_at",
    "local_date",
    "local_time",
    "segment",
    "title",
    "descriptors",
    "weekday",
    "description",
    "source",
    "playlist_id",
    "snapshot_id",
    "track_count",
    "playlist_url",
    "image_url",
)


def render_fields(snapshot: DaylistSnapshot) -> dict[str, str]:
    """Flatten a snapshot to strings, for row- and template-based formats."""
    data = snapshot.to_dict()
    rendered: dict[str, str] = {}
    for field in FIELDS:
        value = data.get(field)
        if value is None:
            rendered[field] = ""
        elif field == "descriptors":
            rendered[field] = " ".join(value)
        else:
            rendered[field] = str(value)
    return rendered


class Writer(abc.ABC):
    """Persists snapshots in one format."""

    #: Format name as it appears in config.
    name: str = "base"

    def __init__(self, path: str | os.PathLike[str], **options: Any) -> None:
        self.path = Path(path).expanduser()
        # Subclasses consume the options they understand as named keyword
        # arguments, so anything still here is a typo.  Rejecting it beats
        # silently ignoring it -- a misspelled option in a config that runs for
        # months is a bug you find by noticing the output was never right.
        if options:
            raise ConfigError(
                f"unknown option(s) for the {self.name!r} output format: "
                f"{', '.join(sorted(options))}"
            )
        self.options: dict[str, Any] = {}

    @abc.abstractmethod
    def write(self, snapshot: DaylistSnapshot) -> None:
        """Persist one snapshot.  Must be safe to call repeatedly."""

    def close(self) -> None:
        """Flush and release handles.  Called on shutdown."""

    def _ensure_parent(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise WriterError(f"cannot create directory {self.path.parent}: {exc}") from exc

    def _append(self, text: str, *, on_create: str | None = None) -> None:
        """Append text, optionally writing a header when the file is new.

        Opened per write rather than held open: the file stays truncatable by
        logrotate, and a crash cannot lose a buffered record.  At five records
        a day the cost does not matter.
        """
        self._ensure_parent()
        try:
            is_new = not self.path.exists() or self.path.stat().st_size == 0
            with self.path.open("a", encoding="utf-8", newline="") as handle:
                if is_new and on_create:
                    handle.write(on_create)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise WriterError(f"cannot append to {self.path}: {exc}") from exc

    def _write_atomic(self, text: str) -> None:
        """Replace the file's contents without ever leaving it half-written."""
        self._ensure_parent()
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except OSError as exc:
            raise WriterError(f"cannot write {self.path}: {exc}") from exc
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:  # pragma: no cover - cleanup only
                pass

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{type(self).__name__} {self.path}>"


_REGISTRY: dict[str, type[Writer]] = {}


def register(cls: type[Writer]) -> type[Writer]:
    """Class decorator that makes a format selectable from config."""
    _REGISTRY[cls.name] = cls
    return cls


def available_formats() -> tuple[str, ...]:
    return tuple(sorted(_REGISTRY))


def create_writer(spec: Mapping[str, Any]) -> Writer:
    """Build a writer from a config entry like ``{format, path, ...}``."""
    options = dict(spec)
    fmt = str(options.pop("format", "")).strip().lower()
    path = options.pop("path", None)

    if not fmt:
        raise ConfigError(f"output entry is missing 'format': {dict(spec)!r}")
    if fmt not in _REGISTRY:
        raise ConfigError(
            f"unknown output format {fmt!r}; available: {', '.join(available_formats())}"
        )
    if not path:
        raise ConfigError(f"output entry for format {fmt!r} is missing 'path'")

    try:
        return _REGISTRY[fmt](path, **options)
    except TypeError as exc:
        raise ConfigError(f"invalid options for output format {fmt!r}: {exc}") from exc


@dataclass
class WriteReport:
    """Which sinks took the record and which did not."""

    succeeded: list[str] = dc_field(default_factory=list)
    failed: dict[str, str] = dc_field(default_factory=dict)

    @property
    def any_succeeded(self) -> bool:
        return bool(self.succeeded)

    def describe_failures(self) -> str:
        return "; ".join(f"{name}: {error}" for name, error in self.failed.items())


class MultiWriter(Writer):
    """Fans one snapshot out to several writers.

    A failure in one format must not cost the record in the others, so every
    writer gets its turn and the outcome is reported rather than raised.  The
    runner decides what a partial write means -- see ``Runner._record``.
    """

    name = "multi"

    def __init__(self, writers: Iterable[Writer]) -> None:
        self.writers = list(writers)
        self.path = Path(".")
        self.options = {}

    def write_all(self, snapshot: DaylistSnapshot) -> WriteReport:
        report = WriteReport()
        for writer in self.writers:
            try:
                writer.write(snapshot)
            except Exception as exc:  # noqa: BLE001 - one bad sink must not block the rest
                log.error("writer %s (%s) failed: %s", writer.name, writer.path, exc)
                report.failed[f"{writer.name}:{writer.path}"] = str(exc)
            else:
                report.succeeded.append(str(writer.path))
        return report

    def write(self, snapshot: DaylistSnapshot) -> None:
        report = self.write_all(snapshot)
        if report.failed:
            raise WriterError(report.describe_failures())

    def close(self) -> None:
        for writer in self.writers:
            try:
                writer.close()
            except Exception:  # noqa: BLE001 - best effort during shutdown
                log.debug("error closing writer %s", writer.name, exc_info=True)


WriterFactory = Callable[[Mapping[str, Any]], Writer]
