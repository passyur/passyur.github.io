"""Command line interface."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .auth import SpotifyAuth, TokenStore, login_interactive
from .config import Config, load_config
from .discovery import current_user, discover_daylist
from .errors import ConfigError, DaylistError
from .http import HttpClient
from .ids import parse_playlist_id, playlist_url
from .logging_setup import configure_logging
from .runner import Runner, build_auth
from .sources import OEmbedSource, ScrapeSource, Source, WebApiSource
from .state import State
from .writers import FIELDS, available_formats

log = logging.getLogger("daylist")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIG = 2

EXAMPLE_CONFIG = '''\
# daylist tracker configuration
#
# Only two things really matter to start: spotify.playlist (where to look) and
# [[outputs]] (where to write).  Everything else has a working default.

[spotify]
# Create an app at https://developer.spotify.com/dashboard to get a client id,
# and add the redirect URI below to its settings.  Leave blank to run with only
# the credential-free sources (oembed, scrape).
client_id = ""
client_secret = ""                       # optional; PKCE does not need it
redirect_uri = "http://127.0.0.1:8888/callback"

# Your daylist: open it in Spotify, Share -> Copy link, and paste it here.
# A share link, a spotify:playlist: URI, or the bare ID all work.
# `daylist discover` can find it for you once you have run `daylist login`.
playlist = ""

token_file = "~/.config/daylist/token.json"

[tracker]
# Blank means the machine's local zone.  Set it explicitly if the box runs UTC
# but you want dayparts to line up with where you actually are.
timezone = ""

# Tried in order; the first that works wins.
sources = ["webapi", "oembed", "scrape"]

poll_interval = 900                      # normal cadence, seconds
fast_poll_interval = 120                 # near a daypart boundary
boundary_window = 1800                   # how early to start polling fast
max_backoff = 3600                       # ceiling for retry backoff
state_file = "~/.local/state/daylist/state.json"
record_unchanged = false                 # true logs every poll, not just changes

# Approximate local times the daylist rolls over.  Pacing hints only -- these
# never gate what gets recorded.
[tracker.segment_times]
"early morning" = "05:00"
morning = "09:00"
afternoon = "12:00"
evening = "17:00"
"late night" = "21:00"

# Any number of outputs, in any combination of formats.
[[outputs]]
format = "jsonl"
path = "data/daylist.jsonl"

[[outputs]]
format = "markdown"
path = "data/daylist.md"

# Define your own line format over any of the available fields
# (see `daylist formats`).
# [[outputs]]
# format = "template"
# path = "data/daylist.txt"
# template = "{local_date} {local_time} [{segment}] {title}"
# header = "# daylist history"

[logging]
level = "INFO"
file = ""                                # blank = stderr only
json = false                             # true for one JSON object per line
'''


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="daylist",
        description="Track your Spotify daylist title as it changes through the day.",
    )
    parser.add_argument("--version", action="version", version=f"daylist {__version__}")
    parser.add_argument("-c", "--config", help="path to a config file (TOML or JSON)")
    parser.add_argument("--log-level", help="override logging.level (DEBUG, INFO, WARNING, ...)")
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="shorthand for --log-level DEBUG"
    )

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("run", help="poll continuously and record every change")

    once = sub.add_parser("once", help="poll a single time and record the result")
    once.add_argument(
        "--force", action="store_true", help="record even if the title has not changed"
    )
    once.add_argument(
        "--dry-run", action="store_true", help="fetch and print, but write nothing"
    )

    login = sub.add_parser("login", help="authorize with Spotify (opens a browser)")
    login.add_argument("--no-browser", action="store_true", help="only print the URL")
    login.add_argument(
        "--timeout", type=float, default=300.0, help="seconds to wait for the redirect"
    )

    discover = sub.add_parser("discover", help="find your daylist's playlist ID")
    discover.add_argument(
        "--set", action="store_true", dest="write_back",
        help="write the best candidate into the config file",
    )

    sub.add_parser("check", help="verify configuration and try each source once")
    sub.add_parser("status", help="show what the tracker has recorded so far")
    sub.add_parser("formats", help="list output formats and template fields")

    init = sub.add_parser("init", help="write a commented example config file")
    init.add_argument("path", nargs="?", default="daylist.toml")
    init.add_argument("--force", action="store_true", help="overwrite an existing file")

    return parser


# -- commands --------------------------------------------------------------


def cmd_run(config: Config) -> int:
    return Runner(config).run()


def cmd_once(config: Config, *, force: bool, dry_run: bool) -> int:
    if dry_run:
        # Point every output at nothing by building the chain without writers.
        runner = Runner(config)
        try:
            snapshot = runner.sources.fetch()
        except DaylistError as exc:
            print(f"fetch failed: {exc}", file=sys.stderr)
            return EXIT_ERROR
        print(json.dumps(snapshot.to_dict(), indent=2, ensure_ascii=False))
        return EXIT_OK

    runner = Runner(config)
    try:
        result = runner.poll_once(force=force)
    finally:
        runner.close()

    if result.error is not None:
        print(f"poll failed: {result.error}", file=sys.stderr)
        return EXIT_ERROR
    assert result.snapshot is not None
    if result.changed:
        print(f"recorded: {result.snapshot.title}")
        for path in result.written_to:
            print(f"  -> {path}")
    else:
        print(f"unchanged: {result.snapshot.title}")
    return EXIT_OK


def cmd_login(config: Config, *, open_browser: bool, timeout: float) -> int:
    if not config.spotify.client_id:
        print(
            "spotify.client_id is not set. Create an app at\n"
            "  https://developer.spotify.com/dashboard\n"
            f"add {config.spotify.redirect_uri} as a redirect URI, then put the client id in "
            "your config (or DAYLIST_CLIENT_ID).",
            file=sys.stderr,
        )
        return EXIT_CONFIG

    http = HttpClient(timeout=config.tracker.request_timeout)
    auth = SpotifyAuth(
        config.spotify.client_id,
        store=TokenStore(config.spotify.token_file),
        http=http,
        client_secret=config.spotify.client_secret or None,
        redirect_uri=config.spotify.redirect_uri,
        scopes=tuple(config.spotify.scopes),
    )
    token = login_interactive(auth, open_browser=open_browser, timeout=timeout)
    print(f"\nAuthorized. Token saved to {auth.store.path}")
    print(f"Scopes: {token.scope or '(none reported)'}")
    print("\nNext: run `daylist discover` to find your daylist's playlist ID.")
    return EXIT_OK


def cmd_discover(config: Config, *, write_back: bool) -> int:
    http = HttpClient(timeout=config.tracker.request_timeout)
    auth = build_auth(config, http)
    if auth is None or not auth.has_credentials():
        print(
            "discovery needs an authorized account: run `daylist login` first.\n\n"
            "You can also skip discovery entirely -- open the daylist in Spotify, "
            "Share -> Copy link, and set spotify.playlist to that link.",
            file=sys.stderr,
        )
        return EXIT_CONFIG

    try:
        profile = current_user(http, auth)
        print(f"Authorized as {profile.get('display_name') or profile.get('id')}\n")
    except DaylistError as exc:
        print(f"could not read your profile: {exc}", file=sys.stderr)
        return EXIT_ERROR

    try:
        candidates = discover_daylist(http, auth)
    except DaylistError as exc:
        print(f"discovery failed: {exc}", file=sys.stderr)
        return EXIT_ERROR

    if not candidates:
        print(
            "No daylist found in your playlists.\n\n"
            "The daylist only appears there once you have opened it at least once, and it is\n"
            "never listed for accounts in regions where it has not rolled out. The reliable\n"
            "route is manual: open daylist in Spotify, Share -> Copy link, then set\n"
            "spotify.playlist to that link."
        )
        return EXIT_ERROR

    print(f"Found {len(candidates)} candidate(s):\n")
    for index, candidate in enumerate(candidates, start=1):
        print(f"  {index}. {candidate.name}")
        print(f"     id={candidate.playlist_id}  owner={candidate.owner}  confidence={candidate.confidence}")
        print(f"     {candidate.url}\n")

    best = candidates[0]
    if write_back and config.source_path:
        return _write_playlist_into_config(Path(config.source_path), best.playlist_id)
    print(f"Set this in your config:\n\n  [spotify]\n  playlist = \"{best.url}\"\n")
    return EXIT_OK


def _write_playlist_into_config(path: Path, playlist_id: str) -> int:
    """Rewrite the ``playlist = ...`` line in place, leaving comments intact."""
    try:
        lines = path.read_text("utf-8").splitlines(keepends=True)
    except OSError as exc:
        print(f"cannot read {path}: {exc}", file=sys.stderr)
        return EXIT_ERROR

    url = playlist_url(playlist_id)
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("playlist") and "=" in stripped and not stripped.startswith("#"):
            indent = line[: len(line) - len(stripped)]
            lines[index] = f'{indent}playlist = "{url}"\n'
            break
    else:
        print(
            f"could not find a `playlist = ...` line in {path}; set it manually to:\n  {url}",
            file=sys.stderr,
        )
        return EXIT_ERROR

    try:
        path.write_text("".join(lines), encoding="utf-8")
    except OSError as exc:
        print(f"cannot write {path}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(f"Updated {path}: playlist = {url}")
    return EXIT_OK


def cmd_check(config: Config) -> int:
    """Exercise each source independently and report what works."""
    outputs = ", ".join(
        "{}:{}".format(entry.get("format"), entry.get("path")) for entry in config.outputs
    )
    print(f"config:   {config.source_path or '(defaults + environment)'}")
    print(f"timezone: {config.tracker.tzinfo()}")
    print(f"outputs:  {outputs}")

    if not config.spotify.playlist:
        print("\nplaylist: NOT SET -- nothing can be fetched yet.")
        print("  Open your daylist in Spotify, Share -> Copy link, set spotify.playlist.")
        return EXIT_CONFIG

    try:
        playlist_id = parse_playlist_id(config.spotify.playlist)
    except ConfigError as exc:
        print(f"\nplaylist: INVALID -- {exc}")
        return EXIT_CONFIG
    print(f"playlist: {playlist_id}\n")

    tz = config.tracker.tzinfo()
    http = HttpClient(timeout=config.tracker.request_timeout)
    auth = build_auth(config, http)

    failures = 0
    for name in config.tracker.sources:
        source: Source
        if name == "webapi":
            if auth is None:
                print("  webapi   SKIP  (no client_id configured)")
                continue
            if not auth.has_credentials():
                print("  webapi   SKIP  (no stored token; run `daylist login`)")
                continue
            source = WebApiSource(playlist_id, auth, tz=tz, http=http)
        elif name == "oembed":
            source = OEmbedSource(playlist_id, tz=tz, http=http)
        elif name == "scrape":
            source = ScrapeSource(playlist_id, tz=tz, http=http)
        else:  # pragma: no cover - validation rejects this earlier
            continue

        try:
            snapshot = source.fetch()
        except Exception as exc:  # noqa: BLE001 - reporting, not propagating
            failures += 1
            print(f"  {name:<8} FAIL  {exc}")
        else:
            segment = snapshot.segment.value if snapshot.segment else "unparsed"
            print(f"  {name:<8} OK    {snapshot.title!r} [{segment}]")

    print()
    if failures == len(config.tracker.sources):
        print("No source succeeded. See the README section 'Web API access' if you are")
        print("getting 404s from the official API -- that restriction is expected.")
        return EXIT_ERROR
    return EXIT_OK


def cmd_status(config: Config) -> int:
    state = State(config.tracker.state_file).load()
    print(f"state file:  {state.path}")
    print(f"polls:       {state.total_polls}")
    print(f"changes:     {state.total_changes}")
    print(f"failures:    {state.consecutive_failures} consecutive")

    if state.last_success_at:
        last = dt.datetime.fromtimestamp(state.last_success_at, config.tracker.tzinfo())
        print(f"last ok:     {last.isoformat(timespec='seconds')}")
    if state.last_error:
        print(f"last error:  {state.last_error}")

    if state.last_snapshot:
        snap = state.last_snapshot
        print("\nmost recent daylist:")
        print(f"  title:    {snap.get('title')}")
        print(f"  segment:  {snap.get('segment') or 'unparsed'}")
        print(f"  captured: {snap.get('captured_at')}")
        print(f"  source:   {snap.get('source')}")
    else:
        print("\nnothing recorded yet.")

    today = dt.datetime.now(config.tracker.tzinfo()).strftime("%Y-%m-%d")
    seen = state.seen_today(today)
    if seen:
        print(f"\nsegments seen on {today}: {', '.join(sorted(seen))}")
    return EXIT_OK


def cmd_formats() -> int:
    print("output formats:")
    for name in available_formats():
        print(f"  {name}")
    print("\nfields available to csv columns and template strings:")
    for field in FIELDS:
        print(f"  {{{field}}}")
    print('\nexample:\n  [[outputs]]\n  format = "template"')
    print('  path = "data/daylist.txt"')
    print('  template = "{local_date} {local_time} [{segment}] {title}"')
    return EXIT_OK


def cmd_init(path_str: str, *, force: bool) -> int:
    path = Path(path_str).expanduser()
    if path.exists() and not force:
        print(f"{path} already exists; pass --force to overwrite.", file=sys.stderr)
        return EXIT_ERROR
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(EXAMPLE_CONFIG, encoding="utf-8")
    except OSError as exc:
        print(f"cannot write {path}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(f"Wrote {path}.\n\nNext steps:\n  1. Set spotify.playlist to your daylist's share link.")
    print("  2. `daylist check` to confirm a source works.")
    print("  3. `daylist run` to start tracking.")
    return EXIT_OK


# -- entry point -----------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # `init` and `formats` must work before a config exists.
    if args.command == "init":
        return cmd_init(args.path, force=args.force)
    if args.command == "formats":
        return cmd_formats()

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    if args.verbose:
        config.logging.level = "DEBUG"
    elif args.log_level:
        config.logging.level = args.log_level
    configure_logging(config.logging)

    try:
        if args.command == "run":
            return cmd_run(config)
        if args.command == "once":
            return cmd_once(config, force=args.force, dry_run=args.dry_run)
        if args.command == "login":
            return cmd_login(config, open_browser=not args.no_browser, timeout=args.timeout)
        if args.command == "discover":
            return cmd_discover(config, write_back=args.write_back)
        if args.command == "check":
            return cmd_check(config)
        if args.command == "status":
            return cmd_status(config)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except DaylistError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130

    parser.error(f"unknown command {args.command!r}")
    return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
