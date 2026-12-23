import json
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import close_samples as cs


def stocks(day, time="16:00:01", n=120, offset=0, amount="100.11", volume=300):
    return {f"sym{i}": dict(asof=f"{day} {time}", volume=volume, amount=amount)
            for i in range(offset, offset+n)}


class CloseSampleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.clock = self.enterContext(patch.object(cs, "_now", return_value=
                                       datetime.fromisoformat("2028-01-01T10:00:00+00:00")))

    def compare(self, data, prior=None, group="US"):
        stamp = max(q["asof"] for q in data.values())
        return cs.compare(self.root, group, data, stamp, prior)

    def test_identical_subset_previous_weekend_and_rounded_amounts(self):
        prev = stocks("2026-12-18")
        for q in prev.values():
            q["snapshot"] = True
        seed = Mock(return_value=prev)
        current = stocks("2026-12-21", offset=12, amount="80.08", volume=450)
        metrics = self.compare(current, seed)
        self.assertEqual(metrics["sampleCount"], 108)
        self.assertEqual(metrics["amountDelta"], -2163.24)
        self.assertEqual(metrics["amountPct"], -20.01)
        self.assertEqual(metrics["volumeDelta"], 16200)
        self.assertEqual(metrics["volumePct"], 50)
        self.assertEqual(metrics["prevAsOf"], "2026-12-18 16:00:01")
        self.assertFalse(metrics["intraday"])
        self.assertEqual(self.compare(current, seed), metrics)
        seed.assert_called_once()

    def test_missing_day_no_backfill_or_stale_jump(self):
        self.assertIsNone(self.compare(stocks("2026-12-17")))
        missing = Mock(return_value=stocks("2026-12-18"))
        self.assertIsNone(self.compare(stocks("2026-12-21"), missing))
        missing.assert_not_called()
        self.assertIsNotNone(self.compare(stocks("2026-12-22")))
        cache = json.loads((self.root / "close_US.json").read_text())
        self.assertEqual(set(cache), {"2026-12-21", "2026-12-22"})
        self.assertIsNone(self.compare(stocks("2026-12-18")))

    def test_hk_regular_and_half_day_closing_auction(self):
        prior = Mock(return_value=stocks("2026-12-23", "16:08:59"))
        current = stocks("2026-12-24", "12:08:45")
        self.clock.return_value = datetime.fromisoformat("2026-12-24T12:09:00+08:00")
        self.assertIsNone(self.compare(current, prior, "HK"))
        prior.assert_not_called()
        self.clock.return_value = datetime.fromisoformat("2026-12-24T12:10:00+08:00")
        self.assertIsNone(self.compare(stocks("2026-12-24", "12:07:59"), prior, "HK"))
        self.assertEqual(self.compare(current, prior, "HK")["sampleCount"], 120)
        self.clock.return_value = datetime.fromisoformat("2026-12-28T16:15:00+08:00")
        pair = self.compare(stocks("2026-12-28", "16:09:00"), prior, "HK")
        self.assertEqual(pair["prevDate"], "2026-12-24")
        prior.assert_called_once()

    def test_nyse_half_day_holiday_and_weekend(self):
        prior = Mock(return_value=stocks("2026-11-25"))
        for row in (stocks("2026-11-26"), stocks("2026-11-27", "12:59:59"),
                    stocks("2026-11-28"), stocks("2026-11-25", "15:59:59")):
            self.assertIsNone(self.compare(row, prior))
        prior.assert_not_called()
        self.assertEqual(self.compare(stocks("2026-11-27", "13:00:01"), prior)["prevDate"], "2026-11-25")

    def test_bad_quotes_and_insufficient_coverage(self):
        prior = Mock(return_value=stocks("2026-12-17"))
        self.assertIsNone(self.compare(stocks("2026-12-18", n=10), prior))
        self.assertIsNone(self.compare(stocks("2026-12-18", amount="NaN"), prior))
        self.assertIsNone(self.compare(stocks("2026-12-18", volume=1.1), prior))
        current = stocks("2026-12-18")
        for i in range(13):
            current[f"sym{i}"]["asof"] = "2026-12-18 09:30:00"
        self.assertIsNone(self.compare(current, prior))
        prior.assert_not_called()
        self.assertIsNone(self.compare(stocks("2026-12-18", offset=13), prior))

    def test_failed_write_and_unreadable_cache_are_not_used(self):
        q = stocks("2026-12-18")
        seed = Mock(return_value=stocks("2026-12-17"))
        with patch.object(cs.os, "replace", side_effect=PermissionError):
            self.assertIsNone(self.compare(q, seed))
        self.assertFalse(list(self.root.iterdir()))
        (self.root / "close_US.json").write_text("corrupt")
        self.assertIsNone(self.compare(q, seed))
        seed.assert_called_once()


if __name__ == "__main__":
    unittest.main()
