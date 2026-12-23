"""Rebuild searchable symbol catalogs. Optional pypinyin supports ticker initials."""
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
from pathlib import Path
import re
import sys
import time
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
SINA = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center."
NASDAQ = "https://www.nasdaqtrader.com/dynamic/SymDir/"


def fetch(url):
    for attempt in range(3):
        try:
            req = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"})
            with urlopen(req, timeout=14) as response:
                return response.read().decode("utf-8")
        except OSError:
            if attempt == 2:
                raise
            time.sleep(1 + 2 * attempt)


def mainland_hk(hk, etf=False):
    node = "qbgg_hk" if hk else "etf_hq_fund" if etf else "hs_a"
    method = SINA + ("getHKStock" if hk else "getHQNodeStock")
    count = int(json.loads(fetch(f"{method}Count?node={node}")))
    listing = SINA + ("getHKStockData" if hk else "getHQNodeData")

    limit = 60 if hk else 100

    def page(num):
        path = f"{listing}?page={num}&num={limit}&sort=symbol&asc=1&node={node}&symbol=&_s_r_a=page"
        return json.loads(fetch(path))

    names = {}
    with ThreadPoolExecutor(3) as executor:
        pages = (count+limit-1)//limit
        batches = list(executor.map(page, range(1, pages + 1)))
        while len(batches[-1]) == limit and len(batches) < pages+25:
            batches.append(page(len(batches)+1))
        for batch in batches:
            for item in batch:
                ticker = ("hk" if hk else "") + item["symbol"]
                name = item["name"].strip()
                if not hk:
                    name = re.sub(r"^(?:XD|DR|XR)", "", name)
                names[ticker] = [name, item.get("engname", ""), int(not etf)]
    if len(names) < count * .99:
        raise ValueError(f"partial catalog ({len(names)}/{count})")
    if not hk and "sh600519" in names:
        names["sh600519"][0] = "贵州茅台"
    if not hk and not etf:
        names.update(mainland_hk(False, True))
    return names


def american():
    names = {}
    for file in ["nasdaqlisted.txt", "otherlisted.txt"]:
        lines = fetch(NASDAQ + file).splitlines()
        header = lines[0].split("|")
        for line in lines[1:]:
            row = dict(zip(header, line.split("|")))
            if row.get("Test Issue") != "N":
                continue
            code = row.get("Symbol") or row["CQS Symbol"] or row["ACT Symbol"]
            if not re.fullmatch(r"[A-Z][A-Z0-9.]{0,11}", code):
                continue
            label = row["Security Name"].strip()
            # Keep ETFs searchable but omit them and warrants from stock rankings.
            stock = row["ETF"] == "N" and not re.search(
                r"\b(?:warrants?|rights?|preferred|units?|debentures?|notes?)\b", label, re.I)
            names["us" + code] = ["", label, int(stock)]
    return names


def refresh(group):
    names = american() if group == "US" else mainland_hk(group == "HK")
    if len(names) < {"US": 5000, "CN": 4500, "HK": 1750}[group]:
        raise ValueError("incomplete symbol list")
    print(f"{group}: {len(names)} codes, fetching market snapshot...", flush=True)
    sys.path.insert(0, str(ROOT.parent))
    import market
    try:
        from pypinyin import lazy_pinyin, Style
    except ImportError:
        print("未安装可选依赖 pypinyin，新增名称将不含拼音首字母。")
        lazy_pinyin = None
    quotes = {}
    for k in range(0, len(names), 320):
        batch = list(names)[k:k+320]
        try:
            quotes.update(market.fetch_quotes(batch, timeout=9))
        except OSError as err:
            print(f"{group} batch {k}: {err}")
        time.sleep(.18)
    if len(quotes) < len(names) * .75:
        raise ValueError(f"partial quotes ({len(quotes)}/{len(names)})")
    fields = ("price", "prev", "volume", "amount", "open", "high", "low", "cap", "asof", "ratio")
    previous = market.catalog(group)
    out = {}
    for symbol, (label, en, stock) in names.items():
        quote = quotes.get(symbol, {})
        shortname = label or quote.get("name", "") or en.split(" - ")[0].split(" Common Stock")[0][:34]
        initials = previous.get(symbol, ["","",""])[2]
        if lazy_pinyin and re.search("[一-龥]", shortname):
            initials = "".join(lazy_pinyin(shortname, style=Style.FIRST_LETTER, errors="ignore"))
        out[symbol] = [shortname, en, initials, stock] + [quote.get(key) for key in fields]
        if quote.get("nav"):
            out[symbol].append(quote["nav"])
    target = ROOT / (group + ".json.gz")
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()))
    tmp.replace(target)
    print(f"{group}: {len(quotes)} quotes, {target.stat().st_size} bytes.", flush=True)


def indices():
    sys.path.insert(0, str(ROOT.parent))
    import market
    data = {"indices": market.fetch_quotes(market.INDEX), "sparks": {}}
    with ThreadPoolExecutor(4) as pool:
        futures = {s:pool.submit(market._world_index,s) for s in market.WORLD}
        for s, task in futures.items():
            try:
                data["indices"][s] = task.result()
            except Exception as e:
                if s not in market._extras().get("indices", {}):
                    raise
                data["indices"][s] = market._extras()["indices"][s]
                print(s, e)
        tickers = []
        for group in ("CN", "US", "HK"):
            summary = market._local_summary(group)
            tickers.extend(q["symbol"] for key in ("gainers", "losers") for q in summary[key][:6])
        targets = market.fetch_quotes(tickers)
        targets.update({s:q for s,q in data["indices"].items() if s not in market.WORLD})
        futures = {s:pool.submit(market._sparkline,q) for s,q in targets.items()}
        for s, task in futures.items():
            try:
                data["sparks"][s] = task.result()
            except Exception as e:
                print(s, e)
    for q in data["indices"].values():
        q.update(source=q["source"]+" · 本地快照", snapshot=True)
    path = ROOT / "indices.json.gz"
    path.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False, separators=(",",":")).encode()))
    print(f"{len(data['indices'])} indices, {len(data['sparks'])} spark lines.")
    comparison()


def comparison():
    sys.path.insert(0, str(ROOT.parent))
    import market
    data = dict(market._saved_comparison())
    pair = market._fetch_cn_comparison()
    if pair:
        data["comparison"] = dict(pair,source=pair["source"]+" · 快照")
    sectors = market._sector_report()
    if sectors:
        data["sectorReport"] = sectors
    if data:
        path = ROOT / "comparison.json.gz"
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(json.dumps(data,ensure_ascii=False,separators=(",",":")).encode()))
        tmp.replace(path)
    print("沪深收盘成交对比", pair or "没有完整可比的两个交易日，保留原数据")


def histories():
    """Keep real example charts available in an offline classroom."""
    sys.path.insert(0, str(ROOT.parent))
    import market
    symbols = [s for group in market._START.values() for s in group.split()]
    symbols.extend(s for s in market.INDEX if s not in market.WORLD)
    symbols.extend(("sh510050", "sh510300", "sz159915"))
    quotes = market.fetch_quotes(symbols)
    data = {}
    with ThreadPoolExecutor(3) as pool:
        jobs = {
            (symbol, period):pool.submit(market._bars,q,period)
            for symbol,q in quotes.items() for period in ("day","5d","week","month")
        }
        for (symbol, period), task in jobs.items():
            try:
                try:
                    bars = task.result()
                except OSError:
                    time.sleep(.5)
                    bars = market._bars(quotes[symbol], period)
                if period == "5d":
                    values = [[b["time"], b["close"], b["volume"], b["amount"]] for b in bars]
                else:
                    values = [[b["time"], b["open"], b["high"], b["low"], b["close"], b["volume"]]
                              for b in bars[-440:]]
                data[symbol+"_"+period] = values
            except Exception as e:
                print(symbol, period, e)
    if len(data) < .8*len(jobs):
        raise ValueError("not enough history data")
    path = ROOT / "history.json.gz"
    path.write_bytes(gzip.compress(json.dumps(data, separators=(",",":")).encode()))
    print(f"{len(data)} history series, {path.stat().st_size} bytes")


if __name__ == "__main__":
    for selected in sys.argv[1:] or ["CN", "HK", "US", "INDEX", "HISTORY"]:
        if selected == "INDEX":
            indices()
        elif selected == "COMPARISON":
            comparison()
        elif selected == "HISTORY":
            histories()
        else:
            refresh(selected)
