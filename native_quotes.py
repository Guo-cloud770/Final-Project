"""Market explorer and watchlist, shared with the global ticker search."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QComboBox,QVBoxLayout,QHeaderView
from native_ui import (label,button,table,card,row,color,put,MAIN,MUTED,prefer_quote,
                       quote_stamp,quote_session,quote_zone,source_name)


def short(n):
    if n is None:return "—"
    if abs(n)>=1e8:return f"{n/1e8:.2f}亿"
    if abs(n)>=1e4:return f"{n/1e4:.2f}万"
    return f"{n:,}"


class QuotesPage(QWidget):
    def __init__(self,host):
        super().__init__()
        self.host=host
        self.rows=[]
        self.query=""
        self.browse=False
        self.pending=False
        self.sort_by=None
        self.desc=True
        lay=QVBoxLayout(self)
        lay.setContentsMargins(18,15,18,14)
        lay.setSpacing(13)
        top=row()
        self.title=label("自选行情","title")
        top.addWidget(self.title)
        self.count=label("","muted")
        top.addWidget(self.count)
        top.addStretch()
        self.market=QComboBox()
        self.market.addItem("全部市场","")
        for code,conf in host.session["config"].items():self.market.addItem(conf["name"],code)
        self.market.addItem("全球指数","INDEX")
        self.market.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.market)
        self.mode=button("浏览市场",self.toggle,"soft")
        top.addWidget(self.mode)
        lay.addLayout(top)
        panel,box=card(margin=12)
        self.grid=table(["名称 / 代码","市场","最新价","涨跌幅","涨跌额","成交量","成交额","报价时间","自选"],56)
        header=self.grid.horizontalHeader()
        header.setMinimumSectionSize(74)
        for index,width in [(0,174),(7,154),(8,76)]:
            header.setSectionResizeMode(index,QHeaderView.ResizeMode.Fixed)
            self.grid.setColumnWidth(index,width)
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self.sort)
        self.grid.cellClicked.connect(self.pick)
        self.grid.cellActivated.connect(self.pick)
        box.addWidget(self.grid)
        self.hint=label("","muted")
        box.addWidget(self.hint)
        lay.addWidget(panel,1)

    def toggle(self):
        self.host.search.clear()
        self.query=""
        self.browse=not self.browse
        self.refresh()

    def search(self,q):
        self.query=q.strip()
        self.browse=bool(self.query)
        self.market.blockSignals(True)
        self.market.setCurrentIndex(0)
        self.market.blockSignals(False)
        self.refresh()

    def reset_session(self):
        self.browse=False
        self.query=""
        self.grid.setRowCount(0)
        self.rows=[]
        self.pending=False
        self.market.blockSignals(True)
        self.market.setCurrentIndex(0)
        self.market.blockSignals(False)

    def quote_targets(self):
        return self.rows

    def apply_quotes(self, values):
        changed = set()
        for i, row in enumerate(self.rows):
            symbol = row["symbol"]
            incoming = values.get(symbol)
            if incoming and prefer_quote(row, incoming) is incoming:
                self.rows[i] = incoming
                changed.add(symbol)
        if changed:
            self.render(changed)

    def refresh(self):
        m=self.market.currentData()
        self.title.setText("搜索结果" if self.query else "市场行情" if self.browse else "自选行情")
        self.mode.setText("返回自选" if self.browse else "浏览市场")
        self.count.setText("更新中…")
        self.pending=True
        watches=list(self.host.session["watch"])
        def done(data):
            self.pending=False
            previous={q["symbol"]:q for q in self.rows if q.get("refreshMs")}
            if self.browse:self.rows=data
            else:
                self.rows=[data.get(s) or dict(name="暂无报价",symbol=s,code=s) for s in watches]
                if m:self.rows=[q for q in self.rows if q.get("market")==m]
            self.rows=[prefer_quote(previous.get(q["symbol"]), q) for q in self.rows]
            self.render()
        def error(msg):
            self.pending=False
            self.count.setText(msg)
        path,query=("/api/search",{"q":self.query,"market":m}) if self.browse else ("/api/quotes",{"symbols":",".join(watches)})
        self.host.request(path,query,done,key="quotes-global",on_error=error)

    def sort(self,index):
        if index==8:return
        self.desc=not self.desc if self.sort_by==index else True
        self.sort_by=index
        header=self.grid.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(index,Qt.SortOrder.DescendingOrder if self.desc else Qt.SortOrder.AscendingOrder)
        self.render()

    def render(self, changed=None):
        if self.sort_by is not None:
            changed=None
            key=["name","market","price","pct","change","volume","amount","asof"][self.sort_by]
            if key == "asof":
                self.rows.sort(key=quote_stamp,reverse=self.desc)
            else:
                self.rows.sort(key=lambda x:(x.get(key) is not None,x.get(key)),reverse=self.desc)
        self.count.setText(f"{len(self.rows)} 只")
        self.grid.setRowCount(len(self.rows))
        self.hint.setText(("单击查看详情   ·   点击表头排序   ·   美股及美国合约按北京时间显示，其他市场按当地时间显示   ·   快照不参与撮合" if self.rows else
            "未找到匹配结果，请尝试其他代码或名称" if self.browse else "暂无自选股。点击「浏览市场」或搜索证券后点星标添加。"))
        for r,q in enumerate(self.rows):
            sym=q["symbol"]
            if changed and sym not in changed:continue
            pct=q.get("pct")
            ink=color(pct)
            def fmt(key,pattern):
                v=q.get(key)
                return format(v,pattern) if v is not None else "—"
            group=q.get("market")
            market=self.host.session['config'].get(group,{}).get("name","指数" if group=="INDEX" else "—")
            put(self.grid,r,0,f"{q.get('name') or sym}\n{q.get('code',sym)}",bold=True,left=True)
            put(self.grid,r,1,market,MUTED)
            put(self.grid,r,2,fmt("price",",.3f" if group in ("HK","CNOPT","USOPT") else ",.2f"),ink,True)
            put(self.grid,r,3,fmt("pct","+.2f")+"%" if pct is not None else "—",ink,True)
            put(self.grid,r,4,fmt("change","+.3f" if group in ("HK","CNOPT","USOPT") else "+.2f"),ink)
            put(self.grid,r,5,short(q.get("volume")))
            put(self.grid,r,6,short(q.get("amount")))
            sess=quote_session(q)
            zone=quote_zone(q)
            latest=q.get("lagLabel") or ("快照" if q.get("snapshot") else "待更新" if q.get("stale") else "已更新")
            item=put(self.grid,r,7,(quote_stamp(q) or "—")+"\n"+sess.get("label","")+"  "+latest,MUTED)
            font=item.font()
            font.setPixelSize(12)
            item.setFont(font)
            item.setToolTip("  ".join(filter(None,(zone,source_name(q.get("source"),zone),q.get("lagLabel"),sess.get("reason")))))
            watched=sym in self.host.session["watch"]
            item=put(self.grid,r,8,"★" if watched else "☆","#ed9a14" if watched else MUTED)
            font=item.font()
            font.setPixelSize(22)
            item.setFont(font)
            item.setToolTip("移出自选" if watched else "加入自选")

    def pick(self,r,c):
        if not 0<=r<len(self.rows):return
        q=self.rows[r]
        if c==8:self.host.watch(q["symbol"])
        else:self.host.open_symbol(q["symbol"],q)

