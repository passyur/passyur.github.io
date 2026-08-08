"""A small HTTP client with retries, built on the standard library.

This package has no third-party dependencies on purpose: it is meant to run
unattended for months on a small box, and every dependency is something that
can break an unattended restart.  ``urllib`` is enough for four JSON endpoints.
"""

from __future__ import annotations

import gzip
import json
import logging
import random
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .errors import (
    AuthExpiredError,
    NotFoundError,
    PermanentError,
    RateLimitedError,
    TransientError,
)

log = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "daylist-tracker/1.0 (+https://github.com/passyur)"

#: 5xx and 408 are worth another attempt; 4xx generally is not.
RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504, 522, 524})


@dataclass(frozen=True)
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes
    url: str

    def json(self) -> Any:
        if not self.body:
            raise TransientError(f"empty response body from {self.url}")
        try:
            return json.loads(self.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            snippet = self.body[:200].decode("utf-8", "replace")
            raise TransientError(f"invalid JSON from {self.url}: {exc} (body: {snippet!r})") from exc

    def text(self, limit: int | None = None) -> str:
        raw = self.body if limit is None else self.body[:limit]
        return raw.decode("utf-8", "replace")


def _decode_body(raw: bytes, encoding: str | None) -> bytes:
    """Undo Content-Encoding.  Corrupt compression is treated as transient."""
    if not raw or not encoding:
        return raw
    encoding = encoding.lower().strip()
    try:
        if encoding == "gzip":
            return gzip.decompress(raw)
        if encoding == "deflate":
            return zlib.decompress(raw)
    except (OSError, zlib.error) as exc:
        raise TransientError(f"could not decompress {encoding} response: {exc}") from exc
    return raw


def _retry_after_seconds(headers: Mapping[str, str], fallback: float | None) -> float | None:
    """Parse Retry-After, clamped so a hostile value cannot stall us for a day.

    ``fallback`` of ``None`` means "no server hint, let the caller back off".
    """
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw:
        try:
            return max(0.0, min(float(raw.strip()), 3600.0))
        except ValueError:
            pass  # HTTP-date form; not worth parsing, fall through to backoff
    return fallback


class HttpClient:
    """Retrying HTTP client.

    Retries are bounded and jittered.  Callers get typed errors rather than
    ``HTTPError``, so the polling loop can tell "try again in a minute" from
    "this will never work".
    """

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_attempts: int = 4,
        backoff_base: float = 1.0,
        backoff_cap: float = 60.0,
        user_agent: str = DEFAULT_USER_AGENT,
        sleep: Callable[[float], None] = time.sleep,
        opener: urllib.request.OpenerDirector | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self.user_agent = user_agent
        self._sleep = sleep
        # ProxyHandler() with no argument reads the standard proxy env vars,
        # which is how this runs behind corporate egress proxies unmodified.
        self._opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        )

    def _backoff(self, attempt: int) -> float:
        """Exponential backoff with full jitter, to avoid thundering herds."""
        window = min(self.backoff_base * (2 ** (attempt - 1)), self.backoff_cap)
        return random.uniform(0.0, window)

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        data: bytes | Mapping[str, Any] | None = None,
        allow_retry: bool = True,
    ) -> Response:
        if params:
            query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
            url = f"{url}{'&' if '?' in url else '?'}{query}"

        body: bytes | None
        request_headers = {
            "User-Agent": self.user_agent,
            "Accept-Encoding": "gzip, deflate",
        }
        if isinstance(data, Mapping):
            body = urllib.parse.urlencode(data).encode("utf-8")
            request_headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = data
        request_headers.update(headers or {})

        attempts = self.max_attempts if allow_retry else 1
        last_error: BaseException | None = None

        for attempt in range(1, attempts + 1):
            try:
                return self._once(method, url, request_headers, body)
            except TransientError as exc:
                last_error = exc
                if attempt >= attempts:
                    break
                delay = exc.retry_after if exc.retry_after is not None else self._backoff(attempt)
                log.warning(
                    "%s %s failed (attempt %d/%d): %s -- retrying in %.1fs",
                    method,
                    _redact(url),
                    attempt,
                    attempts,
                    exc,
                    delay,
                )
                self._sleep(delay)

        assert last_error is not None
        raise last_error

    def _once(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> Response:
        req = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                resp_headers = dict(resp.headers.items())
                return Response(
                    status=resp.status,
                    headers=resp_headers,
                    body=_decode_body(raw, resp_headers.get("Content-Encoding")),
                    url=url,
                )
        except urllib.error.HTTPError as exc:
            raise self._classify(exc, url) from exc
        except urllib.error.URLError as exc:
            raise TransientError(f"network error for {_redact(url)}: {exc.reason}") from exc
        except (socket.timeout, TimeoutError) as exc:
            raise TransientError(f"timeout after {self.timeout}s for {_redact(url)}") from exc
        except ssl.SSLError as exc:
            raise TransientError(f"TLS error for {_redact(url)}: {exc}") from exc
        except ConnectionError as exc:
            raise TransientError(f"connection error for {_redact(url)}: {exc}") from exc

    def _classify(self, exc: urllib.error.HTTPError, url: str) -> BaseException:
        """Turn an HTTPError into the right typed error for the runner."""
        try:
            detail = _decode_body(exc.read(), exc.headers.get("Content-Encoding"))
        except Exception:  # noqa: BLE001 - error body is best-effort only
            detail = b""
        headers = dict(exc.headers.items()) if exc.headers else {}
        message = f"HTTP {exc.code} from {_redact(url)}"
        snippet = detail[:300].decode("utf-8", "replace").strip()
        if snippet:
            message = f"{message}: {snippet}"

        if exc.code == 401:
            return AuthExpiredError(message)
        if exc.code == 403:
            return PermanentError(
                f"{message} -- the token is valid but not allowed to read this resource. "
                "Spotify restricts algorithmic playlists (daylist included) for apps created "
                "after 27 Nov 2024; see README 'Web API access'."
            )
        if exc.code == 404:
            return NotFoundError(
                f"{message} -- playlist not found. For a daylist this usually means the same "
                "API restriction as 403 rather than a wrong ID; see README 'Web API access'."
            )
        if exc.code == 429:
            return RateLimitedError(message, retry_after=_retry_after_seconds(headers, 30.0))
        if exc.code in RETRYABLE_STATUS:
            return TransientError(message, retry_after=_retry_after_seconds(headers, None))
        return PermanentError(message)

    def get_json(self, url: str, **kwargs: Any) -> Any:
        return self.request("GET", url, **kwargs).json()


def _redact(url: str) -> str:
    """Strip query values from a URL before logging it.

    Auth codes and tokens ride in query strings; logs outlive their secrets.
    """
    parts = urllib.parse.urlsplit(url)
    if not parts.query:
        return url
    keys = [pair.split("=", 1)[0] for pair in parts.query.split("&") if pair]
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, "&".join(f"{k}=…" for k in keys), "")
    )
