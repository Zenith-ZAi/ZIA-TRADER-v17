"""Backtest determinístico compartilhando a mesma leitura de mercado do motor."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from config.settings import Settings
from ai.ensemble_model import EnsembleModel
from ai.refined_features import build_refined_features
from core.feature_pipeline import FeaturePipeline
from core.decision_snapshot import build_decision_snapshot, stable_hash
from core.decision_trace import build_decision_trace
from core.market_signals import MarketSignal, MarketSignalCache
from core.pullback_strategy import PullbackSignalCache
from core.pattern_memory import PatternMemory, build_pattern_signature
from core.event_guard import EconomicEventGuard
from execution.friction import ExecutionFriction
from core.position_policy import evaluate_position_exit
from core.model_voting import aggregate_model_votes
from risk.sharpe_analyzer import SharpeAnalyzer
from risk.sharpe_feedback import SharpeFeedback
from learning.model_registry import ModelRegistryStore

logger = logging.getLogger(__name__)


class BacktestEngine:
    """Simula ordens em OHLCV histórico sem usar dados futuros."""

    def __init__(self, settings: Settings, db_manager):
        self.settings = settings
        self.db_manager = db_manager
        self.feature_pipeline = FeaturePipeline(settings)
        self.event_guard = EconomicEventGuard(
            settings.ECONOMIC_EVENTS_FILE,
            settings.EVENT_BLOCK_BEFORE_SECONDS,
            settings.EVENT_BLOCK_AFTER_SECONDS,
        )
        self.friction = ExecutionFriction(
            enabled=bool(settings.FRICTION_ENABLED),
            min_latency_ms=float(settings.FRICTION_MIN_LATENCY_MS),
            max_latency_ms=float(settings.FRICTION_MAX_LATENCY_MS),
            min_slippage_ticks=float(settings.FRICTION_MIN_SLIPPAGE_TICKS),
            max_slippage_ticks=float(settings.FRICTION_MAX_SLIPPAGE_TICKS),
            commission_rate=float(settings.FRICTION_COMMISSION_RATE),
            seed=int(settings.FRICTION_SEED),
            sleep_enabled=bool(settings.FRICTION_SLEEP_ENABLED),
        )
        logger.info("BacktestEngine inicializado.")

    @staticmethod
    def _price(row: pd.Series, preferred: str, fallback: str = "close") -> float:
        value = row.get(preferred, row.get(fallback, np.nan))
        return float(value) if pd.notna(value) else float("nan")

    @staticmethod
    def _next_bar_execution_price(row: pd.Series, previous_close: float) -> float:
        """Use next-bar open; if unavailable, fall back only to the known prior close."""
        try:
            price = float(row.get("open", np.nan))
        except (TypeError, ValueError):
            price = float("nan")
        if np.isfinite(price) and price > 0:
            return price
        try:
            fallback = float(previous_close)
        except (TypeError, ValueError):
            return float("nan")
        return fallback if np.isfinite(fallback) and fallback > 0 else float("nan")

    def _close_trade(
        self,
        trade: Dict[str, Any],
        exit_price: float,
        exit_index: Any,
        reason: str,
        fee_rate: float,
        extra_fee: float = 0.0,
    ) -> Dict[str, Any]:
        direction = 1.0 if trade["action"] == "buy" else -1.0
        gross_pnl = (exit_price - trade["entry_price"]) * trade["quantity"] * direction
        exit_fee = exit_price * trade["quantity"] * fee_rate
        net_pnl = gross_pnl - trade["entry_fee"] - exit_fee - extra_fee
        return {
            **trade,
            "exit_price": float(exit_price),
            "exit_index": str(exit_index),
            "gross_pnl": float(gross_pnl),
            "fees": float(trade["entry_fee"] + exit_fee + extra_fee),
            "pnl": float(net_pnl),
            "return_pct": float(net_pnl / max(trade["entry_price"] * trade["quantity"], 1e-9)),
            "exit_reason": reason,
        }

    async def _apply_friction(self, action: str, theoretical_price: float, quantity: float):
        latency_ms = await self.friction.wait_latency()
        return self.friction.apply(
            action,
            theoretical_price,
            quantity,
            spread_price=float(self.settings.FRICTION_SPREAD_PRICE),
            tick_size=float(self.settings.FRICTION_TICK_SIZE),
            latency_ms=latency_ms,
        )

    async def run(
        self,
        symbol: str,
        historical_data: Any,
        strategy_name: str = "IA Adaptativa",
    ) -> Dict[str, Any]:
        """Executa um backtest walk-forward com capital e risco configuráveis."""
        if not isinstance(historical_data, pd.DataFrame) or historical_data.empty:
            return {
                "symbol": symbol,
                "strategy": strategy_name,
                "status": "invalid_data",
                "reason": "histórico vazio ou inválido",
                "trades_executed": 0,
            }

        data = historical_data.copy().sort_index()
        required = {"close"}
        if not required.issubset(data.columns):
            return {
                "symbol": symbol,
                "strategy": strategy_name,
                "status": "invalid_data",
                "reason": "coluna close ausente",
                "trades_executed": 0,
            }
        data = data.replace([np.inf, -np.inf], np.nan).dropna(subset=["close"])
        dataset_hash = stable_hash(data)
        if len(data) < 40:
            return {
                "symbol": symbol,
                "strategy": strategy_name,
                "status": "insufficient_data",
                "reason": "são necessárias pelo menos 40 barras",
                "trades_executed": 0,
            }

        initial_capital = float(self.settings.BACKTEST_INITIAL_CAPITAL)
        capital = initial_capital
        fee_rate = float(self.settings.BACKTEST_FEE_RATE)
        stop_loss_pct = float(self.settings.BACKTEST_STOP_LOSS_PCT)
        take_profit_pct = float(self.settings.BACKTEST_TAKE_PROFIT_PCT)
        risk_per_trade = float(self.settings.MAX_RISK_PER_TRADE)
        max_exposure = float(self.settings.MAX_EXPOSURE_PER_SYMBOL)
        position: Optional[Dict[str, Any]] = None
        trades: List[Dict[str, Any]] = []
        equity_curve: List[float] = [capital]
        quality_counts = {"good": 0, "rejected": 0, "bad_data": 0}
        decision_distribution = {"BUY": 0, "SELL": 0, "HOLD": 0, "BLOCKED": 0}
        directional_candidates = 0
        strategy_signal_counts_by_regime: Dict[str, Dict[str, int]] = {}
        blocked_event_bars = 0
        blocked_event_candidates = 0
        ensemble_rejections = 0
        model_vote_status_counts: Dict[str, int] = {}
        pattern_rejections = 0
        pattern_memory = PatternMemory(self.db_manager, self.settings) if self.db_manager is not None else None
        signal_cache = MarketSignalCache(data)
        pullback_cache = PullbackSignalCache(
            data,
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
        ) if self.settings.PULLBACK_STRATEGY_ENABLED else None
        registry_store = ModelRegistryStore(self.db_manager) if self.db_manager is not None else None
        ensemble_model = EnsembleModel(
            self.settings.ENSEMBLE_MODEL_DIR,
            registry_store=registry_store,
            require_active_registry=True,
        ) if self.settings.BACKTEST_USE_ENSEMBLE else None
        if ensemble_model is not None and not ensemble_model.is_trained:
            return {
                "symbol": symbol,
                "strategy": strategy_name,
                "status": "model_unavailable",
                "reason": "BACKTEST_USE_ENSEMBLE=true exige Ensemble ativo, compatível e aprovado no registry",
                "model_status": ensemble_model.load_status,
                "dataset_sha256": dataset_hash,
                "trades_executed": 0,
            }
        model_features = self.feature_pipeline.build_features(data).dropna() if ensemble_model and ensemble_model.is_trained else None
        refined_features = None
        if bool(getattr(self.settings, "REFINED_DECISION_PERSISTENCE_ENABLED", True)):
            try:
                refined_features = build_refined_features(data)
            except (TypeError, ValueError, OverflowError):
                # Missing refinements remain explicit data_quality blockers.
                refined_features = None

        start_index = max(35, int(self.settings.BACKTEST_WARMUP_BARS))
        for index in range(start_index, len(data)):
            row = data.iloc[index]
            decision_index = index - 1  # a barra de execução ainda não estava fechada no instante do sinal
            price = self._next_bar_execution_price(
                row, self._price(data.iloc[decision_index], "close")
            )
            if not np.isfinite(price) or price <= 0:
                quality_counts["bad_data"] += 1
                equity_curve.append(capital)
                continue

            pullback = None
            signal = signal_cache.at(
                decision_index,
                min_confidence=float(self.settings.MIN_CONFIDENCE_THRESHOLD),
                max_volatility=float(self.settings.BACKTEST_MAX_VOLATILITY),
            )
            raw_signal_action = signal.action
            event_status = self.event_guard.blocked(data.index[index], symbol)
            if event_status.get("blocked"):
                blocked_event_bars += 1
                blocked_event_candidates += int(raw_signal_action in {"buy", "sell"})
            if pullback_cache is not None:
                pullback = pullback_cache.at(decision_index)
                if pullback.valid:
                    pullback_score = pullback.confidence if pullback.action == "buy" else -pullback.confidence
                    signal = MarketSignal(
                        action=pullback.action,
                        candidate_action=pullback.candidate_action,
                        confidence=pullback.confidence,
                        score=pullback_score,
                        status="good",
                        regime=pullback.macro_trend,
                        volatility=float(pullback.atr / max(pullback.entry_price, 1e-9)),
                        indicators={"rsi": 0.0, "atr_pct": float(pullback.atr / max(pullback.entry_price, 1e-9))},
                        reasons=pullback.reasons,
                        pullback=pullback.to_dict(),
                    )
                elif signal.action in {"buy", "sell"}:
                    signal = MarketSignal(
                        action="hold",
                        candidate_action=signal.candidate_action,
                        confidence=signal.confidence,
                        score=signal.score,
                        status="rejected",
                        regime=signal.regime,
                        volatility=signal.volatility,
                        indicators=signal.indicators,
                        reasons=signal.reasons + ["pullback LTA/LTB não confirmou a entrada"],
                        pullback=pullback.to_dict(),
                    )
            if event_status.get("blocked"):
                if raw_signal_action not in {"buy", "sell"} and signal.action in {"buy", "sell"}:
                    blocked_event_candidates += 1
            if ensemble_model and ensemble_model.is_trained and signal.action in {"buy", "sell"}:
                if model_features is None or data.index[decision_index] not in model_features.index:
                    model_predictions = [{"model": "ensemble", "status": "missing_features"}]
                else:
                    try:
                        model_action, model_confidence = ensemble_model.predict(model_features.loc[[data.index[decision_index]]])
                        model_predictions = [{
                            "model": "ensemble",
                            "action": model_action,
                            "confidence": model_confidence,
                            "version": str(ensemble_model.metadata.get("model_version") or ""),
                        }]
                    except Exception as exc:
                        logger.warning("Voto Ensemble inválido no backtest; entrada bloqueada: %s", exc)
                        model_predictions = [{"model": "ensemble", "status": "invalid_output"}]
                model_vote = aggregate_model_votes(
                    model_predictions,
                    self.settings.ENSEMBLE_WEIGHTS,
                    minimum_action_confidence=float(self.settings.MIN_CONFIDENCE_THRESHOLD),
                )
                model_vote_status_counts[model_vote["status"]] = model_vote_status_counts.get(model_vote["status"], 0) + 1
                if model_vote["action"] != signal.action or model_vote["confidence"] < float(self.settings.MIN_CONFIDENCE_THRESHOLD):
                    ensemble_rejections += 1
                    signal = MarketSignal(
                        action="hold",
                        candidate_action=signal.candidate_action,
                        confidence=signal.confidence,
                        score=signal.score,
                        status="rejected",
                        regime=signal.regime,
                        volatility=signal.volatility,
                        indicators=signal.indicators,
                        reasons=signal.reasons + [f"Voto Ensemble não confirmou a direção no shadow gate ({model_vote['status']})"],
                        pullback=signal.pullback,
                    )
            if pattern_memory is not None and pattern_memory.enabled and signal.action in {"buy", "sell"}:
                pattern_signature = build_pattern_signature(data.iloc[: decision_index + 1], signal)
                pattern_match = pattern_memory.find_match(symbol, pattern_signature)
                if not pattern_match.matched:
                    pattern_rejections += 1
                    signal = MarketSignal(
                        action="hold",
                        candidate_action=signal.candidate_action,
                        confidence=signal.confidence,
                        score=signal.score,
                        status="rejected",
                        regime=signal.regime,
                        volatility=signal.volatility,
                        indicators=signal.indicators,
                        reasons=signal.reasons + ["memória histórica não confirmou o padrão"],
                        pullback=signal.pullback,
                    )
            if event_status.get("blocked") and signal.action in {"buy", "sell"}:
                signal = MarketSignal(
                    action="hold",
                    candidate_action=signal.candidate_action,
                    confidence=signal.confidence,
                    score=signal.score,
                    status="rejected",
                    regime=signal.regime,
                    volatility=signal.volatility,
                    indicators=signal.indicators,
                    reasons=signal.reasons + ["entrada bloqueada por evento econômico"],
                        pullback=signal.pullback,
                    )
            quality_counts[signal.status] = quality_counts.get(signal.status, 0) + 1
            decision_distribution[signal.action.upper()] = decision_distribution.get(signal.action.upper(), 0) + 1
            directional_candidates += int(signal.candidate_action in {"buy", "sell"})
            regime_counts = strategy_signal_counts_by_regime.setdefault(signal.regime, {"evaluated": 0, "buy": 0, "sell": 0, "hold": 0})
            regime_counts["evaluated"] += 1
            if signal.action in {"buy", "sell", "hold"}:
                regime_counts[signal.action] += 1
            pattern_ok = not (pattern_memory is not None and pattern_memory.enabled)
            pattern_match_value = {"matched": False, "reason": "memória de padrões não aplicada neste modo"}
            if pattern_memory is not None and pattern_memory.enabled and signal.action in {"buy", "sell"}:
                match = pattern_memory.find_match(symbol, build_pattern_signature(data.iloc[: decision_index + 1], signal))
                pattern_ok = match.matched
                pattern_match_value = match.to_dict()
            if self.db_manager is not None:
                model_feature_context = {}
                if model_features is not None and data.index[decision_index] in model_features.index:
                    model_feature_context = model_features.loc[data.index[decision_index]].to_dict()
                closed_at = data.index[decision_index]
                refined = refined_features.at(closed_at) if refined_features else None
                risk_amount = capital * risk_per_trade
                sizing_quantity = min(risk_amount / max(price * stop_loss_pct, 1e-9), capital * max_exposure / price)
                risk_evidence = {"valid": bool(sizing_quantity > 0 and np.isfinite(sizing_quantity)),
                                 "quantity": float(sizing_quantity), "capital": float(capital),
                                 "max_risk_per_trade": risk_per_trade, "max_exposure": max_exposure,
                                 "stop_loss_pct": stop_loss_pct, "take_profit_pct": take_profit_pct,
                                 "reason": "sizing máximo de capital/exposição estimado; custo executado separadamente"}
                not_applicable = {"not_applicable": True, "reason": "não aplicável ao backtest determinístico sem notícias/execução live"}
                gates = {
                    "data_quality": bool(refined is not None and refined.model_ready),
                    "model_vote": not_applicable if ensemble_model is None else bool(model_vote["status"] == "ready" and model_vote["action"] == signal.action),
                    "model_approval": not_applicable,
                    "strategy_signal": signal.status == "good" and signal.action in {"buy", "sell"},
                    "pullback": bool(pullback.valid) if pullback is not None else not_applicable,
                    "pattern_memory": pattern_ok if pattern_memory is not None and pattern_memory.enabled else not_applicable,
                    "event_guard": not bool(event_status.get("blocked")),
                    "multi_timeframe": not_applicable,
                    "news": not_applicable,
                    "pre_market": not_applicable,
                    "risk": risk_evidence["valid"],
                    "trend_alignment": not_applicable,
                    "microstructure": not_applicable,
                    "circuit_breaker": not_applicable,
                }
                refined_decision = build_decision_trace(
                    symbol=symbol, timeframe=str(getattr(self.settings, "TIMEFRAME", "1h")),
                    observed_at=pd.Timestamp(closed_at).to_pydatetime(), mode="backtest",
                    action=signal.action if signal.action in {"buy", "sell"} else signal.candidate_action,
                    candidate_action=signal.candidate_action, confidence=signal.confidence,
                    historical_data=data.iloc[:decision_index + 1].tail(250), refined_features=refined,
                    market_signal=signal, model_outputs={"vote": model_vote, "model_rejections": ensemble_rejections} if ensemble_model else {"status": "not_applicable"},
                    strategy_evidence={"price": price, "pullback_signal": signal.pullback, "pattern_match": pattern_match_value,
                                       "event_guard": event_status, "position": position or {},
                                       "execution_bar_index": index, "execution_at": pd.Timestamp(data.index[index]).isoformat()},
                    risk_assessment=risk_evidence, gates=gates, justification=list(signal.reasons),
                    dataset_sha256=dataset_hash, snapshot_id=stable_hash({"mode": "backtest", "symbol": symbol, "timeframe": getattr(self.settings, "TIMEFRAME", "1h"), "closed_at": pd.Timestamp(closed_at).isoformat(), "dataset": dataset_hash}),
                )
                self.db_manager.create_decision_snapshot(build_decision_snapshot(
                    snapshot_id=refined_decision["snapshot_id"],
                    symbol=symbol,
                    timeframe=str(getattr(self.settings, "TIMEFRAME", "1h")),
                    mode="backtest",
                    action=signal.action,
                    candidate_action=signal.candidate_action,
                    confidence=signal.confidence,
                    gate_status="allowed" if signal.action in {"buy", "sell"} else "blocked",
                    before_context={
                        "price": price,
                        "raw_signal_action": raw_signal_action,
                        "market_signal": signal.to_dict(),
                        "event_guard": event_status,
                        "position": position or {},
                        "decision_bar_index": decision_index,
                        "execution_bar_index": index,
                        "execution_at": pd.Timestamp(data.index[index]).isoformat(),
                        "model_rejections": ensemble_rejections,
                        "pattern_rejections": pattern_rejections,
                        "refined_decision": refined_decision,
                    },
                    observed_at=pd.Timestamp(data.index[decision_index]).to_pydatetime(),
                    dataset_sha256=dataset_hash,
                    feature_context=model_feature_context or signal.indicators,
                ))

            high = self._price(row, "high")
            low = self._price(row, "low")
            if position is not None:
                exit_decision = evaluate_position_exit(
                    position,
                    price,
                    high=high,
                    low=low,
                    market_signal=signal,
                    reversal_signal={
                        "detected": bool(signal.action in {"buy", "sell"} and signal.action != position["action"]),
                        "to": signal.action,
                    },
                )
                if exit_decision["should_exit"]:
                    exit_action = str(exit_decision["exit_action"])
                    friction = await self._apply_friction(exit_action, float(exit_decision["price"]), position["quantity"])
                    closed = self._close_trade(
                        position,
                        friction.executed_price,
                        data.index[index],
                        str(exit_decision["reason"]),
                        fee_rate,
                        extra_fee=friction.commission,
                    )
                    capital += closed["pnl"]
                    trades.append(closed)
                    position = None

            if position is None and signal.action in {"buy", "sell"}:
                risk_amount = capital * risk_per_trade
                unit_risk = max(price * stop_loss_pct, 1e-9)
                quantity = risk_amount / unit_risk
                quantity = min(quantity, (capital * max_exposure) / price)
                if quantity > 0:
                    entry_friction = await self._apply_friction(signal.action, price, quantity)
                    entry_price = entry_friction.executed_price
                    pullback_info = signal.pullback or {}
                    atr_value = float(pullback_info.get("atr", 0.0) or 0.0)
                    use_atr = bool(self.settings.PULLBACK_STRATEGY_ENABLED and atr_value > 0)
                    stop_distance = atr_value * float(self.settings.PULLBACK_STOP_ATR_MULTIPLE) if use_atr else entry_price * stop_loss_pct
                    target_distance = atr_value * float(self.settings.PULLBACK_TARGET_ATR_MULTIPLE) if use_atr else entry_price * take_profit_pct
                    breakeven_distance = atr_value * float(self.settings.PULLBACK_BREAKEVEN_ATR_TRIGGER) if use_atr else float("inf")
                    position = {
                        "action": signal.action,
                        "entry_price": entry_price,
                        "entry_index": str(data.index[index]),
                        "quantity": float(quantity),
                        "entry_fee": float(entry_price * quantity * fee_rate + entry_friction.commission),
                        "stop_loss": entry_price - stop_distance if signal.action == "buy" else entry_price + stop_distance,
                        "take_profit": entry_price + target_distance if signal.action == "buy" else entry_price - target_distance,
                        "breakeven_trigger": entry_price + breakeven_distance if signal.action == "buy" else entry_price - breakeven_distance,
                        "signal_confidence": float(signal.confidence),
                        "signal_score": float(signal.score),
                        "market_regime": str(signal.regime),
                        "decision_status": str(signal.status),
                    }

            mark_price = self._price(row, "close")
            unrealized = 0.0
            if position is not None and np.isfinite(mark_price):
                direction = 1.0 if position["action"] == "buy" else -1.0
                unrealized = (mark_price - position["entry_price"]) * position["quantity"] * direction
            equity_curve.append(capital + unrealized)

        if position is not None:
            final_price = self._price(data.iloc[-1], "close")
            exit_action = "sell" if position["action"] == "buy" else "buy"
            friction = await self._apply_friction(exit_action, final_price, position["quantity"])
            closed = self._close_trade(position, friction.executed_price, data.index[-1], "end_of_data", fee_rate, extra_fee=friction.commission)
            capital += closed["pnl"]
            trades.append(closed)
            equity_curve[-1] = capital

        equity = np.asarray(equity_curve, dtype=float)
        returns = pd.Series(equity).pct_change().replace([np.inf, -np.inf], np.nan).dropna()
        risk_analyzer = SharpeAnalyzer(
            risk_free_rate=float(getattr(self.settings, "RISK_FREE_RATE_ANNUAL", 0.0)),
            periods_per_year=int(getattr(self.settings, "METRICS_PERIODS_PER_YEAR", 252)),
        )
        risk_metrics = risk_analyzer.analyze(returns.tolist(), equity_curve=equity.tolist())
        trade_returns = [float(trade.get("return_pct", 0.0)) for trade in trades]
        feedback_engine = SharpeFeedback(
            analyzer=risk_analyzer,
            reoptimize_every=int(getattr(self.settings, "OPTIMIZER_REOPTIMIZE_EVERY", 50)),
        )
        trade_sharpe_feedback = []
        for trade_index, trade in enumerate(trades):
            reward = feedback_engine.record(trade["return_pct"])
            trade["sharpe_after_trade"] = reward.sharpe_after
            trade["sortino_after_trade"] = float(risk_analyzer.analyze(feedback_engine.returns)["sortino_ratio"])
            trade["sharpe_reward"] = reward.reward
            trade_sharpe_feedback.append({
                "trade_index": trade_index,
                "sharpe_ratio": trade["sharpe_after_trade"],
                "sortino_ratio": trade["sortino_after_trade"],
                "sharpe_reward": trade["sharpe_reward"],
                "return_pct": trade["return_pct"],
                "should_reoptimize": reward.should_reoptimize,
            })
        sharpe = float(risk_metrics["sharpe_ratio"])
        max_drawdown = float(risk_metrics["maximum_drawdown"])
        wins = [trade for trade in trades if trade["pnl"] > 0]
        losses = [trade for trade in trades if trade["pnl"] < 0]
        gross_profit = sum(trade["pnl"] for trade in wins)
        gross_loss = abs(sum(trade["pnl"] for trade in losses))

        result = {
            "symbol": symbol,
            "strategy": strategy_name,
            "status": "ok",
            "start_date": data.index.min().isoformat(),
            "end_date": data.index.max().isoformat(),
            "initial_capital": initial_capital,
            "final_capital": float(capital),
            "total_pnl": float(capital - initial_capital),
            "return_pct": float((capital / initial_capital) - 1.0),
            "sharpe_ratio": sharpe,
            "sortino_ratio": float(risk_metrics["sortino_ratio"]),
            "calmar_ratio": float(risk_metrics["calmar_ratio"]),
            "annualized_return": float(risk_metrics["annualized_return"]),
            "max_drawdown": max_drawdown,
            "maximum_drawdown": max_drawdown,
            "risk_metrics": risk_metrics,
            "trades_executed": len(trades),
            "winning_trades": len(wins),
            "losing_trades": len(losses),
            "win_rate": float(len(wins) / len(trades)) if trades else 0.0,
            "profit_factor": float(gross_profit / gross_loss) if gross_loss > 0 else (float("inf") if gross_profit > 0 else 0.0),
            "signal_quality": quality_counts,
            "friction_enabled": bool(self.settings.FRICTION_ENABLED),
            "total_fees": float(sum(trade.get("fees", 0.0) for trade in trades)),
            "blocked_event_bars": blocked_event_bars,
            "blocked_event_candidates": blocked_event_candidates,
            "ensemble_enabled": bool(ensemble_model and ensemble_model.is_trained),
            "model_vote_policy": "shared_runtime_backtest_v1",
            "model_versions": ({"ensemble": str(ensemble_model.metadata.get("model_version") or "")} if ensemble_model else {}),
            "model_vote_status_counts": model_vote_status_counts,
            "ensemble_rejections": ensemble_rejections,
            "pattern_memory_enabled": bool(pattern_memory and pattern_memory.enabled),
            "pattern_rejections": pattern_rejections,
            "evaluation_audit": {"evaluated_decisions": sum(decision_distribution.values()),
                                 "decision_distribution": decision_distribution,
                                 "directional_candidates": directional_candidates,
                                 "strategy_signal_counts_by_regime": strategy_signal_counts_by_regime,
                                 "risk_gates_evaluated": False, "model_gates_evaluated": bool(ensemble_model),
                                 "trace_persistence_enabled": self.db_manager is not None,
                                 "source": "in_memory_causal_backtest_counters"},
            "trade_sharpe_feedback": trade_sharpe_feedback,
            "sharpe_feedback": feedback_engine.snapshot(),
            "trades": trades,
        }
        logger.info("Backtest para %s concluído: PNL=%.2f, trades=%s", symbol, result["total_pnl"], len(trades))
        return result
