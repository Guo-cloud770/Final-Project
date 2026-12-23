"""Deterministic desktop quote updates, no sockets, profiles or running client."""
from datetime import datetime
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine import CONFIG
import freshness
import intraday
import sessions


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop only")
class NativeQuoteRefreshTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", PAPER_OFFLINE="1"))
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        self.host = SimpleNamespace(request=Mock(), back=Mock(), notice=self.fail, open_symbol=Mock(),
                                    session=dict(config=CONFIG, watch=[]))
        self.cn = dict(symbol="sh600000", code="600000", market="CN", name="样本", source="公开",
                       price=12, prev=10, change=2, pct=20, asof="2026-12-21 10:03:10", refreshMs=2000)
        self.us = dict(self.cn, symbol="usTEST", code="TEST", market="US", refreshMs=1000)

    def page(self, cls):
        widget = cls(self.host)
        self.addCleanup(widget.close)
        return widget

    def test_mixed_rates_coalesce_and_errors_do_not_back_up(self):
        from native_main import QuotePoller
        rows = [self.us, self.cn, dict(self.cn,symbol="sh600001"),
                dict(self.cn,symbol="sh999999",refreshMs=30000), dict(symbol="hkTEST")]
        page = SimpleNamespace(quote_targets=lambda: rows, apply_quotes=Mock())
        self.host.pages = SimpleNamespace(currentWidget=lambda:page)
        poller = QuotePoller(self.host)
        poller.poll(page, 5)
        calls = self.host.request.call_args_list
        self.assertEqual([c.args[:2] for c in calls], [
            ("/api/quotes", dict(symbols="usTEST", fast="1")),
            ("/api/quotes", dict(symbols="sh600000,sh600001", fast="1"))])
        poller.poll(page, 6)
        self.assertEqual(len(calls), 2)
        calls[0].kwargs["on_error"]("延迟")
        calls[1].args[2]({"sh600000":self.cn})
        page.apply_quotes.assert_called_once_with({"sh600000":self.cn})
        poller.poll(page, 6.01)
        self.assertEqual(len(calls), 3)
        calls[2].args[2]({"usTEST":self.us})
        poller.poll(page, 7)
        self.assertEqual(len(calls), 5)
        self.host.pages.currentWidget=lambda:None
        calls[3].args[2]({"usTEST":self.us})
        self.assertEqual(page.apply_quotes.call_count, 2)

    def test_background_and_closed_detail_skip_fast_refresh(self):
        from native_main import Window
        page=SimpleNamespace(quote_targets=lambda:[dict(self.cn, refreshMs=30000)])
        host=SimpleNamespace(clock=Mock(), isMinimized=lambda:False, isActiveWindow=lambda:False,
                             last_load=1, live=Mock(), refresh=Mock(),
                             pages=SimpleNamespace(currentIndex=lambda:4,currentWidget=lambda:page))
        with patch("native_main.time.monotonic",return_value=9):
            Window.tick(host)
            host.live.poll.assert_not_called()
            host.isActiveWindow=lambda:True
            Window.tick(host)
            host.refresh.assert_not_called()
        with patch("native_main.time.monotonic",return_value=31):
            Window.tick(host)
            host.refresh.assert_called_once()

    def test_trade_preserves_limit_and_quantity_and_never_refreshes_account(self):
        from native_trade import TradePage
        trade=self.page(TradePage)
        trade._use(self.cn)
        trade.kind.setCurrentIndex(trade.kind.findData("limit"))
        trade.limit.setText("11.88")
        trade.qty.setText("800")
        newer=dict(self.cn,price=13,asof="2026-12-21 10:03:12")
        trade.apply_quotes({"sh600000":newer})
        trade.apply_quotes({"sh600000":self.cn})
        self.assertEqual(trade.quote, newer)
        self.assertEqual((trade.limit.text(),trade.qty.text()), ("11.88","800"))
        self.host.request.assert_not_called()

    def test_watchlist_resorts_without_rolling_back_newer_prices(self):
        from native_quotes import QuotesPage
        page=self.page(QuotesPage)
        page.rows=[self.cn,dict(self.us,price=15)]
        page.sort(2)
        page.refresh()
        newer=dict(self.cn,price=16,asof="2026-12-21 10:03:12")
        page.apply_quotes({"sh600000":newer})
        self.assertEqual(page.grid.item(0,2).text(),"16.00")
        self.assertEqual(page.rows[0],newer)
        page.apply_quotes({"sh600000":self.cn})
        self.assertEqual(page.rows[0],newer)

    def test_visible_indices_update_prices_and_tooltips_without_rebuilding_overview(self):
        from native_home import HomePage, _Quote
        home=self.page(HomePage)
        index=dict(self.cn, symbol="sh000001", market="INDEX", spark=[10,11,12])
        home.data=dict(indices=[index],globalIndices=[index])
        home.index_cards=[_Quote(index,self.host,kind) for kind in ("index","global")]
        for widget in home.index_cards:self.addCleanup(widget.close)
        newer=dict(index,price=13,asof="2026-12-21 10:03:12")
        newer.pop("spark")
        home.apply_quotes({"sh000001":newer})
        for widget in home.index_cards:
            self.assertEqual(widget.q["price"],13)
            self.assertEqual(widget.q["spark"],[10,11,12])
            self.assertIn("10:03:12",widget.toolTip())
            widget.click()
            self.assertEqual(self.host.open_symbol.call_args.args[1]["price"],13)
        self.host.request.assert_not_called()

    def test_minute_endpoint_is_a_single_observation_and_slow_history_cannot_rewind_it(self):
        from native_detail import DetailPage
        now=datetime.fromisoformat("2026-12-21 10:04+08:00")
        self.enterContext(patch("intraday.sessions.market_time",return_value=now))
        detail=self.page(DetailPage)
        detail.show_symbol("sh600000", self.cn)
        minutes=[dict(time="2026-12-21 10:03", close=11, volume=3)]
        bars,axis=intraday.chart(self.cn, minutes)
        result=dict(quote=self.cn, bars=bars, timeAxis=axis, source="公开")
        self.host.request.call_args.args[2](result)
        detail.refresh()
        for stamp in ("12","14"):
            q=dict(self.cn,price=14,asof="2026-12-21 10:03:"+stamp,bids=[[14,4]])
            detail.apply_quotes({"sh600000":q})
        self.host.request.call_args.args[2](result)
        self.assertEqual(detail.expiry.quote, q)
        self.assertEqual(len(detail.chart.bars),2)
        self.assertEqual(len(detail.chart.axis["offsets"]),2)
        self.assertEqual(detail.chart.bars[-1]["time"], q["asof"])
        self.assertEqual(detail.chart.bars[-1]["close"], 14)
        self.assertIsNone(detail.chart.bars[-1]["volume"])
        self.assertEqual(detail.chart.bars[0]["volume"],3)
        self.assertIn("14.00",detail.side.toPlainText())
        self.assertIn(q["asof"],detail.history.text())

    def test_us_overnight_uses_beijing_clock_and_snapshot_cannot_move_line(self):
        from native_detail import live_detail
        now=datetime.fromisoformat("2026-12-21 10:04+08:00")
        local=sessions.market_time("US",now)
        session=sessions.us_stock_session(now)
        self.enterContext(patch("intraday.sessions.market_time",return_value=local))
        self.enterContext(patch("intraday.sessions.us_stock_session",return_value=session))
        q=freshness.display_quote(dict(self.us,asof="2026-12-20 21:03:10",session=session))
        minutes=[dict(time="2026-12-20 21:03", close=11, volume=3)]
        bars,axis=intraday.chart(q,minutes)
        bars,axis=intraday.beijing_chart(q,bars,axis)
        result=dict(quote=q,bars=bars,timeAxis=axis)
        for period in ("time","5d"):
            newer=dict(q,asof="2026-12-20 21:03:13",price=13)
            updated=live_detail(result,newer,period)
            self.assertEqual(updated["bars"][-1]["time"],"2026-12-21 10:03:13")
            self.assertEqual(updated["bars"][-1]["close"],13)
            self.assertEqual(updated["timeAxis"]["zone"], "北京时间")
            snapshot=live_detail(updated,dict(newer,snapshot=True,price=17),period)
            self.assertEqual(snapshot["bars"],updated["bars"])

    def test_live_candles_preserve_historical_crosshair_and_follow_current_price(self):
        from native_detail import DetailPage
        page=self.page(DetailPage)
        q=dict(self.cn,livePeriods=["day","week","month"],candleDay="2026-12-21")
        page.show_symbol(q["symbol"], q)
        for period in q["livePeriods"]:
            page.change_period(period)
            bars=[dict(time=d,open=10,close=11,high=12,low=9,volume=10)
                  for d in ("2026-11-20","2026-12-21")]
            q=dict(q,price=12)
            self.host.request.call_args.args[2](dict(quote=q,bars=bars))
            left, right, _, _ = page.chart._viewport()
            page.chart.pointer=left+(right-left)*.25
            page.chart._sync_cursor()
            q=dict(q,price=13.125,asof="2026-12-21 10:03:15")
            page.apply_quotes({q["symbol"]:q})
            self.assertEqual(page.chart.candle_index,0)
            self.assertEqual(page.price.text(),"11.000 CNY")
            self.assertEqual(page.chart.bars[-1]["close"],13.125)
            self.assertEqual(page.chart.bars[-1]["volume"],10)
            page.chart.pointer=page.chart.width()-10
            page.chart._sync_cursor()
            self.assertEqual(page.price.text(),"13.125 CNY")
            self.assertIn("最新价",page.candle_title.text())
