from __future__ import annotations

import asyncio
import logging
import socket
import threading
from dataclasses import asdict
from pathlib import Path

import webview

from . import __version__
from .config import Config, DEFAULT_HOTKEY, MAC
from .identity import Identity
from .network import Network, TransferError
from .tray import Tray

if MAC:
    from .macos import Desktop
else:
    from .windows import Desktop

log = logging.getLogger(__name__)


def settings_html() -> str:
    ui = Path(__file__).parent / "ui"
    html = (ui / "index.html").read_text(encoding="utf-8")
    return (html.replace("/* CSS */", (ui / "style.css").read_text(encoding="utf-8"))
            .replace("/* JS */", (ui / "app.js").read_text(encoding="utf-8")))


class Bridge:
    """Only these public methods are exposed to the embedded local UI."""

    def __init__(self, app):
        self._app = app

    def state(self):
        app = self._app
        return dict(app.state, settings=asdict(app.config.settings), version=__version__,
                    default_hotkey=DEFAULT_HOTKEY, warning=app.warning)

    def change(self, field, value):
        app = self._app
        try:
            app.config.change(field, value, app.desktop.bind)
            if field == "hotkey":
                app.warning = ""
        except ValueError as exc:
            return {"error": str(exc)}
        except OSError:
            return {"error": "Не удалось сохранить настройку. Проверьте права доступа."}
        return self.state()

    def pair(self, uid, code):
        if not isinstance(uid, str) or not isinstance(code, str):
            return {"error": "Выберите устройство."}
        return self._network_action(self._app.network.pair(uid, code))

    def forget(self):
        return self._network_action(self._app.network.forget())

    def _network_action(self, action):
        try:
            asyncio.run_coroutine_threadsafe(action, self._app.loop).result(timeout=4)
        except ValueError as exc:
            return {"error": str(exc)}
        except (RuntimeError, OSError):
            return {"error": "Не удалось изменить подключение."}
        return self.state()

    def hide(self):
        self._app.hide()


class App:
    def __init__(self, directory: Path, background=False, self_test=False):
        self.self_test = self_test
        self.config = Config(directory)
        self.warning = ""
        self.quitting = False
        self.transferring = False
        self.loop = asyncio.new_event_loop()
        self.stopping = asyncio.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True, name="AirClip LAN")
        name = socket.gethostname().removesuffix(".local")[:64] or "AirClip"
        identity = Identity(directory, name, "macOS" if MAC else "Windows")
        reader = (lambda: {"type": "text", "data": "AirClip"}) if self_test else Desktop.read
        self.network = Network(identity, reader, self._status, get_pin=lambda: self.config.settings.pin)
        self.state = self.network.snapshot()
        self.bridge = Bridge(self)
        self.tray = Tray(self.manual, self.show, self.quit)
        self.window = webview.create_window(
            "AirClip", html=settings_html(), js_api=self.bridge,
            width=400, height=570, min_size=(400, 570), resizable=False,
            frameless=True, easy_drag=False, shadow=True, hidden=background,
            background_color="#10131C", zoomable=False, text_select=False,
        )
        self.window.events.closing += self._on_close
        if MAC:
            self.window.events.before_show += self._accessory

    @staticmethod
    def _accessory():
        import AppKit
        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)

    def _on_close(self):
        if not self.quitting:
            self.hide()
            return False
        return True

    def _status(self, state):
        self.state = state
        self.tray.update(state)

    async def _run_network(self):
        try:
            if self.self_test:
                await self.network.start("127.0.0.1", advertise=False)
            else:
                await self.network.start()
        except Exception:
            log.exception("Failed to start network")
            self.state = dict(self.state, notice="Не удалось запустить сетевой сервер.")
        await self.stopping.wait()
        if self.transferring:
            self.transfer.cancel()
            await asyncio.gather(self.transfer, return_exceptions=True)
        await self.network.close()

    def _serve(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._run_network())
        finally:
            self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            self.loop.run_until_complete(self.loop.shutdown_default_executor())
            self.loop.close()

    def show(self):
        self.window.show()

    def hide(self):
        self.window.hide()

    def quit(self):
        self.quitting = True
        self.window.destroy()

    def manual(self):
        self.trigger(self.desktop.menu_target(), manual=True)

    def trigger(self, target, manual=False):
        # A shortcut typed into our own settings editor must not fetch text.
        if not self.quitting and (manual or target is not None):
            self.loop.call_soon_threadsafe(self._schedule, target, manual)

    def _schedule(self, target, manual):
        if not self.transferring and not self.quitting:
            self.transferring = True
            self.transfer = asyncio.create_task(self._receive(target, manual))

    async def _receive(self, target, manual):
        try:
            payload = await self.network.fetch()
            if self.quitting:
                return
            await asyncio.to_thread(self.desktop.copy, payload)
            settings = self.config.settings
            if settings.sound:
                try:
                    self.desktop.sound()
                except Exception:
                    log.warning("Confirmation sound unavailable")
            if settings.auto_paste and not self.quitting:
                try:
                    pasted = await asyncio.to_thread(self.desktop.paste, target, manual)
                except OSError:
                    pasted = False
                if not pasted:
                    if payload.get("type") == "image":
                        raise TransferError("Изображение скопировано. Вставьте его вручную в нужное поле.")
                    raise TransferError("Текст скопирован. Вставьте его вручную в нужное поле.")
        except TransferError as exc:
            self.tray.notify(str(exc))
        except Exception:
            # Clipboard data and exception strings are never sent to the log.
            self.tray.notify("Не удалось обновить буфер обмена.")
        finally:
            self.transferring = False

    def run(self):
        self.desktop = Desktop(self.trigger)
        try:
            if not self.self_test:
                try:
                    self.desktop.bind(self.config.settings.hotkey)
                except (ValueError, OSError) as exc:
                    self.warning = str(exc)
            self.tray.start()
            self.thread.start()
            webview.settings["ALLOW_FILE_URLS"] = False
            webview.settings["SHOW_DEFAULT_MENUS"] = False
            webview.start(gui="cocoa" if MAC else "edgechromium")
        finally:
            self.quitting = True
            self.desktop.stop()
            self.tray.stop()
            if self.thread.is_alive():
                self.loop.call_soon_threadsafe(self.stopping.set)
                self.thread.join(timeout=6)
