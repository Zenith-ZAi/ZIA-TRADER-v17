import asyncio
import logging
from typing import Dict, Any, List

from config.settings import Settings
from core.engine import RoboTraderUnified
from core.sniper_engine import SniperEngine
from core.backtest_engine import BacktestEngine

from data.news_processor import NewsProcessor
from execution.exchange_connector import ExchangeConnector
from execution.market_connector import MarketConnector
from execution.order_manager import OrderManager
from execution.live_authorization import execution_gate_status, restore_persisted_kill_state
from infra.redis_cache import RedisCache
from infra.async_http import AsyncProviderHTTP
from core.pullback_registry import PullbackCacheRegistry
from ai.whale_detector import WhaleDetector
from execution.execution_engine import ExecutionEngine
from core.runtime_registry import RuntimeConfigRegistry
from core.command_manager import CoreCommandManager
from core.daily_state_manager import DailyStateManager
from monitoring.metrics import KILL_SWITCH_ACTIVE

logger = logging.getLogger(__name__)


class SniperDisabledError(RuntimeError):
    """Raised when any caller tries to start a disabled Sniper engine."""

class TradingManager:
    """Gerenciador principal que orquestra os diferentes motores de trading e backtesting."""

    def __init__(self, settings: Settings, db_manager):
        self.settings = settings
        self.db_manager = db_manager
        self.runtime_registry = RuntimeConfigRegistry(db_manager)
        self.runtime_profile = self.runtime_registry.apply_to_settings(settings)
        self.kill_restore_status = restore_persisted_kill_state(settings, db_manager, "default_account")
        KILL_SWITCH_ACTIVE.set(int(self.kill_restore_status["live_kill_switch"]))
        self.daily_state = DailyStateManager(max_wins=5, max_losses=2)
        self.http_client = AsyncProviderHTTP(
            connect_timeout=float(getattr(settings, "HTTP_CONNECT_TIMEOUT_SECONDS", 5.0)),
            read_timeout=float(getattr(settings, "HTTP_READ_TIMEOUT_SECONDS", 15.0)),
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
        self.news_processor = NewsProcessor(settings, db_manager, http_client=self.http_client)
        base_exchange_connector = ExchangeConnector(settings)
        self.market_connector = MarketConnector(settings, base_exchange_connector, http_client=self.http_client)
        self.exchange_connector = self.market_connector
        
        self.redis_cache = RedisCache(
            settings.REDIS_URL,
            required_persistent=bool(getattr(settings, "REQUIRE_PERSISTENT_REDIS", False)),
        )
        self.pullback_registry = PullbackCacheRegistry()
        self.whale_detector = WhaleDetector(settings, db_manager)
        self.execution_engine = ExecutionEngine(
            settings,
            self.market_connector,
            self.redis_cache,
            db_manager=db_manager,
            account_id="default_account",
        )

        self.order_manager = OrderManager(settings, self.market_connector, self.execution_engine)
        self.reconciler = self.execution_engine.reconciler
        self.command_manager = CoreCommandManager(settings, db_manager, self.market_connector, self.news_processor)
        self.trading_engine = RoboTraderUnified(settings, self.news_processor, self.market_connector, db_manager, redis_cache=self.redis_cache, pullback_registry=self.pullback_registry)
        self.trading_engine.order_manager = self.order_manager
        self.sniper_engine = SniperEngine(
            settings,
            self.market_connector,
            self.execution_engine,
            self.whale_detector,
            self.redis_cache,
            db_manager,
            news_processor=self.news_processor,
            pullback_registry=self.pullback_registry,
        )
        self.sniper_engine.order_manager = self.order_manager
        self.backtest_engine = BacktestEngine(settings, db_manager)
        # self.arbitrage_engine = ArbitrageEngine(settings, self.exchange_connector) # Se houver um ArbitrageEngine real

    def reload_runtime_config(self) -> Dict[str, Any]:
        self.runtime_profile = self.runtime_registry.apply_to_settings(self.settings)
        self.order_manager.set_mode(self.settings.ORDER_MANAGER_MODE)
        self.trading_engine.refresh_runtime_config()
        self.sniper_engine.refresh_runtime_config()
        return self.runtime_profile

    def runtime_status(self) -> Dict[str, Any]:
        return {
            "profile": self.runtime_profile,
            "settings": {
                "symbols": list(self.settings.SYMBOLS),
                "timeframe": self.settings.TIMEFRAME,
                "analysis_timeframes": self.settings.ANALYSIS_TIMEFRAMES,
                "multi_timeframe_enabled": self.settings.MULTI_TIMEFRAME_ENABLED,
                "sniper_timeframe": self.settings.SNIPER_TIMEFRAME,
                "autonomous_trading_enabled": self.settings.AUTONOMOUS_TRADING_ENABLED,
                "manual_trading_enabled": self.settings.MANUAL_TRADING_ENABLED,
                "live_trading_enabled": self.settings.LIVE_TRADING_ENABLED,
                "live_mode": self.settings.LIVE_MODE,
                "live_kill_switch": self.settings.LIVE_KILL_SWITCH,
                "auto_start_engines": self.settings.AUTO_START_ENGINES,
                "shadow_mode_enabled": self.settings.SHADOW_MODE_ENABLED,
                "market_adapter": self.settings.MARKET_ADAPTER,
                "forex_mode": self.settings.FOREX_MODE,
                "binance_mode": self.settings.BINANCE_MODE,
                "order_manager_mode": self.order_manager.mode,
                "order_confirmation_required": self.order_manager.confirmation_required,
                "market_type": self.market_connector.market_type,
                "daily_state": self.daily_state.status(),
            },
            "execution_gates": execution_gate_status(self.settings),
            "kill_restore": getattr(self, "kill_restore_status", {"restore_status": "not_loaded"}),
            "analysis_capabilities": {"on_demand_supported": True, "independent_continuous_observer_implemented": False},
        }

    async def trigger_kill_switch(self, reason: str = "manual", actor: str = "system") -> Dict[str, Any]:
        self.settings.LIVE_KILL_SWITCH = True
        KILL_SWITCH_ACTIVE.set(1)
        account_id = getattr(getattr(self, "reconciler", None), "account_id", "default_account")
        try:
            self.db_manager.record_kill_switch(account_id, True, reason, actor)
        except Exception:
            raise RuntimeError("kill state não persistido; bloqueio local permanece ativo") from None
        return await self.exchange_connector.trigger_kill_switch(reason)

    async def reconcile(self) -> Dict[str, Any]:
        if self.reconciler is None:
            return {"status": "unsupported", "reason": "reconciler indisponível"}
        return await self.reconciler.reconcile()

    async def sync_positions(self) -> Dict[str, Any]:
        if self.reconciler is None:
            return {"status": "unsupported", "reason": "reconciler indisponível"}
        return await self.reconciler.sync_positions()

    async def start_trading(self):
        """Inicia o motor de trading principal (RoboTraderUnified)."""
        logger.info("Iniciando o motor de trading principal...")
        await self.trading_engine.start()

    async def start_sniper(self):
        """Inicia o motor Sniper."""
        if not bool(getattr(self.settings, "SNIPER_ENABLED", False)):
            raise SniperDisabledError("SNIPER_ENABLED=false; início do Sniper bloqueado")
        logger.info("Iniciando o motor Sniper...")
        await self.sniper_engine.start()

    async def run_backtest(self, symbol: str, historical_data: Any, strategy_name: str) -> Dict[str, Any]:
        """Executa um backtest para uma estratégia específica."""
        logger.info(f"Executando backtest para {symbol} com estratégia {strategy_name}...")
        return await self.backtest_engine.run(symbol, historical_data, strategy_name)

    async def stop_engines(self) -> None:
        """Stop strategy loops while keeping shared providers available for restart."""
        logger.info("Parando motores de trading e sniper...")
        results = await asyncio.gather(
            self.trading_engine.stop(),
            self.sniper_engine.stop(),
            return_exceptions=True,
        )
        errors = [result for result in results if isinstance(result, BaseException)]
        if errors:
            raise RuntimeError(f"Falha ao parar {len(errors)} motor(es).") from errors[0]

    async def stop_all(self):
        """Stop engines and release shared resources at application shutdown."""
        cleanup_steps = (
            ("engines", self.stop_engines),
            ("news", self.news_processor.close),
            ("http", self.http_client.aclose),
            ("exchange", self.exchange_connector.close),
        )
        errors = []
        for name, cleanup in cleanup_steps:
            try:
                await cleanup()
            except Exception as exc:
                errors.append(exc)
                logger.exception("Falha ao fechar recurso de runtime: %s", name)
        if errors:
            raise RuntimeError(f"Falha ao fechar {len(errors)} recurso(s) de runtime.") from errors[0]
        logger.info("Todos os motores parados.")
