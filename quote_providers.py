"""Personal, quote-only grants shared by editions under the same OS login.

All remote hosts, operations, symbol formats and modules are fixed in code.
Only a public profile and a safe local status may cross the UI boundary.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import math
import os
import re
import sqlite3
import stat
import tempfile
import threading
import time

import lb_auth
import ifind_quotes
import qmt_quotes
import sina_quotes


PROFILES = {
    "ifind": dict(name="同花顺 iFinD", field="refresh_token", link="打开超级命令",
        url="https://quantapi.10jqka.com.cn/gwstatic/static/ds_web/super-command-web/index.html#/AccountDetails",
        help="在同花顺数据接口的超级命令「账号详情」中获取 refresh_token。需开通实时行情接口权限。"),
    "qmt": dict(name="兴业证券 · 本机 QMT", field="本机行情端口", link="查看接入条件",
        url="https://knowledge.thinktrader.net/docs/xtquant/start_now.html",
        help="向兴业证券确认已开通 SMT-QMT 极简模式和 XtData，在 Windows 本机登录该终端。需要本机 XtQuant 组件。填写终端端口，默认 58610。仅验证本机行情，无法核验券商身份。"),
    "sina": dict(name="新浪财经智研", field="API Key", link="打开我的服务",
        url="https://zyhub.finance.sina.cn/myservice/index",
        help="从新浪智研「我的服务 → API KEY」复制完整密钥。仅保存到本机，默认暂停。每只股票每次查询按平台定价计费。"),
}
_clients = {"ifind": ifind_quotes, "qmt": qmt_quotes, "sina": sina_quotes}
_lock = threading.RLock()
_observed = {}
_zone = timezone(timedelta(hours=8))
_probe = "sh600000"
_model = "TideQuoteGrant1"


def _file(provider):
    # Older editions automatically query any sina.dat. Never let an old
    # installation pick up a credential saved with automatic queries off.
    if provider == "sina":
        return lb_auth._file().with_name("sina-metered.dat")
    return lb_auth._file().with_name(provider+".dat")


def _sina_budget(rev, *, daily=None, reserve=False, manual=False):
    """Share a fail-closed per-day request count across the web and desktop.

    A budget belongs to one grant revision. Replacing the key pauses requests,
    but never clears today's usage. Debit before sending, even on timeouts.
    """
    path = _file("sina").with_name("sina-usage.db")
    write = daily is not None or reserve
    if not write and not path.exists():
        return 0, 0
    day = datetime.now(_zone).date().isoformat()
    try:
        with closing(sqlite3.connect(path, timeout=2)) as db, db:
            if write:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS budget(id INTEGER PRIMARY KEY, revision TEXT,"
                           "daily INTEGER, day TEXT, used INTEGER)")
            if not rev or rev != _revision("sina"):
                raise ValueError("新浪授权已变化，请刷新后重试")
            row = db.execute("SELECT revision,daily,day,used FROM budget WHERE id=1").fetchone()
            cap = row[1] if row and row[0] == repr(rev) and row[1] == 50 else 0
            used = row[3] if row and row[2] == day else 0
            if type(used) is not int or used < 0:
                raise ValueError("无法核对新浪接口用量，查询已停止")
            if daily is not None:
                cap = daily
            if reserve:
                if not manual and not cap:
                    raise ValueError("新浪自动取数已暂停")
                if used >= 50:
                    raise ValueError("新浪今日已达 50 次上限，未发起查询")
                used += 1
            if write:
                db.execute("INSERT OR REPLACE INTO budget VALUES(1,?,?,?,?)", (repr(rev),cap,day,used))
            return cap, used
    except (OSError, sqlite3.Error):
        raise ValueError("无法核对新浪接口用量，查询已停止") from None


def _revision(provider):
    try:
        info = _file(provider).lstat()
        return info.st_mtime_ns, info.st_ino, info.st_size
    except OSError:
        return None


def _key(provider, value):
    if isinstance(value, str):
        value = value.strip()
        if provider == "qmt":
            value = value or "58610"
            if re.fullmatch("[0-9]{4,5}", value) and 1024 <= int(value) <= 65535:
                return value
        elif re.fullmatch("[!-~]{8,8192}", value):
            if provider == "sina" and ("..." in value or "*" in value or len(value) > 4096):
                raise ValueError("请使用新浪页面的复制按钮获取完整密钥")
            return value
    raise ValueError("请检查本机端口" if provider == "qmt" else "请粘贴完整接口凭据，勿输入登录密码")


def _save(provider, key):
    dest = _file(provider)
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = lb_auth._protect(json.dumps([_model, provider, key]).encode())
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        try:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(tmp.name, dest)
        finally:
            tmp.close()
            if os.path.exists(tmp.name):
                os.unlink(tmp.name)


def _load(provider):
    path = _file(provider)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size > 64*1024 or
            (os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
        raise ValueError()
    obj = json.loads(lb_auth._protect(path.read_bytes(), True))
    if not isinstance(obj, list) or len(obj) != 3 or obj[:2] != [_model, provider]:
        raise ValueError()
    return _key(provider, obj[2])


def status():
    result = []
    with _lock:
        for name, profile in PROFILES.items():
            rev = _revision(name)
            state, message = "unbound", "未连接"
            daily = used = 0
            if rev is not None:
                state, message = "saved", "已保存，取行情时自动连接"
                item = _observed.get(name)
                if item and item[0] == rev and time.monotonic()-item[1] < 180:
                    state, message = item[2:]
                if name == "sina":
                    try:
                        daily, used = _sina_budget(rev)
                        mode = "自动取数已暂停" if not daily else "今日已达上限" if used >= daily else "自动取数已开启"
                        prefix = message if state in ("connected","error") else "密钥已保存"
                        message = f"{prefix} · {mode} · 今日 {used}/50 次"
                    except ValueError as exc:
                        state, message = "error", str(exc)
            if lb_auth._offline():
                state, message = "offline", "离线模式"
            if name == "qmt" and os.name != "nt":
                state, message = "offline", "需 Windows 本机终端"
            result.append(dict(profile, id=name, bound=rev is not None, state=state, message=message,
                               daily=daily, used=used))
    return {"providers": result}


def active():
    if lb_auth._offline():
        return {}
    result = {name: rev for name in PROFILES if (name != "qmt" or os.name == "nt")
              and (rev := _revision(name)) is not None}
    if "sina" in result:
        try:
            if not _sina_budget(result["sina"])[0]:
                del result["sina"]
        except ValueError:
            del result["sina"]
    return result


def supported(symbol):
    return bool(re.fullmatch(r"(?:sh[56]|sz[013])\d{5}", symbol)) and not symbol.startswith("sz399")


def _number(n):
    return type(n) in (int, float) and 0 < n < 1e15 and math.isfinite(n)


def _read(provider, key, symbols, *, revision=None, manual=False):
    client = _clients[provider]
    if provider == "sina":
        if len(symbols) != 1 or not supported(symbols[0]) or lb_auth._offline():
            raise ValueError("新浪接口仅支持逐只查询沪深股票")
        _sina_budget(revision, reserve=True, manual=manual)
    try:
        rows = client.fetch(key, list(symbols))
    except Exception as exc:
        if type(exc) is ValueError and str(exc) in getattr(client, "ERRORS", ()):
            raise ValueError(str(exc)) from None
        raise ValueError("行情连接失败，请检查接口权限及网络") from None
    now = datetime.now(_zone)
    result = {}
    for symbol in symbols:
        item = rows.get(symbol) if isinstance(rows, dict) else None
        if not isinstance(item, dict) or not _number(item.get("price")):
            continue
        stamp = item.get("asof")
        try:
            when = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=_zone)
        except (TypeError, ValueError):
            continue
        if when > now or stamp != when.strftime("%Y-%m-%d %H:%M:%S"):
            continue
        volume = item.get("volume")
        if type(volume) is not int or not 0 <= volume < 2**63:
            volume = None
        values = {k: item[k] if _number(item.get(k)) else None
                  for k in ("prev", "open", "high", "low", "amount")}
        result[symbol] = dict(values, price=item["price"], volume=volume, asof=stamp,
                              epoch=int(when.timestamp()))
    return result


def _report(name, rev, state, message):
    with _lock:
        if rev == _revision(name):
            _observed[name] = rev, time.monotonic(), state, message


def fetch(name, rev, symbols):
    """Use a revision rather than the credential as the cache key."""
    if not rev or active().get(name) != rev:
        return {}
    try:
        key = _load(name)
        if _revision(name) != rev:
            return {}
        prices = _read(name, key, symbols, revision=rev)
    except (ValueError, OSError, TypeError):
        _report(name, rev, "error", "连接异常，可重新检测")
        return {}
    if active().get(name) != rev:
        return {}
    if prices:
        _report(name, rev, "connected", "已连接 · 沪深行情")
    else:
        _report(name, rev, "saved", "本批次暂无有效行情")
    return prices


def manage(data):
    name, action = data.get("provider"), data.get("action")
    if name == "sina":
        with _lock:
            if action == "save" and set(data) == {"provider","action","key"}:
                key = _key(name, data["key"])
                try:
                    _save(name, key)
                except OSError:
                    raise ValueError("新浪密钥未能保存，请检查本机文件权限") from None
                _observed.pop(name, None)
                return status()
            if (action == "limit" and set(data) == {"provider","action","daily"}
                    and type(data["daily"]) is int and data["daily"] in (0,50)):
                if data["daily"] and lb_auth._offline():
                    raise ValueError("离线模式下无法开启新浪取数")
                _sina_budget(_revision(name), daily=data["daily"])
                _observed.pop(name, None)
                return status()
            if action not in ("disconnect","check"):
                raise ValueError("请先保存新浪密钥，再选择是否检测或启用自动取数")
    expected = {"action", "provider", "key"} if action == "bind" else {"action", "provider"}
    if (not isinstance(name, str) or name not in PROFILES or set(data) != expected
            or action not in ("bind", "check", "disconnect")):
        raise ValueError("请选择行情平台和操作")
    with _lock:
        if action == "disconnect":
            try:
                _file(name).unlink(missing_ok=True)
            except OSError:
                raise ValueError("无法移除本机授权，请检查文件权限") from None
            _observed.pop(name, None)
            if name == "ifind":
                ifind_quotes.clear()
            return status()
        if lb_auth._offline() or (name == "qmt" and os.name != "nt"):
            raise ValueError("当前环境无法连接该行情服务")
        rev = _revision(name)
        if action == "check":
            try:
                key = _load(name)
            except (OSError, ValueError, TypeError):
                raise ValueError("无法读取本机授权，请重新连接") from None
        else:
            key = _key(name, data["key"])
    # Do not stall normal quotes or overwrite a working binding on a failed rebind.
    try:
        row = _read(name, key, [_probe], revision=rev, manual=True).get(_probe)
        if not row:
            raise ValueError("未取得带时间的沪深报价，请检查股票行情权限")
    except ValueError:
        if action == "check":
            _report(name, rev, "error", "检测失败，请检查行情权限")
        raise
    with _lock:
        if rev != _revision(name):
            raise ValueError("本机授权已变化，请刷新后重试")
        if action == "bind":
            try:
                _save(name, key)
            except OSError:
                raise ValueError("无法保存本机行情授权") from None
        _report(name, _revision(name), "connected", "已验证 · 浦发银行 " + row["asof"])
        return status()
