"""Exercise only temporary simulated macOS / Linux home directories, never OS application lists."""

import importlib.util
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("tide_launcher", ROOT / "platform" / "launcher.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "用户's tide 80%"
        self.source = self.tmp / "release"
        for folder in ("static", "platform", "data", "local"):
            (self.source / folder).mkdir(parents=True)
        for module in launcher.MODULES:
            (self.source / module).write_text("# placeholder")
        for item in launcher.LAUNCHERS:
            shutil.copyfile(ROOT / "platform" / item, self.source / "platform" / item)
        for item in launcher.DATA:
            (self.source / "data" / item).write_bytes(b"placeholder")
        for name in ("index.html", "sw.js", "manifest.webmanifest", "style.css", "logo.svg"):
            (self.source / "static" / name).write_text("asset")
        for excluded in ("local/paper.db", "local/local.key", "unrelated.py", "data/private.json",
                         "static/private.txt", ".env"):
            (self.source / excluded).write_text("not part of the app")
        # Header fixture only. The installer wraps PNG data without editing pixels.
        self.icon = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", 512, 512)
        (self.source / "static" / "icon-512.png").write_bytes(self.icon)

    def test_linux_install_runtime_update_and_remove(self):
        data_home = self.home / "alternate storage"
        layout = launcher.locations("linux", self.home, data_home)
        self.assertEqual(layout.program, data_home / "tide-paper" / "program")
        self.assertEqual(launcher.locations("linux", self.home, "relative").program,
                         self.home / ".local/share/tide-paper/program")
        runtime = self.source / "runtime/python/bin"
        runtime.mkdir(parents=True)
        (runtime / "python3").write_bytes(b"interpreter fixture")
        launcher.install(self.source, layout)
        desktop = layout.shortcut.read_text(encoding="utf-8")
        self.assertIn("Terminal=true", desktop)
        self.assertIn("Exec=/bin/sh ", desktop)
        self.assertIn("80%%", desktop)
        self.assertIn("icon-512.png", desktop)
        for item in ("app.py", "distribution.py", "platform/uninstall.sh", "runtime/python/bin/python3",
                     "static/index.html", "static/manifest.webmanifest", "static/sw.js"):
            self.assertTrue((layout.program / item).is_file())
        for item in ("local", ".env", "static/private.txt", "data/private.json", "unrelated.py"):
            self.assertFalse((layout.program / item).exists())
        layout.accounts.mkdir()
        db = layout.accounts / "paper.db"
        db.write_bytes(b"retained")
        (self.source / "app.py").write_text("# updated")
        launcher.install(self.source, layout)
        self.assertEqual((layout.program / "app.py").read_text(), "# updated")
        launcher.uninstall(layout)
        self.assertFalse(layout.shortcut.exists())
        self.assertFalse(layout.program.exists())
        self.assertEqual(db.read_bytes(), b"retained")

    def test_mac_application_structure_and_broken_update(self):
        layout = launcher.locations("darwin", self.home)
        launcher.install(self.source, layout)
        bundle = layout.shortcut / "Contents"
        metadata = plistlib.loads((bundle / "Info.plist").read_bytes())
        self.assertEqual(metadata["CFBundleIdentifier"], launcher.APP_ID)
        binary = bundle / "MacOS" / metadata["CFBundleExecutable"]
        line = binary.read_text(encoding="utf-8").splitlines()[1]
        self.assertEqual(shlex.split(line)[-1], str(layout.program / "platform" / "start.command"))
        icon = (bundle / "Resources" / metadata["CFBundleIconFile"]).read_bytes()
        self.assertEqual(icon[:4], b"icns")
        self.assertEqual(icon[16:], self.icon)
        (self.source / "app.py").unlink()
        with self.assertRaises(RuntimeError):
            launcher.install(self.source, layout)
        self.assertTrue((layout.program / "app.py").is_file())
        self.assertTrue(binary.is_file())
        launcher.uninstall(layout)
        self.assertFalse(layout.shortcut.exists())

    def test_unrelated_paths_never_overwritten(self):
        layout = launcher.locations("linux", self.home)
        layout.shortcut.parent.mkdir(parents=True)
        layout.shortcut.write_text("other app")
        with self.assertRaises(RuntimeError):
            launcher.install(self.source, layout)
        with self.assertRaises(RuntimeError):
            launcher.uninstall(layout)
        self.assertEqual(layout.shortcut.read_text(), "other app")
        self.assertFalse(layout.program.exists())

    def test_installed_modules_start_on_loopback_without_browser_or_external_network(self):
        layout = launcher.locations("linux", self.home)
        # Copy only the explicit program inputs, never a user's account directory.
        for name in launcher.MODULES:
            if (ROOT / name).exists():
                shutil.copyfile(ROOT / name, self.source / name)
        launcher.install(self.source, layout)
        code = """
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from runpy import run_path
import sys, threading, webbrowser
program, home = Path(sys.argv[1]), Path(sys.argv[2])
launch = run_path(str(program / 'platform' / 'launcher.py'))
layout = launch['locations']('linux', home)
sys.path.insert(0, str(program))
import http.server, market
urls = []
class SingleRequestServer(ThreadingHTTPServer):
    def serve_forever(self):
        assert self.server_address[0] == '127.0.0.1'
        result = []
        def probe():
            conn = HTTPConnection('127.0.0.1', self.server_port, timeout=3)
            conn.request('GET', '/api/health')
            result.append(json.loads(conn.getresponse().read()))
            conn.close()
        client = threading.Thread(target=probe)
        client.start()
        self.timeout = 3
        self.handle_request()
        client.join(4)
        assert result[0]['app'] == 'tide-paper'
webbrowser.open = urls.append
http.server.ThreadingHTTPServer = SingleRequestServer
market.warmup = lambda: None
launch['launch'](program, layout, ['--port', '0'])
import app
assert len(urls) == 1 and urls[0].startswith('http://127.0.0.1:')
assert app.DATA == layout.accounts
"""
        env = {**os.environ, "PAPER_OFFLINE": "1"}
        env.pop("PAPER_DATA", None)
        result = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(layout.program), str(self.home)],
                                cwd=layout.program, capture_output=True, timeout=12, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((layout.accounts / "paper.db").exists())
        self.assertTrue((layout.accounts / "local.key").exists())
        self.assertFalse((layout.program / "local").exists())

    def test_bootstrap_syntax_and_preserved_ca(self):
        shell = shutil.which("sh")
        if not shell:
            self.skipTest("POSIX shell unavailable")
        for name in launcher.LAUNCHERS:
            if name.endswith((".command", ".sh")):
                subprocess.run([shell, "-n", str(self.source / "platform" / name)], check=True, timeout=10)
        runtime = self.source / "runtime/python/bin"
        runtime.mkdir(parents=True)
        executable = runtime / "python3"
        executable.write_text('#!/bin/sh\nprintf "%s\\n" "$SSL_CERT_FILE"\n', newline="\n")
        executable.chmod(0o755)
        result = subprocess.run([shell, str(self.source / "platform/start.sh")], cwd=self.source,
                                capture_output=True, timeout=15,
                                env={**os.environ, "SSL_CERT_FILE": "ca-override.pem"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), b"ca-override.pem")
