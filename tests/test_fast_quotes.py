"""Foreground quote cadence using simulated clocks and local provider doubles."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import freshness
import market


class RefreshHints(unittest.TestCase):
    def test_active_sessions_indices_breaks_and_unrelated_markets(self):
        def delay(group, symbol, stamp):
            now = datetime.fromisoformat(stamp).timestamp()
            q = dict(market=group, symbol=symbol, snapshot=True)
            return market.refresh_ms(freshness.annotate(q, now))

        for group, symbol in [("CN", "sh600519"), ("INDEX", "sh000300")]:
            self.assertEqual(delay(group, symbol, "2026-12-22 10:00+08:00"), 2000)
            for t in ("2026-12-22 12:00", "2026-12-22 16:00", "2026-10-01 10:00"):
                self.assertEqual(delay(group, symbol, t + "+08:00"), 30000)
        for hour in ("01", "06", "10", "18", "21"):
            self.assertEqual(delay("US", "usAAPL", f"2026-12-22 {hour}:00-05:00"), 1000)
        self.assertEqual(delay("US", "usAAPL", "2026-12-25 10:00-05:00"), 30000)
        self.assertEqual(delay("INDEX", "idxSPX", "2026-12-22 10:00-05:00"), 1000)
        self.assertEqual(delay("INDEX", "idxSPX", "2026-12-22 18:00-05:00"), 30000)
        for group in ("HK", "CNOPT", "CNFUT", "USOPT", "USFUT", "INDEX"):
            self.assertIsNone(market.refresh_ms(dict(market=group, symbol="idxDAX",
                                                     session={"state": "open"})))


class FastQuotes(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        clock = SimpleNamespace(monotonic=lambda: self.now,
                                time=lambda: datetime.fromisoformat("2026-12-23 00:00Z").timestamp())
        self.enterContext(patch.multiple(market, OFFLINE=False, _cache={}, _busy={}, time=clock))
        self.enterContext(patch.object(market, "_snapshot", return_value=None))
        self.grants = self.enterContext(patch.object(market, "_grants", return_value={}))
        self.public = self.enterContext(patch.object(market, "fetch_quotes", side_effect=self.rows))
        self.local = self.enterContext(patch.object(market.quote_providers, "fetch", return_value={}))
        self.lb = self.enterContext(patch.object(market.lb_market, "fetch", return_value={}))
        self.extended = self.enterContext(patch.object(market.us_hours, "enabled", return_value=False))
        self.latest = self.enterContext(patch.object(market.us_hours, "latest", return_value={}))
        self.regular = self.enterContext(patch.object(market.sessions, "status", return_value={"state": "open"}))
        self.us = self.enterContext(patch.object(market.sessions, "us_stock_session",
                                  return_value=dict(state="open", phase="regular", date="2026-12-22")))

    def rows(self, symbols):
        return {s: dict(symbol=s, market=market._group(s), price=12, source="public",
                        asof="2026-12-22 10:00:00", prev=11, volume=100) for s in symbols}

    def test_overlap_and_timer_jitter_do_not_skip_alternate_polls(self):
        def slow(symbols):
            self.now += .4
            return self.rows(symbols)

        self.public.side_effect = slow
        symbols = ["usAAPL", "sh600519", "idxSPX", "sh000001"]
        for self.now in (0, .6, .98, 1.98, 2.6):
            self.assertEqual(set(market.quotes(symbols + ["usAAPL"], fast=True)), set(symbols))
        self.assertEqual([call.args[0] for call in self.public.call_args_list],
                         [symbols, ["usAAPL", "idxSPX"], symbols])
        market.quotes(symbols)
        self.assertEqual(self.public.call_count, 3)

    def test_regular_grant_check_can_replace_a_fast_tick(self):
        self.grants.return_value = {"longbridge": 4}
        for self.now in range(11):
            market.quotes(["usAAPL"], fast=self.now % 5 != 0)
        self.assertEqual(self.public.call_count, 11)
        self.assertEqual(self.lb.call_count, 11)

    def test_break_and_reopening_reevaluate_schedule(self):
        self.regular.return_value = {"state": "break"}
        for self.now in (0, 2, 20, 30):
            market.quotes(["sh600519"], fast=True)
        self.assertEqual(self.public.call_count, 2)
        self.regular.return_value = {"state": "open"}
        self.now = 32
        market.quotes(["sh600519"], fast=True)
        self.assertEqual(self.public.call_count, 3)

    def test_concurrent_detail_and_watchlist_share_only_common_symbols(self):
        started, resume = threading.Event(), threading.Event()

        def blocked(symbols):
            if "sh600519" in symbols:
                started.set()
                resume.wait(2)
            else:
                resume.set()
            return self.rows(symbols)

        self.public.side_effect = blocked
        with ThreadPoolExecutor(1) as caller:
            first = caller.submit(market.quotes, ["usAAPL", "sh600519"], fast=True)
            self.assertTrue(started.wait(2))
            second = market.quotes(["usAAPL", "usNVDA"])
            self.assertEqual(first.result()["usAAPL"], second["usAAPL"])
        self.assertEqual([call.args[0] for call in self.public.call_args_list],
                         [["usAAPL", "sh600519"], ["usNVDA"]])
        self.assertFalse(market._busy)

    def test_slow_response_joins_next_tick_with_one_shared_budget(self):
        resume = threading.Event()
        self.grants.return_value = {"longbridge": 1}
        self.public.side_effect = lambda symbols: (resume.wait(2), self.rows(symbols))[1]
        self.lb.side_effect = lambda *args: (resume.wait(2), {})[1]
        waits, futures = [], set()

        def advance(jobs, timeout):
            waits.append(timeout)
            futures.update(jobs)
            self.now += timeout

        try:
            with patch.object(market, "wait", side_effect=advance):
                self.assertEqual(market.quotes(["usAAPL"], fast=True), {})
        finally:
            resume.set()
            for job in futures:
                job.result(timeout=2)
        self.assertEqual(waits, [.75, 0])
        self.assertEqual(market.quotes(["usAAPL"], fast=True)["usAAPL"]["price"], 12)
        self.assertEqual(self.public.call_count, 1)

    def test_metered_and_local_adapters_are_only_read_from_active_caches(self):
        s = "sh600519"
        self.grants.return_value = {"ifind": 1, "sina": 2, "qmt": 3, "longbridge": 4}
        lb = dict(self.rows([s])[s], price=13, source="lb", asof="2026-12-22 10:00:01")
        self.lb.return_value = {s: lb}
        cached = dict(lb, price=14, source="sina", asof="2026-12-22 10:00:02")
        market._put(("personal", "sina", 2, s), cached, 15)
        self.assertEqual(market.quotes([s], fast=True)[s]["price"], 14)
        self.grants.return_value.pop("sina")
        for self.now in (1, 2):
            self.assertEqual(market.quotes([s], fast=True)[s]["price"], 13)
        self.assertEqual(self.lb.call_count, 2)
        self.grants.return_value.clear()
        self.assertEqual(market.quotes([s], fast=True)[s]["price"], 12)
        self.local.assert_not_called()

    def test_extended_trades_update_each_second_and_do_not_cross_phases(self):
        self.extended.return_value = True
        self.us.return_value["phase"] = "post"
        self.latest.return_value = {"usAAPL": dict(price=14, asof="2026-12-22 16:30:01",
                                                  extendedPrint=True, volume=50)}
        for self.now in (0, .5, 1):
            self.assertEqual(market.quotes(["usAAPL"], fast=True)["usAAPL"]["price"], 14)
        self.assertEqual(self.latest.call_count, 2)
        self.us.return_value["phase"] = "regular"
        self.assertEqual(market.quotes(["usAAPL"], fast=True)["usAAPL"]["price"], 12)

    def test_regression_and_rate_limit_do_not_renew_expired_prices(self):
        symbols = ["usAAPL"]
        original = market.quotes(symbols, fast=True)["usAAPL"]
        self.public.side_effect = None
        self.public.return_value = {"usAAPL": dict(original, asof="2026-12-22 09:59:59", price=11)}
        self.now = 1
        self.assertEqual(market.quotes(symbols, fast=True)["usAAPL"], original)
        self.public.side_effect = HTTPError("", 429, "busy", {}, None)
        self.addCleanup(self.public.side_effect.close)
        self.now = 2
        market.quotes(symbols, fast=True)
        self.now = 4
        stale = market.quotes(symbols, fast=True)["usAAPL"]
        self.assertTrue(stale["snapshot"])
        self.assertEqual(stale["asof"], original["asof"])
        self.assertEqual(self.public.call_count, 3)

    def test_no_requests_offline_or_for_unknown_symbols(self):
        self.assertEqual(market.quotes(["usAAPL,usNVDA", "../../test"], fast=True), {})
        with patch.object(market, "OFFLINE", True):
            self.assertEqual(market.quotes(["usAAPL"], fast=True), {})
        self.grants.assert_not_called()
        self.public.assert_not_called()
        self.extended.assert_not_called()
