"""Exercise persisted desktop logins only with temporary practice accounts."""
from collections import defaultdict, deque
from contextlib import closing
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent
import app
import auth
import market
import native_backend
from native_backend import DesktopSession


class SavedDesktopLogin(unittest.TestCase):
    password = "sample-only-login-01234"

    def setUp(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(app, DATA=data, LIMITS=defaultdict(deque)))
        self.enterContext(patch.multiple(market, OFFLINE=True, CLOSE_DIR=data))
        self.enterContext(patch.multiple(agent, _RUNS={}, _connect=None))
        self.enterContext(patch.object(auth, "KEY", b""))
        self.enterContext(patch.object(auth, "providers",
                                       return_value=dict(email=False, phone=False, demo=False)))
        self.client = DesktopSession()
        self.addCleanup(lambda: self.client.close())
        self.path = self.client.login_file

    def post(self, route, **data):
        return self.client.execute("/api/"+route, data, True, self.client.generation)

    def register(self, remember=True):
        result = self.post("register", name="临时测试", contact="desktop-only@gmail.com",
                           password=self.password, remember=remember)
        self.account = result["user"]["account"]
        return result

    def reopen(self):
        self.client.close()
        self.client = DesktopSession()
        return self.client.profile

    def test_auto_login_logout_and_opt_out(self):
        guest = self.client.profile["sessionId"]
        saved = self.register()
        self.assertTrue(saved["remembered"])
        self.assertNotIn("recovery", self.client.profile)
        payload = self.path.read_bytes()
        for value in (self.password, saved["recovery"], "desktop-only@gmail.com"):
            self.assertNotIn(value.encode(), payload)
        if os.name == "nt":
            self.assertNotIn(self.client.token.encode(), payload)
        else:
            self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        self.assertEqual(self.reopen()["sessionId"], saved["sessionId"])
        old = self.client.token
        self.assertEqual(self.post("logout")["sessionId"], guest)
        self.assertFalse(self.path.exists())
        with closing(app.connect()) as db:
            self.assertIsNone(auth.current(db, old))
        self.post("login", login=self.account, password=self.password, remember=False)
        self.assertEqual(self.reopen()["sessionId"], guest)
        self.post("login", login=self.account, password=self.password, remember=True)
        self.assertEqual(self.reopen()["user"], saved["user"])

    def test_disable_without_logging_out_and_expiry(self):
        self.register(False)
        self.assertFalse(self.path.exists())
        self.assertTrue(self.post("remember", remember=True)["remembered"])
        self.assertTrue(self.reopen()["remembered"])
        old, backup = self.client.token, self.path.read_bytes()
        result = self.post("remember", remember=False)
        self.assertFalse(result["remembered"])
        self.assertEqual(result["user"]["account"], self.account)
        self.assertFalse(self.path.exists())
        with closing(app.connect()) as db:
            self.assertIsNone(auth.current(db, old))
        self.path.write_bytes(backup)
        self.path.chmod(0o600)
        self.assertTrue(self.reopen()["user"]["guest"])
        self.post("login", login=self.account, password=self.password, remember=True)
        with closing(app.connect()) as db, db:
            db.execute("UPDATE sessions SET expires=1 WHERE remembered=1")
        self.assertTrue(self.reopen()["user"]["guest"])
        self.assertFalse(self.path.exists())

    def test_reset_and_deletion_revoke_saved_credentials(self):
        self.register()
        new = "temporary-second-password"
        self.assertFalse(self.post("password",oldPassword=self.password,password=new)["remembered"])
        self.assertFalse(self.path.exists())
        self.post("remember", remember=True)
        with self.assertRaises(ValueError):
            self.post("delete-account", account=self.account, password=self.password, confirm=True)
        self.assertTrue(self.reopen()["remembered"])
        token = self.client.token
        result = self.post("delete-account", account=self.account, password=new, confirm=True)
        self.assertTrue(result["user"]["guest"])
        self.assertFalse(self.path.exists())
        self.assertTrue(self.reopen()["user"]["guest"])
        with closing(app.connect()) as db:
            self.assertIsNone(auth.current(db,token))
            self.assertIsNone(auth.find_user(db,self.account))

    def test_corrupt_or_unwritable_device_record_fails_closed(self):
        self.register()
        self.path.write_bytes(b"invalid")
        self.assertTrue(self.reopen()["user"]["guest"])
        self.assertFalse(self.path.exists())
        with patch.object(native_backend, "_protect", side_effect=OSError):
            result = self.post("login", login=self.account, password=self.password, remember=True)
        self.assertTrue(result["rememberWarning"])
        self.assertFalse(result["remembered"])
        self.assertEqual(result["user"]["account"],self.account)
        self.assertTrue(self.reopen()["user"]["guest"])
