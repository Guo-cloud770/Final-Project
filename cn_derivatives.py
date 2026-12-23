"""Listed Shanghai ETF options and CFFEX index futures from Sina Finance."""
import gzip
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from urllib.request import Request, urlopen

from intraday import aggregate_daily

_PATH = Path(__file__).resolve().parent/"data"/"cn_derivatives.json.gz"
_FUTURES = {"IF":("沪深300",300),"IH":("上证50",300),"IC":("中证500",200),"IM":("中证1000",200)}
_OPTIONS = {
    "10013010":"50ETF购1月2850", "10013018":"50ETF沽1月2800",
    "10013009":"50ETF购1月2800", "10013020":"50ETF沽1月2900",
    "10013012":"50ETF购1月2950", "10013017":"50ETF沽1月2750",
    "10012882":"300ETF购1月4100","10012891":"300ETF沽1月4100",
    "10012881":"300ETF购1月4000","10012889":"300ETF沽1月3900",
    "10012883":"300ETF购1月4200","10012888":"300ETF沽1月3800",
}
CONTRACTS = {"CNOPT_"+code:("CNOPT",name) for code,name in _OPTIONS.items()}
CONTRACTS.update({"CNFUT_"+k+month:("CNFUT",name+"指数期货"+month)
                  for month in ("2701","2703") for k,(name,_) in _FUTURES.items()})


@lru_cache(1)
def _saved():
    return json.loads(gzip.decompress(_PATH.read_bytes())) if _PATH.is_file() else {}


def _read(url, encoding="utf8"):
    req = Request(url,headers={"Referer":"https://finance.sina.com.cn/", "User-Agent":"Mozilla/5.0"})
    with urlopen(req, timeout=2.5) as r:
        return r.read(1024*1024).decode(encoding)


def _parse(symbol, v):
    market, name = CONTRACTS[symbol]
    code = symbol.split("_")[1]
    def book(indices):
        return [[float(v[i]), int(v[i+1])] for i in indices if float(v[i])>0 and int(v[i+1])>0]
    if market == "CNOPT":
        if v[43]!="M":  # adjusted contracts have non-standard multipliers
            raise ValueError("非标准合约")
        stamp = v[32]
        price, prev, op, high, low = (float(v[i]) for i in (2,44,9,39,40))
        bids, asks = book(range(22,32,2)), book(range(20,10,-2))
        volume, amount, multiplier = int(v[41]), float(v[42]), 10000
        name = v[37]
        extra = dict(expiry=v[46], underlying=v[36], strike=float(v[7]), optionType=v[45])
    else:
        stamp = v[36]+" "+v[37]
        price, prev, op, high, low = (float(v[i]) for i in (3,14,0,1,2))
        bids, asks = book(range(16,26,2)), book(range(26,36,2))
        volume, multiplier = int(v[4]), _FUTURES[code[:2]][1]
        amount = None
        extra = {}
    datetime.strptime(stamp,"%Y-%m-%d %H:%M:%S")
    if price<=0 or prev<=0 or volume < 0:
        raise ValueError("缺少价格或交易量")
    return dict(symbol=symbol, market=market, code=code, name=name, source="新浪财经",
                asof=stamp, simulated=False, snapshot=False, volume=volume, amount=amount,
                price=price, prev=prev, high=high or None, low=low or None, open=op or None,
                pct=round((price/prev-1)*100,2), change=round(price-prev,4), multiplier=multiplier,
                nav=None, premium=None, cap=None, ratio=None, bids=bids, asks=asks, **extra)


def quotes(symbols, offline=False):
    tickers = {("CON_OP_" if s.startswith("CNOPT") else "nf_")+s.split("_")[1]:s
               for s in symbols if s in CONTRACTS}
    result = {}
    if tickers and not offline:
        try:
            rows = _read("https://hq.sinajs.cn/list="+",".join(tickers), "gb18030")
            for key, values in re.findall(r'var hq_str_(\w+)="([^"]*)"', rows):
                try:
                    result[tickers[key]] = _parse(tickers[key], values.split(","))
                except (KeyError, ValueError, IndexError):
                    continue
        except (OSError, ValueError):
            pass
    for s in tickers.values():
        if s not in result and s in _saved().get("quotes",{}):
            result[s] = dict(_saved()["quotes"][s], snapshot=True, source="新浪财经 · 本地快照")
    return result


def _fetch(symbol, minute):
    code = symbol.split("_")[1]
    option = symbol.startswith("CNOPT")
    bars = []
    if option:
        method = "getFiveDayLine" if minute else "getSymbolInfo"
        path = "https://stock.finance.sina.com.cn/futures/api/openapi.php/StockOptionDaylineService."
        rows = json.loads(_read(path+method+"?symbol=CON_OP_"+code))["result"]["data"]
        if minute:
            for day in rows:
                if not day:
                    continue
                for row in day:
                    p = float(row["p"])
                    if p > 0:
                        stamp = day[0]["d"] + " " + row["i"][:5]
                        bars.append(dict(time=stamp, open=None, high=None, low=None, close=p,
                                         volume=int(row["v"]), amount=None))
            return bars
    else:
        method = "getFewMinLine" if minute else "getDailyKLine"
        path = "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_K=/InnerFuturesNewService."
        raw = _read(path+method+"?symbol="+code+("&type=1" if minute else ""))
        rows = json.loads(raw.partition("=(")[2].rpartition(")")[0])
    for row in rows:
        if float(row["c"])>0:
            # Sina option daily 'v' doesn't match its published number of contracts.
            bars.append(dict(time=row["d"][:16], open=float(row["o"]), high=float(row["h"]),
                             low=float(row["l"]), close=float(row["c"]),
                             volume=None if option else int(row["v"]), amount=None))
    return bars


def history(symbol, period, offline=False):
    if symbol not in CONTRACTS:
        return []
    minute = period in ("time","5d")
    bars = []
    if not offline:
        try:
            bars = _fetch(symbol, minute)
        except (OSError, ValueError, IndexError, KeyError, TypeError):
            pass
    source = "新浪财经"
    if not bars:
        bars = _saved().get("minute" if minute else "day",{}).get(symbol, [])
        source += " · 历史快照"
    if bars and period == "time":
        bars = [b for b in bars if b["time"][:10] == bars[-1]["time"][:10]]
    if period in ("week","month"):
        bars = aggregate_daily(bars,period)
    if bars:
        bars = [dict(bars[0],source=source)] + bars[1:]
    return bars


if __name__=="__main__":
    data = {"quotes":quotes(CONTRACTS), "minute":{}, "day":{}}
    if len(data["quotes"]) != len(CONTRACTS) or any(q["snapshot"] for q in data["quotes"].values()):
        raise RuntimeError("没有取得全部有效的合约报价")
    with ThreadPoolExecutor(3) as pool:
        jobs = {(s,kind):pool.submit(_fetch,s,kind=="minute") for s in CONTRACTS for kind in ("minute","day")}
        for (s,kind),job in jobs.items():
            try:
                data[kind][s] = job.result()
            except OSError:
                data[kind][s] = _fetch(s,kind=="minute")
    _PATH.write_bytes(gzip.compress(json.dumps(data,ensure_ascii=False,separators=(",",":")).encode()))
    print("Saved", len(data["quotes"]), "contracts")
