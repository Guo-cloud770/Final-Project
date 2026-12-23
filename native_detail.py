"""Native quote view. Paint only public observations, never fabricated chart points."""
from bisect import bisect_right
from datetime import date, datetime
from html import escape
from math import isfinite

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFrame, QGridLayout, QHeaderView, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QTextEdit, QVBoxLayout, QWidget,
)

from native_ui import prefer_quote, put, quote_session, quote_stamp, quote_zone, source_name, table

BLUE, RED, GREEN = "#1664e8", "#df394d", "#009b73"
INK, MUTED, GRID = "#17243b", "#65758b", "#e6ebf4"
GOLD = "#e5a51c"
PERIODS = {"time": "分时", "5d": "五日", "day": "日K", "week": "周K", "month": "月K"}
INDICATORS = ["VOL", "MACD", "量比", "DDX", "DDY", "DDZ", "BBD", "ratioBS", "capitalGame"]
MA = {5: BLUE, 10: GOLD, 20: "#a05ace", 30: "#008c99", 60: "#d95888",
      120: "#e36a24", 250: "#546786"}
NAMES = {"CN": "A股", "HK": "港股", "US": "美股", "INDEX": "指数",
         "CNOPT": "A股期权", "CNFUT": "A股期货", "USOPT": "美股期权", "USFUT": "美股期货"}
LEFT = Qt.AlignLeft | Qt.AlignVCenter
RIGHT = Qt.AlignRight | Qt.AlignVCenter
CENTER = Qt.AlignCenter


def number(x):
    return isinstance(x, (int, float)) and isfinite(x)


def fmt(x, digits=2, sign=False):
    if not number(x):
        return "—"
    return ("+" if sign and x > 0 else "") + f"{x:.{digits}f}"


def percent(value, sign=False):
    return fmt(value, 2, sign) + "%" if number(value) else "—"


def candle_values(bars, index):
    """Use the preceding candle from the full series, even if it's off screen."""
    bar = bars[index]
    prev = bars[index-1]["close"] if index else None
    change = bar["close"] - prev if prev else None
    return dict(bar, price=bar["close"], prev=prev, change=change,
                pct=change / prev * 100 if prev else None)


def cursor_label(stamp, period):
    # Use the displayed session clock, including the date after midnight.
    if period in ("time", "5d") and len(stamp) >= 16:
        return stamp[5:10] + " " + stamp[11:16]
    return stamp[:10]


def compact(x, digits=0):
    if not number(x):
        return "—"
    for magnitude, suffix in [(1e12, "万亿"), (1e8, "亿"), (1e4, "万")]:
        if abs(x) >= magnitude:
            return fmt(x / magnitude) + suffix
    return fmt(x, digits)


def tone(x):
    return RED if (x or 0) > 0 else GREEN if (x or 0) < 0 else INK


def precision(q):
    p = q.get("price") or 0
    if q.get("market") == "CNOPT" or 0 < p < 1:
        return 4
    return 3 if q.get("market") == "HK" or round(p, 2) != p else 2


def esc(s):
    return escape(str(s or ""))


def manual_match_note(quote):
    if quote.get("snapshot"):
        return "旧快照仅供参考，不参与撮合。手动委托等待新成交。"
    if (quote.get("ageSeconds") or 0) > 1200 or quote.get("expired"):
        return "行情延迟超过 20 分钟，手动委托等待有效的新成交。"
    if quote.get("delayedMatch") and quote.get("asof"):
        return "行情延迟 ≤ 20 分钟，手动委托可按随后收到的新成交模拟撮合。"
    if quote.get("stale"):
        return "可提交手动委托，等待有效的新成交。"
    return ""


class QuoteExpiry(QTimer):
    """Expire a delayed quote locally if updates stop arriving."""
    def __init__(self, parent, on_expired):
        super().__init__(parent)
        self.setSingleShot(True)
        self.setTimerType(Qt.PreciseTimer)
        self.on_expired = on_expired
        self.timeout.connect(self.expire)

    def observe(self, q):
        self.stop()
        self.quote = q
        age = q.get("ageSeconds")
        if q.get("delayedMatch") and not q.get("snapshot") and number(age) and 60 < age <= 1200:
            self.start(int((1201 - age) * 1000))

    def expire(self):
        self.on_expired(dict(self.quote, stale=True, delayedMatch=False, expired=True, lagLabel="报价超时"))


def multiplier_text(quote):
    value = quote.get("multiplier")
    if not number(value) or value <= 0:
        return "—"
    units = {"USFUT_GC": " 金衡盎司", "USFUT_BTC": " BTC", "USFUT_MBT": " BTC"}
    return f"{value:,.8f}".rstrip("0").rstrip(".") + units.get(quote.get("symbol"), "")


def ema(values, size):
    result, last = [], values[0]
    for value in values:
        last += (value - last) * 2 / (size + 1)
        result.append(last)
    return result


def averages(bars, intraday, single_session=False):
    closes = [r["close"] for r in bars]
    if not intraday:
        sums = [0]
        for value in closes:
            sums.append(sums[-1] + value)
        return [(f"MA{n}", color, [(sums[i] - sums[i-n]) / n if i >= n else None
                                    for i in range(1, len(sums))]) for n, color in MA.items()]
    avg, day = [], None
    for bar in bars:
        # Beijing midnight may fall in the middle of a US trading session.
        trading_day = bar.get("tradeDay") or (bar.get("exchangeTime") or bar["time"])[:10]
        if day is None or (not single_session and trading_day != day):
            day, volume, amount, missing = trading_day, 0, 0, False
        v = bar.get("volume")
        if not number(v):
            missing = True
        elif not missing:
            volume += v
            amount += bar["close"] * v
        avg.append(bar.get("reportedMean") or (amount / volume if volume and not missing else None))
    return [("价格", BLUE, closes), ("分时加权均价", GOLD, avg)]


def indicator(bars, data, name):
    """Return histogram, line series and an explanation for the active study."""
    volume = [r.get("volume") for r in bars]
    if name == "VOL":
        return volume, [], "当前周期的公开成交量"
    if name == "MACD":
        prices = [r["close"] for r in bars]
        dif = [x-y for x, y in zip(ema(prices, 12), ema(prices, 26))]
        dea = ema(dif, 9)
        return [2*(x-y) for x, y in zip(dif, dea)], [("DIF", BLUE, dif), ("DEA", GOLD, dea)], "MACD (12, 26, 9)"
    if name == "量比":
        ratio = [None] * len(volume)
        for i in range(5, len(volume)):
            past = volume[i-5:i]
            if all(map(number, past)) and sum(past) and number(volume[i]):
                ratio[i] = volume[i] * 5 / sum(past)
        return [], [("量比", BLUE, ratio)], "本周期成交量与前 5 个周期均量之比"
    if name == "ratioBS":
        values = [(data.get("ratios") or {}).get(r["time"]) for r in bars]
        return [], [("买卖量比", BLUE, values)], "腾讯公开逐笔明细中完整分钟的主动买卖量比"
    if name in ("BBD", "capitalGame"):
        flows = data.get("flows") or {}
        rows = [flows.get(r["time"]) or [] for r in bars]
        def series(index):
            return [row[index] if index < len(row) else None for row in rows]
        if name == "BBD":
            return series(0), [], "东方财富主力净流入（元）"
        kinds = [("超大单", RED), ("大单", GOLD), ("中单", BLUE), ("小单", GREEN)]
        return [], [(k, c, series(4-i)) for i, (k,c) in enumerate(kinds)], "东方财富分档净流入（元）"
    return [], [], "缺少完整逐单数据，无法计算此指标"


TRADE_SIDES = {"buy":"买入开仓", "cover":"买入平空", "sell":"卖出平仓", "short":"卖出开空"}


def chart_trades(rows, symbol):
    """Retain each verified fill separately, including equal-time partial fills."""
    trades = []
    for trade in rows or ():
        if (not symbol or not isinstance(trade,dict) or trade.get("symbol") != symbol
                or not isinstance(trade.get("side"),str) or trade["side"] not in TRADE_SIDES
                or trade.get("kind") == "账户重置"
                or type(trade.get("qty")) is not int or trade["qty"] <= 0
                or type(trade.get("price")) not in (float,int)
                or not isfinite(trade["price"]) or trade["price"] <= 0):
            continue
        try:
            stamp = datetime.strptime(trade["time"], "%Y-%m-%d %H:%M:%S")
        except (ValueError,TypeError,KeyError):
            continue
        buy = trade["side"] in ("buy","cover")
        forced = trade.get("kind") == "爆仓强平"
        typ = ("历史汇总 · 委托记录时间" if trade.get("aggregate") else
               "分钟补记" if trade.get("backfilled") else "逐笔成交")
        trades.append(dict(trade, stamp=stamp, marker="B" if buy else "S", forced=forced,
                           recordType=typ, direction=TRADE_SIDES[trade["side"]]))
    return sorted(trades,key=lambda r:r["stamp"])


def trade_positions(trades, bars, period, axis, quote):
    """Place Beijing fills on the session clock or on the local trading day's candle."""
    from intraday import _hours, _offset, _period_key
    if not trades or not bars:
        return []
    if not axis:
        slots = {}
        for i, row in enumerate(bars):
            try:
                key = (row["time"][:16] if period in ("time","5d") else
                       _period_key(date.fromisoformat(row["time"][:10]), period))
                slots[key] = i
            except (TypeError,ValueError):
                continue
        if period in ("time","5d"):
            minutes = sorted(slots)
    result = []
    for trade in trades:
        stamp = trade["stamp"]
        if axis:
            start = axis.get("start")
            if axis.get("cryptoDate"):
                start = axis["cryptoDate"] + " 07:00"
            if start:
                pos = (stamp - datetime.fromisoformat(start)).total_seconds()/60
            else:
                if trade["time"][:10] != bars[0]["time"][:10]:
                    continue
                ranges = _hours(quote.get("market"),quote.get("symbol"),stamp.date(),[])
                pos = _offset(stamp.hour*60+stamp.minute+stamp.second/60,ranges)
            if pos is None or not 0 <= pos <= axis["minutes"]:
                continue
        elif period in ("time","5d"):
            minute = trade["time"][:16]
            pos = slots.get(minute)
            if pos is None:
                # A fill can survive a missing quote minute. Its actual price
                # stays untouched; interpolate only the horizontal position.
                idx = bisect_right(minutes,minute)
                if 0 < idx < len(minutes):
                    before, after = minutes[idx-1:idx+1]
                    if before[:10] == minute[:10] == after[:10]:
                        a, b = datetime.fromisoformat(before), datetime.fromisoformat(after)
                        pos = slots[before] + (stamp-a)/(b-a)*(slots[after]-slots[before])
        else:
            try:
                day = date.fromisoformat(trade["tradingDay"])
            except (TypeError,ValueError,KeyError):
                continue
            pos = slots.get(_period_key(day,period))
        if pos is not None:
            result.append((pos,trade))
    return result


def trade_price(trade):
    return f'{trade["price"]:.8f}'.rstrip("0").rstrip(".")


def trade_tooltip(rows):
    lines = ["我的成交  ·  北京时间"]
    for t in rows[:5]:
        price = ("均价 " if t.get("aggregate") else "成交价 ") + trade_price(t)
        lines.append(f'{t["time"]}    {t["direction"]}    {t["qty"]:,} × {price}')
        lines.append(("爆仓强平 · " if t["forced"] else "") + t["recordType"])
    lines.append(f"点击查看全部 {len(rows)} 条记录")
    return "\n".join(lines)


class PriceChart(QWidget):
    inspectionChanged = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(400, 292)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.study = "VOL"
        self.period = "time"
        self.intra = True
        self.candle_index = None
        self.clear("请选择证券")

    def clear(self, text):
        self.bars, self.message = [], text
        self.trades, self.anchors, self.trade_hits = [], [], []
        self.data, self.chart_tip = {}, ""
        self.setCursor(Qt.CrossCursor)
        self.axis = None
        self.offset = self.count = 0
        self.step = 1
        self.pointer = self.drag = None
        self.setToolTip("")
        self._sync_cursor()

    def load(self, result, period):
        self.intra = period in ("time", "5d")
        fields = ("close",) if self.intra else ("open", "high", "low", "close")
        bars = [row for row in result.get("bars") or [] if row.get("time")
                and all(number(row.get(k)) and row[k] > 0 for k in fields)]
        axis = result.get("timeAxis") if period == "time" else None
        if period == "time" and (not axis or len(axis["offsets"]) != len(bars)):
            from intraday import beijing_chart, chart
            raw = [dict(b,time=b["exchangeTime"]) if b.get("exchangeTime") else b for b in bars]
            bars, axis = chart(result["quote"], raw)
            bars, axis = beijing_chart(result["quote"], bars, axis)
        if not bars or result.get("simulated"):
            self.clear("行情源暂无此周期的数据，可切换其他周期")
            self.trades = chart_trades(result.get("trades"),result["quote"].get("symbol"))
            self.axis = axis
            if axis and axis.get("cryptoDate"):
                self.message = "等待本时段分时行情（北京时间 07:00 至次日 06:00）"
            elif axis and axis.get("segments"):
                self.message = "等待本交易日的分时行情（北京时间）"
            return
        if not self.bars or period != self.period or axis:
            self.count = self.offset = 0
        if period != self.period:
            self.pointer = self.drag = None
        self.axis = axis
        self.period, self.bars, self.data = period, bars, result
        quote = result["quote"]
        self.set_trades(result.get("trades"))
        self.digits = precision(quote)
        exchange_stamp = bars[-1].get("exchangeTime") or bars[-1]["time"]
        self.base = quote.get("prev") if period == "time" and exchange_stamp[:10] == str(quote.get("asof"))[:10] else None
        # Reserve the same gutter for every cursor position and zoom level.
        # High-value contracts and four-decimal options can exceed 58 pixels.
        peak = max(b["close" if self.intra else "high"] for b in bars)
        metrics = QFontMetrics(self._plot_font())
        self.gutter = max(58, metrics.horizontalAdvance(fmt(max(peak,self.base or 0),self.digits)) + 14)
        self.lines = averages(bars, self.intra, period == "time")
        self.choose(self.study)
        self._sync_cursor(reloaded=True)

    def set_trades(self, rows):
        quote = self.data["quote"]
        self.trades = chart_trades(rows,quote.get("symbol"))
        self.anchors = trade_positions(self.trades,self.bars,self.period,self.axis,quote)
        self.trade_hits = []
        self.update()

    def choose(self, study):
        self.study = study
        if self.bars:
            self.hist, self.sub, description = indicator(self.bars, self.data, study)
            self.chart_tip = description + ("。蓝点标记最新有效报价，空白部分尚无行情。" if self.axis
                                            else "。移动查看数值，滚轮缩放，拖动查看历史。")
            self.setToolTip(self.chart_tip)
        self.update()

    def zoom(self, factor):
        if self.bars and not self.axis:
            self.count = min(len(self.bars), max(12, round(self.visible * factor))) if factor else 0
            if not factor:
                self.offset = 0
            self._sync_cursor()

    @property
    def visible(self):
        default = len(self.bars) if self.intra else max(32, self.width() // 8)
        return min(len(self.bars), self.count or default)

    def _plot_font(self):
        font = QFont(self.font())
        font.setPixelSize(11)
        return font

    def _viewport(self):
        left, right = self.gutter, self.width() - (52 if self.intra else 6)
        count = self.visible
        self.offset = min(self.offset, len(self.bars) - count)
        end = len(self.bars) - self.offset
        self.step = (right-left) / (self.axis["minutes"] if self.axis else count)
        return left, right, end-count, end

    def _sync_cursor(self, reloaded=False):
        # The header and the painted crosshair share one absolute candle index.
        index = None
        if self.bars and not self.intra and self.pointer is not None:
            left, right, start, end = self._viewport()
            pointer = min(self.pointer, right) if self.drag else self.pointer
            if left <= pointer <= right:
                index = min(end-1, start + int((pointer-left) / self.step))
        if index != self.candle_index or (reloaded and index is not None):
            self.candle_index = index
            self.inspectionChanged.emit()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_cursor()

    def wheelEvent(self, event):
        if self.axis:
            event.ignore()
            return
        self.zoom(.75 if event.angleDelta().y() > 0 else 1.33)
        event.accept()

    def mouseMoveEvent(self, event):
        self.pointer = event.position().x()
        hit = self.trade_at(event.position()) if not self.drag else None
        self.setToolTip(trade_tooltip(hit) if hit else self.chart_tip)
        self.setCursor(Qt.PointingHandCursor if hit else Qt.CrossCursor)
        if self.drag and self.bars and not self.axis:
            x, offset = self.drag
            self.offset = max(0, min(len(self.bars)-self.visible, offset + round((self.pointer-x)/self.step)))
        self._sync_cursor()

    def leaveEvent(self, event):
        self.pointer = None
        self._sync_cursor()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            hit = self.trade_at(event.position())
            if hit:
                self.show_trades(hit)
                return
            if not self.axis:
                self.drag = event.position().x(), self.offset
            self.mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.drag = None

    def trade_at(self, point):
        return next((rows for rect,rows in self.trade_hits if rect.contains(point)),None)

    def show_trades(self, rows=None):
        if rows is None:
            rows = self.trades
        if not rows:
            return
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle(f'我的成交  ·  {rows[0]["symbol"]}')
        dialog.resize(880, min(600, max(240, 160+len(rows)*52)))
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(15,15,15,15)
        layout.addWidget(label("heading",f'我的成交   ·   {len(rows):,} 条记录'))
        grid = table(["北京时间","方向","成交价 / 均价","数量","委托号","记录类型"],52)
        grid.setRowCount(len(rows))
        for i, t in enumerate(reversed(rows)):
            put(grid,i,0,t["time"].replace(" ","\n"))
            put(grid,i,1,t["direction"]+("\n爆仓强平" if t["forced"] else ""),
                RED if t["marker"] == "B" else GREEN,True)
            put(grid,i,2,trade_price(t))
            put(grid,i,3,f'{t["qty"]:,}')
            put(grid,i,4,str(t.get("orderId") or "—"))
            put(grid,i,5,t["recordType"].replace(" · ","\n"),MUTED)
        grid.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeToContents)
        layout.addWidget(grid,1)
        if any(r.get("aggregate") for r in rows):
            note = label("muted","历史汇总按委托最后记录时间标注，显示累计成交量和成交均价。")
            note.setWordWrap(True)
            layout.addWidget(note)
        dialog.open()

    def _time_grid(self, painter, left, right, top, bottom, sub_top, sub_bottom, tag):
        # Reserve the edges and lunch label before placing the other clock marks.
        width = right-left
        occupied = [(tag.left()-3, tag.right()+3)] if tag else []
        minutes = self.axis["minutes"]
        parts = self.axis.get("segments") or []
        colors = [("#edf0fc","#4f5794"),("#fff4dc","#946319"),("#e5f0ff","#1456ba"),("#e2f6f3","#007361")]
        for part,(bg,ink) in zip(parts,colors):
            start = left + part["start"]*width/minutes
            span = (part["end"]-part["start"])*width/minutes
            rect = QRectF(start,top-23,span-1,19)
            painter.fillRect(rect,QColor(bg))
            painter.setPen(QColor(ink))
            painter.drawText(rect,CENTER,part["name"])
        boundaries = {part["start"] for part in parts}
        for minute, title in sorted(self.axis["ticks"], key=lambda tick:
                                   0 if tick[0] in (0,minutes) else 1 if "/" in tick[1] or "次日" in tick[1] or tick[0] in boundaries else 2):
            x = left + minute*width/minutes
            painter.setPen(QPen(QColor(GRID),1))
            painter.drawLine(QPointF(x,top),QPointF(x,bottom))
            painter.drawLine(QPointF(x,sub_top),QPointF(x,sub_bottom))
            span = painter.fontMetrics().horizontalAdvance(title) + 10
            start = max(0, min(self.width() - span, x-span/2))
            if any(start < b and start+span > a for a,b in occupied):
                continue
            painter.setPen(QColor(MUTED))
            painter.drawText(QRectF(start,self.height()-19,span,18), CENTER, title)
            occupied.append((start,start+span))

    def _time_cursor(self, x, left):
        offsets = self.axis["offsets"]
        if x is None or not offsets or x < left+offsets[0]*self.step:
            return None
        # Only the empty tail sticks to the latest observation. Missing minutes
        # within the series still have no price, including maintenance breaks.
        if x >= left + offsets[-1]*self.step:
            return len(offsets)-1
        minute = (x-left)/self.step
        i = bisect_right(offsets,minute)
        if i and (i == len(offsets) or offsets[i]-minute >= minute-offsets[i-1]):
            i-=1
        tolerance = self.step/2 if self.axis.get("maxGap") or self.axis.get("cryptoDate") else max(1,self.step/2)
        return i if abs(offsets[i]-minute)*self.step <= tolerance else None

    @staticmethod
    def _beacon(painter, point):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        glow=QRadialGradient(point,9)
        glow.setColorAt(0,QColor(0,114,255,150))
        glow.setColorAt(.55,QColor(0,129,255,58))
        glow.setColorAt(1,QColor(0,144,255,0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(point,9,9)
        painter.setPen(QPen(QColor("white"),1.3))
        painter.setBrush(QColor("#007aff"))
        painter.drawEllipse(point,3.6,3.6)
        painter.restore()

    def _trade_marks(self, painter, points, left, right, top, bottom, y):
        """A pin per fill. Pack adjacent labels by direction without moving pins."""
        if not points:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        font = self._plot_font()
        font.setBold(True)
        painter.setFont(font)
        occupied = [QRectF(x-4,y(t["price"])-4,8,8) for x,t in points]
        for marker, color in (("S", GREEN),("B", RED)):
            groups = []
            for x, trade in points:
                if trade["marker"] != marker:
                    continue
                if not groups or x-groups[-1][0][0] > 18:
                    groups.append([])
                groups[-1].append((x,y(trade["price"]),trade))
            for group in groups:
                rows = [item[2] for item in group]
                cx = sum(item[0] for item in group)/len(group)
                cy = max(item[1] for item in group) if marker=="B" else min(item[1] for item in group)
                tag = marker
                if any(r["forced"] for r in rows):
                    tag += " 强平"
                if any(r.get("aggregate") for r in rows):
                    tag += "*"
                if len(group)>1:
                    tag += f"×{len(group)}" if len(group)<100 else "×99+"
                width = max(17,painter.fontMetrics().horizontalAdvance(tag)+9)
                x = min(right-width,max(left,cx-width/2))
                direction = 1 if marker == "B" else -1
                for delta in (20,-20,40,-40,60,-60,80,-80,100,-100):
                    yy = max(top+1,min(bottom-18,cy+direction*delta-8.5))
                    rect = QRectF(x,yy,width,17)
                    if not any(r.intersects(rect.adjusted(-1,-1,1,1)) for r in occupied):
                        break
                occupied.append(rect)
                painter.setPen(QPen(QColor(color),1))
                # Keep the label close to an actual fill, even with many prices.
                anchor = min(group,key=lambda item:abs(item[0]-cx)+abs(item[1]-cy))
                painter.drawLine(QPointF(anchor[0],anchor[1]),rect.center())
                painter.setPen(QPen(QColor("white"),1.2))
                painter.setBrush(QColor(color))
                for px,py,t in group:
                    painter.drawEllipse(QPointF(px,py),3.1,3.1)
                painter.drawRoundedRect(rect,5,5)
                painter.setPen(QColor("white"))
                painter.drawText(rect,CENTER,tag)
                self.trade_hits.append((rect,rows))
        painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            self._paint(painter)
        finally:
            painter.end()

    def _paint(self, p):
        self.trade_hits = []
        w, h = self.width(), self.height()
        p.setFont(self._plot_font())
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setPen(QColor(MUTED))
        extended = self.axis and self.axis.get("segments")
        max_gap = (self.axis or {}).get("maxGap")
        breaks = frozenset((self.axis or {}).get("breaks", ()))
        top, bottom = (65 if extended else 60), h * .67
        sub_top, sub_bottom = bottom + 30, h - 24
        left, right, start, end = self._viewport() if self.bars else (58, w-52, 0, 0)
        if not self.bars:
            if self.axis:
                self._time_grid(p,left,right,top,bottom,sub_top,sub_bottom,None)
            p.setPen(QColor(MUTED))
            p.drawText(self.rect(), CENTER, self.message)
            return
        def text(x, y, width, message, color=MUTED, align=LEFT):
            p.setPen(QColor(color))
            p.drawText(QRectF(x, y-9, width, 18), align, message)

        def line(x1, y1, x2, y2, color=GRID, dashed=False):
            pen = QPen(QColor(color), 1)
            if dashed:
                pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        width = max(.75, self.step*.67)
        def x(i):
            if self.axis:
                return left + self.axis["offsets"][i]*self.step
            return left + (i-start+.5) * self.step

        cursor_index = self.candle_index
        if self.axis:
            cursor_index = self._time_cursor(self.pointer,left)
        elif self.intra and self.pointer is not None:
            cursor_index = min(end-1,max(start,start+int((self.pointer-left)/self.step)))
        current = end-1 if cursor_index is None else cursor_index
        row = self.bars[current]
        tag = None
        if cursor_index is not None:
            tag_text = cursor_label(row["time"], self.period)
            span = p.fontMetrics().horizontalAdvance(tag_text) + 8
            tag = QRectF(max(1, min(w-span-1, x(current)-span/2)), h-18, span, 16)
        if self.axis:
            self._time_grid(p,left,right,top,bottom,sub_top,sub_bottom,tag)
        volume = "最新报价" if row.get("quoteOnly") else "量 " + compact(row.get("volume"))
        if self.intra:
            stamp = ((self.axis or {}).get("zone", "") + " " + row["time"]).lstrip()
            text(0, 9, w, stamp + "    " + volume, INK)
        else:
            bar = candle_values(self.bars, current)
            delta = "涨跌 " + fmt(bar["change"],self.digits,True) + "  " + percent(bar["pct"],True)
            measure = p.fontMetrics().horizontalAdvance
            size = measure(delta) + 4
            price_name = "现" if row.get("forming") else "收"
            fields = [t + " " + fmt(row[k], self.digits) for t,k in
                      (("开","open"), ("高","high"), ("低","low"), (price_name,"close"))]
            # Narrow plots keep the full selected price instead of clipping its last digits.
            captions = ("    ".join([row["time"], *fields, volume]),
                        "  ".join([row["time"], *fields]),
                        "    ".join([row["time"], fields[-1], volume]),
                        "  ".join([row["time"], fields[-1]]))
            desc = next((s for s in captions if measure(s) <= w-size-6), fields[-1])
            text(0, 9, w-size-6, desc, INK)
            text(w-size, 9, size, delta, tone(bar["change"]), RIGHT)
        # Keep all seven averages legible even when the chart is narrow.
        columns = min(len(self.lines), max(4, w // 100))
        for j, (title, color, vals) in enumerate(self.lines):
            unit = min(155, w / columns)
            index = current-1 if row.get("quoteOnly") and j and current > 0 else current
            text((j % columns)*unit, 26+15*(j//columns), unit, title+" "+fmt(vals[index], self.digits), color)
        values = [v for _,_,seq in self.lines for v in seq[start:end] if number(v)]
        if not self.intra:
            values.extend(r[k] for r in self.bars[start:end] for k in ("high","low"))
        fills = [(left+pos*self.step if self.axis else x(pos),t)
                 for pos,t in self.anchors if self.axis or start <= pos < end]
        values.extend(t["price"] for _,t in fills)
        hi, lo = max(values), min(values)
        pad = max((hi-lo)*.07, 10**-self.digits)
        base = self.base or self.bars[0]["close"]
        if self.intra:
            span = max(hi-base, base-lo)+pad
            hi, lo = base+span, base-span
        else:
            hi, lo = hi+pad, lo-pad

        def y(value):
            return top + (hi-value)*(bottom-top)/(hi-lo)

        price_tag = None
        if cursor_index is not None:
            cursor_y = y(row["close"])
            price_text = fmt(row["close"],self.digits)
            span = p.fontMetrics().horizontalAdvance(price_text) + 8
            price_tag = QRectF(max(0,left-6-span), cursor_y-8, span, 16)

        for j in range(5):
            value = hi - (hi-lo) * j / 4
            mid = self.intra and j == 2
            color = tone(value-base) if self.intra and not mid else MUTED
            line(left, y(value), right, y(value), "#aab9d0" if mid else GRID, mid)
            if not price_tag or abs(y(value)-cursor_y) >= 17:
                text(0, y(value), left-5, fmt(value,self.digits), color, RIGHT)
            if self.intra:
                text(right, y(value), w-right, fmt(0 if mid else (value/base-1)*100, 2, True)+"%", color, RIGHT)

        labels = 0 if self.axis else min(self.visible, max(2, int((right-left)/95)))
        for j in range(labels):
            i = start + round((self.visible-1)*j/max(1, labels-1))
            if j not in (0,labels-1):
                line(x(i), top, x(i), bottom)
            stamp = self.bars[i]["time"]
            label = stamp[11:16] if self.period == "time" else stamp[5:16] if self.period == "5d" else stamp[:10]
            pos = max(0, min(w-84,x(i)-42))
            if not tag or pos+87 <= tag.left() or pos >= tag.right()+3:
                text(pos, h-10, 84, label, MUTED, CENTER)

        def series(seq, color, axis, fill=False, thickness=1.45):
            p.setRenderHint(QPainter.Antialiasing)
            pen = QPen(QColor(color), thickness)
            if fill:
                gradient = QLinearGradient(0, top, 0, bottom)
                gradient.setColorAt(0,QColor(22,100,232,54))
                gradient.setColorAt(1,QColor(22,100,232,2))
            first = None
            offsets = self.axis["offsets"] if max_gap is not None else []
            for i in range(start,end+1):
                valid = i < end and number(seq[i])
                if first is not None and (not valid or i in breaks or (max_gap is not None and
                        offsets[i]-offsets[i-1] > max_gap)):
                    if first == i-1:
                        p.setPen(pen)
                        p.drawPoint(QPointF(x(first),axis(seq[first])))
                    else:
                        p.strokePath(path,pen)
                        if fill:
                            path.lineTo(x(i-1),bottom)
                            path.lineTo(x(first),bottom)
                            path.closeSubpath()
                            p.fillPath(path,gradient)
                    first = None
                if valid:
                    point = QPointF(x(i),axis(seq[i]))
                    if first is None:
                        first = i
                        path = QPainterPath(point)
                    else:
                        path.lineTo(point)
            p.setRenderHint(QPainter.Antialiasing,False)

        if not self.intra:
            for i in range(start,end):
                b = self.bars[i]
                c = tone(b["close"]-b["open"])
                line(x(i),y(b["high"]),x(i),y(b["low"]),c)
                rect = QRectF(x(i)-width/2, min(y(b["open"]),y(b["close"])), width,
                              max(1,abs(y(b["open"])-y(b["close"]))))
                if c == RED and width >= 3:
                    p.fillRect(rect,QColor("white"))
                    p.drawRect(rect)
                else:
                    p.fillRect(rect,QColor(c))
        for j, (_,color,seq) in enumerate(self.lines):
            series(seq,color,y,self.intra and j==0,1.85 if self.intra else 1.25)

        subvalues = [v for _,_,seq in self.sub for v in seq[start:end] if number(v)]
        subvalues.extend(v for v in self.hist[start:end] if number(v))
        if not subvalues:
            reason = "缺少逐单记录" if self.study in ("DDX","DDY","DDZ") else "缺少此区间的公开数据"
            p.fillRect(QRectF(left, sub_top-10, right-left, sub_bottom-sub_top+10), QColor("#f5f8fc"))
            text(left,(sub_top+sub_bottom)/2, right-left,self.study+" 暂不可用 · "+reason,MUTED,CENTER)
        else:
            high, low = max(0,max(subvalues)), min(0,min(subvalues))
            scale = (sub_bottom-sub_top)/(high-low or 1)
            def sy(v):
                return sub_top+(high-v)*scale
            line(left,sy(0),right,sy(0))
            for v in set((high,low)):
                text(0,sy(v),left-5,compact(v, 3 if abs(v)<1 else 1),MUTED,RIGHT)
            cursor = 0
            reading = current
            if ((cursor_index is None and self.study in ("ratioBS","BBD","capitalGame"))
                    or (row.get("quoteOnly") and self.study in ("VOL","量比"))):
                seq = self.hist or self.sub[0][2]
                prior = next((i for i in range(current, start-1, -1) if number(seq[i])), current)
                if prior != current:
                    reading = prior
                    text(0,bottom+15,110,self.bars[prior]["time"])
                    cursor = 113
            if self.hist:
                value = self.hist[reading]
                title = self.study+" "+compact(value,0 if self.study=="VOL" else 3)
                text(cursor,bottom+15,127,title,INK)
                cursor += 128
                for i in range(start,end):
                    value = self.hist[i]
                    if not number(value):
                        continue
                    if self.study == "VOL":
                        ref = (self.bars[i-1]["close"] if i else base) if self.intra else self.bars[i]["open"]
                        delta = self.bars[i]["close"]-ref
                    else:
                        delta = value
                    p.fillRect(QRectF(x(i)-width/2,min(sy(value),sy(0)),width,abs(value)*scale),QColor(tone(delta)))
            unit = min(130,(w-cursor)/max(1,len(self.sub)))
            for title,color,seq in self.sub:
                text(cursor,bottom+15,unit,title+" "+compact(seq[reading],3),color)
                cursor += unit
                series(seq,color,sy)
                if self.study == "ratioBS":
                    p.setPen(QPen(QColor(color),4))
                    for i in range(start,end):
                        if number(seq[i]):
                            p.drawPoint(QPointF(x(i),sy(seq[i])))
        if cursor_index is not None:
            line(x(current),top,x(current),sub_bottom,"#7390ba",True)
            line(left,cursor_y,right,cursor_y,"#7390ba",True)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor("#ffffff"),1.5))
            p.setBrush(QColor("#65758b" if self.axis else BLUE))
            p.drawEllipse(QPointF(x(current),cursor_y),3,3)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#e8f1ff"))
            p.drawRoundedRect(tag,2,2)
            p.drawRoundedRect(price_tag,2,2)
            p.setPen(QColor("#1756ad"))
            p.drawText(tag,CENTER,tag_text)
            p.drawText(price_tag,CENTER,price_text)
        self._trade_marks(p,fills,left,right,top,bottom,y)
        if self.axis:
            self._beacon(p,QPointF(x(end-1),y(self.bars[end-1]["close"])))


def label(role="", text=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setProperty("role", role)
    widget.setMinimumWidth(0)
    return widget


def button(title, callback, role=""):
    widget = QPushButton(title)
    widget.setProperty("role", role)
    widget.setCursor(Qt.PointingHandCursor)
    widget.clicked.connect(lambda _=False: callback())
    return widget


def card():
    frame = QFrame()
    frame.setObjectName("card")
    box = QVBoxLayout(frame)
    box.setContentsMargins(14, 11, 14, 11)
    box.setSpacing(6)
    return frame, box


def tabs(parent, layout, entries, callback):
    group = QButtonGroup(parent)
    buttons = {}
    for key, title in entries.items():
        item = button(title, lambda k=key: callback(k))
        item.setCheckable(True)
        item.setStyleSheet("padding: 4px 8px; min-width:0; font-size:13px;")
        item.setChecked(not buttons)
        group.addButton(item)
        layout.addWidget(item)
        buttons[key] = item
    return buttons


def live_detail(result, q, period):
    """Reconcile a price with full history, without inventing minute volume or trades."""
    from intraday import beijing_chart, chart, display_candles
    out = dict(result, quote=q, asks=q.get("asks", []), bids=q.get("bids", []))
    bars = result.get("bars") or []
    if (q.get("snapshot") or q.get("simulated") or q.get("expired")
            or result.get("snapshot") or result.get("simulated") or "快照" in (result.get("source") or "")):
        return out
    if period in ("day", "week", "month"):
        rows = display_candles(bars, q, period)
        if rows is not bars:
            out.update(bars=rows, asof=rows[-1]["time"])
        return out
    # Ask the exchange-clock code for the point and its position. Use only one
    # moving quote at the right edge, even if many quotes arrive within a minute.
    points, axis = chart(q, [], active_day=True)
    points, axis = beijing_chart(q, points, axis)
    if not points or not axis or not points[-1].get("quoteOnly"):
        return out
    point = points[-1]
    if bars and (point["time"] < bars[-1]["time"] or
                 (point["time"][:16] == bars[-1]["time"] and point["time"].endswith(":00"))):
        return out
    cut = len(bars) - int(bool(bars and bars[-1].get("quoteOnly")))
    if period == "time":
        old = result.get("timeAxis") or {}
        if old.get("date") == axis.get("date") and bars:
            offsets = old.get("offsets") or []
            if (len(offsets) != len(bars) or old.get("minutes") != axis.get("minutes")
                    or (cut and axis["offsets"][-1] <= offsets[cut-1])):
                return out
            axis = dict(axis, offsets=[*offsets[:cut], axis["offsets"][-1]])
        elif old.get("date") and old["date"] < axis["date"]:
            cut = 0
        elif bars or (old.get("date") or "") > axis["date"]:
            return out
        out["timeAxis"] = axis
    elif not bars or (bars[-1].get("tradeDay") or bars[-1]["time"][:10]) != axis["date"]:
        return out
    if not cut:
        out["source"] = q.get("source")
    elif q.get("source"):
        source = (result.get("source") or "").split(" · 最新点来自")[0]
        out["source"] = source if source == q["source"] else source+" · 最新点来自"+q["source"]
    out.update(bars=[*bars[:cut],point], asof=point["time"])
    return out


class DetailPage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.expiry = QuoteExpiry(self, self.set_quote)
        self.host = host
        self.trade_owner = host.session
        self.symbol = ""
        self.period, self.mode = "time", "depth"
        self.sequence = 0
        self.pending = False
        self.data = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(15,8,15,9)
        outer.setSpacing(9)
        header = QHBoxLayout()
        header.addWidget(button("‹  返回", host.back))
        self.title = label("title", "证券详情")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title.setAlignment(CENTER)
        header.addWidget(self.title,1)
        header.addWidget(button("刷新",self.refresh))
        outer.addLayout(header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page = QWidget()
        self.scroll.setWidget(page)
        body = QVBoxLayout(page)
        body.setContentsMargins(0,0,0,0)
        body.setSpacing(10)
        outer.addWidget(self.scroll,1)

        summary, top = card()
        header = QHBoxLayout()
        self.candle_title = label()
        self.candle_title.setStyleSheet("color:#145ac7;font-size:13px;font-weight:600;"
                                        "background:#edf4ff;padding:4px 9px;border-radius:5px;")
        self.candle_title.hide()
        header.addWidget(self.candle_title)
        self.session = label("muted")
        self.session.setWordWrap(True)
        header.addWidget(self.session,1)
        header.addWidget(button("异动解读", lambda: self.change_mode("moves"), "soft"))
        top.addLayout(header)
        row = QHBoxLayout()
        self.price = label("value")
        self.delta = label()
        values = QVBoxLayout()
        values.addWidget(self.price)
        values.addWidget(self.delta)
        row.addLayout(values,2)
        grid = QGridLayout()
        self.stats = []
        for i in range(9):
            title, value = label("muted"),label()
            value.setAlignment(RIGHT)
            grid.addWidget(title,i//3,i%3*2)
            grid.addWidget(value,i//3,i%3*2+1)
            grid.setColumnStretch(i%3*2+1,1)
            self.stats.append((title,value))
        grid.setHorizontalSpacing(15)
        grid.setVerticalSpacing(3)
        row.addLayout(grid,8)
        top.addLayout(row)
        self.feed = label("muted")
        self.feed.setStyleSheet("font-size:12px")
        self.feed.setWordWrap(True)
        top.addWidget(self.feed)
        body.addWidget(summary)

        panels = QHBoxLayout()
        panels.setSpacing(10)
        left, layout = card()
        controls = QHBoxLayout()
        controls.setSpacing(4)
        self.periods = tabs(self,controls,PERIODS,self.change_period)
        controls.addStretch()
        self.chart = PriceChart()
        self.chart.inspectionChanged.connect(self.render_summary)
        self.zoom_controls = []
        for title, factor in (("−",1.4),("+",.7),("最新",0)):
            b = button(title,lambda f=factor:self.chart.zoom(f))
            b.setStyleSheet("padding:3px 7px; min-width:0;")
            self.zoom_controls.append(b)
            controls.addWidget(b)
        layout.addLayout(controls)
        self.history = label("muted")
        self.history.setStyleSheet("font-size:12px;")
        self.history.setWordWrap(True)
        layout.addWidget(self.history)
        layout.addWidget(self.chart,1)
        options = QHBoxLayout()
        options.addWidget(label("muted","副图指标"))
        select = QComboBox()
        select.addItems(INDICATORS)
        select.currentTextChanged.connect(self.chart.choose)
        options.addWidget(select)
        self.trade_button = button("我的成交",self.chart.show_trades,"soft")
        self.trade_button.setStyleSheet("padding:4px 8px; min-width:0; font-size:13px;")
        self.trade_button.hide()
        options.addWidget(self.trade_button)
        options.addStretch()
        self.hint = hint = label("muted")
        hint.setStyleSheet("font-size:12px;")
        options.addWidget(hint)
        self.chart_controls()
        layout.addLayout(options)
        panels.addWidget(left,7)
        side, box = card()
        bar = QHBoxLayout()
        bar.setSpacing(3)
        self.modes = tabs(self,bar,{"depth":"五档","ticks":"明细","large":"大单","moves":"解读"},self.change_mode)
        box.addLayout(bar)
        self.side = QTextEdit()
        self.side.setFrameShape(QFrame.NoFrame)
        self.side.setReadOnly(True)
        self.side.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.side.setStyleSheet("background:#ffffff;border:none;font-size:13px;color:#17243b;")
        box.addWidget(self.side)
        panels.addWidget(side,3)
        body.addLayout(panels,1)

        actions = QHBoxLayout()
        self.deals = []
        for title, side, role in (("买入","buy","up"),("卖出","sell","down"),("撤单","cancel",""),("查询","records","")):
            widget = button(title, lambda s=side:self.host.trade(self.symbol,s), role)
            actions.addWidget(widget,2 if role else 1)
            self.deals.append(widget)
        self.watch = button("加自选", self.toggle_watch, "soft")
        actions.addWidget(self.watch,1)
        outer.addLayout(actions)

    def toggle_watch(self):
        self.host.watch(self.symbol)
        self.sync_watch()

    def chart_controls(self):
        fixed = self.period == "time"
        for control in self.zoom_controls:
            control.setVisible(not fixed)
        self.trade_button.setVisible(bool(self.chart.trades))
        if self.chart.trades:
            self.trade_button.setText(f"我的成交 {len(self.chart.trades)}")
            self.hint.setText("红 B 买 · 绿 S 卖 · 点击标记看明细" if not any(
                r.get("aggregate") for r in self.chart.trades) else "B 买 · S 卖 · * 历史汇总")
            return
        self.hint.setText("蓝点为最新报价  ·  移动查看已发布数据" if fixed
                          else "滚轮缩放  ·  左右拖动查看历史" if self.period == "5d"
                          else "悬停看价格  ·  滚轮缩放  ·  拖动平移")

    def sync_watch(self):
        if self.host.session is not self.trade_owner:
            self.trade_owner = self.host.session
            self.data = {}
            self.sequence += 1
            self.pending = False
            self.chart.clear("请选择证券")
            self.chart_controls()
            for dialog in self.chart.findChildren(QDialog):
                dialog.close()
        self.watch.setText("移出自选" if self.symbol in (self.host.session or {}).get("watch",[]) else "＋ 加自选")

    def show_symbol(self, symbol, quote=None):
        self.symbol, self.data = symbol, {}
        self.period = "time"
        self.periods["time"].setChecked(True)
        self.chart.clear("正在读取公开行情…")
        self.chart_controls()
        self.history.clear()
        self.side.clear()
        self.scroll.verticalScrollBar().setValue(0)
        self.set_quote(quote if quote and not quote.get("simulated") else {})
        self.change_mode("moves" if quote and quote.get("market")=="INDEX" else "depth")
        self.auto_mode = True
        self.pending = False
        self.refresh()

    def change_mode(self, mode):
        self.auto_mode = False
        self.mode = mode
        self.modes[mode].setChecked(True)
        self.render_side()
        self.side.verticalScrollBar().setValue(0)
        if mode=="moves":
            self.scroll.ensureWidgetVisible(self.side,0,5)

    def change_period(self, period):
        if self.period == period:
            return
        self.period = period
        self.data = {}
        self.chart.clear("正在读取"+PERIODS[period]+"…")
        self.chart_controls()
        self.history.clear()
        self.pending = False
        self.refresh()

    def quote_targets(self):
        return [self.expiry.quote] if self.symbol and self.expiry.quote else []

    def apply_quotes(self, values):
        q = values.get(self.symbol)
        if not q or prefer_quote(self.expiry.quote, q) is not q:
            return
        self.set_quote(q)
        if not self.data:
            return
        previous = self.data.get("quote") or {}
        changed = any(previous.get(k) != q.get(k) for k in ("price", "asof", "livePeriods", "snapshot"))
        if changed:
            self.data = live_detail(self.data, q, self.period)
            self._load_chart(self.data, q)
        else:
            self.data = dict(self.data, quote=q, asks=q.get("asks", []), bids=q.get("bids", []))
        if self.mode == "depth":
            self.render_side()

    def _load_chart(self, result, q):
        self.chart.load(result,self.period)
        self.chart_controls()
        stamp = self.chart.bars[-1]["time"] if self.chart.bars else None
        chart_price = ""
        axis = self.chart.axis or {}
        local_stamp = quote_stamp(q)
        if (stamp and local_stamp and self.period == "time"
                and q.get("stale") and stamp > local_stamp):
            chart_price = "最新分时价 " + fmt(self.chart.bars[-1]["close"],self.digits) + "（仅展示）"
        span = ""
        if axis.get("cryptoDate"):
            span = f"北京时间 {axis['cryptoDate']} 07:00 至次日 06:00"
        elif axis.get("start") and axis.get("end"):
            span = f"北京时间 {axis['start']} 至 {axis['end'][5:]}"
            if axis.get("segments") and axis["minutes"] < 1440:
                span += " · 提前收市"
        elif axis.get("date"):
            span = f"交易日 {axis['date']}"
        self.history.setText(" · ".join(str(x) for x in (span,source_name(result.get("source"), self.zone) if stamp else None,
                             PERIODS[self.period]+("截至 " if self.chart.intra else "截至交易日 ")+stamp if stamp else None,
                             self.zone if self.chart.intra and not span.startswith("北京时间") else None,chart_price) if x))

    def refresh(self):
        self.sync_watch()
        if self.pending or not self.symbol:
            return
        self.sequence += 1
        seq = self.sequence
        self.pending = True
        previous_quote = self.expiry.quote

        def failure(message):
            if seq != self.sequence:
                return
            self.pending = False
            if self.expiry.quote and self.expiry.quote is previous_quote:
                self.set_quote(dict(self.expiry.quote, stale=True, delayedMatch=False))
            self.history.setText("行情更新失败 · "+str(message))
            if not self.chart.bars:
                self.chart.clear("暂无可用的公开行情，点击刷新重试")
            else:
                zone = (self.chart.axis or {}).get("zone", "")
                self.history.setText(self.history.text()+" · 保留至 "+zone+" "+self.chart.bars[-1]["time"])

        def loaded(result):
            if seq != self.sequence:
                return
            self.pending = False
            q = result.get("quote") or {}
            if q.get("symbol") != self.symbol or q.get("simulated"):
                return failure("无有效报价")
            latest = prefer_quote(self.expiry.quote, q)
            if latest is not q and latest.get("refreshMs"):
                q = latest
                result = live_detail(result, q, self.period)
            if self.period == "time" and self.chart.bars:
                incoming = result.get("bars") or []
                previous = self.chart.axis or {}
                current = result.get("timeAxis") or {}
                old_date = previous.get("cryptoDate") or previous.get("date", "")
                new_date = current.get("cryptoDate") or current.get("date", "")
                if new_date <= old_date and (not incoming or incoming[-1]["time"] < self.chart.bars[-1]["time"]):
                    if "trades" in result:
                        self.data = dict(self.data,trades=result["trades"])
                        self.chart.set_trades(result["trades"])
                        self.chart_controls()
                    return failure("未获得更新的分时记录")
            self.data = result
            self.set_quote(q)
            self._load_chart(result, q)
            if q.get("market") == "INDEX" or (self.auto_mode and not (result.get("asks") or result.get("bids")) and result.get("moves")):
                self.mode = "moves"
                self.modes["moves"].setChecked(True)
            self.auto_mode = False
            self.render_side()

        self.host.request("/api/detail", {"symbol":self.symbol,"period":self.period},
                          loaded,on_error=failure,key="native-detail")

    def set_quote(self,q):
        self.expiry.observe(q)
        market = q.get("market","")
        self.title.setText("  ·  ".join(str(s) for s in (q.get("name"),q.get("code") or self.symbol,NAMES.get(market)) if s))
        self.digits = precision(q)
        session = quote_session(q)
        self.zone = quote_zone(q) or "市场当地时间"
        reason = session.get("reason")
        next_open = session.get("nextOpen")
        self.session.setText("   ·   ".join(str(s) for s in (session.get("label") or "交易时段待核验",
            reason if reason!=session.get("label") else "", "下次开盘 "+next_open+" "+self.zone if next_open else "") if s))
        stale = q.get("snapshot") or q.get("stale")
        local = quote_stamp(q)
        quote_time = self.zone + " " + local if local else ""
        self.feed.setText("  ·  ".join(str(x) for x in (
            source_name(q.get("source"),self.zone), quote_time,
            q.get("lagLabel"),
            manual_match_note(q) if market!="INDEX" else "等待更新" if stale else "",
            "行权价 "+str(q["strike"]) if q.get("strike") else "", "到期 "+q["expiry"] if q.get("expiry") else "") if x))
        for i,widget in enumerate(self.deals):
            widget.setVisible(market!="INDEX")
            widget.setEnabled(bool(q.get("price")) if i<2 else bool(market))
        for key,b in self.modes.items():
            b.setVisible(key=="moves" or market!="INDEX")
        self.render_summary()

    def render_summary(self):
        # Hover is presentation only. Keep the latest quote, expiry timer and orders independent.
        q = self.expiry.quote
        market = q.get("market","")
        index = self.chart.candle_index
        digits = self.digits if index is None else self.chart.digits
        self.candle_title.setVisible(index is not None)
        if index is not None:
            q = candle_values(self.chart.bars, index)
            kind = "最新价" if q.get("forming") else "收盘价"
            self.candle_title.setText(f'{PERIODS[self.chart.period]}  ·  {q["time"]}  ·  {kind}')
        currency = "USD" if market.startswith("US") else "HKD" if market=="HK" else "CNY" if market.startswith("CN") else ""
        self.price.setText(fmt(q.get("price"),digits)+" "+currency)
        self.delta.setText(fmt(q.get("change"),digits,True)+"    "+percent(q.get("pct"),True))
        for widget in (self.price,self.delta):
            widget.setStyleSheet("color:"+tone(q.get("change"))+";font-weight:650;"+("font-size:24px;" if widget==self.price else ""))
        derivative = market.endswith(("OPT","FUT"))
        special = derivative or market=="INDEX"
        fields = [
            ("最高","high"), ("昨收","prev") if special else ("实时净值","nav"), ("成交量","volume"),
            ("最低","low"), ("合约乘数","multiplier") if derivative else ("振幅","spread") if special else ("溢价","premium"),
            ("成交额","amount"), ("今开","open"), ("量比","ratio"),
            ("振幅","spread") if derivative else ("规模","cap")]
        if index is not None:
            fields = [("最高","high"), ("前收","prev"), ("成交量","volume"),
                      ("最低","low"), ("振幅","spread"), ("成交额","amount"),
                      ("开盘","open"), ("涨跌额","change"), ("涨跌幅","pct")]
        for (key, field),(title,value) in zip(fields,self.stats):
            v = q.get(field)
            title.setText(key)
            if field == "spread" and q.get("prev") and q.get("high") and q.get("low"):
                val = fmt((q["high"]-q["low"])/q["prev"]*100)+"%"
            elif field in ("volume","amount","cap"):
                val = compact(v)
            elif field == "multiplier":
                val = multiplier_text(q)
            elif field=="premium" and number(v):
                val = fmt(v)+"%"
            elif field == "pct":
                val = percent(v,True)
            elif field == "change":
                val = fmt(v,digits,True)
            else:
                val = fmt(v,4 if field=="nav" else digits if field!="ratio" else 2)
            value.setText(val)
            c = tone(v-q["prev"]) if field in ("high","low","open") and number(v) and q.get("prev") else INK
            if field in ("change","pct"):
                c = tone(v)
            value.setStyleSheet(f"color:{c};font-weight:600;")

    def render_side(self):
        data, mode = self.data, self.mode
        q = data.get("quote") or {}
        muted = lambda text:f'<p style="color:{MUTED};font-size:12px">{esc(text)}</p>'
        if mode=="moves":
            report = data.get("moves") or {}
            html = "<h3>"+esc(report.get("title") or "暂无异动解读")+"</h3>"
            html += muted((report.get("zone") or self.zone)+" "+(report.get("asof") or quote_stamp(q)))
            for item in report.get("items",[]):
                color = {"up":RED,"down":GREEN}.get(item.get("tone"),BLUE)
                html += f'<p><b style="color:{color}">{esc(item.get("label"))}</b>　{esc(item.get("time"))}<br>{esc(item.get("text"))}</p>'
            html += muted(report.get("rules"))
        else:
            rows = []
            def entry(name,p,vol,side=""):
                color = tone(p-q["prev"]) if q.get("prev") else INK
                direction = {"buy":"买","sell":"卖"}.get(side,"")
                side_color = RED if side=="buy" else GREEN if side=="sell" else INK
                return (f'<tr><td width="28%">{esc(name)}</td><td align="right" width="34%"><b style="color:{color}">{fmt(p,self.digits)}</b></td>'
                        f'<td width="38%" align="right" style="color:{side_color}">{compact(vol)} {direction}</td></tr>')
            if mode=="depth":
                for side,key in (("卖","asks"),("买","bids")):
                    levels = list(enumerate((data.get(key) or [])[:5],1))
                    if side=="卖":
                        levels.reverse()
                    for i,(p,v) in levels:
                        rows.append(entry(side+"一二三四五"[i-1],p,v))
                    if side=="卖" and (levels or data.get("bids")):
                        rows.append(f'<tr bgcolor="#edf3ff"><td colspan="3" align="center"><b>最新价　{fmt(q.get("price"), self.digits)}</b></td></tr>')
                note = self.zone+" "+quote_stamp(q)
                head = ("档位","委托价","委托量")
                blank = "暂无公开五档报价"
            else:
                ticks = data.get("ticks") or []
                day = None
                for tick in ticks:
                    if mode=="large" and tick["price"]*tick["volume"]<200000:
                        continue
                    stamp = str(tick.get("time",""))
                    if len(stamp) >= 16 and stamp[:10] != day:
                        day = stamp[:10]
                        rows.append(f'<tr bgcolor="#edf3ff"><td colspan="3">{esc(day)}</td></tr>')
                    rows.append(entry(stamp.split(" ")[-1],tick["price"],tick["volume"],tick.get("side")))
                note = self.zone + ("" if day else " "+quote_stamp(q)[:10]) + (" · 价 × 量 ≥ 20 万" if mode=="large" else "")
                head = ("时间","成交价","成交量")
                blank = "暂无符合条件的大单" if ticks else "暂无公开逐笔成交"
            header = f'<tr><td>{head[0]}</td><td align="right">{head[1]}</td><td align="right">{head[2]}</td></tr>'
            html = (muted(note)+f'<table width="100%" cellpadding="4" cellspacing="0">{header}'+''.join(rows)+'</table>') if rows else muted(blank)
        y = self.side.verticalScrollBar().value()
        self.side.setHtml(html)
        self.side.verticalScrollBar().setValue(y)

