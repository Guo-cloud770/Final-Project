"""Per-wallet funding rounds and immutable equity checkpoints, in Beijing time."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, localcontext
import json
import math

import position_trend

ZERO = Decimal(0)


def init(db):
    for sql in (
        """CREATE TABLE IF NOT EXISTS sim_funding(
            id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, market TEXT NOT NULL,
            started TEXT NOT NULL, ended TEXT NOT NULL DEFAULT '', initial INTEGER NOT NULL,
            reason TEXT NOT NULL DEFAULT '', incomplete INTEGER NOT NULL DEFAULT 0,
            pending INTEGER NOT NULL DEFAULT 0, review_from TEXT NOT NULL DEFAULT '',
            review_after TEXT NOT NULL DEFAULT '', audit_note TEXT NOT NULL DEFAULT '')""",
        "CREATE UNIQUE INDEX IF NOT EXISTS sim_funding_open ON sim_funding(uid,market) WHERE ended=''",
        "CREATE INDEX IF NOT EXISTS sim_funding_owner ON sim_funding(uid,id)",
        """CREATE TABLE IF NOT EXISTS sim_equity(
            id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, run INTEGER NOT NULL REFERENCES sim_funding(id) ON DELETE CASCADE,
            stamp TEXT NOT NULL, realized TEXT NOT NULL, floating TEXT NOT NULL, kind TEXT NOT NULL,
            source TEXT NOT NULL, backfilled INTEGER NOT NULL DEFAULT 0, broken INTEGER NOT NULL DEFAULT 0,
            trades TEXT NOT NULL DEFAULT '[]')""",
        "CREATE INDEX IF NOT EXISTS sim_equity_clock ON sim_equity(run,stamp,id)",
        """CREATE TABLE IF NOT EXISTS sim_intervals(
            id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, run INTEGER NOT NULL REFERENCES sim_funding(id) ON DELETE CASCADE,
            start TEXT NOT NULL, finish TEXT NOT NULL, realized TEXT NOT NULL, holdings TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS sim_intervals_run ON sim_intervals(run)",
    ):
        db.execute(sql)
    if not any(c[1]=="trades" for c in db.execute("PRAGMA table_info(sim_equity)")):
        db.execute("ALTER TABLE sim_equity ADD COLUMN trades TEXT NOT NULL DEFAULT '[]'")
    if not any(c[1]=="audit_note" for c in db.execute("PRAGMA table_info(sim_funding)")):
        db.execute("ALTER TABLE sim_funding ADD COLUMN audit_note TEXT NOT NULL DEFAULT ''")


def erase(db, uid):
    for table in ("sim_equity","sim_intervals"):
        db.execute(f"DELETE FROM {table} WHERE run IN (SELECT id FROM sim_funding WHERE uid=?)",(uid,))
    db.execute("DELETE FROM sim_funding WHERE uid=?", (uid,))


def current(db, uid, market):
    return db.execute("SELECT id FROM sim_funding WHERE uid=? AND market=? AND ended=''",
                      (uid, market)).fetchone()[0]


def begin(db, uid, market, initial, stamp, reason=""):
    if reason:
        db.execute("""UPDATE sim_funding SET ended=?,reason=CASE WHEN reason='' THEN ? ELSE reason END,
            pending=0 WHERE uid=? AND market=? AND ended=''""", (stamp,reason,uid,market))
    run = db.execute("INSERT INTO sim_funding(uid,market,initial,started) VALUES(?,?,?,?)",
                     (uid,market,initial,stamp)).lastrowid
    point(db, run, stamp, ZERO, ZERO, "初始资金", reason or "开通账户")
    return run


def point(db, run, stamp, realized, floating, kind, source, backfill=False, broken=False):
    db.execute("""INSERT INTO sim_equity(uid,run,stamp,realized,floating,kind,source,backfilled,broken)
        SELECT uid,id,?,?,?,?,?,?,? FROM sim_funding WHERE id=?""",
        (stamp,str(realized),str(floating),kind,source,int(backfill),int(broken),run))


def latest(db, run):
    return db.execute("""SELECT stamp, realized, floating, kind FROM sim_equity WHERE run=?
        ORDER BY stamp DESC,id DESC LIMIT 1""",(run,)).fetchone()


def incomplete(db, run):
    db.execute("UPDATE sim_funding SET incomplete=1 WHERE id=? AND incomplete=0", (run,))


def checkpoint(db, uid, market, stamp, realized, floating, kind, source, *, backfill=False, broken=False, trades=None):
    run = current(db,uid,market)
    prev = latest(db,run)
    # Never backdate a fill to before its funding or the previous change of basis.
    if prev[0] > stamp:
        stamp = prev[0]
    if (kind == "估值" and prev[0] == stamp and Decimal(prev[1]) == realized
            and Decimal(prev[2]) == floating):
        return
    point(db,run,stamp,realized,floating,kind,source,backfill,broken)
    if trades:
        db.execute("UPDATE sim_equity SET trades=? WHERE id=last_insert_rowid() AND run=?",
                   (json.dumps(trades,ensure_ascii=False,separators=(",",":")),run))
    if kind in ("成交","爆仓强平","逐仓强平","账户重置"):
        db.execute("UPDATE sim_funding SET review_from='',review_after='' WHERE id=?",(run,))
    if kind == "爆仓强平":
        db.execute("UPDATE sim_funding SET reason=?,pending=0 WHERE id=?",(kind,run))


def public_minutes(symbol, since):
    """Nonblocking. None means a requested download has not finished yet."""
    import market
    if market.OFFLINE:
        return []
    key = ("equity-minutes",symbol,since[:10],since[11:13])
    previous = market._get(key,allow_old=True)
    def load():
        try:
            rows=market.position_minutes(symbol,since=since[:13]+":00:00")
        except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, AttributeError):
            rows=[]
        return dict(rows=rows,failures=0 if rows else (previous or {}).get("failures",0)+1)
    market._schedule(key, load, lambda result: 60 if result["rows"] else 8)
    item = market._get(key)
    return item["rows"] if item and item["failures"]!=1 else None


def aligned(symbols, start, end, history):
    """Only an observed price for *every* open instrument can prove a margin event."""
    feeds = {s: history(s,start) for s in symbols}
    if any(rows is None for rows in feeds.values()):
        return None
    by_symbol = {}
    for symbol, rows in feeds.items():
        prices = by_symbol[symbol] = {}
        for row in rows:
            if (not isinstance(row,dict) or row.get("snapshot") or row.get("simulated")
                    or row.get("symbol",symbol) != symbol):
                continue
            t, price = row.get("time"), row.get("price")
            if (not isinstance(t,str) or len(t)!=19 or not start < t < end or t[:16] <= start[:16]
                    or type(price) not in (int,float) or not math.isfinite(price) or not 0 < price <= 10**9):
                continue
            try:
                if datetime.fromisoformat(t).isoformat(" ") != t:
                    continue
            except ValueError:
                continue
            prices[t] = (Decimal(str(price)), str(row.get("source") or "公开分钟"))
    common = set.intersection(*(set(data) for data in by_symbol.values())) if by_symbol else set()
    return [(t,{s: data[t] for s,data in by_symbol.items()}) for t in sorted(common)]


def gap(left, right):
    return datetime.fromisoformat(right)-datetime.fromisoformat(left) > timedelta(seconds=90)


def floating_at(holdings, prices):
    return sum(((prices[s][0]*p["qty"] - Decimal(p["cost"])) *
                (1 if p["side"]=="long" else -1) * p["multiplier"] / p["multiplier_divisor"]
                for s,p in holdings.items()), ZERO)


def sources(prices):
    return "、".join(sorted({row[1] for row in prices.values()})) + " · 分钟补录"


def save_interval(db,run,start,finish,realized,holdings):
    if not holdings or finish <= start or not gap(start,finish):
        return
    data = {s:{k:p[k] for k in ("qty","cost","side","multiplier","multiplier_divisor")}
            for s,p in holdings.items()}
    db.execute("""INSERT INTO sim_intervals(uid,run,start,finish,realized,holdings)
        SELECT uid,id,?,?,?,? FROM sim_funding WHERE id=?""",
        (start,finish,str(realized),json.dumps(data,separators=(",",":")),run))


def seed(db, now):
    """Only create a round once. Old ledgers lack a complete sequence of fills."""
    wallets = db.execute("""SELECT uid,market,initial,realized,locked_day FROM sim_wallets w
        WHERE NOT EXISTS(SELECT 1 FROM sim_funding f WHERE f.uid=w.uid AND f.market=w.market
        AND f.ended='')""").fetchall()
    if not wallets:
        return
    users = db.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone()
    for uid,market,initial,net,locked in wallets:
        born = None
        if users and any(c[1]=="created" for c in db.execute("PRAGMA table_info(users)")):
            row = db.execute("SELECT created FROM users WHERE id=?", (uid,)).fetchone()
            if row and type(row[0]) is int and 0 < row[0] < 10**10:
                born = datetime.fromtimestamp(row[0], timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
        with localcontext() as ctx:
            ctx.prec=50
            _seed_round(db,uid,market,initial,Decimal(net),locked,born,now)


def _seed_round(db,uid,market,initial,net,locked,born,now):
    def rows(table,extra):
        cursor = db.execute(f"SELECT * FROM {table} WHERE uid=? AND market=? "+extra,(uid,market))
        fields = [f[0] for f in cursor.description]
        return [dict(zip(fields,row)) for row in cursor]
    positions = {p["symbol"]:p for p in rows("sim_positions","")}
    orders = rows("sim_orders","AND filled_qty>0 ORDER BY created,id")
    marks = {s:position_trend.beijing(market,p["mark_asof"]) for s,p in positions.items()}
    end = max(marks.values(),default="") or (orders[-1]["updated"] if orders else now)
    start = min(born or now, orders[0]["created"] if orders else now, end)
    run = begin(db,uid,market,initial,start)
    if not orders and not positions and not net and not locked:
        return
    # Aggregate-only records certify the state *between* disjoint order
    # windows. An update time may be a cancellation, not a fill timestamp.
    incomplete(db,run)
    held, realized, windows = {}, ZERO, []
    boundary = start
    valid = True
    for order in orders:
        if order["simulated"] or order["reason"] in ("爆仓强平","账户重置") or not Decimal(order["filled_amount"]):
            valid = False
            break
        if order["created"] > boundary and held:
            windows.append((boundary,order["created"],realized,{s:p.copy() for s,p in held.items()}))
        boundary = max(boundary,order["updated"])
        symbol = order["symbol"]
        side = "long" if order["side"] in ("buy","sell") else "short"
        p = held.setdefault(symbol,dict(side=side,qty=0,cost=ZERO,multiplier=order["multiplier"],
                                        multiplier_divisor=order["multiplier_divisor"]))
        if p["side"] != side or (p["multiplier"],p["multiplier_divisor"]) != (order["multiplier"],order["multiplier_divisor"]):
            valid=False
            break
        amount = Decimal(order["filled_amount"])
        realized += Decimal(order["realized"])
        if order["side"] in ("buy","short"):
            p["qty"] += order["filled_qty"]
            p["cost"] += amount
        else:
            p["qty"] -= order["filled_qty"]
            gross = Decimal(order["realized"])+Decimal(order["fee"])
            p["cost"] -= amount - (1 if side=="long" else -1)*gross*p["multiplier_divisor"]/p["multiplier"]
            if p["qty"]<0 or (p["qty"]==0 and p["cost"]):
                valid=False
                break
            if not p["qty"]:
                del held[symbol]
    if valid and realized==net and held.keys()==positions.keys() and all(
            p["qty"]==positions[s]["qty"] and p["cost"]==Decimal(positions[s]["cost"])
            and p["side"]==positions[s]["side"] for s,p in held.items()):
        for left,right,cash,portfolio in windows+[(boundary,end,net,held)]:
            for p in portfolio.values():
                p["cost"] = str(p["cost"])
            save_interval(db,run,left,min(right,end),cash,portfolio)
    else:
        # An older reset may have no funding timestamp. Do not merge past
        # rounds or infer a date from an unrelated order.
        db.execute("UPDATE sim_funding SET started=? WHERE id=?",(end,run))
        db.execute("UPDATE sim_equity SET stamp=? WHERE run=?", (end,run))
    prices={s:(Decimal(p["price"]),"旧账估值") for s,p in positions.items()}
    floating=floating_at(positions,prices)
    checkpoint(db,uid,market,end,net,floating,"爆仓强平" if locked else "估值","升级前账本",broken=True)


def _legacy_points(db,run,history):
    if not history:
        return False
    rows=db.execute("SELECT * FROM sim_intervals WHERE run=? ORDER BY start",(run,)).fetchall()
    if not rows:
        return False
    cache={}
    def lookup(symbol, start):
        if symbol not in cache:
            cache[symbol]=history(symbol,rows[0]["start"])
        return cache[symbol]
    waiting=False
    for span in rows:
        holdings=json.loads(span["holdings"])
        observations=aligned(holdings,span["start"],span["finish"],lookup)
        if observations is None:
            waiting=True
            continue
        if not observations:
            continue
        prev=None
        for stamp, prices in observations:
            point(db,run,stamp,span["realized"],floating_at(holdings,prices),"估值",sources(prices),
                  True,prev is None or gap(prev,stamp))
            prev=stamp
        db.execute("DELETE FROM sim_intervals WHERE id=?", (span["id"],))
    return waiting


def restore_intervals(db, uid):
    """Recover legacy windows even when the chart isn't open."""
    runs=db.execute("SELECT DISTINCT run FROM sim_intervals WHERE uid=?", (uid,)).fetchall()
    pending=False
    with localcontext() as ctx:
        ctx.prec=50
        for row in runs:
            if _legacy_points(db,row[0],public_minutes):
                pending=True
    return pending


def _money(value):
    return float(value.quantize(Decimal(".01"),rounding=ROUND_HALF_UP))


def _display(row, initial, prev):
    realized, floating = Decimal(row["realized"]), Decimal(row["floating"])
    pnl=realized+floating
    broken=bool(row["broken"]) or bool(prev and gap(prev,row["stamp"]) and row["kind"]!="爆仓强平")
    return dict(time=row["stamp"], equity=_money(initial+pnl),pnl=_money(pnl),
                pct=_money(pnl*100/initial),realized=_money(realized),unrealized=_money(floating),
                kind=row["kind"],source=row["source"],backfilled=bool(row["backfilled"]),breakBefore=broken,
                trades=json.loads(row["trades"]))


def read(db,uid,market,run,period,now,config,history=None):
    if period not in ("today","5d","30d","all") or (market and market not in config):
        raise ValueError("不支持的账户或周期")
    rows=db.execute("""SELECT f.* FROM sim_funding f JOIN sim_wallets w
        ON w.uid=f.uid AND w.market=f.market WHERE f.uid=?
        ORDER BY (f.ended='') DESC, w.started DESC, f.started DESC, f.id DESC""",(uid,)).fetchall()
    def info(r):
        cfg=config[r["market"]]
        return dict(market=r["market"],name=cfg["name"],currency=cfg["currency"],run=str(r["id"]),
                    started=r["started"],ended=r["ended"],reason=r["reason"],initial=r["initial"])
    result=dict(scope="account",accounts=[info(r) for r in rows],account=None,points=[],range=period)
    selected=next((r for r in rows if (not market or r["market"]==market)
                   and (not run or str(r["id"])==run)),None)
    if selected is None:
        return result
    rid=selected["id"]
    cutoff="" if period=="all" else (now.date()-timedelta(days={"today":0,"5d":4,"30d":29}[period])).isoformat()
    with localcontext() as ctx:
        ctx.prec=50
        waiting=_legacy_points(db,rid,history)
        prev=""
        for row in db.execute("""SELECT * FROM sim_equity WHERE run=? AND stamp>=?
                                ORDER BY stamp,id""",(rid,cutoff)):
            item=_display(row,selected["initial"],prev)
            result["points"].append(item)
            prev=item["time"]
        if not prev:
            row=db.execute("SELECT * FROM sim_equity WHERE run=? ORDER BY stamp DESC,id DESC LIMIT 1",(rid,)).fetchone()
            item=_display(row,selected["initial"],"")
    result["account"]=dict(info(selected),**{k:item[k] for k in ("equity","pnl","pct","realized","unrealized")},
                           asof=item["time"],incomplete=bool(selected["incomplete"]),pending=bool(selected["pending"] or waiting),
                           liquidated=selected["reason"]=="爆仓强平",auditNote=selected["audit_note"])
    return result
