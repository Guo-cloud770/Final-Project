"""Desktop budget, quantity and percentage controls with isolated in-memory quotes."""
from decimal import Decimal
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine import CONFIG


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop only")
class NativeFundsTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", PAPER_OFFLINE="1"))
        from PySide6.QtWidgets import QApplication
        from native_trade import TradePage
        self.app = QApplication.instance() or QApplication([])
        self.request = Mock()
        host = SimpleNamespace(request=self.request, notice=self.fail, session={"config": CONFIG})
        self.page = TradePage(host)
        self.addCleanup(self.page.close)
        self.page.state = dict(wallets={key:dict(available=10000,locked=False) for key in CONFIG})
        self.page.resize(960, 680)
        self.page.show()
        self.page.timer.stop()
        self.use()

    def use(self, market="CN", price=12.34, multiplier=1, side="buy"):
        symbol = "USFUT_MBT" if market == "USFUT" else market + "_TEST"
        self.page._use(dict(market=market, symbol=symbol, code="TEST", name="测试", price=price,
                            multiplier=multiplier, asof="2026-12-21 10:03:12"), side)
        self.app.processEvents()

    def submit(self):
        self.assertTrue(self.page.submit.isEnabled(), self.page.funds_warning.text())
        self.page.submit.click()
        path, payload, _ = self.request.call_args.args
        self.assertEqual(path, "/api/trade")
        return payload

    def test_cash_budget_rounds_down_to_whole_lots_then_reprices(self):
        p = self.page
        self.assertEqual(p.funds_currency.text(), "CNY")
        p.funds.setText("2500.50")
        self.assertEqual((p.qty.text(),p.funds_slider.value()), ("200",2501))
        self.assertIn("2,473.00",p.estimate.text())
        self.assertIn("预计手续费 5.00 CNY",p.cost_preview.text())
        self.assertIn("预计滑点 0.00 CNY",p.cost_preview.text())
        self.assertIn("限价即保护价",p.crossing.text())
        p.limit.setText("12.30")
        self.assertIn("预计滑点 0.00 CNY",p.cost_preview.text())
        p.limit.setText("15")
        self.assertEqual((p.funds.text(),p.qty.text()), ("2500.50","100"))
        self.assertIn("1,505.00",p.estimate.text())
        self.assertIn("预计成交价 12.341234",p.cost_preview.text())
        self.assertIn("预计滑点 0.1234 CNY",p.cost_preview.text())
        payload = self.submit()
        self.assertNotIn("protectionPrice",payload)
        self.assertEqual((payload["qty"],Decimal(payload["fundBudget"])), (100,Decimal("2500.50")))

    def test_manual_qty_reverses_sync_and_removes_budget_guard(self):
        p = self.page
        p.funds.setText("2500")
        p.qty.setText("300")
        p.limit.setText("20")
        self.assertEqual((p.qty.text(),p.funds.text(),p.funds_slider.value()), ("300","6005.00",6005))
        p._state(dict(wallets={"CN":dict(available=7500,locked=False)}))
        self.assertEqual((p.qty.text(),p.funds.text(),p.funds_percent.text()), ("300","6005.00","80.07%"))
        self.assertNotIn("fundBudget",self.submit())

    def test_drag_and_shortcuts_keep_original_share_on_account_refresh(self):
        from PySide6.QtCore import Qt, QPoint
        from PySide6.QtTest import QTest
        p = self.page
        s = p.funds_slider
        self.assertFalse(p.scroll.horizontalScrollBar().maximum())
        self.assertTrue(s.isVisible())
        QTest.mousePress(s,Qt.LeftButton,Qt.NoModifier,QPoint(8,12))
        self.assertFalse(p.submit.isEnabled())
        QTest.mouseMove(s,QPoint(s.width()-8,12))
        self.assertEqual((s.value(),p.qty.text()), (10000,"800"))
        QTest.mouseRelease(s,Qt.LeftButton,Qt.NoModifier,QPoint(s.width()-8,12))
        p.fractions[1].click()
        self.assertEqual((s.value(),p.funds.text(),p.qty.text()), (5000,"5000.00","400"))
        p.limit.setText("20")
        self.assertEqual((s.value(),p.funds.text(),p.qty.text()), (5000,"5000.00","200"))
        p._state(dict(wallets={"CN":dict(available=8000,locked=False)}))
        self.assertEqual((s.value(),p.funds.text(),p.qty.text()), (5000,"4000.00","100"))
        self.assertEqual(Decimal(self.submit()["fundBudget"]),4000)

    def test_short_reserves_higher_price_and_handles_fractional_multiplier(self):
        self.use("USFUT",60000,.1,"short")
        p = self.page
        p.leverage.setValue(20)
        p.limit.setText("50000")
        p.funds.setText("1000.00")
        self.assertEqual(p.qty.text(),"3")
        self.assertIn("904.50",p.estimate.text())
        self.assertIn("预计手续费 4.50 USD",p.cost_preview.text())
        self.assertIn("预计滑点 1.80 USD",p.cost_preview.text())
        p.apply_quotes({"USFUT_MBT":dict(p.quote,price=100000,asof="2026-12-21 10:03:15")})
        self.assertEqual(p.qty.text(),"1")
        p.leverage_slider.setValue(50)
        self.assertEqual((p.qty.text(),p.funds.text()),("4","1000.00"))
        self.assertIn("参考价",p.estimate.text())
        p.limit.setText("125000")
        self.assertEqual(p.qty.text(),"3")
        self.assertIn("按限价",p.estimate.text())
        payload = self.submit()
        self.assertEqual((payload["side"],payload["leverage"],payload["qty"]), ("short",50,3))

    def test_market_quote_follows_price_and_budget_uses_unrounded_balance(self):
        self.use("US",10)
        p = self.page
        p.wallet.update(available=100,availableExact="99.999999999999")
        p.kind.setCurrentIndex(p.kind.findData("market"))
        p.fractions[-1].click()
        self.assertEqual((p.funds.text(),p.qty.text()),("100.00","9"))
        p.apply_quotes({"US_TEST":dict(p.quote,price=5,asof="2026-12-21 10:03:13")})
        self.assertEqual((p.qty.text(),p.funds.text()),("19","100.00"))
        self.assertIn("实际以成交价为准",p.crossing.text())
        payload = self.submit()
        self.assertEqual(Decimal(payload["fundBudget"]),Decimal("99.999999999999"))
        self.assertEqual(payload["protectionPrice"],"5.05")
        self.assertNotIn("limitPrice",payload)

    def test_negative_excess_precision_overdraft_and_sub_lot_are_blocked(self):
        p = self.page
        for text in ("-50", "0", "1", "1238.99", "10000.01", "3000.001", "1e5", ""):
            with self.subTest(text=text):
                p.funds.setText(text)
                self.assertEqual(p.funds.text(),text)
                self.assertEqual(p.qty.text(),"0")
                self.assertTrue(p.funds_warning.text())
                self.assertFalse(p.submit.isEnabled())
                p.submit.click()
        self.request.assert_not_called()
        p.funds.setText("1239")
        self.assertTrue(p.submit.isEnabled())
        self.assertFalse(p.funds_warning.text())

    def test_closing_uses_available_quantity_only_and_drops_previous_budget(self):
        p = self.page
        p.funds.setText("5555.55")
        p.state["positions"] = [dict(symbol=p.quote["symbol"],side="long",leverage=1,available=700)]
        p.direction.setCurrentIndex(p.direction.findData("sell"))
        self.assertFalse(p.funds_box.isVisible())
        self.assertEqual(p.qty.text(),"100")
        p.funds_slider.setValue(5000)
        self.assertEqual(p.qty.text(),"300")
        p.fractions[0].click()
        self.assertEqual(p.qty.text(),"100")
        p.fractions[-1].click()
        self.assertEqual(p.qty.text(),"700")
        p.state["positions"][0]["available"]=500
        p._preview()
        self.assertEqual(p.qty.text(),"500")
        self.assertNotIn("fundBudget",self.submit())

    def test_all_markets_switch_and_buy_to_cover_use_correct_units(self):
        p = self.page
        expected = dict(CN=400, US=500, HK=499, CNOPT=416, CNFUT=384, USOPT=469, USFUT=434)
        for market,cfg in CONFIG.items():
            with self.subTest(market=market):
                self.use(market,10)
                self.assertEqual(p.funds_currency.text(),cfg["currency"])
                self.assertEqual(p.qty.text(),str(cfg["lot"]))
                self.assertEqual(p.size_mode,"qty")
                p.funds.setText("5000.50")
                self.assertEqual(int(p.qty.text()),expected[market])
                self.assertIn("模拟滑点",p.cost_preview.text())
                self.assertIn("预计手续费",p.cost_preview.text())
        p.state["positions"] = [dict(symbol=p.quote["symbol"],side="short",leverage=5,available=7)]
        p.direction.setCurrentIndex(p.direction.findData("cover"))
        self.assertFalse(p.funds_box.isVisible())
        p.fractions[1].click()
        self.assertEqual(p.qty.text(),"3")
        p.direction.setCurrentIndex(p.direction.findData("short"))
        self.assertEqual(p.size_mode,"qty")
        self.assertEqual(p.qty.text(),"1")
        self.assertEqual(p.funds.text(),"11.50")

    def test_market_protection_updates_qty_keeps_draft_and_rejects_bad_input(self):
        p = self.page
        self.use("US",100)
        p.limit.setText("99")
        p.kind.setCurrentIndex(p.kind.findData("market"))
        p.funds.setText("1010.50")
        self.assertIn("101",p.protection.placeholderText())
        self.assertEqual(p.qty.text(),"10")
        self.assertIn("预计成交价 100.01",p.cost_preview.text())
        self.assertIn("按保护价预计冻结  1,010.50",p.estimate.text())
        self.assertFalse(p.scroll.horizontalScrollBar().maximum())
        for bad in ("0", "99", "101.", "1e2", "100.123456789", "1000000001"):
            p.protection.setText(bad)
            self.assertFalse(p.submit.isEnabled())
            self.assertFalse(p.cost_preview.isVisible())
            self.assertIsNone(p.protection_price)
        p.protection.setText("100")
        self.assertIn("触发撤单",p.crossing.text())
        p.protection.setText("110")
        self.assertEqual(p.qty.text(),"9")
        p.apply_quotes({"US_TEST":dict(p.quote,price=102,asof="2026-12-21 10:03:13")})
        self.assertEqual(p.protection.text(),"110")
        p.kind.setCurrentIndex(p.kind.findData("limit"))
        self.assertEqual(p.limit.text(),"99")
        self.assertFalse(p.protection.isVisible())
        p.kind.setCurrentIndex(p.kind.findData("market"))
        self.assertEqual(p.protection.text(),"110")
        p.use_price.click()
        self.assertEqual(p.protection.text(),"")
        self.assertIn("103.02",p.protection.placeholderText())
        p.protection.setText("105.00000100")
        self.assertEqual(self.submit()["protectionPrice"],"105.000001")

    def test_option_side_changes_clear_previous_protection_and_close_fee_uses_contracts(self):
        p = self.page
        self.use("USOPT",10,100)
        p.kind.setCurrentIndex(p.kind.findData("market"))
        self.assertEqual(p.protection_price,"10.3")
        self.assertIn("预计成交价 10.005",p.cost_preview.text())
        self.assertIn("1,030.65",p.estimate.text())
        self.assertIn("1,010.65",p.warning.text())  # Agent caps protection at 1%.
        p.protection.setText("11")
        p.direction.setCurrentIndex(p.direction.findData("short"))
        self.assertFalse(p.protection.text())
        self.assertEqual(p.protection_price,"9.7")
        p.protection.setText("10.1")
        self.assertFalse(p.submit.isEnabled())
        p.state["positions"]=[dict(symbol=p.quote["symbol"],side="short",leverage=5,available=4)]
        p.direction.setCurrentIndex(p.direction.findData("cover"))
        p.fractions[-1].click()
        self.assertIn("预计手续费 2.60 USD",p.cost_preview.text())
        self.assertIn("预计冻结数量  4",p.estimate.text())
        self.assertNotIn("已含在冻结额",p.cost_preview.text())
        self.assertEqual(self.submit()["protectionPrice"],"10.3")

    def test_sell_preview_uses_sell_surcharge_and_actual_fills_have_cost_details(self):
        p = self.page
        self.use("CN",100)
        p.state["positions"]=[dict(symbol=p.quote["symbol"],side="long",leverage=1,available=100)]
        p.direction.setCurrentIndex(p.direction.findData("sell"))
        self.assertIn("预计手续费 8.00 CNY",p.cost_preview.text())
        sample = dict(p.quote,side="sell",status="filled",id=1,costVersion=1,qty=100,filledQty=100,
                      time="2026-12-21 10:03:00",updated="2026-12-21 10:03:12",leverage=1,limitPrice=None,
                      referencePrice=100,rawPrice=100,price=99.99,lastPrice=99.99,protectionPrice=99,
                      fee=8,slippage=1,realized=91)
        p.state["orders"]=[sample]
        p._tab("records")
        self.assertIn("8.00",p.grid.item(0,4).text())
        with patch("native_trade.QMessageBox") as box:
            p._record(sample)
            message = box.return_value.setText.call_args.args[0]
        for text in ("保护价格   99","滑点前均价   100","累计滑点   1.00","实收手续费   8.00","本单费后盈亏   91.00"):
            self.assertIn(text,message)

    def test_market_ticket_matches_ledger_and_export_even_for_sub_cent_slippage(self):
        import csv
        import io
        import sqlite3
        import engine
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        engine.init(db)
        engine.setup(db,1)
        self.use("US",10)
        p = self.page
        p.kind.setCurrentIndex(p.kind.findData("market"))
        self.assertEqual(p.funds.text(),"10.60")
        self.assertIn("预计成交价 10.001",p.cost_preview.text())
        self.assertIn("预计滑点 0.001 USD",p.cost_preview.text())
        payload = self.submit()
        sym = p.quote["symbol"]
        quotes = {sym:dict(p.quote, volume=100)}
        engine.action(db,1,payload,quotes)
        self.assertEqual(engine.state(db,1,quotes)["wallets"]["US"]["frozen"],10.6)
        quotes[sym].update(volume=101,asof="2026-12-21 10:03:13")
        items = engine.state(db,1,quotes)["orders"]
        with patch("native_trade.QMessageBox") as box:
            p._record(items[0])
            self.assertIn("累计滑点   0.001 USD",box.return_value.setText.call_args.args[0])
        p._export()
        path, _, save = self.request.call_args.args
        self.assertEqual(path,"/api/records")
        stream = io.StringIO()
        with patch("native_trade.QFileDialog.getSaveFileName",return_value=("orders.csv","")), \
             patch("native_trade.open",return_value=stream), patch.object(stream,"close"), \
             patch.object(p.host,"notice"):
            save(items)
        stream.seek(0)
        entry = next(csv.DictReader(stream))
        for key, value in (("保护价",10.1),("滑点前均价",10),("均价",10.001),("滑点金额",.001),
                           ("手续费",.5),("已实现盈亏",-.5)):
            self.assertEqual(float(entry[key]),value)
