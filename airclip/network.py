from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import time
from dataclasses import asdict, dataclass

import aiohttp
from aiohttp import web
from cryptography import x509

from .crypto import decrypt_payload, encrypt_payload
from .discovery import Discovery
from .identity import Device, Identity, pair_code

MAX_CLIPBOARD = 32 * 1024 * 1024
PING_TIMEOUT = aiohttp.ClientTimeout(total=1.5, sock_connect=0.8)
CLIPBOARD_TIMEOUT = aiohttp.ClientTimeout(total=15.0, sock_connect=0.8)
log = logging.getLogger(__name__)


class TransferError(Exception):
    """A message safe to display without including clipboard contents."""


@dataclass(frozen=True)
class Peer:
    device: Device
    url: str
    ready: bool
    latency: int


class Network:
    """All mutable network state belongs to a single asyncio thread."""

    def __init__(self, identity: Identity, read_clipboard, on_change=lambda state: None, get_pin=lambda: "", on_transfer=None):
        self.identity = identity
        self.read_clipboard = read_clipboard
        self.on_change = on_change
        self.get_pin = get_pin
        self.on_transfer = on_transfer
        self.available: dict[str, Peer] = {}
        self.wake = asyncio.Event()
        self.discovery = self.session = self.runner = self.site = None
        self.host = "0.0.0.0"
        self.port = 0
        self.jobs = []
        self.notice = ""
        self._last_snapshot = None
        self._pins = {}

    @property
    def connected(self) -> Peer | None:
        trusted = self.identity.trusted
        peer = self.available.get(trusted.id) if trusted else None
        return peer if peer and peer.ready else None

    def snapshot(self):
        trusted = self.identity.trusted
        connected = self.connected
        return {
            "local": self.identity.device.public_info(),
            "paired": trusted.public_info() if trusted else None,
            "peers": [
                dict(p.device.public_info(), code=pair_code(self.identity.device.id, uid))
                for uid, p in sorted(self.available.items())
            ],
            "online": bool(connected),
            "latency": connected.latency if connected else None,
            "notice": self.notice,
        }

    def _publish(self):
        state = self.snapshot()
        if state != self._last_snapshot:
            self._last_snapshot = state
            self.on_change(state)

    async def start(self, host="0.0.0.0", advertise=True):
        app = web.Application(client_max_size=1024)
        app.router.add_get("/ping", self._ping, allow_head=False)
        app.router.add_get("/clipboard", self._clipboard, allow_head=False)
        self.host = host
        self.runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, host, 0, ssl_context=self.identity.server)
        await self.site.start()
        self.port = self.runner.addresses[0][1]
        self.session = aiohttp.ClientSession(
            timeout=PING_TIMEOUT,
            connector=aiohttp.TCPConnector(keepalive_timeout=20, limit=16),
            auto_decompress=False, cookie_jar=aiohttp.DummyCookieJar(),
        )
        self.discovery = Discovery(self.identity.device.id, self.port, self.wake.set)
        if advertise:
            self.jobs = [asyncio.create_task(self._watch_lan()), asyncio.create_task(self._heartbeat())]
        self._publish()

    async def close(self):
        for job in self.jobs:
            job.cancel()
        await asyncio.gather(*self.jobs, return_exceptions=True)
        if self.session:
            await self.session.close()
        if self.runner:
            await self.runner.cleanup()
        if self.discovery:
            await self.discovery.close()

    async def _ping(self, request):
        return web.json_response({
            "device": asdict(self.identity.device),
            "ready": self.identity.authorized(request.transport),
        }, headers={"Cache-Control": "no-store"})

    def _authorized_pin(self, request) -> str:
        expected = self.get_pin()
        auth = request.headers.get("Authorization", "")
        scheme, _, token = auth.partition(" ")
        if not expected or scheme.lower() != "bearer" or not hmac.compare_digest(token, expected):
            raise web.HTTPUnauthorized(headers={"WWW-Authenticate": "Bearer"})
        return expected

    async def _clipboard(self, request):
        if not self.identity.authorized(request.transport):
            raise web.HTTPForbidden()
        pin = self._authorized_pin(request)
        try:
            raw_payload = await asyncio.to_thread(self.read_clipboard)
            if isinstance(raw_payload, str):
                payload = {"type": "text", "data": raw_payload} if raw_payload else {"type": "empty", "data": ""}
            elif isinstance(raw_payload, dict):
                payload = {"type": raw_payload.get("type", "empty"), "data": raw_payload.get("data", "")}
            else:
                payload = {"type": "empty", "data": ""}
            plaintext = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except Exception:
            raise web.HTTPServiceUnavailable() from None
        if not self.identity.authorized(request.transport):
            raise web.HTTPForbidden()
        if len(plaintext) > MAX_CLIPBOARD:
            raise web.HTTPRequestEntityTooLarge(max_size=MAX_CLIPBOARD, actual_size=len(plaintext))
        encrypted = encrypt_payload(plaintext, pin)
        if self.on_transfer and payload.get("type") in ("text", "image"):
            trusted = self.identity.trusted
            if trusted:
                self.on_transfer("out", payload, trusted.name)
        return web.Response(body=encrypted, content_type="application/octet-stream",
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    async def _watch_lan(self):
        while True:
            try:
                await self.discovery.refresh()
                self.notice = "" if self.discovery.addresses else "Нет подключения к локальной сети."
            except Exception:
                log.exception("mDNS initialization failed")
                self.notice = "Служба поиска недоступна. Повторяем подключение…"
            self._publish()
            await asyncio.sleep(6)

    async def _heartbeat(self):
        while True:
            self.wake.clear()
            try:
                await self.probe()
            except Exception:
                log.exception("Discovery error")
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=2.5)
            except TimeoutError:
                pass

    async def _get(self, url: str, tls, limit: int, headers=None, timeout=None) -> bytes:
        async with self.session.get(url, ssl=tls, headers=headers, timeout=timeout, allow_redirects=False) as response:
            if response.status == 401:
                raise TransferError("PIN-коды не совпадают. Задайте одинаковый PIN на обоих устройствах.")
            if response.status == 403:
                raise TransferError("Доступ запрещён. Проверьте сопряжение устройств.")
            if response.status == 413:
                raise TransferError("Содержимое буфера слишком велико. Лимит — 32 МиБ.")
            response.raise_for_status()
            if response.status != 200 or response.content_length is None or response.content_length > limit:
                raise TransferError("Некорректный ответ устройства.")
            return await response.content.readexactly(response.content_length)

    async def _probe_url(self, uid, url, client):
        # Reuse the same TLS context or Fingerprint so aiohttp can reuse a warm socket.
        if uid not in self._pins:
            self._pins[uid] = aiohttp.Fingerprint(bytes.fromhex(uid))
        pin = self._pins[uid]
        for tls in ([client, pin] if client else [pin]):
            try:
                start = time.perf_counter()
                body = await self._get(url + "/ping", tls, 8192)
                ms = round((time.perf_counter() - start) * 1000)
                data = json.loads(body)
                dev = Device(**data["device"])
                if dev.id == uid:
                    return Peer(dev, url, bool(client and tls is client and data["ready"] is True), ms)
            except (aiohttp.ClientError, OSError, TransferError, EOFError, ValueError,
                    TypeError, KeyError, AttributeError, x509.ExtensionNotFound):
                continue
        return None

    async def _probe_device(self, uid, urls, client):
        old = self.available.get(uid)
        if old and old.url in urls:
            peer = await self._probe_url(uid, old.url, client)
            if peer:
                return peer
            urls = [url for url in urls if url != old.url]
        tasks = [asyncio.create_task(self._probe_url(uid, u, client)) for u in urls]
        try:
            for task in asyncio.as_completed(tasks):
                if peer := await task:
                    return peer
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def probe(self):
        trusted = self.identity.trusted
        targets = {}
        for uid, urls in self.discovery.services.values():
            if trusted is None or trusted.id == uid:
                targets.setdefault(uid, set()).update(urls)
        self._pins = {k: v for k, v in self._pins.items() if k in targets}
        found = await asyncio.gather(*(
            self._probe_device(uid, list(urls), self.identity.client)
            for uid, urls in list(targets.items())[:32]
        ))
        if trusted is self.identity.trusted:
            self.available = {p.device.id: p for p in found if p}
            self._publish()

    async def _rebind_tls(self):
        if not self.runner:
            return
        if self.site:
            await self.site.stop()
        try:
            self.site = web.TCPSite(self.runner, self.host, self.port, ssl_context=self.identity.server)
            await self.site.start()
        except OSError:
            self.site = web.TCPSite(self.runner, self.host, 0, ssl_context=self.identity.server)
            await self.site.start()
            self.port = self.runner.addresses[0][1]
            if self.discovery:
                self.discovery.port = self.port
                self.discovery.addresses = ()

    async def pair(self, uid: str, code: str):
        peer = self.available.get(uid)
        if not peer or pair_code(self.identity.device.id, uid) != code:
            raise ValueError("Устройство недоступно. Повторите поиск.")
        self.identity.pair(peer.device)
        await self._rebind_tls()
        self.available = {uid: peer}
        self._publish()
        self.wake.set()

    async def forget(self):
        self.identity.forget()
        await self._rebind_tls()
        self.available.clear()
        self._publish()
        self.wake.set()

    async def fetch(self) -> dict[str, str]:
        peer = self.connected
        if not peer:
            raise TransferError("Нет подключения. Проверьте устройства в настройках.")
        pin = self.get_pin()
        if not pin:
            raise TransferError("Задайте секретный PIN-код в настройках.")
        trusted = self.identity.trusted
        try:
            raw = await self._get(
                peer.url + "/clipboard",
                self.identity.client,
                MAX_CLIPBOARD + 128,
                headers={"Authorization": f"Bearer {pin}"},
                timeout=CLIPBOARD_TIMEOUT,
            )
        except (OSError, aiohttp.ClientError, EOFError):
            self.wake.set()
            raise TransferError("Не удалось получить данные. Проверьте связь и буфер.") from None
        if trusted is not self.identity.trusted:
            raise TransferError("Устройство отключено.")
        try:
            plaintext = decrypt_payload(raw, pin)
        except ValueError as exc:
            raise TransferError("PIN-коды не совпадают. Задайте одинаковый PIN на обоих устройствах.") from exc
        try:
            payload = json.loads(plaintext.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise TransferError("Некорректный формат данных буфера.") from exc
        if not isinstance(payload, dict):
            raise TransferError("Некорректный формат данных буфера.")
        kind = payload.get("type")
        data = payload.get("data", "")
        if kind == "empty":
            raise TransferError("В буфере второго устройства нет данных.")
        if kind == "text":
            if not isinstance(data, str) or not data or "\x00" in data:
                raise TransferError("В буфере второго устройства нет доступного текста.")
            return {"type": "text", "data": data}
        if kind == "image":
            if not isinstance(data, str) or not data:
                raise TransferError("В буфере второго устройства нет изображения.")
            try:
                raw_img = base64.b64decode(data, validate=True)
            except Exception as exc:
                raise TransferError("Повреждённые данные изображения.") from exc
            if not raw_img:
                raise TransferError("В буфере второго устройства нет изображения.")
            return {"type": "image", "data": data}
        raise TransferError("Неподдерживаемый тип данных в буфере.")
