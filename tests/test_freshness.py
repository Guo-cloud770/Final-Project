"""Boundary checks for wall-clock age and traded-volume matching."""
from datetime import datetime, timezone
import sqlite3
import unittest

import engine
from freshness import annotate


def timestamp(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp()


class Freshness(unittest.TestCase):
    def test_holiday_and_weekend_block_even_fresh_timestamps(self):
        for market, symbol, stamp, state, reason in (
            ("CN", "sh600000", "2026-10-01T02:00:00", "holiday", "国庆节"),
            ("INDEX", "idxSPX", "2026-12-25T15:00:00", "holiday", "圣诞节"),
            ("HK", "hk00700", "2026-12-20T02:00:00", "weekend", "周末"),
        ):
            t = timestamp(stamp)
            q = annotate(dict(market=market, symbol=symbol, epoch=t), t)
            self.assertEqual(q["ageSeconds"], 0)
            self.assertEqual(q["session"]["state"], state)
            self.assertIn(reason, q["session"]["reason"])
            self.assertTrue(q["stale"])
        self.assertIsNone(annotate(dict(market="INDEX", symbol="idxN225"), t)["session"])

    def test_inclusive_age(self):
        q = dict(market="CN", asof="2026-06-18 13:01:00")
        t = timestamp("2026-06-18T05:01:00")
        self.assertTrue(annotate(q, t-1)["stale"])
        self.assertFalse(annotate(q, t+60)["stale"])
        self.assertTrue(annotate(q, t+60.001)["stale"])
        for flag in ("snapshot", "simulated"):
            self.assertTrue(annotate({**q,flag:True},t)["stale"])
        self.assertTrue(annotate({"asof":"missing"},t)["stale"])

    def test_us_eastern_and_epoch(self):
        for day, hour in [("2026-07-15", "14"), ("2026-12-15", "15")]:
            t = timestamp(day+"T"+hour+":30:00")
            for market in ("US","USOPT","USFUT"):
                self.assertEqual(annotate(dict(market=market, asof=day+" 10:30:00"),t)["ageSeconds"],0)
                self.assertTrue(annotate(dict(market=market, epoch=t),t+61)["stale"])

    def test_delayed_public_print_cannot_fill(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        engine.init(db)
        engine.setup(db,1)
        def feed(t, volume, age):
            stamp = "2026-06-18 13:00:"+t
            q = dict(market="HK", symbol="hk00001", name="测试",code="00001", price=25,
                     asof=stamp, volume=volume, simulated=False)
            return {"hk00001":annotate(q, timestamp("2026-06-18T05:00:"+t)+age)}
        order = dict(action="order",side="buy",qty=50,symbol="hk00001")
        engine.action(db,1,order,feed("01",100,0))
        self.assertFalse(engine.state(db,1,feed("04",150,61))["positions"])
        self.assertEqual(engine.state(db,1,feed("07",200,3))["positions"][0]["qty"],50)


if __name__=="__main__":
    unittest.main()
