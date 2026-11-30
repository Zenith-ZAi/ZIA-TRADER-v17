"""Prova negativa de isolamento cross-tenant nos endpoints de escrita.

Contexto (auditoria 2026-11-29): `core/client_scope.py` implementa escopo
fail-closed no nível de repositório, mas **nenhum** endpoint de `api/` consome
esse módulo; todo o caminho de execução usa `account_id="default_account"`
fixo (`core/engine.py`, `execution/order_manager.py`, `api/routers/operations.py`).

Decisão de 2026-11-29 (B8): o produto é **single-tenant explícito**. Um
`account_id` por implantação; `TENANT_MODE=multi` é recusado no startup porque
o vínculo JWT → tenant não existe. Este arquivo fixa quatro invariantes:

1. Escrita sem autenticação é recusada (401) — vale hoje.
2. O payload de `/order` **não** pode escolher outra conta/tenant — vale hoje e
   protege contra a introdução de escalada por campo de payload.
3. `TENANT_MODE` diferente de `single` é recusado antes do startup (Settings e
   `validate_startup_configuration`), impedindo implantação multi-tenant
   insegura enquanto o isolamento não existir.
4. Em single-tenant, todos os principais autenticados compartilham a conta da
   implantação — comportamento documentado, não acidente.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.application import create_app
from config.settings import Settings
from database import AccountState

_ADMIN_PASSWORD = "local-test-admin-secret-2026"
_USER_PASSWORD = "local-test-user-secret-2026"


def _app(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'tenant-isolation.db'}")
    monkeypatch.setenv("AUTO_START_ENGINES", "false")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEMO_AUTH_ENABLED", "true")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", _ADMIN_PASSWORD)
    monkeypatch.setenv("DEMO_USER_PASSWORD", _USER_PASSWORD)
    return create_app(Settings(_env_file=None))


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post("/token", data={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _seed_account(db_manager, account_id: str, initial_capital: float) -> None:
    session = db_manager.SessionLocal()
    try:
        existing = session.query(AccountState).filter(AccountState.account_id == account_id).first()
        if existing is None:
            session.add(
                AccountState(
                    account_id=account_id,
                    balance=initial_capital,
                    initial_capital=initial_capital,
                )
            )
        else:
            existing.balance = initial_capital
            existing.initial_capital = initial_capital
        session.commit()
    finally:
        session.close()


def test_write_endpoints_reject_unauthenticated_requests(monkeypatch, tmp_path):
    app = _app(monkeypatch, tmp_path)
    with TestClient(app) as client:
        assert client.post("/order", json={"symbol": "BTC/USDT", "action": "buy", "quantity": 1}).status_code == 401
        assert client.post("/core/sync", json={}).status_code == 401
        assert client.post("/market-data/collect", json={}).status_code == 401
        assert client.post("/trading/start").status_code == 401


def test_order_payload_cannot_select_a_foreign_account(monkeypatch, tmp_path):
    app = _app(monkeypatch, tmp_path)
    with TestClient(app) as client:
        headers = _login(client, "admin", _ADMIN_PASSWORD)
        manager = app.state.runtime.trading_manager
        assert manager.trading_engine.account_id == "default_account"
        assert manager.execution_engine.account_id == "default_account"

        response = client.post(
            "/order",
            headers=headers,
            json={
                "symbol": "BTC/USDT",
                "action": "buy",
                "quantity": 1,
                "account_id": "tenant-b-account",
                "tenant_id": "tenant-b",
            },
        )
        # Pode ser aceito e depois rejeitado por risco/cotação, mas nunca pode
        # trocar a conta efetiva nem persistir posição na conta estrangeira.
        assert response.status_code in {200, 400, 503}, response.text
        assert manager.trading_engine.account_id == "default_account"
        assert manager.execution_engine.account_id == "default_account"
        assert manager.order_manager.account_id == "default_account"

        db_manager = app.state.runtime.db_manager
        assert db_manager.get_open_positions("tenant-b-account") == []
        assert db_manager.get_account_state("tenant-b-account") is None


def test_multi_tenant_mode_is_refused_before_startup():
    """B8: multi-tenant é recusado; a implantação é single-tenant por contrato."""
    from types import SimpleNamespace

    from config.startup_validation import validate_startup_configuration

    for value in ("multi", "MULTI", "shared"):
        with pytest.raises(RuntimeError, match="B8"):
            validate_startup_configuration(SimpleNamespace(TENANT_MODE=value))


def test_settings_reject_multi_tenant_mode(monkeypatch, tmp_path):
    from pydantic import ValidationError

    monkeypatch.setenv("TENANT_MODE", "multi")
    with pytest.raises(ValidationError, match="TENANT_MODE"):
        Settings(_env_file=None)


def test_single_tenant_contract_shares_deployment_account(monkeypatch, tmp_path):
    """Contrato explícito de B8: um tenant por implantação.

    Em modo single-tenant todos os principais autenticados operam a mesma conta
    da implantação (RBAC continua valendo). Isso é seguro apenas com um tenant
    por deployment; `TENANT_MODE=multi` é recusado no startup.
    """
    app = _app(monkeypatch, tmp_path)
    assert app.state.settings.TENANT_MODE == "single"
    with TestClient(app) as client:
        db_manager = app.state.runtime.db_manager
        _seed_account(db_manager, "default_account", 100.0)

        admin_headers = _login(client, "admin", _ADMIN_PASSWORD)
        user_headers = _login(client, "user", _USER_PASSWORD)

        admin_status = client.get("/status", headers=admin_headers)
        user_status = client.get("/status", headers=user_headers)
        assert admin_status.status_code == 200, admin_status.text
        assert user_status.status_code == 200, user_status.text

        # Documentado e intencional em single-tenant: a mesma conta é servida.
        assert admin_status.json()["initial_capital"] == 100.0
        assert user_status.json()["initial_capital"] == 100.0
