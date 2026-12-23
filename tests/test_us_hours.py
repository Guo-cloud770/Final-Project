"""US stock clock, extended-session feeds and paper fill eligibility."""
from datetime import datetime
import json
import unittest
from unittest.mock import patch

import freshness
import intraday
import sessions
import us_hours


def et(wall):
    return datetime.fromisoformat(wall + "-05:00")


def bar(wall, price=10):
    return dict(time=wall, close=price)


class ExtendedChartTests(unittest.TestCase):
    q = dict(market="US", symbol="usAAPL", price=9, asof="2026-12-18 16:00:02")

    def test_four_parts_across_midnight_and_no_future_prices(self):
        rows = [bar("2026-12-20 19:59"), bar("2026-12-20 20:00"),
                bar("2026-12-20 23:59"), bar("2026-12-21 00:00"),
                bar("2026-12-21 04:00"), bar("2026-12-21 09:30"),
                bar("2026-12-21 16:00"), bar("2026-12-21 19:01")]
        now = et("2026-12-21 19:00")
        actual, axis = intraday.chart(self.q, rows[::-1], now, active_day=True)
        self.assertEqual(actual, rows[1:-1])
        self.assertEqual(axis["offsets"], [0,239,240,480,810,1200])
        self.assertEqual([x["name"] for x in axis["segments"]], ["夜盘","盘前","常规","盘后"])
        self.assertEqual(axis["minutes"], 1440)
        self.assertEqual(axis["maxGap"], 2)

    def test_new_session_no_stale_point_or_false_line(self):
        rows = [bar("2026-12-18 19:59"),bar("2026-12-21 04:00")]
        actual, axis = intraday.chart(self.q, rows, et("2026-12-20 20:03"), active_day=True)
        self.assertEqual(axis["date"], "2026-12-21")
        self.assertEqual((actual,axis["offsets"]), ([],[]))
        actual, axis = intraday.chart(self.q, rows, et("2026-12-19 20:03"), active_day=True)
        self.assertEqual((actual,axis["offsets"]), (rows[:1],[1439]))

    def test_half_day_discards_prints_after_close(self):
        rows = [bar("2026-12-24 "+t) for t in ("12:59","13:01","16:59","17:10")]
        actual, axis = intraday.chart(self.q, rows, et("2026-12-24 18:00"), active_day=True)
        self.assertEqual(actual,rows[:-1])
        self.assertEqual(axis["minutes"],1260)

    def test_public_minutes_timezone_and_unknown_volume(self):
        data = dict(meta=dict(symbol="AAPL", currency="USD", exchangeTimezoneName="America/New_York"),
                    timestamp=[et("2026-12-18 "+t).timestamp() for t in ("04:00","16:01","16:01:27")],
                    indicators={"quote":[dict(close=[8,9,10],volume=[0,0,0])]})
        def read(url,timeout):
            self.assertIn("includePrePost=true",url)
            return json.dumps(dict(chart=dict(result=[data])))
        result=us_hours.public_minutes("usAAPL", read)
        self.assertEqual([b["time"] for b in result],["2026-12-18 04:00","2026-12-18 16:01:27"])
        self.assertIsNone(result[-1]["volume"])
        self.assertEqual(us_hours.public_minutes("usNVDA", read),[])

    def test_fresh_price_alone_cannot_fill_an_extended_order(self):
        now = et("2026-12-21 04:00:10").timestamp()
        q = dict(self.q, asof="2026-12-21 04:00:04", volume=800)
        self.assertTrue(freshness.annotate(q, now)["stale"])
        q.update(extendedPrint=True,tradeDay="2026-12-21",volumeScope="sip:pre")
        self.assertFalse(freshness.annotate(q,now)["stale"])
        self.assertTrue(freshness.annotate(q,now+55)["stale"])
        self.assertTrue(freshness.annotate(dict(q,asof="2026-12-21 03:59:59"),now)["stale"])

    @patch.object(us_hours,"_tape",{})
    @patch.object(us_hours,"enabled",return_value=True)
    @patch.object(us_hours,"_data")
    def test_overnight_size_is_counted_once(self, feed, _enabled):
        session=sessions.us_stock_session(et("2026-01-06 00:01"))
        def latest(t, size):
            feed.return_value={"trades":{"AAPL":{"p":8,"s":size,"t":et(t).isoformat()}}}
            return us_hours.latest(["usAAPL"],session)
        first=latest("2026-01-05 23:59",30)["usAAPL"]
        self.assertEqual(feed.call_args.args, ("trades/latest","boats"))
        self.assertEqual(latest("2026-01-05 23:59",30)["usAAPL"]["volume"],30)
        second=latest("2026-01-06 00:00",25)["usAAPL"]
        self.assertEqual(second["volume"],55)
        self.assertEqual(first["volumeScope"],second["volumeScope"])
        self.assertEqual(latest("2026-01-06 00:01",0),{})
        self.assertEqual(latest("2026-01-06 04:00",20),{})
        self.assertEqual(latest("2026-01-05 23:58",20),{})
