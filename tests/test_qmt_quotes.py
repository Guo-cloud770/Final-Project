"""Offline fixtures for the local MiniQMT reader. Never import the real SDK."""
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import qmt_quotes as qmt


def tick(**updates):
    return dict({"timetag": "20250508 09:45:12", "lastPrice": 11.1, "lastClose": 11,
                 "open": 10.8, "high": 11.25, "low": 10.55, "volume": 5210,
                 "amount": 5627100, "pvolume": 521032}, **updates)


class QmtQuotesTests(unittest.TestCase):
    def test_batch_filter_units_and_exchange_time(self):
        epoch = int(datetime.fromisoformat("2025-05-08T10:01:12+08:00").timestamp())
        rows = {"600000.SH": tick(), "000001.SZ": tick(time=epoch*1000+456),
                "510300.SH": tick(time=epoch), "159915.SZ": tick(volume=0, amount=0),
                "000333.SZ": tick()}
        with patch.object(qmt, "_read", return_value=rows) as read:
            out = qmt.fetch("", ["sh600000", "sz000001", "sh510300", "sz159915", "sh600000",
                                 "sh000001", "sz399001", "usTSLA", "hk00700", "bj920001",
                                 "sz123456", "sh600000\n", None, "sh600000;exit()"])
        read.assert_called_once_with(58610, ["600000.SH", "000001.SZ", "510300.SH", "159915.SZ"])
        self.assertEqual(set(out), {"sh600000", "sz000001", "sh510300", "sz159915"})
        self.assertEqual(out["sh600000"], {"price": 11.1, "asof": "2025-05-08 09:45:12",
                         "prev": 11, "high": 11.25, "low": 10.55, "open": 10.8,
                         "amount": 5627100, "volume": 521000})
        for symbol in ("sz000001", "sh510300"):
            self.assertEqual(out[symbol]["asof"], "2025-05-08 10:01:12")
        self.assertEqual(out["sz159915"]["amount"], 0)
        self.assertEqual(out["sz159915"]["volume"], 0)

    def test_reject_malformed_ticks_and_unavailable_values(self):
        with patch.object(qmt, "_read") as read:
            for row in (None, {}, tick(lastPrice=True), tick(lastPrice=-1), tick(lastPrice=0),
                        tick(lastPrice=float("nan")), tick(lastPrice=float("inf")),
                        tick(timetag=None), tick(timetag="20250229 13:12:44"),
                        tick(timetag="99991231 12:00:00"), tick(timetag="12:00:00")):
                read.return_value = {"600000.SH": row}
                self.assertEqual(qmt.fetch("59999", ["sh600000"]), {})
            for lots in (None, True, -1, float("inf"), 1.1, 10**22, "15"):
                read.return_value = {"600000.SH": tick(timetag=None, stime="20250508 09:45:12",
                                                       volume=lots, high=None, open=-1, amount=-5)}
                row = qmt.fetch("59999", ["sh600000"])["sh600000"]
                for key in ("volume", "high", "open", "amount"):
                    self.assertIsNone(row[key])

    def test_port_and_symbol_validation_happen_before_launch(self):
        with patch.object(qmt, "_read") as read:
            for bad in ("22", "65536", "58610\n", "0", " -c ", "localhost:58610", "example.com",
                        "-1234", "５８６１０", "C:\\python.exe", None, True, 58610):
                with self.assertRaises(ValueError) as error:
                    qmt.fetch(bad, ["sh600000"])
                self.assertIn(str(error.exception), qmt.ERRORS)
            self.assertEqual(qmt.fetch("58610", ["sh600000.SH", "sh60000x", "usAAPL"]), {})
            read.assert_not_called()

    def test_offline_never_starts_interpreter(self):
        with patch.dict(os.environ, PAPER_OFFLINE="1"), patch.object(qmt, "_python") as python:
            with self.assertRaises(ValueError) as error:
                qmt.fetch("", ["sh600000"])
            self.assertIn(str(error.exception), qmt.ERRORS)
            python.assert_not_called()

    def test_process_constraints_and_error_redaction(self):
        with patch.dict(os.environ, PAPER_OFFLINE="0", PRIVATE_TEST_TOKEN="hidden"), \
             patch.object(qmt, "_python", return_value=Path(sys.executable)), \
             patch.object(subprocess, "run") as run:
            for status, raw in ((41, b""), (1, b"secret"), (0, b"not-json"), (0, b"[]"),
                                (0, b"*" * 5000)):
                run.return_value = subprocess.CompletedProcess([], status, raw)
                with self.assertRaises(ValueError) as error:
                    qmt.fetch("55551", ["sh600000"])
                self.assertIn(str(error.exception), qmt.ERRORS)
            params, opts = run.call_args
            self.assertEqual(params[0], [sys.executable, "-I", "-X", "utf8", "-c", qmt._WORKER])
            self.assertFalse(opts["shell"])
            self.assertNotIn("PRIVATE_TEST_TOKEN", opts["env"])
            self.assertEqual(opts["stderr"], subprocess.DEVNULL)
            self.assertEqual(json.loads(opts["input"]), [55551, ["600000.SH"]])
            self.assertGreater(opts["timeout"], 0)
            for exc in (OSError("secret"), subprocess.TimeoutExpired(["secret"], opts["timeout"])):
                run.side_effect = exc
                with self.assertRaises(ValueError) as error:
                    qmt.fetch("", ["sh600000"])
                self.assertIn(str(error.exception), qmt.ERRORS)

    def test_child_uses_only_read_only_sdk_and_suppresses_sdk_banner(self):
        # Exercise the actual subprocess pipes against an in-memory stand-in.
        fake_sdk = """
import os, sys, types
assert sys.flags.isolated
class FakeData:
    def connect(self, ip, port):
        assert ip == "127.0.0.1" and port == 58888
        self.connected = True
        print("private client path")
        os.write(1, b"diagnostics")
    def get_full_tick(self, symbols):
        assert self.connected and symbols == ["600000.SH"]
        return {"600000.SH": {"time": 1746669672000, "lastPrice": 7.2, "volume": 6,
                              "internal": "never export"}}
sys.modules["xtquant"] = types.SimpleNamespace(xtdata=FakeData())
"""
        with patch.dict(os.environ, PAPER_OFFLINE="0"), \
             patch.object(qmt, "_python", return_value=Path(sys.executable)), \
             patch.object(qmt, "_WORKER", fake_sdk + qmt._WORKER):
            rows = qmt._read(58888, ["600000.SH"])
        self.assertEqual(rows, {"600000.SH": {"time": 1746669672000, "lastPrice": 7.2, "volume": 6}})
