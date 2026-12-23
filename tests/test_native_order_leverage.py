"""Order-specific BTC and MBT leverage, isolated from accounts and market feeds."""
from copy import deepcopy
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine import CONFIG


def quote(code):
    return dict(market="USFUT", symbol="USFUT_"+code, code=code, name=code,
                price=60000, multiplier=.1 if code=="MBT" else 5, asof="2026-12-21 11:01:00")


def position(q, side="long"):
    return dict(q, side=side, qty=3, available=2, avg=q["price"], stale=False,
                margin=1500, leverage=40, effectiveLeverage=12.3459, mixedLeverage=True,
                pct=0, pnl=0)


def order(q, side, leverage=40, status="pending"):
    return dict(q, status=status, side=side, filledQty=0, qty=1, leverage=leverage,
                limitPrice=60000, remainingQty=1, time="2026-12-21 11:00:02")


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop only")
class NativeOrderLeverageTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,QT_QPA_PLATFORM="offscreen",PAPER_OFFLINE="1"))
        from PySide6.QtWidgets import QApplication
        from native_trade import TradePage
        self.app=QApplication.instance() or QApplication([])
        self.request=Mock()
        host=SimpleNamespace(session={"config":CONFIG}, request=self.request, notice=self.fail)
        self.page=TradePage(host)
        self.addCleanup(self.page.close)
        self.page.state=dict(wallets={"USFUT":dict(available=300000,locked=False)})
        self.page.resize(960,555)
        self.page.show()
        self.page.timer.stop()
        self.input=self.page.leverage
        self.slider=self.page.leverage_slider

    def side(self,key):
        self.page.direction.setCurrentIndex(self.page.direction.findData(key))

    def check(self,expected,editable):
        for widget in (self.slider,self.input):
            self.assertEqual(widget.value(),expected)
            self.assertEqual(widget.isEnabled(),editable)

    def test_buy_more_mbt_with_pending_sale_keeps_draft_through_refresh(self):
        from PySide6.QtTest import QTest
        p=self.page
        q=quote("MBT")
        p.state.update(positions=[position(q)],orders=[order(q,"sell"),order(q,"buy",17)])
        before=deepcopy(p.state)
        p._use(q)
        self.check(1,True)
        self.assertIn("12.35×",p.lev_label.text())
        self.assertIn("12.35×",p.grid.item(0,3).text())
        self.assertIn("综合杠杆",p.grid.horizontalHeaderItem(3).text())
        self.input.setFocus()
        self.input.selectAll()
        QTest.keyClicks(self.input,"12")
        self.check(12,True)
        p.refresh()
        for call in self.request.call_args_list:
            path,data,done=call.args
            self.assertIn(path,("/api/quotes","/api/state"))
            done({"state":deepcopy(before)} if path=="/api/state" else
                 {q["symbol"]:dict(q,price=60500,asof="2026-12-21 11:01:05")})
        QTest.keyClicks(self.input,"5")
        self.check(125,True)
        self.assertIn("49.50",p.estimate.text())
        self.assertIn("预计手续费 1.50 USD",p.cost_preview.text())
        self.assertEqual(p.state,before)
        p.submit.click()
        self.check(125,False)
        path,payload,_=self.request.call_args.args
        self.assertEqual((path,payload["side"],payload["leverage"]),("/api/trade","buy",125))
        self.assertEqual(p.state,before)

    def test_short_add_and_cover_do_not_share_an_order_multiple(self):
        p=self.page
        q=quote("BTC")
        p.state.update(positions=[position(q,"short")],orders=[order(q,"short",9)])
        p._use(q,"short")
        self.slider.setValue(321)
        self.check(321,True)
        self.side("cover")
        self.assertFalse(self.input.isVisible() or self.slider.isVisible())
        self.assertFalse(p.leverage_box.isEnabled())
        self.assertEqual(p.max_qty,2)
        self.side("short")
        self.check(321,True)
        self.assertTrue(self.input.isVisible() and self.slider.isVisible())
        self.side("cover")
        p.submit.click()
        payload=self.request.call_args.args[1]
        self.assertEqual((payload["side"],payload["leverage"]),("cover",40))

    def test_opposite_orders_and_bankruptcy_are_still_blocked(self):
        p=self.page
        for code in ("MBT","BTC"):
            q=quote(code)
            for side,opposite in (("buy","short"),("short","buy")):
                with self.subTest(symbol=code,side=side):
                    p.state.update(positions=[], orders=[order(q,opposite,8)])
                    p._use(q,side)
                    self.check(1,False)
                    self.assertIn("反向开仓委托",p.crossing.text())
                    self.assertFalse(p.submit.isEnabled())
                    p._state(dict(p.state,orders=[order(q,side,9)]))
                    self.input.setValue(27)
                    self.check(27,True)
                    p._state(dict(p.state,positions=[position(q,"short" if side=="buy" else "long")]))
                    self.check(27,False)
                    self.assertIn("反向持仓",p.crossing.text())
                    self.assertEqual(p.max_qty,0)
                    self.assertFalse(p.submit.isEnabled())
                    p.wallet["locked"]=True
                    p._state(dict(p.state,positions=[]))
                    self.check(27,False)
                    self.assertFalse(p.submit.isEnabled())
                    p.wallet["locked"]=False
        self.request.assert_not_called()

    def test_switch_contract_and_keep_non_bitcoin_lock(self):
        p=self.page
        p._use(quote("BTC"))
        self.input.setValue(1171)
        p._use(quote("MBT"))
        self.check(1,True)
        self.input.setValue(761)
        gold=quote("GC")
        p.state.update(orders=[order(gold,"buy",11)])
        p._use(gold)
        self.check(11,False)
        p._use(quote("BTC"))
        self.check(1,True)

    def test_close_orders_do_not_present_last_fill_as_a_close_multiple(self):
        p=self.page
        q=quote("MBT")
        p.state.update(orders=[order(q,"sell"),order(q,"cover",status="filled")])
        p._use(q)
        for name in ("pending","records"):
            p._tab(name)
            text=p.grid.item(0,0).text()
            self.assertIn("平仓",text)
            self.assertNotIn("×",text)
