import asyncio
import json
import uuid
import pandas as pd
import numpy as np
import logging
import time
from pathlib import Path
from typing import List, Dict, Any, Optional
from monitoring.metrics import TRADING_PNL, TRADING_BALANCE, TRADING_OPEN_POSITIONS, TRADING_ORDER_COUNT, TRADING_EXECUTION_LATENCY, AI_PREDICTION_CONFIDENCE, AI_LOCAL_DECISION_LATENCY, AI_NEWS_FETCH_LATENCY, SYSTEM_ERROR_COUNT, SYSTEM_LOG_COUNT
from database import MarketType
from datetime import datetime, timedelta, timezone

from config.settings import Settings
from infra.redis_cache import RedisCache
from ai.price_transformer_model import PriceTransformerModel
from ai.price_lstm_model import PriceLSTMModel
from ai.ensemble_model import EnsembleModel
from ai.feature_pipeline import FEATURE_SCHEMA_VERSION
from ai.refined_features import build_refined_features
from core.feature_pipeline import FeaturePipeline
import torch
from risk.risk_ai import RiskAI
from execution.execution_engine import ExecutionEngine
from data.news_processor import NewsProcessor
from execution.exchange_connector import ExchangeConnector
from core.market_signals import calculate_market_signal, detect_reversal_signal
from core.event_guard import EconomicEventGuard
from core.pullback_strategy import PullbackSignalCache
from core.pullback_registry import PullbackCacheRegistry
from core.decision_snapshot import build_decision_snapshot, build_feed_hold_observation
from core.decision_trace import build_decision_trace, build_feed_blocked_trace
from core.pattern_memory import PatternMemory, build_pattern_signature
from core.position_policy import evaluate_position_exit
from core.multi_timeframe import combine_timeframe_signals, parse_timeframes
from core.news_gate import evaluate_news_gate, filter_fresh_news_articles
from core.risk_guard import evaluate_circuit_breaker, evaluate_emergency_exit
from core.microstructure import estimate_entry_costs
from execution.cost_aware_executor import CostAwareExecutor
from core.pre_market_gate import PreMarketGate
from core.data_feeds import FeedUnavailable, MultiTimeframeFeed
from core.regime_detector import MarketRegimeDetector
from core.trend_alignment import TrendAlignmentFilter
from core.model_voting import aggregate_model_votes
from execution.trading_gates import MODEL_NAMES
from learning.model_registry import ModelRegistryStore
from learning.neural_training import predict_neural_return
from core.dataset_integrity import sha256_file
from execution.live_authorization import autonomous_submission_block_reason


logger = logging.getLogger(__name__)

class RoboTraderUnified:
    """Motor de trading principal que coordena a análise e execução."""
    def __init__(self, settings: Settings, news_processor: NewsProcessor, exchange_connector: ExchangeConnector, db_manager, redis_cache: RedisCache | None = None, pullback_registry: PullbackCacheRegistry | None = None):
        self.settings = settings
        self.news_processor = news_processor
        self.feature_pipeline = FeaturePipeline(settings)
        self.is_running = False
        self.symbols = self.settings.SYMBOLS
        self.timeframe = self.settings.TIMEFRAME
        self.db_manager = db_manager
        self.account_id = "default_account" # Pode ser dinâmico em um sistema real
        account_state = self.db_manager.get_account_state(self.account_id)
        if not account_state:
            self.db_manager.create_or_update_account_state(self.account_id, 10000.0, 10000.0)
        self.account_balance = self.db_manager.get_account_state(self.account_id).balance
        TRADING_BALANCE.set(self.account_balance)
        self.exchange_connector = exchange_connector
        self.order_manager = None

        self.risk_ai = RiskAI(self.settings, self.db_manager, self.account_id)
        self.redis_cache = redis_cache or RedisCache(self.settings.REDIS_URL)
        self.pullback_registry = pullback_registry or PullbackCacheRegistry()
        self.event_guard = EconomicEventGuard(
            self.settings.ECONOMIC_EVENTS_FILE,
            self.settings.EVENT_BLOCK_BEFORE_SECONDS,
            self.settings.EVENT_BLOCK_AFTER_SECONDS,
        )
        self.pattern_memory = PatternMemory(self.db_manager, self.settings)
        self.cost_aware_executor = CostAwareExecutor(
            max_spread_bps=float(self.settings.MAX_SPREAD_BPS),
            max_slippage_bps=float(self.settings.MAX_ESTIMATED_SLIPPAGE_BPS),
            max_book_impact=float(self.settings.MAX_BOOK_IMPACT),
        )
        self.pre_market_gate = PreMarketGate(self.settings)
        self.data_feed = MultiTimeframeFeed(self.exchange_connector, self.news_processor, self.settings)
        self.regime_detector = MarketRegimeDetector(lookback=20)
        self.trend_alignment_filter = TrendAlignmentFilter(
            min_reversal_confidence=max(0.70, float(self.settings.MIN_CONFIDENCE_THRESHOLD))
        )
        
        # Inicialização de modelos com tratamento de erro
        try:
            input_dim = self.settings.TRANSFORMER_INPUT_DIM
            d_model = self.settings.TRANSFORMER_D_MODEL
            nhead = self.settings.TRANSFORMER_NHEAD
            num_encoder_layers = self.settings.TRANSFORMER_NUM_ENCODER_LAYERS
            self.transformer_model = PriceTransformerModel(input_dim, d_model, nhead, num_encoder_layers)
            
            lstm_hidden_size = self.settings.LSTM_HIDDEN_DIM
            lstm_num_layers = self.settings.LSTM_NUM_LAYERS
            lstm_output_size = self.settings.LSTM_OUTPUT_DIM
            self.lstm_model = PriceLSTMModel(input_dim, lstm_hidden_size, lstm_num_layers, lstm_output_size)
            self.neural_model_versions: Dict[str, str] = {}
            self.neural_preprocessing: Dict[str, Dict[str, Any]] = {}
            self.neural_production_eligible: Dict[str, bool] = {}
            self.neural_models_ready = self._load_neural_weights()
            self.ensemble_model = EnsembleModel(
                self.settings.ENSEMBLE_MODEL_DIR,
                registry_store=ModelRegistryStore(self.db_manager),
                require_active_registry=True,
            )
            self.execution_engine = ExecutionEngine(
                self.settings,
                self.exchange_connector,
                self.redis_cache,
                db_manager=self.db_manager,
                account_id=self.account_id,
            )
        except Exception as e:
            logger.critical(f"Falha fatal na inicialização dos modelos de IA: {e}")
            raise

    @property
    def autonomy_blocked(self) -> bool:
        """Reavalia o gate de autonomia no instante de cada nova entrada."""
        return autonomous_submission_block_reason(
            self.settings,
            getattr(self, "redis_cache", None),
        ) is not None

    def _load_neural_weights(self) -> bool:
        self.neural_model_versions = {}
        self.neural_preprocessing = {}
        self.neural_production_eligible = {}
        if not self.settings.NEURAL_MODELS_ENABLED:
            logger.info("Redes neurais desativadas por NEURAL_MODELS_ENABLED=false.")
            return False
        transformer_path = Path(self.settings.TRANSFORMER_WEIGHTS_PATH)
        lstm_path = Path(self.settings.LSTM_WEIGHTS_PATH)
        if not transformer_path.exists() or not lstm_path.exists():
            logger.warning("Pesos Transformer/LSTM ausentes; redes neurais permanecerão desativadas.")
            return False
        try:
            registry = ModelRegistryStore(self.db_manager)
            verified = {}
            for name, path, expected_seq_len in (
                ("transformer", transformer_path, int(self.settings.TRANSFORMER_SEQ_LEN)),
                ("lstm", lstm_path, int(self.settings.LSTM_SEQ_LEN)),
            ):
                manifest_path = Path(f"{path}.metadata.json")
                if not manifest_path.is_file():
                    raise ValueError(f"manifesto ausente: {manifest_path}")
                metadata = json.loads(manifest_path.read_text(encoding="utf-8"))
                artifact_hash = sha256_file(path)
                trained_at = metadata.get("trained_at")
                if not self.risk_ai._parse_utc(trained_at):
                    raise ValueError(f"trained_at ausente/inválido em {manifest_path}")
                required = (
                    metadata.get("model_name") == name
                    and bool(metadata.get("model_version"))
                    and len(str(metadata.get("dataset_sha256") or "")) == 64
                    and metadata.get("artifact_sha256") == artifact_hash
                    and metadata.get("feature_schema_version") == FEATURE_SCHEMA_VERSION
                    and int(metadata.get("input_dim", -1)) == int(self.settings.TRANSFORMER_INPUT_DIM)
                    and int(metadata.get("sequence_length", -1)) == expected_seq_len
                    and metadata.get("output_contract") == "future_return_v1"
                    and metadata.get("oos_validation_passed") is True
                    and isinstance(metadata.get("validation_metrics"), dict)
                )
                if not required:
                    raise ValueError(f"manifesto incompatível/incompleto: {manifest_path}")
                if metadata.get("production_eligible") is True:
                    provenance = metadata.get("dataset_provenance") or {}
                    if (
                        provenance.get("real_market_certified") is not True
                        or len(str(metadata.get("dataset_manifest_sha256") or "")) != 64
                        or not str(metadata.get("scaler_version") or "").startswith("scaler-")
                        or len(str(metadata.get("scaler_sha256") or "")) != 64
                    ):
                        raise ValueError(
                            f"artefato {name} marcado para produção sem proveniência/scaler versionado"
                        )
                if not registry.verify_active_artifact(name, str(metadata["model_version"]), artifact_hash):
                    raise ValueError(f"artefato {name} não está ativo com o hash atual no registry")
                feature_mean = metadata.get("feature_mean")
                feature_std = metadata.get("feature_std")
                target_mean = metadata.get("target_mean", 0.0)
                target_scale = metadata.get("target_scale", 1.0)
                if (
                    not isinstance(feature_mean, list)
                    or not isinstance(feature_std, list)
                    or len(feature_mean) != int(self.settings.TRANSFORMER_INPUT_DIM)
                    or len(feature_std) != len(feature_mean)
                    or not all(np.isfinite(float(v)) for v in feature_mean + feature_std)
                    or any(float(v) <= 0.0 for v in feature_std)
                    or not np.isfinite([float(target_mean), float(target_scale)]).all()
                    or float(target_scale) <= 0.0
                ):
                    raise ValueError(f"scaler ausente/inválido no manifesto {name}")
                verified[name] = {
                    **metadata,
                    "_feature_mean": np.asarray(feature_mean, dtype=np.float32),
                    "_feature_std": np.asarray(feature_std, dtype=np.float32),
                    "_target_mean": float(target_mean),
                    "_target_scale": float(target_scale),
                }

            self.transformer_model.load_state_dict(torch.load(transformer_path, map_location="cpu", weights_only=True))
            self.lstm_model.load_state_dict(torch.load(lstm_path, map_location="cpu", weights_only=True))
            self.neural_model_versions = {name: str(meta["model_version"]) for name, meta in verified.items()}
            self.neural_production_eligible = {
                name: meta.get("production_eligible") is True for name, meta in verified.items()
            }
            self.neural_preprocessing = {
                name: {
                    "feature_mean": meta["_feature_mean"],
                    "feature_std": meta["_feature_std"],
                    "target_mean": meta["_target_mean"],
                    "target_scale": meta["_target_scale"],
                }
                for name, meta in verified.items()
            }
            logger.info("Redes neurais carregadas com manifestos ativos verificados: %s", self.neural_model_versions)
            return True
        except Exception as exc:
            self.neural_model_versions = {}
            self.neural_production_eligible = {}
            logger.error("Pesos neurais rejeitados: %s", exc)
            return False

    def _model_approval_report(self) -> Dict[str, Any]:
        """Aprovação explícita usada pelo gate G4 do OrderManager.

        Um artefato sintético, um modelo apenas carregado ou um Ensemble sem
        versão ativa nunca é promovido implicitamente para produção.
        """
        versions = dict(self.neural_model_versions)
        ensemble_version = str(getattr(self.ensemble_model, "metadata", {}).get("model_version") or "")
        if ensemble_version:
            versions["ensemble"] = ensemble_version
        eligibility = {
            "transformer": bool(self.neural_production_eligible.get("transformer")),
            "lstm": bool(self.neural_production_eligible.get("lstm")),
            "ensemble": bool(getattr(self.ensemble_model, "metadata", {}).get("production_eligible") is True),
        }
        complete_versions = set(versions) == MODEL_NAMES and all(str(value or "") for value in versions.values())
        approved = bool(self.neural_models_ready and self.ensemble_model.is_trained and complete_versions and all(eligibility.values()))
        reasons = []
        if not self.neural_models_ready:
            reasons.append("Transformer/LSTM não carregados com manifesto ativo")
        if not self.ensemble_model.is_trained:
            reasons.append("Ensemble sem artefato treinado/ativo")
        if not complete_versions:
            reasons.append("versões dos três modelos incompletas")
        if not all(eligibility.values()):
            reasons.append("um ou mais modelos não são production_eligible")
        return {
            "approved": approved,
            "model_versions": versions,
            "production_eligible": eligibility,
            "reasons": reasons,
        }

    @staticmethod
    def _price_change_to_signal(value: float) -> tuple[str, float]:
        if value > 0.001:
            return "buy", min(1.0, abs(value) * 100)
        if value < -0.001:
            return "sell", min(1.0, abs(value) * 100)
        return "hold", 0.0

    def refresh_runtime_config(self) -> None:
        self.symbols = self.settings.SYMBOLS
        self.timeframe = self.settings.TIMEFRAME
        logger.info("Configuração do motor principal atualizada: símbolos=%s timeframe=%s", self.symbols, self.timeframe)

    async def reconcile_runtime_positions(self) -> int:
        restored = 0
        ledger_positions = self.db_manager.get_open_position_ledger(self.account_id)
        for position in ledger_positions:
            key = f"position_{position.symbol}"
            if await self.redis_cache.get_state(key) is None:
                await self.redis_cache.set_state(key, {
                    "symbol": position.symbol,
                    "action": position.action,
                    "quantity": position.quantity,
                    "entry_price": position.average_entry_price,
                    "stop_loss": position.stop_loss,
                    "take_profit": position.take_profit,
                    "breakeven_trigger": position.breakeven_trigger,
                    "status": "open",
                    "order_id": position.last_order_id,
                })
                restored += 1
        for position in self.db_manager.get_open_runtime_positions(self.account_id):
            key = f"position_{position.symbol}"
            if await self.redis_cache.get_state(key) is None:
                await self.redis_cache.set_state(key, {
                    "symbol": position.symbol,
                    "action": position.action,
                    "quantity": position.quantity,
                    "entry_price": position.entry_price,
                    "stop_loss": position.stop_loss,
                    "take_profit": position.take_profit,
                    "breakeven_trigger": position.breakeven_trigger,
                    "status": "open",
                    "order_id": position.order_id,
                })
                restored += 1
        if restored:
            logger.warning("%s posição(ões) restaurada(s) do estado persistente.", restored)
        return restored

    def _record_feed_hold(self, symbol: str, exc: Exception) -> None:
        """Persiste HOLD quando o feed é inválido/obsoleto; não cria candle falso."""
        if not bool(getattr(self.settings, "SHADOW_MODE_ENABLED", True)):
            return
        try:
            observed_at = datetime.now(timezone.utc)
            observation = build_feed_hold_observation(
                symbol=symbol,
                reason=f"{type(exc).__name__}: {exc}",
                timeframe=str(self.timeframe),
                observed_at=observed_at,
            )
            trace = None
            if bool(getattr(self.settings, "REFINED_DECISION_PERSISTENCE_ENABLED", True)):
                trace = build_feed_blocked_trace(symbol, str(self.timeframe), observation["metadata_json"]["feed_reason"], observed_at)
                observation["metadata_json"]["refined_decision"] = trace
            self.db_manager.create_ai_observation(observation)
            self.db_manager.create_decision_snapshot(build_decision_snapshot(
                snapshot_id=str(trace["snapshot_id"]) if trace else None,
                symbol=symbol,
                timeframe=self.timeframe,
                mode="shadow",
                action="hold",
                candidate_action="hold",
                confidence=0.0,
                gate_status="blocked",
                before_context={
                    "feed_gate": "blocked",
                    "feed_reason": observation["metadata_json"]["feed_reason"],
                    "data_valid": False,
                    "data_fresh": False,
                    **({"refined_decision": trace} if trace else {}),
                },
                observed_at=observation["observed_at"],
            ))
        except Exception as record_error:
            logger.error("[%s] Falha ao persistir HOLD de feed: %s", symbol, record_error)

    async def start(self):
        """Inicia o motor de trading com resiliência a falhas de rede/API."""
        self.is_running = True
        await self.reconcile_runtime_positions()
        logger.info("Motor de Trading ZIA iniciado.")
        
        decision_lease = None
        while self.is_running:
            try:
                for symbol in self.symbols:
                    # 1. Busca de dados com tratamento de erro específico por símbolo
                    try:
                        snapshot = await self.data_feed.fetch_snapshot(
                            symbol,
                            primary_timeframe=self.timeframe,
                            timeframes=self.settings.ANALYSIS_TIMEFRAMES,
                            limit=max(250, int(self.settings.PULLBACK_EMA_PERIOD) + 30),
                        )
                        historical_data = snapshot.primary_history
                        current_market_data = snapshot.market
                        order_book = snapshot.order_book
                        current_price = current_market_data.get("last") if current_market_data else None
                    except FeedUnavailable as exc:
                        logger.error("Dados obrigatórios indisponíveis para %s: %s", symbol, exc)
                        self._record_feed_hold(symbol, exc)
                        continue
                    except Exception as exc:
                        logger.error("Erro de conexão/API para %s: %s", symbol, exc)
                        self._record_feed_hold(symbol, exc)
                        continue

                    if current_price is None:
                        logger.warning(f"[{symbol}] Preço indisponível. Pulando ciclo.")
                        SYSTEM_LOG_COUNT.labels(level='WARNING').inc()
                        continue

                    lock_key = f"zia:decision-lock:{self.account_id}:{symbol}:{self.timeframe}"
                    decision_lease = await self.redis_cache.acquire_lock(
                        lock_key,
                        ttl_seconds=int(getattr(self.settings, "DECISION_LOCK_TTL_SECONDS", 30)),
                        renew_seconds=int(getattr(self.settings, "DECISION_LOCK_RENEW_SECONDS", 10)),
                    )
                    if decision_lease is None:
                        logger.warning("[%s] Concorrência evitada: lock de decisão não adquirido.", symbol)
                        self.db_manager.create_system_log("INFO", f"Concorrência evitada para {symbol}", "RoboTraderUnified", self.account_id)
                        continue

                    current_order_flow = {
                        "symbol": symbol,
                        "total_volume": current_market_data.get("volume", 0),
                        "buys": order_book.get("bids", []),
                        "sells": order_book.get("asks", []),
                        "last_update_id": order_book.get("last_update_id"),
                        "flow_analysis": snapshot.order_flow,
                    }
                    
                    # 2. Pipeline de IA com features causais compartilhadas
                    model_compute_started = time.perf_counter()
                    input_dim = self.settings.TRANSFORMER_INPUT_DIM
                    model_features = pd.DataFrame()
                    try:
                        model_features = self.feature_pipeline.build_features(historical_data).dropna()
                    except (TypeError, ValueError) as exc:
                        logger.warning("[%s] Features de modelo indisponíveis: %s", symbol, exc)
                    refined_features = None
                    refined_feature_error = ""
                    if bool(getattr(self.settings, "REFINED_DECISION_PERSISTENCE_ENABLED", True)):
                        try:
                            refined_features = build_refined_features(historical_data)
                        except (TypeError, ValueError, OverflowError) as exc:
                            refined_feature_error = str(exc)
                            logger.warning("[%s] Contexto refinado indisponível; decisão não autorizada: %s", symbol, exc)

                    prediction_action = "hold"
                    confidence = 0.0
                    prediction_action_lstm = "hold"
                    confidence_lstm = 0.0
                    predictions = []
                    model_states = {
                        "transformer": "disabled" if not self.neural_models_ready else "insufficient_features",
                        "lstm": "disabled" if not self.neural_models_ready else "insufficient_features",
                        "ensemble": self.ensemble_model.load_status,
                    }
                    if self.neural_models_ready and len(model_features) >= self.settings.TRANSFORMER_SEQ_LEN:
                        sequence = model_features.tail(self.settings.TRANSFORMER_SEQ_LEN).to_numpy(dtype=np.float32)
                        if sequence.shape[1] != input_dim:
                            logger.error("[%s] Schema neural incompatível: %s != %s", symbol, sequence.shape[1], input_dim)
                            for name in ("transformer", "lstm"):
                                model_states[name] = "invalid_schema"
                                predictions.append({"model": name, "status": "invalid_schema"})
                        else:
                            try:
                                transformer_scaler = self.neural_preprocessing.get("transformer") or {}
                                lstm_scaler = self.neural_preprocessing.get("lstm") or {}
                                predicted_price_change = predict_neural_return(
                                    self.transformer_model, "transformer", sequence, transformer_scaler
                                )
                                predicted_price_change_lstm = predict_neural_return(
                                    self.lstm_model, "lstm", sequence, lstm_scaler
                                )
                                if not np.isfinite([predicted_price_change, predicted_price_change_lstm]).all():
                                    raise ValueError("predição neural não finita")
                                prediction_action, confidence = self._price_change_to_signal(predicted_price_change)
                                prediction_action_lstm, confidence_lstm = self._price_change_to_signal(predicted_price_change_lstm)
                                predictions.extend([
                                    {"model": "transformer", "action": prediction_action, "confidence": confidence, "version": self.neural_model_versions["transformer"]},
                                    {"model": "lstm", "action": prediction_action_lstm, "confidence": confidence_lstm, "version": self.neural_model_versions["lstm"]},
                                ])
                                model_states["transformer"] = "ready"
                                model_states["lstm"] = "ready"
                            except Exception as exc:
                                logger.error("[%s] Inferência neural falhou; voto bloqueado: %s", symbol, exc)
                                for name in ("transformer", "lstm"):
                                    model_states[name] = "invalid_output"
                                    predictions.append({"model": name, "status": "invalid_output"})

                    ensemble_action, ensemble_confidence = "hold", 0.0
                    if self.ensemble_model.is_trained and not model_features.empty:
                        try:
                            ensemble_action, ensemble_confidence = self.ensemble_model.predict(model_features.tail(1))
                            predictions.append({
                                "model": "ensemble",
                                "action": ensemble_action,
                                "confidence": ensemble_confidence,
                                "version": str(self.ensemble_model.metadata.get("model_version") or ""),
                            })
                            model_states["ensemble"] = "ready"
                        except Exception as exc:
                            logger.warning("Erro ao prever com Ensemble: %s", exc)
                            predictions.append({"model": "ensemble", "status": "invalid_output"})
                            model_states["ensemble"] = "invalid_output"

                    model_vote_report = aggregate_model_votes(
                        predictions,
                        self.settings.ENSEMBLE_WEIGHTS,
                        # B5: ausência de qualquer artefato aprovado (incluindo o
                        # Ensemble) é condição obrigatória de HOLD; pesos ausentes
                        # não podem ser neutralizados nem redistribuídos.
                        minimum_available_weight=1.0,
                        minimum_action_confidence=float(self.settings.MIN_CONFIDENCE_THRESHOLD),
                    )
                    model_vote_report["model_states"] = model_states
                    approval = self._model_approval_report()
                    model_vote_report["approval"] = approval
                    model_vote_report["approved"] = approval["approved"]
                    model_vote_report["model_versions"] = approval["model_versions"]
                    if self.ensemble_model.is_trained and self.ensemble_model._drift_hold_active():
                        model_vote_report.update({
                            "action": "hold",
                            "confidence": 0.0,
                            "status": "model_drift_hold",
                            "reason": "HOLD persistente de drift requer revisão manual",
                        })
                    final_action = model_vote_report["action"]
                    final_confidence = model_vote_report["confidence"]
                    if final_action == "hold" and model_vote_report.get("status") != "ready":
                        logger.warning("[%s] Voto ML em HOLD: %s", symbol, model_vote_report)
                    model_compute_latency_ms = (time.perf_counter() - model_compute_started) * 1000.0

                    # 3. Contexto de Mercado e gate de confluência
                    news_started = time.perf_counter()
                    processed_news = snapshot.news
                    news_observed_at = datetime.now(timezone.utc)
                    fresh_news = filter_fresh_news_articles(
                        processed_news, self.settings, now=news_observed_at
                    )[0]
                    trends = snapshot.trends
                    regime_info = self.regime_detector.detect(historical_data)
                    logger.info("[%s] Regime de Mercado: %s (Mult: %.2f)", symbol, regime_info["regime"], regime_info["action_multiplier"])
                    
                    avg_sentiment = self.news_processor.aggregate_sentiment(fresh_news)
                    trend_score = self.news_processor.aggregate_trend_score(trends) if hasattr(self.news_processor, "aggregate_trend_score") else 0.0
                    news_provider_health = self.news_processor.health() if hasattr(self.news_processor, "health") else {}
                    news_gate = evaluate_news_gate(
                        processed_news, news_provider_health, self.settings, now=news_observed_at
                    )
                    news_latency_ms = (time.perf_counter() - news_started) * 1000.0
                    AI_NEWS_FETCH_LATENCY.observe(news_latency_ms / 1000.0)
                    signal_compute_started = time.perf_counter()

                    pullback_signal_cached = None
                    if self.settings.PULLBACK_STRATEGY_ENABLED:
                        pullback_signal_cached = self.pullback_registry.latest_signal(
                            symbol,
                            self.timeframe,
                            historical_data,
                            ema_period=int(self.settings.PULLBACK_EMA_PERIOD),
                            rsi_period=int(self.settings.PULLBACK_RSI_PERIOD),
                            atr_period=int(self.settings.PULLBACK_ATR_PERIOD),
                            volume_period=int(self.settings.PULLBACK_VOLUME_PERIOD),
                            touch_tolerance=float(self.settings.PULLBACK_TOUCH_TOLERANCE),
                            exhaustion_volume_ratio=float(self.settings.PULLBACK_EXHAUSTION_VOLUME_RATIO),
                            trigger_volume_ratio=float(self.settings.PULLBACK_TRIGGER_VOLUME_RATIO),
                            stop_atr_multiple=float(self.settings.PULLBACK_STOP_ATR_MULTIPLE),
                            target_atr_multiple=float(self.settings.PULLBACK_TARGET_ATR_MULTIPLE),
                            breakeven_atr_trigger=float(self.settings.PULLBACK_BREAKEVEN_ATR_TRIGGER),
                        )
                    market_signal = calculate_market_signal(
                        historical_data,
                        news_sentiment=avg_sentiment,
                        trend_score=trend_score,
                        min_confidence=float(self.settings.MIN_CONFIDENCE_THRESHOLD),
                        max_volatility=float(self.settings.BACKTEST_MAX_VOLATILITY),
                        pullback_kwargs={
                            "ema_period": int(self.settings.PULLBACK_EMA_PERIOD),
                            "rsi_period": int(self.settings.PULLBACK_RSI_PERIOD),
                            "atr_period": int(self.settings.PULLBACK_ATR_PERIOD),
                            "volume_period": int(self.settings.PULLBACK_VOLUME_PERIOD),
                            "touch_tolerance": float(self.settings.PULLBACK_TOUCH_TOLERANCE),
                            "exhaustion_volume_ratio": float(self.settings.PULLBACK_EXHAUSTION_VOLUME_RATIO),
                            "trigger_volume_ratio": float(self.settings.PULLBACK_TRIGGER_VOLUME_RATIO),
                            "stop_atr_multiple": float(self.settings.PULLBACK_STOP_ATR_MULTIPLE),
                            "target_atr_multiple": float(self.settings.PULLBACK_TARGET_ATR_MULTIPLE),
                            "breakeven_atr_trigger": float(self.settings.PULLBACK_BREAKEVEN_ATR_TRIGGER),
                        },
                        precomputed_pullback=pullback_signal_cached,
                        order_flow=current_order_flow,
                        flow_ratio_threshold=float(self.settings.ORDER_FLOW_RATIO_THRESHOLD),
                        require_flow_confirmation=bool(self.settings.ORDER_FLOW_CONFIRMATION_REQUIRED),
                    )
                    timeframe_signals = {self.timeframe: market_signal}
                    if self.settings.MULTI_TIMEFRAME_ENABLED:
                        for timeframe in parse_timeframes(self.settings.ANALYSIS_TIMEFRAMES, self.timeframe):
                            if timeframe == self.timeframe:
                                continue
                            timeframe_data = snapshot.historical.get(timeframe)
                            if timeframe_data is None:
                                logger.warning("[%s] Histórico secundário indisponível para %s", symbol, timeframe)
                                continue
                            timeframe_signals[timeframe] = calculate_market_signal(
                                timeframe_data,
                                news_sentiment=avg_sentiment,
                                trend_score=trend_score,
                                min_confidence=float(self.settings.MIN_CONFIDENCE_THRESHOLD),
                                max_volatility=float(self.settings.BACKTEST_MAX_VOLATILITY),
                            )
                    multi_timeframe = combine_timeframe_signals(
                        timeframe_signals,
                        self.timeframe,
                        int(self.settings.MULTI_TIMEFRAME_MIN_CONFIRMATIONS),
                    )
                    multi_timeframe_ok = not self.settings.MULTI_TIMEFRAME_ENABLED or multi_timeframe["confirmed"]
                    pre_market = self.pre_market_gate.evaluate(
                        historical_data,
                        {"articles": fresh_news, "provider_health": news_provider_health},
                        market_open=True,
                    )
                    reversal_signal = detect_reversal_signal(
                        historical_data,
                        news_sentiment=avg_sentiment,
                        trend_score=trend_score,
                        min_confidence=float(self.settings.MIN_CONFIDENCE_THRESHOLD),
                        max_volatility=float(self.settings.BACKTEST_MAX_VOLATILITY),
                    )
                    model_action = final_action
                    model_confidence = final_confidence
                    pattern_signature = build_pattern_signature(historical_data, market_signal, avg_sentiment, trend_score)
                    pattern_match = self.pattern_memory.find_match(symbol, pattern_signature)
                    pattern_ok = not self.pattern_memory.enabled or pattern_match.matched
                    pullback_action = market_signal.pullback.get("action", "hold")
                    pullback_ok = not self.settings.PULLBACK_STRATEGY_ENABLED or pullback_action == model_action
                    event_status = self.event_guard.blocked(datetime.now(timezone.utc), symbol)
                    event_ok = not event_status.get("blocked", False)
                    if market_signal.action in {"buy", "sell"} and market_signal.action == model_action and pullback_ok and pattern_ok and event_ok and multi_timeframe_ok and news_gate["entry_allowed"] and pre_market["allowed"]:
                        final_action = model_action
                        final_confidence = min(1.0, (model_confidence + market_signal.confidence) / 2.0)
                    else:
                        final_action = "hold"
                        final_confidence = min(model_confidence, market_signal.confidence)
                    final_prediction = {"prediction": final_action, "confidence": final_confidence}
                    signal_compute_latency_ms = (time.perf_counter() - signal_compute_started) * 1000.0
                    local_decision_latency_ms = model_compute_latency_ms + signal_compute_latency_ms
                    AI_LOCAL_DECISION_LATENCY.observe(local_decision_latency_ms / 1000.0)
                    AI_PREDICTION_CONFIDENCE.set(final_confidence)
                    logger.info(
                        "[%s] Sinal=%s candidato=%s confiança=%.2f regime=%s motivos=%s",
                        symbol,
                        market_signal.action,
                        market_signal.candidate_action,
                        market_signal.confidence,
                        market_signal.regime,
                        "; ".join(market_signal.reasons),
                    )
                    analysis = {**final_prediction, "model_vote": model_vote_report}

                    volume_analysis = self.risk_ai.analyze_volume_flow(historical_data)
                    try:
                        exchange_balances = await self.exchange_connector.get_account_balance()
                    except Exception as exc:
                        logger.warning("[%s] Saldo privado indisponível para sizing: %s", symbol, exc)
                        exchange_balances = {}
                    balance_data_available = isinstance(exchange_balances, dict) and bool(exchange_balances)
                    account_state = self.db_manager.get_account_state(self.account_id)
                    local_balance = account_state.balance if account_state else 0.0
                    exchange_balance = self.risk_ai.quote_equivalent_balance(exchange_balances, symbol, current_price) if balance_data_available else 0.0
                    account_balance = exchange_balance or (local_balance if not self.settings.AUTONOMOUS_TRADING_ENABLED else 0.0)
                    daily_pnl_obj = self.db_manager.get_daily_pnl(self.account_id, datetime.now(timezone.utc).replace(tzinfo=None))
                    daily_pnl = float(daily_pnl_obj.pnl) if daily_pnl_obj else 0.0
                    circuit_breaker = evaluate_circuit_breaker(
                        account_balance,
                        float(account_state.initial_capital if account_state else 0.0),
                        daily_pnl,
                        self.settings,
                    )
                    estimated_action = analysis["prediction"] if analysis["prediction"] in {"buy", "sell"} else "buy"
                    estimated_quantity = (
                        account_balance * float(self.settings.MAX_RISK_PER_TRADE)
                        / max(current_price * float(self.settings.STOP_LOSS_PCT), 1e-12)
                    )
                    estimated_stop = current_price * (1.0 - float(self.settings.STOP_LOSS_PCT)) if estimated_action == "buy" else current_price * (1.0 + float(self.settings.STOP_LOSS_PCT))
                    estimated_target = current_price * (1.0 + float(self.settings.TAKE_PROFIT_PCT)) if estimated_action == "buy" else current_price * (1.0 - float(self.settings.TAKE_PROFIT_PCT))
                    microstructure = estimate_entry_costs(
                        current_market_data,
                        current_order_flow,
                        estimated_action,
                        estimated_quantity,
                        current_price,
                        estimated_stop,
                        estimated_target,
                        self.settings,
                    )
                    cost_estimate = self.cost_aware_executor.estimate(
                        current_market_data | current_order_flow,
                        estimated_action,
                        estimated_quantity,
                    )
                    if self.settings.COST_AWARE_EXECUTION_ENABLED and not cost_estimate["allowed"]:
                        microstructure["allowed"] = False
                        microstructure["reasons"].append(cost_estimate["reason"])
                    microstructure["cost_aware"] = cost_estimate
                    trend_alignment = self.trend_alignment_filter.evaluate(
                        candidate_action=analysis["prediction"],
                        regime_info=regime_info,
                        reversal_signal=reversal_signal,
                        order_flow=snapshot.order_flow,
                        microstructure_allowed=bool(microstructure.get("allowed")),
                        risk_allowed=not bool(circuit_breaker.get("tripped", True)),
                    )
                    if analysis["prediction"] in {"buy", "sell"} and not trend_alignment["passed"]:
                        final_action = "hold"
                        final_confidence = 0.0
                        final_prediction = {"prediction": "hold", "confidence": 0.0}
                        analysis = {**analysis, **final_prediction}
                        AI_PREDICTION_CONFIDENCE.set(0.0)
                        logger.warning(
                            "[%s] Entrada bloqueada pelo TrendAlignmentFilter: %s",
                            symbol,
                            "; ".join(trend_alignment["reasons"]),
                        )
                    live_position = await self.redis_cache.get_state(f"position_{symbol}")
                    exit_decision = evaluate_position_exit(
                        live_position,
                        current_price,
                        high=current_market_data.get("high", current_price),
                        low=current_market_data.get("low", current_price),
                        market_signal=market_signal,
                        reversal_signal=reversal_signal,
                    )
                    emergency_exit = evaluate_emergency_exit(event_status, news_gate, market_signal, self.settings)
                    if live_position and emergency_exit["should_exit"]:
                        exit_decision = {
                            "should_exit": True,
                            "reason": emergency_exit["reason"],
                            "exit_action": "sell" if live_position.get("action") == "buy" else "buy",
                            "price": current_price,
                        }
                    market_context = {
                        "historical_data": historical_data,
                        "current_order_flow": current_order_flow,
                        "exchange_balances": exchange_balances,
                        "balance_data_available": balance_data_available,
                        "news_sentiment": avg_sentiment,
                        "trend_score": trend_score,
                        "news_count": len(fresh_news),
                        "news_received_count": len(processed_news),
                        "market_signal": market_signal.to_dict(),
                        "reversal_signal": reversal_signal,
                        "pullback_signal": market_signal.pullback,
                        "event_guard": event_status,
                        "news_gate": news_gate,
                        "multi_timeframe": multi_timeframe,
                        "microstructure": microstructure,
                        "trend_alignment": trend_alignment,
                        "volume_analysis": volume_analysis,
                        "pre_market_gate": pre_market,
                        "order_flow": snapshot.order_flow,
                        "model_vote": model_vote_report,
                    }
                    shadow_order_data = {
                        "symbol": symbol,
                        "action": analysis["prediction"],
                        "confidence": analysis["confidence"],
                        "price": current_price,
                    }
                    shadow_risk = {"valid": False, "reason": "sinal HOLD"}
                    if analysis["prediction"] in {"buy", "sell"}:
                        shadow_risk = self.risk_ai.validate_order(shadow_order_data, account_balance, market_context)
                    feature_snapshot = {}
                    if not model_features.empty:
                        feature_snapshot = {key: float(value) for key, value in model_features.tail(1).iloc[0].to_dict().items() if np.isfinite(float(value))}
                    refined_decision = None
                    snapshot_id = f"snap_{uuid.uuid4().hex}"
                    if bool(getattr(self.settings, "REFINED_DECISION_PERSISTENCE_ENABLED", True)):
                        quality = (getattr(snapshot, "data_quality", {}) or {}).get(self.timeframe, {})
                        gate_values = {
                            "data_quality": bool(quality.get("valid") is True and not refined_feature_error and refined_features is not None and refined_features.model_ready),
                            "model_vote": bool(model_vote_report.get("status") == "ready" and model_vote_report.get("action") == model_action),
                            "model_approval": approval["approved"],
                            "strategy_signal": market_signal.status == "good" and market_signal.action == model_action,
                            "pullback": pullback_ok,
                            "pattern_memory": pattern_ok,
                            "event_guard": event_ok,
                            "multi_timeframe": multi_timeframe_ok,
                            "news": bool(news_gate.get("entry_allowed")),
                            "pre_market": bool(pre_market.get("allowed")),
                            "risk": shadow_risk.get("valid") is True,
                            "trend_alignment": trend_alignment.get("passed") is True,
                            "microstructure": microstructure.get("allowed") is True,
                            "circuit_breaker": not circuit_breaker.get("tripped", True),
                        }
                        # Blocking gate reasons are recorded, not converted to True.
                        gate_reasons = {
                            "data_quality": refined_feature_error or quality.get("reason", "qualidade de feed não aprovada"),
                            "model_vote": model_vote_report.get("reason", "votos incompletos/desacordo"),
                            "model_approval": "; ".join(approval.get("reasons", [])),
                            "strategy_signal": "; ".join(market_signal.reasons),
                            "pullback": f"pullback={pullback_action}",
                            "pattern_memory": pattern_match.reason if hasattr(pattern_match, "reason") else "padrão de mercado não confirmado",
                            "event_guard": event_status.get("reason", "evento econômico bloqueante"),
                            "multi_timeframe": "; ".join(multi_timeframe.get("reasons", [])),
                            "news": news_gate.get("reason", "gate de notícias fechado"),
                            "pre_market": pre_market.get("reason", "gate pré-mercado fechado"),
                            "risk": shadow_risk.get("reason", "risco não validado"),
                            "trend_alignment": "; ".join(trend_alignment.get("reasons", [])),
                            "microstructure": "; ".join(microstructure.get("reasons", [])),
                            "circuit_breaker": circuit_breaker.get("reason", "circuit breaker não aprovado"),
                        }
                        gates = {name: {"passed": passed, "reason": str(gate_reasons.get(name) or ("aprovado" if passed else "gate não aprovado"))} for name, passed in gate_values.items()}
                        trace_action = model_action if model_action in {"buy", "sell"} else market_signal.candidate_action if market_signal.candidate_action in {"buy", "sell"} else "hold"
                        refined_decision = build_decision_trace(
                            symbol=symbol, timeframe=self.timeframe, mode="shadow", action=trace_action,
                            candidate_action=market_signal.candidate_action, confidence=final_confidence,
                            market_regime=regime_info.get("regime"), historical_data=historical_data,
                            refined_features=refined_features, market_signal=market_signal,
                            regime_info=regime_info, model_outputs=model_vote_report,
                            strategy_evidence={"price": current_price, "pullback_signal": market_signal.pullback,
                                               "reversal_signal": reversal_signal, "pattern_match": pattern_match.to_dict(),
                                               "multi_timeframe": multi_timeframe, "volume_analysis": volume_analysis,
                                               "trend_alignment": trend_alignment, "pre_market": pre_market,
                                               "components": market_signal.indicators.get("components", {})},
                            risk_assessment=shadow_risk, gates=gates,
                            justification=list(market_signal.reasons) + trend_alignment.get("reasons", []),
                            data_quality=quality, snapshot_id=snapshot_id,
                        )
                    if self.settings.SHADOW_MODE_ENABLED:
                        self.db_manager.create_ai_observation({
                            "symbol": symbol,
                            "mode": "shadow",
                            "action": analysis["prediction"],
                            "candidate_action": market_signal.candidate_action,
                            "confidence": analysis["confidence"],
                            "model_action": model_action,
                            "model_confidence": model_confidence,
                            "market_signal_action": market_signal.action,
                            "market_signal_confidence": market_signal.confidence,
                            "price": current_price,
                            "news_sentiment": avg_sentiment,
                            "trend_score": trend_score,
                            "event_blocked": bool(event_status.get("blocked", False)),
                            "risk_valid": bool(shadow_risk.get("valid", False)),
                            "decision_latency_ms": local_decision_latency_ms,
                            "news_latency_ms": news_latency_ms,
                            "metadata_json": {
                                "model_compute_latency_ms": model_compute_latency_ms,
                                "signal_compute_latency_ms": signal_compute_latency_ms,
                                "news_count": len(processed_news),
                                "news_provider_health": self.news_processor.health(),
                                "regime": market_signal.regime,
                                "reversal_signal": reversal_signal,
                                "pullback_signal": market_signal.pullback,
                                "event_guard": event_status,
                                "news_gate": news_gate,
                                "multi_timeframe": multi_timeframe,
                                "trend_alignment": trend_alignment,
                                "circuit_breaker": circuit_breaker,
                                "microstructure": microstructure,
                                "emergency_exit": emergency_exit,
                                "pattern_signature": pattern_signature,
                                "pattern_match": pattern_match.to_dict(),
                                "live_position": live_position or {},
                                "exit_decision": exit_decision,
                                "volume_analysis": volume_analysis,
                                "pre_market_gate": pre_market,
                                "order_flow": snapshot.order_flow,
                                "features": feature_snapshot,
                                "model_vote": model_vote_report,
                                "risk_reason": shadow_risk.get("reason", ""),
                                **({"refined_decision": refined_decision} if refined_decision else {}),
                            },
                        })
                        snapshot_context = {
                            "price": current_price,
                            "news_sentiment": avg_sentiment,
                            "trend_score": trend_score,
                            "news_count": len(processed_news),
                            "news_provider_health": self.news_processor.health(),
                            "market_signal": market_signal.to_dict(),
                            "model_vote": model_vote_report,
                            "reversal_signal": reversal_signal,
                            "pullback_signal": market_signal.pullback,
                            "event_guard": event_status,
                            "news_gate": news_gate,
                            "multi_timeframe": multi_timeframe,
                            "trend_alignment": trend_alignment,
                            "circuit_breaker": circuit_breaker,
                            "microstructure": microstructure,
                            "emergency_exit": emergency_exit,
                            "pattern_match": pattern_match.to_dict(),
                            "order_flow": snapshot.order_flow,
                            "risk_valid": bool(shadow_risk.get("valid", False)),
                            "risk_reason": shadow_risk.get("reason", ""),
                            **({"refined_decision": refined_decision} if refined_decision else {}),
                        }
                        self.db_manager.create_decision_snapshot(build_decision_snapshot(
                            snapshot_id=snapshot_id,
                            symbol=symbol,
                            timeframe=self.timeframe,
                            mode="shadow",
                            action=analysis["prediction"],
                            candidate_action=market_signal.candidate_action,
                            confidence=analysis["confidence"],
                            gate_status="allowed" if shadow_risk.get("valid") else "blocked",
                            before_context=snapshot_context,
                            feature_context=feature_snapshot,
                            dataset_sha256=refined_decision["data_provenance"]["dataset_sha256"] if refined_decision else None,
                        ))
                    elif refined_decision:
                        # Persist evidence independently of observation logging.
                        self.db_manager.create_decision_snapshot(build_decision_snapshot(
                            snapshot_id=snapshot_id,
                            symbol=symbol,
                            timeframe=self.timeframe,
                            mode="shadow",
                            action=analysis["prediction"],
                            candidate_action=market_signal.candidate_action,
                            confidence=analysis["confidence"],
                            gate_status="allowed" if shadow_risk.get("valid") else "blocked",
                            before_context={"price": current_price, "refined_decision": refined_decision},
                            feature_context=feature_snapshot,
                            dataset_sha256=refined_decision["data_provenance"]["dataset_sha256"],
                        ))

                    # 4. Risco e Execução: primeiro fecha; somente depois pode avaliar nova entrada.
                    exit_executed = False
                    if live_position and exit_decision.get("should_exit") and self.settings.AUTONOMOUS_TRADING_ENABLED:
                        exit_position = {**live_position, "symbol": symbol, "exit_reason": exit_decision.get("reason")}
                        exit_validation = self.risk_ai.validate_exit(exit_position, exit_decision["price"], {"exchange_balances": exchange_balances})
                        if exit_validation.get("valid"):
                            if self.order_manager is None:
                                exit_result = {"status": "rejected", "reason": "OrderManager indisponível; saída automática bloqueada"}
                            else:
                                managed_exit = await self.order_manager.submit_exit(
                                    {**exit_validation, "symbol": symbol, "exit_reason": exit_decision.get("reason")},
                                    source="ai",
                                    market_context={"exchange_balances": exchange_balances},
                                )
                                exit_result = managed_exit.get("execution", managed_exit)
                            if exit_result.get("status") == "success":
                                exit_executed = True
                                logger.info("[%s] Posição fechada por %s", symbol, exit_decision.get("reason"))
                        else:
                            logger.warning("[%s] Saída rejeitada pelo RiskAI: %s", symbol, exit_validation.get("reason"))
                    entry_allowed = live_position is None and not exit_executed
                    spot_direction_allowed = bool(self.settings.ALLOW_SHORT or analysis["prediction"] == "buy")
                    safety_entry_allowed = bool(
                        not self.autonomy_blocked
                        and not circuit_breaker["tripped"]
                        and (balance_data_available or not self.settings.AUTONOMOUS_TRADING_ENABLED)
                        and news_gate["entry_allowed"]
                        and multi_timeframe_ok
                        and microstructure["allowed"]
                        and trend_alignment["passed"]
                    )
                    if analysis["prediction"] != "hold" and self.settings.AUTONOMOUS_TRADING_ENABLED and entry_allowed and spot_direction_allowed and safety_entry_allowed:
                        order_data = {
                            "symbol": symbol,
                            "action": analysis["prediction"],
                            "confidence": analysis["confidence"],
                            "price": current_price,
                            "signal_validated": True,
                            "market_type": MarketType.FOREX if str(self.settings.MARKET_ADAPTER).lower() == "forex" else MarketType.CRYPTO,
                        }
                        
                        risk_validation = self.risk_ai.validate_order(order_data, account_balance, market_context)
                        if risk_validation["valid"] and self.settings.COST_AWARE_EXECUTION_ENABLED:
                            adjusted_cost = self.cost_aware_executor.adjust_quantity(
                                current_market_data | current_order_flow,
                                order_data["action"],
                                float(risk_validation.get("quantity", 0.0)),
                            )
                            adjusted_quantity = float(adjusted_cost.get("adjusted_quantity", 0.0))
                            if adjusted_quantity <= 0.0:
                                risk_validation = {"valid": False, "reason": adjusted_cost["reason"], "cost_aware": adjusted_cost}
                            else:
                                risk_validation["quantity"] = adjusted_quantity
                                risk_validation["cost_aware"] = adjusted_cost
                        
                        if risk_validation["valid"]:
                            try:
                                execution_order = {**order_data, **risk_validation}
                                if self.order_manager is None:
                                    execution_result = {"status": "rejected", "reason": "OrderManager indisponível; entrada automática bloqueada"}
                                else:
                                    managed_result = await self.order_manager.submit(
                                        execution_order,
                                        source="ai",
                                        confirmed=False,
                                        market_context=market_context,
                                    )
                                    execution_result = managed_result.get("execution", managed_result)
                                    if managed_result.get("status") == "pending_confirmation":
                                        self.db_manager.create_system_log("WARNING", "Decisão IA aguardando confirmação visual antes da execução.", "OrderManager", self.account_id)
                                if execution_result["status"] == "success":
                                    # Atualizar saldo e registrar execução
                                    current_balance = self.db_manager.get_account_state(self.account_id).balance
                                    new_balance = current_balance + (execution_result["filled_quantity"] * execution_result["filled_price"] * (-1 if order_data["action"] == "buy" else 1))
                                    self.db_manager.create_or_update_account_state(self.account_id, new_balance, self.db_manager.get_account_state(self.account_id).initial_capital)
                                    TRADING_BALANCE.set(new_balance)
                                    TRADING_PNL.set(new_balance - self.db_manager.get_account_state(self.account_id).initial_capital)
                                    TRADING_ORDER_COUNT.inc()
                                    self.db_manager.create_execution_history(
                                        account_id=self.account_id,
                                        execution_id=execution_result["order_id"], # Usando order_id como execution_id por simplicidade
                                        order_id=execution_result["order_id"],
                                        symbol=order_data["symbol"],
                                        market_type=order_data.get("market_type", MarketType.CRYPTO),
                                        action=order_data["action"],
                                        filled_price=execution_result["filled_price"],
                                        filled_quantity=execution_result["filled_quantity"],
                                        commission=execution_result.get("commission", 0.0)
                                    )
                                    logger.info("Ordem executada: %s", execution_result["order_id"])
                                    TRADING_OPEN_POSITIONS.inc() if order_data["action"] == "buy" else TRADING_OPEN_POSITIONS.dec()
                            except Exception as e:
                                logger.error(f"Falha crítica na execução da ordem para {symbol}: {e}")
                                self.db_manager.create_system_log("ERROR", f"Falha crítica na execução da ordem para {symbol}: {e}", "RoboTraderUnified")
                                SYSTEM_ERROR_COUNT.inc()

                    if decision_lease is not None:
                        await decision_lease.release()
                        decision_lease = None
                await asyncio.sleep(self.settings.TRADING_LOOP_INTERVAL)

            except asyncio.CancelledError:
                if decision_lease is not None:
                    try:
                        await decision_lease.release()
                    except Exception as cleanup_error:
                        logger.error("Falha ao liberar lease durante cancelamento: %s", cleanup_error)
                    decision_lease = None
                raise
            except Exception as e:
                if decision_lease is not None:
                    await decision_lease.release()
                    decision_lease = None
                logger.error(f"Erro no loop principal: {e}")
                SYSTEM_ERROR_COUNT.inc()
                await asyncio.sleep(self.settings.ERROR_RETRY_INTERVAL)

    async def stop(self):
        """Para o motor de trading."""
        self.is_running = False
        logger.info("Motor de Trading ZIA parado.")
        TRADING_OPEN_POSITIONS.set(0)
