"""Spotify OAuth: PKCE authorization-code flow plus token storage.

PKCE is the default because it needs no client secret on the box running the
tracker -- a long-lived unattended process is exactly where you do not want a
secret sitting in a config file.  A confidential client (with a secret) is
supported for people who already have one.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import os
import secrets
import stat
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from .errors import AuthError, ConfigError, TransientError
from .http import HttpClient

log = logging.getLogger(__name__)

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"

#: ``playlist-read-private`` is what lets /me/playlists surface the daylist
#: during discovery.  We ask for nothing else -- no library or listening data.
DEFAULT_SCOPES: tuple[str, ...] = ("playlist-read-private",)

#: Refresh this many seconds before nominal expiry, so a slow request cannot
#: land on the far side of the boundary with a dead token.
EXPIRY_SKEW = 60.0


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def generate_verifier() -> str:
    """RFC 7636 code verifier (43-128 chars of unreserved characters)."""
    return _b64url(secrets.token_bytes(64))


def challenge_for(verifier: str) -> str:
    return _b64url(hashlib.sha256(verifier.encode("ascii")).digest())


@dataclass
class Token:
    access_token: str
    expires_at: float
    refresh_token: str | None = None
    scope: str = ""
    token_type: str = "Bearer"

    @property
    def expired(self) -> bool:
        return time.time() >= self.expires_at - EXPIRY_SKEW

    def to_dict(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "scope": self.scope,
            "token_type": self.token_type,
        }

    @classmethod
    def from_response(cls, payload: dict[str, Any], previous: "Token | None" = None) -> "Token":
        if "access_token" not in payload:
            raise AuthError(f"token response had no access_token: {sorted(payload)}")
        expires_in = float(payload.get("expires_in", 3600))
        return cls(
            access_token=payload["access_token"],
            # Spotify rotates refresh tokens only sometimes; keep the old one
            # when the response omits it, or the next restart cannot refresh.
            refresh_token=payload.get("refresh_token")
            or (previous.refresh_token if previous else None),
            expires_at=time.time() + expires_in,
            scope=payload.get("scope", previous.scope if previous else ""),
            token_type=payload.get("token_type", "Bearer"),
        )


class TokenStore:
    """Persists a token to disk with owner-only permissions."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path).expanduser()

    def load(self) -> Token | None:
        try:
            raw = self.path.read_text("utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise AuthError(f"cannot read token file {self.path}: {exc}") from exc
        try:
            data = json.loads(raw)
            return Token(
                access_token=data["access_token"],
                refresh_token=data.get("refresh_token"),
                expires_at=float(data.get("expires_at", 0)),
                scope=data.get("scope", ""),
                token_type=data.get("token_type", "Bearer"),
            )
        except (ValueError, KeyError, TypeError) as exc:
            # A corrupt token file should not wedge the service forever; the
            # caller can re-run `login`.
            log.warning("token file %s is unreadable (%s); treating as absent", self.path, exc)
            return None

    def save(self, token: Token) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            # Create with 0600 from the start rather than chmod-after-write,
            # which would leave a window where the token is world-readable.
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(token.to_dict(), handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except OSError as exc:
            raise AuthError(f"cannot write token file {self.path}: {exc}") from exc
        finally:
            tmp.unlink(missing_ok=True)


class SpotifyAuth:
    """Owns the access token lifecycle for the Web API source."""

    def __init__(
        self,
        client_id: str,
        *,
        store: TokenStore,
        http: HttpClient | None = None,
        client_secret: str | None = None,
        redirect_uri: str = "http://127.0.0.1:8888/callback",
        scopes: tuple[str, ...] = DEFAULT_SCOPES,
    ) -> None:
        if not client_id:
            raise ConfigError("spotify.client_id is required for the webapi source")
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.scopes = scopes
        self.store = store
        self.http = http or HttpClient()
        self._token: Token | None = None
        self._lock = threading.Lock()

    # -- token acquisition -------------------------------------------------

    def build_authorize_url(self, verifier: str, state: str) -> str:
        params = {
            "client_id": self.client_id,
            "response_type": "code",
            "redirect_uri": self.redirect_uri,
            "scope": " ".join(self.scopes),
            "state": state,
            "code_challenge_method": "S256",
            "code_challenge": challenge_for(verifier),
        }
        return f"{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}"

    def _token_request(self, form: dict[str, str], previous: Token | None = None) -> Token:
        headers: dict[str, str] = {}
        if self.client_secret:
            basic = base64.b64encode(
                f"{self.client_id}:{self.client_secret}".encode("utf-8")
            ).decode("ascii")
            headers["Authorization"] = f"Basic {basic}"
        else:
            form = {**form, "client_id": self.client_id}

        response = self.http.request("POST", TOKEN_URL, headers=headers, data=form)
        payload = response.json()
        if "error" in payload:
            raise AuthError(
                f"token request failed: {payload.get('error')} "
                f"{payload.get('error_description', '')}".strip()
            )
        return Token.from_response(payload, previous)

    def exchange_code(self, code: str, verifier: str) -> Token:
        token = self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": verifier,
            }
        )
        if not token.refresh_token:
            raise AuthError(
                "Spotify returned no refresh token; the tracker cannot run unattended. "
                "Check that the app's redirect URI matches exactly."
            )
        self._token = token
        self.store.save(token)
        return token

    def refresh(self, token: Token) -> Token:
        if not token.refresh_token:
            raise AuthError("no refresh token stored; run `daylist login` again")
        refreshed = self._token_request(
            {"grant_type": "refresh_token", "refresh_token": token.refresh_token},
            previous=token,
        )
        self._token = refreshed
        self.store.save(refreshed)
        log.info("refreshed Spotify access token")
        return refreshed

    def access_token(self, *, force_refresh: bool = False) -> str:
        """Return a live access token, refreshing on demand.

        Locked because the runner may poll while a manual command touches the
        same store; two concurrent refreshes would race to write the file and
        one of the resulting refresh tokens would be invalidated.
        """
        with self._lock:
            token = self._token or self.store.load()
            if token is None:
                raise AuthError(
                    f"no stored credentials at {self.store.path}; run `daylist login` first"
                )
            if force_refresh or token.expired:
                token = self.refresh(token)
            self._token = token
            return token.access_token

    def has_credentials(self) -> bool:
        return (self._token or self.store.load()) is not None


# -- interactive login ----------------------------------------------------


class _CallbackHandler(BaseHTTPRequestHandler):
    """Single-shot handler that captures the OAuth redirect."""

    result: dict[str, str] = {}

    def do_GET(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        captured = {k: v[0] for k, v in query.items()}
        type(self).result.update(captured)

        if "error" in captured:
            body = f"<h1>Authorization failed</h1><p>{html.escape(captured['error'])}</p>"
            status = 400
        elif "code" in captured:
            body = "<h1>Authorized</h1><p>You can close this tab and return to the terminal.</p>"
            status = 200
        else:
            body = "<h1>Waiting for the Spotify redirect…</h1>"
            status = 404

        payload = f"<!doctype html><meta charset=utf-8>{body}".encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: Any) -> None:
        """Silence the default stderr access log."""


def login_interactive(auth: SpotifyAuth, *, open_browser: bool = True, timeout: float = 300.0) -> Token:
    """Run the PKCE flow against a temporary loopback listener."""
    parsed = urllib.parse.urlsplit(auth.redirect_uri)
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise ConfigError(
            f"redirect_uri must point at loopback for interactive login, got {auth.redirect_uri}"
        )
    port = parsed.port or 80
    verifier = generate_verifier()
    state = secrets.token_urlsafe(24)

    # A fresh subclass per login so the captured result cannot leak between
    # calls through the class attribute.
    handler: type[_CallbackHandler] = type("_Handler", (_CallbackHandler,), {"result": {}})
    try:
        server = HTTPServer(("127.0.0.1", port), handler)
    except OSError as exc:
        raise ConfigError(f"cannot listen on 127.0.0.1:{port} for the OAuth redirect: {exc}") from exc

    url = auth.build_authorize_url(verifier, state)
    print("Open this URL to authorize the tracker:\n")
    print(f"  {url}\n")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception as exc:  # noqa: BLE001 - headless boxes have no browser
            log.debug("could not open a browser automatically: %s", exc)

    server.timeout = timeout
    with server:
        deadline = time.monotonic() + timeout
        while not handler.result and time.monotonic() < deadline:
            server.handle_request()

    result = handler.result
    if not result:
        raise AuthError(f"no OAuth redirect received within {timeout:.0f}s")
    if "error" in result:
        raise AuthError(f"Spotify denied the authorization: {result['error']}")
    if result.get("state") != state:
        # Mismatched state means the response is not the one we initiated.
        raise AuthError("OAuth state mismatch; discarding the response")
    if "code" not in result:
        raise AuthError("OAuth redirect carried no authorization code")

    return auth.exchange_code(result["code"], verifier)


def client_credentials_token(
    client_id: str, client_secret: str, http: HttpClient | None = None
) -> Token:
    """App-only token.

    Useful for public playlists, but note it carries no user identity, so it
    cannot read *your* daylist.  Provided for completeness and testing.
    """
    client = http or HttpClient()
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
    response = client.request(
        "POST",
        TOKEN_URL,
        headers={"Authorization": f"Basic {basic}"},
        data={"grant_type": "client_credentials"},
    )
    payload = response.json()
    if "error" in payload:
        raise AuthError(f"client credentials failed: {payload.get('error_description', payload)}")
    if not isinstance(payload, dict):
        raise TransientError("unexpected token response shape")
    return Token.from_response(payload)
