"""Desktop collateral controls with isolated UI fixtures."""
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine import CONFIG


def instrument(market):
    code = "MBT" if market=="USFUT" else "TEST"
    return dict(market=market, symbol=market+"_"+code, code=code, name="测试合约",
                price=60000 if market=="USFUT" else 20, multiplier=.1 if market=="USFUT" else 1,
                asof="2026-12-23 10:00:00")


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop only")
class MarginModeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,QT_QPA_PLATFORM="offscreen",PAPER_OFFLINE="1"))
        from PySide6.QtWidgets import QApplication
        from native_trade import TradePage
        self.qt = QApplication.instance() or QApplication([])
        self.request = Mock()
        host = SimpleNamespace(session={"config":CONFIG},request=self.request,notice=Mock())
        self.p = TradePage(host)
        self.addCleanup(self.p.close)
        self.p.resize(960,650)
        self.p.show()
        self.p.timer.stop()
        self.wallets = {k:dict(available=200000,locked=False,canChangeMarginMode=True,marginMode="cross")
                        for k in CONFIG}
        self.p.state = dict(wallets=self.wallets,positions=[],orders=[])
        self.p._use(instrument("USFUT"))

    def test_mode_changes_only_after_ack_preserving_ticket_and_account_selection(self):
        p = self.p
        p.leverage.setValue(50)
        p.qty.setText("4")
        p.margin_buttons["cross"].click()
        self.request.assert_not_called()
        p.margin_buttons["isolated"].click()
        path, data, finish = self.request.call_args.args
        self.assertEqual(path,"/api/trade")
        self.assertTrue(self.request.call_args.kwargs["post"])
        self.assertEqual(data,dict(action="marginMode",market="USFUT",marginMode="isolated"))
        self.assertTrue(p.margin_buttons["cross"].isChecked())
        self.assertFalse(p.margin_buttons["isolated"].isEnabled() or p.submit.isEnabled())
        wallets = dict(self.wallets,USFUT=dict(p.wallet,marginMode="isolated"))
        finish(dict(state=dict(p.state,wallets=wallets),message="逐仓"))
        self.assertTrue(p.margin_buttons["isolated"].isChecked())
        self.assertEqual((p.leverage.value(),p.qty.text()),(50,"4"))
        self.assertIn("开仓费另计",p.margin_hint.text())
        self.assertIn("逐仓",p.submit.text())
        p._use(instrument("CNOPT"))
        self.assertTrue(p.margin_buttons["cross"].isChecked())
        p._use(instrument("USFUT"))
        p.submit.click()
        self.assertEqual(self.request.call_args.args[1]["marginMode"],"isolated")

    def test_all_derivatives_submit_mode_stocks_exclude_it(self):
        p = self.p
        for market in CONFIG:
            with self.subTest(market=market):
                p._use(instrument(market))
                leveraged = CONFIG[market]["maxLeverage"]>1
                self.assertEqual(p.margin_box.isVisible(),leveraged)
                with patch.object(p,"_post") as post:
                    p.submit.click()
                    data = post.call_args.args[0]
                    self.assertEqual(data.get("marginMode"),"cross" if leveraged else None)
        p._tab("agent")
        self.assertFalse(p.margin_box.isVisible())

    def test_locked_zero_can_choose_but_pending_or_open_cannot(self):
        p = self.p
        p._state(dict(wallets={"USFUT":dict(available=0,locked=True,canChangeMarginMode=True)}))
        self.assertFalse(p.submit.isEnabled() or p.leverage_box.isEnabled())
        self.assertTrue(p.margin_buttons["isolated"].isEnabled())
        p.margin_buttons["isolated"].click()
        self.assertEqual(self.request.call_args.args[1]["action"],"marginMode")
        self.request.call_args.kwargs["on_error"]("更新失败")
        self.assertTrue(p.margin_buttons["cross"].isChecked())
        p._state(dict(wallets={"USFUT":dict(available=100,canChangeMarginMode=False)}))
        self.assertFalse(p.margin_box.isEnabled())
        self.assertIn("挂单",p.margin_hint.text())
        self.request.reset_mock()
        p.margin_buttons["isolated"].click()
        self.request.assert_not_called()

    def test_orders_and_holdings_use_recorded_mode_even_after_switch(self):
        p = self.p
        q = p.quote
        position = dict(q,marginMode="isolated",side="long",qty=2,available=2,stale=False,
                        leverage=5,margin=2400,avg=60000,pnl=0,pct=0)
        order = dict(q,id=7,status="filled",side="sell",leverage=5,limitPrice=None,filledQty=2,
                     qty=2,time=q["asof"],updated=q["asof"],referencePrice=60000,lastPrice=50000,
                     marginMode="isolated",costVersion=1,slippage=10,fee=3,realized=-3003,
                     settlementAdjustment=603,settledRealized=-2400,reason="爆仓强平")
        p._state(dict(wallets={"USFUT":dict(available=100,marginMode="isolated",canChangeMarginMode=False)},
                      positions=[position],orders=[order]))
        self.assertIn("逐仓",p.grid.item(0,3).text())
        p._use(q,"sell")
        self.assertIn("逐仓",p.submit.text())
        with patch.object(p,"_post") as post:
            p.submit.click()
            self.assertEqual(post.call_args.args[0]["marginMode"],"isolated")
        p._state(dict(wallets=self.wallets,positions=[],orders=[order]))
        p._tab("records")
        self.assertIn("逐仓",p.grid.item(0,0).text())
        with patch("native_trade.QMessageBox") as box:
            p._record(order)
            text = box.return_value.setText.call_args.args[0]
        for term in ("保证金模式   逐仓","逐仓限亏调整   603.00 USD","本单实际结算盈亏   -2,400.00 USD"):
            self.assertIn(term,text)
        order.pop("marginMode")
        p._ledger()
        self.assertIn("全仓",p.grid.item(0,0).text())

    def test_late_ack_does_not_change_visible_market_or_new_session(self):
        p = self.p
        p.margin_buttons["isolated"].click()
        finish = self.request.call_args.args[2]
        p._use(instrument("CNFUT"))
        wallets = dict(self.wallets,USFUT=dict(self.wallets["USFUT"],marginMode="isolated"))
        finish(dict(state=dict(wallets=wallets),message="逐仓"))
        self.assertEqual(p.market,"CNFUT")
        self.assertTrue(p.margin_buttons["cross"].isChecked())
        p.margin_buttons["isolated"].click()
        old = self.request.call_args.args[2]
        p.reset_session()
        old(dict(state=dict(wallets=wallets),message="过期"))
        self.assertFalse(p.wallet)
        self.assertFalse(p.margin_box.isVisible())
