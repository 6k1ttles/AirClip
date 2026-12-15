from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
from contextlib import suppress

import ifaddr
from zeroconf import IPVersion, ServiceInfo, ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncZeroconf

SERVICE = "_airclip._tcp.local."
log = logging.getLogger(__name__)


def interfaces() -> tuple[ipaddress.IPv4Interface, ...]:
    return tuple(sorted({
        ipaddress.IPv4Interface(f"{ip.ip}/{ip.network_prefix}")
        for adapter in ifaddr.get_adapters() for ip in adapter.ips
        if ip.is_IPv4 and not ip.ip.startswith(("127.", "0."))
    }))


class Discovery:
    def __init__(self, device_id: str, port: int, changed):
        self.id = device_id
        self.port = port
        self.changed = changed
        self.addresses = ()
        self.services = {}
        self.tasks = {}
        self.zc = self.browser = self.info = None

    async def refresh(self):
        addresses = await asyncio.to_thread(interfaces)
        if addresses == self.addresses and self.browser:
            return
        await self.close()
        if not addresses:
            return
        self.addresses = addresses
        ips = [str(item.ip) for item in addresses]
        self.zc = AsyncZeroconf(interfaces=ips, ip_version=IPVersion.V4Only)
        label = "AirClip-" + self.id[:20]
        self.info = ServiceInfo(
            SERVICE, f"{label}.{SERVICE}", port=self.port, parsed_addresses=ips,
            server=f"{label}.local.", properties={"id": self.id, "v": "1"},
        )
        await self.zc.async_register_service(self.info, allow_name_change=True)
        self.browser = AsyncServiceBrowser(self.zc.zeroconf, SERVICE, handlers=[self._event])

    def _event(self, zeroconf, service_type, name, state_change):
        previous = self.tasks.pop(name, None)
        if previous:
            previous.cancel()
        if state_change == ServiceStateChange.Removed:
            if self.services.pop(name, None):
                self.changed()
        elif name != self.info.name:
            self.tasks[name] = asyncio.create_task(self._resolve(name))

    async def _resolve(self, name):
        try:
            for timeout in (1200, 2500, 5000):
                info = await self.zc.async_get_service_info(SERVICE, name, timeout=timeout)
                if info:
                    break
            if not info or not info.port or info.properties.get(b"v") != b"1":
                return
            uid = info.properties.get(b"id", b"").decode("ascii")
            if uid == self.id or not re.fullmatch("[0-9a-f]{64}", uid):
                return
            urls = []
            for address in info.parsed_addresses(IPVersion.V4Only):
                ip = ipaddress.IPv4Address(address)
                if (not ip.is_multicast and not ip.is_unspecified
                        and any(ip.is_loopback == item.ip.is_loopback and ip in item.network
                                for item in self.addresses)):
                    urls.append(f"https://{ip}:{info.port}")
            if urls:
                self.services[name] = (uid, urls)
                self.changed()
        except (ValueError, AttributeError, OSError):
            log.debug("Ignored invalid service announcement")
        finally:
            if self.tasks.get(name) is asyncio.current_task():
                self.tasks.pop(name)

    async def close(self):
        if self.browser:
            await self.browser.async_cancel()
            self.browser = None
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
        self.tasks.clear()
        if self.zc:
            try:
                if self.info:
                    with suppress(OSError):
                        goodbye = await self.zc.async_unregister_service(self.info)
                        await goodbye
            finally:
                await self.zc.async_close()
                self.zc = self.info = None
        self.addresses = ()
        self.services.clear()
        self.changed()
