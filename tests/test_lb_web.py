"""Exercise account controls in memory, with no HTTP listener or real OAuth client."""
from email.message import Message
from io import BytesIO
import json
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import app


class LongbridgeWebTests(unittest.TestCase):
    def setUp(self):
        self.user = {"id": 1, "account": "12345678"}
        self.client = self.enterContext(patch.object(app, "lb_auth"))
        self.public = {"state": "unbound", "bound": False, "message": "使用公开行情"}
        self.client.status.return_value = {**self.public, "access_token": "private", "request": "private"}
        self.enterContext(patch.object(app, "connect", side_effect=lambda: sqlite3.connect(":memory:")))
        self.enterContext(patch.object(app.auth, "current", side_effect=lambda *_: self.user))
        self.enterContext(patch.object(app.auth, "digest", return_value="current-session"))

    def call(self, payload=None, *, headers=None, query=""):
        req = app.Handler.__new__(app.Handler)
        req.server = SimpleNamespace(server_port=8765)
        req.connection = Mock()
        req.command = "GET" if payload is None else "POST"
        req.path = "/api/longbridge" + query
        body = json.dumps(payload).encode() if payload is not None else b""
        req.rfile = BytesIO(body)
        req.headers = Message()
        values = {"Host": "localhost:8765", "Origin": "http://localhost:8765",
                  "X-Paper": "1", "X-Paper-Session": "current-session",
                  "Cookie": "tide8765=local", "Content-Type": "application/json",
                  "Content-Length": str(len(body))}
        for key, value in {**values, **(headers or {})}.items():
            if value is not None:
                req.headers[key] = value
        req.respond = Mock()
        req.run()
        req.respond.assert_called_once()
        return req.respond.call_args.args

    def test_status_and_actions_return_only_public_fields(self):
        self.assertEqual(self.call(), (200, self.public))
        self.client.start.assert_not_called()
        self.client.disconnect.assert_not_called()
        for action in ("start", "disconnect"):
            self.assertEqual(self.call({"action": action}), (200, self.public))
            getattr(self.client, action).assert_called_once_with()

    def test_requires_registered_local_session_and_same_origin(self):
        for headers in ({"Host": "other:8765"}, {"Origin": "https://other"}, {"X-Paper": None}):
            self.assertEqual(self.call({"action": "start"}, headers=headers)[0], 403)
        self.assertEqual(self.call(headers={"X-Paper-Session": "stale"})[0], 401)
        for user in (None, {"id": 2, "account": None}):
            self.user = user
            for body in (None, {"action": "start"}, {"action": "disconnect"}):
                self.assertEqual(self.call(body, headers={"X-Paper-Session": None})[0], 401)
        self.assertEqual(self.client.mock_calls, [])

    def test_rejects_unknown_fields_and_query_actions(self):
        for invalid in ({}, {"action": "login"}, {"action": True},
                        {"action": "start", "url": "private"}, {"action": "disconnect", "token": "private"}):
            self.assertEqual(self.call(invalid)[0], 400)
        self.assertEqual(self.call(query="?action=start")[0], 400)
        self.assertEqual(self.call({"action": "start"}, query="?code=private")[0], 400)
        self.assertEqual(self.client.mock_calls, [])

    def test_service_failures_do_not_expose_request_details(self):
        self.client.start.side_effect = ValueError("授权失败 private")
        status, result = self.call({"action": "start"})
        self.assertEqual(status, 400)
        self.assertNotIn("private", str(result))
