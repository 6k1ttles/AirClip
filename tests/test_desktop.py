import base64
import ctypes
import io
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image

from airclip import clipboard
from airclip.config import Settings
from airclip.network import TransferError


class ClipboardHelperTest(unittest.TestCase):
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

    def test_png_conversions(self):
        buf = io.BytesIO()
        Image.new("RGBA", (6, 6), (255, 0, 0, 128)).save(buf, format="PNG")
        png = buf.getvalue()
        dib = clipboard.png_bytes_to_dib_bytes(png)
        self.assertFalse(dib.startswith(b"BM"))
        self.assertGreater(len(dib), 40)
        tiff = clipboard.png_bytes_to_tiff_bytes(png)
        self.assertTrue(tiff[:2] in (b"II", b"MM"))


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
        from airclip.app import App
        self.app = App.__new__(App)
        self.app.config = SimpleNamespace(settings=Settings(pin="123456"))
        self.app.desktop = Mock()
        self.app.tray = Mock()
        self.app.quitting = False
        self.app.network = SimpleNamespace(fetch=AsyncMock(return_value={"type": "text", "data": "тест"}))

    async def test_auto_paste(self):
        await self.app._receive(42, False)
        self.app.desktop.copy.assert_called_once_with({"type": "text", "data": "тест"})
        self.app.desktop.paste.assert_called_once_with(42, False)
        self.app.desktop.sound.assert_not_called()

    async def test_auto_paste_image(self):
        payload = {"type": "image", "data": "AAAA"}
        self.app.network.fetch.return_value = payload
        await self.app._receive(42, False)
        self.app.desktop.copy.assert_called_once_with(payload)
        self.app.desktop.paste.assert_called_once_with(42, False)

    async def test_copy_only_with_audio(self):
        self.app.config.settings = Settings(auto_paste=False, sound=True, pin="123456")
        await self.app._receive(42, True)
        self.app.desktop.copy.assert_called_once_with({"type": "text", "data": "тест"})
        self.app.desktop.paste.assert_not_called()
        self.app.desktop.sound.assert_called_once()

    async def test_no_overwrite_on_failure(self):
        self.app.network.fetch.side_effect = TransferError("Нет подключения")
        await self.app._receive(42, False)
        self.app.desktop.copy.assert_not_called()
        self.app.desktop.paste.assert_not_called()
        self.app.tray.notify.assert_called_once_with("Нет подключения")
