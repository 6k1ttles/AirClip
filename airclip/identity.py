"""Each installation owns a self-signed TLS identity. Only its public part travels."""
from __future__ import annotations

import hashlib
import json
import secrets
import ssl
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .config import write_atomic


def fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def pair_code(first: str, second: str) -> str:
    raw = bytes.fromhex("".join(sorted((first, second))))
    digits = int.from_bytes(hashlib.sha256(raw).digest(), "big") % 10**12
    value = f"{digits:012d}"
    return f"{value[:4]} {value[4:8]} {value[8:]}"


def new_identity() -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, f"AirClip-{secrets.token_hex(6)}")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


@dataclass(frozen=True)
class Device:
    name: str
    system: str
    cert: str

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.isprintable() or not 1 <= len(self.name) <= 64:
            raise ValueError("Недопустимое имя устройства.")
        if self.system not in ("Windows", "macOS"):
            raise ValueError("Неизвестная платформа.")
        # Accept exactly one end-entity certificate, never an arbitrary CA bundle.
        cert = x509.load_pem_x509_certificate(self.cert.encode("ascii"))
        if (
            cert.public_bytes(serialization.Encoding.PEM).decode() != self.cert
            or cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
            or cert.subject != cert.issuer
        ):
            raise ValueError("Неверный сертификат устройства.")

    @property
    def id(self) -> str:
        return fingerprint(ssl.PEM_cert_to_DER_cert(self.cert))

    def public_info(self) -> dict:
        return {"id": self.id, "name": self.name, "system": self.system}


class Identity:
    def __init__(self, directory: Path, name: str, system: str):
        self.path = directory / "identity.pem"
        self.trust_path = directory / "peer.json"
        if not self.path.exists():
            write_atomic(self.path, new_identity())
            self.trust_path.unlink(missing_ok=True)
        cert = x509.load_pem_x509_certificate(self.path.read_bytes())
        self.device = Device(name, system, cert.public_bytes(serialization.Encoding.PEM).decode())
        self.server = self._new_server_context()
        self.trusted: Device | None = None
        self.client: ssl.SSLContext | None = None
        if self.trust_path.exists():
            try:
                self._trust(Device(**json.loads(self.trust_path.read_text(encoding="utf-8"))))
            except (TypeError, ValueError, AttributeError, ssl.SSLError, x509.ExtensionNotFound):
                self.trust_path.replace(self.trust_path.with_suffix(".invalid.json"))

    def _new_server_context(self) -> ssl.SSLContext:
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(self.path)
        server.verify_mode = ssl.CERT_OPTIONAL  # Anonymous discovery is limited to /ping.
        return server

    def _trust(self, peer: Device) -> None:
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        # Trust just the self-signed certificate verified on the two screens.
        # The peer may have multiple IPs and change its address on each lease.
        client.check_hostname = False
        client.load_verify_locations(cadata=peer.cert)
        client.load_cert_chain(self.path)
        server = self._new_server_context()
        server.load_verify_locations(cadata=peer.cert)
        self.server = server
        self.client = client
        self.trusted = peer

    def pair(self, peer: Device) -> None:
        if self.trusted or peer.id == self.device.id:
            raise ValueError("Сначала отключите прежнее устройство.")
        old_server = self.server
        self._trust(peer)
        try:
            write_atomic(self.trust_path, json.dumps(asdict(peer)).encode())
        except OSError:
            self.server = old_server
            self.client = self.trusted = None
            raise

    def forget(self) -> None:
        self.trust_path.unlink(missing_ok=True)
        self.server = self._new_server_context()
        self.client = self.trusted = None

    def authorized(self, transport) -> bool:
        # Check every HTTP request, including requests on previously open TLS sessions.
        tls = transport.get_extra_info("ssl_object") if transport else None
        der = tls.getpeercert(binary_form=True) if tls else None
        return bool(self.trusted and der and fingerprint(der) == self.trusted.id)
