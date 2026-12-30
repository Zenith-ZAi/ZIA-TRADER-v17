"""Fail-closed bridge from verified API identity to ``core.client_scope.TrustedCaller``.

This module integrates the canonical B4 authentication boundary
(``api/dependencies.py`` / ``security/identity.py``) with the tenant-scoped
repository boundary (``core/client_scope.py``), the KMS lease vault
(``core/credential_vault.py``), and the read-only exchange gateway
(``execution/exchange_gateway.py``) without creating a competing identity or
credential source.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import Session

from core.client_scope import (
    ClientScope,
    ScopeResolutionError,
    TrustedCaller,
    resolve_client_scope,
    trusted_authenticated_caller,
)

DEFAULT_DATABASE_ISSUER = "zia-trader:database"


class AuthScopeBridgeError(ScopeResolutionError):
    """Raised when an authenticated identity cannot be bound safely to a tenant scope."""


def caller_from_verified_identity(
    identity: Any,
    *,
    issuer: str = DEFAULT_DATABASE_ISSUER,
) -> TrustedCaller:
    """Convert an already-verified backend identity into a ``TrustedCaller``.

    Accepts either a B4 ``AuthenticatedUser`` object (with ``user_id``) or a
    verified ``dict`` from ``api/dependencies.py`` that carries ``user_id`` and
    ``auth_mode == 'database'`` (or an explicit verified ``subject``).
    Legacy ``demo`` or unverified payloads fail closed.
    """
    if not isinstance(issuer, str) or not issuer.strip() or issuer != issuer.strip():
        raise AuthScopeBridgeError("client scope unavailable")

    subject: str | None = None
    if isinstance(identity, Mapping):
        auth_mode = str(identity.get("auth_mode") or "").strip().lower()
        if auth_mode == "demo":
            raise AuthScopeBridgeError("client scope unavailable")
        raw_subject = identity.get("user_id") or identity.get("subject")
        if isinstance(raw_subject, str) and raw_subject.strip():
            subject = raw_subject.strip()
    else:
        raw_subject = getattr(identity, "user_id", None)
        if isinstance(raw_subject, str) and raw_subject.strip():
            subject = raw_subject.strip()

    if not subject:
        raise AuthScopeBridgeError("client scope unavailable")

    try:
        return trusted_authenticated_caller(issuer=issuer, subject=subject)
    except ValueError:
        raise AuthScopeBridgeError("client scope unavailable") from None


def resolve_verified_account_scope(
    session: Session,
    *,
    identity: Any,
    tenant_id: str,
    account_id: str,
    required_role: str = "trader",
    issuer: str = DEFAULT_DATABASE_ISSUER,
) -> tuple[TrustedCaller, ClientScope]:
    """Bind a verified identity to an active tenant/account scope in one fail-closed step."""
    caller = caller_from_verified_identity(identity, issuer=issuer)
    scope = resolve_client_scope(
        session,
        caller=caller,
        tenant_id=tenant_id,
        account_id=account_id,
        required_role=required_role,
    )
    return caller, scope


__all__ = [
    "AuthScopeBridgeError",
    "DEFAULT_DATABASE_ISSUER",
    "caller_from_verified_identity",
    "resolve_verified_account_scope",
]
