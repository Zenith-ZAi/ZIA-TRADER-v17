"""B19.1 — contratos de release: Compose, allowlist nginx e WS de navegador."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts/sandbox" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _service_block(text: str, service: str) -> str:
    lines = text.splitlines()
    start = lines.index(f"  {service}:")
    block = []
    for line in lines[start + 1:]:
        if line.startswith("  ") and not line.startswith("   ") and line.endswith(":"):
            break
        block.append(line)
    return "\n".join(block)


@pytest.mark.parametrize("compose", ["docker-compose.yml", "docker-compose.vps.yml"])
def test_long_running_services_have_restart_policy(compose):
    text = (ROOT / compose).read_text(encoding="utf-8")
    for service in ("db", "redis", "api", "worker", "frontend", "nginx"):
        assert "restart: unless-stopped" in _service_block(text, service), (compose, service)
    assert 'restart: "no"' in _service_block(text, "db-init")


def test_frontend_endpoints_are_routed_by_nginx_to_api():
    module = _load_script("b191_frontend_contract_check")
    endpoints = module.frontend_endpoints()
    assert len(endpoints) >= 12, endpoints
    nginx = module.nginx_allowlist(ROOT / "deploy/nginx.conf")
    frontend = module.nginx_allowlist(ROOT / "deploy/frontend-nginx.conf")
    for conf in ("deploy/nginx.conf", "deploy/nginx.sandbox-hostnet.conf"):
        pattern = module.nginx_allowlist(ROOT / conf)
        assert pattern, conf
        missing = [e for e in endpoints if not module.allowed(ROOT / conf, e, pattern)]
        assert not missing, (conf, missing)
    for conf, pattern in (("deploy/frontend-nginx.conf", frontend), ("deploy/frontend-nginx.sandbox-hostnet.conf", frontend)):
        missing = [e for e in endpoints if not module.allowed(ROOT / conf, e, module.nginx_allowlist(ROOT / conf) or pattern)]
        assert not missing, (conf, missing)
    assert nginx and frontend


def _app_with_runtime(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SECRET_KEY", "b191-ws-" + "w" * 32)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'ws.db'}")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setenv("AUTH_USERNAME", "b191-release")
    monkeypatch.setenv("AUTH_PASSWORD", "b191-local-only-password")
    from config.settings import Settings
    from api.application import create_app

    settings = Settings(
        AUTO_START_ENGINES=False,
        SNIPER_ENABLED=False,
        AUTH_MODE="env",
        AUTH_USERNAME="b191-release",
        AUTH_PASSWORD="b191-local-only-password",
    )
    return create_app(settings)


def _token(client, app_settings) -> str:
    from urllib.parse import urlencode

    response = client.post(
        "/token",
        content=urlencode({"username": app_settings.AUTH_USERNAME, "password": app_settings.AUTH_PASSWORD}),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def test_browser_websocket_first_frame_auth_after_accept(monkeypatch, tmp_path):
    """Navegadores só enviam a primeira mensagem após o 101: o servidor precisa aceitar antes."""
    from api.runtime_services import authoritative_operations_status

    app = _app_with_runtime(monkeypatch, tmp_path)
    settings = app.state.settings
    with TestClient(app) as client:
        token = _token(client, settings)
        with client.websocket_connect("/ws/dashboard") as ws:  # sem header: caminho do navegador
            ws.send_text(json.dumps({"type": "auth", "schema_version": "b14_ws_auth_v1", "access_token": token}))
            snapshot = ws.receive_json()
        assert snapshot["type"] == "snapshot" and snapshot["schema_version"] == "b14_operations_ws_v1"
        status = snapshot["status"]
        assert status["authoritative"] is True and status["production_eligible"] is False
        assert status["safety"]["live_trading_enabled"] is False and status["safety"]["live_kill_switch"] is True
        assert len(status["gate_status"]["gates"]) == 12
        with client.websocket_connect("/ws/dashboard") as ws:
            ws.send_text(json.dumps({"type": "auth", "schema_version": "b14_ws_auth_v1", "access_token": "bad.token.value"}))
            with pytest.raises(WebSocketDisconnect) as excinfo:
                ws.receive_json()
        assert excinfo.value.code == 1008
        with client.websocket_connect("/ws/dashboard") as ws:
            ws.send_text(json.dumps({"type": "auth", "schema_version": "errado", "access_token": token}))
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
        with pytest.raises(WebSocketDisconnect):
            # ?token= continua recusado antes do accept (403 no uvicorn real)
            with client.websocket_connect(f"/ws/dashboard?token={token}") as ws:
                ws.receive_json()
        assert callable(authoritative_operations_status)


def test_api_bind_host_is_configurable():
    from config.settings import Settings

    assert Settings().API_HOST == os.getenv("API_HOST", "0.0.0.0")
    assert "API_HOST" in (ROOT / "main.py").read_text(encoding="utf-8")
