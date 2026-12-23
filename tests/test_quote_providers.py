"""Isolated user profiles and deterministic, out-of-order quote feeds."""
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import lb_auth
import market
import quote_providers as providers


def row(second, price=10.1):
    stamp = f"2026-02-02 10:00:{second:02}"
    epoch = int(datetime.fromisoformat(stamp).replace(tzinfo=market.CST).timestamp())
    return dict(price=price, prev=10, asof=stamp, epoch=epoch, volume=5000)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(lb_auth,"_file",return_value=self.folder/"longbridge.dat"))
        self.enterContext(patch.object(lb_auth,"_offline",return_value=False))
        self.enterContext(patch.object(providers,"_observed",{}))
        self.secret = "test-only-opaque-value"
        self.bind = dict(action="save", provider="sina", key=self.secret)
        self.remote = self.enterContext(patch.object(providers.sina_quotes,"fetch",
                                                     return_value={"sh600000":row(1)}))

    def test_bind_probe_reconnect_revoke_and_no_secrets_in_status(self):
        result = providers.manage(self.bind)
        self.assertNotIn(self.secret, json.dumps(result))
        self.remote.assert_not_called()
        self.assertNotIn("sina", providers.active())
        self.assertEqual(providers._load("sina"), self.secret)
        self.assertFalse((self.folder/"sina.dat").exists())
        path = self.folder/"sina-metered.dat"
        if os.name=="nt":
            self.assertNotIn(self.secret.encode(), path.read_bytes())
        else:
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        old = providers._revision("sina")
        self.assertFalse(providers.fetch("sina",old,["sh600000"]))
        self.remote.assert_not_called()
        self.remote.side_effect = ValueError("接口意外回显"+self.secret)
        with self.assertRaisesRegex(ValueError, "行情连接失败"):
            providers.manage(dict(action="check",provider="sina"))
        self.assertEqual(old, providers._revision("sina"))
        self.remote.side_effect = None
        providers.manage(dict(action="check",provider="sina"))
        self.remote.assert_called_with(self.secret, ["sh600000"])
        self.assertNotIn("sina", providers.active())
        providers.manage(dict(action="limit",provider="sina",daily=50))
        self.assertIn("sh600000",providers.fetch("sina",old,["sh600000"]))
        providers.manage(dict(action="disconnect",provider="sina"))
        self.assertFalse(path.exists())
        self.assertFalse(providers.fetch("sina",old,["sh600000"]))

    def test_invalid_inputs_and_missing_exchange_timestamp_are_rejected(self):
        for bad in (dict(self.bind, provider="../fake"), dict(self.bind, key="unsafe\nheader"),
                    dict(self.bind, key="abc...def123"), dict(self.bind, action="bind"),
                    dict(self.bind,url="invalid"), dict(self.bind, provider="qmt",key="0"),
                    dict(self.bind, action="disconnect")):
            with self.assertRaises(ValueError):
                providers.manage(bad)
        self.remote.assert_not_called()
        providers.manage(self.bind)
        for value in (None, {}, {"price":10.1}, dict(row(5),asof="2099-01-01 10:00:00"),
                      dict(row(3), price=float("nan")),dict(row(2),price=True)):
            self.remote.return_value = {"sh600000":value}
            with self.assertRaises(ValueError):
                providers.manage(dict(action="check",provider="sina"))
        self.assertEqual(providers.active(),{})

    def test_sina_usage_is_bounded_across_threads_and_pauses_on_replacement(self):
        from concurrent.futures import ThreadPoolExecutor
        providers.manage(self.bind)
        providers.manage(dict(action="check",provider="sina"))
        providers.manage(dict(action="limit",provider="sina",daily=50))
        rev = providers.active()["sina"]
        with ThreadPoolExecutor(5) as pool:
            results=list(pool.map(lambda n:providers.fetch("sina", rev, ["sh600000"]),range(55)))
        self.assertEqual(sum(bool(r) for r in results),49)
        self.assertEqual(self.remote.call_count,50)
        providers.manage(dict(self.bind,key="replaced-fixture"))
        self.assertNotIn("sina",providers.active())
        self.assertEqual(providers._sina_budget(providers._revision("sina")),(0,50))
        with self.assertRaisesRegex(ValueError,"上限"):
            providers.manage(dict(action="check",provider="sina"))
        self.assertEqual(self.remote.call_count,50)

    def test_sina_save_offline_and_reopen_never_polls(self):
        with patch.object(lb_auth,"_offline",return_value=True):
            providers.manage(self.bind)
        with patch.object(providers,"_observed",{}):
            for _ in range(3):
                self.assertNotIn("sina",providers.active())
                item=next(p for p in providers.status()["providers"] if p["id"]=="sina")
                self.assertTrue(item["bound"])
                self.assertEqual((item["daily"],item["used"]),(0,0))
            providers.manage(dict(action="limit",provider="sina",daily=50))
            rev = providers.active()["sina"]
            providers.manage(dict(action="limit",provider="sina",daily=0))
            self.assertFalse(providers.fetch("sina",rev,["sh600000"]))
        self.remote.assert_not_called()

    def test_both_api_grants_coexist_and_offline_never_calls_adapter(self):
        with patch.object(providers.ifind_quotes,"fetch",return_value={"sh600000":row(2)}):
            providers.manage(dict(self.bind,provider="ifind",action="bind"))
            providers.manage(self.bind)
            providers.manage(dict(action="limit",provider="sina",daily=50))
            self.assertEqual(set(providers.active()),{"sina","ifind"})
            with patch.object(lb_auth,"_offline",return_value=True):
                self.assertEqual(providers.active(),{})
                with self.assertRaises(ValueError):
                    providers.manage(dict(action="check",provider="sina"))
            self.remote.assert_not_called()
            providers.manage(dict(action="disconnect",provider="ifind"))
            self.assertEqual(set(providers.active()),{"sina"})


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.names = ["sh600000","sz000001","sh600519","sz300750","sh601318"]
        self.grants = dict(ifind=1, qmt=2, sina=3, longbridge=4)
        for obj, prop, val in ((market,"OFFLINE",False),(market,"_cache",{}),(market,"_busy",{})):
            self.enterContext(patch.object(obj,prop,val))
        self.enterContext(patch.object(market, "_grants", side_effect=lambda:self.grants.copy()))
        self.public = self.enterContext(patch.object(market,"fetch_quotes",side_effect=self.public_rows))
        self.sources = self.enterContext(patch.object(providers,"fetch",side_effect=self.batch))
        self.longbridge = self.enterContext(patch.object(market.lb_market,"fetch",
                                                        side_effect=self.lb_rows))

    def public_rows(self, names):
        return {s:dict(row(30 if s==self.names[0] else 10), symbol=s, market="CN",
                       source="腾讯证券", simulated=False, ticker=s, asks=[[11,900]])
                for s in names}

    def batch(self, provider, rev, names):
        selected = self.names[rev]
        return {s:row(30 if s==selected else 9, 10+rev) for s in names}

    def lb_rows(self, names, base):
        return {s:dict(base[s], **row(30 if s==self.names[-1] else 5), source="长桥 OpenAPI",
                       lbSymbol=s[2:]+".SH", simulated=False) for s in names}

    def test_all_five_sources_can_win_in_one_parallel_batch(self):
        # All four grants must start before the public request finishes.
        barrier = threading.Barrier(5,timeout=2)
        def together(fn):
            def wrapped(*args):
                if args[0]!="sina" or args[-1]==(self.names[0],):
                    barrier.wait()
                return fn(*args)
            return wrapped
        self.public.side_effect = together(self.public_rows)
        self.sources.side_effect = together(self.batch)
        self.longbridge.side_effect = together(self.lb_rows)
        result = market.quotes(self.names + [self.names[0]])
        self.assertEqual(["longbridge" if result[s].get("lbSymbol") else
                          result[s].get("personalFeed","public") for s in self.names],
                         ["public","ifind","qmt","sina","longbridge"])
        self.assertEqual(self.sources.call_count,2+len(self.names))
        self.assertEqual(self.longbridge.call_count,1)
        for s in self.names:
            self.assertEqual(result[s]["asof"],row(30)["asof"])
            self.assertEqual(market._get(("quote",s))["source"],"腾讯证券")
            self.assertEqual(result[s]["ticker"],s)
        self.assertEqual(result[self.names[1]]["volumeScope"],"ifind:2026-02-02:regular")
        self.assertEqual(result[self.names[1]]["asks"],[])
        self.grants.clear()
        self.assertEqual(market.quotes(self.names)[self.names[2]]["source"],"腾讯证券")

    def test_error_one_feed_and_revocation_during_request(self):
        def response(provider, rev, symbols):
            if provider=="ifind":
                raise OSError()
            if provider=="qmt":
                self.grants.pop("qmt")
            return self.batch(provider, rev, symbols)
        self.sources.side_effect = response
        result = market.quotes(self.names)
        self.assertEqual(result[self.names[1]]["source"],"腾讯证券")
        self.assertEqual(result[self.names[2]]["source"],"腾讯证券")
        self.assertEqual(result[self.names[3]]["personalFeed"],"sina")

    def test_public_outage_and_timestamp_guards(self):
        self.public.side_effect = OSError()
        self.enterContext(patch.object(market,"_snapshot",return_value=None))
        s = self.names[1]
        result = market.quotes([s])
        self.assertEqual(result[s]["personalFeed"],"ifind")
        self.assertEqual(result[s]["price"],11)
        for q in (dict(row(5), market="CN", simulated=True),dict(row(6), market="CN", epoch=1),
                  dict(row(7), market="CN", asof="bad"), dict(row(10), market="CN")):
            self.assertIsNone(market._quote_rank(q, row(8)["epoch"]))
