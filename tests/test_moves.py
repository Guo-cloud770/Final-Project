"""Synthetic edge cases and integration checks against the dated bundled records."""
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import market
from moves import market_moves, stock_moves


def quote(**changes):
    return dict(dict(symbol="sh600519", market="CN", price=103, prev=100, high=103,
                     open=100, pct=3, asof="2026-12-18 15:30:00"), **changes)


def minutes(start="2026-12-18 10:00", n=6):
    stamp = datetime.fromisoformat(start)
    return [dict(time=(stamp+timedelta(minutes=i)).isoformat(" ",timespec="minutes"),
                 close=100 if i<n-1 else 103,volume=200) for i in range(n)]


def daily(date):
    return [dict(time=(date-timedelta(days=i)).date().isoformat(), volume=200 if not i else 100,
                 close=1) for i in range(5,-1,-1)]


def labels(result):
    return [item["label"] for item in result["items"]]


class MovesTests(unittest.TestCase):
    def test_five_minutes_and_reference(self):
        m = stock_moves(quote(),minutes(),[],dict(symbol="sh000001",name="上证指数",
                                            pct=.2,asof="2026-12-18 16:15:00"))
        self.assertEqual(labels(m),["5 分钟急涨","相对表现"])
        self.assertIn("2.80",m["items"][1]["text"])
        self.assertEqual(m["items"][0]["time"],"10:05")
        self.assertNotEqual(m["items"][0]["text"],m["title"])
        bars = minutes()
        bars[-1]["close"] = 96
        self.assertIn("5 分钟急跌",labels(stock_moves(quote(price=96,pct=-4),bars,[])))

    def test_incomplete_minute_window(self):
        halted = minutes()
        halted[2]["volume"]=0
        for bars in (halted,minutes("2026-12-18 11:29"),minutes("2026-12-17 10:00"),
                     minutes("2026-12-18 14:58"),minutes()[:2]+minutes()[3:]):
            self.assertNotIn("5 分钟急涨",labels(stock_moves(quote(),bars,[])))
        self.assertNotIn("5 分钟急涨",labels(stock_moves(
            quote(asof="2026-12-18 10:04:59"),minutes(),[])))

    def test_volume_signals_and_half_days(self):
        bars = minutes(n=21)
        bars[-1]["volume"]=600
        result = stock_moves(quote(),bars,[])
        self.assertIn("单分钟放量",labels(result))
        self.assertIn("变动 +3.00%",str(result))
        bars[7]["volume"]=None
        self.assertNotIn("单分钟放量",labels(stock_moves(quote(),bars,[])))
        for group,date,clock in (("CN","2026-12-18","15:00"),("HK","2026-12-24","12:00"),
                                 ("US","2026-11-27","13:00")):
            close = datetime.fromisoformat(date+" "+clock)
            for offset,expect in ((-1,False),(1,True)):
                stamp = (close+timedelta(seconds=offset)).isoformat(" ")
                m = stock_moves(quote(market=group,asof=stamp),[],daily(close))
                self.assertEqual("全日放量" in labels(m),expect)
                self.assertNotIn("高位回落",labels(m))
            stale = stock_moves(quote(market=group,asof=stamp,volume=225),[],daily(close))
            self.assertNotIn("全日放量",labels(stale))

    def test_wrong_benchmark_time_or_market(self):
        for symbol,time in [("idxSPX","2026-12-18 10:30:00"),("sh000001","2026-12-17 10:30:00"),
                            ("sh000001","2026-12-18 10:28:59")]:
            ref = dict(symbol=symbol,name="指数",pct=.5,asof=time)
            r = stock_moves(quote(asof="2026-12-18 10:30:00"),[],[],ref)
            self.assertNotIn("相对表现",labels(r))

    def test_missing_or_stale(self):
        self.assertEqual(labels(stock_moves({},[],[])),["数据不足"])
        self.assertEqual(labels(market_moves({})),["数据不足"])
        d = dict(market="CN",asof="2026-12-18 10:30:00",up=20,down=70,flat=10,
                 comparison=dict(date="2026-12-18",prevDate="2026-12-17",asof="2026-12-18 15:00:00",
                                 intraday=False,amountDelta=2e8),
                 sectors=[dict(name="银行",pct=3),dict(name="消费",pct=-5)])
        r = market_moves(d)
        self.assertEqual(r["tone"],"down")
        self.assertEqual(labels(r),["涨跌分布"])
        d["comparison"].update(intraday=True,asof="2026-12-18 10:30:00")
        self.assertIn("同期对比",labels(market_moves(d)))

    def test_currency_and_half_session(self):
        for group,day,end,unit in (("HK","2026-12-24","12:00","亿港元"),("US","2026-11-27","13:00","亿美元")):
            c = dict(date=day,prevDate="2026-11-25",asof=day+" "+end+":00",amountDelta=3.75e8)
            r = market_moves(dict(market=group,comparison=c,asof=day+" "+end[:2]+":03:00"))
            self.assertIn("3.75 "+unit,r["items"][0]["text"])

    def test_bundled_real_history(self):
        with patch.object(market,"OFFLINE",True), patch.object(market,"_cache",{}):
            d = market.overview("CN")
            reads = [market_moves(d)]
            for group in ("CN","HK","US","CNOPT","CNFUT","USOPT","USFUT"):
                q = market.search("",group)[0]
                reads.append(stock_moves(q,market.detail(q["symbol"],"time")["bars"],
                                         market.detail(q["symbol"],"day")["bars"]))
            for result in reads:
                self.assertIn(result["tone"],("up","down","flat"))
                self.assertTrue(1<=len(result["items"])<=5)
                self.assertTrue(result["asof"])
                self.assertNotEqual(result["title"],result["items"][0]["text"])
            if d["asof"][:10]=="2026-12-18":
                self.assertIn("47.74 亿元",str(reads[0]))
                self.assertIn("70.84 亿股",str(reads[0]))
                self.assertIn("每股平均成交金额",str(reads[0]))
                self.assertIn("上证指数",reads[0]["title"])
                self.assertIn("14:35",str(reads[1]))
