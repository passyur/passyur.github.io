"""Test helpers: a fake urllib opener so nothing touches the network."""

from __future__ import annotations

import datetime as dt
import io
import json
import urllib.error
from email.message import Message
from typing import Any, Iterable

from daylist.http import HttpClient

UTC = dt.timezone.utc


def headers(mapping: dict[str, str] | None = None) -> Message:
    message = Message()
    for key, value in (mapping or {}).items():
        message[key] = value
    return message


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200, header_map: dict[str, str] | None = None):
        self._body = body
        self.status = status
        self.headers = headers(header_map)

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def http_error(code: int, body: bytes = b"", header_map: dict[str, str] | None = None):
    return urllib.error.HTTPError(
        url="https://example.test/x",
        code=code,
        msg="error",
        hdrs=headers(header_map),
        fp=io.BytesIO(body),
    )


class FakeOpener:
    """Returns queued results in order; the last one repeats forever."""

    def __init__(self, results: Iterable[Any]) -> None:
        self.results = list(results)
        self.requests: list[Any] = []

    def open(self, request: Any, timeout: float | None = None) -> Any:
        self.requests.append(request)
        result = self.results[min(len(self.requests) - 1, len(self.results) - 1)]
        if isinstance(result, BaseException):
            raise result
        if callable(result):
            return result(request)
        return result


def json_response(payload: Any, status: int = 200) -> FakeResponse:
    return FakeResponse(
        json.dumps(payload).encode("utf-8"),
        status=status,
        header_map={"Content-Type": "application/json"},
    )


def client(results: Iterable[Any], **kwargs: Any) -> HttpClient:
    """An HttpClient wired to a fake opener, with sleeping disabled."""
    kwargs.setdefault("max_attempts", 2)
    kwargs.setdefault("sleep", lambda _seconds: None)
    return HttpClient(opener=FakeOpener(results), **kwargs)
