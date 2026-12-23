"""Per-user macOS / Linux installer and launcher. Uses only the Python standard library."""

import os
from pathlib import Path
import plistlib
import shlex
import shutil
import struct
import sys
from tempfile import TemporaryDirectory
from typing import NamedTuple


ROOT = Path(__file__).resolve().parent.parent
APP_ID = "io.tidepaper.classroom"
NAME = "潮汐模拟盘"
MARKER = ".tidepaper-managed"
MODULES = (
    "agent.py", "app.py", "auth.py", "bridge.py", "close_samples.py", "cn_derivatives.py",
    "distribution.py", "engine.py", "freshness.py", "intraday.py", "market.py", "moves.py", "news.py", "concepts.py",
    "sessions.py", "us_derivatives.py", "us_hours.py", "lb_auth.py", "lb_market.py", "funds.py", "position_trend.py",
    "equity_history.py",
    "quote_providers.py", "ifind_quotes.py", "sina_quotes.py", "qmt_quotes.py",
)
EXTRA = ("demo_sms.py", "README.md", "AGENT.md", "CALENDAR.md", "MARKET.md", "TRADING.md", "INSTALL.md")
LAUNCHERS = (
    "launcher.py", "bootstrap.sh", "install.command", "start.command", "uninstall.command",
    "install.sh", "start.sh", "uninstall.sh",
)
ASSETS = {".html", ".webmanifest", ".png", ".svg", ".js", ".css", ".woff2", ".ico"}
DATA = ("CN.json.gz", "HK.json.gz", "US.json.gz", "indices.json.gz", "history.json.gz",
        "comparison.json.gz", "cn_derivatives.json.gz", "us_derivatives.json.gz", "concepts.json.gz")


class Layout(NamedTuple):
    system: str
    program: Path
    shortcut: Path
    accounts: Path


def locations(system, home, data_home=None):
    if system == "darwin":
        base = home / "Library" / "Application Support" / "TidePaper"
        shortcut = home / "Applications" / (NAME + ".app")
    elif system.startswith("linux"):
        folder = Path(data_home) if data_home and Path(data_home).is_absolute() else home / ".local" / "share"
        base = folder / "tide-paper"
        shortcut = folder / "applications" / "tide-paper.desktop"
    else:
        raise RuntimeError("此启动器适用于 macOS 和 Linux。Windows 请使用 Tide.exe 或 start.cmd。")
    return Layout(system, base / "program", shortcut, base / "accounts")


def _copy_file(source, dest):
    if source.is_symlink() or not source.is_file():
        raise RuntimeError(f"安装包缺少常规文件 {source.name}，请重新完整解压。")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)
    dest.chmod(0o755 if dest.suffix in (".sh", ".command") else 0o644)


def _copy_program(source, dest):
    # Do not copy local/, credentials, tests, browser data, other OS builds or arbitrary root files.
    for folder in ("static", "platform", "data", "runtime"):
        if (source / folder).is_symlink():
            raise RuntimeError(f"安装包中的 {folder} 目录不能是符号链接。")
    for module in MODULES:
        _copy_file(source / module, dest / module)
    for name in EXTRA:
        if (source / name).exists():
            _copy_file(source / name, dest / name)
    for name in LAUNCHERS:
        _copy_file(source / "platform" / name, dest / "platform" / name)
    for name in DATA:
        _copy_file(source / "data" / name, dest / "data" / name)
    for item in (source / "static").rglob("*"):
        if item.is_symlink():
            raise RuntimeError("静态资源不能是符号链接。")
        if item.is_file() and item.suffix.lower() in ASSETS and not item.name.startswith("."):
            _copy_file(item, dest / item.relative_to(source))
    if not (dest / "static" / "index.html").is_file():
        raise RuntimeError("安装包缺少网页入口。")
    runtime = source / "runtime" / "python"
    if runtime.exists():
        if runtime.is_symlink() or not (runtime / "bin" / "python3").is_file():
            raise RuntimeError("内嵌 Python 目录不完整。")
        for item in runtime.rglob("*"):
            if item.is_symlink() and (item.readlink().is_absolute()
                                      or not item.resolve().is_relative_to(runtime.resolve())):
                raise RuntimeError("内嵌 Python 包含指向安装目录之外的链接。")
        target = dest / "runtime" / "python"
        shutil.copytree(runtime, target, symlinks=True)
        python = target / "bin" / "python3"
        python.chmod(python.stat().st_mode | 0o100)
    (dest / MARKER).write_text(APP_ID, encoding="utf-8")


def _mac_shortcut(path, program, icon):
    contents = path / "Contents"
    binary = contents / "MacOS" / "TidePaper"
    resources = contents / "Resources"
    binary.parent.mkdir(parents=True)
    resources.mkdir()
    # Use a visible terminal for Ctrl+C and browser launch errors.
    entry = shlex.quote(str(program / "platform" / "start.command"))
    binary.write_text(f"#!/bin/sh\nexec /usr/bin/open -a Terminal {entry}\n", encoding="utf-8", newline="\n")
    binary.chmod(0o755)
    info = dict(CFBundleName=NAME, CFBundleDisplayName=NAME, CFBundleExecutable=binary.name,
                CFBundleIdentifier=APP_ID, CFBundleVersion="1", CFBundleShortVersionString="1.0",
                CFBundlePackageType="APPL", CFBundleInfoDictionaryVersion="6.0")
    if icon.is_file():
        png = icon.read_bytes()
        if png.startswith(b"\x89PNG\r\n\x1a\n") and png[16:24] == struct.pack(">II", 512, 512):
            chunk = b"ic09" + struct.pack(">I", len(png) + 8) + png
            (resources / "TidePaper.icns").write_bytes(b"icns" + struct.pack(">I", len(chunk) + 8) + chunk)
            info["CFBundleIconFile"] = "TidePaper.icns"
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    (resources / MARKER).write_text(APP_ID, encoding="utf-8")


def _desktop_string(value):
    if "\n" in value or "\r" in value:
        raise RuntimeError("Linux 桌面快捷方式路径中不能有换行。")
    return value.replace("\\", "\\\\").replace("\t", "\\t")


def _linux_shortcut(path, program, icon):
    # Exec uses desktop-entry quoting, not shell interpolation.
    script = str(program / "platform" / "start.sh").replace("%", "%%")
    quoted = "".join("\\" + ch if ch in '"$`\\' else ch for ch in script)
    lines = ["[Desktop Entry]", "Type=Application", "Version=1.0", f"Name={NAME}",
             "Comment=在默认浏览器中打开本机模拟交易服务",
             f'Exec=/bin/sh "{_desktop_string(quoted)}"', "Terminal=true",
             "Categories=Education;Finance;", "StartupNotify=false", "X-TidePaper-ID=" + APP_ID]
    if icon.is_file():
        lines.append("Icon=" + _desktop_string(str(program / "static" / icon.name)))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    path.chmod(0o755)


def _check_owned(layout):
    for target in (layout.program, layout.shortcut):
        if target.is_symlink():
            raise RuntimeError(f"为保护现有文件，拒绝替换符号链接 {target}")
        if not target.exists():
            continue
        if target == layout.shortcut and layout.system != "darwin":
            valid = target.is_file() and (
                "X-TidePaper-ID=" + APP_ID in target.read_text(encoding="utf-8").splitlines())
        else:
            folder = target if target == layout.program else target / "Contents" / "Resources"
            mark = folder / MARKER
            valid = (not mark.is_symlink() and mark.is_file() and mark.resolve().is_relative_to(target.resolve())
                     and mark.read_text(encoding="utf-8") == APP_ID)
        if not valid:
            raise RuntimeError(f"已有同名文件且不属于本安装器，已保留 {target}")


def install(source, layout):
    _check_owned(layout)
    source = Path(source).resolve()
    layout.program.parent.mkdir(parents=True, exist_ok=True)
    layout.shortcut.parent.mkdir(parents=True, exist_ok=True)
    # Prepare the application and shortcut beside their targets, then swap.
    with TemporaryDirectory(dir=layout.program.parent) as p, TemporaryDirectory(dir=layout.shortcut.parent) as s:
        staged = Path(p) / "program"
        shortcut = Path(s) / layout.shortcut.name
        _copy_program(source, staged)
        make = _mac_shortcut if layout.system == "darwin" else _linux_shortcut
        make(shortcut, layout.program, staged / "static" / "icon-512.png")
        pairs = [(staged, layout.program), (shortcut, layout.shortcut)]
        replaced = []
        try:
            for new, target in pairs:
                backup = new.parent / "backup"
                if target.exists():
                    target.rename(backup)
                replaced.append((new, target, backup))
                new.rename(target)
        except OSError:
            for new, target, backup in reversed(replaced):
                if target.exists():
                    target.rename(new)
                if backup.exists():
                    backup.rename(target)
            raise


def uninstall(layout):
    _check_owned(layout)
    # Only move the two recognized managed targets. Their parent directories,
    # including accounts/, are deliberately left in place.
    for target in (layout.shortcut, layout.program):
        if target.exists():
            with TemporaryDirectory(dir=target.parent) as trash:
                target.rename(Path(trash) / target.name)


def launch(root, layout, args):
    os.environ.setdefault("PAPER_DATA", str(layout.accounts))
    sys.path.insert(0, str(root))
    if args and args[0] == "--agent":
        import bridge
        bridge.INBOX = Path(os.environ["PAPER_DATA"]) / "bridge"
        sys.argv = ["bridge.py", *args[1:]]
        bridge.serve()
    else:
        import app
        sys.argv = ["app.py", "--open", *args]
        app.serve()


def main(args):
    if not args or args[0] not in ("install", "uninstall", "start"):
        raise RuntimeError("请选择 install、uninstall 或 start。")
    if args[0] != "start" and len(args) != 1:
        raise RuntimeError("安装或卸载无需附加参数。")
    layout = locations(sys.platform, Path.home(), os.environ.get("XDG_DATA_HOME"))
    if args[0] == "start":
        launch(ROOT, layout, args[1:])
    elif args[0] == "install":
        install(ROOT, layout)
        print(f"安装完成。请从应用列表启动{NAME}。")
        print("快捷方式", layout.shortcut)
        print("账户目录", layout.accounts)
    else:
        uninstall(layout)
        print("程序及快捷方式已移除。保留账户目录", layout.accounts)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, RuntimeError, ImportError) as err:
        print("操作未完成", err, file=sys.stderr)
        sys.exit(1)
