"""Desktop paper order ticket, ledgers and bounded Agent runs."""
import csv
import time
from decimal import Decimal, ROUND_HALF_UP, localcontext

from PySide6.QtCore import Qt, QTimer, QRegularExpression, QSignalBlocker, QPointF, QRectF
from PySide6.QtGui import QColor, QRegularExpressionValidator, QPainter, QPen, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QSlider, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)
from native_detail import QuoteExpiry, manual_match_note, multiplier_text
from native_trend import PositionTrendDialog
from native_ui import MARGIN_MODES, margin_name, prefer_quote, quote_stamp, quote_zone, source_name
from sessions import CRYPTO_FUTURES
from funds import execution_terms, fee_for, size_order, slipped


SIDES = {"buy": "买入", "sell": "卖出", "short": "卖出开空", "cover": "买入平空"}
STATUS = {"pending": "待成交", "filled": "已成交", "cancelled": "已撤单", "rejected": "已拒绝"}
PROVIDERS = {
    "demo": "内置策略 · 免密钥", "local": "本机接口 · 免密钥",
    "harness": "DeepSeek Harness · 本机桥接", "trae": "TRAE CN · 本机桥接",
    "openai": "ChatGPT · OpenAI API", "claude": "Claude · Anthropic API",
    "deepseek": "DeepSeek API", "doubao": "豆包 · 火山方舟", "kimi": "Kimi · 月之暗面",
}
BRIDGES = {"local", "harness", "trae"}
LOGS = {"info": "任务", "suggest": "信号", "filled": "成交", "pending": "委托", "error": "异常"}
MARGIN_INFO = {
    "cross":"本账户全部资金共同承担风险。权益归零时，平掉本账户所有持仓。",
    "isolated":"同一合约合并计算，亏损以该合约保证金为限，开仓费另计。强平只平该合约并撤销其挂单。",
}


def price(x):
    return "—" if x is None else f"{x:,.8f}".rstrip("0").rstrip(".")


def money(x):
    return "—" if x is None else f"{x:,.2f}"


def slip_amount(value):
    # Small fills can incur a sub-cent price change. Match the ledger's 8 places.
    with localcontext() as ctx:
        ctx.prec = 50
        amount = Decimal(str(value)).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
        return money(amount) if amount == round(amount, 2) else price(amount)


def position_multiple(p):
    value = p.get("effectiveLeverage") if p.get("mixedLeverage") else None
    return f"{value:.2f}".rstrip("0").rstrip(".") + "×" if value is not None else f"{p['leverage']}×"


def closing_crypto(order):
    return order.get("symbol") in CRYPTO_FUTURES and order["side"] in ("sell", "cover")


def agent_lot_cost(quote, cfg):
    """Estimate the Agent's unleveraged buy reservation, including its tighter price cap."""
    if not quote.get("price") or not cfg:
        return Decimal(0)
    costs, lot = cfg["costs"], cfg["lot"]
    capped = dict(costs, protectBps=min(100, costs["protectBps"]))
    try:
        terms = execution_terms(capped, "buy", "market", quote["price"])
    except ValueError:
        return Decimal(0)
    gross = terms["basis"] * Decimal(str(quote.get("multiplier") or 1)) * lot
    return gross + fee_for(costs, "buy", gross, lot)


def fee_rule(costs, side, currency):
    if costs["unitCents"]:
        return f"每份合约 {costs['unitCents'] / 100:.2f} {currency}"
    rate = costs["feeBps"] + (costs["sellBps"] if side in ("sell", "short") else 0)
    return f"成交额的 {rate/100:g}%，每笔委托最低 {costs['minCents']/100:.2f} {currency}"


def reference_price(quote):
    return f"{quote['price']:.8f}".rstrip("0").rstrip(".") if quote.get("price") else ""


def tint(x):
    return "#df394d" if x and x > 0 else "#009b73" if x and x < 0 else "#17243b"


def status(o):
    return "部分成交" if o["status"] == "pending" and o["filledQty"] else STATUS[o["status"]]


def label(text="", role="muted", wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setProperty("role", role)
    w.setWordWrap(wrap)
    return w


def button(text, fn, role=""):
    b = QPushButton(text)
    b.setProperty("role", role)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(lambda checked=False: fn())
    return b


def combo(options, changed=None):
    box = QComboBox()
    for code, text in options.items():
        box.addItem(text, code)
    if changed:
        box.currentIndexChanged.connect(lambda i: changed())
    return box


def spin(low, high, initial):
    field = QSpinBox()
    field.setRange(low, high)
    field.setValue(initial)
    return field


class LeverageSlider(QSlider):
    """Keep the true integer multiple for keyboard input and accessibility.

    Only the physical distance is nonlinear, so typing a precise value never
    rounds it to the nearest screen pixel.
    """
    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.setAccessibleName("杠杆倍数")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(172)
        self.setFixedHeight(39)
        self.setSingleStep(1)
        self.setTracking(True)
        self.configure(1)

    def configure(self, maximum):
        self.stops = (1, 10, 50, 100, maximum) if maximum > 100 else (
            (1, 3, 5, 7, 9) if maximum == 9 else (1, maximum))
        self.setSliderDown(False)
        self.setRange(1, maximum)
        self.setPageStep(maximum // 50 or 1)
        self.setValue(1)

    def _x(self, segment):
        return 10 + segment * (self.width() - 20) / (len(self.stops) - 1)

    def _handle_x(self):
        for i, (lo, hi) in enumerate(zip(self.stops, self.stops[1:])):
            if self.value() <= hi:
                return self._x(i + (self.value() - lo) / (hi - lo or 1))
        return self._x(len(self.stops)-1)

    def _move(self, x, snap=False):
        last = len(self.stops)-1
        part = min(last, max(0, (x-10) * last / (self.width()-20)))
        index = min(int(part), last-1)
        lo, hi = self.stops[index:index+2]
        tick = round(part)
        value = self.stops[tick] if snap or abs(x-self._x(tick)) <= .5 else round(lo + (part-index) * (hi-lo))
        self.setSliderPosition(value)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return event.ignore()
        point = event.position()
        self.setSliderDown(True)
        if point.y() >= 20 or abs(point.x() - self._handle_x()) > 7:
            self._move(point.x(), snap=point.y() >= 20)
        self.update()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._move(event.position().x())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(False)
            self.update()

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def paintEvent(self, event):
        active = self.isEnabled()
        blue = QColor("#1664e8" if active else "#9dabbf")
        grey = QColor("#dbe4f2" if active else "#e7edf5")
        x = self._handle_x()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            font = QFont(self.font())
            font.setPixelSize(11)
            p.setFont(font)
            for end, color in ((self.width()-10, grey), (x, blue)):
                p.setPen(QPen(color, 4, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(10, 10), QPointF(end, 10))
            for i, value in enumerate(self.stops):
                at = self._x(i)
                p.setPen(Qt.NoPen)
                p.setBrush(blue if at <= x else QColor("#b8c8df") if active else grey)
                p.drawEllipse(QPointF(at, 10), 3.5, 3.5)
                text = f"{value}×"
                width = p.fontMetrics().horizontalAdvance(text) + 2
                left = min(self.width()-width, max(0, at-width/2))
                p.setPen(blue if value == self.value() else QColor("#65758b"))
                p.drawText(QRectF(left, 20, width, 17), Qt.AlignCenter, text)
            if active and (self.hasFocus() or self.isSliderDown()):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(22, 100, 232, 45))
                p.drawEllipse(QPointF(x, 10), 10, 10)
            p.setPen(QPen(QColor("white"), 2))
            p.setBrush(blue)
            p.drawEllipse(QPointF(x, 10), 7, 7)


class FundsSlider(QSlider):
    """A linear percentage track, independent of the leverage scale."""
    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.setRange(0, 10000)
        self.setSingleStep(100)
        self.setPageStep(1000)
        self.setFixedHeight(24)
        self.setMinimumWidth(120)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QSlider::groove:horizontal {height:6px; border-radius:3px; background:#e7e4f5;}
            QSlider::sub-page:horizontal {background:#7354cd; border-radius:3px;}
            QSlider::handle:horizontal {width:14px; margin:-5px 0; background:#7354cd;
                                        border:1px solid white; border-radius:8px;}
            QSlider::sub-page:horizontal:disabled,QSlider::handle:horizontal:disabled {background:#adb4c1;}
        """)

    def _move(self, event):
        self.setSliderPosition(round(self.maximum() * (event.position().x() - 8) / (self.width()-16)))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return event.ignore()
        self.setSliderDown(True)
        self._move(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._move(event)

    def mouseReleaseEvent(self, event):
        if self.isSliderDown() and event.button() == Qt.LeftButton:
            self._move(event)
            self.setSliderDown(False)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


def row(layout, *widgets):
    line = QHBoxLayout()
    line.setSpacing(7)
    for widget in widgets:
        if widget is None:
            line.addStretch()
        else:
            line.addWidget(widget)
    layout.addLayout(line)
    return line


def card(layout, size=0):
    frame = QFrame()
    frame.setObjectName("card")
    box = QVBoxLayout(frame)
    box.setContentsMargins(14, 12, 14, 12)
    box.setSpacing(9)
    layout.addWidget(frame, size)
    return box


def table():
    w = QTableWidget()
    w.setEditTriggers(QAbstractItemView.NoEditTriggers)
    w.setSelectionBehavior(QAbstractItemView.SelectRows)
    w.setSelectionMode(QAbstractItemView.SingleSelection)
    w.setShowGrid(False)
    w.verticalHeader().hide()
    w.verticalHeader().setDefaultSectionSize(54)
    w.horizontalHeader().setMinimumSectionSize(70)
    w.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    return w


def fill(w, headers, rows):
    scroll = w.verticalScrollBar().value()
    w.setUpdatesEnabled(False)
    w.clearContents()
    w.setColumnCount(len(headers))
    w.setHorizontalHeaderLabels(headers)
    w.setRowCount(len(rows))
    for i, cells in enumerate(rows):
        for j, value in enumerate(cells):
            if isinstance(value, QWidget):
                w.setCellWidget(i, j, value)
                continue
            text, color = value if isinstance(value, tuple) else (value, None)
            item = QTableWidgetItem(str(text))
            item.setToolTip(str(text))
            item.setTextAlignment(Qt.AlignCenter)
            if color:
                item.setForeground(QColor(color))
            w.setItem(i, j, item)
    w.verticalScrollBar().setValue(scroll)
    w.setUpdatesEnabled(True)


class TradePage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.epoch = self.selection = self.revision = 0
        self.loading = set()
        self.market = "CN"
        self.tab = "positions"
        self.state = {}
        self.quote = {}
        self.expiry = QuoteExpiry(self, self._expire)
        self.job = {}
        self.posting = self.sending = False
        self.buttons = {}
        self.tabs = {}
        self.rows = []
        self.picker = None
        self.trend_dialog = None

        root = QVBoxLayout(self)
        root.setContentsMargins(15, 12, 15, 10)
        root.setSpacing(12)
        top = card(root)
        self.markets = QHBoxLayout()
        self.session_label = label()
        top.addLayout(self.markets)
        metrics = QGridLayout()
        top.addLayout(metrics)
        self.metrics = {}
        for j, (k, title) in enumerate(zip(
                ("equity", "available", "margin", "frozen", "pnl", "unrealized", "realized"),
                ("账户权益", "可用资金", "持仓占用", "委托冻结", "总盈亏", "浮动盈亏", "已实现盈亏"))):
            name = label(title)
            value = label("—", "heading")
            metrics.addWidget(name, 0, j)
            metrics.addWidget(value, 1, j)
            self.metrics[k] = value
            if j == 0:
                self.equity_label = name

        area = QHBoxLayout()
        area.setSpacing(12)
        root.addLayout(area, 1)
        left = card(area, 4)
        left.parentWidget().setMinimumWidth(350)
        left.parentWidget().setMaximumWidth(445)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background:white;border:0}")
        left.addWidget(self.scroll)
        inner = QWidget()
        self.scroll.setWidget(inner)
        form = QVBoxLayout(inner)
        form.setContentsMargins(0, 0, 3, 0)
        form.setSpacing(8)
        self.pick = button("搜索交易标的", self._search, "soft")
        self.pick.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.detail = button("详情", self._detail)
        row(form, self.pick, self.detail).setStretch(0, 1)
        self.last = label("—", "heading", True)
        self.fresh = label()
        row(form, self.last, self.fresh).setStretch(0, 1)
        self.asof = label("", wrap=True)
        form.addWidget(self.asof)
        self.ticket = QWidget()
        form.addWidget(self.ticket)
        self._build_ticket()
        self.automation = QWidget()
        form.addWidget(self.automation)
        self._build_agent()
        form.addStretch()

        ledger = card(area, 7)
        nav = QHBoxLayout()
        ledger.addLayout(nav)
        for k, title in (("positions", "持仓"), ("pending", "可撤委托"), ("records", "历史委托"), ("agent", "Agent 自动交易")):
            b = button(title, lambda k=k: self._tab(k))
            b.setCheckable(True)
            nav.addWidget(b)
            self.tabs[k] = b
        nav.addStretch()
        nav.addWidget(button("刷新", self.refresh, "soft"))
        self.heading = label("", "heading", True)
        self.trend_button = button("持仓波动", self._show_trend, "soft")
        self.trend_button.setToolTip("查看单个持仓和各账户从初始资金以来的权益、盈亏及强平记录")
        self.export = button("导出记录", self._export)
        self.stop = button("停止任务", lambda: self._send("stop"), "soft")
        row(ledger, self.heading, None, self.trend_button, self.export, self.stop)
        self.run_info = label("", wrap=True)
        ledger.addWidget(self.run_info)
        self.grid = table()
        self.grid.cellDoubleClicked.connect(self._inspect)
        ledger.addWidget(self.grid, 1)
        self.empty = label("", wrap=True)
        self.empty.setAlignment(Qt.AlignCenter)
        ledger.addWidget(self.empty, 1)
        self.note = label("", wrap=True)
        ledger.addWidget(self.note)
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self._auto_refresh)
        self.last_quote_request = 0
        self.reset_session()

    @property
    def config(self):
        return (self.host.session or {}).get("config", {})

    @property
    def cfg(self):
        return self.config.get(self.market, {})

    @property
    def wallet(self):
        return self.state.get("wallets", {}).get(self.market, {})

    @property
    def margin_mode(self):
        return self.wallet.get("marginMode","cross") if self.market.endswith(("FUT","OPT")) else ""

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        self.secret.clear()
        super().hideEvent(event)

    def reset_session(self):
        self.epoch += 1
        self.selection += 1
        self.revision += 1
        if self.picker:
            self.picker.reject()
        if self.trend_dialog:
            self.trend_dialog.reject()
        self.loading.clear()
        self.posting = self.sending = False
        self.margin_request = None
        self.job, self.state, self.quote = {}, {}, {}
        self.expiry.stop()
        self.market = "CN"
        self.secret.clear()
        self.model.clear()
        self.provider.setCurrentIndex(0)
        self.mode.setCurrentIndex(0)
        self.budget.setValue(5000)
        self.interval.setValue(60)
        self.steps.setValue(5)
        self.port.setValue(8766)
        self._markets()
        self._reset_ticket()
        self._tab("positions")
        self._balance()

    def _markets(self):
        if not self.config or self.buttons:
            return
        for k, cfg in self.config.items():
            b = button(cfg["name"], lambda k=k: self._switch(k))
            b.setCheckable(True)
            self.markets.addWidget(b)
            self.buttons[k] = b
        self.markets.addStretch()
        self.markets.addWidget(self.session_label)

    def _get(self, name, path, data, done, fail=None):
        epoch, revision, selection = self.epoch, self.revision, self.selection
        tag = (name, selection if name in ("quote", "default") else revision)
        if tag in self.loading:
            return
        self.loading.add(tag)

        def finish(result, error=False):
            if self.epoch != epoch:
                return
            self.loading.discard(tag)
            if name in ("state", "agent") and revision != self.revision:
                return
            if name in ("quote", "default", "select") and selection != self.selection:
                return
            if error:
                (fail or self.host.notice)(result)
            else:
                done(result)
        self.host.request(path, data, finish, on_error=lambda e: finish(e, True))

    def _auto_refresh(self):
        if self.window().isActiveWindow() and not self.window().isMinimized():
            self.refresh(automatic=True)

    def quote_targets(self):
        if "select" in self.loading or ("quote", self.selection) in self.loading:
            return []
        return [self.quote] if self.quote else []

    def apply_quotes(self, values):
        q = values.get(self.quote.get("symbol"))
        if not q or not self._valid(q) or q.get("market") != self.market:
            return
        if prefer_quote(self.quote, q) is q:
            self.quote = q
            self.expiry.observe(q)
            self._preview()

    def refresh(self, *, automatic=False):
        if not self.config:
            return
        self._markets()
        if not self.posting:
            self._get("state", "/api/state", {}, self._state)
        if self.tab == "agent" and not self.sending:
            self._get("agent", "/api/agent", {}, self._job)
        if "select" in self.loading:
            return
        symbol = self.quote.get("symbol")
        if not symbol:
            self._default()
            return
        now = time.monotonic()
        if automatic and self.quote.get("refreshMs") == 30000 and now-self.last_quote_request < 29.9:
            return
        self.last_quote_request = now

        def update(values):
            q = values.get(symbol) or {}
            if self._valid(q):
                self.apply_quotes(values)
            else:
                self.quote = dict(self.quote, stale=True, delayedMatch=False)
                self.expiry.stop()
                self._preview()
        self._get("quote", "/api/quotes", {"symbols": symbol}, update, lambda _: update({}))

    @staticmethod
    def _valid(q):
        return not q.get("simulated") and (q.get("price") or 0) > 0

    def _default(self):
        def choose(items):
            valid = [q for q in items if q["market"] == self.market and self._valid(q)]
            if valid:
                affordable = [q for q in valid if agent_lot_cost(q, self.cfg) <= self.budget.value()]
                self._use((affordable or valid)[0])
            else:
                self.pick.setText("搜索交易标的")
        self._get("default", "/api/search", {"market": self.market}, choose)

    def _switch(self, market):
        if self.market != market:
            self.selection += 1
            self.loading.discard("select")
            self.market, self.quote = market, {}
            self.expiry.stop()
            self._reset_ticket()
            self._balance()
            self._ledger()
            self._preview()
        self.refresh()

    def select_symbol(self, symbol, side="buy"):
        if isinstance(symbol, dict):
            symbol = symbol.get("symbol")
        self.selection += 1
        token, epoch = self.selection, self.epoch
        self.loading.add("select")
        self.submit.setEnabled(False)
        self.margin_box.setEnabled(False)
        self.leverage_box.setEnabled(False)

        def selected(data):
            if epoch != self.epoch or token != self.selection:
                return
            self.loading.discard("select")
            q = data.get(symbol)
            if not q or q.get("market") not in self.config:
                self._preview()
                return self.host.notice("该标的暂不支持交易")
            self._use(q, side)
            self._tab({"cancel": "pending", "records": "records", "history": "records"}.get(side, "positions"))
            self.refresh()
        self.host.request("/api/quotes", {"symbols": symbol}, selected, on_error=lambda _: selected({}))

    def _use(self, q, side="buy"):
        self.selection += 1
        self.loading.discard("select")
        self.quote, self.market = q, q["market"]
        self.last_quote_request = time.monotonic()
        self.expiry.observe(q)
        self._reset_ticket()
        pos, _ = self._holding()
        if side == "buy" and pos.get("side") == "short":
            side = "cover"
        if side == "sell" and self.cfg["maxLeverage"] > 1 and pos.get("side") != "long":
            side = "short"
        self.direction.setCurrentIndex(max(0, self.direction.findData(side)))
        self._balance()
        self._preview()
        self._ledger()
        self.scroll.verticalScrollBar().setValue(0)

    def _detail(self):
        if self.quote:
            self.host.open_symbol(self.quote["symbol"], self.quote.copy())

    def _search(self):
        dialog = self.picker = QDialog(self)
        dialog.setWindowTitle(self.cfg["name"] + " · 选择交易标的")
        dialog.resize(620, 470)
        box = QVBoxLayout(dialog)
        field = QLineEdit()
        field.setPlaceholderText("输入代码、名称或拼音")
        field.setMaxLength(48)
        box.addWidget(field)
        results = table()
        box.addWidget(results)
        hint = label("正在搜索…")
        box.addWidget(hint)
        matches = []
        timer = QTimer(dialog)
        timer.setSingleShot(True)

        def search():
            query = field.text()
            hint.setText("正在搜索…")

            def display(data):
                if self.picker is not dialog or query != field.text():
                    return
                matches[:] = [q for q in data if q["market"] == self.market]
                fill(results, ["名称", "代码", "最新价", "涨跌幅", "选择"],
                     [[q["name"], q["code"], price(q.get("price")),
                       (f"{q['pct']:+.2f}%" if q.get("pct") is not None else "—", tint(q.get("pct"))),
                       button("选择", lambda q=q: choose(q), "soft")] for q in matches])
                if self.market == "USFUT":
                    results.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
                hint.setText("双击一行选择标的" if matches else "没有匹配的标的")
            self.host.request("/api/search", {"market": self.market, "q": query}, display,
                              on_error=lambda _: display([]), key="trade-search")

        def choose(q):
            if not self._valid(q):
                return hint.setText("暂无有效公开报价，请选择其他标的")
            dialog.accept()
            self._use(q)
        results.cellDoubleClicked.connect(lambda i, j: choose(matches[i]))
        timer.timeout.connect(search)
        field.textChanged.connect(lambda: timer.start(300))
        field.returnPressed.connect(search)
        search()
        dialog.exec()
        self.picker = None
        dialog.deleteLater()

    def _state(self, result):
        self.state = result.get("state", result)
        self._balance()
        self._preview()
        self._ledger()

    def _balance(self):
        for k, b in self.buttons.items():
            b.setChecked(k == self.market)
        w = self.wallet
        self.equity_label.setText("账户权益 · " + self.cfg.get("currency", ""))
        for key, value in self.metrics.items():
            value.setText(money(w.get(key)))
            if key in ("pnl", "realized", "unrealized"):
                value.setStyleSheet("color:" + tint(w.get(key)))
        self.metrics["equity"].setToolTip("初始资金  " + money(w.get("initial")))
        self.metrics["pnl"].setToolTip(f"收益率  {w.get('pct', 0):+.2f}%")
        info = self.state.get("sessions", {}).get(self.market, {})
        self.session_label.setText("爆仓锁定 · 明日重置" if w.get("locked") else info.get("label", ""))
        self.session_label.setToolTip(" · ".join(filter(None, [info.get("reason"), info.get("zone"), info.get("local")])))

    def _build_ticket(self):
        box = QVBoxLayout(self.ticket)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self.direction = combo({}, self._change_direction)
        self.kind = combo({"limit": "限价委托", "market": "市价委托"}, self._preview)
        line = row(box, self.direction, self.kind)
        line.setStretch(0, 1)
        line.setStretch(1, 1)
        self.limit = QLineEdit()
        self.protection = QLineEdit()
        self.protection.setAccessibleName("市价单保护价，留空自动计算")
        self.qty = QLineEdit()
        for field in (self.limit, self.protection):
            field.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{1,10}([.][0-9]{1,8})?")))
        self.qty.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{1,13}")))
        self.price_label, self.qty_label = label(), label()
        self.use_price = button("现价", self._use_reference, "soft")
        row(box, self.price_label, self.limit, self.protection, self.use_price)
        self.crossing = label("", wrap=True)
        box.addWidget(self.crossing)
        row(box, self.qty_label, self.qty)
        # Account-level collateral choice stays available without a quote
        # and after liquidation, independently of order leverage controls.
        self.margin_box = QWidget()
        mode_layout = QVBoxLayout(self.margin_box)
        mode_layout.setContentsMargins(0,0,0,0)
        mode_layout.setSpacing(4)
        self.margin_buttons = {}
        for mode, title in MARGIN_MODES.items():
            b = button(title,lambda mode=mode:self._change_margin(mode))
            b.setCheckable(True)
            b.setAccessibleName("保证金模式 "+title)
            b.setToolTip(MARGIN_INFO[mode])
            b.setStyleSheet("QPushButton:checked:disabled {background:#e4edff;color:#2257aa;border-color:#b8cff6;}")
            self.margin_buttons[mode] = b
        row(mode_layout,label("保证金模式"),*self.margin_buttons.values()).setStretch(0,1)
        self.margin_hint = label("",wrap=True)
        mode_layout.addWidget(self.margin_hint)
        box.addWidget(self.margin_box)
        self.leverage_box = QWidget()
        leverage_layout = QVBoxLayout(self.leverage_box)
        leverage_layout.setContentsMargins(0, 0, 0, 0)
        leverage_layout.setSpacing(3)
        self.lev_label = label("", wrap=True)
        leverage_layout.addWidget(self.lev_label)
        self.leverage_slider = LeverageSlider()
        self.leverage = spin(1, 1250, 1)
        self.leverage.setSuffix("×")
        self.leverage.setButtonSymbols(QSpinBox.NoButtons)
        self.leverage.setAccessibleName("输入杠杆倍数")
        self.leverage.setAlignment(Qt.AlignCenter)
        self.leverage.setMinimumWidth(80)
        self.leverage.setStyleSheet("QSpinBox:enabled{color:#155ed1;font-weight:600;background:#f3f7ff;}")
        row(leverage_layout, self.leverage_slider, self.leverage).setStretch(0, 1)
        box.addWidget(self.leverage_box)
        self.size_mode = "qty"
        self.funds_box = QWidget()
        funds_layout = QHBoxLayout(self.funds_box)
        funds_layout.setContentsMargins(0, 0, 0, 0)
        self.funds_title = label()
        self.funds = QLineEdit()
        self.funds.setMaxLength(40)
        self.funds.setAccessibleName("输入资金预算")
        self.funds.setPlaceholderText("输入资金，最多两位小数")
        self.funds.setToolTip("预算含手续费，按可交易数量向下取整。预计冻结金额见下方。")
        self.funds.setStyleSheet("QLineEdit:focus{border:1px solid #7354cd;}")
        self.funds_currency = label()
        funds_layout.addWidget(self.funds_title)
        funds_layout.addWidget(self.funds, 1)
        funds_layout.addWidget(self.funds_currency)
        box.addWidget(self.funds_box)
        self.funds_scope = label()
        self.funds_slider = FundsSlider()
        self.funds_percent = label()
        self.funds_percent.setMinimumWidth(59)
        self.funds_percent.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.funds_percent.setStyleSheet("color:#6847be;font-weight:600;")
        row(box, self.funds_scope, self.funds_slider, self.funds_percent).setStretch(1, 1)
        self.maximum = label("", wrap=True)
        self.fractions = [button(f"{n}%", lambda n=n: self._fraction(n)) for n in (25, 50, 75, 100)]
        for b in self.fractions:
            b.setStyleSheet("padding:5px 5px")
        row(box, self.maximum, *self.fractions).setStretch(0, 1)
        self.funds_warning = label("", wrap=True)
        self.funds_warning.setStyleSheet("color:#b04b12;")
        self.funds_warning.hide()
        box.addWidget(self.funds_warning)
        self.cost_preview = label("", wrap=True)
        self.cost_preview.setStyleSheet("color:#385375;background:#f3f7fc;border-radius:6px;padding:6px 8px;")
        box.addWidget(self.cost_preview)
        self.estimate = label("", "heading", True)
        box.addWidget(self.estimate)
        self.submit = button("模拟买入", self._submit, "up")
        box.addWidget(self.submit)
        box.addWidget(label("滑点和手续费采用教学模拟值。按后续逐笔成交撮合，无逐笔时按报价和新增量估算。手动撮合要求同一交易时段、延迟 ≤ 20 分钟。旧快照不参与。", wrap=True))
        self.limit.textChanged.connect(self._preview)
        self.protection.textChanged.connect(self._preview)
        self.qty.textChanged.connect(lambda: self._size_from("qty"))
        self.funds.textChanged.connect(lambda: self._size_from("amount"))
        self.funds_slider.valueChanged.connect(lambda: self._size_from("percent"))
        self.funds_slider.sliderReleased.connect(lambda: self._size_from("percent"))
        self.leverage_slider.valueChanged.connect(self.leverage.setValue)
        self.leverage.valueChanged.connect(self._preview)

    def _reset_ticket(self):
        cfg = self.cfg
        self.size_mode = "qty"
        maximum = cfg.get("maxLeverage", 1)
        with QSignalBlocker(self.funds_slider):
            self.funds_slider.setSliderDown(False)
        with QSignalBlocker(self.direction):
            self.direction.clear()
            for side, title in SIDES.items():
                if maximum > 1 or side in ("buy", "sell"):
                    self.direction.addItem(title, side)
        with QSignalBlocker(self.leverage), QSignalBlocker(self.leverage_slider):
            self.leverage_slider.configure(maximum)
            self.leverage.setMaximum(maximum)
            self.leverage.setValue(1)
        self.leverage_box.setVisible(maximum > 1)
        self._preview_margin()
        self.qty_label.setText("数量 · 合约" if maximum > 1 else "数量 · 股")
        self.funds_title.setText("保证金预算" if maximum > 1 else "资金预算")
        self.funds_currency.setText(cfg.get("currency", ""))
        with QSignalBlocker(self.kind), QSignalBlocker(self.limit), QSignalBlocker(self.qty), QSignalBlocker(self.protection):
            self.kind.setCurrentIndex(0)
            self.protection.clear()
            self._use_reference()
            self.qty.setText(str(cfg.get("lot", 1)))

    def _margin_available(self):
        w = self.wallet
        if not self.margin_mode or not w:
            return False
        if "canChangeMarginMode" in w:
            return w["canChangeMarginMode"]
        # Older states have no flag. Check all symbols in this account.
        return not (any(p.get("market")==self.market for p in self.state.get("positions",[])) or
                    any(o.get("market")==self.market and o.get("status")=="pending"
                        for o in self.state.get("orders",[])))

    def _preview_margin(self):
        mode = self.margin_mode
        self.margin_box.setVisible(bool(mode))
        if not mode:
            return
        allowed = self._margin_available()
        self.margin_box.setEnabled(allowed and not self.posting and "select" not in self.loading)
        for key,b in self.margin_buttons.items():
            b.setChecked(key==mode and bool(self.wallet))
        if not self.wallet:
            text = "正在读取账户模式…"
        elif self.margin_request and self.margin_request[0]==self.market:
            text = "正在切换到" + MARGIN_MODES[self.margin_request[1]] + "…"
        else:
            text = MARGIN_INFO[mode]
            if not allowed:
                text += " 清空本账户持仓和挂单后可切换。"
        self.margin_hint.setText(text)

    def _change_margin(self, mode):
        # Only display a new mode after its wallet update has been accepted.
        self._preview_margin()
        if not self.margin_box.isEnabled() or mode == self.margin_mode:
            return
        self.margin_request = (self.market,mode)
        self._post(dict(action="marginMode",market=self.market,marginMode=mode))

    def _change_direction(self):
        with QSignalBlocker(self.qty), QSignalBlocker(self.protection):
            self.protection.clear()
            self.qty.setText(str(self.cfg.get("lot", 1)))
        self._size_from("qty")

    def _size_from(self, mode):
        self.size_mode = mode
        self._preview()

    def _fraction(self, n):
        with QSignalBlocker(self.funds_slider):
            self.funds_slider.setValue(n * 100)
        self._size_from("percent")

    def _use_reference(self):
        if self.kind.currentData() == "market":
            self.protection.clear()
        else:
            self.limit.setText(reference_price(self.quote))

    def _holding(self):
        sym = self.quote.get("symbol")
        pos = next((p for p in self.state.get("positions", []) if p["symbol"] == sym), {})
        order = next((o for o in self.state.get("orders", []) if o["symbol"] == sym and o["status"] == "pending"), {})
        return pos, order

    def _opening_conflict(self, symbol, side, pos):
        if symbol not in CRYPTO_FUTURES or side not in ("buy", "short"):
            return ""
        if pos and pos["side"] != ("long" if side == "buy" else "short"):
            return "已有反向持仓，请先平仓。"
        opposite = "short" if side == "buy" else "buy"
        if any(o["symbol"] == symbol and o["status"] == "pending" and o.get("side") == opposite
               for o in self.state.get("orders", [])):
            return "已有反向开仓委托，请先撤单。"
        return ""

    def _expire(self, q):
        self.quote = q
        self._preview()

    def _preview_size(self, side, pos, terms, mult, lev, lot, at, tight):
        """Keep the active input untouched and derive the other two controls from it."""
        w = self.wallet
        closed = side in ("sell", "cover")
        self.funds_box.setVisible(not closed)
        self.funds_scope.setText("可平数量" if closed else "可用资金")
        self.funds_slider.setAccessibleName(self.funds_scope.text() + "比例")
        ratio = self.funds_slider.value()
        qty = int(self.qty.text()) if self.qty.hasAcceptableInput() else 0
        amount, estimate, error, reserve_fee = "", "预计冻结  —", "", None
        self.max_qty = 0
        self.fund_budget = None
        if closed:
            if pos.get("side") == ("long" if side == "sell" else "short"):
                self.max_qty = pos["available"]
            if self.size_mode == "percent":
                qty = self.max_qty * ratio // (10000 * lot) * lot
            else:
                ratio = min(10000, round(qty * 10000 / self.max_qty)) if self.max_qty else 0
            if not self.max_qty:
                error = "当前没有该方向的可平数量。"
            elif not qty or qty % lot:
                error = f"可平委托数量须为 {lot} 的正整数倍。"
            elif qty > self.max_qty:
                error = f"可平数量不足，最多可委托 {self.max_qty:,}。"
            if terms:
                estimate = f"预计冻结数量  {qty:,} " + ("份合约" if self.cfg.get("maxLeverage", 1) > 1 else "股")
        elif terms and w:
            value = {"qty": qty, "amount": self.funds.text(), "percent": ratio}[self.size_mode]
            size = size_order(w.get("availableExact", w.get("available", 0)), terms["basis"], mult, lev, lot,
                              self.size_mode, value, self.cfg["costs"], side)
            self.max_qty, qty, ratio = size["maximum"], size["qty"], size["slider"]
            amount, error = size["amount"], size["error"]
            if error and self.size_mode == "amount" and value.lstrip().startswith("-"):
                error = "资金预算须为正数，最多保留两位小数。"
            if not error and self.size_mode != "qty":
                self.fund_budget = size["budget"]
            if size["frozen"]:
                estimate = f"按{at}预计冻结  {money(Decimal(size['frozen']))} {self.cfg.get('currency','')}"
                reserve_fee = Decimal(size["fee"])
        else:
            qty = 0
            if self.size_mode != "percent":
                ratio = 0

        enabled = bool(w and not w.get("locked") and not self.posting and "select" not in self.loading)
        self.funds.setEnabled(enabled)
        self.funds_slider.setEnabled(enabled)
        for b in self.fractions:
            b.setEnabled(enabled)
        with QSignalBlocker(self.qty), QSignalBlocker(self.funds), QSignalBlocker(self.funds_slider):
            if self.size_mode != "qty" and self.qty.text() != str(qty):
                self.qty.setText(str(qty))
            if self.size_mode != "amount" and self.funds.text() != amount:
                self.funds.setText(amount)
            if self.size_mode != "percent":
                self.funds_slider.setValue(ratio)
        self.funds_percent.setText(f"{self.funds_slider.value()/100:.2f}".rstrip("0").rstrip(".")+"%")
        self.maximum.setText(("可平 " if closed else "最多 ") + f"{self.max_qty:,}")
        summary = ""
        if terms:
            costs = self.cfg["costs"]
            currency = self.cfg["currency"]
            summary = f"模拟滑点 {costs['slipBps']/100:g}%   ·   "
            summary += ("按保护价估算 " if tight else "预计成交价 ") + price(terms["estimated"])
            if qty and not error:
                fee = fee_for(costs, side, terms["estimated"] * mult * qty, qty)
                if tight:
                    summary += "\n预计滑点 —  ·  当前保护价无法成交"
                else:
                    # If a limit is still out of reach, estimate at its first
                    # eligible price. A price gap to that limit is not slippage.
                    bound = terms["protection"]
                    ref = Decimal(str(self.quote["price"]))
                    raw = (min if side in ("buy", "cover") else max)(ref, bound)
                    impact = abs(terms["estimated"] - raw) * mult * qty
                    summary += f"\n预计滑点 {slip_amount(impact)} {currency}"
                    summary += "  ·  受限价保护" if not impact and self.kind.currentData() == "limit" else "  ·  已计入成交价"
                summary += f"\n预计手续费 {money(fee)} {currency}"
                if reserve_fee is not None:
                    summary += "  ·  已含在冻结额中" if fee == reserve_fee else f"  ·  预留 {money(reserve_fee)}"
            else:
                summary += "\n手续费 " + fee_rule(costs, side, currency)
            self.cost_preview.setToolTip(
                "教学模拟费率，" + fee_rule(costs, side, currency) + "。部分成交按同一委托累计计费。"
                "\n买入向上、卖出向下计入滑点，限价单的滑点最多到限价。")
        self.cost_preview.setText(summary)
        self.cost_preview.setVisible(bool(summary))
        self.estimate.setText(estimate)
        self.funds_warning.setText(error)
        self.funds_warning.setVisible(bool(error))
        return bool(terms and enabled and not error)

    def _preview(self, *_):
        q, w, cfg = self.quote, self.wallet, self.cfg
        self._preview_margin()
        ok = self._valid(q)
        self.detail.setEnabled(bool(q))
        title = f"{q['name']}   {q['code']}    切换" if q else "选择交易标的"
        self.pick.setText(q["name"] if q.get("continuous") else title)
        self.pick.setToolTip(title)
        pct = q.get("pct")
        self.last.setText(price(q.get("price")) + (f"  {pct:+.2f}%" if pct is not None else ""))
        self.last.setStyleSheet("color:" + tint(pct))
        flag = q.get("lagLabel") or ("行情快照" if q.get("snapshot") else "延迟行情" if q.get("delayedMatch") else "待更新" if q.get("stale") else "最新报价")
        self.fresh.setText(flag if ok else "暂无报价")
        zone = quote_zone(q)
        code = q.get("code") if q.get("continuous") else ""
        feed = source_name(q.get("source"), zone)
        note = manual_match_note(q) if self.tab != "agent" else ""
        self.asof.setText("  ".join(filter(None, [code, zone, quote_stamp(q), feed, note])))
        side = self.direction.currentData() or "buy"
        closed = side in ("sell", "cover")
        buying = side in ("buy", "cover")
        limit = self.kind.currentData() == "limit"
        self.price_label.setText(("最高买价" if buying else "最低卖价") if limit else
                                 ("买入保护价" if buying else "卖出保护价"))
        self.limit.setVisible(limit)
        self.protection.setVisible(not limit)
        self.use_price.setText("现价" if limit else "自动")
        self.use_price.setToolTip("将最新参考价填入限价" if limit else "清空手动保护价，恢复自动计算")
        self.use_price.setEnabled(ok)
        pos, placed = self._holding()
        mult, lot = Decimal(str(q.get("multiplier") or 1)), cfg.get("lot", 1)
        crypto = q.get("symbol") in CRYPTO_FUTURES
        conflict = self._opening_conflict(q.get("symbol"), side, pos)
        if crypto:
            # Each new BTC / MBT order has its own margin. Never feed the
            # latest fill or a blended position multiple back into the editor.
            title = "平仓按原持仓释放保证金" if closed else "新单杠杆"
            note = "持仓综合杠杆 " + position_multiple(pos) if pos else ""
            if not closed and (pos or placed):
                note = note + "  ·  原保证金不变" if pos else "已挂委托的杠杆保持不变"
        else:
            title = "持仓杠杆已锁定" if pos else "挂单杠杆已锁定" if placed else "平仓杠杆已锁定" if closed else "杠杆"
            note = ""
            if pos or placed:
                with QSignalBlocker(self.leverage):
                    self.leverage.setValue((pos or placed)["leverage"])
        self.lev_label.setText(f"{title}   ·   合约乘数 {multiplier_text(q)}" + ("\n"+note if note else ""))
        self.leverage.setVisible(not (crypto and closed))
        self.leverage_slider.setVisible(not (crypto and closed))
        fixed = not crypto and (pos or placed)
        editable = ok and not (closed or fixed or conflict or self.posting or "select" in self.loading or w.get("locked"))
        self.leverage_box.setEnabled(editable)
        if not editable:
            self.leverage_slider.setSliderDown(False)
        lev = self.leverage.value()
        with QSignalBlocker(self.leverage_slider):
            self.leverage_slider.setValue(lev)
        ref = Decimal(str(q.get("price") or 0))
        terms, tight = None, False
        at = "限价" if limit else "保护价"
        self.protection_price = None
        self.protection.setPlaceholderText("留空自动计算")
        if not ok:
            hint = "请选择有报价的标的。"
        elif conflict:
            hint = conflict
        elif limit and not self.limit.hasAcceptableInput():
            hint = "请输入有效限价，最多 8 位小数。"
        elif not limit and self.protection.text() and not self.protection.hasAcceptableInput():
            hint = "请填写有效保护价或留空自动计算。"
        else:
            try:
                terms = execution_terms(cfg["costs"], side, self.kind.currentData(), ref,
                                        self.limit.text() if limit else None,
                                        None if limit else self.protection.text())
            except ValueError as error:
                hint = str(error)
        if terms:
            bound = terms["protection"]
            if side == "short" and ref > bound:
                at = "参考价"
            if limit:
                eligible = ref <= bound if buying else ref >= bound
                hint = ("参考价已达条件" if eligible else "参考价未达条件") + " · 限价即保护价"
            else:
                self.protection_price = format(bound, "f").rstrip("0").rstrip(".")
                if not self.protection.text():
                    self.protection.setPlaceholderText("自动 " + self.protection_price)
                self.protection.setToolTip(
                    f"留空按参考价{'上浮' if buying else '下浮'} {cfg['costs']['protectBps']/100:g}% 自动计算，提交后固定。")
                tight = slipped(cfg["costs"], side, ref) != terms["estimated"]
                hint = ("按当前价计入滑点将触发撤单。" if tight else
                        "计入滑点后越过保护价，撤销剩余委托。实际以成交价为准。")
        self.crossing.setStyleSheet("color:#b04b12;" if tight or ok and not terms else "")
        self.crossing.setText(hint)
        ready = self._preview_size(side, pos, terms, mult, lev, lot, at, tight)
        role = "up" if side in ("buy", "cover") else "down"
        if self.submit.property("role") != role:
            self.submit.setProperty("role", role)
            self.submit.style().unpolish(self.submit)
            self.submit.style().polish(self.submit)
        mode = " · " + MARGIN_MODES[self.margin_mode] if self.margin_mode and w else ""
        self.submit.setText("确认模拟" + SIDES[side] + mode if not self.posting else "正在提交…")
        self.submit.setEnabled(ready)
        self._agent_controls()

    def _submit(self):
        if self.kind.currentData() == "limit" and (not self.limit.hasAcceptableInput()
                or not 0 < Decimal(self.limit.text()) <= 10**9):
            self.limit.setFocus()
            return self.host.notice("限价须大于 0 且不超过 10 亿，最多 8 位小数。")
        if self.funds_warning.text():
            return self.host.notice(self.funds_warning.text())
        if not self.submit.isEnabled():
            return
        qty = int(self.qty.text() or "0")
        lot = self.cfg["lot"]
        if not qty or qty % lot:
            return self.host.notice(f"数量须为 {lot} 的正整数倍")
        if qty > self.max_qty:
            return self.host.notice(f"资金或可平数量不足，最多可委托 {self.max_qty:,}")
        side = self.direction.currentData()
        lev = self.leverage.value()
        if self.quote["symbol"] in CRYPTO_FUTURES and side in ("sell", "cover"):
            lev = self._holding()[0].get("leverage", 1)
        payload = dict(action="order", symbol=self.quote["symbol"], side=side,
                       type=self.kind.currentData(), qty=qty,
                       leverage=lev, simulated=False)
        if self.margin_mode:
            payload["marginMode"] = self.margin_mode
        if payload["type"] == "market":
            payload["protectionPrice"] = self.protection_price
        else:
            payload["limitPrice"] = self.limit.text()
        if self.fund_budget is not None:
            payload["fundBudget"] = self.fund_budget
        self._post(payload)

    def _post(self, payload):
        if self.posting:
            return
        self.posting = True
        self.revision += 1
        epoch, token = self.epoch, self.selection
        self._preview()

        def finish(result=None, error=""):
            if epoch != self.epoch:
                return
            self.posting = False
            self.margin_request = None
            if result:
                self._state(result)
                if token == self.selection and payload["action"] == "order":
                    self._tab("pending" if result["order"]["status"] == "pending" else "positions")
                self.host.notice(result["message"])
            else:
                self._preview()
                self.host.notice(error)
                self.refresh()
        self.host.request("/api/trade", payload, finish, post=True, on_error=lambda e: finish(error=e))

    def _tab(self, name):
        self.tab = name
        for key, b in self.tabs.items():
            b.setChecked(key == name)
        agent = name == "agent"
        self.automation.setVisible(agent)
        self.ticket.setVisible(not agent)
        self.export.setVisible(not agent)
        self.trend_button.setVisible(name == "positions")
        self.run_info.setVisible(agent)
        self.scroll.verticalScrollBar().setValue(0)
        if agent:
            self.refresh()
        else:
            self.secret.clear()
        self._ledger()
        self._preview()

    def _ledger(self):
        orders = [o for o in self.state.get("orders", []) if o["market"] == self.market]
        pending = [o for o in orders if o["status"] == "pending"]
        self.tabs["pending"].setText(f"可撤委托 {len(pending)}" if pending else "可撤委托")
        self.stop.setVisible(self.tab == "agent" and bool(self.job.get("running")))
        cells = []
        if self.tab == "agent":
            job = self.job
            self.heading.setText("运行记录   ·   " + ("运行中" if job.get("running") else "空闲"))
            msg = "选择左侧标的和策略，运行一次即可查看建议。"
            if job.get("symbol"):
                mode = "自动模拟" if job["mode"] == "auto" else "仅建议"
                msg = f"{job['symbol']}    {PROVIDERS[job['provider']]}    {mode}\n"
                msg += f"计划 {job['steps']} 轮    委托 {job['trades']} 笔    单笔预算 {job['budget']:,}"
                if job["running"]:
                    msg += "    分析中…" if job["busy"] else f"    {job['nextIn']} 秒后继续"
            self.run_info.setText(msg)
            self.rows = job.get("logs", [])
            headers = ["北京时间", "类型", "消息"]
            for log in self.rows:
                cells.append([log["time"], LOGS.get(log["kind"], "任务"), log["message"]])
            empty = "暂无运行记录"
            self.note.setText("任务在切换页面后继续运行。停止任务不会撤销已提交的模拟委托。退出登录或重置账户时停止任务。")
        elif self.tab == "positions":
            self.rows = [p for p in self.state.get("positions", []) if p["market"] == self.market]
            self.heading.setText(f"当前持仓  ·  {len(self.rows)}")
            headers = ["名称 / 代码", "持有 / 可用", "现价 / 均价", "占用 / 杠杆", "浮盈 / 收益率", "操作"]
            if any(p.get("mixedLeverage") for p in self.rows):
                headers[3] = "占用 / 综合杠杆"
            for p in self.rows:
                long = p["side"] == "long"
                mode = margin_name(p)
                exposure = ("多" if long else "空") + " " + position_multiple(p)
                if mode:
                    exposure = f"{mode} · {exposure}"
                sell = button("卖出" if long else "平空",
                              lambda p=p: self.select_symbol(p["symbol"], "sell" if p["side"] == "long" else "cover"), "soft")
                sell.setEnabled(bool(p["available"]))
                cells.append([f"{p['name']}\n{p['code']}", f"{p['qty']:,}\n{p['available']:,}",
                              price(p["price"]) + (" *" if p["stale"] else "") + "\n" + price(p["avg"]),
                              f"{money(p['margin'])}\n{exposure}",
                              (f"{p['pnl']:+,.2f}\n{p['pct']:+.2f}%", tint(p["pnl"])), sell])
            empty = "暂无持仓\n在左侧选择标的并提交模拟委托"
            self.note.setText("双击持仓查看行情。* 表示估值待更新。滑点已计入成交价，手续费计入已实现盈亏。")
        else:
            active = self.tab == "pending"
            self.rows = pending if active else [o for o in orders if o["status"] != "pending"]
            self.heading.setText(("可撤委托" if active else "历史委托") + f"  ·  {len(self.rows)}")
            headers = ["名称 / 方向", "委托 / 均价", "已成 / 总量", "委托时间", "状态 / 费用", "操作"]
            for o in self.rows:
                action = button("撤单", lambda o=o: self._cancel(o), "soft") if active else button("详情", lambda o=o: self._record(o))
                direction = f"{SIDES[o['side']]} {o['leverage']}×"
                if closing_crypto(o):
                    direction = "卖出平仓" if o["side"] == "sell" else "买入平仓"
                if margin_name(o):
                    direction = margin_name(o) + " · " + direction
                fee = money(o.get("fee")) if o.get("costVersion") else "—"
                cells.append([f"{o['name']}\n{direction}",
                              (price(o["limitPrice"]) if o["limitPrice"] else "市价") + "\n" + price(o["price"]),
                              f"{o['filledQty']:,}\n{o['qty']:,}", o["time"].replace(" ", "\n"),
                              status(o) + "\n" + fee, action])
            empty = "暂无可撤委托" if active else "暂无历史委托"
            self.note.setText("双击查看保护价、滑点、手续费和费后盈亏。"
                              + ("撤单仅影响未成交部分。" if active else
                                 "显示全部账户最近 100 条已结束委托中属于当前市场的记录。可导出所有委托。"))
        self.empty.setText(empty)
        self.empty.setVisible(not cells)
        self.grid.setVisible(bool(cells))
        fill(self.grid, headers, cells)
        head = self.grid.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.Stretch)
        if self.margin_mode and self.tab != "agent":
            if self.market=="USFUT" or self.tab != "positions":
                head.setSectionResizeMode(0, QHeaderView.ResizeToContents)
            if self.tab == "positions":
                head.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        if self.tab == "agent":
            for col in (0, 1):
                head.setSectionResizeMode(col, QHeaderView.ResizeToContents)
            self.grid.resizeRowsToContents()

    def _show_trend(self):
        if self.trend_dialog:
            self.trend_dialog.showNormal()
            self.trend_dialog.raise_()
            self.trend_dialog.activateWindow()
            return
        selected = self.grid.currentRow()
        local = [p["symbol"] for p in self.state.get("positions", []) if p["market"] == self.market]
        symbol = self.quote.get("symbol")
        if 0 <= selected < len(local):
            symbol = local[selected]
        elif symbol not in local:
            symbol = local[0] if local else ""
        self.trend_dialog = PositionTrendDialog(self, symbol)
        self.trend_dialog.finished.connect(lambda _: setattr(self, "trend_dialog", None))
        self.trend_dialog.show()

    def _inspect(self, index, column):
        if index >= len(self.rows):
            return
        item = self.rows[index]
        if self.tab == "positions":
            self.host.open_symbol(item["symbol"])
        elif self.tab != "agent":
            self._record(item)

    def _cancel(self, order):
        msg = f"撤销 {order['name']} 剩余的 {order['remainingQty']:,} 单位？已成交部分将保留。"
        if QMessageBox.question(self, "确认撤单", msg) == QMessageBox.Yes:
            self._post({"action": "cancel", "id": order["id"]})

    def _record(self, o):
        multiple = "平仓" if closing_crypto(o) else f"杠杆   {o['leverage']}×"
        if margin_name(o):
            multiple = f"保证金模式   {margin_name(o)}     {multiple}"
        currency = self.config[o["market"]]["currency"]
        text = [
            f"{o['name']}   {o['code']}   {SIDES[o['side']]}   {status(o)}",
            f"委托编号   {o['id']}         {multiple}",
            f"委托时间   {o['time']}", f"更新时间   {o['updated']}",
            "委托价格   " + (price(o["limitPrice"]) if o["limitPrice"] else "市价"),
            "参考价格   " + price(o["referencePrice"])]
        if o.get("costVersion"):
            text.extend(["保护价格   " + price(o.get("protectionPrice")),
                         "滑点前均价   " + price(o.get("rawPrice"))])
        text.extend(["成交均价   " + price(o["price"]), "最后成交   " + price(o["lastPrice"]),
                     f"已成 / 总量   {o['filledQty']:,} / {o['qty']:,}"])
        if o["status"] == "pending":
            text.append(f"剩余委托   {o['remainingQty']:,}")
        if o.get("costVersion"):
            amount = slip_amount(o["slippage"])
            net_label = "调整前费后盈亏" if o.get("settlementAdjustment") else "本单费后盈亏"
            text.extend([f"累计滑点   {amount} {currency}（已计入成交价）",
                         f"实收手续费   {money(o['fee'])} {currency}",
                         f"{net_label}   {money(o['realized'])} {currency}"])
        else:
            text.extend(["已实现盈亏   " + money(o["realized"]), "沿用原委托规则，未计模拟滑点和手续费。"])
        if o.get("reason"):
            text.append(o["reason"])
        adjustment = o.get("settlementAdjustment")
        if adjustment:
            title = "逐仓限亏调整" if o.get("marginMode")=="isolated" else "归零调整"
            settled = o.get("settledRealized")
            if settled is None:
                settled = Decimal(str(o["realized"])) + Decimal(str(adjustment))
            text.extend([f"{title}   {money(adjustment)} {currency}",
                         f"本单实际结算盈亏   {money(settled)} {currency}"])
        box = QMessageBox(self)
        box.setWindowTitle("模拟委托详情")
        box.setTextFormat(Qt.PlainText)
        box.setText("\n".join(text))
        box.exec()

    def _export(self):
        def save(items):
            if not items:
                return self.host.notice("没有可导出的记录")
            path, _ = QFileDialog.getSaveFileName(self, "导出全部模拟委托", "潮汐模拟委托.csv", "CSV (*.csv)")
            if not path:
                return
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.writer(f, quoting=csv.QUOTE_ALL)
                    writer.writerow("编号 时间 市场 标的 代码 方向 杠杆 方式 限价 数量 已成 均价 状态 已实现盈亏 币种 说明 保护价 滑点前均价 滑点金额 手续费 费用规则版本 保证金模式 结算调整 实际结算盈亏".split())
                    for o in items:
                        cfg = self.config[o["market"]]
                        values = [o["id"], o["time"], cfg["name"], o["name"], o["code"], SIDES[o["side"]],
                                  "平仓" if closing_crypto(o) else o["leverage"],
                                  "市价" if o["type"] == "market" else "限价", o["limitPrice"],
                                  o["qty"], o["filledQty"], o["price"], status(o), o["realized"], cfg["currency"], o["reason"],
                                  o.get("protectionPrice"), o.get("rawPrice"), o.get("slippage"), o.get("fee"),
                                  o.get("costVersion", 0), margin_name(o), o.get("settlementAdjustment",0),
                                  o.get("settledRealized",o["realized"])]
                        writer.writerow("'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                                        else v for v in values)
                self.host.notice("已导出全部委托记录")
            except OSError:
                self.host.notice("文件写入失败，请检查目录权限")
        self._get("records", "/api/records", {}, save)

    def _build_agent(self):
        box = QVBoxLayout(self.automation)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self.provider = combo(PROVIDERS, self._provider)
        self.provider.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.mode = combo({"suggest": "仅建议", "auto": "自动模拟下单"}, self._agent_controls)
        box.addWidget(self.provider)
        box.addWidget(self.mode)
        self.port = spin(1024, 65535, 8766)
        self.port.setPrefix("本机端口   ")
        box.addWidget(self.port)
        self.model, self.secret = QLineEdit(), QLineEdit()
        self.model.setPlaceholderText("模型 ID 或接入点 ID")
        self.model.setMaxLength(120)
        self.secret.setPlaceholderText("API Key · 本次任务使用")
        self.secret.setEchoMode(QLineEdit.Password)
        self.secret.setMaxLength(1024)
        box.addWidget(self.model)
        box.addWidget(self.secret)
        self.connection = label("", wrap=True)
        box.addWidget(self.connection)
        self.budget = spin(1, 50000, 5000)
        self.interval = spin(30, 600, 60)
        self.steps = spin(1, 20, 5)
        self.budget.valueChanged.connect(self._agent_controls)
        grid = QGridLayout()
        grid.setHorizontalSpacing(3)
        box.addLayout(grid)
        for i, (name, field) in enumerate(zip(["单笔预算", "间隔 / 秒", "运行轮数"], [self.budget, self.interval, self.steps])):
            grid.addWidget(label(name), 0, i)
            grid.addWidget(field, 1, i)
        self.warning = label("", wrap=True)
        box.addWidget(self.warning)
        self.once = button("运行一次", lambda: self._send("once"))
        self.start = button("启动任务", lambda: self._send("start"), "primary")
        row(box, self.once, self.start)
        box.addWidget(label("只做多，杠杆 1 倍。每次任务最多 30 分钟或 3 笔委托。", wrap=True))
        self._provider()

    def _provider(self):
        key = self.provider.currentData()
        self.secret.clear()
        self.model.clear()
        self.port.setVisible(key in BRIDGES)
        cloud = key != "demo" and key not in BRIDGES
        self.secret.setVisible(cloud)
        self.model.setVisible(cloud)
        if cloud:
            msg = "服务商会收到标的、报价和模拟持仓数量。调用 API 可能收费，密钥仅在本次任务中使用。"
        elif key in BRIDGES:
            msg = "请先启动本机 /decide 接口。"
            if key != "local":
                msg += "请同时配置相应的文件桥接程序，详见 AGENT.md。"
        else:
            msg = "高于昨收且空仓时买入，低于昨收且可卖时卖出，其余观望。"
        self.connection.setText(msg)

    def _agent_controls(self, *_):
        cap = min(50000, int(self.wallet.get("initial", 500000) / 10))
        self.budget.setMaximum(cap)
        q = self.quote
        cost = agent_lot_cost(q, self.cfg)
        currency = self.cfg.get("currency", "")
        msg = f"预算上限 {cap:,} {currency}。"
        if cost:
            unit = f"合约乘数 {multiplier_text(q)}，每份合约" if self.cfg.get("maxLeverage", 1) > 1 else "每交易单位"
            msg += f"{unit}买入预留 {money(cost)} {currency}，含手续费。保护价偏离最多 1%。"
        if self.wallet.get("locked"):
            msg += "账户已锁定，次日恢复。"
        elif cost > cap:
            msg += "一倍杠杆下单份成本超过预算上限，请更换标的。"
        elif cost > self.budget.value():
            msg += "预算不足一个交易单位。"
        if q.get("stale") or q.get("snapshot"):
            msg += "等待 60 秒内的公开报价。"
        self.warning.setText(msg)
        auto = self.mode.currentData() == "auto"
        self.once.setText("自动模拟一次" if auto else "运行一次")
        self.start.setText("启动自动模拟" if auto else "启动定时建议")
        self.automation.setEnabled(bool(self.job and not self.job.get("running") and not self.sending
                                        and self.wallet and not self.wallet.get("locked")))
        self.stop.setEnabled(not self.sending)

    def _job(self, result):
        self.job = result
        self._agent_controls()
        self._ledger()

    def _send(self, action):
        if self.sending:
            return
        payload = {"action": action}
        if action != "stop":
            if not self._valid(self.quote):
                return self.host.notice("请选择有公开报价的标的")
            provider = self.provider.currentData()
            payload.update(provider=provider, market=self.market, symbol=self.quote["symbol"],
                           mode=self.mode.currentData(), budget=self.budget.value(), simulated=False,
                           interval=self.interval.value(), steps=self.steps.value())
            if provider in BRIDGES:
                payload["port"] = self.port.value()
            elif provider != "demo":
                payload.update(model=self.model.text().strip(), key=self.secret.text().strip())
                self.secret.clear()
        self.sending = True
        self.revision += 1
        epoch = self.epoch
        self._agent_controls()

        def done(data=None, error=""):
            if self.epoch != epoch:
                return
            self.sending = False
            if data:
                self._job(data)
                self.host.notice("已停止任务" if action == "stop" else "已启动模拟任务")
            else:
                self._agent_controls()
                self.host.notice(error)
        self.host.request("/api/agent", payload, done, post=True, on_error=lambda e: done(error=e))
