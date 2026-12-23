"""Check packaged public quotes and bar aggregation without making any HTTP requests."""

from datetime import datetime
import unittest
from unittest.mock import patch

import us_derivatives as us
import intraday
import market


class USContractTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(us, "_CACHE", {}))
        self.enterContext(patch.object(us, "_ACTIVE", {}))

    def test_offline_contract_coverage(self):
        with patch.object(us, "_read", side_effect=AssertionError("unexpected HTTP")):
            quotes = us.quotes(us.CONTRACTS, offline=True)
            self.assertEqual(set(quotes), set(us.CONTRACTS))
            self.assertGreaterEqual(sum(q["market"] == "USOPT" for q in quotes.values()), 20)
            self.assertGreaterEqual(sum(q["market"] == "USFUT" for q in quotes.values()), 11)
            for key, q in quotes.items():
                self.assertEqual(q["symbol"], key)
                self.assertEqual(us._local(q["epoch"]).isoformat(" "), q["asof"])
                self.assertTrue(q["snapshot"])
                self.assertFalse(q["simulated"])
                self.assertGreater(q["price"], 0)
                self.assertGreater(q["prev"], 0)
                self.assertGreater(q["multiplier"], 0)
                self.assertGreaterEqual(q["volume"], 0)
                self.assertIsNone(q["amount"])
                if q["market"] == "USOPT":
                    self.assertEqual(q["multiplier"], 100)
                    self.assertIn(q["optionType"], ("call", "put"))
                    self.assertEqual(q["expiry"].replace("-", "")[2:], q["code"][-15:-9])
                    self.assertEqual(q["strike"], int(q["code"][-8:])/1000)
                else:
                    self.assertTrue(q["continuous"])
                    self.assertTrue(q["code"].endswith("=F"))
            self.assertEqual(quotes["USFUT_ES"]["multiplier"], 50)

    def test_futures_picker_and_aliases(self):
        with patch.multiple(market, OFFLINE=True, _cache={}):
            menu = market.search("", "USFUT")
            for key,units,aliases in [
                ("BTC",5,("BTC","BTC=F","比特币","比特币期货","Bitcoin Futures")),
                ("MBT",.1,("mbt","MBT=F","微型比特币","微型比特币期货","micro bitcoin")),
                ("GC",100,("GC=F","纽约黄金","纽约金","COMEX 黄金","黄金","纽约黄金期货"))]:
                symbol = "USFUT_"+key
                self.assertEqual([q["multiplier"] for q in menu if q["symbol"]==symbol],[units])
                for alias in aliases:
                    self.assertEqual(market.search(alias)[0]["symbol"],symbol)
                    self.assertEqual(market.search(alias,"USFUT")[0]["symbol"],symbol)
                for period in ("time","5d","day","week","month"):
                    view = market.detail(symbol,period)
                    self.assertEqual(view["quote"]["code"],key+"=F")
                    self.assertTrue(view["quote"]["snapshot"])
                    self.assertGreater(len(view["bars"]),2)
            self.assertEqual([q["code"] for q in market.search("比特币")[:2]],["BTC=F","MBT=F"])
            self.assertTrue(all(q["market"]=="US" for q in market.search("BTC","US")))

    def test_crypto_beijing_23_hour_chart_crosses_both_midnights_and_maintenance(self):
        # Summer: ET + 12 hours. The weekday 17:00 ET pause is 05:00 in Beijing.
        now = datetime.fromisoformat("2026-07-14T17:04:30-04:00")
        times = ["13 18:59","13 19:00","13 19:06","13 19:36","13 20:07","13 23:59",
                 "14 00:00","14 11:59","14 12:00","14 16:59","14 17:00","14 17:01",
                 "14 17:02","14 17:03:30","14 17:05"]
        raw = [dict(time="2026-07-"+s,close=40000+i,volume=i+1) for i,s in enumerate(times)]
        for symbol in ("USFUT_BTC","USFUT_MBT"):
            q = dict(market="USFUT",symbol=symbol,price=40020,asof="2026-07-14 17:04:15")
            bars,axis = intraday.chart(q,raw,now)
            self.assertEqual(axis["cryptoDate"],"2026-07-14")
            self.assertEqual(axis["zone"],"北京时间")
            self.assertEqual(axis["minutes"],1380)
            self.assertEqual(axis["ticks"][0],[0,"07:00"])
            self.assertEqual(axis["ticks"][-1],[1380,"次日06:00"])
            keep = (1,2,3,4,5,6,7,8,9,12,13)
            clocks = ["14 07:00","14 07:06","14 07:36","14 08:07","14 11:59","14 12:00",
                      "14 23:59","15 00:00","15 04:59","15 05:02","15 05:03:30","15 05:04:15"]
            self.assertEqual([b["time"] for b in bars],["2026-07-"+t for t in clocks])
            self.assertEqual([b["exchangeTime"] for b in bars],
                             ["2026-07-"+times[i] for i in keep] + ["2026-07-14 17:04:15"])
            self.assertEqual([b["volume"] for b in bars[:-1]], [i+1 for i in keep])
            self.assertEqual(q["asof"], "2026-07-14 17:04:15")
            self.assertEqual([b["time"] for b in raw],["2026-07-"+s for s in times])
            self.assertEqual(axis["offsets"],[0,6,36,67,299,300,1019,1020,1319,1322,1323.5,1324.25])
            # Exactly 30 minutes still connects. A 31-minute gap and the
            # shorter, scheduled maintenance window both start new paths.
            self.assertEqual(axis["breaks"],[3,4,6,8,9])
            self.assertNotIn("maxGap",axis)
            self.assertTrue(bars[-1]["quoteOnly"])
            self.assertIsNone(bars[-1]["volume"])

    def test_crypto_weekend_snapshot_and_seven_am_rollover(self):
        # Winter: ET + 13 hours. Saturday 17:00 ET is an open trade at the
        # exact 06:00 Beijing endpoint, unlike a weekday maintenance tick.
        now = datetime.fromisoformat("2026-12-20T07:00:00+08:00")
        raw = [dict(time="2026-12-"+s,close=40000,volume=1) for s in
               ("18 17:59","19 02:59","19 03:00","19 04:59","19 05:00","19 16:59","19 17:00")]
        for symbol in ("USFUT_BTC","USFUT_MBT"):
            q = dict(market="USFUT",symbol=symbol,price=40010,asof="2026-12-19 17:00:00",snapshot=True)
            bars,axis = intraday.chart(q,raw,now,active_day=False)
            self.assertEqual(axis["cryptoDate"],"2026-12-19")
            self.assertEqual(axis["breaks"],[1,2])
            self.assertEqual([b["exchangeTime"] for b in bars],[raw[i]["time"] for i in (1,4,5,6)])
            self.assertEqual([b["time"] for b in bars],
                             ["2026-12-19 15:59","2026-12-19 18:00","2026-12-20 05:59","2026-12-20 06:00"])
            self.assertEqual(axis["offsets"][-1],1380)
            for snapshot in (True,False):
                bars,axis = intraday.chart(dict(q,snapshot=snapshot),raw,now,active_day=True)
                self.assertEqual(bars,[])
                self.assertEqual(axis["cryptoDate"],"2026-12-20")
                self.assertEqual(axis["zone"],"北京时间")
                self.assertEqual(axis["minutes"],1380)
                self.assertEqual(axis["offsets"],[])
                self.assertEqual(axis["breaks"],[])
            live = dict(q,snapshot=False,asof="2026-12-19 18:00:00")
            bars,axis = intraday.chart(live,raw,now,active_day=True)
            self.assertEqual(axis["offsets"],[0])
            self.assertEqual(len(bars),1)
            self.assertTrue(bars[0]["quoteOnly"])
            self.assertEqual(bars[0]["time"], "2026-12-20 07:00:00")
            self.assertEqual(bars[0]["exchangeTime"],live["asof"])

    def test_crypto_exact_six_am_endpoint_and_gap_do_not_stretch_the_chart(self):
        raw = [dict(time="2026-12-19 16:59",close=40000,volume=1)]
        for symbol in ("USFUT_BTC","USFUT_MBT"):
            q = dict(market="USFUT",symbol=symbol,price=40010,asof="2026-12-19 17:00:00")
            for clock in ("06:00:00","06:00:01","06:59:59"):
                now = datetime.fromisoformat("2026-12-20T"+clock+"+08:00")
                bars,axis = intraday.chart(q,raw,now,active_day=True)
                self.assertEqual(axis["cryptoDate"],"2026-12-19")
                self.assertEqual(axis["offsets"],[1379,1380])
                self.assertEqual(bars[-1]["time"],"2026-12-20 06:00:00")
            late = dict(q,asof="2026-12-19 17:00:01")
            bars,axis = intraday.chart(late,raw,now,active_day=True)
            self.assertEqual(axis["offsets"],[1379])
            self.assertEqual(bars[-1]["time"],"2026-12-20 05:59")

    def test_crypto_dst_converts_each_stamp_and_omits_missing_spring_hour(self):
        # In autumn an Eastern 01:xx without epoch is ambiguous. Use the
        # unambiguous records on either side of the transition instead.
        for date, clocks, expected in (
            ("2026-11-01", ["00:59","02:00","10:59"], ["12:59","15:00","23:59"]),
            ("2027-03-14", ["01:59","02:15","03:00","11:59"], ["14:59","15:00","23:59"]),
        ):
            now = datetime.fromisoformat(date+"T23:59:30+08:00")
            raw = [dict(time=date+" "+s,close=40000,volume=1) for s in clocks]
            for symbol in ("USFUT_BTC","USFUT_MBT"):
                q = dict(market="USFUT",symbol=symbol,price=40000,asof=raw[-1]["time"]+":00")
                bars,axis = intraday.chart(q,raw,now,active_day=True)
                self.assertEqual(axis["minutes"],1380)
                self.assertEqual(axis["cryptoDate"],date)
                self.assertEqual([b["time"] for b in bars],[date+" "+s for s in expected])
                self.assertEqual([b["exchangeTime"] for b in bars],[r["time"] for r in raw if "02:15" not in r["time"]])
                self.assertEqual(axis["offsets"],[(int(s[:2])-7)*60+int(s[3:]) for s in expected])

    def test_crypto_history_preserves_eastern_labels_and_5d_clearing_dates(self):
        now = datetime.fromisoformat("2026-12-22T00:30:00-05:00")
        labels = ["14 16:59","15 16:59","16 16:59","17 16:59","18 16:59","18 17:02",
                  "19 02:59","19 03:00","19 05:00","20 17:01","20 18:00","21 00:00",
                  "21 11:00","21 16:59","21 17:00","21 17:02","21 18:00","21 23:59","22 00:00"]
        raw = [["2026-12-"+s,10,12,9,11,7] for s in labels]
        with patch.object(us,"_request"), patch.object(us,"_cached",return_value=(raw,False)), \
             patch.object(us.sessions,"market_time",return_value=now), patch.object(us.time,"time",return_value=now.timestamp()):
            for symbol in ("USFUT_BTC","USFUT_MBT"):
                bars = us.history(symbol,"time")
                self.assertEqual([b["time"] for b in bars],[raw[i][0] for i in (16,17,18)])
                bars = us.history(symbol,"5d")
                self.assertEqual([b["time"] for b in bars],
                                 [raw[i][0] for i in (2,3,4,5,6,8,9,10,11,12,13,15,16,17,18)])
                # The final cached 17:02 ET print is after 06:00 Beijing,
                # so the snapshot should only retain the prior session.
                with patch.object(us,"_cached",return_value=(raw[:16],True)):
                    self.assertEqual(us.history(symbol,"time"),[])
                    frozen = us.history(symbol,"time",offline=True)
                    self.assertEqual([b["time"] for b in frozen],[raw[i][0] for i in (10,11,12,13)])
                    self.assertTrue(frozen[0]["snapshot"])

    def test_beijing_quotes_and_minutes_share_response_and_keep_both_fall_back_hours(self):
        symbol = "USFUT_BTC"
        now = datetime.fromisoformat("2026-11-01T14:45:00+08:00")
        epochs = [int(datetime.fromisoformat("2026-11-01T"+hour+":30:00+00:00").timestamp())
                  for hour in ("05", "06")]
        candles = {k:[41000,42000] for k in ("open","high","low","close")}
        candles["volume"] = [8,13]
        raw = dict(meta=dict(regularMarketTime=epochs[-1]+7, previousClose=40000,
                             regularMarketPrice=42000, regularMarketVolume=21),
                   timestamp=epochs, indicators={"quote":[candles]})
        with patch.object(us, "_read", return_value=raw) as read, \
             patch.object(us.sessions, "market_time", return_value=now):
            q = us.quotes([symbol])[symbol]
            rows = us.history(symbol,"time")
            read.assert_called_once_with(symbol, "quote", 6.0)
        self.assertEqual([r["time"] for r in rows], ["2026-11-01 01:30"] * 2)
        self.assertEqual([r["epoch"] for r in rows], epochs)
        bars, axis = intraday.chart(q, rows, now, active_day=True)
        self.assertEqual([b["time"] for b in bars],
                         ["2026-11-01 13:30","2026-11-01 14:30","2026-11-01 14:30:07"])
        self.assertEqual([b["volume"] for b in bars], [8,13,None])
        self.assertEqual(q["asof"], "2026-11-01 01:30:07")
        self.assertEqual(q["beijingAsOf"], bars[-1]["time"])
        self.assertEqual(axis["offsets"][:2], [390,450])
        self.assertEqual(axis["breaks"], [1])

    def test_micro_daily_fallback_aggregates_only_the_matching_contract(self):
        hours = [["2026-12-17 11:00",10,12,9,11,7],
                 ["2026-12-18 11:00",15,20,12,16,3],
                 ["2026-12-18 16:00",16,22,15,21,4],
                 ["2026-12-18 18:00",20,25,18,25,5]]
        daily = [["2026-12-21",22,30,17,29,100]]
        with patch.object(us,"_parse_bars",side_effect=[daily,hours]), \
             patch.object(us,"_saved",return_value={}),patch.object(us,"_read") as read:
            rows=us._daily_history("USFUT_MBT",{},5)
            read.assert_called_once_with("USFUT_MBT","hourly",5)
            self.assertEqual(rows,[["2026-12-18",15,22,12,21,7],daily[0]])

    def test_minute_week_and_month_bars(self):
        for symbol in ("USFUT_ES", "USOPT_AAPL_270115C00335000"):
            for period in ("time", "5d", "day", "week", "month"):
                bars = us.history(symbol, period, offline=True)
                self.assertGreater(len(bars), 2)
                self.assertTrue(bars[0]["snapshot"])
                labels = [row["time"] for row in bars]
                self.assertEqual(sorted(set(labels)), labels)
                if period in ("time", "5d"):
                    sessions = {us._session(t, symbol.startswith("USFUT")) for t in labels}
                    self.assertEqual(len(sessions), 1 if period == "time" else 5)
                self.assertTrue(all(b["low"] <= b["close"] <= b["high"] for b in bars))
        rows = [["2026-02-02", 100, 110, 95, 105, 10], ["2026-02-03", 105, 115, 100, 111, 30]]
        with patch.object(us, "_cached", return_value=(rows, True)):
            for period in ("week", "month"):
                bars = us.history("USFUT_ES", period, offline=True)
                self.assertEqual(len(bars), 1)
                self.assertEqual([bars[0][k] for k in ("time","open","high","low","close","volume")],
                                 ["2026-02-03", 100, 115, 95, 111, 40])

    def test_live_metadata_and_failed_feed_fallback(self):
        key = "USFUT_ES"
        record = us.quotes([key], offline=True)[key]
        raw = dict(meta=dict(regularMarketTime=record["epoch"], previousClose=record["prev"],
                             regularMarketPrice=record["price"], regularMarketVolume=record["volume"]),
                   indicators={"quote": [{}]})
        with patch.object(us, "_read", return_value=raw) as get:
            self.assertFalse(us.quotes([key])[key]["snapshot"])
            self.assertEqual(us.quotes([key])[key]["price"], record["price"])
            self.assertEqual(get.call_count, 1)
        with patch.object(us, "_read", side_effect=OSError):
            self.assertTrue(us.quotes(["USFUT_GC"])["USFUT_GC"]["snapshot"])
        with self.assertRaises(ValueError):
            us._parse_quote(key, {**raw["meta"], "regularMarketVolume": None})
        self.assertEqual(us.quotes(["UNKNOWN", "INVALID"]), {})
        self.assertEqual(us.history(key, "invalid"), [])


if __name__ == "__main__":
    unittest.main()
