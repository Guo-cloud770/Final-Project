"""Paint private simulated fills against frozen Beijing charts, without a ledger."""
from datetime import date, timedelta
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop only")
class TradeMarkers(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,QT_QPA_PLATFORM="offscreen",PAPER_OFFLINE="1"))
        from PySide6.QtWidgets import QApplication
        from native_detail import PriceChart
        self.app=QApplication.instance() or QApplication([])
        self.chart=PriceChart()
        self.addCleanup(self.chart.close)
        self.chart.resize(640,380)
        self.quote=dict(symbol="sh600000",market="CN",code="600000",price=12,
                        prev=11,asof="2026-12-23 13:06:59",source="测试")

    def fill(self,side="buy",**changes):
        row=dict(symbol=self.quote["symbol"],time="2026-12-23 13:05:00",price=11.5,
                 qty=100,orderId=123,kind="买入开仓",tradingDay="2026-12-23",side=side)
        return dict(row,**changes)

    @staticmethod
    def bars(*times):
        return [dict(open=11,close=12,high=12.5,low=10,volume=100,time=t) for t in times]

    def paint(self):
        self.chart.grab()
        return self.chart.trade_hits

    def test_same_minute_split_fills_and_forced_sale_have_distinct_clickable_labels(self):
        from PySide6.QtWidgets import QDialog,QTableWidget
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        bars=self.bars("2026-12-23 11:30","2026-12-23 13:06")
        trades=[self.fill(),self.fill(qty=200,time="2026-12-23 13:05:12"),
                self.fill("sell",qty=300,orderId=456,kind="爆仓强平",backfilled=True),
                self.fill(symbol="sh600519"),self.fill(price=None),self.fill(qty=0)]
        axis=dict(offsets=[120,126],minutes=240,ticks=[])
        self.chart.load(dict(quote=self.quote,bars=bars,timeAxis=axis,trades=trades),"time")
        self.assertEqual(len(self.chart.trades),3)
        self.assertEqual([round(pos,3) for pos,_ in self.chart.anchors],[125,125,125.2])
        self.assertEqual(self.chart.bars,bars)
        self.assertEqual(axis["offsets"],[120,126])
        (sell,sold),(buy,bought)=self.paint()
        self.assertFalse(buy.intersects(sell))
        self.assertEqual([t["qty"] for t in bought],[100,200])
        self.assertTrue(sold[0]["forced"])
        self.assertEqual(sold[0]["recordType"],"分钟补记")
        self.assertEqual(self.chart.trade_at(sell.center())[0]["marker"],"S")
        QTest.mouseClick(self.chart,Qt.LeftButton,pos=buy.center().toPoint())
        dialog=self.chart.findChild(QDialog)
        self.assertIsNotNone(dialog)
        grid=dialog.findChild(QTableWidget)
        self.assertEqual(grid.rowCount(),2)
        self.assertEqual([grid.item(0,i).text() for i in range(5)],
                         ["2026-12-23\n13:05:12","买入开仓","11.5","200","123"])
        dialog.close()

    def test_overnight_axis_five_day_missing_minute_and_local_kline(self):
        self.quote.update(symbol="usAAPL",market="US")
        trade=self.fill("short",time="2026-12-23 01:05:30",tradingDay="2026-12-22")
        bars=self.bars("2026-12-23 01:04","2026-12-23 01:06")
        axis=dict(start="2026-12-22 09:00",minutes=1440,offsets=[964,966],ticks=[])
        data=dict(quote=self.quote,trades=[trade],timeAxis=axis,bars=bars)
        self.chart.load(data,"time")
        self.assertEqual(self.chart.anchors[0][0],965.5)
        self.chart.load(data,"5d")
        self.assertEqual(self.chart.anchors[0][0],.75)
        self.assertEqual(self.chart.anchors[0][1]["marker"],"S")
        for period,label in [("day","2026-12-22"),("week","2026-12-25"),("month","2026-12-31")]:
            self.chart.load(dict(data,bars=self.bars("2026-11-30",label)),period)
            self.assertEqual(self.chart.anchors[0][0],1)
            self.assertEqual(len(self.paint()),1)

    def test_zoom_pan_crypto_and_aggregate(self):
        from native_detail import trade_tooltip
        self.quote.update(symbol="USFUT_MBT",market="USFUT")
        bars=self.bars("2026-12-22 08:00","2026-12-23 05:59")
        trade=self.fill("cover",time="2026-12-23 01:05:30",aggregate=True)
        axis=dict(cryptoDate="2026-12-22",minutes=1380,offsets=[60,1379],ticks=[])
        data=dict(quote=self.quote,trades=[trade],timeAxis=axis,bars=bars)
        self.chart.load(data,"time")
        self.assertEqual(self.chart.anchors[0][0],1085.5)
        self.assertEqual(self.chart.trades[0]["marker"],"B")
        self.assertIn("历史汇总 · 委托记录时间",trade_tooltip(self.chart.trades))
        days=[(date(2026,12,23)+timedelta(days=i)).isoformat() for i in range(30)]
        self.chart.load(dict(data,bars=self.bars(*days)),"day")
        self.chart.zoom(.4)
        self.assertEqual(self.paint(),[])
        self.chart.offset=30-self.chart.visible
        self.assertEqual(len(self.paint()),1)
        self.chart.clear("无数据")
        self.assertFalse(self.chart.trades or self.chart.anchors or self.chart.trade_hits)

    def test_detail_response_live_update_and_account_switch(self):
        from native_detail import DetailPage
        host=SimpleNamespace(session={"watch":[]},request=Mock(),back=Mock())
        page=DetailPage(host)
        self.addCleanup(page.close)
        page.show_symbol(self.quote["symbol"],self.quote)
        self.assertEqual(host.request.call_args.args[0],"/api/detail")
        response=dict(quote=self.quote,bars=self.bars("2026-12-23 13:06"),
                      timeAxis=dict(minutes=240,offsets=[126],ticks=[]),trades=[self.fill()])
        host.request.call_args.args[2](response)
        self.assertFalse(page.trade_button.isHidden())
        page.refresh()
        host.request.call_args.args[2](dict(response,bars=[],trades=[self.fill(),self.fill()]))
        self.assertEqual(len(page.chart.trades),2)
        self.assertEqual(len(page.chart.bars),1)
        host.session={"watch":[]}
        page.sync_watch()
        self.assertFalse(page.chart.trades)
        self.assertTrue(page.trade_button.isHidden())
