# Build from the repository's spotify-daylist directory:
#   docker build -f deploy/Dockerfile -t daylist-tracker .
#
# Run it (see deploy/docker-compose.yml for the friendlier version):
#   docker run -d --name daylist \
#     -e DAYLIST_PLAYLIST="https://open.spotify.com/playlist/YOUR_ID" \
#     -e DAYLIST_TIMEZONE="America/New_York" \
#     -e DAYLIST_SOURCES="oembed,scrape" \
#     -v daylist-data:/data \
#     daylist-tracker

FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /uvx /usr/local/bin/

# tzdata so DAYLIST_TIMEZONE resolves; zoneinfo ships no database of its own.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# The lockfile is copied first so the layer caches independently of the source.
# There are no runtime dependencies, so this resolves to just the package.
COPY pyproject.toml uv.lock README.md ./
COPY daylist ./daylist
RUN uv sync --locked --no-dev \
    && ln -s /app/.venv/bin/daylist /usr/local/bin/daylist

# Unprivileged, owning only the data volume.
RUN useradd --system --create-home --uid 10001 daylist \
    && mkdir -p /data \
    && chown daylist:daylist /data
USER daylist

VOLUME ["/data"]
ENV DAYLIST_STATE_FILE=/data/state.json \
    DAYLIST_OUTPUT=jsonl:/data/daylist.jsonl

# `check` exits non-zero when no source can reach the daylist, which is exactly
# the condition worth restarting or alerting on.
HEALTHCHECK --interval=15m --timeout=30s --start-period=1m --retries=3 \
    CMD ["daylist", "check"]

ENTRYPOINT ["daylist"]
CMD ["run"]
