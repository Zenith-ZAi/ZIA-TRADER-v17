"""Shared helpers for the B4 test-suite (identity, vault, gate, API)."""
from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import database
from config.settings import Settings

PASSWORD = "Str0ng-Passw0rd!"


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "ENVIRONMENT": "development",
        "AUTO_START_ENGINES": False,
        "AUTH_MODE": "database",
        "AUTH_REGISTRATION_ENABLED": True,
        "SECRET_KEY": "test-" + "k" * 40,
        "DATABASE_URL": "sqlite://",
        "AUTH_PASSWORD_RESET_RETURN_TOKEN": True,
        "EXCHANGE_CREDENTIAL_PROVIDER": "binance",
        "BINANCE_BASE_URL_TESTNET": "https://testnet.binance.vision/api",
        "BINANCE_BASE_URL_DEMO": "https://demo-api.binance.com/api",
        "BINANCE_LIVE_BASE_URL": "https://api.binance.com/api",
        "EXCHANGE_LIVE_CONNECTION_ENABLED": False,
        "LIVE_RISK_CONFIG_APPROVED": False,
        "LIVE_KILL_SWITCH": True,
        "LIVE_TRADING_ENABLED": False,
        "LIVE_MODE": False,
        "SHADOW_MODE_ENABLED": True,
    }
    values.update(overrides)
    return Settings(**values)


def sqlite_factory():
    engine = create_engine("sqlite:///:memory:")
    database.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def sqlite_factory_file(path: str):
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


class MemoryVault:
    """In-memory KMS-like vault keyed by the full context."""

    def __init__(self) -> None:
        self.rows: dict[tuple[tuple[str, str], ...], tuple[str, int]] = {}
        self.fail_put = False
        self.fail_resolve = False

    @staticmethod
    def _key(context: Any) -> tuple[tuple[str, str], ...]:
        return tuple(sorted(context.as_dict().items()))

    def put(self, context: Any, secret: str, *, session: Any = None) -> int:
        if self.fail_put:
            raise RuntimeError("kms unavailable")
        key = self._key(context)
        version = self.rows.get(key, (None, 0))[1] + 1
        self.rows[key] = (secret, version)
        return version

    def resolve(self, context: Any, *, session: Any = None) -> str:
        if self.fail_resolve:
            raise RuntimeError("kms unavailable")
        key = self._key(context)
        if key not in self.rows:
            raise RuntimeError("missing")
        return self.rows[key][0]

    def delete(self, context: Any, *, session: Any = None) -> None:
        self.rows.pop(self._key(context), None)


class MemoryKms:
    """Deterministic KMS stand-in that binds ciphertext to the full context."""

    def __init__(self) -> None:
        self.rows: dict[tuple[tuple[str, str], ...], bytes] = {}

    @staticmethod
    def _key(context: Any) -> tuple[tuple[str, str], ...]:
        return tuple(sorted(dict(context).items()))

    def encrypt(self, plaintext: bytes, *, context: Any) -> bytes:
        self.rows[self._key(context)] = bytes(plaintext)
        return b"fake-kms:" + repr(self._key(context)).encode()

    def decrypt(self, blob: bytes, *, context: Any) -> bytes:
        key = self._key(context)
        if blob != b"fake-kms:" + repr(key).encode() or key not in self.rows:
            raise RuntimeError("contexto de KMS não corresponde")
        return self.rows[key]


class MemoryUserCipher:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], str] = {}

    def put(self, context: Any, secret: str, *, session: Any = None) -> int:
        self.rows[(context.user_id, context.secret_type)] = secret
        return 1

    def resolve(self, context: Any, *, session: Any = None) -> str:
        key = (context.user_id, context.secret_type)
        if key not in self.rows:
            raise RuntimeError("missing")
        return self.rows[key]

    def delete(self, context: Any, *, session: Any = None) -> None:
        self.rows.pop((context.user_id, context.secret_type), None)


BOOTSTRAP = None


def bootstrap_actor():
    from security.identity import AuthenticatedUser

    global BOOTSTRAP
    if BOOTSTRAP is None:
        BOOTSTRAP = AuthenticatedUser(
            user_id="00000000-0000-4000-8000-000000000000",
            username="bootstrap",
            roles=["admin", "trader"],
        )
    return BOOTSTRAP


def make_auth(settings: Settings, session_factory, cipher: Any = None):
    from security.identity import AuthService

    return AuthService(session_factory, settings, secret_cipher=cipher or MemoryUserCipher())


def create_user(auth, username: str, *, role: str = "trader", password: str = PASSWORD):
    return auth.register_user(username, password, role=role, actor=bootstrap_actor())


def login(auth, username: str, password: str = PASSWORD):
    result = auth.authenticate(username, password)
    assert result.tokens is not None
    return auth.validate_access_token(result.tokens.access_token), result.tokens


class FakeRuntime:
    def __init__(self, session_factory) -> None:
        self.db_manager = SimpleNamespace(SessionLocal=session_factory)
        self.trading_manager = SimpleNamespace()

    async def close(self) -> None:
        return None


def make_test_app(settings: Settings, session_factory, monkeypatch=None):
    """Build the real app factory with an injected SQLite runtime."""
    import monitoring.telemetry.telemetry_setup as telemetry

    if monkeypatch is not None:
        monkeypatch.setattr(telemetry, "setup_telemetry", lambda *_a, **_k: None)
    else:  # pragma: no cover - convenience for ad-hoc scripts
        telemetry.setup_telemetry = lambda *_a, **_k: None
    from api.application import create_app

    async def runtime_builder(_settings):
        return FakeRuntime(session_factory)

    return create_app(settings, runtime_builder=runtime_builder)


def has_postgres() -> bool:
    return bool(os.getenv("TEST_DATABASE_URL"))


def postgres_factory(database_url: str):
    engine = create_engine(database_url, pool_pre_ping=True)
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    config.set_main_option("script_location", "migrations")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")
    return engine, sessionmaker(bind=engine)


def drop_b4_tables(engine) -> None:
    from sqlalchemy import text

    with engine.begin() as conn:
        for table in (
            "live_execution_arm_v1",
            "exchange_credential_ciphertext_v1",
            "exchange_credential_v1",
            "user_secret_ciphertext_v1",
            "user_mfa_v1",
            "password_reset_v1",
            "auth_audit_event_v1",
            "auth_login_attempt_v1",
            "auth_refresh_token_v1",
            "auth_session_v1",
            "live_authorization_v1",
            "execution_control_v1",
            "app_user_v1",
        ):
            conn.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))
