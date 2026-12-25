"""Check GitHub Releases for newer AirClip versions and apply updates safely."""
from __future__ import annotations

import logging
import os
import plistlib
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import webbrowser
from pathlib import Path

import aiohttp

try:
    import certifi
except ImportError:
    certifi = None

from . import __version__
from .config import LABEL, MAC

REPO = "6k1ttles/AirClip"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{REPO}/releases"
MAX_ASSET_BYTES = 256 * 1024 * 1024
CHECK_TIMEOUT = aiohttp.ClientTimeout(total=12.0, sock_connect=6.0)
DOWNLOAD_TIMEOUT = aiohttp.ClientTimeout(total=180.0, sock_connect=8.0)
_ROUTES = (
    ("direct", False, 0),
    ("proxy", True, 0),
    ("direct-ipv4", False, socket.AF_INET),
)
_RETRYABLE_ERRORS = (
    aiohttp.ClientConnectionError,
    aiohttp.ClientPayloadError,
    OSError,
    TimeoutError,
)
log = logging.getLogger(__name__)


def parse_version(raw: str) -> tuple[int, ...]:
    """Parse a semantic version string such as 'v1.2.3' into an integer tuple."""
    cleaned = raw.strip().lstrip("vV").split("-", 1)[0].split("+", 1)[0]
    if not cleaned or not re.fullmatch(r"\d+(?:\.\d+)*", cleaned):
        return ()
    return tuple(int(part) for part in cleaned.split("."))


def select_asset(assets: list[dict], mac: bool = MAC) -> tuple[str, str]:
    """Pick the installer asset matching the current platform from release assets."""
    ext = ".dmg" if mac else ".exe"
    for asset in assets or ():
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name.lower().endswith(ext) and url.startswith("https://"):
            return name, url
    return "", ""


def _github_ssl_context(mac: bool = MAC) -> ssl.SSLContext | None:
    """Return an SSLContext backed by certifi or macOS system CA bundle when needed."""
    if certifi is not None:
        cafile = certifi.where()
        if cafile and Path(cafile).is_file():
            return ssl.create_default_context(cafile=cafile)
    if mac and Path("/etc/ssl/cert.pem").is_file():
        return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    return None


def _github_session(trust_env: bool = False, family: int = 0) -> aiohttp.ClientSession:
    ctx = _github_ssl_context()
    kwargs = {"family": family}
    if ctx is not None:
        kwargs["ssl"] = ctx
    connector = aiohttp.TCPConnector(**kwargs)
    return aiohttp.ClientSession(connector=connector, trust_env=trust_env)


async def _run_with_routes(session: aiohttp.ClientSession | None, operation):
    if session is not None:
        return await operation(session)
    last_exc = None
    for route_name, trust_env, family in _ROUTES:
        client = _github_session(trust_env=trust_env, family=family)
        try:
            return await operation(client)
        except _RETRYABLE_ERRORS as exc:
            last_exc = exc
            log.warning("Update request failed via %s: %r", route_name, exc)
        finally:
            await client.close()
    assert last_exc is not None
    raise last_exc


async def check_latest_release(
    session: aiohttp.ClientSession | None = None,
    current_version: str = __version__,
    mac: bool = MAC,
) -> dict[str, str] | None:
    """Query GitHub Releases and return update metadata if a newer release exists."""
    headers = {
        "Accept": "application/vnd.github+json",
        "Accept-Encoding": "identity",
        "User-Agent": f"AirClip/{current_version}",
    }

    async def _fetch(client: aiohttp.ClientSession):
        async with client.get(
            LATEST_RELEASE_URL,
            headers=headers,
            timeout=CHECK_TIMEOUT,
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"GitHub API returned HTTP {resp.status}")
            return await resp.json()

    data = await _run_with_routes(session, _fetch)

    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    tag = str(data.get("tag_name") or "")
    remote_ver = parse_version(tag)
    local_ver = parse_version(current_version)
    if not remote_ver or not local_ver or remote_ver <= local_ver:
        return None
    asset_name, asset_url = select_asset(data.get("assets") or [], mac=mac)
    return {
        "version": tag.lstrip("vV"),
        "tag": tag,
        "url": str(data.get("html_url") or RELEASES_PAGE_URL),
        "asset_name": asset_name,
        "asset_url": asset_url,
    }


def _find_macos_app_bundle() -> Path | None:
    exe = Path(sys.executable).resolve()
    if "/AppTranslocation/" in str(exe):
        return None
    for parent in exe.parents:
        if parent.suffix == ".app":
            return parent
    return None


def _clean_env_for_relaunch() -> dict[str, str]:
    """Strip PyInstaller _MEIPASS/_PYI variables so a relaunched onefile exe creates a fresh temp dir."""
    env = os.environ.copy()
    meipass = getattr(sys, "_MEIPASS", None)
    for key in list(env):
        if key.startswith(("_MEI", "_PYI")):
            env.pop(key, None)
    if meipass and "PATH" in env:
        parts = [p for p in env["PATH"].split(os.pathsep) if p and p != meipass]
        env["PATH"] = os.pathsep.join(parts)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def _launch_windows_updater(new_exe: Path, target_exe: Path, pid: int) -> None:
    script = Path(tempfile.gettempdir()) / "airclip_update.cmd"
    content = (
        "@echo off\r\n"
        "chcp 65001 >NUL\r\n"
        "set \"_MEIPASS=\"\r\n"
        "set \"_MEIPASS2=\"\r\n"
        "set \"PYINSTALLER_RESET_ENVIRONMENT=1\"\r\n"
        ":wait\r\n"
        f"tasklist /FI \"PID eq {pid}\" 2>NUL | find /I \"{pid}\" >NUL\r\n"
        "if not errorlevel 1 (\r\n"
        "  timeout /t 1 /nobreak >NUL\r\n"
        "  goto wait\r\n"
        ")\r\n"
        "for /L %%i in (1,1,20) do (\r\n"
        f"  move /y \"{new_exe}\" \"{target_exe}\" >NUL 2>&1 && goto run\r\n"
        "  timeout /t 1 /nobreak >NUL\r\n"
        ")\r\n"
        "del \"%~f0\"\r\n"
        "exit /b 1\r\n"
        ":run\r\n"
        f"start \"\" \"{target_exe}\"\r\n"
        "del \"%~f0\"\r\n"
    )
    script.write_text(content, encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        ["cmd", "/c", str(script)],
        creationflags=flags,
        close_fds=True,
        env=_clean_env_for_relaunch(),
    )


async def _download_asset(
    url: str,
    dest: Path,
    session: aiohttp.ClientSession | None = None,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")

    async def _fetch(client: aiohttp.ClientSession):
        size = 0
        try:
            async with client.get(
                url,
                headers={"User-Agent": f"AirClip/{__version__}"},
                timeout=DOWNLOAD_TIMEOUT,
                allow_redirects=True,
            ) as resp:
                resp.raise_for_status()
                if resp.content_length and resp.content_length > MAX_ASSET_BYTES:
                    raise ValueError("Файл обновления слишком большой.")
                with part.open("wb") as fh:
                    async for chunk in resp.content.iter_chunked(65536):
                        size += len(chunk)
                        if size > MAX_ASSET_BYTES:
                            raise ValueError("Файл обновления слишком большой.")
                        fh.write(chunk)
            os.replace(part, dest)
        finally:
            part.unlink(missing_ok=True)

    await _run_with_routes(session, _fetch)


async def download_and_apply_update(
    session: aiohttp.ClientSession | None,
    update: dict[str, str],
    quit_cb,
) -> tuple[bool, str]:
    """Download the latest release binary and install or open it."""
    asset_url = update.get("asset_url", "")
    release_url = update.get("url") or RELEASES_PAGE_URL
    version = update.get("version", "")
    if not getattr(sys, "frozen", False) or not asset_url:
        webbrowser.open(release_url)
        return False, "Открыта страница релиза в браузере."

    if MAC:
        dmg_path = Path.home() / "Downloads" / f"AirClip-{version}.dmg"
        await _download_asset(asset_url, dmg_path, session=session)
        if dmg_path.stat().st_size < 100_000:
            raise ValueError("Загруженный образ повреждён.")
        app_bundle = _find_macos_app_bundle()
        if app_bundle and os.access(app_bundle.parent, os.W_OK):
            attached = subprocess.run(
                ["hdiutil", "attach", "-nobrowse", "-readonly", "-plist", str(dmg_path)],
                capture_output=True,
                check=False,
            )
            if attached.returncode == 0:
                plist = plistlib.loads(attached.stdout)
                mount_point = next(
                    (
                        entity.get("mount-point")
                        for entity in plist.get("system-entities", [])
                        if entity.get("mount-point")
                    ),
                    None,
                )
                src_app = Path(mount_point) / "AirClip.app" if mount_point else None
                if src_app and src_app.exists():
                    subprocess.Popen(
                        [
                            "sh",
                            "-c",
                            (
                                'sleep 1; rm -rf "$1" && ditto "$2" "$1" '
                                '&& hdiutil detach "$3" -quiet; '
                                'tccutil reset Accessibility "$4" >/dev/null 2>&1 || true; '
                                'open -n "$1"'
                            ),
                            "airclip-updater",
                            str(app_bundle),
                            str(src_app),
                            str(mount_point),
                            LABEL,
                        ],
                        start_new_session=True,
                        env=_clean_env_for_relaunch(),
                    )
                    quit_cb()
                    return True, f"Обновление до v{version} установлено. Перезапуск…"
                if mount_point:
                    subprocess.run(["hdiutil", "detach", str(mount_point), "-quiet"], check=False)
        subprocess.Popen(["open", str(dmg_path)])
        return False, f"Образ AirClip-{version}.dmg загружен в Загрузки."

    exe_path = Path(sys.executable).resolve()
    new_exe = Path(tempfile.gettempdir()) / f"AirClip-{version}.exe"
    await _download_asset(asset_url, new_exe, session=session)
    with new_exe.open("rb") as fh:
        if fh.read(2) != b"MZ":
            new_exe.unlink(missing_ok=True)
            raise ValueError("Загруженный файл не является исполняемым.")
    _launch_windows_updater(new_exe, exe_path, os.getpid())
    quit_cb()
    return True, f"Обновление до v{version} загружено. Перезапуск…"
