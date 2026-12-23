"""Selected US listed options and continuous futures, exclusively public Yahoo chart data."""

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import gzip
import json
import math
from pathlib import Path
import threading
import time
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sessions
from freshness import MANUAL_MAX_AGE, crypto_beijing
from intraday import aggregate_daily


_SOURCE = "Yahoo Finance · 美东时间 · 延迟行情"
_FILE = Path(__file__).resolve().parent / "data" / "us_derivatives.json.gz"
# Network reads can finish in the worker pool after a bounded UI wait.
_CRYPTO_TIMEOUT = {"quote": 6.0, "minute": 8.0}
try:
    _EASTERN = ZoneInfo("America/New_York")
except ZoneInfoNotFoundError:
    _EASTERN = None

_FUTURES = {
    "ES": ("标普500 E-mini", 50), "NQ": ("纳斯达克100 E-mini", 20),
    "YM": ("道琼斯 E-mini", 5), "RTY": ("罗素2000 E-mini", 50),
    "MES": ("标普500 微型", 5), "M2K": ("罗素2000 微型", 5),
    "CL": ("WTI 原油", 1000), "GC": ("纽约黄金 COMEX", 100), "SI": ("COMEX 白银", 5000),
    "BTC": ("比特币 CME", 5), "MBT": ("微型比特币 CME", 0.1),
}
FUTURE_ALIASES = {
    "USFUT_GC": ("GC","纽约黄金","纽约金","纽约期金","纽约黄金期货","纽约金期货","美黄金","美黄金期货",
                 "纽金","黄金","黄金主连","黄金期货","COMEX黄金","COMEX黄金主连","COMEX黄金期货",
                 "GOLD","GOLDFUTURES","COMEXGOLD","GC主连","GC期货","NYHJ"),
    "USFUT_BTC": ("BTC","比特币","比特币期货","比特币主连","标准比特币","标准比特币期货",
                  "BTC期货","BTC主连","BITCOIN","BITCOINFUTURES","CMEBTC","CME比特币"),
    "USFUT_MBT": ("MBT","微型比特币","微型比特币期货","微型比特币主连","比特币微型","微型BTC",
                  "MBT期货","MBT主连","MICROBITCOIN","MICROBITCOINFUTURES","CMEMBT","CME微型比特币","WXBTB"),
}
_OPTIONS = {
    "AAPL": ("苹果", 335, 300), "TSLA": ("特斯拉", 400, 400),
    "NVDA": ("英伟达", 140, 150), "SPY": ("标普500 ETF", 700, 700),
    "QQQ": ("纳指100 ETF", 700, 700),
}
_SPECS = {}
for code, (name, multiplier) in _FUTURES.items():
    _SPECS["USFUT_" + code] = dict(name=name+" 主连", code=code+"=F", market="USFUT",
                                    multiplier=multiplier, continuous=True)
for index, expiry in enumerate(("270115", "280121"), start=1):
    for ticker, spec in _OPTIONS.items():
        strike = spec[index]
        for kind, label in (("C", "看涨"), ("P", "看跌")):
            suffix = f"{expiry}{kind}{strike * 1000:08d}"
            _SPECS[f"USOPT_{ticker}_{suffix}"] = dict(
                name=f"{spec[0]} {label}{strike} {expiry}", market="USOPT",
                code=ticker + suffix, multiplier=100, underlying=ticker, strike=strike,
                optionType="call" if kind == "C" else "put",
                expiry=datetime.strptime(expiry, "%y%m%d").date().isoformat())

CONTRACTS = {key: (spec["market"], spec["name"]) for key, spec in _SPECS.items()}


def _local(epoch):
    if _EASTERN:
        return datetime.fromtimestamp(epoch, _EASTERN).replace(tzinfo=None)
    # Windows may omit the IANA database. All included history is after 2007.
    utc = datetime.fromtimestamp(epoch, timezone.utc).replace(tzinfo=None)
    start = datetime(utc.year, 3, 8, 7)
    end = datetime(utc.year, 11, 1, 6)
    start += timedelta(days=(6-start.weekday()) % 7)
    end += timedelta(days=(6-end.weekday()) % 7)
    return utc - timedelta(hours=4 if start <= utc < end else 5)


def _read(symbol, kind, timeout):
    spec = _SPECS[symbol]
    query = {"quote": "1d&interval=1m", "minute": "7d&interval=1m", "daily": "5y&interval=1d",
             "hourly": "2y&interval=1h"}[kind]
    if kind == "quote" and symbol in sessions.CRYPTO_FUTURES:
        # One Beijing window overlaps two ET dates. The same response supplies
        # both the latest quote and its minute history, without the 7d download.
        query = "2d&interval=1m"
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + spec["code"] + "?range=" + query
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"})
    with urlopen(request, timeout=timeout) as response:
        result = json.loads(response.read(2 * 1024**2))["chart"]["result"][0]
    meta = result["meta"]
    expected = "OPTION" if spec["market"] == "USOPT" else "FUTURE"
    if meta["symbol"] != spec["code"] or meta["instrumentType"] != expected or meta["currency"] != "USD":
        raise ValueError("合约代码或品种不一致")
    return result


def _numeric(x):
    return type(x) in (int, float) and math.isfinite(x)


def _parse_bars(data, minute, *, keep_epoch=False):
    ticks = data.get("timestamp") or []
    raw = data["indicators"]["quote"][0]
    if not isinstance(raw, dict):
        raise ValueError("缺少合约价格序列")
    volumes = raw.get("volume") or []
    rows = {}
    for i, stamp in enumerate(ticks):
        if not _numeric(stamp) or stamp <= 0:
            continue
        try:
            prices = [raw[key][i] for key in ("open", "high", "low", "close")]
        except (IndexError, TypeError, KeyError):
            # A truncated newest candle need not invalidate all earlier minutes.
            continue
        if not all(_numeric(x) and x > 0 for x in prices):
            continue
        o, h, l, c = (round(x, 5) for x in prices)
        if not l <= min(o, c) <= max(o, c) <= h:
            continue
        try:
            label = _local(stamp).strftime("%Y-%m-%d %H:%M" if minute else "%Y-%m-%d")
        except (OSError, ValueError, OverflowError):
            continue
        v = volumes[i] if i < len(volumes) else None
        volume = int(v) if _numeric(v) and v >= 0 else None
        # Some responses append a last-price-only point to the minute already
        # recorded. Keep the published candle and its volume in that case.
        # The repeated US fall-back hour contains two distinct sets of prints.
        # Preserve the UTC minute for crypto without changing older snapshots.
        key = int(stamp // 60) * 60 if keep_epoch else label
        if key not in rows or volume:
            rows[key] = [label, o, h, l, c, volume] + ([key] if keep_epoch else [])
    return [rows[t] for t in sorted(rows)]


def _daily_history(symbol, raw, timeout, *, backfill=False):
    daily = _parse_bars(raw, False)
    if symbol != "USFUT_MBT" or len(daily) >= 250:
        return daily
    # Yahoo can publish a single daily MBT bar despite having two years of
    # hourly history. Use the same instrument only. Published daily OHLC wins.
    by_day = {row[0]:row for row in _saved().get(symbol,{}).get("daily", [])}
    if not by_day or backfill:
        try:
            hourly = _parse_bars(_read(symbol,"hourly",timeout),True)
        except (OSError,ValueError,KeyError,IndexError,TypeError):
            hourly = []
        history = {}
        for stamp,o,h,l,c,v in hourly:
            wall = datetime.fromisoformat(stamp)
            if wall.minute:
                # The final in-progress quote may duplicate the last hour.
                continue
            day = sessions.crypto_trade_day(wall).isoformat()
            first = history.get(day)
            if first is None:
                history[day] = [day,o,h,l,c,v]
            else:
                first[2],first[3],first[4] = max(first[2],h),min(first[3],l),c
                first[5] = first[5]+v if first[5] is not None and v is not None else None
        if history:
            # The oldest requested hour may be in the middle of a session.
            history.pop(min(history))
            by_day.update(history)
    by_day.update((b[0],b) for b in daily)
    return [by_day[k] for k in sorted(by_day)]


def _parse_quote(symbol, meta, opening=None):
    spec = _SPECS[symbol]
    epoch, price, prev = meta["regularMarketTime"], meta["regularMarketPrice"], meta["previousClose"]
    volume = meta.get("regularMarketVolume")
    if not all(_numeric(n) and n > 0 for n in (epoch, price, prev)):
        raise ValueError("缺少有效的成交价、昨收或时间")
    if not _numeric(volume) or volume < 0 or int(volume) != volume:
        raise ValueError("缺少合约成交量")
    high, low = meta.get("regularMarketDayHigh"), meta.get("regularMarketDayLow")
    return dict(**spec, symbol=symbol, asof=_local(epoch).isoformat(" "), epoch=epoch,
                price=price, prev=prev, pct=round((price/prev-1)*100, 2),
                change=round(price-prev, 6), open=opening, volume=int(volume),
                high=high if _numeric(high) else None, low=low if _numeric(low) else None,
                amount=None, cap=None, nav=None, ratio=None, premium=None, source=_SOURCE,
                simulated=False, snapshot=False, contractName=meta.get("shortName"))


@lru_cache(1)
def _saved():
    return json.loads(gzip.decompress(_FILE.read_bytes())) if _FILE.exists() else {}


_LOCK = threading.Lock()
_CACHE = {}
_ACTIVE = {}
_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="us-market")


def _store_crypto_minutes(symbol, kind, rows):
    """Retain previously published minutes across incomplete Yahoo responses."""
    # Do not let a future-dated outlier block the next genuine response.
    now = sessions.market_time("USFUT").timestamp()
    rows = [r for r in rows if r[6] <= now]
    if not rows:
        raise ValueError("缺少有效分钟数据")
    key = symbol, kind
    with _LOCK:
        previous = _CACHE.get(key, (0, None, True))[1]
        if previous:
            # A lagging response must not roll back a newer series or its TTL.
            if rows[-1][6] < previous[-1][6]:
                raise ValueError("合约分钟数据倒退")
            if rows[0][6] > previous[0][6] or len(rows) < len(previous):
                # Restrict an incremental response to its original history depth.
                cutoff = rows[-1][6] - (2 if kind == "window" else 7) * 86400
                merged = {r[6]: r for r in previous if r[6] >= cutoff}
                merged.update((r[6], r) for r in rows)
                rows = [merged[t] for t in sorted(merged)]
        _CACHE[key] = (time.monotonic() + 10, rows, False)


def _refresh(symbol, kind):
    key = symbol, kind
    crypto = symbol in sessions.CRYPTO_FUTURES
    try:
        raw = _read(symbol, kind, _CRYPTO_TIMEOUT.get(kind, 3.0) if crypto else 3.0)
        if kind == "quote":
            if crypto:
                # _read has already verified the instrument. A missing quote
                # field (e.g. cumulative volume) only disqualifies the quote,
                # not the separate, valid minute bars in the same response.
                try:
                    _store_crypto_minutes(symbol, "window", _parse_bars(raw, True, keep_epoch=True))
                except (OSError, IndexError, KeyError, TypeError, ValueError, OverflowError):
                    pass  # A malformed candle must not discard a valid quote.
            value = _parse_quote(symbol, raw["meta"])
            if crypto and value["epoch"] > sessions.market_time("USFUT").timestamp():
                raise ValueError("合约报价来自未来")
            prior = _saved().get(symbol, {}).get("quote")
            if prior and prior["asof"][:10] == value["asof"][:10]:
                value["open"] = prior.get("open")
            if symbol.startswith("USOPT"):
                rows = _parse_bars(raw, True)
                if rows and rows[0][0][:10] == value["asof"][:10]:
                    value["open"] = rows[0][1]
        else:
            value = (_parse_bars(raw, True, keep_epoch=crypto)
                     if kind == "minute" else _daily_history(symbol,raw,3.0))
            if not value:
                raise ValueError
            if crypto and kind == "minute":
                _store_crypto_minutes(symbol, kind, value)
                return
        with _LOCK:
            if crypto and kind == "quote":
                previous = _CACHE.get(key, (0, None, True))[1]
                if previous and value["epoch"] < previous["epoch"]:
                    raise ValueError("合约报价时间倒退")
            _CACHE[key] = (time.monotonic() + {"quote": 3, "minute": 10, "daily": 90}[kind], value, False)
    except (OSError, ValueError, IndexError, KeyError, TypeError, OverflowError):
        with _LOCK:
            # Preserve a recent verified quote for display on network failure,
            # never relabel that older response as live or use it for execution.
            prior = _CACHE.get(key, (0, None, True))[1]
            _CACHE[key] = (time.monotonic() + 8, prior, True)


def _request(symbols, kind, timeout):
    futures = []
    with _LOCK:
        for symbol in symbols:
            key = symbol, kind
            if _CACHE.get(key, (0,))[0] > time.monotonic():
                continue
            if key not in _ACTIVE or _ACTIVE[key].done():
                _ACTIVE[key] = _POOL.submit(_refresh, symbol, kind)
            futures.append(_ACTIVE[key])
    if futures:
        wait(futures, timeout=timeout)


def _cached(symbol, kind, offline):
    with _LOCK:
        until, value, failed = _CACHE.get((symbol, kind), (0, None, True))
    if not offline and value:
        return value, failed or time.monotonic() >= until
    return _saved().get(symbol, {}).get(kind), True


def quotes(symbols, offline=False):
    symbols = [s for s in dict.fromkeys(symbols) if s in CONTRACTS]
    if not offline:
        timeout = 2.9 if len(symbols) == 1 and symbols[0] in sessions.CRYPTO_FUTURES else 2.1
        _request(symbols, "quote", timeout if len(symbols) == 1 else 0.7)
    result = {}
    for symbol in symbols:
        quote, snapshot = _cached(symbol, "quote", offline)
        if quote:
            result[symbol] = dict(quote, snapshot=snapshot, source=_SOURCE + (" · 本地快照" if snapshot else ""))
            if symbol in sessions.CRYPTO_FUTURES:
                local = crypto_beijing(quote.get("asof"), quote.get("epoch"))
                if local:
                    result[symbol]["beijingAsOf"] = local.strftime("%Y-%m-%d %H:%M:%S")
    return result


def _session(label, future):
    value = datetime.fromisoformat(label)
    if future:
        value += timedelta(hours=6)
    return value.date()


def _minute_stamp(row):
    return crypto_beijing(row[0], row[6] if len(row) > 6 else None)


def _crypto_rows(rows, now):
    """Select a Beijing window, keeping exchange-local labels and UTC keys."""
    window = sessions.crypto_chart_window(now) if now else None
    selected = []
    for row in reversed(rows or []):
        stamp = _minute_stamp(row)
        if stamp is None or (now and stamp > now):
            continue
        if window and stamp < window[0]:
            break
        if not sessions.crypto_open(datetime.fromisoformat(row[0])):
            continue
        if window is None:  # An explicitly offline snapshot uses its own date.
            window = sessions.crypto_chart_window(stamp)
        if stamp <= window[1]:
            selected.append(row)
    return selected[::-1]


def _crypto_minutes(symbol):
    # Callers run history in the background. Share a single bounded wait
    # across both loads; the workers may still cache a late response.
    deadline = time.monotonic() + 5.0
    _request([symbol], "quote", 5.0)
    now = sessions.market_time("USFUT")
    rows, snapshot = _cached(symbol, "window", False)
    primary = _crypto_rows(rows, now)
    if (len(primary) >= 2 and not snapshot
            and now.timestamp() - _minute_stamp(primary[-1]).timestamp() <= MANUAL_MAX_AGE):
        return primary, False

    # Yesterday's nonempty response, a single tick or a stale tail must not
    # mask today's same-contract 7d minute series. Never synthesize missing bars.
    _request([symbol], "minute", max(0, deadline - time.monotonic()))
    rows, backup_snapshot = _cached(symbol, "minute", False)
    backup = _crypto_rows(rows, now)
    if not primary:
        return backup, backup_snapshot
    if not backup:
        return primary, snapshot
    # The freshest tail determines the label. Keep one bar per instant, even
    # during the repeated fall-back hour, without adding overlapping volume.
    if (_minute_stamp(backup[-1]), not backup_snapshot) > (_minute_stamp(primary[-1]), not snapshot):
        primary, backup = backup, primary
        snapshot = backup_snapshot
    merged = {_minute_stamp(r): r for r in backup}
    merged.update((_minute_stamp(r), r) for r in primary)
    return [merged[t] for t in sorted(merged)], snapshot


def history(symbol, period, offline=False):
    if symbol not in CONTRACTS or period not in ("time", "5d", "day", "week", "month"):
        return []
    kind = "minute" if period in ("time", "5d") else "daily"
    crypto_time = period == "time" and symbol in sessions.CRYPTO_FUTURES
    if crypto_time and not offline:
        rows, snapshot = _crypto_minutes(symbol)
    else:
        if not offline:
            _request([symbol], kind, 2.3)
        rows, snapshot = _cached(symbol, kind, offline)
        if crypto_time:
            rows = _crypto_rows(rows, None)
    if not rows:
        return []
    if kind == "minute" and not crypto_time:
        if symbol in sessions.CRYPTO_FUTURES:
            rows = [r for r in rows if sessions.crypto_open(datetime.fromisoformat(r[0]))]
            dates = [sessions.crypto_trade_day(datetime.fromisoformat(row[0])) for row in rows]
        else:
            dates = [_session(row[0], symbol.startswith("USFUT")) for row in rows]
        keep = set(sorted(set(dates))[-(1 if period == "time" else 5):])
        rows = [row for row, session in zip(rows, dates) if session in keep]
        if not rows:
            return []
    bars = [dict(time=t, open=o, high=h, low=l, close=c, volume=v, amount=None,
                 **({"epoch":extra[0]} if extra else {})) for t,o,h,l,c,v,*extra in rows]
    if period in ("week", "month"):
        bars = aggregate_daily(bars, period)
    note = " · 含小时线聚合" if symbol == "USFUT_MBT" and kind == "daily" else ""
    bars[0]["source"] = _SOURCE + note + (" · 历史快照" if snapshot else "")
    bars[0]["snapshot"] = snapshot
    return bars


def _capture(symbol):
    minute = _read(symbol, "minute", 10)
    daily = _daily_history(symbol,_read(symbol, "daily", 10),10,backfill=True)
    q = _parse_quote(symbol, minute["meta"])
    if daily and daily[-1][0] == q["asof"][:10]:
        q["open"] = daily[-1][1]
    return dict(quote=q, daily=daily, minute=_parse_bars(minute, True, keep_epoch=symbol in sessions.CRYPTO_FUTURES))


def update_snapshot():
    """Explicit maintainer action. Never perform bulk downloads at application startup."""
    data = _saved().copy()
    for attempt in range(3):
        pending = [s for s in CONTRACTS if attempt == 0 or s not in data]
        if not pending:
            break
        tasks = {s: _POOL.submit(_capture, s) for s in pending}
        for symbol, task in tasks.items():
            try:
                entry = task.result()
                print(symbol, entry["quote"]["asof"], len(entry["daily"]), len(entry["minute"]), flush=True)
                data[symbol] = entry
            except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                print(symbol, type(exc).__name__, flush=True)
    if data:
        temp = _FILE.with_suffix(".tmp")
        temp.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()))
        temp.replace(_FILE)


if __name__ == "__main__":
    update_snapshot()
