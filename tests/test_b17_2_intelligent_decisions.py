"""B17.2: causal refinements, decision evidence and persisted trace contracts.

Controlled synthetic scenarios validate the evidence/classification layer, not
a live end-to-end execution replay (B17.4) or strategy performance (B17.3/5).
"""
from __future__ import annotations

import copy
import asyncio
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ai.feature_pipeline import FEATURE_SCHEMA_VERSION, MODEL_FEATURE_COLUMNS, build_feature_frame
from ai.refined_features import (CONTEXT_FEATURE_COLUMNS, REFINED_FEATURE_SCHEMA_VERSION,
                                 REFINED_MODEL_FEATURE_COLUMNS, build_refined_features, require_refined_model_features)
from config.settings import Settings
from core.backtest_engine import BacktestEngine
from core.decision_snapshot import build_decision_snapshot, stable_hash
from core.decision_trace import (CONFIDENCE_SEMANTICS, DECISION_TRACE_SCHEMA_VERSION, REQUIRED_GATE_NAMES,
                                 build_decision_trace, build_feed_blocked_trace, classify_decision, gate_evidence)
from core.engine import RoboTraderUnified
from core.market_signals import calculate_market_signal
from core.model_voting import aggregate_model_votes
from database_manager import DatabaseManager, DecisionSnapshotConflictError


def frame(closes, volumes=None):
    closes = np.asarray(closes, dtype=float)
    n = len(closes)
    index = pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC")
    index.name = None
    opens = np.r_[closes[0], closes[:-1]]
    return pd.DataFrame({"open": opens, "high": np.maximum(opens, closes) * 1.001,
                         "low": np.minimum(opens, closes) * 0.999, "close": closes,
                         "volume": volumes if volumes is not None else 1000.0 + np.arange(n) * 0.01}, index=index)


def all_na():
    return {name: {"not_applicable": True, "reason": "não aplicável ao cenário sintético de evidência"} for name in REQUIRED_GATE_NAMES}


def evidence_trace(data, signal, *, news=0.0, models=None, regime=None, observed=None):
    gates = all_na()
    refined = build_refined_features(data)
    gates.update(data_quality=refined.model_ready, strategy_signal=signal.status == "good" and signal.action in {"buy", "sell"},
                 risk=True, event_guard=True)
    return build_decision_trace(symbol="BTC/USDT", timeframe="1h", observed_at=observed, mode="synthetic-evidence",
                                action=signal.action if signal.action in {"buy", "sell"} else signal.candidate_action,
                                candidate_action=signal.candidate_action, confidence=signal.confidence,
                                market_regime=regime, historical_data=data, refined_features=refined, market_signal=signal,
                                model_outputs=models or {"status": "not_applicable"}, strategy_evidence={"news_sentiment": news},
                                risk_assessment={"valid": True, "quantity": 0.1, "reason": "fixture: sem execução"}, gates=gates)


def database(tmp_path):
    db = DatabaseManager(f"sqlite:///{tmp_path / 'b17-2.db'}")
    db.create_tables()
    return db


def persist(db, trace):
    if not trace.get("snapshot_id"):
        trace["snapshot_id"] = f"snap_{trace['record_hash'][:32]}"
    snapshot = build_decision_snapshot(symbol=trace["symbol"], timeframe=trace["timeframe"], mode=trace["mode"],
                                       action=trace["action"], candidate_action=trace["candidate_action"],
                                       confidence=trace["confidence"], gate_status="blocked" if trace["decision"] == "BLOCKED" else "evidence_only",
                                       before_context={"refined_decision": trace}, observed_at=datetime.fromisoformat(trace["timestamp"]),
                                       snapshot_id=trace["snapshot_id"], dataset_sha256=trace["data_provenance"]["dataset_sha256"],
                                       feature_context=trace["refinements"]["latest"])
    return db.create_decision_snapshot(snapshot)


def test_refinement_preserves_v2_and_is_prefix_causal_and_finite():
    data = frame(100 + 0.2 * np.sin(np.arange(100) * 0.4))
    base = build_feature_frame(data)
    refined = build_refined_features(data)
    assert FEATURE_SCHEMA_VERSION == "ohlcv_features_v2" and len(MODEL_FEATURE_COLUMNS) == 10
    assert REFINED_FEATURE_SCHEMA_VERSION == "ohlcv_refined_v3"
    assert list(refined.frame.columns) == REFINED_MODEL_FEATURE_COLUMNS
    pd.testing.assert_frame_equal(refined.frame[MODEL_FEATURE_COLUMNS], base)
    assert refined.model_ready and refined.latest() is not None and len(refined.latest()) == 17
    assert require_refined_model_features(refined).shape[1] == 17
    changed = pd.concat([data, pd.DataFrame([{"open": 500, "high": 600, "low": 490, "close": 550, "volume": 9000}], index=[data.index[-1] + timedelta(hours=1)])])
    future = build_refined_features(changed)
    pd.testing.assert_frame_equal(refined.frame, future.frame.loc[refined.frame.index], check_names=False, check_freq=False)
    assert future.feature_hash != refined.feature_hash
    assert refined.at(data.index[50]).last_candle_closed_at == data.index[50].isoformat()


def test_refinement_requires_valid_utc_ohlcv_and_explicit_warmup():
    data = frame(np.linspace(100, 120, 40))
    bad = data.copy(); bad.iloc[-1, bad.columns.get_loc("high")] = 90
    with pytest.raises(ValueError, match="high/low"):
        build_refined_features(bad)
    with pytest.raises(ValueError, match="UTC"):
        build_refined_features(data.reset_index(drop=True))
    warmup = build_refined_features(data.head(10))
    assert warmup.model_ready is False and warmup.latest() is None
    with pytest.raises(ValueError, match="warmup"):
        require_refined_model_features(warmup)


def test_constant_baselines_are_explicit_not_nan_or_anomalies():
    data = frame(100 + 0.000001 * np.sin(np.arange(80)), volumes=np.full(80, 1000.0))
    features = build_refined_features(data)
    latest = features.frame.iloc[-1]
    assert latest["volume_median_ratio20"] == pytest.approx(1.0)
    assert latest["true_range_ratio20"] == pytest.approx(1.0, abs=1e-5)
    assert all(np.isfinite(value) for value in latest[CONTEXT_FEATURE_COLUMNS])
    # A zero-variance canonical volume_zscore stays undefined; v2 is unchanged.
    assert not features.model_ready and features.latest() is None


def test_decision_classes_unknown_gates_block_and_confidence_is_not_probability():
    n = 80
    data = frame(np.linspace(140, 100, n))
    signal = calculate_market_signal(data)
    trace = evidence_trace(data, signal)
    assert trace["decision"] == "SELL" and trace["action"] == "sell"
    assert trace["execution_authorized"] is False and trace["orders_sent"] == 0
    assert trace["confidence_semantics"] == CONFIDENCE_SEMANTICS
    assert all(name in trace["gate_results"] for name in REQUIRED_GATE_NAMES)
    blocked = evidence_trace(data, signal)
    blocked["gate_results"]["model_approval"] = {"passed": False, "reason": "G4 não aprovado"}
    assert classify_decision("sell", blocked["gate_results"]) == "BLOCKED"
    assert classify_decision("hold", gate_evidence({})) == "HOLD"
    assert classify_decision("buy", gate_evidence({"risk": "true"}), blocked=True) == "BLOCKED"
    assert gate_evidence({"risk": True})["risk"] == {"passed": True, "reason": "aprovado"}
    assert "risk" in [name for name in REQUIRED_GATE_NAMES if gate_evidence({"risk": "true"})[name]["passed"] is False]
    repeated = build_decision_trace(symbol="BTC/USDT", timeframe="1h", observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc), gates=all_na())
    assert repeated["trace_id"] == build_decision_trace(symbol="BTC/USDT", timeframe="1h", observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc), gates=all_na())["trace_id"]
    with pytest.raises(ValueError, match="64 KiB"):
        build_decision_trace(symbol="BTC/USDT", timeframe="1h", gates=all_na(),
                             justification=[f"{i:02d}" + "x" * 1500 for i in range(64)],
                             strategy_evidence={"patterns": [{"name": f"{i}" + "y" * 1200} for i in range(32)]})


def test_trace_hash_and_snapshot_are_idempotent_but_conflicts_are_rejected(tmp_path):
    db = database(tmp_path)
    data = frame(np.linspace(140, 100, 80))
    trace = evidence_trace(data, calculate_market_signal(data))
    retry = copy.deepcopy(trace)
    first = persist(db, trace); second = persist(db, retry)
    assert retry["record_hash"] == trace["record_hash"] and retry["trace_id"] == trace["trace_id"]
    assert first.id == second.id and first.feature_hash == second.feature_hash
    stored = db.get_decision_snapshot(first.snapshot_id)
    assert stored["refined_decision"]["record_hash"] == trace["record_hash"]
    assert stored["refined_decision"]["refinements"]["feature_hash"] == trace["refinements"]["feature_hash"]
    assert stored["refined_decision"]["decision"] == "SELL"
    changed = copy.deepcopy(trace); changed["market_regime"] = "tampered"
    with pytest.raises(DecisionSnapshotConflictError):
        persist(db, changed)
    assert db.get_decision_snapshot(first.snapshot_id)["refined_decision"]["market_regime"] != "tampered"
    db.update_decision_snapshot_after(first.snapshot_id, {"future_return": 0.001})
    assert db.list_decision_snapshots("BTC/USDT")[0]["after_context"]["future_return"] == 0.001


def test_backtest_persists_causal_traces_and_retries_are_idempotent(tmp_path):
    from tests.test_stress import make_settings
    db = database(tmp_path)
    data = frame(100 + 0.3 * np.sin(np.linspace(0, 20, 180)))
    engine = BacktestEngine(make_settings(PULLBACK_STRATEGY_ENABLED=False, BACKTEST_MAX_VOLATILITY=1,
                                          MIN_CONFIDENCE_THRESHOLD=0.55), db)
    first = asyncio.run(engine.run("BTC/USDT", data))
    first_rows = db.list_decision_snapshots("BTC/USDT", limit=1000)
    second = asyncio.run(engine.run("BTC/USDT", data))
    second_rows = db.list_decision_snapshots("BTC/USDT", limit=1000)
    assert first["status"] == "ok" and first["trades_executed"] > 0
    assert first["total_pnl"] == second["total_pnl"]
    assert len(first_rows) == len(second_rows) == len(data) - 35
    assert sorted(row["snapshot_id"] for row in first_rows) == sorted(row["snapshot_id"] for row in second_rows)
    by_timestamp = {row["refined_decision"]["timestamp"]: row["refined_decision"] for row in first_rows}
    for row in first_rows:
        trace = row["refined_decision"]
        assert "future_return" not in json.dumps(trace["refinements"]["latest"])
        assert trace["execution_authorized"] is False
        assert trace["mode"] == "backtest" and trace["orders_sent"] == 0
        assert trace["risk_assessment"]["quantity"] > 0
        assert trace["data_provenance"]["rows"] <= 250
        assert datetime.fromisoformat(trace["data_provenance"]["last_candle_closed_at"]) <= datetime.fromisoformat(trace["timestamp"])
        assert datetime.fromisoformat(trace["strategy_evidence"]["execution_at"]) > datetime.fromisoformat(trace["timestamp"])
        assert len(row["before_context"]["refined_decision"]["gate_results"]) == len(REQUIRED_GATE_NAMES)
    for trade in first["trades"]:
        # Entry happens on the next bar; the decision belongs to its prior closed bar.
        decision = by_timestamp.get((datetime.fromisoformat(trade["entry_index"]) - timedelta(hours=1)).isoformat())
        assert decision is not None and decision["action"] == trade["action"]
        assert decision["decision"] == trade["action"].upper()
    assert sorted({row["refined_decision"]["decision"] for row in first_rows}) == ["BUY", "HOLD", "SELL"]
    audit = {"schema_version": "b17_2_backtest_trace_audit_v1", "category": "synthetic_structural_audit_not_performance",
             "evaluated_decisions": len(first_rows), "executed_trades": first["trades_executed"],
             "decision_distribution": dict(sorted(Counter(row["refined_decision"]["decision"] for row in first_rows).items())),
             "retry_same_snapshot_ids": True, "future_candles_used": False, "orders_sent": 0,
             "execution_authorized": False, "production_eligible": False,
             "note": "P&L/win-rate não são reportados como evidência de performance nesta unidade; B17.3/5 separarão datasets."}
    (Path(__file__).resolve().parents[1] / "docs/evidence/b17_2/backtest_trace_audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n")


def test_15_market_scenarios_have_persisted_evidence_and_explicit_decisions(tmp_path):
    db = database(tmp_path)
    observed = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)
    frames = {
        "bullish": frame(np.linspace(100, 140, 80)),
        "bearish": frame(np.linspace(140, 100, 80)),
        "sideways": frame(100 + 0.05 * np.sin(np.arange(80))),
        "high_volatility": frame(100 * (1 + 0.05 * np.where(np.arange(80) % 2 == 0, 1, -1))),
        "low_volatility": frame(100 + 0.001 * np.sin(np.arange(80))),
        "sudden": frame(np.r_[np.full(70, 100.), 100., 108., 108., 108., 108., 108., 108., 108., 108., 108.]),
        "volume_expansion": frame(np.r_[np.linspace(100, 101, 79), 101.2], np.r_[np.full(79, 1000.), 50000.]),
        "false_breakout": frame(np.r_[np.full(60, 100.), 100.5, 101., 100.8, 100.2, 100., 100.1, *np.full(13, 100.)]),
        "reversal": frame(np.r_[np.linspace(100, 130, 50), np.linspace(130, 105, 30)]),
        "conflicting": frame(np.r_[np.linspace(100, 104, 70), 100., 106., 99., 107., 98., 108., 97., 109., 96., 110.]),
        "news_negative": frame(np.linspace(140, 100, 80)),
        "news_positive": frame(np.linspace(100, 110, 80)),
    }
    scenarios, classes = {}, set()
    for name, data in frames.items():
        sentiment = -0.8 if name == "news_negative" else 0.8 if name == "news_positive" else 0.0
        signal = calculate_market_signal(data, news_sentiment=sentiment)
        trace = evidence_trace(data, signal, news=sentiment, observed=observed)
        persist(db, trace)
        scenarios[name] = {"decision": trace["decision"], "signal_action": signal.action,
                           "candidate_action": signal.candidate_action, "confidence": trace["confidence"]}
        classes.add(trace["decision"])
        for key in ("timestamp", "symbol", "timeframe", "market_regime", "detected_patterns", "indicator_values",
                    "model_outputs", "strategy_evidence", "risk_assessment", "decision_justification", "gate_results", "data_provenance"):
            assert key in trace
        if name == "volume_expansion":
            assert trace["refinements"]["latest"]["volume_median_ratio20"] > 1.0
        if name == "high_volatility":
            assert "volatilidade acima do limite" in " ".join(trace["decision_justification"])
        if name in {"false_breakout", "sideways", "low_volatility"}:
            assert trace["decision"] == "HOLD"
        if name == "bullish":
            assert trace["decision"] == "BLOCKED" and signal.candidate_action == "buy"
    positive = calculate_market_signal(frames["news_positive"], news_sentiment=0.8)
    negative = calculate_market_signal(frames["news_positive"], news_sentiment=-0.8)
    assert positive.score > negative.score
    missing = build_feed_blocked_trace("BTC/USDT", "1h", "dados ausentes", observed)
    stale = build_feed_blocked_trace("ETH/USDT", "1h", "candle obsoleto", observed)
    disagreement = aggregate_model_votes([
        {"model": "transformer", "action": "buy", "confidence": .8, "version": "t"},
        {"model": "lstm", "action": "sell", "confidence": .8, "version": "l"},
        {"model": "ensemble", "action": "hold", "confidence": .8, "version": "e"},
    ], {"transformer": 1/3, "lstm": 1/3, "ensemble": 1/3}, minimum_available_weight=1)
    disagreement_trace = build_decision_trace(symbol="ETH/USDT", timeframe="1h", observed_at=observed,
                                             mode="synthetic-evidence", gates=all_na(), model_outputs=disagreement)
    connectivity = build_feed_blocked_trace("BTC/USDT", "1h", "ConnectionError: exchange timeout", observed)
    for trace in (missing, stale, disagreement_trace, connectivity):
        persist(db, trace)
        assert trace["execution_authorized"] is False and trace["orders_sent"] == 0
    assert missing["decision"] == stale["decision"] == connectivity["decision"] == "BLOCKED"
    assert disagreement["status"] == "model_disagreement" and disagreement_trace["decision"] == "HOLD"
    assert disagreement_trace["model_outputs"]["active_models"] == ["ensemble", "lstm", "transformer"]
    assert disagreement_trace["model_outputs"]["scores"] == {"buy": 0.8 / 3, "sell": 0.8 / 3, "hold": 0.8 / 3}
    classes.update(trace["decision"] for trace in (missing, disagreement_trace))
    assert classes == {"BUY", "SELL", "HOLD", "BLOCKED"}
    assert len(db.list_decision_snapshots(limit=100)) == 16
    report = {"schema_version": "b17_2_controlled_scenario_evidence_v1", "production_eligible": False,
              "execution_authorized": False, "orders_sent": 0, "scenarios": scenarios, "classes": sorted(classes),
              "feed_blocked": {"missing": missing["decision"], "stale": stale["decision"], "connectivity": connectivity["decision"]},
              "limitations": ["Classificação/evidência controlada; não homologação live nem performance financeira.", "BUY/SELL são candidatos sem autorização de execução."]}
    path = Path(__file__).resolve().parents[1] / "docs/evidence/b17_2/decision_trace_matrix.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


def test_feed_blocked_is_persisted_but_cannot_execute(tmp_path):
    db = database(tmp_path)
    engine = type("Engine", (), {"settings": Settings(REFINED_DECISION_PERSISTENCE_ENABLED=True), "db_manager": db, "timeframe": "1h"})()
    RoboTraderUnified._record_feed_hold(engine, "ETH/USDT", RuntimeError("websocket caiu"))
    rows = db.list_decision_snapshots("ETH/USDT")
    assert len(rows) == 1 and rows[0]["action"] == "hold"
    trace = rows[0]["refined_decision"]
    assert trace["decision"] == "BLOCKED" and trace["orders_sent"] == 0
    assert db.get_ai_observations("ETH/USDT")[0].metadata_json["refined_decision"]["trace_id"] == trace["trace_id"]
    engine.settings.REFINED_DECISION_PERSISTENCE_ENABLED = False
    RoboTraderUnified._record_feed_hold(engine, "BTC/USDT", RuntimeError("offline"))
    assert db.get_decision_snapshot(db.list_decision_snapshots("BTC/USDT")[0]["snapshot_id"])["refined_decision"] is None


def test_decision_api_requires_auth_and_never_sends_orders(tmp_path):
    from tests.test_b14_integration import make_harness
    harness = make_harness(tmp_path)
    engine = type("Engine", (), {"settings": Settings(REFINED_DECISION_PERSISTENCE_ENABLED=True), "db_manager": harness.db, "timeframe": "1h"})()
    RoboTraderUnified._record_feed_hold(engine, "ETH/USDT", RuntimeError("feed failed"))
    assert harness.client.get("/decisions").status_code == 401
    response = harness.client.get("/decisions?symbol=ETH/USDT&limit=10", headers=harness.headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["orders_sent"] == 0 and payload["execution_authorized"] is False
    trace = payload["records"][0]["refined_decision"]
    detail = harness.client.get(f"/decisions/{trace['snapshot_id']}", headers=harness.headers)
    assert detail.status_code == 200 and detail.json()["record"]["refined_decision"]["decision"] == "BLOCKED"
    assert harness.client.get("/decisions/not-found", headers=harness.headers).status_code == 404
    assert harness.client.get("/decisions?limit=1000", headers=harness.headers).status_code == 422
    assert harness.broker.orders == {} and asyncio.run(harness.broker.get_open_orders()) == []
