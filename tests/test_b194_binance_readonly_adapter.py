from __future__ import annotations

import asyncio
import httpx
import pytest

from core.client_scope import ClientScope
from core.credential_vault import CredentialMaterial
from execution.binance_readonly_adapter import (
    BinanceSpotTestnetReadOnlyAdapter,
    build_binance_testnet_readonly_adapter_factory,
)
from execution.exchange_gateway import (
    ExchangeGatewayDeniedError,
    ExchangeGatewayUnavailableError,
)


def _scope(env: str = "testnet", venue: str = "binance") -> ClientScope:
    return ClientScope(
        tenant_id="11111111-1111-1111-1111-111111111111",
        principal_id="22222222-2222-2222-2222-222222222222",
        account_id="33333333-3333-3333-3333-333333333333",
        venue=venue,
        environment=env,
        role="trader",
    )


def _material() -> CredentialMaterial:
    return CredentialMaterial(
        _api_key=bytearray(b"test-api-key-super-secret"),
        _api_secret=bytearray(b"test-api-secret-never-leak"),
    )


def test_readonly_adapter_rejects_mainnet_and_non_testnet_scopes():
    with pytest.raises(ExchangeGatewayDeniedError):
        build_binance_testnet_readonly_adapter_factory(base_url="https://api.binance.com")
    with pytest.raises(ExchangeGatewayDeniedError):
        build_binance_testnet_readonly_adapter_factory(base_url="http://testnet.binance.vision")

    mat = _material()
    try:
        with pytest.raises(ExchangeGatewayDeniedError):
            BinanceSpotTestnetReadOnlyAdapter(scope=_scope(env="mainnet"), material=mat)
    finally:
        mat.close()


def test_readonly_adapter_balance_orders_trades_and_rate_limit_retry():
    asyncio.run(_run_balance_orders_trades_and_rate_limit_retry())


async def _run_balance_orders_trades_and_rate_limit_retry():
    attempts = {"account": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.headers.get("X-MBX-APIKEY") == "test-api-key-super-secret"
        assert "signature=" in str(request.url)
        if request.url.path == "/api/v3/account":
            attempts["account"] += 1
            if attempts["account"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0.01"})
            return httpx.Response(
                200,
                json={
                    "accountType": "SPOT",
                    "canTrade": True,
                    "balances": [
                        {"asset": "USDT", "free": "1000.0", "locked": "0.0"},
                        {"asset": "ZERO", "free": "0.0", "locked": "0.0"},
                    ],
                },
            )
        if request.url.path == "/api/v3/openOrders":
            return httpx.Response(
                200,
                json=[
                    {
                        "symbol": "BTCUSDT",
                        "orderId": 42,
                        "clientOrderId": "cid-1",
                        "side": "BUY",
                        "status": "NEW",
                        "price": "50000.0",
                        "origQty": "0.01",
                        "executedQty": "0.0",
                    }
                ],
            )
        if request.url.path == "/api/v3/myTrades":
            return httpx.Response(
                200,
                json=[
                    {
                        "symbol": "BTCUSDT",
                        "id": 99,
                        "orderId": 42,
                        "isBuyer": True,
                        "price": "50000.0",
                        "qty": "0.01",
                        "commission": "0.00001",
                        "commissionAsset": "BTC",
                        "time": 1700000000000,
                    }
                ],
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(_handler)
    client = httpx.AsyncClient(base_url="https://testnet.binance.vision", transport=transport)
    mat = _material()
    adapter = BinanceSpotTestnetReadOnlyAdapter(
        scope=_scope(),
        material=mat,
        client=client,
        backoff_base_seconds=0.01,
    )
    try:
        bal = await adapter.fetch_balance()
        assert attempts["account"] == 2
        assert bal["evidence_class"] == "testnet"
        assert len(bal["balances"]) == 1
        assert bal["balances"][0]["asset"] == "USDT"

        orders = await adapter.fetch_open_orders()
        assert len(orders) == 1
        assert orders[0]["order_id"] == "42"

        trades = await adapter.fetch_trades(symbol="BTC/USDT")
        assert len(trades) == 1
        assert trades[0]["trade_id"] == "99"
        assert trades[0]["side"] == "buy"
    finally:
        await adapter.close()
        await client.aclose()
        mat.close()


def test_readonly_adapter_never_leaks_credentials_on_upstream_error():
    asyncio.run(_run_never_leaks_credentials_on_upstream_error())


async def _run_never_leaks_credentials_on_upstream_error():
    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="internal error")

    client = httpx.AsyncClient(
        base_url="https://testnet.binance.vision",
        transport=httpx.MockTransport(_handler),
    )
    mat = _material()
    adapter = BinanceSpotTestnetReadOnlyAdapter(
        scope=_scope(),
        material=mat,
        client=client,
        max_retries=0,
    )
    try:
        with pytest.raises(ExchangeGatewayUnavailableError) as exc_info:
            await adapter.fetch_balance()
        msg = str(exc_info.value)
        assert "test-api-key-super-secret" not in msg
        assert "test-api-secret-never-leak" not in msg
        assert "signature=" not in msg
    finally:
        await adapter.close()
        await client.aclose()
        mat.close()
