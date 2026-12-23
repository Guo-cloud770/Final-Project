"""Finite paper-only agent runs. Configs and recent messages live in process memory."""

from collections import deque
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import json
import math
import re
import threading
import time
import urllib.error
import urllib.request

import engine
import equity_history
from funds import execution_terms, fee_for, size_order
import freshness
import market


_CLOUD = {
    "openai": "https://api.openai.com/v1/responses",
    "claude": "https://api.anthropic.com/v1/messages",
    "deepseek": "https://api.deepseek.com/chat/completions",
    "doubao": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
    "kimi": "https://api.moonshot.cn/v1/chat/completions",
}
_BRIDGES = {"local", "harness", "trae"}
_PROMPT = (
    '这是课堂模拟盘。请依据下方单一标的行情和虚拟持仓，返回一个纯 JSON 对象。'
    '只允许 {"action":"buy"}、{"action":"sell"} 或 {"action":"hold"}。'
    '不确定时观望，无持仓时不能卖出。不要返回解释、数量、价格、代码或 Markdown。'
)
_SIDES = {"buy": "买入", "sell": "卖出", "hold": "观望"}
_LOCK = threading.RLock()
_RUNS = {}
_connect = None
_BEIJING = timezone(timedelta(hours=8))
_MAX_DURATION = 1800
_MAX_TRADES = 3


def start(connect):
    """Install the app's DB factory. Worker threads start only after an explicit user action."""
    global _connect
    _connect = connect


class _Halt(Exception):
    """Only fixed, non-sensitive messages should be passed to the UI."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@dataclass
class _Run:
    uid: int
    provider: str
    symbol: str
    market: str
    simulated: bool
    mode: str
    budget: int
    interval: int
    steps: int
    port: int = 8766
    key: str = field(default="", repr=False)
    model: str = field(default="", repr=False)
    completed: int = 0
    trades: int = 0
    busy: bool = False
    next_at: float = 0
    end: float = field(default_factory=lambda: time.monotonic() + _MAX_DURATION)
    cancel: threading.Event = field(default_factory=threading.Event)
    logs: deque = field(default_factory=lambda: deque(maxlen=30))

    def record(self, kind, message):
        self.logs.appendleft(dict(time=datetime.now(_BEIJING).strftime("%H:%M:%S"),
                                  kind=kind, message=message))

    def finish(self, message, kind="info"):
        if not self.cancel.is_set():
            self.record(kind, message)
            self.key = self.model = ""
            self.busy = False
            self.cancel.set()

    def check(self):
        if self.cancel.is_set():
            raise _Halt("任务已停止")
        if time.monotonic() >= self.end:
            raise _Halt("已达到 30 分钟运行上限")


def _bounded(value, low, high, label):
    if not re.fullmatch(r"[0-9]{1,5}", str(value)) or not low <= int(value) <= high:
        raise ValueError(f"{label}应为 {low} 至 {high} 的整数")
    return int(value)


def _parse(uid, data):
    provider, mode = data.get("provider", "demo"), data.get("mode", "suggest")
    symbol, group, simulated = data.get("symbol"), data.get("market"), data.get("simulated")
    if provider not in ("demo", *_CLOUD, *_BRIDGES) or mode not in ("suggest", "auto"):
        raise ValueError("请选择支持的 Agent 和运行方式")
    if (not isinstance(symbol, str) or not re.fullmatch(r"[a-zA-Z0-9._^:-]{2,42}", symbol)
            or not isinstance(group, str) or group not in engine.CONFIG or type(simulated) is not bool):
        raise ValueError("请先选择有报价的可交易标的")
    job = _Run(uid=uid, provider=provider, mode=mode, symbol=symbol, market=group,
               simulated=simulated, budget=_bounded(data.get("budget", 5000), 1, 50000, "单笔预算"),
               interval=_bounded(data.get("interval", 60), 30, 600, "间隔秒数"),
               steps=1 if data["action"] == "once" else _bounded(data.get("steps", 5), 1, 20, "运行次数"))
    if provider in _CLOUD:
        key, model = data.get("key"), data.get("model")
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,1024}", key):
            raise ValueError("请填写服务商的有效 API Key")
        if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9._:/-]{1,120}", model):
            raise ValueError("请填写服务商提供的模型 ID 或接入点 ID")
        job.key, job.model = key, model
    if provider in _BRIDGES:
        job.port = _bounded(data.get("port", 8766), 1024, 65535, "本机端口")
    return job


def status(uid):
    with _LOCK:
        job = _RUNS.get(uid)
        if job is None:
            return dict(running=False, busy=False, provider="demo", mode="suggest", symbol="",
                        market="", simulated=False, steps=0, remaining=0, trades=0, nextIn=0, logs=[])
        running = not job.cancel.is_set()
        next_in = max(0, math.ceil(job.next_at - time.monotonic())) if running and not job.busy else 0
        return dict(running=running, busy=job.busy, provider=job.provider, mode=job.mode,
                    symbol=job.symbol, market=job.market, simulated=job.simulated, steps=job.steps,
                    budget=job.budget, interval=job.interval, trades=job.trades, nextIn=next_in,
                    remaining=job.steps - job.completed if running else 0, logs=list(job.logs))


def stop(uid):
    with _LOCK:
        job = _RUNS.get(uid)
        if job:
            job.finish("任务已停止，未完成的结果将被丢弃")
        return status(uid)


def forget(uid):
    """Stop the account's worker and release its in-memory profile and log."""
    with _LOCK:
        job = _RUNS.pop(uid, None)
        if job:
            job.finish("账户已注销")
            job.logs.clear()


def handle(uid, payload):
    if not isinstance(payload, dict) or payload.get("action") not in ("start", "once", "stop"):
        raise ValueError("未知的 Agent 请求")
    if payload["action"] == "stop":
        return stop(uid)
    if _connect is None:
        raise ValueError("模拟服务尚未准备就绪")
    job = _parse(uid, payload)
    with _LOCK:
        old = _RUNS.get(uid)
        if old and not old.cancel.is_set():
            raise ValueError("已有任务运行中，请先停止它")
        if old:
            job.logs.extend(old.logs)
        _RUNS[uid] = job
        mode = "仅建议" if job.mode == "suggest" else "自动模拟"
        job.record("info", f"{job.symbol} · {mode} · 最多 {job.steps} 轮")
        threading.Thread(target=_worker, args=(job,), daemon=True).start()
        return status(uid)


def _unique_object(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError
    return result


def _post(url, body, headers, timeout):
    data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
    request = urllib.request.Request(url, data, {"Content-Type": "application/json", **headers})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(65537)
            if len(raw) > 65536:
                raise _Halt("服务返回内容过长，本轮未执行")
    except urllib.error.HTTPError as error:
        error.close()
        raise _Halt(f"服务返回 HTTP {error.code}，请核对接入配置") from None
    except OSError:
        if url.startswith("http://127.0.0.1:"):
            raise _Halt("无法连接本机 Agent，请启动 start-agent.cmd 并核对端口") from None
        raise _Halt("模型请求超时或无法连接，请检查网络") from None
    return json.loads(raw, object_pairs_hook=_unique_object)


def _cloud(job, context):
    user = json.dumps(context, ensure_ascii=False, allow_nan=False)
    headers = {"Authorization": "Bearer " + job.key}
    if job.provider == "openai":
        body = dict(model=job.model, instructions=_PROMPT, input=user, store=False, max_output_tokens=1024)
    elif job.provider == "claude":
        headers = {"x-api-key": job.key, "anthropic-version": "2023-06-01"}
        body = dict(model=job.model, system=_PROMPT, max_tokens=1024,
                    messages=[{"role": "user", "content": user}])
    else:
        body = dict(model=job.model, max_tokens=1024,
                    messages=[{"role": "system", "content": _PROMPT}, {"role": "user", "content": user}])
    response = _post(_CLOUD[job.provider], body, headers, 45)
    if job.provider == "openai":
        texts = [part["text"] for entry in response["output"] if entry["type"] == "message"
                 for part in entry["content"] if part["type"] == "output_text"]
        if response.get("status") != "completed" or len(texts) != 1:
            raise ValueError
        text = texts[0]
    elif job.provider == "claude":
        texts = [part["text"] for part in response["content"] if part["type"] == "text"]
        if response.get("stop_reason") != "end_turn" or len(texts) != 1:
            raise ValueError
        text = texts[0]
    else:
        choice = response["choices"][0]
        if choice.get("finish_reason") != "stop":
            raise ValueError
        text = choice["message"]["content"]
    return json.loads(text, object_pairs_hook=_unique_object)


def _decide(job, context):
    job.check()
    if job.provider == "demo":
        if context["price"] > context["prev"] and not context["held"]:
            return "buy"
        if context["price"] < context["prev"] and context["available"]:
            return "sell"
        return "hold"
    try:
        if job.provider in _BRIDGES:
            result = _post(f"http://127.0.0.1:{job.port}/decide",
                           {"provider": job.provider, **context}, {"X-Paper-Agent": "1"}, 85)
        else:
            result = _cloud(job, context)
        if not isinstance(result, dict) or set(result) != {"action"} or result["action"] not in _SIDES:
            raise ValueError
        return result["action"]
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
        raise _Halt("服务未返回合规的单一交易方向，本轮未执行") from None


def _snapshot(db, job, prices):
    quote = prices.get(job.symbol)
    if (not quote or quote.get("symbol") != job.symbol or quote.get("market") != job.market
            or quote.get("simulated") is not job.simulated):
        raise _Halt("报价缺失或来源已切换，请刷新标的后重启")
    if quote.get("stale") or quote.get("snapshot"):
        raise _Halt("报价超出 60 秒或时间不可核验，请在有最新行情时重试")
    for field_name in ("price", "prev"):
        value = quote.get(field_name)
        if type(value) not in (float, int) or not 0 < value <= 10**9:
            raise _Halt("标的报价无效，任务已停止")
    multiplier = quote.get("multiplier", 1)
    if type(multiplier) not in (int, float) or not 0 < multiplier <= 10**9:
        raise _Halt("合约乘数无效，任务已停止")
    state = engine.state(db, job.uid, prices, history=equity_history.public_minutes)
    wallet = state["wallets"][job.market]
    if wallet["locked"]:
        # A liquidation detected while inspecting the book must survive the stop.
        db.commit()
        raise _Halt("模拟账户已爆仓，任务已停止")
    if any(o["symbol"] == job.symbol and o["status"] == "pending" for o in state["orders"]):
        raise _Halt("该标的有待成交委托，请先处理后再运行")
    position = next((p for p in state["positions"] if p["symbol"] == job.symbol), None)
    if position and (position["side"] != "long" or position["leverage"] != 1
                     or position.get("mixedLeverage") or position["stale"]):
        raise _Halt("仅支持行情来源一致、无杠杆的多头持仓")
    context = dict(symbol=job.symbol, market=job.market, simulated=job.simulated,
                   price=quote["price"], prev=quote["prev"],
                   held=position["qty"] if position else 0, available=position["available"] if position else 0)
    return context, wallet


def _protection(job, side, context):
    costs = engine.CONFIG[job.market]["costs"]
    terms = execution_terms(dict(costs, protectBps=min(100, costs["protectBps"])),
                            side, "market", context["price"])
    return terms["protection"]


def _quantity(job, side, context, wallet, multiplier):
    cfg = engine.CONFIG[job.market]
    cap = min(Decimal(job.budget), Decimal(wallet["initial"]) / 10)
    if side == "buy":
        cap = min(cap, Decimal(str(wallet["availableExact"])))
    # Use the high end of the Agent's price band even for sales. Both the
    # notional turnover and commission count against this safety limit.
    qty = size_order(cap, _protection(job, "buy", context), multiplier, 1, cfg["lot"],
                     "percent", 10000, cfg["costs"], side)["qty"]
    if side == "sell":
        qty = min(qty, context["available"])
    lot = engine.CONFIG[job.market]["lot"]
    return qty - qty % lot


def _prices(db, job):
    job.check()
    symbols = sorted({*engine.symbols(db, job.uid), job.symbol})
    return market.order_quotes(symbols, engine.pending_symbols(db, job.uid))


def _insufficient(job, context, multiplier, side):
    if side == "sell" and not context["available"]:
        return "无可卖持仓"
    cfg = engine.CONFIG[job.market]
    unit_cost = _protection(job, "buy", context) * cfg["lot"] * Decimal(str(multiplier))
    unit_cost += fee_for(cfg["costs"], side, unit_cost, cfg["lot"])
    currency = engine.CONFIG[job.market]["currency"]
    return f"预算或可用资金不足，1 倍下最少需要 {unit_cost:,.2f} {currency}"


def _step(job):
    # Neither a database transaction nor the cancellation lock spans a network request.
    with closing(_connect()) as db:
        prices = _prices(db, job)
        with db:
            db.execute("BEGIN IMMEDIATE")
            before, wallet = _snapshot(db, job, prices)
            multiplier = prices[job.symbol].get("multiplier", 1)
    side = _decide(job, before)
    job.check()
    label = f"{job.symbol} · {_SIDES[side]}"
    if side == "hold":
        return "suggest", f"{label} · 现价 {before['price']}"
    if job.mode == "suggest":
        qty = _quantity(job, side, before, wallet, multiplier)
        suffix = (f"{qty} 单位 · 参考价 {before['price']}" if qty
                  else _insufficient(job, before, multiplier, side))
        return "suggest", f"建议 {label} · {suffix}"
    # The model cannot issue an order. Re-price and re-check holdings, size and
    # spend on the server, then commit only if this exact run is still active.
    with closing(_connect()) as db:
        prices = _prices(db, job)
        with db:
            db.execute("BEGIN IMMEDIATE")
            current, wallet = _snapshot(db, job, prices)
            if current["held"] != before["held"] or abs(current["price"] / before["price"] - 1) > 0.01:
                raise _Halt("持仓已变化或价格偏离超过 1%，已停止任务")
            if prices[job.symbol].get("multiplier", 1) != multiplier:
                raise _Halt("合约乘数发生变化，请核对合约信息后重启")
            qty = _quantity(job, side, current, wallet, multiplier)
            if not qty:
                return "info", f"{label}未执行 · {_insufficient(job, current, multiplier, side)}"
            with _LOCK:
                job.check()
                if job.trades >= _MAX_TRADES:
                    raise _Halt("已达到模拟成交上限")
                payload = dict(action="order", symbol=job.symbol, type="market", side=side, qty=qty, leverage=1,
                               protectionPrice=format(_protection(job, side, current), "f"))
                try:
                    order = engine.action(db, job.uid, payload, prices, history=equity_history.public_minutes)["order"]
                except ValueError:
                    raise _Halt("模拟账户拒绝委托，请检查余额和持仓") from None
                if order["status"] == "cancelled":
                    return "info", f"模拟委托已撤销 · {order['reason']}"
                db.execute("UPDATE sim_orders SET reason=?, agent_budget=? WHERE uid=? AND id=?",
                           ("Agent 模拟", str(min(job.budget, wallet["initial"] / 10)), job.uid, order["id"]))
                db.commit()
                job.trades += 1
                if order["status"] == "pending":
                    return "info", f"模拟委托 {label} {qty} 单位 · 等待公开行情新增成交量"
                return "filled", f"模拟成交 {label} {qty} 单位 · 成交价 {order['price']}"


def _worker(job):
    try:
        while True:
            with _LOCK:
                job.check()
                job.busy = True
            kind, message = _step(job)
            with _LOCK:
                job.check()
                job.record(kind, message)
                job.completed += 1
                job.busy = False
                if job.completed >= job.steps or job.trades >= _MAX_TRADES:
                    job.finish(f"任务结束 · 已运行 {job.completed} 轮，模拟委托 {job.trades} 笔")
                    return
                job.next_at = min(time.monotonic() + job.interval, job.end)
            if job.cancel.wait(max(0, job.next_at - time.monotonic())):
                return
    except _Halt as exc:
        with _LOCK:
            job.finish(str(exc), "error")
    except Exception:
        # Do not forward provider bodies, user input, traces or key-bearing URLs.
        with _LOCK:
            job.finish("任务未完成，请检查行情与服务配置", "error")
