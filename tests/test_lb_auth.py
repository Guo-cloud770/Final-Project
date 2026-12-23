"""Offline coverage of the local quote-only OAuth client. Every grant is fictitious."""
import base64
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import lb_auth as lb


NOW = 1_798_000_000
HOST = "https://openapi.longbridge.com"
CLIENT = "fixture-client"
ACCESS = "fixture-access-token"
REFRESH = "fixture-refresh-token"
CODE = "fixture-authorization-code"
PAYLOAD = {"symbol": ["AAPL.US"]}
SUCCESS = {"code": 0, "data": {"secu_quote": []}}


def grant(**changes):
    return {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600,
            "scope": "3", **changes}


class LongbridgeAuthorization(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "client" / "longbridge.dat"
        self.enterContext(patch.object(lb, "_file", return_value=self.path))
        self.enterContext(patch.multiple(lb, _session=None, _loaded=False, _version=None,
                                         _generation=0, _state="unbound", _message="",
                                         _invalid=False, _retry=0))
        self.clock = SimpleNamespace(time=lambda: NOW, monotonic=Mock(return_value=500))
        self.enterContext(patch.object(lb, "time", self.clock))
        self.offline = self.enterContext(patch.object(lb, "_offline", return_value=False))
        # No test may create a listener, launch a thread or open an external URL.
        self.thread = Mock()
        self.enterContext(patch.object(lb, "threading", SimpleNamespace(Thread=self.thread)))
        self.browser = self.enterContext(patch.object(lb, "webbrowser"))
        self.browser.open.return_value = True
        self.listener = self.enterContext(patch.object(lb, "_LocalServer"))
        self.server = self.listener.return_value.__enter__.return_value
        self.server.server_port = 43210
        self.server.handle_request.side_effect = lambda: setattr(self.server, "result", CODE)
        self.opener = self.enterContext(patch.object(lb, "build_opener"))
        self.opener.return_value.open.side_effect = AssertionError("Unexpected HTTP request")
        self.transport = lb._request
        self.request = self.enterContext(patch.object(lb, "_request", side_effect=AssertionError("Unexpected request")))

    def store(self, **changes):
        session = lb._parse_grant(grant(**changes), CLIENT, HOST)
        lb._save(session)
        lb._loaded = False
        return session

    def replace_grant(self):
        # Simulate another local edition atomically rebinding the same device.
        other = lb._parse_grant(grant(access_token="fixture-second-access"), "fixture-other-client", HOST)
        with patch.object(lb, "_version", lb._version):
            lb._save(other)

    def assert_status(self, state, bound):
        status = lb.status()
        self.assertEqual(set(status), {"state", "message", "bound"})
        self.assertEqual((status["state"], status["bound"]), (state, bound))
        for private in (CLIENT, ACCESS, REFRESH, CODE, "fixture-second-access"):
            self.assertNotIn(private, status["message"])

    def test_unbound_offline_and_reopen_from_local_file(self):
        self.assert_status("unbound", False)
        self.assertFalse(lb.connected())
        self.assertFalse(self.path.exists())
        self.store()
        self.assert_status("connected", True)
        lb._session, lb._loaded, lb._version = None, False, None
        self.assertTrue(lb.connected())
        self.assertEqual(lb._session["access_token"], ACCESS)
        self.offline.return_value = True
        self.assert_status("offline", True)
        self.assertFalse(lb.connected())
        lb.start()
        with self.assertRaises(lb.APIError):
            lb.post(lb.QUOTES, PAYLOAD)
        self.request.assert_not_called()
        self.thread.assert_not_called()
        self.browser.open.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_dpapi_storage_contains_no_plaintext_and_roundtrips(self):
        session = self.store()
        raw = self.path.read_bytes()
        for value in (CLIENT, ACCESS, REFRESH):
            self.assertNotIn(value.encode(), raw)
        self.assertEqual(json.loads(lb._protect(raw, decrypt=True)), session)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assert_status("connected", True)

    @unittest.skipIf(os.name == "nt", "POSIX file permissions")
    def test_unix_rejects_overly_broad_file_permissions(self):
        self.store()
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        self.path.chmod(0o644)
        self.assert_status("error", False)
        self.assertFalse(lb.connected())

    def test_rejects_corrupt_oversized_or_wrong_host_storage(self):
        self.path.parent.mkdir()
        for raw in (b"invalid grant", b"x" * (128 * 1024 + 1)):
            self.path.write_bytes(raw)
            self.assert_status("error", False)
        lb._save(dict(self.store(), host="https://invalid.example"))
        self.assert_status("error", False)
        self.assertFalse(lb.connected())
        self.request.assert_not_called()

    def test_grant_accepts_only_quote_permissions_and_well_formed_fields(self):
        for scope in ("3", "quote", "quote.read", "market_data", "market.read"):
            self.assertEqual(lb._parse_grant(grant(scope=scope), CLIENT, HOST)["expires"], NOW + 3600)
        for overrides, error in (
                ({"scope": "3 trade"}, -3), ({"scope": "account.read"}, -3),
                ({"scope": "quote watchlist"}, -3), ({"access_token": ""}, -2),
                ({"refresh_token": None}, -2), ({"access_token": "invalid\nvalue"}, -2),
                ({"expires_in": 0}, -2), ({"expires_in": "later"}, -2)):
            with self.subTest(field=next(iter(overrides))), self.assertRaises(lb.APIError) as exc:
                lb._parse_grant(grant(**overrides), CLIENT, HOST)
            self.assertEqual(exc.exception.code, error)

    def test_transport_restricts_hosts_and_credentials_to_quote_paths(self):
        self.store()
        self.assertEqual(lb.PATHS, {"/v1/quote/quotes", "/v1/quote/trades", "/v1/quote/intraday"})
        for path in ("/oauth2/token", "/v1/trade/order", "/v1/account", lb.QUOTES + "?other"):
            with self.assertRaises(lb.APIError):
                lb.post(path, PAYLOAD)
        self.request.assert_not_called()
        # Exercise the transport guard while the underlying opener stays mocked.
        self.request.side_effect = self.transport
        for host, path, token in (
                ("https://invalid.example", lb.QUOTES, ACCESS),
                ("http://openapi.longbridge.com", lb.QUOTES, ACCESS),
                (HOST, "/oauth2/register", ACCESS), (HOST, "/oauth2/token", ACCESS),
                (HOST, "/v1/trade/order", ACCESS), (HOST, lb.QUOTES, None)):
            with self.assertRaises(lb.APIError):
                lb._request(host, path, {}, bearer=token)
        self.opener.assert_not_called()
        self.assertIsNone(lb._NoRedirect().redirect_request())

    def test_transport_error_and_api_body_never_expose_private_details(self):
        self.store()
        self.request.side_effect = self.transport
        private = f"https://invalid.example/?code={CODE}"
        self.opener.return_value.open.side_effect = HTTPError(private, 403, ACCESS, {}, BytesIO(REFRESH.encode()))
        with self.assertRaises(lb.APIError) as error:
            lb.post(lb.QUOTES, PAYLOAD)
        self.assertEqual(error.exception.code, 403)
        self.opener.assert_called_once_with(lb._NoRedirect)
        self.assert_status("error", True)
        self.request.side_effect = [{"code": 301606, "message": REFRESH, "data": {"detail": private}}]
        with self.assertRaises(lb.APIError) as failure:
            lb.post(lb.QUOTES, PAYLOAD)
        self.assertEqual(failure.exception.code, 301606)
        for value in (private, CODE, ACCESS, REFRESH):
            self.assertNotIn(value, str(error.exception) + str(failure.exception))
        self.assert_status("error", True)

    def test_cached_token_refresh_rotation_and_reopen(self):
        self.store(expires_in=90)
        self.request.side_effect = [grant(access_token="new-access", refresh_token="rotated-refresh"),
                                    SUCCESS, SUCCESS, SUCCESS]
        version = lb.generation()
        for path in (lb.QUOTES, "/v1/quote/trades", "/v1/quote/intraday"):
            self.assertEqual(lb.post(path, PAYLOAD), SUCCESS["data"])
        calls = self.request.call_args_list
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[0].args, (HOST, "/oauth2/token", dict(
            client_id=CLIENT, grant_type="refresh_token", refresh_token=REFRESH)))
        self.assertTrue(calls[0].kwargs["form"])
        self.assertNotIn("bearer", calls[0].kwargs)
        for call in calls[1:]:
            self.assertEqual(call.kwargs["bearer"], "new-access")
        self.assertEqual(lb.generation(), version)
        lb._loaded, lb._session = False, None
        self.assertTrue(lb.connected())
        self.assertEqual(lb._session["refresh_token"], "rotated-refresh")
        self.assertEqual(lb._session["access_token"], "new-access")

    def test_unauthorized_retries_once_then_blocks_until_rebind(self):
        self.store()
        self.request.side_effect = [lb.APIError(401), {"access_token": "renewed", "scope": "3"},
                                    {"code": 401002, "message": ACCESS}]
        with self.assertRaises(lb.APIError):
            lb.post(lb.QUOTES, PAYLOAD)
        self.assertEqual(self.request.call_count, 3)
        self.assertEqual(self.request.call_args.kwargs["bearer"], "renewed")
        self.assertEqual(lb._session["refresh_token"], REFRESH)
        self.assertFalse(lb.connected())
        self.assert_status("error", True)
        with self.assertRaises(lb.APIError):
            lb.post(lb.QUOTES, PAYLOAD)
        self.assertEqual(self.request.call_count, 3)

    def test_expanded_scope_during_refresh_does_not_replace_grant(self):
        self.store(expires_in=1)
        before = self.path.read_bytes()
        self.request.side_effect = [grant(scope="3 trade")]
        with self.assertRaises(lb.APIError) as exc:
            lb.post(lb.QUOTES, PAYLOAD)
        self.assertEqual(exc.exception.code, -3)
        self.assertFalse(lb.connected())
        self.assertEqual(self.path.read_bytes(), before)
        self.assert_status("error", True)

    def test_rate_limit_cooldown_and_recovery(self):
        self.store()
        self.request.side_effect = [lb.APIError(429), SUCCESS]
        with self.assertRaises(lb.APIError):
            lb.post(lb.QUOTES, PAYLOAD)
        self.assert_status("error", True)
        self.clock.monotonic.return_value = 529
        self.assertFalse(lb.connected())
        self.clock.monotonic.return_value = 530
        self.assertEqual(lb.post(lb.QUOTES, PAYLOAD), SUCCESS["data"])
        self.assert_status("connected", True)

    def test_disconnect_and_external_grant_change_discard_pending_response(self):
        self.store()
        version = lb.generation()
        def switched(*args, **kwargs):
            self.replace_grant()
            return SUCCESS
        self.request.side_effect = switched
        with self.assertRaises(lb.APIError):
            lb.post(lb.QUOTES, PAYLOAD)
        self.assertGreater(lb.generation(), version)
        self.assert_status("connected", True)
        self.assertEqual(lb._session["client_id"], "fixture-other-client")
        version = lb.generation()
        lb.disconnect()
        self.assertGreater(lb.generation(), version)
        self.assertFalse(self.path.exists())
        self.assertFalse(lb.connected())
        self.assert_status("unbound", False)
        lb.disconnect()
        self.assert_status("unbound", False)

    def test_authorization_is_quote_only_pkce_and_single_flight(self):
        self.request.side_effect = [{"client_id": CLIENT}, grant(), SUCCESS]
        lb.start()
        lb.start()
        self.assert_status("waiting", False)
        self.thread.assert_called_once()
        self.thread.return_value.start.assert_called_once()
        lb._authorize(lb.generation())
        self.assert_status("connected", True)
        self.listener.assert_called_once_with(("127.0.0.1", 0), lb._Callback)
        url = urlsplit(self.browser.open.call_args.args[0])
        self.assertEqual(url.scheme + "://" + url.netloc + url.path, HOST + "/oauth2/authorize")
        params = parse_qs(url.query)
        self.assertEqual(params["scope"], ["3"])
        self.assertEqual(params["state"], [self.server.nonce])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        registration, exchange, check = self.request.call_args_list
        self.assertEqual(registration.args[1], "/oauth2/register")
        self.assertEqual(registration.args[2]["token_endpoint_auth_method"], "none")
        self.assertEqual(params["redirect_uri"], ["http://127.0.0.1:43210/callback"])
        self.assertEqual(registration.args[2]["redirect_uris"], params["redirect_uri"])
        self.assertEqual(exchange.args[1], "/oauth2/token")
        self.assertTrue(exchange.kwargs["form"])
        self.assertEqual(exchange.args[2]["code"], CODE)
        verifier = exchange.args[2]["code_verifier"]
        challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(params["code_challenge"], [challenge])
        self.assertNotIn(verifier, url.query)
        self.assertEqual(check.args[1], lb.QUOTES)

    def test_cancel_while_waiting_ignores_late_code(self):
        self.request.side_effect = [{"client_id": CLIENT}]
        lb.start()
        def cancel():
            lb.disconnect()
            self.server.result = CODE
        self.server.handle_request.side_effect = cancel
        lb._authorize(lb.generation())
        self.assert_status("unbound", False)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.request.call_count, 1)

    def test_declined_authorization_never_exchanges_or_stores_a_code(self):
        self.request.side_effect = [{"client_id": CLIENT}]
        self.server.handle_request.side_effect = lambda: setattr(self.server, "result", "")
        lb.start()
        lb._authorize(lb.generation())
        self.assertEqual(self.request.call_count, 1)
        self.assert_status("error", False)
        self.assertFalse(self.path.exists())

    def test_rejected_rebind_keeps_previous_local_grant(self):
        self.store()
        previous = self.path.read_bytes()
        self.request.side_effect = [{"client_id": "fixture-other-client"},
                                    grant(scope="quote trade", access_token="fixture-second-access")]
        lb.start()
        lb._authorize(lb.generation())
        self.assert_status("error", True)
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(lb._session["client_id"], CLIENT)
        self.assertEqual(self.request.call_count, 2)

    def test_unlink_in_another_edition_prevents_further_requests(self):
        self.store()
        self.assertTrue(lb.connected())
        version = lb.generation()
        self.path.unlink()
        with self.assertRaises(lb.APIError):
            lb.post(lb.QUOTES, PAYLOAD)
        self.request.assert_not_called()
        self.assertGreater(lb.generation(), version)
        self.assert_status("unbound", False)

    def test_other_edition_rebind_during_token_exchange_wins(self):
        self.store()
        self.assertTrue(lb.connected())
        lb.start()
        def exchange(host, path, fields, **kwargs):
            if path == "/oauth2/register":
                return {"client_id": CLIENT}
            self.replace_grant()
            return grant()
        self.request.side_effect = exchange
        lb._authorize(lb.generation())
        self.assertEqual(self.request.call_count, 2)
        self.assert_status("connected", True)
        self.assertEqual(lb._session["client_id"], "fixture-other-client")

    def test_callback_checks_host_path_and_state_without_echoing_the_code(self):
        handler = lb._Callback.__new__(lb._Callback)
        handler.server = SimpleNamespace(server_port=43210, nonce="fixture-state", result=None)
        handler.wfile = BytesIO()
        for method in ("send_error", "send_response", "send_header", "end_headers"):
            setattr(handler, method, Mock())
        expected = "127.0.0.1:43210"
        for host, path, state in (("invalid.example", "/callback", "fixture-state"),
                                  (expected, "/other", "fixture-state"),
                                  (expected, "/callback", "incorrect")):
            handler.headers = {"Host": host}
            handler.path = f"{path}?state={state}&code={CODE}"
            handler.do_GET()
            handler.send_error.assert_called_with(404)
            self.assertIsNone(handler.server.result)
        handler.path = "/callback?state=fixture-state&code=" + CODE
        handler.do_GET()
        handler.send_response.assert_called_once_with(200)
        handler.send_header.assert_any_call("Cache-Control", "no-store")
        self.assertEqual(handler.server.result, CODE)
        self.assertNotIn(CODE.encode(), handler.wfile.getvalue())
        self.assertNotIn(handler.server.nonce.encode(), handler.wfile.getvalue())


if __name__ == "__main__":
    unittest.main()
