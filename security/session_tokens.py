"""Opaque session tokens and pseudonymization helpers (B4).

Refresh tokens and CSRF tokens are random and never stored in plaintext: the
database keeps only SHA-256 hashes. IP/user-agent are HMAC-pseudonymized so the
audit trail does not become a PII store.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

_REFRESH_BYTES = 48
_CSRF_BYTES = 32


@dataclass(frozen=True)
class SessionTokens:
    """Valores entregues ao cliente; nunca persistidos em claro."""

    access_token: str
    refresh_token: str
    csrf_token: str
    expires_in: int
    session_id: str
    mfa_verified: bool = False

    def __repr__(self) -> str:  # pragma: no cover - evita vazar tokens
        return (
            f"SessionTokens(session_id={self.session_id!r}, expires_in={self.expires_in}, "
            f"mfa_verified={self.mfa_verified})"
        )


def new_refresh_token() -> str:
    return secrets.token_urlsafe(_REFRESH_BYTES)


def new_csrf_token() -> str:
    return secrets.token_urlsafe(_CSRF_BYTES)


def hash_token(token: str) -> str:
    """Hash determinístico usado como índice de lookup do refresh token."""
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def pseudonymize(value: str | None, secret: str) -> str | None:
    """HMAC-SHA256 com pepper do servidor; nunca guarda IP/UA em claro."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return hmac.new(
        str(secret).encode("utf-8"), text.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def constant_time_token_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(str(left).encode("utf-8"), str(right).encode("utf-8"))
