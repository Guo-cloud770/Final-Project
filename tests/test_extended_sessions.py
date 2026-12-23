"""ET reference sessions for US stocks only. No price or network dependency."""
from datetime import date, datetime
import unittest
from unittest.mock import patch

import sessions


def at(stamp):
    return sessions.us_stock_session(datetime.fromisoformat(stamp))


class ExtendedStockSessionTests(unittest.TestCase):
    def test_chart_coordinates(self):
        regular = sessions.us_stock_segments(date(2026, 12, 21))
        self.assertEqual(regular, [
            dict(name="夜盘", start=0, end=480), dict(name="盘前", start=480, end=810),
            dict(name="常规", start=810, end=1200), dict(name="盘后", start=1200, end=1440)])
        half = sessions.us_stock_segments(date(2026, 12, 24))
        self.assertEqual(half, regular[:2] + [
            dict(name="常规", start=810, end=1020), dict(name="盘后", start=1020, end=1260)])
        for day in (date(2026, 12, 25), date(2026, 12, 26), date(2029, 2, 1)):
            self.assertEqual(sessions.us_stock_segments(day), [])

    def test_sunday_and_weekday_boundaries(self):
        q = at("2026-12-20T19:59:59-05:00")
        self.assertEqual((q["state"], q["phase"]), ("weekend", "closed"))
        self.assertEqual((q["lastSession"], q["nextOpen"]), ("2026-12-18", "2026-12-20 20:00"))
        for clock, phase in (("20T20:00", "overnight"), ("21T00:00", "overnight"),
                             ("21T03:59", "overnight"), ("21T04:00", "pre"),
                             ("21T09:29", "pre"), ("21T09:30", "regular"),
                             ("21T15:59", "regular"), ("21T16:00", "post"), ("21T19:59", "post")):
            with self.subTest(clock=clock):
                q = at("2026-12-" + clock + "-05:00")
                self.assertTrue(q["verified"])
                self.assertEqual((q["state"], q["phase"]), ("open", phase))
                self.assertEqual(q["lastSession"], q["date"])
                self.assertEqual(q["date"], "2026-12-21")
                self.assertEqual(q["nextOpen"], "2026-12-21 20:00")
        q = at("2026-12-21T20:00-05:00")
        self.assertEqual((q["date"], q["phase"]), ("2026-12-22", "overnight"))

    def test_holiday_eve_and_half_day(self):
        closed = at("2026-11-25T20:00-05:00")
        self.assertEqual((closed["phase"], closed["nextOpen"]), ("closed", "2026-11-26 20:00"))
        self.assertEqual(at("2026-11-26T19:59-05:00")["state"], "holiday")
        for clock, phase in (("26T20:00", "overnight"), ("27T12:59", "regular"),
                             ("27T13:00", "post"), ("27T16:59", "post"), ("27T17:00", "closed")):
            q = at("2026-11-" + clock + "-05:00")
            self.assertEqual((q["halfDay"], q["phase"]), (True, phase))
            self.assertEqual(q["regularClose"], "2026-11-27 13:00")
            self.assertEqual(q["close"], "2026-11-27 17:00")
            self.assertEqual(q["nextOpen"], "2026-11-29 20:00")
        self.assertEqual(at("2026-12-24T17:00-05:00")["nextOpen"], "2026-12-27 20:00")

    def test_long_weekend_and_year_change(self):
        for clock in ("16T20:00", "17T20:00", "18T20:00", "19T19:59"):
            q = at("2026-01-" + clock + "-05:00")
            self.assertEqual(q["phase"], "closed")
            self.assertEqual((q["lastSession"], q["nextOpen"]), ("2026-01-16", "2026-01-19 20:00"))
        q = at("2026-01-19T20:00-05:00")
        self.assertEqual((q["phase"], q["date"]), ("overnight", "2026-01-20"))
        self.assertEqual(at("2026-12-31T21:00-05:00")["nextOpen"], "2027-01-03 20:00")
        q = at("2028-12-31T20:00-05:00")
        self.assertFalse(q["verified"])
        self.assertEqual((q["state"], q["phase"], q["nextOpen"]), ("unknown", "closed", None))

    def test_eastern_dst_and_no_timezone_database(self):
        for zone in (sessions._ET, None):
            with patch.object(sessions, "_ET", zone):
                for now, day in (("2026-03-09T00:00:00+00:00", "2026-03-09"),
                                 ("2026-11-02T01:00:00+00:00", "2026-11-02")):
                    q = at(now)
                    self.assertEqual(q["local"][-8:], "20:00:00")
                    self.assertEqual((q["date"], q["phase"]), (day, "overnight"))
        with self.assertRaises(ValueError):
            sessions.us_stock_session(datetime(2026, 12, 20))

    def test_regular_sessions_unchanged(self):
        now = datetime.fromisoformat("2026-12-21T17:30:00-05:00")
        self.assertEqual(sessions.us_stock_session(now)["phase"], "post")
        for market in ("US", "USOPT"):
            self.assertEqual(sessions.status(market, now)["state"], "closed")
            self.assertEqual(sessions.equity_close(market, now.date()).hour, 16)
        self.assertEqual(sessions.status("USFUT", now)["state"], "break")
        self.assertEqual(sessions.status("INDEX", now)["state"], "unknown")


if __name__ == "__main__":
    unittest.main()
