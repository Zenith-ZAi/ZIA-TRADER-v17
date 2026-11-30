"""Fachada unificada para cripto, Forex e dados B3.

O caminho padrão continua sendo o ExchangeConnector existente. CCXT e Yahoo
são opcionais e nunca habilitam ordens live por si só. B3 é somente leitura até
que exista uma corretora brasileira explicitamente implementada e homologada.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import pandas as pd

from config.settings import Settings
from execution.adapter_contracts import supports_client_order_id
from execution.live_authorization import live_submission_block_reason, execution_gate_status
from execution.exchange_connector import ExchangeConnector
from infra.async_http import AsyncProviderHTTP

logger = logging.getLogger(__name__)


class MarketConnectorError(RuntimeError):
    pass


def normalize_symbol(symbol: str, market: str = "crypto") -> str:
    value = str(symbol or "").strip().upper()
    if not value:
        raise ValueError("símbolo vazio")
    market = market.lower()
    if market in {"crypto", "binance", "ccxt", "spot", "futures"}:
        return value.replace("/", "").replace("-", "").replace("_", "")
    if market in {"forex", "fx"}:
        compact = value.replace("/", "").replace("-", "").replace("_", "")
        if len(compact) == 6:
            return f"{compact[:3]}/{compact[3:]}"
        return value if "/" in value else value
    if market in {"b3", "stocks", "stock"}:
        return value if value.endswith(".SA") else f"{value}.SA"
    return value


def _new_provider_http(settings: Settings, timeout: float) -> AsyncProviderHTTP:
    return AsyncProviderHTTP(
        connect_timeout=float(getattr(settings, "HTTP_CONNECT_TIMEOUT_SECONDS", 5.0)),
        read_timeout=timeout,
        max_connections=int(getattr(settings, "HTTP_MAX_CONNECTIONS", 50)),
        max_keepalive_connections=int(getattr(settings, "HTTP_MAX_KEEPALIVE_CONNECTIONS", 20)),
        provider_concurrency=int(getattr(settings, "HTTP_PROVIDER_CONCURRENCY", 10)),
        failure_threshold=int(getattr(settings, "PROVIDER_FAILURE_THRESHOLD", 3)),
        cooldown_seconds=float(getattr(settings, "PROVIDER_CIRCUIT_COOLDOWN_SECONDS", 60.0)),
        max_retries=int(getattr(settings, "HTTP_MAX_RETRIES", 2)),
        backoff_base_seconds=float(getattr(settings, "HTTP_RETRY_BACKOFF_BASE_SECONDS", 0.25)),
        backoff_max_seconds=float(getattr(settings, "HTTP_RETRY_BACKOFF_MAX_SECONDS", 2.0)),
        jitter_ratio=float(getattr(settings, "HTTP_RETRY_JITTER_RATIO", 0.25)),
    )


class YahooB3Adapter:
    """Dados públicos Yahoo para B3, sem caminho de escrita."""

    def __init__(self, settings: Settings, http_client: AsyncProviderHTTP | None = None):
        self.settings = settings
        self.is_connected = False
        self.base_url = str(getattr(settings, "YAHOO_FINANCE_BASE_URL", "https://query1.finance.yahoo.com/v8/finance/chart"))
        self.timeout = float(getattr(settings, "HTTP_READ_TIMEOUT_SECONDS", getattr(settings, "NEWS_HTTP_TIMEOUT_SECONDS", 8.0)))
        self._owns_http_client = http_client is None
        self.http_client = http_client or _new_provider_http(settings, self.timeout)

    async def connect(self) -> None:
        if self._owns_http_client and self.http_client.client.is_closed:
            self.http_client = _new_provider_http(self.settings, self.timeout)
        self.is_connected = True

    async def close(self) -> None:
        self.is_connected = False
        if self._owns_http_client:
            await self.http_client.aclose()

    async def _chart(self, symbol: str, interval: str = "1h", limit: int = 100) -> pd.DataFrame:
        normalized = normalize_symbol(symbol, "b3")
        period = max(2, int(limit))
        payload = await self.http_client.get_json(
            "yahoo",
            f"{self.base_url}/{normalized}",
            params={"range": "1y", "interval": interval, "events": "history"},
            headers={"User-Agent": "ZIA-Trader-readonly/1.0"},
            ttl_seconds=float(getattr(self.settings, "QUOTE_CACHE_TTL_SECONDS", 30)),
        )
        payload = payload.get("chart", {}).get("result", []) if isinstance(payload, dict) else []
        if not payload:
            raise MarketConnectorError(f"Yahoo não retornou dados para {normalized}")
        result = payload[0]
        timestamps = result.get("timestamp", [])
        quote = (result.get("indicators", {}).get("quote", [{}]) or [{}])[0]
        frame = pd.DataFrame({
            "timestamp": pd.to_datetime(timestamps, unit="s", utc=True),
            "open": quote.get("open", []),
            "high": quote.get("high", []),
            "low": quote.get("low", []),
            "close": quote.get("close", []),
            "volume": quote.get("volume", []),
        }).dropna(subset=["close"]).tail(period).set_index("timestamp")
        if frame.empty:
            raise MarketConnectorError(f"Yahoo retornou série vazia para {normalized}")
        return frame

    async def get_historical_data(self, symbol: str, timeframe: str, limit: int = 100) -> pd.DataFrame:
        if not self.is_connected:
            raise MarketConnectorError("Yahoo B3 não está conectado")
        interval = timeframe if timeframe in {"1m", "5m", "15m", "30m", "1h", "1d", "1wk"} else "1h"
        return await self._chart(symbol, interval=interval, limit=limit)

    async def get_market_data(self, symbol: str) -> Dict[str, Any]:
        frame = await self.get_historical_data(symbol, "1h", 2)
        price = float(frame["close"].iloc[-1])
        return {
            "symbol": normalize_symbol(symbol, "b3"),
            "last": price,
            "bid": price,
            "ask": price,
            "volume": float(frame["volume"].iloc[-1] or 0.0),
            "timestamp": pd.Timestamp(frame.index[-1]).isoformat(),
            "timestamp_source": "ohlcv_candle",
            "timestamp_timeframe": "1h",
            "read_only": True,
        }

    async def get_order_book(self, symbol: str, limit: int = 20) -> Dict[str, Any]:
        return {"symbol": normalize_symbol(symbol, "b3"), "bids": [], "asks": [], "limit": limit, "read_only": True}

    async def place_order(self, *args, **kwargs) -> Dict[str, Any]:
        raise MarketConnectorError("B3 Yahoo é somente leitura; configure uma corretora B3 homologada para ordens")

    async def cancel_order(self, *args, **kwargs) -> Dict[str, Any]:
        raise MarketConnectorError("B3 Yahoo é somente leitura")

    async def get_order_status(self, order_id: str) -> Dict[str, Any]:
        return {"status": "UNSUPPORTED_READ_ONLY", "order_id": order_id}

    async def get_account_balance(self) -> Dict[str, float]:
        return {}

    async def normalize_order_values(self, symbol: str, quantity: float, price: Optional[float] = None) -> Dict[str, float]:
        result = {"quantity": float(quantity)}
        if price is not None:
            result["price"] = float(price)
        return result


class ForexPublicReadOnlyAdapter:
    """Cotações públicas Forex: forex-python primeiro, Yahoo como fallback."""
    def __init__(self, settings: Settings, http_client: AsyncProviderHTTP | None = None):
        self.settings = settings
        self.is_connected = False
        self.base_url = str(getattr(settings, "YAHOO_FINANCE_BASE_URL", "https://query1.finance.yahoo.com/v8/finance/chart"))
        self.timeout = float(getattr(settings, "HTTP_READ_TIMEOUT_SECONDS", getattr(settings, "NEWS_HTTP_TIMEOUT_SECONDS", 8.0)))
        self._owns_http_client = http_client is None
        self.http_client = http_client or _new_provider_http(settings, self.timeout)


    async def connect(self) -> None:
        if self._owns_http_client and self.http_client.client.is_closed:
            self.http_client = _new_provider_http(self.settings, self.timeout)
        self.is_connected = True

    async def close(self) -> None:
        self.is_connected = False
        if self._owns_http_client:
            await self.http_client.aclose()

    @staticmethod
    def _parts(symbol: str) -> tuple[str, str]:
        normalized = normalize_symbol(symbol, "forex")
        compact = normalized.replace("/", "")
        if len(compact) != 6:
            raise MarketConnectorError(f"par Forex inválido: {symbol}")
        return compact[:3], compact[3:]

    def _yahoo_ticker(self, symbol: str) -> str:
        base, quote = self._parts(symbol)
        return f"{base}{quote}=X"

    async def _yahoo_price(self, symbol: str) -> tuple[float, str]:
        payload = await self.http_client.get_json(
            "yahoo_forex",
            f"{self.base_url}/{self._yahoo_ticker(symbol)}",
            params={"range": "1d", "interval": "1m"},
            headers={"User-Agent": "ZIA-Trader-readonly/1.0"},
            ttl_seconds=float(getattr(self.settings, "QUOTE_CACHE_TTL_SECONDS", 30)),
        )
        result = payload.get("chart", {}).get("result", []) if isinstance(payload, dict) else []
        if not result:
            raise MarketConnectorError("Yahoo não retornou cotação Forex")
        quote = (result[0].get("indicators", {}).get("quote", [{}]) or [{}])[0]
        timestamps = result[0].get("timestamp", [])
        valid_rows = [(float(stamp), float(close)) for stamp, close in zip(timestamps, quote.get("close", [])) if stamp is not None and close is not None]
        if not valid_rows:
            raise MarketConnectorError("Yahoo retornou cotação Forex vazia")
        stamp, close = valid_rows[-1]
        return close, datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat()

    async def get_market_data(self, symbol: str) -> Dict[str, Any]:
        base, quote = self._parts(symbol)
        price = None
        quote_timestamp = None
        source = "forex-python"
        timestamp_source = "unverified"
        try:
            def fetch_rate() -> float:
                from forex_python.converter import CurrencyRates
                return float(CurrencyRates().get_rate(base, quote))

            price = await self.http_client.run_sync(
                "forex_python",
                fetch_rate,
                timeout_seconds=self.timeout,
            )
        except Exception as exc:
            logger.warning("forex-python indisponível para %s; usando Yahoo: %s", symbol, exc)
            source = "yahoo-finance"
            price, quote_timestamp = await self._yahoo_price(symbol)
            timestamp_source = "ohlcv_candle"
        return {
            "symbol": f"{base}/{quote}",
            "last": price,
            "bid": price,
            "ask": price,
            "volume": 0.0,
            "source": source,
            "read_only": True,
            "timestamp": quote_timestamp,
            "timestamp_source": timestamp_source,
            "timestamp_timeframe": "1m" if timestamp_source == "ohlcv_candle" else None,
        }

    async def get_historical_data(self, symbol: str, timeframe: str, limit: int = 100) -> pd.DataFrame:
        if not self.is_connected:
            raise MarketConnectorError("Forex público não está conectado")
        ticker = self._yahoo_ticker(symbol)
        interval = timeframe if timeframe in {"1m", "5m", "15m", "30m", "1h", "1d"} else "1h"
        payload = await self.http_client.get_json(
            "yahoo_forex",
            f"{self.base_url}/{ticker}",
            params={"range": "1y", "interval": interval},
            headers={"User-Agent": "ZIA-Trader-readonly/1.0"},
            ttl_seconds=float(getattr(self.settings, "NEWS_CACHE_TTL_SECONDS", 300)),
        )
        result = payload.get("chart", {}).get("result", []) if isinstance(payload, dict) else []
        if not result:
            raise MarketConnectorError("Yahoo não retornou histórico Forex")
        payload = result[0]
        quote = (payload.get("indicators", {}).get("quote", [{}]) or [{}])[0]
        frame = pd.DataFrame({
            "timestamp": pd.to_datetime(payload.get("timestamp", []), unit="s", utc=True),
            "open": quote.get("open", []),
            "high": quote.get("high", []),
            "low": quote.get("low", []),
            "close": quote.get("close", []),
            "volume": quote.get("volume", []),
        }).dropna(subset=["close"]).tail(max(40, min(int(limit), 1000))).set_index("timestamp")
        if frame.empty:
            raise MarketConnectorError("Yahoo retornou histórico Forex vazio")
        return frame

    async def get_order_book(self, symbol: str, limit: int = 20) -> Dict[str, Any]:
        market = await self.get_market_data(symbol)
        return {"symbol": market["symbol"], "bids": [[market["bid"], 0.0]], "asks": [[market["ask"], 0.0]], "limit": limit, "read_only": True}

    async def place_order(self, *args, **kwargs) -> Dict[str, Any]:
        raise MarketConnectorError("Forex público é somente leitura; configure OANDA/FXCM validado para ordens")

    async def cancel_order(self, *args, **kwargs) -> Dict[str, Any]:
        raise MarketConnectorError("Forex público é somente leitura")

    async def get_order_status(self, order_id: str) -> Dict[str, Any]:
        return {"status": "UNSUPPORTED_READ_ONLY", "order_id": order_id}

    async def get_account_balance(self) -> Dict[str, float]:
        return {}

    async def normalize_order_values(self, symbol: str, quantity: float, price: Optional[float] = None) -> Dict[str, float]:
        result = {"quantity": float(quantity)}
        if price is not None:
            result["price"] = float(price)
        return result


class CCXTAdapter:
    """Adapter assíncrono opcional para Spot/Futures, bloqueado sem configuração explícita."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.is_connected = False
        self.exchange = None
        self.market_type = str(getattr(settings, "MARKET_TYPE", "spot")).lower()

    async def connect(self) -> None:
        try:
            import ccxt.async_support as ccxt_async
        except ImportError as exc:
            raise MarketConnectorError("ccxt não está instalado; instale as dependências opcionais") from exc
        exchange_name = str(getattr(self.settings, "CCXT_EXCHANGE_ID", "binance")).lower()
        exchange_class = getattr(ccxt_async, exchange_name, None)
        if exchange_class is None:
            raise MarketConnectorError(f"exchange CCXT não suportada: {exchange_name}")
        options = {"defaultType": self.market_type}
        api_key, secret_key = self._credential_pair()
        self.exchange = exchange_class({
            "apiKey": api_key,
            "secret": secret_key,
            "enableRateLimit": True,
            "options": options,
        })
        await self.exchange.load_markets()
        self.is_connected = True

    def _credential_pair(self) -> tuple[str | None, str | None]:
        """B2: credencial via cofre; ambiente apenas em desenvolvimento."""
        from security.exchange_credentials import (
            ExchangeCredentialsUnavailable,
            resolve_exchange_credentials,
        )

        try:
            credentials = resolve_exchange_credentials(self.settings, required=False)
        except ExchangeCredentialsUnavailable as exc:
            raise MarketConnectorError(str(exc)) from None
        if credentials is None:
            return None, None
        return credentials.api_key, credentials.secret_key

    async def close(self) -> None:
        if self.exchange is not None:
            await self.exchange.close()
        self.is_connected = False

    @staticmethod
    def _ccxt_symbol(symbol: str) -> str:
        value = str(symbol).upper().replace("-", "/")
        if "/" in value:
            return value
        if value.endswith("USDT"):
            return f"{value[:-4]}/USDT"
        return value

    async def get_historical_data(self, symbol: str, timeframe: str, limit: int = 100) -> pd.DataFrame:
        if not self.is_connected or self.exchange is None:
            raise MarketConnectorError("CCXT não está conectado")
        rows = await self.exchange.fetch_ohlcv(self._ccxt_symbol(symbol), timeframe=timeframe, limit=min(int(limit), 1000))
        frame = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], unit="ms", utc=True)
        return frame.set_index("timestamp")

    async def get_market_data(self, symbol: str) -> Dict[str, Any]:
        if not self.is_connected or self.exchange is None:
            raise MarketConnectorError("CCXT não está conectado")
        ticker = await self.exchange.fetch_ticker(self._ccxt_symbol(symbol))
        timestamp_ms = ticker.get("timestamp")
        try:
            timestamp = datetime.fromtimestamp(float(timestamp_ms) / 1000.0, tz=timezone.utc).isoformat()
        except (TypeError, ValueError, OverflowError, OSError):
            timestamp = None
        return {
            "symbol": symbol,
            "last": ticker.get("last"),
            "bid": ticker.get("bid"),
            "ask": ticker.get("ask"),
            "volume": ticker.get("baseVolume"),
            "timestamp": timestamp,
            "timestamp_source": "exchange_tick",
        }

    async def get_order_book(self, symbol: str, limit: int = 20) -> Dict[str, Any]:
        if not self.is_connected or self.exchange is None:
            raise MarketConnectorError("CCXT não está conectado")
        return await self.exchange.fetch_order_book(self._ccxt_symbol(symbol), limit=limit)

    async def place_order(
        self,
        symbol: str,
        action: str,
        order_type: str,
        quantity: float,
        price: Optional[float] = None,
        client_order_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not bool(getattr(self.settings, "AUTONOMOUS_TRADING_ENABLED", False)):
            raise MarketConnectorError("CCXT live bloqueado: AUTONOMOUS_TRADING_ENABLED=false")
        if bool(getattr(self.settings, "SHADOW_MODE_ENABLED", True)):
            raise MarketConnectorError("CCXT live bloqueado durante shadow mode")
        authorization_error = live_submission_block_reason(self.settings)
        if authorization_error:
            raise MarketConnectorError(f"CCXT live bloqueado: {authorization_error}")
        # CCXT não está homologado para preservar/consultar clientOrderId por exchange.
        # Não chamar create_order até esse contrato e a reconciliação remota existirem.
        raise MarketConnectorError(
            "CCXT live desabilitado: client_order_id e reconciliação remota não homologados"
        )

    async def cancel_order(self, order_id: str, symbol: Optional[str] = None) -> Dict[str, Any]:
        if self.exchange is None:
            raise MarketConnectorError("CCXT não está conectado")
        return await self.exchange.cancel_order(order_id, self._ccxt_symbol(symbol) if symbol else None)

    async def get_order_status(self, order_id: str, symbol: Optional[str] = None) -> Dict[str, Any]:
        if self.exchange is None:
            raise MarketConnectorError("CCXT não está conectado")
        return await self.exchange.fetch_order(order_id, self._ccxt_symbol(symbol) if symbol else None)

    async def get_account_balance(self) -> Dict[str, float]:
        if self.exchange is None:
            raise MarketConnectorError("CCXT não está conectado")
        balance = await self.exchange.fetch_balance()
        return {key: float(value.get("free", 0.0) or 0.0) for key, value in balance.get("total", {}).items() if value is not None}


class MarketConnector:
    """Contrato único de mercado para os serviços do backend."""

    def __init__(self, settings: Settings, exchange_connector: ExchangeConnector | None = None, http_client: AsyncProviderHTTP | None = None):
        self.settings = settings
        adapter_name = str(getattr(settings, "MARKET_ADAPTER", "binance")).lower()
        market_type = str(getattr(settings, "MARKET_TYPE", "spot")).lower()
        if adapter_name in {"b3", "yahoo", "stocks"}:
            self.market = "b3"
            self._adapter = YahooB3Adapter(settings, http_client=http_client)
        elif adapter_name in {"forex", "fx"} and str(getattr(settings, "FOREX_MODE", "paper")).lower() in {"public", "readonly", "read_only"}:
            self.market = "forex"
            self._adapter = ForexPublicReadOnlyAdapter(settings, http_client=http_client)
        elif adapter_name == "ccxt" or (adapter_name == "binance" and market_type == "futures"):
            self.market = "crypto"
            self._adapter = CCXTAdapter(settings)
        else:
            self.market = "forex" if adapter_name in {"forex", "fx"} else "crypto"
            self._adapter = exchange_connector or ExchangeConnector(settings)

    @property
    def market_type(self) -> str:
        return str(getattr(self.settings, "MARKET_TYPE", "spot")).lower()

    @property
    def is_connected(self) -> bool:
        return bool(self._adapter.is_connected)

    def normalize_symbol(self, symbol: str) -> str:
        return normalize_symbol(symbol, self.market)

    def canonical_symbol(self, symbol: str) -> str:
        value = str(symbol or "").strip().upper()
        if self.market == "crypto":
            compact = value.replace("/", "").replace("-", "").replace("_", "")
            return f"{compact[:-4]}/USDT" if compact.endswith("USDT") else value
        return normalize_symbol(value, self.market)

    async def connect(self) -> None:
        await self._adapter.connect()

    async def close(self) -> None:
        await self._adapter.close()

    async def get_historical_data(self, symbol: str, timeframe: str, limit: int = 100) -> pd.DataFrame:
        return await self._adapter.get_historical_data(self.normalize_symbol(symbol), timeframe, limit)

    async def get_market_data(self, symbol: str) -> Dict[str, Any]:
        return await self._adapter.get_market_data(self.normalize_symbol(symbol))

    async def get_order_book(self, symbol: str, limit: int = 20) -> Dict[str, Any]:
        return await self._adapter.get_order_book(self.normalize_symbol(symbol), limit)

    async def normalize_order_values(self, symbol: str, quantity: float, price: Optional[float] = None) -> Dict[str, float]:
        return await self._adapter.normalize_order_values(self.normalize_symbol(symbol), quantity, price)

    def _assert_live_write_gate(self) -> None:
        if getattr(self, "settings", None) is None:
            raise MarketConnectorError("submissão bloqueada: configuração do adapter ausente")
        gates = execution_gate_status(self.settings)
        if gates["live_adapter_selected"] and not gates["live_flags_passed"]:
            raise MarketConnectorError(f"submissão live bloqueada: {gates['block_reason']}")

    async def place_order(self, symbol: str, action: str, order_type: str, quantity: float, price: Optional[float] = None, client_order_id: Optional[str] = None) -> Dict[str, Any]:
        self._assert_live_write_gate()
        method = self._adapter.place_order
        normalized = self.normalize_symbol(symbol)
        if client_order_id:
            if not supports_client_order_id(method):
                raise MarketConnectorError("adapter não declara suporte a client_order_id; envio bloqueado para preservar idempotência")
            return await method(normalized, action, order_type, quantity, price, client_order_id=client_order_id)
        return await method(normalized, action, order_type, quantity, price)

    async def cancel_order(self, order_id: str, symbol: Optional[str] = None) -> Dict[str, Any]:
        if symbol is None:
            return await self._adapter.cancel_order(order_id)
        return await self._adapter.cancel_order(order_id, self.normalize_symbol(symbol))

    async def get_order_status(self, order_id: str, symbol: Optional[str] = None) -> Dict[str, Any]:
        if symbol is None:
            return await self._adapter.get_order_status(order_id)
        return await self._adapter.get_order_status(order_id, self.normalize_symbol(symbol))

    async def get_order_by_client_order_id(self, client_order_id: str, symbol: str) -> Optional[Dict[str, Any]]:
        method = getattr(self._adapter, "get_order_by_client_order_id", None)
        if method is None:
            return None
        return await method(client_order_id, self.normalize_symbol(symbol))

    async def get_account_balance(self) -> Dict[str, float]:
        return await self._adapter.get_account_balance()

    async def get_open_orders(self) -> list[Dict[str, Any]]:
        method = getattr(self._adapter, "get_open_orders", None)
        return list(await method()) if method is not None else []

    async def get_positions(self) -> list[Dict[str, Any]]:
        method = getattr(self._adapter, "get_positions", None)
        return list(await method()) if method is not None else []

    async def place_protection_order(self, protection: Dict[str, Any]) -> Dict[str, Any]:
        self._assert_live_write_gate()
        method = getattr(self._adapter, "place_protection_order", None)
        payload = dict(protection)
        payload["symbol"] = self.normalize_symbol(payload["symbol"])
        if method is not None:
            return await method(payload)
        return await self.place_order(payload["symbol"], payload["action"], payload.get("order_type", "market"), float(payload["quantity"]), payload.get("limit_price") or payload.get("stop_price"), payload.get("client_order_id"))

    async def place_oco_orders(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self._assert_live_write_gate()
        method = getattr(self._adapter, "place_oco_orders", None)
        if method is None:
            return {"status": "unsupported", "reason": "adapter sem OCO nativo"}
        return await method({**payload, "symbol": self.normalize_symbol(payload["symbol"])})

    async def trigger_kill_switch(self, reason: str = "manual") -> Dict[str, Any]:
        method = getattr(self._adapter, "trigger_kill_switch", None)
        if method is None:
            return {"status": "unsupported", "reason": "adapter sem kill switch"}
        return await method(reason)
