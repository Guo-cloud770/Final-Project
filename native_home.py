"""Native Qt market overview with independent updates for visible index prices."""
from math import isfinite, sqrt

from PySide6.QtCore import Qt, QRectF, QPointF, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QLinearGradient
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)
from shiboken6 import isValid

from native_ui import prefer_quote, put, quote_session, quote_stamp, quote_zone, source_name, table


INK, MUTED, BLUE = "#17243b", "#65758b", "#1664e8"
UP, DOWN, FLAT = "#df394d", "#009b73", "#8e9daf"
MARKETS = {"CN":"A 股", "HK":"港股", "US":"美股"}
CURRENCY = {"CN":"元","HK":"港元","US":"美元"}
CENTER = Qt.AlignCenter
LEFT = Qt.AlignLeft | Qt.AlignVCenter
RIGHT = Qt.AlignRight | Qt.AlignVCenter


def valid(n):
    return type(n) in (int,float) and isfinite(n)


def tone(n):
    return (UP if n>0 else DOWN) if valid(n) and n else MUTED


def price(n):
    if not valid(n):
        return "—"
    digits = 4 if 0 < n < 1 else 3 if abs(round(n,2)-n)>.00001 else 2
    return f"{n:,.{digits}f}"


def pct(n):
    return f"{n:+.2f}%" if valid(n) else "—"


def money(n):
    if not valid(n):
        return "—"
    return f"{n/1e8:,.2f} 亿" if abs(n)>=1e8 else f"{n/1e4:,.1f} 万" if abs(n)>=1e4 else f"{n:,.0f}"


def change(diff,unit):
    if not valid(diff):
        return ""
    if not diff:
        return "持平"
    size = f"{abs(diff)/1e8:,.2f}" if abs(diff)>=1e6 else "不足 0.01"
    return ("放量 " if diff>0 else "缩量 ")+size+" "+unit


def box(layout, margins=0, gap=8):
    layout.setContentsMargins(*((margins,)*4 if isinstance(margins,int) else margins))
    layout.setSpacing(gap)
    return layout


def row(parent, gap=8):
    line = box(QHBoxLayout(),gap=gap)
    parent.addLayout(line)
    return line


def label(text,color=INK,size=14,bold=False,wrap=False):
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setText(str(text))
    w.setWordWrap(wrap)
    w.setStyleSheet(f"color:{color};font-size:{size}px;font-weight:{600 if bold else 400};"
                    "border:none;background:transparent;padding:0;")
    return w


def button(text,action,link=False):
    w=QPushButton(text)
    w.setCursor(Qt.PointingHandCursor)
    w.clicked.connect(lambda _: action())
    if link:
        w.setStyleSheet("QPushButton{border:0;padding:2px;background:transparent;color:#1664e8;"
                        "font-size:13px;min-height:16px;} QPushButton:hover{text-decoration:underline;}")
    return w


def tabs(layout,options,selected,action):
    holder=QFrame()
    holder.setStyleSheet("QFrame{background:#e8eef7;border:none;border-radius:7px;}")
    strip=box(QHBoxLayout(holder),3,2)
    group=QButtonGroup(holder)
    for key,text in options.items():
        b=button(text,lambda k=key: action(k))
        b.setCheckable(True)
        b.setStyleSheet("QPushButton{border:0;background:transparent;color:#526783;border-radius:5px;"
                        "font-size:13px;font-weight:600;min-height:24px;padding:1px 12px;}"
                        "QPushButton:hover{background:#f7faff;}"
                        "QPushButton:checked{background:#fff;color:#1664e8;}")
        group.addButton(b)
        b.setChecked(selected==key)
        strip.addWidget(b)
    layout.addWidget(holder)
    return holder


def panel(title="",color=BLUE):
    card=QFrame()
    card.setObjectName("card")
    body=box(QVBoxLayout(card),(17,13,17,14),8)
    head=row(body)
    if title:
        accent=QFrame()
        accent.setFixedSize(4,16)
        accent.setStyleSheet(f"background:{color};border:0;border-radius:2px;")
        head.addWidget(accent)
        head.addWidget(label(title,INK,16,True))
        head.addStretch()
    return card,body,head


def text(p,rect,content,color,size,bold=False,alignment=LEFT):
    f=QFont(p.font())
    f.setPixelSize(size)
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    p.setFont(f)
    p.setPen(QColor(color))
    value=p.fontMetrics().elidedText(str(content),Qt.ElideRight,int(rect[2]))
    p.drawText(QRectF(*rect),alignment,value)


class _Quote(QAbstractButton):
    """Keep every whole row keyboard accessible, including the miniature chart."""
    def __init__(self,q,host,kind="index",number=None):
        super().__init__()
        self.q,self.kind,self.number=q,kind,number
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.setFixedHeight({"index":118,"global":60,"rank":45}[kind])
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.clicked.connect(lambda:host.open_symbol(self.q["symbol"],self.q))
        self.set_quote(q)

    def set_quote(self,q):
        self.q=q
        self.setAccessibleName(f'{q["name"]} {price(q["price"])} {pct(q["pct"])}')
        zone = quote_zone(q)
        stamp = quote_stamp(q)
        source = source_name(q.get("source"), zone)
        self.setToolTip(f'{q["name"]}   {q.get("code","")}\n{source} · {zone} {stamp}')
        self.update()

    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w,h=self.width(),self.height()
        q=self.q
        color=tone(q["pct"])
        hot=self.underMouse() or self.hasFocus()
        large=self.kind=="index"
        p.setBrush(QColor("#f7faff" if hot else "#ffffff"))
        p.setPen(QPen(QColor("#b5d0ff" if hot else "#e2e9f2"),1) if large else Qt.NoPen)
        p.drawRoundedRect(QRectF(.5,.5,w-1,h-1),11 if large else 6,11 if large else 6)
        if large:
            text(p,(16,10,w*.47,25),q["name"],INK,16,True)
            text(p,(w*.5,10,w*.5-16,25),quote_stamp(q)[5:16]+"   ›",MUTED,12,False,RIGHT)
            text(p,(15,39,151,38),price(q["price"]),color,25,True)
            diff=f'{q["change"]:+.2f}' if valid(q.get("change")) else "—"
            text(p,(16,79,158,26),diff+"   "+pct(q["pct"]),color,14,True)
            self.spark(p,color,171,w-188)
        elif self.kind=="global":
            text(p,(6,4,w*.38,26),q["name"],INK,14,True)
            text(p,(w*.38,4,w*.32,26),price(q["price"]),color,14,True,RIGHT)
            text(p,(w*.71,4,w*.29-7,26),pct(q["pct"]),color,14,True,RIGHT)
            s=quote_session(q)
            status=s.get("label","")
            if s.get("state")=="holiday":
                status=s.get("reason","")+"休市"
            text(p,(6,29,w-12,23),"  ·  ".join(filter(None,[status,quote_stamp(q)])),MUTED,12)
        else:
            text(p,(3,0,25,h),f"{self.number:02}",color if self.number<=3 else MUTED,13,True)
            text(p,(34,1,w*.38-37,23),q["name"],INK,14,True)
            text(p,(34,22,w*.38-37,19),q.get("code",""),MUTED,11)
            for j,(val,x,b) in enumerate(((price(q["price"]),.58,color),(pct(q["pct"]),.78,color),
                                           (money(q.get("amount")),1,INK))):
                text(p,((x-.2)*w,0,.2*w-5,h),val,b,14,j==1,RIGHT)
        p.end()

    def spark(self,p,color,x,width):
        values=self.q.get("spark") or []
        positions=self.q.get("sparkPositions")
        timed=(isinstance(positions,(list,tuple)) and len(positions)==len(values)
               and all(valid(t) and 0<=t<=1 and (i==0 or t>=positions[i-1])
                       for i,t in enumerate(positions)))
        points=[(i,v) for i,v in enumerate(values) if valid(v)]
        if not points:
            for label_,key,y in (("高","high",46),("低","low",72)):
                text(p,(x,y,width,24),label_+"  "+price(self.q.get(key)),MUTED,12,False,RIGHT)
            return
        xs=[x+width*(positions[i] if timed else j/max(1,len(points)-1))
            for j,(i,_) in enumerate(points)]
        lo,hi=min(v for _,v in points),max(v for _,v in points)
        def y(v):
            return 72 if hi==lo else 98-50*(v-lo)/(hi-lo)
        path=QPainterPath(QPointF(xs[0],y(points[0][1])))
        for i,(_,v) in enumerate(points[1:],1):
            path.lineTo(xs[i],y(v))
        fill=QPainterPath(path)
        fill.lineTo(xs[-1],105)
        fill.lineTo(xs[0],105)
        fill.closeSubpath()
        grad=QLinearGradient(x,45,x,105)
        c=QColor(color)
        c.setAlpha(62)
        grad.setColorAt(0,c)
        c.setAlpha(1)
        grad.setColorAt(1,c)
        p.fillPath(fill,grad)
        previous=self.q.get("prev")
        if valid(previous) and lo<=previous<=hi:
            p.setPen(QPen(QColor("#bdc9d9"),1,Qt.DashLine))
            p.drawLine(QPointF(x,y(previous)),QPointF(x+width,y(previous)))
        p.setPen(QPen(QColor(color),1.6,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        p.drawPath(path)
        glow=QColor(BLUE)
        glow.setAlpha(48)
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(path.currentPosition(),7,7)
        p.setPen(QPen(QColor("#ffffff"),1.4))
        p.setBrush(QColor(BLUE))
        p.drawEllipse(path.currentPosition(),3.6,3.6)


class _Breadth(QWidget):
    def __init__(self,d):
        super().__init__()
        self.d=d
        self.setFixedHeight(136)
        self.setToolTip("横轴为涨跌幅区间（%），柱顶为股票数量")

    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w=self.width()
        nums=[self.d[k] for k in ("up","flat","down")]
        x=0
        for i,(name,n,c) in enumerate(zip(("上涨","平盘","下跌"),nums,(UP,FLAT,DOWN))):
            text(p,(w*i/3,0,w/3,22),f"{name}  {n:,}",c,14,True,(LEFT,CENTER,RIGHT)[i])
            width=n*w/(sum(nums) or 1)
            p.fillRect(QRectF(x,29,max(0,width-1),7),QColor(c))
            x+=width
        bins=self.d.get("distribution") or []
        peak=max([1]+bins)
        step=w/11
        names=("≤-9","-9~-7","-7~-5","-5~-3","-3~0","平","0~3","3~5","5~7","7~9","≥9")
        for i,n in enumerate(bins[:11]):
            c=tone(i-5)
            height=max(2,50*n/peak) if n else 0
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c))
            p.drawRoundedRect(QRectF(step*(i+.18),111-height,step*.64,height),2,2)
            text(p,(i*step,91-height,step,18),n,c,12,True,CENTER)
            text(p,(i*step,113,step,20),names[i],MUTED,11,False,CENTER)
        p.end()


def _status(s):
    name=s.get("label","交易日历")
    if s.get("state")=="holiday":
        name=s.get("reason","")+" · "+name
    if s.get("state")=="open":
        extra="收盘 "+s["close"][5:16] if s.get("close") else ""
    else:
        extra="下次开盘 "+s["nextOpen"][5:16] if s.get("nextOpen") else ""
    return "    ".join(filter(None,(name,extra)))


def _sector_time(d):
    if d.get("sectorAsOf"):
        stamp=d.get("sectorBeijingAsOf",d["sectorAsOf"])
        return stamp+" · "+quote_zone(d) if stamp else "数据时刻未提供"
    if d.get("sectorFetchedAt"):
        return d["sectorFetchedAt"]+" 采集 · 北京时间"
    return "数据时刻未提供"


def _waiting(d):
    return d.get("liveStatus") in ("loading","retry")


def _comparison(d):
    c=d.get("comparison") or {}
    # The server can verify index turnover before the breadth scan finishes.
    date=c.get("date") if _waiting(d) else d["asof"][:10]
    return c if date and c.get("date")==date and c.get("prevDate","")<date else {}


def _board_stamp(report, *, members=False):
    stamp=report.get("fetchedAt")
    source="同花顺公开页首屏 · 部分数据" if members else "同花顺 · 当日资金流向"
    if report.get("snapshot"):source+=" · 快照"
    return source+(" · 北京时间采集于 "+stamp if stamp else "")+" · 未提供行情发布时间"


def _net(value):
    return ("+" if valid(value) and value>0 else "")+money(value)


def _flow_ranks(rows,sign):
    valid_rows=(r for r in rows if valid(r.get("flow")) and sign*r["flow"]>0)
    return sorted(valid_rows,key=lambda r:-sign*r["flow"])[:3]


class _ConceptDialog(QDialog):
    """The list and drill-down share one dialog. Returning cancels the pending view."""
    headers=["板块名称","类型 / 代码","当日净额","流入额","流出额","涨跌幅","领涨股"]

    def __init__(self,home,report):
        super().__init__(home)
        self.host,self.report=home.host,report
        self.setWindowTitle("板块行情")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(860, min(620,max(480,home.window().height()-80)))
        self.sequence=0
        self.scope="全部"
        self.order=1
        self.industries=set(report.get("industries") or [])
        reports={"行业":report.get("industryReport") or {},"概念":report}
        self.stamps={kind:_board_stamp(data) for kind,data in reports.items()}
        ranked={r["id"]:r for data in reports.values() for r in data.get("rows") or []}
        self.names=report.get("names") or {}
        self.boards=list(ranked.values())+[dict(id=k,name=v) for k,v in self.names.items() if k not in ranked]
        body=box(QVBoxLayout(self),18,10)
        top=row(body)
        self.back=button("‹  全部板块",self.directory)
        top.addWidget(self.back)
        self.title=label("板块行情",INK,18,True)
        top.addWidget(self.title,1)
        n=sum(r["id"] in self.industries for r in self.boards)
        self.scopes=tabs(top,{"全部":"全部","行业":f"行业 {n}","概念":f"概念 {len(self.boards)-n}"},
                         self.scope,self.set_scope)
        self.search=QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索板块名称或代码")
        self.search.setMinimumWidth(310)
        self.search.textChanged.connect(self.filter)
        top.addWidget(self.search)
        self.stamp=label("",MUTED,12,wrap=True)
        body.addWidget(self.stamp)
        metrics=row(body)
        self.metrics=[label("",INK,14,True) for _ in range(5)]
        for w in self.metrics:metrics.addWidget(w)
        hints=row(body)
        self.orders=tabs(hints,{1:"净流入优先",-1:"净流出优先"},self.order,self.set_order)
        self.note=label("",MUTED,13,wrap=True)
        hints.addWidget(self.note,1)
        self.grid=table(self.headers,38)
        self.grid.setCursor(Qt.PointingHandCursor)
        self.grid.cellClicked.connect(self.choose)
        self.grid.cellActivated.connect(self.choose)
        body.addWidget(self.grid,1)
        body.addWidget(button("关闭",self.close),0,Qt.AlignRight)

    def directory(self):
        self.sequence+=1
        self.code=None
        self.back.hide()
        self.title.setText("板块行情")
        self.scopes.show()
        self.orders.show()
        for w in self.metrics:w.hide()
        self.search.show()
        self.grid.show()
        self.grid.setColumnCount(len(self.headers))
        self.grid.setHorizontalHeaderLabels(self.headers)
        self.set_scope(self.scope)
        self.search.setFocus()

    def set_scope(self,scope):
        self.scope=scope
        self.stamp.setText("\n".join(kind+"榜 · "+stamp for kind,stamp in self.stamps.items()
                                      if scope in ("全部",kind)))
        self.filter()

    def kind(self,r):
        return "行业" if r["id"] in self.industries else "概念"

    def set_order(self,order):
        self.order=order
        self.filter()

    def filter(self):
        needle=self.search.text().strip().casefold()
        self.rows=[r for r in self.boards if self.scope in ("全部",self.kind(r))
                   and (needle in r["name"].casefold() or needle in r["id"])]
        self.rows.sort(key=lambda r:-self.order*r["flow"] if valid(r.get("flow")) else float("inf"))
        self.note.setText(f"共 {len(self.rows)} 个板块  ·  金额按人民币计  ·  点击查看成分股，未公布数据以 — 表示。"
                          if self.rows else "未找到匹配的板块，请尝试其他名称或代码。")
        self.grid.setUpdatesEnabled(False)
        self.grid.setRowCount(len(self.rows))
        for i,r in enumerate(self.rows):
            put(self.grid,i,0,r["name"],BLUE,True,True)
            put(self.grid,i,1,self.kind(r)+"  "+r["id"],MUTED)
            put(self.grid,i,2,_net(r.get("flow")),tone(r.get("flow")),True)
            put(self.grid,i,3,money(r.get("inflow")))
            put(self.grid,i,4,money(r.get("outflow")))
            put(self.grid,i,5,pct(r.get("pct")),tone(r.get("pct")))
            put(self.grid,i,6,r.get("leader") or "—")
        self.grid.scrollToTop()
        self.grid.setUpdatesEnabled(True)

    def choose(self,index,column):
        if not 0<=index<len(self.rows):return
        row=self.rows[index]
        if not self.code:
            self.detail(row["id"])
        elif row.get("symbol"):
            self.accept()
            self.host.open_symbol(row["symbol"])
        else:
            self.note.setText("该证券暂未收录，无法打开个股行情。")

    def detail(self,code):
        self.code=code
        self.sequence+=1
        seq=self.sequence
        self.rows=[]
        self.back.show()
        self.scopes.hide()
        self.orders.hide()
        self.search.hide()
        self.title.setText(self.names.get(code,code))
        self.note.setText("正在读取板块数据…")
        self.stamp.clear()
        self.grid.hide()
        for w in self.metrics:w.hide()

        def active():
            return isValid(self) and self.isVisible() and seq==self.sequence

        def failed(message):
            if active():self.note.setText(message)

        def loaded(d):
            if not active() or d.get("id")!=code:return
            self.title.setText(f'{d["name"]}  ·  {d["kind"]}  {d["index"]}')
            # The THS quote page can publish a different money-flow series.
            # Keep the same daily net amount the user selected in the ranking.
            selected=next((r for r in self.boards if r["id"]==code),{})
            net=selected.get("flow")
            self.stamp.setText(self.stamps[d["kind"]]+"\n"+_board_stamp(d,members=True))
            metrics=[("板块涨幅",pct(d.get("pct")),tone(d.get("pct"))),
                     ("当日资金榜净额",_net(net),tone(net)),
                     ("成交额",money(d.get("amount")),INK),
                     ("上涨家数",d.get("up"),UP),("下跌家数",d.get("down"),DOWN)]
            for widget,(name,value,color) in zip(self.metrics,metrics):
                widget.setText(name+"\n"+(str(value) if value is not None else "—"))
                widget.setStyleSheet(f"font-weight:600;color:{color};padding:5px;")
                widget.show()
            self.rows=d["members"]
            self.note.setText(f"首屏成分股 {len(self.rows)} 只  ·  点击查看独立行情，板块快照不参与撮合。")
            self.grid.setRowCount(0)
            self.grid.setColumnCount(4)
            self.grid.setHorizontalHeaderLabels(["成分股","证券代码","价格（元）","涨跌幅"])
            self.grid.setRowCount(len(self.rows))
            for i,r in enumerate(self.rows):
                put(self.grid,i,0,r["name"],BLUE if r.get("symbol") else MUTED,True,True)
                put(self.grid,i,1,r["code"],MUTED)
                put(self.grid,i,2,price(r.get("price")),tone(r.get("pct")))
                put(self.grid,i,3,pct(r.get("pct")),tone(r.get("pct")))
            self.grid.scrollToTop()
            self.grid.show()
        self.host.request("/api/concept",{"id":code},loaded,on_error=failed)


class HomePage(QWidget):
    def __init__(self,host):
        super().__init__()
        self.host=host
        self.market="CN"
        self.mode="flow"
        self.board_mode="概念"
        self.data=None
        self._request_key=None
        root=box(QVBoxLayout(self),(18,8,18,0),7)
        header=row(root,14)
        header.addWidget(label("市场总览",INK,22,True))
        tabs(header,MARKETS,self.market,self._switch)
        header.addStretch()
        info=box(QVBoxLayout(),gap=0)
        self.calendar=button("交易日历  ›",self._calendar,True)
        info.addWidget(self.calendar,0,Qt.AlignRight)
        self.stamp=label("正在加载行情…",MUTED,12)
        info.addWidget(self.stamp,0,Qt.AlignRight)
        header.addLayout(info)
        self.scroll=QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{border:0;background:transparent}")
        self.scroll.viewport().setObjectName("homeViewport")
        self.scroll.viewport().setStyleSheet("QWidget#homeViewport{background:transparent;}")
        root.addWidget(self.scroll)
        self._message("正在获取公开行情…")

    def _message(self,msg,retry=False):
        body=QWidget()
        layout=box(QVBoxLayout(body))
        layout.addStretch()
        layout.addWidget(label(msg,MUTED),0,CENTER)
        if retry:
            layout.addWidget(button("重新加载",self.refresh),0,CENTER)
        layout.addStretch()
        self.scroll.setWidget(body)

    def _switch(self,market):
        if self.market==market:
            return
        self.market=market
        self.mode="flow" if market=="CN" else "pct"
        self.data=None
        self.calendar.setText("交易日历  ›")
        self.stamp.setText("正在加载行情…")
        self._message("正在切换市场…")
        self.refresh()

    def quote_targets(self):
        if not self.data:
            return []
        visible={card.q["symbol"] for card in self.index_cards if not card.visibleRegion().isEmpty()}
        return [q for q in self.data["globalIndices"] if q["symbol"] in visible]

    @staticmethod
    def _merge_indices(data, values):
        for field in ("globalIndices","indices"):
            for i, previous in enumerate(data[field]):
                incoming=values.get(previous["symbol"])
                if incoming and prefer_quote(previous, incoming) is incoming:
                    q=dict(incoming)
                    if (previous.get("asof") or "")[:10] == (q.get("asof") or "")[:10]:
                        for key in ("spark","sparkPositions"):
                            if key in previous:q[key]=previous[key]
                    data[field][i]=q

    def apply_quotes(self, values):
        if self.data:
            self._merge_indices(self.data,values)
            for card,q in zip(self.index_cards,self.data["indices"]+self.data["globalIndices"]):
                if card.q is not q:card.set_quote(q)

    def awaiting_summary(self):
        return self.data is None or _waiting(self.data)

    def refresh(self):
        market=self.market
        key=(market,self.host.session.get("sessionId"))
        if self._request_key==key:
            return
        self._request_key=key
        def failed(msg):
            if self._request_key is not key:
                return
            self._request_key=None
            if self.awaiting_summary():
                self.stamp.setText("行情暂未更新，将自动重试")
                if not self.data:self._message(msg,True)
            else:
                self.stamp.setText("刷新失败，保留行情 · "+quote_stamp(self.data)+" · "+quote_zone(self.data))
        def done(d):
            if self._request_key is not key:
                return
            self._request_key=None
            if d.get("market")!=market:
                return
            if self.data:
                self._merge_indices(d,{q["symbol"]:q for q in self.data["globalIndices"]
                                       if q.get("refreshMs")})
            self.data=d
            self._render()
        self.host.request("/api/overview",{"market":market},done,key="home-overview",on_error=failed)

    def _render(self):
        d=self.data
        s=quote_session(d)
        # The lastSession value is a trading date, even when Beijing is a day ahead.
        waiting=_waiting(d)
        old=not waiting and s.get("lastSession") and d["asof"][:10]<s["lastSession"]
        self.calendar.setText(_status(s)+"    ›")
        self.calendar.setToolTip("查看交易日历")
        if waiting:
            self.stamp.setText("行情暂未更新，将自动重试" if d["liveStatus"]=="retry" else "正在联网获取行情…")
        else:
            self.stamp.setText(("较早快照  " if old else "样本最晚报价  ")+quote_stamp(d)+"  ·  "+s["zone"]+"  ·  "+d["source"])
        warn=old or d.get("liveStatus")=="retry"
        self.stamp.setStyleSheet(f"color:{'#ad670e' if warn else MUTED};font-size:12px;")
        before=self.scroll.verticalScrollBar().value()
        area=QWidget()
        area.setObjectName("overviewBody")
        area.setStyleSheet("#overviewBody{background:transparent;}")
        stack=box(QVBoxLayout(area),(0,3,5,16),13)
        indices=row(stack,12)
        self.index_cards=[]
        for q in d["indices"]:
            widget=_Quote(q,self.host)
            self.index_cards.append(widget)
            indices.addWidget(widget,1)
        charts=row(stack,12)
        charts.addWidget(self._distribution(d),1)
        if d.get("sectors") or not waiting:
            charts.addWidget(self._sectors(d),1)
        if self.market=="CN" and d.get("concepts"):
            stack.addWidget(self._concepts(d["concepts"]))
        if not waiting and d.get("moves"):
            stack.addWidget(self._moves(d))
        if not waiting:
            rankings=row(stack,12)
            for side in ("gainers","losers"):
                rankings.addWidget(self._ranking(d,side),1)
        if d["globalIndices"]:
            card,body,head=panel("全球指数")
            head.addWidget(label("美股指数按北京时间显示，其他指数按当地时间显示",MUTED,12))
            grid=box(QGridLayout(),gap=5)
            for i,q in enumerate(d["globalIndices"]):
                widget=_Quote(q,self.host,"global")
                self.index_cards.append(widget)
                grid.addWidget(widget,i//3,i%3)
            body.addLayout(grid)
            stack.addWidget(card)
        stack.addWidget(label("金额按当地货币计 · 样本分批更新，公开行情可能延迟",MUTED,12),0,CENTER)
        stack.addStretch()
        previous=self.scroll.takeWidget()
        self.scroll.setWidget(area)
        if previous:
            previous.deleteLater()
        self.scroll.verticalScrollBar().setValue(before)
        QTimer.singleShot(0,area,lambda:self.scroll.verticalScrollBar().setValue(before))

    def _distribution(self,d):
        c=_comparison(d)
        waiting=_waiting(d)
        card,body,head=panel("市场统计" if waiting else "涨跌分布")
        if waiting:
            body.addWidget(label(d.get("liveMessage") or "正在汇总涨跌分布和排行…",MUTED,14,wrap=True),1,CENTER)
            if not c:return card
        else:
            total=d["up"]+d["flat"]+d["down"]
            head.addWidget(label(f'{"沪深京" if self.market=="CN" else "成交"}样本  ·  {total:,} 只',MUTED,12))
            body.addWidget(_Breadth(d))
        info=row(body)
        scope="沪深两市" if self.market=="CN" else f'{c.get("sampleCount",0):,} 只共同样本'
        if c:
            scope+="  ·  "+("交易日 " if self.market=="US" else "")
            scope+=f'{c["date"][5:]} 较 {c["prevDate"][5:]}  '
            scope+=(c.get("beijingAsOf") or c["asof"])[11:16]+" 同期" if c.get("intraday") else "收盘"
        else:
            scope=MARKETS[self.market]+" 成交样本  ·  "+quote_stamp(d)[5:16]
        info.addWidget(label(scope,MUTED,12))
        info.addStretch()
        info.addWidget(button("计算明细  ›",lambda:self._turnover(d),True))
        metrics=row(body,10)
        unit="亿"+CURRENCY[self.market]
        for name,key,u in (("成交额","amount",unit),("成交量","volume","亿股")):
            col=box(QVBoxLayout(),gap=4)
            v=(c or d).get(key)
            val=f"{v/1e8:,.2f} {u}" if valid(v) else "—"
            col.addWidget(label(name+"   "+val,INK,14,True))
            diff=c.get(key+"Delta")
            sub=change(diff,u)+"   "+pct(c[key+"Pct"]) if valid(diff) else "暂无同期对比"
            col.addWidget(label(sub,tone(diff),13))
            metrics.addLayout(col,1)
        return card

    def _sectors(self,d):
        card,body,head=panel("板块热力图")
        tabs(head,{"pct":"涨跌幅","flow":"资金流向"},self.mode,self._mode)
        report=d.get("concepts") or {}
        names=report.get("names") or {}
        by_name={names[key].strip():key for key in report.get("industries") or [] if key in names}
        def open_sector(item=None):
            code=by_name.get(item["name"].strip()) if item else None
            if code or (not item and names):
                self._show_boards(report,code)
            else:
                self._all_sectors(d,item)
        mode=self.mode
        rows=sorted((s for s in d.get("sectors") or [] if valid(s.get(mode))),key=lambda s:-s[mode])
        rows=rows if len(rows)<=9 else rows[:5]+rows[-4:]
        if rows:
            grid=box(QGridLayout(),gap=4)
            limit=max(.001,max(abs(s[mode]) for s in rows))
            for i,s in enumerate(rows):
                v=s[mode]
                alpha=.62+.38*sqrt(abs(v)/limit)
                fill=QColor(tone(v))
                bg="rgb("+",".join(str(round(c*alpha+(1-alpha)*250)) for c in fill.getRgb()[:3])+")"
                value=pct(v) if mode=="pct" else ("+" if v>0 else "")+money(v)
                b=button(s["name"]+"\n"+value,lambda item=s:open_sector(item))
                b.setToolTip(s["name"]+"  "+value)
                b.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
                b.setStyleSheet(f"QPushButton{{background:{bg};color:white;font-size:13px;font-weight:600;"
                                "min-height:46px;border-radius:6px;padding:1px;border:none;}"
                                "QPushButton:hover{border:2px solid white;}")
                grid.addWidget(b,i//3,i%3)
            body.addLayout(grid,1)
        else:
            body.addWidget(label("暂无可核验的板块资金流" if mode=="flow" else "暂无板块行情",MUTED),1,CENTER)
        footer=row(body)
        footer.addWidget(label((d.get("sectorSource") or "板块行情")+"\n"+_sector_time(d),MUTED,11))
        footer.addStretch()
        footer.addWidget(button("全部板块  ›",open_sector,True))
        return card

    def _mode(self,key):
        self.mode=key
        self._render()

    def _show_boards(self,report,code=None):
        dialog=_ConceptDialog(self,report)
        dialog.open()
        if code:dialog.detail(code)
        else:dialog.directory()

    def _board_mode(self,key):
        self.board_mode=key
        self._render()

    def _concepts(self,report):
        card,body,head=panel("板块资金榜")
        tabs(head,{"行业":"行业","概念":"概念"},self.board_mode,self._board_mode)
        head.addWidget(button("全部板块 / 搜索  ›",lambda:self._show_boards(report),True))
        sample=report if self.board_mode=="概念" else report.get("industryReport") or {}
        board_rows=sample.get("rows") or []
        grid=box(QGridLayout(),gap=7)
        for col,(title,sign,color) in enumerate((("当日净流入",1,UP),("当日净流出",-1,DOWN))):
            grid.setColumnStretch(col,1)
            grid.addWidget(label(title,color,14,True),0,col)
            leaders=_flow_ranks(board_rows,sign)
            if not leaders:
                grid.addWidget(label("公开样本暂无符合条件的板块",MUTED,13),1,col)
            for i,r in enumerate(leaders,1):
                b=button("",lambda key=r["id"]:self._show_boards(report,key))
                b.setFixedHeight(42)
                b.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
                b.setStyleSheet("QPushButton{border:1px solid #e7edf5;background:#f8fafd;border-radius:8px;}"
                                "QPushButton:hover{border-color:#b5d0ff;background:#eff6ff;}")
                layout=box(QHBoxLayout(b),(12,5,12,5),10)
                values=[(f"{i:02}",color,12),(r["name"],INK,14),
                        (pct(r.get("pct")),tone(r.get("pct")),13),(_net(r["flow"]),color,14)]
                b.setToolTip("   ".join(item[0] for item in values))
                b.setAccessibleName(b.toolTip())
                for j,(text,ink,size) in enumerate(values):
                    value=label(text,ink,size,j!=2)
                    value.setAlignment(RIGHT if j>=2 else LEFT)
                    value.setAttribute(Qt.WA_TransparentForMouseEvents)
                    if j==1:value.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
                    if j==3:value.setMinimumWidth(100)
                    layout.addWidget(value,int(j==1))
                grid.addWidget(b,i,col)
        body.addLayout(grid)
        body.addWidget(label("按资金净额排名 · "+_board_stamp(sample),MUTED,12,wrap=True))
        return card

    def _moves(self,d):
        moves=d["moves"]
        card,body,head=panel("大盘异动解读")
        head.addWidget(label((moves.get("zone") or quote_zone(d))+" "+moves["asof"],MUTED,12))
        head.addWidget(button("全部解读  ›",lambda:self._move_details(d),True))
        body.addWidget(label(moves["title"],INK,15,True))
        line=row(body,16)
        for item in moves["items"][:2]:
            color={"up":UP,"down":DOWN}.get(item["tone"],BLUE)
            line.addWidget(label(item["label"],color,13,True))
            line.addWidget(label(item["text"],INK,13,wrap=True),1)
        return card

    def _ranking(self,d,side):
        rise=side=="gainers"
        name="涨幅榜" if rise else "跌幅榜"
        card,body,head=panel(name,UP if rise else DOWN)
        rows=d[side]
        if len(rows)>5:
            head.addWidget(button("更多  ›",lambda:self._list(name,rows),True))
        top=row(body,0)
        for i,(txt,width) in enumerate((("名称 / 代码",38),("最新价",20),("涨跌幅",20),("成交额",22))):
            w=label(txt,MUTED,12)
            w.setAlignment(RIGHT if i else LEFT)
            top.addWidget(w,width)
        for i,q in enumerate(rows[:5],1):
            body.addWidget(_Quote(q,self.host,"rank",i))
        if not rows:
            body.addWidget(label("暂无排行",MUTED),1,CENTER)
        return card

    def _popup(self,title,body,width=690):
        dialog=QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setModal(True)
        outer=box(QVBoxLayout(dialog),18,14)
        outer.addWidget(label(title,INK,18,True))
        sc=QScrollArea()
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidgetResizable(True)
        wrap=QFrame()
        wrap.setObjectName("card")
        body.setContentsMargins(16,14,18,14)
        body.addStretch()
        wrap.setLayout(body)
        sc.setWidget(wrap)
        outer.addWidget(sc)
        outer.addWidget(button("关闭",dialog.close),0,Qt.AlignRight)
        dialog.resize(width,min(630,max(320,self.window().height()-110),body.sizeHint().height()+150))
        dialog.open()
        return dialog

    def _calendar(self):
        market=self.market
        def done(report):
            if self.market!=market:
                return
            body=box(QVBoxLayout(),gap=12)
            s=quote_session(report)
            body.addWidget(label(_status(s),BLUE,15,True))
            body.addWidget(label(s["zone"]+"  "+s["local"],MUTED,13))
            if market=="US":
                body.addWidget(label("按美股交易日列出常规交易时段，开收盘均为北京时间。",MUTED,13))
            for day in report["days"]:
                color=INK if day["state"]=="open" else MUTED
                line=row(body)
                line.addWidget(label(day["date"],color,14,True))
                line.addWidget(label(day["label"]+"  "+day["reason"],color,13))
                line.addStretch()
                line.addWidget(label(day.get("beijingHours",day.get("hours")) or "—",color,13))
            self._popup(MARKETS[market]+"交易日历",body,620)
        self.host.request("/api/calendar",{"market":market},done,key="home-calendar",on_error=self.host.notice)

    def _turnover(self,d):
        body=box(QVBoxLayout(),gap=11)
        c=_comparison(d)
        unit="亿"+CURRENCY[d["market"]]
        if c:
            body.addWidget(label(c["scope"],BLUE,15,True))
            stamps = " / ".join(filter(None,(c.get("beijingPrevAsOf"),c.get("beijingAsOf",c["asof"]))))
            body.addWidget(label(c["source"]+" · "+quote_zone(d)+" "+(stamps or "—"),MUTED,13,wrap=True))
            for key,name,units in (("amount","成交额",unit),("volume","成交量","亿股")):
                body.addWidget(label(name+"（"+units+"）",INK,15,True))
                prev="prev"+key.capitalize()
                for part in [None]+c["parts"]+[c]:
                    line=row(body)
                    fields=["交易日" if d["market"]=="US" else "市场",c["prevDate"],c["date"],"变化","增减幅"]
                    if part:
                        fields=[part.get("name","合计"),f'{part[prev]/1e8:,.2f}',f'{part[key]/1e8:,.2f}',
                                f'{part[key+"Delta"]/1e8:+,.2f}',pct(part[key+"Pct"])]
                    for i,field in enumerate(fields):
                        color=MUTED if not part else tone(part[key+"Delta"]) if i>=3 else INK
                        w=label(field,color,13,part is c)
                        w.setAlignment(RIGHT if i else LEFT)
                        line.addWidget(w,1)
        else:
            body.addWidget(label("缺少相同范围的同期记录，暂不计算放量或缩量。",MUTED))
        if not _waiting(d):
            body.addWidget(label("当日有成交的股票样本",INK,15,True))
            if valid(d.get("amount")) and valid(d.get("volume")):
                body.addWidget(label(f'成交额 {d["amount"]/1e8:,.2f} {unit}　成交量 {d["volume"]/1e8:,.2f} 亿股'))
            body.addWidget(label(d["volumeSource"]+" · "+quote_stamp(d)+" · "+quote_zone(d),MUTED,13,wrap=True))
        self._popup("成交统计明细",body)

    def _move_details(self,d):
        m=d["moves"]
        body=box(QVBoxLayout(),gap=12)
        body.addWidget(label(m["title"],INK,16,True,True))
        body.addWidget(label(d["source"]+" · "+m["asof"]+" · "+(m.get("zone") or quote_zone(d)),MUTED,13))
        for item in m["items"]:
            color={"up":UP,"down":DOWN}.get(item["tone"],BLUE)
            body.addWidget(label(item["label"]+"   "+item["time"],color,14,True))
            body.addWidget(label(item["text"],wrap=True))
        body.addWidget(label(m["rules"],MUTED,13,wrap=True))
        self._popup("大盘异动解读",body)

    def _all_sectors(self,d,selected=None):
        body=box(QVBoxLayout(),gap=12)
        body.addWidget(label(d["sectorSource"]+"  ·  "+_sector_time(d),MUTED,13))
        caption=row(body)
        for title,width in (("板块",2),("涨跌幅",2),("资金净流入",1)):
            caption.addWidget(label(title,MUTED,13),width)
        items=sorted(d["sectors"],key=lambda s:s[self.mode] if valid(s.get(self.mode)) else float("-inf"),reverse=True)
        if selected:
            items.remove(selected)
            items.insert(0,selected)
        for item in items:
            line=row(body)
            line.addWidget(label(item["name"],BLUE if item is selected else INK,14,True),2)
            line.addWidget(label(pct(item["pct"]),tone(item["pct"])),2)
            line.addWidget(label(money(item.get("flow")),tone(item.get("flow"))),1)
        self._popup("板块行情",body,630)

    def _list(self,title,items):
        body=box(QVBoxLayout(),gap=4)
        for i,q in enumerate(items,1):
            b=_Quote(q,self.host,"rank",i)
            body.addWidget(b)
        dialog=self._popup(MARKETS[self.market]+title,body)
        for b in dialog.findChildren(_Quote):
            b.clicked.connect(dialog.close)

