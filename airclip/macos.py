"""Cocoa pasteboard, physical-key shortcut and Quartz paste."""
from __future__ import annotations

import base64
import io
import os
import subprocess

import AppKit
import objc
import pyperclip
import Quartz as Q
from HIServices import AXIsProcessTrusted
from PIL import Image
from pynput import keyboard
from PyObjCTools import AppHelper

from .clipboard import image_to_png_bytes, png_bytes_to_tiff_bytes, read_clipboard
from .config import LABEL

ACCESSIBILITY_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"

# ANSI positions, just like KeyboardEvent.code in the shortcut editor. Using
# characters would break the shortcut in Cyrillic layouts and with Option held.
CODES = dict(zip("ASDFHGZXCVBQWERYT1234659780OUIPLJKNM", [
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17,
    18, 19, 20, 21, 22, 23, 25, 26, 28, 29, 31, 32, 34, 35, 37, 38, 40, 45, 46,
], strict=True))
CODES.update({f"F{i}": code for i, code in enumerate(
    [122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111], start=1
)})
MODS = {"Cmd": Q.kCGEventFlagMaskCommand, "Option": Q.kCGEventFlagMaskAlternate,
        "Ctrl": Q.kCGEventFlagMaskControl, "Shift": Q.kCGEventFlagMaskShift}
MASK = sum(MODS.values())
PASTE_TAG = 0x41434C50


def frontmost():
    with objc.autorelease_pool():
        app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        pid = app.processIdentifier() if app else None
        return pid if pid != os.getpid() else None


def _read_nspasteboard_png() -> bytes | None:
    """Read PNG or TIFF directly from NSPasteboard without spawning osascript."""
    pb = AppKit.NSPasteboard.generalPasteboard()
    png_data = pb.dataForType_(AppKit.NSPasteboardTypePNG)
    if png_data is not None:
        return bytes(png_data)
    tiff_data = pb.dataForType_(AppKit.NSPasteboardTypeTIFF)
    if tiff_data is not None:
        try:
            with Image.open(io.BytesIO(bytes(tiff_data))) as img:
                return image_to_png_bytes(img)
        except Exception:
            return None
    return None


class Desktop:
    def __init__(self, trigger):
        self.trigger = trigger
        self.chord = None
        self.listener = None
        self.held = None

    def _intercept(self, kind, event):
        if kind not in (Q.kCGEventKeyDown, Q.kCGEventKeyUp):
            return event
        if Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUserData) == PASTE_TAG:
            return event
        key = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
        if key == self.held:
            if kind == Q.kCGEventKeyUp:
                self.held = None
            return None
        if kind == Q.kCGEventKeyDown and (key, Q.CGEventGetFlags(event) & MASK) == self.chord:
            self.held = key
            if not Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat):
                self.trigger(frontmost())
            return None
        return event

    def bind(self, shortcut: str):
        *mods, key = shortcut.split("+")
        if not AXIsProcessTrusted():
            raise ValueError("Разрешите универсальный доступ для AirClip и перезапустите его.")
        if not self.listener or not self.listener.is_alive():
            self.listener = keyboard.Listener(darwin_intercept=self._intercept)
            self.listener.start()
            self.listener.wait()
            if not self.listener.is_alive():
                raise ValueError("Разрешите мониторинг ввода и перезапустите AirClip.")
        self.chord = (CODES[key], sum(MODS[m] for m in mods))

    def stop(self):
        if self.listener:
            self.listener.stop()

    @staticmethod
    def accessibility_granted() -> bool:
        return bool(AXIsProcessTrusted())

    @staticmethod
    def open_accessibility_settings() -> None:
        subprocess.Popen(["open", ACCESSIBILITY_URL])

    @staticmethod
    def reset_and_prompt_accessibility() -> None:
        # Remove any stale TCC entry from an older unsigned build, then trigger
        # the single native macOS prompt so the new bundle is added automatically.
        subprocess.run(["tccutil", "reset", "Accessibility", LABEL], check=False, capture_output=True)
        try:
            from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
            AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
        except Exception:
            subprocess.Popen(["open", ACCESSIBILITY_URL])

    @staticmethod
    def menu_target():
        return frontmost()

    @staticmethod
    def paste(target, manual):
        if not target or target != frontmost() or not AXIsProcessTrusted():
            return False
        with objc.autorelease_pool():
            for down in (True, False):
                event = Q.CGEventCreateKeyboardEvent(None, CODES["V"], down)
                Q.CGEventSetFlags(event, Q.kCGEventFlagMaskCommand)
                Q.CGEventSetIntegerValueField(event, Q.kCGEventSourceUserData, PASTE_TAG)
                Q.CGEventPost(Q.kCGHIDEventTap, event)
        return True

    @staticmethod
    def sound():
        def play():
            sound = AppKit.NSSound.soundNamed_("Pop")
            if sound:
                sound.play()
            else:
                AppKit.NSBeep()
        AppHelper.callAfter(play)

    @staticmethod
    def read():
        with objc.autorelease_pool():
            return read_clipboard(
                sequence_fn=lambda: int(AppKit.NSPasteboard.generalPasteboard().changeCount()),
                image_reader=_read_nspasteboard_png,
            )

    @staticmethod
    def copy(payload):
        with objc.autorelease_pool():
            if isinstance(payload, str):
                pyperclip.copy(payload)
                return
            kind = payload.get("type")
            data = payload.get("data", "")
            if kind == "text":
                pyperclip.copy(data)
            elif kind == "image":
                png_bytes = base64.b64decode(data, validate=True)
                tiff_bytes = png_bytes_to_tiff_bytes(png_bytes)
                pb = AppKit.NSPasteboard.generalPasteboard()
                pb.clearContents()
                pb.declareTypes_owner_([AppKit.NSPasteboardTypePNG, AppKit.NSPasteboardTypeTIFF], None)
                png_data = AppKit.NSData.dataWithBytes_length_(png_bytes, len(png_bytes))
                tiff_data = AppKit.NSData.dataWithBytes_length_(tiff_bytes, len(tiff_bytes))
                ok_png = pb.setData_forType_(png_data, AppKit.NSPasteboardTypePNG)
                ok_tiff = pb.setData_forType_(tiff_data, AppKit.NSPasteboardTypeTIFF)
                if not (ok_png or ok_tiff):
                    raise OSError("Failed to write image to NSPasteboard")
