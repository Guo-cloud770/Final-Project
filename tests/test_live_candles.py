"""Price cursor and chart projection at exchange day, week and month boundaries."""
from copy import deepcopy
from datetime import datetime
import unittest
from unittest.mock import patch

import app
import freshness


class LiveCandles(unittest.TestCase):
    def view(self, period="week", date="2026-12-21", stamp="2026-12-21 10:03:05",
             now="2026-12-21T10:03:30+08:00", source="feed", **fields):
        q = dict(market="CN", symbol="sh600519", price=12, asof=stamp, source="feed")
        q.update(fields)
        data = dict(quote=q, source=source, asof=date, bars=[
            dict(time="2026-10-14", open=8, high=10, low=7, close=9, volume=2000),
            dict(time=date, open=9, high=11, low=8, close=10, volume=1234)])
        original = deepcopy(data)
        with patch.object(app.market, "detail", return_value=data), \
             patch.object(freshness.time, "time", return_value=datetime.fromisoformat(now).timestamp()):
            view = app.ui_detail(q["symbol"], period)
            self.assertEqual(app.ui_quote(q), view["quote"])
        self.assertEqual(data, original)
        self.assertEqual(view["bars"][0], original["bars"][0])
        return view

    def test_live_price_reaches_only_final_bar(self):
        for period in ("day", "week", "month"):
            with self.subTest(period=period):
                result = self.view(period)
                self.assertEqual(result["quote"]["livePeriods"], ["day", "week", "month"])
                self.assertEqual(result["bars"][-1], dict(
                    time="2026-12-21", open=9, high=12, low=8, close=12, volume=1234,
                    forming=True, quoteAsOf="2026-12-21 10:03:05"))
        newer = self.view("month", date="2026-12-18", price=7)
        self.assertEqual(newer["asof"], "2026-12-21")
        self.assertEqual(newer["bars"][-1]["low"], 7)

    def test_no_overlay_for_finished_candle_or_unreliable_price(self):
        for args in [dict(date="2026-12-18"), dict(period="month", date="2026-11-30"),
                     dict(date="2026-12-22"), dict(period="day", date="2026-12-18"),
                     dict(stamp="2026-12-21 09:35:00"), dict(stamp="2026-12-21 11:03:00"),
                     dict(stamp="2026-12-14 15:00:00"), dict(snapshot=True),
                     dict(price=None), dict(price=0), dict(simulated=True),
                     dict(tradeDay="2026-12-19"), dict(source="历史快照")]:
            with self.subTest(args=args):
                bar = self.view(**args)["bars"][-1]
                self.assertEqual(bar["close"], 10)
                self.assertNotIn("forming", bar)

    def test_regular_close_in_middle_of_week(self):
        args = dict(stamp="2026-12-21 15:00:00", now="2026-12-21T15:00:00+08:00")
        self.assertEqual(self.view("day", **args)["bars"][-1]["close"], 10)
        self.assertEqual(self.view("week", **args)["quote"]["livePeriods"], ["week", "month"])

    def test_holiday_shortens_both_periods(self):
        for period in ("week", "month"):
            view = self.view(period, "2026-04-30", "2026-04-30 15:00:00", "2026-04-30T15:02:00+08:00")
            self.assertEqual(view["quote"]["livePeriods"], [])
            self.assertEqual(view["bars"][-1]["close"], 10)

    def test_half_day_closes_week_but_not_month(self):
        args = dict(date="2026-11-27", stamp="2026-11-27 13:03:05", now="2026-11-28T02:03:30+08:00",
                    symbol="usAAPL", market="US")
        self.assertEqual(self.view(**args)["quote"]["livePeriods"], ["month"])
        self.assertEqual(self.view("week", **args)["bars"][-1]["close"], 10)
        self.assertEqual(self.view("month", **args)["bars"][-1]["close"], 12)

    def test_exchange_date_survives_beijing_midnight_and_overnight(self):
        for market, symbol, stamp, now in [
            ("US", "usAAPL", "2026-12-21 12:30:01", "2026-12-22T01:30:05+08:00"),
            ("US", "usAAPL", "2026-12-20 21:00:01", "2026-12-21T10:00:05+08:00"),
            ("USFUT", "USFUT_GC", "2026-12-20 18:30:01", "2026-12-21T07:30:05+08:00"),
            ("USFUT", "USFUT_BTC", "2026-12-19 18:30:01", "2026-12-20T07:30:05+08:00")]:
            with self.subTest(symbol=symbol, stamp=stamp):
                result = self.view("day", stamp=stamp, now=now, market=market, symbol=symbol)
                self.assertEqual(result["quote"]["candleDay"], "2026-12-21")
                self.assertEqual(result["bars"][-1]["close"], 12)
