from __future__ import annotations

import stat
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path

from daylist.auth import (
    EXPIRY_SKEW,
    SpotifyAuth,
    Token,
    TokenStore,
    challenge_for,
    generate_verifier,
)
from daylist.errors import AuthError, ConfigError
from tests.support import FakeOpener, client, http_error, json_response


class PkceTests(unittest.TestCase):
    def test_verifier_is_long_enough_and_url_safe(self):
        verifier = generate_verifier()
        self.assertGreaterEqual(len(verifier), 43)
        self.assertLessEqual(len(verifier), 128)
        self.assertEqual(urllib.parse.quote(verifier, safe="-._~"), verifier)

    def test_challenge_matches_the_rfc_7636_test_vector(self):
        verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        self.assertEqual(challenge_for(verifier), "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")

    def test_verifiers_are_unique(self):
        self.assertEqual(len({generate_verifier() for _ in range(20)}), 20)


class TokenTests(unittest.TestCase):
    def test_expired_accounts_for_the_skew(self):
        self.assertTrue(Token("a", expires_at=time.time() + EXPIRY_SKEW / 2).expired)
        self.assertFalse(Token("a", expires_at=time.time() + EXPIRY_SKEW + 60).expired)

    def test_from_response_requires_an_access_token(self):
        with self.assertRaises(AuthError):
            Token.from_response({"token_type": "Bearer"})

    def test_from_response_keeps_the_previous_refresh_token(self):
        previous = Token("old", expires_at=0, refresh_token="keepme", scope="s")
        token = Token.from_response({"access_token": "new", "expires_in": 3600}, previous)
        self.assertEqual(token.refresh_token, "keepme")
        self.assertEqual(token.scope, "s")

    def test_from_response_takes_a_rotated_refresh_token(self):
        previous = Token("old", expires_at=0, refresh_token="old-refresh")
        token = Token.from_response(
            {"access_token": "new", "refresh_token": "new-refresh"}, previous
        )
        self.assertEqual(token.refresh_token, "new-refresh")


class TokenStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "nested" / "token.json"
        self.addCleanup(self._tmp.cleanup)

    def test_round_trip(self):
        store = TokenStore(self.path)
        store.save(Token("acc", expires_at=123.0, refresh_token="ref", scope="playlist-read-private"))

        loaded = store.load()
        self.assertEqual(loaded.access_token, "acc")
        self.assertEqual(loaded.refresh_token, "ref")
        self.assertEqual(loaded.expires_at, 123.0)

    def test_file_is_owner_only(self):
        store = TokenStore(self.path)
        store.save(Token("acc", expires_at=0))
        mode = stat.S_IMODE(self.path.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_missing_file_loads_as_none(self):
        self.assertIsNone(TokenStore(self.path).load())

    def test_corrupt_file_loads_as_none(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("not json at all")
        self.assertIsNone(TokenStore(self.path).load())

    def test_no_temp_file_is_left_behind(self):
        store = TokenStore(self.path)
        store.save(Token("acc", expires_at=0))
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["token.json"])


class SpotifyAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = TokenStore(Path(self._tmp.name) / "token.json")
        self.addCleanup(self._tmp.cleanup)

    def auth(self, results, **kwargs) -> SpotifyAuth:
        return SpotifyAuth("client-id", store=self.store, http=client(results), **kwargs)

    def test_requires_a_client_id(self):
        with self.assertRaises(ConfigError):
            SpotifyAuth("", store=self.store)

    def test_authorize_url_carries_pkce_parameters(self):
        url = self.auth([]).build_authorize_url("verifier-value", "state-value")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)

        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["code_challenge"], [challenge_for("verifier-value")])
        self.assertEqual(query["state"], ["state-value"])
        self.assertEqual(query["client_id"], ["client-id"])

    def test_exchange_code_stores_the_token(self):
        auth = self.auth([json_response({"access_token": "a", "refresh_token": "r", "expires_in": 3600})])
        token = auth.exchange_code("the-code", "the-verifier")

        self.assertEqual(token.access_token, "a")
        self.assertEqual(self.store.load().refresh_token, "r")

    def test_exchange_without_a_refresh_token_is_an_error(self):
        auth = self.auth([json_response({"access_token": "a", "expires_in": 3600})])
        with self.assertRaises(AuthError) as ctx:
            auth.exchange_code("code", "verifier")
        self.assertIn("unattended", str(ctx.exception))

    def test_error_payload_becomes_an_auth_error(self):
        auth = self.auth([json_response({"error": "invalid_grant", "error_description": "bad code"})])
        with self.assertRaises(AuthError) as ctx:
            auth.exchange_code("code", "verifier")
        self.assertIn("bad code", str(ctx.exception))

    def test_pkce_sends_the_client_id_in_the_body(self):
        opener = FakeOpener([json_response({"access_token": "a", "refresh_token": "r"})])
        auth = self.auth([])
        auth.http._opener = opener
        auth.exchange_code("code", "verifier")

        body = opener.requests[0].data.decode()
        self.assertIn("client_id=client-id", body)
        self.assertIn("code_verifier=verifier", body)
        self.assertIsNone(opener.requests[0].get_header("Authorization"))

    def test_a_client_secret_switches_to_basic_auth(self):
        opener = FakeOpener([json_response({"access_token": "a", "refresh_token": "r"})])
        auth = self.auth([], client_secret="shh")
        auth.http._opener = opener
        auth.exchange_code("code", "verifier")

        self.assertTrue(opener.requests[0].get_header("Authorization").startswith("Basic "))

    def test_access_token_without_stored_credentials_is_an_error(self):
        with self.assertRaises(AuthError) as ctx:
            self.auth([]).access_token()
        self.assertIn("daylist login", str(ctx.exception))

    def test_access_token_returns_a_live_token_without_refreshing(self):
        self.store.save(Token("live", expires_at=time.time() + 3600, refresh_token="r"))
        auth = self.auth([http_error(500)])  # a refresh would fail loudly
        self.assertEqual(auth.access_token(), "live")

    def test_expired_token_is_refreshed_and_persisted(self):
        self.store.save(Token("stale", expires_at=time.time() - 10, refresh_token="r"))
        auth = self.auth([json_response({"access_token": "fresh", "expires_in": 3600})])

        self.assertEqual(auth.access_token(), "fresh")
        self.assertEqual(self.store.load().access_token, "fresh")
        # The response omitted refresh_token, so the old one must survive.
        self.assertEqual(self.store.load().refresh_token, "r")

    def test_force_refresh_ignores_a_live_token(self):
        self.store.save(Token("live", expires_at=time.time() + 3600, refresh_token="r"))
        auth = self.auth([json_response({"access_token": "forced", "expires_in": 3600})])
        self.assertEqual(auth.access_token(force_refresh=True), "forced")

    def test_refresh_without_a_refresh_token_is_an_error(self):
        auth = self.auth([])
        with self.assertRaises(AuthError):
            auth.refresh(Token("a", expires_at=0, refresh_token=None))

    def test_has_credentials_reflects_the_store(self):
        auth = self.auth([])
        self.assertFalse(auth.has_credentials())
        self.store.save(Token("a", expires_at=0, refresh_token="r"))
        self.assertTrue(auth.has_credentials())


if __name__ == "__main__":
    unittest.main()
