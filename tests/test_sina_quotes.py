"""Offline fixtures for the single-stock Sina Finance REST adapter."""
from io import BytesIO
import json
import unittest
from unittest.mock import patch

import sina_quotes as sina


_KEY = "offline-fixture-key"
_CODE = "sh688001"
_ROW = dict(symbol=_CODE, hqMarket="cn", hqDate="2024-01-01", hqTime="15:00:00",
            price=50.2, preClose=49.8, stopStatus="00", uptime="2024-01-01 15:00:00",
            openPrice=50.0, high=50.5, low=49.9, volume=1234567, amount=62000000)


class Response(BytesIO):
    def __init__(self, *, code=0, status=200, raw=None, row=None):
        self.status = status
        if raw is None:
            raw = json.dumps(dict(code=code, data=_ROW if row is None else row, message="成功")).encode()
        super().__init__(raw)


class SinaQuoteTests(unittest.TestCase):
    def setUp(self):
        # No test ever sends a key or opens a connection to a remote service.
        self.https = self.enterContext(patch.object(sina, "HTTPSConnection"))
        self.client = self.https.return_value

    def test_rest_endpoint_and_normalization(self):
        self.client.getresponse.return_value = Response()
        self.assertEqual(sina.fetch(_KEY, [_CODE]), {
            _CODE: dict(price=50.2, prev=49.8, high=50.5, low=49.9, open=50.0,
                        asof="2024-01-01 15:00:00", volume=None, amount=62000000.0)})
        self.https.assert_called_once_with("mcp.finance.sina.com.cn", timeout=3)
        self.client.request.assert_called_once_with(
            "GET", "/api-call/globalStockQuoteRealtime?market=cn&symbol=sh688001",
            headers={"X-Auth-Token":_KEY, "Accept":"application/json"})
        self.client.close.assert_called_once()

    def test_exchange_stamp_and_explicit_share_unit(self):
        row = dict(_ROW, symbol="SZ000001", hqMarket="CN", price="12.00", preClose=None,
                   hqDate=20250103, hqTime=93102, uptime="2025-01-08 12:00:01", volumeUnit="股")
        self.client.getresponse.return_value = Response(row=row, code="0")
        q = sina.fetch(_KEY, ["sz000001"])["sz000001"]
        self.assertEqual(q["asof"], "2025-01-03 09:31:02")
        self.assertEqual(q["volume"], 1234567)
        self.assertEqual(q["price"], 12.0)
        self.assertIsNone(q["prev"])

    def test_invalid_fields_do_not_use_uptime(self):
        for fields in [
            {"symbol":"sz000001"}, {"hqMarket":"hk"}, {"hqMarket":None}, {"stopStatus":"01"},
            {"stopStatus":"halted"}, {"price":"NaN"}, {"price":True}, {"price":-1},
            {"hqDate":None}, {"hqTime":""}, {"hqTime":"15:00"}, {"hqDate":"2999-11-01"},
            {"hqDate":"2025-02-30"}, {"hqTime":"29:59:59"}
        ]:
            with self.subTest(fields=fields):
                self.client.getresponse.return_value = Response(row=dict(_ROW, **fields))
                with self.assertRaises(ValueError) as error:
                    sina.fetch(_KEY, [_CODE])
                self.assertIn(str(error.exception), sina.ERRORS)

    def test_no_redirect_retry_response_text_or_credentials(self):
        for response in [
            Response(status=307), Response(status=401), Response(status=429),
            OSError(_KEY), TimeoutError(), Response(code=403), Response(code="429"),
            Response(code="error", row={"message":_KEY}), Response(raw=_KEY.encode()),
            Response(raw=b"x" * (sina._LIMIT+1)), Response(row=[_ROW]),
        ]:
            self.client.reset_mock()
            self.client.getresponse.side_effect = [response]
            with self.assertRaises(ValueError) as caught:
                sina.fetch(_KEY, [_CODE])
            self.assertIn(str(caught.exception), sina.ERRORS)
            self.assertNotIn(_KEY, str(caught.exception))
            self.assertIsNone(caught.exception.__context__)
            self.client.request.assert_called_once()
            self.client.close.assert_called_once()

    def test_total_read_budget(self):
        self.client.getresponse.return_value = Response()
        with patch.object(sina, "monotonic", side_effect=(10, 15)):
            with self.assertRaisesRegex(ValueError, "连接失败"):
                sina.fetch(_KEY, [_CODE])
        self.client.request.assert_called_once()
        self.client.close.assert_called_once()

    def test_no_network_for_bad_input_or_multi_symbol_lists(self):
        for key in ("", "bad\r\nheader", "token with spaces"):
            with self.assertRaises(ValueError):
                sina.fetch(key, [_CODE])
        for codes in ([], ["sz399006"], ["hk00700"], ["sh600000&other=xx"], ["sh000001"],
                      [_CODE, "sz000001"]):
            self.assertEqual(sina.fetch(_KEY, codes), {})
        self.https.assert_not_called()
