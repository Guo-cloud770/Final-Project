"""Loopback account lifecycle tests. Only the temporary ledger and mock contacts are used."""
from collections import defaultdict, deque
from contextlib import closing
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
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

if __package__:
    from .test_app import Browser, EMAIL, NEW_PASS, PASS, PHONE
else:
    from test_app import Browser, EMAIL, NEW_PASS, PASS, PHONE


OTHER = "paper.testing+keep000000@qq.com"


class RememberWebTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.providers = {"email": False, "phone": False, "demo": True}
        self.quote = dict(symbol="sh600000", code="600000", name="测试", market="CN", price=10,
                          asof="2026-02-02 10:00:00", volume=10000, simulated=False, stale=False)
        for override in (
            patch.object(app, "DATA", folder), patch.object(app, "LIMITS", defaultdict(deque)),
            patch.object(auth, "KEY", b""), patch.object(auth, "providers", return_value=self.providers),
            patch.object(auth, "demo_enabled", return_value=True),
            patch.object(agent, "_RUNS", {}), patch.object(agent, "_connect", app.connect),
            patch.object(market, "OFFLINE", True), patch.object(market, "CLOSE_DIR", folder),
            patch.object(market, "order_quotes", side_effect=lambda symbols, pending:
                         {s: self.quote.copy() for s in symbols if s == self.quote["symbol"]}),
        ):
            self.enterContext(override)
        self.delivery = self.enterContext(patch.object(auth, "deliver"))
        app.initialize()
        self.server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), app.Handler))
        thread = threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def browser(self, cookie=""):
        client = Browser(self)
        client.cookie = cookie
        return client

    def check_profile(self, profile, remembered, account):
        self.assertIs(profile["remembered"], remembered)
        self.assertEqual(profile["rememberDays"], 30)
        self.assertEqual(profile["user"]["account"], account)
        self.assertIs(profile["user"]["guest"], account is None)

    def check_cookie(self, client, age):
        entry = SimpleCookie(client.last_cookie)[f"tide{self.server.server_port}"]
        self.assertTrue(entry["httponly"])
        self.assertEqual(entry["samesite"], "Strict")
        self.assertEqual(entry["max-age"], "" if age is None else str(age))
        if age is None:
            self.assertFalse(entry["expires"])
        elif age:
            with closing(app.connect()) as db:
                row = db.execute("SELECT expires FROM sessions WHERE token=?",
                                 (auth.digest("session", entry.value),)).fetchone()
            self.assertIsNotNone(row)
            self.assertAlmostEqual(row["expires"] - time.time(), age, delta=10)
        self.assertEqual(bool(entry.value), age != 0)

    def register(self, client, remember=True, email=EMAIL):
        self.check_profile(client.guest(), False, None)
        guest = client.cookie
        profile = client.request("register", dict(name="测试用户", contact=email, password=PASS,
                                                 remember=remember))
        self.assertRegex(profile["user"]["account"], r"^[0-9]{8}$")
        self.check_profile(profile, remember, profile["user"]["account"])
        self.check_cookie(client, 2592000 if remember else None)
        self.browser(guest).request("records", expected=401)
        return profile

    def uid(self, client):
        with closing(app.connect()) as db:
            return auth.current(db, client.cookie.split("=", 1)[1])["id"]

    def test_register_login_start_logout_with_and_without_remember(self):
        client = self.browser()
        account = self.register(client, False)["user"]["account"]
        self.check_profile(client.request("start", {}), False, account)
        for remember in (True, False):
            with self.subTest(remember=remember):
                old = client.cookie
                profile = client.request("login", dict(login=account, password=PASS, remember=remember))
                self.check_profile(profile, remember, account)
                self.check_cookie(client, 2592000 if remember else None)
                self.assertNotEqual(client.cookie, old)
                self.browser(old).request("records", expected=401)
                self.check_profile(client.request("start", {}), remember, account)
        old = client.cookie
        self.assertEqual(client.request("logout", {}), {"ok": True})
        self.check_cookie(client, 0)
        self.browser(old).request("records", expected=401)

    def test_remember_rotates_token_and_preserves_identity(self):
        client = self.browser()
        profile = self.register(client)
        account = profile["user"]["account"]
        uid = self.uid(client)
        self.check_profile(self.browser(client.cookie).request("start", {}), True, account)
        for remember in (False, True):
            old = client.cookie
            result = client.request("remember", {"remember": remember},
                                    headers={"X-Paper-Session": profile["sessionId"]})
            self.check_profile(result, remember, account)
            self.check_cookie(client, 2592000 if remember else None)
            self.assertEqual(self.uid(client), uid)
            self.assertNotEqual(old, client.cookie)
            self.browser(old).request("records", expected=401)
            self.check_profile(client.request("start", {}), remember, account)
        saved = client.cookie
        client.request("logout", {})
        self.check_cookie(client, 0)
        self.browser(saved).request("records", expected=401)

    def test_start_does_not_restore_an_expired_remembered_session(self):
        client = self.browser()
        self.register(client)
        uid, saved = self.uid(client), client.cookie
        with closing(app.connect()) as db, db:
            db.execute("UPDATE sessions SET expires=0 WHERE uid=?", (uid,))
        self.browser(saved).request("records", expected=401)
        self.check_profile(client.guest(), False, None)
        self.assertNotEqual(self.uid(client), uid)
        self.assertNotEqual(client.cookie, saved)

    def test_password_change_and_recovery_revoke_saved_sessions(self):
        owner, second = self.browser(), self.browser()
        account = self.register(owner)["user"]["account"]
        second.guest()
        second.request("login", dict(login=account, password=PASS, remember=True))
        old = owner.cookie, second.cookie
        changed = owner.request("password", dict(oldPassword=PASS, password=NEW_PASS))
        for cookie in old:
            self.browser(cookie).request("records", expected=401)
        second.guest()
        second.request("login", dict(login=account, password=PASS), expected=400)
        second.request("login", dict(login=account, password=NEW_PASS, remember=True))
        old = owner.cookie, second.cookie
        recovery = self.browser()
        recovery.guest()
        restored = recovery.request("recover", dict(login=account, recovery=changed["recovery"],
                                                     password=PASS))
        self.assertEqual(restored["user"]["account"], account)
        for cookie in old:
            self.browser(cookie).request("records", expected=401)

    def test_delete_requires_registered_user_account_password_and_confirmation(self):
        owner, guest = self.browser(), self.browser()
        profile = self.register(owner)
        account = profile["user"]["account"]
        payload = dict(confirm=True, account=account, password=PASS)
        guest.request("delete-account", payload, expected=401)
        visitor = guest.guest()
        guest.request("delete-account", payload, expected=400)
        owner.request("delete-account", payload, expected=401,
                      headers={"X-Paper-Session": visitor["sessionId"]})
        wrong = "10000000" if account != "10000000" else "20000000"
        for invalid in (dict(account=account, password=PASS), dict(payload, confirm=False),
                        dict(payload, confirm="true"), dict(payload, confirm=1),
                        dict(payload, account=wrong), dict(payload, password=NEW_PASS)):
            owner.request("delete-account", invalid, expected=400)
            self.check_profile(owner.request("start", {}), True, account)

    def seed_portfolio(self, client, next_stamp):
        client.request("watch", {"symbol": "sh600000", "add": True})
        client.request("trade", {"action": "claim"})
        client.request("trade", dict(action="order", symbol="sh600000", side="buy",
                                     type="market", qty=300, simulated=False))
        self.quote["volume"] += 100
        self.quote["asof"] = next_stamp
        order = client.request("state")["state"]["orders"][0]
        self.assertEqual((order["status"], order["filledQty"]), ("pending", 100))

    def owned_rows(self, uid, contacts):
        with closing(app.connect()) as db:
            tables = [r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name GLOB 'sim_*'")]
            self.assertTrue({"sim_cards", "sim_wallets", "sim_positions", "sim_orders", "sim_tape"}
                            <= set(tables))
            rows = {}
            for table in tables + ["users", "watchlist", "sessions"]:
                column = "id" if table == "users" else "uid"
                rows[table] = [tuple(row) for row in db.execute(
                    f'SELECT * FROM "{table}" WHERE {column}=? ORDER BY rowid', (uid,))]
            rows["codes"] = [tuple(r) for r in db.execute("SELECT * FROM codes ORDER BY contact")
                             if r["contact"] in contacts]
            return rows

    def test_delete_erases_only_target_including_every_session_and_contact(self):
        other, remote, owner = self.browser(), self.browser(), self.browser()
        other_account = self.register(other, email=OTHER)["user"]["account"]
        remote.guest()  # The target must have the highest user ID to expose SQLite rowid reuse.
        profile = self.register(owner)
        account = profile["user"]["account"]
        owner.request("code", {"contact": PHONE})
        owner.request("bind", dict(contact=PHONE, password=PASS, code=self.delivery.call_args.args[2]))
        remote.request("login", dict(login=account, password=PASS, remember=True))
        self.seed_portfolio(other, "2026-02-02 10:00:01")
        self.seed_portfolio(owner, "2026-02-02 10:00:02")
        self.providers["email"] = True
        for contact in (EMAIL, PHONE, OTHER):
            owner.request("code", {"contact": contact})
        uid, keep_uid = self.uid(owner), self.uid(other)
        # Fresh accounts normally have no pre-upgrade windows. Include one
        # per account so the test also covers purging pending historical work.
        with closing(app.connect()) as db, db:
            for account_id in (uid, keep_uid):
                run = app.equity_history.current(db,account_id,"CN")
                p = db.execute("SELECT * FROM sim_positions WHERE uid=?",(account_id,)).fetchone()
                app.equity_history.save_interval(db,run,"2026-02-02 10:01:00","2026-02-02 10:15:00",
                                                 0,{p["symbol"]:p})
        target_keys = {auth.digest("email", EMAIL), auth.digest("phone", PHONE)}
        keep_keys = {auth.digest("email", OTHER)}
        target = self.owned_rows(uid, target_keys)
        keep = self.owned_rows(keep_uid, keep_keys)
        for table in target:
            self.assertTrue(target[table] and keep[table], table)
        self.assertEqual(len(target["sessions"]), 2)
        self.assertEqual(len(target["codes"]), 2)
        old = owner.cookie
        result = owner.request("delete-account", dict(confirm=True, account=account, password=PASS),
                               headers={"X-Paper-Session": profile["sessionId"]})
        self.assertEqual(result, {"ok": True})
        self.check_cookie(owner, 0)
        self.assertEqual(self.owned_rows(uid, target_keys), {name: [] for name in target})
        self.assertEqual(self.owned_rows(keep_uid, keep_keys), keep)
        self.check_profile(other.request("start", {}), True, other_account)
        self.browser(old).request("records", expected=401)
        remote.request("records", expected=401)
        self.check_profile(owner.guest(), False, None)
        self.assertNotEqual(self.uid(owner), uid)
        for login in (account, EMAIL):
            owner.request("login", dict(login=login, password=PASS, remember=True), expected=400)


if __name__ == "__main__":
    unittest.main()
