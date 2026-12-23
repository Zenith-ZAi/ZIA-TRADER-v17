"""B4-LIVE — per-user mainnet adapter, durable arm and risk review.

Live stays disabled by policy; these tests enable the flags only in an isolated
SQLite app to prove the wiring. No real order is ever submitted.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from b4_support import (
    MemoryVault,
    create_user,
    login,
    make_auth,
    make_settings,
    make_test_app,
    sqlite_factory_file,
)
from core.execution_identity import ExecutionConnectorFactory, LiveExecutionUnavailable
from database import utc_now
from execution.live_gate import LiveGate, LiveGateBlocked
from execution.mainnet_adapter import BinanceMainnetAdapter, MainnetDisabledError
from security.exchange_credential_service import ExchangeCredentialService
from security.live_arm_store import LiveArmBlocked, LiveArmError, LiveArmInvalid, LiveArmStore

KEY = "live-key-abcdef123456"
SECRET = "live-secret-abcdef123456"


def _live_settings(**overrides):
    values = {
        "LIVE_TRADING_ENABLED": True,
        "LIVE_MODE": True,
        "SHADOW_MODE_ENABLED": False,
        "LIVE_KILL_SWITCH": False,
        "EXCHANGE_LIVE_CONNECTION_ENABLED": True,
        "LIVE_RISK_CONFIG_APPROVED": True,
    }
    values.update(overrides)
    return make_settings(**values)


@pytest.fixture()
def env(tmp_path):
    settings = _live_settings()
    factory = sqlite_factory_file(str(tmp_path / "live.db"))
    auth = make_auth(settings, factory)
    create_user(auth, "root", role="admin")
    principal, _tokens = login(auth, "root")
    gate = LiveGate(settings, factory)
    gate.approve(principal, principal.user_id)
    service = ExchangeCredentialService(settings, factory, MemoryVault())
    view = service.create(
        principal,
        exchange="binance",
        environment="live",
        account_label="main",
        api_key=KEY,
        api_secret=SECRET,
    )
    service.mark_validated(principal.user_id, view.credential_id, passed=True, permissions=("SPOT",))
    arms = LiveArmStore(factory, settings)
    return settings, factory, principal, gate, service, arms, view


def _identity(principal, credential_id):
    from core.execution_identity import ExecutionIdentity

    return ExecutionIdentity.from_user(principal, credential_id=credential_id, environment="live")


def test_live_build_requires_a_durable_arm(env):
    settings, _factory, principal, gate, service, arms, view = env
    factory = ExecutionConnectorFactory(settings, service, gate, arms=arms)
    with pytest.raises(LiveArmBlocked):
        factory.build(_identity(principal, view.credential_id))


def test_live_build_uses_the_vault_credential_and_does_not_mutate_global_settings(env):
    settings, _factory, principal, gate, service, arms, view = env
    arms.arm(principal.user_id, view.credential_id, armed_by=principal.user_id)
    connector = ExecutionConnectorFactory(settings, service, gate, arms=arms).build(
        _identity(principal, view.credential_id)
    )
    adapter = connector._adapter
    assert isinstance(adapter, BinanceMainnetAdapter)
    assert adapter.api_key == KEY
    assert adapter.secret_key == SECRET
    assert adapter.base_url == "https://api.binance.com/api"
    assert settings.BINANCE_MODE != "live"
    assert settings.BINANCE_BASE_URL != "https://api.binance.com/api"


def test_arm_for_one_credential_does_not_authorize_another(env):
    settings, _factory, principal, gate, service, arms, view = env
    arms.arm(principal.user_id, view.credential_id, armed_by=principal.user_id)
    other = "00000000-0000-4000-8000-000000000099"
    with pytest.raises(LiveArmBlocked):
        ExecutionConnectorFactory(settings, service, gate, arms=arms).build(
            _identity(principal, other)
        )


def test_risk_guard_denial_blocks_the_build(env):
    settings, _factory, principal, gate, service, arms, view = env
    arms.arm(principal.user_id, view.credential_id, armed_by=principal.user_id)
    factory = ExecutionConnectorFactory(
        settings, service, gate, arms=arms, risk_guard=lambda _i, _c: False
    )
    with pytest.raises(LiveExecutionUnavailable):
        factory.build(_identity(principal, view.credential_id))


def test_live_gate_still_blocks_without_approval(tmp_path):
    settings = _live_settings()
    factory = sqlite_factory_file(str(tmp_path / "noauth.db"))
    auth = make_auth(settings, factory)
    create_user(auth, "root", role="admin")
    principal, _tokens = login(auth, "root")
    gate = LiveGate(settings, factory)
    service = ExchangeCredentialService(settings, factory, MemoryVault())
    view = service.create(
        principal,
        exchange="binance",
        environment="live",
        account_label="main",
        api_key=KEY,
        api_secret=SECRET,
    )
    service.mark_validated(principal.user_id, view.credential_id, passed=True)
    arms = LiveArmStore(factory, settings)
    arms.arm(principal.user_id, view.credential_id, armed_by=principal.user_id)
    with pytest.raises(LiveGateBlocked):
        ExecutionConnectorFactory(settings, service, gate, arms=arms).build(
            _identity(principal, view.credential_id)
        )


def test_arm_persists_across_store_instances_and_expires(env):
    settings, factory, principal, _gate, _service, arms, view = env
    armed = arms.arm(principal.user_id, view.credential_id, armed_by=principal.user_id, ttl_seconds=1)
    reopened = LiveArmStore(factory, settings)
    assert reopened.require_armed(principal.user_id, view.credential_id).credential_id == view.credential_id
    later = LiveArmStore(factory, settings, now=lambda: armed.expires_at + timedelta(seconds=1))
    with pytest.raises(LiveArmBlocked):
        later.require_armed(principal.user_id, view.credential_id)


def test_disarm_and_invalid_ttl(env):
    settings, factory, principal, _gate, _service, arms, view = env
    arms.arm(principal.user_id, view.credential_id, armed_by=principal.user_id)
    assert arms.disarm(principal.user_id, actor=principal.user_id) is True
    with pytest.raises(LiveArmBlocked):
        arms.require_armed(principal.user_id, view.credential_id)
    with pytest.raises(LiveArmInvalid):
        arms.arm(principal.user_id, view.credential_id, armed_by=principal.user_id, ttl_seconds=0)


def test_arm_requires_approved_risk_configuration(tmp_path):
    settings = _live_settings()
    factory = sqlite_factory_file(str(tmp_path / "norisk.db"))
    auth = make_auth(settings, factory)
    create_user(auth, "root", role="admin")
    principal, _tokens = login(auth, "root")
    service = ExchangeCredentialService(settings, factory, MemoryVault())
    view = service.create(
        principal,
        exchange="binance",
        environment="live",
        account_label="main",
        api_key=KEY,
        api_secret=SECRET,
    )
    without_review = LiveArmStore(factory, _live_settings(LIVE_RISK_CONFIG_APPROVED=False))
    with pytest.raises(LiveArmError):
        without_review.arm(principal.user_id, view.credential_id, armed_by=principal.user_id)


def test_mainnet_adapter_still_blocks_orders_with_kill_switch(env):
    settings, _factory, principal, gate, service, arms, view = env
    arms.arm(principal.user_id, view.credential_id, armed_by=principal.user_id)
    adapter = ExecutionConnectorFactory(settings, service, gate, arms=arms).build(
        _identity(principal, view.credential_id)
    )._adapter
    adapter.kill_switch_enabled = True  # evita qualquer POST real
    with pytest.raises(MainnetDisabledError):
        asyncio.run(adapter.place_order("BTCUSDT", "buy", "market", 0.001, client_order_id="zia-live-1"))


# ------------------------------------------------------------------ API
@pytest.fixture()
def api_env(tmp_path, monkeypatch):
    settings = _live_settings()
    factory = sqlite_factory_file(str(tmp_path / "live_api.db"))
    auth = make_auth(settings, factory)
    create_user(auth, "root", role="admin")
    principal, tokens = login(auth, "root")
    gate = LiveGate(settings, factory)
    gate.approve(principal, principal.user_id)
    service = ExchangeCredentialService(settings, factory, MemoryVault())
    view = service.create(
        principal,
        exchange="binance",
        environment="live",
        account_label="main",
        api_key=KEY,
        api_secret=SECRET,
    )
    service.mark_validated(principal.user_id, view.credential_id, passed=True)
    testnet_view = service.create(
        principal,
        exchange="binance",
        environment="testnet",
        account_label="sandbox",
        api_key="testnet-key-123456",
        api_secret="testnet-secret-123456",
    )
    service.mark_validated(principal.user_id, testnet_view.credential_id, passed=True)
    arms = LiveArmStore(factory, settings)
    app = make_test_app(settings, factory, monkeypatch)
    with TestClient(app) as client:
        app.state.auth_service = auth
        app.state.credential_service = service
        app.state.live_arm_store = arms
        app.state.execution_factory = ExecutionConnectorFactory(settings, service, gate, arms=arms)
        yield client, tokens.access_token, view, service, testnet_view


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_api_arm_status_disarm(api_env):
    client, token, view, _service, _testnet = api_env
    created = client.post(
        "/admin/live/arm",
        json={"credential_id": view.credential_id, "ttl_seconds": 600, "reason": "homolog"},
        headers=_headers(token),
    )
    assert created.status_code == 200, created.text
    assert created.json()["credential_id"] == view.credential_id
    status = client.get("/admin/live/arm", headers=_headers(token))
    assert status.status_code == 200
    assert status.json()["armed"] is True
    removed = client.delete("/admin/live/arm", headers=_headers(token))
    assert removed.status_code == 200
    assert client.get("/admin/live/arm", headers=_headers(token)).json()["armed"] is False


def test_api_arm_rejects_unknown_or_testnet_credential(api_env):
    client, token, _view, _service, testnet_view = api_env
    missing = client.post(
        "/admin/live/arm",
        json={"credential_id": "00000000-0000-4000-8000-000000000099"},
        headers=_headers(token),
    )
    assert missing.status_code == 404
    testnet = client.post(
        "/admin/live/arm",
        json={"credential_id": testnet_view.credential_id},
        headers=_headers(token),
    )
    assert testnet.status_code == 403
    assert testnet.json()["detail"]["code"] == "live_arm_credential_invalid"
