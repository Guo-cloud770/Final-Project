"""End-to-end loopback tests with a throwaway DB, fictional contacts and local quote fixtures."""

from collections import defaultdict, deque
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import agent
import app
import auth
import market


EMAIL = "paper.testing+course000000@gmail.com"
PHONE = "00000001234"
PASS = "example-paper-local-01"
NEW_PASS = "example-paper-local-02"


class Browser:
    def __init__(self, case):
        self.case = case
        self.cookie = ""
        self.last_cookie = ""

    def request(self, path, data=None, *, expected=200, headers=None):
        port = self.case.server.server_port
        request_headers = {"X-Paper": "1", "Content-Type": "application/json",
                           "Origin": f"http://127.0.0.1:{port}", "Cookie": self.cookie}
        request_headers.update(headers or {})
        body = json.dumps(data).encode() if data is not None else None
        with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as client:
            client.request("POST" if body else "GET", "/api/" + path, body=body, headers=request_headers)
            response = client.getresponse()
            payload = json.loads(response.read())
            self.case.assertEqual(response.status, expected, f"{path} returned {response.status}")
            self.case.assertEqual(response.headers["Cache-Control"], "no-store")
            self.last_cookie = response.headers.get("Set-Cookie", "")
            if self.last_cookie:
                self.cookie = self.last_cookie.split(";", 1)[0]
            if expected >= 400:
                self.case.assertEqual(set(payload), {"error"})
            return payload

    def guest(self):
        result = self.request("start", {})
        self.case.assertTrue(result["user"]["guest"])
        return result


class AppTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(app, "DATA", Path(folder)))
        self.enterContext(patch.object(app, "LIMITS", defaultdict(deque)))
        self.enterContext(patch.object(auth, "KEY", b""))
        self.enterContext(patch.object(market, "OFFLINE", True))
        self.enterContext(patch.object(app.freshness, "annotate", side_effect=lambda q: q))
        self.enterContext(patch.object(agent, "_connect", app.connect))
        self.enterContext(patch.object(agent, "_RUNS", {}))
        self.enterContext(patch.object(auth, "demo_enabled", return_value=True))
        self.providers = {"email": False, "phone": False, "demo": True}
        self.enterContext(patch.object(auth, "providers", return_value=self.providers))
        self.delivery = self.enterContext(patch.object(auth, "deliver"))
        self.prices = {
            "sh600000": dict(symbol="sh600000", name="示例", code="600000", market="CN", price=10,
                             prev=9, volume=10000, asof="2026-02-02 10:00:00", simulated=False),
            "opTEST": dict(symbol="opTEST", name="测试合约", code="TEST", market="USOPT",
                           price=12, prev=11, volume=300, asof="2026-02-02 10:00:00",
                           multiplier=100, simulated=False),
        }
        self.enterContext(patch.object(market, "quotes", side_effect=lambda symbols:
                                      {s: self.prices[s].copy() for s in symbols if s in self.prices}))
        app.initialize()
        self.server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), app.Handler))
        thread = threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.stop_agents)
        self.client = Browser(self)

    @staticmethod
    def stop_agents():
        for uid in list(agent._RUNS):
            agent.stop(uid)

    def send_code(self, contact=PHONE):
        data = self.client.request("code", {"contact": contact})
        self.assertEqual(data, {"ok": True})
        kind, address, code = self.delivery.call_args.args
        self.assertEqual(address, contact)
        self.assertEqual(kind, "phone" if contact == PHONE else "email")
        self.assertRegex(code, r"^[0-9]{6}$")
        with closing(app.connect()) as db:
            record = db.execute("SELECT * FROM codes").fetchone()
            self.assertEqual(record["contact"], auth.digest(kind, contact))
            self.assertEqual(record["digest"], auth.digest(record["contact"], code))
            self.assertEqual(record["attempts"], 0)
        return code

    def test_personal_quote_credentials_require_registered_session_and_json_post(self):
        import quote_providers as qp
        client = self.client
        client.guest()
        key = "fake-interface-credential"
        payload = {"provider":"sina","action":"save","key":key}
        client.request("quote-providers",expected=401)
        client.request("quote-providers",payload,expected=401)
        client.request("register",dict(name="测试用户",contact=EMAIL,password=PASS))
        with patch.object(qp.lb_auth, "_file", return_value=app.DATA / "longbridge.dat"), \
                patch.object(qp.lb_auth,"_offline",return_value=False), \
                patch.object(qp.sina_quotes,"fetch",return_value=self.prices) as remote:
            client.request("quote-providers?key=test",expected=400)
            client.request("quote-providers",payload,expected=403,headers={"Origin":"http://elsewhere.test"})
            client.request("quote-providers",dict(payload,url="https://elsewhere.test"),expected=400)
            remote.assert_not_called()
            result = client.request("quote-providers",payload)
            remote.assert_not_called()
            self.assertNotIn(key,json.dumps(result))
            self.assertTrue(next(p for p in result["providers"] if p["id"]=="sina")["bound"])
            client.request("quote-providers",dict(provider="sina",action="disconnect"))
            self.assertFalse(any(p["bound"] for p in client.request("quote-providers")["providers"]))

    def test_exchange_dates_and_calendar(self):
        self.client.guest()
        result = self.client.request("calendar?market=HK")
        self.assertEqual(result["session"]["zone"], "香港时间")
        self.assertEqual(len(result["days"]), 14)
        self.assertEqual(result["days"][0]["date"], result["session"]["local"][:10])
        self.client.request("calendar?market=INVALID", expected=400)
        overview = self.client.request("overview?market=CN")
        self.assertEqual(overview["session"]["zone"], "北京时间")
        self.assertEqual(overview["asof"][:10], overview["comparison"]["date"])
        self.assertEqual(overview["asof"], overview["moves"]["asof"])
        self.prices["sh600000"]["source"] = "测试报价"
        detail = self.client.request("detail?symbol=sh600000&period=week")
        self.assertEqual(detail["quote"]["asof"], detail["moves"]["asof"])
        self.assertIn("离线",self.client.request("context?subject=CN&date=2026-12-18")["status"])
        self.client.request("context?subject=sh999999&date=2026-12-18",expected=400)

    def test_require_session_and_same_origin(self):
        self.assertEqual(self.client.request("health"), {"app": "tide-paper"})
        for path in ("state", "agent"):
            self.client.request(path, expected=401)
        for path in ("watch", "trade", "agent", "code", "register", "password"):
            self.client.request(path, {}, expected=401)
        for bad in [{"Origin": "https://example.invalid"}, {"Host": "example.invalid"}, {"X-Paper": ""}]:
            self.client.request("start", {}, expected=403, headers=bad)
        self.client.request("start", {}, expected=400, headers={"Content-Type": "text/plain"})
        self.client.guest()
        self.assertIn("HttpOnly", self.client.last_cookie)
        self.assertIn("SameSite=Strict", self.client.last_cookie)
        self.client.request("watch", {"symbol": "invalid symbol", "add": True}, expected=400)
        self.client.request("trade", {"action": "unknown"}, expected=400)
        self.client.request("register", {"name": [], "password": 10}, expected=400)
        self.client.request("unknown", expected=404)
        self.delivery.assert_not_called()

    def test_guest_registration_login_recovery_and_isolation(self):
        first = self.client
        original = first.guest()
        first.request("watch", {"symbol": "sh600000", "add": True})
        guest_cookie = first.cookie
        created = first.request("register", {"contact": EMAIL, "name": "测试用户", "password": PASS,
                                            "tiers": {"US": 500000, "CN": 200000}})
        self.assertNotEqual(guest_cookie, first.cookie)
        user = created["user"]
        account, recovery = user["account"], created["recovery"]
        self.assertRegex(account, r"^[0-9]{8}$")
        self.assertRegex(recovery, r"^[0-9a-f]{24}$")
        self.assertEqual(user, {"account": account, "guest": False, "name": "测试用户",
                                "phone": False, "email": True})
        self.assertNotIn(EMAIL, str(created))
        self.assertNotIn(PASS, str(created))
        self.assertIn("sh600000", created["watch"])
        self.assertEqual(first.request("state")["state"]["wallets"]["CN"]["initial"], 200000)
        with closing(app.connect()) as db:
            row = db.execute("SELECT * FROM users WHERE account=?", (account,)).fetchone()
            self.assertEqual(row["email"], auth.digest("email", EMAIL))
            self.assertNotEqual(row["password"], PASS)
            self.assertEqual(row["recovery"], auth.digest("recovery", recovery))
            self.assertIsNone(auth.current(db, guest_cookie.split("=", 1)[1]))
            self.assertIsNotNone(auth.current(db, first.cookie.split("=", 1)[1]))
        second = Browser(self)
        self.assertEqual(second.guest()["watch"], original["watch"])
        self.assertEqual(second.request("state")["state"]["wallets"]["CN"]["initial"], 50000)
        second.request("login", {"login": account, "password": "invalid-pass"}, expected=400)
        login = second.request("login", {"login": account, "password": PASS})
        self.assertEqual(login["user"], user)
        self.assertEqual(login["watch"], created["watch"])
        self.assertIsNone(login["recovery"])
        first.request("logout", {})
        self.assertIn("Max-Age=0", first.last_cookie)
        first.request("state", expected=401)
        first.guest()
        changed = first.request("recover", {"login": EMAIL, "recovery": recovery, "password": NEW_PASS})
        self.assertNotEqual(recovery, changed["recovery"])
        second.request("state", expected=401)
        second.guest()
        second.request("recover", {"login": EMAIL, "recovery": recovery, "password": PASS}, expected=400)
        second.request("login", {"login": EMAIL, "password": PASS}, expected=400)
        self.assertEqual(second.request("login", {"login": EMAIL.upper(), "password": NEW_PASS})["user"], user)
        changed_again = first.request("password", {"oldPassword": NEW_PASS, "password": PASS})
        self.assertNotEqual(changed["recovery"], changed_again["recovery"])
        second.request("state", expected=401)
        self.delivery.assert_not_called()

    def test_phone_otp_attempt_limit_expiry_registration_and_login(self):
        self.client.guest()
        code = self.send_code()
        self.client.request("code", {"contact": PHONE}, expected=400)
        self.assertEqual(self.delivery.call_count, 1)
        registration = {"contact": PHONE, "name": "虚拟号码", "password": PASS}
        wrong = "999999" if code != "999999" else "000000"
        for _ in range(5):
            self.client.request("register", {**registration, "code": wrong}, expected=400)
        self.client.request("register", {**registration, "code": code}, expected=400)
        with closing(app.connect()) as db, db:
            self.assertEqual(db.execute("SELECT attempts FROM codes").fetchone()[0], 5)
            db.execute("UPDATE codes SET sent=sent-61")
        code = self.send_code()
        with closing(app.connect()) as db, db:
            db.execute("UPDATE codes SET sent=sent-301")
        self.client.request("register", {**registration, "code": code}, expected=400)
        code = self.send_code()
        created = self.client.request("register", {**registration, "code": code})
        self.assertTrue(created["user"]["phone"])
        self.assertNotIn(PHONE, str(created))
        with closing(app.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM codes").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT phone FROM users WHERE account IS NOT NULL").fetchone()[0],
                             auth.digest("phone", PHONE))
        self.client.request("logout", {})
        self.client.guest()
        login = {"login": PHONE, "mode": "code"}
        self.client.request("login", {**login, "code": code}, expected=400)
        result = self.client.request("login", {**login, "code": self.send_code()})
        self.assertEqual(result["user"], created["user"])
        changed = self.client.request("recover", {**login, "code": self.send_code(), "password": NEW_PASS})
        self.assertNotEqual(changed["recovery"], created["recovery"])

    def test_verified_email_and_bound_phone(self):
        self.providers["email"] = True
        self.client.guest()
        email = "paper.testing+course000000@qq.com"
        payload = {"name": "验证测试", "contact": email, "password": PASS}
        self.client.request("register", payload, expected=400)
        result = self.client.request("register", {**payload, "code": self.send_code(email)})
        self.assertTrue(result["user"]["email"])
        bound = self.client.request("bind", {"contact": PHONE, "code": self.send_code(), "password": PASS})
        self.assertTrue(bound["user"]["phone"])
        self.assertEqual(bound["user"]["account"], result["user"]["account"])
        self.client.request("bind", {"contact": PHONE, "password": PASS}, expected=400)

    def test_undelivered_code_removed(self):
        self.client.guest()
        self.delivery.side_effect = RuntimeError("provider-private-value")
        response = self.client.request("code", {"contact": PHONE}, expected=400)
        self.assertNotIn("provider-private-value", str(response))
        with closing(app.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM codes").fetchone()[0], 0)

    def test_trade_api_public_partial_cancel_and_account_boundaries(self):
        self.client.guest()
        order = dict(action="order", symbol="sh600000", type="market", qty=300, side="buy",
                     protectionPrice="11.10")
        self.client.request("trade", {**order, "simulated": True}, expected=400)
        submitted = self.client.request("trade", {**order, "simulated": False})
        self.assertEqual(submitted["order"]["status"], "pending")
        self.assertEqual(submitted["order"]["protectionPrice"], 11.10)
        self.assertEqual(submitted["state"]["wallets"]["CN"]["frozen"], 3335)
        self.assertEqual(submitted["state"]["positions"], [])
        cancel = {"action": "cancel", "id": submitted["order"]["id"]}
        other = Browser(self)
        other.guest()
        other.request("trade", cancel, expected=400)
        self.assertEqual(other.request("state")["state"]["orders"], [])
        self.prices["sh600000"].update(asof="2026-02-02 10:00:01", volume=10100, price=11)
        partial = self.client.request("state")["state"]
        self.assertEqual(partial["orders"][0]["filledQty"], 100)
        self.assertEqual(partial["orders"][0]["price"], 11.0011)
        self.assertEqual(partial["wallets"]["CN"]["frozen"], 2220)
        cancelled = self.client.request("trade", cancel)
        self.assertEqual(cancelled["order"]["status"], "cancelled")
        self.assertEqual(cancelled["state"]["positions"][0]["qty"], 100)
        self.assertEqual((cancelled["order"]["slippage"], cancelled["order"]["fee"]), (.11, 5))
        self.assertEqual(cancelled["state"]["wallets"]["CN"]["available"], 48894.89)
        self.assertEqual(self.client.request("trade", {"action": "claim"})["state"]["cards"], 1)
        self.client.request("trade", {"action": "claim"}, expected=400)
        self.assertEqual(other.request("state")["state"]["cards"], 0)

    def test_agent_demo_uses_only_guest_wallet_and_logout_stops(self):
        self.client.guest()
        self.assertFalse(self.client.request("agent")["running"])
        cmd = dict(action="start", provider="demo", symbol="opTEST", market="USOPT",
                   simulated=False, budget=1250, mode="auto", steps=3, interval=60)
        self.assertTrue(self.client.request("agent", cmd)["running"])
        for _ in range(100):
            status = self.client.request("agent")
            if status["trades"] == 1 and not status["busy"]:
                break
            time.sleep(.02)
        self.assertEqual(status["trades"], 1)
        self.assertEqual(self.client.request("state")["state"]["orders"][0]["status"], "pending")
        self.prices["opTEST"].update(volume=301, asof="2026-02-02 10:00:04")
        state = self.client.request("state")["state"]
        self.assertEqual(state["positions"][0]["qty"], 1)
        self.assertEqual((state["orders"][0]["slippage"], state["orders"][0]["fee"]), (.60, .65))
        self.assertEqual(state["wallets"]["USOPT"]["equity"], 199998.75)
        with closing(app.connect()) as db:
            uid = auth.current(db, self.client.cookie.split("=", 1)[1])["id"]
        other = Browser(self)
        other.guest()
        self.assertEqual(other.request("agent")["logs"], [])
        self.assertEqual(other.request("state")["state"]["positions"], [])
        self.client.request("logout", {})
        self.assertFalse(agent.status(uid)["running"])
        self.client.request("agent", expected=401)


if __name__ == "__main__":
    unittest.main()
