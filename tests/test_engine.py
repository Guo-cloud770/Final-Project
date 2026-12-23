"""Deterministic book tests. The feed and China calendar are supplied by the test."""

import json
import sqlite3
import unittest
from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

import engine


class TradingTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        engine.init(self.db)
        engine.setup(self.db, 1)
        engine.setup(self.db, 2, {"CN": 1000000, "US": 500000})
        self.quotes = {}
        for market in engine.CONFIG:
            self.quote(market, 100)
        self.uid = 1
        clock = patch.object(engine, "_now")
        self.now = clock.start()
        self.addCleanup(clock.stop)
        self.at_day(1)

    def at_day(self, n):
        self.now.return_value = datetime(2026, 2, n, 0, 0, 0)

    def quote(self, market, price, symbol=None, simulated=True):
        symbol = symbol or market
        self.quotes[symbol] = dict(market=market, symbol=symbol, name="测试", code=symbol,
                                   price=price, simulated=simulated)

    def action(self, command, **fields):
        return engine.action(self.db, self.uid, dict(action=command, **fields), self.quotes)

    def state(self):
        return engine.state(self.db, self.uid, self.quotes)

    def wallet(self, market):
        return self.state()["wallets"][market]

    def order(self, symbol, qty, side="buy", leverage=1, limit=None, **options):
        return self.action("order", side=side, type="market" if limit is None else "limit",
                           symbol=symbol, qty=qty, leverage=leverage, limitPrice=limit, **options)["order"]

    def test_tiers_and_idempotent_setup(self):
        self.assertEqual(len(self.state()["wallets"]), 7)
        self.assertEqual(self.wallet("US")["initial"], 100000)
        self.assertEqual(self.wallet("HK")["initial"], 50000)
        for market, cfg in engine.CONFIG.items():
            for tier in cfg["tiers"]:
                self.action("configure", market=market, initial=tier)
                self.assertEqual(self.wallet(market)["equity"], tier)
        engine.setup(self.db, 1)
        self.assertEqual(self.wallet("US")["available"], 500000)
        with self.assertRaises(ValueError):
            self.action("configure", market="HK", initial=1000000)
        with self.assertRaises(ValueError):
            engine.setup(self.db, 3, {"XX": 1})

    def test_isolated_portfolios_and_users(self):
        self.assertEqual(engine.active_users(self.db), [])
        self.order("CN", 200)
        self.assertEqual(self.wallet("CN")["available"], 29992)
        self.assertEqual(self.wallet("HK")["available"], 50000)
        self.assertEqual(engine.active_users(self.db), [1])
        self.assertEqual(engine.symbols(self.db, 1), ["CN"])
        self.uid = 2
        self.assertEqual(self.wallet("CN")["initial"], 1000000)
        self.assertEqual(self.wallet("US")["initial"], 500000)
        self.assertEqual(self.state()["orders"], [])
        self.assertEqual(engine.symbols(self.db, 2), [])
        with self.assertRaises(ValueError):
            self.order("CN", 100, "sell")
        self.uid = 1
        with self.assertRaises(ValueError):
            self.action("configure", market="CN", initial=500000)

    def test_weighted_average_partial_sale_and_history(self):
        self.order("US", 10)
        self.quote("US", 110)
        self.order("US", 5)
        self.quote("US", 120)
        self.assertEqual(self.state()["positions"][0]["avg"], 103.34366667)
        self.assertEqual(self.wallet("US")["unrealized"], 249.85)
        self.assertEqual(self.order("US", 6, "sell")["realized"], 99.37)
        wallet = self.wallet("US")
        self.assertEqual(wallet["available"], 99168.27)
        self.assertEqual(wallet["margin"], 930.09)
        self.assertEqual(wallet["unrealized"], 149.91)
        self.assertEqual(wallet["equity"], 100248.27)
        self.quote("US", 100)
        self.order("US", 9, "sell")
        wallet = self.wallet("US")
        self.assertEqual(wallet["realized"], 67.68)
        self.assertEqual(wallet["cash"], 100067.68)
        self.assertEqual(wallet["available"], 100067.68)
        self.assertEqual(wallet["unrealized"], 0)
        self.assertEqual(self.state()["positions"], [])
        self.assertEqual(len(self.state()["orders"]), 4)
        self.assertEqual(engine.active_users(self.db), [])

    def test_reject_invalid_order_input(self):
        self.quote("INDEX", 2)
        for symbol, qty, side, leverage, limit in (
                ("CN", 12, "buy", 1, None), ("HK", 1, "buy", 2, None),
                ("US", 20, "short", 1, None), ("US", 1, "sell", 1, None),
                ("HK", 50000, "buy", 1, None), ("CNOPT", 1, "buy", 0, None),
                ("CNFUT", 1, "buy", 10, None), ("US", 1, "other", 1, None),
                ("US", 1, "buy", 1, 0), ("US", 1, "buy", 1, "NaN"),
                ("US", 1, "buy", 1, "1.000000009"), ("INDEX", 5, "buy", 1, None),
                ("US", 1, "buy", 1, "1e30000"), ("US", 1, [], 1, None)):
            with self.subTest(symbol=symbol, qty=qty, side=side, leverage=leverage, limit=limit):
                with self.assertRaises(ValueError):
                    self.order(symbol, qty, side, leverage, limit)
        for qty in [0, -1, True, 2.1, {}, [1], "1e5", "9999999999999", None]:
            with self.assertRaises(ValueError):
                self.order("US", qty)
        self.assertEqual(self.state()["orders"], [])
        self.assertTrue(all(w["canConfigure"] for w in self.state()["wallets"].values()))

    def test_limit_buy_reservation_match_at_better_price_and_cancel(self):
        order = self.order("CN", 500, limit=90)
        self.assertEqual(order["status"], "pending")
        self.assertEqual(self.wallet("CN")["frozen"], 45013.50)
        self.assertEqual(self.wallet("CN")["available"], 4986.50)
        with self.assertRaises(ValueError):
            self.order("CN", 100)
        self.uid = 2
        with self.assertRaises(ValueError):
            self.action("cancel", id=order["id"])
        self.uid = 1
        self.assertEqual(self.action("cancel", id=order["id"])["order"]["status"], "cancelled")
        self.assertEqual(self.wallet("CN")["available"], 50000)
        self.order("CN", 500, limit=90)
        self.quote("CN", 88)
        s = self.state()
        self.assertEqual(s["orders"][0]["rawPrice"], 88)
        self.assertEqual(s["orders"][0]["price"], 88.0088)
        self.assertEqual(s["orders"][0]["fee"], 13.20)
        self.assertEqual(s["orders"][0]["limitPrice"], 90)
        self.assertEqual(s["orders"][0]["status"], "filled")
        self.assertEqual(s["positions"][0]["qty"], 500)
        self.assertEqual(self.wallet("CN")["frozen"], 0)
        self.assertEqual(self.wallet("CN")["available"], 5982.40)
        self.assertEqual(len(self.state()["orders"]), 2)
        with self.assertRaises(ValueError):
            self.action("cancel", id=s["orders"][0]["id"])

    def test_pending_sell_reserves_shares(self):
        self.order("HK", 125)
        self.order("HK", 100, "sell", limit=105)
        self.assertEqual(self.state()["positions"][0]["available"], 25)
        with self.assertRaises(ValueError):
            self.order("HK", 26, "sell")
        self.order("HK", 25, "sell")
        self.quote("HK", 107)
        self.assertEqual(self.state()["positions"], [])
        self.assertEqual(self.wallet("HK")["realized"], 673.30)

    def test_derivative_leverage_and_short(self):
        # Opening margin and floating P&L use the slipped price. Closing P&L
        # includes both per-contract fees, regardless of leverage.
        for market, max_leverage, margin, floating, net in (
                ("CNFUT", 9, 99.99, 53.91, 44.83),
                ("CNOPT", 500, 99.95, 2975, 3452.75),
                ("USOPT", 1250, 99.95, 7437.50, 12006.88),
                ("USFUT", 1250, 99.99, 7487.50, 9976.38)):
            with self.assertRaises(ValueError):
                self.order(market, 1, leverage=max_leverage+1)
            self.order(market, max_leverage, "short", max_leverage)
            self.assertEqual(self.wallet(market)["margin"], margin)
            self.quote(market, 94)
            self.assertEqual(self.wallet(market)["unrealized"], floating)
            with self.assertRaises(ValueError):
                self.order(market, 1, "short", max_leverage-1)
            with self.assertRaises(ValueError):
                self.order(market, 1, "buy")
            self.order(market, max_leverage, "cover", limit=90)
            self.quote(market, 89)
            self.assertEqual(self.wallet(market)["realized"], net)
            self.assertEqual(self.wallet(market)["margin"], 0)

    def test_gap_rechecks_margin_before_short_fill(self):
        self.order("CNFUT", 4000, "short", limit=122)  # (122 + 3) × 4000
        self.assertEqual(self.wallet("CNFUT")["available"], 0)
        self.quote("CNFUT", 127)
        self.assertEqual(self.state()["orders"][0]["status"], "rejected")
        self.assertEqual(self.wallet("CNFUT")["available"], 500000)
        self.assertEqual(self.state()["positions"], [])

    def test_bankruptcy_freezes_only_affected_wallet_until_next_china_day(self):
        self.order("US", 10)
        self.order("USFUT", 125000, "short", 1250)
        self.order("USFUT", 1, "cover", limit=95)
        self.quote("USFUT", 100.09)
        wallet = self.wallet("USFUT")
        self.assertTrue(wallet["locked"])
        self.assertEqual(wallet["equity"], 0)
        self.assertEqual(wallet["available"], 0)
        self.assertEqual(wallet["pct"], -100)
        self.assertEqual(self.state()["orders"][0]["reason"], "爆仓强平")
        self.assertEqual(self.state()["orders"][1]["status"], "cancelled")
        self.assertEqual(engine.symbols(self.db, 1), ["US"])
        self.order("US", 10, "sell")
        self.assertEqual(engine.active_users(self.db), [1])
        with self.assertRaisesRegex(ValueError, "爆仓"):
            self.order("USFUT", 1)
        with self.assertRaisesRegex(ValueError, "爆仓"):
            self.action("reset", market="USFUT")
        self.at_day(2)
        self.assertFalse(self.wallet("USFUT")["locked"])
        self.assertEqual(self.wallet("USFUT")["equity"], 200000)
        self.assertEqual(engine.active_users(self.db), [])
        self.order("USFUT", 1)

    def test_card_claims_and_single_wallet_reset(self):
        self.order("US", 10)
        self.order("CN", 100)
        self.order("CN", 100, limit=90)
        with self.assertRaisesRegex(ValueError, "重置卡不足"):
            self.action("reset", market="CN")
        for day in range(1, 4):
            self.at_day(day)
            self.assertFalse(self.state()["claimed"])
            self.action("claim")
            with self.assertRaisesRegex(ValueError, "已领取"):
                self.action("claim")
            self.assertTrue(self.state()["claimed"])
            self.assertEqual(self.state()["cards"], day)
        with self.assertRaises(ValueError):
            self.action("reset", market="CN", initial=123)
        self.assertEqual(self.state()["cards"], 3)
        self.action("reset", market="CN", initial=200000)
        self.assertEqual(self.state()["cards"], 0)
        self.assertEqual(self.wallet("CN")["available"], 200000)
        self.assertEqual(self.wallet("US")["margin"], 1000.10)
        self.assertEqual(self.state()["orders"][0]["status"], "cancelled")
        self.assertFalse(self.wallet("CN")["canConfigure"])
        self.assertEqual(engine.symbols(self.db, 1), ["US"])
        self.uid = 2
        self.assertFalse(self.state()["claimed"])

    def test_mismatched_feed_cannot_trigger_limits_or_liquidate(self):
        self.order("CNFUT", 30000, leverage=9)
        self.order("CNFUT", 30000, "sell", limit=110)
        for price in (1, 110, 0, None, float("inf")):
            self.quote("CNFUT", price, simulated=False)
            self.assertEqual(self.wallet("CNFUT")["equity"], 409700)
            self.assertEqual(self.state()["orders"][0]["status"], "pending")
            self.assertTrue(self.state()["positions"][0]["stale"])
            with self.assertRaises(ValueError):
                self.order("CNFUT", 1, "sell")
        del self.quotes["CNFUT"]
        self.assertTrue(self.state()["positions"][0]["stale"])
        self.quote("CNFUT", 110)
        self.assertEqual(self.wallet("CNFUT")["equity"], 619700)
        self.assertEqual(self.state()["positions"], [])

    def test_caller_controls_rollback(self):
        self.db.commit()
        self.db.execute("BEGIN IMMEDIATE")
        self.order("CN", 100)
        self.action("claim")
        self.db.rollback()
        self.assertEqual(self.state()["orders"], [])
        self.assertFalse(self.state()["claimed"])
        self.assertTrue(self.wallet("CN")["canConfigure"])

    def tick(self, volume, second, price=100, *, market="CN", day=1, snapshot=False):
        self.quote(market, price, simulated=False)
        self.quotes[market].update(volume=volume, snapshot=snapshot,
                                   asof=f"2026-02-{day:02d} 10:00:{second:02d}")

    def test_public_market_buy_partial_fills_and_cancellable_remainder(self):
        self.tick(10000, 1)
        order = self.order("CN", 400)
        self.assertTrue(order["volumeGated"])
        self.assertEqual(order["status"], "pending")
        self.assertEqual(order["referencePrice"], 100)
        self.assertEqual(order["protectionPrice"], 101)
        self.assertEqual(self.wallet("CN")["frozen"], 40412.12)
        self.assertEqual(self.state()["positions"], [])
        self.tick(10150, 2, price=98)
        # One minimum fee is paid at the first fill. Reserve only the
        # difference from the projected total fee of 12.03 on this order.
        self.assertEqual(self.state()["orders"][0]["fee"], 5)
        self.assertEqual(self.wallet("CN")["frozen"], 30307.03)
        self.assertEqual(self.wallet("CN")["available"], 9886.99)
        self.assertEqual(self.state()["positions"][0]["qty"], 100)
        self.tick(10200, 3, price=97)
        s = self.state()
        self.assertEqual(s["orders"][0]["filledQty"], 200)
        self.assertEqual(s["orders"][0]["remainingQty"], 200)
        self.assertEqual(s["orders"][0]["lastPrice"], 97.0097)
        self.assertEqual(s["orders"][0]["rawPrice"], 97.5)
        self.assertEqual(s["orders"][0]["price"], 97.50975)
        self.assertEqual(s["positions"][0]["avg"], 97.50975)
        cancelled = self.action("cancel", id=order["id"])["order"]
        self.assertEqual(cancelled["filledQty"], 200)
        self.assertEqual(cancelled["price"], 97.50975)
        self.assertEqual((cancelled["fee"], cancelled["slippage"]), (5.85, 1.95))
        self.assertEqual(self.wallet("CN")["available"], 30492.20)
        self.tick(20000, 4)
        self.assertEqual(self.state()["positions"][0]["qty"], 200)

    def test_public_sell_partial_pnl_and_release(self):
        self.tick(1000, 1, market="US")
        self.order("US", 11)
        self.tick(1012, 2, market="US")
        self.assertEqual(self.state()["positions"][0]["qty"], 11)
        sell = self.order("US", 10, "sell", limit=110)
        self.tick(2000, 3, market="US", price=108)
        self.assertEqual(self.state()["positions"][0]["available"], 1)
        self.tick(2003, 4, market="US", price=112)
        self.assertEqual(self.wallet("US")["realized"], 34.94)
        self.assertEqual(self.state()["positions"][0]["available"], 1)
        self.tick(2005, 5, market="US", price=116)
        self.assertEqual(self.wallet("US")["realized"], 66.89)
        cancelled = self.action("cancel", id=sell["id"])["order"]
        self.assertEqual(cancelled["rawPrice"], 113.6)
        self.assertEqual(cancelled["price"], 113.58864)
        self.assertEqual(cancelled["fee"], .50)
        self.assertEqual(cancelled["realized"], 67.39)
        self.assertEqual(cancelled["filledQty"], 5)
        self.assertEqual(self.state()["positions"][0]["available"], 6)

    def test_public_print_shared_by_marketable_orders_fifo(self):
        self.tick(1000, 1, market="HK")
        old = self.order("HK", 100, limit=98)
        market = self.order("HK", 100)
        new = self.order("HK", 100, limit=105)
        self.tick(1150, 2, market="HK")
        by_id = {o["id"]: o for o in self.state()["orders"]}
        self.assertEqual(by_id[old["id"]]["filledQty"], 0)
        self.assertEqual(by_id[market["id"]]["filledQty"], 100)
        self.assertEqual(by_id[new["id"]]["filledQty"], 50)
        self.tick(1250, 3, market="HK", price=97)
        by_id = {o["id"]: o for o in self.state()["orders"]}
        self.assertEqual(by_id[old["id"]]["filledQty"], 100)
        self.assertEqual(by_id[new["id"]]["filledQty"], 50)
        self.assertEqual(self.state()["positions"][0]["qty"], 250)
        self.tick(1350, 4, market="HK", price=97)
        self.assertTrue(all(o["status"] == "filled" for o in self.state()["orders"]))
        self.assertEqual(self.wallet("HK")["frozen"], 0)

    def test_volume_clock_regressions_and_new_trading_day(self):
        self.tick(1000, 2)
        self.order("CN", 200)
        for volume, second, snapshot in [(4000, 1, False), (5000, 2, False), (1000, 3, False),
                                          (500, 4, False), (1000, 5, False), (3000, 6, True)]:
            self.tick(volume, second, snapshot=snapshot)
            self.assertEqual(self.state()["positions"], [])
        engine.init(self.db)
        self.tick(100, 1, day=2)
        self.assertEqual(self.state()["positions"][0]["qty"], 100)
        self.tick(200, 2, day=2)
        self.assertEqual(self.state()["orders"][0]["status"], "filled")
        self.tick(1000, 3, price=1, day=1)
        self.assertEqual(self.state()["positions"][0]["price"], 100)

    def test_us_overnight_counter_survives_midnight_and_regressions(self):
        self.quote("US", 100, simulated=False)
        q = self.quotes["US"]
        q.update(asof="2026-12-20 23:59:58", volume=1000, tradeDay="2026-12-21",
                 volumeScope="nasdaq:2026-12-21:overnight")
        first = self.order("US", 2)
        second = self.order("US", 8)
        engine.init(self.db)
        for clock, amount, expected in (
                ("00:00:00", 1001, (1, 0)),
                ("00:00:00", 1050, (1, 0)),  # duplicate exchange timestamp
                ("00:00:02", 0, (1, 0)),
                ("00:00:03", 1001, (1, 0)),  # no new volume after correction
                ("00:00:04", 1004, (2, 2))):
            q.update(asof="2026-12-21 " + clock, volume=amount)
            filled = {o["id"]: o["filledQty"] for o in self.state()["orders"]}
            self.assertEqual((filled[first["id"]], filled[second["id"]]), expected)

    def test_us_session_or_source_change_only_sets_a_new_baseline(self):
        self.quote("US", 100, simulated=False)
        q = self.quotes["US"]
        q.update(asof="2026-12-21 03:59:59", volume=200, tradeDay="2026-12-21",
                 volumeScope="nasdaq:2026-12-21:overnight")
        self.order("US", 100)
        for clock, scope, source, amount, expected in (
                ("04:00:01", "nasdaq:2026-12-21:pre", "nasdaq", 5000, 0),
                ("04:00:02", "nasdaq:2026-12-21:pre", "nasdaq", 5002, 2),
                ("04:00:03", "other:2026-12-21:pre", "other", 20000, 2),
                ("04:00:04", "other:2026-12-21:pre", "other", 20000, 2),
                ("04:00:05", "other:2026-12-21:pre", "other", 20003, 5),
                ("09:30:01", None, "regular", 80000, 5),
                ("09:30:02", None, "regular", 80001, 6),
                ("09:30:03", None, "alternative", 90000, 6),
                ("09:30:04", None, "alternative", 90002, 8)):
            q.update(asof="2026-12-21 " + clock, volumeScope=scope, source=source, volume=amount)
            self.assertEqual(self.state()["orders"][0]["filledQty"], expected)
        q.update(asof="2026-12-22 09:30:01", tradeDay="2026-12-22", volume=150000)
        self.assertEqual(self.state()["orders"][0]["filledQty"], 8)
        q.update(asof="2026-12-22 09:30:02", volume=150002)
        self.assertEqual(self.state()["orders"][0]["filledQty"], 10)

    def stock_feed(self, market, second, volume, *, longbridge=False, stale=False, day="2026-12-21"):
        self.quote(market, 100, simulated=False)
        q = self.quotes[market]
        q.update(asof=f"{day} 10:00:{second:02d}", volume=volume, stale=stale, source="腾讯证券")
        if longbridge:
            q.update(source="长桥 OpenAPI", volumeScope=f"longbridge:{day}:regular",
                     tradeDay=day, phase="regular")

    def test_hk_fallback_recovery_never_replays_observed_volume(self):
        self.stock_feed("HK", 1, 1000, longbridge=True)
        self.order("HK", 20)
        for second, size, primary, expected in (
                (2, 1003, True, 3),
                (2, 9999, False, 3),    # other feed, same second
                (3, 10000, False, 3),   # fallback baseline
                (4, 10002, False, 5),
                (5, 998, True, 5),      # recovered feed starts below its previous high
                (6, 1003, True, 5),
                (7, 1004, True, 6),
                (6, 34000, False, 6),   # delayed response cannot change the active counter
                (8, 1005, True, 7),
                (9, 12000, False, 7),
                (10, 12001, False, 8)):
            self.stock_feed("HK", second, size, longbridge=primary)
            self.assertEqual(self.state()["orders"][0]["filledQty"], expected)
            if second == 4:
                engine.init(self.db)

    def test_cn_lots_cannot_combine_increments_from_different_feeds(self):
        self.stock_feed("CN", 1, 1000)
        self.order("CN", 400)
        self.stock_feed("CN", 2, 1060)
        self.assertFalse(self.state()["positions"])
        self.stock_feed("CN", 3, 20000, longbridge=True)
        self.assertFalse(self.state()["positions"])
        self.stock_feed("CN", 4, 20040, longbridge=True)
        self.assertFalse(self.state()["positions"])
        self.stock_feed("CN", 5, 40000, stale=True)
        self.assertFalse(self.state()["positions"])
        self.stock_feed("CN", 6, 20100, longbridge=True)
        self.assertEqual(self.state()["positions"][0]["qty"], 100)
        self.stock_feed("CN", 7, 40001)
        self.assertEqual(self.state()["positions"][0]["qty"], 100)
        self.stock_feed("CN", 8, 40101)
        self.assertEqual(self.state()["positions"][0]["qty"], 200)
        # Ordinary unscoped feed still counts fresh volume from the next day.
        self.stock_feed("CN", 1, 100, day="2026-12-22")
        self.assertEqual(self.state()["positions"][0]["qty"], 300)
        self.stock_feed("CN", 2, 500, longbridge=True, day="2026-12-22")
        self.assertEqual(self.state()["positions"][0]["qty"], 300)
        self.stock_feed("CN", 3, 600, longbridge=True, day="2026-12-22")
        self.assertEqual(self.state()["orders"][0]["status"], "filled")

    def test_tape_upgrade_keeps_orders_positions_and_non_us_volume(self):
        self.tick(1000, 1, market="US")
        order = self.order("US", 10)
        self.tick(1002, 2, market="US")
        self.tick(100, 1)
        self.order("CN", 100)
        self.tick(160, 2)
        before = self.state()
        # Recreate the old six-column tape in the in-memory test book.
        for column in ("volume_scope", "prior_scope", "prior_volume"):
            self.db.execute(f"ALTER TABLE sim_tape DROP COLUMN {column}")
        engine.init(self.db)
        engine.init(self.db)
        self.assertEqual(self.state(), before)
        self.tick(2000, 3, market="US")
        self.tick(200, 3)
        state = self.state()
        self.assertEqual({p["market"]: p["qty"] for p in state["positions"]}, {"US": 2, "CN": 100})
        self.tick(2001, 4, market="US")
        self.assertEqual(next(o for o in self.state()["orders"] if o["id"] == order["id"])["filledQty"], 3)

    def test_cold_snapshot_is_not_fillable_and_market_price_rechecked(self):
        self.tick(9000, 1, snapshot=True)
        self.order("CN", 400)
        self.tick(12000, 2, snapshot=True)
        self.assertEqual(self.state()["positions"], [])
        self.tick(15000, 3)
        self.assertEqual(self.state()["positions"], [])
        self.tick(15100, 4, price=102)
        trade = self.state()["orders"][0]
        self.assertEqual((trade["status"], trade["fee"]), ("cancelled", 0))
        self.assertIn("保护", trade["reason"])
        self.assertEqual(self.wallet("CN")["available"], 50000)
        self.assertEqual(self.state()["positions"], [])

    def test_contract_multiplier_affects_money_but_not_displayed_prices_or_quantities(self):
        def update(price, second, count, stale=False):
            self.tick(count, second, price=price, market="CNOPT")
            self.quotes["CNOPT"].update(multiplier=10000, stale=stale)
        update(.05, 0, 100)
        self.order("CNOPT", 3, leverage=5, protectionPrice="0.057")
        self.assertEqual(self.wallet("CNOPT")["frozen"], 348)
        update(.05, 1, 101)
        self.assertEqual(self.wallet("CNOPT")["margin"], 100.05)
        self.assertEqual(self.wallet("CNOPT")["frozen"], 232)
        update(.056, 2, 103, stale=True)
        self.assertTrue(self.state()["positions"][0]["stale"])
        self.assertEqual(self.wallet("CNOPT")["unrealized"], -.25)
        self.assertEqual(self.wallet("CNOPT")["frozen"], 232)
        update(.056, 3, 103)
        p = self.state()["positions"][0]
        self.assertEqual((p["qty"], p["avg"], p["price"]), (3, .054027, .056))
        self.assertEqual((p["multiplier"], p["margin"], p["pnl"]), (10000, 324.16, 59.19))
        self.order("CNOPT", 2, "sell")
        update(.06, 4, 105)
        self.assertEqual(self.wallet("CNOPT")["realized"], 108.86)
        self.assertEqual(self.wallet("CNOPT")["unrealized"], 59.73)
        self.assertEqual(self.wallet("CNOPT")["margin"], 108.05)
        self.assertEqual(self.state()["orders"][0]["price"], .05997)

    def btc_tick(self, second, volume, price=100000, *, micro=True, **changes):
        symbol = "USFUT_MBT" if micro else "USFUT_BTC"
        self.quote("USFUT", price, symbol, simulated=False)
        self.quotes[symbol].update(multiplier=0.1 if micro else 5, volume=volume,
                                   asof=f"2026-12-21 10:00:{second:02d}")
        self.quotes[symbol].update(changes)
        return symbol

    def test_mbt_existing_sell_order_and_legacy_open_position_allow_new_rate(self):
        symbol = self.btc_tick(1, 100)
        self.order(symbol, 2, leverage=2)
        self.btc_tick(2, 102)
        sell = self.order(symbol, 2, "sell", limit=120000)
        # Model an actual upgrade with a holding and all of its units reserved for sale.
        self.db.execute("ALTER TABLE sim_positions DROP COLUMN margin_basis")
        engine.init(self.db)
        before = self.state()
        self.assertEqual(before["positions"][0]["available"], 0)
        self.assertEqual(before["positions"][0]["margin"], 10001)
        buy = self.order(symbol, 1, leverage=4)
        self.assertEqual(self.wallet("USFUT")["frozen"], 2526.50)
        self.assertEqual(self.state()["positions"], before["positions"])
        self.btc_tick(3, 103)
        state = self.state()
        p = state["positions"][0]
        self.assertEqual((p["qty"],p["available"],p["margin"]), (3,1,12501.25))
        self.assertEqual((p["mixedLeverage"],p["effectiveLeverage"],p["leverage"]), (True,2.4,4))
        orders = {o["id"]:o for o in state["orders"]}
        self.assertEqual(orders[sell["id"]], sell)
        self.assertEqual(orders[buy["id"]]["status"], "filled")
        engine.init(self.db)
        self.assertEqual(self.state()["positions"], [p])
        self.btc_tick(4, 104, 120000)
        p = self.state()["positions"][0]
        self.assertEqual((p["margin"],p["qty"],p["effectiveLeverage"]), (8334.17,2,2.4))
        self.assertEqual(self.wallet("USFUT")["realized"],1993)
        self.btc_tick(5, 105, 120000)
        self.assertEqual(self.wallet("USFUT")["margin"],4167.08)
        self.order(symbol, 1, "sell")
        self.btc_tick(6, 106, 120000)
        self.assertFalse(self.state()["positions"])
        self.assertEqual(self.wallet("USFUT")["margin"],0)

    def test_btc_different_pending_rates_fills_and_cancellation(self):
        symbol = self.btc_tick(1, 100, 98900, micro=False)
        self.order(symbol, 1, leverage=5)
        pending = self.order(symbol, 2, leverage=10)
        self.assertEqual(self.wallet("USFUT")["frozen"],199782.50)
        with self.assertRaises(ValueError):
            self.order(symbol, 1, leverage=1250)
        with self.assertRaises(ValueError):
            self.order(symbol, 1, "short", 10)
        self.btc_tick(2, 101, 98900, micro=False)
        self.assertEqual(self.wallet("USFUT")["margin"],98909.89)
        self.assertEqual(self.wallet("USFUT")["frozen"],99892)
        self.btc_tick(3, 102, 98900, micro=False)
        p = self.state()["positions"][0]
        self.assertEqual(p["margin"],148364.84)
        self.assertAlmostEqual(p["effectiveLeverage"], 1000000/150000)
        self.assertEqual(self.wallet("USFUT")["frozen"],49946)
        self.action("cancel",id=pending["id"])
        self.assertEqual(self.wallet("USFUT")["available"],51533.27)
        self.assertEqual(self.state()["positions"],[p])

    def test_mbt_new_rate_uses_actual_fill_with_short_cover_and_guards(self):
        symbol = self.btc_tick(1, 100)
        self.order(symbol, 1, "short", 2)
        self.btc_tick(2, 101)
        self.order(symbol, 1, "short", 5, protectionPrice="94000")
        self.btc_tick(3, 102, 95000)
        p = self.state()["positions"][0]
        self.assertEqual((p["avg"],p["margin"],p["pnl"]), (97490.25,6899.31,498.05))
        self.assertAlmostEqual(p["effectiveLeverage"],19500/6900)
        with self.assertRaises(ValueError):
            self.order(symbol,1,"buy",10)
        for n in (0,1.5,1251):
            with self.assertRaises(ValueError):
                self.order(symbol,1,"short",n)
        self.order(symbol,1,"cover")
        self.btc_tick(4,103,90000)
        self.assertEqual(self.wallet("USFUT")["margin"],3449.66)
        self.assertEqual(self.wallet("USFUT")["realized"],743.63)

    def test_mbt_adding_one_times_does_not_make_a_leveraged_book_agent_eligible(self):
        from types import SimpleNamespace
        import agent
        symbol = self.btc_tick(1,100)
        self.order(symbol,1,leverage=1250)
        self.btc_tick(2,101)
        self.order(symbol,1,leverage=1)
        self.btc_tick(3,102,prev=100000)
        p = self.state()["positions"][0]
        self.assertEqual(p["leverage"],1)
        self.assertTrue(p["mixedLeverage"])
        self.assertEqual(p["margin"],10009)
        job = SimpleNamespace(uid=1,market="USFUT",symbol=symbol,simulated=False)
        with self.assertRaisesRegex(agent._Halt,"无杠杆"):
            agent._snapshot(self.db,job,self.quotes)

    def test_micro_btc_partial_fills_margin_and_exact_realized_pnl(self):
        symbol = self.btc_tick(1, 100)
        order = self.order(symbol, 3, leverage=2)
        self.assertEqual(json.loads(json.dumps(order))["multiplier"], 0.1)
        self.assertEqual(self.wallet("USFUT")["frozen"], 15154.50)
        self.btc_tick(2, 101)
        wallet = self.wallet("USFUT")
        self.assertEqual((wallet["margin"], wallet["frozen"]), (5000.50, 10103))
        for table in ("sim_orders", "sim_positions"):
            row = self.db.execute(f"SELECT multiplier,multiplier_divisor FROM {table}").fetchone()
            self.assertEqual(tuple(row), (1, 10))
        engine.init(self.db)
        self.btc_tick(3, 103, 100030)
        state = json.loads(json.dumps(self.state(), allow_nan=False))
        pos = state["positions"][0]
        self.assertEqual((pos["qty"], pos["avg"], pos["multiplier"]), (3, 100030.002, .1))
        self.assertEqual((pos["margin"], pos["pnl"]), (15004.50, 0))
        self.assertEqual(state["wallets"]["USFUT"]["frozen"], 0)
        self.assertEqual(state["orders"][0]["rawPrice"], 100020)
        self.assertEqual(state["orders"][0]["price"], 100030.002)
        self.order(symbol, 2, "sell", limit=100020)
        self.btc_tick(4, 104, 100030.05)
        self.assertEqual(self.wallet("USFUT")["realized"], -7)
        self.assertEqual(self.state()["positions"][0]["margin"], 10003)
        self.btc_tick(5, 105, 100029.95)
        self.assertEqual(self.wallet("USFUT")["realized"], -9.50)
        self.assertEqual(self.state()["orders"][0]["multiplier"], .1)
        self.order(symbol, 1, "sell")
        self.btc_tick(6, 106, 100019.95)
        self.assertFalse(self.state()["positions"])
        self.assertEqual(self.state()["orders"][0]["realized"], -3.51)
        raw = self.db.execute("SELECT realized FROM sim_wallets WHERE uid=1 AND market='USFUT'").fetchone()
        self.assertEqual(Decimal(raw[0]), Decimal("-13.0011"))
        self.assertEqual(self.wallet("USFUT")["available"], 199987)

    def test_micro_btc_short_cover_mismatched_mark_and_liquidation(self):
        symbol = self.btc_tick(1, 100)
        self.order(symbol, 20, "short", 2)
        self.btc_tick(2, 120)
        self.assertEqual(self.wallet("USFUT")["margin"], 99990)
        self.btc_tick(3, 121, 95000)
        self.assertEqual(self.wallet("USFUT")["unrealized"], 9980)
        self.order(symbol, 5, "cover")
        self.btc_tick(4, 126, 95000)
        self.assertEqual(self.wallet("USFUT")["realized"], 2452.75)
        self.order(symbol, 1, "cover", limit=90000)
        self.btc_tick(5, 127, 235000, multiplier=1)
        pos = self.state()["positions"][0]
        self.assertTrue(pos["stale"])
        self.assertEqual((pos["qty"], pos["price"], pos["margin"]), (15, 95000, 74992.50))
        self.btc_tick(6, 128, 235000)
        state = self.state()
        self.assertTrue(state["wallets"]["USFUT"]["locked"])
        self.assertEqual(state["wallets"]["USFUT"]["equity"], 0)
        self.assertFalse(state["positions"])
        forced = state["orders"][0]
        self.assertEqual((forced["reason"], forced["side"], forced["qty"]), ("爆仓强平", "cover", 15))
        self.assertEqual((forced["multiplier"], forced["realized"]), (.1, -202572.75))
        self.assertEqual((forced["rawPrice"], forced["price"], forced["fee"]), (235000, 235023.50, 22.50))
        self.assertEqual(state["orders"][1]["reason"], "爆仓撤单")

    def test_micro_btc_agent_budget_applies_to_filled_and_remaining_contracts(self):
        symbol = self.btc_tick(1, 100)
        order = self.order(symbol, 2)
        self.db.execute("UPDATE sim_orders SET agent_budget='20005' WHERE id=?", (order["id"],))
        self.btc_tick(2, 101)
        self.assertEqual(self.state()["orders"][0]["filledQty"], 1)
        self.btc_tick(3, 102, 100000.01)
        result = self.state()["orders"][0]
        self.assertEqual((result["status"], result["filledQty"]), ("rejected", 1))
        self.assertIn("预算", result["reason"])

    def test_micro_btc_limit_reservation_and_partial_cancel(self):
        symbol = self.btc_tick(1, 100)
        order = self.order(symbol, 20, limit=99984.95)
        self.assertEqual(self.wallet("USFUT")["frozen"], 199999.90)
        with self.assertRaises(ValueError):
            self.order(symbol, 1)
        self.btc_tick(2, 110, 99984.50)
        s = self.state()
        self.assertEqual(s["orders"][0]["filledQty"], 10)
        self.assertEqual(s["wallets"]["USFUT"]["frozen"], 99999.95)
        self.assertEqual(s["wallets"]["USFUT"]["margin"], 99984.95)
        cancelled = self.action("cancel", id=order["id"])["order"]
        self.assertEqual((cancelled["multiplier"], cancelled["remainingQty"]), (.1, 10))
        # The 0.45 of slippage is also an unrealized loss at the current mark.
        self.assertEqual(self.wallet("USFUT")["unrealized"], -.45)
        self.assertEqual(self.wallet("USFUT")["available"], 99999.60)

    def test_btc_weekend_counter_only_rolls_at_crypto_trade_day_boundary(self):
        for micro in (False, True):
            symbol = self.btc_tick(0, 1000, micro=micro, asof="2026-12-18 16:59:59")
            self.order(symbol, 10, leverage=100)
        for stamp, volume, expected in (
                ("2026-12-18 17:10:00", 2, 2),  # Friday, next trading day starts
                ("2026-12-18 18:00:00", 3, 3),
                ("2026-12-19 19:00:00", 4, 4),
                ("2026-12-20 18:00:00", 4, 4),
                ("2026-12-21 00:00:00", 4, 4),
                ("2026-12-21 16:59:59", 5, 5),
                ("2026-12-21 17:10:00", 1, 6)):
            for micro in (False, True):
                self.btc_tick(0, volume, micro=micro, asof=stamp)
            filled = {o["symbol"]: o["filledQty"] for o in self.state()["orders"]}
            self.assertEqual(filled, {"USFUT_BTC": expected, "USFUT_MBT": expected}, stamp)

    def test_btc_integer_multiplier_upgrade_preserves_positions_and_orders(self):
        self.action("configure", market="USFUT", initial=500000)
        symbol = self.btc_tick(1, 200, micro=False)
        with self.assertRaises(ValueError):
            self.order(symbol, 1)
        self.order(symbol, 2, leverage=5)
        self.btc_tick(2, 201, micro=False)
        before = self.state()
        self.assertEqual(before["wallets"]["USFUT"]["margin"], 100010)
        self.assertEqual(before["wallets"]["USFUT"]["frozen"], 101001.50)
        for table in ("sim_orders", "sim_positions"):
            self.db.execute(f"ALTER TABLE {table} DROP COLUMN multiplier_divisor")
        engine.init(self.db)
        self.assertEqual(self.state(), before)
        self.btc_tick(3, 202, micro=False)
        self.assertEqual(self.wallet("USFUT")["margin"], 200020)
        self.btc_tick(4, 203, 100001, micro=False)
        self.assertEqual(self.wallet("USFUT")["unrealized"], -90)
        self.assertIs(type(self.state()["positions"][0]["multiplier"]), int)

    def test_fractional_units_are_restricted_to_exact_micro_contract(self):
        for market, symbol, multiplier in (
                ("USFUT", "USFUT_MBT", 1), ("USFUT", "USFUT_MBT", .01),
                ("USFUT", "USFUT_MBT", "NaN"), ("USFUT", "USFUT_BTC", .1),
                ("USFUT", "USFUT_BTC", 1), ("USFUT", "USFUT_ES", .1),
                ("USFUT", "USFUT_MBT2", .1), ("CNFUT", "USFUT_MBT", .1),
                ("USOPT", "USOPT_TEST", .1), ("US", "usTEST", .1)):
            with self.subTest(market=market, symbol=symbol, multiplier=multiplier):
                self.quote(market, 100, symbol, simulated=False)
                self.quotes[symbol]["multiplier"] = multiplier
                with self.assertRaises(ValueError):
                    self.order(symbol, 1)
        self.assertFalse(self.state()["orders"])

    def test_short_futures_multiplier_and_session_volume(self):
        def update(asof, volume, price=7000, stale=False):
            self.quote("USFUT", price, simulated=False)
            self.quotes["USFUT"].update(multiplier=50, volume=volume, asof=asof, stale=stale)
        update("2026-02-02 23:59:00", 1000)
        self.order("USFUT", 2, "short", 10)
        self.assertEqual(self.wallet("USFUT")["frozen"], 70003)
        update("2026-02-03 00:00:00", 1001)
        self.assertEqual(self.state()["positions"][0]["qty"], 1)
        update("2026-02-03 18:00:00", 1)
        self.assertEqual(self.state()["positions"][0]["qty"], 2)
        update("2026-02-03 18:01:00", 2, 9500, stale=True)
        self.assertFalse(self.wallet("USFUT")["locked"])
        update("2026-02-03 18:02:00", 3, 6990)
        self.assertEqual(self.wallet("USFUT")["unrealized"], 930)
        self.order("USFUT", 2, "cover")
        update("2026-02-03 18:03:00", 6, 6980)
        self.assertEqual(self.wallet("USFUT")["realized"], 1854.20)
        self.assertEqual(self.wallet("USFUT")["margin"], 0)


if __name__ == "__main__":
    unittest.main()
