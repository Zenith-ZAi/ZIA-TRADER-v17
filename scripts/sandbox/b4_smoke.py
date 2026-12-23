"""Ad-hoc smoke test for B4 services on SQLite (not part of pytest suite)."""
from __future__ import annotations

import os
import sys

os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("SECRET_KEY", "smoke-" + "x" * 40)

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import database
from config.settings import Settings
from execution.live_gate import LiveGate
from security.exchange_credential_service import (
    Conflict,
    CredentialForbidden,
    ExchangeCredentialService,
)
from security.identity import (
    AccountLocked,
    AuthenticatedUser,
    AuthService,
    InvalidCredentials,
    NotFound,
    SessionInvalid,
)


class MemoryVault:
    def __init__(self):
        self.rows = {}

    def put(self, context, secret, *, session=None):
        key = tuple(sorted(context.as_dict().items()))
        version = self.rows.get(key, (None, 0))[1] + 1
        self.rows[key] = (secret, version)
        return version

    def resolve(self, context, *, session=None):
        key = tuple(sorted(context.as_dict().items()))
        if key not in self.rows:
            raise RuntimeError("missing")
        return self.rows[key][0]

    def delete(self, context, *, session=None):
        key = tuple(sorted(context.as_dict().items()))
        self.rows.pop(key, None)


def main() -> int:
    engine = create_engine("sqlite:///:memory:")
    database.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    settings = Settings(
        AUTH_MODE="database",
        AUTH_REGISTRATION_ENABLED=True,
        SECRET_KEY="k" * 40,
    )
    auth = AuthService(Session, settings)

    bootstrap = AuthenticatedUser(user_id="bootstrap", username="bootstrap", roles=["admin"])
    admin = auth.register_user(
        "rootadmin", "Str0ng-Passw0rd!", role="admin", actor=bootstrap
    )
    user = auth.register_user("trader1", "Str0ng-Passw0rd!")
    assert admin.role == "admin"

    try:
        auth.authenticate("trader1", "wrong-password")
        raise AssertionError("wrong password accepted")
    except InvalidCredentials:
        pass

    result = auth.authenticate("trader1", "Str0ng-Passw0rd!")
    tokens = result.tokens
    principal = auth.validate_access_token(tokens.access_token)
    assert principal.user_id == user.user_id

    refreshed = auth.refresh(
        tokens.refresh_token, csrf_cookie=tokens.csrf_token, csrf_header=tokens.csrf_token
    )
    assert refreshed.session_id == tokens.session_id
    try:
        auth.refresh(
            tokens.refresh_token,
            csrf_cookie=tokens.csrf_token,
            csrf_header=tokens.csrf_token,
        )
        raise AssertionError("refresh reuse accepted")
    except SessionInvalid:
        pass
    # Session was revoked by reuse detection; the new token must fail too.
    try:
        auth.validate_access_token(refreshed.access_token)
        raise AssertionError("revoked session accepted")
    except SessionInvalid:
        pass

    vault = MemoryVault()
    creds = ExchangeCredentialService(settings, Session, vault)
    admin_principal = auth.validate_access_token(
        auth.authenticate("rootadmin", "Str0ng-Passw0rd!").tokens.access_token
    )
    user_principal = auth.authenticate("trader1", "Str0ng-Passw0rd!")
    # previous login sessions were revoked; create a fresh one
    user_principal = auth.validate_access_token(
        auth.authenticate("trader1", "Str0ng-Passw0rd!").tokens.access_token
    )

    view = creds.create(
        user_principal,
        exchange="binance",
        environment="testnet",
        account_label="main",
        api_key="key-1234567890",
        api_secret="secret-1234567890",
    )
    assert view.status == "pending_validation"
    assert len(vault.rows) == 2

    try:
        creds.create(
            user_principal,
            exchange="binance",
            environment="testnet",
            account_label="main",
            api_key="key-1234567890",
            api_secret="secret-1234567890",
        )
        raise AssertionError("duplicate label accepted")
    except Conflict:
        pass

    try:
        creds.get(admin_principal, view.credential_id)
        raise AssertionError("admin read another user without scope")
    except NotFound:
        pass

    # Admin acting on the target user with explicit scope works.
    assert creds.get(admin_principal, view.credential_id, target_user_id=user.user_id)

    try:
        creds.update_secret(
            user_principal,
            view.credential_id,
            expected_version=99,
            api_key="key-1234567890",
            api_secret="secret-1234567890",
        )
        raise AssertionError("stale version accepted")
    except Conflict:
        pass

    updated = creds.update_secret(
        user_principal,
        view.credential_id,
        expected_version=view.version,
        api_key="key-abcdefghij",
        api_secret="secret-abcdefghij",
    )
    assert updated.version == view.version + 1

    creds.mark_validated(
        user.user_id,
        view.credential_id,
        passed=True,
        account_identity="SPOT",
        permissions=("SPOT",),
    )
    resolved = creds.resolve_for_execution(
        user.user_id, view.credential_id, environment="testnet"
    )
    assert resolved.credentials.api_key == "key-abcdefghij"

    try:
        creds.create(
            user_principal,
            exchange="binance",
            environment="live",
            account_label="live",
            api_key="key-1234567890",
            api_secret="secret-1234567890",
        )
        raise AssertionError("live creation accepted without admin/gate")
    except CredentialForbidden:
        pass

    revoked = creds.revoke(user_principal, view.credential_id)
    assert revoked.status == "revoked"
    assert len(vault.rows) == 0
    try:
        creds.resolve_for_execution(user.user_id, view.credential_id, environment="testnet")
        raise AssertionError("revoked credential resolved")
    except Exception:
        pass

    gate = LiveGate(settings, Session)
    decision = gate.evaluate(user.user_id, environment="live")
    assert decision.allowed is False
    assert decision.reasons

    lock_settings = Settings(
        AUTH_MODE="database",
        AUTH_REGISTRATION_ENABLED=True,
        SECRET_KEY="k" * 40,
        AUTH_LOGIN_MAX_FAILURES=2,
        AUTH_LOGIN_LOCKOUT_MINUTES=5,
    )
    lock_auth = AuthService(Session, lock_settings)
    lock_auth.register_user("locked1", "Str0ng-Passw0rd!")
    for _ in range(2):
        try:
            lock_auth.authenticate("locked1", "nope-nope-nope")
        except InvalidCredentials:
            pass
    try:
        lock_auth.authenticate("locked1", "Str0ng-Passw0rd!")
        raise AssertionError("lockout not applied")
    except AccountLocked:
        pass

    print("B4 SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
