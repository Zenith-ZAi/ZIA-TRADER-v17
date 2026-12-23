"""B4 live gate: per-user approval, expiry, revocation and emergency disable."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

import database
from b4_support import (
    bootstrap_actor,
    create_user,
    login,
    make_auth,
    make_settings,
    sqlite_factory,
)
from config.startup_validation import production_configuration_errors
from execution.live_gate import LiveGate, LiveGateBlocked, LiveGateForbidden
from security.identity import AuthenticatedUser, Conflict, NotFound

OPEN_FLAGS = dict(
    LIVE_KILL_SWITCH=False,
    LIVE_TRADING_ENABLED=True,
    LIVE_MODE=True,
    EXCHANGE_LIVE_CONNECTION_ENABLED=True,
    LIVE_RISK_CONFIG_APPROVED=True,
)


@pytest.fixture()
def env():
    settings = make_settings()
    factory = sqlite_factory()
    auth = make_auth(settings, factory)
    create_user(auth, "alice")
    create_user(auth, "rootadmin", role="admin")
    alice, _ = login(auth, "alice")
    admin, _ = login(auth, "rootadmin")
    gate = LiveGate(settings, factory)
    return settings, factory, auth, alice, admin, gate


def test_closed_flags_block_every_user(env):
    _settings, _factory, _auth, alice, admin, gate = env
    decision = gate.evaluate(alice.user_id, environment="live")
    assert decision.allowed is False
    assert any("kill switch" in reason for reason in decision.reasons)
    with pytest.raises(LiveGateBlocked):
        gate.require_live(alice.user_id)


def test_non_live_environment_is_not_gated_as_live(env):
    _settings, _factory, _auth, alice, _admin, gate = env
    decision = gate.evaluate(alice.user_id, environment="testnet")
    assert decision.allowed is False
    assert decision.code == "not_live_environment"


def test_request_approve_and_allow(env):
    settings, factory, _auth, alice, admin, gate = env
    gate = LiveGate(make_settings(**OPEN_FLAGS), factory)
    view = gate.request_authorization(alice, reason="manual")
    assert view.status == "pending"
    assert gate.evaluate(alice.user_id).allowed is False

    with pytest.raises(LiveGateForbidden):
        gate.approve(alice, alice.user_id)

    approved = gate.approve(admin, alice.user_id, expires_in_days=2)
    assert approved.status == "approved"
    assert approved.approved_by == admin.user_id
    decision = gate.evaluate(alice.user_id)
    assert decision.allowed is True
    gate.require_live(alice.user_id)


def test_duplicate_request_conflicts(env):
    _settings, factory, _auth, alice, _admin, _gate = env
    gate = LiveGate(make_settings(**OPEN_FLAGS), factory)
    gate.request_authorization(alice)
    with pytest.raises(Conflict):
        gate.request_authorization(alice)


def test_expired_and_revoked_authorizations_block(env):
    _settings, factory, _auth, alice, admin, _gate = env
    gate = LiveGate(make_settings(**OPEN_FLAGS), factory)
    gate.approve(admin, alice.user_id, expires_in_days=1)
    with factory() as session:
        with session.begin():
            row = session.execute(select(database.LiveAuthorizationV1)).scalar_one()
            row.expires_at = database.utc_now() - timedelta(minutes=1)
    decision = gate.evaluate(alice.user_id)
    assert decision.allowed is False
    assert any("expirada" in reason for reason in decision.reasons)

    gate.approve(admin, alice.user_id, expires_in_days=1)
    gate.revoke(admin, alice.user_id)
    decision = gate.evaluate(alice.user_id)
    assert decision.allowed is False
    assert decision.authorization_status == "revoked"
    with pytest.raises(NotFound):
        gate.revoke(admin, "00000000-0000-4000-8000-000000000000")


def test_emergency_disable_global_and_user(env):
    _settings, factory, _auth, alice, admin, _gate = env
    gate = LiveGate(make_settings(**OPEN_FLAGS), factory)
    gate.approve(admin, alice.user_id, expires_in_days=1)
    assert gate.evaluate(alice.user_id).allowed is True

    state = gate.set_emergency_disable(admin, disabled=True, reason="incident")
    assert state["scope_key"] == "global"
    assert gate.emergency_disabled() is True
    assert gate.evaluate(alice.user_id).allowed is False
    with pytest.raises(LiveGateForbidden):
        gate.set_emergency_disable(admin, disabled=False)

    gate.set_emergency_disable(admin, disabled=False, user_id=alice.user_id)
    state = gate.emergency_status()
    assert state["global"] is True  # global stays disabled until restart

    with pytest.raises(LiveGateForbidden):
        gate.set_emergency_disable(alice, disabled=True, user_id=alice.user_id)


def test_emergency_user_scope_blocks_only_that_user(env):
    _settings, factory, _auth, alice, admin, _gate = env
    auth = make_auth(make_settings(), factory)
    bob_view = auth.register_user("bob", "Str0ng-Passw0rd!")
    gate = LiveGate(make_settings(**OPEN_FLAGS), factory)
    gate.approve(admin, alice.user_id, expires_in_days=1)
    gate.approve(admin, bob_view.user_id, expires_in_days=1)
    gate.set_emergency_disable(admin, disabled=True, user_id=alice.user_id)
    assert gate.evaluate(alice.user_id).allowed is False
    assert gate.evaluate(bob_view.user_id).allowed is True


def test_authorization_views_never_contain_secrets(env):
    _settings, factory, _auth, alice, admin, _gate = env
    gate = LiveGate(make_settings(**OPEN_FLAGS), factory)
    view = gate.approve(admin, alice.user_id, expires_in_days=1, reason="ok")
    payload = view.as_dict()
    assert set(payload) == {
        "user_id",
        "status",
        "reason",
        "requested_at",
        "approved_by",
        "approved_at",
        "expires_at",
        "revoked_at",
    }


def test_production_database_auth_requires_hardened_configuration():
    errors = production_configuration_errors(
        make_settings(ENVIRONMENT="production", AUTH_MODE="database")
    )
    assert any("AUTH_COOKIE_SECURE" in error for error in errors)
    assert any("CREDENTIAL_VAULT_BACKEND" in error for error in errors)
    assert any("EXCHANGE_CREDENTIAL_SOURCE" in error for error in errors)

    good = make_settings(
        ENVIRONMENT="production",
        AUTH_MODE="database",
        AUTH_COOKIE_SECURE=True,
        AUTH_COOKIE_SAMESITE="strict",
        AUTH_REGISTRATION_ENABLED=False,
        AUTH_PASSWORD_RESET_RETURN_TOKEN=False,
        CREDENTIAL_VAULT_BACKEND="aws-kms",
        EXCHANGE_CREDENTIAL_SOURCE="vault",
        BINANCE_MODE="simulated",
        REQUIRE_PERSISTENT_DATABASE=True,
        REQUIRE_PERSISTENT_REDIS=True,
        REQUIRE_ALEMBIC_HEAD=True,
        DATABASE_URL="postgresql+psycopg2://user:pass@db:5432/zia",
        REDIS_URL="redis://redis:6379/0",
        SECRET_KEY="p" * 48,
        SHADOW_MODE_ENABLED=True,
        LIVE_KILL_SWITCH=True,
    )
    errors = production_configuration_errors(good)
    assert not [error for error in errors if "AUTH_" in error or "CREDENTIAL" in error]

    legacy_env = production_configuration_errors(
        make_settings(ENVIRONMENT="production", AUTH_MODE="env")
    )
    assert any("AUTH_USERNAME" in error for error in legacy_env)
    assert any("AUTH_PASSWORD" in error for error in legacy_env)
