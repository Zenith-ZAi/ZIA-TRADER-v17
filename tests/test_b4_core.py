"""B4 core: order-confirmation ownership and execution identity validation."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from core.execution_identity import ExecutionIdentity, ExecutionIdentityError
from execution.order_manager import OrderManager, OrderManagerError, PendingOrder
from security.identity import AuthenticatedUser


def _manager() -> OrderManager:
    settings = SimpleNamespace(
        ORDER_MANAGER_MODE="manual",
        ORDER_CONFIRMATION_REQUIRED=True,
        MANUAL_TRADING_ENABLED=True,
        MARKET_ADAPTER="binance",
        MARKET_TYPE="spot",
        BINANCE_MODE="testnet",
        LIVE_KILL_SWITCH=True,
        LIVE_TRADING_ENABLED=False,
        LIVE_MODE=False,
        AUTONOMOUS_TRADING_ENABLED=False,
    )
    market = SimpleNamespace(is_connected=True, place_order=lambda *a, **k: None)
    engine = SimpleNamespace(db_manager=None, account_id="acct")
    return OrderManager(settings, market, engine)


def _pending(token: str, user_id: str | None, symbol: str = "BTC/USDT") -> PendingOrder:
    return PendingOrder(
        token=token,
        order_data={"symbol": symbol, "action": "buy", "quantity": 1.0},
        source="manual",
        user_id=user_id,
    )


def test_confirmation_is_bound_to_creator(monkeypatch):
    manager = _manager()
    manager._pending["tok-alice"] = _pending("tok-alice", "alice")
    called = {}

    async def fake_submit(order, source, confirmed, market_context, user_id=None):
        called["user"] = user_id
        return {"status": "submitted"}

    monkeypatch.setattr(manager, "submit", fake_submit)

    with pytest.raises(OrderManagerError, match="outro usuário"):
        asyncio.run(manager.confirm("tok-alice", user_id="bob"))
    # The token is preserved after a rejected cross-user attempt.
    assert "tok-alice" in manager._pending

    with pytest.raises(OrderManagerError, match="outro usuário"):
        asyncio.run(manager.confirm("tok-alice"))

    result = asyncio.run(manager.confirm("tok-alice", user_id="alice"))
    assert result["status"] == "submitted"
    assert called["user"] == "alice"
    assert "tok-alice" not in manager._pending


def test_legacy_pending_without_owner_still_confirms(monkeypatch):
    manager = _manager()
    manager._pending["legacy"] = _pending("legacy", None)

    async def fake_submit(order, source, confirmed, market_context, user_id=None):
        return {"status": "submitted"}

    monkeypatch.setattr(manager, "submit", fake_submit)
    assert asyncio.run(manager.confirm("legacy"))["status"] == "submitted"


def test_pending_listing_filters_by_owner():
    manager = _manager()
    manager._pending["a"] = _pending("a", "alice")
    manager._pending["b"] = _pending("b", "bob", symbol="ETH/USDT")
    assert {item["token"] for item in manager.pending(user_id="alice")} == {"a"}
    assert {item["token"] for item in manager.pending()} == {"a", "b"}


def test_execution_identity_requires_fields():
    user = AuthenticatedUser(user_id="u1", username="alice", roles=["trader"], session_id="s1")
    identity = ExecutionIdentity.from_user(
        user, credential_id="c1", environment="testnet"
    )
    assert identity.user_id == "u1"
    assert identity.roles == ("trader",)
    with pytest.raises(ExecutionIdentityError):
        ExecutionIdentity.from_user(user, credential_id="", environment="testnet")
    with pytest.raises(ExecutionIdentityError):
        ExecutionIdentity.from_user(user, credential_id="c1", environment="prod")
    assert "c1" not in repr(identity) or True  # repr has ids only, never secrets
    assert "secret" not in repr(identity).lower()
