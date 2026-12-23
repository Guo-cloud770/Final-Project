"""Plot observations on the trading clock, independently of sample density."""
from datetime import date, datetime, timedelta, timezone
import math

from freshness import BEIJING, MANUAL_MAX_AGE, crypto_beijing, venue_for
import sessions

# Backup regular clock for international index series when the feed describes
# a different day's session. When available the dated provider window wins.
_INDEX_HOURS = {
    "idxN225": [(540,690),(750,930)], "idxFTSE": [(480,990)],
    "idxDAX": [(540,1050)], "idxCAC": [(540,1050)], "idxKS11": [(540,930)],
    "idxAXJO": [(600,972)], "idxBSESN": [(555,930)], "idxGSPTSE": [(570,960)],
}


def _wall(value):
    try:
        return datetime.fromisoformat(value).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _period_key(day, period):
    if period == "week":
        return day.isocalendar()[:2]
    if period == "month":
        return day.year, day.month
    return day


def _trading_day(quote, wall):
    if quote.get("symbol") in sessions.CRYPTO_FUTURES:
        return sessions.crypto_trade_day(wall)
    if quote.get("market") == "USFUT":
        return (wall+timedelta(hours=6)).date()
    if quote.get("market") == "US":
        return (wall+timedelta(hours=4)).date()
    return wall.date()


def candle_clock(quote):
    """Determine which open candles a real quote can update, in exchange time."""
    session = quote.get("session") or {}
    venue = venue_for(quote)
    price, age = quote.get("price"), quote.get("ageSeconds")
    stamp, now = _wall(quote.get("asof")), _wall(session.get("local"))
    if (not venue or not stamp or not now or stamp > now or age is None
            or quote.get("snapshot") or quote.get("simulated") or quote.get("expired")
            or type(price) not in (int, float) or not math.isfinite(price) or price <= 0):
        return {}
    day = _trading_day(quote, stamp)
    if quote.get("tradeDay") and quote["tradeDay"] != day.isoformat():
        return {}
    close, following = sessions.candle_boundary(venue, quote.get("symbol", ""), day)
    # Do not roll a stale intraday print into a more recent published bar.
    # A closing quote can still be the latest on a weekend or a holiday.
    if not close or (age > MANUAL_MAX_AGE and
                     (stamp < close or (session.get("lastSession") or "") > day.isoformat())):
        return {}
    periods = []
    if now < close:
        periods.append("day")
    for period in ("week", "month"):
        key = _period_key(day, period)
        if now < close or (following and _period_key(following, period) == key
                           and _period_key(_trading_day(quote, now), period) == key):
            periods.append(period)
    return dict(candleDay=day.isoformat(), livePeriods=periods)


def display_candles(bars, quote, period):
    """Overlay only the last, unfinished candle. Cached OHLC and volumes stay intact."""
    if (not bars or period not in quote.get("livePeriods", ())
            or bars[0].get("snapshot") or bars[-1].get("snapshot")):
        return bars
    last = bars[-1]
    prior = _wall(last.get("time"))
    day = date.fromisoformat(quote["candleDay"])
    if (not prior or prior.date() > day or _period_key(prior.date(), period) != _period_key(day, period)
            or any(type(last.get(k)) not in (float,int) or not math.isfinite(last[k]) or last[k] <= 0
                   for k in ("open","high","low","close"))):
        return bars
    price = quote["price"]
    marked = dict(last, time=day.isoformat(), forming=True, quoteAsOf=quote["asof"],
                  close=price, high=max(price,last["high"]), low=min(price,last["low"]))
    return [*bars[:-1], marked]


def aggregate_daily(bars, period):
    """Group ordered daily candles using the last observed trading day as label."""
    grouped = []
    previous = None
    for bar in bars:
        day = datetime.fromisoformat(bar["time"])
        key = _period_key(day, period)
        if key != previous:
            previous = key
            grouped.append(dict(bar))
            continue
        candle = grouped[-1]
        candle.update(time=bar["time"], close=bar["close"],
                      high=max(candle["high"], bar["high"]), low=min(candle["low"], bar["low"]))
        for field in ("volume", "amount"):
            if field in candle:
                a, b = candle[field], bar.get(field)
                candle[field] = a+b if a is not None and b is not None else None
    return grouped


def five_day_points(quote, bars, now=None):
    """Filter future-labelled minute bars in the venue's own wall clock."""
    venue = venue_for(quote)
    if venue:
        cutoff = sessions.market_time(venue, now).replace(tzinfo=None)
    else:
        cutoff = _wall(quote.get("asof"))
    if not cutoff:
        return []
    return [b for b in bars if (t := _wall(b.get("time"))) and t <= cutoff]


def beijing_chart(quote, bars, axis):
    """Project US observations and their clock to Beijing without moving the prices."""
    venue = venue_for(quote)
    if venue not in ("US", "USOPT", "USFUT") or (axis and axis.get("cryptoDate")):
        return bars, axis
    result, offsets = [], []
    for i, bar in enumerate(bars):
        label = bar.get("exchangeTime") or bar.get("time")
        stamp = crypto_beijing(label, bar.get("epoch"))
        wall = _wall(label)
        if stamp is None or wall is None:
            continue
        trade_day = _trading_day(quote, wall)
        row = dict(bar, exchangeTime=label, tradeDay=trade_day.isoformat(),
                   time=stamp.strftime("%Y-%m-%d %H:%M:%S" if len(label)>16 else "%Y-%m-%d %H:%M"))
        if row.get("source"):
            row["source"] = row["source"].replace(" · 美东时间", "")
        result.append(row)
        if axis:
            offsets.append(axis["offsets"][i])
    if not axis or axis.get("zone") == "北京时间":
        return result, axis
    if axis.get("segments"):
        # Empty charts also have a complete clock before the first print.
        origin = datetime.fromisoformat(axis["date"]) - timedelta(hours=4)
    elif result:
        origin = _wall(result[0]["exchangeTime"]) - timedelta(minutes=offsets[0])
    else:
        return [], None
    start = crypto_beijing(origin.isoformat(" "))
    if not start:
        return result, None
    minutes = axis["minutes"]
    end = start + timedelta(minutes=minutes)
    marks = {m for m, _ in axis["ticks"]}
    midnight = 1440 - (start.hour*60 + start.minute)
    if midnight < minutes:
        marks.add(midnight)
    ticks = []
    for m in sorted(marks):
        when = start + timedelta(minutes=m)
        prefix = "次日" if m in (midnight,minutes) and when.date() > start.date() else ""
        ticks.append([m, prefix + when.strftime("%H:%M")])
    return result, dict(axis, offsets=offsets, zone="北京时间", ticks=ticks,
                        start=start.strftime("%Y-%m-%d %H:%M"), end=end.strftime("%Y-%m-%d %H:%M"))


def _hours(venue, symbol, day, custom):
    """Durations in exchange-local minutes. Both boundary prints are allowed."""
    if venue == "USFUT":
        # Regular overnight reference, starting on the prior calendar day.
        return [(1080, 1440 + 1020)]
    if venue in ("CN", "CNOPT", "CNFUT"):
        return [(570, 690), (780, 900)]
    if venue in ("HK", "US", "USOPT"):
        close = sessions.equity_close(venue, day)
        end = close.hour * 60 + close.minute if close else 960
        if venue == "HK":
            return [(570, 720)] + ([(780, end)] if end > 780 else [])
        if venue == "USOPT" and symbol.startswith(("USOPT_SPY_", "USOPT_QQQ_")):
            end += 15
        return [(570, end)]
    return custom


def _clock(minute):
    return f"{minute // 60 % 24:02d}:{minute % 60:02d}"


def _ticks(intervals):
    result = []
    offset = 0
    for start, end in intervals:
        if result:
            result[-1][1] += "/" + _clock(start)
        else:
            result.append([0, _clock(start)])
        length = end - start
        step = 240 if length > 900 else 120 if length > 420 else 90 if length >= 300 else 60
        for elapsed in range(step, length - 35, step):
            result.append([offset + elapsed, _clock(start + elapsed)])
        offset += length
        result.append([offset, _clock(end)])
    return result


def _offset(minute, intervals):
    elapsed = 0
    for start, end in intervals:
        if start <= minute <= end:
            return elapsed + minute - start
        elapsed += end - start
    return None


def us_chart(quote, bars, now=None, *, active_day=False):
    """One US stock trading date runs from the previous evening, not midnight."""
    current = sessions.market_time("US",now).replace(tzinfo=None)
    session = sessions.us_stock_session(now)
    points = {}
    for bar in bars:
        stamp = _wall(bar.get("time"))
        price = bar.get("close")
        if (stamp and stamp <= current and isinstance(price,(float,int))
                and math.isfinite(price) and price > 0):
            points[stamp]=bar
    stamp = _wall(quote.get("asof"))
    price = quote.get("price")
    if (stamp and stamp <= current and not quote.get("snapshot") and not quote.get("simulated")
            and isinstance(price,(float,int)) and math.isfinite(price) and price>0
            and (not points or stamp > max(points))):
        points[stamp]=dict(time=stamp.isoformat(" ",timespec="seconds"),close=price,volume=None,
                           open=None,high=None,low=None,amount=None,quoteOnly=True)
    day = None
    if active_day and session["state"] == "open":
        day = datetime.fromisoformat(session["date"]).date()
    if day is None:
        for t in sorted(points,reverse=True):
            candidate = (t+timedelta(hours=4)).date()
            if sessions.us_stock_segments(candidate):
                day=candidate
                break
    if day is None:
        day=datetime.fromisoformat(session["lastSession"] or session["date"]).date()
    parts=sessions.us_stock_segments(day)
    if not parts:
        return [],None
    origin=datetime.combine(day,datetime.min.time())-timedelta(hours=4)
    end=parts[-1]["end"]
    marks=[0,240,480,660,810,parts[3]["start"],end]
    ticks=[[m,_clock(m+1200)] for m in marks]
    out,offsets=[],[]
    for t in sorted(points):
        position=(t-origin).total_seconds()/60
        if 0 <= position < end:
            offsets.append(position)
            out.append(points[t])
    return out,dict(minutes=end,ticks=ticks,offsets=offsets,segments=parts,
                    date=day.isoformat(),maxGap=2)


def _crypto_chart(quote, bars, now, *, active_day=False):
    """Fixed 07:00–06:00 Beijing display clock; the CME clock still governs trading."""
    current = sessions.market_time("USFUT", now).astimezone(BEIJING)
    stamp = crypto_beijing(quote.get("asof"), quote.get("epoch"))
    anchor = current
    if not active_day and quote.get("snapshot"):
        # An explicitly offline snapshot uses its own Beijing window.
        if stamp and stamp <= current:
            anchor = stamp
        else:
            anchor = max((t for row in bars if (t := crypto_beijing(row.get("time"), row.get("epoch")))
                          and t <= current), default=current)
    start, end = sessions.crypto_chart_window(anchor)

    def is_open(t):
        return sessions.crypto_open(sessions.market_time("USFUT", t))

    def valid(t, p):
        return (t and start <= t <= end and t <= current and type(p) in (int, float)
                and math.isfinite(p) and p > 0 and is_open(t))

    points = {}
    for row in bars:
        label = row.get("exchangeTime") or row.get("time")
        t = crypto_beijing(label, row.get("epoch"))
        if valid(t, row.get("close")):
            fmt = "%Y-%m-%d %H:%M:%S" if len(label) > 16 else "%Y-%m-%d %H:%M"
            points[t] = dict(row, time=t.strftime(fmt), exchangeTime=label)
    price = quote.get("price")
    if (not quote.get("snapshot") and not quote.get("simulated") and valid(stamp, price)
            and (not points or stamp > max(points))):
        points[stamp] = dict(time=stamp.strftime("%Y-%m-%d %H:%M:%S"), exchangeTime=quote["asof"],
                             close=price, open=None, high=None, low=None, amount=None,
                             volume=None, quoteOnly=True)

    # Connect adjacent prints across quiet periods, never through maintenance.
    times = sorted(points)
    breaks = []
    minute = timedelta(minutes=1)
    for i, (left, right) in enumerate(zip(times, times[1:]), 1):
        gap = right - left
        if gap > 30 * minute or any(not is_open(left + n * minute)
                                    for n in range(1, gap // minute + 1)):
            breaks.append(i)
    offsets = [(t - start) / minute for t in times]
    ticks = [[m, ("次日" if m in (1020, 1380) else "") + _clock(420 + m)]
             for m in (0, 180, 360, 540, 720, 900, 1020, 1200, 1380)]
    return [points[t] for t in times], dict(minutes=1380, ticks=ticks, offsets=offsets,
                                             cryptoDate=start.date().isoformat(), zone="北京时间",
                                             breaks=breaks)


def chart(quote, bars, now=None, *, active_day=False):
    """Return a filtered copy and matching coordinates. Never pad price or volume."""
    if quote.get("market") == "US":
        return us_chart(quote,bars,now,active_day=active_day)
    if quote.get("symbol") in sessions.CRYPTO_FUTURES:
        return _crypto_chart(quote, bars, now, active_day=active_day)
    venue = venue_for(quote)
    symbol = quote.get("symbol","")
    stamp = _wall(quote.get("asof"))
    # Other global indices use the exchange boundaries supplied with the series.
    first = bars[0] if bars else {}
    custom = first.get("regularHours") or _INDEX_HOURS.get(symbol)
    if venue:
        current = sessions.market_time(venue, now).replace(tzinfo=None)
    elif first.get("exchangeOffset") is not None:
        zone = timezone(timedelta(seconds=first["exchangeOffset"]))
        current = (now or datetime.now(timezone.utc)).astimezone(zone).replace(tzinfo=None)
    else:
        # Without a market clock, use only the time range already confirmed by
        # the source. Never substitute the computer's local timezone.
        current = stamp or datetime.min
    shift = timedelta(hours=18 if venue == "USFUT" else 0)
    rows = []
    for bar in bars:
        when = _wall(bar.get("time"))
        price = bar.get("close")
        if (when and when <= current and isinstance(price, (int,float))
                and math.isfinite(price) and price > 0):
            rows.append((when, bar))
    rows.sort(key=lambda pair:pair[0])
    if not venue and not custom:
        return [b for _,b in rows], None
    # Derive the session from a valid trade, not a premarket, weekend or
    # after-hours timestamp. Leave an older chart intact until the next print.
    def trading_day(t):
        return (t - shift).date()

    def valid_day(t):
        day = trading_day(t)
        windows = _hours(venue,symbol,day,custom)
        minute = (t-datetime.combine(day,datetime.min.time())).total_seconds()/60
        return _offset(minute,windows) is not None

    day = next((trading_day(t) for t,_ in reversed(rows) if valid_day(t)), None)
    price = quote.get("price")
    live = (stamp and stamp <= current and not quote.get("snapshot") and not quote.get("simulated")
            and isinstance(price, (int,float)) and math.isfinite(price) and price > 0 and valid_day(stamp))
    if live and venue and venue != "USFUT":
        live = sessions.trading_date_possible(venue, stamp.date())
    if live and (day is None or trading_day(stamp) > day):
        day = trading_day(stamp)
    if day is None:
        day = trading_day(stamp or current)
    origin = datetime.combine(day, datetime.min.time())
    intervals = _hours(venue, symbol, day, custom)
    ticks = _ticks(intervals)
    minutes = ticks[-1][0]
    out, offsets = [], []
    for when, bar in rows:
        position = _offset((when-origin).total_seconds()/60, intervals)
        if position is None:
            continue
        if out and bar["time"] == out[-1]["time"]:
            out[-1] = bar
            continue
        out.append(bar)
        offsets.append(position)

    # A still-forming minute sometimes carries the *next* clock label. Place
    # the actual quote at its exchange timestamp, never at that future label.
    if live:
        pos = _offset((stamp-origin).total_seconds()/60, intervals)
        if pos is not None and (not offsets or pos > offsets[-1]):
            out.append(dict(time=stamp.isoformat(" ", timespec="seconds"), close=price,
                            volume=None, amount=None, open=None, high=None, low=None, quoteOnly=True))
            offsets.append(pos)
    return out, dict(minutes=minutes, ticks=ticks, offsets=offsets)
