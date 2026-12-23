"""Exercise the desktop cold start without opening a real profile or requesting quotes."""
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop only")
class LiveOverviewTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", PAPER_OFFLINE="1"))
        from PySide6.QtWidgets import QApplication
        from native_home import HomePage
        self.qt=QApplication.instance() or QApplication([])
        self.host=SimpleNamespace(session={"sessionId":"testing"},request=Mock(),open_symbol=Mock())
        self.home=HomePage(self.host)
        self.addCleanup(self.home.close)
        self.waiting=dict(market="CN",liveStatus="loading",liveMessage="正在联网汇总全市场行情",
                          asof="",indices=[],globalIndices=[],comparison=None,concepts=None,
                          up=None,down=None,flat=None,amount=None,volume=None,gainers=[],losers=[],
                          session=dict(zone="北京时间",state="break",lastSession="2026-12-23"))
        self.index=dict(symbol="sh000001",name="上证指数",price=3200,pct=.1,market="INDEX",
                        source="测试",asof="2026-12-23 11:30:00",refreshMs=2000)

    def update(self,d):
        self.home.refresh()
        self.host.request.call_args.args[2](d)

    def labels(self):
        from PySide6.QtWidgets import QLabel
        return " ".join(w.text() for w in self.home.scroll.widget().findChildren(QLabel))

    def test_independent_data_before_breadth_and_then_ready(self):
        from native_home import _Breadth
        self.update(self.waiting)
        self.assertIn("正在联网",self.home.stamp.text())
        self.assertIn(self.waiting["liveMessage"],self.labels())
        self.assertNotIn("全球指数",self.labels())
        self.assertEqual(self.home.quote_targets(),[])
        partial=dict(self.waiting,indices=[self.index],globalIndices=[self.index],
                     sectors=[dict(name="示例",flow=100,pct=.2)],sectorSource="样本",
                     concepts=dict(rows=[],industryReport=None,names={},industries=[]),
                     comparison=dict(date="2026-12-23",prevDate="2026-12-22",asof=self.index["asof"],
                                     intraday=True,amount=1.23e8,volume=3e8))
        self.update(partial)
        self.assertIn("板块热力图",self.labels())
        self.assertIn("全球指数",self.labels())
        self.assertIn("1.23 亿元",self.labels())
        self.assertNotIn("涨幅榜",self.labels())
        self.assertIsNone(self.home.scroll.widget().findChild(_Breadth))
        self.assertEqual(len(self.home.index_cards),2)
        self.home.apply_quotes({"sh000001":dict(self.index,price=3201,asof="2026-12-23 11:30:01")})
        ready=dict(partial,liveStatus="ready",up=11,flat=1,down=12,distribution=[0]*11,
                   source="公开",asof=self.index["asof"])
        self.update(ready)
        self.assertFalse(self.home.awaiting_summary())
        self.assertIn("2026-12-23",self.home.stamp.text())
        self.assertIn("涨幅榜",self.labels())
        self.assertIsNotNone(self.home.scroll.widget().findChild(_Breadth))
        self.assertEqual(self.home.index_cards[0].q["price"],3201)

    def test_retry_is_coalesced_and_ignores_requests_from_previous_tab(self):
        self.update(dict(self.waiting,liveStatus="retry",liveMessage="行情源暂时不可用"))
        self.assertIn("自动重试",self.home.stamp.text())
        self.assertIn("行情源暂时不可用",self.labels())
        self.assertTrue(self.home.awaiting_summary())
        self.home.refresh()
        pending=self.host.request.call_args
        self.home.refresh()
        self.assertEqual(self.host.request.call_count,2)
        self.home._switch("HK")
        self.assertEqual(self.host.request.call_count,3)
        pending.args[2](self.waiting)
        self.assertIsNone(self.home.data)
        self.host.request.call_args.kwargs["on_error"]("读取失败")
        self.assertIn("自动重试",self.home.stamp.text())
        self.update(dict(self.waiting,market="HK"))
        self.assertEqual(self.home.data["market"],"HK")

    def test_foreground_two_second_poll_only_while_waiting(self):
        from native_main import Window
        pages=SimpleNamespace(currentIndex=lambda:0,currentWidget=lambda:self.home)
        host=SimpleNamespace(clock=Mock(),isMinimized=lambda:False,isActiveWindow=lambda:True,
                             last_load=1,live=Mock(),refresh=Mock(),pages=pages)
        self.update(self.waiting)
        with patch("native_main.time.monotonic",return_value=3):
            Window.tick(host)
            host.refresh.assert_called_once()
            host.refresh.reset_mock()
            host.isMinimized=lambda:True
            Window.tick(host)
            host.isMinimized=lambda:False
            pages.currentIndex=lambda:3
            Window.tick(host)
            pages.currentIndex=lambda:0
            self.home.data={"liveStatus":"ready"}
            Window.tick(host)
            host.refresh.assert_not_called()
        with patch("native_main.time.monotonic",return_value=11):
            Window.tick(host)
            host.refresh.assert_called_once()

    def test_warmup_at_desktop_start_only_when_online(self):
        import native_backend as nb
        with patch.object(nb.app,"initialize"), patch.object(nb.agent,"start"), \
                patch.object(nb.DesktopSession,"_restore",return_value={"sessionId":"testing"}), \
                patch.object(nb.market,"warmup") as start:
            with patch.object(nb.market,"OFFLINE",True):
                nb.DesktopSession()
                start.assert_not_called()
            with patch.object(nb.market,"OFFLINE",False):
                nb.DesktopSession()
                start.assert_called_once()
