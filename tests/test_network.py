from __future__ import annotations

import asyncio
import base64
import io
import ipaddress
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import aiohttp
from PIL import Image

from airclip.crypto import decrypt_payload, encrypt_payload
from airclip.identity import Identity, pair_code
from airclip.network import MAX_CLIPBOARD, Network, TransferError


def sample_png_b64() -> str:
    buf = io.BytesIO()
    Image.new("RGBA", (8, 8), (20, 120, 240, 200)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


class CryptoTest(unittest.TestCase):
    def test_aes_gcm_roundtrip_and_tamper(self):
        blob = encrypt_payload(b'{"type":"text","data":"hello"}', "123456")
        self.assertEqual(decrypt_payload(blob, "123456"), b'{"type":"text","data":"hello"}')
        compressible = b'{"type":"image","data":"' + (b"AAAA" * 200) + b'"}'
        compressed_blob = encrypt_payload(compressible, "123456")
        self.assertTrue(compressed_blob.startswith(b"AC2"))
        self.assertLess(len(compressed_blob), len(compressible))
        self.assertEqual(decrypt_payload(compressed_blob, "123456"), compressible)
        with self.assertRaises(ValueError):
            decrypt_payload(blob, "654321")
        tampered = blob[:-1] + bytes([blob[-1] ^ 0xFF])
        with self.assertRaises(ValueError):
            decrypt_payload(tampered, "123456")


class HandoffTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.computers = []
        self.pins = {"PC": "482910", "Mac": "482910", "Other": "482910"}
        self.transfers = []
        self.pc = await self.device("PC", "Windows")
        self.mac = await self.device("Mac", "macOS")
        self.discover(self.pc, self.mac)
        self.discover(self.mac, self.pc)
        await asyncio.gather(self.pc.probe(), self.mac.probe())

    async def device(self, name, system):
        identity = Identity(self.root / name, name, system)
        reader = Mock(return_value={"type": "text", "data": f"Привет от {name}!\r\n🍰 你好\t"})
        network = Network(
            identity,
            reader,
            get_pin=lambda: self.pins[name],
            on_transfer=lambda d, p, peer: self.transfers.append((name, d, p["type"], peer)),
        )
        self.addAsyncCleanup(network.close)
        await network.start("127.0.0.1", advertise=False)
        self.computers.append(network)
        return network

    @staticmethod
    def discover(left, right):
        left.discovery.services["test"] = (
            right.identity.device.id, [f"https://127.0.0.1:{right.port}"]
        )

    @staticmethod
    async def approve(server):
        peer = server.snapshot()["peers"][0]
        await server.pair(peer["id"], peer["code"])

    async def connect(self):
        await self.approve(self.pc)
        await self.approve(self.mac)
        await asyncio.gather(self.pc.probe(), self.mac.probe())
        self.assertTrue(self.pc.snapshot()["online"])
        self.assertTrue(self.mac.snapshot()["online"])

    async def test_unpaired_can_only_ping(self):
        self.assertEqual(len(self.pc.available), 1)
        self.assertFalse(self.pc.connected)
        base = f"https://127.0.0.1:{self.pc.port}"
        pin = aiohttp.Fingerprint(bytes.fromhex(self.pc.identity.device.id))
        async with self.mac.session.get(base + "/ping", ssl=pin) as res:
            self.assertEqual(res.status, 200)
            self.assertFalse((await res.json())["ready"])
        async with self.mac.session.get(base + "/clipboard", ssl=pin) as res:
            self.assertEqual(res.status, 403)
        self.pc.read_clipboard.assert_not_called()
        with self.assertRaises(TransferError):
            await self.pc.fetch()

    async def test_bearer_pin_authorization_and_401(self):
        await self.connect()
        base = f"https://127.0.0.1:{self.mac.port}"
        # Missing Authorization header -> 401
        async with self.pc.session.get(base + "/clipboard", ssl=self.pc.identity.client) as res:
            self.assertEqual(res.status, 401)
        # Wrong PIN -> 401 via HTTP and TransferError in fetch()
        self.pins["PC"] = "000000"
        async with self.pc.session.get(
            base + "/clipboard",
            ssl=self.pc.identity.client,
            headers={"Authorization": "Bearer 000000"},
        ) as res:
            self.assertEqual(res.status, 401)
        with self.assertRaises(TransferError):
            await self.pc.fetch()
        self.mac.read_clipboard.assert_not_called()

    async def test_pairing_code_and_one_sided_approval(self):
        a = self.pc.snapshot()["peers"][0]
        b = self.mac.snapshot()["peers"][0]
        self.assertEqual(a["code"], b["code"])
        self.assertNotEqual(a["code"], pair_code("ab" * 32, a["id"]))
        with self.assertRaises(ValueError):
            await self.pc.pair(a["id"], "wrong")
        await self.approve(self.pc)
        await self.pc.probe()
        self.assertFalse(self.pc.connected)
        with self.assertRaises(TransferError):
            await self.pc.fetch()
        self.mac.read_clipboard.assert_not_called()

    async def test_fresh_utf8_and_image_in_both_directions(self):
        await self.connect()
        self.pc.read_clipboard.assert_not_called()
        self.mac.read_clipboard.assert_not_called()
        self.assertEqual(
            await self.pc.fetch(),
            {"type": "text", "data": "Привет от Mac!\r\n🍰 你好\t"},
        )
        self.assertEqual(
            await self.mac.fetch(),
            {"type": "text", "data": "Привет от PC!\r\n🍰 你好\t"},
        )
        img_b64 = sample_png_b64()
        self.mac.read_clipboard.return_value = {"type": "image", "data": img_b64}
        self.assertEqual(await self.pc.fetch(), {"type": "image", "data": img_b64})
        self.assertEqual(self.mac.read_clipboard.call_count, 2)
        self.assertIn(("Mac", "out", "image", "PC"), self.transfers)
        loaded = Identity(self.root / "PC", "PC", "Windows")
        self.assertEqual(loaded.device.id, self.pc.identity.device.id)
        self.assertEqual(loaded.trusted, self.mac.identity.device)
        self.assertNotIn("текст", loaded.trust_path.read_text(encoding="utf-8"))

    async def test_revoke_live_tls_session_and_replace_peer(self):
        await self.connect()
        await self.pc.fetch()
        await self.mac.forget()
        with self.assertRaises(TransferError):
            await self.pc.fetch()
        self.mac.read_clipboard.assert_called_once()
        other = await self.device("Other", "Windows")
        self.discover(self.mac, other)
        self.discover(other, self.mac)
        await asyncio.gather(self.mac.probe(), other.probe())
        await self.approve(self.mac)
        await self.approve(other)
        await asyncio.gather(self.mac.probe(), other.probe())
        self.assertEqual(await other.fetch(), self.mac.read_clipboard.return_value)
        with self.assertRaises(TransferError):
            await self.pc.fetch()

    async def test_invalid_or_empty_buffer(self):
        await self.connect()
        for value in (
            {"type": "empty", "data": ""},
            {"type": "text", "data": ""},
            {"type": "text", "data": "a\x00b"},
            {"type": "image", "data": "not-valid-base64!!!"},
            {"type": "text", "data": "x" * (MAX_CLIPBOARD + 1)},
        ):
            self.mac.read_clipboard.return_value = value
            with self.assertRaises(TransferError):
                await self.pc.fetch()
        self.mac.read_clipboard.side_effect = OSError("clipboard busy")
        with self.assertRaises(TransferError):
            await self.pc.fetch()

    async def test_stale_advertisement_and_wrong_certificate(self):
        self.pc.discovery.services["test"] = ("cd" * 32, [f"https://127.0.0.1:{self.mac.port}"])
        await self.pc.probe()
        self.assertFalse(self.pc.available)
        self.discover(self.pc, self.mac)
        await self.pc.probe()
        await self.connect()
        self.pc.discovery.services.clear()
        await self.pc.probe()
        self.assertFalse(self.pc.connected)
        self.assertIsNotNone(self.pc.identity.trusted)


@unittest.skipUnless(os.getenv("AIRCLIP_TEST_MDNS") == "1", "opt-in multicast test")
class DiscoveryTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_mdns_on_loopback(self):
        local = (ipaddress.IPv4Interface("127.0.0.1/8"),)
        with tempfile.TemporaryDirectory() as tmp, patch("airclip.discovery.interfaces", return_value=local):
            a, b = [
                Network(
                    Identity(Path(tmp) / s, s, s),
                    lambda: {"type": "text", "data": "AirClip"},
                    get_pin=lambda: "123456",
                )
                for s in ("Windows", "macOS")
            ]
            try:
                await asyncio.gather(a.start("127.0.0.1"), b.start("127.0.0.1"))
                async with asyncio.timeout(12):
                    while not (a.available and b.available):
                        await asyncio.sleep(.1)
                    self.assertEqual(list(a.available), [b.identity.device.id])
                    self.assertEqual(list(b.available), [a.identity.device.id])
                    await HandoffTest.approve(a)
                    await HandoffTest.approve(b)
                    while not (a.connected and b.connected):
                        await asyncio.sleep(.1)
                self.assertEqual(await a.fetch(), {"type": "text", "data": "AirClip"})
            finally:
                await asyncio.gather(a.close(), b.close())
