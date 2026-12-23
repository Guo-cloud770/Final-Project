"""Private position history. Only fills and accepted marks can start or end a cycle."""
import json
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
import math

from freshness import BEIJING, beijing_stamp
import intraday
import sessions


def init(db):
    # Preserve all recorded quotes. Previous releases replaced observations
    # within a minute, including extrema that can matter to liquidation.
    migrate = any(c[1]=="minute" and c[5] for c in db.execute("PRAGMA table_info(sim_marks)"))
    if migrate:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        db.execute("ALTER TABLE sim_marks RENAME TO sim_minute_marks")
    for sql in (
        """CREATE TABLE IF NOT EXISTS sim_cycles(
            id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, symbol TEXT NOT NULL,
            revision INTEGER NOT NULL, holding TEXT NOT NULL, stamp TEXT NOT NULL,
            verified TEXT NOT NULL, ended TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
            net TEXT DEFAULT '0', fees TEXT DEFAULT '0', adjustment TEXT NOT NULL DEFAULT '0')""",
        "CREATE UNIQUE INDEX IF NOT EXISTS sim_open_cycle ON sim_cycles(uid,symbol) WHERE ended=''",
        "CREATE INDEX IF NOT EXISTS sim_cycle_history ON sim_cycles(uid,ended,id)",
        "CREATE INDEX IF NOT EXISTS sim_cycle_symbol ON sim_cycles(uid,symbol,id)",
        "CREATE INDEX IF NOT EXISTS sim_order_symbol ON sim_orders(uid,symbol,id)",
        """CREATE TABLE IF NOT EXISTS sim_marks(
            uid INTEGER NOT NULL, cycle INTEGER NOT NULL REFERENCES sim_cycles(id) ON DELETE CASCADE,
            minute TEXT NOT NULL, revision INTEGER NOT NULL, stamp TEXT NOT NULL, price TEXT NOT NULL,
            qty INTEGER NOT NULL, cost TEXT NOT NULL, margin TEXT NOT NULL, source TEXT NOT NULL,
            backfilled INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(cycle,stamp,revision))""",
        "CREATE INDEX IF NOT EXISTS sim_mark_minutes ON sim_marks(cycle,minute,revision)",
        """CREATE TABLE IF NOT EXISTS sim_position_events(
            id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, cycle INTEGER NOT NULL REFERENCES sim_cycles(id)
            ON DELETE CASCADE, details TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS sim_cycle_events ON sim_position_events(cycle,id)",
    ):
        db.execute(sql)
    if migrate:
        db.execute("INSERT INTO sim_marks SELECT * FROM sim_minute_marks")
        db.execute("DROP TABLE sim_minute_marks")


def erase(db, uid):
    # Also work with legacy databases opened without PRAGMA foreign_keys.
    for table in ("sim_marks", "sim_position_events"):
        db.execute(f"DELETE FROM {table} WHERE cycle IN (SELECT id FROM sim_cycles WHERE uid=?)", (uid,))
    db.execute("DELETE FROM sim_cycles WHERE uid=?", (uid,))


def beijing(market, stamp, epoch=None):
    if not stamp:
        return ""
    if market.startswith("US"):
        return beijing_stamp(stamp, epoch)
    return stamp


def active(db, uid, symbol):
    return db.execute("SELECT * FROM sim_cycles WHERE uid=? AND symbol=? AND ended=''",
                      (uid, symbol)).fetchone()


def truncate_revision(db, uid, symbol, stamp):
    run = active(db, uid, symbol)
    if run and stamp and run["stamp"] > stamp:
        db.execute("DELETE FROM sim_marks WHERE cycle=? AND revision=? AND stamp>?",
                   (run["id"],run["revision"],stamp))


def existing_totals(db, uid, p):
    with localcontext() as ctx:
        ctx.prec = 50
        return _reconcile(db, uid, p)


def _reconcile(db, uid, p):
    """Reconcile only an unambiguous, still-open pre-upgrade order sequence."""
    qty, net, fees, cost = 0, Decimal(0), Decimal(0), Decimal(0)
    opened = "buy" if p["side"] == "long" else "short"
    closed = "sell" if p["side"] == "long" else "cover"
    orders = db.execute("""SELECT updated,created,side,filled_qty,filled_amount,realized,fee,reason,
                                   status,multiplier,multiplier_divisor,qty
        FROM sim_orders WHERE uid=? AND symbol=? AND filled_qty>0 ORDER BY updated DESC,id DESC""",
        (uid, p["symbol"]))
    sequence = []
    for updated, created, side, size, amount, realized, fee, reason, status, mult, divisor, requested in orders:
        if (side not in (opened,closed) or reason == "爆仓强平" or not Decimal(amount)
                or (status == "pending" and size >= requested) or mult <= 0 or divisor <= 0
                or (mult, divisor) != (p["multiplier"], p["multiplier_divisor"])):
            break
        qty += size if side==opened else -size
        net += Decimal(realized)
        fees += Decimal(fee)
        # Recover the exact sum of released bases from the recorded net cash
        # flows. Repeating average-cost rounding once per order loses precision
        # when that order filled in multiple lots.
        gross = Decimal(realized) + Decimal(fee)
        if side == opened:
            if gross:
                break
            cost += Decimal(amount)
        else:
            sign = 1 if side == "sell" else -1
            cost -= Decimal(amount) - sign * gross * divisor / mult
        sequence.append((side,size,updated,created,status))
        if qty == p["qty"]:
            if cost != Decimal(p["cost"]):
                break
            earlier = next(orders, None)
            if earlier and earlier[0] > min(row[3] for row in sequence):
                break
            held, prior, prior_close = 0, "", ""
            for direction, count, end, start, state in reversed(sequence):
                if start < prior_close:
                    return None, None
                if direction == opened:
                    held += count
                elif count < held:
                    # A single closing order reserves its entire quantity on
                    # submission. While pending it cannot have taken the holding
                    # to zero, even if earlier buys were cancelled in between.
                    if start < prior and not (state == "pending" and all(
                            r[0] == opened and r[3] <= start for r in sequence[1:])):
                        return None, None
                    held -= count
                    prior_close = end
                else:
                    return None, None
                prior = end
            if held == p["qty"]:
                return str(net), str(fees)
            break
    return None, None


def remember(db, uid, p, view, margin, now, quote=None, *, changed=False):
    """Keep each distinct exchange timestamp and each change of basis."""
    prior = active(db, uid, p["symbol"])
    revision = prior["revision"] + int(changed) if prior else 1
    quote = quote or {}
    stamp = beijing(p["market"], p["mark_asof"], quote.get("epoch")
                    if quote.get("asof") == p["mark_asof"] else None)
    verified = now if quote and not quote.get("snapshot") and not p["simulated"] else ""
    if prior and not changed and stamp == prior["stamp"]:
        if verified and verified != prior["verified"]:
            db.execute("UPDATE sim_cycles SET verified=? WHERE id=?", (verified, prior["id"]))
        return
    payload = json.dumps(view, ensure_ascii=False, separators=(",", ":"))
    if prior:
        cycle = prior["id"]
        db.execute("UPDATE sim_cycles SET revision=?,holding=?,stamp=?,verified=? WHERE id=?",
                   (revision, payload, stamp, verified, cycle))
    else:
        net, fees = ("0","0") if changed else existing_totals(db,uid,p)
        cycle = db.execute("""INSERT INTO sim_cycles(uid,symbol,revision,holding,stamp,verified,net,fees)
                             VALUES(?,?,?,?,?,?,?,?)""", (uid,p["symbol"],revision,payload,stamp,verified,net,fees)).lastrowid
    if not stamp or p["simulated"]:
        return
    db.execute("""INSERT OR REPLACE INTO sim_marks(uid,cycle,minute,revision,stamp,price,qty,cost,margin,source)
                  VALUES(?,?,?,?,?,?,?,?,?,?)""", (uid, cycle, stamp[:16], revision, stamp, p["price"],
                  p["qty"], p["cost"], str(margin), quote.get("source") or "持仓估值"))


def supplement_mark(db,uid,p,margin,stamp,price,source):
    run=active(db,uid,p["symbol"])
    if run:
        db.execute("""INSERT OR IGNORE INTO sim_marks
                      (uid,cycle,minute,revision,stamp,price,qty,cost,margin,source,backfilled)
                      VALUES(?,?,?,?,?,?,?,?,?,?,1)""",
                   (uid,run["id"],stamp[:16],run["revision"],stamp,str(price),p["qty"],
                    p["cost"],str(margin),source))


def closing_mark(db,uid,view,stamp):
    db.execute("UPDATE sim_cycles SET stamp=?,holding=? WHERE uid=? AND symbol=? AND ended=''",
               (stamp,json.dumps(view,ensure_ascii=False,separators=(",",":")),uid,view["symbol"]))


def trade_marker(order, event):
    """An execution belongs to the local exchange candle, even across midnight in China."""
    stamp=event.get("asof") or event["time"]
    market, symbol=order["market"], order["symbol"]
    try:
        instant=datetime.fromisoformat(stamp).replace(tzinfo=BEIJING)
    except (TypeError,ValueError):
        stamp=event["time"]
        instant=datetime.fromisoformat(stamp).replace(tzinfo=BEIJING)
    local=sessions.market_time(market,instant).replace(tzinfo=None)
    day=intraday._trading_day(dict(market=market,symbol=symbol),local)
    return dict(time=stamp,kind=event["kind"],price=event["price"],qty=event["qty"],
                symbol=symbol,side=order["side"],orderId=order["id"],tradingDay=day.isoformat(),
                remainingQty=event.get("remainingQty"),backfilled=bool(event.get("backfilled")),
                aggregate=bool(event.get("aggregate")))


def trade_markers(db,uid,symbol,cycle=None,since=""):
    """Return private, per-fill annotations, never mutate shared market payloads."""
    orders={o["id"]:o for o in db.execute("""SELECT id,market,symbol,side,filled_qty,filled_amount,
        price,updated,reason FROM sim_orders WHERE uid=? AND symbol=? AND filled_qty>0""",(uid,symbol))}
    if not orders:
        return []
    out=[]
    totals={}
    for row in db.execute("""SELECT e.details,e.cycle FROM sim_position_events e
        JOIN sim_cycles c ON c.id=e.cycle WHERE c.uid=? AND e.uid=? AND c.symbol=?
        ORDER BY e.id""",(uid,uid,symbol)):
        event=json.loads(row[0])
        order=orders.get(event.get("orderId"))
        if not order or not event.get("price") or not event.get("qty"):
            continue
        size,amount=totals.get(order["id"],(0,Decimal(0)))
        totals[order["id"]]=(size+event["qty"],amount+Decimal(str(event["price"]))*event["qty"])
        if cycle is None or row[1]==cycle:
            out.append(trade_marker(order,event))
    if cycle is None:
        # Before per-fill records existed, the ledger kept an average and an
        # order update time. Label these separately. Never duplicate later fills.
        for oid,order in orders.items():
            known,amount=totals.get(oid,(0,Decimal(0)))
            missing=order["filled_qty"]-known
            if missing<=0:
                continue
            price=(Decimal(order["filled_amount"])-amount)/missing if known else order["price"]
            if not price or Decimal(price)<=0:
                continue
            kind="爆仓强平" if order["reason"]=="爆仓强平" else "历史汇总"
            out.append(trade_marker(order,dict(time=order["updated"],qty=missing,price=float(price),
                                               kind=kind,aggregate=True)))
    return sorted((m for m in out if m["time"]>=since),key=lambda m:m["time"])


def record(db, uid, symbol, event, reason="", net=0, fee=0, credit=0):
    run = active(db, uid, symbol)
    if not run:
        raise ValueError("缺少模拟持仓记录")
    db.execute("INSERT INTO sim_position_events(uid,cycle,details) VALUES(?,?,?)",
               (uid,run["id"], json.dumps(event, ensure_ascii=False, separators=(",", ":"))))
    total = str(Decimal(run["net"]) + net) if run["net"] is not None else None
    fees = str(Decimal(run["fees"]) + fee) if run["fees"] is not None else None
    adjustment=str(Decimal(run["adjustment"])+credit)
    db.execute("UPDATE sim_cycles SET ended=?,reason=?,net=?,fees=?,adjustment=? WHERE id=?",
               (event["time"] if reason else "", reason, total, fees, adjustment, run["id"]))
    return run["id"]


def settle_floor(db, fills, difference):
    """Attribute only the account's write-off, proportionally to forced losses."""
    losses = [(cycle,-net) for cycle,net in fills if net < 0]
    if not difference or not losses:
        return
    left = difference
    total = sum(loss for _,loss in losses)
    for i, (cycle, loss) in enumerate(losses):
        part = left if i==len(losses)-1 else difference * loss / total
        db.execute("UPDATE sim_cycles SET adjustment=? WHERE id=?", (str(part),cycle))
        left -= part


def _view(run, now, reserved):
    item = json.loads(run["holding"])
    item.setdefault("marginMode","cross")
    closed = bool(run["ended"])
    stale = not closed and (not run["verified"] or run["verified"] < (now - timedelta(seconds=20)).isoformat(" "))
    def money(n):
        return float(Decimal(n).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)) if n is not None else None
    settled = closed and run["reason"] != "账户重置" and run["net"] is not None
    final = money(Decimal(run["net"]) + Decimal(run["adjustment"])) if settled else None
    return dict(item, cycle=str(run["id"]), revision=run["revision"], closed=closed, stale=stale,
                finalNet=final, feesPaid=money(run["fees"]), settlementAdjustment=money(run["adjustment"]),
                closedAt=run["ended"], closeReason=run["reason"], asof=run["stamp"],
                available=0 if closed else max(0, item["qty"] - reserved.get(run["symbol"], 0)))


def _point(row, sign, multiplier):
    price, qty = Decimal(row["price"]), row["qty"]
    cost, margin = Decimal(row["cost"]), Decimal(row["margin"])
    pnl = (price * qty - cost) * sign * multiplier
    def number(value, unit=".01"):
        return float(value.quantize(Decimal(unit), rounding=ROUND_HALF_UP))
    return dict(time=row["stamp"], price=float(price), qty=qty, avg=number(cost / qty, ".00000001"),
                margin=number(margin), pnl=number(pnl), pct=number(pnl * 100 / margin),
                revision=row["revision"], backfilled=bool(row["backfilled"]), source=row["source"])


def _gaps(rows, cutoff):
    previous = None
    for row in rows:
        if row["backfilled"]:
            continue
        if previous and row["revision"] == previous["revision"] and row["minute"] >= cutoff:
            delta = datetime.fromisoformat(row["minute"]) - datetime.fromisoformat(previous["minute"])
            if delta > timedelta(minutes=1):
                yield previous, row
        previous = row


def _supplement(db, uid, cycle, gaps, observations):
    """Only between actual marks of the same position revision. No extrapolation."""
    inserts = []
    index = 0
    for obs in observations:
        minute = obs["time"][:16]
        while index < len(gaps) and minute >= gaps[index][1]["minute"]:
            index += 1
        if index == len(gaps):
            break
        left, right = gaps[index]
        price = obs["price"]
        if (left["minute"] < minute < right["minute"] and type(price) in (float,int)
                and math.isfinite(price) and 0 < price <= 10**9):
            inserts.append((uid, cycle, minute, left["revision"], obs["time"], str(price), left["qty"],
                            left["cost"], left["margin"], obs["source"]))
    before=db.total_changes
    db.executemany("""INSERT OR IGNORE INTO sim_marks
        (uid,cycle,minute,revision,stamp,price,qty,cost,margin,source,backfilled)
        SELECT ?,?,?,?,?,?,?,?,?,?,1 WHERE NOT EXISTS (
            SELECT 1 FROM sim_marks WHERE cycle=? AND minute=? AND revision=?)""",
        (row+row[1:4] for row in inserts))
    return db.total_changes>before


def read(db, uid, symbol, cycle, period, now, history=None):
    """Return a consistent local view. history is a non-blocking cache lookup."""
    periods = {"today":1, "5d":5, "30d":30,"all":0}
    if period not in periods:
        raise ValueError("不支持的持仓周期")
    today = now.date()
    now = now.replace(tzinfo=None, microsecond=0)
    since = lambda days: (today - timedelta(days=days-1)).isoformat() if days else ""
    reserved = dict(db.execute("""SELECT symbol,SUM(qty-filled_qty) FROM sim_orders
        WHERE uid=? AND status='pending' AND side IN ('sell','cover') GROUP BY symbol""", (uid,)))
    runs = db.execute("""SELECT * FROM sim_cycles WHERE uid=?
                       ORDER BY (ended='') DESC, ended DESC, id DESC""", (uid,))
    views = [_view(r, now, reserved) for r in runs]
    chosen = next((item for item in views if (not symbol or symbol==item["symbol"])
                   and (not cycle or cycle==item["cycle"])), None)
    result = dict(positions=[p for p in views if not p["closed"]],
                  closedPositions=[p for p in views if p["closed"]], position=chosen,
                  symbol=chosen["symbol"] if chosen else symbol, points=[],events=[],trades=[],range=period)
    if not chosen:
        return result
    cid = int(chosen["cycle"])
    result["trades"]=trade_markers(db,uid,chosen["symbol"],cid,since(periods[period]))
    events = db.execute("SELECT details FROM sim_position_events WHERE cycle=? ORDER BY id DESC LIMIT 100",(cid,))
    result["events"] = [json.loads(e[0]) for e in events][::-1]
    def samples():
        return db.execute("SELECT * FROM sim_marks WHERE cycle=? AND stamp>=? ORDER BY stamp,revision",
                          (cid, since(periods[period]))).fetchall()
    rows = samples()
    if rows and history and not chosen["simulated"]:
        previous = db.execute("""SELECT * FROM sim_marks WHERE cycle=? AND minute<? AND backfilled=0
                               ORDER BY stamp DESC, revision DESC LIMIT 1""",
                              (cid, since(periods[period]))).fetchone()
        gaps = list(_gaps([previous,*rows] if previous else rows, ""))
        if gaps:
            observations = history(chosen["symbol"])
            if observations and _supplement(db, uid, cid, gaps, observations):
                rows = samples()
    with localcontext() as ctx:
        ctx.prec = 50
        sign = 1 if chosen["side"] == "long" else -1
        multiplier = Decimal(str(chosen["multiplier"]))
        result["points"] = [_point(r, sign, multiplier) for r in rows]
    return result
