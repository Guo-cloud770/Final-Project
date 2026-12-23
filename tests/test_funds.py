"""Budget sizing and acceptance using only isolated simulated accounts."""
from decimal import Decimal
import sqlite3
import unittest

import engine
from funds import COSTS_V1, execution_terms, size_order


class Sizing(unittest.TestCase):
    def test_amount_never_rounds_up_to_another_lot(self):
        for budget,qty in (("0",0),("1000.99",0),("1001",100),("2500.00",200),("50000",4900)):
            order = size_order(50000,"10.01",1,1,100,"amount",budget)
            self.assertEqual(order["qty"],qty)
            self.assertEqual(order["maximum"],4900)
            self.assertEqual(Decimal(order["frozen"]),Decimal("10.01")*qty)
            self.assertEqual(bool(order["error"]),not qty)

    def test_budget_keeps_fractional_margin_and_uses_exact_ledger_balance(self):
        order = size_order("3333.333333333333",100000,"0.1",3,1,"percent",10000)
        self.assertEqual(order["qty"],0)
        order = size_order("3333.333333333334",100000,"0.1",3,1,"percent",10000)
        self.assertEqual((order["qty"],order["amount"],order["budget"]),(1,"3333.33","3333.333333333334"))
        manual = size_order("3333.333333333334",100000,"0.1",3,1,"qty",1)
        self.assertEqual(manual["qty"],1)
        self.assertIsNone(manual["budget"])
        self.assertFalse(manual["error"])
        rounded_up = size_order("1000.996", "10.01", 1, 1, 100, "amount", "1001.00")
        self.assertEqual(rounded_up["qty"],0)
        self.assertTrue(rounded_up["error"])

    def test_precision_and_trading_bounds(self):
        for bad in ("", "-1", "1.555", "nan", "inf", "100001", "0", "1e3", "10,000"):
            result = size_order(100000, 2, 1, 1, 1, "amount", bad)
            self.assertTrue(result["error"],bad)
            self.assertIsNone(result["budget"])
        self.assertEqual(size_order(250000,100000,5,20,1,"amount","50000")["qty"],2)
        self.assertEqual(size_order(200000,100000,.1,4,1,"amount","7500")["qty"],3)
        self.assertEqual(size_order(500000,"0.0025",10000,5,1,"amount","15")["qty"],3)
        self.assertEqual(size_order(50000,1e-8,1,1,100,"percent",10000)["qty"],10**12)
        self.assertEqual(size_order(50000,.005,1,1,1,"qty",1)["frozen"],"0.01")
        self.assertTrue(size_order(50000,10,1,1,100,"qty",101)["error"])
        self.assertEqual(size_order(50000,10,1,1,100,"qty",500)["slider"],1000)


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        engine.init(self.db)
        engine.setup(self.db,1)
        self.q = dict(symbol="USFUT_MBT", market="USFUT", name="微型比特币期货",
                      code="MBT", price=100000, multiplier=0.1, asof="2026-12-21 10:00:00",
                      simulated=False, volume=100)
        self.quotes = {self.q["symbol"]:self.q}

    def order(self, budget, **kwargs):
        request = dict(action="order",symbol=self.q["symbol"],side="buy",type="market",qty=3,
                       leverage=4,fundBudget=budget)
        request.update(kwargs)
        return engine.action(self.db,1,request,self.quotes)

    def test_market_quote_moves_before_confirmation(self):
        costs = COSTS_V1["USFUT"]
        price = execution_terms(costs, "buy", "market", self.q["price"])["basis"]
        size = size_order(200000,price,.1,4,1,"amount","7579.50",costs,"buy")
        self.q["price"] = 100001
        with self.assertRaisesRegex(ValueError,"超过所选资金"):
            self.order(size["budget"],qty=size["qty"])
        self.assertEqual(engine.pending_symbols(self.db),set())
        self.q["price"] = 99000
        order = self.order(size["budget"],qty=size["qty"])["order"]
        self.assertEqual(order["qty"],3)
        state = engine.state(self.db,1,self.quotes)
        self.assertEqual(state["wallets"]["USFUT"]["frozen"],7503.75)
        self.assertEqual(state["wallets"]["USFUT"]["availableExact"],"192496.250000000000")

    def test_amount_guard_does_not_treat_a_low_short_limit_as_buying_power(self):
        with self.assertRaisesRegex(ValueError,"超过所选资金"):
            self.order("6754.50",side="short",type="limit",limitPrice="90000")
        self.order("6754.50",type="limit",limitPrice="90000")
        state = engine.state(self.db,1,self.quotes)
        self.assertEqual(state["wallets"]["USFUT"]["frozen"],6754.50)

    def test_invalid_money_cannot_submit_a_stale_quantity(self):
        for budget in ("",None,"-3","+", "NaN","100000000e3","7500.1234567890123",True):
            with self.assertRaises(ValueError):
                self.order(budget)
        self.assertEqual(engine.pending_symbols(self.db),set())
