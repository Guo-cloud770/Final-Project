"""Desktop account, verification and simulated fund management."""
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QDialog,QLineEdit,QCheckBox,QHBoxLayout,
    QMessageBox,QScrollArea,QInputDialog,QFrame,QApplication)
import lb_auth
import quote_providers
from native_ui import button, label, put, color, row, card, table

TITLES={"login":"登录账户","register":"注册资金账户","recover":"找回密码","password":"修改密码","bind":"绑定验证方式"}
MODES={"login":{"password":"资金账号或邮箱","code":"验证码登录"},
       "register":{"email":"Gmail / QQ 邮箱","phone":"手机号码"},
       "recover":{"recovery":"恢复密钥","code":"验证码找回"}}

class AuthDialog(QDialog):
    def __init__(self,host,action):
        super().__init__(host)
        self.host=host
        self.setWindowTitle("潮汐模拟盘 · 本机账户")
        self.setMinimumWidth(455)
        self.layout_box=QVBoxLayout(self)
        self.layout_box.setContentsMargins(16,16,16,16)
        self.layout_box.setSpacing(14)
        self.page=None
        self.remember=None
        self.remember_choice=True
        self.busy=False
        self.build(action)
        self.finished.connect(self.cleanup)

    def cleanup(self):
        self.clear_secrets()
        self.page=None  # Ignore late verification responses after closing.

    def clear_secrets(self):
        for entry in self.fields.values():
            if entry.echoMode()==QLineEdit.EchoMode.Password:
                entry.setText("")  # Also discard the edit history.

    def build(self,action,mode=None):
        if self.busy:return
        if self.page:
            self.clear_secrets()
            if self.remember is not None:
                self.remember_choice=self.remember.isChecked()
                self.remember=None
            self.page.hide()
            self.page.deleteLater()
        self.page,col=card(margin=18)
        col.setSpacing(8)
        self.layout_box.addWidget(self.page)
        choices=MODES.get(action,{})
        if mode is None:
            if action=="bind":
                mode="email" if self.host.session["user"]["phone"] else "phone"
            else:
                mode=next(iter(choices),"password")
        self.action,self.mode=action,mode
        col.addWidget(label(TITLES[action],"title"))
        if choices:
            options=row()
            for k,title in choices.items():
                b=button(title,lambda k=k:self.build(action,k))
                b.setCheckable(True)
                b.setChecked(mode==k)
                options.addWidget(b)
            col.addLayout(options)
        p=self.host.session["providers"]
        self.fields={}
        def field(key,name,hidden=False,limit=100,layout=col):
            entry=QLineEdit()
            entry.setPlaceholderText(name)
            entry.setMaxLength(limit)
            entry.setMinimumHeight(36)
            if hidden:entry.setEchoMode(QLineEdit.EchoMode.Password)
            self.fields[key]=entry
            layout.addWidget(entry)
            return entry
        key="contact" if action in ("register","bind") else "login"
        if action!="password":
            hint={"phone":"手机号","email":"Gmail 或 QQ 邮箱","code":"手机号或邮箱"}.get(mode,"资金账号或邮箱")
            field(key,hint)
        if mode in ("phone","code") or action=="bind" or (action=="register" and p['email']):
            if p['demo'] and mode in ("phone","code"):
                col.addWidget(button("使用本机测试号 00000000001",lambda:self.fields[key].setText("00000000001"),"soft"))
            code_row=row()
            field("code","六位验证码",True,6,code_row)
            self.send=button("获取验证码",lambda:self.send_code(key))
            code_row.addWidget(self.send)
            col.addLayout(code_row)
        if action=="register":field("name","用户名，2 至 18 个字符",False,18)
        if action=="recover" and mode=="recovery":field("recovery","24 位恢复密钥",True,24)
        if action=="password":field("oldPassword","原模拟盘密码",True,128)
        if not (action=="login" and mode=="code"):
            field("password","模拟盘专用密码" if action in ("login","bind") else "设置新密码，至少 8 位",True,128)
        hints=[]
        if action in ("login","register"):
            option=row()
            self.remember=QCheckBox("在这台电脑上记住我")
            self.remember.setChecked(self.remember_choice)
            self.remember.setCursor(Qt.CursorShape.PointingHandCursor)
            option.addWidget(self.remember)
            option.addStretch()
            option.addWidget(label(f"最长 {self.host.session.get('rememberDays',30)} 天自动登录","muted"))
            col.addLayout(option)
            hints.append("使用公共电脑请取消勾选。本机不保存明文密码。")
        if action in ("password","recover"):
            hints.append("重设密码后，本机将关闭自动登录。")
        if "password" in self.fields:hints.append("请使用模拟盘专用密码，切勿输入邮箱原密码。")
        if action=="register":hints.append("注册后可在「我的」逐项选择初始资金。")
        if mode=="email" and action=="register" and not p["email"]:hints.append("未配置邮件服务，邮箱仅用作登录名。")
        if mode in ("phone","code") and not p['phone']:hints.append("未配置真实短信，测试号验证码在本机弹窗显示。")
        info=label("\n".join(hints),"muted")
        info.setWordWrap(True)
        col.addWidget(info)
        self.status=label("")
        self.status.setStyleSheet("color:#c33748;font-size:13px")
        self.status.setWordWrap(True)
        col.addWidget(self.status)
        self.submit=button(TITLES[action],self.apply,"primary")
        self.submit.setDefault(True)
        col.addWidget(self.submit)
        for b in self.page.findChildren(type(self.submit)):
            b.setAutoDefault(False)
        links=row()
        for k in (["register","recover"] if action=="login" else ["login"] if action in ["register","recover"] else []):
            link=button(TITLES[k],lambda k=k:self.build(k),"soft")
            link.setAutoDefault(False)
            links.addWidget(link)
        col.addLayout(links)
        next(iter(self.fields.values())).setFocus()
        self.adjustSize()

    def send_code(self,key):
        contact=self.fields[key].text().strip()
        page=self.page
        self.send.setEnabled(False)
        def finish(msg):
            if page==self.page and self.isVisible():
                self.status.setText(msg)
                self.send.setEnabled(True)
        self.host.request("/api/code",{"contact":contact},lambda _:finish("请查看本机独立弹窗" if contact.startswith("0000000") else "验证码已发送，5 分钟内有效"),post=True,on_error=finish)

    def reject(self):
        if not self.busy:super().reject()

    def apply(self):
        if self.busy:return
        data={k:v.text() for k,v in self.fields.items()}
        if not all(data.values()):
            self.status.setText("请填写全部信息")
            return
        data["mode"]=self.mode
        if self.remember is not None:
            data["remember"]=self.remember.isChecked()
        elif self.action in ("password","recover"):
            data["remember"]=False
        self.clear_secrets()
        self.busy=True
        self.page.setEnabled(False)
        def done(result):
            self.busy=False
            self.accept()
            self.host.identity(result)
        def failed(msg):
            self.busy=False
            self.page.setEnabled(True)
            self.status.setText(msg)
        self.host.request("/api/"+self.action,data,done,post=True,on_error=failed)


class DeleteAccountDialog(QDialog):
    """Require an explicit confirmation for this local account only."""
    def __init__(self,host):
        super().__init__(host)
        self.host=host
        self.account=str(host.session["user"]["account"])
        self.busy=False
        self.setWindowTitle("潮汐模拟盘 · 注销账户")
        self.setFixedWidth(460)
        outer=QVBoxLayout(self)
        outer.setContentsMargins(16,16,16,16)
        panel,col=card(margin=20)
        outer.addWidget(panel)
        col.addWidget(label(f"注销资金账户  {self.account}","heading"))
        warning=label("这会永久删除此电脑上的该模拟账户，包括模拟资金、持仓、订单、自选和登录状态。"
                      "操作无法撤销。其他账户、独立备份和行情授权不受影响。")
        warning.setWordWrap(True)
        col.addWidget(warning)
        self.password=QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setMaxLength(128)
        self.password.setMinimumHeight(36)
        self.password.setPlaceholderText("输入当前模拟盘密码")
        col.addWidget(self.password)
        self.status=label("")
        self.status.setStyleSheet("color:#c33748;font-size:13px")
        self.status.setWordWrap(True)
        col.addWidget(self.status)
        actions=row()
        actions.addStretch()
        self.cancel=button("取消",self.reject)
        self.confirm=button("确认注销",self.submit,"up")
        for b in (self.cancel,self.confirm):
            b.setAutoDefault(False)
            b.setDefault(False)
            actions.addWidget(b)
        col.addLayout(actions)
        self.confirm.setEnabled(False)
        self.password.textChanged.connect(lambda text:self.confirm.setEnabled(bool(text) and not self.busy))
        self.finished.connect(lambda _:self.password.setText(""))
        self.password.setFocus()

    def keyPressEvent(self,event):
        if event.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter):
            event.accept()
            return
        super().keyPressEvent(event)

    def reject(self):
        if not self.busy:super().reject()

    def submit(self):
        if self.busy or not self.password.text():return
        user=self.host.session["user"]
        if user["guest"] or str(user["account"])!=self.account:
            self.reject()
            return
        self.busy=True
        data=dict(password=self.password.text(),account=self.account,confirm=True)
        self.password.setText("")
        self.password.setEnabled(False)
        self.cancel.setEnabled(False)
        self.status.setText("正在验证密码…")
        def failed(message):
            self.busy=False
            self.cancel.setEnabled(True)
            self.password.setEnabled(True)
            self.password.setFocus()
            self.status.setText(message)
        def done(result):
            self.busy=False
            self.accept()
            self.host.identity(result)
            self.host.notice(result.get("rememberWarning") or "本机模拟账户已注销，已切换到体验账户。")
        self.host.request("/api/delete-account",data,done,post=True,on_error=failed)


class LongbridgeCard(QFrame):
    """Display the local, read-only quote authorization independently of login."""
    STATES = {
        "connected": ("已连接", "#04785a", "#e4f8f0"),
        "waiting": ("等待授权", "#155ed1", "#eaf2ff"),
        "error": ("授权异常", "#b53546", "#ffedf0"),
        "offline": ("暂未连接", "#9b5a0a", "#fff3df"),
        "unbound": ("未绑定", "#65758b", "#eff3f8"),
    }

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6)
        actions = row()
        actions.addWidget(label("长桥行情", "heading"))
        self.badge = label("")
        actions.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.message = label("", "muted")
        self.message.setWordWrap(True)
        actions.addWidget(self.message, 1)
        self.authorize = button("绑定长桥", self.start, "primary")
        self.authorize.setToolTip("在系统浏览器完成个人授权，无需在模拟盘输入长桥密码")
        self.unlink = button("解绑", self.confirm_unlink)
        actions.addWidget(self.authorize)
        actions.addWidget(self.unlink)
        layout.addLayout(actions)
        note = label("仅用于读取行情。同一系统用户下自动连接并刷新登录凭证，不会自动购买服务。换设备需重新授权，可同时连接其他行情源。", "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.timer = QTimer(self)
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self.sync)

    def showEvent(self, event):
        super().showEvent(event)
        self.sync()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def sync(self):
        try:
            status = lb_auth.status()
        except Exception:
            status = {"state": "offline", "message": "暂时无法读取本机授权状态，请稍后再试。", "bound": False}
        state = status["state"]
        bound = status["bound"]
        waiting = state == "waiting"
        title, ink, bg = self.STATES.get(state, self.STATES["offline"])
        self.badge.setText(title)
        self.badge.setStyleSheet(f"color:{ink};background:{bg};font-size:12px;border-radius:5px;padding:3px 8px")
        self.message.setText(status["message"])
        self.authorize.setEnabled(not waiting)
        self.authorize.setText("授权中…" if waiting else "重新授权" if bound else "绑定长桥")
        self.unlink.setVisible(bound or waiting)
        self.unlink.setText("取消并解绑" if waiting and bound else "取消等待" if waiting else "解绑")
        if waiting and self.isVisible():
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()

    def start(self):
        try:
            lb_auth.start()
        except Exception:
            self.host.notice("无法启动长桥授权，请检查默认浏览器后重试。")
        self.sync()

    def confirm_unlink(self):
        cancel = self.timer.isActive()
        title = "取消长桥授权" if cancel else "解除长桥绑定"
        text = ("将取消正在等待的授权，并移除本机已保存的长桥授权。" if cancel else "将移除本机的长桥授权。")
        text += "\n当前系统用户的所有潮汐模拟盘版本将停用长桥。其他行情源、模拟资金和持仓不受影响。是否继续？"
        if QMessageBox.question(self, title, text, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            lb_auth.disconnect()
        except Exception:
            self.host.notice("无法移除本机长桥授权，请稍后重试。")
        self.sync()


class PersonalQuotesCard(QFrame):
    """The desktop and local web app share a quote-only OS profile."""
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setObjectName("card")
        box = QVBoxLayout(self)
        box.setContentsMargins(16,12,16,12)
        box.setSpacing(8)
        head = row()
        head.addWidget(label("个人行情授权","heading"))
        head.addWidget(label("多源同时连接  ·  逐只选用最新报价","muted"))
        head.addStretch()
        head.addWidget(button("刷新状态",self.sync))
        box.addLayout(head)
        info = label("一次授权覆盖权限内多只沪深股票。系统按报价时间比较长桥、下列平台和公开源。调用可能消耗接口额度。","muted")
        info.setWordWrap(True)
        box.addWidget(info)
        self.entries = {}
        self.busy = set()
        self.sina_daily = 0
        for name, profile in quote_providers.PROFILES.items():
            line = row()
            title = label(profile["name"])
            title.setMinimumWidth(154)
            title.setToolTip(profile["help"])
            line.addWidget(title)
            status = label("", "muted")
            status.setWordWrap(True)
            line.addWidget(status,1)
            bind = button("连接",lambda n=name:self.bind(n),"soft")
            check = button("检测",lambda n=name:self.submit(n,"check"))
            remove = button("解绑",lambda n=name:self.disconnect(n))
            for b in (check,remove,bind):
                line.addWidget(b)
            self.entries[name] = status, bind, check, remove
            box.addLayout(line)
            if name == "sina":
                check.setText("检测一次 · 0.02 元")
                fees = row()
                note = label("新浪按每只股票每次 0.02 元计费。保存密钥免费，默认暂停自动取数。"
                             "桌面版与网页版共享每天 50 次限额，含手动检测，最多约 1 元，不会自动充值。","muted")
                note.setWordWrap(True)
                fees.addWidget(note,1)
                self.sina_auto = button("启用自动取数", self.toggle_sina, "soft")
                self.sina_auto.hide()
                fees.addWidget(self.sina_auto)
                box.addLayout(fees)

    def sync(self):
        guest = self.host.session["user"]["guest"]
        for entry in quote_providers.status()["providers"]:
            name, state = entry["id"], entry["state"]
            status, bind, check, remove = self.entries[name]
            bound, waiting = entry["bound"] and not guest, name in self.busy
            message = "登录模拟账户后可连接" if guest else "正在验证…" if waiting else entry["message"]
            if name == "sina" and waiting and not guest:
                message = "正在处理…"
            color = "#65758b" if guest or waiting else {"connected":"#04785a","error":"#b53546"}.get(state,"#65758b")
            status.setStyleSheet(f"color:{color};font-size:13px")
            status.setText(message)
            bind.setText("重新连接" if bound else "连接")
            check.setVisible(bound)
            remove.setVisible(bound)
            bind.setEnabled(not guest and not waiting and (name == "sina" or state != "offline"))
            check.setEnabled(not waiting and state != "offline")
            remove.setEnabled(not waiting)
            if name == "sina":
                self.sina_daily = entry.get("daily",0) if bound else 0
                bind.setText("更换密钥" if bound else "保存密钥")
                check.setEnabled(bound and not waiting and state != "offline" and entry.get("used",0) < 50)
                self.sina_auto.setVisible(bound)
                self.sina_auto.setText("暂停自动取数" if self.sina_daily else "启用自动取数")
                self.sina_auto.setEnabled(bound and not waiting and (bool(self.sina_daily) or state != "offline"))

    def toggle_sina(self):
        self.submit("sina", "limit", daily=0 if self.sina_daily else 50)

    def confirm_sina(self, action):
        if action == "check":
            title = "确认付费检测"
            text = ("将请求一次浦发银行（600000）的新浪行情，费用为 0.02 元，计入当日 50 次限额。"
                    "自动取数暂停时，手动检测仍会收费。是否确认检测？")
        else:
            title = "确认启用新浪自动取数"
            text = ("启用后将自动请求新浪行情，每只股票每次 0.02 元。桌面版与网页版每天合计"
                    "最多 50 次，含手动检测，每天最多约 1 元。\n\n"
                    "此设置会持续生效，直到你暂停或解绑。不会自动充值。是否确认启用？")
        return QMessageBox.question(self,title,text,QMessageBox.Yes|QMessageBox.No,QMessageBox.No) == QMessageBox.Yes

    @staticmethod
    def clear_saved_sina_key(key):
        """Clear only an unchanged, plain-text copy after a successful save."""
        if not key:
            return
        try:
            windows = QApplication.platformName() == "windows"
            if windows:
                import ctypes
                api = ctypes.windll.user32
                revision = api.GetClipboardSequenceNumber()
                if not revision:
                    return
            clipboard = QApplication.clipboard()
            data = clipboard.mimeData()
            if not data or data.formats() != ["text/plain"] or data.text() != key:
                return
            if windows:
                # Lock before verifying the revision so a concurrent copy wins.
                if api.OpenClipboard(None):
                    try:
                        if api.GetClipboardSequenceNumber() == revision:
                            api.EmptyClipboard()
                    finally:
                        api.CloseClipboard()
            elif clipboard.mimeData() is data and clipboard.text() == key:
                clipboard.clear()
        except (AttributeError, OSError, RuntimeError):
            pass

    def bind(self, name):
        profile = quote_providers.PROFILES[name]
        save_only = name == "sina"
        dialog = QDialog(self)
        dialog.setWindowTitle("保存新浪行情密钥" if save_only else "连接"+profile["name"])
        dialog.setMinimumWidth(465)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20,18,20,18)
        layout.setSpacing(12)
        layout.addWidget(label(profile["name"], "heading"))
        for text in (profile["help"],"仅读取行情，凭据保存在本机当前系统用户下，桌面版与网页版共享。请勿输入交易密码或验证码。"):
            note = label(text, "muted")
            note.setWordWrap(True)
            layout.addWidget(note)
        layout.addWidget(button(profile["link"],lambda:QDesktopServices.openUrl(QUrl(profile["url"])),"soft"))
        layout.addWidget(label(profile["field"]))
        field = QLineEdit()
        field.setMaxLength(5 if name=="qmt" else 8192)
        if name=="qmt":
            field.setText("58610")
        else:
            field.setEchoMode(QLineEdit.EchoMode.Password)
        if save_only:
            field.setPlaceholderText("粘贴新浪财经 API Key（Ctrl+V）")
            field.setInputMethodHints(Qt.ImhHiddenText | Qt.ImhSensitiveData | Qt.ImhNoPredictiveText)
        layout.addWidget(field)
        buttons = row()
        buttons.addWidget(label("仅保存，不检测、不计费，自动取数暂停" if save_only else "验证浦发银行报价后保存","muted"))
        buttons.addStretch()
        buttons.addWidget(button("取消",dialog.reject))
        confirm = button("保存密钥" if save_only else "验证并连接",dialog.accept,"primary")
        if save_only:
            confirm.setDefault(True)
            confirm.setEnabled(False)
            field.textChanged.connect(lambda text: confirm.setEnabled(bool(text.strip())))
        buttons.addWidget(confirm)
        layout.addLayout(buttons)
        field.setFocus()
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        key = field.text().strip() if accepted else ""
        field.clear()
        dialog.deleteLater()
        if accepted:
            self.submit(name,"save" if save_only else "bind",key)

    def disconnect(self, name):
        text = "将移除当前系统用户保存的"+quote_providers.PROFILES[name]["name"]+"连接。其他来源和模拟持仓不受影响。"
        if QMessageBox.question(self,"解除行情授权",text,QMessageBox.Yes|QMessageBox.No,QMessageBox.No) == QMessageBox.Yes:
            self.submit(name,"disconnect")

    def submit(self, name, action, key=None, *, daily=None):
        if name in self.busy or self.host.session["user"]["guest"]:
            return
        if name == "sina" and (action == "check" or (action == "limit" and daily)):
            if not self.confirm_sina(action):
                return
        self.busy.add(name)
        self.sync()
        payload = dict(provider=name, action=action)
        if action in ("bind","save"):
            payload["key"] = key
        if action == "limit":
            payload["daily"] = daily
        def done(result):
            self.busy.discard(name)
            if result is not None and name == "sina" and action == "save":
                self.clear_saved_sina_key(key)
            self.sync()
        def failed(message):
            done(None)
            self.host.notice(message)
        self.host.request("/api/quote-providers",payload,done,post=True,on_error=failed)


class AccountPage(QWidget):
    def __init__(self,host):
        super().__init__()
        self.host=host
        lay=QVBoxLayout(self)
        lay.setContentsMargins(20,14,20,12)
        lay.setSpacing(12)
        head=row()
        head.addWidget(label("我的账户","title"))
        head.addStretch()
        head.addWidget(button("模拟交易规则",self.rules))
        lay.addLayout(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        lay.addWidget(scroll, 1)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        summary=row()
        self.profile,self.info=card(True)
        self.cards,cr=card(True)
        self.ncards=label("资金重置卡","heading")
        cr.addWidget(self.ncards)
        cr.addStretch()
        self.claim=button("立即领取",self.collect,"soft")
        cr.addWidget(self.claim)
        summary.addWidget(self.profile,3)
        summary.addWidget(self.cards,2)
        lay.addLayout(summary)
        self.updating_login=False
        self.close_after_update=False
        self.settings,settings=card(True,margin=12)
        settings.addWidget(label("登录设置","heading"))
        self.remember_status=label("")
        settings.addWidget(self.remember_status)
        self.remember_note=label("","muted")
        self.remember_note.setWordWrap(True)
        settings.addWidget(self.remember_note,1)
        self.remember=button("",self.toggle_remember,"soft")
        settings.addWidget(self.remember)
        self.delete_account=button("注销账户",self.open_delete)
        self.delete_account.setStyleSheet("QPushButton:enabled{color:#c33748;}")
        self.delete_account.setToolTip("永久删除本机的这个模拟账户，需要验证密码")
        settings.addSpacing(8)
        settings.addWidget(self.delete_account)
        lay.addWidget(self.settings)
        self.longbridge = LongbridgeCard(host)
        lay.addWidget(self.longbridge)
        self.personal = PersonalQuotesCard(host)
        lay.addWidget(self.personal)
        panel,box=card()
        cap=row()
        cap.addWidget(label("模拟资金账户","heading"))
        cap.addStretch()
        cap.addWidget(label("首次委托前免费调档   ·   每日领取 1 张卡，重置账户消耗 3 张","muted"))
        box.addLayout(cap)
        self.grid=table(["交易账户","初始资金","账户权益","总盈亏","收益率","资金管理"],47)
        box.addWidget(self.grid)
        lay.addWidget(panel,1)
        self.extra=row()
        lay.addLayout(self.extra)
        scroll.setWidget(body)
        self.reset_session()

    def reset_session(self):
        self.personal.busy.clear()
        self.personal.sync()
        self.grid.setRowCount(0)
        self.ncards.setText("资金重置卡")
        self.claim.setText("立即领取")
        for lay in (self.info,self.extra):
            while lay.count():
                obj=lay.takeAt(0).widget()
                if obj:
                    obj.hide()
                    obj.deleteLater()
        u=self.host.session["user"]
        self.info.addWidget(label(u["name"],"heading"))
        guest=u["guest"]
        self.info.addWidget(label("本机体验账户" if guest else "资金账号  "+str(u["account"]),"muted"))
        self.info.addStretch()
        self.settings.setVisible(not guest)
        enabled=self.host.session.get("remembered",False)
        days=self.host.session.get("rememberDays",30)
        self.remember_status.setText("已开启自动登录" if enabled else "自动登录已关闭")
        self.remember_status.setStyleSheet("color:#04785a" if enabled else "color:#65758b")
        note=(f"本机最长 {days} 天自动登录。退出登录或重设密码后失效。" if enabled
              else "关闭客户端后需重新登录。使用公共电脑时请保持关闭。")
        self.remember_note.setText("" if guest else self.host.session.get("rememberWarning") or note)
        self.remember.setText("关闭自动登录" if enabled else "开启自动登录")
        def auth(k):
            if self.updating_login:return
            dialog=AuthDialog(self.host,k)
            dialog.exec()
            dialog.deleteLater()
        if guest:
            self.info.addWidget(button("登录",lambda:auth("login"),"primary"))
            self.info.addWidget(button("注册",lambda:auth("register")))
        else:
            self.info.addWidget(button("修改密码",lambda:auth("password")))
            self.info.addWidget(button("退出登录",self.logout))
            if not (u["email"] and u["phone"]):
                self.extra.addWidget(button("绑定邮箱" if u['phone'] else "绑定手机",lambda:auth("bind"),"soft"))
        self.extra.addWidget(label("账户数据保存在本机   ·   退出客户端后暂停撮合和自动交易   ·   各市场独立结算","muted"))
        self.extra.addStretch()
        self.claim.setEnabled(False)

    def logout(self):
        self.update_login("/api/logout",{})

    def open_delete(self):
        if self.updating_login or self.host.session["user"]["guest"]:return
        dialog=DeleteAccountDialog(self.host)
        dialog.exec()
        dialog.deleteLater()

    def toggle_remember(self):
        enabled=not self.host.session.get("remembered",False)
        self.update_login("/api/remember",{"remember":enabled})

    def update_login(self,path,payload):
        if self.updating_login or self.host.session["user"]["guest"]:return
        self.updating_login=True
        self.settings.setEnabled(False)
        self.profile.setEnabled(False)
        def unlock():
            self.updating_login=False
            self.settings.setEnabled(True)
            self.profile.setEnabled(True)
            close=self.close_after_update
            self.close_after_update=False
            return close
        def done(result):
            close=unlock()
            self.host.identity(result)
            if result.get("rememberWarning"):return
            if path=="/api/remember":
                self.host.notice("已开启本机自动登录。" if result.get("remembered") else
                                 "已关闭自动登录，本次登录仍然有效。")
            else:
                self.host.notice("已退出登录，已清除本机自动登录。")
            if close:self.host.close()
        def failed(message):
            unlock()
            self.host.notice(message)
        self.host.request(path,payload,done,post=True,on_error=failed)

    def refresh(self):
        self.longbridge.sync()
        self.personal.sync()
        self.host.request("/api/state",{},lambda result:self.render(result["state"]),key="balances")

    def collect(self):
        self.claim.setEnabled(False)
        self.change({"action":"claim"})

    def change(self,payload):
        def done(res):
            self.render(res["state"])
            self.host.notice(res["message"])
        def error(msg):
            self.host.notice(msg)
            self.refresh()
        self.host.request("/api/trade",payload,done,post=True,on_error=error,key="balances")

    def render(self,state):
        self.ncards.setText(f"资金重置卡    {state['cards']} 张")
        self.claim.setText("今日已领" if state["claimed"] else "立即领取")
        self.claim.setEnabled(not state["claimed"])
        self.grid.setRowCount(len(state["wallets"]))
        # Keep the page as the single vertical scroll surface on small windows.
        self.grid.setMinimumHeight(self.grid.horizontalHeader().sizeHint().height()
                                   + self.grid.verticalHeader().length() + 2)
        for r,(m,w) in enumerate(state["wallets"].items()):
            config=self.host.session["config"][m]
            put(self.grid,r,0,config["name"]+"  "+config["currency"],bold=True)
            put(self.grid,r,1,f"{w['initial']:,.0f}")
            put(self.grid,r,2,f"{w['equity']:,.2f}",bold=True)
            put(self.grid,r,3,f"{w['pnl']:+,.2f}",color(w["pnl"]))
            put(self.grid,r,4,f"{w['pct']:+.2f}%",color(w["pct"]),True)
            b=button("爆仓锁定" if w["locked"] else "选择档位" if w["canConfigure"] else "重置资金",
                     lambda m=m,w=w:self.tier(m,w),"soft")
            b.setEnabled(not w["locked"])
            container=QWidget()
            line=QHBoxLayout(container)
            line.setContentsMargins(2,4,2,4)
            line.addWidget(b,0,Qt.AlignmentFlag.AlignCenter)
            self.grid.setCellWidget(r,5,container)

    def tier(self,m,w):
        conf=self.host.session["config"][m]
        choices=[f'{n:,} {conf["currency"]}' for n in conf["tiers"]]
        new,ok=QInputDialog.getItem(self,conf["name"]+"资金档位","选择初始资金",choices,conf["tiers"].index(w["initial"]),False)
        if not ok:return
        if not w["canConfigure"] and QMessageBox.question(self,"确认重置",f"消耗 3 张卡，清空{conf['name']}持仓和挂单并重置为 {new}？",QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        self.change({"action":"configure" if w["canConfigure"] else "reset","market":m,"initial":conf["tiers"][choices.index(new)]})

    def rules(self):
        QMessageBox.information(self, "课堂模拟规则",
            "资金均为模拟，杠杆仅用于课堂实验。\n\n"
            "买入或平空时，成交价不高于限价即可成交。卖出或开空时，成交价不低于限价即可成交。按符合条件的实际成交价模拟撮合，部分成交后仅可撤销余量。\n\n"
            "限价买入按限价冻结，开空按限价与下单参考价中的较高者冻结。市价开仓按参考价冻结。合约按乘数和杠杆计算保证金，平仓只冻结可平数量。\n\n"
            "手动委托仅使用带时间戳、延迟不超过 20 分钟（含 1200 秒）的行情。超时等待新成交，旧快照不参与。按下单后收到的逐笔成交价和数量撮合，缺少逐笔时按报价和新增成交量估算。Agent 和到价提醒仍只使用 60 秒内的有效报价。\n\n"
            "各市场独立结算。账户权益归零会清仓锁定，北京时间次日自动重置。手动重置会清空该市场持仓与挂单。")

