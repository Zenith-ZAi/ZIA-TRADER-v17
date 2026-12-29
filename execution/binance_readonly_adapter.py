"""Fail-closed read-only Binance Spot Testnet adapter for ``execution.exchange_gateway``.

This adapter implements ONLY the narrow ``ReadOnlyExchangeAdapter`` contract:
- ``fetch_balance`` (GET /api/v3/account)
- ``fetch_open_orders`` (GET /api/v3/openOrders)
- ``fetch_trades`` (GET /api/v3/myTrades)
- ``close``

Order creation, cancellation, withdrawal, transfer, and Mainnet URLs are
intentionally absent and fail closed.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from core.client_scope import ClientScope
from core.credential_vault import CredentialMaterial
from execution.exchange_gateway import (
    ExchangeGatewayDeniedError,
    ExchangeGatewayUnavailableError,
    ReadOnlyAdapterFactory,
)

DEFAULT_TESTNET_BASE_URL = "https://testnet.binance.vision"
_ALLOWED_TESTNET_HOSTS = frozenset({"testnet.binance.vision"})
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _validate_testnet_base_url(base_url: str) -> str:
    parsed = urlparse(str(base_url or "").strip())
    if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_TESTNET_HOSTS:
        raise ExchangeGatewayDeniedError(
            "read-only adapter only permits https://testnet.binance.vision"
        )
    return f"https://{parsed.hostname}"


class BinanceSpotTestnetReadOnlyAdapter:
    """Strictly read-only Binance Spot Testnet adapter with rate-limit backoff and cleanup."""

    def __init__(
        self,
        *,
        scope: ClientScope,
        material: CredentialMaterial,
        base_url: str = DEFAULT_TESTNET_BASE_URL,
        timeout_seconds: float = 10.0,
        max_retries: int = 2,
        backoff_base_seconds: float = 0.25,
        recv_window_ms: int = 5000,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if scope.venue.lower() != "binance" or scope.environment.lower() != "testnet":
            raise ExchangeGatewayDeniedError("exchange request denied")
        self._scope = scope
        self._material = material
        self._base_url = _validate_testnet_base_url(base_url)
        self._timeout_seconds = float(timeout_seconds)
        self._max_retries = max(0, int(max_retries))
        self._backoff_base = max(0.01, float(backoff_base_seconds))
        self._recv_window_ms = int(recv_window_ms)
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(connect=min(5.0, self._timeout_seconds), read=self._timeout_seconds, write=5.0, pool=5.0),
        )
        self._closed = False

    def _sign_params(self, params: dict[str, Any]) -> tuple[str, dict[str, str]]:
        signed = dict(params)
        signed["recvWindow"] = self._recv_window_ms
        signed["timestamp"] = int(time.time() * 1000)
        query = urlencode(signed)
        signature = hmac.new(
            self._material.api_secret.encode("utf-8"),
            query.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        headers = {"X-MBX-APIKEY": self._material.api_key}
        return f"{query}&signature={signature}", headers

    async def _signed_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if self._closed:
            raise ExchangeGatewayUnavailableError("exchange adapter is closed")
        attempt = 0
        while True:
            query_with_sig, headers = self._sign_params(params or {})
            try:
                response = await self._client.get(f"{path}?{query_with_sig}", headers=headers)
            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt < self._max_retries:
                    attempt += 1
                    await asyncio.sleep(self._backoff_base * (2 ** (attempt - 1)))
                    continue
                raise ExchangeGatewayUnavailableError("exchange gateway request timed out or failed") from None
            except Exception:
                raise ExchangeGatewayUnavailableError("exchange gateway unavailable") from None

            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError:
                    raise ExchangeGatewayUnavailableError("exchange gateway invalid payload") from None

            if response.status_code in _RETRYABLE_STATUS_CODES and attempt < self._max_retries:
                attempt += 1
                retry_after = response.headers.get("Retry-After")
                delay = self._backoff_base * (2 ** (attempt - 1))
                if retry_after:
                    try:
                        delay = min(5.0, max(delay, float(retry_after)))
                    except ValueError:
                        pass
                await asyncio.sleep(delay)
                continue

            if response.status_code in {401, 403}:
                raise ExchangeGatewayDeniedError("exchange request denied")
            raise ExchangeGatewayUnavailableError(
                f"exchange gateway upstream error (http_{response.status_code})"
            )

    async def fetch_balance(self) -> dict[str, Any]:
        payload = await self._signed_get("/api/v3/account")
        balances = []
        for item in payload.get("balances", []):
            free = str(item.get("free", "0"))
            locked = str(item.get("locked", "0"))
            if float(free) > 0.0 or float(locked) > 0.0:
                balances.append({"asset": item.get("asset"), "free": free, "locked": locked})
        return {
            "venue": "binance",
            "environment": "testnet",
            "account_type": payload.get("accountType"),
            "can_trade": bool(payload.get("canTrade", False)),
            "balances": balances,
            "evidence_class": "testnet",
        }

    async def fetch_open_orders(self) -> list[dict[str, Any]]:
        payload = await self._signed_get("/api/v3/openOrders")
        if not isinstance(payload, list):
            raise ExchangeGatewayUnavailableError("exchange gateway invalid payload")
        return [
            {
                "symbol": item.get("symbol"),
                "order_id": str(item.get("orderId", "")),
                "client_order_id": item.get("clientOrderId"),
                "side": str(item.get("side", "")).lower(),
                "status": item.get("status"),
                "price": str(item.get("price", "0")),
                "orig_qty": str(item.get("origQty", "0")),
                "executed_qty": str(item.get("executedQty", "0")),
            }
            for item in payload
        ]

    async def fetch_trades(self, *, symbol: str | None = None) -> list[dict[str, Any]]:
        target_symbol = (symbol or "BTCUSDT").strip().upper().replace("/", "")
        payload = await self._signed_get("/api/v3/myTrades", {"symbol": target_symbol, "limit": 50})
        if not isinstance(payload, list):
            raise ExchangeGatewayUnavailableError("exchange gateway invalid payload")
        return [
            {
                "symbol": item.get("symbol"),
                "trade_id": str(item.get("id", "")),
                "order_id": str(item.get("orderId", "")),
                "side": "buy" if item.get("isBuyer") else "sell",
                "price": str(item.get("price", "0")),
                "qty": str(item.get("qty", "0")),
                "commission": str(item.get("commission", "0")),
                "commission_asset": item.get("commissionAsset"),
                "time_ms": item.get("time"),
            }
            for item in payload
        ]

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owns_client:
            await self._client.aclose()


def build_binance_testnet_readonly_adapter_factory(
    *,
    base_url: str = DEFAULT_TESTNET_BASE_URL,
    timeout_seconds: float = 10.0,
    max_retries: int = 2,
    client_factory: Any = None,
) -> ReadOnlyAdapterFactory:
    """Create a ``ReadOnlyAdapterFactory`` validated for ``('binance', 'testnet')``."""
    validated_url = _validate_testnet_base_url(base_url)

    def _factory(scope: ClientScope, material: CredentialMaterial) -> BinanceSpotTestnetReadOnlyAdapter:
        client = client_factory() if callable(client_factory) else None
        return BinanceSpotTestnetReadOnlyAdapter(
            scope=scope,
            material=material,
            base_url=validated_url,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            client=client,
        )

    return _factory


__all__ = [
    "BinanceSpotTestnetReadOnlyAdapter",
    "DEFAULT_TESTNET_BASE_URL",
    "build_binance_testnet_readonly_adapter_factory",
]
