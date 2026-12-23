"""Repeatable tests independent of network status and market hours."""
import json
import math
import unittest
from unittest.mock import patch

import market


class MarketTests(unittest.TestCase):
    def setUp(self):
        for field, value in [("OFFLINE", True), ("_cache", {})]:
            p = patch.object(market, field, value)
            p.start()
            self.addCleanup(p.stop)

    def test_search(self):
        for needle, expected in [
            ("gzmt", "sh600519"), ("茅台", "sh600519"), ("上证50ETF", "sh510050"),
            ("腾讯", "hk00700"), ("700", "hk00700"), ("aApL", "usAAPL"),
            ("BRK.B", "usBRK.B"), ("英伟达", "usNVDA"), ("000001", "sz000001"),
            ("80700", "hk00700"), ("10013010", "CNOPT_10013010"), ("IF2701", "CNFUT_IF2701"),
            ("AAPL270115C00335000","USOPT_AAPL_270115C00335000"),("ES=F","USFUT_ES"),
        ]:
            with self.subTest(needle=needle):
                self.assertEqual(market.search(needle)[0]["symbol"], expected)
        self.assertEqual(market.search("腾讯", "CN"), [])
        self.assertFalse(market.quotes(["sh9999999","usAAPL,usGOOG","../../README"]))
        self.assertTrue(all(q["snapshot"] for q in market.search("", "HK")))
        self.assertTrue(market.quotes(["sh510050"])["sh510050"]["nav"] > 0)

    def test_breadth(self):
        for group in ("CN","HK","US"):
            d = market.overview(group)
            self.assertEqual(len(d["indices"]), 3)
            self.assertGreaterEqual(len(d["globalIndices"]), 15)
            self.assertTrue(all(len(q["spark"]) > 2 for q in d["indices"]))
            self.assertGreaterEqual(len(d["sectors"]), 9)
            if group != "CN":
                self.assertTrue(all(s["flow"] is None for s in d["sectors"]))
            self.assertGreater(len(d["gainers"]), 5)
            self.assertGreater(len(d["losers"]), 5)
            self.assertGreater(d["volume"], 1e8)
            self.assertTrue(math.isfinite(d["amount"]))
            self.assertEqual(len(d["distribution"]), 11)
            self.assertEqual(sum(d["distribution"][:5]), d["down"])
            self.assertEqual(sum(d["distribution"][6:]), d["up"])
            self.assertEqual(d["distribution"][5], d["flat"])
            self.assertFalse(d["simulated"])

    def test_separate_close_turnover_and_share_count(self):
        cn = market.overview("CN")
        c = cn["comparison"]
        self.assertEqual(c["date"],cn["asof"][:10])
        self.assertEqual(c["asof"],c["date"]+" 15:00:00")
        self.assertLess(c["prevDate"],c["date"])
        self.assertEqual([p["symbol"] for p in c["parts"]],["sh000001","sz399001"])
        for field in ("amount","prevAmount","amountDelta","volume","prevVolume","volumeDelta"):
            self.assertAlmostEqual(c[field],sum(p[field] for p in c["parts"]),places=2)
        if c["date"]=="2026-12-18":
            self.assertEqual(c["amountDelta"],-4773882241.43)
            self.assertEqual(c["amountPct"],-0.35)
            self.assertEqual(c["volumeDelta"],7083550900)
            self.assertEqual(c["volumePct"],8.11)
        self.assertIsNone(cn["sectorAsOf"])
        self.assertIsNotNone(cn["sectorFetchedAt"])
        for group in ("US","HK"):
            self.assertIsNone(market.overview(group)["comparison"])
            self.assertIsNone(market.overview(group)["volumePct"])

    def test_reject_partial_or_mismatched_turnover(self):
        data = {"data":{"sh000001":{"data":[
            {"date":"20261218","data":["1430 12.34 680 134050.20"]},
            {"date":"20261217","data":["1500 11.11 630 130210.15"]}]}}}
        with patch.object(market,"_read",return_value=json.dumps(data)):
            self.assertIsNone(market._cn_close_pair("sh000001"))
        with patch.object(market,"_cn_close_pair",side_effect=(
                [("2026-12-18",200,100),("2026-12-17",150,80)],
                [("2026-12-18",300,400),("2026-12-16",350,380)])):
            self.assertIsNone(market._fetch_cn_comparison())
        c = market._saved_comparison()["comparison"]
        indices = {s:dict(asof=c["asof"]) for s in market.CN_INDEX[:2]}
        self.assertIsNone(market._matching_comparison(indices,"2035-01-01 14:30:00"))
        self.assertIsNone(market._matching_comparison(indices,c["date"]+" 14:59:59"))
        indices["sz399001"]["asof"] = c["date"]+" 14:59:59"
        self.assertIsNone(market._matching_comparison(indices,c["asof"]))

    @staticmethod
    def _pair_payload(symbol,today="20261218",prior="20261217",prior_clock="1030",extra=""):
        # The Tencent 5-day endpoint returns "HHMM last cumulativeLots cumulativeCNY".
        current = ["1030 10.00 390 123456.78", "1130 11.00 420 135790.02"]
        if extra:
            current.append(extra)
        return json.dumps({"data":{symbol:{"data":[
            {"date":prior,"data":[prior_clock+" 9.90 420 100123.45",
                                  "1130 10.00 430 119999.01","1500 9.95 800 250000.00"]},
            {"date":today,"data":current}]}}})

    def test_intraday_two_markets_two_sessions_exact_minute(self):
        target = market.datetime(2026,12,18,10,30,tzinfo=market.CST)
        sh,sz = market.CN_INDEX[:2]
        responses = [self._pair_payload(sh),self._pair_payload(sz)]
        with patch.object(market,"_read",side_effect=responses):
            c = market._fetch_cn_comparison(target)
        self.assertTrue(c["intraday"])
        self.assertEqual(c["asof"],"2026-12-18 10:30:00")
        self.assertEqual(c["prevDate"],"2026-12-17")
        self.assertEqual(c["amount"],246913.56)
        self.assertEqual(c["amountDelta"],46666.66)
        self.assertEqual(c["volume"],78000)
        self.assertEqual(c["volumeDelta"],-6000)
        self.assertEqual(len(c["parts"]),2)
        market._put(("cnIntraday",target),{"comparison":c},30)
        indices = {s:dict(asof=c["asof"]) for s in (sh,sz)}
        self.assertEqual(market._matching_comparison(indices,c["asof"],target.replace(second=25)),c)
        self.assertEqual(market._matching_comparison(indices,c["asof"],target.replace(minute=31)),c)
        self.assertIsNone(market._matching_comparison(indices,c["asof"],target.replace(minute=31,second=1)))
        self.assertEqual(market._matching_comparison(indices,"2026-12-18 10:29:01",target),c)
        self.assertIsNone(market._matching_comparison(indices,"2026-12-17 10:29:59",target))
        indices[sh]["asof"]="2026-12-17 15:00:00"
        self.assertIsNone(market._matching_comparison(indices,c["asof"],target))

    def test_no_intraday_substitutions(self):
        target = market.datetime(2026,12,18,10,30,tzinfo=market.CST)
        sh,sz = market.CN_INDEX[:2]
        for second in (dict(prior_clock="1029"),dict(prior="20261216"),dict(today="20261219"),
                       dict(extra="1030 10 500 280000.00")):
            with patch.object(market,"_read",side_effect=[self._pair_payload(sh),self._pair_payload(sz,**second)]):
                self.assertIsNone(market._fetch_cn_comparison(target))
        with patch.object(market,"_read",side_effect=OSError("offline")):
            self.assertIsNone(market._intraday_report(target)["comparison"])
        self.assertEqual(market._cn_intraday_target(target.replace(hour=12,minute=12)),
                         target.replace(hour=11,minute=30))
        self.assertIsNone(market._cn_intraday_target(target.replace(hour=15,minute=0)))
        self.assertIsNone(market._cn_intraday_target(target.replace(day=19)))
        self.assertIsNone(market._cn_intraday_target(target.replace(month=10,day=1)))
        # Even a complete older comparison is not an intraday substitute.
        c = market._saved_comparison()["comparison"]
        indices = {s:dict(asof=c["asof"]) for s in (sh,sz)}
        with patch.object(market,"OFFLINE",False):
            self.assertIsNone(market._matching_comparison(indices,c["asof"],target.replace(day=21)))

    def test_intraday_and_klines(self):
        for symbol in ("sh600519","usAAPL","hk00700","sh000001"):
            for period in ("time","5d","day","week","month"):
                with self.subTest(symbol=symbol,period=period):
                    d = market.detail(symbol,period)
                    self.assertFalse(d["simulated"])
                    bars = d["bars"]
                    self.assertGreater(len(bars), 60)
                    stamps = [b["time"] for b in bars]
                    self.assertEqual(stamps, sorted(stamps))
                    if period in ("time","5d"):
                        self.assertEqual(len(set(t[:10] for t in stamps)), 1 if period == "time" else 5)
                        self.assertTrue(all(b["close"]>0 for b in bars))
                    else:
                        self.assertTrue(all(b["high"]>=b["close"]>=b["low"]>0 for b in bars))
                    self.assertTrue(all(b["volume"]>=0 for b in bars))

    def test_derivatives(self):
        for group in ("CNOPT","CNFUT","USOPT","USFUT"):
            q = market.search("",group)[0]
            self.assertEqual(q["market"], group)
            self.assertFalse(q["simulated"])
            self.assertTrue(q["snapshot"])
            self.assertGreater(q["multiplier"],0)
            self.assertGreater(q["price"],0)
            d = market.detail(q["symbol"])
            self.assertFalse(d["simulated"] or d["ticksSimulated"] or d["bookSimulated"])
            self.assertEqual(d["ticks"], [])
            self.assertTrue(d["bars"])
            self.assertGreater(d["bars"][-1]["close"],0)
            if group == "CNOPT":
                self.assertEqual(q["multiplier"],10000)
                self.assertEqual(len(d["bids"]),5)
            elif group == "CNFUT":
                self.assertEqual(q["multiplier"],300)
            else:
                self.assertFalse(d["bids"])
        with self.assertRaises(ValueError):
            market.detail("sh600519","invalid")

    def test_absent_data_is_not_synthesized(self):
        q = market.detail("sh600000","time")
        for field in ("bars", "ticks", "bids", "asks"):
            self.assertEqual(q[field], [])
        self.assertIsNone(market.detail("usAAPL","day")["bars"][-1]["amount"])
        self.assertFalse(market.quotes(["hk80700"]))
        self.assertEqual(q["flows"], {})
        self.assertEqual(q["ratios"], {})

    def test_flow_parsing(self):
        for minute, stamp in ((True,"2026-12-18 10:30"), (False,"2026-12-18")):
            body = json.dumps({"data":{"code":"600519","klines":[
                stamp+",-6,2,4,-1,-5,88", "2026-12-17,-,2,4,-1,-5",
                "2026-12-17 10:30,2,1,1,1,NaN"]}})
            with patch.object(market,"_read",return_value=body):
                self.assertEqual(market._flows("sh600519",minute)["values"],{stamp:[-6,2,4,-1,-5]})
                self.assertEqual(market._flows("sh600000",minute)["values"],{})
        with patch.object(market,"_read",side_effect=OSError()):
            self.assertEqual(market._flows("sh600519",True)["values"],{})

    def test_tape_minute_boundaries(self):
        ticks = [dict(time=t,side=s,volume=v) for t,s,v in (
            ("10:15:29","sell",400), ("10:14:43","buy",350), ("10:14:25",None,999),
            ("10:14:07","sell",500), ("10:13:02","buy",300), ("10:12:30","sell",400))]
        self.assertEqual(market._ratios("2026-12-18",ticks),{"2026-12-18 10:14":.7})

    def test_quote_quantity_units(self):
        rows = []
        for code, stamp in [("sh600519","20241218120000"), ("hk00700","2024/12/18 12:00:00"),
                            ("usAAPL","2024-12-18 12:00:00")]:
            values = [""]*64
            values[1:7] = ["Example",code[2:],"101","100","102","987"]
            values[9:11] = ["100", "5"]
            values[19:21] = ["101", "25"]
            values[30] = stamp
            values[37] = "123.4"
            rows.append('v_' + code + '="' + "~".join(values) + '";')
        with patch.object(market, "_read", return_value="\n".join(rows)):
            quotes = market.fetch_quotes(["sh600519","hk00700","usAAPL"])
        for code, factor in [("sh600519",100), ("hk00700",1), ("usAAPL",1)]:
            q = quotes[code]
            self.assertEqual(q["volume"],987*factor)
            self.assertEqual(q["amount"],1234000 if factor==100 else 123.4)
            self.assertEqual(q["asof"],"2024-12-18 12:00:00")
        self.assertEqual(quotes["sh600519"]["bids"],[[100,500]])
        self.assertEqual(quotes["sh600519"]["asks"],[[101,2500]])

    def test_stale_cache_tag(self):
        q = market.quotes(["usAAPL"])["usAAPL"]
        market._put(("quote", "usAAPL"), dict(q,snapshot=False), -1)
        self.assertTrue(market.quotes(["usAAPL"])["usAAPL"]["snapshot"])

    def test_no_stale_spark_or_generated_turnover(self):
        q = market._snapshot("sh000001")
        market._put(("spark","sh000001"), ("2024-01-02",[1,2,3]), 20)
        later = dict(q, asof="2035-01-04 10:00:00", amount=None)
        self.assertFalse(market._with_spark(later)["spark"])
        self.assertIsNone(market._breadth({"sh000001":later})["amount"])

    def test_star_board_uses_shares(self):
        self.assertEqual(market._volume_unit("sh688981"),1)
        self.assertEqual(market._volume_unit("sh600519"),100)
        for group in ("CN","HK","US"):
            for row in market.catalog(group).values():
                if row[6] and row[7] and row[4]:
                    ratio = row[7]/row[6]/row[4]
                    self.assertTrue(.01 < ratio < 100, row[:8])
