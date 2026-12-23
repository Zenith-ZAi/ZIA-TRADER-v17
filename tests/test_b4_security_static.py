"""B4 static security invariants: hashing, token storage, JWT, vault context, config.

These tests inspect what is actually persisted (SQLite file bytes and rows),
not only API responses, so a regression that stored plaintext would fail.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

import database
from b4_support import (
    PASSWORD,
    MemoryVault,
    create_user,
    login,
    make_auth,
    make_settings,
    sqlite_factory_file,
)
from config.startup_validation import production_configuration_errors
from security.exchange_credential_service import ExchangeCredentialService
from security.identity import SessionInvalid
from security.jwt_utils import create_access_token
from security.passwords import build_password_hasher
from security.session_tokens import hash_token

RAW_KEY = "static-key-value-0123456789"
RAW_SECRET = "static-secret-value-987654321"


def _all_text_values(factory) -> list[str]:
    values: list[str] = []
    with factory() as session:
        for table in inspect(session.get_bind()).get_table_names():
            rows = session.execute(text(f'SELECT * FROM "{table}"')).mappings().all()
            for row in rows:
                for value in row.values():
                    if isinstance(value, str):
                        values.append(value)
    return values


# ------------------------------------------------------------------ passwords
def test_argon2id_hashing_and_salts():
    hasher = build_password_hasher(make_settings())
    first = hasher.hash(PASSWORD)
    second = hasher.hash(PASSWORD)
    assert first.startswith("$argon2id$")
    assert first != second  # unique salt per hash
    assert PASSWORD not in first
    assert hasher.verify(first, PASSWORD) is True
    assert hasher.verify(first, "wrong-password") is False


# ------------------------------------------------------------- token storage
def test_refresh_token_is_only_stored_hashed():
    settings = make_settings()
    factory = sqlite_factory_file(":memory:")
    auth = make_auth(settings, factory)
    user = create_user(auth, "alice")
    _principal, tokens = login(auth, "alice")
    stored = _all_text_values(factory)
    assert tokens.refresh_token not in stored
    assert hash_token(tokens.refresh_token) in stored
    with factory() as session:
        row = session.execute(select(database.AuthRefreshTokenV1)).scalar_one()
        auth_session = session.get(database.AuthSessionV1, row.session_id)
    assert row.token_hash == hash_token(tokens.refresh_token)
    assert auth_session.user_id == user.user_id
    # CSRF token may be stored, but never the raw access token.
    assert tokens.access_token not in stored


def test_no_password_or_secret_in_audit_events():
    settings = make_settings()
    factory = sqlite_factory_file(":memory:")
    auth = make_auth(settings, factory)
    create_user(auth, "alice")
    with pytest.raises(Exception):
        auth.authenticate("alice", "wrong-password-123")
    with factory() as session:
        details = [
            row.detail_json
            for row in session.execute(select(database.AuthAuditEventV1)).scalars()
        ]
    serialized = str(details)
    assert "wrong-password-123" not in serialized
    assert PASSWORD not in serialized


# ------------------------------------------------------------------------ JWT
def test_access_token_rejects_alg_none_tampering_and_expiry():
    settings = make_settings()
    factory = sqlite_factory_file(":memory:")
    auth = make_auth(settings, factory)
    create_user(auth, "alice")
    _principal, tokens = login(auth, "alice")

    import base64
    import json

    def _segment(payload: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()

    unsigned = f"{_segment({'alg': 'none', 'typ': 'JWT'})}.{_segment({'sub': 'x', 'typ': 'access'})}."
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(unsigned)

    tampered = tokens.access_token[:-4] + ("aaaa" if not tokens.access_token.endswith("aaaa") else "bbbb")
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(tampered)

    expired = create_access_token(
        {"sub": "x", "sid": "y", "typ": "access", "ver": 1},
        expires_delta=timedelta(seconds=-5),
        secret_key=settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(expired)


def test_token_version_bump_invalidates_existing_tokens():
    settings = make_settings()
    factory = sqlite_factory_file(":memory:")
    auth = make_auth(settings, factory)
    user = create_user(auth, "alice")
    _principal, tokens = login(auth, "alice")
    assert auth.validate_access_token(tokens.access_token).username == "alice"
    with factory() as session:
        with session.begin():
            row = session.get(database.AppUserV1, user.user_id)
            row.token_version = int(row.token_version) + 1
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(tokens.access_token)


# -------------------------------------------------------------- vault context
def test_vault_context_binds_user_exchange_environment_and_credential():
    settings = make_settings()
    factory = sqlite_factory_file(":memory:")
    auth = make_auth(settings, factory)
    user = create_user(auth, "alice")
    principal, _tokens = login(auth, "alice")
    vault = MemoryVault()
    service = ExchangeCredentialService(settings, factory, vault)
    view = service.create(
        principal,
        exchange="binance",
        environment="testnet",
        account_label="alice-main",
        api_key=RAW_KEY,
        api_secret=RAW_SECRET,
    )
    contexts = [dict(key) for key in vault.rows]
    assert len(contexts) == 2
    for context in contexts:
        assert context["user_id"] == user.user_id
        assert context["exchange"] == "binance"
        assert context["environment"] == "testnet"
        assert context["credential_id"] == view.credential_id
    assert {context["secret_type"] for context in contexts} == {"api_key", "api_secret"}
    assert {value for value, _version in vault.rows.values()} == {RAW_KEY, RAW_SECRET}


def test_database_bytes_never_contain_exchange_secret():
    settings = make_settings()
    path = "/tmp/b4_static_scan.db"
    import os

    if os.path.exists(path):
        os.remove(path)
    factory = sqlite_factory_file(path)
    auth = make_auth(settings, factory)
    create_user(auth, "alice")
    principal, tokens = login(auth, "alice")
    service = ExchangeCredentialService(settings, factory, MemoryVault())
    service.create(
        principal,
        exchange="binance",
        environment="testnet",
        account_label="alice-main",
        api_key=RAW_KEY,
        api_secret=RAW_SECRET,
    )
    stored = _all_text_values(factory)
    assert all(RAW_KEY not in value and RAW_SECRET not in value for value in stored)
    with open(path, "rb") as handle:
        blob = handle.read()
    assert RAW_KEY.encode() not in blob
    assert RAW_SECRET.encode() not in blob
    assert tokens.refresh_token.encode() not in blob
    os.remove(path)


def test_service_logs_never_contain_secrets(caplog):
    caplog.set_level(logging.DEBUG)
    settings = make_settings()
    factory = sqlite_factory_file(":memory:")
    auth = make_auth(settings, factory)
    create_user(auth, "alice")
    principal, _tokens = login(auth, "alice")
    service = ExchangeCredentialService(settings, factory, MemoryVault())
    view = service.create(
        principal,
        exchange="binance",
        environment="testnet",
        account_label="alice-main",
        api_key=RAW_KEY,
        api_secret=RAW_SECRET,
    )
    resolved = service.resolve_for_execution(
        principal.user_id, view.credential_id, environment="testnet", for_validation=True
    )
    assert resolved.credentials.api_key == RAW_KEY
    assert repr(resolved.credentials) == (
        "ExchangeCredentials(provider='binance', source='vault', "
        "api_key_present=True, secret_present=True)"
    )
    assert RAW_KEY not in caplog.text
    assert RAW_SECRET not in caplog.text


# --------------------------------------------------------------------- config
def _hardened_config() -> SimpleNamespace:
    return SimpleNamespace(
        ENVIRONMENT="production",
        SECRET_KEY="prod-" + "s" * 40,
        DEMO_AUTH_ENABLED=False,
        AUTH_MODE="database",
        AUTH_COOKIE_SECURE=True,
        AUTH_COOKIE_SAMESITE="lax",
        AUTH_REGISTRATION_ENABLED=False,
        AUTH_ACCESS_TOKEN_MINUTES=15,
        AUTH_REFRESH_TOKEN_DAYS=14,
        AUTH_SESSION_ABSOLUTE_DAYS=30,
        AUTH_PASSWORD_RESET_RETURN_TOKEN=False,
        CREDENTIAL_VAULT_BACKEND="aws-kms",
        METRICS_TOKEN="m" * 40,
        EXCHANGE_CREDENTIAL_SOURCE="vault",
        AUTO_START_ENGINES=False,
        LIVE_TRADING_ENABLED=False,
        LIVE_MODE=False,
        AUTONOMOUS_TRADING_ENABLED=False,
        MANUAL_TRADING_ENABLED=False,
        NEURAL_MODELS_ENABLED=False,
        LIVE_KILL_SWITCH=True,
        SHADOW_MODE_ENABLED=True,
        BINANCE_MODE="simulated",
        REQUIRE_PERSISTENT_DATABASE=True,
        REQUIRE_PERSISTENT_REDIS=True,
        DATABASE_URL="postgresql+psycopg2://user:pass@db:5432/zia",
        REDIS_URL="redis://redis:6379/0",
        RATE_LIMIT_BACKEND="redis",
        RATE_LIMIT_REDIS_URL="redis://redis:6379/1",
        REQUIRE_ALEMBIC_HEAD=True,
    )


def test_hardened_database_mode_config_passes():
    assert production_configuration_errors(_hardened_config()) == []


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"AUTH_COOKIE_SECURE": False}, "AUTH_COOKIE_SECURE"),
        ({"AUTH_COOKIE_SAMESITE": "none"}, "AUTH_COOKIE_SAMESITE"),
        ({"AUTH_REGISTRATION_ENABLED": True}, "AUTH_REGISTRATION_ENABLED"),
        ({"AUTH_ACCESS_TOKEN_MINUTES": 120}, "AUTH_ACCESS_TOKEN_MINUTES"),
        ({"AUTH_PASSWORD_RESET_RETURN_TOKEN": True}, "AUTH_PASSWORD_RESET_RETURN_TOKEN"),
        ({"CREDENTIAL_VAULT_BACKEND": "none"}, "aws-kms"),
        ({"EXCHANGE_CREDENTIAL_SOURCE": "environment"}, "EXCHANGE_CREDENTIAL_SOURCE"),
        ({"LIVE_TRADING_ENABLED": True}, "LIVE_TRADING_ENABLED"),
        ({"BINANCE_MODE": "live"}, "live/mainnet"),
    ],
)
def test_database_mode_config_fails_closed(overrides, expected):
    config = _hardened_config()
    for key, value in overrides.items():
        setattr(config, key, value)
    errors = production_configuration_errors(config)
    assert errors, overrides
    assert any(expected in error for error in errors), errors
