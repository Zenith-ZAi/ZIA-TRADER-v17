from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import pandas as pd

from config.settings import Settings
from execution.adapter_contracts import supports_client_order_id

logger = logging.getLogger(__name__)


class SimulatedExchangeAdapter:
    """Adapter local determinístico o suficiente para testes sem rede."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings
        self.is_connected = False
        self._last_prices: Dict[str, float] = {}

    async def connect(self) -> None:
        await asyncio.sleep(0.01)
        self.is_connected = True
        logger.info("Conectado à exchange simulada.")

    async def close(self) -> None:
        await asyncio.sleep(0.01)
        self.is_connected = False

    async def get_historical_data(self, symbol: str, timeframe: str, limit: int = 100) -> pd.DataFrame:
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        rng = random.Random(int(getattr(self.settings, "SIMULATED_DATA_SEED", 42)))
        cadence = {
            "1m": pd.Timedelta(minutes=1),
            "5m": pd.Timedelta(minutes=5),
            "15m": pd.Timedelta(minutes=15),
            "30m": pd.Timedelta(minutes=30),
            "1h": pd.Timedelta(hours=1),
            "4h": pd.Timedelta(hours=4),
            "1d": pd.Timedelta(days=1),
        }.get(str(timeframe).lower(), pd.Timedelta(minutes=1))
        now = pd.Timestamp(now).floor(cadence).to_pydatetime()
        timestamps: list[datetime] = []
        opens: list[float] = []
        highs: list[float] = []
        lows: list[float] = []
        closes: list[float] = []
        volumes: list[float] = []
        price = 30000.0
        for index in range(limit):
            open_price = price
            close_price = open_price * (1.0 + rng.uniform(-0.004, 0.004))
            high_price = max(open_price, close_price) * (1.0 + rng.uniform(0.0001, 0.002))
            low_price = min(open_price, close_price) * (1.0 - rng.uniform(0.0001, 0.002))
            timestamps.append(now - cadence * (limit - index - 1))
            opens.append(open_price)
            highs.append(high_price)
            lows.append(low_price)
            closes.append(close_price)
            volumes.append(rng.uniform(100, 10000))
            price = close_price
        data = {
            "timestamp": timestamps,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        }
        return pd.DataFrame(data).set_index("timestamp")

    async def get_market_data(self, symbol: str) -> Dict[str, Any]:
        price = random.uniform(1000, 50000)
        self._last_prices[symbol] = price
        return {
            "symbol": symbol,
            "last": price,
            "bid": price * 0.999,
            "ask": price * 1.001,
            "volume": random.uniform(1000, 100000),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "timestamp_source": "simulated",
        }

    async def get_order_book(self, symbol: str, limit: int = 20) -> Dict[str, Any]:
        price = self._last_prices.get(symbol, 10000.0)
        bias = str(getattr(self.settings, "SIMULATED_ORDER_FLOW_BIAS", "neutral")).lower()
        ratio = max(float(getattr(self.settings, "SIMULATED_ORDER_FLOW_RATIO", 2.2)), 1.0)
        bid_weight, ask_weight = (ratio, 1.0) if bias == "bullish" else (1.0, ratio) if bias == "bearish" else (1.0, 1.0)
        return {
            "symbol": symbol,
            "bids": [[price * (1.0 - 0.001 * level), 1.0 * bid_weight / level] for level in range(1, min(limit, 5) + 1)],
            "asks": [[price * (1.0 + 0.001 * level), 1.0 * ask_weight / level] for level in range(1, min(limit, 5) + 1)],
            "limit": limit,
            "simulation_bias": bias,
        }

    async def place_order(self, symbol: str, action: str, order_type: str, quantity: float, price: Optional[float] = None, client_order_id: Optional[str] = None) -> Dict[str, Any]:
        # Refinamento Backend: Simulação de latência de rede real (50ms a 300ms)
        latency = random.uniform(0.05, 0.3)
        await asyncio.sleep(latency)
        
        order_id = f"sim_{datetime.now(timezone.utc).timestamp()}_{random.randint(0, 9999)}"
        
        # Refinamento Backend: Simulação de Slippage Real (0.01% a 0.05%)
        base_price = price if price else random.uniform(1000, 50000)
        slippage = base_price * random.uniform(0.0001, 0.0005)
        filled_price = base_price + slippage if action == "buy" else base_price - slippage
        
        return {
            "status": "success",
            "order_id": order_id,
            "client_order_id": client_order_id,
            "symbol": symbol,
            "action": action,
            "order_type": order_type,
            "filled_price": filled_price,
            "filled_quantity": quantity,
            "latency_ms": latency * 1000,
            "slippage_impact": slippage,
            "commission": quantity * filled_price * 0.001,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    async def cancel_order(self, order_id: str) -> Dict[str, Any]:
        return {"status": "success", "order_id": order_id, "message": "Simulated order cancelled"}

    async def get_order_status(self, order_id: str) -> Dict[str, Any]:
        return {"status": "FILLED", "order_id": order_id}

    async def get_open_orders(self) -> list[Dict[str, Any]]:
        return []

    async def get_positions(self) -> list[Dict[str, Any]]:
        return []

    async def place_protection_order(self, protection: Dict[str, Any]) -> Dict[str, Any]:
        return await self.place_order(
            protection["symbol"],
            protection["action"],
            protection.get("order_type", "market"),
            float(protection["quantity"]),
            protection.get("limit_price") or protection.get("stop_price"),
        )

    async def place_oco_orders(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return {"status": "unsupported", "reason": "adapter simulado usa ordens separadas"}

    async def get_account_balance(self) -> Dict[str, float]:
        return {"USDT": 10000.0, "BTC": 0.5}


class ExchangeConnector:
    """Fachada compatível com o sistema, com seleção segura de adapter."""

    def __init__(self, settings: Settings):
        self.settings = settings
        adapter_name = str(getattr(settings, "MARKET_ADAPTER", "binance")).lower()
        if adapter_name == "forex":
            from execution.forex_adapter import ForexLiveAdapter, ForexPaperAdapter
            forex_mode = str(getattr(settings, "FOREX_MODE", "paper")).lower()
            if forex_mode == "paper":
                self._adapter = ForexPaperAdapter(settings)
                logger.info("ExchangeConnector inicializado em modo Forex paper.")
            elif forex_mode == "live":
                self._adapter = ForexLiveAdapter(settings)
                logger.warning("Adapter Forex live selecionado, mas permanece fail-closed até broker ser configurado.")
            else:
                raise ValueError("FOREX_MODE deve ser paper ou live.")
            return
        elif adapter_name == "mt5":
            from execution.mt5_adapter import MetaTrader5Adapter
            self._adapter = MetaTrader5Adapter(settings)
            logger.info("ExchangeConnector inicializado com adaptador MetaTrader 5.")
            return
        elif adapter_name == "fix":
            from execution.fix_adapter import FIXAdapter
            self._adapter = FIXAdapter(settings)
            logger.info("ExchangeConnector inicializado com adaptador FIX Protocol.")
            return
        mode = settings.BINANCE_MODE.lower()
        if mode in {"testnet", "demo"}:
            from execution.binance_adapter import BinanceSpotAdapter

            self._adapter = BinanceSpotAdapter(settings)
            logger.info("ExchangeConnector inicializado em modo Binance %s.", mode)
        elif mode == "live":
            from execution.mainnet_adapter import BinanceMainnetAdapter

            self._adapter = BinanceMainnetAdapter(settings)
            logger.warning("ExchangeConnector mainnet selecionado explicitamente; kill switch=%s", getattr(self._adapter, "kill_switch_enabled", False))
        elif mode in {"simulated", "simulation", "mock"}:
            self._adapter = SimulatedExchangeAdapter(settings)
            logger.info("ExchangeConnector inicializado em modo de simulação.")
        else:
            raise ValueError("BINANCE_MODE deve ser simulated, testnet ou demo.")

    @classmethod
    def from_adapter(cls, settings: Settings, adapter: Any) -> "ExchangeConnector":
        """Wrap a pre-built adapter (B4: per-user credential/environment)."""
        connector = cls.__new__(cls)
        connector.settings = settings
        connector._adapter = adapter
        return connector

    @property
    def is_connected(self) -> bool:
        return bool(self._adapter.is_connected)

    async def connect(self) -> None:
        await self._adapter.connect()

    async def close(self) -> None:
        await self._adapter.close()

    async def get_historical_data(self, symbol: str, timeframe: str, limit: int = 100) -> pd.DataFrame:
        return await self._adapter.get_historical_data(symbol, timeframe, limit)

    async def get_market_data(self, symbol: str) -> Dict[str, Any]:
        return await self._adapter.get_market_data(symbol)

    async def get_order_book(self, symbol: str, limit: int = 20) -> Dict[str, Any]:
        return await self._adapter.get_order_book(symbol, limit)

    async def normalize_order_values(self, symbol: str, quantity: float, price: Optional[float] = None) -> Dict[str, float]:
        normalizer = getattr(self._adapter, "normalize_order_values", None)
        if normalizer is None:
            result = {"quantity": float(quantity)}
            if price is not None:
                result["price"] = float(price)
            return result
        return await normalizer(symbol, quantity, price)

    async def place_order(self, symbol: str, action: str, order_type: str, quantity: float, price: Optional[float] = None, client_order_id: Optional[str] = None) -> Dict[str, Any]:
        method = self._adapter.place_order
        if client_order_id:
            if not supports_client_order_id(method):
                raise RuntimeError("adapter não declara suporte a client_order_id; envio bloqueado para preservar idempotência")
            return await method(symbol, action, order_type, quantity, price, client_order_id=client_order_id)
        return await method(symbol, action, order_type, quantity, price)

    async def cancel_order(self, order_id: str) -> Dict[str, Any]:
        return await self._adapter.cancel_order(order_id)

    async def get_order_status(self, order_id: str) -> Dict[str, Any]:
        return await self._adapter.get_order_status(order_id)

    async def get_order_by_client_order_id(self, client_order_id: str, symbol: str) -> Optional[Dict[str, Any]]:
        method = getattr(self._adapter, "get_order_by_client_order_id", None)
        if method is None:
            return None
        return await method(client_order_id, symbol)

    async def get_account_balance(self) -> Dict[str, float]:
        return await self._adapter.get_account_balance()

    async def get_open_orders(self) -> list[Dict[str, Any]]:
        method = getattr(self._adapter, "get_open_orders", None)
        return list(await method()) if method is not None else []

    async def get_positions(self) -> list[Dict[str, Any]]:
        method = getattr(self._adapter, "get_positions", None)
        return list(await method()) if method is not None else []

    async def place_protection_order(self, protection: Dict[str, Any]) -> Dict[str, Any]:
        method = getattr(self._adapter, "place_protection_order", None)
        if method is not None:
            return await method(protection)
        return await self.place_order(protection["symbol"], protection["action"], protection.get("order_type", "market"), float(protection["quantity"]), protection.get("limit_price") or protection.get("stop_price"))

    async def place_oco_orders(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        method = getattr(self._adapter, "place_oco_orders", None)
        if method is None:
            return {"status": "unsupported", "reason": "adapter sem OCO nativo"}
        return await method(payload)

    async def trigger_kill_switch(self, reason: str = "manual") -> Dict[str, Any]:
        method = getattr(self._adapter, "trigger_kill_switch", None)
        if method is None:
            return {"status": "unsupported", "reason": "adapter sem kill switch"}
        return await method(reason)
