"""Exercise only the offscreen order form and an in-memory fake request sink."""
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine import CONFIG


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "requires PySide6 for desktop tests")
class NativeLeverageTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", PAPER_OFFLINE="1"))
        from PySide6.QtWidgets import QApplication
        from native_trade import TradePage
        self.app = QApplication.instance() or QApplication([])
        self.request = Mock()
        host = SimpleNamespace(session={"config":CONFIG}, request=self.request, notice=self.fail)
        self.page = TradePage(host)
        self.addCleanup(self.page.close)
        self.page.state = dict(wallets={k:dict(available=200000, locked=False) for k in CONFIG})
        self.page.resize(960, 555)
        self.page.show()
        self.page.timer.stop()
        self.slider = self.page.leverage_slider
        self.input = self.page.leverage
        self.use("USFUT")

    def use(self, market):
        self.page._use(dict(market=market, symbol=market+"_TEST", code="TEST", name="测试",
                            price=2000, multiplier=100, asof="2025-01-02 09:45:00"))
        self.app.processEvents()

    def check(self, value, enabled=True):
        for control in (self.input, self.slider):
            self.assertEqual(control.value(), value)
            self.assertEqual(control.isEnabled(), enabled)

    def test_drag_and_node_click_recalculate_before_release(self):
        from PySide6.QtCore import Qt, QPoint
        from PySide6.QtTest import QTest
        for market, nodes in (("USFUT", (1,10,50,100,1250)), ("USOPT", (1,10,50,100,1250)),
                              ("CNOPT", (1,10,50,100,500)), ("CNFUT", (1,3,5,7,9))):
            with self.subTest(market=market):
                self.use(market)
                s = self.slider
                self.assertEqual(self.page.scroll.horizontalScrollBar().maximum(), 0)
                self.assertTrue(s.isVisible() and self.input.isVisible())
                self.assertEqual(s.maximum(), nodes[-1])
                self.assertEqual(self.input.maximum(), nodes[-1])
                self.check(1)
                points = [QPoint(round(10 + i*(s.width()-20)/4), 10) for i in range(5)]
                QTest.mousePress(s, Qt.LeftButton, Qt.NoModifier, points[0])
                for point, value in zip(points[1:], nodes[1:]):
                    QTest.mouseMove(s, point)
                    self.check(value)
                    cents = CONFIG[market]["costs"]["unitCents"]
                    self.assertEqual(self.page.max_qty, 20000000*value // (20000000+cents*value))
                    self.assertIn(f"{200000/value+cents/100:,.2f}", self.page.estimate.text())
                QTest.mouseRelease(s, Qt.LeftButton, Qt.NoModifier, points[-1])
                QTest.mouseClick(s, Qt.LeftButton, Qt.NoModifier, points[1]+QPoint(2,19))
                self.check(nodes[1])

    def test_exact_typing_arrow_keys_and_submitted_multiple(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.input.setFocus()
        self.input.selectAll()
        QTest.keyClicks(self.input, "1143")
        self.check(1143)
        self.page._preview()
        self.check(1143)
        QTest.keyClick(self.slider, Qt.Key_Right)
        self.check(1144)
        QTest.keyClick(self.input, Qt.Key_Up)
        self.check(1145)
        self.page.submit.click()
        self.check(1145, False)
        self.assertEqual(self.request.call_args.args[0], "/api/trade")
        self.assertEqual(self.request.call_args.args[1]["leverage"], 1145)

    def test_locks_for_holding_pending_and_close_are_synchronized(self):
        page = self.page
        sym = page.quote["symbol"]
        page.state["orders"] = [dict(status="pending", symbol=sym, leverage=117)]
        page._preview()
        self.check(117, False)
        page.state["positions"] = [dict(symbol=sym, side="long", leverage=117, available=2)]
        page.state["orders"].clear()
        page._preview()
        self.check(117, False)
        page.state["positions"].clear()
        for side in ("sell", "cover"):
            page.direction.setCurrentIndex(page.direction.findData(side))
            self.check(117, False)
        page.direction.setCurrentIndex(page.direction.findData("short"))
        self.check(117)
        page.wallet["locked"] = True
        page._preview()
        self.check(117, False)

    def test_market_switch_and_agent_do_not_carry_manual_leverage(self):
        self.input.setValue(1100)
        self.page._switch("CNFUT")
        self.check(1, False)
        self.use("CNFUT")
        self.input.setValue(900)
        self.check(9)
        self.page._tab("agent")
        self.assertFalse(self.slider.isVisible() or self.input.isVisible())
        self.page._send("once")
        self.assertEqual(self.request.call_args.args[0], "/api/agent")
        self.assertNotIn("leverage", self.request.call_args.args[1])
        self.page._tab("positions")
        for market in ("CN", "US", "HK"):
            self.use(market)
            self.assertFalse(self.page.leverage_box.isVisible())
            self.assertFalse(self.slider.isVisible() or self.input.isVisible())
            self.check(1)
