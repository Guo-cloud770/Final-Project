"""Equity curves and chronological reconnection checks on disposable ledgers."""
from datetime import datetime, timedelta
import sqlite3
import unittest
from unittest.mock import patch

import app
import engine
import equity_history
import market


class AccountCurve(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        self.now=datetime(2026,12,23,10,0,tzinfo=engine._BEIJING)
        self.enterContext(patch.object(engine,"_now",side_effect=lambda:self.now))
        self.enterContext(patch.object(market,"OFFLINE",True))
        engine.init(self.db)
        engine.setup(self.db,1)
        engine.setup(self.db,2)
        self.quotes={}
        self.ticker="contract1"
        self.instrument(self.ticker)

    def instrument(self,s):
        self.quotes[s]=dict(symbol=s,market="CNFUT",code=s,name="测试",price=1000,volume=5000,
                            source="fixture",simulated=False,multiplier=1000,asof=self.stamp())

    def stamp(self):
        return self.now.strftime("%Y-%m-%d %H:%M:%S")

    def order(self,s=None,side="buy"):
        return engine.action(self.db,1,dict(action="order",symbol=s or self.ticker,side=side,qty=1,
                             leverage=9,type="limit",limitPrice=1000),self.quotes)["order"]

    def tick(self,secs=60,price=1000,history=None):
        self.now+=timedelta(seconds=secs)
        for q in self.quotes.values():
            q.update(asof=self.stamp(),price=price,volume=q["volume"]+1)
        return engine.state(self.db,1,self.quotes,history=history)["wallets"]["CNFUT"]

    def view(self,uid=1,**kw):
        return app.Actions().read_api(self.db,{"id":uid},"/api/position-trend",
                    dict({"scope":"account","market":"CNFUT"},**kw))

    def minutes(self,price=400):
        return [dict(time="2026-12-23 10:0"+str(i)+":00",price=p,source="分钟测试")
                for i,p in [(4,1080),(2,990),(3,price)]]

    def isolated(self):
        self.db.commit()
        with patch.object(market,"order_quotes",return_value={}):
            response=app.Actions().write_api(self.db,{"id":1},None,"/api/trade",
                dict(action="marginMode",market="CNFUT",marginMode="isolated"))
        self.assertEqual(response["state"]["wallets"]["CNFUT"]["marginMode"],"isolated")

    def test_isolated_recovery_preserves_profitable_contract_and_equity_history(self):
        self.isolated()
        self.instrument("contract2")
        self.order()
        self.order("contract2")
        self.tick()
        self.order(side="sell")
        w=self.tick(300,1020,lambda s,start:self.minutes(850 if s==self.ticker else 1300))
        self.assertFalse(w["locked"])
        self.assertEqual(w["realized"],-111117.11)
        self.assertEqual(w["unrealized"],20000)
        self.assertEqual(w["equity"],408882.89)
        state=engine.state(self.db,1,self.quotes)
        self.assertEqual([p["symbol"] for p in state["positions"]],["contract2"])
        account=self.view()
        self.assertFalse(account["account"]["liquidated"])
        event,=[p for p in account["points"] if p["kind"]=="逐仓强平"]
        self.assertTrue(event["backfilled"])
        self.assertEqual(event["equity"],688882.89)
        self.assertEqual(event["time"],"2026-12-23 10:03:00")
        self.assertEqual(event["trades"][0]["symbol"],self.ticker)
        pos=app.Actions().read_api(self.db,{"id":1},"/api/position-trend",{"symbol":self.ticker})
        self.assertEqual(pos["position"]["marginMode"],"isolated")
        self.assertEqual(pos["position"]["finalNet"],-111114.11)
        self.assertEqual(pos["events"][-1]["settlementAdjustment"],pos["position"]["settlementAdjustment"])
        self.assertEqual(0,self.db.execute("SELECT count(*) FROM sim_orders WHERE status='pending'").fetchone()[0])

    def test_unavailable_other_feed_cannot_hide_isolated_liquidation(self):
        self.isolated()
        self.instrument("contract2")
        self.order()
        self.order("contract2")
        self.tick()
        self.now+=timedelta(minutes=6)
        def sparse(s,start):
            return self.minutes(700) if s==self.ticker else None
        for _ in range(2):
            w=engine.state(self.db,1,{},history=sparse)["wallets"]["CNFUT"]
            self.assertEqual(w["realized"],-111117.11)
            self.assertFalse(w["locked"])
        self.assertTrue(self.view()["account"]["pending"])
        self.assertTrue(self.view()["account"]["incomplete"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM sim_orders WHERE reason='爆仓强平'").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT symbol FROM sim_positions").fetchone()[0],"contract2")

    def test_isolated_simultaneous_breaches_share_one_checkpoint_and_no_midnight_recharge(self):
        self.isolated()
        self.instrument("contract2")
        self.order()
        self.order("contract2")
        self.tick()
        original=self.view()["account"]["run"]
        w=self.tick(86400,1020,lambda s,start:self.minutes())
        self.assertEqual(w["equity"],277771.78)
        self.assertFalse(w["locked"])
        account=self.view()
        self.assertEqual(account["account"]["run"],original)
        self.assertEqual(len(account["points"][-1]["trades"]),2)
        self.assertTrue(w["canChangeMarginMode"])
        self.assertEqual(w["marginMode"],"isolated")
        self.assertEqual(account["points"][-1]["kind"],"逐仓强平")

    def test_isolated_late_correction_and_same_price_on_reopen_do_not_double_charge(self):
        self.isolated()
        self.order()
        self.tick()
        self.tick(240,1100,lambda *args:[])
        w=self.tick(85,1200,lambda *args:self.minutes())
        self.assertEqual(w["equity"],388885.89)
        self.tick(60,1000)
        self.order()
        self.tick()
        self.assertEqual(len(engine.state(self.db,1,self.quotes)["positions"]),1)
        self.assertEqual(len([r for r in self.view()["points"] if r["kind"]=="逐仓强平"]),1)

    def test_rebound_does_not_conceal_liquidation(self):
        self.order()
        self.tick()
        self.order(side="sell")
        before=self.view()
        self.assertEqual(before["points"][0]["equity"],500000)
        self.assertEqual(before["points"][0]["kind"],"初始资金")
        self.assertFalse(self.tick(300,1100,lambda *args:None)["locked"])
        self.assertTrue(self.view()["account"]["pending"])
        self.assertEqual(self.view()["points"],before["points"])
        self.assertTrue(self.tick(1,1100,lambda *args:self.minutes())["locked"])
        data=self.view()
        self.assertFalse(data["account"]["pending"])
        self.assertEqual([p["time"][11:] for p in data["points"]],["10:00:00","10:01:00","10:02:00","10:03:00"])
        self.assertEqual(data["points"][-1]["kind"],"爆仓强平")
        self.assertEqual(data["points"][1]["trades"][0]["side"],"buy")
        self.assertEqual(data["points"][-1]["trades"][0]["side"],"sell")
        self.assertTrue(data["points"][-1]["trades"][0]["backfilled"])
        self.assertEqual(data["points"][-1]["pnl"],-500000)
        self.assertTrue(data["points"][-1]["backfilled"])
        self.assertEqual(data["account"]["equity"],0)
        self.assertEqual(data["account"]["pct"],-100)
        details=app.Actions().read_api(self.db,{"id":1},"/api/position-trend",{"range":"all"})
        self.assertEqual(details["events"][-1]["rawPrice"],400)
        self.assertEqual(details["events"][-1]["time"],"2026-12-23 10:03:00")
        self.assertEqual(details["events"][-1]["processedAt"],"2026-12-23 10:06:01")
        self.assertEqual(details["position"]["finalNet"],-500000)
        self.assertEqual(details["points"][-1]["time"],"2026-12-23 10:03:00")
        self.assertEqual(self.db.execute("SELECT count(*) FROM sim_orders WHERE reason='爆仓撤单'").fetchone()[0],1)
        self.tick(10,1100,lambda *args:self.minutes())
        self.assertEqual(self.view(),data)
        self.assertEqual(self.view(market="USFUT")["account"]["equity"],200000)

    def test_cross_day_recovery_keeps_zero_and_restarts_on_original_next_day(self):
        self.order()
        self.tick()
        run=self.view()["account"]["run"]
        live=self.tick(86400,1100,lambda *args:self.minutes())
        self.assertFalse(live["locked"])
        self.assertEqual(live["equity"],500000)
        self.assertEqual(self.view()["account"]["started"],"2026-12-24 00:00:00")
        self.assertNotEqual(self.view()["account"]["run"],run)
        self.assertEqual(self.view(run=run)["account"]["equity"],0)
        self.assertTrue(self.view(run=run)["account"]["liquidated"])
        self.assertEqual(self.view(run=run,range="today")["points"],[])
        self.assertIsNone(self.view(uid=2,run=run)["account"])
        self.assertIsNone(self.view(market="US",run=run)["account"])
        with self.assertRaises(ValueError):
            self.view(run="1 OR 1")

    def test_late_minutes_rechecked_while_position_unchanged(self):
        self.order()
        self.tick()
        self.assertFalse(self.tick(240,1100,lambda *args:[])["locked"])
        self.assertTrue(self.view()["account"]["incomplete"])
        self.assertTrue(self.tick(80,1200,lambda *args:self.minutes())["locked"])
        data=self.view()
        self.assertEqual(data["points"][-1]["time"],"2026-12-23 10:03:00")
        self.assertEqual(data["points"][-1]["equity"],0)
        details=app.Actions().read_api(self.db,{"id":1},"/api/position-trend",{"range":"all"})
        self.assertEqual(details["position"]["price"],400)
        self.assertEqual(details["points"][-1]["price"],400)

    def test_historical_breach_even_without_live_quote_and_no_fake_trades(self):
        self.order()
        self.tick()
        self.now+=timedelta(minutes=9)
        engine.state(self.db,1,{},history=lambda *args:None)
        self.assertEqual(len(self.view()["points"]),2)
        state=engine.state(self.db,1,{},history=lambda *args:self.minutes())
        self.assertTrue(state["wallets"]["CNFUT"]["locked"])
        self.assertEqual(self.view()["account"]["equity"],0)
        self.assertEqual(len(state["orders"]),2)

    def test_mixed_portfolio_requires_matching_times_and_ignores_invalid_bars(self):
        self.instrument("contract2")
        self.order()
        self.order("contract2")
        self.tick()
        def historical(s,since):
            rows=self.minutes(400 if s==self.ticker else 1700)
            if s==self.ticker:
                rows.extend([dict(time="2026-12-23 10:05:00",price=1,source="single"),
                             dict(time="2026-12-23 10:02:00",price=1,snapshot=True),
                             dict(time="2026-12-23 10:04:00",price=1,symbol="wrong")])
            return rows
        live=self.tick(360,1010,historical)
        self.assertFalse(live["locked"])
        points=self.view()["points"]
        self.assertEqual(points[-1]["equity"],live["equity"])
        self.assertEqual([p["time"][11:16] for p in points if p["backfilled"]],["10:02","10:03","10:04"])
        self.assertTrue(self.view()["account"]["incomplete"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM sim_positions").fetchone()[0],2)

    def test_each_observation_fees_and_long_history_reset(self):
        self.order()
        one=self.tick()
        two=self.tick(4,1010)
        three=self.tick(5,1030)
        self.order(side="sell")
        closed=self.tick(5,1050)
        key=self.view()["account"]["run"]
        points=self.view()["points"]
        self.assertEqual([p["equity"] for p in points[1:4]], [w["equity"] for w in (one,two,three)])
        self.assertEqual(points[-1]["pnl"],closed["realized"])
        self.assertEqual(points[-1]["unrealized"],0)
        self.now+=timedelta(days=55)
        self.assertEqual(self.view(range="all")["points"],points)
        self.assertEqual(self.view(range="30d")["points"],[])
        detail=app.Actions().read_api(self.db,{"id":1},"/api/position-trend",{"range":"all"})
        self.assertEqual(len(detail["points"]),4)
        self.db.execute("UPDATE sim_cards SET cards=3 WHERE uid=1")
        engine.action(self.db,1,dict(action="reset",market="CNFUT",initial=1000000),{})
        self.assertEqual(self.view()["account"]["initial"],1000000)
        self.assertEqual(self.view(run=key)["account"]["pnl"],closed["realized"])
        engine.delete_portfolio(self.db,1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM sim_funding WHERE uid=1").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM sim_equity WHERE run=?",(key,)).fetchone()[0],0)
        self.assertFalse(self.db.execute("PRAGMA foreign_key_check").fetchall())

    def test_verified_pre_upgrade_intervals_never_use_current_qty_before_fill(self):
        self.order()
        self.tick()
        self.tick(300,1100)
        self.order()
        self.tick(60)
        equity_history.erase(self.db,1)
        engine.init(self.db)
        engine.init(self.db)
        with patch.object(equity_history,"public_minutes",return_value=self.minutes(970)):
            p=self.view()
            self.assertEqual(self.view()["points"],p["points"])
        self.assertTrue(p["account"]["incomplete"])
        older=[r for r in p["points"] if r["backfilled"]]
        self.assertEqual(len(older),3)
        self.assertEqual(older[0]["unrealized"],-10000)
        self.assertEqual(p["account"]["unrealized"],0)
