"""Shared desktop controls and colors."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHeaderView, QLabel, QPushButton,
                              QTableWidget, QTableWidgetItem, QVBoxLayout, QHBoxLayout)
from PySide6.QtGui import QColor

import freshness

UP, DOWN, MAIN, MUTED = "#df394d", "#009b73", "#1664e8", "#65758b"
MARGIN_MODES = {"cross":"全仓", "isolated":"逐仓"}


def margin_name(row):
    if row.get("market","").endswith(("FUT","OPT")):
        return MARGIN_MODES.get(row.get("marginMode"),"全仓")
    return ""


ALIGN = Qt.AlignmentFlag
STYLE = """
QWidget {font-family:"Microsoft YaHei UI"; font-size:14px; color:#17243b;}
QMainWindow,QDialog,QWidget#background {background:#f3f6fa;}
QWidget#bar,QWidget#bottom {background:white;border:none;}
QWidget#bar { border-bottom:1px solid #dde5f0; }
QWidget#bottom { border-top:1px solid #dde5f0; }
QFrame#card {background:white; border:1px solid #e2e9f2; border-radius:12px;}
QLabel {background:transparent; border:none;}
QLabel[role=title]{font-size:21px;font-weight:700;}
QLabel[role=heading]{font-size:16px;font-weight:600;}
QLabel[role=muted]{font-size:13px;color:#65758b;}
QLabel[role=value]{font-size:21px;font-weight:700;}
QPushButton {background:#fff;border:1px solid #d8e2ee;border-radius:7px; padding:6px 13px; font-weight:500;}
QPushButton:hover {color:#1664e8;background:#f0f6ff;border-color:#a9c6f6;}
QPushButton:pressed {background:#d4e6ff;}
QPushButton[role=soft] {background:#eef5ff;color:#155ed1;border-color:#eef5ff;}
QPushButton[role=soft]:hover {background:#deecff;}
QPushButton[role=primary],QPushButton:checked {background:#1664e8;color:white;border-color:#1664e8;}
QPushButton[role=primary]:hover,QPushButton:checked:hover {background:#1055c7;}
QPushButton[role=up] {background:#df394d;color:white;border-color:#df394d;}
QPushButton[role=down] {background:#009b73;color:white;border-color:#009b73;}
QPushButton[role=up]:hover {background:#bc273a;}
QPushButton[role=down]:hover {background:#008561;}
QPushButton:disabled {color:#8694a7;background:#edf1f6;border-color:#edf1f6;}
QPushButton#nav {border:none;background:transparent;color:#62738a;font-weight:600;font-size:16px;padding:8px;}
QPushButton#nav:checked {color:#1461de; background:#e9f2ff;}
QPushButton#nav:hover {background:#f1f6fd;color:#1664e8;}
QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QDateEdit,QTextEdit,QPlainTextEdit {
 background:white; border:1px solid #d9e3f0; border-radius:6px; padding:5px 8px; selection-background-color:#1664e8;}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus{border-color:#1664e8;}
QLineEdit:disabled,QSpinBox:disabled,QComboBox:disabled {color:#74849a;background:#f4f6fb;}
QComboBox QAbstractItemView {background:white;selection-background-color:#dceaff;selection-color:#155ac5;outline:none}
QAbstractScrollArea {border:none;background:transparent;}
QTableView,QListView {background:#fff;alternate-background-color:#f8faff;selection-background-color:#e7f1ff;selection-color:#17243b;gridline-color:#eef2f6;outline:none;border:none;}
QTableView::item {border:0;border-bottom:1px solid #edf1f6;padding:0 5px;}
QTableView::item:hover {background:#eff6ff;}
QHeaderView::section {background:#f5f8fc; color:#5c6c83; font-size:13px; font-weight:500; padding:7px 5px; border:0;}
QScrollBar:vertical {background:transparent;width:10px;}
QScrollBar:horizontal {background:transparent;height:10px;}
QScrollBar::handle {background:#c9d4e3;border-radius:4px; min-height:28px;min-width:28px;}
QScrollBar::handle:hover {background:#a7b9ce;}
QScrollBar::add-line,QScrollBar::sub-line {height:0;width:0;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QTabWidget::pane {border:none;background:white;}
QTabBar::tab {padding:8px 14px; color:#63738b; background:transparent; border-bottom:2px solid transparent;}
QTabBar::tab:selected {color:#1664e8; border-bottom:2px solid #1664e8;font-weight:600;}
QToolTip {background:#17243b; color:#fff; border:0;padding:6px;}
QMenu {background:white;padding:5px;border:1px solid #dce6f1;}
QMenu::item {padding:7px 18px;border-radius:5px;}
QMenu::item:selected {background:#eff5ff;color:#165ac6;}
"""


def quote_stamp(q):
    """Read a display timestamp without changing the exchange clock used by trading."""
    if "beijingAsOf" in q:
        return q["beijingAsOf"] or ""
    if freshness.venue_for(q) in ("US", "USOPT", "USFUT"):
        return freshness.beijing_stamp(q.get("asof"), q.get("epoch"))
    return q.get("asof") or ""


def prefer_quote(current, incoming):
    """An older response from the full-page and quote-only requests can arrive last."""
    if not current or current.get("symbol") != incoming.get("symbol"):
        return incoming
    if incoming.get("simulated") or not (incoming.get("price") or 0) > 0:
        return current
    old, new = current.get("asof") or "", incoming.get("asof") or ""
    if old > new:
        return current
    if old == new:
        if incoming.get("snapshot") and not current.get("snapshot"):
            return current
        before = (current.get("session") or {}).get("local") or ""
        after = (incoming.get("session") or {}).get("local") or ""
        if after and before > after:
            return current
    return incoming


def quote_session(q):
    return q.get("beijingSession") or freshness.beijing_session(q.get("session") or {})


def quote_zone(q):
    if freshness.venue_for(q) in ("US", "USOPT", "USFUT"):
        return "北京时间"
    return quote_session(q).get("zone") or q.get("zone") or ""


def source_name(source, zone):
    if not source or not zone:
        return source or ""
    return source.replace(" · " + zone, "").replace(" · 美东时间", "")


def label(text,role=""):
    obj=QLabel(str(text))
    obj.setTextFormat(Qt.TextFormat.PlainText)
    obj.setProperty("role",role)
    return obj

def button(text,fn=None,role=""):
    obj=QPushButton(text)
    obj.setProperty("role",role)
    obj.setCursor(Qt.CursorShape.PointingHandCursor)
    if fn:
        obj.clicked.connect(lambda checked=False:fn())
    return obj

def card(horizontal=False,margin=16):
    obj=QFrame()
    obj.setObjectName("card")
    lay=(QHBoxLayout if horizontal else QVBoxLayout)(obj)
    lay.setContentsMargins(margin,margin,margin,margin)
    lay.setSpacing(10)
    return obj,lay

def row(space=10):
    obj=QHBoxLayout()
    obj.setContentsMargins(0,0,0,0)
    obj.setSpacing(space)
    return obj

def table(columns,height=45):
    grid=QTableWidget(0,len(columns))
    grid.setHorizontalHeaderLabels(columns)
    grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    grid.verticalHeader().hide()
    grid.verticalHeader().setDefaultSectionSize(height)
    grid.setShowGrid(False)
    grid.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    grid.horizontalHeader().setMinimumSectionSize(83)
    return grid

def color(value):
    return UP if value and value>0 else DOWN if value and value<0 else MUTED

def put(grid,r,c,text,ink="",bold=False,left=False):
    item=QTableWidgetItem(str(text))
    item.setTextAlignment((ALIGN.AlignLeft if left else ALIGN.AlignHCenter)|ALIGN.AlignVCenter)
    if ink:item.setForeground(QColor(ink))
    if bold:
        f=item.font()
        f.setBold(True)
        item.setFont(f)
    item.setToolTip(str(text))
    grid.setItem(r,c,item)
    return item

