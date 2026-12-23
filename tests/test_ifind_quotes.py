"""Synthetic iFinD HTTP fixtures. These tests never contact a provider."""
import json
import os
import unittest
from unittest.mock import Mock, patch

import ifind_quotes as api


KEY = "test-refresh-value"
ACCESS = "test-access-value"
GRANT = {"errorcode": 0, "data": {"access_token": ACCESS}}
SH = {"thscode": "600000.SH", "table": {"tradeDate": [20250102], "tradeTime": [93517123],
      "latest": [10.21], "preClose": ["10.05"], "open": [10], "high": [10.35], "low": [9.9],
      "amount": [8712345], "volume": [864], "latestVolume": [2]}}
QUOTES = {"errorcode": 0, "tables": [SH]}


def response(data, status=200):
    res = Mock(status=status)
    res.read.return_value = data if isinstance(data, bytes) else json.dumps(data).encode()
    return res


class IfindQuoteTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PAPER_OFFLINE="0"))
        self.https = self.enterContext(patch.object(api, "HTTPSConnection"))
        self.wire = self.https.return_value
        api.clear()
        self.addCleanup(api.clear)

    def assert_safe_error(self, key=KEY):
        with self.assertRaises(ValueError) as failure:
            api.fetch(key, ["sh600000"])
        self.assertIn(str(failure.exception), api.ERRORS)
        self.assertNotIn(KEY, str(failure.exception))
        self.assertNotIn(ACCESS, str(failure.exception))

    def test_batch_field_mapping_and_separate_credentials(self):
        sz = {"thscode":"000001.SZ", "time":["2025-01-02 09:35:00"],
              "table":{"latest":[7.1], "volume":[300]}, "units":{"volume":"股"}}
        etf = {"thscode":"510300.SH", "table":{"latest":3.55, "tradeDate":"2025-01-02",
                                              "tradeTime":"09:35:01.027"}}
        extra = dict(SH, thscode="601000.SH")
        self.wire.getresponse.side_effect = [response(GRANT),
            response(dict(QUOTES, tables=[sz, etf, extra, SH]))]
        rows = api.fetch(KEY, ["sh600000", "sz000001", "sh510300", "sh600000", "sh000001",
                               "sz399001", "hk00700", "usGOOG", "bj870001", "sh600000,000001.SZ"])
        self.assertEqual(set(rows), {"sh600000","sz000001","sh510300"})
        self.assertEqual(rows["sh600000"], dict(price=10.21, prev=10.05, open=10, high=10.35, low=9.9,
                         asof="2025-01-02 09:35:17", amount=8712345, volume=None))
        self.assertEqual(rows["sz000001"]["asof"], "2025-01-02 09:35:00")
        self.assertEqual(rows["sz000001"]["volume"], 300)
        self.assertEqual(rows["sh510300"]["asof"], "2025-01-02 09:35:01")
        self.assertIsNone(rows["sh510300"]["prev"])
        for connection in self.https.call_args_list:
            self.assertEqual(connection.args, ("quantapi.51ifind.com",))
            self.assertGreater(connection.kwargs["timeout"], 0)
        login, quotes = (call.args for call in self.wire.request.call_args_list)
        self.assertEqual(login[:3], ("POST", "/api/v1/get_access_token", b""))
        self.assertEqual(login[3]["refresh_token"], KEY)
        self.assertNotIn("access_token", login[3])
        self.assertEqual(quotes[:2], ("POST", "/api/v1/real_time_quotation"))
        self.assertEqual(quotes[3]["access_token"], ACCESS)
        self.assertNotIn("refresh_token", quotes[3])
        self.assertNotIn(KEY.encode(), quotes[2])
        self.assertNotIn(ACCESS.encode(), quotes[2])
        self.assertEqual(json.loads(quotes[2])["codes"], "600000.SH,000001.SZ,510300.SH")

    def test_no_price_or_no_exchange_timestamp_never_used(self):
        tables = [dict(SH, table=dict(SH["table"], latest=[x]))
                  for x in [None, "NaN", False, 0, "inf", -1]]
        tables += [dict(SH, table=dict(SH["table"], tradeTime=v)) for v in
                   [None, "10:00", "27:05:22", "10:00:00.invalid", [93504, 94504]]]
        tables += [dict(SH, table={"latest":[13]}, time=["2025-01-01"]),
                   dict(SH, table=dict(SH["table"], tradeDate=20990101)),
                   dict(SH, table=dict(SH["table"], tradeDate="2025-02-29"))]
        self.wire.getresponse.side_effect = [response(GRANT), response(dict(QUOTES, tables=tables))]
        self.assertEqual(api.fetch(KEY,["sh600000"]), {})

    def test_no_network_for_offline_mode_unsafe_headers_or_unsupported_symbols(self):
        self.assertEqual(api.fetch(KEY, ["usAAPL", "sh000001", "sz399001"]), {})
        for key in ("", "one two", KEY+"\r\nX: bad", "x"*8193, None):
            self.assert_safe_error(key)
        with patch.dict(os.environ, PAPER_OFFLINE="1"):
            self.assert_safe_error()
        self.https.assert_not_called()

    def test_token_cache_is_scoped_and_disconnect_clears_it(self):
        self.wire.getresponse.side_effect = [response(x) for x in
            (GRANT, QUOTES, QUOTES, GRANT, QUOTES, GRANT, QUOTES)]
        for key in (KEY, KEY, "another-key"):
            self.assertIn("sh600000", api.fetch(key, ["sh600000"]))
        api.clear()
        self.assertIn("sh600000", api.fetch("another-key", ["sh600000"]))
        self.assertEqual(self.wire.request.call_count, 7)

    def test_expired_token_only_reacquired_once(self):
        self.wire.getresponse.side_effect = [response(GRANT), response({"errorcode":-1302}),
                                            response(GRANT), response({}, 401)]
        self.assert_safe_error()
        self.assertEqual(self.wire.request.call_count, 4)

    def test_errors_never_expose_response_body_and_redirects_not_followed(self):
        for invalid in (response(GRANT, 302), response({"errorcode":-1,"errmsg":KEY}),
                        response(b"not-json"), response(b"x"*(api._LIMIT+1)), OSError(ACCESS)):
            with self.subTest(error=type(invalid).__name__):
                self.wire.reset_mock()
                self.wire.getresponse.side_effect = [invalid]
                self.assert_safe_error()
                self.wire.request.assert_called_once()
                self.wire.close.assert_called_once()
        self.wire.getresponse.side_effect = [response(GRANT), response({"errorcode":-1,"errmsg":ACCESS})]
        self.assert_safe_error()

    def test_disconnect_during_login_does_not_restore_cached_token(self):
        def revoke():
            api.clear()
            return response(GRANT)
        self.wire.getresponse.side_effect = revoke
        self.assert_safe_error()
        self.wire.request.assert_called_once()
        self.assertIsNone(api._cached)
