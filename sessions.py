"""Offline exchange-local session labels. See CALENDAR.md for verified coverage and exceptions."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


try:
    _ET = ZoneInfo("America/New_York")
except ZoneInfoNotFoundError:
    _ET = None

_ASIA = timezone(timedelta(hours=8))
_GROUP = {"CN": "CN", "CNOPT": "CN", "CNFUT": "CN", "HK": "HK",
          "US": "US", "USOPT": "US", "USFUT": "USFUT"}
_ZONE = {"CN": "北京时间", "HK": "香港时间", "US": "美东时间", "USFUT": "美东时间"}
_YEARS = {"CN": (2026,), "HK": (2026, 2027), "US": (2026, 2027, 2028)}
_HOURS = {"CN": "09:30–11:30 / 13:00–15:00", "HK": "09:30–12:00 / 13:00–16:00",
          "US": "09:30–16:00"}
_CLOSE = {"CN": "15:00", "HK": "16:00", "US": "16:00"}
_HALF_END = {"HK": "12:00", "US": "13:00"}
CRYPTO_FUTURES = frozenset({"USFUT_BTC", "USFUT_MBT"})
_CRYPTO_SWITCH = datetime(2026, 5, 29, 17)  # First 7-day Globex roll, Eastern.


def _ranges(year, periods):
    result = {}
    for month, start, end, name in periods:
        for day in range(start, end + 1):
            result[date(year, month, day).isoformat()] = name
    return result


_HOLIDAYS = {
    "CN": _ranges(2026, [(1, 1, 3, "元旦"), (2, 15, 23, "春节"), (4, 4, 6, "清明节"),
                         (5, 1, 5, "劳动节"), (6, 19, 21, "端午节"), (9, 25, 27, "中秋节"),
                         (10, 1, 7, "国庆节")]),
    "HK": {
        "2026-01-01": "元旦", "2026-02-17": "农历年初一", "2026-02-18": "农历年初二",
        "2026-02-19": "农历年初三", "2026-04-03": "耶稣受难日", "2026-04-06": "清明节翌日",
        "2026-04-07": "复活节星期一翌日", "2026-05-01": "劳动节", "2026-05-25": "佛诞翌日",
        "2026-06-19": "端午节", "2026-07-01": "香港特别行政区成立纪念日", "2026-10-01": "国庆日",
        "2026-10-19": "重阳节翌日", "2026-12-25": "圣诞节",
        "2027-01-01": "元旦", "2027-02-08": "农历年初三", "2027-02-09": "农历年初四",
        "2027-03-26": "耶稣受难日", "2027-03-29": "复活节星期一", "2027-04-05": "清明节",
        "2027-05-13": "佛诞", "2027-06-09": "端午节", "2027-07-01": "香港特别行政区成立纪念日",
        "2027-09-16": "中秋节翌日", "2027-10-01": "国庆日", "2027-10-08": "重阳节",
        "2027-12-27": "圣诞节后首个工作日",
    },
    "US": {
        "2026-01-01": "元旦", "2026-01-19": "马丁·路德·金纪念日", "2026-02-16": "总统日",
        "2026-04-03": "耶稣受难日", "2026-05-25": "阵亡将士纪念日", "2026-06-19": "六月节",
        "2026-07-03": "独立日补休", "2026-09-07": "劳动节", "2026-11-26": "感恩节",
        "2026-12-25": "圣诞节", "2027-01-01": "元旦", "2027-01-18": "马丁·路德·金纪念日",
        "2027-02-15": "总统日", "2027-03-26": "耶稣受难日", "2027-05-31": "阵亡将士纪念日",
        "2027-06-18": "六月节补休", "2027-07-05": "独立日补休", "2027-09-06": "劳动节",
        "2027-11-25": "感恩节", "2027-12-24": "圣诞节补休",
        "2028-01-17": "马丁·路德·金纪念日", "2028-02-21": "总统日", "2028-04-14": "耶稣受难日",
        "2028-05-29": "阵亡将士纪念日", "2028-06-19": "六月节", "2028-07-04": "独立日",
        "2028-09-04": "劳动节", "2028-11-23": "感恩节", "2028-12-25": "圣诞节",
    },
}
_HALF = {
    "CN": {},
    "HK": {"2026-02-16": "农历除夕", "2026-12-24": "圣诞前夕", "2026-12-31": "元旦前夕",
           "2027-02-05": "农历除夕", "2027-12-24": "圣诞前夕", "2027-12-31": "元旦前夕"},
    "US": {"2026-11-27": "感恩节翌日", "2026-12-24": "圣诞前夕", "2027-11-26": "感恩节翌日",
           "2028-07-03": "独立日前夕", "2028-11-24": "感恩节翌日"},
}
# General days off are only a hint until the exchange publishes its own schedule.
_CN_CIVIL = _ranges(2027, [(1, 1, 3, "元旦"), (2, 5, 13, "春节"), (4, 3, 5, "清明节"),
                           (5, 1, 5, "劳动节"), (6, 9, 9, "端午节"), (9, 15, 15, "中秋节"),
                           (10, 1, 7, "国庆节")])
# CME holiday schedules differ across products. These windows must not be
# interpreted as blanket market closures or normal hours for all contracts.
_GLOBEX = {
    **_ranges(2026, [(1, 1, 2, "元旦"), (1, 18, 20, "马丁·路德·金纪念日"), (2, 15, 17, "总统日"),
                     (4, 2, 4, "耶稣受难日"), (5, 24, 26, "阵亡将士纪念日"), (6, 18, 19, "六月节"),
                     (7, 3, 5, "独立日"), (9, 6, 8, "劳动节"), (11, 26, 28, "感恩节"),
                     (12, 24, 26, "圣诞节"), (12, 31, 31, "元旦")]),
    **_ranges(2027, [(1, 1, 3, "元旦"), (1, 17, 19, "马丁·路德·金纪念日"), (2, 14, 16, "总统日"),
                     (3, 26, 28, "耶稣受难日"), (5, 30, 31, "阵亡将士纪念日"), (6, 1, 1, "阵亡将士纪念日"),
                     (6, 17, 18, "六月节"), (7, 4, 6, "独立日"), (9, 5, 7, "劳动节"),
                     (11, 24, 26, "感恩节"), (12, 24, 26, "圣诞节")]),
}


def _local(group, now):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("请提供带时区的时间")
    if group in ("CN", "HK"):
        return now.astimezone(_ASIA)
    utc = now.astimezone(timezone.utc)
    if group not in ("US", "USFUT"):
        return utc
    if _ET:
        return utc.astimezone(_ET)
    # UTC transition instants avoid ambiguity at a repeated local hour. This
    # fallback covers the supported years on Windows without system tzdata.
    march = datetime(utc.year, 3, 8, 7, tzinfo=timezone.utc)
    nov = datetime(utc.year, 11, 1, 6, tzinfo=timezone.utc)
    start = march + timedelta(days=(6 - march.weekday()) % 7)
    end = nov + timedelta(days=(6 - nov.weekday()) % 7)
    return utc.astimezone(timezone(timedelta(hours=-4 if start <= utc < end else -5)))


def _calendar_day(group, day):
    key = day.isoformat()
    if key in _HOLIDAYS[group]:
        return dict(date=key, state="holiday", label="节假日休市", reason=_HOLIDAYS[group][key], hours="")
    if day.weekday() >= 5:
        return dict(date=key, state="weekend", label="周末休市", reason="", hours="")
    if day.year not in _YEARS[group]:
        holiday = _CN_CIVIL.get(key) if group == "CN" else None
        reason = f"{holiday} · 交易所安排待核" if holiday else "该年度交易日历待核"
        return dict(date=key, state="unknown", label="日历待核", reason=reason, hours="")
    if key in _HALF[group]:
        return dict(date=key, state="half", label="半日交易", reason=_HALF[group][key],
                    hours="09:30–" + _HALF_END[group])
    return dict(date=key, state="open", label="正常交易", reason="", hours=_HOURS[group])


def market_time(market, now=None):
    """Current exchange-local wall time for a supported trading market."""
    return _local(_GROUP[market], now)


def trading_date_possible(market, day):
    return _calendar_day(_GROUP[market],day)["state"] not in ("holiday","weekend")


def equity_close(market, day):
    """Regular close on a verified trading day, in the local exchange clock."""
    group = _GROUP.get(market)
    if group not in _YEARS:
        return None
    state = _calendar_day(group, day)["state"]
    if state not in ("open", "half"):
        return None
    clock = _HALF_END[group] if state == "half" else _CLOSE[group]
    return datetime.fromisoformat(day.isoformat()+" "+clock)


def upcoming(market, now=None, days=14):
    """Calendar dates begin with the exchange's current local date, including closed days."""
    group = _GROUP.get(market)
    if group not in _YEARS:
        return []
    first = _local(group, now).date()
    return [_calendar_day(group, first + timedelta(days=i)) for i in range(days)]


def _adjacent(group, day, direction):
    for i in range(1, 32):
        candidate = day + timedelta(days=i * direction)
        if candidate == date(2025, 12, 31) and direction < 0:
            return candidate.isoformat()
        state = _calendar_day(group, candidate)["state"]
        if state == "unknown":
            return None
        if state in ("half", "open"):
            return candidate.isoformat()
    return None


def candle_boundary(venue, symbol, day):
    """Regular candle close and following trading date (exchange calendar)."""
    if venue == "USFUT":
        # Crypto clears at the same 17:00 boundary on business dates. Other
        # contracts can have special Globex sessions with no verified close.
        if not _crypto_business(day) or (symbol not in CRYPTO_FUTURES and day.isoformat() in _GLOBEX):
            return None, None
        close = datetime.combine(day, datetime.min.time()).replace(hour=17)
        return close, crypto_trade_day(close)
    close = equity_close(venue, day)
    if not close:
        return None, None
    if venue == "USOPT" and symbol.startswith(("USOPT_SPY_", "USOPT_QQQ_")):
        close += timedelta(minutes=15)
    following = _adjacent(_GROUP[venue], day, 1)
    return close, date.fromisoformat(following) if following else None


_US_STOCK_PHASES = (("overnight", "夜盘"), ("pre", "盘前"), ("regular", "常规"), ("post", "盘后"))


def us_stock_segments(day: date):
    """US stock chart windows, [start, end) minutes from 20:00 ET on the prior date.

    These are reference hours for eligible securities, never index or derivatives
    hours. See https://robinhood.com/us/en/support/articles/24hour-market/ for
    the overnight and early-close windows.
    """
    close = equity_close("US", day)
    if close is None:
        return []
    regular_end = (close.hour + 4) * 60 + close.minute
    limits = (0, 480, 810, regular_end, regular_end + 240)
    return [dict(name=name, start=start, end=end)
            for (_, name), start, end in zip(_US_STOCK_PHASES, limits, limits[1:])]


def us_stock_session(now=None):
    """Extended US stock clock. Only a verified next trading day opens at 20:00 ET."""
    local = _local("US", now)
    today = day = local.date()
    if local.hour >= 20:
        tomorrow = today + timedelta(days=1)
        if _calendar_day("US", tomorrow)["state"] in ("open", "half", "unknown"):
            day = tomorrow
    entry = _calendar_day("US", day)
    key = day.isoformat()
    state = entry["state"]
    verified = day.year in _YEARS["US"]
    result = dict(date=key, local=local.strftime("%Y-%m-%d %H:%M:%S"), zone=_ZONE["US"],
                  localEpoch=int(local.timestamp()),
                  state=state, phase="closed", label=entry["label"], reason=entry["reason"],
                  verified=verified, halfDay=state == "half", close=None, regularClose=None,
                  lastSession=None, nextOpen=None)
    if not verified:
        return result
    following = _adjacent("US", day, 1)
    if following:
        evening = date.fromisoformat(following) - timedelta(days=1)
        result["nextOpen"] = evening.isoformat() + " 20:00"
    segments = us_stock_segments(day)
    if not segments:
        result["lastSession"] = _adjacent("US", day, -1)
        return result

    start = datetime.combine(day - timedelta(days=1), datetime.min.time()).replace(hour=20)
    elapsed = (local.replace(tzinfo=None) - start) // timedelta(minutes=1)
    end = start + timedelta(minutes=segments[-1]["end"])
    regular = start + timedelta(minutes=segments[-2]["end"])
    result.update(lastSession=key, close=end.strftime("%Y-%m-%d %H:%M"),
                  regularClose=regular.strftime("%Y-%m-%d %H:%M"))
    if result["halfDay"]:
        result["reason"] += " · 13:00 常规收盘，17:00 盘后结束"
    for (phase, name), segment in zip(_US_STOCK_PHASES, segments):
        if segment["start"] <= elapsed < segment["end"]:
            return dict(result, state="open", phase=phase, label=name + "时段")
    return dict(result, state="closed", label="半日市已收盘" if result["halfDay"] else "已收盘")


# Standard CME Globex BTC and MBT, not TAS, BTIC, or crypto spot. All times
# below use Eastern wall clocks (one hour ahead of CME's Chicago time).
# https://www.cmegroup.com/markets/cryptocurrencies/bitcoin/bitcoin/specs
# https://www.cmegroup.com/globex/files/client-facing-cryptocurrency-futures-and-options-expansion-to-24-7-trading.pdf
def _crypto_business(day):
    # The CME non-business dates in the 2026/27 holiday schedules coincide
    # with these dates. The wider _GLOBEX caution windows are not holidays.
    return day.weekday() < 5 and day.isoformat() not in _HOLIDAYS["US"]


def crypto_trade_day(local: datetime) -> date:
    """CME clearing date for an Eastern wall time, including weekends."""
    day = local.date() + timedelta(days=int(local.hour >= 17))
    while not _crypto_business(day):
        day += timedelta(days=1)
    return day


def crypto_start(day: date) -> datetime:
    """First possible print of a business date, as a naive Eastern clock."""
    previous = day - timedelta(days=1)
    if previous < _CRYPTO_SWITCH.date():
        return datetime.combine(previous, datetime.min.time()).replace(hour=18)
    while not _crypto_business(previous):
        previous -= timedelta(days=1)
    return crypto_end(previous) + timedelta(minutes=2)


def crypto_end(day: date) -> datetime:
    """Exclusive end of a crypto trading date, as a naive Eastern clock."""
    return datetime.combine(day, datetime.min.time()).replace(hour=17)


def _crypto_pause(day):
    """Non-trading interval on this Eastern date, including pre-open."""
    if day.weekday() == 6:
        return None
    if day.weekday() == 5:
        start = datetime.combine(day, datetime.min.time()).replace(hour=3)
        return start, start + timedelta(hours=2)
    start = crypto_end(day)
    return start, start + timedelta(minutes=2)


def crypto_chart_window(instant):
    """Fixed Beijing display window, independent of CME clearing or DST."""
    if instant.tzinfo is None:
        raise ValueError("请提供带时区的时间")
    day = (instant.astimezone(_ASIA) - timedelta(hours=7)).date()
    start = datetime.combine(day, datetime.min.time(), _ASIA).replace(hour=7)
    return start, start + timedelta(hours=23)


def crypto_open(local: datetime) -> bool:
    """Scheduled trading window, independent of data availability."""
    wall = local.replace(tzinfo=None)
    if wall < _CRYPTO_SWITCH:
        return crypto_start(crypto_trade_day(wall)) <= wall < crypto_end(crypto_trade_day(wall))
    # A naive minute series must not acquire nonexistent spring-forward bars.
    if wall.month == 3 and wall.weekday() == 6 and 8 <= wall.day <= 14 and wall.hour == 2:
        return False
    pause = _crypto_pause(wall.date())
    return not pause or not (pause[0] <= wall < pause[1])


def crypto_session(now=None):
    """Seven-day Globex status; trading date and calendar date can differ."""
    local = _local("USFUT", now)
    wall = local.replace(tzinfo=None)
    day = crypto_trade_day(wall)
    if wall < _CRYPTO_SWITCH:
        return dict(status("USFUT", now), date=day.isoformat())
    result = dict(zone=_ZONE["USFUT"], local=wall.isoformat(" ", timespec="seconds"),
                  localEpoch=int(local.timestamp()),
                  date=day.isoformat(), halfDay=False, nextOpen=None, lastSession=None, close=None)
    if day.year not in (2026, 2027):
        return dict(result, verified=False, state="unknown", label="日历待核", reason="该年度 CME 交易日历待核")
    opened = crypto_open(wall)
    for offset in range(3):
        pause = _crypto_pause(wall.date() + timedelta(days=offset))
        if pause and pause[1] > wall:
            break
    holiday = _HOLIDAYS["US"].get(wall.date().isoformat())
    reason = ("CME 七日制" + (" · " + holiday if holiday else "") + " · 清算交易日 " + day.isoformat())
    last = day if wall >= crypto_start(day) else wall.date()
    return dict(result, verified=True, state="open" if opened else "break",
                label="加密期货交易中" if opened else "维护休市", reason=reason,
                lastSession=last.isoformat(), close=pause[0].strftime("%Y-%m-%d %H:%M"),
                nextOpen=pause[1].strftime("%Y-%m-%d %H:%M"))


def _globex(local, result):
    day = local.date()
    key = day.isoformat()
    holiday = _GLOBEX.get(key)
    if holiday or day.year not in (2026, 2027):
        reason = f"{holiday}特别安排，交易时间依合约而异" if holiday else "该年度期货日历待核"
        return dict(result, label="节日时段待核" if holiday else "日历待核", reason=reason)
    weekday, hour = day.weekday(), local.hour
    if weekday == 5 or (weekday == 4 and hour >= 17) or (weekday == 6 and hour < 18):
        last = day - timedelta(days=weekday-4)
        next_day = last + timedelta(days=2)
        state, label = "weekend", "周末休市"
    else:
        last = day + timedelta(days=int(hour >= 18))
        next_day = last if last.weekday() < 4 else last + timedelta(days=2)
        state, label = ("break", "结算休市") if hour == 17 else ("open", "常规交易时段")
    # All times are schedules for the broad group, never confirmations of a
    # particular futures contract. Do not project through a holiday window.
    if next_day.isoformat() not in _GLOBEX and next_day.year in (2026, 2027):
        result["nextOpen"] = next_day.isoformat() + " 18:00"
    if last.isoformat() not in _GLOBEX:
        result["lastSession"] = last.isoformat()
    return dict(result, state=state, label=label, reason="CME 常规时段参考，以具体合约为准")


def status(market, now=None):
    """Describe regular hours only. The clock never substitutes for a quote timestamp."""
    if market in CRYPTO_FUTURES:
        return crypto_session(now)
    group = _GROUP.get(market)
    local = _local(group, now)
    day = local.date()
    today, hhmm = day.isoformat(), local.strftime("%H:%M")
    result = dict(state="unknown", label="时段待核", reason="暂无统一交易日历", verified=False,
                  local=local.strftime("%Y-%m-%d %H:%M:%S"), zone=_ZONE.get(group, "UTC"),
                  nextOpen=None, lastSession=None, halfDay=False, close=None)
    if group in ("US", "USFUT"):
        result["localEpoch"] = int(local.timestamp())
    if group == "USFUT":
        return _globex(local, result)
    if group is None:
        return result
    entry = _calendar_day(group, day)
    state, label, reason = entry["state"], entry["label"], entry["reason"]
    result["verified"] = day.year in _YEARS[group]
    if state == "unknown":
        return dict(result, label=label, reason=reason)
    next_day = _adjacent(group, day, 1)
    result["nextOpen"] = next_day + " 09:30" if next_day else None
    result["lastSession"] = _adjacent(group, day, -1)
    if state in ("holiday", "weekend"):
        return dict(result, state=state, label=label, reason=reason or "周末无常规交易")
    half = state == "half"
    close = _HALF_END[group] if half else _CLOSE[group]
    result.update(halfDay=half, close=today + " " + close)
    if hhmm >= "09:30":
        result["lastSession"] = today
    if hhmm < "09:30":
        state, label = "pre", "半日市盘前" if half else "未开盘"
        result["nextOpen"] = today + " 09:30"
    elif hhmm >= close:
        state, label = "closed", "半日市已收盘" if half else "已收盘"
    elif ((group == "CN" and "11:30" <= hhmm < "13:00") or
          (group == "HK" and "12:00" <= hhmm < "13:00")):
        state, label = "break", "午间休市"
        result["nextOpen"] = today + " 13:00"
    else:
        state, label = "open", "半日交易中" if half else "交易中"
    if half:
        reason = f"{reason} · {close} 常规交易结束"
    if market == "USOPT":
        reason = (reason + " · " if reason else "") + "部分期权交易时间不同"
    if group == "HK" and close <= hhmm < ("12:10" if half else "16:10"):
        reason = (reason + " · " if reason else "") + "部分证券仍可能处于收市竞价"
    return dict(result, state=state, label=label, reason=reason)
