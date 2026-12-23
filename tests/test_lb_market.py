"""Offline Longbridge wire-format fixtures; no auth files, programs or sockets."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import unittest
from unittest.mock import Mock, patch

import freshness
import intraday
import lb_market as lb


def epoch(local):
    return int(datetime.fromisoformat(local).timestamp())


def quote(ticker, stamp, price="12.55", volume="514", **kwargs):
    return dict(symbol=ticker, last_done=price, prev_close="12.50", volume=volume,
                timestamp=str(stamp), turnover="6447.5", high="12.72", low="12.36", **kwargs)


def tick(stamp, price="13.20", size="15", phase=3, kind=""):
    return dict(timestamp=str(stamp), price=price, volume=size, trade_session=phase, trade_type=kind)


class FakeAPI:
    class APIError(OSError):
        code = 301606

    def __init__(self):
        self.rows = []
        self.prints = []
        self.lines = []
        self.calls = []
        self.timeout = None

    def post(self, path, payload, timeout):
        self.calls.append((path, payload))
        self.timeout = timeout
        if path == "/v1/quote/quotes":
            return {"secu_quote": self.rows}
        if path == "/v1/quote/trades":
            return {"symbol": payload["symbol"], "trades": self.prints}
        if path == "/v1/quote/intraday":
            return {"symbol": payload["symbol"], "lines": self.lines}
        raise AssertionError(path)


class Longbridge(unittest.TestCase):
    def setUp(self):
        self.now = epoch("2026-12-20T21:35:05-05:00")
        self.old = epoch("2026-12-18T16:00:00-05:00")
        self.base = {s: dict(symbol=s, market=m, name=s, code=s[2:], price=11.0, prev=10.0,
                             asof="2026-12-18 16:00:00", snapshot=True, volume=9999,
                             ratio=4, asks=[[11, 1]], ticker=s, source="旧数据")
                     for s, m in (("usAAPL","US"),("hk00700","HK"),("sh600519","CN"),
                                  ("sz000001","CN"),("sh000001","INDEX"),("bj920001","CN"))}
        self.api = FakeAPI()
        self.regular = quote("AAPL.US", self.old)
        self.api.rows = [self.regular]
        for p in (patch.object(lb, "_client", return_value=self.api),
                  patch.object(lb, "_now", side_effect=lambda:datetime.fromtimestamp(self.now, lb.timezone.utc)),
                  patch.object(lb, "_last_poll", {}),
                  patch.object(lb, "_observed", {})):
            p.start()
            self.addCleanup(p.stop)

    def fetch(self):
        return lb.fetch(["usAAPL"], self.base)

    def test_three_markets_overnight_and_units(self):
        self.regular["over_night_quote"] = quote("AAPL.US", self.now-1, volume="1902")
        self.api.rows += [quote(code, self.now-2) for code in ("600519.SH", "000001.SZ", "700.HK")]
        out = lb.fetch(list(self.base), self.base)
        self.assertEqual(set(out), {"sh600519","sz000001","hk00700","usAAPL"})
        self.assertEqual(set(self.api.calls[0][1]["symbol"]), {"600519.SH","000001.SZ","700.HK","AAPL.US"})
        for symbol in ("sh600519","sz000001","hk00700"):
            q = out[symbol]
            self.assertEqual((q["volume"], q["asof"]), (514 if symbol == "hk00700" else 51400,
                                                       "2026-12-21 10:35:03"))
            self.assertEqual(q["volumeScope"], "longbridge:2026-12-21:regular")
            self.assertFalse(q["extendedPrint"])
        q = out["usAAPL"]
        self.assertEqual((q["asof"], q["tradeDay"]), ("2026-12-20 21:35:04","2026-12-21"))
        self.assertEqual((q["phase"],q["volumeScope"]), ("overnight","longbridge:2026-12-21:overnight"))
        self.assertEqual((q["volume"], q["pct"], q["amount"]), (1902,0.4,6447.5))
        self.assertEqual(q["asks"], [])
        self.assertTrue(q["extendedPrint"])
        self.assertFalse(freshness.annotate(q,self.now)["stale"])
        self.assertTrue(freshness.annotate(q,self.now+60)["stale"])
        self.assertTrue(self.base["usAAPL"]["snapshot"])
        self.assertEqual(q["ticker"], "usAAPL")
        self.assertEqual(len(self.api.calls), 1)

    def test_slots_dst_and_no_synthetic_print(self):
        for hour, phase, slot in (("04:00","pre","pre_market_quote"), ("09:30","regular",None),
                                  ("16:01","post","post_market_quote")):
            self.now = epoch(f"2026-06-17T{hour}:20-04:00")
            self.base["usAAPL"]["asof"] = "2026-06-16 16:00:00"
            row = quote("AAPL.US", self.now)
            self.api.rows = [row if slot is None else dict(self.regular, **{slot:row})]
            q = self.fetch()["usAAPL"]
            self.assertEqual(q["phase"], phase)
            self.assertEqual(q["extendedPrint"], phase != "regular")
            self.assertFalse(freshness.annotate(q,self.now)["stale"])
            self.base["usAAPL"]["asof"] = q["asof"]
            self.assertEqual(self.fetch(), {})

    def test_reject_stale_wrong_phase_halt_and_malformed(self):
        self.api.prints = [tick(self.now, phase=2),tick(self.old),tick(self.now+30),
                           tick(self.now, size="0"),tick(self.now, kind="P"),tick(self.now, price="NaN")]
        for item in (None, {}, {"bid":"12", "ask":"13"}, quote("AAPL.US", self.old),
                     quote("AAPL.US", self.now+600),quote("AAPL.US", self.now, volume="2.5"),
                     quote("AAPL.US", self.now, price="nan")):
            self.regular["over_night_quote"] = item
            self.assertEqual(self.fetch(), {})
        self.regular.update(over_night_quote=quote("AAPL.US",self.now), trade_status=1)
        self.api.prints = [tick(self.now)]
        self.assertEqual(self.fetch(), {})
        self.api.rows = [quote("MSFT.US", self.now), None]
        self.assertEqual(self.fetch(), {})
        self.assertEqual(lb.minutes("sh000001"), [])
        self.assertEqual(lb.minutes("usAAPL&secret"), [])

    def test_trade_fallback_overlap_and_midnight(self):
        self.now = epoch("2026-12-20T23:59:59-05:00")
        self.api.prints = [tick(self.now-1), tick(self.now, size="10"), tick(self.now, size="100")]
        with ThreadPoolExecutor(4) as workers:
            rows = list(workers.map(lambda _: self.fetch()["usAAPL"], range(8)))
        self.assertEqual({q["volume"] for q in rows}, {10})
        self.assertEqual(len({q["volumeScope"] for q in rows}), 1)
        self.assertEqual(rows[0]["prev"], 12.55)
        self.assertIn("观测成交量",rows[0]["source"])
        self.now += 3
        self.api.prints += [tick(self.now, size="2"), tick(self.now-1, size="1")]
        q = self.fetch()["usAAPL"]
        self.assertEqual((q["volume"], q["volumeScope"]), (13, rows[0]["volumeScope"]))
        self.api.prints = [tick(self.now-15)]
        self.assertEqual(self.fetch(), {})

    def test_permission_and_transport_errors(self):
        self.api.post = Mock(side_effect=FakeAPI.APIError())
        self.assertEqual(self.fetch(), {})
        self.assertEqual(lb.minutes("usAAPL"), [])
        self.assertEqual(lb.ticks("hk00700"), [])
        self.api.post.side_effect = TimeoutError()
        self.assertEqual(self.fetch(), {})
        self.assertEqual(lb.minutes("hk00700"), [])
        self.assertEqual(lb.ticks("usAAPL"), [])
        with patch.object(lb, "_client", return_value=None):
            self.assertEqual(self.fetch(), {})
            self.assertEqual(lb.minutes("usAAPL"), [])

    def test_fallback_trade_requests_rotate_through_watchlist(self):
        names = ["AAPL", "MSFT", "NVDA", "META", "AMZN", "TSLA", "GOOG", "AMD"]
        rows = {"us"+n: dict(self.base["usAAPL"], symbol="us"+n) for n in names}
        self.api.rows = [quote(n+".US", self.old) for n in names]
        self.api.prints = [tick(self.now)]
        a, b = lb.fetch(list(rows), rows), lb.fetch(list(rows), rows)
        self.assertEqual(len(a), 4)
        self.assertEqual(set(a) | set(b), set(rows))

    def test_bars_preserve_local_dates_and_sort_without_padding(self):
        self.now = epoch("2026-12-21T09:35:20-05:00")
        self.api.lines = [tick(self.now-20,phase=0),tick(self.old,phase=0),
                          tick(epoch("2026-12-20T20:02-05:00")),tick(self.now+40,phase=0),
                          tick(epoch("2026-12-21T04:00-05:00"),phase=1),tick(self.now-80,size=0),
                          tick(self.now-180,phase=3),None]
        bars = lb.minutes("usAAPL")
        self.assertEqual(self.api.calls[-1][1], {"symbol":"AAPL.US","trade_session":100})
        self.assertEqual([b["time"] for b in bars], ["2026-12-20 20:02","2026-12-21 04:00","2026-12-21 09:35"])
        self.assertEqual([b["phase"] for b in bars], ["overnight","pre","regular"])
        out,axis = intraday.us_chart(self.base["usAAPL"], bars, lb._now(), active_day=True)
        self.assertEqual(axis["offsets"], [2,480,815])
        self.assertEqual(out,bars)

    def test_asian_minutes_and_weekends(self):
        self.api.lines = [{"timestamp":str(self.now-5),"price":"12.75","volume":"20325",
                           "turnover":"259143.75"}]
        for symbol in ("hk00700", "sz000001"):
            b = lb.minutes(symbol)[0]
            expected = 20325 if symbol == "hk00700" else 2032500
            self.assertEqual((b["time"],b["volume"],b["amount"]),("2026-12-21 10:35",expected,259143.75))
            self.assertEqual(self.api.calls[-1][1]["trade_session"], 0)
        self.now = epoch("2026-12-19T12:00-05:00")
        self.api.calls.clear()
        self.assertEqual(lb.fetch(list(self.base),self.base), {})
        self.assertEqual(lb.minutes("usAAPL"), [])
        self.assertEqual(self.api.calls, [])

    def test_mainland_lots_star_etf_and_ledger_limit(self):
        for s, lots in (("sh600519",29174), ("sh688981",321853), ("sz000001",1077668),
                        ("sh510300",207), ("sz300750",1), ("sh600519",(2**63 - 1)//100)):
            row = dict(self.base["sh600519"], symbol=s)
            self.api.rows = [quote(s[2:]+"."+s[:2].upper(),self.now,volume=str(lots))]
            self.api.lines = [tick(self.now, size=str(lots), phase=0)]
            self.assertEqual(lb.fetch([s], {s:row})[s]["volume"], lots*100)
            self.assertEqual(lb.minutes(s)[0]["volume"], lots*100)
        unsafe = (2**63 - 1)//100 + 1
        self.api.rows = [quote("600519.SH",self.now,volume=str(unsafe))]
        self.api.lines = [tick(self.now,size=str(unsafe),phase=0)]
        self.assertEqual(lb.fetch(["sh600519"],self.base),{})
        self.assertEqual(lb.minutes("sh600519"),[])

    def test_us_ticks_keep_one_trading_day_and_do_not_infer_side(self):
        self.now = epoch("2026-12-22T04:00:20-05:00")
        self.api.prints = [tick(epoch("2026-12-21T19:59:59-05:00"),phase=2),
                           dict(tick(epoch("2026-12-21T20:00:00-05:00")), direction=2),
                           tick(self.now-20,phase=3), tick(self.now+1,phase=1), None,
                           dict(tick(self.now,phase=1),direction=1), tick(self.now,phase=1,size=0),
                           dict(tick(self.now-25),direction=0)]
        rows = lb.ticks("usAAPL")
        self.assertEqual(self.api.calls,[("/v1/quote/trades",{"symbol":"AAPL.US","count":80})])
        self.assertLess(self.api.timeout,3)
        self.assertEqual([r["time"] for r in rows],["04:00:20","03:59:55","20:00:00"])
        self.assertEqual([r["direction"] for r in rows],[1,0,2])
        self.assertTrue(all(r["volume"]==15 and r["side"] is None for r in rows))

    def test_hk_ticks_auction_late_reports_and_identity(self):
        self.now = epoch("2026-12-21T16:09:02+08:00")
        self.api.prints = [tick(self.now,phase=0,kind="P"), tick(self.now,phase=3),
                           tick(epoch("2026-12-21T12:15:00+08:00"),phase=0),
                           dict(tick(self.now-1,phase=0,kind="U"),side="B"),
                           dict(tick(self.now-2,phase=0,kind="U"),side="S")]
        rows = lb.ticks("hk00700")
        self.assertEqual([r["side"] for r in rows],["buy","sell"])
        self.assertEqual([r["volume"] for r in rows],[15,15])
        self.api.post = Mock(return_value={"symbol":"9988.HK","trades":self.api.prints})
        self.assertEqual(lb.ticks("hk00700"),[])
        self.assertEqual(lb.ticks("sh600519"),[])
        self.assertEqual(lb.ticks("USFUT_ES"),[])
        self.api.post.assert_called_once()


if __name__ == "__main__":
    unittest.main()
