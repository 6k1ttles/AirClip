from __future__ import annotations

import json
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from airclip import config
from airclip.config import Config, Settings, normalize_hotkey, normalize_pin
from airclip.icon import icon
from main import single_instance


class SettingsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_shortcut_format(self):
        self.assertEqual(normalize_hotkey("Alt+Ctrl+V", False), "Ctrl+Alt+V")
        self.assertEqual(normalize_hotkey("Option+Cmd+V", True), "Cmd+Option+V")
        for value in ["Ctrl+V", "Shift+B", "Ctrl+Ctrl+J", "Ctrl+Alt+", "V",
                      "Ctrl+Alt+A+B", "Ctrl+F13", "Alt+Ф", "Cmd+V"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_hotkey(value, False)
        with self.assertRaises(ValueError):
            normalize_hotkey("Cmd+V", True)

    def test_pin_generation_and_validation(self):
        c = Config(self.root)
        self.assertRegex(c.settings.pin, r"^\d{6}$")
        self.assertEqual(Config(self.root).settings.pin, c.settings.pin)
        self.assertEqual(normalize_pin("  secret-123  "), "secret-123")
        for bad in ["", "123", "has space", "a\nb", "x" * 65]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_pin(bad)

    def test_legacy_config_gets_generated_pin(self):
        (self.root / "config.json").write_text(
            json.dumps({"hotkey": "Ctrl+Alt+V", "auto_paste": True, "autostart": False, "sound": True}),
            encoding="utf-8",
        )
        c = Config(self.root)
        self.assertTrue(c.settings.sound)
        self.assertRegex(c.settings.pin, r"^\d{6}$")
        saved = json.loads((self.root / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["pin"], c.settings.pin)

    def test_persistence_validation_and_collision(self):
        c = Config(self.root)
        default_pin = c.settings.pin
        self.assertEqual(c.settings, Settings(pin=default_pin))
        bind = Mock()
        c.change("auto_paste", False, bind)
        c.change("sound", True, bind)
        c.change("pin", "998877", bind)
        c.change("hotkey", "Ctrl+Shift+K", bind)
        bind.assert_called_once_with("Ctrl+Shift+K")
        bind.side_effect = ValueError("reserved")
        with self.assertRaises(ValueError):
            c.change("hotkey", "Ctrl+Shift+L", bind)
        self.assertEqual(Config(self.root).settings, Settings("Ctrl+Shift+K", False, False, True, "998877"))
        with self.assertRaises(ValueError):
            c.change("autostart", "true", bind)
        with self.assertRaises(ValueError):
            c.change("unknown", True, bind)

    def test_config_error_and_rollback(self):
        c = Config(self.root)
        c.path.write_text("invalid json", encoding="utf-8")
        c = Config(self.root)
        self.assertRegex(c.settings.pin, r"^\d{6}$")
        self.assertTrue((self.root / "config.invalid.json").exists())
        with patch.object(c, "_write", side_effect=PermissionError), patch.object(config, "set_autostart") as os_start:
            with self.assertRaises(PermissionError):
                c.change("autostart", True, Mock())
            self.assertEqual([x.args[0] for x in os_start.call_args_list], [True, False])
        self.assertFalse(json.loads(c.path.read_text())["autostart"])

    def test_launch_agent(self):
        args = ["/Applications/My Apps/AirClip.app/Contents/MacOS/AirClip", "--background"]
        with patch.object(config, "MAC", True), patch.object(Path, "home", return_value=self.root), \
                patch.object(config, "launch_args", return_value=args):
            config.set_autostart(True)
            path = self.root / "Library" / "LaunchAgents" / "local.airclip.desktop.plist"
            entry = plistlib.loads(path.read_bytes())
            self.assertEqual(entry["ProgramArguments"], args)
            self.assertTrue(entry["RunAtLoad"])
            config.set_autostart(False)
            self.assertFalse(path.exists())

    def test_registry_mock(self):
        registry = MagicMock()
        key = registry.CreateKeyEx.return_value.__enter__.return_value
        with patch.object(config, "MAC", False), patch.dict(sys.modules, {"winreg": registry}), \
                patch.object(config, "launch_args", return_value=[r"C:\My Apps\AirClip.exe", "--background"]):
            config.set_autostart(True)
            registry.SetValueEx.assert_called_once_with(
                key, "AirClip", 0, registry.REG_SZ, r'"C:\My Apps\AirClip.exe" --background'
            )
            config.set_autostart(False)
            registry.DeleteValue.assert_called_once_with(key, "AirClip")

    @unittest.skipUnless(sys.platform in ("win32", "darwin"), "native file lock")
    def test_single_instance(self):
        with single_instance(self.root, False) as first, single_instance(self.root, False) as second:
            self.assertIsNotNone(first)
            self.assertIsNone(second)
        with single_instance(self.root, True) as third:
            self.assertIsNotNone(third)

    def test_icons(self):
        template = icon(64, template=True)
        self.assertEqual(template.getextrema(), ((0, 0), (0, 0), (0, 0), (0, 255)))
        self.assertEqual(icon(32).size, (32, 32))
