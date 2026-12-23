"""Matched, completed stock sessions only. Persist up to two days of public observations."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import threading

import sessions


_LOCK = threading.Lock()
_MINIMUM = 100
_NAMES = {"HK": "港股", "US": "美股"}


def _now():
    return datetime.now(timezone.utc)


def _bounds(group, day):
    # 00:00 UTC is 08:00 in HK. 05:00 UTC is 00:00 or 01:00 Eastern.
    # Asking before the open returns the actual preceding session, including
    # exchange holidays and half days, without assuming consecutive weekdays.
    before = datetime.fromisoformat(day).replace(hour=5 if group == "US" else 0, tzinfo=timezone.utc)
    session = sessions.status(group, before)
    if not session["verified"] or not session["close"]:
        return None
    close = datetime.fromisoformat(session["close"])
    # HKEX closing auction ends randomly between minute 8 and minute 10.
    earliest = close + timedelta(minutes=8 if group == "HK" else 0)
    complete = close + timedelta(minutes=10 if group == "HK" else 0)
    return earliest.isoformat(" "), complete.isoformat(" "), session["lastSession"]


def _observation(stamp, volume, amount, earliest, latest):
    if not isinstance(stamp, str) or not earliest <= stamp <= latest:
        return None
    try:
        if datetime.fromisoformat(stamp).isoformat(" ") != stamp:
            return None
        v, value = Decimal(str(volume)), Decimal(str(amount))
        if (not v.is_finite() or not value.is_finite() or not 0 < value < 10**22
                or not 0 < v < 10**18 or int(v) != v):
            return None
        return [stamp, int(v), str(value)]
    except (ValueError, InvalidOperation, OverflowError):
        return None


def _collect(group, day, rows, latest):
    bounds = _bounds(group, day)
    if not bounds or latest < bounds[0]:
        return None
    active, stocks = 0, {}
    for symbol, q in rows.items():
        if (not isinstance(q, dict) or q.get("simulated") or q.get("market", group) != group
                or not re.fullmatch(r"[A-Za-z0-9.]{2,24}", symbol)
                or not str(q.get("asof", "")).startswith(day)):
            continue
        try:
            volume = Decimal(str(q["volume"]))
            if not volume.is_finite() or volume <= 0:
                continue
        except (KeyError, InvalidOperation):
            continue
        active += 1
        stock = _observation(q["asof"], volume, q.get("amount"), bounds[0], latest)
        if stock:
            stocks[symbol] = stock
    if len(stocks) < _MINIMUM or len(stocks) * 10 < active * 9:
        return None
    return {"active": active, "stocks": stocks}


def _read(path, group):
    try:
        data = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or not 1 <= len(data) <= 2:
        raise ValueError
    for day, record in data.items():
        bounds = _bounds(group, day)
        stocks, active = record["stocks"], record["active"]
        if (not bounds or type(active) is not int or not isinstance(stocks, dict)
                or not _MINIMUM <= len(stocks) <= active or len(stocks)*10 < active*9):
            raise ValueError
        for symbol, point in stocks.items():
            if (not re.fullmatch(r"[A-Za-z0-9.]{2,24}", symbol)
                    or not isinstance(point, list) or len(point) != 3
                    or _observation(*point, bounds[0], day+" 23:59:59") != point):
                raise ValueError
    return data


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False)
    try:
        with tmp:
            json.dump(data, tmp, separators=(",", ":"), allow_nan=False)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _percent(diff, old):
    return float((Decimal(diff)*100 / old).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _result(group, current, prior):
    today, yesterday = current["stocks"], prior["stocks"]
    keys = today.keys() & yesterday.keys()
    if len(keys) < _MINIMUM or 10*len(keys) < 9*max(current["active"], prior["active"]):
        return None

    def total(values):
        return (max(values[s][0] for s in keys), sum(values[s][1] for s in keys),
                sum(Decimal(values[s][2]) for s in keys))

    stamp, shares, value = total(today)
    old_stamp, old_shares, old_value = total(yesterday)
    return dict(scope=f"{_NAMES[group]}两日共同成交样本（{len(keys):,} 只）",
                source="腾讯证券 · 个股收盘累计", asof=stamp, prevAsOf=old_stamp,
                date=stamp[:10], prevDate=old_stamp[:10], intraday=False, parts=[],
                sampleCount=len(keys), amount=float(value), prevAmount=float(old_value),
                amountDelta=float(value-old_value), amountPct=_percent(value-old_value, old_value),
                volume=shares, prevVolume=old_shares, volumeDelta=shares-old_shares,
                volumePct=_percent(shares-old_shares, old_shares))


def compare(folder, market, rows, asof, previous_rows):
    """Save one verified close and compare the identical symbols on adjacent exchange days."""
    if market not in _NAMES or not isinstance(asof, str) or not isinstance(rows, dict):
        return None
    try:
        stamp = datetime.fromisoformat(asof)
        if stamp.isoformat(" ") != asof:
            return None
        day = stamp.date().isoformat()
        bounds = _bounds(market, day)
        local = sessions.status(market, _now())["local"]
        if not bounds or local < max(bounds[1], asof):
            return None
        current = _collect(market, day, rows, asof)
        if not current:
            return None
        path = Path(folder) / ("close_" + market + ".json")
        prior_day = bounds[2]
        with _LOCK:
            data = _read(path, market)
            if data and day < max(data):
                return None
            if not data and prior_day and callable(previous_rows):
                seed = previous_rows()
                if isinstance(seed, dict):
                    prior = _collect(market, prior_day, seed, prior_day + " 23:59:59")
                    if prior:
                        data[prior_day] = prior
            old = data.get(day)
            if old:
                for symbol, point in old["stocks"].items():
                    latest = current["stocks"].get(symbol)
                    if latest is None or latest[0] < point[0]:
                        current["stocks"][symbol] = point
                current["active"] = max(current["active"], old["active"], len(current["stocks"]))
            if old != current:
                data[day] = current
                data = {key: data[key] for key in sorted(data)[-2:]}
                _write(path, data)
            return _result(market, current, data[prior_day]) if prior_day in data else None
    except (OSError, ValueError, InvalidOperation, OverflowError, TypeError, KeyError, AttributeError):
        return None
