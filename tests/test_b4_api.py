"""B4 end-to-end API tests: identity cookies, credential ownership and live admin.

The app is the real `create_app` factory running with SQLite and injected
B4 services (in-memory vault + fake validation manager), so routes, dependency
wiring, ownership checks and response shapes are all exercised over HTTP.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from b4_support import (
    PASSWORD,
    MemoryVault,
    bootstrap_actor,
    create_user,
    login,
    make_auth,
    make_settings,
    make_test_app,
    sqlite_factory_file,
)
from security.exchange_connection_manager import ValidationResult
from security.exchange_credential_service import ExchangeCredentialService

SECRET_KEY_VALUE = "api-key-alice-123456"
SECRET_SECRET_VALUE = "api-secret-alice-123456"


class FakeManager:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, str]] = []
        self.result = ValidationResult(
            passed=True,
            status="valid",
            account_identity="alice-account",
            permissions=("read", "spot"),
            http_status=200,
            latency_ms=12,
        )

    def validate(self, *, exchange, environment, credentials):
        self.calls.append(
            (exchange, environment, credentials.api_key, credentials.secret_key)
        )
        return self.result


@pytest.fixture()
def env(tmp_path, monkeypatch):
    settings = make_settings()
    factory = sqlite_factory_file(str(tmp_path / "b4_api.db"))
    auth = make_auth(settings, factory)
    alice = create_user(auth, "alice")
    bob = create_user(auth, "bob")
    admin = create_user(auth, "root", role="admin")
    app = make_test_app(settings, factory, monkeypatch)
    vault = MemoryVault()
    service = ExchangeCredentialService(settings, factory, vault)
    manager = FakeManager()
    with TestClient(app) as client:
        app.state.auth_service = auth
        app.state.credential_service = service
        app.state.connection_manager = manager
        yield SimpleNamespace(
            client=client,
            auth=auth,
            vault=vault,
            manager=manager,
            service=service,
            alice=alice,
            bob=bob,
            admin=admin,
        )


def _token(auth, username):
    _principal, tokens = login(auth, username)
    return tokens.access_token


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _create(env, token, *, environment="testnet", label="alice-main", target=None):
    params = {"target_user_id": target} if target else {}
    return env.client.post(
        "/exchange-credentials",
        json={
            "exchange": "binance",
            "environment": environment,
            "account_label": label,
            "api_key": SECRET_KEY_VALUE,
            "api_secret": SECRET_SECRET_VALUE,
        },
        headers=_headers(token),
        params=params,
    )


# ---------------------------------------------------------------- identity
def test_login_me_and_legacy_password_flow(env):
    token = _token(env.auth, "alice")
    me = env.client.get("/auth/me", headers=_headers(token))
    assert me.status_code == 200
    assert me.json()["username"] == "alice"

    no_token = env.client.get("/auth/me")
    assert no_token.status_code == 401

    login_response = env.client.post(
        "/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert login_response.status_code == 200
    cookie_header = " ".join(login_response.headers.get_list("set-cookie"))
    assert "zia_refresh=" in cookie_header and "HttpOnly" in cookie_header
    assert "zia_csrf=" in cookie_header
    assert "refresh_token" not in login_response.json()


def test_logout_revokes_session(env):
    token = _token(env.auth, "alice")
    logout = env.client.post("/auth/logout", headers=_headers(token))
    assert logout.status_code == 200
    after = env.client.get("/auth/me", headers=_headers(token))
    assert after.status_code == 401


# -------------------------------------------------------------- credentials
def test_create_returns_metadata_only_and_never_echoes_secret(env):
    token = _token(env.auth, "alice")
    response = _create(env, token)
    assert response.status_code == 201, response.text
    body = response.json()
    raw = json.dumps(body)
    assert SECRET_KEY_VALUE not in raw
    assert SECRET_SECRET_VALUE not in raw
    assert "api_key" not in body and "api_secret" not in body
    assert body["environment"] == "testnet"
    assert body["status"] == "pending_validation"
    assert body["user_id"] == env.alice.user_id
    # Secret lives in the vault only.
    assert len(env.vault.rows) == 2


def test_owner_isolation_and_admin_override(env):
    alice_token = _token(env.auth, "alice")
    bob_token = _token(env.auth, "bob")
    admin_token = _token(env.auth, "root")
    credential = _create(env, alice_token).json()

    bob_list = env.client.get("/exchange-credentials", headers=_headers(bob_token))
    assert bob_list.status_code == 200 and bob_list.json() == []

    bob_get = env.client.get(
        f"/exchange-credentials/{credential['credential_id']}", headers=_headers(bob_token)
    )
    assert bob_get.status_code == 404

    bob_target = env.client.get(
        "/exchange-credentials",
        headers=_headers(bob_token),
        params={"target_user_id": env.alice.user_id},
    )
    assert bob_target.status_code == 404

    admin_list = env.client.get(
        "/exchange-credentials",
        headers=_headers(admin_token),
        params={"target_user_id": env.alice.user_id},
    )
    assert admin_list.status_code == 200
    assert [item["credential_id"] for item in admin_list.json()] == [
        credential["credential_id"]
    ]


def test_bob_cannot_update_or_revoke_alice_credential(env):
    alice_token = _token(env.auth, "alice")
    bob_token = _token(env.auth, "bob")
    credential = _create(env, alice_token).json()
    cid = credential["credential_id"]

    update = env.client.put(
        f"/exchange-credentials/{cid}/secret",
        json={
            "expected_version": credential["version"],
            "api_key": "bob-key-000000000",
            "api_secret": "bob-secret-000000000",
        },
        headers=_headers(bob_token),
    )
    assert update.status_code == 404

    revoke = env.client.delete(f"/exchange-credentials/{cid}", headers=_headers(bob_token))
    assert revoke.status_code == 404

    still_there = env.client.get(f"/exchange-credentials/{cid}", headers=_headers(alice_token))
    assert still_there.status_code == 200
    assert still_there.json()["status"] == "pending_validation"


def test_optimistic_version_conflict(env):
    alice_token = _token(env.auth, "alice")
    credential = _create(env, alice_token).json()
    cid = credential["credential_id"]
    ok = env.client.patch(
        f"/exchange-credentials/{cid}",
        json={"expected_version": credential["version"], "account_label": "renamed"},
        headers=_headers(alice_token),
    )
    assert ok.status_code == 200
    stale = env.client.patch(
        f"/exchange-credentials/{cid}",
        json={"expected_version": credential["version"], "account_label": "again"},
        headers=_headers(alice_token),
    )
    assert stale.status_code == 409


def test_validate_uses_signed_manager_and_updates_status(env):
    alice_token = _token(env.auth, "alice")
    credential = _create(env, alice_token).json()
    cid = credential["credential_id"]
    response = env.client.post(
        f"/exchange-credentials/{cid}/validate", headers=_headers(alice_token)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["validation"]["passed"] is True
    assert body["credential"]["status"] == "active"
    assert body["credential"]["validation_status"] == "passed"
    # The manager received the decrypted pair from the vault (server-side only).
    assert env.manager.calls == [
        ("binance", "testnet", SECRET_KEY_VALUE, SECRET_SECRET_VALUE)
    ]
    assert SECRET_KEY_VALUE not in response.text


def test_validate_failure_marks_invalid_without_secret_leak(env):
    env.manager.result = ValidationResult(
        passed=False, status="failed", error_code="invalid_api_key", http_status=401
    )
    alice_token = _token(env.auth, "alice")
    credential = _create(env, alice_token).json()
    response = env.client.post(
        f"/exchange-credentials/{credential['credential_id']}/validate",
        headers=_headers(alice_token),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["validation"]["passed"] is False
    assert body["credential"]["status"] == "invalid"
    assert body["credential"]["last_error_code"] == "invalid_api_key"
    assert SECRET_KEY_VALUE not in response.text


def test_live_credential_creation_is_blocked_by_default(env):
    alice_token = _token(env.auth, "alice")
    response = _create(env, alice_token, environment="live", label="alice-live")
    assert response.status_code == 403
    assert response.json()["detail"]["code"] in {"live_blocked", "credential_forbidden"}

    admin_token = _token(env.auth, "root")
    response_admin = _create(
        env, admin_token, environment="live", label="admin-live", target=env.admin.user_id
    )
    assert response_admin.status_code == 403


def test_credentials_require_database_mode(tmp_path, monkeypatch):
    settings = make_settings(AUTH_MODE="env")
    factory = sqlite_factory_file(str(tmp_path / "env_mode.db"))
    app = make_test_app(settings, factory, monkeypatch)
    with TestClient(app) as client:
        # The auth dependency runs first, so the route answers 401 unauthenticated;
        # identity endpoints make the database-mode requirement explicit.
        response = client.get("/exchange-credentials")
        me = client.get("/auth/me", headers={"Authorization": "Bearer any-token"})
    assert response.status_code == 401
    assert me.status_code == 503
    assert me.json()["detail"] == "database_auth_not_enabled"


# ---------------------------------------------------------------- live admin
def test_live_gate_flow_for_trader_and_admin(env):
    alice_token = _token(env.auth, "alice")
    admin_token = _token(env.auth, "root")

    trader_emergency = env.client.get(
        "/admin/live/emergency/status", headers=_headers(alice_token)
    )
    assert trader_emergency.status_code == 403

    trader_approve = env.client.post(
        f"/admin/live/{env.alice.user_id}/approve", json={}, headers=_headers(alice_token)
    )
    assert trader_approve.status_code == 403

    request = env.client.post(
        "/admin/live/request", json={"reason": "paper review"}, headers=_headers(alice_token)
    )
    assert request.status_code == 200
    assert request.json()["status"] in {"requested", "pending"}

    approve = env.client.post(
        f"/admin/live/{env.alice.user_id}/approve",
        json={"expires_in_days": 7, "reason": "reviewed"},
        headers=_headers(admin_token),
    )
    assert approve.status_code == 200, approve.text
    assert approve.json()["status"] == "approved"

    decision = env.client.get("/admin/live/decision", headers=_headers(alice_token))
    assert decision.status_code == 200
    # Approved authorization is not enough: global live flags stay closed.
    assert decision.json()["allowed"] is False
    assert decision.json()["reasons"]

    revoke = env.client.post(
        f"/admin/live/{env.alice.user_id}/revoke", headers=_headers(admin_token)
    )
    assert revoke.status_code == 200
    assert revoke.json()["status"] == "revoked"

    emergency = env.client.post(
        "/admin/live/emergency",
        json={"disabled": True, "user_id": env.alice.user_id, "reason": "drill"},
        headers=_headers(admin_token),
    )
    assert emergency.status_code == 200
    status = env.client.get("/admin/live/emergency/status", headers=_headers(admin_token))
    assert status.status_code == 200
    entry = next(
        item for item in status.json()["entries"] if item["scope_key"] == f"user:{env.alice.user_id}"
    )
    assert entry["emergency_disabled"] is True


def test_legacy_token_route_is_env_mode_only_in_database_mode(env):
    """`/token` stays for AUTH_MODE=env; database mode uses `/auth/login`."""
    legacy = env.client.post("/token", data={"username": "alice", "password": PASSWORD})
    assert legacy.status_code == 503
    assert legacy.json()["detail"] == "Authentication is not configured."
    login_response = env.client.post(
        "/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert login_response.status_code == 200
    token = login_response.json()["access_token"]
    assert env.client.get("/auth/me", headers=_headers(token)).status_code == 200


def test_register_requires_bootstrap_admin(env):
    alice_token = _token(env.auth, "alice")
    response = env.client.post(
        "/auth/users",
        json={"username": "mallory", "password": "An0ther-Passw0rd!"},
        headers=_headers(alice_token),
    )
    assert response.status_code == 403

    admin_token = _token(env.auth, "root")
    created = env.client.post(
        "/auth/users",
        json={"username": "mallory", "password": "An0ther-Passw0rd!", "role": "trader"},
        headers=_headers(admin_token),
    )
    assert created.status_code == 201
    assert created.json()["username"] == "mallory"
    assert "password" not in json.dumps(created.json())
    assert bootstrap_actor().roles == ["admin", "trader"]
