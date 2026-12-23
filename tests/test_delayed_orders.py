"""Manual orders can follow a delayed session without replaying static data."""
import sqlite3
import unittest
from datetime import datetime
from unittest.mock import patch

import app
import engine
import freshness
import market


class DelayedOrders(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        engine.init(self.db)
        engine.setup(self.db, 1)
        self.db.commit()

    @staticmethod
    def price(second, volume, price=45000, delay=617, **fields):
        stamp = f"2026-12-21 05:10:{second:02d}"
        ts = datetime.fromisoformat(stamp+"-05:00").timestamp()
        q = dict(market="USFUT", symbol="USFUT_BTC", name="BTC", code="BTC=F", multiplier=5,
                 price=price, volume=volume, epoch=ts, asof=stamp, simulated=False,
                 source="Yahoo Finance · 美东时间 · 延迟行情")
        return freshness.annotate({**q, **fields}, ts+delay)

    def test_delayed_order_observes_only_new_prices_and_volume(self):
        q = self.price(1, 100)
        self.assertTrue(q["delayedMatch"])
        self.assertTrue(q["stale"])
        def book(q):
            return engine.state(self.db, 1, {q["symbol"]:q})
        payload = dict(action="order", symbol=q["symbol"], side="buy", type="limit",
                       qty=3, leverage=5, limitPrice=45100)
        engine.action(self.db, 1, payload, {q["symbol"]:q})
        for invalid in (q, self.price(1, 300), self.price(2, 100), self.price(3, 300, snapshot=True),
                        self.price(4, 108, 45200)):
            self.assertFalse(book(invalid)["positions"])
        state = book(self.price(5, 110, 44900))
        self.assertEqual((state["positions"][0]["qty"], state["positions"][0]["avg"]), (2,44904.49))
        self.assertEqual(state["orders"][0]["rawPrice"], 44900)
        self.assertEqual(state["wallets"]["USFUT"]["frozen"], 45101.50)
        self.assertEqual(book(self.price(5, 110, 44900)), state)
        self.assertEqual(book(self.price(6, 111, 45100))["orders"][0]["status"], "filled")
        payload.update(side="sell", limitPrice=44000)
        engine.action(self.db, 1, payload, {q["symbol"]:self.price(6, 111, 45100)})
        state = book(self.price(7, 113, 45000))
        self.assertEqual((state["positions"][0]["qty"], state["orders"][0]["price"]), (1,44995.50))
        self.assertEqual(state["orders"][0]["rawPrice"], 45000)

    def test_agent_and_manual_orders_have_separate_age_policies(self):
        q = self.price(1, 100, delay=1)
        payload = dict(action="order", symbol=q["symbol"], side="buy", qty=1, leverage=5)
        order = engine.action(self.db, 1, payload, {q["symbol"]:q})["order"]
        self.db.execute("UPDATE sim_orders SET agent_budget='300000' WHERE id=?", (order["id"],))
        for s in (self.price(2, 101), self.price(3, 101, delay=1)):
            self.assertFalse(engine.state(self.db, 1, {q["symbol"]:s})["positions"])
        self.assertTrue(engine.state(self.db, 1, {q["symbol"]:self.price(4, 102, delay=1)})["positions"])

    def test_twenty_minutes_inclusive_for_delayed_quote_and_each_print(self):
        for delay, eligible in ((60,False),(61,True),(600,True),(617,True),(1199,True),(1200,True),(1200.001,False),(1201,False)):
            q = self.price(1, 200, delay=delay)
            self.assertEqual(q["delayedMatch"], eligible)
            self.assertEqual(q["stale"], delay > 60)
        q = self.price(1, 100)
        symbol = q["symbol"]
        payload = dict(action="order", symbol=symbol, side="buy", qty=3, leverage=5)
        engine.action(self.db, 1, payload, {symbol:q})
        expired = self.price(2, 101, delay=1201)
        self.assertFalse(engine.state(self.db,1,{symbol:expired})["positions"])
        update = self.price(4, 103, delay=1199)
        update["executionPrints"] = [
            dict(asof=f"2026-12-21 05:10:0{i}", price=45000+i, volume=1) for i in (2,3,4)]
        order = engine.state(self.db,1,{symbol:update})["orders"][0]
        self.assertEqual((order["filledQty"],order["rawPrice"],order["price"]),(2,45003.5,45008.00035))
        final = self.price(5, 104, delay=1200)
        self.assertEqual(engine.state(self.db,1,{symbol:final})["orders"][0]["status"],"filled")

    def test_bad_or_cross_session_data_never_grants_delayed_execution(self):
        for kwargs in (dict(snapshot=True),dict(simulated=True),dict(source=""),dict(delay=-1),
                       dict(volume=None),dict(asof="2026-12-20 05:10:01"),dict(delay=86400)):
            q = self.price(1, **dict({"volume":100}, **kwargs))
            self.assertFalse(q["delayedMatch"])
        for market_id, label, zone, delay, expected in (
            ("CN", "2026-12-21 10:30:00", "+08:00", 540, True),
            ("HK", "2026-12-21 11:58:00", "+08:00", 3900, False),
            ("USFUT", "2026-12-21 12:00:00", "-05:00", 540, True),
            ("US", "2026-12-21 09:29:00", "-05:00", 540, False),
        ):
            q = dict(market=market_id, symbol="TEST", source="feed", asof=label, volume=100)
            now = datetime.fromisoformat(label+zone).timestamp()+delay
            self.assertEqual(freshness.annotate(q,now)["delayedMatch"],expected)

    def test_request_path_sees_a_lower_trade_even_if_quote_recovered(self):
        base = dict(market="HK", symbol="hk00700", code="00700", name="HK", price=101,
                    source="feed", asof="2026-12-21 10:00:00", volume=100, simulated=False)
        payload = dict(action="order", symbol=base["symbol"], simulated=False, side="buy",
                       qty=5, type="limit", limitPrice=102)
        quotes = {base["symbol"]:base}
        prints = {base["symbol"]:[dict(asof="2026-12-21 10:00:03",price=99,volume=2)]}
        ts = datetime.fromisoformat("2026-12-21 10:09:10+08:00").timestamp()
        with patch.object(market, "quotes", return_value=quotes), \
             patch.object(freshness.time, "time", return_value=ts), \
             patch.object(market, "execution_prints", return_value=prints) as read:
            started = app.process(self.db,1,payload)
            read.assert_not_called()
            self.assertEqual(started["order"]["status"], "pending")
            base.update(asof="2026-12-21 10:00:05",volume=110,price=105)
            state = app.process(self.db,1)["state"]
            read.assert_called_once()
            trade = state["orders"][0]
            self.assertEqual((trade["filledQty"],trade["rawPrice"],trade["price"]),(2,99,99.0198))
            self.assertNotIn("executionPrints", base)
