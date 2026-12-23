"""Personal position history. Uses only the ledger's recorded / verified prices."""
from bisect import bisect_right
from datetime import datetime
from math import isfinite

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QRectF, QSignalBlocker, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QDialog, QHeaderView,
                               QPushButton, QSizePolicy, QTableView, QVBoxLayout, QWidget)
from shiboken6 import isValid

from native_ui import MAIN, MUTED, UP, DOWN, button, card, color, label, margin_name, row


METRICS = {"pnl": "浮动盈亏", "pct": "收益率", "price": "价格"}
ACCOUNT_METRICS = {"equity": "账户权益", "pnl": "累计盈亏", "pct": "收益率"}
RANGES = {"today": "今日", "5d": "近 5 日", "30d": "近 30 日", "all": "持仓以来"}
ACCOUNT_FIELDS = {"equity":"账户权益", "pnl":"累计盈亏", "pct":"累计收益率",
                  "realized":"已实现盈亏", "unrealized":"浮动盈亏"}
POSITION_FIELDS = {"pnl":"浮动盈亏","pct":"收益率","price":"最新估值","avg":"持仓均价","qty":"持有数量"}
SIDES = {"buy":"买入开仓","cover":"买入平空","sell":"卖出平仓","short":"卖出开空"}
FORCED = ("爆仓强平","逐仓强平")
INK = "#17243b"
LEFT = Qt.AlignLeft | Qt.AlignVCenter
RIGHT = Qt.AlignRight | Qt.AlignVCenter


def _number(value, key):
    if value is None:
        return "—"
    if key == "qty":
        return f"{value:,}"
    if key in ("fee","equity"):
        return f"{value:,.2f}"
    if key in ("price", "avg"):
        return f"{value:,.8f}".rstrip("0").rstrip(".")
    return (f"{value:+,.2f}" if value else "0.00") + ("%" if key == "pct" else "")


def _samples(points, account=False):
    """Preserve elapsed time, breaks in observation and changes in position basis."""
    data = []
    times = []
    starts = []
    required = ("pnl","pct","equity") if account else ("pnl","pct","price","avg","qty")
    split = True
    for point in points:
        try:
            stamp = datetime.fromisoformat(point["time"])
            if not all(isfinite(point[k]) for k in required):
                split = True
                continue
        except (ValueError, TypeError, KeyError):
            split = True
            continue
        if times and stamp < times[-1]:
            continue
        if split or point.get("breakBefore") or (not account and (
                (stamp-times[-1]).total_seconds() > 1800 or
                any(point.get(k) != data[-1].get(k) for k in ("revision", "avg", "qty", "margin")))):
            starts.append(len(data))
        times.append(stamp)
        data.append(point)
        split = False
    elapsed = [(t - times[0]).total_seconds() for t in times]
    return data, elapsed, list(zip(starts, starts[1:] + [len(data)]))


def _buy(trade):
    return trade["side"] in ("buy","cover")


def _trade_action(trade):
    prefix = "B " if _buy(trade) else "S "
    forced = " · 强平" if trade.get("kind") in FORCED else ""
    return prefix + SIDES[trade["side"]] + forced


def _fill(trade):
    return (isinstance(trade,dict) and trade.get("side") in SIDES and trade.get("time")
            and all(isinstance(trade.get(k),(float,int)) and isfinite(trade[k]) and trade[k]>0
                    for k in ("qty","price")))


class TrendChart(QWidget):
    trades_clicked = Signal(object)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumHeight(136)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName("持仓波动曲线，移动鼠标查看时间和数值，点击 B 或 S 标记查看成交明细")
        self.series = "pnl"
        self.unit = ""
        self.pointer = None
        self.cursor_at = None
        self.load([], "正在读取本机持仓记录…")

    def load(self, points, message="", unit="", *, initial=None, trades=None):
        if (points and points == getattr(self,"points",None) and self.initial == initial
                and self.unit == unit and (trades or []) == self._position_trades):
            return
        self._cached = None
        self._image = None
        self.initial = initial
        self.points, self.elapsed, self.segments = _samples(points, initial is not None)
        self.message, self.unit = message, unit
        self._position_trades = trades or []
        self.badges = []
        self.anchors = []
        if initial is not None:
            for i,point in enumerate(self.points):
                self.anchors.extend((i,trade) for trade in point.get("trades") or () if _fill(trade))
            self.trades = [trade for _,trade in self.anchors]
        else:
            self.trades = [tr for tr in self._position_trades if _fill(tr)]
            # Multiple revisions can have identical timestamps. Use the
            # valuation after the fill, or the last one before going flat.
            indices = {pt["time"]:i for i,pt in enumerate(self.points)}
            self.anchors = [(indices[t["time"]],t) for t in self.trades if t["time"] in indices]
        if not self.points:
            self.pointer = None
            self.cursor_at = None
            self.unsetCursor()
        self.update()

    def _plot(self):
        return QRectF(100, 18, max(1, self.width()-117), max(1, self.height()-61))

    def _x(self, i):
        chart = self._plot()
        return (chart.left() + chart.width()*self.elapsed[i]/self.elapsed[-1]
                if self.elapsed[-1] else chart.center().x())

    def _nearest(self, x):
        if not self.points:
            return None
        chart = self._plot()
        seconds = (x-chart.left()) * self.elapsed[-1]/chart.width()
        n = bisect_right(self.elapsed, seconds)
        if n == 0 or n == len(self.elapsed):
            return min(n, len(self.elapsed)-1)
        return n-1 if seconds-self.elapsed[n-1] < self.elapsed[n]-seconds else n

    def mouseMoveEvent(self, event):
        self.pointer = event.position().x()
        self.cursor_at = event.position()
        self.setCursor(Qt.PointingHandCursor if self._hit(self.cursor_at) else Qt.ArrowCursor)
        self.update()

    def _hit(self, pos):
        if pos is not None:
            return next((box for box in self.badges if box[0].contains(pos)), None)

    def mousePressEvent(self,event):
        badge = self._hit(event.position())
        if badge and event.button()==Qt.LeftButton:
            self.trades_clicked.emit(badge[1])
            event.accept()
            return
        super().mousePressEvent(event)

    def leaveEvent(self, event):
        self.pointer = None
        self.cursor_at = None
        self.unsetCursor()
        self.update()

    def paintEvent(self, event):
        # The ledger may span many months. Mouse movement redraws only the
        # crosshair; use the full series for hit testing and account details.
        scale = self.devicePixelRatioF()
        key = (self.series, self.width(), self.height(), scale)
        if self._cached != key:
            self._image = QPixmap(self.size()*scale)
            self._image.setDevicePixelRatio(scale)
            self._image.fill(Qt.transparent)
            with QPainter(self._image) as base:
                base.setRenderHint(QPainter.Antialiasing)
                self._bounds = self._draw(base)
            self._cached = key
        with QPainter(self) as p:
            p.drawPixmap(0,0,self._image)
            if self.points and self.pointer is not None:
                p.setRenderHint(QPainter.Antialiasing)
                font = QFont(self.font())
                font.setPixelSize(12)
                p.setFont(font)
                badge = self._hit(self.cursor_at)
                if badge:
                    box, trades = badge
                    trade = trades[-1]
                    lines = [trade["time"] + "   " + trade.get("symbol",""), _trade_action(trade),
                             f'{_number(trade["qty"],"qty")} × {_number(trade["price"],"price")} {self.unit}']
                    lines.append(f'共 {len(trades)} 笔，点击查看全部' if len(trades)>1 else "点击查看成交明细")
                    self._tooltip(p,self._plot(),box.center(),lines)
                    return
                i = self._nearest(self.pointer)
                point = self.points[i]
                chart = self._plot()
                low, high = self._bounds
                y = chart.top() + (high-point[self.series])*chart.height()/(high-low)
                self._hover(p,chart,point,QPointF(self._x(i),y))

    def _line_indices(self, start, end, values, pixels):
        # Preserve both extremes and their order when several observations
        # share a physical pixel. No observation is removed from the ledger.
        pixels *= self.devicePixelRatioF()
        if end-start <= self.width()*3:
            yield from range(start+1,end)
            return
        while start < end:
            pixel = int(self.elapsed[start]*pixels)
            low = high = start
            cursor = start+1
            while cursor < end and int(self.elapsed[cursor]*pixels) == pixel:
                if values[cursor] < values[low]:
                    low = cursor
                elif values[cursor] > values[high]:
                    high = cursor
                cursor += 1
            yield from sorted({start,low,high,cursor-1})
            start = cursor

    def _draw(self, p):
        points, key = self.points, self.series
        chart = self._plot()
        font = QFont(self.font())
        font.setPixelSize(12)
        p.setFont(font)
        if not points:
            p.setPen(QColor(MUTED))
            p.drawText(self.rect().adjusted(20,0,-20,0), Qt.AlignCenter | Qt.TextWordWrap, self.message)
            return

        def reference(point):
            if key == "equity":
                return self.initial
            return point["avg"] if key == "price" else 0

        values = [pt[key] for pt in points]
        refs = [reference(points[start]) for start, _ in self.segments]
        low, high = min(min(values), min(refs)), max(max(values), max(refs))
        if key == "price" and self.anchors:
            low = min(low,min(tr["price"] for _,tr in self.anchors))
            high = max(high,max(tr["price"] for _,tr in self.anchors))
        pad = .12 * (high-low) or max(abs(high)*.01, .01)
        low, high = low-pad, high+pad
        if key in ("price","equity"):
            low = max(0, low)

        def y(value):
            return chart.top() + (high-value)*chart.height()/(high-low)

        def axis_text(value):
            if key == "price":
                return _number(value, key)
            return f"{value:,.2f}" + ("%" if key == "pct" else "")

        def axis(value, line=False):
            shade = MAIN if line else MUTED
            rect = QRectF(0, y(value)-10, chart.left()-10, 20)
            text = axis_text(value)
            if p.fontMetrics().horizontalAdvance(text) > rect.width():
                text = f"{value:.5g}" + ("%" if key == "pct" else "")
            p.setPen(QColor(shade))
            p.drawText(rect, RIGHT, text)

        for tick in range(5):
            value = high - tick*(high-low)/4
            if abs(y(value)-y(refs[-1])) < 20:
                continue
            p.setPen(QPen(QColor("#e9eff6"), 1))
            p.drawLine(QPointF(chart.left(), y(value)), QPointF(chart.right(), y(value)))
            axis(value)
        axis(refs[-1], True)
        pixels = chart.width()/(self.elapsed[-1] or 1)
        def xy(i):
            x = chart.left()+self.elapsed[i]*pixels if self.elapsed[-1] else chart.center().x()
            return QPointF(x,y(values[i]))
        # Clip a single continuous trace at each run's own baseline. A price
        # crossing zero P/L changes colour without adding another observation.
        for start, end in self.segments:
            base = y(reference(points[start]))
            first, last = xy(start), xy(end-1)
            p.setPen(QPen(QColor("#91add1"), 1, Qt.DashLine))
            full = len(self.segments) == 1
            x1 = chart.left() if full or key != "price" else first.x()
            x2 = chart.right() if full or key != "price" else last.x()
            if start == 0 or key == "price":
                p.drawLine(QPointF(x1,base),QPointF(x2,base))
            if end-start == 1:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(color(values[start]-reference(points[start]))))
                p.drawEllipse(first, 2.4, 2.4)
                continue
            path = QPainterPath(first)
            for i in self._line_indices(start,end,values,pixels):
                path.lineTo(xy(i))
            if all(v == reference(points[start]) for v in values[start:end]):
                p.setPen(QPen(QColor(MUTED),2))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
                continue
            area = QPainterPath(path)
            area.lineTo(last.x(), base)
            area.lineTo(first.x(), base)
            area.closeSubpath()
            for tone, edge in ((UP,chart.top()), (DOWN,chart.bottom())):
                p.save()
                p.setClipRect(QRectF(x1-2, min(edge,base), x2-x1+4, abs(base-edge)))
                wash = QLinearGradient(0,edge,0,base)
                shade = QColor(tone)
                shade.setAlpha(39)
                wash.setColorAt(0,shade)
                shade.setAlpha(3)
                wash.setColorAt(1,shade)
                p.fillPath(area,wash)
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(tone),2,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
                p.drawPath(path)
                p.restore()

        # Show dates for windows crossing Beijing midnight, even in US sessions.
        same_day = points[0]["time"][:10] == points[-1]["time"][:10]
        width = 68 if same_day else 112
        slots = max(1, int(chart.width()/(width+16)))
        before = -width
        p.setPen(QColor(MUTED))
        for i in range(slots+1):
            index = self._nearest(chart.left() + i*chart.width()/slots)
            stamp = points[index]["time"][11:16] if same_day else points[index]["time"][5:16]
            left = min(self.width()-width, max(0, xy(index).x()-width/2))
            if left-before < width or (index != len(points)-1 and left+width > self.width()-width):
                continue
            p.drawText(QRectF(left,chart.bottom()+9,width,22),Qt.AlignCenter,stamp)
            before = left
        forced = points[-1].get("kind") in FORCED
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(193,69,34,45) if forced else QColor(22,100,232,40))
        p.drawEllipse(xy(-1),7,7)
        p.setPen(QPen(QColor("white"),1.4))
        p.setBrush(QColor("#c14522" if forced else MAIN))
        p.drawEllipse(xy(-1),4,4)
        if self.initial is not None and not any(tr.get("kind") in FORCED for _,tr in self.anchors):
            for i in range(len(points)-1,-1,-1):
                if points[i].get("kind") in FORCED:
                    pos = xy(i)
                    top = pos.y()-35 if pos.y() >= chart.top()+35 else pos.y()+10
                    x = min(chart.right()-76,max(chart.left(),pos.x()-38))
                    box = QRectF(x,top,76,25)
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor("#c14522"))
                    p.drawEllipse(pos,4,4)
                    p.drawRoundedRect(box,5,5)
                    p.setPen(QColor("white"))
                    p.drawText(box,Qt.AlignCenter,points[i]["kind"])
                    break
        self._badges(p,chart,xy,y)
        return low,high

    def _badges(self,p,chart,xy,y):
        """Draw an exact dot for each execution. Neighbouring labels share a detail list."""
        self.badges = []
        if not self.anchors:
            return
        # Fixed-width bins keep edge labels inside the chart and separate
        # opposing trades even when they share the same second.
        columns = max(1,int(chart.width()//56))
        step = chart.width()/columns
        groups = {}
        for i,trade in self.anchors:
            pos = xy(i)
            if self.series == "price":
                pos.setY(y(trade["price"]))
            col = min(columns-1,int((pos.x()-chart.left())/step))
            groups.setdefault(col,{}).setdefault(_buy(trade),[]).append((pos,trade))
        font = QFont(p.font())
        font.setBold(True)
        font.setPixelSize(11)
        p.setFont(font)
        for col,sides in groups.items():
            center = chart.left()+(col+.5)*step
            half = chart.center().y()
            for buy,entries in sides.items():
                ink = QColor(UP if buy else DOWN)
                trades = [trade for _,trade in entries]
                forced = any(tr.get("kind") in FORCED for tr in trades)
                tag = ("B" if buy else "S") + (" 强平" if forced else "")
                if len(trades) > 1:
                    tag += "×" + (str(len(trades)) if len(trades)<100 else "99+")
                width = min(step-3,max(20,p.fontMetrics().horizontalAdvance(tag)+10))
                anchor = entries[-1][0]
                x = min(center+(step-width)/2-1,max(center-(step-width)/2+1,anchor.x()))
                y1 = half+2 if buy and len(sides)>1 else chart.top()-10
                y2 = half-22 if not buy and len(sides)>1 else chart.bottom()-10
                top = min(y2,max(y1,anchor.y() + (8 if buy else -28)))
                if len(sides)==1 and top-4 < anchor.y() < top+24:
                    top = anchor.y()+(-28 if buy else 8)
                box = QRectF(x-width/2,top,width,20)
                self.badges.append((box,trades))
                p.setPen(QPen(ink,1))
                p.drawLine(anchor,box.center())
                p.setBrush(ink)
                p.setPen(QPen(QColor("white"),1))
                for pos,_ in entries:
                    p.drawEllipse(pos,3.5,3.5)
                p.drawRoundedRect(box,6,6)
                p.setPen(QColor("white"))
                p.drawText(box,Qt.AlignCenter,tag)

    def _hover(self, p, chart, point, at):
        p.setPen(QPen(QColor("#7e96b6"),1,Qt.DashLine))
        p.drawLine(QPointF(at.x(),chart.top()),QPointF(at.x(),chart.bottom()))
        p.drawLine(QPointF(chart.left(),at.y()),QPointF(chart.right(),at.y()))
        p.setPen(QPen(QColor(MAIN),2))
        p.setBrush(QColor("white"))
        p.drawEllipse(at,4,4)
        key = self.series
        unit = "" if key == "pct" else " " + self.unit
        stamp = point["time"] + (" · 补录" if point.get("backfilled") else "")
        if self.initial is not None:
            lines = [stamp + "  " + (point.get("kind") or ""),
                     ACCOUNT_METRICS[key] + "   " + _number(point[key], key) + unit,
                     "已实现 " + _number(point.get("realized"),"pnl")
                     + "    浮动 " + _number(point.get("unrealized"),"pnl")]
        else:
            lines = [stamp, METRICS[key] + "   " + _number(point[key],key) + unit,
                     "持仓 " + _number(point["qty"],"qty") + "    均价 " + _number(point["avg"],"avg")]
        if point.get("source"):
            lines.append(p.fontMetrics().elidedText(point["source"],Qt.ElideRight,324))
        self._tooltip(p,chart,at,lines)

    def _tooltip(self, p, chart, at, lines):
        w = max(206,max(p.fontMetrics().horizontalAdvance(line) for line in lines)+26)
        x = at.x()+14 if at.x()+w+14 < self.width() else at.x()-w-14
        height = len(lines)*22+12
        box = QRectF(max(1,x), max(2,min(at.y()-height/2,chart.bottom()-height)), w, height)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#1d304b"))
        p.drawRoundedRect(box,7,7)
        for i, line in enumerate(lines):
            p.setPen(QColor("#ffffff" if i == 1 else "#c4d4e6"))
            p.drawText(QRectF(box.x()+12,box.y()+6+22*i,w-22,22),LEFT,line)


def _choices(options, selected, changed, parent):
    group = QButtonGroup(parent)
    layout = row(3)
    controls = {}
    for key, title in options.items():
        b = button(title, lambda key=key: changed(key))
        b.setCheckable(True)
        b.setChecked(key == selected)
        b.setAutoDefault(False)
        group.addButton(b)
        controls[key] = b
        layout.addWidget(b)
    return layout, controls


def _identity(position):
    return (position.get("symbol",""), position.get("cycle",""))


def _account_id(account):
    return account.get("market",""), str(account.get("run") or "")


class _TimeRows(QAbstractTableModel):
    """Paint only visible rows, including simultaneous and overlapping ticks."""

    def __init__(self, parent):
        super().__init__(parent)
        self.points = []

    def load(self, points):
        if points != self.points:
            self.beginResetModel()
            self.points = points
            self.endResetModel()

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.fields)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.points)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return tuple(self.fields.values())[section]


class TradeRows(_TimeRows):
    fields = {"time":"北京时间","symbol":"标的","side":"成交方向","qty":"成交数量","price":"成交价","orderId":"委托号"}

    def data(self,index,role=Qt.DisplayRole):
        if not index.isValid():
            return None
        trade = self.points[-1-index.row()]
        key = tuple(self.fields)[index.column()]
        if role == Qt.TextAlignmentRole:
            return Qt.AlignCenter
        if role == Qt.ForegroundRole and key=="side":
            return QColor(UP if _buy(trade) else DOWN)
        if role in (Qt.DisplayRole,Qt.ToolTipRole):
            if key == "side":
                return _trade_action(trade)
            if key in ("price","qty"):
                return _number(trade[key],key)
            return str(trade.get(key) or "—")


class AccountRows(_TimeRows):
    fields = {"time":"北京时间","kind":"记录",**ACCOUNT_FIELDS,"source":"来源"}

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        point = self.points[-1-index.row()]
        key = tuple(self.fields)[index.column()]
        value = point.get(key)
        if role == Qt.TextAlignmentRole:
            return Qt.AlignCenter
        if role == Qt.ForegroundRole:
            if key in ("pnl","pct","realized","unrealized"):
                return QColor(color(value))
            if key=="kind" and value in FORCED:
                return QColor("#c14522")
        if role in (Qt.DisplayRole,Qt.ToolTipRole):
            if key in ACCOUNT_FIELDS:
                return _number(value,key)
            if key == "kind" and point.get("backfilled"):
                return (value or "估值") + " · 补录"
            return value or "—"


class PositionTrendDialog(QDialog):
    def __init__(self, owner, symbol=""):
        super().__init__(owner, Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.owner = owner
        self.epoch = owner.epoch
        self.setWindowTitle("持仓波动 · 潮汐模拟盘")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMinimumSize(695,510)
        screen = owner.screen().availableGeometry()
        self.resize(min(960,screen.width()-48),min(626,screen.height()-70))
        self.symbol, self.cycle, self.period = symbol, "", "today"
        self.scope = "position"
        self.market, self.run = owner.market, ""
        self.preferences = {"position":("today","pnl"),"account":("all","equity")}
        self.positions, self.events = [], []
        self.position = None
        self.sequence = 0
        self.loading = self.closed = False
        self.records = None
        self.executions = None
        root = QVBoxLayout(self)
        root.setContentsMargins(18,16,18,15)
        root.setSpacing(13)
        header = row(12)
        root.addLayout(header)
        header.addWidget(label("持仓波动","title"))
        scopes, self.scope_buttons = _choices({"position":"单个持仓","account":"账户波动"},
                                               self.scope,self._scope,self)
        header.addLayout(scopes)
        self.scope_buttons["account"].setToolTip("查看各交易账户自初始资金以来的波动及爆仓记录")
        self.picker = QComboBox()
        self.picker.setMinimumContentsLength(12)
        self.picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.picker.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        self.picker.setAccessibleName("切换持仓或已结束的持仓记录")
        self.picker.currentIndexChanged.connect(self._choose)
        header.addWidget(self.picker,1)
        self.history = button("操作记录",self._records,"soft")
        self.history.setEnabled(False)
        header.addWidget(self.history)
        header.addWidget(button("刷新",self.refresh))
        summary, fields = card(horizontal=True,margin=15)
        root.addWidget(summary)
        self.values = {}
        self.captions = {}
        for key, title in POSITION_FIELDS.items():
            cell = QVBoxLayout()
            cell.setSpacing(6)
            fields.addLayout(cell, 5 if key == "pnl" else 4)
            self.captions[key] = label(title,"muted")
            cell.addWidget(self.captions[key])
            value = label("—","heading")
            value.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
            cell.addWidget(value)
            self.values[key] = value
        plot, layout = card()
        root.addWidget(plot,1)
        controls = row()
        layout.addLayout(controls)
        metrics, self.metric_buttons = _choices({"equity":"账户权益",**METRICS},"pnl",self._metric,self)
        self.metric_buttons["equity"].hide()
        controls.addLayout(metrics)
        controls.addStretch()
        ranges, self.range_buttons = _choices(RANGES,self.period,self._range,self)
        controls.addLayout(ranges)
        status = row()
        layout.addLayout(status)
        self.stamp = label("正在读取持仓记录…","muted")
        status.addWidget(self.stamp,1)
        self.trade_button = button("成交明细",lambda:self._show_trades(self.chart.trades),"soft")
        self.trade_button.setToolTip("查看当前时段全部模拟成交，包括每一笔分批成交")
        self.trade_button.hide()
        status.addWidget(self.trade_button)
        self.reference = label("虚线为盈亏平衡线","muted")
        status.addWidget(self.reference)
        self.audit_note = label("","muted")
        self.audit_note.setWordWrap(True)
        self.audit_note.setStyleSheet("color:#a14316;background:#fff5e8;padding:5px;border-radius:5px")
        self.audit_note.hide()
        layout.addWidget(self.audit_note)
        self.chart = TrendChart()
        self.chart.trades_clicked.connect(self._show_trades)
        layout.addWidget(self.chart,1)
        self.note = label("","muted")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.help_text = label("","muted")
        self.help_text.setWordWrap(True)
        root.addWidget(self.help_text)
        self._explain()
        self.timer = QTimer(self,interval=5000)
        self.timer.timeout.connect(self.refresh)
        self.finished.connect(self._shutdown)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.closed:
            self.timer.start()
            self.refresh()

    def hideEvent(self,event):
        self.timer.stop()
        super().hideEvent(event)

    def _shutdown(self,*args):
        self.closed = True
        self.timer.stop()
        self.sequence += 1
        self._clear("")
        self.positions = []
        with QSignalBlocker(self.picker):
            self.picker.clear()
            self.picker.setToolTip("")

    def _explain(self):
        if self.scope == "account":
            self.help_text.setText("账户权益为初始资金、已实现盈亏和浮动盈亏之和。按收到的报价记录，断网后用可取得的历史分钟行情补录。")
        else:
            self.help_text.setText("按北京时间记录各时点收到的有效报价，历史分钟行情用于补录。调仓或长时间无报价时断开。浮盈已计滑点，不含已扣手续费。")

    def _clear(self, message):
        self.events, self.position = [], None
        self.trade_button.hide()
        self.trade_button.setText("成交明细")
        if self.executions:
            self.executions.grid.model().load([])
            self.executions.reject()
        if self.records:
            if isinstance(self.records.grid.model(),AccountRows):
                self.records.grid.model().load([])
            self.records.reject()
        self.history.setEnabled(False)
        self.history.setText("波动明细" if self.scope=="account" else "操作记录")
        self.history.setStyleSheet("")
        for value in self.values.values():
            value.setText("—")
            value.setToolTip("")
        names = ACCOUNT_FIELDS if self.scope == "account" else POSITION_FIELDS
        self.captions = dict(zip(names,self.captions.values()))
        self.values = dict(zip(names,self.values.values()))
        for key, caption in self.captions.items():
            caption.setText(names[key])
        self.chart.load([], message)
        self.stamp.setText(message)
        self.stamp.setStyleSheet("")
        self.note.clear()
        self.audit_note.hide()

    def _scope(self, scope):
        if scope == self.scope:
            return
        self.preferences[self.scope] = (self.period,self.chart.series)
        self.scope = scope
        account = scope == "account"
        self.period, key = self.preferences[scope]
        if account and self.position and not self.run:
            self.market = self.position["market"]
        self.positions = []
        with QSignalBlocker(self.picker):
            self.picker.clear()
            self.picker.setToolTip("")
            self.picker.setPlaceholderText("正在读取…")
            self.picker.setAccessibleName("选择交易账户及资金轮次" if account else "切换持仓或已结束的持仓记录")
        self.range_buttons["all"].setText("初始资金以来" if account else "持仓以来")
        self.range_buttons[self.period].setChecked(True)
        self.metric_buttons["pnl"].setText("累计盈亏" if account else "浮动盈亏")
        self.metric_buttons["price"].setVisible(not account)
        self.metric_buttons["equity"].setVisible(account)
        self.metric_buttons[key].setChecked(True)
        self._explain()
        self._change()
        self._metric(key)

    def _metric(self, key):
        self.chart.series = key
        self.reference.setText({"equity":"虚线为初始资金","price":"虚线为持仓均价",
                                "pct":"虚线为 0%","pnl":"虚线为盈亏平衡线"}[key])
        self.chart.update()

    def _range(self, period):
        if self.period != period:
            self.period = period
            self._change()

    def _choose(self, index):
        if 0 <= index < len(self.positions):
            if self.scope == "account":
                self.market, self.run = _account_id(self.positions[index])
                self.picker.setToolTip(self.picker.currentText())
            else:
                self.symbol, self.cycle = _identity(self.positions[index])
            self._change()

    def _change(self):
        self.sequence += 1
        self.loading = False
        self._clear("正在读取账户记录…" if self.scope=="account" else "正在读取持仓记录…")
        self.refresh()

    def refresh(self):
        if self.closed or not self.isVisible() or self.isMinimized() or self.loading:
            return
        if self.owner.epoch != self.epoch:
            self.reject()
            return
        self.sequence += 1
        seq = self.sequence
        self.loading = True
        query = {"range":self.period}
        account = self.scope == "account"
        if account:
            query.update(scope="account",market=self.market)
            if self.run:
                query["run"] = self.run
        else:
            if self.symbol:
                query["symbol"] = self.symbol
            if self.cycle:
                query["cycle"] = self.cycle

        def done(data):
            if not isValid(self) or seq != self.sequence or self.closed:
                return
            self.loading = False
            if self.owner.epoch != self.epoch:
                self.reject()
                return
            pos = (data or {}).get(self.scope)
            market, run = (self.market,self.run) if account else (self.symbol,self.cycle)
            identity = _account_id if account else _identity
            if (not data or data.get("range") != self.period or data.get("scope","position") != self.scope or
                    (pos and market and identity(pos)[0] != market) or
                    (pos and run and identity(pos)[1] != run)):
                self.note.setText("暂时无法更新，将在 5 秒后重试。")
                if not self.position:
                    self.stamp.clear()
                    self.chart.load([], "暂时无法读取本机记录")
                return
            if account:
                self._render_account(data)
            else:
                self._render(data)
        self.owner.host.request("/api/position-trend",query,done,on_error=lambda _:done(None))

    def _set_picker(self, choices, pos, identity, placeholder):
        with QSignalBlocker(self.picker):
            if choices != [self.picker.itemText(i) for i in range(self.picker.count())]:
                self.picker.clear()
                self.picker.addItems(choices)
                width = max((self.picker.fontMetrics().horizontalAdvance(c) for c in choices),default=0)
                self.picker.view().setMinimumWidth(min(width+48,self.screen().availableGeometry().width()-90))
            self.picker.setPlaceholderText(placeholder)
            self.picker.setEnabled(bool(self.positions))
            idx = next((i for i, p in enumerate(self.positions) if pos and identity(p)==identity(pos)), -1)
            self.picker.setCurrentIndex(idx)
            self.picker.setToolTip(self.picker.currentText())

    def _value(self,key,value,field):
        widget = self.values[key]
        text = _number(value,field)
        ink = color(value) if field in ("pnl","pct","finalNet","realized","unrealized") else INK
        font_size = 21 if len(text)<=10 else 16 if len(text)<=14 else 13
        widget.setStyleSheet(f"font-size:{font_size}px; font-weight:600; color:{ink}")
        widget.setText(text)
        widget.setToolTip(text)

    def _render_account(self,data):
        account = data.get("account")
        self.positions = list(data.get("accounts") or [])
        if account and not any(_account_id(a)==_account_id(account) for a in self.positions):
            self.positions.append(account)
        choices = []
        for a in self.positions:
            status = a.get("reason") or ("已结束" if a.get("ended") else "当前")
            start = a.get("started") or "—"
            choices.append(f'{a["name"]}   ·   {status}   ·   {start} 起   ·   {a["initial"]:,} {a["currency"]}')
        self._set_picker(choices,account,_account_id,"选择账户及资金轮次" if choices else "暂无账户记录")
        if not account:
            self._clear("请选择其他账户或轮次。" if choices else "暂无可核验的账户记录。")
            return
        self.position = account
        self.market, self.run = _account_id(account)
        unit = account["currency"]
        self.captions["equity"].setText("账户权益 · " + unit)
        for key in self.values:
            self._value(key,account.get(key),key)
        forced = account.get("liquidated") and account.get("equity")==0
        state = "爆仓强平 · 账户归零" if forced else (account.get("reason") or "当前账户")
        stamp = account.get("asof") or "—"
        self.stamp.setText(f"{state}   ·   北京时间 {stamp}")
        self.stamp.setStyleSheet("color:" + ("#bf411f" if forced else MUTED))
        self.audit_note.setText(account.get("auditNote") or "")
        self.audit_note.setVisible(bool(account.get("auditNote")))
        self.chart.load(data.get("points") or [],"这段时间暂无可核验的记录，可切换至初始资金以来。",
                        unit,initial=account["initial"])
        self._update_trades()
        points = self.chart.points
        self.history.setEnabled(bool(points))
        self.history.setText("波动明细")
        self.history.setStyleSheet("background:#fff1ee; color:#c73f25; border:1px solid #ffd9d0;" if forced else "")
        details = [f'初始资金 {_number(account["initial"],"equity")} {unit}', f'{len(points):,} 个时点']
        isolated_events = sum(pt.get("kind")=="逐仓强平" for pt in points)
        if isolated_events:
            details.append(f"逐仓强平 {isolated_events:,} 次")
        filled = sum(bool(pt.get("backfilled")) for pt in points)
        if filled:
            details.append(f'补录 {filled:,} 条')
        if account.get("pending"):
            details.append("正在补查历史行情")
        if account.get("incomplete"):
            details.append("部分历史数据缺失，仅显示可核验记录")
        self.note.setText("   ·   ".join(details))
        if self.records:
            self._update_account_records()

    def _render(self,data):
        self.audit_note.hide()
        pos = data.get("position")
        self.positions = list(data["positions"]) + list(data.get("closedPositions") or [])
        if pos and not any(_identity(p)==_identity(pos) for p in self.positions):
            self.positions.append(pos)
        choices = []
        for p in self.positions:
            cfg = self.owner.config[p["market"]]
            status = "多头" if p["side"]=="long" else "空头"
            if p.get("closed"):
                status = (p.get("closeReason") or "平仓") + " " + (p.get("closedAt") or "")[5:19]
            if margin_name(p):
                status = margin_name(p) + " · " + status
            choices.append(f'{cfg["name"]}    {p["name"]}   {p["code"]}   ·   {status}')
        self._set_picker(choices,pos,_identity,"选择持仓或已结束的记录" if choices else "暂无持仓记录")
        if not pos:
            self._clear("该持仓已结束，请切换记录。" if self.positions else
                        "暂无持仓记录。模拟成交后，系统会开始记录持仓波动。")
            self.stamp.setText("当前持仓及已结束记录")
            return
        changed = self.events != data.get("events") or pos.get("closed") != (self.position or {}).get("closed")
        self.position = pos
        self.symbol, self.cycle = _identity(pos)
        self.events = data.get("events") or []
        self.history.setEnabled(bool(self.events))
        self.history.setText(f"操作记录  {len(self.events)}" if self.events else "操作记录")
        forced = pos.get("closeReason") in FORCED
        isolated = pos.get("marginMode") == "isolated"
        recovered = forced and self.events and self.events[-1].get("backfilled")
        self.history.setStyleSheet("background:#fff1ee; color:#c73f25; border:1px solid #ffd9d0;" if forced else "")
        closed = pos.get("closed")
        cfg = self.owner.config[pos["market"]]
        unit = cfg["currency"]
        self.captions["price"].setText("结束前估值" if closed else "最新估值")
        self.captions["pnl"].setText(("最终净收益" if closed else "浮动盈亏") + " · " + unit)
        self.captions["pct"].setText("累计手续费" if closed else "收益率")
        quantity = "张" if pos["market"].endswith("OPT") else "手" if pos["market"].endswith("FUT") else "股"
        self.captions["qty"].setText(("结束前" if closed else "持有") + "数量 · " + quantity)
        for key in self.values:
            field = {"pnl":"finalNet","pct":"feesPaid"}.get(key,key) if closed else key
            self._value(key,pos.get(field),"fee" if field == "feesPaid" else field)
        stamp = pos.get("asof") or "暂无可核验报价时间"
        if closed:
            state = ("逐仓强平" if isolated and forced else (pos.get("closeReason") or "平仓")) + " · 已结束"
            if recovered:
                state += " · 历史补录"
        elif pos.get("stale"):
            state = "报价待更新，保留最后估值"
        else:
            state = "每 5 秒刷新"
        self.stamp.setText(f"{state}   ·   北京时间 {stamp}")
        ink = "#bf411f" if forced else "#a76713" if pos.get("stale") and not closed else MUTED
        self.stamp.setStyleSheet(f"color:{ink}")
        message = ("今日尚无可用采样。可切换至近 30 日或持仓以来查看已有记录。" if self.period=="today"
                   else "这段时间没有可核验的持仓报价。")
        self.chart.load(data.get("points") or [],message,unit,trades=data.get("trades"))
        self._update_trades()
        points = self.chart.points
        if closed:
            tip = "结束于 " + (pos.get("closedAt") or "—") + "  ·  曲线为结束前的持仓波动"
            if forced or (isolated and pos.get("settlementAdjustment")):
                adjustment = "逐仓限亏调整" if isolated else "归零调整"
                tip += f"  ·  {adjustment} " + _number(pos.get("settlementAdjustment"),"pnl") + " " + unit
            if pos.get("finalNet") is None:
                tip += "  ·  无完整结算数据"
        elif len(points) == 1:
            tip = "仅有 1 个采样点，收到下一笔有效报价后更新。"
        elif points:
            tip = f'{len(points):,} 个采样点   ·   移动鼠标查看时间和数值'
        else:
            tip = "联网后将继续采集可核验的报价。"
        if any(point.get("backfilled") for point in points):
            tip += "   ·   含历史分钟收盘价补录"
        self.note.setText(tip)
        if changed and self.records:
            self._update_records()

    def _update_trades(self):
        count = len(self.chart.trades)
        self.trade_button.setVisible(bool(count))
        self.trade_button.setText(f"B 买 · S 卖   {count:,} 笔")
        if self.executions and self.executions.all_trades:
            self.executions.grid.model().load(self.chart.trades)

    def _show_trades(self,trades):
        if self.closed or self.owner.epoch != self.epoch or not trades or self.executions:
            return
        dialog = self.executions = QDialog(self)
        dialog.setWindowTitle("模拟成交明细")
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.finished.connect(lambda _:setattr(self,"executions",None))
        dialog.all_trades = trades is self.chart.trades
        dialog.setMinimumWidth(650)
        dialog.resize(min(920,self.screen().availableGeometry().width()-48),380)
        layout = QVBoxLayout(dialog)
        frame, box = card()
        layout.addWidget(frame)
        what = self.range_buttons[self.period].text() if dialog.all_trades else f"本标记 {len(trades)} 笔"
        caption = label(self.picker.currentText() + "    ·    " + what,"heading")
        caption.setWordWrap(True)
        box.addWidget(caption)
        grid = dialog.grid = QTableView()
        grid.setModel(TradeRows(grid))
        grid.model().load(trades)
        grid.setAlternatingRowColors(True)
        grid.setSelectionBehavior(QAbstractItemView.SelectRows)
        grid.setSelectionMode(QAbstractItemView.SingleSelection)
        grid.setShowGrid(False)
        grid.verticalHeader().hide()
        grid.verticalHeader().setDefaultSectionSize(38)
        grid.horizontalHeader().setMinimumSectionSize(108)
        grid.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for column,width in ((0,176),(2,144)):
            grid.horizontalHeader().setSectionResizeMode(column,QHeaderView.Fixed)
            grid.setColumnWidth(column,width)
        grid.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        box.addWidget(grid,1)
        box.addWidget(label(f"价格单位 {self.chart.unit}   ·   B 买入或买平，S 卖出或卖开。分批成交逐笔列出。","muted"))
        dialog.open()

    def _records(self):
        from native_ui import table
        if not self.position or not self.history.isEnabled():
            return
        dialog = self.records = QDialog(self)
        account = self.scope == "account"
        dialog.setWindowTitle("账户波动明细" if account else "模拟持仓操作记录")
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.finished.connect(lambda _:setattr(self,"records",None))
        dialog.setMinimumWidth(660)
        dialog.resize(min(1100 if account else 945,self.screen().availableGeometry().width()-48),460)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16,16,16,16)
        frame, box = card()
        layout.addWidget(frame)
        if account:
            dialog.summary = label("","heading")
            dialog.summary.setWordWrap(True)
            box.addWidget(dialog.summary)
            grid = dialog.grid = QTableView()
            grid.setModel(AccountRows(grid))
            grid.setAlternatingRowColors(True)
            grid.setSelectionBehavior(QAbstractItemView.SelectRows)
            grid.setSelectionMode(QAbstractItemView.SingleSelection)
            grid.setShowGrid(False)
            grid.verticalHeader().hide()
            grid.verticalHeader().setDefaultSectionSize(36)
            grid.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
            grid.horizontalHeader().setMinimumSectionSize(114)
            grid.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            grid.horizontalHeader().setSectionResizeMode(0,QHeaderView.Fixed)
            grid.setColumnWidth(0,176)
            box.addWidget(grid,1)
            box.addWidget(label("最新记录在前。将鼠标停在表格上，可查看该项完整内容。","muted"))
            self._update_account_records()
            dialog.open()
            return
        pos = self.position
        cfg = self.owner.config[pos["market"]]
        mode = "   ·   " + margin_name(pos) if margin_name(pos) else ""
        title = label(f'{pos["name"]}   {pos["code"]}   ·   {cfg["name"]}{mode}   ·   {cfg["currency"]}',"heading")
        title.setWordWrap(True)
        box.addWidget(title)
        dialog.summary = label("","heading")
        dialog.summary.setWordWrap(True)
        box.addWidget(dialog.summary)
        grid = dialog.grid = table(["记录 / 行情时间","操作 / 委托号","数量 / 余量","成交 / 原价","手续费 / 滑点","本次净额"],54)
        grid.horizontalHeader().setMinimumSectionSize(72)
        box.addWidget(grid,1)
        dialog.note = label("","muted")
        dialog.note.setWordWrap(True)
        box.addWidget(dialog.note)
        self._update_records()
        dialog.open()

    def _update_account_records(self):
        self.records.summary.setText(self.picker.currentText() + "    ·    " + self.range_buttons[self.period].text())
        grid = self.records.grid
        scroll = grid.verticalScrollBar()
        offset = scroll.value()
        grid.model().load(self.chart.points)
        scroll.setValue(offset)

    def _update_records(self):
        from native_ui import put
        pos, dialog = self.position, self.records
        is_forced = pos.get("closeReason") in FORCED
        isolated = pos.get("marginMode") == "isolated"
        adjusted = is_forced or (isolated and pos.get("settlementAdjustment"))
        credits = isolated and any(e.get("settlementAdjustment") for e in self.events)
        title = "逐仓限亏调整" if isolated else "归零调整"
        dialog.summary.setVisible(bool(pos.get("closed")))
        if pos.get("closed"):
            summary = ["最终净收益  "+_number(pos.get("finalNet"),"pnl"),
                       "累计手续费  "+_number(pos.get("feesPaid"),"fee")]
            if adjusted:
                summary.append(title+"  "+_number(pos.get("settlementAdjustment"),"pnl"))
            dialog.summary.setText("     ·     ".join(summary))
        note = "按北京时间显示最近 100 条模拟操作。本次净额已扣该笔手续费。"
        if pos.get("closed") and pos.get("finalNet") is not None:
            note += "最终净收益已扣全部开平仓手续费。"
        if credits:
            note += "每笔先列费后净额，再列逐仓限亏调增额。"
        if adjusted and pos.get("closed") and pos.get("finalNet") is not None:
            note += "最终净收益已含" + title + "。"
        if is_forced:
            if isolated:
                note += "逐仓强平只处理这个合约及其挂单。"
            if self.events[-1].get("backfilled") and self.events[-1].get("processedAt"):
                note += "本次强平补记于 " + self.events[-1]["processedAt"] + "。"
        dialog.note.setText(note)
        grid = dialog.grid
        grid.horizontalHeaderItem(5).setText("净额 / 调增" if credits else "本次净额")
        grid.setRowCount(len(self.events))
        for i,e in enumerate(reversed(self.events)):
            price = _number(e.get("price"),"price")
            raw = _number(e.get("rawPrice"),"price")
            stamped = ((e.get("time") or "")[5:] or "—") + "\n" + ((e.get("asof") or "")[5:] or "—")
            put(grid,i,0,stamped)
            tooltip = "记录 " + e["time"] + "\n行情 " + (e.get("asof") or "—") + "\n来源 " + (e.get("source") or "—")
            if e.get("processedAt"):
                tooltip += "\n补记 " + e["processedAt"]
            grid.item(i,0).setToolTip(tooltip)
            forced = e["kind"] in FORCED
            order = f'\n#{e["orderId"]}' if e.get("orderId") else ""
            action = "逐仓强平" if forced and isolated else e["kind"]
            put(grid,i,1,action+(" · 补录" if e.get("backfilled") else "")+order,"#cc4529" if forced else INK,forced)
            put(grid,i,2,_number(e["qty"],"qty")+"\n"+_number(e["remainingQty"],"qty"))
            put(grid,i,3,price+"\n"+raw)
            fee = _number(e.get("fee"),"fee")
            put(grid,i,4,fee+"\n"+_number(e.get("slippage"),"price"))
            result = _number(e.get("realized"),"pnl")
            if credits:
                result += "\n" + _number(e.get("settlementAdjustment",0),"pnl")
            put(grid,i,5,result,color(e.get("realized")) if not e.get("settlementAdjustment") else INK)
