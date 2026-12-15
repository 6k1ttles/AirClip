from __future__ import annotations

import json
import os
import plistlib
import re
import secrets
import subprocess
import sys
import tempfile
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

MAC = sys.platform == "darwin"
LABEL = "local.airclip.desktop"
DEFAULT_HOTKEY = "Cmd+Option+V" if MAC else "Ctrl+Alt+V"


def data_dir() -> Path:
    if MAC:
        return Path.home() / "Library" / "Application Support" / "AirClip"
    return Path(os.environ["LOCALAPPDATA"]) / "AirClip"


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(f.name)
    try:
        with f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def normalize_hotkey(value: str, mac: bool = MAC) -> str:
    *mods, key = value.split("+")
    order = ("Ctrl", "Cmd", "Option", "Shift") if mac else ("Ctrl", "Alt", "Shift")
    if (
        not mods or len(set(mods)) != len(mods) or not set(mods) <= set(order)
        or not re.fullmatch(r"[A-Z0-9]|F(?:[1-9]|1[0-2])", key)
        or mods == ["Shift"]
    ):
        raise ValueError("Добавьте к букве, цифре или F1–F12 клавишу Ctrl, Alt, Cmd или Option.")
    if key == "V" and mods == (["Cmd"] if mac else ["Ctrl"]):
        raise ValueError("Оставьте стандартную вставку свободной.")
    return "+".join([m for m in order if m in mods] + [key])


def launch_args() -> list[str]:
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return [str(exe), "--background"]
    if sys.platform == "win32":
        exe = exe.with_name("pythonw.exe")
    script = Path(__file__).resolve().parents[1] / "main.py"
    return [str(exe), str(script), "--background"]


def set_autostart(enabled: bool) -> None:
    if MAC:
        path = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        if enabled:
            write_atomic(path, plistlib.dumps({
                "Label": LABEL, "ProgramArguments": launch_args(),
                "RunAtLoad": True, "ProcessType": "Interactive",
                "LimitLoadToSessionType": "Aqua",
            }))
        else:
            path.unlink(missing_ok=True)
    else:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as run:
            if enabled:
                cmd = subprocess.list2cmdline(launch_args())
                winreg.SetValueEx(run, "AirClip", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(run, "AirClip")
                except FileNotFoundError:
                    pass


def generate_pin() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def normalize_pin(value: str) -> str:
    pin = value.strip()
    if not 4 <= len(pin) <= 64 or not pin.isprintable() or any(ch.isspace() for ch in pin):
        raise ValueError("PIN-код должен содержать от 4 до 64 символов без пробелов.")
    return pin


@dataclass(frozen=True)
class Settings:
    hotkey: str = DEFAULT_HOTKEY
    auto_paste: bool = True
    autostart: bool = False
    sound: bool = False
    pin: str = field(default_factory=generate_pin)

    def changed(self, field_name: str, value: object) -> Settings:
        if field_name == "hotkey" and isinstance(value, str):
            return replace(self, hotkey=normalize_hotkey(value))
        if field_name == "pin" and isinstance(value, str):
            return replace(self, pin=normalize_pin(value))
        if field_name in ("auto_paste", "autostart", "sound") and isinstance(value, bool):
            return replace(self, **{field_name: value})
        raise ValueError("Некорректное значение настройки.")


class Config:
    def __init__(self, directory: Path):
        self.path = directory / "config.json"
        self.lock = threading.Lock()
        self.settings = Settings()
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    has_valid_pin = False
                    for name in asdict(self.settings):
                        if name in raw:
                            try:
                                self.settings = self.settings.changed(name, raw[name])
                                if name == "pin":
                                    has_valid_pin = True
                            except ValueError:
                                pass
                    if has_valid_pin:
                        return
                self._write(self.settings)
                return
            except (UnicodeError, json.JSONDecodeError):
                self.path.replace(self.path.with_suffix(".invalid.json"))
        self._write(self.settings)

    def _write(self, settings: Settings) -> None:
        write_atomic(self.path, json.dumps(asdict(settings), indent=2).encode())

    def change(self, field: str, value: object, bind) -> Settings:
        with self.lock:
            old = self.settings
            new = old.changed(field, value)
            if field == "hotkey":
                bind(new.hotkey)
            if field == "autostart":
                set_autostart(new.autostart)
            try:
                self._write(new)
            except OSError:
                if field == "hotkey":
                    bind(old.hotkey)
                if field == "autostart":
                    set_autostart(old.autostart)
                raise
            self.settings = new
            return new
