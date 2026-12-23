"""Extended-session market data only. Never submit orders to a broker."""
from datetime import datetime, timezone, timedelta
import json
import math
import os
import re
import threading
import time
from urllib.parse import urlencode
from urllib.request import Request, HTTPRedirectHandler, build_opener

import sessions

_ticker = re.compile(r"[A-Z0-9]{1,8}(?:[.-][A-Z0-9]{1,3})?")
_lock = threading.Lock()
_tape = {}
_retry_after = {}
_counter_id = os.urandom(8).hex()


def ticker(symbol):
    return symbol[2:] if symbol.startswith("us") and _ticker.fullmatch(symbol[2:]) else ""


def _positive(value):
    return type(value) in (int,float) and math.isfinite(value) and value > 0


def _bar(stamp,price,volume,source):
    return dict(time=stamp.strftime("%Y-%m-%d %H:%M"),close=price,
                open=None,high=None,low=None,amount=None,volume=volume,source=source)


def public_minutes(symbol, read):
    """Public Yahoo pre/post prints. A zero or absent reported size is unknown."""
    name=ticker(symbol).replace(".","-")
    if not name:
        return []
    url=f"https://query1.finance.yahoo.com/v8/finance/chart/{name}?interval=1m&range=1d&includePrePost=true"
    data=json.loads(read(url,2.5))["chart"]["result"][0]
    meta=data["meta"]
    if meta.get("symbol")!=name or meta.get("currency")!="USD" or meta.get("exchangeTimezoneName")!="America/New_York":
        return []
    series=data["indicators"]["quote"][0]
    volume=series.get("volume") or []
    rows={}
    for i,(ts,price) in enumerate(zip(data["timestamp"],series["close"])):
        if not _positive(price) or not _positive(ts):
            continue
        dt=sessions.market_time("US",datetime.fromtimestamp(ts,timezone.utc))
        size=volume[i] if i<len(volume) and _positive(volume[i]) else None
        point=_bar(dt,round(price,6),size,"Yahoo Finance")
        # Some feeds append the day's last observation with seconds. Keep only
        # one record for that minute and retain the more precise timestamp.
        key=point["time"]
        if dt.second:
            point["time"]=dt.strftime("%Y-%m-%d %H:%M:%S")
        rows[key]=point
    return list(rows.values())


def enabled():
    return bool(os.getenv("TIDE_ALPACA_DATA_ID") and os.getenv("TIDE_ALPACA_DATA_SECRET"))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def _data(resource,feed,**params):
    if not enabled() or time.monotonic() < _retry_after.get(feed,0):
        return {}
    request=Request("https://data.alpaca.markets/v2/stocks/"+resource+"?"+urlencode(dict(feed=feed,**params)),
                    headers={"APCA-API-KEY-ID":os.environ["TIDE_ALPACA_DATA_ID"],
                             "APCA-API-SECRET-KEY":os.environ["TIDE_ALPACA_DATA_SECRET"]})
    try:
        with build_opener(_NoRedirect).open(request,timeout=2.5) as response:
            return json.loads(response.read(2_000_000))
    except (OSError,ValueError):
        _retry_after[feed]=time.monotonic()+120
        return {}


def _feed(phase):
    return "boats" if phase=="overnight" else "sip"


def _time(stamp):
    t=datetime.fromisoformat(stamp)
    if t.tzinfo is None:
        raise ValueError("缺少交易所时区")
    return t


def history(symbol,session):
    name=ticker(symbol)
    if not name or not enabled() or not session.get("lastSession"):
        return []
    day=datetime.fromisoformat(session["lastSession"]).date()
    origin=datetime.combine(day,datetime.min.time())-timedelta(hours=4)
    # Bind the offset separately for each date, including US summer time.
    from freshness import eastern
    rows=[]
    for phase,start,end in [("overnight",0,480),("day",480,1440)]:
        a=eastern(origin+timedelta(minutes=start))
        b=min(eastern(origin+timedelta(minutes=end)),datetime.now(timezone.utc))
        if a>=b:
            continue
        feed=_feed(phase)
        payload=_data("bars",feed,symbols=name,timeframe="1Min",limit=2000,
                      start=a.isoformat(),end=b.isoformat())
        entries=(payload.get("bars") or {}).get(name,[])
        for item in entries:
            t=_time(item["t"])
            if a<=t<b and _positive(item.get("c")) and _positive(item.get("v")):
                rows.append(_bar(sessions.market_time("US",t),item["c"],item["v"],"Alpaca "+feed.upper()))
    return rows


def latest(symbols, session):
    """Only distinct, timestamped, reported trade sizes count. No synthetic volume."""
    if not enabled() or session["phase"] not in ("overnight","pre","post"):
        return {}
    names={ticker(s):s for s in symbols if ticker(s)}
    if not names:
        return {}
    feed=_feed(session["phase"])
    trades=_data("trades/latest",feed,symbols=",".join(names)).get("trades") or {}
    result={}
    for name,trade in trades.items():
        if name not in names or not _positive(trade.get("p")) or type(trade.get("s")) is not int or trade["s"]<=0:
            continue
        try:
            t=_time(trade["t"])
            if t>datetime.now(timezone.utc):
                continue
            snapshot=sessions.us_stock_session(t)
        except (ValueError,TypeError,KeyError,OverflowError):
            continue
        if (snapshot["date"],snapshot["phase"])!=(session["date"],session["phase"]):
            continue
        scope=f'{feed}:{session["date"]}:{session["phase"]}:{_counter_id}'
        # A new process starts with a fresh baseline. This is the observed
        # trade-size sum, not the exchange's aggregate daily volume.
        with _lock:
            old,volume,old_scope=_tape.get(name,(None,0,None))
            if scope!=old_scope:
                old,volume=None,0
            if old and t<old:
                continue
            if old!=t:
                volume+=trade["s"]
            _tape[name]=t,volume,scope
        result[names[name]]=dict(price=trade["p"],volume=volume,tradeDay=session["date"],
             volumeScope=scope,extendedPrint=True,asof=snapshot["local"],epoch=t.timestamp(),
             source="Alpaca "+feed.upper()+" · 观测成交量")
    return result
