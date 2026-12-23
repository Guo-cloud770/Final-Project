"""Read-only Sina Finance A-share REST quotes for local non-commercial use.

https://zyhub.finance.sina.cn/help/api
https://zyhub.finance.sina.cn/doc/api/a_stock_55
Only the exchange-qualified stock code goes in the URL. The key goes to one
fixed HTTPS host in a request header, never a query string or a redirect.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPSConnection
import json
import math
import re
from time import monotonic


_HOST = "mcp.finance.sina.com.cn"
_PATH = "/api-call/globalStockQuoteRealtime?market=cn&symbol="
_BEIJING = timezone(timedelta(hours=8))
_LIMIT = 128 * 1024
_TIMEOUT = 3
_AUTH = "新浪财经密钥无效或未开通股票行情，请在智研平台检查服务权限。"
_BUSY = "新浪财经请求过于频繁或额度已用完，请稍后再试。"
_STOP = "新浪财经当前返回停牌或未知交易状态，未使用该报价。"
_EMPTY = "新浪财经未返回可核对代码、价格和时间的行情，请检查股票行情权限。"
_FAILED = "新浪财经智研平台连接失败，请稍后再试。"
ERRORS = frozenset((_AUTH, _BUSY, _STOP, _EMPTY, _FAILED))


def _query(key, symbol):
    deadline = monotonic() + _TIMEOUT
    # Direct HTTPSConnection neither follows redirects nor accepts cookies.
    client = HTTPSConnection(_HOST, timeout=_TIMEOUT)
    try:
        client.request("GET", _PATH + symbol, headers={"X-Auth-Token": key, "Accept": "application/json"})
        with client.getresponse() as response:
            if response.status in (401, 403):
                raise ValueError(_AUTH)
            if response.status == 429:
                raise ValueError(_BUSY)
            if response.status != 200:
                raise ValueError(_FAILED)
            raw = bytearray()
            while len(raw) <= _LIMIT:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError
                if client.sock is not None:
                    client.sock.settimeout(remaining)
                chunk = response.read1(min(16384, _LIMIT + 1 - len(raw)))
                if not chunk:
                    return json.loads(raw)
                raw.extend(chunk)
            raise ValueError(_FAILED)
    finally:
        client.close()


def _stamp(row):
    """Only the exchange's date and time identify a quote, never uptime or now."""
    day = str(row.get("hqDate", "")).strip().replace("/", "-")
    clock = str(row.get("hqTime", "")).strip()
    if re.fullmatch(r"[0-9]{8}", day):
        day = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    if re.fullmatch(r"[0-9]{5,6}", clock):
        clock = clock.zfill(6)
        clock = f"{clock[:2]}:{clock[2:4]}:{clock[4:]}"
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day) or not re.fullmatch(
            r"[0-9]{1,2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?", clock):
        return None
    try:
        local = datetime.strptime(day+" "+clock.split(".")[0], "%Y-%m-%d %H:%M:%S").replace(tzinfo=_BEIJING)
    except ValueError:
        return None
    if local.year < 1990 or local > datetime.now(_BEIJING):
        return None
    return local.strftime("%Y-%m-%d %H:%M:%S")


def _number(value):
    if type(value) not in (int, float, str):
        return None
    try:
        value = float(value)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and 0 < value < 1e15 else None


def _quote(payload, symbol):
    if not isinstance(payload, dict):
        raise ValueError(_EMPTY)
    code = str(payload.get("code"))
    if code in ("401", "403"):
        raise ValueError(_AUTH)
    if code == "429":
        raise ValueError(_BUSY)
    row = payload.get("data")
    if code != "0" or not isinstance(row, dict):
        raise ValueError(_EMPTY)
    if str(row.get("hqMarket")).lower() != "cn" or str(row.get("symbol")).lower() != symbol:
        raise ValueError(_EMPTY)
    if str(row.get("stopStatus")) not in ("00", "0"):
        raise ValueError(_STOP)
    price = _number(row.get("price"))
    stamp = _stamp(row)
    if not price or not stamp:
        raise ValueError(_EMPTY)
    # The API example does not specify if bare volume means lots or shares.
    # Never feed an unverified quantity to the simulator's matching engine.
    shares = None
    if row.get("volumeUnit") in ("股", "shares"):
        volume = _number(row.get("volume"))
        if volume and volume.is_integer():
            shares = int(volume)
    return dict(price=price, asof=stamp, prev=_number(row.get("preClose")),
                open=_number(row.get("openPrice")), high=_number(row.get("high")),
                low=_number(row.get("low")), amount=_number(row.get("amount")), volume=shares)


def fetch(key: str, codes: list[str]) -> dict:
    """A single stock per request. Do not fan out watchlists or retry paid calls."""
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,8192}", key):
        raise ValueError(_AUTH)
    if len(codes) != 1 or not isinstance(codes[0], str):
        return {}
    symbol = codes[0]
    if not re.fullmatch(r"sh[56][0-9]{5}|sz[013][0-9]{5}", symbol) or symbol.startswith("sz399"):
        return {}
    try:
        return {symbol: _quote(_query(key, symbol), symbol)}
    except Exception as exc:
        reason = str(exc) if type(exc) is ValueError and str(exc) in ERRORS else _FAILED
    # Discard all protocol messages and chained exceptions, even on bad JSON.
    raise ValueError(reason)
