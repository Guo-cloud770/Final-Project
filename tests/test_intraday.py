"""Session positioning and source checks without making live data requests."""
from datetime import datetime
import json
import unittest
from unittest.mock import patch

import freshness
import intraday
import market


def bars_for(day, *hours):
    return [dict(time=f"{day} {hhmm}", close=10+i, volume=10) for i,hhmm in enumerate(hours)]


class TradingClock(unittest.TestCase):
    def test_only_published_minutes_and_actual_tick(self):
        now = datetime.fromisoformat("2026-12-21T10:14:30+08:00")
        quote = dict(market="CN",symbol="sh600519",asof="2026-12-21 10:14:19",price=11.1)
        bars = bars_for("2026-12-21", "09:30","10:14","10:15","11:30","14:32")
        plotted,axis = intraday.chart(quote,bars,now)
        self.assertEqual(axis["minutes"],240)
        self.assertEqual(axis["ticks"][2],[120,"11:30/13:00"])
        self.assertEqual(axis["offsets"][:2],[0,44])
        self.assertAlmostEqual(axis["offsets"][-1],44+19/60)
        self.assertEqual(len(plotted),3)
        self.assertEqual(plotted[-1]["close"],quote["price"])
        self.assertIsNone(plotted[-1]["volume"])
        self.assertEqual(len(bars),5)
        self.assertNotIn("quoteOnly",bars[1])

    def test_no_lunch_or_late_session_fill(self):
        q = dict(market="INDEX",symbol="sh000001",price=15,asof="2026-12-21 16:12:01")
        bars = bars_for("2026-12-21","09:30","11:30","12:00","13:00","13:01","15:00","15:30")
        for time, expected in [("12:13",[0,120]),("13:10",[0,120,120,121]),
                               ("16:20",[0,120,120,121,240])]:
            _,axis=intraday.chart(q,bars,datetime.fromisoformat(f"2026-12-21T{time}:00+08:00"))
            self.assertEqual(axis["offsets"],expected)

    def test_holidays_and_opening_auction_do_not_override_last_session(self):
        bars=bars_for("2026-12-18","09:30","14:30","15:00")
        now=datetime.fromisoformat("2026-12-21T09:28:00+08:00")
        for stamp in ("2026-12-19 10:44:00","2026-12-21 09:25:00"):
            q=dict(market="CN",symbol="sh600519",price=13,asof=stamp)
            self.assertEqual(intraday.chart(q,bars,now)[0],bars)

    def test_partial_sessions_and_contracts(self):
        now=datetime.fromisoformat("2026-12-26T22:30:00+00:00")
        for market_id,symbol,date,duration in [
            ("INDEX","idxHSI","2026-12-21",330), ("INDEX","idxSPX","2026-12-21",390),
            ("HK","hk00700","2026-12-24",150), ("INDEX","idxIXIC","2026-12-24",210),
            ("USOPT","USOPT_SPY_270115C00700000","2026-12-24",225),
            ("CNOPT","CNOPT_10013010","2026-12-21",240),
            ("CNFUT","CNFUT_IF2701","2026-12-21",240)]:
            with self.subTest(market=market_id,date=date):
                bars=bars_for(date,"09:35","10:00")
                _,axis=intraday.chart(dict(market=market_id,symbol=symbol),bars,now)
                self.assertEqual(axis["minutes"],duration)
                self.assertEqual(axis["offsets"],[5,30])
                self.assertEqual(axis["ticks"][-1][0],duration)

    def test_overnight_break_and_sparse_data(self):
        bars=bars_for("2026-12-17","18:00","23:59")+bars_for("2026-12-18","00:02","13:30")
        now=datetime.fromisoformat("2026-12-18T14:00:00-05:00")
        _,axis=intraday.chart(dict(market="USFUT",symbol="USFUT_ES"),bars,now)
        self.assertEqual(axis["minutes"],1380)
        self.assertEqual(axis["offsets"],[0,359,362,1170])

    def test_anchor_home_preview_to_trading_day(self):
        q=dict(market="INDEX",symbol="sh000001",asof="2026-12-18 10:30:00")
        prices,positions=market._spark_samples(q,bars_for("2026-12-18","09:30","10:30"))
        self.assertEqual(prices,[10,11])
        self.assertEqual(positions,[0,.25])

    def test_delayed_quote_notice_only_during_session(self):
        now=datetime.fromisoformat("2026-12-21T10:30:00+08:00").timestamp()
        q=dict(market="HK",symbol="hk00700",asof="2026-12-21 10:15:00")
        self.assertIn("15 分钟", freshness.annotate(q,now)["lagLabel"])
        self.assertFalse(freshness.annotate(q,now-840)["lagLabel"])
        self.assertFalse(freshness.annotate(q,now+6*3600)["lagLabel"])


class PublicMinuteData(unittest.TestCase):
    def test_validate_callback_date_minute_volume_and_average(self):
        data = dict(date="20261221",marketType="HS_stock_sz",
                    data="0930,11.73,12560484,11.730,1070800;0931,11.74,30715871,11.726,2619900")
        raw = "quotebridge_v6_time_hs_000001_last("+json.dumps({"hs_000001":data})+")"
        with patch.object(market,"_read",return_value=raw):
            bars=market._ths_minutes("sz000001","2026-12-21")
            self.assertEqual(bars[-1]["volume"],2619900)
            self.assertEqual(bars[-1]["reportedMean"],11.726)
            self.assertEqual(market._ths_minutes("sz000001","2026-12-18"),[])
            self.assertEqual(market._ths_minutes("sh600519","2026-12-21"),[])
        with patch.object(market,"_read",return_value=raw+";unexpected()"):
            self.assertEqual(market._ths_minutes("sz000001","2026-12-21"),[])

    def test_never_choose_older_or_future_minutes(self):
        today="2026-12-21"
        primary=bars_for(today,"09:30","10:00")
        q={"asof":today+" 10:00:47"}
        for candidate,expect in [(primary,True),(bars_for(today,"09:30","09:59"),False),
                                 (bars_for(today,"09:30","10:01"),False),([],False)]:
            self.assertEqual(market._select_minutes(q,primary,candidate,q["asof"][:16])[1],expect)
