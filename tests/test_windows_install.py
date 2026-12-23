"""Installer fixtures only. Nothing touches a real desktop or launches an app."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import windows_install as setup


def fake_link(path, target=None):
    if target is None:
        return Path(path.read_text(encoding="utf-8"))
    path.write_text(str(target), encoding="utf-8")


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.payload = root / "Tide.exe"
        self.payload.write_bytes(b"MZ: class fixture v1")
        self.loc = setup.Locations(root / "测试安装", root / "桌 面", root / "开始菜单")
        self.loc.desktop.mkdir()
        self.loc.programs.mkdir()
        self.links = patch.object(setup, "shell_link", side_effect=fake_link)
        self.links.start()
        self.addCleanup(self.links.stop)

    def install(self):
        setup.install(self.payload, self.loc)

    def test_upgrade_redirects_verified_web_links_only(self):
        legacy = self.loc.root.parent / "TidePaper"
        legacy.mkdir()
        binary = legacy / "Tide.exe"
        binary.write_bytes(b"MZ previous local web server")
        receipt = legacy / "Tide.install.json"
        receipt.write_text(json.dumps(dict(product=setup.LEGACY_PRODUCT, sha256=setup.digest(binary))))
        for link in self.loc.links:
            fake_link(link, binary)
        self.install()
        for link in self.loc.links:
            self.assertEqual(fake_link(link), self.loc.exe)
        self.assertEqual(binary.read_bytes(), b"MZ previous local web server")
        self.assertTrue(receipt.exists())

    def test_install_update_and_restore_missing_link(self):
        self.install()
        self.assertEqual(self.loc.exe.read_bytes(), self.payload.read_bytes())
        self.assertFalse((self.loc.root / "local").exists())
        accounts = self.loc.root / "local"
        accounts.mkdir()
        (accounts / "paper.db").write_bytes(b"account fixture")
        (accounts / "local.key").write_bytes(b"key fixture")
        self.loc.links[0].unlink()
        self.payload.write_bytes(b"MZ: class fixture v2")
        self.install()
        self.assertEqual(self.loc.exe.read_bytes(), self.payload.read_bytes())
        for link in self.loc.links:
            self.assertEqual(fake_link(link), self.loc.exe)
        self.assertEqual((accounts / "paper.db").read_bytes(), b"account fixture")
        self.assertEqual((accounts / "local.key").read_bytes(), b"key fixture")
        receipt = json.loads(self.loc.receipt.read_text(encoding="utf-8"))
        self.assertEqual(receipt["sha256"], setup.digest(self.loc.exe))

    def test_never_replace_foreign_program(self):
        self.loc.root.mkdir()
        self.loc.exe.write_bytes(b"different executable")
        with self.assertRaises(setup.InstallError):
            self.install()
        self.assertEqual(self.loc.exe.read_bytes(), b"different executable")
        self.assertFalse(self.loc.receipt.exists())
        self.assertFalse(any(p.exists() for p in self.loc.links))

    def test_never_overwrite_changed_installation(self):
        self.install()
        self.loc.exe.write_bytes(b"unrelated")
        with self.assertRaises(setup.InstallError):
            self.install()
        self.assertEqual(self.loc.exe.read_bytes(), b"unrelated")

    def test_collision_during_staging_does_not_replace_file(self):
        copy = setup.shutil.copyfile

        def concurrent_file(src, dest):
            copy(src, dest)
            self.loc.exe.write_bytes(b"new unrelated file")

        with patch.object(setup.shutil, "copyfile", side_effect=concurrent_file):
            with self.assertRaises(setup.InstallError):
                self.install()
        self.assertEqual(self.loc.exe.read_bytes(), b"new unrelated file")
        self.assertFalse(self.loc.receipt.exists())

    def test_never_overwrite_unrelated_shortcut(self):
        self.install()
        link = self.loc.links[0]
        other = self.loc.root.parent / "Another.exe"
        fake_link(link, other)
        self.payload.write_bytes(b"MZ: class fixture v2")
        with self.assertRaises(setup.InstallError):
            self.install()
        self.assertEqual(fake_link(link), other)
        self.assertNotEqual(self.loc.exe.read_bytes(), self.payload.read_bytes())

    def test_reject_invalid_receipt_and_payload(self):
        self.loc.root.mkdir()
        self.loc.receipt.write_bytes(b"not a receipt")
        with self.assertRaises(setup.InstallError):
            self.install()
        self.assertEqual(self.loc.receipt.read_bytes(), b"not a receipt")
        self.payload.write_bytes(b"corrupt")
        with self.assertRaisesRegex(setup.InstallError, "格式"):
            self.install()

    def test_rollback_when_start_menu_unavailable(self):
        def failing_link(path, target):
            if path.parent.parent == self.loc.programs:
                raise PermissionError("locked")
            fake_link(path, target)
        with patch.object(setup, "shell_link", side_effect=failing_link), self.assertRaises(PermissionError):
            self.install()
        self.assertFalse(any(p.exists() for p in (*self.loc.links, self.loc.exe, self.loc.receipt)))

    def test_failed_update_restores_program_and_receipt(self):
        self.install()
        previous = self.loc.receipt.read_bytes()
        self.payload.write_bytes(b"MZ: class fixture v2")
        for shortcut in self.loc.links:
            shortcut.unlink()
        with patch.object(setup, "shell_link", side_effect=OSError), self.assertRaises(OSError):
            self.install()
        self.assertEqual(self.loc.receipt.read_bytes(), previous)
        self.assertEqual(self.loc.exe.read_bytes(), b"MZ: class fixture v1")

    def test_cancel_has_no_side_effects(self):
        with patch.object(setup, "message", return_value=False) as prompts, \
             patch.object(setup, "launch") as launch:
            setup.run_setup(self.payload, self.loc)
        self.assertFalse(self.loc.root.exists())
        self.assertIn(str(self.loc.exe), prompts.call_args.args[0])
        self.assertIn(str(self.loc.root / "local"), prompts.call_args.args[0])
        launch.assert_not_called()

    def test_native_launch_is_independent_of_web_service(self):
        with patch.object(setup, "message", return_value=True) as prompt, \
             patch.object(setup, "launch") as launch, patch("socket.socket", side_effect=AssertionError):
            setup.run_setup(self.payload, self.loc)
        self.assertTrue(self.loc.exe.exists())
        self.assertNotIn("8765", prompt.call_args.args[0])
        launch.assert_called_once_with(self.loc)

    def test_launch_requires_separate_consent(self):
        with patch.object(setup, "message", side_effect=[True, False, True, True]), \
             patch.object(setup, "launch") as launch:
            setup.run_setup(self.payload, self.loc)
            launch.assert_not_called()
            setup.run_setup(self.payload, self.loc)
            launch.assert_called_once_with(self.loc)

    @unittest.skipUnless(sys.platform == "win32", "Windows file sharing semantics")
    def test_active_file_is_not_updated(self):
        self.install()
        self.payload.write_bytes(b"MZ: class fixture v2")
        with self.loc.exe.open("rb"), self.assertRaisesRegex(setup.InstallError, "被占用"):
            self.install()
        self.assertEqual(self.loc.exe.read_bytes(), b"MZ: class fixture v1")

    @unittest.skipUnless(sys.platform == "win32", "Windows native shell links")
    def test_windows_shortcuts_round_trip_in_temp_folder(self):
        self.links.stop()
        self.install()
        for shortcut in self.loc.links:
            self.assertEqual(setup.shell_link(shortcut), self.loc.exe)
        self.install()
        self.loc.links[0].write_bytes(b"foreign")
        with self.assertRaises(setup.InstallError):
            self.install()
        self.assertEqual(self.loc.links[0].read_bytes(), b"foreign")


if __name__ == "__main__":
    unittest.main()
