"""Autenticação do WebSocket `/ws/dashboard` sem credencial em query string.

Regra de segurança: o JWT deve viajar no header `Authorization: Bearer`. Token
em `?token=` vaza em logs de proxy, histórico e telemetria; por isso o default é
recusar. `WS_ALLOW_QUERY_TOKEN=true` é exceção explícita de compatibilidade.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from api.application import create_app
from config.settings import Settings

_ADMIN_PASSWORD = "local-test-admin-secret-2026"


def _make_app(monkeypatch, tmp_path, *, allow_query_token: bool = False):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'ws-auth.db'}")
    monkeypatch.setenv("AUTO_START_ENGINES", "false")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEMO_AUTH_ENABLED", "true")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", _ADMIN_PASSWORD)
    monkeypatch.setenv("WS_ALLOW_QUERY_TOKEN", "true" if allow_query_token else "false")
    app = create_app(Settings(_env_file=None))
    assert app.state.settings.WS_ALLOW_QUERY_TOKEN is allow_query_token
    return app


def _token(client: TestClient) -> str:
    response = client.post(
        "/token",
        data={"username": "admin", "password": _ADMIN_PASSWORD},
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def test_websocket_accepts_authorization_header(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path)
    with TestClient(app) as client:
        token = _token(client)
        with client.websocket_connect(
            "/ws/dashboard", headers={"Authorization": f"Bearer {token}"}
        ) as websocket:
            assert "runtime" in websocket.receive_json()


def test_websocket_rejects_token_in_query_string_by_default(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path)
    with TestClient(app) as client:
        token = _token(client)
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect(f"/ws/dashboard?token={token}") as websocket:
                websocket.receive_json()
        assert excinfo.value.code == 1008


def test_websocket_rejects_missing_or_invalid_credentials(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path)
    with TestClient(app) as client:
        for headers in ({}, {"Authorization": "Bearer not-a-jwt"}, {"Authorization": "Basic abc"}):
            with pytest.raises(WebSocketDisconnect) as excinfo:
                with client.websocket_connect("/ws/dashboard", headers=headers) as websocket:
                    websocket.receive_json()
            assert excinfo.value.code == 1008, headers


def test_websocket_query_token_requires_explicit_opt_in(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path, allow_query_token=True)
    with TestClient(app) as client:
        token = _token(client)
        with client.websocket_connect(f"/ws/dashboard?token={token}") as websocket:
            assert "runtime" in websocket.receive_json()
