"""Public references for optional reading. These never affect the analysis or orders."""
from datetime import date, timedelta
from html import unescape
import re

import market


_SINA = "https://finance.sina.com.cn/stock/"
_BULLETINS = "https://vip.stock.finance.sina.com.cn"
_NEWS = re.compile(
    r"""<a\b[^>]*?\bhref=["'](https://finance\.sina\.com\.cn/stock/(?:marketresearch|relnews/cn|y|cpbd|jsy)/"""
    r"""(\d{4}-\d{2}-\d{2})/doc-[a-z0-9]+\.shtml)["'][^>]*>([^<]{8,150})</a>""")
_REPORTS = re.compile(
    r"""(\d{4}-\d{2}-\d{2})(?:\s|&nbsp;)*<a\b[^>]*?\bhref=["']"""
    r"""/corp/view/vCB_AllBulletinDetail\.php\?stockid=(\d{6})&(?:amp;)?id=(\d{1,14})["'][^>]*>([^<]{2,150})</a>""")


def _parse(text, code, day):
    items = {}
    if code:
        start = (day-timedelta(days=6)).isoformat()
        for stamp, symbol, article, title in _REPORTS.findall(text):
            if symbol != code or not start <= stamp <= day.isoformat():
                continue
            try:
                date.fromisoformat(stamp)
            except ValueError:
                continue
            link = f"{_BULLETINS}/corp/view/vCB_AllBulletinDetail.php?stockid={code}&id={article}"
            items[link] = dict(url=link, time=stamp, title=unescape(title).strip())
    else:
        for link, stamp, title in _NEWS.findall(text):
            if day.isoformat() != stamp or re.search(r"^\s*\[|开户|广告|下载|_20\d*$",title):
                continue
            items[link] = dict(url=link, time=stamp, title=unescape(title).strip())
    return sorted(items.values(), key=lambda r:r["time"], reverse=True)[:4]


def context(subject, day):
    """One allowlisted source, only on demand. Never accept arbitrary URLs."""
    date_key = date.fromisoformat(day)
    code = None
    if subject != "CN":
        if not re.fullmatch(r"(?:sh|sz|bj)\d{6}",subject) or subject not in market.catalog("CN"):
            raise ValueError("不支持的证券代码")
        if not market.catalog("CN")[subject][3]:
            return dict(source="该证券暂不支持公司公告",items=[])
        code = subject[2:]
    source = "新浪财经 · 公司公告" if code else "新浪财经 · 股票频道"
    url = f"{_BULLETINS}/corp/go.php/vCB_AllBulletin/stockid/{code}.phtml" if code else _SINA
    key = ("public-links",subject,day)
    cached = market._get(key)
    if cached:
        return cached
    if market.OFFLINE:
        return dict(source=source, items=[], status="离线模式未查询公开信息")
    try:
        html = market._read(url,timeout=3,encoding="gb18030" if code else "utf8")
        result = dict(source=source, items=_parse(html, code, date_key))
        market._put(key,result,600)
        return result
    except (OSError,ValueError):
        return dict(source=source, items=[], status="来源暂时无法访问")
