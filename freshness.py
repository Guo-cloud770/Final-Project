"""Only time-verified, non-snapshot prices can contribute to execution."""
from datetime import datetime, timedelta, timezone
import math
import time
import sessions

MAX_AGE = 60
MANUAL_MAX_AGE = 20 * 60
BEIJING = timezone(timedelta(hours=8))


def eastern(wall):
    if sessions._ET is not None:
        return wall.replace(tzinfo=sessions._ET)
    else:
        # Windows without an installed IANA database. The current US DST rule
        # applies to the active trading calendar. Reject transition hours.
        march = datetime(wall.year, 3, 8, 2)
        november = datetime(wall.year, 11, 1, 2)
        start = march + timedelta(days=(6 - march.weekday()) % 7)
        end = november + timedelta(days=(6 - november.weekday()) % 7)
        if start <= wall < start+timedelta(hours=1) or end-timedelta(hours=1) <= wall < end:
            raise ValueError("ambiguous clock")
        return wall.replace(tzinfo=timezone(timedelta(hours=-4 if start <= wall < end else -5)))


def crypto_beijing(label, epoch=None):
    """Resolve an exchange instant. Older snapshots only have an Eastern label."""
    try:
        if epoch is not None:
            return datetime.fromtimestamp(epoch, BEIJING)
        wall = datetime.fromisoformat(label)
        if wall.tzinfo is None:
            wall = eastern(wall)
            if wall.utcoffset() != wall.replace(fold=1).utcoffset():
                return None  # A missing or repeated local hour needs an epoch.
        return wall.astimezone(BEIJING)
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def beijing_stamp(stamp, epoch=None):
    """Display an Eastern observation at its original precision, never shift a date key."""
    if not isinstance(stamp, str) or len(stamp) < 16:
        return ""
    value = crypto_beijing(stamp, epoch)
    if value is None:
        return ""
    return value.strftime("%Y-%m-%d %H:%M:%S" if len(stamp) >= 19 else "%Y-%m-%d %H:%M")


def beijing_hours(entry):
    """Regular hours for the stated trading date, even across a DST weekend."""
    if not entry.get("hours"):
        return ""
    day = entry["date"]
    clocks = []
    for clock in entry["hours"].split("–"):
        stamp = beijing_stamp(day+" "+clock)
        if not stamp:
            return ""
        clocks.append(("次日" if stamp[:10] > day else "") + stamp[11:16])
    return "–".join(clocks)


def beijing_session(session):
    """Translate only schedule instants. date and lastSession are trading-day IDs."""
    if not session or session.get("zone") != "美东时间":
        return session
    out = dict(session, zone="北京时间")
    if session.get("local"):
        out.setdefault("date", session["local"][:10])
    for key in ("local", "close", "regularClose", "nextOpen"):
        if session.get(key):
            out[key] = beijing_stamp(session[key], session.get("localEpoch") if key == "local" else None)
    if session.get("halfDay"):
        day = out["date"]
        for key in ("regularClose", "close"):
            if session.get(key) and out[key]:
                clock = ("次日" if out[key][:10] > day else "") + out[key][11:16]
                out["reason"] = out.get("reason", "").replace(session[key][11:16], clock)
    return out


def display_quote(q):
    """Add display clocks to API copies. Do not alter order, comparison or cache keys."""
    if not q or venue_for(q) not in ("US", "USOPT", "USFUT"):
        return q
    result = dict(q, beijingAsOf=beijing_stamp(q.get("asof"), q.get("epoch")))
    if q.get("session"):
        result["beijingSession"] = beijing_session(q["session"])
    if q.get("source"):
        result["source"] = q["source"].replace(" · 美东时间", "")
    return result


def venue_for(q):
    venue = q.get("market")
    if venue == "INDEX":
        sym = q.get("symbol","")
        if sym.startswith(("sh","sz","bj")):
            return "CN"
        if sym.startswith("idxHS"):
            return "HK"
        if sym in ("idxDJI","idxIXIC","idxSPX"):
            return "US"
        return None
    return venue if venue in ("CN","HK","US","CNOPT","CNFUT","USOPT","USFUT") else None


def _delayed_match(q, venue, session, ts, crypto):
    """The manual simulator can follow a delayed tape in its current session.

    This does not reclassify the feed as live. Alerts and agents still use stale.
    Session changes, closed markets and historical cache responses are excluded.
    """
    # Broad US futures hours are a reference calendar, not verified per
    # contract. Require both timestamps in its same regular open session.
    globex = venue == "USFUT" and not crypto
    if (not q.get("source") or not q.get("asof") or not session or not (session["verified"] or globex)
            or session["state"] != "open" or q.get("market") == "INDEX"
            or q.get("snapshot") or q.get("simulated")):
        return False
    volume = q.get("volume")
    if type(volume) not in (float, int) or not 0 <= volume < 2**63 or int(volume) != volume:
        return False
    instant = datetime.fromtimestamp(ts, timezone.utc)
    if crypto:
        trade = sessions.crypto_session(instant)
    elif venue == "US":
        trade = sessions.us_stock_session(instant)
    else:
        trade = sessions.status(venue, instant)
    if (not (trade["verified"] or globex) or trade["state"] != "open"
            or trade["local"] != q["asof"]):
        return False
    if crypto:
        return (trade["date"] == session["date"] and trade["close"] == session["close"]
                and q.get("tradeDay", trade["date"]) == trade["date"])
    if venue == "US":
        return (trade["date"] == session["date"] and trade["phase"] == session["phase"]
                and (trade["phase"] == "regular" or
                     bool(q.get("extendedPrint") and q.get("tradeDay") == session["date"]
                          and q.get("volumeScope") and volume > 0)))
    if venue == "USFUT":
        return trade["lastSession"] == session["lastSession"]
    return (trade["local"][:10] == session["local"][:10]
            and (trade["local"][11:16] < "13:00") == (session["local"][11:16] < "13:00"))


def annotate(q, now=None):
    if q is None:
        return None
    now = time.time() if now is None else now
    venue = venue_for(q)
    instant = datetime.fromtimestamp(now,timezone.utc)
    us_stock = q.get("market") == "US"
    crypto = venue == "USFUT" and q.get("symbol") in sessions.CRYPTO_FUTURES
    if crypto:
        session = sessions.crypto_session(instant)
    elif us_stock:
        session = sessions.us_stock_session(instant)
    else:
        session = sessions.status(venue, instant) if venue else None
    age = None
    try:
        if q.get("epoch"):
            ts = float(q["epoch"])
        else:
            wall = datetime.strptime(q["asof"], "%Y-%m-%d %H:%M:%S")
            if venue in ("CN","HK","CNFUT","CNOPT"):
                ts = wall.replace(tzinfo=BEIJING).timestamp()
            elif venue in ("US","USOPT","USFUT"):
                local = eastern(wall)
                # Crypto trades through US DST transitions. A repeated or
                # nonexistent local hour needs an explicit exchange epoch.
                if crypto and local.utcoffset() != local.replace(fold=1).utcoffset():
                    raise ValueError("ambiguous crypto quote clock")
                ts = local.timestamp()
            else:
                raise ValueError()
        diff = now - ts
        if math.isfinite(diff) and diff >= 0:
            age = math.ceil(diff)
    except (KeyError, ValueError, TypeError, OSError, OverflowError):
        pass
    stale = age is None or age > MAX_AGE or bool(q.get("snapshot") or q.get("simulated"))
    if session and session["verified"] and session["state"] in ("holiday","weekend"):
        stale = True
    if crypto and not stale:
        trade = sessions.crypto_session(datetime.fromtimestamp(ts,timezone.utc))
        if (not session["verified"] or session["state"] != "open" or trade["state"] != "open"
                or trade["date"] != session["date"] or q.get("tradeDay", trade["date"]) != trade["date"]):
            stale = True
    if us_stock and age is not None:
        trade = sessions.us_stock_session(datetime.fromtimestamp(ts,timezone.utc))
        if (not session["verified"] or session["state"] != "open" or trade["date"] != session["date"]
                or trade["phase"] != session["phase"]):
            stale = True
        if session["phase"] != "regular" and not (
                q.get("extendedPrint") and q.get("tradeDay")==session["date"]
                and q.get("volumeScope") and type(q.get("volume")) is int and q["volume"] > 0):
            stale = True
    lag = ""
    if session and session["state"] == "open" and age is not None and age > MAX_AGE and not q.get("snapshot"):
        lag = f"报价延迟 {age} 秒" if age < 120 else f"报价延迟 {age//60} 分钟 {age%60:02d} 秒"
        if age>=3600:
            lag = "报价超过 1 小时"
    if us_stock and session["state"]=="open" and session["phase"]!="regular" and not q.get("extendedPrint"):
        lag = session["label"]+"暂无可撮合报价"
    delayed = (age is not None and MAX_AGE < age <= MANUAL_MAX_AGE
               and _delayed_match(q, venue, session, ts, crypto))
    return {**q, "stale": stale, "delayedMatch": delayed,
            "ageSeconds": age, "lagLabel": lag, "session": session}
