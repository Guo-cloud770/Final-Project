"""Compatibility entry for the original project shortcut. Opens only the native client."""
from pathlib import Path
import ctypes
import json
import os
import subprocess

from windows_install import PRODUCT, digest, reject_redirect


def open_window():
    installed = Path(os.environ["LOCALAPPDATA"]) / "TidePaperDesktop"
    record = installed / "Tide.install.json"
    if record.is_file():
        target = installed / "Tide.exe"
        for item in (installed, record, target):
            reject_redirect(item)
        receipt = json.loads(record.read_bytes())
        if receipt.get("product") != PRODUCT or receipt.get("sha256") != digest(target):
            raise RuntimeError("客户端与安装记录不符，请核对安装文件。")
        subprocess.Popen([str(target)], cwd=installed)
    else:
        from desktop import main
        main()


if __name__ == "__main__":
    try:
        open_window()
    except Exception as error:
        ctypes.windll.user32.MessageBoxW(None,str(error),"潮汐模拟盘",0x10)
