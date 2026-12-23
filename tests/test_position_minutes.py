"""Read-only portfolio history from mocked public minute feeds."""
from datetime import datetime
import json
import unittest
from unittest.mock import patch

import market


def epoch(stamp):
    return int(datetime.fromisoformat(stamp).timestamp())


def yahoo(name, ticks, prices, kind="FUTURE", interval="1m"):
    data = dict(meta=dict(symbol=name, instrumentType=kind, currency="USD",
                          exchangeTimezoneName="America/New_York", dataGranularity=interval),
                timestamp=ticks, indicators={"quote":[{"close":prices}]})
    return json.dumps({"chart":{"result":[data]}})


class PositionMinutes(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(market, "OFFLINE", False))
        self.clock = self.enterContext(patch.object(
            market.time, "time", return_value=epoch("2026-12-23T12:52:30+08:00")))
        self.read = self.enterContext(patch.object(market, "_read"))
        self.sina = self.enterContext(patch.object(market.cn_derivatives, "_read"))
        self.yahoo = self.enterContext(patch.object(market.us_derivatives, "urlopen"))
        self.http = self.yahoo.return_value.__enter__.return_value
        for obj, name in ((market, "quotes"), (market, "_grants"), (market, "_snapshot"),
                          (market, "_saved_bars"), (market.cn_derivatives, "_saved"),
                          (market.us_derivatives, "_saved"), (market.us_hours, "_data"),
                          (market.lb_market, "minutes"), (market.quote_providers, "fetch")):
            self.enterContext(patch.object(obj, name, side_effect=AssertionError(name)))

    def test_no_offline_index_or_unknown_requests(self):
        with patch.object(market, "OFFLINE", True):
            for symbol in ("sh600000", "hk00700", "usAAPL", "USFUT_BTC", "CNOPT_10013010"):
                self.assertEqual(market.position_minutes(symbol), [])
        for symbol in ("USFUT_FAKE", "idxHSI", "sh000001", "usAAPL,usGOOG", "", None, []):
            self.assertEqual(market.position_minutes(symbol), [])
        self.read.assert_not_called()
        self.sina.assert_not_called()
        self.yahoo.assert_not_called()

    def test_mainland_and_hong_kong_preserve_original_minutes_and_no_padding(self):
        for symbol in ("sh600000", "hk00700"):
            with self.subTest(symbol=symbol):
                days = [dict(date="20261223", data=["0931 10 3", "0945 11 6", "1300 21 10"]),
                        dict(date="20261222", data=["1500 8 20"])]
                self.read.return_value = json.dumps({"data": {symbol: {"data": days}}})
                result = market.position_minutes(symbol)
                self.assertEqual(result, [
                    dict(time="2026-12-22 15:00:00", price=8, source="腾讯证券"),
                    dict(time="2026-12-23 09:31:00", price=10, source="腾讯证券"),
                    dict(time="2026-12-23 09:45:00", price=11, source="腾讯证券")])
                self.assertIn("code="+symbol, self.read.call_args.args[0])

    def test_incomplete_invalid_duplicate_or_foreign_records(self):
        rows = [dict(time="2026-12-23 "+t, close=p) for t,p in (
            ("12:52",50), ("13:00",51), ("bad",2), ("10:00",0), ("10:01",float("nan")),
            ("10:02",True), ("10:03",10), ("10:03",11))]
        for extra in (dict(snapshot=True), dict(simulated=True), dict(quoteOnly=True),
                      dict(symbol="sh600519")):
            rows.append(dict(time="2026-12-23 10:04", close=12, **extra))
        with patch.object(market, "_tencent_bars", return_value=rows):
            self.assertEqual(market.position_minutes("sh600000"),
                             [dict(time="2026-12-23 10:03:00", price=11, source="腾讯证券")])

    def test_domestic_options_and_futures_no_packaged_history_fallback(self):
        day = [dict(d="2026-12-23", i="10:23:00", p=".123", v="5")]
        self.sina.return_value = json.dumps({"result":{"data":[day]}})
        self.assertEqual(market.position_minutes("CNOPT_10013010"),
                         [dict(time="2026-12-23 10:23:00", price=.123, source="新浪财经")])
        self.assertIn("CON_OP_10013010", self.sina.call_args.args[0])
        bar = dict(d="2026-12-23 10:23:00", o=4011, h=4020, l=4010, c=4019, v=8)
        self.sina.return_value = "var _K=("+json.dumps([bar])+");"
        self.assertEqual(market.position_minutes("CNFUT_IF2701"),
                         [dict(time="2026-12-23 10:23:00", price=4019, source="新浪财经")])
        self.assertIn("IF2701&type=1", self.sina.call_args.args[0])
        self.sina.side_effect = TimeoutError
        self.assertEqual(market.position_minutes("CNOPT_10013010"), [])

    def test_us_stock_exact_epoch_pre_post_market_and_five_date_limit(self):
        # Six trading dates in New York. The last two minutes cross Beijing midnight.
        ticks = [epoch(f"2026-12-{day}T09:30:00-05:00") for day in (15,16,17,18,21,22)]
        ticks.extend([epoch("2026-12-22T04:13:00-05:00"), epoch("2026-12-22T17:50:00-05:00"),
                      epoch("2026-12-22T17:51:04-05:00")])
        self.read.return_value = yahoo("BRK-B", ticks, list(range(100,109)), "EQUITY")
        result = market.position_minutes("usBRK.B")
        self.assertEqual(len(result), 7)
        self.assertEqual(result[0]["time"], "2026-12-16 22:30:00")
        self.assertEqual(result[-3]["time"], "2026-12-22 17:13:00")
        self.assertEqual(result[-1], dict(time="2026-12-23 06:50:00", price=107, source="Yahoo Finance"))
        self.assertIn("includePrePost=true", self.read.call_args.args[0])
        self.assertEqual(market.position_minutes("usAAPL"), [])
        self.read.return_value = yahoo("AAPL", ticks, [100]*len(ticks), "EQUITY", "5m")
        self.assertEqual(market.position_minutes("usAAPL"), [])

    def test_us_derivatives_exact_contract_and_epoch_across_dst(self):
        self.clock.return_value = epoch("2026-11-03T12:52:30+08:00")
        ticks = [epoch(f"2026-11-01T{h}:30:00+00:00") for h in ("05","06")]
        self.http.read.return_value = yahoo("MBT=F", ticks, [40000,40001]).encode()
        result = market.position_minutes("USFUT_MBT")
        self.assertEqual([r["time"] for r in result], ["2026-11-01 13:30:00","2026-11-01 14:30:00"])
        self.assertEqual(market.position_minutes("USFUT_BTC"), [])
        ticks = [epoch("2026-11-02T10:05:00-05:00")]
        self.http.read.return_value = yahoo("AAPL270115C00335000", ticks, [12], "OPTION").encode()
        result = market.position_minutes("USOPT_AAPL_270115C00335000")
        self.assertEqual(result, [dict(time="2026-11-02 23:05:00", price=12, source="Yahoo Finance")])

    def test_outages_never_substitute_other_data(self):
        self.read.side_effect = TimeoutError
        self.yahoo.side_effect = OSError
        for symbol in ("sh600000", "usAAPL", "USFUT_BTC", "USFUT_GC"):
            self.assertEqual(market.position_minutes(symbol), [])

    def test_since_ignores_invalid_future_and_recess(self):
        for since in ("bad", "2026-12-23 12:52:00", "2026-12-24", 123):
            self.assertEqual(market.position_minutes("sh600000", since=since), [])
        self.read.assert_not_called()
        rows = [dict(time="2026-12-23 "+t,close=10) for t in
                ("09:00", "10:00", "10:01", "11:30", "11:31", "12:10", "13:01")]
        with patch.object(market, "_tencent_bars",return_value=rows):
            points = market.position_minutes("sh600000",since="2026-12-23 10:00:00")
        self.assertEqual([r["time"] for r in points],["2026-12-23 10:01:00","2026-12-23 11:30:00"])

    def test_domestic_options_add_current_session_with_exact_code(self):
        def feed(url):
            self.assertIn("?symbol=CON_OP_10013010",url)
            row = dict(d="2026-12-23", i="10:24:00", p=".123", v="5")
            if "getFiveDayLine" in url:
                return json.dumps(dict(result=dict(data=[[dict(row,d="2026-12-22")]])))
            self.assertIn("getOptionMinline",url)
            return json.dumps(dict(result=dict(status=dict(code=0), data=[
                row,dict(row,d="2026-12-21"),dict(i="10:25:00",p=".125",v="2")])))
        self.sina.side_effect=feed
        points = market.position_minutes("CNOPT_10013010",since="2026-12-21")
        self.assertEqual([r["time"] for r in points],[
            "2026-12-22 10:24:00","2026-12-23 10:24:00","2026-12-23 10:25:00"])

    def test_delayed_futures_last_partial_minute_ignored_and_close_bound_to_end(self):
        start = epoch("2026-12-23T12:30:00+08:00")
        stamps = [start+i for i in (0,60,120,180,183)]
        data = json.loads(yahoo("GC=F",stamps,[3602.699951171875,3601,3600,3550,3500]))
        chart=data["chart"]["result"][0]
        chart["meta"]["regularMarketTime"]=stamps[-1]
        self.http.read.return_value=json.dumps(data).encode()
        points = market.position_minutes("USFUT_GC",since="2026-12-23 12:29:00")
        self.assertEqual([r["time"] for r in points],[
            "2026-12-23 12:30:59", "2026-12-23 12:31:59", "2026-12-23 12:32:59"])
        self.assertEqual(points[0]["price"],3602.7)
        self.assertEqual(market._published_close(341.0939),341.0939)
        self.assertEqual(market._published_close(12.210000038146973),12.21)

    def test_archive_fills_earlier_window_only_and_preserves_all_dates(self):
        dates = (16,17,18,21,22)
        stamps = [epoch(f"2026-12-{day}T10:30:00-05:00") for day in dates]
        older = epoch("2026-12-15T10:30:00-05:00")
        self.read.side_effect = [
            yahoo("AAPL",stamps,[100]*5,"EQUITY"),
            yahoo("AAPL",[older,stamps[-1]],[101,90],"EQUITY")]
        points = market.position_minutes("usAAPL",since="2026-12-15 13:00:00")
        self.assertEqual(len(points),6)
        self.assertEqual(points[0]["time"],"2026-12-15 23:30:59")
        self.assertEqual(points[-1]["price"],100)
        self.assertIn("period1=",self.read.call_args.args[0])

    def test_archive_mismatched_contract_cannot_supply_missing_prices(self):
        start = epoch("2026-12-23T12:30:00+08:00")
        self.http.read.return_value = yahoo("MBT=F",[start],[45000]).encode()
        self.read.return_value = yahoo("BTC=F",[start-60],[30000])
        points = market.position_minutes("USFUT_MBT", since="2026-12-15 12:30:00")
        self.assertEqual(points,[dict(time="2026-12-23 12:30:59", price=45000,source="Yahoo Finance")])
        self.assertIn("chart/MBT=F",self.read.call_args.args[0])

    def test_replay_rejects_future_bars_invalid_type_and_foreign_timezone(self):
        start = epoch("2026-12-22T12:30:00-05:00")
        for change in ({"instrumentType":"CURRENCY"},{"exchangeTimezoneName":"Asia/Shanghai"}):
            data = json.loads(yahoo("AAPL",[start],[120],"EQUITY"))
            data["chart"]["result"][0]["meta"].update(change)
            self.read.return_value=json.dumps(data)
            self.assertEqual(market.position_minutes("usAAPL",since="2026-12-22"),[])
        self.http.read.return_value=yahoo("BTC=F",[self.clock.return_value+30],[45000]).encode()
        self.read.side_effect=OSError
        self.assertEqual(market.position_minutes("USFUT_BTC",since="2026-12-23"),[])
