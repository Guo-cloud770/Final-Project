"""Offline desktop position charts. No real profiles, orders or network."""
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine import CONFIG


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop only")
class NativeTrendTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", PAPER_OFFLINE="1"))
        from PySide6.QtWidgets import QApplication
        from native_trade import TradePage
        self.qt = QApplication.instance() or QApplication([])
        self.request = Mock()
        self.host = SimpleNamespace(session={"config":CONFIG}, request=self.request, notice=self.fail)
        self.page = TradePage(self.host)
        self.addCleanup(self.page.close)
        self.page.resize(960,680)
        self.page.show()
        self.page.timer.stop()
        self.point = dict(price=10.3, qty=100, avg=10, margin=1000,
                          time="2026-12-23 10:30:01", pnl=30, pct=3, revision=1)
        self.cn = dict(self.point, code="TEST", symbol="shTEST", market="CN", cycle="1",
                       side="long", stale=False, asof=self.point["time"], name="示例",
                       available=100, leverage=1)
        self.us = dict(self.cn, market="US", symbol="usTEST", cycle="2")
        self.closed = dict(self.cn, closed=True, cycle="3", closedAt="2026-12-23 10:30:02",
                           closeReason="爆仓强平", finalNet=-27.5, feesPaid=10, settlementAdjustment=7.5)
        self.event = dict(kind="爆仓强平",time=self.closed["closedAt"],asof=self.cn["asof"],
                          price=10.29, rawPrice=10.3, fee=5, realized=-30,
                          remainingQty=0, qty=100, orderId=5, slippage=1.0)

    def open(self, positions=()):
        self.page.state = dict(positions=positions)
        self.page._ledger()
        self.assertTrue(self.page.trend_button.isVisible())
        self.page.trend_button.click()
        self.dialog = self.page.trend_dialog
        self.addCleanup(self.page.reset_session)
        self.assertTrue(self.dialog.isVisible())
        self.assertTrue(self.dialog.timer.isActive())
        self.assertEqual(self.dialog.timer.interval(),5000)
        self.assertEqual(self.request.call_args.args[0],"/api/position-trend")

    def respond(self, **kwargs):
        data = dict(positions=[self.us,self.cn], closedPositions=[self.closed], position=self.cn,
                    range="today", points=[self.point], events=[])
        data.update(kwargs)
        self.request.call_args.args[2](data)

    def account(self, **kwargs):
        first = dict(market="CN",name="A股",currency="CNY",run="10",started="2026-11-01 09:30:00",
                     ended="2026-12-23 11:00:00",reason="爆仓强平",initial=50000)
        latest = dict(first,run="11",started="2026-12-24 09:30:00",ended="",reason="")
        us = dict(latest,market="US",run="12",currency="USD",name="美股",initial=100000)
        current = dict(first,equity=0,pnl=-50000,pct=-100,realized=-50000,unrealized=0,
                       asof=first["ended"],liquidated=True,pending=True,incomplete=True)
        initial = dict(time=first["started"],kind="初始资金",equity=50000,pnl=0,pct=0,
                       realized=0,unrealized=0,source="账户记录")
        quote = dict(initial,time="2026-12-23 10:59:51",kind="估值",equity=9000,pnl=-41000,pct=-82,
                     realized=-10,unrealized=-40990,breakBefore=True,source="公开行情")
        final = dict(initial,time=first["ended"],kind="爆仓强平",equity=0,pnl=-50000,pct=-100,
                     realized=-50000,backfilled=True,source="历史分钟")
        data = dict(scope="account",account=current,accounts=[latest,first,us],
                    range="all",points=[initial,quote,final])
        data.update(kwargs)
        self.request.call_args.args[2](data)
        return data

    def test_full_account_from_empty_ledger_and_liquidation_detail(self):
        self.open()
        d = self.dialog
        previous = self.request.call_args.args[2]
        d.scope_buttons["account"].click()
        self.assertEqual(self.request.call_args.args[1],dict(market="CN",range="all",scope="account"))
        self.assertEqual(d.range_buttons["all"].text(),"初始资金以来")
        self.account()
        previous(dict(position=self.cn,range="today"))
        self.assertEqual(d.chart.series,"equity")
        self.assertEqual(d.chart.initial,50000)
        self.assertEqual(d.chart.segments,[(0,1),(1,3)])
        self.assertEqual(d.values["equity"].text(),"0.00")
        self.assertEqual(d.values["pct"].text(),"-100.00%")
        self.assertIn("归零",d.stamp.text())
        self.assertIn("补录 1 条",d.note.text())
        self.assertIn("正在补查",d.note.text())
        self.assertIn("缺失",d.note.text())
        self.assertEqual(d.picker.currentIndex(),1)
        d.resize(695,510)
        self.qt.processEvents()
        for k in ("pnl","pct","equity"):
            d.metric_buttons[k].click()
            self.assertEqual(d.chart.series,k)
            d.chart.pointer = d.chart._x(2)
            d.grab()
        d.history.click()
        records = d.records
        model = records.grid.model()
        self.assertEqual(model.rowCount(),3)
        self.assertEqual(model.index(0,1).data(),"爆仓强平 · 补录")
        self.assertEqual(model.index(0,2).data(),"0.00")
        self.assertEqual(model.index(0,7).data(),"历史分钟")
        self.assertEqual(model.index(2,1).data(),"初始资金")
        records.grab()
        self.page.reset_session()
        self.assertFalse(records.isVisible())
        self.assertEqual(model.rowCount(),0)
        self.assertFalse(d.chart.points)
        self.assertFalse(d.picker.count())

    def test_single_instrument_labels_executions_and_groups_for_hover_and_click(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from native_ui import DOWN, UP
        self.open([self.cn])
        d = self.dialog
        buy = dict(time=self.point["time"],symbol=self.cn["symbol"],price=10,qty=100,side="buy",
                   kind="买入开仓",orderId=1)
        partial = dict(buy,price=10.02,qty=200)
        sell = dict(buy,side="sell",kind="卖出平仓",orderId=2,price=11)
        self.respond(trades=[buy,partial,sell,dict(buy,qty=0),dict(buy,side="cancel")])
        self.qt.processEvents()
        chart = d.chart
        d.metric_buttons["price"].click()
        chart.grab()
        self.assertEqual(chart.trades,[buy,partial,sell])
        self.assertLess(chart._bounds[0],buy["price"])
        self.assertGreater(chart._bounds[1],sell["price"])
        self.assertEqual(len(chart.badges),2)
        buys, sells = chart.badges
        self.assertEqual(buys[1],[buy,partial])
        self.assertEqual(sells[1],[sell])
        self.assertFalse(buys[0].intersects(sells[0]))
        center = buys[0].center().toPoint()
        QTest.mouseMove(chart,center)
        chart.grab()
        QTest.mouseClick(chart,Qt.LeftButton,pos=center)
        model = d.executions.grid.model()
        self.assertEqual(model.rowCount(),2)
        self.assertEqual(model.index(0,2).data(),"B 买入开仓")
        self.assertEqual(model.index(0,2).data(Qt.ForegroundRole).name(),UP)
        self.assertEqual(model.index(0,3).data(),"200")
        self.assertEqual(model.index(0,4).data(),"10.02")
        self.assertEqual(model.index(1,4).data(),"10")
        d.executions.close()
        d.trade_button.click()
        model = d.executions.grid.model()
        self.assertEqual(model.rowCount(),3)
        self.assertEqual(model.index(0,2).data(),"S 卖出平仓")
        self.assertEqual(model.index(0,2).data(Qt.ForegroundRole).name(),DOWN)
        self.page.reset_session()
        self.assertFalse(chart.trades)
        self.assertFalse(chart.badges)
        self.assertEqual(model.rowCount(),0)

    def test_account_trades_short_and_cover_liquidation_are_scoped_to_current_run(self):
        self.open()
        d = self.dialog
        d.scope_buttons["account"].click()
        rows = [dict(row) for row in self.account()["points"]]
        trades = [dict(time=rows[1]["time"],symbol="TEST1",price=15.5,qty=100,side="short",
                       kind="卖出开空",orderId=1),
                  dict(time=rows[2]["time"],symbol="TEST1",price=22.3,qty=100,side="cover",
                       kind="爆仓强平",orderId=2),
                  dict(time=rows[2]["time"],symbol="TEST2",price=42.1,qty=500,side="sell",
                       kind="爆仓强平",orderId=3)]
        rows[1]["trades"] = trades[:1]
        rows[2]["trades"] = trades[1:]
        d.refresh()
        self.account(points=rows)
        self.qt.processEvents()
        d.chart.grab()
        self.assertEqual(d.chart.anchors,[(1,trades[0]),(2,trades[1]),(2,trades[2])])
        self.assertTrue(d.trade_button.isVisible())
        self.assertEqual(sum(len(group) for _,group in d.chart.badges),3)
        d.trade_button.click()
        model = d.executions.grid.model()
        self.assertEqual(model.index(0,2).data(),"S 卖出平仓 · 强平")
        self.assertEqual(model.index(1,2).data(),"B 买入平空 · 强平")
        self.assertEqual(model.index(1,0).data(),trades[1]["time"])
        self.assertEqual(model.index(2,2).data(),"S 卖出开空")
        d.executions.close()
        d.picker.setCurrentIndex(0)
        self.assertFalse(d.chart.anchors)
        self.assertFalse(d.trade_button.isVisible())

    def test_trade_refresh_with_identical_quotes_never_moves_a_fill_to_a_different_second(self):
        self.open()
        self.respond()
        d = self.dialog
        buy = dict(time=self.point["time"],symbol=self.cn["symbol"],price=10,qty=100,side="buy",
                   kind="买入开仓",orderId=1)
        d.refresh()
        self.respond(trades=[buy,dict(buy,time="2026-12-23 10:30:02")])
        self.assertEqual(d.chart.anchors,[(0,buy)])
        self.assertEqual(len(d.chart.trades),2)
        d.refresh()
        self.respond(trades=[])
        self.assertFalse(d.chart.trades)
        self.assertFalse(d.chart.anchors)
        self.assertFalse(d.trade_button.isVisible())

    def test_account_switching_isolates_currency_run_and_range(self):
        self.open([self.cn])
        d = self.dialog
        self.respond()
        d.range_buttons["all"].click()
        self.assertEqual(self.request.call_args.args[1],dict(symbol="shTEST",cycle="1",range="all"))
        self.respond(range="all")
        d.metric_buttons["price"].click()
        d.scope_buttons["account"].click()
        data = self.account()
        d.picker.setCurrentIndex(0)
        self.assertEqual(self.request.call_args.args[1],dict(market="CN",run="11",scope="account",range="all"))
        self.assertFalse(d.chart.points)
        old = self.request.call_args.args[2]
        d.picker.setCurrentIndex(2)
        d.range_buttons["5d"].click()
        self.assertEqual(self.request.call_args.args[1],dict(market="US",run="12",scope="account",range="5d"))
        point = dict(data["points"][0],equity=100000)
        account = dict(data["accounts"][2],equity=100000,pct=0,pnl=0,realized=0,unrealized=0,asof=point["time"])
        self.account(account=account,points=[point],range="5d")
        old(data)
        self.assertEqual(d.chart.unit,"USD")
        self.assertEqual(d.chart.points,[point])
        d.refresh()
        self.request.call_args.kwargs["on_error"]("离线")
        self.assertEqual(d.chart.points,[point])
        d.scope_buttons["position"].click()
        self.assertEqual(self.request.call_args.args[1],dict(symbol="shTEST",cycle="1",range="all"))
        self.respond(range="all")
        self.assertEqual(d.chart.series,"price")
        self.assertEqual(d.chart.unit,"CNY")
        self.assertEqual(d.range_buttons["all"].text(),"持仓以来")
        d.scope_buttons["account"].click()
        self.assertEqual(self.request.call_args.args[1],dict(market="US",run="12",scope="account",range="5d"))

    def test_every_timestamp_and_same_second_events_remain_browsable(self):
        self.open()
        d = self.dialog
        d.scope_buttons["account"].click()
        data = self.account()
        point = data["points"][1]
        rows = [dict(point,breakBefore=False,kind="成交") for _ in range(3100)]
        rows[55]["equity"] = 200000
        rows[54]["equity"] = 10
        self.account(points=rows)
        self.assertEqual(d.chart.points,rows)
        indices = list(d.chart._line_indices(0,len(rows),[p["equity"] for p in rows],1))
        self.assertEqual(indices,[0,54,55,3099])
        d.grab()
        d.history.click()
        model = d.records.grid.model()
        self.assertEqual(model.rowCount(),3100)
        self.assertEqual(model.index(3044,2).data(),"200,000.00")
        self.assertEqual(model.index(3045,2).data(),"10.00")
        d.refresh()
        self.account()
        self.assertEqual(model.rowCount(),3)

    def test_empty_then_first_point_and_newest_holdings(self):
        self.open()
        self.assertEqual(self.request.call_args.args[1],{"range":"today"})
        self.respond(positions=[],closedPositions=[],position=None,points=[])
        self.assertIn("暂无持仓",self.dialog.chart.message)
        self.dialog.timer.timeout.emit()
        self.respond(position=self.us)
        self.assertEqual(self.dialog.cycle,"2")
        self.assertEqual(self.dialog.values["pnl"].text(),"+30.00")
        self.assertIn("USD",self.dialog.captions["pnl"].text())
        self.assertIn("1 个采样点",self.dialog.note.text())
        self.assertEqual(self.dialog.chart.segments,[(0,1)])
        self.dialog.resize(695,510)
        self.qt.processEvents()
        self.dialog.grab()
        self.assertLessEqual(self.dialog.minimumSizeHint().width(),self.dialog.width())
        self.assertLessEqual(self.dialog.chart.geometry().bottom(),self.dialog.note.geometry().top())
        self.dialog.close()
        self.assertIsNone(self.page.trend_dialog)
        self.assertFalse(self.dialog.timer.isActive())

    def test_market_and_cycle_selection_and_late_results(self):
        self.open([self.us,self.cn])
        self.assertEqual(self.request.call_args.args[1],{"symbol":"shTEST","range":"today"})
        self.respond()
        self.dialog.picker.setCurrentIndex(0)
        self.assertEqual(self.request.call_args.args[1],dict(symbol="usTEST",cycle="2",range="today"))
        old = self.request.call_args.args[2]
        self.dialog.range_buttons["5d"].click()
        self.assertFalse(self.dialog.chart.points)
        self.respond(range="5d",position=self.us)
        old(dict(position=self.cn,range="today"))
        self.assertEqual(self.dialog.chart.unit,"USD")
        self.dialog.picker.setCurrentIndex(2)
        self.assertEqual(self.request.call_args.args[1],dict(symbol="shTEST",cycle="3",range="5d"))
        self.respond(position=self.closed,range="5d",events=[self.event])
        self.assertIn("爆仓强平",self.dialog.stamp.text())
        self.assertIn("结束前",self.dialog.captions["price"].text())
        self.assertEqual(self.dialog.values["pnl"].text(),"-27.50")
        self.assertEqual(self.dialog.values["pct"].text(),"10.00")
        self.assertIn("归零调整 +7.50",self.dialog.note.text())
        self.assertEqual(self.dialog.chart.points[0]["pnl"],30)

    def test_incomplete_cycle_never_invents_zero_or_final_return(self):
        self.open()
        incomplete = dict(self.closed,finalNet=None,feesPaid=None,closeReason="账户重置")
        self.respond(position=incomplete,positions=[],closedPositions=[incomplete],events=[self.event])
        self.assertIn("最终净收益",self.dialog.captions["pnl"].text())
        self.assertEqual(self.dialog.values["pnl"].text(),"—")
        self.assertEqual(self.dialog.values["pct"].text(),"—")
        self.dialog.history.click()
        self.assertIn("最终净收益  —",self.dialog.records.summary.text())
        self.assertNotIn("归零调整",self.dialog.records.summary.text())

    def test_backfilled_forced_close_shows_market_and_reconnection_time(self):
        self.open()
        event = dict(self.event,backfilled=True,processedAt="2026-12-23 11:00:00",source="测试分钟")
        self.respond(position=self.closed,positions=[],events=[event])
        self.assertIn("历史补录",self.dialog.stamp.text())
        self.dialog.history.click()
        details = self.dialog.records
        self.assertIn(event["processedAt"],details.note.text())
        self.assertIn(event["time"],details.grid.item(0,0).toolTip())
        self.assertIn(event["processedAt"],details.grid.item(0,0).toolTip())
        self.assertIn("补录",details.grid.item(0,1).text())

    def test_isolated_liquidation_keeps_other_equity_and_uses_mode_specific_credit(self):
        self.open()
        d = self.dialog
        isolated = dict(self.closed,market="USFUT",marginMode="isolated")
        self.respond(position=isolated,positions=[],closedPositions=[isolated],
                     events=[dict(self.event,settlementAdjustment=7.5)])
        self.assertIn("逐仓",d.picker.currentText())
        self.assertIn("逐仓强平",d.stamp.text())
        self.assertIn("逐仓限亏调整",d.note.text())
        d.history.click()
        self.assertIn("逐仓限亏调整",d.records.summary.text())
        self.assertNotIn("归零",d.records.note.text())
        self.assertIn("逐仓强平",d.records.grid.item(0,1).text())
        self.assertEqual(d.records.grid.item(0,5).text(),"-30.00\n+7.50")
        d.records.close()
        d.scope_buttons["account"].click()
        row = dict(market="USFUT",name="美股期货",initial=200000,run="22",currency="USD",reason="",
                   started="2026-12-23 10:20:00",ended="",asof=self.event["time"],equity=199000,pct=-.5,
                   pnl=-1000,realized=-1000,unrealized=0,liquidated=False)
        point = dict(time=row["asof"],kind="逐仓强平",equity=row["equity"],pnl=-1000,pct=-.5,
                     realized=-1000,unrealized=0)
        self.account(account=row,accounts=[row],points=[point])
        self.assertEqual(d.values["equity"].text(),"199,000.00")
        self.assertIn("逐仓强平 1 次",d.note.text())
        self.assertNotIn("归零",d.stamp.text())
        d.grab()

    def test_legacy_mode_and_isolated_ordinary_close_adjustment(self):
        self.open()
        legacy = dict(self.closed,market="CNFUT",closeReason="平仓",settlementAdjustment=0)
        self.respond(position=legacy,positions=[],closedPositions=[legacy],events=[dict(self.event,kind="卖出平仓")])
        d = self.dialog
        self.assertIn("全仓",d.picker.currentText())
        isolated = dict(legacy,marginMode="isolated",settlementAdjustment=3)
        d.refresh()
        self.respond(position=isolated,positions=[],closedPositions=[isolated],events=[dict(self.event,kind="卖出平仓")])
        self.assertIn("逐仓限亏调整 +3.00",d.note.text())
        d.history.click()
        self.assertIn("逐仓限亏调整",d.records.summary.text())
        self.assertNotIn("强平",d.records.note.text())

    def test_stale_valuation_and_read_failure_preserve_only_same_series(self):
        self.open([self.cn])
        self.respond(position=dict(self.cn,stale=True),points=[])
        self.assertIn("待更新",self.dialog.stamp.text())
        self.assertIn("30 日",self.dialog.chart.message)
        self.dialog.range_buttons["30d"].click()
        self.respond(range="30d",position=dict(self.cn,stale=True))
        self.dialog.timer.timeout.emit()
        count = self.request.call_count
        self.dialog.timer.timeout.emit()
        self.assertEqual(count,self.request.call_count)
        self.request.call_args.kwargs["on_error"]("测试")
        self.assertEqual(self.dialog.chart.points,[self.point])
        self.assertIn("重试",self.dialog.note.text())
        self.dialog.picker.setCurrentIndex(0)
        self.request.call_args.kwargs["on_error"]("测试")
        self.assertFalse(self.dialog.chart.points)
        self.assertEqual(self.dialog.values["pnl"].text(),"—")

    def test_ended_position_accessible_from_empty_ledger_and_private_after_logout(self):
        from PySide6.QtWidgets import QTableWidget
        self.open()
        self.respond(positions=[],position=self.closed,events=[self.event])
        self.dialog.history.click()
        records = self.dialog.records
        grid = records.findChild(QTableWidget)
        self.assertIn("爆仓强平",grid.item(0,1).text())
        self.assertEqual(grid.item(0,5).text(),"-30.00")
        self.assertEqual(grid.item(0,4).text(),"5.00\n1")
        self.assertIn("最终净收益  -27.50",records.summary.text())
        self.assertIn("累计手续费  10.00",records.summary.text())
        self.assertIn("归零调整  +7.50",records.summary.text())
        self.dialog.refresh()
        old = self.request.call_args.args[2]
        self.page.reset_session()
        self.assertIsNone(self.page.trend_dialog)
        self.assertFalse(records.isVisible())
        self.assertFalse(self.dialog.timer.isActive())
        old(dict(position=self.closed,events=[self.event]))
        self.assertFalse(self.dialog.chart.points)
        self.assertFalse(self.dialog.events)
        self.assertFalse(self.dialog.picker.count())

    def test_revision_and_time_gaps_break_all_series(self):
        self.open()
        rows = [dict(self.point,time="2026-12-23 "+stamp,revision=rev,pnl=amount,
                     backfilled=(i==1)) for i,(stamp,rev,amount) in enumerate([
                         ("09:30:00",1,-12), ("09:31:00",1,4), ("09:31:00",2,5),
                         ("10:01:00",2,9), ("10:31:01",2,22)])]
        self.respond(points=rows)
        plot = self.dialog.chart
        self.assertEqual(plot.segments,[(0,2),(2,4),(4,5)])
        self.assertIn("补录",self.dialog.note.text())
        self.assertEqual(plot._nearest(plot.width()),4)
        self.assertEqual(plot._nearest(0),0)
        for metric in ("pct","price","pnl"):
            self.dialog.metric_buttons[metric].click()
            plot.pointer = plot._x(1)
            self.assertEqual(plot.series,metric)
            self.dialog.grab()
        self.assertEqual(self.request.call_count,1)
