"""TOTP (RFC 6238) em biblioteca padrão, para MFA opcional da B4.

O segredo nunca é retornado por `verify`; o enrolamento devolve o segredo uma
única vez ao usuário autenticado para configuração do aplicativo autenticador.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from typing import Callable
from urllib.parse import quote

_DIGITS = 6
_PERIOD = 30
_SECRET_BYTES = 20
_WINDOW = 1


def generate_secret() -> str:
    """Gera 160 bits de entropia em Base32 (formato dos autenticadores)."""
    return base64.b32encode(secrets.token_bytes(_SECRET_BYTES)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    value = str(secret or "").strip().upper()
    if not value:
        raise ValueError("segredo TOTP vazio")
    padding = "=" * ((8 - len(value) % 8) % 8)
    try:
        return base64.b32decode(value + padding, casefold=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("segredo TOTP inválido") from exc


def hotp(secret: str, counter: int) -> str:
    key = _decode_secret(secret)
    digest = hmac.new(key, struct.pack(">Q", int(counter)), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (
        (digest[offset] & 0x7F) << 24
        | (digest[offset + 1] & 0xFF) << 16
        | (digest[offset + 2] & 0xFF) << 8
        | (digest[offset + 3] & 0xFF)
    )
    return f"{code % (10 ** _DIGITS):0{_DIGITS}d}"


def totp(secret: str, *, timestamp: float | None = None, period: int = _PERIOD) -> str:
    now = time.time() if timestamp is None else float(timestamp)
    return hotp(secret, int(now // period))


def verify_totp(
    secret: str,
    code: str,
    *,
    timestamp: float | None = None,
    period: int = _PERIOD,
    window: int = _WINDOW,
    clock: Callable[[], float] | None = None,
) -> bool:
    candidate = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(candidate) != _DIGITS:
        return False
    now = (clock() if clock is not None else time.time()) if timestamp is None else float(timestamp)
    counter = int(now // period)
    for offset in range(-int(window), int(window) + 1):
        if hmac.compare_digest(hotp(secret, counter + offset), candidate):
            return True
    return False


def provisioning_uri(secret: str, *, username: str, issuer: str = "ZIA Trader") -> str:
    label = quote(f"{issuer}:{username}", safe="")
    return (
        f"otpauth://totp/{label}?secret={quote(secret)}"
        f"&issuer={quote(issuer)}&algorithm=SHA1&digits={_DIGITS}&period={_PERIOD}"
    )
