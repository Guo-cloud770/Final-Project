"""Isolated native chart interactions. No account, network or on-screen windows."""
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "requires PySide6 for desktop tests")
class CandleHoverTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}))
        from PySide6.QtWidgets import QApplication
        from native_detail import DetailPage
        self.app = QApplication.instance() or QApplication([])
        host = SimpleNamespace(back=lambda: None, session={}, request=lambda *a, **kw: None)
        self.page = DetailPage(host)
        self.addCleanup(self.page.close)
        self.chart = self.page.chart
        self.quote = dict(symbol="sh600000", market="CN", price=21, change=1, pct=5, prev=20)
        self.bars = [
            dict(time="2026-01-05", open=9, high=11, low=8, close=10, volume=50),
            dict(time="2026-02-02", open=13, high=14, low=9, close=12, volume=80, amount=960),
            dict(time="2026-03-02", open=10, high=12, low=9, close=11, volume=20),
            dict(time="2026-04-01", open=10, high=12, low=9, close=11),
        ]
        self.page.show_symbol(self.quote["symbol"], self.quote)
        self.page.resize(980, 620)
        self.page.show()
        self.app.processEvents()

    def load(self, period):
        self.page.change_period(period)
        self.chart.load(dict(quote=self.quote, bars=self.bars), period)
        self.app.processEvents()

    def hover(self, slot):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        left, right, _, _ = self.chart._viewport()
        x = left + (slot + .5) * (right-left) / self.chart.visible
        event = QMouseEvent(QEvent.MouseMove, QPointF(x,120), QPointF(x,120),
                            Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        self.app.sendEvent(self.chart, event)
        self.app.processEvents()

    def stats(self):
        return {k.text(): v.text() for k, v in self.page.stats}

    def test_header_follows_crosshair_and_keeps_new_quote_on_leave(self):
        from PySide6.QtCore import QEvent
        from native_detail import PERIODS, GREEN, RED
        page = self.page
        for period in ("day", "week", "month"):
            with self.subTest(period=period):
                self.load(period)
                self.hover(1)
                self.assertEqual(page.candle_title.text(), PERIODS[period]+"  ·  2026-02-02  ·  收盘价")
                self.assertEqual(page.price.text(), "12.00 CNY")
                self.assertIn(RED, page.price.styleSheet())  # close below open but above prev
                self.assertEqual(self.stats(), {"前收":"10.00", "开盘":"13.00", "最高":"14.00",
                    "最低":"9.00", "涨跌额":"+2.00", "涨跌幅":"+20.00%", "振幅":"50.00%",
                    "成交量":"80", "成交额":"960"})
                self.hover(0)
                for key in ("前收", "涨跌额", "涨跌幅", "振幅", "成交额"):
                    self.assertEqual(self.stats()[key], "—")
                self.hover(3)
                self.assertEqual(self.stats()["涨跌幅"], "0.00%")
                self.assertEqual(self.stats()["成交量"], "—")
                self.assertEqual(page.candle_title.text(), PERIODS[period]+"  ·  2026-04-01  ·  收盘价")
                self.hover(2)
                self.assertIn(GREEN, page.delta.styleSheet())
                self.assertEqual(page.delta.text().split(), ["-1.00", "-8.33%"])
                page.set_quote(dict(self.quote, price=22, change=2, pct=10))
                self.assertEqual(page.price.text(), "11.00 CNY")
                self.app.sendEvent(self.chart, QEvent(QEvent.Leave))
                self.assertEqual(page.price.text(), "22.00 CNY")
                self.assertTrue(page.candle_title.isHidden())
                self.assertIn("今开", self.stats())

    def test_offscreen_previous_close_reload_zoom_and_period_switch(self):
        self.bars = [dict(self.bars[0], close=100+i) for i in range(24)]
        self.load("day")
        self.hover(0)
        self.chart.zoom(.5)
        self.assertEqual(self.chart.candle_index, 12)
        self.assertEqual(self.stats()["前收"], "111.00")
        self.bars[12] = dict(self.bars[12], close=115)
        self.load("day")
        self.assertEqual(self.page.price.text(), "115.00 CNY")
        self.chart.zoom(0)
        self.assertEqual(self.page.price.text(), "100.00 CNY")
        self.load("5d")
        self.hover(1)
        self.assertIsNone(self.chart.candle_index)
        self.assertEqual(self.page.price.text(), "21.00 CNY")
        self.assertTrue(self.page.candle_title.isHidden())

    def test_forming_and_completed_candles_use_the_same_price_as_the_chart(self):
        from PySide6.QtCore import QEvent
        for period in ("day","week","month"):
            with self.subTest(period=period):
                self.quote = dict(self.quote, price=11.375)
                self.bars[-1] = dict(self.bars[-1], forming=True, close=11.375)
                self.load(period)
                self.hover(3)
                self.assertIn("最新价",self.page.candle_title.text())
                self.assertEqual(self.page.price.text(),"11.375 CNY")
                self.assertEqual(self.stats()["涨跌额"],"+0.375")
                self.page.set_quote(dict(self.quote, price=12))
                # An independent quote may not resequence a prior candle or
                # change the precision of the selected chart on its own.
                self.assertEqual(self.page.price.text(),"11.375 CNY")
                self.hover(2)
                self.assertIn("收盘价",self.page.candle_title.text())
                self.assertEqual(self.page.price.text(),"11.000 CNY")
                self.hover(3)
                self.quote = dict(self.quote,price=12)
                self.bars[-1] = dict(self.bars[-1],close=12, forming=False)
                self.load(period)
                self.assertIn("收盘价",self.page.candle_title.text())
                self.assertEqual(self.page.price.text(),"12.00 CNY")
                self.app.sendEvent(self.chart,QEvent(QEvent.Leave))
