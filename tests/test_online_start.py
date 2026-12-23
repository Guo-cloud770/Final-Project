"""Online mode must never present the bundled closing report as a live boot."""
from datetime import datetime
import unittest
from unittest.mock import patch

import app
import market
import concepts


class OnlineStart(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(market,OFFLINE=False,_cache={},_busy={}))
        self.schedule = self.enterContext(patch.object(market,"_schedule",return_value=None))
        self.enterContext(patch.object(market,"_price_jobs",return_value=set()))
        self.enterContext(patch.object(market,"_start_personal",return_value=None))
        self.enterContext(patch.object(market,"_read",side_effect=AssertionError("unexpected network")))
        self.session = dict(state="open",verified=True,label="交易",lastSession="2026-12-23",
                            local="2026-12-23 10:10:00",zone="北京时间",close="2026-12-23 15:00")
        self.enterContext(patch.object(market.sessions,"status",return_value=self.session))

    def test_cold_load_and_failure_do_not_import_old_market_numbers(self):
        with patch.object(market, "_local_summary", side_effect=AssertionError("old report")), \
             patch.object(market, "_extras", side_effect=AssertionError("old indices")):
            data = app.ui_overview("CN")
            self.assertEqual((data["liveStatus"],data["asof"]),("loading",""))
            self.assertIsNone(data["up"])
            self.assertFalse(any(data[k] for k in ("indices","globalIndices","distribution","gainers",
                                                    "losers","comparison","concepts","sectors","moves")))
            market._put(("breadthRetry","CN"),True,6)
            self.assertEqual(app.ui_overview("CN")["liveStatus"],"retry")
            self.assertEqual(market.quotes(["sh600519"]),{})
            row = market.search("贵州茅台","CN")[0]
            self.assertIsNone(row["price"])
            self.assertEqual(row["asof"],"")

    def test_indices_can_arrive_before_the_report_and_old_session_cannot_win(self):
        current = dict(market._snapshot("sh000001"),snapshot=False,asof="2026-12-23 10:10:00")
        market._put(("quote","sh000001"),current,5)
        market._put(("breadth","CN"),dict(asof="2026-12-18 15:00:00"),600)
        d=app.ui_overview("CN")
        self.assertEqual(d["liveStatus"],"loading")
        self.assertEqual([v["asof"] for v in d["indices"]], [current["asof"]])
        report=market._pack("CN",{"sh000001":current},False)
        market._put(("breadth","CN"),report,45)
        loaded = app.ui_overview("CN")
        self.assertEqual((loaded["liveStatus"],loaded["asof"]),("ready",current["asof"]))
        self.assertEqual(sum(loaded["distribution"]),1)
        self.assertNotIn("快照",loaded["source"])

    def test_isolated_missing_batch_retried_without_partial_publication(self):
        catalog={str(i):["Entry","","",True] for i in range(330)}
        retry=[]
        def fetch(keys):
            if keys[0]=="320":
                retry.append(True)
                if len(retry)==1:
                    raise TimeoutError()
            return {k:dict(price=1,volume=1,pct=1,amount=1,asof="2026-12-23 10:10:00") for k in keys}
        with patch.object(market,"catalog",return_value=catalog),patch.object(market,"fetch_quotes",fetch):
            self.assertEqual(market._refresh_breadth("CN")["up"],330)
            self.assertEqual(len(retry),2)
        with patch.object(market,"catalog",return_value=catalog),patch.object(
                market,"fetch_quotes",lambda keys: {} if keys[0]=="320" else fetch(keys)):
            self.assertIsNone(market._refresh_breadth("CN"))

    def test_crypto_header_missing_uses_verified_window_only_for_display(self):
        symbol="USFUT_MBT"
        rows=[dict(time=f"2026-12-22 23:4{i}",close=50000+i,volume=2,source="Yahoo Finance") for i in range(2)]
        market._put(("bars",symbol,"time"),rows,10)
        now=datetime.fromisoformat("2026-12-23T12:55:00+08:00")
        real_clock=market.sessions.market_time
        with patch.object(market.sessions,"market_time",side_effect=lambda v,t=None:real_clock(v,t or now)), \
             patch.object(market,"_saved_bars",return_value=[]):
            d=market.detail(symbol,"time")
            self.assertTrue(d["quote"]["snapshot"])
            self.assertEqual(d["quote"]["price"],50001)
            self.assertIsNone(d["quote"]["volume"])
            self.assertEqual(d["asof"],"2026-12-23 12:41")
            self.assertFalse(market._get(("quote",symbol)))
            self.assertEqual(market.order_quotes([symbol],set()),{})
            market._cache.clear()
            with self.assertRaisesRegex(ValueError,"在线行情"):
                market.detail(symbol,"time")
