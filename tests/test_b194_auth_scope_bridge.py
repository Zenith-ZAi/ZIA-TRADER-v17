from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.auth_scope_bridge import (
    AuthScopeBridgeError,
    DEFAULT_DATABASE_ISSUER,
    caller_from_verified_identity,
    resolve_verified_account_scope,
)
from core.client_scope import ScopeResolutionError
from database import Base, BrokerAccountV1, PrincipalV1, TenantMembershipV1, TenantV1


@dataclass
class _VerifiedUser:
    user_id: str
    username: str


def _session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_caller_from_verified_identity_rejects_demo_and_missing_subject():
    with pytest.raises(AuthScopeBridgeError):
        caller_from_verified_identity({"username": "demo", "auth_mode": "demo", "user_id": "u-1"})
    with pytest.raises(AuthScopeBridgeError):
        caller_from_verified_identity({"username": "anon", "auth_mode": "database"})
    with pytest.raises(AuthScopeBridgeError):
        caller_from_verified_identity(None)


def test_caller_from_verified_identity_accepts_database_user():
    caller = caller_from_verified_identity(_VerifiedUser(user_id="user-123", username="alice"))
    assert caller.issuer == DEFAULT_DATABASE_ISSUER
    assert caller.subject == "user-123"


def test_resolve_verified_account_scope_enforces_tenant_isolation():
    session = _session()
    now = datetime.now(timezone.utc)
    tenant_a = str(uuid4())
    tenant_b = str(uuid4())
    account_a = str(uuid4())
    account_b = str(uuid4())
    principal_id = str(uuid4())

    session.add_all([
        TenantV1(id=tenant_a, name="tenant-a", status="active", created_at=now),
        TenantV1(id=tenant_b, name="tenant-b", status="active", created_at=now),
        PrincipalV1(
            id=principal_id,
            issuer=DEFAULT_DATABASE_ISSUER,
            subject="user-a",
            status="active",
            created_at=now,
        ),
        TenantMembershipV1(
            tenant_id=tenant_a,
            principal_id=principal_id,
            role="trader",
            status="active",
            created_at=now,
        ),
        BrokerAccountV1(
            id=account_a,
            tenant_id=tenant_a,
            venue="binance",
            environment="testnet",
            account_ref="acct-a",
            status="active",
            created_at=now,
        ),
        BrokerAccountV1(
            id=account_b,
            tenant_id=tenant_b,
            venue="binance",
            environment="testnet",
            account_ref="acct-b",
            status="active",
            created_at=now,
        ),
    ])
    session.commit()

    caller, scope = resolve_verified_account_scope(
        session,
        identity={"user_id": "user-a", "auth_mode": "database"},
        tenant_id=tenant_a,
        account_id=account_a,
        required_role="trader",
    )
    assert caller.subject == "user-a"
    assert scope.tenant_id == tenant_a
    assert scope.account_id == account_a

    # Cross-tenant access must fail closed.
    with pytest.raises(ScopeResolutionError):
        resolve_verified_account_scope(
            session,
            identity={"user_id": "user-a", "auth_mode": "database"},
            tenant_id=tenant_b,
            account_id=account_b,
            required_role="trader",
        )
    session.close()
