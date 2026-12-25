from __future__ import annotations

import asyncio
import base64
import logging
import os
import socket
import subprocess
import tempfile
import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import webview

from . import __version__
from .clipboard import inspect_png_image, make_preview_data_url
from .config import Config, DEFAULT_HOTKEY, MAC
from .identity import Identity
from .network import Network, TransferError
from .tray import Tray
from .updater import check_latest_release, download_and_apply_update

if MAC:
    from .macos import Desktop
else:
    from .windows import Desktop

MAX_HISTORY_ITEMS = 20
MAX_HISTORY_BYTES = 48 * 1024 * 1024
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
        return dict(
            app.state,
            settings=asdict(app.config.settings),
            version=__version__,
            default_hotkey=DEFAULT_HOTKEY,
            warning=app.warning,
            accessibility_missing=app.accessibility_missing,
            history=app.history_snapshot(),
            update=app.update_info,
            updating=app.updating,
        )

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

    def pair(self, uid, code, pin=None):
        if not isinstance(uid, str) or not isinstance(code, str):
            return {"error": "Выберите устройство."}
        app = self._app
        if isinstance(pin, str) and pin.strip() != app.config.settings.pin:
            try:
                app.config.change("pin", pin, app.desktop.bind)
            except ValueError as exc:
                return {"error": str(exc)}
            except OSError:
                return {"error": "Не удалось сохранить PIN. Проверьте права доступа."}
        return self._network_action(app.network.pair(uid, code))

    def copy_pin(self, value=None):
        pin = value.strip() if isinstance(value, str) and value.strip() else self._app.config.settings.pin
        try:
            self._app.desktop.copy({"type": "text", "data": pin})
        except Exception:
            return {"error": "Не удалось скопировать PIN."}
        res = self.state()
        res["notice_toast"] = "PIN скопирован в буфер"
        return res

    def forget(self):
        return self._network_action(self._app.network.forget())

    def copy_history(self, item_id):
        payload = self._app.get_history_payload(item_id)
        if not payload:
            return {"error": "Запись не найдена."}
        try:
            self._app.desktop.copy(payload)
        except Exception:
            return {"error": "Не удалось скопировать в буфер обмена."}
        return self.state()

    def history_detail(self, item_id):
        detail = self._app.get_history_detail(item_id)
        if not detail:
            return {"error": "Запись не найдена."}
        return detail

    def open_history_item(self, item_id):
        try:
            self._app.open_history_item(item_id)
        except ValueError as exc:
            return {"error": str(exc)}
        except Exception:
            log.warning("Failed to open history item", exc_info=True)
            return {"error": "Не удалось открыть файл."}
        res = self.state()
        res["notice_toast"] = "Открыто во внешнем приложении"
        return res

    def clear_history(self):
        self._app.clear_history()
        return self.state()

    def check_updates(self):
        app = self._app
        try:
            found = asyncio.run_coroutine_threadsafe(app._check_updates(notify=False), app.loop).result(timeout=42)
        except Exception:
            log.warning("Manual update check failed", exc_info=True)
            return {"error": "Не удалось проверить обновления. Проверьте интернет."}
        res = self.state()
        if found:
            res["notice_toast"] = f"Доступна новая версия v{found['version']}."
        else:
            res["notice_toast"] = f"У вас актуальная версия v{__version__}."
        return res

    def install_update(self):
        app = self._app
        if not app.update_info:
            return {"error": "Нет доступного обновления."}
        if app.updating:
            return self.state()
        app.updating = True
        try:
            restarted, note = asyncio.run_coroutine_threadsafe(
                download_and_apply_update(None, app.update_info, lambda: threading.Timer(0.2, app.quit).start()),
                app.loop,
            ).result(timeout=185)
        except Exception as exc:
            log.warning("Update download/install failed", exc_info=True)
            return {"error": str(exc) or "Не удалось загрузить обновление."}
        finally:
            if not app.quitting:
                app.updating = False
        res = self.state()
        res["notice_toast"] = note
        if restarted:
            res["restarting"] = True
        return res

    def _network_action(self, action):
        try:
            asyncio.run_coroutine_threadsafe(action, self._app.loop).result(timeout=4)
        except ValueError as exc:
            return {"error": str(exc)}
        except (RuntimeError, OSError):
            return {"error": "Не удалось изменить подключение."}
        return self.state()

    def open_accessibility(self):
        try:
            self._app.desktop.open_accessibility_settings()
        except Exception:
            log.warning("Failed to open Accessibility settings", exc_info=True)
            return {"error": "Не удалось открыть системные настройки macOS."}
        self._app.watch_accessibility_briefly()
        return self.state()

    def reset_accessibility(self):
        try:
            self._app.desktop.reset_and_prompt_accessibility()
        except Exception:
            log.warning("Failed to reset Accessibility permission", exc_info=True)
            return {"error": "Не удалось сбросить разрешение в macOS."}
        self._app.watch_accessibility_briefly()
        return self.state()

    def recheck_accessibility(self):
        self._app.refresh_accessibility()
        return self.state()

    def hide(self):
        self._app.hide()


_REOPEN_DELEGATE_CLS = None


def _reopen_delegate_class():
    global _REOPEN_DELEGATE_CLS
    if _REOPEN_DELEGATE_CLS is None:
        from webview.platforms.cocoa import BrowserView

        class _AirClipAppDelegate(BrowserView.AppDelegate):
            def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, _has_visible_windows):
                callback = getattr(self, "_on_reopen", None)
                if callback is not None:
                    callback()
                return False

        _REOPEN_DELEGATE_CLS = _AirClipAppDelegate
    return _REOPEN_DELEGATE_CLS


class App:
    def __init__(self, directory: Path, background=False, self_test=False):
        self.self_test = self_test
        self.config = Config(directory)
        self.warning = ""
        self.accessibility_missing = False
        self._access_stop = threading.Event()
        self._app_delegate = None
        self._window_visible = not background
        self._app_icon_image = None
        self.quitting = False
        self.transferring = False
        self.updating = False
        self.update_info = None
        self._notified_update_tag = ""
        self._history_lock = threading.Lock()
        self._history: list[dict] = []
        self._history_seq = 0
        self.loop = asyncio.new_event_loop()
        self.stopping = asyncio.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True, name="AirClip LAN")
        name = socket.gethostname().removesuffix(".local")[:64] or "AirClip"
        identity = Identity(directory, name, "macOS" if MAC else "Windows")
        reader = (lambda: {"type": "text", "data": "AirClip"}) if self_test else Desktop.read
        self.network = Network(
            identity,
            reader,
            self._status,
            get_pin=lambda: self.config.settings.pin,
            on_transfer=self._record_history,
        )
        self.state = self.network.snapshot()
        self.bridge = Bridge(self)
        self.tray = Tray(self.manual, self.show, self.quit)
        self.window = webview.create_window(
            "AirClip", html=settings_html(), js_api=self.bridge,
            width=400, height=630, min_size=(400, 630), resizable=False,
            frameless=True, easy_drag=False, shadow=True, hidden=background,
            background_color="#10131C", zoomable=False, text_select=False,
        )
        self.window.events.closing += self._on_close
        if MAC:
            self.window.events.before_show += self._setup_macos_app
            self.window.events.shown += self._setup_macos_app
            self.window.events.loaded += self._setup_macos_app

    def _set_macos_app_mode(self, regular: bool):
        if not MAC:
            return
        import io
        import AppKit
        from .icon import icon

        app = AppKit.NSApplication.sharedApplication()
        policy = (
            AppKit.NSApplicationActivationPolicyRegular
            if regular
            else AppKit.NSApplicationActivationPolicyAccessory
        )
        app.setActivationPolicy_(policy)
        image = getattr(self, "_app_icon_image", None)
        if image is None:
            png = io.BytesIO()
            icon(256).save(png, "PNG")
            image = AppKit.NSImage.alloc().initWithData_(png.getvalue())
            self._app_icon_image = image
        if image is not None:
            app.setApplicationIconImage_(image)

    def _apply_macos_window_behavior(self):
        if not MAC:
            return
        import AppKit

        native = getattr(self.window, "native", None)
        if native is not None:
            native.setLevel_(AppKit.NSNormalWindowLevel)
            native.setHidesOnDeactivate_(False)

    def _install_reopen_delegate(self):
        if not MAC:
            return
        import AppKit

        app = AppKit.NSApplication.sharedApplication()
        if getattr(self, "_app_delegate", None) is not None and app.delegate() is self._app_delegate:
            return
        delegate = _reopen_delegate_class().alloc().init()
        delegate._on_reopen = self.show
        self._app_delegate = delegate
        app.setDelegate_(delegate)

    def _setup_macos_app(self):
        self._set_macos_app_mode(getattr(self, "_window_visible", False))
        self._apply_macos_window_behavior()
        self._install_reopen_delegate()

    def _on_webview_start(self):
        if MAC:
            from PyObjCTools import AppHelper
            AppHelper.callAfter(self._setup_macos_app)

    def _on_close(self):
        if not self.quitting:
            self.hide()
            return False
        return True

    def _status(self, state):
        self.state = state
        self.tray.update(state)

    def _record_history(self, direction: str, payload: dict[str, str], peer_name: str):
        kind = payload.get("type")
        data = payload.get("data", "")
        if kind not in ("text", "image") or not isinstance(data, str) or not data:
            return
        if kind == "text":
            collapsed = " ".join(data.split())
            summary = (collapsed[:76] + "…") if len(collapsed) > 76 else (collapsed or "(пробелы)")
            meta = f"{len(data)} симв."
            thumb = ""
        else:
            try:
                raw = base64.b64decode(data, validate=True)
                width, height, thumb = inspect_png_image(raw)
                summary = f"Изображение {width}×{height}"
                meta = f"{max(1, len(raw) // 1024)} КБ"
            except Exception:
                summary = "Изображение"
                meta = f"{max(1, (len(data) * 3) // 4096)} КБ"
                thumb = ""

        with self._history_lock:
            self._history_seq += 1
            entry = {
                "id": self._history_seq,
                "time": datetime.now().strftime("%H:%M:%S"),
                "direction": direction,
                "kind": kind,
                "peer": peer_name or "Устройство",
                "summary": summary,
                "meta": meta,
                "thumb": thumb,
                "payload": payload,
                "size": len(data),
            }
            self._history.insert(0, entry)
            del self._history[MAX_HISTORY_ITEMS:]
            total = 0
            trimmed = []
            for item in self._history:
                if total + item["size"] > MAX_HISTORY_BYTES and trimmed:
                    break
                total += item["size"]
                trimmed.append(item)
            self._history = trimmed

    def history_snapshot(self) -> list[dict]:
        with self._history_lock:
            return [
                {k: item[k] for k in ("id", "time", "direction", "kind", "peer", "summary", "meta", "thumb")}
                for item in self._history
            ]

    def get_history_payload(self, item_id) -> dict[str, str] | None:
        with self._history_lock:
            for item in self._history:
                if item["id"] == item_id:
                    return item["payload"]
        return None

    def get_history_detail(self, item_id) -> dict | None:
        with self._history_lock:
            entry = next((item for item in self._history if item["id"] == item_id), None)
            if not entry:
                return None
            meta = {k: entry[k] for k in ("id", "time", "direction", "kind", "peer", "summary", "meta")}
            payload = entry["payload"]
        data = payload.get("data", "")
        if meta["kind"] == "text":
            max_chars = 200_000
            meta["truncated"] = len(data) > max_chars
            meta["text"] = data[:max_chars]
        else:
            raw = base64.b64decode(data, validate=True)
            meta["preview"] = make_preview_data_url(raw, max_side=760)
        return meta

    def open_history_item(self, item_id) -> Path:
        payload = self.get_history_payload(item_id)
        if not payload:
            raise ValueError("Запись не найдена.")
        out_dir = Path(tempfile.gettempdir()) / "AirClip-preview"
        out_dir.mkdir(parents=True, exist_ok=True)
        if payload.get("type") == "image":
            target = out_dir / f"airclip-{item_id}.png"
            target.write_bytes(base64.b64decode(payload["data"], validate=True))
        else:
            target = out_dir / f"airclip-{item_id}.txt"
            target.write_text(payload.get("data", ""), encoding="utf-8")
        if MAC:
            subprocess.Popen(["open", str(target)])
        else:
            os.startfile(str(target))
        return target

    def clear_history(self) -> None:
        with self._history_lock:
            self._history.clear()

    async def _check_updates(self, notify: bool = True):
        if self.self_test:
            return None
        info = await check_latest_release()
        self.update_info = info
        if info and notify and info["tag"] != self._notified_update_tag:
            self._notified_update_tag = info["tag"]
            self.tray.notify(f"Доступна новая версия AirClip v{info['version']}. Откройте настройки для обновления.")
        return info

    async def _auto_update_loop(self):
        await asyncio.sleep(4)
        if not self.stopping.is_set():
            try:
                await self._check_updates(notify=True)
            except Exception:
                log.warning("Background update check failed", exc_info=True)

    async def _run_network(self):
        update_task = None
        try:
            if self.self_test:
                await self.network.start("127.0.0.1", advertise=False)
            else:
                await self.network.start()
                update_task = asyncio.create_task(self._auto_update_loop())
        except Exception:
            log.exception("Failed to start network")
            self.state = dict(self.state, notice="Не удалось запустить сетевой сервер.")
        await self.stopping.wait()
        if update_task:
            update_task.cancel()
            await asyncio.gather(update_task, return_exceptions=True)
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
        self._window_visible = True
        self.refresh_accessibility()
        if MAC:
            from PyObjCTools import AppHelper

            def _show():
                self._setup_macos_app()
                import AppKit

                native = getattr(self.window, "native", None)
                if native is not None:
                    if native.isMiniaturized():
                        native.deminiaturize_(None)
                    native.makeKeyAndOrderFront_(native)
                else:
                    self.window.show()
                AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

            AppHelper.callAfter(_show)
        else:
            self.window.show()

    def hide(self):
        self._window_visible = False
        if MAC:
            from PyObjCTools import AppHelper

            def _hide():
                native = getattr(self.window, "native", None)
                if native is not None:
                    native.orderOut_(native)
                else:
                    self.window.hide()
                self._set_macos_app_mode(False)

            AppHelper.callAfter(_hide)
        else:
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
            trusted = self.network.identity.trusted
            self._record_history("in", payload, trusted.name if trusted else "Устройство")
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
                if self.accessibility_missing or self.warning:
                    self.refresh_accessibility()
        except TransferError as exc:
            self.tray.notify(str(exc))
        except Exception:
            # Clipboard data and exception strings are never sent to the log.
            self.tray.notify("Не удалось обновить буфер обмена.")
        finally:
            self.transferring = False

    def refresh_accessibility(self) -> bool:
        if not MAC or self.self_test or not hasattr(self, "desktop"):
            self.accessibility_missing = False
            return False
        granted = self.desktop.accessibility_granted()
        if granted:
            if self.warning:
                try:
                    self.desktop.bind(self.config.settings.hotkey)
                except (ValueError, OSError) as exc:
                    self.warning = str(exc)
                else:
                    self.warning = ""
            self.accessibility_missing = False
        else:
            self.accessibility_missing = True
        return self.accessibility_missing

    def _startup_accessibility_checks(self, attempts: int = 2, interval: float = 1.5):
        for _ in range(attempts):
            if self._access_stop.wait(interval) or self.quitting:
                return
            if not self.refresh_accessibility():
                return

    def watch_accessibility_briefly(self):
        if not MAC or self.self_test or not self.accessibility_missing:
            return
        threading.Thread(
            target=self._startup_accessibility_checks,
            args=(10, 2.0),
            daemon=True,
            name="AirClip Accessibility Watch",
        ).start()

    def run(self):
        self.desktop = Desktop(self.trigger)
        try:
            if not self.self_test:
                try:
                    self.desktop.bind(self.config.settings.hotkey)
                except (ValueError, OSError) as exc:
                    self.warning = str(exc)
                if self.refresh_accessibility():
                    threading.Thread(
                        target=self._startup_accessibility_checks,
                        daemon=True,
                        name="AirClip Accessibility",
                    ).start()
            self.tray.start()
            self.thread.start()
            webview.settings["ALLOW_FILE_URLS"] = False
            webview.settings["SHOW_DEFAULT_MENUS"] = False
            webview.start(self._on_webview_start, gui="cocoa" if MAC else "edgechromium")
        finally:
            self.quitting = True
            self._access_stop.set()
            self.desktop.stop()
            self.tray.stop()
            if self.thread.is_alive():
                self.loop.call_soon_threadsafe(self.stopping.set)
                self.thread.join(timeout=6)
