"""Per-user Tide installer. Bundle Tide.exe as PyInstaller data in the root.

No registry writes, scheduled tasks, elevation, or network requests. Only the
two user-approved shortcuts and the program and receipt are installed.
"""
from contextlib import ExitStack
import ctypes as ct
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import uuid


TITLE = "潮汐模拟盘"
PRODUCT = "TidePaper.Native.Windows.v1"
LEGACY_PRODUCT = "TidePaper.Windows.v1"


class InstallError(Exception):
    """An actionable error to display directly to the user."""


@dataclass(frozen=True)
class Locations:
    root: Path
    desktop: Path
    programs: Path

    @property
    def exe(self):
        return self.root / "Tide.exe"

    @property
    def receipt(self):
        return self.root / "Tide.install.json"

    @property
    def links(self):
        return tuple(folder / (TITLE + ".lnk") for folder in dict.fromkeys((self.desktop, self.programs)))


def user_locations():
    # Respect redirected and localized folders, e.g. a OneDrive desktop.
    shell = ct.OleDLL("shell32")

    def folder(csidl):
        path = ct.create_unicode_buffer(260)
        shell.SHGetFolderPathW(None, csidl, None, 0, path)
        if not path.value or not Path(path.value).is_dir():
            raise InstallError("无法找到当前用户的本地应用、桌面或开始菜单目录。")
        return Path(path.value)

    return Locations(folder(0x1C) / "TidePaperDesktop", folder(0x10), folder(0x02))


def shell_link(path, target=None):
    """Write a .lnk, or read its raw destination without resolving or running it.

    Native IShellLinkW and IPersistFile avoid PowerShell and script-host policy
    dependencies. The method numbers are COM vtable offsets including IUnknown.
    """
    ole = ct.OleDLL("ole32")
    ptr, wide, number = ct.c_void_p, ct.c_wchar_p, ct.c_int

    def guid(value):
        return (ct.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le)

    def method(obj, slot, *types):
        table = ct.cast(obj, ct.POINTER(ct.POINTER(ptr))).contents
        result = ct.c_ulong if slot == 2 else ct.HRESULT
        return ct.WINFUNCTYPE(result, ptr, *types)(table[slot])

    clsid_link = guid("00021401-0000-0000-C000-000000000046")
    iid_link = guid("000214F9-0000-0000-C000-000000000046")
    iid_persist = guid("0000010B-0000-0000-C000-000000000046")
    link, file = ptr(), ptr()
    with ExitStack() as cleanup:
        ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
        cleanup.callback(ct.WinDLL("ole32").CoUninitialize)
        ole.CoCreateInstance(ct.byref(clsid_link), None, 1, ct.byref(iid_link), ct.byref(link))
        cleanup.callback(method(link, 2), link)
        method(link, 0, ptr, ptr)(link, ct.byref(iid_persist), ct.byref(file))
        cleanup.callback(method(file, 2), file)
        if target is not None:
            method(link, 20, wide)(link, str(target))         # SetPath
            method(link, 9, wide)(link, str(target.parent))   # SetWorkingDirectory
            method(link, 7, wide)(link, TITLE)                # SetDescription
            method(link, 17, wide, number)(link, str(target), 0)  # Embedded icon
            method(file, 6, wide, number)(file, str(path), 1)  # Save
            return
        method(file, 5, wide, number)(file, str(path), 0)      # Load, read-only
        dest, args = ct.create_unicode_buffer(32768), ct.create_unicode_buffer(32768)
        method(link, 3, wide, number, ptr, number)(link, dest, len(dest), None, 4)  # RAWPATH
        method(link, 10, wide, number)(link, args, len(args))
        return Path(dest.value) if dest.value and not args.value else None


def require_idle(program):
    """Probe the installed file for exclusive write access without changing it."""
    if sys.platform != "win32":
        return
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.restype = ct.c_void_p
    # GENERIC_WRITE, no sharing, OPEN_EXISTING. Never truncate, kill or unlock.
    handle = open_file(str(program), 0x40000000, 0, None, 3, 0, None)
    if handle == ct.c_void_p(-1).value:
        raise InstallError(f"程序正在运行、被占用或不可写。\n请先退出已安装的潮汐模拟盘和 Agent，再重试。\n\n{program}")
    kernel.CloseHandle(ct.c_void_p(handle))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def reject_redirect(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise InstallError(f"目标包含链接或重定向，已停止安装。\n\n{path}")


def legacy_shortcut(loc, link):
    """Only migrate a shortcut created by our verified, older HTTP launcher."""
    folder = loc.root.parent / "TidePaper"
    binary = folder / "Tide.exe"
    record = folder / "Tide.install.json"
    for item in (folder, binary, record, link):
        reject_redirect(item)
    if not record.is_file() or not binary.is_file() or shell_link(link) != binary:
        return False
    try:
        receipt = json.loads(record.read_text(encoding="utf-8"))
    except ValueError:
        return False
    return (isinstance(receipt, dict) and receipt.get("product") == LEGACY_PRODUCT
            and receipt.get("sha256") == digest(binary))


def check_existing(loc):
    known = {}
    for path in (loc.root, loc.exe, loc.receipt, loc.root / "local", *loc.links):
        reject_redirect(path)
    if loc.root.exists() and not loc.root.is_dir():
        raise InstallError(f"存在同名文件，无法创建安装目录。\n\n{loc.root}")
    if (loc.root / "local").exists() and not (loc.root / "local").is_dir():
        raise InstallError("账户目录已被同名文件占用，请检查安装目录中的 local。")
    previous = None
    if loc.receipt.is_file():
        receipt_data = loc.receipt.read_bytes()
        try:
            previous = json.loads(receipt_data.decode("utf-8"))
        except ValueError:
            pass
        if not isinstance(previous, dict) or previous.get("product") != PRODUCT:
            raise InstallError(f"安装记录无法识别，已停止安装。\n\n{loc.receipt}")
        known[loc.receipt] = hashlib.sha256(receipt_data).hexdigest()
    elif loc.root.exists() and any(loc.root.iterdir()):
        raise InstallError(f"同名目录已有内容且缺少安装记录，不会覆盖。\n\n{loc.root}")
    if loc.exe.exists():
        if not previous or not loc.exe.is_file() or digest(loc.exe) != previous.get("sha256"):
            raise InstallError(f"已有程序与安装记录不符，不会覆盖。\n\n{loc.exe}")
        require_idle(loc.exe)
        known[loc.exe] = previous["sha256"]
    for link in loc.links:
        if link.exists():
            try:
                ours = previous and link.is_file() and shell_link(link) == loc.exe
                if not ours and link.is_file() and legacy_shortcut(loc, link):
                    known[link] = digest(link)
                    ours = True
            except OSError:
                ours = False
            if not ours:
                raise InstallError(f"发现其他同名快捷方式，不会覆盖。\n请先自行重命名该快捷方式。\n\n{link}")
    return known


def install(payload, loc):
    """Install or update. Never copy, migrate, open or delete account files."""
    if not payload.is_file():
        raise InstallError("安装包缺少 Tide.exe，请重新获取完整安装包。")
    with payload.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise InstallError("安装包中的程序格式无效。")
    known = check_existing(loc)
    loc.root.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=loc.root, prefix=".tide-") as staging, ExitStack() as undo:
        stage = Path(staging)
        candidate = stage / "Tide.exe"
        shutil.copyfile(payload, candidate)
        checksum = digest(payload)
        if checksum != digest(candidate):
            raise InstallError("程序复制校验失败，请重新安装。")
        (stage / loc.receipt.name).write_text(
            json.dumps({"product": PRODUCT, "sha256": checksum}), encoding="utf-8")
        # Keep backups until the program, receipt and both links are in place.
        for path in (loc.exe, loc.receipt):
            new = stage / path.name
            reject_redirect(path)
            if path in known:
                old = stage / (path.name + ".previous")
                shutil.copyfile(path, old)
                if digest(old) != known[path]:
                    raise InstallError(f"安装期间文件已改变，请重试。\n\n{path}")
                os.replace(new, path)
                undo.callback(os.replace, old, path)
            else:
                if path.exists():
                    raise InstallError(f"安装时发现新的同名文件，已停止安装。\n\n{path}")
                new.rename(path)  # Windows refuses a destination that appeared meanwhile.
                undo.callback(path.unlink, missing_ok=True)
        for link in loc.links:
            if link in known or not link.exists():
                # Stage on the same volume, including for redirected desktops.
                with TemporaryDirectory(dir=link.parent, prefix=".tide-") as folder:
                    tmp = Path(folder) / link.name
                    shell_link(tmp, loc.exe)
                    if link in known:
                        backup = stage / ("old-" + str(loc.links.index(link)) + ".lnk")
                        reject_redirect(link)
                        shutil.copyfile(link, backup)
                        if digest(backup) != known[link] or digest(link) != known[link]:
                            raise InstallError("安装期间快捷方式已改变，已停止更新。")
                        os.replace(tmp, link)
                        undo.callback(shutil.copyfile, backup, link)
                    else:
                        tmp.rename(link)
                        undo.callback(link.unlink, missing_ok=True)
        undo.pop_all()


def message(text, *, ask=False, error=False):
    flags = 0x10 if error else 0x40
    if ask:
        flags |= 0x04  # MB_YESNO
    return ct.windll.user32.MessageBoxW(None, text, TITLE + " · 当前用户安装", flags) == 6


def launch(loc):
    if getattr(sys, "frozen", False):
        ct.windll.kernel32.SetDllDirectoryW(None)
    subprocess.Popen([str(loc.exe)], cwd=loc.root,
                     env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})


def run_setup(payload, loc):
    paths = f"程序\n{loc.exe}\n\n默认账户目录\n{loc.root / 'local'}"
    if not message(f"为当前用户安装或更新潮汐模拟盘原生桌面版？\n\n{paths}\n\n"
                   "将在桌面和开始菜单创建或更新本程序的快捷方式。保留原生版账户，"
                   "不会导入网页版或便携版数据。无需浏览器。", ask=True):
        return
    install(payload, loc)
    if message(f"安装成功。现在打开潮汐模拟盘桌面客户端吗？\n\n{paths}", ask=True):
        try:
            launch(loc)
        except OSError as exc:
            message(f"已安装，但未能启动。请尝试从桌面快捷方式打开。\n\n{exc}", error=True)


def main():
    if sys.platform != "win32":
        raise SystemExit("此安装器仅适用于 Windows。")
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    try:
        run_setup(root / "Tide.exe", user_locations())
    except (InstallError, OSError) as exc:
        message(f"安装未完成。\n\n{exc}", error=True)


if __name__ == "__main__":
    main()
