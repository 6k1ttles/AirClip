# -*- mode: python ; coding: utf-8 -*-
import importlib.util
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

mac = sys.platform == "darwin"
assets = [("airclip/ui", "airclip/ui")] + collect_data_files("webview", subdir="js")
if importlib.util.find_spec("certifi"):
    assets += collect_data_files("certifi")
hidden = (
    collect_submodules("zeroconf")
    + collect_submodules("cryptography")
    + [
        "certifi",
        "pystray",
        "webview",
        "PIL",
        "PIL.Image",
        "PIL.ImageGrab",
        "PIL.ImageDraw",
        "PIL.ImageChops",
        "PIL.PngImagePlugin",
        "PIL.BmpImagePlugin",
        "PIL.TiffImagePlugin",
        "pyperclip",
    ]
)
if mac:
    hidden += [
        "pystray._darwin",
        "pynput",
        "pynput.keyboard",
        "pynput.keyboard._darwin",
        "pynput._util.darwin",
        "webview.platforms.cocoa",
        "objc",
        "Cocoa",
        "Foundation",
        "AppKit",
        "Quartz",
        "ApplicationServices",
        "HIServices",
        "PyObjCTools",
        "PyObjCTools.AppHelper",
    ]
    excludes = ["airclip.windows", "webview.platforms.winforms"]
else:
    hidden += [
        "pystray._win32",
        "pynput",
        "pynput.keyboard",
        "pynput.keyboard._win32",
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
        "clr",
        "pythonnet",
        "clr_loader",
    ]
    if importlib.util.find_spec("win32clipboard"):
        hidden += [
            "win32clipboard",
            "win32api",
            "win32con",
            "win32gui",
            "pywintypes",
        ]
    excludes = ["airclip.macos", "webview.platforms.cocoa"]

a = Analysis(
    ["main.py"],
    pathex=[SPECPATH],
    binaries=[],
    datas=assets,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes + ["PyQt5", "PyQt6", "PySide2", "PySide6", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
if mac:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="AirClip",
        console=False,
        upx=False,
        strip=False,
    )
    coll = COLLECT(exe, a.binaries, a.datas, name="AirClip", upx=False, strip=False)
    app = BUNDLE(
        coll,
        name="AirClip.app",
        icon="build/AirClip.icns",
        bundle_identifier="local.airclip.desktop",
        info_plist={
            "CFBundleName": "AirClip",
            "CFBundleDisplayName": "AirClip",
            "CFBundleGetInfoString": "AirClip — Zero-cloud Universal Clipboard",
            "CFBundleShortVersionString": "1.1.8",
            "CFBundleVersion": "10",
            "LSUIElement": True,
            "NSHighResolutionCapable": True,
            "NSLocalNetworkUsageDescription": "AirClip ищет второй компьютер в локальной сети для обмена текстом и изображениями.",
            "NSBonjourServices": ["_airclip._tcp"],
        },
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="AirClip",
        console=False,
        icon="assets/icon.ico",
        upx=False,
        strip=False,
    )
