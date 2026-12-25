import base64
import ctypes
import io
import re
import sys
import threading
import unittest
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image

from airclip import clipboard
from airclip.config import Settings
from airclip.network import TransferError


class ClipboardHelperTest(unittest.TestCase):
    def setUp(self):
        clipboard.clear_clipboard_cache()

    def test_read_image_first(self):
        img = Image.new("RGB", (4, 4), (10, 20, 30))
        with patch.object(clipboard.ImageGrab, "grabclipboard", return_value=img), \
                patch.object(clipboard.pyperclip, "paste", return_value="ignored"):
            payload = clipboard.read_clipboard()
        self.assertEqual(payload["type"], "image")
        raw = base64.b64decode(payload["data"], validate=True)
        self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_read_text_and_empty(self):
        with patch.object(clipboard.ImageGrab, "grabclipboard", return_value=None), \
                patch.object(clipboard.pyperclip, "paste", return_value="hello"):
            self.assertEqual(clipboard.read_clipboard(), {"type": "text", "data": "hello"})

        with patch.object(clipboard.ImageGrab, "grabclipboard", return_value=["C:/file.png"]), \
                patch.object(clipboard.pyperclip, "paste", return_value=""):
            self.assertEqual(clipboard.read_clipboard(), {"type": "empty", "data": ""})

    def test_sequence_cache_and_native_image_reader(self):
        seq = [10]
        reader = Mock(side_effect=[b"\x89PNG\r\n\x1a\nfake", b"\x89PNG\r\n\x1a\nsecond"])
        first = clipboard.read_clipboard(sequence_fn=lambda: seq[0], image_reader=reader)
        second = clipboard.read_clipboard(sequence_fn=lambda: seq[0], image_reader=reader)
        self.assertEqual(first, second)
        self.assertEqual(reader.call_count, 1)
        seq[0] = 11
        third = clipboard.read_clipboard(sequence_fn=lambda: seq[0], image_reader=reader)
        self.assertNotEqual(first, third)
        self.assertEqual(reader.call_count, 2)

    def test_png_conversions_and_thumbnail(self):
        buf = io.BytesIO()
        Image.new("RGBA", (60, 30), (255, 0, 0, 128)).save(buf, format="PNG")
        png = buf.getvalue()
        with Image.open(io.BytesIO(png)) as opened:
            self.assertEqual(clipboard.image_to_png_bytes(opened), png)
        dib = clipboard.png_bytes_to_dib_bytes(png)
        self.assertFalse(dib.startswith(b"BM"))
        self.assertGreater(len(dib), 40)
        tiff = clipboard.png_bytes_to_tiff_bytes(png)
        self.assertTrue(tiff[:2] in (b"II", b"MM"))
        w, h, thumb = clipboard.inspect_png_image(png)
        self.assertEqual((w, h), (60, 30))
        self.assertTrue(thumb.startswith("data:image/png;base64,"))
        big_buf = io.BytesIO()
        Image.new("RGB", (1600, 800), (10, 80, 160)).save(big_buf, format="PNG")
        preview = clipboard.make_preview_data_url(big_buf.getvalue(), max_side=400)
        self.assertTrue(preview.startswith("data:image/png;base64,"))
        with Image.open(io.BytesIO(base64.b64decode(preview.split(",", 1)[1]))) as prev_img:
            self.assertLessEqual(max(prev_img.size), 400)


@unittest.skipUnless(sys.platform == "win32", "Win32")
class NativeInputTest(unittest.TestCase):
    def test_input_size_and_order(self):
        from airclip import windows
        with patch.object(windows, "send", return_value=4) as send:
            windows._send_ctrl_v()
        length, batch, size = send.call_args.args
        self.assertEqual(length, 4)
        self.assertEqual(size, 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
        self.assertEqual([(i.type, i.data.keyboard.vk, i.data.keyboard.flags) for i in batch],
                         [(1, 17, 0), (1, 86, 0), (1, 86, 2), (1, 17, 2)])

    def test_focus_changed(self):
        from airclip import windows
        with patch.object(windows, "_send_ctrl_v") as send, \
                patch.object(windows, "foreground", return_value=1), \
                patch.object(windows, "_target", return_value=(1, 2, 4)), \
                patch.object(windows, "key_state", return_value=0):
            self.assertFalse(windows.Desktop.paste((1, 2, 3), False))
            self.assertFalse(windows.Desktop.paste((2, 2, 4), True))
            send.assert_not_called()
            self.assertTrue(windows.Desktop.paste((1, 2, 4), False))
            send.assert_called_once()

    def test_copy_image_payload_calls_clipboard_writer(self):
        from airclip import windows
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), (0, 255, 0)).save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        with patch.object(windows, "_set_clipboard_image") as writer:
            windows.Desktop.copy({"type": "image", "data": b64})
        writer.assert_called_once()
        png_arg, dib_arg = writer.call_args.args
        self.assertEqual(png_arg, buf.getvalue())
        self.assertGreater(len(dib_arg), 40)


@unittest.skipUnless(sys.platform in ("win32", "darwin"), "desktop platforms")
class PasteTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from airclip.app import App, Bridge
        self.app = App.__new__(App)
        self.app.config = SimpleNamespace(settings=Settings(pin="123456"))
        self.app.desktop = Mock()
        self.app.tray = Mock()
        self.app.quitting = False
        self.app._history_lock = threading.Lock()
        self.app._history = []
        self.app._history_seq = 0
        self.app.update_info = None
        self.app.updating = False
        self.app.warning = ""
        self.app.accessibility_missing = False
        self.app._access_stop = threading.Event()
        self.app.state = {"local": {"name": "PC"}, "paired": None, "peers": [], "online": False, "latency": None, "notice": ""}
        self.app.network = SimpleNamespace(
            fetch=AsyncMock(return_value={"type": "text", "data": "тест"}),
            identity=SimpleNamespace(trusted=SimpleNamespace(name="Mac")),
        )
        self.bridge = Bridge(self.app)

    async def test_auto_paste_and_history_journal(self):
        await self.app._receive(42, False)
        self.app.desktop.copy.assert_called_once_with({"type": "text", "data": "тест"})
        self.app.desktop.paste.assert_called_once_with(42, False)
        self.app.desktop.sound.assert_not_called()
        history = self.app.history_snapshot()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["direction"], "in")
        self.assertEqual(history[0]["peer"], "Mac")
        self.assertEqual(history[0]["summary"], "тест")
        self.bridge.copy_history(history[0]["id"])
        self.assertEqual(self.app.desktop.copy.call_count, 2)
        self.bridge.clear_history()
        self.assertEqual(self.app.history_snapshot(), [])

    async def test_auto_paste_image(self):
        buf = io.BytesIO()
        Image.new("RGBA", (12, 8), (1, 2, 3, 255)).save(buf, format="PNG")
        payload = {"type": "image", "data": base64.b64encode(buf.getvalue()).decode("ascii")}
        self.app.network.fetch.return_value = payload
        await self.app._receive(42, False)
        self.app.desktop.copy.assert_called_once_with(payload)
        self.app.desktop.paste.assert_called_once_with(42, False)
        history = self.app.history_snapshot()
        self.assertEqual(history[0]["summary"], "Изображение 12×8")
        self.assertTrue(history[0]["thumb"].startswith("data:image/png;base64,"))
        self.assertNotIn("payload", history[0])
        self.assertNotIn("preview", history[0])
        detail = self.bridge.history_detail(history[0]["id"])
        self.assertEqual(detail["kind"], "image")
        self.assertTrue(detail["preview"].startswith("data:image/png;base64,"))
        with patch("airclip.app.os.startfile", create=True) as startfile, \
                patch("airclip.app.subprocess.Popen") as popen:
            self.bridge.open_history_item(history[0]["id"])
            self.assertTrue(startfile.called or popen.called)

    async def test_copy_only_with_audio(self):
        self.app.config.settings = Settings(auto_paste=False, sound=True, pin="123456")
        await self.app._receive(42, True)
        self.app.desktop.copy.assert_called_once_with({"type": "text", "data": "тест"})
        self.app.desktop.paste.assert_not_called()
        self.app.desktop.sound.assert_called_once()

    def test_no_duplicate_html_ids(self):
        from airclip.app import settings_html
        html = settings_html()
        ids = re.findall(r'id="([^"]+)"', html)
        dups = [k for k, v in Counter(ids).items() if v > 1]
        self.assertEqual(dups, [])

    def test_macos_accessibility_state_and_auto_rebind(self):
        import airclip.app as app_mod
        self.app.self_test = False
        self.app.warning = "Разрешите универсальный доступ"
        self.app.desktop.accessibility_granted.return_value = False
        with patch.object(app_mod, "MAC", True):
            self.app.refresh_accessibility()
            st = self.bridge.state()
            self.assertTrue(st["accessibility_missing"])
            # state() must not poll AXIsProcessTrusted repeatedly.
            self.assertEqual(self.app.desktop.accessibility_granted.call_count, 1)
            with patch.object(self.app, "watch_accessibility_briefly") as watch:
                self.bridge.open_accessibility()
            watch.assert_called_once()
            self.app.desktop.open_accessibility_settings.assert_called_once()

            with patch.object(self.app, "watch_accessibility_briefly") as watch:
                self.bridge.reset_accessibility()
            watch.assert_called_once()
            self.app.desktop.reset_and_prompt_accessibility.assert_called_once()
            self.app.desktop.accessibility_granted.return_value = True
            st2 = self.bridge.recheck_accessibility()
            self.assertFalse(st2["accessibility_missing"])
            self.app.desktop.bind.assert_called_once_with(self.app.config.settings.hotkey)
            self.assertEqual(self.app.warning, "")

    async def test_successful_paste_clears_accessibility_banner(self):
        import airclip.app as app_mod
        self.app.self_test = False
        self.app.accessibility_missing = True
        self.app.desktop.paste.return_value = True
        self.app.desktop.accessibility_granted.return_value = True
        with patch.object(app_mod, "MAC", True):
            await self.app._receive(42, False)
        self.assertFalse(self.app.accessibility_missing)

    def test_pair_with_pin_and_copy_pin(self):
        self.app.config = SimpleNamespace(settings=Settings(pin="111111"), change=Mock())
        with patch.object(self.bridge, "_network_action", return_value={"ok": True}) as net_act:
            self.app.network.pair = Mock(return_value="coro")
            res = self.bridge.pair("uid1", "1234 5678 9012", "654321")
            self.assertEqual(res, {"ok": True})
            self.app.config.change.assert_called_once_with("pin", "654321", self.app.desktop.bind)
            self.app.network.pair.assert_called_once_with("uid1", "1234 5678 9012")
            net_act.assert_called_once_with("coro")

        copy_res = self.bridge.copy_pin("654321")
        self.app.desktop.copy.assert_called_with({"type": "text", "data": "654321"})
        self.assertEqual(copy_res["notice_toast"], "PIN скопирован в буфер")

    def test_macos_dock_reopen_delegate_and_show_deminiaturize(self):
        import airclip.app as app_mod

        class FakeBaseDelegate:
            @classmethod
            def alloc(cls):
                return cls()

            def init(self):
                return self

        fake_app = Mock()
        fake_app.delegate.return_value = None
        fake_native = Mock()
        fake_native.isMiniaturized.return_value = True
        self.app.self_test = False
        self.app.desktop.accessibility_granted.return_value = True
        self.app.window = SimpleNamespace(native=fake_native, show=Mock(), hide=Mock())
        self.app._app_delegate = None
        self.app._window_visible = False
        self.app._app_icon_image = None

        fake_appkit = SimpleNamespace(
            NSApplication=SimpleNamespace(sharedApplication=lambda: fake_app),
            NSApplicationActivationPolicyRegular=0,
            NSApplicationActivationPolicyAccessory=1,
            NSNormalWindowLevel=0,
            NSImage=SimpleNamespace(alloc=lambda: SimpleNamespace(initWithData_=lambda _b: "icon")),
        )
        fake_apphelper = SimpleNamespace(callAfter=lambda fn: fn())
        fake_cocoa = SimpleNamespace(BrowserView=SimpleNamespace(AppDelegate=FakeBaseDelegate))

        with patch.object(app_mod, "MAC", True), \
                patch.object(app_mod, "_REOPEN_DELEGATE_CLS", None), \
                patch.dict(sys.modules, {
                    "AppKit": fake_appkit,
                    "PyObjCTools": SimpleNamespace(AppHelper=fake_apphelper),
                    "webview.platforms.cocoa": fake_cocoa,
                }):
            self.app._install_reopen_delegate()
            self.assertIsNotNone(self.app._app_delegate)
            fake_app.setDelegate_.assert_called_once_with(self.app._app_delegate)
            fake_app.delegate.return_value = self.app._app_delegate

            # Installing again is a no-op while our delegate is active.
            self.app._install_reopen_delegate()
            self.assertEqual(fake_app.setDelegate_.call_count, 1)

            # Clicking the Dock icon switches to Regular, sets normal window behavior, restores, and focuses.
            handled = self.app._app_delegate.applicationShouldHandleReopen_hasVisibleWindows_(fake_app, False)
            self.assertFalse(handled)
            self.assertTrue(self.app._window_visible)
            fake_app.setActivationPolicy_.assert_called_with(0)
            fake_native.setLevel_.assert_called_with(0)
            fake_native.setHidesOnDeactivate_.assert_called_with(False)
            fake_native.deminiaturize_.assert_called_once_with(None)
            fake_native.makeKeyAndOrderFront_.assert_called_once_with(fake_native)
            fake_app.activateIgnoringOtherApps_.assert_called_once_with(True)

            # Hiding returns to Accessory mode and orders out the window.
            self.app.hide()
            self.assertFalse(self.app._window_visible)
            fake_native.orderOut_.assert_called_once_with(fake_native)
            fake_app.setActivationPolicy_.assert_called_with(1)

    async def test_no_overwrite_on_failure(self):
        self.app.network.fetch.side_effect = TransferError("Нет подключения")
        await self.app._receive(42, False)
        self.app.desktop.copy.assert_not_called()
        self.app.desktop.paste.assert_not_called()
        self.app.tray.notify.assert_called_once_with("Нет подключения")
