"""Offline tests for provider selection and isolated personal snapshots."""
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import engine
import freshness
import market
import personal_build


class ProviderSelection(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(market,OFFLINE=False,_cache={},_busy={}))
        self.active=self.enterContext(patch.object(market.lb_auth,"connected",return_value=True))
        self.enterContext(patch.object(market.lb_auth,"generation",return_value=5))
        self.fetch=self.enterContext(patch.object(market.lb_market,"fetch"))
        self.base=dict(symbol="usAAPL",market="US",source="公开源",price=10,
                       asof="2026-12-18 16:00:00")
        self.current=dict(self.base,price=11,source="长桥 OpenAPI",
                          lbSymbol="AAPL.US",asof="2026-12-20 20:30:00",volume=10)
        self.fetch.return_value={"usAAPL":self.current}
        market._put(("quote","usAAPL"), self.base, 60)
        self.enterContext(patch.object(market.us_hours,"enabled",return_value=False))

    def test_latest_quote_is_separate_and_unlink_uses_public(self):
        self.assertEqual(market.quotes(["usAAPL"])["usAAPL"],self.current)
        self.assertEqual(market._get(("quote","usAAPL")),self.base)
        self.active.return_value=False
        self.assertEqual(market.quotes(["usAAPL"])["usAAPL"],self.base)
        self.fetch.assert_called_once()

    def test_older_data_and_bad_network_cannot_replace_public(self):
        self.fetch.return_value={"usAAPL":dict(self.current,asof="2026-12-16 12:00:00")}
        self.assertEqual(market.quotes(["usAAPL"])["usAAPL"],self.base)
        self.fetch.side_effect=TimeoutError()
        market._cache.clear()
        market._put(("quote","usAAPL"),self.base,60)
        self.assertEqual(market.quotes(["usAAPL"]).get("usAAPL"),self.base)

    def test_personal_snapshot_only_display_fields_and_no_fills(self):
        raw=personal_build.encode({"usAAPL":dict(self.current,secret="do-not-save")},
            {"usAAPL":[dict(time="2026-12-20 20:29",close=11,secret="do-not-save"),
                        dict(time="2026-12-20 20:31",close=12)]})
        plain=gzip.decompress(raw)
        self.assertNotIn(b"do-not-save",plain)
        stock=json.loads(plain)["stocks"]
        self.assertEqual(len(stock["usAAPL"]["minutes"]),1)
        with patch.object(market,"_personal",return_value=stock),patch.object(market,"OFFLINE",True):
            q=market._snapshot("usAAPL")
            self.assertTrue(q["snapshot"])
            self.assertIn("个人快照",q["source"])
            self.assertTrue(freshness.annotate(q)["stale"])
            self.assertIsNone(engine._sample(q))
            self.assertEqual(market._saved_bars("usAAPL","time")[0]["close"],11)
            self.fetch.assert_not_called()

    def test_another_user_cannot_load_personal_blob(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory)/"personal-prices.bin").write_bytes(b"not a Windows grant")
            with patch.object(market,"DATA",Path(directory)),patch.object(
                    market.lb_auth,"_protect",side_effect=OSError()):
                market._personal.cache_clear()
                self.assertEqual(market._personal(),{})
                market._personal.cache_clear()
