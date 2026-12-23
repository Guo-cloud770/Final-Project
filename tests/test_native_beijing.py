"""Exercise desktop clocks using isolated synthetic quotes, without accounts or HTTP."""
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import freshness
import intraday
from engine import CONFIG


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop only")
class NativeBeijingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", PAPER_OFFLINE="1"))
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        self.host = SimpleNamespace(request=Mock(), back=Mock(), notice=self.fail,
                                    session={"config":CONFIG,"watch":[]})
        session = dict(zone="美东时间", local="2026-12-21 11:03:01", lastSession="2026-12-21",
                       label="常规时段", state="open", close="2026-12-21 16:00",
                       nextOpen="2026-12-21 20:00")
        self.raw = dict(symbol="usTEST", market="US", name="测试", code="TEST",
                        price=15, pct=5, change=1, prev=14, session=session,
                        asof="2026-12-21 11:03:00", source="Yahoo Finance · 美东时间 · 延迟行情")
        self.q = freshness.display_quote(self.raw)

    def test_same_exchange_day_average_spans_midnight(self):
        from native_detail import averages
        rows = [dict(time=stamp,close=price,volume=1) for stamp,price in [
            ("2026-12-20 21:00",10), ("2026-12-21 10:59",12), ("2026-12-21 11:03",14),
            ("2026-12-21 20:00",20)]]
        bars,_ = intraday.beijing_chart(self.q,rows,None)
        self.assertEqual([b["time"] for b in bars], ["2026-12-21 10:00","2026-12-21 23:59",
                                                      "2026-12-22 00:03","2026-12-22 09:00"])
        self.assertEqual(averages(bars,True)[1][2], [10,11,12,20])

    def test_quote_sorting_trade_preview_and_sessions(self):
        from native_quotes import QuotesPage
        from native_trade import TradePage
        from native_ui import quote_stamp
        from native_home import _Quote, _status, _comparison, _sector_time
        page = QuotesPage(self.host)
        self.addCleanup(page.close)
        page.rows=[dict(symbol="sh600000",market="CN",asof="2026-12-21 15:00:00"), self.q]
        page.sort(7)
        first = page.grid.item(0,7)
        self.assertIn("2026-12-22 00:03:00",first.text())
        self.assertIn("北京时间",first.toolTip())
        self.assertEqual(page.rows[0]["asof"], self.raw["asof"])
        self.assertIn("12-22 05:00",_status(self.q["beijingSession"]))
        overview = dict(self.q,comparison=dict(date="2026-12-21",prevDate="2026-12-18"),
                        sectorAsOf=self.raw["asof"],sectorBeijingAsOf=self.q["beijingAsOf"])
        self.assertTrue(_comparison(overview))
        self.assertIn("2026-12-22 00:03:00",_sector_time(overview))
        index = dict(self.raw,market="INDEX",symbol="idxSPX")
        self.assertEqual(quote_stamp(index), "2026-12-22 00:03:00")
        self.assertIn("北京时间 2026-12-22 00:03:00",_Quote(index,self.host).toolTip())
        trade = TradePage(self.host)
        self.addCleanup(trade.close)
        trade.timer.stop()
        trade.state = dict(wallets={k:dict(available=200000,locked=False) for k in CONFIG})
        for market in ("US","USOPT","USFUT"):
            trade._use(dict(self.q,market=market))
            self.assertIn("北京时间",trade.asof.text())
            self.assertIn("2026-12-22 00:03:00",trade.asof.text())
            self.assertNotIn("美东",trade.asof.text())

    def test_detail_ticks_grouped_by_beijing_date_and_k_keeps_trading_day(self):
        from native_detail import DetailPage
        from datetime import datetime
        page = DetailPage(self.host)
        self.addCleanup(page.close)
        page.show_symbol(self.q["symbol"],self.q)
        ticks = [dict(time=stamp,price=15,volume=16000) for stamp in
                 ("2026-12-22 00:00:01", "2026-12-21 23:59:59")]
        bars,axis = intraday.chart(self.q,[],datetime.fromisoformat("2026-12-22 00:05+08:00"))
        bars,axis = intraday.beijing_chart(self.q,bars,axis)
        data=dict(quote=self.q,source=self.q["source"],bars=bars,timeAxis=axis,ticks=ticks)
        self.host.request.call_args.args[2](data)
        self.assertIn("北京时间 2026-12-22 00:03:00",page.feed.text())
        self.assertIn("2026-12-22 09:00",page.session.text())
        self.assertIn("2026-12-21 09:00",page.history.text())
        self.assertIn("12-22 09:00",page.history.text())
        self.assertNotIn("美东",page.history.text()+page.feed.text()+page.session.text())
        for mode in ("ticks","large"):
            page.change_mode(mode)
            text=page.side.toPlainText()
            self.assertIn("北京时间",text)
            self.assertLess(text.index("2026-12-22"),text.index("00:00:01"))
            self.assertLess(text.index("00:00:01"),text.index("2026-12-21"))
            self.assertLess(text.index("2026-12-21"),text.index("23:59:59"))
        for period in ("day","week","month"):
            page.change_period(period)
            daily = dict(time="2026-12-21",open=9,close=10,high=11,low=8)
            self.host.request.call_args.args[2](dict(data,bars=[daily],timeAxis=None))
            self.assertIn("交易日 2026-12-21",page.history.text())
            self.assertIn("北京时间 2026-12-22 00:03:00",page.feed.text())
            self.assertNotIn("美东",page.feed.text())
