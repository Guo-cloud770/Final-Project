"""Read SH/SZ stock and ETF snapshots from the user's local MiniQMT.

The broker terminal handles sign-in and entitlements. The feed cannot prove
which broker owns a particular terminal. No trading/account API is loaded.
https://knowledge.thinktrader.net/docs/xtquant/code_examples.html
https://dict.thinktrader.net/innerApi/data_structure.html
"""
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys


_WINDOWS = "本机 QMT 行情需要 Windows 和已登录的极简版终端。"
_INSTALL = "请在 Windows 标准安装目录的 64 位 Python 3.11、3.12 或 3.13 中安装 xtquant。"
_PORT = "QMT 本机端口应为 1024 至 65535 的整数，留空使用 58610。"
_CONNECT = "未能读取本机 QMT 行情，请检查极简版登录、行情权限和端口。"
_TIMEOUT = "读取本机 QMT 行情超时，请检查终端连接。"
_OFFLINE = "离线模式下无法连接本机 QMT。"
ERRORS = frozenset((_WINDOWS, _INSTALL, _PORT, _CONNECT, _TIMEOUT, _OFFLINE))
_CST = timezone(timedelta(hours=8))
_SYMBOL = re.compile(r"sh[56][0-9]{5}|sz(?:00|30|15)[0-9]{4}")

# XtQuant uses native CPython extensions. Run the fixed script in a compatible
# isolated interpreter, even when the simulator itself is a frozen executable.
# Keep SDK diagnostics (including local paths) off the result channel.
_WORKER = r"""
import json, os, sys
port, symbols = json.load(sys.stdin)
output = os.fdopen(os.dup(1), "wb")
os.dup2(2, 1)
try:
    from xtquant import xtdata
except Exception:
    sys.exit(41)
xtdata.enable_hello = False
xtdata.connect(ip="127.0.0.1", port=port)
ticks = xtdata.get_full_tick(symbols)
fields = ("time", "stime", "timetag", "lastPrice", "lastClose", "open", "high", "low", "amount", "volume")
rows = {}
for code in symbols:
    tick = ticks.get(code)
    if isinstance(tick, dict):
        rows[code] = {k: tick[k] for k in fields if k in tick and type(tick[k]) in (str, float, int)}
with output:
    output.write(json.dumps(rows, ensure_ascii=True).encode("ascii"))
"""


def _python():
    """Only standard local installations, never PATH or a submitted executable."""
    if sys.platform != "win32":
        raise ValueError(_WINDOWS)
    roots = [Path(os.environ.get("LOCALAPPDATA", "")) / "TidePaperQuotes" / "QmtPython313"]
    if not getattr(sys, "frozen", False) and (3, 11) <= sys.version_info[:2] <= (3, 13):
        roots.append(Path(sys.prefix))
    for version in ("311", "312", "313"):
        roots += [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / ("Python"+version),
                  Path(os.environ.get("ProgramFiles", "")) / ("Python"+version)]
    for root in roots:
        if not root.is_absolute() or not re.fullmatch(r"[a-zA-Z]:", root.drive):
            continue
        exe = root / ("Scripts" if (root / "pyvenv.cfg").is_file() else "") / "python.exe"
        if exe.is_file() and (root / "Lib/site-packages/xtquant/xtdata.py").is_file():
            return exe
    raise ValueError(_INSTALL)


def _read(port, tickers):
    if os.environ.get("PAPER_OFFLINE") == "1":
        raise ValueError(_OFFLINE)
    python = _python()
    # Do not inherit provider credentials, Python overrides or the simulator's
    # DLL search path. Only a port number and validated tickers go to stdin.
    keep = ("SYSTEMROOT", "WINDIR", "APPDATA", "LOCALAPPDATA", "USERPROFILE",
            "TEMP", "TMP", "PROGRAMDATA", "PROGRAMFILES", "SYSTEMDRIVE")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env["PATH"] = os.pathsep.join((str(python.parent), os.path.join(env.get("SYSTEMROOT", ""), "System32")))
    try:
        process = subprocess.run(
            [str(python), "-I", "-X", "utf8", "-c", _WORKER],
            input=json.dumps([port, tickers]).encode("ascii"), cwd=python.parent, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, shell=False, timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise ValueError(_TIMEOUT) from None
    except OSError:
        raise ValueError(_CONNECT) from None
    if process.returncode == 41:
        raise ValueError(_INSTALL)
    if process.returncode or len(process.stdout) > 4096 * len(tickers):
        raise ValueError(_CONNECT)
    try:
        rows = json.loads(process.stdout)
    except (ValueError, RecursionError):
        raise ValueError(_CONNECT) from None
    if not isinstance(rows, dict):
        raise ValueError(_CONNECT)
    return rows


def _stamp(tick):
    # Older terminals use local "YYYYMMDD HH:MM:SS" instead of epoch milliseconds.
    raw = tick.get("time")
    try:
        if isinstance(raw, (int, str)) and re.fullmatch(r"[0-9]{10}(?:[0-9]{3})?", str(raw)):
            stamp = datetime.fromtimestamp(int(raw) // (1000 if len(str(raw)) == 13 else 1), _CST)
        else:
            tag = tick.get("timetag") or tick.get("stime")
            if not isinstance(tag, str) or not re.fullmatch(r"[0-9]{8} [0-9]{2}:[0-9]{2}:[0-9]{2}", tag):
                return None
            stamp = datetime.strptime(tag, "%Y%m%d %H:%M:%S").replace(tzinfo=_CST)
        if stamp.year >= 1990 and stamp <= datetime.now(_CST):
            return stamp.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OSError, OverflowError):
        pass
    return None


def _number(value, zero=False):
    if type(value) not in (int, float):
        return None
    try:
        if math.isfinite(value) and (value > 0 or (zero and value == 0)):
            return float(value)
    except OverflowError:
        pass
    return None


def fetch(key: str, codes: list[str]) -> dict:
    """One fixed loopback endpoint per call. Empty port selects the SDK default."""
    if key == "":
        key = "58610"
    if not isinstance(key, str) or not re.fullmatch("[0-9]{4,5}", key) or not 1024 <= int(key) <= 65535:
        raise ValueError(_PORT)
    tickers = {s[2:] + "." + s[:2].upper(): s for s in codes
               if isinstance(s, str) and _SYMBOL.fullmatch(s)}
    if not tickers:
        return {}
    rows = _read(int(key), list(tickers))
    quotes = {}
    for ticker, symbol in tickers.items():
        tick = rows.get(ticker)
        if not isinstance(tick, dict):
            continue
        price, asof = _number(tick.get("lastPrice")), _stamp(tick)
        if not price or not asof:
            continue
        # The tick volume field reports cumulative board lots, not shares.
        lots = tick.get("volume")
        volume = int(lots)*100 if (type(lots) in (int, float) and 0 <= lots <= (2**63-1)//100
                                   and int(lots) == lots) else None
        quotes[symbol] = dict(price=price, asof=asof, prev=_number(tick.get("lastClose")),
                              open=_number(tick.get("open")), high=_number(tick.get("high")),
                              low=_number(tick.get("low")), amount=_number(tick.get("amount"), zero=True),
                              volume=volume)
    return quotes
