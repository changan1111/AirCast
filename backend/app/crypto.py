"""Encryption of platform tokens at rest (Fernet: AES-128-CBC + HMAC-SHA256).

AIRCAST_TOKEN_ENC_KEY holds one key, or several comma-separated for rotation: the FIRST encrypts, all decrypt.
The key lives in the environment, never in the database. With no key configured, storing credentials is refused.
"""
import json

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from .config import get_settings


class CryptoError(Exception):
    pass


def _fernet():
    keys = [k.strip() for k in get_settings().token_enc_key.split(",") if k.strip()]
    if not keys:
        raise CryptoError("AIRCAST_TOKEN_ENC_KEY is not set; refusing to handle platform credentials")
    try:
        return MultiFernet([Fernet(k.encode()) for k in keys])
    except Exception:
        raise CryptoError("AIRCAST_TOKEN_ENC_KEY is not a valid Fernet key (32 url-safe base64 bytes)")


def encrypt_json(obj) -> bytes:
    return _fernet().encrypt(json.dumps(obj).encode())


def decrypt_json(blob) -> dict:
    try:
        return json.loads(_fernet().decrypt(bytes(blob)).decode())
    except InvalidToken:
        raise CryptoError("stored credentials cannot be decrypted with the configured key(s)")


def rotate(blob) -> bytes:
    """Re-encrypt with the primary key (used after adding a new key at the front of the list)."""
    return _fernet().rotate(bytes(blob))


def new_key() -> str:
    return Fernet.generate_key().decode()
