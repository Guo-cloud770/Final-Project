"""No external traffic. Cloud calls are mocked and the real bridge binds loopback."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import agent
import bridge
import engine


class AgentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.symbol = "sh600000"
        self.quote = dict(symbol=self.symbol, market="CN", name="测试", code="600000",
                          price=10.0, prev=9.5, simulated=True)
        self.prices = {self.symbol: self.quote}
        self.cmd = dict(action="once", symbol=self.symbol, market="CN", simulated=True)
        self.key = "sk-test-fixture-redacted"
        with closing(self.connect()) as db, db:
            engine.init(db)
            engine.setup(db, 1)
            engine.setup(db, 2)
        self.enterContext(patch.object(agent, "_connect", self.connect))
        self.enterContext(patch.object(agent.freshness, "annotate", side_effect=lambda q: q))
        self.enterContext(patch.object(agent, "_RUNS", {}))
        self.feed = self.enterContext(patch.object(agent.market, "quotes", return_value=self.prices))
        self.addCleanup(agent.stop, 1)

    def connect(self):
        db = sqlite3.connect(self.folder / "test.db")
        db.row_factory = sqlite3.Row
        return db

    def state(self):
        with closing(self.connect()) as db, db:
            return engine.state(db, 1, self.prices)

    def dispatch(self, **data):
        return agent.handle(1, {**self.cmd, **data})

    def finished(self):
        for _ in range(300):
            status = agent.status(1)
            if not status["running"]:
                return status
            time.sleep(.01)
        self.fail("Agent did not finish in time")

    def test_suggest_by_default(self):
        self.assertFalse(agent.status(1)["running"])
        self.dispatch()
        s = self.finished()
        self.assertEqual(s["mode"], "suggest")
        self.assertEqual(s["trades"], 0)
        self.assertIn("买入", s["logs"][1]["message"])
        self.assertEqual(self.state()["orders"], [])

    def test_auto_buy_sell_budget_and_lots(self):
        self.dispatch(mode="auto", budget=50000)
        self.assertEqual(self.finished()["trades"], 1)
        buy = self.state()["orders"][0]
        self.assertEqual(buy["qty"], 400)
        self.assertEqual((buy["fee"],buy["protectionPrice"],buy["price"]), (5,10.1,10.001))
        self.assertEqual(buy["reason"], "Agent 模拟")
        self.assertEqual(buy["leverage"], 1)
        self.quote.update(price=9)
        self.dispatch(mode="auto", budget=1700)
        self.assertEqual(self.finished()["trades"], 1)
        sell = self.state()["orders"][0]
        self.assertEqual(sell["qty"], 100)
        self.assertEqual(sell["side"], "sell")
        self.dispatch(mode="auto", budget=899)
        self.assertEqual(self.finished()["trades"], 0)
        self.assertEqual(self.state()["positions"][0]["qty"], 300)

    def test_public_trade_queues_once_and_rechecks_budget_at_fill(self):
        self.quote.update(simulated=False, volume=200, asof="2026-02-02 09:30:05")
        self.dispatch(mode="auto", simulated=False, budget=5000)
        status = self.finished()
        self.assertEqual(status["trades"], 1)
        self.assertIn("新增成交量", status["logs"][1]["message"])
        self.assertEqual(self.state()["orders"][0]["status"], "pending")
        self.dispatch(mode="auto", simulated=False, budget=5000)
        self.assertEqual(self.finished()["trades"], 0)
        # Force a tighter persisted cap to test the independent fill-time check.
        with closing(self.connect()) as db, db:
            db.execute("UPDATE sim_orders SET agent_budget='4008' WHERE uid=1")
        self.quote.update(volume=700, asof="2026-02-02 09:30:06", price=10.01)
        self.assertEqual(self.state()["orders"][0]["status"], "rejected")
        self.assertEqual(self.state()["positions"], [])
        self.assertEqual(len(self.state()["orders"]), 1)

    def test_deny_ambiguous_configs(self):
        for overrides in (dict(mode="automatic"), dict(provider="unknown"), dict(market="INDEX"),
                          dict(provider="local", port=80), dict(provider="local", port="123/path"),
                          dict(simulated=1), dict(symbol="www.example.test/path"), dict(budget=0),
                          dict(budget=50001), dict(action="start", steps=21), dict(interval=1),
                          dict(provider="openai", key="secret\r\nwrong", model="test")):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    self.dispatch(**overrides)
        self.assertFalse(agent.status(1)["running"])

    def test_no_orders_if_source_changed_or_price_gap(self):
        for delta in (dict(price=12), dict(price=0), dict(market="HK"), dict(simulated=False), dict(stale=True)):
            self.feed.side_effect = [self.prices, {self.symbol: {**self.quote, **delta}}]
            self.dispatch(mode="auto")
            status = self.finished()
            self.assertEqual(status["logs"][0]["kind"], "error")
            self.assertEqual(status["trades"], 0)
        self.assertEqual(self.state()["orders"], [])

    def test_stale_skips_model_and_multiplier_caps_contracts(self):
        self.quote.update(market="USOPT", simulated=False, multiplier=100, stale=True, volume=500,
                          asof="2026-02-02 09:30:00")
        with patch.object(agent, "_decide") as decide:
            self.dispatch(market="USOPT", simulated=False)
            self.assertIn("60 秒", self.finished()["logs"][0]["message"])
            decide.assert_not_called()
        self.quote["stale"] = False
        self.dispatch(market="USOPT", mode="auto", simulated=False, budget=990)
        self.assertIn("1,010.65 USD", self.finished()["logs"][1]["message"])
        self.dispatch(market="USOPT", mode="auto", simulated=False, budget=2000)
        self.assertEqual(self.finished()["trades"], 1)
        self.assertEqual(self.state()["orders"][0]["qty"], 1)
        self.assertEqual(self.state()["wallets"]["USOPT"]["frozen"], 1010.65)

    def test_held_leveraged_and_pending_positions_stop_task(self):
        with closing(self.connect()) as db, db:
            engine.action(db, 1, dict(action="order", side="buy", type="limit",
                                      qty=100, limitPrice=8, symbol=self.symbol), self.prices)
        self.dispatch(mode="auto")
        self.assertIn("委托", self.finished()["logs"][0]["message"])
        self.prices["opTEST"] = dict(self.quote, market="CNOPT", symbol="opTEST", multiplier=10000)
        with closing(self.connect()) as db, db:
            engine.action(db, 1, dict(action="order", side="buy", symbol="opTEST",
                                      leverage=500, qty=2000), self.prices)
        self.dispatch(symbol="opTEST", market="CNOPT", mode="auto")
        self.assertIn("杠杆", self.finished()["logs"][0]["message"])
        self.prices["opTEST"]["price"] = 9.9
        self.dispatch(symbol="opTEST", market="CNOPT", mode="auto")
        self.assertIn("爆仓", self.finished()["logs"][0]["message"])
        with closing(self.connect()) as db:
            self.assertTrue(db.execute("SELECT locked_day FROM sim_wallets WHERE uid=1 AND market='CNOPT'").fetchone()[0])

    def test_cloud_request_and_result_shapes(self):
        valid = '{"action":"buy"}'
        for provider in agent._CLOUD:
            result = {"choices": [{"message": {"content": valid}, "finish_reason": "stop"}]}
            if provider == "openai":
                result = {"status": "completed", "output": [{"type": "reasoning"},
                          {"type": "message", "content": [{"type": "output_text", "text": valid}]}]}
            if provider == "claude":
                result = {"stop_reason": "end_turn", "content": [{"type": "text", "text": valid}]}
            with patch.object(agent, "_post", return_value=result) as post:
                self.dispatch(provider=provider, key=self.key, model="demo")
                status = self.finished()
                self.assertIn("买入", status["logs"][1]["message"])
                url, body, headers, _ = post.call_args.args
                self.assertEqual(url, agent._CLOUD[provider])
                self.assertIn(self.key, str(headers))
                self.assertNotIn(self.key, str(body))
                self.assertNotIn(self.key, str(status))
                self.assertNotIn(self.key, repr(agent._RUNS[1]))
                self.assertEqual(agent._RUNS[1].key, "")
                text = body["input"] if provider == "openai" else body["messages"][-1]["content"]
                self.assertEqual(set(json.loads(text)), bridge.FIELDS - {"provider"})
        self.assertNotIn(self.key.encode(), (self.folder / "test.db").read_bytes())

    def test_bad_model_output_and_no_credential_in_errors(self):
        for proposal in ({"action": "buy", "symbol": "usX"}, {"action": "short"},
                         {"action": "buy", "qty": 10000}, {"action": self.key}, {"action": []}):
            with patch.object(agent, "_post", return_value=proposal):
                self.dispatch(provider="trae", mode="auto")
                outcome = self.finished()
                self.assertEqual(outcome["logs"][0]["kind"], "error")
                self.assertNotIn(self.key, str(outcome))
        with patch.object(agent, "_post", side_effect=RuntimeError(self.key)):
            self.dispatch(provider="openai", key=self.key, model="test", mode="auto")
            self.assertNotIn(self.key, str(self.finished()))
        self.assertEqual(self.state()["orders"], [])

    def test_stop_during_network_request_discards_result(self):
        started = threading.Event()
        release = threading.Event()
        done = threading.Event()

        def slow_response(*args):
            started.set()
            release.wait(2)
            done.set()
            return {"action": "buy"}

        with patch.object(agent, "_post", side_effect=slow_response):
            self.dispatch(provider="local", mode="auto", action="start")
            self.assertTrue(started.wait(2))
            self.assertTrue(agent.status(1)["busy"])
            self.assertFalse(agent.status(2)["running"])
            with self.assertRaises(ValueError):
                self.dispatch()
            agent.stop(1)
            release.set()
            self.assertTrue(done.wait(2))
            self.assertFalse(agent.status(1)["running"])
        self.assertEqual(self.state()["orders"], [])

    def test_maximum_trades_per_run(self):
        job = agent._parse(1, {**self.cmd, "action": "start", "steps": 10, "mode": "auto"})
        job.interval = 0
        with patch.object(agent, "_decide", return_value="buy"):
            agent._worker(job)
        self.assertEqual(job.completed, 3)
        self.assertEqual(job.trades, 3)
        self.assertTrue(job.cancel.is_set())
        self.assertEqual(len(self.state()["orders"]), 3)

    def test_bridge_loopback_and_file_adapter(self):
        self.enterContext(patch.object(bridge, "INBOX", self.folder / "bridge"))
        with bridge.ThreadingHTTPServer(("127.0.0.1", 0), bridge.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
            thread.start()
            try:
                port = server.server_port
                self.dispatch(provider="local", port=port)
                self.assertIn("买入", self.finished()["logs"][1]["message"])
                for provider in ("trae", "harness"):
                    self.dispatch(provider=provider, port=port)
                    folder = bridge.INBOX / provider
                    for _ in range(150):
                        request = next(folder.glob("*.request.json"), None)
                        if request:
                            break
                        time.sleep(.01)
                    self.assertIsNotNone(request)
                    data = json.loads(request.read_text(encoding="utf-8"))
                    answer = folder / data["responseFile"]
                    answer.write_text('{"action":"hold"}', encoding="utf-8")
                    self.assertIn("观望", self.finished()["logs"][1]["message"])
                    self.assertFalse(answer.exists())
                    self.assertFalse(request.exists())
                with self.assertRaisesRegex(agent._Halt, "403"):
                    agent._post(f"http://127.0.0.1:{port}/decide", {}, {}, 2)
                with self.assertRaisesRegex(agent._Halt, "400"):
                    agent._post(f"http://127.0.0.1:{port}/decide", {}, {"X-Paper-Agent": "1"}, 2)
            finally:
                server.shutdown()
                thread.join(2)


if __name__ == "__main__":
    unittest.main()
