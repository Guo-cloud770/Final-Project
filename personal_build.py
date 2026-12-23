"""Windows personal build only. Store display-only market fields, never account data."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import time

import lb_auth
import lb_market
import market


QUOTE = ("asof","price","prev","change","pct","volume","amount","open","high","low")
BAR = ("time","close","volume","amount","open","high","low")
CHARTS = "usNVDA usAAPL usTSLA hk00700 hk09988 hk03690 sh600519 sz000001 sz300750".split()


def encode(quotes, minutes):
    stocks = {}
    for s,q in quotes.items():
        if q.get("symbol") != s or not q.get("lbSymbol") or not q.get("asof") or q.get("simulated"):
            continue
        rows = [dict({k:b.get(k) for k in BAR},source="长桥 · 本机个人快照")
                for b in minutes.get(s,[]) if b["time"] <= q["asof"]]
        stocks[s] = dict(quote={k:q.get(k) for k in QUOTE},minutes=rows)
    return gzip.compress(json.dumps(dict(format="tide.personal.quotes.v1",
        capturedUTC=datetime.now(timezone.utc).isoformat(),stocks=stocks),
        ensure_ascii=False,allow_nan=False,separators=(",",":")).encode())


def capture(folder):
    if os.name!="nt" or not lb_auth.connected():
        raise RuntimeError("个人快照需要本机 Windows 长桥行情授权")
    symbols = set(CHARTS)
    for group, sectors in market._SAMPLES.items():
        prefix = "" if group=="CN" else group.lower()
        symbols.update(prefix+s for codes in sectors.values() for s in codes.split())
    base = {s:dict(symbol=s,market=market._group(s),asof="") for s in sorted(symbols)
            if s in market.catalog(market._group(s))}
    with ThreadPoolExecutor(2) as pool:
        minutes = dict(zip(CHARTS, pool.map(lb_market.minutes,CHARTS)))
    quotes = {}
    for group in ("CN","HK","US"):
        symbols = [s for s in base if base[s]["market"]==group]
        for attempt in range(2):
            if not lb_auth.connected():
                time.sleep(11)
            values = lb_market.fetch(symbols,base)
            if values:
                quotes.update(values)
                break
    for symbol in CHARTS:
        if not minutes[symbol] and symbol in quotes:
            minutes[symbol] = lb_market.minutes(symbol)
    if not quotes:
        raise RuntimeError("未获取到本机长桥行情，已取消个人版构建")
    raw = encode(quotes,minutes)
    output = Path(folder)/"personal-prices.bin"
    output.write_bytes(lb_auth._protect(raw))
    if lb_auth._protect(output.read_bytes(),True)!=raw:
        raise RuntimeError("个人快照校验失败")
    print("已加密个人快照",len(quotes),"只证券，含",
          sum(bool(minutes.get(s)) for s in quotes),"张分时图")
    return output
