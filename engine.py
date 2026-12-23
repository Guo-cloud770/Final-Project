"""Classroom paper trading. The caller provides quotes and owns the SQLite transaction.

Read quotes before opening a write transaction. Call state() or action() inside
BEGIN IMMEDIATE with sqlite3.Row as row_factory. All ledgers use Beijing dates.
"""

import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

import sessions
import position_trend
import equity_history
from freshness import MANUAL_MAX_AGE, MAX_AGE
from funds import COSTS_V1, execution_terms, fee_for, slipped


def _config(name, currency, tiers, max_leverage=1, lot=1):
    return dict(name=name, currency=currency, tiers=tiers, maxLeverage=max_leverage, lot=lot)


CONFIG = {
    "CN": _config("A股", "CNY", [50000, 200000, 500000, 1000000], lot=100),
    "US": _config("美股", "USD", [100000, 500000]),
    "HK": _config("港股", "HKD", [50000, 200000, 500000]),
    "CNOPT": _config("A股期权", "CNY", [500000, 1000000, 2000000], 500),
    "CNFUT": _config("A股期货", "CNY", [500000, 1000000], 9),
    "USOPT": _config("美股期权", "USD", [200000, 500000, 1000000, 2000000], 1250),
    "USFUT": _config("美股期货", "USD", [200000, 500000, 1000000, 2000000], 1250),
}
for _market, _cfg in CONFIG.items():
    _cfg["costs"] = COSTS_V1[_market]

_OPEN = {"buy": "long", "short": "short"}
_CLOSE = {"sell": "long", "cover": "short"}
_BEIJING = timezone(timedelta(hours=8))
_ZERO = Decimal("0")
_CENT = Decimal("0.01")
_TICK = Decimal("0.00000001")
_LEDGER_UNIT = Decimal("0.000000000001")


def _now():
    return datetime.now(_BEIJING)


def _money(value):
    return float(Decimal(value).quantize(_CENT, rounding=ROUND_HALF_UP))


def _price(value):
    return float(Decimal(value).quantize(_TICK, rounding=ROUND_HALF_UP))


def _integer(value, field, maximum=10**12):
    if not re.fullmatch("[0-9]{1,13}", str(value)) or not 0 < int(value) <= maximum:
        raise ValueError(f"{field}应为 1 至 {maximum} 的整数")
    return int(value)


def _tier(market, value):
    amount = _integer(value, "初始资金")
    if amount not in CONFIG[market]["tiers"]:
        raise ValueError("请选择该市场支持的资金档位")
    return amount


def _decimal_price(value, *, user_input=False):
    try:
        if user_input and not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,8})?", str(value)):
            raise ValueError
        number = Decimal(str(value))
        if number.is_finite() and _TICK <= number <= 10**9:
            return number.quantize(_TICK, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        pass
    raise ValueError("价格必须大于零，最多保留 8 位小数")


def _quote_multiplier(quote):
    """Only the micro Bitcoin future has a fractional unit in this catalogue."""
    symbol = quote["symbol"]
    value = quote.get("multiplier", 1)
    if symbol in ("USFUT_MBT", "USFUT_BTC"):
        expected = Decimal("0.1") if symbol == "USFUT_MBT" else Decimal(5)
        try:
            units = Decimal(str(value))
            if quote["market"] == "USFUT" and units.is_finite() and units == expected:
                return expected
        except InvalidOperation:
            pass
        raise ValueError("期货合约乘数无效")
    return Decimal(_integer(value, "合约乘数", 1000000))


def _units(row):
    # Store 0.1 as the integer ratio 1/10. Legacy integer multipliers have
    # denominator 1, so SQLite never has to store a binary floating-point unit.
    return Decimal(row["multiplier"]) / row["multiplier_divisor"]


def _public_multiplier(row):
    return row["multiplier"] if row["multiplier_divisor"] == 1 else float(_units(row))


def init(db):
    # Money is written as canonical decimal text to preserve fractional margins.
    for statement in (
        """CREATE TABLE IF NOT EXISTS sim_cards (
               uid INTEGER PRIMARY KEY, cards INTEGER NOT NULL DEFAULT 0,
               claim_day TEXT NOT NULL DEFAULT ''
           )""",
        """CREATE TABLE IF NOT EXISTS sim_wallets (
               uid INTEGER NOT NULL, market TEXT NOT NULL, initial INTEGER NOT NULL,
               realized TEXT NOT NULL DEFAULT '0', locked_day TEXT NOT NULL DEFAULT '',
               started INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(uid, market)
           )""",
        """CREATE TABLE IF NOT EXISTS sim_positions (
               uid INTEGER NOT NULL, market TEXT NOT NULL, symbol TEXT NOT NULL,
               code TEXT NOT NULL, name TEXT NOT NULL, side TEXT NOT NULL,
               qty INTEGER NOT NULL, leverage INTEGER NOT NULL, cost TEXT NOT NULL,
               price TEXT NOT NULL, simulated INTEGER NOT NULL,
               PRIMARY KEY(uid, symbol)
           )""",
        """CREATE TABLE IF NOT EXISTS sim_orders (
               id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,
               market TEXT NOT NULL, symbol TEXT NOT NULL, code TEXT NOT NULL,
               name TEXT NOT NULL, side TEXT NOT NULL, type TEXT NOT NULL,
               qty INTEGER NOT NULL, leverage INTEGER NOT NULL, limit_price TEXT,
               price TEXT, simulated INTEGER NOT NULL, status TEXT NOT NULL,
               created TEXT NOT NULL, updated TEXT NOT NULL,
               reason TEXT NOT NULL DEFAULT '', realized TEXT NOT NULL DEFAULT '0'
           )""",
        """CREATE TABLE IF NOT EXISTS sim_tape (
               uid INTEGER NOT NULL, symbol TEXT NOT NULL, asof TEXT NOT NULL,
               volume INTEGER NOT NULL, carry_id INTEGER NOT NULL DEFAULT 0,
               carry_qty INTEGER NOT NULL DEFAULT 0, carry_amount TEXT, volume_scope TEXT NOT NULL DEFAULT '',
               prior_scope TEXT NOT NULL DEFAULT '', prior_volume INTEGER NOT NULL DEFAULT 0,
               PRIMARY KEY(uid, symbol)
           )""",
        "CREATE INDEX IF NOT EXISTS sim_status ON sim_orders(uid,status,id)",
        "CREATE INDEX IF NOT EXISTS sim_history ON sim_orders(uid,id)",
    ):
        db.execute(statement)
    # Preserve an existing student's orders when upgrading the simulation.
    # Persist the selected mode and snapshot it on every order and position.
    # All pre-upgrade records used the shared wallet.
    for table in ("sim_wallets", "sim_positions", "sim_orders"):
        if not any(c[1]=="margin_mode" for c in db.execute(f"PRAGMA table_info({table})")):
            db.execute(f"""ALTER TABLE {table} ADD COLUMN margin_mode TEXT NOT NULL DEFAULT 'cross'
                           CHECK (margin_mode IN ('cross','isolated'))""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(sim_orders)")}
    for name, kind in {
        "filled_qty": "INTEGER NOT NULL DEFAULT 0", "filled_amount": "TEXT NOT NULL DEFAULT '0'",
        "last_price": "TEXT", "reference_price": "TEXT", "agent_budget": "TEXT",
        "volume_gated": "INTEGER NOT NULL DEFAULT 0", "multiplier": "INTEGER NOT NULL DEFAULT 1",
        "multiplier_divisor": "INTEGER NOT NULL DEFAULT 1",
        "cost_version": "INTEGER NOT NULL DEFAULT 0", "protection_price": "TEXT",
        "raw_amount": "TEXT NOT NULL DEFAULT '0'", "fee": "TEXT NOT NULL DEFAULT '0'",
        "settlement_adjustment":"TEXT NOT NULL DEFAULT '0'",
    }.items():
        if name not in columns:
            db.execute(f"ALTER TABLE sim_orders ADD COLUMN {name} {kind}")
    if "filled_qty" not in columns:
        db.execute("UPDATE sim_orders SET filled_qty=qty, last_price=price WHERE status='filled'")
        db.execute("UPDATE sim_orders SET volume_gated=1 WHERE simulated=0 AND status='pending'")
    position_columns = {row[1] for row in db.execute("PRAGMA table_info(sim_positions)")}
    if "mark_asof" not in position_columns:
        db.execute("ALTER TABLE sim_positions ADD COLUMN mark_asof TEXT NOT NULL DEFAULT ''")
    if "multiplier" not in position_columns:
        db.execute("ALTER TABLE sim_positions ADD COLUMN multiplier INTEGER NOT NULL DEFAULT 1")
    if "multiplier_divisor" not in position_columns:
        db.execute("ALTER TABLE sim_positions ADD COLUMN multiplier_divisor INTEGER NOT NULL DEFAULT 1")
    if "margin_basis" not in position_columns:
        # NULL preserves the single-rate formula for legacy and unmixed positions.
        db.execute("ALTER TABLE sim_positions ADD COLUMN margin_basis TEXT")
    for field in ("review_from","review_after","checked_through"):
        if field not in position_columns:
            db.execute(f"ALTER TABLE sim_positions ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
    tape_columns = {row[1] for row in db.execute("PRAGMA table_info(sim_tape)")}
    for name, kind in (("carry_amount", "TEXT"), ("carry_raw", "TEXT"),
                       ("volume_scope", "TEXT NOT NULL DEFAULT ''"),
                       ("prior_scope", "TEXT NOT NULL DEFAULT ''"),
                       ("prior_volume", "INTEGER NOT NULL DEFAULT 0")):
        if name not in tape_columns:
            db.execute(f"ALTER TABLE sim_tape ADD COLUMN {name} {kind}")
    position_trend.init(db)
    equity_history.init(db)
    # Retry unresolved legacy totals against the order ledger. Replace the
    # cumulative fields only, never post old cash flows a second time.
    unresolved = db.execute("""SELECT p.*,c.id AS cycle_id FROM sim_positions p JOIN sim_cycles c
        ON c.uid=p.uid AND c.symbol=p.symbol WHERE c.ended='' AND c.net IS NULL""")
    for row in unresolved.fetchall():
        p = dict(zip((f[0] for f in unresolved.description), row))
        net, fees = position_trend.existing_totals(db, p["uid"], p)
        if net is not None:
            db.execute("UPDATE sim_cycles SET net=?,fees=? WHERE id=? AND net IS NULL",
                       (net,fees,p["cycle_id"]))
    # A legacy holding has only its last confirmed mark. Do not invent the
    # earlier trajectory by applying its current quantity to past quotes.
    legacy = db.execute("""SELECT p.* FROM sim_positions p WHERE NOT EXISTS (
        SELECT 1 FROM sim_cycles c WHERE c.uid=p.uid AND c.symbol=p.symbol AND c.ended='')""")
    for row in legacy:
        p = dict(zip((f[0] for f in legacy.description), row))
        position_trend.remember(db, p["uid"], p, _position_view(p), _margin(p),
                                _now().strftime("%Y-%m-%d %H:%M:%S"))
    equity_history.seed(db, _now().strftime("%Y-%m-%d %H:%M:%S"))


def setup(db, uid, tiers=None):
    """Initialize all seven wallets. Repeated setup cannot reset an existing user."""
    if tiers is None:
        tiers = {}
    if not isinstance(tiers, dict) or not tiers.keys() <= CONFIG.keys():
        raise ValueError("资金档位中包含不支持的市场")
    wallets = [(uid, m, _tier(m, tiers.get(m, cfg["tiers"][0]))) for m, cfg in CONFIG.items()]
    db.execute("INSERT OR IGNORE INTO sim_cards(uid) VALUES (?)", (uid,))
    stamp = _now().strftime("%Y-%m-%d %H:%M:%S")
    for _, market, initial in wallets:
        if db.execute("INSERT OR IGNORE INTO sim_wallets(uid, market, initial) VALUES (?,?,?)",
                      (uid,market,initial)).rowcount:
            equity_history.begin(db,uid,market,initial,stamp)


def delete_portfolio(db, uid):
    """Erase the current simulated ledger inside the account-deletion transaction."""
    position_trend.erase(db, uid)
    equity_history.erase(db, uid)
    for table in ("sim_tape", "sim_positions", "sim_orders", "sim_wallets", "sim_cards"):
        db.execute(f"DELETE FROM {table} WHERE uid=?", (uid,))


def symbols(db, uid):
    rows = db.execute(
        """SELECT symbol FROM sim_positions WHERE uid=?
           UNION SELECT symbol FROM sim_orders WHERE uid=? AND status='pending'""", (uid, uid))
    return [row[0] for row in rows]


def pending_symbols(db, uid=None):
    """Only outstanding public orders require a trade-detail request."""
    query = "SELECT DISTINCT symbol FROM sim_orders WHERE status='pending' AND volume_gated=1"
    rows = db.execute(query) if uid is None else db.execute(query + " AND uid=?", (uid,))
    return {row[0] for row in rows}


def active_users(db):
    """Only these users need a background quote update or a midnight unlock."""
    rows = db.execute(
        """SELECT uid FROM sim_positions
           UNION SELECT uid FROM sim_orders WHERE status='pending'
           UNION SELECT uid FROM sim_wallets WHERE locked_day<>''""")
    return [row[0] for row in rows]


def _pnl(position):
    diff = Decimal(position["price"]) * position["qty"] - Decimal(position["cost"])
    return (diff if position["side"] == "long" else -diff) * _units(position)


def _margin(position):
    if position.get("margin_basis") is not None:
        return Decimal(position["margin_basis"])
    return Decimal(position["cost"]) * _units(position) / position["leverage"]


def _isolated_breach(position):
    return _money(_margin(position) + _pnl(position)) <= 0


def _position_view(p):
    pnl, margin = _pnl(p), _margin(p)
    mixed = p.get("margin_basis") is not None
    effective = _price(Decimal(p["cost"]) * _units(p) / margin) if mixed else p["leverage"]
    return dict(market=p["market"], symbol=p["symbol"], code=p["code"], name=p["name"],
                marginMode=p.get("margin_mode","cross"),
                side=p["side"], qty=p["qty"], leverage=p["leverage"], margin=_money(margin),
                effectiveLeverage=effective, mixedLeverage=mixed, multiplier=_public_multiplier(p),
                avg=_price(Decimal(p["cost"]) / p["qty"]), price=_price(p["price"]),
                pnl=_money(pnl), pct=_money(100 * pnl / margin), simulated=bool(p["simulated"]))


def _reserve_price(order):
    limit = order["protection_price"] or order["limit_price"]
    ref = order["reference_price"]
    price = Decimal(limit or ref)
    # A low sell limit does not make the likely short exposure smaller.
    return max(price, Decimal(ref)) if order["side"] == "short" and ref else price


def _fee_delta(order, amount, qty):
    """Charge only the change in the cumulative commission for this order."""
    if not order["cost_version"]:
        return _ZERO
    total = (Decimal(order["filled_amount"]) + amount) * _units(order)
    return (fee_for(COSTS_V1[order["market"]], order["side"], total, order["filled_qty"] + qty)
            - Decimal(order["fee"]))


def _required(order, amount, qty):
    return amount * _units(order) / order["leverage"] + _fee_delta(order, amount, qty)


def _reserve(order):
    if order["side"] in _OPEN:
        return _required(order, _reserve_price(order) * _remaining(order), _remaining(order))
    return _ZERO


def _execution_price(order, price):
    """Price a single print. A protected market order cannot trade past its bound."""
    if not order["cost_version"]:
        return price
    adjusted = slipped(COSTS_V1[order["market"]], order["side"], price)
    bound = Decimal(order["protection_price"])
    buying = order["side"] in ("buy", "cover")
    if order["type"] == "limit":
        return (min if buying else max)(adjusted, bound)
    if (adjusted > bound if buying else adjusted < bound):
        return None
    return adjusted


def _remaining(order):
    return order["qty"] - order["filled_qty"]


def _sample(quote):
    """Only exchange-local timestamped cumulative volume can release public orders."""
    if (not quote or quote.get("snapshot") or quote.get("simulated")
            or (quote.get("stale") and not quote.get("delayedMatch"))):
        return None
    volume, stamp = quote.get("volume"), quote.get("asof")
    if type(volume) not in (int, float) or not 0 <= volume < 2**63 or int(volume) != volume:
        return None
    try:
        stamp = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").isoformat(" ")
    except (TypeError, ValueError):
        return None
    return stamp, int(volume)


def _executions(quote, tape):
    """Prints share one volume budget. Never value uncovered shares twice."""
    budget = tape["left"]
    if budget <= 0:
        return
    if "executionPrints" not in quote:
        yield quote["price"], budget, bool(quote.get("delayedMatch")), quote["asof"]
        return
    prints = []
    end = datetime.fromisoformat(quote["asof"])
    for row in quote["executionPrints"] or ():
        if not isinstance(row, dict):
            continue
        stamp, volume = row.get("asof"), row.get("volume")
        if (not isinstance(stamp, str) or not tape["after"] < stamp <= quote["asof"]
                or type(volume) is not int or not 0 < volume < 2**63):
            continue
        try:
            when = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
            price = _decimal_price(row["price"])
        except (KeyError, ValueError):
            continue
        prints.append((when, price, volume))
    for when, price, volume in sorted(prints, key=lambda row: row[0]):
        size = min(volume, budget)
        age = (quote.get("ageSeconds") or 0) + (end - when).total_seconds()
        if age <= MANUAL_MAX_AGE:
            yield price, size, age > MAX_AGE, when.isoformat(" ")
        budget -= size
        if not budget:
            return


def _volume_scope(quote, stamp):
    """Only cumulative share counts from one stock feed and session are comparable."""
    if not stamp or quote["market"] not in ("CN", "HK", "US"):
        return ""
    scope = quote.get("volumeScope")
    if scope:
        # The feed identifies the venue, session and trading date. Never split
        # an overnight counter by the calendar date of individual observations.
        return f"session:{quote.get('tradeDay') or ''}:{scope}"
    if quote["market"] == "US":
        return f"regular:{quote.get('tradeDay') or stamp[:10]}:{quote.get('source') or ''}"
    # The existing CN/HK public feed and pre-upgrade tapes share this scope.
    return ""


def _public_order(order):
    order=dict(order)
    filled = order["filled_qty"]
    adjustment = Decimal(order.get("settlement_adjustment","0"))
    raw = Decimal(order["raw_amount"] if order["cost_version"] else order["filled_amount"])
    slip = abs(Decimal(order["filled_amount"]) - raw) * _units(order)
    return dict(
        id=order["id"], market=order["market"], symbol=order["symbol"],
        marginMode=order.get("margin_mode","cross"), settlementAdjustment=_money(adjustment),
        settledRealized=_money(Decimal(order["realized"])+adjustment),
        code=order["code"], name=order["name"], side=order["side"], type=order["type"],
        qty=order["qty"], leverage=order["leverage"], multiplier=_public_multiplier(order),
        limitPrice=_price(order["limit_price"]) if order["limit_price"] else None,
        costVersion=order["cost_version"], fee=_money(order["fee"]), slippage=_price(slip),
        protectionPrice=_price(order["protection_price"]) if order["protection_price"] else None,
        rawPrice=_price(raw / filled) if filled and raw else None,
        price=_price(order["price"]) if order["price"] else None,
        referencePrice=_price(order["reference_price"]) if order["reference_price"] else None,
        lastPrice=_price(order["last_price"]) if order["last_price"] else None,
        filledQty=order["filled_qty"], remainingQty=_remaining(order),
        volumeGated=bool(order["volume_gated"]),
        simulated=bool(order["simulated"]), status=order["status"], reason=order["reason"],
        time=order["created"], updated=order["updated"], realized=_money(order["realized"]),
    )


class _Book:
    """One user, one atomic event. Always re-read persisted state inside the transaction."""

    def __init__(self, db, uid, quotes, history=None):
        self.db, self.uid = db, uid
        self.time = _now().strftime("%Y-%m-%d %H:%M:%S")
        self.day = self.time[:10]
        self.quotes = {}
        for symbol, quote in quotes.items():
            if not quote or quote.get("market") not in CONFIG or quote.get("symbol") != symbol:
                continue
            try:
                self.quotes[symbol] = {**quote, "price": _decimal_price(quote["price"]),
                                       "multiplier": _quote_multiplier(quote)}
            except (ValueError, KeyError):
                continue

        self.wallets = {r["market"]: dict(r) for r in db.execute(
            "SELECT * FROM sim_wallets WHERE uid=?", (uid,))}
        if self.wallets.keys() != CONFIG.keys():
            raise ValueError("请先开通模拟账户")
        self.positions = {r["symbol"]: dict(r) for r in db.execute(
            "SELECT * FROM sim_positions WHERE uid=? ORDER BY rowid DESC", (uid,))}
        self.pending = {r["id"]: dict(r) for r in db.execute(
            "SELECT * FROM sim_orders WHERE uid=? AND status='pending' ORDER BY id", (uid,))}
        self.waiting = set()
        self.waiting_symbols = set()
        self.fill_marks = {}
        for market in self.wallets:
            self._rollover(market)
        if history and self.positions:
            self._recover(history)
        self._mark_and_match()

    def _rollover(self, market):
        wallet=self.wallets[market]
        day=wallet["locked_day"]
        if not day or day>=self.day:
            return
        stamp=(datetime.fromisoformat(day)+timedelta(days=1)).isoformat(" ")
        equity_history.begin(self.db,self.uid,market,wallet["initial"],stamp,"次日恢复")
        self.db.execute("UPDATE sim_wallets SET realized='0',locked_day='' WHERE uid=? AND market=?",
                        (self.uid,market))
        wallet.update(realized="0",locked_day="")

    def _chart(self, market, kind, stamp="", source="", *, backfill=False, broken=False, marks=None):
        positions=[p for p in self.positions.values() if p["market"]==market]
        if not stamp:
            stamp=max((position_trend.beijing(market,p["mark_asof"]) for p in positions),default="")
        floating=sum((_pnl(dict(p,price=marks[p["symbol"]][0])) if marks and p["symbol"] in marks
                      else _pnl(p) for p in positions),_ZERO)
        equity_history.checkpoint(self.db,self.uid,market,stamp or self.time,
            Decimal(self.wallets[market]["realized"]),floating,kind,source or "持仓估值",
            backfill=backfill,broken=broken,trades=self.fill_marks.pop(market,[]))

    def _recover_isolated(self,market,held,history):
        """Check each contract's own timeline even if another feed has gaps."""
        run=equity_history.current(self.db,self.uid,market)
        boundary=equity_history.latest(self.db,run)[0]
        observations={}
        pending=False
        for symbol,p in held.items():
            start=position_trend.beijing(market,p["mark_asof"])
            if p["simulated"] or not start:
                continue
            q=self._quote(p)
            live=position_trend.beijing(market,q["asof"],q.get("epoch")) if (
                q and not q.get("snapshot") and q.get("asof")) else ""
            end=min(self.time,live or self.time)
            covered=max(start,p["checked_through"])
            retry=p["review_from"] and p["review_after"]<=self.time
            start=p["review_from"] if retry else covered
            if (datetime.fromisoformat(end)-datetime.fromisoformat(start)).total_seconds()<=60:
                continue
            rows=equity_history.aligned([symbol],start,end,history)
            if rows is None or not live:
                self.waiting_symbols.add(symbol)
                self.quotes.pop(symbol,None)
            if rows is None:
                pending=True
                continue
            if not rows:
                equity_history.incomplete(self.db,run)
                if live:
                    later=(datetime.fromisoformat(self.time)+timedelta(seconds=75)).isoformat(" ")
                    self.db.execute("""UPDATE sim_positions SET review_from=?, review_after=?
                        WHERE uid=? AND symbol=?""",(p["review_from"] or start,later,self.uid,symbol))
                continue
            last=start
            for stamp,prices in rows:
                if equity_history.gap(last,stamp):
                    equity_history.incomplete(self.db,run)
                last=stamp
                observations.setdefault(stamp,{}).update(prices)
            if equity_history.gap(last,end):
                equity_history.incomplete(self.db,run)
            self.db.execute("""UPDATE sim_positions SET checked_through=?,review_from=?,review_after=?
                WHERE uid=? AND symbol=?""",(max(last,covered),"" if retry else p["review_from"],
                "" if retry else p["review_after"],self.uid,symbol))
        self.db.execute("UPDATE sim_funding SET pending=? WHERE id=? AND pending<>?",
                        (int(pending),run,int(pending)))
        for stamp,prices in sorted(observations.items()):
            breached=[]
            for s,(price,source) in prices.items():
                if s not in held:
                    continue
                p=held[s]
                position_trend.supplement_mark(self.db,self.uid,p,_margin(p),stamp,price,source)
                if _isolated_breach(dict(p,price=price)):
                    position_trend.truncate_revision(self.db,self.uid,s,stamp)
                    p["price"]=str(price)
                    breached.append(p)
            if breached:
                # Correct estimates for these positions only. Trades and marks
                # of unrelated contracts are independent of their liquidation.
                if stamp<boundary:
                    self.db.execute("DELETE FROM sim_equity WHERE run=? AND stamp>? AND kind='估值'",
                                    (run,stamp))
                    equity_history.incomplete(self.db,run)
                self._liquidate_isolated(market,breached,(stamp,prices))
                for p in breached:
                    del held[p["symbol"]]
                if not held:
                    self._rollover(market)
                    break
            elif stamp>boundary and held.keys()<=prices.keys():
                net=Decimal(self.wallets[market]["realized"])
                equity_history.point(self.db,run,stamp,net,equity_history.floating_at(held,prices),
                    "估值",equity_history.sources(prices),True,equity_history.gap(boundary,stamp))
            elif stamp>boundary:
                equity_history.incomplete(self.db,run)
                continue
            boundary=max(stamp,boundary)

    def _recover(self, history):
        """Look for verified margin breaches before a later quote or order can replace the book."""
        for market in {p["market"] for p in self.positions.values()}:
            held={s:p for s,p in self.positions.items() if p["market"]==market}
            if self.wallets[market]["margin_mode"]=="isolated":
                self._recover_isolated(market,held,history)
                continue
            if any(p["simulated"] or not p["mark_asof"] for p in held.values()):
                continue
            run=equity_history.current(self.db,self.uid,market)
            review,after=self.db.execute("SELECT review_from,review_after FROM sim_funding WHERE id=?",
                                         (run,)).fetchone()
            starts=[position_trend.beijing(market,p["mark_asof"]) for p in held.values()]
            quotes=[self._quote(p) for p in held.values()]
            if not all(starts):
                continue
            ends=[position_trend.beijing(market,q["asof"],q.get("epoch")) for q in quotes
                  if q and not q.get("snapshot") and q.get("asof")]
            missing=len(ends)<len(held) or not all(ends)
            covered=max(*starts,equity_history.latest(self.db,run)[0])
            retry=bool(review and after<=self.time)
            start=review if retry else covered
            end=self.time if missing else min(self.time,*ends)
            if start>=end or (datetime.fromisoformat(end)-datetime.fromisoformat(start)).total_seconds()<=60:
                continue
            rows=equity_history.aligned(held,start,end,history)
            self.db.execute("UPDATE sim_funding SET pending=? WHERE id=? AND pending<>?",
                            (int(rows is None),run,int(rows is None)))
            if rows is None or missing:
                # Do not advance just one leg past a gap. The public minute
                # feed can still verify a breach when a live quote is absent.
                self.waiting.add(market)
                self.quotes={s:q for s,q in self.quotes.items() if q["market"]!=market}
            if rows is None:
                continue
            wallet=self.wallets[market]
            net=Decimal(wallet["realized"])
            previous=start
            known=set()
            if retry:
                known={r[0] for r in self.db.execute(
                    "SELECT stamp FROM sim_equity WHERE run=? AND stamp>? AND stamp<=?",(run,start,covered))}
            for stamp,prices in rows:
                broken=equity_history.gap(previous,stamp)
                if broken:
                    equity_history.incomplete(self.db,run)
                previous=stamp
                if stamp in known:
                    continue
                floating=equity_history.floating_at(held,prices)
                for s,p in held.items():
                    price,source=prices[s]
                    position_trend.supplement_mark(self.db,self.uid,p,_margin(p),stamp,price,source)
                if _money(wallet["initial"]+net+floating)<=0:
                    if retry:
                        # A retry is valid only until the next change of basis.
                        # Checkpoints for fills always clear the review flag.
                        self.db.execute("DELETE FROM sim_equity WHERE run=? AND stamp>? AND kind='估值'",
                                        (run,stamp))
                    for s,p in held.items():
                        if retry:
                            position_trend.truncate_revision(self.db,self.uid,s,stamp)
                        p["price"]=str(prices[s][0])
                    self._liquidate(market,recovery=(stamp,prices))
                    self._rollover(market)
                    break
                equity_history.point(self.db,run,stamp,net,floating,"估值",equity_history.sources(prices),True,broken)
            else:
                if not rows or equity_history.gap(previous,end):
                    equity_history.incomplete(self.db,run)
                if not rows and not missing:
                    later=(datetime.fromisoformat(self.time)+timedelta(seconds=75)).isoformat(" ")
                    self.db.execute("UPDATE sim_funding SET review_from=?,review_after=? WHERE id=?",
                                    (review or start,later,run))
                elif retry and rows:
                    self.db.execute("UPDATE sim_funding SET review_from='',review_after='' WHERE id=?",(run,))

    def _quote(self, record):
        q = self.quotes.get(record["symbol"])
        if (q and q["market"] == record["market"]
                and q["multiplier"] == _units(record)
                and bool(q.get("simulated")) == bool(record["simulated"])):
            return q
        return None

    def _stale(self, record):
        q = self._quote(record)
        return bool(not q or q.get("snapshot")
                    or (q.get("stale") and (record.get("agent_budget") or not q.get("delayedMatch")))
                    or (record.get("mark_asof") and (q.get("asof") or "") < record["mark_asof"]))

    def _balance(self, market):
        wallet = self.wallets[market]
        initial, realized = wallet["initial"], Decimal(wallet["realized"])
        positions = [p for p in self.positions.values() if p["market"] == market]
        margin = sum((_margin(p) for p in positions), _ZERO)
        floating = sum((_pnl(p) for p in positions), _ZERO)
        frozen = sum((_reserve(o) for o in self.pending.values() if o["market"] == market), _ZERO)
        cash = initial + realized - margin
        equity = initial + realized + floating
        # Do not reuse floating profits as collateral. For fully paid shares the
        # downside is already bounded by their cost, so only derivatives need a buffer.
        buffer = (min(floating, _ZERO) if CONFIG[market]["maxLeverage"] > 1
                  and wallet["margin_mode"]=="cross" else _ZERO)
        available = max(_ZERO, cash + buffer - frozen).quantize(_LEDGER_UNIT)
        return dict(initial=initial, realized=realized, unrealized=floating, cash=cash,
                    equity=equity, margin=margin, frozen=frozen, available=available,
                    pnl=realized + floating, pct=(realized + floating) * 100 / initial)

    def _available_qty(self, symbol):
        return self.positions[symbol]["qty"] - sum(
            _remaining(o) for o in self.pending.values() if o["symbol"] == symbol and o["side"] in _CLOSE)

    def _baseline(self, symbol, quote):
        stamp, volume = _sample(quote) or ("", 0)
        self.db.execute(
            "INSERT OR REPLACE INTO sim_tape(uid,symbol,asof,volume,volume_scope) VALUES(?,?,?,?,?)",
            (self.uid, symbol, stamp, volume, _volume_scope(quote, stamp)))

    def _advance(self, symbol, quote):
        """Return volume shared by this user's marketable orders, plus a prior odd lot."""
        sample = _sample(quote)
        if not sample:
            return None
        stamp, volume = sample
        tape = self.db.execute("SELECT * FROM sim_tape WHERE uid=? AND symbol=?",
                               (self.uid, symbol)).fetchone()
        if not tape or not tape["asof"]:
            self._baseline(symbol, quote)
            return None
        if stamp <= tape["asof"]:
            return None
        scope = _volume_scope(quote, stamp)
        if quote["market"] in ("CN", "HK") and scope != tape["volume_scope"]:
            # The primary feed and its fallback can overlap. Remember the other
            # same-day counter so a lower first print on recovery cannot replay
            # already counted trades. Never carry an odd lot across this switch.
            same_day = stamp[:10] == tape["asof"][:10]
            if same_day and scope == tape["prior_scope"]:
                volume = max(volume, tape["prior_volume"])
            self.db.execute(
                """UPDATE sim_tape SET asof=?,volume=?,volume_scope=?,prior_scope=?,
                          prior_volume=?,carry_id=0,carry_qty=0,carry_amount=NULL,carry_raw=NULL WHERE uid=? AND symbol=?""",
                (stamp, volume, scope, tape["volume_scope"], tape["volume"] if same_day else 0,
                 self.uid, symbol))
            return None
        if quote["market"] == "US":
            # Different counters (including an unlabelled pre-upgrade one) may
            # contain overlapping trades. Only the next increase is eligible.
            if scope != tape["volume_scope"]:
                self._baseline(symbol, quote)
                return None
            new_day = False
        elif quote["market"] == "USFUT" and symbol in sessions.CRYPTO_FUTURES:
            prior_day = sessions.crypto_trade_day(datetime.fromisoformat(tape["asof"]))
            new_day = sessions.crypto_trade_day(datetime.fromisoformat(stamp)) > prior_day
        elif quote["market"] == "USFUT":
            prior_day = (datetime.fromisoformat(tape["asof"]) + timedelta(hours=6)).date()
            new_day = (datetime.fromisoformat(stamp) + timedelta(hours=6)).date() > prior_day
        else:
            new_day = stamp[:10] > tape["asof"][:10]
        previous = 0 if new_day else tape["volume"]
        self.db.execute(
            """UPDATE sim_tape SET asof=?,volume=?,prior_volume=?,carry_id=0,carry_qty=0,carry_amount=NULL,carry_raw=NULL
               WHERE uid=? AND symbol=?""",
            (stamp, max(volume, previous), 0 if new_day else tape["prior_volume"], self.uid, symbol))
        return dict(left=max(0, volume-previous), after=tape["asof"], carry_id=tape["carry_id"],
                    carry_qty=0 if new_day else tape["carry_qty"],
                    carry_amount=None if new_day else tape["carry_amount"],
                    carry_raw=None if new_day else tape["carry_raw"])

    def _remember(self, position, *, changed=False):
        position_trend.remember(self.db, self.uid, position, _position_view(position),
                                _margin(position), self.time, self._quote(position), changed=changed)

    def _mark_and_match(self):
        changed = set()
        for symbol, position in self.positions.items():
            q = self._quote(position)
            if self._stale(position):
                continue
            if not position["simulated"]:
                sample = _sample(q)
                if not sample or sample[0] < position["mark_asof"]:
                    continue
                if sample[0] == position["mark_asof"]:
                    self._remember(position)
                    continue
                position["mark_asof"] = sample[0]
            if not position["simulated"] or q["price"] != Decimal(position["price"]):
                changed.add(position["market"])
                position["price"] = str(q["price"])
                self.db.execute("UPDATE sim_positions SET price=?, mark_asof=? WHERE uid=? AND symbol=?",
                                (position["price"], position["mark_asof"], self.uid, symbol))
                self._remember(position)
        # Portfolio equity is tested before matching, including when a closing
        # order was already waiting. Other wallets are never drawn on for losses.
        for market in {p["market"] for p in self.positions.values()}:
            current = all(not self._stale(p) for p in self.positions.values() if p["market"] == market)
            isolated = self.wallets[market]["margin_mode"]=="isolated"
            if isolated:
                breached=[p for p in self.positions.values() if p["market"]==market
                          and not self._stale(p) and _isolated_breach(p)]
                if breached:
                    self._liquidate_isolated(market,breached)
                    continue
            if not isolated and current and _money(self._balance(market)["equity"]) <= 0:
                self._liquidate(market)
            elif current and market in changed:
                feeds=sorted({(self._quote(p) or {}).get("source") or "持仓估值"
                              for p in self.positions.values() if p["market"]==market})
                self._chart(market,"估值",source="、".join(feeds))
        # Consume each observation once per account, in print order. Within
        # each print only price-eligible orders share the size, oldest first.
        by_symbol = {}
        for order in self.pending.values():
            by_symbol.setdefault(order["symbol"], []).append(order)
        for symbol, orders in by_symbol.items():
            q = self.quotes.get(symbol)
            if not q:
                continue
            if not any(o["volume_gated"] for o in orders):
                self._match_print(orders, q["price"], None)
                continue
            if not any(self._quote(o) for o in orders):
                continue
            tape = self._advance(symbol, q)
            if tape is None:
                continue
            for price, size, delayed, stamp in _executions(q, tape):
                self._match_print(orders, price, size, tape, delayed, stamp)
            if tape["carry_qty"] and tape["carry_id"] in self.pending:
                self.db.execute(
                    "UPDATE sim_tape SET carry_id=?,carry_qty=?,carry_amount=?,carry_raw=? WHERE uid=? AND symbol=?",
                    (tape["carry_id"], tape["carry_qty"], tape["carry_amount"], tape["carry_raw"], self.uid, symbol))

    def _match_print(self, orders, price, left, tape=None, delayed=False, stamp=None):
        for order in orders:
            if tape is not None and not left:
                break
            oid = order["id"]
            if (oid not in self.pending or (delayed and order.get("agent_budget"))
                    or self._stale(order) or not self._crosses(order, price)):
                continue
            trade_price = _execution_price(order, price)
            if trade_price is None:
                self._finish(order, "cancelled", reason="计入滑点后越过市价保护价，撤销未成交部分")
                continue
            qty = _remaining(order)
            carried, adjustment, raw_adjustment = 0, _ZERO, _ZERO
            if tape is not None:
                if tape["carry_id"] == oid:
                    carried = tape["carry_qty"]
                    if carried and tape["carry_amount"] is not None:
                        adjustment = Decimal(tape["carry_amount"]) - trade_price * carried
                        raw_adjustment = Decimal(tape["carry_raw"] or tape["carry_amount"]) - price * carried
                    tape.update(carry_qty=0, carry_amount=None, carry_raw=None)
                lot = CONFIG[order["market"]]["lot"]
                qty = min(qty, (left + carried) // lot * lot)
            del self.pending[oid]  # Release this order's reservation for the balance check.
            try:
                self._validate(order, trade_price, qty, adjustment)
            except ValueError as error:
                self._finish(order, "rejected", reason=str(error))
                continue
            if qty:
                self._fill(order, trade_price, qty, price * qty + raw_adjustment, adjustment, stamp, price)
            else:
                self.pending[oid] = order
            if tape is not None:
                left += carried - qty
                if left and _remaining(order) and oid in self.pending:
                    # Preserve actual print prices across polls. An estimated
                    # odd lot has no observed price until a whole lot qualifies.
                    amount = raw = None
                    if "executionPrints" in self.quotes[order["symbol"]]:
                        amount = str(trade_price * left + (adjustment if not qty else _ZERO))
                        raw = str(price * left + (raw_adjustment if not qty else _ZERO))
                    tape.update(carry_id=oid, carry_qty=left, carry_amount=amount, carry_raw=raw)
                    break

    @staticmethod
    def _crosses(order, price):
        if order["type"] == "market":
            return True
        limit = Decimal(order["limit_price"])
        return price <= limit if order["side"] in ("buy", "cover") else price >= limit

    def _finish(self, order, status, *, price=None, qty=None, realized=_ZERO, reason="",
                adjustment=_ZERO, raw_amount=None, loss_limit=None):
        if price is not None:
            qty = qty or order["qty"]
            increment = Decimal(price) * qty + adjustment
            fee = _fee_delta(order, increment, qty)
            realized -= fee
            if loss_limit is not None and realized < -loss_limit:
                order["settlement_adjustment"] = str(
                    Decimal(order["settlement_adjustment"]) - loss_limit - realized)
            amount = Decimal(order["filled_amount"]) + increment
            order["filled_qty"] += qty
            order.update(last_price=str(price), filled_amount=str(amount),
                         raw_amount=str(Decimal(order["raw_amount"]) + raw_amount),
                         fee=str(Decimal(order["fee"]) + fee),
                         price=str(amount / order["filled_qty"]),
                         realized=str(Decimal(order["realized"]) + realized))
        order.update(status=status, updated=self.time, reason=reason or order["reason"])
        if status == "pending":
            self.pending[order["id"]] = order
        else:
            self.pending.pop(order["id"], None)
        self.db.execute(
            """UPDATE sim_orders SET status=:status, price=:price, updated=:updated,
               filled_qty=:filled_qty, filled_amount=:filled_amount, last_price=:last_price,
               raw_amount=:raw_amount, fee=:fee, realized=:realized, reason=:reason,
               settlement_adjustment=:settlement_adjustment
               WHERE uid=:uid AND id=:id""", order)
        return realized

    def _insert(self, order):
        order.update(uid=self.uid, created=self.time, updated=self.time, status="pending",
                     margin_mode=self.wallets[order["market"]]["margin_mode"], settlement_adjustment="0",
                     price=None, realized="0", reason="", filled_qty=0, filled_amount="0",
                     last_price=None, fee="0", raw_amount="0", cost_version=1)
        order.setdefault("reference_price", None)
        order.setdefault("volume_gated", 0)
        cursor = self.db.execute(
            """INSERT INTO sim_orders(uid,market,symbol,code,name,side,type,qty,leverage,
               limit_price,simulated,status,created,updated,volume_gated,reference_price,multiplier,multiplier_divisor,
               protection_price,cost_version,margin_mode)
               VALUES (:uid,:market,:symbol,:code,:name,:side,:type,:qty,:leverage,
               :limit_price,:simulated,:status,:created,:updated,:volume_gated,:reference_price,
               :multiplier,:multiplier_divisor,:protection_price,:cost_version,:margin_mode)""", order)
        order["id"] = cursor.lastrowid

    def _clear(self, market, reason):
        for order in list(self.pending.values()):
            if order["market"] == market:
                self._finish(order, "cancelled", reason=reason)
        if reason == "账户重置":
            for p in self.positions.values():
                if p["market"] == market:
                    event = dict(kind=reason,time=self.time,asof="",price=None,rawPrice=None,qty=p["qty"],
                                 fee=0,realized=0,remainingQty=0,orderId=None)
                    position_trend.record(self.db,self.uid,p["symbol"],event,reason)
        self.db.execute("DELETE FROM sim_positions WHERE uid=? AND market=?", (self.uid, market))
        self.positions = {s: p for s, p in self.positions.items() if p["market"] != market}

    def _force_close(self, p, processed, recovery=None, loss_limit=None):
        market = p["market"]
        side = "sell" if p["side"] == "long" else "cover"
        mark = Decimal(p["price"])
        terms = execution_terms(COSTS_V1[market], side, "market", mark)
        forced = dict(market=market, symbol=p["symbol"], code=p["code"], name=p["name"],
                      qty=p["qty"], leverage=p["leverage"], simulated=p["simulated"],
                      multiplier=p["multiplier"], multiplier_divisor=p["multiplier_divisor"],
                      side=side, protection_price=str(terms["protection"]), reference_price=p["price"],
                      type="market", limit_price=None)
        self._insert(forced)
        price = terms["estimated"]
        net = self._finish(forced, "filled", price=price, raw_amount=mark * p["qty"],
                           realized=_pnl(dict(p, price=price)), reason="爆仓强平",loss_limit=loss_limit)
        credit=Decimal(forced["settlement_adjustment"])
        cycle = self._record_fill(forced,p["qty"],mark,price,net,Decimal(forced["fee"]),0,
                                  p["mark_asof"],forced=True,recovery=recovery,processed=processed,credit=credit)
        return cycle,net+credit

    def _liquidate_isolated(self,market,breached,recovery=None):
        """Each merged instrument may lose only its own remaining collateral."""
        wallet=self.wallets[market]
        processed=self.time
        if recovery:
            self.time=recovery[0]
        realized=Decimal(wallet["realized"])
        for p in breached:
            symbol=p["symbol"]
            _,net=self._force_close(p,processed,recovery,_margin(p))
            realized+=net
            for order in list(self.pending.values()):
                if order["symbol"]==symbol:
                    self._finish(order,"cancelled",reason="爆仓撤单")
            self.db.execute("DELETE FROM sim_positions WHERE uid=? AND symbol=?",(self.uid,symbol))
            self.db.execute("DELETE FROM sim_tape WHERE uid=? AND symbol=?",(self.uid,symbol))
            del self.positions[symbol]
            self.waiting_symbols.discard(symbol)
        wallet["realized"]=str(realized)
        self.db.execute("UPDATE sim_wallets SET realized=? WHERE uid=? AND market=?",
                        (str(realized),self.uid,market))
        remaining=[s for s,p in self.positions.items() if p["market"]==market]
        if not remaining and _money(wallet["initial"]+realized)<=0:
            self._liquidate(market,recovery=recovery)
        else:
            marks=recovery[1] if recovery else {}
            incomplete=any(s not in marks if recovery else self._stale(self.positions[s]) for s in remaining)
            source=equity_history.sources(marks) if recovery else "逐仓强平结算"
            if incomplete:
                source+=" · 其他合约沿用已记录估值"
                equity_history.incomplete(self.db,equity_history.current(self.db,self.uid,market))
            self._chart(market,"逐仓强平",self.time,source,backfill=bool(recovery),
                        broken=incomplete,marks=marks)
        self.time=processed

    def _liquidate(self, market, triggering_fill=None, recovery=None):
        wallet = self.wallets[market]
        processed=self.time
        if recovery:
            self.time=recovery[0]
        forced_fills = []
        for p in self.positions.values():
            if p["market"] != market:
                continue
            forced_fills.append(self._force_close(p,processed,recovery))
        # Fill records retain their actual proceeds. The account absorbs no
        # debt beyond its balance, so separate this adjustment from execution.
        difference = -wallet["initial"] - Decimal(wallet["realized"]) - sum(n for _,n in forced_fills)
        if triggering_fill and triggering_fill[1] < 0 and not any(n<0 for _,n in forced_fills):
            forced_fills.append(triggering_fill)
        position_trend.settle_floor(self.db,forced_fills,difference)
        self._clear(market, "爆仓撤单")
        wallet.update(realized=str(-wallet["initial"]), locked_day=self.time[:10])
        self.db.execute(
            """UPDATE sim_wallets SET realized=:realized, locked_day=:locked_day
               WHERE uid=:uid AND market=:market""", wallet)
        self._chart(market,"爆仓强平",self.time,
                    equity_history.sources(recovery[1]) if recovery else "模拟强平结算",
                    backfill=bool(recovery))
        self.time=processed

    def _validate(self, order, price, filling, adjustment=_ZERO):
        market, symbol, side = order["market"], order["symbol"], order["side"]
        if self.wallets[market]["locked_day"]:
            raise ValueError("该账户今日已爆仓，次日自动恢复")
        remaining = _remaining(order)
        executed = price * filling + (adjustment if filling else _ZERO)
        if order.get("agent_budget"):
            total = (Decimal(order["filled_amount"]) + executed) * _units(order)
            if (total + Decimal(order["fee"]) + _fee_delta(order, executed, filling)
                    > Decimal(order["agent_budget"])
                    or abs(price / Decimal(order["reference_price"]) - 1) > Decimal("0.01")):
                raise ValueError("行情变化超出 Agent 预算或 1% 价格偏离限制")
        pos = self.positions.get(symbol)
        if pos and not self._quote(pos):
            raise ValueError("持仓行情来源暂时不可用，已保留上次估值")
        flexible = market == "USFUT" and symbol in sessions.CRYPTO_FUTURES
        if order.get("agent_budget") and pos and (pos.get("margin_basis") is not None or pos["leverage"] != 1):
            raise ValueError("Agent 只支持无杠杆的多头持仓")
        if side in _CLOSE:
            if not pos or pos["side"] != _CLOSE[side]:
                raise ValueError("没有可平仓的对应持仓")
            if remaining > self._available_qty(symbol):
                raise ValueError("可平仓数量不足，请检查待成交委托")
            return
        if pos and pos["side"] != _OPEN[side]:
            raise ValueError("请先平仓，再变更持仓方向")
        if pos and not flexible and pos["leverage"] != order["leverage"]:
            raise ValueError("请先平仓，再变更方向或杠杆倍数")
        for other in self.pending.values():
            if other["symbol"] == symbol and other["side"] in _OPEN:
                fixed = not flexible or other.get("agent_budget") or order.get("agent_budget")
                if (side != other["side"] or (fixed and order["leverage"] != other["leverage"])
                        or not self._quote(other)):
                    raise ValueError("请先撤销该标的方向、杠杆或行情来源不同的委托")
        projected = executed + _reserve_price(order) * (remaining - filling)
        required = _required(order, projected, remaining).quantize(_LEDGER_UNIT)
        if required > self._balance(market)["available"]:
            raise ValueError("可用资金不足，请减少数量或撤销待成交委托")

    def _record_fill(self, order, qty, raw, price, net, fee, remaining, stamp, *, forced=False,
                     recovery=None, processed=None, credit=_ZERO):
        kinds = {"buy":"买入开仓","short":"卖出开空","sell":"卖出平仓","cover":"买入平空"}
        q = self.quotes.get(order["symbol"]) or {}
        stamp = stamp or q.get("asof")
        asof = position_trend.beijing(order["market"], stamp,
                                     q.get("epoch") if stamp == q.get("asof") else None)
        event = dict(kind="爆仓强平" if forced else kinds[order["side"]], time=self.time,
                     marginMode=order["margin_mode"],settlementAdjustment=_money(credit),
                     asof=asof, qty=qty, remainingQty=remaining, orderId=order["id"],
                     price=_price(price), rawPrice=_price(raw), fee=_money(fee), realized=_money(net),
                     slippage=_price(abs(price-raw)*qty*_units(order)), source=q.get("source",""))
        if recovery:
            event.update(asof=recovery[0],processedAt=processed,backfilled=True,
                         source=recovery[1][order["symbol"]][1]+" · 分钟补录")
            position_trend.closing_mark(self.db,self.uid,_position_view(self.positions[order["symbol"]]),recovery[0])
        reason = "爆仓强平" if forced else "平仓" if not remaining else ""
        self.fill_marks.setdefault(order["market"],[]).append(position_trend.trade_marker(order,event))
        return position_trend.record(self.db,self.uid,order["symbol"],event,reason,net,fee,credit)

    def _fill(self, order, price, fill_qty, raw_amount, adjustment=_ZERO, stamp=None, raw_print=None):
        symbol, side, qty = order["symbol"], order["side"], fill_qty
        current = self.positions.get(symbol)
        # The latest quote used for the solvency check may follow the eligible
        # print by minutes. End the old quantity at that print, not at poll time.
        earlier = bool(stamp and raw_print is not None and stamp < self.quotes[symbol]["asof"])
        if earlier and current:
            prior = dict(current, mark_asof=stamp, price=str(raw_print))
            position_trend.truncate_revision(self.db,self.uid,symbol,
                                             position_trend.beijing(order["market"],stamp))
            self._remember(prior)
        notional = price * qty + adjustment
        realized = _ZERO
        loss_limit = None
        if side in _OPEN:
            cost = notional
            margin_basis = None
            if current:
                # The order's leverage applies only to the units filled now.
                # Never reprice the collateral of earlier fills at the new rate.
                if current.get("margin_basis") is not None or current["leverage"] != order["leverage"]:
                    added_margin = notional * _units(order) / order["leverage"]
                    margin_basis = str(_margin(current) + added_margin)
                cost += Decimal(current["cost"])
                qty += current["qty"]
            position = dict(uid=self.uid, market=order["market"], symbol=symbol, code=order["code"],
                            margin_mode=order["margin_mode"],
                            name=order["name"], side=_OPEN[side], qty=qty, leverage=order["leverage"],
                            margin_basis=margin_basis,
                            cost=str(cost), price=str(self.quotes[symbol]["price"]), simulated=order["simulated"],
                            multiplier=order["multiplier"], multiplier_divisor=order["multiplier_divisor"],
                            mark_asof=(_sample(self.quotes[symbol]) or ("", 0))[0])
            self.positions[symbol] = position
            self.db.execute(
                """INSERT OR REPLACE INTO sim_positions
                   (uid,market,symbol,code,name,side,qty,leverage,cost,price,simulated,mark_asof,
                    multiplier,multiplier_divisor,margin_basis,margin_mode)
                   VALUES (:uid,:market,:symbol,:code,:name,:side,:qty,:leverage,:cost,:price,
                           :simulated,:mark_asof,:multiplier,:multiplier_divisor,:margin_basis,:margin_mode)""",
                position)
        else:
            total_cost = Decimal(current["cost"])
            if order["margin_mode"]=="isolated":
                loss_limit = _margin(current) * qty / current["qty"]
            basis = (total_cost * qty / current["qty"]).quantize(_LEDGER_UNIT)
            realized = (notional - basis) * _units(current) * (1 if side == "sell" else -1)
            if current["qty"] == qty:
                del self.positions[symbol]
                self.db.execute("DELETE FROM sim_positions WHERE uid=? AND symbol=?", (self.uid, symbol))
            else:
                if current.get("margin_basis") is not None:
                    # Average-cost closing releases the same fraction of margin.
                    remaining = current["qty"] - qty
                    current["margin_basis"] = str(_margin(current) * remaining / current["qty"])
                current.update(qty=current["qty"] - qty, cost=str(total_cost - basis))
                self.db.execute(
                    """UPDATE sim_positions SET qty=:qty, cost=:cost, margin_basis=:margin_basis,
                       review_from='',review_after='',checked_through=''
                       WHERE uid=:uid AND symbol=:symbol""",
                    current)
        status = "filled" if fill_qty == _remaining(order) else "pending"
        previous_fee = Decimal(order["fee"])
        previous_credit = Decimal(order["settlement_adjustment"])
        net = self._finish(order, status, price=price, qty=fill_qty, realized=realized,
                           adjustment=adjustment, raw_amount=raw_amount,loss_limit=loss_limit)
        credit = Decimal(order["settlement_adjustment"]) - previous_credit
        position = self.positions.get(symbol)
        if position:
            if earlier:
                self._remember(dict(position,mark_asof=stamp,price=str(raw_print)),changed=True)
            self._remember(position, changed=not earlier)
        cycle = self._record_fill(order,fill_qty,raw_amount / fill_qty,notional / fill_qty,net,
                                  Decimal(order["fee"]) - previous_fee,position["qty"] if position else 0,stamp,
                                  credit=credit)
        market = order["market"]
        net += credit
        if net:
            wallet = self.wallets[market]
            wallet["realized"] = str(Decimal(wallet["realized"]) + net)
            self.db.execute(
                "UPDATE sim_wallets SET realized=:realized WHERE uid=:uid AND market=:market", wallet)
        # A closing fee can exhaust even an account whose last position just closed.
        isolated=order["margin_mode"]=="isolated"
        if isolated and position and _isolated_breach(position):
            self._liquidate_isolated(market,[position])
            return
        positions=[p for p in self.positions.values() if p["market"]==market]
        can_liquidate = not positions if isolated else all(not self._stale(p) for p in positions)
        if can_liquidate and _money(self._balance(market)["equity"]) <= 0:
            self._liquidate(market, (cycle,net))
        else:
            q=self.quotes[symbol]
            self._chart(market,"成交",position_trend.beijing(market,stamp or q.get("asof"),
                        q.get("epoch") if not stamp or stamp==q.get("asof") else None), "模拟成交 · 已计手续费")

    def submit(self, payload):
        symbol = payload.get("symbol")
        if isinstance(symbol,str) and symbol in self.waiting_symbols:
            raise ValueError("正在核对该合约的历史行情，请稍后再提交")
        if any(p["market"] in self.waiting and p["symbol"]==symbol for p in self.positions.values()):
            raise ValueError("正在按历史行情核对账户，请稍后再提交")
        q = self.quotes.get(symbol) if isinstance(symbol, str) else None
        if not q:
            raise ValueError("该标的暂无可用价格或不支持交易")
        market = q["market"]
        cfg = CONFIG[market]
        if "marginMode" in payload and payload["marginMode"]!=self.wallets[market]["margin_mode"]:
            raise ValueError("保证金模式已变更，请刷新后重新确认委托")
        side, kind = payload.get("side"), payload.get("type", "market")
        if not isinstance(side, str) or side not in _OPEN | _CLOSE or kind not in ("market", "limit"):
            raise ValueError("请选择有效的交易方向和委托方式")
        if side in ("short", "cover") and cfg["maxLeverage"] == 1:
            raise ValueError("股票账户仅支持买入和卖出")
        qty = _integer(payload.get("qty"), "委托数量")
        if qty % cfg["lot"]:
            raise ValueError(f"委托数量须为 {cfg['lot']} 的整数倍")
        if side in _CLOSE:
            leverage = self.positions.get(symbol, {}).get("leverage", 1)
        else:
            leverage = _integer(payload.get("leverage", 1), "杠杆倍数", cfg["maxLeverage"])
        limit = _decimal_price(payload.get("limitPrice"), user_input=True) if kind == "limit" else None
        protection = payload.get("protectionPrice")
        if protection is not None:
            if limit is not None:
                raise ValueError("限价单以委托限价保护成交价")
            try:
                protection = _decimal_price(protection, user_input=True)
            except ValueError:
                raise ValueError("保护价必须大于零，最多保留 8 位小数") from None
        terms = execution_terms(cfg["costs"], side, kind, q["price"], limit, protection)
        multiplier, divisor = q["multiplier"].as_integer_ratio()
        order = dict(symbol=symbol, code=q["code"], name=q["name"], market=market,
                     side=side, type=kind, qty=qty, leverage=leverage,
                     limit_price=str(limit) if limit is not None else None,
                     multiplier=multiplier, multiplier_divisor=divisor,
                     reference_price=str(q["price"]), volume_gated=int(not q.get("simulated")),
                     cost_version=1, protection_price=str(terms["protection"]),
                     fee="0", filled_qty=0, filled_amount="0", simulated=int(bool(q.get("simulated"))))
        reserve = _reserve_price(order)
        if "fundBudget" in payload:
            # Validate the user's displayed sizing at the refreshed quote. Never
            # change their quantity or turn a preview into a new execution rule.
            budget = payload["fundBudget"]
            if (side not in _OPEN or not isinstance(budget, str)
                    or not re.fullmatch(r"[0-9]{1,24}(?:\.[0-9]{1,12})?",budget)
                    or Decimal(budget) <= 0):
                raise ValueError("无效的开仓资金金额")
            if _required(order, reserve * qty, qty) > Decimal(budget):
                raise ValueError("按最新价格计算的冻结额已超过所选资金，请核对数量后重试")
        immediate = not order["volume_gated"] and not q.get("stale") and self._crosses(order, q["price"])
        execution = _execution_price(order, q["price"]) if immediate else None
        self._validate(order, execution or reserve, qty if execution else 0)
        if order["volume_gated"] and not any(o["symbol"] == symbol for o in self.pending.values()):
            self._baseline(symbol, q)
        self._insert(order)
        self.db.execute("UPDATE sim_wallets SET started=1 WHERE uid=? AND market=?", (self.uid, market))
        if immediate and execution is None:
            self._finish(order, "cancelled", reason="计入滑点后越过市价保护价，撤销未成交部分")
            return dict(message=order["reason"], order=_public_order(order))
        if immediate:
            self._fill(order, execution, qty, q["price"] * qty)
        message = "模拟委托已成交" if immediate else "限价委托已提交，等待成交"
        if order["volume_gated"]:
            message = "委托已提交，等待公开行情新增成交量"
        return dict(message=message, order=_public_order(order))

    def _can_change_mode(self,market):
        return (CONFIG[market]["maxLeverage"]>1
                and not any(p["market"]==market for p in self.positions.values())
                and not any(o["market"]==market for o in self.pending.values()))

    def change_mode(self,payload):
        market,mode=payload.get("market"),payload.get("marginMode")
        if not isinstance(market,str) or market not in CONFIG or CONFIG[market]["maxLeverage"]<=1:
            raise ValueError("仅期货、期权账户可设置保证金模式")
        if mode not in ("cross","isolated"):
            raise ValueError("请选择全仓或逐仓")
        if not self._can_change_mode(market):
            raise ValueError("请先平掉该账户的所有持仓并撤销挂单，再切换保证金模式")
        self.db.execute("UPDATE sim_wallets SET margin_mode=? WHERE uid=? AND market=?",
                        (mode,self.uid,market))
        self.wallets[market]["margin_mode"]=mode
        return dict(message="已切换为"+("逐仓" if mode=="isolated" else "全仓")+"模式")

    def reset(self, payload, *, configure):
        market = payload.get("market")
        if not isinstance(market, str) or market not in CONFIG:
            raise ValueError("请选择有效的市场")
        wallet = self.wallets[market]
        if market in self.waiting or any(p["market"]==market and s in self.waiting_symbols
                                         for s,p in self.positions.items()):
            raise ValueError("正在核对断线期间的账户权益，请稍后再重置")
        if wallet["locked_day"]:
            raise ValueError("爆仓账户当天不能重置，次日自动恢复")
        initial = _tier(market, payload.get("initial", wallet["initial"]))
        if configure:
            if wallet["started"]:
                raise ValueError("该账户已提交过委托，重置需使用 3 张重置卡")
        else:
            if not self.db.execute(
                    "UPDATE sim_cards SET cards=cards-3 WHERE uid=? AND cards>=3", (self.uid,)).rowcount:
                raise ValueError("重置卡不足，重置一个账户需要 3 张")
            self._chart(market,"账户重置",self.time,"重置前权益")
            self._clear(market, "账户重置")
        equity_history.begin(self.db,self.uid,market,initial,self.time,"档位调整" if configure else "账户重置")
        self.db.execute("UPDATE sim_wallets SET initial=?, realized='0' WHERE uid=? AND market=?",
                        (initial, self.uid, market))
        return dict(message="资金档位已更新" if configure else "模拟账户已重置")

    def snapshot(self):
        cards = self.db.execute("SELECT * FROM sim_cards WHERE uid=?", (self.uid,)).fetchone()
        wallets = {}
        for market in CONFIG:
            wallet = self.wallets[market]
            balance = self._balance(market)
            wallets[market] = dict(market=market, locked=bool(wallet["locked_day"]),
                                   marginMode=wallet["margin_mode"],canChangeMarginMode=self._can_change_mode(market),
                                   canConfigure=not wallet["started"],
                                   availableExact=format(balance["available"],"f"),
                                   **{k: _money(v) for k, v in balance.items()})
        positions = []
        for p in self.positions.values():
            positions.append(dict(_position_view(p), available=self._available_qty(p["symbol"]),
                                  stale=self._stale(p)))
        history = self.db.execute(
            """SELECT * FROM sim_orders WHERE uid=? AND status<>'pending'
               ORDER BY id DESC LIMIT 100""", (self.uid,))
        orders = [_public_order(o) for o in reversed(self.pending.values())]
        orders.extend(_public_order(o) for o in history)
        return dict(cards=cards["cards"], claimed=cards["claim_day"] >= self.day, day=self.day,
                    wallets=wallets, positions=positions, orders=orders)


def state(db, uid, quotes, *, history=None):
    """Refresh marks, settle limits, apply liquidation/day rollover and return the UI state."""
    with localcontext() as context:
        context.prec = 50
        return _Book(db, uid, quotes,history).snapshot()


def action(db, uid, payload, quotes, *, history=None):
    """Process one command. Pass current quotes for open positions, pending orders and order symbol."""
    if not isinstance(payload, dict):
        raise ValueError("无效的交易请求")
    with localcontext() as context:
        context.prec = 50
        book = _Book(db, uid, quotes,history)
        command = payload.get("action")
        if command == "order":
            return book.submit(payload)
        if command == "marginMode":
            return book.change_mode(payload)
        if command == "cancel":
            oid = _integer(payload.get("id"), "委托编号")
            order = book.pending.get(oid)
            if not order:
                raise ValueError("该委托不存在或已结束")
            book._finish(order, "cancelled", reason="主动撤单")
            return dict(message="撤单成功", order=_public_order(order))
        if command == "claim":
            if not db.execute(
                    "UPDATE sim_cards SET cards=cards+1, claim_day=? WHERE uid=? AND claim_day<?",
                    (book.day, uid, book.day)).rowcount:
                raise ValueError("今日已领取，请明天再来")
            return dict(message="已领取 1 张重置卡")
        if command in ("reset", "configure"):
            return book.reset(payload, configure=command == "configure")
        raise ValueError("不支持的交易请求")
