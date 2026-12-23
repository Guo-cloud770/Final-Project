"""Public links must belong to the requested security, date window and publisher."""
from datetime import date
import unittest
from unittest.mock import patch

import market
import news


class NewsTests(unittest.TestCase):
    def test_company_identity_and_date(self):
        link = "<a target='_blank' href='/corp/view/vCB_AllBulletinDetail.php?stockid={}&id={}'>公司公告</a>"
        text = "".join(f"2026-12-{day}&nbsp;"+link.format(code,day) for day,code in
                       [(11,"600519"),(12,"600519"),(17,"000001"),(18,"600519"),(19,"600519")])
        rows = news._parse(text,"600519",date(2026,12,18))
        self.assertEqual([i["time"] for i in rows],["2026-12-18","2026-12-12"])
        self.assertTrue(all("stockid=600519&" in i["url"] for i in rows))

    def test_context_rejects_other_publishers_dates_and_duplicate_links(self):
        article = '<a href="https://finance.sina.com.cn/stock/marketresearch/2026-12-18/doc-test01.shtml">沪深市场收盘行情分析</a>'
        text = article*2+article.replace("12-18","12-19")+article.replace("sina.com.cn","example.invalid")
        with patch.object(market,"_cache",{}), patch.object(market,"OFFLINE",False), \
                patch.object(market,"_read",return_value=text) as reader:
            for _ in range(2):
                result = news.context("CN","2026-12-18")
                self.assertEqual(len(result["items"]),1)
            reader.assert_called_once()

    def test_independent_failure(self):
        with patch.object(market,"_cache",{}), patch.object(market,"OFFLINE",False), \
                patch.object(market,"_read",side_effect=OSError):
            self.assertFalse(news.context("CN","2026-12-18")["items"])
            with self.assertRaises(ValueError):
                news.context("sh000001","2026-12-18")
