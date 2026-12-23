import asyncio
import importlib

import pytest
from fastapi import HTTPException

from fastapi.testclient import TestClient
from api.application import create_app
from api.runtime_services import start_engine
from config.settings import Settings


def test_demo_login_and_public_user(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'api.db'}")
    monkeypatch.setenv("AUTO_START_ENGINES", "false")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEMO_AUTH_ENABLED", "true")
    monkeypatch.setenv("DEMO_USER_PASSWORD", "local-test-user-secret-2026")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "local-test-admin-secret-2026")

    app = create_app(Settings(_env_file=None))
    with TestClient(app) as client:
        health_response = client.get("/healthz")
        assert health_response.status_code == 200
        assert health_response.json()["status"] == "ok"

        token_response = client.post(
            "/token",
            data={"username": "admin", "password": "local-test-admin-secret-2026"},
        )
        assert token_response.status_code == 200
        token = token_response.json()["access_token"]

        user_response = client.get(
            "/users/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert user_response.status_code == 200
        assert user_response.json() == {
            "username": "admin",
            "roles": ["admin", "trader"],
        }
        assert "password" not in user_response.json()

        dashboard_response = client.get(
            "/admin/dashboard",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert dashboard_response.status_code == 200

        with client.websocket_connect(
            "/ws/dashboard", headers={"Authorization": f"Bearer {token}"}
        ) as websocket:
            runtime_status = websocket.receive_json()
            assert runtime_status["type"] == "snapshot"
            assert runtime_status["schema_version"] == "b14_operations_ws_v1"
            assert runtime_status["status"]["authoritative"] is True

        runtime = app.state.runtime
        stop_response = client.post(
            "/trading/stop",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert stop_response.status_code == 200
        assert not runtime.trading_manager.http_client.client.is_closed
        assert runtime.trading_manager.exchange_connector.is_connected

        # Reabrir a mesma conexão autenticada simula o ciclo de reconnect do cliente.
        with client.websocket_connect(
            "/ws/dashboard", headers={"Authorization": f"Bearer {token}"}
        ) as websocket:
            runtime_status = websocket.receive_json()
            assert runtime_status["type"] == "snapshot"
            assert runtime_status["schema_version"] == "b14_operations_ws_v1"
            assert runtime_status["status"]["authoritative"] is True


def test_invalid_demo_login_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'api-invalid.db'}")
    monkeypatch.setenv("AUTO_START_ENGINES", "false")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEMO_AUTH_ENABLED", "true")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "local-test-admin-secret-2026")

    app = create_app(Settings(_env_file=None))
    with TestClient(app) as client:
        response = client.post(
            "/token",
            data={"username": "admin", "password": "wrong"},
        )
        assert response.status_code == 401


def test_dashboard_control_surface_is_exposed():
    import importlib

    module = importlib.import_module("main")
    # FastAPI >=0.168 nests included routers; inspect the recursive route tree.
    def route_paths(routes):
        result = set()
        for route in routes:
            original = getattr(route, "original_router", None)
            if original is not None:
                prefix = getattr(getattr(route, "include_context", None), "prefix", "")
                result.update(prefix + path for path in route_paths(original.routes))
            else:
                result.add(getattr(route, "path", ""))
            if getattr(route, "routes", None):
                result.update(route_paths(route.routes))
        return result
    paths = route_paths(module.app.routes)
    assert "/dashboard/status" in paths
    assert "/runtime/reload" in paths
    assert "/ws/dashboard" in paths
    assert "/api/optimize_sharpe" in paths
    assert "/status" in paths
    assert "/order" in paths
    assert "/order/confirm" in paths
    assert "/market" in paths
    assert "/logs" in paths


def test_engine_start_is_blocked_when_reconciliation_needs_attention(monkeypatch):
    module = importlib.import_module("main")

    async def connect():
        return None

    async def reconcile():
        return {"status": "attention", "order_intents_recovery_pending": ["zia-unresolved"]}

    async def should_not_start():
        raise AssertionError("engine factory must not be scheduled")

    with TestClient(module.app):
        manager = module.app.state.runtime.trading_manager
        monkeypatch.setattr(manager.exchange_connector, "connect", connect)
        monkeypatch.setattr(manager, "reconcile", reconcile)

        async def invoke():
            with pytest.raises(HTTPException) as raised:
                await start_engine(
                    module.app,
                    "phase5-reconcile-gate",
                    should_not_start,
                )
            assert raised.value.status_code == 503

        asyncio.run(invoke())
        assert "phase5-reconcile-gate" not in module.app.state.engine_tasks
