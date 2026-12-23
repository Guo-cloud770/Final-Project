"""Cross-market costs, protection bounds and migration. No user data or live feeds."""
from decimal import Decimal
import sqlite3
import unittest

import engine
from funds import execution_terms, fee_for, size_order


class OrderCosts(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        engine.init(self.db)
        engine.setup(self.db, 1)
        self.quotes = {}

    def quote(self, market, mult=1, simulated=True):
        self.symbol = "TEST_" + market
        self.q = dict(market=market, symbol=self.symbol, price=100, code="TEST", name="测试",
                      simulated=simulated, asof="2026-12-21 10:00:00", volume=500, multiplier=mult)
        self.quotes[self.symbol] = self.q

    def state(self):
        return engine.state(self.db, 1, self.quotes)

    def order(self, side, qty, **kwargs):
        cmd = dict(action="order", symbol=self.symbol, side=side, qty=qty, **kwargs)
        return engine.action(self.db, 1, cmd, self.quotes)["order"]

    def test_round_trip_gross_and_net_across_all_seven_markets(self):
        # market, quantity, multiplier, price impact, fee to enter, fee to exit, protection %
        rows = [("CN", 100, 1, .01, 5, 8, 1), ("US", 5, 1, .01, .50, .50, 1),
                ("HK", 5, 1, .02, 3, 3, 1), ("CNOPT", 2, 100, .05, 4, 4, 3),
                ("CNFUT", 2, 10, .01, 6, 6, 1), ("USOPT", 2, 100, .05, 1.3, 1.3, 3),
                ("USFUT", 2, 50, .01, 3, 3, 1)]
        self.assertEqual(set(engine.CONFIG), {row[0] for row in rows})
        for market, qty, mult, impact, entry, exit_fee, pct in rows:
            with self.subTest(market=market):
                self.quote(market, mult)
                buy = self.order("buy", qty)
                self.assertEqual((buy["protectionPrice"], buy["rawPrice"], buy["price"]),
                                 (100 + pct, 100, 100 + impact))
                self.assertEqual((buy["costVersion"], buy["fee"], buy["realized"]), (1, entry, -entry))
                self.assertAlmostEqual(buy["slippage"], impact * qty * mult)
                self.assertEqual(self.q["price"], 100)
                sell = self.order("sell", qty)
                self.assertEqual((sell["fee"], sell["price"], sell["protectionPrice"]),
                                 (exit_fee, 100 - impact, 100 - pct))
                self.assertAlmostEqual(sell["realized"], -2 * impact * mult * qty - exit_fee)
                wallet = self.state()["wallets"][market]
                self.assertAlmostEqual(wallet["pnl"], -2 * impact * mult * qty - entry - exit_fee)
                self.assertEqual(wallet["available"], wallet["initial"] + wallet["pnl"])
                self.assertEqual(wallet["frozen"], 0)
                self.assertFalse(self.state()["positions"])

    def test_manual_short_and_cover_protection_binds_after_slippage(self):
        self.quote("USOPT", 100)
        self.assertEqual(self.order("short", 1, protectionPrice="99.96")["status"], "cancelled")
        self.assertEqual(self.state()["wallets"]["USOPT"]["realized"], 0)
        self.assertEqual(self.order("short", 1, protectionPrice="99.95")["price"], 99.95)
        self.assertEqual(self.order("cover", 1, protectionPrice="100.04")["status"], "cancelled")
        self.assertEqual(self.state()["positions"][0]["available"], 1)
        cover = self.order("cover", 1, protectionPrice="100.05")
        self.assertEqual((cover["price"], cover["fee"], cover["realized"]), (100.05, .65, -10.65))
        self.assertEqual(self.state()["wallets"]["USOPT"]["pnl"], -11.30)

    def test_bad_protection_cannot_weaken_a_limit_or_change_the_ledger(self):
        self.quote("USFUT", 5)
        for side, value in [("buy", v) for v in [True, 0, -1, "1e9", "Infinity", "NaN",
                                                  "100.123456789", "99.99", "1000000001"]] + [("short", 101)]:
            with self.subTest(side=side, value=value), self.assertRaisesRegex(ValueError, "保护价"):
                self.order(side, 1, protectionPrice=value)
        with self.assertRaisesRegex(ValueError, "限价"):
            self.order("buy", 1, type="limit", limitPrice=100, protectionPrice=120)
        self.assertFalse(self.state()["orders"])

    def test_full_slider_covers_fees_and_finds_last_affordable_lot(self):
        for market, cfg in engine.CONFIG.items():
            self.quote(market, 1 if cfg["maxLeverage"] == 1 else 100, simulated=False)
            costs, lot, leverage = cfg["costs"], cfg["lot"], cfg["maxLeverage"]
            cash = cfg["tiers"][0]
            with self.subTest(market=market):
                terms = execution_terms(costs, "buy", "market", self.q["price"])
                basis = terms["basis"]
                unit = basis * self.q["multiplier"]
                size = size_order(cash, basis, self.q["multiplier"], leverage, lot, "percent",
                                  10000, costs, "buy")
                qty = size["qty"]
                self.assertEqual((size["error"], size["maximum"], qty % lot), ("", qty, 0))
                for n in (qty, qty + lot):
                    needed = unit * n / leverage + fee_for(costs, "buy", unit * n, n)
                    self.assertEqual(needed <= cash, n == qty)
                with self.assertRaisesRegex(ValueError, "资金"):
                    self.order("buy", qty + lot, leverage=leverage)
                order = self.order("buy", qty, leverage=leverage, fundBudget=size["budget"])
                self.assertEqual((order["status"], order["fee"]), ("pending", 0))
                self.assertEqual(self.state()["wallets"][market]["frozen"], float(size["frozen"]))
                engine.action(self.db, 1, dict(action="cancel", id=order["id"]), self.quotes)
                self.assertEqual(self.state()["wallets"][market]["available"], cash)

    def test_legacy_pending_order_survives_schema_update_without_repricing(self):
        self.quote("CN", simulated=False)
        self.order("buy", 100)
        for col in ("cost_version", "protection_price", "fee", "raw_amount"):
            self.db.execute(f"ALTER TABLE sim_orders DROP COLUMN {col}")
        self.db.execute("ALTER TABLE sim_tape DROP COLUMN carry_raw")
        engine.init(self.db)
        engine.init(self.db)
        self.assertEqual(self.state()["wallets"]["CN"]["frozen"], 10000)
        self.q.update(volume=600, asof="2026-12-21 10:00:01", price=102)
        old = self.state()["orders"][0]
        self.assertEqual((old["price"], old["fee"], old["slippage"], old["costVersion"]), (102, 0, 0, 0))
        new = self.order("buy", 100)
        self.assertEqual((new["costVersion"], new["protectionPrice"]), (1, 103.02))

    def test_exhausted_print_cannot_cancel_a_later_order(self):
        self.quote("US", simulated=False)
        self.order("buy", 1, type="limit", limitPrice=110)
        self.order("buy", 2)
        self.q.update(volume=501, asof="2026-12-21 10:00:01", price=102)
        first, second = sorted(self.state()["orders"], key=lambda o: o["id"])
        self.assertEqual((first["status"], second["status"]), ("filled", "pending"))
        self.q.update(volume=502, asof="2026-12-21 10:00:02")
        self.assertEqual(self.state()["orders"][0]["status"], "cancelled")

    def test_fee_rounds_once_after_combining_fills(self):
        costs = engine.CONFIG["US"]["costs"]
        self.assertEqual(fee_for(costs, "buy", Decimal("5049.99"), 1), Decimal(".50"))
        self.assertEqual(fee_for(costs, "buy", Decimal("5050"), 1), Decimal(".51"))
        self.assertEqual(fee_for(costs, "buy", 0, 0), 0)
