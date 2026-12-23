from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api.application import create_app
from api.dependencies import get_database_manager, get_trading_manager
from api.frontend import _web_file
from config.settings import Settings


def _settings(**overrides) -> Settings:
    values = {
        "PROJECT_NAME": "B7 frontend test",
        "AUTO_START_ENGINES": False,
        "ENVIRONMENT": "development",
        "AUTH_MODE": "env",
        "AUTH_USERNAME": "b7-user",
        "AUTH_PASSWORD": "b7-test-password",
        "SECRET_KEY": "b7-test-secret-key-material",
        "ACCESS_TOKEN_EXPIRE_MINUTES": 15,
    }
    values.update(overrides)
    return Settings(**values)


def _login(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/token",
        data={"username": "b7-user", "password": "b7-test-password"},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _fake_runtime() -> tuple[SimpleNamespace, SimpleNamespace]:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    account = SimpleNamespace(balance=1000.0, initial_capital=1000.0)
    position = SimpleNamespace(
        symbol="BTC/USDT",
        quantity=0.01,
        entry_price=50000.0,
        current_price=51000.0,
        unrealized_pnl=10.0,
    )
    log = SimpleNamespace(
        timestamp=now,
        level="INFO",
        module="b7-test",
        message="functional lifecycle log",
    )
    db_manager = SimpleNamespace(
        get_account_state=lambda _account: account,
        get_open_positions=lambda _account: [position],
        get_daily_pnl=lambda _account, _day: SimpleNamespace(pnl=5.0),
        get_system_logs=lambda _account: [log],
    )
    manager = SimpleNamespace(
        runtime_status=lambda: {"live": False, "shadow": True, "kill_switch": True},
        exchange_connector=SimpleNamespace(is_connected=True),
        redis_cache=SimpleNamespace(health=lambda: {"ok": True, "persistent": True}),
        news_processor=SimpleNamespace(health=lambda: {"binance_public": {"ok": True}}),
    )
    return db_manager, manager


def test_ui_serves_html_css_and_js_without_browser_storage():
    client = TestClient(create_app(_settings()))

    index = client.get("/ui")
    assert index.status_code == 200
    assert index.headers["content-type"].startswith("text/html")
    assert index.headers["cache-control"] == "no-store"
    assert 'id="login-form"' in index.text
    assert 'id="order-form"' in index.text
    assert "/ui/app.js" in index.text

    assert client.get("/ui/").text == index.text

    css = client.get("/ui/styles.css")
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")

    js = client.get("/ui/app.js")
    assert js.status_code == 200
    assert js.headers["content-type"].startswith(("text/javascript", "application/javascript"))
    assert "/token" in js.text
    assert "/order/confirm" in js.text
    assert "localStorage." not in js.text
    assert "sessionStorage." not in js.text


def test_ui_missing_asset_and_path_traversal_are_rejected():
    client = TestClient(create_app(_settings()))

    missing = client.get("/ui/nao-existe.js")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "frontend_asset_not_found"

    for traversal in ("../config/settings.py", "..%2fconfig/settings.py", "/etc/passwd"):
        with pytest.raises(HTTPException) as excinfo:
            _web_file(traversal)
        assert excinfo.value.status_code == 404


def test_frontend_login_status_and_logs_contracts():
    settings = _settings()
    app = create_app(settings)
    db_manager, manager = _fake_runtime()
    app.state.runtime = SimpleNamespace(db_manager=db_manager, trading_manager=manager)
    app.dependency_overrides[get_database_manager] = lambda: db_manager
    app.dependency_overrides[get_trading_manager] = lambda: manager
    client = TestClient(app)

    unauthorized = client.get("/status")
    assert unauthorized.status_code == 401

    headers = _login(client)
    profile = client.get("/users/me", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["username"] == "b7-user"

    status = client.get("/status", headers=headers)
    assert status.status_code == 200
    body = status.json()
    assert body["balance"] == 1000.0
    assert body["open_positions"][0]["symbol"] == "BTC/USDT"
    assert body["exchange"] == {"connected": True, "mode": settings.BINANCE_MODE}

    logs = client.get("/logs", headers=headers)
    assert logs.status_code == 200
    assert logs.json()["logs"][0]["message"] == "functional lifecycle log"


def test_frontend_assets_are_repository_local():
    root = Path(__file__).resolve().parents[1] / "web"
    for name in ("index.html", "styles.css", "app.js"):
        assert (root / name).is_file()
