"""Offline public-board parsing, fallback and read-only API tests."""
from datetime import datetime
import unittest
from unittest.mock import patch

import app
import concepts
import market


def page(index, code, flow, group="gn", pages=2):
    return f"""<span class="page_info">{index}/{pages}</span><tr>
      <td>{index}</td><td><a href="/{group}/detail/code/{code}/">板块{index}</a></td>
      <td>12</td><td>1.50%</td><td>3.25</td><td>1.02</td><td>{flow}</td>
      <td>120</td><td>A&amp;B</td><td>5.01%</td></tr>"""


class Boards(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(market, OFFLINE=True, _cache={}, _busy={}))

    def test_paginated_daily_flows_are_reported_amounts(self):
        pages = [page(1, "302035", "-2.10"), page(2, "301085", "2.22")]
        with patch.object(market, "_read", side_effect=pages) as read:
            rows = concepts.flow_ranking("gn",read)
        self.assertEqual([r["id"] for r in rows],["301085","302035"])
        self.assertEqual((rows[0]["inflow"],rows[0]["outflow"],rows[0]["flow"]),
                         (325000000,102000000,222000000))
        self.assertEqual(rows[0]["leader"],"A&B")
        self.assertEqual(rows[1]["flow"],-210000000)
        self.assertTrue(read.call_args.args[0].endswith("/desc/page/2/"))
        with patch.object(market, "_read", return_value=page(1,"881121","-4.51","thshy",1)):
            self.assertEqual(market._sectors_cn()[0]["flow"],-451000000)

    def test_bad_page_keeps_last_full_ranking_marked_as_snapshot(self):
        with patch.object(market, "_read", return_value=page(1,"301085","3")):
            with self.assertRaises(ValueError):
                concepts.flow_ranking("gn", market._read)
        market._put(("concepts","ranking"),dict(data=[{"id":"301085","flow":1}],fetchedAt="old"),-1)
        with patch.object(market,"OFFLINE",False):
            def failure():
                raise OSError()
            value=concepts._get("ranking",failure,120,block=True)
            self.assertTrue(value["snapshot"])
            self.assertEqual(value["fetchedAt"],"old")

    def test_snapshot_and_members_are_distinct_from_executable_quotes(self):
        with patch.object(market,"_read",side_effect=AssertionError("offline")):
            report=app.ui_overview("CN")["concepts"]
            self.assertTrue(report["snapshot"] and report["industryReport"]["snapshot"])
            industry_ids=set(report["industries"])
            self.assertGreaterEqual(len(industry_ids),90)
            self.assertGreaterEqual(len(report["names"])-len(industry_ids),390)
            for source in (report, report["industryReport"]):
                seen=set()
                for row in source["rows"]:
                    self.assertNotIn(row["id"],seen)
                    self.assertEqual(report["names"][row["id"]],row["name"])
                    self.assertEqual(row["id"] in industry_ids,source is not report)
                    seen.add(row["id"])
                for row in source["rows"][:3]+source["rows"][-3:]:
                    details=concepts.detail(row["id"])
                    self.assertTrue(details["snapshot"])
                    self.assertTrue(details["members"])
                    self.assertTrue(all("asof" not in r for r in details["members"]))
            self.assertNotIn("concepts",app.ui_overview("US"))

    def test_reject_unknown_board_or_wrong_detail(self):
        for key in (None,"../881121", "999999", "881121/"):
            with self.assertRaises(ValueError):
                concepts.detail(key)
        self.assertIsNone(concepts.parse_detail("<h3>其他<span>123456</span></h3>","300816","机器人概念"))

    def test_fast_api_changes_polling_not_source_timestamp(self):
        q=dict(symbol="usAAPL",market="US",price=30,source="public",asof="2026-12-21 12:30:01")
        with patch.object(market,"quotes",return_value={"usAAPL":q}) as fetch, \
             patch.object(app.freshness.time,"time",return_value=datetime.fromisoformat("2026-12-22T01:30:10+08:00").timestamp()):
            result=app.Handler.read_api(None,None,None,"/api/quotes",{"fast":"1","symbols":"usAAPL"})
        fetch.assert_called_once_with(["usAAPL"],fast=True)
        self.assertEqual(result["usAAPL"]["asof"],q["asof"])
        self.assertEqual(result["usAAPL"]["refreshMs"],1000)
        self.assertNotIn("refreshMs",q)
