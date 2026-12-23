"""The chart reads the real book in a disposable in-memory database."""
from datetime import datetime, timedelta
import sqlite3
import unittest
from unittest.mock import patch
import app
import engine
import market
import position_trend


class PositionTrend(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA foreign_keys=ON")
        engine.init(self.db)
        for uid in (1,2):
            engine.setup(self.db,uid)
        self.now = datetime(2026,12,23,10,0,0,tzinfo=engine._BEIJING)
        self.enterContext(patch.object(engine,"_now",side_effect=lambda:self.now))
        self.enterContext(patch.object(market,"OFFLINE",True))
        self.symbol = "sh600000"
        self.quotes = {}
        self.instrument(self.symbol)

    def instrument(self, symbol, group="CN", price=10, multiplier=1):
        self.quotes[symbol] = dict(market=group, symbol=symbol, code=symbol, name="测试",
                                   price=price, volume=5000, source="fixture", simulated=False,
                                   asof="2026-12-23 10:00:00", multiplier=multiplier)

    def submit(self, side, qty, symbol=None, uid=1, **kw):
        return engine.action(self.db,uid,dict(action="order",symbol=symbol or self.symbol,
                            side=side,qty=qty,**kw),self.quotes)["order"]

    def tick(self, secs, price, delta=100, symbol=None, uid=1):
        q = self.quotes[symbol or self.symbol]
        self.now += timedelta(seconds=secs)
        stamp = datetime.fromisoformat(q["asof"])+timedelta(seconds=secs)
        q.update(volume=q["volume"]+delta,price=price,asof=stamp.isoformat(" "))
        return engine.state(self.db,uid,self.quotes)

    def view(self, uid=1, **query):
        return app.Actions().read_api(self.db,{"id":uid},"/api/position-trend",query)

    def test_ledger_split_fills_plus_partial_close_net_and_reopen(self):
        self.submit("buy",200,type="limit",limitPrice=11)
        self.tick(60,10)
        self.tick(60,11)
        first = self.view()
        cid = first["position"]["cycle"]
        self.assertEqual(first["position"]["qty"],200)
        self.assertEqual(first["position"]["feesPaid"],5)
        self.assertEqual([e["fee"] for e in first["events"]],[5,0])
        self.submit("sell",200,type="limit",limitPrice=10)
        self.tick(60,12)
        self.assertEqual(self.view()["position"]["available"],0)
        state = self.tick(60,10)
        history = self.view()
        self.assertEqual(history["positions"],[])
        self.assertEqual(len(history["closedPositions"]),1)
        old = history["position"]
        self.assertEqual((old["closeReason"],old["feesPaid"]),("平仓",10))
        # (1199.88 + 1000) - (1000.10 + 1100) - 10 = 89.78
        self.assertEqual(old["finalNet"],89.78)
        self.assertEqual(old["finalNet"],state["wallets"]["CN"]["realized"])
        self.assertEqual([e["remainingQty"] for e in history["events"]],[100,200,100,0])
        self.assertEqual(history["events"][-1]["time"],"2026-12-23 10:04:00")
        self.submit("buy",100)
        self.tick(60,10)
        self.assertNotEqual(self.view()["position"]["cycle"],cid)
        self.assertEqual(self.view(cycle=cid)["points"],history["points"])
        self.assertEqual(self.view(cycle=cid)["position"]["finalNet"],89.78)

    def test_chart_markers_per_fill_private_and_scoped_to_cycle(self):
        public={"quote":dict(self.quotes[self.symbol])}
        def detail(user):
            with patch.object(app,"ui_detail",return_value=public):
                return app.Actions().read_api(self.db,user,"/api/detail",dict(symbol=self.symbol))["trades"]
        self.submit("buy",200,type="limit",limitPrice=11)
        self.assertEqual(detail({"id":1}),[])
        self.tick(60,10)
        self.tick(10,11)
        self.submit("sell",200,type="limit",limitPrice=11)
        self.tick(50,12,200)
        marks=detail({"id":1})
        self.assertEqual([m["qty"] for m in marks],[100,100,200])
        self.assertEqual([m["side"] for m in marks],["buy","buy","sell"])
        self.assertEqual([m["time"][11:] for m in marks],["10:01:00","10:01:10","10:02:00"])
        self.assertEqual(marks[0]["price"],10.001)
        self.assertEqual(self.view(range="all")["trades"],marks)
        self.assertEqual(detail({"id":2}),[])
        self.assertEqual(detail(None),[])
        self.assertNotIn("trades",public)
        self.submit("buy",100)
        self.tick(60,10)
        self.assertEqual(len(self.view()["trades"]),1)
        self.assertEqual(len(detail({"id":1})),4)
        self.now+=timedelta(days=1)
        self.assertFalse(self.view()["trades"])
        self.assertTrue(self.view(range="all")["trades"])

    def test_old_partial_order_marker_only_for_unrecorded_remainder(self):
        self.submit("buy",200,type="limit",limitPrice=11)
        self.tick(60,10)
        position_trend.erase(self.db,1)
        engine.init(self.db)
        self.tick(60,11)
        trades=position_trend.trade_markers(self.db,1,self.symbol)
        self.assertEqual(len(trades),2)
        self.assertEqual(sum(m["qty"] for m in trades),200)
        old,=[m for m in trades if m["aggregate"]]
        self.assertEqual((old["price"],old["qty"]),(10.001,100))
        self.assertEqual(len(self.view()["trades"]),1)

    def test_beijing_timestamp_preserves_exchange_trading_day(self):
        marker=position_trend.trade_marker(dict(id=7,symbol="usAAPL",market="US",side="buy"),
            dict(kind="买入开仓",asof="2026-12-23 04:10:30",time="2026-12-23 04:10:32",price=10,qty=1))
        self.assertEqual(marker["time"],"2026-12-23 04:10:30")
        self.assertEqual(marker["tradingDay"],"2026-12-22")

    def test_real_mark_only_reconnect_backfill_and_offline_read(self):
        self.submit("buy",100)
        self.tick(60,10)
        self.tick(20,11)
        before = self.view()
        self.assertEqual([p["price"] for p in before["points"]],[10,11])
        self.now += timedelta(seconds=60)
        engine.state(self.db,1,{})
        engine.state(self.db,1,{self.symbol:dict(self.quotes[self.symbol],snapshot=True,price=20)})
        after = self.view()
        self.assertEqual(after["points"],before["points"])
        self.assertTrue(after["position"]["stale"])
        self.tick(240,12)
        rows = [dict(time=f"2026-12-23 10:0{m}:00",price=p,source="公开分钟") for m,p in
                [(0,10),(1,19),(2,11.5),(4,12.5),(5,18),(6,18)]]
        with patch.object(app,"_position_history",return_value=rows) as source:
            points = self.view()["points"]
            source.assert_called_once_with(self.symbol)
        self.assertEqual([p["price"] for p in points],[10,11,11.5,12.5,12])
        self.assertEqual([p["backfilled"] for p in points],[False,False,True,True,False])
        self.assertEqual(points[2]["pnl"],149.90)
        self.assertEqual(self.view()["points"],points)
        self.assertEqual(self.view()["position"]["price"],12)
        self.assertEqual(self.view()["position"]["qty"],100)

    def test_print_timestamp_ends_position_before_later_quote(self):
        self.submit("buy",100)
        self.tick(60,10)
        self.submit("sell",100)
        self.quotes[self.symbol]["executionPrints"] = [
            dict(asof="2026-12-23 10:01:05",price=10.05,volume=100)]
        self.tick(480,11)
        d = self.view()
        self.assertEqual(d["events"][-1]["asof"], "2026-12-23 10:01:05")
        self.assertEqual(d["events"][-1]["time"], "2026-12-23 10:09:00")
        self.assertEqual(d["position"]["price"],10.05)
        self.assertEqual(d["points"][-1]["time"], "2026-12-23 10:01:05")

    def test_cross_midnight_history_uses_previous_anchor(self):
        self.now = datetime(2026,12,22,23,57,0,tzinfo=engine._BEIJING)
        self.instrument("USFUT_MBT","USFUT",100000,.1)
        self.quotes["USFUT_MBT"]["asof"]="2026-12-22 10:57:00"
        self.submit("buy",1,"USFUT_MBT")
        self.tick(60,100000,1,"USFUT_MBT")
        self.tick(420,100002,1,"USFUT_MBT")
        rows = [dict(time="2026-12-23 00:02:00",price=100001,source="公开分钟")]
        with patch.object(app,"_position_history",return_value=rows):
            points = self.view()["points"]
        self.assertEqual([p["time"][11:] for p in points], ["00:02:00","00:05:00"])
        self.assertTrue(points[0]["backfilled"])

    def test_force_close_books_raw_cost_and_only_actual_loss_to_zero(self):
        self.instrument("USFUT_MBT","USFUT",100000,.1)
        q=self.quotes["USFUT_MBT"]
        q["asof"]="2026-12-22 21:00:00"
        self.submit("buy",100,"USFUT_MBT",leverage=10)
        self.tick(60,100000,100,"USFUT_MBT")
        self.assertEqual(self.view()["points"][0]["time"],"2026-12-23 10:01:00")
        self.assertEqual(self.view()["position"]["feesPaid"],150)
        state = self.tick(60,70000,0,"USFUT_MBT")
        wallet = state["wallets"]["USFUT"]
        self.assertTrue(wallet["locked"])
        self.assertEqual(wallet["equity"],0)
        d = self.view()
        p = d["position"]
        self.assertEqual(p["closeReason"],"爆仓强平")
        self.assertEqual(p["finalNet"],-200000)
        self.assertEqual(p["feesPaid"],300)
        self.assertEqual(p["settlementAdjustment"],100470)
        event = d["events"][-1]
        self.assertEqual((event["kind"], event["price"], event["rawPrice"]),("爆仓强平",69993,70000))
        self.assertEqual(event["time"],event["asof"])
        self.assertEqual(event["realized"],-300320)
        self.assertEqual(event["slippage"],70)
        self.now += timedelta(days=1)
        engine.state(self.db,1,{})
        self.assertEqual(self.view(range="5d")["position"]["finalNet"],-200000)

    def test_two_positions_share_only_the_excess_loss_in_their_wallet(self):
        for sym in ("a1","a2"):
            self.instrument(sym,"CNFUT",1000,1000)
            self.submit("buy",1,sym,leverage=9)
            self.tick(60,1000,1,sym)
        for q in self.quotes.values():
            q.update(asof="2026-12-23 10:03:00")
        self.quotes["a1"]["price"]=700
        self.quotes["a2"]["price"]=600
        state=engine.state(self.db,1,self.quotes)
        self.assertEqual(state["wallets"]["CNFUT"]["equity"],0)
        closed=self.view()["closedPositions"]
        self.assertEqual(len(closed),2)
        self.assertEqual(sum(p["finalNet"] for p in closed),-500000)
        self.assertTrue(all(p["settlementAdjustment"]>0 for p in closed))
        self.assertEqual(state["wallets"]["CN"]["equity"],50000)

    def test_account_access_reset_and_delete(self):
        self.submit("buy",100)
        self.tick(60,10)
        cid = self.view()["position"]["cycle"]
        other = self.view(uid=2,cycle=cid,symbol=self.symbol)
        self.assertIsNone(other["position"])
        self.assertFalse(other["events"] or other["points"])
        with self.assertRaises(app.LoginRequired):
            app.Actions().read_api(self.db,None,"/api/position-trend",{})
        for bad in (dict(cycle="0 or 1"),dict(range="forever"),dict(symbol="../")):
            with self.assertRaises(ValueError):
                self.view(**bad)
        self.db.execute("UPDATE sim_cards SET cards=3 WHERE uid=1")
        engine.action(self.db,1,dict(action="reset",market="CN"),self.quotes)
        self.assertIsNone(self.view()["position"]["finalNet"])
        self.assertEqual(self.view()["position"]["closeReason"],"账户重置")
        engine.delete_portfolio(self.db,1)
        for table in ("sim_cycles","sim_position_events","sim_marks"):
            self.assertEqual(self.db.execute("select count(*) from "+table).fetchone()[0],0)

    def test_legacy_overlapping_open_and_reserved_close_reconcile_once(self):
        self.submit("buy",400,type="limit",limitPrice=10)
        self.tick(60,10,300)
        self.submit("sell",300,type="limit",limitPrice=11)
        self.tick(60,9,100)
        self.tick(60,11,100)
        self.assertEqual(self.view()["position"]["available"],100)
        expected = self.view()["position"]["feesPaid"]
        position_trend.erase(self.db,1)
        engine.init(self.db)
        self.assertEqual(self.view()["position"]["feesPaid"],expected)
        # Upgrade a previously unresolved cycle without changing order history.
        self.db.execute("UPDATE sim_cycles SET net=NULL,fees=NULL")
        orders = self.db.execute("SELECT * FROM sim_orders").fetchall()
        engine.init(self.db)
        engine.init(self.db)
        self.assertEqual(self.db.execute("SELECT * FROM sim_orders").fetchall(),orders)
        self.assertEqual(self.view()["position"]["feesPaid"],expected)
        self.tick(60,12,200)
        self.submit("sell",100)
        state = self.tick(60,12)
        self.assertEqual(self.view()["position"]["finalNet"],state["wallets"]["CN"]["realized"])

    def test_legacy_mismatch_does_not_invent_net(self):
        self.submit("buy",100)
        self.tick(60,10)
        position_trend.erase(self.db,1)
        self.db.execute("UPDATE sim_orders SET filled_amount='1000.100000000001'")
        engine.init(self.db)
        self.assertIsNone(self.view()["position"]["feesPaid"])
        self.submit("sell",100)
        self.tick(60,10)
        self.assertIsNone(self.view()["position"]["finalNet"])

    def test_legacy_position_seed_uses_exact_stored_cost_and_commission(self):
        self.submit("buy",100)
        self.tick(60,10)
        position_trend.erase(self.db,1)
        engine.init(self.db)
        engine.init(self.db)
        self.assertEqual(len(self.view()["points"]),1)
        self.assertEqual(self.view()["position"]["feesPaid"],5)
        self.submit("sell",100)
        self.tick(60,10)
        self.assertEqual(self.view()["position"]["finalNet"],-10.20)
