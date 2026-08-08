"""Configuration loading, validation, and environment overrides.

Every value has a working default except the playlist identifier and (for the
Web API source) the client id, so a first run needs very little.  Validation is
strict and happens at startup: an unattended process should refuse to start on
a typo rather than discover it at 3am.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import ConfigError
from .ids import parse_playlist_id
from .models import Segment
from .sources import SOURCE_NAMES
from .writers import available_formats

log = logging.getLogger(__name__)

DEFAULT_SEGMENT_TIMES: dict[str, str] = {
    "early morning": "05:00",
    "morning": "09:00",
    "afternoon": "12:00",
    "evening": "17:00",
    "late night": "21:00",
}

#: Spotify does not publish refresh times and they drift, so these are only
#: hints for when to poll faster -- never a gate on recording.
DEFAULT_OUTPUTS: list[dict[str, Any]] = [{"format": "jsonl", "path": "data/daylist.jsonl"}]

CONFIG_SEARCH_PATHS = (
    "daylist.toml",
    "config/daylist.toml",
    "~/.config/daylist/config.toml",
    "/etc/daylist/config.toml",
)


@dataclass
class SpotifyConfig:
    client_id: str = ""
    client_secret: str = ""
    redirect_uri: str = "http://127.0.0.1:8888/callback"
    playlist: str = ""
    token_file: str = "~/.config/daylist/token.json"
    scopes: tuple[str, ...] = ("playlist-read-private",)

    @property
    def playlist_id(self) -> str | None:
        return parse_playlist_id(self.playlist) if self.playlist else None


@dataclass
class TrackerConfig:
    timezone: str = ""
    sources: tuple[str, ...] = ("webapi", "oembed", "scrape")
    poll_interval: float = 900.0
    fast_poll_interval: float = 120.0
    boundary_window: float = 1800.0
    max_backoff: float = 3600.0
    request_timeout: float = 15.0
    state_file: str = "~/.local/state/daylist/state.json"
    record_unchanged: bool = False
    segment_times: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_SEGMENT_TIMES))

    def tzinfo(self) -> dt.tzinfo:
        """Resolve the configured zone, falling back to the system's."""
        if not self.timezone:
            local = dt.datetime.now().astimezone().tzinfo
            if local is None:  # pragma: no cover - astimezone always sets one
                return dt.timezone.utc
            return local
        try:
            return ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ConfigError(f"unknown timezone {self.timezone!r}: {exc}") from exc

    def parsed_segment_times(self) -> dict[Segment, dt.time]:
        parsed: dict[Segment, dt.time] = {}
        for name, value in self.segment_times.items():
            segment = Segment.from_text(name)
            if segment is None:
                raise ConfigError(
                    f"unknown segment {name!r} in segment_times; "
                    f"expected one of: {', '.join(s.value for s in Segment)}"
                )
            try:
                hour, _, minute = str(value).partition(":")
                parsed[segment] = dt.time(int(hour), int(minute or 0))
            except (TypeError, ValueError) as exc:
                raise ConfigError(
                    f"segment_times[{name!r}] must look like 'HH:MM', got {value!r}"
                ) from exc
        return parsed


@dataclass
class LoggingConfig:
    level: str = "INFO"
    file: str = ""
    json: bool = False


@dataclass
class Config:
    spotify: SpotifyConfig = field(default_factory=SpotifyConfig)
    tracker: TrackerConfig = field(default_factory=TrackerConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    outputs: list[dict[str, Any]] = field(default_factory=lambda: list(DEFAULT_OUTPUTS))
    source_path: str | None = None

    def validate(self) -> None:
        """Check everything a long-running process should not discover late."""
        unknown = [s for s in self.tracker.sources if s not in SOURCE_NAMES]
        if unknown:
            raise ConfigError(
                f"unknown source(s) {unknown}; available: {', '.join(SOURCE_NAMES)}"
            )
        if not self.tracker.sources:
            raise ConfigError("tracker.sources is empty; nothing could fetch the daylist")

        for name, value in (
            ("poll_interval", self.tracker.poll_interval),
            ("fast_poll_interval", self.tracker.fast_poll_interval),
        ):
            if value < 30:
                raise ConfigError(
                    f"tracker.{name} is {value}s; use at least 30s to stay well inside "
                    "Spotify's rate limits"
                )
        if self.tracker.max_backoff < self.tracker.poll_interval:
            raise ConfigError("tracker.max_backoff must be >= tracker.poll_interval")
        if self.tracker.boundary_window < 0:
            raise ConfigError("tracker.boundary_window cannot be negative")

        if not self.outputs:
            raise ConfigError("no outputs configured; the tracker would record nothing")
        formats = available_formats()
        for entry in self.outputs:
            if not isinstance(entry, Mapping):
                raise ConfigError(f"each output must be a table, got {entry!r}")
            fmt = str(entry.get("format", "")).lower()
            if fmt not in formats:
                raise ConfigError(
                    f"unknown output format {fmt!r}; available: {', '.join(formats)}"
                )

        if self.spotify.playlist:
            parse_playlist_id(self.spotify.playlist)  # raises with a helpful message
        if "webapi" in self.tracker.sources and not self.spotify.client_id:
            log.warning(
                "the webapi source is enabled but spotify.client_id is unset; "
                "it will be skipped until you configure and authorize an app"
            )

        self.tracker.tzinfo()
        self.tracker.parsed_segment_times()


def _load_raw(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc

    if path.suffix.lower() == ".json":
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ConfigError(f"{path} is not valid JSON: {exc}") from exc

    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
        try:
            import tomli as tomllib  # type: ignore[no-redef]
        except ModuleNotFoundError as exc:
            raise ConfigError(
                f"reading {path} needs TOML support: use Python 3.11+, install `tomli`, "
                "or write the config as .json instead"
            ) from exc
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from exc


def _section(data: Mapping[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, Mapping):
        raise ConfigError(f"config section [{key}] must be a table, got {type(value).__name__}")
    return dict(value)


def _apply(target: Any, values: Mapping[str, Any], section: str) -> None:
    """Copy known keys onto a dataclass, rejecting unknown ones."""
    known = set(target.__dataclass_fields__)
    for key, value in values.items():
        if key not in known:
            raise ConfigError(
                f"unknown key {key!r} in [{section}]; expected one of: {', '.join(sorted(known))}"
            )
        current = getattr(target, key)
        if isinstance(current, tuple) and isinstance(value, list):
            value = tuple(value)
        elif isinstance(current, float) and isinstance(value, int):
            value = float(value)
        setattr(target, key, value)


def find_config(explicit: str | None = None) -> Path | None:
    """Locate a config file: explicit path, then $DAYLIST_CONFIG, then defaults."""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.exists():
            raise ConfigError(f"config file not found: {path}")
        return path

    env_path = os.environ.get("DAYLIST_CONFIG")
    if env_path:
        path = Path(env_path).expanduser()
        if not path.exists():
            raise ConfigError(f"DAYLIST_CONFIG points at a missing file: {path}")
        return path

    for candidate in CONFIG_SEARCH_PATHS:
        path = Path(candidate).expanduser()
        if path.exists():
            return path
    return None


def apply_env_overrides(config: Config, env: Mapping[str, str] | None = None) -> Config:
    """Let environment variables win over the file.

    This is what makes the container and systemd deployments practical: secrets
    and paths come from the unit or the orchestrator, not a checked-in file.
    """
    source = env if env is not None else os.environ

    simple: tuple[tuple[str, Any, str, type], ...] = (
        ("DAYLIST_CLIENT_ID", config.spotify, "client_id", str),
        ("DAYLIST_CLIENT_SECRET", config.spotify, "client_secret", str),
        ("DAYLIST_REDIRECT_URI", config.spotify, "redirect_uri", str),
        ("DAYLIST_PLAYLIST", config.spotify, "playlist", str),
        ("DAYLIST_TOKEN_FILE", config.spotify, "token_file", str),
        ("DAYLIST_TIMEZONE", config.tracker, "timezone", str),
        ("DAYLIST_STATE_FILE", config.tracker, "state_file", str),
        ("DAYLIST_POLL_INTERVAL", config.tracker, "poll_interval", float),
        ("DAYLIST_FAST_POLL_INTERVAL", config.tracker, "fast_poll_interval", float),
        ("DAYLIST_LOG_LEVEL", config.logging, "level", str),
        ("DAYLIST_LOG_FILE", config.logging, "file", str),
    )
    for var, target, attr, caster in simple:
        raw = source.get(var)
        if raw is None or raw == "":
            continue
        try:
            setattr(target, attr, caster(raw))
        except ValueError as exc:
            raise ConfigError(f"{var}={raw!r} is not a valid {caster.__name__}") from exc

    if source.get("DAYLIST_SOURCES"):
        config.tracker.sources = tuple(
            part.strip() for part in source["DAYLIST_SOURCES"].split(",") if part.strip()
        )
    if source.get("DAYLIST_LOG_JSON"):
        config.logging.json = source["DAYLIST_LOG_JSON"].lower() in {"1", "true", "yes", "on"}

    # DAYLIST_OUTPUT=jsonl:/var/lib/daylist/daylist.jsonl,csv:/var/lib/daylist/daylist.csv
    if source.get("DAYLIST_OUTPUT"):
        outputs: list[dict[str, Any]] = []
        for spec in source["DAYLIST_OUTPUT"].split(","):
            spec = spec.strip()
            if not spec:
                continue
            fmt, sep, path = spec.partition(":")
            if not sep or not path:
                raise ConfigError(
                    f"DAYLIST_OUTPUT entry {spec!r} must look like 'format:/path/to/file'"
                )
            outputs.append({"format": fmt.strip(), "path": path.strip()})
        if outputs:
            config.outputs = outputs

    return config


def load_config(path: str | None = None, *, env: Mapping[str, str] | None = None) -> Config:
    """Load, merge, and validate configuration."""
    config = Config()
    found = find_config(path)

    if found is not None:
        data = _load_raw(found)
        config.source_path = str(found)
        _apply(config.spotify, _section(data, "spotify"), "spotify")
        _apply(config.tracker, _section(data, "tracker"), "tracker")
        _apply(config.logging, _section(data, "logging"), "logging")
        outputs = data.get("outputs")
        if outputs is not None:
            if not isinstance(outputs, list):
                raise ConfigError("[[outputs]] must be a list of tables")
            config.outputs = [dict(entry) for entry in outputs]

    apply_env_overrides(config, env)
    config.validate()
    return config
