"""Symmetric AES-256-GCM payload encryption with HKDF-SHA256 key derivation."""
from __future__ import annotations

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"AC1"
SALT_SIZE = 16
NONCE_SIZE = 12
TAG_SIZE = 16
HKDF_INFO = b"airclip-clipboard-aes256-gcm"


def derive_key(pin: str, salt: bytes) -> bytes:
    """Derive a 256-bit AES key from the pairing PIN using HKDF-SHA256."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=HKDF_INFO,
    ).derive(pin.encode("utf-8"))


def encrypt_payload(plaintext: bytes, pin: str) -> bytes:
    """Encrypt plaintext bytes with AES-256-GCM using a key derived from pin."""
    if not pin:
        raise ValueError("PIN must not be empty")
    salt = os.urandom(SALT_SIZE)
    nonce = os.urandom(NONCE_SIZE)
    key = derive_key(pin, salt)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, MAGIC)
    return MAGIC + salt + nonce + ciphertext


def decrypt_payload(blob: bytes, pin: str) -> bytes:
    """Decrypt an AES-256-GCM payload created by encrypt_payload."""
    if not pin:
        raise ValueError("PIN must not be empty")
    min_len = len(MAGIC) + SALT_SIZE + NONCE_SIZE + TAG_SIZE
    if len(blob) < min_len or not blob.startswith(MAGIC):
        raise ValueError("Invalid encrypted payload")
    offset = len(MAGIC)
    salt = blob[offset : offset + SALT_SIZE]
    offset += SALT_SIZE
    nonce = blob[offset : offset + NONCE_SIZE]
    ciphertext = blob[offset + NONCE_SIZE :]
    key = derive_key(pin, salt)
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, MAGIC)
    except InvalidTag as exc:
        raise ValueError("Decryption failed") from exc
