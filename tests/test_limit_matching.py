"""Offline regressions for orders sharing a real-volume tape."""

import sqlite3
import unittest
from datetime import datetime
from unittest.mock import patch

import engine


def stamp(second):
    return f"2026-12-21 10:00:{second:02d}"


def order(state, oid):
    return next(o for o in state["orders"] if o["id"] == oid)


class LimitMatchingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(engine, "_now", return_value=datetime(2026, 12, 21, 10)))
        self.db = self.connect()
        self.instrument("HK", "hk00700", 100)

    def connect(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        engine.init(db)
        engine.setup(db, 1)
        db.commit()
        return db

    def restart(self):
        # Reopen a persisted copy in a fresh connection.
        reopened = self.connect()
        self.db.commit()
        self.db.backup(reopened)
        self.db.close()
        self.db = reopened
        engine.init(self.db)

    def instrument(self, market, symbol, price, multiplier=1):
        self.symbol = symbol
        self.quote = dict(symbol=symbol, market=market, code=symbol, name="测试",
                          price=price, multiplier=multiplier, volume=1000, asof=stamp(0),
                          simulated=False, snapshot=False, stale=False, source="测试行情")
        self.quotes = {symbol: self.quote}

    def place(self, side, qty, limit, leverage=1):
        payload = dict(action="order", symbol=self.symbol, type="limit", side=side,
                       qty=qty, limitPrice=limit, leverage=leverage)
        return engine.action(self.db, 1, payload, self.quotes)["order"]["id"]

    def market(self, side, qty, **options):
        payload = dict(action="order", symbol=self.symbol, type="market", side=side, qty=qty,
                       **options)
        return engine.action(self.db, 1, payload, self.quotes)["order"]["id"]

    def state(self):
        return engine.state(self.db, 1, self.quotes)

    def tick(self, second, price, volume, prints=None):
        self.quote.update(asof=stamp(second), price=price, volume=volume)
        self.quote.pop("executionPrints", None)
        if prints is not None:
            self.quote["executionPrints"] = [
                dict(asof=stamp(t), price=p, volume=v) for t, p, v in prints
            ]
        return self.state()

    def test_intraperiod_crossing_marks_at_latest_quote_and_survives_restart(self):
        oid = self.place("buy", 8, 101)
        self.assertEqual(self.state()["wallets"]["HK"]["frozen"], 811)
        # Both prints in second 2 count. The baseline and future trade do not.
        state = self.tick(4, 104, 1007, [
            (0, 90, 9), (1, 103, 1), (2, 99, 2), (2, 100, 2),
            (3, 101, 1), (4, 104, 1), (5, 85, 9),
        ])
        trade = order(state, oid)
        self.assertEqual((trade["filledQty"], trade["price"], trade["lastPrice"]), (5, 99.81592, 101))
        self.assertEqual((trade["rawPrice"], trade["slippage"], trade["fee"]), (99.8, .0796, 3))
        self.assertEqual(state["wallets"]["HK"]["frozen"], 303)
        self.assertEqual(state["positions"][0]["price"], 104)
        self.assertEqual(state["wallets"]["HK"]["unrealized"], 20.92)
        self.assertEqual(self.state(), state)

        self.restart()
        self.assertEqual(self.state(), state)
        state = self.tick(6, 101, 1009, [(3, 101, 1), (4, 104, 1), (5, 103, 1), (6, 101, 1)])
        self.assertEqual(order(state, oid)["filledQty"], 6)

    def test_low_sell_limit_executes_at_better_price_and_at_limit(self):
        self.place("buy", 10, 100)
        self.tick(1, 100, 1010)
        oid = self.place("sell", 8, 98)
        self.assertEqual(self.state()["positions"][0]["available"], 2)
        state = self.tick(4, 97, 1020, [(2, 99, 2), (3, 98, 3), (4, 97, 5)])
        trade = order(state, oid)
        self.assertEqual((trade["filledQty"], trade["price"], trade["realized"]), (5, 98.39208, -11.04))
        self.assertEqual((trade["rawPrice"], trade["lastPrice"], trade["protectionPrice"]), (98.4, 98, 98))
        self.assertEqual(state["positions"][0]["qty"], 5)
        self.assertEqual(state["positions"][0]["available"], 2)
        engine.action(self.db, 1, dict(action="cancel", id=oid), self.quotes)
        self.assertEqual(self.state()["positions"][0]["available"], 5)

    def test_manual_market_guard_cancels_remainder_and_does_not_consume_breaching_print(self):
        protected = self.market("buy", 5, protectionPrice="100.05")
        following = self.place("buy", 4, 105)
        state = self.tick(1, 100, 1002, [(1, 100, 2)])
        self.assertEqual(order(state, protected)["fee"], 3)
        self.assertEqual(state["wallets"]["HK"]["frozen"], 723.15)
        self.restart()
        # The second raw price qualifies but the slipped price of 100.060008
        # exceeds the order's fixed protection. Its volume goes to the next order.
        state = self.tick(3, 99, 1006, [(2, 100.04, 3), (3, 99, 1)])
        first, other = order(state, protected), order(state, following)
        self.assertEqual((first["status"], first["filledQty"], first["remainingQty"]), ("cancelled", 2, 3))
        self.assertIn("保护", first["reason"])
        self.assertEqual((first["protectionPrice"], first["price"], first["fee"]), (100.05, 100.02, 3))
        self.assertEqual((other["status"], other["filledQty"], other["rawPrice"]), ("filled", 4, 99.78))
        self.assertEqual(state["wallets"]["HK"]["realized"], -6)
        self.assertEqual(state["wallets"]["HK"]["frozen"], 0)
        self.assertEqual(state["positions"][0]["qty"], 6)
        self.assertEqual(self.state(), state)

    def test_market_sell_guard_releases_shares_with_no_fill_or_fee(self):
        self.place("buy", 10, 100)
        self.tick(1, 100, 1010)
        oid = self.market("sell", 8)
        self.assertEqual(self.state()["positions"][0]["available"], 2)
        state = self.tick(2, 99.01, 1018, [(2, 99.01, 8)])
        trade = order(state, oid)
        self.assertEqual((trade["status"], trade["protectionPrice"]), ("cancelled", 99))
        self.assertEqual((trade["filledQty"], trade["fee"], trade["slippage"]), (0, 0, 0))
        self.assertEqual(state["positions"][0]["available"], 10)
        self.assertEqual(state["wallets"]["HK"]["realized"], -3)

    def test_fully_consumed_print_cannot_cancel_a_later_market_order(self):
        first = self.place("buy", 3, 103)
        second = self.market("buy", 1)
        state = self.tick(1, 102, 1003, [(1, 102, 3)])
        self.assertEqual(order(state, first)["filledQty"], 3)
        self.assertEqual(order(state, second)["status"], "pending")
        state = self.tick(2, 100, 1004, [(2, 100, 1)])
        self.assertEqual(order(state, second)["price"], 100.02)

    def test_each_print_goes_to_oldest_eligible_order_once(self):
        first = self.place("buy", 4, 98)
        second = self.place("buy", 5, 101)
        third = self.place("buy", 5, 101)
        # A newest-first feed must be processed in execution order.
        state = self.tick(3, 101, 1011, [(3, 101, 3), (2, 98, 5), (1, 100, 3)])
        for oid, qty, raw, price in [(first, 4, 98, 98), (second, 5, 99.8, 99.81592), (third, 2, 101, 101)]:
            with self.subTest(oid=oid):
                trade = order(state, oid)
                self.assertEqual((trade["filledQty"], trade["rawPrice"], trade["price"]), (qty, raw, price))
        self.assertEqual(state["positions"][0]["qty"], 11)

    def test_buy_and_sell_share_the_same_volume(self):
        self.place("buy", 5, 100)
        self.tick(1, 100, 1005)
        sell = self.place("sell", 2, 99)
        buy = self.place("buy", 3, 101)
        state = self.tick(2, 100, 1008, [(2, 100, 3)])
        self.assertEqual(order(state, sell)["filledQty"], 2)
        self.assertEqual(order(state, buy)["filledQty"], 1)
        self.assertEqual(state["positions"][0]["qty"], 4)

    def test_presence_of_prints_disables_last_price_estimation(self):
        oid = self.place("buy", 10, 100)
        self.assertEqual(order(self.tick(1, 99, 1010, []), oid)["filledQty"], 0)
        state = self.tick(3, 99, 1020, [(2, 103, 4), (4, 99, 5)])
        self.assertEqual(order(state, oid)["filledQty"], 0)
        # A feed without the key can use only this new increment.
        trade = order(self.tick(4, 98, 1022), oid)
        self.assertEqual((trade["filledQty"], trade["rawPrice"], trade["price"]), (2, 98, 98.0196))

    def test_cumulative_volume_caps_prints_and_cannot_be_reused(self):
        oid = self.place("buy", 10, 100)
        state = self.tick(1, 99, 1003, [(1, 99, 10)])
        self.assertEqual(order(state, oid)["filledQty"], 3)
        state = self.tick(2, 99, 1003, [(2, 99, 2)])
        self.assertEqual(order(state, oid)["filledQty"], 3)
        state = self.tick(3, 101, 1005, [(1, 99, 10), (2, 99, 2), (3, 101, 2)])
        self.assertEqual(order(state, oid)["filledQty"], 3)
        state = self.tick(4, 99, 1006, [(4, 99, 1)])
        self.assertEqual(order(state, oid)["filledQty"], 4)
        # Prints above this order's limit also count towards the volume cap.
        state = self.tick(6, 99, 1008, [(5, 101, 2), (6, 99, 2)])
        self.assertEqual(order(state, oid)["filledQty"], 4)

    def test_cn_shares_fill_in_whole_lots(self):
        self.instrument("CN", "sh600000", 10)
        oid = self.place("buy", 200, 10)
        state = self.tick(2, 10, 1150, [(1, 10, 100), (2, 10, 50)])
        self.assertEqual(order(state, oid)["filledQty"], 100)
        state = self.tick(3, 10, 1200, [(3, 10, 50)])
        self.assertEqual(order(state, oid)["filledQty"], 200)

    def test_cn_odd_lot_keeps_cost_across_polls_and_restart(self):
        self.instrument("CN", "sh600000", 10)
        oid = self.place("buy", 100, 10)
        state = self.tick(1, 9, 1050, [(1, 9, 50)])
        self.assertEqual(order(state, oid)["filledQty"], 0)
        self.assertEqual(state["positions"], [])
        self.assertEqual(self.state(), state)
        self.restart()
        self.assertEqual(self.state(), state)
        state = self.tick(2, 10, 1100, [(1, 9, 50), (2, 10, 50)])
        trade = order(state, oid)
        self.assertEqual((trade["filledQty"], trade["price"], trade["lastPrice"]), (100, 9.50045, 10))
        self.assertEqual((trade["rawPrice"], trade["slippage"], trade["fee"]), (9.5, .045, 5))
        position = state["positions"][0]
        self.assertEqual((position["qty"], position["avg"], position["pnl"]), (100, 9.50045, 49.96))
        self.assertEqual(state["wallets"]["CN"]["margin"], 950.05)

    def test_cn_mixed_print_sale_realizes_weighted_proceeds(self):
        self.instrument("CN", "sh600000", 10)
        self.place("buy", 100, 10)
        self.tick(1, 10, 1100)
        oid = self.place("sell", 100, 9)
        state = self.tick(3, 10, 1200, [(2, 9, 50), (3, 10, 50)])
        trade = order(state, oid)
        self.assertEqual((trade["price"], trade["lastPrice"], trade["realized"]), (9.4995, 9.999, -55.05))
        self.assertEqual((trade["rawPrice"], trade["slippage"], trade["fee"]), (9.5, .05, 5))
        self.assertEqual(state["wallets"]["CN"]["realized"], -60.05)
        self.assertEqual(state["positions"], [])

    def test_cn_partial_commission_on_both_sides_uses_actual_cumulative_turnover(self):
        self.instrument("CN", "sh600000", 100)
        buy = self.place("buy", 300, 100)
        self.assertEqual(self.state()["wallets"]["CN"]["frozen"], 30009)
        state = self.tick(3, 100, 1215, [(1, 98, 25), (2, 99, 40), (3, 100, 150)])
        trade = order(state, buy)
        self.assertEqual((trade["filledQty"], trade["rawPrice"], trade["price"]), (200, 99.55, 99.553205))
        self.assertEqual((trade["slippage"], trade["fee"]), (.641, 5.97))
        self.assertEqual(state["wallets"]["CN"]["frozen"], 10003)
        self.restart()
        # The remaining 15 shares were at the limit. The next 85 print just
        # below it and the simulated slippage cannot exceed that limit.
        state = self.tick(4, 99.999, 1300, [(4, 99.999, 85)])
        trade = order(state, buy)
        self.assertEqual((trade["filledQty"], trade["lastPrice"], trade["fee"]), (300, 100, 8.97))
        self.assertEqual((trade["rawPrice"], trade["price"], trade["slippage"]), (99.69971667, 99.70213667, .726))
        self.assertEqual(state["wallets"]["CN"]["available"], 20080.39)
        sell = self.place("sell", 300, 100)
        state = self.tick(5, 100, 1400, [(5, 100, 100)])
        self.assertEqual(order(state, sell)["fee"], 8)
        state = self.tick(6, 101, 1600, [(6, 101, 200)])
        trade = order(state, sell)
        self.assertEqual((trade["price"], trade["fee"], trade["realized"]), (100.65993333, 24.16, 263.18))
        self.assertEqual(state["wallets"]["CN"]["available"], 50254.21)
        self.assertFalse(state["positions"])

    def test_cancelled_market_order_does_not_charge_or_transfer_unfilled_odd_lot(self):
        self.instrument("CN", "sh600000", 100)
        first = self.market("buy", 100)
        next_order = self.place("buy", 100, 102)
        self.tick(1, 100, 1050, [(1, 100, 50)])
        state = self.tick(2, 102, 1100, [(2, 102, 50)])
        trade = order(state, first)
        self.assertEqual((trade["status"], trade["filledQty"], trade["fee"]), ("cancelled", 0, 0))
        self.assertFalse(state["positions"])
        state = self.tick(3, 102, 1150, [(3, 102, 50)])
        self.assertEqual(order(state, next_order)["filledQty"], 100)
        self.assertEqual(state["wallets"]["CN"]["realized"], -5)

    def test_short_reserves_higher_of_reference_and_limit_per_remaining_contract(self):
        self.instrument("USFUT", "USFUT_ES", 100, multiplier=50)
        with self.assertRaisesRegex(ValueError, "资金不足"):
            self.place("short", 201, 90, leverage=5)
        low = self.place("short", 2, 90, leverage=5)
        high = self.place("short", 3, 110, leverage=5)
        self.assertEqual(self.state()["wallets"]["USFUT"]["frozen"], 5307.50)
        state = self.tick(2, 85, 1002, [(1, 100, 1), (2, 85, 1)])
        self.assertEqual(order(state, low)["filledQty"], 1)
        self.assertEqual(order(state, high)["filledQty"], 0)
        self.assertEqual(state["wallets"]["USFUT"]["frozen"], 4306)
        self.assertEqual(state["wallets"]["USFUT"]["margin"], 999.90)
