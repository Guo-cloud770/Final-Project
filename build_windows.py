"""Use --classroom to build a separate pair of test-signed Windows executables."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--classroom",action="store_true",help="使用当前用户的课程测试证书，输出到 dist/classroom")
    parser.add_argument("--personal",action="store_true",help="仅供本机重装，包含当前 Windows 用户加密的行情快照")
    args = parser.parse_args()
    if args.personal and not args.classroom:
        parser.error("--personal 需配合 --classroom 在隔离目录中构建")
    root = Path(__file__).resolve().parent
    if sys.platform != "win32" or sys.maxsize < 2**32:
        raise SystemExit("请在 64 位 Windows Python 上构建。")
    with TemporaryDirectory(prefix="tide-") as temp:
        output = Path(temp)/"release" if args.classroom else root
        setup_dir = output if args.classroom else root/"packages"
        setup_name = "Tide-Windows-x64"
        if args.classroom:
            import classroom_signing as signing
            cert = signing.identity()
            setup_name = Path(signing.INSTALLER).stem
        extra = []
        if args.personal:
            import personal_build
            extra = ["--add-data",str(personal_build.capture(temp))+":data"]
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noconfirm",
            "--log-level", "WARN", "--name", "Tide", "--icon", str(root / "Tide.ico"),
            "--workpath", temp, "--specpath", temp, "--distpath", str(output),
            "--add-data", str(root / "static" / "icon-192.png") + ":static",
            "--exclude-module", "PySide6.QtWebEngineWidgets",
            "--exclude-module", "PySide6.QtWebEngineCore",
            "--exclude-module", "PySide6.QtQml",
            "--exclude-module", "PySide6.QtQuick",
            "--add-data", str(root / "data" / "*.json.gz") + ":data",
            *extra,
            str(root / "desktop.py"),
        ], check=True, cwd=root)
        if args.classroom:
            program_report = signing.sign(output/"Tide.exe",cert)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noconfirm",
            "--log-level", "WARN", "--name", setup_name, "--icon", str(root / "Tide.ico"),
            "--workpath", temp, "--specpath", temp, "--distpath", str(setup_dir),
            "--add-data", str(output / "Tide.exe") + ":.",
            str(root / "windows_install.py"),
        ], check=True, cwd=root)
        if args.classroom:
            setup_report = signing.sign(setup_dir/signing.INSTALLER,cert)
            signing.publish(root,output,cert,[program_report,setup_report],personal=args.personal)


if __name__ == "__main__":
    main()
