# daylist tracker

Records your Spotify **daylist** title every time it changes — the five
refreshes a day (early morning, morning, afternoon, evening, late night) — and
appends each one to whatever file format you configure.

Built to run continuously and unattended: no runtime dependencies, typed
error handling with backoff, durable state across restarts, and a loop that
does not exit when something upstream breaks.

```
$ daylist run
2026-08-08 05:12:03 INFO    daylist.runner: source chain: webapi -> oembed -> scrape
2026-08-08 05:12:03 INFO    daylist.runner: outputs: jsonl -> data/daylist.jsonl, markdown -> data/daylist.md
2026-08-08 05:12:04 INFO    daylist.runner: new daylist [early morning via oembed]:
    'gentle acoustic sunrise tuesday early morning' -> data/daylist.jsonl, data/daylist.md
```

---

## Quick start

Uses [uv](https://docs.astral.sh/uv/). From this directory:

```bash
uv sync                       # create .venv and install the package
uv run daylist init           # write a commented daylist.toml
```

Open your daylist in Spotify → **Share → Copy link**, and put it in
`daylist.toml`:

```toml
[spotify]
playlist = "https://open.spotify.com/playlist/YOUR_DAYLIST_ID"
```

Then:

```bash
uv run daylist check          # confirm a source can read it
uv run daylist once           # fetch and record one snapshot
uv run daylist run            # track continuously
```

That is the whole setup for the credential-free path. **No Spotify app, no
login, and no password is needed** unless you want the extra metadata the
official API provides — see [Web API access](#web-api-access).

To install it as a standalone tool on the machine that will run it:

```bash
uv tool install .             # puts `daylist` on your PATH
```

---

## How it gets the title

There is no "get my daylist" endpoint. The daylist is a per-user playlist with
a stable ID, so the ID is a one-time thing you copy from the app; after that
the tracker just watches that playlist's name.

Three sources are tried in order, and the first that works wins:

| Source | Credentials | Gives you | Notes |
| --- | --- | --- | --- |
| `webapi` | OAuth (PKCE) | title, description, snapshot id, track count, artwork | Richest, but see below |
| `oembed` | none | title, artwork | `open.spotify.com/oembed`, a public embed endpoint |
| `scrape` | none | title, description | Open Graph tags on the public playlist page |

A poll only fails when **every** source fails. That is the point of the chain:
the official API is the most informative and the most likely to be closed off,
while the other two need nothing but a network connection.

### Web API access

Since **27 November 2024**, Spotify returns `404` on algorithmically generated
playlists — daylist included — for apps created after that date. This is a
platform policy, not a bug in this tracker, and no scope or plan tier turns it
back on. If your app was created earlier it may still work.

The tracker handles this the boring way: the `webapi` source fails, gets
disabled for subsequent polls so it is not retried pointlessly, and `oembed`
takes over. `daylist check` shows you exactly which sources work for you:

```
  webapi   FAIL  HTTP 404 from https://api.spotify.com/v1/playlists/… -- playlist not found…
  oembed   OK    'wistful bedroom pop tuesday afternoon' [afternoon]
  scrape   OK    'wistful bedroom pop tuesday afternoon' [afternoon]
```

If that is your result, set `sources = ["oembed", "scrape"]` and skip the OAuth
setup entirely. You lose the description, track count, and snapshot id; the
title — the thing you actually wanted — is unaffected.

### Using the Web API anyway

If you want to try it:

1. Create an app at <https://developer.spotify.com/dashboard>.
2. Add `http://127.0.0.1:8888/callback` as a redirect URI.
3. Put the client id in `daylist.toml` (or `DAYLIST_CLIENT_ID`).
4. `uv run daylist login` — this opens your browser, you approve, and the
   refresh token is written to `~/.config/daylist/token.json` with `0600`
   permissions.
5. `uv run daylist discover` — looks through your playlists for one owned by
   Spotify whose title ends in a daypart, and prints the ID.

The flow is **OAuth 2.0 authorization code with PKCE**, so your password is
never typed into or seen by this program — you authorize in Spotify's own
browser page and it hands back a token. The only scope requested is
`playlist-read-private`. No client secret is required.

Discovery only works if the daylist already appears in your library, which
happens once you have opened it in a Spotify client. When it does not find
anything, the share-link route above always works.

---

## Output formats

The format is pluggable — configure any number of outputs, in any combination:

```toml
[[outputs]]
format = "jsonl"
path = "data/daylist.jsonl"

[[outputs]]
format = "sqlite"
path = "data/daylist.db"
```

| Format | Shape |
| --- | --- |
| `jsonl` | One JSON object per line. Default, and safest for an append-only log. |
| `json` | A single pretty-printed JSON array. Rewritten atomically each time. |
| `csv` | Header plus one row per record; `columns` selects a subset. |
| `markdown` | A Markdown table, readable straight from a repo. |
| `sqlite` | A `daylist` table with a uniqueness constraint, so repeats are no-ops. |
| `text` | Just the titles, one per line. |
| `template` | **A line format you define yourself.** |

### Defining your own format

`template` takes a `str.format` string over the record's fields:

```toml
[[outputs]]
format = "template"
path = "data/daylist.txt"
template = "{local_date} {local_time} [{segment}] {title}"
header = "# daylist history"
```

```
# daylist history
2026-08-08 05:12:04 [early morning] gentle acoustic sunrise tuesday early morning
2026-08-08 09:31:11 [morning] upbeat indie funk tuesday morning
```

Run `daylist formats` for the full field list. A template referencing an
unknown field is rejected at **startup**, not hours later at the first write.

Available fields:

`captured_at` · `local_date` · `local_time` · `segment` · `title` ·
`descriptors` · `weekday` · `description` · `source` · `playlist_id` ·
`snapshot_id` · `track_count` · `playlist_url` · `image_url`

Titles are parsed into parts as well as stored whole, so
`"wistful bedroom pop tuesday afternoon"` records `segment=afternoon`,
`weekday=tuesday`, `descriptors=["wistful","bedroom","pop"]`. A title that does
not parse is still recorded verbatim with `segment` empty — the parser never
drops data it does not understand.

---

## Commands

| Command | What it does |
| --- | --- |
| `daylist run` | Poll continuously and record every change. |
| `daylist once` | Poll a single time. `--force` records even if unchanged, `--dry-run` prints without writing. |
| `daylist check` | Validate config and try each source once, reporting each result. |
| `daylist status` | Show what has been recorded, last error, segments seen today. |
| `daylist login` | Authorize with Spotify (PKCE, opens a browser). |
| `daylist discover` | Find your daylist's playlist ID. `--set` writes it into the config. |
| `daylist formats` | List output formats and template fields. |
| `daylist init` | Write a commented example config. |

Exit codes: `0` success, `1` runtime error, `2` configuration error.

---

## Polling schedule

A flat interval either wastes requests all day or catches changes late, so the
cadence adapts:

- **Fast** (`fast_poll_interval`, default 120s) when the current daypart has
  not been captured yet, or a boundary is within `boundary_window`.
- **Slow** (`poll_interval`, default 900s) mid-daypart — and never sleeping
  past the moment the next boundary window opens.

Spotify publishes no refresh schedule and the real times drift, so
`[tracker.segment_times]` are pacing hints only. **They never gate what gets
recorded** — a change is recorded whenever it is seen, whatever the clock says.
A wrong guess costs a few extra requests and nothing else.

At these intervals the tracker makes roughly 100–150 requests a day, far inside
Spotify's rate limits.

---

## Running it continuously

### systemd

```bash
sudo cp deploy/daylist.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now daylist
journalctl -u daylist -f
```

The unit restarts on any exit, applies a start-limit so a crash loop backs off
instead of hammering Spotify, and confines the process to its own data
directory. `systemctl reload daylist` sends `SIGHUP`, which re-reads the config
without losing the schedule — and keeps the old config if the new one is
invalid.

### Docker

```bash
docker compose -f deploy/docker-compose.yml up -d
```

Set `DAYLIST_PLAYLIST` and `DAYLIST_TIMEZONE` in a `.env` file next to it.
Containers default to UTC, and dayparts are a local-time concept, so set the
timezone or your `local_date` will be wrong near midnight.

### Configuration via environment

Environment variables override the config file, so secrets and paths can come
from the unit or orchestrator instead of a checked-in file:

| Variable | Sets |
| --- | --- |
| `DAYLIST_CONFIG` | Path to the config file |
| `DAYLIST_PLAYLIST` | Daylist link, URI, or ID |
| `DAYLIST_CLIENT_ID` / `DAYLIST_CLIENT_SECRET` | Spotify app credentials |
| `DAYLIST_TOKEN_FILE` | Where the OAuth token lives |
| `DAYLIST_TIMEZONE` | IANA zone, e.g. `America/New_York` |
| `DAYLIST_SOURCES` | Comma-separated, e.g. `oembed,scrape` |
| `DAYLIST_OUTPUT` | Comma-separated `format:path`, e.g. `jsonl:/data/d.jsonl,csv:/data/d.csv` |
| `DAYLIST_STATE_FILE` | Where run state is persisted |
| `DAYLIST_POLL_INTERVAL` / `DAYLIST_FAST_POLL_INTERVAL` | Cadence, seconds |
| `DAYLIST_LOG_LEVEL` / `DAYLIST_LOG_FILE` / `DAYLIST_LOG_JSON` | Logging |

---

## Error handling

What a long-running process actually needs, and what this does about it:

| Situation | Behaviour |
| --- | --- |
| Network blip, 5xx, timeout | Retried in-request with jittered exponential backoff |
| HTTP 429 | Honours `Retry-After`, clamped to an hour so a bad value cannot stall the day |
| Expired access token | Refreshed automatically; one forced refresh retry on a `401` |
| A source refused permanently (403/404) | Disabled for later polls, chain continues, re-probed after a long backoff |
| Every source failing | Logged with all causes in one line; loop keeps polling with backoff |
| One output failing | The others still get the record; the failure is logged per-sink |
| *Every* output failing | State is not advanced, so the next poll retries that snapshot |
| Corrupt state file | Logged and ignored; the tracker starts fresh rather than refusing to run |
| Corrupt JSON array output | Quarantined to `*.corrupt-<ts>` and a new array started |
| Unwritable state or log path | Logged; recording continues, since state is an optimisation not the product |
| `SIGTERM` / `SIGINT` | Finishes the current poll, saves state, exits cleanly |
| `SIGHUP` | Reloads config; keeps the previous one if the new one is invalid |

Config is validated strictly at **startup** — unknown keys, unknown formats,
bad timezones, malformed templates, and too-fast intervals all fail
immediately, rather than at 3am.

Restarts do not duplicate records: a snapshot's identity is
`(title, local_date, segment)`, persisted in the state file. That is
deliberately not the `snapshot_id`, which Spotify bumps whenever track order
shifts under an unchanged title.

---

## Development

```bash
uv sync
uv run python -m unittest discover -s tests -t .
```

214 tests, no network access required. `tests/test_integration.py` runs the
real loop — sockets, HTTP parsing, source chain, writers, state file — against
a loopback HTTP server standing in for Spotify.

```
daylist/
├── cli.py            commands and argument parsing
├── config.py         load, merge, validate; environment overrides
├── runner.py         the polling loop and its error handling
├── scheduler.py      when to poll next
├── state.py          durable run state, so restarts do not duplicate
├── auth.py           OAuth PKCE flow and token storage
├── http.py           retrying stdlib HTTP client with typed errors
├── parsing.py        title -> segment, weekday, descriptors
├── discovery.py      finding the daylist's playlist ID
├── sources/          webapi, oembed, scrape, and the fallback chain
└── writers/          jsonl, json, csv, markdown, sqlite, text, template
```

### Verification status

Everything here is tested against mocked and loopback HTTP. **The live Spotify
endpoints have not been exercised** — the environment this was built in blocks
`open.spotify.com` and `api.spotify.com` at the network layer, and no account
was used.

So the parts that depend on Spotify's real responses are written to
documented/observed shapes but unconfirmed: the exact oEmbed payload, the
Open Graph markup on the playlist page, whether the Web API 404s for your app,
and whether your daylist shows up in `discover`. `daylist check` is the
one-command way to find out — it reports each source independently and tells
you which to enable.

---

## License

MIT
