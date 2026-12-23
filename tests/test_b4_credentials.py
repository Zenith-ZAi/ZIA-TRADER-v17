"""B4 exchange credentials: ownership, optimistic version, vault contexts."""
from __future__ import annotations

import pytest
from sqlalchemy import select

import database
from b4_support import (
    MemoryVault,
    PASSWORD,
    bootstrap_actor,
    create_user,
    login,
    make_auth,
    make_settings,
    sqlite_factory,
)
from security.exchange_credential_service import (
    Conflict,
    CredentialForbidden,
    CredentialUnavailable,
    ExchangeCredentialService,
)
from security.identity import NotFound


@pytest.fixture()
def env():
    settings = make_settings()
    factory = sqlite_factory()
    auth = make_auth(settings, factory)
    create_user(auth, "alice")
    create_user(auth, "bob")
    admin = create_user(auth, "rootadmin", role="admin")
    vault = MemoryVault()
    service = ExchangeCredentialService(settings, factory, vault)
    alice, alice_tokens = login(auth, "alice")
    bob, _ = login(auth, "bob")
    admin_principal, _ = login(auth, "rootadmin")
    return {
        "settings": settings,
        "factory": factory,
        "auth": auth,
        "service": service,
        "vault": vault,
        "alice": alice,
        "bob": bob,
        "admin": admin_principal,
        "admin_view": admin,
        "alice_tokens": alice_tokens,
    }


def _create(env, principal=None, **overrides):
    values = dict(
        exchange="binance",
        environment="testnet",
        account_label="main",
        api_key="key-1234567890",
        api_secret="secret-1234567890",
    )
    values.update(overrides)
    return env["service"].create(principal or env["alice"], **values)


def test_create_is_owner_scoped_and_never_returns_secret(env):
    view = _create(env)
    assert view.user_id == env["alice"].user_id
    assert view.status == "pending_validation"
    assert view.key_version == 1 and view.secret_version == 1
    assert "secret-1234567890" not in repr(view)
    assert "key-1234567890" not in repr(view)

    mine = env["service"].list_for_user(env["alice"])
    assert [item.credential_id for item in mine] == [view.credential_id]
    assert env["service"].list_for_user(env["bob"]) == []

    with pytest.raises(NotFound):
        env["service"].get(env["bob"], view.credential_id)
    with pytest.raises(NotFound):
        env["service"].list_for_user(env["bob"], target_user_id=env["alice"].user_id)

    # Admin can act on the target user only with the explicit scope.
    assert env["service"].get(env["admin"], view.credential_id, target_user_id=env["alice"].user_id)
    with pytest.raises(NotFound):
        env["service"].get(env["admin"], view.credential_id)


def test_duplicate_active_label_conflicts_and_reuse_after_revoke(env):
    first = _create(env)
    with pytest.raises(Conflict):
        _create(env)
    env["service"].revoke(env["alice"], first.credential_id)
    second = _create(env)
    assert second.credential_id != first.credential_id


def test_optimistic_version_and_label(env):
    view = _create(env)
    with pytest.raises(Conflict):
        env["service"].update_label(
            env["alice"], view.credential_id, expected_version=99, account_label="renamed"
        )
    updated = env["service"].update_label(
        env["alice"], view.credential_id, expected_version=view.version, account_label="renamed"
    )
    assert updated.account_label == "renamed"
    assert updated.version == view.version + 1

    with pytest.raises(Conflict):
        env["service"].update_secret(
            env["alice"],
            view.credential_id,
            expected_version=view.version,
            api_key="new-key-123456",
            api_secret="new-secret-123456",
        )
    rotated = env["service"].update_secret(
        env["alice"],
        view.credential_id,
        expected_version=updated.version,
        api_key="new-key-123456",
        api_secret="new-secret-123456",
    )
    assert rotated.status == "pending_validation"
    assert rotated.validation_status == "unverified"
    assert rotated.key_version == 2


def test_vault_context_binds_key_and_secret(env):
    view = _create(env)
    from security.user_credential_vault import ExchangeSecretContext

    context_key = ExchangeSecretContext(
        user_id=env["alice"].user_id,
        exchange="binance",
        environment="testnet",
        credential_id=view.credential_id,
        secret_type="api_key",
    )
    context_secret = ExchangeSecretContext(
        user_id=env["alice"].user_id,
        exchange="binance",
        environment="testnet",
        credential_id=view.credential_id,
        secret_type="api_secret",
    )
    assert env["vault"].resolve(context_key) == "key-1234567890"
    assert env["vault"].resolve(context_secret) == "secret-1234567890"

    # A copied context (other user/environment/credential) does not decrypt.
    for field, value in (
        ("user_id", env["bob"].user_id),
        ("environment", "demo"),
        ("credential_id", "00000000-0000-4000-8000-000000000000"),
    ):
        wrong = ExchangeSecretContext(
            **{**context_key.as_dict(), field: value}
        )
        with pytest.raises(RuntimeError):
            env["vault"].resolve(wrong)


def test_resolve_requires_validation_and_matching_environment(env):
    view = _create(env)
    with pytest.raises(CredentialUnavailable):
        env["service"].resolve_for_execution(
            env["alice"].user_id, view.credential_id, environment="testnet"
        )
    env["service"].mark_validated(
        env["alice"].user_id,
        view.credential_id,
        passed=True,
        account_identity="SPOT",
        permissions=("SPOT",),
    )
    with pytest.raises(CredentialUnavailable):
        env["service"].resolve_for_execution(
            env["alice"].user_id, view.credential_id, environment="demo"
        )
    resolved = env["service"].resolve_for_execution(
        env["alice"].user_id, view.credential_id, environment="testnet"
    )
    assert resolved.credentials.api_key == "key-1234567890"
    assert resolved.credentials.secret_key == "secret-1234567890"
    assert resolved.credentials.source == "vault"
    assert "key-1234567890" not in repr(resolved)


def test_revoke_deletes_ciphertext_and_keeps_metadata(env):
    view = _create(env)
    env["service"].mark_validated(
        env["alice"].user_id, view.credential_id, passed=True, permissions=("SPOT",)
    )
    assert len(env["vault"].rows) == 2
    revoked = env["service"].revoke(env["alice"], view.credential_id)
    assert revoked.status == "revoked"
    assert env["vault"].rows == {}
    with env["factory"]() as session:
        row = session.execute(
            select(database.ExchangeCredentialV1).where(
                database.ExchangeCredentialV1.credential_id == view.credential_id
            )
        ).scalar_one()
        assert row.status == "revoked"
        assert row.encrypted_key_reference is None
        assert row.encrypted_secret_reference is None
    with pytest.raises(CredentialUnavailable):
        env["service"].resolve_for_execution(
            env["alice"].user_id, view.credential_id, environment="testnet"
        )


def test_live_requires_admin_and_gates(env):
    with pytest.raises(CredentialForbidden):
        _create(env, environment="live", account_label="live")
    with pytest.raises(CredentialForbidden):
        _create(env, principal=env["admin"], environment="live", account_label="live")


def test_vault_failure_rolls_back_metadata(env):
    env["vault"].fail_put = True
    with pytest.raises(RuntimeError):
        _create(env)
    with env["factory"]() as session:
        rows = session.execute(select(database.ExchangeCredentialV1)).scalars().all()
        assert rows == []
    assert env["vault"].rows == {}


def test_no_plaintext_persisted_anywhere(env):
    view = _create(env)
    with env["factory"]() as session:
        row = session.execute(
            select(database.ExchangeCredentialV1).where(
                database.ExchangeCredentialV1.credential_id == view.credential_id
            )
        ).scalar_one()
        blob = " ".join(str(getattr(row, column.name)) for column in row.__table__.columns)
        assert "key-1234567890" not in blob
        assert "secret-1234567890" not in blob
        ciphertexts = session.execute(
            select(database.ExchangeCredentialCiphertextV1)
        ).scalars().all()
        for item in ciphertexts:
            assert b"key-1234567890" not in bytes(item.ciphertext)
            assert b"secret-1234567890" not in bytes(item.ciphertext)


def test_durable_sql_ciphertext_store_path_with_real_cipher(tmp_path):
    """Regression: the SQL store path must bind `app.user_id` and persist.

    The injected MemoryVault bypassed `SqlExchangeCiphertextStore`; the real
    KMS run exposed an AttributeError in its `_run`. This test uses a fake KMS
    plus the real store so the path stays covered without AWS credentials.
    """
    from b4_support import MemoryKms, sqlite_factory_file
    from security.scoped_cipher import ScopedEnvelopeVault
    from security.user_credential_vault import (
        ExchangeCredentialVault,
        SqlExchangeCiphertextStore,
    )

    settings = make_settings()
    factory = sqlite_factory_file(str(tmp_path / "durable-store.db"))
    auth = make_auth(settings, factory)
    create_user(auth, "store-user")
    principal, _tokens = login(auth, "store-user")
    vault = ExchangeCredentialVault(
        ScopedEnvelopeVault(
            MemoryKms(), SqlExchangeCiphertextStore(factory), cache_ttl_seconds=0.0
        )
    )
    service = ExchangeCredentialService(settings, factory, vault)

    view = service.create(
        principal,
        exchange="binance",
        environment="testnet",
        account_label="durable",
        api_key="durable-key-value",
        api_secret="durable-secret-value",
    )
    resolved = service.resolve_for_execution(
        principal.user_id, view.credential_id, environment="testnet", for_validation=True
    )
    assert resolved.credentials.api_key == "durable-key-value"
    assert resolved.credentials.secret_key == "durable-secret-value"

    with factory() as session:
        rows = session.execute(
            select(database.ExchangeCredentialCiphertextV1)
        ).scalars().all()
        assert len(rows) == 2
        assert all(b"durable-" not in bytes(row.ciphertext) for row in rows)

    service.revoke(principal, view.credential_id)
    with factory() as session:
        assert (
            session.execute(select(database.ExchangeCredentialCiphertextV1))
            .scalars()
            .all()
            == []
        )
