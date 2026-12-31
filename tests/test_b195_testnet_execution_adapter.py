"""B19.5 — Bounded Binance Spot Testnet execution adapter (section F).

No real order is ever sent: every HTTP call is mocked with ``httpx.MockTransport``.
Real external Testnet execution is reported as BLOCKED (credentials/authorization
absent in the sandbox).
"""
from __future__ import annotations

import asyncio
import time
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from core.client_scope import ClientScope
from core.credential_vault import CredentialMaterial
from execution.binance_testnet_execution_adapter import (
    BinanceSpotTestnetExecutionAdapter,
    TestnetExecutionAuthorization,
    TestnetExecutionDeniedError,
    deterministic_client_order_id,
)
from execution.symbol_rules import SymbolRuleError, parse_symbol_filters

SECRET_KEY = "test-api-key-super-secret"
SECRET_VALUE = "test-api-secret-never-leak"
EXCHANGE_INFO = {
    "symbols": [{
        "symbol": "BTCUSDT", "status": "TRADING", "baseAsset": "BTC", "quoteAsset": "USDT",
        "filters": [
            {"filterType": "PRICE_FILTER", "minPrice": "0.01", "maxPrice": "1000000", "tickSize": "0.01"},
            {"filterType": "LOT_SIZE", "minQty": "0.0001", "maxQty": "9000", "stepSize": "0.0001"},
            {"filterType": "NOTIONAL", "minNotional": "5", "applyToMarket": True},
        ],
    }]
}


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
    return CredentialMaterial(_api_key=bytearray(SECRET_KEY.encode()), _api_secret=bytearray(SECRET_VALUE.encode()))


def _auth(**overrides) -> TestnetExecutionAuthorization:
    base = dict(granted=True, max_order_notional=Decimal("50"), max_session_notional=Decimal("100"),
                allowed_symbols=frozenset({"BTCUSDT"}), max_open_orders=2, reason="b195_authorized_virtual",
                authorized_by="sandbox-test")
    base.update(overrides)
    return TestnetExecutionAuthorization(**base)


def _run(coro):
    return asyncio.run(coro)


def _adapter(handler, **kwargs) -> tuple[BinanceSpotTestnetExecutionAdapter, CredentialMaterial]:
    mat = _material()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)
    adapter = BinanceSpotTestnetExecutionAdapter(scope=_scope(), material=mat, authorization=kwargs.pop("auth", _auth()),
                                                 client=client, reconcile_delay_seconds=0, **kwargs)
    return adapter, mat


def test_host_scope_live_and_authorization_fail_closed():
    with pytest.raises(TestnetExecutionDeniedError):
        _adapter(lambda r: httpx.Response(200, json={}), base_url="https://api.binance.com")
    with pytest.raises(TestnetExecutionDeniedError):
        _adapter(lambda r: httpx.Response(200, json={}), live_trading_enabled=True)
    mat = _material()
    try:
        with pytest.raises(TestnetExecutionDeniedError):
            BinanceSpotTestnetExecutionAdapter(scope=_scope(env="production"), material=mat, authorization=_auth())
        with pytest.raises(TestnetExecutionDeniedError):
            BinanceSpotTestnetExecutionAdapter(scope=_scope(), material=mat, authorization=_auth(granted=False))
        with pytest.raises(TestnetExecutionDeniedError):
            BinanceSpotTestnetExecutionAdapter(scope=_scope(), material=mat, authorization=_auth(max_order_notional=Decimal("0")))
        with pytest.raises(TestnetExecutionDeniedError):
            BinanceSpotTestnetExecutionAdapter(scope=_scope(), material=mat, authorization=_auth(allowed_symbols=frozenset()))
    finally:
        mat.close()


def test_symbol_rules_floor_precision_and_caps():
    async def scenario():
        def handler(request):
            return httpx.Response(200, json=EXCHANGE_INFO)

        adapter, mat = _adapter(handler)
        try:
            ok = await adapter.validate_order(symbol="btcusdt", side="buy", qty=Decimal("0.15199"), price=Decimal("100.019"))
            assert ok["qty"] == Decimal("0.1519") and ok["price"] == Decimal("100.01")
            with pytest.raises(TestnetExecutionDeniedError, match="quantity_below_(min_qty|step_size)"):
                await adapter.validate_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.00001"), price=Decimal("100"))
            with pytest.raises(TestnetExecutionDeniedError, match="notional_below_min_notional"):
                await adapter.validate_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.001"), price=Decimal("100"))
            with pytest.raises(TestnetExecutionDeniedError, match="per-order cap"):
                await adapter.validate_order(symbol="BTCUSDT", side="BUY", qty=Decimal("1"), price=Decimal("100"))
            with pytest.raises(TestnetExecutionDeniedError, match="not authorized"):
                await adapter.validate_order(symbol="ETHUSDT", side="BUY", qty=Decimal("1"), price=Decimal("100"))
            with pytest.raises(TestnetExecutionDeniedError, match="invalid side"):
                await adapter.validate_order(symbol="BTCUSDT", side="HOLD", qty=Decimal("1"), price=Decimal("100"))
            assert SECRET_VALUE not in repr(adapter.__dict__.get("_material"))
        finally:
            mat.close()

    _run(scenario())


def test_limit_order_signing_idempotency_and_duplicate_prevention():
    async def scenario():
        state = {"posts": 0, "orders": {}, "open": []}

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.host == "testnet.binance.vision"
            query = request.url.query.decode()
            if "signature=" in query:
                assert request.headers["X-MBX-APIKEY"] == SECRET_KEY
                assert SECRET_VALUE not in query
            path = request.url.path
            if path == "/api/v3/exchangeInfo":
                return httpx.Response(200, json=EXCHANGE_INFO)
            if path == "/api/v3/openOrders":
                return httpx.Response(200, json=state["open"])
            params = {k: v[0] for k, v in parse_qs(urlparse(str(request.url)).query).items()}
            if path == "/api/v3/order" and request.method == "POST":
                state["posts"] += 1
                coid = params["newClientOrderId"]
                order = {"symbol": "BTCUSDT", "orderId": 9000 + state["posts"], "clientOrderId": coid,
                         "side": params["side"], "type": "LIMIT", "status": "NEW", "price": params["price"],
                         "origQty": params["quantity"], "executedQty": "0", "cummulativeQuoteQty": "0.0",
                         "transactTime": int(time.time() * 1000)}
                state["orders"][coid] = order
                state["open"].append(order)
                return httpx.Response(200, json=order)
            if path == "/api/v3/order" and request.method == "GET":
                coid = params.get("origClientOrderId") or next(k for k, v in state["orders"].items()
                                                               if str(v["orderId"]) == params.get("orderId"))
                return httpx.Response(200, json=state["orders"][coid])
            if path == "/api/v3/order" and request.method == "DELETE":
                coid = next(k for k, v in state["orders"].items() if str(v["orderId"]) == params.get("orderId"))
                order = dict(state["orders"][coid], status="CANCELED")
                state["orders"][coid] = order
                return httpx.Response(200, json=order)
            raise AssertionError(f"{request.method} {path}")

        adapter, mat = _adapter(handler)
        try:
            coid = deterministic_client_order_id("strategy-1", "signal-42")
            assert coid == deterministic_client_order_id("strategy-1", "signal-42") and coid != \
                deterministic_client_order_id("strategy-1", "signal-43")
            first = await adapter.submit_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.1"),
                                               price=Decimal("100.00"), client_order_id=coid)
            assert first.status == "OPEN" and first.order_id == "9001" and first.environment == "testnet"
            again = await adapter.submit_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.1"),
                                               price=Decimal("100.00"), client_order_id=coid)
            assert again.order_id == first.order_id and state["posts"] == 1  # never duplicated
            canceled = await adapter.cancel_order(symbol="BTCUSDT", order_id=first.order_id)
            assert canceled.status == "CANCELED"
            with pytest.raises(TestnetExecutionDeniedError):
                await adapter.submit_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.1"),
                                           price=Decimal("100.00"), client_order_id="x")
            status = adapter.status()
            assert status["submitted"] == 1 and Decimal(status["session_notional"]) == Decimal("10")
            assert status["live_trading_enabled"] is False
        finally:
            mat.close()

    _run(scenario())


def test_timeout_reconciles_by_client_order_id_without_resubmission():
    async def scenario():
        state = {"posts": 0, "gets": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v3/exchangeInfo":
                return httpx.Response(200, json=EXCHANGE_INFO)
            if request.url.path == "/api/v3/openOrders":
                return httpx.Response(200, json=[])
            if request.method == "POST":
                state["posts"] += 1
                raise httpx.ReadTimeout("timeout", request=request)
            state["gets"] += 1
            if state["gets"] < 2:
                return httpx.Response(503, json={})
            return httpx.Response(200, json={"symbol": "BTCUSDT", "orderId": 1, "clientOrderId": "ziaabc",
                                             "side": "BUY", "type": "LIMIT", "status": "PARTIALLY_FILLED",
                                             "price": "100.00", "origQty": "0.1", "executedQty": "0.004",
                                             "cummulativeQuoteQty": "0.4",
                                             "fills": [{"price": "100.00", "qty": "0.004", "commission": "0.0001",
                                                        "commissionAsset": "BTC", "tradeId": 55}]})

        adapter, mat = _adapter(handler)
        try:
            order = await adapter.submit_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.1"),
                                               price=Decimal("100.00"), client_order_id="ziaabc")
            assert order.status == "PARTIAL_FILL" and order.executed_qty == "0.004"
            assert state["posts"] == 1  # POST never retried
            facts = adapter.ledger_facts(order)
            assert facts == [{"fact_type": "fill",
                              "fact_id": f"testnet:{_scope().account_id}:1:55",
                              "environment": "testnet", "evidence_class": "testnet", "symbol": "BTCUSDT",
                              "side": "buy", "price": "100.00", "qty": "0.004", "fee": "0.0001",
                              "fee_asset": "BTC", "order_id": "1", "client_order_id": "ziaabc"}]
        finally:
            mat.close()

    _run(scenario())


def test_unknown_outcome_when_exchange_cannot_confirm():
    async def scenario():
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v3/exchangeInfo":
                return httpx.Response(200, json=EXCHANGE_INFO)
            if request.url.path == "/api/v3/openOrders":
                return httpx.Response(200, json=[])
            if request.method == "POST":
                raise httpx.ConnectError("boom", request=request)
            return httpx.Response(400, json={"code": -2013, "msg": "Order does not exist."})

        adapter, mat = _adapter(handler)
        try:
            order = await adapter.submit_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.1"),
                                               price=Decimal("100.00"), client_order_id="zialost")
            assert order.status == "UNKNOWN"
            assert Decimal(adapter.status()["session_notional"]) == 0  # unconfirmed order does not consume budget
        finally:
            mat.close()

    _run(scenario())


def test_rejection_mapping_partial_fills_and_emergency_stop_halts():
    async def scenario():
        state = {"mode": "reject", "cancels": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/api/v3/exchangeInfo":
                return httpx.Response(200, json=EXCHANGE_INFO)
            if path == "/api/v3/openOrders" and request.method == "GET":
                return httpx.Response(200, json=[])
            if path == "/api/v3/openOrders" and request.method == "DELETE":
                state["cancels"] += 1
                return httpx.Response(200, json=[{"symbol": "BTCUSDT"}, {"symbol": "BTCUSDT"}])
            if request.method == "POST" and state["mode"] == "reject":
                return httpx.Response(400, json={"code": -2010, "msg": "Account has insufficient balance"})
            if request.method == "POST":
                return httpx.Response(200, json={"symbol": "BTCUSDT", "orderId": 5, "clientOrderId": "ziaok",
                                                 "side": "BUY", "type": "MARKET", "status": "FILLED",
                                                 "price": "0.00000000", "origQty": "0.02", "executedQty": "0.02",
                                                 "cummulativeQuoteQty": "2.0",
                                                 "fills": [{"price": "99.0", "qty": "0.01", "commission": "0.00002",
                                                            "commissionAsset": "BNB", "tradeId": 1},
                                                           {"price": "101.0", "qty": "0.01", "commission": "0.00002",
                                                            "commissionAsset": "BNB", "tradeId": 2}]})
            raise AssertionError(path)

        adapter, mat = _adapter(handler)
        try:
            rejected = await adapter.submit_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.1"),
                                                  price=Decimal("100"), client_order_id="ziarej")
            assert rejected.status == "REJECTED" and rejected.error_code == "testnet_request_rejected_http_400"
            state["mode"] = "fill"
            filled = await adapter.submit_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.1"),
                                                reference_price=Decimal("100"), client_order_id="ziaok")
            assert filled.status == "FILLED" and filled.terminal
            assert len(adapter.ledger_facts(filled)) == 2
            stop = await adapter.emergency_stop()
            assert stop == {"halted": True, "reason": "manual_emergency_stop", "canceled_orders": 2,
                            "failed_symbols": [], "environment": "testnet"}
            assert adapter.halted
            with pytest.raises(TestnetExecutionDeniedError, match="halted"):
                await adapter.submit_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.1"),
                                           reference_price=Decimal("100"), client_order_id="ziaafter")
        finally:
            mat.close()

    _run(scenario())


def test_max_open_orders_and_parse_filters_variants():
    filters = parse_symbol_filters({
        "symbol": "ETHUSDT", "status": "TRADING", "baseAsset": "ETH", "quoteAsset": "USDT",
        "filters": [{"filterType": "MIN_NOTIONAL", "minNotional": "10", "applyToMarket": False},
                    {"filterType": "MARKET_LOT_SIZE", "minQty": "0", "maxQty": "1000", "stepSize": "0.01"},
                    {"filterType": "MAX_NUM_ORDERS", "maxNumOrders": 50}],
    })
    assert filters.min_notional == Decimal("10") and filters.notional_applies_to_market is False
    assert filters.market_step_size == Decimal("0.01") and filters.max_num_orders == 50
    with pytest.raises(SymbolRuleError):
        filters.quantize_price(Decimal("-1"))

    async def scenario():
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v3/exchangeInfo":
                return httpx.Response(200, json=EXCHANGE_INFO)
            return httpx.Response(200, json=[{"orderId": i} for i in range(2)])

        adapter, mat = _adapter(handler, auth=_auth(max_open_orders=2))
        try:
            with pytest.raises(TestnetExecutionDeniedError, match="max open orders"):
                await adapter.submit_order(symbol="BTCUSDT", side="BUY", qty=Decimal("0.1"),
                                           price=Decimal("100"), client_order_id="ziafull")
        finally:
            mat.close()

    _run(scenario())
