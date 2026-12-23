"""Projection tests for the shared desktop/web API. No live provider requests."""
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

import app
import freshness
import intraday
import market
import moves
import sessions


class BeijingDisplayTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(market, "OFFLINE", True))
        self.enterContext(patch.object(market, "_cache", {}))
        self.quote = dict(market="US", symbol="usAAPL", price=21, prev=20,
                          asof="2026-12-21 11:03:02", source="test")

    def test_quarter_hour_and_seasonal_offsets(self):
        for tz in (sessions._ET, None):
            with patch.object(sessions, "_ET", tz):
                for raw, expected in [
                    ("2026-03-06 16:00", "2026-03-07 05:00"),
                    ("2026-03-09 16:00", "2026-03-10 04:00"),
                    ("2026-10-30 16:15:02", "2026-10-31 04:15:02"),
                    ("2026-11-02 16:15:02", "2026-11-03 05:15:02"),
                    ("2026-12-31 16:00", "2027-01-01 05:00"),
                ]:
                    self.assertEqual(freshness.beijing_stamp(raw), expected)
                for utc, expected in [("05:30","13:30"), ("06:30","14:30")]:
                    instant = datetime.fromisoformat("2026-11-01 "+utc+"+00:00")
                    session = sessions.us_stock_session(instant)
                    self.assertEqual(freshness.beijing_session(session)["local"][11:16],expected)
                self.assertEqual(freshness.beijing_stamp("2026-11-01 01:30"), "")
                self.assertEqual(freshness.beijing_stamp("2026-03-08 02:15"), "")

    def test_four_segments_closed_day_and_future_tail(self):
        for day, start, bell, regular, end in [
            ("2026-12-21","09:00","22:30","05:00","09:00"),
            ("2026-07-06","08:00","21:30","04:00","08:00"),
            ("2026-11-27","09:00","22:30","02:00","06:00"),
        ]:
            local = datetime.fromisoformat(day+" "+bell+"+08:00")
            rows = [dict(time=day+" 09:30", close=15),dict(time=day+" 09:31",close=16)]
            raw, axis = intraday.chart(dict(market="US"),rows,local,active_day=True)
            bars, bj = intraday.beijing_chart(self.quote, raw, axis)
            self.assertEqual([b["time"] for b in bars], [day+" "+bell])
            self.assertEqual(bars[0]["exchangeTime"],rows[0]["time"])
            self.assertEqual(bj["start"],day+" "+start)
            self.assertEqual(bj["end"][11:],end)
            self.assertEqual(bj["offsets"],[810])
            self.assertEqual(bj["segments"],axis["segments"])
            self.assertEqual(dict(bj["ticks"])[bj["segments"][2]["end"]],regular)
            self.assertEqual(bj["ticks"][-1][1],"次日"+end)
            self.assertIn("次日00:00",dict(bj["ticks"]).values())
            self.assertEqual(raw,rows[:1])
            self.assertEqual(axis["ticks"][0][1],"20:00")
            empty, clock = intraday.chart(dict(market="US"),[],local,active_day=True)
            self.assertEqual(intraday.beijing_chart(self.quote, empty, clock)[1]["ticks"],bj["ticks"])

    def test_holiday_calendar_and_post_dst_next_open(self):
        half = datetime.fromisoformat("2026-11-27T15:30:00-05:00")
        day = sessions.upcoming("US",half,1)[0]
        self.assertEqual(freshness.beijing_hours(day), "22:30–次日02:00")
        session = freshness.beijing_session(sessions.us_stock_session(half))
        self.assertEqual(session["date"], "2026-11-27")
        self.assertEqual(session["regularClose"], "2026-11-28 02:00")
        self.assertIn("次日06:00",session["reason"])
        self.assertNotIn("17:00",session["reason"])
        status = sessions.status("US",datetime.fromisoformat("2026-03-06T17:00-05:00"))
        self.assertEqual(freshness.beijing_session(status)["nextOpen"],"2026-03-09 21:30")
        self.assertEqual(status["nextOpen"],"2026-03-09 09:30")

    def test_raw_quotes_tape_and_studies_are_not_modified(self):
        quote = self.quote
        tape = [dict(time=t,asof="2026-12-21 "+t) for t in ("11:00:01","10:59:58")]
        raw = dict(quote=quote,bars=[dict(time="2026-12-21",close=21)],ticks=tape)
        with patch.object(market,"detail",return_value=raw):
            data = app.ui_detail("usAAPL","day")
        self.assertEqual(data["quote"]["asof"],quote["asof"])
        self.assertEqual(data["quote"]["beijingAsOf"],"2026-12-22 00:03:02")
        self.assertEqual(data["bars"][0]["time"],"2026-12-21")
        self.assertEqual([r["time"] for r in data["ticks"]],["2026-12-22 00:00:01","2026-12-21 23:59:58"])
        self.assertEqual(tape[0]["time"],"11:00:01")
        self.assertNotIn("beijingAsOf",quote)
        at = datetime.fromisoformat("2026-12-21 10:58")
        minutes = [dict(time=str(at+timedelta(minutes=i)),volume=5,close=100+i) for i in range(6)]
        report = moves.stock_moves(quote,minutes,[])
        self.assertEqual(report["asof"],"2026-12-22 00:03:02")
        self.assertIn("12-21 23:58 至 12-22 00:03",report["items"][0]["text"])
        self.assertEqual(report["items"][0]["time"],"12-22 00:03")

    def test_overview_and_feed_coverage(self):
        d = app.ui_overview("US")
        for group in ("gainers","losers","indices","sectors"):
            self.assertTrue(d[group])
            for q in d[group]:
                self.assertEqual(q["beijingAsOf"],freshness.beijing_stamp(q["asof"]))
        self.assertEqual(d["moves"]["asof"],d["beijingAsOf"])
        for sym in ("usAAPL","idxSPX","USFUT_BTC","USFUT_GC","USOPT_AAPL_270115C00335000"):
            data = app.ui_detail(sym,"time")
            self.assertEqual(data["timeAxis"]["zone"],"北京时间")
            self.assertNotIn("美东",data["source"])
            self.assertEqual(data["asof"],data["bars"][-1]["time"])
            self.assertEqual(data["quote"]["beijingAsOf"],data["moves"]["asof"])
            self.assertEqual(data["bars"][-1]["time"][:16],
                             freshness.beijing_stamp(data["bars"][-1]["exchangeTime"])[:16])
        for sym in ("sh600519","hk00700"):
            q = app.ui_detail(sym,"time")["quote"]
            self.assertNotIn("beijingAsOf",q)
