"""Native widget desktop client. All user actions run against local Python objects."""
from pathlib import Path
from datetime import datetime, timezone, timedelta
import os
import sys
import threading
import time
import traceback
from PySide6.QtCore import (Qt, QTimer, QThreadPool, QRunnable, QObject, Signal, Slot,
                            QSize, QPointF, QRectF, QLockFile)
from PySide6.QtGui import (QPixmap,QPainter,QIcon,QColor,QPen,QShortcut,QKeySequence,
                           QFontDatabase,QPainterPath,QPolygonF)
from PySide6.QtWidgets import (QApplication,QMainWindow,QStackedWidget,QFrame,QWidget,QHBoxLayout,
            QVBoxLayout,QLineEdit,QMessageBox,QPushButton,QButtonGroup,QDialog,QStyleFactory)
import app
import auth
from native_backend import DesktopSession
from native_ui import label,button,row,MAIN,MUTED,STYLE
from native_quotes import QuotesPage
from native_account import AccountPage
from native_detail import DetailPage
from native_trade import TradePage
from native_home import HomePage


def icon(name):
    result=QIcon()
    for checked,ink in [(False,MUTED),(True,MAIN)]:
        pic=QPixmap(48,48)
        pic.fill(Qt.GlobalColor.transparent)
        p=QPainter(pic)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(2,2)
        pen=QPen(QColor(ink),1.85)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        def line(*points):
            p.drawPolyline(QPolygonF([QPointF(x,y) for x,y in points]))
        if name=="home":
            line((2,11),(12,2.7),(22,11))
            line((4.8,9),(4.8,21),(10,21),(10,15),(14,15),(14,21),(19.2,21),(19.2,9))
        elif name=="list":
            line((3,4),(3,20),(21,20))
            line((6,14),(11,9),(14,12),(21,5))
            line((16,5),(21,5),(21,10))
        elif name=="trade":
            line((3,8),(21,8),(16,3))
            line((21,16),(3,16),(8,21))
        elif name=="user":
            p.drawEllipse(QPointF(12,7),4.2,4.2)
            p.drawArc(QRectF(4,14,16,14),0,180*16)
        elif name=="search":
            p.drawEllipse(QPointF(10,10),6.6,6.6)
            line((15,15),(21,21))
        elif name=="refresh":
            p.drawArc(QRectF(4,4,16,16),15*16,289*16)
            line((20,3),(20,10),(13,10))
        p.end()
        state=QIcon.State.On if checked else QIcon.State.Off
        for mode in (QIcon.Mode.Normal,QIcon.Mode.Active):
            result.addPixmap(pic,mode,state)
    return result


class Events(QObject):
    complete=Signal(int,object,object)
    demo=Signal(str,str)


class Work(QRunnable):
    def __init__(self,backend,events,number,args):
        super().__init__()
        self.backend,self.events,self.number,self.args=backend,events,number,args

    def run(self):
        error=None
        result=None
        try:
            result=self.backend.execute(*self.args)
        except app.LoginRequired:
            error="会话已过期，请重新打开客户端"
        except ValueError as exc:
            error=str(exc)[:130] if str(exc)[:1] and "\u4e00"<=str(exc)[0]<="\u9fff" else "输入或行情数据有误"
        except Exception:
            if not getattr(sys,"frozen",False):traceback.print_exc()
            error="暂时无法读取数据，请稍后刷新"
        self.events.complete.emit(self.number,result,error)


class QuotePoller:
    """Only the current page contributes symbols. A slow feed cannot queue more work."""
    def __init__(self, host):
        self.host = host
        self.deadlines = {}
        self.busy = set()

    def poll(self, page, now):
        targets = page.quote_targets()
        rates = {q["symbol"]: q["refreshMs"] for q in targets
                 if q.get("symbol") and q.get("refreshMs") in (1000, 2000)}
        self.deadlines = {s: due for s, due in self.deadlines.items() if s in rates}
        for interval in (1000, 2000):
            symbols = [s for s, ms in rates.items() if ms == interval and s not in self.busy
                       and now + .1 >= self.deadlines.get(s, 0)]
            if symbols:
                self.deadlines.update(dict.fromkeys(symbols, now + interval / 1000))
                self._request(page, symbols)

    def _request(self, page, symbols):
        self.busy.update(symbols)

        def finish(values):
            self.busy.difference_update(symbols)
            if self.host.pages.currentWidget() is page:
                current = {q.get("symbol") for q in page.quote_targets()}
                quotes = {s: values[s] for s in symbols if s in current and values.get(s)
                          and values[s].get("symbol") == s and not values[s].get("simulated")}
                if quotes:
                    page.apply_quotes(quotes)

        self.host.request("/api/quotes", {"symbols": ",".join(symbols), "fast": "1"},
                          finish, on_error=lambda _: finish({}))


class Window(QMainWindow):
    def __init__(self,backend):
        super().__init__()
        self.backend=backend
        self.session=backend.profile
        self.setWindowTitle("潮汐模拟盘")
        self.setMinimumSize(960,670)
        size=QApplication.primaryScreen().availableGeometry()
        self.resize(min(1390,round(size.width()*.93)),min(960,round(size.height()*.93)))
        self.events=Events(self)
        self.events.complete.connect(self.finish,Qt.ConnectionType.QueuedConnection)
        self.events.demo.connect(self.demo_sms,Qt.ConnectionType.QueuedConnection)
        self.pool=QThreadPool(self)
        self.pool.setMaxThreadCount(7)
        self.serial=0
        self.pending={}
        self.last={}
        self.watching=set()
        self.closing=False
        self.previous=0
        root=QWidget()
        root.setObjectName("background")
        self.setCentralWidget(root)
        box=QVBoxLayout(root)
        box.setContentsMargins(0,0,0,0)
        box.setSpacing(0)
        bar=QWidget()
        bar.setObjectName("bar")
        top=QHBoxLayout(bar)
        top.setContentsMargins(21,10,21,10)
        top.setSpacing(12)
        logo=label("")
        logo.setPixmap(QApplication.windowIcon().pixmap(36,36))
        top.addWidget(logo)
        top.addWidget(label("潮汐模拟盘","title"))
        tag=label("  模拟交易  ")
        tag.setStyleSheet("font-size:12px; background:#eaf3ff; color:#1764d8; border-radius:5px;padding:4px;")
        top.addWidget(tag)
        top.addStretch()
        self.clock=label("","muted")
        top.addWidget(self.clock)
        self.search=QLineEdit()
        self.search.setPlaceholderText("搜索名称或代码    Ctrl+K")
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(48)
        self.search.setMinimumWidth(230)
        self.search.setMaximumWidth(395)
        self.search.setFixedHeight(37)
        self.search.addAction(icon("search"),QLineEdit.ActionPosition.LeadingPosition)
        self.search.setStyleSheet("QLineEdit {background:#f4f7fb;border-radius:9px;padding-left:8px;}")
        top.addWidget(self.search,2)
        self.reload=button("",self.refresh)
        self.reload.setIcon(icon("refresh"))
        self.reload.setIconSize(QSize(19,19))
        self.reload.setFixedSize(40,36)
        self.reload.setToolTip("刷新当前页面  F5")
        top.addWidget(self.reload)
        self.user=button(self.session["user"]["name"],lambda:self.go(3),"soft")
        self.user.setIcon(icon("user"))
        self.user.setMaximumWidth(145)
        top.addWidget(self.user)
        box.addWidget(bar)
        self.pages=QStackedWidget()
        self.home=HomePage(self)
        self.quotes=QuotesPage(self)
        self.trading=TradePage(self)
        self.account=AccountPage(self)
        self.detail=DetailPage(self)
        for page in [self.home,self.quotes,self.trading,self.account,self.detail]:
            self.pages.addWidget(page)
        box.addWidget(self.pages,1)
        footer=QWidget()
        footer.setObjectName("bottom")
        nav=QHBoxLayout(footer)
        nav.setContentsMargins(18,7,18,7)
        nav.addStretch(1)
        self.group=QButtonGroup(self)
        for i,(name,symbol) in enumerate(zip(["首页","行情","交易","我的"],["home","list","trade","user"])):
            b=button("  "+name,lambda i=i:self.go(i))
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setIcon(icon(symbol))
            b.setIconSize(QSize(22,22))
            b.setMaximumWidth(235)
            b.setFixedHeight(43)
            self.group.addButton(b,i)
            nav.addWidget(b,3)
            QShortcut(QKeySequence(f"Ctrl+{i+1}"),self,activated=lambda i=i:self.go(i))
        nav.addStretch(1)
        box.addWidget(footer)
        self.toast=label("")
        self.toast.setParent(root)
        self.toast.setStyleSheet("color:white;background:#182945;padding:11px 21px;border-radius:9px;")
        self.toast.hide()
        self.hide_timer=QTimer(self,singleShot=True,interval=3200)
        self.hide_timer.timeout.connect(self.toast.hide)
        self.debounce=QTimer(self,singleShot=True,interval=260)
        self.debounce.timeout.connect(self.lookup)
        self.search.textEdited.connect(lambda *_:self.debounce.start())
        self.search.returnPressed.connect(self.lookup)
        for binding,fn in [("Ctrl+K",self.focus_search),("F5",self.refresh),("Escape",self.back),("Alt+Left",self.back)]:
            QShortcut(QKeySequence(binding),self,activated=fn)
        self.live = QuotePoller(self)
        self.tick_timer=QTimer(self,interval=1000)
        self.tick_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.tick_timer.timeout.connect(self.tick)
        self.tick_timer.start()
        self.last_load=time.monotonic()
        self.tick()
        self.go(0)
        if self.session.get("rememberWarning"):
            self.notice(self.session["rememberWarning"])

    @Slot(str,str)
    def demo_sms(self,suffix,code):
        if self.closing:return
        box=QMessageBox(QApplication.activeModalWidget() or self)
        box.setWindowTitle("本机测试短信")
        box.setText(f"虚拟号码尾号 {suffix}    验证码  {code}")
        box.setInformativeText("演示验证码 5 分钟内有效，仅用于本机课堂账户。")
        QTimer.singleShot(60000,box,box.close)
        box.exec()
        box.deleteLater()

    def request(self,path,data,on_success,*,post=False,on_error=None,key=None):
        if self.closing:return
        self.serial+=1
        n=self.serial
        if key:self.last[key]=n
        ident=self.session["sessionId"]
        self.pending[n]=(key,ident,on_success,on_error)
        self.pool.start(Work(self.backend,self.events,n,(path,dict(data or {}),post,self.backend.generation)))

    @Slot(int,object,object)
    def finish(self,n,result,error):
        key,ident,success,fail=self.pending.pop(n)
        if self.closing or ident!=self.session["sessionId"] or (key and self.last.get(key)!=n):return
        if error:(fail or self.notice)(error)
        else:success(result)

    def tick(self):
        self.clock.setText("北京时间  "+datetime.now(timezone(timedelta(hours=8))).strftime("%H:%M:%S"))
        if not self.isActiveWindow() or self.isMinimized() or QApplication.activeModalWidget():return
        now=time.monotonic()
        age=now-self.last_load
        i=self.pages.currentIndex()
        page=self.pages.currentWidget()
        interval=[10,5,5,25,5][i]
        if i==0 and page.awaiting_summary():
            interval=2
        if i in (1,4):
            rows=page.quote_targets()
            if rows and all(q.get("refreshMs")==30000 for q in rows):
                interval=30
        if i!=2 and age>=interval and not (i==1 and self.quotes.pending):
            self.refresh()
        if i!=3 and not (i==1 and self.quotes.pending):
            self.live.poll(page,now)

    def refresh(self):
        self.last_load=time.monotonic()
        self.pages.currentWidget().refresh()

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def lookup(self):
        self.debounce.stop()
        self.pages.setCurrentIndex(1)
        self.group.button(1).setChecked(True)
        self.last_load=time.monotonic()
        self.quotes.search(self.search.text())

    def go(self,index):
        self.debounce.stop()
        self.search.clear()
        self.group.button(index).setChecked(True)
        self.pages.setCurrentIndex(index)
        if index==1:
            self.quotes.search("")
            self.last_load=time.monotonic()
        else:self.refresh()

    def open_symbol(self,symbol,quote=None):
        if not symbol:return
        if self.pages.currentIndex()!=4:self.previous=self.pages.currentIndex()
        self.pages.setCurrentIndex(4)
        self.last_load=time.monotonic()
        self.detail.show_symbol(symbol,quote)

    def back(self):
        if self.pages.currentIndex()==4:
            self.pages.setCurrentIndex(self.previous)
            self.group.button(self.previous).setChecked(True)
            self.refresh()
        elif self.pages.currentIndex()==1 and self.quotes.browse:self.go(1)
        elif self.pages.currentIndex()!=0:self.go(0)

    def trade(self,symbol,side="buy"):
        self.go(2)
        self.trading.select_symbol(symbol,side)

    def watch(self,symbol):
        if not symbol or symbol in self.watching:return
        self.watching.add(symbol)
        add=symbol not in self.session["watch"]
        def done(res):
            self.watching.discard(symbol)
            self.session["watch"]=res["watch"]
            self.detail.sync_watch()
            if self.pages.currentIndex()==1:
                if self.quotes.browse:self.quotes.render()
                else:self.quotes.refresh()
            self.notice("已加入自选" if add else "已移出自选")
        def failed(msg):
            self.watching.discard(symbol)
            self.notice(msg)
        self.request("/api/watch",dict(symbol=symbol,add=add),done,on_error=failed,post=True)

    def notice(self,msg):
        self.toast.setText(str(msg)[:76])
        self.toast.adjustSize()
        self.toast.move(max(0,(self.width()-self.toast.width())//2),self.height()-self.toast.height()-80)
        self.toast.raise_()
        self.toast.show()
        self.hide_timer.start()

    def identity(self,result):
        recovery=result.pop("recovery",None)
        warning=result.get("rememberWarning")
        self.session=result
        self.live=QuotePoller(self)
        self.user.setText(result["user"]["name"])
        self.watching.clear()
        for page in [self.quotes,self.trading,self.account]:page.reset_session()
        self.detail.sync_watch()
        self.go(3)
        if recovery:
            msg=QMessageBox(self)
            msg.setWindowTitle("请保存账户信息")
            msg.setTextFormat(Qt.TextFormat.PlainText)
            msg.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            msg.setText(f"资金账号   {result['user']['account']}\n\n一次性恢复密钥   {recovery}\n\n请单独保存。此密钥只显示一次，重设密码后失效。")
            msg.exec()
            msg.setText("")
            msg.deleteLater()
        if warning:self.notice(warning)
        elif not recovery:self.notice("已切换至"+result["user"]["name"])

    def closeEvent(self,event):
        # Never discard a queued logout or change of the auto-login preference.
        if self.account.updating_login:
            self.account.close_after_update=True
            event.ignore()
            return
        self.closing=True
        self.tick_timer.stop()
        self.debounce.stop()
        self.pool.clear()
        super().closeEvent(event)


def run():
    if os.name=="nt":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TidePaper.Desktop")
    application=QApplication.instance() or QApplication(sys.argv[:1])
    application.setApplicationName("潮汐模拟盘")
    application.setStyle("Fusion")
    application.setWindowIcon(QIcon(str(Path(__file__).parent/"static"/"icon-192.png")))
    application.setStyleSheet(STYLE)
    app.DATA.mkdir(parents=True,exist_ok=True)
    lock=QLockFile(str(app.DATA/"desktop.lock"))
    if not lock.tryLock(0):
        if os.name=="nt":
            hwnd=ctypes.windll.user32.FindWindowW(None,"潮汐模拟盘")
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd,9)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
                return 0
        QMessageBox.information(None,"潮汐模拟盘","客户端正在运行，请切换回已有窗口。")
        return 0
    backend=DesktopSession()
    threading.Thread(target=app.settle,daemon=True,name="trade-settlement").start()
    window=Window(backend)
    auth.DESKTOP_DEMO=window.events.demo.emit
    window.show()
    code=application.exec()
    window.pool.waitForDone()
    auth.DESKTOP_DEMO=None
    backend.close()
    lock.unlock()
    return code

