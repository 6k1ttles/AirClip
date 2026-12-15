from __future__ import annotations

import io

import pystray

from .config import MAC
from .icon import icon


if MAC:
    import AppKit
    from PyObjCTools import AppHelper

    class StatusIcon(pystray.Icon):
        def _assert_image(self):
            # pystray 0.19 converts to a 1x bitmap. Supply a Retina template
            # directly to the NSStatusItem so AppKit also handles appearance changes.
            if self._icon_image is None:
                png = io.BytesIO()
                self.icon.save(png, "PNG")
                image = AppKit.NSImage.alloc().initWithData_(png.getvalue())
                image.setSize_((20, 20))
                image.setTemplate_(True)
                self._icon_image = image
            self._status_item.button().setImage_(self._icon_image)
else:
    from pystray._util import win32

    class StatusIcon(pystray.Icon):
        def _on_notify(self, wparam, lparam):
            if lparam == win32.WM_RBUTTONUP:
                # Rebuild on the menu's own thread, before TrackPopupMenuEx.
                self.update_menu()
            return super()._on_notify(wparam, lparam)


class Tray:
    def __init__(self, paste, settings, quit_app):
        self.status = "🟡 Поиск устройств..."
        item = pystray.MenuItem
        menu = pystray.Menu(
            item(lambda _: self.status, None, enabled=False),
            item("Вставить из сети", paste),
            item("Настройки", settings, default=not MAC),
            pystray.Menu.SEPARATOR,
            item("Выход", quit_app),
        )
        options = {"darwin_nsapplication": AppKit.NSApplication.sharedApplication()} if MAC else {}
        self.icon = StatusIcon("AirClip", icon(64, template=MAC), "AirClip", menu, **options)

    def start(self):
        if MAC:
            self.icon.run_detached(setup=lambda _: None)
            self.icon.visible = True
        else:
            self.icon.run_detached()

    def update(self, state):
        status = (f"🟢 Подключено: {state['paired']['name']}" if state["online"]
                  else "🟡 Поиск устройств...")
        if status != self.status:
            self.status = status
            if MAC:
                AppHelper.callAfter(self.icon.update_menu)
            else:
                self.icon.title = "AirClip · " + status

    def notify(self, text):
        self.icon.notify(text, "AirClip")

    def stop(self):
        if MAC:
            self.icon.visible = False
        else:
            self.icon.stop()
