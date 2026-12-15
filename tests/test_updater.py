from __future__ import annotations

import unittest
from unittest.mock import patch

import aiohttp
from aiohttp import web

from airclip import updater


class UpdaterUnitTest(unittest.IsolatedAsyncioTestCase):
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
