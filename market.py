"""Public market data and exchange-listed contracts. Public unlicensed feeds can be delayed.

The local directories are a last-known snapshot. Never invent a tradable stock
price when a symbol has no public quote.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import gzip
import json
import math
import os
from pathlib import Path
import re
import struct
import threading
import time
from urllib.request import Request, urlopen

import cn_derivatives
import close_samples
import freshness
import intraday
import lb_auth
import lb_market
import quote_providers
import moves
import sessions
import us_derivatives
import us_hours

DATA = Path(__file__).resolve().parent / "data"
CLOSE_DIR = None
OFFLINE = os.environ.get("PAPER_OFFLINE") == "1"
CST = timezone(timedelta(hours=8))
_POOL = ThreadPoolExecutor(10, thread_name_prefix="quotes")
# Long-running history, breadth and indicator requests must not queue ahead
# of a foreground price refresh.
_PRICE_POOL = ThreadPoolExecutor(6, thread_name_prefix="prices")
# A full market takes 9–19 batches. Bound concurrency across all tabs and
# keep slow batches away from the interactive quote and history queues.
_BREADTH_POOL = ThreadPoolExecutor(3, thread_name_prefix="breadth")
_lock = threading.RLock()
_cache = {}
_busy = {}


@lru_cache(3)
def catalog(group):
    path = DATA / (group + ".json.gz")
    if not path.is_file():
        return {}
    rows = json.loads(gzip.decompress(path.read_bytes()))
    if group == "HK":
        rows = {s:r for s,r in rows.items() if not s.startswith("hk8")}
    return rows


def _read(url, timeout=2.6, encoding="utf8"):
    if OFFLINE:
        raise OSError("offline")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"}
    if "gtimg.cn" in url:
        headers["Referer"] = "https://gu.qq.com/"
    with urlopen(Request(url, headers=headers), timeout=timeout) as response:
        return response.read(6 * 1024**2).decode(encoding, errors="replace")


def _number(text):
    try:
        value = float(text)
        if math.isfinite(value):
            return value
    except (ValueError, TypeError):
        pass
    return 0


CN_INDEX = ("sh000001", "sz399001", "sz399006")
HK_INDEX = ("idxHSI", "idxHSTECH", "idxHSCEI")
US_INDEX = ("idxDJI", "idxIXIC", "idxSPX")
INDEX = {
    "sh000001": ("上证指数", "sh000001"), "sz399001": ("深证成指", "sz399001"),
    "sz399006": ("创业板指", "sz399006"), "sh000300": ("沪深300", "sh000300"),
    "idxHSI": ("恒生指数", "hkHSI"), "idxHSTECH": ("恒生科技", "hkHSTECH"),
    "idxHSCEI": ("恒生国企", "hkHSCEI"),
    "idxDJI": ("道琼斯", "us.DJI"), "idxIXIC": ("纳斯达克", "us.IXIC"),
    "idxSPX": ("标普500", "us.INX"),
    "idxN225": ("日经225", "N225"), "idxFTSE": ("富时100", "FTSE"),
    "idxDAX": ("德国DAX", "GDAXI"), "idxCAC": ("法国CAC40", "FCHI"),
    "idxKS11": ("韩国综合", "KS11"), "idxAXJO": ("澳洲ASX200", "AXJO"),
    "idxBSESN": ("印度孟买", "BSESN"), "idxGSPTSE": ("加拿大多伦多", "GSPTSE"),
}
WORLD = {s for s, (_, code) in INDEX.items() if code[0].isupper()}


def _group(symbol):
    if symbol in INDEX:
        return "INDEX"
    return {"sh": "CN", "sz": "CN", "bj": "CN", "hk": "HK", "us": "US"}.get(symbol[:2])


def refresh_ms(q):
    """Suggested foreground polling interval, independent of the quote's age."""
    venue = freshness.venue_for(q)
    if venue not in ("CN", "US"):
        return None
    if (q.get("session") or {}).get("state") != "open":
        return 30000
    return 1000 if venue == "US" else 2000


def _poll_intervals(symbols):
    """Use the current exchange clock, even if a source is returning old prints."""
    clocks, intervals = {}, {}
    for symbol in symbols:
        q = dict(symbol=symbol, market=_group(symbol))
        venue = freshness.venue_for(q)
        if venue not in ("CN", "US"):
            continue
        clock = "extended" if q["market"] == "US" else venue
        if clock not in clocks:
            clocks[clock] = sessions.us_stock_session() if clock == "extended" else sessions.status(venue)
        q["session"] = clocks[clock]
        # Leave room for browser timer jitter. Use the request start, so
        # transport latency does not cause every other tick to hit the cache.
        intervals[symbol] = refresh_ms(q) / 1000 - .15
    return intervals


def _volume_unit(ticker):
    # Tencent's STAR Market cumulative volume and OHLC series use shares.
    # Other mainland stock series use lots. Mainland depth and trades use lots
    # for both boards, irrespective of the quote unit.
    if ticker.startswith(("sh688","sh689")):
        return 1
    return 100 if ticker.startswith(("sh","sz","bj")) else 1


def _basic(symbol, name, market, price, prev, volume, amount, opening, high, low,
           cap, asof, ratio, source, simulated=False):
    change = round(price-prev, 5) if price and prev else None
    pct = round(100*change/prev, 2) if change is not None else None
    code = symbol[3:] if symbol.startswith("idx") else symbol[2:]
    return dict(symbol=symbol, code=code, name=name, market=market, price=price, prev=prev,
                change=change, pct=pct, high=high, low=low, open=opening, volume=volume,
                amount=amount, cap=cap, nav=None, premium=None, ratio=ratio, source=source,
                asof=asof, simulated=simulated)


def fetch_quotes(symbols, timeout=2.6):
    """Batch quote parser. Callers must supply validated symbol identifiers."""
    tickers = {INDEX[s][1] if s in INDEX else s: s for s in symbols if s not in WORLD}
    if not tickers:
        return {}
    raw = _read("https://qt.gtimg.cn/q=" + ",".join(tickers), timeout, "gb18030")
    result = {}
    for line in raw.splitlines():
        ticker, _, payload = line.partition("=")
        key = ticker.strip().removeprefix("v_")
        values = payload.strip('";\r ').split("~")
        if key not in tickers or len(values) < 46:
            continue
        symbol = tickers[key]
        group = _group(symbol)
        price = _number(values[3])
        prev = _number(values[4])
        if price <= 0 or prev <= 0:
            continue
        cn = key.startswith(("sh", "sz", "bj"))
        scale = _volume_unit(key)
        date = re.sub(r"\D", "", values[30])
        try:
            stamp = datetime.strptime(date, "%Y%m%d%H%M%S").isoformat(" ")
        except ValueError:
            continue
        volume = round(scale * _number(values[6]))
        amount = round((10000 if cn else 1) * _number(values[37]), 2) if values[37] else None
        if cn and "/" in values[35]:
            amount = _number(values[35].split("/")[-1]) or amount
        cap = round(_number(values[45]) * 1e8) or None
        ratio = (_number(values[49]) or None) if cn and len(values) > 49 else None
        name = INDEX[symbol][0] if group == "INDEX" else values[1]
        if group == "INDEX" and not cn:
            if key.startswith("hk"):
                # Hang Seng feed reports market turnover in HK$10,000, not shares.
                volume, amount = None, round(10000*_number(values[37]))
            else:
                amount = None
        q = _basic(symbol, name, group, price, prev, volume, amount, _number(values[5]),
                   _number(values[33]), _number(values[34]), cap, stamp, ratio, "腾讯证券")
        q["ticker"] = "us" + values[2] if key.startswith("us") else key
        if cn and group != "INDEX":
            if len(values) > 78 and values[61] == "ETF" and _number(values[78]) > 0:
                q["nav"] = _number(values[78])
                q["premium"] = round((price/q["nav"]-1)*100,2)
            for field, start in (("bids", 9), ("asks", 19)):
                q[field] = [[float(values[i]), round(100 * float(values[i+1]))]
                            for i in range(start, start+10, 2)
                            if _number(values[i]) > 0 and _number(values[i+1]) > 0]
        result[symbol] = q
    return result


_PROVIDERS = (cn_derivatives, us_derivatives)
_CONTRACTS = {s:entry for module in _PROVIDERS for s,entry in module.CONTRACTS.items()}

_START = {
    "CN": "sh600519 sz300750 sz000001 sh601318 sz002594 sh600036 sz000858 sh601899 sh688981 sz000333",
    "US": "usAAPL usNVDA usTSLA usMSFT usAMZN usGOOGL usMETA usAMD usAVGO usBRK.B",
    "HK": "hk00700 hk09988 hk03690 hk01810 hk01211 hk09618 hk09888 hk09999 hk02318 hk00941",
}
_ALIASES = {
    "sh600519": "贵州茅台", "usGOOGL": "谷歌-A", "usGOOG": "谷歌-C", "usAAPL": "苹果",
    "usNVDA": "英伟达", "usTSLA": "特斯拉", "usMSFT": "微软",
}


def _provider(symbol):
    return next((module for module in _PROVIDERS if symbol in module.CONTRACTS), None)

@lru_cache(1)
def _personal():
    """Only the separate Windows personal build contains this DPAPI cache."""
    path = DATA / "personal-prices.bin"
    if os.name == "nt" and path.is_file():
        try:
            obj = json.loads(gzip.decompress(lb_auth._protect(path.read_bytes(), True)))
            if obj.get("format") == "tide.personal.quotes.v1" and isinstance(obj.get("stocks"),dict):
                return obj["stocks"]
        except (OSError,ValueError,EOFError,TypeError,AttributeError):
            pass
    return {}


def _snapshot(symbol):
    if symbol in _CONTRACTS:
        return _provider(symbol).quotes([symbol],offline=True).get(symbol)
    group = _group(symbol)
    if group == "INDEX":
        return _extras().get("indices", {}).get(symbol)
    if group:
        row = catalog(group).get(symbol)
        if row:
            q = _basic(symbol, _ALIASES.get(symbol, row[0]), group, *row[4:14], "腾讯证券 · 本地快照")
            if len(row) > 14 and row[14]:
                q["nav"] = row[14]
                q["premium"] = round((q["price"]/q["nav"]-1)*100,2)
            saved = _personal().get(symbol)
            if saved and saved["quote"]["asof"] > q["asof"]:
                q.update(saved["quote"],source="长桥 · 本机个人快照",nav=None,premium=None,
                         ratio=None,cap=None,asks=[],bids=[])
            q["snapshot"] = True
            return q


def _put(key, value, ttl):
    with _lock:
        _cache[key] = (time.monotonic() + ttl, value)
        if len(_cache) > 5000:
            for old in list(_cache)[:500]:
                del _cache[old]


def _get(key, allow_old=False):
    with _lock:
        item = _cache.get(key)
    if item and (allow_old or item[0] > time.monotonic()):
        return item[1]


def _schedule(key, loader, ttl):
    """Coalesce concurrent reads. Keep last valid data during an outage."""
    def work():
        try:
            result = loader()
            if result:
                _put(key, result, ttl(result) if callable(ttl) else ttl)
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
            pass
        finally:
            with _lock:
                _busy.pop(key, None)
    with _lock:
        if OFFLINE or _get(key) is not None:
            return None
        if key not in _busy:
            _busy[key] = _POOL.submit(work)
        return _busy[key]


def _price_jobs(prefix, symbols, loader, ttl, intervals):
    """Batch only due symbols and join overlapping requests, including normal reads."""
    if OFFLINE or not symbols:
        return set()
    due, jobs = [], set()

    def work():
        started = time.monotonic()
        try:
            loader(due)
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            if getattr(exc, "code", None) == 429:
                _put(("backoff", *prefix), True, 30)
        finally:
            with _lock:
                # Track failed attempts, too. The request clock is separate
                # from the price TTL: a miss never renews an old observation.
                default_due = time.monotonic() + ttl
                for s in due:
                    # An ordinary authorized refresh occasionally replaces the
                    # fast tick. It must not inherit a three-second cache hit.
                    next_due = min(default_due, started + intervals[s]) if s in intervals else default_due
                    _put(("poll", *prefix, s), (started, next_due), 30)
                    _busy.pop((*prefix, s), None)

    with _lock:
        if _get(("backoff", *prefix)):
            return jobs
        now = time.monotonic()
        for s in symbols:
            key = (*prefix, s)
            if key in _busy:
                jobs.add(_busy[key])
                continue
            last = _get(("poll", *key))
            if last:
                due_at = last[0] + intervals[s] if s in intervals else last[1]
                if now < due_at:
                    continue
            elif prefix == ("quote",) and s not in intervals and _get(key):
                continue
            due.append(s)
        if due:
            job = _PRICE_POOL.submit(work)
            for s in due:
                _busy[(*prefix, s)] = job
            jobs.add(job)
    return jobs


@lru_cache(1)
def _extras():
    f = DATA / "indices.json.gz"
    return json.loads(gzip.decompress(f.read_bytes())) if f.is_file() else {}


def _quote_batch(keys, ttl=3):
    batch = fetch_quotes(keys)
    for symbol, item in batch.items():
        row = catalog(item["market"]).get(symbol) if item["market"] != "INDEX" else None
        if row:
            item["name"] = _ALIASES.get(symbol, row[0])
        key = ("quote", symbol)
        with _lock:
            previous = _get(key, True)
            if previous and previous["asof"] > item["asof"] and _quote_rank(previous, time.time()):
                continue
            _put(key, item, ttl)


def _extended_batch(prefix, symbols, session):
    for symbol, point in us_hours.latest(symbols, session).items():
        _put((*prefix, symbol), point, 4)


def _grants():
    if OFFLINE:
        return {}
    grants = quote_providers.active()
    if lb_auth.connected():
        grants["longbridge"] = lb_auth.generation()
    return grants


def _licensed_batch(provider, revision, symbols):
    # Construct identity fields independently of the public price. A failed
    # public request must not stop a working personal feed from pricing a stock.
    base = {}
    for s in symbols:
        venue = _group(s)
        name = _ALIASES.get(s) or catalog(venue)[s][0]
        base[s] = dict(symbol=s, code=s[2:], market=venue, name=name, asof="", cap=None)
    if provider == "longbridge":
        quotes = lb_market.fetch(list(symbols), base)
    else:
        rows = quote_providers.fetch(provider, revision, symbols)
        quotes = {}
        for s, row in rows.items():
            if s not in base:
                continue
            stamp = row["asof"]
            source = "本机 QMT · XtData" if provider == "qmt" else quote_providers.PROFILES[provider]["name"]
            q = _basic(s, base[s]["name"], "CN", row["price"], row.get("prev"),
                       row.get("volume"), row.get("amount"), row.get("open"), row.get("high"),
                       row.get("low"), None, stamp, None, source)
            q.update(personalFeed=provider, epoch=row["epoch"], tradeDay=stamp[:10], phase="regular", snapshot=False,
                     volumeScope=f'{provider}:{stamp[:10]}:regular', asks=[], bids=[])
            quotes[s] = q
    if _grants().get(provider) != revision:
        return False
    with _lock:
        for s in symbols:
            q = quotes.get(s)
            if not q or q.get("symbol") != s or q.get("market") != base[s]["market"]:
                continue
            key = ("personal", provider, revision, s)
            old = _get(key)
            if not old or q["asof"] >= old["asof"]:
                # RAM only. A slightly slow response can join the next refresh.
                _put(key, q, 15)
    return True


def _start_personal(keys, intervals, deadline):
    names = sorted(s for s in keys if _group(s) in ("CN","HK","US"))
    if not names or OFFLINE:
        return None
    grants, jobs, batches = _grants(), [], []
    upfront = time.monotonic() + 3.1
    for provider, rev in grants.items():
        eligible = [s for s in names if (lb_market._instrument(s) if provider == "longbridge"
                                         else quote_providers.supported(s))]
        size = 1 if provider == "sina" else 100
        for start in range(0, len(eligible), size):
            batch = (provider, rev, tuple(eligible[start:start+size]))
            batches.append(batch)
            if provider == "longbridge":
                jobs.extend(_price_jobs(("personal", provider, rev), batch[2],
                            lambda due, r=rev: _licensed_batch("longbridge", r, due), 2, intervals))
            elif deadline is None:
                # Fast reads may use existing grants' valid results, but never
                # spend a Sina query, consume iFinD quota or spawn a QMT worker.
                job = _schedule(("personal-batch", *batch), lambda b=batch: _licensed_batch(*b), 2)
                if job:
                    jobs.append(job)
    return (deadline or upfront, jobs, batches) if batches else None


def _quote_rank(q, now):
    """Compare market times, never completion times. Keep a fuller quote on ties."""
    try:
        if q.get("simulated") or type(q["price"]) not in (int, float) or not 0 < q["price"] < math.inf:
            return None
        wall = datetime.strptime(q["asof"], "%Y-%m-%d %H:%M:%S")
        local = freshness.eastern(wall) if freshness.venue_for(q) == "US" else wall.replace(tzinfo=CST)
        stamp = local.timestamp()
        if stamp > now or (q.get("epoch") is not None and int(q["epoch"]) != stamp):
            return None
        return stamp, not q.get("snapshot"), q.get("volume") is not None, q.get("prev") is not None
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        return None


def _select_personal(result, pending):
    if not pending:
        return
    deadline, jobs, batches = pending
    if jobs:
        wait(jobs, timeout=max(0, deadline - time.monotonic()))
    current = _grants()
    now = time.time()
    for provider, rev, symbols in batches:
        if current.get(provider) != rev:
            continue
        for s in symbols:
            candidate = _get(("personal", provider, rev, s))
            if not candidate:
                continue
            previous = result.get(s) or {}
            rank = _quote_rank(candidate, now)
            if rank and rank > (_quote_rank(previous, now) or ()):
                # Only carry over the public history identifier, never a
                # different feed's trade size, timestamp, order book or NAV.
                result[s] = dict(candidate)
                if previous.get("ticker") or candidate.get("market") != "US":
                    result[s]["ticker"] = previous.get("ticker") or s


def quotes(symbols, *, fast=False):
    """Get validated prices. Foreground polls share a single bounded wait across feeds."""
    keys = [s for s in dict.fromkeys(symbols) if s in INDEX or s in _CONTRACTS or
            (_group(s) and s in catalog(_group(s)))]
    deadline = time.monotonic() + .75 if fast else None
    intervals = _poll_intervals(keys) if fast and not OFFLINE else {}

    def budget(seconds):
        return max(0, deadline - time.monotonic()) if fast else seconds

    pending = _start_personal(keys, intervals, deadline)
    public = [s for s in keys if s not in _CONTRACTS and s not in WORLD]
    jobs = _price_jobs(("quote",), public, _quote_batch, 3, intervals)
    us = [s for s in public if _group(s) == "US"]
    extended = None
    if us and not OFFLINE and us_hours.enabled():
        session = sessions.us_stock_session()
        if session["phase"] in ("pre", "post", "overnight"):
            extended = ("extended", session["date"], session["phase"])
            jobs.update(_price_jobs(extended, us,
                        lambda due: _extended_batch(extended, due, session), 4, intervals))
    contract_jobs = []
    for provider in _PROVIDERS:
        required = [s for s in keys if s in provider.CONTRACTS and not _get(("quote",s))]
        if required and not OFFLINE:
            def load(provider=provider, required=required):
                complete = True
                for s, q in provider.quotes(required, offline=False).items():
                    if q.get("snapshot"):
                        # The provider's bundled fallback must not block a
                        # late network result from the same in-flight fetch.
                        complete = False
                        continue
                    _put(("quote",s),q,3)
                return complete
            job = _schedule(("derivatives",tuple(required)),load,3)
            if job:
                contract_jobs.append(job)
    futures = [_schedule(("quote", s), lambda s=s: _world_index(s), 60) for s in keys if s in WORLD]
    if jobs:
        wait(jobs, timeout=budget(3.1))
    if contract_jobs:
        wait(contract_jobs, timeout=budget(3.2))
    if futures:
        wait([f for f in futures if f], timeout=budget(2 if len(keys) == 1 else .12))
    result = {}
    for s in keys:
        q = _get(("quote", s))
        if not q:
            old = _get(("quote", s), True)
            q = dict(old, snapshot=True, source=old["source"]+" · 缓存") if old else (
                _snapshot(s) if OFFLINE else None)
        if q and q.get("price"):
            result[s] = q
    if extended:
        for s in us:
            point, base = _get((*extended, s)), result.get(s)
            if not point or not base or point["asof"] <= base["asof"]:
                continue
            ref = base["price"]
            if session["phase"] == "post" and base["asof"][:10] != session["date"]:
                ref = None
            delta = point["price"] - ref if ref else None
            result[s] = dict(base, **point, snapshot=False, prev=ref, change=delta,
                             pct=delta/ref*100 if ref else None, amount=None, ratio=None,
                             open=None, high=None, low=None, asks=[], bids=[])
    _select_personal(result, pending)
    return result


@lru_cache(1)
def _search_rows():
    rows = []
    for symbol, (group, name) in _CONTRACTS.items():
        code = symbol.split("_",1)[-1].replace("_","")
        aliases = " ".join(us_derivatives.FUTURE_ALIASES.get(symbol, ()))
        rows.append((symbol, group, code+"=F" if group=="USFUT" else code, name.upper(), aliases))
    for group in _START:
        for symbol, (name, en, initials, *_) in catalog(group).items():
            if symbol == "sh600519":
                initials = "gzmt"
            rows.append((symbol, group, symbol[2:], _ALIASES.get(symbol, name).upper(),
                         (initials + " " + en).upper()))
    for symbol, (name, _) in INDEX.items():
        rows.append((symbol, "INDEX", symbol[3:] if symbol.startswith("idx") else symbol[2:], name, ""))
    return rows


def search(q, market=""):
    needle = q.strip().upper()[:60]
    if re.fullmatch(r"(?:HK)?8[0-9]{4}",needle) and "hk0"+needle[-4:] in catalog("HK"):
        needle = "0"+needle[-4:]
    if not needle:
        if market in _START:
            keys = _START[market].split()
        elif market == "INDEX":
            keys = list(INDEX)
        elif market:
            keys = [s for s, (m, _) in _CONTRACTS.items() if m == market]
        else:
            keys = [s for items in _START.values() for s in items.split()[:4]]
    else:
        found = []
        compact = "".join(needle.split())
        popular = [s for items in _START.values() for s in items.split()]
        for symbol, group, code, name, en in _search_rows():
            if market and group != market:
                continue
            if group=="USFUT" and compact in us_derivatives.FUTURE_ALIASES.get(symbol, ()):
                rank = -2
            elif symbol=="USFUT_MBT" and compact in ("BTC","BITCOIN","比特币","比特币期货","BTC期货"):
                rank = -1
            elif needle in (symbol.upper(), code, name):
                rank = 0
            elif code.startswith(needle) or name.startswith(needle) or en.startswith(needle):
                rank = 1
            elif needle in name or needle in code or needle in symbol.upper():
                rank = 2
            elif needle in en:
                rank = 3
            else:
                continue
            found.append((rank, symbol not in popular, group == "INDEX", len(code), symbol))
        keys = [x[-1] for x in sorted(found)[:24]]
    found = quotes(keys)
    return [item for s in keys if (item := found.get(s) or _listing(s))]


def _listing(symbol):
    """Keep catalog entries searchable during outages without showing a packaged price."""
    if OFFLINE:
        return _snapshot(symbol)
    if symbol in _CONTRACTS:
        saved = _snapshot(symbol) or {}
        fields = ("market","code","name","multiplier","continuous","expiry","strike","optionType","underlying")
        identity = {k:saved[k] for k in fields if k in saved}
        group, name = _CONTRACTS[symbol]
        identity.setdefault("market",group)
        identity.setdefault("name",name)
        identity.setdefault("code",symbol)
    else:
        group = _group(symbol)
        if group == "INDEX":
            name = INDEX[symbol][0]
        elif group and (row := catalog(group).get(symbol)):
            name = _ALIASES.get(symbol,row[0])
        else:
            return None
        identity = dict(market=group,name=name,code=symbol[3:] if symbol.startswith("idx") else symbol[2:])
    return dict(identity,symbol=symbol,asof="",price=None,prev=None,pct=None,change=None,
                volume=None,amount=None,source="等待在线报价",snapshot=True,simulated=False)



def _timestamp(ts, offset, minute=False):
    tz = timezone(timedelta(seconds=offset))
    return datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d %H:%M" if minute else "%Y-%m-%d")


def _bar(label, opening, high, low, close, volume, amount=None):
    return dict(time=label, open=opening, high=high, low=low, close=close,
                volume=volume, amount=amount)


def _ths_minutes(symbol, day):
    """Public mainland share chart only. Parse the JSON payload without executing JS."""
    if not re.fullmatch(r"(?:sh6|sz[03])\d{5}", symbol):
        return []
    key = "hs_" + symbol[2:]
    raw = _read(f"https://d.10jqka.com.cn/v6/time/{key}/last.js", 1.8)
    wrapper = re.fullmatch(rf"\s*quotebridge_v6_time_{key}_last\((.*)\);?\s*",raw,re.S)
    if not wrapper:
        return []
    try:
        record = json.loads(wrapper.group(1))[key]
    except (ValueError,TypeError,KeyError):
        return []
    if record.get("date") != day.replace("-", "") or not record.get("marketType","").startswith("HS_stock_"):
        return []
    bars = []
    for row in record["data"].strip(";").split(";"):
        fields = row.split(",")
        if len(fields) != 5 or not re.fullmatch(r"[0-2]\d[0-5]\d",fields[0]):
            return []
        hhmm, price, amount, average, shares = fields
        if not ("0930" <= hhmm <= "1130" or "1300" <= hhmm <= "1500"):
            continue
        stamp = f"{day} {hhmm[:2]}:{hhmm[2:]}"
        if bars and stamp <= bars[-1]["time"]:
            return []
        if not shares.isdigit() or _number(price) <= 0:
            return []
        # These are per-minute shares and yuan, not cumulative lots.
        bar = _bar(stamp,None,None,None,float(price),int(shares),_number(amount) or None)
        if _number(average) > 0:
            bar["reportedMean"] = float(average)
        bars.append(bar)
    return bars


def _ths_chart(symbol, date):
    # Cache unsuccessful reads as well. Never retry a denied request in a loop.
    try:
        return {"bars":_ths_minutes(symbol,date)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {"bars":[]}


def _select_minutes(q, primary, other, now):
    """Compare *published* minutes, before extending the line to a live quote."""
    def coverage(series):
        usable = [r["time"] for r in series if r["time"] <= now and
                  ("09:30" <= r["time"][11:16] <= "11:30" or "13:00" <= r["time"][11:16] <= "15:00")]
        return (usable[-1] if usable else "",len(usable))
    end,count = coverage(other)
    prior,n = coverage(primary)
    if (end and end[:10] == q["asof"][:10] and end >= prior
            and (prior[:10] != end[:10] or count >= n)):
        return other, True
    return primary, False


def _yahoo(symbol, period):
    if period in ("week", "month"):
        # Yahoo's period labels may be the first day, even a holiday. Ask
        # for sufficient daily observations to build the full 640-bar view.
        end = int(time.time())
        start = end - 646 * (7 if period == "week" else 31) * 86400
        query = f"period1={start}&period2={end}&interval=1d"
    else:
        query = "range=" + {"time":"1d&interval=5m", "5d":"5d&interval=5m", "day":"5y&interval=1d"}[period]
    code = INDEX[symbol][1]
    url = "https://query1.finance.yahoo.com/v8/finance/chart/%5E" + code + "?" + query
    result = json.loads(_read(url, 9 if period in ("week","month") else 4))["chart"]["result"][0]
    meta = result["meta"]
    data = result["indicators"]["quote"][0]
    bars = []
    for i, t in enumerate(result["timestamp"]):
        o, h, l, c, v = (_number(data[field][i]) for field in ("open","high","low","close","volume"))
        if c > 0:
            stamp = _timestamp(t, meta["gmtoffset"], period in ("time","5d"))
            if o > 0 and h > 0 and l > 0:
                bars.append(_bar(stamp, round(o, 2), round(h, 2), round(l, 2), round(c, 2), v))
    if period in ("week", "month"):
        # An in-progress daily bar may also arrive as a separate last tick.
        days = {bar["time"]:bar for bar in bars}
        bars = intraday.aggregate_daily(days.values(), period)
    if period == "time" and bars:
        bars[0]["exchangeOffset"] = meta["gmtoffset"]
        regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
        if regular.get("start") and regular.get("end"):
            offset = regular.get("gmtoffset", meta["gmtoffset"])
            start, end = (_timestamp(regular[k], offset, True) for k in ("start", "end"))
            if start[:10] == end[:10] == bars[0]["time"][:10] and start < end:
                first, last = (int(t[11:13])*60 + int(t[14:16]) for t in (start,end))
                hours = [(first,last)]
                if symbol == "idxN225" and first < 690 and last > 750:
                    hours = [(first,690),(750,last)]
                bars[0].update(regularHours=hours, exchangeOffset=offset)
    return meta, bars[-640:]


def _world_index(symbol):
    meta, bars = _yahoo(symbol, "time")
    stamp = datetime.fromtimestamp(meta["regularMarketTime"],timezone(timedelta(seconds=meta["gmtoffset"])))
    q = _basic(symbol, INDEX[symbol][0], "INDEX", meta["regularMarketPrice"], meta["previousClose"],
               meta.get("regularMarketVolume", 0), None, bars[0]["open"], meta["regularMarketDayHigh"],
               meta["regularMarketDayLow"], None, stamp.isoformat(" ")[:19],
               None, "Yahoo Finance")
    _put(("bars", symbol, "time"), bars, 120)
    q["epoch"] = meta["regularMarketTime"]
    q["spark"], q["sparkPositions"] = _spark_samples(q, bars)
    return q


def _tencent_bars(q, period):
    base = "https://web.ifzq.gtimg.cn/appstock/app/"
    ticker = q["ticker"]
    if not re.fullmatch(r"[A-Za-z0-9.]+", ticker):
        raise ValueError("未知行情代码")
    scale = _volume_unit(ticker)
    bars = []
    if period in ("time", "5d"):
        path = ("dayus" if ticker.startswith("us") else "day") + "/query?code=" + ticker
        days = json.loads(_read(base + path))["data"][ticker]["data"]
        for day in sorted(days, key=lambda x:x["date"]):
            prior_vol = prior_amt = 0
            date = datetime.strptime(day["date"], "%Y%m%d").date()
            for item in day["data"]:
                parts = item.split()
                clock, price, cumulative = parts[0], float(parts[1]), scale * float(parts[2])
                label = f"{date} {clock[:2]}:{clock[2:]}"
                vol = max(0, round(cumulative - prior_vol))
                amt = _number(parts[3]) if len(parts) > 3 else None
                value = round(amt-prior_amt, 2) if amt and amt > prior_amt else None
                prior_vol, prior_amt = cumulative, amt or 0
                if price > 0:
                    bars.append(_bar(label, None, None, None, price, vol, value))
        if bars and period == "time":
            bars = [b for b in bars if b["time"][:10] == bars[-1]["time"][:10]]
    else:
        prefix = ticker[:2] if ticker.startswith(("us", "hk")) else ""
        path = f"{prefix}fqkline/get?param={ticker},{period},,,640,qfq"
        data = json.loads(_read(base+path))["data"][ticker]
        for row in data.get("qfq"+period) or data[period]:
            o, c, h, l, v = map(_number, row[1:6])
            # Chinese forward adjustment occasionally pushes early historical
            # lows below zero. Keep the contiguous usable range only.
            if l <= 0 or o <= 0 or c <= 0:
                bars.clear()
            else:
                bars.append(_bar(row[0], o, h, l, c, round(scale*v)))
    return bars


def _ticks(q):
    symbol = q["symbol"]
    base = "https://stock.gtimg.cn/data/index.php?appn=detail&c=" + symbol
    def read(path):
        body = _read(base+path)
        return json.loads(body.partition("=")[2].strip().rstrip(";"))
    date, pages = read("&action=timeline")
    if str(date) != q["asof"][:10].replace("-", ""):
        return []
    page = pages.count("|")
    trades = []
    for n in range(page,max(-1, page-2),-1):
        _, rows = read("&action=data&p=" + str(n))
        for row in reversed(rows.split("|")):
            _, stamp, price, _, lots, _, side = row.split("/")
            trades.append(dict(time=stamp, price=float(price), volume=int(lots)*100,
                               side={"B":"buy","S":"sell"}.get(side)))
        if len(trades) >= 50:
            break
    return trades


def _print_window(q):
    """Return (trading date, first possible local print) for the quote's session."""
    venue, stamp = q["market"], q["asof"]
    local = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    if local.isoformat(" ") != stamp:
        return None
    day = q.get("tradeDay") or stamp[:10]
    if venue == "US":
        midnight = datetime.strptime(day, "%Y-%m-%d")
        origin = midnight - timedelta(hours=4)
        segments = sessions.us_stock_segments(midnight.date())
        for phase, block in zip(("overnight", "pre", "regular", "post"), segments):
            start = origin + timedelta(minutes=block["start"])
            if (phase == q.get("phase") and start <= local < origin + timedelta(minutes=block["end"])
                    and (phase == "regular" or q.get("extendedPrint"))):
                return day, start.isoformat(" ")
        return None
    close = sessions.equity_close(venue, local.date())
    if not close or day != stamp[:10] or q.get("phase", "regular") != "regular":
        return None
    # Never use a morning observation for an afternoon order. HK has a
    # separate closing auction, including on half-days.
    if venue == "HK" and close <= local <= close + timedelta(minutes=10):
        return day, close.isoformat(" ")
    lunch = "11:30:00" if venue == "CN" else "12:00:00"
    if "09:30:00" <= stamp[11:] <= lunch:
        return day, day + " 09:30:00"
    if "13:00:00" <= stamp[11:] and local <= close:
        return day, day + " 13:00:00"


def execution_prints(quotes):
    """Observed stock prints up to each pending symbol's quote watermark.

    Reuse detail's short-lived caches. A missing key signals that there is
    no compatible tape. These rolling windows have no unique exchange ID:
    preserve real repetitions and let the ledger enforce its volume budget.
    """
    if OFFLINE:
        return {}
    requests, jobs = {}, []
    version = None
    for symbol, q in quotes.items():
        if (not isinstance(q, dict) or not isinstance(symbol, str) or q.get("symbol") != symbol
                or q.get("snapshot") or q.get("simulated")
                or (q.get("stale") and not q.get("delayedMatch"))):
            continue
        venue, source = q.get("market"), q.get("source")
        if venue == "CN":
            if (source != "腾讯证券" or symbol in INDEX or not re.fullmatch(r"(?:sh|sz|bj)[0-9]{6}", symbol)
                    or q.get("ticker", symbol) != symbol or q.get("lbSymbol")):
                continue
        elif venue in ("HK", "US"):
            if (source not in ("长桥 OpenAPI", "长桥 OpenAPI · 观测成交量")
                    or lb_market._instrument(symbol) != (venue, q.get("lbSymbol"))):
                continue
        else:
            continue
        try:
            window = _print_window(q)
        except (TypeError, ValueError, KeyError, OverflowError):
            continue
        if not window:
            continue
        day, start = window
        if venue == "CN":
            key = ("ticks", symbol, day)
        else:
            if version is None:
                if not lb_auth.connected():
                    continue
                version = lb_auth.generation()
            key = ("lb-prints", version, symbol, day)
        requests[symbol] = key, start

    with _lock:
        # Give unserved and least recently fetched symbols priority when
        # more than four orders compete for the shared quote worker pool.
        for symbol in sorted(requests, key=lambda s: _cache.get(requests[s][0], (0,))[0]):
            key = requests[symbol][0]
            if (key not in _busy and _get(key) is None
                    and sum(k[0] in ("ticks", "lb-prints") for k in _busy) >= 4):
                continue
            if key[0] == "ticks":
                loader = lambda q=quotes[symbol]: _ticks(q)
            else:
                loader = lambda s=symbol: {"rows": lb_market.ticks(s)}
            job = _schedule(key, loader, 2)
            if job:
                jobs.append(job)
    if jobs:
        wait(jobs, timeout=1.4)
    authorized = version is not None and lb_auth.connected() and lb_auth.generation() == version
    result = {}
    for symbol, (key, start) in requests.items():
        q, rows = quotes[symbol], _get(key)
        if not rows:
            continue
        venue = q["market"]
        if venue != "CN":
            if not authorized:
                continue
            rows = rows.get("rows", [])
        prints = []
        for row in rows:
            if venue == "CN":
                stamp = key[-1] + " " + row["time"]  # _ticks checked Tencent's timeline date.
            else:
                # Ignore average-price, off-market and reference reports.
                allowed = ("", "Y", "D", "U") if venue == "HK" else ("", "I", "F", "X", "B", "T")
                if row.get("tradeType", "") not in allowed:
                    continue
                stamp = row.get("asof", "")
            price, volume = row.get("price"), row.get("volume")
            if (start <= stamp <= q["asof"] and re.fullmatch(r"\d{4}-\d\d-\d\d (?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d", stamp)
                    and type(price) in (int, float) and 0 < price < math.inf
                    and type(volume) is int and 0 < volume < 2**63):
                prints.append(dict(asof=stamp, price=price, volume=volume))
        if prints:
            result[symbol] = sorted(prints, key=lambda item: item["asof"])
    return result


def order_quotes(symbols, pending):
    """Fresh per-call copies for marking and matching, outside the ledger transaction."""
    result = {s: freshness.annotate(q) for s, q in quotes(symbols).items() if q}
    selected = {s: q for s, q in result.items() if s in pending}
    if selected:
        prints = execution_prints(selected)
        # Recheck the age after any network wait before matching.
        for symbol, q in selected.items():
            result[symbol] = freshness.annotate(q)
            if symbol in prints:
                result[symbol] = dict(result[symbol], executionPrints=prints[symbol])
    return result


def _flows(symbol, minute):
    """Five published cash-flow fields, in CNY. Cache failures as empty responses."""
    secid = ("1." if symbol.startswith("sh") else "0.") + symbol[2:]
    if minute:
        url = "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get?lmt=0&klt=1"
    else:
        url = "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get?lmt=120&klt=101"
    url += "&secid=" + secid + "&fields1=f1,f2,f3,f7&fields2=f51,f52,f53,f54,f55,f56"
    if not minute:
        url += ",f57,f58,f59,f60,f61,f62,f63"
    values = {}
    try:
        data = json.loads(_read(url,timeout=1.5)).get("data") or {}
        if data.get("code") != symbol[2:]:
            return {"values": {}}
        for raw in data.get("klines") or []:
            fields = raw.split(",")
            try:
                stamp = fields[0].strip()
                datetime.strptime(stamp,"%Y-%m-%d %H:%M" if minute else "%Y-%m-%d")
                series = [float(x) for x in fields[1:6]]
            except (ValueError,TypeError):
                continue
            if len(series)==5 and all(map(math.isfinite,series)):
                values[stamp] = series
    except (OSError,TypeError,ValueError,AttributeError):
        pass
    return {"values":values}


def _ratios(date, trades):
    """Discard both edge minutes of the bounded tape, and ignore neutral trades."""
    totals = {}
    if not trades:
        return {}
    for trade in trades:
        side = trade["side"]
        volumes = totals.setdefault(trade["time"][:5], [0,0])
        if side in ("buy","sell"):
            volumes[side == "sell"] += trade["volume"]
    first, last = min(totals), max(totals)
    return {date+" "+minute:buy/sell for minute,(buy,sell) in totals.items()
            if first < minute < last and sell > 0}


def _bars(q, period):
    if q["symbol"] in _CONTRACTS:
        return _provider(q["symbol"]).history(q["symbol"], period, offline=OFFLINE)
    if q["symbol"] in WORLD:
        return _yahoo(q["symbol"], period)[1]
    if "ticker" in q:
        return _tencent_bars(q, period)


@lru_cache(1)
def _saved_history():
    path = DATA / "history.json.gz"
    return json.loads(gzip.decompress(path.read_bytes())) if path.is_file() else {}


def _saved_bars(symbol, period):
    if symbol in _CONTRACTS:
        return _provider(symbol).history(symbol,period,offline=True)
    if period=="time" and (saved:=_personal().get(symbol)) and saved.get("minutes"):
        return saved["minutes"]
    key = "5d" if period == "time" else period
    rows = _saved_history().get(symbol+"_"+key)
    if not rows:
        return []
    if key == "5d":
        if period == "time":
            rows = [r for r in rows if r[0][:10] == rows[-1][0][:10]]
        return [_bar(t, None, None, None, c, vol, amt) for t, c, vol, amt in rows]
    last_bad = max((i for i,r in enumerate(rows) if min(r[1:5]) <= 0), default=-1)
    return [_bar(*r) for r in rows[last_bad + 1:]]


def detail(symbol, period="day"):
    if period not in ("time", "5d", "day", "week", "month"):
        raise ValueError("无效周期")
    q = quotes([symbol]).get(symbol)
    crypto_time = not OFFLINE and period=="time" and symbol in sessions.CRYPTO_FUTURES
    if crypto_time and not q:
        # A slow/malformed quote header need not hide verified minute prints.
        q = _listing(symbol)
    if not q:
        raise ValueError("暂未收到有效行情，请稍后重试")
    bars_key = ("bars", symbol, period)
    date = q["asof"][:10]
    ths_key = ("ths_minutes",symbol,date)
    us_chart = period == "time" and q["market"] == "US"
    licensed = not OFFLINE and q["market"] in ("CN","HK","US") and lb_auth.connected()
    version = lb_auth.generation() if licensed else None
    trade_day = q.get("tradeDay") or date
    lb_key = ("lb-minutes",version,symbol,trade_day)
    prints_key = ("lb-prints",version,symbol,trade_day)
    if us_chart:
        session = sessions.us_stock_session()
        public_key = ("us_minutes",symbol,session["date"])
        feed_key = ("us_feed",symbol,session["date"])
    check_ths = (period == "time" and q["market"] == "CN" and not q.get("snapshot")
                 and re.fullmatch(r"(?:sh6|sz[03])\d{5}",symbol))
    tick_key = ("ticks", symbol, date)
    minute = period in ("time","5d")
    flow_key = ("flows", symbol, minute, date)
    eligible = q["market"]=="CN" and catalog("CN")[symbol][3] and (minute or period=="day")
    benchmark = {"HK":"idxHSI","US":"idxSPX"}.get(q["market"])
    if q["market"]=="CN":
        benchmark = {"sh":"sh000001","sz":"sz399001"}.get(symbol[:2])
    futures = []
    if not q["simulated"]:
        if licensed:
            if period == "time":
                futures.append(_schedule(lb_key,lambda:{"rows":lb_market.minutes(symbol)},9))
            if q["market"] in ("HK","US"):
                futures.append(_schedule(prints_key,lambda:{"rows":lb_market.ticks(symbol)},5))
        if us_chart:
            futures.append(_schedule(public_key,lambda:us_hours.public_minutes(symbol,_read),15))
            if us_hours.enabled():
                futures.append(_schedule(feed_key,lambda:us_hours.history(symbol,session),30))
        # The chart selection should never change the session used for the analysis.
        for kind in dict.fromkeys((period,"time","day")):
            futures.append(_schedule(("bars",symbol,kind), lambda k=kind:_bars(q,k),
                                     5 if kind == "time" else 10 if kind == "5d" else 120))
        if benchmark:
            futures.extend(_price_jobs(("quote",), [benchmark], lambda due: _quote_batch(due, 8), 8, {}))
        if q["market"] == "CN":
            futures.append(_schedule(tick_key, lambda: _ticks(q), 8))
        if check_ths:
            futures.append(_schedule(ths_key, lambda: _ths_chart(symbol,date),
                                     lambda result: 20 if result["bars"] else 120))
        if eligible:
            futures.append(_schedule(flow_key, lambda: _flows(symbol, minute), 45 if minute else 120))
    wait([f for f in futures if f], timeout=2.8)
    bars = _get(bars_key)
    source, asof = q["source"], q["asof"]
    if q.get("personalFeed") or q.get("lbSymbol") or q.get("extendedPrint"):
        source = "腾讯证券"
    if not bars and not q["simulated"]:
        bars = _get(bars_key, True)
        if not bars and (OFFLINE or period!="time"):
            bars = _saved_bars(symbol, period)
        if bars:
            source = ("Yahoo Finance" if symbol in WORLD else "腾讯证券") + " · 历史快照"
            asof = bars[-1]["time"]
    if bars and bars[0].get("source"):
        source = bars[0]["source"]
        if "快照" in source:
            asof = bars[-1]["time"]
    ticks = _get(tick_key) or []
    lb_rows = []
    if licensed and lb_auth.connected() and lb_auth.generation() == version:
        lb_rows = (_get(lb_key) or {}).get("rows",[])
        ticks = (_get(prints_key) or {}).get("rows") or ticks
    flows = (_get(flow_key) or {}).get("values", {}) if eligible else {}
    ratios = _ratios(date, ticks) if eligible and minute else {}
    def observations(kind):
        return _get(("bars",symbol,kind), True) or _saved_bars(symbol,kind)
    reference = (_get(("quote",benchmark),True) or _snapshot(benchmark)) if benchmark else None
    minutes = bars if period == "time" and symbol in sessions.CRYPTO_FUTURES else observations("time")
    if check_ths:
        other = (_get(ths_key) or {}).get("bars",[])
        bars, use_ths = _select_minutes(q,bars or [],other,datetime.now(CST).strftime("%Y-%m-%d %H:%M"))
        if use_ths:
            source, minutes = "同花顺公开分时", bars
    if lb_rows and period=="time":
        if not us_chart:
            # Prefer a full, up-to-date feed. Don't fill holes by summing volumes
            # from different providers or displaying future-labelled minutes.
            now_minute = datetime.now(CST).strftime("%Y-%m-%d %H:%M")
            published = [b for b in bars or [] if b["time"] <= now_minute]
            if not published or lb_rows[-1]["time"] >= published[-1]["time"]:
                bars, source, minutes = lb_rows, "长桥 OpenAPI", lb_rows
        else:
            minutes = [b for b in lb_rows if b.get("phase")=="regular"] or minutes
    axis = None
    if period == "5d":
        bars = intraday.five_day_points(q, bars or [])
    if period == "time":
        if us_chart:
            # Trust ordinary trading minute volume over unreported extended size.
            by_minute = {}
            for batch in (_get(public_key,True) or [], bars or [], _get(feed_key,True) or [], lb_rows):
                for b in batch:
                    by_minute[b["time"][:16]]=b
            bars,axis=intraday.chart(q,list(by_minute.values()),active_day=not OFFLINE)
            providers = dict.fromkeys(b.get("source") or ("腾讯证券" if q.get("extendedPrint") else source)
                                      for b in bars if not b.get("quoteOnly"))
            if providers:
                source=" / ".join(providers)
        else:
            bars, axis = intraday.chart(q, bars or [], active_day=not OFFLINE)
        if bars and bars[0].get("quoteOnly"):
            source = q["source"]
        elif bars and bars[-1].get("quoteOnly") and source != q["source"]:
            source += " · 最新点来自" + q["source"]
        if axis and axis.get("cryptoDate"):
            # Chart timestamps are in Beijing time. Quote/analytics stay on ET.
            source = source.replace(" · 美东时间", "")
            if not bars:
                asof = ""
            if crypto_time and not q.get("price"):
                if not bars:
                    raise ValueError("正在等待比特币期货在线行情，请检查网络。恢复后会自动重试")
                # A minute close has no cumulative trade volume. Keep it read-only,
                # out of the execution cache and never borrow a packaged close.
                last = bars[-1]
                stamp = last["exchangeTime"]
                q = dict(q,price=last["close"],asof=stamp+":00" if len(stamp)==16 else stamp,
                         epoch=last.get("epoch"),source=source+" · 分钟收盘价（仅供查看）",
                         snapshot=True)
    insights = moves.stock_moves(q, minutes, observations("day"), reference)
    return dict(quote=q, bars=bars or [], asks=q.get("asks",[]), bids=q.get("bids",[]),
                ticks=ticks, flows=flows, ratios=ratios, source=source if bars else "无公开历史记录",
                moves=insights, timeAxis=axis,
                asof=bars[-1]["time"] if bars else asof,
                simulated=False, bookSimulated=False, ticksSimulated=False)


_MAJOR = {"CN": CN_INDEX, "HK": HK_INDEX, "US": US_INDEX}
_VOLUME_LABEL = {"CN": "沪深京有成交股票样本 · 沪深两市同期对比另列",
                 "HK": "港元柜台有成交股票样本", "US": "美股有成交股票样本"}
_SAMPLES = {
    "CN": {
        "白酒": "sh600519 sz000858 sz000568 sh600809", "银行": "sh600036 sh601398 sz000001 sh601288",
        "证券": "sh600030 sh601211 sz300059 sh601688", "半导体": "sh688981 sz002371 sh688012 sh603501",
        "通信": "sh600941 sz000063 sh600050 sh601728", "新能源": "sz300750 sz002594 sz300274 sh601012",
        "医药": "sh600276 sz300760 sh603259 sz000538", "家电": "sz000333 sz000651 sh600690 sz002050",
        "汽车": "sh600104 sz000625 sh601633 sh601238", "能源": "sh601857 sh600028 sh601088 sh600938",
    },
    "HK": {
        "互联网": "00700 09988 03690 09888 09618", "银行": "00005 00939 01398 03988",
        "半导体": "00981 01347 00522 01385", "新能源车": "01211 02015 09868 09866",
        "电信": "00941 00762 00728", "保险": "02318 01299 02628 02601",
        "能源": "00883 00857 00386 01088", "地产": "01109 00016 00012 00688",
        "医药": "02269 02359 01177 01093", "餐饮": "06862 09922 09987 00520",
    },
    "US": {
        "半导体": "NVDA AVGO AMD INTC QCOM MU", "软件": "MSFT ADBE ORCL CRM NOW",
        "互联网": "GOOGL META NFLX AMZN SNAP", "汽车": "TSLA GM F RIVN",
        "能源": "XOM CVX COP SLB", "金融": "JPM BAC GS C MS",
        "消费": "WMT COST KO PEP MCD", "医疗": "LLY JNJ UNH PFE ABT",
        "航空": "DAL AAL UAL LUV", "工业": "CAT DE GE HON UNP",
    },
}


def _sectors_cn():
    from concepts import flow_ranking
    return flow_ranking("thshy", _read)


def _sector_report():
    # THS provides no market timestamp here. Record only when the HTML was read.
    sectors = _sectors_cn()
    if sectors:
        return dict(sectors=sectors, sectorAsOf=None,
                    sectorFetchedAt=datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"))


def _sample_sectors(market, rows):
    sectors = []
    prefix = {"CN":"", "HK":"hk", "US":"us"}[market]
    for name, codes in _SAMPLES[market].items():
        stocks = [rows[prefix+c] for c in codes.split() if prefix+c in rows
                  and rows[prefix+c].get("pct") is not None]
        if not stocks:
            continue
        pct = sum(q["pct"] for q in stocks)/len(stocks)
        sectors.append(dict(name=name, pct=round(pct,2), flow=None, asof=max(q["asof"] for q in stocks),
                            sample=[q["symbol"] for q in stocks]))
    return sorted(sectors, key=lambda s:-s["pct"])


def _breadth(rows):
    active = [q for q in rows.values() if q.get("price") and q["volume"] and q["pct"] is not None]
    if not active:
        raise ValueError("暂无可用市场快照")
    date = Counter(q["asof"][:10] for q in active).most_common(1)[0][0]
    active = sorted((q for q in active if q["asof"].startswith(date)), key=lambda q:q["pct"])
    bins = [0]*11
    for q in active:
        pct = q["pct"]
        bucket = 0 if pct == 0 else 1+sum(abs(pct) >= cut for cut in (3,5,7,9))
        bins[5 + (bucket if pct>0 else -bucket)] += 1
    amounts = [q["amount"] for q in active if q.get("amount") is not None]
    return dict(up=sum(bins[6:]), down=sum(bins[:5]), flat=bins[5], distribution=bins,
                volume=sum(q["volume"] for q in active), amount=round(sum(amounts),2) if amounts else None,
                amountCount=len(amounts),
                gainers=[q for q in active[::-1] if q["pct"]>0][:20],
                losers=[q for q in active if q["pct"]<0][:20],
                asof=max(q["asof"] for q in active), simulated=False)


def _pack(market, rows, local):
    summary = _breadth(rows)
    summary["source"] = "腾讯证券 · " + ("本地快照" if local else "在线汇总")
    summary["sectors"] = _sample_sectors(market, rows)
    summary["sectorSource"] = "样本股等权涨跌幅 · 暂无资金流"
    summary["sectorAsOf"] = max((row["asof"] for row in summary["sectors"]), default=None)
    summary["sectorFetchedAt"] = None
    return summary


def _local_rows(market):
    return {s:_snapshot(s) for s,v in catalog(market).items() if v[3] and v[4]}


@lru_cache(3)
def _local_summary(market):
    return _pack(market, _local_rows(market), True)


def _refresh_breadth(market):
    keys = [s for s, row in catalog(market).items() if row[3]]
    batches = [keys[i:i+320] for i in range(0,len(keys),320)]
    def batch(symbols):
        if _get("breadthBackoff"):
            return {}
        try:
            return fetch_quotes(symbols)
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            if getattr(exc, "code", None) == 429:
                _put("breadthBackoff", True, 30)
            return {}
    all_quotes = {}
    # Retry an isolated missed batch once. Never publish partial totals when
    # a block of stocks is missing, nor supplement it with packaged quotes.
    for attempt in range(2):
        missing = []
        for symbols, result in zip(batches, _BREADTH_POOL.map(batch, batches)):
            if not result:
                missing.append(symbols)
            all_quotes.update(result)
        if not missing or not all_quotes or _get("breadthBackoff"):
            break
        batches = missing
    if not missing and keys and len(all_quotes) >= .96 * len(keys):
        for s, q in all_quotes.items():
            q["name"] = _ALIASES.get(s, catalog(market)[s][0])
        summary = _pack(market, all_quotes, False)
        if market in ("HK","US") and CLOSE_DIR is not None:
            summary["comparison"] = close_samples.compare(
                CLOSE_DIR, market, all_quotes, summary["asof"], lambda:_local_rows(market))
        return summary


def _current_summary(market, session):
    """A prior session must not mask the first scan after the opening bell."""
    summary = _get(("breadth",market), True)
    if not summary or summary["asof"][:10] < (session.get("lastSession") or ""):
        return None
    return summary


def _queue_breadth(market, session):
    key = ("breadth",market)
    retry = ("breadthRetry",market)
    if _get(retry) or _get("breadthBackoff"):
        return
    summary = _current_summary(market, session)
    # A closed-market cache can still have time left when trading resumes.
    if not summary:
        with _lock:
            if not _current_summary(market,session):
                _cache.pop(key, None)
    def scan():
        try:
            fresh = _refresh_breadth(market)
            if fresh and fresh["asof"][:10] >= (session.get("lastSession") or ""):
                with _lock:
                    _cache.pop(retry, None)
                return fresh
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            pass
        _put(retry, True, 6)
    # Avoid unnecessary scans once final closing prints have arrived.
    stamp = summary["asof"] if summary else ""
    last = session.get("lastSession")
    active = session["state"] in ("open","break")
    local = datetime.fromisoformat(session["local"])
    if session["state"] == "closed":
        active = local < datetime.fromisoformat(session["close"]) + timedelta(minutes=30)
    if not session["verified"]:
        active = local.weekday()<5 and 9<=local.hour<17
    incomplete = not stamp or not last
    if stamp and last and stamp[:10]==last:
        close = sessions.equity_close(market,datetime.fromisoformat(last).date())
        if close:
            incomplete = datetime.fromisoformat(stamp)<close+timedelta(minutes=8 if market=="HK" else 0)
    if active or incomplete:
        _schedule(key, scan, 45 if active else 600)


def _spark_samples(q, bars):
    bars, axis = intraday.chart(q, bars)
    if not bars or bars[-1]["time"][:10] != q["asof"][:10]:
        return [], []
    samples = [*range(0, len(bars)-1, max(1,len(bars)//100)), len(bars)-1]
    positions = [axis["offsets"][i]/axis["minutes"] for i in samples] if axis else []
    return [bars[i]["close"] for i in samples], positions


def _sparkline(q):
    return _spark_samples(q, _bars(q, "time") or [])[0]


def _live_spark(q):
    bars = _bars(q, "time")
    if bars:
        return bars[-1]["time"][:10], bars


def _cn_session_pair(symbol, clock):
    """Read two adjacent sessions at exactly the requested exchange minute."""
    url = "https://web.ifzq.gtimg.cn/appstock/app/day/query?code=" + symbol
    days = json.loads(_read(url))["data"][symbol]["data"]
    pair = []
    for day in sorted(days, key=lambda r:r["date"], reverse=True)[:2]:
        date = datetime.strptime(day["date"],"%Y%m%d").date().isoformat()
        if not day["data"]:
            return None
        hits = [row for row in day["data"] if row.startswith(clock+" ")]
        if len(hits)!=1:
            return None
        fields = hits[0].split()
        if len(fields)<4:
            return None
        try:
            shares = int(fields[2])*100
            amount = Decimal(fields[3])
        except (ValueError, InvalidOperation):
            return None
        if not amount.is_finite() or min(shares,amount)<=0:
            return None
        pair.append((date,amount,shares))
    if len(pair)==2 and pair[0][0]>pair[1][0]:
        return pair


def _cn_close_pair(symbol):
    return _cn_session_pair(symbol,"1500")


def _comparison_metrics(amount, prev_amount, shares, prev_shares):
    return dict(amount=float(amount), prevAmount=float(prev_amount),
                amountDelta=float(amount-prev_amount),
                amountPct=round(float((amount-prev_amount)*100/prev_amount),2),
                volume=shares, prevVolume=prev_shares, volumeDelta=shares-prev_shares,
                volumePct=round((shares-prev_shares)*100/prev_shares,2))


def _fetch_cn_comparison(target=None):
    """Use identical exchange dates and minutes for both turnover and quantity."""
    dates, totals, parts = None, [0,0,0,0], []
    clock = target.strftime("%H%M") if target else "1500"
    for symbol,name in (("sh000001","沪市"),("sz399001","深市")):
        pair = _cn_session_pair(symbol,clock) if target else _cn_close_pair(symbol)
        if not pair:
            return None
        (today,amount,shares),(prior,prev_amount,prev_shares) = pair
        if target and today != target.date().isoformat():
            return None
        if dates and dates!=(today,prior):
            return None
        dates = (today,prior)
        values = (amount,prev_amount,shares,prev_shares)
        totals = [a+b for a,b in zip(totals,values)]
        parts.append(dict(symbol=symbol,name=name,**_comparison_metrics(*values)))
    midnight = datetime.fromisoformat(dates[0]).replace(tzinfo=CST)
    expected = sessions.status("CN",midnight)["lastSession"]
    if expected and dates[1]!=expected:
        return None
    return dict(scope="沪深两市（上证指数＋深证成指）",source="腾讯证券 · 分时累计",
                asof=f"{dates[0]} {clock[:2]}:{clock[2:]}:00", date=dates[0], prevDate=dates[1],
                intraday=target is not None,
                parts=parts, **_comparison_metrics(*totals))


@lru_cache(1)
def _saved_comparison():
    path = DATA / "comparison.json.gz"
    return json.loads(gzip.decompress(path.read_bytes())) if path.is_file() else {}


def _cn_intraday_target(now):
    clock = now.strftime("%H:%M")
    if clock < "09:30" or clock >= "15:00":
        return None
    if sessions.status("CN",now)["state"] in ("holiday","weekend"):
        return None
    if "11:30" <= clock < "13:00":
        return now.replace(hour=11,minute=30,second=0,microsecond=0)
    return now.replace(second=0,microsecond=0)


def _intraday_report(target):
    # Remember misses too, so a disconnected provider isn't retried every poll.
    try:
        return {"comparison": _fetch_cn_comparison(target)}
    except (OSError,ValueError,KeyError,IndexError,TypeError,AttributeError):
        return {"comparison":None}


def _matching_comparison(indices, asof, now=None):
    now = now or datetime.now(CST)
    target = _cn_intraday_target(now)
    if target and (not OFFLINE or target.date().isoformat()==asof[:10]):
        # A full-day fallback would use future information or a different session.
        # The breadth snapshot and index quotes are fetched independently. They
        # must share the session, but the pair carries its own timestamp.
        if asof[:10]!=target.date().isoformat() or any(
                indices.get(s,{}).get("asof","")[:10]!=asof[:10] for s in CN_INDEX[:2]):
            return None
        previous = target - timedelta(minutes=1)
        for moment in (target,previous):
            if moment!=target and (now-moment).total_seconds()>60:
                continue
            report = _get(("cnIntraday",moment), True)
            current = report and report["comparison"]
            if (current and current.get("intraday") and current["date"]==asof[:10]
                    and current["asof"]==moment.strftime("%Y-%m-%d %H:%M:00")):
                return current
        return None
    current = _get("cnComparison", True)
    if not current and OFFLINE:
        current = _saved_comparison().get("comparison")
    if current and current.get("intraday"):
        return None
    if not current or asof[:10]!=current["date"] or asof<current["asof"]:
        return None
    for symbol in CN_INDEX[:2]:
        stamp = indices.get(symbol,{}).get("asof","")
        if stamp[:10]!=current["date"] or stamp<current["asof"]:
            return None
    return current


def _index_snapshot():
    keys = [s for s in INDEX if s not in WORLD]
    jobs = _price_jobs(("quote",), keys, lambda due: _quote_batch(due, 8), 8, {})
    if jobs:
        wait(jobs, timeout=3.1)
    indices = {s:q for s in keys if (q := _get(("quote",s)))}
    for s, q in indices.items():
        _schedule(("spark",s), lambda q=q: _live_spark(q), 15)
    return indices


def _enqueue(market, session):
    if OFFLINE:
        return
    _schedule("indices", _index_snapshot, 8)
    _queue_breadth(market,session)
    if market == "CN":
        _schedule("sectors", _sector_report, 45)
        now = datetime.now(CST)
        target = _cn_intraday_target(now)
        if target:
            _schedule(("cnIntraday",target), lambda:_intraday_report(target),
                      lambda result: 30 if result["comparison"] else 6)
        else:
            _schedule("cnComparison", _fetch_cn_comparison, 600)
    indices = _get("indices",True) or {}
    for s in _MAJOR[market]:
        if s in indices:
            _schedule(("spark",s), lambda s=s:_live_spark(indices[s]), 15)
    for s in WORLD:
        _schedule(("quote",s), lambda s=s:_world_index(s), 300)


def _with_spark(q):
    s = q["symbol"]
    spark = q.get("spark")
    positions = q.get("sparkPositions") or []
    date = q["asof"][:10]
    cached = _get(("spark", s), True)
    if cached and cached[0] == date:
        spark, positions = _spark_samples(q, cached[1])
    elif s in INDEX and s not in WORLD:
        bars = _saved_bars(s,"time") if q.get("snapshot") else []
        spark, positions = _spark_samples(q, bars)
    if OFFLINE and not spark and (s in INDEX or q.get("snapshot")):
        prior = _snapshot(s)
        if prior and prior["asof"][:10] == date and prior["asof"] <= q["asof"]:
            spark = _extras().get("sparks",{}).get(s)
    return dict(q, spark=spark or [], sparkPositions=positions)


def overview(market="CN"):
    if market not in _MAJOR:
        raise ValueError("不支持的市场")
    session = sessions.status(market)
    _enqueue(market, session)
    summary = _local_summary(market) if OFFLINE else _current_summary(market, session)
    status, message = ("offline" if OFFLINE else "ready"), ""
    if not summary:
        failed = _get(("breadthRetry",market),True) or _get("breadthBackoff")
        status = "retry" if failed else "loading"
        message = "暂未收到完整市场行情，正在自动重试" if failed else "正在联网获取市场行情"
        summary = dict(asof="", source="腾讯证券", up=None, down=None, flat=None,
                       amount=None, volume=None, amountCount=None, distribution=[],
                       gainers=[], losers=[], sectors=[], sectorAsOf=None, sectorFetchedAt=None,
                       sectorSource="", simulated=False)
    base = _extras().get("indices", {}) if OFFLINE else {}
    live = _get("indices", True) or {}
    indices = {}
    for s in INDEX:
        q = _get(("quote",s), True) or live.get(s) or base.get(s)
        if q and not OFFLINE:
            if q.get("snapshot"):
                continue
            if s in _MAJOR[market] and q["asof"][:10] < (session.get("lastSession") or ""):
                continue
        if q:
            indices[s] = _with_spark(q)
    stamp = summary["asof"] or indices.get(CN_INDEX[0],{}).get("asof","")
    comparison = _matching_comparison(indices,stamp) if market=="CN" else summary.get("comparison")
    response = dict(summary, market=market, comparison=comparison,liveStatus=status,liveMessage=message,
                    volumePct=comparison["volumePct"] if comparison else None, volumeSource=_VOLUME_LABEL[market],
                    indices=[indices[s] for s in _MAJOR[market] if s in indices],
                    globalIndices=list(indices.values()))
    for name in ("gainers", "losers"):
        response[name] = [_with_spark(q) for q in summary[name]]
    if market == "CN":
        report = _get("sectors")
        if report:
            response.update(**report, sectorSource="同花顺 · 行业资金流")
        elif OFFLINE and _saved_comparison().get("sectorReport"):
            response.update(**_saved_comparison()["sectorReport"], sectorSource="同花顺 · 行业资金流快照")
    return response


def warmup():
    """Prime caches asynchronously for the landing page."""
    threading.Thread(target=overview, daemon=True, name="market-warmup").start()


_HISTORY_ERRORS = (OSError, ValueError, IndexError, KeyError, TypeError, AttributeError, OverflowError)


def _position_ticker(symbol, venue):
    if venue in ("USFUT", "USOPT"):
        return us_derivatives._SPECS[symbol]["code"]
    if venue == "US":
        return us_hours.ticker(symbol).replace(".", "-")
    if venue == "CN" and re.fullmatch(r"(sh|sz)[0-9]{6}", symbol):
        return symbol[2:] + (".SS" if symbol.startswith("sh") else ".SZ")
    if venue == "HK" and re.fullmatch(r"hk0[0-9]{4}", symbol):
        return symbol[3:] + ".HK"
    return ""


def _position_yahoo(symbol, venue, window=None):
    """Read the requested instrument only. Off-window tail quotes aren't history."""
    ticker = _position_ticker(symbol, venue)
    if not ticker:
        return []
    if not window and venue in ("USOPT", "USFUT"):
        # history() can fall back to packaged snapshots. Only read the public feed.
        chart = us_derivatives._read(symbol, "minute", 8.0)
    else:
        query = f"period1={window[0]}&period2={window[1]}" if window else "range=5d"
        url = ("https://query1.finance.yahoo.com/v8/finance/chart/" + ticker
               + "?interval=1m&" + query + "&events=splits"
               + ("&includePrePost=true" if venue == "US" else ""))
        chart = json.loads(_read(url, 6.0))["chart"]["result"][0]
    meta = chart["meta"]
    zone = {"CN":"Asia/Shanghai", "HK":"Asia/Hong_Kong"}.get(venue, "America/New_York")
    currency = {"CN":"CNY", "HK":"HKD"}.get(venue, "USD")
    types = {"USOPT":("OPTION",), "USFUT":("FUTURE",)}.get(venue, ("EQUITY", "ETF"))
    if (meta.get("symbol") != ticker or meta.get("currency") != currency
            or meta.get("exchangeTimezoneName") != zone or meta.get("instrumentType") not in types
            or meta.get("dataGranularity") != "1m" or (chart.get("events") or {}).get("splits")):
        return []
    ticks, candle = chart["timestamp"], chart["indicators"]["quote"][0]
    prices = candle["close"]
    if len(ticks) != len(prices):
        return []
    # A delayed feed can end inside an unfinished minute even though the
    # machine's clock is already many minutes ahead. Ignore that last candle.
    # US equity post-market prints may follow regularMarketTime.
    latest = meta.get("regularMarketTime")
    if type(latest) in (float, int) and math.isfinite(latest):
        if venue == "US":
            latest = max([latest] + [t for t,p in zip(ticks,prices)
                                     if type(t) in (int,float) and math.isfinite(t) and p is not None])
    else:
        latest = None
    rows = []
    for i, (t, p) in enumerate(zip(ticks, prices)):
        if (type(t) not in (int, float) or t <= 0 or t % 60 or
                (window and not window[0] <= t < window[1]) or (latest is not None and t+59 > latest)
                or type(p) not in (int, float) or not 0 < p <= 10**9):
            continue
        if any(k in candle for k in ("open","high","low")):
            try:
                o, h, l = (candle[key][i] for key in ("open","high","low"))
                if not (0 < l <= min(o,p) <= max(o,p) <= h):
                    continue
            except (IndexError, KeyError, TypeError):
                continue
        rows.append(dict(epoch=t, close=_published_close(p)))
    return rows


def _published_close(price):
    """Remove only binary32 serialization noise, not genuine sub-cent prices."""
    encoded = struct.pack("!f", price)
    if abs(struct.unpack("!f", encoded)[0] - price) <= 8 * math.ulp(price):
        for digits in range(6, 10):
            rounded = float(format(price, f".{digits}g"))
            if struct.pack("!f", rounded) == encoded:
                return rounded
    return price


def _position_option_today(symbol, today):
    # Sina's five-day feed often ends on the previous trading day.
    url = ("https://stock.finance.sina.com.cn/futures/api/openapi.php/"
           "StockOptionDaylineService.getOptionMinline?symbol=CON_OP_" + symbol.split("_")[1])
    result = json.loads(cn_derivatives._read(url))["result"]
    rows = result["data"]
    if (result["status"]["code"] != 0 or not rows or rows[0]["d"] != today):
        return []
    return [dict(time=today+" "+r["i"][:5], close=float(r["p"])) for r in rows
            if r.get("d",today) == today and re.fullmatch(r"[0-9]{2}:[0-9]{2}:00", r["i"])]


def _position_open(symbol, venue, wall, day):
    if symbol in sessions.CRYPTO_FUTURES:
        return sessions.crypto_open(wall)
    if venue == "USFUT":
        return day.weekday() < 5 and wall.hour != 17
    if not sessions.trading_date_possible(venue, day):
        return False
    minute = wall.hour * 60 + wall.minute
    if venue == "US":
        # Yahoo reports pre/post market, never substitute the overnight session.
        close = sessions.equity_close(venue, day)
        return 240 <= minute < ((close.hour + 4) * 60 if close else 1200)
    return any(start <= minute <= end for start, end in intraday._hours(venue,symbol,day,None))


def _collect_position_minutes(points, symbol, venue, rows, source, cutoff, since):
    instrument = dict(symbol=symbol, market=venue)
    for row in rows or ():
        try:
            if (not isinstance(row, dict) or row.get("snapshot") or row.get("simulated")
                    or row.get("quoteOnly") or row.get("symbol", symbol) != symbol):
                continue
            price = row["close"]
            if type(price) not in (int, float) or not math.isfinite(price) or not 0 < price <= 10**9:
                continue
            if source == "Yahoo Finance":
                epoch = row["epoch"]
                if type(epoch) not in (float, int) or epoch <= 0 or epoch % 60:
                    continue
                stamp = datetime.fromtimestamp(epoch, CST)
                wall = sessions.market_time(venue, stamp).replace(tzinfo=None)
                if since is not None:
                    # Yahoo labels the beginning of its candle. Its close is
                    # not available at :00. Use the minute's final second.
                    stamp = stamp.replace(second=59)
            else:
                wall = datetime.strptime(row["time"], "%Y-%m-%d %H:%M")
                stamp = wall.replace(tzinfo=CST)
            if stamp >= cutoff or (since is not None and stamp <= since):
                continue
            day = intraday._trading_day(instrument, wall)
            if not _position_open(symbol, venue, wall, day):
                continue
            points[stamp] = (day, price, source)
        except _HISTORY_ERRORS:
            continue


def position_minutes(symbol, *, since=None):
    """Return sorted Beijing minute closes without private APIs or fabricated prices.

    For settlement pass a Beijing 'since' timestamp (exclusive). Use only closed
    minutes, timestamping Yahoo at :59 and right-edge Tencent/Sina labels at :00.
    With no starting time, retain the original five-day chart labels.
    """
    if OFFLINE or not isinstance(symbol, str):
        return []
    if symbol in _CONTRACTS:
        venue = _CONTRACTS[symbol][0]
    else:
        venue = _group(symbol)
        if venue not in ("CN", "HK", "US") or symbol not in catalog(venue):
            return []
    cutoff = datetime.fromtimestamp(time.time(), CST).replace(second=0, microsecond=0)
    if since is not None:
        try:
            since = datetime.fromisoformat(since)
            since = since.astimezone(CST) if since.tzinfo else since.replace(tzinfo=CST)
        except (TypeError, ValueError, OverflowError):
            return []
        if since >= cutoff:
            return []
    points = {}
    try:
        if venue in ("CN", "HK"):
            rows, source = _tencent_bars({"ticker": symbol}, "5d"), "腾讯证券"
        elif venue in ("CNOPT", "CNFUT"):
            rows, source = cn_derivatives._fetch(symbol, True), "新浪财经"
        else:
            rows, source = _position_yahoo(symbol, venue), "Yahoo Finance"
        _collect_position_minutes(points, symbol, venue, rows, source, cutoff, since)
    except _HISTORY_ERRORS:
        pass
    if venue == "CNOPT":
        try:
            rows = _position_option_today(symbol, cutoff.date().isoformat())
            _collect_position_minutes(points, symbol, venue, rows, "新浪财经", cutoff, since)
        except _HISTORY_ERRORS:
            pass
    if (since is not None and _position_ticker(symbol, venue)
            and (not points or since < cutoff - timedelta(days=4))):
        # A single Yahoo 1m request covers at most a week. Keep requests
        # bounded to recent history and never overlap the primary source.
        first = min(points, default=cutoff)
        start = max(since.replace(second=0,microsecond=0), cutoff - timedelta(days=29))
        end = first.replace(second=0,microsecond=0)
        while start < end:
            left = max(start, end - timedelta(days=7))
            try:
                window = int(left.timestamp()), int(end.timestamp())
                rows = _position_yahoo(symbol, venue, window)
                _collect_position_minutes(points,symbol,venue,rows,"Yahoo Finance",cutoff,since)
            except _HISTORY_ERRORS:
                break
            end = left
    dates = set(sorted({day for day, _, _ in points.values()})[-5:]) if since is None else None
    return [dict(time=stamp.strftime("%Y-%m-%d %H:%M:%S"), price=price, source=source)
            for stamp, (day,price,source) in sorted(points.items()) if dates is None or day in dates]

