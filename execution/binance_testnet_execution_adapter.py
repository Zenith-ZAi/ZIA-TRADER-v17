"""B19.5 — Explicitly authorized, bounded Binance **Spot Testnet** execution adapter.

This is a *separate* adapter from ``BinanceSpotTestnetReadOnlyAdapter`` (read
only) and from the Mainnet adapter. It can submit, query and cancel orders but
**only** against ``https://testnet.binance.vision``:

- any other host (``api.binance.com``, public ``data-api``, etc.) is rejected;
- a :class:`TestnetExecutionAuthorization` must be explicitly granted, and live
  trading must be disabled at construction time (``live_trading_enabled=True``
  is rejected). ``LIVE_TRADING_ENABLED=false`` / ``LIVE_KILL_SWITCH=true``
  remain the platform defaults;
- per-order notional, per-session cumulative notional, allowed symbols and open
  order count are capped;
- quantities are floored to ``LOT_SIZE`` and prices to ``PRICE_FILTER`` tick,
  with ``MIN_NOTIONAL`` enforcement (:mod:`execution.symbol_rules`);
- every order carries a deterministic client order id; duplicate submissions
  of the same id return the existing order (idempotency);
- ``POST /api/v3/order`` is never blindly retried: on timeout the adapter
  reconciles by querying ``origClientOrderId`` and reports ``UNKNOWN`` when the
  exchange cannot confirm;
- ``emergency_stop()`` cancels every open order for the scope and halts all
  further submissions;
- :meth:`ledger_facts` converts fills into append-only ledger facts tagged
  ``environment="testnet"`` for ``core.authoritative_ledger``.

Real (external) execution is BLOCKED unless valid Testnet credentials and an
explicit authorization are supplied; the sandbox reports BLOCKED, never PASSED.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from core.client_scope import ClientScope
from core.credential_vault import CredentialMaterial
from execution.exchange_gateway import (
    ExchangeGatewayDeniedError,
    ExchangeGatewayError,
    ExchangeGatewayUnavailableError,
)
from execution.symbol_rules import SymbolFilters, SymbolRuleError, select_symbol_filters

DEFAULT_TESTNET_BASE_URL = "https://testnet.binance.vision"
_ALLOWED_TESTNET_HOSTS = frozenset({"testnet.binance.vision"})
_RETRYABLE_GET_STATUS = frozenset({429, 500, 502, 503, 504})
_TERMINAL_STATUSES = frozenset({"FILLED", "CANCELED", "REJECTED", "EXPIRED", "EXPIRED_IN_MATCH"})

ORDER_PENDING = "PENDING"
ORDER_OPEN = "OPEN"
ORDER_PARTIAL = "PARTIAL_FILL"
ORDER_FILLED = "FILLED"
ORDER_CANCELED = "CANCELED"
ORDER_REJECTED = "REJECTED"
ORDER_UNKNOWN = "UNKNOWN"

_STATUS_MAP = {
    "NEW": ORDER_OPEN,
    "PENDING_NEW": ORDER_PENDING,
    "PARTIALLY_FILLED": ORDER_PARTIAL,
    "FILLED": ORDER_FILLED,
    "CANCELED": ORDER_CANCELED,
    "PENDING_CANCEL": ORDER_OPEN,
    "REJECTED": ORDER_REJECTED,
    "EXPIRED": ORDER_REJECTED,
    "EXPIRED_IN_MATCH": ORDER_REJECTED,
}


class TestnetExecutionDeniedError(ExchangeGatewayDeniedError):
    """Fail-closed refusal: not authorized, live enabled, cap exceeded, bad host."""


class TestnetOrderRejectedError(ExchangeGatewayError):
    """The exchange accepted the request and rejected the order."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class TestnetOrderStatusUnknown(ExchangeGatewayUnavailableError):
    """Submission outcome not confirmed; caller must reconcile, never resubmit blindly."""

    def __init__(self, client_order_id: str) -> None:
        super().__init__("testnet_order_status_unknown")
        self.client_order_id = client_order_id


def _validate_testnet_base_url(base_url: str) -> str:
    parsed = urlparse(str(base_url or "").strip())
    if parsed.scheme != "https" or (parsed.hostname or "") not in _ALLOWED_TESTNET_HOSTS \
            or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise TestnetExecutionDeniedError("testnet execution adapter only permits https://testnet.binance.vision")
    return "https://testnet.binance.vision"


@dataclass(frozen=True)
class TestnetExecutionAuthorization:
    """Explicit, bounded authorization for virtual Testnet orders."""

    granted: bool = False
    max_order_notional: Decimal = Decimal("0")
    max_session_notional: Decimal = Decimal("0")
    allowed_symbols: frozenset[str] = frozenset()
    max_open_orders: int = 0
    reason: str = "not_granted"
    authorized_by: str = ""

    def check(self, *, live_trading_enabled: bool) -> None:
        if live_trading_enabled:
            raise TestnetExecutionDeniedError("live trading must remain disabled for testnet execution")
        if not self.granted or not self.authorized_by:
            raise TestnetExecutionDeniedError("testnet execution not authorized")
        if self.max_order_notional <= 0 or self.max_session_notional <= 0:
            raise TestnetExecutionDeniedError("testnet execution caps missing")
        if not self.allowed_symbols:
            raise TestnetExecutionDeniedError("testnet execution symbol allowlist empty")


@dataclass
class TestnetOrder:
    symbol: str
    client_order_id: str
    side: str
    type: str
    status: str
    order_id: str = ""
    price: str = "0"
    orig_qty: str = "0"
    executed_qty: str = "0"
    cummulative_quote_qty: str = "0"
    fills: list[dict[str, Any]] = field(default_factory=list)
    error_code: str | None = None
    environment: str = "testnet"
    evidence_class: str = "testnet"

    @property
    def terminal(self) -> bool:
        return self.status in {ORDER_FILLED, ORDER_CANCELED, ORDER_REJECTED}

    def as_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol, "client_order_id": self.client_order_id, "side": self.side,
            "type": self.type, "status": self.status, "order_id": self.order_id,
            "price": self.price, "orig_qty": self.orig_qty, "executed_qty": self.executed_qty,
            "cummulative_quote_qty": self.cummulative_quote_qty, "fills": list(self.fills),
            "error_code": self.error_code, "environment": self.environment,
            "evidence_class": self.evidence_class,
        }


def deterministic_client_order_id(strategy_id: str, signal_id: str, *, attempt: int = 0) -> str:
    """Stable id for the same (strategy, signal, attempt): prevents duplicate orders."""
    raw = f"{strategy_id}|{signal_id}|{int(attempt)}".encode("utf-8")
    return "zia" + hashlib.sha256(raw).hexdigest()[:32]


class BinanceSpotTestnetExecutionAdapter:
    """Bounded Testnet order adapter (limit/market orders, query, cancel, stop)."""

    def __init__(
        self,
        *,
        scope: ClientScope,
        material: CredentialMaterial,
        authorization: TestnetExecutionAuthorization,
        live_trading_enabled: bool = False,
        base_url: str = DEFAULT_TESTNET_BASE_URL,
        timeout_seconds: float = 10.0,
        max_retries: int = 2,
        backoff_base_seconds: float = 0.25,
        recv_window_ms: int = 5000,
        reconcile_attempts: int = 3,
        reconcile_delay_seconds: float = 0.5,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if str(scope.venue).lower() != "binance" or str(scope.environment).lower() != "testnet":
            raise TestnetExecutionDeniedError("testnet execution adapter requires a binance/testnet scope")
        authorization.check(live_trading_enabled=live_trading_enabled)
        self._scope = scope
        self._authorization = authorization
        self._material = material
        self._base_url = _validate_testnet_base_url(base_url)
        self._timeout = float(timeout_seconds)
        self._max_retries = max(0, int(max_retries))
        self._backoff_base = max(0.01, float(backoff_base_seconds))
        self._recv_window_ms = int(recv_window_ms)
        self._reconcile_attempts = max(1, int(reconcile_attempts))
        self._reconcile_delay = max(0.0, float(reconcile_delay_seconds))
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(connect=min(5.0, self._timeout), read=self._timeout, write=5.0, pool=5.0),
        )
        self._filters: dict[str, SymbolFilters] = {}
        self._time_offset_ms = 0
        self._session_notional = Decimal("0")
        self._known_orders: dict[str, TestnetOrder] = {}
        self._halted = False
        self._halt_reason = ""
        self._submitted = 0
        self._canceled = 0
        self._closed = False

    # ------------------------------------------------------------ transport
    def _sign(self, params: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        signed = dict(params)
        signed["recvWindow"] = self._recv_window_ms
        signed["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
        query = urlencode(signed)
        signature = hmac.new(self._material.api_secret.encode("utf-8"), query.encode("utf-8"),
                             hashlib.sha256).hexdigest()
        return signed, {"X-MBX-APIKEY": self._material.api_key, "_signed_query": f"{query}&signature={signature}"}

    async def _call(self, method: str, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._closed:
            raise ExchangeGatewayUnavailableError("testnet execution adapter is closed")
        attempt = 0
        while True:
            _, headers = self._sign(params or {})
            query = headers.pop("_signed_query")
            try:
                response = await self._client.request(method, f"{self._base_url}{path}?{query}", headers=headers)
            except (httpx.TimeoutException, httpx.NetworkError):
                if method != "POST" and attempt < self._max_retries:
                    attempt += 1
                    await asyncio.sleep(self._backoff_base * (2 ** (attempt - 1)))
                    continue
                raise TestnetOrderStatusUnknown(str((params or {}).get("newClientOrderId")
                                                     or (params or {}).get("origClientOrderId") or "")) from None
            except Exception:
                raise ExchangeGatewayUnavailableError("testnet execution unavailable") from None
            status = response.status_code
            if status == 200:
                try:
                    payload = response.json()
                except ValueError:
                    raise ExchangeGatewayUnavailableError("testnet invalid payload") from None
                if not isinstance(payload, dict):
                    raise ExchangeGatewayUnavailableError("testnet invalid payload")
                return payload
            if status in (401, 403):
                raise TestnetExecutionDeniedError("testnet credentials rejected")
            if status in _RETRYABLE_GET_STATUS and method != "POST" and attempt < self._max_retries:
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
            if status in _RETRYABLE_GET_STATUS:
                raise ExchangeGatewayUnavailableError(f"testnet upstream error (http_{status})")
            raise TestnetOrderRejectedError(f"testnet_request_rejected_http_{status}")

    # ---------------------------------------------------------------- state
    def _ensure_running(self, action: str) -> None:
        if self._halted:
            raise TestnetExecutionDeniedError(f"testnet execution halted: {self._halt_reason}")
        if action == "submit":
            self._authorization.check(live_trading_enabled=False)

    async def sync_time(self) -> int:
        payload, _ = await self._public_get("/api/v3/time")
        server = int(payload.get("serverTime", 0) or 0)
        if server <= 0:
            raise ExchangeGatewayUnavailableError("testnet invalid payload")
        local = int(time.time() * 1000)
        self._time_offset_ms = server - local
        return self._time_offset_ms

    async def _public_get(self, path: str) -> tuple[dict[str, Any], httpx.Response]:
        response = await self._client.get(f"{self._base_url}{path}")
        if response.status_code != 200:
            raise ExchangeGatewayUnavailableError(f"testnet upstream error (http_{response.status_code})")
        try:
            payload = response.json()
        except ValueError:
            raise ExchangeGatewayUnavailableError("testnet invalid payload") from None
        return payload, response

    async def symbol_filters(self, symbol: str, *, refresh: bool = False) -> SymbolFilters:
        target = self._normalize_symbol(symbol)
        if not refresh and target in self._filters:
            return self._filters[target]
        payload, _ = await self._public_get(f"/api/v3/exchangeInfo?symbol={target}")
        try:
            filters = select_symbol_filters(payload, target)
        except SymbolRuleError as exc:
            raise ExchangeGatewayUnavailableError(f"testnet symbol unavailable ({exc.code})") from None
        self._filters[target] = filters
        return filters

    async def get_account_balance(self) -> dict[str, Any]:
        payload = await self._call("GET", "/api/v3/account")
        balances = [
            {"asset": item.get("asset"), "free": str(item.get("free", "0")), "locked": str(item.get("locked", "0"))}
            for item in payload.get("balances", [])
            if float(item.get("free", 0) or 0) > 0 or float(item.get("locked", 0) or 0) > 0
        ]
        return {"venue": "binance", "environment": "testnet", "evidence_class": "testnet",
                "can_trade": bool(payload.get("canTrade", False)), "balances": balances}

    async def list_open_orders(self, symbol: str | None = None) -> list[dict[str, Any]]:
        params = {"symbol": self._normalize_symbol(symbol)} if symbol else {}
        _, headers = self._sign(params)
        query = headers.pop("_signed_query")
        response = await self._client.get(f"{self._base_url}/api/v3/openOrders?{query}", headers=headers)
        if response.status_code in (401, 403):
            raise TestnetExecutionDeniedError("testnet credentials rejected")
        if response.status_code != 200:
            raise ExchangeGatewayUnavailableError(f"testnet upstream error (http_{response.status_code})")
        payload = response.json()
        if not isinstance(payload, list):
            raise ExchangeGatewayUnavailableError("testnet invalid payload")
        return [
            {"symbol": item.get("symbol"), "order_id": str(item.get("orderId", "")),
             "client_order_id": item.get("clientOrderId"), "side": str(item.get("side", "")).lower(),
             "status": item.get("status"), "price": str(item.get("price", "0")),
             "orig_qty": str(item.get("origQty", "0")), "executed_qty": str(item.get("executedQty", "0"))}
            for item in payload
        ]

    # ---------------------------------------------------------------- orders
    @staticmethod
    def _normalize_symbol(symbol: str) -> str:
        value = str(symbol or "").strip().upper().replace("/", "").replace("-", "")
        if not value.isalnum() or not 5 <= len(value) <= 24:
            raise TestnetExecutionDeniedError("invalid symbol")
        return value

    async def validate_order(self, *, symbol: str, side: str, qty: Decimal, price: Decimal | None = None,
                             reference_price: Decimal | None = None) -> dict[str, Any]:
        target = self._normalize_symbol(symbol)
        side_upper = str(side).upper()
        if side_upper not in ("BUY", "SELL"):
            raise TestnetExecutionDeniedError("invalid side")
        if target not in self._authorization.allowed_symbols:
            raise TestnetExecutionDeniedError("symbol not authorized")
        filters = await self.symbol_filters(target)
        try:
            normalized = filters.validate_order(qty=Decimal(qty), price=price, reference_price=reference_price)
        except SymbolRuleError as exc:
            raise TestnetExecutionDeniedError(f"order validation failed: {exc.code}") from None
        notional = normalized["notional"]
        if notional > self._authorization.max_order_notional:
            raise TestnetExecutionDeniedError("order notional exceeds per-order cap")
        if self._session_notional + notional > self._authorization.max_session_notional:
            raise TestnetExecutionDeniedError("session notional cap exceeded")
        return {"symbol": target, "side": side_upper, **normalized}

    async def _count_open_orders(self, symbol: str | None = None) -> int:
        return len(await self.list_open_orders(symbol))

    async def submit_order(self, *, symbol: str, side: str, qty: Decimal, price: Decimal | None = None,
                           client_order_id: str, reference_price: Decimal | None = None,
                           time_in_force: str = "GTC") -> TestnetOrder:
        """Submit a bounded Testnet order. Market orders require ``reference_price``."""
        self._ensure_running("submit")
        if not client_order_id or not client_order_id.replace("-", "").replace("_", "").isalnum() \
                or not 3 <= len(client_order_id) <= 36:
            raise TestnetExecutionDeniedError("invalid client order id")
        existing = await self._lookup_existing(client_order_id)
        if existing is not None:
            return existing  # idempotent: never duplicate the same client order id
        validated = await self.validate_order(symbol=symbol, side=side, qty=qty, price=price,
                                              reference_price=reference_price)
        target = validated["symbol"]
        if await self._count_open_orders(target) >= self._authorization.max_open_orders:
            raise TestnetExecutionDeniedError("max open orders reached")
        order_type = "LIMIT" if "price" in validated else "MARKET"
        params: dict[str, Any] = {
            "symbol": target, "side": validated["side"], "type": order_type,
            "newClientOrderId": client_order_id, "newOrderRespType": "FULL",
        }
        if order_type == "LIMIT":
            params.update({"quantity": format(validated["qty"], "f"), "price": format(validated["price"], "f"),
                           "timeInForce": time_in_force})
        else:
            params["quantity"] = format(validated["qty"], "f")
        self._session_notional += validated["notional"]
        self._submitted += 1
        pending = TestnetOrder(symbol=target, client_order_id=client_order_id, side=validated["side"],
                               type=order_type, status=ORDER_PENDING, orig_qty=params["quantity"])
        self._known_orders[client_order_id] = pending
        try:
            payload = await self._call("POST", "/api/v3/order", params)
        except TestnetOrderStatusUnknown:
            reconciled = await self.reconcile(client_order_id, symbol=target)
            if reconciled is None:
                pending.status = ORDER_UNKNOWN
                self._session_notional -= validated["notional"]  # not confirmed by the exchange
                return pending
            return reconciled
        except TestnetOrderRejectedError as exc:
            self._session_notional -= validated["notional"]
            rejected = TestnetOrder(symbol=target, client_order_id=client_order_id, side=validated["side"],
                                    type=order_type, status=ORDER_REJECTED, error_code=exc.code,
                                    orig_qty=params["quantity"])
            self._known_orders[client_order_id] = rejected
            return rejected
        order = self._parse_order(payload, fallback=params)
        self._known_orders[client_order_id] = order
        return order

    async def _lookup_existing(self, client_order_id: str) -> TestnetOrder | None:
        known = self._known_orders.get(client_order_id)
        if known is not None and known.terminal:
            return known
        return await self.reconcile(client_order_id, symbol=known.symbol if known else None)

    async def reconcile(self, client_order_id: str, *, symbol: str | None = None) -> TestnetOrder | None:
        """Query ``origClientOrderId`` (with the symbol) to confirm an uncertain submission."""
        known = self._known_orders.get(client_order_id)
        target = symbol or (known.symbol if known else None)
        if not target:
            return None
        for attempt in range(self._reconcile_attempts):
            try:
                payload = await self._call("GET", "/api/v3/order",
                                           {"symbol": target, "origClientOrderId": client_order_id})
            except TestnetOrderRejectedError:
                return None  # exchange says the order does not exist
            except (ExchangeGatewayUnavailableError, TestnetExecutionDeniedError):
                if attempt + 1 >= self._reconcile_attempts:
                    return None
                await asyncio.sleep(self._reconcile_delay)
                continue
            order = self._parse_order(payload, fallback={"orig_qty": str(payload.get("origQty", "0"))})
            self._known_orders[client_order_id] = order
            return order
        return None

    async def get_order(self, *, symbol: str, order_id: str | None = None,
                        client_order_id: str | None = None) -> TestnetOrder:
        target = self._normalize_symbol(symbol)
        if not order_id and not client_order_id:
            raise TestnetExecutionDeniedError("order id or client order id required")
        params: dict[str, Any] = {"symbol": target}
        if order_id:
            params["orderId"] = str(int(order_id))
        else:
            params["origClientOrderId"] = client_order_id
        payload = await self._call("GET", "/api/v3/order", params)
        order = self._parse_order(payload, fallback={})
        self._known_orders[order.client_order_id] = order
        return order

    async def cancel_order(self, *, symbol: str, order_id: str | None = None,
                           client_order_id: str | None = None) -> TestnetOrder:
        self._ensure_running("cancel")
        target = self._normalize_symbol(symbol)
        params: dict[str, Any] = {"symbol": target}
        if order_id:
            params["orderId"] = str(int(order_id))
        elif client_order_id:
            params["origClientOrderId"] = client_order_id
        else:
            raise TestnetExecutionDeniedError("order id or client order id required")
        payload = await self._call("DELETE", "/api/v3/order", params)
        order = self._parse_order(payload, fallback={})
        self._known_orders[order.client_order_id] = order
        self._canceled += 1
        return order

    async def emergency_stop(self, *, reason: str = "manual_emergency_stop") -> dict[str, Any]:
        """Cancel every open order in authorized symbols and halt new submissions."""
        canceled, failures = 0, []
        symbols = sorted(self._authorization.allowed_symbols) if self._authorization.allowed_symbols else [None]
        for symbol in symbols:
            try:
                params = {"symbol": self._normalize_symbol(symbol)} if symbol else {}
                _, headers = self._sign(params)
                query = headers.pop("_signed_query")
                response = await self._client.delete(f"{self._base_url}/api/v3/openOrders?{query}", headers=headers)
                if response.status_code == 200:
                    body = response.json()
                    canceled += len(body) if isinstance(body, list) else 0
                else:
                    failures.append(self._normalize_symbol(symbol) if symbol else "ALL")
            except Exception:
                failures.append(self._normalize_symbol(symbol) if symbol else "ALL")
        self._halted = True
        self._halt_reason = reason
        return {"halted": True, "reason": reason, "canceled_orders": canceled,
                "failed_symbols": failures, "environment": "testnet"}

    @property
    def halted(self) -> bool:
        return self._halted

    def ledger_facts(self, order: TestnetOrder) -> list[dict[str, Any]]:
        """Convert confirmed fills into append-only ledger facts (testnet evidence class)."""
        facts: list[dict[str, Any]] = []
        if order.status not in (ORDER_FILLED, ORDER_PARTIAL):
            return facts
        for fill in order.fills:
            fact_id = f"testnet:{self._scope.account_id}:{order.order_id or order.client_order_id}:{fill.get('tradeId') or fill.get('trade_id')}"
            facts.append({
                "fact_type": "fill",
                "fact_id": fact_id,
                "environment": "testnet",
                "evidence_class": "testnet",
                "symbol": order.symbol,
                "side": order.side.lower(),
                "price": str(fill.get("price", "0")),
                "qty": str(fill.get("qty", "0")),
                "fee": str(fill.get("commission", "0")),
                "fee_asset": fill.get("commissionAsset"),
                "order_id": order.order_id,
                "client_order_id": order.client_order_id,
            })
        return facts

    def status(self) -> dict[str, Any]:
        return {
            "venue": "binance", "environment": "testnet", "halted": self._halted,
            "halt_reason": self._halt_reason or None, "submitted": self._submitted,
            "canceled": self._canceled, "session_notional": str(self._session_notional),
            "max_session_notional": str(self._authorization.max_session_notional),
            "max_order_notional": str(self._authorization.max_order_notional),
            "max_open_orders": self._authorization.max_open_orders,
            "live_trading_enabled": False,
        }

    def _parse_order(self, payload: dict[str, Any], *, fallback: dict[str, Any]) -> TestnetOrder:
        raw_status = str(payload.get("status") or "UNKNOWN").upper()
        status = _STATUS_MAP.get(raw_status, ORDER_UNKNOWN)
        fills = []
        for fill in payload.get("fills", []) or []:
            if isinstance(fill, dict):
                fills.append({k: fill.get(k) for k in ("price", "qty", "commission", "commissionAsset", "tradeId")})
        return TestnetOrder(
            symbol=str(payload.get("symbol") or ""),
            client_order_id=str(payload.get("clientOrderId") or fallback.get("newClientOrderId") or ""),
            side=str(payload.get("side") or fallback.get("side") or "").lower(),
            type=str(payload.get("type") or fallback.get("type") or ""),
            status=status,
            order_id=str(payload.get("orderId") or ""),
            price=str(payload.get("price", "0")),
            orig_qty=str(payload.get("origQty") or fallback.get("quantity") or "0"),
            executed_qty=str(payload.get("executedQty", "0")),
            cummulative_quote_qty=str(payload.get("cummulativeQuoteQty", "0")),
            fills=fills,
        )

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owns_client:
            await self._client.aclose()


__all__ = [
    "BinanceSpotTestnetExecutionAdapter",
    "DEFAULT_TESTNET_BASE_URL",
    "TestnetExecutionAuthorization",
    "TestnetExecutionDeniedError",
    "TestnetOrder",
    "TestnetOrderRejectedError",
    "TestnetOrderStatusUnknown",
    "deterministic_client_order_id",
]
