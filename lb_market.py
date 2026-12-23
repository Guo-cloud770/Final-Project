"""Read-only Longbridge stock adapter. Authentication and transport live in lb_auth.

Field definitions: https://open.longbridge.com/docs/api/list_quotes,
list_trades and get_intraday. The exchange timestamp, never the request time,
identifies the trade. No depth, broker positions or orders are requested.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import math
import re
import threading
import time
from uuid import uuid4

import sessions


_SOURCE = "长桥 OpenAPI"
_SLOTS = {"regular": 0, "pre": 1, "post": 2, "overnight": 3}
_FIELDS = {"pre": "pre_market_quote", "post": "post_market_quote", "overnight": "over_night_quote"}
_lock = threading.Lock()
_observed = {}
_last_poll = {}
_workers = ThreadPoolExecutor(4, thread_name_prefix="lb-prints")


def _client():
    import lb_auth
    try:
        return lb_auth if lb_auth.connected() else None
    except (lb_auth.APIError, OSError, ValueError):
        return None


def _post(client, path, *, timeout=3.0, **payload):
    try:
        result = client.post("/v1/quote/" + path, payload, timeout=timeout)
        return result if isinstance(result, dict) else None
    except (client.APIError, OSError, TypeError, ValueError):
        return None


def _instrument(symbol):
    if not isinstance(symbol, str):
        return None
    if re.fullmatch(r"us[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,3})?", symbol):
        return "US", symbol[2:] + ".US"
    if re.fullmatch(r"hk[0-7][0-9]{4}", symbol) and int(symbol[2:]):
        return "HK", str(int(symbol[2:])) + ".HK"
    # Restrict Shanghai/Shenzhen to listed stocks and funds. In particular,
    # sh000001 and sz399001 have equity-like local identifiers but are indices.
    if re.fullmatch(r"sh[56][0-9]{5}|sz[013][0-9]{5}", symbol) and not symbol.startswith("sz399"):
        return "CN", symbol[2:] + "." + symbol[:2].upper()
    return None


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _integer(value):
    if not (type(value) is int or isinstance(value, str) and re.fullmatch("[0-9]{1,19}", value)):
        return None
    number = int(value)
    return number if 0 <= number < 2**63 else None


def _shares(market, value):
    # Longbridge's Shanghai/Shenzhen quotes and minute series report whole
    # lots, even on STAR. The feed cannot recover any odd-lot remainder.
    # HK and US already report shares. Stay inside the SQLite ledger range.
    count = _integer(value)
    scale = 100 if market == "CN" else 1
    return count * scale if count and count <= (2**63 - 1) // scale else None


def _now():
    return datetime.fromtimestamp(time.time(), timezone.utc)


def _window(market, now):
    if market == "US":
        session = sessions.us_stock_session(now)
        if session["verified"] and session["state"] == "open":
            return session["date"], session["phase"]
    else:
        local = sessions.market_time(market, now)
        if local.hour * 60 + local.minute >= 570 and sessions.equity_close(market, local.date()):
            return local.date().isoformat(), "regular"
    return None


def _stamp(market, raw, now):
    ts = _integer(raw)
    if not ts or ts > now.timestamp() or ts < now.timestamp() - 86400:
        return None
    local = sessions.market_time(market, datetime.fromtimestamp(ts, timezone.utc))
    return ts, local


def _asian_regular(market, local, auction=False):
    t = local.hour * 60 + local.minute
    if market == "CN":
        return 570 <= t <= 690 or 780 <= t <= 900
    end = sessions.equity_close("HK", local.date())
    if not end:
        return False
    extra = 10 if auction else 0
    if end.hour == 12:
        return 570 <= t <= 720 + extra
    return 570 <= t <= 720 or 780 <= t <= 960 + extra


def _when(market, row, now, window):
    stamp = _stamp(market, row.get("timestamp"), now)
    if not stamp:
        return None
    ts, local = stamp
    if market == "US":
        if _window(market, local) != window:
            return None
    elif local.date().isoformat() != window[0] or not _asian_regular(market, local, auction=True):
        return None
    return ts, local.strftime("%Y-%m-%d %H:%M:%S")


def _quote(base, ticker, when, window, row, price, volume, *, observed=None):
    epoch, stamp = when
    if stamp <= (base.get("asof") or ""):
        return None
    day, phase = window
    extended = phase != "regular"
    prev = _number(row.get("prev_close"))
    change = round(price-prev, 6) if prev else None
    scope = f"longbridge:{day}:{phase}"
    source = _SOURCE
    if observed:
        scope += ":trades:" + observed
        source += " · 观测成交量"
    q = dict(base, price=price, prev=prev, change=change,
             pct=round(100*change/prev, 2) if prev else None, asof=stamp, epoch=epoch,
             volume=volume, amount=_number(row.get("turnover")), source=source,
             high=_number(row.get("high")), low=_number(row.get("low")),
             open=None if extended else _number(row.get("open")),
             lbSymbol=ticker, tradeDay=day, phase=phase, extendedPrint=extended,
             volumeScope=scope, simulated=False, snapshot=False,
             asks=[], bids=[], ratio=None, nav=None, premium=None)
    for key in ("stale", "ageSeconds", "lagLabel", "session", "spark", "sparkPositions"):
        q.pop(key, None)
    return q


def _latest(client, ticker, base, window, regular):
    """Sparse extended-hours fallback. Count only distinct observed seconds.

    A rolling trades response is not a cumulative counter. No unique trade ID
    is available, so count at most one positive print per second. This may
    undercount, but repeated reads and overlapping workers cannot re-count it.
    """
    data = _post(client, "trades", symbol=ticker, count=30)
    if not data or data.get("symbol") != ticker or not isinstance(data.get("trades"), list):
        return None
    now = _now()
    if _window("US", now) != window:
        return None
    day, phase = window
    prints = {}
    for tick in data["trades"]:
        if not isinstance(tick, dict) or _integer(tick.get("trade_session")) != _SLOTS[phase]:
            continue
        if str(tick.get("trade_type", "")).strip() not in ("", "I", "F", "X", "B", "T"):
            continue
        when = _when("US", tick, now, window)
        price, size = _number(tick.get("price")), _integer(tick.get("volume"))
        if when and price and size:
            prints.setdefault(when[0], (when, price, size))
    if not prints:
        return None
    ts = max(prints)
    when, price, size = prints[ts]
    if when[1] <= (base.get("asof") or ""):
        return None
    with _lock:
        old = _observed.get(ticker)
        if old and ts < old[1]:
            return None
        if not old or old[0] != window:
            volume, instance = size, uuid4().hex
        else:
            _, last, prior, volume, instance = old
            if ts == last:
                price = prior
            volume += sum(t[2] for second, t in prints.items() if second > last)
        if volume >= 2**63:
            return None
        _observed[ticker] = window, ts, price, volume, instance
    # Only the regular close is meaningful as a fallback reference. Its own
    # timestamp must match the relevant date; it is never the new trade mark.
    ref = None
    stamp = _integer(regular.get("timestamp"))
    if stamp and 0 < stamp <= ts:
        wall = sessions.market_time("US", datetime.fromtimestamp(stamp, timezone.utc))
        opening = datetime.fromisoformat(day)
        expected = day if phase == "post" else sessions.status(
            "US", opening.replace(tzinfo=timezone.utc) + timedelta(hours=10))["lastSession"]
        close = sessions.equity_close("US", wall.date())
        if wall.date().isoformat() == expected and close and wall.replace(tzinfo=None) >= close-timedelta(minutes=1):
            ref = regular.get("last_done")
    return _quote(base, ticker, when, window, {"prev_close":ref}, price, volume, observed=instance)


def fetch(symbols: list[str], base: dict) -> dict:
    """Return only newer, timestamped observations for the supplied stock rows."""
    now = _now()
    windows = {m: _window(m, now) for m in ("CN", "HK", "US")}
    names = {}
    for symbol in symbols:
        spec = _instrument(symbol)
        if (spec and windows[spec[0]] and isinstance(base.get(symbol), dict)
                and base[symbol].get("market") == spec[0] and base[symbol].get("symbol", symbol) == symbol):
            names[spec[1]] = symbol
    client = _client() if names else None
    if not client:
        return {}
    result, pending = {}, {}
    tickers = list(names)
    for start in range(0, len(tickers), 500):
        batch = tickers[start:start+500]
        data = _post(client, "quotes", symbol=batch)
        if not data or not isinstance(data.get("secu_quote"), list):
            continue
        rows = {r["symbol"]: r for r in data["secu_quote"] if isinstance(r, dict)
                and isinstance(r.get("symbol"), str)}
        now = _now()
        for ticker in batch:
            symbol = names[ticker]
            original, regular = base[symbol], rows.get(ticker)
            market = original["market"]
            window = windows[market]
            if not regular or _integer(regular.get("trade_status", 0)) != 0 or _window(market, now) != window:
                continue
            phase = window[1]
            row = regular if phase == "regular" else regular.get(_FIELDS[phase])
            if isinstance(row, dict):
                when = _when(market, row, now, window)
                price, volume = _number(row.get("last_done")), _shares(market, row.get("volume"))
                if when and price and volume:
                    q = _quote(original, ticker, when, window, row, price, volume)
                    if q:
                        result[symbol] = q
                    continue
            if phase != "regular":
                pending[symbol] = (client, ticker, original, window, regular)
    # The per-symbol fallback must not fan out to a whole watchlist on every
    # refresh. Give less recently polled symbols first chance on the next pass.
    with _lock:
        chosen = sorted(pending, key=lambda s: _last_poll.get(s, 0))[:4]
        _last_poll.update(dict.fromkeys(chosen, time.monotonic()))
    jobs = {s: _workers.submit(_latest, *pending[s]) for s in chosen}
    for symbol, job in jobs.items():
        q = job.result()
        if q:
            result[symbol] = q
    return result


def ticks(symbol: str) -> list[dict]:
    """Latest US/HK prints on the current trading date, newest first."""
    spec = _instrument(symbol)
    if not spec or spec[0] not in ("US", "HK"):
        return []
    market, ticker = spec
    window = _window(market, _now())
    client = _client() if window else None
    if not client:
        return []
    data = _post(client, "trades", symbol=ticker, count=80, timeout=2.6)
    if not data or data.get("symbol") != ticker or not isinstance(data.get("trades"), list):
        return []
    now = _now()
    current = _window(market, now)
    if not current or current[0] != window[0]:
        return []
    result = []
    for trade in data["trades"]:
        if not isinstance(trade, dict):
            continue
        price = _number(trade.get("price"))
        volume = _shares(market, trade.get("volume"))
        stamp = _stamp(market, trade.get("timestamp"), now)
        if not price or not volume or not stamp:
            continue
        ts, local = stamp
        actual = _window(market, local)
        if not actual or actual[0] != current[0] or _integer(trade.get("trade_session", 0)) != _SLOTS[actual[1]]:
            continue
        # HK P = pre-opening. US P/Q/M are reference/open/
        # close markers, not evidence of a contemporaneous transaction.
        kind = str(trade.get("trade_type", "")).strip()
        if kind == "P" or market == "US" and kind in ("Q", "M"):
            continue
        if market == "HK" and not _asian_regular(market, local, auction=True):
            continue
        # The official direction enum is neutral/down/up, not aggressor side.
        direction = _integer(trade.get("direction"))
        side = {"B":"buy", "S":"sell"}.get(str(trade.get("side", "")))
        # Preserve the actual exchange date: overnight prints can fall on
        # either of two calendar dates within one US trading day.
        result.append((ts, dict(time=local.strftime("%H:%M:%S"), price=price,
                                asof=local.strftime("%Y-%m-%d %H:%M:%S"), tradeType=kind,
                                volume=volume, side=side,
                                direction=direction if direction in (0, 1, 2) else None)))
    result.sort(key=lambda pair:pair[0], reverse=True)
    return [row for _,row in result[:80]]


def minutes(symbol: str) -> list[dict]:
    """Actual one-minute observations for the active trading date, in local time."""
    spec = _instrument(symbol)
    if not spec:
        return []
    market, ticker = spec
    now = _now()
    window = _window(market, now)
    client = _client() if window else None
    if not client:
        return []
    data = _post(client, "intraday", symbol=ticker, trade_session=100 if market == "US" else 0)
    if not data or data.get("symbol") != ticker or not isinstance(data.get("lines"), list):
        return []
    now = _now()
    if _window(market, now) != window:
        return []
    day = datetime.fromisoformat(window[0]).date()
    origin = datetime.combine(day, datetime.min.time()) - timedelta(hours=4)
    segments = sessions.us_stock_segments(day) if market == "US" else []
    rows = {}
    for row in data["lines"]:
        if not isinstance(row, dict):
            continue
        price, volume = _number(row.get("price")), _shares(market, row.get("volume"))
        stamp = _stamp(market, row.get("timestamp"), now)
        if not stamp or not price or not volume:
            continue
        ts, local = stamp
        phase = "regular"
        if market == "US":
            position = (local.replace(tzinfo=None) - origin) // timedelta(minutes=1)
            phase = next((name for name, block in zip(("overnight","pre","regular","post"), segments)
                          if block["start"] <= position < block["end"]), None)
            if not phase or "trade_session" in row and _integer(row["trade_session"]) != _SLOTS[phase]:
                continue
        elif local.date() != day or not _asian_regular(market, local):
            continue
        label = local.strftime("%Y-%m-%d %H:%M")
        rows[label] = dict(time=label, close=price, volume=volume, amount=_number(row.get("turnover")),
                           open=None, high=None, low=None, source=_SOURCE, phase=phase)
    return [rows[t] for t in sorted(rows)]
