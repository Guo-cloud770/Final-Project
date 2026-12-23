"""Regular sessions, holiday boundaries and DST without a running server or network."""

from collections import Counter
from datetime import datetime
import unittest
from unittest.mock import patch

import sessions


def at(market, stamp):
    return sessions.status(market, datetime.fromisoformat(stamp))


class CalendarTests(unittest.TestCase):
    def test_mainland_holiday_and_makeup_weekend(self):
        for m in ("CN", "CNOPT", "CNFUT"):
            q = at(m, "2026-02-17T12:00:00+08:00")
            self.assertEqual((q["state"], q["reason"]), ("holiday", "春节"))
            self.assertEqual(q["lastSession"], "2026-02-13")
            self.assertEqual(q["nextOpen"], "2026-02-24 09:30")
            self.assertEqual(at(m, "2026-02-28T10:00:00+08:00")["state"], "weekend")
        jan = at("CN", "2026-01-02T12:00:00+08:00")
        self.assertEqual(jan["lastSession"], "2025-12-31")
        self.assertEqual(jan["nextOpen"], "2026-01-05 09:30")
        self.assertEqual(at("CN", "2026-10-03T10:00:00+08:00")["reason"], "国庆节")

    def test_local_time_and_lunch_boundaries(self):
        for group, lunch, end in (("CN", "11:30", "15:00"), ("HK", "12:00", "16:00")):
            def check(clock):
                return at(group, f"2026-12-21T{clock}:00+08:00")
            self.assertEqual(check("09:29")["state"], "pre")
            self.assertEqual(check("09:29")["nextOpen"], "2026-12-21 09:30")
            self.assertEqual(check("09:29")["lastSession"], "2026-12-18")
            self.assertEqual(check("09:30")["state"], "open")
            self.assertEqual(check(lunch)["state"], "break")
            self.assertEqual(check(lunch)["nextOpen"], "2026-12-21 13:00")
            self.assertEqual(check("13:00")["state"], "open")
            self.assertEqual(check(end)["state"], "closed")
            self.assertEqual(check(end)["lastSession"], "2026-12-21")
        self.assertEqual(at("HK", "2026-12-20T23:00:00+00:00")["local"], "2026-12-21 07:00:00")
        self.assertEqual(at("US", "2026-12-20T23:00:00+00:00")["local"], "2026-12-20 18:00:00")

    def test_hong_kong_half_days_and_consecutive_holidays(self):
        q = at("HK", "2026-02-16T12:30:00+08:00")
        self.assertTrue(q["halfDay"])
        self.assertIn("农历除夕", q["reason"])
        self.assertEqual(q["state"], "closed")
        self.assertEqual(q["nextOpen"], "2026-02-20 09:30")
        self.assertEqual(at("HK", "2026-04-03T09:30:00+08:00")["nextOpen"], "2026-04-08 09:30")
        self.assertEqual(at("HK", "2026-12-31T12:00:00+08:00")["nextOpen"], "2027-01-04 09:30")
        self.assertEqual(at("HK", "2027-02-05T11:59:00+08:00")["close"], "2027-02-05 12:00")
        self.assertEqual(at("HK", "2027-02-05T12:30:00+08:00")["nextOpen"], "2027-02-10 09:30")

    def test_nyse_early_close_observed_holiday_and_options_note(self):
        for group in ("US", "USOPT"):
            self.assertEqual(at(group, "2026-07-03T14:00:00+00:00")["reason"], "独立日补休")
            q = at(group, "2026-11-27T17:59:59+00:00")
            self.assertTrue(q["halfDay"])
            self.assertEqual(q["state"], "open")
            self.assertEqual(q["close"], "2026-11-27 13:00")
            self.assertEqual(at(group, "2026-11-27T18:00:00+00:00")["state"], "closed")
            self.assertEqual(at(group, "2027-12-24T18:00:00+00:00")["state"], "holiday")
            self.assertEqual(at(group, "2027-12-31T18:00:00+00:00")["state"], "open")
        self.assertIn("部分期权", at("USOPT", "2026-12-21T15:00:00+00:00")["reason"])

    def test_dst_fallback_on_windows_without_iana_database(self):
        pairs = [
            ("2026-03-08T06:59:59+00:00", "2026-03-08 01:59:59"),
            ("2026-03-08T07:00:00+00:00", "2026-03-08 03:00:00"),
            ("2026-11-01T05:59:59+00:00", "2026-11-01 01:59:59"),
            ("2026-11-01T06:00:00+00:00", "2026-11-01 01:00:00"),
        ]
        with patch.object(sessions, "_ET", None):
            for source, target in pairs:
                self.assertEqual(at("US", source)["local"], target)
            self.assertEqual(at("US", "2026-06-17T21:30:00+08:00")["state"], "open")
            self.assertEqual(at("US", "2026-12-17T21:30:00+08:00")["state"], "pre")
        with self.assertRaises(ValueError):
            sessions.status("HK", datetime(2026, 1, 6))

    def test_next_fourteen_calendar_days(self):
        start = datetime.fromisoformat("2026-12-20T08:30:00+00:00")
        for market in ("US", "HK"):
            rows = sessions.upcoming(market, start)
            self.assertEqual(len(rows), 14)
            self.assertEqual(rows[0]["state"], "weekend")
            self.assertEqual(rows[4]["state"], "half")
            self.assertEqual(rows[5]["state"], "holiday")
            self.assertEqual(rows[5]["reason"], "圣诞节")
            self.assertEqual(rows[12]["reason"], "元旦")
            self.assertEqual(rows[-1]["date"], "2027-01-02")
        self.assertEqual(sessions.upcoming("US", start)[4]["hours"], "09:30–13:00")
        self.assertEqual(sessions.upcoming("HK", start)[4]["hours"], "09:30–12:00")
        self.assertEqual(sessions.upcoming("CN", start)[12]["state"], "unknown")
        self.assertIn("元旦", sessions.upcoming("CN", start)[12]["reason"])
        self.assertIsNone(at("CN", "2026-12-31T16:00:00+08:00")["nextOpen"])
        self.assertFalse(at("CN", "2027-01-01T09:00:00+08:00")["verified"])
        self.assertEqual(sessions.upcoming("INDEX", start), [])

    def test_globex_night_session_and_uncertain_product_hours(self):
        q = at("USFUT", "2026-12-20T16:00:00-05:00")
        self.assertEqual(q["state"], "weekend")
        self.assertEqual(q["lastSession"], "2026-12-18")
        self.assertEqual(q["nextOpen"], "2026-12-20 18:00")
        self.assertEqual(at("USFUT", "2026-12-20T18:00:00-05:00")["state"], "open")
        self.assertEqual(at("USFUT", "2026-12-21T17:12:00-05:00")["state"], "break")
        special = at("USFUT", "2026-12-24T12:00:00-05:00")
        self.assertFalse(special["verified"])
        self.assertEqual(special["state"], "unknown")
        self.assertIn("圣诞节", special["reason"])
        self.assertEqual(sessions.upcoming("USFUT"), [])

    def test_annual_counts_include_half_days(self):
        for market, year, total, half in (("CN", 2026, 242, 0), ("HK", 2026, 247, 3),
                                          ("HK", 2027, 248, 3), ("US", 2026, 251, 2),
                                          ("US", 2027, 251, 1)):
            start = datetime.fromisoformat(f"{year}-01-01T12:00:00+00:00")
            counts = Counter(d["state"] for d in sessions.upcoming(market, start, 365))
            self.assertEqual(counts["unknown"], 0)
            self.assertEqual(counts["half"], half)
            self.assertEqual(counts["open"] + half, total)


if __name__ == "__main__":
    unittest.main()
