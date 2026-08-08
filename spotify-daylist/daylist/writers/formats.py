"""Built-in output formats."""

from __future__ import annotations

import csv
import io
import json
import logging
import time
from typing import Any

from ..errors import ConfigError, WriterError
from ..models import DaylistSnapshot
from .base import FIELDS, Writer, register, render_fields

log = logging.getLogger(__name__)


@register
class JsonlWriter(Writer):
    """One JSON object per line.

    The default, and the safest for an append-only log: a partial write at the
    end costs one record rather than the whole file, and it streams.
    """

    name = "jsonl"

    def __init__(self, path: Any, *, ensure_ascii: bool = False, **options: Any) -> None:
        super().__init__(path, **options)
        self.ensure_ascii = ensure_ascii

    def write(self, snapshot: DaylistSnapshot) -> None:
        line = json.dumps(snapshot.to_dict(), ensure_ascii=self.ensure_ascii, sort_keys=True)
        self._append(line + "\n")


@register
class CsvWriter(Writer):
    """Comma-separated rows with a header line, for spreadsheets."""

    name = "csv"

    def __init__(
        self,
        path: Any,
        *,
        columns: list[str] | None = None,
        delimiter: str = ",",
        **options: Any,
    ) -> None:
        super().__init__(path, **options)
        self.columns = tuple(columns) if columns else FIELDS
        unknown = [c for c in self.columns if c not in FIELDS]
        if unknown:
            raise ConfigError(
                f"unknown csv column(s) {unknown}; available: {', '.join(FIELDS)}"
            )
        if len(delimiter) != 1:
            raise ConfigError(f"csv delimiter must be a single character, got {delimiter!r}")
        self.delimiter = delimiter

    def _row(self, values: list[str]) -> str:
        buffer = io.StringIO()
        csv.writer(buffer, delimiter=self.delimiter, lineterminator="\n").writerow(values)
        return buffer.getvalue()

    def write(self, snapshot: DaylistSnapshot) -> None:
        rendered = render_fields(snapshot)
        self._append(
            self._row([rendered[c] for c in self.columns]),
            on_create=self._row(list(self.columns)),
        )


@register
class JsonArrayWriter(Writer):
    """A single pretty-printed JSON array.

    Rewrites the whole file each time, so it is the wrong choice for a large
    history -- but at five records a day it stays small for years, and it is
    the easiest format to hand to something else.
    """

    name = "json"

    def __init__(self, path: Any, *, indent: int = 2, ensure_ascii: bool = False, **options: Any) -> None:
        super().__init__(path, **options)
        self.indent = indent
        self.ensure_ascii = ensure_ascii

    def _load(self) -> list[dict]:
        try:
            raw = self.path.read_text("utf-8")
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise WriterError(f"cannot read {self.path}: {exc}") from exc

        if not raw.strip():
            return []
        try:
            data = json.loads(raw)
        except ValueError as exc:
            # Preserve whatever is there and keep recording rather than
            # failing every poll from here on.
            backup = self.path.with_name(f"{self.path.name}.corrupt-{int(time.time())}")
            log.error(
                "%s is not valid JSON (%s); moving it to %s and starting a new array",
                self.path,
                exc,
                backup,
            )
            try:
                self.path.rename(backup)
            except OSError as rename_exc:  # pragma: no cover - unusual
                raise WriterError(f"cannot quarantine corrupt {self.path}: {rename_exc}") from exc
            return []

        if not isinstance(data, list):
            raise WriterError(f"{self.path} holds a {type(data).__name__}, expected a JSON array")
        return data

    def write(self, snapshot: DaylistSnapshot) -> None:
        records = self._load()
        records.append(snapshot.to_dict())
        self._write_atomic(
            json.dumps(records, indent=self.indent, ensure_ascii=self.ensure_ascii, sort_keys=True)
            + "\n"
        )


@register
class MarkdownWriter(Writer):
    """A Markdown table, for reading directly in a repo or notes app."""

    name = "markdown"

    DEFAULT_COLUMNS = ("local_date", "local_time", "segment", "title", "source")

    def __init__(self, path: Any, *, columns: list[str] | None = None, title: str | None = None, **options: Any) -> None:
        super().__init__(path, **options)
        self.columns = tuple(columns) if columns else self.DEFAULT_COLUMNS
        unknown = [c for c in self.columns if c not in FIELDS]
        if unknown:
            raise ConfigError(
                f"unknown markdown column(s) {unknown}; available: {', '.join(FIELDS)}"
            )
        self.title = title

    @staticmethod
    def _escape(value: str) -> str:
        # A pipe in a title would silently split the row into extra columns.
        return value.replace("|", "\\|").replace("\n", " ")

    def _header(self) -> str:
        heading = f"# {self.title}\n\n" if self.title else ""
        names = " | ".join(c.replace("_", " ") for c in self.columns)
        rule = " | ".join("---" for _ in self.columns)
        return f"{heading}| {names} |\n| {rule} |\n"

    def write(self, snapshot: DaylistSnapshot) -> None:
        rendered = render_fields(snapshot)
        cells = " | ".join(self._escape(rendered[c]) for c in self.columns)
        self._append(f"| {cells} |\n", on_create=self._header())


class _StrictMap(dict):
    """Turns an unknown template placeholder into a readable error."""

    def __missing__(self, key: str) -> str:
        raise KeyError(key)


@register
class TemplateWriter(Writer):
    """A line format you define yourself.

    ``template`` is a ``str.format`` string over the snapshot fields, so the
    output can be whatever downstream wants -- a TSV, a log line, a sentence.
    Example: ``"{local_date} {segment}: {title}"``.
    """

    name = "template"

    DEFAULT_TEMPLATE = "{captured_at}\t{segment}\t{title}"

    def __init__(
        self,
        path: Any,
        *,
        template: str | None = None,
        header: str | None = None,
        **options: Any,
    ) -> None:
        super().__init__(path, **options)
        self.template = template or self.DEFAULT_TEMPLATE
        self.header = header
        # Fail at startup on a bad template rather than at the first write,
        # which could be hours later.
        self._validate()

    def _validate(self) -> None:
        sample = _StrictMap({field: "" for field in FIELDS})
        try:
            self.template.format_map(sample)
        except KeyError as exc:
            raise ConfigError(
                f"template references unknown field {exc.args[0]!r}; "
                f"available: {', '.join(FIELDS)}"
            ) from exc
        except (ValueError, IndexError) as exc:
            raise ConfigError(f"malformed template {self.template!r}: {exc}") from exc

    def write(self, snapshot: DaylistSnapshot) -> None:
        line = self.template.format_map(_StrictMap(render_fields(snapshot)))
        on_create = f"{self.header}\n" if self.header else None
        self._append(line + "\n", on_create=on_create)


@register
class TextWriter(Writer):
    """Just the titles, one per line -- the minimum useful record."""

    name = "text"

    def write(self, snapshot: DaylistSnapshot) -> None:
        self._append(snapshot.title + "\n")
