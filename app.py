"""Run python app.py --open to start the local simulation."""
import argparse
from collections import defaultdict, deque
from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import threading
import time
from urllib.parse import urlsplit, parse_qs
import urllib.request
import webbrowser

import auth
import agent
import engine
import position_trend
import equity_history
import market
import concepts
import moves
import news
import distribution
import freshness
import intraday
import sessions
import lb_auth
import quote_providers

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("PAPER_DATA", ROOT / "local")).resolve()
DEFAULTS = ["sh600519", "sz300750", "sz000001", "hk00700", "usAAPL", "usNVDA"]
LIMITS = defaultdict(deque)
LOCK = threading.Lock()
MIMES = {".js":"text/javascript", ".css":"text/css", ".html":"text/html", ".svg":"image/svg+xml",
         ".png":"image/png", ".webmanifest":"application/manifest+json"}
PUBLIC_PAGES = {"/":"index.html", "/sw.js":"sw.js", "/app.webmanifest":"app.webmanifest",
                "/restart":"restart.html", "/favicon.ico":"icon-192.png"}


def connect():
    db = sqlite3.connect(DATA / "paper.db", timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def initialize():
    DATA.mkdir(exist_ok=True, parents=True, mode=0o700)
    market.CLOSE_DIR = DATA
    with closing(connect()) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        auth.init(db, DATA)
        engine.init(db)


def rate_limit(action, per_minute):
    now = time.monotonic()
    with LOCK:
        q = LIMITS[action]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= per_minute:
            raise ValueError("请求过于频繁，请稍后重试")
        q.append(now)


def check_symbol(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._^:-]{2,42}", value):
        raise ValueError("无效的证券代码")
    return value


def watchlist(db, uid):
    return [r[0] for r in db.execute("SELECT symbol FROM watchlist WHERE uid=? ORDER BY id", (uid,))]


def create_portfolio(db, uid, tiers=None, watched=None):
    engine.setup(db, uid, tiers or {})
    db.executemany("INSERT INTO watchlist(uid,symbol) VALUES(?,?)",
                   ((uid, sym) for sym in (DEFAULTS if watched is None else watched)))


def snapshot(db, user):
    return {"user": auth.public(user), "watch": watchlist(db, user["id"]),
            "remembered": bool(user["account"] and user["remembered"]), "rememberDays": auth.REMEMBER_DAYS,
            "sessionId": auth.digest("alerts", str(user["id"]))[:24],
            "config": engine.CONFIG, "providers": auth.providers()}


def ui_quote(q):
    view = freshness.display_quote(freshness.annotate(q))
    if view:
        view.update(intraday.candle_clock(view))
        interval = market.refresh_ms(view)
        if interval:
            view["refreshMs"] = interval
    return view


def quotes_for(symbols, *, fast=False):
    if not symbols:
        return {}
    items = market.quotes(symbols, fast=True) if fast else market.quotes(symbols)
    return {s: ui_quote(q) for s,q in items.items()}


def ui_overview(group):
    overview = market.overview(group)
    session = sessions.status(group)
    result = dict(overview, session=session, moves=moves.market_moves(overview) if overview.get("asof") else None,
                  globalIndices=[ui_quote(q) for q in overview["globalIndices"]])
    if group == "CN":
        result["concepts"] = concepts.overview(session)
        industry = result["concepts"]["industryReport"]
        if industry["rows"]:
            result.update(sectors=industry["rows"], sectorFetchedAt=industry["fetchedAt"], sectorAsOf=None,
                          sectorSource="同花顺 · 行业资金流" + ("快照" if industry["snapshot"] else ""))
        elif not result["concepts"]["rows"]:
            result["concepts"] = None
    if group == "US":
        result.update(beijingAsOf=freshness.beijing_stamp(overview.get("asof")),
                      beijingSession=freshness.beijing_session(session),
                      sectorBeijingAsOf=freshness.beijing_stamp(overview.get("sectorAsOf")))
        for group_key in ("indices", "gainers", "losers"):
            result[group_key] = [freshness.display_quote(q) for q in overview.get(group_key, [])]
        result["sectors"] = [dict(row, beijingAsOf=freshness.beijing_stamp(row.get("asof")))
                             for row in overview.get("sectors", [])]
        comparison = overview.get("comparison")
        if comparison:
            result["comparison"] = dict(comparison,
                beijingAsOf=freshness.beijing_stamp(comparison.get("asof")),
                beijingPrevAsOf=freshness.beijing_stamp(comparison.get("prevAsOf")))
    return result


def ui_detail(symbol, period):
    result = market.detail(symbol, period)
    q = ui_quote(result["quote"])
    out = dict(result, quote=q)
    if (period in ("day", "week", "month") and not result.get("snapshot")
            and "快照" not in (result.get("source") or "")):
        bars = intraday.display_candles(result.get("bars") or [], q, period)
        if bars and bars[-1].get("forming"):
            out.update(bars=bars, asof=bars[-1]["time"])
    if freshness.venue_for(q) in ("US", "USOPT", "USFUT"):
        out["source"] = (result.get("source") or "").replace(" · 美东时间", "")
        if period in ("time", "5d"):
            bars, axis = intraday.beijing_chart(q, result.get("bars") or [], result.get("timeAxis"))
            out.update(bars=bars, timeAxis=axis, asof=bars[-1]["time"] if bars else "")
        # Each print carries its own exchange date. Midnight must not borrow
        # the date of a later quote or of the first row in the tape.
        out["ticks"] = [dict(row, time=stamp) for row in result.get("ticks") or []
                        if (stamp := freshness.beijing_stamp(row.get("asof") or row.get("time"),
                                                             row.get("epoch")))]
    return out


def process(db, uid, payload=None):
    symbols = set(engine.symbols(db, uid))
    if payload and payload.get("action") == "order":
        symbols.add(check_symbol(payload.get("symbol")))
    quotes = market.order_quotes(sorted(symbols), engine.pending_symbols(db, uid))
    with db:
        db.execute("BEGIN IMMEDIATE")
        result = {}
        state = engine.state(db, uid, quotes, history=equity_history.public_minutes)
        if payload:
            if payload.get("action") == "order":
                quote = quotes.get(payload["symbol"])
                if not quote:
                    raise ValueError("当前暂无可用报价")
                if quote["simulated"] != payload.get("simulated"):
                    raise ValueError("行情来源已切换，请重新确认报价")
            result = engine.action(db, uid, payload, quotes, history=equity_history.public_minutes)
            state = engine.state(db, uid, quotes, history=equity_history.public_minutes)
        state["sessions"] = {key:freshness.beijing_session(
            sessions.us_stock_session() if key == "US" else sessions.status(key)) for key in engine.CONFIG}
        return {**result, "state": state}


def settle():
    next_restore={}
    while True:
        time.sleep(5)
        try:
            with closing(connect()) as db:
                users = engine.active_users(db)
                if not users:
                    continue
                symbols = sorted({s for uid in users for s in engine.symbols(db, uid)})
                prices = market.order_quotes(symbols, engine.pending_symbols(db))
                for uid in users:
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        engine.state(db, uid, prices, history=equity_history.public_minutes)
                    if next_restore.get(uid,0)<=time.monotonic():
                        with db:
                            db.execute("BEGIN IMMEDIATE")
                            pending=equity_history.restore_intervals(db,uid)
                        next_restore[uid]=time.monotonic()+(5 if pending else 600)
        except Exception as exc:
            print("后台结算将在下一轮重试", type(exc).__name__)


class LoginRequired(Exception):
    pass


def _position_history(symbol):
    """Request only public minute bars. The database transaction never waits on HTTP."""
    if market.OFFLINE:
        return []
    key = ("position-minutes",symbol)
    def load():
        try:
            return dict(rows=market.position_minutes(symbol))
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            return dict(rows=[])
    market._schedule(key, load, lambda r: 180 if r["rows"] else 20)
    return (market._get(key) or {}).get("rows",[])


def longbridge(user, data, *, post=False):
    """Local account management only. Never forward HTTP fields to the OAuth client."""
    if not user or not user["account"]:
        raise LoginRequired()
    if post:
        if set(data) != {"action"} or data["action"] not in ("start", "disconnect"):
            raise ValueError("请选择绑定或解绑长桥行情")
    elif data:
        raise ValueError("查询长桥状态无需额外参数")
    try:
        if post:
            if data["action"] == "start":
                lb_auth.start()
            else:
                lb_auth.disconnect()
        status = lb_auth.status()
        if (status["state"] not in ("connected", "waiting", "error", "offline", "unbound")
                or not isinstance(status["message"], str) or not isinstance(status["bound"], bool)):
            raise ValueError()
        return {key: status[key] for key in ("state", "message", "bound")}
    except Exception:
        raise ValueError("本机长桥授权服务暂不可用，请稍后重试") from None


class Actions:
    """Domain operations shared by the local desktop and the optional HTTP interface."""
    cookie = None
    cookie_age = None

    def _replace_session(self, db, token, uid, remember, recovery=None):
        auth.logout(db, token)
        self.cookie = auth.session(db, uid, remember=remember)
        self.cookie_age = auth.REMEMBER_DAYS * 86400 if remember else None
        return {**snapshot(db, auth.current(db, self.cookie)), "recovery": recovery}

    def read_api(self, db, user, path, data):
        group = data.get("market", "")
        if group and group not in (*engine.CONFIG, "INDEX"):
            raise ValueError("市场不存在")
        if path == "/api/overview":
            group = group if group in ("CN","US","HK") else "CN"
            return ui_overview(group)
        if path == "/api/concept":
            return concepts.detail(data.get("id"))
        if path == "/api/calendar":
            if group not in engine.CONFIG:
                raise ValueError("请指定支持的交易市场")
            session, days = sessions.status(group), sessions.upcoming(group)
            if group in ("US", "USOPT", "USFUT"):
                return dict(session=session, beijingSession=freshness.beijing_session(session),
                            days=[dict(day, beijingHours=freshness.beijing_hours(day)) for day in days])
            return {"session":session, "days":days}
        if path == "/api/context":
            return news.context(check_symbol(data.get("subject","")),data.get("date",""))
        if path == "/api/search":
            return [ui_quote(q) for q in market.search(data.get("q","")[:48].strip(), group)]
        if path == "/api/detail":
            period = data.get("period","day")
            if period not in ("time","5d","day","week","month"):
                raise ValueError("周期不存在")
            symbol=check_symbol(data.get("symbol"))
            detail=ui_detail(symbol,period)
            return dict(detail,trades=position_trend.trade_markers(db,user["id"],symbol) if user else [])
        if path == "/api/quotes":
            symbols = list(dict.fromkeys(check_symbol(s) for s in data.get("symbols","").split(",") if s))
            if len(symbols)>100:
                raise ValueError("单次最多查询 100 只")
            return quotes_for(symbols, fast=data.get("fast") == "1")
        if not user:
            raise LoginRequired()
        if path == "/api/longbridge":
            return longbridge(user, data)
        if path == "/api/quote-providers":
            if not user["account"]:
                raise LoginRequired()
            if data:
                raise ValueError("查询行情授权无需额外参数")
            return quote_providers.status()
        if path == "/api/state":
            return process(db, user["id"])
        if path == "/api/position-trend":
            if data.get("scope")=="account":
                market_name=data.get("market") or ""
                run=str(data.get("run") or "")
                if not isinstance(market_name,str) or (run and not re.fullmatch("[1-9][0-9]{0,18}",run)):
                    raise ValueError("无效的账户记录")
                with db:
                    if not db.in_transaction:
                        db.execute("BEGIN IMMEDIATE")
                    return equity_history.read(db,user["id"],market_name,run,data.get("range","all"),
                                               engine._now(),engine.CONFIG,equity_history.public_minutes)
            if data.get("scope") not in (None,"position"):
                raise ValueError("不支持的持仓视图")
            symbol = check_symbol(data["symbol"]) if data.get("symbol") else ""
            cycle = str(data.get("cycle") or "")
            if cycle and not re.fullmatch("[1-9][0-9]{0,18}",cycle):
                raise ValueError("持仓记录编号无效")
            with db:
                if not db.in_transaction:
                    db.execute("BEGIN IMMEDIATE")
                return position_trend.read(db,user["id"],symbol,cycle,data.get("range","today"),
                                           engine._now(),_position_history)
        if path == "/api/agent":
            return agent.status(user["id"])
        if path == "/api/records":
            return [engine._public_order(dict(row)) for row in db.execute(
                "SELECT * FROM sim_orders WHERE uid=? ORDER BY id DESC", (user["id"],))]

    def write_api(self, db, user, token, path, data):
        if path == "/api/start":
            if not user:
                rate_limit("guest", 60)
                uid = auth.new_guest(db)
                create_portfolio(db, uid)
                self.cookie = auth.session(db, uid)
                self.cookie_age = auth.SESSION_DAYS * 86400
                user = auth.current(db, self.cookie)
            return snapshot(db, user)
        if not user:
            raise LoginRequired()
        if path == "/api/longbridge":
            return longbridge(user, data, post=True)
        if path == "/api/quote-providers":
            if not user["account"]:
                raise LoginRequired()
            rate_limit("quote-providers", 20)
            return quote_providers.manage(data)
        uid = user["id"]
        if path in ("/api/remember", "/api/login", "/api/register"):
            if type(data.get("remember", False)) is not bool:
                raise ValueError("请选择是否记住登录")
        if path in ("/api/remember", "/api/delete-account"):
            # Recheck under the write lock so an expired session or an account
            # switched in another tab cannot change the selected user.
            db.execute("BEGIN IMMEDIATE")
            current = auth.current(db, token)
            if not current or current["id"] != uid:
                raise LoginRequired()
            if path == "/api/remember":
                if not current["account"] or "remember" not in data:
                    raise ValueError("请登录后选择是否记住登录")
                return self._replace_session(db, token, uid, data["remember"])
            rate_limit("delete-account", 10)
            auth.confirm_deletion(current, data)
            engine.delete_portfolio(db, uid)
            auth.delete_user(db, current)
            agent.forget(uid)
            self.cookie = ""
            return {"ok": True}
        if path == "/api/agent":
            rate_limit("agent", 30)
            return agent.handle(uid, data)
        if path == "/api/trade":
            if data.get("action") in ("reset","configure"):
                agent.stop(uid)
            return process(db, uid, data)
        if path == "/api/watch":
            sym = check_symbol(data.get("symbol"))
            db.execute("BEGIN IMMEDIATE")
            if not auth.current(db, token):
                raise LoginRequired()
            if data.get("add"):
                if len(watchlist(db,uid)) >= 100:
                    raise ValueError("自选股已达 100 只")
                db.execute("INSERT OR IGNORE INTO watchlist(uid,symbol) VALUES(?,?)", (uid,sym))
            else:
                db.execute("DELETE FROM watchlist WHERE uid=? AND symbol=?", (uid,sym))
            return {"watch":watchlist(db,uid)}
        if path == "/api/logout":
            agent.stop(uid)
            auth.logout(db, token)
            self.cookie = ""
            return {"ok":True}
        if path == "/api/code":
            rate_limit("code", 6)
            auth.send_code(db, data.get("contact",""))
            return {"ok":True}
        rate_limit("auth", 20)
        agent.stop(uid)
        recovery = None
        if path == "/api/register":
            uid, recovery = auth.register(db, data)
            create_portfolio(db, uid, data.get("tiers"), watchlist(db,user["id"]) if not user["account"] else None)
        elif path == "/api/login":
            uid = auth.login(db, data)
        elif path == "/api/recover":
            uid, recovery = auth.reset(db, data)
            db.commit()
            agent.stop(uid)
        elif path == "/api/password":
            uid, recovery = auth.reset(db, data, user)
        elif path == "/api/bind":
            auth.bind(db, user, data)
        else:
            return None
        remember = (data.get("remember", False) if path in ("/api/register", "/api/login")
                    else path == "/api/bind" and bool(user["remembered"]))
        return self._replace_session(db, token, uid, remember, recovery)


class Handler(Actions, BaseHTTPRequestHandler):
    server_version = "PaperTrade"
    def log_message(self, *args):
        pass

    def respond(self, status, data, mime="application/json"):
        if mime == "application/json":
            data = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime if mime=="image/png" else mime+"; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if self.cookie is not None:
            age = self.cookie_age if self.cookie else 0
            lifetime = f"; Max-Age={age}" if age is not None else ""
            self.send_header("Set-Cookie", f"tide{self.server.server_port}={self.cookie}; HttpOnly; Path=/; SameSite=Strict{lifetime}")
        self.end_headers()
        self.wfile.write(data)

    def reject_early(self, status, message):
        # Windows can reset the connection on close if an early rejection left
        # POST bytes unread. Send the refusal first, then discard a bounded body.
        self.respond(status, {"error":message})
        if self.command == "POST":
            length = self.headers.get("Content-Length", "")
            if re.fullmatch(r"[0-9]{1,5}", length) and 0 < int(length) <= 16384:
                try:
                    self.connection.settimeout(0.2)
                    self.rfile.read(int(length))
                except OSError:
                    pass

    def dispatch(self):
        self.cookie = None
        self.cookie_age = None
        host = self.headers.get("Host")
        port = self.server.server_port
        if host not in (f"localhost:{port}", f"127.0.0.1:{port}"):
            return self.reject_early(403, "仅可本机使用")
        parts = urlsplit(self.path)
        path = parts.path
        if self.command == "GET":
            if path == "/api/health":
                return self.respond(200, {"app":"tide-paper"})
            if path in ("/install","/install/"):
                return self.respond(200,distribution.landing(control=getattr(self.server,"control","")),"text/html")
            if path.startswith("/download/"):
                return distribution.download(self,path.removeprefix("/download/"))
            if path in PUBLIC_PAGES or re.fullmatch(r"/static/[\w.-]+\.(js|css|svg|png)", path):
                file = ROOT / "static" / PUBLIC_PAGES.get(path,path.split("/")[-1])
                if file.is_file():
                    return self.respond(200, file.read_bytes(), MIMES[file.suffix])
        if self.headers.get("X-Paper") != "1" or self.headers.get("Origin", "http://"+host) != "http://"+host:
            return self.reject_early(403, "请从本地应用访问")
        jar = SimpleCookie()
        jar.load(self.headers.get("Cookie", ""))
        entry = jar.get(f"tide{port}")
        token = entry.value if entry else ""
        if self.command == "POST":
            length = int(self.headers.get("Content-Length", 0))
            if self.headers.get_content_type() != "application/json" or not 0 < length <= 16384:
                return self.reject_early(400, "请求格式错误")
            data = json.loads(self.rfile.read(length))
            if path=="/api/stop-service":
                control = getattr(self.server,"control","")
                if (not control or self.headers.get("Origin")!="http://"+host
                        or not isinstance(data,dict) or data.get("control")!=control):
                    return self.respond(403,{"error":"请在当前安装页操作"})
                self.respond(200,{"ok":True})
                self.server.shutdown()
                return
            if not isinstance(data, dict) or any(not isinstance(v, str) for k,v in data.items()
                    if k in ("login","contact","name","password","oldPassword","code","recovery","mode")):
                raise ValueError("无效输入")
        else:
            data = {k: v[0] for k,v in parse_qs(parts.query, max_num_fields=8).items()}
        if path == "/api/longbridge" and parts.query:
            raise ValueError("长桥行情管理不接受网址参数")
        if path == "/api/quote-providers" and parts.query:
            raise ValueError("行情授权管理不接受网址参数")
        with closing(connect()) as db, db:
            user = auth.current(db, token)
            expected = self.headers.get("X-Paper-Session")
            if expected and path != "/api/start" and (
                    not user or expected != auth.digest("alerts", str(user["id"]))[:24]):
                raise LoginRequired()
            if self.command == "GET":
                result = self.read_api(db, user, path, data)
            else:
                result = self.write_api(db, user, token, path, data)
        if result is None:
            return self.respond(404, {"error":"未找到页面"})
        self.respond(200, result)

    def run(self):
        try:
            self.dispatch()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass
        except LoginRequired:
            self.respond(401, {"error":"会话已过期，请刷新页面"})
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as exc:
            self.cookie = None
            message = str(exc) if type(exc) is ValueError and re.match(r"[\u4e00-\u9fffA-Z]", str(exc)) else "输入或行情数据有误"
            self.respond(400, {"error": message[:150]})
        except Exception as exc:
            self.cookie = None
            print("请求失败", type(exc).__name__)
            self.respond(500, {"error":"暂时无法处理，请稍后重试"})

    do_GET = do_POST = run

class LocalServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR can put two independent ledgers on the same port.
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--install-page", action="store_true")
    parser.add_argument("--portal-control", action="store_true", help="允许从本机安装页确认停止当前服务")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}/"
    page = url + ("install" if args.install_page else "")
    try:
        server = LocalServer(("127.0.0.1",args.port), Handler)
    except OSError:
        if args.open or args.install_page:
            with urllib.request.urlopen(url+"api/health",timeout=2) as res:
                if json.load(res).get("app") == "tide-paper":
                    webbrowser.open(page)
                    return
        raise
    if args.install_page or args.portal_control:
        server.control = secrets.token_urlsafe(24)
    initialize()
    market.warmup()
    agent.start(connect)
    threading.Thread(target=settle, daemon=True).start()
    print("潮汐模拟盘", page, "  按 Ctrl+C 停止服务", flush=True)
    if args.open or args.install_page:
        webbrowser.open(page)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    serve()
