"""Wire fixtures only: no account, saved prices, or network access."""
from datetime import datetime
from unittest import TestCase
from unittest.mock import Mock, patch

import lb_market
import market


DAY = "2026-12-21"


def quote(symbol="sh688981", stamp=DAY+" 13:00:05", **fields):
    venue = {"sh": "CN", "sz": "CN", "hk": "HK", "us": "US"}[symbol[:2]]
    q = dict(symbol=symbol, market=venue, stale=False, price=10, volume=600,
             asof=stamp, ticker=symbol, source="腾讯证券")
    if venue in ("HK", "US"):
        phase = fields.get("phase", "regular")
        q.update(source="长桥 OpenAPI", lbSymbol=lb_market._instrument(symbol)[1],
                 tradeDay=DAY, phase=phase, extendedPrint=phase!="regular",
                 volumeScope=f"longbridge:{DAY}:{phase}")
    return dict(q, **fields)


def tick(local, phase=0, kind="", size=13):
    return dict(timestamp=str(int(datetime.fromisoformat(local).timestamp())), price="10.5",
                volume=str(size), trade_session=phase, trade_type=kind, direction=1)


class ExecutionPrints(TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.APIError = OSError
        self.api.post.side_effect = AssertionError("unexpected request")
        self.read = Mock(side_effect=AssertionError("unexpected request"))
        self.generation = Mock(return_value=3)
        for p in (patch.object(market, "OFFLINE", False), patch.object(market, "_cache", {}),
                  patch.object(market, "_busy", {}), patch.object(market, "_read", self.read),
                  patch.object(market.lb_auth, "connected", return_value=True),
                  patch.object(market.lb_auth, "generation", self.generation),
                  patch.object(lb_market, "_client", return_value=self.api)):
            p.start()
            self.addCleanup(p.stop)

    def tape(self, q):
        return market.execution_prints({q["symbol"]: q})

    def test_tencent_date_unit_repetitions_and_watermark(self):
        self.read.side_effect = ['t=[20261221,"1"];', 't=[0,"1/11:29:59/9/0/3/0/B|'
                                 '2/13:00:01/9.5/0/2/0/B|3/13:00:01/9.5/0/2/0/B|'
                                 '4/13:00:02/nan/0/1/0/S|5/13:00:04/9/0/0/0/S|'
                                 '6/13:00:05/10/0/1/0/S|7/13:00:06/11/0/1/0/S"];']
        rows = self.tape(quote())["sh688981"]
        self.assertEqual(rows, [dict(asof=DAY+" 13:00:01", price=9.5, volume=200)]*2 +
                         [dict(asof=DAY+" 13:00:05", price=10, volume=100)])
        rows.clear()
        self.assertEqual(len(self.tape(quote())["sh688981"]), 3)
        self.assertEqual(self.read.call_count, 2)
        self.api.post.assert_not_called()

    def test_missing_or_wrong_day_and_failed_requests(self):
        self.read.side_effect = ['t=[20261218,"1"];', TimeoutError(), 't=[20261221,"1"];', "invalid"]
        for symbol in ("sh600519", "sz000001", "sz300750"):
            self.assertEqual(self.tape(quote(symbol)), {})
        with patch.object(lb_market, "_now", return_value=datetime.fromisoformat(DAY+"T13:01+08:00")):
            self.api.post.side_effect = TimeoutError()
            self.assertEqual(self.tape(quote("hk00700")), {})
            self.api.post.assert_called_once()

    def test_us_midnight_uses_actual_dates_and_same_phase(self):
        now = datetime.fromisoformat(DAY+"T00:00:08-05:00")
        q = quote("usAAPL", DAY+" 00:00:05", phase="overnight")
        self.api.post.side_effect = None
        self.api.post.return_value = dict(symbol="AAPL.US", trades=[
            tick("2026-12-20T19:59:59-05:00", 2), tick("2026-12-20T23:59:59-05:00", 3),
            tick(DAY+"T00:00:02-05:00", 3, "I"), tick(DAY+"T00:00:03-05:00", 3, "W"),
            tick(DAY+"T00:00:04-05:00", 1), tick(DAY+"T00:00:06-05:00", 3)])
        with patch.object(lb_market, "_now", return_value=now):
            self.assertEqual(self.tape(q)["usAAPL"], [
                dict(asof="2026-12-20 23:59:59", price=10.5, volume=13),
                dict(asof=DAY+" 00:00:02", price=10.5, volume=13)])
            self.api.post.assert_called_once()
            self.assertEqual(self.api.post.call_args.args,
                             ("/v1/quote/trades", {"symbol":"AAPL.US", "count":80}))
        # The detail cache can span several phases of the same trading day.
        self.assertEqual(self.tape(quote("usAAPL", DAY+" 04:00:01", phase="pre")), {})

    def test_hk_shares_and_auth_generation(self):
        self.api.post.side_effect = None
        self.api.post.return_value = dict(symbol="700.HK", trades=[
            tick(DAY+"T11:59:59+08:00"), tick(DAY+"T13:00:01+08:00", kind="*"),
            tick(DAY+"T13:00:03+08:00", size=1)])
        with patch.object(lb_market, "_now", return_value=datetime.fromisoformat(DAY+"T13:00:10+08:00")):
            self.generation.side_effect = [3, 4, 4, 4]
            self.assertEqual(self.tape(quote("hk00700")), {})
            self.assertEqual(self.tape(quote("hk00700")), {
                "hk00700": [dict(asof=DAY+" 13:00:03", price=10.5, volume=1)]})
            self.assertEqual(self.api.post.call_count, 2)

    def test_skip_unusable_quotes_without_requests(self):
        for q in (quote(snapshot=True, delayedMatch=True), quote(simulated=True), quote(stale=True),
                  quote(source="长桥 OpenAPI"), quote("hk00700", source="腾讯证券"),
                  quote("usAAPL", source="Alpaca BOATS"), quote("usAAPL", lbSymbol="MSFT.US"),
                  quote("usAAPL", phase="overnight"), quote("sh000001"), quote(market="USFUT"),
                  quote(stamp=DAY+" 12:05:02"), quote(stamp="bad")):
            self.assertEqual(self.tape(q), {})
        with patch.object(market, "OFFLINE", True):
            self.assertEqual(self.tape(quote()), {})
        self.api.post.assert_not_called()
        self.read.assert_not_called()
        self.read.side_effect = ['t=[20261221,"1"];', 't=[0,"1/13:00:01/10/0/3/0/B"];']
        self.assertEqual(self.tape(quote(stale=True, delayedMatch=True))["sh688981"][0]["volume"], 300)

    def test_order_quotes_only_pending_and_no_shared_mutation(self):
        source = {"sh600519": quote("sh600519"), "sz000001": quote("sz000001"), "missing": None}
        rows = [dict(asof=DAY+" 13:00:01", price=9.5, volume=200)]
        with patch.object(market, "quotes", return_value=source), \
                patch.object(market, "execution_prints", return_value={"sh600519":rows}) as read:
            result = market.order_quotes(list(source), set())
            self.assertEqual(set(result), {"sz000001", "sh600519"})
            read.assert_not_called()
            result = market.order_quotes(list(source), {"sh600519", "missing"})
            read.assert_called_once()
            self.assertEqual(set(read.call_args.args[0]), {"sh600519"})
            self.assertIn("session", result["sz000001"])
            self.assertEqual(result["sh600519"]["executionPrints"], rows)
            self.assertNotIn("executionPrints", result["sz000001"])
            self.assertNotIn("executionPrints", source["sh600519"])
            self.assertNotIn("session", source["sz000001"])

    def test_limited_workers_prioritize_unserved_symbols(self):
        symbols = ("sh600519", "sh600036", "sz000001", "sz300750", "sh688981")
        selected = {s: quote(s) for s in symbols}
        row = dict(time="13:00:02", price=10, volume=100)
        with patch.object(market, "_ticks", return_value=[row]) as read:
            self.assertEqual(len(market.execution_prints(selected)), 4)
            self.assertEqual(read.call_count, 4)
            self.assertEqual(set(market.execution_prints(selected)), set(symbols))
            self.assertEqual(read.call_count, 5)
