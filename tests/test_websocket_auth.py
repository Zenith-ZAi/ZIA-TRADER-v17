"""Autenticação WS por header ou primeiro frame; query exige opt-in explícito."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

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
    response = client.post("/token", data={"username": "admin", "password": _ADMIN_PASSWORD})
    assert response.status_code == 200
    return response.json()["access_token"]


def _stub_runtime(app):
    manager = SimpleNamespace(
        runtime_status=lambda: {"live": False, "kill_switch": True},
        exchange_connector=SimpleNamespace(is_connected=True, execution_environment="simulated"),
        redis_cache=SimpleNamespace(health=lambda: {"ok": True}),
        news_processor=SimpleNamespace(health=lambda: {}),
    )
    db = SimpleNamespace(
        get_account_state=lambda account: None,
        get_open_runtime_positions=lambda account: [],
        get_daily_pnl=lambda account, now: None,
    )
    async def close():
        return None
    app.state.runtime = SimpleNamespace(trading_manager=manager, db_manager=db, close=close)


def _first_snapshot(app, token, *, query=False):
    """Queue auth before connect to avoid TestClient's busy-spin on receive()."""
    async def scenario():
        incoming, outgoing = asyncio.Queue(), asyncio.Queue()
        incoming.put_nowait({"type": "websocket.connect"})
        if not query:
            incoming.put_nowait({"type": "websocket.receive", "text": json.dumps(
                {"type": "auth", "schema_version": "b14_ws_auth_v1", "access_token": token})})
        async def receive():
            return await incoming.get()
        async def send(message):
            await outgoing.put(message)
        scope = {"type": "websocket", "scheme": "ws", "path": "/ws/dashboard",
                 "query_string": f"token={token}".encode() if query else b"", "headers": [],
                 "client": ("test", 1), "server": ("test", 80), "subprotocols": [],
                 "app": app, "root_path": "", "state": {}}
        task = asyncio.create_task(app(scope, receive, send))
        try:
            assert (await asyncio.wait_for(outgoing.get(), 5))["type"] == "websocket.accept"
            snapshot = json.loads((await asyncio.wait_for(outgoing.get(), 5))["text"])
            assert snapshot["type"] == "snapshot" and "runtime" in snapshot["status"]
        finally:
            task.cancel()
            try:
                await asyncio.wait_for(task, 5)
            except asyncio.CancelledError:
                pass
    asyncio.run(scenario())


def test_websocket_accepts_authorization_header(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path)
    with TestClient(app) as client:
        token = _token(client)
        _stub_runtime(app)
        with client.websocket_connect("/ws/dashboard", headers={"Authorization": f"Bearer {token}"}) as websocket:
            snapshot = websocket.receive_json()
            assert snapshot["type"] == "snapshot" and "runtime" in snapshot["status"]


def test_websocket_accepts_ephemeral_first_message(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path)
    with TestClient(app) as client:
        _stub_runtime(app)
        _first_snapshot(app, _token(client))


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
