"""Read-only iFinD HTTP quotes for Shanghai and Shenzhen stocks and funds.

https://quantapi.51ifind.com/gwstatic/static/ds_web/quantapi-web/help-center/deploy.html
https://quantapi.51ifind.com/gwstatic/static/ds_web/quantapi-web/help-center/manual.html
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
import math
import os
import re
import threading
import time


_HOST = "quantapi.51ifind.com"
_ACCESS = "/api/v1/get_access_token"
_QUOTES = "/api/v1/real_time_quotation"
_INDICATORS = "tradeDate,tradeTime,latest,preClose,open,high,low,amount,volume"
_BEIJING = timezone(timedelta(hours=8))
_LIMIT = 1024 * 1024
_AUTH_ERROR = "同花顺授权未通过，请检查数据接口的刷新令牌和有效期。"
_QUOTE_ERROR = "同花顺行情请求未通过，请检查实时行情权限和接口额度。"
_NETWORK_ERROR = "暂时无法连接同花顺数据接口，请稍后重试。"
_DATA_ERROR = "同花顺行情响应格式异常，请稍后重试。"
_OFFLINE = "离线模式无法连接同花顺数据接口。"
_CANCELLED = "同花顺授权已变更，请重新连接。"
ERRORS = frozenset((_AUTH_ERROR, _QUOTE_ERROR, _NETWORK_ERROR, _DATA_ERROR, _OFFLINE, _CANCELLED))

_lock = threading.Lock()
_refresh = threading.Lock()
_generation = 0
_cached = None


def clear():
    """Invalidate this process's short-lived credential, including in-flight loads."""
    global _cached, _generation
    with _lock:
        _cached = None
        _generation += 1


def _valid(token):
    return isinstance(token, str) and bool(re.fullmatch(r"[!-~]{1,8192}", token))


class _Expired(Exception):
    pass


def _request(token, payload=None):
    # HTTPSConnection has no redirect or proxy handling. No credentials in URLs.
    login = payload is None
    headers = {"Content-Type": "application/json", "ifindlang": "cn",
               "refresh_token" if login else "access_token": token}
    body = b"" if login else json.dumps(payload).encode("ascii")
    try:
        with closing(HTTPSConnection(_HOST, timeout=2.5)) as connection:
            connection.request("POST", _ACCESS if login else _QUOTES, body, headers)
            response = connection.getresponse()
            if not login and response.status == 401:
                raise _Expired()
            if response.status != 200:
                raise ValueError(_AUTH_ERROR if login else _QUOTE_ERROR)
            raw = response.read(_LIMIT + 1)
    except (HTTPException, OSError, UnicodeError):
        raise ValueError(_NETWORK_ERROR) from None
    if len(raw) > _LIMIT:
        raise ValueError(_DATA_ERROR)
    try:
        result = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError(_DATA_ERROR) from None
    if not isinstance(result, dict):
        raise ValueError(_DATA_ERROR)
    code = result.get("errorcode", 0 if login else None)
    if not login and code in (-1302, "-1302"):
        raise _Expired()
    if code not in (0, "0") or isinstance(code, bool):
        raise ValueError(_AUTH_ERROR if login else _QUOTE_ERROR)
    return result


def _access(key, generation, expired=None):
    global _cached
    identity = sha256(key.encode("ascii")).digest()
    # Serialize token exchanges, without blocking an explicit disconnect.
    with _refresh:
        with _lock:
            if generation != _generation:
                raise ValueError(_CANCELLED)
            if (_cached and _cached[0] == identity and _cached[1] != expired
                    and time.monotonic() < _cached[2]):
                return _cached[1]
        data = _request(key).get("data")
        token = data.get("access_token") if isinstance(data, dict) else None
        if not _valid(token):
            raise ValueError(_AUTH_ERROR)
        with _lock:
            if generation != _generation:
                raise ValueError(_CANCELLED)
            _cached = identity, token, time.monotonic() + 3600
        return token


def _single(value):
    if isinstance(value, list):
        return value[0] if len(value) == 1 else None
    return value


def _stamp(table, source_time):
    """Read exchange time only. Never combine an undated clock with today's date."""
    date = _single(table.get("tradeDate"))
    clock = _single(table.get("tradeTime"))
    if date is None or clock is None:
        stamp = str(_single(source_time) or "")
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?", stamp):
            return None
        date, clock = stamp[:10], stamp[11:]
    day = str(date).removesuffix(".0")
    if re.fullmatch(r"[0-9]{8}", day):
        day = day[:4] + "-" + day[4:6] + "-" + day[6:]
    value = re.sub(r"\.[0-9]+$", "", str(clock))
    if re.fullmatch(r"[0-9]{8,9}", value):  # HHMMSSmmm
        value = value[:-3]
    if re.fullmatch(r"[0-9]{5,6}", value):
        value = value.zfill(6)
        value = value[:2] + ":" + value[2:4] + ":" + value[4:]
    try:
        instant = datetime.strptime(day+" "+value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    if instant.replace(tzinfo=_BEIJING) > datetime.now(_BEIJING):
        return None
    return instant.isoformat(" ")


def _number(value):
    value = _single(value)
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if n > 0 and math.isfinite(n) else None


def _parse(tables, wanted):
    if not isinstance(tables, list):
        raise ValueError(_DATA_ERROR)
    quotes = {}
    for item in tables:
        if not isinstance(item, dict) or not isinstance(item.get("table"), dict):
            continue
        code = _single(item.get("thscode"))
        symbol = wanted.get(code) if isinstance(code, str) else None
        table = item["table"]
        price = _number(table.get("latest"))
        if not symbol or not price:
            continue
        stamp = _stamp(table, item.get("time"))
        if not stamp or (symbol in quotes and quotes[symbol]["asof"] >= stamp):
            continue
        # The public RQ table does not guarantee lots vs shares. Only use an
        # explicitly labelled share count, never latestVolume or estimated lots.
        units = item.get("units")
        shares = _single(table.get("volume"))
        if (not isinstance(units, dict) or units.get("volume") not in ("股", "份", "shares")
                or type(shares) is not int or not 0 <= shares < 2**63):
            shares = None
        quotes[symbol] = dict(price=price, asof=stamp, prev=_number(table.get("preClose")),
                              open=_number(table.get("open")), high=_number(table.get("high")),
                              low=_number(table.get("low")), amount=_number(table.get("amount")),
                              volume=shares)
    return quotes


def fetch(key: str, codes: list[str]) -> dict:
    """Exchange the refresh token for an in-memory token and read one quote batch."""
    wanted = {s[2:]+"."+s[:2].upper(): s for s in codes if isinstance(s, str)
              and re.fullmatch(r"sh[56][0-9]{5}|sz(?:0[0-9]{5}|(?:15|16|30)[0-9]{4})", s)}
    if not wanted:
        return {}
    if os.getenv("PAPER_OFFLINE") == "1":
        raise ValueError(_OFFLINE)
    if not _valid(key):
        raise ValueError(_AUTH_ERROR)
    with _lock:
        generation = _generation
    payload = {"codes": ",".join(wanted), "indicators": _INDICATORS}
    token = _access(key, generation)
    try:
        response = _request(token, payload)
    except _Expired:
        token = _access(key, generation, expired=token)
        try:
            response = _request(token, payload)
        except _Expired:
            raise ValueError(_AUTH_ERROR) from None
    quotes = _parse(response.get("tables"), wanted)
    with _lock:
        if generation != _generation:
            raise ValueError(_CANCELLED)
    return quotes
