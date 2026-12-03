"""Cryptographic helpers for Suunto mobile protocol authentication.

Implements:
- Obfuscated key derivation (Base64 + repeating XOR with UTF-8 replacement)
- PBKDF2-HMAC-SHA1 + RFC 4226/6238 6-digit TOTP
- SHA-256 request parameter signing for email/password login
- Mainland China E.164 phone number normalization
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
from typing import Iterable

_DEFAULT_SIGN_SEGMENTS = (
    "FBkubDYmN28bWVQLLTsWFxcmaRB",
    "fN2AqIBc/IRAoNgshbxgnOGUVGlU3LC0xL0AuXXXXMXY",
    "RWQ4zIi0PWz4hekc1QGNTPlciNhEKV1teYSIkDGYY",
)

_DEFAULT_OTP_SEGMENTS = (
    "FBkubDYmN28bWVQLLTsWWhI+NAtILCNlPQc5Y",
    "BgiMRYjKA99Jj4HHFIqLmomOFttBQchNzcZU0QrODcDWz4hekc1QGNTPlciNhEKGl5GPDkzFyVX",
)

_DEFAULT_OTP_MASK = "Bh8nsTyCeC0Ql2drMen78awk84AE3ZxW"

FALLBACK_OTP_SALT = "totp.validation.dummy.email@suunto.com"


def xor_mask(text: str, mask: str) -> bytes:
    """Byte-wise repeating XOR of UTF-8 encoded `text` against `mask`."""
    src = text.encode("utf-8")
    key = mask.encode("utf-8")
    klen = len(key)
    return bytes(b ^ key[i % klen] for i, b in enumerate(src))


def _unmask_secret(segments: Iterable[str], mask: str) -> str:
    raw = base64.b64decode("".join(segments))
    decoded = raw.decode("utf-8", errors="replace")
    return xor_mask(decoded, mask).decode("utf-8", errors="replace")


def build_signing_secret(app_id: str) -> str:
    """Derive the HMAC/SHA-256 signing secret bound to `app_id`."""
    env_override = os.environ.get("SUUNTOIUM_SIGN_SECRET")
    if env_override:
        return env_override
    return _unmask_secret(_DEFAULT_SIGN_SEGMENTS, app_id)


def build_otp_master() -> str:
    """Derive the shared PBKDF2 master password for TOTP generation."""
    env_override = os.environ.get("SUUNTOIUM_OTP_MASTER")
    if env_override:
        return env_override
    return _unmask_secret(_DEFAULT_OTP_SEGMENTS, _DEFAULT_OTP_MASK)


def derive_otp_key(salt: str) -> bytes:
    """Derive a 32-byte key via PBKDF2-HMAC-SHA1 (100 iterations, low-8-bit char bytes)."""
    master = build_otp_master()
    pwd_bytes = bytes(ord(ch) & 0xFF for ch in master)
    return hashlib.pbkdf2_hmac("sha1", pwd_bytes, salt.encode("utf-8"), 100, dklen=32)


def compute_hotp(key: bytes, counter: int) -> str:
    """Compute a 6-digit RFC 4226 HOTP token."""
    msg = struct.pack(">Q", counter)
    mac = hmac.new(key, msg, hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    truncated = (
        ((mac[offset] & 0x7F) << 24)
        | (mac[offset + 1] << 16)
        | (mac[offset + 2] << 8)
        | mac[offset + 3]
    )
    return f"{truncated % 1_000_000:06d}"


def compute_totp(salt: str, *, offset_ms: int = 0, now_ms: int | None = None) -> str:
    """Generate a 30-second-window 6-digit TOTP for `salt`."""
    effective_salt = salt or FALLBACK_OTP_SALT
    key = derive_otp_key(effective_salt)
    ts = now_ms if now_ms is not None else epoch_ms()
    return compute_hotp(key, (ts + offset_ms) // 30_000)


def sign_login_payload(endpoint: str, pairs: Iterable[tuple[str, str]], app_id: str) -> str:
    """Create the URL-safe Base64 SHA-256 signature for password login requests."""
    chunks = [f"POST&{endpoint}"]
    for k, v in pairs:
        chunks.append(f"&{k}={v}")
    chunks.append(f"&secret={build_signing_secret(app_id)}")
    digest = hashlib.sha256("".join(chunks).encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def generate_nonce() -> str:
    """Generate a 16-byte URL-safe Base64 nonce without padding."""
    return base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b"=").decode("ascii")


def epoch_ms() -> int:
    return int(time.time() * 1000)


def format_e164_phone(raw_phone: str) -> str:
    """Normalize phone input into E.164 format (auto-prefixing +86 for 11-digit CN mobile numbers)."""
    digits = "".join(ch for ch in raw_phone.strip() if ch.isdigit() or ch == "+")
    if not digits:
        raise ValueError("Phone number must not be empty.")
    if digits.startswith("+"):
        return digits
    if len(digits) == 11 and digits.startswith("1"):
        return f"+86{digits}"
    if len(digits) == 13 and digits.startswith("861"):
        return f"+{digits}"
    return f"+{digits}"
