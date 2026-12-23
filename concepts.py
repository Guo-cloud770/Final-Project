"""Read-only A-share themes. Board snapshots are never executable quotes."""
from concurrent.futures import wait
from datetime import datetime
from functools import lru_cache
import gzip
import html
import json
import re

import market

DIRECTORY = "https://q.10jqka.com.cn/gn/"
RANKING = "https://data.10jqka.com.cn/funds/{}zjl/field/je/order/desc/page/{}/"


def _plain(text):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", text)).split())


def _number(value, scale=1):
    text = value.rstrip("%").replace(",", "")
    if re.fullmatch(r"[+-]?\d{1,12}(?:\.\d{1,8})?", text):
        return round(float(text) * scale) if scale != 1 else float(text)


def _rows(page):
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", page, re.S | re.I):
        fields = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S | re.I)
        if fields:
            yield row, [_plain(x) for x in fields]


def parse_ranking(page, group="gn"):
    rows = {}
    for raw, cols in _rows(page):
        link = re.search(r"/"+group+r"/detail/code/(\d{6})/", raw)
        if not link or len(cols) < 10 or not cols[3].endswith("%") or not cols[1]:
            continue
        pct = _number(cols[3])
        if pct is None:
            continue
        key = link[1]
        rows[key] = dict(id=key, name=cols[1], pct=pct, flow=_number(cols[6], 10**8),
                         inflow=_number(cols[4], 10**8), outflow=_number(cols[5], 10**8),
                         count=int(cols[7]) if cols[7].isdigit() else None,
                         leader=cols[8], leaderPct=_number(cols[9]))
    return list(rows.values())


def flow_ranking(group, read):
    """Merge the site's numbered daily net-flow pages, keeping source net amounts."""
    assert group in ("gn","thshy")
    rows = {}
    page, pages = 1, 1
    while page <= pages:
        url = RANKING.format("gn" if group == "gn" else "hy", page)
        doc = read(url, timeout=4, encoding="gb18030")
        info = re.search(r'page_info["\']>\s*(\d+)/(\d+)', doc)
        if not info or int(info[1]) != page or not 1 <= int(info[2]) <= 16:
            raise ValueError("板块资金榜分页不可用")
        if page > 1 and pages != int(info[2]):
            raise ValueError("板块资金榜分页已发生变化")
        pages = int(info[2])
        batch = parse_ranking(doc, group)
        if not batch or not any(r["flow"] is not None for r in batch):
            raise ValueError("暂缺当日资金数据")
        for r in batch:
            rows[r["id"]] = r
        page += 1
    return sorted(rows.values(),key=lambda r:(r["flow"] is None, -(r["flow"] or 0)))


def parse_directory(page,group="gn"):
    return {code: _plain(name) for code,name in
            re.findall(r'/'+group+r'/detail/code/(\d{6})/["\'][^>]*>([^<>]+)</a>', page)
            if 0 < len(name) <= 48}


def parse_detail(page, code, expected, group="gn"):
    title = re.search(r"<h3[^>]*>([^<]+)<span[^>]*>(\d{6})</span>", page)
    if not title or _plain(title[1]) != expected:
        return None
    fields = { _plain(k): _plain(v) for k,v in
              re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", page, re.S) }
    breadth = re.fullmatch(r"(\d+)\s+(\d+)", fields.get("涨跌家数",""))
    members = []
    catalog = market.catalog("CN")
    for _, cols in _rows(page):
        if len(cols)<5 or not cols[0].isdigit() or not re.fullmatch(r"\d{6}", cols[1]):
            continue
        symbol = next((p+cols[1] for p in ("sh","sz","bj") if p+cols[1] in catalog), None)
        price = _number(cols[3])
        members.append(dict(code=cols[1], symbol=symbol, name=cols[2],
                            price=price if price and price>0 else None, pct=_number(cols[4])))
    if not members:
        return None
    return dict(id=code, name=expected, index=title[2], kind="行业" if group=="thshy" else "概念",
                pct=_number(fields.get("板块涨幅","")), flow=_number(fields.get("资金净流入(亿)",""),10**8),
                amount=_number(fields.get("成交额(亿)",""),10**8),
                up=int(breadth[1]) if breadth else None, down=int(breadth[2]) if breadth else None,
                members=members)


@lru_cache(1)
def _saved():
    path = market.DATA / "concepts.json.gz"
    return json.loads(gzip.decompress(path.read_bytes())) if path.is_file() else {}


def _get(key, fetch, ttl, *, block=False):
    """Publish complete responses only. Never infer an exchange timestamp."""
    cache_key = ("concepts",key)
    def load():
        try:
            data = fetch()
            if data:
                return dict(data=data, fetchedAt=datetime.now(market.CST).strftime("%Y-%m-%d %H:%M:%S"))
        except (OSError, ValueError, IndexError):
            pass
        old = market._get(cache_key, True)
        return dict(old or {}, snapshot=True)
    job = market._schedule(cache_key, load, lambda r: 90 if r.get("snapshot") else ttl)
    if block and job:
        wait([job], timeout=3.5)
    result = market._get(cache_key)
    if result and result.get("data"):
        return result
    prior = market._get(cache_key, True) or _saved().get(key)
    if not prior or not prior.get("data"):
        prior = _saved().get(key, {})
    return dict(prior, snapshot=True)


def _boards():
    directory = market._get(("concepts","directory"),True) or {}
    ranking = market._get(("concepts","ranking"),True) or {}
    industries = dict(_saved()["industries"]["data"])
    sectors = market._get("sectors",True) or {}
    industries.update((r["id"],r["name"]) for r in sectors.get("sectors",[]) if r.get("id"))
    names = {**_saved()["directory"]["data"], **directory.get("data",{})}
    for batch in (_saved()["ranking"]["data"], ranking.get("data",[])):
        names.update((r["id"],r["name"]) for r in batch)
    return {**names,**industries}, list(industries)


def overview(session):
    ttl = 120 if session.get("state")=="open" else 1800
    report = _get("ranking", lambda:flow_ranking("gn", market._read), ttl)
    _get("directory", lambda:parse_directory(market._read(DIRECTORY, encoding="gb18030")), 6*3600)
    sectors = market._get("sectors")
    source = sectors or market._get("sectors",True) or {}
    if source.get("sectors") and source["sectors"][0].get("id"):
        industry = dict(rows=source["sectors"], fetchedAt=source["sectorFetchedAt"], snapshot=not sectors)
    else:
        snap = _saved()["industryReport"]
        industry = dict(rows=snap["data"], fetchedAt=snap["fetchedAt"], snapshot=True)
    if not market.OFFLINE:
        # The saved directory can supply names, never a previous day's flows.
        last = session.get("lastSession") or ""
        if report.get("snapshot") or (report.get("fetchedAt") or "")[:10] < last:
            report = {}
        if industry["snapshot"] or (industry["fetchedAt"] or "")[:10] < last:
            industry = dict(rows=[], fetchedAt=None, snapshot=False)
    names, industries = _boards()
    return dict(rows=report.get("data",[]), fetchedAt=report.get("fetchedAt"),
                snapshot=bool(report.get("snapshot")), names=names, industries=industries,
                industryReport=industry)


def detail(code):
    if not isinstance(code,str) or not re.fullmatch(r"\d{6}",code):
        raise ValueError("无效的板块代码")
    names, industries = _boards()
    name = names.get(code)
    if not name:
        raise ValueError("未收录该板块，请刷新概念目录")
    group = "thshy" if code in industries else "gn"
    url = f"https://q.10jqka.com.cn/{group}/detail/code/{code}/"
    result = _get(code, lambda:parse_detail(market._read(url, timeout=3, encoding="gb18030"),
                                             code, name, group), 60, block=True)
    if not result.get("data"):
        raise ValueError("同花顺暂未返回该板块的成分股，请稍后重试")
    return dict(result["data"], fetchedAt=result["fetchedAt"], snapshot=bool(result.get("snapshot")))
