"""Black-box checks of per-wallet margin selection and contract loss limits."""
from datetime import datetime, timedelta, timezone
import sqlite3
import unittest
from unittest.mock import patch

import engine


BTC = "USFUT_BTC"
MBT = "USFUT_MBT"
DERIVATIVES = ("CNOPT", "CNFUT", "USOPT", "USFUT")


class MarginModeTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.now = datetime(2026, 12, 21, 23, tzinfo=timezone(timedelta(hours=8)))
        self.enterContext(patch.object(engine, "_now", side_effect=lambda: self.now))
        engine.init(self.db)
        for uid in (1, 2):
            engine.setup(self.db, uid)
        self.quotes = {}
        self.quote(BTC, 40000, 5)
        self.quote(MBT, 40000, 0.1)

    def quote(self, symbol, price, units, market="USFUT", *, live=False):
        self.quotes[symbol] = dict(symbol=symbol, code=symbol, name="测试", price=price,
                                   multiplier=units, market=market, simulated=not live,
                                   source="fixture", volume=100, asof="2026-12-21 10:00:00")

    def tick(self, symbol, price, volume=0):
        self.now += timedelta(seconds=1)
        quote = self.quotes[symbol]
        quote.update(price=price, volume=quote["volume"] + volume,
                     asof=(self.now - timedelta(hours=13)).strftime("%Y-%m-%d %H:%M:%S"))
        return self.state()

    def state(self, uid=1):
        return engine.state(self.db, uid, self.quotes)

    def wallet(self, market="USFUT", uid=1):
        return self.state(uid)["wallets"][market]

    def mode(self, value, market="USFUT"):
        return engine.action(self.db, 1, dict(action="marginMode", market=market,
                                               marginMode=value), self.quotes)

    def order(self, symbol=BTC, qty=1, side="buy", leverage=20, limit=None, **kwargs):
        payload = dict(action="order", symbol=symbol, qty=qty, side=side, leverage=leverage,
                       type="limit" if limit is not None else "market", limitPrice=limit, **kwargs)
        return engine.action(self.db, 1, payload, self.quotes)["order"]

    def test_independent_modes_survive_setup_and_do_not_transfer_money(self):
        balances = self.state()["wallets"]
        for market in DERIVATIVES:
            self.assertEqual(balances[market]["marginMode"], "cross")
            self.assertTrue(balances[market]["canChangeMarginMode"])
        self.mode("isolated")
        for market in DERIVATIVES[:-1]:
            self.assertEqual(self.wallet(market)["marginMode"], "cross")
            self.mode("isolated", market)
        self.mode("cross", "CNFUT")
        self.db.commit()
        engine.init(self.db)
        engine.setup(self.db, 1)
        for market in DERIVATIVES:
            w = self.wallet(market)
            self.assertEqual(w["marginMode"], "cross" if market == "CNFUT" else "isolated")
            self.assertEqual(w["equity"], balances[market]["initial"])
            self.assertEqual(self.wallet(market, uid=2)["marginMode"], "cross")

    def test_invalid_modes_stocks_and_stale_order_form(self):
        for market in ("CN", "US", "HK"):
            self.assertFalse(self.wallet(market)["canChangeMarginMode"])
            with self.assertRaises(ValueError):
                self.mode("isolated", market)
        for value in ("", "bad", None, True, []):
            with self.assertRaises(ValueError):
                self.mode(value)
        with self.assertRaises(ValueError):
            self.mode("isolated", "unknown")
        self.mode("isolated")
        with self.assertRaises(ValueError):
            self.order(marginMode="cross")
        self.assertEqual(self.state()["orders"], [])
        self.assertTrue(self.wallet()["canChangeMarginMode"])

    def test_pending_order_and_open_position_prevent_switch_but_history_does_not(self):
        self.mode("isolated")
        pending = self.order(limit=35000, marginMode="isolated")
        self.assertEqual((pending["status"], pending["marginMode"]), ("pending", "isolated"))
        self.assertFalse(self.wallet()["canChangeMarginMode"])
        with self.assertRaises(ValueError):
            self.mode("cross")
        self.mode("isolated", "CNOPT")
        engine.action(self.db, 1, dict(action="cancel", id=pending["id"]), self.quotes)
        self.assertTrue(self.wallet()["canChangeMarginMode"])
        self.order()
        self.assertEqual(self.state()["positions"][0]["marginMode"], "isolated")
        self.assertFalse(self.wallet()["canChangeMarginMode"])
        with self.assertRaises(ValueError):
            self.mode("cross")
        with self.assertRaises(ValueError):
            self.order(side="sell", marginMode="cross")
        self.order(side="sell")
        self.mode("cross")
        self.assertTrue(all(o["marginMode"] == "isolated" for o in self.state()["orders"]))
        self.assertEqual(self.order()["marginMode"], "cross")

    def test_default_cross_uses_whole_wallet_and_locked_wallet_can_prepare_next_day(self):
        self.order(qty=4)
        self.assertEqual(self.wallet()["margin"], 40004)
        self.tick(BTC, 35000)
        self.assertEqual(self.wallet()["equity"], 99914)
        self.assertEqual(self.state()["positions"][0]["qty"], 4)
        self.tick(BTC, 29000)
        self.assertTrue(self.wallet()["locked"])
        self.assertEqual(self.wallet()["equity"], 0)
        self.assertTrue(self.wallet()["canChangeMarginMode"])
        self.mode("isolated")
        self.assertTrue(self.wallet()["locked"])
        with self.assertRaises(ValueError):
            self.order()
        self.now += timedelta(hours=2)
        self.assertEqual(self.wallet()["equity"], 200000)
        self.assertFalse(self.wallet()["locked"])
        self.assertEqual(self.wallet()["marginMode"], "isolated")
        self.assertTrue(all(o["marginMode"] == "cross" for o in self.state()["orders"]))

    def test_all_derivatives_cap_loss_at_reserved_margin_plus_entry_fee(self):
        for market, entry_fee in (("CNOPT", 2), ("CNFUT", 3), ("USOPT", 0.65), ("USFUT", 1.5)):
            with self.subTest(market=market):
                self.mode("isolated", market)
                start = self.wallet(market)["initial"]
                self.quote(market, 100, 100, market)
                self.order(market, leverage=5, limit=100)
                self.assertEqual(self.wallet(market)["margin"], 2000)
                self.tick(market, 50)
                w = self.wallet(market)
                self.assertEqual(w["equity"], start - 2000 - entry_fee)
                self.assertEqual(w["margin"], 0)
                self.assertFalse(w["locked"])
                self.assertTrue(w["canChangeMarginMode"])

    def test_live_long_gap_preserves_actual_execution_and_other_contract(self):
        self.mode("isolated")
        self.quote(BTC, 40000, 5, live=True)
        self.order(qty=4)
        self.tick(BTC, 40000, 4)
        # A pending close and an addition both become invalid on liquidation.
        sell = self.order(side="sell", limit=48000)
        add = self.order(limit=20000)
        self.order(MBT)
        unrelated = self.order(MBT, limit=22000)
        other = next(p for p in self.state()["positions"] if p["symbol"] == MBT)
        before = self.wallet("CNFUT")
        s = self.tick(BTC, 35000)
        self.assertEqual(s["positions"], [other])
        by_id = {o["id"]:o for o in s["orders"]}
        self.assertEqual(by_id[sell["id"]]["status"], "cancelled")
        self.assertEqual(by_id[add["id"]]["status"], "cancelled")
        self.assertEqual(by_id[unrelated["id"]], unrelated)
        forced, = [o for o in s["orders"] if o["symbol"] == BTC and o["side"] == "sell"
                   and o["status"] == "filled"]
        self.assertEqual((forced["marginMode"], forced["filledQty"]), ("isolated", 4))
        self.assertEqual((forced["rawPrice"], forced["price"], forced["fee"]), (35000, 34996.5, 6))
        # Gross -100150, closing fee 6. Refund the loss beyond 40004.
        self.assertEqual(forced["realized"], -100156)
        self.assertEqual(forced["settlementAdjustment"], 60152)
        self.assertEqual(forced["settledRealized"], -40004)
        self.assertEqual(s["wallets"]["USFUT"]["realized"], -40004 - 6 - 1.5)
        self.assertFalse(s["wallets"]["USFUT"]["locked"])
        self.assertEqual(self.wallet("CNFUT"), before)
        self.assertEqual(self.wallet(uid=2)["equity"], 200000)
        self.assertEqual(self.order()["status"], "pending")

    def test_live_micro_short_real_cover_and_credit_only_once(self):
        self.mode("isolated")
        self.quote(MBT, 40000, 0.1, live=True)
        self.order(MBT, 10, "short", 5)
        self.tick(MBT, 40000, 10)
        self.assertEqual(self.wallet()["margin"], 7999.2)
        s = self.tick(MBT, 50000)
        forced, = [o for o in s["orders"] if o["side"] == "cover"]
        self.assertEqual((forced["rawPrice"], forced["price"], forced["fee"]), (50000, 50005, 15))
        self.assertEqual(forced["realized"], -10024)
        self.assertEqual(forced["settlementAdjustment"], 2024.8)
        self.assertEqual(forced["settledRealized"], -7999.2)
        self.assertEqual(self.wallet()["equity"], 191985.8)
        self.assertEqual(self.state()["orders"], s["orders"])
        self.assertEqual(self.wallet()["available"], 191985.8)

    def test_mixed_leverage_partial_close_and_remaining_cap(self):
        self.mode("isolated")
        self.order(MBT, 2, leverage=20)
        self.order(MBT, 2, leverage=5)
        self.assertEqual(self.wallet()["margin"], 2000.2)
        self.order(MBT, 1, "sell")
        self.assertEqual(self.wallet()["realized"], -8.3)
        self.assertEqual(self.wallet()["margin"], 1500.15)
        self.tick(MBT, 37000)
        self.assertEqual(self.state()["positions"][0]["qty"], 3)
        self.assertEqual(self.wallet()["unrealized"], -901.2)
        self.assertEqual(self.wallet()["available"], 198491.55)
        self.tick(MBT, 34000)
        self.assertEqual(self.wallet()["equity"], 198491.55)
        self.assertEqual(self.wallet()["available"], 198491.55)
        self.assertEqual(self.state()["positions"], [])

    def test_voluntary_partial_close_near_zero_caps_closing_costs(self):
        self.mode("isolated")
        self.order(qty=2)
        self.tick(BTC, 38004)
        # The mark leaves $1 per contract. Only real execution incurs exit costs.
        self.assertEqual(self.state()["positions"][0]["qty"], 2)
        close = self.order(side="sell")
        self.assertEqual((close["price"], close["fee"]), (38000.1996, 1.5))
        self.assertEqual((close["realized"], close["settlementAdjustment"], close["settledRealized"]),
                         (-10020.50, 19.50, -10001))
        self.assertEqual(self.wallet()["realized"], -10004)
        self.assertEqual(self.wallet()["margin"], 10001)
        self.assertEqual(self.wallet()["equity"], 179996)
        self.tick(BTC, 38003.8)
        self.assertFalse(self.state()["positions"])
        self.assertEqual(self.wallet()["equity"], 179995)

    def test_isolated_locks_if_all_funds_were_committed(self):
        self.mode("isolated")
        self.tick(BTC, 79999.4)
        self.order(leverage=2, limit=79999.4)
        self.assertEqual(self.wallet()["margin"], 199998.5)
        self.assertEqual(self.wallet()["available"], 0)
        self.assertFalse(self.wallet()["locked"])
        s = self.tick(BTC, 39000)
        self.assertEqual(s["wallets"]["USFUT"]["equity"], 0)
        self.assertTrue(s["wallets"]["USFUT"]["locked"])
        self.assertEqual(len(s["orders"]), 2)
        self.assertEqual(s["positions"], [])
