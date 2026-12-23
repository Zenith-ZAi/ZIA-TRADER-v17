"""B17.1 read-only integration contracts; no model, broker or Gate changes."""
from __future__ import annotations

import ast
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ai.feature_pipeline import FEATURE_SCHEMA_VERSION, MODEL_FEATURE_COLUMNS, build_feature_frame
from core.candle_analysis import analyze_candles
from core.feature_pipeline import FeaturePipeline
from core.market_signals import calculate_market_signal
from core.model_voting import aggregate_model_votes
from core.trend_alignment import TrendAlignmentFilter
from core.regime_detector import MarketRegimeDetector
from scripts.sandbox.b17_1_audit import audit

ROOT = Path(__file__).resolve().parents[1]


def closed_frame(size: int = 100) -> pd.DataFrame:
    end = pd.Timestamp.now(tz="UTC").floor("h") - pd.Timedelta(hours=1)
    index = pd.date_range(end=end, periods=size, freq="1h")
    close = pd.Series(100.0 + 0.20 * np.sin(np.arange(size) * 0.4), index=index)
    return pd.DataFrame({"open": close - 0.1, "high": close + 0.3, "low": close - 0.3,
                         "close": close, "volume": 5000.0 + 100.0 * np.sin(np.arange(size) * 0.7)}, index=index)


def names(path: str) -> set[str]:
    module = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    return {node.id for node in ast.walk(module) if isinstance(node, ast.Name)}


def test_b15_readonly_and_core_share_the_canonical_feature_contract():
    frame = closed_frame()
    canonical = build_feature_frame(frame)
    cached = FeaturePipeline().build_features(frame)
    analysis = analyze_candles(frame, "1h", as_of=frame.index[-1] + pd.Timedelta(hours=1))
    assert FEATURE_SCHEMA_VERSION == "ohlcv_features_v2"
    assert FeaturePipeline().schema == MODEL_FEATURE_COLUMNS == list(cached.columns)
    assert cached.index.equals(canonical.index)
    pd.testing.assert_frame_equal(cached, canonical)
    latest = canonical.iloc[-1]
    assert analysis["rows_used"] == len(frame)
    assert analysis["indicators"]["rsi"] == pytest.approx(50.0 + 50.0 * latest["rsi_norm"])
    assert analysis["indicators"]["atr_pct"] == pytest.approx(latest["atr_pct"])
    assert analysis["indicators"]["macd_normalized"] == pytest.approx(latest["macd_norm"])
    assert analysis["execution_authorized"] is False and analysis["production_eligible"] is False
    assert analysis["orders_sent"] == 0


def test_b15_patterns_are_not_the_core_decision_engine_and_never_authorize():
    imported = names("core/candle_analysis.py")
    assert not imported.intersection({"RoboTraderUnified", "OrderManager", "TradingGateEvaluator", "ExchangeConnector"})
    result = analyze_candles(closed_frame(), "1h", as_of=closed_frame().index[-1] + pd.Timedelta(hours=1))
    assert all(pattern["directional"] is False and pattern["requires_confirmation"] is True for pattern in result["patterns"])
    assert 0.5 <= result["confidence"] <= 1.0
    assert "confidence_label" not in result  # Limitação documentada, não alterada nesta auditoria.
    for key in ("support_20", "resistance_20"):
        assert math.isfinite(result["indicators"][key])
        assert result["indicators"][key] > 0


def test_news_sentiment_changes_core_signal_score_but_not_an_order_authorization():
    frame = closed_frame()
    # Constant prices isolate sentiment from trend/momentum contributions.
    for column in ("open", "close"):
        frame[column] = 100.0
    frame["high"] = 100.3
    frame["low"] = 99.7
    positive = calculate_market_signal(frame, news_sentiment=0.5)
    negative = calculate_market_signal(frame, news_sentiment=-0.5)
    assert positive.score > negative.score
    assert positive.score - negative.score == pytest.approx(0.05)
    assert positive.action == negative.action == "hold"
    assert positive.candidate_action == negative.candidate_action == "hold"
    assert all(math.isfinite(value) for value in [positive.score, negative.score, positive.confidence, negative.confidence])


def test_whale_detector_is_wired_to_sniper_not_main_engine():
    assert "self.whale_detector.detect_whale_activity" in (ROOT / "core/sniper_engine.py").read_text()
    assert "WhaleDetector(" in (ROOT / "core/manager.py").read_text()
    assert "whale_detector" not in (ROOT / "core/engine.py").read_text()


def test_regime_multiplier_is_metadata_only_in_the_current_decision_pipeline():
    assert "action_multiplier" not in names("core/engine.py")
    assert "action_multiplier" not in names("core/trend_alignment.py")
    detector = MarketRegimeDetector(lookback=20)
    result = detector.detect(closed_frame(20).tail(20))
    assert math.isfinite(result["action_multiplier"])
    # This audit does not make multiplier consumption look implemented.
    assert "multiplier" not in TrendAlignmentFilter().evaluate(
        "hold", result, None, None, microstructure_allowed=True, risk_allowed=True)


def test_voting_fail_closed_contract_is_reused_not_replaced():
    weights = {"transformer": 1 / 3, "lstm": 1 / 3, "ensemble": 1 / 3}
    missing = aggregate_model_votes([], weights, minimum_available_weight=1.0)
    assert missing["action"] == "hold" and missing["status"] == "no_ready_models"
    disagreement = aggregate_model_votes([
        {"model": "transformer", "action": "buy", "confidence": 0.8, "version": "t1"},
        {"model": "lstm", "action": "sell", "confidence": 0.8, "version": "l1"},
        {"model": "ensemble", "action": "hold", "confidence": 0.8, "version": "e1"},
    ], weights, minimum_available_weight=1.0)
    assert disagreement["action"] == "hold" and disagreement["status"] == "model_disagreement"


def test_static_audit_matrix_marks_only_known_limitations_and_keeps_production_blocked():
    result = audit()
    by_area = {item["area"]: item for item in result["items"]}
    assert result["production_eligible"] is False and result["execution_authorized"] is False
    assert result["orders_sent"] == 0 and result["summary"]["decision_engine_changed"] is False
    for area in ("candlestick_patterns", "support_resistance", "trend", "volume", "volatility",
                 "technical_indicators", "market_regime", "news_sentiment", "whale_liquidity",
                 "feature_engineering", "historical_ingestion", "live_market_ingestion",
                 "pullback_strategy", "order_flow", "risk_voting_gates", "decision_traceability"):
        assert area in by_area and by_area[area]["evidence"] and by_area[area]["limitations"]
    assert by_area["market_regime"]["status"] == "implemented_metadata_only_multiplier"
    assert by_area["whale_liquidity"]["status"] == "implemented_integrated_sniper_disabled_by_default"
    assert by_area["advanced_chart_patterns"]["status"] in {"absent", "implemented"}
    assert all("orders_sent" not in item for item in result["items"])
