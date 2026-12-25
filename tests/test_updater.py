from __future__ import annotations

import os
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import aiohttp
from aiohttp import web

from airclip import updater


class UpdaterUnitTest(unittest.IsolatedAsyncioTestCase):
    def test_ssl_context_prefers_certifi_and_macos_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            pem = Path(tmp) / "cacert.pem"
            pem.write_text("", encoding="utf-8")
            fake_certifi = SimpleNamespace(where=lambda: str(pem))
            with patch.object(updater, "certifi", fake_certifi), \
                    patch("airclip.updater.ssl.create_default_context", return_value="CTX") as create_ctx:
                self.assertEqual(updater._github_ssl_context(mac=True), "CTX")
                create_ctx.assert_called_once_with(cafile=str(pem))

            with patch.object(updater, "certifi", None), \
                    patch.object(Path, "is_file", return_value=True), \
                    patch("airclip.updater.ssl.create_default_context", return_value="SYS") as create_ctx:
                self.assertEqual(updater._github_ssl_context(mac=True), "SYS")
                create_ctx.assert_called_once_with(cafile="/etc/ssl/cert.pem")

            with patch.object(updater, "certifi", None):
                self.assertIsNone(updater._github_ssl_context(mac=False))

    def test_clean_env_for_relaunch_strips_pyinstaller_vars(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_mei = str(Path(tmp) / "_MEI12345")
            keep_dir = str(Path(tmp) / "bin")
            fake_env = {
                "_MEIPASS2": fake_mei,
                "_PYI_APPLICATION_HOME_DIR": fake_mei,
                "PATH": os.pathsep.join([fake_mei, keep_dir]),
            }
            with patch.dict(os.environ, fake_env, clear=True), patch.object(sys, "_MEIPASS", fake_mei, create=True):
                cleaned = updater._clean_env_for_relaunch()
        self.assertNotIn("_MEIPASS2", cleaned)
        self.assertNotIn("_PYI_APPLICATION_HOME_DIR", cleaned)
        self.assertEqual(cleaned["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertEqual(cleaned["PATH"], keep_dir)

    def test_parse_version_and_select_asset(self):
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(updater.parse_version("1.10.0-beta.1"), (1, 10, 0))
        self.assertEqual(updater.parse_version("invalid"), ())
        self.assertGreater(updater.parse_version("v1.10.0"), updater.parse_version("v1.2.0"))

        assets = [
            {"name": "AirClip.dmg", "browser_download_url": "https://example.com/AirClip.dmg"},
            {"name": "AirClip.exe", "browser_download_url": "https://example.com/AirClip.exe"},
        ]
        self.assertEqual(updater.select_asset(assets, mac=True)[0], "AirClip.dmg")
        self.assertEqual(updater.select_asset(assets, mac=False)[0], "AirClip.exe")

    async def test_check_latest_release_and_non_frozen_open(self):
        payload = {
            "tag_name": "v2.0.0",
            "html_url": "https://github.com/6k1ttles/AirClip/releases/tag/v2.0.0",
            "draft": False,
            "prerelease": False,
            "assets": [
                {"name": "AirClip.dmg", "browser_download_url": "https://github.com/6k1ttles/AirClip/releases/download/v2.0.0/AirClip.dmg"},
                {"name": "AirClip.exe", "browser_download_url": "https://github.com/6k1ttles/AirClip/releases/download/v2.0.0/AirClip.exe"},
            ],
        }
        async def latest_handler(request):
            if "gzip" in request.headers.get("Accept-Encoding", ""):
                import gzip
                import json
                return web.Response(
                    body=gzip.compress(json.dumps(payload).encode("utf-8")),
                    content_type="application/json",
                    headers={"Content-Encoding": "gzip"},
                )
            return web.json_response(payload)

        app = web.Application()
        app.router.add_get("/latest", latest_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]

        async with aiohttp.ClientSession(auto_decompress=False) as session:
            with patch.object(updater, "LATEST_RELEASE_URL", f"http://127.0.0.1:{port}/latest"):
                info = await updater.check_latest_release(session, current_version="1.1.0", mac=False)
                self.assertIsNotNone(info)
                self.assertEqual(info["version"], "2.0.0")
                self.assertEqual(info["asset_name"], "AirClip.exe")

                same = await updater.check_latest_release(session, current_version="2.0.0", mac=False)
                self.assertIsNone(same)

            with patch("airclip.updater.webbrowser.open") as open_browser:
                restarted, note = await updater.download_and_apply_update(session, info, lambda: None)
                self.assertFalse(restarted)
                self.assertIn("браузере", note)
                open_browser.assert_called_once_with(payload["html_url"])

    async def test_route_fallback_retries_transport_error_not_http_status(self):
        calls = []

        class FakeSession:
            def __init__(self, tag):
                self.tag = tag

            async def close(self):
                pass

        def make_session(trust_env=False, family=0):
            calls.append((trust_env, family))
            return FakeSession(len(calls))

        async def flaky_op(client):
            if client.tag == 1:
                raise TimeoutError("direct timed out")
            return "ok"

        with patch.object(updater, "_github_session", side_effect=make_session):
            self.assertEqual(await updater._run_with_routes(None, flaky_op), "ok")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], False)
        self.assertEqual(calls[1][0], True)

        calls.clear()

        async def http_error_op(_client):
            raise RuntimeError("GitHub API returned HTTP 403")

        with patch.object(updater, "_github_session", side_effect=make_session):
            with self.assertRaises(RuntimeError):
                await updater._run_with_routes(None, http_error_op)
        self.assertEqual(len(calls), 1)
