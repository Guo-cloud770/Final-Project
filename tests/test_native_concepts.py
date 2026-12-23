"""Verify board navigation and delayed responses in offscreen Qt."""
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import concepts
import market


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop only")
class NativeConceptTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", PAPER_OFFLINE="1"))
        self.enterContext(patch.object(market,"OFFLINE",True))
        self.enterContext(patch.object(market,"_schedule",return_value=None))
        self.enterContext(patch.object(market,"_get",return_value=None))
        from PySide6.QtWidgets import QApplication
        from native_home import HomePage
        self.app=QApplication.instance() or QApplication([])
        self.host=SimpleNamespace(open_symbol=Mock(),request=Mock())
        self.home=HomePage(self.host)
        self.addCleanup(self.home.close)
        self.report=concepts.overview({})

    def test_saved_directory_covers_both_daily_rankings(self):
        from native_home import _ConceptDialog, _flow_ranks
        from PySide6.QtWidgets import QPushButton
        dialog=_ConceptDialog(self.home,self.report)
        self.addCleanup(dialog.close)
        dialog.open()
        dialog.directory()
        by_id={r["id"]:r for r in dialog.rows}
        self.assertEqual(set(by_id),set(self.report["names"]))
        self.assertEqual(len(dialog.rows),len(by_id))
        for kind,report in (("行业",self.report["industryReport"]),("概念",self.report)):
            with self.subTest(kind=kind):
                buttons=dialog.findChildren(QPushButton)
                next(b for b in buttons if b.text().startswith(kind+" ")).click()
                ids=set(self.report["industries"])
                if kind=="概念":ids=set(by_id)-ids
                self.assertEqual({r["id"] for r in dialog.rows},ids)
                amounts=[r["flow"] for r in report["rows"] if r.get("flow") is not None]
                self.assertEqual(len(amounts),sum(r.get("flow") is not None for r in dialog.rows))
                for sign,order in ((1,"净流入优先"),(-1,"净流出优先")):
                    next(b for b in buttons if b.text()==order).click()
                    expected=sorted(amounts,reverse=sign>0)
                    self.assertEqual([r["flow"] for r in dialog.rows[:len(expected)]],expected)
                    leaders=_flow_ranks(report["rows"],sign)
                    self.assertEqual([r["flow"] for r in leaders],[n for n in expected if n*sign>0][:3])

    def test_dynamic_flow_rankings_exclude_zero_missing_and_excess_rows(self):
        from native_home import _ConceptDialog, _flow_ranks
        from PySide6.QtWidgets import QPushButton, QLabel
        rows=[dict(id=str(i),name=f"样本{i}",pct=10-i,flow=n) for i,n in
              enumerate((0,None,1,3,-2,4,-7,6))]
        self.assertEqual([r["flow"] for r in _flow_ranks(rows,1)],[6,4,3])
        self.assertEqual([r["flow"] for r in _flow_ranks(rows,-1)],[-7,-2])
        report=dict(self.report,rows=rows,industryReport=dict(rows=rows[:4]))
        card=self.home._concepts(report)
        self.addCleanup(card.close)
        card.resize(860,card.sizeHint().height())
        card.show()
        self.app.processEvents()
        buttons=card.findChildren(QPushButton)
        self.assertEqual(sum(not b.text() for b in buttons),5)
        self.assertLessEqual(card.minimumSizeHint().width(),860)
        self.assertEqual({b.text() for b in buttons if b.text()},{"行业","概念","全部板块 / 搜索  ›"})
        self.assertTrue(any("未提供行情发布时间" in w.text() for w in card.findChildren(QLabel)))
        with patch.object(self.home,"_render"):
            next(b for b in buttons if b.text()=="行业").click()
        industry=self.home._concepts(report)
        self.addCleanup(industry.close)
        self.assertEqual(sum(not b.text() for b in industry.findChildren(QPushButton)),2)
        next(b for b in industry.findChildren(QPushButton) if "样本3" in b.toolTip()).click()
        self.assertEqual(self.host.request.call_args.args[:2],("/api/concept",{"id":"3"}))
        self.home.findChild(_ConceptDialog).close()

    def test_directory_scope_search_and_net_order(self):
        from native_home import _ConceptDialog
        from PySide6.QtWidgets import QPushButton
        r=dict(id="300001",name="甲概念",flow=-1e8,inflow=2e8,outflow=3e8,pct=8)
        s=dict(id="800002",name="甲行业",flow=4e8,inflow=6e8,outflow=2e8,pct=-3)
        report=dict(industryReport=dict(rows=[s],fetchedAt="2026-01-02 15:05:30"),
                    rows=[r],names={r["id"]:r["name"],s["id"]:s["name"],"300003":"乙"},
                    industries=[s["id"]],snapshot=True)
        dialog=_ConceptDialog(self.home,report)
        dialog.open()
        dialog.directory()
        self.assertEqual([row["id"] for row in dialog.rows],["800002","300001","300003"])
        self.assertIn("行业",dialog.grid.item(0,1).text())
        self.assertIn("概念",dialog.grid.item(1,1).text())
        self.assertEqual([dialog.grid.item(0,i).text() for i in range(2,6)],
                         ["+4.00 亿","6.00 亿","2.00 亿","-3.00%"])
        self.assertEqual(dialog.grid.item(2,2).text(),"—")
        dialog.search.setText("甲")
        self.assertEqual(len(dialog.rows),2)
        def click(text):
            next(b for b in dialog.findChildren(QPushButton) if b.text()==text).click()
        click("净流出优先")
        self.assertEqual(dialog.rows,[r,s])
        click("行业 1")
        self.assertEqual(dialog.rows,[s])
        self.assertIn("15:05:30",dialog.stamp.text())
        self.assertNotIn("快照",dialog.stamp.text())
        click("概念 2")
        self.assertEqual(dialog.rows,[r])
        self.assertIn("快照",dialog.stamp.text())
        dialog.close()

    def test_heatmap_opens_matching_industry_then_stock(self):
        from native_home import _ConceptDialog
        from PySide6.QtWidgets import QPushButton
        name=self.report["names"]["881121"]
        data=dict(sectorSource="测试",sectors=[dict(name=name,flow=9e8,pct=3)],
                  concepts=dict(self.report,industries=["881121"]))
        card=self.home._sectors(data)
        self.addCleanup(card.close)
        buttons=card.findChildren(QPushButton)
        next(b for b in buttons if b.text()==name+"\n+9.00 亿").click()
        call=self.host.request.call_args
        self.assertEqual(call.args[:2],("/api/concept",{"id":"881121"}))
        dialog=self.home.findChild(_ConceptDialog)
        self.assertIsNotNone(dialog)
        call.args[2](concepts.detail("881121"))
        self.assertGreater(dialog.grid.rowCount(),0)
        self.assertIn("快照",dialog.stamp.text())
        self.assertIn("采集于",dialog.stamp.text())
        self.assertTrue(all(w.isVisible() for w in dialog.metrics))
        stock=dialog.rows[0]["symbol"]
        dialog.choose(0,0)
        self.host.open_symbol.assert_called_once_with(stock)

    def test_search_and_back_ignore_late_response_and_close(self):
        from native_home import _ConceptDialog
        from PySide6.QtCore import QEvent
        dialog=_ConceptDialog(self.home,self.report)
        dialog.open()
        dialog.directory()
        self.assertEqual(len(dialog.rows),len(self.report["names"]))
        dialog.search.setText("机器人")
        self.assertTrue(all("机器人" in r["name"] for r in dialog.rows))
        dialog.search.setText("300816")
        self.assertEqual(len(dialog.rows),1)
        dialog.choose(0,1)
        pending=self.host.request.call_args
        dialog.back.click()
        pending.args[2](concepts.detail("300816"))
        self.assertIsNone(dialog.code)
        self.assertEqual(dialog.grid.columnCount(),7)
        dialog.choose(0,0)
        pending=self.host.request.call_args
        dialog.close()
        self.app.sendPostedEvents(None,QEvent.DeferredDelete)
        pending.args[2](concepts.detail("300816"))
        pending.kwargs["on_error"]("迟到的错误")
        self.host.open_symbol.assert_not_called()
