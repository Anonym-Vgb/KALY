"""TOTP, recovery-code, and secret-encryption helpers for owner MFA.

Compatible with authenticator apps; cryptography is used for encrypting the seed at rest.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def totp_code(secret: str, at: float | None = None, *, step: int = 30, digits: int = 6) -> str:
    normalized = "".join(str(secret or "").upper().split())
    padded = normalized + "=" * ((8 - len(normalized) % 8) % 8)
    key = base64.b32decode(padded, casefold=True)
    counter = int((time.time() if at is None else at) // step)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % (10 ** digits)).zfill(digits)


def verify_totp(secret: str, supplied: str, at: float | None = None, *, window: int = 1) -> bool:
    code = "".join(ch for ch in str(supplied or "") if ch.isdigit())
    if len(code) != 6 or not secret:
        return False
    current = time.time() if at is None else at
    for offset in range(-max(0, window), max(0, window) + 1):
        try:
            expected = totp_code(secret, current + (offset * 30))
        except (ValueError, TypeError):
            return False
        if hmac.compare_digest(expected, code):
            return True
    return False


def _normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


def _recovery_hash(code: str, pepper: str) -> str:
    normalized = _normalize_recovery_code(code)
    return hmac.new(str(pepper).encode("utf-8"), normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_recovery_codes(count: int = 10, pepper: str = "") -> tuple[list[str], list[str]]:
    count = max(1, min(20, int(count)))
    clear_codes = [f"{secrets.token_hex(4)}-{secrets.token_hex(4)}".upper() for _ in range(count)]
    return clear_codes, [_recovery_hash(code, pepper) for code in clear_codes]


def consume_recovery_code(supplied: str, hashes: list[str], pepper: str) -> tuple[bool, list[str]]:
    candidate = _recovery_hash(supplied, pepper)
    matched = None
    # Compare each stored digest to avoid leaking the matching list position.
    for index, saved in enumerate(list(hashes or [])):
        if hmac.compare_digest(candidate, str(saved)):
            matched = index
    if matched is None:
        return False, list(hashes or [])
    updated = list(hashes or [])
    updated.pop(matched)
    return True, updated


def otpauth_uri(secret: str, account_name: str, issuer: str = "Campus Numerique") -> str:
    label = quote(f"{issuer}:{account_name}", safe="")
    return (f"otpauth://totp/{label}?secret={quote(secret)}&issuer={quote(issuer)}"
            "&algorithm=SHA1&digits=6&period=30")


def _totp_cipher(master_secret: str) -> Fernet:
    """Derive a Fernet key from the stable deployment secret."""
    material = hashlib.sha256(('campus-owner-totp-v1|' + str(master_secret)).encode('utf-8')).digest()
    return Fernet(base64.urlsafe_b64encode(material))


def encrypt_owner_payload(value: str, master_secret: str) -> str:
    """Encrypt a short sensitive server-side payload using the stable deployment secret."""
    raw = str(value or '')
    if not raw or raw.startswith('fernet:v1:'):
        return raw
    return 'fernet:v1:' + _totp_cipher(master_secret).encrypt(raw.encode('utf-8')).decode('ascii')


def decrypt_owner_payload(stored_value: str, master_secret: str) -> str:
    """Decrypt a payload. Legacy plain values are returned for upgrade migration."""
    raw = str(stored_value or '')
    if not raw.startswith('fernet:v1:'):
        return raw
    try:
        return _totp_cipher(master_secret).decrypt(raw[len('fernet:v1:'):].encode('ascii')).decode('utf-8')
    except (InvalidToken, ValueError, UnicodeError):
        return ''


def protect_totp_secret(secret: str, master_secret: str) -> str:
    """Encrypt an authenticator seed for storage in the application database."""
    return encrypt_owner_payload(secret, master_secret)


def reveal_totp_secret(stored_value: str, master_secret: str) -> str:
    """Decrypt an authenticator seed, preserving compatibility with legacy plain values."""
    return decrypt_owner_payload(stored_value, master_secret)
