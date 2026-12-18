"""Win32 shortcuts, foreground target tracking, and native paste."""
from __future__ import annotations

import base64
import ctypes as c
import os
import queue
import threading
import time
import winsound
from concurrent.futures import Future
from ctypes import wintypes as w

import pyperclip

from .clipboard import png_bytes_to_dib_bytes, read_clipboard

try:
    import win32clipboard
except ImportError:
    win32clipboard = None

user = c.WinDLL("user32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)


def api(name, result, *args):
    fn = getattr(user, name)
    fn.argtypes = args
    fn.restype = result
    return fn


class GuiInfo(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("flags", w.DWORD), ("active", w.HWND), ("focus", w.HWND),
        ("capture", w.HWND), ("menu", w.HWND), ("move", w.HWND), ("caret", w.HWND),
        ("rect", w.RECT),
    ]


class Keyboard(c.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", c.c_size_t)]


class Mouse(c.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("data", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", c.c_size_t)]


class Payload(c.Union):
    _fields_ = [("keyboard", Keyboard), ("mouse", Mouse)]


class Input(c.Structure):
    _fields_ = [("type", w.DWORD), ("data", Payload)]


CALLBACK = c.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD)
win_event = api("SetWinEventHook", w.HANDLE, w.DWORD, w.DWORD, w.HMODULE, CALLBACK,
                w.DWORD, w.DWORD, w.DWORD)
unhook = api("UnhookWinEvent", w.BOOL, w.HANDLE)
foreground = api("GetForegroundWindow", w.HWND)
activate = api("SetForegroundWindow", w.BOOL, w.HWND)
get_thread = api("GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
get_gui = api("GetGUIThreadInfo", w.BOOL, w.DWORD, c.POINTER(GuiInfo))
get_class = api("GetClassNameW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
send = api("SendInput", w.UINT, w.UINT, c.POINTER(Input), c.c_int)
key_state = api("GetAsyncKeyState", w.SHORT, c.c_int)
register = api("RegisterHotKey", w.BOOL, w.HWND, c.c_int, w.UINT, w.UINT)
unregister = api("UnregisterHotKey", w.BOOL, w.HWND, c.c_int)
post = api("PostThreadMessageW", w.BOOL, w.DWORD, w.UINT, w.WPARAM, w.LPARAM)
get_msg = api("GetMessageW", c.c_int, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
open_clipboard = api("OpenClipboard", w.BOOL, w.HWND)
close_clipboard = api("CloseClipboard", w.BOOL)
empty_clipboard = api("EmptyClipboard", w.BOOL)
set_clipboard_data = api("SetClipboardData", w.HANDLE, w.UINT, w.HANDLE)
register_clipboard_format = api("RegisterClipboardFormatW", w.UINT, w.LPCWSTR)
clipboard_seq = api("GetClipboardSequenceNumber", w.DWORD)

global_alloc = kernel.GlobalAlloc
global_alloc.argtypes = (w.UINT, c.c_size_t)
global_alloc.restype = w.HGLOBAL
global_lock = kernel.GlobalLock
global_lock.argtypes = (w.HGLOBAL,)
global_lock.restype = c.c_void_p
global_unlock = kernel.GlobalUnlock
global_unlock.argtypes = (w.HGLOBAL,)
global_unlock.restype = w.BOOL
global_free = kernel.GlobalFree
global_free.argtypes = (w.HGLOBAL,)
global_free.restype = w.HGLOBAL

CF_DIB = 8
GMEM_MOVEABLE = 0x0002
WM_HOTKEY, WM_BIND, WM_QUIT = 0x0312, 0x8001, 0x0012
MOD_NOREPEAT = 0x4000
SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
                 "TopLevelWindowForOverflowXamlIsland", "#32768"}


def _target(hwnd):
    if not hwnd:
        return None
    pid = w.DWORD()
    thread = get_thread(hwnd, c.byref(pid))
    name = c.create_unicode_buffer(128)
    get_class(hwnd, name, len(name))
    if not thread or pid.value == os.getpid() or name.value in SHELL_CLASSES:
        return None
    info = GuiInfo(c.sizeof(GuiInfo))
    if not get_gui(thread, c.byref(info)):
        return None
    return hwnd, pid.value, info.focus


def _alloc_hglobal(raw: bytes) -> int:
    handle = global_alloc(GMEM_MOVEABLE, len(raw))
    if not handle:
        raise OSError(c.get_last_error(), "GlobalAlloc failed")
    ptr = global_lock(handle)
    if not ptr:
        global_free(handle)
        raise OSError(c.get_last_error(), "GlobalLock failed")
    try:
        c.memmove(ptr, raw, len(raw))
    finally:
        global_unlock(handle)
    return handle


def _set_clipboard_image(png_bytes: bytes, dib_bytes: bytes) -> None:
    if win32clipboard is not None:
        for attempt in range(5):
            try:
                win32clipboard.OpenClipboard()
                break
            except Exception:
                if attempt == 4:
                    raise
                time.sleep(0.02)
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_DIB, dib_bytes)
            cf_png = win32clipboard.RegisterClipboardFormat("PNG")
            if cf_png:
                win32clipboard.SetClipboardData(cf_png, png_bytes)
        finally:
            win32clipboard.CloseClipboard()
        return

    for attempt in range(5):
        if open_clipboard(None):
            break
        if attempt == 4:
            raise OSError(c.get_last_error(), "OpenClipboard failed")
        time.sleep(0.02)
    try:
        if not empty_clipboard():
            raise OSError(c.get_last_error(), "EmptyClipboard failed")
        for fmt, raw in ((CF_DIB, dib_bytes), (register_clipboard_format("PNG"), png_bytes)):
            if not fmt:
                continue
            handle = _alloc_hglobal(raw)
            if not set_clipboard_data(fmt, handle):
                global_free(handle)
                if fmt == CF_DIB:
                    raise OSError(c.get_last_error(), "SetClipboardData failed")
    finally:
        close_clipboard()


def _send_ctrl_v():
    # The union must have sizeof(MOUSEINPUT) even for a keyboard-only call.
    keys = [(0x11, 0), (0x56, 0), (0x56, 2), (0x11, 2)]
    events = (Input * len(keys))(*(
        Input(1, Payload(keyboard=Keyboard(vk, 0, flags, 0, 0))) for vk, flags in keys
    ))
    if send(len(events), events, c.sizeof(Input)) != len(events):
        raise OSError("SendInput failed")


class Desktop:
    def __init__(self, trigger):
        self.trigger = trigger
        self.last = None
        self.bound = ""
        self.requests = queue.SimpleQueue()
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._messages, daemon=True, name="AirClip shortcuts")
        self.thread.start()
        self.ready.wait(3)

    def _messages(self):
        msg = w.MSG()
        user.PeekMessageW(c.byref(msg), None, 0, 0, 0)
        self.tid = kernel.GetCurrentThreadId()

        @CALLBACK
        def remember(hook, event, hwnd, obj, child, thread, stamp):
            if target := _target(hwnd):
                self.last = target

        # A tray menu temporarily takes the foreground. Track only window handles,
        # without reading window text or monitoring ordinary keystrokes.
        hook = win_event(3, 3, None, remember, 0, 0, 0)
        self.last = _target(foreground())
        self.slot = 1
        self.ready.set()
        try:
            while get_msg(c.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == self.slot:
                    self.trigger(_target(foreground()))
                elif msg.message == WM_BIND:
                    shortcut, result = self.requests.get()
                    try:
                        self._bind(shortcut)
                    except Exception as exc:
                        result.set_exception(exc)
                    else:
                        result.set_result(None)
        finally:
            if hook:
                unhook(hook)
            if self.bound:
                unregister(None, self.slot)

    def _bind(self, shortcut):
        if self.bound == shortcut:
            return
        *mods, key = shortcut.split("+")
        flags = sum({"Ctrl": 2, "Alt": 1, "Shift": 4}[m] for m in mods)
        vk = ord(key) if len(key) == 1 else 0x6F + int(key[1:])
        new_slot = 3 - self.slot
        if not register(None, new_slot, MOD_NOREPEAT | flags, vk):
            if c.get_last_error() != 1409:  # ERROR_HOTKEY_ALREADY_REGISTERED
                raise ValueError("Windows не разрешила это сочетание. Выберите другое.")
            raise ValueError("Сочетание занято. Выберите другое.")
        if self.bound:
            unregister(None, self.slot)
        self.slot, self.bound = new_slot, shortcut

    def bind(self, shortcut: str):
        result = Future()
        self.requests.put((shortcut, result))
        if not self.ready.is_set() or not post(self.tid, WM_BIND, 0, 0):
            raise OSError("Не удалось запустить обработчик горячих клавиш.")
        result.result(timeout=3)

    def stop(self):
        if self.ready.is_set():
            post(self.tid, WM_QUIT, 0, 0)
            self.thread.join(2)

    @staticmethod
    def accessibility_granted() -> bool:
        return True

    @staticmethod
    def open_accessibility_settings() -> None:
        pass

    @staticmethod
    def reset_and_prompt_accessibility() -> None:
        pass

    def menu_target(self):
        return _target(foreground()) or self.last

    @staticmethod
    def paste(target, manual):
        if not target:
            return False
        hwnd, pid, focus = target
        if manual and foreground() != hwnd:
            if _target(foreground()) is not None:
                return False
            owner = w.DWORD()
            if not get_thread(hwnd, c.byref(owner)) or owner.value != pid:
                return False
            activate(hwnd)
        # Fetch starts at key-down. Wait here only for the physical modifiers
        # to clear so the injected chord cannot become Ctrl+Alt+V again.
        end = time.monotonic() + 2
        while any(key_state(code) & 0x8000 for code in (0x10, 0x11, 0x12, 0x5B, 0x5C, 0x56)):
            if time.monotonic() > end:
                return False
            time.sleep(0.005)
        current = _target(foreground())
        if not current or current[:2] != target[:2] or (focus and focus != current[2]):
            return False
        _send_ctrl_v()
        return True

    @staticmethod
    def sound():
        winsound.PlaySound("SystemAsterisk", winsound.SND_ALIAS | winsound.SND_ASYNC)

    @staticmethod
    def read():
        return read_clipboard(sequence_fn=clipboard_seq)

    @staticmethod
    def copy(payload):
        if isinstance(payload, str):
            pyperclip.copy(payload)
            return
        kind = payload.get("type")
        data = payload.get("data", "")
        if kind == "text":
            pyperclip.copy(data)
        elif kind == "image":
            png_bytes = base64.b64decode(data, validate=True)
            dib_bytes = png_bytes_to_dib_bytes(png_bytes)
            _set_clipboard_image(png_bytes, dib_bytes)
