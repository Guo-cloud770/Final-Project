"""Order entry sizing. Keep estimates in sync with static/funds.js and the ledger."""
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, localcontext
import re


MAX_QTY = 10**12
CENT = Decimal("0.01")
TICK = Decimal("0.00000001")
UNIT = Decimal("0.000000000001")
_AMOUNT = re.compile(r"[0-9]{1,24}(?:\.[0-9]{0,2})?")


def _schedule(slip, protect, fee=0, sell=0, minimum=0, unit=0):
    return dict(slipBps=slip, protectBps=protect, feeBps=fee, sellBps=sell,
                minCents=minimum, unitCents=unit)


# Classroom assumptions, in basis points and local-currency cents. Keep this
# version immutable for pending orders. A changed schedule needs a new version.
COSTS_V1 = {
    "CN": _schedule(1, 100, 3, 5, 500),
    "US": _schedule(1, 100, 1, 0, 50),
    "HK": _schedule(2, 100, 8, 0, 300),
    "CNOPT": _schedule(5, 300, unit=200),
    "CNFUT": _schedule(1, 100, unit=300),
    "USOPT": _schedule(5, 300, unit=65),
    "USFUT": _schedule(1, 100, unit=150),
}


def fee_for(costs, side, notional, qty):
    """Total fee for cumulative fills on one order, after rounding to cents."""
    if not costs or not qty:
        return Decimal("0.00")
    rate = costs["feeBps"] + (costs["sellBps"] if side in ("sell", "short") else 0)
    amount = Decimal(str(notional)) * rate / 10000 + CENT * costs["unitCents"] * qty
    return max(CENT * costs["minCents"], amount).quantize(CENT, rounding=ROUND_HALF_UP)


def _shift(price, bps, buying, rounding):
    shifted = price * (10000 + (bps if buying else -bps)) / 10000
    return max(TICK, min(Decimal(10**9), shifted)).quantize(TICK, rounding=rounding)


def slipped(costs, side, price):
    return _shift(price, costs["slipBps"], side in ("buy", "cover"), ROUND_HALF_UP)


def execution_terms(costs, side, kind, quote, limit=None, protection=None):
    """Compute the displayed bounds and reservation basis from the same quote."""
    def valid(value, label):
        try:
            number = Decimal(str(value))
            if (number.is_finite() and TICK <= number <= 10**9
                    and number == number.quantize(TICK)):
                return number.quantize(TICK)
        except (InvalidOperation, ValueError):
            pass
        raise ValueError(f"{label}必须大于零，最多保留 8 位小数")

    current = valid(quote, "参考价")
    buying = side in ("buy", "cover")
    if kind == "limit":
        bound = valid(limit, "委托限价")
    elif kind == "market":
        if protection is None or protection == "":
            bound = _shift(current, costs["protectBps"], buying, ROUND_DOWN if buying else ROUND_UP)
        else:
            bound = valid(protection, "市价保护价")
            if buying and bound < current:
                raise ValueError("买入保护价不能低于当前参考价")
            if not buying and bound > current:
                raise ValueError("卖出保护价不能高于当前参考价")
    else:
        raise ValueError("无效的委托方式")
    estimate = slipped(costs, side, current)
    return dict(basis=max(bound, current) if side == "short" else bound,
                protection=bound, estimated=(min if buying else max)(estimate, bound))


def _display(n):
    return format(n.quantize(CENT, rounding=ROUND_HALF_UP), "f")


def _integer(value, maximum):
    s = str(value)
    if not re.fullmatch(r"[0-9]{1,13}", s):
        return 0
    n = int(s)
    return n if n <= maximum else 0


def size_order(available, basis, multiplier, leverage, lot, mode, value, costs=None, side="buy"):
    """Size a new opening order, keeping the active input as the source of truth.

    Percent is in basis points. Amount is the margin budget, not gross exposure.
    No division or rounding to display cents occurs before the lot calculation.
    """
    with localcontext() as ctx:
        ctx.prec = 64
        qty = _integer(value, MAX_QTY) if mode == "qty" else 0
        slider = _integer(value, 10000) if mode == "percent" else 0
        result = dict(maximum=0, qty=qty, slider=slider, amount="0.00",
                      frozen="0.00", fee="0.00", error="", budget=None)

        def fail(message):
            return dict(result, error=message, budget=None)

        try:
            cash, price, mult = (Decimal(str(n)) for n in (available, basis, multiplier))
            lev = _integer(leverage, 1250)
            step = _integer(lot, MAX_QTY)
            if not (cash.is_finite() and price.is_finite() and mult.is_finite()
                    and 0 <= cash < 10**24 and TICK <= price <= 10**9
                    and (mult == Decimal("0.1") or 1 <= mult <= 10**6 and mult == int(mult))
                    and lev and step):
                return fail("请先确认可用资金、价格和杠杆")
            cash = cash.quantize(UNIT, rounding=ROUND_DOWN)
            unit = price.quantize(TICK, rounding=ROUND_HALF_UP) * mult
        except (InvalidOperation, ValueError):
            return fail("请先确认可用资金、价格和杠杆")

        def total(n):
            return unit * n + fee_for(costs, side, unit * n, n) * lev

        def affordable(budget):
            # Fees can have a minimum or depend on quantity. Find the last
            # whole lot that fits, comparing before division by leverage.
            lo, hi = 0, min(int((budget * lev) // (unit * step)), MAX_QTY // step)
            if not costs:
                return hi * step
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if total(mid * step) <= budget * lev:
                    lo = mid
                else:
                    hi = mid - 1
            return lo * step

        result["maximum"] = affordable(cash)
        if mode == "amount":
            if not _AMOUNT.fullmatch(str(value)):
                return fail("请输入资金金额，最多保留两位小数")
            budget = Decimal(str(value))
            result["amount"] = _display(budget)
            if budget > max(cash, Decimal(_display(cash))):
                result["slider"] = 10000 if cash else 0
                return fail("输入资金超过可用资金")
            # A user may enter the rounded balance shown on screen.
            budget = min(cash, budget).quantize(UNIT)
        elif mode == "percent":
            budget = (cash * slider / 10000).quantize(UNIT, rounding=ROUND_DOWN)
        elif mode == "qty":
            budget = total(qty) / lev
        else:
            return fail("无效的资金输入方式")

        if mode != "qty":
            qty = affordable(budget)
            result["qty"] = qty
            result["budget"] = format(budget, "f")
        if mode != "percent" and cash:
            percent = (budget * 10000 / cash).to_integral_value(rounding=ROUND_HALF_UP)
            result["slider"] = min(10000, int(percent))
        result.update(amount=_display(budget), frozen=_display(total(qty) / lev),
                      fee=_display(fee_for(costs, side, unit * qty, qty)))
        if mode == "qty" and (not qty or qty % step):
            return fail(f"数量须为 {step} 的正整数倍")
        if not qty:
            return fail("资金不足一个交易单位" if budget else "请增加委托资金")
        if qty > result["maximum"]:
            return fail("可用资金不足，请减少数量")
        return result
