"""Offline CME BTC/MBT trade dates, maintenance boundaries and freshness."""
from datetime import date, datetime
import unittest
from unittest.mock import patch

import freshness
import sessions


wall = datetime.fromisoformat


def quote(now, stamp=None, symbol="USFUT_BTC", **extra):
    current = wall(now).timestamp()
    ts = wall(stamp).timestamp() if stamp else current
    return freshness.annotate(dict(market="USFUT", symbol=symbol, epoch=ts, **extra), current)


class CryptoCalendarTests(unittest.TestCase):
    def test_start_end_and_weekend_trade_date(self):
        monday = date(2026, 12, 21)
        self.assertEqual(sessions.crypto_start(monday), wall("2026-12-18 17:02"))
        self.assertEqual(sessions.crypto_end(monday), wall("2026-12-21 17:00"))
        for instant in ("18 17:00", "18 17:02", "19 02:59", "19 05:00", "20 17:01", "21 16:59"):
            self.assertEqual(sessions.crypto_trade_day(wall("2026-12-"+instant)), monday)
        self.assertEqual(sessions.crypto_trade_day(wall("2026-12-18 16:59:59")), date(2026,12,18))
        self.assertEqual(sessions.crypto_trade_day(wall("2026-12-21 17:00")), date(2026,12,22))
        self.assertEqual(sessions.crypto_start(date(2026,12,22)), wall("2026-12-21 17:02"))

    def test_weekday_and_saturday_breaks(self):
        for weekday in (14,15,16,17,18):
            for stamp, opened in (("16:59:59",True),("17:00:00",False),("17:01:59",False),("17:02:00",True)):
                self.assertEqual(sessions.crypto_open(wall(f"2026-12-{weekday} {stamp}")), opened)
        for stamp, opened in (("02:59:59",True),("03:00:00",False),("04:59:59",False),("05:00:00",True),
                              ("17:00:00",True)):
            self.assertEqual(sessions.crypto_open(wall("2026-12-19 "+stamp)), opened)
        self.assertTrue(sessions.crypto_open(wall("2026-12-20 17:00")))
        pause = sessions.crypto_session(wall("2026-12-19T08:00:00+00:00"))
        self.assertEqual((pause["state"],pause["nextOpen"]), ("break","2026-12-19 05:00"))
        self.assertEqual(pause["lastSession"], "2026-12-21")
        pause = sessions.crypto_session(wall("2026-12-18T17:01-05:00"))
        self.assertEqual((pause["lastSession"],pause["nextOpen"]), ("2026-12-18","2026-12-18 17:02"))

    def test_holidays_are_not_blanket_market_closures(self):
        for instant, expected, start in [
            ("2026-09-05 18:00", "2026-09-08", "2026-09-04 17:02"),
            ("2026-11-26 12:00", "2026-11-27", "2026-11-25 17:02"),
            ("2026-12-25 15:30", "2026-12-28", "2026-12-24 17:02"),
            ("2027-01-02 10:00", "2027-01-04", "2026-12-31 17:02"),
        ]:
            day = sessions.crypto_trade_day(wall(instant))
            self.assertEqual(day.isoformat(), expected)
            self.assertEqual(sessions.crypto_start(day), wall(start))
            self.assertTrue(sessions.crypto_open(wall(instant)))
        self.assertIn("圣诞节",quote("2026-12-25T10:30:00-05:00")["session"]["reason"])

    def test_seven_day_launch_does_not_rewrite_prior_weekends(self):
        self.assertFalse(sessions.crypto_open(wall("2026-05-16 10:00")))
        self.assertTrue(sessions.crypto_open(wall("2026-05-29 17:02")))
        self.assertEqual(sessions.crypto_start(date(2026,6,1)),wall("2026-05-29 17:02"))
        self.assertEqual(sessions.crypto_start(date(2026,5,18)),wall("2026-05-17 18:00"))

    def test_both_symbols_without_changing_metals(self):
        stamp = "2026-12-19T13:00:00-05:00"
        for symbol in ("USFUT_BTC","USFUT_MBT"):
            q = quote(stamp, symbol=symbol)
            self.assertEqual(q["session"]["state"], "open")
            self.assertEqual(q["session"]["date"], "2026-12-21")
            self.assertEqual(q["session"], sessions.status(symbol,wall(stamp)))
            self.assertFalse(q["stale"])
            self.assertTrue(quote(stamp, symbol=symbol, snapshot=True)["stale"])
        metals = quote(stamp, symbol="USFUT_GC")
        self.assertEqual(metals["session"], sessions.status("USFUT",wall(stamp)))
        self.assertEqual(metals["session"]["state"], "weekend")

    def test_freshness_blocks_maintenance_ticks_and_wrong_trade_dates(self):
        self.assertTrue(quote("2026-12-21T17:00:00-05:00","2026-12-21T16:59:59-05:00")["stale"])
        self.assertTrue(quote("2026-12-21T17:02:00-05:00","2026-12-21T17:01:59-05:00")["stale"])
        self.assertTrue(quote("2026-12-19T05:00:00-05:00","2026-12-19T04:59:59-05:00")["stale"])
        self.assertFalse(quote("2026-12-21T17:02:00-05:00",tradeDay="2026-12-22")["stale"])
        self.assertTrue(quote("2026-12-21T17:02:00-05:00",tradeDay="2026-12-21")["stale"])
        self.assertTrue(quote("2026-12-20T17:02:00-05:00","2026-12-20T17:00:59-05:00")["stale"])
        self.assertTrue(quote("2029-01-10T12:00:00-05:00")["stale"])

    def test_dst_wall_clock_and_epoch(self):
        for zone in (sessions._ET,None):
            with patch.object(sessions,"_ET",zone):
                for utc, local in [("2026-07-10 21:01","2026-07-10 17:01:00"),
                                   ("2026-11-01 05:30","2026-11-01 01:30:00"),
                                   ("2026-11-01 06:30","2026-11-01 01:30:00"),
                                   ("2027-03-14 07:00","2027-03-14 03:00:00")]:
                    result = quote(utc+"+00:00")
                    self.assertEqual(result["session"]["local"],local)
                    self.assertEqual(result["stale"],local.endswith("17:01:00"))
        self.assertFalse(sessions.crypto_open(wall("2027-03-14 02:30:00")))
        repeated = dict(market="USFUT",symbol="USFUT_MBT",asof="2026-11-01 01:30:00")
        for hour in ("05","06"):
            self.assertTrue(freshness.annotate(repeated,wall(f"2026-11-01 {hour}:30+00:00").timestamp())["stale"])


if __name__ == "__main__":
    unittest.main()
