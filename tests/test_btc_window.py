"""Same-contract minute recovery for BTC/MBT. Every transport is mocked."""
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

import us_derivatives as us


NOW = datetime.fromisoformat("2026-12-23T12:52:16+08:00")


def response(*offsets, price=42000):
    """Minutes before NOW, in the order returned by the chart API."""
    stamps = [int((NOW - timedelta(minutes=n, seconds=16)).timestamp()) for n in offsets]
    candles = {k: [price+i for i in range(len(stamps))] for k in ("open", "high", "low", "close")}
    candles["volume"] = [10+i for i in range(len(stamps))]
    return dict(meta=dict(regularMarketTime=stamps[-1]+4, previousClose=40000,
                          regularMarketPrice=candles["close"][-1], regularMarketVolume=100),
                timestamp=stamps, indicators={"quote": [candles]})


class CryptoWindowTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(us, _CACHE={}, _ACTIVE={}))
        self.enterContext(patch.object(us, "_saved", return_value={}))
        self.enterContext(patch.object(us.sessions, "market_time", return_value=NOW))
        self.read = self.enterContext(patch.object(us, "_read"))

    def test_nonempty_previous_day_uses_same_contract_minute_history(self):
        for symbol in ("USFUT_BTC", "USFUT_MBT"):
            with self.subTest(symbol=symbol):
                self.read.reset_mock()
                self.read.side_effect = [response(1500, 1499), response(353, 352, 20, 10, -1)]
                bars = us.history(symbol, "time")
                self.assertEqual([call.args for call in self.read.call_args_list],
                                 [(symbol, "quote", 6.0), (symbol, "minute", 8.0)])
                # Beijing 07:00 is 18:00 on the previous Eastern calendar date.
                self.assertEqual([b["time"] for b in bars],
                                 ["2026-12-22 18:00", "2026-12-22 23:32", "2026-12-22 23:42"])
                self.assertFalse(bars[0]["snapshot"])
                self.assertEqual(us.history(symbol, "time"), bars)
                self.assertEqual(self.read.call_count, 2)

    def test_missing_quote_volume_preserves_minute_history_only(self):
        raw = response(12, 11, 10)
        raw["meta"].pop("regularMarketVolume")
        raw["indicators"]["quote"][0]["high"].pop()
        raw["indicators"]["quote"][0].pop("volume")
        self.read.return_value = raw
        symbol = "USFUT_MBT"
        self.assertEqual(us.quotes([symbol]), {})
        bars = us.history(symbol, "time")
        self.assertEqual([b["close"] for b in bars], [42000, 42001])
        self.assertTrue(all(b["volume"] is None for b in bars))
        self.assertFalse(bars[0]["snapshot"])
        self.assertEqual(us.quotes([symbol]), {})
        self.read.assert_called_once_with(symbol, "quote", 6.0)

    def test_timed_out_short_request_recovers_from_seven_day_feed(self):
        self.read.side_effect = [TimeoutError(), response(16, 15, 14)]
        symbol = "USFUT_BTC"
        bars = us.history(symbol, "time")
        self.assertEqual(len(bars), 3)
        self.assertEqual([call.args[1] for call in self.read.call_args_list], ["quote", "minute"])
        self.assertEqual(us.quotes([symbol]), {})

    def test_older_window_fills_gap_without_duplicate_volume_or_newer_tail_loss(self):
        self.read.side_effect = [response(60, 50, price=41000), response(50, 40, 30, 10)]
        bars = us.history("USFUT_MBT", "time")
        self.assertEqual([b["close"] for b in bars], [41000, 42000, 42001, 42002, 42003])
        self.assertEqual([b["volume"] for b in bars], [10, 10, 11, 12, 13])
        self.assertEqual(len({b["epoch"] for b in bars}), len(bars))

    def test_lagging_response_does_not_roll_back_minutes_or_quote(self):
        symbol = "USFUT_BTC"
        self.read.side_effect = [response(12, 11, 10), response(1500, 1499)]
        before = us.history(symbol, "time")
        time = us.quotes([symbol])[symbol]["asof"]
        us._refresh(symbol, "quote")
        self.assertEqual(us.history(symbol, "time"), before)
        after = us.quotes([symbol])[symbol]
        self.assertEqual(after["asof"], time)
        self.assertTrue(after["snapshot"])
        self.assertEqual(self.read.call_count, 2)

    def test_single_current_tick_kept_when_backup_has_earlier_points(self):
        self.read.side_effect = [response(5), response(20, 15, 10)]
        bars = us.history("USFUT_BTC", "time")
        self.assertEqual([b["time"][-5:] for b in bars], ["23:32", "23:37", "23:42", "23:47"])

    def test_future_outlier_cannot_block_recovery(self):
        symbol = "USFUT_MBT"
        self.read.side_effect = [response(12, 11, -600), response(11, 10)]
        us._refresh(symbol, "quote")
        us._refresh(symbol, "quote")
        bars = us.history(symbol, "time")
        self.assertEqual([b["time"][-5:] for b in bars], ["23:40", "23:41", "23:42"])
        self.assertEqual(us.quotes([symbol])[symbol]["asof"], "2026-12-22 23:42:04")
        self.assertEqual(self.read.call_count, 2)

    def test_no_previous_day_or_future_substitution_if_both_responses_unusable(self):
        self.read.side_effect = [response(1500, 1499), response(1450, -1, -2)]
        self.assertEqual(us.history("USFUT_BTC", "time"), [])
        self.assertEqual(self.read.call_count, 2)
