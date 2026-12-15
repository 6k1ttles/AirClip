"""Build the native package on Windows or macOS with the selected interpreter."""
from pathlib import Path
import os
import sys

import PyInstaller.__main__

from airclip.icon import icon


def build():
    if sys.platform not in ("darwin", "win32"):
        raise SystemExit("Build on Windows or macOS.")
    os.chdir(Path(__file__).resolve().parent)
    mac = sys.platform == "darwin"
    Path("build").mkdir(exist_ok=True)
    if mac:
        icon(1024).save("build/AirClip.icns")
    else:
        Path("assets").mkdir(exist_ok=True)
        icon(256).save("assets/icon.ico", sizes=[(i, i) for i in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
    PyInstaller.__main__.run(["--noconfirm", "--clean", "--log-level=WARN", "AirClip.spec"])
    print(Path("dist", "AirClip.app" if mac else "AirClip.exe").resolve())


if __name__ == "__main__":
    build()
