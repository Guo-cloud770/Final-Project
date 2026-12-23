"""Local-only installation portal. Only the five named release files are downloadable."""
from html import escape
from pathlib import Path
import json
import shutil
import sys

STATIC = Path(__file__).resolve().parent / "static"
PACKAGES = (Path(sys.executable).parent if getattr(sys, "frozen", False)
            else STATIC.parent) / "packages"
FILES = {
    "windows-x64":"Tide-Windows-x64.exe",
    "mac-arm64":"Tide-macOS-Apple-Silicon.tar.gz",
    "mac-x64":"Tide-macOS-Intel.tar.gz",
    "linux-x64":"Tide-Linux-x64.tar.gz",
    "linux-arm64":"Tide-Linux-arm64.tar.gz",
}


def package(name):
    if name not in FILES.values() or PACKAGES.is_symlink():
        return None
    path = PACKAGES / name
    if not path.is_file() or path.is_symlink() or path.resolve().parent != PACKAGES.resolve():
        return None
    return path


def catalog():
    result = {}
    for key, name in FILES.items():
        path = package(name)
        if path:
            result[key] = {"file":name, "size":path.stat().st_size}
    return result


def landing(standalone=False, control=""):
    document = (STATIC / "install.html").read_text("utf-8")
    document = document.replace("{{packages}}", escape(json.dumps(catalog()), quote=True))
    document = document.replace("{{control}}", "" if standalone else escape(control, quote=True))
    if standalone:
        document = (document.replace('/static/', 'static/')
                    .replace('<link rel="manifest" href="/app.webmanifest">', '')
                    .replace('href="/">打开模拟盘','href="#platforms">桌面版下载'))
    return document.encode("utf-8")


def download(handler, name):
    site = handler.headers.get("Sec-Fetch-Site")
    origin = handler.headers.get("Origin")
    host = handler.headers.get("Host")
    if site not in (None, "same-origin", "none") or origin not in (None, "http://"+host):
        return handler.respond(403, {"error":"请从本机安装页下载"})
    path = package(name)
    if not path:
        return handler.respond(404, {"error":"本机未附带该安装包"})
    with path.open("rb") as stream:
        handler.send_response(200)
        handler.send_header("Content-Type","application/octet-stream")
        handler.send_header("Content-Disposition",f'attachment; filename="{name}"')
        handler.send_header("Content-Length",str(path.stat().st_size))
        handler.send_header("Cache-Control","no-store")
        handler.send_header("X-Content-Type-Options","nosniff")
        handler.send_header("Cross-Origin-Resource-Policy","same-origin")
        handler.end_headers()
        shutil.copyfileobj(stream,handler.wfile,length=256*1024)
