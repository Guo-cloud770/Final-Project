"""Exercise the desktop with isolated ledgers, no browser and no local server."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import importlib.util
import time

import app
import auth
import market
from native_backend import DesktopSession


class NativeTests(unittest.TestCase):
    def setUp(self):
        data=Path(self.enterContext(tempfile.TemporaryDirectory()))
        for target,attr,value in [(app,"DATA",data),(market,"OFFLINE",True),
                (market,"CLOSE_DIR",data),(auth,"KEY",b"")]:
            self.enterContext(patch.object(target,attr,value))
        for name in ("app.serve","app.webbrowser.open","app.LocalServer"):
            self.enterContext(patch(name,side_effect=AssertionError("desktop tried to use HTTP")))
        self.session=DesktopSession()
        self.addCleanup(lambda:self.session.close())

    def call(self,route,post=False,**data):
        return self.session.execute("/api/"+route,data,post,self.session.generation)

    def test_practice_account_retained_and_locked_to_session(self):
        self.assertTrue(self.session.profile["user"]["guest"])
        old=self.session.generation
        stats=self.call("state")["state"]
        self.assertEqual(len(stats["wallets"]),7)
        self.call("trade",True,action="configure",market="CN",initial=200000)
        self.call("trade",True,action="claim")
        self.call("watch",True,symbol="sh600519",add=False)
        self.call("logout",True)
        with self.assertRaises(app.LoginRequired):
            self.session.execute("/api/trade",dict(action="claim"),True,old)
        self.session.close()
        self.session=DesktopSession()
        stats=self.call("state")["state"]
        self.assertEqual(stats['cards'],1)
        self.assertEqual(stats['wallets']['CN']['initial'],200000)
        self.assertNotIn("sh600519",self.session.profile["watch"])

    @unittest.skipUnless(importlib.util.find_spec("PySide6"),"install PySide6-Essentials for desktop tests")
    def test_native_crypto_paths_follow_breaks_without_inventing_cursor_values(self):
        self.enterContext(patch.dict(os.environ,{"QT_QPA_PLATFORM":"offscreen"}))
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QApplication
        from native_detail import PriceChart, BLUE, GOLD
        application = QApplication.instance() or QApplication([])
        chart = PriceChart()
        chart.resize(900, 440)
        points = [0, 7, 18, 80, 90]
        bars = [dict(time=f"2026-12-21 {7+i//60:02d}:{i%60:02d}",
                     exchangeTime=f"2026-12-20 {18+i//60:02d}:{i%60:02d}", close=41000+i, volume=1)
                for i in points]
        axis = dict(cryptoDate="2026-12-21", zone="北京时间", minutes=1380, offsets=points,
                    ticks=[[0,"07:00"],[1020,"次日00:00"],[1380,"次日06:00"]], breaks=[3])
        quote = dict(symbol="USFUT_BTC", market="USFUT", asof=bars[-1]["exchangeTime"],
                     beijingAsOf=bars[-1]["time"], prev=40900)
        chart.load(dict(quote=quote, bars=bars, timeAxis=axis), "time")
        self.assertEqual(chart.base, quote["prev"])
        paths = {BLUE:[], GOLD:[]}

        class Recorder(QPainter):
            def strokePath(self, path, pen):
                color = pen.color().name()
                if color in paths:
                    paths[color].append(path.elementCount())
                return super().strokePath(path, pen)

        image = QImage(chart.size(), QImage.Format_ARGB32)
        painter = Recorder(image)
        try:
            chart._paint(painter)
        finally:
            painter.end()
        self.assertEqual(paths, {BLUE:[3,2], GOLD:[3,2]})
        self.assertIsNone(chart._time_cursor(4 * chart.step, 0))
        self.assertEqual(chart._time_cursor(7 * chart.step, 0), 1)
        self.assertEqual(chart._time_cursor(91 * chart.step, 0), 4)
        self.assertEqual(chart._time_cursor(1380 * chart.step, 0), 4)

    @unittest.skipUnless(importlib.util.find_spec("PySide6"),"install PySide6-Essentials for desktop tests")
    def test_native_navigation(self):
        self.enterContext(patch.dict(os.environ,{"QT_QPA_PLATFORM":"offscreen"}))
        from native_main import Window,QApplication,STYLE
        import sys
        errors=[]
        self.enterContext(patch.object(sys,"excepthook",lambda *args:errors.append(args[0].__name__)))
        a=QApplication.instance() or QApplication([])
        a.setStyleSheet(STYLE)
        w=Window(self.session)
        def wait():
            deadline=time.monotonic()+8
            while w.pending and time.monotonic()<deadline:
                a.processEvents()
                time.sleep(.01)
            a.processEvents()
            self.assertFalse(w.pending)
            self.assertEqual(errors,[])
        try:
            w.show()
            wait()
            self.assertIsNotNone(w.home.data)
            w.go(1)
            wait()
            self.assertEqual(len(w.quotes.rows),len(self.session.profile["watch"]))
            w.search.setText("600519")
            w.lookup()
            wait()
            self.assertEqual(w.quotes.rows[0]["symbol"],"sh600519")
            w.quotes.pick(0,0)
            wait()
            self.assertTrue(w.detail.isVisible())
            w.trade("sh600519")
            wait()
            self.assertEqual(w.trading.quote["symbol"],"sh600519")
            w.go(3)
            wait()
            self.assertEqual(w.account.grid.rowCount(),7)
            w.account.claim.click()
            wait()
            self.assertIn("1 张",w.account.ncards.text())
        finally:
            w.close()
            w.pool.waitForDone()

