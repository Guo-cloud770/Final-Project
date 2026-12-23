"""Trading-date labels, both displayed and derived. No account or live I/O."""
from datetime import datetime
import importlib.util
import json
import os
import unittest
from unittest.mock import patch

import intraday
import market


def candle(stamp, value=10):
    return dict(time=stamp, open=value-1, high=value+1, low=value-2, close=value,
                volume=200, amount=200*value)


class DateTests(unittest.TestCase):
    def test_holiday_cross_year_and_incomplete_periods(self):
        dates = ["2025-12-30", "2025-12-31", "2026-01-02", "2026-04-29",
                 "2026-04-30", "2026-05-06", "2026-05-07"]
        rows = [candle(d, i+10) for i,d in enumerate(dates)]
        for period, ends in [
            ("week", ["2026-01-02", "2026-04-30", "2026-05-07"]),
            ("month", ["2025-12-31", "2026-01-02", "2026-04-30", "2026-05-07"]),
        ]:
            bars = intraday.aggregate_daily(rows, period)
            self.assertEqual([b["time"] for b in bars], ends)
            self.assertEqual(bars[-1], dict(candle(ends[-1],16), open=14, low=13,
                                            volume=400, amount=6200))
            self.assertEqual(intraday.aggregate_daily(rows[:-1],period)[-1]["time"], "2026-05-06")
        self.assertEqual(rows[0], candle(dates[0]))

    def test_world_index_uses_daily_observations_not_calendar_ends(self):
        days = ["2026-04-27", "2026-04-30", "2026-05-06"]
        ticks = [int(datetime.fromisoformat(d+"T09:00:00+09:00").timestamp()) for d in days]
        values = {k:[candle(d,10+i)[k] for i,d in enumerate(days)]
                  for k in ("open","high","low","close","volume")}
        source = dict(meta=dict(gmtoffset=32400), timestamp=ticks, indicators=dict(quote=[values]))
        with patch.object(market,"_read",return_value=json.dumps(dict(chart=dict(result=[source])))) as read:
            for period in ("week","month"):
                _, bars = market._yahoo("idxN225",period)
                self.assertIn("interval=1d", read.call_args.args[0])
                self.assertEqual([b["time"] for b in bars], days[1:])
                self.assertEqual(bars[0]["volume"], 400)
                self.assertEqual(bars[0]["close"], 11)

    def test_five_day_does_not_offer_a_future_minute(self):
        now = datetime.fromisoformat("2026-12-21T10:03:28+08:00")
        for venue, stamp in (("CN","2026-12-21 10:03"), ("US","2026-12-20 21:03")):
            rows = [candle(stamp), candle(stamp[:-1]+"4")]
            self.assertEqual(intraday.five_day_points(dict(market=venue),rows,now), rows[:1])


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop only")
class ChartDrawingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"QT_QPA_PLATFORM":"offscreen"}))
        from PySide6.QtWidgets import QApplication
        from native_detail import PriceChart
        self.app = QApplication.instance() or QApplication([])
        self.chart = PriceChart()
        self.chart.resize(400,310)
        self.addCleanup(self.chart.close)
        self.quote = dict(symbol="sh600000", market="CN", price=10)

    def render_labels(self, x):
        from PySide6.QtGui import QPainter, QImage
        labels, rules, points = [], [], []

        class Recorder(QPainter):
            def drawText(self, rect, align, text):
                labels.append((rect, text, self.pen().color().name()))
                return super().drawText(rect,align,text)

            def drawLine(self, start, end):
                if self.pen().color().name()=="#7390ba" and start.y()==end.y():
                    rules.append(start)
                return super().drawLine(start,end)

            def drawEllipse(self, point, rx, ry):
                if rx==ry==3:
                    points.append(point)
                return super().drawEllipse(point,rx,ry)

        self.chart.pointer = x
        self.chart._sync_cursor()
        image = QImage(self.chart.size(),QImage.Format_ARGB32)
        painter = Recorder(image)
        try:
            self.chart._paint(painter)
        finally:
            painter.end()
        self.rules, self.points = rules, points
        self.caption = next((v for r,v,_ in labels if r.top()==0 and r.left()==0), "")
        self.price_labels = [(r,v,c) for r,v,c in labels if r.right()<=self.chart.gutter]
        return [(r,v,c) for r,v,c in labels if r.top()>286]

    def check_tag(self, x, expected):
        labels = self.render_labels(x)
        tag, = [r for r,text,color in labels if text==expected and color=="#1756ad"]
        self.assertEqual(tag.height(),16)
        self.assertGreaterEqual(tag.left(),0)
        self.assertLessEqual(tag.right(),self.chart.width())
        self.assertFalse(any(r.intersects(tag) for r,_,color in labels if color!="#1756ad"))
        return tag

    def test_last_point_tracks_ticks_not_pointer_in_empty_space(self):
        axis = dict(minutes=240, offsets=[0,30.75],ticks=[[0,"09:30"],[120,"11:30/13:00"],[240,"15:00"]])
        bars = [candle("2026-12-21 09:30"), dict(candle("2026-12-21 10:00:45"), quoteOnly=True)]
        payload = dict(quote=self.quote,bars=bars,timeAxis=axis)
        self.chart.load(payload,"time")
        tag = self.check_tag(348,"12-21 10:00")
        self.assertAlmostEqual(tag.center().x(),self.chart.gutter+30.75*self.chart.step)
        self.assertFalse(any(c=="#1756ad" for _,_,c in self.render_labels(76)))
        self.assertFalse(any(c=="#1756ad" for _,_,c in self.render_labels(None)))
        bars.append(candle("2026-12-21 10:01"))
        axis["offsets"].append(31)
        self.chart.load(payload,"time")
        self.check_tag(348,"12-21 10:01")
        self.chart.load(dict(payload,bars=bars[:1],timeAxis=dict(axis,offsets=[0])),"time")
        self.check_tag(348,"12-21 09:30")

    def test_midnight_and_narrow_right_edge(self):
        bars = [candle("2026-12-21 23:59"),candle("2026-12-22 00:01:03")]
        self.chart.load(dict(quote=self.quote,bars=bars),"5d")
        self.check_tag(345,"12-22 00:01")
        for period in ("day","week","month"):
            self.chart.load(dict(quote=self.quote,bars=[candle("2026-04-30")]*30),period)
            self.check_tag(394,"2026-04-30")
            self.assertEqual(self.chart.candle_index,29)

    def test_price_tag_covers_price_tick_and_follows_the_point(self):
        for period,price,digits in [
                ("time",0.1234,4),("5d",13.456,3),("day",42.55,2),
                ("week",123456.789,3),("month",9876543.21,2)]:
            with self.subTest(period=period):
                quote = dict(self.quote,price=price,prev=price)
                row = dict(time="2026-12-21 10:00" if period in ("time","5d") else "2026-12-21",
                           open=price,low=price,high=price,close=price,volume=200,
                           forming=period=="month")
                axis = dict(minutes=240,offsets=[30],ticks=[[0,"09:30"],[240,"15:00"]])
                self.chart.load(dict(quote=quote,bars=[row],timeAxis=axis),period)
                self.render_labels(345)
                if period in ("day","week","month"):
                    prefix = "现 " if row["forming"] else "收 "
                    self.assertIn(prefix + f"{price:.{digits}f}", self.caption)
                rule, = self.rules
                point, = self.points
                tag, = [r for r,val,color in self.price_labels
                        if color=="#1756ad" and val==f"{price:.{digits}f}"]
                self.assertEqual(tag.height(),16)
                self.assertGreaterEqual(tag.left(),0)
                self.assertLessEqual(tag.right(),rule.x())
                self.assertAlmostEqual(tag.center().y(),rule.y())
                self.assertAlmostEqual(tag.center().y(),point.y())
                self.assertFalse(any(r.intersects(tag) for r,_,c in self.price_labels if c!="#1756ad"))
                self.render_labels(None)
                self.assertFalse(self.rules or self.points)
                self.assertFalse(any(c=="#1756ad" for _,_,c in self.price_labels))
                self.assertTrue(any(r.intersects(tag) and v==f"{price:.{digits}f}"
                                    for r,v,_ in self.price_labels))


if __name__ == "__main__":
    unittest.main()
